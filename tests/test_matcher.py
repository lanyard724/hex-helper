from hex_helper.data.provider import AugmentInfo
from hex_helper.vision.detector import filter_excluded_lines
from hex_helper.vision.matcher import AugmentMatcher
from hex_helper.vision.ocr_winrt import OcrLine


def _sample_catalog() -> list[AugmentInfo]:
    return [
        AugmentInfo("1001", "泰坦的坚决", "prismatic"),
        AugmentInfo("1002", "尖端发明家", "gold"),
        AugmentInfo("1004", "回归基本功", "gold"),
        AugmentInfo("3081", "命运之武器", "gold"),
        AugmentInfo("3131", "屹立不倒", "gold"),
        AugmentInfo("3058", "嗡嗡怪兽", "gold"),
        AugmentInfo("2119", "过量延伸者", "gold"),
        AugmentInfo("1205", "物理转魔法", "silver"),
    ]


def test_matcher_exact_and_noisy_ocr():
    m = AugmentMatcher(_sample_catalog())

    r1 = m.match_line("命运之武器")
    assert r1 is not None and r1.augment.augment_id == "3081" and r1.score == 1.0

    # Noisy character substitutions & punctuation
    r2 = m.match_line("太坦的坚决!")
    assert r2 is not None and r2.augment.augment_id == "1001"

    r3 = m.match_line("回归基木功", rarity_hint="gold")
    assert r3 is not None and r3.augment.augment_id == "1004"

    # Garbage should not match
    assert m.match_line("123456") is None
    assert m.match_line("完全无关的一句话") is None


def test_overlay_exclusion_drops_self_rendered_lines():
    lines = [
        OcrLine("命运之武器", x=500, y=20, w=120, h=30),   # inside excluded overlay rect
        OcrLine("命运之武器", x=500, y=180, w=120, h=30),  # real game card below overlay
    ]
    kept = filter_excluded_lines(
        lines,
        band_origin_x=300,
        band_origin_y=400,
        exclude_rects=[(750, 400, 980, 480)],
    )
    assert len(kept) == 1
    assert kept[0].y == 180


