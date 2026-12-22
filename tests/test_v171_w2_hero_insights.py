"""Tests for v1.7.1 W2-4 hero recap percentiles, skill-order baseline, and hero_insights."""

from __future__ import annotations

import ast
import importlib.util
import json
import sqlite3
from pathlib import Path
from types import ModuleType

import pytest

from hex_helper.data import hero_insights
from hex_helper.data.hero_insights import (
    HeroSkillOrder,
    RecapPercentileSummary,
    compute_recap_percentiles,
    get_hero_skill_order,
    has_recap_percentile_data,
)

ROOT = Path(__file__).resolve().parents[1]
def _resolve_seed_dir() -> Path | None:
    for candidate in (
        ROOT / "build" / "bundled_seed",
        Path(r"z:\antigravity\projects\hex-helper\build\bundled_seed"),
    ):
        if (candidate / "datasets" / "16.24" / "normal" / "heroes.json").is_file():
            return candidate
    return None


SEED_DIR = _resolve_seed_dir()
SEED_HEROES_PATH = (
    SEED_DIR / "datasets" / "16.24" / "normal" / "heroes.json" if SEED_DIR is not None else None
)
RECAP_ASSET_PATH = ROOT / "src" / "hex_helper" / "assets" / "hero_recap_percentiles.json"
SKILL_ASSET_PATH = ROOT / "src" / "hex_helper" / "assets" / "hero_skill_orders.json"


