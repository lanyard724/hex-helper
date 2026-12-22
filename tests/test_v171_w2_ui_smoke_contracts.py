"""UI contract & wiring smoke tests for HexHelper v1.7.1 W2 components."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from hex_helper.app import HexHelperController
from hex_helper.config import AppConfig, HotkeyConfig, RecapVisibilityOptions
from hex_helper.data.hero_insights import get_hero_skill_order
from hex_helper.data.recap_models import MatchRecapData
from hex_helper.scoring.trap_warnings import SlotAlternativeRec, TrapWarningRec
from hex_helper.ui.match_recap_card import RECAP_TEMPLATES, render_match_recap_image
from hex_helper.ui.recap_percentile_badge import TEMPLATE_SAFE_CORNERS, stamp_recap_percentile_badge
from hex_helper.ui.safe_quick_bar import ElevationWarningBanner, SafeQuickBar
from hex_helper.ui.tactical_hints_widgets import (
    SkillOrderChip,
    SlotAlternativesPopover,
    TrapWarningsBar,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_safe_no_hotkey_mode_makes_zero_register_calls(qapp: QApplication) -> None:
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.cfg = AppConfig(hotkeys=HotkeyConfig(), safe_no_hotkey_mode=True)
    ctrl.hotkeys = MagicMock()
    ctrl._hotkey_os_occupied = {"toggle_drawer": "occupied"}
    res = ctrl._reload_hotkeys()
    assert res == {}
    ctrl.hotkeys.unregister_all.assert_called_once()
    ctrl.hotkeys.register.assert_not_called()


def test_safe_quick_bar_and_elevation_banner_contracts(qapp: QApplication) -> None:
    hits: list[str] = []
    bar = SafeQuickBar(
        on_toggle_drawer=lambda: hits.append("drawer"),
        on_call_coach=lambda: hits.append("coach"),
        on_calibrate=lambda: hits.append("calibrate"),
        on_open_lookup=lambda: hits.append("lookup"),
    )
    assert bool(bar.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
    bar.btn_drawer.click()
    bar.btn_coach.click()
    bar.btn_calibrate.click()
    bar.btn_lookup.click()
    assert hits == ["drawer", "coach", "calibrate", "lookup"]

    banner = ElevationWarningBanner()
    assert "管理员" in banner.warning_text()
    dismissed: list[bool] = []
    banner.dismissed.connect(lambda: dismissed.append(True))
    banner.dismiss()
    assert dismissed == [True]


def test_skill_order_chip_trap_bar_and_alternatives_popover(qapp: QApplication) -> None:
    order = get_hero_skill_order("1")  # Annie
    chip = SkillOrderChip()
    chip.set_skill_order(order, player_level=3, compact_in_game=True)
    if order is not None:
        assert chip.is_expanded() is True
        assert order.max_order in chip.display_text()
        chip.set_skill_order(order, player_level=10, compact_in_game=True)
        assert chip.is_expanded() is False
        chip.toggle_expanded()
        assert chip.is_expanded() is True
    chip.set_skill_order(None)
    assert chip.isHidden()

    bar = TrapWarningsBar()
    assert bar.isHidden()
    warns = (
        TrapWarningRec("3091", "智慧末刃", "3156", "饮魔刀", "重AP局改选饮魔刀盾", "high"),
        TrapWarningRec("3153", "破败", "3036", "多米尼克", "高甲局破败被大幅减伤", "medium"),
    )
    bar.set_warnings(warns)
    assert not bar.isHidden()
    assert bar.is_expanded() is False
    assert bar.maximumHeight() <= 24 or bar.height() <= 24
    bar.toggle_expanded()
    assert bar.is_expanded() is True

    pop = SlotAlternativesPopover()
    assert bool(pop.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
    alts = (
        SlotAlternativeRec("3031", "无尽之刃", "高伤爆发", 5.0, 3400, "常规核心"),
        SlotAlternativeRec("3036", "多米尼克", "打坦穿甲", 4.6, 3000, "敌前排多"),
    )
    pop.set_alternatives(alts)
    assert pop.alternative_count() == 2


def test_recap_percentile_badge_covers_all_templates_and_respects_toggle(qapp: QApplication) -> None:
    assert set(RECAP_TEMPLATES.keys()) == set(TEMPLATE_SAFE_CORNERS.keys())
    recap = MatchRecapData(
        hero_id="222",
        hero_name="金克丝",
        won=1,
        kda="12/4/15",
        duration_s=900,
        damage_dealt=42000,
        damage_taken=18000,
        heal_and_shield=0,
    )
    img_on = render_match_recap_image(recap, visibility=RecapVisibilityOptions(show_percentile_badge=True))
    img_off = render_match_recap_image(recap, visibility=RecapVisibilityOptions(show_percentile_badge=False))
    assert not img_on.isNull() and not img_off.isNull()
    assert img_on.size() == img_off.size()
    # Confirm badge actually painted pixels (enabled != disabled)
    assert img_on.constBits().tobytes() != img_off.constBits().tobytes()

    # Missing hero gracefully leaves image untouched
    blank = QImage(400, 240, QImage.Format.Format_ARGB32)
    blank.fill(0xFF040E1A)
    before = blank.constBits().tobytes()
    out = stamp_recap_percentile_badge(blank, hero_id="999999", dpm=1000.0, enabled=True)
    assert out.constBits().tobytes() == before


def test_audit_ui_contracts_safe_probe_and_popover_lifecycle(qapp: QApplication) -> None:
    from hex_helper.config import HotkeyConfig
    from hex_helper.ui.edge_drawer import EdgeBuildDrawer
    from hex_helper.ui.hotkey_settings import HotkeySettingsDialog

    probe_calls: list[str] = []
    dlg = HotkeySettingsDialog(
        initial_hotkeys=HotkeyConfig(),
        probe_available=lambda key: (probe_calls.append(key) or True, ""),
        safe_no_hotkey_mode=True,
    )
    dlg._on_hotkey_captured("toggle_drawer", "Ctrl+Alt+H")
    assert probe_calls == []
    dlg.close()

    pop = SlotAlternativesPopover()
    pop.set_screen_recording_allowed(True)
    assert pop._allow_screen_recording is True
    pop.set_screen_recording_allowed(False)
    assert pop._allow_screen_recording is False
    pop.close()

    drawer = EdgeBuildDrawer()
    drawer.slot_alts_popover.set_alternatives(
        (
            SlotAlternativeRec("3031", "无尽之刃", "高伤爆发", 5.0, 3400, "常规核心"),
            SlotAlternativeRec("3036", "多米尼克", "打坦穿甲", 4.6, 3000, "敌前排多"),
        )
    )
    drawer.set_expanded(True)
    drawer.slot_alts_popover.show_near(drawer.slot_alts_btn)
    assert drawer.slot_alts_popover.isVisible()
    drawer.set_expanded(False)
    assert not drawer.slot_alts_popover.isVisible()
    drawer.refresh_match_view(
        None, None, [], (), 0.0, None, [], next_plan=None, player_level=8
    )
    assert drawer._my_level == 8
    drawer.close()
