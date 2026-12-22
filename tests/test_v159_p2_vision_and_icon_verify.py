"""Regression tests for v1.5.9 P2 worker fast-vanish 2-frame debounce and icon verification."""

from __future__ import annotations

from pathlib import Path
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from hex_helper.app import GameState, HexHelperController, HexStateMachine
from hex_helper.config import AppConfig
from hex_helper.data.provider import AugmentInfo, DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.scoring.matchup_optimizer import build_next_buy_plan, optimize_next_items
from hex_helper.vision.augment_icon_matcher import IconMatchResult
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.click_tracker import ClickTracker
from hex_helper.vision.detector import DetectedCard, PickerDetectionResult
from hex_helper.vision.worker import HexVisionWorker, VisionTickContext

BUNDLED_SEED_ROOT = Path(__file__).resolve().parents[1] / "build" / "bundled_seed"
BUNDLED_1623_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "normal"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _load_bundled_1623_store() -> DataStore:
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.23",
            mode="normal",
            mode_label="常规",
            path="patches/16.23/normal",
            snapshot_at="bundled_seed",
            bands=True,
        ),
        BUNDLED_1623_NORMAL,
    )
    return store


def _make_cards() -> tuple[DetectedCard, ...]:
    augs = [
        AugmentInfo("3058", "嗡嗡怪兽", "gold"),
        AugmentInfo("3081", "命运之武器", "gold"),
        AugmentInfo("3131", "屹立不倒", "gold"),
    ]
    return tuple(
        DetectedCard(
            slot_index=i,
            augment=augs[i],
            confidence=0.95,
            screen_box=(20 + i * 110, 20, 100 + i * 110, 60),
            rarity_hint="gold",
        )
        for i in range(3)
    )


def _make_worker_with_captures(captures: list[SimpleNamespace]) -> HexVisionWorker:
    queue = list(captures)

    class _SequenceCapturer:
        backend = "mss"

        def grab(self, region=None):
            if not queue:
                raise AssertionError("Unexpected extra capturer.grab() call")
            return queue.pop(0)

    ref_frame = np.full((120, 400, 3), 30, dtype=np.uint8)
    rect = WindowRect(left=0, top=0, width=400, height=120, hwnd=1)
    worker = HexVisionWorker(capturer=_SequenceCapturer(), clock_fn=lambda: 42.0)  # type: ignore[arg-type]
    worker._last_game_rect = rect
    worker._capture_picker_slot_refs(ref_frame, rect, _make_cards())
    return worker


def _ok_frame(val: int) -> SimpleNamespace:
    return SimpleNamespace(
        is_black=False,
        frame_bgr=np.full((60, 360, 3), val, dtype=np.uint8),
        backend="mss",
    )


def _single_slot_reroll_frame(slot_index: int = 1, changed_val: int = 210, base_val: int = 30) -> SimpleNamespace:
    frame = np.full((60, 360, 3), base_val, dtype=np.uint8)
    # _capture_picker_slot_refs uses bl=12, bt=14 for these card boxes; slot_i x in [110*i, 110*i+96)
    x0 = slot_index * 110
    frame[0:52, x0 : x0 + 96] = changed_val
    return SimpleNamespace(is_black=False, frame_bgr=frame, backend="mss")


def test_fast_vanish_debounce_ignores_single_frame_spike_and_recovers() -> None:
    ctx = VisionTickContext(vision_gen=11, game_state="AUGMENT_PICKING")
    worker = _make_worker_with_captures(
        [
            _ok_frame(210),  # Frame 1: >=2 slots diff >= 22.0
            _ok_frame(35),   # Frame 2: recovers (diff = 5.0 < 10.0)
            _ok_frame(210),  # Frame 3: single-frame spike again -> must NOT emit
        ]
    )

    assert worker._run_fast_vanish_check(ctx, 42.50) is None
    assert worker._vanish_emitted is False
    assert worker._vanish_confirm_streak == 1

    assert worker._run_fast_vanish_check(ctx, 42.56) is None
    assert worker._vanish_emitted is False
    assert worker._vanish_confirm_streak == 0

    assert worker._run_fast_vanish_check(ctx, 42.62) is None
    assert worker._vanish_emitted is False
    assert worker._vanish_confirm_streak == 1


