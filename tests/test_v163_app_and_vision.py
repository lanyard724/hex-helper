"""V1.6.3 client controller, vision state machine, combo round 5/6, and drawer UX tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QLabel

import hex_helper.app as app_mod
from hex_helper.app import GameState, HexHelperController, HexStateMachine
from hex_helper.config import AppConfig
from hex_helper.data.provider import (
    AugmentInfo,
    DatasetDescriptor,
    DestinyData,
    DestinyItemEntry,
    HeroStat,
    ItemStaticInfo,
)
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.scoring.augment_combo import (
    ComboPlan,
    MatchBuildProfile,
    build_combo_plan,
    effective_augment_round,
    evaluate_picker_combos,
)
from hex_helper.scoring.matchup_optimizer import (
    DynamicItemRec,
    FullBuildSwapAnalysis,
    FullBuildSwapCandidate,
    NextBuyPlan,
    build_next_buy_plan,
    optimize_next_items,
)
from hex_helper.ui.augment_combo_overlay import AugmentComboOverlay
from hex_helper.ui.edge_drawer import EdgeBuildDrawer
from hex_helper.vision.augment_icon_matcher import IconMatchResult
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.click_tracker import ClickTracker
from hex_helper.vision.detector import DetectedCard, PickerDetectionResult

BUNDLED_SEED_ROOT = Path(__file__).resolve().parents[1] / "build" / "bundled_seed"
BUNDLED_1623_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "normal"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_card(slot: int, aid: str, name: str, rarity: str = "gold") -> DetectedCard:
    return DetectedCard(
        slot_index=slot,
        augment=AugmentInfo(aid, name, rarity),
        confidence=0.95,
        screen_box=(300 + slot * 420, 260, 520 + slot * 420, 560),
        rarity_hint=rarity,
    )


def _load_bundled_seed_store() -> DataStore:
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    ds_1624 = BUNDLED_SEED_ROOT / "datasets" / "16.24" / "normal"
    if (ds_1624 / "heroes.json").is_file():
        store.load_from_dir(
            DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "bundled_seed", True),
            ds_1624,
        )
    else:
        store.load_from_dir(
            DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "bundled_seed", True),
            BUNDLED_1623_NORMAL,
        )
    return store


def _make_lightweight_ctrl(
    qapp: QApplication,
    store: DataStore,
    *,
    hero_id: str = "136",
    is_dead: bool = False,
    drawer_expanded: bool = False,
    matched_augment_id: str = "1403",
    matched_score: float = 0.91,
) -> tuple[HexHelperController, dict[str, list]]:
    _ = qapp
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.store = store
    ctrl.sm = HexStateMachine(store=store)
    ctrl.sm.current_hero_id = hero_id
    ctrl.sm.state = GameState.IN_GAME
    ctrl.cfg = AppConfig(auto_trigger_coach=False, coach_mode="cloud", data_band_mode="all")
    ctrl.click_tracker = ClickTracker()
    ctrl.transmute_watcher = None

    me = PlayerLiveInfo("me", "英雄", "Hero", "ORDER", is_dead, 8, 2, 1, 3, ())
    e1 = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 2, 1, 3, ("3071",))
    ctrl._last_live = LiveMatchSnapshot(240.0, me, (me,), (e1,), 1400.0)
    ctrl._latest_advice = None
    ctrl._latest_picker_advice = None
    ctrl._latest_request_id = ""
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
    ctrl._overlays_hidden_by_user = False
    ctrl._combo_hidden_by_user = False
    ctrl._cloud_ai_cutoff = False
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
    ctrl._hud_scale = 1.0
    ctrl._picker_coach_debounce_timer = SimpleNamespace(
        isActive=lambda: False, start=lambda *_a: None, stop=lambda: None
    )

    spies: dict[str, list] = {
        "timer_starts": [],
        "recent_offered": [],
        "flash_aug": [],
        "coach_triggers": [],
        "refresh_calls": [],
        "expanded_events": [],
        "overlay_opens": [],
        "timeline": [],
    }
    timer_active = {"val": False}
    drawer_state = {"expanded": drawer_expanded}

    def _start(ms: int = 0) -> None:
        timer_active["val"] = True
        spies["timer_starts"].append(int(ms))

    def _stop() -> None:
        timer_active["val"] = False

    def _set_expanded(val: bool) -> None:
        drawer_state["expanded"] = bool(val)
        spies["expanded_events"].append(bool(val))
        spies["timeline"].append(("set_expanded", bool(val)))

    ctrl._icon_verify_timer = SimpleNamespace(
        isActive=lambda: timer_active["val"], start=_start, stop=_stop
    )
    ctrl._click_timer = SimpleNamespace(isActive=lambda: False, start=lambda: None, stop=lambda: None)
    ctrl.icon_matcher = SimpleNamespace(
        template_count=120,
        verify_picked_augment=lambda *_a, **_kw: IconMatchResult(
            augment_id=matched_augment_id,
            score=matched_score,
            hud_slot_index=2,
        ),
    )

    class _EdgeDrawerStub:
        _coach_pending: bool = False

        @property
        def is_expanded(self) -> bool:
            return drawer_state["expanded"]

        @property
        def _expanded(self) -> bool:
            return drawer_state["expanded"]

        def set_expanded(self, val: bool) -> None:
            _set_expanded(val)

        def set_coach_advice(self, *a, **kw) -> None:
            pass

        def set_pending_transmute(self, *a, **kw) -> None:
            pass

        def flash_new_augment(self, aid: str) -> None:
            spies["flash_aug"].append(aid)

        def set_recent_offered(self, cards, **kw) -> None:
            spies["recent_offered"].append((cards, kw))

        def set_picker_active(self, *a, **kw) -> None:
            pass

        def get_exclude_rect(self) -> None:
            return None

    ctrl.edge_drawer = _EdgeDrawerStub()
    ctrl.augment_overlay = SimpleNamespace(
        isVisible=lambda: False, hide=lambda: None, render_cards=lambda *_a, **_kw: None
    )
    ctrl.combo_overlay = SimpleNamespace(
        mode="normal",
        is_expanded=False,
        isVisible=lambda: False,
        exit_picker_mode=lambda: None,
        enter_picker_mode=lambda *_a, **_kw: None,
        show_overlay=lambda: None,
    )
    ctrl._is_any_coach_online = lambda: False
    ctrl._is_full_locked = lambda: False
    ctrl.trigger_coach_request = lambda trigger: spies["coach_triggers"].append(trigger)
    ctrl._cancel_inflight_picker_coach = lambda: None
    ctrl._save_match_state = lambda: None
    ctrl._push_vision_context = lambda: None
    ctrl._push_recent_unrecorded_augments = lambda: None
    ctrl._mark_overlay_open = lambda name, src: spies["overlay_opens"].append((name, src))
    ctrl._mark_overlay_close = lambda *_a, **_kw: None
    ctrl._cancel_death_coach_defer = lambda *_a, **_kw: None
    ctrl._cancel_augment_remove_coach_defer = lambda *_a, **_kw: None
    ctrl._maybe_auto_switch_first_prismatic = lambda *_a, **_kw: False
    ctrl._capture_picker_slot_refs = lambda *_a, **_kw: None

    def _refresh() -> None:
        spies["refresh_calls"].append(list(ctrl.sm.selected_augments))
        spies["timeline"].append(("refresh_drawer_view", list(ctrl.sm.selected_augments)))
        if ctrl.store.is_loaded:
            thr, recs = optimize_next_items(
                ctrl.store,
                hero_id,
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
                hero_id,
                (),
                1400.0,
                recs,
                threat=thr,
                selected_augments=list(ctrl.sm.selected_augments),
            )

    ctrl._refresh_drawer_view = _refresh
    return ctrl, spies


def test_match00124_reroll_phantom_rollback_reverts_replaced_slot() -> None:
    """P0: Single-slot reroll replacing the falsely-committed slot still triggers phantom rollback."""
    sm = HexStateMachine()
    me = PlayerLiveInfo("me", "奥瑞利安·索尔", "AurelionSol", "ORDER", True, 11, 4, 3, 6, ("3157",))
    e1 = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 11, 5, 4, 5, ())
    sm.on_live_snapshot(LiveMatchSnapshot(480.0, me, (me,), (e1,), 1800.0), "136", now_mono=10.0)

    assert sm.add_selected_augment("3081") is True
    assert sm.add_selected_augment("2131") is True
    sm.committed_plan = ["3157", "3089"]
    sm.locked_next_item = "3157"
    sm.allow_plan_overhaul = False
    sm.plan_overhaul_reason = ""

    # R3 opens with (12317, 3118, 1358) -> reroll flash causes low-conf fake commit of slot 1 (3118)
    offer_v1 = (
        _make_card(0, "12317", "潘朵拉的盒子", "prismatic"),
        _make_card(1, "3118", "奥术公理", "prismatic"),
        _make_card(2, "1358", "弹球", "prismatic"),
    )
    sm.on_picker_result(PickerDetectionResult(True, True, False, offer_v1), clicked_slot=None, now_mono=100.0)
    sm.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=1, now_mono=101.0)
    eff_fake = sm.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=1, now_mono=101.4)
    assert eff_fake.newly_selected_augment == "3118"
    assert sm.selected_augments == ["3081", "2131", "3118"]

    # Simulate plan overhaul side effect triggered by fake commit
    sm.committed_plan = []
    sm.locked_next_item = ""
    sm.allow_plan_overhaul = True
    sm.plan_overhaul_reason = "海克斯变阵：奥术公理"

    # 1.77s later (<= 45s): picker re-appears with slot 1 rerolled 3118 -> 3004 (2 cards still overlap!)
    offer_v2 = (
        _make_card(0, "12317", "潘朵拉的盒子", "prismatic"),
        _make_card(1, "3004", "罪恶快感！", "prismatic"),
        _make_card(2, "1358", "弹球", "prismatic"),
    )
    eff_reopen = sm.on_picker_result(
        PickerDetectionResult(True, True, False, offer_v2), clicked_slot=None, now_mono=103.17
    )
    assert eff_reopen.phantom_rolled_back_id == "3118"
    assert sm.selected_augments == ["3081", "2131"]
    assert sm.committed_plan == ["3157", "3089"]
    assert sm.locked_next_item == "3157"
    assert sm.allow_plan_overhaul is False
    assert sm.plan_overhaul_reason == ""

    # Player actually picks 1358 -> only 1 card added, zero ghost 3118
    sm.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=2, now_mono=106.0)
    eff_real = sm.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=2, now_mono=106.4)
    assert eff_real.newly_selected_augment == "1358"
    assert sm.selected_augments == ["3081", "2131", "1358"]

    # Negative guard: genuinely new round within 45s (< 2 overlapping cards) MUST NOT roll back
    next_round_offer = (
        _make_card(0, "1001", "泰坦的坚决", "gold"),
        _make_card(1, "1002", "老练狙神", "gold"),
        _make_card(2, "1358", "弹球", "prismatic"),
    )
    eff_next = sm.on_picker_result(
        PickerDetectionResult(True, True, False, next_round_offer), clicked_slot=None, now_mono=112.0
    )
    assert eff_next.phantom_rolled_back_id == ""
    assert sm.selected_augments == ["3081", "2131", "1358"]


def test_match00123_stat_anvil_augment_1403_included_in_hud_verify_and_anvil_blocked(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1402/1403/1404 in valid 3-card offers allow HUD verify/recovery; pure Stat Anvil popups remain blocked."""
    store = _load_bundled_seed_store()
    ctrl, spies = _make_lightweight_ctrl(
        qapp, store, hero_id="145", matched_augment_id="1403", matched_score=0.92
    )
    game_rect = WindowRect(0, 0, 1920, 1080, hwnd=1)
    monkeypatch.setattr("hex_helper.app.find_game_window", lambda: game_rect)
    ctrl._is_mocked_vision = False
    ctrl._vision_worker = SimpleNamespace(
        is_running=lambda: True,
        _last_frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8),
        _last_full_tick_mono=1e12,
        _last_game_rect=game_rect,
    )

    # Pre-owned 2 augments (R3 offer with 1403)
    assert ctrl.sm.add_selected_augment("1001") is True
    assert ctrl.sm.add_selected_augment("1002") is True
    cards_1403 = (
        _make_card(0, "2091", "无尽大杀四方"),
        _make_card(1, "1403", "属性叠属性！"),
        _make_card(2, "2096", "小小的额外帮助"),
    )
    ctrl.sm.last_offered_cards = cards_1403

    # Picker closes without click inside cards -> _schedule_delayed_icon_verify MUST include 1403!
    eff_empty = SimpleNamespace(newly_selected_augment="", transmute_started=False)
    ctrl._finalize_picker_close_commit(
        eff=eff_empty,  # type: ignore[arg-type]
        resolved_slot=None,
        pick_conf=0.0,
        pick_source="none",
        res_str="1920x1080",
        now_mono=100.0,
        back_to_back=False,
    )
    assert spies["timer_starts"] == [ctrl.ICON_VERIFY_DELAY_MS]
    assert ctrl._pending_icon_verify_candidates == ("2091", "1403", "2096")
    assert ctrl._pending_icon_verify_slot_hint == 2

    # 850ms later, HUD verify matches 1403 and recovers it cleanly into selected_augments
    ctrl._on_delayed_icon_verify()
    assert ctrl.sm.selected_augments == ["1001", "1002", "1403"]

    # Also verify 1402 and 1404 are accepted in normal 3-card offers
    for aid, nm in (("1402", "属性叠属性叠属性！"), ("1404", "属性！")):
        sm_ok = HexStateMachine()
        me = PlayerLiveInfo("me", "卡莎", "Kaisa", "ORDER", False, 7, 1, 1, 1, ())
        e1 = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 7, 1, 1, 1, ())
        sm_ok.on_live_snapshot(LiveMatchSnapshot(180.0, me, (me,), (e1,), 1200.0), "145", now_mono=10.0)
        three_cards = (_make_card(0, "2091", "无尽大杀四方"), _make_card(1, aid, nm), _make_card(2, "2096", "小小的额外帮助"))
        assert sm_ok._is_stat_anvil_offer(three_cards) is False
        sm_ok.on_picker_result(PickerDetectionResult(True, True, False, three_cards), clicked_slot=None, now_mono=20.0)
        sm_ok.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=1, now_mono=21.0)
        eff_pick = sm_ok.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=1, now_mono=21.4)
        assert eff_pick.newly_selected_augment == aid
        assert sm_ok.selected_augments == [aid]

    # Negative guards: 2-card partial (3081, 1404) & >=2 anvil cards MUST stay blocked from HUD verify and recovery
    ctrl2, spies2 = _make_lightweight_ctrl(
        qapp, store, hero_id="145", matched_augment_id="1404", matched_score=0.95
    )
    partial_anvil = (_make_card(1, "3081", "命运之武器"), _make_card(2, "1404", "属性！"))
    dual_anvil = (
        _make_card(0, "1402", "属性叠属性叠属性！"),
        _make_card(1, "1403", "属性叠属性！"),
        _make_card(2, "2096", "小小的额外帮助"),
    )
    for bad_cards in (partial_anvil, dual_anvil):
        ctrl2.sm.selected_augments.clear()
        ctrl2.sm.last_offered_cards = bad_cards
        ctrl2._schedule_delayed_icon_verify(committed_id="", pick_confidence=0.0)
        assert spies2["timer_starts"] == []
        ctrl2._verify_picked_augment_from_frame(
            np.zeros((1080, 1920, 3), dtype=np.uint8),
            game_rect=game_rect,
            candidate_ids=tuple(c.augment.augment_id for c in bad_cards),
            committed_id="",
            slot_index_hint=0,
        )
        assert ctrl2.sm.selected_augments == []


