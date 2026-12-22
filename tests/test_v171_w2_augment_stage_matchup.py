"""Unit tests for v1.7.1 W2-2 augment stage (1-4) & enemy damage-skew matchup module."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import sqlite3
import time

import pytest

from hex_helper.scoring import augment_stage_matchup as asm

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "build_augment_stage_matchup.py"
ASSET_PATH = ROOT / "src" / "hex_helper" / "assets" / "augment_stage_matchup.json"
MODULE_PATH = ROOT / "src" / "hex_helper" / "scoring" / "augment_stage_matchup.py"


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_augment_stage_matchup", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_synthetic_seed(seed_dir: Path) -> None:
    seed_dir.mkdir(parents=True, exist_ok=True)
    # Minimal 5-augment valid pool (excludes 3170-3176!)
    augments = {
        "1001": {"name": "泰坦的坚决", "rarity": "prismatic"},
        "1152": {"name": "钢化你心", "rarity": "gold"},
        "3264": {"name": "秘术卫士", "rarity": "gold"},
        "3265": {"name": "坚不可破", "rarity": "gold"},
        "1034": {"name": "防护面纱", "rarity": "silver"},
    }
    heroes = {
        "1": {"name": "安妮"},
        "2": {"name": "奥拉夫"},
    }
    # Hero 1 pure AP, Hero 2 pure AD
    core_builds = {
        "1": [{"games": 100, "items": ["3089", "3118", "2503"]}],
        "2": [{"games": 100, "items": ["3031", "6676", "3033"]}],
    }
    item_metadata = {
        "3089": {"name": "灭世者的死亡之帽", "types": ["SpellDamage"]},
        "3118": {"name": "残疫", "types": ["SpellDamage", "Mana"]},
        "2503": {"name": "黯炎火炬", "types": ["SpellDamage", "Mana"]},
        "3031": {"name": "无尽之刃", "types": ["Damage", "CriticalStrike"]},
        "6676": {"name": "收集者", "types": ["Damage", "CriticalStrike"]},
        "3033": {"name": "凡性的提醒", "types": ["Damage", "CriticalStrike"]},
    }
    (seed_dir / "augments.json").write_text(json.dumps(augments, ensure_ascii=False), encoding="utf-8")
    (seed_dir / "heroes.json").write_text(json.dumps(heroes, ensure_ascii=False), encoding="utf-8")
    (seed_dir / "core_builds.json").write_text(json.dumps(core_builds, ensure_ascii=False), encoding="utf-8")
    (seed_dir / "item_metadata.json").write_text(json.dumps(item_metadata, ensure_ascii=False), encoding="utf-8")


def _make_synthetic_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE warehouse_matches (
            match_key TEXT PRIMARY KEY,
            dataset_patch TEXT NOT NULL,
            dataset_mode TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE warehouse_ledger (
            match_key TEXT NOT NULL,
            puuid_hash TEXT NOT NULL,
            team_id INTEGER NOT NULL,
            hero_id TEXT NOT NULL,
            won INTEGER NOT NULL,
            selected_augments_json TEXT NOT NULL,
            PRIMARY KEY (match_key, puuid_hash)
        )
        """
    )

    def add_match(mk: str, patch: str, mode: str, t1_hero: str, t2_hero: str, augs_t1: list[str], t1_won: int) -> None:
        conn.execute("INSERT INTO warehouse_matches VALUES (?, ?, ?)", (mk, patch, mode))
        for i in range(5):
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?)",
                (mk, f"{mk}_1_{i}", 100, t1_hero, t1_won, json.dumps(augs_t1)),
            )
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?)",
                (mk, f"{mk}_2_{i}", 200, t2_hero, 1 - t1_won, json.dumps(["1001", "1152", "3264", "3265"])),
            )

    # 10 clean matches (50 team-100 rows) vs pure AD enemy (hero 2)
    for idx in range(10):
        add_match(f"hn10:2400:10000{idx}", "16.24", "normal", "1", "2", ["1152", "3265", "3264", "1034"], 1 if idx < 8 else 0)
    # 2 dirty matches containing 3176 (event bonus rune) and 3170 -> must be excluded from stage_clean_rows!
    add_match("hn10:2400:200001", "16.24", "normal", "1", "2", ["3176", "1152", "3265", "3264"], 1)
    add_match("hn10:2400:200002", "16.24", "normal", "1", "2", ["3170", "1152", "3265", "3264"], 0)
    # 1 duplicate row & 1 length-5 row & 1 length-3 row -> excluded from stage_clean_rows, valid IDs counted in skew
    add_match("hn10:2400:200003", "16.24", "normal", "1", "2", ["1152", "1152", "3265", "3264"], 1)
    add_match("hn10:2400:200004", "16.24", "normal", "1", "2", ["1152", "3265", "3264", "1034", "1001"], 1)
    add_match("hn10:2400:200005", "16.24", "normal", "1", "2", ["1152", "3265", "3264"], 0)
    # Wrong patch/mode -> completely excluded
    add_match("hn10:2400:300001", "16.23", "normal", "1", "2", ["1152", "3265", "3264", "1034"], 0)
    add_match("hn10:2400:300002", "16.24", "first-prismatic", "1", "2", ["1152", "3265", "3264", "1034"], 0)

    conn.commit()
    conn.close()


