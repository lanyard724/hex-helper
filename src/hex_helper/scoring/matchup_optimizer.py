"""Real-time 10-player team comp & enemy build counter-optimization engine (<5ms local)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, Sequence

from hex_helper.data.augment_combos import get_augment_combo_db
from hex_helper.data.hero_signatures import get_hero_signature_db
from hex_helper.data.item_exclusions import get_item_exclusion_db
from hex_helper.data.provider import ItemRecStat, ItemStaticInfo
from hex_helper.data.special_builds import (
    SUPPORT_TANK_AURA_ITEM_IDS,
    SpecialAugmentBuild,
    get_special_augment_db,
)
from hex_helper.data.store import SIX_DIGIT_ITEM_ALIASES, DataStore, _MAYHEM_ITEM_PREFIXES
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import (
    DOUBLE_CRIT_HERO_IDS,
    NO_ULT_FORBIDDEN_ITEM_IDS,
    UPGRADE_IE_AUGMENT_ID,
    YUNTAL_ITEM_IDS,
    detect_profile_override,
    estimate_committed_item_crit_chance,
    evaluate_augment_synergies,
    get_augment_forbidden_item_ids,
    get_special_augment_candidate_items,
    item_is_owned,
    normalize_item_id,
    resolve_special_builds,
)
from hex_helper.scoring.curve_calibration import (
    NON_MARKSMAN_RANGED_HERO_IDS,
    compute_double_lethality_collector_adjustment,
    compute_midlate_curve_adjustment,
    is_non_crit_melee_ad_fighter,
)
from hex_helper.scoring.destiny import DESTINY_AUGMENT_ID, rank_destiny_items
from hex_helper.scoring.augment_item_conditioning import compute_augment_item_conditioning
from hex_helper.scoring.heartsteel_policy import (
    classify_enemy_frontline_counts,
    compute_heartsteel_comp_adjustment,
)
from hex_helper.scoring.item_plan_guards import (
    LOST_CHAPTER_STARTER_IDS,
    compute_lost_chapter_late_decay,
    has_unambiguous_heartsteel_sunk_credit,
    is_heartsteel_midgame_blocked,
    is_lost_chapter_plan_blocked,
    should_skip_stale_core_starter,
)
from hex_helper.scoring.plan_reconcile_rules import (
    compute_locked_norm_bonus,
    should_purge_zero_credit_decayed_lock,
    should_skip_1204_overhaul_for_crit_hero,
    should_switch_lock_for_sunk_advantage,
)
from hex_helper.scoring.trap_warnings import (
    NO_MANA_HERO_IDS,
    SlotAlternativeRec,
    TrapWarningRec,
    build_slot_alternatives,
    evaluate_trap_warnings,
)
from hex_helper.scoring.quant_combat_math import (
    ARAM_UNAVAILABLE_ITEM_IDS,
    classify_hybrid_damage_lean,
    compute_ally_aware_tank_utility_candidates_and_bonus,
    compute_armor_ehp_decay_factor,
    compute_core_build_quality_weight,
    effective_core_build_win_rate,
    compute_mr_ehp_tier_adjustment,
    compute_pen_vs_bork_shred_adjustment,
    compute_tempo_curve_adjustment,
    extract_quant_match_context,
    is_mage_hp_ap_item,
    is_zero_ad_hp_as_item_blocked,
)
from hex_helper.scoring.threat_analyzer import (
    ACTIVE_GW_ITEM_IDS,
    ALL_GW_ITEM_IDS,
    GRIEVOUS_WOUNDS_ITEMS,
    HEAL_ITEM_IDS,
    HIGH_HEAL_HEROES,
    OFFENSIVE_GW_ITEMS,
    PASSIVE_GW_ITEM_IDS,
    PURE_TANK_MR_DEFENSE_ITEMS,
    SLOT1_COMPLETE_GW_IDS,
    compute_early_gw_component_hint,
    compute_gw_item_adjustment,
    compute_gw_pressure,
    compute_low_ap_mr_mismatch_penalty,
    count_team_ap_champions,
    effective_component_credit_for_item,
    normalize_gw_override,
    scan_ally_grievous_coverage,
    score_enemy_heal_contribution,
)

HIGH_SHIELD_HEROES = {
    "卡尔玛", "Karma", "璐璐", "Lulu", "迦娜", "Janna", "塔姆", "TahmKench",
    "艾翁", "Ivern", "萨勒芬妮", "Seraphine", "慎", "Shen", "拉克丝", "Lux",
    "莫甘娜", "Morgana", "瑟提", "Sett", "莫德凯撒", "Mordekaiser",
    "奥莉安娜", "Orianna", "芮尔", "Rell", "诺提勒斯", "Nautilus",
    "乌迪尔", "Udyr", "锐雯", "Riven", "米利欧", "Milio", "李青", "LeeSin",
}

HIGH_CC_HEROES = {
    "玛尔扎哈", "Malzahar", "莫甘娜", "Morgana", "蕾欧娜", "Leona",
    "诺提勒斯", "Nautilus", "丽桑卓", "Lissandra", "安妮", "Annie",
    "阿木木", "Amumu", "维迦", "Veigar", "拉克丝", "Lux", "锤石", "Thresh",
    "布里茨", "Blitzcrank", "斯卡纳", "Skarner", "瑟庄妮", "Sejuani",
    "艾希", "Ashe", "韦鲁斯", "Varus", "费德提克", "Fiddlesticks",
    "妮蔻", "Neeko", "枷萝", "婕拉", "Zyra", "茂凯", "Maokai", "阿利斯塔", "Alistar",
    "芮尔", "Rell", "奥恩", "Ornn", "波比", "Poppy", "扎克", "Zac",
    "布隆", "Braum", "古拉加斯", "Gragas", "赛恩", "Sion", "加里奥", "Galio",
    "科加斯", "Chogath", "拉莫斯", "Rammus", "慎", "Shen", "奎桑提", "KSante",
    "墨菲特", "Malphite", "萨勒芬妮", "Seraphine", "娜美", "Nami", "派克", "Pyke", "巴德", "Bard",
}

_MELEE_AD_BRUISER_HERO_IDS: frozenset[str] = frozenset(
    {
        "2", "5", "19", "24", "39", "56", "58", "59", "62", "64", "75", "77",
        "80", "83", "86", "92", "106", "114", "120", "122", "131", "141", "164",
        "200", "233", "234", "240", "254", "266", "420", "421", "799", "875",
        "897", "904",
    }
)
_CRIT_MELEE_AD_HERO_IDS: frozenset[str] = frozenset(
    {"11", "23", "41", "157", "234", "777", "895"}
)
_RANGED_MARKSMAN_HERO_IDS: frozenset[str] = frozenset(
    {
        "15", "18", "21", "22", "29", "42", "51", "67", "81", "96", "104",
        "110", "119", "126", "133", "145", "166", "202", "203", "221", "222",
        "235", "236", "360", "429", "498", "523", "804", "901",
    }
)
_SKILL_AD_RANGED_HERO_IDS: frozenset[str] = frozenset({"110", "126"})
_NON_MARKSMAN_RANGED_HERO_IDS: frozenset[str] = NON_MARKSMAN_RANGED_HERO_IDS
_MELEE_AP_SKIRMISH_HERO_IDS: frozenset[str] = frozenset(
    {
        "3", "8", "27", "28", "31", "32", "50", "54", "55", "57",
        "60", "68", "76", "79", "82", "84", "85", "102", "105", "131",
        "154", "245", "517", "518", "876", "887", "893",
    }
)
_OPENING_MAGE_CHAPTER_OR_MIRROR_IDS: frozenset[str] = frozenset({"3802", "4642"})
_AD_BRUISER_SIGNAL_ITEMS: frozenset[str] = frozenset(
    {"6610", "3078", "3071", "6631", "6630", "3053", "3161", "3748"}
)
_PURE_TANK_MR_EXEMPT_ITEMS: frozenset[str] = frozenset({"4401", "2504", "3065"})

SHIELD_ITEM_IDS = {
    "3156", "3190", "3040", "3119", "3121", "3053", "6673", "3107", "3222",
    "2526", "2530", "2525", "3430",
}
S16_ITEM_IDS = frozenset(
    {"2517", "2510", "6697", "3430", "2512", "2523", "4011", "2526", "2524", "2525"}
)
ENCHANTER_SUPPORT_ITEM_IDS: frozenset[str] = frozenset(
    {
        "6617",  # 月石再生器
        "2526",  # 耳语头环
        "2530",  # 歌之权冠
        "3504",  # 炽热香炉
        "6616",  # 流水法杖
        "3107",  # 救赎
        "6621",  # 黎明核心
        "3222",  # 米凯尔的祝福
        "6620",  # 海力亚的回响
        "2065",  # 舒瑞娅的战歌
        "4011",  # 花晓之剑
    }
)
_HYBRID_BRIDGE_AUGMENT_IDS: frozenset[str] = frozenset({"1054", "1029", "1129"})
_SUPPORT_AURA_AUGMENT_IDS: frozenset[str] = frozenset({"1324", "1002", "1420", "3149", "3163"})
_PASSIVE_TANK_COUNTER_ITEMS: frozenset[str] = frozenset(
    {"3075", "3143", "3110", "2504", "4401", "2502", "3068", "6664"}
)

# Curated situational counter items per damage profile (only added when threat triggers)
PROFILE_COUNTER_ITEMS: dict[str, tuple[str, ...]] = {
    "AD": ("3033", "6609", "3036", "3153", "3156", "3053", "6695", "3139", "6333", "3123"),
    "AP": ("3165", "3135", "3137", "6653", "4645", "3157", "3102", "3916"),
    "TANK": ("3075", "2504", "4401", "3143", "3110", "3065", "3084", "2502", "8020"),
    "SUPPORT": ("6617", "2526", "3107", "3222", "3504", "6616", "6621", "4011", "3165", "3916", "3190", "3157"),
    "HYBRID": ("3153", "3115", "6653", "3165", "3033", "3157", "3156", "6333", "3102"),
}

LATE_STACKER_ITEM_IDS: frozenset[str] = frozenset(
    {"3084", "6657", "3003", "3004", "3119", "2526", "6697", "3032", "6676"}
)
_TEAR_BASE_IDS: frozenset[str] = frozenset({"3003", "3004", "3119", "2526"})
_TEAR_STACKED_IDS: frozenset[str] = frozenset({"3040", "3042", "3121", "2530"})
_NON_ARAM_PREFIXES: tuple[str, ...] = ("44", "77")
_PLAN_FALLBACK_PREFIXES: tuple[str, ...] = ("12", "22", "32")
UPGRADE_AUGMENT_TARGET_ITEMS: dict[str, tuple[str, ...]] = {
    "1318": ("3157",),  # 升级：中娅
    "1319": ("3068", "6664"),  # 升级：献祭
    "1320": ("6676",),  # 升级：收集者
    "1336": ("3031",),  # 升级：无尽之刃
    "1379": ("4011",),  # 升级：花晓之剑
    "1996": ("3078", "3100", "6662", "2510", "3508"),  # 升级：耀光
    "2140": ("3074",),  # 升级：贪欲九头蛇
    "2143": ("6610",),  # 升级：焚天
    "2157": ("6333",),  # 升级：死亡之舞
    "3150": ("4646",),  # 升级：风暴狂涌
}
_QUEST_MULTI_ITEM_TARGETS: dict[str, tuple[str, ...]] = {
    "2141": ("3074", "3748", "6698"),
    "1361": ("3068", "6664"),
    "1156": ("3089", "3157"),
}
_RECURSION_HASTE_AUGMENT_IDS: frozenset[str] = frozenset({"1068", "1388"})
_AP_SPELL_CYCLE_ITEM_IDS: frozenset[str] = frozenset(
    {"3118", "4645", "4646", "3089", "3003", "6655", "2503", "3135", "4628", "4629", "3137"}
)


def _strip_mode_prefix_only(item_id: str | int) -> str:
    """Strip 6-digit ARAM/Arena mode prefixes without collapsing stacked Tear IDs to base IDs."""
    s = str(item_id).strip()
    s = SIX_DIGIT_ITEM_ALIASES.get(s, s)
    if len(s) == 6 and s[:2] in _MAYHEM_ITEM_PREFIXES:
        s = s[2:]
    return s


def _owned_unstacked_tear_base_ids(my_items: Sequence[str]) -> set[str]:
    """Return unstacked Tear base IDs currently owned (strictly excluding 3040/3042/3121/2530)."""
    owned_unstacked: set[str] = set()
    for raw in my_items:
        base = _strip_mode_prefix_only(raw)
        if base in _TEAR_BASE_IDS:
            owned_unstacked.add(base)
    return owned_unstacked
_TEMPLATE_PROFILE_LABELS: dict[str, str] = {
    "TANK": "重装坦",
    "AP": "AP法强",
    "AD": "物理AD",
    "SUPPORT": "软辅",
    "HYBRID": "双修",
}

ARMOR_PEN_ITEMS = {"3036", "3033", "3071", "6694", "3035"}
HP_SHRED_ITEMS = {"3153", "6653"}
MAGIC_PEN_ITEMS = {"3135", "3137", "4645", "3118", "8010"}
PHYSICAL_ONLY_ITEMS = {"3033", "3036", "3123", "6609", "6694", "3035", "3071", "6695", "6697"}
SLOT1_HARD_LATE_AMPLIFIER_IDS: frozenset[str] = frozenset({"3089", "2501", "3026"})
SLOT1_LATE_PEN_IDS: frozenset[str] = frozenset({"3036", "6694", "3135", "3137"})
_SLOT1_PEN_DEDICATED_COMP_MAP: dict[str, tuple[str, ...]] = {
    "3036": ("3035",),
    "6694": ("3035",),
    "3135": ("4630",),
    "3137": ("4630",),
}
# Static-stats-absent fallback sets prevent AD/Tank items (e.g. 3156, 2502) from leaking when DDragon stats are {}
_PHYSICAL_FALLBACK_IDS: frozenset[str] = frozenset(PHYSICAL_ONLY_ITEMS) | frozenset(
    {
        "3156",
        "3053",
        "6333",
        "3031",
        "6676",
        "3032",
        "3142",
        "6696",
        "6699",
        "3072",
        "3074",
        "3078",
        "6610",
        "6692",
        "2517",
    }
)
_PURE_TANK_FALLBACK_IDS: frozenset[str] = frozenset(
    {"3084", "3083", "2502", "2504", "4401", "3065", "3075", "3143", "3110", "3068", "6664", "6662"}
)
MAGIC_ONLY_ITEMS = {"3135", "3137", "3165", "3916"}
MR_DEFENSE_ITEMS = {"3156", "3102", "2504", "4401", "3065", "3139", "8020", "6664"}
ARMOR_DEFENSE_ITEMS = {"3157", "6333", "3075", "3143", "3110", "2502"}
QSS_CC_ITEMS = {"3139", "3140", "3102", "3814"}
SHIELD_BREAK_ITEMS: frozenset[str] = frozenset({"6695"})
_STARTER_GUARDIAN_IDS: frozenset[str] = frozenset({"3112", "2051", "3184", "3177"})
_SHEEN_CORE_IDS: frozenset[str] = frozenset({"3078", "3100", "6662", "2510", "3508"})
_OFFENSIVE_HYBRID_AUGMENT_IDS: frozenset[str] = frozenset(
    {"3086", "1054", "1029", "1206", "3048", "3058", "1225", "1092"}
)
_OFFENSIVE_HYBRID_CORE_ITEMS: frozenset[str] = frozenset(
    {"3115", "3118", "6653", "3153", "3124", "2510", "3087", "3146", "3078", "3100", "4645", "3089"}
)

# Trinkets / free Poro-Snax (including ARAM Mayhem 220013) never occupy any of the 6 main inventory slots
TRINKET_AND_FREE_ITEM_IDS = {"2052", "2054", "220013", "3340", "3363", "3364", "3330", "3513"}
# Completed Tier-2 / Tier-3 boots (occupy 1 of the 6 main inventory slots)
TIER2_BOOT_IDS = {
    "3006", "3009", "3020", "3047", "3111", "3158", "3010", "3013",
    "3170", "3171", "3172", "3173", "3174", "3175", "3176",
}
ELIXIR_IDS = {"2138", "2139", "2140"}
_PROFILE_DEFAULT_ELIXIR: dict[str, tuple[str, str]] = {
    "AP": ("2139", "巫术合剂"),
    "TANK": ("2138", "钢铁合剂"),
    "AD": ("2140", "愤怒合剂"),
    "SUPPORT": ("2139", "巫术合剂"),
    "HYBRID": ("2139", "巫术合剂"),
}


@dataclass(frozen=True)
class InventoryStatus:
    complete_items: tuple[str, ...]
    tier2_boots_id: str
    tier2_boots_name: str
    tier2_boots_gold: int
    occupied_slots: int
    is_six_complete: bool
    is_full_build_with_boots: bool
    is_full_build: bool
    recommended_elixir_id: str
    recommended_elixir_name: str
    components: tuple[str, ...] = ()


def analyze_inventory_slots(
    store: DataStore,
    my_items: tuple[str, ...] | list[str],
    profile: str = "AP",
) -> InventoryStatus:
    """Inspect player's 6 real inventory slots (excluding trinkets/Poro-Snax) to detect true full-build state."""
    complete_items: list[str] = []
    components: list[str] = []
    tier2_boots_id = ""
    tier2_boots_name = ""
    tier2_boots_gold = 0
    occupied = 0

    for raw in my_items:
        raw_s = str(raw).strip()
        if not raw_s:
            continue
        nid = normalize_item_id(raw_s)
        if not nid or raw_s in ("220013",) or nid in TRINKET_AND_FREE_ITEM_IDS:
            continue
        info = store.get_item_info(nid)
        if info.name == "魄罗佳肴" or (info.gold == 0 and info.category != "complete_equipment"):
            continue
        occupied += 1
        is_t2_boot = (
            nid in TIER2_BOOT_IDS
            or (info.gold >= 900 and (info.name.endswith("靴") or info.name.endswith("胫甲")))
        )
        if is_t2_boot:
            if not tier2_boots_id:
                tier2_boots_id = nid
                tier2_boots_name = info.name
                tier2_boots_gold = info.gold
        elif info.category == "complete_equipment" or info.gold >= 2200:
            complete_items.append(nid)
        elif (
            nid not in _STARTER_GUARDIAN_IDS
            and nid not in ELIXIR_IDS
            and nid not in ("1001", "2422")
            and info.category not in ("boots", "consumable")
            and "Boots" not in (info.tags or ())
            and "Consumable" not in (info.tags or ())
            and "Trinket" not in (info.tags or ())
            and info.gold > 0
        ):
            components.append(nid)

    is_six_complete = len(complete_items) >= 6
    is_full_with_boots = (len(complete_items) == 5 and bool(tier2_boots_id))
    elx_id, elx_fallback = _PROFILE_DEFAULT_ELIXIR.get(profile, ("2139", "巫术合剂"))
    elx_info = store.get_item_info(elx_id)
    elx_name = elx_info.name if (elx_info.name and not elx_info.name.startswith("装备#")) else elx_fallback
    return InventoryStatus(
        complete_items=tuple(complete_items),
        tier2_boots_id=tier2_boots_id,
        tier2_boots_name=tier2_boots_name,
        tier2_boots_gold=tier2_boots_gold,
        occupied_slots=min(6, occupied),
        is_six_complete=is_six_complete,
        is_full_build_with_boots=is_full_with_boots,
        is_full_build=(is_six_complete or is_full_with_boots),
        recommended_elixir_id=elx_id,
        recommended_elixir_name=elx_name,
        components=tuple(components),
    )


@dataclass(frozen=True)
class MatchupThreatProfile:
    enemy_armor_score: float
    enemy_hp_score: float
    enemy_mr_score: float
    enemy_ad_ratio: float
    enemy_ap_ratio: float
    enemy_heal_score: float
    enemy_shield_score: float
    enemy_cc_score: float
    ally_has_grievous: bool
    ally_has_shield_break: bool
    top_threat_name: str
    top_threat_kda: str
    top_threat_type: str  # "AD" | "AP" | "MIXED"
    summary_tags: tuple[str, ...]
    enemy_snowball_count: int = 0
    enemy_exhaust_count: int = 0
    top_threat_spells: tuple[str, ...] = ()
    enemy_tank_count: int = 0
    enemy_mr_builder_count: int = 0
    ally_has_active_grievous: bool = False
    ally_only_passive_grievous: bool = False
    enemy_backline_heal_count: int = 0
    gw_override: str = "auto"
    gw_pressure: float = 0.0
    enemy_deaths_dance_count: int = 0
    enemy_melee_count: int = 0
    enemy_frontline_count: int = 0
    has_high_armor_tank: bool = False


@dataclass(frozen=True)
class DynamicItemRec:
    item_id: str
    name: str
    price: int
    affordable: bool
    gold_needed: int
    score: float
    win_rate: float | None
    games: int
    reasons: tuple[str, ...]
    tags: tuple[str, ...]
    score_breakdown: dict[str, float] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class FullBuildSwapCandidate:
    sell_item_id: str
    sell_item_name: str
    sell_refund: int
    buy_item_id: str
    buy_item_name: str
    buy_price: int
    net_gold_needed: int
    affordable_now: bool
    gap_type: str  # "anti_heal" | "anti_shield" | "armor_pen" | "magic_pen" | "anti_ad_burst" | "anti_ap_burst" | "boots_to_6th"
    urgency: str   # "critical" | "high" | "medium"
    reason: str    # Explicit "卖【原装备全名】→换【新装备全名】：敌方针对理由"


@dataclass(frozen=True)
class FullBuildSwapAnalysis:
    is_full_build: bool
    full_build_mode: str = ""
    protected_items: tuple[tuple[str, str, str], ...] = ()     # (item_id, item_name, protect_reason)
    replaceable_items: tuple[tuple[str, str, str], ...] = ()   # (item_id, item_name, weak_reason)
    urgent_counter_gaps: tuple[tuple[str, str, str], ...] = () # (gap_type, urgency, description)
    recommended_swap: FullBuildSwapCandidate | None = None
    prefer_elixir: bool = True
    summary: str = ""


@dataclass(frozen=True)
class NextBuyPlan:
    target: DynamicItemRec
    effective_cost: int
    affordable_now: bool
    gold_gap: int
    buy_now_hint: str
    remaining_build_path: tuple[str, ...]
    remaining_build_ids: tuple[str, ...] = ()
    backup: DynamicItemRec | None = None
    is_full_build: bool = False
    full_build_mode: str = ""  # "" | "six_complete" | "five_plus_boots"
    recommended_boots_id: str = ""
    recommended_boots_name: str = ""
    recommended_boots_reason: str = ""
    is_opening_buy: bool = False
    pivot_from_label: str = ""
    pivot_to_label: str = ""
    pivot_banner_text: str = ""
    active_profile: str = ""
    swap_analysis: FullBuildSwapAnalysis | None = None
    early_gw_component_id: str = ""
    early_gw_component_hint: str = ""
    alternatives: tuple[SlotAlternativeRec, ...] = ()
    trap_warnings: tuple[TrapWarningRec, ...] = ()


@dataclass(frozen=True)
class HeroBuildTemplate:
    profile: str  # "TANK" | "AP" | "AD" | "SUPPORT" | "HYBRID"
    label: str
    items: tuple[str, ...]
    source: str  # "bigdata" | "preset"
    win_rate: float | None = None
    games: int = 0


_PROFILE_CN_LABELS: dict[str, str] = {
    "AD": "物理",
    "AP": "法强",
    "TANK": "坦克",
    "SUPPORT": "软辅",
    "HYBRID": "双修",
}


def _score_item_archetype(
    info: ItemStaticInfo,
    *,
    is_owned_item: bool = False,
) -> tuple[float, float, float, float]:
    """Return (ad_pts, ap_pts, tank_pts, support_pts) for a single item."""
    if not info.name or info.name.startswith("装备#") or info.category == "consumable":
        return 0.0, 0.0, 0.0, 0.0
    nid = normalize_item_id(info.item_id)
    if not nid or nid in TRINKET_AND_FREE_ITEM_IDS or str(info.item_id) in TRINKET_AND_FREE_ITEM_IDS:
        return 0.0, 0.0, 0.0, 0.0

    tags = set(info.tags or ())
    if info.category == "boots" or "Boots" in tags or nid in TIER2_BOOT_IDS or nid == "1001":
        if nid == "3020":
            return 0.0, 25.0, 0.0, 0.0
        if nid == "3006":
            return 25.0, 0.0, 0.0, 0.0
        if nid in ("3047", "3111"):
            return 0.0, 0.0, 15.0, 0.0
        return 0.0, 0.0, 0.0, 0.0

    st = info.stats or {}
    ad_v = float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0)
    crit_v = float(st.get("FlatCritChanceMod", 0.0) or 0.0)
    as_v = float(st.get("PercentAttackSpeedMod", 0.0) or 0.0)
    ap_v = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
    armor_v = float(st.get("FlatArmorMod", 0.0) or 0.0)
    mr_v = float(st.get("FlatSpellBlockMod", 0.0) or 0.0)
    hp_v = float(st.get("FlatHPPoolMod", 0.0) or 0.0)

    is_complete = info.category == "complete_equipment" or info.gold >= 2200
    scale = 1.0 if (not is_owned_item or is_complete) else 0.45

    is_enchanter = (nid in ENCHANTER_SUPPORT_ITEM_IDS) or (
        ("ManaRegen" in tags or "Heal" in tags) and ap_v <= 75.0 and ad_v <= 0.0
    )
    if is_enchanter:
        return (
            0.0,
            ap_v * 0.35 * scale,
            hp_v * 0.03 * scale,
            85.0 * scale,
        )

    has_ad_identity = (
        ad_v > 0.0
        or ("Damage" in tags and ap_v <= 0.0)
        or (crit_v > 0.0 and ap_v <= 0.0)
        or (as_v > 0.0 and ap_v <= 0.0)
    )
    ad_pts = ad_v * 1.4
    if ap_v <= 0.0:
        ad_pts += crit_v * 120.0 + as_v * 65.0
        if ad_v <= 0.0 and "Damage" in tags:
            # Passive-AD bruiser items like Sterak's Gage (3053) omit FlatPhysicalDamageMod in DDragon
            ad_pts += 55.0

    ap_pts = ap_v * 1.05
    if ap_v > 0.0 and crit_v > 0.0:
        ap_pts += crit_v * 60.0

    if ad_v <= 0.0 and ap_v <= 0.0 and not has_ad_identity:
        tank_pts = armor_v * 1.3 + mr_v * 1.3 + hp_v * 0.13
    else:
        tank_pts = armor_v * 0.45 + mr_v * 0.45 + hp_v * 0.045

    return ad_pts * scale, ap_pts * scale, tank_pts * scale, 0.0


def _normalize_band_mode(data_band_mode: str | None) -> str:
    mode = str(data_band_mode or "all").strip().lower()
    return mode if mode in ("all", "blended", "high", "high_beta") else "all"


def _store_get_hero(store: DataStore, hero_id: str, band_mode: str = "all"):
    if band_mode != "all":
        try:
            return store.get_hero(hero_id, band_mode=band_mode)
        except TypeError:
            pass
    return store.get_hero(hero_id)


def _store_get_hero_item_recs(store: DataStore, hero_id: str, band_mode: str = "all") -> dict[str, ItemRecStat]:
    if band_mode != "all":
        try:
            return store.get_hero_item_recs(hero_id, band_mode=band_mode)
        except TypeError:
            pass
    return store.get_hero_item_recs(hero_id)


def _store_get_core_builds(store: DataStore, hero_id: str, band_mode: str = "all"):
    if band_mode != "all":
        try:
            return store.get_core_builds(hero_id, band_mode=band_mode)
        except TypeError:
            pass
    return store.get_core_builds(hero_id)


def _resolve_special_builds_for_hero(
    store: DataStore | None,
    selected_augment_ids: Sequence[str],
    hero_id: str | int | None = None,
    *,
    band_mode: str = "all",
    profile: str = "",
) -> list[SpecialAugmentBuild]:
    db = get_special_augment_db()
    out: list[SpecialAugmentBuild] = []
    seen: set[str] = set()
    for aid in selected_augment_ids:
        if hero_id is not None and str(hero_id).strip():
            try:
                entry = db.resolve_for_hero(
                    store, aid, hero_id, band_mode=band_mode, profile=profile
                )
            except TypeError:
                entry = db.resolve_for_hero(store, aid, hero_id, band_mode=band_mode)
        elif str(profile or "").strip():
            try:
                entry = db.resolve_for_hero(store, aid, None, band_mode=band_mode, profile=profile)
            except TypeError:
                entry = db.resolve(store, aid)
        else:
            entry = db.resolve(store, aid)
        if entry is not None and entry.augment_id not in seen:
            seen.add(entry.augment_id)
            out.append(entry)
    return out


def _filter_crit_guarded_1204_specials(
    store: DataStore | None,
    hero_id: str | int | None,
    my_items: Sequence[str],
    entries: list[SpecialAugmentBuild],
) -> list[SpecialAugmentBuild]:
    """Exclude 1204 Stackosaurus Rex overhaul when a self-stacking hero already committed to crit."""
    if not entries or not hero_id or not any(sp.augment_id == "1204" for sp in entries):
        return entries
    if not should_skip_1204_overhaul_for_crit_hero(hero_id, my_items, store):
        return entries
    return [sp for sp in entries if sp.augment_id != "1204"]


def _is_upgrade_augment_completed(augment_id: str, my_items: Sequence[str]) -> bool:
    if not my_items:
        return False
    targets = UPGRADE_AUGMENT_TARGET_ITEMS.get(str(augment_id or "").strip())
    if not targets:
        return False
    return any(item_is_owned(t, my_items) for t in targets)


def _downgrade_completed_upgrade_specials(
    entries: Sequence[SpecialAugmentBuild],
    my_items: Sequence[str],
) -> list[SpecialAugmentBuild]:
    """Release transformative/profile hijack once an upgrade augment's target item is already owned."""
    if not my_items:
        return list(entries)
    out: list[SpecialAugmentBuild] = []
    for sp in entries:
        if _is_upgrade_augment_completed(sp.augment_id, my_items):
            out.append(
                replace(
                    sp,
                    transformative=False,
                    allow_off_profile=False,
                    shifts_profile="",
                    force_items=(),
                    core_items=(),
                    required_tags=(),
                    stat_keys=(),
                    slot_tiers=(),
                    boost=min(sp.boost, 1.5),
                )
            )
        else:
            out.append(sp)
    return out


def _detect_profile_override_for_hero(
    store: DataStore | None,
    selected_augment_ids: Sequence[str],
    hero_id: str | int | None = None,
    *,
    band_mode: str = "all",
    profile: str = "",
    my_items: Sequence[str] = (),
) -> str:
    for entry in _resolve_special_builds_for_hero(
        store, selected_augment_ids, hero_id, band_mode=band_mode, profile=profile
    ):
        if _is_upgrade_augment_completed(entry.augment_id, my_items):
            continue
        if entry.shifts_profile:
            return entry.shifts_profile
    return ""


def _entries_forbidden_item_ids(entries: Sequence[SpecialAugmentBuild]) -> frozenset[str]:
    forbid_set: set[str] = set()
    for entry in entries:
        for raw_id in entry.forbid_items:
            nid = normalize_item_id(raw_id)
            if nid:
                forbid_set.add(nid)
        if entry.augment_id == "1004":
            forbid_set.update(NO_ULT_FORBIDDEN_ITEM_IDS)
    return frozenset(forbid_set)


def _special_candidates_from_entries(
    entries: Sequence[SpecialAugmentBuild],
) -> tuple[list[str], set[str]]:
    forbid_set = _entries_forbidden_item_ids(entries)
    candidates: list[str] = []
    exempt: set[str] = set()
    for entry in entries:
        for raw_id in (*entry.force_items, *entry.core_items):
            nid = normalize_item_id(raw_id)
            if not nid or nid in forbid_set:
                continue
            if nid not in candidates:
                candidates.append(nid)
            if entry.allow_off_profile or raw_id in entry.force_items:
                exempt.add(nid)
    return candidates, exempt


