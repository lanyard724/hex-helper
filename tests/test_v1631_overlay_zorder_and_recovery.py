"""v1.6.3.1 regression tests: DWM Z-order recovery, RCLIENT exclusion, drawer isolation, wake IPC, & visibility telemetry."""

from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication

import hex_helper
from hex_helper import app as app_mod
from hex_helper import edition as edition_mod
from hex_helper.app import GameState, HexHelperController, HexStateMachine
from hex_helper.config import AppConfig
from hex_helper.data.provider import AugmentInfo
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.ui import win32_window as w32
from hex_helper.vision import capture as capture_mod
from hex_helper.vision import click_tracker as click_mod
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.detector import DetectedCard


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


class _FakeOverlay:
    def __init__(
        self,
        hwnd: int = 2001,
        *,
        visible: bool = True,
        expanded: bool = True,
        text_input_active: bool = False,
        allow_screen_recording: bool = False,
    ) -> None:
        self._hwnd = hwnd
        self._visible = visible
        self.is_expanded = expanded
        self._text_input_active = text_input_active
        self._allow_screen_recording = allow_screen_recording
        self._coach_pending = False
        self.show_calls = 0
        self.hide_calls = 0
        self.expand_calls: list[bool] = []
        self.screen_calls: list[Any] = []
        self.render_calls: list[Any] = []

    def isVisible(self) -> bool:
        return self._visible

    def internalWinId(self) -> int:
        return self._hwnd

    def winId(self) -> int:
        return self._hwnd

    def show_overlay(self) -> None:
        self._visible = True
        self.show_calls += 1

    def show(self) -> None:
        self._visible = True
        self.show_calls += 1

    def hide(self) -> None:
        self._visible = False
        self.hide_calls += 1

    def set_expanded(self, val: bool) -> None:
        self.is_expanded = bool(val)
        self.expand_calls.append(bool(val))

    def toggle_expanded(self) -> None:
        self.set_expanded(not self.is_expanded)

    def set_target_screen(self, scr: Any) -> None:
        self.screen_calls.append(scr)

    def render_cards(self, *args: Any, **kwargs: Any) -> None:
        self._visible = True
        self.render_calls.append((args, kwargs))


class _FakeLookup:
    def __init__(self, *, visible: bool = False, minimized: bool = False) -> None:
        self._visible = visible
        self._minimized = minimized
        self.show_normal_calls = 0
        self.show_calls = 0
        self.raise_calls = 0
        self.activate_calls = 0

    def isVisible(self) -> bool:
        return self._visible

    def isMinimized(self) -> bool:
        return self._minimized

    def showNormal(self) -> None:
        self._minimized = False
        self.show_normal_calls += 1

    def show(self) -> None:
        self._visible = True
        self.show_calls += 1

    def raise_(self) -> None:
        self.raise_calls += 1

    def activateWindow(self) -> None:
        self.activate_calls += 1

    def hide(self) -> None:
        self._visible = False


# ---------------------------------------------------------------------------
# 1. Version & Win32 Z-order detection / selective re-raise
# ---------------------------------------------------------------------------


def test_version_bumped_to_1631() -> None:
    assert hex_helper.__version__ == "1.7.1.2"
    assert edition_mod.APP_VERSION == "1.7.1.2"


def test_is_hwnd_below_target_walks_upward_and_guards_cycles(monkeypatch: pytest.MonkeyPatch) -> None:
    # Z-order top -> bottom: 100 (game) -> 200 -> 300 (overlay)
    prev_map = {300: 200, 200: 100, 100: 0}
    fake_u32 = SimpleNamespace(GetWindow=lambda h, cmd: prev_map.get(int(h), 0) if cmd == w32.GW_HWNDPREV else 0)
    monkeypatch.setattr(w32, "_user32", fake_u32)

    assert w32.is_hwnd_below_target(300, 100) is True
    assert w32.is_hwnd_below_target(100, 300) is False
    assert w32.is_hwnd_below_target(300, 300) is False
    assert w32.is_hwnd_below_target(0, 100) is False

    # Cycle safety: 500 -> 501 -> 500 must terminate cleanly and return False
    cyc_map = {500: 501, 501: 500}
    monkeypatch.setattr(w32, "_user32", SimpleNamespace(GetWindow=lambda h, _c: cyc_map.get(int(h), 0)))
    assert w32.is_hwnd_below_target(500, 999, max_steps=16) is False


