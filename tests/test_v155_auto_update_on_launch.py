"""Tests for v1.5.5 launch auto-update execution and active-match deferral."""

from __future__ import annotations

from pathlib import Path
import time

import pytest
from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication, QDialog

import hex_helper.app as app_mod
import hex_helper.edition as edition_mod
from hex_helper.app import GameState
from hex_helper.cloud.updater import UpdateInfo, UpdateVerificationError
from hex_helper.ui.account_dialogs import UpdatePromptDialog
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


def _sample_update_info(*, force: bool = False) -> UpdateInfo:
    return UpdateInfo(
        current_version="1.5.4",
        latest_version="1.5.5",
        update_available=True,
        force_update=force,
        min_supported_version="1.3.0",
        download_url="https://example.invalid/HexHelper_v1.5.5_win64_patch.zip",
        sha256="c" * 64,
        file_size=1024 * 1024,
        changelog="v1.5.5 自动更新测试",
    )


def test_update_prompt_dialog_auto_downloads_and_accepts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_qt = _qt_app()
    info = _sample_update_info(force=False)
    expected_art = tmp_path / "HexHelper_v1.5.5_win64_patch.zip"
    expected_art.write_bytes(b"PK-fake-zip")

    def _fake_download(_info, _dest_dir, *, base_url="", progress_cb=None, timeout_s=120.0):
        if progress_cb is not None:
            progress_cb(512 * 1024, 1024 * 1024)
            progress_cb(1024 * 1024, 1024 * 1024)
        return expected_art

    monkeypatch.setattr("hex_helper.ui.account_dialogs.download_and_verify_update", _fake_download)

    dlg = UpdatePromptDialog(info, "https://api.priswebtool.site", tmp_path / "dl")
    try:
        dlg.schedule_auto_download()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and dlg.result() != int(QDialog.DialogCode.Accepted):
            app_qt.processEvents()
            time.sleep(0.02)
        app_qt.processEvents()
        assert dlg.result() == int(QDialog.DialogCode.Accepted)
        assert dlg.downloaded_artifact_path == expected_art
        assert dlg.progress_bar.value() == 100
    finally:
        dlg.close()
        app_qt.processEvents()


def test_update_prompt_dialog_auto_download_failure_recovers_retry_button(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_qt = _qt_app()
    info = _sample_update_info(force=False)

    def _fail_download(*_a, **_kw):
        raise UpdateVerificationError("网络超时：无法拉取增量更新")

    monkeypatch.setattr("hex_helper.ui.account_dialogs.download_and_verify_update", _fail_download)

    dlg = UpdatePromptDialog(info, "https://api.priswebtool.site", tmp_path / "dl")
    try:
        dlg.schedule_auto_download()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (
            dlg.download_btn.text() != "重试下载并更新" or not dlg.download_btn.isEnabled()
        ):
            app_qt.processEvents()
            time.sleep(0.02)
        app_qt.processEvents()
        assert dlg.download_btn.isEnabled() is True
        assert dlg.download_btn.text() == "重试下载并更新"
        assert dlg.later_btn.isEnabled() is True
        assert dlg.downloaded_artifact_path is None
    finally:
        dlg.close()
        app_qt.processEvents()


def test_controller_defers_optional_update_during_active_match_and_flushes_in_idle(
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
            prompted: list[str] = []
            monkeypatch.setattr(ctrl, "_prompt_update_dialog", lambda ui: prompted.append(ui.latest_version))

            info = _sample_update_info(force=False)
            ctrl.sm.state = GameState.IN_GAME
            ctrl._apply_service_lock_and_update(
                {"locked": False, "reason": ""},
                info,
                from_manual_check=False,
            )
            assert prompted == []
            assert ctrl._deferred_update_info is not None
            assert ctrl._deferred_update_info.latest_version == "1.5.5"
            assert "本局结束后自动更新" in ctrl.lookup_window.update_status_lbl.text()

            # Calling flush while still in match MUST remain deferred
            ctrl._flush_deferred_update()
            assert prompted == []
            assert ctrl._deferred_update_info is not None

            # Once back to IDLE (post-match), flush triggers auto-update dialog once
            ctrl.sm.state = GameState.IDLE
            ctrl._flush_deferred_update()
            assert prompted == ["1.5.5"]
            assert ctrl._deferred_update_info is None
        finally:
            ctrl.shutdown()
            app_qt.processEvents()
    finally:
        edition_mod._COMPILED_EDITION = prev_ed
