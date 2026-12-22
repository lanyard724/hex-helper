"""0ms ARAM Mayhem Team-Composition Enumerator (C(15,5)=3003), Swap Marginal Gain & Dual Goal Modes."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Sequence

from hex_helper.data.aram_balance import get_aram_balance, get_hero_ceiling_tag
from hex_helper.data.store import DataStore
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.matchup_optimizer import ENCHANTER_SUPPORT_ITEM_IDS, HIGH_CC_HEROES
from hex_helper.scoring.quant_combat_math import (
    MIXED_MAGIC_MARKSMAN_HERO_IDS,
    compute_core_build_quality_weight,
    effective_core_build_win_rate,
)


_PRIMARY_AD_MARKSMAN_HERO_IDS: frozenset[str] = frozenset({"22"})
_MIXED_MAGIC_MARKSMAN_HERO_IDS: frozenset[str] = MIXED_MAGIC_MARKSMAN_HERO_IDS

# Enchanter support items (SSOT from matchup_optimizer + Sword of Blossoming Dawn 4011)
_ENCHANTER_ROLE_ITEM_IDS: frozenset[str] = ENCHANTER_SUPPORT_ITEM_IDS | frozenset({"4011"})

# Item stat denoising:
# - Rite of Ruin (123430/223430) grants 25% crit + 55 AP for spell-crit AP builds; crit must not count as physical AD.
_AP_CRIT_ITEM_IDS: frozenset[str] = frozenset({"123430", "223430"})
# - Hybrid on-hit / utility items whose AP stat must be damped so physical fighters/marksmen do not flip into AP.
_HYBRID_ONHIT_AP_DAMPEN_IDS: frozenset[str] = frozenset({"3087", "2510", "3124", "3146", "4011"})

# Minimal kit-level semantic anchors (prevent item-stat illusions in S16 ARAM):
_FORCE_AP_KIT_HERO_IDS: frozenset[str] = frozenset({"517"})  # Sylas passive/kit deals magic damage even on crit builds
_FORCE_PHYSICAL_FIGHTER_IDS: frozenset[str] = frozenset({"5", "19", "24"})  # Xin Zhao, Warwick, Jax
_HYBRID_DAMAGE_HERO_IDS: frozenset[str] = frozenset({"10", "19", "21", "24", "55", "96", "106", "145"})
_DUAL_BUILD_CORE_TANK_HERO_IDS: frozenset[str] = frozenset({"54", "57"})  # Malphite, Maokai
_NON_TANK_HEARTSTEEL_DRIFT_TO_AP_IDS: frozenset[str] = frozenset({"50", "131"})  # Swain, Diana
_NON_TANK_HEARTSTEEL_DRIFT_TO_AD_IDS: frozenset[str] = frozenset({"421"})  # Rek'Sai

# Strictly separated frontline tiers (zero `not is_juggernaut` loophole):
_ENGAGE_TANK_HERO_IDS: frozenset[str] = frozenset(
    {
        "3", "12", "14", "31", "32", "33", "53", "54", "57", "72",
        "89", "111", "113", "154", "412", "497", "516", "526", "897",
    }
)
_ENGAGE_TANK_HERO_NAMES: frozenset[str] = frozenset(
    {
        "加里奥", "阿利斯塔", "赛恩", "科加斯", "阿木木", "拉莫斯", "布里茨",
        "墨菲特", "茂凯", "斯卡纳", "蕾欧娜", "诺提勒斯", "瑟庄妮", "扎克",
        "锤石", "洛", "奥恩", "芮尔", "奎桑提",
    }
)
_WARDEN_TANK_HERO_IDS: frozenset[str] = frozenset({"44", "78", "98", "201"})  # Taric, Poppy, Shen, Braum
_WARDEN_TANK_HERO_NAMES: frozenset[str] = frozenset({"塔里克", "波比", "慎", "布隆"})
_JUGGERNAUT_HERO_IDS: frozenset[str] = frozenset(
    {"36", "48", "75", "77", "82", "83", "86", "102", "122", "223", "240", "420", "875"}
)
_SEMI_RANGED_JUGGERNAUT_HERO_IDS: frozenset[str] = frozenset({"6", "150"})  # Urgot, Gnar (not melee for heartsteel_policy)
_JUGGERNAUT_HERO_NAMES: frozenset[str] = frozenset(
    {
        "厄加特", "Urgot", "蒙多医生", "DrMundo", "特朗德尔", "Trundle", "内瑟斯", "Nasus",
        "乌迪尔", "Udyr", "莫德凯撒", "Mordekaiser", "约里克", "Yorick", "盖伦", "Garen",
        "希瓦娜", "Shyvana", "德莱厄斯", "Darius", "纳尔", "Gnar", "塔姆", "TahmKench",
        "克烈", "Kled", "俄洛伊", "Illaoi", "瑟提", "Sett", "腕豪",
    }
)

# True team heal/shield sustain (completely decoupled from enemy anti-heal / anti-shield counter lists!)
_TEAM_SUSTAIN_HERO_IDS: frozenset[str] = frozenset(
    {
        "16",   # 索拉卡
        "37",   # 娑娜
        "40",   # 迦娜
        "43",   # 卡尔玛
        "44",   # 塔里克
        "117",  # 璐璐
        "147",  # 萨勒芬妮
        "235",  # 赛娜
        "267",  # 娜美
        "350",  # 悠米
        "427",  # 艾翁
        "497",  # 洛
        "888",  # 烈娜塔
        "902",  # 米利欧
    }
)
_TEAM_SUSTAIN_HERO_NAMES: frozenset[str] = frozenset(
    {
        "索拉卡", "娑娜", "迦娜", "卡尔玛", "塔里克", "璐璐", "萨勒芬妮",
        "赛娜", "娜美", "悠米", "艾翁", "洛", "烈娜塔", "烈娜塔 · 戈拉斯克", "米利欧",
    }
)

# ID-based hard CC / teamfight control pool (eliminates CN alias drift and adds empirically verified CC kits)
_HIGH_CC_HERO_IDS: frozenset[str] = frozenset(
    {
        "1", "3", "9", "12", "14", "22", "25", "31", "32", "33", "34", "44", "45",
        "53", "54", "57", "59", "72", "78", "79", "85", "89", "90", "98", "99",
        "110", "111", "113", "127", "134", "143", "147", "154", "163", "201",
        "254", "267", "412", "432", "497", "516", "518", "526", "555", "711",
        "888", "897",
    }
)

# Fun-mode extra late-scaling carry ceiling heroes whose combo tag may not be in augment_combos.json
_FUN_CARRY_EXTRA_CEILING_IDS: frozenset[str] = frozenset({"901"})  # Smolder


@dataclass(frozen=True)
class _HeroFeat:
    hero_id: str
    name: str
    role: str  # "AP" | "AD" | "TANK" | "SUPPORT"
    win_rate: float
    has_cc: bool
    has_sustain: bool  # True ONLY for real team heal/shield sustain
    balance_edge: float
    ceiling_bonus: float
    is_engage_tank: bool = False
    low_wr_penalty: float = 0.0
    damage_profile: str = ""  # "AD" | "AP" | "HYBRID" | "LOW"
    frontline_tier: str = ""  # "ENGAGE" | "WARDEN" | "JUGGERNAUT" | "NONE"
    is_carry_ceiling: bool = False


@dataclass(frozen=True)
class SwapRecommendation:
    hero_id: str
    hero_name: str
    score_delta: float
    new_team_score: float
    reason: str


@dataclass(frozen=True)
class BestFiveComp:
    hero_ids: tuple[str, ...]
    hero_names: tuple[str, ...]
    score: float
    evaluated_combos: int
    tags: tuple[str, ...]


@dataclass(frozen=True)
class TeamCompAnalysis:
    goal_mode: str  # "climb" | "fun"
    current_score: float
    best_swap: SwapRecommendation | None
    swap_deltas: dict[str, tuple[float, str]]
    best_five: BestFiveComp | None
    summary_text: str
    is_warn: bool
    needed_roles: frozenset[str]
    bench_gap_badges: dict[str, str] = field(default_factory=dict)
    role_counts: tuple[int, int, int, int] = (0, 0, 0, 0)  # (ad, ap, tank, support)


def _hero_low_wr_penalty(win_rate: float) -> float:
    """Apply smooth nonlinear penalty to low-winrate champions (<47%, steeper <45.5%) without +30pt cliffs."""
    if win_rate >= 0.47:
        return 0.0
    if win_rate >= 0.455:
        return (0.47 - win_rate) * 160.0
    return 2.4 + (0.455 - win_rate) * 260.0


def _core_build_quality_weight(games: int, win_rate: float, best_win_rate: float) -> float:
    """Single-source quality weight delegating to quant_combat_math."""
    return compute_core_build_quality_weight(games, win_rate, best_win_rate)


def _static_hero_meta(hero_id: str, store: DataStore) -> tuple[frozenset[str], int, int, bool]:
    """Return (roles, attack, magic, has_real_meta) from store.static if available."""
    static = getattr(store, "static", None)
    if static is None:
        return frozenset(), 0, 0, False
    roles_map = getattr(static, "hero_roles", None) or {}
    raw_roles = roles_map.get(hero_id, ())
    roles = frozenset(str(r).strip().lower() for r in raw_roles if str(r).strip())
    atk = int((getattr(static, "hero_attack", None) or {}).get(hero_id, 0) or 0)
    mag = int((getattr(static, "hero_magic", None) or {}).get(hero_id, 0) or 0)
    return roles, atk, mag, bool(roles)


def _compute_build_role_signals(
    hero_id: str,
    store: DataStore,
) -> tuple[float, float, float, float, bool]:
    """Return (ad_s, ap_s, tank_s, enchanter_ratio, has_viable_tank_build)."""
    core_builds = list(store.get_core_builds(hero_id))
    ad_s = 0.0
    ap_s = 0.0
    tank_s = 0.0
    ench_w_sum = 0.0
    total_w = 0.0
    has_viable_tank_build = False

    if core_builds:
        parsed: list[tuple[object, int, float]] = []
        for cb in core_builds:
            raw_games = getattr(cb, "games", None)
            try:
                games = int(raw_games) if raw_games is not None else 1
            except (TypeError, ValueError):
                games = 1
            raw_wr = getattr(cb, "win_rate", None)
            try:
                wr = float(raw_wr) if raw_wr is not None else 0.50
            except (TypeError, ValueError):
                wr = 0.50
            parsed.append((cb, games, effective_core_build_win_rate(games, wr)))
        best_wr = max(wr for _cb, _g, wr in parsed)
        for cb, games, wr in parsed:
            w = _core_build_quality_weight(games, wr, best_wr)
            cb_ad = cb_ap = cb_tk = 0.0
            cb_ench_cnt = 0
            for iid in cb.items:
                info = store.get_item_info(iid)
                if info is None:
                    continue
                siid = str(iid).strip()
                nid = normalize_item_id(siid)
                st = info.stats or {}
                tags = set(getattr(info, "tags", ()) or ())
                is_soft_enchanter_item = (nid in _ENCHANTER_ROLE_ITEM_IDS) or (
                    "ManaRegen" in tags and "Armor" not in tags and "SpellBlock" not in tags
                )
                if is_soft_enchanter_item:
                    cb_ench_cnt += 1
                ad_v = float(st.get("FlatPhysicalDamageMod", 0.0))
                crit_v = (
                    0.0
                    if (siid in _AP_CRIT_ITEM_IDS or nid in _AP_CRIT_ITEM_IDS)
                    else float(st.get("FlatCritChanceMod", 0.0))
                )
                ap_v = float(st.get("FlatMagicDamageMod", 0.0))
                if nid in _HYBRID_ONHIT_AP_DAMPEN_IDS:
                    ap_v *= 0.45
                if is_soft_enchanter_item:
                    ap_v *= 0.55
                cb_ad += ad_v * 1.4 + crit_v * 110.0
                cb_ap += ap_v * 1.15
                if not is_soft_enchanter_item:
                    cb_tk += float(st.get("FlatArmorMod", 0.0)) * 1.45
                    cb_tk += float(st.get("FlatSpellBlockMod", 0.0)) * 1.45
                    cb_tk += float(st.get("FlatHPPoolMod", 0.0)) * 0.14
            n_items = max(1, len(cb.items))
            cb_tk_norm = (cb_tk / n_items) * 6.0
            if cb_tk_norm >= 110.0 and cb_tk > max(cb_ad, cb_ap) * 1.15 and wr >= best_wr - 0.035:
                has_viable_tank_build = True
            ad_s += w * (cb_ad / n_items)
            ap_s += w * (cb_ap / n_items)
            tank_s += w * (cb_tk / n_items)
            ench_w_sum += w * (cb_ench_cnt / n_items)
            total_w += w

    if total_w > 0.0:
        ad_s /= total_w / 6.0
        ap_s /= total_w / 6.0
        tank_s /= total_w / 6.0
        ench_ratio = ench_w_sum / total_w
    else:
        ench_ratio = 0.0
    return ad_s, ap_s, tank_s, ench_ratio, has_viable_tank_build


def classify_hero_role(hero_id: str, store: DataStore) -> str:
    """Classify a champion's primary ARAM profile ('AP' | 'AD' | 'TANK' | 'SUPPORT')."""
    shid = str(hero_id).strip()
    ad_s, ap_s, tank_s, ench_ratio, has_viable_tank_build = _compute_build_role_signals(shid, store)
    hero_roles, nat_atk, nat_mag, has_real_meta = _static_hero_meta(shid, store)
    h_obj = store.get_hero(shid)
    h_name = str(getattr(h_obj, "name", "") or "").strip()

    # 1. Enchanter support first-class role (prevents Moonstone supports inflating AP counts or breaking mono-AD)
    if ench_ratio >= 0.45 and (
        ("support" in hero_roles)
        or (not has_real_meta and h_name in _TEAM_SUSTAIN_HERO_NAMES)
        or (has_real_meta and shid in _TEAM_SUSTAIN_HERO_IDS)
    ):
        return "SUPPORT"

    # 2. Dual-build core engage tanks (Malphite 54 / Maokai 57): stay TANK when high-WR tank build exists
    if has_real_meta and shid in _DUAL_BUILD_CORE_TANK_HERO_IDS and has_viable_tank_build:
        return "TANK"

    # 3. Non-tank Heartsteel drift guard (Swain 50 / Diana 131 -> AP; Rek'Sai 421 -> AD)
    if has_real_meta and shid in _NON_TANK_HEARTSTEEL_DRIFT_TO_AP_IDS:
        return "AP"
    if has_real_meta and shid in _NON_TANK_HEARTSTEEL_DRIFT_TO_AD_IDS:
        return "AD"

    # 4. Tank role from denoised tank stat score
    if tank_s > max(ad_s, ap_s) * 1.15 and tank_s >= 110.0:
        return "TANK"

    # 5. Kit-level magic/physical anchors
    if (has_real_meta and shid in _FORCE_AP_KIT_HERO_IDS) or h_name == "塞拉斯":
        return "AP"
    if has_real_meta and shid in _FORCE_PHYSICAL_FIGHTER_IDS:
        return "AD"
    if shid in _PRIMARY_AD_MARKSMAN_HERO_IDS and (not h_name or h_name == "艾希"):
        return "AD"
    if shid in _MIXED_MAGIC_MARKSMAN_HERO_IDS and (not h_name or h_name in ("克格莫", "卡莎")):
        return "AP"

    # 6. Blend Tencent native attack/magic prior gently with denoised item stats
    eff_ad = ad_s
    eff_ap = ap_s
    if has_real_meta and (nat_atk > 0 or nat_mag > 0):
        eff_ad = ad_s * 0.78 + (nat_atk * 18.0) * 0.22
        eff_ap = ap_s * 0.78 + (nat_mag * 18.0) * 0.22

    if eff_ap >= eff_ad and ap_s >= 40.0:
        return "AP"
    if eff_ad > eff_ap and ad_s >= 35.0:
        return "AD"
    if ap_s >= ad_s and ap_s >= 40.0:
        return "AP"
    if ad_s > ap_s and ad_s >= 35.0:
        return "AD"
    return "AP"


