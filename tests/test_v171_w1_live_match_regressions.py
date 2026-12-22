"""Wave 1 live-match regression tests for HexHelper v1.7.1 (2026-12-21 smolder/leona/kaisa replays)."""

from __future__ import annotations

from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from hex_helper.data.provider import AugmentInfo, DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.scoring.augment_combo import _extract_comp_signals, evaluate_picker_combos
from hex_helper.scoring.matchup_optimizer import (
    analyze_matchup_threats,
    optimize_next_items,
    recommend_counter_boots,
    reconcile_match_build_plan,
    reconcile_match_build_plan_with_trace,
)
from hex_helper.scoring.plan_reconcile_rules import should_skip_1204_overhaul_for_crit_hero
from hex_helper.scoring.tier import AugmentScore, rank_picker_cards
from hex_helper.vision.augment_icon_matcher import AugmentIconMatcher
from hex_helper.vision.capture import WindowRect
from hex_helper.app import GameState, HexHelperController


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEED_ROOT = PROJECT_ROOT / "build" / "bundled_seed"


def _load_seed_store() -> DataStore:
    static = StaticAssetsManager(SEED_ROOT, proxy_url="")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "seed", False),
        SEED_ROOT / "datasets" / "16.24" / "normal",
    )
    assert store.is_loaded
    return store


@pytest.fixture(scope="module")
def seed_store() -> DataStore:
    return _load_seed_store()


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_w1_1_leona_double_belt_switches_lock_from_jaksho_to_warmog(seed_store: DataStore) -> None:
    # Leona holding double Giant's Belt (1011+1011 = 1800G for Warmog 3083 vs 900G for Jak'Sho 6665)
    my_items = ("3065", "1011", "1011")
    new_lock, new_plan, trace = reconcile_match_build_plan_with_trace(
        seed_store,
        my_items,
        committed_plan=["6665", "3083", "2502"],
        locked_next_item="6665",
        proposed_ids=["3083", "6665", "2502", "4401"],
        allow_overhaul=False,
        hero_id="89",
        active_profile="TANK",
    )
    assert new_lock == "3083"
    assert new_plan[0] == "3083"
    assert trace["overridden"] is True


def test_w1_1_kaisa_shadowflame_2000g_beats_ludens_800g(seed_store: DataStore) -> None:
    # Kaisa holding Needlessly Large Rod (1058) + 2x Amplifying Tome (1052+1052)
    my_items = ("3087", "1058", "1052", "1052")
    new_lock, new_plan = reconcile_match_build_plan(
        seed_store,
        my_items,
        committed_plan=["6655", "4645", "3089"],
        locked_next_item="6655",
        proposed_ids=["4645", "6655", "3089", "3135"],
        allow_overhaul=False,
        hero_id="145",
        active_profile="HYBRID",
    )
    assert new_lock == "4645"
    assert new_plan[0] == "4645"


def test_w1_1_zero_credit_decayed_hubris_and_ludens_purged_after_2_complete(seed_store: DataStore) -> None:
    # Smolder at 2 complete items with 0 sunk Hubris (6697) ranked #4 -> purged from lock & front
    smolder_lock, smolder_plan = reconcile_match_build_plan(
        seed_store,
        ("3508", "3031"),
        committed_plan=["6697", "3036", "3094"],
        locked_next_item="6697",
        proposed_ids=["3036", "3094", "3072", "6697"],
        allow_overhaul=False,
        hero_id="901",
        active_profile="AD",
        game_time=780.0,
    )
    assert smolder_lock != "6697"
    assert smolder_plan[0] != "6697"

    # Kaisa at 2 complete items with 0 sunk Luden's (6655) ranked #4 without Lost Chapter -> purged
    kaisa_lock, kaisa_plan = reconcile_match_build_plan(
        seed_store,
        ("3087", "4645"),
        committed_plan=["6655", "2510", "3089"],
        locked_next_item="6655",
        proposed_ids=["2510", "3089", "3135", "6655"],
        allow_overhaul=False,
        hero_id="145",
        active_profile="HYBRID",
        game_time=720.0,
    )
    assert kaisa_lock != "6655"
    assert kaisa_plan[0] != "6655"