def test_ensure_overlay_above_target_zero_write_when_topmost_and_reraises_when_buried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(w32.QGuiApplication, "platformName", staticmethod(lambda: "windows"))

    swp_calls: list[tuple[Any, ...]] = []
    style_calls: list[tuple[Any, ...]] = []
    ex_styles: dict[int, int] = {2001: w32.WS_EX_TOPMOST | w32.WS_EX_NOACTIVATE | w32.WS_EX_TOOLWINDOW}
    # Start with overlay ABOVE game (no prev above 2001)
    prev_map: dict[int, int] = {2001: 0, 1001: 2001}
    valid_windows = {1001, 2001}

    fake_u32 = SimpleNamespace(
        IsWindow=lambda h: int(h) in valid_windows,
        GetWindowLongW=lambda h, _idx: ex_styles.get(int(h), 0),
        GetWindow=lambda h, _cmd: prev_map.get(int(h), 0),
        SetWindowPos=lambda *args: (swp_calls.append(args) or 1),
    )
    monkeypatch.setattr(w32, "_user32", fake_u32)
    monkeypatch.setattr(
        w32,
        "apply_overlay_styles",
        lambda widget, click_through=False, force=True, exclude_from_capture=None: (
            style_calls.append((widget, click_through, force, exclude_from_capture)) or 0
        ),
    )

    ov = _FakeOverlay(hwnd=2001, visible=True)

    # Already above game_hwnd -> ZERO Win32 writes
    assert w32.ensure_overlay_above_target(ov, 1001) is False
    assert swp_calls == []
    assert style_calls == []

    # Invalid mock hwnd=1 -> IsWindow returns False -> ZERO Win32 writes
    assert w32.ensure_overlay_above_target(ov, 1) is False
    assert swp_calls == []

    # Simulate DXGI flip: game 1001 is now above overlay 2001 (WS_EX_TOPMOST bit still set!)
    prev_map[2001] = 1001
    prev_map[1001] = 0
    assert w32.ensure_overlay_above_target(ov, 1001) is True
    assert len(swp_calls) == 1
    assert swp_calls[0][0] == 2001
    assert swp_calls[0][1] == w32.HWND_TOPMOST
    assert swp_calls[0][6] == (w32.SWP_NOMOVE | w32.SWP_NOSIZE | w32.SWP_NOACTIVATE)
    assert style_calls == []

    # If SetWindowPos fails (e.g. UIPI), returns False instead of claiming success
    fake_u32.SetWindowPos = lambda *args: 0
    assert w32.ensure_overlay_above_target(ov, 1001) is False

    # If WS_EX_TOPMOST bit was stripped, calls apply_overlay_styles(force=True) preserving click_through & affinity
    ex_styles[2001] = w32.WS_EX_NOACTIVATE
    assert w32.ensure_overlay_above_target(ov, 1001, click_through=True, exclude_from_capture=True) is True
    assert len(style_calls) == 1
    assert style_calls[0] == (ov, True, True, True)


def test_ensure_overlays_above_target_skips_text_input_active_and_preserves_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, int, bool, Any]] = []

    def _fake_ensure(widget: Any, tgt: int, *, click_through: bool = False, exclude_from_capture: Any = None) -> bool:
        calls.append((widget, tgt, click_through, exclude_from_capture))
        return True

    monkeypatch.setattr(w32, "ensure_overlay_above_target", _fake_ensure)

    drawer_typing = _FakeOverlay(hwnd=2001, text_input_active=True)
    combo_rec = _FakeOverlay(hwnd=2002, allow_screen_recording=True)
    aug_badge = _FakeOverlay(hwnd=2003, allow_screen_recording=False)

    raised = w32.ensure_overlays_above_target(
        (("edge_drawer", drawer_typing, False), ("combo_overlay", combo_rec, False), ("augment_overlay", aug_badge, True)),
        1001,
    )
    assert raised == ["combo_overlay", "augment_overlay"]
    assert calls == [
        (combo_rec, 1001, False, False),
        (aug_badge, 1001, True, True),
    ]


# ---------------------------------------------------------------------------
# 2. find_game_window() RCLIENT & browser exclusion
# ---------------------------------------------------------------------------


