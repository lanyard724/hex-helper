"""Comprehensive tests for Task 3B: offline audit CLI, SHA-256 tamper check, 9 rules, 16.24 reconciliation, flywheel DB & zero-leak blind audit."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from typing import Any
import zipfile

import pytest

from hex_helper.calibrator import (
    BuildSlot,
    CalibrationLoggerStore,
    ExpertProfile,
    SlotItemEntry,
    load_offline_baseline,
    resolve_bundled_seed_dir,
)
from hex_helper.calibrator.audit import (
    AUDIT_VERDICT_ENUM,
    LABEL_CONFLICT_LOW_WR,
    LABEL_DATA_CONFIRMED,
    LABEL_HIGH_ELO_ALPHA,
    LABEL_NEUTRAL_INSUFFICIENT,
    LABEL_RULE_CONFLICT,
    check_calibrated_build_rules,
    generate_audit_outputs,
    load_feedback_zip,
    reconcile_packs,
    sanitize_authority_text,
)
from hex_helper.calibrator.baseline_loader import DATASET_MODE, DATASET_PATCH
from hex_helper.data.item_exclusions import ItemExclusionDatabase
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.special_builds import SpecialAugmentDatabase
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.ui.theme import resolve_assets_dir

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI_SCRIPT = PROJECT_ROOT / "scripts" / "analyze_calibration_pack.py"

PRODUCTION_ASSET_PATHS: tuple[Path, ...] = (
    PROJECT_ROOT / "src" / "hex_helper" / "assets" / "special_augment_builds.json",
    PROJECT_ROOT / "src" / "hex_helper" / "assets" / "hero_signature_builds.json",
    PROJECT_ROOT / "src" / "hex_helper" / "assets" / "item_exclusion_groups.json",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot_prod_hashes() -> dict[Path, str]:
    return {p: _sha256_file(p) for p in PRODUCTION_ASSET_PATHS}


def _make_slots(slot_map: dict[int, list[str | tuple[str, bool]]]) -> list[BuildSlot]:
    slots: list[BuildSlot] = []
    for idx in range(6):
        entries: list[SlotItemEntry] = []
        for raw in slot_map.get(idx, ()):
            if isinstance(raw, tuple):
                iid, force = raw
                entries.append(SlotItemEntry(item_id=iid, is_force=force))
            else:
                entries.append(SlotItemEntry(item_id=raw, is_force=False))
        slots.append(BuildSlot(slot_index=idx, items=entries))
    return slots


def _create_synthetic_flywheel_db(
    db_path: Path,
    *,
    augment_id: str = "1002",
    win_item: str = "4645",
    total_matches: int = 25,
    win_count: int = 20,
) -> Path:
    """Create a minimal read-only-compatible warehouse SQLite DB for load_warehouse_matches."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE warehouse_matches (
                match_key TEXT PRIMARY KEY,
                queue_id INTEGER NOT NULL,
                dataset_patch TEXT NOT NULL DEFAULT '',
                dataset_mode TEXT NOT NULL DEFAULT 'normal',
                auth_tier TEXT NOT NULL DEFAULT 'anonymous',
                reporter_user_id INTEGER,
                lobby_prior_json TEXT NOT NULL DEFAULT '{}',
                duration_s INTEGER NOT NULL,
                played_at_ms INTEGER NOT NULL DEFAULT 0,
                winning_team_id INTEGER NOT NULL,
                ingested_at TEXT NOT NULL
            );
            CREATE TABLE warehouse_ledger (
                match_key TEXT NOT NULL,
                puuid_hash TEXT NOT NULL,
                team_id INTEGER NOT NULL,
                hero_id TEXT NOT NULL DEFAULT '',
                won INTEGER NOT NULL,
                slot1_item TEXT NOT NULL DEFAULT '',
                slot2_item TEXT NOT NULL DEFAULT '',
                slot3_item TEXT NOT NULL DEFAULT '',
                final_items_json TEXT NOT NULL DEFAULT '[]',
                kills INTEGER NOT NULL DEFAULT 0,
                deaths INTEGER NOT NULL DEFAULT 0,
                assists INTEGER NOT NULL DEFAULT 0,
                damage_to_champions INTEGER NOT NULL DEFAULT 0,
                gold_earned INTEGER NOT NULL DEFAULT 0,
                damage_taken INTEGER NOT NULL DEFAULT 0,
                ally_heal_shield INTEGER NOT NULL DEFAULT 0,
                cc_time_s INTEGER NOT NULL DEFAULT 0,
                selected_augments_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (match_key, puuid_hash)
            );
            """
        )

        base_ts = 1_765_000_000_000
        for m_idx in range(total_matches):
            mk = f"cn:2400:synth_{m_idx:04d}"
            t100_won = 1 if m_idx < win_count else 0
            winning_team = 100 if t100_won == 1 else 200
            conn.execute(
                """
                INSERT INTO warehouse_matches (
                    match_key, queue_id, dataset_patch, dataset_mode, auth_tier,
                    reporter_user_id, lobby_prior_json, duration_s, played_at_ms,
                    winning_team_id, ingested_at
                ) VALUES (?, 2400, ?, ?, 'logged_in', 1, '{}', 960, ?, ?, '2026-12-17T00:00:00+00:00')
                """,
                (mk, DATASET_PATCH, DATASET_MODE, base_ts + m_idx * 60_000, winning_team),
            )
            for p_idx in range(10):
                team_id = 100 if p_idx < 5 else 200
                won = t100_won if team_id == 100 else (1 - t100_won)
                puuid = f"synth_p_{m_idx}_{p_idx:02d}"
                if p_idx == 0:
                    hero_id = "157"
                    aug_json = json.dumps([augment_id])
                    items = [win_item, "3089", "3157"]
                else:
                    hero_id = str(10 + p_idx)
                    aug_json = "[]"
                    items = ["3031", "3006"]
                conn.execute(
                    """
                    INSERT INTO warehouse_ledger (
                        match_key, puuid_hash, team_id, hero_id, won,
                        slot1_item, slot2_item, slot3_item, final_items_json,
                        kills, deaths, assists, damage_to_champions, gold_earned,
                        selected_augments_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 8, 5, 10, 22000, 13000, ?)
                    """,
                    (
                        mk,
                        puuid,
                        team_id,
                        hero_id,
                        won,
                        items[0],
                        items[1] if len(items) > 1 else "",
                        items[2] if len(items) > 2 else "",
                        json.dumps(items),
                        aug_json,
                    ),
                )
        conn.commit()
    finally:
        conn.close()
    return db_path


@pytest.fixture(scope="module")
def offline_env() -> dict[str, Any]:
    seed_dir = resolve_bundled_seed_dir()
    baseline = load_offline_baseline(seed_dir=seed_dir)
    static_assets = StaticAssetsManager(seed_dir, proxy_url="")
    static_assets.load_cached()
    store = DataStore(static_assets)
    descriptor = DatasetDescriptor(
        patch=DATASET_PATCH,
        mode=DATASET_MODE,
        mode_label="常规",
        path=f"patches/{DATASET_PATCH}/{DATASET_MODE}",
        snapshot_at="",
        bands=False,
    )
    store.load_from_dir(descriptor, seed_dir / "datasets" / DATASET_PATCH / DATASET_MODE)
    assets_dir = resolve_assets_dir()
    special_path = assets_dir / "special_augment_builds.json"
    excl_path = assets_dir / "item_exclusion_groups.json"
    special_db = SpecialAugmentDatabase(bundled_path=special_path, user_override_path=special_path)
    exclusion_db = ItemExclusionDatabase(bundled_path=excl_path, user_override_path=excl_path)
    return {
        "seed_dir": seed_dir,
        "baseline": baseline,
        "store": store,
        "catalog": baseline.item_catalog,
        "special_db": special_db,
        "exclusion_db": exclusion_db,
    }


def _run_cli(*args: str, env_overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(CLI_SCRIPT), *args],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_zip_sha256_integrity_and_tamper_detection(tmp_path: Path, offline_env: dict[str, Any]) -> None:
    baseline = offline_env["baseline"]
    seed_dir = offline_env["seed_dir"]

    ws = tmp_path / "ws_tamper"
    store = CalibrationLoggerStore(ws, baseline)
    store.update_expert_profile(
        ExpertProfile(
            nickname="阿强",
            server="电一",
            rank_tier="单排大师400点",
            notes="艾欧尼亚宗师号",
        )
    )
    store.record_open_target("hero", "157")
    store.replace_slot_item("hero", "157", 0, 0, "3153")
    store.update_advice(
        "hero",
        "157",
        advice_text="我单排电一大师400lp，觉得破败王者之刃和武器大师拿大师铸就很强，对面肉多换法穿",
    )

    valid_zip = store.export_feedback_zip(tmp_path / "packs" / "valid_pack.zip")
    loaded_ok = load_feedback_zip(valid_zip)
    assert loaded_ok.integrity_ok is True
    assert loaded_ok.integrity_errors == []
    assert loaded_ok.state.expert_profile.nickname == "阿强"

    # 1. Tamper 1 byte inside archived calibration_state.json while keeping manifest unchanged.
    tampered_sha_zip = tmp_path / "packs" / "tampered_sha.zip"
    with zipfile.ZipFile(valid_zip, "r") as src_zf, zipfile.ZipFile(
        tampered_sha_zip, "w", compression=zipfile.ZIP_DEFLATED
    ) as dst_zf:
        for info in src_zf.infolist():
            blob = src_zf.read(info.filename)
            if info.filename == "calibration_state.json":
                blob = blob.replace("阿强".encode("utf-8"), "阿刚".encode("utf-8"), 1)
            dst_zf.writestr(info.filename, blob)

    loaded_bad = load_feedback_zip(tampered_sha_zip)
    assert loaded_bad.integrity_ok is False
    assert any("SHA-256 mismatch" in err for err in loaded_bad.integrity_errors)

    with pytest.raises(ValueError, match="integrity check"):
        reconcile_packs([loaded_bad], seed_dir=seed_dir)

    # CLI must reject tampered zip with exit code 2 and JSON error by default.
    proc_reject = _run_cli(
        "--input",
        str(tampered_sha_zip),
        "--out",
        str(tmp_path / "out_reject"),
        "--seed-dir",
        str(seed_dir),
    )
    assert proc_reject.returncode == 2
    err_payload = json.loads(proc_reject.stdout)
    assert err_payload["ok"] is False
    assert err_payload["error_code"] == "INTEGRITY_CHECK_FAILED"
    assert err_payload["integrity_errors"]

    # With --allow-tampered, CLI reconciles and annotates integrity_ok=False.
    proc_allow = _run_cli(
        "--input",
        str(tampered_sha_zip),
        "--out",
        str(tmp_path / "out_allow_tampered"),
        "--seed-dir",
        str(seed_dir),
        "--allow-tampered",
    )
    assert proc_allow.returncode == 0
    allow_payload = json.loads(proc_allow.stdout)
    assert allow_payload["ok"] is True
    assert allow_payload["integrity_ok"] is False
    assert allow_payload["allow_tampered"] is True

    # 2. Corrupt zip payload bytes directly -> integrity_ok False and CLI exit code 2.
    corrupt_zip = tmp_path / "packs" / "corrupt.zip"
    raw_bytes = bytearray(valid_zip.read_bytes())
    raw_bytes[0:4] = b"BADZ"
    raw_bytes[len(raw_bytes) // 3] ^= 0xFF
    corrupt_zip.write_bytes(bytes(raw_bytes))

    loaded_corrupt = load_feedback_zip(corrupt_zip)
    assert loaded_corrupt.integrity_ok is False
    proc_corrupt = _run_cli(
        "--input",
        str(corrupt_zip),
        "--out",
        str(tmp_path / "out_corrupt"),
    )
    assert proc_corrupt.returncode == 2
    assert json.loads(proc_corrupt.stdout)["ok"] is False

    # 3. Missing input archive & invalid CLI flags -> CLI exit code 2 with JSON error.
    proc_missing = _run_cli(
        "--input",
        str(tmp_path / "does_not_exist.zip"),
        "--out",
        str(tmp_path / "out_missing"),
    )
    assert proc_missing.returncode == 2
    assert json.loads(proc_missing.stdout)["error_code"] == "INPUT_NOT_FOUND"

    proc_bad_args = _run_cli("--unknown-flag")
    assert proc_bad_args.returncode == 2
    assert json.loads(proc_bad_args.stdout)["error_code"] == "INVALID_ARGUMENTS"


def test_all_9_rules_triggers_and_exemptions(offline_env: dict[str, Any]) -> None:
    store = offline_env["store"]
    catalog = offline_env["catalog"]
    special_db = offline_env["special_db"]
    exclusion_db = offline_env["exclusion_db"]

    def _run_rules(
        target_type: str,
        target_id: str,
        slot_map: dict[int, list[str | tuple[str, bool]]],
        traps: list[str] | None = None,
    ):
        return check_calibrated_build_rules(
            target_type=target_type,
            target_id=target_id,
            slots=_make_slots(slot_map),
            trap_items=traps or [],
            store=store,
            catalog=catalog,
            special_db=special_db,
            exclusion_db=exclusion_db,
        )

    # 1. DL-04_SLOT1_COMPLETE_GW (3165/3033/6609/3075 in slot 0 -> ERROR; slot 1 -> ok)
    for gw_id in ("3165", "3033", "6609", "3075"):
        findings = _run_rules("hero", "157", {0: [gw_id], 1: ["3031"]})
        hits = [f for f in findings if f.rule_id == "DL-04_SLOT1_COMPLETE_GW"]
        assert hits and hits[0].severity == "ERROR"
        assert gw_id in hits[0].item_ids
        assert hits[0].slot_indices == [0]

    findings_gw_slot1 = _run_rules("hero", "157", {0: ["3153"], 1: ["3165"]})
    assert not any(f.rule_id == "DL-04_SLOT1_COMPLETE_GW" for f in findings_gw_slot1)

    # 2. DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN (ERROR at pos 0, WARNING at pos > 0, 1156 exempts 3089)
    for late_id in ("3089", "3036"):
        err_hits = [
            f
            for f in _run_rules("hero", "4", {0: [late_id]})
            if f.rule_id == "DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN"
        ]
        assert err_hits and err_hits[0].severity == "ERROR"

    warn_hits_cap = [
        f
        for f in _run_rules("hero", "4", {0: ["2503", "3089"]})
        if f.rule_id == "DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN"
    ]
    assert warn_hits_cap and warn_hits_cap[0].severity == "WARNING"

    warn_hits_pen = [
        f
        for f in _run_rules("hero", "157", {0: ["3153", "3036"]})
        if f.rule_id == "DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN"
    ]
    assert warn_hits_pen and warn_hits_pen[0].severity == "WARNING"

    wooglet_ok = _run_rules("special_augment", "1156", {0: ["3089"], 1: ["3157"]})
    assert not any(f.rule_id == "DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN" for f in wooglet_ok)

    wooglet_pen = _run_rules("special_augment", "1156", {0: ["3036"]})
    assert any(
        f.rule_id == "DL-01_SLOT1_LATE_AMPLIFIER_OR_PEN" and f.severity == "ERROR"
        for f in wooglet_pen
    )

    # 3. RIOT_SHOP_MUTEX (same-slot allowed; cross-slot main ERROR; cross-slot parallel WARNING; 2141 exempt)
    same_slot_ok = _run_rules("hero", "157", {0: ["3153"], 2: ["3036", "3033"]})
    assert not any(f.rule_id == "RIOT_SHOP_MUTEX" for f in same_slot_ok)

    cross_main = _run_rules("hero", "157", {0: ["3153"], 2: ["3036"], 3: ["3033"]})
    assert any(f.rule_id == "RIOT_SHOP_MUTEX" and f.severity == "ERROR" for f in cross_main)

    cross_parallel = _run_rules("hero", "157", {0: ["3153"], 2: ["3036"], 3: ["3031", "3033"]})
    assert any(f.rule_id == "RIOT_SHOP_MUTEX" and f.severity == "WARNING" for f in cross_parallel)

    hydra_hero_err = _run_rules("hero", "114", {0: ["3074"], 1: ["3748"]})
    assert any(f.rule_id == "RIOT_SHOP_MUTEX" and f.severity == "ERROR" for f in hydra_hero_err)

    hydra_2141_ok = _run_rules("special_augment", "2141", {0: ["3074"], 1: ["3748"], 2: ["6698"]})
    assert not any(f.rule_id == "RIOT_SHOP_MUTEX" for f in hydra_2141_ok)

    hydra_2141_unexempt = _run_rules("special_augment", "2141", {0: ["3074"], 1: ["6631"]})
    assert any(f.rule_id == "RIOT_SHOP_MUTEX" and f.severity == "ERROR" for f in hydra_2141_unexempt)

    # 4. V165_DUAL_LOST_CHAPTER_SOFT_MUTEX (cross-slot ERROR/WARNING; same-slot ok; 1056/1311 exempt)
    dual_lc_err = _run_rules("hero", "4", {0: ["6655"], 1: ["3118"]})
    assert any(
        f.rule_id == "V165_DUAL_LOST_CHAPTER_SOFT_MUTEX" and f.severity == "ERROR"
        for f in dual_lc_err
    )
    dual_lc_warn = _run_rules("hero", "4", {0: ["6655"], 1: ["4645", "3118"]})
    assert any(
        f.rule_id == "V165_DUAL_LOST_CHAPTER_SOFT_MUTEX" and f.severity == "WARNING"
        for f in dual_lc_warn
    )
    dual_lc_same_ok = _run_rules("hero", "4", {0: ["6655", "3118"]})
    assert not any(f.rule_id == "V165_DUAL_LOST_CHAPTER_SOFT_MUTEX" for f in dual_lc_same_ok)

    for exempt_aid in ("1056", "1311"):
        exempt_lc = _run_rules("special_augment", exempt_aid, {0: ["6655"], 1: ["3118"]})
        assert not any(f.rule_id == "V165_DUAL_LOST_CHAPTER_SOFT_MUTEX" for f in exempt_lc)

    # 5. V165_LATE_LOST_CHAPTER (slot 3+ -> WARNING; 1056/1311 exempt)
    late_lc = _run_rules("hero", "4", {0: ["4645"], 3: ["6655"]})
    assert any(
        f.rule_id == "V165_LATE_LOST_CHAPTER" and f.severity == "WARNING" for f in late_lc
    )
    for exempt_aid in ("1056", "1311"):
        exempt_late = _run_rules("special_augment", exempt_aid, {0: ["3003"], 3: ["6655"]})
        assert not any(f.rule_id == "V165_LATE_LOST_CHAPTER" for f in exempt_late)

    # 6. V165_MIDGAME_HEARTSTEEL (slot 2+ 3084 -> ERROR/WARNING; 1152 exempt)
    mid_hs_err = _run_rules("hero", "36", {0: ["3068"], 2: ["3084"]})
    assert any(
        f.rule_id == "V165_MIDGAME_HEARTSTEEL" and f.severity == "ERROR" for f in mid_hs_err
    )
    mid_hs_warn = _run_rules("hero", "36", {0: ["3068"], 2: ["3065", "3084"]})
    assert any(
        f.rule_id == "V165_MIDGAME_HEARTSTEEL" and f.severity == "WARNING" for f in mid_hs_warn
    )
    hs_1152_ok = _run_rules("special_augment", "1152", {0: ["3748"], 2: ["3084"]})
    assert not any(f.rule_id == "V165_MIDGAME_HEARTSTEEL" for f in hs_1152_ok)

    # 7. V161_NO_BONUS_HP_HERO_HP_ITEM (555 Pyke with 3084/3083 -> ERROR)
    for hp_id in ("3084", "3083"):
        pyke_err = _run_rules("hero", "555", {0: ["6697"], 1: [hp_id]})
        assert any(
            f.rule_id == "V161_NO_BONUS_HP_HERO_HP_ITEM" and f.severity == "ERROR"
            for f in pyke_err
        )

    # 8. SPECIAL_FORBID_ITEM (1004 Back to Basics with 3118/6696 -> ERROR)
    for forbid_id in ("3118", "6696"):
        forbid_err = _run_rules("special_augment", "1004", {1: [forbid_id]})
        assert any(
            f.rule_id == "SPECIAL_FORBID_ITEM" and f.severity == "ERROR" for f in forbid_err
        )

    # 9. INVALID_OR_TRAP_CONFLICT (unknown ID + slot/trap overlap)
    unknown_slot = _run_rules("hero", "157", {0: ["999999"]})
    assert any(
        f.rule_id == "INVALID_OR_TRAP_CONFLICT" and f.severity == "ERROR" for f in unknown_slot
    )
    unknown_trap = _run_rules("hero", "157", {0: ["3153"]}, traps=["999998"])
    assert any(
        f.rule_id == "INVALID_OR_TRAP_CONFLICT" and f.severity == "ERROR" for f in unknown_trap
    )
    overlap_trap = _run_rules("hero", "157", {0: ["3153"], 1: ["123430"]}, traps=["3430"])
    assert any(
        f.rule_id == "INVALID_OR_TRAP_CONFLICT"
        and f.severity == "ERROR"
        and "3430" in f.item_ids
        for f in overlap_trap
    )


def test_1624_reconciliation_6digit_merge_3081_and_flywheel_db(
    tmp_path: Path, offline_env: dict[str, Any]
) -> None:
    baseline = offline_env["baseline"]
    seed_dir = offline_env["seed_dir"]

    ws = tmp_path / "ws_recon"
    store = CalibrationLoggerStore(ws, baseline)

    # Hero 157 (Yasuo): 123430 -> 3430 (DATA_CONFIRMED) and 126697 -> 6697 (CONFLICT_LOW_WR)
    store.replace_slot_item("hero", "157", 0, 0, "123430")
    store.replace_slot_item("hero", "157", 2, 0, "126697")

    # Hero 37 (Sona): 124011 -> 4011 (DATA_CONFIRMED)
    store.replace_slot_item("hero", "37", 1, 0, "124011")

    # Hero 114 (Fiora): 123430 -> 3430 (HIGH_ELO_ALPHA, low pick rate + high delta)
    store.replace_slot_item("hero", "114", 1, 0, "123430")

    # Special augment 3081: hits hero_augment_items in 16.24 (3153 DATA_CONFIRMED, 3032 HIGH_ELO_ALPHA)
    store.add_parallel_item("special_augment", "3081", 0, "3153")
    store.add_parallel_item("special_augment", "3081", 1, "3032")

    # Special augment 1002: no conditional hero_augment_items data in 16.24 -> NEUTRAL_INSUFFICIENT_DATA
    store.replace_slot_item("special_augment", "1002", 1, 0, "4645")

    zip_path = store.export_feedback_zip(tmp_path / "recon.zip")
    pack = load_feedback_zip(zip_path)
    assert pack.integrity_ok is True

    reconciled = reconcile_packs([pack], seed_dir=seed_dir)
    assert reconciled["has_high_items"] is False
    assert reconciled["summary"]["has_high_items"] is False
    assert "has_high_items=False" in reconciled["data_notice"]
    assert reconciled["flywheel_used"] is False

    by_target = {(p["target_type"], p["target_id"]): p for p in reconciled["proposals"]}

    sub_157 = by_target[("hero", "157")]["submissions"][0]
    m_157 = {m["item_id"]: m for m in sub_157["item_metrics"]}
    assert m_157["3430"]["source"] == "16.24_hero_recs"
    assert m_157["3430"]["sample_games"] == 850747
    assert m_157["3430"]["item_label"] == LABEL_DATA_CONFIRMED
    assert m_157["6697"]["source"] == "16.24_hero_recs"
    assert m_157["6697"]["sample_games"] == 4014
    assert m_157["6697"]["item_label"] == LABEL_CONFLICT_LOW_WR
    assert sub_157["label"] == LABEL_CONFLICT_LOW_WR

    sub_37 = by_target[("hero", "37")]["submissions"][0]
    m_37 = {m["item_id"]: m for m in sub_37["item_metrics"]}
    assert m_37["4011"]["source"] == "16.24_hero_recs"
    assert m_37["4011"]["sample_games"] == 70245
    assert m_37["4011"]["item_label"] == LABEL_DATA_CONFIRMED

    sub_114 = by_target[("hero", "114")]["submissions"][0]
    m_114 = {m["item_id"]: m for m in sub_114["item_metrics"]}
    assert m_114["3430"]["source"] == "16.24_hero_recs"
    assert m_114["3430"]["sample_games"] == 1035
    assert m_114["3430"]["item_label"] == LABEL_HIGH_ELO_ALPHA
    assert sub_114["label"] == LABEL_HIGH_ELO_ALPHA

    sub_3081 = by_target[("special_augment", "3081")]["submissions"][0]
    m_3081 = {m["item_id"]: m for m in sub_3081["item_metrics"]}
    assert m_3081["3153"]["source"] == "16.24_augment_items"
    assert m_3081["3153"]["sample_games"] == 687643
    assert m_3081["3153"]["item_label"] == LABEL_DATA_CONFIRMED
    assert m_3081["3032"]["source"] == "16.24_augment_items"
    assert m_3081["3032"]["sample_games"] == 72071
    assert m_3081["3032"]["item_label"] == LABEL_HIGH_ELO_ALPHA
    assert sub_3081["label"] == LABEL_HIGH_ELO_ALPHA

    sub_1002 = by_target[("special_augment", "1002")]["submissions"][0]
    m_1002 = {m["item_id"]: m for m in sub_1002["item_metrics"]}
    assert m_1002["4645"]["source"] == "insufficient"
    assert m_1002["4645"]["sample_games"] == 0
    assert sub_1002["label"] == LABEL_NEUTRAL_INSUFFICIENT

    # Now supply synthetic flywheel SQLite DB with 25 matches (20W/5L) for 1002 + 4645.
    fw_db = _create_synthetic_flywheel_db(
        tmp_path / "synthetic_flywheel.db",
        augment_id="1002",
        win_item="4645",
        total_matches=25,
        win_count=20,
    )
    reconciled_fw = reconcile_packs([pack], seed_dir=seed_dir, flywheel_db=fw_db)
    assert reconciled_fw["flywheel_used"] is True
    assert reconciled_fw["flywheel_match_count"] == 25

    by_target_fw = {(p["target_type"], p["target_id"]): p for p in reconciled_fw["proposals"]}
    sub_1002_fw = by_target_fw[("special_augment", "1002")]["submissions"][0]
    m_1002_fw = {m["item_id"]: m for m in sub_1002_fw["item_metrics"]}
    assert m_1002_fw["4645"]["source"] == "flywheel_warehouse"
    assert m_1002_fw["4645"]["flywheel_games"] == 25
    assert m_1002_fw["4645"]["flywheel_wins"] == 20
    assert m_1002_fw["4645"]["sample_games"] == 25
    assert m_1002_fw["4645"]["item_label"] == LABEL_DATA_CONFIRMED
    assert sub_1002_fw["label"] == LABEL_DATA_CONFIRMED


def test_entity_safe_redaction_multipack_merge_and_e2e_cli(
    tmp_path: Path, offline_env: dict[str, Any]
) -> None:
    prod_before = _snapshot_prod_hashes()
    baseline = offline_env["baseline"]
    seed_dir = offline_env["seed_dir"]

    # Unit check on sanitize_authority_text preserving all 5 canonical entities
    raw_sample = (
        "我单排电一大师400lp，在艾欧尼亚宗师和Master局实测："
        "破败王者之刃、武器大师、卡牌大师、仆从大师和大师铸就都很强。"
    )
    cleaned, hits = sanitize_authority_text(raw_sample, extra_forbidden_tokens=["阿强"])
    assert hits
    for entity in ("破败王者之刃", "武器大师", "卡牌大师", "仆从大师", "大师铸就"):
        assert entity in cleaned
    for leaked in ("电一", "400lp", "艾欧尼亚", "宗师", "Master", "单排"):
        assert leaked.lower() not in cleaned.lower()

    # Build Pack A (阿强)
    ws_a = tmp_path / "ws_a"
    store_a = CalibrationLoggerStore(ws_a, baseline)
    store_a.update_expert_profile(
        ExpertProfile(
            nickname="阿强",
            server="电一",
            rank_tier="单排大师400点",
            notes="艾欧尼亚宗师号",
        )
    )
    store_a.record_open_target("hero", "157")
    store_a.record_search("阿强电一400lp破败王者之刃", 3)
    store_a.replace_slot_item("hero", "157", 0, 0, "6672")
    store_a.update_advice(
        "hero",
        "157",
        condition_tags=["vs_tank"],
        advice_text="我单排电一大师400lp，觉得破败王者之刃和武器大师拿大师铸就很强，对面肉多换法穿",
    )
    store_a.record_dwell("hero", "157", 15000)

    store_a.record_open_target("hero", "4")
    store_a.replace_slot_item("hero", "4", 0, 0, "4645")
    store_a.update_advice(
        "hero",
        "4",
        advice_text="卡牌大师搭配仆从大师打法很稳，携带绝密代号888标记。",
    )
    store_a.upsert_global_insight(
        category="item_priority",
        title="电一单排大师400点理解：武器大师与大师铸就",
        content="艾欧尼亚宗师和Master高分玩家实测破败王者之刃、卡牌大师与仆从大师优先级极高。",
        related_hero_ids=["157", "4"],
        related_item_ids=["3153", "4645"],
    )
    zip_a = store_a.export_feedback_zip(tmp_path / "packs" / "pack_alpha_aq_secret.zip")
    session_a = store_a.state.session_id

    # Build Pack B (老王) — agrees on hero 4, diverges on hero 157
    ws_b = tmp_path / "ws_b"
    store_b = CalibrationLoggerStore(ws_b, baseline)
    store_b.update_expert_profile(
        ExpertProfile(
            nickname="老王",
            server="峡谷之巅",
            rank_tier="最强王者900点",
            notes="韩服常驻号",
        )
    )
    store_b.record_open_target("hero", "157")
    store_b.replace_slot_item("hero", "157", 0, 0, "3085")
    store_b.update_advice("hero", "157", advice_text="峡谷之巅王者局更推荐3085起手")
    store_b.record_open_target("hero", "4")
    store_b.replace_slot_item("hero", "4", 0, 0, "4645")
    zip_b = store_b.export_feedback_zip(tmp_path / "packs" / "pack_beta_lw_secret.zip")
    session_b = store_b.state.session_id

    # Direct reconciliation & multi-pack consensus/divergence check
    packs = [load_feedback_zip(zip_a), load_feedback_zip(zip_b)]
    assert all(p.integrity_ok for p in packs)
    reconciled = reconcile_packs(packs, seed_dir=seed_dir)
    assert len(reconciled["submitters"]) == 2
    assert [s["submitter_id"] for s in reconciled["submitters"]] == ["Submitter-A", "Submitter-B"]

    props_by_key = {(p["target_type"], p["target_id"]): p for p in reconciled["proposals"]}
    prop_4 = props_by_key[("hero", "4")]
    prop_157 = props_by_key[("hero", "157")]

    assert prop_4["consensus_summary"]["submission_count"] == 2
    assert prop_4["consensus_summary"]["submitter_ids"] == ["Submitter-A", "Submitter-B"]
    assert prop_4["consensus_summary"]["slot0_consensus"] is True
    assert prop_4["consensus_summary"]["full_build_consensus"] is True
    assert prop_4["consensus_summary"]["divergent_item_ids"] == []

    assert prop_157["consensus_summary"]["submission_count"] == 2
    assert prop_157["consensus_summary"]["submitter_ids"] == ["Submitter-A", "Submitter-B"]
    assert prop_157["consensus_summary"]["slot0_consensus"] is False
    assert prop_157["consensus_summary"]["full_build_consensus"] is False
    assert {"6672", "3085"}.issubset(set(prop_157["consensus_summary"]["divergent_item_ids"]))

    sub_a_157 = prop_157["submissions"][0]
    assert sub_a_157["trace"]["dwell_seconds"] == 15.0
    assert sub_a_157["trace"]["revision_count"] >= 2
    assert sub_a_157["trace"]["selection_sequence"]
    assert sub_a_157["trace"]["search_queries"] == ["阿强电一400lp破败王者之刃"]

    # End-to-end CLI execution (including UTF-8 stdout reconfiguration under restrictive PYTHONIOENCODING)
    cli_out = tmp_path / "中文输出目录_cli_audit_out"
    fw_db = _create_synthetic_flywheel_db(tmp_path / "cli_fw.db")
    proc = _run_cli(
        "--input",
        str(zip_a),
        str(zip_b),
        "--out",
        str(cli_out),
        "--seed-dir",
        str(seed_dir),
        "--flywheel-db",
        str(fw_db),
        "--redact-token",
        "绝密代号888",
        env_overrides={"PYTHONIOENCODING": "ascii"},
    )
    assert proc.returncode == 0, f"CLI failed: stdout={proc.stdout}\nstderr={proc.stderr}"
    cli_summary = json.loads(proc.stdout)
    assert cli_summary["ok"] is True
    assert cli_summary["pack_count"] == 2
    assert cli_summary["target_count"] == 2
    assert cli_summary["zero_leak_verified"] is True
    assert cli_summary["has_high_items"] is False
    assert cli_summary["flywheel_used"] is True
    assert cli_summary["flywheel_match_count"] == 25
    assert isinstance(cli_summary["label_counts"], dict)

    expected_keys = {
        "owner_audit_report",
        "owner_audit_full",
        "blind_audit_bundle",
        "blind_audit_prompt",
        "audit_verdict_schema",
    }
    assert set(cli_summary["outputs"].keys()) == expected_keys
    for out_path_str in cli_summary["outputs"].values():
        p = Path(out_path_str)
        assert p.is_file()
        assert p.stat().st_size > 0

    blind_bundle_text = Path(cli_summary["outputs"]["blind_audit_bundle"]).read_text(encoding="utf-8")
    blind_prompt_text = Path(cli_summary["outputs"]["blind_audit_prompt"]).read_text(encoding="utf-8")
    owner_report_text = Path(cli_summary["outputs"]["owner_audit_report"]).read_text(encoding="utf-8")
    owner_full_data = json.loads(
        Path(cli_summary["outputs"]["owner_audit_full"]).read_text(encoding="utf-8")
    )
    blind_bundle_data = json.loads(blind_bundle_text)
    schema_data = json.loads(
        Path(cli_summary["outputs"]["audit_verdict_schema"]).read_text(encoding="utf-8")
    )

    # Structural key exclusion check across entire blind_audit_bundle.json tree
    forbidden_keys = {
        "expert_profile",
        "pack_path",
        "session_id",
        "nickname",
        "server",
        "rank_tier",
        "notes",
    }

    def _walk_keys(node: Any) -> set[str]:
        found: set[str] = set()
        if isinstance(node, dict):
            for k, v in node.items():
                found.add(str(k))
                found |= _walk_keys(v)
        elif isinstance(node, list):
            for item in node:
                found |= _walk_keys(item)
        return found

    assert not (forbidden_keys & _walk_keys(blind_bundle_data))
    assert blind_bundle_data["data_context"]["has_high_items"] is False
    assert blind_bundle_data["submitter_ids"] == ["Submitter-A", "Submitter-B"]
    assert [p["proposal_id"] for p in blind_bundle_data["proposals"]] == ["Proposal-001", "Proposal-002"]

    # Zero-leak assertion across blind_audit_bundle.json and blind_audit_prompt.md
    forbidden_leaks = (
        "阿强",
        "老王",
        "电一",
        "峡谷之巅",
        "单排大师400点",
        "大师400点",
        "400点",
        "400lp",
        "艾欧尼亚",
        "宗师",
        "最强王者900点",
        "900点",
        "韩服",
        "高分玩家",
        "绝密代号888",
        "pack_alpha_aq_secret",
        "pack_beta_lw_secret",
        session_a,
        session_b,
    )
    for target_name, content in (
        ("blind_audit_bundle.json", blind_bundle_text),
        ("blind_audit_prompt.md", blind_prompt_text),
    ):
        low = content.lower()
        for tok in forbidden_leaks:
            assert tok.lower() not in low, f"Leaked {tok!r} into {target_name}"
        assert not re.search(r"\b(?:master|grandmaster|challenger)\b", content, re.IGNORECASE), (
            f"Leaked English rank term into {target_name}"
        )
        assert not re.search(r"(?<!武器)(?<!卡牌)(?<!仆从)大师(?!铸就)", content), (
            f"Leaked bare '大师' into {target_name}"
        )
        assert not re.search(r"(?<!破败)王者(?!之刃)", content), (
            f"Leaked bare '王者' into {target_name}"
        )

        # All 5 canonical entities MUST remain intact
        for entity in ("破败王者之刃", "武器大师", "卡牌大师", "仆从大师", "大师铸就"):
            assert entity in content, f"Missing protected entity {entity!r} in {target_name}"

    # Owner artifacts must retain attribution for audit traceability
    assert "阿强" in owner_report_text
    assert "老王" in owner_report_text
    assert "电一" in owner_report_text
    assert session_a in owner_report_text
    assert owner_full_data["submitters"][0]["expert_profile"]["nickname"] == "阿强"

    # Schema verification
    verdict_enum = schema_data["properties"]["verdicts"]["items"]["properties"]["verdict"]["enum"]
    assert tuple(verdict_enum) == AUDIT_VERDICT_ENUM

    # Zero Markdown bold asterisks in rendered reports
    assert "**" not in owner_report_text
    assert "**" not in blind_prompt_text

    # Zero mutation of production JSON assets
    assert _snapshot_prod_hashes() == prod_before


def test_review_r1_regressions_profile_tokens_stats_text_and_component_upgrade(
    tmp_path: Path, offline_env: dict[str, Any]
) -> None:
    baseline = offline_env["baseline"]
    seed_dir = offline_env["seed_dir"]
    store = offline_env["store"]
    catalog = offline_env["catalog"]
    special_db = offline_env["special_db"]
    exclusion_db = offline_env["exclusion_db"]

    # 1. Normal gameplay stat wording ("100点技能急速", "500点护盾") and "Master Yi" must survive intact,
    # while rank LP ("400点", "400LP") is still stripped.
    stat_text = "这套100点技能急速加500点护盾打Master Yi很好用，我单排400点实测"
    cleaned, _hits = sanitize_authority_text(stat_text)
    assert "100点技能急速" in cleaned
    assert "500点护盾" in cleaned
    assert "Master Yi" in cleaned
    assert "400点" not in cleaned

    # 2. Forward 800G component upgrade 3076 (slot 1) -> 3075 (slot 4) is legal; reverse is still RIOT_SHOP_MUTEX.
    fwd_findings = check_calibrated_build_rules(
        target_type="hero",
        target_id="36",
        slots=_make_slots({0: [("3084", True)], 1: [("3076", False)], 3: [("3075", False)]}),
        trap_items=[],
        store=store,
        catalog=catalog,
        special_db=special_db,
        exclusion_db=exclusion_db,
    )
    assert not any(f.rule_id == "RIOT_SHOP_MUTEX" for f in fwd_findings)

    rev_findings = check_calibrated_build_rules(
        target_type="hero",
        target_id="36",
        slots=_make_slots({0: [("3084", True)], 1: [("3075", False)], 3: [("3076", False)]}),
        trap_items=[],
        store=store,
        catalog=catalog,
        special_db=special_db,
        exclusion_db=exclusion_db,
    )
    assert any(f.rule_id == "RIOT_SHOP_MUTEX" and f.severity == "ERROR" for f in rev_findings)

    # 3. Legitimate profiles with "高分段", hero/item notes ("常玩 亚索 / 破败"), or generic template words
    # MUST NOT crash generate_audit_outputs zero-leak checks.
    profiles = (
        ("p1", ExpertProfile(nickname="校准甲", server="暗影岛", rank_tier="高分段", notes="常玩 亚索 / 破败")),
        ("p2", ExpertProfile(nickname="校准乙", server="班德尔城", rank_tier="高分段", notes="偏好 版本 英雄 常规 出装")),
    )
    for tag, prof in profiles:
        ws = CalibrationLoggerStore(tmp_path / f"ws_{tag}", baseline)
        ws.update_expert_profile(prof)
        ws.replace_slot_item("hero", "157", 0, 0, "3430")
        ws.update_advice("hero", "157", advice_text="100点技能急速配破败王者之刃顺手")
        zpath = ws.export_feedback_zip(tmp_path / f"{tag}.zip")
        loaded = load_feedback_zip(zpath)
        rec = reconcile_packs([loaded], seed_dir=seed_dir)
        out_paths = generate_audit_outputs(rec, tmp_path / f"out_{tag}")
        owner_md = out_paths["owner_audit_report"].read_text(encoding="utf-8")
        prompt_md = out_paths["blind_audit_prompt"].read_text(encoding="utf-8")
        bundle_txt = out_paths["blind_audit_bundle"].read_text(encoding="utf-8")
        assert "**" not in owner_md
        assert "**" not in prompt_md
        assert prof.nickname not in prompt_md
        assert prof.nickname not in bundle_txt
        assert prof.server not in prompt_md
        assert prof.server not in bundle_txt
        assert "100点技能急速" in prompt_md
        assert "破败王者之刃" in prompt_md
