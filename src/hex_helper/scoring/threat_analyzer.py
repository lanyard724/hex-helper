"""Single-source-of-truth enemy healing threat modeling & continuous anti-heal scoring."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from hex_helper.data.hero_signatures import get_hero_signature_db
from hex_helper.data.provider import ItemStaticInfo
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import item_is_owned, normalize_item_id

# Two-tier healing champions:
# Tier 1: Core kit sustain regardless of defensive/offensive build
CORE_MECHANIC_HEAL_HEROES: frozenset[str] = frozenset(
    {
        "亚托克斯", "Aatrox",
        "蒙多医生", "蒙多", "DrMundo",
        "索拉卡", "Soraka",
        "弗拉基米尔", "Vladimir",
        "沃里克", "Warwick",
        "斯维因", "Swain",
        "米利欧", "Milio",
        "布莱尔", "Briar",
        "悠米", "Yuumi",
        "塔里克", "Taric",
        "俄洛伊", "Illaoi",
        "扎克", "Zac",
    }
)

# Tier 2: Healing depends heavily on bruiser/tank/enchanter items (reduced when built full lethality/burst AP)
BUILD_DEPENDENT_HEAL_HEROES: frozenset[str] = frozenset(
    {
        "凯隐", "Kayn",
        "茂凯", "Maokai",
        "塞拉斯", "Sylas",
        "娜美", "Nami",
        "娑娜", "Sona",
        "萨勒芬妮", "Seraphine",
        "莎弥拉", "萨弥拉", "Samira",
        "妮菈", "Nilah",
        "德莱厄斯", "Darius",
        "赫卡里姆", "Hecarim",
        "沃利贝尔", "Volibear",
        "费德提克", "Fiddlesticks",
    }
)

BACKLINE_HEAL_HEROES: frozenset[str] = frozenset(
    {
        "索拉卡", "Soraka",
        "米利欧", "Milio",
        "悠米", "Yuumi",
        "娜美", "Nami",
        "娑娜", "Sona",
        "萨勒芬妮", "Seraphine",
        "弗拉基米尔", "Vladimir",
    }
)

# Backward-compatible union exported via matchup_optimizer
HIGH_HEAL_HEROES: set[str] = set(CORE_MECHANIC_HEAL_HEROES | BUILD_DEPENDENT_HEAL_HEROES)

# Real sustain / lifesteal / heal-shield power items (3111 Mercury's Treads & 3147 Haunting Guise purged!)
HEAL_ITEM_IDS: set[str] = {
    "3153",  # 破败王者之刃
    "3072",  # 饮血剑
    "3074",  # 贪欲九头蛇
    "6673",  # 不朽盾弓
    "3065",  # 振奋盔甲
    "6617",  # 月石再生器
    "6610",  # 焚天
    "4633",  # 裂隙制造者
    "2517",  # 无穷饥渴
    "2510",  # 黄昏与黎明
    "2525",  # 原生质护带
    "2526",  # 耳语头环
    "2530",  # 歌之权冠
    "4011",  # 花晓之剑
    "3107",  # 救赎
    "6620",  # 海力亚的回响
    "6621",  # 黎明核心
}

ACTIVE_GW_ITEM_IDS: frozenset[str] = frozenset({"3033", "3165", "6609", "3123", "3916"})
PASSIVE_GW_ITEM_IDS: frozenset[str] = frozenset({"3075", "3076"})
ALL_GW_ITEM_IDS: frozenset[str] = ACTIVE_GW_ITEM_IDS | PASSIVE_GW_ITEM_IDS

GRIEVOUS_WOUNDS_ITEMS: frozenset[str] = frozenset({"3033", "3165", "6609", "3075", "3123", "3916"})
OFFENSIVE_GW_ITEMS: frozenset[str] = frozenset({"3033", "6609", "3123", "3165", "3916"})
SLOT1_COMPLETE_GW_IDS: frozenset[str] = frozenset({"3165", "3033", "6609", "3075"})

GW_COMPONENT_FOR_COMPLETE: dict[str, str] = {
    "3165": "3916",  # 莫雷洛秘典 <- 湮灭宝珠
    "3033": "3123",  # 凡性的提醒 <- 死刑宣告
    "6609": "3123",  # 炼金朋克链锯剑 <- 死刑宣告
    "3075": "3076",  # 荆棘之甲 <- 棘刺背心
}
GW_COMPONENT_BASE_COST: dict[str, int] = {
    "3916": 800,
    "3123": 800,
    "3076": 800,
}

# Ally hero GW application affinity
EASY_GW_APPLIER_HERO_IDS: frozenset[str] = frozenset(
    {
        "15",   # 希维尔
        "17",   # 提莫
        "22",   # 艾希
        "25",   # 莫甘娜
        "29",   # 图奇
        "30",   # 卡尔萨斯
        "32",   # 阿木木
        "37",   # 娑娜
        "43",   # 卡尔玛
        "50",   # 斯维因
        "57",   # 茂凯
        "61",   # 奥莉安娜
        "63",   # 布兰德
        "68",   # 兰博
        "69",   # 卡西奥佩娅
        "74",   # 黑默丁格
        "90",   # 玛尔扎哈
        "99",   # 拉克丝
        "101",  # 泽拉斯
        "112",  # 维克托
        "136",  # 奥瑞利安·索尔
        "143",  # 婕拉
        "147",  # 萨勒芬妮
        "161",  # 维克兹
        "267",  # 娜美
        "876",  # 莉莉娅
        "902",  # 米利欧
        "910",  # 彗
    }
)

SINGLE_TARGET_BURST_OR_HYPERCARRY_HERO_IDS: frozenset[str] = frozenset(
    {
        "7",    # 乐芙兰
        "18",   # 崔丝塔娜
        "28",   # 伊芙琳
        "38",   # 卡萨丁
        "51",   # 凯特琳
        "67",   # 薇恩
        "84",   # 阿卡丽
        "91",   # 泰隆
        "96",   # 克格莫
        "105",  # 菲兹
        "107",  # 雷恩加尔
        "119",  # 德莱文
        "121",  # 卡兹克
        "145",  # 卡莎
        "222",  # 金克丝
        "238",  # 劫
        "246",  # 奇亚娜
        "523",  # 厄斐琉斯
        "895",  # 尼菈
    }
)

VALID_GW_OVERRIDES: frozenset[str] = frozenset({"auto", "force", "suppress"})

PURE_TANK_MR_DEFENSE_ITEMS: frozenset[str] = frozenset({"2504", "4401", "3065", "8020", "6664"})
_NON_PURE_TANK_MR_EXCLUSIONS: frozenset[str] = frozenset({"3139", "3140", "3111", "3173", "3091", "3156", "3102"})


@dataclass(frozen=True)
class GwScoringResult:
    pos_delta: float
    pen_delta: float
    clamp_negative_base: bool
    apply_slot1_gate: bool
    reason: str
    tag: str


def normalize_gw_override(val: str | None) -> str:
    s = str(val or "").strip().lower()
    return s if s in VALID_GW_OVERRIDES else "auto"


def next_gw_override(current: str | None) -> str:
    cur = normalize_gw_override(current)
    if cur == "auto":
        return "force"
    if cur == "force":
        return "suppress"
    return "auto"


def _hero_names_for_match(
    champion_name: str,
    raw_champion_name: str,
    store: DataStore | None,
    hero_id: str = "",
) -> set[str]:
    names: set[str] = set()
    if champion_name:
        names.add(champion_name.strip())
    if raw_champion_name:
        names.add(raw_champion_name.replace("game_character_displayname_", "").strip())
    if store is not None:
        h = None
        if hero_id:
            h = store.get_hero(str(hero_id))
        if h is None and champion_name:
            h = store.find_hero_by_name(champion_name)
        if h is None and raw_champion_name:
            h = store.find_hero_by_name(raw_champion_name)
        if h is not None:
            if h.name:
                names.add(h.name)
            alias = store.static.get_champion_alias(h.hero_id)
            if alias:
                names.add(alias)
    return {n for n in names if n}


def _classify_enemy_build_style(
    store: DataStore | None,
    item_ids: Sequence[str],
) -> tuple[int, int, int]:
    """Return (heal_item_count, sustain_tank_complete_count, pure_burst_complete_count)."""
    heal_item_cnt = 0
    sustain_tank_cnt = 0
    pure_burst_cnt = 0

    for raw_iid in item_ids:
        iid = str(raw_iid or "").strip()
        if not iid:
            continue
        norm = normalize_item_id(iid)
        info = store.get_item_info(iid) if store is not None else None
        if info is not None and (not info.stats) and norm and norm != iid:
            alt_info = store.get_item_info(norm)
            if alt_info.stats or alt_info.gold > 0:
                info = alt_info
        st = info.stats if info is not None else {}
        tags = tuple(info.tags) if info is not None else ()
        ls = float(st.get("PercentLifeStealMod", 0.0) or 0.0)

        is_heal_item = bool(norm in HEAL_ITEM_IDS or iid in HEAL_ITEM_IDS or ls > 0.0)
        if is_heal_item:
            heal_item_cnt += 1

        is_complete = bool(
            info is not None
            and (info.category == "complete_equipment" or info.gold >= 2200)
        )
        if not is_complete:
            continue

        hp = float(st.get("FlatHPPoolMod", 0.0) or 0.0)
        arm = float(st.get("FlatArmorMod", 0.0) or 0.0)
        mr = float(st.get("FlatSpellBlockMod", 0.0) or 0.0)
        ap = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
        ad = float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0)
        crit = float(st.get("FlatCritChanceMod", 0.0) or 0.0)
        is_enchanter = ("ManaRegen" in tags or "Heal" in tags) and ap <= 75.0 and ad <= 0.0

        if (
            is_heal_item
            or arm >= 30.0
            or mr >= 30.0
            or is_enchanter
            or (hp >= 350.0 and ap <= 40.0)
            or (hp >= 250.0 and ad >= 25.0)
        ):
            sustain_tank_cnt += 1
        elif (ap >= 65.0 and arm <= 0.0 and mr <= 0.0 and ad <= 0.0) or (
            ad >= 35.0 and hp <= 0.0 and arm <= 0.0 and mr <= 0.0 and crit >= 0.0
        ):
            pure_burst_cnt += 1

    return heal_item_cnt, sustain_tank_cnt, pure_burst_cnt


def score_enemy_heal_contribution(
    store: DataStore | None,
    *,
    champion_name: str = "",
    raw_champion_name: str = "",
    hero_id: str = "",
    item_ids: Sequence[str] = (),
    player_weight: float = 1.0,
) -> tuple[float, bool]:
    """Compute single-enemy healing threat contribution and whether they are a backline healer.

    Distinguishes core kit healers vs build-dependent healers (discounting full-lethality
    or full-burst AP builds like Shadow Assassin Kayn / AP Maokai / full-AP Sylas).
    """
    w = max(0.7, min(1.6, float(player_weight)))
    heal_item_cnt, sustain_tank_cnt, pure_burst_cnt = _classify_enemy_build_style(store, item_ids)
    names = _hero_names_for_match(champion_name, raw_champion_name, store, hero_id=hero_id)

    is_core_heal = bool(names & CORE_MECHANIC_HEAL_HEROES)
    is_build_dep_heal = (not is_core_heal) and bool(names & BUILD_DEPENDENT_HEAL_HEROES)
    is_backline_healer = bool(names & BACKLINE_HEAL_HEROES)

    heal_score = heal_item_cnt * 0.50 * w

    if is_core_heal:
        if pure_burst_cnt >= 1 and heal_item_cnt == 0 and sustain_tank_cnt == 0 and w <= 1.05:
            heal_score += 0.95 * w
        else:
            heal_score += 1.15 * w
    elif is_build_dep_heal:
        if heal_item_cnt > 0 or sustain_tank_cnt > 0:
            heal_score += 0.95 * w
        elif pure_burst_cnt >= 1:
            # Blue Kayn, AP Sapling Maokai, pure-burst Sylas/Sona/Nami without sustain items
            heal_score += 0.35 * w
        else:
            heal_score += 0.65 * w

    return round(heal_score, 4), is_backline_healer


def scan_ally_grievous_coverage(
    store: DataStore | None,
    allies: Sequence[PlayerLiveInfo],
) -> tuple[bool, bool, bool]:
    """Return (ally_has_active_gw, ally_has_passive_gw, ally_has_any_gw) using normalized IDs."""
    has_active = False
    has_passive = False
    for p in allies:
        for raw_iid in p.item_ids:
            nid = normalize_item_id(str(raw_iid))
            if not nid:
                continue
            if nid in ACTIVE_GW_ITEM_IDS:
                has_active = True
            elif nid in PASSIVE_GW_ITEM_IDS:
                has_passive = True
            elif store is not None:
                info = store.get_item_info(nid)
                if info.has_grievous:
                    if nid in PASSIVE_GW_ITEM_IDS:
                        has_passive = True
                    else:
                        has_active = True
    return has_active, has_passive, (has_active or has_passive)


def effective_component_credit_for_item(
    store: DataStore,
    item_id: str,
    my_items: Sequence[str],
    owned_complete_count: int,
    raw_credit: int,
) -> int:
    """Suppress premature >=700G rush-to-complete boost from holding an 800G GW component early.

    For slots 0-2 (owned_complete_count < 3), holding Oblivion Orb (3916), Executioner's
    Calling (3123), or Bramble Vest (3076) should apply Grievous Wounds cheaply without forcing
    a 2850-3000G complete GW upgrade ahead of core items. Once extra non-GW components >= 800G
    are bought, honor the player's intentional upgrade.
    """
    if owned_complete_count >= 3 or raw_credit <= 0:
        return int(raw_credit)
    nid = normalize_item_id(str(item_id))
    comp_id = GW_COMPONENT_FOR_COMPLETE.get(nid)
    if not comp_id or not item_is_owned(comp_id, my_items):
        return int(raw_credit)
    comp_gold = store.get_item_info(comp_id).gold if store is not None else 0
    deduct = comp_gold if comp_gold > 0 else GW_COMPONENT_BASE_COST.get(comp_id, 800)
    return max(0, int(raw_credit) - int(deduct))


def compute_gw_pressure(enemy_heal_score: float, *, gw_override: str = "auto") -> float:
    """Continuous smooth pressure in [0.0, 1.0] across enemy_heal_score without hard cliff jumps."""
    mode = normalize_gw_override(gw_override)
    if mode == "suppress":
        return 0.0
    eff_heal = max(float(enemy_heal_score), 3.4) if mode == "force" else float(enemy_heal_score)
    return round(max(0.0, min(1.0, (eff_heal - 1.25) / 2.0)), 4)


def _ally_gw_applier_multiplier(hero_id: str | int | None, owned_complete_count: int) -> float:
    hid = str(hero_id or "").strip()
    if hid in EASY_GW_APPLIER_HERO_IDS:
        return 1.12
    if hid in SINGLE_TARGET_BURST_OR_HYPERCARRY_HERO_IDS:
        return 0.68 if owned_complete_count <= 1 else 0.90
    return 1.0


def compute_gw_item_adjustment(
    *,
    item_id: str,
    hero_id: str | int | None,
    my_items: Sequence[str],
    my_gold: float,
    owned_complete_count: int,
    enemy_heal_score: float,
    ally_has_active_grievous: bool,
    ally_only_passive_grievous: bool,
    enemy_backline_heal_count: int,
    is_non_crit_ad_bruiser: bool,
    eff_def_scale: float,
    fun_def_mult: float,
    extra_non_gw_credit: int,
    gw_override: str = "auto",
) -> GwScoringResult:
    """Compute continuous rolling anti-heal adjustment with slot-1 hard gating and 800G hold logic."""
    nid = normalize_item_id(str(item_id))
    mode = normalize_gw_override(gw_override)

    if mode == "suppress":
        return GwScoringResult(
            pos_delta=0.0,
            pen_delta=-2.6,
            clamp_negative_base=False,
            apply_slot1_gate=(owned_complete_count == 0),
            reason="已设为免出重伤，延后重伤装备",
            tag="",
        )

    # Hard rule: 0 completed items -> NEVER put complete GW items (3165/3033/6609/3075) or 800G components in Slot 1
    if owned_complete_count == 0:
        if nid in SLOT1_COMPLETE_GW_IDS:
            return GwScoringResult(
                pos_delta=0.0,
                pen_delta=0.0,
                clamp_negative_base=False,
                apply_slot1_gate=True,
                reason="首件优先核心大件，重伤装延后或先补800G挂件",
                tag="中后期装",
            )
        # 800G GW components in slot 1 use the dedicated non-blocking hint strip instead of hijacking next_items[0]
        return GwScoringResult(
            pos_delta=0.0,
            pen_delta=0.0,
            clamp_negative_base=False,
            apply_slot1_gate=False,
            reason="",
            tag="",
        )

    eff_heal = max(float(enemy_heal_score), 3.4) if mode == "force" else float(enemy_heal_score)

    # Holding an 800G GW component in early-to-mid game (slots 1-2) satisfies GW without rushing the full upgrade
    comp_id = GW_COMPONENT_FOR_COMPLETE.get(nid)
    if (
        mode != "force"
        and owned_complete_count < 3
        and comp_id
        and item_is_owned(comp_id, my_items)
        and extra_non_gw_credit < 800
    ):
        return GwScoringResult(
            pos_delta=0.0,
            pen_delta=-1.2,
            clamp_negative_base=False,
            apply_slot1_gate=False,
            reason="已持800G重伤挂件，先合核心大件，第4-5件再升级",
            tag="",
        )

    # Ally coverage tiering (skipped when player explicitly clicked "急需重伤")
    if mode != "force":
        if ally_has_active_grievous:
            return GwScoringResult(
                pos_delta=0.0,
                pen_delta=-2.0,
                clamp_negative_base=False,
                apply_slot1_gate=False,
                reason="队友已有主动重伤，优先级下调",
                tag="",
            )
        if ally_only_passive_grievous:
            if enemy_backline_heal_count >= 1:
                return GwScoringResult(
                    pos_delta=0.0,
                    pen_delta=-0.4,
                    clamp_negative_base=False,
                    apply_slot1_gate=False,
                    reason="队友仅反甲，敌有后排回复可按需补主动重伤",
                    tag="",
                )
            return GwScoringResult(
                pos_delta=0.0,
                pen_delta=-1.8,
                clamp_negative_base=False,
                apply_slot1_gate=False,
                reason="队友已有反甲重伤，优先级下调",
                tag="",
            )

    pressure = compute_gw_pressure(eff_heal, gw_override=mode)
    if pressure <= 0.0:
        return GwScoringResult(0.0, 0.0, False, False, "", "")

    slot_mult = (0.76 + 0.24 * pressure) if owned_complete_count == 1 else 1.0
    fun_mult = 0.72 if (fun_def_mult < 1.0 and mode != "force") else 1.0
    applier_mult = _ally_gw_applier_multiplier(hero_id, owned_complete_count)

    reason = "敌方高回复且我方尚无主动重伤"
    if mode == "force":
        reason = "已标记急需重伤，优先补齐重伤对策"

    if is_non_crit_ad_bruiser and nid == "6609":
        base_cap = 5.8
        if mode != "force":
            reason = "敌方高回复，近战战士优先链锯剑重伤"
    elif is_non_crit_ad_bruiser and nid == "3033":
        base_cap = 1.6
        if mode != "force":
            reason = "非暴击战士慎出凡性，优先链锯剑重伤"
    elif nid == "3075":
        base_cap = 5.6 * max(0.35, float(eff_def_scale))
        if mode != "force":
            reason = (
                "敌方高回复，流派核心成型后补反甲重伤"
                if fun_def_mult < 1.0
                else "敌方高回复且我方尚无主动重伤"
            )
    elif nid in ("3123", "3916"):
        base_cap = 3.8 if my_gold < 2200 else 1.5
    else:
        base_cap = 5.6

    gw_add = round(min(6.0, base_cap * pressure * slot_mult * fun_mult * applier_mult), 2)
    clamp_neg = bool(
        (eff_heal >= 1.8 or mode == "force")
        and (mode == "force" or (not ally_has_active_grievous and not ally_only_passive_grievous))
    )
    tag = "必出重伤" if (gw_add >= 2.2 or mode == "force") else ("对策重伤" if gw_add >= 1.0 else "")
    return GwScoringResult(
        pos_delta=gw_add,
        pen_delta=0.0,
        clamp_negative_base=clamp_neg,
        apply_slot1_gate=False,
        reason=reason,
        tag=tag,
    )


def compute_early_gw_component_hint(
    *,
    profile: str,
    my_items: Sequence[str],
    owned_complete_count: int,
    enemy_heal_score: float,
    ally_has_active_grievous: bool,
    gw_override: str = "auto",
) -> tuple[str, str]:
    """Return optional non-blocking 800G GW component hint when still on 0 completed items."""
    if owned_complete_count != 0:
        return "", ""
    mode = normalize_gw_override(gw_override)
    if mode == "suppress":
        return "", ""
    if ally_has_active_grievous and mode != "force":
        return "", ""
    if any(item_is_owned(gw_id, my_items) for gw_id in ALL_GW_ITEM_IDS):
        return "", ""
    if mode != "force" and float(enemy_heal_score) < 2.2:
        return "", ""

    prof = str(profile or "AP").strip().upper()
    if prof == "AD":
        return "3123", "高回复可选过渡：先补800G【死刑宣告】压回复（首件照常合核心，先不急合大件）"
    if prof == "TANK":
        return "3076", "高回复可选过渡：先补800G【棘刺背心】压回复（首件照常合核心）"
    return "3916", "高回复可选过渡：先补800G【湮灭宝珠】压回复（首件照常合核心，先不急合鬼书）"


def _resolve_player_hero_id(store: DataStore | None, player: PlayerLiveInfo) -> str:
    """Resolve canonical hero_id from live player display/raw names using store or hero_signatures."""
    cname = str(player.champion_name or "").strip()
    raw_clean = str(player.raw_champion_name or "").replace("game_character_displayname_", "").strip()
    if store is not None:
        h = store.find_hero_by_name(cname) or store.find_hero_by_name(player.raw_champion_name)
        if h is not None:
            return str(h.hero_id)
        cn_map = getattr(store.static, "hero_cn_names", None) or {}
        alias_map = getattr(store.static, "hero_aliases", None) or {}
        low_c = cname.lower()
        low_r = raw_clean.lower()
        for hid_k, cn_v in cn_map.items():
            if cn_v and (cn_v == cname or cn_v.lower() == low_c):
                return str(hid_k)
        for hid_k, al_v in alias_map.items():
            if al_v and (al_v.lower() == low_c or (low_r and al_v.lower() == low_r)):
                return str(hid_k)
    if cname:
        sig = get_hero_signature_db().get("", cname)
        if sig is not None:
            return str(sig.hero_id)
    return ""


def _is_ally_default_ap(store: DataStore | None, hero_id: str, champion_name: str) -> bool:
    """Return True when the champion's static default archetype is AP."""
    if store is not None and hero_id:
        cbs = store.get_core_builds(hero_id)
        recs = store.get_hero_item_recs(hero_id)
        if cbs or recs:
            return store._infer_static_hero_profile(cbs, recs) == "AP"
    sig = get_hero_signature_db().get(hero_id, champion_name)
    if sig is not None:
        if store is not None and store.static.items:
            ap_s = ad_s = tk_s = sup_s = 0.0
            for iid in sig.starter_items or sig.signature_items[:3]:
                info = store.get_item_info(iid)
                st = info.stats or {}
                tags = set(info.tags or ())
                ap_v = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
                ad_v = float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0)
                if ("ManaRegen" in tags or "Heal" in tags) and ap_v <= 75.0 and ad_v <= 0.0:
                    sup_s += 85.0
                    ap_s += ap_v * 0.35
                else:
                    ad_s += ad_v * 1.1 + float(st.get("FlatCritChanceMod", 0.0) or 0.0) * 100.0
                    ap_s += ap_v * 0.85
                    tk_s += (
                        float(st.get("FlatArmorMod", 0.0) or 0.0) * 1.1
                        + float(st.get("FlatSpellBlockMod", 0.0) or 0.0) * 1.1
                        + float(st.get("FlatHPPoolMod", 0.0) or 0.0) * 0.10
                    )
            if (ap_s + ad_s + tk_s + sup_s) > 0.0:
                return ap_s > ad_s * 1.15 and ap_s >= tk_s and ap_s >= sup_s
        arch = sig.archetype or ""
        if ("法核" in arch or "法坦" in arch) and not arch.startswith(("心之钢", "叠钢")) and "软辅" not in arch and "辅助" not in arch:
            return True
    return False


