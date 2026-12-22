"""Targeted regression tests for Task 3 surgical engine guards in matchup_optimizer.py."""

from __future__ import annotations

from pathlib import Path

from hex_helper.data.provider import DatasetDescriptor, ItemStaticInfo
from hex_helper.data.special_builds import SpecialAugmentBuild, SpecialSlotTier
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.matchup_optimizer import (
    _downgrade_completed_upgrade_specials,
    _evaluate_augment_synergies_from_entries,
    build_next_buy_plan,
    infer_unified_hero_profile,
    optimize_next_items,
)

ROOT = Path(__file__).resolve().parents[1]
SEED_ROOT = ROOT / "build" / "bundled_seed"
SEED_1624 = SEED_ROOT / "datasets" / "16.24" / "normal"


def _load_1624_store() -> DataStore:
    static = StaticAssetsManager(SEED_ROOT, proxy_url="")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "seed", False),
        SEED_1624,
    )
    return store


def test_3058_no_hardcoded_ad_55_cutoff_in_synergy_engine() -> None:
    """3058 must allow stat/tag synergy for zero-AD on-hit items (e.g. 3115 Nashor's) when configured."""
    entry_3058 = SpecialAugmentBuild(
        augment_id="3058",
        name="嗡嗡怪兽",
        aliases=(),
        rarity="gold",
        archetype="特效止损流",
        mechanic="额外AD转攻速",
        transformative=False,
        allow_off_profile=False,
        shifts_profile="",
        boost=1.0,
        core_items=("3115",),
        force_items=(),
        required_tags=("OnHit",),
        stat_keys=("PercentAttackSpeedMod",),
        penalize_tags=(),
        avoid_note="",
        playstyle_tip="",
    )
    wits = ItemStaticInfo(
        "3091",
        "智慧末刃",
        2800,
        ("AttackSpeed", "OnHit", "SpellBlock"),
        {"PercentAttackSpeedMod": 0.50, "FlatSpellBlockMod": 45.0},
        "",
        "complete_equipment",
    )
    bonus, labels = _evaluate_augment_synergies_from_entries([entry_3058], wits, owned_complete_count=0)
    assert bonus > 0.0
    assert labels


def test_completed_upgrade_augment_releases_profile_and_transformative_hijack() -> None:
    """Owning the upgrade target item downgrades shifts_profile, transformative, allow_off_profile, and boost."""
    store = _load_1624_store()
    sp_1319 = SpecialAugmentBuild(
        augment_id="1319",
        name="升级：献祭",
        aliases=(),
        rarity="gold",
        archetype="升级献祭",
        mechanic="",
        transformative=True,
        allow_off_profile=True,
        shifts_profile="TANK",
        boost=6.0,
        core_items=("3068", "6664", "2502"),
        force_items=("3068", "6664"),
        required_tags=(),
        stat_keys=(),
        penalize_tags=(),
        avoid_note="",
        playstyle_tip="",
    )
    # Before owning target: unchanged
    unowned = _downgrade_completed_upgrade_specials([sp_1319], ())
    assert unowned[0].transformative is True and unowned[0].force_items == ("3068", "6664")

    # After owning 3068: downgraded cleanly
    owned = _downgrade_completed_upgrade_specials([sp_1319], ("3068",))
    assert owned[0].transformative is False
    assert owned[0].allow_off_profile is False
    assert owned[0].shifts_profile == ""
    assert owned[0].force_items == ()
    assert owned[0].boost <= 1.5

    # Profile inference on AP mage (99 Lux) with 1319: shifts to TANK before owning 3068, reverts to AP after owning 3068 + AP core
    prof_before = infer_unified_hero_profile("99", store, my_items=(), selected_augments=("1319",))
    assert prof_before == "TANK"
    prof_after = infer_unified_hero_profile("99", store, my_items=("3068", "6653", "3089"), selected_augments=("1319",))
    assert prof_after == "AP"