def _resolve_damage_profile(shid: str, role: str, has_real_meta: bool) -> str:
    if role in ("TANK", "SUPPORT"):
        return "LOW"
    if has_real_meta and shid in _HYBRID_DAMAGE_HERO_IDS:
        return "HYBRID"
    return "AD" if role == "AD" else "AP"


def _resolve_frontline_tier(
    shid: str,
    h_name: str,
    role: str,
    has_cc: bool,
    has_real_meta: bool,
) -> str:
    """Strictly classify TANK frontline tier into ENGAGE | WARDEN | JUGGERNAUT | NONE."""
    if role != "TANK":
        return "NONE"
    if has_real_meta:
        if shid in _ENGAGE_TANK_HERO_IDS:
            return "ENGAGE"
        if shid in _WARDEN_TANK_HERO_IDS:
            return "WARDEN"
        if shid in _JUGGERNAUT_HERO_IDS or shid in _SEMI_RANGED_JUGGERNAUT_HERO_IDS:
            return "JUGGERNAUT"
        return "ENGAGE" if has_cc else "JUGGERNAUT"

    # Synthetic/unit-test store fallback (no tencent_heroes metadata; may reuse arbitrary IDs with real names)
    if h_name in _ENGAGE_TANK_HERO_NAMES:
        return "ENGAGE"
    if h_name in _WARDEN_TANK_HERO_NAMES:
        return "WARDEN"
    if h_name in _JUGGERNAUT_HERO_NAMES:
        return "JUGGERNAUT"
    if shid in _ENGAGE_TANK_HERO_IDS:
        return "ENGAGE"
    if shid in _WARDEN_TANK_HERO_IDS:
        return "WARDEN"
    if shid in _JUGGERNAUT_HERO_IDS or shid in _SEMI_RANGED_JUGGERNAUT_HERO_IDS:
        return "JUGGERNAUT"
    return "ENGAGE" if has_cc else "JUGGERNAUT"


