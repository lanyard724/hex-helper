"""Bundled Augment Short Mechanics database loader (zero-network runtime)."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

BUNDLED_MECHANICS_PATH: Path = (
    Path(__file__).resolve().parents[1] / "assets" / "augment_short_mechanics.json"
)
_TRAILING_TRUNC_CHARS = "，、。./+-（( "


@lru_cache(maxsize=1)
def get_augment_short_mechanics_map() -> dict[str, str]:
    """Load bundled augment_short_mechanics.json once and return {augment_id: short_mechanic}."""
    if not BUNDLED_MECHANICS_PATH.exists():
        logger.warning("Bundled augment short mechanics file not found: %s", BUNDLED_MECHANICS_PATH)
        return {}
    try:
        raw = json.loads(BUNDLED_MECHANICS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to parse %s: %s", BUNDLED_MECHANICS_PATH, exc)
        return {}
    raw_map = raw.get("mechanics") if isinstance(raw, dict) else None
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, str] = {}
    for raw_aid, raw_text in raw_map.items():
        aid = str(raw_aid or "").strip()
        text = str(raw_text or "").strip()
        if aid and text:
            out[aid] = text
    return out


def get_augment_short_mechanic(augment_id: str | int, *, max_len: int = 18) -> str:
    """Return concise mechanism text for an augment ID, cleanly truncated to max_len."""
    if max_len <= 0:
        return ""
    aid = str(augment_id or "").strip()
    if not aid:
        return ""
    text = get_augment_short_mechanics_map().get(aid, "")
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    truncated = text[:max_len]
    cleaned = truncated.rstrip(_TRAILING_TRUNC_CHARS)
    return cleaned if cleaned else truncated
