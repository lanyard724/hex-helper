"""Regression and robustness tests for v1.7.1 W2-3 pure OpenCV/NumPy card layout locator."""

from __future__ import annotations

import ast
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from hex_helper.config import NormalizedRect
from hex_helper.data.provider import AugmentInfo
from hex_helper.vision.capture import CaptureResult, WindowRect
from hex_helper.vision.card_layout_locator import (
    CardBox,
    RerollTransitionGuard,
    compute_frame_motion_energy,
    locate_augment_card_boxes,
)
from hex_helper.vision.detector import AugmentPickerDetector
from hex_helper.vision.matcher import AugmentMatcher
from hex_helper.vision.ocr_winrt import OcrLine
from hex_helper.vision.worker import HexVisionWorker, VisionTickContext

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCATOR_PATH = REPO_ROOT / "src" / "hex_helper" / "vision" / "card_layout_locator.py"

# BGR border palettes aligned with LoL ARAM Mayhem rarity frames
_RARITY_BGR: dict[str, tuple[int, int, int]] = {
    "silver": (210, 204, 196),
    "gold": (55, 175, 225),
    "prismatic": (225, 95, 215),
}


def _render_picker_scene(
    w: int,
    h: int,
    *,
    num_cards: int = 3,
    rarities: tuple[str, ...] = ("silver", "gold", "prismatic"),
    bg_mode: str = "textured_dark",
    x_shift_ratio: float = 0.0,
    seed: int = 7,
    side_distractors: bool = False,
    overlay_badge_on_slot: int | None = None,
    fake_overlay_card: bool = False,
) -> tuple[np.ndarray, list[tuple[int, int, int, int]], list[tuple[int, int, int, int]]]:
    """Render a synthetic augment picker frame returning (frame_bgr, expected_card_xywh, exclude_rects)."""
    rng = np.random.default_rng(seed)
    if bg_mode == "snow_bright":
        base = rng.integers(175, 228, size=(h, w, 3), dtype=np.uint8)
        frame = cv2.GaussianBlur(base, (5, 5), 0)
    elif bg_mode == "dark_scrim":
        frame = np.full((h, w, 3), (26, 20, 14), dtype=np.uint8)
        noise = rng.integers(0, 14, size=(h, w, 3), dtype=np.uint8)
        frame = np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    else:
        raw = rng.integers(32, 130, size=(h, w, 3), dtype=np.uint8)
        frame = cv2.GaussianBlur(raw, (7, 7), 0)

    ref_w = min(float(w), float(h) * (16.0 / 9.0))
    if num_cards == 4:
        norm_xs = (0.185, 0.395, 0.605, 0.815)
        cw = int(round(ref_w * 0.165))
    else:
        norm_xs = (0.27, 0.50, 0.73)
        cw = int(round(ref_w * 0.172))
    ch = int(round(h * 0.44))
    y0 = int(round(h * 0.28))
    thickness = max(3, int(round(h * 0.0055)))
    header_h = max(14, int(round(ch * 0.09)))
    ref_left = (float(w) - ref_w) * 0.5 + x_shift_ratio * ref_w

    expected: list[tuple[int, int, int, int]] = []
    exclude_rects: list[tuple[int, int, int, int]] = []

    for idx, nx in enumerate(norm_xs):
        cx = int(round(ref_left + nx * ref_w))
        x0 = max(2, min(w - cw - 2, cx - cw // 2))
        x1 = x0 + cw
        y1 = y0 + ch
        rarity = rarities[idx % len(rarities)]
        bcol = _RARITY_BGR[rarity]

        # Dark card interior + subtle art/title luminance contrast
        frame[y0:y1, x0:x1] = (42, 28, 20)
        # Header rarity bar and crisp outer frame
        cv2.rectangle(frame, (x0, y0), (x1 - 1, y0 + header_h), bcol, -1)
        cv2.rectangle(frame, (x0, y0), (x1 - 1, y1 - 1), bcol, thickness=thickness)
        # Bright title bar placeholder near 38% height inside card
        ty0 = y0 + int(ch * 0.36)
        ty1 = ty0 + max(8, int(ch * 0.055))
        tx0 = x0 + int(cw * 0.22)
        tx1 = x1 - int(cw * 0.22)
        frame[ty0:ty1, tx0:tx1] = (232, 226, 214)
        expected.append((x0, y0, cw, ch))

        if overlay_badge_on_slot == idx:
            # Bright cyan overlay badge overlapping top border (simulates HexHelper badge chrome)
            bl = x0 + int(cw * 0.12)
            br = x1 - int(cw * 0.12)
            bt = max(0, y0 - int(h * 0.01))
            bb = y0 + int(ch * 0.20)
            frame[bt:bb, bl:br] = (245, 225, 20)
            exclude_rects.append((bl, bt, br, bb))

    if side_distractors and w > int(h * 1.9):
        # Put bright gold/cyan card-shaped distractors in ultrawide side margins outside center 16:9 domain
        dw = int(round(ref_w * 0.12))
        dh = int(round(h * 0.36))
        dy0 = int(round(h * 0.30))
        for dx0 in (max(0, int(w * 0.015)), max(0, w - dw - int(w * 0.015))):
            frame[dy0 : dy0 + dh, dx0 : dx0 + dw] = (30, 22, 18)
            cv2.rectangle(frame, (dx0, dy0), (dx0 + dw, dy0 + dh), (55, 175, 225), thickness=thickness)

    if fake_overlay_card:
        # Inject an excluded black-gold-cyan overlay block right beside the cards inside search domain
        fw = int(round(ref_w * 0.16))
        fh = int(round(h * 0.42))
        fx0 = max(0, int(round(ref_left + 0.02 * ref_w)))
        fy0 = int(round(h * 0.28))
        frame[fy0 : fy0 + fh, fx0 : fx0 + fw] = (18, 16, 14)
        cv2.rectangle(frame, (fx0, fy0), (fx0 + fw, fy0 + fh), (245, 210, 45), thickness=thickness + 2)
        exclude_rects.append((fx0, fy0, fx0 + fw, fy0 + fh))

    return frame, expected, exclude_rects


def _box_iou(a: tuple[int, int, int, int], b: CardBox) -> float:
    ax0, ay0, aw, ah = a
    ax1, ay1 = ax0 + aw, ay0 + ah
    bx0, by0, bx1, by1 = b.x, b.y, b.x + b.w, b.y + b.h
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    union = aw * ah + b.w * b.h - inter
    return float(inter) / float(max(1, union))


def _make_catalog() -> list[AugmentInfo]:
    return [
        AugmentInfo("3058", "嗡嗡怪兽", "gold"),
        AugmentInfo("3081", "命运之武器", "gold"),
        AugmentInfo("3131", "屹立不倒", "gold"),
        AugmentInfo("2119", "过量延伸者", "gold"),
    ]


# ---------------------------------------------------------------------------
# 1. Zero new native/third-party dependency guard (DL-10)
# ---------------------------------------------------------------------------


def test_locator_uses_only_stdlib_cv2_and_numpy() -> None:
    tree = ast.parse(LOCATOR_PATH.read_text(encoding="utf-8"), filename=str(LOCATOR_PATH))
    allowed_roots = set(sys.stdlib_module_names) | {"cv2", "numpy", "__future__"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    disallowed = sorted(mod for mod in imported if mod not in allowed_roots)
    assert disallowed == [], f"Unexpected third-party deps in card_layout_locator.py: {disallowed}"
    assert "onnxruntime" not in imported


# ---------------------------------------------------------------------------
# 2. Multi-resolution, ultrawide 21:9, DPI scaling, and 4-card layouts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "w,h,bg_mode,x_shift,side_distractors",
    [
        (1920, 1080, "textured_dark", 0.0, False),      # 16:9 standard
        (1920, 1080, "snow_bright", 0.0, False),        # 16:9 bright snow backdrop
        (1920, 1080, "dark_scrim", 0.0, False),         # 16:9 dark modal scrim
        (2560, 1080, "textured_dark", 0.0, True),       # 21:9 ultrawide + side clutter
        (3440, 1440, "textured_dark", 0.04, True),      # 21:9 QHD ultrawide + offset + side clutter
        (1536, 864, "textured_dark", 0.0, False),       # 125% DPI windowed (1920/1.25)
        (1280, 720, "textured_dark", -0.03, False),     # 150% DPI windowed (1920/1.5)
        (1097, 617, "textured_dark", 0.0, False),       # 175% DPI windowed (1920/1.75)
    ],
)
def test_locate_three_cards_across_resolutions_and_latency(
    w: int,
    h: int,
    bg_mode: str,
    x_shift: float,
    side_distractors: bool,
) -> None:
    frame, expected, _excl = _render_picker_scene(
        w,
        h,
        num_cards=3,
        rarities=("silver", "gold", "prismatic"),
        bg_mode=bg_mode,
        x_shift_ratio=x_shift,
        side_distractors=side_distractors,
        seed=17 + w % 13,
    )
    # Warm up once to avoid first-call OpenCV dispatch overhead skewing latency measurement
    locate_augment_card_boxes(frame)

    t0 = time.perf_counter()
    boxes, diag = locate_augment_card_boxes(frame)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert diag["reason"] == "ok"
    assert len(boxes) == 3, f"Expected 3 cards at {w}x{h} ({bg_mode}), got {len(boxes)} diag={diag}"
    assert elapsed_ms < 60.0, f"Locator latency too high at {w}x{h}: {elapsed_ms:.2f}ms"
    assert diag["elapsed_ms"] < 60.0

    for exp_xywh, box in zip(expected, boxes):
        iou = _box_iou(exp_xywh, box)
        assert iou >= 0.72, f"Low IoU {iou:.3f} at {w}x{h}: exp={exp_xywh} got={box}"
        assert 0.40 <= box.confidence <= 1.0

    assert [b.rarity_hint for b in boxes] == ["silver", "gold", "prismatic"]


def test_locate_four_card_layout_16_9_and_21_9() -> None:
    for w, h in ((1920, 1080), (2560, 1080)):
        frame, expected, _ = _render_picker_scene(
            w,
            h,
            num_cards=4,
            rarities=("silver", "gold", "prismatic", "gold"),
            bg_mode="textured_dark",
            side_distractors=(w == 2560),
            seed=99,
        )
        boxes, diag = locate_augment_card_boxes(frame)
        assert diag["reason"] == "ok"
        assert len(boxes) == 4
        for exp_xywh, box in zip(expected, boxes):
            assert _box_iou(exp_xywh, box) >= 0.70


# ---------------------------------------------------------------------------
# 3. exclude_rects masking and invalid/blank/noise rejection
# ---------------------------------------------------------------------------


def test_exclude_rects_blocks_overlay_contamination_and_fake_card() -> None:
    frame, expected, excl_rects = _render_picker_scene(
        1920,
        1080,
        num_cards=3,
        rarities=("silver", "gold", "prismatic"),
        bg_mode="textured_dark",
        overlay_badge_on_slot=1,  # bright cyan chrome covering gold card top border
        fake_overlay_card=True,   # excluded card-shaped black-gold-cyan block
        seed=42,
    )
    boxes, diag = locate_augment_card_boxes(frame, exclude_rects=excl_rects)
    assert diag["reason"] == "ok"
    assert diag["excluded_area_ratio"] > 0.0
    assert len(boxes) == 3

    for exp_xywh, box in zip(expected, boxes):
        assert _box_iou(exp_xywh, box) >= 0.70
    # Masked cyan overlay badge must NOT pollute gold card (slot 1) into prismatic
    assert boxes[1].rarity_hint == "gold"

    # Entire frame excluded returns cleanly
    full_boxes, full_diag = locate_augment_card_boxes(frame, exclude_rects=[(0, 0, 1920, 1080)])
    assert full_boxes == []
    assert full_diag["reason"] == "fully_excluded"


def test_locate_rejects_invalid_uniform_and_noise_frames() -> None:
    empty_boxes, empty_diag = locate_augment_card_boxes(np.empty((0, 0, 3), dtype=np.uint8))
    assert empty_boxes == [] and empty_diag["reason"] == "invalid_frame" and empty_diag["aspect_ratio"] == 0.0

    tiny_boxes, tiny_diag = locate_augment_card_boxes(np.zeros((32, 64, 3), dtype=np.uint8))
    assert tiny_boxes == [] and tiny_diag["reason"] == "invalid_frame"

    black_boxes, _ = locate_augment_card_boxes(np.zeros((1080, 1920, 3), dtype=np.uint8))
    assert black_boxes == []

    rng = np.random.default_rng(123)
    noise_frame = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
    noise_boxes, _ = locate_augment_card_boxes(noise_frame)
    assert noise_boxes == []


# ---------------------------------------------------------------------------
# 4. Motion energy & RerollTransitionGuard
# ---------------------------------------------------------------------------


def test_compute_frame_motion_energy_edge_cases() -> None:
    assert compute_frame_motion_energy(None, None) == 0.0
    a = np.full((360, 640), 40, dtype=np.uint8)
    assert compute_frame_motion_energy(a, None) == 0.0
    assert compute_frame_motion_energy(None, a) == 0.0
    assert compute_frame_motion_energy(a, a) == 0.0

    # Size mismatch auto-resizes and computes exact intensity delta
    b = np.full((720, 1280), 90, dtype=np.uint8)
    energy = compute_frame_motion_energy(a, b)
    assert energy == pytest.approx(50.0, abs=0.5)


def test_reroll_transition_guard_false_passthrough_under_one_percent() -> None:
    guard = RerollTransitionGuard(motion_threshold=10.0, settle_frames=2)

    # Seed baseline static frame
    static_a = np.full((180, 320), 30, dtype=np.uint8)
    is_tr, energy = guard.update(static_a)
    assert is_tr is False and energy == 0.0

    # Simulate 200 continuous reroll animation transition frames (alternating bright flash / card sweep)
    false_passthrough = 0
    total_transition_frames = 200
    for i in range(total_transition_frames):
        frame = np.full((180, 320), 30, dtype=np.uint8)
        bar_x = (i * 29) % 240
        level = 220 if (i % 2 == 0) else 15
        frame[:, :] = 40 if (i % 2 == 0) else 185
        frame[:, bar_x : bar_x + 80] = level
        is_tr, _e = guard.update(frame)
        if not is_tr:
            false_passthrough += 1

    assert (false_passthrough / float(total_transition_frames)) <= 0.01

    # First quiet frame below threshold holds transition=True (1 < settle_frames=2)
    static_b = np.full((180, 320), 35, dtype=np.uint8)
    # Match last animation frame level first or drop straight to steady static_b sequence
    # Feed frames until below threshold starts counting:
    tr1, e1 = guard.update(static_b)
    if e1 >= 10.0:
        # Transition jump itself keeps cooldown=2; next 2 identical static_b frames count quiet frames
        tr1, _ = guard.update(static_b)
    assert tr1 is True  # quiet frame 1 of 2

    tr2, e2 = guard.update(static_b)
    assert e2 < 10.0
    assert tr2 is False  # quiet frame 2 of 2 releases cleanly

    # reset() clears cooldown and previous frame
    spike = np.full((180, 320), 230, dtype=np.uint8)
    assert guard.update(spike)[0] is True
    guard.reset()
    assert guard.update(static_b) == (False, 0.0)


# ---------------------------------------------------------------------------
# 5. AugmentPickerDetector & HexVisionWorker thin integration
# ---------------------------------------------------------------------------


def test_detector_layout_locator_hook_transition_guard_and_latency() -> None:
    catalog = _make_catalog()
    matcher = AugmentMatcher(catalog)
    card_roi = NormalizedRect(0.08, 0.24, 0.84, 0.48)
    title_roi = NormalizedRect(0.08, 0.385, 0.84, 0.052)

    class _EmptyOcr:
        def recognize_lines(self, crop: np.ndarray) -> list[OcrLine]:
            return []

    det = AugmentPickerDetector(_EmptyOcr(), matcher, card_roi, title_roi)  # type: ignore[arg-type]

    # 1) 16:9 with default is_default_roi=False -> locator NOT called on fallback miss
    frame_16_9, _, _ = _render_picker_scene(1920, 1080, num_cards=3, bg_mode="textured_dark", seed=11)
    det.process_frame(frame_16_9, WindowRect(0, 0, 1920, 1080, 1), force=True)
    assert det.last_layout_locator_diag["layout_locator_ran"] is False

    # 2) 16:9 with is_default_roi=True -> locator runs and returns 3 boxes within <60ms
    t0 = time.perf_counter()
    res_def = det.process_frame(
        frame_16_9,
        WindowRect(0, 0, 1920, 1080, 1),
        force=True,
        is_default_roi=True,
    )
    e2e_ms = (time.perf_counter() - t0) * 1000.0
    assert e2e_ms < 60.0
    assert det.last_layout_locator_diag["layout_locator_ran"] is True
    assert det.last_layout_locator_diag["located_count"] == 3
    assert res_def.diagnostics["layout_locator"]["located_count"] == 3

    # Returned diag dict is a copy (read-only property contract)
    diag_copy = det.last_layout_locator_diag
    diag_copy["mutated"] = True
    assert "mutated" not in det.last_layout_locator_diag

    # 3) 21:9 ultrawide triggers locator even when is_default_roi=False
    frame_21_9, _, _ = _render_picker_scene(
        2560,
        1080,
        num_cards=3,
        bg_mode="textured_dark",
        side_distractors=True,
        seed=21,
    )
    det.process_frame(frame_21_9, WindowRect(0, 0, 2560, 1080, 1), force=True, is_default_roi=False)
    assert det.last_layout_locator_diag["layout_locator_ran"] is True
    assert det.last_layout_locator_diag["located_count"] == 3

    # 4) Locked picker suppresses transition animation burst and resets cleanly
    tl, _, tr, _ = title_roi.to_pixels(1920, 1080)
    bw = tr - tl
    ocr_calls = 0

    class _ThreeCardOcr:
        def recognize_lines(self, crop: np.ndarray) -> list[OcrLine]:
            nonlocal ocr_calls
            ocr_calls += 1
            return [
                OcrLine("嗡嗡怪兽", x=bw * 0.14, y=24.0, w=120.0, h=28.0),
                OcrLine("命运之武器", x=bw * 0.46, y=24.0, w=120.0, h=28.0),
                OcrLine("屹立不倒", x=bw * 0.78, y=24.0, w=120.0, h=28.0),
            ]

    det_lock = AugmentPickerDetector(_ThreeCardOcr(), matcher, card_roi, title_roi)  # type: ignore[arg-type]
    # Lock on 2 stable frames
    det_lock.process_frame(frame_16_9, WindowRect(0, 0, 1920, 1080, 1))
    locked_frame = frame_16_9.copy()
    locked_frame[400:460, 400:500] = (230, 230, 230)  # tiny change (< motion_threshold)
    r_lock = det_lock.process_frame(locked_frame, WindowRect(0, 0, 1920, 1080, 1))
    assert r_lock.stable is True and len(r_lock.cards) == 3
    calls_before_burst = ocr_calls

    # Feed high-motion animation flash frame while locked
    flash = np.full_like(frame_16_9, 235)
    r_flash = det_lock.process_frame(flash, WindowRect(0, 0, 1920, 1080, 1))
    assert r_flash.picker_visible is True
    assert r_flash.rerolled is False
    assert [c.augment.augment_id for c in r_flash.cards] == ["3058", "3081", "3131"]
    assert det_lock.last_layout_locator_diag["transition_suppressed"] is True
    assert r_flash.diagnostics["transition_suppressed"] is True
    assert ocr_calls == calls_before_burst

    det_lock.reset()
    assert det_lock.last_layout_locator_diag == {}


def test_worker_preserves_fast_vanish_and_forwards_is_default_roi() -> None:
    assert HexVisionWorker.FAST_VANISH_CONFIRM_FRAMES == 2

    seen_flags: list[bool] = []
    dummy_frame = np.full((1080, 1920, 3), 32, dtype=np.uint8)
    rect = WindowRect(0, 0, 1920, 1080, 42)

    class _FakeCapturer:
        backend = "fake"
        consecutive_black_frames = 0

        def grab(self, region: Any = None) -> CaptureResult:
            return CaptureResult(frame_bgr=dummy_frame, backend="fake", is_black=False, mean_luma=32.0)

    class _SpyDetector:
        def process_frame(
            self,
            frame_bgr: np.ndarray,
            game_rect: WindowRect,
            exclude_rects: list[tuple[int, int, int, int]] | None = None,
            force: bool = False,
            capture_ms: float | None = None,
            capture_crops: bool = False,
            *,
            is_default_roi: bool = False,
        ) -> Any:
            seen_flags.append(is_default_roi)

            class _Res:
                picker_visible = False
                stable = False
                rerolled = False
                cards = ()
                cards_seen_on_frame = False
                diagnostics: dict[str, Any] = {}

            return _Res()

    @dataclass(frozen=True)
    class _ExtendedCtx(VisionTickContext):
        is_default_roi: bool = True

    worker = HexVisionWorker(
        capturer=_FakeCapturer(),  # type: ignore[arg-type]
        detector=_SpyDetector(),  # type: ignore[arg-type]
        find_window_fn=lambda: rect,
        is_foreground_fn=lambda _hwnd: True,
        primary_rect_fn=lambda: rect,
    )
    worker.update_context(VisionTickContext(game_state="IN_GAME"))
    worker.run_once(force=True)
    worker.update_context(_ExtendedCtx(game_state="IN_GAME", is_default_roi=True))
    worker.run_once(force=True)

    assert seen_flags == [False, True]
