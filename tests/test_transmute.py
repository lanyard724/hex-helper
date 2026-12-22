"""End-to-end WinRT zh-Hans-CN OCR & state-machine tests for Transmute secondary recognition."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from hex_helper.app import GameState, HexStateMachine
from hex_helper.data.locale_pack import get_transmute_cues
from hex_helper.data.provider import AugmentInfo
from hex_helper.game.models import LiveMatchSnapshot, PlayerLiveInfo
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.detector import DetectedCard, PickerDetectionResult
from hex_helper.vision.ocr_winrt import WinRtOcrEngine
from hex_helper.vision.transmute import PendingTransmute, TransmuteRevealWatcher


def _load_cn_font(size: int) -> ImageFont.FreeTypeFont:
    for p in (
        Path(r"C:\Windows\Fonts\msyhbd.ttc"),
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
    ):
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def _make_catalog() -> list[AugmentInfo]:
    return [
        AugmentInfo("1237", "质变：黄金阶", "silver"),
        AugmentInfo("1238", "质变：棱彩阶", "gold"),
        AugmentInfo("1243", "质变：混沌", "prismatic"),
        AugmentInfo("12317", "潘朵拉的盒子", "prismatic"),
        AugmentInfo("1015", "死亡之环", "prismatic"),
        AugmentInfo("1048", "珠光护手", "prismatic"),
        AugmentInfo("1045", "炼狱导管", "prismatic"),
        AugmentInfo("3163", "迷人蝴蝶", "gold"),
        AugmentInfo("3049", "装甲冲击", "gold"),
        AugmentInfo("3059", "没法力，没问题", "silver"),
        AugmentInfo("1007", "大力", "silver"),
        AugmentInfo("1323", "残忍", "prismatic"),
    ]


def _render_canvas(width: int = 2560, height: int = 1440) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (width, height), (14, 20, 32))
    draw = ImageDraw.Draw(img)
    return img, draw


def _pil_to_bgr(img: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def test_transmute_real_winrt_ocr_chat_banner_and_hover_tooltip():
    ocr = WinRtOcrEngine("zh-Hans-CN")
    catalog = _make_catalog()
    watcher = TransmuteRevealWatcher(ocr, catalog)
    rect = WindowRect(hwnd=1, left=0, top=0, width=2560, height=1440)

    try:
        # 1) Channel 1: Bottom-left chat announcement after picking 质变：棱彩阶 (1238)
        img_chat, draw_chat = _render_canvas()
        draw_chat.rectangle([40, 860, 820, 1140], fill=(10, 16, 26), outline=(80, 70, 45), width=2)
        draw_chat.text((70, 920), "系统提示：你获得了 【死亡之环】", fill=(245, 232, 198), font=_load_cn_font(34))
        pending_prism = PendingTransmute(
            source_augment_id="1238",
            source_name="质变：棱彩阶",
            expected_count=1,
            target_rarity="prismatic",
            started_mono=10.0,
            excluded_fading_ids=("3049", "3163"),
        )
        hits = watcher.process_frame(
            _pil_to_bgr(img_chat),
            rect,
            pending=pending_prism,
            already_owned_ids={"1238"},
            now_mono=11.0,
        )
        assert len(hits) == 1
        assert hits[0].augment.augment_id == "1015"
        assert hits[0].channel == "chat"

        # 2) Channel 2: Center reveal toast after picking 质变：黄金阶 (1237)
        watcher.reset()
        img_banner, draw_banner = _render_canvas()
        draw_banner.rectangle([940, 340, 1620, 620], fill=(12, 22, 38), outline=(200, 160, 80), width=3)
        draw_banner.text((1160, 390), "迷人蝴蝶", fill=(250, 235, 190), font=_load_cn_font(44))
        draw_banner.text((1000, 470), "黄金阶 强化符文：治疗护盾积聚蝴蝶齐射", fill=(210, 220, 235), font=_load_cn_font(28))
        pending_gold = PendingTransmute(
            source_augment_id="1237",
            source_name="质变：黄金阶",
            expected_count=1,
            target_rarity="gold",
            started_mono=20.0,
            excluded_fading_ids=("3049",),  # fading unpicked gold card
        )
        hits_gold = watcher.process_frame(
            _pil_to_bgr(img_banner),
            rect,
            pending=pending_gold,
            already_owned_ids={"1237"},
            now_mono=21.0,
        )
        assert len(hits_gold) == 1
        assert hits_gold[0].augment.augment_id == "3163"
        assert hits_gold[0].channel == "reveal_banner"

        # Verify rarity filter blocks prismatic 死亡之环 when pending_gold expects ONLY gold!
        watcher.reset()
        hits_wrong_rarity = watcher.process_frame(
            _pil_to_bgr(img_chat),
            rect,
            pending=pending_gold,
            already_owned_ids={"1237"},
            now_mono=21.2,
        )
        assert hits_wrong_rarity == []

        # 3) Channel 3: Live Cursor Hover-Tooltip after 15s (post-reveal fallback) for 质变：混沌 (2 augments!)
        watcher.reset()
        pending_chaos = PendingTransmute(
            source_augment_id="1243",
            source_name="质变：混沌",
            expected_count=2,
            target_rarity=None,
            started_mono=30.0,
        )

        # Hover over Shop Item first -> MUST BE REJECTED because of "点击以购买"
        img_shop, draw_shop = _render_canvas()
        draw_shop.rectangle([600, 960, 1080, 1210], fill=(10, 18, 30), outline=(160, 130, 70), width=2)
        draw_shop.text((640, 985), "珠光护手", fill=(250, 235, 190), font=_load_cn_font(36))
        draw_shop.text((640, 1045), "点击以购买 · 出售价格 2100", fill=(210, 220, 235), font=_load_cn_font(26))
        shop_hits = watcher.process_frame(
            _pil_to_bgr(img_shop),
            rect,
            pending=pending_chaos,
            already_owned_ids={"1243"},
            cursor_pos=(840, 1240),
            now_mono=46.0,
        )
        assert shop_hits == []

        # Hover over Augment Slot #1 -> resolves 珠光护手 (1048)
        img_h1, draw_h1 = _render_canvas()
        draw_h1.rectangle([600, 960, 1080, 1210], fill=(10, 18, 30), outline=(210, 90, 240), width=2)
        draw_h1.text((640, 985), "珠光护手", fill=(250, 235, 190), font=_load_cn_font(36))
        draw_h1.text((640, 1045), "棱彩阶 技能伤害可以暴击并获得暴击几率", fill=(210, 220, 235), font=_load_cn_font(26))
        h1_hits = watcher.process_frame(
            _pil_to_bgr(img_h1),
            rect,
            pending=pending_chaos,
            already_owned_ids={"1243"},
            cursor_pos=(840, 1240),
            now_mono=47.0,
        )
        assert len(h1_hits) == 1
        assert h1_hits[0].augment.augment_id == "1048"
        assert h1_hits[0].channel == "hover_tooltip"

        # Simulate state update after 1st augment resolved, then hover Slot #2 -> resolves 炼狱导管 (1045)
        pending_chaos.resolved_ids.append("1048")
        img_h2, draw_h2 = _render_canvas()
        draw_h2.rectangle([680, 960, 1180, 1210], fill=(10, 18, 30), outline=(210, 90, 240), width=2)
        draw_h2.text((720, 985), "炼狱导管", fill=(250, 235, 190), font=_load_cn_font(36))
        draw_h2.text((720, 1045), "棱彩阶 技能命中施加可无限叠加的灼烧", fill=(210, 220, 235), font=_load_cn_font(26))
        h2_hits = watcher.process_frame(
            _pil_to_bgr(img_h2),
            rect,
            pending=pending_chaos,
            already_owned_ids={"1048"},
            cursor_pos=(920, 1240),
            now_mono=48.0,
        )
        assert len(h2_hits) == 1
        assert h2_hits[0].augment.augment_id == "1045"
        assert h2_hits[0].channel == "hover_tooltip"
    finally:
        ocr.close()


def test_state_machine_holds_coach_on_transmute_and_resolves_chaos_two_augments():
    sm = HexStateMachine()
    me = PlayerLiveInfo("me", "布兰德", "Brand", "ORDER", False, 6, 1, 1, 4, ())
    enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 6, 1, 1, 2, ())
    snap = LiveMatchSnapshot(game_time=120.0, my_player=me, allies=(me,), enemies=(enemy,), current_gold=1400.0)
    sm.on_live_snapshot(snap, "63", now_mono=10.0)
    assert sm.state == GameState.IN_GAME

    cards = (
        DetectedCard(0, AugmentInfo("1243", "质变：混沌", "prismatic"), 0.99, (400, 450, 700, 500), "prismatic"),
        DetectedCard(1, AugmentInfo("1015", "死亡之环", "prismatic"), 0.99, (1100, 450, 1400, 500), "prismatic"),
        DetectedCard(2, AugmentInfo("1048", "珠光护手", "prismatic"), 0.99, (1800, 450, 2100, 500), "prismatic"),
    )
    sm.on_picker_result(PickerDetectionResult(True, True, False, cards), clicked_slot=None, now_mono=20.0)
    assert sm.state == GameState.AUGMENT_PICKING

    # Player clicks slot 0 (质变：混沌) and picker closes
    sm.on_picker_result(PickerDetectionResult(False, False, False, (), 0, False, False), clicked_slot=0, now_mono=21.0)
    eff = sm.on_picker_result(PickerDetectionResult(False, False, False, (), 0, False, False), clicked_slot=0, now_mono=21.35)
    assert eff.newly_selected_augment == "1243"
    assert eff.transmute_started is True
    assert eff.coach_trigger == ""  # Held back until secondary recognition resolves!
    assert sm.selected_augments == ["1243"]
    assert sm.pending_transmute is not None
    assert sm.pending_transmute.expected_count == 2
    assert sm.pending_transmute.excluded_fading_ids == ("1015", "1048")

    # 1st augment resolves -> replaces placeholder 1243 in-place, still waiting for 2nd!
    acc1, done1 = sm.resolve_transmute_augment("1045")
    assert (acc1, done1) == (True, False)
    assert sm.selected_augments == ["1045"]
    assert sm.pending_transmute is not None and sm.pending_transmute.remaining_count == 1

    # Duplicate or another transmute rejected cleanly
    assert sm.resolve_transmute_augment("1045") == (False, False)
    assert sm.resolve_transmute_augment("1238") == (False, False)

    # 2nd augment resolves -> appends & completes transmute!
    acc2, done2 = sm.resolve_transmute_augment("3163")
    assert (acc2, done2) == (True, True)
    assert sm.selected_augments == ["1045", "3163"]
    assert sm.pending_transmute is None


def test_passive_hud_hover_auto_sync_recovers_missing_augment_and_rejects_skills():
    ocr = WinRtOcrEngine("zh-Hans-CN")
    catalog = _make_catalog()
    watcher = TransmuteRevealWatcher(ocr, catalog)
    rect = WindowRect(hwnd=1, left=0, top=0, width=2560, height=1440)
    try:
        # 1) Champion skill tooltip on bottom HUD (has 法力消耗 & no augment rarity) -> MUST BE REJECTED
        img_skill, draw_skill = _render_canvas()
        draw_skill.rectangle([680, 960, 1180, 1210], fill=(10, 18, 30), outline=(140, 120, 80), width=2)
        draw_skill.text((720, 985), "迷人蝴蝶", fill=(250, 235, 190), font=_load_cn_font(36))
        draw_skill.text((720, 1045), "法力消耗 80 · 黄金阶 发射子弹造成魔法伤害", fill=(210, 220, 235), font=_load_cn_font(24))
        # First sample registers steady start, second after 0.25s triggers scan
        assert watcher.scan_passive_hud_hover(_pil_to_bgr(img_skill), rect, set(), cursor_pos=(920, 1240), now_mono=10.0) is None
        assert watcher.scan_passive_hud_hover(_pil_to_bgr(img_skill), rect, set(), cursor_pos=(920, 1240), now_mono=10.35) is None

        # 2) Real augment tooltip on bottom HUD -> MUST AUTO-SYNC missing augment 迷人蝴蝶 (3163)
        img_aug, draw_aug = _render_canvas()
        draw_aug.rectangle([680, 960, 1180, 1210], fill=(10, 18, 30), outline=(210, 170, 80), width=2)
        draw_aug.text((720, 985), "迷人蝴蝶", fill=(250, 235, 190), font=_load_cn_font(36))
        draw_aug.text((720, 1045), "黄金阶 强化符文：治疗和护盾积聚蝴蝶齐射", fill=(210, 220, 235), font=_load_cn_font(24))
        # Move to next HUD icon and pause 0.25s
        assert watcher.scan_passive_hud_hover(_pil_to_bgr(img_aug), rect, set(), cursor_pos=(980, 1240), now_mono=11.0) is None
        hit = watcher.scan_passive_hud_hover(_pil_to_bgr(img_aug), rect, set(), cursor_pos=(980, 1240), now_mono=11.35)
        assert hit is not None
        assert hit.augment.augment_id == "3163"
        assert hit.channel == "hud_hover_sync"
    finally:
        ocr.close()


def test_pandora_four_augments_multiline_chat_with_noise_wrap_and_extended_window():
    assert TransmuteRevealWatcher.ACTIVE_REVEAL_WINDOW_S == 12.0

    cues = get_transmute_cues("zh_cn")
    assert TransmuteRevealWatcher._is_chat_noise_line("[队伍] 玩家：打团", cues) is True
    assert TransmuteRevealWatcher._is_chat_noise_line("[全队] 对手：推塔", cues) is True
    assert TransmuteRevealWatcher._is_chat_noise_line("路人甲：快撤退", cues) is True
    assert TransmuteRevealWatcher._is_chat_noise_line("亚托克斯 击杀了 金克丝", cues) is True
    assert TransmuteRevealWatcher._is_chat_noise_line("点击以购买", cues) is True
    assert TransmuteRevealWatcher._is_chat_noise_line("系统提示：你获得了 【死亡之环】", cues) is False
    assert TransmuteRevealWatcher._is_chat_noise_line("系统：死亡之环", cues) is False
    assert TransmuteRevealWatcher._is_chat_noise_line("质变：黄金阶", cues) is False
    assert TransmuteRevealWatcher._is_chat_noise_line("珠光护手", cues) is False

    ocr = WinRtOcrEngine("zh-Hans-CN")
    catalog = _make_catalog()
    watcher = TransmuteRevealWatcher(ocr, catalog)
    rect = WindowRect(hwnd=1, left=0, top=0, width=2560, height=1440)

    try:
        # 1) 4-card Pandora chat lines inside bottom-left chat box (with noise + wrapped 4th augment) at elapsed=13.5s
        img_pandora, draw_p = _render_canvas()
        draw_p.rectangle([40, 720, 960, 1120], fill=(10, 16, 26), outline=(80, 70, 45), width=2)
        font_chat = _load_cn_font(28)
        chat_lines = [
            "系统提示：你获得了 死亡之环",
            "珠光护手",
            "[队伍] 玩家：打团",
            "炼狱导管",
            "没法力，",
            "没问题",
        ]
        for idx, txt in enumerate(chat_lines):
            draw_p.text((65, 745 + idx * 52), txt, fill=(245, 232, 198), font=font_chat)

        pending_pandora = PendingTransmute(
            source_augment_id="12317",
            source_name="潘朵拉的盒子",
            expected_count=4,
            target_rarity=None,
            started_mono=10.0,
            replaces_all=True,
        )
        hits = watcher.process_frame(
            _pil_to_bgr(img_pandora),
            rect,
            pending=pending_pandora,
            already_owned_ids={"12317"},
            now_mono=23.5,  # elapsed = 13.5s (> 12.0s ACTIVE_REVEAL_WINDOW_S, <= 16.0s effective_window_s)
        )
        assert len(hits) == 4
        assert {h.augment.augment_id for h in hits} == {"1015", "1048", "1045", "3059"}
        assert all(h.channel == "chat" for h in hits)
        diag = watcher.last_trace_diagnostics()
        assert diag["elapsed_s"] == 13.5
        assert "chat" in diag["channels_scanned"]

        # 2) Single-target transmute (expected_count=1) still stops active chat/banner scan after 12.0s
        watcher.reset()
        pending_single = PendingTransmute(
            source_augment_id="1238",
            source_name="质变：棱彩阶",
            expected_count=1,
            target_rarity="prismatic",
            started_mono=10.0,
        )
        hits_expired = watcher.process_frame(
            _pil_to_bgr(img_pandora),
            rect,
            pending=pending_single,
            already_owned_ids={"1238"},
            now_mono=23.5,  # elapsed = 13.5s > 12.0s
        )
        assert hits_expired == []
        assert watcher.last_trace_diagnostics()["channels_scanned"] == []

        # 3) Multi-target (expected_count >= 2) in fast chat window (0..1.2s) MUST NOT skip reveal_banner when chat hits partial
        watcher.reset()
        img_partial, draw_part = _render_canvas()
        draw_part.rectangle([40, 860, 820, 1140], fill=(10, 16, 26), outline=(80, 70, 45), width=2)
        draw_part.text((70, 920), "系统提示：你获得了 【死亡之环】", fill=(245, 232, 198), font=_load_cn_font(34))
        draw_part.rectangle([940, 340, 1620, 620], fill=(12, 22, 38), outline=(200, 160, 80), width=3)
        draw_part.text((1160, 390), "珠光护手", fill=(250, 235, 190), font=_load_cn_font(44))
        draw_part.text((1000, 470), "棱彩阶 强化符文：技能可以暴击", fill=(210, 220, 235), font=_load_cn_font(28))
        pending_chaos = PendingTransmute(
            source_augment_id="1243",
            source_name="质变：混沌",
            expected_count=2,
            target_rarity=None,
            started_mono=30.0,
        )
        hits_fast = watcher.process_frame(
            _pil_to_bgr(img_partial),
            rect,
            pending=pending_chaos,
            already_owned_ids={"1243"},
            now_mono=30.5,  # elapsed = 0.5s <= FAST_CHAT_FIRST_WINDOW_S
        )
        assert {h.augment.augment_id for h in hits_fast} == {"1015", "1048"}
        assert watcher.last_trace_diagnostics()["channels_scanned"] == ["chat", "reveal_banner"]
    finally:
        ocr.close()


def test_v159_pandora_batch_evaluation_and_timeout_dedup(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from hex_helper.app import HexHelperController
    from hex_helper.config import AppConfig
    from hex_helper.data.static_assets import StaticAssetsManager
    from hex_helper.data.store import DataStore
    from hex_helper.vision.detector import DetectedCard, PickerDetectionResult

    static = StaticAssetsManager(tmp_path)
    store = DataStore(static)
    for aid, nm, rar in (
        ("12317", "潘朵拉的盒子", "prismatic"),
        ("1015", "死亡之环", "prismatic"),
        ("1048", "珠光护手", "prismatic"),
        ("1045", "炼狱导管", "prismatic"),
        ("3059", "双刀流", "prismatic"),
    ):
        store._augments[aid] = AugmentInfo(aid, nm, rar)

    def _make_ctl() -> tuple[HexHelperController, list[str], list[str]]:
        ctl = object.__new__(HexHelperController)
        ctl._devlab_active = False
        ctl._aug_source_by_id = {}
        ctl._transmute_assessed_ids = set()
        ctl.cfg = AppConfig()
        ctl.cfg.auto_trigger_coach = True
        ctl.store = store
        ctl.sm = HexStateMachine(store=store)
        ctl.transmute_watcher = None
        ctl.edge_drawer = SimpleNamespace(
            set_pending_transmute=lambda *_a, **_kw: None,
            flash_new_augment=lambda *_a, **_kw: None,
        )  # type: ignore[assignment]
        assessed: list[str] = []
        coach_calls: list[str] = []
        ctl._flag_if_transformative_augment = lambda aid: assessed.append(str(aid))  # type: ignore[method-assign]
        ctl._save_match_state = lambda: None  # type: ignore[method-assign]
        ctl._refresh_drawer_view = lambda: None  # type: ignore[method-assign]
        ctl._push_recent_unrecorded_augments = lambda: None  # type: ignore[method-assign]
        ctl._is_any_coach_online = lambda: True  # type: ignore[method-assign]
        ctl.trigger_coach_request = lambda reason: coach_calls.append(reason)  # type: ignore[method-assign]
        return ctl, assessed, coach_calls

    # Scenario 1: All 4 Pandora augments resolve normally -> skip intermediate calls, batch assess on completion!
    ctl1, assessed1, coach1 = _make_ctl()
    me = PlayerLiveInfo("me", "布兰德", "Brand", "ORDER", False, 6, 1, 1, 4, ())
    enemy = PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 6, 1, 1, 2, ())
    ctl1.sm.on_live_snapshot(LiveMatchSnapshot(120.0, me, (me,), (enemy,), 1400.0), "63", now_mono=10.0)
    ctl1.sm.selected_augments = ["1101", "1102", "1103"]
    ctl1.sm.on_picker_result(
        PickerDetectionResult(
            True,
            True,
            False,
            (
                DetectedCard(0, store.get_augment("12317"), 0.99, (400, 450, 700, 500), "prismatic"),
                DetectedCard(1, store.get_augment("1015"), 0.99, (1100, 450, 1400, 500), "prismatic"),
                DetectedCard(2, store.get_augment("1048"), 0.99, (1800, 450, 2100, 500), "prismatic"),
            ),
        ),
        clicked_slot=None,
        now_mono=15.0,
    )
    ctl1.sm.on_picker_result(PickerDetectionResult(False, False, False, (), 0, False, False), clicked_slot=0, now_mono=16.0)
    eff = ctl1.sm.on_picker_result(PickerDetectionResult(False, False, False, (), 0, False, False), clicked_slot=0, now_mono=16.4)
    assert eff.transmute_started is True
    assert ctl1.sm.pending_transmute is not None and ctl1.sm.pending_transmute.expected_count == 4

    for intermediate_id in ("1015", "1048", "1045"):
        ctl1._on_resolve_transmute_augment(intermediate_id, source="ocr")
        assert assessed1 == []
        assert coach1 == []

    ctl1._on_resolve_transmute_augment("3059", source="ocr")
    assert ctl1.sm.pending_transmute is None
    assert assessed1 == ["1015", "1048", "1045", "3059"]
    assert coach1 == ["augment_selected"]

    # Scenario 2: 16s timeout fires partial_coach_fired on first 3, then late 4th arrives -> evaluates ONLY 4th!
    ctl2, assessed2, coach2 = _make_ctl()
    ctl2.sm.state = GameState.IN_GAME
    ctl2.sm.selected_augments = ["1015", "1048", "1045", "12317"]
    ctl2.sm.start_transmute_if_applicable("12317", now_mono=10.0)
    assert ctl2.sm.pending_transmute is not None and ctl2.sm.pending_transmute.expected_count == 4
    for intermediate_id in ("1015", "1048", "1045"):
        ctl2._on_resolve_transmute_augment(intermediate_id, source="ocr")
    assert assessed2 == []

    pt = ctl2.sm.pending_transmute
    assert pt is not None
    pt.partial_coach_fired = True
    ctl2._assess_transmute_batch_once(pt.resolved_ids)
    ctl2.trigger_coach_request("augment_selected")
    assert assessed2 == ["1015", "1048", "1045"]
    assert coach2 == ["augment_selected"]

    ctl2._on_resolve_transmute_augment("3059", source="hover_tooltip")
    assert assessed2 == ["1015", "1048", "1045", "3059"]
    assert coach2 == ["augment_selected", "augment_selected"]


def test_transmute_single_char_2111_bang_bracket_unbracket_and_tooltip_gates():
    from hex_helper.vision.ocr_winrt import OcrLine

    catalog = _make_catalog() + [AugmentInfo("2111", "邦！", "gold")]
    rect = WindowRect(hwnd=1, left=0, top=0, width=2560, height=1440)
    frame = np.full((1440, 2560, 3), 30, dtype=np.uint8)
    frame[::2, ::2] = 70  # Ensure std(gray) >= 10 on any crop

    class _StubOcr:
        def __init__(self, lines_by_call: list[list[OcrLine]]) -> None:
            self._lines_by_call = list(lines_by_call)

        def recognize_lines(self, _crop: np.ndarray, dual_pass: bool = True) -> list[OcrLine]:
            if self._lines_by_call:
                return self._lines_by_call.pop(0)
            return []

    pending_chaos = PendingTransmute(
        source_augment_id="1243",
        source_name="质变：混沌",
        expected_count=2,
        target_rarity=None,
        started_mono=10.0,
    )
    pending_gold = PendingTransmute(
        source_augment_id="1237",
        source_name="质变：黄金阶",
        expected_count=1,
        target_rarity="gold",
        started_mono=10.0,
    )

    # 1. Bracketed 【邦】 and 【邦！】 under Chaos Transmute (target_rarity=None) -> allowed
    for chat_line in ("系统提示：你获得了 【邦】", "系统提示：你获得了 【邦！】"):
        watcher = TransmuteRevealWatcher(_StubOcr([[OcrLine(chat_line, 40, 40, 320, 32)]]), catalog)  # type: ignore[arg-type]
        hits = watcher.process_frame(frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0)
        assert [h.augment.augment_id for h in hits] == ["2111"]
        assert hits[0].channel == "chat"

    # 2. Unbracketed '邦！' with explicit bang -> allowed (including multi-line Chaos chat)
    watcher_bang = TransmuteRevealWatcher(
        _StubOcr([[OcrLine("系统提示：你获得了 邦！", 40, 40, 320, 32)]]),  # type: ignore[arg-type]
        catalog,
    )
    hits_bang = watcher_bang.process_frame(
        frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0
    )
    assert [h.augment.augment_id for h in hits_bang] == ["2111"]

    watcher_multi = TransmuteRevealWatcher(
        _StubOcr(
            [
                [
                    OcrLine("系统提示：你获得了 珠光护手", 40, 40, 320, 32),
                    OcrLine("邦！", 40, 90, 80, 32),
                ]
            ]
        ),  # type: ignore[arg-type]
        catalog,
    )
    hits_multi = watcher_multi.process_frame(
        frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0
    )
    assert [h.augment.augment_id for h in hits_multi] == ["1048", "2111"]

    # 3. Unbracketed bare '邦' WITHOUT '!' / '！' -> MUST be rejected even under target_rarity='gold'
    for pend in (pending_chaos, pending_gold):
        watcher_bare = TransmuteRevealWatcher(
            _StubOcr([[OcrLine("系统提示：你获得了 邦", 40, 40, 300, 32)], []]),  # type: ignore[arg-type]
            catalog,
        )
        assert (
            watcher_bare.process_frame(frame, rect, pending=pend, already_owned_ids={pend.source_augment_id}, now_mono=11.0)
            == []
        )

    watcher_multi_bare = TransmuteRevealWatcher(
        _StubOcr(
            [
                [
                    OcrLine("系统提示：你获得了 珠光护手", 40, 40, 320, 32),
                    OcrLine("邦", 40, 90, 40, 32),
                ],
                [],
            ]
        ),  # type: ignore[arg-type]
        catalog,
    )
    hits_multi_bare = watcher_multi_bare.process_frame(
        frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0
    )
    assert [h.augment.augment_id for h in hits_multi_bare] == ["1048"]

    # 4. Unbracketed false positives ('城邦护盾！', '的！') -> rejected
    for bad_line in ("系统提示：你获得了 城邦护盾！", "系统提示：你获得了 的！"):
        watcher_bad = TransmuteRevealWatcher(
            _StubOcr([[OcrLine(bad_line, 40, 40, 320, 32)], []]),  # type: ignore[arg-type]
            catalog,
        )
        assert (
            watcher_bad.process_frame(frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0)
            == []
        )

    # 5. Reveal banner & passive HUD hover: bare '邦' + '黄金阶 强化符文' resolves 2111, wrong rarity or noise rejected
    watcher_banner = TransmuteRevealWatcher(
        _StubOcr(
            [
                [],
                [
                    OcrLine("邦", 200, 80, 40, 36),
                    OcrLine("黄金阶 强化符文：造成额外真实伤害", 100, 140, 360, 28),
                ],
            ]
        ),  # type: ignore[arg-type]
        catalog,
    )
    banner_hits = watcher_banner.process_frame(
        frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0
    )
    assert [h.augment.augment_id for h in banner_hits] == ["2111"]
    assert banner_hits[0].channel == "reveal_banner"

    watcher_wrong_rarity = TransmuteRevealWatcher(
        _StubOcr(
            [
                [],
                [
                    OcrLine("邦", 200, 80, 40, 36),
                    OcrLine("白银阶 强化符文：描述文本长度足够", 100, 140, 360, 28),
                ],
            ]
        ),  # type: ignore[arg-type]
        catalog,
    )
    assert (
        watcher_wrong_rarity.process_frame(
            frame, rect, pending=pending_chaos, already_owned_ids={"1243"}, now_mono=11.0
        )
        == []
    )

    watcher_hud = TransmuteRevealWatcher(
        _StubOcr(
            [
                [
                    OcrLine("邦", 120, 40, 40, 36),
                    OcrLine("黄金阶 强化符文：造成额外真实伤害", 80, 100, 360, 28),
                ]
            ]
        ),  # type: ignore[arg-type]
        catalog,
    )
    assert watcher_hud.scan_passive_hud_hover(frame, rect, set(), cursor_pos=(920, 1240), now_mono=10.0) is None
    hud_hit = watcher_hud.scan_passive_hud_hover(frame, rect, set(), cursor_pos=(920, 1240), now_mono=10.3)
    assert hud_hit is not None and hud_hit.augment.augment_id == "2111"
