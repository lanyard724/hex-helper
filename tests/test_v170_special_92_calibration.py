"""Tests for deterministic 92-entry special_augment_builds.json calibration (Task 4)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from hex_helper.data.special_builds import BUNDLED_DB_PATH, SpecialAugmentDatabase

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "audit_special_builds_92.py"
REPORT_PATH = ROOT / "data" / "benchmarks" / "special_92_calibration_report.md"


def test_audit_special_builds_92_verify_cli_exits_zero() -> None:
    res = subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT_PATH), "--verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert "VERIFY_OK" in res.stdout


def test_all_92_entries_have_slot_tiers_audit_meta_and_reduced_hijack_footprint() -> None:
    db = SpecialAugmentDatabase(bundled_path=BUNDLED_DB_PATH, user_override_path=BUNDLED_DB_PATH)
    assert len(db.entries) == 92

    trans_cnt = sum(1 for e in db.entries if e.transformative)
    offp_cnt = sum(1 for e in db.entries if e.allow_off_profile)
    filt_cnt = sum(1 for e in db.entries if e.filter_core_items_by_hero)

    # Massive systemic de-hijack compared to v1.6.5 (70 trans / 35 offp / 3 filt)
    assert trans_cnt <= 32
    assert offp_cnt <= 14
    assert filt_cnt >= 72

    for e in db.entries:
        assert e.audit_status in ("blind_audited_v1", "systemic_data_v17", "verified_keep_v17")
        assert len(e.slot_tiers) >= 1
        assert all(1 <= t.slot <= 6 and 1 <= len(t.items) <= 4 for t in e.slot_tiers)

    # Verify key blind-audited contracts
    sp_1048 = db.get_by_id("1048")
    assert sp_1048 is not None and sp_1048.transformative is False and "3430" not in sp_1048.core_items
    sp_1048_ap = sp_1048.apply_profile_override("AP")
    assert sp_1048_ap.core_items == () and sp_1048_ap.slot_tiers == ()

    sp_3163 = db.get_by_id("3163")
    assert sp_3163 is not None and sp_3163.force_items == () and "4011" not in sp_3163.core_items
    sp_3163_sup = sp_3163.apply_profile_override("SUPPORT")
    assert sp_3163_sup.force_items == ("6617",)
    assert any(t.slot == 1 and t.force and "6617" in t.items for t in sp_3163_sup.slot_tiers)

    sp_3058 = db.get_by_id("3058")
    assert sp_3058 is not None and sp_3058.transformative is False and sp_3058.penalize_tags == ()
    assert not (set(sp_3058.core_items) & {"6676", "3031", "3074", "3072"})

    sp_3063 = db.get_by_id("3063")
    assert sp_3063 is not None and "3084" in sp_3063.forbid_items and "3084" not in sp_3063.core_items

    # Verify calibration report exists and respects zero-asterisk / zero-tilde formatting
    assert REPORT_PATH.is_file()
    md = REPORT_PATH.read_text(encoding="utf-8")
    assert "**" not in md
    assert "~" not in md and "～" not in md
    assert "92 / 92" in md
    assert "| transformative=true 条数 | 70 / 92 | 32 / 92 |" in md
    assert "| allow_off_profile=true 条数 | 35 / 92 | 11 / 92 |" in md
    assert "| filter_core_items_by_hero=true 条数 | 3 / 92 | 78 / 92 |" in md
    assert "`blind_audited_v1`: 13，`systemic_data_v17`: 68，`verified_keep_v17`: 11" in md
    assert "剔除无" not in md


def test_1092_ap_override_clears_crit_tags_and_gives_zero_synergy_to_3430() -> None:
    """1092 profile_overrides.AP must clear CriticalStrike tags/stat_keys so 3430 gets zero augment_synergy on AP mages."""
    from hex_helper.scoring.build_eval_benchmark import load_1624_benchmark_store
    from hex_helper.scoring.matchup_optimizer import build_next_buy_plan, optimize_next_items

    db = SpecialAugmentDatabase(bundled_path=BUNDLED_DB_PATH, user_override_path=BUNDLED_DB_PATH)
    sp_1092 = db.get_by_id("1092")
    assert sp_1092 is not None
    sp_1092_ap = sp_1092.apply_profile_override("AP")
    assert sp_1092_ap.required_tags == ()
    assert sp_1092_ap.stat_keys == ()

    store = load_1624_benchmark_store(ROOT / "build" / "bundled_seed")
    info_3430 = store.get_item_info("3430")
    assert sp_1092_ap.item_meets_stat_or_tag_synergy(info_3430, "3430") is False

    for hid in ("112", "134", "63"):
        thr, recs = optimize_next_items(store, hid, (), 3000.0, ("1092",), (), (), limit=8, collect_breakdown=True)
        r3430 = next((r for r in recs if r.item_id == "3430"), None)
        if r3430 is not None:
            assert r3430.score_breakdown.get("augment_synergy", 0.0) == 0.0
        plan = build_next_buy_plan(store, hid, (), 3000.0, recs, threat=thr, selected_augments=("1092",))
        assert plan is not None and "3430" not in plan.remaining_build_ids


def test_calibrate_all_92_is_idempotent_with_consistent_1996_meta() -> None:
    """Running calibrate_all_92 a second time on calibrated output must be byte-for-byte idempotent."""
    from collections import Counter
    import importlib.util

    spec = importlib.util.spec_from_file_location("audit_special_builds_92", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    cal1 = json.loads(BUNDLED_DB_PATH.read_text(encoding="utf-8"))
    cal2, _ = mod.calibrate_all_92(cal1, mod.FLYWHEEL_DB_DEFAULT)
    assert cal2 == cal1

    statuses = Counter(e["audit_meta"]["status"] for e in cal1["archetypes"])
    assert statuses == {"blind_audited_v1": 13, "systemic_data_v17": 68, "verified_keep_v17": 11}

    e1996 = next(e for e in cal1["archetypes"] if str(e["id"]) == "1996")
    assert e1996["filter_core_items_by_hero"] is False
    assert "开启英雄过滤" not in e1996["audit_meta"]["summary"]
    assert "未过滤" in e1996["audit_meta"]["summary"]
