"""Pure-stdlib release notes storage and post-update What's New gating (DL-10 safe)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

PENDING_UPDATE_NOTES_FILENAME = "pending_update_notes.json"
CACHED_RELEASE_NOTES_FILENAME = "cached_release_notes.json"
BUNDLED_RELEASE_NOTES_PATH = (
    Path(__file__).resolve().parents[1] / "assets" / "release_notes.json"
)

_VER_NUM_RE = re.compile(r"\d+")


def normalize_version_str(version: str | None) -> str:
    """Strip leading 'v' and optional '+build' metadata from a version string."""
    raw = str(version or "").strip()
    if raw.lower().startswith("v"):
        raw = raw[1:]
    if "+" in raw:
        raw = raw.split("+", 1)[0]
    return raw.strip()


def _parse_version_tuple(version: str | None) -> tuple[int, ...] | None:
    norm = normalize_version_str(version)
    if not norm:
        return None
    parts = [int(x) for x in _VER_NUM_RE.findall(norm)]
    if not parts:
        return None
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_version_newer(current_version: str, previous_version: str) -> bool:
    """Return True iff current_version is strictly greater than previous_version."""
    cur_t = _parse_version_tuple(current_version)
    prev_t = _parse_version_tuple(previous_version)
    if cur_t is None or prev_t is None:
        return False
    max_len = max(len(cur_t), len(prev_t))
    cur_pad = cur_t + (0,) * (max_len - len(cur_t))
    prev_pad = prev_t + (0,) * (max_len - len(prev_t))
    return cur_pad > prev_pad


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_pending_update_notes(
    data_dir: Path,
    version: str,
    changelog: str,
    *,
    source: str = "updater",
) -> None:
    """Persist server changelog before launching installer so post-update launch displays immediately."""
    ver = normalize_version_str(version)
    text = str(changelog or "").strip()
    if not ver or not text:
        return
    _atomic_write_json(
        Path(data_dir) / PENDING_UPDATE_NOTES_FILENAME,
        {"version": ver, "changelog": text, "source": str(source or "updater")},
    )


def has_pending_update_notes_for(data_dir: Path, current_version: str) -> bool:
    """Return True if a non-empty pending changelog matches current_version."""
    cur = normalize_version_str(current_version)
    if not cur:
        return False
    data = _read_json_dict(Path(data_dir) / PENDING_UPDATE_NOTES_FILENAME)
    return (
        normalize_version_str(data.get("version")) == cur
        and bool(str(data.get("changelog") or "").strip())
    )


def load_bundled_release_notes(
    version: str,
    *,
    asset_path: Path | None = None,
) -> tuple[str, str]:
    """Return (title, text) from bundled release_notes.json for version, or ('', '')."""
    ver = normalize_version_str(version)
    if not ver:
        return "", ""
    data = _read_json_dict(asset_path or BUNDLED_RELEASE_NOTES_PATH)
    notes = data.get("notes")
    if not isinstance(notes, dict):
        return "", ""
    entry = notes.get(ver)
    if not isinstance(entry, dict):
        return "", ""
    title = str(entry.get("title") or f"HexHelper v{ver} 更新公告").strip()
    raw_lines = entry.get("lines")
    if isinstance(raw_lines, list):
        text = "\n".join(str(x).strip() for x in raw_lines if str(x).strip())
    else:
        text = str(entry.get("changelog") or "").strip()
    return (title, text) if text else ("", "")


def resolve_release_notes(
    data_dir: Path,
    current_version: str,
    *,
    consume_pending: bool = False,
    asset_path: Path | None = None,
) -> tuple[str, str, str]:
    """Return (title, text, source) preferring pending server notes -> cached server notes -> bundled notes."""
    cur = normalize_version_str(current_version)
    default_title = f"HexHelper v{cur} 更新公告" if cur else "HexHelper 更新公告"
    d_dir = Path(data_dir)
    pending_path = d_dir / PENDING_UPDATE_NOTES_FILENAME
    cached_path = d_dir / CACHED_RELEASE_NOTES_FILENAME

    pending = _read_json_dict(pending_path)
    p_ver = normalize_version_str(pending.get("version"))
    p_text = str(pending.get("changelog") or "").strip()
    if p_ver and p_ver == cur and p_text:
        _atomic_write_json(
            cached_path,
            {"version": cur, "title": default_title, "changelog": p_text},
        )
        if consume_pending:
            try:
                pending_path.unlink(missing_ok=True)
            except OSError:
                pass
        return default_title, p_text, "pending"

    if consume_pending and pending_path.is_file() and p_ver and is_version_newer(cur, p_ver):
        try:
            pending_path.unlink(missing_ok=True)
        except OSError:
            pass

    cached = _read_json_dict(cached_path)
    c_ver = normalize_version_str(cached.get("version"))
    c_text = str(cached.get("changelog") or "").strip()
    if c_ver == cur and c_text:
        return str(cached.get("title") or default_title), c_text, "cached"

    b_title, b_text = load_bundled_release_notes(cur, asset_path=asset_path)
    if b_text:
        return b_title or default_title, b_text, "bundled"

    return default_title, "", "none"


def should_show_whats_new(
    last_seen_version: str | None,
    current_version: str,
    *,
    has_pending_notes: bool = False,
    first_run_completed: bool = True,
) -> bool:
    """Show only after upgrading from an older version (never on brand-new fresh installs)."""
    cur = normalize_version_str(current_version)
    prev = normalize_version_str(last_seen_version)
    if not cur:
        return False
    if prev == cur:
        return False
    if has_pending_notes:
        return True
    if not prev:
        # Existing pre-feature users have first_run_completed=True; fresh installs have False.
        return bool(first_run_completed)
    return is_version_newer(cur, prev)
