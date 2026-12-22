"""First-principles combat math, tempo curve, and team-aware item policy helpers.

Leaf scoring module: never imports ``matchup_optimizer`` or ``team_comp`` to prevent
circular import chains. Reuses ``SUPPORT_TANK_AURA_ITEM_IDS``, ``normalize_item_id``,
and ``HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS`` as single sources of truth.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from hex_helper.data.provider import ItemStaticInfo
from hex_helper.data.special_builds import SUPPORT_TANK_AURA_ITEM_IDS
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.heartsteel_policy import HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS

WITS_END_ITEM_ID: str = "3091"
WITS_END_NATURAL_WHITELIST_HERO_IDS: frozenset[str] = frozenset({"55", "429", "203", "200", "67"})
BLACK_CLEAVER_STACKER_HERO_IDS: frozenset[str] = frozenset(
    {"5", "6", "58", "62", "77", "86", "120", "122", "141", "164", "235", "240", "254", "266", "875"}
)
ULT_ENGAGE_ZEKE_HERO_IDS: frozenset[str] = frozenset(
    {"3", "12", "32", "54", "57", "79", "89", "111", "113", "154", "497", "516"}
)
CDR_HUNGRY_CONTROL_TANK_HERO_IDS: frozenset[str] = frozenset(
    {"12", "32", "54", "57", "89", "111", "113", "201", "412", "497", "526"}
)
BANDLEPIPES_SLOW_CC_HERO_IDS: frozenset[str] = frozenset(
    {"12", "32", "53", "54", "57", "78", "79", "89", "98", "111", "113", "154", "201", "412", "497", "516", "526"}
)
SELF_SUSTAIN_SPIRIT_VISAGE_HERO_IDS: frozenset[str] = frozenset(
    {
        "2",
        "5",
        "8",
        "19",
        "36",
        "48",
        "50",
        "57",
        "75",
        "77",
        "82",
        "106",
        "120",
        "131",
        "154",
        "157",
        "223",
        "266",
        "420",
        "516",
        "517",
        "777",
        "875",
        "897",
    }
)
SELFISH_NO_PEEL_JUGGERNAUT_IDS: frozenset[str] = frozenset(
    {"36", "48", "75", "77", "82", "83", "86", "102", "122", "240", "420", "875"}
)
ENCHANTER_ALLY_HERO_IDS: frozenset[str] = frozenset(
    {"16", "26", "37", "40", "43", "117", "147", "267", "350", "497", "526", "888", "902"}
)
AS_DEPENDENT_CARRY_HERO_IDS: frozenset[str] = frozenset(
    {
        "11",
        "15",
        "18",
        "21",
        "22",
        "23",
        "29",
        "51",
        "67",
        "96",
        "110",
        "119",
        "145",
        "157",
        "200",
        "203",
        "221",
        "222",
        "236",
        "429",
        "498",
        "523",
        "777",
        "901",
    }
)
DIVE_BURST_THREAT_HERO_IDS: frozenset[str] = frozenset(
    {
        "7",
        "11",
        "24",
        "38",
        "39",
        "55",
        "59",
        "62",
        "64",
        "76",
        "84",
        "91",
        "105",
        "107",
        "120",
        "121",
        "131",
        "141",
        "157",
        "164",
        "238",
        "245",
        "246",
        "254",
        "266",
        "517",
        "518",
        "777",
        "799",
        "887",
        "950",
    }
)
MIXED_MAGIC_MARKSMAN_HERO_IDS: frozenset[str] = frozenset({"17", "96", "145"})
TEMPO_EARLY_SPIKE_ITEM_IDS: frozenset[str] = frozenset(
    {"2517", "2524", "3050", "3074", "3109", "3177", "3190", "6333", "6698"}
)
ARAM_UNAVAILABLE_ITEM_IDS: frozenset[str] = frozenset({"3026"})
WARMOG_SLOT1_HP_EXEMPT_AUGMENTS: frozenset[str] = frozenset({"1013", "1041", "1353", "1056"})

_ENCHANTER_ITEM_IDS: frozenset[str] = frozenset({"6617", "3107", "3504", "6616", "2526"})
_NON_LETHALITY_ARMOR_PEN_IDS: frozenset[str] = frozenset(
    {"3033", "3035", "3036", "3042", "3071", "3302", "6694"}
)
_MELEE_ONLY_TEMPO_SPIKE_ITEM_IDS: frozenset[str] = frozenset({"6333", "3074", "6698", "2517"})
_PERCENT_PEN_ITEM_IDS: frozenset[str] = frozenset({"3036", "3033", "6694"})
_PHYSICAL_SHRED_ITEM_IDS: frozenset[str] = frozenset({"3036", "3033", "6694", "3071", "3035", "3153"})

__all__ = [
    "ARAM_UNAVAILABLE_ITEM_IDS",
    "AS_DEPENDENT_CARRY_HERO_IDS",
    "BANDLEPIPES_SLOW_CC_HERO_IDS",
    "BLACK_CLEAVER_STACKER_HERO_IDS",
    "CDR_HUNGRY_CONTROL_TANK_HERO_IDS",
    "DIVE_BURST_THREAT_HERO_IDS",
    "ENCHANTER_ALLY_HERO_IDS",
    "MIXED_MAGIC_MARKSMAN_HERO_IDS",
    "QuantMatchContext",
    "SELFISH_NO_PEEL_JUGGERNAUT_IDS",
    "SELF_SUSTAIN_SPIRIT_VISAGE_HERO_IDS",
    "TEMPO_EARLY_SPIKE_ITEM_IDS",
    "ULT_ENGAGE_ZEKE_HERO_IDS",
    "WARMOG_SLOT1_HP_EXEMPT_AUGMENTS",
    "WITS_END_ITEM_ID",
    "WITS_END_NATURAL_WHITELIST_HERO_IDS",
    "classify_hybrid_damage_lean",
    "compute_ally_aware_tank_utility_candidates_and_bonus",
    "compute_armor_ehp_decay_factor",
    "compute_armor_mitigation_factor",
    "compute_core_build_quality_weight",
    "effective_core_build_win_rate",
    "compute_mr_ehp_decay_factor",
    "compute_mr_ehp_tier_adjustment",
    "compute_pen_vs_bork_shred_adjustment",
    "compute_tempo_curve_adjustment",
    "extract_quant_match_context",
    "is_mage_hp_ap_item",
    "is_zero_ad_hp_as_item_blocked",
]


@dataclass(frozen=True)
class QuantMatchContext:
    ally_has_enchanter: bool = False
    ally_as_carry_count: int = 0
    ally_squishy_count: int = 0
    enemy_dive_count: int = 0
    enemy_burst_count: int = 0
    kills_per_min: float = 0.0
    tempo_pressure: float = 0.35


def _clamp(lo: float, hi: float, val: float) -> float:
    return max(lo, min(hi, val))


def _resolve_hero_id(store: DataStore | None, player: PlayerLiveInfo) -> str:
    if store is None:
        return ""
    hero = store.find_hero_by_name(player.champion_name) or store.find_hero_by_name(
        player.raw_champion_name
    )
    return str(hero.hero_id).strip() if hero is not None else ""


def _lookup_item_info(store: DataStore, raw_iid: str) -> tuple[str, ItemStaticInfo]:
    iid = str(raw_iid or "").strip()
    nid = normalize_item_id(iid)
    info = store.get_item_info(iid)
    if not info.stats and nid and nid != iid:
        fallback = store.get_item_info(nid)
        if fallback.stats or fallback.tags:
            info = fallback
    return nid, info


def _is_complete_non_boot(info: ItemStaticInfo) -> bool:
    tags = set(info.tags or ())
    if "Boots" in tags:
        return False
    return info.category == "complete_equipment" or int(info.gold or 0) >= 2200


def _is_pure_tank_item(info: ItemStaticInfo) -> bool:
    if not _is_complete_non_boot(info):
        return False
    st = info.stats or {}
    ad = float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0)
    ap = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
    hp = float(st.get("FlatHPPoolMod", 0.0) or 0.0)
    armor = float(st.get("FlatArmorMod", 0.0) or 0.0)
    mr = float(st.get("FlatSpellBlockMod", 0.0) or 0.0)
    if ad > 0.0 or ap > 0.0:
        return False
    return armor >= 30.0 or mr >= 30.0 or hp >= 350.0 or (hp >= 200.0 and (armor > 0.0 or mr > 0.0))


def is_mage_hp_ap_item(info: ItemStaticInfo | None) -> bool:
    if info is None or not _is_complete_non_boot(info):
        return False
    st = info.stats or {}
    ap = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
    hp = float(st.get("FlatHPPoolMod", 0.0) or 0.0)
    armor = float(st.get("FlatArmorMod", 0.0) or 0.0)
    mr = float(st.get("FlatSpellBlockMod", 0.0) or 0.0)
    return ap >= 40.0 and hp > 0.0 and armor <= 0.0 and mr <= 0.0


def classify_hybrid_damage_lean(
    store: DataStore | None,
    my_items: Sequence[str | int],
) -> str:
    if store is None:
        return "MIXED"
    total_ap = 0.0
    total_ad = 0.0
    pure_ap_complete = 0
    pure_ad_complete = 0
    for raw_iid in my_items:
        iid_str = str(raw_iid or "").strip()
        if not iid_str:
            continue
        _, info = _lookup_item_info(store, iid_str)
        st = info.stats or {}
        ap = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
        ad = float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0)
        total_ap += ap
        total_ad += ad
        if _is_complete_non_boot(info):
            if ap >= 40.0 and ad <= 0.0:
                pure_ap_complete += 1
            elif ad >= 25.0 and ap <= 0.0:
                pure_ad_complete += 1
    if pure_ap_complete >= 2 and pure_ad_complete == 0:
        return "AP"
    if pure_ad_complete >= 2 and pure_ap_complete == 0:
        return "AD"
    if total_ap + total_ad <= 0.0:
        return "MIXED"
    if total_ap >= max(80.0, total_ad * 1.6):
        return "AP"
    if total_ad >= max(60.0, total_ap * 1.2):
        return "AD"
    return "MIXED"


def _is_burst_or_lethality_item(nid: str, info: ItemStaticInfo) -> bool:
    if not _is_complete_non_boot(info):
        return False
    tags = set(info.tags or ())
    st = info.stats or {}
    ap = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
    hp = float(st.get("FlatHPPoolMod", 0.0) or 0.0)
    mp = float(st.get("FlatMPPoolMod", 0.0) or 0.0)
    armor = float(st.get("FlatArmorMod", 0.0) or 0.0)
    mr = float(st.get("FlatSpellBlockMod", 0.0) or 0.0)
    aspd = float(st.get("PercentAttackSpeedMod", 0.0) or 0.0)
    is_ap_burst = (
        "SpellDamage" in tags
        and ap >= 80.0
        and hp <= 0.0
        and armor <= 0.0
        and mr <= 0.0
        and "ManaRegen" not in tags
        and "AttackSpeed" not in tags
        and ("MagicPenetration" in tags or ap >= 100.0)
    )
    is_lethality = (
        "ArmorPenetration" in tags
        and "CriticalStrike" not in tags
        and "SpellDamage" not in tags
        and nid not in _NON_LETHALITY_ARMOR_PEN_IDS
        and hp <= 300.0
        and mp <= 0.0
        and aspd <= 0.0
    )
    return is_ap_burst or is_lethality


def extract_quant_match_context(
    store: DataStore | None,
    allies: Sequence[PlayerLiveInfo],
    enemies: Sequence[PlayerLiveInfo],
    my_hero_id: str | int,
    game_time: float = 0.0,
) -> QuantMatchContext:
    my_hid = str(my_hero_id or "").strip()
    ally_has_enchanter = False
    ally_as_carry_count = 0
    ally_squishy_count = 0

    for player in allies:
        hid = _resolve_hero_id(store, player)
        if my_hid and hid == my_hid:
            continue
        raw_items = getattr(player, "item_ids", ()) or ()
        norm_items = [normalize_item_id(x) for x in raw_items if str(x or "").strip()]
        if any(nid in _ENCHANTER_ITEM_IDS for nid in norm_items):
            ally_has_enchanter = True
        if not hid:
            continue
        if hid in ENCHANTER_ALLY_HERO_IDS:
            ally_has_enchanter = True
        if hid in AS_DEPENDENT_CARRY_HERO_IDS:
            ally_as_carry_count += 1
        if hid not in CDR_HUNGRY_CONTROL_TANK_HERO_IDS and hid not in SELFISH_NO_PEEL_JUGGERNAUT_IDS:
            pure_tank_count = 0
            if store is not None:
                for raw_iid in raw_items:
                    if not str(raw_iid or "").strip():
                        continue
                    _, info = _lookup_item_info(store, raw_iid)
                    if _is_pure_tank_item(info):
                        pure_tank_count += 1
            if pure_tank_count < 2:
                ally_squishy_count += 1

    enemy_dive_count = 0
    enemy_burst_count = 0
    for enemy in enemies:
        hid = _resolve_hero_id(store, enemy)
        is_dive = bool(hid and hid in DIVE_BURST_THREAT_HERO_IDS)
        if is_dive:
            enemy_dive_count += 1
        has_burst_build = False
        if store is not None:
            for raw_iid in getattr(enemy, "item_ids", ()) or ():
                if not str(raw_iid or "").strip():
                    continue
                nid, info = _lookup_item_info(store, raw_iid)
                if _is_burst_or_lethality_item(nid, info):
                    has_burst_build = True
                    break
        if is_dive or has_burst_build:
            enemy_burst_count += 1

    gt = float(game_time or 0.0)
    if gt < 60.0:
        kills_per_min = 0.0
    else:
        total_kills = sum(
            max(0, int(getattr(p, "kills", 0) or 0)) for p in (*allies, *enemies)
        )
        kills_per_min = total_kills / max(1.0, gt / 60.0)

    kill_term = min(0.40, max(0.0, (kills_per_min - 2.0) * 0.10)) if gt >= 120.0 else 0.0
    burst_term = min(0.25, max(0, enemy_burst_count - 1) * 0.08)
    tempo_pressure = _clamp(0.0, 1.0, 0.35 + kill_term + burst_term)

    return QuantMatchContext(
        ally_has_enchanter=ally_has_enchanter,
        ally_as_carry_count=ally_as_carry_count,
        ally_squishy_count=ally_squishy_count,
        enemy_dive_count=enemy_dive_count,
        enemy_burst_count=enemy_burst_count,
        kills_per_min=round(kills_per_min, 4),
        tempo_pressure=round(tempo_pressure, 4),
    )


def effective_core_build_win_rate(
    games: int,
    win_rate: float,
    *,
    prior_games: float = 25.0,
    prior_wr: float = 0.50,
) -> float:
    """Empirical-Bayes smooth small-sample (<200g) core-build win rates so 3-5g outliers cannot hijack best_wr."""
    g = int(games or 0)
    wr = float(win_rate)
    if g <= 0 or g >= 200:
        return wr
    return (wr * g + prior_games * prior_wr) / (g + prior_games)


def compute_core_build_quality_weight(games: int, win_rate: float, best_win_rate: float) -> float:
    sample_damp = min(1.0, max(0, games) / 200.0)
    return (
        (max(1, games) ** 0.35)
        * math.exp(22.0 * min(0.0, float(win_rate) - float(best_win_rate)))
        * max(0.05, sample_damp)
    )


def is_zero_ad_hp_as_item_blocked(
    item_info: ItemStaticInfo | None,
    item_id: str,
    profile: str,
    hero_id: str,
    *,
    allow_off_profile: bool = False,
) -> bool:
    nid = normalize_item_id(item_id)
    prof = str(profile or "").strip().upper()
    if (
        allow_off_profile
        or prof in ("AD", "HYBRID")
        or str(hero_id).strip() in WITS_END_NATURAL_WHITELIST_HERO_IDS
    ):
        return False
    if prof in ("AP", "SUPPORT", "TANK"):
        if nid == WITS_END_ITEM_ID:
            return True
        if item_info is not None:
            st = item_info.stats or {}
            if (
                float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0) <= 0.0
                and float(st.get("FlatMagicDamageMod", 0.0) or 0.0) <= 0.0
                and float(st.get("FlatHPPoolMod", 0.0) or 0.0) <= 0.0
                and float(st.get("FlatArmorMod", 0.0) or 0.0) <= 0.0
                and float(st.get("PercentAttackSpeedMod", 0.0) or 0.0) > 0.0
                and (
                    float(st.get("FlatSpellBlockMod", 0.0) or 0.0) > 0.0
                    or float(st.get("FlatCritChanceMod", 0.0) or 0.0) > 0.0
                )
            ):
                return True
    return False


def compute_armor_mitigation_factor(armor: float) -> float:
    return 100.0 / (100.0 + max(0.0, float(armor)))


def _compute_resistance_ehp_decay(
    owned_count: int,
    *,
    profile: str,
    survival_emergency: bool = False,
) -> float:
    cnt = max(0, int(owned_count or 0))
    if str(profile or "").strip().upper() == "TANK":
        if cnt == 0:
            base = 1.00
        elif cnt == 1:
            base = 0.75
        elif cnt == 2:
            base = 0.40
        elif cnt == 3:
            base = 0.15
        else:
            base = 0.08
        if survival_emergency and cnt >= 3:
            return max(base, 0.25)
        return base
    if cnt == 0:
        base = 1.00
    elif cnt == 1:
        base = 0.20
    else:
        base = 0.08
    if survival_emergency:
        if cnt == 1:
            return max(base, 0.35)
        if cnt >= 2:
            return max(base, 0.15)
    return base


def compute_armor_ehp_decay_factor(
    owned_armor_count: int,
    *,
    profile: str,
    survival_emergency: bool = False,
) -> float:
    return _compute_resistance_ehp_decay(
        owned_armor_count,
        profile=profile,
        survival_emergency=survival_emergency,
    )


def compute_mr_ehp_decay_factor(
    owned_mr_count: int,
    *,
    profile: str,
    survival_emergency: bool = False,
) -> float:
    return _compute_resistance_ehp_decay(
        owned_mr_count,
        profile=profile,
        survival_emergency=survival_emergency,
    )


def compute_pen_vs_bork_shred_adjustment(
    *,
    item_id: str,
    profile: str,
    hero_id: str,
    enemy_armor_score: float,
    enemy_hp_score: float,
    enemy_tank_count: int,
    owned_complete_count: int,
    has_high_armor_tank: bool,
    allows_ad_on_ap: bool = False,
    base_winrate: float = 0.0,
    owned_item_lean: str = "",
) -> tuple[float, str, str]:
    nid = normalize_item_id(item_id)
    prof = str(profile or "").strip().upper()
    shid = str(hero_id).strip()
    tanks = int(enemy_tank_count)

    triggered = (
        bool(has_high_armor_tank)
        or (nid == "3153" and float(enemy_hp_score) >= 3.0 and float(enemy_armor_score) < 2.2)
        or (nid == "6653" and prof in ("AP", "HYBRID") and tanks >= 2 and float(enemy_hp_score) >= 3.0)
    )
    if not triggered:
        return 0.0, "", ""

    lean = str(owned_item_lean or "").strip().upper()
    if (
        nid in _PHYSICAL_SHRED_ITEM_IDS
        and not allows_ad_on_ap
        and (prof in ("AP", "SUPPORT") or (prof == "HYBRID" and lean == "AP"))
    ):
        return 0.0, "", ""

    est_armor = 70.0 + 42.0 * max(0.0, float(enemy_armor_score))
    pen_dps_gain = (100.0 + est_armor) / (100.0 + 0.65 * est_armor) - 1.0

    if nid in _PERCENT_PEN_ITEM_IDS:
        if owned_complete_count <= 0:
            return 0.0, "", ""
        delta = round(min(4.8, max(3.6, 2.2 + 8.0 * pen_dps_gain)), 2)
        return (
            delta,
            f"敌方护甲偏高，提前补穿甲(增伤约{int(round(pen_dps_gain * 100))}%)",
            "打坦对策",
        )
    if nid == "3035":
        if owned_complete_count <= 0:
            return 0.0, "", ""
        return 3.2, "敌方护甲偏高，先补轻语穿甲", "打坦对策"
    if nid == "3071":
        if shid in BLACK_CLEAVER_STACKER_HERO_IDS:
            return 4.2, "敌方护甲偏高，叠层黑切削甲", "打坦对策"
        delta = 0.6 if owned_complete_count <= 0 else 1.4
        return delta, "敌方前排护甲偏高，次选削甲", "打坦对策"
    if nid == "3153":
        if owned_complete_count <= 0 or est_armor >= 180.0:
            return 0.0, "", ""
        if float(enemy_hp_score) >= 3.0 or shid in WITS_END_NATURAL_WHITELIST_HERO_IDS:
            bork_eff = 0.0375 * compute_armor_mitigation_factor(est_armor)
            delta = round(min(1.8, max(0.4, bork_eff * 90.0)), 2)
            return delta, "敌方前排偏肉，破败百分比伤害打坦", "打坦对策"
        return 0.0, "", ""
    if nid == "6653":
        if prof not in ("AP", "HYBRID"):
            return 0.0, "", ""
        if float(base_winrate) <= -1.2:
            if owned_complete_count <= 0:
                return 0.0, "", ""
            delta = 1.5
        else:
            delta = 1.3 if owned_complete_count <= 0 else 3.8
        reason = (
            "敌方堆血前排厚，百分比魔法灼烧"
            if float(enemy_hp_score) >= 3.2
            else "持续百分比灼烧打坦"
        )
        return delta, reason, "打坦对策"
    return 0.0, "", ""


def compute_mr_ehp_tier_adjustment(
    *,
    item_id: str,
    profile: str,
    hero_id: str,
    enemy_ap_ratio: float,
    top_threat_type: str,
    top_threat_name: str,
    ally_ap_count: int,
    ally_has_enchanter: bool,
    is_melee_ad_bruiser: bool,
    bruiser_heavy_ap: bool,
    mr_def_scale: float,
    survival_emergency: bool,
    owned_mr_count: int = 0,
) -> tuple[float, bool, str, str]:
    del is_melee_ad_bruiser
    is_heavy_ap = float(enemy_ap_ratio) >= 0.65
    threat_name = str(top_threat_name or "").strip()
    is_single_ap_threat = str(top_threat_type or "").strip().upper() == "AP" and bool(threat_name)
    if not (is_heavy_ap or is_single_ap_threat):
        return 0.0, False, "", ""

    nid = normalize_item_id(item_id)
    if nid in ("3091", "3053"):
        return 0.0, False, "", ""

    prof = str(profile or "").strip().upper()
    shid = str(hero_id).strip()
    tank_or_bruiser_ap = prof == "TANK" or bool(bruiser_heavy_ap)
    coef: float
    clamp: bool
    item_label: str

    if nid == "2504":
        coef = 4.8 if is_heavy_ap else 2.6
        clamp = tank_or_bruiser_ap
        item_label = "败魔"
    elif nid == "4401":
        coef = 4.2 if is_heavy_ap else 2.3
        clamp = tank_or_bruiser_ap
        item_label = "自然之力"
    elif nid == "3065":
        if shid in SELF_SUSTAIN_SPIRIT_VISAGE_HERO_IDS or bool(ally_has_enchanter):
            coef = 4.3 if is_heavy_ap else 2.4
            clamp = tank_or_bruiser_ap
        else:
            coef = 2.3 if is_heavy_ap else 1.4
            clamp = False
        item_label = "振奋盔甲"
    elif nid == "8020":
        if ally_ap_count <= 1:
            coef = 1.2 if is_heavy_ap else 0.8
            clamp = False
        elif ally_ap_count == 2:
            coef = 2.8 if is_heavy_ap else 1.6
            clamp = False
        else:
            coef = 4.2 if is_heavy_ap else 2.3
            clamp = prof == "TANK"
        item_label = "深渊面具"
    elif nid == "6664":
        coef = 3.0 if is_heavy_ap else 1.6
        clamp = prof == "TANK" and is_heavy_ap
        item_label = "璀璨回响"
    elif nid == "3156":
        if prof not in ("AD", "HYBRID"):
            return 0.0, False, "", ""
        coef = 4.4 if is_heavy_ap else 2.5
        clamp = bool(bruiser_heavy_ap)
        item_label = "玛莫提乌斯之噬"
    elif nid == "3102":
        if prof not in ("AP", "HYBRID", "SUPPORT"):
            return 0.0, False, "", ""
        coef = 4.2 if is_heavy_ap else 2.4
        clamp = False
        item_label = "女妖面纱"
    elif nid == "3139":
        if prof not in ("AD", "HYBRID"):
            return 0.0, False, "", ""
        coef = 2.8 if is_heavy_ap else 1.6
        clamp = False
        item_label = "水银弯刀"
    else:
        return 0.0, False, "", ""

    scale = float(mr_def_scale) * compute_mr_ehp_decay_factor(
        owned_mr_count,
        profile=prof,
        survival_emergency=survival_emergency,
    )
    delta = coef * scale + (1.5 * scale if survival_emergency else 0.0)
    ap_pct = int(round(float(enemy_ap_ratio) * 100))
    reason = (
        f"敌方重AP({ap_pct}%)，补{item_label}提升魔抗"
        if is_heavy_ap
        else f"针对敌方AP威胁{threat_name}，补{item_label}"
    )
    return round(delta, 2), bool(clamp), reason, "防AP"


def compute_tempo_curve_adjustment(
    *,
    item_id: str,
    profile: str,
    hero_id: str,
    owned_complete_count: int,
    tempo_pressure: float,
    has_1152_quest: bool,
    selected_augments: Sequence[str] = (),
    invested_credit: int = 0,
    has_tank_util_bonus: bool = False,
    is_ranged_marksman: bool = False,
    warmog_cod_active: bool = False,
) -> tuple[float, str]:
    prof = str(profile or "").strip().upper()
    nid = normalize_item_id(item_id)
    shid = str(hero_id).strip()
    tp = _clamp(0.0, 1.0, float(tempo_pressure))

    if nid == "3083" and owned_complete_count == 0 and not warmog_cod_active:
        aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
        if not (aug_set & WARMOG_SLOT1_HP_EXEMPT_AUGMENTS):
            return -5.2, "裸狂徒仅1120额外血无法激活2000被动门槛，先补首件血量或抗性核心"
        return 0.0, ""

    if nid == "3084":
        aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
        if (
            has_1152_quest
            or int(invested_credit) >= 1200
            or bool(aug_set & HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS)
        ):
            return 0.0, ""
        if shid in CDR_HUNGRY_CONTROL_TANK_HERO_IDS and owned_complete_count == 0:
            return round(-(1.0 + 0.8 * tp), 2), "控制开团坦吃急速与节奏，首件慎裸心之钢"
        return 0.0, ""

    if (
        not has_tank_util_bonus
        and not (is_ranged_marksman and nid in _MELEE_ONLY_TEMPO_SPIKE_ITEM_IDS)
        and not (nid == "6333" and owned_complete_count <= 0)
        and not (nid in SUPPORT_TANK_AURA_ITEM_IDS and prof not in ("TANK", "SUPPORT"))
        and nid in TEMPO_EARLY_SPIKE_ITEM_IDS
        and owned_complete_count <= 1
        and tp >= 0.60
    ):
        return round(0.35 + 1.0 * min(0.40, tp - 0.60), 2), "快节奏高压局优先即战力发力"

    return 0.0, ""


def compute_ally_aware_tank_utility_candidates_and_bonus(
    *,
    profile: str,
    hero_id: str,
    owned_complete_count: int,
    ctx: QuantMatchContext,
    has_non_support_transformative: bool = False,
    ally_ap_count: int = 0,
    enemy_ap_ratio: float = 0.0,
) -> tuple[tuple[str, ...], dict[str, tuple[float, bool, str, str]]]:
    prof = str(profile or "").strip().upper()
    if prof != "TANK" or owned_complete_count > 2 or has_non_support_transformative:
        return (), {}

    shid = str(hero_id).strip()
    slot_decay = 1.0 if owned_complete_count <= 0 else (0.75 if owned_complete_count == 1 else 0.50)

    candidates: list[str] = []
    bonuses: dict[str, tuple[float, bool, str, str]] = {}

    def _add(iid: str, bonus: float, reason: str, tag: str) -> None:
        if iid not in SUPPORT_TANK_AURA_ITEM_IDS:
            return
        if iid not in bonuses:
            candidates.append(iid)
            bonuses[iid] = (round(bonus, 2), True, reason, tag)

    if ally_ap_count >= 3 and float(enemy_ap_ratio) >= 0.55:
        candidates.append("8020")
        bonuses["8020"] = (
            round(2.0 * slot_decay, 2),
            False,
            "己方多AP且敌方偏法伤，深渊面具兼顾魔抗与全队法伤增幅",
            "重AP团战增伤",
        )

    if shid in ULT_ENGAGE_ZEKE_HERO_IDS:
        _add("3050", 1.5 * slot_decay, "开团大招坦优先基克补急速与团队爆发", "开团协同")

    if shid in BANDLEPIPES_SLOW_CC_HERO_IDS and ctx.ally_as_carry_count >= 2:
        _add("2524", 2.0 * slot_decay, "己方多攻速核，音管低价触发攻速光环", "攻速光环")

    if (
        shid not in SELFISH_NO_PEEL_JUGGERNAUT_IDS
        and ctx.ally_squishy_count >= 2
        and ctx.enemy_dive_count >= 2
    ):
        base_peel = 2.1 if ctx.enemy_dive_count >= 3 else 1.5
        _add("3190", base_peel * slot_decay, "己方脆皮多且敌方强切排，保排护核", "保排护核")
        _add("3109", base_peel * slot_decay, "己方脆皮多且敌方强切排，保排护核", "保排护核")

    return tuple(candidates), bonuses
