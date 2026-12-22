"""Tests for v1.5.6 M3-B bundled User Agreement and registration checkbox gating."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication

from hex_helper.ui.account_dialogs import (
    USER_AGREEMENT_VERSION,
    LoginRegisterDialog,
    UserAgreementDialog,
    load_user_agreement_text,
)


def _qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_user_agreement_asset_bundled_and_readable() -> None:
    root = Path(__file__).resolve().parents[1]
    agreement_file = root / "src" / "hex_helper" / "assets" / "user_agreement.md"
    pyproject_text = (root / "pyproject.toml").read_text(encoding="utf-8")
    spec_text = (root / "packaging" / "hex_helper.spec").read_text(encoding="utf-8")

    assert agreement_file.is_file()
    assert "assets/*.md" in pyproject_text
    assert "hex_helper/assets" in spec_text

    text = load_user_agreement_text()
    assert USER_AGREEMENT_VERSION in text
    for kw in ("LCU", "2400/2401/2402", "问题反馈", "积分", "免责"):
        assert kw in text


def test_register_dialog_checkbox_gate_and_existing_user_login_bypass() -> None:
    _qt_app()
    mock_client = MagicMock()

    dlg = LoginRegisterDialog(mock_client, initial_mode="register", registration_suspended=False)
    assert dlg.agreement_row_widget.isHidden() is False
    assert dlg.agreement_chk.isChecked() is False
    assert dlg.submit_btn.isEnabled() is False

    # Return-pressed / _submit while unchecked must block register call
    dlg.username_edit.setText("test_user_1")
    dlg.password_edit.setText("secret123")
    dlg.confirm_password_edit.setText("secret123")
    dlg._submit()
    mock_client.register.assert_not_called()
    assert "用户协议" in dlg.status_lbl.text()

    # Toggling the checkbox immediately enables submit button
    dlg.agreement_chk.setChecked(True)
    assert dlg.submit_btn.isEnabled() is True

    # Switching to login mode for already-registered users hides checkbox and enables submit
    dlg.set_mode("login")
    assert dlg.agreement_row_widget.isHidden() is True
    assert dlg.submit_btn.isEnabled() is True

    # Switching back to register remembers checkbox state / keeps gating consistent
    dlg.agreement_chk.setChecked(False)
    dlg.set_mode("register")
    assert dlg.agreement_row_widget.isHidden() is False
    assert dlg.submit_btn.isEnabled() is False

    dlg.close()

    # Agreement viewer dialog loads offline text cleanly
    viewer = UserAgreementDialog()
    assert USER_AGREEMENT_VERSION in viewer.windowTitle()
    viewer.close()
