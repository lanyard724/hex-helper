"""Single-source-of-truth Heartsteel (3084) enemy frontline density & comp-aware policy."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from hex_helper.data.provider import HeroStat, ItemRecStat
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.curve_calibration import NON_MARKSMAN_RANGED_HERO_IDS

HEARTSTEEL_ITEM_ID = "3084"
HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS: frozenset[str] = frozenset(
    {
        "1152",  # 钢化你心
        "1353",  # 坦克引擎
        "1002",  # 尖端发明家
        "1041",  # 歌利亚巨人
        "1204",  # 叠角龙
        "1181",  # 重量级打击手
        "1001",  # 泰坦的坚决
    }
)

# Tencent roles tag these ranged AP/hybrid champions with assassin/fighter; keep them ranged.
_RANGED_HYBRID_HERO_IDS: frozenset[str] = frozenset({"7", "8", "60", "76", "103", "893"})
# Melee champions whose Tencent roles omit tank/fighter/assassin or list mage before assassin.
_MELEE_ENGAGE_OVERRIDE_IDS: frozenset[str] = frozenset({"497", "517"})
# Semi-ranged juggernauts / engage supports who consistently fight at Heartsteel frontline range.
_SEMI_RANGED_FRONTLINE_HERO_IDS: frozenset[str] = frozenset({"6", "50", "150", "497"})


def _team_comp_tank_ids() -> tuple[frozenset[str], frozenset[str]]:
    # Lazy import breaks the module-load cycle: team_comp -> matchup_optimizer -> heartsteel_policy.
    from hex_helper.scoring.team_comp import (
        _ENGAGE_TANK_HERO_IDS,
        _JUGGERNAUT_HERO_IDS,
        _WARDEN_TANK_HERO_IDS,
    )

    return _ENGAGE_TANK_HERO_IDS | _WARDEN_TANK_HERO_IDS, _JUGGERNAUT_HERO_IDS


def _call_store_with_band(store: Any, method_name: str, arg: str, band_mode: str) -> Any:
    fn = getattr(store, method_name, None)
    if not callable(fn):
        return None
    try:
        return fn(arg, band_mode=band_mode)
    except TypeError:
        return fn(arg)


def _classify_hero_combat_role(store: DataStore, hid: str) -> tuple[bool, bool, frozenset[str]]:
    """Return (is_melee, is_hero_frontline, roles) for a normalized hero_id."""
    static = getattr(store, "static", None)
    raw_roles = getattr(static, "hero_roles", {}).get(hid, ()) if static is not None else ()
    roles = frozenset(str(r).strip().lower() for r in raw_roles if str(r).strip())
    raw_def = getattr(static, "hero_defense", {}).get(hid, 0) if static is not None else 0
    defense = int(raw_def or 0)

    engage_ids, juggernaut_ids = _team_comp_tank_ids()
    is_core_frontline = hid in engage_ids or hid in juggernaut_ids

    if is_core_frontline or hid in _MELEE_ENGAGE_OVERRIDE_IDS:
        is_melee = True
    elif (
        "marksman" in roles
        or hid in NON_MARKSMAN_RANGED_HERO_IDS
        or hid in _RANGED_HYBRID_HERO_IDS
    ):
        is_melee = False
    elif roles & {"tank", "fighter", "assassin"}:
        is_melee = True
    else:
        is_melee = False

    is_frontline = (
        is_core_frontline
        or hid in _SEMI_RANGED_FRONTLINE_HERO_IDS
        or ("tank" in roles and is_melee)
        or ("fighter" in roles and is_melee and defense >= 5)
    )
    return is_melee, is_frontline, roles


def classify_enemy_frontline_counts(
    store: DataStore,
    enemies: Sequence[PlayerLiveInfo],
) -> tuple[int, int]:
    """Return (enemy_melee_count, enemy_frontline_count) at 00:00 and after item purchases."""
    enemy_melee_count = 0
    enemy_frontline_count = 0

    for p in enemies:
        p_armor = 0.0
        p_hp = 0.0
        for raw_iid in getattr(p, "item_ids", ()) or ():
            iid = str(raw_iid or "").strip()
            if not iid:
                continue
            norm = normalize_item_id(iid)
            info = store.get_item_info(iid)
            if not info.stats and norm and norm != iid:
                info = store.get_item_info(norm)
            st = info.stats or {}
            p_armor += float(st.get("FlatArmorMod", 0.0) or 0.0)
            p_hp += float(st.get("FlatHPPoolMod", 0.0) or 0.0)

        hero = store.find_hero_by_name(p.champion_name) or store.find_hero_by_name(
            p.raw_champion_name
        )
        hid = str(hero.hero_id).strip() if hero is not None else ""
        if hid:
            is_melee, is_hero_frontline, _ = _classify_hero_combat_role(store, hid)
        else:
            is_melee = False
            is_hero_frontline = False

        is_frontline = is_hero_frontline or (p_armor >= 60.0 or p_hp >= 750.0)
        if is_melee:
            enemy_melee_count += 1
        if is_frontline:
            enemy_frontline_count += 1

    return enemy_melee_count, enemy_frontline_count


def is_natural_heartsteel_hero(
    store: DataStore,
    hero_id: str | int | None,
    profile: str,
    *,
    band_mode: str = "all",
) -> bool:
    """Return True iff hero is a melee/frontline champion whose dataset Heartsteel stats hold."""
    hid = str(hero_id or "").strip()
    if not hid or store is None:
        return False

    prof = str(profile or "").strip().upper()
    is_melee, is_frontline, roles = _classify_hero_combat_role(store, hid)
    engage_ids, juggernaut_ids = _team_comp_tank_ids()
    is_core_frontline = hid in engage_ids or hid in juggernaut_ids

    if roles and not is_melee and not is_frontline:
        return False
    if not (
        is_frontline
        or is_core_frontline
        or (is_melee and bool(roles & {"tank", "fighter"}))
        or (
            prof == "TANK"
            and hid not in NON_MARKSMAN_RANGED_HERO_IDS
            and hid not in _RANGED_HYBRID_HERO_IDS
        )
    ):
        return False

    hero: HeroStat | None = _call_store_with_band(store, "get_hero", hid, band_mode)
    if hero is None or int(getattr(hero, "games", 0) or 0) <= 0:
        return False

    denom_raw = _call_store_with_band(store, "get_equipment_rec_hero_games", hid, band_mode)
    denom = (
        int(denom_raw or 0)
        if isinstance(denom_raw, (int, float)) and not isinstance(denom_raw, bool)
        else 0
    )
    if denom <= 0:
        return False

    recs = _call_store_with_band(store, "get_hero_item_recs", hid, band_mode)
    if not isinstance(recs, dict) or not recs:
        return False

    best_rec: ItemRecStat | None = None
    for raw_iid, rec in recs.items():
        if normalize_item_id(raw_iid) != HEARTSTEEL_ITEM_ID:
            continue
        if best_rec is None or int(getattr(rec, "games", 0) or 0) > int(
            getattr(best_rec, "games", 0) or 0
        ):
            best_rec = rec

    if best_rec is None or int(getattr(best_rec, "games", 0) or 0) <= 0:
        return False

    equip_wr_raw = _call_store_with_band(store, "get_equipment_rec_hero_win_rate", hid, band_mode)
    base_wr = (
        float(equip_wr_raw)
        if isinstance(equip_wr_raw, (int, float))
        and not isinstance(equip_wr_raw, bool)
        and 0.05 <= float(equip_wr_raw) <= 0.95
        else float(hero.win_rate)
    )
    pr = float(best_rec.games) / float(denom)
    wr_delta = float(best_rec.win_rate) - base_wr
    return (pr + 1e-9 >= 0.08) and (wr_delta + 1e-9 >= -0.015)


def compute_heartsteel_comp_adjustment(
    store: DataStore,
    hero_id: str | int | None,
    profile: str,
    selected_augments: Sequence[str],
    my_items: Sequence[str],
    owned_complete_count: int,
    enemy_frontline_count: int,
    enemy_melee_count: int,
    enemy_count: int,
    *,
    invested_credit: int = 0,
    band_mode: str = "all",
) -> tuple[float, bool, str, str]:
    """Compute comp-aware Heartsteel (3084) score delta, core-suppression flag, tag, and reason."""
    if enemy_count < 3 or invested_credit >= 1200:
        return 0.0, False, "", ""

    aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}

    if enemy_frontline_count <= 1 and enemy_melee_count <= 1 and owned_complete_count <= 1:
        if aug_set & HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS:
            return 0.0, False, "", ""
        if enemy_frontline_count <= 0 and enemy_melee_count <= 0:
            return (
                -6.8,
                True,
                "无前排慎出钢",
                "敌方全脆皮缺前排且无核心叠钢海克斯，首件转出抗性/功能装",
            )
        return (
            -5.4,
            True,
            "无前排慎出钢",
            "敌方前排偏少且无核心叠钢海克斯，首件转出抗性/功能装",
        )

    if owned_complete_count == 0 and is_natural_heartsteel_hero(
        store, hero_id, profile, band_mode=band_mode
    ):
        if enemy_frontline_count >= 4:
            return (
                3.6,
                False,
                "多前排易叠钢",
                f"敌方{enemy_frontline_count}名前排易触发叠层，首件推荐心之钢",
            )
        if enemy_frontline_count == 3:
            return (
                3.0,
                False,
                "多前排易叠钢",
                "敌方3名前排易触发叠层，首件推荐心之钢",
            )
        if enemy_frontline_count == 2:
            return (
                1.4,
                False,
                "多前排易叠钢",
                "敌方双前排易叠层，心之钢收益提升",
            )

    return 0.0, False, "", ""
