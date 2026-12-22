"""Tests for v1.6.1 HexHelperController app integration chains (Task 6)."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication

import hex_helper.app as app_mod
from hex_helper.data.augment_mechanics import get_augment_short_mechanic
from hex_helper.data.provider import AugmentInfo, CoreBuild, HeroAugmentStat, HeroStat, ItemRecStat, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.vision.capture import CaptureResult, WindowRect
from hex_helper.vision.detector import DetectedCard
from hex_helper.vision.worker import VisionFrameOutput


class _NoopCapturer:
    backend = "noop"
    consecutive_black_frames = 0

    def grab(self, **_kw) -> CaptureResult:
        return CaptureResult(frame_bgr=None, backend="noop", is_black=True, mean_luma=0.0)

    def close(self) -> None:
        return None


class _NoopHotkeys(QAbstractNativeEventFilter):
    def __init__(self, *_args, **_kwargs) -> None:
        super().__init__()

    def nativeEventFilter(self, _event_type, _message):  # noqa: N802
        return False, 0

    def register(self, *_args, **_kwargs) -> None:
        return None

    def unregister_all(self) -> None:
        return None


def _qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _patch_headless(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setattr(app_mod, "ScreenCapturer", lambda **_kw: _NoopCapturer())
    monkeypatch.setattr(app_mod, "GlobalHotkeyManager", _NoopHotkeys)
    monkeypatch.setattr(app_mod, "WinRtOcrEngine", lambda *_a, **_kw: None)
    monkeypatch.setattr(app_mod.HexHelperController, "start_async_sync", lambda self: None)
    monkeypatch.setattr(app_mod.HexHelperController, "_telemetry_worker_loop", lambda self: None)
    monkeypatch.setattr(
        app_mod,
        "find_game_window",
        lambda: WindowRect(hwnd=1, left=0, top=0, width=2560, height=1440),
    )
    monkeypatch.setattr(app_mod, "is_hwnd_foreground", lambda _hwnd: True)


def _seed_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(cache_dir=tmp_path / "cache", fetcher=lambda _u: b"{}")
    static.items = {
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130}, "", "complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100}, "", "complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3600, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70}, "", "complete_equipment"),
        "3085": ItemStaticInfo("3085", "卢安娜的飓风", 2650, ("AttackSpeed", "CriticalStrike"), {}, "", "complete_equipment"),
        "3110": ItemStaticInfo("3110", "冰霜之心", 2500, ("Armor", "Mana"), {"FlatArmorMod": 75}, "", "complete_equipment"),
    }
    store = DataStore(static)
    store._heroes = {
        "99": HeroStat("99", "拉克丝", "光辉女郎", 80000, 41600, 0.52, 0.08, 12),
        "222": HeroStat("222", "金克丝", "暴走萝莉", 90000, 46800, 0.52, 0.09, 10),
        "412": HeroStat("412", "锤石", "魂锁典狱长", 50000, 25000, 0.50, 0.05, 30),
        "266": HeroStat("266", "亚托克斯", "暗裔剑魔", 60000, 30000, 0.50, 0.06, 25),
    }
    store._augments = {
        "3116": AugmentInfo("3116", "将他们放倒倒倒", "gold"),
        "3051": AugmentInfo("3051", "蓝色屏障", "gold"),
        "3039": AugmentInfo("3039", "拯救", "gold"),
    }
    store._hero_augments = {
        "99": {
            "3116": HeroAugmentStat("3116", 6000, 3480, 0.58, False),
            "3051": HeroAugmentStat("3051", 5000, 2600, 0.52, False),
            "3039": HeroAugmentStat("3039", 4000, 1920, 0.48, False),
        }
    }
    store._core_builds = {
        "99": [CoreBuild(("6655", "3089"), True, 12000, 6240, 0.52, 0.4)],
        "222": [CoreBuild(("3031", "3085"), True, 15000, 7950, 0.53, 0.45)],
        "412": [CoreBuild(("3110",), True, 8000, 4080, 0.51, 0.35)],
    }
    store._item_recs = {
        "99": {"6655": ItemRecStat("6655", 10000, 5200, 0.52, False)},
        "222": {"3031": ItemRecStat("3031", 12000, 6480, 0.54, False)},
        "412": {"3110": ItemRecStat("3110", 6000, 3060, 0.51, False)},
    }
    store._hero_name_index = {
        "拉克丝": "99",
        "lux": "99",
        "金克丝": "222",
        "jinx": "222",
        "锤石": "412",
        "thresh": "412",
        "亚托克斯": "266",
        "aatrox": "266",
    }
    return store


def test_manual_hero_override_ally_rebind_and_match_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    qapp = _qt_app()
    _patch_headless(monkeypatch, tmp_path)
    store = _seed_store(tmp_path)
    ctrl = app_mod.HexHelperController(qapp, show_lookup_on_start=False)
    try:
        ctrl._vision_timer.stop()
        ctrl._heartbeat_timer.stop()
        ctrl.store = store
        ctrl.edge_drawer.populate_catalogs(store, [])

        me = PlayerLiveInfo("me#1", "拉克丝", "Lux", "ORDER", False, 6, 1, 0, 2, ("3089", "6655"))
        ally_jinx = PlayerLiveInfo("ally#2", "金克丝", "Jinx", "ORDER", True, 7, 2, 3, 1, ("3031", "3085"))
        enemy = PlayerLiveInfo("en#1", "亚托克斯", "Aatrox", "CHAOS", False, 6, 1, 1, 0, ())
        snap = LiveMatchSnapshot(180.0, me, (me, ally_jinx), (enemy,), 1900.0)

        ctrl._apply_live_snapshot(snap)
        assert ctrl._active_hero_id() == "99"

        # Switching to ally hero ("222") persists across polls and rebinds items/is_dead
        ctrl._on_manual_hero("222")
        ctrl._apply_live_snapshot(snap)
        assert ctrl.sm.manual_hero_override == "222"
        assert ctrl._active_hero_id() == "222"
        eff_me = ctrl._effective_my_player(snap)
        assert eff_me is ally_jinx
        assert eff_me.item_ids == ("3031", "3085")
        assert ctrl.edge_drawer._is_player_dead is True

        # Switching to a non-ally hero ("412") changes hero_id only WITHOUT leaking ally items
        ctrl._on_manual_hero("412")
        ctrl._apply_live_snapshot(snap)
        assert ctrl._active_hero_id() == "412"
        assert ctrl._effective_my_player(snap) is me
        assert ctrl._effective_my_player(snap).item_ids == ("3089", "6655")

        # Selecting "__auto__" restores live-detected hero
        ctrl._on_manual_hero("__auto__")
        assert ctrl.sm.manual_hero_override is None
        assert ctrl._active_hero_id() == "99"

        # Override persists in match, then match end resets both override and hero_combo index to 0
        ctrl.edge_drawer.hero_combo.setCurrentIndex(1)
        ctrl._on_manual_hero("222")
        ctrl._finalize_match_eog(phase="EndOfGame", eog_source="test")
        assert ctrl.sm.manual_hero_override is None
        assert ctrl.edge_drawer.hero_combo.currentIndex() == 0

        # Starting a new match also clears any leftover manual override and hero_combo
        ctrl.edge_drawer.hero_combo.setCurrentIndex(1)
        ctrl.sm.manual_hero_override = "412"
        ctrl._apply_live_snapshot(snap)
        assert ctrl.sm.manual_hero_override is None
        assert ctrl.edge_drawer.hero_combo.currentIndex() == 0
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_cloud_error_writes_sanitized_warning_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    qapp = _qt_app()
    _patch_headless(monkeypatch, tmp_path)
    ctrl = app_mod.HexHelperController(qapp, show_lookup_on_start=False)
    try:
        ctrl._vision_timer.stop()
        ctrl._heartbeat_timer.stop()
        with caplog.at_level(logging.WARNING, logger="hex_helper.app"):
            ctrl._latest_request_id = "req-timeout-01"
            ctrl._on_cloud_error("req-timeout-01", "云端 AI 响应超时，请稍后重试")
            ctrl._latest_request_id = "req-timeout-stale"
            ctrl._mark_coach_invalidated()
            ctrl._on_cloud_error("req-timeout-stale", "网络超时")
        msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert any("req-timeout-01" in m and "云端 AI 响应超时" in m for m in msgs)
        assert any("req-timeout-stale" in m and "stale=True" in m for m in msgs)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_picker_short_reason_gate_hint_and_coach_mech_wiring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qapp = _qt_app()
    _patch_headless(monkeypatch, tmp_path)
    store = _seed_store(tmp_path)
    ctrl = app_mod.HexHelperController(qapp, show_lookup_on_start=False)
    try:
        ctrl._vision_timer.stop()
        ctrl._heartbeat_timer.stop()
        ctrl.store = store
        ctrl._commercial = True
        ctrl.cfg.coach_mode = "cloud"
        ctrl.cfg.smart_picker_ai_gate = True

        me = PlayerLiveInfo("me#1", "拉克丝", "Lux", "ORDER", False, 6, 1, 0, 2, ("6655",))
        e1 = PlayerLiveInfo("en#1", "亚托克斯", "Aatrox", "CHAOS", False, 6, 1, 1, 0, ())
        ctrl._last_live = LiveMatchSnapshot(180.0, me, (me,), (e1,), 1800.0)
        ctrl.sm.current_hero_id = "99"
        ctrl.sm.state = app_mod.GameState.AUGMENT_PICKING

        cards = (
            DetectedCard(0, store._augments["3116"], 0.99, (100, 300, 320, 340), "gold"),
            DetectedCard(1, store._augments["3051"], 0.99, (400, 300, 620, 340), "gold"),
            DetectedCard(2, store._augments["3039"], 0.99, (700, 300, 920, 340), "gold"),
        )
        ctrl.sm.active_cards = cards

        captured_items: list = []
        captured_hints: list[str] = []
        monkeypatch.setattr(
            ctrl.augment_overlay,
            "render_cards",
            lambda items, screen_rect, **kw: (
                captured_items.clear(),
                captured_items.extend(items),
                captured_hints.append(str(kw.get("gate_skipped_hint", ""))),
            ),
        )
        ctrl._render_augment_badges(cards, WindowRect(1, 0, 0, 1920, 1080))
        assert len(captured_items) == 3
        for item in captured_items:
            expected_mech = get_augment_short_mechanic(item.score.augment_id, max_len=18)
            assert expected_mech
            assert item.short_reason == expected_mech

        # Smart picker gate skip embeds Top-1 mechanic in notice banner
        sent_requests: list = []

        class _FakeCloudCoach:
            def is_coach_online(self) -> bool:
                return True

            def is_logged_in(self) -> bool:
                return True

            def submit(self, req, _store=None, **_kw) -> None:
                sent_requests.append(req)

            def stop(self) -> None:
                return None

        ctrl.cloud_coach = _FakeCloudCoach()
        ctrl.cloud_client = SimpleNamespace(
            is_logged_in=True,
            current_username="tester",
            last_wallet={"balance_credits": 100},
            close=lambda: None,
        )
        ctrl._cloud_ai_cutoff = False
        ctrl._last_smart_gate_eval = {"top1_id": "3116", "top1_name": "将他们放倒倒倒"}
        monkeypatch.setattr(ctrl, "_should_skip_picker_ai_call", lambda _cards: (True, "test_gap"))
        ctrl.trigger_coach_request("augment_picking")
        assert sent_requests == []
        assert "将他们放倒倒倒" in ctrl._last_picker_gate_skipped_hint
        assert get_augment_short_mechanic("3116", max_len=18) in ctrl._last_picker_gate_skipped_hint
        assert ctrl._last_picker_gate_skipped_hint in captured_hints[-1]

        # Manual/direct dispatch carries bounded "mech" in offered_augments
        monkeypatch.setattr(ctrl, "_should_skip_picker_ai_call", lambda _cards: (False, ""))
        ctrl.trigger_coach_request("manual_f6")
        assert len(sent_requests) == 1
        off = sent_requests[0].offered_augments
        assert len(off) == 3
        for entry in off:
            assert "mech" in entry and 1 <= len(entry["mech"]) <= 24
            assert entry["mech"] == get_augment_short_mechanic(entry["id"], max_len=24)
    finally:
        ctrl.shutdown()
        qapp.processEvents()


def test_plan_b_visual_death_debounce_and_collapse_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    qapp = _qt_app()
    _patch_headless(monkeypatch, tmp_path)
    store = _seed_store(tmp_path)
    ctrl = app_mod.HexHelperController(qapp, show_lookup_on_start=False)
    try:
        ctrl._vision_timer.stop()
        ctrl._heartbeat_timer.stop()
        ctrl.store = store
        ctrl.cfg.auto_peek_on_death = True
        ctrl.edge_drawer.set_expanded(True)

        me = PlayerLiveInfo("me#1", "拉克丝", "Lux", "ORDER", False, 6, 0, 0, 0, ())
        e1 = PlayerLiveInfo("en#1", "亚托克斯", "Aatrox", "CHAOS", False, 6, 0, 0, 0, ())
        snap = LiveMatchSnapshot(90.0, me, (me,), (e1,), 1100.0)
        ctrl._apply_live_snapshot(snap, degraded_2999=True)

        ctrl.sm.is_degraded_2999 = True
        ctrl._visual_is_dead = False
        ctrl._visual_dead_pending = None
        ctrl._visual_dead_pending_streak = 0
        vgen = int(ctrl._vision_gen)

        # User explicitly collapses drawer -> 15s guard blocks subsequent death auto-peek
        ctrl.edge_drawer._user_collapse()
        assert ctrl.edge_drawer._expanded is False
        assert ctrl.edge_drawer.recently_collapsed_by_user(15.0) is True

        # Single gray-screen frame must NOT flip _visual_is_dead from False -> True
        ctrl._on_vision_worker_output(VisionFrameOutput(vision_gen=vgen, now_mono=10.0, visual_is_dead=True))
        assert ctrl._visual_is_dead is False

        # Alive frame resets pending streak
        ctrl._on_vision_worker_output(VisionFrameOutput(vision_gen=vgen, now_mono=10.5, visual_is_dead=False))
        assert ctrl._visual_is_dead is False
        ctrl._on_vision_worker_output(VisionFrameOutput(vision_gen=vgen, now_mono=11.0, visual_is_dead=True))
        assert ctrl._visual_is_dead is False

        # Second consecutive True frame flips _visual_is_dead -> True, while collapse guard keeps drawer collapsed
        ctrl._on_vision_worker_output(VisionFrameOutput(vision_gen=vgen, now_mono=11.5, visual_is_dead=True))
        assert ctrl._visual_is_dead is True
        assert ctrl.edge_drawer._expanded is False
    finally:
        ctrl.shutdown()
        qapp.processEvents()