def test_fast_vanish_debounce_emits_after_two_consecutive_frames_and_locks() -> None:
    ctx = VisionTickContext(vision_gen=12, game_state="AUGMENT_PICKING")
    worker = _make_worker_with_captures(
        [
            _ok_frame(210),  # Frame 1
            _ok_frame(210),  # Frame 2 -> triggers vanish
            _ok_frame(210),  # Frame 3 -> already emitted, must return None
        ]
    )

    assert worker._run_fast_vanish_check(ctx, 42.50) is None
    assert worker._vanish_emitted is False

    out = worker._run_fast_vanish_check(ctx, 42.56)
    assert out is not None
    assert out.fast_vanish_only is True
    assert out.fast_vanish_mono == 42.56
    assert out.vision_gen == 12
    assert len(out.fast_vanish_diffs) == 3
    assert all(d >= 22.0 for d in out.fast_vanish_diffs.values())
    assert worker._vanish_emitted is True

    assert worker._run_fast_vanish_check(ctx, 42.62) is None


def test_fast_reroll_emits_immediately_and_resets_vanish_streak() -> None:
    ctx = VisionTickContext(vision_gen=13, game_state="AUGMENT_PICKING")
    worker = _make_worker_with_captures(
        [
            _ok_frame(210),                 # Frame 1: streak -> 1
            _single_slot_reroll_frame(1),   # Frame 2: single-slot reroll -> emit immediately & reset streak
        ]
    )

    assert worker._run_fast_vanish_check(ctx, 42.50) is None
    assert worker._vanish_confirm_streak == 1

    out = worker._run_fast_vanish_check(ctx, 42.56)
    assert out is not None
    assert out.fast_reroll_slot == 1
    assert out.fast_vanish_only is True
    assert out.fast_vanish_mono is None
    assert worker._vanish_emitted is False
    assert worker._vanish_confirm_streak == 0


@pytest.mark.parametrize(
    "bad_capture",
    [
        SimpleNamespace(is_black=True, frame_bgr=np.zeros((60, 360, 3), dtype=np.uint8), backend="mss"),
        SimpleNamespace(is_black=False, frame_bgr=None, backend="mss"),
    ],
)
def test_fast_vanish_black_or_empty_frame_resets_confirm_streak(bad_capture: SimpleNamespace) -> None:
    ctx = VisionTickContext(vision_gen=14, game_state="AUGMENT_PICKING")
    worker = _make_worker_with_captures(
        [
            _ok_frame(210),  # Frame 1: streak -> 1
            bad_capture,     # Frame 2: black/None -> resets streak to 0
            _ok_frame(210),  # Frame 3: single frame after reset must NOT emit
        ]
    )

    assert worker._run_fast_vanish_check(ctx, 42.50) is None
    assert worker._vanish_confirm_streak == 1

    assert worker._run_fast_vanish_check(ctx, 42.56) is None
    assert worker._vanish_confirm_streak == 0
    assert worker._vanish_emitted is False

    assert worker._run_fast_vanish_check(ctx, 42.62) is None
    assert worker._vanish_confirm_streak == 1
    assert worker._vanish_emitted is False


