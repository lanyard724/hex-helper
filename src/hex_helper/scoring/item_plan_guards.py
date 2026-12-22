"""Single-source item plan guards for Lost Chapter starters and midgame Heartsteel gating."""

from __future__ import annotations

from typing import Any, Sequence

from hex_helper.data.item_exclusions import get_item_exclusion_db
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.heartsteel_policy import HEARTSTEEL_ITEM_ID

LOST_CHAPTER_STARTER_IDS: frozenset[str] = frozenset({"2503", "6655", "3118"})
LOST_CHAPTER_COMPONENT_ID: str = "3802"
LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS: frozenset[str] = frozenset({"1056", "1311"})
WARMOG_ITEM_ID: str = "3083"
STEEL_YOUR_HEART_AUGMENT_ID: str = "1152"
ECHOING_CAST_AUGMENT_ID: str = "2062"


def _norm_item_set(items: Sequence[str | int]) -> set[str]:
    return {nid for nid in (normalize_item_id(str(x)) for x in (items or ())) if nid}


def _norm_aug_set(selected_augments: Sequence[str | int]) -> set[str]:
    return {str(a).strip() for a in (selected_augments or ()) if str(a).strip()}


def is_lost_chapter_plan_blocked(
    candidate_id: str | int,
    existing_items: Sequence[str | int],
    *,
    selected_augments: Sequence[str | int] = (),
    store: Any | None = None,
) -> bool:
    """Return True if candidate duplicates an already owned/planned Lost Chapter starter."""
    return get_item_exclusion_db().is_soft_plan_exclusive_with(
        candidate_id,
        existing_items,
        selected_augments=selected_augments,
        store=store,
    )


def compute_lost_chapter_late_decay(
    store: Any,
    item_id: str | int,
    my_items: Sequence[str | int],
    *,
    selected_augments: Sequence[str | int] = (),
    owned_complete_count: int = 0,
    effective_slot: int | None = None,
) -> tuple[float, bool, bool, str]:
    """Return `(penalty, suppress_core, suppress_plan, reason)` for late-slot Lost Chapter starters."""
    _ = store
    nid = normalize_item_id(str(item_id))
    if not nid or nid not in LOST_CHAPTER_STARTER_IDS:
        return 0.0, False, False, ""

    owned_norm = _norm_item_set(my_items)
    aug_set = _norm_aug_set(selected_augments)

    # Already building toward Lost Chapter starter or exempted by high-mana conversion augments
    if LOST_CHAPTER_COMPONENT_ID in owned_norm:
        return 0.0, False, False, ""
    if aug_set & LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS:
        return 0.0, False, False, ""

    slot = int(owned_complete_count) if effective_slot is None else int(effective_slot)
    if nid == "6655" and ECHOING_CAST_AUGMENT_ID in aug_set and slot < 3 and int(owned_complete_count) < 3:
        return 0.0, False, False, ""

    if int(owned_complete_count) >= 3 or slot >= 4:
        return (
            -7.5,
            True,
            True,
            "中后期不再补首件蓝量启动装，改出法穿/爆发或功能装",
        )
    if slot == 3:
        return (
            -5.2,
            True,
            True,
            "3件套后不再顺位补首件蓝量启动装",
        )
    if slot == 2:
        return (
            -2.4,
            True,
            False,
            "已成装2件且无遗失的章节散件，降低蓝量启动装优先级",
        )
    return 0.0, False, False, ""


def has_unambiguous_heartsteel_sunk_credit(
    my_items: Sequence[str | int],
    invested_credit: int,
) -> bool:
    """Return True only when 1200G+ HP-component credit cannot belong to an unowned Warmog (3083).

    In 16.24, Heartsteel (3084) and Warmog's Armor (3083) share identical recipes
    (1011 + 1011 + 3801). Only once Warmog (3083) is already completed does carrying
    >= 1200G of Giant's Belt / Crystalline Bracer components unambiguously signal
    a Heartsteel commitment at 2+ completed items.
    """
    if int(invested_credit or 0) < 1200:
        return False
    return WARMOG_ITEM_ID in _norm_item_set(my_items)


def is_heartsteel_midgame_blocked(
    owned_complete_count: int,
    *,
    selected_augments: Sequence[str | int] = (),
    game_time: float = 0.0,
) -> bool:
    """Return True when Heartsteel (3084) must be suppressed from midgame special builds/prompts."""
    _ = game_time
    if int(owned_complete_count or 0) < 2:
        return False
    return STEEL_YOUR_HEART_AUGMENT_ID not in _norm_aug_set(selected_augments)


def should_skip_stale_core_starter(
    item_id: str | int,
    my_items: Sequence[str | int],
    *,
    owned_complete_count: int = 0,
    selected_augments: Sequence[str | int] = (),
    store: Any | None = None,
) -> bool:
    """Return True if a template/core_build slot-0 starter is stale and must not win `next_slot_core_ids`."""
    nid = normalize_item_id(str(item_id))
    if not nid:
        return True
    if is_lost_chapter_plan_blocked(
        nid,
        my_items,
        selected_augments=selected_augments,
        store=store,
    ):
        return True
    aug_set = _norm_aug_set(selected_augments)
    owned_norm = _norm_item_set(my_items)
    if (
        nid in LOST_CHAPTER_STARTER_IDS
        and int(owned_complete_count or 0) >= 2
        and LOST_CHAPTER_COMPONENT_ID not in owned_norm
        and not (aug_set & LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS)
    ):
        return True
    if nid == HEARTSTEEL_ITEM_ID and is_heartsteel_midgame_blocked(
        owned_complete_count,
        selected_augments=selected_augments,
    ):
        return True
    return False
