"""Passive in-memory Slot 1/2/3 completed item tracker fed by Live Client Data 2999 snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Sequence

from hex_helper.aram_elo.timeline_items import CompletedItemCatalog, canonicalize_item_id


@dataclass
class _HeroSlotHistory:
    ordered_items: list[tuple[str, float]] = field(default_factory=list)
    active_items: set[str] = field(default_factory=set)


class LiveSlotOrderTracker:
    """Passively reconstruct chronological Slot 1/2/3 completed items from existing 2999 polls."""

    def __init__(
        self,
        *,
        catalog: CompletedItemCatalog | None = None,
        undo_grace_s: float = 25.0,
        max_tracked_items: int = 6,
    ) -> None:
        self._catalog = catalog or CompletedItemCatalog.default()
        self._undo_grace_s = max(0.0, float(undo_grace_s))
        self._max_items = max(3, int(max_tracked_items))
        self._lock = threading.Lock()
        self._by_key: dict[tuple[int, str], _HeroSlotHistory] = {}
        self._ambiguous_keys: set[tuple[int, str]] = set()

    def reset(self) -> None:
        """Clear all tracked item history for a new match."""
        with self._lock:
            self._by_key.clear()
            self._ambiguous_keys.clear()

    def set_catalog(self, catalog: CompletedItemCatalog) -> None:
        """Update the completed legendary catalog used to filter live items."""
        with self._lock:
            self._catalog = catalog

    def observe_players(
        self,
        players: Sequence[tuple[int, str, Sequence[str]]],
        game_time_s: float,
    ) -> None:
        """Record newly completed items per unique (team_id, hero_id) with quick-undo rollback."""
        now_s = max(0.0, float(game_time_s or 0.0))
        grouped: dict[tuple[int, str], list[list[str]]] = {}
        for team_id, hero_id, raw_items in players:
            tid = int(team_id)
            hid = str(hero_id or "").strip()
            if tid not in (100, 200) or not hid:
                continue
            owned_ordered: list[str] = []
            seen_owned: set[str] = set()
            for raw_iid in raw_items or ():
                cid = canonicalize_item_id(raw_iid)
                if cid and cid not in seen_owned and self._catalog.is_completed_legendary(cid):
                    seen_owned.add(cid)
                    owned_ordered.append(cid)
            grouped.setdefault((tid, hid), []).append(owned_ordered)

        with self._lock:
            for key, snapshots in grouped.items():
                if len(snapshots) != 1:
                    self._ambiguous_keys.add(key)
                    continue
                if key in self._ambiguous_keys:
                    continue
                owned_ordered = snapshots[0]
                owned = set(owned_ordered)
                st = self._by_key.setdefault(key, _HeroSlotHistory())

                disappeared = st.active_items - owned
                if disappeared:
                    st.ordered_items = [
                        (cid, seen_s)
                        for cid, seen_s in st.ordered_items
                        if not (cid in disappeared and (now_s - seen_s) <= self._undo_grace_s)
                    ]

                existing_cids = {cid for cid, _ in st.ordered_items}
                for cid in owned_ordered:
                    if cid not in existing_cids and len(st.ordered_items) < self._max_items:
                        st.ordered_items.append((cid, now_s))
                        existing_cids.add(cid)
                st.active_items = owned

    def export_slot1_2_3_map(self) -> dict[tuple[int, str], tuple[str, ...]]:
        """Return chronological first-3 completed item IDs per unambiguous (team_id, hero_id)."""
        with self._lock:
            return {
                key: tuple(cid for cid, _ in st.ordered_items[:3])
                for key, st in self._by_key.items()
                if key not in self._ambiguous_keys and st.ordered_items
            }