def _make_icon_verify_ctrl(
    qapp: QApplication,
    store: DataStore,
    *,
    matched_augment_id: str = "1152",
    matched_score: float = 0.91,
) -> tuple[HexHelperController, dict[str, list]]:
    _ = qapp
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.store = store
    ctrl.sm = HexStateMachine()
    ctrl.sm.current_hero_id = "89"
    ctrl.sm.state = GameState.IN_GAME
    ctrl.cfg = AppConfig(auto_trigger_coach=True, coach_mode="cloud", data_band_mode="all")
    ctrl.click_tracker = ClickTracker()
    ctrl.transmute_watcher = None
    ctrl._last_live = None
    ctrl._latest_advice = object()
    ctrl._latest_picker_advice = None
    ctrl._latest_request_id = "req-init"
    ctrl._latest_opening_req_id = ""
    ctrl._latest_picker_req_id = ""
    ctrl._latest_midgame_req_id = ""
    ctrl._coach_request_dispatched_mono = {}
    ctrl._coach_invalidation_mono = 0.0
    ctrl._frozen_pick_slot = None
    ctrl._frozen_pick_source = ""
    ctrl._frozen_pick_confidence = 0.0
    ctrl._visual_vanish_mono = None
    ctrl._last_fast_vanish_diffs = {}
    ctrl._last_rerolled_slot = None
    ctrl._last_reroll_mono = 0.0
    ctrl._last_cards_seen_mono = 0.0
    ctrl._picker_slot_refs = {}
    ctrl._picker_ref_band_bbox = None
    ctrl._devlab_active = False
    ctrl._overlays_hidden_by_user = True
    ctrl._pending_icon_verify_candidates = ()
    ctrl._pending_icon_verify_committed_id = ""
    ctrl._pending_icon_verify_slot_hint = None
    ctrl._last_drawer_refresh_sig = None
    ctrl._last_dyn_recs = []
    ctrl._last_next_plan = None
    ctrl._aug_source_by_id = {}
    ctrl._last_offer_rec_snapshot = None
    ctrl._last_offer_emitted_sig = None
    ctrl._pending_reroll_prev_offer = None
    ctrl._pending_reroll_slots = None
    ctrl._active_picker_coach_req_id = ""
    ctrl._active_picker_coach_arrived = False
    ctrl._active_picker_coach_aug_advice = ""
    ctrl._last_picker_partial_open = False
    ctrl._last_picker_expected_slots = 0
    ctrl._death_defer_superseded_by_picker = False
    ctrl._pre_picker_drawer_expanded = None
    ctrl._picker_opened_mono = 0.0
    ctrl._click_max_gap_ms_in_picker = 0.0
    ctrl._picker_coach_debounce_timer = SimpleNamespace(isActive=lambda: False, start=lambda *_a: None, stop=lambda: None)

    spies: dict[str, list] = {
        "timer_starts": [],
        "recent_offered": [],
        "flash_aug": [],
        "coach_triggers": [],
        "refresh_calls": [],
        "cancel_picker": [],
        "save_calls": [],
    }

    timer_active = {"val": False}

    def _start(ms: int = 0) -> None:
        timer_active["val"] = True
        spies["timer_starts"].append(int(ms))

    def _stop() -> None:
        timer_active["val"] = False

    ctrl._icon_verify_timer = SimpleNamespace(
        isActive=lambda: timer_active["val"],
        start=_start,
        stop=_stop,
    )
    ctrl._click_timer = SimpleNamespace(isActive=lambda: False, start=lambda: None, stop=lambda: None)
    ctrl.icon_matcher = SimpleNamespace(
        template_count=120,
        verify_picked_augment=lambda *_a, **_kw: IconMatchResult(
            augment_id=matched_augment_id,
            score=matched_score,
            hud_slot_index=0,
        ),
    )
    ctrl.edge_drawer = SimpleNamespace(
        set_coach_advice=lambda *_a, **_kw: None,
        set_pending_transmute=lambda *_a, **_kw: None,
        flash_new_augment=lambda aid: spies["flash_aug"].append(aid),
        set_recent_offered=lambda cards, **kw: spies["recent_offered"].append((cards, kw)),
        set_picker_active=lambda *_a, **_kw: None,
    )
    ctrl.augment_overlay = SimpleNamespace(isVisible=lambda: False, hide=lambda: None)
    ctrl.combo_overlay = SimpleNamespace(mode="normal", exit_picker_mode=lambda: None)
    ctrl._is_any_coach_online = lambda: True
    ctrl._is_full_locked = lambda: False
    ctrl.trigger_coach_request = lambda trigger: spies["coach_triggers"].append(trigger)
    ctrl._cancel_inflight_picker_coach = lambda: spies["cancel_picker"].append(True)
    ctrl._save_match_state = lambda: spies["save_calls"].append(True)
    ctrl._push_vision_context = lambda: None
    ctrl._push_recent_unrecorded_augments = lambda: None
    ctrl._mark_overlay_close = lambda *_a, **_kw: None
    ctrl._cancel_death_coach_defer = lambda *_a, **_kw: None
    ctrl._cancel_augment_remove_coach_defer = lambda *_a, **_kw: None
    ctrl._maybe_auto_switch_first_prismatic = lambda *_a, **_kw: False
    ctrl._capture_picker_slot_refs = lambda *_a, **_kw: None

    def _refresh() -> None:
        spies["refresh_calls"].append(list(ctrl.sm.selected_augments))
        thr, recs = optimize_next_items(
            ctrl.store,
            "89",
            (),
            1400.0,
            list(ctrl.sm.selected_augments),
            (),
            (),
            limit=4,
        )
        ctrl._last_dyn_recs = recs
        ctrl._last_next_plan = build_next_buy_plan(
            ctrl.store,
            "89",
            (),
            1400.0,
            recs,
            threat=thr,
            selected_augments=list(ctrl.sm.selected_augments),
        )

    ctrl._refresh_drawer_view = _refresh
    return ctrl, spies


def _make_match00087_cards(store: DataStore) -> tuple[DetectedCard, ...]:
    offered = []
    for idx, aid in enumerate(("1353", "1044", "1152")):
        aug = store.get_augment(aid)
        assert aug is not None, f"Missing augment {aid} in bundled_seed"
        offered.append(
            DetectedCard(
                slot_index=idx,
                augment=aug,
                confidence=0.96,
                screen_box=(300 + idx * 420, 260, 520 + idx * 420, 560),
                rarity_hint=aug.rarity,
            )
        )
    return tuple(offered)


