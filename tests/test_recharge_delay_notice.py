"""Regression tests for RechargeDialog delay notice banner and feedback shortcut."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QAbstractNativeEventFilter, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QWidget

import hex_helper
import hex_helper.app as app_mod
import hex_helper.edition as edition_mod
from hex_helper.cloud.client import CloudGatewayClient
from hex_helper.ui.account_dialogs import RechargeDialog
from hex_helper.vision.capture import CaptureResult


def _qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _NoopCapturer:
    backend = "noop"
    consecutive_black_frames = 0

    def grab(self, **_kw):
        return CaptureResult(frame_bgr=None, backend="noop", is_black=True, mean_luma=0.0)

    def close(self) -> None:
        return None


class _NoopHotkeys(QAbstractNativeEventFilter):
    def nativeEventFilter(self, _eventType, _message):
        return False, 0

    def register(self, *_a, **_kw) -> None:
        return None

    def unregister_all(self) -> None:
        return None


def _sample_packages_payload() -> dict[str, object]:
    return {
        "packages": [
            {"id": "pkg_5", "label": "尝鲜包 · 5,000 积分", "amount_fen": 500, "credits": 5000},
            {"id": "pkg_99", "label": "畅玩包 · 10,500 积分（主推）", "amount_fen": 990, "credits": 10500},
            {"id": "pkg_199", "label": "赛季包 · 22,000 积分", "amount_fen": 1990, "credits": 22000},
            {"id": "pkg_399", "label": "车队包 · 46,000 积分", "amount_fen": 3990, "credits": 46000},
        ],
        "channels": [
            {"channel": "manual_wechat", "label": "微信扫码支付"},
            {"channel": "manual_alipay", "label": "支付宝扫码支付"},
        ],
    }


def test_recharge_dialog_delay_notice_and_backward_compat(qapp: QApplication | None = None) -> None:
    app = qapp or _qt_app()
    cloud = CloudGatewayClient("https://api.priswebtool.site")
    dlg = RechargeDialog(cloud, auto_load=False, tier="auto", current_balance=2000.0)
    try:
        dlg._populate_packages(_sample_packages_payload())
        dlg.show()
        app.processEvents()

        notice_txt = dlg.delay_notice_lbl.text()
        assert "温馨提示" in notice_txt
        assert "充值可能有一定延迟" in notice_txt
        assert "玩家交流群" in notice_txt
        assert "问题反馈" in notice_txt
        assert "核验补发" in notice_txt
        assert dlg.delay_notice_lbl.isVisible() is True

        # Backward compatibility: omitting on_feedback_click hides the footer feedback button
        assert dlg.feedback_btn.isVisible() is False
        assert dlg.feedback_btn.isHidden() is True

        # Strict LOL V16.23 Hextech palette: zero Web Admin orange
        all_qss = dlg.styleSheet() + " ".join(w.styleSheet() for w in dlg.findChildren(QWidget))
        assert "#FF5A1F" not in all_qss.upper()
        assert "#101113" not in all_qss.upper()
    finally:
        dlg.close()
        app.processEvents()


def test_recharge_dialog_feedback_button_callback_and_compact_qr_height() -> None:
    app = _qt_app()
    cloud = CloudGatewayClient("https://api.priswebtool.site")
    clicks: list[int] = []
    dlg = RechargeDialog(
        cloud,
        auto_load=False,
        tier="auto",
        current_balance=1000.0,
        on_feedback_click=lambda: clicks.append(1),
    )
    try:
        dlg._populate_packages(_sample_packages_payload())
        dlg.show_created_order(
            {
                "order_no": "HEX-DELAY-001",
                "memo_code": "D3L9",
                "pay_amount_yuan": "9.91",
                "channel_label": "微信扫码支付",
                "credits_amount": 10500,
                "qr_payload": "wxp://hexhelper-delay-test",
            }
        )
        dlg.show()
        app.processEvents()

        assert dlg.height() <= 500, f"RechargeDialog exceeded compact height budget: {dlg.height()}px"
        assert dlg.feedback_btn.isVisible() is True
        assert dlg.feedback_btn.text() == "问题反馈"
        assert dlg.feedback_btn.geometry().right() <= dlg.width()
        assert dlg.close_btn.geometry().right() <= dlg.width()
        assert not dlg.feedback_btn.geometry().intersects(dlg.close_btn.geometry())
        assert dlg.delay_notice_lbl.geometry().bottom() < dlg.order_card.geometry().top()

        dlg.feedback_btn.click()
        app.processEvents()
        assert clicks == [1]
        assert dlg._closed is False
        assert dlg.isVisible() is True
    finally:
        dlg.close()
        app.processEvents()


def test_controller_open_recharge_dialog_wires_modal_feedback_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_qt = _qt_app()
    prev_ed = edition_mod._COMPILED_EDITION
    edition_mod._COMPILED_EDITION = "commercial"
    try:
        monkeypatch.setenv("HEX_EDITION", "commercial")
        monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path / "app_data"))
        monkeypatch.setenv("HEX_CLOUD_API_BASE", "https://api.priswebtool.site")
        monkeypatch.setattr(app_mod, "ScreenCapturer", lambda **_kw: _NoopCapturer())
        monkeypatch.setattr(app_mod, "GlobalHotkeyManager", _NoopHotkeys)
        monkeypatch.setattr(app_mod, "WinRtOcrEngine", lambda *_a, **_kw: None)
        monkeypatch.setattr(app_mod.HexHelperController, "start_async_sync", lambda self: None)
        monkeypatch.setattr(app_mod.HexHelperController, "_telemetry_worker_loop", lambda self: None)

        ctrl = app_mod.HexHelperController(app_qt, show_lookup_on_start=False)
        ctrl._vision_timer.stop()
        ctrl._heartbeat_timer.stop()
        if ctrl._wallet_heartbeat_timer is not None:
            ctrl._wallet_heartbeat_timer.stop()
        if ctrl._startup_update_timer is not None:
            ctrl._startup_update_timer.stop()

        try:
            assert ctrl.cloud_client is not None
            ctrl.cloud_client._session["access_token"] = "tok_test"
            ctrl.cloud_client._session["username"] = "alan_test"
            ctrl.cloud_client._last_wallet = {"balance_credits": 1200.0, "total_recharged_fen": 0, "paid_order_count": 0}
            assert ctrl.cloud_client.is_logged_in is True
            monkeypatch.setattr(
                ctrl.cloud_client,
                "get_packages",
                lambda: _sample_packages_payload(),
            )

            seen_feedback_parents: list[object] = []
            recharge_state_during_feedback: list[tuple[bool, bool]] = []
            feedback_state_after_close: list[bool] = []
            drive_errors: list[BaseException] = []

            class _FakeFeedbackDialog(QDialog):
                def __init__(self, **kwargs) -> None:
                    parent = kwargs.get("parent")
                    super().__init__(parent)
                    seen_feedback_parents.append(parent)
                    self.setModal(True)

                def exec(self) -> int:
                    if seen_feedback_parents and isinstance(seen_feedback_parents[0], RechargeDialog):
                        rd = seen_feedback_parents[0]
                        recharge_state_during_feedback.append((rd._closed, rd.isVisible()))
                    QTimer.singleShot(25, self.accept)
                    return super().exec()

            monkeypatch.setattr(app_mod, "FeedbackDialog", _FakeFeedbackDialog)

            captured_recharge: list[RechargeDialog] = []
            orig_exec = RechargeDialog.exec

            def _wrapped_recharge_exec(self_dlg: RechargeDialog) -> int:
                captured_recharge.append(self_dlg)

                def _drive() -> None:
                    try:
                        assert self_dlg.feedback_btn.isVisible() is True
                        self_dlg.feedback_btn.click()
                        feedback_state_after_close.append(not self_dlg._closed and self_dlg.isVisible())
                    except BaseException as exc:
                        drive_errors.append(exc)
                    finally:
                        QTimer.singleShot(25, self_dlg.accept)

                QTimer.singleShot(30, _drive)
                QTimer.singleShot(3000, self_dlg.reject)
                return orig_exec(self_dlg)

            monkeypatch.setattr(RechargeDialog, "exec", _wrapped_recharge_exec)
            monkeypatch.setattr(app_mod, "PAYMENT_AND_REG_SUSPENDED", False)

            ctrl.open_recharge_dialog()

            assert not drive_errors, f"Modal driver raised: {drive_errors!r}"
            assert len(captured_recharge) == 1
            recharge_dlg = captured_recharge[0]
            assert seen_feedback_parents == [recharge_dlg]
            assert recharge_state_during_feedback == [(False, True)]
            assert feedback_state_after_close == [True]
        finally:
            ctrl.shutdown()
            app_qt.processEvents()
    finally:
        edition_mod._COMPILED_EDITION = prev_ed


def test_v1561_hotfix_version_and_worktree_isolation() -> None:
    assert edition_mod.APP_VERSION == "1.7.1.2"
    assert hex_helper.__version__ == "1.7.1.2"
    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "1.7.1.2"' in pyproject
