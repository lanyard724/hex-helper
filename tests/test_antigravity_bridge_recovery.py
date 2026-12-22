from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

from hex_helper.bridge.agent_bridge import AgentBridgeServer
from hex_helper.config import AppConfig, load_config
from hex_helper.ui.hextech_widgets import HextechModeTab
from hex_helper.ui.theme import display_font


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_dev_load_config_recovers_bridge_enabled_after_commercial_write(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("hex_helper.config.is_commercial_edition", lambda: False)

    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps({"bridge_enabled": False, "coach_mode": "antigravity"}, ensure_ascii=False),
        encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.coach_mode == "antigravity"
    assert cfg.bridge_enabled is True

    # Commercial leftover coach_mode="cloud" falls back to "auto" with bridge_enabled=True in dev edition
    cfg_file.write_text(
        json.dumps({"bridge_enabled": False, "coach_mode": "cloud"}, ensure_ascii=False),
        encoding="utf-8",
    )
    cfg2 = load_config()
    assert cfg2.coach_mode == "auto"
    assert cfg2.bridge_enabled is True


def test_commercial_load_config_still_locks_bridge_disabled(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("hex_helper.config.is_commercial_edition", lambda: True)

    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps({"bridge_enabled": True, "coach_mode": "antigravity"}, ensure_ascii=False),
        encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.bridge_enabled is False
    assert cfg.coach_mode == "cloud"


def test_hextech_mode_tab_expands_width_on_set_text() -> None:
    _ensure_qapp()
    tab = HextechModeTab("常规模式", active=True)
    initial_w = tab.minimumWidth()
    long_label = "26.24 常规模式"
    tab.setText(long_label)
    fm = QFontMetrics(display_font(10, bold=True, letter_spacing=0.6))
    needed_w = fm.horizontalAdvance(long_label) + 24
    assert tab.minimumWidth() > initial_w
    assert tab.minimumWidth() >= needed_w
    assert tab.sizeHint().width() == tab.minimumWidth()

    prism = HextechModeTab("首次必棱彩", active=False)
    prism.setText("26.23 首次必棱彩")
    assert prism.minimumWidth() >= fm.horizontalAdvance("26.23 首次必棱彩") + 24


def test_antigravity_mode_bridge_test_and_status_banner(tmp_path: Path) -> None:
    from hex_helper.app import HexHelperController

    bridge = AgentBridgeServer(bridge_dir=tmp_path / "bridge", port=0)
    results: list[tuple[bool, str]] = []
    banners: list[tuple[bool, str, str]] = []
    drawer_states: list[tuple[bool, str, str]] = []

    fake_ctrl = SimpleNamespace(
        _commercial=False,
        cfg=AppConfig(bridge_enabled=True, coach_mode="antigravity", gemini_api_key=""),
        bridge=bridge,
        _gemini_client=None,
        _is_direct_gemini_active=lambda: False,
        lookup_window=SimpleNamespace(
            set_test_connection_result=lambda ok, msg: results.append((ok, msg)),
            set_coach_online=lambda online, badge_text="", banner_text="": banners.append(
                (online, badge_text, banner_text)
            ),
        ),
        edge_drawer=SimpleNamespace(
            set_coach_online=lambda online, label="", ready_hint="": drawer_states.append(
                (online, label, ready_hint)
            ),
        ),
    )
    fake_ctrl._refresh_coach_online_ui = lambda: HexHelperController._refresh_coach_online_ui(fake_ctrl)  # type: ignore[arg-type]

    try:
        # Before heartbeat: bridge auto-starts on test, reports listening without Gemini API key error
        HexHelperController._on_test_gemini_connection(fake_ctrl, fake_ctrl.cfg)  # type: ignore[arg-type]
        assert bridge.is_running is True
        assert results[-1][0] is False
        assert "Gemini API Key" not in results[-1][1]
        assert "已监听" in results[-1][1]
        assert "Gemini API Key" not in banners[-1][2]
        assert "等待 Antigravity 轮巡连接" in banners[-1][2]

        # After heartbeat: reports online
        bridge.touch_heartbeat()
        HexHelperController._on_test_gemini_connection(fake_ctrl, fake_ctrl.cfg)  # type: ignore[arg-type]
        assert results[-1][0] is True
        assert "心跳在线" in results[-1][1]
        assert banners[-1][0] is True
        assert "在线已联通" in banners[-1][2]
    finally:
        bridge.stop()