def _evaluate_augment_synergies_from_entries(
    entries: Sequence[SpecialAugmentBuild],
    item: ItemStaticInfo,
    *,
    owned_complete_count: int = 0,
    generic_tag_scale: float = 1.0,
) -> tuple[float, list[str]]:
    pos_bonus = 0.0
    neg_bonus = 0.0
    any_force = False
    top_core_hits = 0
    matched_labels: list[tuple[int, float, int, str]] = []
    norm_id = normalize_item_id(item.item_id)
    item_tags = set(item.tags)

    global_forbid = _entries_forbidden_item_ids(entries)
    if norm_id in global_forbid:
        forbid_hits = 0
        for entry in entries:
            entry_forbid = {normalize_item_id(x) for x in entry.forbid_items if str(x).strip()}
            if entry.augment_id == "1004":
                entry_forbid |= NO_ULT_FORBIDDEN_ITEM_IDS
            if norm_id in entry_forbid:
                forbid_hits += 1
        return round(-12.0 * max(1, forbid_hits), 2), []

    for seq_idx, entry in enumerate(entries):
        # Never boost an item explicitly gated off by force_item_gate (e.g. Heartsteel 3084 when gate failed)
        if entry.force_item_gate and not entry.force_items and norm_id == normalize_item_id(entry.gate_item_id):
            continue
        force_set = {normalize_item_id(x) for x in entry.force_items}
        core_list = [normalize_item_id(x) for x in entry.core_items]
        core_set = set(core_list)

        if entry.penalize_tags and (item_tags & set(entry.penalize_tags)):
            if item.stats.get("FlatPhysicalDamageMod", 0.0) <= 0 and norm_id not in core_set:
                neg_bonus -= 3.5
                continue

        if norm_id in force_set:
            add_score = max(entry.boost + 2.8, 7.6)
            pos_bonus += add_score
            any_force = True
            top_core_hits += 1
            matched_labels.append((0, -add_score, seq_idx, f"专属流派核心 · {entry.name}"))
        elif norm_id in core_set:
            idx = core_list.index(norm_id)
            if (
                idx < 4
                and entry.transformative
                and (
                    not entry.min_stat_thresholds
                    or not item.stats
                    or entry.item_meets_stat_or_tag_synergy(item, norm_id)
                )
            ):
                top_core_hits += 1
            if entry.transformative:
                pos_adj = 1.0 if idx < 2 else (-0.8 if idx >= 4 else 0.0)
                add_score = max(1.0, entry.boost + pos_adj)
            else:
                # Dampen low-boost generic tempo augments (e.g. 3078) in 0-1 complete phase so champ core
                # isn't hijacked, while keeping >=2.0 core synergy for build-shaping augments (e.g. 3094).
                pos_adj = 0.0 if idx < 4 else -0.8
                raw_core_add = max(0.8, entry.boost + pos_adj)
                if owned_complete_count < 2:
                    add_score = (
                        min(1.65, round(raw_core_add * 0.65, 2))
                        if entry.boost <= 2.5
                        else min(2.6, raw_core_add)
                    )
                else:
                    add_score = raw_core_add
            add_score = round(add_score + entry.get_slot_tier_bonus(norm_id, owned_complete_count), 2)
            pos_bonus += add_score
            matched_labels.append((1, -add_score, seq_idx, f"流派适配 · {entry.archetype}"))
        else:
            if entry.augment_id == "1056" and norm_id in ("6655", "6657"):
                continue
            if entry.item_meets_stat_or_tag_synergy(item, norm_id):
                tag_mult = 0.40 if (not entry.transformative and owned_complete_count < 2) else 0.55
                add_score = round(entry.boost * tag_mult * max(0.0, float(generic_tag_scale)), 2)
                if add_score > 0.0:
                    pos_bonus += add_score
                    matched_labels.append((2, -add_score, seq_idx, f"流派适配 · {entry.name}"))

    if any_force:
        capped_pos = min(9.2, pos_bonus)
    elif top_core_hits >= 2:
        capped_pos = min(8.6, 5.5 + max(0.0, pos_bonus - 5.5) * 0.65)
    elif pos_bonus > 5.0:
        capped_pos = min(6.0, 5.0 + (pos_bonus - 5.0) * 0.35)
    else:
        capped_pos = pos_bonus

    matched_labels.sort(key=lambda row: (row[0], row[1], row[2]))
    labels: list[str] = []
    for _, _, _, lbl in matched_labels:
        if lbl not in labels:
            labels.append(lbl)
    return round(capped_pos + neg_bonus, 2), labels


def _classify_items_profile(
    store: DataStore,
    item_ids: Sequence[str],
) -> str:
    """Classify a complete build sequence into TANK / SUPPORT / AP / AD."""
    ad_s = ap_s = tank_s = sup_s = 0.0
    for iid in item_ids:
        ad_p, ap_p, tk_p, sp_p = _score_item_archetype(store.get_item_info(iid))
        ad_s += ad_p
        ap_s += ap_p
        tank_s += tk_p
        sup_s += sp_p

    if sup_s >= max(ad_s, ap_s, tank_s) * 1.05 and sup_s > 45.0:
        return "SUPPORT"
    if tank_s >= max(ad_s, ap_s, sup_s) * 1.15 and tank_s > 60.0:
        return "TANK"
    if max(tank_s, sup_s) > 0.0 and max(tank_s, sup_s) >= max(ad_s, ap_s):
        return "TANK" if tank_s >= sup_s else "SUPPORT"
    if ap_s > ad_s * 1.15:
        return "AP"
    return "AD"


def get_hero_build_templates(
    store: DataStore | None,
    hero_id: str | int | None,
    *,
    data_band_mode: str = "all",
) -> list[HeroBuildTemplate]:
    """Extract distinct archetype build templates from big-data core builds and curated alt presets."""
    hid = str(hero_id).strip() if hero_id is not None else ""
    if store is None or not hid:
        return []
    band_mode = _normalize_band_mode(data_band_mode)
    core_builds = _store_get_core_builds(store, hid, band_mode)[:6]

    grouped: dict[str, list[tuple[Any, tuple[str, ...]]]] = {}
    for cb in core_builds:
        clean_items: list[str] = []
        for raw_iid in cb.items:
            nid = normalize_item_id(raw_iid)
            if not nid or nid in clean_items:
                continue
            if store.static.items and not _item_in_static_catalog(store, nid):
                continue
            if any(
                items_mutually_exclusive_in_plan(nid, prev, store=store)
                for prev in clean_items
            ):
                continue
            clean_items.append(nid)
        if not clean_items:
            continue
        prof = _classify_items_profile(store, clean_items)
        grouped.setdefault(prof, []).append((cb, tuple(clean_items)))

    templates: list[HeroBuildTemplate] = []
    seen_profiles: set[str] = set()
    for prof, cands in grouped.items():
        elig = [c for c in cands if c[0].games >= 15000] or cands
        best_wr = max(c[0].win_rate for c in elig)
        near_top = [c for c in elig if (best_wr - c[0].win_rate) <= 0.015] or elig
        chosen_cb, chosen_items = max(near_top, key=lambda c: (c[0].win_rate, c[0].games))
        seen_profiles.add(prof)
        templates.append(
            HeroBuildTemplate(
                profile=prof,
                label=_TEMPLATE_PROFILE_LABELS.get(prof, prof),
                items=chosen_items,
                source="bigdata",
                win_rate=float(chosen_cb.win_rate),
                games=int(chosen_cb.games),
            )
        )

    hero = _store_get_hero(store, hid, band_mode)
    sig = get_hero_signature_db().get(hid, hero.name if hero is not None else "")
    if sig is not None and sig.alt_templates:
        for alt in sig.alt_templates:
            prof = str(alt.profile or "").strip().upper()
            if not prof or prof in seen_profiles:
                continue
            alt_items: list[str] = []
            for raw_iid in alt.items:
                nid = normalize_item_id(raw_iid)
                if not nid or nid in alt_items:
                    continue
                if store.static.items and not is_valid_plan_item(store, nid):
                    continue
                if any(
                    items_mutually_exclusive_in_plan(nid, prev, store=store)
                    for prev in alt_items
                ):
                    continue
                alt_items.append(nid)
            if not alt_items:
                continue
            seen_profiles.add(prof)
            templates.append(
                HeroBuildTemplate(
                    profile=prof,
                    label=alt.label or _TEMPLATE_PROFILE_LABELS.get(prof, prof),
                    items=tuple(alt_items),
                    source="preset",
                )
            )
    return templates


def _accumulate_weighted_core_build_archetypes(
    store: DataStore,
    hero_id: str,
    band_mode: str = "all",
) -> tuple[float, float, float, float]:
    """Scan full core_builds weighted by games and return normalized (ad, ap, tank, support) archetype priors."""
    cbs = _store_get_core_builds(store, hero_id, band_mode)
    p_ad = p_ap = p_tk = p_sp = 0.0
    total_w = 0.0
    if cbs:
        parsed_cbs: list[tuple[Any, int, float]] = []
        for cb in cbs:
            cb_g = int(getattr(cb, "games", 1) or 1)
            raw_cb_wr = float(getattr(cb, "win_rate", 0.50) or 0.50)
            parsed_cbs.append((cb, cb_g, effective_core_build_win_rate(cb_g, raw_cb_wr)))
        best_cb_wr = max(eff_wr for _cb, _g, eff_wr in parsed_cbs)
        for cb, cb_g, cb_wr in parsed_cbs:
            w = compute_core_build_quality_weight(cb_g, cb_wr, best_cb_wr)
            cb_ad = cb_ap = cb_tk = cb_sp = 0.0
            cb_n = 0
            for iid in cb.items:
                ad_p, ap_p, tk_p, sp_p = _score_item_archetype(store.get_item_info(iid))
                if ad_p > 0.0 or ap_p > 0.0 or tk_p > 0.0 or sp_p > 0.0:
                    cb_ad += ad_p
                    cb_ap += ap_p
                    cb_tk += tk_p
                    cb_sp += sp_p
                    cb_n += 1
            if cb_n > 0:
                p_ad += w * (cb_ad / cb_n)
                p_ap += w * (cb_ap / cb_n)
                p_tk += w * (cb_tk / cb_n)
                p_sp += w * (cb_sp / cb_n)
                total_w += w
    else:
        recs = _store_get_hero_item_recs(store, hero_id, band_mode)
        if recs:
            top_recs = sorted(recs.values(), key=lambda r: r.games, reverse=True)[:4]
            for r in top_recs:
                ad_p, ap_p, tk_p, sp_p = _score_item_archetype(store.get_item_info(r.item_id))
                if ad_p > 0.0 or ap_p > 0.0 or tk_p > 0.0 or sp_p > 0.0:
                    p_ad += ad_p
                    p_ap += ap_p
                    p_tk += tk_p
                    p_sp += sp_p
                    total_w += 1.0
    if total_w <= 0.0:
        return (0.0, 0.0, 0.0, 0.0)
    norm_scale = 2.0 / total_w
    return (p_ad * norm_scale, p_ap * norm_scale, p_tk * norm_scale, p_sp * norm_scale)


def _infer_static_default_profile(
    store: DataStore,
    hero_id: str,
    *,
    data_band_mode: str = "all",
) -> str:
    """Infer champion's conventional archetype from full static core builds (ignoring augment overrides)."""
    band_mode = _normalize_band_mode(data_band_mode)
    p_ad, p_ap, p_tk, p_sp = _accumulate_weighted_core_build_archetypes(store, hero_id, band_mode)
    if p_ad <= 0.0 and p_ap <= 0.0 and p_tk <= 0.0 and p_sp <= 0.0:
        return "AP"
    totals = {"AD": p_ad, "AP": p_ap, "TANK": p_tk, "SUPPORT": p_sp}
    return max(totals, key=lambda k: totals[k])


def _detect_build_pivot(
    store: DataStore,
    hero_id: str,
    selected_augments: tuple[str, ...] | list[str],
    *,
    data_band_mode: str = "all",
    preferred_profile: str = "",
    my_items: Sequence[str] = (),
) -> tuple[str, str, str]:
    """Return (pivot_from_label, pivot_to_label, pivot_banner_text) when an augment or preset overhauls default archetype."""
    band_mode = _normalize_band_mode(data_band_mode)
    default_profile = _infer_static_default_profile(store, hero_id, data_band_mode=band_mode)
    from_cn = _PROFILE_CN_LABELS.get(default_profile, default_profile)
    pref = (preferred_profile or "").strip().upper()
    if not selected_augments and not (pref and pref != default_profile):
        return "", "", ""

    specials = _downgrade_completed_upgrade_specials(
        _filter_locked_out_quest_specials(
            store,
            _resolve_special_builds_for_hero(
                store, selected_augments, hero_id, band_mode=band_mode, profile=pref
            ),
            my_items,
        ),
        my_items,
    )
    if specials:
        override = _detect_profile_override_for_hero(
            store, selected_augments, hero_id, band_mode=band_mode, profile=pref, my_items=my_items
        )

        if override and override != default_profile:
            sp = next((e for e in specials if e.shifts_profile == override), specials[0])
            to_cn = _PROFILE_CN_LABELS.get(override, override)
            to_label = f"{to_cn}流"
            return from_cn, to_label, f"⚡ 已按【{sp.name}】切换{to_label}（替代常规{from_cn}）"

        core_ids = {
            normalize_item_id(x)
            for cb in _store_get_core_builds(store, hero_id, band_mode)[:2]
            for x in cb.items
        }
        for sp in specials:
            if not sp.shifts_profile and sp.transformative and sp.allow_off_profile and sp.force_items:
                if any(normalize_item_id(fi) not in core_ids for fi in sp.force_items):
                    arch = (sp.archetype or "").strip()
                    to_clean = arch[:-1] if arch.endswith("流") else arch
                    to_label = f"{to_clean}流" if to_clean else "专属流"
                    return from_cn, to_label, f"⚡ 已按【{sp.name}】切换{to_label}（替代常规{from_cn}）"

    if pref and pref != default_profile:
        to_cn = _PROFILE_CN_LABELS.get(pref, pref)
        to_label = f"{to_cn}流"
        return from_cn, to_label, f"⚡ 已按手动选择切换{to_label}（替代常规{from_cn}）"

    return "", "", ""


def _player_weight(p: PlayerLiveInfo) -> float:
    return max(0.7, min(1.6, 1.0 + (p.kills - p.deaths) * 0.08 + p.assists * 0.02))


def _matches_hero_set(p: PlayerLiveInfo, hero_set: set[str], store: DataStore) -> bool:
    if p.champion_name in hero_set:
        return True
    raw = p.raw_champion_name.replace("game_character_displayname_", "")
    if raw in hero_set:
        return True
    h = store.find_hero_by_name(p.champion_name) or store.find_hero_by_name(p.raw_champion_name)
    if h is not None:
        if h.name in hero_set:
            return True
        alias = store.static.get_champion_alias(h.hero_id)
        if alias in hero_set:
            return True
    return False


def infer_unified_hero_profile(
    hero_id: str | int | None,
    store: DataStore | None,
    *,
    my_items: Sequence[str] = (),
    selected_augments: Sequence[str] = (),
    my_stats: dict[str, Any] | None = None,
    data_band_mode: str = "all",
    preferred_profile: str = "",
) -> str:
    """Unified hero archetype inference shared by matchup_optimizer and augment_combo.

    Supports ``AP``, ``AD``, ``TANK``, ``SUPPORT``, and ``HYBRID`` while decaying the
    champion's static core-build prior as completed items are purchased
    (``prior_weight = max(0.25, 1.0 - 0.25 * completed_count)``).
    """
    pref = str(preferred_profile or "").strip().upper()
    if pref in ("AP", "AD", "TANK", "SUPPORT", "HYBRID"):
        return pref

    band_mode = _normalize_band_mode(data_band_mode)
    hid = str(hero_id).strip() if hero_id is not None else ""
    owned_augs = [str(a).strip() for a in selected_augments if str(a).strip()]
    owned_aug_set = set(owned_augs)

    if owned_augs:
        override = _detect_profile_override_for_hero(
            store, owned_augs, hid or None, band_mode=band_mode, my_items=my_items
        )
        if override:
            return override

    ad_s = 0.0
    ap_s = 0.0
    tank_s = 0.0
    sup_s = 0.0
    completed_count = 0
    comp_profile_counts: dict[str, int] = {"AD": 0, "AP": 0, "TANK": 0, "SUPPORT": 0}

    # 1. Live owned inventory (highest authority as build matures)
    if store is not None:
        for raw_iid in my_items:
            iid = str(raw_iid).strip()
            if not iid:
                continue
            info = store.get_item_info(iid)
            nid = normalize_item_id(iid)
            is_boot = (
                info.category == "boots"
                or "Boots" in (info.tags or ())
                or nid in TIER2_BOOT_IDS
                or nid == "1001"
            )
            is_trinket = (
                info.category == "consumable"
                or nid in TRINKET_AND_FREE_ITEM_IDS
                or iid in TRINKET_AND_FREE_ITEM_IDS
            )
            ad_p, ap_p, tk_p, sp_p = _score_item_archetype(info, is_owned_item=True)
            if not is_boot and not is_trinket and (info.category == "complete_equipment" or info.gold >= 2200):
                completed_count += 1
                top_p, top_val = max(
                    (("AD", ad_p), ("AP", ap_p), ("TANK", tk_p), ("SUPPORT", sp_p)),
                    key=lambda kv: kv[1],
                )
                if top_val > 0.0:
                    comp_profile_counts[top_p] += 1
            ad_s += ad_p
            ap_s += ap_p
            tank_s += tk_p
            sup_s += sp_p

    # 2. Compute static core-build prior across full core_builds (deferred add until after Round-1 multi-archetype pivot check)
    prior_ad = prior_ap = prior_tk = prior_sp = 0.0
    prior_weight = max(0.25, 1.0 - 0.25 * completed_count)
    if store is not None and hid:
        prior_ad, prior_ap, prior_tk, prior_sp = _accumulate_weighted_core_build_archetypes(
            store, hid, band_mode
        )

    # 3. Non-override selected augment axis signals (HASTE_LOOP & utility axes stay strictly neutral!)
    aug_prof_totals = {"AD": 0.0, "AP": 0.0, "TANK": 0.0, "SUPPORT": 0.0}
    if owned_augs:
        cdb = get_augment_combo_db()
        sp_db = get_special_augment_db()
        for aid in owned_augs:
            skip_tank_axis_and_combo = False
            sp_raw = sp_db.get_by_id(aid)
            if sp_raw is not None and sp_raw.force_item_gate and sp_raw.shifts_profile == "TANK":
                sp_res = sp_db.resolve_for_hero(store, aid, hid or None, band_mode=band_mode)
                if sp_res is None or not sp_res.shifts_profile:
                    skip_tank_axis_and_combo = True
            axes = cdb.get_axes(aid)
            aug_ad = aug_ap = aug_tk = aug_sp = 0.0
            for ax in axes:
                if ax in ("AP_SPELL", "BURN_DOT"):
                    aug_ap += 35.0
                elif ax in ("AD_ATTACK", "AUTO_ONHIT", "CRIT_ATTACK"):
                    aug_ad += 35.0
                elif ax == "TANK_HP":
                    if not skip_tank_axis_and_combo:
                        aug_tk += 35.0
                elif ax == "SHIELD_HEAL":
                    aug_sp += 40.0
            for rule in cdb.combos_for_augment(aid):
                if aid in rule.core_augments:
                    h_match = bool(hid and hid in rule.hero_bonus)
                    cb_w = 55.0 if h_match else 30.0
                    if rule.profile == "AP":
                        aug_ap += cb_w
                    elif rule.profile == "AD":
                        aug_ad += cb_w
                    elif rule.profile == "TANK":
                        if not skip_tank_axis_and_combo:
                            aug_tk += cb_w
                    elif rule.profile == "SUPPORT":
                        aug_sp += cb_w
            ad_c = min(95.0, aug_ad)
            ap_c = min(95.0, aug_ap)
            tk_c = min(95.0, aug_tk)
            sp_c = min(95.0, aug_sp)
            ad_s += ad_c
            ap_s += ap_c
            tank_s += tk_c
            sup_s += sp_c
            aug_prof_totals["AD"] += ad_c
            aug_prof_totals["AP"] += ap_c
            aug_prof_totals["TANK"] += tk_c
            aug_prof_totals["SUPPORT"] += sp_c

    # Attenuate static default prior at 0 completed items if hero supports multiple templates
    # and Round-1 directional augments cleanly vote for one of the alternate templates!
    if completed_count == 0 and owned_augs and store is not None and hid and (prior_ad + prior_ap + prior_tk + prior_sp) > 0:
        avail_profiles = {t.profile for t in get_hero_build_templates(store, hid, data_band_mode=band_mode)}
        if len(avail_profiles) >= 2:
            prior_map = {"AD": prior_ad, "AP": prior_ap, "TANK": prior_tk, "SUPPORT": prior_sp}
            default_prior_prof = max(prior_map.items(), key=lambda kv: kv[1])[0]
            if (
                default_prior_prof == "TANK"
                and "AP" in avail_profiles
                and aug_prof_totals.get("TANK", 0.0) <= 0.0
                and aug_prof_totals.get("AD", 0.0) <= 0.0
                and any(aid in _RECURSION_HASTE_AUGMENT_IDS for aid in owned_augs)
            ):
                ap_s += 30.0
                aug_prof_totals["AP"] += 30.0
            aug_top_prof, aug_top_score = max(aug_prof_totals.items(), key=lambda kv: kv[1])
            if (
                aug_top_score >= 55.0
                and aug_top_prof in avail_profiles
                and aug_top_prof != default_prior_prof
                and aug_prof_totals.get(default_prior_prof, 0.0) <= 0.0
            ):
                prior_weight *= 0.15
    elif 1 <= completed_count <= 2 and store is not None and hid and (prior_ad + prior_ap + prior_tk + prior_sp) > 0:
        avail_profiles = {t.profile for t in get_hero_build_templates(store, hid, data_band_mode=band_mode)}
        if len(avail_profiles) >= 2:
            prior_map = {"AD": prior_ad, "AP": prior_ap, "TANK": prior_tk, "SUPPORT": prior_sp}
            default_prior_prof = max(prior_map.items(), key=lambda kv: kv[1])[0]
            owned_top_prof, owned_top_cnt = max(comp_profile_counts.items(), key=lambda kv: kv[1])
            if (
                owned_top_cnt >= 1
                and comp_profile_counts.get(default_prior_prof, 0) == 0
                and owned_top_prof in avail_profiles
                and owned_top_prof != default_prior_prof
            ):
                prior_weight *= 0.20

    ad_s += prior_ad * prior_weight
    ap_s += prior_ap * prior_weight
    tank_s += prior_tk * prior_weight
    sup_s += prior_sp * prior_weight

    # 4. Optional live champion stats reinforcement (camelCase LiveClient or snake_case)
    if isinstance(my_stats, dict) and my_stats:
        ap_live = float(my_stats.get("abilityPower") or my_stats.get("ability_power") or 0.0)
        ad_live = float(my_stats.get("attackDamage") or my_stats.get("attack_damage") or 0.0)
        hsp_raw = float(my_stats.get("healShieldPower") or my_stats.get("heal_shield_power") or 0.0)
        hsp_pct = (hsp_raw * 100.0) if (0.0 < hsp_raw <= 2.5) else max(0.0, hsp_raw)
        hp_live = float(my_stats.get("maxHealth") or my_stats.get("max_health") or 0.0)
        arm_live = float(my_stats.get("armor") or 0.0)
        mr_live = float(my_stats.get("magicResist") or my_stats.get("magic_resist") or 0.0)
        if ap_live > 20.0:
            ap_s += (ap_live - 20.0) * 0.22
        if ad_live > 125.0:
            ad_s += (ad_live - 125.0) * 0.35
        if hsp_pct >= 8.0:
            sup_s += hsp_pct * 2.2
        if ap_live < 120.0 and ad_live < 200.0:
            tank_s += (
                max(0.0, hp_live - 2800.0) * 0.03
                + max(0.0, arm_live - 115.0) * 0.35
                + max(0.0, mr_live - 75.0) * 0.35
            )

    has_hybrid_bridge = bool(owned_aug_set & _HYBRID_BRIDGE_AUGMENT_IDS)
    if (
        has_hybrid_bridge
        and ad_s >= 45.0
        and ap_s >= 45.0
        and max(ad_s, ap_s) >= max(tank_s, sup_s) * 0.85
    ):
        return "HYBRID"
    if (
        completed_count >= 2
        and min(ad_s, ap_s) >= 75.0
        and (min(ad_s, ap_s) / max(ad_s, ap_s)) >= 0.72
        and max(ad_s, ap_s) >= max(tank_s, sup_s)
    ):
        return "HYBRID"

    if sup_s >= max(ad_s, ap_s, tank_s) * 1.05 and sup_s > 45.0:
        return "SUPPORT"
    if tank_s >= max(ad_s, ap_s, sup_s) * 1.15 and tank_s > 60.0:
        return "TANK"
    if max(tank_s, sup_s) > 0.0 and max(tank_s, sup_s) >= max(ad_s, ap_s):
        return "TANK" if tank_s >= sup_s else "SUPPORT"
    if ap_s > ad_s * 1.15:
        return "AP"
    return "AD"


def _infer_hero_profile(
    store: DataStore,
    hero_id: str,
    my_items: tuple[str, ...] | list[str],
    selected_augments: tuple[str, ...] | list[str],
    *,
    my_stats: dict[str, Any] | None = None,
    data_band_mode: str = "all",
    preferred_profile: str = "",
) -> str:
    return infer_unified_hero_profile(
        hero_id,
        store,
        my_items=my_items,
        selected_augments=selected_augments,
        my_stats=my_stats,
        data_band_mode=data_band_mode,
        preferred_profile=preferred_profile,
    )


infer_hero_profile = _infer_hero_profile


def _item_is_pure_tank(info: ItemStaticInfo, norm_i: str, is_support_item: bool) -> bool:
    st = info.stats
    ad_v = st.get("FlatPhysicalDamageMod", 0.0)
    ap_v = st.get("FlatMagicDamageMod", 0.0)
    crit_v = st.get("FlatCritChanceMod", 0.0)
    as_v = st.get("PercentAttackSpeedMod", 0.0)
    return (
        ad_v <= 0
        and ap_v <= 0
        and crit_v <= 0
        and as_v <= 0
        and not is_support_item
        and (
            st.get("FlatArmorMod", 0.0) > 0
            or st.get("FlatSpellBlockMod", 0.0) > 0
            or st.get("FlatHPPoolMod", 0.0) >= 350
        )
        and norm_i not in ("3140", "3139", "3053")
    )


def _is_item_off_active_profile(
    store: DataStore,
    item_id: str,
    active_profile: str,
    hero_id: str = "",
) -> bool:
    """Return True if an item strictly conflicts with active_profile (used to purge stale zombie queues)."""
    prof = (active_profile or "").strip().upper()
    nid = canonicalize_item_id(item_id)
    if not prof or not nid or not store.static.items:
        return False
    if prof in ("AP", "SUPPORT") and (nid in PHYSICAL_ONLY_ITEMS or nid == "3053"):
        return True
    if prof == "AD" and nid in MAGIC_ONLY_ITEMS:
        return True
    info = store.get_item_info(nid)
    if not info.name or info.name.startswith("装备#"):
        return False
    st = info.stats
    tags = set(info.tags or ())
    ad_v = st.get("FlatPhysicalDamageMod", 0.0)
    ap_v = st.get("FlatMagicDamageMod", 0.0)
    crit_v = st.get("FlatCritChanceMod", 0.0)
    as_v = st.get("PercentAttackSpeedMod", 0.0)
    armor_pen = "ArmorPenetration" in tags
    is_support_item = (
        nid in ENCHANTER_SUPPORT_ITEM_IDS
        or nid in ("3190", "3050", "3109", "2524")
        or (("ManaRegen" in tags or "Heal" in tags) and ad_v <= 0.0 and crit_v <= 0.0)
    )
    if is_zero_ad_hp_as_item_blocked(info, nid, prof, hero_id, allow_off_profile=False):
        return True
    is_pure_tank = _item_is_pure_tank(info, nid, is_support_item)
    if prof == "AP":
        if (ad_v > 0 or armor_pen) and ap_v <= 0:
            return True
        if is_pure_tank or nid in SUPPORT_TANK_AURA_ITEM_IDS:
            return True
    elif prof == "SUPPORT":
        if (ad_v > 0 or armor_pen) and ap_v <= 0 and not is_support_item:
            return True
        if is_pure_tank:
            return True
    elif prof == "AD":
        if ap_v > 0 and ad_v <= 0 and crit_v <= 0:
            return True
        if is_pure_tank or nid in SUPPORT_TANK_AURA_ITEM_IDS:
            return True
    elif prof == "HYBRID":
        if is_pure_tank or nid in SUPPORT_TANK_AURA_ITEM_IDS:
            return True
    elif prof == "TANK":
        if not is_pure_tank and not is_support_item:
            hp_v = st.get("FlatHPPoolMod", 0.0)
            arm_v = st.get("FlatArmorMod", 0.0)
            mr_v = st.get("FlatSpellBlockMod", 0.0)
            if (
                hp_v <= 0
                and arm_v <= 0
                and mr_v <= 0
                and (
                    ad_v > 0
                    or as_v > 0
                    or crit_v > 0
                    or ap_v >= 60
                    or armor_pen
                    or "MagicPenetration" in tags
                )
            ):
                return True
    return False


def analyze_matchup_threats(
    store: DataStore,
    allies: tuple[PlayerLiveInfo, ...] | list[PlayerLiveInfo],
    enemies: tuple[PlayerLiveInfo, ...] | list[PlayerLiveInfo],
    *,
    gw_override: str = "auto",
) -> MatchupThreatProfile:
    norm_gw_override = normalize_gw_override(gw_override)
    armor_score = 0.0
    hp_score = 0.0
    mr_score = 0.0
    ad_power = 0.0
    ap_power = 0.0
    heal_score = 0.0
    shield_score = 0.0
    cc_score = 0.0
    backline_heal_count = 0

    top_weight = 0.0
    top_name = ""
    top_kda = ""
    top_type = "MIXED"
    top_spells: tuple[str, ...] = ()
    enemy_snowball_count = 0
    enemy_exhaust_count = 0
    enemy_tank_count = 0
    enemy_mr_builder_count = 0
    enemy_deaths_dance_count = 0

    for p in enemies:
        w = _player_weight(p)
        p_ad = 0.0
        p_ap = 0.0
        p_armor = 0.0
        p_pure_tank_armor = 0.0
        p_hp = 0.0
        p_tank_hp = 0.0
        p_mr = 0.0
        p_has_dd = False
        if "雪球" in p.summoner_spells:
            enemy_snowball_count += 1
        if "虚弱" in p.summoner_spells:
            enemy_exhaust_count += 1

        for iid in p.item_ids:
            norm = normalize_item_id(iid)
            if norm == "6333":
                p_has_dd = True
            info = store.get_item_info(iid)
            if not info.stats and norm and norm != str(iid):
                info = store.get_item_info(norm)
            st = info.stats
            item_armor = st.get("FlatArmorMod", 0.0)
            item_hp = st.get("FlatHPPoolMod", 0.0)
            item_mr = st.get("FlatSpellBlockMod", 0.0)
            item_ad = st.get("FlatPhysicalDamageMod", 0.0)
            item_ap = st.get("FlatMagicDamageMod", 0.0)
            item_tags = set(info.tags or ())
            is_mage_hp_ap = is_mage_hp_ap_item(info)
            is_hybrid_carry_armor = item_armor > 0.0 and (
                item_ad > 0.0 or item_ap > 0.0 or "Boots" in item_tags
            )
            eff_armor = item_armor * 0.5 if is_hybrid_carry_armor else item_armor
            p_armor += eff_armor
            if not is_hybrid_carry_armor:
                p_pure_tank_armor += item_armor
            p_hp += item_hp
            if not is_mage_hp_ap:
                p_tank_hp += item_hp
            p_mr += item_mr
            armor_score += (eff_armor / 60.0) * w
            hp_score += (item_hp / 450.0) * w
            mr_score += (item_mr / 55.0) * w
            p_ad += (
                item_ad
                + st.get("FlatCritChanceMod", 0.0) * 120.0
                + st.get("PercentAttackSpeedMod", 0.0) * 80.0
            )
            p_ap += item_ap * 0.85

            if norm in SHIELD_ITEM_IDS or str(iid) in SHIELD_ITEM_IDS:
                shield_score += 0.50 * w

        if p_pure_tank_armor >= 55.0 or p_armor >= 85.0 or p_tank_hp >= 750.0:
            enemy_tank_count += 1
        if p_mr >= 40.0:
            enemy_mr_builder_count += 1
        if p_has_dd:
            enemy_deaths_dance_count += 1

        # Early game fallback if enemy hasn't bought items yet (guard against pure armor/HP tanks!)
        if p_ad == 0.0 and p_ap == 0.0 and p_armor < 60.0 and p_hp < 500.0:
            h = store.find_hero_by_name(p.champion_name) or store.find_hero_by_name(p.raw_champion_name)
            if h is not None:
                prof = _infer_hero_profile(store, h.hero_id, (), ())
                if prof == "AP":
                    p_ap = 70.0
                elif prof == "SUPPORT":
                    p_ap = 40.0
                elif prof == "AD":
                    p_ad = 70.0
                elif prof == "HYBRID":
                    p_ap = 38.0
                    p_ad = 38.0
                else:
                    armor_score += 0.4 * w
                    hp_score += 0.5 * w

        ad_power += p_ad * w
        ap_power += p_ap * w

        p_heal, is_backline_healer = score_enemy_heal_contribution(
            store,
            champion_name=p.champion_name,
            raw_champion_name=p.raw_champion_name,
            item_ids=p.item_ids,
            player_weight=w,
        )
        heal_score += p_heal
        if is_backline_healer:
            backline_heal_count += 1

        if _matches_hero_set(p, HIGH_SHIELD_HEROES, store):
            shield_score += 1.0 * w
        if _matches_hero_set(p, HIGH_CC_HEROES, store):
            cc_score += 1.0 * w

        if w > top_weight:
            top_weight = w
            top_name = p.champion_name or p.raw_champion_name
            top_kda = f"{p.kills}/{p.deaths}/{p.assists}"
            top_spells = p.summoner_spells
            if p_ap > p_ad * 1.25:
                top_type = "AP"
            elif p_ad > p_ap * 1.25:
                top_type = "AD"
            else:
                top_type = "MIXED"

    if top_weight < 1.2:
        top_name = ""
        top_kda = ""
        top_type = "MIXED"
        top_spells = ()

    total_dmg = ad_power + ap_power
    ad_ratio = (ad_power / total_dmg) if total_dmg > 0 else 0.5
    ap_ratio = (ap_power / total_dmg) if total_dmg > 0 else 0.5

    ally_has_active_gw, ally_has_passive_gw, ally_has_gw = scan_ally_grievous_coverage(store, allies)
    ally_only_passive_gw = bool(ally_has_passive_gw and not ally_has_active_gw)
    ally_has_sb = any(
        store.get_item_info(normalize_item_id(iid)).has_shield_break for p in allies for iid in p.item_ids
    )

    has_high_armor_tank = (
        (enemy_tank_count >= 1 and armor_score >= 2.6)
        or (enemy_tank_count >= 2 and (armor_score >= 1.8 or hp_score >= 3.2))
        or (armor_score >= 3.6)
    )
    has_mr_stack = (mr_score >= 2.4) or (enemy_mr_builder_count >= 2 and mr_score >= 1.8)
    gw_pressure = compute_gw_pressure(heal_score, gw_override=norm_gw_override)

    summary: list[str] = []
    if has_high_armor_tank:
        summary.append("敌方高坦/堆甲")
    if has_mr_stack:
        summary.append("敌方堆魔抗")
    if norm_gw_override == "force":
        summary.append("已标记急需重伤")
    elif norm_gw_override == "suppress":
        summary.append("已标记免出重伤")
    elif heal_score >= 1.8:
        if ally_has_active_gw:
            summary.append("敌方高回复(队友有主动重伤)")
        elif ally_only_passive_gw:
            summary.append("敌方高回复(队友仅反甲)")
        else:
            summary.append("敌方高回复(缺重伤)")
    if shield_score >= 1.8:
        summary.append("敌方厚护盾")
    if ap_ratio >= 0.65:
        summary.append(f"敌方重AP({int(ap_ratio * 100)}%)")
    elif ad_ratio >= 0.65:
        summary.append(f"敌方重AD({int(ad_ratio * 100)}%)")
    if cc_score >= 2.2:
        summary.append("敌方强控")
    if enemy_snowball_count >= 3:
        summary.append(f"敌方{enemy_snowball_count}雪球强开")
    if enemy_exhaust_count >= 2:
        summary.append(f"敌方{enemy_exhaust_count}虚弱防突")
    if top_weight >= 1.2 and top_name:
        summary.append(f"头号威胁:{top_name}({top_kda})")

    enemy_melee_count, enemy_frontline_count = classify_enemy_frontline_counts(store, enemies)

    return MatchupThreatProfile(
        enemy_armor_score=round(armor_score, 2),
        enemy_hp_score=round(hp_score, 2),
        enemy_mr_score=round(mr_score, 2),
        enemy_ad_ratio=round(ad_ratio, 3),
        enemy_ap_ratio=round(ap_ratio, 3),
        enemy_heal_score=round(heal_score, 2),
        enemy_shield_score=round(shield_score, 2),
        enemy_cc_score=round(cc_score, 2),
        ally_has_grievous=ally_has_gw,
        ally_has_shield_break=ally_has_sb,
        top_threat_name=top_name,
        top_threat_kda=top_kda,
        top_threat_type=top_type,
        summary_tags=tuple(summary),
        enemy_snowball_count=enemy_snowball_count,
        enemy_exhaust_count=enemy_exhaust_count,
        top_threat_spells=top_spells,
        enemy_tank_count=enemy_tank_count,
        enemy_mr_builder_count=enemy_mr_builder_count,
        ally_has_active_grievous=ally_has_active_gw,
        ally_only_passive_grievous=ally_only_passive_gw,
        enemy_backline_heal_count=backline_heal_count,
        gw_override=norm_gw_override,
        gw_pressure=gw_pressure,
        enemy_deaths_dance_count=enemy_deaths_dance_count,
        enemy_melee_count=enemy_melee_count,
        enemy_frontline_count=enemy_frontline_count,
        has_high_armor_tank=has_high_armor_tank,
    )


