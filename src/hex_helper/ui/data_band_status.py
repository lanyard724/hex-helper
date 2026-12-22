"""Single-source-of-truth (SSOT) pure resolvers for split high-band status in UI surfaces."""

from __future__ import annotations

from typing import Any

_HIGH_BAND_MODES: frozenset[str] = frozenset({"high", "blended"})

HIGH_BAND_BETA_WARNING_TITLE = "高分模式 (Beta) 实验性风险提示"
HIGH_BAND_BETA_WARNING_BODY = (
    "高分模式（Beta）基于 HexHelper 玩家社区真实高分段样本（个人非躺赢高分样本与高均分整局）独立训练生成，默认处于关闭状态。\n\n"
    "1. 当前仍处于实验验证期，覆盖英雄数量随每日对局持续扩充；\n"
    "2. 若本局所用英雄暂未满足高分有效样本门槛，客户端与 AI 参谋将实时自动回退至全量常态出装，绝不虚构凑数；\n"
    "3. 建议仅在高节奏对抗或尝试高分段节奏打法时开启，确认后可随时取消勾选恢复默认。"
)

_LOOKUP_HINT_FULL: tuple[str, str, str] = (
    "✓ 支持高分 Top5%",
    "#0AC8B9",
    "当前数据集已载入高分海克斯与出装统计，可按需切换均衡或高分模式",
)
_LOOKUP_HINT_AUGMENTS_ONLY: tuple[str, str, str] = (
    "仅高分海克斯 · 出装全量",
    "#FBBF24",
    "当前数据集仅包含高分海克斯统计，局内出装计算已自动回退全量数据",
)
_LOOKUP_HINT_ALL_RANK: tuple[str, str, str] = (
    "当前版本全量数据",
    "#A09B8C",
    "当前数据集未提供 bands/high 高分分段，计算时自动使用全量数据",
)

_DRAWER_NOTICE_NONE: tuple[bool, str, str] = (
    True,
    "⚠ 当前补丁无前5%统计，已自动回退全量数据",
    "当前补丁缺少 bands/high 前 5% 高分分段统计，出装/海克斯计算已自动回退至全量数据",
)
_DRAWER_NOTICE_AUGMENTS_ONLY: tuple[bool, str, str] = (
    True,
    "⚠ 当前补丁仅含高分海克斯，出装已回退全量数据",
    "当前补丁仅包含高分海克斯统计，局内出装与核心件计算已自动回退至全量数据",
)
_DRAWER_NOTICE_HIDDEN: tuple[bool, str, str] = (False, "", "")


def _resolve_legacy_high_flag(store: Any) -> bool:
    band_fn = getattr(store, "has_high_band", None)
    if callable(band_fn):
        return bool(band_fn())
    desc = getattr(store, "descriptor", None)
    if desc is not None:
        return bool(getattr(desc, "bands", False))
    return False


def resolve_store_high_flags(store: Any) -> tuple[bool, bool]:
    """Resolve ``(has_high_augments, has_high_items)`` with duck-typed legacy fallback."""
    if store is None:
        return (False, False)

    aug_fn = getattr(store, "has_high_augments", None)
    items_fn = getattr(store, "has_high_items", None)
    if callable(aug_fn) and callable(items_fn):
        return (bool(aug_fn()), bool(items_fn()))

    legacy_high = _resolve_legacy_high_flag(store)
    has_aug = bool(aug_fn()) if callable(aug_fn) else legacy_high
    has_items = bool(items_fn()) if callable(items_fn) else legacy_high
    return (has_aug, has_items)


def resolve_lookup_band_hint(store: Any) -> tuple[str, str, str]:
    """Return ``(text, hex_color, tooltip)`` for LookupWindow's data-band hint label."""
    has_aug, has_items = resolve_store_high_flags(store)
    if has_aug and has_items:
        return _LOOKUP_HINT_FULL
    if has_aug:
        return _LOOKUP_HINT_AUGMENTS_ONLY
    return _LOOKUP_HINT_ALL_RANK


