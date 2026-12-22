"""Leaf availability policy for pure Snowball (Mark/Dash) augments."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from hex_helper.game.live_client import _normalize_summoner_spell

SNOWBALL_SPELL_IDS: frozenset[str] = frozenset({"32", "39"})
PURE_SNOWBALL_AUGMENT_IDS: frozenset[str] = frozenset({"1329", "1358", "1392", "2088"})


def has_snowball_spell(
    summoner_spells: Sequence[str | Mapping[str, Any]] | None,
) -> bool | None:
    """Return True if Snowball is equipped, False if non-empty spells omit it, else None."""
    if not summoner_spells:
        return None
    saw_non_empty = False
    for entry in summoner_spells:
        if isinstance(entry, Mapping):
            raw_id = str(entry.get("id") or entry.get("spell_id") or "").strip()
            disp = str(entry.get("displayName") or entry.get("name") or "").strip()
            raw_key = str(entry.get("rawDisplayName") or "").strip()
            if not (raw_id or disp or raw_key):
                continue
            saw_non_empty = True
            if raw_id in SNOWBALL_SPELL_IDS:
                return True
            if _normalize_summoner_spell({"displayName": disp, "rawDisplayName": raw_key}) == "雪球":
                return True
        else:
            token = str(entry or "").strip()
            if not token:
                continue
            saw_non_empty = True
            if token in SNOWBALL_SPELL_IDS:
                return True
            if _normalize_summoner_spell({"displayName": token, "rawDisplayName": token}) == "雪球":
                return True
    return False if saw_non_empty else None


def evaluate_snowball_availability(
    augment_id: str | int,
    summoner_spells: Sequence[str | Mapping[str, Any]] | None,
) -> tuple[float, str, str]:
    """Return `(penalty, short_tag, reason)` for pure Snowball augments when Snowball is absent."""
    if (
        has_snowball_spell(summoner_spells) is False
        and str(augment_id).strip() in PURE_SNOWBALL_AUGMENT_IDS
    ):
        return -35.0, "未带雪球", "未携带雪球召唤师技能，该强化无法触发"
    return 0.0, "", ""