# Deleted legacy item IDs from older LoL seasons occasionally hallucinated by LLMs -> canonical 26.23 IDs
LEGACY_ITEM_ID_ALIASES: dict[str, str] = {
    "3151": "6653",  # Old Liandry's Torment -> 兰德里的折磨 (6653)
    "4637": "6653",  # Old Demonic Embrace -> 兰德里的折磨 (6653)
}


def canonicalize_item_id(item_id: str | int) -> str:
    """Normalize 6-digit Mayhem prefixes and map known deleted legacy IDs to current 26.23 IDs."""
    nid = normalize_item_id(item_id)
    if not nid:
        return ""
    return LEGACY_ITEM_ID_ALIASES.get(nid, nid)


def is_item_mutually_exclusive_with_owned(
    item_id: str | int,
    my_items: Sequence[str | int],
    *,
    selected_augments: Sequence[str | int] = (),
    store: DataStore | None = None,
) -> bool:
    """Return True if `item_id` cannot be bought alongside `my_items` due to shop exclusion groups."""
    return get_item_exclusion_db().is_mutually_exclusive_with_owned(
        item_id,
        my_items,
        selected_augments=selected_augments,
        store=store,
    )


def items_mutually_exclusive_in_plan(
    item_a: str | int,
    item_b: str | int,
    *,
    selected_augments: Sequence[str | int] = (),
    owned_items: Sequence[str | int] = (),
    store: DataStore | None = None,
) -> bool:
    """Return True if two planned items conflict inside the same sequential build plan."""
    return get_item_exclusion_db().are_mutually_exclusive_in_plan(
        item_a,
        item_b,
        selected_augments=selected_augments,
        owned_items=owned_items,
        store=store,
    )


def _item_in_static_catalog(store: DataStore, nid: str) -> bool:
    if not store.static.items:
        return True
    canon = canonicalize_item_id(nid)
    if nid in store.static.items or (canon and canon in store.static.items):
        return True
    if canon and any(
        alias_id in store.static.items
        for alias_id, target in SIX_DIGIT_ITEM_ALIASES.items()
        if target == canon
    ):
        return True
    return len(canon) == 4 and canon.isdigit() and any(f"{pfx}{canon}" in store.static.items for pfx in _PLAN_FALLBACK_PREFIXES)


def is_valid_plan_item(store: DataStore, item_id: str | int) -> bool:
    """Return True iff item_id resolves to a real purchasable complete equipment item in current ARAM DDragon."""
    raw = str(item_id).strip()
    if not raw:
        return False
    if len(raw) == 6 and raw[:2] in _NON_ARAM_PREFIXES:
        return False
    nid = canonicalize_item_id(raw)
    if not nid:
        return False
    if len(nid) == 4 and nid.startswith("71"):
        return False
    if not _item_in_static_catalog(store, nid):
        return False
    if store.static.items:
        direct_entry = store.static.items.get(raw)
        canon_entry = store.static.items.get(nid)
        has_aram_entry = bool(
            (direct_entry is not None and getattr(direct_entry, "aram_available", True))
            or (canon_entry is not None and getattr(canon_entry, "aram_available", True))
            or (
                len(nid) == 4
                and nid.isdigit()
                and any(
                    f"{pfx}{nid}" in store.static.items
                    and getattr(store.static.items[f"{pfx}{nid}"], "aram_available", True)
                    for pfx in _PLAN_FALLBACK_PREFIXES
                )
            )
            or any(
                target == nid
                and alias_id in store.static.items
                and getattr(store.static.items[alias_id], "aram_available", True)
                for alias_id, target in SIX_DIGIT_ITEM_ALIASES.items()
            )
        )
        if not has_aram_entry:
            is_in_ds = getattr(store, "is_item_in_dataset", None)
            if not (callable(is_in_ds) and (is_in_ds(raw) or is_in_ds(nid))):
                return False
    info = store.get_item_info(nid)
    if not info.name or info.name.startswith("装备#"):
        return False
    if info.category in ("consumable", "boots"):
        return False
    return info.category == "complete_equipment" or info.gold >= 2200


def resolve_item_id_by_name(
    store: DataStore | None,
    name: str,
    *,
    require_valid_plan: bool = False,
) -> str:
    """Resolve an item name to its canonical ARAM shop ID while blocking cross-mode/Arena collisions."""
    target = str(name or "").strip()
    if not target or store is None or not store.static.items:
        return ""
    items_map = store.static.items
    in_ds_fn = getattr(store, "is_item_in_dataset", None)
    candidates: list[tuple[tuple[int, int, int, int, int, int, int], str]] = []

    for raw_k, info in items_map.items():
        if info.name != target:
            continue
        raw_s = str(raw_k).strip()
        canon = canonicalize_item_id(raw_s)
        if not canon:
            continue
        # Block Arena/Mayhem 44xxxx/77xxxx entries whose stripped 4-digit ID belongs to a different item
        if (
            len(raw_s) == 6
            and raw_s[:2] in _NON_ARAM_PREFIXES
            and canon in items_map
            and items_map[canon].name != target
        ):
            continue
        valid_plan = is_valid_plan_item(store, raw_s) or is_valid_plan_item(store, canon)
        if require_valid_plan and not valid_plan:
            continue
        in_ds = bool(callable(in_ds_fn) and (in_ds_fn(raw_s) or in_ds_fn(canon)))
        aram_ok = bool(getattr(info, "aram_available", True))
        if not aram_ok and canon in items_map:
            aram_ok = bool(getattr(items_map[canon], "aram_available", False))
        not_non_aram_pfx = not (len(raw_s) == 6 and raw_s[:2] in _NON_ARAM_PREFIXES)
        is_four_digit = len(raw_s) == 4 and raw_s.isdigit()
        has_comps = len(info.components) > 0
        rank_key = (
            1 if valid_plan else 0,
            1 if in_ds else 0,
            1 if aram_ok else 0,
            1 if not_non_aram_pfx else 0,
            1 if is_four_digit else 0,
            1 if has_comps else 0,
            int(info.gold or 0),
        )
        candidates.append((rank_key, canon))

    if not candidates:
        return ""
    candidates.sort(key=lambda row: row[0], reverse=True)
    return candidates[0][1]


def compute_late_item_decay(
    store: DataStore,
    item_id: str | int,
    my_items: Sequence[str],
    *,
    game_time: float = 0.0,
    selected_augments: Sequence[str] = (),
    invested_credit: int | None = None,
    owned_complete_count: int | None = None,
    my_player: PlayerLiveInfo | None = None,
) -> tuple[float, bool, bool, str]:
    """Return (penalty, suppress_core, suppress_plan, reason) for late-bought scaling/snowball items."""
    nid = normalize_item_id(item_id)
    if not nid:
        return 0.0, False, False, ""

    n_comp = (
        int(owned_complete_count)
        if owned_complete_count is not None
        else len(analyze_inventory_slots(store, my_items).complete_items)
    )
    if nid in LOST_CHAPTER_STARTER_IDS:
        actual_owned_cnt = len(analyze_inventory_slots(store, my_items).complete_items)
        return compute_lost_chapter_late_decay(
            store,
            nid,
            my_items,
            selected_augments=selected_augments,
            owned_complete_count=actual_owned_cnt,
            effective_slot=n_comp,
        )
    if nid not in LATE_STACKER_ITEM_IDS:
        return 0.0, False, False, ""

    credit = (
        int(invested_credit)
        if invested_credit is not None
        else _owned_component_credit(store, nid, list(my_items))[0]
    )
    t = max(0.0, float(game_time or 0.0))
    aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
    eff_t = max(0.0, t - 150.0) if "1204" in aug_set else t

    # 1. 时光之杖 (6657): fixed 600s clock ticks unaffected by 1204; V1-2 protects 5min first-death buy
    if nid == "6657":
        owns_3803 = item_is_owned("3803", my_items)
        if n_comp >= 3:
            if credit >= 1200:
                return 0.0, False, False, ""
            return (
                -8.5,
                True,
                True,
                "时光之杖需600秒叠满，3成装及以上再补周期严重不足",
            )
        if n_comp >= 2 or t >= 450.0:
            if credit >= 1200 or (owns_3803 and t < 600.0 and n_comp <= 2):
                return 0.0, False, False, ""
            return (
                -8.5,
                True,
                True,
                "时光之杖需600秒叠满，中后期补出周期不足",
            )
        if n_comp == 1 or (n_comp == 0 and t >= 390.0):
            if owns_3803 or credit >= 1200 or (n_comp == 0 and t < 420.0 and credit >= 800):
                return 0.0, False, False, ""
            return (
                -5.0,
                True,
                False,
                "非首件且无催化石散件，时光之杖成型过晚",
            )
        return 0.0, False, False, ""

    # 2. 心之钢 (3084)
    if nid == "3084":
        unambig_hs_credit = has_unambiguous_heartsteel_sunk_credit(my_items, credit)
        if n_comp >= 3 or t >= 660.0:
            if unambig_hs_credit or "1152" in aug_set:
                return 0.0, False, False, ""
            return (
                -8.5,
                True,
                True,
                "局末/3成装以上再出心之钢层数不足，改出功能/抗性装",
            )
        if n_comp == 2 or eff_t >= 480.0:
            if (
                unambig_hs_credit
                or "1152" in aug_set
                or (bool(aug_set & {"1002", "1204"}) and t < 600.0)
            ):
                return 0.0, False, False, ""
            return (
                -6.5,
                True,
                True,
                "已成装2件或过8分钟，心之钢叠层过晚改出抗性/功能装",
            )
        if n_comp == 1:
            if credit >= 900 or bool(aug_set & {"1152", "1002", "1204", "1353"}):
                return 0.0, False, False, ""
            return (
                -3.2,
                True,
                False,
                "次件无散件补心之钢偏慢，优先即时功能/抗性装",
            )
        return 0.0, False, False, ""

    # 3. 女神之泪四件套 (3003/3004/3119/2526); V1-1 guards stacked 3040 -> 3119 builds
    if nid in _TEAR_BASE_IDS:
        unstacked_owned = _owned_unstacked_tear_base_ids(my_items)
        if unstacked_owned - {nid}:
            return (
                -15.0,
                True,
                True,
                "已持未叠满女神泪成装，机制互斥无法同时叠第二件",
            )
        if item_is_owned("3070", my_items):
            return 0.0, False, False, ""
        if n_comp >= 4 or t >= 720.0:
            return (
                -8.0,
                True,
                credit < 1200,
                "局末无女神之泪裸出眼泪装，360层法力流难以叠满",
            )
        if (n_comp >= 2 and eff_t >= 480.0) or n_comp >= 3 or eff_t >= 600.0:
            if credit >= 1200 and eff_t < 660.0 and n_comp <= 2:
                return 0.0, False, False, ""
            if nid == "3003" and t < 660.0 and n_comp <= 2:
                if aug_set & {"3059", "1311"}:
                    return 0.0, False, False, ""
                if "1056" in aug_set:
                    return (
                        -2.8,
                        False,
                        False,
                        "由心及物可吃基础蓝量，无眼泪轻度折价",
                    )
            pen = -5.8 if nid == "3003" else -6.5
            return (
                pen,
                True,
                credit < 1200,
                "中后期无女神之泪裸出，360层法力流难以叠满",
            )
        if (n_comp == 1 and eff_t >= 360.0) or (n_comp == 2 and eff_t < 480.0):
            if credit >= 1100 or (nid == "3003" and bool(aug_set & {"3059", "1311", "1056"})):
                return 0.0, False, False, ""
            pen = -2.5 if nid == "3003" else -3.6
            return (
                pen,
                True,
                False,
                "无女神之泪垫底，中盘眼泪装进化偏慢",
            )
        return 0.0, False, False, ""

    # 4. 狂妄 (6697): takedown statues do not retroactively count prior kills
    if nid == "6697":
        if n_comp >= 3 or eff_t >= 660.0:
            if n_comp == 3 and t < 720.0 and credit >= 1200:
                return (
                    -2.5,
                    True,
                    False,
                    "3成装大散件补狂妄轻微折价，仍需尽快参与击杀叠雕像",
                )
            return (
                -7.0,
                True,
                credit < 1200,
                "狂妄雕像不追溯过往击杀，后期补出叠层收益骤降",
            )
        if n_comp == 2 or eff_t >= 480.0:
            if n_comp == 2 and credit >= 1100:
                return 0.0, False, False, ""
            return (
                -4.8,
                True,
                False,
                "狂妄不追溯前期人头，2成装后收益明显衰减",
            )
        if n_comp == 1 and eff_t >= 360.0:
            is_fed = bool(
                my_player is not None
                and (my_player.kills >= 4 or (my_player.kills + my_player.assists) >= 10)
            )
            if credit >= 1000 or is_fed:
                return 0.0, False, False, ""
            return (
                -1.8,
                False,
                False,
                "次件节奏偏晚，狂妄叠雕像窗口缩短",
            )
        return 0.0, False, False, ""

    # 5. 育恩塔尔荒野箭 (3032): zero penalty slots 1-3, light discount in late deciding fights
    if nid == "3032":
        if (n_comp >= 3 or t >= 720.0) and credit < 1200:
            return (
                -2.8,
                True,
                False,
                "决胜阶段育恩塔尔刚出门0%暴击，需63次普攻叠满略逊即时暴击装",
            )
        return 0.0, False, False, ""

    # 6. 收集者 (6676): late-game armor scaling reduces flat lethality + 25G execute value
    if nid == "6676":
        if n_comp >= 3 and t >= 690.0 and credit < 1100 and not (aug_set & {"1320", "1048", "3123"}):
            return (
                -2.4,
                True,
                False,
                "后期敌方护甲成长，收集者固定穿甲与赏金收益递减",
            )
        return 0.0, False, False, ""

    return 0.0, False, False, ""


def _filter_locked_out_quest_specials(
    store: DataStore,
    entries: Sequence[SpecialAugmentBuild],
    my_items: Sequence[str],
) -> list[SpecialAugmentBuild]:
    """Drop expired first-item-only augments (3081) and unreachable force_items when slot-locked."""
    inv = analyze_inventory_slots(store, my_items)
    has_boots_slot = 1 if inv.tier2_boots_id else 0
    out: list[SpecialAugmentBuild] = []
    for sp in entries:
        # Destiny's Weapon (3081) binds permanently to the first completed legendary item;
        # once >=1 complete non-boot item is owned, retire its generic template (8010/4629/3139).
        if sp.augment_id == DESTINY_AUGMENT_ID and len(inv.complete_items) >= 1:
            continue
        targets = _QUEST_MULTI_ITEM_TARGETS.get(sp.augment_id)
        if targets and sp.force_items:
            target_set = set(targets)
            other_completes = sum(1 for cid in inv.complete_items if normalize_item_id(cid) not in target_set)
            if (other_completes + has_boots_slot + len(targets)) > 6:
                out.append(replace(sp, force_items=(), boost=min(sp.boost, 1.5)))
                continue
        out.append(sp)
    return out


def _is_expired_late_stacker_lock(
    store: DataStore,
    item_id: str,
    my_items: Sequence[str],
    *,
    game_time: float = 0.0,
    selected_augments: Sequence[str] = (),
) -> bool:
    """Return True if a locked/committed scaling item has missed its stacking window without 1200G+ investment."""
    nid = canonicalize_item_id(item_id)
    if not nid or (nid not in LATE_STACKER_ITEM_IDS and nid not in LOST_CHAPTER_STARTER_IDS):
        return False
    if nid in LOST_CHAPTER_STARTER_IDS:
        pen, _, sup_plan, _ = compute_late_item_decay(
            store,
            nid,
            my_items,
            game_time=game_time,
            selected_augments=selected_augments,
        )
        return sup_plan or pen <= -5.0
    credit = _owned_component_credit(store, nid, list(my_items))[0]
    if nid == "3084":
        if has_unambiguous_heartsteel_sunk_credit(my_items, credit):
            return False
    elif credit >= 1200:
        return False
    pen, _, _, _ = compute_late_item_decay(
        store,
        nid,
        my_items,
        game_time=game_time,
        selected_augments=selected_augments,
        invested_credit=credit,
    )
    return pen <= -5.5


def compute_crit_overflow_item_penalty(
    store: DataStore,
    item_id: str | int,
    hero_id: str | int,
    my_items: Sequence[str],
    selected_augments: Sequence[str] = (),
    *,
    committed_crit: float | None = None,
    invested_credit: int = 0,
    unowned_upgrade_single_targets: set[str] | frozenset[str] = frozenset(),
    is_active_gw_counter: bool = False,
    has_high_armor_tank: bool = False,
) -> tuple[float, bool, bool, str]:
    """Return (penalty, suppress_core, suppress_plan, reason) when candidate crit chance overflows 100%."""
    nid = normalize_item_id(item_id)
    if not nid or invested_credit >= 1200 or nid in unowned_upgrade_single_targets:
        return 0.0, False, False, ""

    info = store.get_item_info(nid)
    cand_raw_crit = (
        0.25
        if nid in YUNTAL_ITEM_IDS
        else float((info.stats or {}).get("FlatCritChanceMod", 0.0) or 0.0)
    )
    if cand_raw_crit > 1.5:
        cand_raw_crit /= 100.0
    if cand_raw_crit <= 0.0:
        return 0.0, False, False, ""

    hid = str(hero_id or "").strip()
    sel_aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
    if UPGRADE_IE_AUGMENT_ID in sel_aug_set:
        # 升级：无尽之刃可将溢出暴击转化为额外伤害，仅轻度折价
        cur_crit = (
            committed_crit
            if committed_crit is not None
            else estimate_committed_item_crit_chance(store, hid, my_items, selected_augments)
        )
        if cur_crit >= 0.99 and nid != "3031":
            return -1.0, False, False, "暴击已满，持有升级无尽仅保留轻度折价"
        return 0.0, False, False, ""

    cur_crit = (
        committed_crit
        if committed_crit is not None
        else estimate_committed_item_crit_chance(store, hid, my_items, selected_augments)
    )
    cand_eff_crit = cand_raw_crit * (2.0 if hid in DOUBLE_CRIT_HERO_IDS else 1.0)
    wasted = max(0.0, cur_crit + cand_eff_crit - 1.0)
    waste_ratio = wasted / max(1e-6, cand_eff_crit)
    if cur_crit < 0.99 and waste_ratio < 0.50:
        return 0.0, False, False, ""

    # 1. 无尽之刃 (3031) 与不可替代机制暴击装 (6675 纳沃利 / 3094 火炮 / 3085 飓风) 满暴击后仍豁免主惩罚
    if nid in ("3031", "6675", "3094", "3085"):
        return 0.0, False, False, ""

    # 2. 凡性的提醒 (3033) / 多米尼克领主的致意 (3036) 命中重伤/打坦刚需时豁免核心压制
    if (nid == "3033" and is_active_gw_counter) or (nid == "3036" and has_high_armor_tank):
        return -0.8, False, False, "暴击已满，但仍取重伤/百分比穿甲对策价值"

    # 3. 毁坏仪式 (3430) 对双倍暴击英雄具备独立高价值暴击护盾机制，保留轻中度折价
    if nid == "3430" and hid in DOUBLE_CRIT_HERO_IDS:
        return -2.8, False, False, "暴击已满，盾书仅取暴击护盾与移速收益"

    if cur_crit >= 0.99:
        return -5.5, True, True, "当前暴击已满，该装备暴击属性完全溢出"
    return -2.4, False, False, "补该装备将导致部分暴击属性溢出"


def _is_redundant_crit_overflow_lock(
    store: DataStore,
    item_id: str,
    hero_id: str | int,
    my_items: Sequence[str],
    *,
    selected_augments: Sequence[str] = (),
) -> bool:
    """Return True if locked/committed crit item overflows 100% crit without >=1200G components."""
    nid = canonicalize_item_id(item_id)
    if not nid:
        return False
    credit = _owned_component_credit(store, nid, list(my_items))[0]
    if credit >= 1200:
        return False
    pen, _, _, _ = compute_crit_overflow_item_penalty(
        store,
        nid,
        hero_id,
        my_items,
        selected_augments,
        invested_credit=credit,
    )
    return pen <= -4.5


@dataclass(frozen=True)
class _WarmogCodState:
    active: bool = False
    stage: int = 0
    current_bonus_hp: float = 0.0
    with_warmog_bonus_hp: float = 0.0
    inject_candidates: tuple[str, ...] = ()
    exempt_ids: frozenset[str] = frozenset()
    blocked_ids: frozenset[str] = frozenset()
    score_adjustments: dict[str, tuple[float, str, str]] = field(default_factory=dict)


def _ally_is_frontline_host(
    store: DataStore,
    ally: PlayerLiveInfo,
    *,
    data_band_mode: str = "all",
) -> bool:
    """Return True if an allied champion is a tank/bruiser frontline host suitable for Warmog Yuumi."""
    if ally.item_ids:
        if _classify_items_profile(store, ally.item_ids) == "TANK":
            return True
        frontline_items = (
            ARMOR_DEFENSE_ITEMS
            | MR_DEFENSE_ITEMS
            | {"3084", "3083", "3068", "6662", "6665", "3071", "3053", "6610"}
        )
        hp_sum = 0.0
        for raw_i in ally.item_ids:
            nid = normalize_item_id(raw_i)
            if nid in frontline_items:
                return True
            hp_sum += float((store.get_item_info(nid).stats or {}).get("FlatHPPoolMod", 0.0) or 0.0)
        if hp_sum >= 350.0:
            return True

    h = store.find_hero_by_name(ally.champion_name) or store.find_hero_by_name(ally.raw_champion_name)
    if h is not None:
        if _infer_static_default_profile(store, h.hero_id, data_band_mode=data_band_mode) == "TANK":
            return True
        for tag in getattr(h, "tags", ()) or ():
            if str(tag).lower() in ("tank", "fighter"):
                return True
    return False


def _evaluate_warmog_cod_state(
    store: DataStore,
    hero_id: str | int,
    profile: str,
    preferred_profile: str,
    my_items: Sequence[str],
    selected_augments: Sequence[str],
    allies: Sequence[PlayerLiveInfo],
    *,
    my_player: PlayerLiveInfo | None = None,
    data_band_mode: str = "all",
) -> _WarmogCodState:
    """Evaluate 3-stage Warmog 2000-bonus-HP threshold state machine for Circle-of-Death Yuumi/enchanters."""
    hid = str(hero_id or "").strip()
    sel_aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
    if "1015" not in sel_aug_set:
        return _WarmogCodState()

    owns_warmog = item_is_owned("3083", my_items)
    warmog_credit = 0 if owns_warmog else _owned_component_credit(store, "3083", list(my_items))[0]
    sig_a = owns_warmog or warmog_credit >= 1800

    resolved_me = _resolve_my_player(store, hid, list(my_items), list(allies), my_player=my_player)
    non_self_allies: list[PlayerLiveInfo] = []
    hero_obj = store.get_hero(hid) if hid else None
    hero_name = hero_obj.name if hero_obj is not None else ""
    for p in allies:
        if resolved_me is not None and p is resolved_me:
            continue
        p_hero = store.find_hero_by_name(p.champion_name) or store.find_hero_by_name(p.raw_champion_name)
        if hid and p_hero is not None and str(p_hero.hero_id) == hid:
            continue
        if hero_name and p.champion_name == hero_name:
            continue
        non_self_allies.append(p)

    has_frontline_host = (
        True
        if not non_self_allies
        else any(_ally_is_frontline_host(store, a, data_band_mode=data_band_mode) for a in non_self_allies)
    )
    sig_b = hid == "350" and ("1056" in sel_aug_set) and has_frontline_host
    sig_c = (hid == "350" or profile == "SUPPORT") and (preferred_profile or "").strip().upper() == "TANK"

    if not (sig_a or sig_b or sig_c):
        return _WarmogCodState()

    # Read raw stats BEFORE equivalence collapse so 2530 (1000 mana) isn't collapsed to 2526 (300 mana)
    owned_item_hp = 0.0
    owned_item_mana = 0.0
    for raw_i in my_items:
        raw_s = str(raw_i).strip()
        if not raw_s:
            continue
        stripped = _strip_mode_prefix_only(raw_s)
        info_r = store.get_item_info(raw_s)
        if not info_r.stats and stripped != raw_s:
            info_r = store.get_item_info(stripped)
        if not info_r.stats:
            info_r = store.get_item_info(normalize_item_id(raw_s))
        st_r = info_r.stats or {}
        owned_item_hp += float(st_r.get("FlatHPPoolMod", 0.0) or 0.0)
        owned_item_mana += float(st_r.get("FlatMPPoolMod", 0.0) or 0.0)

    aug_bonus_hp = 0.0
    if "1056" in sel_aug_set:
        lvl = int(getattr(resolved_me, "level", 0) or 0) or 11
        base_mana = (440.0 + max(0, lvl - 1) * 52.0) if hid == "350" else (420.0 + max(0, lvl - 1) * 45.0)
        aug_bonus_hp = 0.5 * (base_mana + owned_item_mana)

    current_bonus_hp = owned_item_hp * (1.12 if owns_warmog else 1.0) + aug_bonus_hp
    with_warmog_bonus_hp = (owned_item_hp + (0.0 if owns_warmog else 1000.0)) * 1.12 + aug_bonus_hp
    blocked = frozenset({"3109", "6610", "3146"}) if hid == "350" else frozenset()
    _enchanter_low_hp = ("6617", "2526", "6621", "3107", "3504", "6616")
    _enchanter_zero_hp = ("3107", "6621", "3504", "6616")

    if not owns_warmog:
        if with_warmog_bonus_hp >= 2000.0:
            inject = ("3083", "3065", "8010", "8020", "4633")
            adj: dict[str, tuple[float, str, str]] = {
                "3083": (15.0, "狂徒立亮", "血量/蓝转血已达标，补狂徒即刻点亮2000门槛"),
                "3065": (3.2, "死环增伤", "振奋放大狂徒与死亡之环回血伤害"),
            }
            for eid in _enchanter_low_hp:
                adj[eid] = (-9.0, "优先点亮狂徒", "狂徒门槛已达标，先补狂徒触发死环激光流")
            return _WarmogCodState(
                active=True,
                stage=1,
                current_bonus_hp=round(current_bonus_hp, 1),
                with_warmog_bonus_hp=round(with_warmog_bonus_hp, 1),
                inject_candidates=inject,
                exempt_ids=frozenset(inject),
                blocked_ids=blocked,
                score_adjustments=adj,
            )
        gap = max(1, int(math.ceil(2000.0 - with_warmog_bonus_hp)))
        if "1056" in sel_aug_set:
            inject = ("2526", "3119", "3065", "8010", "8020", "4633")
            adj = {
                "3083": (-9.5, "防裸狂徒", f"还差{gap}血达狂徒2000门槛，先补凑血乘区件"),
                "2526": (6.2, "蓝转血垫狂徒", f"还差{gap}血达狂徒2000门槛，先补凑血乘区件"),
                "3119": (5.8, "蓝转血垫狂徒", f"还差{gap}血达狂徒2000门槛，先补凑血乘区件"),
                "3065": (5.0, "狂徒前置乘区", f"还差{gap}血达狂徒2000门槛，先补凑血乘区件"),
                "8010": (4.6, "狂徒前置乘区", f"还差{gap}血达狂徒2000门槛，先补凑血乘区件"),
                "8020": (3.8, "狂徒前置乘区", "补350血量+12%魔伤乘区为狂徒垫血"),
                "4633": (3.4, "狂徒前置乘区", "补350血量+8%增伤为狂徒垫血"),
            }
            for eid in _enchanter_zero_hp:
                adj[eid] = (-9.0, "优先凑血狂徒", "无血量软辅装滞后狂徒成型")
        else:
            inject = ("8010", "3065", "8020", "4633")
            hp_needed = max(0.0, math.ceil(2000.0 / 1.12) - 1000.0 - owned_item_hp)
            adj = {
                "3083": (-9.5, "防裸狂徒", f"还差{gap}血达狂徒2000门槛，先补凑血乘区件"),
            }
            for eid in _enchanter_low_hp:
                adj[eid] = (-12.0, "优先凑血狂徒", "低血软辅装滞后狂徒2000门槛，先补400血量乘区件")
            if not item_is_owned("8010", my_items) and owned_item_hp < 386.0:
                adj["8010"] = (15.0, "死环首件凑血", "首件放血者补400血量+减魔抗，避免裸振奋空转")
                adj["3065"] = (4.5, "狂徒次件乘区", f"还差{gap}血达狂徒2000门槛，先补放血者再接振奋")
                adj["4633"] = (-4.5, "350血量拖慢狂徒", "350血量两件仅750血差40血无法第3件点亮狂徒")
                adj["8020"] = (-2.0, "350血量拖慢狂徒", "350血量两件差40血滞后狂徒，优先400血量件")
            else:
                adj["8010"] = (14.5 if 400.0 >= hp_needed else 6.0, "狂徒前置凑血", "补400血量闭环第3件狂徒2000门槛")
                adj["3065"] = (13.5 if 400.0 >= hp_needed else 6.0, "狂徒前置凑血", "补400血量+25%回血闭环第3件狂徒门槛")
                adj["8020"] = (
                    5.8 if 350.0 >= hp_needed else -4.5,
                    "狂徒前置乘区" if 350.0 >= hp_needed else "缺血滞后狂徒",
                    "补350血量+12%魔伤乘区" if 350.0 >= hp_needed else "350血量不足以第3件点亮狂徒，先补400血量件",
                )
                adj["4633"] = (
                    5.2 if 350.0 >= hp_needed else -5.5,
                    "狂徒前置乘区" if 350.0 >= hp_needed else "缺血滞后狂徒",
                    "补350血量+8%增伤" if 350.0 >= hp_needed else "350血量不足以第3件点亮狂徒，先补400血量件",
                )
        return _WarmogCodState(
            active=True,
            stage=1,
            current_bonus_hp=round(current_bonus_hp, 1),
            with_warmog_bonus_hp=round(with_warmog_bonus_hp, 1),
            inject_candidates=inject,
            exempt_ids=frozenset(inject) | frozenset({"3083"}),
            blocked_ids=blocked,
            score_adjustments=adj,
        )

    if current_bonus_hp < 2000.0:
        if "1056" in sel_aug_set:
            inject = ("2526", "3119", "3065", "8010", "8020", "4633", "2525")
            adj = {
                "3065": (7.5, "狂徒凑血", "补足狂徒2000额外血门槛"),
                "2526": (7.2, "蓝转血垫狂徒", "补足狂徒2000额外血门槛"),
                "3119": (6.8, "蓝转血垫狂徒", "补足狂徒2000额外血门槛"),
                "8010": (6.8, "狂徒凑血", "补足狂徒2000额外血门槛"),
                "8020": (5.8, "狂徒凑血", "补足狂徒2000额外血门槛"),
                "4633": (5.4, "狂徒凑血", "补足狂徒2000额外血门槛"),
                "2525": (4.2, "狂徒凑血", "补足狂徒2000额外血门槛"),
            }
            for eid in _enchanter_zero_hp:
                adj[eid] = (-9.5, "缺血延迟狂徒", "无血量加成，先补足狂徒2000额外血门槛")
            if (current_bonus_hp + 200.0 * 1.12) < 2000.0:
                adj["6617"] = (-9.0, "缺血延迟狂徒", "月石血量不足以点亮狂徒，先补凑血件")
        else:
            inject = ("3065", "8010", "8020", "4633", "2525")
            hp_needed = max(0.0, math.ceil((2000.0 - aug_bonus_hp) / 1.12) - owned_item_hp)
            adj = {
                "2525": (4.2, "狂徒凑血", "补足狂徒2000额外血门槛"),
            }
            for eid in _enchanter_zero_hp:
                adj[eid] = (-12.0, "缺血延迟狂徒", "无血量加成，先补足狂徒2000额外血门槛")
            for eid in ("6617", "2526"):
                if (current_bonus_hp + 200.0 * 1.12) < 2000.0:
                    adj[eid] = (-12.0, "缺血延迟狂徒", "200血量不足以点亮狂徒，先补400血量乘区件")
                else:
                    adj[eid] = (-3.5, "优先凑血狂徒", "优先高血量死环乘区件")
            if hp_needed > 350.0:
                adj["3065"] = (14.0 if hp_needed <= 400.0 else 13.5, "狂徒凑血", "补400血量闭环第3件狂徒2000门槛")
                adj["8010"] = (14.5 if hp_needed <= 400.0 else 13.0, "狂徒凑血", "补400血量闭环第3件狂徒2000门槛")
                adj["4633"] = (-5.5 if hp_needed <= 400.0 else -4.5, "缺血延迟狂徒", "350血量不足以3件点亮狂徒，先补400血量乘区件")
                adj["8020"] = (-4.5 if hp_needed <= 400.0 else -2.0, "缺血延迟狂徒", "350血量不足以3件点亮狂徒，先补400血量乘区件")
            else:
                adj["3065"] = (10.5, "狂徒凑血", "补足狂徒2000额外血门槛")
                adj["8010"] = (10.0, "狂徒凑血", "补足狂徒2000额外血门槛")
                adj["8020"] = (8.5, "狂徒凑血", "补足狂徒2000额外血门槛")
                adj["4633"] = (8.0, "狂徒凑血", "补足狂徒2000额外血门槛")
        return _WarmogCodState(
            active=True,
            stage=2,
            current_bonus_hp=round(current_bonus_hp, 1),
            with_warmog_bonus_hp=round(with_warmog_bonus_hp, 1),
            inject_candidates=inject,
            exempt_ids=frozenset(inject),
            blocked_ids=blocked,
            score_adjustments=adj,
        )

    inject = ("4645", "3065", "8010", "8020", "3135", "4633")
    adj = {
        "4645": (7.2, "死环增伤", "狂徒已点亮，影焰固穿+残血暴击放大死环伤害"),
        "3065": (7.0, "死环增伤", "狂徒已点亮，补振奋放大回血与死环伤害"),
        "8010": (6.2, "死环增伤", "狂徒已点亮，放血者削魔抗放大死环伤害"),
        "8020": (5.8, "死环增伤", "狂徒已点亮，深渊+12%魔伤放大死环伤害"),
        "3135": (5.4, "死环增伤", "狂徒已点亮，法穿放大死环伤害"),
        "4633": (5.2, "死环增伤", "狂徒已点亮，裂隙+8%全能增伤放大死环伤害"),
    }
    for eid in _enchanter_low_hp:
        adj[eid] = (-10.0, "锁定死环激光", "狂徒已点亮，优先魔伤放大装放大死环激光")
    return _WarmogCodState(
        active=True,
        stage=3,
        current_bonus_hp=round(current_bonus_hp, 1),
        with_warmog_bonus_hp=round(with_warmog_bonus_hp, 1),
        inject_candidates=inject,
        exempt_ids=frozenset(inject),
        blocked_ids=blocked,
        score_adjustments=adj,
    )


