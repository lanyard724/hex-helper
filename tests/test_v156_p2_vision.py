"""Regression tests for v1.5.6 P2-4 Vision Duplicate-ID Dedup & worker fast-vanish safety."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np

from hex_helper.config import NormalizedRect
from hex_helper.data.provider import AugmentInfo
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.detector import AugmentPickerDetector, DetectedCard
from hex_helper.vision.matcher import AugmentMatcher, MatchResult
from hex_helper.vision.ocr_winrt import OcrLine
from hex_helper.vision.worker import HexVisionWorker, VisionTickContext


def _make_catalog() -> list[AugmentInfo]:
    return [
        AugmentInfo("3058", "嗡嗡怪兽", "gold"),
        AugmentInfo("3081", "命运之武器", "gold"),
        AugmentInfo("3131", "屹立不倒", "gold"),
        AugmentInfo("2119", "过量延伸者", "gold"),
        AugmentInfo("1001", "泰坦的坚决", "prismatic"),
    ]


def _make_card(
    aug: AugmentInfo,
    *,
    confidence: float,
    cx: float,
    band_origin_x: int = 0,
    band_origin_y: int = 554,
    slot_index: int = 0,
) -> DetectedCard:
    x0 = int(round(band_origin_x + cx - 60))
    x1 = int(round(band_origin_x + cx + 60))
    return DetectedCard(
        slot_index=slot_index,
        augment=aug,
        confidence=confidence,
        screen_box=(x0, band_origin_y + 20, x1, band_origin_y + 48),
        rarity_hint=aug.rarity,
    )


def test_assign_dynamic_slots_dedups_duplicate_augment_id_3card_and_preserves_order() -> None:
    catalog = _make_catalog()
    aug_a, aug_b = catalog[0], catalog[1]
    matcher = AugmentMatcher(catalog)
    card_roi = NormalizedRect(0.08, 0.24, 0.84, 0.48)
    title_roi = NormalizedRect(0.08, 0.385, 0.84, 0.052)
    fw, fh = 2560, 1440
    tl, _tt, tr, _tb = title_roi.to_pixels(fw, fh)
    band_w = tr - tl
    cxs = [fw * gx - tl for gx in (0.27, 0.50, 0.73)]

    det = AugmentPickerDetector(SimpleNamespace(), matcher, card_roi, title_roi)  # type: ignore[arg-type]

    # Case 1: [(slot0, A, 0.94), (slot1, A, 0.78), (slot2, B, 0.91)]
    # Keeps slot 0 (A) and slot 2 (B), returns missing == (1,)
    hits = [
        (cxs[0], _make_card(aug_a, confidence=0.94, cx=cxs[0], band_origin_x=tl)),
        (cxs[1], _make_card(aug_a, confidence=0.78, cx=cxs[1], band_origin_x=tl)),
        (cxs[2], _make_card(aug_b, confidence=0.91, cx=cxs[2], band_origin_x=tl)),
    ]
    slot_matches, total_slots, missing = det._assign_dynamic_slots(
        raw_hits=hits,
        band_w=band_w,
        fw=fw,
        tl=tl,
        prev_locked_count=0,
    )
    assert total_slots == 3
    assert missing == (1,)
    assert sorted(slot_matches.keys()) == [0, 2]
    assert slot_matches[0].augment.augment_id == aug_a.augment_id
    assert slot_matches[0].confidence == 0.94
    assert slot_matches[2].augment.augment_id == aug_b.augment_id
    ids = [c.augment.augment_id for c in slot_matches.values()]
    assert len(ids) == len(set(ids))

    # Case 2: Right duplicate has higher confidence -> keeps rightmost higher-conf cluster
    hits_right_wins = [
        (cxs[0], _make_card(aug_a, confidence=0.75, cx=cxs[0], band_origin_x=tl)),
        (cxs[1], _make_card(aug_b, confidence=0.91, cx=cxs[1], band_origin_x=tl)),
        (cxs[2], _make_card(aug_a, confidence=0.95, cx=cxs[2], band_origin_x=tl)),
    ]
    sm2, ts2, miss2 = det._assign_dynamic_slots(
        raw_hits=hits_right_wins,
        band_w=band_w,
        fw=fw,
        tl=tl,
        prev_locked_count=0,
    )
    assert ts2 == 3
    assert miss2 == (0,)
    assert sorted(sm2.keys()) == [1, 2]
    assert sm2[1].augment.augment_id == aug_b.augment_id
    assert sm2[2].augment.augment_id == aug_a.augment_id
    assert sm2[2].confidence == 0.95

    # Case 3: Equal confidence tie-break keeps first/leftmost cluster
    hits_tie = [
        (cxs[0], _make_card(aug_a, confidence=0.90, cx=cxs[0], band_origin_x=tl)),
        (cxs[1], _make_card(aug_a, confidence=0.90, cx=cxs[1], band_origin_x=tl)),
        (cxs[2], _make_card(aug_b, confidence=0.91, cx=cxs[2], band_origin_x=tl)),
    ]
    sm3, ts3, miss3 = det._assign_dynamic_slots(
        raw_hits=hits_tie,
        band_w=band_w,
        fw=fw,
        tl=tl,
        prev_locked_count=0,
    )
    assert ts3 == 3
    assert miss3 == (1,)
    assert sorted(sm3.keys()) == [0, 2]
    assert sm3[0].screen_box == hits_tie[0][1].screen_box

    # Case 4: Single-card / all-duplicate collapse preserves n == 1 behavior cleanly
    hits_single = [
        (cxs[0], _make_card(aug_a, confidence=0.94, cx=cxs[0], band_origin_x=tl)),
        (cxs[2], _make_card(aug_a, confidence=0.78, cx=cxs[2], band_origin_x=tl)),
    ]
    sm1, ts1, miss1 = det._assign_dynamic_slots(
        raw_hits=hits_single,
        band_w=band_w,
        fw=fw,
        tl=tl,
        prev_locked_count=0,
    )
    assert ts1 == 3
    assert miss1 == ()
    assert list(sm1.keys()) == [0]
    assert sm1[0].augment.augment_id == aug_a.augment_id


def test_assign_dynamic_slots_dedups_duplicate_augment_id_4card() -> None:
    catalog = _make_catalog()
    aug_a, aug_b, aug_c, aug_d = catalog[0], catalog[1], catalog[2], catalog[3]
    matcher = AugmentMatcher(catalog)
    card_roi = NormalizedRect(0.08, 0.24, 0.84, 0.48)
    title_roi = NormalizedRect(0.08, 0.385, 0.84, 0.052)
    fw, fh = 1920, 1080
    tl, _tt, tr, _tb = title_roi.to_pixels(fw, fh)
    band_w = tr - tl
    cxs4 = [fw * gx - tl for gx in (0.185, 0.395, 0.605, 0.815)]

    det = AugmentPickerDetector(SimpleNamespace(), matcher, card_roi, title_roi)  # type: ignore[arg-type]

    # 4 cards where slot 1 is a weaker duplicate of slot 0 -> drops slot 1, keeps slots {0, 2, 3}, missing == (1,)
    hits4 = [
        (cxs4[0], _make_card(aug_a, confidence=0.94, cx=cxs4[0], band_origin_x=tl)),
        (cxs4[1], _make_card(aug_a, confidence=0.78, cx=cxs4[1], band_origin_x=tl)),
        (cxs4[2], _make_card(aug_b, confidence=0.91, cx=cxs4[2], band_origin_x=tl)),
        (cxs4[3], _make_card(aug_c, confidence=0.92, cx=cxs4[3], band_origin_x=tl)),
    ]
    for prev_locked in (0, 4):
        sm, total_slots, missing = det._assign_dynamic_slots(
            raw_hits=hits4,
            band_w=band_w,
            fw=fw,
            tl=tl,
            prev_locked_count=prev_locked,
        )
        assert total_slots == 4
        assert missing == (1,)
        assert sorted(sm.keys()) == [0, 2, 3]
        assert [sm[s].augment.augment_id for s in (0, 2, 3)] == [
            aug_a.augment_id,
            aug_b.augment_id,
            aug_c.augment_id,
        ]

    # Also verify >4 hits with a duplicate dedups BEFORE the >4 cap so all 4 real cards survive
    spurious_5_hits = [
        (cxs4[0], _make_card(aug_a, confidence=0.94, cx=cxs4[0], band_origin_x=tl)),
        (cxs4[1], _make_card(aug_b, confidence=0.80, cx=cxs4[1], band_origin_x=tl)),
        (cxs4[1] + band_w * 0.12, _make_card(aug_a, confidence=0.90, cx=cxs4[1] + band_w * 0.12, band_origin_x=tl)),
        (cxs4[2], _make_card(aug_c, confidence=0.85, cx=cxs4[2], band_origin_x=tl)),
        (cxs4[3], _make_card(aug_d, confidence=0.86, cx=cxs4[3], band_origin_x=tl)),
    ]
    sm5, ts5, miss5 = det._assign_dynamic_slots(
        raw_hits=spurious_5_hits,
        band_w=band_w,
        fw=fw,
        tl=tl,
        prev_locked_count=4,
    )
    assert ts5 == 4
    assert miss5 == ()
    assert [sm5[i].augment.augment_id for i in range(4)] == [
        aug_a.augment_id,
        aug_b.augment_id,
        aug_c.augment_id,
        aug_d.augment_id,
    ]


def test_match_slot_lines_unconditionally_skips_existing_augment_id_even_in_slot_core() -> None:
    catalog = _make_catalog()
    aug_a, aug_b, aug_c = catalog[0], catalog[1], catalog[2]
    matcher = AugmentMatcher(catalog)
    card_roi = NormalizedRect(0.08, 0.24, 0.84, 0.48)
    title_roi = NormalizedRect(0.08, 0.385, 0.84, 0.052)
    fw, fh = 2560, 1440
    cl, ct, cr, cb = card_roi.to_pixels(fw, fh)
    tl, tt, tr, tb = title_roi.to_pixels(fw, fh)
    band_w = tr - tl
    title_w = band_w
    title_h = tb - tt
    card_crop = np.full((cb - ct, cr - cl, 3), 24, dtype=np.uint8)

    det = AugmentPickerDetector(SimpleNamespace(), matcher, card_roi, title_roi)  # type: ignore[arg-type]

    cxs = [fw * gx - tl for gx in (0.27, 0.50, 0.73)]
    existing_matches = {
        0: _make_card(aug_a, confidence=0.95, cx=cxs[0], band_origin_x=tl, band_origin_y=tt, slot_index=0),
        2: _make_card(aug_b, confidence=0.95, cx=cxs[2], band_origin_x=tl, band_origin_y=tt, slot_index=2),
    }

    # Confirm the duplicate line's rel_x sits dead-center inside missing_slot=1 core
    dup_line = OcrLine(aug_a.name, x=band_w * 0.50 - 60.0, y=20.0, w=120.0, h=28.0)
    assert det._in_slot_core(dup_line.cx / band_w, 1, total_slots=3) is True

    # 1. Only a duplicate line inside slot 1 core -> rejected unconditionally, falls through to None
    card, meta, _nm = det._match_slot_lines(
        [dup_line],
        missing_slot=1,
        title_w=title_w,
        title_h=title_h,
        band_w=band_w,
        band_origin_x=tl,
        band_origin_y=tt,
        card_crop=card_crop,
        tl=tl,
        cl=cl,
        tt=tt,
        ct=ct,
        fh=fh,
        exclude_rects=(),
        existing_matches=existing_matches,
        total_slots=3,
    )
    assert card is None
    assert meta is None

    # 2. Duplicate line (conf=1.0) alongside a non-duplicate alternative line -> skips A and selects C
    alt_line = OcrLine(aug_c.name, x=band_w * 0.50 - 60.0, y=22.0, w=120.0, h=28.0)
    card2, meta2, _nm2 = det._match_slot_lines(
        [dup_line, alt_line],
        missing_slot=1,
        title_w=title_w,
        title_h=title_h,
        band_w=band_w,
        band_origin_x=tl,
        band_origin_y=tt,
        card_crop=card_crop,
        tl=tl,
        cl=cl,
        tt=tt,
        ct=ct,
        fh=fh,
        exclude_rects=(),
        existing_matches=existing_matches,
        total_slots=3,
    )
    assert card2 is not None
    assert card2.slot_index == 1
    assert card2.augment.augment_id == aug_c.augment_id
    assert meta2 is not None and meta2["matched_id"] == aug_c.augment_id


def test_process_frame_recovers_slot1_after_duplicate_dedup_and_skips_dup_in_recovery() -> None:
    catalog = _make_catalog()
    real_matcher = AugmentMatcher(catalog)
    aug_a, aug_b, aug_c = catalog[0], catalog[1], catalog[2]

    class _DupAliasMatcher:
        def match_line_with_diagnostics(
            self,
            raw_text: str,
            rarity_hint: str | None = None,
            min_score: float = 0.58,
        ) -> tuple[MatchResult | None, dict[str, Any]]:
            if raw_text == "NOISY_DUP_A":
                return (
                    MatchResult(augment=aug_a, score=0.78, raw_text=raw_text),
                    {
                        "raw_text": raw_text,
                        "matched": True,
                        "top1_augment_id": aug_a.augment_id,
                        "top1_augment_name": aug_a.name,
                        "top1_score": 0.78,
                        "top2_augment_id": "",
                        "top2_augment_name": "",
                        "top2_score": 0.0,
                        "margin": 0.20,
                        "seq_ratio": 0.78,
                        "jaccard_ratio": 0.78,
                        "substring_hit": False,
                        "rarity_boosted": False,
                        "is_near_miss": False,
                        "near_miss_top1_id": "",
                        "near_miss_top1_name": "",
                        "near_miss_top1_score": 0.0,
                    },
                )
            return real_matcher.match_line_with_diagnostics(raw_text, rarity_hint=rarity_hint, min_score=min_score)

        def match_line(
            self,
            raw_text: str,
            rarity_hint: str | None = None,
            min_score: float = 0.58,
        ) -> MatchResult | None:
            res, _ = self.match_line_with_diagnostics(raw_text, rarity_hint=rarity_hint, min_score=min_score)
            return res

    card_roi = NormalizedRect(0.08, 0.24, 0.84, 0.48)
    title_roi = NormalizedRect(0.08, 0.385, 0.84, 0.052)
    fw, fh = 2560, 1440
    tl, _tt, tr, _tb = title_roi.to_pixels(fw, fh)
    band_w = tr - tl
    cxs = [fw * gx - tl for gx in (0.27, 0.50, 0.73)]
    s1_start = int(band_w * AugmentPickerDetector._SLOT_SLICE_RATIOS_3[1][0])

    class _DupThenRecoverOcr:
        def recognize_lines(self, crop: np.ndarray) -> list[OcrLine]:
            if crop.shape[1] == band_w:
                return [
                    OcrLine(aug_a.name, x=cxs[0] - 60.0, y=20.0, w=120.0, h=28.0),
                    OcrLine("NOISY_DUP_A", x=cxs[1] - 60.0, y=20.0, w=120.0, h=28.0),
                    OcrLine(aug_c.name, x=cxs[2] - 60.0, y=20.0, w=120.0, h=28.0),
                ]
            # Per-slot 2x retry for slot 1 returns a dead-center duplicate of A + real slot 1 B
            rel_x_2x = (cxs[1] - s1_start - 60.0) * 2.0
            return [
                OcrLine(aug_a.name, x=rel_x_2x, y=40.0, w=240.0, h=56.0),
                OcrLine(aug_b.name, x=rel_x_2x, y=42.0, w=240.0, h=56.0),
            ]

    det = AugmentPickerDetector(_DupThenRecoverOcr(), _DupAliasMatcher(), card_roi, title_roi)  # type: ignore[arg-type]
    rng = np.random.default_rng(77)
    frame = rng.integers(20, 180, size=(fh, fw, 3), dtype=np.uint8)
    res = det.process_frame(frame, WindowRect(0, 0, fw, fh, 1), force=True)

    assert res.picker_visible is True
    assert res.stable is True
    assert [(c.slot_index, c.augment.augment_id) for c in res.cards] == [
        (0, aug_a.augment_id),
        (1, aug_b.augment_id),
        (2, aug_c.augment_id),
    ]
    assert det.recovered_slot_count == 1
    assert res.diagnostics["recovered_slots"] == [1]


def test_worker_fast_vanish_check_is_read_only_and_reports_diffs() -> None:
    ref_frame = np.full((120, 400, 3), 30, dtype=np.uint8)
    vanished_frame = np.full((60, 360, 3), 210, dtype=np.uint8)

    class _FakeCapturer:
        backend = "mss"

        def grab(self, region=None):
            return SimpleNamespace(is_black=False, frame_bgr=vanished_frame, backend="mss")

    worker = HexVisionWorker(capturer=_FakeCapturer(), clock_fn=lambda: 42.0)  # type: ignore[arg-type]
    rect = WindowRect(left=0, top=0, width=400, height=120, hwnd=1)
    augs = _make_catalog()[:3]
    cards = tuple(
        DetectedCard(slot_index=i, augment=augs[i], confidence=0.95, screen_box=(20 + i * 110, 20, 100 + i * 110, 60), rarity_hint="gold")
        for i in range(3)
    )
    worker._last_game_rect = rect
    worker._capture_picker_slot_refs(ref_frame, rect, cards)

    out_first = worker._run_fast_vanish_check(VisionTickContext(vision_gen=7, game_state="AUGMENT_PICKING"), 42.5)
    assert out_first is None
    assert worker._vanish_emitted is False

    out = worker._run_fast_vanish_check(VisionTickContext(vision_gen=7, game_state="AUGMENT_PICKING"), 42.56)
    assert out is not None
    assert out.fast_vanish_only is True
    assert out.fast_vanish_mono == 42.56
    assert out.vision_gen == 7
    assert len(out.fast_vanish_diffs) == 3
    assert all(d >= 22.0 for d in out.fast_vanish_diffs.values())