def count_team_ap_champions(
    store: DataStore | None,
    allies: Sequence[PlayerLiveInfo],
    my_hero_id: str | int,
    my_profile: str,
) -> int:
    """Count allied AP damage/caster champions including self (deduplicated by my_hero_id)."""
    hid = str(my_hero_id or "").strip()
    my_names: set[str] = set()
    if hid and store is not None:
        h = store.get_hero(hid)
        if h is not None and h.name:
            my_names.add(h.name)
        alias = store.static.get_champion_alias(hid)
        if alias:
            my_names.add(alias)
        cn_name = (getattr(store.static, "hero_cn_names", None) or {}).get(hid)
        if cn_name:
            my_names.add(cn_name)
        al_name = (getattr(store.static, "hero_aliases", None) or {}).get(hid)
        if al_name:
            my_names.add(al_name)
    my_names_lower = {n.lower() for n in my_names if n}

    ap_count = 1 if str(my_profile or "").strip().upper() == "AP" else 0
    seen_ally_keys: set[str] = set()

    for p in allies:
        p_hid = _resolve_player_hero_id(store, p)
        cname = str(p.champion_name or "").strip()
        raw_clean = str(p.raw_champion_name or "").replace("game_character_displayname_", "").strip()
        if hid and (
            (p_hid and p_hid == hid)
            or (cname and (cname in my_names or cname.lower() in my_names_lower))
            or (raw_clean and raw_clean.lower() in my_names_lower)
        ):
            continue

        dedup_key = f"id:{p_hid}" if p_hid else f"name:{(cname or raw_clean).lower()}"
        if dedup_key != "name:":
            if dedup_key in seen_ally_keys:
                continue
            seen_ally_keys.add(dedup_key)

        non_support_ap = 0.0
        total_ad = 0.0
        total_crit = 0.0
        total_as = 0.0
        support_complete_cnt = 0
        non_support_complete_cnt = 0
        if store is not None:
            for raw_iid in p.item_ids:
                iid = str(raw_iid or "").strip()
                if not iid:
                    continue
                nid = normalize_item_id(iid)
                info = store.get_item_info(iid)
                if not info.stats and nid and nid != iid:
                    alt = store.get_item_info(nid)
                    if alt.stats or alt.gold > 0:
                        info = alt
                st = info.stats or {}
                tags = set(info.tags or ())
                ap_v = float(st.get("FlatMagicDamageMod", 0.0) or 0.0)
                ad_v = float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0)
                crit_v = float(st.get("FlatCritChanceMod", 0.0) or 0.0)
                as_v = float(st.get("PercentAttackSpeedMod", 0.0) or 0.0)
                is_complete = info.category == "complete_equipment" or info.gold >= 2200
                is_enchanter_item = (
                    ("ManaRegen" in tags or "Heal" in tags)
                    and ap_v <= 75.0
                    and ad_v <= 0.0
                    and crit_v <= 0.0
                    and info.category != "consumable"
                )
                if is_enchanter_item:
                    if is_complete:
                        support_complete_cnt += 1
                    continue
                if is_complete:
                    non_support_complete_cnt += 1
                non_support_ap += ap_v
                total_ad += ad_v
                total_crit += crit_v
                total_as += as_v

        ad_power = total_ad + total_crit * 120.0 + total_as * 60.0
        if non_support_ap >= 60.0 and non_support_ap > ad_power:
            ap_count += 1
        elif (
            support_complete_cnt == 0
            and non_support_complete_cnt == 0
            and ad_power < 50.0
            and _is_ally_default_ap(store, p_hid, cname)
        ):
            ap_count += 1

    return ap_count