def compute_warmog_hp_gap(
    store: DataStore,
    hero_id: str | int,
    profile: str,
    preferred_profile: str,
    my_items: Sequence[str],
    selected_augments: Sequence[str],
    allies: Sequence[PlayerLiveInfo],
    *,
    my_player: PlayerLiveInfo | None = None,
    data_band_mode: str = "all",
) -> int:
    """Return remaining bonus-HP gap to activate Warmog (3083) 2000-HP threshold under 1015, else 0."""
    st = _evaluate_warmog_cod_state(
        store,
        hero_id,
        profile,
        preferred_profile,
        my_items,
        selected_augments,
        allies,
        my_player=my_player,
        data_band_mode=_normalize_band_mode(data_band_mode),
    )
    if st.active and ("3083" in st.blocked_ids or st.with_warmog_bonus_hp < 2000.0):
        return max(0, int(round(2000.0 - st.with_warmog_bonus_hp)))
    return 0


def _resolve_my_player(
    store: DataStore,
    hero_id: str,
    my_items: tuple[str, ...] | list[str],
    allies: tuple[PlayerLiveInfo, ...] | list[PlayerLiveInfo],
    my_player: PlayerLiveInfo | None = None,
) -> PlayerLiveInfo | None:
    if my_player is not None:
        return my_player
    hero = store.get_hero(hero_id)
    hero_alias = store.static.get_champion_alias(hero_id).lower()
    hero_name = hero.name if hero is not None else ""
    for p in allies:
        if hero_name and p.champion_name == hero_name:
            return p
        raw = p.raw_champion_name.replace("game_character_displayname_", "").lower()
        if hero_alias and (raw == hero_alias or p.champion_name.lower() == hero_alias):
            return p
        found = store.find_hero_by_name(p.champion_name) or store.find_hero_by_name(p.raw_champion_name)
        if found is not None and found.hero_id == hero_id:
            return p
    if my_items:
        my_norm = sorted(normalize_item_id(x) for x in my_items if str(x).strip())
        for p in allies:
            p_norm = sorted(normalize_item_id(x) for x in p.item_ids if str(x).strip())
            if p_norm == my_norm:
                return p
    return None