def is_true_engage_tank(hero_id: str, store: DataStore) -> bool:
    """Return True only when the champion profiles as TANK and provides true engage/initiation."""
    feat = _extract_feat(str(hero_id).strip(), store)
    return bool(feat is not None and feat.is_engage_tank)


def _extract_feat(hid: str, store: DataStore) -> _HeroFeat | None:
    h = store.get_hero(hid)
    if h is None:
        return None
    shid = str(hid).strip()
    h_name = str(h.name or "").strip()
    hero_roles, _nat_atk, _nat_mag, has_real_meta = _static_hero_meta(shid, store)
    role = classify_hero_role(shid, store)

    bal = get_aram_balance(shid)
    bal_edge = 0.0
    if bal is not None:
        bal_edge = (bal.dmg_dealt - 1.0) * 18.0 + (1.0 - bal.dmg_taken) * 18.0 + bal.ability_haste * 0.08

    ceil_tag = get_hero_ceiling_tag(shid)
    is_carry_ceiling = bool(
        (ceil_tag and role in ("AD", "AP"))
        or (has_real_meta and shid in _FUN_CARRY_EXTRA_CEILING_IDS)
    )
    if is_carry_ceiling:
        ceil_bonus = 6.5
    elif ceil_tag:
        ceil_bonus = 2.0
    else:
        ceil_bonus = 0.0

    wr = float(h.win_rate)
    if has_real_meta:
        has_cc = shid in _HIGH_CC_HERO_IDS
        has_team_sustain = shid in _TEAM_SUSTAIN_HERO_IDS
    else:
        has_cc = (h_name in HIGH_CC_HEROES) or (
            shid in _HIGH_CC_HERO_IDS and h_name not in _JUGGERNAUT_HERO_NAMES
        )
        has_team_sustain = h_name in _TEAM_SUSTAIN_HERO_NAMES

    frontline_tier = _resolve_frontline_tier(shid, h_name, role, has_cc, has_real_meta)
    is_engage_tank = frontline_tier == "ENGAGE"
    damage_profile = _resolve_damage_profile(shid, role, has_real_meta)

    return _HeroFeat(
        hero_id=shid,
        name=h_name,
        role=role,
        win_rate=wr,
        has_cc=has_cc,
        has_sustain=has_team_sustain,
        balance_edge=round(bal_edge, 2),
        ceiling_bonus=ceil_bonus,
        is_engage_tank=is_engage_tank,
        low_wr_penalty=_hero_low_wr_penalty(wr),
        damage_profile=damage_profile,
        frontline_tier=frontline_tier,
        is_carry_ceiling=is_carry_ceiling,
    )


