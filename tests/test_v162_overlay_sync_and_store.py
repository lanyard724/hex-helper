from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.data.overlay_sync import FlywheelOverlaySyncer, load_verified_high_overlay
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore


def _w(p: Path, obj: object) -> str:
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    p.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_store_self_high_overlay_applies_only_to_qualified_hero_and_never_touches_upstream(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    ds_dir = cache_dir / "datasets" / "16.23" / "normal"
    _w(ds_dir / "heroes.json", {
        "99": {"name": "拉克丝", "title": "光辉女郎", "games": 5000, "wins": 2600, "win_rate": 0.52},
        "103": {"name": "阿狸", "title": "九尾妖狐", "games": 5000, "wins": 2500, "win_rate": 0.50},
    })
    _w(ds_dir / "augments.json", {"1002": {"name": "尖端发明家", "rarity": "gold"}})
    _w(ds_dir / "hero_augments.json", {"99": {"1002": {"games": 500, "wins": 260, "win_rate": 0.52}}})
    _w(ds_dir / "hero_spells.json", {})
    _w(ds_dir / "core_builds.json", {"99": [{"items": ["3118", "4628"], "ordered": True, "games": 1000, "wins": 500, "win": 0.50, "pick": 0.4}]})
    _w(ds_dir / "hero_augment_items.json", {})
    _w(ds_dir / "hero_item_recommendations.json", {
        "99": {"3118": {"games": 1000, "wins": 500, "win_rate": 0.50}},
        "103": {"3118": {"games": 1000, "wins": 500, "win_rate": 0.50}},
    })
    _w(ds_dir / "item_metadata.json", {})

    ov_dir = cache_dir / "flywheel_overlay" / "16.23" / "normal" / "high"
    # Also place native upstream bands/high hero/augments on disk -> high_beta must NOT leak them (DL-07)
    _w(ds_dir / "bands" / "high" / "heroes.json", {
        "99": {"name": "拉克丝", "title": "光辉女郎", "games": 5000, "wins": 4000, "win_rate": 0.80},
        "103": {"name": "阿狸", "title": "九尾妖狐", "games": 5000, "wins": 4000, "win_rate": 0.80},
    })
    _w(ds_dir / "bands" / "high" / "hero_augments.json", {
        "99": {"1002": {"games": 500, "wins": 400, "win_rate": 0.80}},
    })
    f_shas = {
        "hero_item_recommendations.json": {"sha256": _w(ov_dir / "hero_item_recommendations.json", {
            "99": {"6655": {"games": 60, "wins": 42, "win_rate": 0.70}},
        })},
        "core_builds.json": {"sha256": _w(ov_dir / "core_builds.json", {
            "99": [{"items": ["6655", "4645"], "ordered": True, "games": 60, "wins": 42, "win": 0.70, "pick": 0.6}],
        })},
        "hero_augment_items.json": {"sha256": _w(ov_dir / "hero_augment_items.json", {
            "99": {
                "1002": {
                    "baseline": {"games": 30, "wins": 18},
                    "items": [
                        {
                            "item": "6655",
                            "games": 20,
                            "wins": 15,
                            "win_rate": 0.75,
                            "low_sample": False,
                            "control": {"games": 40, "wins": 22},
                            "style": "",
                        }
                    ],
                }
            },
            "103": {
                "1002": {
                    "baseline": {"games": 10, "wins": 5},
                    "items": [
                        {"item": "6655", "games": 5, "wins": 4, "win_rate": 0.80, "low_sample": True, "control": {"games": 0, "wins": 0}, "style": ""}
                    ],
                }
            },
        })},
    }
    _w(ov_dir / "manifest.json", {
        "overlay_version": "fw-16.23-normal-v1",
        "hero_sample_counts": {"99": 60},
        "files": f_shas,
    })

    store = DataStore(StaticAssetsManager(cache_dir))
    desc = DatasetDescriptor(patch="16.23", mode="normal", mode_label="常规", path="patches/16.23/normal", snapshot_at="", bands=False)
    store.load_from_dir(desc, ds_dir)
    assert store.has_self_high_items() is True
    assert store.has_high_items() is True
    assert store.get_high_band_hero_sample_count("99") == 60
    assert store.get_high_band_hero_sample_count("103") == 0
    recs_99 = store.get_hero_item_recs("99", band_mode="high_beta")
    assert "6655" in recs_99 and recs_99["6655"].win_rate >= 0.65
    recs_103 = store.get_hero_item_recs("103", band_mode="high_beta")
    assert "3118" in recs_103 and recs_103["3118"].win_rate == 0.50
    # Flywheel high_beta preserves augment_items_raw for qualified heroes & falls back honestly for 0-sample heroes (DL-07)
    aug_items_99 = store.get_augment_item_data("99", "1002", band_mode="high_beta")
    assert aug_items_99 is not None and len(aug_items_99.items) == 1
    assert aug_items_99.items[0].item_id == "6655" and aug_items_99.items[0].games == 20
    assert aug_items_99.items[0].control_games == 40
    assert store.get_augment_item_data("103", "1002", band_mode="high_beta") is None
    assert store.get_augment_item_data("99", "1002", band_mode="all") is None
    # high_beta keeps hero & augment queries on all-rank even when bands/high exists on disk (DL-07)
    assert store.get_hero("103", band_mode="high_beta").win_rate == 0.50
    assert store.get_hero_augment_stat("99", "1002", band_mode="high_beta").win_rate == 0.52
    assert store.get_hero("103", band_mode="high").win_rate >= 0.75


def test_overlay_syncer_skips_cleanly_when_base_url_empty(tmp_path: Path) -> None:
    syncer = FlywheelOverlaySyncer(tmp_path / "cache", base_url="")
    res = syncer.sync_high_overlay("16.23", "normal")
    assert res.ok is True and res.skipped is True and res.reason == "no_base_url"


def test_overlay_syncer_fetches_verifies_sha256_and_handles_404(tmp_path: Path) -> None:
    rec_bytes = json.dumps({"99": {"6655": {"games": 55, "wins": 36, "win_rate": 0.6545}}}).encode("utf-8")
    rec_sha = hashlib.sha256(rec_bytes).hexdigest()
    man_bytes = json.dumps(
        {
            "overlay_version": "fw-16.23-normal-abc123",
            "hero_sample_counts": {"99": 55},
            "files": {"hero_item_recommendations.json": {"sha256": rec_sha}},
        }
    ).encode("utf-8")

    routes = {
        "https://api.example.test/v1/updates/flywheel-overlay/16.23/normal/high/manifest.json": (200, man_bytes),
        "https://api.example.test/v1/updates/flywheel-overlay/16.23/normal/high/hero_item_recommendations.json": (200, rec_bytes),
    }
    syncer = FlywheelOverlaySyncer(
        tmp_path / "cache",
        base_url="https://api.example.test",
        fetcher=lambda u: routes.get(u, (404, b"")),
    )
    ok_res = syncer.sync_high_overlay("16.23", "normal")
    assert ok_res.ok is True and ok_res.skipped is False and ok_res.heroes_covered == 1
    assert syncer.sync_high_overlay("16.23", "normal").reason == "up_to_date"
    assert syncer.sync_high_overlay("16.23", "first-prismatic").reason == "not_found"

    # Tampered payload must be rejected before disk write
    tamper_routes = {
        **routes,
        "https://api.example.test/v1/updates/flywheel-overlay/16.23/normal/high/hero_item_recommendations.json": (200, b"{}"),
    }
    tamper_syncer = FlywheelOverlaySyncer(
        tmp_path / "cache2",
        base_url="https://api.example.test",
        fetcher=lambda u: tamper_routes.get(u, (404, b"")),
    )
    bad_res = tamper_syncer.sync_high_overlay("16.23", "normal")
    assert bad_res.ok is False and bad_res.reason == "sha256_mismatch"

    # Direct tamper on local disk must also fail SHA-256 loader verification cleanly
    ov_target = tmp_path / "cache" / "flywheel_overlay" / "16.23" / "normal" / "high" / "hero_item_recommendations.json"
    ov_target.write_text("{}", encoding="utf-8")
    assert load_verified_high_overlay(ov_target.parent) is None
