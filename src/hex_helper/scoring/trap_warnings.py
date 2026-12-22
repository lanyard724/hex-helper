"""Leaf scoring module for counter-intuitive trap-item warnings and same-slot alternatives.

Never imports ``matchup_optimizer`` or ``app``. Reuses single-source-of-truth constants from
``build_synergy``, ``heartsteel_policy``, ``item_plan_guards``, and ``quant_combat_math``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.heartsteel_policy import (
    HEARTSTEEL_ITEM_ID,
    HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS,
)
from hex_helper.scoring.item_plan_guards import (
    ECHOING_CAST_AUGMENT_ID,
    LOST_CHAPTER_COMPONENT_ID,
    LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS,
    LOST_CHAPTER_STARTER_IDS,
    STEEL_YOUR_HEART_AUGMENT_ID,
)
from hex_helper.scoring.quant_combat_math import (
    CDR_HUNGRY_CONTROL_TANK_HERO_IDS,
    WITS_END_ITEM_ID,
    WITS_END_NATURAL_WHITELIST_HERO_IDS,
)

# Champions whose normal early Lost Chapter / Luden's path must never be flagged as a trap.
LEGAL_LUDENS_HERO_IDS: frozenset[str] = frozenset(
    {"142", "101", "99", "145", "161", "115", "63", "112", "45", "134"}
)

# Common manaless champions (energy / fury / heat / health / resourceless).
# Azir (268), Yorick (83), and Aphelios (523) use mana and are intentionally excluded.
NO_MANA_HERO_IDS: frozenset[str] = frozenset(
    {
        "8",    # 弗拉基米尔
        "36",   # 蒙多医生
        "55",   # 卡特琳娜
        "64",   # 盲僧
        "68",   # 兰博
        "82",   # 莫德凯撒
        "84",   # 阿卡丽
        "85",   # 凯南
        "86",   # 盖伦
        "92",   # 锐雯
        "98",   # 慎
        "102",  # 希瓦娜
        "107",  # 雷恩加尔
        "150",  # 纳尔
        "154",  # 扎克
        "157",  # 亚索
        "233",  # 贝蕾亚
        "234",  # 佛耶戈
        "238",  # 劫
        "240",  # 克烈
        "266",  # 亚托克斯
        "421",  # 雷克塞
        "777",  # 永恩
        "875",  # 瑟提
    }
)

_LOST_CHAPTER_TRAP_EXEMPT_AUGMENTS: frozenset[str] = (
    LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS | {ECHOING_CAST_AUGMENT_ID}
)
_PERCENT_ARMOR_PEN_IDS: frozenset[str] = frozenset({"3036", "3033", "6694"})
_LC_FALLBACK_ORDER: tuple[str, ...] = ("6655", "2503", "3118")
_ITEM_NAMES: dict[str, str] = {
    "2503": "黯炎火炬",
    "2504": "败魔",
    "3036": "多米尼克领主的致意",
    "3050": "基克的聚合",
    "3084": "心之钢",
    "3091": "智慧末刃",
    "3118": "残疫",
    "3135": "虚空之杖",
    "3153": "破败王者之刃",
    "3156": "玛莫提乌斯之噬",
    "4645": "影焰",
    "6655": "卢登的回声",
    "8020": "深渊面具",
}

_GW_ITEM_IDS: frozenset[str] = frozenset({"3165", "3033", "6609", "3075"})
_ANTI_SHIELD_ITEM_IDS: frozenset[str] = frozenset({"6695"})
_MR_SHIELD_OR_BURST_IDS: frozenset[str] = frozenset({"2504", "3156", "3102", "3139"})
_AD_PEN_ITEM_IDS: frozenset[str] = frozenset({"3036", "6694", "3071", "3035"})
_AP_PEN_ITEM_IDS: frozenset[str] = frozenset({"3135", "3137", "8010"})
_ARMOR_SURVIVE_ITEM_IDS: frozenset[str] = frozenset({"6333", "3053", "3157", "3110", "3143"})
_SUSTAIN_KITE_ITEM_IDS: frozenset[str] = frozenset({"3153", "3072", "3074", "4633", "6610"})
_BURST_ITEM_IDS: frozenset[str] = frozenset({"4645", "3089", "3031", "6676", "4646"})
_POKE_BURN_ITEM_IDS: frozenset[str] = frozenset({"2503", "6653"})
_MANA_BURST_ITEM_IDS: frozenset[str] = frozenset({"3118", "6655"})

__all__ = [
    "LEGAL_LUDENS_HERO_IDS",
    "NO_MANA_HERO_IDS",
    "SlotAlternativeRec",
    "TrapWarningRec",
    "build_slot_alternatives",
    "evaluate_trap_warnings",
]


@dataclass(frozen=True)
class TrapWarningRec:
    item_id: str
    item_name: str
    alternative_id: str
    alternative_name: str
    reason: str
    severity: str  # "high" | "medium"


@dataclass(frozen=True)
class SlotAlternativeRec:
    item_id: str
    name: str
    scene_tag: str
    score: float
    price: int
    reason: str


def _norm_id_str(raw: str | int | None) -> str:
    if raw is None:
        return ""
    return normalize_item_id(str(raw).strip())


def _norm_hero_id(hero_id: str | int | None) -> str:
    if hero_id is None:
        return ""
    return str(hero_id).strip()


def _clip_tag(tag: str, max_len: int = 8) -> str:
    clean = str(tag or "").strip()
    return clean if len(clean) <= max_len else clean[:max_len]


def _extract_threat_metrics(threat: Any | None) -> tuple[float, float, float, bool]:
    if threat is None:
        return 0.0, 0.0, 0.0, False
    enemy_ap_ratio = float(getattr(threat, "enemy_ap_ratio", 0.0) or 0.0)
    enemy_armor_score = float(getattr(threat, "enemy_armor_score", 0.0) or 0.0)
    enemy_mr_score = float(getattr(threat, "enemy_mr_score", 0.0) or 0.0)
    has_high_armor_tank = bool(getattr(threat, "has_high_armor_tank", False))
    return enemy_ap_ratio, enemy_armor_score, enemy_mr_score, has_high_armor_tank


def _pick_lc_trap_target(
    cand_order: Sequence[str],
    owned_norm: set[str],
    profile: str,
    *,
    allow_fallback: bool = True,
) -> tuple[str, bool]:
    for nid in cand_order:
        if nid in LOST_CHAPTER_STARTER_IDS and nid not in owned_norm:
            return nid, True
    if owned_norm & LOST_CHAPTER_STARTER_IDS:
        return "", False
    if allow_fallback and profile in ("AP", "HYBRID"):
        return _LC_FALLBACK_ORDER[0], False
    return "", False


def evaluate_trap_warnings(
    *,
    hero_id: str | int,
    profile: str,
    owned_items: Sequence[str | int],
    owned_complete_count: int,
    selected_augments: Sequence[str | int],
    threat: Any | None,
    ally_ap_count: int,
    candidate_ids: Sequence[str | int] = (),
    owned_item_lean: str = "",
    max_warnings: int = 2,
) -> tuple[TrapWarningRec, ...]:
    """Evaluate up to ``max_warnings`` verified counter-intuitive trap pairs for the live state."""
    limit = max(0, int(max_warnings or 0))
    if limit == 0:
        return ()

    hid = _norm_hero_id(hero_id)
    prof = str(profile or "").strip().upper()
    owned_norm = {nid for nid in (_norm_id_str(x) for x in (owned_items or ())) if nid}
    cand_order: list[str] = []
    cand_norm: set[str] = set()
    for raw in candidate_ids or ():
        nid = _norm_id_str(raw)
        if nid and nid not in cand_norm:
            cand_norm.add(nid)
            cand_order.append(nid)
    aug_set = {str(a).strip() for a in (selected_augments or ()) if str(a).strip()}
    complete_cnt = max(0, int(owned_complete_count or 0))
    ally_ap = int(ally_ap_count or 0)
    enemy_ap_ratio, enemy_armor_score, enemy_mr_score, has_high_armor_tank = (
        _extract_threat_metrics(threat)
    )

    matches: list[tuple[bool, int, int, TrapWarningRec]] = []

    def _add(order: int, rec: TrapWarningRec, *, in_cand: bool) -> None:
        sev_rank = 0 if rec.severity == "high" else 1
        matches.append((in_cand, sev_rank, order, rec))

    # 1. Heavy AP game: non-whitelist AD/HYBRID picking Wit's End (3091) over Maw (3156).
    if (
        prof in ("AD", "HYBRID")
        and enemy_ap_ratio >= 0.60
        and hid not in WITS_END_NATURAL_WHITELIST_HERO_IDS
        and WITS_END_ITEM_ID not in owned_norm
        and "3156" not in owned_norm
    ):
        _add(
            1,
            TrapWarningRec(
                item_id=WITS_END_ITEM_ID,
                item_name=_ITEM_NAMES[WITS_END_ITEM_ID],
                alternative_id="3156",
                alternative_name=_ITEM_NAMES["3156"],
                reason="重AP局智慧末刃缺保命，改选饮魔刀魔抗盾",
                severity="high" if enemy_ap_ratio >= 0.65 else "medium",
            ),
            in_cand=WITS_END_ITEM_ID in cand_norm,
        )

    # 2. Low ally AP (<=1) tank buying Abyssal Mask (8020) over Kaenic Rookern (2504).
    if (
        prof == "TANK"
        and ally_ap <= 1
        and enemy_ap_ratio >= 0.55
        and "8020" not in owned_norm
        and "2504" not in owned_norm
    ):
        _add(
            2,
            TrapWarningRec(
                item_id="8020",
                item_name=_ITEM_NAMES["8020"],
                alternative_id="2504",
                alternative_name=_ITEM_NAMES["2504"],
                reason="己方AP<=1难吃深渊光环，败魔抗法更厚",
                severity="medium",
            ),
            in_cand="8020" in cand_norm,
        )

    # 3. High armor game: AD or non-AP-leaning HYBRID picking BoRK (3153) over Lord Dominik's Regards (3036).
    hybrid_ap_lean = prof == "HYBRID" and str(owned_item_lean or "").strip().upper() == "AP"
    if (
        prof in ("AD", "HYBRID")
        and not hybrid_ap_lean
        and (has_high_armor_tank or enemy_armor_score >= 2.6)
        and "3153" not in owned_norm
        and not (owned_norm & _PERCENT_ARMOR_PEN_IDS)
    ):
        _add(
            3,
            TrapWarningRec(
                item_id="3153",
                item_name=_ITEM_NAMES["3153"],
                alternative_id="3036",
                alternative_name=_ITEM_NAMES["3036"],
                reason="高甲局破败被护甲大幅减伤，优先大穿",
                severity="high" if (has_high_armor_tank or enemy_armor_score >= 3.2) else "medium",
            ),
            in_cand="3153" in cand_norm,
        )

    # 4. Slot-0 control tank without 1152/whitelist rushing naked Heartsteel (3084) over Zeke's (3050).
    if (
        complete_cnt == 0
        and hid in CDR_HUNGRY_CONTROL_TANK_HERO_IDS
        and STEEL_YOUR_HEART_AUGMENT_ID not in aug_set
        and not (aug_set & HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS)
        and HEARTSTEEL_ITEM_ID not in owned_norm
        and "3050" not in owned_norm
        and (prof == "TANK" or HEARTSTEEL_ITEM_ID in cand_norm)
    ):
        _add(
            4,
            TrapWarningRec(
                item_id=HEARTSTEEL_ITEM_ID,
                item_name=_ITEM_NAMES[HEARTSTEEL_ITEM_ID],
                alternative_id="3050",
                alternative_name=_ITEM_NAMES["3050"],
                reason="无钢化任务控制坦首件慎裸心之钢，补基克",
                severity="high",
            ),
            in_cand=HEARTSTEEL_ITEM_ID in cand_norm,
        )

    # 5. Manaless hero or mid/late game (2+ completed, no 3802, no 1056/1311/2062) adding Lost Chapter starter.
    # Legal Luden's champions at <=1 completed items are never flagged.
    is_no_mana = hid in NO_MANA_HERO_IDS
    is_late_lc = (
        complete_cnt >= 2
        and LOST_CHAPTER_COMPONENT_ID not in owned_norm
        and not (aug_set & _LOST_CHAPTER_TRAP_EXEMPT_AUGMENTS)
    )
    if is_no_mana or is_late_lc:
        target_lc, lc_in_cand = _pick_lc_trap_target(
            cand_order,
            owned_norm,
            prof,
            allow_fallback=(is_no_mana or not cand_order),
        )
        if target_lc:
            alt_id = ""
            if (enemy_mr_score >= 2.0 or "4645" in owned_norm) and "3135" not in owned_norm:
                alt_id = "3135"
            elif "4645" not in owned_norm:
                alt_id = "4645"
            elif "3135" not in owned_norm:
                alt_id = "3135"
            if alt_id:
                _add(
                    0 if is_no_mana else 5,
                    TrapWarningRec(
                        item_id=target_lc,
                        item_name=_ITEM_NAMES.get(target_lc, target_lc),
                        alternative_id=alt_id,
                        alternative_name=_ITEM_NAMES[alt_id],
                        reason="无蓝条/中后期慎补章节装，改法穿爆发",
                        severity="high" if (is_no_mana or complete_cnt >= 3) else "medium",
                    ),
                    in_cand=lc_in_cand,
                )

    if not matches:
        return ()

    if cand_norm:
        cand_hits = [m for m in matches if m[0]]
        selected = cand_hits if cand_hits else matches
    else:
        selected = matches

    selected.sort(key=lambda entry: (entry[1], entry[2]))
    return tuple(entry[3] for entry in selected[:limit])


def _extract_tags(rec: Any) -> tuple[str, ...]:
    raw = getattr(rec, "tags", ())
    if not raw or isinstance(raw, (str, bytes)):
        return ()
    return tuple(str(t).strip() for t in raw if str(t).strip())


def _extract_primary_reason(rec: Any, fallback: str) -> str:
    raw = getattr(rec, "reasons", ())
    if raw and not isinstance(raw, (str, bytes)):
        for entry in raw:
            text = str(entry).strip()
            if text:
                return text
    elif isinstance(raw, str) and raw.strip():
        return raw.strip()
    return fallback


def _resolve_scene_tag(
    nid: str,
    tags: tuple[str, ...],
    *,
    rank: int,
    enemy_ap_ratio: float,
    ally_ap: int,
    profile: str,
) -> str:
    joined_tags = " ".join(tags)
    if nid in _GW_ITEM_IDS or "重伤" in joined_tags:
        return "重伤克回"
    if nid in _ANTI_SHIELD_ITEM_IDS or "破盾" in joined_tags:
        return "破盾对策"
    if nid == "8020":
        return "己方多AP" if ally_ap >= 2 else "抗法优先"
    if nid in _MR_SHIELD_OR_BURST_IDS or "防AP" in joined_tags:
        return "抗法优先"
    if nid == "4401":
        return "抗法拉扯"
    if nid == "3065":
        return "抗法续航" if enemy_ap_ratio >= 0.60 else "续航拉扯"
    if nid in _AD_PEN_ITEM_IDS or (profile in ("AD", "HYBRID") and "打坦对策" in joined_tags):
        return "打坦穿甲"
    if nid in _AP_PEN_ITEM_IDS or (profile == "AP" and "打坦对策" in joined_tags):
        return "法穿打坦"
    if nid == "3190" or "保排护核" in joined_tags:
        return "保脆皮"
    if nid == "3109":
        return "护核分伤"
    if nid == "3050" or "开团协同" in joined_tags:
        return "开团协同"
    if nid == "2524" or "攻速光环" in joined_tags:
        return "攻速光环"
    if nid in _ARMOR_SURVIVE_ITEM_IDS or "防AD" in joined_tags:
        return "抗物保命"
    if nid in _SUSTAIN_KITE_ITEM_IDS:
        return "续航拉扯"
    if nid == HEARTSTEEL_ITEM_ID:
        return "叠血前排"
    if nid in _BURST_ITEM_IDS:
        return "高伤爆发"
    if nid in _POKE_BURN_ITEM_IDS:
        return "持续灼烧"
    if nid in _MANA_BURST_ITEM_IDS:
        return "爆发输出"
    if rank == 0:
        return "核心首选"
    for tag in tags:
        if 1 <= len(tag) <= 8:
            return tag
    return _clip_tag("同槽备选")


def build_slot_alternatives(
    pool_recs: Sequence[Any],
    *,
    threat: Any | None,
    ally_ap_count: int = 0,
    my_profile: str = "",
    max_count: int = 3,
) -> tuple[SlotAlternativeRec, ...]:
    """Select up to ``max_count`` deduplicated same-slot candidates with concise scene tags."""
    limit = max(0, int(max_count or 0))
    if limit == 0 or not pool_recs:
        return ()

    enemy_ap_ratio, _, _, _ = _extract_threat_metrics(threat)
    ally_ap = int(ally_ap_count or 0)
    prof = str(my_profile or "").strip().upper()

    indexed = list(enumerate(pool_recs))
    indexed.sort(key=lambda pair: (-float(getattr(pair[1], "score", 0.0) or 0.0), pair[0]))

    out: list[SlotAlternativeRec] = []
    seen: set[str] = set()
    for _, rec in indexed:
        raw_id = getattr(rec, "item_id", "")
        nid = _norm_id_str(raw_id)
        if not nid or nid in seen:
            continue
        seen.add(nid)

        name = str(getattr(rec, "name", "") or "").strip() or _ITEM_NAMES.get(nid, nid)
        score = float(getattr(rec, "score", 0.0) or 0.0)
        price = int(getattr(rec, "price", 0) or 0)
        tags = _extract_tags(rec)
        scene_tag = _clip_tag(
            _resolve_scene_tag(
                nid,
                tags,
                rank=len(out),
                enemy_ap_ratio=enemy_ap_ratio,
                ally_ap=ally_ap,
                profile=prof,
            )
        )
        reason = _extract_primary_reason(rec, scene_tag)
        out.append(
            SlotAlternativeRec(
                item_id=nid,
                name=name,
                scene_tag=scene_tag,
                score=score,
                price=price,
                reason=reason,
            )
        )
        if len(out) >= limit:
            break

    return tuple(out)