def _feat_damage_profile(f: _HeroFeat) -> str:
    if f.damage_profile:
        return f.damage_profile
    if f.role in ("TANK", "SUPPORT"):
        return "LOW"
    return "AD" if f.role == "AD" else "AP"


def _feat_frontline_tier(f: _HeroFeat) -> str:
    if f.frontline_tier:
        return f.frontline_tier
    if f.is_engage_tank:
        return "ENGAGE"
    if f.role == "TANK":
        return "JUGGERNAUT"
    return "NONE"


def _score_counts(
    n: int,
    wr_sum: float,
    bal_sum: float,
    ceil_sum: float,
    low_wr_pen_sum: float,
    ad_dmg_cnt: int,
    ap_dmg_cnt: int,
    hyb_dmg_cnt: int,
    tank_cnt: int,
    support_cnt: int,
    engage_cnt: int,
    warden_cnt: int,
    cc_cnt: int,
    sus_cnt: int,
    goal_mode: str,
) -> float:
    carry_cnt = ad_dmg_cnt + ap_dmg_cnt + hyb_dmg_cnt
    if goal_mode == "fun":
        base = 55.0 + (wr_sum / n - 0.50) * 420.0 + (bal_sum / n) * 0.45 - low_wr_pen_sum * 0.35
        comp_adj = ceil_sum * 0.95
        if tank_cnt >= 1:
            comp_adj += 3.5
        if n >= 4 and carry_cnt >= 3 and (ad_dmg_cnt == carry_cnt or ap_dmg_cnt == carry_cnt):
            comp_adj -= 5.0
        if support_cnt >= 2 and n >= 4:
            comp_adj -= 5.0
        if carry_cnt <= 1 and n >= 5:
            comp_adj -= 8.0
        if sus_cnt >= 1 and ad_dmg_cnt >= 1 and support_cnt <= 1:
            comp_adj += 3.0
        return base + comp_adj

    base = 55.0 + (wr_sum / n - 0.50) * 420.0 + (bal_sum / n) * 0.45 - low_wr_pen_sum
    comp_adj = 0.0

    # 1. Frontline balance: Engage (+5.5) > Warden (+4.5) > Juggernaut-only (-8.2) > 0 tank (-9.5)
    if engage_cnt >= 1 and tank_cnt <= 2:
        comp_adj += 5.5
    elif warden_cnt >= 1 and tank_cnt <= 2:
        comp_adj += 4.5
    elif engage_cnt == 0 and warden_cnt == 0 and tank_cnt == 0 and n >= 4:
        comp_adj -= 9.5
    elif engage_cnt == 0 and warden_cnt == 0 and tank_cnt >= 1 and n >= 4:
        comp_adj -= 8.2
    elif tank_cnt == 3 and n >= 4:
        comp_adj += (2.0 if (engage_cnt >= 1 or warden_cnt >= 1) else -3.5)
    elif tank_cnt >= 4 and n >= 4:
        comp_adj -= 8.5

    # 2. Support overflow & carry floor (prevents 3-support / 0-carry degenerate comps)
    if support_cnt == 2 and n >= 4:
        comp_adj -= 5.5
    elif support_cnt >= 3 and n >= 4:
        comp_adj -= 12.0
    if carry_cnt <= 1 and n >= 5:
        comp_adj -= 9.5

    # 3. Damage split using true damage dealers (excludes LOW pure tanks & pure enchanters)
    eff_ad = ad_dmg_cnt + (1 if hyb_dmg_cnt >= 1 else 0)
    eff_ap = ap_dmg_cnt + (1 if hyb_dmg_cnt >= 1 else 0)
    if n >= 4 and carry_cnt >= 3 and (ad_dmg_cnt == carry_cnt or ap_dmg_cnt == carry_cnt):
        comp_adj -= 10.5
    elif n >= 4 and (ad_dmg_cnt >= 4 or ap_dmg_cnt >= 4):
        comp_adj -= 2.5
    elif eff_ad >= 1 and eff_ap >= 1:
        comp_adj += 4.5

    # 4. CC & team sustain synergy
    if cc_cnt >= 2:
        comp_adj += 3.2
    elif cc_cnt == 0 and n >= 4:
        comp_adj -= 3.0
    if sus_cnt >= 1 and carry_cnt >= 2 and support_cnt <= 1:
        comp_adj += 2.6

    return base + comp_adj


