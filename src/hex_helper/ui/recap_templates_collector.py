"""8 Collector-Grade Match Recap Card Renderers (Styles C, F, G, A in 16:9 Landscape & 9:16 Portrait)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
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
)

from hex_helper.config import RecapVisibilityOptions
from hex_helper.data.recap_models import (
    MatchRecapData,
    derive_kill_participation,
    format_duration,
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
    _cover_crop,
    _load_local_image,
    _load_preferred_center_art,
    _resolve_skin_focal_point,
    cjk_serif_font,
    latin_font,
    mono_font,
    sans_font,
    sport_display_font,
)

COLLECTOR_TEMPLATE_IDS: tuple[str, ...] = (
    "c01_artbook_spread",
    "f01_museum_ticket",
    "g01_aurora_sleeve",
    "a01_editorial_stamp",
    "c02_artbook_cover",
    "f02_museum_ticket_v",
    "g02_aurora_sleeve_v",
    "a02_editorial_stamp_v",
)


@dataclass(frozen=True)
class _CollectorSchool:
    key: str
    paper: QColor
    card: QColor
    ink_dark: QColor
    ink_muted: QColor
    sep: QColor
    accent_win: QColor
    accent_loss: QColor
    accent_hi: QColor
    death_col: QColor
    assist_col: QColor
    track_bg: QColor
    grad_end: QColor
    use_grain: bool = True


# Colors are strictly isolated from forbidden Web Tactile Orange.
_SCHOOLS: dict[str, _CollectorSchool] = {
    "c": _CollectorSchool(
        key="c",
        paper=QColor("#F4F1EA"),
        card=QColor("#FFFFFF"),
        ink_dark=QColor("#0C0B0F"),
        ink_muted=QColor("#5E5951"),
        sep=QColor("#B4AEA4"),
        accent_win=QColor("#C81D38"),
        accent_loss=QColor("#7A3548"),
        accent_hi=QColor("#FF5E78"),
        death_col=QColor("#C81D38"),
        assist_col=QColor("#0D7A72"),
        track_bg=QColor("#DED9CE"),
        grad_end=QColor("#96142A"),
        use_grain=True,
    ),
    "f": _CollectorSchool(
        key="f",
        paper=QColor("#F5F4F8"),
        card=QColor("#FFFFFF"),
        ink_dark=QColor("#14111D"),
        ink_muted=QColor("#544D68"),
        sep=QColor("#BDB6CC"),
        accent_win=QColor("#7B2CFF"),
        accent_loss=QColor("#5B389E"),
        accent_hi=QColor("#C084FC"),
        death_col=QColor("#C82E72"),
        assist_col=QColor("#7B2CFF"),
        track_bg=QColor("#E2DFF0"),
        grad_end=QColor("#DF6B9B"),
        use_grain=True,
    ),
    "g": _CollectorSchool(
        key="g",
        paper=QColor("#F2F4F8"),
        card=QColor("#FFFFFF"),
        ink_dark=QColor("#11131A"),
        ink_muted=QColor("#5C6274"),
        sep=QColor("#B4BACB"),
        accent_win=QColor("#9333EA"),
        accent_loss=QColor("#4F46E5"),
        accent_hi=QColor("#38BDF8"),
        death_col=QColor("#EC4899"),
        assist_col=QColor("#0284C7"),
        track_bg=QColor("#DFE4EE"),
        grad_end=QColor("#EC4899"),
        use_grain=False,
    ),
    "a": _CollectorSchool(
        key="a",
        paper=QColor("#EDE8DF"),
        card=QColor("#FAF7F0"),
        ink_dark=QColor("#0D0D10"),
        ink_muted=QColor("#5C554C"),
        sep=QColor("#A59D90"),
        accent_win=QColor("#D92B1E"),
        accent_loss=QColor("#8E2A2A"),
        accent_hi=QColor("#F25244"),
        death_col=QColor("#D92B1E"),
        assist_col=QColor("#0E7C74"),
        track_bg=QColor("#DBD4C8"),
        grad_end=QColor("#B21F15"),
        use_grain=True,
    ),
}


def _rgba(c: QColor, alpha: float) -> QColor:
    return QColor(c.red(), c.green(), c.blue(), int(round(max(0.0, min(1.0, alpha)) * 255)))


def _school_accent(school: _CollectorSchool, data: MatchRecapData) -> QColor:
    return school.accent_loss if data.won == 0 else school.accent_win


def _fit_text_font(
    text: str,
    make_font: Callable[[int | float], QFont],
    start_px: int | float,
    min_px: int | float,
    max_w: float,
) -> tuple[QFont, QFontMetricsF, str]:
    hi = int(round(start_px))
    lo = int(round(min_px))
    if isinstance(start_px, float) and not start_px.is_integer():
        f = make_font(start_px)
        fm = QFontMetricsF(f)
        if fm.horizontalAdvance(text) <= max_w:
            return f, fm, text
        hi = int(math.floor(start_px))
    for px in range(hi, lo - 1, -1):
        f = make_font(px)
        fm = QFontMetricsF(f)
        if fm.horizontalAdvance(text) <= max_w:
            return f, fm, text
    f = make_font(lo)
    fm = QFontMetricsF(f)
    return f, fm, fm.elidedText(text, Qt.TextElideMode.ElideRight, max_w)


@lru_cache(maxsize=4)
def _paper_grain_tile(alpha_peak: int = 11) -> QImage:
    size = 128
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    state = 0x9E3779B9
    for y in range(size):
        for x in range(size):
            state = (1664525 * state + 1013904223) & 0xFFFFFFFF
            v = (state >> 24) & 0xFF
            if v > 148:
                a = int((v - 148) / 107.0 * alpha_peak)
                img.setPixelColor(x, y, QColor(20, 16, 12, a))
            elif v < 72:
                a = int((72 - v) / 72.0 * max(3, alpha_peak // 2))
                img.setPixelColor(x, y, QColor(255, 252, 245, a))
    return img


def _draw_backdrop(p: QPainter, w: float, h: float, school: _CollectorSchool) -> None:
    p.fillRect(QRectF(0.0, 0.0, w, h), school.paper)
    if school.use_grain:
        p.fillRect(QRectF(0.0, 0.0, w, h), QBrush(_paper_grain_tile(10)))


def _draw_aurora_ribbon(p: QPainter, x: float, y: float, w: float, h: float, *, won: int) -> None:
    g = QLinearGradient(x, y, x + w, y)
    if won == 0:
        g.setColorAt(0.0, QColor("#38BDF8"))
        g.setColorAt(0.5, QColor("#6366F1"))
        g.setColorAt(1.0, QColor("#94A3B8"))
    else:
        g.setColorAt(0.0, QColor("#38BDF8"))
        g.setColorAt(0.5, QColor("#A855F7"))
        g.setColorAt(1.0, QColor("#EC4899"))
    p.fillRect(QRectF(x, y, w, h), QBrush(g))


def _draw_hero_artwork(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    school: _CollectorSchool,
    oversample: float,
    *,
    focal_mode: str = "center",
    bottom_scrim_h: float = 0.0,
) -> None:
    art_src, art_kind = _load_preferred_center_art(data)
    acc = _school_accent(school, data)
    p.save()
    p.setClipRect(rect)
    p.fillRect(rect, school.ink_dark)

    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(
            art_src,
            hero_id=data.hero_id,
            skin_id=data.skin_id,
            mode=focal_mode,
            art_kind=art_kind,
        )
        cropped = _cover_crop(
            art_src,
            rect.width(),
            rect.height(),
            focal_x=fx,
            focal_y=fy,
            oversample=oversample,
        )
        p.drawImage(rect, cropped)
    else:
        # Styled high-craft editorial backdrop when splash art is absent
        bg = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        bg.setColorAt(0.0, school.ink_dark)
        bg.setColorAt(0.6, QColor(acc.red() // 3, acc.green() // 3, acc.blue() // 3))
        bg.setColorAt(1.0, QColor("#090C14"))
        p.fillRect(rect, QBrush(bg))
        file_tag, wm = hero_code_and_watermark(data)
        f_wm = latin_font(max(36, int(rect.width() * 0.17)), bold=True, letter_spacing=3.0)
        p.setFont(f_wm)
        p.setPen(QColor(255, 255, 255, 24))
        p.drawText(rect.adjusted(18.0, 0.0, -18.0, 0.0), Qt.AlignmentFlag.AlignCenter, wm)
        p.setFont(mono_font(11, bold=True, letter_spacing=1.4))
        p.setPen(_rgba(QColor("#F4F1EA"), 0.45))
        p.drawText(
            rect.adjusted(20.0, 18.0, -20.0, -18.0),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
            file_tag,
        )

    if bottom_scrim_h > 0.0:
        sy0 = max(rect.top(), rect.bottom() - bottom_scrim_h)
        sg = QLinearGradient(0.0, sy0, 0.0, rect.bottom())
        sg.setColorAt(0.0, QColor(10, 10, 14, 0))
        sg.setColorAt(0.48, QColor(10, 10, 14, 152))
        sg.setColorAt(1.0, QColor(10, 10, 14, 240))
        p.fillRect(QRectF(rect.left(), sy0, rect.width(), rect.bottom() - sy0), QBrush(sg))
    p.restore()


def _draw_result_tag(data: MatchRecapData, *, include_patch: bool = False) -> str:
    if data.won == 1:
        res = "VICTORY"
    elif data.won == 0:
        res = "DEFEAT"
    else:
        res = "ARAM"
    parts = [res]
    parts.append("首棱彩局" if data.is_first_prismatic else "常规局")
    dur = format_duration(data.duration_s)
    if dur:
        parts.append(dur)
    if include_patch:
        parts.append((data.dataset_patch or "26.24").strip())
    return " · ".join(parts)


def _draw_grade_box(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    school: _CollectorSchool,
    *,
    fill_bg: QColor,
    badge_bg: QColor,
    badge_fg: QColor,
    border_col: QColor | None = None,
    left_seam_col: QColor | None = None,
    shadow_col: QColor | None = None,
    aurora_frame: bool = False,
) -> None:
    p.save()
    if shadow_col is not None:
        p.fillRect(rect.translated(5.0, 5.0), shadow_col)

    if aurora_frame:
        frame_g = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        if data.won == 0:
            frame_g.setColorAt(0.0, QColor("#38BDF8"))
            frame_g.setColorAt(1.0, QColor("#6366F1"))
        else:
            frame_g.setColorAt(0.0, QColor("#38BDF8"))
            frame_g.setColorAt(0.5, QColor("#A855F7"))
            frame_g.setColorAt(1.0, QColor("#EC4899"))
        p.fillRect(rect, QBrush(frame_g))
        p.fillRect(rect.adjusted(3.0, 3.0, -3.0, -3.0), fill_bg)
    else:
        p.fillRect(rect, fill_bg)
        if border_col is not None:
            p.setPen(QPen(border_col, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(rect.adjusted(1.0, 1.0, -1.0, -1.0))

    if left_seam_col is not None:
        p.fillRect(QRectF(rect.left(), rect.top(), 2.0, rect.height()), left_seam_col)

    sc, gr, mvp = resolve_rating(data)
    if not vis.show_rating or sc <= 0.0 or not gr:
        # Clean studio archive stamp when rating visibility is disabled
        patch = (data.dataset_patch or "26.24").strip()
        p.setFont(latin_font(16, bold=True, letter_spacing=1.8))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(rect.adjusted(6.0, -7.0, -6.0, 0.0), Qt.AlignmentFlag.AlignCenter, "HEXHELPER")
        p.setFont(mono_font(10, bold=True, letter_spacing=1.5))
        p.setPen(QColor(255, 255, 255, 210))
        p.drawText(rect.adjusted(6.0, 18.0, -6.0, 0.0), Qt.AlignmentFlag.AlignCenter, f"ARCHIVE // {patch}")
        p.restore()
        return

    pad_x = 14.0
    right_col_w = 58.0
    glyph_rect = QRectF(
        rect.left() + pad_x,
        rect.top() + 8.0,
        max(54.0, rect.width() - pad_x * 2 - right_col_w - 6.0),
        rect.height() - 16.0,
    )
    font_px = int(max(36, min(62, rect.height() * 0.64)))
    fg = sport_display_font(font_px, weight=QFont.Weight.Black, italic=False, letter_spacing=-1.5)
    path = QPainterPath()
    path.addText(0.0, 0.0, fg, gr)
    br = path.boundingRect()
    if not br.isEmpty():
        if br.width() > glyph_rect.width():
            sc_fit = glyph_rect.width() / br.width()
            fg = sport_display_font(max(24, int(font_px * sc_fit)), weight=QFont.Weight.Black, italic=False, letter_spacing=-1.0)
            path = QPainterPath()
            path.addText(0.0, 0.0, fg, gr)
            br = path.boundingRect()
        tx = glyph_rect.center().x() - br.center().x()
        ty = glyph_rect.center().y() - br.center().y()
        p.save()
        p.translate(tx, ty)
        p.fillPath(path, QColor("#FFFFFF"))
        p.restore()

    meta_x = rect.right() - pad_x - right_col_w
    meta_top = rect.center().y() - 22.0
    p.setFont(mono_font(24, bold=True, letter_spacing=-0.4))
    p.setPen(QColor("#FFFFFF"))
    p.drawText(QRectF(meta_x, meta_top - 4.0, right_col_w, 26.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{sc:.1f}")

    badge_txt = mvp or "GRADE"
    pill_r = QRectF(rect.right() - pad_x - 46.0, meta_top + 25.0, 46.0, 19.0)
    if aurora_frame:
        _draw_aurora_ribbon(p, pill_r.left(), pill_r.top(), pill_r.width(), pill_r.height(), won=data.won)
    else:
        p.fillRect(pill_r, badge_bg)
    p.setFont(mono_font(10, bold=True, letter_spacing=1.2))
    p.setPen(badge_fg)
    p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, badge_txt)
    p.restore()


def _draw_kda_block(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    school: _CollectorSchool,
    *,
    dark_bg: bool = False,
    top_border: bool = False,
    bot_border: bool = True,
    pad_x: float = 0.0,
) -> None:
    p.save()
    main_ink = QColor("#FAF7F0") if dark_bg else school.ink_dark
    muted_ink = QColor("#B4ADA2") if dark_bg else school.ink_muted
    sep_ink = QColor("#57524A") if dark_bg else school.sep
    d_col = school.accent_hi if dark_bg else school.death_col
    a_col = QColor("#38BDF8") if dark_bg else school.assist_col

    if top_border:
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 2.0), school.ink_dark)
    if bot_border:
        p.fillRect(QRectF(rect.left(), rect.bottom() - 2.0, rect.width(), 2.0), school.ink_dark)

    parsed = parse_kda(data.kda)
    k_str, d_str, a_str, ratio_str = parsed if parsed else ("--", "--", "--", "-- KDA")

    df = sport_display_font(int(min(44, rect.height() * 0.68)), weight=QFont.Weight.Bold, italic=False, letter_spacing=-0.8)
    fm = QFontMetricsF(df)
    p.setFont(df)
    cur_x = rect.left() + pad_x
    base_h = rect.height()
    # Center digits vertically slightly toward bottom on full height
    digit_r_h = base_h - 4.0
    digit_y = rect.top() + (2.0 if not top_border else 10.0)
    for txt, col in ((k_str, main_ink), ("/", sep_ink), (d_str, d_col), ("/", sep_ink), (a_str, a_col)):
        tw = fm.horizontalAdvance(txt) + (3.0 if txt == "/" else 1.0)
        p.setPen(col)
        p.drawText(QRectF(cur_x, digit_y, tw + 4.0, digit_r_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, txt)
        cur_x += tw + (2.0 if txt == "/" else 1.0)

    right_w = max(110.0, rect.right() - pad_x - cur_x - 6.0)
    rx = rect.right() - pad_x - right_w
    p.setFont(mono_font(15, bold=True, letter_spacing=0.3))
    p.setPen(main_ink)
    p.drawText(QRectF(rx, rect.bottom() - 40.0, right_w, 20.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, ratio_str)

    tk = (data.team_kills or "").strip()
    team_txt = f"团队人头 {tk}" if tk else "海克斯大乱斗"
    p.setFont(sans_font(11, bold=False))
    p.setPen(muted_ink)
    p.drawText(QRectF(rx, rect.bottom() - 20.0, right_w, 17.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, team_txt)
    p.restore()


def _draw_section_header(
    p: QPainter,
    x: float,
    y: float,
    w: float,
    title: str,
    count_txt: str,
    school: _CollectorSchool,
    *,
    count_accent: bool = False,
) -> float:
    p.save()
    p.setFont(mono_font(10, bold=True, letter_spacing=1.2))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(x, y, w - 70.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
    p.setPen(school.accent_win if count_accent else school.ink_muted)
    p.drawText(QRectF(x + w - 70.0, y, 70.0, 15.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, count_txt)
    p.fillRect(QRectF(x, y + 17.0, w, 1.5), school.ink_dark)
    p.restore()
    return 24.0


def _draw_augment_grid(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    school: _CollectorSchool,
    *,
    track_mode: bool = False,
) -> None:
    augs = list(data.augments[:6])
    icons = list(data.augment_icon_paths[:6])
    count = len(augs)
    acc = _school_accent(school, data)
    header_h = _draw_section_header(
        p,
        rect.left(),
        rect.top(),
        rect.width(),
        "HEXTECH AUGMENTS · 海克斯强化",
        f"0{count} / 0{max(4, count)}" if count <= 4 else f"0{count} / 06",
        school,
        count_accent=(school.key in ("f", "g")),
    )
    area = QRectF(rect.left(), rect.top() + header_h, rect.width(), max(38.0, rect.height() - header_h))
    if count == 0:
        p.save()
        p.fillRect(area, school.card)
        p.setPen(QPen(school.ink_dark, 1.5))
        p.drawRect(area.adjusted(0.75, 0.75, -0.75, -0.75))
        p.setFont(sans_font(11, bold=False))
        p.setPen(school.ink_muted)
        p.drawText(area, Qt.AlignmentFlag.AlignCenter, "本局未记录海克斯强化卡")
        p.restore()
        return

    cols = 3 if count > 4 else 2
    rows = 2 if count > 2 else 1
    gap_x = 9.0
    gap_y = 8.0
    cw = (area.width() - gap_x * (cols - 1)) / cols
    ch = (area.height() - gap_y * (rows - 1)) / rows
    ch = min(ch, 50.0)

    rarity_map = {"prismatic": "棱彩", "gold": "黄金", "silver": "白银"}
    for idx, (aug_name, rar_raw) in enumerate(augs):
        r_i, c_i = divmod(idx, cols)
        cx = area.left() + c_i * (cw + gap_x)
        cy = area.top() + r_i * (ch + gap_y)
        cr = QRectF(cx, cy, cw, ch)
        rar = normalize_rarity(rar_raw)

        p.save()
        p.fillRect(cr, school.card)
        p.setPen(QPen(school.ink_dark, 1.5))
        p.drawRect(cr.adjusted(0.75, 0.75, -0.75, -0.75))

        stripe_r = QRectF(cx + 0.75, cy + 0.75, 4.5, ch - 1.5)
        if rar == "prismatic":
            sg = QLinearGradient(stripe_r.left(), stripe_r.top(), stripe_r.left(), stripe_r.bottom())
            if school.key == "g":
                sg.setColorAt(0.0, QColor("#38BDF8"))
                sg.setColorAt(0.5, QColor("#A855F7"))
                sg.setColorAt(1.0, QColor("#EC4899"))
            elif school.key == "f":
                sg.setColorAt(0.0, QColor("#7B2CFF"))
                sg.setColorAt(1.0, QColor("#DF6B9B"))
            else:
                sg.setColorAt(0.0, QColor("#9147FF"))
                sg.setColorAt(1.0, acc)
            p.fillRect(stripe_r, QBrush(sg))
        elif rar == "gold":
            p.fillRect(stripe_r, QColor("#D98B0A"))
        else:
            p.fillRect(stripe_r, QColor("#94A3B8"))

        # Icon circle
        ico_sz = min(26.0, max(20.0, ch - 16.0))
        ico_x = cx + 10.0
        ico_y = cy + (ch - ico_sz) * 0.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(school.ink_dark)
        p.drawEllipse(QRectF(ico_x, ico_y, ico_sz, ico_sz))
        icon_path = icons[idx] if idx < len(icons) else ""
        ico_img = _load_local_image(icon_path)
        if ico_img is not None:
            pad_in = 3.5
            inner_r = QRectF(ico_x + pad_in, ico_y + pad_in, ico_sz - pad_in * 2, ico_sz - pad_in * 2)
            clip_p = QPainterPath()
            clip_p.addEllipse(inner_r)
            p.save()
            p.setClipPath(clip_p)
            p.drawImage(inner_r, ico_img)
            p.restore()
        else:
            p.setFont(mono_font(9, bold=True))
            p.setPen(QColor("#F4F1EA"))
            p.drawText(QRectF(ico_x, ico_y, ico_sz, ico_sz), Qt.AlignmentFlag.AlignCenter, f"{idx + 1}")

        # Tier pill or TRACK badge
        if track_mode:
            tier_txt = f"TRK {idx + 1:02d}"
            pill_w = 46.0 if cols == 2 else 36.0
        else:
            tier_txt = f"{rarity_map.get(rar, '强化')} {idx + 1:02d}" if cols == 2 else f"{idx + 1:02d}"
            pill_w = 48.0 if cols == 2 else 24.0

        pill_r = QRectF(cx + cw - 8.0 - pill_w, cy + (ch - 18.0) * 0.5, pill_w, 18.0)
        if rar == "prismatic":
            p.fillRect(pill_r, school.ink_dark)
            pill_fg = QColor("#E0F2FE" if school.key == "g" else "#F4CEFF")
        elif rar == "gold":
            p.fillRect(pill_r, QColor("#EEF2FF" if school.key == "g" else "#F4DAA4"))
            pill_fg = school.ink_dark
        else:
            p.fillRect(pill_r, QColor("#E2E8F0"))
            pill_fg = school.ink_dark
        p.setPen(QPen(school.ink_dark, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(pill_r)
        p.setFont(mono_font(8, bold=True, letter_spacing=0.3))
        p.setPen(pill_fg)
        p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, tier_txt)

        txt_x = ico_x + ico_sz + 7.0
        txt_w = max(32.0, pill_r.left() - txt_x - 5.0)
        f_nm, _, nm_fit = _fit_text_font(
            aug_name or f"海克斯 #{idx + 1}",
            lambda px: sans_font(px, bold=True),
            13 if cols == 2 else 11,
            9,
            txt_w,
        )
        p.setFont(f_nm)
        p.setPen(school.ink_dark)
        p.drawText(QRectF(txt_x, cy, txt_w, ch), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, nm_fit)
        p.restore()


def _draw_item_grid_3x2(p: QPainter, rect: QRectF, data: MatchRecapData, school: _CollectorSchool) -> None:
    items = list(data.item_entries[:6])
    acc = _school_accent(school, data)
    header_h = _draw_section_header(
        p,
        rect.left(),
        rect.top(),
        rect.width(),
        "FINAL BUILD · 终局神装目录",
        f"0{len(items)} / 06",
        school,
        count_accent=(school.key in ("f", "g")),
    )
    area = QRectF(rect.left(), rect.top() + header_h, rect.width(), max(50.0, rect.height() - header_h))
    gap_x, gap_y = 9.0, 7.5
    cw = (area.width() - gap_x * 2) / 3.0
    ch = min(54.0, (area.height() - gap_y) / 2.0)

    for idx in range(6):
        r_i, c_i = divmod(idx, 3)
        cx = area.left() + c_i * (cw + gap_x)
        cy = area.top() + r_i * (ch + gap_y)
        cr = QRectF(cx, cy, cw, ch)

        p.save()
        p.fillRect(cr, school.card if idx < len(items) else _rgba(school.card, 0.55))
        p.setPen(QPen(school.ink_dark if idx < len(items) else _rgba(school.ink_dark, 0.35), 1.5))
        p.drawRect(cr.adjusted(0.75, 0.75, -0.75, -0.75))

        thumb_sz = max(26.0, ch - 10.0)
        tr = QRectF(cx + 5.0, cy + (ch - thumb_sz) * 0.5, thumb_sz, thumb_sz)
        p.fillRect(tr, school.ink_dark if idx < len(items) else _rgba(school.ink_dark, 0.14))

        slot_col = acc if school.key in ("f", "g") else school.ink_muted
        if idx < len(items):
            nm, icon_path = items[idx]
            im = _load_local_image(icon_path)
            if im is not None:
                p.drawImage(tr.adjusted(1.0, 1.0, -1.0, -1.0), im)
            p.setPen(QPen(school.ink_dark, 1.0))
            p.drawRect(tr)

            tx = tr.right() + 7.0
            tw = max(36.0, cr.right() - tx - 5.0)
            p.setFont(mono_font(8, bold=True, letter_spacing=0.4))
            p.setPen(slot_col)
            p.drawText(QRectF(tx, cy + 6.0, tw, 12.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, f"ITEM [{idx + 1:02d}]")

            f_it, _, it_fit = _fit_text_font(
                (nm or "--").strip(),
                lambda px: sans_font(px, bold=True),
                12 if cw >= 180.0 else 11,
                8,
                tw,
            )
            p.setFont(f_it)
            p.setPen(school.ink_dark)
            p.drawText(QRectF(tx, cy + 17.0, tw, ch - 21.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, it_fit)
        else:
            tx = tr.right() + 7.0
            tw = max(36.0, cr.right() - tx - 5.0)
            p.setFont(mono_font(8, bold=True, letter_spacing=0.4))
            p.setPen(_rgba(school.ink_muted, 0.7))
            p.drawText(QRectF(tx, cy, tw, ch), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"EMPTY [{idx + 1:02d}]")
        p.restore()


def _draw_stats_ruler(p: QPainter, rect: QRectF, data: MatchRecapData, school: _CollectorSchool) -> None:
    _, cells = prepare_stat_items(data)
    show_cells = cells[:6]
    if not show_cells:
        return
    p.save()
    p.fillRect(rect, school.ink_dark)
    n = len(show_cells)
    col_w = rect.width() / n
    for i, cell in enumerate(show_cells):
        cx = rect.left() + i * col_w
        if i > 0:
            p.fillRect(QRectF(cx, rect.top() + 10.0, 1.0, rect.height() - 20.0), QColor(250, 247, 240, 42))
        lbl_txt = cell.full_label
        if QFontMetricsF(sans_font(9, bold=True)).horizontalAdvance(lbl_txt) > col_w - 6.0:
            lbl_txt = cell.short_label
        p.setFont(sans_font(9, bold=True))
        p.setPen(QColor("#A6A096"))
        p.drawText(QRectF(cx + 2.0, rect.top() + 8.0, col_w - 4.0, 14.0), Qt.AlignmentFlag.AlignCenter, lbl_txt)

        f_v, _, v_fit = _fit_text_font(cell.value, lambda px: mono_font(px, bold=True, letter_spacing=0.2), 16, 11, col_w - 6.0)
        p.setFont(f_v)
        p.setPen(school.accent_hi if cell.highlighted else QColor("#FAF7F0"))
        p.drawText(QRectF(cx + 2.0, rect.top() + 23.0, col_w - 4.0, rect.height() - 28.0), Qt.AlignmentFlag.AlignCenter, v_fit)
    p.restore()


def _draw_combat_and_kpis(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    school: _CollectorSchool,
    *,
    striped_bar: bool = False,
) -> None:
    combat = prepare_combat_summary(data)
    acc = _school_accent(school, data)
    p.save()

    # Damage / headline row
    p.setFont(sans_font(11, bold=True))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(rect.left(), rect.top(), 110.0, 26.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, combat.headline_label)

    p.setFont(mono_font(25, bold=True, letter_spacing=-0.4))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(rect.left() + 82.0, rect.top() + 1.0, 180.0, 28.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, combat.headline_val)

    p.setFont(sans_font(13, bold=True))
    p.setPen(acc)
    p.drawText(QRectF(rect.right() - 160.0, rect.top() + 2.0, 160.0, 24.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, combat.right_tag)

    # Progress bar
    bar_r = QRectF(rect.left(), rect.top() + 31.0, rect.width(), 8.0)
    p.fillRect(bar_r, school.track_bg)
    fill_w = max(8.0, min(bar_r.width(), bar_r.width() * combat.fill_ratio))
    fill_r = QRectF(bar_r.left(), bar_r.top(), fill_w, bar_r.height())
    p.save()
    p.setClipRect(fill_r)
    if striped_bar:
        p.fillRect(fill_r, acc)
        p.setPen(QPen(school.grad_end, 4.0))
        step = 10.0
        x = fill_r.left() - fill_r.height()
        while x < fill_r.right() + fill_r.height():
            p.drawLine(QPointF(x, fill_r.bottom()), QPointF(x + fill_r.height(), fill_r.top()))
            x += step
    else:
        g = QLinearGradient(fill_r.left(), 0.0, bar_r.right(), 0.0)
        if school.key == "g":
            g.setColorAt(0.0, QColor("#38BDF8"))
            g.setColorAt(0.52, QColor("#A855F7"))
            g.setColorAt(1.0, QColor("#EC4899"))
        else:
            g.setColorAt(0.0, acc)
            g.setColorAt(1.0, school.grad_end)
        p.fillRect(fill_r, QBrush(g))
    p.restore()
    p.fillRect(QRectF(fill_r.right() - 2.0, fill_r.top(), 2.0, fill_r.height()), school.ink_dark)
    p.setPen(QPen(school.ink_dark, 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(bar_r)

    # 4 KPI columns
    top_line_y = rect.top() + 47.0
    p.fillRect(QRectF(rect.left(), top_line_y, rect.width(), 1.5), school.ink_dark)
    kpi_y = top_line_y + 8.0
    kpi_h = max(30.0, rect.bottom() - kpi_y)
    col_w = rect.width() / 4.0
    for idx, (lbl, val, role) in enumerate(combat.cells):
        kx = rect.left() + idx * col_w
        if idx > 0:
            p.fillRect(QRectF(kx, kpi_y + 2.0, 1.0, kpi_h - 4.0), _rgba(school.ink_dark, 0.22))
        tx = kx + (10.0 if idx > 0 else 0.0)
        p.setFont(sans_font(10, bold=True))
        p.setPen(school.ink_muted)
        p.drawText(QRectF(tx, kpi_y, col_w - 12.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, lbl)

        v_col = school.assist_col if role == "cyan" else (acc if role == "gold" else school.ink_dark)
        p.setFont(mono_font(15, bold=True))
        p.setPen(v_col)
        p.drawText(QRectF(tx, kpi_y + 14.0, col_w - 12.0, max(16.0, kpi_h - 14.0)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, val)
    p.restore()


def _draw_colophon(
    p: QPainter,
    x: float,
    y: float,
    w: float,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    school: _CollectorSchool,
    edition_label: str,
) -> None:
    p.save()
    p.fillRect(QRectF(x, y, w, 1.0), _rgba(school.ink_dark, 0.28))
    pid = vis.effective_player_name(data.player_name)
    patch = (data.dataset_patch or "26.24").strip()
    left_txt = f"{pid}  ·  HEXHELPER {patch} DATA ENGINE" if pid else f"HEXHELPER  ·  {patch} DATA ENGINE"
    p.setFont(mono_font(9, bold=True, letter_spacing=1.1))
    p.setPen(school.ink_muted)
    p.drawText(QRectF(x, y + 6.0, w * 0.65, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, left_txt)
    p.drawText(QRectF(x + w * 0.55, y + 6.0, w * 0.45, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, edition_label)
    p.restore()


def _draw_barcode(p: QPainter, rect: QRectF, fg: QColor, accent: QColor) -> None:
    bars = (4, 3, 2, 3, 6, 3, 3, 3, 1, 3, 5, 4, 2, 3, 4, 3, 2, 3, 7, 4, 3, 3, 2, 4, 5, 4, 1, 4, 6, 4, 2, 3, 4, 3, 3, 3, 6, 4, 2, 4, 5, 4, 2, 3, 4)
    total_units = sum(bars)
    unit_w = rect.width() / max(1, total_units)
    cx = rect.left()
    p.save()
    for i, b in enumerate(bars):
        bw = b * unit_w
        if i % 2 == 0:
            col = accent if i in (10, 24, 38) else fg
            p.fillRect(QRectF(cx, rect.top(), bw, rect.height()), col)
        cx += bw
    p.restore()


# ---------------------------------------------------------------------------
# Style C: 高定画册 (c01_artbook_spread / c02_artbook_cover)
# ---------------------------------------------------------------------------


def _draw_hero_bridge_panel(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    vis: RecapVisibilityOptions,
    school: _CollectorSchool,
    *,
    dark_hero: bool = True,
    grade_bg: QColor | None = None,
    grade_badge_bg: QColor | None = None,
    grade_badge_fg: QColor | None = None,
    grade_w: float = 196.0,
) -> None:
    acc = _school_accent(school, data)
    hero_w = rect.width() - grade_w
    hero_r = QRectF(rect.left(), rect.top(), hero_w, rect.height())
    grade_r = QRectF(hero_r.right(), rect.top(), grade_w, rect.height())

    p.save()
    p.fillRect(rect.translated(6.0, 6.0), _rgba(school.ink_dark, 0.22))
    p.fillRect(hero_r, school.ink_dark if dark_hero else QColor("#FAF9FC"))
    p.setPen(QPen(school.ink_dark, 2.0))
    p.drawRect(hero_r.adjusted(1.0, 1.0, -1.0, -1.0))

    skin = visible_skin_name(data) if vis.show_skin_name else ""
    _, wm = hero_code_and_watermark(data)
    skin_line = f"{wm} // {skin}" if skin else (wm or "COLLECTOR ARCHIVE")
    p.setFont(mono_font(10, bold=True, letter_spacing=1.4))
    p.setPen(school.accent_hi if dark_hero else acc)
    p.drawText(QRectF(hero_r.left() + 16.0, hero_r.top() + 9.0, hero_w - 28.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, skin_line)

    h_name = hero_display_name(data)
    f_hn, _, hn_fit = _fit_text_font(h_name, lambda px: cjk_serif_font(px, bold=True), 38, 22, hero_w - 30.0)
    p.setFont(f_hn)
    p.setPen(QColor("#FAF7F0") if dark_hero else school.ink_dark)
    p.drawText(QRectF(hero_r.left() + 16.0, hero_r.top() + 26.0, hero_w - 30.0, 44.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hn_fit)

    sub = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    if not sub:
        sub = visible_skin_name(data) or "海克斯大乱斗 · 高定战报"
    prefix = "★ 成型 · " if data.combo_completed and vis.show_combo_tag and data.combo_title else "◈ "
    f_sub, _, sub_fit = _fit_text_font(f"{prefix}{sub}", lambda px: sans_font(px, bold=True), 11, 9, hero_w - 30.0)
    p.setFont(f_sub)
    p.setPen(QColor("#D8D3CA") if dark_hero else QColor("#362E4A"))
    p.drawText(QRectF(hero_r.left() + 16.0, hero_r.bottom() - 22.0, hero_w - 30.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_fit)
    p.restore()

    _draw_grade_box(
        p,
        grade_r,
        data,
        vis,
        school,
        fill_bg=grade_bg or acc,
        badge_bg=grade_badge_bg or school.ink_dark,
        badge_fg=grade_badge_fg or school.paper,
        border_col=school.ink_dark,
        left_seam_col=school.paper if dark_hero else None,
    )


def _draw_masthead(p: QPainter, x: float, y: float, w: float, data: MatchRecapData, vis: RecapVisibilityOptions, school: _CollectorSchool, right_tag: str) -> None:
    acc = _school_accent(school, data)
    p.save()
    p.setFont(mono_font(10, bold=True, letter_spacing=1.2))
    p.setPen(acc if vis.show_result else school.ink_muted)
    left_m = _draw_result_tag(data) if vis.show_result else "HEXHELPER // COLLECTOR ARCHIVE"
    p.drawText(QRectF(x, y, w * 0.62, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, left_m)

    patch = (data.dataset_patch or "26.24").strip()
    rm = f"PATCH {patch} · COLLECTOR ARCHIVE" if vis.show_match_meta else "COLLECTOR ARCHIVE"
    p.setPen(school.ink_muted)
    p.drawText(QRectF(x + w * 0.50, y, w * 0.50, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, rm)
    p.fillRect(QRectF(x, y + 20.0, w, 2.0), school.ink_dark)

    _, wm = hero_code_and_watermark(data)
    p.setFont(latin_font(27, bold=True, letter_spacing=4.2))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(x, y + 26.0, w * 0.65, 32.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, wm)

    p.setFont(mono_font(11, bold=True, letter_spacing=1.3))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(x + w * 0.45, y + 28.0, w * 0.55, 28.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_tag)
    p.restore()


def render_c01_artbook_spread(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 1160.0, 640.0
    school = _SCHOOLS["c"]
    _draw_backdrop(p, lw, lh, school)
    _, _, grade = resolve_rating(data)
    _draw_masthead(p, 32.0, 18.0, 1096.0, data, vis, school, f"ARTBOOK EDITION // {grade or 'ARAM'}")

    port_r = QRectF(0.0, 84.0, 478.0, 436.0)
    _draw_hero_artwork(p, port_r, data, school, oversample, bottom_scrim_h=92.0)
    p.setPen(QPen(school.ink_dark, 2.0))
    p.drawRect(QRectF(-2.0, port_r.top(), port_r.width() + 2.0, port_r.height()))

    _draw_hero_bridge_panel(p, QRectF(32.0, 472.0, 492.0, 94.0), data, vis, school, dark_hero=True, grade_w=196.0)

    _draw_colophon(p, 32.0, 592.0, 446.0, data, vis, school, "ISSUE NO.01 // COLLECTOR")

    # Right column (x: 552..1128, w=576)
    rx, rw = 552.0, 576.0
    _draw_kda_block(p, QRectF(rx, 84.0, rw, 58.0), data, school, bot_border=True)
    _draw_augment_grid(p, QRectF(rx, 152.0, rw, 126.0), data, school)
    _draw_item_grid_3x2(p, QRectF(rx, 288.0, rw, 136.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(rx, 434.0, rw, 54.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(rx, 498.0, rw, 118.0), data, school, striped_bar=True)


def render_c02_artbook_cover(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 675.0, 1200.0
    school = _SCHOOLS["c"]
    _draw_backdrop(p, lw, lh, school)
    _, _, grade = resolve_rating(data)
    _draw_masthead(p, 32.0, 26.0, 611.0, data, vis, school, f"COVEN ARCHIVE // {grade or 'ARAM'}")

    port_r = QRectF(0.0, 108.0, lw, 446.0)
    _draw_hero_artwork(p, port_r, data, school, oversample, focal_mode="tall", bottom_scrim_h=92.0)
    p.fillRect(QRectF(0.0, port_r.top(), lw, 2.0), school.ink_dark)
    p.fillRect(QRectF(0.0, port_r.bottom() - 2.0, lw, 2.0), school.ink_dark)

    _draw_hero_bridge_panel(p, QRectF(32.0, 506.0, 611.0, 96.0), data, vis, school, dark_hero=True, grade_w=204.0)

    bx, bw = 32.0, 611.0
    _draw_kda_block(p, QRectF(bx, 618.0, bw, 62.0), data, school, bot_border=True)
    _draw_augment_grid(p, QRectF(bx, 692.0, bw, 130.0), data, school)
    _draw_item_grid_3x2(p, QRectF(bx, 834.0, bw, 146.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(bx, 992.0, bw, 58.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(bx, 1062.0, bw, 94.0), data, school, striped_bar=True)
    _draw_colophon(p, bx, 1164.0, bw, data, vis, school, "COVER EDITION // NO.05")


# ---------------------------------------------------------------------------
# Style F: 美术馆藏三段票根 (f01_museum_ticket / f02_museum_ticket_v)
# ---------------------------------------------------------------------------


def _draw_dashed_line_and_notches(
    p: QPainter,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    school: _CollectorSchool,
    *,
    vertical: bool,
) -> None:
    p.save()
    pen = QPen(_rgba(school.ink_dark, 0.36), 2.0, Qt.PenStyle.DashLine)
    pen.setDashPattern([5.0, 4.0])
    p.setPen(pen)
    p.drawLine(QPointF(x0, y0), QPointF(x1, y1))

    p.setBrush(QColor("#E5E2EE"))
    p.setPen(QPen(school.ink_dark, 1.5))
    r = 8.0
    if vertical:
        p.drawEllipse(QPointF(x0, y0 - 12.0), r, r)
        p.drawEllipse(QPointF(x0, y1 + 12.0), r, r)
    else:
        p.drawEllipse(QPointF(0.0, y0), r, r)
        p.drawEllipse(QPointF(675.0, y0), r, r)
    p.restore()


def render_f01_museum_ticket(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 1160.0, 640.0
    school = _SCHOOLS["f"]
    _draw_backdrop(p, lw, lh, school)
    acc = _school_accent(school, data)

    # Left Ticket Stub (x: 28..216, y: 28..612)
    stub_r = QRectF(28.0, 28.0, 188.0, 584.0)
    p.fillRect(stub_r, school.ink_dark)
    _draw_grade_box(
        p,
        QRectF(28.0, 28.0, 188.0, 94.0),
        data,
        vis,
        school,
        fill_bg=acc,
        badge_bg=school.ink_dark,
        badge_fg=QColor("#FFFFFF"),
        border_col=school.ink_dark,
    )
    p.fillRect(QRectF(28.0, 120.0, 188.0, 2.0), school.paper)

    # KDA & 4 KV inside stub
    parsed = parse_kda(data.kda)
    k_str, d_str, a_str, ratio_str = parsed if parsed else ("--", "--", "--", "--")
    p.setFont(mono_font(9.5, bold=True, letter_spacing=1.5))
    p.setPen(QColor("#9E96B2"))
    p.drawText(QRectF(44.0, 140.0, 156.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "K / D / A")

    df = sport_display_font(34, weight=QFont.Weight.Bold, italic=False, letter_spacing=-0.6)
    fm = QFontMetricsF(df)
    cx = 44.0
    p.setFont(df)
    for txt, col in ((k_str, QColor("#FFFFFF")), ("/", QColor("#524A68")), (d_str, QColor("#DF6B9B")), ("/", QColor("#524A68")), (a_str, school.accent_hi)):
        tw = fm.horizontalAdvance(txt) + 2.0
        p.setPen(col)
        p.drawText(QRectF(cx, 158.0, tw + 4.0, 38.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
        cx += tw + 1.0

    p.fillRect(QRectF(44.0, 210.0, 156.0, 1.0), QColor(245, 244, 248, 42))
    res_lbl = "VICTORY" if data.won == 1 else ("DEFEAT" if data.won == 0 else "ARAM")
    dur_lbl = (format_duration(data.duration_s) or "--") if vis.show_match_meta else "CLASSIC"
    kv_rows = [
        ("KDA 评分", ratio_str.replace(" KDA", "")),
        ("团队人头", ((data.team_kills or "--").strip() or "--") if vis.show_match_meta else "ARAM"),
        ("对局时长", dur_lbl),
        ("对局结果", res_lbl if vis.show_result else "已归档"),
    ]
    ky = 224.0
    for kk, kv in kv_rows:
        p.setFont(sans_font(10, bold=False))
        p.setPen(QColor("#9E96B2"))
        p.drawText(QRectF(44.0, ky, 72.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, kk)
        p.setFont(mono_font(13, bold=True))
        p.setPen(school.accent_hi if kk == "对局结果" else QColor("#FFFFFF"))
        p.drawText(QRectF(108.0, ky, 92.0, 22.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, kv)
        ky += 30.0

    # Stub bottom barcode & ticket number
    p.fillRect(QRectF(44.0, 526.0, 156.0, 1.0), QColor(245, 244, 248, 42))
    _draw_barcode(p, QRectF(44.0, 540.0, 156.0, 28.0), school.paper, school.accent_hi)
    p.setFont(mono_font(9, bold=True, letter_spacing=1.2))
    p.setPen(QColor("#9E96B2"))
    file_tag, _ = hero_code_and_watermark(data)
    serial = f"NO.{file_tag.replace('FILE // ', '')}"
    p.drawText(QRectF(44.0, 578.0, 70.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "TICKET")
    p.drawText(QRectF(96.0, 578.0, 104.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, serial)

    _draw_dashed_line_and_notches(p, 226.0, 36.0, 226.0, 604.0, school, vertical=True)

    # Center Full-Bleed Pillar (x: 236..598, y: 0..640)
    pil_r = QRectF(236.0, 0.0, 362.0, 640.0)
    _draw_hero_artwork(p, pil_r, data, school, oversample, focal_mode="tall", bottom_scrim_h=170.0)
    p.fillRect(QRectF(pil_r.left(), 0.0, 2.0, lh), school.ink_dark)
    p.fillRect(QRectF(pil_r.right() - 2.0, 0.0, 2.0, lh), school.ink_dark)

    placard_r = QRectF(252.0, 488.0, 330.0, 128.0)
    p.fillRect(placard_r.translated(5.0, 5.0), school.ink_dark)
    p.fillRect(placard_r, QColor(245, 244, 248, 245))
    p.setPen(QPen(school.ink_dark, 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(placard_r)

    skin = visible_skin_name(data) if vis.show_skin_name else ""
    _, wm = hero_code_and_watermark(data)
    p.setFont(mono_font(9.5, bold=True, letter_spacing=1.3))
    p.setPen(acc)
    p.drawText(QRectF(placard_r.left() + 14.0, placard_r.top() + 11.0, placard_r.width() - 28.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{wm} // {skin}" if skin else wm)

    h_name = hero_display_name(data)
    f_hn, _, hn_fit = _fit_text_font(h_name, lambda px: cjk_serif_font(px, bold=True), 38, 22, placard_r.width() - 28.0)
    p.setFont(f_hn)
    p.setPen(school.ink_dark)
    p.drawText(QRectF(placard_r.left() + 14.0, placard_r.top() + 28.0, placard_r.width() - 28.0, 48.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hn_fit)

    p.fillRect(QRectF(placard_r.left() + 14.0, placard_r.bottom() - 33.0, placard_r.width() - 28.0, 1.0), _rgba(school.ink_dark, 0.24))
    sub = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    if not sub:
        sub = "海克斯大乱斗 · 典藏展签"
    p.setFont(sans_font(11, bold=True))
    p.setPen(QColor("#362E4A"))
    p.drawText(QRectF(placard_r.left() + 14.0, placard_r.bottom() - 28.0, placard_r.width() - 28.0, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"★ {sub}")

    # Right Exhibition Spec Column (x: 628..1132, w=504)
    rx, rw = 628.0, 504.0
    patch = (data.dataset_patch or "26.24").strip()
    p.setFont(mono_font(10, bold=True, letter_spacing=1.3))
    p.setPen(acc)
    rec_kicker = f"EXHIBITION RECORD // {patch}" if vis.show_match_meta else "EXHIBITION RECORD"
    p.drawText(QRectF(rx, 28.0, rw * 0.6, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, rec_kicker)
    p.setFont(latin_font(22, bold=True, letter_spacing=1.8))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(rx, 46.0, rw * 0.65, 26.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "HEXHELPER ARCHIVE")
    pid = vis.effective_player_name(data.player_name)
    meta_r1 = ("首棱彩局 · " + (format_duration(data.duration_s) or "--")) if vis.show_match_meta else "COLLECTOR WING"
    r1 = pid or meta_r1
    p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
    p.setPen(school.ink_muted)
    p.drawText(QRectF(rx + rw * 0.55, 30.0, rw * 0.45, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, r1)
    p.drawText(QRectF(rx + rw * 0.55, 50.0, rw * 0.45, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"WING // {file_tag.replace('FILE // ', '')}")
    p.fillRect(QRectF(rx, 80.0, rw, 2.0), school.ink_dark)

    _draw_augment_grid(p, QRectF(rx, 94.0, rw, 128.0), data, school)
    _draw_item_grid_3x2(p, QRectF(rx, 236.0, rw, 138.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(rx, 388.0, rw, 56.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(rx, 460.0, rw, 120.0), data, school)
    _draw_colophon(p, rx, 592.0, rw, data, vis, school, "MUSEUM TICKET // F01")


def render_f02_museum_ticket_v(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 675.0, 1200.0
    school = _SCHOOLS["f"]
    _draw_backdrop(p, lw, lh, school)
    acc = _school_accent(school, data)
    patch = (data.dataset_patch or "26.24").strip()
    file_tag, _ = hero_code_and_watermark(data)

    # Header (x: 32..643, y: 24..92)
    p.setFont(mono_font(10, bold=True, letter_spacing=1.4))
    p.setPen(acc)
    rec_kicker = f"EXHIBITION RECORD // {patch}" if vis.show_match_meta else "EXHIBITION RECORD"
    p.drawText(QRectF(32.0, 24.0, 340.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, rec_kicker)
    p.setFont(latin_font(26, bold=True, letter_spacing=2.2))
    p.setPen(school.ink_dark)
    p.drawText(QRectF(32.0, 42.0, 380.0, 32.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "HEXHELPER ARCHIVE")
    p.setFont(mono_font(10.5, bold=True, letter_spacing=1.0))
    p.setPen(school.ink_muted)
    top_r = vis.effective_player_name(data.player_name) or ((_draw_result_tag(data) if vis.show_result else "COLLECTOR") if vis.show_match_meta else "ARCHIVE")
    p.drawText(QRectF(390.0, 28.0, 253.0, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, top_r)
    p.drawText(QRectF(390.0, 50.0, 253.0, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"WING // {file_tag.replace('FILE // ', '')}")
    p.fillRect(QRectF(32.0, 82.0, 611.0, 2.0), school.ink_dark)

    port_r = QRectF(0.0, 102.0, lw, 392.0)
    _draw_hero_artwork(p, port_r, data, school, oversample, focal_mode="tall", bottom_scrim_h=86.0)
    p.fillRect(QRectF(0.0, port_r.top(), lw, 2.0), school.ink_dark)
    p.fillRect(QRectF(0.0, port_r.bottom() - 2.0, lw, 2.0), school.ink_dark)

    _draw_hero_bridge_panel(
        p,
        QRectF(32.0, 452.0, 611.0, 94.0),
        data,
        vis,
        school,
        dark_hero=False,
        grade_bg=acc,
        grade_badge_bg=school.ink_dark,
        grade_badge_fg=QColor("#FFFFFF"),
        grade_w=204.0,
    )

    bx, bw = 32.0, 611.0
    _draw_kda_block(p, QRectF(bx, 562.0, bw, 58.0), data, school, bot_border=True)
    _draw_augment_grid(p, QRectF(bx, 632.0, bw, 124.0), data, school)
    _draw_item_grid_3x2(p, QRectF(bx, 766.0, bw, 134.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(bx, 910.0, bw, 52.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(bx, 972.0, bw, 68.0 if False else 84.0), data, school)

    # Horizontal Tear Line & Bottom Entity Ticket Stub (y: 1084..1178)
    _draw_dashed_line_and_notches(p, 32.0, 1072.0, 643.0, 1072.0, school, vertical=False)
    bstub = QRectF(32.0, 1088.0, 611.0, 88.0)
    p.fillRect(bstub, school.ink_dark)
    badge_r = QRectF(52.0, 1104.0, 74.0, 20.0)
    p.fillRect(badge_r, acc if vis.show_result else QColor("#362E4A"))
    p.setFont(mono_font(10, bold=True, letter_spacing=1.2))
    p.setPen(QColor("#FFFFFF"))
    res_stub = ("VICTORY" if data.won == 1 else ("DEFEAT" if data.won == 0 else "ARAM")) if vis.show_result else "ARCHIVE"
    p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, res_stub)
    p.setPen(school.accent_hi)
    stub_meta = (_draw_result_tag(data, include_patch=True) if vis.show_result else f"PATCH {patch}") if vis.show_match_meta else "COLLECTOR RECORD"
    p.drawText(QRectF(136.0, 1104.0, 200.0, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, stub_meta)
    p.setFont(latin_font(15, bold=True, letter_spacing=1.2))
    p.setPen(QColor("#FFFFFF"))
    p.drawText(QRectF(52.0, 1128.0, 290.0, 22.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "HEXHELPER COLLECTOR STUB")
    p.setFont(mono_font(9, bold=False, letter_spacing=1.0))
    p.setPen(QColor("#9E96B2"))
    p.drawText(QRectF(52.0, 1150.0, 290.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{vis.effective_player_name(data.player_name) or 'ADMIT ONE'} // {file_tag}")

    _draw_barcode(p, QRectF(380.0, 1102.0, 242.0, 36.0), school.paper, school.accent_hi)
    p.setFont(mono_font(9, bold=True, letter_spacing=1.2))
    p.setPen(school.accent_hi)
    p.drawText(QRectF(380.0, 1146.0, 110.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "ADMIT // ONE")
    p.drawText(QRectF(490.0, 1146.0, 132.0, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"NO.{file_tag.replace('FILE // ', '')}")


# ---------------------------------------------------------------------------
# Style G: 白框极光唱片封套 (g01_aurora_sleeve / g02_aurora_sleeve_v)
# ---------------------------------------------------------------------------


def _draw_sleeve_artwork_block(p: QPainter, rect: QRectF, data: MatchRecapData, vis: RecapVisibilityOptions, school: _CollectorSchool, oversample: float, *, focal_mode: str = "center") -> None:
    _draw_hero_artwork(p, rect, data, school, oversample, focal_mode=focal_mode, bottom_scrim_h=200.0)
    p.setPen(QPen(school.ink_dark, 2.0))
    p.drawRect(rect)

    # Top left vinyl side pill
    skin = visible_skin_name(data) if vis.show_skin_name else ""
    pill_txt = f"SIDE A // {skin}" if skin else f"SIDE A // {hero_code_and_watermark(data)[1]}"
    pf, pm, pill_fit = _fit_text_font(pill_txt, lambda px: mono_font(px, bold=True, letter_spacing=1.1), 10, 8, rect.width() - 48.0)
    pw = pm.horizontalAdvance(pill_fit) + 20.0
    pr = QRectF(rect.left() + 16.0, rect.top() + 16.0, pw, 22.0)
    p.fillRect(pr, QColor(242, 244, 248, 236))
    p.setPen(QPen(school.ink_dark, 1.5))
    p.drawRect(pr)
    p.setFont(pf)
    p.setPen(school.ink_dark)
    p.drawText(pr, Qt.AlignmentFlag.AlignCenter, pill_fit)

    # Bottom hero identity + aurora bordered combo badge
    sub = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    if not sub:
        sub = visible_skin_name(data) or "海克斯大乱斗唱片封套"
    badge_txt = f"★ {sub}"
    h_name = hero_display_name(data)
    f_hn, _, hn_fit = _fit_text_font(h_name, lambda px: sans_font(px, bold=True), 52 if rect.height() > 500 else 48, 28, rect.width() - 44.0)
    p.setFont(f_hn)
    p.setPen(QColor(0, 0, 0, 210))
    p.drawText(QRectF(rect.left() + 20.0, rect.bottom() - 108.0, rect.width() - 40.0, 60.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, hn_fit)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(QRectF(rect.left() + 20.0, rect.bottom() - 110.0, rect.width() - 40.0, 60.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, hn_fit)

    bf, bfm, bfit = _fit_text_font(badge_txt, lambda px: sans_font(px, bold=True), 12, 9, rect.width() - 48.0)
    bw = bfm.horizontalAdvance(bfit) + 26.0
    br = QRectF(rect.left() + 20.0, rect.bottom() - 44.0, bw, 28.0)
    _draw_aurora_ribbon(p, br.left(), br.top(), br.width(), br.height(), won=data.won)
    p.fillRect(br.adjusted(2.0, 2.0, -2.0, -2.0), school.ink_dark)
    p.setFont(bf)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(br, Qt.AlignmentFlag.AlignCenter, bfit)


def render_g01_aurora_sleeve(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 1160.0, 640.0
    school = _SCHOOLS["g"]
    _draw_backdrop(p, lw, lh, school)
    _draw_aurora_ribbon(p, 0.0, 12.0, lw, 6.0, won=data.won)

    _draw_sleeve_artwork_block(p, QRectF(24.0, 28.0, 492.0, 584.0), data, vis, school, oversample)

    rx, rw = 544.0, 592.0
    kda_w = rw - 204.0 - 16.0
    p.setFont(mono_font(9.5, bold=True, letter_spacing=1.1))
    p.setPen(school.accent_win if vis.show_result else school.ink_muted)
    p.drawText(QRectF(rx, 32.0, kda_w * 0.72, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, _draw_result_tag(data) if vis.show_result else "SLEEVE RECORD")
    p.setPen(school.ink_muted)
    lp_tag = f"LP // {(data.dataset_patch or '26.24').strip()}" if vis.show_match_meta else "LP // ARCHIVE"
    p.drawText(QRectF(rx + kda_w * 0.6, 32.0, kda_w * 0.4, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lp_tag)
    _draw_kda_block(p, QRectF(rx, 28.0, kda_w, 88.0), data, school, top_border=True, bot_border=True)

    _draw_grade_box(
        p,
        QRectF(rx + kda_w + 16.0, 28.0, 204.0, 88.0),
        data,
        vis,
        school,
        fill_bg=school.ink_dark,
        badge_bg=school.accent_win,
        badge_fg=QColor("#FFFFFF"),
        aurora_frame=True,
        shadow_col=_rgba(school.accent_win, 0.18),
    )

    _draw_augment_grid(p, QRectF(rx, 130.0, rw, 128.0), data, school, track_mode=True)
    _draw_item_grid_3x2(p, QRectF(rx, 270.0, rw, 138.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(rx, 420.0, rw, 56.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(rx, 488.0, rw, 98.0), data, school)
    _draw_colophon(p, rx, 594.0, rw, data, vis, school, "AURORA SLEEVE // SIDE A")


def render_g02_aurora_sleeve_v(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 675.0, 1200.0
    school = _SCHOOLS["g"]
    _draw_backdrop(p, lw, lh, school)
    _draw_aurora_ribbon(p, 0.0, 14.0, lw, 6.0, won=data.won)

    bx, bw = 28.0, 619.0
    kda_w = bw - 204.0 - 16.0
    p.setFont(mono_font(9.5, bold=True, letter_spacing=1.1))
    p.setPen(school.accent_win if vis.show_result else school.ink_muted)
    p.drawText(QRectF(bx, 38.0, kda_w * 0.72, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, _draw_result_tag(data) if vis.show_result else "SLEEVE RECORD")
    p.setPen(school.ink_muted)
    lp_tag_v = f"LP // {(data.dataset_patch or '26.24').strip()}" if vis.show_match_meta else "LP // ARCHIVE"
    p.drawText(QRectF(bx + kda_w * 0.6, 38.0, kda_w * 0.4, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lp_tag_v)
    _draw_kda_block(p, QRectF(bx, 34.0, kda_w, 88.0), data, school, top_border=True, bot_border=True)

    _draw_grade_box(
        p,
        QRectF(bx + kda_w + 16.0, 34.0, 204.0, 88.0),
        data,
        vis,
        school,
        fill_bg=school.ink_dark,
        badge_bg=school.accent_win,
        badge_fg=QColor("#FFFFFF"),
        aurora_frame=True,
        shadow_col=_rgba(school.accent_win, 0.18),
    )

    _draw_sleeve_artwork_block(p, QRectF(bx, 138.0, bw, 424.0), data, vis, school, oversample, focal_mode="tall")

    _draw_augment_grid(p, QRectF(bx, 582.0, bw, 132.0), data, school, track_mode=True)
    _draw_item_grid_3x2(p, QRectF(bx, 728.0, bw, 148.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(bx, 892.0, bw, 58.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(bx, 966.0, bw, 184.0), data, school)
    _draw_colophon(p, bx, 1162.0, bw, data, vis, school, "AURORA COVER // LP EDITION")


# ---------------------------------------------------------------------------
# Style A: 潮刊纸墨破框 (a01_editorial_stamp / a02_editorial_stamp_v)
# ---------------------------------------------------------------------------


def _draw_bg_watermark(p: QPainter, rect: QRectF, txt: str, school: _CollectorSchool) -> None:
    p.save()
    p.setFont(sport_display_font(220, weight=QFont.Weight.Black, italic=False, letter_spacing=-6.0))
    p.setPen(_rgba(school.ink_dark, 0.045))
    p.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, txt)
    p.restore()


def render_a01_editorial_stamp(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 1160.0, 640.0
    school = _SCHOOLS["a"]
    _draw_backdrop(p, lw, lh, school)
    acc = _school_accent(school, data)
    _, _, grade = resolve_rating(data)
    _draw_bg_watermark(p, QRectF(560.0, -40.0, 620.0, 260.0), grade or "HEX", school)

    # Left Full-Bleed Art Column (x: 0..468)
    art_r = QRectF(0.0, 0.0, 468.0, 640.0)
    _draw_hero_artwork(p, art_r, data, school, oversample, bottom_scrim_h=240.0)
    p.fillRect(QRectF(465.0, 0.0, 3.0, 640.0), school.ink_dark)

    # Vertical spine text + top status pill
    patch = (data.dataset_patch or "26.24").strip()
    p.save()
    p.translate(22.0, 230.0)
    p.rotate(-90.0)
    p.setFont(mono_font(9.5, bold=True, letter_spacing=1.6))
    p.setPen(QColor(250, 247, 240, 200))
    p.drawText(QRectF(0.0, -10.0, 210.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"HEXHELPER ARCHIVE // {patch}")
    p.restore()

    tag_r = QRectF(44.0, 24.0, 250.0, 24.0)
    p.fillRect(tag_r, QColor(13, 13, 16, 218))
    p.setPen(QPen(QColor(250, 247, 240, 68), 1.0))
    p.drawRect(tag_r)
    p.fillRect(QRectF(tag_r.left() + 10.0, tag_r.center().y() - 3.0, 6.0, 6.0), acc)
    p.setFont(mono_font(10, bold=True, letter_spacing=1.1))
    p.setPen(QColor("#FAF7F0"))
    p.drawText(tag_r.adjusted(22.0, 0.0, -8.0, 0.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, _draw_result_tag(data) if vis.show_result else "EDITORIAL RECORD")

    # Left bottom hero overlay
    skin = visible_skin_name(data) if vis.show_skin_name else ""
    _, wm = hero_code_and_watermark(data)
    skin_txt = f"{wm} // {skin}" if skin else wm
    sf, sfm, sfit = _fit_text_font(skin_txt, lambda px: mono_font(px, bold=True, letter_spacing=1.2), 11, 8, 400.0)
    sr = QRectF(28.0, 496.0, sfm.horizontalAdvance(sfit) + 20.0, 22.0)
    p.fillRect(sr, acc)
    p.setFont(sf)
    p.setPen(QColor("#FAF7F0"))
    p.drawText(sr, Qt.AlignmentFlag.AlignCenter, sfit)

    f_hn, _, hn_fit = _fit_text_font(hero_display_name(data), lambda px: cjk_serif_font(px, bold=True), 62, 32, 412.0)
    p.setFont(f_hn)
    p.setPen(QColor(0, 0, 0, 195))
    p.drawText(QRectF(28.0, 524.0, 416.0, 64.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hn_fit)
    p.setPen(QColor("#FAF7F0"))
    p.drawText(QRectF(28.0, 522.0, 416.0, 64.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hn_fit)

    p.fillRect(QRectF(28.0, 592.0, 416.0, 1.0), QColor(250, 247, 240, 72))
    sub = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    p.setFont(sans_font(12, bold=True))
    p.setPen(QColor("#EFECE6"))
    p.drawText(QRectF(28.0, 598.0, 416.0, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"★ {sub}" if sub else f"ISSUE // {patch}")

    # Breakout Vermilion Grade Stamp crossing x=468 seam! (left: 450, w: 176, top: 32, h: 92)
    _draw_grade_box(
        p,
        QRectF(450.0, 32.0, 176.0, 92.0),
        data,
        vis,
        school,
        fill_bg=acc,
        badge_bg=school.ink_dark,
        badge_fg=QColor("#FAF7F0"),
        border_col=school.ink_dark,
        shadow_col=school.ink_dark,
    )

    # KDA top-right band aligned flush with grade stamp top/bottom (top: 32, h: 92)
    p.setFont(mono_font(10, bold=True, letter_spacing=1.1))
    p.setPen(school.ink_muted)
    meta_a01 = f"ARAM MAYHEM · {format_duration(data.duration_s) or '--'}" if vis.show_match_meta else "ARAM MAYHEM"
    p.drawText(QRectF(644.0, 38.0, 260.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, meta_a01)
    p.setPen(school.ink_dark)
    p.drawText(QRectF(880.0, 38.0, 248.0, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"MATCH RECORD // {grade or 'ARAM'}")
    _draw_kda_block(p, QRectF(644.0, 32.0, 484.0, 92.0), data, school, top_border=True, bot_border=True)

    # Right Editorial Grid (x: 504..1128, w=624)
    rx, rw = 504.0, 624.0
    _draw_augment_grid(p, QRectF(rx, 144.0, rw, 128.0), data, school)
    _draw_item_grid_3x2(p, QRectF(rx, 282.0, rw, 138.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(rx, 430.0, rw, 54.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(rx, 494.0, rw, 94.0), data, school, striped_bar=True)
    _draw_colophon(p, rx, 594.0, rw, data, vis, school, "EDITORIAL PRINT // A01")


def render_a02_editorial_stamp_v(p: QPainter, data: MatchRecapData, vis: RecapVisibilityOptions, oversample: float = 2.0) -> None:
    lw, lh = 675.0, 1200.0
    school = _SCHOOLS["a"]
    _draw_backdrop(p, lw, lh, school)
    acc = _school_accent(school, data)
    _, _, grade = resolve_rating(data)
    _draw_bg_watermark(p, QRectF(260.0, 920.0, 440.0, 300.0), grade or "HEX", school)

    _draw_masthead(p, 32.0, 24.0, 611.0, data, vis, school, f"EDITORIAL COVER // {grade or 'ARAM'}")

    art_r = QRectF(0.0, 102.0, lw, 424.0)
    _draw_hero_artwork(p, art_r, data, school, oversample, focal_mode="tall", bottom_scrim_h=220.0)
    p.fillRect(QRectF(0.0, art_r.top(), lw, 3.0), school.ink_dark)
    p.fillRect(QRectF(0.0, art_r.bottom() - 3.0, lw, 3.0), school.ink_dark)

    skin = visible_skin_name(data) if vis.show_skin_name else ""
    _, wm = hero_code_and_watermark(data)
    skin_txt = f"{wm} // {skin}" if skin else wm
    sf, sfm, sfit = _fit_text_font(skin_txt, lambda px: mono_font(px, bold=True, letter_spacing=1.2), 10.5, 8, 360.0)
    sr = QRectF(32.0, 396.0, sfm.horizontalAdvance(sfit) + 20.0, 21.0)
    p.fillRect(sr, acc)
    p.setFont(sf)
    p.setPen(QColor("#FAF7F0"))
    p.drawText(sr, Qt.AlignmentFlag.AlignCenter, sfit)

    f_hn, _, hn_fit = _fit_text_font(hero_display_name(data), lambda px: cjk_serif_font(px, bold=True), 56, 28, 360.0)
    p.setFont(f_hn)
    p.setPen(QColor(0, 0, 0, 200))
    p.drawText(QRectF(32.0, 422.0, 370.0, 60.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hn_fit)
    p.setPen(QColor("#FAF7F0"))
    p.drawText(QRectF(32.0, 420.0, 370.0, 60.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hn_fit)

    sub = (data.combo_title or "").strip() if vis.show_combo_tag else ""
    if sub:
        p.setFont(sans_font(12, bold=True))
        p.setPen(QColor("#EFECE6"))
        p.drawText(QRectF(380.0, 444.0, 263.0, 26.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"★ {sub}")

    # Cross-Seam Dark KDA Banner + Vermilion Rating Stamp (x: 32..643, y: 492..584)
    kda_box = QRectF(32.0, 492.0, 411.0, 92.0)
    p.fillRect(kda_box.translated(5.0, 5.0), _rgba(school.ink_dark, 0.25))
    p.fillRect(kda_box, school.ink_dark)
    p.setFont(mono_font(9.5, bold=True, letter_spacing=1.3))
    p.setPen(QColor("#A29B90"))
    meta_a02 = f"ARAM MAYHEM · {format_duration(data.duration_s) or '--'}" if vis.show_match_meta else "ARAM MAYHEM"
    p.drawText(QRectF(50.0, 500.0, 210.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, meta_a02)
    p.setPen(school.accent_hi)
    p.drawText(QRectF(240.0, 500.0, 185.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"MATCH RECORD // {grade or 'ARAM'}")
    _draw_kda_block(p, kda_box.adjusted(0.0, 10.0, 0.0, -4.0), data, school, dark_bg=True, bot_border=False, pad_x=18.0)

    _draw_grade_box(
        p,
        QRectF(455.0, 492.0, 188.0, 92.0),
        data,
        vis,
        school,
        fill_bg=acc,
        badge_bg=school.ink_dark,
        badge_fg=QColor("#FAF7F0"),
        border_col=school.ink_dark,
        shadow_col=school.ink_dark,
    )

    bx, bw = 32.0, 611.0
    _draw_augment_grid(p, QRectF(bx, 606.0, bw, 134.0), data, school)
    _draw_item_grid_3x2(p, QRectF(bx, 756.0, bw, 148.0), data, school)
    if vis.show_stats:
        _draw_stats_ruler(p, QRectF(bx, 920.0, bw, 58.0), data, school)
    if vis.show_combat_data:
        _draw_combat_and_kpis(p, QRectF(bx, 994.0, bw, 158.0), data, school, striped_bar=True)
    _draw_colophon(p, bx, 1164.0, bw, data, vis, school, "ISSUE NO.05 // EDITORIAL COVER")


COLLECTOR_TEMPLATE_PAINTERS: dict[
    str,
    Callable[[QPainter, MatchRecapData, RecapVisibilityOptions, float], None],
] = {
    "c01_artbook_spread": render_c01_artbook_spread,
    "f01_museum_ticket": render_f01_museum_ticket,
    "g01_aurora_sleeve": render_g01_aurora_sleeve,
    "a01_editorial_stamp": render_a01_editorial_stamp,
    "c02_artbook_cover": render_c02_artbook_cover,
    "f02_museum_ticket_v": render_f02_museum_ticket_v,
    "g02_aurora_sleeve_v": render_g02_aurora_sleeve_v,
    "a02_editorial_stamp_v": render_a02_editorial_stamp_v,
}
