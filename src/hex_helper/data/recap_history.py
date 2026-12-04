"""Local-only FIFO-20 ARAM: Mayhem match recap history store (strictly live-captured, zero LCU backfill)."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import threading
import time
from typing import Any

from hex_helper.aram_elo.protocol import MAYHEM_VALID_QUEUE_IDS
from hex_helper.config import get_app_data_dir
from hex_helper.data.aramhex_sync import atomic_write_bytes
from hex_helper.data.recap_models import (
    MatchRecapData,
    match_recap_from_dict,
    match_recap_to_dict,
)

MAX_RECAP_HISTORY = 20
MIN_RECAP_DURATION_S = 180
RECAP_HISTORY_SCHEMA_VERSION = 1


def get_recap_history_path() -> Path:
    """Return %LOCALAPPDATA%\\HexHelper\\recap_history.json (respecting HEX_HELPER_DATA_DIR)."""
    return get_app_data_dir() / "recap_history.json"


def is_eligible_mayhem_recap(
    recap: MatchRecapData | None,
    *,
    is_non_mayhem: bool,
    queue_id: int,
    min_duration_s: int = MIN_RECAP_DURATION_S,
) -> bool:
    """Return True iff match was a real ARAM: Mayhem game (queue 2400/2401/2402) with valid duration."""
    if recap is None or bool(is_non_mayhem):
        return False
    eff_qid = int(queue_id or recap.queue_id or 0)
    if eff_qid not in MAYHEM_VALID_QUEUE_IDS:
        return False
    if int(recap.duration_s or 0) < int(min_duration_s):
        return False
    if not (recap.hero_id or recap.hero_name):
        return False
    return True


@dataclass(frozen=True)
class RecapHistoryEntry:
    """One persisted post-match recap snapshot inside the rolling 20-match window."""

    entry_id: str
    game_id: int
    queue_id: int
    played_at_ms: int
    recap: MatchRecapData

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": str(self.entry_id),
            "game_id": max(0, int(self.game_id or 0)),
            "queue_id": max(0, int(self.queue_id or 0)),
            "played_at_ms": max(0, int(self.played_at_ms or 0)),
            "recap": match_recap_to_dict(self.recap),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> RecapHistoryEntry | None:
        if not isinstance(raw, dict):
            return None
        recap = match_recap_from_dict(raw.get("recap"))
        if recap is None:
            return None
        try:
            gid = max(0, int(raw.get("game_id", recap.game_id) or 0))
        except (TypeError, ValueError):
            gid = 0
        try:
            qid = max(0, int(raw.get("queue_id", recap.queue_id) or 0))
        except (TypeError, ValueError):
            qid = 0
        if qid not in MAYHEM_VALID_QUEUE_IDS:
            return None
        try:
            ts_ms = max(0, int(raw.get("played_at_ms", recap.played_at_ms) or 0))
        except (TypeError, ValueError):
            ts_ms = 0
        eid = str(raw.get("entry_id") or "").strip()
        if not eid:
            eid = f"g_{gid}" if gid > 0 else f"t_{ts_ms}_{recap.hero_id or '0'}_0"
        normalized_recap = replace(
            recap,
            game_id=gid if gid > 0 else recap.game_id,
            queue_id=qid,
            played_at_ms=ts_ms if ts_ms > 0 else recap.played_at_ms,
        )
        return cls(
            entry_id=eid,
            game_id=gid,
            queue_id=qid,
            played_at_ms=ts_ms,
            recap=normalized_recap,
        )


class RecapHistoryStore:
    """Thread-safe rolling FIFO-20 store for live-captured ARAM: Mayhem recap snapshots."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        max_entries: int = MAX_RECAP_HISTORY,
    ) -> None:
        self._path: Path | None = Path(path) if path is not None else None
        self._max_entries = max(1, int(max_entries or MAX_RECAP_HISTORY))
        self._lock = threading.RLock()
        self._seq = 0
        self._entries: list[RecapHistoryEntry] = []
        self.load()

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else get_recap_history_path()

    @property
    def entries(self) -> tuple[RecapHistoryEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def load(self) -> list[RecapHistoryEntry]:
        with self._lock:
            target = self.path
            if not target.is_file():
                self._entries = []
                return []
            try:
                raw = json.loads(target.read_text(encoding="utf-8"))
            except Exception:
                self._entries = []
                return []
            raw_list = raw.get("entries") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            loaded: list[RecapHistoryEntry] = []
            seen_ids: set[str] = set()
            seen_games: set[int] = set()
            for item in raw_list or ():
                entry = RecapHistoryEntry.from_dict(item)
                if entry is None:
                    continue
                if entry.entry_id in seen_ids:
                    continue
                if entry.game_id > 0 and entry.game_id in seen_games:
                    continue
                seen_ids.add(entry.entry_id)
                if entry.game_id > 0:
                    seen_games.add(entry.game_id)
                loaded.append(entry)
            loaded.sort(key=lambda e: (e.played_at_ms, e.game_id), reverse=True)
            self._entries = loaded[: self._max_entries]
            return list(self._entries)

    def _save_locked(self) -> None:
        payload = {
            "schema_version": RECAP_HISTORY_SCHEMA_VERSION,
            "entries": [e.to_dict() for e in self._entries[: self._max_entries]],
        }
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        atomic_write_bytes(self.path, raw)

    def append_match(
        self,
        recap: MatchRecapData,
        *,
        is_non_mayhem: bool,
        queue_id: int,
        game_id: int = 0,
        played_at_ms: int | None = None,
    ) -> RecapHistoryEntry | None:
        eff_qid = int(queue_id or recap.queue_id or 0)
        if not is_eligible_mayhem_recap(
            recap,
            is_non_mayhem=is_non_mayhem,
            queue_id=eff_qid,
        ):
            return None

        with self._lock:
            eff_gid = max(0, int(game_id or recap.game_id or 0))
            eff_ts = int(
                played_at_ms
                if played_at_ms is not None and int(played_at_ms) > 0
                else (recap.played_at_ms or int(time.time() * 1000))
            )
            if eff_gid > 0:
                eid = f"g_{eff_gid}"
            else:
                self._seq += 1
                eid = f"t_{eff_ts}_{recap.hero_id or '0'}_{self._seq}"

            stored_recap = replace(
                recap,
                game_id=eff_gid,
                queue_id=eff_qid,
                played_at_ms=eff_ts,
            )
            entry = RecapHistoryEntry(
                entry_id=eid,
                game_id=eff_gid,
                queue_id=eff_qid,
                played_at_ms=eff_ts,
                recap=stored_recap,
            )
            filtered = [
                existing
                for existing in self._entries
                if existing.entry_id != eid and (eff_gid <= 0 or existing.game_id != eff_gid)
            ]
            self._entries = [entry, *filtered][: self._max_entries]
            self._save_locked()
            return entry

    def update_entry_recap(self, entry_id: str, refreshed: MatchRecapData) -> bool:
        target_id = str(entry_id or "").strip()
        if not target_id:
            return False
        with self._lock:
            for idx, cur in enumerate(self._entries):
                if cur.entry_id == target_id:
                    updated_recap = replace(
                        refreshed,
                        game_id=cur.game_id if cur.game_id > 0 else refreshed.game_id,
                        queue_id=cur.queue_id,
                        played_at_ms=cur.played_at_ms if cur.played_at_ms > 0 else refreshed.played_at_ms,
                    )
                    self._entries[idx] = RecapHistoryEntry(
                        entry_id=cur.entry_id,
                        game_id=cur.game_id,
                        queue_id=cur.queue_id,
                        played_at_ms=cur.played_at_ms,
                        recap=updated_recap,
                    )
                    self._save_locked()
                    return True
            return False

    def delete_entry(self, entry_id: str) -> bool:
        target_id = str(entry_id or "").strip()
        if not target_id:
            return False
        with self._lock:
            before = len(self._entries)
            self._entries = [e for e in self._entries if e.entry_id != target_id]
            if len(self._entries) == before:
                return False
            self._save_locked()
            return True

    def clear(self) -> None:
        with self._lock:
            self._entries = []
            self._save_locked()