def _score_five(feats: tuple[_HeroFeat, ...], goal_mode: str) -> float:
    n = len(feats)
    if n == 0:
        return 0.0

    wr_sum = 0.0
    ad_dmg_cnt = 0
    ap_dmg_cnt = 0
    hyb_dmg_cnt = 0
    tank_cnt = 0
    support_cnt = 0
    engage_cnt = 0
    warden_cnt = 0
    cc_cnt = 0
    sus_cnt = 0
    bal_sum = 0.0
    ceil_sum = 0.0
    low_wr_pen_sum = 0.0

    for f in feats:
        wr_sum += f.win_rate
        dmg = _feat_damage_profile(f)
        if dmg == "AD":
            ad_dmg_cnt += 1
        elif dmg == "AP":
            ap_dmg_cnt += 1
        elif dmg == "HYBRID":
            hyb_dmg_cnt += 1
        if f.role == "TANK":
            tank_cnt += 1
        elif f.role == "SUPPORT":
            support_cnt += 1
        fl = _feat_frontline_tier(f)
        if fl == "ENGAGE":
            engage_cnt += 1
        elif fl == "WARDEN":
            warden_cnt += 1
        if f.has_cc:
            cc_cnt += 1
        if f.has_sustain:
            sus_cnt += 1
        bal_sum += f.balance_edge
        ceil_sum += f.ceiling_bonus
        low_wr_pen_sum += f.low_wr_penalty

    raw = _score_counts(
        n=n,
        wr_sum=wr_sum,
        bal_sum=bal_sum,
        ceil_sum=ceil_sum,
        low_wr_pen_sum=low_wr_pen_sum,
        ad_dmg_cnt=ad_dmg_cnt,
        ap_dmg_cnt=ap_dmg_cnt,
        hyb_dmg_cnt=hyb_dmg_cnt,
        tank_cnt=tank_cnt,
        support_cnt=support_cnt,
        engage_cnt=engage_cnt,
        warden_cnt=warden_cnt,
        cc_cnt=cc_cnt,
        sus_cnt=sus_cnt,
        goal_mode=goal_mode,
    )
    return round(max(10.0, min(99.5, raw)), 1)