def test_round4_1403_committed_and_uncommitted_schedule_hud_verify_while_round5_skips(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R4 (pre-pick=3) with 1403 must still schedule HUD verify at slot 3 even after mis-commit; R5 (pre-pick=4) skips."""
    store = _load_bundled_seed_store()
    game_rect = WindowRect(0, 0, 1920, 1080, hwnd=1)
    monkeypatch.setattr("hex_helper.app.find_game_window", lambda: game_rect)
    cards_r4 = (
        _make_card(0, "2091", "无尽大杀四方"),
        _make_card(1, "1403", "属性叠属性！"),
        _make_card(2, "2096", "小小的额外帮助"),
    )

    # 1. R4 non-click mis-commit of 4th augment ("2091") leaves len(selected_augments)==4; target_slot=3 still verifies
    ctrl_r4_comm, spies_r4_comm = _make_lightweight_ctrl(
        qapp, store, hero_id="145", matched_augment_id="1403", matched_score=0.93
    )
    ctrl_r4_comm._is_mocked_vision = False
    ctrl_r4_comm._vision_worker = SimpleNamespace(
        is_running=lambda: True,
        _last_frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8),
        _last_full_tick_mono=1e12,
        _last_game_rect=game_rect,
    )
    ctrl_r4_comm.sm.selected_augments = ["1001", "1002", "1005", "2091"]
    ctrl_r4_comm.sm.last_offered_cards = cards_r4
    assert ctrl_r4_comm.sm._is_stat_anvil_offer(cards_r4, selected_count=3) is False
    ctrl_r4_comm._schedule_delayed_icon_verify(committed_id="2091", pick_confidence=0.65)
    assert spies_r4_comm["timer_starts"] == [ctrl_r4_comm.ICON_VERIFY_DELAY_MS]
    assert ctrl_r4_comm._pending_icon_verify_slot_hint == 3
    assert "1403" in ctrl_r4_comm._pending_icon_verify_candidates
    ctrl_r4_comm._on_delayed_icon_verify()
    assert ctrl_r4_comm.sm.selected_augments == ["1001", "1002", "1005", "1403"]

    # 2. R4 uncommitted (pre-pick=3, committed_id="") also schedules slot 3 verify and recovers 1403
    ctrl_r4_miss, spies_r4_miss = _make_lightweight_ctrl(
        qapp, store, hero_id="145", matched_augment_id="1403", matched_score=0.93
    )
    ctrl_r4_miss._is_mocked_vision = False
    ctrl_r4_miss._vision_worker = SimpleNamespace(
        is_running=lambda: True,
        _last_frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8),
        _last_full_tick_mono=1e12,
        _last_game_rect=game_rect,
    )
    ctrl_r4_miss.sm.selected_augments = ["1001", "1002", "1005"]
    ctrl_r4_miss.sm.last_offered_cards = cards_r4
    ctrl_r4_miss._schedule_delayed_icon_verify(committed_id="", pick_confidence=0.0)
    assert spies_r4_miss["timer_starts"] == [ctrl_r4_miss.ICON_VERIFY_DELAY_MS]
    assert ctrl_r4_miss._pending_icon_verify_slot_hint == 3
    assert "1403" in ctrl_r4_miss._pending_icon_verify_candidates
    ctrl_r4_miss._on_delayed_icon_verify()
    assert ctrl_r4_miss.sm.selected_augments == ["1001", "1002", "1005", "1403"]

    # 3. R5 (pre-pick=4): both uncommitted (len==4) and committed 5th (len==5) MUST skip verify
    ctrl_r5, spies_r5 = _make_lightweight_ctrl(
        qapp, store, hero_id="145", matched_augment_id="1403", matched_score=0.93
    )
    ctrl_r5.sm.last_offered_cards = cards_r4
    assert ctrl_r5.sm._is_stat_anvil_offer(cards_r4, selected_count=4) is True
    for augs_r5, comm_r5 in (
        (["1001", "1002", "1005", "1011"], ""),
        (["1001", "1002", "1005", "1011", "2091"], "2091"),
    ):
        ctrl_r5.sm.selected_augments = list(augs_r5)
        ctrl_r5._schedule_delayed_icon_verify(committed_id=comm_r5, pick_confidence=0.65)
        assert spies_r5["timer_starts"] == []
        assert ctrl_r5._pending_icon_verify_candidates == ()
    # Even direct frame verify when pre-pick==4 & committed_id=="" must not mis-recover 1403 Stat Anvil
    ctrl_r5.sm.selected_augments = ["1001", "1002", "1005", "1011"]
    ctrl_r5._verify_picked_augment_from_frame(
        np.zeros((1080, 1920, 3), dtype=np.uint8),
        game_rect=game_rect,
        candidate_ids=("2091", "1403", "2096"),
        committed_id="",
        slot_index_hint=4,
    )
    assert ctrl_r5.sm.selected_augments == ["1001", "1002", "1005", "1011"]


def test_fifth_and_sixth_augment_slots_skip_hud_verify_and_round_index_reaches_5_and_6(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Slots >= 4 skip 2x2 HUD icon verification; round_index reaches 5/6 while 4-augment UI still shows 4."""
    store = _load_bundled_seed_store()
    ctrl, spies = _make_lightweight_ctrl(qapp, store, hero_id="222")
    cards = (
        _make_card(0, "1001", "泰坦的坚决"),
        _make_card(1, "1002", "老练狙神"),
        _make_card(2, "1005", "喂呜喂呜"),
    )
    ctrl.sm.last_offered_cards = cards

    # 4th card (slot 3) DOES schedule HUD verify with slot_hint == 3
    ctrl.sm.selected_augments = ["1225", "1079", "1115", "1328"]
    ctrl._schedule_delayed_icon_verify(committed_id="1328", pick_confidence=0.7)
    assert spies["timer_starts"] == [ctrl.ICON_VERIFY_DELAY_MS]
    assert ctrl._pending_icon_verify_slot_hint == 3
    spies["timer_starts"].clear()
    ctrl._cancel_pending_icon_verify()

    # 5th/6th card (target_slot in (4, 5)) schedules HUD verify safely while refusing 0..3 fallback
    for augs, committed, expected_slot in (
        (["1225", "1079", "1115", "1328"], "", 4),
        (["1225", "1079", "1115", "1328", "1005"], "1005", 4),
        (["1225", "1079", "1115", "1328", "1005"], "", 5),
        (["1225", "1079", "1115", "1328", "1005", "1001"], "1001", 5),
    ):
        ctrl.sm.selected_augments = list(augs)
        ctrl._schedule_delayed_icon_verify(committed_id=committed, pick_confidence=0.5)
        assert spies["timer_starts"] == [ctrl.ICON_VERIFY_DELAY_MS]
        assert ctrl._pending_icon_verify_slot_hint == expected_slot
        spies["timer_starts"].clear()
        ctrl._cancel_pending_icon_verify()

    # Beyond MAX_AUGMENT_SLOTS (target_slot >= 6) must NOT schedule
    ctrl.sm.selected_augments = ["1225", "1079", "1115", "1328", "1005", "1001"]
    ctrl._schedule_delayed_icon_verify(committed_id="", pick_confidence=0.5)
    assert spies["timer_starts"] == []
    assert ctrl._pending_icon_verify_candidates == ()

    # Combo engine round_index reaches 5 and 6
    assert effective_augment_round(4, my_level=15) == 5
    assert effective_augment_round(5, my_level=18) == 6
    assert effective_augment_round(6, my_level=18) == 6

    plan_4 = build_combo_plan(store, "222", ["1225", "1079", "1115", "1328"], ("3031",))
    assert plan_4.round_index == 5
    assert plan_4.selected_count == 4
    assert plan_4.recommended_targets == ()
    assert plan_4.to_coach_dict()["round_index"] == 5

    plan_5 = build_combo_plan(store, "222", ["1225", "1079", "1115", "1328", "1005"], ("3031",))
    assert plan_5.round_index == 6
    assert plan_5.selected_count == 5
    assert plan_5.recommended_targets == ()

    # Overlay prioritizes plan.selected_count over round_index=5 so 4-augment games still say 4枚
    ov = AugmentComboOverlay()
    ov.set_expanded(True)
    assert ov._resolved_selected_count(plan_4) == 4
    assert ov._is_plan_full(plan_4) is True
    ov.set_plan(plan_4)
    qapp.processEvents()
    assert [lbl.text() for lbl in ov.targets_list_wrap.findChildren(QLabel)] == [
        "✓ 已持有 4 枚海克斯 · 专注出装"
    ]
    ov.set_plan(plan_5)
    qapp.processEvents()
    assert [lbl.text() for lbl in ov.targets_list_wrap.findChildren(QLabel)] == [
        "✓ 已持有 5 枚海克斯 · 专注出装"
    ]
    ov.close()
    qapp.processEvents()

    # Picker evaluation at round 5 & 6 flags unstarted gamble with 第5轮 / 第6轮
    syn_static = StaticAssetsManager(tmp_path)
    syn_store = DataStore(syn_static)
    syn_store._heroes["236"] = HeroStat("236", "卢锡安", "Lucian", 10000, 5000, 0.50, 0.08, 10)
    syn_store._augments["3018"] = AugmentInfo("3018", "大腕", "prismatic")
    verdict_r5 = evaluate_picker_combos(
        syn_store, "236", ["1045", "1030", "1068", "1133"], (), [(0, syn_store.get_augment("3018"))]
    )
    assert verdict_r5.round_index == 5
    assert verdict_r5.cards[0].verdict != "gamble"
    assert "第5轮" in verdict_r5.cards[0].reason
    verdict_r6 = evaluate_picker_combos(
        syn_store, "236", ["1045", "1030", "1068", "1133", "1013"], (), [(0, syn_store.get_augment("3018"))]
    )
    assert verdict_r6.round_index == 6
    assert verdict_r6.cards[0].verdict != "gamble"
    assert "第6轮" in verdict_r6.cards[0].reason


def test_pre_death_warmup_payload_has_zero_gold_drift(qapp: QApplication, tmp_path: Path) -> None:
    """_build_local_engine_top_items_payload always reflects live my_gold (0G drift) on normal & six_complete."""
    _ = qapp
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "1026": ItemStaticInfo("1026", "爆裂魔杖", 850, ("SpellDamage",), {"FlatMagicDamageMod": 45.0}, category="other"),
        "3089": ItemStaticInfo(
            "3089",
            "灭世者的死亡之帽",
            3500,
            ("SpellDamage",),
            {"FlatMagicDamageMod": 130.0},
            components=("1026",),
            category="complete_equipment",
        ),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable", "SpellDamage"), {}, category="consumable"),
    }
    store = DataStore(static)

    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.store = store
    ctrl.sm = SimpleNamespace(locked_next_item="3089", committed_plan=["3089"])

    rec_hat = DynamicItemRec("3089", "灭世者的死亡之帽", 3500, False, 3500, 90.0, 0.55, 5000, ("核心",), ())
    ctrl._last_dyn_recs = [rec_hat]
    # Cached plan computed earlier at gold=403 -> stale hint said "差 447G 买 爆裂魔杖(850G)"
    ctrl._last_next_plan = NextBuyPlan(
        target=rec_hat,
        effective_cost=3500,
        affordable_now=False,
        gold_gap=3097,
        buy_now_hint="差 447G 买 爆裂魔杖(850G)",
        remaining_build_path=("灭世者的死亡之帽",),
        is_full_build=False,
    )

    # Live gold ticked up to 446 -> real gap to 850G Blasting Wand is 850 - 446 = 404G (0G drift!)
    payload = ctrl._build_local_engine_top_items_payload((), 446.0, "AP")
    assert len(payload) == 1
    assert payload[0]["effective_cost"] == 3500
    assert payload[0]["affordable"] is False
    assert "差 404G" in payload[0]["buy_now_hint"]
    assert "447G" not in payload[0]["buy_now_hint"]

    # Also flips affordable_now to True when live gold crosses effective cost even if cached plan said False
    ctrl._last_next_plan = NextBuyPlan(
        target=rec_hat,
        effective_cost=3500,
        affordable_now=False,
        gold_gap=800,
        buy_now_hint="差 800G 直合【灭世者的死亡之帽】",
        remaining_build_path=("灭世者的死亡之帽",),
        is_full_build=False,
    )
    payload_comp = ctrl._build_local_engine_top_items_payload(("1026",), 2700.0, "AP")
    assert payload_comp[0]["effective_cost"] == 2650
    assert payload_comp[0]["affordable"] is True
    assert "直接合成" in payload_comp[0]["buy_now_hint"]

    # six_complete elixir path also uses live gold instead of stale plan.buy_now_hint
    elx_rec = DynamicItemRec("2139", "巫术合剂", 500, False, 500, 99.0, 0.55, 1000, ("满格合剂",), ())
    ctrl._last_next_plan = NextBuyPlan(
        target=elx_rec,
        effective_cost=500,
        affordable_now=False,
        gold_gap=100,
        buy_now_hint="已满六神 · 差 100G 磕【巫术合剂】(500G)",
        remaining_build_path=("巫术合剂",),
        is_full_build=True,
        full_build_mode="six_complete",
    )
    p_elx_wait = ctrl._build_local_engine_top_items_payload((), 430.0, "AP")
    assert p_elx_wait[0]["affordable"] is False
    assert p_elx_wait[0]["buy_now_hint"] == "已满六神 · 差 70G 磕【巫术合剂】(500G)"

    p_elx_buy = ctrl._build_local_engine_top_items_payload((), 520.0, "AP")
    assert p_elx_buy[0]["affordable"] is True
    assert p_elx_buy[0]["buy_now_hint"] == "已满六神 · 优先磕【巫术合剂】(500G)"


