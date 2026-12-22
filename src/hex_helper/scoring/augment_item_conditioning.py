"""Continuous augment-x-item conditional scoring and absent-synergy de-skewing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from hex_helper.scoring.build_synergy import normalize_item_id

DESTINY_AUGMENT_ID: str = "3081"
CONDITIONAL_MIN_GAMES: int = 15
CONDITIONAL_CONTROL_MIN_GAMES: int = 30
CONDITIONAL_SHRINK_PRIOR: float = 40.0


@dataclass(frozen=True)
class AugmentItemSignal:
    """Bounded conditional score adjustment for one (hero, item, selected_augments) tuple."""

    delta: float = 0.0
    tag: str = ""
    reason: str = ""
    preferred_starter: bool = False
    suppress_core_starter: bool = False


# High-confidence deterministic augment-x-item synergies verified on 16.24 + flywheel data.
# Key: (hero_id, augment_id, item_id) -> AugmentItemSignal
HIGH_CONFIDENCE_AUGMENT_ITEM_RULES: dict[tuple[str, str, str], AugmentItemSignal] = {
    ("4", "2062", "6655"): AugmentItemSignal(
        delta=3.2,
        tag="回响联动",
        reason="回响施放高频触发卢登被动，首件爆发收益显著领先",
        preferred_starter=True,
    ),
}

# Absent-synergy de-skew rules: when a hero's aggregate WR on an item is strongly inflated by one
# dominant augment (e.g. TF 2062 Echoing Cast @ 16% pick / 66.7% WR inflating 6655 while non-2062
# TF wins more with 2503 Torch), smoothly de-skew slot-0 starter selection when that augment is absent.
# Key: (hero_id, absent_augment_id, item_id) -> AugmentItemSignal
ABSENT_AUGMENT_DESKEW_RULES: dict[tuple[str, str, str], AugmentItemSignal] = {
    ("4", "2062", "6655"): AugmentItemSignal(
        delta=-0.8,
        tag="无回响降权",
        reason="未选回响施放时卢登边缘收益受回响样本拉偏，常规首件让位黯炎火炬",
        suppress_core_starter=True,
    ),
    ("4", "2062", "2503"): AugmentItemSignal(
        delta=1.6,
        tag="常态优先火炬",
        reason="无回响施放时黯炎火炬持续灼烧与20急速综合胜率更高",
        preferred_starter=True,
    ),
}


def compute_augment_item_conditioning(
    store: Any,
    hero_id: str | int,
    item_id: str | int,
    selected_augments: Sequence[str | int],
    *,
    owned_complete_count: int = 0,
    band_mode: str = "all",
    profile: str = "",
) -> AugmentItemSignal:
    """Compute bounded continuous augment-x-item score adjustment (excluding 3081 Destiny)."""
    _ = profile
    hid = str(hero_id or "").strip()
    nid = normalize_item_id(str(item_id))
    if not hid or not nid:
        return AugmentItemSignal()

    aug_list = [str(a).strip() for a in (selected_augments or ()) if str(a).strip()]
    aug_set = set(aug_list)

    total_delta = 0.0
    best_tag = ""
    best_reason = ""
    best_abs = 0.0
    preferred_starter = False
    suppress_core_starter = False

    # 1. Empirical conditional table lookup (from DataStore / flywheel high_beta overlay)
    if store is not None and hasattr(store, "get_augment_item_data"):
        for aid in dict.fromkeys(aug_list):
            if aid == DESTINY_AUGMENT_ID:
                continue
            try:
                aug_data = store.get_augment_item_data(hid, aid, band_mode=band_mode)
            except TypeError:
                aug_data = store.get_augment_item_data(hid, aid)
            if aug_data is None or not getattr(aug_data, "items", ()):
                continue
            raw_bl_wr = getattr(aug_data, "baseline_win_rate", None)
            baseline_wr = float(raw_bl_wr) if raw_bl_wr is not None else 0.5
            for entry in aug_data.items:
                if normalize_item_id(str(getattr(entry, "item_id", ""))) != nid:
                    continue
                games = int(getattr(entry, "games", 0) or 0)
                if games < CONDITIONAL_MIN_GAMES:
                    continue
                raw_wr = getattr(entry, "win_rate", None)
                wr = float(raw_wr) if raw_wr is not None else 0.5
                ctrl_games = int(getattr(entry, "control_games", 0) or 0)
                if ctrl_games >= CONDITIONAL_CONTROL_MIN_GAMES:
                    raw_ctrl_wr = getattr(entry, "control_win_rate", None)
                    ref_wr = float(raw_ctrl_wr) if raw_ctrl_wr is not None else baseline_wr
                else:
                    ref_wr = baseline_wr
                shrink = games / (games + CONDITIONAL_SHRINK_PRIOR)
                raw_adj = (wr - ref_wr) * 28.0 * shrink
                bounded_adj = max(-2.2, min(2.8, raw_adj))
                if abs(bounded_adj) >= 0.15:
                    total_delta += bounded_adj
                    if abs(bounded_adj) > best_abs:
                        best_abs = abs(bounded_adj)
                        best_tag = "海克斯联动" if bounded_adj > 0 else "海克斯契合弱"
                        best_reason = (
                            f"已选海克斯条件下该装备胜率差{(wr - ref_wr) * 100:+.1f}%"
                        )
                break

    # 2. High-confidence deterministic augment-x-item synergies
    for aid in dict.fromkeys(aug_list):
        rule = HIGH_CONFIDENCE_AUGMENT_ITEM_RULES.get((hid, aid, nid))
        if rule is None:
            continue
        total_delta += rule.delta
        if rule.preferred_starter:
            preferred_starter = True
        if rule.suppress_core_starter:
            suppress_core_starter = True
        if abs(rule.delta) >= best_abs:
            best_abs = abs(rule.delta)
            best_tag = rule.tag
            best_reason = rule.reason

    # 3. Absent-synergy de-skewing at slot 0 (0 completed items)
    if int(owned_complete_count or 0) == 0:
        for (rule_hid, absent_aid, rule_iid), rule in ABSENT_AUGMENT_DESKEW_RULES.items():
            if rule_hid != hid or rule_iid != nid or absent_aid in aug_set:
                continue
            total_delta += rule.delta
            if rule.preferred_starter:
                preferred_starter = True
            if rule.suppress_core_starter:
                suppress_core_starter = True
            if abs(rule.delta) >= best_abs:
                best_abs = abs(rule.delta)
                best_tag = rule.tag
                best_reason = rule.reason

    clamped = round(max(-2.5, min(3.6, total_delta)), 3)
    if clamped == 0.0 and not preferred_starter and not suppress_core_starter:
        return AugmentItemSignal()
    return AugmentItemSignal(
        delta=clamped,
        tag=best_tag,
        reason=best_reason,
        preferred_starter=preferred_starter,
        suppress_core_starter=suppress_core_starter,
    )
