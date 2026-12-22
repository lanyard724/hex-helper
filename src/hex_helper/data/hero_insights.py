"""Bundled hero skill-order mechanics baseline and recap percentile reader (leaf module)."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BUNDLED_RECAP_PERCENTILES_PATH: Path = (
    Path(__file__).resolve().parents[1] / "assets" / "hero_recap_percentiles.json"
)
BUNDLED_HERO_SKILL_ORDERS_PATH: Path = (
    Path(__file__).resolve().parents[1] / "assets" / "hero_skill_orders.json"
)

_PERCENTILE_ANCHORS: tuple[tuple[str, float], ...] = (
    ("p05", 5.0),
    ("p10", 10.0),
    ("p25", 25.0),
    ("p50", 50.0),
    ("p75", 75.0),
    ("p90", 90.0),
    ("p95", 95.0),
)
_DIMENSIONS: tuple[str, ...] = ("dpm", "dtpm", "hspm")


@dataclass(frozen=True)
class HeroSkillOrder:
    hero_id: str
    name: str
    max_order: str
    priority: str
    early_6: tuple[str, ...]
    note: str
    is_special: bool


@dataclass(frozen=True)
class RecapPercentileSummary:
    hero_id: str
    has_dpm: bool
    dpm_pct: int | None
    has_dtpm: bool
    dtpm_pct: int | None
    has_hspm: bool
    hspm_pct: int | None
    headline: str


def _load_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to parse %s: %s", path, exc)
        return {}
    return raw if isinstance(raw, dict) else {}


@lru_cache(maxsize=1)
def _load_hero_skill_orders_raw() -> dict[str, Any]:
    return _load_json_object(BUNDLED_HERO_SKILL_ORDERS_PATH)


@lru_cache(maxsize=1)
def _load_recap_percentiles_raw() -> dict[str, Any]:
    return _load_json_object(BUNDLED_RECAP_PERCENTILES_PATH)


def _extract_valid_anchors(block: Any) -> list[tuple[float, float]] | None:
    if not isinstance(block, dict):
        return None
    anchors: list[tuple[float, float]] = []
    prev_val = -1.0
    for key, pct in _PERCENTILE_ANCHORS:
        raw_val = block.get(key)
        if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
            return None
        val = float(raw_val)
        if not math.isfinite(val) or val <= 0.0 or val < prev_val:
            return None
        anchors.append((val, pct))
        prev_val = val
    return anchors


def _has_dimension_data(raw: dict[str, Any], hero_entry: dict[str, Any], dim: str) -> bool:
    if raw.get(f"has_{dim}") is not True:
        return False
    if hero_entry.get(f"has_{dim}") is not True:
        return False
    return _extract_valid_anchors(hero_entry.get(dim)) is not None


def _interpolate_percentile(value: float, block: Any) -> int | None:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0.0:
        return None
    anchors = _extract_valid_anchors(block)
    if not anchors:
        return None

    v_05, p_05 = anchors[0]
    if value <= v_05:
        raw_pct = p_05 * (value / v_05)
        return max(1, min(5, int(round(raw_pct))))

    for i in range(1, len(anchors)):
        v_lo, p_lo = anchors[i - 1]
        v_hi, p_hi = anchors[i]
        if value <= v_hi:
            if v_hi <= v_lo:
                return max(1, min(99, int(round(p_hi))))
            ratio = (value - v_lo) / (v_hi - v_lo)
            raw_pct = p_lo + (p_hi - p_lo) * ratio
            return max(1, min(99, int(round(raw_pct))))

    v_90, p_90 = anchors[-2]
    v_95, p_95 = anchors[-1]
    if v_95 > v_90:
        raw_pct = p_95 + (p_95 - p_90) * ((value - v_95) / (v_95 - v_90))
    else:
        raw_pct = p_95
    return max(95, min(99, int(round(raw_pct))))


def get_hero_skill_order(hero_id: str | int) -> HeroSkillOrder | None:
    """Return bundled skill-order mechanics baseline, or None if missing/hidden."""
    hid = str(hero_id).strip()
    if not hid:
        return None
    raw = _load_hero_skill_orders_raw()
    heroes = raw.get("heroes")
    if not isinstance(heroes, dict):
        return None
    entry = heroes.get(hid)
    if not isinstance(entry, dict):
        return None
    max_order_raw = entry.get("max_order")
    if not isinstance(max_order_raw, str):
        return None
    max_order = max_order_raw.strip()
    if not max_order:
        return None

    early_raw = entry.get("early_6")
    early_6 = (
        tuple(str(step).strip() for step in early_raw if str(step).strip())
        if isinstance(early_raw, (list, tuple))
        else ()
    )
    priority_raw = entry.get("priority")
    note_raw = entry.get("note")
    return HeroSkillOrder(
        hero_id=hid,
        name=str(entry.get("name") or "").strip(),
        max_order=max_order,
        priority=str(priority_raw or "").strip(),
        early_6=early_6,
        note=str(note_raw or "").strip(),
        is_special=bool(entry.get("is_special", False)),
    )


def has_recap_percentile_data() -> bool:
    """Return True iff at least one dimension is flagged ready and backed by valid hero anchors (DL-07)."""
    raw = _load_recap_percentiles_raw()
    heroes = raw.get("heroes")
    if not isinstance(heroes, dict) or not heroes:
        return False
    for dim in _DIMENSIONS:
        if raw.get(f"has_{dim}") is not True:
            continue
        for entry in heroes.values():
            if isinstance(entry, dict) and _has_dimension_data(raw, entry, dim):
                return True
    return False


def compute_recap_percentiles(
    hero_id: str | int,
    *,
    dpm: float,
    dtpm: float = 0.0,
    hspm: float = 0.0,
) -> RecapPercentileSummary | None:
    """Compute per-dimension percentiles strictly for available, positive metrics (DL-07)."""
    hid = str(hero_id).strip()
    if not hid:
        return None
    raw = _load_recap_percentiles_raw()
    heroes = raw.get("heroes")
    if not isinstance(heroes, dict):
        return None
    entry = heroes.get(hid)
    if not isinstance(entry, dict):
        return None

    dpm_pct = (
        _interpolate_percentile(float(dpm), entry.get("dpm"))
        if _has_dimension_data(raw, entry, "dpm") and dpm is not None and not isinstance(dpm, bool) and float(dpm) > 0.0
        else None
    )
    dtpm_pct = (
        _interpolate_percentile(float(dtpm), entry.get("dtpm"))
        if _has_dimension_data(raw, entry, "dtpm") and dtpm is not None and not isinstance(dtpm, bool) and float(dtpm) > 0.0
        else None
    )
    hspm_pct = (
        _interpolate_percentile(float(hspm), entry.get("hspm"))
        if _has_dimension_data(raw, entry, "hspm") and hspm is not None and not isinstance(hspm, bool) and float(hspm) > 0.0
        else None
    )

    if dpm_pct is None and dtpm_pct is None and hspm_pct is None:
        return None

    if dpm_pct is not None:
        headline = f"输出超过同英雄 {dpm_pct}% 玩家"
    elif dtpm_pct is not None:
        headline = f"承伤超过同英雄 {dtpm_pct}% 玩家"
    else:
        headline = f"治疗护盾超过同英雄 {hspm_pct}% 玩家"

    return RecapPercentileSummary(
        hero_id=hid,
        has_dpm=dpm_pct is not None,
        dpm_pct=dpm_pct,
        has_dtpm=dtpm_pct is not None,
        dtpm_pct=dtpm_pct,
        has_hspm=hspm_pct is not None,
        hspm_pct=hspm_pct,
        headline=headline,
    )