def test_match00087_r1_cursor_dwell_high_conf_schedules_icon_verify_and_corrects_1353_to_1152(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _load_bundled_1623_store()
    ctrl, spies = _make_icon_verify_ctrl(qapp, store, matched_augment_id="1152", matched_score=0.92)
    cards = _make_match00087_cards(store)
    game_rect = WindowRect(0, 0, 1920, 1080, hwnd=1)
    monkeypatch.setattr("hex_helper.app.find_game_window", lambda: game_rect)
    ctrl._is_mocked_vision = False
    ctrl._vision_worker = SimpleNamespace(
        is_running=lambda: True,
        _last_frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8),
        _last_full_tick_mono=time.monotonic(),
        _last_game_rect=game_rect,
    )

    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = cards
    ctrl.sm.last_offered_cards = cards
    ctrl.sm._picker_closed_since = 100.0

    eff = ctrl.sm.on_picker_result(
        PickerDetectionResult(picker_visible=False, stable=True, rerolled=False, cards=()),
        clicked_slot=0,
        now_mono=100.6,
    )
    assert eff.newly_selected_augment == "1353"
    assert ctrl.sm.selected_augments == ["1353"]
    assert ctrl.sm.state == GameState.IN_GAME

    ctrl._finalize_picker_close_commit(
        eff=eff,
        resolved_slot=0,
        pick_conf=1.00,
        pick_source="cursor_dwell",
        res_str="1920x1080",
        now_mono=100.6,
        back_to_back=False,
    )

    # All non-click commits must unconditionally schedule 850ms HUD icon verification
    assert spies["timer_starts"] == [ctrl.ICON_VERIFY_DELAY_MS]
    assert ctrl._pending_icon_verify_committed_id == "1353"
    assert ctrl._pending_icon_verify_candidates == ("1353", "1044", "1152")
    assert spies["recent_offered"][-1][1]["confidence"] == pytest.approx(1.00)

    # 850ms later, timer fires _on_delayed_icon_verify() -> reuses recent worker frame,
    # clears pending state, replaces 1353 in-place with 1152, rolls back plan to 3084, notifies coach.
    ctrl._on_delayed_icon_verify()

    assert ctrl._pending_icon_verify_candidates == ()
    assert ctrl._pending_icon_verify_committed_id == ""
    assert ctrl._pending_icon_verify_slot_hint is None
    assert ctrl.sm.selected_augments == ["1152"]
    assert "钢化你心" in ctrl.sm.plan_overhaul_reason
    assert ctrl._last_dyn_recs[0].item_id == "3084"
    assert ctrl._last_next_plan is not None
    assert ctrl._last_next_plan.remaining_build_ids[0] == "3084"
    assert spies["coach_triggers"] == ["augment_selected"]


def test_cursor_dwell_high_conf_confirm_same_id_no_redundant_recompute(qapp: QApplication) -> None:
    store = _load_bundled_1623_store()
    ctrl, spies = _make_icon_verify_ctrl(qapp, store, matched_augment_id="1152", matched_score=0.95)
    cards = _make_match00087_cards(store)

    ctrl.sm.last_offered_cards = cards
    ctrl.sm.selected_augments = ["1152"]

    eff = SimpleNamespace(newly_selected_augment="1152", transmute_started=False)
    ctrl._finalize_picker_close_commit(
        eff=eff,  # type: ignore[arg-type]
        resolved_slot=2,
        pick_conf=0.98,
        pick_source="cursor_dwell",
        res_str="1920x1080",
        now_mono=120.0,
        back_to_back=False,
    )

    assert spies["timer_starts"] == [ctrl.ICON_VERIFY_DELAY_MS]

    # Simulate drawer plan computed for newly committed 1152 before 850ms icon verify fires
    ctrl.sm.committed_plan = ["3084", "3748"]
    ctrl.sm.locked_next_item = "3084"

    hit = ctrl._verify_picked_augment_from_frame(
        np.zeros((1080, 1920, 3), dtype=np.uint8),
        game_rect=WindowRect(0, 0, 1920, 1080, hwnd=1),
        candidate_ids=ctrl._pending_icon_verify_candidates,
        committed_id=ctrl._pending_icon_verify_committed_id,
        slot_index_hint=ctrl._pending_icon_verify_slot_hint,
    )

    assert hit is not None and hit.augment_id == "1152"
    assert ctrl.sm.selected_augments == ["1152"]
    assert ctrl.sm.committed_plan == ["3084", "3748"]
    assert ctrl.sm.locked_next_item == "3084"
    assert spies["refresh_calls"] == []
    assert spies["coach_triggers"] == []