def _load_script_module(script_name: str, module_name: str) -> ModuleType:
    path = ROOT / "scripts" / script_name
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _create_synthetic_warehouse(
    db_path: Path,
    rows: list[tuple[str, str, int, str, int, int, int]],
) -> None:
    """rows: (match_key, patch, duration_s, hero_id, dmg, dmg_taken, heal_shield)."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE warehouse_matches (
                match_key TEXT PRIMARY KEY,
                dataset_patch TEXT NOT NULL,
                duration_s INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE warehouse_ledger (
                match_key TEXT NOT NULL,
                puuid_hash TEXT NOT NULL,
                hero_id TEXT NOT NULL,
                damage_to_champions INTEGER NOT NULL,
                damage_taken INTEGER NOT NULL,
                ally_heal_shield INTEGER NOT NULL,
                PRIMARY KEY (match_key, puuid_hash)
            )
            """
        )
        for idx, (mk, patch, dur, hid, dmg, dt, hs) in enumerate(rows):
            conn.execute(
                "INSERT OR IGNORE INTO warehouse_matches (match_key, dataset_patch, duration_s) VALUES (?, ?, ?)",
                (mk, patch, dur),
            )
            conn.execute(
                """
                INSERT INTO warehouse_ledger
                (match_key, puuid_hash, hero_id, damage_to_champions, damage_taken, ally_heal_shield)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (mk, f"fake_hash_{idx}", hid, dmg, dt, hs),
            )
        conn.commit()
    finally:
        conn.close()


def _reset_caches() -> None:
    hero_insights._load_recap_percentiles_raw.cache_clear()
    hero_insights._load_hero_skill_orders_raw.cache_clear()


def test_bundled_recap_percentiles_asset_contract() -> None:
    raw_text = RECAP_ASSET_PATH.read_text(encoding="utf-8")
    lowered = raw_text.lower()
    for forbidden in ("puuid", "match_key", "user_id", "reporter_user_id", "summoner_name"):
        assert forbidden not in lowered, f"privacy token leaked: {forbidden}"

    data = json.loads(raw_text)
    assert data["schema_version"] == 1
    assert data["min_duration_s"] == 300
    assert data["min_games"] == 20
    assert data["dtpm_patch"] == "16.24"
    assert data["has_dpm"] is True
    assert data["has_dtpm"] is True
    assert data["has_hspm"] is False
    assert data["sample_counts"]["hspm_rows"] == 0
    assert data["sample_counts"]["hspm_heroes"] == 0

    heroes = data["heroes"]
    assert len(heroes) == 173
    for hid, entry in heroes.items():
        assert entry["has_dpm"] is True
        dpm = entry["dpm"]
        assert dpm["n"] >= 20
        vals = [dpm[k] for k in ("p05", "p10", "p25", "p50", "p75", "p90", "p95")]
        assert all(v > 0 for v in vals)
        assert vals == sorted(vals), f"non-monotonic dpm for {hid}"

        assert entry["has_dtpm"] is True
        dtpm = entry["dtpm"]
        assert dtpm["n"] >= 20
        dt_vals = [dtpm[k] for k in ("p05", "p10", "p25", "p50", "p75", "p90", "p95")]
        assert all(v > 0 for v in dt_vals)
        assert dt_vals == sorted(dt_vals), f"non-monotonic dtpm for {hid}"

        assert entry["has_hspm"] is False
        assert entry["hspm"] is None

    if SEED_DIR is not None and SEED_HEROES_PATH is not None:
        seed_heroes = json.loads(SEED_HEROES_PATH.read_text(encoding="utf-8"))
        assert set(heroes.keys()) == set(seed_heroes.keys())
        recap_mod = _load_script_module("build_hero_recap_percentiles.py", "build_hero_recap_percentiles")
        assert recap_mod.verify_output(RECAP_ASSET_PATH, SEED_DIR, db_path=None) == []


def test_build_recap_percentiles_filters_patch_duration_and_hspm(tmp_path: Path) -> None:
    recap_mod = _load_script_module("build_hero_recap_percentiles.py", "build_hero_recap_percentiles_syn")
    seed_file = tmp_path / "heroes.json"
    seed_file.write_text(
        json.dumps({"1": {"name": "安妮"}, "22": {"name": "艾希"}}, ensure_ascii=False),
        encoding="utf-8",
    )

    rows: list[tuple[str, str, int, str, int, int, int]] = []
    # Hero 1: 25 matches on 16.23 with huge damage_taken (must be excluded from dtpm!).
    for i in range(25):
        rows.append((f"m1623_{i}", "16.23", 600, "1", 12000, 999990, 0))
    # Hero 1: 22 valid matches on 16.24 (dtpm = 1000..1210/min), plus 1 short match (<300s).
    for i in range(22):
        dt = (1000 + i * 10) * 10
        rows.append((f"m1624_{i}", "16.24", 600, "1", 18000, dt, 0))
    rows.append(("m_short", "16.24", 299, "1", 999999, 999999, 999999))
    # Hero 22: 20 dpm rows on 16.24, only 19 damage_taken > 0 rows (< min_games -> dtpm null).
    for i in range(20):
        rows.append((f"m22_{i}", "16.24", 600, "22", 15000, 0 if i == 0 else 8000, 0))

    db_path = tmp_path / "warehouse.db"
    _create_synthetic_warehouse(db_path, rows)

    payload = recap_mod.build_payload(db_path, seed_file)
    assert payload["has_dpm"] is True
    assert payload["has_dtpm"] is True
    assert payload["has_hspm"] is False
    assert payload["sample_counts"]["hspm_rows"] == 0
    assert payload["heroes"]["1"]["dpm"]["n"] == 47
    # Only 16.24 rows count; 16.23 sentinel 999990 damage_taken must not pollute p95!
    assert payload["heroes"]["1"]["dtpm"]["n"] == 22
    assert payload["heroes"]["1"]["dtpm"]["p95"] < 1300.0
    assert payload["heroes"]["22"]["has_dpm"] is True
    assert payload["heroes"]["22"]["has_dtpm"] is False
    assert payload["heroes"]["22"]["dtpm"] is None

    out_path = tmp_path / "out.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert recap_mod.verify_output(out_path, seed_file, db_path) == []

    # Future ally_heal_shield > 0 rows (>= 20) automatically light up has_hspm.
    hs_rows = rows + [(f"mhs_{i}", "16.24", 600, "1", 10000, 8000, (500 + i * 5) * 10) for i in range(20)]
    hs_db = tmp_path / "warehouse_hs.db"
    _create_synthetic_warehouse(hs_db, hs_rows)
    hs_payload = recap_mod.build_payload(hs_db, seed_file)
    assert hs_payload["has_hspm"] is True
    assert hs_payload["heroes"]["1"]["has_hspm"] is True
    assert hs_payload["heroes"]["1"]["hspm"]["n"] == 20
    assert hs_payload["heroes"]["22"]["has_hspm"] is False

    # Verify guard rejects forged privacy keys and forged has_hspm=True on zero-row DB.
    bad = json.loads(json.dumps(payload))
    bad["has_hspm"] = True
    bad["puuid_hash"] = "should_fail"
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    errs = recap_mod.verify_output(bad_path, seed_file, db_path)
    assert any("privacy" in e.lower() for e in errs)
    assert any("has_hspm" in e for e in errs)


def test_bundled_skill_orders_asset_and_special_heroes() -> None:
    skill_mod = _load_script_module("build_hero_skill_orders.py", "build_hero_skill_orders")
    data = json.loads(SKILL_ASSET_PATH.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert data["source"] == "public_mechanics_baseline_pending_empirical"
    assert len(data["heroes"]) == 173

    if SEED_DIR is not None and SEED_HEROES_PATH is not None:
        assert skill_mod.verify_output(SKILL_ASSET_PATH, SEED_DIR) == []
        seed_heroes = json.loads(SEED_HEROES_PATH.read_text(encoding="utf-8"))
        assert set(data["heroes"].keys()).issubset(set(seed_heroes.keys()))

    expected_special = {
        "523": "无常规加点 · 优先主Q/主W属性点",
        "77": "四姿态灵活切换 · 主R或主Q",
        "126": "无传统R级 · Q>W>E",
        "76": "变形无R升级 · Q>E>W",
        "60": "变形无R升级 · Q>W>E",
    }
    for hid, expected_note in expected_special.items():
        order = get_hero_skill_order(hid)
        assert isinstance(order, HeroSkillOrder)
        assert order.hero_id == hid
        assert order.is_special is True
        assert order.note == expected_note
        assert order.early_6 == ()

    annie = get_hero_skill_order(1)
    assert annie is not None
    assert annie.name == "安妮"
    assert annie.max_order == "主Q副W"
    assert annie.priority == "R>Q>W>E"
    assert annie.is_special is False

    # Uncertain / newly released champions stay null and return None gracefully.
    for hidden_id in ("804", "805", "904", "799", "950"):
        assert data["heroes"][hidden_id]["max_order"] is None
        assert get_hero_skill_order(hidden_id) is None

    assert get_hero_skill_order("999999") is None
    assert get_hero_skill_order("") is None


def test_skill_orders_verify_rejects_fabricated_stats_and_bad_format(tmp_path: Path) -> None:
    skill_mod = _load_script_module("build_hero_skill_orders.py", "build_hero_skill_orders_chk")
    bad = json.loads(SKILL_ASSET_PATH.read_text(encoding="utf-8"))
    synthetic_seed = tmp_path / "heroes.json"
    synthetic_seed.write_text(
        json.dumps({hid: {"name": info["name"]} for hid, info in bad["heroes"].items()}, ensure_ascii=False),
        encoding="utf-8",
    )
    bad["heroes"]["1"]["win_rate"] = 0.55
    bad["heroes"]["1"]["games"] = 1234
    bad["heroes"]["1"]["max_order"] = "主Q副Q"
    bad_path = tmp_path / "bad_skills.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    errs = skill_mod.verify_output(bad_path, synthetic_seed)
    assert any("Forbidden empirical" in e for e in errs)
    assert any("invalid max_order" in e for e in errs)


def test_compute_recap_percentiles_monotonicity_and_dl07(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _reset_caches()
    assert has_recap_percentile_data() is True

    raw = json.loads(RECAP_ASSET_PATH.read_text(encoding="utf-8"))
    annie = raw["heroes"]["1"]
    dpm_b = annie["dpm"]
    dtpm_b = annie["dtpm"]

    for key, expected in (("p05", 5), ("p10", 10), ("p25", 25), ("p50", 50), ("p75", 75), ("p90", 90), ("p95", 95)):
        res = compute_recap_percentiles("1", dpm=dpm_b[key], dtpm=dtpm_b[key], hspm=1500.0)
        assert isinstance(res, RecapPercentileSummary)
        assert res.has_dpm is True
        assert res.dpm_pct == expected
        assert res.has_dtpm is True
        assert res.dtpm_pct == expected
        assert res.has_hspm is False
        assert res.hspm_pct is None
        assert res.headline == f"输出超过同英雄 {expected}% 玩家"
        assert "治疗" not in res.headline
        assert " 0%" not in res.headline

    # Dense monotonic sweep clamped to [1, 99].
    prev = 0
    low = dpm_b["p05"] * 0.05
    high = dpm_b["p95"] * 3.0
    for step in range(201):
        val = low + (high - low) * (step / 200.0)
        res = compute_recap_percentiles(1, dpm=val)
        assert res is not None and res.dpm_pct is not None
        assert 1 <= res.dpm_pct <= 99
        assert res.dpm_pct >= prev
        prev = res.dpm_pct

    # Only dtpm supplied (dpm=0) computes dtpm independently without fake 0% dpm/hspm.
    dt_only = compute_recap_percentiles("1", dpm=0.0, dtpm=dtpm_b["p50"], hspm=900.0)
    assert dt_only is not None
    assert dt_only.has_dpm is False
    assert dt_only.dpm_pct is None
    assert dt_only.has_dtpm is True
    assert dt_only.dtpm_pct == 50
    assert dt_only.has_hspm is False
    assert dt_only.hspm_pct is None
    assert dt_only.headline == "承伤超过同英雄 50% 玩家"
    assert "治疗" not in dt_only.headline

    # All unavailable / non-positive / unknown cases return None gracefully.
    assert compute_recap_percentiles("1", dpm=0.0, dtpm=0.0, hspm=999.0) is None
    assert compute_recap_percentiles("1", dpm=float("nan"), dtpm=-5.0, hspm=0.0) is None
    assert compute_recap_percentiles("1", dpm=float("inf")) is None
    assert compute_recap_percentiles("999999", dpm=2000.0) is None
    assert compute_recap_percentiles("", dpm=2000.0) is None

    # Forged top-level flag with empty heroes fails DL-07 check.
    forged = tmp_path / "forged.json"
    forged.write_text(json.dumps({"has_dpm": True, "has_dtpm": False, "has_hspm": False, "heroes": {}}), encoding="utf-8")
    monkeypatch.setattr(hero_insights, "BUNDLED_RECAP_PERCENTILES_PATH", forged)
    _reset_caches()
    assert has_recap_percentile_data() is False

    # Future real hspm data lights up cleanly.
    future = tmp_path / "future.json"
    future.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "has_dpm": False,
                "has_dtpm": False,
                "has_hspm": True,
                "heroes": {
                    "16": {
                        "has_dpm": False,
                        "dpm": None,
                        "has_dtpm": False,
                        "dtpm": None,
                        "has_hspm": True,
                        "hspm": {
                            "n": 30,
                            "p05": 400.0,
                            "p10": 500.0,
                            "p25": 700.0,
                            "p50": 1000.0,
                            "p75": 1300.0,
                            "p90": 1600.0,
                            "p95": 1800.0,
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(hero_insights, "BUNDLED_RECAP_PERCENTILES_PATH", future)
    _reset_caches()
    assert has_recap_percentile_data() is True
    hs_res = compute_recap_percentiles("16", dpm=1200.0, hspm=1000.0)
    assert hs_res is not None
    assert hs_res.has_dpm is False
    assert hs_res.has_hspm is True
    assert hs_res.hspm_pct == 50
    assert hs_res.headline == "治疗护盾超过同英雄 50% 玩家"
    _reset_caches()


def test_hero_insights_is_leaf_module() -> None:
    source = (ROOT / "src" / "hex_helper" / "data" / "hero_insights.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    assert "sqlite3" not in imports
    assert not any(mod.startswith("hex_helper.scoring") for mod in imports)
