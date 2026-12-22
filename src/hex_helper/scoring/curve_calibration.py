"""Continuous slot-aware item curve calibration for ARAM: Mayhem.

Covers three empirically verified adjustments while preserving DL-01/04/05/08:
1. Smoothly discounts Hubris (6697) + Collector (6676) double-lethality trap on
   non-crit melee AD fighters and assassins in slots 2-3 (exempting crit builds,
   high component investments, and Collector/Jeweled augments 1320/1048/3123).
2. Gently lifts Death's Dance (6333) in slots 2-3 for non-crit melee AD fighters
   outside extreme pure-AP lobbies (ranged ADCs and non-marksman ranged excluded).
3. Smoothly ramps AD/AP percent penetration (3036/6694/3033, 3135/3137) and
   Rabadon's Deathcap (3089) across slots 3-4 as natural ARAM resistances scale,
   without double-stacking threat_analyzer or ally-GW bonuses or violating DL-08.
"""

from __future__ import annotations

from dataclasses import dataclass

from hex_helper.scoring.build_synergy import normalize_item_id

HUBRIS_ID = "6697"
COLLECTOR_ID = "6676"
DEATHS_DANCE_ID = "6333"
RABADON_ID = "3089"

AD_PERCENT_PEN_IDS: frozenset[str] = frozenset({"3036", "6694", "3033"})
ALL_ARMOR_SHRED_OWNED_IDS: frozenset[str] = frozenset({"3036", "6694", "3033", "3071"})
AP_PERCENT_PEN_IDS: frozenset[str] = frozenset({"3135", "3137", "8010"})
STORMSURGE_ID = "4646"
COLLECTOR_EXEMPT_AUGMENT_IDS: frozenset[str] = frozenset({"1320", "1048", "3123"})
NON_MARKSMAN_RANGED_HERO_IDS: frozenset[str] = frozenset(
    {"4", "6", "10", "17", "85", "150", "412"}
)


@dataclass(frozen=True)
class CurveAdjustmentResult:
    """Single-source smooth score adjustment with optional concise reason/tag."""

    delta: float = 0.0
    reason: str = ""
    tag: str = ""


def is_non_crit_melee_ad_fighter(
    hero_id: str,
    profile: str,
    committed_crit: float,
    ranged_marksman_ids: frozenset[str],
    double_crit_ids: frozenset[str],
    crit_melee_ids: frozenset[str],
) -> bool:
    """Return True for non-crit melee AD bruisers and lethality assassins."""
    if profile != "AD" or committed_crit >= 0.25:
        return False
    hid = str(hero_id or "").strip()
    if not hid:
        return False
    if (
        hid in ranged_marksman_ids
        or hid in double_crit_ids
        or hid in crit_melee_ids
        or hid in NON_MARKSMAN_RANGED_HERO_IDS
    ):
        return False
    return True


def compute_double_lethality_collector_adjustment(
    *,
    item_id: str,
    is_non_crit_melee_ad: bool,
    owned_complete_count: int,
    has_hubris_in_plan: bool,
    enemy_dd_count: int,
    enemy_armor_score: float,
    invested_credit: int,
    selected_aug_set: frozenset[str],
) -> CurveAdjustmentResult:
    """Apply smooth slots 2-3 discount to Collector (6676) on non-crit melee AD."""
    nid = normalize_item_id(str(item_id))
    if nid != COLLECTOR_ID:
        return CurveAdjustmentResult()
    if not is_non_crit_melee_ad or owned_complete_count not in (1, 2):
        return CurveAdjustmentResult()
    if invested_credit >= 1100 or bool(selected_aug_set & COLLECTOR_EXEMPT_AUGMENT_IDS):
        return CurveAdjustmentResult()

    pen = 0.0
    if has_hubris_in_plan:
        pen -= 1.8 if owned_complete_count == 1 else 2.2
    if enemy_dd_count >= 1:
        pen -= min(1.4, 0.9 + 0.5 * (enemy_dd_count - 1))
    if enemy_armor_score >= 1.4:
        pen -= min(1.0, (enemy_armor_score - 1.2) * 0.65)
    pen = round(max(-3.2, pen), 3)
    if pen >= -0.05:
        return CurveAdjustmentResult()
    reason = "双固穿/敌方护甲缓伤下收集者收益衰减" if pen <= -0.8 else ""
    return CurveAdjustmentResult(delta=pen, reason=reason)