def test_true_click_high_conf_skips_delayed_icon_verify(qapp: QApplication) -> None:
    store = _load_bundled_1623_store()
    ctrl, spies = _make_icon_verify_ctrl(qapp, store)
    cards = _make_match00087_cards(store)

    ctrl.sm.last_offered_cards = cards
    ctrl.sm.selected_augments = ["1152"]
    eff = SimpleNamespace(newly_selected_augment="1152", transmute_started=False)

    ctrl._finalize_picker_close_commit(
        eff=eff,  # type: ignore[arg-type]
        resolved_slot=2,
        pick_conf=1.00,
        pick_source="click",
        res_str="1920x1080",
        now_mono=130.0,
        back_to_back=False,
    )

    assert spies["timer_starts"] == []
    assert ctrl._pending_icon_verify_candidates == ()


def test_stale_post_vanish_frame_window_tightened_to_120ms(qapp: QApplication) -> None:
    store = _load_bundled_1623_store()
    ctrl, _spies = _make_icon_verify_ctrl(qapp, store)
    cards = _make_match00087_cards(store)

    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = cards
    ctrl._visual_vanish_mono = 100.0
    ctrl._frozen_pick_slot = 0
    ctrl._frozen_pick_source = "cursor_dwell"
    ctrl._frozen_pick_confidence = 1.0

    # 0.08s after vanish (<= 0.12s): still treated as stale in-flight frame
    ctrl._apply_vision_frame_results(
        res=PickerDetectionResult(picker_visible=True, stable=True, rerolled=False, cards=cards, cards_seen_on_frame=True),
        game_rect=WindowRect(0, 0, 1920, 1080, hwnd=1),
        now_mono=100.09,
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
        t_main0=100.08,
        from_worker=True,
        frame_capture_mono=100.08,
    )
    assert ctrl._visual_vanish_mono == pytest.approx(100.0)
    assert ctrl._frozen_pick_slot == 0

    # 0.18s after vanish (> 0.12s): false vanish must be cleared instead of eaten by 0.25s stale window
    ctrl._apply_vision_frame_results(
        res=PickerDetectionResult(picker_visible=True, stable=True, rerolled=False, cards=cards, cards_seen_on_frame=True),
        game_rect=WindowRect(0, 0, 1920, 1080, hwnd=1),
        now_mono=100.19,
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
        t_main0=100.18,
        from_worker=True,
        frame_capture_mono=100.18,
    )
    assert ctrl._visual_vanish_mono is None
    assert ctrl._frozen_pick_slot is None
    assert ctrl._frozen_pick_source == ""
    assert ctrl._frozen_pick_confidence == 0.0


def test_full_tick_steady_visible_cards_resets_vanish_confirm_streak() -> None:
    cards = _make_cards()
    rect = WindowRect(left=0, top=0, width=400, height=120, hwnd=1)
    ref_frame = np.full((120, 400, 3), 30, dtype=np.uint8)
    queue = [
        _ok_frame(210),  # 1) Fast vanish frame #1 -> streak = 1
        SimpleNamespace(is_black=False, frame_bgr=ref_frame.copy(), backend="mss"),  # 2) Full tick frame
    ]

    class _SeqCapturer:
        backend = "mss"
        consecutive_black_frames = 0

        def grab(self, region=None):
            return queue.pop(0)

    steady_detector = SimpleNamespace(
        process_frame=lambda *_a, **_kw: PickerDetectionResult(
            picker_visible=True,
            stable=True,
            rerolled=False,
            cards=cards,
            cards_seen_on_frame=True,
        )
    )
    worker = HexVisionWorker(
        capturer=_SeqCapturer(),  # type: ignore[arg-type]
        ocr_engine=SimpleNamespace(),  # type: ignore[arg-type]
        detector=steady_detector,  # type: ignore[arg-type]
        find_window_fn=lambda: rect,
        is_foreground_fn=lambda _hwnd: True,
        get_cursor_pos_fn=lambda: None,
        clock_fn=lambda: 42.55,
    )
    worker._last_game_rect = rect
    worker._capture_picker_slot_refs(ref_frame, rect, cards)

    ctx = VisionTickContext(vision_gen=15, game_state="AUGMENT_PICKING")
    assert worker._run_fast_vanish_check(ctx, 42.50) is None
    assert worker._vanish_confirm_streak == 1

    out = worker._execute_full_tick(ctx, force=False, plan_b_force=False)
    assert out is not None
    assert out.picker_result is not None and out.picker_result.picker_visible is True
    assert worker._vanish_confirm_streak == 0
