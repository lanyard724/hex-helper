"""Tests for HexHelper v1.5.4 12-match live audit fixes (Sub-Plan 3 Tasks A-E)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

import hex_helper.app as app_mod
from hex_helper.data.provider import (
    AugmentInfo,
    DatasetDescriptor,
    ItemStaticInfo,
)
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.augment_combo import evaluate_picker_combos, infer_match_build_profile
from hex_helper.scoring.matchup_optimizer import _is_item_off_active_profile, optimize_next_items
from hex_helper.vision.click_tracker import ClickTracker
from hex_helper.vision.detector import DetectedCard, PickerDetectionResult, stitch_same_row_colon_lines
from hex_helper.vision.ocr_winrt import OcrLine
from hex_helper.vision.worker import HexVisionWorker, VisionTickContext


def _make_audit_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "220013": ItemStaticInfo("220013", "魄罗佳肴", 0, (), {}, category="consumable"),
        "3102": ItemStaticInfo("3102", "女妖面纱", 3000, ("SpellBlock", "SpellDamage"), {"FlatMagicDamageMod": 105.0, "FlatSpellBlockMod": 40.0}, category="complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("MagicPenetration", "SpellDamage"), {"FlatMagicDamageMod": 95.0}, category="complete_equipment"),
        "3115": ItemStaticInfo("3115", "纳什之牙", 3000, ("AttackSpeed", "SpellDamage", "OnHit"), {"FlatMagicDamageMod": 80.0, "PercentAttackSpeedMod": 0.50}, category="complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("MagicPenetration", "SpellDamage"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health",), {"FlatHPPoolMod": 1000.0}, category="complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, category="complete_equipment"),
        "8010": ItemStaticInfo("8010", "放血者的诅咒", 2900, ("Health", "SpellDamage"), {"FlatHPPoolMod": 400.0, "FlatMagicDamageMod": 65.0}, category="complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3400, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3200, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment", has_grievous=True),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3100, ("Damage", "Health"), {"FlatPhysicalDamageMod": 45.0, "FlatHPPoolMod": 450.0}, category="complete_equipment", has_grievous=True),
        "3123": ItemStaticInfo("3123", "死刑宣告", 800, ("Damage",), {"FlatPhysicalDamageMod": 15.0}, category="component", has_grievous=True),
        "3165": ItemStaticInfo("3165", "莫雷洛秘典", 2850, ("SpellDamage",), {"FlatMagicDamageMod": 75.0}, category="complete_equipment", has_grievous=True),
        "3916": ItemStaticInfo("3916", "湮灭宝珠", 800, ("SpellDamage",), {"FlatMagicDamageMod": 25.0}, category="component", has_grievous=True),
        "3075": ItemStaticInfo("3075", "荆棘之甲", 2450, ("Health", "Armor"), {"FlatHPPoolMod": 150.0, "FlatArmorMod": 75.0}, category="complete_equipment", has_grievous=True),
        "3074": ItemStaticInfo("3074", "贪欲九头蛇", 3300, ("Damage", "LifeSteal"), {"FlatPhysicalDamageMod": 65.0}, category="complete_equipment"),
    }
    static.champions_by_id = {"145": "卡莎", "350": "悠米", "516": "奥恩"}
    static.champion_aliases = {"145": "Kaisa", "350": "Yuumi", "516": "Ornn"}
    static.augment_map = {
        "1015": AugmentInfo("1015", "死亡之环", "prismatic", ""),
        "3049": AugmentInfo("3049", "装甲冲击", "gold", ""),
        "1048": AugmentInfo("1048", "珠光护手", "prismatic", ""),
    }
    ds_dir = tmp_path / "ds_audit"
    ds_dir.mkdir(parents=True, exist_ok=True)
    import json

    (ds_dir / "augments.json").write_text(
        json.dumps(
            {
                "9001": {"name": "普通符文甲", "rarity": "gold"},
                "9002": {"name": "普通符文乙", "rarity": "gold"},
                "3049": {"name": "装甲冲击", "rarity": "gold"},
                "1015": {"name": "死亡之环", "rarity": "prismatic"},
                "1048": {"name": "珠光护手", "rarity": "prismatic"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (ds_dir / "heroes.json").write_text(
        json.dumps(
            {
                "145": {"name": "卡莎", "title": "", "games": 5000, "wins": 2600, "win_rate": 0.52, "pick_rate": 0.08, "rank": 2},
                "350": {"name": "悠米", "title": "", "games": 5000, "wins": 2500, "win_rate": 0.50, "pick_rate": 0.04, "rank": 20},
                "516": {"name": "奥恩", "title": "", "games": 5000, "wins": 2600, "win_rate": 0.52, "pick_rate": 0.04, "rank": 15},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (ds_dir / "hero_item_recommendations.json").write_text(
        json.dumps(
            {
                "145": {
                    "3102": {"games": 800, "wins": 440, "win_rate": 0.55},
                    "3031": {"games": 700, "wins": 385, "win_rate": 0.55},
                    "3033": {"games": 600, "wins": 324, "win_rate": 0.54},
                    "6609": {"games": 580, "wins": 313, "win_rate": 0.54},
                },
                "516": {
                    "3083": {"games": 900, "wins": 495, "win_rate": 0.55},
                    "3065": {"games": 800, "wins": 440, "win_rate": 0.55},
                    "3135": {"games": 400, "wins": 212, "win_rate": 0.53},
                    "3115": {"games": 350, "wins": 182, "win_rate": 0.52},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (ds_dir / "core_builds.json").write_text(
        json.dumps(
            {
                "145": [{"items": ["3031", "3033"], "ordered": True, "games": 500, "wins": 280, "win": 0.56, "pick": 0.30}],
                "516": [{"items": ["3083", "3065", "3075"], "ordered": True, "games": 500, "wins": 280, "win": 0.56, "pick": 0.30}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False), ds_dir)
    return store


def test_task_a_poro_snax_0_items_uncommitted_and_unlocks_gamble(tmp_path: Path) -> None:
    store = _make_audit_store(tmp_path)
    prof0 = infer_match_build_profile(store, "516", selected_augments=(), my_items=("220013",))
    assert prof0.profile_committed is False
    assert prof0.penalized_axes == ()
    assert prof0.direction_label == "待定流派 · 首选定方向"

    # Cross-profile gamble rule 1048 (AP crit spell) is NOT skipped in round 1 when uncommitted
    aug_1048 = AugmentInfo("1048", "珠光护手", "prismatic", "")
    verdict = evaluate_picker_combos(
        store,
        "516",
        selected_augments=(),
        my_items=("220013",),
        offered=[(0, aug_1048)],
    )
    assert all("conflict" not in c.reason for c in verdict.cards)

    # Once a complete item is bought OR manual override set, profile becomes committed
    prof_bought = infer_match_build_profile(store, "516", selected_augments=(), my_items=("220013", "3083"))
    assert prof_bought.profile_committed is True


def test_task_b_worker_capture_mono_and_stale_frame_guard() -> None:
    # 1. Worker stamps capture_mono before frame grab
    clock_vals = iter([10.0, 10.5])

    class FakeCapturer:
        backend = "dxgi"
        consecutive_black_frames = 0

        def grab(self, region=None):
            return SimpleNamespace(is_black=False, frame_bgr=np.zeros((10, 10, 3), dtype=np.uint8), backend="dxgi")

    class FakeDetector:
        def process_frame(self, *args, **kwargs):
            return PickerDetectionResult(picker_visible=False, stable=False, rerolled=False, cards=(), cards_seen_on_frame=False)

    worker = HexVisionWorker(
        detector=FakeDetector(),
        capturer=FakeCapturer(),
        ocr_engine=SimpleNamespace(),
        find_window_fn=lambda: SimpleNamespace(hwnd=1, left=0, top=0, width=100, height=100, as_bbox=lambda: (0, 0, 100, 100)),
        is_foreground_fn=lambda hwnd: True,
        primary_rect_fn=lambda: None,
        clock_fn=lambda: next(clock_vals, 11.0),
    )
    out = worker._execute_full_tick(VisionTickContext(vision_gen=1, game_state="IN_GAME"))
    assert out is not None and out.capture_mono >= 10.5

    # 2. Stale frame capture_mono <= _visual_vanish_mono + 0.25 preserves frozen slot & diffs
    app = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    card = DetectedCard(2, AugmentInfo("1015", "死亡之环", "prismatic", ""), 0.99, (700, 300, 900, 400), "prismatic")
    app.sm = SimpleNamespace(
        state=app_mod.GameState.AUGMENT_PICKING,
        active_cards=(card,),
        _picker_closed_since=None,
        pending_transmute=None,
        is_degraded_2999=False,
        _is_stat_anvil_offer=lambda _c: False,
        _is_bonus_event_offer=lambda _c: False,
        on_picker_result=lambda res, clicked_slot, now_mono: app_mod.StateStepEffects(),
    )
    app.click_tracker = SimpleNamespace(last_clicked_slot=0, last_resolve_confidence=0.90)
    app._devlab_active = False
    app._last_cards_seen_mono = 9.9
    app._visual_vanish_mono = 10.0
    app._last_fast_vanish_diffs = {0: 40.0, 2: 128.7}
    app._frozen_pick_slot = 2
    app._frozen_pick_source = "fast_vanish_strong_override"
    app._frozen_pick_confidence = 0.80
    app._last_rerolled_slot = None
    app._last_reroll_mono = 0.0
    app._overlays_hidden_by_user = True
    app._is_full_locked = lambda: False
    app._maybe_auto_switch_first_prismatic = lambda *_a: None
    app.augment_overlay = SimpleNamespace(isVisible=lambda: False)
    app.combo_overlay = SimpleNamespace(mode="normal")
    app._mark_overlay_close = lambda *_a: None
    app._cancel_death_coach_defer = lambda *_a: None
    app._cancel_augment_remove_coach_defer = lambda *_a: None
    app._cancel_pending_icon_verify = lambda *_a: None
    app._cancel_inflight_picker_coach = lambda *_a: None
    app._handle_transmute_hits = lambda *_a, **_kw: None
    app._handle_passive_hud_hover = lambda *_a, **_kw: None
    app._current_game_time_s = lambda: 60.0

    stale_res = PickerDetectionResult(picker_visible=True, stable=True, rerolled=False, cards=(card,), cards_seen_on_frame=True)
    rect = SimpleNamespace(left=0, top=0, width=1920, height=1080)
    app._apply_vision_frame_results(
        res=stale_res,
        game_rect=rect,
        now_mono=10.30,
        force=False,
        capture_ms=2.0,
        timings={},
        roi_crops={},
        transmute_hits=[],
        passive_hover_hit=None,
        transmute_trace={},
        plan_b_ran=False,
        plan_b_item_hits=[],
        plan_b_item_states={},
        plan_b_aug_hits=[],
        frame_bgr=None,
        t_main0=0.0,
        from_worker=True,
        frame_capture_mono=10.15,
    )
    assert app._frozen_pick_slot == 2
    assert app._visual_vanish_mono == 10.0
    assert app._last_fast_vanish_diffs == {0: 40.0, 2: 128.7}

    # Frame captured well AFTER vanish (> +0.25s) clears stale freeze normally
    app._apply_vision_frame_results(
        res=stale_res,
        game_rect=rect,
        now_mono=10.50,
        force=False,
        capture_ms=2.0,
        timings={},
        roi_crops={},
        transmute_hits=[],
        passive_hover_hit=None,
        transmute_trace={},
        plan_b_ran=False,
        plan_b_item_hits=[],
        plan_b_item_states={},
        plan_b_aug_hits=[],
        frame_bgr=None,
        t_main0=0.0,
        from_worker=True,
        frame_capture_mono=10.40,
    )
    assert app._frozen_pick_slot is None


def test_task_b_click_tracker_ace_strong_vanish_override() -> None:
    tracker = ClickTracker()
    tracker._poll_count = 10
    tracker._any_lbutton_state_nonzero = False
    tracker._click_events_seen = 0
    # Simulate ACE cursor dwell parked on slot 0 for many samples (conf >= 0.72), zero LBUTTON clicks
    for i in range(6):
        tracker._hover_history.append((1.0 + i * 0.05, 0, False, (200, 250)))
    slot, source = tracker.resolve_selection(
        close_ts=1.35,
        valid_slots={0, 1, 2},
        fast_vanish_diffs={0: 64.0, 1: 20.0, 2: 128.7},
    )
    assert slot == 2
    assert source == "fast_vanish_strong_override"

    # Ratio < 1.75x must NOT override
    slot_keep, source_keep = tracker.resolve_selection(
        close_ts=1.35,
        valid_slots={0, 1, 2},
        fast_vanish_diffs={0: 90.0, 1: 20.0, 2: 120.0},
    )
    assert slot_keep == 0
    assert source_keep == "cursor_dwell"


def test_task_c_profile_filters_and_grievous_family_dedup(tmp_path: Path) -> None:
    store = _make_audit_store(tmp_path)
    enemies_heal = [PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 11, 4, 1, 10, ("6617", "3065"))]

    # 1. Kai'Sa (145) AD blocks 3102 Banshee's Veil
    assert _is_item_off_active_profile(store, "3102", "AD") is True
    _, kaisa_recs = optimize_next_items(
        store, "145", ("3031",), 3200.0, [], [], enemies_heal, limit=6, preferred_profile="AD"
    )
    kaisa_ids = [r.item_id for r in kaisa_recs]
    assert "3102" not in kaisa_ids

    # 2. High-heal matchup keeps at most 1 physical GW & at most 1 magic GW in top-K
    assert sum(1 for x in kaisa_ids if x in ("3033", "6609", "3123")) <= 1
    assert sum(1 for x in kaisa_ids if x in ("3165", "3916")) <= 1

    # 3. TANK blocks 3135 / 3115, while Yuumi Stage 3 still exempts 4645
    assert _is_item_off_active_profile(store, "3135", "TANK") is True
    assert _is_item_off_active_profile(store, "3115", "TANK") is True
    _, ornn_recs = optimize_next_items(
        store, "516", ("3083",), 3200.0, [], [], enemies_heal, limit=6, preferred_profile="TANK"
    )
    ornn_ids = [r.item_id for r in ornn_recs]
    assert "3135" not in ornn_ids and "3115" not in ornn_ids

    _, yuumi_stage3 = optimize_next_items(
        store, "350", ("3083", "3065", "8010"), 3400.0, ["1015"], [], enemies_heal, limit=6, preferred_profile="TANK"
    )
    assert "4645" in [r.item_id for r in yuumi_stage3]


def test_task_d_smart_picker_gate_requires_gap_for_decisive_top1(tmp_path: Path) -> None:
    _qapp = QApplication.instance() or QApplication([])
    store = _make_audit_store(tmp_path)
    app = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    app.cfg = SimpleNamespace(smart_picker_ai_gate=True)
    app.store = store
    app.sm = SimpleNamespace(
        hero_id="516",
        selected_augments=(),
        active_cards=(),
        manual_profile_override="",
    )
    app._active_hero_id = lambda: "516"
    app._last_smart_gate_eval = {}
    app.SMART_PICKER_GATE_DECISIVE_DELTA = 0.025
    app.SMART_PICKER_GATE_DELTA_GAP = 0.015

    c1 = DetectedCard(0, AugmentInfo("9001", "普通符文甲", "gold", ""), 0.99, (0, 0, 10, 10), "gold")
    c2 = DetectedCard(1, AugmentInfo("9002", "普通符文乙", "gold", ""), 0.99, (20, 0, 30, 10), "gold")

    # Strong close tie: +2.51% vs +2.31% (gap = 0.20% < 0.8%) -> MUST NOT skip AI
    scored_close = [
        (c1, SimpleNamespace(name="普通符文甲", games=500, delta=0.0251, is_below_rarity_par=False, percentile=0.90)),
        (c2, SimpleNamespace(name="普通符文乙", games=500, delta=0.0231, is_below_rarity_par=False, percentile=0.88)),
    ]
    skip_close, _ = app._should_skip_picker_ai_call([c1, c2], scored_cards=scored_close)
    assert skip_close is False
    assert app._last_smart_gate_eval["reason"] == "gap_below_threshold"

    # Clear top1 with decisive margin >= 0.008 (+3.0% vs +1.5%, gap = 1.5%) -> skip AI allowed
    app._last_live = None
    app._last_combo_verdict = None
    app._current_data_band_mode = lambda: "all"
    app._current_my_stats = lambda: {}
    app._current_game_time_s = lambda: 60.0
    scored_clear = [
        (c1, SimpleNamespace(name="普通符文甲", games=500, delta=0.030, is_below_rarity_par=False, percentile=0.95)),
        (c2, SimpleNamespace(name="普通符文乙", games=500, delta=0.015, is_below_rarity_par=False, percentile=0.75)),
    ]
    skip_clear, _ = app._should_skip_picker_ai_call([c1, c2], scored_cards=scored_clear)
    assert skip_clear is True
    assert app._last_smart_gate_eval["reason"] == "decisive_local_winner"


def test_task_e_stitch_same_row_colon_lines() -> None:
    lines = [
        OcrLine("质变：", 100.0, 200.0, 60.0, 24.0, pass_id=1),
        OcrLine("混沌", 168.0, 201.0, 48.0, 24.0, pass_id=1),
        OcrLine("质变：", 450.0, 200.0, 60.0, 24.0, pass_id=1),
        OcrLine("黄金阶", 516.0, 200.0, 68.0, 24.0, pass_id=1),
        OcrLine("升级：", 800.0, 200.0, 60.0, 24.0, pass_id=1),
        OcrLine("花晓之剑", 868.0, 202.0, 90.0, 24.0, pass_id=1),
    ]
    out = stitch_same_row_colon_lines(lines, max_slot_width=240.0)
    texts = [ln.text for ln in out]
    # Originals preserved + stitched compound titles added
    assert "质变：" in texts and "混沌" in texts
    assert "质变：混沌" in texts
    assert "质变：黄金阶" in texts
    assert "升级：花晓之剑" in texts

    # Exceeding max_slot_width must NOT merge across card slots
    tight = stitch_same_row_colon_lines(lines[:2], max_slot_width=90.0)
    assert [ln.text for ln in tight] == ["质变：", "混沌"]
