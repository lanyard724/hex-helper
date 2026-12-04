"""V5 AAA match recap card renderers: 3 landscape (1160x640) & 3 strict 9:16 portrait (675x1200) templates."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)

from hex_helper.config import RecapVisibilityOptions
from hex_helper.data.recap_models import (
    CombatSummarySpec,
    MatchRecapData,
    StatCellSpec,
    hero_code_and_watermark,
    hero_display_name,
    meta_parts,
    normalize_rarity,
    parse_kda,
    prepare_combat_summary,
    prepare_stat_items,
    resolve_rating,
    visible_skin_name,
)
from hex_helper.ui.recap_palette import (
    SkinPalette,
    _apply_angled_fade_mask,
    _apply_rect_fade_mask,
    _blend_with_saturation,
    _chamfer_path,
    _cover_crop,
    _draw_diamond,
    _extract_skin_palette,
    _load_local_image,
    _load_preferred_center_art,
    _resolve_skin_focal_point,
    cjk_heavy_font,
    cjk_serif_font,
    mecha_display_font,
    measure_region_luminance,
    mono_font,
    sans_font,
    sport_display_font,
)

_HEX_BORDER_GRADIENTS: dict[str, tuple[tuple[float, str], ...]] = {
    "prismatic": ((0.0, "#F07CFF"), (0.5, "#6CE5FF"), (1.0, "#FFDF8C")),
    "gold": ((0.0, "#FFE294"), (1.0, "#C8963C")),
    "silver": ((0.0, "#DBE5F0"), (1.0, "#7F8FA6")),
}
_HEX_ACCENT_COLORS: dict[str, str] = {
    "prismatic": "#F07CFF",
    "gold": "#E4BF78",
    "silver": "#B8C7DA",
}


def _rgba(col: QColor, alpha_float: float) -> QColor:
    a = int(round(max(0.0, min(1.0, alpha_float)) * 255))
    return QColor(col.red(), col.green(), col.blue(), a)


def _combat_role_color(role: str, pal: SkinPalette) -> QColor:
    if role == "cyan":
        return pal.accent
    if role in ("cream", "gold"):
        return pal.ink_hi
    return _rgba(pal.ink, 0.92)


def _draw_gradient_path_text(
    p: QPainter,
    font: QFont,
    text: str,
    x: float,
    baseline_y: float,
    top_col: QColor,
    bot_col: QColor,
    *,
    mid_col: QColor | None = None,
    shadow_col: QColor | None = None,
    shadow_offset: tuple[float, float] = (0.0, 5.0),
) -> QRectF:
    """Draw sharp antialiased glyph paths with vertical gradient and optional shadow."""
    if not text:
        return QRectF()
    path = QPainterPath()
    path.addText(0.0, 0.0, font, text)
    br = path.boundingRect()
    if br.isEmpty():
        return QRectF()

    if shadow_col is not None:
        p.save()
        p.translate(x + shadow_offset[0], baseline_y + shadow_offset[1])
        p.fillPath(path, shadow_col)
        p.restore()

    grad = QLinearGradient(0.0, br.top(), 0.0, br.bottom())
    grad.setColorAt(0.08, top_col)
    if mid_col is not None:
        grad.setColorAt(0.54, mid_col)
    grad.setColorAt(0.98, bot_col)

    p.save()
    p.translate(x, baseline_y)
    p.fillPath(path, QBrush(grad))
    p.restore()
    return br.translated(x, baseline_y)


def _draw_hollow_text(
    p: QPainter,
    font: QFont,
    text: str,
    x: float,
    baseline_y: float,
    stroke_col: QColor,
    stroke_w: float = 1.5,
) -> QRectF:
    if not text:
        return QRectF()
    path = QPainterPath()
    path.addText(0.0, 0.0, font, text)
    br = path.boundingRect()
    p.save()
    p.translate(x, baseline_y)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(stroke_col, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(path)
    p.restore()
    return br.translated(x, baseline_y)


def _fit_hero_font(
    hero_name: str,
    base_px: int,
    max_w: float,
    *,
    serif: bool = False,
) -> tuple[QFont, QFontMetricsF]:
    px = base_px
    while px >= 28:
        f = cjk_serif_font(px, bold=True) if serif else cjk_heavy_font(px)
        fm = QFontMetricsF(f)
        if fm.horizontalAdvance(hero_name) <= max_w:
            return f, fm
        px -= 4
    f = cjk_serif_font(28, bold=True) if serif else cjk_heavy_font(28)
    return f, QFontMetricsF(f)


def _draw_hero_title(
    p: QPainter,
    hero_name: str,
    x: float,
    bottom_y: float,
    base_px: int,
    max_w: float,
    pal: SkinPalette,
    *,
    skew_deg: float = 0.0,
    serif: bool = False,
) -> float:
    """Draw expressive gradient champion title anchored at bottom_y; return top Y."""
    f, fm = _fit_hero_font(hero_name, base_px, max_w, serif=serif)
    elided = fm.elidedText(hero_name, Qt.TextElideMode.ElideRight, max_w)
    baseline_y = bottom_y - fm.descent()

    p.save()
    if abs(skew_deg) > 0.1:
        sh = math.tan(math.radians(skew_deg))
        p.translate(x, bottom_y)
        p.shear(sh, 0.0)
        p.translate(-x, -bottom_y)
    if serif:
        _draw_gradient_path_text(
            p,
            f,
            elided,
            x,
            baseline_y,
            pal.ink_hi,
            pal.ink,
            shadow_col=QColor(0, 0, 0, 155),
            shadow_offset=(0.0, 5.0),
        )
    else:
        _draw_gradient_path_text(
            p,
            f,
            elided,
            x,
            baseline_y,
            pal.ink_hi,
            _rgba(pal.ink, 0.76),
            mid_col=pal.ink,
            shadow_col=QColor(0, 0, 0, 165),
            shadow_offset=(0.0, 6.0),
        )
    p.restore()
    return bottom_y - fm.ascent() - fm.descent()


def _draw_status_line(
    p: QPainter,
    x: float,
    y: float,
    data: MatchRecapData,
    pal: SkinPalette,
    *,
    font_px: float = 12.5,
) -> float:
    if data.won == 1:
        txt = "VICTORY · 胜利 · 首棱彩" if data.is_first_prismatic else "VICTORY · 胜利"
    elif data.won == 0:
        txt = "DEFEAT · 惜败 · 首棱彩" if data.is_first_prismatic else "DEFEAT · 惜败"
    else:
        txt = "ARAM · 激战 · 首棱彩" if data.is_first_prismatic else "ARAM · 激战"
    f = mecha_display_font(int(round(font_px)), bold=True, letter_spacing=0.9)
    fm = QFontMetricsF(f)
    h = max(16.0, fm.height())
    cy = y + h * 0.5
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_rgba(pal.accent, 0.35))
    p.drawEllipse(QPointF(x + 3.5, cy), 5.5, 5.5)
    p.setBrush(pal.accent)
    p.drawEllipse(QPointF(x + 3.5, cy), 3.0, 3.0)
    p.setFont(f)
    p.setPen(pal.accent)
    p.drawText(QRectF(x + 12.0, y, 360.0, h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
    p.restore()
    return h


def _draw_pid_pill(p: QPainter, x: float, y: float, pid: str, pal: SkinPalette, *, font_px: int = 13) -> float:
    txt = f"ID · {pid}"
    f = mono_font(font_px, bold=True, letter_spacing=0.6)
    fm = QFontMetricsF(f)
    tw = fm.horizontalAdvance(txt)
    pw = tw + 18.0
    ph = float(font_px + 8)
    r = QRectF(x, y, pw, ph)
    p.save()
    p.fillRect(r, _rgba(pal.bg, 0.80))
    p.fillRect(QRectF(x, y, 2.5, ph), pal.accent)
    p.setFont(f)
    p.setPen(pal.ink)
    p.drawText(r.adjusted(9.0, 0.0, -5.0, 0.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
    p.restore()
    return pw


def _draw_identity_subrow(
    p: QPainter,
    x: float,
    y: float,
    max_w: float,
    data: MatchRecapData,
    pal: SkinPalette,
    vis: RecapVisibilityOptions,
    *,
    omit_skin: bool = False,
    omit_pid: bool = False,
    portrait: bool = False,
    dry_run: bool = False,
) -> float:
    """Render skin name, player ID pill, and combo line cleanly; returns height consumed."""
    skin_txt = visible_skin_name(data) if (vis.show_skin_name and not omit_skin) else ""
    pid_txt = vis.effective_player_name(data.player_name) if not omit_pid else ""
    combo_txt = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    if not skin_txt and not pid_txt and not combo_txt:
        return 0.0

    skin_px = 20 if portrait else 16
    pid_px = 15 if portrait else 13
    combo_px = 15 if portrait else 13

    if portrait:
        cy = y
        if skin_txt or pid_txt:
            cx = x
            row_h = 26.0
            if skin_txt:
                sf = sans_font(skin_px, bold=True, letter_spacing=0.4)
                sfm = QFontMetricsF(sf)
                avail_s = max_w - (140.0 if pid_txt else 0.0)
                el_s = sfm.elidedText(skin_txt, Qt.TextElideMode.ElideRight, max(80.0, avail_s))
                p.setFont(sf)
                p.setPen(QColor(0, 0, 0, 175))
                p.drawText(QRectF(cx, cy + 1.5, avail_s, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_s)
                p.setPen(pal.ink)
                p.drawText(QRectF(cx, cy, avail_s, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_s)
                cx += min(avail_s, sfm.horizontalAdvance(el_s)) + 12.0
            if pid_txt and cx + 60.0 < x + max_w:
                _draw_pid_pill(p, cx, cy + 2.0, pid_txt, pal, font_px=pid_px)
            cy += 29.0
        if combo_txt:
            cf = sans_font(combo_px, bold=True)
            cfm = QFontMetricsF(cf)
            prefix = "★ " if data.combo_completed else "◆ "
            el_c = cfm.elidedText(f"{prefix}{combo_txt}", Qt.TextElideMode.ElideRight, max_w)
            p.setFont(cf)
            p.setPen(QColor(0, 0, 0, 165))
            p.drawText(QRectF(x, cy + 1.0, max_w, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_c)
            p.setPen(pal.accent)
            p.drawText(QRectF(x, cy, max_w, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_c)
            cy += 23.0
        return cy - y

    # Landscape single/wrapped compact row
    cx = x
    cy = y
    row_h = 22.0
    if skin_txt:
        sf = sans_font(skin_px, bold=True, letter_spacing=0.4)
        sfm = QFontMetricsF(sf)
        el_s = sfm.elidedText(skin_txt, Qt.TextElideMode.ElideRight, min(max_w * 0.52, 270.0))
        if not dry_run:
            p.setFont(sf)
            p.setPen(QColor(0, 0, 0, 175))
            p.drawText(QRectF(cx, cy + 1.5, 280.0, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_s)
            p.setPen(pal.ink)
            p.drawText(QRectF(cx, cy, 280.0, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_s)
        cx += sfm.horizontalAdvance(el_s) + 12.0

    if pid_txt:
        need_w = QFontMetricsF(mono_font(pid_px, bold=True, letter_spacing=0.6)).horizontalAdvance(f"ID · {pid_txt}") + 20.0
        if cx > x and cx + need_w > x + max_w:
            cy += 24.0
            cx = x
        pw = need_w if dry_run else _draw_pid_pill(p, cx, cy + 1.0, pid_txt, pal, font_px=pid_px)
        cx += pw + 12.0

    if combo_txt:
        cf = sans_font(combo_px, bold=True)
        cfm = QFontMetricsF(cf)
        prefix = "★ " if data.combo_completed else "◆ "
        full_c = f"{prefix}{combo_txt}"
        rem_w = x + max_w - cx
        if cx > x and rem_w < 130.0:
            cy += 24.0
            cx = x
            rem_w = max_w
        if not dry_run:
            el_c = cfm.elidedText(full_c, Qt.TextElideMode.ElideRight, max(80.0, rem_w))
            p.setFont(cf)
            p.setPen(QColor(0, 0, 0, 165))
            p.drawText(QRectF(cx, cy + 1.0, rem_w, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_c)
            p.setPen(pal.accent)
            p.drawText(QRectF(cx, cy, rem_w, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_c)

    return (cy - y) + row_h


def _draw_kda_kinetic(
    p: QPainter,
    anchor_x: float,
    bottom_y: float,
    kda_str: str,
    pal: SkinPalette,
    *,
    px: int = 62,
    align_right: bool = False,
    stepped: bool = False,
) -> float:
    """Render italicized Barlow Condensed K / D / A with gradient K & A and muted D."""
    parsed = parse_kda(kda_str)
    if parsed is None:
        fallback = (kda_str or "--").strip()
        f = sport_display_font(px, weight=QFont.Weight.Black, italic=True)
        fm = QFontMetricsF(f)
        tw = fm.horizontalAdvance(fallback)
        sx = (anchor_x - tw - 6.0) if align_right else anchor_x
        _draw_gradient_path_text(
            p, f, fallback, sx, bottom_y - fm.descent(), pal.ink_hi, pal.ink, shadow_col=QColor(0, 0, 0, 165)
        )
        return tw

    k_s, d_s, a_s, _ = parsed
    k_px = int(round(px * 1.16)) if stepped else px
    f_main = sport_display_font(px, weight=QFont.Weight.Black, italic=True)
    f_k = sport_display_font(k_px, weight=QFont.Weight.Black, italic=True)
    f_sep = sport_display_font(px, weight=QFont.Weight.Bold, italic=True)

    segments = [
        (k_s, f_k, "k"),
        ("/", f_sep, "sep"),
        (d_s, f_main, "d"),
        ("/", f_sep, "sep"),
        (a_s, f_main, "a"),
    ]

    widths: list[float] = []
    paths: list[tuple[QPainterPath, QRectF, str]] = []
    total_w = 0.0
    sep_gap = 6.0
    for idx, (txt, font, role) in enumerate(segments):
        path = QPainterPath()
        path.addText(0.0, 0.0, font, txt)
        br = path.boundingRect()
        adv = max(QFontMetricsF(font).horizontalAdvance(txt), br.right())
        pad_x = sep_gap if role == "sep" else 0.0
        widths.append(adv + pad_x * 2.0)
        paths.append((path, br, role))
        total_w += widths[-1]

    cur_x = (anchor_x - total_w - 4.0) if align_right else anchor_x
    base_y = bottom_y - QFontMetricsF(f_main).descent()

    for idx, ((path, br, role), w) in enumerate(zip(paths, widths)):
        draw_x = cur_x + (sep_gap if role == "sep" else 0.0)
        if role in ("k", "a"):
            p.save()
            p.translate(draw_x, base_y + 5.0)
            p.fillPath(path, QColor(0, 0, 0, 160))
            p.restore()
            grad = QLinearGradient(0.0, br.top(), 0.0, br.bottom())
            if role == "k":
                grad.setColorAt(0.12, pal.ink_hi)
                grad.setColorAt(0.56, pal.ink)
                grad.setColorAt(1.0, pal.accent)
            else:
                grad.setColorAt(0.12, pal.accent)
                grad.setColorAt(0.96, pal.ink)
            p.save()
            p.translate(draw_x, base_y)
            p.fillPath(path, QBrush(grad))
            p.restore()
        elif role == "d":
            p.save()
            p.translate(draw_x, base_y + 4.0)
            p.fillPath(path, QColor(0, 0, 0, 130))
            p.restore()
            p.save()
            p.translate(draw_x, base_y)
            p.fillPath(path, _rgba(pal.ink, 0.46))
            p.restore()
        else:
            p.save()
            p.translate(draw_x, base_y)
            p.fillPath(path, _rgba(pal.ink, 0.30))
            p.restore()
        cur_x += w

    return total_w


def _split_grade(grade: str) -> tuple[str, str]:
    g = (grade or "S").strip()
    if g.endswith("+") and len(g) > 1:
        return g[:-1], "+"
    return g, ""


def _draw_score_lockup(
    p: QPainter,
    right_x: float,
    top_y: float,
    score: float,
    mvp_badge: str,
    pal: SkinPalette,
    *,
    portrait: bool = False,
) -> float:
    """Draw enlarged tabular score + skewed solid MVP/SVP badge aligned to right_x."""
    score_px = 32 if portrait else 26
    mvp_px = 16 if portrait else 14
    score_txt = f"{score:.1f}"
    sf = sport_display_font(score_px, weight=QFont.Weight.ExtraBold, italic=False)
    sfm = QFontMetricsF(sf)
    sw = sfm.horizontalAdvance(score_txt)

    pill_w = 0.0
    pill_h = float(mvp_px + 8)
    mf = sport_display_font(mvp_px, weight=QFont.Weight.ExtraBold, italic=False, letter_spacing=1.1)
    if mvp_badge:
        mfm = QFontMetricsF(mf)
        pill_w = mfm.horizontalAdvance(mvp_badge) + 20.0

    gap = 8.0 if mvp_badge else 0.0
    row_h = max(float(score_px), pill_h)
    score_x = right_x - sw - gap - pill_w

    p.save()
    p.setFont(sf)
    p.setPen(QColor(0, 0, 0, 170))
    p.drawText(QRectF(score_x, top_y + 2.0, sw + 4.0, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, score_txt)
    p.setPen(pal.ink)
    p.drawText(QRectF(score_x, top_y, sw + 4.0, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, score_txt)

    if mvp_badge:
        px0 = right_x - pill_w
        py0 = top_y + (row_h - pill_h) * 0.5
        pill_r = QRectF(px0, py0, pill_w, pill_h)
        cx, cy = pill_r.center().x(), pill_r.center().y()
        p.save()
        p.translate(cx, cy)
        p.shear(-math.tan(math.radians(10.0)), 0.0)
        p.translate(-cx, -cy)
        path = _chamfer_path(pill_r, 2.0)
        p.fillPath(path, pal.accent)
        p.setFont(mf)
        p.setPen(pal.bg)
        p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, mvp_badge)
        p.restore()
    p.restore()
    return row_h


def _draw_grade_style_b(
    p: QPainter,
    right_x: float,
    top_y: float,
    data: MatchRecapData,
    pal: SkinPalette,
    *,
    size_px: int = 114,
    portrait: bool = False,
) -> None:
    """Style B: Kinetic Blade-Sliced Grade (Barlow Condensed diagonal split + glowing slash)."""
    score, grade, mvp = resolve_rating(data)
    if score <= 0.0 or not grade:
        return
    main, plus = _split_grade(grade)
    f_main = sport_display_font(size_px, weight=QFont.Weight.Black, italic=True)
    f_plus = sport_display_font(int(round(size_px * 0.52)), weight=QFont.Weight.Black, italic=True)

    p_main = QPainterPath()
    p_main.addText(0.0, 0.0, f_main, main)
    if plus:
        p_plus = QPainterPath()
        p_plus.addText(p_main.boundingRect().right() + 2.0, -size_px * 0.36, f_plus, plus)
        p_main.addPath(p_plus)

    br = p_main.boundingRect()
    gw = br.width() + 24.0
    gh = br.height() + 14.0
    gx = right_x - gw
    base_x = gx - br.left() + 8.0
    base_y = top_y - br.top() + 4.0

    # Top shard clipped & shifted (+5, -1)
    top_poly = QPolygonF(
        [
            QPointF(gx - 10.0, top_y - 10.0),
            QPointF(gx + gw + 10.0, top_y - 10.0),
            QPointF(gx + gw + 10.0, top_y + gh * 0.46),
            QPointF(gx - 10.0, top_y + gh * 0.62),
        ]
    )
    top_clip = QPainterPath()
    top_clip.addPolygon(top_poly)
    p.save()
    p.setClipPath(top_clip)
    p.translate(base_x + 5.0, base_y - 1.0)
    g_top = QLinearGradient(0.0, br.top(), 0.0, br.bottom())
    g_top.setColorAt(0.18, pal.ink_hi)
    g_top.setColorAt(0.95, pal.ink)
    p.fillPath(p_main, QBrush(g_top))
    p.restore()

    # Bottom shard clipped & shifted (-4, +2)
    bot_poly = QPolygonF(
        [
            QPointF(gx - 10.0, top_y + gh * 0.62),
            QPointF(gx + gw + 10.0, top_y + gh * 0.46),
            QPointF(gx + gw + 10.0, top_y + gh + 12.0),
            QPointF(gx - 10.0, top_y + gh + 12.0),
        ]
    )
    bot_clip = QPainterPath()
    bot_clip.addPolygon(bot_poly)
    p.save()
    p.setClipPath(bot_clip)
    p.translate(base_x - 4.0, base_y + 2.0)
    g_bot = QLinearGradient(0.0, br.top(), 0.0, br.bottom())
    g_bot.setColorAt(0.12, pal.ink)
    g_bot.setColorAt(1.0, pal.accent)
    p.fillPath(p_main, QBrush(g_bot))
    p.restore()

    # Glowing diagonal blade slash
    sx0, sy0 = gx - 4.0, top_y + gh * 0.61
    sx1, sy1 = right_x + 2.0, top_y + gh * 0.44
    slash_g = QLinearGradient(sx0, sy0, sx1, sy1)
    slash_g.setColorAt(0.0, QColor(pal.accent.red(), pal.accent.green(), pal.accent.blue(), 0))
    slash_g.setColorAt(0.28, pal.accent)
    slash_g.setColorAt(0.54, pal.ink_hi)
    slash_g.setColorAt(0.78, pal.accent)
    slash_g.setColorAt(1.0, QColor(pal.accent.red(), pal.accent.green(), pal.accent.blue(), 0))
    p.save()
    p.setPen(QPen(_rgba(pal.accent, 0.45), 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(sx0, sy0), QPointF(sx1, sy1))
    p.setPen(QPen(QBrush(slash_g), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(sx0, sy0), QPointF(sx1, sy1))
    p.restore()

    _draw_score_lockup(p, right_x, top_y + gh + 4.0, score, mvp, pal, portrait=portrait)


def _draw_grade_style_c(
    p: QPainter,
    right_x: float,
    top_y: float,
    data: MatchRecapData,
    pal: SkinPalette,
    *,
    size_px: int = 114,
    portrait: bool = False,
) -> None:
    """Style C: Monumental Hollow Echo + Solid Stack (Barlow Condensed Black Italic)."""
    score, grade, mvp = resolve_rating(data)
    if score <= 0.0 or not grade:
        return
    main, plus = _split_grade(grade)
    f_main = sport_display_font(size_px, weight=QFont.Weight.Black, italic=True)
    f_plus = sport_display_font(int(round(size_px * 0.50)), weight=QFont.Weight.Black, italic=True)

    p_main = QPainterPath()
    p_main.addText(0.0, 0.0, f_main, main)
    p_plus = QPainterPath()
    if plus:
        p_plus.addText(p_main.boundingRect().right() + 2.0, -size_px * 0.34, f_plus, plus)
    p_combined = QPainterPath(p_main)
    if plus:
        p_combined.addPath(p_plus)

    br = p_combined.boundingRect()
    gx = right_x - br.width() - 14.0
    base_x = gx - br.left()
    base_y = top_y - br.top() + 7.0

    # Back hollow echo offset (+10, -7)
    p.save()
    p.translate(base_x + 10.0, base_y - 7.0)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_rgba(pal.ink, 0.34), 1.8))
    p.drawPath(p_combined)
    p.restore()

    # Front drop shadow
    p.save()
    p.translate(base_x, base_y + 6.0)
    p.fillPath(p_combined, QColor(0, 0, 0, 155))
    p.restore()

    # Front solid gradient + accent plus
    p.save()
    p.translate(base_x, base_y)
    g_front = QLinearGradient(0.0, br.top(), 0.0, br.bottom())
    g_front.setColorAt(0.20, pal.ink_hi)
    g_front.setColorAt(0.90, pal.ink)
    p.fillPath(p_main, QBrush(g_front))
    if plus:
        p.fillPath(p_plus, pal.accent)
    p.restore()

    _draw_score_lockup(p, right_x, base_y + br.bottom() + 10.0, score, mvp, pal, portrait=portrait)


def _draw_grade_style_d(
    p: QPainter,
    right_x: float,
    top_y: float,
    data: MatchRecapData,
    pal: SkinPalette,
    *,
    size_px: int = 98,
    portrait: bool = False,
) -> None:
    """Style D: Endfield Diagonal Beam (Chakra Petch Bold Italic + accent offset + beam bar)."""
    score, grade, mvp = resolve_rating(data)
    if score <= 0.0 or not grade:
        return
    main, plus = _split_grade(grade)
    f_main = mecha_display_font(size_px, bold=True, italic=True, letter_spacing=-1.5)
    f_plus = mecha_display_font(int(round(size_px * 0.52)), bold=True, italic=True)

    p_main = QPainterPath()
    p_main.addText(0.0, 0.0, f_main, main)
    p_plus = QPainterPath()
    if plus:
        p_plus.addText(p_main.boundingRect().right() + 2.0, -size_px * 0.34, f_plus, plus)
    p_all = QPainterPath(p_main)
    if plus:
        p_all.addPath(p_plus)

    br = p_all.boundingRect()
    base_x = right_x - br.width() - br.left() - 8.0
    base_y = top_y - br.top()

    # Hard offset accent shadow (+4, +4)
    p.save()
    p.translate(base_x + 4.0, base_y + 4.0)
    p.fillPath(p_all, _rgba(pal.accent, 0.38))
    p.restore()

    p.save()
    p.translate(base_x, base_y)
    g_front = QLinearGradient(0.0, br.top(), 0.0, br.bottom())
    g_front.setColorAt(0.20, pal.ink_hi)
    g_front.setColorAt(0.88, pal.ink)
    p.fillPath(p_main, QBrush(g_front))
    if plus:
        p.fillPath(p_plus, pal.accent)
    p.restore()

    beam_y = base_y + br.bottom() + 10.0
    # Draw score lockup on right, and slanted beam bar just to its left
    lock_h = _draw_score_lockup(p, right_x, beam_y, score, mvp, pal, portrait=portrait)
    sf = sport_display_font(32 if portrait else 26, weight=QFont.Weight.ExtraBold, italic=False)
    lock_w = QFontMetricsF(sf).horizontalAdvance(f"{score:.1f}") + (
        (QFontMetricsF(sport_display_font(16 if portrait else 14, weight=QFont.Weight.ExtraBold, italic=False, letter_spacing=1.1)).horizontalAdvance(mvp) + 28.0)
        if mvp
        else 0.0
    )
    beam_r = QRectF(right_x - lock_w - 44.0, beam_y + lock_h * 0.5 - 1.5, 34.0, 3.0)
    bg_g = QLinearGradient(beam_r.left(), 0.0, beam_r.right(), 0.0)
    bg_g.setColorAt(0.0, _rgba(pal.accent, 0.0))
    bg_g.setColorAt(1.0, pal.accent)
    p.save()
    p.translate(beam_r.center())
    p.shear(-math.tan(math.radians(24.0)), 0.0)
    p.translate(-beam_r.center())
    p.fillRect(beam_r, QBrush(bg_g))
    p.restore()


def _hexagon_poly(cx: float, cy: float, r: float) -> QPolygonF:
    # Pointy-top hex matching CSS polygon(50% 0%, 95% 25%, 95% 75%, 50% 100%, 5% 75%, 5% 25%)
    return QPolygonF(
        [
            QPointF(cx, cy - r),
            QPointF(cx + r * 0.90, cy - r * 0.50),
            QPointF(cx + r * 0.90, cy + r * 0.50),
            QPointF(cx, cy + r),
            QPointF(cx - r * 0.90, cy + r * 0.50),
            QPointF(cx - r * 0.90, cy - r * 0.50),
        ]
    )


def _draw_hex_augments(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    pal: SkinPalette,
    *,
    three_col: bool = False,
    portrait: bool = False,
) -> float:
    """Render colored hexagon augment badges with zero rarity text; return height used."""
    augs = list(data.augments[:6])
    icons = tuple(data.augment_icon_paths or ())
    if not augs:
        p.save()
        p.fillPath(_chamfer_path(rect.adjusted(0, 0, 0, -(rect.height() - 32.0)), 3.0), _rgba(pal.ink, 0.04))
        p.setFont(sans_font(14 if portrait else 12, bold=False))
        p.setPen(_rgba(pal.ink, 0.52))
        p.drawText(QRectF(rect.left(), rect.top(), rect.width(), 32.0), Qt.AlignmentFlag.AlignCenter, "本局暂无已记录的海克斯强化")
        p.restore()
        return 32.0

    cols = 3 if (three_col and not portrait) else 2
    row_h = 36.0 if portrait else 29.0
    row_gap = 8.0 if portrait else 6.0
    col_gap = 12.0 if portrait else (10.0 if cols == 3 else 12.0)
    col_w = (rect.width() - col_gap * (cols - 1)) / float(cols)
    hex_sz = 28.0 if portrait else 24.0
    ico_sz = 18.0 if portrait else 16.0
    name_px = 15 if portrait else 12

    for idx, (aname, rar_raw) in enumerate(augs):
        r_i, c_i = divmod(idx, cols)
        cell_r = QRectF(rect.left() + c_i * (col_w + col_gap), rect.top() + r_i * (row_h + row_gap), col_w, row_h)
        rk = normalize_rarity(rar_raw)

        p.save()
        bg_path = QPainterPath()
        bg_path.addRoundedRect(cell_r, 3.0, 3.0)
        p.fillPath(bg_path, _rgba(pal.ink, 0.05))

        cx = cell_r.left() + 4.0 + hex_sz * 0.5
        cy = cell_r.center().y()
        outer_path = QPainterPath()
        outer_path.addPolygon(_hexagon_poly(cx, cy, hex_sz * 0.5))
        stops = _HEX_BORDER_GRADIENTS[rk]
        hg = QLinearGradient(cx - hex_sz * 0.5, cy - hex_sz * 0.5, cx + hex_sz * 0.5, cy + hex_sz * 0.5)
        for pos, hx in stops:
            hg.setColorAt(pos, QColor(hx))
        p.fillPath(outer_path, QBrush(hg))

        inner_path = QPainterPath()
        inner_path.addPolygon(_hexagon_poly(cx, cy, hex_sz * 0.5 - 2.0))
        p.fillPath(inner_path, QColor("#0D111A"))

        ico = _load_local_image(icons[idx]) if idx < len(icons) else None
        p.save()
        p.setClipPath(inner_path)
        if ico is not None:
            ico_r = QRectF(cx - ico_sz * 0.5, cy - ico_sz * 0.5, ico_sz, ico_sz)
            p.drawImage(ico_r, ico)
        else:
            _draw_diamond(p, cx, cy, ico_sz * 0.34, QColor(_HEX_ACCENT_COLORS[rk]))
        p.restore()

        tx = cell_r.left() + 4.0 + hex_sz + (10.0 if portrait else 8.0)
        avail_w = max(24.0, cell_r.right() - tx - 6.0)
        nf = sans_font(name_px, bold=portrait)
        el = QFontMetricsF(nf).elidedText((aname or "未知强化").strip(), Qt.TextElideMode.ElideRight, avail_w)
        p.setFont(nf)
        p.setPen(_rgba(pal.ink, 0.94))
        p.drawText(QRectF(tx, cell_r.top(), avail_w, cell_r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, el)
        p.restore()

    rows = (len(augs) + cols - 1) // cols
    return rows * row_h + max(0, rows - 1) * row_gap


def _draw_compact_items(
    p: QPainter,
    x: float,
    y: float,
    data: MatchRecapData,
    pal: SkinPalette,
    *,
    tile_sz: float = 36.0,
    gap: float = 8.0,
    radius: float = 4.0,
    total_width: float | None = None,
) -> float:
    """Draw compact icon-only final build tile row; return total width consumed."""
    items = list(data.item_entries[:6])
    count = 6
    if total_width is not None and total_width > tile_sz * count:
        step = (total_width - tile_sz) / float(count - 1)
    else:
        step = tile_sz + gap

    for idx in range(count):
        tx = x + idx * step
        tr = QRectF(tx, y, tile_sz, tile_sz)
        path = QPainterPath()
        path.addRoundedRect(tr, radius, radius)
        entry = items[idx] if idx < len(items) else None
        p.save()
        p.setClipPath(path)
        p.fillRect(tr, QColor("#0B0E14"))
        if entry is not None:
            iname, ipath = entry
            ico = _load_local_image(ipath)
            if ico is not None:
                side = min(ico.width(), ico.height())
                p.drawImage(tr, ico.copy((ico.width() - side) // 2, (ico.height() - side) // 2, side, side))
            else:
                p.setFont(sans_font(12, bold=True))
                p.setPen(_rgba(pal.ink, 0.85))
                p.drawText(tr, Qt.AlignmentFlag.AlignCenter, (iname or f"#{idx + 1}")[:2])
        p.restore()
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_rgba(pal.ink, 0.24 if entry else 0.10), 1.0))
        p.drawPath(path)
        p.restore()

    return (step * (count - 1) + tile_sz) if total_width is None else total_width


def _draw_stats_flush(
    p: QPainter,
    rect: QRectF,
    stat_cells: list[StatCellSpec],
    pal: SkinPalette,
) -> None:
    """4x2 or compact 2x2 flush stat grid with bottom hairlines."""
    cols = 2 if rect.width() < 240.0 else (4 if len(stat_cells) > 4 else max(1, len(stat_cells)))
    rows = 2 if len(stat_cells) > cols else 1
    cg = 12.0
    rg = 5.0
    cw = (rect.width() - cg * (cols - 1)) / float(cols)
    ch = (rect.height() - rg * (rows - 1)) / float(rows)

    for idx, sc in enumerate(stat_cells[: cols * rows]):
        r_i, c_i = divmod(idx, cols)
        cx = rect.left() + c_i * (cw + cg)
        cy = rect.top() + r_i * (ch + rg)
        cr = QRectF(cx, cy, cw, ch)
        p.setPen(QPen(_rgba(pal.ink, 0.11), 1.0))
        p.drawLine(QPointF(cr.left(), cr.bottom()), QPointF(cr.right(), cr.bottom()))

        kf = mono_font(11, bold=True, letter_spacing=0.6)
        kfm = QFontMetricsF(kf)
        kw = kfm.horizontalAdvance(sc.short_label)
        p.setFont(kf)
        p.setPen(_rgba(pal.ink, 0.56))
        p.drawText(QRectF(cr.left(), cr.top(), kw + 4.0, cr.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sc.short_label)

        vf = mono_font(15, bold=True, letter_spacing=0.2)
        v_el = QFontMetricsF(vf).elidedText(sc.value, Qt.TextElideMode.ElideRight, max(20.0, cr.width() - kw - 6.0))
        p.setFont(vf)
        p.setPen(pal.accent if sc.highlighted else pal.ink)
        p.drawText(QRectF(cr.left() + kw + 6.0, cr.top(), cr.width() - kw - 6.0, cr.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, v_el)


def _draw_key_stats_inline(
    p: QPainter,
    rect: QRectF,
    stat_cells: list[StatCellSpec],
    pal: SkinPalette,
) -> None:
    """Single-row 4 key KPIs (AD, AP, HP, AS when available) for L02 slim dock."""
    if not stat_cells:
        return
    if len(stat_cells) >= 7:
        picked = [stat_cells[0], stat_cells[1], stat_cells[2], stat_cells[6]]
    else:
        picked = stat_cells[:4]
    n = len(picked)
    cw = rect.width() / float(max(1, n))
    for idx, sc in enumerate(picked):
        cx = rect.left() + idx * cw
        kf = mono_font(11, bold=True, letter_spacing=0.6)
        kw = QFontMetricsF(kf).horizontalAdvance(sc.short_label)
        p.setFont(kf)
        p.setPen(_rgba(pal.ink, 0.56))
        p.drawText(QRectF(cx, rect.top(), kw + 4.0, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sc.short_label)
        vf = mono_font(15, bold=True)
        v_el = QFontMetricsF(vf).elidedText(sc.value, Qt.TextElideMode.ElideRight, max(16.0, cw - kw - 8.0))
        p.setFont(vf)
        p.setPen(pal.accent if sc.highlighted else pal.ink)
        p.drawText(QRectF(cx + kw + 6.0, rect.top(), cw - kw - 8.0, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, v_el)


def _draw_combat_flush(p: QPainter, rect: QRectF, combat: CombatSummarySpec, pal: SkinPalette) -> None:
    """Landscape dock combat telemetry block."""
    top_h = 24.0
    ef = mono_font(11, bold=True, letter_spacing=1.0)
    lbl_txt = f"DMG · {combat.headline_label}" if combat.has_dmg else combat.headline_label
    ew = QFontMetricsF(ef).horizontalAdvance(lbl_txt)
    p.setFont(ef)
    p.setPen(_rgba(pal.ink, 0.64))
    p.drawText(QRectF(rect.left(), rect.top(), ew + 4.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl_txt)

    df = sport_display_font(23, weight=QFont.Weight.ExtraBold, italic=False)
    p.setFont(df)
    p.setPen(pal.ink)
    p.drawText(QRectF(rect.left() + ew + 8.0, rect.top() - 1.0, 96.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, combat.headline_val)

    sf = mono_font(13, bold=True)
    p.setFont(sf)
    p.setPen(pal.accent)
    p.drawText(QRectF(rect.right() - 90.0, rect.top(), 90.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, combat.right_tag)

    bar_y = rect.top() + 27.0
    p.fillRect(QRectF(rect.left(), bar_y, rect.width(), 3.0), _rgba(pal.ink, 0.14))
    p.fillRect(QRectF(rect.left(), bar_y, rect.width() * combat.fill_ratio, 3.0), pal.accent)

    sub_y = bar_y + 7.0
    cw = rect.width() / 4.0
    for idx, (clbl, cval, role) in enumerate(combat.cells):
        sx = rect.left() + idx * cw
        short_lbl = clbl[:2]
        lf = sans_font(11, bold=False)
        lw_px = QFontMetricsF(lf).horizontalAdvance(short_lbl)
        p.setFont(lf)
        p.setPen(_rgba(pal.ink, 0.68))
        p.drawText(QRectF(sx, sub_y, lw_px + 2.0, 18.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, short_lbl)
        vf = mono_font(13, bold=True)
        p.setFont(vf)
        p.setPen(_combat_role_color(role, pal))
        p.drawText(QRectF(sx + lw_px + 3.0, sub_y, cw - lw_px - 4.0, 18.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, cval)


def _draw_combat_slim(p: QPainter, rect: QRectF, combat: CombatSummarySpec, data: MatchRecapData, pal: SkinPalette) -> None:
    """L02 slim single-line-plus-bar combat widget."""
    top_h = 24.0
    ef = mono_font(11, bold=True, letter_spacing=1.0)
    p.setFont(ef)
    p.setPen(_rgba(pal.ink, 0.64))
    p.drawText(QRectF(rect.left(), rect.top() + 4.0, 32.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "DMG")

    df = sport_display_font(21, weight=QFont.Weight.ExtraBold, italic=False)
    dfm = QFontMetricsF(df)
    dw = dfm.horizontalAdvance(combat.headline_val)
    p.setFont(df)
    p.setPen(pal.ink)
    p.drawText(QRectF(rect.left() + 34.0, rect.top() + 2.0, dw + 4.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, combat.headline_val)

    sf = mono_font(13, bold=True)
    p.setFont(sf)
    p.setPen(pal.accent)
    p.drawText(QRectF(rect.left() + 40.0 + dw, rect.top() + 4.0, 86.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, combat.right_tag)

    kp_s = combat.cells[2][1] if len(combat.cells) > 2 else "--"
    gold_s = combat.cells[3][1] if len(combat.cells) > 3 else "--"
    p.setFont(ef)
    p.setPen(_rgba(pal.ink, 0.64))
    p.drawText(QRectF(rect.right() - 110.0, rect.top() + 4.0, 110.0, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"KP {kp_s} · {gold_s}")

    bar_y = rect.top() + 34.0
    p.fillRect(QRectF(rect.left(), bar_y, rect.width(), 3.0), _rgba(pal.ink, 0.14))
    p.fillRect(QRectF(rect.left(), bar_y, rect.width() * combat.fill_ratio, 3.0), pal.accent)


def _draw_portrait_kpi4(p: QPainter, rect: QRectF, stat_cells: list[StatCellSpec], pal: SkinPalette) -> None:
    """9:16 mobile-first 4-col stacked KPI grid (>= 14px logical floor)."""
    if len(stat_cells) >= 7:
        picked = [stat_cells[0], stat_cells[1], stat_cells[2], stat_cells[6]]
    else:
        picked = stat_cells[:4]
    p.setPen(QPen(_rgba(pal.ink, 0.12), 1.0))
    p.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.top()))
    p.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))

    cw = rect.width() / float(max(1, len(picked)))
    for idx, sc in enumerate(picked):
        cx = rect.left() + idx * cw
        if idx > 0:
            p.setPen(QPen(_rgba(pal.ink, 0.12), 1.0))
            p.drawLine(QPointF(cx, rect.top() + 6.0), QPointF(cx, rect.bottom() - 6.0))
        pad_l = 0.0 if idx == 0 else 12.0
        p.setFont(mono_font(14, bold=True, letter_spacing=0.8))
        p.setPen(_rgba(pal.ink, 0.62))
        p.drawText(QRectF(cx + pad_l, rect.top() + 6.0, cw - pad_l - 4.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sc.short_label)

        vf = sport_display_font(25, weight=QFont.Weight.ExtraBold, italic=False)
        v_el = QFontMetricsF(vf).elidedText(sc.value, Qt.TextElideMode.ElideRight, cw - pad_l - 6.0)
        p.setFont(vf)
        p.setPen(pal.accent if sc.highlighted else pal.ink)
        p.drawText(QRectF(cx + pad_l, rect.top() + 24.0, cw - pad_l - 4.0, 28.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, v_el)


def _draw_portrait_combat(p: QPainter, rect: QRectF, combat: CombatSummarySpec, pal: SkinPalette) -> None:
    """9:16 mobile-first anchored combat output block (>= 14px logical floor)."""
    p.setFont(sans_font(15, bold=True))
    p.setPen(_rgba(pal.ink, 0.70))
    lbl_fm = QFontMetricsF(sans_font(15, bold=True))
    lw_px = lbl_fm.horizontalAdvance(combat.headline_label)
    p.drawText(QRectF(rect.left(), rect.top() + 4.0, lw_px + 4.0, 26.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, combat.headline_label)

    p.setFont(sport_display_font(32, weight=QFont.Weight.ExtraBold, italic=False))
    p.setPen(pal.ink)
    p.drawText(QRectF(rect.left() + lw_px + 10.0, rect.top(), 150.0, 32.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, combat.headline_val)

    p.setFont(sport_display_font(22, weight=QFont.Weight.ExtraBold, italic=False))
    p.setPen(pal.accent)
    p.drawText(QRectF(rect.right() - 120.0, rect.top() + 2.0, 120.0, 28.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, combat.right_tag)

    bar_y = rect.top() + 39.0
    p.fillRect(QRectF(rect.left(), bar_y, rect.width(), 4.0), _rgba(pal.ink, 0.14))
    bg_g = QLinearGradient(rect.left(), bar_y, rect.left() + rect.width() * combat.fill_ratio, bar_y)
    bg_g.setColorAt(0.0, pal.accent)
    bg_g.setColorAt(1.0, pal.ink_hi)
    p.fillRect(QRectF(rect.left(), bar_y, rect.width() * combat.fill_ratio, 4.0), QBrush(bg_g))

    sub_y = bar_y + 11.0
    cw = rect.width() / 4.0
    for idx, (clbl, cval, role) in enumerate(combat.cells):
        sx = rect.left() + idx * cw
        short_lbl = clbl[:2]
        lf = sans_font(14, bold=False)
        lpx = QFontMetricsF(lf).horizontalAdvance(short_lbl)
        p.setFont(lf)
        p.setPen(_rgba(pal.ink, 0.68))
        p.drawText(QRectF(sx, sub_y, lpx + 4.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, short_lbl)
        p.setFont(mono_font(18, bold=True))
        p.setPen(_combat_role_color(role, pal))
        p.drawText(QRectF(sx + lpx + 6.0, sub_y, cw - lpx - 8.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, cval)


def _draw_fallback_art_bg(p: QPainter, rect: QRectF, data: MatchRecapData, pal: SkinPalette) -> None:
    p.save()
    p.setClipRect(rect)
    rad = QRadialGradient(rect.center(), max(rect.width(), rect.height()) * 0.55)
    rad.setColorAt(0.0, _rgba(pal.accent, 0.18))
    rad.setColorAt(0.65, _rgba(pal.bg, 0.65))
    rad.setColorAt(1.0, pal.bg)
    p.fillRect(rect, QBrush(rad))
    hero_ico = _load_local_image(data.hero_icon_path)
    if hero_ico is not None:
        sz = min(rect.width(), rect.height()) * 0.65
        masked = _apply_rect_fade_mask(
            _blend_with_saturation(hero_ico, 0.45, (pal.bg.red(), pal.bg.green(), pal.bg.blue(), 80)),
            left_fade=0.30,
            right_fade=0.30,
            top_fade=0.30,
            bottom_fade=0.30,
            peak_alpha=0.25,
        )
        p.drawImage(QRectF(rect.center().x() - sz * 0.5, rect.center().y() - sz * 0.5, sz, sz), masked)
    p.restore()


# ---------------------------------------------------------------------------
# L02: Endfield Diagonal Codename Poster (1160 x 640)
# ---------------------------------------------------------------------------


def render_l02_endfield_slash(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    oversample: float = 2.0,
) -> None:
    lw, lh = 1160.0, 640.0
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    p.fillRect(QRectF(0.0, 0.0, lw, lh), pal.bg)

    _file_tag, watermark = hero_code_and_watermark(data)
    # 168px hollow Chakra codename top-left
    f_code = mecha_display_font(168, bold=True, italic=False, letter_spacing=6.0)
    _draw_hollow_text(p, f_code, watermark, 26.0, 146.0, _rgba(pal.ink, 0.09), 1.5)

    # Right art stage (x=260..1160)
    art_r = QRectF(260.0, 0.0, 900.0, lh)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="right", art_kind=art_kind)
        cropped = _cover_crop(art_src, art_r.width(), art_r.height(), focal_x=fx, focal_y=fy, oversample=oversample)
        masked = _apply_rect_fade_mask(cropped, left_fade=0.38, peak_alpha=0.98)
        p.drawImage(art_r, masked)
        bright_left = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.0, 0.35, 0.35, 0.50)) > 0.45
        bright_tr = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.68, 0.0, 0.32, 0.32)) > 0.45
        top_rad = QRadialGradient(QPointF(lw - 95.0, 88.0), 340.0)
        top_rad.setColorAt(0.0, _rgba(pal.bg, 0.88 if bright_tr else 0.52))
        top_rad.setColorAt(0.50, _rgba(pal.bg, 0.52 if bright_tr else 0.18))
        top_rad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(art_r, QBrush(top_rad))
        scrim_v = QLinearGradient(0.0, 0.0, 0.0, lh)
        scrim_v.setColorAt(0.0, _rgba(pal.bg, 0.38 if bright_left else 0.24))
        scrim_v.setColorAt(0.25, QColor(0, 0, 0, 0))
        scrim_v.setColorAt(0.62, QColor(0, 0, 0, 0))
        scrim_v.setColorAt(0.92, _rgba(pal.bg, 0.96))
        scrim_v.setColorAt(1.0, pal.bg)
        p.fillRect(art_r, QBrush(scrim_v))
        if bright_left:
            scrim_l = QLinearGradient(0.0, 0.0, 560.0, 0.0)
            scrim_l.setColorAt(0.0, _rgba(pal.bg, 0.88))
            scrim_l.setColorAt(0.70, _rgba(pal.bg, 0.56))
            scrim_l.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0.0, 0.0, 560.0, lh), QBrush(scrim_l))
    else:
        _draw_fallback_art_bg(p, art_r, data, pal)

    # 15-deg diagonal light beam (436,0) -> (266,640)
    beam_g = QLinearGradient(0.0, 0.0, 0.0, lh)
    beam_g.setColorAt(0.0, _rgba(pal.accent, 0.0))
    beam_g.setColorAt(0.45, _rgba(pal.accent, 0.52))
    beam_g.setColorAt(1.0, _rgba(pal.accent, 0.0))
    p.save()
    p.setPen(QPen(QBrush(beam_g), 2.0))
    p.drawLine(QPointF(436.0, 0.0), QPointF(266.0, lh))
    p.restore()

    if vis.show_rating:
        _draw_grade_style_d(p, lw - 44.0, 26.0, data, pal, size_px=98, portrait=False)

    # Left rail (top=32, left=44, w=430)
    lx, lw_rail = 44.0, 430.0
    m_parts = meta_parts(data, include_patch=True)
    pkda = parse_kda(data.kda)
    if pkda:
        m_parts.insert(0, pkda[3])
    eyebrow = " · ".join(m_parts) if (vis.show_match_meta and m_parts) else _file_tag
    p.setFont(mono_font(12, bold=True, letter_spacing=1.2))
    p.setPen(_rgba(pal.ink, 0.64))
    p.drawText(QRectF(lx, 32.0, lw_rail, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, eyebrow)

    cur_y = 56.0
    if vis.show_result:
        cur_y += _draw_status_line(p, lx, cur_y, data, pal, font_px=12.5) + 8.0
    _draw_hero_title(p, hero_display_name(data), lx, cur_y + 68.0, 68, lw_rail, pal)
    cur_y += 74.0
    _draw_identity_subrow(p, lx, cur_y, lw_rail + 40.0, data, pal, vis, portrait=False)

    # Mid block anchored above dock (dock top=564)
    aug_rows = max(1, (len(data.augments[:6]) + 1) // 2) if data.augments else 1
    aug_h = aug_rows * 29.0 + max(0, aug_rows - 1) * 6.0
    aug_top = lh - 92.0 - aug_h
    _draw_hex_augments(p, QRectF(lx, aug_top, lw_rail, aug_h), data, pal, three_col=False, portrait=False)
    _draw_kda_kinetic(p, lx, aug_top - 16.0, data.kda, pal, px=58, align_right=False, stepped=True)

    # 58px slim single-row bottom dock
    dock_y = lh - 76.0
    p.setPen(QPen(_rgba(pal.ink, 0.14), 1.0))
    p.drawLine(QPointF(44.0, dock_y), QPointF(lw - 44.0, dock_y))

    items_w = _draw_compact_items(p, 44.0, dock_y + 12.0, data, pal, tile_sz=34.0, gap=8.0)
    _, stat_cells = prepare_stat_items(data)
    combat = prepare_combat_summary(data)
    right_x = lw - 44.0
    if vis.show_combat_data:
        c_w = 264.0
        _draw_combat_slim(p, QRectF(right_x - c_w, dock_y + 8.0, c_w, 44.0), combat, data, pal)
        right_x -= c_w + 22.0
    if vis.show_stats:
        st_left = 44.0 + items_w + 22.0
        st_w = max(160.0, right_x - st_left)
        _draw_key_stats_inline(p, QRectF(st_left, dock_y + 12.0, st_w, 34.0), stat_cells, pal)


# ---------------------------------------------------------------------------
# L03: Diagonal Slash & Blade Dynamic Poster (1160 x 640)
# ---------------------------------------------------------------------------


def render_l03_kinetic_blade(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    oversample: float = 2.0,
) -> None:
    lw, lh = 1160.0, 640.0
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    p.fillRect(QRectF(0.0, 0.0, lw, lh), pal.bg)

    _file_tag, watermark = hero_code_and_watermark(data)
    f_giant = sport_display_font(188, weight=QFont.Weight.Black, italic=True, letter_spacing=3.0)
    _draw_hollow_text(p, f_giant, watermark, 32.0, 198.0, _rgba(pal.accent, 0.14), 1.5)

    sg = QLinearGradient(250.0, 0.0, 430.0, lh)
    sg.setColorAt(0.0, _rgba(pal.accent, 0.0))
    sg.setColorAt(0.5, _rgba(pal.accent, 0.54))
    sg.setColorAt(1.0, _rgba(pal.accent, 0.0))
    p.save()
    p.setPen(QPen(QBrush(sg), 2.0))
    p.drawLine(QPointF(250.0, 0.0), QPointF(430.0, lh))
    p.restore()

    art_r = QRectF(260.0, 0.0, 900.0, lh)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="right", art_kind=art_kind)
        cropped = _cover_crop(art_src, art_r.width(), art_r.height(), focal_x=fx, focal_y=fy, oversample=oversample)
        masked = _apply_angled_fade_mask(cropped, angle_deg=104.0, fade_start=0.05, fade_end=0.44)
        p.drawImage(art_r, masked)
        bright_left = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.0, 0.35, 0.40, 0.55)) > 0.45
        bright_tr = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.68, 0.0, 0.32, 0.32)) > 0.45
        top_rad = QRadialGradient(QPointF(lw - 95.0, 92.0), 340.0)
        top_rad.setColorAt(0.0, _rgba(pal.bg, 0.88 if bright_tr else 0.52))
        top_rad.setColorAt(0.50, _rgba(pal.bg, 0.52 if bright_tr else 0.18))
        top_rad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(art_r, QBrush(top_rad))
        scrim_b = QLinearGradient(0.0, 0.0, 0.0, lh)
        scrim_b.setColorAt(0.0, _rgba(pal.bg, 0.36 if bright_left else 0.22))
        scrim_b.setColorAt(0.24, QColor(0, 0, 0, 0))
        scrim_b.setColorAt(0.58, QColor(0, 0, 0, 0))
        scrim_b.setColorAt(0.91, _rgba(pal.bg, 0.96))
        scrim_b.setColorAt(1.0, pal.bg)
        p.fillRect(art_r, QBrush(scrim_b))
        if bright_left:
            scrim_l = QLinearGradient(0.0, 0.0, 580.0, 0.0)
            scrim_l.setColorAt(0.0, _rgba(pal.bg, 0.88))
            scrim_l.setColorAt(0.75, _rgba(pal.bg, 0.52))
            scrim_l.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0.0, 0.0, 580.0, lh), QBrush(scrim_l))
    else:
        _draw_fallback_art_bg(p, art_r, data, pal)

    if vis.show_rating:
        _draw_grade_style_b(p, lw - 44.0, 24.0, data, pal, size_px=114, portrait=False)

    lx, stack_w = 44.0, 468.0
    m_parts = meta_parts(data, include_patch=True)
    pkda = parse_kda(data.kda)
    if pkda:
        m_parts.insert(0, pkda[3])
    eyebrow = " · ".join(m_parts) if (vis.show_match_meta and m_parts) else f"KINETIC // {_file_tag.replace('FILE // ', '')}"
    p.setFont(mono_font(12, bold=True, letter_spacing=1.2))
    p.setPen(_rgba(pal.ink, 0.64))
    p.drawText(QRectF(lx, 26.0, stack_w, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, eyebrow)

    cx_top = lx
    skin_txt = visible_skin_name(data) if vis.show_skin_name else ""
    pid_txt = vis.effective_player_name(data.player_name)
    if skin_txt:
        sf = sans_font(16, bold=True, letter_spacing=0.4)
        sfm = QFontMetricsF(sf)
        el_s = sfm.elidedText(skin_txt, Qt.TextElideMode.ElideRight, 270.0)
        p.setFont(sf)
        p.setPen(pal.ink)
        p.drawText(QRectF(cx_top, 48.0, 280.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_s)
        cx_top += sfm.horizontalAdvance(el_s) + 12.0
    if pid_txt:
        _draw_pid_pill(p, cx_top, 49.0, pid_txt, pal, font_px=13)

    # Bottom-up hero stack anchored above 68px dock (dock top = lh - 88 = 552; stack bottom = lh - 102 = 538)
    aug_rows = max(1, (len(data.augments[:6]) + 1) // 2) if data.augments else 1
    aug_h = aug_rows * 29.0 + max(0, aug_rows - 1) * 6.0
    aug_top = lh - 102.0 - aug_h
    _draw_hex_augments(p, QRectF(lx, aug_top, stack_w, aug_h), data, pal, three_col=False, portrait=False)

    kda_bot = aug_top - 14.0
    _draw_kda_kinetic(p, lx, kda_bot, data.kda, pal, px=64, align_right=False, stepped=False)

    hero_bot = kda_bot - 64.0
    combo_txt = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    if combo_txt:
        cf = sans_font(13, bold=True)
        el_c = QFontMetricsF(cf).elidedText(f"{'★ ' if data.combo_completed else '◆ '}{combo_txt}", Qt.TextElideMode.ElideRight, stack_w)
        p.setFont(cf)
        p.setPen(pal.accent)
        p.drawText(QRectF(lx, hero_bot - 20.0, stack_w, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_c)
        hero_bot -= 24.0

    hero_top = _draw_hero_title(p, hero_display_name(data), lx, hero_bot, 72, stack_w, pal, skew_deg=-6.0)
    if vis.show_result:
        _draw_status_line(p, lx, hero_top - 22.0, data, pal, font_px=12.5)

    # 68px flush dock
    dock_y = lh - 88.0
    p.setPen(QPen(_rgba(pal.accent, 0.24), 1.0))
    p.drawLine(QPointF(44.0, dock_y), QPointF(lw - 44.0, dock_y))

    items_w = _draw_compact_items(p, 44.0, dock_y + 16.0, data, pal, tile_sz=36.0, gap=8.0)
    _, stat_cells = prepare_stat_items(data)
    combat = prepare_combat_summary(data)
    right_x = lw - 44.0
    if vis.show_combat_data:
        cw = 252.0
        _draw_combat_flush(p, QRectF(right_x - cw, dock_y + 8.0, cw, 54.0), combat, pal)
        right_x -= cw + 24.0
    if vis.show_stats:
        st_l = 44.0 + items_w + 24.0
        st_w = min(400.0, max(200.0, right_x - st_l))
        _draw_stats_flush(p, QRectF(st_l, dock_y + 11.0, st_w, 48.0), stat_cells, pal)


# ---------------------------------------------------------------------------
# L04: Cinema Spotlight Poster (1160 x 640)
# ---------------------------------------------------------------------------


def render_l04_cinema_spotlight(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    oversample: float = 2.0,
) -> None:
    lw, lh = 1160.0, 640.0
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    p.fillRect(QRectF(0.0, 0.0, lw, lh), pal.bg)

    full_r = QRectF(0.0, 0.0, lw, lh)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="center", art_kind=art_kind)
        cropped = _cover_crop(art_src, lw, lh, focal_x=fx, focal_y=fy, oversample=oversample)
        p.drawImage(full_r, cropped)
        bright_bot = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.05, 0.58, 0.90, 0.40)) > 0.45
        bright_tr = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.70, 0.0, 0.30, 0.32)) > 0.45
        top_rad = QRadialGradient(QPointF(lw - 95.0, 92.0), 340.0)
        top_rad.setColorAt(0.0, _rgba(pal.bg, 0.88 if bright_tr else 0.50))
        top_rad.setColorAt(0.50, _rgba(pal.bg, 0.52 if bright_tr else 0.18))
        top_rad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(full_r, QBrush(top_rad))
        vig = QRadialGradient(QPointF(lw * 0.50, lh * 0.34), lw * 0.56)
        vig.setColorAt(0.32, QColor(0, 0, 0, 0))
        vig.setColorAt(1.0, _rgba(pal.bg, 0.68 if bright_bot else 0.56))
        p.fillRect(full_r, QBrush(vig))
        scrim = QLinearGradient(0.0, 0.0, 0.0, lh)
        scrim.setColorAt(0.0, _rgba(pal.bg, 0.48 if bright_bot else 0.34))
        scrim.setColorAt(0.18, QColor(0, 0, 0, 0))
        scrim.setColorAt(0.54, QColor(0, 0, 0, 0))
        scrim.setColorAt(0.88, _rgba(pal.bg, 0.96))
        scrim.setColorAt(1.0, pal.bg)
        p.fillRect(full_r, QBrush(scrim))
    else:
        _draw_fallback_art_bg(p, full_r, data, pal)

    _file_tag, watermark = hero_code_and_watermark(data)
    p.setFont(mono_font(12, bold=True, letter_spacing=1.2))
    p.setPen(_rgba(pal.ink, 0.68))
    p.drawText(QRectF(44.0, 26.0, 480.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"HEXHELPER CINEMA // {watermark}")

    m_parts = meta_parts(data, include_patch=True)
    pkda = parse_kda(data.kda)
    if pkda:
        m_parts.insert(0, pkda[3])
    if vis.show_match_meta and m_parts:
        p.drawText(QRectF(44.0, 46.0, 520.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, " · ".join(m_parts))

    if vis.show_rating:
        _draw_grade_style_c(p, lw - 44.0, 24.0, data, pal, size_px=114, portrait=False)

    # Lower symmetric wings above 72px footer (footer top = lh - 90 = 550; wings bottom = lh - 106 = 534)
    wing_bot = lh - 106.0
    sub_h_est = _draw_identity_subrow(p, 44.0, wing_bot, 650.0, data, pal, vis, portrait=False, dry_run=True)
    _draw_kda_kinetic(p, lw - 44.0, wing_bot - 4.0, data.kda, pal, px=68, align_right=True, stepped=False)

    if sub_h_est > 0.0:
        sub_y = wing_bot - sub_h_est
        _draw_identity_subrow(p, 44.0, sub_y, 650.0, data, pal, vis, portrait=False)
        hero_bot = sub_y - 6.0
    else:
        hero_bot = wing_bot
    hero_top = _draw_hero_title(p, hero_display_name(data), 44.0, hero_bot, 70, 640.0, pal)
    if vis.show_result:
        _draw_status_line(p, 44.0, hero_top - 22.0, data, pal, font_px=12.5)

    # 72px zero-blackhole balanced footer
    foot_y = lh - 90.0
    p.setPen(QPen(_rgba(pal.ink, 0.14), 1.0))
    p.drawLine(QPointF(44.0, foot_y), QPointF(lw - 44.0, foot_y))

    three_col = len(data.augments[:6]) > 4
    aug_w = 344.0
    _draw_hex_augments(p, QRectF(44.0, foot_y + 8.0, aug_w, 64.0), data, pal, three_col=three_col, portrait=False)

    _, stat_cells = prepare_stat_items(data)
    combat = prepare_combat_summary(data)
    if vis.show_stats or vis.show_combat_data:
        items_x = 44.0 + aug_w + 14.0
        _draw_compact_items(p, items_x, foot_y + 20.0, data, pal, tile_sz=35.0, gap=5.0)
        right_x = lw - 44.0
        if vis.show_combat_data:
            cw = 262.0
            _draw_combat_flush(p, QRectF(right_x - cw, foot_y + 10.0, cw, 54.0), combat, pal)
            right_x -= cw + 14.0
        if vis.show_stats:
            if vis.show_combat_data:
                # 2x2 key stats mini block
                picked = [stat_cells[0], stat_cells[1], stat_cells[2], stat_cells[6]] if len(stat_cells) >= 7 else stat_cells[:4]
                mini_w = 178.0
                _draw_stats_flush(p, QRectF(right_x - mini_w, foot_y + 12.0, mini_w, 50.0), picked, pal)
            else:
                st_l = items_x + 245.0
                _draw_stats_flush(p, QRectF(st_l, foot_y + 12.0, max(200.0, right_x - st_l), 50.0), stat_cells, pal)
    else:
        # Both stats & combat hidden -> float items evenly to right edge (no dead gap)
        items_w = 6 * 38.0 + 5 * 10.0
        _draw_compact_items(p, lw - 44.0 - items_w, foot_y + 18.0, data, pal, tile_sz=38.0, gap=10.0)


# ---------------------------------------------------------------------------
# Portrait Shared Bottom-Up Stack Helper (Strict 9:16: 675 x 1200)
# ---------------------------------------------------------------------------


def _draw_portrait_footer_stack(
    p: QPainter,
    left_x: float,
    right_x: float,
    bottom_y: float,
    data: MatchRecapData,
    pal: SkinPalette,
    vis: RecapVisibilityOptions,
    *,
    item_sz: float = 48.0,
    include_kda_row: bool = True,
) -> float:
    """Pack combat -> KPI4 -> 6 items -> hex augments -> optional KDA row upward from bottom_y; returns top Y."""
    w = right_x - left_x
    cur_bot = bottom_y

    combat = prepare_combat_summary(data)
    if vis.show_combat_data:
        c_h = 74.0
        _draw_portrait_combat(p, QRectF(left_x, cur_bot - c_h, w, c_h), combat, pal)
        cur_bot -= c_h + 12.0

    _, stat_cells = prepare_stat_items(data)
    if vis.show_stats:
        k_h = 58.0
        _draw_portrait_kpi4(p, QRectF(left_x, cur_bot - k_h, w, k_h), stat_cells, pal)
        cur_bot -= k_h + 12.0

    _draw_compact_items(p, left_x, cur_bot - item_sz, data, pal, tile_sz=item_sz, total_width=w, radius=5.0)
    cur_bot -= item_sz + 12.0

    aug_rows = max(1, (len(data.augments[:6]) + 1) // 2) if data.augments else 1
    aug_h = aug_rows * 36.0 + max(0, aug_rows - 1) * 8.0
    _draw_hex_augments(p, QRectF(left_x, cur_bot - aug_h, w, aug_h), data, pal, three_col=False, portrait=True)
    cur_bot -= aug_h + 12.0

    if include_kda_row:
        row_h = 58.0
        p.setPen(QPen(_rgba(pal.ink, 0.14), 1.0))
        p.drawLine(QPointF(left_x, cur_bot - row_h), QPointF(right_x, cur_bot - row_h))
        _draw_kda_kinetic(p, left_x, cur_bot - 4.0, data.kda, pal, px=58, align_right=False, stepped=False)
        if vis.show_match_meta:
            pkda = parse_kda(data.kda)
            dur = meta_parts(data, include_patch=False)
            sub_meta = " · ".join([x for x in ([pkda[3] if pkda else ""] + dur[-1:]) if x])
            if sub_meta:
                p.setFont(mono_font(14, bold=True, letter_spacing=1.0))
                p.setPen(_rgba(pal.ink, 0.68))
                p.drawText(QRectF(left_x + 220.0, cur_bot - 44.0, w - 220.0, 28.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sub_meta)
        cur_bot -= row_h + 10.0

    return cur_bot


# ---------------------------------------------------------------------------
# P02: Full-Bleed Lockscreen Minimal Poster (675 x 1200)
# ---------------------------------------------------------------------------


def render_p02_fullbleed_poster(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    oversample: float = 2.0,
) -> None:
    lw, lh = 675.0, 1200.0
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    p.fillRect(QRectF(0.0, 0.0, lw, lh), pal.bg)

    art_r = QRectF(0.0, 0.0, lw, 1040.0)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="tall", art_kind=art_kind)
        cropped = _cover_crop(art_src, art_r.width(), art_r.height(), focal_x=fx, focal_y=fy, oversample=oversample)
        masked = _apply_rect_fade_mask(cropped, bottom_fade=0.32, peak_alpha=0.98)
        p.drawImage(art_r, masked)
        bright_top = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.45, 0.0, 0.55, 0.25)) > 0.45
        bright_bot = pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.0, 0.55, 1.0, 0.42)) > 0.45
        tr = QRadialGradient(QPointF(lw * 0.86, 144.0), 280.0)
        tr.setColorAt(0.0, _rgba(pal.bg, 0.86 if bright_top else 0.56))
        tr.setColorAt(0.50, _rgba(pal.bg, 0.50 if bright_top else 0.16))
        tr.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0.0, 0.0, lw, lh), QBrush(tr))
        scrim = QLinearGradient(0.0, 0.0, 0.0, lh)
        scrim.setColorAt(0.0, _rgba(pal.bg, 0.54 if bright_top else 0.44))
        scrim.setColorAt(0.16, QColor(0, 0, 0, 0))
        scrim.setColorAt(0.54, QColor(0, 0, 0, 0))
        scrim.setColorAt(0.88 if bright_bot else 0.90, _rgba(pal.bg, 0.96))
        scrim.setColorAt(1.0, pal.bg)
        p.fillRect(QRectF(0.0, 0.0, lw, lh), QBrush(scrim))
    else:
        _draw_fallback_art_bg(p, art_r, data, pal)

    _file_tag, watermark = hero_code_and_watermark(data)
    p.setFont(mono_font(14, bold=True, letter_spacing=1.2))
    p.setPen(_rgba(pal.ink, 0.72))
    p.drawText(QRectF(36.0, 28.0, 380.0, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"FULL-BLEED // {watermark}")
    if vis.show_match_meta:
        m_parts = meta_parts(data, include_patch=True)
        pkda = parse_kda(data.kda)
        if pkda:
            m_parts.insert(0, pkda[3])
        p.drawText(QRectF(36.0, 52.0, 420.0, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, " · ".join(m_parts))

    if vis.show_rating:
        _draw_grade_style_c(p, lw - 36.0, 28.0, data, pal, size_px=118, portrait=True)

    # Bottom footer + 2-line separated identity + hero/KDA split row
    top_y = _draw_portrait_footer_stack(p, 36.0, lw - 36.0, lh - 26.0, data, pal, vis, item_sz=44.0, include_kda_row=False)

    # 2-line separated identity above augments
    skin_h = 29.0 if (vis.show_skin_name and visible_skin_name(data) or vis.effective_player_name(data.player_name)) else 0.0
    combo_h = 23.0 if (vis.show_combo_tag and (data.combo_title or "").strip()) else 0.0
    id_h = skin_h + combo_h
    if id_h > 0.0:
        _draw_identity_subrow(p, 36.0, top_y - id_h, lw - 72.0, data, pal, vis, portrait=True)
        top_y -= id_h + 10.0

    # Hero + KDA split row
    _draw_kda_kinetic(p, lw - 36.0, top_y, data.kda, pal, px=64, align_right=True, stepped=False)
    hero_top = _draw_hero_title(p, hero_display_name(data), 36.0, top_y, 72, 340.0, pal)
    if vis.show_result:
        _draw_status_line(p, 36.0, hero_top - 22.0, data, pal, font_px=14.5)


# ---------------------------------------------------------------------------
# P03: Magazine Editorial Cover 9:16 (675 x 1200, Obsidian #0F1117 + Skin Accent)
# ---------------------------------------------------------------------------


def render_p03_magazine_cover(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    oversample: float = 2.0,
) -> None:
    lw, lh = 675.0, 1200.0
    art_src, art_kind = _load_preferred_center_art(data)
    raw_pal = _extract_skin_palette(art_src, won=data.won)
    # P03 keeps neutral obsidian #0F1117 base while adapting accent & tinted ink from skin
    pal = SkinPalette(
        bg=QColor("#0F1117"),
        ink=raw_pal.ink,
        ink_hi=raw_pal.ink_hi,
        accent=raw_pal.accent,
        is_monochrome_fallback=raw_pal.is_monochrome_fallback,
        is_bright_skin=raw_pal.is_bright_skin,
        accent_contrast_on_bg=raw_pal.accent_contrast_on_bg,
        ink_contrast_on_bg=raw_pal.ink_contrast_on_bg,
    )
    p.fillRect(QRectF(0.0, 0.0, lw, lh), pal.bg)

    _file_tag, watermark = hero_code_and_watermark(data)
    # Masthead
    p.setFont(mono_font(14, bold=True, letter_spacing=1.0))
    p.setPen(_rgba(pal.ink, 0.68))
    p.drawText(QRectF(36.0, 24.0, 320.0, 26.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"HEXHELPER ISSUE // {_file_tag.replace('FILE // ', '')}")
    right_mast = " · ".join(meta_parts(data, include_patch=True)) if vis.show_match_meta else f"PATCH {data.dataset_patch or '26.23'}"
    p.drawText(QRectF(260.0, 24.0, lw - 296.0, 26.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_mast)
    p.setPen(QPen(_rgba(pal.accent, 0.28), 1.0))
    p.drawLine(QPointF(36.0, 54.0), QPointF(lw - 36.0, 54.0))

    # Giant hollow alias at y=52
    f_alias = mecha_display_font(138, bold=True, italic=False, letter_spacing=4.0)
    _draw_hollow_text(p, f_alias, watermark, 28.0, 174.0, _rgba(pal.accent, 0.16), 1.5)

    # Art frame y=56..836
    art_r = QRectF(0.0, 56.0, lw, 780.0)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="tall", art_kind=art_kind)
        cropped = _cover_crop(art_src, art_r.width(), art_r.height(), focal_x=fx, focal_y=fy, oversample=oversample)
        masked = _apply_rect_fade_mask(cropped, top_fade=0.10, bottom_fade=0.38, peak_alpha=0.98)
        p.drawImage(art_r, masked)
        if pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.0, 0.55, 1.0, 0.45)) > 0.45:
            bot_sc = QLinearGradient(0.0, 420.0, 0.0, 840.0)
            bot_sc.setColorAt(0.0, QColor(0, 0, 0, 0))
            bot_sc.setColorAt(1.0, _rgba(pal.bg, 0.90))
            p.fillRect(art_r, QBrush(bot_sc))
    else:
        _draw_fallback_art_bg(p, art_r, data, pal)

    # Right vertical editorial margin
    skin_txt = visible_skin_name(data) if vis.show_skin_name else ""
    pid_txt = vis.effective_player_name(data.player_name)
    v_parts = [x for x in (skin_txt, f"ID · {pid_txt}" if pid_txt else "") if x]
    if v_parts:
        v_txt = "    ".join(v_parts)
        vf = sans_font(15, bold=True, letter_spacing=2.5)
        vfm = QFontMetricsF(vf)
        vw = min(480.0, vfm.horizontalAdvance(v_txt) + 12.0)
        p.save()
        p.fillRect(QRectF(lw - 32.0, 82.0, 22.0, vw + 10.0), _rgba(pal.bg, 0.45))
        p.setPen(QPen(_rgba(pal.accent, 0.55), 1.2))
        p.drawLine(QPointF(lw - 14.0, 82.0), QPointF(lw - 14.0, 82.0 + vw))
        p.translate(lw - 34.0, 84.0)
        p.rotate(90.0)
        p.setFont(vf)
        p.setPen(QColor(0, 0, 0, 195))
        p.drawText(QRectF(0.0, 1.0, vw, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, v_txt)
        p.setPen(_rgba(pal.ink, 0.94))
        p.drawText(QRectF(0.0, 0.0, vw, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, v_txt)
        p.restore()

    # Bottom dynamic body
    top_y = _draw_portrait_footer_stack(p, 36.0, lw - 36.0, lh - 26.0, data, pal, vis, item_sz=48.0, include_kda_row=True)

    combo_h = 24.0 if (vis.show_combo_tag and (data.combo_title or "").strip()) else 0.0
    if combo_h > 0.0:
        _draw_identity_subrow(p, 36.0, top_y - combo_h, lw - 72.0, data, pal, vis, omit_skin=True, omit_pid=True, portrait=True)
        top_y -= combo_h + 8.0

    # Split row: Hero kinetic title on left, Style B blade grade on right
    if vis.show_rating:
        _draw_grade_style_b(p, lw - 36.0, top_y - 145.0, data, pal, size_px=112, portrait=True)
    hero_top = _draw_hero_title(p, hero_display_name(data), 36.0, top_y, 68, 370.0, pal, skew_deg=-6.0)
    if vis.show_result:
        _draw_status_line(p, 36.0, hero_top - 22.0, data, pal, font_px=14.5)


# ---------------------------------------------------------------------------
# P04: Silk / Collector Monograph 9:16 (675 x 1200, Skin Adaptive Palette)
# ---------------------------------------------------------------------------


def render_p04_atelier_monograph(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    oversample: float = 2.0,
) -> None:
    lw, lh = 675.0, 1200.0
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    p.fillRect(QRectF(0.0, 0.0, lw, lh), pal.bg)

    # Unobstructed middle portrait window y=132..812 (h=680)
    art_r = QRectF(0.0, 132.0, lw, 680.0)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="p04_atelier", art_kind=art_kind)
        cropped = _cover_crop(art_src, art_r.width(), art_r.height(), focal_x=fx, focal_y=fy, oversample=oversample)
        masked = _apply_rect_fade_mask(cropped, top_fade=0.11, bottom_fade=0.32, peak_alpha=0.98)
        p.drawImage(art_r, masked)
        if pal.is_bright_skin or measure_region_luminance(cropped, QRectF(0.0, 0.65, 1.0, 0.35)) > 0.45:
            sc_b = QLinearGradient(0.0, 560.0, 0.0, 812.0)
            sc_b.setColorAt(0.0, QColor(0, 0, 0, 0))
            sc_b.setColorAt(1.0, _rgba(pal.bg, 0.90))
            p.fillRect(art_r, QBrush(sc_b))
    else:
        _draw_fallback_art_bg(p, art_r, data, pal)

    # Top header (top=26, left=36, right=36)
    _file_tag, _wm = hero_code_and_watermark(data)
    top_eyebrow = " · ".join(meta_parts(data, include_patch=True)) if vis.show_match_meta else f"ATELIER // {_file_tag.replace('FILE // ', '')}"
    p.setFont(mono_font(14, bold=True, letter_spacing=1.1))
    p.setPen(_rgba(pal.ink, 0.68))
    p.drawText(QRectF(36.0, 26.0, 390.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, top_eyebrow)

    cur_y = 50.0
    if vis.show_result:
        cur_y += _draw_status_line(p, 36.0, cur_y, data, pal, font_px=14.5) + 4.0
    _draw_hero_title(p, hero_display_name(data), 36.0, cur_y + 56.0, 58, 370.0, pal, serif=True)

    if vis.show_rating:
        _draw_grade_style_d(p, lw - 36.0, 26.0, data, pal, size_px=96, portrait=True)

    # Bottom footer pack upward from lh - 26
    top_y = _draw_portrait_footer_stack(p, 36.0, lw - 36.0, lh - 26.0, data, pal, vis, item_sz=48.0, include_kda_row=True)

    skin_h = 29.0 if (vis.show_skin_name and visible_skin_name(data) or vis.effective_player_name(data.player_name)) else 0.0
    combo_h = 23.0 if (vis.show_combo_tag and (data.combo_title or "").strip()) else 0.0
    id_h = skin_h + combo_h
    if id_h > 0.0:
        _draw_identity_subrow(p, 36.0, top_y - id_h, lw - 72.0, data, pal, vis, portrait=True)


NEW_TEMPLATE_PAINTERS: dict[
    str,
    Callable[[QPainter, MatchRecapData, RecapVisibilityOptions, float], None],
] = {
    "l02_endfield_slash": render_l02_endfield_slash,
    "l03_kinetic_blade": render_l03_kinetic_blade,
    "l04_cinema_spotlight": render_l04_cinema_spotlight,
    "p02_fullbleed_poster": render_p02_fullbleed_poster,
    "p03_magazine_cover": render_p03_magazine_cover,
    "p04_atelier_monograph": render_p04_atelier_monograph,
}
