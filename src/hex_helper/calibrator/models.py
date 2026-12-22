"""Core data models, validation invariants, and exact 6-slot diff contract for HexBuildCalibrator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from hex_helper.scoring.build_synergy import normalize_item_id

SCHEMA_VERSION = "1.0"
MAX_SLOTS = 6
MAX_ITEMS_PER_SLOT = 4

VALID_STATUSES: tuple[str, ...] = ("unseen", "confirmed", "tweaked", "rewritten")
VALID_TARGET_TYPES: tuple[str, ...] = ("special_augment", "hero")

CONDITION_TAG_OPTIONS: tuple[tuple[str, str], ...] = (
    ("all_situations", "全对局通用"),
    ("vs_tank", "对面多前排/高坦度"),
    ("vs_squishy", "对面多脆皮/长手Poke"),
    ("vs_heal", "对面强回复/吸血"),
    ("vs_shield", "对面多护盾/软辅"),
    ("vs_burst_ap", "对面高AP爆发/刺客"),
    ("vs_burst_ad", "对面高AD爆发/切入"),
    ("need_mana", "缺蓝需蓝量装起手"),
    ("ahead_snowball", "顺风滚雪球"),
    ("behind_survive", "逆风保命/容错"),
    ("has_enchanter", "己方有软辅保排"),
    ("solo_carry", "己方缺伤害需单核兜底"),
)

INSIGHT_CATEGORY_OPTIONS: tuple[tuple[str, str], ...] = (
    ("item_priority", "装备优先级与顺位法则"),
    ("augment_synergy", "海克斯符文与装备联动"),
    ("counter_build", "对位针对与容错出装"),
    ("trap_item", "常见陷阱/误区装备"),
    ("tempo_economy", "节奏/经济/守护者开局理解"),
    ("general_meta", "版本环境与大局观"),
)


def now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _dedup_norm_item_ids(raw_ids: Sequence[str | int] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids or ():
        nid = normalize_item_id(raw)
        if nid and nid not in seen:
            seen.add(nid)
            out.append(nid)
    return out


def _dedup_strs(raw_vals: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_vals or ():
        s = str(raw or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


@dataclass
class ExpertProfile:
    """Metadata identifying the high-ELO calibrator contributor (redacted during blind audit)."""

    nickname: str = ""
    server: str = ""
    rank_tier: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        self.nickname = str(self.nickname or "").strip()
        self.server = str(self.server or "").strip()
        self.rank_tier = str(self.rank_tier or "").strip()
        self.notes = str(self.notes or "").strip()

    def to_dict(self) -> dict[str, str]:
        return {
            "nickname": self.nickname,
            "server": self.server,
            "rank_tier": self.rank_tier,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> ExpertProfile:
        if not isinstance(raw, Mapping):
            return cls()
        return cls(
            nickname=str(raw.get("nickname", "")),
            server=str(raw.get("server", "")),
            rank_tier=str(raw.get("rank_tier", "")),
            notes=str(raw.get("notes", "")),
        )


@dataclass
class SlotItemEntry:
    """A single normalized item entry inside a build slot."""

    item_id: str
    is_force: bool = False

    def __post_init__(self) -> None:
        nid = normalize_item_id(self.item_id)
        if not nid:
            raise ValueError("SlotItemEntry.item_id must not be empty")
        self.item_id = nid
        self.is_force = bool(self.is_force)

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "is_force": self.is_force,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | str) -> SlotItemEntry:
        if isinstance(raw, str):
            return cls(item_id=raw, is_force=False)
        if not isinstance(raw, Mapping):
            raise ValueError(f"Invalid SlotItemEntry payload: {raw!r}")
        return cls(
            item_id=str(raw.get("item_id", "")),
            is_force=bool(raw.get("is_force", False)),
        )


@dataclass
class BuildSlot:
    """One of the 6 ordered build slots, holding 0..4 parallel ordered alternatives."""

    slot_index: int
    items: list[SlotItemEntry] = field(default_factory=list)

    def __post_init__(self) -> None:
        if isinstance(self.slot_index, bool) or not isinstance(self.slot_index, int):
            raise ValueError(f"BuildSlot.slot_index must be int, got {self.slot_index!r}")
        if not (0 <= self.slot_index < MAX_SLOTS):
            raise ValueError(f"BuildSlot.slot_index {self.slot_index} out of range [0, {MAX_SLOTS - 1}]")
        deduped: list[SlotItemEntry] = []
        seen: dict[str, int] = {}
        for raw_entry in self.items:
            entry = (
                SlotItemEntry(item_id=raw_entry.item_id, is_force=raw_entry.is_force)
                if isinstance(raw_entry, SlotItemEntry)
                else SlotItemEntry.from_dict(raw_entry)
            )
            if entry.item_id in seen:
                idx = seen[entry.item_id]
                if entry.is_force and not deduped[idx].is_force:
                    deduped[idx] = SlotItemEntry(item_id=entry.item_id, is_force=True)
                continue
            seen[entry.item_id] = len(deduped)
            deduped.append(entry)
        if len(deduped) > MAX_ITEMS_PER_SLOT:
            raise ValueError(
                f"BuildSlot {self.slot_index} exceeds max {MAX_ITEMS_PER_SLOT} items (got {len(deduped)})"
            )
        self.items = deduped

    def clone(self) -> BuildSlot:
        return BuildSlot(
            slot_index=self.slot_index,
            items=[SlotItemEntry(item_id=e.item_id, is_force=e.is_force) for e in self.items],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_index": self.slot_index,
            "items": [e.to_dict() for e in self.items],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> BuildSlot:
        if not isinstance(raw, Mapping):
            raise ValueError(f"Invalid BuildSlot payload: {raw!r}")
        raw_idx = raw.get("slot_index")
        if isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
            raise ValueError(f"BuildSlot.slot_index must be int, got {raw_idx!r}")
        raw_items = raw.get("items") or []
        return cls(
            slot_index=raw_idx,
            items=[SlotItemEntry.from_dict(x) for x in raw_items],
        )


def normalize_slots(slots: Sequence[BuildSlot] | None) -> list[BuildSlot]:
    """Normalize any slot sequence into exact ordered 6-slot array (indices 0..5)."""
    by_idx: dict[int, BuildSlot] = {}
    for slot in slots or ():
        s = slot.clone() if isinstance(slot, BuildSlot) else BuildSlot.from_dict(slot)
        if s.slot_index in by_idx:
            raise ValueError(f"Duplicate slot_index {s.slot_index} in slots")
        by_idx[s.slot_index] = s
    return [by_idx.get(i, BuildSlot(slot_index=i, items=[])) for i in range(MAX_SLOTS)]


@dataclass
class BaselineRecord:
    """Offline 26.24 baseline build record without any win-rate or pick-rate metrics."""

    target_type: str
    target_id: str
    name: str
    subtitle: str = ""
    category: str = ""
    rarity: str = ""
    aliases: tuple[str, ...] = ()
    mechanic: str = ""
    default_avoid_note: str = ""
    default_playstyle_tip: str = ""
    default_slots: list[BuildSlot] = field(default_factory=list)
    default_trap_items: list[str] = field(default_factory=list)
    extra_meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.target_type not in VALID_TARGET_TYPES:
            raise ValueError(f"Invalid target_type: {self.target_type!r}")
        self.target_id = str(self.target_id or "").strip()
        if not self.target_id:
            raise ValueError("BaselineRecord.target_id must not be empty")
        self.name = str(self.name or "").strip()
        self.subtitle = str(self.subtitle or "").strip()
        self.category = str(self.category or "").strip()
        self.rarity = str(self.rarity or "").strip()
        self.aliases = tuple(_dedup_strs(self.aliases))
        self.mechanic = str(self.mechanic or "").strip()
        self.default_avoid_note = str(self.default_avoid_note or "").strip()
        self.default_playstyle_tip = str(self.default_playstyle_tip or "").strip()
        self.default_slots = normalize_slots(self.default_slots)
        self.default_trap_items = _dedup_norm_item_ids(self.default_trap_items)
        self.extra_meta = dict(self.extra_meta or {})

    def clone_default_slots(self) -> list[BuildSlot]:
        return [s.clone() for s in self.default_slots]

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_type": self.target_type,
            "target_id": self.target_id,
            "name": self.name,
            "subtitle": self.subtitle,
            "category": self.category,
            "rarity": self.rarity,
            "aliases": list(self.aliases),
            "mechanic": self.mechanic,
            "default_avoid_note": self.default_avoid_note,
            "default_playstyle_tip": self.default_playstyle_tip,
            "default_slots": [s.to_dict() for s in self.default_slots],
            "default_trap_items": list(self.default_trap_items),
            "extra_meta": dict(self.extra_meta),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> BaselineRecord:
        return cls(
            target_type=str(raw.get("target_type", "")),
            target_id=str(raw.get("target_id", "")),
            name=str(raw.get("name", "")),
            subtitle=str(raw.get("subtitle", "")),
            category=str(raw.get("category", "")),
            rarity=str(raw.get("rarity", "")),
            aliases=tuple(str(x) for x in (raw.get("aliases") or ())),
            mechanic=str(raw.get("mechanic", "")),
            default_avoid_note=str(raw.get("default_avoid_note", "")),
            default_playstyle_tip=str(raw.get("default_playstyle_tip", "")),
            default_slots=[BuildSlot.from_dict(s) for s in (raw.get("default_slots") or ())],
            default_trap_items=[str(x) for x in (raw.get("default_trap_items") or ())],
            extra_meta=dict(raw.get("extra_meta") or {}),
        )


@dataclass
class SlotDiffSummary:
    """Exact structured diff between baseline and calibrated 6-slot builds + trap items."""

    changed: bool
    moved_items: list[dict[str, Any]] = field(default_factory=list)
    replaced_pairs: list[dict[str, Any]] = field(default_factory=list)
    added_parallel: list[dict[str, Any]] = field(default_factory=list)
    added_items: list[dict[str, Any]] = field(default_factory=list)
    removed_items: list[dict[str, Any]] = field(default_factory=list)
    within_slot_reorders: list[dict[str, Any]] = field(default_factory=list)
    force_changes: list[dict[str, Any]] = field(default_factory=list)
    trap_added: list[str] = field(default_factory=list)
    trap_removed: list[str] = field(default_factory=list)
    slot_order_summary: list[list[str]] = field(default_factory=lambda: [[] for _ in range(MAX_SLOTS)])

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "moved_items": [dict(x) for x in self.moved_items],
            "replaced_pairs": [dict(x) for x in self.replaced_pairs],
            "added_parallel": [dict(x) for x in self.added_parallel],
            "added_items": [dict(x) for x in self.added_items],
            "removed_items": [dict(x) for x in self.removed_items],
            "within_slot_reorders": [dict(x) for x in self.within_slot_reorders],
            "force_changes": [dict(x) for x in self.force_changes],
            "trap_added": list(self.trap_added),
            "trap_removed": list(self.trap_removed),
            "slot_order_summary": [list(s) for s in self.slot_order_summary],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SlotDiffSummary:
        return cls(
            changed=bool(raw.get("changed", False)),
            moved_items=[dict(x) for x in (raw.get("moved_items") or ())],
            replaced_pairs=[dict(x) for x in (raw.get("replaced_pairs") or ())],
            added_parallel=[dict(x) for x in (raw.get("added_parallel") or ())],
            added_items=[dict(x) for x in (raw.get("added_items") or ())],
            removed_items=[dict(x) for x in (raw.get("removed_items") or ())],
            within_slot_reorders=[dict(x) for x in (raw.get("within_slot_reorders") or ())],
            force_changes=[dict(x) for x in (raw.get("force_changes") or ())],
            trap_added=[str(x) for x in (raw.get("trap_added") or ())],
            trap_removed=[str(x) for x in (raw.get("trap_removed") or ())],
            slot_order_summary=[
                [str(i) for i in s]
                for s in (raw.get("slot_order_summary") or [[] for _ in range(MAX_SLOTS)])
            ],
        )


def compute_slot_diff(
    baseline_slots: Sequence[BuildSlot],
    calibrated_slots: Sequence[BuildSlot],
    baseline_traps: Sequence[str] = (),
    calibrated_traps: Sequence[str] = (),
) -> SlotDiffSummary:
    """Compute mutually-exclusive diff across 6 ordered parallel slots and trap items.

    Classification precedence per item occurrence:
      0. Same-slot preservation (identifies items remaining in the same slot_index,
         recording within-slot reorders & force changes without letting step 1/2 steal them).
      1. Cross-slot moves (greedy closest slot order) -> moved_items (+ force changes).
      2. Same-slot same-position replacements -> replaced_pairs.
      3. Same-slot parallel additions (unmatched calibrated at pos > 0) -> added_parallel.
      4. Pure additions / removals -> added_items / removed_items.
      5. Within-slot reorders -> within_slot_reorders.
      6. Force flag toggles -> force_changes.
    """
    b_norm = normalize_slots(baseline_slots)
    c_norm = normalize_slots(calibrated_slots)

    b_matched: set[tuple[int, int]] = set()
    c_matched: set[tuple[int, int]] = set()

    moved_items: list[dict[str, Any]] = []
    replaced_pairs: list[dict[str, Any]] = []
    added_parallel: list[dict[str, Any]] = []
    added_items: list[dict[str, Any]] = []
    removed_items: list[dict[str, Any]] = []
    within_slot_reorders: list[dict[str, Any]] = []
    force_changes: list[dict[str, Any]] = []

    # Step 0: Match items remaining in the exact same slot_index first so neither
    # step 1 (cross-slot move) nor step 2 (same-pos replace) misclassifies them.
    for slot_idx in range(MAX_SLOTS):
        b_items = b_norm[slot_idx].items
        c_items = c_norm[slot_idx].items
        c_pos_by_id = {entry.item_id: (pos, entry) for pos, entry in enumerate(c_items)}
        for b_pos, b_entry in enumerate(b_items):
            hit = c_pos_by_id.get(b_entry.item_id)
            if hit is None:
                continue
            c_pos, c_entry = hit
            b_matched.add((slot_idx, b_pos))
            c_matched.add((slot_idx, c_pos))
            if b_pos != c_pos:
                within_slot_reorders.append(
                    {
                        "slot_index": slot_idx,
                        "item_id": b_entry.item_id,
                        "from_pos": b_pos,
                        "to_pos": c_pos,
                    }
                )
            if b_entry.is_force != c_entry.is_force:
                force_changes.append(
                    {
                        "slot_index": slot_idx,
                        "item_id": b_entry.item_id,
                        "from_force": b_entry.is_force,
                        "to_force": c_entry.is_force,
                    }
                )

    # Step 1: Cross-slot moves among remaining unmatched items.
    b_unmatched_by_id: dict[str, list[tuple[int, int, SlotItemEntry]]] = {}
    c_unmatched_by_id: dict[str, list[tuple[int, int, SlotItemEntry]]] = {}
    for slot_idx in range(MAX_SLOTS):
        for pos, entry in enumerate(b_norm[slot_idx].items):
            if (slot_idx, pos) not in b_matched:
                b_unmatched_by_id.setdefault(entry.item_id, []).append((slot_idx, pos, entry))
        for pos, entry in enumerate(c_norm[slot_idx].items):
            if (slot_idx, pos) not in c_matched:
                c_unmatched_by_id.setdefault(entry.item_id, []).append((slot_idx, pos, entry))

    for iid in sorted(set(b_unmatched_by_id.keys()) & set(c_unmatched_by_id.keys())):
        b_list = b_unmatched_by_id[iid]
        c_list = c_unmatched_by_id[iid]
        candidates: list[tuple[int, int, int, int, int]] = []
        for bi, (b_slot, b_pos, _) in enumerate(b_list):
            for ci, (c_slot, c_pos, _) in enumerate(c_list):
                if b_slot != c_slot:
                    candidates.append((abs(b_slot - c_slot), b_slot, c_slot, bi, ci))
        candidates.sort()
        used_b: set[int] = set()
        used_c: set[int] = set()
        for _, _bs, _cs, bi, ci in candidates:
            if bi in used_b or ci in used_c:
                continue
            used_b.add(bi)
            used_c.add(ci)
            b_slot, b_pos, b_entry = b_list[bi]
            c_slot, c_pos, c_entry = c_list[ci]
            b_matched.add((b_slot, b_pos))
            c_matched.add((c_slot, c_pos))
            moved_items.append(
                {
                    "item_id": iid,
                    "from_slot": b_slot,
                    "to_slot": c_slot,
                    "from_pos": b_pos,
                    "to_pos": c_pos,
                }
            )
            if b_entry.is_force != c_entry.is_force:
                force_changes.append(
                    {
                        "slot_index": c_slot,
                        "item_id": iid,
                        "from_force": b_entry.is_force,
                        "to_force": c_entry.is_force,
                    }
                )

    # Step 2: Same-slot same-position replacements.
    for slot_idx in range(MAX_SLOTS):
        b_items = b_norm[slot_idx].items
        c_items = c_norm[slot_idx].items
        for pos in range(min(len(b_items), len(c_items))):
            if (slot_idx, pos) in b_matched or (slot_idx, pos) in c_matched:
                continue
            b_entry = b_items[pos]
            c_entry = c_items[pos]
            if b_entry.item_id != c_entry.item_id:
                b_matched.add((slot_idx, pos))
                c_matched.add((slot_idx, pos))
                replaced_pairs.append(
                    {
                        "slot_index": slot_idx,
                        "pos": pos,
                        "from_item_id": b_entry.item_id,
                        "to_item_id": c_entry.item_id,
                    }
                )

    # Step 3: Same-slot parallel additions (unmatched calibrated items at pos > 0).
    for slot_idx in range(MAX_SLOTS):
        for pos, c_entry in enumerate(c_norm[slot_idx].items):
            if (slot_idx, pos) in c_matched:
                continue
            if pos > 0:
                c_matched.add((slot_idx, pos))
                added_parallel.append(
                    {
                        "slot_index": slot_idx,
                        "pos": pos,
                        "item_id": c_entry.item_id,
                    }
                )

    # Step 4: Remaining pure additions and removals.
    for slot_idx in range(MAX_SLOTS):
        for pos, c_entry in enumerate(c_norm[slot_idx].items):
            if (slot_idx, pos) not in c_matched:
                added_items.append(
                    {
                        "slot_index": slot_idx,
                        "pos": pos,
                        "item_id": c_entry.item_id,
                    }
                )
        for pos, b_entry in enumerate(b_norm[slot_idx].items):
            if (slot_idx, pos) not in b_matched:
                removed_items.append(
                    {
                        "slot_index": slot_idx,
                        "pos": pos,
                        "item_id": b_entry.item_id,
                    }
                )

    moved_items.sort(key=lambda d: (d["from_slot"], d["from_pos"], d["to_slot"], d["to_pos"], d["item_id"]))
    within_slot_reorders.sort(key=lambda d: (d["slot_index"], d["from_pos"], d["to_pos"], d["item_id"]))
    force_changes.sort(key=lambda d: (d["slot_index"], d["item_id"]))

    b_traps = _dedup_norm_item_ids(baseline_traps)
    c_traps = _dedup_norm_item_ids(calibrated_traps)
    b_trap_set = set(b_traps)
    c_trap_set = set(c_traps)
    trap_added = [t for t in c_traps if t not in b_trap_set]
    trap_removed = [t for t in b_traps if t not in c_trap_set]

    slot_order_summary = [[entry.item_id for entry in slot.items] for slot in c_norm]
    changed = bool(
        moved_items
        or replaced_pairs
        or added_parallel
        or added_items
        or removed_items
        or within_slot_reorders
        or force_changes
        or trap_added
        or trap_removed
    )

    return SlotDiffSummary(
        changed=changed,
        moved_items=moved_items,
        replaced_pairs=replaced_pairs,
        added_parallel=added_parallel,
        added_items=added_items,
        removed_items=removed_items,
        within_slot_reorders=within_slot_reorders,
        force_changes=force_changes,
        trap_added=trap_added,
        trap_removed=trap_removed,
        slot_order_summary=slot_order_summary,
    )


@dataclass
class CalibrationEntry:
    """Mutable calibration state for a single special augment or hero."""

    target_type: str
    target_id: str
    target_name: str
    status: str = "unseen"
    condition_tags: list[str] = field(default_factory=list)
    advice_text: str = ""
    baseline_slots: list[BuildSlot] = field(default_factory=list)
    calibrated_slots: list[BuildSlot] = field(default_factory=list)
    baseline_trap_items: list[str] = field(default_factory=list)
    trap_items: list[str] = field(default_factory=list)
    updated_at: str = ""
    edit_count: int = 0
    total_dwell_ms: int = 0

    def __post_init__(self) -> None:
        if self.target_type not in VALID_TARGET_TYPES:
            raise ValueError(f"Invalid target_type: {self.target_type!r}")
        self.target_id = str(self.target_id or "").strip()
        if not self.target_id:
            raise ValueError("CalibrationEntry.target_id must not be empty")
        self.target_name = str(self.target_name or "").strip()
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Invalid status {self.status!r}; expected one of {VALID_STATUSES}")
        self.condition_tags = _dedup_strs(self.condition_tags)
        self.advice_text = str(self.advice_text or "")
        self.baseline_slots = normalize_slots(self.baseline_slots)
        self.calibrated_slots = normalize_slots(self.calibrated_slots)
        self.baseline_trap_items = _dedup_norm_item_ids(self.baseline_trap_items)
        self.trap_items = _dedup_norm_item_ids(self.trap_items)
        self.updated_at = str(self.updated_at or "")
        self.edit_count = max(0, int(self.edit_count or 0))
        self.total_dwell_ms = max(0, int(self.total_dwell_ms or 0))

    def compute_diff(self) -> SlotDiffSummary:
        return compute_slot_diff(
            self.baseline_slots,
            self.calibrated_slots,
            self.baseline_trap_items,
            self.trap_items,
        )

    def to_dict(self, *, include_diff: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "target_type": self.target_type,
            "target_id": self.target_id,
            "target_name": self.target_name,
            "status": self.status,
            "condition_tags": list(self.condition_tags),
            "advice_text": self.advice_text,
            "baseline_slots": [s.to_dict() for s in self.baseline_slots],
            "calibrated_slots": [s.to_dict() for s in self.calibrated_slots],
            "baseline_trap_items": list(self.baseline_trap_items),
            "trap_items": list(self.trap_items),
            "updated_at": self.updated_at,
            "edit_count": self.edit_count,
            "total_dwell_ms": self.total_dwell_ms,
        }
        if include_diff:
            out["diff"] = self.compute_diff().to_dict()
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> CalibrationEntry:
        return cls(
            target_type=str(raw.get("target_type", "")),
            target_id=str(raw.get("target_id", "")),
            target_name=str(raw.get("target_name", "")),
            status=str(raw.get("status", "unseen")),
            condition_tags=[str(x) for x in (raw.get("condition_tags") or ())],
            advice_text=str(raw.get("advice_text", "")),
            baseline_slots=[BuildSlot.from_dict(s) for s in (raw.get("baseline_slots") or ())],
            calibrated_slots=[BuildSlot.from_dict(s) for s in (raw.get("calibrated_slots") or ())],
            baseline_trap_items=[str(x) for x in (raw.get("baseline_trap_items") or ())],
            trap_items=[str(x) for x in (raw.get("trap_items") or ())],
            updated_at=str(raw.get("updated_at", "")),
            edit_count=int(raw.get("edit_count", 0) or 0),
            total_dwell_ms=int(raw.get("total_dwell_ms", 0) or 0),
        )


@dataclass
class GlobalInsightEntry:
    """Free-form high-ELO strategic / meta insight recorded in Sheet 3."""

    insight_id: str
    category: str
    title: str
    content: str
    related_hero_ids: list[str] = field(default_factory=list)
    related_item_ids: list[str] = field(default_factory=list)
    related_augment_ids: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self) -> None:
        self.insight_id = str(self.insight_id or "").strip()
        if not self.insight_id:
            raise ValueError("GlobalInsightEntry.insight_id must not be empty")
        self.category = str(self.category or "general_meta").strip() or "general_meta"
        self.title = str(self.title or "").strip()
        self.content = str(self.content or "").strip()
        self.related_hero_ids = _dedup_strs(self.related_hero_ids)
        self.related_item_ids = _dedup_norm_item_ids(self.related_item_ids)
        self.related_augment_ids = _dedup_strs(self.related_augment_ids)
        self.created_at = str(self.created_at or "")
        self.updated_at = str(self.updated_at or "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "insight_id": self.insight_id,
            "category": self.category,
            "title": self.title,
            "content": self.content,
            "related_hero_ids": list(self.related_hero_ids),
            "related_item_ids": list(self.related_item_ids),
            "related_augment_ids": list(self.related_augment_ids),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> GlobalInsightEntry:
        return cls(
            insight_id=str(raw.get("insight_id", "")),
            category=str(raw.get("category", "general_meta")),
            title=str(raw.get("title", "")),
            content=str(raw.get("content", "")),
            related_hero_ids=[str(x) for x in (raw.get("related_hero_ids") or ())],
            related_item_ids=[str(x) for x in (raw.get("related_item_ids") or ())],
            related_augment_ids=[str(x) for x in (raw.get("related_augment_ids") or ())],
            created_at=str(raw.get("created_at", "")),
            updated_at=str(raw.get("updated_at", "")),
        )


@dataclass
class CalibrationWorkspaceState:
    """Root persisted calibration workspace document."""

    schema_version: str
    patch: str
    app_version: str
    session_id: str
    created_at: str
    updated_at: str
    expert_profile: ExpertProfile = field(default_factory=ExpertProfile)
    special_entries: dict[str, CalibrationEntry] = field(default_factory=dict)
    hero_entries: dict[str, CalibrationEntry] = field(default_factory=dict)
    global_insights: list[GlobalInsightEntry] = field(default_factory=list)

    def to_dict(self, *, include_diff: bool = False) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "patch": self.patch,
            "app_version": self.app_version,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expert_profile": self.expert_profile.to_dict(),
            "special_entries": {
                k: v.to_dict(include_diff=include_diff)
                for k, v in sorted(self.special_entries.items(), key=lambda kv: kv[0])
            },
            "hero_entries": {
                k: v.to_dict(include_diff=include_diff)
                for k, v in sorted(self.hero_entries.items(), key=lambda kv: kv[0])
            },
            "global_insights": [g.to_dict() for g in self.global_insights],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> CalibrationWorkspaceState:
        sp_raw = raw.get("special_entries") or {}
        hr_raw = raw.get("hero_entries") or {}
        ins_raw = raw.get("global_insights") or ()
        return cls(
            schema_version=str(raw.get("schema_version", SCHEMA_VERSION)),
            patch=str(raw.get("patch", "26.24")),
            app_version=str(raw.get("app_version", "")),
            session_id=str(raw.get("session_id", "")),
            created_at=str(raw.get("created_at", "")),
            updated_at=str(raw.get("updated_at", "")),
            expert_profile=ExpertProfile.from_dict(raw.get("expert_profile")),
            special_entries={
                str(k): CalibrationEntry.from_dict(v)
                for k, v in sp_raw.items()
                if isinstance(v, Mapping)
            },
            hero_entries={
                str(k): CalibrationEntry.from_dict(v)
                for k, v in hr_raw.items()
                if isinstance(v, Mapping)
            },
            global_insights=[
                GlobalInsightEntry.from_dict(g)
                for g in ins_raw
                if isinstance(g, Mapping)
            ],
        )