def resolve_drawer_band_notice(
    band_mode: str,
    has_high_band: bool,
    has_high_items: bool | None = None,
) -> tuple[bool, str, str]:
    """Return ``(visible, text, tooltip)`` for EdgeBuildDrawer's fallback notice label."""
    items_ready = bool(has_high_band) if has_high_items is None else bool(has_high_items)
    raw = str(band_mode or "all").strip().lower()
    if raw not in _HIGH_BAND_MODES:
        return _DRAWER_NOTICE_HIDDEN
    if not has_high_band:
        return _DRAWER_NOTICE_NONE
    if not items_ready:
        return _DRAWER_NOTICE_AUGMENTS_ONLY
    return _DRAWER_NOTICE_HIDDEN


def resolve_champ_select_band_header(
    ver_prefix: str,
    band_mode: str,
    store: Any,
) -> tuple[str, str, str]:
    """Return ``(text, style_sheet, tooltip)`` for ChampSelectOverlay's header patch label."""
    prefix = str(ver_prefix or "").strip()
    eff_band = str(band_mode or "all").strip().lower()
    if eff_band == "high_beta":
        txt = f"{prefix} · Beta(选人全量)" if prefix else "Beta(选人全量)"
        return (
            txt,
            "color: #A09B8C; font-size: 10px; font-weight: bold;",
            "高分模式（Beta）仅影响局内达标英雄出装，选人胜率与海克斯维持全量数据",
        )
    if eff_band not in _HIGH_BAND_MODES:
        return (prefix, "color: #C8AA6E; font-size: 11px;", "")

    has_aug, has_items = resolve_store_high_flags(store)
    if not has_aug:
        fb_txt = f"{prefix} · 无前5%统计已回退全量" if prefix else "无前5%统计已回退全量"
        return (
            fb_txt,
            "color: #FDE68A; font-size: 10px; font-weight: bold;",
            "当前补丁暂无高分前 5% 分段统计，已自动回退使用全量对局数据",
        )

    band_cn = "高分5%" if eff_band == "high" else "均衡高分"
    hi_txt = f"{prefix} · {band_cn}" if prefix else band_cn
    hi_css = "color: #0AC8B9; font-size: 11px; font-weight: bold;"
    if not has_items:
        return (
            hi_txt,
            hi_css,
            "选人及海克斯基于高分分段统计，局内出装自动回退全量数据",
        )
    return (hi_txt, hi_css, "当前选人胜率与推荐基于高分分段统计")


def resolve_hero_high_band_badge(
    store: Any,
    hero_id: str | int,
    *,
    beta_enabled: bool,
    band_mode: str = "all",
) -> tuple[bool, str, str, str]:
    """Return (visible, text, style_sheet, tooltip) for hero-level Beta high-band overlay status."""
    _ = band_mode
    if not beta_enabled:
        return (False, "", "", "")
    hid = str(hero_id or "").strip()
    samples = 0
    if store is not None and hid:
        fn = getattr(store, "get_high_band_hero_sample_count", None)
        if callable(fn):
            try:
                samples = max(0, int(fn(hid) or 0))
            except (TypeError, ValueError):
                samples = 0
    if samples > 0:
        return (
            True,
            f"Beta · 自研高分（样本 {samples}）",
            "color: #0AC8B9; font-size: 10px; font-weight: bold;",
            f"当前英雄已启用自研高分出装叠加（有效样本 {samples} 场，低样本区间平滑融合全量）",
        )
    return (
        True,
        "⚠ 该英雄高分样本积累中 · 已回退全量",
        "color: #FDE68A; font-size: 10px; font-weight: bold;",
        "当前英雄尚未达到高分有效样本门槛，局内推荐与 AI 参谋已自动回退全量常态数据",
    )
