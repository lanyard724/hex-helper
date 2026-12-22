"""Tests for HexHelper v1.5.2 client token/cost optimizations (Wave D)."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication

from hex_helper import app as app_mod
from hex_helper.app import GameState, HexHelperController, HexStateMachine
from hex_helper.bridge.protocol import CoachAdvicePayload, CoachRequestPayload, utc_now_iso
from hex_helper.coach.gemini_coach import (
    COACH_SYSTEM_INSTRUCTION,
    PICKER_FAST_SYSTEM_INSTRUCTION,
    GeminiCallStats,
    GeminiCoachWorker,
    build_high_snr_prompt_payload,
    build_picker_fast_prompt_payload,
    ground_coach_advice,
)
from hex_helper.data.provider import (
    AugmentInfo,
    CoreBuild,
    DatasetDescriptor,
    HeroAugmentStat,
    HeroStat,
    ItemStaticInfo,
)
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.vision.capture import CaptureResult, WindowRect

SERVER_ROOT = Path(__file__).resolve().parents[1] / "server"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from hex_server import coach_gateway as server_gw  # noqa: E402


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    inst = QApplication.instance()
    if inst is None:
        inst = QApplication([])
    return inst  # type: ignore[return-value]


def _make_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache")
    static.items = {
        "1058": ItemStaticInfo("1058", "无用大棒", 1200, ("SpellDamage",), {"FlatMagicDamageMod": 65.0}, category="component"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage",), {"FlatMagicDamageMod": 100.0}, category="complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage",), {"FlatMagicDamageMod": 95.0}, category="complete_equipment"),
        "3071": ItemStaticInfo("3071", "黑色切割者", 3000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40.0}, category="complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health",), {"FlatHPPoolMod": 900.0}, category="complete_equipment"),
        "3020": ItemStaticInfo("3020", "法师之靴", 1100, ("Boots",), category="boots"),
        "3111": ItemStaticInfo("3111", "水银之靴", 1250, ("Boots",), category="boots"),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable",), category="consumable"),
    }
    static.hero_aliases.update({"99": "Lux", "266": "Aatrox"})
    store = DataStore(static)
    store.descriptor = DatasetDescriptor("26.23", "normal", "常规", "datasets/26.23/normal", "", False)
    store._heroes["99"] = HeroStat("99", "拉克丝", "光辉女郎", 100000, 52000, 0.52, 0.1, 20, False)
    store._heroes["266"] = HeroStat("266", "亚托克斯", "暗裔剑魔", 90000, 45900, 0.51, 0.08, 30, False)
    store._hero_name_index.update({"拉克丝": "99", "lux": "99", "亚托克斯": "266", "aatrox": "266"})
    store._core_builds["99"] = [
        CoreBuild(("6655", "3089", "3135"), True, 4000, 2120, 0.53, 0.25),
    ]
    store._augments["1001"] = AugmentInfo("1001", "海克斯1", "silver")
    store._augments["1002"] = AugmentInfo("1002", "海克斯2", "gold")
    store._augments["1048"] = AugmentInfo("1048", "珠光护手", "prismatic")
    store._hero_augments["99"] = {
        "1048": HeroAugmentStat("1048", 5000, 2750, 0.55, False),
    }
    return store


class _NoopCapturer:
    backend = "noop"
    consecutive_black_frames = 0

    def grab(self, *_a: Any, **_kw: Any) -> CaptureResult:
        return CaptureResult(frame_bgr=None, backend="noop", is_black=True, mean_luma=0.0)

    def close(self) -> None:
        return None


class _NoopHotkeys(QAbstractNativeEventFilter):
    last_failed_hotkeys: dict[str, int] = {}

    def nativeEventFilter(self, _eventType: Any, _message: Any) -> tuple[bool, int]:
        return False, 0

    def register(self, *_a: Any, **_kw: Any) -> bool:
        return True

    def unregister_all(self) -> None:
        return None


def _make_controller(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    subdir: str = "appdata",
) -> tuple[HexHelperController, MagicMock]:
    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path / subdir))
    monkeypatch.setattr(app_mod, "ScreenCapturer", lambda **_kw: _NoopCapturer())
    monkeypatch.setattr(app_mod, "GlobalHotkeyManager", _NoopHotkeys)
    monkeypatch.setattr(app_mod, "WinRtOcrEngine", lambda *_a, **_kw: None)
    monkeypatch.setattr(app_mod.HexHelperController, "start_async_sync", lambda self: None)
    monkeypatch.setattr(app_mod.HexHelperController, "_telemetry_worker_loop", lambda self: None)
    monkeypatch.setattr(
        app_mod,
        "find_game_window",
        lambda: WindowRect(hwnd=1, left=0, top=0, width=1920, height=1080),
    )
    monkeypatch.setattr(app_mod, "is_hwnd_foreground", lambda _hwnd: True)

    ctrl = HexHelperController(qapp, show_lookup_on_start=False)
    ctrl._vision_timer.stop()
    ctrl._heartbeat_timer.stop()
    ctrl.store = _make_store(tmp_path)
    ctrl.sm._store = ctrl.store
    ctrl.cfg.auto_trigger_coach = True
    ctrl.cfg.smart_picker_ai_gate = False
    monkeypatch.setattr(ctrl, "_is_any_coach_online", lambda: True)
    monkeypatch.setattr(ctrl, "_is_direct_gemini_active", lambda: True)
    submit_spy = MagicMock()
    assert ctrl.gemini_coach is not None
    monkeypatch.setattr(ctrl.gemini_coach, "submit", submit_spy)
    return ctrl, submit_spy


def _cleanup(ctrl: HexHelperController, qapp: QApplication) -> None:
    ctrl.shutdown()
    qapp.processEvents()


def test_same_life_single_warmup_lock_and_tier2_boots_sig_exclusion(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    sm = HexStateMachine(store=store)
    assert sm.PRE_DEATH_WARMUP_COOLDOWN_S == 90.0

    enemy_base = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 6, 1, 0, 1, ("3071",))
    enemy_boots_only = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 7, 1, 0, 1, ("3071", "3111"))
    me_alive = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 6, 1, 0, 2, ("1058",))

    # Tier-2 boots never alter _enemy_build_signature
    assert sm._enemy_build_signature(
        LiveMatchSnapshot(100.0, me_alive, (me_alive,), (enemy_base,), 1000.0),
        store=store,
    ) == sm._enemy_build_signature(
        LiveMatchSnapshot(105.0, me_alive, (me_alive,), (enemy_boots_only,), 1000.0),
        store=store,
    )

    eff0 = sm.on_live_snapshot(LiveMatchSnapshot(20.0, me_alive, (me_alive,), (enemy_base,), 1400.0), "99", now_mono=100.0, store=store)
    assert eff0.coach_trigger == "game_start"

    # First warmup of life fires at t=195 (>=90s cooldown, >=1400G)
    eff_w1 = sm.on_live_snapshot(LiveMatchSnapshot(140.0, me_alive, (me_alive,), (enemy_base,), 1500.0), "99", now_mono=195.0, store=store)
    assert eff_w1.coach_trigger == "pre_death_warmup"
    assert sm._warmed_up_this_life is True

    # Gold increases arbitrarily in same life + enemy finishes Tier-2 boots -> STILL suppressed!
    for idx, gold_val in enumerate((2200.0, 3100.0, 4500.0), start=1):
        eff_same = sm.on_live_snapshot(
            LiveMatchSnapshot(250.0 + idx * 100.0, me_alive, (me_alive,), (enemy_boots_only,), gold_val),
            "99",
            now_mono=195.0 + idx * 100.0,
            store=store,
        )
        assert eff_same.coach_trigger == ""

    # Enemy finishes major item 3084 after cooldown -> allowed 2nd warmup in same life
    enemy_major = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 10, 2, 0, 1, ("3071", "3111", "3084"))
    eff_major = sm.on_live_snapshot(LiveMatchSnapshot(580.0, me_alive, (me_alive,), (enemy_major,), 1200.0), "99", now_mono=595.0, store=store)
    assert eff_major.coach_trigger == "pre_death_warmup"

    # Death resets same-life warmup lock cleanly
    me_dead = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 10, 1, 1, 2, ("1058",))
    sm.on_live_snapshot(LiveMatchSnapshot(600.0, me_dead, (me_dead,), (enemy_major,), 1250.0), "99", now_mono=610.0, store=store)
    assert sm._warmed_up_this_life is False


def test_inflight_warmup_reuse_and_workers_has_inflight_trigger(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Verify GeminiCoachWorker.has_inflight_trigger returns True while warmup HTTP is flying
    entered = threading.Event()
    release = threading.Event()

    class _FakeGemClient:
        def advise(self, r: CoachRequestPayload, _st: Any, **_kw: Any):
            entered.set()
            release.wait(timeout=3.0)
            return (
                CoachAdvicePayload(request_id=r.request_id, tactical_summary="ok"),
                GeminiCallStats(model="gemini-4-hydrogen", thinking_level="low", latency_ms=100),
            )

        def close(self) -> None:
            return None

    gem_worker = GeminiCoachWorker(client=_FakeGemClient(), max_workers=2)  # type: ignore[arg-type]
    try:
        gem_worker.submit(
            CoachRequestPayload(
                request_id="req-w1",
                trigger_reason="pre_death_warmup",
                timestamp=utc_now_iso(),
                dataset_patch="26.23",
                my_hero={"hero_id": "99", "name": "拉克丝"},
            ),
            None,
            api_key="k",
            model="gemini-4-hydrogen",
            thinking_level="low",
            proxy_url="",
        )
        assert entered.wait(timeout=2.0) is True
        assert gem_worker.has_inflight_trigger("pre_death_warmup") is True
        assert gem_worker.has_inflight_trigger("manual_f6") is False
    finally:
        release.set()
        gem_worker.stop()

    # 2. Verify controller suppresses duplicate death_enemy_build_changed when fresh in-flight warmup matches enemy sig
    ctrl, submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_inflight")
    try:
        monkeypatch.setattr(ctrl, "_should_defer_death_coach", lambda _s: False)
        enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 1, 0, 1, ("3071",))
        me_alive = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 8, 1, 0, 2, ("1058",))

        ctrl._apply_live_snapshot(LiveMatchSnapshot(180.0, me_alive, (me_alive,), (enemy,), 1500.0))
        submit_spy.reset_mock()

        # Simulate pre_death_warmup dispatched 3s ago and still in flight with same enemy sig
        assert ctrl.gemini_coach is not None
        monkeypatch.setattr(ctrl.gemini_coach, "has_inflight_trigger", lambda trig: trig == "pre_death_warmup")
        ctrl._latest_advice = None
        ctrl._last_warmup_dispatched_mono = time.monotonic() - 3.0
        ctrl._last_warmup_dispatched_enemy_sig = ctrl.sm._enemy_build_signature(
            LiveMatchSnapshot(220.0, me_alive, (me_alive,), (enemy,), 1900.0),
            store=ctrl.store,
        )

        me_dead = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 8, 1, 1, 2, ("1058",))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(225.0, me_dead, (me_dead,), (enemy,), 1900.0))
        assert submit_spy.call_count == 0

        # Stale (> 15s) warmup MUST NOT block fresh death coach
        ctrl.sm._was_dead = False
        ctrl.sm._last_death_coach_mono = -999.0
        ctrl._last_warmup_dispatched_mono = time.monotonic() - 20.0
        ctrl._apply_live_snapshot(LiveMatchSnapshot(290.0, me_dead, (me_dead,), (enemy,), 2200.0))
        assert submit_spy.call_count == 1
        assert submit_spy.call_args.args[0].trigger_reason == "death_enemy_build_changed"
    finally:
        _cleanup(ctrl, qapp)


def test_manual_remove_augment_defers_and_cancels_on_readd(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctrl, submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_rem_defer")
    try:
        enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 1, 0, 1, ("3071",))
        me_alive = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 8, 1, 0, 2, ("1058",))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(120.0, me_alive, (me_alive,), (enemy,), 1500.0))
        ctrl.sm.add_selected_augment("1001")
        submit_spy.reset_mock()

        # Removing an augment defers by 2500ms rather than firing immediately
        assert ctrl._augment_remove_coach_timer is not None
        ctrl._on_manual_remove_augment(0)
        assert submit_spy.call_count == 0
        assert ctrl._augment_remove_coach_timer.isActive() is True

        # Player immediately re-adds the corrected augment -> timer cancels cleanly, only 1 request fires!
        ctrl._on_manual_add_augment("1002")
        assert ctrl._augment_remove_coach_timer.isActive() is False
        assert submit_spy.call_count == 1
        assert submit_spy.call_args.args[0].trigger_reason == "augment_selected"

        # If not re-added and timer fires in IN_GAME -> fires 1 deferred augment_selected
        ctrl._on_manual_remove_augment(0)
        assert ctrl._augment_remove_coach_timer.isActive() is True
        ctrl._augment_remove_coach_timer.stop()
        ctrl._on_augment_remove_coach_timeout()
        assert submit_spy.call_count == 2
    finally:
        _cleanup(ctrl, qapp)


def test_augment_selected_15s_dedup_and_transformative_flag_and_prompt_sync(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert COACH_SYSTEM_INSTRUCTION == server_gw.COACH_SYSTEM_INSTRUCTION
    assert PICKER_FAST_SYSTEM_INSTRUCTION == server_gw.PICKER_FAST_SYSTEM_INSTRUCTION
    assert "思考直切核心" in COACH_SYSTEM_INSTRUCTION
    assert "冗长自检" in COACH_SYSTEM_INSTRUCTION
    assert "禁冗长自检" in PICKER_FAST_SYSTEM_INSTRUCTION

    ctrl, submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_sel_dedup")
    try:
        enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 1, 0, 1, ("3071",))
        me_alive = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 8, 1, 0, 2, ("1058",))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(120.0, me_alive, (me_alive,), (enemy,), 1500.0))
        submit_spy.reset_mock()

        # Ordinary Round-1 augment -> allow_overhaul=True, transformative_overhaul=False
        ctrl.sm.add_selected_augment("1001")
        ctrl.sm.allow_plan_overhaul = True
        ctrl.sm.plan_overhaul_reason = ""

        req1 = ctrl.trigger_coach_request("augment_selected")
        assert req1 is not None
        assert req1.committed_build_plan["allow_overhaul"] is True
        assert req1.committed_build_plan["transformative_overhaul"] is False
        assert submit_spy.call_count == 1

        # High-SNR midgame payload keeps keys[:4] == [..., item_glossary] even when hero_signature_hint is present
        req_with_sig = CoachRequestPayload(
            request_id=req1.request_id,
            trigger_reason="augment_selected",
            timestamp=req1.timestamp,
            dataset_patch=req1.dataset_patch,
            my_hero=req1.my_hero,
            selected_augments=req1.selected_augments,
            allies=req1.allies,
            enemies=req1.enemies,
            committed_build_plan=req1.committed_build_plan,
            hero_signature_hint={"archetype": "爆发法师", "signature_items": ["3089"]},
        )
        high_snr = build_high_snr_prompt_payload(req_with_sig, ctrl.store)
        assert list(high_snr.keys())[:4] == [
            "dataset_patch",
            "hero_static",
            "hero_big_data_top_builds",
            "item_glossary",
        ]
        assert high_snr["committed_build_plan"]["transformative_overhaul"] is False

        fast_pick = build_picker_fast_prompt_payload(req_with_sig, ctrl.store, compact_comp=True)
        assert list(fast_pick.keys())[:3] == ["dataset_patch", "hero_static", "trigger_reason"]

        # Duplicate augment_selected within 15s for unchanged state -> suppressed!
        req_dup = ctrl.trigger_coach_request("augment_selected")
        assert req_dup is None
        assert submit_spy.call_count == 1

        # Genuine transformative pivot sets transformative_overhaul=True and bypasses dedup
        ctrl.sm.add_selected_augment("1152")
        ctrl.sm.allow_plan_overhaul = True
        ctrl.sm.plan_overhaul_reason = "海克斯变阵：钢化你心"
        req2 = ctrl.trigger_coach_request("augment_selected")
        assert req2 is not None
        assert req2.committed_build_plan["transformative_overhaul"] is True
        assert submit_spy.call_count == 2
    finally:
        _cleanup(ctrl, qapp)


def test_ground_coach_advice_normalizes_build_path_and_blocks_hallucinated_pipes_dicts(
    tmp_path: Path,
) -> None:
    assert COACH_SYSTEM_INSTRUCTION == server_gw.COACH_SYSTEM_INSTRUCTION
    store = _make_store(tmp_path)
    store.static.items["4645"] = ItemStaticInfo(
        "4645",
        "影焰",
        3200,
        ("SpellDamage",),
        {"FlatMagicDamageMod": 115.0},
        category="complete_equipment",
    )
    req = CoachRequestPayload(
        request_id="req-bp-norm",
        trigger_reason="death_enemy_build_changed",
        timestamp=utc_now_iso(),
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "items": []},
    )

    stats_valid: dict[str, int] = {}
    grounded_valid = ground_coach_advice(
        {
            "augment_pick_advice": "",
            "next_augment_goal": "",
            "buy_now": "买无用大棒",
            "build_path": [
                "6655|卢登的伙伴",
                {"item_id": "3089", "name": "灭世者的死亡之帽"},
                "{'item_id': '3135', 'name': '虚空之杖'}",
            ],
            "next_items": [
                {"item_id": "6655", "name": "卢登的伙伴", "priority": "下件必出", "reason": "核心"}
            ],
            "tactical_summary": "消耗为主",
        },
        req,
        store,
        stats_out=stats_valid,
    )
    assert grounded_valid.build_path == ["卢登的伙伴", "灭世者的死亡之帽", "虚空之杖"]
    assert stats_valid["invalid_route_blocked"] == 0
    assert stats_valid["total_blocked"] == 0

    stats_bad: dict[str, int] = {}
    grounded_bad = ground_coach_advice(
        {
            "augment_pick_advice": "",
            "next_augment_goal": "",
            "buy_now": "买无用大棒",
            "build_path": [
                "9999|虚构神装",
                {"item_id": "9999", "name": "虚构神装"},
                "4645|影焰",
            ],
            "next_items": [
                {"item_id": "4645", "name": "影焰", "priority": "下件必出", "reason": "高法强"}
            ],
            "tactical_summary": "消耗为主",
        },
        req,
        store,
        stats_out=stats_bad,
    )
    assert grounded_bad.build_path == ["影焰"]
    assert stats_bad["invalid_route_blocked"] == 2

    # P2-5 P0-2: 0-complete Lux MUST block 3089 Deathcap at slot-1 in both next_items and build_path
    stats_slot1_blocked: dict[str, int] = {}
    grounded_slot1_blocked = ground_coach_advice(
        {
            "augment_pick_advice": "",
            "next_augment_goal": "",
            "buy_now": "买无用大棒",
            "build_path": ["3089|灭世者的死亡之帽", "6655|卢登的伙伴"],
            "next_items": [
                {"item_id": "3089", "name": "灭世者的死亡之帽", "priority": "下件必出", "reason": "高法强"}
            ],
            "tactical_summary": "消耗为主",
        },
        req,
        store,
        stats_out=stats_slot1_blocked,
    )
    assert grounded_slot1_blocked.next_items == []
    assert grounded_slot1_blocked.build_path == ["卢登的伙伴"]
    assert stats_slot1_blocked["invalid_route_blocked"] == 2


def test_v162_augment_selected_advances_90s_warmup_cooldown(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hex_helper.data.provider import AugmentInfo
    from hex_helper.vision.detector import DetectedCard, PickerDetectionResult

    fake_now = [100.0]
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: fake_now[0])

    store = _make_store(tmp_path)
    sm = HexStateMachine(store=store)
    enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 1, 0, 1, ("3071",))
    me_alive = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 8, 1, 0, 2, ("1058",))

    eff0 = sm.on_live_snapshot(LiveMatchSnapshot(100.0, me_alive, (me_alive,), (enemy,), 1400.0), "99", now_mono=100.0, store=store)
    assert eff0.coach_trigger == "game_start"

    # Simulate picker open -> click slot 0 -> close debounce -> augment_selected at t=195.0
    cards = (
        DetectedCard(0, AugmentInfo("1001", "海克斯1", "silver"), 0.9, (0, 0, 100, 100), "silver"),
        DetectedCard(1, AugmentInfo("1002", "海克斯2", "gold"), 0.9, (120, 0, 220, 100), "gold"),
        DetectedCard(2, AugmentInfo("1048", "珠光护手", "prismatic"), 0.9, (240, 0, 340, 100), "prismatic"),
    )
    fake_now[0] = 190.0
    sm.on_picker_result(PickerDetectionResult(True, True, False, cards), clicked_slot=None, now_mono=190.0)
    t_close_start = 195.0 - float(sm.PICKER_CLOSE_DEBOUNCE_S) - 0.1
    fake_now[0] = t_close_start
    sm.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=0, now_mono=t_close_start)
    fake_now[0] = 195.0
    eff_pick = sm.on_picker_result(PickerDetectionResult(False, False, False, ()), clicked_slot=None, now_mono=195.0)
    assert eff_pick.coach_trigger == "augment_selected"
    assert sm._last_warmup_coach_mono == 195.0

    # Within 90s of augment_selected (t=200 & t=250) -> pre_death_warmup stays suppressed
    for t_s in (200.0, 250.0):
        fake_now[0] = t_s
        eff_sup = sm.on_live_snapshot(
            LiveMatchSnapshot(t_s, me_alive, (me_alive,), (enemy,), 2200.0),
            "99",
            now_mono=t_s,
            store=store,
        )
        assert eff_sup.coach_trigger == ""

    # After 90s cooldown expires (t=290.0) -> pre_death_warmup fires normally
    fake_now[0] = 290.0
    eff_warm = sm.on_live_snapshot(
        LiveMatchSnapshot(290.0, me_alive, (me_alive,), (enemy,), 2200.0),
        "99",
        now_mono=290.0,
        store=store,
    )
    assert eff_warm.coach_trigger == "pre_death_warmup"

    # Controller trigger_coach_request("augment_selected") also advances sm._last_warmup_coach_mono
    ctrl, _submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_v162_aug_cd")
    try:
        ctrl.sm.state = GameState.IN_GAME
        ctrl._apply_live_snapshot(LiveMatchSnapshot(120.0, me_alive, (me_alive,), (enemy,), 1500.0))
        fake_now[0] = 350.0
        ctrl.sm.add_selected_augment("1002")
        ctrl.trigger_coach_request("augment_selected")
        assert ctrl.sm._last_warmup_coach_mono >= 350.0
    finally:
        _cleanup(ctrl, qapp)


def test_v162_short_20s_warmup_reuse_relaxes_gold_and_checks_core_threats(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_now = [100.0]
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: fake_now[0])

    ctrl, submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_v162_short_win")
    try:
        ctrl.store.static.items["3031"] = ItemStaticInfo(
            "3031", "无尽之刃", 3400, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0}, category="complete_equipment"
        )
        ctrl.store.static.items["3075"] = ItemStaticInfo(
            "3075", "荆棘之甲", 2450, ("Armor", "Health"), {"FlatArmorMod": 75.0}, has_grievous=True, category="complete_equipment"
        )
        monkeypatch.setattr(ctrl, "_should_defer_death_coach", lambda _s: False)

        enemy_base = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 2, 1, 1, ("3071",))
        me_alive = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 8, 2, 0, 3, ("1058",))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(120.0, me_alive, (me_alive,), (enemy_base,), 1200.0))
        submit_spy.reset_mock()

        base_enemy_sig = ctrl.sm._enemy_build_signature(
            LiveMatchSnapshot(190.0, me_alive, (me_alive,), (enemy_base,), 1200.0),
            store=ctrl.store,
        )
        ctrl._latest_advice = CoachAdvicePayload(request_id="req-warm-short", tactical_summary="预热建议")

        # 1. Age=10s (<20s), +1100G surge crossing locked_cost AND enemy adding non-core offense (3031 IE) -> STILL REUSES CACHE!
        fake_now[0] = 200.0
        ctrl._last_warmup_advice_mono = 190.0
        ctrl._last_warmup_advice_enemy_sig = base_enemy_sig
        ctrl._last_warmup_advice_items_sig = ("1058",)
        ctrl._last_warmup_advice_gold = 1200.0
        ctrl._last_warmup_advice_locked_cost = 1700
        enemy_offense = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 9, 3, 1, 1, ("3071", "3031"))
        me_dead1 = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 9, 2, 5, 3, ("1058",))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(200.0, me_dead1, (me_dead1,), (enemy_offense,), 2300.0))
        assert submit_spy.call_count == 0

        # Respawn alive
        fake_now[0] = 220.0
        ctrl._apply_live_snapshot(LiveMatchSnapshot(220.0, me_alive, (me_alive,), (enemy_offense,), 2300.0))

        # 2. Age=10s (<20s), enemy adds core defense/GW item (3075 Thornmail) -> INVALIDATES cache and dispatches!
        fake_now[0] = 300.0
        ctrl.sm._last_death_coach_mono = 100.0
        ctrl._last_warmup_advice_mono = 290.0
        ctrl._last_warmup_advice_enemy_sig = ctrl.sm._enemy_build_signature(
            LiveMatchSnapshot(290.0, me_alive, (me_alive,), (enemy_offense,), 1500.0),
            store=ctrl.store,
        )
        enemy_core_def = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 10, 4, 1, 2, ("3071", "3031", "3075"))
        me_dead2 = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 10, 2, 6, 3, ("1058",))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(300.0, me_dead2, (me_dead2,), (enemy_core_def,), 1500.0))
        assert submit_spy.call_count == 1
        assert submit_spy.call_args.args[0].trigger_reason == "death_enemy_build_changed"

        # Respawn alive
        fake_now[0] = 320.0
        ctrl._apply_live_snapshot(LiveMatchSnapshot(320.0, me_alive, (me_alive,), (enemy_core_def,), 1500.0))

        # 3. Age=10s (<20s), own items changed ("1058" -> "1058","3020") while falling behind -> INVALIDATES cache!
        fake_now[0] = 400.0
        ctrl.sm._last_death_coach_mono = 100.0
        ctrl._last_warmup_advice_mono = 390.0
        ctrl._last_warmup_advice_enemy_sig = ctrl.sm._enemy_build_signature(
            LiveMatchSnapshot(390.0, me_alive, (me_alive,), (enemy_core_def,), 1500.0),
            store=ctrl.store,
        )
        ctrl._last_warmup_advice_items_sig = ("1058",)
        me_dead3 = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 10, 2, 7, 3, ("1058", "3020"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(400.0, me_dead3, (me_dead3,), (enemy_core_def,), 1500.0))
        assert submit_spy.call_count == 2
    finally:
        _cleanup(ctrl, qapp)


def test_v162_routine_death_local_short_circuit_preserves_50s_cooldown(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_now = [100.0]
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: fake_now[0])

    ctrl, submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_v162_short_circuit")
    try:
        ctrl.store.static.items["4645"] = ItemStaticInfo(
            "4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 115.0}, category="complete_equipment", components=("1058",)
        )
        monkeypatch.setattr(ctrl, "_should_defer_death_coach", lambda _s: False)

        enemy_base = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 8, 2, 1, 1, ("3071",))
        me_2comp_boots = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 8, 2, 0, 3, ("6655", "3089", "3020", "1058"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(100.0, me_2comp_boots, (me_2comp_boots,), (enemy_base,), 1200.0))
        submit_spy.reset_mock()
        ctrl._latest_advice = CoachAdvicePayload(request_id="req-lock-ok", tactical_summary="按核心出装推进")
        prev_cd_anchor = float(ctrl.sm._last_death_coach_mono)

        # 1. t=200s: enemy unchanged, KDA 2/2/3 (not falling behind), gold=1800G, 2 complete (<5) + T2 boots -> 0ms short-circuit!
        fake_now[0] = 200.0
        me_dead1 = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 8, 2, 2, 3, ("6655", "3089", "3020", "1058"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(200.0, me_dead1, (me_dead1,), (enemy_base,), 1800.0))
        assert submit_spy.call_count == 0
        assert ctrl.sm._last_death_coach_mono == prev_cd_anchor

        # Respawn alive
        fake_now[0] = 210.0
        ctrl._apply_live_snapshot(LiveMatchSnapshot(210.0, me_2comp_boots, (me_2comp_boots,), (enemy_base,), 1800.0))

        # 2. t=220s (only 20s later, <50s cooldown): enemy completes 3084 -> MUST NOT be blocked by short-circuit cooldown!
        fake_now[0] = 220.0
        enemy_changed = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 9, 4, 1, 2, ("3071", "3084"))
        me_dead2 = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 9, 2, 3, 3, ("6655", "3089", "3020", "1058"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(220.0, me_dead2, (me_dead2,), (enemy_changed,), 1800.0))
        assert submit_spy.call_count == 1
        assert submit_spy.call_args.args[0].trigger_reason == "death_enemy_build_changed"

        # Respawn alive and reset cooldown >=50s
        fake_now[0] = 290.0
        ctrl._apply_live_snapshot(LiveMatchSnapshot(290.0, me_2comp_boots, (me_2comp_boots,), (enemy_changed,), 1800.0))

        # 3. t=300s: falling_behind (1/6/2) bypasses short-circuit even with unchanged enemy & <5 complete
        fake_now[0] = 300.0
        me_behind = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 9, 1, 6, 2, ("6655", "3089", "3020", "1058"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(300.0, me_behind, (me_behind,), (enemy_changed,), 900.0))
        assert submit_spy.call_count == 2

        # Respawn alive and advance >=50s
        fake_now[0] = 390.0
        me_5comp = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 16, 10, 6, 8, ("6655", "3089", "3135", "4645", "3084"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(390.0, me_5comp, (me_5comp,), (enemy_changed,), 1500.0))

        # 4. t=400s: 5 complete items bypasses routine short-circuit even when enemy unchanged & not falling behind
        fake_now[0] = 400.0
        me_5comp_dead = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", True, 16, 10, 7, 8, ("6655", "3089", "3135", "4645", "3084"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(400.0, me_5comp_dead, (me_5comp_dead,), (enemy_changed,), 1500.0))
        assert submit_spy.call_count == 3
    finally:
        _cleanup(ctrl, qapp)


def test_v162_commercial_default_tier_a_and_explicit_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    from hex_helper.config import AppConfig, _default_coach_tier

    monkeypatch.setenv("HEX_EDITION", "commercial")
    assert _default_coach_tier() == "a"
    assert AppConfig().coach_tier == "a"
    assert AppConfig.from_dict({}).coach_tier == "a"
    assert AppConfig.from_dict({"coach_tier": "auto"}).coach_tier == "auto"
    assert AppConfig.from_dict({"coach_tier": "b"}).coach_tier == "b"


def test_v162_anti_shuffle_advice_suggestion_keeps_committed_plan_and_renders_pivot_banner(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hex_helper.bridge.protocol import CoachAdviceItem

    ctrl, _submit_spy = _make_controller(qapp, tmp_path, monkeypatch, "appdata_v162_anti_shuffle")
    try:
        ctrl.store.static.items["4645"] = ItemStaticInfo(
            "4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 115.0}, category="complete_equipment", components=("1058",)
        )
        ctrl.store.static.items["3165"] = ItemStaticInfo(
            "3165", "莫雷洛秘典", 2200, ("SpellDamage",), {"FlatMagicDamageMod": 75.0}, has_grievous=True, category="complete_equipment"
        )
        enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 10, 4, 1, 2, ("3071",))
        me = PlayerLiveInfo("me", "拉克丝", "Lux", "ORDER", False, 10, 2, 1, 3, ("6655", "1058"))
        ctrl._apply_live_snapshot(LiveMatchSnapshot(200.0, me, (me,), (enemy,), 1200.0))

        ctrl.sm.locked_next_item = "4645"
        ctrl.sm.committed_plan = ["4645", "3089", "3135"]
        ctrl.edge_drawer.set_committed_plan(ctrl.sm.committed_plan, ctrl.sm.locked_next_item, "")
        adv = CoachAdvicePayload(
            request_id=ctrl._latest_request_id or "req-anti-shuffle",
            next_items=[
                CoachAdviceItem("4645", "影焰", "下件必出", "已买散件先合完"),
                CoachAdviceItem("3165", "莫雷洛秘典", "更换建议", "先合完影焰再补：重伤限亚托克斯回复"),
            ],
            build_path=["影焰", "灭世者的死亡之帽", "虚空之杖"],
            tactical_summary="优先挂重伤限制亚托克斯回复续航",
        )
        ctrl._on_coach_advice(adv, 400)
        qapp.processEvents()

        # 更换建议 MUST NOT mutate or shuffle committed_plan or replace locked next item
        assert ctrl.sm.locked_next_item == "4645"
        assert ctrl.sm.committed_plan == ["4645", "3089", "3135"]
        assert "影焰" in ctrl.edge_drawer.next_item_title_lbl.text()
        assert not ctrl.edge_drawer.pivot_banner_lbl.isHidden()
        assert "莫雷洛秘典" in ctrl.edge_drawer.pivot_banner_lbl.text()
        assert "更换建议" in ctrl.edge_drawer.pivot_banner_lbl.text()

        # trigger_coach_request MUST compute sunk_gold when components of locked_next_item are owned
        req = ctrl.trigger_coach_request("manual_f6")
        assert req is not None
        locked_payload = req.committed_build_plan.get("locked_next_item")
        assert isinstance(locked_payload, dict)
        assert locked_payload["sunk_gold"] == 1200
        assert locked_payload["total_gold"] == 3200
    finally:
        _cleanup(ctrl, qapp)


def test_v162_midgame_owned_swap_banner_renders_refund_and_keeps_primary_next_item(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hex_helper.bridge.protocol import CoachAdviceItem
    from hex_helper.ui.edge_drawer import EdgeBuildDrawer

    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path / "appdata_v162_swap_banner"))
    store = _make_store(tmp_path)
    store.static.items.update(
        {
            "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage",), {"FlatPhysicalDamageMod": 50.0}, category="complete_equipment"),
            "3036": ItemStaticInfo("3036", "多米尼克领主的致意", 3100, ("Damage",), {"FlatPhysicalDamageMod": 35.0}, category="complete_equipment"),
            "3033": ItemStaticInfo("3033", "凡性的提醒", 3200, ("Damage",), {"FlatPhysicalDamageMod": 35.0}, has_grievous=True, category="complete_equipment"),
            "6697": ItemStaticInfo("6697", "育恩塔尔荒野箭", 3000, ("Damage",), {"FlatPhysicalDamageMod": 50.0}, category="complete_equipment"),
            "3031": ItemStaticInfo("3031", "无尽之刃", 3400, ("Damage",), {"FlatPhysicalDamageMod": 70.0}, category="complete_equipment"),
        }
    )
    drawer = EdgeBuildDrawer()
    try:
        drawer.set_expanded(True)
        drawer.show()
        my_items = ("6697", "3031", "3036", "3071")  # 4 complete items, not full build
        drawer.set_committed_plan(["6676", "6655"], "6676", "")
        adv = CoachAdvicePayload(
            request_id="req-mid-swap",
            next_items=[
                CoachAdviceItem("6676", "收集者", "下件必出", "稳推核心，盯防蒙多"),
                CoachAdviceItem("3033", "凡性的提醒", "更换建议", "卖多米尼克领主的致意换凡性的提醒：补重伤限回复"),
            ],
            build_path=["收集者"],
            tactical_summary="换装针对蒙多，保持阵型反打",
            swap_sell_id="3036",
        )
        drawer.set_coach_advice(adv, allow_auto_expand=False)
        drawer.refresh_match_view(store, "99", [], my_items, 1200.0, None, [], next_plan=None)
        qapp.processEvents()

        assert "收集者" in drawer.next_item_title_lbl.text()
        assert not drawer.pivot_banner_lbl.isHidden()
        banner = drawer.pivot_banner_lbl.text()
        assert "卖【多米尼克领主的致意】→换【凡性的提醒】" in banner
        assert "退2170G" in banner
        assert "净需1030G" in banner
    finally:
        drawer.close()
        qapp.processEvents()
