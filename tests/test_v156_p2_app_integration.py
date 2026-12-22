"""v1.5.6 Phase 2 (`P2-2` + `P2-4` + `P2-5`) integration tests for ``hex_helper.app``."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

import hex_helper.app as app_mod
from hex_helper.app import GameState, HexHelperController, HexStateMachine
from hex_helper.bridge.protocol import CoachAdviceItem, CoachAdvicePayload, CoachRequestPayload
from hex_helper.config import AppConfig
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import (
    AugmentInfo,
    DataStore,
    DatasetDescriptor,
    HeroAugmentStat,
    HeroStat,
    ItemRecStat,
    ItemStaticInfo,
)
from hex_helper.vision.click_tracker import ClickTracker
from hex_helper.vision.detector import DetectedCard, PickerDetectionResult, WindowRect


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _build_test_store(tmp_path: Path, *, mode: str = "normal") -> DataStore:
    assets = StaticAssetsManager(tmp_path / "assets")
    store = DataStore(assets)
    store.descriptor = DatasetDescriptor(
        patch="16.24",
        mode=mode,
        mode_label="常规" if mode == "normal" else "首棱彩",
        path=str(tmp_path),
        snapshot_at="2026-12-01T00:00:00Z",
        bands=False,
    )
    store._active_mode = mode

    heroes = {
        "103": HeroStat("103", "九尾妖狐", "阿狸", 50000, 25000, 0.50, 0.08, 12),
        "22": HeroStat("22", "寒冰射手", "艾希", 50000, 25000, 0.50, 0.09, 10),
        "115": HeroStat("115", "爆破鬼才", "吉格斯", 50000, 25000, 0.50, 0.07, 15),
    }
    store._heroes = heroes
    store._hero_name_index = {
        "九尾妖狐": "103",
        "阿狸": "103",
        "ahri": "103",
        "寒冰射手": "22",
        "艾希": "22",
        "ashe": "22",
        "爆破鬼才": "115",
        "吉格斯": "115",
        "ziggs": "115",
    }

    augments = {
        "1004": AugmentInfo("1004", "终极唤醒", "gold"),
        "1015": AugmentInfo("1015", "死亡之环", "prismatic"),
        "1030": AugmentInfo("1030", "扳机炼狱", "prismatic"),
        "1048": AugmentInfo("1048", "虚幻武器", "gold"),
        "1050": AugmentInfo("1050", "灵巧", "silver"),
        "1051": AugmentInfo("1051", "快手", "silver"),
        "3086": AugmentInfo("3086", "小蜜蜂！！！", "gold"),
        "2001": AugmentInfo("2001", "冷门银A", "silver"),
        "2002": AugmentInfo("2002", "冷门银B", "silver"),
        "2003": AugmentInfo("2003", "冷门银C", "silver"),
        "2010": AugmentInfo("2010", "强力银", "silver"),
        "2011": AugmentInfo("2011", "弱势银1", "silver"),
        "2012": AugmentInfo("2012", "弱势银2", "silver"),
    }
    store._augments = augments

    store._hero_augments = {
        "103": {
            "1004": HeroAugmentStat("1004", 4000, 2240, 0.56),
            "1015": HeroAugmentStat("1015", 4000, 2240, 0.56),
            "1030": HeroAugmentStat("1030", 5000, 2800, 0.56),
            "1048": HeroAugmentStat("1048", 5000, 2650, 0.53),
            "1050": HeroAugmentStat("1050", 5000, 2630, 0.526),
            "1051": HeroAugmentStat("1051", 5000, 2610, 0.522),
            "3086": HeroAugmentStat("3086", 4000, 2090, 0.5225),
            "2001": HeroAugmentStat("2001", 5000, 2100, 0.42),
            "2002": HeroAugmentStat("2002", 5000, 2050, 0.41),
            "2003": HeroAugmentStat("2003", 5000, 2000, 0.40),
            "2010": HeroAugmentStat("2010", 5000, 2900, 0.58),
            "2011": HeroAugmentStat("2011", 5000, 2200, 0.44),
            "2012": HeroAugmentStat("2012", 5000, 2150, 0.43),
        }
    }

    assets.items = {
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2900, ("Mana", "SpellDamage"), {"FlatMagicDamageMod": 100}, "", "complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130}, "", "complete_equipment"),
        "2501": ItemStaticInfo("2501", "霸王血铠", 3300, ("Health", "Damage"), {"FlatHPPoolMod": 500}, "", "complete_equipment"),
        "3026": ItemStaticInfo("3026", "守护天使", 3200, ("Damage", "Armor"), {}, "", "complete_equipment"),
        "3118": ItemStaticInfo("3118", "残疫", 2700, ("SpellDamage", "Mana"), {}, "", "complete_equipment"),
        "1011": ItemStaticInfo("1011", "巨人腰带", 900, ("Health",), {"FlatHPPoolMod": 350}, "", "component"),
        "3801": ItemStaticInfo("3801", "晶体护腕", 900, ("Health",), {"FlatHPPoolMod": 200}, "", "component"),
        "3083": ItemStaticInfo(
            "3083",
            "狂徒铠甲",
            3100,
            ("Health", "HealthRegen"),
            {"FlatHPPoolMod": 1000},
            "",
            "complete_equipment",
            components=("1011", "3801"),
        ),
        "3157": ItemStaticInfo("3157", "中娅沙漏", 3250, ("SpellDamage", "Armor"), {}, "", "complete_equipment"),
        "3020": ItemStaticInfo("3020", "法师之靴", 1100, ("Boots",), {}, "", "boots"),
    }
    store._item_recs = {
        "103": {
            "6655": ItemRecStat("6655", 8000, 4400, 0.55),
            "3157": ItemRecStat("3157", 6000, 3240, 0.54),
            "3089": ItemRecStat("3089", 5000, 2800, 0.56),
            "3118": ItemRecStat("3118", 5000, 2700, 0.54),
        }
    }
    return store


def _make_card(store: DataStore, slot: int, aug_id: str, *, box: tuple[int, int, int, int] | None = None) -> DetectedCard:
    aug = store.get_augment(aug_id)
    assert aug is not None, f"missing augment {aug_id}"
    return DetectedCard(
        slot_index=slot,
        augment=aug,
        confidence=0.92,
        screen_box=box or (240 + slot * 420, 260, 360, 520),
        rarity_hint=aug.rarity,
    )


def _make_ctrl(qapp: QApplication, tmp_path: Path, *, commercial: bool = True) -> tuple[HexHelperController, dict[str, list]]:
    _ = qapp
    store = _build_test_store(tmp_path)
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.store = store
    ctrl.sm = HexStateMachine()
    ctrl.sm.current_hero_id = "103"
    ctrl.sm.state = GameState.IN_GAME
    ctrl.cfg = AppConfig(
        auto_trigger_coach=True,
        coach_mode="cloud" if commercial else "gemini",
        smart_picker_ai_gate=True,
        combo_overlay_enabled=False,
        auto_first_prismatic_mode=True,
        client_locale="zh_cn",
    )
    ctrl.click_tracker = ClickTracker()
    ctrl.transmute_watcher = None
    ctrl._commercial = commercial
    ctrl._cloud_ai_cutoff = False
    ctrl._service_locked = False
    ctrl._force_update_required = False
    ctrl._cloud_cutoff_policy = ""
    ctrl.bridge = None
    ctrl.cloud_client = SimpleNamespace(is_logged_in=True, has_token=True) if commercial else None
    ctrl._cloud_client = ctrl.cloud_client
    ctrl._gemini_client = SimpleNamespace() if not commercial else None
    ctrl._gemini_worker = None
    ctrl._last_live = None
    ctrl._last_threat = None
    ctrl._last_next_plan = None
    ctrl._last_dyn_recs = []
    ctrl._last_combo_plan = None
    ctrl._last_combo_verdict = None
    ctrl._latest_advice = None
    ctrl._latest_picker_advice = None
    ctrl._latest_request_id = ""
    ctrl._latest_request_trigger = ""
    ctrl._latest_opening_req_id = ""
    ctrl._latest_picker_req_id = ""
    ctrl._latest_midgame_req_id = ""
    ctrl._coach_request_lane_map = {}
    ctrl._last_coach_req_meta = {}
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
    ctrl._picker_closed_since = None
    ctrl._picker_confirm_frames = 0
    ctrl._last_picker_gate_skipped_hint = ""
    ctrl._active_picker_coach_req_id = ""
    ctrl._active_picker_coach_arrived = False
    ctrl._active_picker_coach_aug_advice = ""
    ctrl._last_picker_partial_open = False
    ctrl._last_picker_expected_slots = 0
    ctrl._last_picker_game_rect = WindowRect(0, 0, 1920, 1080)
    ctrl._picker_ref_band_bbox = None
    ctrl._last_picker_reroll_y = None
    ctrl._picker_ref_slots = {}
    ctrl._last_smart_gate_eval = None
    ctrl._last_smart_gate_skip_mono = 0.0
    ctrl._last_smart_gate_skip_detail = ""
    ctrl._overlays_hidden_by_user = False
    ctrl._combo_hidden_by_user = False
    ctrl._devlab_active = False
    ctrl._last_offer_rec_snapshot = None
    ctrl._last_offer_emitted_sig = None
    ctrl._pending_reroll_prev_offer = None
    ctrl._pending_reroll_slots = None
    ctrl._last_manual_f6_sig = None
    ctrl._last_manual_f6_mono = 0.0
    ctrl._last_augment_selected_sig = None
    ctrl._last_augment_selected_mono = 0.0
    ctrl._last_drawer_refresh_sig = None
    ctrl._aug_source_by_id = {}
    ctrl._coach_lock_applied = False
    ctrl._match_is_first_prismatic = False
    ctrl._auto_switched_first_prismatic = False
    ctrl._lobby_scout = None
    ctrl._detector_error = ""
    ctrl._detector_locked = False
    ctrl._picker_coach_debounce_active = False
    ctrl._pre_picker_drawer_expanded = None
    ctrl._death_defer_superseded_by_picker = False
    ctrl._death_superseded_req_id = ""
    ctrl._last_warmup_advice_enemy_sig = None
    ctrl._last_warmup_advice_mono = 0.0
    ctrl._last_warmup_dispatched_enemy_sig = None
    ctrl._last_warmup_dispatched_mono = 0.0
    ctrl._last_advice_mono = 0.0
    ctrl._pending_manual_f6_after_plan_b = False
    ctrl._pending_game_start_match_key = ""
    ctrl._action_tracker = None
    ctrl.capturer = None
    ctrl.ai_calls_this_match = 0
    ctrl._opening_brief_text = ""
    ctrl._best_ai_highlight = ""
    ctrl._recent_coach_history = []
    ctrl.ai_recommended_item_ids_shown = set()

    spies: dict[str, list] = {
        "submitted": [],
        "render_calls": [],
        "drawer_advice": [],
        "pending_calls": [],
        "icon_verify": [],
        "cancel_picker": [],
        "history": [],
        "mode_badges": [],
        "trigger_reasons": [],
    }

    def _timer_stub():
        return SimpleNamespace(isActive=lambda: False, stop=lambda: None, start=lambda _ms=0: None)

    ctrl.cloud_coach = SimpleNamespace(submit=lambda req, *_a, **_kw: spies["submitted"].append(req))
    ctrl.gemini_coach = SimpleNamespace(submit=lambda req, *_a, **_kw: spies["submitted"].append(req))
    ctrl._cloud_worker = ctrl.cloud_coach
    ctrl._gemini_worker = ctrl.gemini_coach
    ctrl._picker_coach_timer = _timer_stub()
    ctrl._picker_coach_debounce_timer = _timer_stub()
    ctrl._death_coach_timer = _timer_stub()
    ctrl._death_coach_defer_timer = _timer_stub()
    ctrl._augment_remove_coach_timer = _timer_stub()
    ctrl._game_start_coach_timer = _timer_stub()
    ctrl._game_start_coach_defer_timer = _timer_stub()
    ctrl._icon_verify_timer = _timer_stub()

    def _set_pending(val: bool, **_kw) -> None:
        ctrl.edge_drawer._coach_pending = bool(val)
        spies["pending_calls"].append(bool(val))

    def _set_advice(adv: CoachAdvicePayload, *args, **kwargs) -> None:
        spies["drawer_advice"].append((adv, args, kwargs))

    ctrl.edge_drawer = MagicMock()
    ctrl.edge_drawer._coach_pending = False
    ctrl.edge_drawer._is_expanded = False
    ctrl.edge_drawer.is_expanded.return_value = False
    ctrl.edge_drawer.isVisible.return_value = False
    ctrl.edge_drawer.set_coach_pending.side_effect = _set_pending
    ctrl.edge_drawer.set_coach_advice.side_effect = _set_advice
    ctrl.edge_drawer.set_match_mode_badge.side_effect = lambda txt: spies["mode_badges"].append(txt)

    def _capture_render(
        render_items,
        *,
        screen_rect,
        coach_augment_tip="",
        coach_pending=False,
        reroll_banner="",
        gate_skipped_hint="",
    ) -> None:
        spies["render_calls"].append(
            {
                "items": list(render_items),
                "screen_rect": screen_rect,
                "coach_augment_tip": coach_augment_tip,
                "coach_pending": coach_pending,
                "reroll_banner": reroll_banner,
                "gate_skipped_hint": gate_skipped_hint,
            }
        )

    ctrl.augment_overlay = SimpleNamespace(
        isVisible=lambda: False,
        hide=lambda: None,
        render_cards=_capture_render,
    )
    ctrl.combo_overlay = MagicMock()
    ctrl.combo_overlay.isVisible.return_value = False
    ctrl.combo_overlay.is_expanded = False
    ctrl.lookup_window = MagicMock()
    ctrl.lookup_window.append_coach_history.side_effect = lambda *a, **kw: spies["history"].append((a, kw))
    ctrl.log_ring = SimpleNamespace(update_match_meta=lambda **_kw: None)
    ctrl._mark_overlay_open = lambda *a, **kw: None
    ctrl._mark_overlay_close = lambda *a, **kw: None
    ctrl._save_match_state = lambda: None
    ctrl._push_vision_context = lambda: None
    ctrl._push_recent_unrecorded_augments = lambda: None
    ctrl._flag_if_transformative_augment = lambda *_a: None
    ctrl._refresh_drawer_view = lambda: None
    ctrl._refresh_diagnostics = lambda: None
    ctrl._refresh_coach_online_ui = lambda: None
    ctrl._emit_devlab = lambda *a, **kw: None
    ctrl._schedule_delayed_icon_verify = lambda **kw: spies["icon_verify"].append(kw)
    ctrl._cancel_inflight_picker_coach = lambda: spies["cancel_picker"].append(True)
    return ctrl, spies


def test_p2_2_fast60ms_cursor_dwell_does_not_cancel_ai_and_is_overwritten_by_click(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl, spies = _make_ctrl(qapp, tmp_path)
    cards = (
        _make_card(ctrl.store, 0, "1048"),
        _make_card(ctrl.store, 1, "1050"),
        _make_card(ctrl.store, 2, "1030"),
    )
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = cards

    # Initial 60ms hover-lift vanish resolves low-confidence cursor_dwell (0.67) on slot 1
    def _resolve_step1(**_kw):
        ctrl.click_tracker.last_resolve_confidence = 0.67
        return 1, "cursor_dwell"

    ctrl.click_tracker = SimpleNamespace(
        last_clicked_slot=None,
        last_click_ts=0.0,
        last_resolve_confidence=0.67,
        resolve_selection=_resolve_step1,
        note_fast_vanish_diffs=lambda *_a, **_kw: None,
        last_resolve_diagnostics=lambda: {"source": "cursor_dwell", "confidence": 0.67},
    )

    ctrl._handle_fast_picker_vanish(100.0, {0: 0.01, 1: 0.14, 2: 0.02})
    assert ctrl._frozen_pick_slot == 1
    assert ctrl._frozen_pick_source == "cursor_dwell"
    assert ctrl._frozen_pick_confidence == pytest.approx(0.67)
    # AI coach MUST NOT be cancelled during 60ms vanish!
    assert spies["cancel_picker"] == []

    # While picker is still open and frozen conf < 0.75 (non-click), opt-in 600ms debounce still triggers AI
    ctrl.cfg.auto_trigger_picker_coach = True
    ctrl._picker_closed_since = None
    monkeypatch.setattr(ctrl, "trigger_coach_request", lambda reason, **_kw: spies["trigger_reasons"].append(reason))
    ctrl._on_picker_coach_debounce_timeout()
    assert spies["trigger_reasons"] == ["augment_picking"]

    # Genuine left click arrives later on slot 2 (1030 扳机炼狱)
    ctrl.click_tracker.last_clicked_slot = 2
    ctrl.click_tracker.last_click_ts = 100.40

    def _resolve_step2(**_kw):
        ctrl.click_tracker.last_resolve_confidence = 1.0
        return 2, "click"

    ctrl.click_tracker.resolve_selection = _resolve_step2
    ctrl._handle_fast_picker_vanish(100.42, {0: 0.01, 1: 0.03, 2: 0.18})

    assert ctrl._frozen_pick_slot == 2
    assert ctrl._frozen_pick_source == "click"
    assert ctrl._frozen_pick_confidence == pytest.approx(1.0)
    assert spies["cancel_picker"] == []

    # Finalize confirmed picker close -> cancels AI once, commits slot 2 ("1030"), no icon verify needed
    eff = ctrl.sm.on_picker_result(
        PickerDetectionResult(picker_visible=False, stable=True, rerolled=False, cards=()),
        clicked_slot=2,
        now_mono=100.6,
    )
    eff = replace(eff, newly_selected_augment="1030")
    ctrl._finalize_picker_close_commit(
        eff=eff,
        resolved_slot=ctrl._frozen_pick_slot,
        pick_conf=ctrl._frozen_pick_confidence,
        pick_source=ctrl._frozen_pick_source,
        res_str="slot2",
        now_mono=100.6,
        back_to_back=False,
    )
    assert spies["cancel_picker"] == [True]
    assert spies["icon_verify"] == []


def test_p2_2_cursor_dwell_below_non_click_threshold_schedules_icon_verify(
    qapp: QApplication, tmp_path: Path
) -> None:
    ctrl, spies = _make_ctrl(qapp, tmp_path)
    cards = (_make_card(ctrl.store, 0, "1048"), _make_card(ctrl.store, 1, "1050"), _make_card(ctrl.store, 2, "1030"))
    ctrl.sm.last_offered_cards = cards
    ctrl.sm.selected_augments = ["1050"]

    eff = SimpleNamespace(newly_selected_augment="1050", transmute_started=False)
    ctrl._finalize_picker_close_commit(
        eff=eff,  # type: ignore[arg-type]
        resolved_slot=1,
        pick_conf=0.67,
        pick_source="cursor_dwell",
        res_str="slot1",
        now_mono=200.0,
        back_to_back=False,
    )
    # Non-click sources unconditionally trigger delayed HUD icon verification
    assert len(spies["icon_verify"]) == 1
    assert spies["icon_verify"][0]["committed_id"] == "1050"

    # Click source uses 0.65 threshold, so 0.67 click skips icon verification
    spies["icon_verify"].clear()
    ctrl._finalize_picker_close_commit(
        eff=eff,  # type: ignore[arg-type]
        resolved_slot=1,
        pick_conf=0.67,
        pick_source="click",
        res_str="slot1",
        now_mono=210.0,
        back_to_back=False,
    )
    assert spies["icon_verify"] == []


def test_p2_4_first_prismatic_switches_with_two_cards(qapp: QApplication, tmp_path: Path) -> None:
    ctrl, spies = _make_ctrl(qapp, tmp_path)
    ctrl.sm.selected_augments = []
    switched_modes: list[str] = []
    ctrl.store.switch_match_mode = lambda m: (switched_modes.append(m), setattr(ctrl.store, "_active_mode", m))[0] or True  # type: ignore[method-assign]

    # Add a second prismatic augment into store
    ctrl.store._augments["1031"] = AugmentInfo("1031", "棱彩B", "prismatic")
    two_prism = (
        _make_card(ctrl.store, 0, "1030"),
        _make_card(ctrl.store, 1, "1031"),
    )
    assert ctrl._maybe_auto_switch_first_prismatic(two_prism) is True
    assert switched_modes == ["first-prismatic"]
    assert "首棱彩局" in spies["mode_badges"]

    # Reset and verify single card or non-prismatic pair does not switch
    ctrl.store._active_mode = "normal"  # type: ignore[attr-defined]
    switched_modes.clear()
    assert ctrl._maybe_auto_switch_first_prismatic((two_prism[0],)) is False
    mixed = (_make_card(ctrl.store, 0, "1030"), _make_card(ctrl.store, 1, "1048"))
    assert ctrl._maybe_auto_switch_first_prismatic(mixed) is False
    assert switched_modes == []


def test_p2_5_three_lane_isolation_and_picker_build_lock_isolation(
    qapp: QApplication, tmp_path: Path
) -> None:
    ctrl, spies = _make_ctrl(qapp, tmp_path, commercial=True)
    me = PlayerLiveInfo("me", "阿狸", "Ahri", "ORDER", False, 3, 0, 0, 0, ())
    e1 = PlayerLiveInfo("e1", "吉格斯", "Ziggs", "CHAOS", False, 3, 0, 0, 0, ())
    ctrl._last_live = LiveMatchSnapshot(30.0, me, (me,), (e1,), 500.0)
    ctrl.sm.committed_plan = ["6655", "3089"]
    ctrl.sm.locked_next_item = "6655"

    # Lane 1: opening (game_start)
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        open_req = ctrl.trigger_coach_request("game_start")
        assert open_req is not None

        # Lane 2: picker (augment_picking) starts while opening is still in-flight
        ctrl.sm.state = GameState.AUGMENT_PICKING
        ctrl.sm.active_cards = (
            _make_card(ctrl.store, 0, "1048"),
            _make_card(ctrl.store, 1, "1050"),
            _make_card(ctrl.store, 2, "1051"),
        )
        pick_req1 = ctrl.trigger_coach_request("augment_picking")
        assert pick_req1 is not None

    assert ctrl._latest_opening_req_id == open_req.request_id
    assert ctrl._latest_picker_req_id == pick_req1.request_id
    assert ctrl._is_stale_coach_reply(open_req.request_id, "game_start") is False
    assert ctrl._is_stale_coach_reply(pick_req1.request_id, "augment_picking") is False

    # Picker reply returns FIRST -> isolated in _latest_picker_advice, does NOT mutate build plan or _latest_advice
    picker_advice = CoachAdvicePayload(
        request_id=pick_req1.request_id,
        pick_slot=1,
        action="pick",
        augment_pick_advice="选2号位灵巧",
        next_items=[CoachAdviceItem("3157", "中娅沙漏", "首选", "测试不应覆盖")],
        build_path=["3157"],
        tactical_summary="picker summary should not overwrite opening",
    )
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        ctrl._on_coach_advice(picker_advice)

    assert ctrl._latest_picker_advice is not None
    assert ctrl._latest_picker_advice.offered_card_ids == ("1048", "1050", "1051")
    assert ctrl._latest_advice is None
    assert ctrl.sm.committed_plan == ["6655", "3089"]
    assert ctrl.sm.locked_next_item == "6655"
    # Picker reply clears picker-lane pending without clobbering still-in-flight opening edge_drawer pending
    assert ctrl._is_picker_coach_pending() is False
    assert spies["pending_calls"][-1] is True
    assert len(spies["render_calls"]) >= 1
    assert spies["render_calls"][-1]["coach_pending"] is False
    assert spies["render_calls"][-1]["coach_augment_tip"] == "选2号位灵巧"

    # Delayed game_start reply arrives LATER -> STILL accepted (not invalidated by picker)!
    open_advice = CoachAdvicePayload(
        request_id=open_req.request_id,
        opening_brief="开局先做卢登打消耗，避开大帽首件",
        next_items=[CoachAdviceItem("6655", "卢登的伙伴", "首选", "清线爆发")],
        build_path=["6655", "3157"],
        tactical_summary="拉扯POKE",
    )
    ctrl._on_coach_advice(open_advice)
    assert ctrl._latest_advice is open_advice
    assert ctrl._latest_advice.opening_brief == "开局先做卢登打消耗，避开大帽首件"
    assert len(spies["drawer_advice"]) == 1
    assert spies["drawer_advice"][0][0].opening_brief == "开局先做卢登打消耗，避开大帽首件"

    # Second picker request makes first picker request stale while opening lane remains current
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        pick_req2 = ctrl.trigger_coach_request("augment_picking")
        assert pick_req2 is not None
    assert ctrl._is_stale_coach_reply(pick_req1.request_id, "augment_picking") is True
    assert ctrl._is_stale_coach_reply(pick_req2.request_id, "augment_picking") is False
    assert ctrl._is_stale_coach_reply(open_req.request_id, "game_start") is False

    # Invalidation clears all 3 lanes + _latest_picker_advice
    ctrl._mark_coach_invalidated()
    assert ctrl._latest_opening_req_id == ""
    assert ctrl._latest_picker_req_id == ""
    assert ctrl._latest_midgame_req_id == ""
    assert ctrl._latest_request_id == ""
    assert ctrl._latest_picker_advice is None


def test_p2_5_trigger_coach_request_v2_payload_assembly(
    qapp: QApplication, tmp_path: Path
) -> None:
    ctrl, spies = _make_ctrl(qapp, tmp_path, commercial=True)
    # Ahri ("103"): aram healing=0.90 ("治-10%")
    # Ashe ("22"): aram dmg_dealt=1.05 (<10% -> suppressed for roster only_significant=True)
    # Ziggs ("115"): aram dmg_dealt=0.92, dmg_taken=1.20 ("承+20%"), ability_haste=-20 ("极-20")
    # Component-only inventory (1011 + 3801 = 1800g toward 3083 Warmog, 0 complete items)
    me0 = PlayerLiveInfo("me", "阿狸", "Ahri", "ORDER", False, 5, 1, 0, 1, ("1011", "3801"))
    ally = PlayerLiveInfo("a1", "艾希", "Ashe", "ORDER", False, 5, 0, 1, 2, ())
    enemy = PlayerLiveInfo("e1", "吉格斯", "Ziggs", "CHAOS", False, 5, 2, 1, 0, ())
    ctrl._last_live = LiveMatchSnapshot(180.0, me0, (me0, ally), (enemy,), 1200.0)
    # Select 1004 (终极唤醒 -> forbids ult items like 3118) + 1015 (死亡之环 -> computes warmog_hp_gap);
    # Offer 3086 (小蜜蜂！！！, UNSELECTED special augment) + two normal silvers
    ctrl.sm.selected_augments = ["1004", "1015"]
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = (
        _make_card(ctrl.store, 0, "3086"),
        _make_card(ctrl.store, 1, "1050"),
        _make_card(ctrl.store, 2, "1051"),
    )

    req0 = ctrl.trigger_coach_request("augment_picking")
    assert req0 is not None

    # special_augment_builds isolates selected augments only (never unselected offered 3086!)
    sp_ids = {str(x.get("augment_id") or "") for x in req0.special_augment_builds}
    assert "3086" not in sp_ids

    # match_mode & aram_mod filtering
    assert req0.my_hero["match_mode"] == "normal"
    assert req0.my_hero.get("aram_mod") == "治-10%"
    ally_ashes = [a for a in req0.allies if a["champion"] == "艾希"]
    assert ally_ashes and "aram_mod" not in ally_ashes[0]
    enemy_ziggs = [e for e in req0.enemies if e["champion"] == "吉格斯"]
    assert enemy_ziggs and "承+20%" in enemy_ziggs[0]["aram_mod"] and "极-20" in enemy_ziggs[0]["aram_mod"]

    # local_hard_guards when 0 complete items owned
    guards0 = req0.committed_build_plan["local_hard_guards"]
    assert {"3089", "2501", "3026"}.issubset(set(guards0["forbid_slot1"]))
    assert guards0["warmog_hp_gap"] > 0
    assert "3118" in set(guards0["forbid_augment_items"])

    # Enriched offered_augments V2 fields
    assert len(req0.offered_augments) == 3
    for idx, entry in enumerate(req0.offered_augments):
        assert entry["slot"] == idx
        assert "hex_score" in entry
        assert "smoothed_wr" in entry
        assert "is_local_best" in entry
    assert req0.augment_combo_context["local_reroll_advise"] is False

    # Once 1 complete item ("6655") is owned, forbid_slot1 disappears; low-WR offer flips local_reroll_advise=True
    me1 = PlayerLiveInfo("me", "阿狸", "Ahri", "ORDER", False, 7, 2, 1, 2, ("6655",))
    ctrl._last_live = LiveMatchSnapshot(300.0, me1, (me1, ally), (enemy,), 1200.0)
    ctrl.sm.active_cards = (
        _make_card(ctrl.store, 0, "2001"),
        _make_card(ctrl.store, 1, "2002"),
        _make_card(ctrl.store, 2, "2003"),
    )
    req1 = ctrl.trigger_coach_request("augment_picking")
    assert req1 is not None
    guards1 = req1.committed_build_plan["local_hard_guards"]
    assert "forbid_slot1" not in guards1
    assert "3118" in set(guards1["forbid_augment_items"])
    assert req1.augment_combo_context["local_reroll_advise"] is True


def test_p2_5_picker_badges_r1_r2_isolation_and_ai_flip_highlighting(
    qapp: QApplication, tmp_path: Path
) -> None:
    ctrl, spies = _make_ctrl(qapp, tmp_path, commercial=True)
    # Set _latest_advice from opening/earlier round with residual augment_pick_advice -> must NOT leak into R2!
    ctrl._latest_advice = CoachAdvicePayload(
        request_id="hex-open-0",
        opening_brief="前期先出卢登",
        augment_pick_advice="R1旧提示不应污染R2",
    )

    # Round 1 cards: slot 0 = 1050 (~53.6% WR) is local_best, slot 1 = 1051 (~52.2% WR) is close within <= 4.5 hex
    r1_cards = (
        _make_card(ctrl.store, 0, "1050"),
        _make_card(ctrl.store, 1, "1051"),
        _make_card(ctrl.store, 2, "2003"),
    )
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = r1_cards
    ctrl._latest_picker_advice = CoachAdvicePayload(
        request_id="hex-r1",
        pick_slot=1,
        action="pick",
        augment_pick_advice="快手契合连招",
        offered_card_ids=("1050", "1051", "2003"),
    )
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        ctrl._render_augment_badges(r1_cards)

    r1_call = spies["render_calls"][-1]
    assert r1_call["coach_augment_tip"] == "快手契合连招"
    assert abs(r1_call["items"][0].unified.final_hex_score - r1_call["items"][1].unified.final_hex_score) <= 4.5
    assert r1_call["items"][0].is_best is True
    assert r1_call["items"][0].ai_downgraded_local_best is True
    assert r1_call["items"][1].ai_recommended is True

    # Contrast A: Tier-A huge gap (> 4.5) must NOT downgrade local best!
    r1_huge_gap = (
        _make_card(ctrl.store, 0, "2010"),  # 58% WR
        _make_card(ctrl.store, 1, "2011"),  # 44% WR
        _make_card(ctrl.store, 2, "2012"),  # 43% WR
    )
    ctrl.sm.active_cards = r1_huge_gap
    ctrl._latest_picker_advice = CoachAdvicePayload(
        request_id="hex-r1b",
        pick_slot=1,
        action="pick",
        augment_pick_advice="AI试图越级翻盘",
        offered_card_ids=("2010", "2011", "2012"),
    )
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        ctrl._render_augment_badges(r1_huge_gap)
    gap_call = spies["render_calls"][-1]
    assert abs(gap_call["items"][0].unified.final_hex_score - gap_call["items"][1].unified.final_hex_score) > 4.5
    assert gap_call["items"][0].ai_downgraded_local_best is False
    assert gap_call["items"][1].ai_recommended is False

    # Contrast B: action == "reroll" does NOT highlight a pick slot
    ctrl.sm.active_cards = r1_cards
    ctrl._latest_picker_advice = CoachAdvicePayload(
        request_id="hex-r1c",
        pick_slot=1,
        action="reroll",
        augment_pick_advice="建议刷新",
        offered_card_ids=("1050", "1051", "2003"),
    )
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        ctrl._render_augment_badges(r1_cards)
    reroll_action_call = spies["render_calls"][-1]
    assert all(not it.ai_recommended and not it.ai_downgraded_local_best for it in reroll_action_call["items"])

    # Round 2 opens with all-negative cards (triggers reroll_banner): R1 advice MUST NOT pollute or swallow reroll_banner
    r2_cards = (
        _make_card(ctrl.store, 0, "2001"),
        _make_card(ctrl.store, 1, "2002"),
        _make_card(ctrl.store, 2, "2003"),
    )
    ctrl.sm.active_cards = r2_cards
    ctrl._latest_picker_advice = CoachAdvicePayload(
        request_id="hex-r1-leftover",
        pick_slot=0,
        action="pick",
        augment_pick_advice="R1过期建议",
        offered_card_ids=("1050", "1051", "2003"),
    )
    with patch("hex_helper.app.find_game_window", return_value=WindowRect(0, 0, 1920, 1080)):
        ctrl._render_augment_badges(r2_cards)

    r2_call = spies["render_calls"][-1]
    assert ctrl._latest_picker_advice is None
    assert r2_call["coach_augment_tip"] == ""
    assert r2_call["reroll_banner"] != ""


def test_p2_5_smart_picker_gate_blocks_skip_on_reroll_and_skips_on_decisive_hex_gap(
    qapp: QApplication, tmp_path: Path
) -> None:
    ctrl, _spies = _make_ctrl(qapp, tmp_path, commercial=True)

    # Top1 card has positive raw delta (+8%), but round_decay pushes all 3 below par -> reroll_banner fires!
    # Smart gate MUST NOT skip ("reroll_advised") even though raw delta gap >= 0.025.
    reroll_trap_cards = (
        _make_card(ctrl.store, 0, "2010"),  # 58% WR
        _make_card(ctrl.store, 1, "2002"),  # 41% WR
        _make_card(ctrl.store, 2, "2003"),  # 40% WR
    )
    trap_verdict = SimpleNamespace(
        profile=SimpleNamespace(archetype="AP"),
        cards=(
            SimpleNamespace(
                slot_index=0,
                augment_id="2010",
                verdict="round_decay",
                verdict_label="末轮叠层折价",
                combo_delta=-20.0,
                reason="15级叠层来不及",
            ),
            SimpleNamespace(slot_index=1, augment_id="2002", verdict="neutral", verdict_label="", combo_delta=0.0, reason=""),
            SimpleNamespace(slot_index=2, augment_id="2003", verdict="neutral", verdict_label="", combo_delta=0.0, reason=""),
        ),
        best_slot_index=0,
        reroll_advice="",
        round_index=4,
    )
    skip_bad, reason_bad = ctrl._should_skip_picker_ai_call(reroll_trap_cards, verdict=trap_verdict)  # type: ignore[arg-type]
    assert skip_bad is False
    assert reason_bad == "reroll_advised"

    # Strong non-transformative top1 with decisive >= 8.0 hex gap -> gate CAN skip
    ctrl.cfg.smart_picker_ai_gate = True
    decisive_cards = (
        _make_card(ctrl.store, 0, "2010"),  # 58% WR (+8% delta, Tier S)
        _make_card(ctrl.store, 1, "2011"),  # 44% WR
        _make_card(ctrl.store, 2, "2012"),  # 43% WR
    )
    skip_good, reason_good = ctrl._should_skip_picker_ai_call(decisive_cards)
    assert skip_good is True
    assert reason_good


def test_p2_5_end_to_end_payload_compatible_with_prompt_and_grounding(
    qapp: QApplication, tmp_path: Path
) -> None:
    from hex_helper.coach.gemini_coach import (
        build_high_snr_prompt_payload,
        build_picker_fast_prompt_payload,
        ground_coach_advice,
    )

    ctrl, _spies = _make_ctrl(qapp, tmp_path, commercial=True)
    me0 = PlayerLiveInfo("me", "阿狸", "Ahri", "ORDER", False, 5, 1, 0, 1, ("1011", "3801"))
    enemy = PlayerLiveInfo("e1", "吉格斯", "Ziggs", "CHAOS", False, 5, 2, 1, 0, ())
    ctrl._last_live = LiveMatchSnapshot(180.0, me0, (me0,), (enemy,), 1200.0)
    ctrl.sm.selected_augments = ["1004", "1015"]
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = (
        _make_card(ctrl.store, 0, "3086"),
        _make_card(ctrl.store, 1, "1050"),
        _make_card(ctrl.store, 2, "1051"),
    )

    req_pick = ctrl.trigger_coach_request("augment_picking")
    assert req_pick is not None

    fast_payload = build_picker_fast_prompt_payload(req_pick, ctrl.store)
    assert fast_payload["local_reroll_advise"] is False
    assert fast_payload["hero_static"]["match_mode"] == "normal"
    assert "aram_mod" in fast_payload["hero_static"]
    assert any("承+20%" in str(x) for x in fast_payload["enemy_champs"])

    # High-SNR prompt keeps enemy champs & selected special builds without unselected 3086
    ctrl.sm.state = GameState.IN_GAME
    ctrl.sm.active_cards = ()
    req_mid = ctrl.trigger_coach_request("augment_selected")
    assert req_mid is not None
    high_snr = build_high_snr_prompt_payload(req_mid, ctrl.store)
    assert high_snr["enemies"]
    assert high_snr["committed_build_plan"]["local_hard_guards"]["warmog_hp_gap"] > 0

    # Grounding enforces forbid_slot1 (3089), forbid_augment_items (3118), and warmog_hp_gap (3083)
    grounded = ground_coach_advice(
        {
            "pick_slot": 1,
            "action": "PICK",
            "augment_pick_advice": "选灵巧更稳",
            "next_items": [
                {"item_id": "3089", "name": "灭世者的死亡之帽", "priority": "推荐", "reason": "法强"},
                {"item_id": "3118", "name": "残疫", "priority": "备选", "reason": "大招"},
                {"item_id": "3083", "name": "狂徒铠甲", "priority": "备选", "reason": "回血"},
                {"item_id": "6655", "name": "卢登的伙伴", "priority": "可选", "reason": "爆发"},
            ],
            "build_path": ["灭世者的死亡之帽", "残疫", "狂徒铠甲", "卢登的伙伴"],
            "tactical_summary": "拉扯输出",
        },
        req_pick,
        ctrl.store,
    )
    assert grounded.offered_card_ids == ("3086", "1050", "1051")
    kept_ids = [it.item_id for it in grounded.next_items]
    assert "3089" not in kept_ids
    assert "3118" not in kept_ids
    assert "3083" not in kept_ids
    assert kept_ids == ["6655"]

