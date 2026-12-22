"""Deterministic single-source rule checker for calibrated 6-slot ARAM builds."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from hex_helper.calibrator.item_catalog import CalibratorItemCatalog
from hex_helper.calibrator.models import BuildSlot, normalize_slots
from hex_helper.data.item_exclusions import ItemExclusionDatabase
from hex_helper.data.special_builds import (
    _BONUS_HP_CORE_ITEM_IDS,
    NO_BONUS_HP_HERO_IDS,
    SpecialAugmentDatabase,
)
from hex_helper.data.store import DataStore
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.heartsteel_policy import HEARTSTEEL_ITEM_ID
from hex_helper.scoring.item_plan_guards import (
    LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS,
    LOST_CHAPTER_STARTER_IDS,
    is_heartsteel_midgame_blocked,
)
from hex_helper.scoring.matchup_optimizer import (
    SLOT1_HARD_LATE_AMPLIFIER_IDS,
    SLOT1_LATE_PEN_IDS,
)
from hex_helper.scoring.threat_analyzer import SLOT1_COMPLETE_GW_IDS
from hex_helper.ui.theme import resolve_assets_dir

WOOGLET_EXEMPT_AUGMENT_IDS: frozenset[str] = frozenset({"1156"})
VALID_RULE_SEVERITIES: tuple[str, str] = ("ERROR", "WARNING")


@dataclass(frozen=True)
class RuleFinding:
    """Structured deterministic rule violation or warning on a calibrated build."""

    rule_id: str
    severity: str
    item_ids: list[str]
    slot_indices: list[int]
    message: str

    def __post_init__(self) -> None:
        if self.severity not in VALID_RULE_SEVERITIES:
            raise ValueError(f"Invalid RuleFinding severity: {self.severity!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "item_ids": list(self.item_ids),
            "slot_indices": list(self.slot_indices),
            "message": self.message,
        }


def _display_item(
    item_id: str,
    store: DataStore,
    catalog: CalibratorItemCatalog | None,
) -> str:
    nid = normalize_item_id(item_id)
    if catalog is not None:
        hit = catalog.get(nid)
        if hit is not None:
            return f"{nid} {hit.name}"
    info = store.get_item_info(nid or item_id)
    if info is not None and info.name:
        return f"{nid or item_id} {info.name}"
    return str(nid or item_id)


def _is_known_item(
    item_id: str,
    store: DataStore,
    catalog: CalibratorItemCatalog | None,
) -> bool:
    nid = normalize_item_id(item_id)
    if not nid:
        return False
    if catalog is not None and catalog.get(nid) is not None:
        return True
    info = store.get_item_info(nid)
    if info is not None and info.name and not info.name.startswith("装备#"):
        return True
    return bool(store.is_item_in_dataset(nid))


def check_calibrated_build_rules(
    *,
    target_type: str,
    target_id: str,
    slots: Sequence[BuildSlot],
    trap_items: Sequence[str],
    store: DataStore,
    catalog: CalibratorItemCatalog | None = None,
    special_db: SpecialAugmentDatabase | None = None,
    exclusion_db: ItemExclusionDatabase | None = None,
) -> list[RuleFinding]:
    """Validate calibrated 6-slot build and trap items against all 9 single-source rules."""
    clean_type = str(target_type or "").strip()
    clean_id = str(target_id or "").strip()
    assets_dir = resolve_assets_dir()

    if exclusion_db is None:
        excl_path = assets_dir / "item_exclusion_groups.json"
        exclusion_db = ItemExclusionDatabase(
            bundled_path=excl_path,
            user_override_path=excl_path,
        )

    if special_db is None and clean_type == "special_augment":
        special_path = assets_dir / "special_augment_builds.json"
        special_db = SpecialAugmentDatabase(
            bundled_path=special_path,
            user_override_path=special_path,
        )

    selected_augments: tuple[str, ...] = (
        (clean_id,) if clean_type == "special_augment" and clean_id else ()
    )
    aug_set = set(selected_augments)
    norm_slots = normalize_slots(slots)

    # Flatten positioned items: (slot_index, pos, normalized_item_id)
    positioned_items: list[tuple[int, int, str]] = []
    slots_by_item: dict[str, list[int]] = {}
    for slot in norm_slots:
        for pos, entry in enumerate(slot.items):
            nid = normalize_item_id(entry.item_id)
            if not nid:
                continue
            positioned_items.append((slot.slot_index, pos, nid))
            slots_by_item.setdefault(nid, []).append(slot.slot_index)

    norm_traps: list[str] = []
    raw_invalid_traps: list[str] = []
    seen_traps: set[str] = set()
    for raw_t in trap_items or ():
        raw_s = str(raw_t or "").strip()
        if not raw_s:
            continue
        nid = normalize_item_id(raw_s)
        if not nid:
            raw_invalid_traps.append(raw_s)
            continue
        if nid not in seen_traps:
            seen_traps.add(nid)
            norm_traps.append(nid)

    findings: list[RuleFinding] = []
    slot1_late_ids = SLOT1_HARD_LATE_AMPLIFIER_IDS | SLOT1_LATE_PEN_IDS
    special_entry = (
        special_db.get_by_id(clean_id)
        if (clean_type == "special_augment" and special_db is not None and clean_id)
        else None
    )
    forbid_set: set[str] = (
        {
            nid
            for nid in (normalize_item_id(x) for x in special_entry.forbid_items)
            if nid
        }
        if special_entry is not None
        else set()
    )

    # Single-slot & item-level checks (Rules 1, 2, 5, 6, 7, 8, and unknown slot items for Rule 9)
    for slot_idx, pos, iid in positioned_items:
        label = _display_item(iid, store, catalog)

        # Rule 1: DL-04_SLOT1_COMPLETE_GW (ERROR)
        if slot_idx == 0 and iid in SLOT1_COMPLETE_GW_IDS:
            findings.append(
                RuleFinding(
                    rule_id="DL-04_SLOT1_COMPLETE_GW",
                    severity="ERROR",
                    item_ids=[iid],
                    slot_indices=[slot_idx],
                    message=f"槽位 1 不应首发完整重伤成装 {label}（建议首件输出/功能核心，用 800G 重伤小件过渡）。",
                )
            )

        # Rule 2: DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN (pos==0 -> ERROR, pos>0 -> WARNING; 1156 exempts 3089)
        if slot_idx == 0 and iid in slot1_late_ids:
            if not (iid == "3089" and clean_type == "special_augment" and clean_id in WOOGLET_EXEMPT_AUGMENT_IDS):
                sev = "ERROR" if pos == 0 else "WARNING"
                findings.append(
                    RuleFinding(
                        rule_id="DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN",
                        severity=sev,
                        item_ids=[iid],
                        slot_indices=[slot_idx],
                        message=f"槽位 1（顺位 {pos + 1}）配置后期放大或百分比穿透装 {label}，缺乏前置属性支撑。",
                    )
                )

        # Rule 5: V165_LATE_LOST_CHAPTER (WARNING when slot_index >= 3 without 1056/1311)
        if (
            slot_idx >= 3
            and iid in LOST_CHAPTER_STARTER_IDS
            and not (aug_set & LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS)
        ):
            findings.append(
                RuleFinding(
                    rule_id="V165_LATE_LOST_CHAPTER",
                    severity="WARNING",
                    item_ids=[iid],
                    slot_indices=[slot_idx],
                    message=f"槽位 {slot_idx + 1}（后期件）仍推荐遗失的章节蓝量启动装 {label}，中后期收益偏低。",
                )
            )

        # Rule 6: V165_MIDGAME_HEARTSTEEL (pos==0 -> ERROR, pos>0 -> WARNING; slot_index >= 2 & blocked)
        if (
            slot_idx >= 2
            and iid == HEARTSTEEL_ITEM_ID
            and is_heartsteel_midgame_blocked(slot_idx, selected_augments=selected_augments)
        ):
            sev = "ERROR" if pos == 0 else "WARNING"
            findings.append(
                RuleFinding(
                    rule_id="V165_MIDGAME_HEARTSTEEL",
                    severity=sev,
                    item_ids=[iid],
                    slot_indices=[slot_idx],
                    message=f"槽位 {slot_idx + 1}（第 3 件及以后）非「钢化你心」不应延迟补心之钢 {label}。",
                )
            )

        # Rule 7: V161_NO_BONUS_HP_HERO_HP_ITEM (ERROR)
        if (
            clean_type == "hero"
            and clean_id in NO_BONUS_HP_HERO_IDS
            and iid in _BONUS_HP_CORE_ITEM_IDS
        ):
            findings.append(
                RuleFinding(
                    rule_id="V161_NO_BONUS_HP_HERO_HP_ITEM",
                    severity="ERROR",
                    item_ids=[iid],
                    slot_indices=[slot_idx],
                    message=f"无额外生命值收益英雄（{clean_id}）槽位 {slot_idx + 1} 分配了生命值核心装 {label}。",
                )
            )

        # Rule 8: SPECIAL_FORBID_ITEM (ERROR)
        if clean_type == "special_augment" and iid in forbid_set:
            findings.append(
                RuleFinding(
                    rule_id="SPECIAL_FORBID_ITEM",
                    severity="ERROR",
                    item_ids=[iid],
                    slot_indices=[slot_idx],
                    message=f"特殊海克斯「{special_entry.name if special_entry else clean_id}」禁止装备 {label} 出现在槽位 {slot_idx + 1}。",
                )
            )

        # Rule 9a: Unknown item ID in slots (ERROR)
        if not _is_known_item(iid, store, catalog):
            findings.append(
                RuleFinding(
                    rule_id="INVALID_OR_TRAP_CONFLICT",
                    severity="ERROR",
                    item_ids=[iid],
                    slot_indices=[slot_idx],
                    message=f"槽位 {slot_idx + 1} 包含未知或未收录装备 ID：{iid}。",
                )
            )

    # Cross-slot pairwise checks (Rules 3 & 4) — same-slot parallel items NEVER flagged
    seen_cross_pairs: set[tuple[str, int, int, str, str]] = set()
    n_items = len(positioned_items)
    for i in range(n_items):
        slot_a, pos_a, iid_a = positioned_items[i]
        for j in range(i + 1, n_items):
            slot_b, pos_b, iid_b = positioned_items[j]
            if slot_a == slot_b or iid_a == iid_b:
                continue

            sev = "ERROR" if (pos_a == 0 and pos_b == 0) else "WARNING"
            label_a = _display_item(iid_a, store, catalog)
            label_b = _display_item(iid_b, store, catalog)

            # Rule 3: RIOT_SHOP_MUTEX (exempt forward component->upgrade transitions such as 3076 -> 3075)
            is_forward_upgrade = (
                slot_a < slot_b
                and exclusion_db._is_component_upgrade(iid_a, iid_b, store=store)
            )
            if not is_forward_upgrade and exclusion_db.are_mutually_exclusive_in_plan(
                iid_a,
                iid_b,
                selected_augments=selected_augments,
                store=store,
            ):
                pair_key = ("RIOT_SHOP_MUTEX", slot_a, slot_b, iid_a, iid_b)
                if pair_key not in seen_cross_pairs:
                    seen_cross_pairs.add(pair_key)
                    findings.append(
                        RuleFinding(
                            rule_id="RIOT_SHOP_MUTEX",
                            severity=sev,
                            item_ids=[iid_a, iid_b],
                            slot_indices=[slot_a, slot_b],
                            message=(
                                f"跨槽位商店互斥：槽位 {slot_a + 1}({label_a}) 与槽位 {slot_b + 1}({label_b}) "
                                "属于同一唯一装备互斥组，无法同时购买。"
                            ),
                        )
                    )

            # Rule 4: V165_DUAL_LOST_CHAPTER_SOFT_MUTEX
            if iid_a in LOST_CHAPTER_STARTER_IDS and iid_b in LOST_CHAPTER_STARTER_IDS:
                soft_hit = exclusion_db.find_soft_plan_conflict(
                    iid_b,
                    [iid_a],
                    selected_augments=selected_augments,
                    store=store,
                )
                if soft_hit is not None:
                    pair_key = ("V165_DUAL_LOST_CHAPTER_SOFT_MUTEX", slot_a, slot_b, iid_a, iid_b)
                    if pair_key not in seen_cross_pairs:
                        seen_cross_pairs.add(pair_key)
                        findings.append(
                            RuleFinding(
                                rule_id="V165_DUAL_LOST_CHAPTER_SOFT_MUTEX",
                                severity=sev,
                                item_ids=[iid_a, iid_b],
                                slot_indices=[slot_a, slot_b],
                                message=(
                                    f"跨槽位双遗失的章节软互斥：槽位 {slot_a + 1}({label_a}) 与槽位 {slot_b + 1}({label_b}) "
                                    "非「由心及物/溢流」流派通常无需叠两件蓝量启动装。"
                                ),
                            )
                        )

    # Rule 9b/9c: Invalid trap IDs & slot/trap overlap (ERROR)
    for bad_raw in raw_invalid_traps:
        findings.append(
            RuleFinding(
                rule_id="INVALID_OR_TRAP_CONFLICT",
                severity="ERROR",
                item_ids=[bad_raw],
                slot_indices=[],
                message=f"陷阱装备列表包含非法装备 ID：{bad_raw}。",
            )
        )

    for tid in norm_traps:
        if not _is_known_item(tid, store, catalog):
            findings.append(
                RuleFinding(
                    rule_id="INVALID_OR_TRAP_CONFLICT",
                    severity="ERROR",
                    item_ids=[tid],
                    slot_indices=[],
                    message=f"陷阱装备列表包含未知或未收录装备 ID：{tid}。",
                )
            )
        if tid in slots_by_item:
            slot_list = sorted(set(slots_by_item[tid]))
            label_t = _display_item(tid, store, catalog)
            findings.append(
                RuleFinding(
                    rule_id="INVALID_OR_TRAP_CONFLICT",
                    severity="ERROR",
                    item_ids=[tid],
                    slot_indices=slot_list,
                    message=(
                        f"出装与陷阱自相矛盾：{label_t} 同时出现在推荐槽位 "
                        f"{', '.join(str(idx + 1) for idx in slot_list)} 与陷阱/别出装备列表。"
                    ),
                )
            )

    return findings