def optimize_next_items(
    store: DataStore,
    hero_id: str | int,
    my_items: tuple[str, ...] | list[str],
    my_gold: float,
    selected_augments: tuple[str, ...] | list[str],
    allies: tuple[PlayerLiveInfo, ...] | list[PlayerLiveInfo],
    enemies: tuple[PlayerLiveInfo, ...] | list[PlayerLiveInfo],
    limit: int = 4,
    committed_plan: tuple[str, ...] | list[str] = (),
    locked_next_item: str = "",
    my_player: PlayerLiveInfo | None = None,
    *,
    collect_breakdown: bool = False,
    data_band_mode: str = "all",
    preferred_profile: str = "",
    game_time: float = 0.0,
    gw_override: str = "auto",
    _threat_override: MatchupThreatProfile | None = None,
) -> tuple[MatchupThreatProfile, list[DynamicItemRec]]:
    """Compute dynamically re-ranked next items with slot-ordered core progression & plan continuity."""
    band_mode = _normalize_band_mode(data_band_mode)
    hid = str(hero_id)
    hero = _store_get_hero(store, hid, band_mode)
    hero_wr = hero.win_rate if hero else 0.50
    _eq_wr_fn = getattr(store, "get_equipment_rec_hero_win_rate", None)
    if callable(_eq_wr_fn):
        try:
            _eq_wr = _eq_wr_fn(hid, band_mode=band_mode)
            if isinstance(_eq_wr, (int, float)) and not isinstance(_eq_wr, bool) and 0.05 <= float(_eq_wr) <= 0.95:
                hero_wr = float(_eq_wr)
        except Exception:
            pass
    eff_gw_override = normalize_gw_override(
        _threat_override.gw_override if (_threat_override is not None and _threat_override.gw_override != "auto") else gw_override
    )
    threat = (
        _threat_override
        if _threat_override is not None
        else analyze_matchup_threats(store, allies, enemies, gw_override=eff_gw_override)
    )
    eff_ally_active_gw = bool(
        threat.ally_has_active_grievous
        or (threat.ally_has_grievous and not threat.ally_only_passive_grievous)
    )
    eff_ally_only_passive_gw = bool(threat.ally_only_passive_grievous)
    profile = _infer_hero_profile(
        store,
        hid,
        my_items,
        selected_augments,
        data_band_mode=band_mode,
        preferred_profile=preferred_profile,
    )
    selected_aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
    aug_forbidden_ids = get_augment_forbidden_item_ids(
        store, selected_augments, hid, band_mode=band_mode, profile=profile
    )
    resolved_me = _resolve_my_player(store, hid, my_items, allies, my_player=my_player)
    severely_behind = bool(resolved_me is not None and resolved_me.deaths >= resolved_me.kills + 6)
    has_fed_enemy_carry = any(e.kills >= 15 for e in enemies)
    survival_emergency = severely_behind or has_fed_enemy_carry

    raw_item_recs = _store_get_hero_item_recs(store, hid, band_mode)
    tear_merged = bool(getattr(store, "tear_pairs_merged", False))
    item_recs: dict[str, ItemRecStat] = {}
    for raw_k, rec in raw_item_recs.items():
        if tear_merged and raw_k in ("3040", "3042", "3121", "2530"):
            base_k = normalize_item_id(raw_k)
            if base_k in raw_item_recs:
                continue
        nk = normalize_item_id(raw_k)
        prev = item_recs.get(nk)
        if prev is None:
            item_recs[nk] = ItemRecStat(
                item_id=nk,
                games=rec.games,
                wins=rec.wins,
                win_rate=rec.win_rate,
                low_sample=rec.low_sample,
            )
        else:
            tot_g = prev.games + rec.games
            tot_w = prev.wins + rec.wins
            item_recs[nk] = ItemRecStat(
                item_id=nk,
                games=tot_g,
                wins=tot_w,
                win_rate=(tot_w / tot_g) if tot_g > 0 else 0.0,
                low_sample=prev.low_sample and rec.low_sample,
            )
    core_builds = _store_get_core_builds(store, hid, band_mode)
    templates = get_hero_build_templates(store, hid, data_band_mode=band_mode)
    active_template = next((t for t in templates if t.profile == profile), None)
    profile_core_builds = [
        cb for cb in core_builds if _classify_items_profile(store, cb.items) == profile
    ]
    scoped_core_builds = profile_core_builds if profile_core_builds else (
        [] if active_template is not None else core_builds
    )

    core_item_ids: set[str] = {
        normalize_item_id(x)
        for cb in scoped_core_builds[:3]
        for x in cb.items
        if (profile_core_builds or not _is_item_off_active_profile(store, str(x), profile))
    }
    if active_template is not None:
        core_item_ids.update(normalize_item_id(x) for x in active_template.items if x)

    # Count already-completed major items so 1st/2nd core items stay grounded while 3rd+ adapts to enemy comp
    owned_complete_count = sum(
        1
        for iid in my_items
        if (store.get_item_info(iid).category == "complete_equipment" or store.get_item_info(iid).gold >= 2200)
    )
    next_slot_core_bonus = 2.9 if owned_complete_count == 0 else (2.3 if owned_complete_count == 1 else 1.4)

    # Game-weighted consensus starter detection across profile-matched core builds / active template
    starter_games: dict[str, int] = {}
    total_cb_games = 0
    for cb in scoped_core_builds[:3]:
        if cb.items:
            s0 = normalize_item_id(cb.items[0])
            starter_games[s0] = starter_games.get(s0, 0) + max(1, cb.games)
            total_cb_games += max(1, cb.games)
    if not starter_games and active_template is not None and active_template.items:
        s0 = normalize_item_id(active_template.items[0])
        if s0:
            starter_games[s0] = 1
            total_cb_games = 1
    consensus_starters: set[str] = {
        iid for iid, g in starter_games.items() if total_cb_games > 0 and (g / total_cb_games) >= 0.50
    }

    next_slot_core_ids: set[str] = set()
    for cb in scoped_core_builds[:2]:
        for cid in cb.items:
            nc = normalize_item_id(cid)
            if (
                nc
                and nc not in aug_forbidden_ids
                and not item_is_owned(nc, my_items)
                and not is_item_mutually_exclusive_with_owned(
                    nc, my_items, selected_augments=selected_augments, store=store
                )
                and not should_skip_stale_core_starter(
                    nc,
                    my_items,
                    owned_complete_count=owned_complete_count,
                    selected_augments=selected_augments,
                    store=store,
                )
            ):
                next_slot_core_ids.add(nc)
                break
    if not next_slot_core_ids and active_template is not None:
        for cid in active_template.items:
            nc = normalize_item_id(cid)
            if (
                nc
                and nc not in aug_forbidden_ids
                and not item_is_owned(nc, my_items)
                and not is_item_mutually_exclusive_with_owned(
                    nc, my_items, selected_augments=selected_augments, store=store
                )
                and not should_skip_stale_core_starter(
                    nc,
                    my_items,
                    owned_complete_count=owned_complete_count,
                    selected_augments=selected_augments,
                    store=store,
                )
            ):
                next_slot_core_ids.add(nc)
                break

    # Low-weight champion signature tie-breaker (NEVER overrides big data, special augments, or active profile)
    hero_sig = get_hero_signature_db().get(hid, hero.name if hero else "")
    sig_starters = {
        normalize_item_id(x)
        for x in (hero_sig.starter_items if hero_sig else ())
        if not _is_item_off_active_profile(store, str(x), profile)
    }
    sig_items = {
        normalize_item_id(x)
        for x in (hero_sig.signature_items if hero_sig else ())
        if not _is_item_off_active_profile(store, str(x), profile)
    }
    sig_avoid_passive = {normalize_item_id(x) for x in (hero_sig.avoid_passive if hero_sig else ())}

    # Scale Bayesian shrinkage prior proportionally to hero's top-item sample size, capped at 1800 so
    # niche-but-strong core items (e.g. Bandlepipes / Knight's Vow / Endless Hunger / Axiom) are not crushed.
    max_item_games = max((r.games for r in item_recs.values()), default=0)
    shrink_prior = min(1800.0, max(120.0, max_item_games * 0.05))

    committed_norm: list[str] = [normalize_item_id(x) for x in committed_plan if x]
    locked_norm = normalize_item_id(locked_next_item) if locked_next_item else ""

    # Build destiny map if player owns Destiny's Weapon (3081) and still has 0 completed items
    destiny_map: dict[str, float] = {}
    if owned_complete_count == 0 and DESTINY_AUGMENT_ID in {str(a) for a in selected_augments}:
        for d in rank_destiny_items(store, hid, limit=5):
            destiny_map[normalize_item_id(d.item_id)] = d.delta

    # Assemble candidate pool: real high-usage hero items + core build items + profile counter items
    candidate_ids: list[str] = []
    seen_norm: set[str] = set()

    # Load special-augment candidate items & off-profile exemptions with hero-aware data gating
    active_specials = _resolve_special_builds_for_hero(
        store, selected_augments, hid, band_mode=band_mode, profile=profile
    )
    active_specials = _filter_crit_guarded_1204_specials(store, hid, my_items, active_specials)
    active_specials = _filter_locked_out_quest_specials(store, active_specials, my_items)
    active_specials = _downgrade_completed_upgrade_specials(active_specials, my_items)
    special_candidates, special_exempt = _special_candidates_from_entries(active_specials)
    special_force_ids: set[str] = {
        normalize_item_id(fi)
        for sp in active_specials
        for fi in sp.force_items
        if normalize_item_id(fi)
    }
    has_transformative_special = any(sp.transformative for sp in active_specials)
    has_unowned_1152_quest = (
        (
            owned_complete_count <= 1
            or (owned_complete_count == 2 and float(game_time or 0.0) < 480.0)
        )
        and not item_is_owned("3084", my_items)
        and any(
            sp.augment_id == "1152"
            and "3084" in {normalize_item_id(fi) for fi in sp.force_items}
            for sp in active_specials
        )
    )
    has_unowned_force_special = any(
        sp.transformative and any(not item_is_owned(fi, my_items) for fi in sp.force_items)
        for sp in active_specials
    )
    has_non_support_transformative = any(
        sp.transformative and sp.augment_id not in _SUPPORT_AURA_AUGMENT_IDS
        for sp in active_specials
    )
    has_unowned_fun_special_core = any(
        sp.transformative
        and sp.augment_id not in _SUPPORT_AURA_AUGMENT_IDS
        and any(
            (
                (nid := canonicalize_item_id(cid))
                and not item_is_owned(nid, my_items)
                and nid not in aug_forbidden_ids
                and not is_item_mutually_exclusive_with_owned(
                    nid, my_items, selected_augments=selected_augments, store=store
                )
            )
            for cid in (*sp.force_items, *sp.core_items[:3])
        )
        for sp in active_specials
    )
    warmog_cod = _evaluate_warmog_cod_state(
        store,
        hid,
        profile,
        preferred_profile,
        my_items,
        selected_augments,
        allies,
        my_player=resolved_me,
        data_band_mode=band_mode,
    )

    # Selected "升级：" single-item augment unowned target boosts (strictly decoupled from pre-pick R4 decay!)
    inv_status = analyze_inventory_slots(store, my_items, profile=profile)
    unowned_upgrade_target_boosts: dict[str, float] = {}
    unowned_upgrade_single_targets: set[str] = set()
    if not inv_status.is_full_build:
        for aug_id in selected_aug_set:
            up_targets = UPGRADE_AUGMENT_TARGET_ITEMS.get(aug_id)
            if not up_targets or any(item_is_owned(t, my_items) for t in up_targets):
                continue
            w = 4.2 if len(up_targets) == 1 else 3.8
            for t in up_targets:
                if unowned_upgrade_target_boosts.get(t, 0.0) < w:
                    unowned_upgrade_target_boosts[t] = w
                if len(up_targets) == 1:
                    unowned_upgrade_single_targets.add(t)

    # Check whether player has a conversion/tank augment that allows off-profile items
    aug_names = " ".join(
        (store.get_augment(a).name if store.get_augment(a) else "") for a in selected_augments
    )
    allows_ad_on_ap = "魔法转物理" in aug_names
    allows_ap_on_ad = "物理转魔法" in aug_names
    allows_tank_on_carry = any(
        sp.allow_off_profile
        and (
            sp.shifts_profile == "TANK"
            or "Health" in sp.required_tags
            or "Armor" in sp.required_tags
            or "HealthRegen" in sp.required_tags
        )
        for sp in active_specials
    )

    has_ad_shift_special = any(sp.shifts_profile == "AD" for sp in active_specials)
    has_hybrid_bridge_aug = bool(selected_aug_set & {"1206", "1054"})
    committed_crit = estimate_committed_item_crit_chance(store, hid, my_items, selected_augments)
    owned_norm_set = {normalize_item_id(x) for x in my_items if x}
    is_melee_ad_bruiser = (
        profile == "AD"
        and hid not in _RANGED_MARKSMAN_HERO_IDS
        and hid not in DOUBLE_CRIT_HERO_IDS
        and hid not in _CRIT_MELEE_AD_HERO_IDS
        and committed_crit < 0.25
        and (
            hid in _MELEE_AD_BRUISER_HERO_IDS
            or bool((core_item_ids | owned_norm_set) & _AD_BRUISER_SIGNAL_ITEMS)
        )
    )
    primary_cb_items = (
        {normalize_item_id(x) for x in scoped_core_builds[0].items}
        if scoped_core_builds
        else set()
    )
    is_non_crit_ad_bruiser = (
        is_melee_ad_bruiser
        and "3031" not in primary_cb_items
    )
    bruiser_heavy_ap = is_melee_ad_bruiser and (
        threat.enemy_ap_ratio >= 0.65
        or (threat.top_threat_type == "AP" and bool(threat.top_threat_name))
    )
    bruiser_heavy_ap_or_cc = bruiser_heavy_ap or (is_melee_ad_bruiser and threat.enemy_cc_score >= 2.2)
    is_non_crit_melee_ad = is_non_crit_melee_ad_fighter(
        hid,
        profile,
        committed_crit,
        _RANGED_MARKSMAN_HERO_IDS,
        DOUBLE_CRIT_HERO_IDS,
        _CRIT_MELEE_AD_HERO_IDS,
    )
    is_ranged_marksman = hid in _RANGED_MARKSMAN_HERO_IDS
    has_ad_top_threat = threat.top_threat_type == "AD" and bool(threat.top_threat_name)
    has_hubris_in_plan = (
        "6697" in owned_norm_set
        or locked_norm == "6697"
        or "6697" in committed_norm
    )

    def _is_off_profile_item(info: ItemStaticInfo) -> bool:
        norm_i = normalize_item_id(info.item_id)
        if warmog_cod.active and norm_i in warmog_cod.blocked_ids:
            return True
        st = info.stats
        tags = set(info.tags or ())
        ad_v = st.get("FlatPhysicalDamageMod", 0.0)
        ap_v = st.get("FlatMagicDamageMod", 0.0)
        crit_v = st.get("FlatCritChanceMod", 0.0)
        as_v = st.get("PercentAttackSpeedMod", 0.0)
        armor_pen = "ArmorPenetration" in tags

        # Strict damage-type gating BEFORE special_exempt: physical items NEVER leak onto pure AP/SUPPORT via allow_off_profile
        if profile in ("AP", "SUPPORT") and not allows_ad_on_ap and (norm_i in PHYSICAL_ONLY_ITEMS or norm_i == "3053"):
            return True
        if (
            profile in ("AP", "SUPPORT")
            and not allows_ad_on_ap
            and not has_hybrid_bridge_aug
            and not has_ad_shift_special
            and norm_i in _PHYSICAL_FALLBACK_IDS
        ):
            return True
        if profile == "AD" and not allows_ap_on_ad and norm_i in MAGIC_ONLY_ITEMS:
            return True
        if (
            profile in ("AP", "SUPPORT")
            and not allows_ad_on_ap
            and not has_hybrid_bridge_aug
            and not has_ad_shift_special
        ):
            if (ad_v > 0 or armor_pen) and ap_v <= 0:
                return True
            if profile == "SUPPORT" and ad_v > 0 and ap_v > 0:
                rec_sp = item_recs.get(norm_i)
                hero_g = int(getattr(hero, "games", 0) or 0) if hero is not None else 0
                hero_pr = (rec_sp.games / hero_g) if (rec_sp and hero_g > 0) else 0.0
                if hero_pr < 0.03:
                    return True

        is_support_item = (
            norm_i in ENCHANTER_SUPPORT_ITEM_IDS
            or norm_i in ("3190", "3050", "3109", "2524")
            or (("ManaRegen" in tags or "Heal" in tags) and ad_v <= 0.0 and crit_v <= 0.0)
        )
        if is_zero_ad_hp_as_item_blocked(
            info,
            norm_i,
            profile,
            hid,
            allow_off_profile=bool(allows_ad_on_ap or has_hybrid_bridge_aug or has_ad_shift_special),
        ):
            return True
        if (
            profile == "TANK"
            and not is_support_item
            and norm_i not in special_force_ids
            and norm_i not in warmog_cod.exempt_ids
            and norm_i not in unowned_upgrade_single_targets
        ):
            if norm_i in _PHYSICAL_FALLBACK_IDS and norm_i not in ("3053", "3071", "3078", "6610"):
                return True
            hp_v = st.get("FlatHPPoolMod", 0.0)
            arm_v = st.get("FlatArmorMod", 0.0)
            mr_v = st.get("FlatSpellBlockMod", 0.0)
            if (
                hp_v <= 0
                and arm_v <= 0
                and mr_v <= 0
                and (
                    ad_v > 0
                    or as_v > 0
                    or crit_v > 0
                    or ap_v >= 60
                    or armor_pen
                    or "MagicPenetration" in tags
                )
            ):
                return True

        if (
            norm_i in special_exempt
            or norm_i in warmog_cod.exempt_ids
            or norm_i in unowned_upgrade_single_targets
            or norm_i in core_item_ids
        ):
            return False
        is_pure_tank = _item_is_pure_tank(info, norm_i, is_support_item) or (
            not is_support_item and norm_i in _PURE_TANK_FALLBACK_IDS
        )
        if profile == "AP":
            if not allows_ad_on_ap and (ad_v > 0 or armor_pen) and ap_v <= 0:
                return True
            if (is_pure_tank or norm_i in SUPPORT_TANK_AURA_ITEM_IDS) and not allows_tank_on_carry:
                return True
            if (
                norm_i in ENCHANTER_SUPPORT_ITEM_IDS
                and not (owned_norm_set & ENCHANTER_SUPPORT_ITEM_IDS)
                and not (core_item_ids & ENCHANTER_SUPPORT_ITEM_IDS)
            ):
                return True
        elif profile == "SUPPORT":
            if not allows_ad_on_ap and (ad_v > 0 or armor_pen) and ap_v <= 0 and not is_support_item:
                return True
            if is_pure_tank and not allows_tank_on_carry:
                return True
        elif profile == "AD":
            if not allows_ap_on_ad and ap_v > 0 and ad_v <= 0 and crit_v <= 0:
                return True
            if (is_pure_tank or norm_i in SUPPORT_TANK_AURA_ITEM_IDS) and not allows_tank_on_carry:
                if not (bruiser_heavy_ap and norm_i in _PURE_TANK_MR_EXEMPT_ITEMS):
                    return True
        elif profile == "TANK":
            if not is_pure_tank and not is_support_item:
                hp_v = st.get("FlatHPPoolMod", 0.0)
                arm_v = st.get("FlatArmorMod", 0.0)
                mr_v = st.get("FlatSpellBlockMod", 0.0)
                if (
                    hp_v <= 0
                    and arm_v <= 0
                    and mr_v <= 0
                    and (
                        ad_v > 0
                        or as_v > 0
                        or crit_v > 0
                        or ap_v >= 60
                        or armor_pen
                        or "MagicPenetration" in tags
                    )
                ):
                    return True
        elif profile == "HYBRID":
            if (is_pure_tank or norm_i in SUPPORT_TANK_AURA_ITEM_IDS) and not allows_tank_on_carry:
                return True
        return False

    player_has_gw_complete = any(
        store.get_item_info(i).has_grievous
        and (store.get_item_info(i).category == "complete_equipment" or store.get_item_info(i).gold >= 2200)
        for i in my_items
    )

    def add_candidate(iid: str) -> None:
        norm = canonicalize_item_id(iid)
        if not norm or norm in seen_norm:
            return
        if (
            normalize_item_id(norm) in aug_forbidden_ids
            or norm in aug_forbidden_ids
            or normalize_item_id(iid) in aug_forbidden_ids
        ):
            return
        if item_is_owned(norm, my_items):
            return
        if is_item_mutually_exclusive_with_owned(
            norm, my_items, selected_augments=selected_augments, store=store
        ):
            return
        if norm in ARAM_UNAVAILABLE_ITEM_IDS and (norm not in item_recs or item_recs[norm].games <= 0):
            return
        if not _item_in_static_catalog(store, norm):
            return
        info = store.get_item_info(norm)
        if not info.name or info.name.startswith("装备#"):
            return
        if norm in ("3123", "3916") and player_has_gw_complete:
            return
        # Skip boots/consumables unless explicitly a counter component (800G GW / 1300G QSS) or special DB item
        if (
            info.category != "complete_equipment"
            and norm not in ("3123", "3916", "3140")
            and norm not in special_exempt
            and norm not in warmog_cod.exempt_ids
            and info.gold < 2200
        ):
            return
        if _is_off_profile_item(info):
            return
        seen_norm.add(norm)
        candidate_ids.append(norm)

    # Ensure locked/committed plan items AND special-augment archetype core items enter the candidate pool
    if locked_norm:
        add_candidate(locked_norm)
    for cid in committed_norm:
        add_candidate(cid)
    for sid in special_candidates:
        add_candidate(sid)
    for up_id in unowned_upgrade_target_boosts:
        add_candidate(up_id)
    for w_id in warmog_cod.inject_candidates:
        add_candidate(w_id)

    # Top hero items from 26.23 stats
    sorted_recs = sorted(item_recs.values(), key=lambda r: r.games, reverse=True)
    for r in sorted_recs[:28]:
        if r.games >= 80 or len(candidate_ids) < 12:
            add_candidate(r.item_id)

    if active_template is not None:
        for cid in active_template.items:
            add_candidate(cid)

    for cid in core_item_ids:
        add_candidate(cid)

    # Add situational counter items for the hero's profile when threats are present
    _want_cheap_gw_comp = bool(
        owned_complete_count >= 1
        and eff_gw_override != "suppress"
        and (eff_gw_override == "force" or (threat.enemy_heal_score >= 1.8 and not eff_ally_active_gw))
    )
    for cid in PROFILE_COUNTER_ITEMS.get(profile, ()):
        # Only add cheap GW components after slot 1 when healing threat & no active ally GW
        if cid in ("3123", "3916") and not _want_cheap_gw_comp:
            continue
        add_candidate(cid)

    # Ensure non-crit bruisers have Chempunk Chainsword (6609) and heavy-AP/CC melee bruisers have Sterak's / MR options
    if (
        profile == "AD"
        and eff_gw_override != "suppress"
        and (eff_gw_override == "force" or (threat.enemy_heal_score >= 1.8 and not eff_ally_active_gw))
        and (
            is_non_crit_ad_bruiser
            or is_item_mutually_exclusive_with_owned(
                "3033", my_items, selected_augments=selected_augments, store=store
            )
        )
    ):
        add_candidate("6609")
    if bruiser_heavy_ap_or_cc:
        add_candidate("3053")
    if bruiser_heavy_ap:
        for _mr_id in ("4401", "2504", "3065"):
            add_candidate(_mr_id)

    # Pre-extract ally/enemy quantitative context & ally-aware tank utility candidates before pre-pass
    ally_ap_count = count_team_ap_champions(store, allies, hid, profile)
    quant_ctx = extract_quant_match_context(store, allies, enemies, hid, game_time=game_time)
    tank_util_inject, tank_util_bonuses = compute_ally_aware_tank_utility_candidates_and_bonus(
        profile=profile,
        hero_id=hid,
        owned_complete_count=owned_complete_count,
        ctx=quant_ctx,
        has_non_support_transformative=has_non_support_transformative,
        ally_ap_count=ally_ap_count,
        enemy_ap_ratio=threat.enemy_ap_ratio,
    )
    for _tu_id in tank_util_inject:
        add_candidate(_tu_id)

    # If player owns Tear of the Goddess (3070), include Archangel's Staff (3003)
    if profile == "AP" and item_is_owned("3070", my_items):
        add_candidate("3003")

    has_high_armor_tank = bool(threat.has_high_armor_tank)
    has_mr_stack = (threat.enemy_mr_score >= 2.4) or (
        threat.enemy_mr_builder_count >= 2 and threat.enemy_mr_score >= 1.8
    )

    player_has_mr_defense = bool(owned_norm_set & (MR_DEFENSE_ITEMS | {"3053"}))
    owned_item_lean = classify_hybrid_damage_lean(store, my_items) if profile == "HYBRID" else ""
    owned_mr_count = 0
    owned_armor_count = 0
    for _ci in inv_status.complete_items:
        _cn = normalize_item_id(_ci)
        _cinfo = store.get_item_info(_ci)
        if not _cinfo.stats and _cn and _cn != str(_ci):
            _cinfo = store.get_item_info(_cn)
        _cst = _cinfo.stats or {}
        if float(_cst.get("FlatSpellBlockMod", 0.0) or 0.0) >= 25.0 or _cn in MR_DEFENSE_ITEMS:
            owned_mr_count += 1
        if float(_cst.get("FlatArmorMod", 0.0) or 0.0) >= 30.0 or _cn in ARMOR_DEFENSE_ITEMS:
            owned_armor_count += 1

    def_scale_pre = 0.35 if owned_complete_count == 0 else (0.80 if owned_complete_count == 1 else 1.0)
    fun_def_mult_pre = (
        (0.72 if survival_emergency else (0.55 if owned_complete_count <= 1 else 0.65))
        if (has_unowned_fun_special_core and owned_complete_count <= 2)
        else 1.0
    )
    eff_def_scale_pre = def_scale_pre * fun_def_mult_pre

    # Pre-pass: compute candidate base scores and detect hero-level negative offset across mainstream staples
    precomputed: dict[str, tuple[Any, ...]] = {}
    all_mainstream_bases: list[float] = []
    slot0_consensus_bases: list[float] = []
    slot0_sig_bases: list[float] = []
    for iid in candidate_ids:
        info: ItemStaticInfo = store.get_item_info(iid)
        rec_stat = item_recs.get(iid)
        games = rec_stat.games if rec_stat else 0
        raw_wr = rec_stat.win_rate if rec_stat else None
        pick_share = (games / max_item_games) if max_item_games > 0 else 0.0
        bias = store.get_item_global_bias(iid)
        _tu_entry = tank_util_bonuses.get(iid)
        is_niche_support_aura_on_tank = (
            profile == "TANK"
            and iid in SUPPORT_TANK_AURA_ITEM_IDS
            and iid not in sig_starters
            and iid not in sig_items
            and iid not in core_item_ids
            and iid not in special_exempt
            and not (_tu_entry is not None and _tu_entry[1])
        )
        role_prior = (
            None
            if is_niche_support_aura_on_tank
            else (store.get_role_item_prior(profile, iid) if games < 300 else None)
        )
        if role_prior is None and not is_niche_support_aura_on_tank and games < 300 and profile in ("SUPPORT", "HYBRID"):
            role_prior = store.get_role_item_prior("AP", iid)
        if rec_stat and rec_stat.games > 0:
            if games < 300 and role_prior is not None:
                class_prior_wr = max(0.30, min(0.70, hero_wr + role_prior))
                smoothed_wr = (rec_stat.wins + shrink_prior * class_prior_wr) / (rec_stat.games + shrink_prior)
            else:
                smoothed_wr = (rec_stat.wins + shrink_prior * hero_wr) / (rec_stat.games + shrink_prior)
            raw_delta = smoothed_wr - hero_wr
            # Apply 0.65x positive global-bias trim, capped at 0.72 * raw_delta so positive-WR items never flip negative
            bias_trim = 0.65 * max(0.0, bias)
            if raw_delta > 0.0:
                bias_trim = min(bias_trim, 0.72 * raw_delta)
            effective_delta = raw_delta - bias_trim
            base_score = effective_delta * 100.0
            # Clamp low-adoption (<5% pick share) late-slot survivorship-bias outliers
            if pick_share < 0.05:
                base_score = max(-2.0, min(2.0, base_score))
            if is_niche_support_aura_on_tank and pick_share < 0.015 and base_score > 0.0:
                base_score = 0.0
        elif role_prior is not None:
            bias_trim = 0.65 * max(0.0, bias)
            if role_prior > 0.0:
                bias_trim = min(bias_trim, 0.72 * role_prior)
            effective_delta = role_prior - bias_trim
            base_score = max(-2.0, min(2.0, effective_delta * 100.0))
        else:
            base_score = 0.0

        raw_invested_credit, _, _ = _owned_component_credit(store, iid, list(my_items))
        eff_invested_credit = effective_component_credit_for_item(
            store, iid, my_items, owned_complete_count, raw_invested_credit
        )
        is_gw_item = bool(info.has_grievous or iid in ALL_GW_ITEM_IDS)
        gw_res = (
            compute_gw_item_adjustment(
                item_id=iid,
                hero_id=hid,
                my_items=my_items,
                my_gold=my_gold,
                owned_complete_count=owned_complete_count,
                enemy_heal_score=threat.enemy_heal_score,
                ally_has_active_grievous=eff_ally_active_gw,
                ally_only_passive_grievous=eff_ally_only_passive_gw,
                enemy_backline_heal_count=threat.enemy_backline_heal_count,
                is_non_crit_ad_bruiser=is_non_crit_ad_bruiser,
                eff_def_scale=eff_def_scale_pre,
                fun_def_mult=fun_def_mult_pre,
                extra_non_gw_credit=eff_invested_credit,
                gw_override=eff_gw_override,
            )
            if is_gw_item
            else None
        )

        # Confounding-by-indication guards: only clamp negative base_score >= 0 when active counter threat triggers
        is_active_gw_counter = bool(gw_res is not None and gw_res.clamp_negative_base)
        is_active_sb_counter = (
            threat.enemy_shield_score >= 1.8
            and not threat.ally_has_shield_break
            and (info.has_shield_break or iid in SHIELD_BREAK_ITEMS)
        )
        _mr_pre_scale = eff_def_scale_pre if profile == "TANK" else def_scale_pre
        _, _mr_clamp_neg, _, _ = compute_mr_ehp_tier_adjustment(
            item_id=iid,
            profile=profile,
            hero_id=hid,
            enemy_ap_ratio=threat.enemy_ap_ratio,
            top_threat_type=threat.top_threat_type,
            top_threat_name=threat.top_threat_name,
            ally_ap_count=ally_ap_count,
            ally_has_enchanter=quant_ctx.ally_has_enchanter,
            is_melee_ad_bruiser=is_melee_ad_bruiser,
            bruiser_heavy_ap=bruiser_heavy_ap,
            mr_def_scale=_mr_pre_scale,
            survival_emergency=survival_emergency,
        )
        is_active_bruiser_mr_counter = bool(
            (
                owned_complete_count >= 1
                and bruiser_heavy_ap_or_cc
                and not player_has_mr_defense
                and iid == "3053"
                and threat.enemy_cc_score >= 2.2
            )
            or (
                _mr_clamp_neg
                and not player_has_mr_defense
                and (profile == "TANK" or owned_complete_count >= 1)
            )
        )
        is_active_1152_quest = has_unowned_1152_quest and iid == "3084"
        if (
            is_active_gw_counter
            or is_active_sb_counter
            or is_active_bruiser_mr_counter
            or is_active_1152_quest
        ) and base_score < 0.0:
            base_score = 0.0

        precomputed[iid] = (
            info,
            rec_stat,
            games,
            raw_wr,
            pick_share,
            base_score,
            is_active_gw_counter,
            is_active_sb_counter,
            is_active_bruiser_mr_counter,
            is_niche_support_aura_on_tank,
            raw_invested_credit,
            eff_invested_credit,
            gw_res,
        )
        if (
            iid not in SLOT1_HARD_LATE_AMPLIFIER_IDS
            and iid not in SLOT1_LATE_PEN_IDS
            and iid not in SLOT1_COMPLETE_GW_IDS
            and rec_stat is not None
            and games >= 1500
        ):
            if iid in consensus_starters and iid != "3084":
                slot0_consensus_bases.append(base_score)
            if iid in sig_starters and iid != "3084":
                slot0_sig_bases.append(base_score)
            if pick_share >= 0.08 or iid in core_item_ids or iid in sig_starters or iid in sig_items:
                all_mainstream_bases.append(base_score)

    mainstream_bases = (
        (slot0_consensus_bases or slot0_sig_bases or all_mainstream_bases)
        if owned_complete_count == 0
        else all_mainstream_bases
    )
    anchor_floor = -3.8 if owned_complete_count == 0 else -2.5
    anchor_gap = max(anchor_floor, max(mainstream_bases)) if (mainstream_bases and max(mainstream_bases) < 0.0) else 0.0
    free_slots = max(0, 6 - inv_status.occupied_slots)
    max_invested_credit = max((v[11] for v in precomputed.values()), default=0)
    _locked_pre = precomputed.get(locked_norm) if locked_norm else None
    _locked_credit_val = int(_locked_pre[11]) if _locked_pre is not None else 0
    _locked_info_obj = _locked_pre[0] if _locked_pre is not None else None
    _locked_buy_now_val = bool(
        _locked_info_obj is not None
        and _locked_info_obj.gold > 0
        and my_gold >= max(0, _locked_info_obj.gold - _locked_credit_val)
    )
    _best_alt_credit_val = 0
    _best_alt_buy_now_val = False
    for _aid, _av in precomputed.items():
        if _aid == locked_norm:
            continue
        _ac = int(_av[11])
        _ainfo = _av[0]
        _abuy = bool(_ainfo.gold > 0 and my_gold >= max(0, _ainfo.gold - _ac))
        if (_ac > _best_alt_credit_val) or (_ac == _best_alt_credit_val and _abuy and not _best_alt_buy_now_val):
            _best_alt_credit_val = _ac
            _best_alt_buy_now_val = _abuy

    scored: list[DynamicItemRec] = []
    for iid in candidate_ids:
        (
            info,
            rec_stat,
            games,
            raw_wr,
            pick_share,
            base_score,
            is_active_gw_counter,
            is_active_sb_counter,
            is_active_bruiser_mr_counter,
            is_niche_support_aura_on_tank,
            invested_credit,
            eff_invested_credit,
            gw_res,
        ) = precomputed[iid]

        mr_mismatch_pen, mr_tag_scale = compute_low_ap_mr_mismatch_penalty(
            info,
            enemy_ap_ratio=threat.enemy_ap_ratio,
            top_threat_type=threat.top_threat_type,
            ally_ap_count=ally_ap_count,
        )

        # Pre-compute augment synergy so augment-anchored builds (e.g. Lich Brain 3094 -> 4633) keep normal weights
        syn_bonus, syn_labels = _evaluate_augment_synergies_from_entries(
            active_specials,
            info,
            owned_complete_count=owned_complete_count,
            generic_tag_scale=mr_tag_scale,
        )
        soft_lc_blocked = is_lost_chapter_plan_blocked(
            iid, my_items, selected_augments=selected_augments, store=store
        )
        _hs_unambig_credit = iid == "3084" and has_unambiguous_heartsteel_sunk_credit(
            my_items, eff_invested_credit
        )
        _hs_fast_stack_window = (
            iid == "3084"
            and owned_complete_count == 2
            and bool({str(a).strip() for a in selected_augments if str(a).strip()} & {"1002", "1204"})
            and max(0.0, float(game_time or 0.0)) < 600.0
        )
        midgame_hs_blocked = (
            iid == "3084"
            and not _hs_unambig_credit
            and not _hs_fast_stack_window
            and is_heartsteel_midgame_blocked(
                owned_complete_count,
                selected_augments=selected_augments,
                game_time=game_time,
            )
        )
        if midgame_hs_blocked and syn_bonus > 0.0:
            syn_bonus = 0.0
            syn_labels = []
        if (
            iid == "3118"
            and profile == "AP"
            and "1088" in selected_aug_set
            and hid not in NO_MANA_HERO_IDS
            and owned_complete_count < 2
            and not soft_lc_blocked
            and not is_lost_chapter_plan_blocked(
                iid, my_items, selected_augments=selected_augments, store=store
            )
        ):
            syn_bonus += 0.90
            syn_labels.append("终极刷新 · 残疫双大招急速减抗")
        aug_cond = compute_augment_item_conditioning(
            store,
            hid,
            iid,
            selected_augments,
            owned_complete_count=owned_complete_count,
            band_mode=band_mode,
            profile=profile,
        )
        aug_cond_delta = 0.0
        hs_delta, hs_suppress_core, hs_tag, hs_reason = (
            compute_heartsteel_comp_adjustment(
                store,
                hid,
                profile,
                selected_augments,
                my_items,
                owned_complete_count,
                threat.enemy_frontline_count,
                threat.enemy_melee_count,
                len(enemies),
                invested_credit=eff_invested_credit,
                band_mode=band_mode,
            )
            if iid == "3084"
            else (0.0, False, "", "")
        )

        # Continuous smooth popularity scaling relative to hero mainstream baseline (eliminates <0 cliff distortion)
        if iid in special_force_ids or iid in unowned_upgrade_target_boosts or syn_bonus >= 2.0:
            pop_bonus_scale = 1.0
        elif anchor_gap < 0.0:
            eff_rel = base_score - anchor_gap
            pop_bonus_scale = max(0.0, min(1.0, (eff_rel + 2.0) / 1.8))
        else:
            pop_bonus_scale = max(0.0, min(1.0, (base_score + 0.40) / 0.40))
        if hs_delta > 0.0:
            pop_bonus_scale = max(pop_bonus_scale, min(1.0, hs_delta / 3.0))

        score = base_score
        reasons: list[str] = []
        tags: list[str] = []
        curve_cal_delta = 0.0
        hit_3036_ally_gw_bonus = False
        if collect_breakdown:
            adoption_delta = 0.0
            plan_delta = 0.0
            comp_delta = 0.0
            core_delta = 0.0
            sig_pos_delta = 0.0
            destiny_delta = 0.0
            aug_syn_pos_delta = 0.0
            hs_comp_pos_delta = 0.0
            tank_shred_delta = 0.0
            magic_pen_delta = 0.0
            antiheal_pos_delta = 0.0
            antiheal_pen_delta = 0.0
            shield_cut_delta = 0.0
            mr_def_delta = 0.0
            armor_def_delta = 0.0
            cc_def_delta = 0.0
            penalty_delta = 0.0

        # Big-data mainstream adoption confidence bonus (smoothly scaled by pop_bonus_scale)
        if pick_share >= 0.08 and pop_bonus_scale > 0.0:
            _adopt = min(2.0, math.log10(1.0 + pick_share * 20.0) * 1.55) * pop_bonus_scale
            score += _adopt
            if collect_breakdown:
                adoption_delta = _adopt

        # Committed build-plan continuity & component-investment lock (prevents death-to-death flip-flopping!)
        late_pen, suppress_core, suppress_plan, late_reason = compute_late_item_decay(
            store,
            iid,
            my_items,
            game_time=game_time,
            selected_augments=selected_augments,
            invested_credit=eff_invested_credit,
            owned_complete_count=len(inv_status.complete_items),
            my_player=resolved_me,
        )
        crit_pen, crit_suppress_core, crit_suppress_plan, crit_reason = compute_crit_overflow_item_penalty(
            store,
            iid,
            hid,
            my_items,
            selected_augments,
            committed_crit=committed_crit,
            invested_credit=eff_invested_credit,
            unowned_upgrade_single_targets=unowned_upgrade_single_targets,
            is_active_gw_counter=is_active_gw_counter,
            has_high_armor_tank=has_high_armor_tank,
        )
        suppress_core = (
            suppress_core
            or crit_suppress_core
            or hs_suppress_core
            or soft_lc_blocked
            or midgame_hs_blocked
            or aug_cond.suppress_core_starter
        )
        suppress_plan = suppress_plan or crit_suppress_plan or soft_lc_blocked or midgame_hs_blocked
        if soft_lc_blocked:
            score -= 14.0
            if collect_breakdown:
                penalty_delta -= 14.0
            tags.append("同系蓝装互斥")
            reasons.append("已持有遗失的章节蓝量核心装，不再叠第二件")
        if aug_cond.delta != 0.0:
            score += aug_cond.delta
            aug_cond_delta = aug_cond.delta
            if aug_cond.tag and aug_cond.tag not in tags:
                tags.append(aug_cond.tag)
            if aug_cond.reason and aug_cond.reason not in reasons:
                reasons.append(aug_cond.reason)
        if aug_cond.preferred_starter and owned_complete_count == 0 and not suppress_core:
            _cond_start_add = 2.4 * pop_bonus_scale
            score += _cond_start_add
            if collect_breakdown:
                core_delta += _cond_start_add
        if hs_delta != 0.0:
            score += hs_delta
            if collect_breakdown:
                if hs_delta > 0.0:
                    hs_comp_pos_delta += hs_delta
                else:
                    penalty_delta += hs_delta
            if hs_tag and hs_tag not in tags:
                tags.append(hs_tag)
            if hs_reason and hs_reason not in reasons:
                reasons.append(hs_reason)

        # Slot-1 pure late-game amplifier & percent-penetration/complete-GW gate
        slot1_gate_pen = 0.0
        slot1_gate_reason = ""
        if (
            owned_complete_count == 0
            and iid not in unowned_upgrade_target_boosts
        ):
            if iid in SLOT1_LATE_PEN_IDS and iid not in special_force_ids:
                dedicated_pen_comps = _SLOT1_PEN_DEDICATED_COMP_MAP.get(iid, ())
                if not any(item_is_owned(c, my_items) for c in dedicated_pen_comps):
                    slot1_gate_pen = -3.8
                    suppress_core = True
                    slot1_gate_reason = "中后期百分比穿透装，首件优先常规核心"
            elif eff_invested_credit < 1200 and iid not in special_exempt:
                if iid in SLOT1_HARD_LATE_AMPLIFIER_IDS and not (iid == "3083" and warmog_cod.active):
                    slot1_gate_pen = -5.5
                    suppress_core = True
                    slot1_gate_reason = "纯后期放大/保命装，首件优先核心功能件"
                elif gw_res is not None and gw_res.apply_slot1_gate:
                    slot1_gate_pen = -3.8
                    suppress_core = True
                    slot1_gate_reason = gw_res.reason

        if warmog_cod.active and warmog_cod.stage == 1 and warmog_cod.with_warmog_bonus_hp < 2000.0 and iid == "3083":
            suppress_core = True
            suppress_plan = True
        if not suppress_plan:
            if locked_norm and iid == locked_norm:
                _plan_add = compute_locked_norm_bonus(
                    _locked_credit_val,
                    _best_alt_credit_val,
                    _best_alt_buy_now_val,
                    _locked_buy_now_val,
                    survival_emergency,
                )
                if _plan_add > 0.0:
                    score += _plan_add
                    if collect_breakdown:
                        plan_delta = _plan_add
                    tags.append("锁定下件")
            elif iid in committed_norm:
                score += 2.2
                if collect_breakdown:
                    plan_delta = 2.2
                tags.append("既定路线")

        effective_cost = max(0, info.gold - eff_invested_credit) if info.gold > 0 else 0
        if eff_invested_credit >= 2000 or (eff_invested_credit >= 1200 and effective_cost <= 600):
            _comp_add = min(7.5, 2.6 + eff_invested_credit / 650.0)
            score += _comp_add
            if collect_breakdown:
                comp_delta = _comp_add
            reasons.append(f"已投{eff_invested_credit}G散件临门成装，顺势合完")
            tags.append("临门成装")
        elif eff_invested_credit >= 700:
            _comp_add = min(4.8, 2.6 + eff_invested_credit / 800.0)
            score += _comp_add
            if collect_breakdown:
                comp_delta = _comp_add
            reasons.append(f"已购{eff_invested_credit}G散件，顺势合成")
            tags.append("已有散件")

        if free_slots <= 0 and not inv_status.is_full_build and invested_credit == 0:
            _slot_pen = -5.5 if max_invested_credit >= 1400 else -3.0
            score += _slot_pen
            if collect_breakdown:
                penalty_delta += _slot_pen
            tags.append("满格无散件")
            reasons.append(
                "格子已满且无本件散件，优先合成已有散件成装"
                if inv_status.components
                else "格子已满，先腾出装备栏位再出新装"
            )

        is_unneeded_gw = (
            (info.has_grievous or iid in ALL_GW_ITEM_IDS)
            and eff_gw_override != "force"
            and (eff_gw_override == "suppress" or threat.enemy_heal_score < 1.2)
        )
        is_unneeded_sb = (info.has_shield_break or iid in SHIELD_BREAK_ITEMS) and threat.enemy_shield_score < 1.2
        _eff_suppress_core = suppress_core or is_unneeded_gw or is_unneeded_sb

        # Slot-ordered big-data core progression (smoothly scaled & suppressed when gated/unneeded)
        if not _eff_suppress_core and pop_bonus_scale > 0.0:
            if owned_complete_count == 0 and iid in consensus_starters:
                _core_add = (1.8 if (has_unowned_force_special and iid not in special_force_ids) else 3.2) * pop_bonus_scale
                score += _core_add
                if collect_breakdown:
                    core_delta = _core_add
                tags.append("大数据首选")
            elif iid in next_slot_core_ids:
                _next_add = next_slot_core_bonus * pop_bonus_scale
                score += _next_add
                if collect_breakdown:
                    core_delta = _next_add
                tags.append("当前顺位核心")
            elif iid in core_item_ids and not (owned_complete_count == 0 and (consensus_starters - {"3084"})):
                _core_tail = 1.2 * pop_bonus_scale
                score += _core_tail
                if collect_breakdown:
                    core_delta = _core_tail
                tags.append("核心三件套")

        # Gentle low-weight hero signature tie-breaker (strictly subordinate to big data, special augments, & scaled WR)
        if not has_transformative_special:
            if not _eff_suppress_core and pop_bonus_scale > 0.0 and owned_complete_count == 0 and iid in sig_starters:
                _sig_add = 1.2 * pop_bonus_scale
                score += _sig_add
                if collect_breakdown:
                    sig_pos_delta = _sig_add
                tags.append("英雄招牌")
            elif not _eff_suppress_core and pop_bonus_scale > 0.0 and iid in sig_items:
                _sig_sub = 0.8 * pop_bonus_scale
                score += _sig_sub
                if collect_breakdown:
                    sig_pos_delta = _sig_sub
        if iid in sig_avoid_passive and iid not in special_exempt:
            score -= 1.6
            if collect_breakdown:
                penalty_delta -= 1.6
        if is_niche_support_aura_on_tank and pick_share < 0.015 and has_non_support_transformative:
            score -= 2.2
            if collect_breakdown:
                penalty_delta -= 2.2
            tags.append("非流派辅助光环")

        if slot1_gate_pen < 0.0:
            score += slot1_gate_pen
            if collect_breakdown:
                penalty_delta += slot1_gate_pen
            tags.append("中后期装")
            if slot1_gate_reason:
                reasons.append(slot1_gate_reason)

        if late_pen < 0.0:
            score += late_pen
            if collect_breakdown:
                penalty_delta += late_pen
            tags.append("顺位过晚")
            if late_reason:
                reasons.append(late_reason)

        dbl_leth_res = compute_double_lethality_collector_adjustment(
            item_id=iid,
            is_non_crit_melee_ad=is_non_crit_melee_ad,
            owned_complete_count=owned_complete_count,
            has_hubris_in_plan=has_hubris_in_plan,
            enemy_dd_count=threat.enemy_deaths_dance_count,
            enemy_armor_score=threat.enemy_armor_score,
            invested_credit=eff_invested_credit,
            selected_aug_set=frozenset(selected_aug_set),
        )
        if dbl_leth_res.delta < 0.0:
            score += dbl_leth_res.delta
            if collect_breakdown:
                penalty_delta += dbl_leth_res.delta
            if dbl_leth_res.reason:
                reasons.append(dbl_leth_res.reason)

        if crit_pen != 0.0:
            score += crit_pen
            if collect_breakdown and crit_pen < 0.0:
                penalty_delta += crit_pen
            if crit_pen <= -4.5:
                tags.append("暴击溢出")
            if crit_reason:
                reasons.append(crit_reason)

        # Post-pick unowned "升级：" target priority boost (decoupled from pre-pick R4 slot decay)
        if iid in unowned_upgrade_target_boosts:
            _upg_add = unowned_upgrade_target_boosts[iid]
            score += _upg_add
            if collect_breakdown:
                aug_syn_pos_delta += _upg_add
            tags.append("升级绑定本体")
            reasons.append("已选升级海克斯，优先补齐本体成装触发进化")

        # Destiny's Weapon statistical bonus
        if iid in destiny_map:
            ddelta = destiny_map[iid]
            _dest_add = 6.0 + ddelta * 60.0
            score += _dest_add
            if collect_breakdown:
                destiny_delta = _dest_add
            reasons.append(f"命运之武器高胜率绑定 ({ddelta * 100:+.1f}%)")
            tags.append("命运绑定")

        # Augment synergy bonus / anti-synergy penalty (pre-evaluated above from Special Augment Database)
        if syn_bonus != 0:
            score += syn_bonus
            if collect_breakdown:
                if syn_bonus > 0:
                    aug_syn_pos_delta += syn_bonus
                else:
                    penalty_delta += syn_bonus
            if syn_labels:
                tags.extend(syn_labels)
                reasons.append(syn_labels[0])

        if has_unowned_1152_quest and iid == "3084" and max_invested_credit < 1400:
            _q1152_add = 5.5 if owned_complete_count == 0 else 8.5
            score += _q1152_add
            if collect_breakdown:
                aug_syn_pos_delta += _q1152_add
            _q1152_tag = "任务首件必出" if owned_complete_count == 0 else "任务必出"
            if _q1152_tag not in tags:
                tags.append(_q1152_tag)
            reasons.insert(
                0,
                "钢化你心任务首件直奔心之钢，尽早开始叠钢"
                if owned_complete_count == 0
                else "钢化你心任务尽早补出心之钢开始叠钢",
            )

        if mr_mismatch_pen < 0.0:
            score += mr_mismatch_pen
            if collect_breakdown:
                penalty_delta += mr_mismatch_pen
            tags.append("低AP降权")
            if ally_ap_count >= 3 and normalize_item_id(iid) == "8020":
                reasons.append(f"敌方AP占比较低({int(threat.enemy_ap_ratio * 100)}%)，团队法核赋能保留深渊")
            else:
                reasons.append(f"敌方AP占比较低({int(threat.enemy_ap_ratio * 100)}%)，纯坦魔抗优先级下调")

        if warmog_cod.active and iid in warmog_cod.score_adjustments:
            w_delta, w_tag, w_reason = warmog_cod.score_adjustments[iid]
            score += w_delta
            if collect_breakdown:
                if w_delta > 0:
                    aug_syn_pos_delta += w_delta
                else:
                    penalty_delta += w_delta
            if w_tag and w_tag not in tags:
                tags.append(w_tag)
            if w_reason:
                reasons.insert(0, w_reason)

        # Recursion haste loop (循环往复 / 无限循环往复) amplifies AP mana-haste-penetration cycle items
        if (
            profile == "AP"
            and (selected_aug_set & _RECURSION_HASTE_AUGMENT_IDS)
            and iid in _AP_SPELL_CYCLE_ITEM_IDS
        ):
            _rec_boost = 2.4 if len(selected_aug_set & _RECURSION_HASTE_AUGMENT_IDS) >= 2 else 1.6
            score += _rec_boost
            if collect_breakdown:
                aug_syn_pos_delta += _rec_boost
            if "循环技能连招" not in tags:
                tags.append("循环技能连招")
            reasons.append("循环往复高频施法，法师蓝量急速/穿透契合拉满")

        # --- Matchup situational adjustments ---
        # 1. Armor / HP shred via first-principles mitigation math (ArPen over BORK vs high armor; narrow 3071)
        _shred_delta, _shred_reason, _shred_tag = compute_pen_vs_bork_shred_adjustment(
            item_id=iid,
            profile=profile,
            hero_id=hid,
            enemy_armor_score=threat.enemy_armor_score,
            enemy_hp_score=threat.enemy_hp_score,
            enemy_tank_count=threat.enemy_tank_count,
            owned_complete_count=owned_complete_count,
            has_high_armor_tank=has_high_armor_tank,
            allows_ad_on_ap=allows_ad_on_ap,
            base_winrate=base_score,
            owned_item_lean=owned_item_lean,
        )
        if _shred_delta > 0.0:
            score += _shred_delta
            if collect_breakdown:
                tank_shred_delta = _shred_delta
            if _shred_reason and _shred_reason not in reasons:
                reasons.append(_shred_reason)
            if _shred_tag and _shred_tag not in tags:
                tags.append(_shred_tag)

        # 2. Magic Pen vs MR stacking (strictly gated to magic profiles; block Slot-1 pure % magic pen)
        if (
            has_mr_stack
            and iid in MAGIC_PEN_ITEMS
            and not (owned_complete_count == 0 and iid in SLOT1_LATE_PEN_IDS)
            and (profile != "AD" or allows_ap_on_ad)
        ):
            _mpen = 4.5 if iid in ("3135", "3137", "8010") else 2.5
            score += _mpen
            if collect_breakdown:
                magic_pen_delta = _mpen
            reasons.append("敌方多人已出魔抗，法穿收益拉满")
            tags.append("法穿对策")

        # Defensive counter scaling: don't rush reactive defensive tech (3102/3157/3156/6333/3139) at Slot-1 on non-tanks
        def_scale = (
            (0.35 if profile == "TANK" else 0.0)
            if owned_complete_count == 0
            else (0.80 if owned_complete_count == 1 else 1.0)
        )
        fun_def_mult = (
            (0.72 if survival_emergency else (0.55 if owned_complete_count <= 1 else 0.65))
            if (has_unowned_fun_special_core and owned_complete_count <= 2)
            else 1.0
        )
        eff_def_scale = def_scale * fun_def_mult

        # 3. Continuous rolling Grievous Wounds scoring (from threat_analyzer single source of truth)
        if gw_res is not None:
            if gw_res.pos_delta > 0.0:
                score += gw_res.pos_delta
                if collect_breakdown:
                    antiheal_pos_delta = gw_res.pos_delta
                if gw_res.reason and gw_res.reason not in reasons:
                    reasons.append(gw_res.reason)
                if gw_res.tag:
                    tags.append(gw_res.tag)
            elif gw_res.pen_delta < 0.0:
                score += gw_res.pen_delta
                if collect_breakdown:
                    antiheal_pen_delta = gw_res.pen_delta
                    penalty_delta += gw_res.pen_delta
                if gw_res.reason and gw_res.reason not in reasons:
                    reasons.append(gw_res.reason)
        elif (
            iid == "3036"
            and owned_complete_count >= 1
            and eff_ally_active_gw
            and eff_gw_override != "suppress"
            and threat.enemy_heal_score >= 1.8
            and threat.enemy_armor_score >= 1.5
        ):
            score += 2.2
            hit_3036_ally_gw_bonus = True
            if collect_breakdown:
                antiheal_pos_delta = 2.2
            reasons.append("队友已有主动重伤，直出大轻语拉满输出")

        # 4. Shield breaking (scale gently against heavy 3-5 shield comps so Serpent's Fang stays Top 2;
        #    Shadowflame 4645 no longer has shield interaction in modern seasons -> Cinderbloom <40% HP crit only)
        if threat.enemy_shield_score >= 1.8 and not threat.ally_has_shield_break:
            if info.has_shield_break or iid in SHIELD_BREAK_ITEMS:
                _sb_add = 4.8 + min(2.2, max(0.0, threat.enemy_shield_score - 3.0) * 0.45)
                score += _sb_add
                if collect_breakdown:
                    shield_cut_delta = _sb_add
                reasons.append("敌方多护盾阵容，破盾收益极高")
                tags.append("破盾对策")

        # 5. Heavy AP enemy -> EHP-tiered MR counter (2504 top tier, 8020 ally-AP gated, 3091/3053 excluded)
        mr_def_scale = eff_def_scale if profile == "TANK" else def_scale
        _mr_delta, _, _mr_reason, _mr_tag = compute_mr_ehp_tier_adjustment(
            item_id=iid,
            profile=profile,
            hero_id=hid,
            enemy_ap_ratio=threat.enemy_ap_ratio,
            top_threat_type=threat.top_threat_type,
            top_threat_name=threat.top_threat_name,
            ally_ap_count=ally_ap_count,
            ally_has_enchanter=quant_ctx.ally_has_enchanter,
            is_melee_ad_bruiser=is_melee_ad_bruiser,
            bruiser_heavy_ap=bruiser_heavy_ap,
            mr_def_scale=mr_def_scale,
            survival_emergency=survival_emergency,
            owned_mr_count=owned_mr_count,
        )
        if _mr_delta > 0.0:
            score += _mr_delta
            if collect_breakdown:
                mr_def_delta = _mr_delta
            if _mr_reason and _mr_reason not in reasons:
                reasons.append(_mr_reason)
            if _mr_tag and _mr_tag not in tags:
                tags.append(_mr_tag)

        # 6. Heavy AD enemy -> Armor defensive-offensive (exclude ranged marksmen from melee-biased 6333 DD)
        ar_decay = compute_armor_ehp_decay_factor(
            owned_armor_count, profile=profile, survival_emergency=survival_emergency
        )
        ar_def_scale = (eff_def_scale if (profile == "TANK" and iid != "6333") else def_scale) * ar_decay
        if (
            ar_def_scale > 0.0
            and (
                threat.enemy_ad_ratio >= 0.65
                or (
                    threat.top_threat_type == "AD"
                    and threat.top_threat_name
                    and (threat.enemy_ap_ratio < 0.65 or (owned_mr_count >= 2 and owned_armor_count == 0))
                )
            )
            and (iid in ARMOR_DEFENSE_ITEMS)
            and not (is_ranged_marksman and iid == "6333")
        ):
            _is_heavy_ad = threat.enemy_ad_ratio >= 0.65
            _ar_base = (4.0 if _is_heavy_ad else 2.2) * ar_def_scale
            score += _ar_base
            _ar_emg = 0.0
            if survival_emergency:
                _ar_emg = 1.5 * ar_def_scale
                score += _ar_emg
            if collect_breakdown:
                armor_def_delta = _ar_base + _ar_emg
            reasons.append(
                f"敌方实际AD出装占比{int(threat.enemy_ad_ratio * 100)}%，补护甲保命"
                if _is_heavy_ad
                else f"针对敌方AD威胁{threat.top_threat_name}，补护甲保命"
            )
            tags.append("防AD")

        # 7. Hard CC -> QSS / Spellshield / Bruiser Sterak's tenacity
        if (
            def_scale > 0.0
            and threat.enemy_cc_score >= 2.2
            and (iid in QSS_CC_ITEMS or (is_melee_ad_bruiser and iid == "3053"))
        ):
            _cc_add = (2.8 if iid == "3053" else 3.2) * def_scale
            score += _cc_add
            if collect_breakdown:
                cc_def_delta = _cc_add
            reasons.append("敌方硬控开团多，补血手韧性护盾抗控" if iid == "3053" else "敌方硬控开团多，补解控/法术护盾")
            tags.append("解控保命")

        # 7b. Ally-aware tank utility synergy & tempo power-spike curve
        tank_util_delta = 0.0
        tempo_curve_delta = 0.0
        _tu_bonus = tank_util_bonuses.get(iid)
        if _tu_bonus is not None and _tu_bonus[0] > 0.0:
            score += _tu_bonus[0]
            tank_util_delta = _tu_bonus[0]
            if _tu_bonus[2] and _tu_bonus[2] not in reasons:
                reasons.append(_tu_bonus[2])
            if _tu_bonus[3] and _tu_bonus[3] not in tags:
                tags.append(_tu_bonus[3])

        _tempo_delta, _tempo_reason = compute_tempo_curve_adjustment(
            item_id=iid,
            profile=profile,
            hero_id=hid,
            owned_complete_count=owned_complete_count,
            tempo_pressure=quant_ctx.tempo_pressure,
            has_1152_quest=has_unowned_1152_quest,
            selected_augments=selected_augments,
            invested_credit=eff_invested_credit,
            has_tank_util_bonus=tank_util_delta > 0.0,
            is_ranged_marksman=is_ranged_marksman,
            warmog_cod_active=warmog_cod.active,
        )
        if _tempo_delta != 0.0:
            score += _tempo_delta
            tempo_curve_delta = _tempo_delta
            if _tempo_reason and _tempo_reason not in reasons:
                reasons.append(_tempo_reason)

        curve_res = compute_midlate_curve_adjustment(
            item_id=iid,
            profile=profile,
            is_non_crit_melee_ad=is_non_crit_melee_ad,
            is_ranged_marksman=is_ranged_marksman,
            owned_complete_count=owned_complete_count,
            game_time=game_time,
            owned_norm_set=frozenset(owned_norm_set),
            enemy_ad_ratio=threat.enemy_ad_ratio,
            enemy_ap_ratio=threat.enemy_ap_ratio,
            enemy_armor_score=threat.enemy_armor_score,
            enemy_mr_score=threat.enemy_mr_score,
            enemy_heal_score=threat.enemy_heal_score,
            enemy_dd_count=threat.enemy_deaths_dance_count,
            has_high_armor_tank=has_high_armor_tank,
            has_mr_stack=has_mr_stack,
            has_ad_top_threat=has_ad_top_threat,
            has_unowned_fun_special_core=has_unowned_fun_special_core,
            survival_emergency=survival_emergency,
            warmog_cod_active=warmog_cod.active,
            gw_override=eff_gw_override,
            ally_has_active_gw=eff_ally_active_gw,
            gw_pos_delta=float(gw_res.pos_delta) if gw_res is not None else 0.0,
            gw_pen_delta=float(gw_res.pen_delta) if gw_res is not None else 0.0,
            hit_3036_ally_gw_bonus=hit_3036_ally_gw_bonus,
            allows_ad_on_ap=allows_ad_on_ap,
            allows_ap_on_ad=allows_ap_on_ad,
            enemy_tank_count=threat.enemy_tank_count,
        )
        if curve_res.delta != 0.0:
            score += curve_res.delta
            curve_cal_delta = curve_res.delta
            if curve_res.reason and curve_res.reason not in reasons:
                reasons.append(curve_res.reason)
            if curve_res.tag and curve_res.tag not in tags:
                tags.append(curve_res.tag)

        if not reasons:
            if raw_wr is not None and games >= 200:
                reasons.append(f"英雄常规高胜率成装 ({raw_wr * 100:.1f}%)")
            else:
                reasons.append("版本常规核心路线")

        price = info.gold
        affordable = bool(price > 0 and my_gold >= price)
        gold_needed = max(0, int(price - my_gold)) if price > 0 else 0
        final_score = round(score, 2)

        if collect_breakdown:
            breakdown = {
                "base_winrate": round(base_score, 3),
                "adoption_bonus": round(adoption_delta, 3),
                "plan_continuity": round(plan_delta, 3),
                "component_bonus": round(comp_delta, 3),
                "core_progression": round(core_delta, 3),
                "hero_signature": round(sig_pos_delta, 3),
                "destiny_synergy": round(destiny_delta, 3),
                "augment_synergy": round(aug_syn_pos_delta, 3),
                "augment_item_cond": round(aug_cond_delta, 3),
                "tank_shred": round(tank_shred_delta, 3),
                "magic_pen": round(magic_pen_delta, 3),
                "antiheal": round(antiheal_pos_delta, 3),
                "shield_cut": round(shield_cut_delta, 3),
                "mr_defense": round(mr_def_delta, 3),
                "armor_defense": round(armor_def_delta, 3),
                "cc_defense": round(cc_def_delta, 3),
                "penalties": round(penalty_delta, 3),
                "heartsteel_comp": round(hs_comp_pos_delta, 3),
                "tank_utility": round(tank_util_delta, 3),
                "tempo_curve": round(tempo_curve_delta, 3),
                "curve_calibration": round(curve_cal_delta, 3),
                "def_scale": round(def_scale, 3),
                "matchup_counter": round(
                    tank_shred_delta
                    + magic_pen_delta
                    + antiheal_pos_delta
                    + antiheal_pen_delta
                    + shield_cut_delta
                    + mr_def_delta
                    + armor_def_delta
                    + cc_def_delta
                    + hs_comp_pos_delta,
                    3,
                ),
                "final_score": final_score,
            }
            scored.append(
                DynamicItemRec(
                    item_id=iid,
                    name=info.name,
                    price=price,
                    affordable=affordable,
                    gold_needed=gold_needed,
                    score=final_score,
                    win_rate=raw_wr,
                    games=games,
                    reasons=tuple(reasons[:2]),
                    tags=tuple(dict.fromkeys(tags)),
                    score_breakdown=breakdown,
                )
            )
        else:
            scored.append(
                DynamicItemRec(
                    item_id=iid,
                    name=info.name,
                    price=price,
                    affordable=affordable,
                    gold_needed=gold_needed,
                    score=final_score,
                    win_rate=raw_wr,
                    games=games,
                    reasons=tuple(reasons[:2]),
                    tags=tuple(dict.fromkeys(tags)),
                )
            )

    scored.sort(key=lambda r: (r.score, r.games), reverse=True)
    from hex_helper.scoring.threat_analyzer import GW_COMPONENT_FOR_COMPLETE

    gw_components = set(GW_COMPONENT_FOR_COMPLETE.values())
    owned_norm_gw = {
        normalize_item_id(x) for x in my_items if normalize_item_id(x) in OFFENSIVE_GW_ITEMS
    }
    owned_complete_offensive_gw = owned_norm_gw - gw_components
    deduped_top: list[DynamicItemRec] = []
    seen_offensive_gw = bool(owned_complete_offensive_gw)
    for rec in scored:
        rnid = normalize_item_id(rec.item_id)
        if rnid in OFFENSIVE_GW_ITEMS:
            if owned_complete_offensive_gw:
                continue
            if rnid in gw_components and owned_norm_gw:
                continue
            expected_comp = GW_COMPONENT_FOR_COMPLETE.get(rnid)
            if owned_norm_gw and expected_comp and expected_comp not in owned_norm_gw:
                continue
            if seen_offensive_gw:
                continue
            seen_offensive_gw = True
        deduped_top.append(rec)
        if len(deduped_top) >= limit:
            break
    return threat, deduped_top