def test_slot1_late_pen_gate_blocks_3036_3135_and_noonquiver_bypass_while_keeping_3071() -> None:
    """At 0 completed items, 3036/6694/3135/3137 stay gated even vs armor/MR stacks or with 6670 Noonquiver, while 3071 stays legal."""
    store = _load_1624_store()
    heavy_armor_enemies = [
        PlayerLiveInfo("e1", "墨菲特", "Malphite", "CHAOS", False, 15, 5, 2, 4, ("3075", "3110", "3143")),
        PlayerLiveInfo("e2", "奥恩", "Ornn", "CHAOS", False, 15, 3, 2, 6, ("3068", "3110", "3143")),
        PlayerLiveInfo("e3", "拉莫斯", "Rammus", "CHAOS", False, 15, 4, 2, 5, ("3075", "2502", "3143")),
    ]
    heavy_mr_enemies = [
        PlayerLiveInfo("e1", "加里奥", "Galio", "CHAOS", False, 15, 5, 2, 4, ("2504", "4401", "3065")),
        PlayerLiveInfo("e2", "奥恩", "Ornn", "CHAOS", False, 15, 3, 2, 6, ("2504", "6664", "3065")),
        PlayerLiveInfo("e3", "蒙多医生", "DrMundo", "CHAOS", False, 15, 4, 2, 5, ("3065", "4401", "2504")),
    ]

    # 1. Caitlyn (51) at 0 complete items vs 3 pure armor tanks -> 3036/6694 MUST NOT be Top 1
    thr_ad, recs_ad = optimize_next_items(store, "51", (), 3300.0, (), (), heavy_armor_enemies, limit=8)
    assert recs_ad[0].item_id not in ("3036", "6694")
    plan_ad = build_next_buy_plan(store, "51", (), 3300.0, recs_ad, threat=thr_ad)
    assert plan_ad is not None and plan_ad.target.item_id not in ("3036", "6694")

    # 2. Shared component 6670 (Noonquiver, 1300G) MUST NOT bypass Slot-1 3036 gate
    _, recs_nq = optimize_next_items(store, "51", ("6670",), 2000.0, (), (), heavy_armor_enemies, limit=8, collect_breakdown=True)
    assert recs_nq[0].item_id != "3036"
    r_3036 = next((r for r in recs_nq if r.item_id == "3036"), None)
    if r_3036 is not None:
        assert "中后期装" in r_3036.tags or r_3036.score_breakdown.get("penalties", 0.0) <= -3.8

    # 3. Dedicated Last Whisper (3035) DOES exempt 3036 Slot-1 gate
    _, recs_lw = optimize_next_items(store, "51", ("3035",), 1900.0, (), (), heavy_armor_enemies, limit=8, collect_breakdown=True)
    r_3036_lw = next((r for r in recs_lw if r.item_id == "3036"), None)
    assert r_3036_lw is not None
    assert "中后期装" not in r_3036_lw.tags

    # 4. Lux (99) at 0 complete items vs 3 heavy MR tanks -> 3135/3137 MUST NOT be Top 1
    _, recs_ap = optimize_next_items(store, "99", (), 3300.0, (), (), heavy_mr_enemies, limit=8)
    assert recs_ap[0].item_id not in ("3135", "3137")

    # 5. AD Bruiser (e.g. Urgot 6) vs heavy armor tanks still keeps 3071 Black Cleaver legal & boosted at 0 complete items
    _, recs_bc = optimize_next_items(store, "6", (), 3300.0, (), (), heavy_armor_enemies, limit=15, collect_breakdown=True, preferred_profile="AD")
    r_3071 = next((r for r in recs_bc if r.item_id == "3071"), None)
    assert r_3071 is not None
    assert r_3071.score_breakdown.get("matchup_counter", 0.0) >= 4.0