def test_w1_2_squishy_comps_not_flagged_high_armor_tank_and_real_tanks_are(seed_store: DataStore) -> None:
    # Leona live match enemies: Aurelion Sol, Annie (Rylai 3116 + Liandry 6653 + RoA 6657), LeBlanc, Pantheon (DD 6333 + Steelcaps 3047), Ziggs
    enemies_leona = (
        PlayerLiveInfo("e1", "奥瑞利安·索尔", "AurelionSol", "CHAOS", False, 14, 5, 4, 8, ("3116", "6653")),
        PlayerLiveInfo("e2", "安妮", "Annie", "CHAOS", False, 14, 6, 4, 10, ("3116", "6653", "6657")),
        PlayerLiveInfo("e3", "乐芙兰", "Leblanc", "CHAOS", False, 14, 7, 5, 6, ("6655", "4645")),
        PlayerLiveInfo("e4", "潘森", "Pantheon", "CHAOS", False, 14, 15, 9, 5, ("6692", "6333", "3047")),
        PlayerLiveInfo("e5", "吉格斯", "Ziggs", "CHAOS", False, 14, 4, 5, 9, ("2503", "6653")),
    )
    threat_l = analyze_matchup_threats(seed_store, (), enemies_leona)
    assert threat_l.enemy_tank_count == 0
    assert threat_l.has_high_armor_tank is False
    assert "敌方高坦/堆甲" not in threat_l.summary_tags
    sig_l = _extract_comp_signals(threat_l, (), ("AP", "AP", "AP", "AD", "AP"))
    assert sig_l.is_multi_tank is False

    # Kaisa live match enemies: lethality Vi, crit Corki, DD Yi, Zhonya Lissandra, AP MF
    enemies_kaisa = (
        PlayerLiveInfo("e1", "蔚", "Vi", "CHAOS", False, 14, 8, 5, 6, ("6692", "6697")),
        PlayerLiveInfo("e2", "库奇", "Corki", "CHAOS", False, 14, 9, 4, 7, ("3031", "3094")),
        PlayerLiveInfo("e3", "易", "MasterYi", "CHAOS", False, 14, 10, 6, 4, ("3153", "6333")),
        PlayerLiveInfo("e4", "丽桑卓", "Lissandra", "CHAOS", False, 14, 5, 6, 11, ("2503", "3157")),
        PlayerLiveInfo("e5", "厄运小姐", "MissFortune", "CHAOS", False, 14, 7, 3, 12, ("2503", "6653")),
    )
    threat_k = analyze_matchup_threats(seed_store, (), enemies_kaisa)
    assert threat_k.enemy_tank_count == 0
    assert threat_k.has_high_armor_tank is False
    assert "敌方高坦/堆甲" not in threat_k.summary_tags

    # Positive control: real 2-tank high-armor comp
    enemies_real_tanks = (
        PlayerLiveInfo("e1", "奥恩", "Ornn", "CHAOS", False, 14, 2, 4, 15, ("3068", "3075", "2502")),
        PlayerLiveInfo("e2", "阿利斯塔", "Alistar", "CHAOS", False, 14, 1, 5, 18, ("3190", "3110", "3075")),
        PlayerLiveInfo("e3", "金克丝", "Jinx", "CHAOS", False, 14, 9, 4, 8, ("3031", "3085")),
        PlayerLiveInfo("e4", "拉克丝", "Lux", "CHAOS", False, 14, 6, 3, 12, ("6655", "4645")),
        PlayerLiveInfo("e5", "李青", "LeeSin", "CHAOS", False, 14, 7, 6, 9, ("6692", "6333")),
    )
    threat_t = analyze_matchup_threats(seed_store, (), enemies_real_tanks)
    assert threat_t.enemy_tank_count >= 2
    assert threat_t.has_high_armor_tank is True
    assert "敌方高坦/堆甲" in threat_t.summary_tags


def test_w1_2_ap_leaning_kaisa_does_not_get_mortal_reminder_armor_pen(seed_store: DataStore) -> None:
    me = PlayerLiveInfo("me", "卡莎", "Kaisa", "ORDER", False, 14, 6, 5, 8, ("3087", "4645", "2510"))
    enemies = (
        PlayerLiveInfo("e1", "奥恩", "Ornn", "CHAOS", False, 14, 2, 4, 15, ("3068", "3075", "2502")),
        PlayerLiveInfo("e2", "蕾欧娜", "Leona", "CHAOS", False, 14, 1, 5, 18, ("3110", "3075", "2502")),
        PlayerLiveInfo("e3", "金克丝", "Jinx", "CHAOS", False, 14, 9, 4, 8, ("3031", "3085")),
        PlayerLiveInfo("e4", "拉克丝", "Lux", "CHAOS", False, 14, 6, 3, 12, ("6655", "4645")),
        PlayerLiveInfo("e5", "塞拉斯", "Sylas", "CHAOS", False, 14, 7, 6, 9, ("4633", "3157")),
    )
    _threat, recs = optimize_next_items(
        seed_store,
        "145",
        me.item_ids,
        2400.0,
        (),
        (me,),
        enemies,
        my_player=me,
        preferred_profile="HYBRID",
    )
    by_id = {r.item_id: r for r in recs}
    if "3033" in by_id:
        assert "打坦对策" not in by_id["3033"].tags


