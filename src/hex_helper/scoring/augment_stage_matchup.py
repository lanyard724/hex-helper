"""Leaf scorer for augment pick-stage (1-4) shifts & enemy damage-skew matchups.

Strict leaf constraints:
- Never import `matchup_optimizer` or `app`.
- Only loads `assets/augment_stage_matchup.json` lazily once per path.
- Exposes independent DL-07 validity flags:
  `has_augment_stage_empirical_data()` and `has_augment_matchup_empirical_data()`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
from typing import Any

from hex_helper.data.augment_mechanics import get_augment_short_mechanic
from hex_helper.scoring.snowball_policy import evaluate_snowball_availability

logger = logging.getLogger(__name__)

ASSET_PATH: Path = (
    Path(__file__).resolve().parents[1] / "assets" / "augment_stage_matchup.json"
)

VALID_STAGE_KEYS: frozenset[str] = frozenset({"1", "2", "3", "4"})
DEFAULT_STAGE_MIN_GAMES: int = 40
DEFAULT_MATCHUP_MIN_GAMES: int = 50
SKEW_RATIO_THRESHOLD: float = 0.60

EMPIRICAL_SCALE: float = 100.0 * 0.65
STAGE_EMPIRICAL_CAP: float = 4.5
MATCHUP_EMPIRICAL_CAP: float = 4.0

# Explicit growth / stacking / quest augments (strong early, decays late).
GROWTH_STAGE_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1041",  # 歌利亚巨人
        "1152",  # 钢化你心
        "1154",  # 海牛阿福的勇士
        "1156",  # 沃格勒特的巫师帽
        "1204",  # 叠角龙
        "1353",  # 坦克引擎
        "1375",  # 吞噬灵魂
        "1388",  # 无限循环往复
        "2055",  # 多重射击
        "2083",  # 牙仙子
        "2100",  # 急速之追求
        "2103",  # 狙神飞星
        "2116",  # 威能之追求
        "3048",  # 弹跳蜜蜂
        "3081",  # 命运之武器
        "3132",  # 王冠之重
    }
)
# Per-combat temporary stackers excluded from automatic catalog keyword matching.
_PER_COMBAT_STACK_EXCLUSIONS: frozenset[str] = frozenset({"1001", "1036", "3116"})
_GROWTH_MECH_KEYWORDS: tuple[str, ...] = ("叠层", "任务", "永久成长")

# Immediate power / flat stat spikes (slightly smoother value across all rounds, modest R4 edge).
INSTANT_POWER_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1007",
        "1037",
        "1047",
        "1062",
        "1068",
        "1071",
        "1097",
        "1138",
        "1237",
        "1238",
        "1243",
        "1336",
        "1384",
    }
)
_INSTANT_MECH_KEYWORDS: tuple[str, ...] = ("立刻", "直接获得", "直接提供", "送500金")

# Late-game multiplier capstones (prefer mature items/stats in R3/R4).
LATE_AMPLIFIER_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1048",
        "1056",
        "1084",
        "1092",
        "1311",
        "1324",
        "3018",
        "3059",
        "3060",
        "3063",
        "3094",
    }
)

# Defensive anti-AD / anti-AP mechanism IDs (verified against 16.24 augments & short mechanics).
ANTI_AD_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1001",  # 泰坦的坚决
        "1011",  # 你摸不到
        "1063",  # 狂徒豪气
        "1074",  # 缩小射线
        "1080",  # 会心防御
        "1095",  # 风语者的祝福
        "1392",  # 神圣雪球
        "1413",  # 和我一起困在这里
        "2076",  # 保持坚定
        "2138",  # 自适应防护
        "2157",  # 升级：死亡之舞
        "3134",  # 孤勇者
        "3263",  # 超坚定风采
        "3265",  # 坚不可破
    }
)
ANTI_AP_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1001",  # 泰坦的坚决
        "1011",  # 你摸不到
        "1018",  # 巨像的勇气
        "1019",  # 全凭身法
        "1034",  # 防护面纱
        "1063",  # 狂徒豪气
        "1074",  # 缩小射线
        "1080",  # 会心防御
        "1095",  # 风语者的祝福
        "1112",  # 终极不可阻挡
        "1392",  # 神圣雪球
        "1413",  # 和我一起困在这里
        "2076",  # 保持坚定
        "2138",  # 自适应防护
        "2157",  # 升级：死亡之舞
        "3134",  # 孤勇者
        "3263",  # 超坚定风采
        "3264",  # 秘术卫士
    }
)
_ANTI_AD_KEYWORDS: tuple[str, ...] = ("护甲", "反伤", "反甲", "双抗", "减伤", "免疫伤害", "造成伤害持续降低")
_ANTI_AP_KEYWORDS: tuple[str, ...] = ("魔抗", "魔法抗性", "法术护盾", "双抗", "韧性", "免疫控制", "减伤", "免疫伤害", "造成伤害持续降低")
_DEF_OFFENSIVE_EXCLUSIONS: tuple[str, ...] = ("击碎双抗", "吃护甲", "穿甲", "护甲穿透", "魔抗穿透", "双穿", "额外双抗转化")

_GROWTH_STAGE_PRIOR: dict[int, float] = {1: 2.2, 2: 0.8, 3: -1.2, 4: -3.0}
_INSTANT_STAGE_PRIOR: dict[int, float] = {1: 0.3, 2: 0.1, 3: 0.3, 4: 0.5}
_LATE_AMP_STAGE_PRIOR: dict[int, float] = {1: -0.5, 2: 0.0, 3: 0.5, 4: 0.8}

_DEF_MATCHUP_PRIOR: float = 1.8

_CACHE: dict[Path, dict[str, Any]] = {}


@dataclass(frozen=True)
class AugmentStageMatchupResult:
    """Bounded stage-shift, damage-skew matchup, and snowball availability verdict."""

    stage_shift: float
    damage_matchup_shift: float
    snowball_penalty: float
    total_shift: float
    short_reason: str
    tag: str
    used_empirical: bool


def clear_augment_stage_matchup_cache() -> None:
    """Clear in-memory JSON asset cache (intended for isolated tests)."""
    _CACHE.clear()


def _load_asset() -> dict[str, Any]:
    path = ASSET_PATH
    cached = _CACHE.get(path)
    if cached is not None:
        return cached
    if not path.exists():
        logger.warning("augment_stage_matchup asset not found: %s", path)
        _CACHE[path] = {}
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to parse %s: %s", path, exc)
        _CACHE[path] = {}
        return {}
    data = raw if isinstance(raw, dict) else {}
    _CACHE[path] = data
    return data


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _has_qualifying_stage_entry(data: dict[str, Any]) -> bool:
    if data.get("stage_empirical_valid") is not True:
        return False
    raw_min = data.get("stage_min_games", DEFAULT_STAGE_MIN_GAMES)
    min_games = int(raw_min) if _is_finite_number(raw_min) else DEFAULT_STAGE_MIN_GAMES
    stage_deltas = data.get("stage_deltas")
    if not isinstance(stage_deltas, dict):
        return False
    for entry in stage_deltas.values():
        if not isinstance(entry, dict):
            continue
        stages = entry.get("stages")
        if not isinstance(stages, dict):
            continue
        for sk, stats in stages.items():
            if sk not in VALID_STAGE_KEYS or not isinstance(stats, dict):
                continue
            g = stats.get("games")
            d = stats.get("delta")
            if _is_finite_number(g) and int(g) >= min_games and _is_finite_number(d):
                return True
    return False


def _has_qualifying_matchup_entry(data: dict[str, Any]) -> bool:
    if data.get("matchup_empirical_valid") is not True:
        return False
    raw_min = data.get("matchup_min_games", DEFAULT_MATCHUP_MIN_GAMES)
    min_games = int(raw_min) if _is_finite_number(raw_min) else DEFAULT_MATCHUP_MIN_GAMES
    skew_deltas = data.get("damage_skew_deltas")
    if not isinstance(skew_deltas, dict):
        return False
    for entry in skew_deltas.values():
        if not isinstance(entry, dict):
            continue
        for sk in ("heavy_ad", "heavy_ap"):
            stats = entry.get(sk)
            if not isinstance(stats, dict):
                continue
            g = stats.get("games")
            d = stats.get("delta")
            if _is_finite_number(g) and int(g) >= min_games and _is_finite_number(d):
                return True
    return False


def has_augment_stage_empirical_data() -> bool:
    """DL-07 independent validity check for 1-4 stage empirical deltas."""
    return _has_qualifying_stage_entry(_load_asset())


def has_augment_matchup_empirical_data() -> bool:
    """DL-07 independent validity check for enemy damage-skew empirical deltas."""
    return _has_qualifying_matchup_entry(_load_asset())


def _safe_ratio(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(num):
        return 0.0
    return max(0.0, min(1.0, num))


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _trim_reason(text: str, max_len: int = 22) -> str:
    s = str(text or "").strip()
    return s if len(s) <= max_len else s[:max_len]


def _classify_stage_category(
    aid: str,
    explicit_mech: str,
    catalog_mech: str,
) -> str:
    if aid in GROWTH_STAGE_AUGMENT_IDS:
        return "growth"
    if explicit_mech and any(kw in explicit_mech for kw in _GROWTH_MECH_KEYWORDS):
        return "growth"
    if (
        not explicit_mech
        and aid not in _PER_COMBAT_STACK_EXCLUSIONS
        and catalog_mech
        and any(kw in catalog_mech for kw in _GROWTH_MECH_KEYWORDS)
    ):
        return "growth"
    if aid in INSTANT_POWER_AUGMENT_IDS:
        return "instant"
    eff_mech = explicit_mech or catalog_mech
    if eff_mech and any(kw in eff_mech for kw in _INSTANT_MECH_KEYWORDS):
        return "instant"
    if aid in LATE_AMPLIFIER_AUGMENT_IDS:
        return "late_amp"
    return ""


def _matches_anti_ad(aid: str, explicit_mech: str, catalog_mech: str) -> bool:
    if aid in ANTI_AD_AUGMENT_IDS:
        return True
    eff_mech = explicit_mech or catalog_mech
    if not eff_mech:
        return False
    if any(ex in eff_mech for ex in _DEF_OFFENSIVE_EXCLUSIONS):
        return False
    return any(kw in eff_mech for kw in _ANTI_AD_KEYWORDS)


def _matches_anti_ap(aid: str, explicit_mech: str, catalog_mech: str) -> bool:
    if aid in ANTI_AP_AUGMENT_IDS:
        return True
    eff_mech = explicit_mech or catalog_mech
    if not eff_mech:
        return False
    if any(ex in eff_mech for ex in _DEF_OFFENSIVE_EXCLUSIONS):
        return False
    return any(kw in eff_mech for kw in _ANTI_AP_KEYWORDS)


def _lookup_empirical_stage_delta(
    data: dict[str, Any],
    aid: str,
    round_index: int,
) -> float | None:
    if not _has_qualifying_stage_entry(data):
        return None
    if round_index < 1 or round_index > 4:
        return None
    rk = str(round_index)
    raw_min = data.get("stage_min_games", DEFAULT_STAGE_MIN_GAMES)
    min_games = int(raw_min) if _is_finite_number(raw_min) else DEFAULT_STAGE_MIN_GAMES
    stage_deltas = data.get("stage_deltas")
    entry = stage_deltas.get(aid) if isinstance(stage_deltas, dict) else None
    stages = entry.get("stages") if isinstance(entry, dict) else None
    stats = stages.get(rk) if isinstance(stages, dict) else None
    if not isinstance(stats, dict):
        return None
    g = stats.get("games")
    d = stats.get("delta")
    if not (_is_finite_number(g) and int(g) >= min_games and _is_finite_number(d)):
        return None
    return _clamp(float(d) * EMPIRICAL_SCALE, -STAGE_EMPIRICAL_CAP, STAGE_EMPIRICAL_CAP)


def _lookup_empirical_matchup_delta(
    data: dict[str, Any],
    aid: str,
    skew_key: str,
) -> float | None:
    if not _has_qualifying_matchup_entry(data):
        return None
    if skew_key not in ("heavy_ad", "heavy_ap"):
        return None
    raw_min = data.get("matchup_min_games", DEFAULT_MATCHUP_MIN_GAMES)
    min_games = int(raw_min) if _is_finite_number(raw_min) else DEFAULT_MATCHUP_MIN_GAMES
    skew_deltas = data.get("damage_skew_deltas")
    entry = skew_deltas.get(aid) if isinstance(skew_deltas, dict) else None
    stats = entry.get(skew_key) if isinstance(entry, dict) else None
    if not isinstance(stats, dict):
        return None
    g = stats.get("games")
    d = stats.get("delta")
    if not (_is_finite_number(g) and int(g) >= min_games and _is_finite_number(d)):
        return None
    return _clamp(float(d) * EMPIRICAL_SCALE, -MATCHUP_EMPIRICAL_CAP, MATCHUP_EMPIRICAL_CAP)


def compute_stage_and_damage_matchup_shift(
    augment_id: str | int,
    *,
    round_index: int,
    enemy_ad_ratio: float,
    enemy_ap_ratio: float,
    augment_name: str = "",
    augment_mech: str = "",
    summoner_spells: Sequence[Any] | None = None,
) -> AugmentStageMatchupResult:
    """Compute bounded pick-stage shift, enemy damage-skew matchup, and snowball penalty."""
    _ = augment_name
    aid = str(augment_id or "").strip()
    try:
        r_raw = int(round_index)
    except (TypeError, ValueError):
        r_raw = 0
    ad_r = _safe_ratio(enemy_ad_ratio)
    ap_r = _safe_ratio(enemy_ap_ratio)
    explicit_mech = str(augment_mech or "").strip()
    catalog_mech = "" if explicit_mech else get_augment_short_mechanic(aid, max_len=64)

    data = _load_asset()
    used_empirical = False

    # 1. Stage shift (1-based; >= 4 reuses round-4 prior for late decay, empirical strictly "1".."4")
    stage_prior = 0.0
    stage_cat = ""
    if r_raw >= 1:
        r_prior = min(4, r_raw)
        stage_cat = _classify_stage_category(aid, explicit_mech, catalog_mech)
        if stage_cat == "growth":
            stage_prior = _GROWTH_STAGE_PRIOR[r_prior]
        elif stage_cat == "instant":
            stage_prior = _INSTANT_STAGE_PRIOR[r_prior]
        elif stage_cat == "late_amp":
            stage_prior = _LATE_AMP_STAGE_PRIOR[r_prior]

    emp_stage = _lookup_empirical_stage_delta(data, aid, r_raw) if aid else None
    if emp_stage is not None:
        used_empirical = True
    else:
        emp_stage = 0.0
    stage_shift = round(stage_prior + emp_stage, 3)

    # 2. Enemy damage structure matchup (>= 0.60 skewed lobby)
    skew_key = ""
    if ad_r >= SKEW_RATIO_THRESHOLD and ad_r > ap_r:
        skew_key = "heavy_ad"
    elif ap_r >= SKEW_RATIO_THRESHOLD and ap_r > ad_r:
        skew_key = "heavy_ap"

    matchup_prior = 0.0
    if skew_key == "heavy_ad" and _matches_anti_ad(aid, explicit_mech, catalog_mech):
        matchup_prior = _DEF_MATCHUP_PRIOR
    elif skew_key == "heavy_ap" and _matches_anti_ap(aid, explicit_mech, catalog_mech):
        matchup_prior = _DEF_MATCHUP_PRIOR

    emp_matchup = (
        _lookup_empirical_matchup_delta(data, aid, skew_key)
        if (aid and skew_key)
        else None
    )
    if emp_matchup is not None:
        used_empirical = True
    else:
        emp_matchup = 0.0
    damage_matchup_shift = round(matchup_prior + emp_matchup, 3)

    # 3. Snowball availability (reuses leaf snowball_policy)
    sb_pen_raw, sb_tag, _sb_reason = evaluate_snowball_availability(aid, summoner_spells)
    snowball_penalty = round(float(sb_pen_raw), 3)

    total_shift = round(stage_shift + damage_matchup_shift + snowball_penalty, 3)

    # 4. Select single concise tag (<= 8 chars) and short_reason (<= 22 chars)
    tag = ""
    short_reason = ""
    if snowball_penalty < 0.0:
        tag = sb_tag or "未带雪球"
        short_reason = _trim_reason("未带雪球，该强化无法触发")
    elif max(abs(stage_shift), abs(damage_matchup_shift)) >= 0.4:
        if abs(stage_shift) >= abs(damage_matchup_shift):
            if stage_shift > 0.0:
                if r_raw == 1:
                    tag = "1选高收益"
                    short_reason = (
                        "1选成长周期充裕，收益较高"
                        if stage_cat == "growth"
                        else "1选实盘胜率表现占优"
                    )
                elif r_raw == 2:
                    tag = "2选优选"
                    short_reason = (
                        "2选仍具成长窗口，收益偏正"
                        if stage_cat == "growth"
                        else "2选实盘表现高于均值"
                    )
                else:
                    tag = "后期发力"
                    short_reason = "中后轮即战或放大收益偏高"
            else:
                if r_raw >= 4:
                    tag = "末轮衰减"
                    short_reason = (
                        "末轮选成长卡周期不足，衰减"
                        if stage_cat == "growth"
                        else "末轮实盘胜率明显回落"
                    )
                elif r_raw == 3:
                    tag = "偏晚衰减"
                    short_reason = (
                        "3选成长周期偏短，收益衰减"
                        if stage_cat == "growth"
                        else "3选实盘表现低于均值"
                    )
                else:
                    tag = "前期偏弱"
                    short_reason = "前轮启动较慢，实盘偏弱"
        else:
            if skew_key == "heavy_ad":
                if damage_matchup_shift > 0.0:
                    tag = "抗AD偏斜"
                    short_reason = "敌方物理偏高，护甲减伤升值"
                else:
                    tag = "惧AD偏斜"
                    short_reason = "敌方物理偏高，该卡胜率偏低"
            else:
                if damage_matchup_shift > 0.0:
                    tag = "抗AP偏斜"
                    short_reason = "敌方法术偏高，魔抗法盾升值"
                else:
                    tag = "惧AP偏斜"
                    short_reason = "敌方法术偏高，该卡胜率偏低"

    return AugmentStageMatchupResult(
        stage_shift=stage_shift,
        damage_matchup_shift=damage_matchup_shift,
        snowball_penalty=snowball_penalty,
        total_shift=total_shift,
        short_reason=_trim_reason(short_reason),
        tag=tag[:8],
        used_empirical=used_empirical,
    )
