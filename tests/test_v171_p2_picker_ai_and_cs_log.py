"""v1.7.1 P2 regression tests:
1. Picker AI auto-trigger defaults OFF (auto_trigger_picker_coach=False), saving credits/tokens.
2. Augment overlay top waiting banner strictly isolated from edge_drawer._coach_pending (zero cross-talk).
3. Stale/error/cutoff/manual_f6 callbacks clear picker pending strictly on matching request_id.
4. LookupWindow exposes picker_auto_coach_chk with dual linkage & _safe_settings_snapshot.
5. Commercial ChampSelect emits deduplicated zero-PII INFO summary log for best_swap.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication

from hex_helper.app import GameState, HexHelperController
from hex_helper.bridge.protocol import CoachAdvicePayload
from hex_helper.config import AppConfig
from hex_helper.game.lcu_client import ChampSelectState
from hex_helper.scoring.team_comp import SwapRecommendation, TeamCompAnalysis
from hex_helper.ui.lookup_window import LookupWindow


def _qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_p2_auto_trigger_picker_coach_defaults_false_and_roundtrips() -> None:
    cfg = AppConfig()
    assert cfg.auto_trigger_coach is True
    assert cfg.auto_trigger_picker_coach is False

    reloaded_default = AppConfig.from_dict(cfg.to_dict())
    assert reloaded_default.auto_trigger_picker_coach is False

    cfg.auto_trigger_picker_coach = True
    reloaded_on = AppConfig.from_dict(cfg.to_dict())
    assert reloaded_on.auto_trigger_picker_coach is True


def test_p2_picker_debounce_blocked_by_default_and_allowed_when_opted_in() -> None:
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.cfg = AppConfig(auto_trigger_coach=True, auto_trigger_picker_coach=False)
    ctrl._is_any_coach_online = lambda: True
    ctrl._picker_coach_debounce_timer = MagicMock()
    ctrl.PICKER_COACH_DEBOUNCE_MS = 600
    ctrl.PICKER_COACH_REROLL_DEBOUNCE_MS = 1400
    ctrl.sm = SimpleNamespace(
        state=GameState.AUGMENT_PICKING,
        active_cards=(SimpleNamespace(slot_index=0),),
        _picker_closed_since=None,
    )
    ctrl._frozen_pick_slot = None
    ctrl._frozen_pick_source = ""
    ctrl._frozen_pick_confidence = 0.0
    ctrl._visual_vanish_mono = None
    ctrl.trigger_coach_request = MagicMock()

    # Default OFF -> neither schedule nor timeout triggers automatic augment_picking
    ctrl._schedule_picker_coach_trigger()
    ctrl._picker_coach_debounce_timer.start.assert_not_called()
    ctrl._on_picker_coach_debounce_timeout()
    ctrl.trigger_coach_request.assert_not_called()

    # Opt-in ON -> schedule and timeout fire normally
    ctrl.cfg.auto_trigger_picker_coach = True
    ctrl._schedule_picker_coach_trigger()
    ctrl._picker_coach_debounce_timer.start.assert_called_once_with(600)
    ctrl._on_picker_coach_debounce_timeout()
    ctrl.trigger_coach_request.assert_called_once_with("augment_picking")


def test_p2_picker_pending_channel_strictly_isolated_from_edge_drawer_and_stale_req() -> None:
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.cfg = AppConfig()
    ctrl.sm = SimpleNamespace(state=GameState.AUGMENT_PICKING, active_cards=(SimpleNamespace(slot_index=0),))
    ctrl.edge_drawer = SimpleNamespace(_coach_pending=True, set_coach_pending=MagicMock(), set_coach_error=MagicMock())
    ctrl.cloud_coach = SimpleNamespace(has_inflight_trigger=lambda _r: False, cancel_pending=MagicMock())
    ctrl.gemini_coach = SimpleNamespace(has_inflight_trigger=lambda _r: False, cancel_pending=MagicMock())
    ctrl.bridge = SimpleNamespace(has_inflight_trigger=lambda _r: False)
    ctrl.lookup_window = SimpleNamespace(set_test_connection_result=MagicMock())
    ctrl._picker_coach_pending_req_id = ""
    ctrl._picker_coach_debounce_timer = MagicMock(isActive=lambda: False)
    ctrl._overlays_hidden_by_user = False
    ctrl._is_full_locked = lambda: False
    ctrl._devlab_active = False
    ctrl._latest_request_id = "req-2"
    ctrl._latest_request_trigger = "augment_picking"
    ctrl._last_coach_req_meta = {
        "req-1": {"trigger_reason": "augment_picking"},
        "req-2": {"trigger_reason": "augment_picking"},
    }
    ctrl._is_stale_coach_reply = lambda rid, **_kw: rid != "req-2"
    ctrl._render_augment_badges = MagicMock()
    ctrl._refresh_diagnostics = MagicMock()

    # Non-picker edge_drawer._coach_pending=True MUST NOT trigger picker banner
    assert ctrl._is_picker_coach_pending() is False

    # Active picker req-2 sets pending True
    ctrl._picker_coach_pending_req_id = "req-2"
    assert ctrl._is_picker_coach_pending() is True

    # Stale reply from older req-1 MUST NOT clear newer req-2!
    stale_adv = CoachAdvicePayload(request_id="req-1")
    ctrl._on_coach_advice(stale_adv)
    assert ctrl._picker_coach_pending_req_id == "req-2"
    assert ctrl._is_picker_coach_pending() is True

    # Stale error from req-1 also MUST NOT clear req-2
    ctrl._on_cloud_error("req-1", "timeout")
    assert ctrl._picker_coach_pending_req_id == "req-2"

    # Matching error on req-2 clears picker pending without clobbering edge_drawer.set_coach_error
    ctrl._on_gemini_error("req-2", "timeout")
    assert ctrl._picker_coach_pending_req_id == ""
    assert ctrl._is_picker_coach_pending() is False
    ctrl.edge_drawer.set_coach_error.assert_not_called()
    ctrl._render_augment_badges.assert_called()


def test_p2_lookup_window_picker_auto_coach_chk_linkage_and_snapshot() -> None:
    _qapp()
    cfg = AppConfig(auto_trigger_coach=True, auto_trigger_picker_coach=False, smart_picker_ai_gate=True)
    win = LookupWindow(cfg)
    try:
        assert hasattr(win, "picker_auto_coach_chk")
        assert win.picker_auto_coach_chk.isChecked() is False
        assert win.smart_picker_gate_chk.isEnabled() is False
        assert "选牌" not in win.coach_auto_chk.text()

        # Enabling picker_auto_coach_chk enables smart_picker_gate_chk
        win.picker_auto_coach_chk.setChecked(True)
        assert win.smart_picker_gate_chk.isEnabled() is True

        # Disabling master coach_auto_chk disables both
        win.coach_auto_chk.setChecked(False)
        assert win.picker_auto_coach_chk.isEnabled() is False
        assert win.smart_picker_gate_chk.isEnabled() is False

        # Re-enable and verify _collect_cfg_from_ui + _safe_settings_snapshot
        win.coach_auto_chk.setChecked(True)
        win.picker_auto_coach_chk.setChecked(True)
        collected = win._collect_cfg_from_ui()
        assert collected.auto_trigger_picker_coach is True
        snap = win._safe_settings_snapshot()
        assert snap["auto_trigger_picker_coach"] is True
    finally:
        win.close()
        win.deleteLater()


def test_p2_commercial_champ_select_logs_dedup_zero_pii_best_swap(caplog) -> None:
    """Commercial mode (devlab_on=False) logs deduplicated zero-PII INFO summary on best_swap changes."""
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.cfg = AppConfig(champ_select_goal_mode="climb", champ_window_pos=[10, 10])
    ctrl._devlab_active = False
    ctrl._overlays_hidden_by_user = True
    ctrl._is_full_locked = lambda: False
    ctrl._champ_closed_by_user_in_session = False
    ctrl._last_champ_select_info_sig = None
    ctrl.champ_overlay = SimpleNamespace(isVisible=lambda: False, hide=MagicMock())
    ctrl.store = SimpleNamespace(is_loaded=True)

    cs = SimpleNamespace(
        queue_id=2400,
        game_mode="KIWI",
        my_hero_id="81",
        team_hero_ids=("81", "89", "16", "222", "103"),
        bench_hero_ids=("526", "141"),
    )
    comp = SimpleNamespace(
        goal_mode="climb",
        current_score=62.5,
        needed_roles=frozenset({"AD"}),
        best_swap=SwapRecommendation(
            hero_id="526",
            hero_name="芮尔",
            new_team_score=66.7,
            score_delta=4.2,
            reason="补前排开团",
        ),
        best_five=None,
        bench_scores={},
        is_warn=False,
    )

    with caplog.at_level(logging.INFO, logger="hex_helper.app"):
        ctrl._log_champ_select_comp_summary(cs, comp)
        ctrl._log_champ_select_comp_summary(cs, comp)  # duplicate poll -> suppressed
        comp_none = SimpleNamespace(
            goal_mode="climb",
            current_score=65.0,
            needed_roles=frozenset(),
            best_swap=None,
            best_five=None,
            bench_scores={},
            is_warn=False,
        )
        ctrl._log_champ_select_comp_summary(cs, comp_none)  # changed -> emitted safely with best_swap=none

    records = [r.getMessage() for r in caplog.records if "ChampSelect comp summary:" in r.getMessage()]
    assert len(records) == 2
    assert "my=81" in records[0]
    assert "best_swap=526(+4.2 补前排开团)" in records[0]
    assert "best_swap=none(+0.0 )" in records[1]
