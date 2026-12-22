"""Offline LOL V16.23 Hextech 10-template match recap card renderer & supersampled clipboard export."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)

from hex_helper.config import (
    DEFAULT_RECAP_TEMPLATE as _CFG_DEFAULT_RECAP_TEMPLATE,
    RECAP_TEMPLATES as _CFG_RECAP_TEMPLATES,
    RecapVisibilityOptions,
)
from hex_helper.data.recap_models import (
    CombatSummarySpec,
    MatchRecapData,
    StatCellSpec,
    _grade_for_score,
    compute_match_rating,
    derive_kill_participation,
    format_cn_metric,
    format_duration,
    format_gold_k,
    format_stat_value,
    hero_code_and_watermark,
    hero_display_name,
    meta_parts,
    normalize_final_stats,
    normalize_rarity,
    parse_kda,
    prepare_combat_summary,
    prepare_stat_items,
    resolve_rating,
    visible_skin_name,
)
from hex_helper.ui.recap_palette import (
    _apply_rect_fade_mask,
    _blend_with_saturation,
    _chamfer_path,
    _cover_crop,
    _draw_crosshair,
    _draw_diamond,
    _estimate_subject_focal,
    _extract_skin_palette,
    _load_local_image,
    _load_preferred_center_art,
    _load_preferred_portrait_art,
    _resolve_skin_focal_point,
    _scale_fit_height_anchored,
    _trim_loading_card_border,
    cjk_heavy_font,
    ensure_recap_fonts_loaded,
    latin_font,
    mono_font,
    sans_font,
)
from hex_helper.ui.recap_templates_collector import (
    COLLECTOR_TEMPLATE_IDS,
    COLLECTOR_TEMPLATE_PAINTERS,
)
from hex_helper.ui.recap_templates_new import NEW_TEMPLATE_PAINTERS
from hex_helper.ui.theme import ASSETS_DIR

# Canonical logical default dimensions (preserved for default editorial_glass template)
CARD_DEFAULT_WIDTH = 760
CARD_DEFAULT_HEIGHT = 480

# Authentic LOL V16.23 Hextech Palette (strictly desktop Hextech)
_BG_DARK_START = "#040B14"
_BG_DARK_MID = "#081422"
_BG_DARK_END = "#030A13"
_GOLD_CREAM = "#F0E6D2"
_GOLD_PRIMARY = "#C8AA6E"
_GOLD_METAL = "#C89B3C"
_GOLD_BRONZE = "#785A28"
_GOLD_HAIRLINE = "#463714"
_CYAN_BRIGHT = "#5EEAD4"
_CYAN_PRIMARY = "#0AC8B9"
_CYAN_MID = "#0397AB"
_DEFEAT_CRIMSON = "#D96674"
_DEFEAT_CRIMSON_SOFT = "#F5B8C0"
_TEXT_MUTED = "#94A3B8"
_TEXT_FAINT = "#64748B"

_RARITY_PALETTE: dict[str, dict[str, str]] = {
    "prismatic": {
        "label": "棱彩",
        "accent": "#D946EF",
        "bright": "#F5D0FE",
    },
    "gold": {
        "label": "黄金",
        "accent": "#C8AA6E",
        "bright": "#F0E6D2",
    },
    "silver": {
        "label": "白银",
        "accent": "#94A3B8",
        "bright": "#E2E8F0",
    },
}

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

# Backward-compatible internal helper aliases (single-sourced from recap_models & recap_palette)
_ensure_card_fonts = ensure_recap_fonts_loaded
_sans_font = sans_font
_latin_font = latin_font
_mono_font = mono_font
_normalize_rarity = normalize_rarity
_format_duration = format_duration
_format_cn_metric = format_cn_metric
_format_gold_k = format_gold_k
_format_stat_value = format_stat_value
_parse_kda = parse_kda
_derive_kill_participation = derive_kill_participation
_resolve_rating = resolve_rating
_visible_skin_name = visible_skin_name
_hero_display_name = hero_display_name
_hero_code_and_watermark = hero_code_and_watermark
_meta_parts = meta_parts
_StatCellSpec = StatCellSpec
_CombatSummarySpec = CombatSummarySpec
_prepare_stat_items = prepare_stat_items
_prepare_combat_summary = prepare_combat_summary


@dataclass(frozen=True)
class RecapTemplateSpec:
    """Metadata and native logical geometry for one selectable match recap card layout."""

    id: str
    short_label: str
    display_name: str
    subtitle: str
    logical_width: int
    logical_height: int


RECAP_TEMPLATE_ORDER: tuple[str, ...] = _CFG_RECAP_TEMPLATES

RECAP_TEMPLATES: dict[str, RecapTemplateSpec] = {
    "c01_artbook_spread": RecapTemplateSpec(
        id="c01_artbook_spread",
        short_label="C1 画册横版",
        display_name="高定画册横版对页",
        subtitle="1160×640 骨白宣纸基底 · 黑绯双色破框评级桥",
        logical_width=1160,
        logical_height=640,
    ),
    "f01_museum_ticket": RecapTemplateSpec(
        id="f01_museum_ticket",
        short_label="F1 馆藏票根",
        display_name="美术馆藏三段票根横版",
        subtitle="1160×640 左黑撕票存根 · 中轴立柱配 3×2 神装展签",
        logical_width=1160,
        logical_height=640,
    ),
    "g01_aurora_sleeve": RecapTemplateSpec(
        id="g01_aurora_sleeve",
        short_label="G1 极光唱片",
        display_name="白框极光唱片封套横版",
        subtitle="1160×640 珠光白框极光细带 · 曲目式海克斯与神装清单",
        logical_width=1160,
        logical_height=640,
    ),
    "a01_editorial_stamp": RecapTemplateSpec(
        id="a01_editorial_stamp",
        short_label="A1 潮刊破框",
        display_name="潮刊纸墨破框横版",
        subtitle="1160×640 暖白印刷纸纹 · 朱红评级印章跨图缝对齐",
        logical_width=1160,
        logical_height=640,
    ),
    "c02_artbook_cover": RecapTemplateSpec(
        id="c02_artbook_cover",
        short_label="C2 画册竖版",
        display_name="9:16 高定画册竖版封面",
        subtitle="675×1200 全出血半身封面 · 黑绯跨缝评级桥",
        logical_width=675,
        logical_height=1200,
    ),
    "f02_museum_ticket_v": RecapTemplateSpec(
        id="f02_museum_ticket_v",
        short_label="F2 馆藏竖票",
        display_name="9:16 美术馆藏票根竖版",
        subtitle="675×1200 展览浮签标题桥 · 底部实体虚线撕票存根",
        logical_width=675,
        logical_height=1200,
    ),
    "g02_aurora_sleeve_v": RecapTemplateSpec(
        id="g02_aurora_sleeve_v",
        short_label="G2 极光竖版",
        display_name="9:16 白框极光唱片竖版封套",
        subtitle="675×1200 极光描边暗墨评级章 · 歌单式神装目录",
        logical_width=675,
        logical_height=1200,
    ),
    "a02_editorial_stamp_v": RecapTemplateSpec(
        id="a02_editorial_stamp_v",
        short_label="A2 潮刊竖版",
        display_name="9:16 潮刊纸墨破框竖版封面",
        subtitle="675×1200 碳黑跨缝标题带 · 朱红评级印章",
        logical_width=675,
        logical_height=1200,
    ),
    "l02_endfield_slash": RecapTemplateSpec(
        id="l02_endfield_slash",
        short_label="L02 斜切档案",
        display_name="终末地斜切档案",
        subtitle="1160×640 高张力 15° 斜切原画 · 单行极简数据坞",
        logical_width=1160,
        logical_height=640,
    ),
    "l03_kinetic_blade": RecapTemplateSpec(
        id="l03_kinetic_blade",
        short_label="L03 动能斜刃",
        display_name="动能斜刃动态海报",
        subtitle="1160×640 104° 羽化斜刃 · 空心水印与斜体评分章",
        logical_width=1160,
        logical_height=640,
    ),
    "l04_cinema_spotlight": RecapTemplateSpec(
        id="l04_cinema_spotlight",
        short_label="L04 暗夜聚光",
        display_name="暗夜聚光映画横幅",
        subtitle="1160×640 中心剧场柔光聚焦 · 极简图标底栏",
        logical_width=1160,
        logical_height=640,
    ),
    "p02_fullbleed_poster": RecapTemplateSpec(
        id="p02_fullbleed_poster",
        short_label="P02 满幅竖屏",
        display_name="9:16 满幅海报封面",
        subtitle="675×1200 竖屏全幅皮肤原画 · 底部渐隐收口",
        logical_width=675,
        logical_height=1200,
    ),
    "p03_magazine_cover": RecapTemplateSpec(
        id="p03_magazine_cover",
        short_label="P03 杂志封面",
        display_name="9:16 杂志封面排版",
        subtitle="675×1200 衬线大标题叠印 · 底部刊号战报流",
        logical_width=675,
        logical_height=1200,
    ),
    "p04_atelier_monograph": RecapTemplateSpec(
        id="p04_atelier_monograph",
        short_label="P04 画册专刊",
        display_name="9:16 典藏画册专刊",
        subtitle="675×1200 三段式纯色装帧留白 · 完整人物取景",
        logical_width=675,
        logical_height=1200,
    ),
    "endfield_split": RecapTemplateSpec(
        id="endfield_split",
        short_label="01 干员档案",
        display_name="干员档案双栏",
        subtitle="左 40% 立绘无遮挡 · 右 60% 秩序数据网格",
        logical_width=820,
        logical_height=480,
    ),
    "cinematic_banner": RecapTemplateSpec(
        id="cinematic_banner",
        short_label="02 宽幕海报",
        display_name="宽银幕头图海报",
        subtitle="上 46% 宽画幅原画头图 · 下 54% 冷静战报台",
        logical_width=780,
        logical_height=500,
    ),
    "diagonal_hologram": RecapTemplateSpec(
        id="diagonal_hologram",
        short_label="03 斜切全息",
        display_name="14° 斜切全息界面",
        subtitle="右半斜切大画幅皮肤舞台 · 底部通栏出装坞",
        logical_width=820,
        logical_height=480,
    ),
    "editorial_glass": RecapTemplateSpec(
        id="editorial_glass",
        short_label="04 通透玻璃",
        display_name="极简黑金通透玻璃",
        subtitle="760×480 全幅柔化皮肤舞台 · 熏黑玻璃信息条",
        logical_width=760,
        logical_height=480,
    ),
}

DEFAULT_RECAP_TEMPLATE: str = _CFG_DEFAULT_RECAP_TEMPLATE

_TEMPLATE_ALIASES: dict[str, str] = {
    "c01": "c01_artbook_spread",
    "c1": "c01_artbook_spread",
    "c01_artbook_spread": "c01_artbook_spread",
    "artbook_spread": "c01_artbook_spread",
    "style_c": "c01_artbook_spread",
    "11": "c01_artbook_spread",
    "f01": "f01_museum_ticket",
    "f1": "f01_museum_ticket",
    "f01_museum_ticket": "f01_museum_ticket",
    "museum_ticket": "f01_museum_ticket",
    "style_f": "f01_museum_ticket",
    "12": "f01_museum_ticket",
    "g01": "g01_aurora_sleeve",
    "g1": "g01_aurora_sleeve",
    "g01_aurora_sleeve": "g01_aurora_sleeve",
    "aurora_sleeve": "g01_aurora_sleeve",
    "style_g": "g01_aurora_sleeve",
    "13": "g01_aurora_sleeve",
    "a01": "a01_editorial_stamp",
    "a1": "a01_editorial_stamp",
    "a01_editorial_stamp": "a01_editorial_stamp",
    "editorial_stamp": "a01_editorial_stamp",
    "style_a": "a01_editorial_stamp",
    "14": "a01_editorial_stamp",
    "c02": "c02_artbook_cover",
    "c2": "c02_artbook_cover",
    "c02_artbook_cover": "c02_artbook_cover",
    "artbook_cover": "c02_artbook_cover",
    "style_c2": "c02_artbook_cover",
    "15": "c02_artbook_cover",
    "f02": "f02_museum_ticket_v",
    "f2": "f02_museum_ticket_v",
    "f02_museum_ticket_v": "f02_museum_ticket_v",
    "museum_ticket_v": "f02_museum_ticket_v",
    "style_f2": "f02_museum_ticket_v",
    "16": "f02_museum_ticket_v",
    "g02": "g02_aurora_sleeve_v",
    "g2": "g02_aurora_sleeve_v",
    "g02_aurora_sleeve_v": "g02_aurora_sleeve_v",
    "aurora_sleeve_v": "g02_aurora_sleeve_v",
    "style_g2": "g02_aurora_sleeve_v",
    "17": "g02_aurora_sleeve_v",
    "a02": "a02_editorial_stamp_v",
    "a2": "a02_editorial_stamp_v",
    "a02_editorial_stamp_v": "a02_editorial_stamp_v",
    "editorial_stamp_v": "a02_editorial_stamp_v",
    "style_a2": "a02_editorial_stamp_v",
    "18": "a02_editorial_stamp_v",
    "l02": "l02_endfield_slash",
    "l02_endfield_slash": "l02_endfield_slash",
    "05": "l02_endfield_slash",
    "5": "l02_endfield_slash",
    "l03": "l03_kinetic_blade",
    "l03_kinetic_blade": "l03_kinetic_blade",
    "06": "l03_kinetic_blade",
    "6": "l03_kinetic_blade",
    "l04": "l04_cinema_spotlight",
    "l04_cinema_spotlight": "l04_cinema_spotlight",
    "07": "l04_cinema_spotlight",
    "7": "l04_cinema_spotlight",
    "p02": "p02_fullbleed_poster",
    "p02_fullbleed_poster": "p02_fullbleed_poster",
    "08": "p02_fullbleed_poster",
    "8": "p02_fullbleed_poster",
    "p03": "p03_magazine_cover",
    "p03_magazine_cover": "p03_magazine_cover",
    "09": "p03_magazine_cover",
    "9": "p03_magazine_cover",
    "p04": "p04_atelier_monograph",
    "p04_atelier_monograph": "p04_atelier_monograph",
    "10": "p04_atelier_monograph",
    "endfield_split": "endfield_split",
    "variant_a": "endfield_split",
    "a": "endfield_split",
    "01": "endfield_split",
    "1": "endfield_split",
    "cinematic_banner": "cinematic_banner",
    "variant_b": "cinematic_banner",
    "b": "cinematic_banner",
    "02": "cinematic_banner",
    "2": "cinematic_banner",
    "diagonal_hologram": "diagonal_hologram",
    "variant_c": "diagonal_hologram",
    "c": "diagonal_hologram",
    "03": "diagonal_hologram",
    "3": "diagonal_hologram",
    "editorial_glass": "editorial_glass",
    "variant_d": "editorial_glass",
    "d": "editorial_glass",
    "04": "editorial_glass",
    "4": "editorial_glass",
}


def normalize_recap_template(template: str | None) -> str:
    """Normalize a configured or user-supplied template key to a known template ID."""
    raw = (template or "").strip().lower()
    if raw in RECAP_TEMPLATES:
        return raw
    return _TEMPLATE_ALIASES.get(raw, DEFAULT_RECAP_TEMPLATE)


def get_recap_template_spec(template: str | None) -> RecapTemplateSpec:
    """Return the validated RecapTemplateSpec for a template key."""
    return RECAP_TEMPLATES[normalize_recap_template(template)]


def _safe_filename_part(text: str) -> str:
    cleaned = _INVALID_FILENAME_RE.sub("_", (text or "").strip()).strip(" .")
    return cleaned[:40] or "match"


def _load_emblem_image() -> QImage | None:
    for fname in ("hex_helper.png", "hex_helper.ico"):
        img = _load_local_image(str(ASSETS_DIR / fname))
        if img is not None:
            return img
    return None


def _wrap_text_max_lines(
    text: str,
    fm: QFontMetricsF,
    max_width: float,
    max_lines: int = 2,
) -> list[str]:
    """Wrap mixed CJK/Latin text cleanly into at most `max_lines`, eliding overflow on the last line."""
    clean = " ".join((text or "").split())
    if not clean or max_lines <= 0 or max_width <= 8.0:
        return []

    lines: list[str] = []
    idx = 0
    n = len(clean)

    while idx < n and len(lines) < max_lines:
        is_last = len(lines) == max_lines - 1
        rem = clean[idx:].lstrip()
        if not rem:
            break
        if fm.horizontalAdvance(rem) <= max_width:
            lines.append(rem)
            break
        if is_last:
            lines.append(fm.elidedText(rem, Qt.TextElideMode.ElideRight, max_width))
            break

        lo, hi = 1, len(rem)
        best = 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if fm.horizontalAdvance(rem[:mid]) <= max_width:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1

        split_at = best
        if (
            best < len(rem)
            and rem[best - 1].isascii()
            and rem[best - 1].isalnum()
            and rem[best].isascii()
            and rem[best].isalnum()
        ):
            last_sp = rem.rfind(" ", 0, best)
            if last_sp >= max(1, int(best * 0.55)):
                split_at = last_sp

        chunk = rem[:split_at].rstrip()
        if not chunk:
            chunk = rem[:best]
            split_at = best
        lines.append(chunk)
        leading_trim = len(clean[idx:]) - len(rem)
        idx += leading_trim + split_at

    return lines


def _match_status_tokens(data: MatchRecapData) -> tuple[str, str, str, QColor, QColor]:
    if data.won == 1:
        return ("VICTORY", "胜利", "✦ 胜利 · VICTORY", QColor(_GOLD_PRIMARY), QColor(_GOLD_CREAM))
    if data.won == 0:
        return ("DEFEAT", "惜败", "◆ 惜败 · DEFEAT", QColor(_DEFEAT_CRIMSON), QColor(_DEFEAT_CRIMSON_SOFT))
    return ("ARAM", "激战局", "◈ 激战局 · ARAM", QColor(_CYAN_PRIMARY), QColor(_CYAN_BRIGHT))


def _combo_line(data: MatchRecapData) -> tuple[str, QColor]:
    combo = (data.combo_title or "").strip()
    if not combo:
        return "", QColor(_GOLD_PRIMARY)
    prefix = "★ 成型  " if data.combo_completed else "◆ 体系  "
    col = QColor(_CYAN_BRIGHT if data.combo_completed else _GOLD_CREAM)
    return f"{prefix}{combo}", col


def _has_prismatic_presence(data: MatchRecapData) -> bool:
    return bool(
        data.is_first_prismatic
        or data.combo_completed
        or any(normalize_rarity(r) == "prismatic" for _, r in data.augments[:6])
    )


def _draw_ambient_fallback_stage(
    p: QPainter,
    rect: QRectF,
    data: MatchRecapData,
    *,
    focal_cx: float,
    focal_cy: float,
) -> None:
    p.save()
    p.setClipRect(rect)
    is_prism = _has_prismatic_presence(data)
    base_col = QColor("#121730" if is_prism else ("#161220" if data.won == 0 else "#091826"))
    p.fillRect(rect, base_col)

    rad = QRadialGradient(QPointF(focal_cx, focal_cy), max(rect.width(), rect.height()) * 0.72)
    rad.setColorAt(0.0, QColor(217, 70, 239, 92) if is_prism else QColor(10, 200, 185, 86))
    rad.setColorAt(0.50, QColor(200, 170, 110, 42))
    rad.setColorAt(1.0, QColor(4, 11, 20, 0))
    p.fillRect(rect, QBrush(rad))

    hero_ico = _load_local_image(data.hero_icon_path)
    if hero_ico is not None:
        side = min(hero_ico.width(), hero_ico.height())
        sq = hero_ico.copy((hero_ico.width() - side) // 2, (hero_ico.height() - side) // 2, side, side)
        p.setOpacity(0.24)
        sz = min(rect.width(), rect.height()) * 0.68
        p.drawImage(QRectF(focal_cx - sz * 0.5, focal_cy - sz * 0.5, sz, sz), sq)
        p.setOpacity(1.0)
    else:
        emblem = _load_emblem_image()
        if emblem is not None:
            p.setOpacity(0.16)
            sz = min(rect.width(), rect.height()) * 0.42
            p.drawImage(QRectF(focal_cx - sz * 0.5, focal_cy - sz * 0.5, sz, sz), emblem)
            p.setOpacity(1.0)

    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(200, 170, 110, 32), 1.0))
    p.drawEllipse(QPointF(focal_cx, focal_cy), 86.0, 86.0)
    p.setPen(QPen(QColor(10, 200, 185, 28), 1.0, Qt.PenStyle.DashLine))
    p.drawEllipse(QPointF(focal_cx, focal_cy), 124.0, 124.0)
    p.restore()


def _draw_player_id_pill(
    p: QPainter,
    x: float,
    y: float,
    pid_txt: str,
    *,
    max_w: float = 260.0,
    font_px: int = 12,
    dot_col: QColor | None = None,
) -> float:
    clean = (pid_txt or "").strip()
    if not clean:
        return 0.0
    label = f"ID · {clean}"
    f = sans_font(font_px, bold=True, letter_spacing=0.3)
    fm = QFontMetricsF(f)
    cap_text_w = max(48.0, max_w - 26.0)
    el = fm.elidedText(label, Qt.TextElideMode.ElideRight, cap_text_w)
    pw = min(max_w, fm.horizontalAdvance(el) + 22.0)
    ph = 20.0
    pill = QRectF(x, y, pw, ph)
    path = _chamfer_path(pill, 4.0)
    p.fillPath(path, QColor(5, 13, 24, 210))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(200, 170, 110, 120), 1.0))
    p.drawPath(path)

    dcol = dot_col or QColor(_CYAN_PRIMARY)
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(dcol)
    p.drawEllipse(QPointF(x + 8.5, y + ph * 0.5), 2.5, 2.5)
    p.restore()

    p.setFont(f)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(x + 15.0, y, pw - 20.0, ph), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el)
    return pw


def _draw_kda_inline(p: QPainter, x: float, y: float, h: float, kda_str: str, *, px: int = 24) -> float:
    parsed = parse_kda(kda_str)
    f = sans_font(px, bold=True, letter_spacing=0.3)
    fm = QFontMetricsF(f)
    p.setFont(f)
    if parsed is not None:
        k_s, d_s, a_s, _ratio = parsed
        parts = (
            (k_s, QColor(_GOLD_CREAM)),
            (" / ", QColor(148, 163, 184, 150)),
            (d_s, QColor(_DEFEAT_CRIMSON)),
            (" / ", QColor(148, 163, 184, 150)),
            (a_s, QColor(_CYAN_BRIGHT)),
        )
        cx = x
        for txt, col in parts:
            w = fm.horizontalAdvance(txt)
            p.setPen(QColor(0, 0, 0, 185))
            p.drawText(QRectF(cx, y + 1.0, w + 4.0, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
            p.setPen(col)
            p.drawText(QRectF(cx, y, w + 4.0, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
            cx += w
        return cx - x
    fallback = (kda_str or "--").strip()
    w = min(190.0, fm.horizontalAdvance(fallback))
    el = fm.elidedText(fallback, Qt.TextElideMode.ElideRight, 190.0)
    p.setPen(QColor(0, 0, 0, 185))
    p.drawText(QRectF(x, y + 1.0, w + 4.0, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, el)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(x, y, w + 4.0, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, el)
    return w


def _measure_kda_width(kda_str: str, *, px: int) -> float:
    parsed = parse_kda(kda_str)
    fm = QFontMetricsF(sans_font(px, bold=True, letter_spacing=0.3))
    if parsed is not None:
        return fm.horizontalAdvance(f"{parsed[0]} / {parsed[1]} / {parsed[2]}")
    return min(190.0, fm.horizontalAdvance((kda_str or "--").strip()))


def _draw_item_slot_modern(
    p: QPainter,
    rect: QRectF,
    item_entry: tuple[str, str] | None,
    idx: int,
    *,
    name_px: int = 12,
    max_name_w: float | None = None,
) -> None:
    path = _chamfer_path(rect, 4.0)
    if item_entry is None:
        p.fillPath(path, QColor(6, 15, 26, 125))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(70, 55, 20, 130), 1.0, Qt.PenStyle.DashLine))
        p.drawPath(path)
        return

    item_name, icon_path = item_entry
    clean_name = (item_name or f"装备{idx + 1}").strip()
    ico = _load_local_image(icon_path)

    p.save()
    p.setClipPath(path)
    p.fillRect(rect, QColor("#050D18"))
    if ico is not None:
        side = min(ico.width(), ico.height())
        cx0 = (ico.width() - side) // 2
        cy0 = (ico.height() - side) // 2
        p.drawImage(rect, ico.copy(cx0, cy0, side, side))
    else:
        tile_g = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        tile_g.setColorAt(0.0, QColor("#152438"))
        tile_g.setColorAt(1.0, QColor("#091322"))
        p.fillRect(rect, QBrush(tile_g))
        p.setFont(sans_font(12, bold=True))
        p.setPen(QColor(_GOLD_CREAM))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, clean_name[:2])
    p.restore()

    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(200, 170, 110, 155), 1.05))
    p.drawPath(path)

    nw = max_name_w or (rect.width() + 26.0)
    eff_px = max(11, int(name_px))
    f = sans_font(eff_px, bold=False)
    fm = QFontMetricsF(f)
    if fm.horizontalAdvance(clean_name) > nw and eff_px > 11:
        f = sans_font(11, bold=False)
        fm = QFontMetricsF(f)
    elided = fm.elidedText(clean_name, Qt.TextElideMode.ElideRight, nw)
    p.setFont(f)
    cap_r = QRectF(rect.center().x() - nw * 0.5, rect.bottom() + 4.0, nw, 16.0)
    p.setPen(QColor(0, 0, 0, 175))
    p.drawText(cap_r.translated(0.0, 1.0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, elided)
    p.setPen(QColor("#CBD5E1"))
    p.drawText(cap_r, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, elided)


def _draw_augment_bar_modern(
    p: QPainter,
    rect: QRectF,
    name: str,
    rarity_raw: str,
    icon_path: str,
    idx: int,
    *,
    style: str = "left_bar",
    icon_sz: float = 22.0,
    name_px: int = 12,
) -> None:
    rk = normalize_rarity(rarity_raw)
    pal = _RARITY_PALETTE[rk]
    accent = QColor(pal["accent"])
    bright = QColor(pal["bright"])
    path = _chamfer_path(rect, 3.0)

    if style == "smoked_glass":
        p.fillPath(path, QColor(6, 14, 24, 186))
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 2.8), accent)
        l_strip = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + rect.height() * 0.72)
        l_strip.setColorAt(0.0, accent)
        l_strip.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        p.fillRect(QRectF(rect.left(), rect.top(), 2.6, rect.height() * 0.72), QBrush(l_strip))
        glow = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + 34.0)
        glow.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 64))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(rect, QBrush(glow))
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 92), 1.0))
        p.drawPath(path)
    elif style == "top_bar":
        p.fillPath(path, QColor(10, 20, 34, 224))
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 2.4), accent)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 82), 0.95))
        p.drawPath(path)
    else:
        p.fillPath(path, QColor(11, 21, 34, 222))
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(rect.left(), rect.top(), 3.0, rect.height()), accent)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(148, 163, 184, 42), 0.9))
        p.drawPath(path)

    ico_x = rect.left() + 7.5
    ico_y = rect.top() + (rect.height() - icon_sz) * 0.5
    ico_r = QRectF(ico_x, ico_y, icon_sz, icon_sz)
    ico_path = _chamfer_path(ico_r, 3.0)
    ico = _load_local_image(icon_path)

    p.save()
    p.setClipPath(ico_path)
    p.fillRect(ico_r, QColor(_BG_DARK_START))
    if ico is not None:
        side = min(ico.width(), ico.height())
        sx0 = (ico.width() - side) // 2
        sy0 = (ico.height() - side) // 2
        p.drawImage(ico_r.adjusted(1.0, 1.0, -1.0, -1.0), ico.copy(sx0, sy0, side, side))
    else:
        em_g = QRadialGradient(ico_r.center(), icon_sz * 0.62)
        em_g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 175))
        em_g.setColorAt(0.65, QColor(accent.red(), accent.green(), accent.blue(), 72))
        em_g.setColorAt(1.0, QColor(6, 16, 28, 220))
        p.fillRect(ico_r, QBrush(em_g))
        _draw_diamond(p, ico_r.center().x(), ico_r.center().y(), icon_sz * 0.34, accent)
        _draw_diamond(p, ico_r.center().x(), ico_r.center().y(), icon_sz * 0.16, bright)
    p.restore()

    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 165), 1.0))
    p.drawPath(ico_path)

    tx = ico_r.right() + 7.0
    clean_name = (name or "未知强化").strip()
    eff_px = max(12, int(name_px))
    avail = max(24.0, rect.right() - tx - 6.0)
    nf = sans_font(eff_px, bold=True)
    nfm = QFontMetricsF(nf)
    if nfm.horizontalAdvance(clean_name) > avail and eff_px > 12:
        nf = sans_font(12, bold=True)
        nfm = QFontMetricsF(nf)
    elif nfm.horizontalAdvance(clean_name) > avail:
        nf = sans_font(11, bold=True)
        nfm = QFontMetricsF(nf)
    el = nfm.elidedText(clean_name, Qt.TextElideMode.ElideRight, avail)
    p.setFont(nf)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(tx, rect.top(), avail, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, el)


def _draw_empty_augments_box(p: QPainter, rect: QRectF) -> None:
    path = _chamfer_path(rect, 4.0)
    p.fillPath(path, QColor(8, 17, 29, 130))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(148, 163, 184, 52), 1.0, Qt.PenStyle.DashLine))
    p.drawPath(path)
    p.setFont(sans_font(12, bold=False))
    p.setPen(QColor(_TEXT_MUTED))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "本局尚未采集到海克斯强化")


def _draw_empty_items_box(p: QPainter, rect: QRectF) -> None:
    path = _chamfer_path(rect, 4.0)
    p.fillPath(path, QColor(8, 17, 29, 120))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(70, 55, 20, 140), 1.0, Qt.PenStyle.DashLine))
    p.drawPath(path)
    p.setFont(sans_font(12, bold=False))
    p.setPen(QColor(_TEXT_MUTED))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "暂无终局装备快照")


def _draw_rating_block(
    p: QPainter,
    score: float,
    grade: str,
    mvp_badge: str,
    *,
    x: float,
    y: float,
    grade_px: int = 33,
    score_px: int = 16,
) -> None:
    p.setFont(latin_font(grade_px if len(grade) <= 2 else max(24, grade_px - 6), bold=True, letter_spacing=0.5))
    p.setPen(QColor(0, 0, 0, 195))
    p.drawText(QRectF(x, y + 2.0, 68.0, 48.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, grade)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(x, y, 68.0, 48.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, grade)

    p.setFont(mono_font(score_px, bold=True))
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(x + 68.0, y + 3.0, 58.0, 22.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{score:.1f}")
    if mvp_badge:
        mvp_r = QRectF(x + 76.0, y + 28.0, 50.0, 17.0)
        p.fillPath(_chamfer_path(mvp_r, 2.0), QColor(_GOLD_PRIMARY if mvp_badge == "MVP" else _CYAN_PRIMARY))
        p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
        p.setPen(QColor(_BG_DARK_START))
        p.drawText(mvp_r, Qt.AlignmentFlag.AlignCenter, mvp_badge)
    else:
        p.setFont(mono_font(9, bold=True, letter_spacing=1.0))
        p.setPen(QColor(_TEXT_MUTED))
        p.drawText(QRectF(x + 68.0, y + 28.0, 58.0, 17.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "RATING")


def _draw_stats_panel_cells(
    p: QPainter,
    rect: QRectF,
    has_stats: bool,
    stat_cells: list[StatCellSpec],
) -> None:
    if has_stats:
        cols = 4 if (rect.width() >= 300.0 or len(stat_cells) > 4) else max(2, min(4, len(stat_cells)))
        rows = 2 if len(stat_cells) > cols else 1
        scw = rect.width() / float(cols)
        cell_h = (rect.height() - 6.0) / float(rows) if rows == 2 else min(rect.height(), 56.0)
        row_step = cell_h + 6.0
        for idx, sc_item in enumerate(stat_cells[: cols * rows]):
            r_i, c_i = divmod(idx, cols)
            sx = rect.left() + c_i * scw
            sy = rect.top() + r_i * row_step
            p.fillRect(QRectF(sx, sy, scw - 5.0, cell_h), QColor(10, 20, 32, 165))
            if sc_item.highlighted:
                p.fillRect(QRectF(sx, sy, 2.5, cell_h), QColor(_GOLD_PRIMARY))
            lbl = sc_item.full_label if scw >= 86.0 else sc_item.short_label
            p.setFont(sans_font(11, bold=False))
            p.setPen(QColor(_GOLD_PRIMARY if sc_item.highlighted else _TEXT_MUTED))
            p.drawText(QRectF(sx + 6.0, sy + 3.0, scw - 12.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
            p.setFont(mono_font(13, bold=True, letter_spacing=0.2))
            p.setPen(QColor(_GOLD_CREAM))
            p.drawText(QRectF(sx + 6.0, sy + 18.0, scw - 12.0, max(16.0, cell_h - 20.0)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sc_item.value)
    else:
        scw = rect.width() / 2.0
        cell_h = (rect.height() - 6.0) / 2.0
        row_step = cell_h + 6.0
        for idx, sc_item in enumerate(stat_cells[:4]):
            r_i, c_i = divmod(idx, 2)
            sx = rect.left() + c_i * scw
            sy = rect.top() + r_i * row_step
            p.fillRect(QRectF(sx, sy, scw - 6.0, cell_h), QColor(10, 20, 32, 165))
            if sc_item.highlighted:
                p.fillRect(QRectF(sx, sy, 2.5, cell_h), QColor(_GOLD_PRIMARY))
            p.setFont(sans_font(11, bold=False))
            p.setPen(QColor(_GOLD_PRIMARY if sc_item.highlighted else _TEXT_MUTED))
            p.drawText(QRectF(sx + 7.0, sy + 3.0, scw - 14.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sc_item.full_label)
            sc_w = scw - 14.0
            vf = sans_font(12, bold=True)
            v_el = QFontMetricsF(vf).elidedText(sc_item.value, Qt.TextElideMode.ElideRight, sc_w)
            p.setFont(vf)
            p.setPen(QColor(_GOLD_CREAM))
            p.drawText(QRectF(sx + 7.0, sy + 18.0, sc_w, max(16.0, cell_h - 20.0)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, v_el)


def _resolve_combat_cell_color(token: str) -> QColor:
    t = (token or "").strip().lower()
    if t == "cyan":
        return QColor(_CYAN_BRIGHT)
    if t in ("cream", "ink"):
        return QColor(_GOLD_CREAM)
    if t == "gold":
        return QColor(_GOLD_PRIMARY)
    col = QColor(token)
    return col if col.isValid() else QColor(_GOLD_CREAM)


def _draw_combat_panel_cells(
    p: QPainter,
    rect: QRectF,
    combat: CombatSummarySpec,
) -> None:
    hl_y = rect.top()
    p.setFont(sans_font(11, bold=False))
    p.setPen(QColor(_TEXT_MUTED))
    p.drawText(QRectF(rect.left(), hl_y, 70.0, 17.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, combat.headline_label)
    p.setFont(mono_font(14, bold=True))
    p.setPen(QColor(_GOLD_CREAM if combat.is_carry or not combat.has_dmg else _CYAN_BRIGHT))
    p.drawText(QRectF(rect.left() + 62.0, hl_y - 1.0, 96.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, combat.headline_val)
    p.setFont(mono_font(11, bold=True))
    p.setPen(QColor(_CYAN_BRIGHT))
    p.drawText(QRectF(rect.right() - 86.0, hl_y, 86.0, 17.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, combat.right_tag)

    bar_y = hl_y + 21.0
    p.fillRect(QRectF(rect.left(), bar_y, rect.width(), 4.0), QColor(255, 255, 255, 24))
    bar_g = QLinearGradient(rect.left(), bar_y, rect.left() + rect.width() * combat.fill_ratio, bar_y)
    bar_g.setColorAt(0.0, QColor(_GOLD_PRIMARY))
    bar_g.setColorAt(1.0, QColor(_CYAN_PRIMARY))
    p.fillRect(QRectF(rect.left(), bar_y, rect.width() * combat.fill_ratio, 4.0), QBrush(bar_g))

    mcw = (rect.width() - 8.0) / 2.0
    c_top = bar_y + 11.0
    c_h = max(20.0, (rect.bottom() - c_top - 4.0) / 2.0)
    c_step = c_h + 4.0
    for idx, (clbl, cval, ccol_hex) in enumerate(combat.cells):
        r_i, c_i = divmod(idx, 2)
        mx = rect.left() + c_i * (mcw + 8.0)
        my = c_top + r_i * c_step
        p.fillRect(QRectF(mx, my, mcw, c_h), QColor(10, 20, 32, 165))
        p.setFont(sans_font(11, bold=False))
        p.setPen(QColor(_TEXT_MUTED))
        p.drawText(QRectF(mx + 6.0, my, 56.0, c_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clbl)
        p.setFont(mono_font(12, bold=True))
        p.setPen(_resolve_combat_cell_color(ccol_hex))
        p.drawText(QRectF(mx + 50.0, my, mcw - 56.0, c_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, cval)


# ---------------------------------------------------------------------------
# Legacy Template 1: Endfield Operator Split File (820 x 480)
# ---------------------------------------------------------------------------


def _render_endfield_split(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions | None = None,
    oversample: float = 2.0,
) -> None:
    vis = vis if vis is not None else RecapVisibilityOptions()
    lw, lh = 820.0, 480.0
    p.fillRect(QRectF(0.0, 0.0, lw, lh), QColor("#060D16"))

    p.setPen(QPen(QColor(255, 255, 255, 11), 1.0))
    for gx in range(340, 810, 22):
        for gy in range(20, 470, 22):
            p.drawPoint(gx, gy)

    if _has_prismatic_presence(data):
        prism_glow = QRadialGradient(QPointF(560.0, 155.0), 230.0)
        prism_glow.setColorAt(0.0, QColor(217, 70, 239, 20))
        prism_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(320.0, 0.0, 500.0, 300.0), QBrush(prism_glow))

    art_w, art_h = 342.0, 480.0
    art_src, art_kind = _load_preferred_portrait_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(
            art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="tall", art_kind=art_kind
        )
        hero_art = _cover_crop(art_src, art_w, art_h, focal_x=fx, focal_y=fy, oversample=oversample)
        hero_graded = _blend_with_saturation(
            hero_art,
            0.82 if pal.is_bright_skin else 0.88,
            (5, 14, 24, 48 if pal.is_bright_skin else 22),
        )
        hero_masked = _apply_rect_fade_mask(hero_graded, right_fade=0.22, bottom_fade=0.05, peak_alpha=0.98)
        p.drawImage(QRectF(0.0, 0.0, art_w, art_h), hero_masked)
    else:
        _draw_ambient_fallback_stage(p, QRectF(0.0, 0.0, art_w, art_h), data, focal_cx=156.0, focal_cy=190.0)

    top_scrim = QLinearGradient(0.0, 0.0, 0.0, 64.0)
    top_scrim.setColorAt(0.0, QColor(4, 10, 18, 185))
    top_scrim.setColorAt(1.0, QColor(4, 10, 18, 0))
    p.fillRect(QRectF(0.0, 0.0, art_w, 64.0), QBrush(top_scrim))

    file_tag, watermark = hero_code_and_watermark(data)
    p.save()
    p.translate(22.0, 320.0)
    p.rotate(-90.0)
    p.setFont(latin_font(28, bold=True, letter_spacing=3.8))
    p.setPen(QColor(240, 230, 210, 22))
    p.drawText(QRectF(0.0, 0.0, 300.0, 34.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, watermark)
    p.restore()

    if vis.show_match_meta:
        p.setFont(mono_font(10, bold=True, letter_spacing=1.1))
        p.setPen(QColor(0, 0, 0, 195))
        p.drawText(QRectF(20.0, 17.0, 260.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, file_tag)
        p.setPen(QColor(10, 200, 185, 220))
        p.drawText(QRectF(20.0, 16.0, 260.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, file_tag)

    scrim = QLinearGradient(0.0, 250.0, 0.0, lh)
    scrim.setColorAt(0.0, QColor(5, 12, 20, 0))
    scrim.setColorAt(0.40, QColor(5, 12, 20, 210))
    scrim.setColorAt(1.0, QColor(4, 9, 16, 250))
    p.fillRect(QRectF(0.0, 250.0, art_w, 230.0), QBrush(scrim))

    en_stat, zh_stat, _combined, stat_accent, stat_text = _match_status_tokens(data)
    status_line = f"{en_stat} · {zh_stat}"
    if data.is_first_prismatic:
        status_line += "  ·  首棱彩局"

    skin_txt = visible_skin_name(data) if vis.show_skin_name else ""
    combo_txt, combo_col = _combo_line(data) if vis.show_combo_tag else ("", QColor(_GOLD_PRIMARY))
    pid_txt = vis.effective_player_name(data.player_name)

    # Bottom-up stack on left column above y=444 footer
    bot_cursor = 442.0
    if pid_txt:
        bot_cursor -= 22.0
        _draw_player_id_pill(p, 20.0, bot_cursor, pid_txt, max_w=286.0, font_px=11, dot_col=stat_accent)
        bot_cursor -= 6.0

    if combo_txt:
        bot_cursor -= 19.0
        cf = sans_font(12, bold=True)
        el_combo = QFontMetricsF(cf).elidedText(combo_txt, Qt.TextElideMode.ElideRight, 290.0)
        p.setFont(cf)
        p.setPen(combo_col)
        p.drawText(QRectF(20.0, bot_cursor, 292.0, 19.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_combo)
        bot_cursor -= 4.0

    if skin_txt:
        bot_cursor -= 18.0
        sf = sans_font(12, bold=True, letter_spacing=0.3)
        el_skin = QFontMetricsF(sf).elidedText(f"SKIN · {skin_txt}", Qt.TextElideMode.ElideRight, 288.0)
        p.setFont(sf)
        p.setPen(QColor(_GOLD_PRIMARY))
        p.drawText(QRectF(20.0, bot_cursor, 290.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_skin)
        bot_cursor -= 4.0

    hero_disp = hero_display_name(data)
    hf = cjk_heavy_font(29, letter_spacing=0.4)
    el_hero = QFontMetricsF(hf).elidedText(hero_disp, Qt.TextElideMode.ElideRight, 286.0)
    bot_cursor -= 36.0
    p.setFont(hf)
    p.setPen(QColor(0, 0, 0, 195))
    p.drawText(QRectF(20.0, bot_cursor + 2.0, 290.0, 36.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(20.0, bot_cursor, 290.0, 36.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)

    if vis.show_result:
        st_y = bot_cursor - 20.0
        p.fillRect(QRectF(20.0, st_y + 2.0, 3.0, 12.0), stat_accent)
        p.setFont(sans_font(12, bold=True, letter_spacing=0.5))
        p.setPen(stat_text)
        p.drawText(QRectF(29.0, st_y, 275.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status_line)

    p.setFont(mono_font(9, bold=False, letter_spacing=1.0))
    p.setPen(QColor(_TEXT_FAINT))
    p.drawText(QRectF(20.0, 452.0, 260.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "HEXHELPER // ARAM MAYHEM")

    # Separator beam
    p.setPen(QPen(QColor(200, 170, 110, 95), 1.1))
    p.drawLine(QPointF(322.0, 16.0), QPointF(322.0, lh - 16.0))
    _draw_crosshair(p, 322.0, 348.0, r=4.0, col=QColor(10, 200, 185, 190))

    # Right Zone (342..796, width 454)
    rx, rw = 342.0, 454.0
    parsed_kda = parse_kda(data.kda)
    meta_segs: list[str] = []
    if parsed_kda:
        meta_segs.append(parsed_kda[3])
    if vis.show_match_meta:
        meta_segs.extend(meta_parts(data, include_patch=True))
    if meta_segs:
        p.setFont(mono_font(10, bold=True, letter_spacing=0.9))
        p.setPen(QColor(_TEXT_MUTED))
        p.drawText(QRectF(rx, 20.0, 316.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "  ·  ".join(meta_segs))

    score, grade, mvp_badge = resolve_rating(data)
    show_r = bool(vis.show_rating and score > 0.0 and grade)
    _draw_kda_inline(p, rx, 38.0, 34.0, data.kda, px=25)
    if show_r:
        p.setPen(QPen(QColor(_GOLD_PRIMARY), 1.5))
        p.drawLine(QPointF(680.0, 22.0), QPointF(796.0, 22.0))
        _draw_rating_block(p, score, grade, mvp_badge, x=670.0, y=24.0, grade_px=31, score_px=15)

    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
    p.drawLine(QPointF(rx, 82.0), QPointF(rx + rw, 82.0))

    # Augments Grid
    augs = list(data.augments[:6])
    aug_icons = tuple(data.augment_icon_paths or ())
    p.setFont(mono_font(10, bold=True, letter_spacing=1.1))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(QRectF(rx, 92.0, 260.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "HEXTECH AUGMENTS // 海克斯强化")
    p.setPen(QColor(_CYAN_PRIMARY))
    aug_den = 6 if len(augs) == 6 else max(4, len(augs))
    p.drawText(
        QRectF(rx + rw - 90.0, 92.0, 90.0, 15.0),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        f"0{len(augs)} / 0{aug_den}" if augs else "00 / 04",
    )

    show_tel = bool(vis.show_stats or vis.show_combat_data)
    aug_y0 = 112.0
    if not augs:
        _draw_empty_augments_box(p, QRectF(rx, aug_y0, rw, 96.0 if show_tel else 132.0))
    else:
        col_gap = 8.0
        col_w = (rw - col_gap) / 2.0
        use_two_rows = len(augs) <= 4
        row_h = 45.0 if use_two_rows else 29.0
        row_gap = 6.0 if use_two_rows else 5.0
        ico_sz = 26.0 if use_two_rows else 21.0
        for idx, (aname, rar) in enumerate(augs):
            r_i, c_i = divmod(idx, 2)
            ar = QRectF(rx + c_i * (col_w + col_gap), aug_y0 + r_i * (row_h + row_gap), col_w, row_h)
            ico_p = aug_icons[idx] if idx < len(aug_icons) else ""
            _draw_augment_bar_modern(p, ar, aname, rar, ico_p, idx, style="left_bar", icon_sz=ico_sz, name_px=12)

    # Final Build Items
    item_div_y = 220.0 if show_tel else 264.0
    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
    p.drawLine(QPointF(rx, item_div_y), QPointF(rx + rw, item_div_y))
    items = list(data.item_entries[:6])
    p.setFont(mono_font(10, bold=True, letter_spacing=1.1))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(QRectF(rx, item_div_y + 8.0, 220.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "FINAL BUILD // 终局出装")
    p.setPen(QColor(_CYAN_PRIMARY))
    p.drawText(QRectF(rx + rw - 90.0, item_div_y + 8.0, 90.0, 15.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"0{len(items)} / 06")

    slot_y = item_div_y + 28.0
    slot_sz = 42.0 if show_tel else 48.0
    if not items:
        _draw_empty_items_box(p, QRectF(rx, slot_y, rw, 58.0))
    else:
        cell_w = rw / 6.0
        for idx in range(6):
            ix = rx + idx * cell_w + (cell_w - slot_sz) * 0.5
            entry = items[idx] if idx < len(items) else None
            _draw_item_slot_modern(p, QRectF(ix, slot_y, slot_sz, slot_sz), entry, idx, name_px=11, max_name_w=cell_w - 2.0)

    # Bottom Telemetry Split (reflows cleanly for 1-sided or 2-sided visibility)
    if show_tel:
        tel_div_y = 316.0
        tel_hdr_y = 326.0
        tel_top_y = 346.0
        tel_h = 96.0
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(rx, tel_div_y), QPointF(rx + rw, tel_div_y))

        has_stats, stat_cells = prepare_stat_items(data)
        combat = prepare_combat_summary(data)

        if vis.show_stats and vis.show_combat_data:
            stat_w = 236.0
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(
                QRectF(rx, tel_hdr_y, stat_w, 15.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "FINAL STATS // 属性面板" if has_stats else "MATCH PROFILE // 对局摘要",
            )
            _draw_stats_panel_cells(p, QRectF(rx, tel_top_y, stat_w, tel_h), has_stats, stat_cells)

            vx = rx + stat_w + 10.0
            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.drawLine(QPointF(vx, tel_hdr_y), QPointF(vx, 444.0))

            cx = vx + 14.0
            cw = rx + rw - cx
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_CYAN_PRIMARY))
            p.drawText(QRectF(cx, tel_hdr_y, cw, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA // 战绩")
            _draw_combat_panel_cells(p, QRectF(cx, tel_top_y, cw, tel_h), combat)
        elif vis.show_stats:
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(
                QRectF(rx, tel_hdr_y, rw, 15.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "FINAL STATS // 终局属性全景" if has_stats else "MATCH PROFILE // 对局摘要",
            )
            _draw_stats_panel_cells(p, QRectF(rx, tel_top_y, rw, tel_h), has_stats, stat_cells)
        else:
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_CYAN_PRIMARY))
            p.drawText(QRectF(rx, tel_hdr_y, rw, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA // 战绩全景")
            _draw_combat_panel_cells(p, QRectF(rx, tel_top_y, rw, tel_h), combat)

    patch_txt = (data.dataset_patch or "26.24").strip()
    p.setPen(QPen(QColor(200, 170, 110, 65), 1.0))
    p.drawLine(QPointF(rx, 456.0), QPointF(rx + rw, 456.0))
    p.setFont(mono_font(9, bold=False, letter_spacing=0.9))
    p.setPen(QColor(_TEXT_FAINT))
    p.drawText(QRectF(rx, 459.0, rw, 15.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"HEXHELPER  ·  {patch_txt} DATA ENGINE")

    p.setPen(QPen(QColor(200, 170, 110, 95), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(0.5, 0.5, lw - 1.0, lh - 1.0))


# ---------------------------------------------------------------------------
# Legacy Template 2: Widescreen Cinema Gacha Banner (780 x 500)
# ---------------------------------------------------------------------------


def _render_cinematic_banner(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions | None = None,
    oversample: float = 2.0,
) -> None:
    vis = vis if vis is not None else RecapVisibilityOptions()
    lw, lh = 780.0, 500.0
    show_tel = bool(vis.show_stats or vis.show_combat_data)
    banner_h = 244.0 if show_tel else 290.0
    p.fillRect(QRectF(0.0, 0.0, lw, lh), QColor("#050B14"))

    if _has_prismatic_presence(data):
        pg = QRadialGradient(QPointF(lw * 0.5, banner_h + 34.0), 280.0)
        pg.setColorAt(0.0, QColor(217, 70, 239, 22))
        pg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0.0, banner_h - 24.0, lw, 120.0), QBrush(pg))

    banner_rect = QRectF(0.0, 0.0, lw, banner_h)
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    p.save()
    p.setClipRect(banner_rect)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(
            art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="center", art_kind=art_kind
        )
        bg_crop = _cover_crop(art_src, lw, banner_h, focal_x=fx, focal_y=fy, oversample=oversample)
        bg_wings = _blend_with_saturation(bg_crop, 0.48, (4, 11, 20, 175 if pal.is_bright_skin else 155))
        p.drawImage(banner_rect, bg_wings)

        fg_scaled, fg_rect = _scale_fit_height_anchored(
            art_src,
            lw,
            banner_h,
            anchor_src_x=fx,
            anchor_dst_x=lw * 0.50,
            zoom=1.02,
            focal_y=fy,
            oversample=oversample,
        )
        fg_graded = _blend_with_saturation(
            fg_scaled,
            0.84 if pal.is_bright_skin else 0.90,
            (5, 14, 26, 46 if pal.is_bright_skin else 18),
        )
        fg_masked = _apply_rect_fade_mask(
            fg_graded,
            left_fade=0.22,
            right_fade=0.22,
            bottom_fade=0.14,
            peak_alpha=0.97,
        )
        p.drawImage(fg_rect, fg_masked)
    else:
        _draw_ambient_fallback_stage(p, banner_rect, data, focal_cx=lw * 0.62, focal_cy=banner_h * 0.46)
    p.restore()

    en_stat, _zh_stat, combined_stat, stat_accent, stat_text = _match_status_tokens(data)
    p.setFont(latin_font(54, bold=True, letter_spacing=6.0))
    p.setPen(QColor(240, 230, 210, 18))
    p.drawText(QRectF(24.0, 34.0, 480.0, 66.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, en_stat)

    t_wash = QLinearGradient(0.0, 0.0, 0.0, 48.0)
    t_wash.setColorAt(0.0, QColor(4, 10, 18, 165))
    t_wash.setColorAt(1.0, QColor(4, 10, 18, 0))
    p.fillRect(QRectF(0.0, 0.0, lw, 48.0), QBrush(t_wash))

    b_fade = QLinearGradient(0.0, banner_h - 122.0, 0.0, banner_h)
    b_fade.setColorAt(0.0, QColor(5, 11, 20, 0))
    b_fade.setColorAt(0.55, QColor(5, 11, 20, 195))
    b_fade.setColorAt(1.0, QColor(5, 11, 20, 250))
    p.fillRect(QRectF(0.0, banner_h - 122.0, lw, 122.0), QBrush(b_fade))

    # Top bar
    if vis.show_result:
        p.fillRect(QRectF(24.0, 21.0, 3.0, 12.0), stat_accent)
        status_str = combined_stat + ("   |   ✦ 首棱彩局" if data.is_first_prismatic else "")
        p.setFont(sans_font(12, bold=True, letter_spacing=0.5))
        p.setPen(stat_text)
        p.drawText(QRectF(33.0, 18.0, 320.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status_str)

    if vis.show_match_meta:
        meta_str = "   ·   ".join(meta_parts(data, include_patch=True))
        p.setFont(mono_font(11, bold=True, letter_spacing=0.8))
        p.setPen(QColor(226, 232, 240, 215))
        p.drawText(QRectF(lw - 354.0, 18.0, 330.0, 18.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, meta_str)

    # Bottom-left hero identity
    hero_disp = hero_display_name(data)
    skin_txt = visible_skin_name(data) if vis.show_skin_name else ""
    combo_txt, combo_col = _combo_line(data) if vis.show_combo_tag else ("", QColor(_GOLD_PRIMARY))
    hero_base = banner_h - 60.0
    hero_y = hero_base - (34.0 if (skin_txt and combo_txt) else (18.0 if (skin_txt or combo_txt) else 0.0))

    hf = cjk_heavy_font(29, letter_spacing=0.4)
    el_hero = QFontMetricsF(hf).elidedText(hero_disp, Qt.TextElideMode.ElideRight, 380.0)
    p.setFont(hf)
    p.setPen(QColor(0, 0, 0, 205))
    p.drawText(QRectF(24.0, hero_y + 2.0, 380.0, 36.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(24.0, hero_y, 380.0, 36.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)

    sub_y = hero_y + 38.0
    if skin_txt:
        sf = sans_font(12, bold=True, letter_spacing=0.3)
        el_skin = QFontMetricsF(sf).elidedText(f"SKIN · {skin_txt}", Qt.TextElideMode.ElideRight, 380.0)
        p.setFont(sf)
        p.setPen(QColor(_GOLD_PRIMARY))
        p.drawText(QRectF(24.0, sub_y, 380.0, 17.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_skin)
        sub_y += 20.0
    if combo_txt:
        cf = sans_font(12, bold=True)
        el_combo = QFontMetricsF(cf).elidedText(combo_txt, Qt.TextElideMode.ElideRight, 380.0)
        p.setFont(cf)
        p.setPen(combo_col)
        p.drawText(QRectF(24.0, sub_y, 380.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_combo)

    # Bottom-right KDA + Rating
    score, grade, mvp_badge = resolve_rating(data)
    has_rating = bool(vis.show_rating and score > 0.0 and grade)
    kda_anchor_r = 600.0 if has_rating else (lw - 24.0)
    parsed_kda = parse_kda(data.kda)
    ratio_str = parsed_kda[3] if parsed_kda else "KDA"
    kda_top = banner_h - 82.0
    if vis.show_match_meta or parsed_kda:
        p.setFont(mono_font(10, bold=False))
        p.setPen(QColor(_TEXT_MUTED))
        p.drawText(QRectF(kda_anchor_r - 170.0, kda_top, 170.0, 15.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, ratio_str)
    kda_w = _measure_kda_width(data.kda, px=25)
    _draw_kda_inline(p, kda_anchor_r - kda_w, kda_top + 16.0, 32.0, data.kda, px=25)

    if has_rating:
        p.setPen(QPen(QColor(200, 170, 110, 100), 1.0))
        p.drawLine(QPointF(618.0, kda_top + 2.0), QPointF(618.0, banner_h - 18.0))
        _draw_rating_block(p, score, grade, mvp_badge, x=630.0, y=kda_top - 2.0, grade_px=33, score_px=15)

    p.setPen(QPen(QColor(200, 170, 110, 140), 1.1))
    p.drawLine(QPointF(24.0, banner_h), QPointF(lw - 24.0, banner_h))
    _draw_crosshair(p, lw * 0.5, banner_h, r=5.0, col=QColor(_GOLD_CREAM))

    pad = 24.0
    aw = lw - pad * 2.0

    # 1. Augments Row
    augs = list(data.augments[:6])
    aug_icons = tuple(data.augment_icon_paths or ())
    aug_y = banner_h + 12.0
    aug_h = 46.0 if show_tel else 52.0
    if not augs:
        _draw_empty_augments_box(p, QRectF(pad, aug_y, aw, aug_h))
    else:
        n = len(augs)
        agap = 6.0 if n >= 6 else 8.0
        apw = min(320.0, (aw - agap * (n - 1)) / float(n))
        ico_sz = 22.0 if n >= 6 else 24.0
        for idx, (aname, rar) in enumerate(augs):
            ar = QRectF(pad + idx * (apw + agap), aug_y, apw, aug_h)
            ico_p = aug_icons[idx] if idx < len(aug_icons) else ""
            _draw_augment_bar_modern(p, ar, aname, rar, ico_p, idx, style="top_bar", icon_sz=ico_sz, name_px=12)

    # 2. Items + Combat Split
    mid_hdr_y = aug_y + aug_h + 10.0
    item_y = mid_hdr_y + 20.0
    item_sz = 42.0 if show_tel else 46.0
    items = list(data.item_entries[:6])
    items_full_w = aw if not vis.show_combat_data else 456.0

    p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(QRectF(pad, mid_hdr_y, 220.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"FINAL BUILD  ·  0{len(items)} / 06")
    if not items:
        _draw_empty_items_box(p, QRectF(pad, item_y, items_full_w, 64.0))
    else:
        icw = items_full_w / 6.0
        for idx in range(6):
            ix = pad + idx * icw + (icw - item_sz) * 0.5
            entry = items[idx] if idx < len(items) else None
            _draw_item_slot_modern(p, QRectF(ix, item_y, item_sz, item_sz), entry, idx, name_px=11, max_name_w=icw - 2.0)

    if vis.show_combat_data:
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(494.0, mid_hdr_y), QPointF(494.0, mid_hdr_y + 92.0))
        cx, cw = 510.0, lw - pad - 510.0
        combat = prepare_combat_summary(data)
        p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
        p.setPen(QColor(_CYAN_PRIMARY))
        p.drawText(QRectF(cx, mid_hdr_y, cw, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA")
        _draw_combat_panel_cells(p, QRectF(cx, item_y - 2.0, cw, 76.0), combat)

    # 3. Bottom Stat Ticker Strip
    if vis.show_stats:
        tick_top = 412.0
        tick_h = 52.0
        tick_bot = tick_top + 1.0 + tick_h + 1.0
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(pad, tick_top), QPointF(lw - pad, tick_top))
        p.drawLine(QPointF(pad, tick_bot), QPointF(lw - pad, tick_bot))
        p.fillRect(QRectF(pad, tick_top + 1.0, aw, tick_h), QColor(9, 17, 29, 165))

        has_stats, stat_cells = prepare_stat_items(data)
        cols = max(1, len(stat_cells))
        tcw = aw / float(cols)
        for idx, sc_item in enumerate(stat_cells):
            tx = pad + idx * tcw
            if idx > 0:
                p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
                p.drawLine(QPointF(tx, tick_top + 7.0), QPointF(tx, tick_bot - 7.0))
            if sc_item.highlighted:
                p.fillRect(QRectF(tx + 12.0, tick_top + 1.0, tcw - 24.0, 2.0), QColor(_GOLD_PRIMARY))
            p.setFont(sans_font(11, bold=False))
            p.setPen(QColor(_GOLD_PRIMARY if sc_item.highlighted else _TEXT_MUTED))
            p.drawText(QRectF(tx + 4.0, tick_top + 6.0, tcw - 8.0, 15.0), Qt.AlignmentFlag.AlignCenter, sc_item.full_label)
            vf = mono_font(14 if has_stats else 12, bold=True)
            v_el = QFontMetricsF(vf).elidedText(sc_item.value, Qt.TextElideMode.ElideRight, tcw - 12.0)
            p.setFont(vf)
            p.setPen(QColor(_GOLD_CREAM))
            p.drawText(QRectF(tx + 4.0, tick_top + 24.0, tcw - 8.0, 22.0), Qt.AlignmentFlag.AlignCenter, v_el)

    # Bottom Footer: Left Player ID pill + Right/Center Engine Tag
    pid_txt = vis.effective_player_name(data.player_name)
    patch_txt = (data.dataset_patch or "26.24").strip()
    if pid_txt:
        _draw_player_id_pill(p, pad, 471.0, pid_txt, max_w=280.0, font_px=11, dot_col=stat_accent)
        p.setFont(mono_font(9, bold=False, letter_spacing=1.1))
        p.setPen(QColor(_TEXT_FAINT))
        p.drawText(
            QRectF(pad + 290.0, 473.0, aw - 290.0, 16.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"HEXHELPER  //  ARAM MAYHEM {patch_txt} ENGINE",
        )
    else:
        p.setFont(mono_font(9, bold=False, letter_spacing=1.1))
        p.setPen(QColor(_TEXT_FAINT))
        p.drawText(
            QRectF(pad, 473.0, aw, 16.0),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            f"HEXHELPER  //  ARAM MAYHEM {patch_txt} ENGINE",
        )

    p.setPen(QPen(QColor(200, 170, 110, 95), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(0.5, 0.5, lw - 1.0, lh - 1.0))


# ---------------------------------------------------------------------------
# Legacy Template 3: Endfield 14-deg Diagonal Hologram Gacha Screen (820 x 480)
# ---------------------------------------------------------------------------


def _render_diagonal_hologram(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions | None = None,
    oversample: float = 2.0,
) -> None:
    vis = vis if vis is not None else RecapVisibilityOptions()
    lw, lh = 820.0, 480.0
    dock_y = 352.0
    p.fillRect(QRectF(0.0, 0.0, lw, lh), QColor("#040A12"))

    x_cut_top, x_cut_bot = 368.0, 272.0
    stage_poly = QPolygonF(
        [
            QPointF(x_cut_top - 40.0, 0.0),
            QPointF(lw, 0.0),
            QPointF(lw, dock_y + 10.0),
            QPointF(x_cut_bot - 40.0, dock_y + 10.0),
        ]
    )
    stage_path = QPainterPath()
    stage_path.addPolygon(stage_poly)

    art_w, art_h = 560.0, dock_y + 12.0
    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)

    p.save()
    p.setClipPath(stage_path)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(
            art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="right", art_kind=art_kind
        )
        bg_stage = _cover_crop(art_src, art_w, art_h, focal_x=fx, focal_y=fy, oversample=oversample)
        bg_graded = _blend_with_saturation(bg_stage, 0.45, (4, 10, 18, 175))
        p.drawImage(QRectF(lw - art_w, 0.0, art_w, art_h), bg_graded)

        fg_scaled, fg_rect = _scale_fit_height_anchored(
            art_src,
            lw,
            dock_y,
            anchor_src_x=fx,
            anchor_dst_x=558.0,
            zoom=1.03,
            focal_y=fy,
            oversample=oversample,
        )
        fg_graded = _blend_with_saturation(
            fg_scaled,
            0.84 if pal.is_bright_skin else 0.90,
            (6, 16, 28, 46 if pal.is_bright_skin else 18),
        )
        fg_masked = _apply_rect_fade_mask(
            fg_graded,
            left_fade=0.14,
            right_fade=0.06,
            bottom_fade=0.12,
            peak_alpha=0.97,
        )
        p.drawImage(fg_rect, fg_masked)
    else:
        _draw_ambient_fallback_stage(
            p,
            QRectF(x_cut_bot - 20.0, 0.0, lw - x_cut_bot + 20.0, dock_y),
            data,
            focal_cx=lw * 0.68,
            focal_cy=dock_y * 0.48,
        )
    p.restore()

    if _has_prismatic_presence(data):
        pg = QRadialGradient(QPointF(180.0, 230.0), 170.0)
        pg.setColorAt(0.0, QColor(217, 70, 239, 24))
        pg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0.0, 120.0, 350.0, 220.0), QBrush(pg))

    left_poly = QPolygonF(
        [
            QPointF(0.0, 0.0),
            QPointF(x_cut_top, 0.0),
            QPointF(x_cut_bot, dock_y),
            QPointF(0.0, dock_y),
        ]
    )
    left_path = QPainterPath()
    left_path.addPolygon(left_poly)
    lg = QLinearGradient(0.0, 0.0, x_cut_top, 0.0)
    lg.setColorAt(0.0, QColor(4, 10, 18, 250))
    lg.setColorAt(0.84, QColor(6, 14, 24, 240))
    lg.setColorAt(1.0, QColor(8, 18, 30, 200))
    p.fillPath(left_path, QBrush(lg))

    p.setPen(QPen(QColor(10, 200, 185, 110), 1.0))
    p.drawLine(QPointF(x_cut_top + 6.0, 0.0), QPointF(x_cut_bot + 6.0, dock_y))
    p.setPen(QPen(QColor(200, 170, 110, 185), 1.6))
    p.drawLine(QPointF(x_cut_top, 0.0), QPointF(x_cut_bot, dock_y))
    _draw_crosshair(p, (x_cut_top + x_cut_bot) * 0.5, dock_y * 0.5, r=4.5, col=QColor(_CYAN_BRIGHT))

    # Top-right floating grade stamp
    score, grade, mvp_badge = resolve_rating(data)
    if vis.show_rating and score > 0.0 and grade:
        stamp_scrim = QRadialGradient(QPointF(762.0, 44.0), 140.0)
        stamp_scrim.setColorAt(0.0, QColor(4, 10, 18, 175))
        stamp_scrim.setColorAt(0.65, QColor(4, 10, 18, 95))
        stamp_scrim.setColorAt(1.0, QColor(4, 10, 18, 0))
        p.fillRect(QRectF(620.0, 0.0, 200.0, 120.0), QBrush(stamp_scrim))
        p.setFont(latin_font(33 if len(grade) <= 2 else 26, bold=True, letter_spacing=0.5))
        p.setPen(QColor(0, 0, 0, 195))
        p.drawText(QRectF(692.0, 18.0, 104.0, 42.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, grade)
        p.setPen(QColor(_GOLD_CREAM))
        p.drawText(QRectF(692.0, 16.0, 104.0, 42.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, grade)
        sub_stamp = f"{score:.1f}  ·  {mvp_badge}" if mvp_badge else f"{score:.1f}  ·  RATING"
        p.setFont(mono_font(12, bold=True, letter_spacing=0.8))
        p.setPen(QColor(_GOLD_PRIMARY))
        p.drawText(QRectF(650.0, 56.0, 146.0, 18.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sub_stamp)

    # Vertical technical serial on far-right edge
    patch_txt = (data.dataset_patch or "26.24").strip()
    if vis.show_match_meta:
        serial_tail = f"SKIN-{data.skin_id}" if int(data.skin_id or 0) > 0 else f"HERO-{(data.hero_id or '0').upper()}"
        p.save()
        p.translate(lw - 14.0, 326.0)
        p.rotate(-90.0)
        p.setFont(mono_font(9, bold=True, letter_spacing=1.4))
        p.setPen(QColor(240, 230, 210, 142))
        p.drawText(QRectF(0.0, 0.0, 220.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"HEXHELPER // {patch_txt} // {serial_tail}")
        p.restore()

    # Left Info Column
    lx = 24.0
    en_stat, zh_stat, _combined, stat_accent, stat_text = _match_status_tokens(data)
    top_segs: list[str] = []
    if vis.show_result:
        top_segs.append(f"{en_stat} · {zh_stat}")
        if data.is_first_prismatic:
            top_segs.append("首棱彩局")
    if vis.show_match_meta:
        dur = format_duration(data.duration_s)
        if dur:
            top_segs.append(dur)

    if top_segs:
        p.fillRect(QRectF(lx, 20.0, 3.0, 12.0), stat_accent)
        p.setFont(sans_font(12, bold=True, letter_spacing=0.4))
        p.setPen(stat_text)
        p.drawText(QRectF(lx + 9.0, 17.0, 315.0, 17.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "  ·  ".join(top_segs))

    hero_y = 40.0 if top_segs else 24.0
    hero_disp = hero_display_name(data)
    hf = cjk_heavy_font(28, letter_spacing=0.4)
    el_hero = QFontMetricsF(hf).elidedText(hero_disp, Qt.TextElideMode.ElideRight, 310.0)
    p.setFont(hf)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(lx, hero_y, 310.0, 34.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)

    skin_txt = visible_skin_name(data) if vis.show_skin_name else ""
    combo_txt, combo_col = _combo_line(data) if vis.show_combo_tag else ("", QColor(_GOLD_PRIMARY))
    sub_y = hero_y + 36.0
    if skin_txt:
        sf = sans_font(12, bold=True, letter_spacing=0.3)
        el_skin = QFontMetricsF(sf).elidedText(f"SKIN · {skin_txt}", Qt.TextElideMode.ElideRight, 305.0)
        p.setFont(sf)
        p.setPen(QColor(_GOLD_PRIMARY))
        p.drawText(QRectF(lx, sub_y, 305.0, 17.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_skin)
        sub_y += 19.0
    if combo_txt:
        cf = sans_font(12, bold=True)
        el_combo = QFontMetricsF(cf).elidedText(combo_txt, Qt.TextElideMode.ElideRight, 296.0)
        p.setFont(cf)
        p.setPen(combo_col)
        p.drawText(QRectF(lx, sub_y, 296.0, 17.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_combo)
        sub_y += 20.0
    kda_y = sub_y + 4.0

    kw = _draw_kda_inline(p, lx, kda_y, 28.0, data.kda, px=23)
    parsed_kda = parse_kda(data.kda)
    kda_meta: list[str] = []
    if parsed_kda:
        kda_meta.append(parsed_kda[3])
    if vis.show_match_meta:
        tk = (data.team_kills or "").strip()
        if tk:
            kda_meta.append(tk)
    if kda_meta:
        p.setFont(mono_font(11, bold=False))
        p.setPen(QColor(_TEXT_MUTED))
        p.drawText(QRectF(lx + kw + 10.0, kda_y + 5.0, 130.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, " · ".join(kda_meta))

    # Stacked Augments
    augs = list(data.augments[:6])
    aug_icons = tuple(data.augment_icon_paths or ())
    aug_hdr_y = max(142.0, kda_y + 34.0)
    aug_den = 6 if len(augs) == 6 else max(4, len(augs))
    p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(
        QRectF(lx, aug_hdr_y, 270.0, 15.0),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        f"HEXTECH AUGMENTS  ·  0{len(augs)} / 0{aug_den}" if augs else "HEXTECH AUGMENTS  ·  00 / 04",
    )

    if not augs:
        _draw_empty_augments_box(p, QRectF(lx, aug_hdr_y + 20.0, 248.0, 44.0))
    else:
        n = len(augs)
        row_step = 27.0 if n >= 6 else 31.0
        bar_h = 23.5 if n >= 6 else 26.5
        ico_sz = 18.5 if n >= 6 else 20.0
        y0 = aug_hdr_y + 20.0
        for idx, (aname, rar) in enumerate(augs):
            ry = y0 + idx * row_step
            if ry + bar_h > dock_y - 6.0:
                break
            x_diag = x_cut_top + (x_cut_bot - x_cut_top) * ((ry + bar_h) / dock_y)
            strip_w = max(120.0, min(266.0, x_diag - lx - 18.0))
            ico_p = aug_icons[idx] if idx < len(aug_icons) else ""
            _draw_augment_bar_modern(p, QRectF(lx, ry, strip_w, bar_h), aname, rar, ico_p, idx, style="left_bar", icon_sz=ico_sz, name_px=12)

    # Bottom Frosted Command Dock (352..480)
    p.fillRect(QRectF(0.0, dock_y, lw, lh - dock_y), QColor(5, 11, 20, 242))
    p.setPen(QPen(QColor(_GOLD_PRIMARY), 1.3))
    p.drawLine(QPointF(0.0, dock_y), QPointF(lw, dock_y))

    pid_txt = vis.effective_player_name(data.player_name)
    show_tel = bool(vis.show_stats or vis.show_combat_data)
    items_area_w = 426.0 if show_tel else (lw - 32.0)

    items = list(data.item_entries[:6])
    p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(
        QRectF(16.0, dock_y + 8.0, 220.0, 15.0),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        f"FINAL BUILD  ·  0{len(items)} / 06",
    )
    if not items:
        _draw_empty_items_box(p, QRectF(16.0, dock_y + 28.0, items_area_w, 60.0))
    else:
        icw = items_area_w / 6.0
        slot_sz = 38.0 if pid_txt else 42.0
        slot_y = dock_y + 27.0
        for idx in range(6):
            ix = 16.0 + idx * icw + (icw - slot_sz) * 0.5
            entry = items[idx] if idx < len(items) else None
            _draw_item_slot_modern(p, QRectF(ix, slot_y, slot_sz, slot_sz), entry, idx, name_px=11, max_name_w=icw - 2.0)

    if pid_txt:
        _draw_player_id_pill(p, 16.0, 454.0, pid_txt, max_w=270.0, font_px=11, dot_col=stat_accent)

    if show_tel:
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawLine(QPointF(450.0, dock_y + 12.0), QPointF(450.0, lh - 12.0))

        has_stats, stat_cells = prepare_stat_items(data)
        combat = prepare_combat_summary(data)

        if vis.show_stats and vis.show_combat_data:
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(QRectF(462.0, dock_y + 9.0, 184.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "FINAL STATS" if has_stats else "MATCH PROFILE")
            if has_stats:
                p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
                p.drawLine(QPointF(553.0, dock_y + 32.0), QPointF(553.0, dock_y + 108.0))
                for idx, sc_item in enumerate(stat_cells[:8]):
                    r_i, c_i = divmod(idx, 2)
                    sx = 462.0 + c_i * 100.0
                    sy = dock_y + 28.0 + r_i * 22.0
                    p.setFont(sans_font(11, bold=False))
                    p.setPen(QColor(_GOLD_PRIMARY if sc_item.highlighted else _TEXT_MUTED))
                    p.drawText(QRectF(sx, sy, 34.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sc_item.short_label)
                    p.setFont(mono_font(11, bold=True))
                    p.setPen(QColor(_GOLD_CREAM))
                    p.drawText(QRectF(sx + 32.0, sy, 52.0, 18.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sc_item.value)
            else:
                for idx, sc_item in enumerate(stat_cells[:4]):
                    sy = dock_y + 28.0 + idx * 22.0
                    p.setFont(sans_font(11, bold=False))
                    p.setPen(QColor(_GOLD_PRIMARY if sc_item.highlighted else _TEXT_MUTED))
                    p.drawText(QRectF(462.0, sy, 46.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sc_item.short_label)
                    vf = sans_font(11, bold=True)
                    v_el = QFontMetricsF(vf).elidedText(sc_item.value, Qt.TextElideMode.ElideRight, 134.0)
                    p.setFont(vf)
                    p.setPen(QColor(_GOLD_CREAM))
                    p.drawText(QRectF(508.0, sy, 136.0, 18.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, v_el)

            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.drawLine(QPointF(656.0, dock_y + 12.0), QPointF(656.0, lh - 12.0))

            rx, rw = 668.0, 136.0
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_CYAN_PRIMARY))
            p.drawText(QRectF(rx, dock_y + 9.0, rw, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA")
            p.setFont(mono_font(13, bold=True))
            p.setPen(QColor(_GOLD_CREAM if combat.is_carry or not combat.has_dmg else _CYAN_BRIGHT))
            p.drawText(QRectF(rx, dock_y + 27.0, 72.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, combat.headline_val)
            p.setFont(mono_font(11, bold=True))
            p.setPen(QColor(_CYAN_BRIGHT))
            p.drawText(QRectF(rx + 60.0, dock_y + 28.0, rw - 60.0, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, combat.right_tag)

            p.fillRect(QRectF(rx, dock_y + 49.0, rw, 3.0), QColor(255, 255, 255, 24))
            p.fillRect(QRectF(rx, dock_y + 49.0, rw * combat.fill_ratio, 3.0), QColor(_CYAN_PRIMARY))

            for idx, (clbl, cval, ccol) in enumerate(combat.cells):
                sy = dock_y + 57.0 + idx * 15.5
                p.setFont(sans_font(11, bold=False))
                p.setPen(QColor(_TEXT_MUTED))
                p.drawText(QRectF(rx, sy, 68.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clbl)
                p.setFont(mono_font(11, bold=True))
                p.setPen(_resolve_combat_cell_color(ccol))
                p.drawText(QRectF(rx + 68.0, sy, rw - 68.0, 15.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, cval)
        elif vis.show_stats:
            rx, rw = 462.0, lw - 478.0
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(QRectF(rx, dock_y + 9.0, rw, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "FINAL STATS // 终局属性" if has_stats else "MATCH PROFILE // 对局摘要")
            _draw_stats_panel_cells(p, QRectF(rx, dock_y + 28.0, rw, 86.0), has_stats, stat_cells)
        else:
            rx, rw = 462.0, lw - 478.0
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_CYAN_PRIMARY))
            p.drawText(QRectF(rx, dock_y + 9.0, rw, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA // 战绩")
            _draw_combat_panel_cells(p, QRectF(rx, dock_y + 28.0, rw, 86.0), combat)

    p.setPen(QPen(QColor(200, 170, 110, 95), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(0.5, 0.5, lw - 1.0, lh - 1.0))


# ---------------------------------------------------------------------------
# Legacy Template 4 (Default): Obsidian Translucent Smoked Glass (760 x 480)
# ---------------------------------------------------------------------------


def _render_editorial_glass(
    p: QPainter,
    data: MatchRecapData,
    vis: RecapVisibilityOptions | None = None,
    oversample: float = 2.0,
) -> None:
    vis = vis if vis is not None else RecapVisibilityOptions()
    lw, lh = 760.0, 480.0
    full_rect = QRectF(0.0, 0.0, lw, lh)

    bg = QLinearGradient(0.0, 0.0, lw, lh)
    bg.setColorAt(0.0, QColor("#040B14"))
    bg.setColorAt(0.55, QColor("#071220"))
    bg.setColorAt(1.0, QColor("#030A13"))
    p.fillRect(full_rect, QBrush(bg))

    br_glow = QRadialGradient(QPointF(lw - 135.0, lh - 100.0), 270.0)
    br_glow.setColorAt(0.0, QColor(10, 200, 185, 32))
    br_glow.setColorAt(0.60, QColor(3, 151, 171, 11))
    br_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(full_rect, QBrush(br_glow))

    if _has_prismatic_presence(data):
        prism_glow = QRadialGradient(QPointF(lw * 0.52, 174.0), 280.0)
        prism_glow.setColorAt(0.0, QColor(217, 70, 239, 24))
        prism_glow.setColorAt(0.65, QColor(147, 51, 234, 8))
        prism_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(full_rect, QBrush(prism_glow))

    art_src, art_kind = _load_preferred_center_art(data)
    pal = _extract_skin_palette(art_src, won=data.won)
    if art_src is not None:
        fx, fy = _resolve_skin_focal_point(
            art_src, hero_id=data.hero_id, skin_id=data.skin_id, mode="center", art_kind=art_kind
        )
        art = _cover_crop(art_src, lw, lh, focal_x=fx, focal_y=fy, oversample=oversample)
        graded = _blend_with_saturation(
            art,
            0.58 if pal.is_bright_skin else 0.65,
            (6, 18, 32, 86 if pal.is_bright_skin else 48),
        )
        phantom = _apply_rect_fade_mask(graded, left_fade=0.34, bottom_fade=0.28, peak_alpha=0.62)
        p.drawImage(QRectF(0.0, 0.0, lw, lh), phantom)
    else:
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(200, 170, 110, 22), 1.0))
        p.drawEllipse(QPointF(lw - 78.0, 96.0), 82.0, 82.0)
        p.setPen(QPen(QColor(10, 200, 185, 22), 1.0, Qt.PenStyle.DashLine))
        p.drawEllipse(QPointF(lw - 78.0, 96.0), 116.0, 116.0)
        p.restore()

    p.setPen(QPen(QColor(200, 170, 110, 115), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(0.5, 0.5, lw - 1.0, lh - 1.0))
    _draw_crosshair(p, lw * 0.5, 14.0, r=4.0, col=QColor(_GOLD_PRIMARY))
    _draw_crosshair(p, 560.0, 128.0, r=4.5, col=QColor(10, 200, 185, 160))

    pad = 24.0
    aw = lw - pad * 2.0

    _en_stat, _zh_stat, combined_stat, stat_accent, stat_text = _match_status_tokens(data)
    if vis.show_result:
        p.fillRect(QRectF(pad, 21.0, 3.0, 12.0), stat_accent)
        status_line = combined_stat + ("   |   首棱彩局" if data.is_first_prismatic else "")
        p.setFont(sans_font(12, bold=True, letter_spacing=0.5))
        p.setPen(stat_text)
        p.drawText(QRectF(pad + 9.0, 18.0, 320.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status_line)

    if vis.show_match_meta:
        meta_str = "   ·   ".join(meta_parts(data, include_patch=True))
        p.setFont(mono_font(11, bold=False, letter_spacing=0.7))
        p.setPen(QColor(_TEXT_MUTED))
        p.drawText(QRectF(lw - pad - 330.0, 18.0, 330.0, 18.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, meta_str)

    # Left Hero Portrait (54x54 chamfered square)
    por_r = QRectF(pad, 52.0, 54.0, 54.0)
    por_p = _chamfer_path(por_r, 6.0)
    hero_ico = _load_local_image(data.hero_icon_path)
    p.save()
    p.setClipPath(por_p)
    if hero_ico is not None:
        side = min(hero_ico.width(), hero_ico.height())
        sx0 = (hero_ico.width() - side) // 2
        sy0 = (hero_ico.height() - side) // 2
        sq = hero_ico.copy(sx0, sy0, side, side)
        inset = max(0, min(6, side // 14))
        p.drawImage(por_r, sq.copy(inset, inset, side - inset * 2, side - inset * 2) if inset > 0 else sq)
    else:
        med = QRadialGradient(por_r.center(), 28.0)
        med.setColorAt(0.0, QColor("#0B5A68"))
        med.setColorAt(0.65, QColor("#081422"))
        med.setColorAt(1.0, QColor("#040B14"))
        p.fillRect(por_r, QBrush(med))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(10, 200, 185, 145), 1.25))
        p.drawPath(_chamfer_path(por_r.adjusted(4.0, 4.0, -4.0, -4.0), 4.0))
        hero_disp_m = (data.hero_name or "").strip()
        monogram = hero_disp_m[0] if hero_disp_m else ((data.hero_id or "H").strip()[:2].upper() or "H")
        p.setFont(cjk_heavy_font(22 if len(monogram) == 1 else 16))
        p.setPen(QColor(_GOLD_CREAM))
        p.drawText(por_r, Qt.AlignmentFlag.AlignCenter, monogram)
    p.restore()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(_GOLD_PRIMARY), 1.3))
    p.drawPath(por_p)

    # Right KDA + Grade/Score
    score, grade, mvp_badge = resolve_rating(data)
    has_rating = bool(vis.show_rating and score > 0.0 and grade)
    kda_anchor_r = 584.0 if has_rating else (lw - pad)

    kda_w = _measure_kda_width(data.kda, px=24)
    _draw_kda_inline(p, kda_anchor_r - kda_w, 52.0, 30.0, data.kda, px=24)
    parsed_kda = parse_kda(data.kda)
    p.setFont(mono_font(11, bold=False))
    p.setPen(QColor(_TEXT_MUTED))
    p.drawText(
        QRectF(kda_anchor_r - 130.0, 84.0, 130.0, 16.0),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        parsed_kda[3] if parsed_kda else "KDA",
    )
    left_limit_x = kda_anchor_r - max(kda_w, 120.0) - 14.0

    if has_rating:
        p.setPen(QPen(QColor(200, 170, 110, 110), 1.0))
        p.drawLine(QPointF(602.0, 54.0), QPointF(602.0, 102.0))
        _draw_rating_block(p, score, grade, mvp_badge, x=612.0, y=51.0, grade_px=31, score_px=15)

    # Hero name + Skin + Combo
    info_x = 88.0
    info_max_w = max(140.0, left_limit_x - info_x)
    hero_disp = hero_display_name(data)
    hf = cjk_heavy_font(26, letter_spacing=0.3)
    hfm = QFontMetricsF(hf)
    skin_txt = visible_skin_name(data) if vis.show_skin_name else ""
    hero_cap_w = info_max_w * (0.58 if skin_txt else 1.0)
    el_hero = hfm.elidedText(hero_disp, Qt.TextElideMode.ElideRight, max(96.0, hero_cap_w))
    p.setFont(hf)
    p.setPen(QColor(0, 0, 0, 200))
    p.drawText(QRectF(info_x, 51.5, info_max_w, 30.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)
    p.setPen(QColor(_GOLD_CREAM))
    p.drawText(QRectF(info_x, 50.0, info_max_w, 30.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_hero)

    if skin_txt:
        hero_actual_w = min(info_max_w - 72.0, hfm.horizontalAdvance(el_hero))
        skin_x = info_x + hero_actual_w + 12.0
        avail_skin_w = max(0.0, left_limit_x - skin_x)
        if avail_skin_w >= 64.0:
            sf = sans_font(12, bold=True, letter_spacing=0.2)
            el_skin = QFontMetricsF(sf).elidedText(f"SKIN · {skin_txt}", Qt.TextElideMode.ElideRight, avail_skin_w)
            p.setFont(sf)
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(QRectF(skin_x, 57.0, avail_skin_w, 19.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_skin)

    combo_txt, combo_col = _combo_line(data) if vis.show_combo_tag else ("", QColor(_GOLD_PRIMARY))
    if combo_txt:
        cf = sans_font(12, bold=True)
        el_combo = QFontMetricsF(cf).elidedText(combo_txt, Qt.TextElideMode.ElideRight, info_max_w)
        p.setFont(cf)
        p.setPen(combo_col)
        p.drawText(QRectF(info_x, 84.0, info_max_w, 19.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_combo)
    else:
        p.setFont(sans_font(11, bold=False))
        p.setPen(QColor(_GOLD_PRIMARY))
        p.drawText(QRectF(info_x, 84.0, info_max_w, 19.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "◈ 海克斯大乱斗 · ARAM MAYHEM")

    show_tel = bool(vis.show_stats or vis.show_combat_data)

    # Smoked-glass Augments Row
    augs = list(data.augments[:6])
    aug_icons = tuple(data.augment_icon_paths or ())
    aug_den = 6 if len(augs) == 6 else max(4, len(augs))
    aug_hdr_y = 128.0 if show_tel else 142.0
    aug_row_y = aug_hdr_y + 18.0
    aug_row_h = 50.0 if show_tel else 66.0
    p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(QRectF(pad, aug_hdr_y, 220.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "HEXTECH AUGMENTS")
    p.setPen(QColor(_CYAN_PRIMARY))
    p.drawText(
        QRectF(lw - pad - 80.0, aug_hdr_y, 80.0, 15.0),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        f"0{len(augs)} / 0{aug_den}" if augs else "00 / 04",
    )

    if not augs:
        _draw_empty_augments_box(p, QRectF(pad, aug_row_y, aw, aug_row_h))
    else:
        n = len(augs)
        agap = 6.0 if n >= 6 else 8.0
        apw = min(320.0, (aw - agap * (n - 1)) / float(n))
        ico_sz = 22.0 if n >= 6 else 24.0
        for idx, (aname, rar) in enumerate(augs):
            ar = QRectF(pad + idx * (apw + agap), aug_row_y, apw, aug_row_h)
            ico_p = aug_icons[idx] if idx < len(aug_icons) else ""
            _draw_augment_bar_modern(p, ar, aname, rar, ico_p, idx, style="smoked_glass", icon_sz=ico_sz, name_px=12)

    # Floating 6 Items Row
    items = list(data.item_entries[:6])
    item_hdr_y = 216.0 if show_tel else 262.0
    item_row_y = item_hdr_y + 20.0
    item_sz = 44.0 if show_tel else 52.0
    p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
    p.setPen(QColor(_GOLD_PRIMARY))
    p.drawText(QRectF(pad, item_hdr_y, 200.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "FINAL BUILD")
    p.setPen(QColor(_CYAN_PRIMARY))
    p.drawText(QRectF(lw - pad - 80.0, item_hdr_y, 80.0, 15.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"0{len(items)} / 06")

    if not items:
        _draw_empty_items_box(p, QRectF(pad, item_row_y, aw, 64.0))
    else:
        icw = aw / 6.0
        for idx in range(6):
            ix = pad + idx * icw + (icw - item_sz) * 0.5
            entry = items[idx] if idx < len(items) else None
            _draw_item_slot_modern(p, QRectF(ix, item_row_y, item_sz, item_sz), entry, idx, name_px=11, max_name_w=icw - 4.0)

    # Unified Translucent Glass Footer Deck
    if show_tel:
        deck_y = 324.0
        deck_h = 120.0
        deck_r = QRectF(pad, deck_y, aw, deck_h)
        deck_p = _chamfer_path(deck_r, 4.0)
        p.fillPath(deck_p, QColor(4, 11, 20, 192))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(200, 170, 110, 72), 1.0))
        p.drawPath(deck_p)

        has_stats, stat_cells = prepare_stat_items(data)
        combat = prepare_combat_summary(data)
        st_hdr_y = deck_y + 9.0
        st_top_y = deck_y + 28.0
        panel_h = deck_h - 36.0

        if vis.show_stats and vis.show_combat_data:
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(
                QRectF(pad + 14.0, st_hdr_y, 220.0, 15.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "FINAL STATS // 终局面板" if has_stats else "MATCH PROFILE // 对局摘要",
            )
            _draw_stats_panel_cells(p, QRectF(pad + 14.0, st_top_y, 336.0, panel_h), has_stats, stat_cells)

            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.drawLine(QPointF(386.0, st_hdr_y), QPointF(386.0, deck_y + deck_h - 10.0))

            cx, cw = 402.0, lw - pad - 14.0 - 402.0
            p.fillRect(QRectF(cx, st_hdr_y + 1.5, 3.0, 12.0), QColor(_CYAN_PRIMARY))
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_CYAN_PRIMARY))
            p.drawText(QRectF(cx + 8.0, st_hdr_y, 180.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA // 战绩")
            _draw_combat_panel_cells(p, QRectF(cx, st_top_y, cw, panel_h), combat)
        elif vis.show_stats:
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_GOLD_PRIMARY))
            p.drawText(
                QRectF(pad + 14.0, st_hdr_y, aw - 28.0, 15.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "FINAL STATS // 终局面板" if has_stats else "MATCH PROFILE // 对局摘要",
            )
            _draw_stats_panel_cells(p, QRectF(pad + 14.0, st_top_y, aw - 28.0, panel_h), has_stats, stat_cells)
        else:
            cx, cw = pad + 14.0, aw - 28.0
            p.fillRect(QRectF(cx, st_hdr_y + 1.5, 3.0, 12.0), QColor(_CYAN_PRIMARY))
            p.setFont(mono_font(10, bold=True, letter_spacing=1.0))
            p.setPen(QColor(_CYAN_PRIMARY))
            p.drawText(QRectF(cx + 8.0, st_hdr_y, 200.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "COMBAT DATA // 战绩")
            _draw_combat_panel_cells(p, QRectF(cx, st_top_y, cw, panel_h), combat)

    # Bottom baseline: Player ID pill (left) + Data engine tag
    pid_txt = vis.effective_player_name(data.player_name)
    patch_txt = (data.dataset_patch or "26.24").strip()
    if pid_txt:
        _draw_player_id_pill(p, pad, 451.0, pid_txt, max_w=270.0, font_px=11, dot_col=stat_accent)
        p.setFont(mono_font(9, bold=False, letter_spacing=1.1))
        p.setPen(QColor(_TEXT_FAINT))
        p.drawText(
            QRectF(pad + 280.0, 453.0, aw - 280.0, 16.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"HEXHELPER  ·  ARAM MAYHEM {patch_txt} DATA ENGINE",
        )
    else:
        p.setFont(mono_font(9, bold=False, letter_spacing=1.1))
        p.setPen(QColor(_TEXT_FAINT))
        p.drawText(
            QRectF(pad, 453.0, aw, 16.0),
            Qt.AlignmentFlag.AlignCenter,
            f"HEXHELPER  ·  ARAM MAYHEM {patch_txt} DATA ENGINE",
        )


# ---------------------------------------------------------------------------
# Unified 18-Template Registry & Supersampled Public Render Entrypoints
# ---------------------------------------------------------------------------


_TEMPLATE_PAINTERS: dict[
    str,
    Callable[[QPainter, MatchRecapData, RecapVisibilityOptions, float], None],
] = {
    **COLLECTOR_TEMPLATE_PAINTERS,
    **NEW_TEMPLATE_PAINTERS,
    "endfield_split": _render_endfield_split,
    "cinematic_banner": _render_cinematic_banner,
    "diagonal_hologram": _render_diagonal_hologram,
    "editorial_glass": _render_editorial_glass,
}


from hex_helper.ui.recap_percentile_badge import stamp_recap_percentile_badge


def _stamp_percentile_for_recap(
    img: QImage,
    data: MatchRecapData,
    spec: Any,
    vis: RecapVisibilityOptions,
    base_w: float,
    base_h: float,
) -> QImage:
    dur_min = max(1.0, float(data.duration_s or 0) / 60.0) if int(data.duration_s or 0) >= 60 else 0.0
    return stamp_recap_percentile_badge(
        img,
        hero_id=str(data.hero_id or ""),
        dpm=(float(data.damage_dealt or 0) / dur_min) if dur_min > 0.0 else 0.0,
        dtpm=(float(data.damage_taken or 0) / dur_min) if dur_min > 0.0 else 0.0,
        hspm=(float(data.heal_and_shield or 0) / dur_min) if dur_min > 0.0 else 0.0,
        template_id=spec.id,
        enabled=bool(getattr(vis, "show_percentile_badge", True)),
        logical_width=base_w,
        logical_height=base_h,
    )


def render_match_recap_image(
    data: MatchRecapData,
    width: int | None = None,
    height: int | None = None,
    *,
    template: str = DEFAULT_RECAP_TEMPLATE,
    visibility: RecapVisibilityOptions | None = None,
    pixel_scale: int | None = None,
) -> QImage:
    """Render a LOL V16.23 match recap card at 2x/3x DPR (default) or explicit pixel geometry."""
    ensure_recap_fonts_loaded()
    spec = get_recap_template_spec(template)
    vis = visibility if visibility is not None else RecapVisibilityOptions()
    raw_scale = pixel_scale if pixel_scale is not None else vis.render_scale
    eff_scale = 3 if int(raw_scale or 2) == 3 else 2

    base_w = float(spec.logical_width)
    base_h = float(spec.logical_height)
    painter_fn = _TEMPLATE_PAINTERS[spec.id]

    if width is None and height is None:
        phys_w = int(round(base_w * eff_scale))
        phys_h = int(round(base_h * eff_scale))
        img = QImage(phys_w, phys_h, QImage.Format.Format_ARGB32)
        img.setDevicePixelRatio(float(eff_scale))
        img.fill(QColor(_BG_DARK_START))

        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # Qt scales QPainter automatically by img.devicePixelRatio(); render directly in logical coords.
        painter_fn(p, data, vis, float(eff_scale))
        p.end()
        return _stamp_percentile_for_recap(img, data, spec, vis, base_w, base_h)

    w = max(320, int(width)) if width is not None else spec.logical_width
    h = max(220, int(height)) if height is not None else spec.logical_height
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(_BG_DARK_START))

    scale = min(w / base_w, h / base_h)
    offset_x = (w - base_w * scale) * 0.5
    offset_y = (h - base_h * scale) * 0.5

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    if abs(offset_x) > 1e-4 or abs(offset_y) > 1e-4:
        p.translate(offset_x, offset_y)
    if abs(scale - 1.0) > 1e-4:
        p.scale(scale, scale)

    painter_fn(p, data, vis, max(1.0, scale))
    p.end()
    return _stamp_percentile_for_recap(img, data, spec, vis, base_w, base_h)


def copy_recap_to_clipboard(
    data: MatchRecapData,
    width: int | None = None,
    height: int | None = None,
    *,
    template: str = DEFAULT_RECAP_TEMPLATE,
    visibility: RecapVisibilityOptions | None = None,
    pixel_scale: int | None = None,
) -> QImage:
    """Render match recap image and immediately copy full-resolution QImage to clipboard."""
    img = render_match_recap_image(
        data,
        width=width,
        height=height,
        template=template,
        visibility=visibility,
        pixel_scale=pixel_scale,
    )
    cb = QGuiApplication.clipboard()
    if cb is not None and not img.isNull():
        cb.setImage(img)
    return img


def __getattr__(name: str):
    """PEP 562 lazy re-export for UI dialogs to avoid circular imports with recap_dialog."""
    if name in {"MatchRecapDialog", "RecapVisibilitySettingsDialog", "RecapVisibilityEditorWidget"}:
        from hex_helper.ui import recap_dialog

        return getattr(recap_dialog, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