def test_matcher_single_char_2111_bang_gate():
    import numpy as np
    from hex_helper.config import NormalizedRect
    from hex_helper.vision.capture import WindowRect
    from hex_helper.vision.detector import AugmentPickerDetector, stitch_same_row_colon_lines

    catalog = _sample_catalog() + [AugmentInfo("2111", "邦！", "gold")]
    m = AugmentMatcher(catalog)
    assert "邦" in m._single_char_entries

    # 1. Positive gates: explicit bang, gold rarity_hint, or allow_single_char_bracket
    for raw in ("邦！", "邦!", " 邦 ！ "):
        res, diag = m.match_line_with_diagnostics(raw)
        assert res is not None and res.augment.augment_id == "2111" and res.score == 1.0
        assert diag["matched"] is True

    res_gold, _ = m.match_line_with_diagnostics("邦", rarity_hint="gold")
    assert res_gold is not None and res_gold.augment.augment_id == "2111" and res_gold.score == 1.0

    res_bracket = m.match_line("邦", rarity_hint=None, allow_single_char_bracket=True)
    assert res_bracket is not None and res_bracket.augment.augment_id == "2111" and res_bracket.score == 1.0

    # 2. Negative gates: bare '邦' without bang/gold/bracket, wrong rarity, unrelated 1-char, or multi-char substrings
    assert m.match_line("邦") is None
    assert m.match_line("邦", rarity_hint="silver") is None
    assert m.match_line("邦", rarity_hint="prismatic") is None
    for noise in ("的", "一", "按", "选", "的！"):
        res_n, diag_n = m.match_line_with_diagnostics(noise, rarity_hint="gold")
        assert res_n is None and diag_n["is_near_miss"] is False
        assert m.match_line(noise, allow_single_char_bracket=True) is None
    for fp in ("城邦护盾", "城邦护盾！", "城邦", "联邦"):
        res_fp, diag_fp = m.match_line_with_diagnostics(fp, rarity_hint="gold")
        assert res_fp is None and diag_fp["is_near_miss"] is False

    # 3. Same-row bang stitching ("邦" + "！") and detector gold-card detection vs random 1-char artifacts
    stitched = stitch_same_row_colon_lines(
        [
            OcrLine("邦", x=100.0, y=20.0, w=28.0, h=28.0, pass_id=1),
            OcrLine("！", x=132.0, y=20.0, w=12.0, h=28.0, pass_id=1),
        ],
        max_slot_width=240.0,
        matcher=m,
    )
    assert "邦！" in [ln.text for ln in stitched]

    card_roi = NormalizedRect(0.08, 0.24, 0.84, 0.48)
    title_roi = NormalizedRect(0.08, 0.385, 0.84, 0.052)
    game_rect = WindowRect(hwnd=1, left=0, top=0, width=1920, height=1080)
    tl, tt, tr, _ = title_roi.to_pixels(1920, 1080)
    band_w = tr - tl

    class _BangCardOcr:
        def recognize_lines(self, crop: np.ndarray, dual_pass: bool = True, force_dual_pass: bool = False):
            return [
                OcrLine("命运之武器", x=band_w * 0.10, y=14.0, w=150.0, h=28.0),
                # Bare '邦' without bang -> relies on gold border above slot 1
                OcrLine("邦", x=band_w * 0.49, y=14.0, w=32.0, h=28.0),
                OcrLine("泰坦的坚决", x=band_w * 0.82, y=14.0, w=160.0, h=28.0),
                # Random 1-char OCR artifacts that MUST stay blocked
                OcrLine("的", x=band_w * 0.28, y=16.0, w=20.0, h=20.0),
                OcrLine("一", x=band_w * 0.68, y=16.0, w=20.0, h=20.0),
            ]

    frame = np.full((1080, 1920, 3), 24, dtype=np.uint8)
    # Paint warm gold border strip directly above center card title ("邦")
    cx_mid = tl + int(band_w * 0.50)
    frame[tt - 70 : tt + 10, cx_mid - 70 : cx_mid + 70] = (40, 155, 220)  # BGR warm gold

    det = AugmentPickerDetector(_BangCardOcr(), m, card_roi, title_roi)  # type: ignore[arg-type]
    out = det.process_frame(frame, game_rect, force=True)
    assert out.picker_visible is True
    assert [c.augment.augment_id for c in out.cards] == ["3081", "2111", "1001"]
    assert out.cards[1].rarity_hint == "gold"
    assert out.diagnostics["near_misses"] == []

    # 4. Split "邦" + "！" on dark/no-rarity frame also recovers 2111 via detector stitching, while bare "邦" stays blocked
    class _SplitBangDarkOcr:
        def recognize_lines(self, crop: np.ndarray, dual_pass: bool = True, force_dual_pass: bool = False):
            return [
                OcrLine("命运之武器", x=band_w * 0.10, y=14.0, w=150.0, h=28.0),
                OcrLine("邦", x=band_w * 0.48, y=14.0, w=28.0, h=28.0),
                OcrLine("！", x=band_w * 0.48 + 30.0, y=14.0, w=12.0, h=28.0),
                OcrLine("泰坦的坚决", x=band_w * 0.82, y=14.0, w=160.0, h=28.0),
            ]

    dark_frame = np.full((1080, 1920, 3), 24, dtype=np.uint8)
    det_split = AugmentPickerDetector(_SplitBangDarkOcr(), m, card_roi, title_roi)  # type: ignore[arg-type]
    out_split = det_split.process_frame(dark_frame, game_rect, force=True)
    assert out_split.picker_visible is True
    assert [c.augment.augment_id for c in out_split.cards] == ["3081", "2111", "1001"]