def _owned_component_credit(
    store: DataStore,
    item_id: str,
    owned_pool: list[str],
) -> tuple[int, list[str], list[str]]:
    """Compute (credit_gold, missing_direct_components, remaining_unmatched_owned_pool)."""
    info = store.get_item_info(item_id)
    pool = [normalize_item_id(x) for x in owned_pool]
    if not info.components:
        return 0, [], pool
    credit = 0
    missing: list[str] = []
    for comp in info.components:
        nc = normalize_item_id(comp)
        if nc in pool:
            pool.remove(nc)
            credit += store.get_item_info(nc).gold
        else:
            # Check one level deeper (e.g., owns Amplifying Tome inside Seeker's Armguard)
            sub_info = store.get_item_info(nc)
            sub_credit = 0
            for sub in sub_info.components:
                ns = normalize_item_id(sub)
                if ns in pool:
                    pool.remove(ns)
                    sub_credit += store.get_item_info(ns).gold
            credit += sub_credit
            missing.append(nc)
    return credit, missing, pool


def _full_slot_buy_now_hint(inv: InventoryStatus, item_name: str) -> str:
    if inv.is_full_build:
        return f"已满神装，优先磕合剂或按需换装，无需腾位出【{item_name}】"
    if inv.components:
        return f"格子已满且无本件散件，先合已有散件成装或腾位再出【{item_name}】"
    return f"格子已满，先腾出装备栏位再出【{item_name}】"


def compute_item_buy_now(
    store: DataStore,
    item_id: str,
    my_items: tuple[str, ...] | list[str],
    my_gold: float,
) -> tuple[int, bool, int, str]:
    """Compute (effective_cost, affordable_now, gold_gap, buy_now_hint) for a specific target item."""
    info = store.get_item_info(item_id)
    credit, missing_comps, _ = _owned_component_credit(store, item_id, list(my_items))
    effective_cost = max(0, info.gold - credit) if info.gold > 0 else 0
    affordable_now = bool(effective_cost > 0 and my_gold >= effective_cost)
    gold_gap = max(0, int(effective_cost - my_gold)) if effective_cost > 0 else 0

    inv_for_boots = analyze_inventory_slots(store, my_items)
    free_slots = max(0, 6 - inv_for_boots.occupied_slots)
    rem_free_slots = free_slots
    suppress_late_boots = len(inv_for_boots.complete_items) >= 4
    owns_basic_boots = item_is_owned("1001", my_items) and not suppress_late_boots
    norm_target = normalize_item_id(item_id)
    is_boot_upgrade = "Boots" in info.tags or norm_target in ("3020", "3006", "3047", "3111", "3158", "3009")

    if free_slots <= 0 and credit <= 0 and info.category != "consumable":
        return (
            effective_cost,
            False,
            gold_gap,
            _full_slot_buy_now_hint(inv_for_boots, info.name),
        )

    if affordable_now:
        return (
            effective_cost,
            True,
            0,
            f"直接合成【{info.name}】({effective_cost}G)",
        )

    picks: list[tuple[str, int]] = []
    budget = int(my_gold)
    # Remove any already-owned direct components from pool so only subcomponents remain
    rem_pool = [normalize_item_id(x) for x in my_items]
    for comp in info.components:
        nc = normalize_item_id(comp)
        if nc in rem_pool:
            rem_pool.remove(nc)

    ordered = sorted(missing_comps, key=lambda c: store.get_item_info(c).gold, reverse=True)
    for cid in ordered:
        cinfo = store.get_item_info(cid)
        sub_credit, sub_missing, pool_after_cid = _owned_component_credit(store, cid, rem_pool)
        consumed_cid = len(rem_pool) - len(pool_after_cid)
        net_slots_cid = 1 - consumed_cid
        c_eff = max(0, cinfo.gold - sub_credit)
        if 0 < c_eff <= budget and net_slots_cid <= rem_free_slots:
            picks.append((cinfo.name, c_eff))
            budget -= c_eff
            rem_free_slots -= net_slots_cid
            rem_pool = pool_after_cid
        elif sub_missing:
            sub_pool = list(rem_pool)
            for c_child in cinfo.components:
                nc_child = normalize_item_id(c_child)
                if nc_child in sub_pool:
                    sub_pool.remove(nc_child)
            for sub_id in sorted(sub_missing, key=lambda s: store.get_item_info(s).gold, reverse=True):
                sinfo = store.get_item_info(sub_id)
                g_credit, _, pool_after_sub = _owned_component_credit(store, sub_id, sub_pool)
                consumed_sub = len(sub_pool) - len(pool_after_sub)
                net_slots_sub = 1 - consumed_sub
                s_eff = max(0, sinfo.gold - g_credit)
                if 0 < s_eff <= budget and net_slots_sub <= rem_free_slots:
                    picks.append((sinfo.name, s_eff))
                    budget -= s_eff
                    rem_free_slots -= net_slots_sub
                    consumed_items = list(sub_pool)
                    for kept_item in pool_after_sub:
                        if kept_item in consumed_items:
                            consumed_items.remove(kept_item)
                    for used_item in consumed_items:
                        if used_item in rem_pool:
                            rem_pool.remove(used_item)
                    sub_pool = pool_after_sub

    if picks:
        parts = " + ".join(f"{nm}({g}G)" for nm, g in picks[:2])
        extra = " 或升二级鞋(800G)" if (owns_basic_boots and my_gold >= 800 and not is_boot_upgrade) else ""
        hint = f"先买：{parts}{extra}"
    elif owns_basic_boots and my_gold >= 800 and not is_boot_upgrade:
        hint = f"先升二级鞋(800G)，再攒【{info.name}】"
    elif free_slots <= 0 and info.category != "consumable":
        if credit <= 0:
            hint = _full_slot_buy_now_hint(inv_for_boots, info.name)
        else:
            hint = f"格子已满，差 {gold_gap}G 直出【{info.name}】"
    elif ordered:
        cheapest = min((store.get_item_info(c) for c in ordered), key=lambda x: x.gold if x.gold > 0 else 99999)
        diff = max(0, cheapest.gold - int(my_gold))
        hint = f"差 {diff}G 买 {cheapest.name}({cheapest.gold}G)"
    else:
        hint = f"差 {gold_gap}G 直合【{info.name}】"

    return effective_cost, False, gold_gap, hint


_BOOTS_FALLBACK_NAMES: dict[str, str] = {
    "3111": "水银之靴",
    "3047": "铁板靴",
    "3020": "法师之靴",
    "3006": "狂战士胫甲",
    "3158": "明朗之靴",
    "3009": "轻灵之靴",
}


def _boot_display_name(store: DataStore, boot_id: str) -> str:
    info = store.get_item_info(boot_id)
    if info.name and not info.name.startswith("装备#"):
        return info.name
    return _BOOTS_FALLBACK_NAMES.get(boot_id, "二级鞋")


def recommend_counter_boots(
    store: DataStore,
    hero_id: str | int,
    my_items: tuple[str, ...] | list[str],
    selected_augments: tuple[str, ...] | list[str],
    threat: MatchupThreatProfile | None,
    *,
    data_band_mode: str = "all",
    preferred_profile: str = "",
) -> tuple[str, str, str]:
    """Recommend situational Tier-2 boots `(item_id, name, short_reason)` when not yet owned."""
    if str(hero_id or "").strip() == "350":
        return "", "", ""
    band_mode = _normalize_band_mode(data_band_mode)
    profile = _infer_hero_profile(
        store,
        str(hero_id),
        my_items,
        selected_augments,
        data_band_mode=band_mode,
        preferred_profile=preferred_profile,
    )
    inv = analyze_inventory_slots(store, my_items, profile=profile)
    if inv.tier2_boots_id or inv.is_six_complete or len(inv.complete_items) >= 4:
        return "", "", ""

    cc = threat.enemy_cc_score if threat else 0.0
    ad_r = threat.enemy_ad_ratio if threat else 0.5
    ap_r = threat.enemy_ap_ratio if threat else 0.5
    mr_s = threat.enemy_mr_score if threat else 0.0
    snowballs = threat.enemy_snowball_count if threat else 0
    top_type = threat.top_threat_type if threat else "MIXED"

    # 1. Hard CC or heavy AP against melee/tank -> Mercury's Treads (3111)
    if cc >= 2.2:
        reason = "敌强控/多AP" if ap_r >= 0.55 else "敌强控减控"
        return "3111", _boot_display_name(store, "3111"), reason
    if profile == "TANK" and (ap_r >= 0.58 or (ap_r >= 0.48 and cc >= 1.2)):
        return "3111", _boot_display_name(store, "3111"), "敌重AP/抗控"

    # 2. Heavy AD / physical dive threat -> Plated Steelcaps (3047)
    if ad_r >= 0.65 and (profile == "TANK" or ad_r >= 0.72 or snowballs >= 2 or top_type == "AD"):
        reason = "敌重AD/强开" if snowballs >= 2 else "敌重AD减普攻"
        return "3047", _boot_display_name(store, "3047"), reason

    # 3. Profile offensive / tempo boots
    if profile == "SUPPORT":
        return "3158", _boot_display_name(store, "3158"), "减CD高频盾奶"

    if profile == "AP":
        if mr_s >= 2.2:
            return "3158", _boot_display_name(store, "3158"), "敌高魔抗转CD"
        return "3020", _boot_display_name(store, "3020"), "法穿打脆皮"

    _CASTER_CRIT_AD_HERO_IDS = frozenset({"901", "236", "41", "21", "202"})
    if str(hero_id or "").strip() in _CASTER_CRIT_AD_HERO_IDS and profile in ("AD", "HYBRID"):
        if ap_r >= 0.65 or cc >= 1.5:
            return "3111", _boot_display_name(store, "3111"), "敌重AP/抗控"
        return "3158", _boot_display_name(store, "3158"), "技能暴击减CD"

    if profile == "HYBRID":
        if mr_s >= 2.2:
            return "3158", _boot_display_name(store, "3158"), "敌高魔抗转CD"
        return "3006", _boot_display_name(store, "3006"), "双修攻速输出"

    if profile == "AD":
        # Inspect hero's top core builds to distinguish AS/Crit carries vs Caster AD
        as_weight = 0.0
        for cb in _store_get_core_builds(store, str(hero_id), band_mode)[:2]:
            for cid in cb.items:
                st = store.get_item_info(cid).stats
                as_weight += float(st.get("PercentAttackSpeedMod", 0.0)) * 2.0
                as_weight += float(st.get("FlatCritChanceMod", 0.0)) * 1.2
        if as_weight >= 0.45:
            return "3006", _boot_display_name(store, "3006"), "攻速拉满输出"
        return "3158", _boot_display_name(store, "3158"), "CD高频施法"

    # Tank default when balanced enemy comp
    if ap_r >= 0.52 or cc >= 1.2:
        return "3111", _boot_display_name(store, "3111"), "韧性抗魔抗"
    return "3047", _boot_display_name(store, "3047"), "护甲减普攻"


def compute_aram_opening_buy_hint(
    store: DataStore,
    profile: str,
    target_item_id: str,
    my_items: tuple[str, ...] | list[str],
    my_gold: float,
    game_time: float,
    *,
    hero_id: str | int = "",
) -> str:
    """Generate a tailored 1400G ARAM fountain opening buy suggestion at match start (0 items, <95s)."""
    inv = analyze_inventory_slots(store, my_items, profile=profile)
    if inv.occupied_slots > 0 or len(inv.complete_items) > 0:
        return ""
    if my_gold < 950.0 or my_gold > 1550.0:
        return ""
    if game_time > 95.0:
        return ""

    hid = str(hero_id or "").strip()
    budget = int(my_gold)
    tinfo = store.get_item_info(target_item_id)
    if not tinfo.components and not tinfo.stats:
        norm_tid = normalize_item_id(target_item_id)
        if norm_tid and norm_tid != str(target_item_id):
            tinfo = store.get_item_info(norm_tid)
    t_tags = set(tinfo.tags or ())
    t_stats = tinfo.stats or {}
    t_crit_mod = float(t_stats.get("FlatCritChanceMod", 0.0) or 0.0)
    t_comp_norms = {normalize_item_id(c) for c in tinfo.components if c}

    is_non_crit_ad_fighter = bool(
        profile == "AD"
        and (
            hid in _MELEE_AD_BRUISER_HERO_IDS
            or (
                hid
                and hid not in (_RANGED_MARKSMAN_HERO_IDS | DOUBLE_CRIT_HERO_IDS | _CRIT_MELEE_AD_HERO_IDS | _NON_MARKSMAN_RANGED_HERO_IDS)
                and t_crit_mod <= 0.0
            )
        )
    )
    is_blade_ad = is_non_crit_ad_fighter or (
        profile == "AD"
        and t_crit_mod <= 0.0
        and (
            ("ArmorPenetration" in t_tags and hid not in (_RANGED_MARKSMAN_HERO_IDS - _SKILL_AD_RANGED_HERO_IDS))
            or ("AbilityHaste" in t_tags and hid not in _RANGED_MARKSMAN_HERO_IDS)
        )
    )
    ad_guardian = (
        ("3177", "守护者之刃", "长剑", 350)
        if is_blade_ad
        else ("3184", "守护者战锤", "长剑", 350)
    )
    guardian_map = {
        "AP": ("3112", "守护者法球", "增幅典籍", 400),
        "AD": ad_guardian,
        "TANK": ("2051", "守护者号角", "红水晶", 400),
        "SUPPORT": ("3112", "守护者法球", "仙女护符", 200),
        "HYBRID": ("3112", "守护者法球", "增幅典籍", 400),
    }
    g_id, g_fallback, g_sub, g_sub_cost = guardian_map.get(profile, ("3112", "守护者法球", "草鞋", 300))
    g_info = store.get_item_info(g_id)
    g_name = g_info.name if (g_info.name and not g_info.name.startswith("装备#")) else g_fallback

    # Inspect flagship component of the hero's 1st core item (e.g., Lost Chapter 1200G, Sheen 900G, Dirk 1000G, Bami 900G)
    best_comp: tuple[str, int] | None = None
    for cid in tinfo.components:
        cinfo = store.get_item_info(cid)
        if 850 <= cinfo.gold <= budget and (best_comp is None or cinfo.gold > best_comp[1]):
            best_comp = (cinfo.name, cinfo.gold)

    if profile == "TANK":
        # On ARAM tanks, Guardian's Horn (950G) is statistically broken early unless rushing a 900G core component
        if budget >= 1350:
            return f"开局1400G：{g_name}(950G)+红水晶(400G)，或直接买{best_comp[0]}({best_comp[1]}G)" if best_comp else f"开局1400G：{g_name}(950G)+红水晶(400G)"
        return f"开局出门：{g_name}(950G)+草鞋(300G)"

    if profile == "AD":
        guardian_primary = bool(is_blade_ad)
    elif profile in ("AP", "HYBRID"):
        has_chapter_or_mirror = bool(t_comp_norms & _OPENING_MAGE_CHAPTER_OR_MIRROR_IDS)
        guardian_primary = (not has_chapter_or_mirror) and (
            hid in _MELEE_AP_SKIRMISH_HERO_IDS or best_comp is None
        )
    else:
        guardian_primary = False

    if guardian_primary:
        if "3070" in t_comp_norms and budget >= 1350:
            main_part = f"开局1400G：{g_name}(950G)+女神之泪(400G)"
        elif budget >= 950 + g_sub_cost:
            main_part = f"开局1400G：{g_name}(950G)+{g_sub}({g_sub_cost}G)"
        elif budget >= 1250:
            main_part = f"开局出门：{g_name}(950G)+草鞋(300G)"
        else:
            main_part = f"开局出门：{g_name}(950G)"
        if best_comp is not None:
            return f"{main_part} · 或{best_comp[0]}({best_comp[1]}G)"
        return main_part

    if best_comp is not None:
        cname, cgold = best_comp
        rem = budget - cgold
        if rem >= g_sub_cost:
            return f"开局1400G：{cname}({cgold}G)+{g_sub}({g_sub_cost}G) · 或{g_name}(950G)+草鞋"
        if rem >= 300:
            return f"开局1400G：{cname}({cgold}G)+草鞋(300G) · 或{g_name}(950G)+散件"
        return f"开局1400G：{cname}({cgold}G)+药水，或{g_name}(950G)+草鞋"

    if budget >= 950 + g_sub_cost:
        return f"开局1400G：{g_name}(950G)+{g_sub}({g_sub_cost}G)"
    if budget >= 1250:
        return f"开局出门：{g_name}(950G)+草鞋(300G)"
    return f"开局出门：{g_name}(950G)"