def test_find_game_window_excludes_rclient_and_matches_riot_window_class(monkeypatch: pytest.MonkeyPatch) -> None:
    # Scenario A: Only LCU RCLIENT ("League of Legends") exists — MUST return None
    windows_a = {
        ("RCLIENT", "League of Legends"): (5001, "RCLIENT"),
        (None, "League of Legends"): (5001, "RCLIENT"),
    }

    def _install_fake_u32(windows: dict[tuple[str | None, str | None], tuple[int, str]]) -> None:
        hwnd_to_cls = {h: cls for (h, cls) in windows.values()}

        def _find(cls: str | None, title: str | None) -> int:
            pair = windows.get((cls, title))
            return pair[0] if pair else 0

        def _get_cls(hwnd: int, buf: Any, _size: int) -> int:
            name = hwnd_to_cls.get(int(hwnd), "")
            buf.value = name
            return len(name)

        monkeypatch.setattr(
            capture_mod,
            "_user32",
            SimpleNamespace(FindWindowW=_find, GetClassNameW=_get_cls),
        )
        monkeypatch.setattr(
            capture_mod,
            "_client_rect_screen",
            lambda h: WindowRect(0, 0, 2560, 1440, int(h)) if h else None,
        )

    _install_fake_u32(windows_a)
    assert capture_mod.find_game_window() is None

    # Scenario B: Browser tab spoof titled "League of Legends (TM) Client" -> rejected by blacklist
    _install_fake_u32({(None, "League of Legends (TM) Client"): (6001, "Chrome_WidgetWin_1")})
    assert capture_mod.find_game_window() is None

    # Scenario C: Real RiotWindowClass (even with localized/empty title via title=None) -> matched!
    _install_fake_u32({("RiotWindowClass", None): (7001, "RiotWindowClass")})
    rect = capture_mod.find_game_window()
    assert rect is not None
    assert rect.hwnd == 7001

    # Scenario D: Non-blacklisted custom class with exact "League of Legends (TM) Client" title -> matched!
    _install_fake_u32({(None, "League of Legends (TM) Client"): (8001, "CustomDXWindow")})
    rect_d = capture_mod.find_game_window()
    assert rect_d is not None
    assert rect_d.hwnd == 8001


# ---------------------------------------------------------------------------
# 3. Drawer close isolation & controller wake / live snapshot / click drain
# ---------------------------------------------------------------------------


def _make_bare_controller() -> HexHelperController:
    """Create a minimal HexHelperController instance via __new__ (matching legacy lightweight test style)."""
    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.cfg = AppConfig()
    ctrl.cfg.combo_overlay_enabled = True
    ctrl.cfg.auto_peek_on_death = True
    ctrl.sm = HexStateMachine()
    ctrl.edge_drawer = _FakeOverlay(hwnd=2001, visible=True, expanded=True)
    ctrl.combo_overlay = _FakeOverlay(hwnd=2002, visible=True, expanded=False)
    ctrl.augment_overlay = _FakeOverlay(hwnd=2003, visible=False, expanded=False)
    ctrl.champ_overlay = _FakeOverlay(hwnd=2004, visible=False, expanded=False)
    ctrl.lookup_window = _FakeLookup(visible=False, minimized=True)
    ctrl._overlays_hidden_by_user = False
    ctrl._combo_hidden_by_user = False
    ctrl._champ_closed_by_user_in_session = False
    ctrl._last_cs = None
    ctrl._devlab_active = False
    ctrl._overlay_vis_tracker = w32.OverlayVisibilityTracker(logging.getLogger("test.v1631"))
    ctrl._mark_overlay_open = lambda *_a, **_kw: None  # type: ignore[method-assign]
    ctrl._mark_overlay_close = lambda *_a, **_kw: None  # type: ignore[method-assign]
    ctrl._is_full_locked = lambda: False  # type: ignore[method-assign]
    ctrl._refresh_combo_plan_view = lambda: None  # type: ignore[method-assign]
    ctrl._refresh_diagnostics = lambda: None  # type: ignore[method-assign]
    ctrl._refresh_non_overlay_hwnds_cache = lambda: None  # type: ignore[method-assign]
    ctrl._refresh_devlab_badge_if_visible = lambda: None  # type: ignore[method-assign]
    ctrl._render_augment_badges = lambda cards, game_rect=None: ctrl.augment_overlay.render_cards(cards, game_rect)  # type: ignore[method-assign]
    return ctrl


