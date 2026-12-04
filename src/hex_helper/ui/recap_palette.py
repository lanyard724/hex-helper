"""Adaptive skin palette extraction, head-safe focal resolution, bundled fonts, and lossless image primitives."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)

from hex_helper.ui.theme import ASSETS_DIR, init_hextech_fonts

_RECAP_FONT_FAMILIES_CACHE: dict[str, str] | None = None
_FONT_FILES_CHECKED = False

# Curated champion+skin focal overrides (hero_id, skin_num_or_full_id) -> (focal_x, focal_y)
SKIN_FOCAL_OVERRIDES: dict[tuple[str, int], tuple[float, float]] = {
    ("37", 5): (0.43, 0.17),      # 电玩女神 娑娜
    ("37", 37005): (0.43, 0.17),
    ("145", 15): (0.49, 0.16),    # K/DA 至臻 卡莎
    ("145", 145015): (0.49, 0.16),
    ("235", 10): (0.47, 0.19),    # 西部魔影 赛娜
    ("235", 235010): (0.47, 0.19),
    ("82", 6): (0.50, 0.17),      # 暗星 莫德凯撒
    ("82", 82006): (0.50, 0.17),
}


@dataclass(frozen=True)
class SkinPalette:
    """WCAG-guarded per-skin adaptive color palette (< 4 colors, non-white tinted ink)."""

    bg: QColor
    ink: QColor
    ink_hi: QColor
    accent: QColor
    is_monochrome_fallback: bool
    is_bright_skin: bool
    accent_contrast_on_bg: float
    ink_contrast_on_bg: float


def _srgb_channel_to_linear(c8: int) -> float:
    cs = max(0.0, min(1.0, c8 / 255.0))
    return cs / 12.92 if cs <= 0.03928 else ((cs + 0.055) / 1.055) ** 2.4


def relative_luminance(col: QColor) -> float:
    """Compute WCAG 2.1 relative luminance in [0.0, 1.0]."""
    return (
        0.2126 * _srgb_channel_to_linear(col.red())
        + 0.7152 * _srgb_channel_to_linear(col.green())
        + 0.0722 * _srgb_channel_to_linear(col.blue())
    )


def contrast_ratio(c1: QColor, c2: QColor) -> float:
    """Compute WCAG 2.1 contrast ratio >= 1.0 between two opaque QColors."""
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def measure_region_luminance(img: QImage | None, norm_rect: QRectF) -> float:
    """Sample average relative luminance inside normalized [0..1] sub-rectangle of img."""
    if img is None or img.isNull() or img.width() <= 0 or img.height() <= 0:
        return 0.0
    sw, sh = img.width(), img.height()
    rx0 = max(0, min(sw - 1, int(round(max(0.0, norm_rect.left()) * sw))))
    ry0 = max(0, min(sh - 1, int(round(max(0.0, norm_rect.top()) * sh))))
    rx1 = max(rx0 + 1, min(sw, int(round(min(1.0, norm_rect.right()) * sw))))
    ry1 = max(ry0 + 1, min(sh, int(round(min(1.0, norm_rect.bottom()) * sh))))

    probe = img if img.format() == QImage.Format.Format_ARGB32 else img.convertToFormat(QImage.Format.Format_ARGB32)
    step_x = max(1, (rx1 - rx0) // 16)
    step_y = max(1, (ry1 - ry0) // 16)
    total_l = 0.0
    cnt = 0
    for y in range(ry0, ry1, step_y):
        for x in range(rx0, rx1, step_x):
            px = probe.pixel(x, y)
            r = (px >> 16) & 0xFF
            g = (px >> 8) & 0xFF
            b = px & 0xFF
            total_l += 0.2126 * (r / 255.0) + 0.7152 * (g / 255.0) + 0.0722 * (b / 255.0)
            cnt += 1
    return total_l / float(max(1, cnt))


def _is_near_web_tactile_orange(col: QColor) -> bool:
    return abs(col.red() - 255) <= 22 and abs(col.green() - 90) <= 22 and abs(col.blue() - 31) <= 22


def _mix_colors(base: QColor, tint: QColor, tint_ratio: float) -> QColor:
    t = max(0.0, min(1.0, float(tint_ratio)))
    inv = 1.0 - t
    return QColor(
        int(round(base.red() * inv + tint.red() * t)),
        int(round(base.green() * inv + tint.green() * t)),
        int(round(base.blue() * inv + tint.blue() * t)),
    )


def _hsl_to_qcolor(h_deg: float, s: float, l: float) -> QColor:
    c = QColor()
    h_norm = (h_deg % 360.0) / 360.0
    c.setHslF(h_norm, max(0.0, min(1.0, s)), max(0.0, min(1.0, l)))
    return c.toRgb()


def _extract_skin_palette(img: QImage | None, *, won: int = 1) -> SkinPalette:
    """Extract <4-color skin palette prioritizing vivid weapon/eye/VFX hues and guarding dark/bright extremes."""
    mean_luma = 0.0
    is_mono = False
    peak_hue = 40.0 if won != 0 else 12.0
    peak_sat = 0.62

    if img is not None and not img.isNull() and img.width() > 0 and img.height() > 0:
        pw, ph = 96, 54
        probe = img.scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if probe.format() != QImage.Format.Format_ARGB32:
            probe = probe.convertToFormat(QImage.Format.Format_ARGB32)

        n_bins = 24
        bin_w = [0.0] * n_bins
        bin_cos = [0.0] * n_bins
        bin_sin = [0.0] * n_bins
        bin_sat = [0.0] * n_bins
        valid_px = 0
        total_px = pw * ph
        luma_sum = 0.0

        for y in range(ph):
            yn = (y + 0.5) / float(ph)
            for x in range(pw):
                xn = (x + 0.5) / float(pw)
                c = probe.pixelColor(x, y)
                r, g, b = c.red(), c.green(), c.blue()
                luma_sum += (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
                h_f, s_f, v_f, _ = c.getHsvF()
                if h_f < 0.0:
                    continue
                # Reject desaturated dark-gray backgrounds & clipped white highlights
                if s_f < 0.18 or v_f < 0.22:
                    continue
                if v_f > 0.94 and s_f < 0.12:
                    continue
                mid_hi = max(0.25, 1.0 - abs(v_f - 0.64) / 0.64)
                w = (s_f ** 1.6) * (0.45 + 0.55 * mid_hi)
                if 0.15 <= xn <= 0.85 and 0.10 <= yn <= 0.75:
                    w *= 1.25
                hue_deg = (h_f * 360.0) % 360.0
                b_idx = int(hue_deg // 15.0) % n_bins
                rad = math.radians(hue_deg)
                bin_w[b_idx] += w
                bin_cos[b_idx] += math.cos(rad) * w
                bin_sin[b_idx] += math.sin(rad) * w
                bin_sat[b_idx] += s_f * w
                valid_px += 1

        mean_luma = luma_sum / float(max(1, total_px))
        valid_ratio = valid_px / float(max(1, total_px))

        best_idx = -1
        best_cluster_w = 0.0
        for idx in range(n_bins):
            cw = bin_w[(idx - 1) % n_bins] + bin_w[idx] + bin_w[(idx + 1) % n_bins]
            if cw > best_cluster_w:
                best_cluster_w = cw
                best_idx = idx

        if valid_ratio < 0.004 or best_idx < 0 or best_cluster_w <= 1e-6:
            is_mono = True
        else:
            cx_sum = 0.0
            sy_sum = 0.0
            sat_sum = 0.0
            for off in (-1, 0, 1):
                bi = (best_idx + off) % n_bins
                cx_sum += bin_cos[bi]
                sy_sum += bin_sin[bi]
                sat_sum += bin_sat[bi]
            cluster_sat = sat_sum / best_cluster_w
            if cluster_sat < 0.20:
                is_mono = True
            else:
                peak_hue = (math.degrees(math.atan2(sy_sum, cx_sum)) + 360.0) % 360.0
                peak_sat = max(0.45, min(0.88, cluster_sat))
    else:
        is_mono = True

    if is_mono:
        # Monochrome / pure-black skins fall back to desaturated metallic champagne gold or cool bronze-steel (NEVER white)
        accent_base = QColor("#D4AF6A") if won != 0 else QColor("#C4A582")
        h_f, _, _, _ = accent_base.getHslF()
        accent_hue = max(0.0, h_f) * 360.0
        bg_col = _hsl_to_qcolor(accent_hue, 0.20, 0.065)
        accent_col = QColor(accent_base)
    else:
        # Shift defeat hues gently warmer if a cool skin lost, while still preserving skin identity
        eff_hue = peak_hue
        # Ensure Web Tactile Orange safety
        probe_acc = _hsl_to_qcolor(eff_hue, min(0.82, max(0.55, peak_sat)), 0.64)
        if _is_near_web_tactile_orange(probe_acc):
            eff_hue = 36.0 if won != 0 else 8.0
        bg_sat = max(0.16, min(0.32, peak_sat * 0.42))
        bg_luma = 0.062 if mean_luma < 0.45 else 0.072
        bg_col = _hsl_to_qcolor(eff_hue, bg_sat, bg_luma)

        # Tune accent lightness to guarantee >= 4.8:1 contrast on bg_col while preserving high saturation
        acc_l = 0.62
        accent_col = _hsl_to_qcolor(eff_hue, min(0.84, max(0.58, peak_sat)), acc_l)
        while contrast_ratio(accent_col, bg_col) < 4.8 and acc_l < 0.80:
            acc_l += 0.03
            accent_col = _hsl_to_qcolor(eff_hue, min(0.82, max(0.56, peak_sat)), acc_l)
        if _is_near_web_tactile_orange(accent_col):
            accent_col = _hsl_to_qcolor(38.0 if won != 0 else 6.0, 0.72, acc_l)

    # Tinted body ink: mix 12% accent hue into light neutral so dark skins NEVER render stark pure #FFFFFF
    ink_col = _mix_colors(QColor(238, 240, 244), accent_col, 0.12)
    # Clamp strictly away from pure (255, 255, 255)
    if ink_col.red() >= 253 and ink_col.green() >= 253 and ink_col.blue() >= 253:
        ink_col = _mix_colors(QColor(232, 236, 242), accent_col, 0.16)
    ink_hi = _mix_colors(QColor(246, 247, 250), accent_col, 0.08)
    if ink_hi.red() >= 254 and ink_hi.green() >= 254 and ink_hi.blue() >= 254:
        ink_hi = QColor(244, 244, 242)

    # Enforce >= 12.0:1 ink contrast on bg
    if contrast_ratio(ink_col, bg_col) < 12.0:
        ink_col = _mix_colors(QColor(244, 245, 248), accent_col, 0.10)

    return SkinPalette(
        bg=bg_col,
        ink=ink_col,
        ink_hi=ink_hi,
        accent=accent_col,
        is_monochrome_fallback=is_mono,
        is_bright_skin=(mean_luma > 0.45),
        accent_contrast_on_bg=round(contrast_ratio(accent_col, bg_col), 2),
        ink_contrast_on_bg=round(contrast_ratio(ink_col, bg_col), 2),
    )


def ensure_recap_fonts_loaded() -> dict[str, str]:
    """Idempotently register bundled Barlow Condensed, Chakra Petch & Cinzel fonts and return family map."""
    global _RECAP_FONT_FAMILIES_CACHE, _FONT_FILES_CHECKED
    try:
        init_hextech_fonts()
    except Exception:
        pass

    families = set(QFontDatabase.families())
    if not _FONT_FILES_CHECKED:
        _FONT_FILES_CHECKED = True
        fonts_dir = ASSETS_DIR / "fonts"
        if fonts_dir.is_dir():
            need_barlow = not any("barlow condensed" in f.lower() for f in families)
            need_chakra = not any("chakra petch" in f.lower() for f in families)
            need_cinzel = not any("cinzel" in f.lower() for f in families)
            for fp in sorted(fonts_dir.glob("*.ttf")) + sorted(fonts_dir.glob("*.otf")):
                lname = fp.name.lower()
                if (
                    ("barlow" in lname and need_barlow)
                    or ("chakra" in lname and need_chakra)
                    or ("cinzel" in lname and need_cinzel)
                ):
                    try:
                        QFontDatabase.addApplicationFont(str(fp))
                    except Exception:
                        pass
            families = set(QFontDatabase.families())

        # Offscreen fallback registration for Windows CJK/Symbol fonts
        if not any(
            f in families for f in ("Microsoft YaHei UI", "Noto Sans SC", "Source Han Sans SC", "Alibaba PuHuiTi")
        ):
            win_fonts = Path(r"C:\Windows\Fonts")
            if win_fonts.is_dir():
                for fname in ("msyh.ttc", "msyhbd.ttc", "seguisym.ttf", "segoeui.ttf", "segoeuib.ttf", "simhei.ttf"):
                    fp = win_fonts / fname
                    if fp.is_file():
                        try:
                            QFontDatabase.addApplicationFont(str(fp))
                        except Exception:
                            pass
                families = set(QFontDatabase.families())

    if _RECAP_FONT_FAMILIES_CACHE is not None:
        return dict(_RECAP_FONT_FAMILIES_CACHE)

    fam_lower_map = {f.lower(): f for f in sorted(families)}
    barlow = fam_lower_map.get("barlow condensed") or next(
        (f for f in sorted(families) if "barlow condensed" in f.lower()),
        "Barlow Condensed",
    )
    chakra = fam_lower_map.get("chakra petch") or next(
        (f for f in sorted(families) if "chakra petch" in f.lower()),
        "Chakra Petch",
    )
    cinzel = fam_lower_map.get("cinzel") or next(
        (f for f in sorted(families) if "cinzel" in f.lower()),
        "Cinzel",
    )

    _RECAP_FONT_FAMILIES_CACHE = {"barlow": barlow, "chakra": chakra, "cinzel": cinzel}
    return dict(_RECAP_FONT_FAMILIES_CACHE)


def _apply_font_quality(f: QFont) -> QFont:
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def cjk_heavy_font(pixel_size: int, *, letter_spacing: float = 0.0, italic: bool = False) -> QFont:
    """Heavy display font for Chinese champion titles (Alibaba PuHuiTi Heavy / Noto Sans SC Black)."""
    ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies(
        [
            "Alibaba PuHuiTi Heavy",
            "Noto Sans SC Black",
            "Noto Sans SC",
            "Source Han Sans SC",
            "HarmonyOS Sans SC",
            "DengXian",
            "Microsoft YaHei UI",
        ]
    )
    f.setPixelSize(max(10, int(round(pixel_size))))
    f.setWeight(QFont.Weight.Black)
    f.setItalic(italic)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


def cjk_serif_font(pixel_size: int, *, bold: bool = True, letter_spacing: float = 0.5) -> QFont:
    """Editorial serif font for P04 collector monograph champion titles."""
    fams = ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies(
        [
            "Noto Serif SC",
            fams["cinzel"],
            "Georgia",
            "Noto Sans SC",
            "Microsoft YaHei UI",
        ]
    )
    f.setPixelSize(max(10, int(round(pixel_size))))
    f.setWeight(QFont.Weight.Black if bold else QFont.Weight.DemiBold)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


def sans_font(pixel_size: int, bold: bool = False, letter_spacing: float = 0.0) -> QFont:
    """Clean CJK UI font prioritizing modern Noto/SourceHan/PuHuiTi/HarmonyOS/DengXian over legacy YaHei."""
    ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies(
        [
            "Noto Sans SC",
            "Source Han Sans SC",
            "Alibaba PuHuiTi",
            "HarmonyOS Sans SC",
            "DengXian",
            "Microsoft YaHei UI",
            "Segoe UI Symbol",
            "Segoe UI",
        ]
    )
    f.setPixelSize(max(9, int(round(pixel_size))))
    f.setWeight(QFont.Weight.Bold if bold else QFont.Weight.DemiBold)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


def sport_display_font(
    pixel_size: int,
    *,
    weight: QFont.Weight = QFont.Weight.Black,
    italic: bool = True,
    letter_spacing: float = 0.0,
) -> QFont:
    """Bundled Barlow Condensed display font for oversized English grades, KDA, and numeric KPIs."""
    fams = ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies([fams["barlow"], "Bahnschrift", "Noto Sans SC", "Segoe UI"])
    f.setPixelSize(max(9, int(round(pixel_size))))
    f.setWeight(weight)
    f.setItalic(italic)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


def mecha_display_font(
    pixel_size: int,
    *,
    bold: bool = True,
    italic: bool = False,
    letter_spacing: float = 0.5,
) -> QFont:
    """Bundled Chakra Petch tech display font for Endfield L02/P04 grades & hollow codenames."""
    fams = ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies([fams["chakra"], fams["barlow"], "Bahnschrift", "Noto Sans SC"])
    f.setPixelSize(max(9, int(round(pixel_size))))
    f.setWeight(QFont.Weight.Bold if bold else QFont.Weight.DemiBold)
    f.setItalic(italic)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


def latin_font(pixel_size: int, bold: bool = True, letter_spacing: float = 1.4) -> QFont:
    """Bundled Cinzel sculpted serif for classic headings and badges."""
    fams = ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies([fams["cinzel"], "Georgia", "Cambria", "Noto Sans SC"])
    f.setPixelSize(max(9, int(round(pixel_size))))
    f.setWeight(QFont.Weight.Bold if bold else QFont.Weight.DemiBold)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


def mono_font(pixel_size: int, bold: bool = False, letter_spacing: float = 0.8) -> QFont:
    """Condensed tabular telemetry font for metadata ribbons and micro-labels."""
    fams = ensure_recap_fonts_loaded()
    f = QFont()
    f.setFamilies([fams["barlow"], "Bahnschrift", "Consolas", "Noto Sans SC", "Microsoft YaHei UI"])
    f.setPixelSize(max(9, int(round(pixel_size))))
    f.setWeight(QFont.Weight.Bold if bold else QFont.Weight.DemiBold)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return _apply_font_quality(f)


# ---------------------------------------------------------------------------
# Image Loading, Lossless Focal Point & Feathering Primitives
# ---------------------------------------------------------------------------


def _load_local_image(path_str: str) -> QImage | None:
    raw = (path_str or "").strip()
    if not raw:
        return None
    p = Path(raw)
    if not p.is_file():
        return None
    img = QImage(str(p))
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return None
    return img


def _trim_loading_card_border(img: QImage) -> QImage:
    """Trim dark outer vignette framing bars from older 308x560 Riot loading portraits."""
    w, h = img.width(), img.height()
    if w < 120 or h < 180 or w >= h:
        return img
    probe = img if img.format() == QImage.Format.Format_ARGB32 else img.convertToFormat(QImage.Format.Format_ARGB32)
    bx = max(2, min(8, int(round(w * 0.025))))
    by = max(2, min(10, int(round(h * 0.018))))
    luma_sum = 0.0
    count = 0
    for x in range(1, w - 1, 4):
        for y in (1, min(h - 2, by), max(1, h - 1 - by), h - 2):
            px = probe.pixel(x, y)
            luma_sum += 0.299 * ((px >> 16) & 0xFF) + 0.587 * ((px >> 8) & 0xFF) + 0.114 * (px & 0xFF)
            count += 1
    for y in range(1, h - 1, 6):
        for x in (1, min(w - 2, bx), max(1, w - 1 - bx), w - 2):
            px = probe.pixel(x, y)
            luma_sum += 0.299 * ((px >> 16) & 0xFF) + 0.587 * ((px >> 8) & 0xFF) + 0.114 * (px & 0xFF)
            count += 1
    if count > 0 and (luma_sum / count) < 42.0:
        dx = max(4, min(w // 6, int(round(w * 0.035))))
        dy = max(4, min(h // 6, int(round(h * 0.020))))
        if w - 2 * dx >= 80 and h - 2 * dy >= 120:
            return img.copy(dx, dy, w - 2 * dx, h - 2 * dy)
    return img


def _estimate_subject_focal(img: QImage) -> tuple[float, float]:
    """Estimate normalized (focal_x, focal_y) of the primary hero figure inside splash art."""
    sw, sh = img.width(), img.height()
    if sw <= 0 or sh <= 0:
        return 0.50, 0.18
    pw, ph = 64, 36
    probe = img.scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    if probe.format() != QImage.Format.Format_ARGB32:
        probe = probe.convertToFormat(QImage.Format.Format_ARGB32)

    lum = [[0.0] * pw for _ in range(ph)]
    chroma = [[0.0] * pw for _ in range(ph)]
    for y in range(ph):
        row_l = lum[y]
        row_c = chroma[y]
        for x in range(pw):
            px = probe.pixel(x, y)
            r = (px >> 16) & 0xFF
            g = (px >> 8) & 0xFF
            b = px & 0xFF
            row_l[x] = 0.299 * r + 0.587 * g + 0.114 * b
            row_c[x] = float(max(r, g, b) - min(r, g, b))

    col_scores = [0.0] * pw
    grid = [[0.0] * pw for _ in range(ph)]
    total_w = 0.0
    for y in range(1, ph - 1):
        y_norm = (y + 0.5) / float(ph)
        vy = math.exp(-0.5 * ((y_norm - 0.30) / 0.24) ** 2)
        for x in range(1, pw - 1):
            x_norm = (x + 0.5) / float(pw)
            if x_norm < 0.12:
                hx = max(0.25, x_norm / 0.12)
            elif x_norm > 0.88:
                hx = max(0.25, (1.0 - x_norm) / 0.12)
            else:
                hx = 1.0
            gx = abs(lum[y][x + 1] - lum[y][x - 1])
            gy = abs(lum[y + 1][x] - lum[y - 1][x])
            w_px = ((gx + gy) * 1.0 + chroma[y][x] * 0.75 + max(0.0, lum[y][x] - 85.0) * 0.35) * vy * hx
            grid[y][x] = w_px
            col_scores[x] += w_px
            total_w += w_px

    if total_w <= 1e-3:
        return 0.50, 0.18

    win = 15
    best_s = 1
    cur_sum = sum(col_scores[1 : 1 + win])
    best_sum = cur_sum
    for start in range(2, pw - win):
        cur_sum += col_scores[start + win - 1] - col_scores[start - 1]
        if cur_sum > best_sum:
            best_sum = cur_sum
            best_s = start

    wx_sum = 0.0
    wy_sum = 0.0
    w_win = 0.0
    for y in range(1, ph - 1):
        y_norm = (y + 0.5) / float(ph)
        for x in range(best_s, min(pw - 1, best_s + win)):
            wt = grid[y][x]
            if wt > 0.0:
                wx_sum += ((x + 0.5) / float(pw)) * wt
                wy_sum += y_norm * wt
                w_win += wt

    if w_win <= 1e-3:
        fx = (best_s + win * 0.5) / float(pw)
        fy = 0.18
    else:
        fx = wx_sum / w_win
        fy = wy_sum / w_win

    return max(0.24, min(0.76, fx)), max(0.14, min(0.26, fy))


def _resolve_skin_focal_point(
    img: QImage | None,
    *,
    hero_id: str = "",
    skin_id: int = 0,
    mode: str = "center",
    art_kind: str = "center",
) -> tuple[float, float]:
    """Resolve head/face-protected (focal_x, focal_y) preferring 1280x720 skin_center & y in [0.14, 0.22]."""
    hid_clean = str(hero_id or "").strip()
    sid_int = int(skin_id or 0)
    skin_num = sid_int % 1000 if sid_int >= 1000 else sid_int

    override = SKIN_FOCAL_OVERRIDES.get((hid_clean, sid_int)) or SKIN_FOCAL_OVERRIDES.get((hid_clean, skin_num))
    if override is not None:
        fx, fy = override
    elif img is None or img.isNull():
        fx, fy = 0.50, 0.17
    elif art_kind == "center":
        est_x, est_y = _estimate_subject_focal(img)
        fx = 0.50 * 0.65 + est_x * 0.35
        fy = max(0.14, min(0.21, est_y * 0.75 + 0.04))
    else:
        est_x, est_y = _estimate_subject_focal(img)
        fx = est_x
        fy = max(0.14, min(0.22, est_y))

    if mode == "right":
        # Right-panel layouts show the subject centered within the right art container
        fx = max(0.36, min(0.68, fx + 0.06))
        fy = max(0.14, min(0.21, fy))
    elif mode == "tall":
        fy = max(0.14, min(0.20, fy))
    elif mode == "p04_atelier":
        fy = max(0.14, min(0.18, fy - 0.02))
    else:
        fy = max(0.14, min(0.22, fy))

    return max(0.20, min(0.80, fx)), max(0.14, min(0.22, fy))


def _load_preferred_center_art(data) -> tuple[QImage | None, str]:
    """Prefer official Riot 1280x720 centered splash, then mainImg splash, then loading portrait."""
    cent = _load_local_image(getattr(data, "skin_center_path", ""))
    if cent is not None:
        return cent, "center"
    splash = _load_local_image(getattr(data, "skin_splash_path", ""))
    if splash is not None:
        return splash, "splash"
    load = _load_local_image(getattr(data, "skin_loading_path", ""))
    if load is not None:
        return _trim_loading_card_border(load), "loading"
    return None, "none"


def _load_preferred_portrait_art(data) -> tuple[QImage | None, str]:
    """Prefer 1280x720 skin_center for crispness, falling back to splash then loading portrait."""
    return _load_preferred_center_art(data)


def _cover_crop(
    src: QImage,
    target_w: float,
    target_h: float,
    *,
    focal_x: float = 0.5,
    focal_y: float = 0.18,
    oversample: float = 2.0,
) -> QImage:
    sw, sh = src.width(), src.height()
    if sw <= 0 or sh <= 0 or target_w <= 0 or target_h <= 0:
        return src
    target_ar = target_w / target_h
    src_ar = sw / float(sh)
    if src_ar > target_ar:
        crop_h = sh
        crop_w = max(1, int(round(sh * target_ar)))
        sx = max(0, min(sw - crop_w, int(round((sw - crop_w) * focal_x))))
        sy = 0
    else:
        crop_w = sw
        crop_h = max(1, int(round(sw / target_ar)))
        sx = 0
        sy = max(0, min(sh - crop_h, int(round((sh - crop_h) * focal_y))))
    return src.copy(sx, sy, crop_w, crop_h).scaled(
        max(1, int(round(target_w * oversample))),
        max(1, int(round(target_h * oversample))),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _scale_fit_height_anchored(
    src: QImage,
    target_w: float,
    target_h: float,
    *,
    anchor_src_x: float,
    anchor_dst_x: float,
    zoom: float = 1.0,
    focal_y: float = 0.14,
    oversample: float = 2.0,
) -> tuple[QImage, QRectF]:
    """Scale src by target_h * zoom keeping exact aspect ratio and anchoring focal point at anchor_dst_x."""
    sw, sh = src.width(), src.height()
    if sw <= 0 or sh <= 0 or target_w <= 0 or target_h <= 0:
        return src, QRectF(0.0, 0.0, max(1.0, target_w), max(1.0, target_h))
    draw_h = target_h * max(1.0, float(zoom))
    draw_w = draw_h * (sw / float(sh))
    draw_x = anchor_dst_x - anchor_src_x * draw_w
    draw_y = -(draw_h - target_h) * max(0.0, min(1.0, focal_y))
    scaled = src.scaled(
        max(1, int(round(draw_w * oversample))),
        max(1, int(round(draw_h * oversample))),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return scaled, QRectF(draw_x, draw_y, draw_w, draw_h)


def _blend_with_saturation(src: QImage, sat_keep: float, tint_rgba: tuple[int, int, int, int]) -> QImage:
    argb = src.convertToFormat(QImage.Format.Format_ARGB32)
    out = QImage(argb.size(), QImage.Format.Format_ARGB32)
    if sat_keep >= 0.99:
        p = QPainter(out)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.drawImage(0, 0, argb)
    else:
        gray = argb.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(QImage.Format.Format_ARGB32)
        p = QPainter(out)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.drawImage(0, 0, gray)
        if sat_keep > 0.01:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setOpacity(max(0.0, min(1.0, sat_keep)))
            p.drawImage(0, 0, argb)
    if tint_rgba[3] > 0:
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.fillRect(out.rect(), QColor(*tint_rgba))
    p.end()
    return out


def _apply_rect_fade_mask(
    img: QImage,
    *,
    left_fade: float = 0.0,
    right_fade: float = 0.0,
    top_fade: float = 0.0,
    bottom_fade: float = 0.0,
    peak_alpha: float = 1.0,
) -> QImage:
    out = img.convertToFormat(QImage.Format.Format_ARGB32).copy()
    w, h = float(out.width()), float(out.height())
    if w <= 0.0 or h <= 0.0:
        return out
    pk = int(round(max(0.0, min(1.0, peak_alpha)) * 255))
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)

    if left_fade > 0 or right_fade > 0 or peak_alpha < 0.999:
        hg = QLinearGradient(0.0, 0.0, w, 0.0)
        hg.setColorAt(0.0, QColor(255, 255, 255, 0 if left_fade > 0 else pk))
        if left_fade > 0:
            hg.setColorAt(min(0.49, left_fade), QColor(255, 255, 255, pk))
        if right_fade > 0:
            hg.setColorAt(max(0.51, 1.0 - right_fade), QColor(255, 255, 255, pk))
            hg.setColorAt(1.0, QColor(255, 255, 255, 0))
        else:
            hg.setColorAt(1.0, QColor(255, 255, 255, pk))
        p.fillRect(out.rect(), QBrush(hg))

    if top_fade > 0 or bottom_fade > 0:
        vg = QLinearGradient(0.0, 0.0, 0.0, h)
        vg.setColorAt(0.0, QColor(255, 255, 255, 0 if top_fade > 0 else 255))
        if top_fade > 0:
            vg.setColorAt(min(0.49, top_fade), QColor(255, 255, 255, 255))
        if bottom_fade > 0:
            vg.setColorAt(max(0.51, 1.0 - bottom_fade), QColor(255, 255, 255, 255))
            vg.setColorAt(1.0, QColor(255, 255, 255, 0))
        else:
            vg.setColorAt(1.0, QColor(255, 255, 255, 255))
        p.fillRect(out.rect(), QBrush(vg))

    p.end()
    return out


def _apply_angled_fade_mask(
    img: QImage,
    *,
    angle_deg: float = 104.0,
    fade_start: float = 0.04,
    fade_end: float = 0.42,
) -> QImage:
    """Apply diagonal CSS-like mask-image feathering across an image."""
    out = img.convertToFormat(QImage.Format.Format_ARGB32).copy()
    w, h = float(out.width()), float(out.height())
    if w <= 0.0 or h <= 0.0:
        return out
    rad = math.radians(angle_deg - 90.0)
    dx = math.cos(rad)
    dy = math.sin(rad)
    cx, cy = w * 0.5, h * 0.5
    span = abs(w * dx) + abs(h * dy)
    x0, y0 = cx - dx * span * 0.5, cy - dy * span * 0.5
    x1, y1 = cx + dx * span * 0.5, cy + dy * span * 0.5

    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    g = QLinearGradient(x0, y0, x1, y1)
    s0 = max(0.0, min(0.8, fade_start))
    s1 = max(s0 + 0.05, min(0.95, fade_end))
    g.setColorAt(0.0, QColor(255, 255, 255, 0))
    if s0 > 0.0:
        g.setColorAt(s0, QColor(255, 255, 255, 0))
    g.setColorAt((s0 + s1) * 0.5, QColor(255, 255, 255, 100))
    g.setColorAt(s1, QColor(255, 255, 255, 255))
    g.setColorAt(1.0, QColor(255, 255, 255, 255))
    p.fillRect(out.rect(), QBrush(g))
    p.end()
    return out


def _chamfer_path(rect: QRectF, chamfer: float) -> QPainterPath:
    c = max(0.0, min(chamfer, rect.width() * 0.45, rect.height() * 0.45))
    x0, y0, x1, y1 = rect.left(), rect.top(), rect.right(), rect.bottom()
    path = QPainterPath()
    path.moveTo(x0 + c, y0)
    path.lineTo(x1 - c, y0)
    path.lineTo(x1, y0 + c)
    path.lineTo(x1, y1 - c)
    path.lineTo(x1 - c, y1)
    path.lineTo(x0 + c, y1)
    path.lineTo(x0, y1 - c)
    path.lineTo(x0, y0 + c)
    path.closeSubpath()
    return path


def _draw_diamond(p: QPainter, cx: float, cy: float, radius: float, color: QColor) -> None:
    poly = QPolygonF(
        [
            QPointF(cx, cy - radius),
            QPointF(cx + radius, cy),
            QPointF(cx, cy + radius),
            QPointF(cx - radius, cy),
        ]
    )
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPolygon(poly)
    p.restore()


def _draw_crosshair(p: QPainter, x: float, y: float, r: float = 4.0, col: QColor | None = None) -> None:
    p.save()
    p.setPen(QPen(col or QColor(200, 170, 110, 130), 1.0))
    p.drawLine(QPointF(x - r, y), QPointF(x + r, y))
    p.drawLine(QPointF(x, y - r), QPointF(x, y + r))
    p.restore()