def evaluate_full_build_swap(
    store: DataStore,
    hero_id: str | int,
    my_items: tuple[str, ...] | list[str],
    my_gold: float,
    dynamic_recs: Sequence[DynamicItemRec] = (),
    *,
    threat: MatchupThreatProfile | None = None,
    selected_augments: tuple[str, ...] | list[str] = (),
    profile: str = "AP",
    data_band_mode: str = "all",
) -> FullBuildSwapAnalysis:
    """Evaluate 6-slot full-build protected cores, replaceable slots, and urgent enemy-counter swaps."""
    band_mode = _normalize_band_mode(data_band_mode)
    prof = (profile or "").strip().upper() or _infer_hero_profile(
        store,
        str(hero_id),
        my_items,
        selected_augments,
        data_band_mode=band_mode,
    )
    inv = analyze_inventory_slots(store, my_items, profile=prof)
    if not inv.is_full_build:
        return FullBuildSwapAnalysis(is_full_build=False)

    fb_mode = "six_complete" if inv.is_six_complete else "five_plus_boots"
    hid = str(hero_id or "").strip()
    sel_aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
    aug_forbidden_ids = get_augment_forbidden_item_ids(
        store, selected_augments, hid or None, band_mode=band_mode, profile=prof
    )

    raw_stripped_by_norm: dict[str, list[str]] = {}
    total_armor = 0.0
    total_mr = 0.0
    for raw in my_items:
        raw_s = str(raw).strip()
        if not raw_s:
            continue
        nid = normalize_item_id(raw_s)
        stripped = _strip_mode_prefix_only(raw_s)
        if nid and stripped:
            raw_stripped_by_norm.setdefault(nid, []).append(stripped)
        st_i = store.get_item_info(nid).stats or {}
        total_armor += float(st_i.get("FlatArmorMod", 0.0) or 0.0)
        total_mr += float(st_i.get("FlatSpellBlockMod", 0.0) or 0.0)

    active_specials = _filter_crit_guarded_1204_specials(
        store,
        hid or None,
        my_items,
        _resolve_special_builds_for_hero(
            store, selected_augments, hid or None, band_mode=band_mode, profile=prof
        ),
    )
    armor_shock_core_ids = {
        normalize_item_id(x)
        for sp in active_specials
        if sp.augment_id == "3049"
        for x in sp.core_items
        if normalize_item_id(x)
    }

    raw_item_recs = _store_get_hero_item_recs(store, hid, band_mode) if hid else {}
    tear_merged = bool(getattr(store, "tear_pairs_merged", False))
    item_recs: dict[str, ItemRecStat] = {}
    for raw_k, rec in raw_item_recs.items():
        if tear_merged and raw_k in ("3040", "3042", "3121", "2530"):
            base_k = normalize_item_id(raw_k)
            if base_k in raw_item_recs:
                continue
        nk = normalize_item_id(raw_k)
        prev = item_recs.get(nk)
        if prev is None:
            item_recs[nk] = ItemRecStat(
                item_id=nk,
                games=rec.games,
                wins=rec.wins,
                win_rate=rec.win_rate,
                low_sample=rec.low_sample,
            )
        else:
            tot_g = prev.games + rec.games
            tot_w = prev.wins + rec.wins
            item_recs[nk] = ItemRecStat(
                item_id=nk,
                games=tot_g,
                wins=tot_w,
                win_rate=(tot_w / tot_g) if tot_g > 0 else 0.0,
                low_sample=prev.low_sample and rec.low_sample,
            )

    hero = _store_get_hero(store, hid, band_mode) if hid else None
    hero_equip_wr = hero.win_rate if hero is not None else 0.50
    _eq_wr_fn = getattr(store, "get_equipment_rec_hero_win_rate", None)
    if hid and callable(_eq_wr_fn):
        try:
            _eq_wr = _eq_wr_fn(hid, band_mode=band_mode)
            if isinstance(_eq_wr, (int, float)) and not isinstance(_eq_wr, bool) and 0.05 <= float(_eq_wr) <= 0.95:
                hero_equip_wr = float(_eq_wr)
        except Exception:
            pass
    max_item_games = max((r.games for r in item_recs.values()), default=0)
    top2_hero_core_ids: set[str] = set()
    if hero is not None and (hero.games >= 500 or (hero.games >= 60 and len(item_recs) >= 10)) and max_item_games > 0:
        for rec in sorted(item_recs.values(), key=lambda r: r.games, reverse=True):
            rnid = normalize_item_id(rec.item_id)
            if not rnid or rnid in _STARTER_GUARDIAN_IDS:
                continue
            rinfo = store.get_item_info(rnid)
            if rinfo.gold < 1800 or (rinfo.category != "complete_equipment" and rinfo.gold < 2200):
                continue
            if _is_item_off_active_profile(store, rnid, prof):
                continue
            pick_share = rec.games / max_item_games
            wr_delta = rec.win_rate - hero_equip_wr
            if pick_share >= 0.35 and wr_delta >= -0.01:
                top2_hero_core_ids.add(rnid)
                if len(top2_hero_core_ids) >= 2:
                    break

    owned_gw = [
        x
        for x in inv.complete_items
        if x in GRIEVOUS_WOUNDS_ITEMS or store.get_item_info(x).has_grievous
    ]
    owned_sb = [
        x
        for x in inv.complete_items
        if x == "6695" or store.get_item_info(x).has_shield_break
    ]
    owned_apen = [x for x in inv.complete_items if x in ARMOR_PEN_ITEMS]
    owned_mpen = [x for x in inv.complete_items if x in MAGIC_PEN_ITEMS]
    owned_sheen = [x for x in inv.complete_items if x in _SHEEN_CORE_IDS]

    protected_items: list[tuple[str, str, str]] = []
    replaceable_ranked: list[tuple[tuple[int, float, float, int], tuple[str, str, str]]] = []

    for cid in inv.complete_items:
        raw_cands = raw_stripped_by_norm.get(cid, ())
        disp_id = next((rc for rc in raw_cands if rc in store.static.items), cid)
        info = store.get_item_info(disp_id)
        if (not info.name or info.name.startswith("装备#")) and disp_id != cid:
            info = store.get_item_info(cid)
        st = info.stats or {}
        item_name = info.name or cid

        is_aug_forbidden = cid in aug_forbidden_ids or normalize_item_id(cid) in aug_forbidden_ids
        protect_reason = ""
        if not is_aug_forbidden:
            # 1. Special augment cores / stat-scaling cores
            if "3049" in sel_aug_set and (
                cid in armor_shock_core_ids or float(st.get("FlatArmorMod", 0.0) or 0.0) >= 40.0
            ):
                protect_reason = "装甲冲击高护甲核心"
            elif "1996" in sel_aug_set and len(owned_sheen) == 1 and cid == owned_sheen[0]:
                protect_reason = "升级耀光唯一咒刃核心"
            elif bool(sel_aug_set & {"1152", "1041", "1192"}) and (
                cid in ("3084", "3083") or float(st.get("FlatHPPoolMod", 0.0) or 0.0) >= 500.0
            ):
                protect_reason = "海克斯核心绑定"
            else:
                for sp in active_specials:
                    if sp.augment_id == "1996" and len(owned_sheen) != 1:
                        continue
                    bound_items = (*sp.force_items, *(sp.core_items[:3] if sp.transformative else ()))
                    sp_core_ids = {normalize_item_id(x) for x in bound_items}
                    if cid in sp_core_ids:
                        protect_reason = "海克斯核心绑定"
                        break

            # 2. Stacked Tear upgrades (3040/3042/3121/2530) or Heartsteel (3084)
            if not protect_reason and (
                cid == "3084" or any(rs in _TEAR_STACKED_IDS for rs in raw_cands)
            ):
                protect_reason = "满层成长核心"

            # 3. Sole counter item answering live threat
            if not protect_reason and threat is not None:
                if threat.enemy_heal_score >= 2.2 and len(owned_gw) == 1 and cid == owned_gw[0]:
                    protect_reason = "唯一重伤对策装"
                elif threat.enemy_shield_score >= 2.0 and len(owned_sb) == 1 and cid == owned_sb[0]:
                    protect_reason = "唯一破盾对策装"
                elif (
                    (threat.enemy_tank_count >= 2 or threat.enemy_armor_score >= 2.2)
                    and len(owned_apen) == 1
                    and cid == owned_apen[0]
                ):
                    protect_reason = "唯一穿甲打坦装"
                elif (
                    (threat.enemy_mr_builder_count >= 2 or threat.enemy_mr_score >= 2.2)
                    and len(owned_mpen) == 1
                    and cid == owned_mpen[0]
                ):
                    protect_reason = "唯一法穿对策装"

            # 4. Hero's top-2 highest pick-share complete items matching profile
            if not protect_reason and cid in top2_hero_core_ids:
                protect_reason = "英雄高胜主核"

        if protect_reason:
            protected_items.append((cid, item_name, protect_reason))
            continue

        rec = item_recs.get(cid)
        pick_share = (rec.games / max_item_games) if (rec and max_item_games > 0) else 0.0
        wr_delta = (rec.win_rate - hero_equip_wr) if (rec and hero is not None) else 0.0
        if is_aug_forbidden:
            tier = -1
            weak_reason = "海克斯禁用R·废装优先替换"
        elif cid in _STARTER_GUARDIAN_IDS or (0 < info.gold < 1800):
            tier = 0
            weak_reason = "前期守护者过渡装"
        elif _is_item_off_active_profile(store, cid, prof):
            tier = 1
            weak_reason = "偏离当前流派定位"
        elif (
            total_armor < 25.0
            and total_mr < 25.0
            and float(st.get("FlatArmorMod", 0.0) or 0.0) <= 0.0
            and float(st.get("FlatSpellBlockMod", 0.0) or 0.0) <= 0.0
        ):
            tier = 2
            weak_reason = "纯输出溢槽且自身0双抗"
        else:
            tier = 3
            weak_reason = "非核心可替换槽位"
        replaceable_ranked.append(((tier, pick_share, wr_delta, int(info.gold)), (cid, item_name, weak_reason)))

    replaceable_ranked.sort(key=lambda row: row[0])
    replaceable_list: list[tuple[str, str, str]] = []
    if fb_mode == "five_plus_boots" and inv.tier2_boots_id:
        boots_disp = inv.tier2_boots_name or _boot_display_name(store, inv.tier2_boots_id)
        replaceable_list.append((inv.tier2_boots_id, boots_disp, "五件+二鞋可腾格出第6大件"))
    replaceable_list.extend(entry for _, entry in replaceable_ranked)

    # Urgent Counter Gaps (ONLY when threat is not None)
    raw_gaps: list[tuple[int, str, str, str, tuple[str, ...]]] = []
    if threat is not None:
        player_owns_gw = any(
            normalize_item_id(x) in GRIEVOUS_WOUNDS_ITEMS
            or store.get_item_info(normalize_item_id(x)).has_grievous
            for x in my_items
        )
        eff_ally_active_gw = bool(
            getattr(threat, "ally_has_active_grievous", False)
            or (threat.ally_has_grievous and not getattr(threat, "ally_only_passive_grievous", False))
        )
        gw_mode = normalize_gw_override(getattr(threat, "gw_override", "auto"))
        if gw_mode != "suppress" and not player_owns_gw and (
            gw_mode == "force" or (threat.enemy_heal_score >= 2.4 and not eff_ally_active_gw)
        ):
            gw_urg = "critical" if (gw_mode == "force" or threat.enemy_heal_score >= 2.8) else "high"
            gw_cands = ("3033", "6609") if prof == "AD" else (("3075",) if prof == "TANK" else ("3165",))
            gw_desc = (
                "已标记急需重伤且自身0重伤"
                if gw_mode == "force" and threat.enemy_heal_score < 2.4
                else f"敌方高回复(评分{threat.enemy_heal_score:.1f})且我方缺主动重伤"
            )
            raw_gaps.append((0, "anti_heal", gw_urg, gw_desc, gw_cands))

        if (
            threat.enemy_shield_score >= 2.4
            and not threat.ally_has_shield_break
            and prof == "AD"
            and not item_is_owned("6695", my_items)
        ):
            raw_gaps.append((1, "anti_shield", "high", f"敌方厚护盾(评分{threat.enemy_shield_score:.1f})且我方缺破盾", ("6695",)))

        if (
            prof == "AD"
            and (threat.enemy_armor_score >= 2.4 or threat.enemy_tank_count >= 2)
            and not any(normalize_item_id(x) in ARMOR_PEN_ITEMS for x in my_items)
        ):
            raw_gaps.append((2, "armor_pen", "high", f"敌方高甲多坦(坦数{threat.enemy_tank_count})且自身缺穿甲", ("3036", "3033", "3071")))

        if (
            prof in ("AP", "HYBRID")
            and (threat.enemy_mr_score >= 2.2 or threat.enemy_mr_builder_count >= 2)
            and not any(normalize_item_id(x) in MAGIC_PEN_ITEMS for x in my_items)
        ):
            raw_gaps.append((3, "magic_pen", "high", f"敌方堆魔抗({threat.enemy_mr_builder_count}人魔抗)且自身缺法穿", ("3135", "3137")))

        if (
            (threat.enemy_ad_ratio >= 0.65 or (threat.top_threat_type == "AD" and threat.enemy_ad_ratio >= 0.55))
            and total_armor < 25.0
            and prof != "TANK"
            and "3049" not in sel_aug_set
        ):
            ad_cands = ("6333", "3143") if prof in ("AD", "HYBRID") else ("3157",)
            raw_gaps.append((4, "anti_ad_burst", "critical", f"敌方重AD({int(threat.enemy_ad_ratio * 100)}%)且自身0护甲易暴毙", ad_cands))

        if (
            (threat.enemy_ap_ratio >= 0.65 or (threat.top_threat_type == "AP" and threat.enemy_ap_ratio >= 0.55))
            and total_mr < 25.0
            and prof != "TANK"
        ):
            ap_cands = ("3156",) if prof in ("AD", "HYBRID") else ("3102",)
            ap_pct = int(threat.enemy_ap_ratio * 100)
            ap_desc = (
                f"敌方重AP({ap_pct}%)且自身0魔抗易被秒"
                if threat.enemy_ap_ratio >= 0.65
                else f"敌方AP核心({ap_pct}%)且自身0魔抗易被秒"
            )
            raw_gaps.append((5, "anti_ap_burst", "high", ap_desc, ap_cands))

    urg_rank = {"critical": 0, "high": 1, "medium": 2}
    raw_gaps.sort(key=lambda row: (urg_rank.get(row[2], 9), row[0]))
    urgent_counter_gaps = tuple((g_type, g_urg, g_desc) for _, g_type, g_urg, g_desc, _ in raw_gaps)

    recommended_swap: FullBuildSwapCandidate | None = None
    prefer_elixir = True

    if fb_mode == "five_plus_boots" and inv.tier2_boots_id:
        sell_id = inv.tier2_boots_id
        sell_name = inv.tier2_boots_name or _boot_display_name(store, sell_id)
        sell_refund = int(round(inv.tier2_boots_gold * 0.70))
        kept_items = [x for x in my_items if normalize_item_id(x) != sell_id]

        for _, g_type, g_urg, g_desc, cands in raw_gaps:
            for cand_id in cands:
                if (
                    cand_id in aug_forbidden_ids
                    or normalize_item_id(cand_id) in aug_forbidden_ids
                    or not is_valid_plan_item(store, cand_id)
                    or item_is_owned(cand_id, my_items)
                ):
                    continue
                if is_item_mutually_exclusive_with_owned(
                    cand_id, kept_items, selected_augments=selected_augments, store=store
                ):
                    continue
                binfo = store.get_item_info(cand_id)
                bprice = int(binfo.gold)
                if bprice <= 0 or (my_gold + sell_refund) < bprice:
                    continue
                net_needed = max(0, bprice - sell_refund)
                recommended_swap = FullBuildSwapCandidate(
                    sell_item_id=sell_id,
                    sell_item_name=sell_name,
                    sell_refund=sell_refund,
                    buy_item_id=cand_id,
                    buy_item_name=binfo.name,
                    buy_price=bprice,
                    net_gold_needed=net_needed,
                    affordable_now=True,
                    gap_type=g_type,
                    urgency=g_urg,
                    reason=f"卖【{sell_name}】→换【{binfo.name}】：{g_desc}",
                )
                prefer_elixir = False
                break
            if recommended_swap is not None:
                break

        if recommended_swap is None:
            top_complete = next(
                (
                    r
                    for r in dynamic_recs
                    if is_valid_plan_item(store, r.item_id)
                    and normalize_item_id(r.item_id) not in aug_forbidden_ids
                    and canonicalize_item_id(r.item_id) not in aug_forbidden_ids
                    and not item_is_owned(r.item_id, my_items)
                    and not is_item_mutually_exclusive_with_owned(
                        r.item_id, kept_items, selected_augments=selected_augments, store=store
                    )
                    and r.price > 0
                    and (my_gold + sell_refund) >= r.price
                ),
                None,
            )
            if top_complete is not None:
                net_needed = max(0, int(top_complete.price) - sell_refund)
                recommended_swap = FullBuildSwapCandidate(
                    sell_item_id=sell_id,
                    sell_item_name=sell_name,
                    sell_refund=sell_refund,
                    buy_item_id=normalize_item_id(top_complete.item_id),
                    buy_item_name=top_complete.name,
                    buy_price=int(top_complete.price),
                    net_gold_needed=net_needed,
                    affordable_now=True,
                    gap_type="boots_to_6th",
                    urgency="medium",
                    reason=f"卖【{sell_name}】→换【{top_complete.name}】：五件+二鞋资金充足，卖鞋直出第6大件",
                )
    elif fb_mode == "six_complete" and replaceable_list and raw_gaps:
        sell_id, sell_name, _ = replaceable_list[0]
        sell_refund = int(round(store.get_item_info(sell_id).gold * 0.70))
        kept_items = [x for x in my_items if normalize_item_id(x) != sell_id]

        for _, g_type, g_urg, g_desc, cands in raw_gaps:
            for cand_id in cands:
                if (
                    cand_id in aug_forbidden_ids
                    or normalize_item_id(cand_id) in aug_forbidden_ids
                    or not is_valid_plan_item(store, cand_id)
                    or item_is_owned(cand_id, my_items)
                ):
                    continue
                if is_item_mutually_exclusive_with_owned(
                    cand_id, kept_items, selected_augments=selected_augments, store=store
                ):
                    continue
                binfo = store.get_item_info(cand_id)
                bprice = int(binfo.gold)
                if bprice <= 0:
                    continue
                net_needed = max(0, bprice - sell_refund)
                aff_now = bool((my_gold + sell_refund) >= bprice)
                recommended_swap = FullBuildSwapCandidate(
                    sell_item_id=sell_id,
                    sell_item_name=sell_name,
                    sell_refund=sell_refund,
                    buy_item_id=cand_id,
                    buy_item_name=binfo.name,
                    buy_price=bprice,
                    net_gold_needed=net_needed,
                    affordable_now=aff_now,
                    gap_type=g_type,
                    urgency=g_urg,
                    reason=f"卖【{sell_name}】→换【{binfo.name}】：{g_desc}",
                )
                prefer_elixir = False
                break
            if recommended_swap is not None:
                break

    if recommended_swap is not None:
        summary = recommended_swap.reason
    elif not replaceable_list:
        summary = "6格均为核心装且无紧急对策缺口，不建议换装，优先磕合剂"
    else:
        summary = "6格无紧急对策缺口，不建议换装，优先磕合剂"

    return FullBuildSwapAnalysis(
        is_full_build=True,
        full_build_mode=fb_mode,
        protected_items=tuple(protected_items),
        replaceable_items=tuple(replaceable_list),
        urgent_counter_gaps=urgent_counter_gaps,
        recommended_swap=recommended_swap,
        prefer_elixir=prefer_elixir,
        summary=summary,
    )


def build_next_buy_plan(
    store: DataStore,
    hero_id: str | int,
    my_items: tuple[str, ...] | list[str],
    my_gold: float,
    dynamic_recs: list[DynamicItemRec],
    *,
    threat: MatchupThreatProfile | None = None,
    game_time: float = 0.0,
    selected_augments: tuple[str, ...] | list[str] = (),
    data_band_mode: str = "all",
    preferred_profile: str = "",
    gw_override: str = "",
    ally_ap_count: int = 0,
) -> NextBuyPlan | None:
    """Distill ranked recommendations into ONE decisive Next Item (or Elixir when 6-slot full build)."""
    band_mode = _normalize_band_mode(data_band_mode)
    profile = _infer_hero_profile(
        store,
        str(hero_id),
        my_items,
        selected_augments,
        data_band_mode=band_mode,
        preferred_profile=preferred_profile,
    )
    aug_forbidden_ids = get_augment_forbidden_item_ids(
        store, selected_augments, hero_id, band_mode=band_mode, profile=profile
    )
    inv = analyze_inventory_slots(store, my_items, profile=profile)
    if inv.is_full_build:
        swap_analysis = evaluate_full_build_swap(
            store,
            hero_id,
            my_items,
            my_gold,
            dynamic_recs,
            threat=threat,
            selected_augments=selected_augments,
            profile=profile,
            data_band_mode=band_mode,
        )
        elx_cost = 500
        elx_aff = my_gold >= elx_cost
        elx_gap = max(0, elx_cost - int(my_gold))
        backup_swap: DynamicItemRec | None = None
        fb_mode = "six_complete" if inv.is_six_complete else "five_plus_boots"
        swap = swap_analysis.recommended_swap

        if inv.is_six_complete:
            base_hint = (
                f"已满六神 · 优先磕【{inv.recommended_elixir_name}】(500G)"
                if elx_aff
                else f"已满六神 · 差 {elx_gap}G 磕【{inv.recommended_elixir_name}】(500G)"
            )
            if swap is not None:
                backup_swap = DynamicItemRec(
                    item_id=swap.buy_item_id,
                    name=swap.buy_item_name,
                    price=swap.buy_price,
                    affordable=swap.affordable_now,
                    gold_needed=swap.net_gold_needed,
                    score=95.0,
                    win_rate=None,
                    games=0,
                    reasons=(swap.reason,),
                    tags=("针对换装", swap.gap_type),
                )
                if swap.affordable_now and swap.urgency == "critical":
                    elx_backup = DynamicItemRec(
                        item_id=inv.recommended_elixir_id,
                        name=inv.recommended_elixir_name,
                        price=elx_cost,
                        affordable=elx_aff,
                        gold_needed=elx_gap,
                        score=85.0,
                        win_rate=None,
                        games=0,
                        reasons=(f"备选先磕【{inv.recommended_elixir_name}】(500G)",),
                        tags=("六神满格", "合剂"),
                    )
                    promoted_target = DynamicItemRec(
                        item_id=swap.buy_item_id,
                        name=swap.buy_item_name,
                        price=swap.buy_price,
                        affordable=True,
                        gold_needed=swap.net_gold_needed,
                        score=98.0,
                        win_rate=None,
                        games=0,
                        reasons=(swap.reason,),
                        tags=("六神换装", swap.gap_type),
                    )
                    return NextBuyPlan(
                        target=promoted_target,
                        effective_cost=swap.net_gold_needed,
                        affordable_now=True,
                        gold_gap=0,
                        buy_now_hint=swap.reason,
                        remaining_build_path=(),
                        remaining_build_ids=(),
                        backup=elx_backup,
                        is_full_build=True,
                        full_build_mode=fb_mode,
                        active_profile=profile,
                        swap_analysis=swap_analysis,
                    )
                reasons = (swap.reason,)
                hint = f"{base_hint}；{swap.reason}"
            else:
                reasons = ("六神装已满，默认磕合剂（除非有必换刚需）",)
                hint = base_hint
        else:
            # 5 completed major items + Tier-2 boots = 6 slots occupied (never recommend buying components!)
            if swap is not None:
                if swap.gap_type == "boots_to_6th":
                    matched_rec = next(
                        (
                            r
                            for r in dynamic_recs
                            if normalize_item_id(r.item_id) == normalize_item_id(swap.buy_item_id)
                        ),
                        None,
                    )
                    backup_swap = matched_rec or DynamicItemRec(
                        item_id=swap.buy_item_id,
                        name=swap.buy_item_name,
                        price=swap.buy_price,
                        affordable=swap.affordable_now,
                        gold_needed=swap.net_gold_needed,
                        score=95.0,
                        win_rate=None,
                        games=0,
                        reasons=(swap.reason,),
                        tags=("卖鞋换装", swap.gap_type),
                    )
                    reasons = (f"5大件+{inv.tier2_boots_name}满格 · 磕合剂或卖鞋直换【{swap.buy_item_name}】",)
                    hint = f"先磕【{inv.recommended_elixir_name}】(500G)；钱够可卖【{inv.tier2_boots_name}】直换【{swap.buy_item_name}】"
                else:
                    backup_swap = DynamicItemRec(
                        item_id=swap.buy_item_id,
                        name=swap.buy_item_name,
                        price=swap.buy_price,
                        affordable=swap.affordable_now,
                        gold_needed=swap.net_gold_needed,
                        score=95.0,
                        win_rate=None,
                        games=0,
                        reasons=(swap.reason,),
                        tags=("卖鞋换装", swap.gap_type),
                    )
                    reasons = (f"5大件+{inv.tier2_boots_name}满格 · 磕合剂或{swap.reason}",)
                    hint = f"先磕【{inv.recommended_elixir_name}】(500G)；{swap.reason}"
            else:
                reasons = (f"5大件+{inv.tier2_boots_name}已满6格，先磕合剂",)
                hint = (
                    f"已满6格 · 优先磕【{inv.recommended_elixir_name}】(500G)"
                    if elx_aff
                    else f"已满6格 · 差 {elx_gap}G 磕【{inv.recommended_elixir_name}】(500G)"
                )

        elx_target = DynamicItemRec(
            item_id=inv.recommended_elixir_id,
            name=inv.recommended_elixir_name,
            price=elx_cost,
            affordable=elx_aff,
            gold_needed=elx_gap,
            score=100.0,
            win_rate=None,
            games=0,
            reasons=reasons,
            tags=("六神满格", "合剂"),
        )
        return NextBuyPlan(
            target=elx_target,
            effective_cost=elx_cost,
            affordable_now=elx_aff,
            gold_gap=elx_gap,
            buy_now_hint=hint,
            remaining_build_path=(),
            remaining_build_ids=(),
            backup=backup_swap,
            is_full_build=True,
            full_build_mode=fb_mode,
            active_profile=profile,
            swap_analysis=swap_analysis,
        )

    if not dynamic_recs:
        return None
    buyable_recs = [
        r
        for r in dynamic_recs
        if normalize_item_id(r.item_id) not in aug_forbidden_ids
        and canonicalize_item_id(r.item_id) not in aug_forbidden_ids
        and not is_item_mutually_exclusive_with_owned(
            r.item_id, my_items, selected_augments=selected_augments, store=store
        )
        and not is_lost_chapter_plan_blocked(
            r.item_id, my_items, selected_augments=selected_augments, store=store
        )
    ]
    owned_complete_cnt = len(inv.complete_items)
    non_late_suppressed = [
        r
        for r in buyable_recs
        if not compute_late_item_decay(
            store,
            r.item_id,
            my_items,
            game_time=game_time,
            selected_augments=selected_augments,
            owned_complete_count=owned_complete_cnt,
        )[2]
    ]
    pool_recs = non_late_suppressed or buyable_recs or dynamic_recs
    target = pool_recs[0]
    backup = pool_recs[1] if len(pool_recs) > 1 else None

    effective_cost, affordable_now, gold_gap, buy_now_hint = compute_item_buy_now(
        store, target.item_id, my_items, my_gold
    )

    boots_id, boots_name, boots_reason = recommend_counter_boots(
        store,
        hero_id,
        my_items,
        selected_augments,
        threat,
        data_band_mode=band_mode,
        preferred_profile=preferred_profile,
    )
    if boots_name and "升二级鞋" in buy_now_hint:
        buy_now_hint = buy_now_hint.replace("升二级鞋", f"升二级鞋·{boots_name}")

    opening_hint = compute_aram_opening_buy_hint(
        store, profile, target.item_id, my_items, my_gold, game_time, hero_id=hero_id
    )
    is_opening = False
    if opening_hint and not affordable_now:
        buy_now_hint = opening_hint
        is_opening = True

    # Build remaining full item path: ONLY real complete equipment items (never basic 800G components or ghost IDs!)
    path_ids: list[str] = []
    path_names: list[str] = []
    has_gw_in_path = any(
        store.get_item_info(i).has_grievous
        and (store.get_item_info(i).category == "complete_equipment" or store.get_item_info(i).gold >= 2200)
        for i in my_items
    )
    def _try_append_path_item(cand_id: str, cand_name: str = "") -> bool:
        nonlocal has_gw_in_path
        nid = canonicalize_item_id(cand_id)
        if (
            not nid
            or normalize_item_id(nid) in aug_forbidden_ids
            or nid in aug_forbidden_ids
            or not is_valid_plan_item(store, nid)
        ):
            return False
        info_rec = store.get_item_info(nid)
        disp_name = cand_name or info_rec.name
        if nid in path_ids or disp_name in path_names:
            return False
        if item_is_owned(nid, my_items):
            return False
        if is_item_mutually_exclusive_with_owned(
            nid, my_items, selected_augments=selected_augments, store=store
        ):
            return False
        if is_lost_chapter_plan_blocked(
            nid, my_items, selected_augments=selected_augments, store=store
        ) or is_lost_chapter_plan_blocked(
            nid, path_ids, selected_augments=selected_augments, store=store
        ):
            return False
        if any(
            items_mutually_exclusive_in_plan(
                nid, prev_id, selected_augments=selected_augments, owned_items=my_items, store=store
            )
            for prev_id in path_ids
        ):
            return False
        if info_rec.has_grievous:
            if has_gw_in_path:
                return False
            has_gw_in_path = True
        effective_slot = owned_complete_cnt + len(path_ids)
        late_pen, _, late_sup_plan, _ = compute_late_item_decay(
            store,
            nid,
            my_items,
            game_time=game_time,
            selected_augments=selected_augments,
            owned_complete_count=effective_slot,
        )
        if late_sup_plan or late_pen <= -4.5:
            return False
        path_ids.append(nid)
        path_names.append(disp_name)
        return True

    if threat is not None:
        # Lock slot 1 from current-inventory recommendation, consuming matched components to avoid phantom credits in slots 2-4
        sim_pool = [str(x) for x in my_items]
        for rec in dynamic_recs:
            if _try_append_path_item(rec.item_id, rec.name):
                _, _, rem_after_pick = _owned_component_credit(store, rec.item_id, sim_pool)
                sim_pool = [*rem_after_pick, canonicalize_item_id(rec.item_id) or str(rec.item_id)]
                break
        if path_ids:
            for _ in range(3):
                if len(path_ids) >= 4:
                    break
                _, future_recs = optimize_next_items(
                    store,
                    hero_id,
                    sim_pool,
                    3500.0,
                    selected_augments,
                    (),
                    (),
                    limit=16,
                    data_band_mode=band_mode,
                    preferred_profile=preferred_profile,
                    game_time=game_time,
                    _threat_override=threat,
                )
                picked_slot = False
                for frec in future_recs:
                    if _try_append_path_item(frec.item_id, frec.name):
                        _, _, rem_after_pick = _owned_component_credit(store, frec.item_id, sim_pool)
                        sim_pool = [*rem_after_pick, canonicalize_item_id(frec.item_id) or str(frec.item_id)]
                        picked_slot = True
                        break
                if not picked_slot:
                    break

    for rec in dynamic_recs:
        if len(path_ids) >= 4:
            break
        _try_append_path_item(rec.item_id, rec.name)
    # Pad from hero's profile-matched core build or preset template if fewer than 4 remaining items
    if len(path_ids) < 4:
        pad_candidates: list[str] = []
        templates = get_hero_build_templates(store, str(hero_id), data_band_mode=band_mode)
        active_tmpl = next((t for t in templates if t.profile == profile), None)
        for cb in _store_get_core_builds(store, str(hero_id), band_mode):
            if _classify_items_profile(store, cb.items) == profile:
                pad_candidates.extend(cb.items)
                break
        if not pad_candidates and active_tmpl is not None:
            pad_candidates.extend(active_tmpl.items)
        if not pad_candidates and active_tmpl is None:
            for cb in _store_get_core_builds(store, str(hero_id), band_mode)[:1]:
                pad_candidates.extend(cb.items)
        for iid in pad_candidates:
            nid = canonicalize_item_id(iid)
            if (
                not nid
                or normalize_item_id(nid) in aug_forbidden_ids
                or nid in aug_forbidden_ids
                or item_is_owned(nid, my_items)
                or not is_valid_plan_item(store, nid)
            ):
                continue
            if _is_item_off_active_profile(store, nid, profile):
                continue
            if is_item_mutually_exclusive_with_owned(
                nid, my_items, selected_augments=selected_augments, store=store
            ):
                continue
            if is_lost_chapter_plan_blocked(
                nid, my_items, selected_augments=selected_augments, store=store
            ) or is_lost_chapter_plan_blocked(
                nid, path_ids, selected_augments=selected_augments, store=store
            ):
                continue
            if any(
                items_mutually_exclusive_in_plan(
                    nid, prev_id, selected_augments=selected_augments, owned_items=my_items, store=store
                )
                for prev_id in path_ids
            ):
                continue
            effective_slot = owned_complete_cnt + len(path_ids)
            late_pad_pen, _, late_pad_sup_plan, _ = compute_late_item_decay(
                store,
                nid,
                my_items,
                game_time=game_time,
                selected_augments=selected_augments,
                owned_complete_count=effective_slot,
            )
            if late_pad_sup_plan or late_pad_pen <= -4.5:
                continue
            crit_pad_pen, _, _, _ = compute_crit_overflow_item_penalty(
                store,
                nid,
                hero_id,
                my_items,
                selected_augments,
            )
            if crit_pad_pen <= -4.5:
                continue
            info_cb = store.get_item_info(nid)
            if info_cb.has_grievous and has_gw_in_path:
                continue
            nm = info_cb.name
            if nid not in path_ids and nm not in path_names:
                if info_cb.has_grievous:
                    has_gw_in_path = True
                path_ids.append(nid)
                path_names.append(nm)
                if len(path_ids) >= 4:
                    break
    prioritized_ids = _prioritize_unowned_multi_force_items(
        store,
        path_ids,
        my_items,
        selected_augments,
        hero_id,
        profile,
        limit=4,
        band_mode=band_mode,
        rec_order=[normalize_item_id(r.item_id) for r in pool_recs],
    )
    if prioritized_ids != path_ids[:4]:
        path_ids = prioritized_ids
        path_names = [store.get_item_info(nid).name for nid in path_ids]
        if path_ids:
            new_t = next((r for r in pool_recs if normalize_item_id(r.item_id) == path_ids[0]), None)
            if new_t is not None and new_t.item_id != target.item_id:
                old_t_blocked = is_lost_chapter_plan_blocked(
                    target.item_id,
                    (*my_items, new_t.item_id),
                    selected_augments=selected_augments,
                    store=store,
                ) or bool(
                    compute_late_item_decay(
                        store,
                        target.item_id,
                        my_items,
                        game_time=game_time,
                        selected_augments=selected_augments,
                        owned_complete_count=owned_complete_cnt,
                    )[2]
                )
                if not old_t_blocked:
                    backup = target
                else:
                    backup = next(
                        (
                            r
                            for r in pool_recs
                            if normalize_item_id(r.item_id) != normalize_item_id(new_t.item_id)
                            and not is_lost_chapter_plan_blocked(
                                r.item_id,
                                (*my_items, new_t.item_id),
                                selected_augments=selected_augments,
                                store=store,
                            )
                        ),
                        None,
                    )
                target = new_t
                effective_cost, affordable_now, gold_gap, buy_now_hint = compute_item_buy_now(
                    store, target.item_id, my_items, my_gold
                )
                if boots_name and "升二级鞋" in buy_now_hint:
                    buy_now_hint = buy_now_hint.replace("升二级鞋", f"升二级鞋·{boots_name}")
                opening_hint = compute_aram_opening_buy_hint(
                    store, profile, target.item_id, my_items, my_gold, game_time, hero_id=hero_id
                )
                is_opening = bool(opening_hint and not affordable_now)
                if is_opening:
                    buy_now_hint = opening_hint
    pivot_from, pivot_to, pivot_banner = _detect_build_pivot(
        store,
        str(hero_id),
        selected_augments,
        data_band_mode=band_mode,
        preferred_profile=preferred_profile,
        my_items=my_items,
    )
    eff_gw_mode = normalize_gw_override(
        gw_override or (getattr(threat, "gw_override", "auto") if threat is not None else "auto")
    )
    eff_ally_active = bool(
        threat is not None
        and (
            getattr(threat, "ally_has_active_grievous", False)
            or (threat.ally_has_grievous and not getattr(threat, "ally_only_passive_grievous", False))
        )
    )
    early_gw_id, early_gw_hint = compute_early_gw_component_hint(
        profile=profile,
        my_items=my_items,
        owned_complete_count=len(inv.complete_items),
        enemy_heal_score=(threat.enemy_heal_score if threat is not None else 0.0),
        ally_has_active_grievous=eff_ally_active,
        gw_override=eff_gw_mode,
    )

    slot_alts = build_slot_alternatives(
        pool_recs,
        threat=threat,
        ally_ap_count=ally_ap_count,
        my_profile=profile,
        max_count=3,
    )
    trap_warns = evaluate_trap_warnings(
        hero_id=hero_id,
        profile=profile,
        owned_items=my_items,
        owned_complete_count=owned_complete_cnt,
        selected_augments=selected_augments,
        threat=threat,
        ally_ap_count=ally_ap_count,
        candidate_ids=[r.item_id for r in pool_recs],
        owned_item_lean=(classify_hybrid_damage_lean(store, my_items) if profile == "HYBRID" else ""),
        max_warnings=2,
    )
    return NextBuyPlan(
        target=target,
        effective_cost=effective_cost,
        affordable_now=affordable_now,
        gold_gap=gold_gap,
        buy_now_hint=buy_now_hint,
        remaining_build_path=tuple(path_names[:4]),
        remaining_build_ids=tuple(path_ids[:4]),
        backup=backup,
        recommended_boots_id=boots_id,
        recommended_boots_name=boots_name,
        recommended_boots_reason=boots_reason,
        is_opening_buy=is_opening,
        pivot_from_label=pivot_from,
        pivot_to_label=pivot_to,
        pivot_banner_text=pivot_banner,
        active_profile=profile,
        early_gw_component_id=early_gw_id,
        early_gw_component_hint=early_gw_hint,
        alternatives=slot_alts,
        trap_warnings=trap_warns,
    )


def _sanitize_proposed_plan_items(
    store: DataStore,
    my_items: Sequence[str],
    proposed_ids: Sequence[str],
    *,
    selected_augments: Sequence[str] = (),
    aug_forbidden_ids: frozenset[str] | set[str] | None = None,
) -> list[str]:
    forbid_set = (
        aug_forbidden_ids
        if aug_forbidden_ids is not None
        else get_augment_forbidden_item_ids(store, selected_augments)
    )
    clean_proposed: list[str] = []
    san_n_comp = len(analyze_inventory_slots(store, my_items).complete_items)
    for x in proposed_ids:
        nx = canonicalize_item_id(x)
        if (
            not nx
            or nx in clean_proposed
            or normalize_item_id(nx) in forbid_set
            or nx in forbid_set
            or item_is_owned(nx, my_items)
            or not is_valid_plan_item(store, nx)
        ):
            continue
        if is_item_mutually_exclusive_with_owned(
            nx, my_items, selected_augments=selected_augments, store=store
        ):
            continue
        if is_lost_chapter_plan_blocked(
            nx, my_items, selected_augments=selected_augments, store=store
        ) or is_lost_chapter_plan_blocked(
            nx, clean_proposed, selected_augments=selected_augments, store=store
        ):
            continue
        if compute_lost_chapter_late_decay(
            store,
            nx,
            my_items,
            selected_augments=selected_augments,
            owned_complete_count=san_n_comp,
        )[2]:
            continue
        if any(
            items_mutually_exclusive_in_plan(
                nx, prev, selected_augments=selected_augments, owned_items=my_items, store=store
            )
            for prev in clean_proposed
        ):
            continue
        clean_proposed.append(nx)
    return clean_proposed


