"""Minimal Hextech percentile micro-badge post-stamper for match recap cards (DL-06)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetricsF, QImage, QPainter, QPen

from hex_helper.data.hero_insights import (
    RecapPercentileSummary,
    compute_recap_percentiles,
)
from hex_helper.ui.recap_palette import sans_font

__all__ = [
    "DEFAULT_SAFE_CORNER",
    "MAX_BADGE_HEIGHT_PX",
    "TEMPLATE_SAFE_CORNERS",
    "format_percentile_badge_text",
    "stamp_recap_percentile_badge",
]

MAX_BADGE_HEIGHT_PX = 24.0
DEFAULT_SAFE_CORNER: tuple[float, float, str] = (0.50, 0.026, "center_top")

# Normalized (norm_x, norm_y, align) safe-corner anchors for all 18 RECAP_TEMPLATES.
# align is "right_top", "left_top", or "center_top"; keeps hero focal areas,
# corner patch metadata, and bottom bands untouched (DL-06).
TEMPLATE_SAFE_CORNERS: dict[str, tuple[float, float, str]] = {
    "c01_artbook_spread": (0.50, 0.026, "center_top"),
    "f01_museum_ticket": (0.50, 0.026, "center_top"),
    "g01_aurora_sleeve": (0.50, 0.026, "center_top"),
    "a01_editorial_stamp": (0.50, 0.026, "center_top"),
    "c02_artbook_cover": (0.50, 0.022, "center_top"),
    "f02_museum_ticket_v": (0.50, 0.022, "center_top"),
    "g02_aurora_sleeve_v": (0.50, 0.022, "center_top"),
    "a02_editorial_stamp_v": (0.50, 0.022, "center_top"),
    "l02_endfield_slash": (0.50, 0.026, "center_top"),
    "l03_kinetic_blade": (0.50, 0.026, "center_top"),
    "l04_cinema_spotlight": (0.50, 0.026, "center_top"),
    "p02_fullbleed_poster": (0.50, 0.022, "center_top"),
    "p03_magazine_cover": (0.50, 0.022, "center_top"),
    "p04_atelier_monograph": (0.50, 0.022, "center_top"),
    "endfield_split": (0.50, 0.026, "center_top"),
    "cinematic_banner": (0.50, 0.026, "center_top"),
    "diagonal_hologram": (0.50, 0.026, "center_top"),
    "editorial_glass": (0.50, 0.026, "center_top"),
}

_BG_COLOR = QColor(4, 14, 26, 210)
_BORDER_COLOR = QColor(200, 170, 110, 190)
_TEXT_COLOR = QColor("#F0E6D2")
_DOT_COLOR = QColor("#0AC8B9")
_DOT_HALO_COLOR = QColor(10, 200, 185, 72)

_PAINTABLE_FORMATS: frozenset[QImage.Format] = frozenset(
    {
        QImage.Format.Format_ARGB32,
        QImage.Format.Format_ARGB32_Premultiplied,
        QImage.Format.Format_RGB32,
        QImage.Format.Format_RGBA8888,
        QImage.Format.Format_RGBA8888_Premultiplied,
    }
)


def _valid_pct(flag: bool, value: int | None) -> int | None:
    if not flag or value is None or isinstance(value, bool):
        return None
    pct = int(value)
    return pct if pct > 0 else None


def format_percentile_badge_text(summary: RecapPercentileSummary | None) -> str:
    """Format a compact single-line percentile string, or '' when no valid dimension exists."""
    if summary is None:
        return ""
    dpm_pct = _valid_pct(summary.has_dpm, summary.dpm_pct)
    dtpm_pct = _valid_pct(summary.has_dtpm, summary.dtpm_pct)
    hspm_pct = _valid_pct(summary.has_hspm, summary.hspm_pct)

    parts: list[str] = []
    if dpm_pct is not None:
        if dtpm_pct is None and hspm_pct is None:
            return f"输出超 {dpm_pct}% 同英雄"
        parts.append(f"输出 {dpm_pct}%")
    if dtpm_pct is not None:
        if dpm_pct is None and hspm_pct is None:
            return f"承伤超 {dtpm_pct}% 同英雄"
        parts.append(f"承伤 {dtpm_pct}%")
    if hspm_pct is not None:
        if dpm_pct is None and dtpm_pct is None:
            return f"治疗超 {hspm_pct}% 同英雄"
        parts.append(f"治疗 {hspm_pct}%")
    return " · ".join(parts)


def stamp_recap_percentile_badge(
    image: QImage,
    *,
    hero_id: str,
    dpm: float,
    dtpm: float = 0.0,
    hspm: float = 0.0,
    template_id: str = "",
    enabled: bool = True,
    logical_width: float = 0.0,
    logical_height: float = 0.0,
) -> QImage:
    """Overlay a <=24px Hextech micro-badge in a template-safe corner without altering empty data."""
    if not enabled or image is None or image.isNull():
        return image
    if image.width() <= 0 or image.height() <= 0:
        return image

    summary = compute_recap_percentiles(hero_id, dpm=dpm, dtpm=dtpm, hspm=hspm)
    badge_text = format_percentile_badge_text(summary)
    if not badge_text:
        return image

    dpr = max(1.0, float(image.devicePixelRatio() or 1.0))
    target = image
    if target.format() not in _PAINTABLE_FORMATS:
        target = target.convertToFormat(QImage.Format.Format_ARGB32)
        target.setDevicePixelRatio(dpr)

    canvas_w = float(target.width()) / dpr
    canvas_h = float(target.height()) / dpr
    if canvas_w <= 8.0 or canvas_h <= 8.0:
        return target

    # When explicit pixel output size differs from template logical size, keep anchor within the fitted area.
    ref_w = float(logical_width) if logical_width and logical_width > 0 else canvas_w
    ref_h = float(logical_height) if logical_height and logical_height > 0 else canvas_h
    fit_scale = min(canvas_w / ref_w, canvas_h / ref_h) if (logical_width > 0 and logical_height > 0) else 1.0
    fit_w = ref_w * fit_scale
    fit_h = ref_h * fit_scale
    fit_x0 = (canvas_w - fit_w) * 0.5
    fit_y0 = (canvas_h - fit_h) * 0.5

    edge_margin = min(6.0, max(0.0, min(canvas_w, canvas_h) * 0.02))
    max_badge_w = max(1.0, canvas_w - edge_margin * 2.0)
    badge_h = min(MAX_BADGE_HEIGHT_PX, max(16.0, min(22.0, canvas_h - edge_margin * 2.0)))
    font_px = 11 if badge_h >= 20.0 else 9
    font = sans_font(font_px, bold=True, letter_spacing=0.2)
    fm = QFontMetricsF(font)

    pad_left = 9.0
    pad_right = 9.0
    dot_d = 5.0
    dot_gap = 6.0
    chrome_w = pad_left + dot_d + dot_gap + pad_right
    avail_text_w = max(1.0, max_badge_w - chrome_w)
    drawn_text = fm.elidedText(badge_text, Qt.TextElideMode.ElideRight, avail_text_w)
    text_w = fm.horizontalAdvance(drawn_text)
    badge_w = min(max_badge_w, text_w + chrome_w)

    norm_x, norm_y, align = TEMPLATE_SAFE_CORNERS.get(
        str(template_id or "").strip(),
        DEFAULT_SAFE_CORNER,
    )
    anchor_x = fit_x0 + fit_w * float(norm_x)
    anchor_y = fit_y0 + fit_h * float(norm_y)
    if align == "left_top":
        bx = anchor_x
    elif align == "center_top":
        bx = anchor_x - badge_w * 0.5
    else:
        bx = anchor_x - badge_w
    by = anchor_y

    max_x = max(edge_margin, canvas_w - edge_margin - badge_w)
    max_y = max(edge_margin, canvas_h - edge_margin - badge_h)
    bx = max(edge_margin, min(max_x, bx))
    by = max(edge_margin, min(max_y, by))
    rect = QRectF(bx, by, badge_w, badge_h)

    painter = QPainter(target)
    if not painter.isActive():
        return target
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        radius = badge_h * 0.5
        pill_rect = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(QBrush(_BG_COLOR))
        painter.setPen(QPen(_BORDER_COLOR, 1.0))
        painter.drawRoundedRect(pill_rect, radius, radius)

        dot_cx = rect.left() + pad_left + dot_d * 0.5
        dot_cy = rect.center().y()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(_DOT_HALO_COLOR))
        painter.drawEllipse(QPointF(dot_cx, dot_cy), dot_d * 0.85, dot_d * 0.85)
        painter.setBrush(QBrush(_DOT_COLOR))
        painter.drawEllipse(QPointF(dot_cx, dot_cy), dot_d * 0.5, dot_d * 0.5)

        text_rect = QRectF(
            rect.left() + pad_left + dot_d + dot_gap,
            rect.top(),
            max(1.0, rect.width() - chrome_w),
            rect.height(),
        )
        painter.setFont(font)
        painter.setPen(_TEXT_COLOR)
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            drawn_text,
        )
    finally:
        painter.end()
    return target