def test_builder_cleans_out_of_pool_and_enforces_ro_sqlite(tmp_path: Path):
    builder = _load_builder()
    seed_dir = tmp_path / "seed"
    db_path = tmp_path / "fw.db"
    _make_synthetic_seed(seed_dir)
    _make_synthetic_db(db_path)

    # Confirm read-only connection refuses writes.
    ro_conn = builder._open_ro_sqlite(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro_conn.execute("CREATE TABLE forbidden (x INT)")
    finally:
        ro_conn.close()

    # Pass explicit nonexistent ddragon path so synthetic item_metadata is used cleanly.
    payload = builder.build_payload(
        flywheel_db=db_path,
        seed_dir=seed_dir,
        ddragon_items_path=tmp_path / "missing_dd.json",
        stage_min_games=40,
        matchup_min_games=50,
    )
    assert payload["dataset_patch"] == "16.24"
    assert payload["dataset_mode"] == "normal"
    assert payload["total_matches"] == 15  # 10 + 2 + 3; excludes 16.23 & first-prismatic
    assert payload["total_ledger_rows"] == 150
    # Clean len-4 rows: 10*5 team-100 + 15*5 team-200 = 125 (excludes 3176, 3170, dup, len-5, len-3!)
    assert payload["stage_clean_rows"] == 125
    assert payload["excluded_out_of_pool_counts"] == {"3170": 5, "3176": 5}
    assert "3176" not in payload["stage_deltas"]
    assert "3170" not in payload["stage_deltas"]
    assert "3176" not in payload["damage_skew_deltas"]
    assert "3170" not in payload["damage_skew_deltas"]
    for entry in payload["stage_deltas"].values():
        assert set(entry["stages"].keys()).issubset({"1", "2", "3", "4"})
    assert payload["stage_empirical_valid"] is True
    assert payload["matchup_empirical_valid"] is True
    assert builder.verify_payload(payload) == []


def test_real_asset_schema_privacy_and_stage_keys():
    builder = _load_builder()
    assert ASSET_PATH.exists()
    assert ASSET_PATH.stat().st_size < 300 * 1024
    assert builder.verify_file(ASSET_PATH) == []

    data = json.loads(ASSET_PATH.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["dataset_patch"] == "16.24"
    assert data["dataset_mode"] == "normal"
    assert data["stage_empirical_valid"] is True
    assert data["matchup_empirical_valid"] is True
    assert data["stage_clean_rows"] > 0

    raw_text = ASSET_PATH.read_text(encoding="utf-8").lower()
    for banned in ("puuid", "match_key", "reporter_user_id", "hn10:", "account_id", "riot_id"):
        assert banned not in raw_text

    # Every empirical key must belong to the 238-augment 16.24 pool (out-of-pool 3174-3176 / 1337 strictly excluded)
    seed_augs_path = Path(r"z:\antigravity\projects\hex-helper\build\bundled_seed\datasets\16.24\normal\augments.json")
    if seed_augs_path.exists():
        valid_pool = set(json.loads(seed_augs_path.read_text(encoding="utf-8")).keys())
        assert len(valid_pool) == 238
        assert set(data["stage_deltas"].keys()).issubset(valid_pool)
        assert set(data["damage_skew_deltas"].keys()).issubset(valid_pool)
    for out_of_pool_id in ("3174", "3175", "3176", "1337", *data.get("excluded_out_of_pool_counts", {}).keys()):
        assert out_of_pool_id not in data["stage_deltas"]
        assert out_of_pool_id not in data["damage_skew_deltas"]
    # Event-shifted 3170-3176 do not appear in clean len-4 stage_deltas
    for bonus_id in ("3170", "3171", "3172", "3173", "3174", "3175", "3176"):
        assert bonus_id not in data["stage_deltas"]

    # Strict 1-based keys "1".."4" only
    for aid, entry in data["stage_deltas"].items():
        keys = set(entry["stages"].keys())
        assert keys and keys.issubset({"1", "2", "3", "4"}), f"{aid}: {keys}"


def test_verify_payload_rejects_bad_keys_nan_privacy_and_mismatched_bools():
    builder = _load_builder()
    base = {
        "schema_version": "1.0",
        "stage_min_games": 40,
        "stage_empirical_valid": True,
        "matchup_min_games": 50,
        "matchup_empirical_valid": False,
        "stage_deltas": {"1152": {"stages": {"1": {"games": 45, "delta": 0.02}}}},
        "damage_skew_deltas": {},
    }
    assert builder.verify_payload(base) == []

    bad_stage = json.loads(json.dumps(base))
    bad_stage["stage_deltas"]["1152"]["stages"]["0"] = {"games": 45, "delta": 0.01}
    assert any("invalid 1-based stage key" in e for e in builder.verify_payload(bad_stage))

    bad_nan = json.loads(json.dumps(base))
    bad_nan["stage_deltas"]["1152"]["stages"]["1"]["delta"] = float("nan")
    assert any("non-finite" in e for e in builder.verify_payload(bad_nan))

    bad_pii = json.loads(json.dumps(base))
    bad_pii["puuid_hash"] = "abc"
    assert any("banned privacy key" in e for e in builder.verify_payload(bad_pii))

    bad_mk = json.loads(json.dumps(base))
    bad_mk["note"] = "hn10:2400:9123890781"
    assert any("match_key" in e for e in builder.verify_payload(bad_mk))

    bad_bool = json.loads(json.dumps(base))
    bad_bool["matchup_empirical_valid"] = True
    assert any("matchup_empirical_valid" in e for e in builder.verify_payload(bad_bool))


def test_low_sample_strictly_regresses_to_zero_empirical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    custom = tmp_path / "low_sample.json"
    custom.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "stage_min_games": 40,
                "stage_empirical_valid": True,
                "matchup_min_games": 50,
                "matchup_empirical_valid": True,
                "stage_deltas": {
                    "9999": {"stages": {"1": {"games": 39, "delta": 0.50}}},
                    "9998": {"stages": {"1": {"games": 40, "delta": 0.10}}},
                },
                "damage_skew_deltas": {
                    "9999": {"heavy_ad": {"games": 49, "delta": 0.50}},
                    "9998": {"heavy_ad": {"games": 50, "delta": 0.10}},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(asm, "ASSET_PATH", custom)
    asm.clear_augment_stage_matchup_cache()
    try:
        low = asm.compute_stage_and_damage_matchup_shift(
            "9999", round_index=1, enemy_ad_ratio=0.75, enemy_ap_ratio=0.25
        )
        assert low.used_empirical is False
        assert low.stage_shift == 0.0
        assert low.damage_matchup_shift == 0.0

        high = asm.compute_stage_and_damage_matchup_shift(
            "9998", round_index=1, enemy_ad_ratio=0.75, enemy_ap_ratio=0.25
        )
        assert high.used_empirical is True
        assert high.stage_shift == pytest.approx(4.5)  # 0.10 * 65 = 6.5 -> capped at 4.5
        assert high.damage_matchup_shift == pytest.approx(4.0)  # capped at 4.0
    finally:
        asm.clear_augment_stage_matchup_cache()


def test_dl07_independent_empirical_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cases = [
        (True, False, {"1152": {"stages": {"1": {"games": 40, "delta": 0.01}}}}, {}, True, False),
        (False, True, {}, {"3265": {"heavy_ad": {"games": 50, "delta": 0.02}}}, False, True),
        (True, True, {"1152": {"stages": {"1": {"games": 39, "delta": 0.01}}}}, {}, False, False),
        (True, True, {}, {}, False, False),
    ]
    for idx, (s_flag, m_flag, s_data, m_data, exp_s, exp_m) in enumerate(cases):
        p = tmp_path / f"flag_{idx}.json"
        p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "stage_min_games": 40,
                    "stage_empirical_valid": s_flag,
                    "matchup_min_games": 50,
                    "matchup_empirical_valid": m_flag,
                    "stage_deltas": s_data,
                    "damage_skew_deltas": m_data,
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(asm, "ASSET_PATH", p)
        asm.clear_augment_stage_matchup_cache()
        assert asm.has_augment_stage_empirical_data() is exp_s
        assert asm.has_augment_matchup_empirical_data() is exp_m

    # Missing file -> both False
    monkeypatch.setattr(asm, "ASSET_PATH", tmp_path / "does_not_exist.json")
    asm.clear_augment_stage_matchup_cache()
    assert asm.has_augment_stage_empirical_data() is False
    assert asm.has_augment_matchup_empirical_data() is False


def test_growth_card_stage_monotonicity_prior_and_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Pure prior check (empty empirical asset)
    empty = tmp_path / "empty.json"
    empty.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(asm, "ASSET_PATH", empty)
    asm.clear_augment_stage_matchup_cache()

    for aid in ("1152", "1204", "3081", "1041", "1353"):
        r1 = asm.compute_stage_and_damage_matchup_shift(aid, round_index=1, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5)
        r2 = asm.compute_stage_and_damage_matchup_shift(aid, round_index=2, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5)
        r3 = asm.compute_stage_and_damage_matchup_shift(aid, round_index=3, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5)
        r4 = asm.compute_stage_and_damage_matchup_shift(aid, round_index=4, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5)
        assert r1.stage_shift == pytest.approx(2.2)
        assert r2.stage_shift == pytest.approx(0.8)
        assert r3.stage_shift == pytest.approx(-1.2)
        assert r4.stage_shift == pytest.approx(-3.0)
        assert r1.stage_shift > r2.stage_shift > r3.stage_shift > r4.stage_shift

    # Keyword-based growth detection on synthetic ID
    k1 = asm.compute_stage_and_damage_matchup_shift(
        "9876", round_index=1, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, augment_mech="任务永久成长叠层"
    )
    k4 = asm.compute_stage_and_damage_matchup_shift(
        "9876", round_index=4, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, augment_mech="任务永久成长叠层"
    )
    assert k1.stage_shift > k4.stage_shift
    assert k1.stage_shift == pytest.approx(2.2)
    assert k4.stage_shift == pytest.approx(-3.0)

    # Real empirical asset check
    monkeypatch.setattr(asm, "ASSET_PATH", ASSET_PATH)
    asm.clear_augment_stage_matchup_cache()
    assert asm.has_augment_stage_empirical_data() is True
    assert asm.has_augment_matchup_empirical_data() is True
    for aid in ("1152", "1204", "3081", "1041", "1353"):
        r1 = asm.compute_stage_and_damage_matchup_shift(aid, round_index=1, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5)
        r4 = asm.compute_stage_and_damage_matchup_shift(aid, round_index=4, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5)
        assert r1.stage_shift > r4.stage_shift


def test_enemy_damage_skew_matchup_and_no_offensive_false_positive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    empty = tmp_path / "empty.json"
    empty.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(asm, "ASSET_PATH", empty)
    asm.clear_augment_stage_matchup_cache()

    # Anti-AD prior on heavy AD (>= 0.60)
    ad_hit = asm.compute_stage_and_damage_matchup_shift("3265", round_index=2, enemy_ad_ratio=0.60, enemy_ap_ratio=0.40)
    assert ad_hit.damage_matchup_shift == pytest.approx(1.8)
    assert ad_hit.tag == "抗AD偏斜"

    # Anti-AP prior on heavy AP (>= 0.60)
    ap_hit = asm.compute_stage_and_damage_matchup_shift("3264", round_index=2, enemy_ad_ratio=0.35, enemy_ap_ratio=0.65)
    assert ap_hit.damage_matchup_shift == pytest.approx(1.8)
    assert ap_hit.tag == "抗AP偏斜"

    # Balanced lobby (< 0.60 both) -> 0.0 matchup shift
    bal = asm.compute_stage_and_damage_matchup_shift("3265", round_index=2, enemy_ad_ratio=0.55, enemy_ap_ratio=0.45)
    assert bal.damage_matchup_shift == 0.0

    # Offensive armor shred/pen must NOT trigger defensive anti-AD/AP prior
    shred = asm.compute_stage_and_damage_matchup_shift(
        "9500", round_index=2, enemy_ad_ratio=0.75, enemy_ap_ratio=0.25, augment_mech="伤敌击碎双抗与固定穿甲"
    )
    assert shred.damage_matchup_shift == 0.0

    # Real empirical skew direction sanity (after double-difference base-rate correction)
    monkeypatch.setattr(asm, "ASSET_PATH", ASSET_PATH)
    asm.clear_augment_stage_matchup_cache()
    real_ad = asm.compute_stage_and_damage_matchup_shift("3265", round_index=2, enemy_ad_ratio=0.70, enemy_ap_ratio=0.30)
    real_ap = asm.compute_stage_and_damage_matchup_shift("3264", round_index=2, enemy_ad_ratio=0.30, enemy_ap_ratio=0.70)
    assert real_ad.damage_matchup_shift > 1.8 and real_ad.used_empirical is True
    assert real_ap.damage_matchup_shift > 0.0 and real_ap.used_empirical is True

    raw = json.loads(ASSET_PATH.read_text(encoding="utf-8"))
    sk = raw["damage_skew_deltas"]
    ap_ds = [v["heavy_ap"]["delta"] for v in sk.values() if "heavy_ap" in v]
    ad_ds = [v["heavy_ad"]["delta"] for v in sk.values() if "heavy_ad" in v]
    assert abs(sum(ap_ds) / len(ap_ds)) < 0.005
    assert abs(sum(ad_ds) / len(ad_ds)) < 0.005
    assert sk["1328"]["heavy_ap"]["delta"] < 0.01
    assert sk["1041"]["heavy_ap"]["delta"] < 0.01
    hp = raw["hero_damage_profiles"]
    assert hp["19"]["role"] == "MIXED"
    assert hp["32"]["role"] == "TANK"
    assert hp["43"]["role"] == "AP"
    assert hp["235"]["role"] == "AD"
    assert hp["517"]["role"] == "AP"
    assert hp["875"]["role"] == "AD"
    assert hp["48"]["role"] == "MIXED"
    for ench in ("16", "37", "40", "117", "267", "350", "427", "902"):
        assert hp[ench]["role"] == "SUPPORT"
        assert hp[ench]["ap"] == 0.0 and hp[ench]["ad"] == 0.0


def test_snowball_penalty_passthrough():
    asm.clear_augment_stage_matchup_cache()
    no_sb = asm.compute_stage_and_damage_matchup_shift(
        "1329", round_index=1, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, summoner_spells=["4", "14"]
    )
    assert no_sb.snowball_penalty == pytest.approx(-35.0)
    assert no_sb.tag == "未带雪球"
    assert no_sb.total_shift == pytest.approx(no_sb.stage_shift + no_sb.damage_matchup_shift - 35.0)
    assert len(no_sb.short_reason) <= 22

    with_sb = asm.compute_stage_and_damage_matchup_shift(
        "1329", round_index=1, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, summoner_spells=["4", "32"]
    )
    assert with_sb.snowball_penalty == 0.0
    assert with_sb.tag != "未带雪球"

    unknown_sb = asm.compute_stage_and_damage_matchup_shift(
        "1329", round_index=1, enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, summoner_spells=None
    )
    assert unknown_sb.snowball_penalty == 0.0


def test_leaf_imports_bounds_and_latency():
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    for forbidden in ("matchup_optimizer", "hex_helper.app", "PySide6", "sqlite3"):
        assert all(forbidden not in mod for mod in imported), f"forbidden import: {forbidden} in {imported}"

    asm.clear_augment_stage_matchup_cache()
    # Warm up cache
    _ = asm.compute_stage_and_damage_matchup_shift("1152", round_index=1, enemy_ad_ratio=0.7, enemy_ap_ratio=0.3)

    t0 = time.perf_counter()
    iters = 500
    for i in range(iters):
        res = asm.compute_stage_and_damage_matchup_shift(
            "3265" if i % 2 == 0 else "1152",
            round_index=(i % 4) + 1,
            enemy_ad_ratio=0.7 if i % 3 == 0 else 0.3,
            enemy_ap_ratio=0.3 if i % 3 == 0 else 0.7,
            summoner_spells=["4", "32"],
        )
        assert len(res.short_reason) <= 22
        assert len(res.tag) <= 8
    avg_ms = (time.perf_counter() - t0) * 1000.0 / iters
    assert avg_ms < 1.0, f"avg latency {avg_ms:.4f}ms >= 1.0ms"