def _prioritize_unowned_multi_force_items(
    store: DataStore,
    items_list: Sequence[str],
    my_items: Sequence[str],
    selected_augments: Sequence[str],
    hero_id: str | int = "",
    active_profile: str = "",
    *,
    limit: int = 5,
    band_mode: str = "all",
    rec_order: Sequence[str] = (),
) -> list[str]:
    """Keep unowned multi-force quest items (e.g. 1361 -> 3068, 6664) contiguous at front of plan."""
    base_items: list[str] = []
    for raw in items_list:
        nid = canonicalize_item_id(raw)
        if nid and nid not in base_items:
            base_items.append(nid)
    if not selected_augments:
        return base_items[:limit]

    eff_band = _normalize_band_mode(band_mode)
    eff_prof = active_profile or (
        _infer_hero_profile(store, str(hero_id or ""), my_items, selected_augments, data_band_mode=eff_band)
        if (hero_id or my_items)
        else ""
    )
    active_specials = _filter_locked_out_quest_specials(
        store,
        _filter_crit_guarded_1204_specials(
            store,
            hero_id or None,
            my_items,
            _resolve_special_builds_for_hero(
                store, selected_augments, hero_id or None, band_mode=eff_band, profile=eff_prof
            ),
        ),
        my_items,
    )
    forbid_set = get_augment_forbidden_item_ids(
        store, selected_augments, hero_id or None, band_mode=eff_band, profile=eff_prof
    )

    forced_head: list[str] = []
    for sp in active_specials:
        if not sp.transformative or len(sp.force_items) < 2:
            continue
        sp_cands: list[str] = []
        for raw_fi in sp.force_items:
            fi = canonicalize_item_id(raw_fi)
            if fi and fi not in sp_cands and fi not in forbid_set and normalize_item_id(fi) not in forbid_set and is_valid_plan_item(store, fi):
                sp_cands.append(fi)
        if len(sp_cands) < 2 or any(
            items_mutually_exclusive_in_plan(sp_cands[i], sp_cands[j], selected_augments=selected_augments, owned_items=my_items, store=store)
            for i in range(len(sp_cands))
            for j in range(i + 1, len(sp_cands))
        ):
            continue
        for fi in sp_cands:
            if (
                fi not in forced_head
                and not item_is_owned(fi, my_items)
                and not is_item_mutually_exclusive_with_owned(fi, my_items, selected_augments=selected_augments, store=store)
                and not any(items_mutually_exclusive_in_plan(fi, prev, selected_augments=selected_augments, owned_items=my_items, store=store) for prev in forced_head)
            ):
                forced_head.append(fi)

    if not forced_head:
        return base_items[:limit]
    base_pos = {x: idx for idx, x in enumerate(base_items)}
    rec_pos = {normalize_item_id(x): idx for idx, x in enumerate(rec_order) if normalize_item_id(x)}
    forced_head = [
        fi
        for _, fi in sorted(
            enumerate(forced_head),
            key=lambda pair: (
                -_owned_component_credit(store, pair[1], list(my_items))[0],
                rec_pos.get(normalize_item_id(pair[1]), len(rec_pos)),
                base_pos.get(pair[1], len(base_items)),
                pair[0],
            ),
        )
    ]
    merged = list(forced_head)
    _append_non_conflicting_plan_items(
        merged,
        [x for x in base_items if x not in forced_head],
        limit=limit,
        selected_augments=selected_augments,
        owned_items=my_items,
        store=store,
    )
    return merged[:limit]


def _append_non_conflicting_plan_items(
    target: list[str],
    candidates: Sequence[str],
    *,
    limit: int = 5,
    selected_augments: Sequence[str] = (),
    owned_items: Sequence[str] = (),
    store: DataStore | None = None,
) -> None:
    for cid in candidates:
        if len(target) >= limit:
            break
        if cid in target:
            continue
        if any(
            items_mutually_exclusive_in_plan(
                cid, prev, selected_augments=selected_augments, owned_items=owned_items, store=store
            )
            for prev in target
        ):
            continue
        if is_lost_chapter_plan_blocked(
            cid, owned_items, selected_augments=selected_augments, store=store
        ) or is_lost_chapter_plan_blocked(
            cid, target, selected_augments=selected_augments, store=store
        ):
            continue
        target.append(cid)


def _is_stale_hybrid_support_lock(
    store: DataStore,
    item_id: str,
    my_items: Sequence[str],
    *,
    active_profile: str = "",
    selected_augments: Sequence[str] = (),
) -> bool:
    """Return True if a pure enchanter support lock (e.g. 6617) is stale after transitioning to HYBRID."""
    if (active_profile or "").strip().upper() != "HYBRID":
        return False
    nid = canonicalize_item_id(item_id)
    if not nid or nid not in ENCHANTER_SUPPORT_ITEM_IDS:
        return False
    credit = _owned_component_credit(store, nid, list(my_items))[0]
    if credit >= 1200:
        return False

    aug_set = {str(a).strip() for a in selected_augments if str(a).strip()}
    if aug_set & _OFFENSIVE_HYBRID_AUGMENT_IDS:
        return True

    for raw_owned in my_items:
        onid = canonicalize_item_id(raw_owned)
        if (
            not onid
            or onid in ENCHANTER_SUPPORT_ITEM_IDS
            or onid in TRINKET_AND_FREE_ITEM_IDS
            or onid in TIER2_BOOT_IDS
            or onid == "1001"
        ):
            continue
        if onid in _OFFENSIVE_HYBRID_CORE_ITEMS:
            return True
        oinfo = store.get_item_info(onid)
        if oinfo.category == "complete_equipment" or oinfo.gold >= 2200:
            st = oinfo.stats or {}
            tags = set(oinfo.tags or ())
            if (
                st.get("FlatMagicDamageMod", 0.0) >= 50.0
                or st.get("FlatPhysicalDamageMod", 0.0) >= 30.0
                or st.get("PercentAttackSpeedMod", 0.0) >= 0.20
                or bool(tags & {"OnHit", "SpellDamage", "Damage", "CriticalStrike"})
            ):
                return True
    return False


def _clean_committed_and_lock(
    store: DataStore,
    my_items: tuple[str, ...] | list[str],
    committed_plan: list[str] | tuple[str, ...],
    locked_next_item: str,
    clean_proposed: list[str],
    *,
    hero_id: str | int = "",
    active_profile: str = "",
    game_time: float = 0.0,
    selected_augments: tuple[str, ...] | list[str] = (),
    aug_forbidden_ids: frozenset[str] | set[str] | None = None,
) -> tuple[str, list[str], bool, str]:
    """Filter stale/owned/mutually-exclusive/off-profile/expired-stacker/crit-overflow entries from plan."""
    forbid_set = (
        aug_forbidden_ids
        if aug_forbidden_ids is not None
        else get_augment_forbidden_item_ids(store, selected_augments)
    )
    clean_committed: list[str] = []
    _owned_cc = len(analyze_inventory_slots(store, my_items).complete_items)
    for x in committed_plan:
        nx = canonicalize_item_id(x)
        if (
            not nx
            or nx in clean_committed
            or normalize_item_id(nx) in forbid_set
            or nx in forbid_set
            or item_is_owned(nx, my_items)
            or not is_valid_plan_item(store, nx)
        ):
            continue
        if is_item_mutually_exclusive_with_owned(
            nx, my_items, selected_augments=selected_augments, store=store
        ):
            continue
        if is_lost_chapter_plan_blocked(
            nx, my_items, selected_augments=selected_augments, store=store
        ) or is_lost_chapter_plan_blocked(
            nx, clean_committed, selected_augments=selected_augments, store=store
        ):
            continue
        if any(
            items_mutually_exclusive_in_plan(
                nx, prev, selected_augments=selected_augments, owned_items=my_items, store=store
            )
            for prev in clean_committed
        ):
            continue
        if nx not in clean_proposed:
            if active_profile and _is_item_off_active_profile(store, nx, active_profile):
                continue
            if _is_expired_late_stacker_lock(
                store, nx, my_items, game_time=game_time, selected_augments=selected_augments
            ):
                continue
            if _is_redundant_crit_overflow_lock(
                store, nx, hero_id, my_items, selected_augments=selected_augments
            ):
                continue
            if _is_stale_hybrid_support_lock(
                store, nx, my_items, active_profile=active_profile, selected_augments=selected_augments
            ):
                continue
        _raw_nx = _owned_component_credit(store, nx, list(my_items))[0]
        _eff_nx = effective_component_credit_for_item(store, nx, my_items, _owned_cc, _raw_nx)
        _nx_rank = clean_proposed.index(nx) if nx in clean_proposed else -1
        if should_purge_zero_credit_decayed_lock(
            nx,
            _eff_nx,
            _nx_rank,
            my_items=my_items,
            owned_complete_count=_owned_cc,
            selected_augments=selected_augments,
            store=store,
            is_expired_stacker=False,
        )[0]:
            continue
        clean_committed.append(nx)

    cur_lock = canonicalize_item_id(locked_next_item) if locked_next_item else ""
    cur_lock_purged = False
    purge_reason = ""
    if cur_lock and (item_is_owned(cur_lock, my_items) or not is_valid_plan_item(store, cur_lock)):
        cur_lock = ""
    elif cur_lock and (normalize_item_id(cur_lock) in forbid_set or cur_lock in forbid_set):
        cur_lock = ""
        cur_lock_purged = True
        purge_reason = "augment_forbidden_item"
    elif cur_lock and is_item_mutually_exclusive_with_owned(
        cur_lock, my_items, selected_augments=selected_augments, store=store
    ):
        cur_lock = ""
        cur_lock_purged = True
        purge_reason = "mutually_exclusive_owned"
    elif cur_lock and is_lost_chapter_plan_blocked(
        cur_lock, my_items, selected_augments=selected_augments, store=store
    ):
        cur_lock = ""
        cur_lock_purged = True
        purge_reason = "soft_plan_mutex_owned"
    elif cur_lock and cur_lock not in clean_proposed:
        if active_profile and _is_item_off_active_profile(store, cur_lock, active_profile):
            cur_lock = ""
            cur_lock_purged = True
            purge_reason = "profile_drift_cleanup"
        elif _is_expired_late_stacker_lock(
            store, cur_lock, my_items, game_time=game_time, selected_augments=selected_augments
        ):
            cur_lock = ""
            cur_lock_purged = True
            purge_reason = "late_stacker_expired"
        elif _is_redundant_crit_overflow_lock(
            store, cur_lock, hero_id, my_items, selected_augments=selected_augments
        ):
            cur_lock = ""
            cur_lock_purged = True
            purge_reason = "crit_overflow_cleanup"
        elif _is_stale_hybrid_support_lock(
            store, cur_lock, my_items, active_profile=active_profile, selected_augments=selected_augments
        ):
            cur_lock = ""
            cur_lock_purged = True
            purge_reason = "hybrid_support_cleanup"
    if cur_lock:
        _raw_lc = _owned_component_credit(store, cur_lock, list(my_items))[0]
        _eff_lc = effective_component_credit_for_item(store, cur_lock, my_items, _owned_cc, _raw_lc)
        _rank_lc = clean_proposed.index(cur_lock) if cur_lock in clean_proposed else -1
        _is_exp_st = _is_expired_late_stacker_lock(
            store, cur_lock, my_items, game_time=game_time, selected_augments=selected_augments
        )
        _should_purge, _purge_msg = should_purge_zero_credit_decayed_lock(
            cur_lock,
            _eff_lc,
            _rank_lc,
            my_items=my_items,
            owned_complete_count=_owned_cc,
            selected_augments=selected_augments,
            store=store,
            is_expired_stacker=_is_exp_st,
        )
        if _should_purge:
            if cur_lock in clean_committed:
                clean_committed.remove(cur_lock)
            cur_lock = ""
            cur_lock_purged = True
            purge_reason = _purge_msg or "zero_credit_decayed_lock"
    return cur_lock, clean_committed, cur_lock_purged, purge_reason


def _has_major_matchup_threat(threat: MatchupThreatProfile | None) -> bool:
    """Return True when active enemy AP/AD skew, hard CC, or uncountered healing/shields justify slot 2-5 reordering."""
    if threat is None:
        return False
    gw_mode = normalize_gw_override(getattr(threat, "gw_override", "auto"))
    eff_ally_active = bool(
        getattr(threat, "ally_has_active_grievous", False)
        or (threat.ally_has_grievous and not getattr(threat, "ally_only_passive_grievous", False))
    )
    gw_threat = bool(
        gw_mode == "force"
        or (gw_mode != "suppress" and threat.enemy_heal_score >= 1.8 and not eff_ally_active)
    )
    return bool(
        threat.enemy_ap_ratio >= 0.65
        or threat.enemy_ad_ratio >= 0.65
        or threat.enemy_cc_score >= 2.2
        or gw_threat
        or (threat.enemy_shield_score >= 1.8 and not threat.ally_has_shield_break)
    )


def _is_urgent_missing_threat_counter(
    cand_id: str,
    cur_lock: str,
    threat: MatchupThreatProfile | None,
    *,
    eff_lock_credit: int = 0,
    owned_complete_count: int = 1,
) -> bool:
    """Return True iff `cand_id` addresses an uncountered urgent threat while `cur_lock` has <800G.

    In slot 1 (`owned_complete_count == 0`), Grievous Wounds items are NEVER allowed to displace
    the hero's primary core starter item.
    """
    if eff_lock_credit >= 800 or threat is None or not cand_id or cand_id == cur_lock:
        return False
    cid = normalize_item_id(cand_id)
    cur_norm = normalize_item_id(cur_lock) if cur_lock else ""
    if not cid or cid == cur_norm:
        return False
    gw_mode = normalize_gw_override(getattr(threat, "gw_override", "auto"))
    eff_ally_active = bool(
        getattr(threat, "ally_has_active_grievous", False)
        or (threat.ally_has_grievous and not getattr(threat, "ally_only_passive_grievous", False))
    )
    if cid in ALL_GW_ITEM_IDS:
        if owned_complete_count == 0 or gw_mode == "suppress":
            return False
        if cur_norm not in ALL_GW_ITEM_IDS and (
            gw_mode == "force" or (threat.enemy_heal_score >= 1.8 and not eff_ally_active)
        ):
            return True
        return False
    return bool(
        (
            threat.enemy_shield_score >= 1.8
            and not threat.ally_has_shield_break
            and cid == "6695"
            and cur_norm != "6695"
        )
        or (
            threat.enemy_cc_score >= 2.2
            and cid in ("3139", "3140")
            and cur_norm not in ("3139", "3140")
        )
        or (
            threat.enemy_ap_ratio >= 0.65
            and cid in (MR_DEFENSE_ITEMS | {"3053", "3156"})
            and cur_norm not in (MR_DEFENSE_ITEMS | {"3053", "3156"})
        )
        or (
            threat.enemy_ad_ratio >= 0.65
            and cid in ARMOR_DEFENSE_ITEMS
            and cur_norm not in ARMOR_DEFENSE_ITEMS
        )
    )


def _should_protect_fun_core_from_passive_counter(
    store: DataStore,
    cur_lock: str,
    cand_id: str,
    my_items: tuple[str, ...] | list[str],
    selected_augments: tuple[str, ...] | list[str],
    *,
    hero_id: str | int = "",
    active_profile: str = "",
) -> bool:
    """Protect locked transformative fun-core items from passive tank-counter slot-1 hijack in early slots."""
    if not selected_augments or not cur_lock or not cand_id:
        return False
    if len(analyze_inventory_slots(store, my_items).complete_items) > 1:
        return False
    cand_norm = normalize_item_id(cand_id)
    if cand_norm not in _PASSIVE_TANK_COUNTER_ITEMS:
        return False
    cur_norm = normalize_item_id(cur_lock)
    eff_prof = active_profile or _infer_hero_profile(store, hero_id, my_items, selected_augments)
    for sp in _filter_locked_out_quest_specials(
        store,
        _filter_crit_guarded_1204_specials(
            store,
            hero_id,
            my_items,
            _resolve_special_builds_for_hero(
                store,
                selected_augments,
                hero_id,
                profile=eff_prof,
            ),
        ),
        my_items,
    ):
        if not sp.transformative or sp.augment_id in _SUPPORT_AURA_AUGMENT_IDS:
            continue
        fun_cores = {normalize_item_id(x) for x in (*sp.force_items, *sp.core_items[:3]) if x}
        if cur_norm in fun_cores:
            return True
    return False


def reconcile_match_build_plan(
    store: DataStore,
    my_items: tuple[str, ...] | list[str],
    committed_plan: list[str] | tuple[str, ...],
    locked_next_item: str,
    proposed_ids: list[str] | tuple[str, ...],
    allow_overhaul: bool = False,
    *,
    hero_id: str | int = "",
    selected_augments: tuple[str, ...] | list[str] = (),
    transformative_overhaul: bool = False,
    active_profile: str = "",
    game_time: float = 0.0,
    threat: MatchupThreatProfile | None = None,
    my_gold: float | None = None,
) -> tuple[str, list[str]]:
    """Maintain a coherent full-match build plan with strict anti-flip-flop hysteresis.

    Rules:
    0. Once the player hits 6-slot full build (6 complete items, or 5 complete + Tier-2 boots),
       clear any remaining next-item lock so no unprompted 7th item is ever pushed.
    1. Only real purchasable complete equipment items in current DDragon may enter the plan (zero ghost IDs / components).
    2. Completed items naturally drop from remaining plan and advance the lock to the next slot.
    3. If the player invests >= 800G of components into a different complete item (and < 400G into
       the old locked item), honor the player's actual shop choice immediately.
    4. Only allow full plan overhaul when `allow_overhaul=True` (initial plan lock or transformative
       augment like 迷人蝴蝶 / 装甲冲击 / 珠光护手 / 没法力) — never flip-flop between routine deaths!
       When `cur_lock` already has >= 800G invested in components and `transformative_overhaul=False`,
       OR when `cur_lock` already has >= 1200G invested in components and is still present in
       `clean_proposed`, preserve `cur_lock` in slot 1 and only reorder slots 2-5.
    5. Purge off-profile zombie items and expired late-stacker locks no longer proposed by the
       active build engine (unless >= 1200G components are already invested).
    """
    inv_slots = analyze_inventory_slots(store, my_items)
    if inv_slots.is_full_build:
        return "", []
    owned_complete_count = len(inv_slots.complete_items)

    aug_forbidden_ids = get_augment_forbidden_item_ids(store, selected_augments)
    clean_proposed = _sanitize_proposed_plan_items(
        store,
        my_items,
        proposed_ids,
        selected_augments=selected_augments,
        aug_forbidden_ids=aug_forbidden_ids,
    )

    cur_lock, clean_committed, _purged, _reason = _clean_committed_and_lock(
        store,
        my_items,
        committed_plan,
        locked_next_item,
        clean_proposed,
        hero_id=hero_id,
        active_profile=active_profile,
        game_time=game_time,
        selected_augments=selected_augments,
        aug_forbidden_ids=aug_forbidden_ids,
    )

    raw_lock_credit = _owned_component_credit(store, cur_lock, list(my_items))[0] if cur_lock else 0
    lock_credit = (
        effective_component_credit_for_item(store, cur_lock, my_items, owned_complete_count, raw_lock_credit)
        if cur_lock
        else 0
    )

    # Initial establishment or legitimate transformative-augment / augment-correction overhaul
    if allow_overhaul or not clean_committed:
        protect_cur_lock = bool(
            cur_lock
            and (
                (lock_credit >= 800 and not transformative_overhaul)
                or (lock_credit >= 1200 and cur_lock in clean_proposed)
            )
        )
        if protect_cur_lock:
            merged = [cur_lock]
            _append_non_conflicting_plan_items(
                merged,
                clean_proposed,
                limit=5,
                selected_augments=selected_augments,
                owned_items=my_items,
                store=store,
            )
        else:
            merged = list(clean_proposed[:5])
        if not allow_overhaul:
            _append_non_conflicting_plan_items(
                merged,
                clean_committed,
                limit=5,
                selected_augments=selected_augments,
                owned_items=my_items,
                store=store,
            )
        merged = _prioritize_unowned_multi_force_items(
            store, merged, my_items, selected_augments, hero_id, active_profile, limit=5
        )
        new_lock = merged[0] if merged else ""
        return new_lock, merged

    # Check if player manually invested significantly more gold in a different complete item
    if cur_lock:
        lock_buy_now = (
            compute_item_buy_now(store, cur_lock, my_items, float(my_gold))[1]
            if my_gold is not None
            else False
        )
        best_inv_id = ""
        best_inv_gold = 0
        for pid in clean_proposed:
            if pid == cur_lock:
                continue
            raw_cred = _owned_component_credit(store, pid, list(my_items))[0]
            cred = effective_component_credit_for_item(store, pid, my_items, owned_complete_count, raw_cred)
            cand_buy_now = (
                compute_item_buy_now(store, pid, my_items, float(my_gold))[1]
                if my_gold is not None
                else False
            )
            can_switch = (lock_credit < 400 and cred >= 800) or should_switch_lock_for_sunk_advantage(
                cur_lock,
                lock_credit,
                lock_buy_now,
                pid,
                cred,
                cand_buy_now,
                my_items=my_items,
                selected_augments=selected_augments,
            )[0]
            if can_switch and cred > best_inv_gold:
                best_inv_gold = cred
                best_inv_id = pid
        if best_inv_id:
            cur_lock = best_inv_id
            if best_inv_id in clean_committed:
                clean_committed.remove(best_inv_id)
            clean_committed = [
                cid
                for cid in clean_committed
                if not items_mutually_exclusive_in_plan(
                    cid, best_inv_id, selected_augments=selected_augments, owned_items=my_items, store=store
                )
                and not is_lost_chapter_plan_blocked(
                    cid, (best_inv_id,), selected_augments=selected_augments, store=store
                )
            ]
            clean_committed.insert(0, best_inv_id)

    # Preserve locked_next_item and committed core slots; only pad open tail slots from proposed
    if cur_lock:
        if cur_lock in clean_committed:
            clean_committed.remove(cur_lock)
        clean_committed.insert(0, cur_lock)
    elif clean_committed:
        cur_lock = clean_committed[0]
    elif clean_proposed:
        cur_lock = clean_proposed[0]
        clean_committed.append(cur_lock)

    _append_non_conflicting_plan_items(
        clean_committed,
        clean_proposed,
        limit=5,
        selected_augments=selected_augments,
        owned_items=my_items,
        store=store,
    )
    clean_committed = _prioritize_unowned_multi_force_items(
        store, clean_committed, my_items, selected_augments, hero_id, active_profile, limit=5
    )
    if clean_committed and clean_committed[0] != cur_lock:
        cur_lock = clean_committed[0]

    return cur_lock, clean_committed[:5]


def _owned_component_credit_with_matched(
    store: DataStore,
    item_id: str,
    owned_pool: list[str],
) -> tuple[int, list[int]]:
    """Compute (credit_gold, matched_component_ids) for owned components contributing to item_id."""
    if not item_id:
        return 0, []
    info = store.get_item_info(item_id)
    if not info.components:
        return 0, []
    pool = [normalize_item_id(x) for x in owned_pool]
    credit = 0
    matched_ids: list[int] = []
    for comp in info.components:
        nc = normalize_item_id(comp)
        if nc in pool:
            pool.remove(nc)
            credit += store.get_item_info(nc).gold
            if nc.isdigit():
                matched_ids.append(int(nc))
        else:
            sub_info = store.get_item_info(nc)
            for sub in sub_info.components:
                ns = normalize_item_id(sub)
                if ns in pool:
                    pool.remove(ns)
                    credit += store.get_item_info(ns).gold
                    if ns.isdigit():
                        matched_ids.append(int(ns))
    return credit, matched_ids


def _format_route_str(lock: str, plan: list[str] | tuple[str, ...]) -> str:
    ordered: list[str] = []
    if lock:
        ordered.append(lock)
    for x in plan:
        if x and x not in ordered:
            ordered.append(x)
    return "->".join(ordered)


def _resolve_trace_profile(
    store: DataStore,
    hero_id: str | int,
    my_items: tuple[str, ...] | list[str],
    selected_augments: tuple[str, ...] | list[str],
    fallback_items: list[str] | tuple[str, ...],
    preferred_profile: str = "",
) -> str:
    if (preferred_profile or "").strip():
        return (preferred_profile or "").strip().upper()
    hid = str(hero_id or "").strip()
    if hid or selected_augments or my_items:
        return _infer_hero_profile(store, hid, my_items, selected_augments)
    if fallback_items:
        return _infer_hero_profile(store, "", fallback_items, ())
    return ""


def reconcile_match_build_plan_with_trace(
    store: DataStore,
    my_items: tuple[str, ...] | list[str],
    committed_plan: list[str] | tuple[str, ...],
    locked_next_item: str,
    proposed_ids: list[str] | tuple[str, ...],
    allow_overhaul: bool = False,
    *,
    hero_id: str | int = "",
    selected_augments: tuple[str, ...] | list[str] = (),
    transformative_overhaul: bool = False,
    active_profile: str = "",
    game_time: float = 0.0,
    threat: MatchupThreatProfile | None = None,
    my_gold: float | None = None,
) -> tuple[str, list[str], dict[str, Any]]:
    """Reconcile build plan identically to `reconcile_match_build_plan` and return a diagnostic trace dict."""
    prev_lock = canonicalize_item_id(locked_next_item) if locked_next_item else ""
    prev_plan: list[str] = []
    _owned_cc = len(analyze_inventory_slots(store, my_items).complete_items)
    for x in committed_plan:
        nx = canonicalize_item_id(x)
        if nx and nx not in prev_plan:
            prev_plan.append(nx)
    previous_route = _format_route_str(prev_lock, prev_plan)

    inv_slots = analyze_inventory_slots(store, my_items)
    if inv_slots.is_full_build:
        trace = {
            "overridden": False,
            "override_reason": "",
            "committed_component_ids": [],
            "committed_gold": 0,
            "previous_route": previous_route,
            "new_route": "",
            "matchup_hero_profile": _resolve_trace_profile(
                store, hero_id, my_items, selected_augments, prev_plan, preferred_profile=active_profile
            ),
        }
        return "", [], trace
    owned_complete_count = len(inv_slots.complete_items)

    aug_forbidden_ids = get_augment_forbidden_item_ids(store, selected_augments)
    clean_proposed = _sanitize_proposed_plan_items(
        store,
        my_items,
        proposed_ids,
        selected_augments=selected_augments,
        aug_forbidden_ids=aug_forbidden_ids,
    )

    cur_lock, clean_committed, cur_lock_purged, cur_lock_purge_reason = _clean_committed_and_lock(
        store,
        my_items,
        committed_plan,
        locked_next_item,
        clean_proposed,
        hero_id=hero_id,
        active_profile=active_profile,
        game_time=game_time,
        selected_augments=selected_augments,
        aug_forbidden_ids=aug_forbidden_ids,
    )

    raw_lock_credit, lock_comp_ids = (
        _owned_component_credit_with_matched(store, cur_lock, list(my_items)) if cur_lock else (0, [])
    )
    lock_credit = (
        effective_component_credit_for_item(store, cur_lock, my_items, owned_complete_count, raw_lock_credit)
        if cur_lock
        else 0
    )

    # Initial establishment or legitimate transformative-augment / augment-correction overhaul
    if allow_overhaul or not clean_committed:
        protect_cur_lock = bool(
            cur_lock
            and (
                (lock_credit >= 800 and not transformative_overhaul)
                or (lock_credit >= 1200 and cur_lock in clean_proposed)
            )
        )
        if protect_cur_lock:
            merged = [cur_lock]
            _append_non_conflicting_plan_items(
                merged,
                clean_proposed,
                limit=5,
                selected_augments=selected_augments,
                owned_items=my_items,
                store=store,
            )
        else:
            merged = list(clean_proposed[:5])
        if not allow_overhaul:
            _append_non_conflicting_plan_items(
                merged,
                clean_committed,
                limit=5,
                selected_augments=selected_augments,
                owned_items=my_items,
                store=store,
            )
        merged = _prioritize_unowned_multi_force_items(
            store, merged, my_items, selected_augments, hero_id, active_profile, limit=5
        )
        new_lock = merged[0] if merged else ""
        overridden = bool(
            (allow_overhaul or cur_lock_purged)
            and prev_lock
            and new_lock != prev_lock
        )
        override_reason = (
            (cur_lock_purge_reason or "profile_drift_cleanup")
            if (cur_lock_purged and not allow_overhaul and overridden)
            else ("allow_overhaul" if overridden else "")
        )
        comp_gold, comp_ids = _owned_component_credit_with_matched(store, new_lock, list(my_items))
        trace = {
            "overridden": overridden,
            "override_reason": override_reason,
            "committed_component_ids": comp_ids,
            "committed_gold": comp_gold,
            "previous_route": previous_route,
            "new_route": _format_route_str(new_lock, merged),
            "matchup_hero_profile": _resolve_trace_profile(
                store, hero_id, my_items, selected_augments, merged or clean_proposed, preferred_profile=active_profile
            ),
        }
        return new_lock, merged, trace

    # Check if player manually invested >= 800G in components of a different complete item in shop
    overridden = bool(cur_lock_purged and prev_lock)
    override_reason = (cur_lock_purge_reason or "profile_drift_cleanup") if overridden else ""
    chosen_gold = lock_credit
    chosen_comp_ids = lock_comp_ids

    if cur_lock:
        lock_buy_now = (
            compute_item_buy_now(store, cur_lock, my_items, float(my_gold))[1]
            if my_gold is not None
            else False
        )
        best_inv_id = ""
        best_inv_gold = 0
        best_inv_comp_ids: list[int] = []
        best_inv_reason = "component_investment_gte_800g"
        for pid in clean_proposed:
            if pid == cur_lock:
                continue
            raw_cred, cids = _owned_component_credit_with_matched(store, pid, list(my_items))
            cred = effective_component_credit_for_item(store, pid, my_items, owned_complete_count, raw_cred)
            cand_buy_now = (
                compute_item_buy_now(store, pid, my_items, float(my_gold))[1]
                if my_gold is not None
                else False
            )
            sw_ok, sw_reason = (
                (True, "component_investment_gte_800g")
                if (lock_credit < 400 and cred >= 800)
                else should_switch_lock_for_sunk_advantage(
                    cur_lock,
                    lock_credit,
                    lock_buy_now,
                    pid,
                    cred,
                    cand_buy_now,
                    my_items=my_items,
                    selected_augments=selected_augments,
                )
            )
            if sw_ok and cred > best_inv_gold:
                best_inv_gold = cred
                best_inv_id = pid
                best_inv_comp_ids = cids
                best_inv_reason = sw_reason or "sunk_cost_advantage_switch"
        if best_inv_id:
            cur_lock = best_inv_id
            if best_inv_id in clean_committed:
                clean_committed.remove(best_inv_id)
            clean_committed = [
                cid
                for cid in clean_committed
                if not items_mutually_exclusive_in_plan(
                    cid, best_inv_id, selected_augments=selected_augments, owned_items=my_items, store=store
                )
                and not is_lost_chapter_plan_blocked(
                    cid, (best_inv_id,), selected_augments=selected_augments, store=store
                )
            ]
            clean_committed.insert(0, best_inv_id)
            overridden = True
            override_reason = best_inv_reason
            chosen_gold = best_inv_gold
            chosen_comp_ids = best_inv_comp_ids

    # Preserve locked_next_item and committed core slots without midgame threat reshuffling; only pad open tail slots from proposed
    if cur_lock:
        if cur_lock in clean_committed:
            clean_committed.remove(cur_lock)
        clean_committed.insert(0, cur_lock)
    elif clean_committed:
        cur_lock = clean_committed[0]
        chosen_gold, chosen_comp_ids = _owned_component_credit_with_matched(store, cur_lock, list(my_items))
    elif clean_proposed:
        cur_lock = clean_proposed[0]
        clean_committed.append(cur_lock)
        chosen_gold, chosen_comp_ids = _owned_component_credit_with_matched(store, cur_lock, list(my_items))

    _append_non_conflicting_plan_items(
        clean_committed,
        clean_proposed,
        limit=5,
        selected_augments=selected_augments,
        owned_items=my_items,
        store=store,
    )

    new_plan = _prioritize_unowned_multi_force_items(
        store, clean_committed, my_items, selected_augments, hero_id, active_profile, limit=5
    )
    if new_plan and new_plan[0] != cur_lock:
        cur_lock = new_plan[0]
        chosen_gold, chosen_comp_ids = _owned_component_credit_with_matched(store, cur_lock, list(my_items))
        if prev_lock and cur_lock != prev_lock:
            overridden = True
            if not override_reason:
                override_reason = "multi_force_quest_lock"
    if cur_lock_purged and prev_lock and cur_lock == prev_lock:
        overridden = False
        override_reason = ""
    trace = {
        "overridden": overridden,
        "override_reason": override_reason,
        "committed_component_ids": chosen_comp_ids,
        "committed_gold": chosen_gold,
        "previous_route": previous_route,
        "new_route": _format_route_str(cur_lock, new_plan),
        "matchup_hero_profile": _resolve_trace_profile(
            store, hero_id, my_items, selected_augments, new_plan or clean_proposed, preferred_profile=active_profile
        ),
    }
    return cur_lock, new_plan, trace