def _find_best_five(pool_feats: list[_HeroFeat], mode: str) -> BestFiveComp | None:
    """Fast C(n,5) enumerator (n <= 15 -> max 3003 combos, <10ms)."""
    if len(pool_feats) < 5:
        return None

    packed = []
    for f in pool_feats:
        dmg = _feat_damage_profile(f)
        fl = _feat_frontline_tier(f)
        packed.append(
            (
                f,
                f.win_rate,
                1 if dmg == "AD" else 0,
                1 if dmg == "AP" else 0,
                1 if dmg == "HYBRID" else 0,
                1 if f.role == "TANK" else 0,
                1 if f.role == "SUPPORT" else 0,
                1 if fl == "ENGAGE" else 0,
                1 if fl == "WARDEN" else 0,
                1 if f.has_cc else 0,
                1 if f.has_sustain else 0,
                f.balance_edge,
                f.ceiling_bonus,
                f.low_wr_penalty,
            )
        )

    evaluated = 0
    top_raw = -1e9
    top_tuple: tuple[_HeroFeat, ...] | None = None

    for a, b, c, d, e in combinations(packed, 5):
        evaluated += 1
        raw = _score_counts(
            n=5,
            wr_sum=a[1] + b[1] + c[1] + d[1] + e[1],
            bal_sum=a[11] + b[11] + c[11] + d[11] + e[11],
            ceil_sum=a[12] + b[12] + c[12] + d[12] + e[12],
            low_wr_pen_sum=a[13] + b[13] + c[13] + d[13] + e[13],
            ad_dmg_cnt=a[2] + b[2] + c[2] + d[2] + e[2],
            ap_dmg_cnt=a[3] + b[3] + c[3] + d[3] + e[3],
            hyb_dmg_cnt=a[4] + b[4] + c[4] + d[4] + e[4],
            tank_cnt=a[5] + b[5] + c[5] + d[5] + e[5],
            support_cnt=a[6] + b[6] + c[6] + d[6] + e[6],
            engage_cnt=a[7] + b[7] + c[7] + d[7] + e[7],
            warden_cnt=a[8] + b[8] + c[8] + d[8] + e[8],
            cc_cnt=a[9] + b[9] + c[9] + d[9] + e[9],
            sus_cnt=a[10] + b[10] + c[10] + d[10] + e[10],
            goal_mode=mode,
        )
        if raw > top_raw:
            top_raw = raw
            top_tuple = (a[0], b[0], c[0], d[0], e[0])

    if top_tuple is None:
        return None

    t_ad = sum(1 for f in top_tuple if f.role == "AD")
    t_ap = sum(1 for f in top_tuple if f.role == "AP")
    t_tk = sum(1 for f in top_tuple if f.role == "TANK")
    t_sup = sum(1 for f in top_tuple if f.role == "SUPPORT")
    comp_lbl = f"{t_ad}AD·{t_ap}AP·{t_tk}坦·{t_sup}辅" if t_sup > 0 else f"{t_ad}AD·{t_ap}AP·{t_tk}坦"
    tags = (comp_lbl, "爽局高上限" if mode == "fun" else "冲分最优")
    return BestFiveComp(
        hero_ids=tuple(f.hero_id for f in top_tuple),
        hero_names=tuple(f.name for f in top_tuple),
        score=_score_five(top_tuple, mode),
        evaluated_combos=evaluated,
        tags=tags,
    )