def test_drawer_close_isolates_from_augment_and_combo_overlays(monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = _make_bare_controller()
    ctrl.store = SimpleNamespace()  # type: ignore[assignment]
    ctrl._active_hero_id = lambda: "99"  # type: ignore[method-assign]
    ctrl._current_data_band_mode = lambda: "normal"  # type: ignore[method-assign]
    ctrl._effective_my_player = lambda: SimpleNamespace(is_dead=True)  # type: ignore[method-assign]
    monkeypatch.setattr(app_mod, "is_transmute_augment", lambda _aid: False)
    monkeypatch.setattr(app_mod, "is_transformative_augment", lambda *_a, **_kw: True)

    # Close drawer via × button
    ctrl.edge_drawer.set_expanded(False)
    ctrl.edge_drawer.expand_calls.clear()
    ctrl._on_drawer_closed_by_user()
    assert ctrl._drawer_hidden_by_user is True
    assert ctrl._overlays_hidden_by_user is False

    # Transformative pick auto-expand MUST stay suppressed while drawer is hidden by user
    ctrl._maybe_expand_drawer_after_transformative_pick("1001")
    assert ctrl.edge_drawer.expand_calls == []

    # Once _drawer_hidden_by_user is cleared, transformative pick expands as expected
    ctrl._drawer_hidden_by_user = False
    ctrl._maybe_expand_drawer_after_transformative_pick("1001")
    assert ctrl.edge_drawer.expand_calls == [True]

    # F3 restores drawer and clears _drawer_hidden_by_user
    ctrl._drawer_hidden_by_user = True
    ctrl.edge_drawer.hide()
    ctrl._toggle_drawer_hotkey()
    assert ctrl._drawer_hidden_by_user is False
    assert ctrl.edge_drawer.isVisible() is True

    # Tray toggle hides only drawer (not _overlays_hidden_by_user)
    ctrl._toggle_drawer_from_tray()
    assert ctrl._drawer_hidden_by_user is True
    assert ctrl._overlays_hidden_by_user is False
    assert ctrl.edge_drawer.isVisible() is False

    # F9 restores drawer
    ctrl.combo_overlay.set_expanded(False)
    ctrl._toggle_sidebars_hotkey()
    assert ctrl._drawer_hidden_by_user is False
    assert ctrl.edge_drawer.isVisible() is True


def test_f4_toggle_all_unhide_restores_augment_badges_in_picker() -> None:
    ctrl = _make_bare_controller()
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = (
        DetectedCard(0, AugmentInfo("1001", "珠光护手", "prismatic", "技能可暴击"), 0.95, (100, 200, 300, 400), "prismatic"),
    )
    ctrl._drawer_hidden_by_user = True
    ctrl._overlays_hidden_by_user = False

    # First F4 hides all
    ctrl._toggle_all_overlays()
    assert ctrl._overlays_hidden_by_user is True
    assert ctrl.edge_drawer.isVisible() is False
    assert ctrl.combo_overlay.isVisible() is False
    assert ctrl.augment_overlay.isVisible() is False

    # Second F4 restores all including augment_overlay and clears _drawer_hidden_by_user
    ctrl._toggle_all_overlays()
    assert ctrl._overlays_hidden_by_user is False
    assert ctrl._drawer_hidden_by_user is False
    assert ctrl.edge_drawer.isVisible() is True
    assert ctrl.combo_overlay.isVisible() is True
    assert len(ctrl.augment_overlay.render_calls) == 1


def test_external_instance_wake_desktop_and_ingame_foreground(monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = _make_bare_controller()
    ctrl._overlays_hidden_by_user = True
    ctrl._drawer_hidden_by_user = True
    ctrl._combo_hidden_by_user = True
    ctrl._champ_closed_by_user_in_session = True

    # Case 1: Idle / Desktop -> wakes minimized lookup_window and clears all 4 hidden flags
    ctrl.sm.state = GameState.IDLE
    ctrl._on_external_instance_wake()
    assert ctrl._overlays_hidden_by_user is False
    assert ctrl._drawer_hidden_by_user is False
    assert ctrl._combo_hidden_by_user is False
    assert ctrl._champ_closed_by_user_in_session is False
    assert ctrl.lookup_window.show_normal_calls == 1
    assert ctrl.lookup_window.show_calls == 1

    # Case 2: In-game foreground -> MUST NOT open lookup_window; restores & raises overlays above game_hwnd
    ctrl.lookup_window.show_calls = 0
    ctrl.edge_drawer.hide()
    ctrl.combo_overlay.hide()
    ctrl.augment_overlay.hide()
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = (
        DetectedCard(0, AugmentInfo("1001", "珠光护手", "prismatic", "技能可暴击"), 0.95, (100, 200, 300, 400), "prismatic"),
    )
    ctrl._overlays_hidden_by_user = True
    ctrl._drawer_hidden_by_user = True
    ctrl._combo_hidden_by_user = True

    raised_hwnds: list[int] = []
    monkeypatch.setattr(app_mod, "find_game_window", lambda: WindowRect(0, 0, 2560, 1440, hwnd=9001))
    ctrl._is_game_or_overlay_foreground = lambda h: int(h) == 9001  # type: ignore[method-assign]
    ctrl._raise_overlays_above_game = lambda h: raised_hwnds.append(int(h))  # type: ignore[method-assign]

    ctrl._on_external_instance_wake()
    assert ctrl.lookup_window.show_calls == 0
    assert ctrl.edge_drawer.isVisible() is True
    assert ctrl.combo_overlay.isVisible() is True
    assert len(ctrl.augment_overlay.render_calls) == 1
    assert raised_hwnds == [9001]

    # Case 3: In-game foreground while _is_full_locked() -> combo & augment stay locked, drawer still wakes
    ctrl.edge_drawer.hide()
    ctrl.combo_overlay.hide()
    ctrl.augment_overlay.hide()
    ctrl.augment_overlay.render_calls.clear()
    ctrl._is_full_locked = lambda: True  # type: ignore[method-assign]
    ctrl._on_external_instance_wake()
    assert ctrl.edge_drawer.isVisible() is True
    assert ctrl.combo_overlay.isVisible() is False
    assert ctrl.augment_overlay.render_calls == []


def test_real_win32_single_instance_mutex_and_wake_event_roundtrip() -> None:
    suffix = uuid.uuid4().hex[:12]
    mutex_name = f"Local\\HexHelperTest_{suffix}"
    wake_name = w32.derive_wake_event_name(mutex_name)
    assert wake_name == f"{mutex_name}_Wake"

    h_mutex = w32.acquire_single_instance_mutex(mutex_name)
    assert h_mutex is not None and h_mutex > 0
    h_event = None
    try:
        # Duplicate acquire MUST fail (return None)
        assert w32.acquire_single_instance_mutex(mutex_name) is None

        h_event = w32.create_wake_event(wake_name)
        assert h_event is not None and h_event > 0
        assert w32.poll_wake_event(h_event) is False

        assert w32.signal_wake_event(wake_name) is True
        # Auto-reset event: first poll returns True, second returns False
        assert w32.poll_wake_event(h_event) is True
        assert w32.poll_wake_event(h_event) is False
    finally:
        w32.close_win32_handle(h_event)
        w32.close_win32_handle(h_mutex)

    # After closing mutex, re-acquire succeeds
    h_reacq = w32.acquire_single_instance_mutex(mutex_name)
    assert h_reacq is not None and h_reacq > 0
    w32.close_win32_handle(h_reacq)


def test_click_tracker_drain_unfocused_input_and_tick_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # Verify ClickTracker.drain_unfocused_input consumes latched low bit and syncs _was_down
    states = iter([0x8001, 0x0001])
    monkeypatch.setattr(click_mod, "_user32", SimpleNamespace(GetAsyncKeyState=lambda _vk: next(states)))
    ct = click_mod.ClickTracker()
    ct.drain_unfocused_input()
    assert ct._was_down is True
    ct.drain_unfocused_input()
    assert ct._was_down is False

    # Verify _tick_click_sample skips poll() and drains when unfocused
    ctrl = _make_bare_controller()
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = (
        DetectedCard(0, AugmentInfo("1001", "珠光护手", "prismatic", "技能可暴击"), 0.95, (100, 200, 300, 400), "prismatic"),
    )
    drained: list[bool] = []
    polled: list[bool] = []
    ctrl.click_tracker = SimpleNamespace(
        drain_unfocused_input=lambda: drained.append(True),
        poll=lambda *_a, **_kw: (polled.append(True) or None),
        last_clicked_slot=None,
    )  # type: ignore[assignment]
    ctrl._click_timer = SimpleNamespace(stop=lambda: None)  # type: ignore[assignment]
    ctrl._is_game_or_overlay_foreground = lambda _h: False  # type: ignore[method-assign]
    monkeypatch.setattr(app_mod, "find_game_window", lambda: WindowRect(0, 0, 2560, 1440, hwnd=9001))

    ctrl._tick_click_sample()
    assert drained == [True]
    assert polled == []


def test_overlay_visibility_tracker_edge_triggered_and_reraise_cooldown(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(w32, "get_foreground_window_hwnd", lambda: 7777)
    monkeypatch.setattr(w32, "describe_window_class", lambda _h: "WeChatMainWndForPC")

    log = logging.getLogger("test.overlay_vis_tracker")
    trk = w32.OverlayVisibilityTracker(log, reraise_log_interval_s=30.0)

    with caplog.at_level(logging.INFO, logger="test.overlay_vis_tracker"):
        # Steady focused ticks -> 0 logs
        trk.observe(game_hwnd=1001, game_fg=True)
        trk.observe(game_hwnd=1001, game_fg=True)
        assert len(caplog.records) == 0

        # Focus lost -> 1 log with fg_class only (no window title)
        trk.observe(game_hwnd=1001, game_fg=False)
        trk.observe(game_hwnd=1001, game_fg=False)
        assert len(caplog.records) == 1
        assert "game_unfocused" in caplog.records[0].message
        assert "WeChatMainWndForPC" in caplog.records[0].message

        # Focus returned -> 1 log
        trk.observe(game_hwnd=1001, game_fg=True, drawer_hidden_by_user=True)
        assert len(caplog.records) == 2
        assert "game_focused" in caplog.records[1].message
        assert "hidden_drawer=True" in caplog.records[1].message

        # Window lost -> 1 log; re-attached -> 1 log
        trk.observe(game_hwnd=None, game_fg=True)
        trk.observe(game_hwnd=None, game_fg=True)
        trk.observe(game_hwnd=1002, game_fg=True)
        assert len(caplog.records) == 4
        assert "find_game_window=None" in caplog.records[2].message
        assert "game_hwnd=1002" in caplog.records[3].message

        # note_reraise cooldown: t=100 logs, t=101..110 suppressed, t=135 logs with suppressed=2
        assert trk.note_reraise(["edge_drawer"], 1002, now_mono=100.0) is True
        assert trk.note_reraise(["edge_drawer"], 1002, now_mono=101.0) is False
        assert trk.note_reraise(["edge_drawer"], 1002, now_mono=110.0) is False
        assert trk.note_reraise(["edge_drawer"], 1002, now_mono=135.0) is True
        assert "suppressed=2" in caplog.records[-1].message


def test_apply_live_snapshot_restores_augment_overlay_and_handles_missing_game_rect(
    qapp: QApplication,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QAbstractNativeEventFilter
    from hex_helper.vision.capture import CaptureResult

    class _NoopCap:
        backend = "noop"
        consecutive_black_frames = 0

        def grab(self, **_kw: Any) -> CaptureResult:
            return CaptureResult(frame_bgr=None, backend="noop", is_black=True, mean_luma=0.0)

        def close(self) -> None:
            return None

    class _NoopHK(QAbstractNativeEventFilter):
        last_failed_hotkeys: dict[str, int] = {}

        def nativeEventFilter(self, _t: Any, _m: Any) -> tuple[bool, int]:
            return False, 0

        def register(self, *_a: Any, **_kw: Any) -> bool:
            return True

        def unregister_all(self) -> None:
            return None

    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path / "appdata_v1631"))
    monkeypatch.setattr(app_mod, "ScreenCapturer", lambda **_kw: _NoopCap())
    monkeypatch.setattr(app_mod, "GlobalHotkeyManager", _NoopHK)
    monkeypatch.setattr(app_mod, "WinRtOcrEngine", lambda *_a, **_kw: None)
    monkeypatch.setattr(HexHelperController, "start_async_sync", lambda self: None)
    monkeypatch.setattr(HexHelperController, "_telemetry_worker_loop", lambda self: None)

    wake_name = f"Local\\HexHelperCtrlTest_{uuid.uuid4().hex[:10]}_Wake"
    h_wake = w32.create_wake_event(wake_name)
    assert h_wake is not None

    ctrl = HexHelperController(qapp, show_lookup_on_start=False, wake_event_handle=h_wake)
    try:
        ctrl._vision_timer.stop()
        ctrl._heartbeat_timer.stop()
        assert ctrl._wake_timer.isActive() is True

        me = PlayerLiveInfo(
            riot_id="TestPlayer",
            champion_name="Lux",
            raw_champion_name="game_character_displayname_Lux",
            team="ORDER",
            is_dead=False,
            level=6,
            kills=1,
            deaths=0,
            assists=2,
            item_ids=(),
        )
        enemy = PlayerLiveInfo(
            riot_id="Enemy1",
            champion_name="Aatrox",
            raw_champion_name="game_character_displayname_Aatrox",
            team="CHAOS",
            is_dead=False,
            level=6,
            kills=0,
            deaths=1,
            assists=0,
            item_ids=(),
        )

        # Enter IN_GAME with real controller
        monkeypatch.setattr(app_mod, "find_game_window", lambda: WindowRect(0, 0, 2560, 1440, hwnd=4242))
        monkeypatch.setattr(ctrl, "_is_game_or_overlay_foreground", lambda h: int(h) == 4242)
        monkeypatch.setattr(ctrl, "_is_full_locked", lambda: False)
        raised: list[int] = []
        monkeypatch.setattr(ctrl, "_raise_overlays_above_game", lambda h: raised.append(int(h)))

        ctrl._apply_live_snapshot(LiveMatchSnapshot(60.0, me, (me,), (enemy,), 1200.0))
        assert raised == [4242]
        assert ctrl.edge_drawer.isVisible() is True

        # User closes drawer via × -> hides drawer ONLY, does NOT suppress augment_overlay
        ctrl.edge_drawer.hide()
        ctrl._on_drawer_closed_by_user()
        assert ctrl._drawer_hidden_by_user is True
        assert ctrl._overlays_hidden_by_user is False

        # Enter AUGMENT_PICKING while drawer is hidden by user, augment_overlay hidden by transient unfocus
        ctrl.sm.state = GameState.AUGMENT_PICKING
        ctrl.sm.active_cards = (
            DetectedCard(0, AugmentInfo("1001", "珠光护手", "prismatic", "技能可暴击"), 0.95, (100, 200, 300, 400), "prismatic"),
        )
        ctrl.augment_overlay.hide()
        rendered: list[Any] = []
        monkeypatch.setattr(ctrl, "_render_augment_badges", lambda cards, game_rect=None: rendered.append((cards, game_rect)))

        # First: game_rect=None with death peek MUST NOT crash, MUST keep drawer hidden, and MUST restore augment_overlay
        me_dead = PlayerLiveInfo(
            riot_id="TestPlayer",
            champion_name="Lux",
            raw_champion_name="game_character_displayname_Lux",
            team="ORDER",
            is_dead=True,
            level=6,
            kills=1,
            deaths=1,
            assists=2,
            item_ids=(),
        )
        monkeypatch.setattr(app_mod, "find_game_window", lambda: None)
        monkeypatch.setattr(app_mod, "is_game_window_minimized", lambda: False)
        ctrl._apply_live_snapshot(LiveMatchSnapshot(120.0, me_dead, (me_dead,), (enemy,), 1400.0))
        assert ctrl.edge_drawer.isVisible() is False
        assert len(rendered) == 1

        # Minimized game (find_game_window=None & is_game_window_minimized=True) MUST auto-hide overlays
        ctrl.edge_drawer.show_overlay()
        ctrl.combo_overlay.show_overlay()
        ctrl.augment_overlay.show()
        monkeypatch.setattr(app_mod, "is_game_window_minimized", lambda: True)
        ctrl._apply_live_snapshot(LiveMatchSnapshot(125.0, me_dead, (me_dead,), (enemy,), 1400.0))
        assert ctrl.edge_drawer.isVisible() is False
        assert ctrl.combo_overlay.isVisible() is False
        assert ctrl.augment_overlay.isVisible() is False
        monkeypatch.setattr(app_mod, "is_game_window_minimized", lambda: False)

        # Second: external wake event signaled via real Win32 Named Event -> poll triggers _on_external_instance_wake
        woken: list[bool] = []
        monkeypatch.setattr(ctrl, "_on_external_instance_wake", lambda: woken.append(True))
        assert w32.signal_wake_event(wake_name) is True
        ctrl._poll_external_wake_event()
        assert woken == [True]
    finally:
        for attr in ("edge_drawer", "combo_overlay", "champ_overlay", "augment_overlay", "lookup_window"):
            w = getattr(ctrl, attr, None)
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass
        ctrl.shutdown()
        assert ctrl._wake_timer.isActive() is False
        w32.close_win32_handle(h_wake)
        qapp.processEvents()


def test_capture_null_foreground_and_minimized_game_window_auto_hide(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Win32 NULL HWND (None via wintypes.HWND) MUST NOT raise TypeError
    fake_null_fg = SimpleNamespace(
        GetForegroundWindow=lambda: None,
        IsWindow=lambda _h: True,
        IsIconic=lambda _h: False,
        GetWindowThreadProcessId=lambda _h, _p: 0,
    )
    monkeypatch.setattr(capture_mod, "_user32", fake_null_fg)
    assert capture_mod.is_hwnd_foreground(4242) is False
    assert capture_mod.is_game_or_overlay_foreground(4242) is False

    # 2. is_game_window_minimized() returns True ONLY for iconic RiotWindowClass, NOT iconic RCLIENT
    monkeypatch.setattr(
        capture_mod,
        "_user32",
        SimpleNamespace(
            FindWindowW=lambda cls, title: 5001 if (cls is None and title == "League of Legends") else 0,
            GetClassNameW=lambda _h, buf, _sz: (setattr(buf, "value", "RCLIENT") or 7),
            IsIconic=lambda h: int(h) == 5001,
        ),
    )
    assert capture_mod.is_game_window_minimized() is False

    monkeypatch.setattr(
        capture_mod,
        "_user32",
        SimpleNamespace(
            FindWindowW=lambda cls, _t: 7001 if cls == "RiotWindowClass" else 0,
            GetClassNameW=lambda _h, buf, _sz: (setattr(buf, "value", "RiotWindowClass") or 15),
            IsIconic=lambda h: int(h) == 7001,
        ),
    )
    assert capture_mod.is_game_window_minimized() is True

    # 3. _tick_click_sample drains and skips poll when game is minimized (find_game_window=None, minimized=True)
    ctrl = _make_bare_controller()
    ctrl.sm.state = GameState.AUGMENT_PICKING
    ctrl.sm.active_cards = (
        DetectedCard(0, AugmentInfo("1001", "珠光护手", "prismatic", "技能可暴击"), 0.95, (100, 200, 300, 400), "prismatic"),
    )
    drained: list[bool] = []
    polled: list[bool] = []
    ctrl.click_tracker = SimpleNamespace(
        drain_unfocused_input=lambda: drained.append(True),
        poll=lambda *_a, **_kw: (polled.append(True) or None),
        last_clicked_slot=None,
    )  # type: ignore[assignment]
    ctrl._click_timer = SimpleNamespace(stop=lambda: None)  # type: ignore[assignment]
    monkeypatch.setattr(app_mod, "find_game_window", lambda: None)
    monkeypatch.setattr(app_mod, "is_game_window_minimized", lambda: True)
    ctrl._tick_click_sample()
    assert drained == [True]
    assert polled == []


def test_win32_stale_overlay_hwnd_and_signed_click_drain_and_main_handle_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Stale ov_hwnd (IsWindow(ov_hwnd)==False) and non-numeric target_hwnd return False / []
    monkeypatch.setattr(w32.QGuiApplication, "platformName", staticmethod(lambda: "windows"))
    style_calls: list[Any] = []
    monkeypatch.setattr(
        w32,
        "_user32",
        SimpleNamespace(IsWindow=lambda h: int(h) == 1001, GetWindowLongW=lambda _h, _i: 0),
    )
    monkeypatch.setattr(w32, "apply_overlay_styles", lambda *a, **kw: (style_calls.append((a, kw)) or 0))
    stale_ov = _FakeOverlay(hwnd=9999, visible=True)
    assert w32.ensure_overlay_above_target(stale_ov, 1001) is False
    assert style_calls == []
    assert w32.ensure_overlays_above_target((("edge_drawer", stale_ov, False),), "invalid") == []  # type: ignore[arg-type]

    # 2. Signed negative GetAsyncKeyState (-32767 / -32768) in ClickTracker.drain_unfocused_input
    states = iter([-32767, -32768, 1, 0])
    monkeypatch.setattr(click_mod, "_user32", SimpleNamespace(GetAsyncKeyState=lambda _vk: next(states)))
    ct = click_mod.ClickTracker()
    ct.drain_unfocused_input()
    assert ct._was_down is True
    ct.drain_unfocused_input()
    assert ct._was_down is True
    ct.drain_unfocused_input()
    assert ct._was_down is False
    ct.drain_unfocused_input()
    assert ct._was_down is False

    # 3. main.main() closes BOTH wake_event and mutex on startup failure and signals on duplicate launch
    from PySide6 import QtWidgets as qtw
    from hex_helper import main as main_mod

    closed_handles: list[int] = []
    signaled_names: list[str] = []

    class _FakeQApp:
        @staticmethod
        def setHighDpiScaleFactorRoundingPolicy(*_a: Any) -> None:
            return None

        def setWindowIcon(self, *_a: Any) -> None:
            return None

        def setQuitOnLastWindowClosed(self, *_a: Any) -> None:
            return None

        def exec(self) -> int:
            return 0

    class _QAppFactory(_FakeQApp):
        def __new__(cls, *_a: Any, **_kw: Any) -> _FakeQApp:
            return _FakeQApp()

    monkeypatch.setattr(qtw, "QApplication", _QAppFactory)
    monkeypatch.setattr(main_mod, "_setup_logging", lambda: None)
    monkeypatch.setattr(main_mod, "_show_fatal_box", lambda *_a: None)
    monkeypatch.setattr(w32, "create_wake_event", lambda _name: 222)
    monkeypatch.setattr(w32, "signal_wake_event", lambda name: (signaled_names.append(str(name)) or True))
    monkeypatch.setattr(w32, "close_win32_handle", lambda h: closed_handles.append(int(h)) if h else None)
    monkeypatch.setattr(main_mod, "load_config", lambda *_a, **_kw: AppConfig())
    monkeypatch.setattr(
        main_mod,
        "run_windows_preflight",
        lambda *_a, **_kw: SimpleNamespace(lol_install=None, all_critical_ok=True),
    )
    monkeypatch.setattr(main_mod, "save_config", lambda *_a, **_kw: None)

    # 3a. Duplicate instance -> signals wake event and exits 0 without creating controller
    monkeypatch.setattr(main_mod, "_acquire_single_instance_mutex", lambda _name=None: None)
    assert main_mod.main(["--no-wizard"]) == 0
    assert len(signaled_names) == 1 and signaled_names[0].endswith("_Wake")

    # 3b. Primary instance with startup exception -> closes BOTH wake_event (222) and mutex (111)
    monkeypatch.setattr(main_mod, "_acquire_single_instance_mutex", lambda _name=None: 111)
    monkeypatch.setattr(
        app_mod,
        "HexHelperController",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    rc = main_mod.main(["--no-wizard"])
    assert rc == 1
    assert closed_handles == [222, 111]