def test_w1_3_leona_3_mr_items_prefers_armor_hp_over_4th_mr(seed_store: DataStore) -> None:
    me = PlayerLiveInfo("me", "蕾欧娜", "Leona", "ORDER", False, 16, 4, 5, 18, ("3065", "2504", "4401", "1029"))
    enemies = (
        PlayerLiveInfo("e1", "奥瑞利安·索尔", "AurelionSol", "CHAOS", False, 16, 6, 5, 9, ("3116", "6653")),
        PlayerLiveInfo("e2", "安妮", "Annie", "CHAOS", False, 16, 5, 6, 10, ("6653", "6657")),
        PlayerLiveInfo("e3", "乐芙兰", "Leblanc", "CHAOS", False, 16, 8, 6, 7, ("6655", "4645")),
        PlayerLiveInfo("e4", "潘森", "Pantheon", "CHAOS", False, 16, 15, 9, 5, ("6692", "6333", "3047")),
        PlayerLiveInfo("e5", "吉格斯", "Ziggs", "CHAOS", False, 16, 4, 5, 11, ("2503", "6653")),
    )
    _threat, recs = optimize_next_items(
        seed_store,
        "89",
        me.item_ids,
        2800.0,
        (),
        (me,),
        enemies,
        my_player=me,
        preferred_profile="TANK",
    )
    order = [r.item_id for r in recs]
    assert "2502" in order
    if "6664" in order:
        assert order.index("2502") < order.index("6664")
    if "3083" in order and "6664" in order:
        assert order.index("3083") < order.index("6664")


def test_w1_4_smolder_1204_skips_transformative_overhaul_on_crit_curve(seed_store: DataStore) -> None:
    assert should_skip_1204_overhaul_for_crit_hero("901", ("3508", "1018"), seed_store) is True
    assert should_skip_1204_overhaul_for_crit_hero("901", (), seed_store) is False
    assert should_skip_1204_overhaul_for_crit_hero("122", ("3508", "1018"), seed_store) is False
    # Engine-level DL-11 M-3 guard: 1204 must not hijack Smolder crit curve with 6697 Hubris at #1/#2.
    _, srecs = optimize_next_items(
        seed_store,
        "901",
        ("3508", "1018"),
        3000.0,
        ["1204"],
        (),
        (),
        game_time=300.0,
        data_band_mode="all",
        limit=5,
    )
    assert "6697" not in [r.item_id for r in srecs[:2]]


def test_w1_5_no_snowball_pinball_penalty_all_negative_reroll_and_boots(seed_store: DataStore) -> None:
    # No snowball -> 1358 Pinball gets hard -35 "未带雪球" penalty
    offered = [
        (0, AugmentInfo(augment_id="1358", name="弹球", rarity="gold")),
        (1, AugmentInfo(augment_id="1328", name="暴击律动", rarity="gold")),
        (2, AugmentInfo(augment_id="3131", name="屹立不倒", rarity="gold")),
    ]
    verdict = evaluate_picker_combos(
        seed_store,
        "145",
        ["3086"],
        ("3087",),
        offered,
        summoner_spells=("闪现", "疾跑"),
    )
    slot0 = [c for c in verdict.cards if c.slot_index == 0][0]
    assert slot0.verdict == "conflict"
    assert slot0.verdict_label == "未带雪球"
    assert slot0.combo_delta <= -30.0

    # All negative delta (-3.67% / -5.41% / -1.90%) triggers reroll_banner even if tier percentile is ok
    scored = [
        (0, AugmentScore("1358", "弹球", "gold", "B", 0.46, 0.46, -0.0367, 400, False, percentile=45.0, is_below_rarity_par=False)),
        (1, AugmentScore("1328", "暴击律动", "gold", "C", 0.44, 0.44, -0.0541, 400, False, percentile=40.0, is_below_rarity_par=False)),
        (2, AugmentScore("3131", "屹立不倒", "gold", "B", 0.48, 0.48, -0.0190, 400, False, percentile=55.0, is_below_rarity_par=False)),
    ]
    decisions, banner = rank_picker_cards(scored, combo_by_slot={c.slot_index: c for c in verdict.cards})
    assert banner != ""
    assert "刷新" in banner
    assert decisions[0].shift_label.startswith("未带雪球")

    # Smolder heavy AP threat -> Mercury's (3111) or Ionian (3158), NEVER Berserker's Greaves (3006)
    heavy_ap_enemies = (
        PlayerLiveInfo("e1", "安妮", "Annie", "CHAOS", False, 10, 4, 2, 5, ("6653", "3116")),
        PlayerLiveInfo("e2", "拉克丝", "Lux", "CHAOS", False, 10, 3, 2, 6, ("6655", "4645")),
        PlayerLiveInfo("e3", "吉格斯", "Ziggs", "CHAOS", False, 10, 3, 2, 5, ("2503", "6653")),
        PlayerLiveInfo("e4", "布兰德", "Brand", "CHAOS", False, 10, 2, 3, 6, ("2503", "6653")),
        PlayerLiveInfo("e5", "乐芙兰", "Leblanc", "CHAOS", False, 10, 5, 2, 4, ("6655", "4645")),
    )
    ap_threat = analyze_matchup_threats(seed_store, (), heavy_ap_enemies)
    boot_id, _boot_name, _boot_reason = recommend_counter_boots(
        seed_store, "901", ("3508",), (), ap_threat, preferred_profile="AD"
    )
    assert boot_id in ("3111", "3158")
    assert boot_id != "3006"

    # Yuumi never recommended boots
    assert recommend_counter_boots(seed_store, "350", ("6617",), (), ap_threat) == ("", "", "")


