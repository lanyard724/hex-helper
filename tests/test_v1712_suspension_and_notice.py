"""Tests for v1.7.1.2 payment hiding, registration upgrade popup, and mandatory service notice."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from hex_helper.cloud.release_notes import load_bundled_release_notes, normalize_version_str
from hex_helper.config import AppConfig
from hex_helper.edition import (
    APP_VERSION,
    PAYMENT_AND_REG_SUSPENDED,
    REGISTRATION_UPGRADING_NOTICE,
    SERVICE_SUSPENSION_NOTICE,
)
from hex_helper.ui.account_dialogs import CommunityGroupDialog, LoginRegisterDialog
from hex_helper.ui.champ_select_ui import ChampSelectOverlay
from hex_helper.ui.edge_drawer import EdgeBuildDrawer
from hex_helper.ui.hex_seal_overlay import CoreEnergyState, CoreLifecycleSnapshot, SealMode
from hex_helper.ui.lookup_window import LookupWindow
from hex_helper.ui.whats_new_dialog import WhatsNewDialog


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_v1712_suspension_constants_and_bundled_release_notes() -> None:
    assert PAYMENT_AND_REG_SUSPENDED is True
    assert REGISTRATION_UPGRADING_NOTICE == "注册系统升级中"
    assert SERVICE_SUSPENSION_NOTICE == (
        "由于网站持续激活成本过高，目前云端助手激活功能和注册功能暂时关闭，已激活的账号不影响使用。"
    )
    ver = normalize_version_str(APP_VERSION)
    title, text = load_bundled_release_notes(ver)
    assert ver in title
    assert SERVICE_SUSPENSION_NOTICE in text


def test_login_dialog_blocks_registration_with_upgrade_notice_and_keeps_login_active(
    qapp: QApplication,
) -> None:
    dummy_client = MagicMock()
    notices: list[tuple[str, str, str]] = []
    dlg = LoginRegisterDialog(
        dummy_client,
        initial_mode="register",
        on_notice=lambda t, h, d: notices.append((t, h, d)),
    )
    try:
        assert dlg._mode == "login"
        assert dlg.register_bonus_hint_lbl.isHidden() is True
        assert dlg.confirm_password_edit.isHidden() is True

        dlg.mode_register_btn.click()
        assert dlg._mode == "login"
        assert dlg.last_notice_message == REGISTRATION_UPGRADING_NOTICE
        assert len(notices) == 1
        assert notices[0][0] == "注册系统升级中"
        assert SERVICE_SUSPENSION_NOTICE in notices[0][2]
    finally:
        dlg.close()


def test_lookup_window_hides_payment_ui_and_preserves_existing_activated_users(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HEX_EDITION", "commercial")
    lw = LookupWindow(AppConfig())
    try:
        assert lw.recharge_btn is not None
        assert lw.recharge_btn.isHidden() is True
        assert lw.newbie_welcome_bar is not None
        assert lw.newbie_welcome_bar.isHidden() is True
        assert lw.community_group_btn is not None
        assert lw.community_group_btn.isHidden() is True

        # Unauthenticated state shows suspension notice & login button (no 450 bonus CTA)
        lw.set_account_state(None, None)
        assert "450" not in lw.cutoff_banner_lbl.text()
        assert SERVICE_SUSPENSION_NOTICE in lw.cutoff_banner_lbl.text()

        # Existing activated user with credits works normally
        lw.set_account_state(
            "veteran_user",
            {
                "username": "veteran_user",
                "balance_credits": 5000.0,
                "ai_enabled": True,
                "ai_cutoff": False,
                "total_recharged_fen": 1000,
                "paid_order_count": 1,
            },
            tier="auto",
        )
        assert lw.recharge_btn.isHidden() is True
        assert lw.cutoff_banner.isHidden() is True
        assert lw.community_group_btn.isHidden() is False

        # Existing user with 0 credits hides recharge button
        lw.set_account_state(
            "empty_user",
            {
                "username": "empty_user",
                "balance_credits": 0.0,
                "ai_enabled": False,
                "ai_cutoff": True,
                "total_recharged_fen": 0,
                "paid_order_count": 0,
            },
            tier="auto",
        )
        assert lw.cutoff_action_btn.isHidden() is True
    finally:
        lw.close()


def test_drawer_champ_select_and_community_group_hide_payment_ctas(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HEX_EDITION", "commercial")
    drawer = EdgeBuildDrawer()
    cs = ChampSelectOverlay()
    try:
        drawer.set_ai_cutoff(True, reason="余额不足", balance_credits=0.0, code="INSUFFICIENT_CREDITS")
        assert drawer.cutoff_action_btn.isHidden() is True

        snap_guest = CoreLifecycleSnapshot(
            state=CoreEnergyState.GUEST_UNCLAIMED,
            balance_credits=0.0,
            est_matches=0,
            tier="auto",
        )
        cs.set_core_lifecycle(snap_guest)
        assert cs.ai_readiness_bar.isHidden() is True

        snap_paid_low = CoreLifecycleSnapshot(
            state=CoreEnergyState.PAID_LOW,
            username="veteran",
            balance_credits=300.0,
            est_matches=1,
            tier="auto",
            total_recharged_fen=500,
        )
        cs.set_core_lifecycle(snap_paid_low)
        assert cs.ai_readiness_bar.isHidden() is False
        assert cs.ai_readiness_btn.isHidden() is True

        dlg_unpaid = CommunityGroupDialog(
            {"username": "u1", "total_recharged_fen": 0, "paid_order_count": 0},
            username="u1",
            logged_in=True,
        )
        assert dlg_unpaid.unlock_action_btn is None
        dlg_unpaid.close()
    finally:
        drawer.close()
        cs.close()


def test_whats_new_important_notice_and_fresh_install_popup(
    tmp_path: Path,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hex_helper import app as app_mod

    dlg = WhatsNewDialog(
        APP_VERSION,
        "- 测试条目",
        important_notice=SERVICE_SUSPENSION_NOTICE,
    )
    assert dlg.important_notice_lbl is not None
    assert dlg.important_notice_lbl.text() == SERVICE_SUSPENSION_NOTICE
    dlg.close()

    ctrl = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    ctrl._stop_event = MagicMock()
    ctrl._stop_event.is_set.return_value = False
    ctrl.data_dir = tmp_path
    # Even a fresh install (first_run_completed=False, last_seen_version="") sees the v1.7.1.2 announcement once
    ctrl.cfg = AppConfig(first_run_completed=False, last_seen_version="")
    ctrl._deferred_whats_new = None
    ctrl._whats_new_dialog_open = False
    ctrl._is_in_active_match = lambda: False  # type: ignore[method-assign]
    opened: list[tuple[str, str]] = []
    ctrl._open_whats_new_dialog = lambda *, title="", changelog="": opened.append((title, changelog))  # type: ignore[method-assign]
    monkeypatch.setattr(app_mod, "save_config", lambda _c: tmp_path / "config.json")

    ctrl._maybe_show_whats_new_on_startup()
    assert len(opened) == 1
    assert SERVICE_SUSPENSION_NOTICE in opened[0][1]
    assert ctrl.cfg.last_seen_version == APP_VERSION

    # Second startup on same version stays silent
    ctrl._maybe_show_whats_new_on_startup()
    assert len(opened) == 1