def test_six_complete_swap_payload_uses_live_gold_for_affordable(qapp: QApplication, tmp_path: Path) -> None:
    """six_complete swap_entry computes affordable from live my_gold rather than stale sw.affordable_now."""
    _ = qapp
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "3165": ItemStaticInfo(
            "3165",
            "莫雷洛秘典",
            2850,
            ("SpellDamage",),
            {"FlatMagicDamageMod": 75.0},
            category="complete_equipment",
        ),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable", "SpellDamage"), {}, category="consumable"),
    }
    store = DataStore(static)
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.store = store
    ctrl.sm = SimpleNamespace(locked_next_item="", committed_plan=[])
    ctrl._last_dyn_recs = []

    elx_rec = DynamicItemRec("2139", "巫术合剂", 500, True, 0, 85.0, 0.55, 1000, ("满格合剂",), ())
    swap_target = DynamicItemRec("3165", "莫雷洛秘典", 2850, False, 900, 98.0, 0.56, 2000, ("六神换装",), ())

    # Stale sw.affordable_now=False while live gold is 950 >= 900 -> flips to True
    sw_stale_false = FullBuildSwapCandidate(
        sell_item_id="3118",
        sell_item_name="残疫",
        sell_refund=1950,
        buy_item_id="3165",
        buy_item_name="莫雷洛秘典",
        buy_price=2850,
        net_gold_needed=900,
        affordable_now=False,
        gap_type="anti_heal",
        urgency="critical",
        reason="卖【残疫】→换【莫雷洛秘典】：敌方强回复需重伤",
    )
    ctrl._last_next_plan = NextBuyPlan(
        target=swap_target,
        effective_cost=900,
        affordable_now=False,
        gold_gap=200,
        buy_now_hint=sw_stale_false.reason,
        remaining_build_path=(),
        remaining_build_ids=(),
        backup=elx_rec,
        is_full_build=True,
        full_build_mode="six_complete",
        swap_analysis=FullBuildSwapAnalysis(
            is_full_build=True,
            full_build_mode="six_complete",
            recommended_swap=sw_stale_false,
            prefer_elixir=False,
        ),
    )
    payload_aff = ctrl._build_local_engine_top_items_payload((), 950.0, "AP")
    assert payload_aff[0]["item_id"] == "3165"
    assert payload_aff[0]["effective_cost"] == 900
    assert payload_aff[0]["affordable"] is True

    # Stale sw.affordable_now=True while live gold dropped to 600 < 900 -> flips to False
    sw_stale_true = FullBuildSwapCandidate(
        sell_item_id="3118",
        sell_item_name="残疫",
        sell_refund=1950,
        buy_item_id="3165",
        buy_item_name="莫雷洛秘典",
        buy_price=2850,
        net_gold_needed=900,
        affordable_now=True,
        gap_type="anti_heal",
        urgency="critical",
        reason="卖【残疫】→换【莫雷洛秘典】：敌方强回复需重伤",
    )
    ctrl._last_next_plan = NextBuyPlan(
        target=swap_target,
        effective_cost=900,
        affordable_now=True,
        gold_gap=0,
        buy_now_hint=sw_stale_true.reason,
        remaining_build_path=(),
        remaining_build_ids=(),
        backup=elx_rec,
        is_full_build=True,
        full_build_mode="six_complete",
        swap_analysis=FullBuildSwapAnalysis(
            is_full_build=True,
            full_build_mode="six_complete",
            recommended_swap=sw_stale_true,
            prefer_elixir=False,
        ),
    )
    payload_unaff = ctrl._build_local_engine_top_items_payload((), 600.0, "AP")
    assert payload_unaff[0]["item_id"] == "3165"
    assert payload_unaff[0]["effective_cost"] == 900
    assert payload_unaff[0]["affordable"] is False