def compute_midlate_curve_adjustment(
    *,
    item_id: str,
    profile: str,
    is_non_crit_melee_ad: bool,
    is_ranged_marksman: bool,
    owned_complete_count: int,
    game_time: float,
    owned_norm_set: frozenset[str],
    enemy_ad_ratio: float,
    enemy_ap_ratio: float,
    enemy_armor_score: float,
    enemy_mr_score: float,
    enemy_heal_score: float,
    enemy_dd_count: int,
    has_high_armor_tank: bool,
    has_mr_stack: bool,
    has_ad_top_threat: bool,
    has_unowned_fun_special_core: bool,
    survival_emergency: bool,
    warmog_cod_active: bool,
    gw_override: str,
    ally_has_active_gw: bool,
    gw_pos_delta: float,
    gw_pen_delta: float,
    hit_3036_ally_gw_bonus: bool,
    allows_ad_on_ap: bool,
    allows_ap_on_ad: bool,
    enemy_tank_count: int = 0,
) -> CurveAdjustmentResult:
    """Compute smooth slots 2-4 calibration for 6333, percent pen, and 3089."""
    if owned_complete_count <= 0 or warmog_cod_active:
        return CurveAdjustmentResult()

    nid = normalize_item_id(str(item_id))
    norm_owned = frozenset(normalize_item_id(str(x)) for x in owned_norm_set if x)
    fun_mult = (
        0.45
        if (has_unowned_fun_special_core and owned_complete_count <= 2 and not survival_emergency)
        else 1.0
    )

    if (
        nid == DEATHS_DANCE_ID
        and is_non_crit_melee_ad
        and not is_ranged_marksman
        and owned_complete_count in (1, 2)
        and enemy_ap_ratio < 0.80
    ):
        ap_damp = max(0.35, min(1.0, 1.0 - max(0.0, enemy_ap_ratio - 0.35) * 1.1))
        base = (1.1 if owned_complete_count == 1 else 1.5) * ap_damp
        if enemy_ad_ratio >= 0.65:
            base *= 0.45
        elif has_ad_top_threat:
            base *= 0.65
        delta = round(base * fun_mult, 3)
        if delta > 0.0:
            return CurveAdjustmentResult(
                delta=delta,
                reason="近战战士2-3件补死舞拉满切入容错",
                tag="战士曲线",
            )
        return CurveAdjustmentResult()

    if (
        nid in AD_PERCENT_PEN_IDS
        and (profile not in ("AP", "SUPPORT", "TANK") or allows_ad_on_ap)
        and not (norm_owned & ALL_ARMOR_SHRED_OWNED_IDS)
        and not has_high_armor_tank
        and (
            owned_complete_count >= 2
            or (owned_complete_count == 1 and (game_time >= 540.0 or enemy_dd_count >= 1))
        )
    ):
        if nid == "3033":
            if (
                gw_override == "suppress"
                or gw_pen_delta < 0.0
                or is_non_crit_melee_ad
                or (enemy_heal_score < 1.25 and gw_override != "force")
            ):
                return CurveAdjustmentResult()

        slot_base = 0.7 if owned_complete_count == 1 else (1.45 if owned_complete_count == 2 else 2.0)
        armor_add = min(
            0.75,
            max(0.0, enemy_armor_score - 0.8) * 0.40 + (0.45 if enemy_dd_count >= 1 else 0.0),
        )
        raw_pen_delta = round(min(2.5, slot_base + armor_add) * fun_mult, 3)
        if nid == "3033" and gw_pos_delta > 0.0:
            delta = round(max(0.0, min(0.6, raw_pen_delta - gw_pos_delta * 0.75)), 3)
        elif nid == "3036" and hit_3036_ally_gw_bonus:
            delta = round(max(0.0, raw_pen_delta - 2.2), 3)
        else:
            delta = raw_pen_delta
        if delta > 0.0:
            return CurveAdjustmentResult(
                delta=delta,
                reason="大乱斗自然护甲成长，中后期补百分比穿甲",
                tag="穿甲节奏",
            )
        return CurveAdjustmentResult()

    if (
        nid in AP_PERCENT_PEN_IDS
        and (profile in ("AP", "HYBRID") or allows_ap_on_ad)
        and not (norm_owned & AP_PERCENT_PEN_IDS)
        and not has_mr_stack
        and owned_complete_count >= 2
    ):
        slot_base = 1.35 if owned_complete_count == 2 else 1.95
        mr_add = min(0.65, max(0.0, enemy_mr_score - 0.8) * 0.40)
        tank_add = 0.70 if int(enemy_tank_count or 0) >= 2 else 0.0
        delta = round(min(3.1, slot_base + mr_add + tank_add) * fun_mult, 3)
        if delta > 0.0:
            return CurveAdjustmentResult(
                delta=delta,
                reason="自然魔抗成长与敌方前排抬升百分比法穿收益",
                tag="法穿节奏",
            )
        return CurveAdjustmentResult()

    if (
        nid == STORMSURGE_ID
        and profile in ("AP", "HYBRID")
        and owned_complete_count >= 3
        and not (norm_owned & AP_PERCENT_PEN_IDS)
        and (enemy_mr_score >= 1.2 or int(enemy_tank_count or 0) >= 2)
    ):
        return CurveAdjustmentResult(
            delta=-1.6,
            reason="中后期面对敌方前排/魔抗优先补百分比法穿，降低纯固穿顺位",
            tag="法穿优先",
        )

    if (
        nid == RABADON_ID
        and profile in ("AP", "HYBRID")
        and RABADON_ID not in norm_owned
        and owned_complete_count >= 2
        and not survival_emergency
    ):
        slot_base = 0.85 if owned_complete_count == 2 else 1.45
        if norm_owned & AP_PERCENT_PEN_IDS:
            slot_base += 0.20
        if enemy_ad_ratio >= 0.65 or (
            enemy_heal_score >= 2.2 and not ally_has_active_gw and gw_override != "suppress"
        ):
            slot_base *= 0.50
        delta = round(slot_base * fun_mult, 3)
        if delta > 0.0:
            return CurveAdjustmentResult(
                delta=delta,
                reason="3-4件大帽放大法师中后期爆发",
                tag="爆发曲线",
            )

    return CurveAdjustmentResult()