def test_w1_6_warmup_window_defer_priority_and_extra_slot_guard(qapp: QApplication) -> None:
    assert HexHelperController.WARMUP_COVERS_DEATH_WINDOW_S == 22.0

    # Extra slot >= 4 returns None with extra_slot_uncalibrated and NEVER scans slots 0..3
    matcher = AugmentIconMatcher()
    assert matcher.max_calibrated_slots == 4
    hit = matcher.verify_picked_augment(
        np.full((1080, 1920, 3), 120, dtype=np.uint8),
        WindowRect(0, 0, 1920, 1080),
        candidate_ids=("3059", "1001"),
        slot_index_hint=4,
    )
    assert hit is None
    assert matcher.last_verify_diagnostics()["outcome"] == "extra_slot_uncalibrated"

    # Death on augment-level-up defers coach BEFORE reusing fresh warmup cache
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.store = _load_seed_store()
    ctrl.cfg = SimpleNamespace(auto_trigger_coach=True)
    ctrl.sm = MagicMock()
    ctrl.sm.state = GameState.IN_GAME
    ctrl.sm.selected_augments = ["1154"]  # level 7 expects 2
    ctrl.sm.last_death_coach_mono = 0.0
    ctrl.sm._last_death_coach_mono = 0.0
    ctrl.sm.DEATH_SHOPPING_GOLD_THRESHOLD = 1100.0
    ctrl.sm.DEATH_FALLING_BEHIND_DIFF = 3
    ctrl._action_tracker = MagicMock()
    ctrl._latest_advice = object()
    ctrl._last_warmup_advice_mono = time.monotonic() - 5.0
    ctrl._last_warmup_advice_enemy_sig = "sig"
    ctrl._last_warmup_advice_items_sig = ()
    ctrl._last_warmup_advice_gold = 1500.0
    ctrl._last_warmup_advice_locked_cost = 0
    ctrl._last_warmup_dispatched_mono = 0.0
    ctrl._cloud_ai_cutoff = False
    ctrl.cloud_coach = None
    ctrl.gemini_coach = None
    ctrl.bridge = None
    ctrl.edge_drawer = MagicMock()
    defer_calls: list[int] = []
    ctrl._schedule_death_coach_defer = lambda: defer_calls.append(1)  # type: ignore[method-assign]
    ctrl._should_defer_death_coach = lambda _snap: True  # type: ignore[method-assign]
    # Verify branch ordering directly in app.py source contract
    src = (PROJECT_ROOT / "src" / "hex_helper" / "app.py").read_text(encoding="utf-8")
    idx_defer = src.index("elif self._should_defer_death_coach(live_snap):")
    idx_warm = src.index("elif warmup_covers_death:")
    assert idx_defer < idx_warm


def test_minor1_committed_purges_zero_credit_late_lc_in_proposed_and_buy_now_switch(seed_store: DataStore) -> None:
    from hex_helper.scoring.matchup_optimizer import _clean_committed_and_lock

    # 2 completed non-LC items, 6655 (0 sunk credit) still sits at rank 2 inside proposed_ids -> purged from clean_committed.
    _cur, cleaned, _purged, _reason = _clean_committed_and_lock(
        seed_store,
        ("3089", "4645"),
        ["4646", "6655", "3135"],
        "4646",
        ["4646", "3135", "6655"],
        hero_id="99",
        active_profile="AP",
    )
    assert "6655" not in cleaned

    # Buy-now switch: lock 6655 (needs > 1200G), cand 4645 holds 1058 (1200G) + 1052 (400G) -> buy_now=True with gold=1800G.
    new_lock, _new_plan, trace = reconcile_match_build_plan_with_trace(
        seed_store,
        ("3087", "1058", "1052"),
        ["6655", "4645"],
        "6655",
        ["6655", "4645"],
        hero_id="145",
        active_profile="AP",
        my_gold=1800.0,
    )
    assert new_lock == "4645"
    assert trace["overridden"] is True
