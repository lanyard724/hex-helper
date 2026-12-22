"""Isolated incremental sync and SHA-256 verification loader for flywheel high-band overlays."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
from typing import Any, Callable

import httpx

from hex_helper.data.dataset_sync import atomic_write_bytes, sha256_bytes

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OverlaySyncResult:
    """Result summary for syncing one patch/mode high-band flywheel overlay."""

    ok: bool
    skipped: bool = False
    reason: str = ""
    overlay_version: str = ""
    heroes_covered: int = 0
    files_updated: int = 0


@dataclass(frozen=True)
class LoadedHighOverlay:
    """Verified on-disk high-band overlay payload (isolated from upstream dataset files)."""

    overlay_version: str
    hero_sample_counts: dict[str, int] = field(default_factory=dict)
    item_recs_raw: dict[str, Any] = field(default_factory=dict)
    core_builds_raw: dict[str, Any] = field(default_factory=dict)
    augment_items_raw: dict[str, Any] = field(default_factory=dict)


def _normalize_mode(mode: str) -> str:
    return "first-prismatic" if str(mode or "").strip().lower() == "first-prismatic" else "normal"


def load_verified_high_overlay(overlay_dir: Path) -> LoadedHighOverlay | None:
    """Load and SHA-256-verify a local flywheel overlay directory; return None if absent or invalid."""
    root = Path(overlay_dir)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None

    files_meta = manifest.get("files")
    if not isinstance(files_meta, dict) or not files_meta:
        return None

    parsed_files: dict[str, Any] = {}
    for fname, meta in files_meta.items():
        if not isinstance(fname, str) or "/" in fname or "\\" in fname or ".." in fname:
            return None
        if not isinstance(meta, dict):
            return None
        expected_sha = str(meta.get("sha256") or "").strip().lower()
        target = root / fname
        if not target.is_file() or not expected_sha:
            return None
        try:
            raw = target.read_bytes()
        except OSError:
            return None
        if sha256_bytes(raw).lower() != expected_sha:
            logger.warning("Flywheel overlay SHA-256 mismatch for %s; ignoring overlay", target)
            return None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except ValueError:
            return None
        parsed_files[fname] = parsed

    raw_counts = manifest.get("hero_sample_counts")
    hero_counts: dict[str, int] = {}
    if isinstance(raw_counts, dict):
        for hid, cnt in raw_counts.items():
            try:
                c_val = int(cnt)
            except (TypeError, ValueError):
                continue
            if c_val > 0 and str(hid).strip():
                hero_counts[str(hid).strip()] = c_val

    return LoadedHighOverlay(
        overlay_version=str(manifest.get("overlay_version") or "").strip()[:64],
        hero_sample_counts=hero_counts,
        item_recs_raw=parsed_files.get("hero_item_recommendations.json")
        if isinstance(parsed_files.get("hero_item_recommendations.json"), dict)
        else {},
        core_builds_raw=parsed_files.get("core_builds.json")
        if isinstance(parsed_files.get("core_builds.json"), dict)
        else {},
        augment_items_raw=parsed_files.get("hero_augment_items.json")
        if isinstance(parsed_files.get("hero_augment_items.json"), dict)
        else {},
    )


class FlywheelOverlaySyncer:
    """Non-blocking SHA-256 verified downloader for isolated /v1/updates/flywheel-overlay/ files."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        base_url: str = "",
        proxy_url: str = "",
        timeout_s: float = 8.0,
        fetcher: Callable[..., Any] | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.proxy_url = str(proxy_url or "").strip()
        self.timeout_s = max(1.0, float(timeout_s))
        self._fetcher = fetcher

    def _get(self, url: str) -> tuple[int, bytes]:
        if self._fetcher is not None:
            res = self._fetcher(url)
            if isinstance(res, tuple) and len(res) >= 2:
                return int(res[0]), bytes(res[1])
            return 200, bytes(res)
        with httpx.Client(
            proxy=self.proxy_url or None,
            timeout=self.timeout_s,
            follow_redirects=True,
        ) as client:
            resp = client.get(url)
            return int(resp.status_code), bytes(resp.content or b"")

    def sync_high_overlay(self, patch: str, mode: str = "normal") -> OverlaySyncResult:
        """Fetch manifest & verify each high-band overlay JSON file for one (patch, mode)."""
        if not self.base_url:
            return OverlaySyncResult(ok=True, skipped=True, reason="no_base_url")
        clean_patch = str(patch or "").strip()
        if not clean_patch:
            return OverlaySyncResult(ok=True, skipped=True, reason="no_patch")
        mode_norm = _normalize_mode(mode)
        prefix = f"{self.base_url}/v1/updates/flywheel-overlay/{clean_patch}/{mode_norm}/high"

        try:
            code, raw_manifest = self._get(f"{prefix}/manifest.json")
        except Exception as exc:
            logger.debug("Flywheel overlay manifest fetch failed (%s): %s", prefix, exc)
            return OverlaySyncResult(ok=False, skipped=True, reason="fetch_error")
        if code == 404:
            return OverlaySyncResult(ok=True, skipped=True, reason="not_found")
        if code != 200:
            return OverlaySyncResult(ok=False, skipped=True, reason=f"http_{code}")

        try:
            manifest = json.loads(raw_manifest.decode("utf-8"))
        except ValueError:
            return OverlaySyncResult(ok=False, skipped=True, reason="invalid_manifest_json")
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
            return OverlaySyncResult(ok=False, skipped=True, reason="invalid_manifest_schema")

        target_dir = self.cache_dir / "flywheel_overlay" / clean_patch / mode_norm / "high"
        version = str(manifest.get("overlay_version") or "").strip()[:64]
        local_manifest = load_verified_high_overlay(target_dir)
        if local_manifest is not None and version and local_manifest.overlay_version == version:
            return OverlaySyncResult(
                ok=True,
                skipped=True,
                reason="up_to_date",
                overlay_version=version,
                heroes_covered=len(local_manifest.hero_sample_counts),
            )

        updated = 0
        staged: list[tuple[str, bytes]] = []
        for fname, meta in manifest["files"].items():
            if not isinstance(fname, str) or "/" in fname or "\\" in fname or ".." in fname:
                return OverlaySyncResult(ok=False, skipped=True, reason="unsafe_file_name")
            expected_sha = str((meta or {}).get("sha256") or "").strip().lower()
            if not expected_sha:
                return OverlaySyncResult(ok=False, skipped=True, reason="missing_sha256")
            try:
                f_code, f_bytes = self._get(f"{prefix}/{fname}")
            except Exception as exc:
                logger.debug("Flywheel overlay file fetch failed (%s): %s", fname, exc)
                return OverlaySyncResult(ok=False, skipped=True, reason="file_fetch_error")
            if f_code != 200:
                return OverlaySyncResult(ok=False, skipped=True, reason=f"file_http_{f_code}")
            if sha256_bytes(f_bytes).lower() != expected_sha:
                return OverlaySyncResult(ok=False, skipped=True, reason="sha256_mismatch")
            staged.append((fname, f_bytes))

        target_dir.mkdir(parents=True, exist_ok=True)
        for fname, f_bytes in staged:
            atomic_write_bytes(target_dir / fname, f_bytes)
            updated += 1
        atomic_write_bytes(target_dir / "manifest.json", raw_manifest)

        raw_counts = manifest.get("hero_sample_counts")
        heroes_cov = sum(1 for v in raw_counts.values() if int(v or 0) > 0) if isinstance(raw_counts, dict) else 0
        return OverlaySyncResult(
            ok=True,
            skipped=False,
            reason="updated",
            overlay_version=version,
            heroes_covered=heroes_cov,
            files_updated=updated,
        )