def _swap_reason(
    cand: _HeroFeat,
    teammates: tuple[_HeroFeat, ...],
    goal_mode: str,
    *,
    my_hero: _HeroFeat | None = None,
    delta: float = 0.0,
) -> str:
    if delta < 1.5:
        return ""

    ad_dmg_cnt = sum(1 for f in teammates if _feat_damage_profile(f) == "AD")
    ap_dmg_cnt = sum(1 for f in teammates if _feat_damage_profile(f) == "AP")
    hyb_dmg_cnt = sum(1 for f in teammates if _feat_damage_profile(f) == "HYBRID")
    carry_cnt = ad_dmg_cnt + ap_dmg_cnt + hyb_dmg_cnt
    tank_cnt = sum(1 for f in teammates if f.role == "TANK")
    support_cnt = sum(1 for f in teammates if f.role == "SUPPORT")
    engage_cnt = sum(1 for f in teammates if _feat_frontline_tier(f) == "ENGAGE")
    warden_cnt = sum(1 for f in teammates if _feat_frontline_tier(f) == "WARDEN")
    jugg_cnt = sum(1 for f in teammates if _feat_frontline_tier(f) == "JUGGERNAUT")
    cc_cnt = sum(1 for f in teammates if f.has_cc)
    sus_cnt = sum(1 for f in teammates if f.has_sustain)

    cand_fl = _feat_frontline_tier(cand)
    cand_dmg = _feat_damage_profile(cand)

    # 1. Frontline gap
    if engage_cnt == 0 and warden_cnt == 0:
        if cand_fl == "ENGAGE":
            return "补开团先手" if jugg_cnt >= 1 else "补前排开团"
        if cand_fl == "WARDEN":
            return "补前排保排"

    # 2. Pure mono-damage break (strictly real AD/AP carries, never LOW supports or HYBRID)
    if cand_dmg == "AD" and ad_dmg_cnt == 0 and hyb_dmg_cnt == 0 and ap_dmg_cnt >= 3:
        return "破纯AP困局"
    if cand_dmg == "AP" and ap_dmg_cnt == 0 and hyb_dmg_cnt == 0 and ad_dmg_cnt >= 3:
        return "破纯AD困局"

    # 3. Over-tanked / over-supported carry relief
    if (
        my_hero is not None
        and my_hero.role in ("TANK", "SUPPORT")
        and (tank_cnt >= 2 or support_cnt >= 1)
        and cand_dmg in ("AD", "AP", "HYBRID")
        and carry_cnt <= 2
    ):
        return "补足输出核"

    # 4. Fun mode carry ceiling (strictly real carry ceiling, never enchanter/tank)
    if goal_mode == "fun" and cand.is_carry_ceiling:
        return "高上限爽局核"

    # 5. Hard CC gap
    if cand.has_cc and cc_cnt == 0:
        return "补先手强控" if cand_fl == "ENGAGE" else "补关键控制"

    # 6. Team sustain gap (strict: only when teammates lack team sustain AND enchanter support)
    if cand.has_sustain and sus_cnt == 0 and support_cnt == 0:
        return "补盾奶拉扯"

    # 7. Escaping a low-WR pit (when candidate itself is below 50.5% WR)
    if (
        my_hero is not None
        and my_hero.win_rate < 0.465
        and cand.win_rate >= my_hero.win_rate + 0.025
        and cand.win_rate < 0.505
    ):
        return "替换弱势位"

    # 8. Strict high-winrate upgrade gate
    if cand.win_rate >= 0.505 and (my_hero is None or cand.win_rate >= my_hero.win_rate + 0.01):
        return "高胜率补强"

    return "阵容更适配"