def test_transformative_augment_expands_drawer_only_when_dead_and_after_refresh(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Picking transformative 1152 expands edge_drawer immediately when dead (after refresh), never when alive."""
    store = _load_bundled_seed_store()
    rect = WindowRect(0, 0, 1920, 1080, hwnd=1)
    monkeypatch.setattr("hex_helper.app.find_game_window", lambda: rect)

    # 1. Dead / fountain state -> main picker close path refreshes THEN expands drawer
    ctrl_dead, spies_dead = _make_lightweight_ctrl(
        qapp, store, hero_id="20", is_dead=True, drawer_expanded=False
    )
    cards_1152 = (
        _make_card(0, "1001", "泰坦的坚决"),
        _make_card(1, "1152", "钢化你心"),
        _make_card(2, "1002", "老练狙神"),
    )
    ctrl_dead.sm.state = GameState.AUGMENT_PICKING
    ctrl_dead.sm.active_cards = cards_1152
    ctrl_dead.sm.last_offered_cards = cards_1152
    ctrl_dead.sm._picker_closed_since = 100.0
    ctrl_dead._frozen_pick_slot = 1
    ctrl_dead._frozen_pick_source = "click"
    ctrl_dead._frozen_pick_confidence = 1.0

    ctrl_dead._apply_vision_frame_results(
        res=PickerDetectionResult(False, False, False, (), cards_seen_on_frame=False),
        game_rect=rect,
        now_mono=101.0,
        force=False,
        capture_ms=1.0,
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
        t_main0=101.0,
        from_worker=False,
    )
    assert ctrl_dead.sm.selected_augments == ["1152"]
    assert ctrl_dead.edge_drawer.is_expanded is True
    assert ("edge_drawer", "auto_transformative_dead_expand") in spies_dead["overlay_opens"]
    assert spies_dead["timeline"] == [
        ("refresh_drawer_view", ["1152"]),
        ("set_expanded", True),
    ]

    # 2. Alive in lane -> picking 1152 MUST NOT auto-expand drawer
    ctrl_alive, spies_alive = _make_lightweight_ctrl(
        qapp, store, hero_id="20", is_dead=False, drawer_expanded=False
    )
    ctrl_alive.sm.state = GameState.AUGMENT_PICKING
    ctrl_alive.sm.active_cards = cards_1152
    ctrl_alive.sm.last_offered_cards = cards_1152
    ctrl_alive.sm._picker_closed_since = 200.0
    ctrl_alive._frozen_pick_slot = 1
    ctrl_alive._frozen_pick_source = "click"
    ctrl_alive._frozen_pick_confidence = 1.0
    ctrl_alive._apply_vision_frame_results(
        res=PickerDetectionResult(False, False, False, (), cards_seen_on_frame=False),
        game_rect=rect,
        now_mono=201.0,
        force=False,
        capture_ms=1.0,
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
        t_main0=201.0,
        from_worker=False,
    )
    assert ctrl_alive.sm.selected_augments == ["1152"]
    assert ctrl_alive.edge_drawer.is_expanded is False
    assert spies_alive["expanded_events"] == []

    # 3. Negative guards while dead: non-transformative, transmute, hidden, locked, already expanded
    ctrl_guard, spies_guard = _make_lightweight_ctrl(
        qapp, store, hero_id="20", is_dead=True, drawer_expanded=False
    )
    ctrl_guard._maybe_expand_drawer_after_transformative_pick("")
    ctrl_guard._maybe_expand_drawer_after_transformative_pick("1238")  # transmute
    ctrl_guard._maybe_expand_drawer_after_transformative_pick("1022")  # non-transformative
    ctrl_guard._overlays_hidden_by_user = True
    ctrl_guard._maybe_expand_drawer_after_transformative_pick("1152")
    ctrl_guard._overlays_hidden_by_user = False
    ctrl_guard._is_full_locked = lambda: True
    ctrl_guard._maybe_expand_drawer_after_transformative_pick("1152")
    assert ctrl_guard.edge_drawer.is_expanded is False
    assert spies_guard["expanded_events"] == []

    # 4. HUD icon verify recovery & correction paths also expand when dead + 1152
    ctrl_hud, spies_hud = _make_lightweight_ctrl(
        qapp,
        store,
        hero_id="20",
        is_dead=True,
        drawer_expanded=False,
        matched_augment_id="1152",
        matched_score=0.93,
    )
    ctrl_hud.sm.last_offered_cards = cards_1152
    ctrl_hud._verify_picked_augment_from_frame(
        np.zeros((1080, 1920, 3), dtype=np.uint8),
        game_rect=rect,
        candidate_ids=("1001", "1152", "1002"),
        committed_id="",
        slot_index_hint=0,
    )
    assert ctrl_hud.sm.selected_augments == ["1152"]
    assert ctrl_hud.edge_drawer.is_expanded is True
    assert spies_hud["timeline"][-2:] == [
        ("refresh_drawer_view", ["1152"]),
        ("set_expanded", True),
    ]

    # 5. HUD icon correction path (mis-committed 1001 -> corrected to 1152) also expands when dead
    ctrl_corr, spies_corr = _make_lightweight_ctrl(
        qapp,
        store,
        hero_id="20",
        is_dead=True,
        drawer_expanded=False,
        matched_augment_id="1152",
        matched_score=0.94,
    )
    ctrl_corr.sm.selected_augments = ["1001"]
    ctrl_corr.sm.last_offered_cards = cards_1152
    ctrl_corr._verify_picked_augment_from_frame(
        np.zeros((1080, 1920, 3), dtype=np.uint8),
        game_rect=rect,
        candidate_ids=("1001", "1152", "1002"),
        committed_id="1001",
        slot_index_hint=0,
    )
    assert ctrl_corr.sm.selected_augments == ["1152"]
    assert ctrl_corr.edge_drawer.is_expanded is True
    assert spies_corr["timeline"][-2:] == [
        ("refresh_drawer_view", ["1152"]),
        ("set_expanded", True),
    ]

    # 6. Back-to-back Round A -> Round B close path expands when dead after Round A transformative pick
    ctrl_b2b, spies_b2b = _make_lightweight_ctrl(
        qapp, store, hero_id="20", is_dead=True, drawer_expanded=False
    )
    ctrl_b2b.sm.state = GameState.AUGMENT_PICKING
    ctrl_b2b.sm.active_cards = cards_1152
    ctrl_b2b.sm.last_offered_cards = cards_1152
    ctrl_b2b._frozen_pick_slot = 1
    ctrl_b2b._frozen_pick_source = "click"
    ctrl_b2b._frozen_pick_confidence = 1.0
    cards_round_b = (
        _make_card(0, "1005", "喂呜喂呜"),
        _make_card(1, "1022", "灵巧"),
        _make_card(2, "1030", "尤里卡"),
    )
    ctrl_b2b._apply_vision_frame_results(
        res=PickerDetectionResult(True, True, False, cards_round_b, cards_seen_on_frame=True),
        game_rect=rect,
        now_mono=301.0,
        force=False,
        capture_ms=1.0,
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
        t_main0=301.0,
        from_worker=False,
    )
    assert ctrl_b2b.sm.selected_augments == ["1152"]
    assert ("edge_drawer", "auto_transformative_dead_expand") in spies_b2b["overlay_opens"]
    assert ("refresh_drawer_view", ["1152"]) in spies_b2b["timeline"]
    assert ("set_expanded", True) in spies_b2b["timeline"]


def test_app_has_no_stale_2623_strings_and_drawer_hides_destiny_card_after_first_complete_item(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Verify 26.23 strings removed from app.py and EdgeBuildDrawer hides destiny_card once >=1 legendary item owned."""
    app_src = Path(app_mod.__file__).read_text(encoding="utf-8")
    assert "26.23" not in app_src

    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"{}")
    static.items = {
        "1052": ItemStaticInfo("1052", "增幅典籍", 400, ("SpellDamage",), {"FlatMagicDamageMod": 20.0}, category="other"),
        "3153": ItemStaticInfo(
            "3153", "破败王者之刃", 3200, ("Damage",), {"FlatPhysicalDamageMod": 40.0}, category="complete_equipment"
        ),
        "2510": ItemStaticInfo(
            "2510", "黄昏与黎明", 3100, ("SpellDamage",), {"FlatMagicDamageMod": 60.0}, category="complete_equipment"
        ),
    }
    store = DataStore(static)
    store._heroes["145"] = HeroStat("145", "卡莎", "Kaisa", 100000, 50000, 0.50, 0.05, 50)
    store._augments["3081"] = AugmentInfo("3081", "命运之武器", "gold")
    store._destiny["145"] = DestinyData(
        baseline_games=100000,
        baseline_wins=50000,
        items=(
            DestinyItemEntry("3153", "破败王者之刃", 2500, 1400, False, 50000, 25000, "AD"),
            DestinyItemEntry("2510", "黄昏与黎明", 1500, 825, False, 50000, 25000, "AP"),
        ),
    )

    drawer = EdgeBuildDrawer()
    drawer.set_expanded(True)
    drawer.show()
    qapp.processEvents()

    rec = DynamicItemRec("3153", "破败王者之刃", 3200, True, 0, 9.5, 0.56, 2500, ("命运绑定",), ())
    plan = NextBuyPlan(rec, 3200, True, 0, "直出破败王者之刃", ("破败王者之刃",), ("3153",))

    # 0 complete items (empty or component only) -> destiny_card is visible and _destiny_has_content is True
    drawer.refresh_match_view(store, "145", ["3081"], ("1052",), 3200.0, None, [rec], next_plan=plan)
    qapp.processEvents()
    assert drawer._destiny_has_content is True
    assert drawer.destiny_card.isHidden() is False

    # >= 1 complete legendary item owned -> destiny_card hides and _destiny_has_content resets to False
    drawer.refresh_match_view(store, "145", ["3081"], ("3153",), 1200.0, None, [rec], next_plan=plan)
    qapp.processEvents()
    assert drawer._destiny_has_content is False
    assert drawer.destiny_card.isHidden() is True

    drawer.close()
    qapp.processEvents()
