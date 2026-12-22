"""Live player stat estimators & dynamic augment gating (e.g. 1098 急急小子 ability haste)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping, Sequence

from hex_helper.data.store import DataStore
from hex_helper.scoring.build_synergy import normalize_item_id


# Regex matching DataDragon item description Ability Haste tags (CN / TW / EN, including Ornn upgrades)
_ABILITY_HASTE_DESC_RE = re.compile(
    r"<(?:attention|ornnBonus)>\s*(\d+(?:\.\d+)?)\s*</(?:attention|ornnBonus)>\s*(?:技能急速|技能加速|Ability\s*Haste)",
    re.IGNORECASE,
)

# Conservative lower-bound Ability Haste fallback synced 1:1 with 16.24 ddragon_items.json
# when description text is absent or uses an unmatched locale.
# Note: 3161 (朔极之矛) grants 25 basic-ability haste via passive prose without <attention> tag.
_ITEM_ABILITY_HASTE_FALLBACK: dict[str, float] = {
    # Boots & components
    "3158": 10.0,  # 明朗之靴
    "3108": 10.0,  # 恶魔法典
    "3133": 10.0,  # 考尔菲德的战锤
    "3067": 10.0,  # 燃烧宝石
    "3802": 10.0,  # 遗失的章节
    "3024": 10.0,  # 冰川圆盾
    "3057": 10.0,  # 耀光
    "4642": 10.0,  # 班德尔玻璃镜
    # Mage / AP haste items
    "6655": 10.0,  # 卢登的回声
    "2503": 20.0,  # 黯炎火炬
    "3118": 15.0,  # 残疫
    "4629": 25.0,  # 星界驱驰
    "3165": 15.0,  # 莫雷洛秘典
    "3152": 10.0,  # 海克斯科技火箭腰带
    "3100": 10.0,  # 巫妖之祸
    "3115": 15.0,  # 纳什之牙
    "4628": 25.0,  # 视界专注
    "3003": 25.0,  # 大天使之杖
    "3040": 25.0,  # 炽天使之拥
    "3137": 20.0,  # 蜕生
    "8010": 15.0,  # 放血者的诅咒
    # Support haste items
    "6617": 20.0,  # 月石再生器
    "6620": 20.0,  # 海利亚的回响
    "3107": 15.0,  # 救赎
    "3222": 15.0,  # 米凯尔的祝福
    "4005": 15.0,  # 帝国指令
    "2065": 15.0,  # 舒瑞娅的战歌
    "3011": 15.0,  # 炼金科技纯化器
    "6616": 10.0,  # 流水法杖
    # AD / Fighter / Assassin haste items
    "3071": 20.0,  # 黑色切割者
    "3078": 15.0,  # 三相之力
    "3161": 25.0,  # 朔极之矛 (被动基础技能急速，无 <attention> 面板)
    "3074": 15.0,  # 贪欲九头蛇
    "6610": 10.0,  # 焚天
    "6333": 15.0,  # 死亡之舞
    "3156": 15.0,  # 玛莫提乌斯之噬
    "6696": 20.0,  # 公理圆弧
    "6697": 10.0,  # 狂妄
    "6692": 15.0,  # 星蚀
    "6694": 15.0,  # 赛瑞尔达的怨恨
    "3508": 20.0,  # 夺萃之镰
    "3004": 15.0,  # 魔宗
    "3042": 15.0,  # 魔切
    "3179": 15.0,  # 排眼刀
    "6698": 10.0,  # 亵渎九头蛇
    "6609": 15.0,  # 炼金朋克链锯剑
    # Tank haste items
    "3110": 20.0,  # 冰霜之心
    "3065": 10.0,  # 振奋盔甲
    "3050": 10.0,  # 基克的聚合
    "3109": 10.0,  # 骑士之誓
    "3190": 10.0,  # 钢铁烈阳之匣
    "3068": 10.0,  # 日炎圣盾
    "6664": 10.0,  # 璀璨回响
    "6662": 20.0,  # 冰脉护手
    "3119": 15.0,  # 凛冬之临
    "3121": 15.0,  # 末日寒冬
    "2502": 15.0,  # 无终恨意
}

# Verified 16.24 global Ability Haste augments (strictly excludes single-skill Q/W/E & R-only augments)
AUGMENT_ABILITY_HASTE_MAP: dict[str, float] = {
    "1004": 50.0,  # 回归基本功 (禁R换小技能伤盾奶与高额全局急速)
    "1030": 35.0,  # 尤里卡 (法强按比例转化技能急速，保守保底)
    "1068": 60.0,  # 循环往复 (直接获得高额基础技能急速)
    "1388": 50.0,  # 无限循环往复 (基础加急速且参与击杀无限叠急速)
    "2018": 35.0,  # 纯粹主义者 - 术师 (冷却缩减与攻速转急速)
}


@dataclass(frozen=True)
class Haste1098Adjustment:
    """Live Ability Haste evaluation result for Augment 1098 (急急小子)."""

    delta: float
    verdict: str  # "neutral" | "round_decay" | "stat_bonus"
    label: str
    reason: str
    bypass_negative_stage_shift: bool
    eff_ah: float


def _extract_item_ability_haste(store: DataStore | None, raw_item_id: str) -> float:
    iid = str(raw_item_id or "").strip()
    if not iid:
        return 0.0
    nid = normalize_item_id(iid)
    if store is not None:
        for candidate_id in (iid, nid) if nid and nid != iid else (iid,):
            info = store.get_item_info(candidate_id)
            if info is None:
                continue
            stats = info.stats or {}
            for key in ("FlatAbilityHasteMod", "AbilityHaste", "abilityHaste"):
                raw_val = stats.get(key)
                if raw_val is not None:
                    try:
                        val = float(raw_val)
                        if val > 0.0:
                            return val
                    except (TypeError, ValueError):
                        pass
            desc = str(getattr(info, "description", "") or "")
            if desc:
                m = _ABILITY_HASTE_DESC_RE.search(desc)
                if m is not None:
                    try:
                        val = float(m.group(1))
                        if val > 0.0:
                            return val
                    except (TypeError, ValueError):
                        pass
    return float(_ITEM_ABILITY_HASTE_FALLBACK.get(nid or iid, 0.0))


def estimate_effective_ability_haste(
    store: DataStore | None,
    hero_id: str | None,
    my_items: Sequence[str] = (),
    selected_augments: Sequence[str] = (),
    my_stats: Mapping[str, Any] | None = None,
) -> tuple[float, bool]:
    """Dual-source live Ability Haste estimator: returns (max(live, item+aug fallback), has_live_stat)."""
    _ = hero_id  # reserved for hero-specific passives if needed later
    live_ah = 0.0
    has_live_stat = False
    if my_stats:
        raw_live = my_stats.get("abilityHaste")
        if raw_live is None:
            raw_live = my_stats.get("ability_haste")
        if raw_live is not None and not isinstance(raw_live, bool):
            try:
                live_ah = max(0.0, float(raw_live))
                has_live_stat = True
            except (TypeError, ValueError):
                live_ah = 0.0
                has_live_stat = False

    item_ah = 0.0
    for raw_iid in my_items:
        item_ah += _extract_item_ability_haste(store, str(raw_iid))

    aug_ah = 0.0
    for raw_aid in {str(a).strip() for a in selected_augments if str(a).strip()}:
        aug_ah += AUGMENT_ABILITY_HASTE_MAP.get(raw_aid, 0.0)

    fallback_ah = max(0.0, item_ah + aug_ah)
    return round(max(live_ah, fallback_ah), 1), has_live_stat


def evaluate_haste_1098_live_adjustment(
    store: DataStore | None,
    hero_id: str,
    my_items: Sequence[str],
    selected_augments: Sequence[str],
    *,
    eff_round: int,
    game_time_s: float = 0.0,
    my_stats: Mapping[str, Any] | None = None,
) -> Haste1098Adjustment:
    """Evaluate 1098 (急急小子) across R1-R4 using continuous live Ability Haste scaling (DL-01)."""
    eff_ah, _has_live = estimate_effective_ability_haste(
        store,
        hero_id,
        my_items=my_items,
        selected_augments=selected_augments,
        my_stats=my_stats,
    )
    ah_int = int(round(eff_ah))
    t = float(game_time_s or 0.0)
    is_r4 = (int(eff_round or 0) >= 4) or (t >= 690.0)
    is_r3 = (not is_r4) and ((int(eff_round or 0) == 3) or (450.0 <= t < 690.0))

    if is_r4:
        if eff_ah >= 50.0:
            return Haste1098Adjustment(
                delta=2.0,
                verdict="stat_bonus",
                label="高急速即效",
                reason=f"当前{ah_int}高急速即效，选完立即转化高额移速",
                bypass_negative_stage_shift=True,
                eff_ah=eff_ah,
            )
        if eff_ah <= 15.0:
            return Haste1098Adjustment(
                delta=-16.0,
                verdict="round_decay",
                label="末轮无急速",
                reason=f"第4轮仅{ah_int}技能急速，移速转化接近白板，优先即时战力",
                bypass_negative_stage_shift=False,
                eff_ah=eff_ah,
            )
        if eff_ah < 40.0:
            # Continuous linear taper from -16.0 at AH=15 to 0.0 at AH=40
            raw_d = round(-16.0 * (40.0 - eff_ah) / 25.0, 1)
            if raw_d <= -1.5:
                return Haste1098Adjustment(
                    delta=raw_d,
                    verdict="round_decay",
                    label="末轮低急速",
                    reason=f"第4轮仅{ah_int}技能急速，移速转化偏低，谨慎选取",
                    bypass_negative_stage_shift=False,
                    eff_ah=eff_ah,
                )
        return Haste1098Adjustment(
            delta=0.0,
            verdict="neutral",
            label="急速即效",
            reason=f"当前{ah_int}技能急速，选完即可转化为移速",
            bypass_negative_stage_shift=False,
            eff_ah=eff_ah,
        )

    if is_r3:
        if eff_ah >= 50.0:
            return Haste1098Adjustment(
                delta=0.0,
                verdict="neutral",
                label="急速即效",
                reason=f"当前{ah_int}高急速即效，直接转化为高额移速",
                bypass_negative_stage_shift=True,
                eff_ah=eff_ah,
            )
        if eff_ah <= 15.0:
            return Haste1098Adjustment(
                delta=-8.5,
                verdict="round_decay",
                label="0急速折价",
                reason=f"第3轮仅{ah_int}技能急速，当前路线移速转化收益偏低",
                bypass_negative_stage_shift=False,
                eff_ah=eff_ah,
            )
        if eff_ah < 35.0:
            # Continuous linear taper from -8.5 at AH=15 to 0.0 at AH=35
            raw_d = round(-8.5 * (35.0 - eff_ah) / 20.0, 1)
            if raw_d <= -1.5:
                return Haste1098Adjustment(
                    delta=raw_d,
                    verdict="round_decay",
                    label="低急速折价",
                    reason=f"第3轮仅{ah_int}技能急速，移速转化收益偏低",
                    bypass_negative_stage_shift=False,
                    eff_ah=eff_ah,
                )
        return Haste1098Adjustment(
            delta=0.0,
            verdict="neutral",
            label="急速即效",
            reason=f"当前{ah_int}技能急速，选完即可转化为移速",
            bypass_negative_stage_shift=False,
            eff_ah=eff_ah,
        )

    # R1 / R2: never kill big-data high-tier score, explain why 0 AH still rates high
    if eff_ah < 20.0:
        return Haste1098Adjustment(
            delta=0.0,
            verdict="neutral",
            label="待堆急速",
            reason="待堆急速起效：后续补技能急速装备可转化为高额移速",
            bypass_negative_stage_shift=False,
            eff_ah=eff_ah,
        )
    return Haste1098Adjustment(
        delta=0.0,
        verdict="neutral",
        label="急速即效",
        reason=f"当前{ah_int}急速即效：直接按技能急速转化为移速",
        bypass_negative_stage_shift=False,
        eff_ah=eff_ah,
    )


def apply_haste_1098_to_advice(
    item: Any,
    advice_cls: type[Any],
    store: DataStore | None,
    hero_id: str,
    my_items: Sequence[str],
    selected_augments: Sequence[str],
    *,
    eff_round: int,
    game_time_s: float = 0.0,
    my_stats: Mapping[str, Any] | None = None,
) -> tuple[Any, bool, bool]:
    """Patch a non-decay 1098 PickerCardComboAdvice; returns (advice, bypass_neg_stage, keep_reason)."""
    if getattr(item, "augment_id", "") != "1098" or getattr(item, "verdict", "") == "round_decay":
        return item, False, False
    h1098 = evaluate_haste_1098_live_adjustment(
        store,
        hero_id,
        my_items,
        selected_augments,
        eff_round=eff_round,
        game_time_s=game_time_s,
        my_stats=my_stats,
    )
    bypass = bool(h1098.bypass_negative_stage_shift)
    if getattr(item, "verdict", "") == "neutral" and h1098.verdict in ("stat_bonus", "neutral"):
        patched = advice_cls(
            slot_index=item.slot_index,
            augment_id=item.augment_id,
            name=item.name,
            rarity=item.rarity,
            verdict=h1098.verdict,
            verdict_label=h1098.label,
            combo_delta=round(h1098.delta, 1) if h1098.verdict == "stat_bonus" else 0.0,
            reason=h1098.reason,
            combo_name="",
            gamble=False,
        )
        return patched, bypass, True
    return item, bypass, False