def test_slot_tiers_tie_break_applies_only_to_core_set_not_force_set() -> None:
    """slot_tiers gives +0.35 on matching slot for core_set items, and 0.0 extra on force_set items (protects multi-force quest ties)."""
    sp = SpecialAugmentBuild(
        augment_id="9999",
        name="测试顺位",
        aliases=(),
        rarity="gold",
        archetype="测试",
        mechanic="",
        transformative=False,
        allow_off_profile=False,
        shifts_profile="",
        boost=2.0,
        core_items=("3110", "3143"),
        force_items=("3074", "6698"),
        required_tags=(),
        stat_keys=(),
        penalize_tags=(),
        avoid_note="",
        playstyle_tip="",
        slot_tiers=(
            SpecialSlotTier(slot=1, items=("3074",), force=True),
            SpecialSlotTier(slot=1, items=("3110",), force=False),
            SpecialSlotTier(slot=2, items=("3143",), force=False),
        ),
    )
    i_3110 = ItemStaticInfo("3110", "冰霜之心", 2500, ("Armor",), {"FlatArmorMod": 75.0}, "", "complete_equipment")
    i_3143 = ItemStaticInfo("3143", "兰顿之兆", 2700, ("Armor",), {"FlatArmorMod": 75.0}, "", "complete_equipment")
    i_3074 = ItemStaticInfo("3074", "贪欲九头蛇", 3300, ("Damage",), {"FlatPhysicalDamageMod": 65.0}, "", "complete_equipment")
    i_6698 = ItemStaticInfo("6698", "亵渎九头蛇", 2850, ("Damage",), {"FlatPhysicalDamageMod": 55.0}, "", "complete_equipment")

    s_3110_s1, _ = _evaluate_augment_synergies_from_entries([sp], i_3110, owned_complete_count=0)
    s_3143_s1, _ = _evaluate_augment_synergies_from_entries([sp], i_3143, owned_complete_count=0)
    assert round(s_3110_s1 - s_3143_s1, 2) == 0.35

    s_3110_s2, _ = _evaluate_augment_synergies_from_entries([sp], i_3110, owned_complete_count=1)
    s_3143_s2, _ = _evaluate_augment_synergies_from_entries([sp], i_3143, owned_complete_count=1)
    assert round(s_3143_s2 - s_3110_s2, 2) == 0.35

    # Force items stay tied even if only 3074 is in slot_tiers slot 1
    s_3074, _ = _evaluate_augment_synergies_from_entries([sp], i_3074, owned_complete_count=0)
    s_6698, _ = _evaluate_augment_synergies_from_entries([sp], i_6698, owned_complete_count=0)
    assert s_3074 == s_6698


def test_slot1_3036_does_not_receive_ally_active_gw_bonus_at_zero_complete_items() -> None:
    """At 0 completed items, 3036 must not receive the +2.2 ally-GW bonus or contradictory reason; activates at >=1 complete."""
    store = _load_1624_store()
    ally_gw = (PlayerLiveInfo("a1", "拉克丝", "Lux", "ORDER", False, 11, 2, 2, 4, ("3165",)),)
    enemies = (
        PlayerLiveInfo("e1", "蒙多医生", "DrMundo", "CHAOS", False, 15, 5, 2, 4, ("3065", "3075", "3110", "3084")),
        PlayerLiveInfo("e2", "亚托克斯", "Aatrox", "CHAOS", False, 15, 5, 2, 4, ("6610", "6333", "3075")),
        PlayerLiveInfo("e3", "墨菲特", "Malphite", "CHAOS", False, 15, 3, 2, 6, ("3075", "3110", "3143")),
    )
    _, recs_0 = optimize_next_items(store, "236", (), 3300.0, (), ally_gw, enemies, limit=25, collect_breakdown=True)
    r3036_0 = next((r for r in recs_0 if r.item_id == "3036"), None)
    if r3036_0 is not None:
        assert r3036_0.score_breakdown.get("antiheal", 0.0) == 0.0
        assert not any("直出大轻语" in rsn for rsn in r3036_0.reasons)

    _, recs_1 = optimize_next_items(store, "236", ("6676",), 3300.0, (), ally_gw, enemies, limit=25, collect_breakdown=True)
    r3036_1 = next((r for r in recs_1 if r.item_id == "3036"), None)
    assert r3036_1 is not None
    assert r3036_1.score_breakdown.get("antiheal", 0.0) >= 2.0