def analyze_champ_select_pool(
    my_hero_id: str | None,
    team_hero_ids: Sequence[str],
    bench_hero_ids: Sequence[str],
    store: DataStore,
    goal_mode: str = "climb",
) -> TeamCompAnalysis:
    """Compute current team score, per-bench swap marginal gains, gap badges, and C(n,5) optimal 5-man comp."""
    mode = "fun" if str(goal_mode).strip().lower() == "fun" else "climb"
    my_hid = str(my_hero_id).strip() if my_hero_id is not None and str(my_hero_id).strip() else ""
    team_unique = list(
        dict.fromkeys(
            ([my_hid] if my_hid else [])
            + [str(h).strip() for h in team_hero_ids if h is not None and str(h).strip()]
        )
    )
    team_set = set(team_unique)
    bench_unique = [
        h
        for h in dict.fromkeys(str(x).strip() for x in bench_hero_ids if x is not None and str(x).strip())
        if h not in team_set
    ]

    feats_by_id: dict[str, _HeroFeat] = {}
    for hid in team_unique + bench_unique:
        ft = _extract_feat(hid, store)
        if ft is not None:
            feats_by_id[hid] = ft

    team_feats = tuple(feats_by_id[h] for h in team_unique if h in feats_by_id)
    current_score = _score_five(team_feats, mode)

    # Identify missing roles & role counts (SSOT consumed by both summary_text and ChampSelectOverlay)
    ad_cnt = sum(1 for f in team_feats if f.role == "AD")
    ap_cnt = sum(1 for f in team_feats if f.role == "AP")
    tank_cnt = sum(1 for f in team_feats if f.role == "TANK")
    sup_cnt = sum(1 for f in team_feats if f.role == "SUPPORT")
    ad_dmg_cnt = sum(1 for f in team_feats if _feat_damage_profile(f) == "AD")
    ap_dmg_cnt = sum(1 for f in team_feats if _feat_damage_profile(f) == "AP")
    hyb_dmg_cnt = sum(1 for f in team_feats if _feat_damage_profile(f) == "HYBRID")
    carry_cnt = ad_dmg_cnt + ap_dmg_cnt + hyb_dmg_cnt
    engage_cnt = sum(1 for f in team_feats if _feat_frontline_tier(f) == "ENGAGE")
    warden_cnt = sum(1 for f in team_feats if _feat_frontline_tier(f) == "WARDEN")
    total = len(team_feats)

    needed: set[str] = set()
    if total >= 3 and (engage_cnt + warden_cnt) == 0:
        needed.add("TANK")
    if total >= 3 and (
        ap_dmg_cnt >= 4
        or (carry_cnt >= 3 and ap_dmg_cnt == carry_cnt)
        or (ap_dmg_cnt >= 3 and ad_dmg_cnt == 0 and hyb_dmg_cnt == 0)
    ):
        needed.add("AD")
    if total >= 3 and (
        ad_dmg_cnt >= 4
        or (carry_cnt >= 3 and ad_dmg_cnt == carry_cnt)
        or (ad_dmg_cnt >= 3 and ap_dmg_cnt == 0 and hyb_dmg_cnt == 0)
    ):
        needed.add("AP")
    if total >= 4 and (tank_cnt >= 3 or sup_cnt >= 2) and carry_cnt <= 2:
        needed.add("CARRY")

    # Single-source bench gap badges
    bench_gap_badges: dict[str, str] = {}
    for bhid in bench_unique:
        bfeat = feats_by_id.get(bhid)
        if bfeat is None:
            continue
        b_fl = _feat_frontline_tier(bfeat)
        b_dmg = _feat_damage_profile(bfeat)
        if "TANK" in needed and b_fl in ("ENGAGE", "WARDEN"):
            bench_gap_badges[bhid] = "补前排"
        elif "AD" in needed and b_dmg == "AD":
            bench_gap_badges[bhid] = "补AD"
        elif "AP" in needed and b_dmg == "AP":
            bench_gap_badges[bhid] = "补AP"
        elif "CARRY" in needed and b_dmg in ("AD", "AP", "HYBRID"):
            bench_gap_badges[bhid] = "补输出"

    # 1. Per-bench swap marginal gain (fixing teammates constant, swapping only my_hero_id)
    swap_deltas: dict[str, tuple[float, str]] = {}
    best_swap: SwapRecommendation | None = None
    if my_hid and my_hid in feats_by_id and bench_unique:
        my_feat = feats_by_id[my_hid]
        mates = tuple(f for f in team_feats if f.hero_id != my_hid)
        for bhid in bench_unique:
            bfeat = feats_by_id.get(bhid)
            if bfeat is None:
                continue
            cand_team = (*mates, bfeat)
            cand_score = _score_five(cand_team, mode)
            delta = round(cand_score - current_score, 1)
            reason = _swap_reason(bfeat, mates, mode, my_hero=my_feat, delta=delta)
            swap_deltas[bhid] = (delta, reason)
            if delta >= 1.5 and (best_swap is None or delta > best_swap.score_delta):
                best_swap = SwapRecommendation(
                    hero_id=bhid,
                    hero_name=bfeat.name,
                    score_delta=delta,
                    new_team_score=cand_score,
                    reason=reason,
                )

    # 2. Full-pool C(n,5) enumeration (capped to 15 unique champions -> max 3003 combos, <10ms)
    pool_feats = list(feats_by_id.values())[:15]
    best_five = _find_best_five(pool_feats, mode)

    # 3. Unified actionable summary
    comp_counts_txt = (
        f"{ad_cnt}AD·{ap_cnt}AP·{tank_cnt}坦·{sup_cnt}辅"
        if sup_cnt > 0
        else f"{ad_cnt}AD·{ap_cnt}AP·{tank_cnt}坦"
    )
    is_warn = False
    if total < 3:
        summary_text = ""
    elif best_swap is not None and (best_swap.score_delta >= 4.0 or needed):
        is_warn = bool(needed)
        gap_suffix = (
            " · 仍缺前排"
            if ("TANK" in needed and "前排" not in best_swap.reason and "开团" not in best_swap.reason)
            else ""
        )
        summary_text = f"⚡ 建议换【{best_swap.hero_name}】阵容分+{best_swap.score_delta:.1f} · {best_swap.reason}{gap_suffix}"
    elif needed:
        is_warn = True
        tank_gap_lbl = "开团前排" if (tank_cnt >= 1 and (engage_cnt + warden_cnt) == 0) else "前排"
        gap_map = {"TANK": tank_gap_lbl, "AD": "物理", "AP": "法伤", "CARRY": "输出"}
        gap_txt = "/".join(gap_map[r] for r in ("TANK", "AD", "AP", "CARRY") if r in needed)
        summary_text = f"⚠ 阵容缺{gap_txt} ({comp_counts_txt} · 阵容分 {current_score:.1f})"
    else:
        pct_opt = int(round((current_score / best_five.score) * 100)) if (best_five and best_five.score > 0) else 100
        summary_text = f"✓ 阵容均衡 ({comp_counts_txt} · 阵容分 {current_score:.1f} · 达池内最优选 {min(100, pct_opt)}%)"

    return TeamCompAnalysis(
        goal_mode=mode,
        current_score=current_score,
        best_swap=best_swap,
        swap_deltas=swap_deltas,
        best_five=best_five,
        summary_text=summary_text,
        is_warn=is_warn,
        needed_roles=frozenset(needed),
        bench_gap_badges=bench_gap_badges,
        role_counts=(ad_cnt, ap_cnt, tank_cnt, sup_cnt),
    )
