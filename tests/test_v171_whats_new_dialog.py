"""Tests for post-update What's New release notes storage, gating, and Hextech dialog."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from hex_helper.cloud.release_notes import (
    CACHED_RELEASE_NOTES_FILENAME,
    PENDING_UPDATE_NOTES_FILENAME,
    has_pending_update_notes_for,
    is_version_newer,
    resolve_release_notes,
    save_pending_update_notes,
    should_show_whats_new,
)
from hex_helper.config import AppConfig, load_config, save_config
from hex_helper.ui.whats_new_dialog import WhatsNewDialog


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_should_show_whats_new_gating_rules() -> None:
    assert is_version_newer("1.7.1", "1.7.0") is True
    assert is_version_newer("1.7.1+abc123", "1.7.0") is True
    assert is_version_newer("1.7.1", "1.7.1") is False
    assert is_version_newer("1.7.0", "1.7.1") is False

    # Fresh install stays silent.
    assert should_show_whats_new("", "1.7.1", has_pending_notes=False, first_run_completed=False) is False
    # Existing pre-feature user upgrading from <=1.7.0 (no last_seen_version yet) sees notes once.
    assert should_show_whats_new("", "1.7.1", has_pending_notes=False, first_run_completed=True) is True
    # Normal upgrade shows.
    assert should_show_whats_new("1.7.0", "1.7.1", has_pending_notes=False, first_run_completed=True) is True
    # Updater pending notes override missing config flag.
    assert should_show_whats_new("1.7.0", "1.7.1", has_pending_notes=True, first_run_completed=False) is True
    # Same version or downgrade never auto-pops.
    assert should_show_whats_new("1.7.1", "1.7.1", has_pending_notes=True, first_run_completed=True) is False
    assert should_show_whats_new("1.7.2", "1.7.1", has_pending_notes=False, first_run_completed=True) is False


def test_dual_source_pending_cached_and_bundled_notes(tmp_path: Path) -> None:
    # 1. No pending/cached -> falls back to bundled 1.7.1 release notes.
    title, text, src = resolve_release_notes(tmp_path, "1.7.1", consume_pending=True)
    assert src == "bundled"
    assert "1.7.1" in title
    assert "悠米" in text

    # 2. Updater saves server changelog -> pending wins, caches for replay, and consumes pending file.
    save_pending_update_notes(tmp_path, "1.7.1", "- 服务端公告第一条\n- 服务端公告第二条")
    assert has_pending_update_notes_for(tmp_path, "1.7.1") is True
    assert (tmp_path / PENDING_UPDATE_NOTES_FILENAME).is_file()

    title2, text2, src2 = resolve_release_notes(tmp_path, "1.7.1", consume_pending=True)
    assert src2 == "pending"
    assert "服务端公告第一条" in text2
    assert not (tmp_path / PENDING_UPDATE_NOTES_FILENAME).exists()
    assert (tmp_path / CACHED_RELEASE_NOTES_FILENAME).is_file()

    # 3. Replay reads cached server changelog so button matches post-update popup.
    title3, text3, src3 = resolve_release_notes(tmp_path, "1.7.1", consume_pending=False)
    assert src3 == "cached"
    assert title3 == title2
    assert text3 == text2


def test_config_roundtrip_and_whats_new_dialog_plain_text(tmp_path: Path, qapp: QApplication) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(last_seen_version="1.7.0", safe_no_hotkey_mode=False)
    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    assert loaded.last_seen_version == "1.7.0"
    assert loaded.safe_no_hotkey_mode is False

    dlg = WhatsNewDialog("1.7.1", "- <b>safe</b>\n- 优化体验")
    assert "1.7.1" in dlg.windowTitle()
    assert dlg.ok_btn.text() == "知道了"
    dlg.close()


def test_startup_defers_whats_new_during_active_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hex_helper import app as app_mod

    ctrl = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    ctrl._stop_event = MagicMock()
    ctrl._stop_event.is_set.return_value = False
    ctrl.data_dir = tmp_path
    ctrl.cfg = AppConfig(first_run_completed=True, last_seen_version="1.7.0")
    ctrl._deferred_whats_new = None
    ctrl._whats_new_dialog_open = False
    ctrl._is_in_active_match = lambda: True  # type: ignore[method-assign]
    opened: list[tuple[str, str]] = []
    ctrl._open_whats_new_dialog = lambda *, title="", changelog="": opened.append((title, changelog))  # type: ignore[method-assign]
    monkeypatch.setattr(app_mod, "save_config", lambda _c: tmp_path / "config.json")

    ctrl._maybe_show_whats_new_on_startup()
    assert opened == []
    assert ctrl._deferred_whats_new is not None

    # Returning to lobby flushes the deferred popup and persists last_seen_version.
    ctrl._is_in_active_match = lambda: False  # type: ignore[method-assign]
    ctrl._flush_deferred_whats_new()
    assert len(opened) == 1
    assert ctrl._deferred_whats_new is None
    assert ctrl.cfg.last_seen_version == app_mod.APP_VERSION


def test_current_app_version_has_bundled_release_notes() -> None:
    from hex_helper.cloud.release_notes import load_bundled_release_notes, normalize_version_str
    from hex_helper.edition import APP_VERSION

    ver = normalize_version_str(APP_VERSION)
    title, text = load_bundled_release_notes(ver)
    assert ver in title
    assert text.strip() != "", f"Missing bundled release_notes.json entry for APP_VERSION={ver}"