def compute_low_ap_mr_mismatch_penalty(
    item_info: ItemStaticInfo,
    *,
    enemy_ap_ratio: float,
    top_threat_type: str,
    ally_ap_count: int,
) -> tuple[float, float]:
    """Return (score_penalty, generic_tag_scale) for pure-tank MR items in low-AP lobbies."""
    if item_info is None:
        return 0.0, 1.0
    nid = normalize_item_id(str(item_info.item_id))
    st = item_info.stats or {}
    tags = set(item_info.tags or ())
    is_complete_or_mock = (
        item_info.category == "complete_equipment"
        or item_info.gold >= 2200
        or item_info.gold <= 0
    )
    is_pure_tank_mr = (
        nid in PURE_TANK_MR_DEFENSE_ITEMS
        or (
            nid not in _NON_PURE_TANK_MR_EXCLUSIONS
            and is_complete_or_mock
            and "Boots" not in tags
            and item_info.category != "boots"
            and float(st.get("FlatSpellBlockMod", 0.0) or 0.0) > 0.0
            and float(st.get("FlatArmorMod", 0.0) or 0.0) <= 0.0
            and float(st.get("FlatPhysicalDamageMod", 0.0) or 0.0) <= 0.0
            and float(st.get("FlatMagicDamageMod", 0.0) or 0.0) <= 0.0
            and float(st.get("PercentAttackSpeedMod", 0.0) or 0.0) <= 0.0
            and float(st.get("FlatCritChanceMod", 0.0) or 0.0) <= 0.0
        )
    )
    if not is_pure_tank_mr:
        return 0.0, 1.0

    ap_r = float(enemy_ap_ratio)
    if ap_r <= 0.25 and str(top_threat_type or "").strip().upper() != "AP":
        t_scale = max(0.0, min(1.0, (0.35 - ap_r) / 0.35))
        ally_mult = 0.5 if (int(ally_ap_count) >= 3 and nid == "8020") else 1.0
        pen = round(-6.5 * t_scale * ally_mult, 2)
        tag_scale = round(max(0.20, 1.0 - 0.80 * t_scale * ally_mult), 2)
        return pen, tag_scale
    return 0.0, 1.0
