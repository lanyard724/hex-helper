"""Compliance & integrity tests for HexHelper's self-owned native flywheel dataset decoupling."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_ROOT = REPO_ROOT / "server"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from hex_helper.aram_elo.native_dataset_builder import build_native_datasets
from hex_helper.data.dataset_sync import (
    DatasetSyncer,
    is_legacy_third_party_dataset_dir,
    purge_legacy_third_party_datasets,
)
from hex_helper.setup.preflight import extract_bundled_seed_cache
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore


BUNDLED_SEED_ROOT = REPO_ROOT / "build" / "bundled_seed"
BUNDLED_DATASETS = BUNDLED_SEED_ROOT / "datasets"


def test_client_and_server_block_third_party_nc_upstream_and_default_offline(tmp_path: Path) -> None:
    from hex_server.dataset_mirror import DatasetMirrorService

    # Client syncer defaults to offline native mode (zero third-party URL)
    syncer = DatasetSyncer(cache_dir=tmp_path)
    assert syncer.base_url == ""
    assert not (REPO_ROOT / "src" / "hex_helper" / "data" / "aramhex_sync.py").exists()

    for bad_url in (
        "https://raw.githubusercontent.com/czgreat/aramhex-data/main",
        "https://example.com/aramhex-data/mirror",
    ):
        with pytest.raises(ValueError, match="Blocked non-commercial"):
            DatasetSyncer(cache_dir=tmp_path, base_url=bad_url)
        with pytest.raises(ValueError, match="Blocked non-commercial"):
            DatasetMirrorService(tmp_path / "mirror", dataset_source_url=bad_url)

    # Server mirror default (dataset_source_url="") syncs only official static Riot/Tencent/CDragon JSONs
    requested: list[str] = []
    static_fixtures = {
        "https://ddragon.leagueoflegends.com/api/versions.json": json.dumps(["16.24.1"]).encode("utf-8"),
        "https://ddragon.leagueoflegends.com/cdn/16.24.1/data/zh_CN/item.json": json.dumps(
            {"data": {"3089": {"name": "灭世者的死亡之帽"}}}
        ).encode("utf-8"),
        "https://game.gtimg.cn/images/lol/act/img/js/heroList/hero_list.js": json.dumps(
            {"hero": [{"heroId": "1", "alias": "Annie", "title": "安妮", "name": "黑暗之女"}]}
        ).encode("utf-8"),
        "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/zh_cn/v1/cherry-augments.json": json.dumps(
            [{"id": 1001, "nameTRA": "泰坦的坚决"}]
        ).encode("utf-8"),
        "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/zh_cn/v1/summoner-spells.json": json.dumps(
            [{"id": 4, "name": "闪现"}]
        ).encode("utf-8"),
    }

    def fake_fetch(url: str) -> bytes:
        requested.append(url)
        return static_fixtures[url]

    mirror_dir = tmp_path / "self_hosted_mirror"
    mirror_dir.mkdir(parents=True, exist_ok=True)
    (mirror_dir / "index.json").write_text(
        json.dumps({"datasets": [{"patch": "16.24", "mode": "normal", "path": "16.24/normal", "seq": 1}]}),
        encoding="utf-8",
    )
    svc = DatasetMirrorService(mirror_dir, fetcher=fake_fetch)
    summary = svc.sync_now()
    assert summary["errors"] == []
    assert summary["latest_patch"] == "16.24"
    assert all("czgreat" not in u and "aramhex" not in u for u in requested)
    assert len(requested) == 5


def test_bundled_seed_datasets_are_100_percent_self_owned_with_zero_nc_residues() -> None:
    assert (BUNDLED_DATASETS / "index.json").is_file()
    assert (BUNDLED_DATASETS / "latest.json").is_file()

    for meta_file in BUNDLED_DATASETS.rglob("meta.json"):
        txt = meta_file.read_text(encoding="utf-8")
        low = txt.lower()
        assert "cc by-nc" not in low, f"Found CC BY-NC marker in {meta_file}"
        assert "aramhex" not in low, f"Found aramhex marker in {meta_file}"
        assert "czgreat" not in low, f"Found czgreat marker in {meta_file}"
        meta = json.loads(txt)
        assert meta.get("source") == "HexHelper Native Flywheel Warehouse"
        assert meta.get("heroes") == 173

    # Verify DataStore loads 16.24/normal cleanly with all 173 heroes, global bias, role priors, and high band
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "16.24/normal", "", True),
        BUNDLED_DATASETS / "16.24" / "normal",
    )
    assert len(store.all_heroes()) == 173
    assert store.has_high_augments() is True
    assert store.has_high_items() is True
    assert len(store.item_global_bias) >= 50
    assert len(store._hero_rarity_dists) >= 450


def test_native_builder_guard_in_release_packager_rejects_third_party_nc_seed(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from build_windows_release import stage_bundled_seed

    bad_cache = tmp_path / "bad_cache"
    (bad_cache / "datasets" / "16.24" / "normal").mkdir(parents=True)
    (bad_cache / "static").mkdir(parents=True)
    (bad_cache / "datasets" / "16.24" / "normal" / "meta.json").write_text(
        json.dumps({"license": "CC BY-NC 4.0", "patch": "16.24"}), encoding="utf-8"
    )
    (bad_cache / "static" / "ddragon_versions.json").write_text('["16.24.1"]', encoding="utf-8")

    with pytest.raises(RuntimeError, match="Refusing to stage third-party NC dataset"):
        stage_bundled_seed(bad_cache, tmp_path / "out_staging")


def test_legacy_third_party_cache_is_purged_and_seed_extraction_skips_nc_datasets(tmp_path: Path) -> None:
    data_dir = tmp_path / "appdata"
    bad_cached = data_dir / "cache" / "datasets" / "16.24" / "normal"
    bad_cached.mkdir(parents=True)
    (bad_cached / "meta.json").write_text(json.dumps({"license": "CC BY-NC 4.0"}), encoding="utf-8")
    (bad_cached / "heroes.json").write_text("{}", encoding="utf-8")
    (data_dir / "cache" / "datasets" / "index.json").write_text("{}", encoding="utf-8")

    legacy_seed = tmp_path / "legacy_seed"
    bad_seed_ds = legacy_seed / "datasets" / "16.24" / "normal"
    bad_seed_ds.mkdir(parents=True)
    (bad_seed_ds / "meta.json").write_text(json.dumps({"license": "CC BY-NC 4.0"}), encoding="utf-8")
    (bad_seed_ds / "heroes.json").write_text("{}", encoding="utf-8")
    (legacy_seed / "static").mkdir(parents=True)
    (legacy_seed / "static" / "ddragon_versions.json").write_text('["16.24.1"]', encoding="utf-8")

    assert is_legacy_third_party_dataset_dir(bad_cached) is True
    extract_bundled_seed_cache(data_dir, seed_dir_override=legacy_seed)
    assert not bad_cached.exists()
    assert not (data_dir / "cache" / "datasets" / "index.json").exists()
    assert (data_dir / "cache" / "static" / "ddragon_versions.json").is_file()
    assert purge_legacy_third_party_datasets(data_dir / "cache" / "datasets") == 0
