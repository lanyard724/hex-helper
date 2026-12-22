"""Routine death gating helpers: core enemy threat item detection, complete-item count, and 0ms short-circuit."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.matchup_optimizer import (
    SHIELD_ITEM_IDS,
    TIER2_BOOT_IDS,
    TRINKET_AND_FREE_ITEM_IDS,
    is_valid_plan_item,
)
from hex_helper.scoring.threat_analyzer import (
    ALL_GW_ITEM_IDS,
    GRIEVOUS_WOUNDS_ITEMS,
    HEAL_ITEM_IDS,
)

# Core survival/defensive enemy complete items & anti-burst counters beyond heal/shield sets
CORE_SURVIVAL_THREAT_ITEM_IDS: frozenset[str] = frozenset(
    {
        "3157",  # 中娅沙漏
        "3102",  # 女妖面纱
        "3026",  # 守护天使
        "3139",  # 水银弯刀
        "3140",  # 水银饰带
        "3156",  # 玛莫提乌斯之噬
        "3053",  # 斯特拉克的挑战护手
        "3075",  # 荆棘之甲
        "3110",  # 冰霜之心
        "3143",  # 兰顿之兆
        "2504",  # 败魔
        "3065",  # 振奋盔甲
        "4401",  # 自然之力
        "3083",  # 狂徒铠甲
        "3084",  # 心之钢
    }
)

CORE_ENEMY_THREAT_ITEM_IDS: frozenset[str] = (
    HEAL_ITEM_IDS
    | ALL_GW_ITEM_IDS
    | GRIEVOUS_WOUNDS_ITEMS
    | SHIELD_ITEM_IDS
    | CORE_SURVIVAL_THREAT_ITEM_IDS
)


def parse_enemy_sig_items(sig: str) -> dict[str, set[str]]:
    """Parse HexStateMachine._enemy_build_signature string into {champion_name: {normalized_item_ids}}."""
    out: dict[str, set[str]] = {}
    raw = (sig or "").strip()
    if not raw:
        return out
    for seg in raw.split("|"):
        seg_s = seg.strip()
        if not seg_s:
            continue
        if ":" in seg_s:
            champ, items_csv = seg_s.split(":", 1)
        else:
            champ, items_csv = seg_s, ""
        bucket = out.setdefault(champ.strip(), set())
        for tok in items_csv.split(","):
            t = tok.strip()
            if t:
                bucket.add(normalize_item_id(t))
    return out


def _is_core_enemy_threat_item(item_id: str, store: Any = None) -> bool:
    nid = normalize_item_id(item_id)
    if not nid:
        return False
    if nid in CORE_ENEMY_THREAT_ITEM_IDS or item_id in CORE_ENEMY_THREAT_ITEM_IDS:
        return True
    if store is None:
        return False
    get_info = getattr(store, "get_item_info", None)
    if not callable(get_info):
        return False
    info = get_info(nid)
    if info is None:
        return False
    if bool(getattr(info, "has_grievous", False)) or bool(getattr(info, "has_shield_break", False)):
        return True
    gold = int(getattr(info, "gold", 0) or 0)
    if gold < 2200:
        return False
    stats = getattr(info, "stats", None) or {}
    tags = tuple(getattr(info, "tags", None) or ())
    if (
        float(stats.get("FlatArmorMod", 0.0) or 0.0) >= 35.0
        or float(stats.get("FlatSpellBlockMod", 0.0) or 0.0) >= 35.0
        or float(stats.get("FlatHPPoolMod", 0.0) or 0.0) >= 400.0
    ):
        return True
    return "Armor" in tags or "SpellBlock" in tags


def has_core_enemy_threat_item_change(
    prev_sig: str,
    cur_sig: str,
    store: Any = None,
) -> bool:
    """Return True iff any enemy newly added a core defense, heal, grievous wounds, or shield threat item."""
    if (prev_sig or "") == (cur_sig or ""):
        return False
    prev_map = parse_enemy_sig_items(prev_sig)
    cur_map = parse_enemy_sig_items(cur_sig)
    for champ, cur_items in cur_map.items():
        added = cur_items - prev_map.get(champ, set())
        for iid in added:
            if _is_core_enemy_threat_item(iid, store=store):
                return True
    return False


def count_owned_complete_items(
    item_ids: Iterable[str | int] | None,
    store: Any = None,
) -> int:
    """Count completed equipment items owned by player (excluding Tier-2 boots and consumables/trinkets)."""
    if not item_ids:
        return 0
    has_static = bool(
        store is not None
        and getattr(store, "static", None) is not None
        and getattr(store.static, "items", None)
    )
    count = 0
    for raw in item_ids:
        raw_iid = str(raw or "").strip()
        if not raw_iid:
            continue
        nid = normalize_item_id(raw_iid)
        if raw_iid in TRINKET_AND_FREE_ITEM_IDS or nid in TRINKET_AND_FREE_ITEM_IDS:
            continue
        if raw_iid in TIER2_BOOT_IDS or nid in TIER2_BOOT_IDS:
            continue
        if has_static:
            if is_valid_plan_item(store, raw_iid):
                count += 1
        elif (nid.isdigit() and int(nid) >= 2500) or (raw_iid.isdigit() and int(raw_iid) >= 2500):
            count += 1
    return count


def should_short_circuit_routine_death(
    *,
    enemy_changed: bool,
    falling_behind: bool,
    owned_complete_count: int,
    has_latest_advice: bool,
) -> bool:
    """Return True to short-circuit routine midgame death locally when advice already covers the locked route."""
    return bool(
        has_latest_advice
        and (not enemy_changed)
        and (not falling_behind)
        and int(owned_complete_count) < 5
    )
