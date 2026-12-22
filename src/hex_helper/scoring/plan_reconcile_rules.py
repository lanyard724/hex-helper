"""Leaf rules for item-plan lock reconciliation, sunk-cost switching, and 1204 crit-hero guards."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.item_plan_guards import (
    HEARTSTEEL_ITEM_ID,
    STEEL_YOUR_HEART_AUGMENT_ID,
    WARMOG_ITEM_ID,
    compute_lost_chapter_late_decay,
    has_unambiguous_heartsteel_sunk_credit,
)

SELF_STACKING_HERO_IDS: frozenset[str] = frozenset(
    {"901", "45", "75", "235", "136", "203", "412", "50"}
)
_CRIT_PATH_ITEM_IDS: frozenset[str] = frozenset({"3032", "1018", "3508", "3031", "6676"})


def should_switch_lock_for_sunk_advantage(
    cur_lock: str,
    lock_credit: int,
    lock_buy_now: bool,
    candidate_id: str,
    candidate_credit: int,
    candidate_buy_now: bool,
    *,
    my_items: Sequence[str],
    selected_augments: Sequence[str] = (),
) -> tuple[bool, str]:
    """Return `(should_switch, concise_reason)` when a candidate outvalues the locked item by sunk cost."""
    norm_lock = normalize_item_id(str(cur_lock or ""))
    norm_cand = normalize_item_id(str(candidate_id or ""))
    if not norm_lock or not norm_cand or norm_cand == norm_lock:
        return False, ""

    lock_cred = int(lock_credit or 0)
    cand_cred = int(candidate_credit or 0)
    aug_set = {str(a).strip() for a in (selected_augments or ()) if str(a).strip()}

    # Preserve shared-belt anti-misread guard strictly between Heartsteel (3084) and Warmog (3083)
    if (
        {norm_cand, norm_lock} == {HEARTSTEEL_ITEM_ID, WARMOG_ITEM_ID}
        and not has_unambiguous_heartsteel_sunk_credit(my_items, cand_cred)
        and STEEL_YOUR_HEART_AUGMENT_ID not in aug_set
    ):
        return False, ""

    diff = cand_cred - lock_cred
    if cand_cred >= 1600 and lock_cred <= 1000:
        return True, f"高沉没换锁({cand_cred}G vs {lock_cred}G)"
    if cand_cred >= 1200 and diff >= 600:
        return True, f"沉没成本领先+{diff}G({cand_cred}G)"
    if bool(candidate_buy_now) and (not bool(lock_buy_now)) and cand_cred > lock_cred:
        return True, f"可直合成且沉没领先({cand_cred}G>{lock_cred}G)"
    return False, ""


def should_purge_zero_credit_decayed_lock(
    cur_lock: str,
    lock_credit: int,
    rank_in_proposed: int,
    *,
    my_items: Sequence[str],
    owned_complete_count: int,
    selected_augments: Sequence[str],
    store: Any,
    is_expired_stacker: bool,
) -> tuple[bool, str]:
    """Return `(should_purge, concise_reason)` for stale 0G-sunk locks ranked below top-2."""
    if not str(cur_lock or "").strip():
        return False, ""
    if int(lock_credit or 0) != 0:
        return False, ""
    rank = int(rank_in_proposed)
    if not (rank >= 2 or rank < 0):
        return False, ""
    if bool(is_expired_stacker):
        return True, "0沉没过期叠层旧锁退场"
    penalty, _, _, _ = compute_lost_chapter_late_decay(
        store,
        cur_lock,
        my_items,
        selected_augments=selected_augments,
        owned_complete_count=owned_complete_count,
    )
    if penalty < 0.0:
        return True, "0沉没后期章节旧锁退场"
    return False, ""


def compute_locked_norm_bonus(
    lock_credit: int,
    best_alt_credit: int,
    best_alt_buy_now: bool,
    lock_buy_now: bool,
    survival_emergency: bool,
) -> float:
    """Compute continuous step-down retention bonus for the currently locked item."""
    lock_cred = int(lock_credit or 0)
    alt_cred = int(best_alt_credit or 0)
    diff = alt_cred - lock_cred
    if alt_cred >= 1600 and diff >= 800:
        return 0.0
    if bool(best_alt_buy_now) and (not bool(lock_buy_now)) and diff >= 600:
        return 0.6
    if alt_cred >= 1200 and diff >= 600:
        return 1.0
    if lock_cred == 0 and bool(survival_emergency):
        return 1.6
    return 5.2


def should_skip_1204_overhaul_for_crit_hero(
    hero_id: str | int,
    my_items: Sequence[str],
    store: Any,
) -> bool:
    """Return True when a self-stacking hero already committed to crit should keep its crit curve under 1204."""
    if str(hero_id or "").strip() not in SELF_STACKING_HERO_IDS:
        return False
    for raw_iid in my_items or ():
        iid = str(raw_iid or "").strip()
        if not iid:
            continue
        nid = normalize_item_id(iid)
        if nid in _CRIT_PATH_ITEM_IDS:
            return True
        if store is not None:
            info = store.get_item_info(iid)
            stats = getattr(info, "stats", None) or {}
            if float(stats.get("FlatCritChanceMod", 0) or 0) > 0:
                return True
            if nid and nid != iid:
                ninfo = store.get_item_info(nid)
                nstats = getattr(ninfo, "stats", None) or {}
                if float(nstats.get("FlatCritChanceMod", 0) or 0) > 0:
                    return True
    return False
