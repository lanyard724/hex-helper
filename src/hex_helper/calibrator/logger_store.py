"""Dual-layer atomic workspace persistence, JSONL event logger, and SHA-256 ZIP exporter."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any
import uuid
import zipfile

from hex_helper.calibrator.baseline_loader import OfflineBaselineBundle
from hex_helper.calibrator.models import (
    CONDITION_TAG_OPTIONS,
    INSIGHT_CATEGORY_OPTIONS,
    MAX_ITEMS_PER_SLOT,
    MAX_SLOTS,
    SCHEMA_VERSION,
    BaselineRecord,
    CalibrationEntry,
    CalibrationWorkspaceState,
    ExpertProfile,
    GlobalInsightEntry,
    SlotItemEntry,
    now_iso,
)
from hex_helper.edition import APP_VERSION
from hex_helper.scoring.build_synergy import normalize_item_id

_CONDITION_LABEL_BY_KEY = dict(CONDITION_TAG_OPTIONS)
_INSIGHT_LABEL_BY_KEY = dict(INSIGHT_CATEGORY_OPTIONS)


def _dedup_strs(values: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for val in values or ():
        s = str(val or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


class CalibrationLoggerStore:
    """Thread-safe atomic state store and append-only UTF-8 JSONL action logger."""

    def __init__(self, workspace_dir: Path, baseline: OfflineBaselineBundle) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.baseline = baseline
        self.state_path = self.workspace_dir / "calibration_state.json"
        self.events_path = self.workspace_dir / "calibration_events.jsonl"
        self._lock = threading.RLock()
        self.recovery_warning: str = ""
        self.corrupt_backup_path: Path | None = None
        self.state = self._load_or_init_state()

    def _backup_corrupt_state_file(self, exc: Exception) -> Path | None:
        """Preserve any unreadable state file before re-initializing so user work is never silently lost."""
        if not self.state_path.is_file():
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        candidate = self.workspace_dir / f"calibration_state.corrupt.{stamp}.json"
        suffix = 1
        while candidate.exists():
            candidate = self.workspace_dir / f"calibration_state.corrupt.{stamp}.{suffix}.json"
            suffix += 1
        try:
            os.replace(self.state_path, candidate)
        except OSError:
            try:
                candidate.write_bytes(self.state_path.read_bytes())
            except OSError:
                return None
        self.corrupt_backup_path = candidate
        self.recovery_warning = (
            f"检测到历史进度文件损坏（{type(exc).__name__}），已自动备份至 {candidate.name} 并初始化空白会话。"
        )
        return candidate

    def _load_or_init_state(self) -> CalibrationWorkspaceState:
        recovery_error: Exception | None = None
        backup_path: Path | None = None
        if self.state_path.is_file():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError(f"Unexpected root JSON type: {type(raw).__name__}")
                state = CalibrationWorkspaceState.from_dict(raw)
                if not state.session_id:
                    state.session_id = uuid.uuid4().hex[:12]
                if not state.patch:
                    state.patch = self.baseline.patch
                if not state.app_version:
                    state.app_version = APP_VERSION
                return state
            except Exception as exc:
                recovery_error = exc
                backup_path = self._backup_corrupt_state_file(exc)

        ts = now_iso()
        state = CalibrationWorkspaceState(
            schema_version=SCHEMA_VERSION,
            patch=self.baseline.patch,
            app_version=APP_VERSION,
            session_id=uuid.uuid4().hex[:12],
            created_at=ts,
            updated_at=ts,
        )
        self.state = state
        with self._lock:
            self._save_state_atomic_locked()
            if recovery_error is not None:
                self._append_event_locked(
                    "state_recovery_backup",
                    error_type=type(recovery_error).__name__,
                    error_message=str(recovery_error)[:240],
                    backup_file=backup_path.name if backup_path is not None else "",
                )
            self._append_event_locked("session_started", patch=state.patch, app_version=state.app_version)
        return state

    def _save_state_atomic_locked(self) -> None:
        self.state.updated_at = now_iso()
        payload = json.dumps(
            self.state.to_dict(include_diff=False),
            ensure_ascii=False,
            indent=2,
        )
        tmp_path = (
            self.workspace_dir
            / f".{self.state_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.state_path)

    def _append_event_locked(self, event_type: str, **payload: Any) -> dict[str, Any]:
        record = {
            "ts": now_iso(),
            "session_id": self.state.session_id,
            "event_type": event_type,
            **payload,
        }
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(self.events_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)
            f.flush()
        return record

    def _resolve_baseline(self, target_type: str, target_id: str) -> BaselineRecord:
        tid = str(target_id or "").strip()
        if target_type == "special_augment":
            rec = self.baseline.special_by_id.get(tid)
        elif target_type == "hero":
            rec = self.baseline.hero_by_id.get(tid)
        else:
            raise ValueError(f"Unsupported target_type: {target_type!r}")
        if rec is None:
            raise KeyError(f"Unknown {target_type} target_id: {tid!r}")
        return rec

    def _entries_map_locked(self, target_type: str) -> dict[str, CalibrationEntry]:
        if target_type == "special_augment":
            return self.state.special_entries
        if target_type == "hero":
            return self.state.hero_entries
        raise ValueError(f"Unsupported target_type: {target_type!r}")

    def _get_or_init_entry_locked(self, target_type: str, target_id: str) -> tuple[CalibrationEntry, bool]:
        tid = str(target_id or "").strip()
        entries = self._entries_map_locked(target_type)
        existing = entries.get(tid)
        if existing is not None:
            return existing, False
        base = self._resolve_baseline(target_type, tid)
        entry = CalibrationEntry(
            target_type=target_type,
            target_id=tid,
            target_name=base.name,
            status="unseen",
            condition_tags=[],
            advice_text="",
            baseline_slots=base.clone_default_slots(),
            calibrated_slots=base.clone_default_slots(),
            baseline_trap_items=list(base.default_trap_items),
            trap_items=list(base.default_trap_items),
            updated_at=now_iso(),
            edit_count=0,
            total_dwell_ms=0,
        )
        entries[tid] = entry
        return entry, True

    @staticmethod
    def _recompute_status(entry: CalibrationEntry, *, prefer_confirmed: bool = False) -> None:
        diff = entry.compute_diff()
        if diff.changed:
            major_ops = (
                len(diff.replaced_pairs)
                + len(diff.added_items)
                + len(diff.removed_items)
                + len(diff.moved_items)
            )
            if major_ops >= 3 or (len(diff.replaced_pairs) + len(diff.removed_items) >= 3):
                entry.status = "rewritten"
            else:
                entry.status = "tweaked"
            return

        if prefer_confirmed or entry.status == "confirmed":
            entry.status = "confirmed"
            return

        if entry.advice_text.strip() or entry.condition_tags:
            entry.status = "tweaked"
        else:
            entry.status = "unseen"

    def update_expert_profile(
        self,
        profile: ExpertProfile | None = None,
        *,
        nickname: str | None = None,
        server: str | None = None,
        rank_tier: str | None = None,
        notes: str | None = None,
    ) -> ExpertProfile:
        with self._lock:
            cur = self.state.expert_profile
            if profile is not None:
                updated = ExpertProfile(
                    nickname=profile.nickname,
                    server=profile.server,
                    rank_tier=profile.rank_tier,
                    notes=profile.notes,
                )
            else:
                updated = ExpertProfile(
                    nickname=cur.nickname if nickname is None else nickname,
                    server=cur.server if server is None else server,
                    rank_tier=cur.rank_tier if rank_tier is None else rank_tier,
                    notes=cur.notes if notes is None else notes,
                )
            self.state.expert_profile = updated
            self._save_state_atomic_locked()
            self._append_event_locked("update_expert_profile", profile=updated.to_dict())
            return updated

    def get_or_init_entry(self, target_type: str, target_id: str) -> CalibrationEntry:
        with self._lock:
            entry, created = self._get_or_init_entry_locked(target_type, target_id)
            if created:
                self._save_state_atomic_locked()
            return entry

    def record_open_target(self, target_type: str, target_id: str) -> CalibrationEntry:
        with self._lock:
            entry, created = self._get_or_init_entry_locked(target_type, target_id)
            if created:
                self._save_state_atomic_locked()
            self._append_event_locked(
                "open_target",
                target_type=entry.target_type,
                target_id=entry.target_id,
                target_name=entry.target_name,
                status=entry.status,
            )
            return entry

    def record_search(
        self,
        scope_or_query: str,
        query_or_count: str | int = "",
        result_count: int | None = None,
        *,
        scope: str = "item_picker",
        target_type: str = "",
        target_id: str = "",
    ) -> None:
        if result_count is None and isinstance(query_or_count, int):
            eff_scope = scope
            eff_query = str(scope_or_query or "").strip()
            eff_count = int(query_or_count)
        else:
            eff_scope = str(scope_or_query or scope).strip() or scope
            eff_query = str(query_or_count or "").strip()
            eff_count = int(result_count or 0)
        if not eff_query:
            return
        with self._lock:
            self._append_event_locked(
                "search",
                scope=eff_scope,
                query=eff_query,
                result_count=eff_count,
                target_type=target_type,
                target_id=target_id,
            )

    def replace_slot_item(
        self,
        target_type: str,
        target_id: str,
        slot_index: int,
        pos: int,
        new_item_id: str,
    ) -> CalibrationEntry:
        nid = normalize_item_id(new_item_id)
        if not nid:
            raise ValueError("new_item_id must not be empty")
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if not (0 <= slot_index < MAX_SLOTS):
                raise ValueError(f"slot_index {slot_index} out of range")
            slot = entry.calibrated_slots[slot_index]
            if not (0 <= pos < len(slot.items)):
                raise IndexError(f"pos {pos} out of range for slot {slot_index}")
            old_entry = slot.items[pos]
            if old_entry.item_id == nid:
                return entry
            if any(i != pos and it.item_id == nid for i, it in enumerate(slot.items)):
                raise ValueError(f"Item {nid} already exists in slot {slot_index}")
            slot.items[pos] = SlotItemEntry(item_id=nid, is_force=False)
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "replace_slot_item",
                target_type=entry.target_type,
                target_id=entry.target_id,
                slot_index=slot_index,
                pos=pos,
                from_item_id=old_entry.item_id,
                to_item_id=nid,
                status=entry.status,
            )
            return entry

    def add_parallel_item(
        self,
        target_type: str,
        target_id: str,
        slot_index: int,
        new_item_id: str,
        *,
        is_force: bool = False,
    ) -> CalibrationEntry:
        nid = normalize_item_id(new_item_id)
        if not nid:
            raise ValueError("new_item_id must not be empty")
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if not (0 <= slot_index < MAX_SLOTS):
                raise ValueError(f"slot_index {slot_index} out of range")
            slot = entry.calibrated_slots[slot_index]
            if len(slot.items) >= MAX_ITEMS_PER_SLOT:
                raise ValueError(f"Slot {slot_index} already has max {MAX_ITEMS_PER_SLOT} items")
            if any(it.item_id == nid for it in slot.items):
                raise ValueError(f"Item {nid} already exists in slot {slot_index}")
            pos = len(slot.items)
            slot.items.append(SlotItemEntry(item_id=nid, is_force=bool(is_force)))
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "add_parallel_item",
                target_type=entry.target_type,
                target_id=entry.target_id,
                slot_index=slot_index,
                pos=pos,
                item_id=nid,
                is_force=bool(is_force),
                status=entry.status,
            )
            return entry

    def remove_slot_item(
        self,
        target_type: str,
        target_id: str,
        slot_index: int,
        pos: int,
    ) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if not (0 <= slot_index < MAX_SLOTS):
                raise ValueError(f"slot_index {slot_index} out of range")
            slot = entry.calibrated_slots[slot_index]
            if not (0 <= pos < len(slot.items)):
                raise IndexError(f"pos {pos} out of range for slot {slot_index}")
            removed = slot.items.pop(pos)
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "remove_slot_item",
                target_type=entry.target_type,
                target_id=entry.target_id,
                slot_index=slot_index,
                pos=pos,
                item_id=removed.item_id,
                status=entry.status,
            )
            return entry

    def move_item_within_slot(
        self,
        target_type: str,
        target_id: str,
        slot_index: int,
        from_pos: int,
        to_pos: int,
    ) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if not (0 <= slot_index < MAX_SLOTS):
                raise ValueError(f"slot_index {slot_index} out of range")
            slot = entry.calibrated_slots[slot_index]
            n = len(slot.items)
            if not (0 <= from_pos < n) or not (0 <= to_pos < n):
                raise IndexError(f"Position ({from_pos} -> {to_pos}) out of range for slot {slot_index}")
            if from_pos == to_pos:
                return entry
            moved = slot.items.pop(from_pos)
            slot.items.insert(to_pos, moved)
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "move_item_within_slot",
                target_type=entry.target_type,
                target_id=entry.target_id,
                slot_index=slot_index,
                from_pos=from_pos,
                to_pos=to_pos,
                item_id=moved.item_id,
                status=entry.status,
            )
            return entry

    def swap_slots(
        self,
        target_type: str,
        target_id: str,
        slot_a: int,
        slot_b: int,
    ) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if not (0 <= slot_a < MAX_SLOTS) or not (0 <= slot_b < MAX_SLOTS):
                raise ValueError(f"slot indices ({slot_a}, {slot_b}) out of range")
            if slot_a == slot_b:
                return entry
            sa = entry.calibrated_slots[slot_a]
            sb = entry.calibrated_slots[slot_b]
            sa.items, sb.items = sb.items, sa.items
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "swap_slots",
                target_type=entry.target_type,
                target_id=entry.target_id,
                slot_a=slot_a,
                slot_b=slot_b,
                status=entry.status,
            )
            return entry

    def toggle_force_flag(
        self,
        target_type: str,
        target_id: str,
        slot_index: int,
        pos: int,
        *,
        is_force: bool | None = None,
    ) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if not (0 <= slot_index < MAX_SLOTS):
                raise ValueError(f"slot_index {slot_index} out of range")
            slot = entry.calibrated_slots[slot_index]
            if not (0 <= pos < len(slot.items)):
                raise IndexError(f"pos {pos} out of range for slot {slot_index}")
            cur = slot.items[pos]
            new_force = (not cur.is_force) if is_force is None else bool(is_force)
            slot.items[pos] = SlotItemEntry(item_id=cur.item_id, is_force=new_force)
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "toggle_force_flag",
                target_type=entry.target_type,
                target_id=entry.target_id,
                slot_index=slot_index,
                pos=pos,
                item_id=cur.item_id,
                from_force=cur.is_force,
                to_force=new_force,
                status=entry.status,
            )
            return entry

    def set_trap_items(
        self,
        target_type: str,
        target_id: str,
        trap_items: Sequence[str],
    ) -> CalibrationEntry:
        norm_traps: list[str] = []
        seen: set[str] = set()
        for raw in trap_items:
            nid = normalize_item_id(raw)
            if nid and nid not in seen:
                seen.add(nid)
                norm_traps.append(nid)
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            if entry.trap_items == norm_traps:
                return entry
            old_traps = list(entry.trap_items)
            entry.trap_items = norm_traps
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "set_trap_items",
                target_type=entry.target_type,
                target_id=entry.target_id,
                from_traps=old_traps,
                to_traps=list(norm_traps),
                status=entry.status,
            )
            return entry

    def update_advice(
        self,
        target_type: str,
        target_id: str,
        *,
        condition_tags: Sequence[str] | None = None,
        advice_text: str | None = None,
    ) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            new_tags = entry.condition_tags if condition_tags is None else _dedup_strs(condition_tags)
            new_text = entry.advice_text if advice_text is None else str(advice_text)
            if new_tags == entry.condition_tags and new_text == entry.advice_text:
                return entry
            entry.condition_tags = new_tags
            entry.advice_text = new_text
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._recompute_status(entry)
            self._save_state_atomic_locked()
            self._append_event_locked(
                "update_advice",
                target_type=entry.target_type,
                target_id=entry.target_id,
                condition_tags=list(new_tags),
                advice_len=len(new_text),
                status=entry.status,
            )
            return entry

    def mark_confirmed_as_is(self, target_type: str, target_id: str) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            diff = entry.compute_diff()
            if diff.changed:
                # No-op when build slots/traps already diverge from baseline; prevents ambiguous confirm log.
                self._recompute_status(entry, prefer_confirmed=False)
                return entry
            self._recompute_status(entry, prefer_confirmed=True)
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._save_state_atomic_locked()
            self._append_event_locked(
                "mark_confirmed_as_is",
                target_type=entry.target_type,
                target_id=entry.target_id,
                status=entry.status,
            )
            return entry

    def reset_target_to_baseline(self, target_type: str, target_id: str) -> CalibrationEntry:
        with self._lock:
            entry, _ = self._get_or_init_entry_locked(target_type, target_id)
            base = self._resolve_baseline(target_type, target_id)
            entry.baseline_slots = base.clone_default_slots()
            entry.calibrated_slots = base.clone_default_slots()
            entry.baseline_trap_items = list(base.default_trap_items)
            entry.trap_items = list(base.default_trap_items)
            entry.condition_tags = []
            entry.advice_text = ""
            entry.status = "unseen"
            entry.edit_count += 1
            entry.updated_at = now_iso()
            self._save_state_atomic_locked()
            self._append_event_locked(
                "reset_target_to_baseline",
                target_type=entry.target_type,
                target_id=entry.target_id,
                status=entry.status,
            )
            return entry

    def upsert_global_insight(
        self,
        insight: GlobalInsightEntry | None = None,
        *,
        insight_id: str | None = None,
        category: str = "general_meta",
        title: str = "",
        content: str = "",
        related_hero_ids: Sequence[str] = (),
        related_item_ids: Sequence[str] = (),
        related_augment_ids: Sequence[str] = (),
    ) -> GlobalInsightEntry:
        with self._lock:
            ts = now_iso()
            if insight is not None:
                eff_id = insight.insight_id
                eff_cat = insight.category
                eff_title = insight.title
                eff_content = insight.content
                eff_heroes = insight.related_hero_ids
                eff_items = insight.related_item_ids
                eff_augs = insight.related_augment_ids
            else:
                eff_id = (insight_id or "").strip() or f"ins_{uuid.uuid4().hex[:10]}"
                eff_cat = category
                eff_title = title
                eff_content = content
                eff_heroes = list(related_hero_ids)
                eff_items = list(related_item_ids)
                eff_augs = list(related_augment_ids)

            existing_idx = next(
                (i for i, g in enumerate(self.state.global_insights) if g.insight_id == eff_id),
                None,
            )
            created_at = (
                self.state.global_insights[existing_idx].created_at or ts
                if existing_idx is not None
                else ts
            )
            entry = GlobalInsightEntry(
                insight_id=eff_id,
                category=eff_cat,
                title=eff_title,
                content=eff_content,
                related_hero_ids=list(eff_heroes),
                related_item_ids=list(eff_items),
                related_augment_ids=list(eff_augs),
                created_at=created_at,
                updated_at=ts,
            )
            if existing_idx is not None:
                self.state.global_insights[existing_idx] = entry
                action = "update_global_insight"
            else:
                self.state.global_insights.append(entry)
                action = "create_global_insight"
            self._save_state_atomic_locked()
            self._append_event_locked(
                "upsert_global_insight",
                action=action,
                insight_id=entry.insight_id,
                category=entry.category,
                title=entry.title,
            )
            return entry

    def delete_global_insight(self, insight_id: str) -> bool:
        iid = str(insight_id or "").strip()
        if not iid:
            return False
        with self._lock:
            before = len(self.state.global_insights)
            self.state.global_insights = [
                g for g in self.state.global_insights if g.insight_id != iid
            ]
            if len(self.state.global_insights) == before:
                return False
            self._save_state_atomic_locked()
            self._append_event_locked("delete_global_insight", insight_id=iid)
            return True

    def record_dwell(self, target_type: str, target_id: str, dwell_ms: int) -> CalibrationEntry:
        ms = max(0, int(dwell_ms))
        with self._lock:
            entry, created = self._get_or_init_entry_locked(target_type, target_id)
            if ms <= 0:
                if created:
                    self._save_state_atomic_locked()
                return entry
            entry.total_dwell_ms += ms
            entry.updated_at = now_iso()
            self._save_state_atomic_locked()
            self._append_event_locked(
                "dwell",
                target_type=entry.target_type,
                target_id=entry.target_id,
                dwell_ms=ms,
                total_dwell_ms=entry.total_dwell_ms,
            )
            return entry

    def get_progress_stats(self) -> dict[str, Any]:
        with self._lock:
            sp_total = len(self.baseline.special_records)
            hr_total = len(self.baseline.hero_records)

            def _tally(records: Sequence[BaselineRecord], entries: dict[str, CalibrationEntry]) -> dict[str, int]:
                counts = {"confirmed": 0, "tweaked": 0, "rewritten": 0, "unseen": 0, "touched": 0}
                for rec in records:
                    ent = entries.get(rec.target_id)
                    if ent is None or ent.status == "unseen":
                        counts["unseen"] += 1
                    else:
                        counts[ent.status] = counts.get(ent.status, 0) + 1
                        counts["touched"] += 1
                return counts

            sp_c = _tally(self.baseline.special_records, self.state.special_entries)
            hr_c = _tally(self.baseline.hero_records, self.state.hero_entries)

            total_edits = sum(e.edit_count for e in self.state.special_entries.values()) + sum(
                e.edit_count for e in self.state.hero_entries.values()
            )
            total_dwell_ms = sum(e.total_dwell_ms for e in self.state.special_entries.values()) + sum(
                e.total_dwell_ms for e in self.state.hero_entries.values()
            )
            return {
                "special_total": sp_total,
                "special_touched": sp_c["touched"],
                "special_confirmed": sp_c["confirmed"],
                "special_tweaked": sp_c["tweaked"],
                "special_rewritten": sp_c["rewritten"],
                "special_unseen": sp_c["unseen"],
                "hero_total": hr_total,
                "hero_touched": hr_c["touched"],
                "hero_confirmed": hr_c["confirmed"],
                "hero_tweaked": hr_c["tweaked"],
                "hero_rewritten": hr_c["rewritten"],
                "hero_unseen": hr_c["unseen"],
                "total_targets": sp_total + hr_total,
                "total_touched": sp_c["touched"] + hr_c["touched"],
                "global_insights_count": len(self.state.global_insights),
                "total_edits": total_edits,
                "total_dwell_ms": total_dwell_ms,
            }

    def _format_item(self, item_id: str) -> str:
        return f"{item_id} {self.baseline.item_catalog.display_name(item_id)}"

    def _render_summary_markdown_locked(self, exported_at: str) -> str:
        stats = self.get_progress_stats()
        prof = self.state.expert_profile
        lines: list[str] = [
            "# HexBuildCalibrator 校准反馈摘要",
            "",
            f"- 版本: {self.state.patch} (App v{self.state.app_version})",
            f"- 会话 ID: {self.state.session_id}",
            f"- 导出时间: {exported_at}",
            f"- 校准人: {prof.nickname or '未填写'} / 大区: {prof.server or '未填写'} / 段位: {prof.rank_tier or '未填写'}",
        ]
        if prof.notes:
            lines.append(f"- 个人说明: {prof.notes}")
        lines.extend(
            [
                "",
                "## 校准进度概览",
                f"- 特殊流派: {stats['special_touched']} / {stats['special_total']} "
                f"(认同 {stats['special_confirmed']} / 微调 {stats['special_tweaked']} / 重写 {stats['special_rewritten']})",
                f"- 英雄常规: {stats['hero_touched']} / {stats['hero_total']} "
                f"(认同 {stats['hero_confirmed']} / 微调 {stats['hero_tweaked']} / 重写 {stats['hero_rewritten']})",
                f"- 高分理解条目: {stats['global_insights_count']}",
                f"- 总操作次数: {stats['total_edits']} | 总停留时长: {stats['total_dwell_ms'] / 1000.0:.1f}s",
            ]
        )

        def _render_entry_section(title: str, entries: dict[str, CalibrationEntry]) -> None:
            touched = [
                e
                for e in entries.values()
                if e.status != "unseen" or e.edit_count > 0 or e.advice_text.strip() or e.condition_tags
            ]
            lines.extend(["", f"## {title} ({len(touched)})"])
            if not touched:
                lines.append("- 暂无已校准条目")
                return
            for entry in sorted(touched, key=lambda x: (x.target_id, x.target_name)):
                diff = entry.compute_diff()
                lines.append(f"### [{entry.status}] {entry.target_id} {entry.target_name}")
                slot_strs: list[str] = []
                for s in entry.calibrated_slots:
                    if not s.items:
                        slot_strs.append(f"槽{s.slot_index + 1}: 空")
                    else:
                        parts = [
                            f"{'★' if it.is_force else ''}{self._format_item(it.item_id)}"
                            for it in s.items
                        ]
                        slot_strs.append(f"槽{s.slot_index + 1}: {' / '.join(parts)}")
                lines.append("- 校准出装: " + " | ".join(slot_strs))
                if entry.trap_items:
                    lines.append(
                        "- 陷阱/别出装备: "
                        + "、".join(self._format_item(i) for i in entry.trap_items)
                    )
                if entry.condition_tags:
                    tag_labels = [_CONDITION_LABEL_BY_KEY.get(t, t) for t in entry.condition_tags]
                    lines.append("- 适用条件: " + "、".join(tag_labels))
                if entry.advice_text.strip():
                    lines.append(f"- 补充理解: {entry.advice_text.strip()}")
                if diff.changed:
                    lines.append(
                        f"- 改动统计: 换槽={len(diff.moved_items)}, 替换={len(diff.replaced_pairs)}, "
                        f"加并列={len(diff.added_parallel)}, 新增={len(diff.added_items)}, "
                        f"移除={len(diff.removed_items)}, 槽内调序={len(diff.within_slot_reorders)}, "
                        f"强绑切换={len(diff.force_changes)}, 陷阱+{len(diff.trap_added)}/-{len(diff.trap_removed)}"
                    )

        _render_entry_section("特殊流派校准明细", self.state.special_entries)
        _render_entry_section("英雄常规校准明细", self.state.hero_entries)

        lines.extend(["", f"## 高分玩家理解 ({len(self.state.global_insights)})"])
        if not self.state.global_insights:
            lines.append("- 暂无通用理解条目")
        else:
            for g in self.state.global_insights:
                cat_lbl = _INSIGHT_LABEL_BY_KEY.get(g.category, g.category)
                lines.append(f"### [{cat_lbl}] {g.title or g.insight_id}")
                lines.append(g.content or "(无正文)")
                if g.related_hero_ids:
                    lines.append("- 关联英雄: " + ", ".join(g.related_hero_ids))
                if g.related_item_ids:
                    lines.append(
                        "- 关联装备: " + ", ".join(self._format_item(i) for i in g.related_item_ids)
                    )
                if g.related_augment_ids:
                    lines.append("- 关联海克斯: " + ", ".join(g.related_augment_ids))

        lines.append("")
        return "\n".join(lines)

    def export_feedback_zip(self, out_path: Path) -> Path:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            exported_at = now_iso()
            self._save_state_atomic_locked()
            self._append_event_locked("export_zip", target_name=target.name)

            state_payload = json.dumps(
                self.state.to_dict(include_diff=True),
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            events_payload = (
                self.events_path.read_bytes() if self.events_path.is_file() else b""
            )
            summary_payload = self._render_summary_markdown_locked(exported_at).encode("utf-8")

            archived_blobs: dict[str, bytes] = {
                "calibration_state.json": state_payload,
                "calibration_events.jsonl": events_payload,
                "summary_readable.md": summary_payload,
            }
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "patch": self.state.patch,
                "app_version": self.state.app_version,
                "session_id": self.state.session_id,
                "exported_at": exported_at,
                "files": {
                    name: {
                        "sha256": hashlib.sha256(blob).hexdigest(),
                        "size": len(blob),
                    }
                    for name, blob in archived_blobs.items()
                },
            }
            manifest_payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

            tmp_zip = (
                target.parent
                / f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp.zip"
            )
            try:
                with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for name, blob in archived_blobs.items():
                        zf.writestr(name, blob)
                    zf.writestr("manifest.json", manifest_payload)
                os.replace(tmp_zip, target)
            finally:
                if tmp_zip.exists():
                    tmp_zip.unlink(missing_ok=True)
            return target
