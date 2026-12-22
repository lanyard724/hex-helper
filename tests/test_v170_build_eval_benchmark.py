"""Unit & integration tests for HexHelper v1.7.0 dual-track Build Eval Benchmark."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.data.provider import DatasetDescriptor, ItemStaticInfo  # noqa: E402
from hex_helper.data.static_assets import StaticAssetsManager  # noqa: E402
from hex_helper.data.store import DataStore  # noqa: E402
from hex_helper.scoring.build_eval_benchmark import (  # noqa: E402
    FORBIDDEN_HYPERBOLE_TOKENS,
    INVARIANT_KEYS,
    GoldScenario,
    _compute_ordered_ndcg3,
    compare_build_eval_reports,
    evaluate_flywheel_winners,
    evaluate_gold_scenarios,
    load_1624_benchmark_store,
    load_gold_scenarios,
    render_build_eval_markdown,
    run_full_build_eval,
)

BUNDLED_SEED = REPO_ROOT / "build" / "bundled_seed"
GOLD_FILE = REPO_ROOT / "data" / "benchmarks" / "build_eval_gold_v1.json"
CLI_SCRIPT = REPO_ROOT / "scripts" / "run_build_eval_benchmark.py"

BLIND_AUDITED_13: frozenset[str] = frozenset(
    {
        "1002",
        "1015",
        "1029",
        "1048",
        "1056",
        "1092",
        "3048",
        "3049",
        "3058",
        "3059",
        "3063",
        "3086",
        "3163",
    }
)


def _create_synthetic_store(root: Path) -> DataStore:
    static = StaticAssetsManager(root, proxy_url="", fetcher=lambda _u: b"{}")
    static.items = {
        "6655": ItemStaticInfo(
            "6655", "卢登的回声", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100.0}, category="complete_equipment"
        ),
        "2503": ItemStaticInfo(
            "2503", "黯炎火炬", 2800, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 80.0}, category="complete_equipment"
        ),
        "4645": ItemStaticInfo(
            "4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"
        ),
        "3089": ItemStaticInfo(
            "3089", "灭世者的死亡之帽", 3500, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"
        ),
        "3157": ItemStaticInfo(
            "3157", "中娅沙漏", 3250, ("Armor", "SpellDamage"), {"FlatMagicDamageMod": 105.0}, category="complete_equipment"
        ),
        "3135": ItemStaticInfo(
            "3135", "虚空之杖", 3000, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 95.0}, category="complete_equipment"
        ),
        "6653": ItemStaticInfo(
            "6653", "兰德里的折磨", 3000, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 70.0, "FlatHPPoolMod": 300.0}, category="complete_equipment"
        ),
        "3020": ItemStaticInfo(
            "3020", "法师之靴", 1100, ("Boots", "MagicPenetration"), {}, category="boots"
        ),
        "3031": ItemStaticInfo(
            "3031", "无尽之刃", 3500, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"
        ),
        "6676": ItemStaticInfo(
            "6676", "收集者", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 50.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"
        ),
        "3036": ItemStaticInfo(
            "3036", "多米尼克领主的致意", 3300, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"
        ),
        "6696": ItemStaticInfo(
            "6696", "公理圆弧", 2750, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 55.0}, category="complete_equipment"
        ),
        "3084": ItemStaticInfo(
            "3084", "心之钢", 3000, ("Health", "HealthRegen"), {"FlatHPPoolMod": 900.0}, category="complete_equipment"
        ),
        "3068": ItemStaticInfo(
            "3068", "日炎圣盾", 2800, ("Health", "Armor"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 50.0}, category="complete_equipment"
        ),
        "3075": ItemStaticInfo(
            "3075", "荆棘之甲", 2450, ("Health", "Armor"), {"FlatHPPoolMod": 150.0, "FlatArmorMod": 75.0}, category="complete_equipment", has_grievous=True
        ),
        "3110": ItemStaticInfo(
            "3110", "冰霜之心", 2500, ("Armor", "Mana"), {"FlatArmorMod": 75.0}, category="complete_equipment"
        ),
        "3143": ItemStaticInfo(
            "3143", "兰顿之兆", 2700, ("Health", "Armor"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 75.0}, category="complete_equipment"
        ),
    }
    static.hero_cn_names = {
        "99": "拉克丝",
        "236": "卢锡安",
        "54": "墨菲特",
        "32": "阿木木",
        "103": "阿狸",
        "112": "维克托",
        "51": "凯特琳",
        "18": "崔丝塔娜",
        "222": "金克丝",
        "36": "蒙多医生",
    }
    static.hero_aliases = {
        "99": "Lux",
        "236": "Lucian",
        "54": "Malphite",
        "32": "Amumu",
        "103": "Ahri",
        "112": "Viktor",
        "51": "Caitlyn",
        "18": "Tristana",
        "222": "Jinx",
        "36": "DrMundo",
    }

    static_dir = root / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    dd_data = {}
    item_meta = {}
    for iid, info in static.items.items():
        dd_data[iid] = {
            "name": info.name,
            "gold": {"total": info.gold, "purchasable": True},
            "tags": list(info.tags),
            "stats": dict(info.stats),
            "maps": {"12": True},
        }
        item_meta[iid] = {
            "name": info.name,
            "category": info.category,
            "gold": info.gold,
            "types": list(info.tags),
        }
    (static_dir / "ddragon_items.json").write_text(
        json.dumps({"data": dd_data}, ensure_ascii=False), encoding="utf-8"
    )
    (static_dir / "tencent_heroes.json").write_text(
        json.dumps(
            {
                "hero": [
                    {
                        "heroId": hid,
                        "alias": static.hero_aliases.get(hid, hid),
                        "name": cname,
                        "title": cname,
                    }
                    for hid, cname in static.hero_cn_names.items()
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    ds_dir = root / "datasets" / "16.24" / "normal"
    ds_dir.mkdir(parents=True, exist_ok=True)
    (ds_dir / "item_metadata.json").write_text(
        json.dumps(item_meta, ensure_ascii=False), encoding="utf-8"
    )
    (ds_dir / "meta.json").write_text(json.dumps({"patch": "16.24", "mode": "normal"}), encoding="utf-8")
    (ds_dir / "heroes.json").write_text(
        json.dumps(
            {
                "99": {"name": "拉克丝", "games": 10000, "wins": 5200, "win_rate": 0.52},
                "236": {"name": "卢锡安", "games": 10000, "wins": 5100, "win_rate": 0.51},
                "54": {"name": "墨菲特", "games": 10000, "wins": 5000, "win_rate": 0.50},
                "32": {"name": "阿木木", "games": 10000, "wins": 5000, "win_rate": 0.50},
            }
        ),
        encoding="utf-8",
    )
    (ds_dir / "augments.json").write_text(json.dumps({}), encoding="utf-8")
    (ds_dir / "hero_augments.json").write_text(json.dumps({}), encoding="utf-8")
    (ds_dir / "core_builds.json").write_text(
        json.dumps(
            {
                "99": [
                    {
                        "items": ["6655", "4645", "3089"],
                        "ordered": True,
                        "games": 8000,
                        "wins": 4400,
                        "win_rate": 0.55,
                        "pick_rate": 0.50,
                    }
                ],
                "236": [
                    {
                        "items": ["6676", "3031", "6696"],
                        "ordered": True,
                        "games": 8000,
                        "wins": 4320,
                        "win_rate": 0.54,
                        "pick_rate": 0.50,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (ds_dir / "hero_item_recommendations.json").write_text(
        json.dumps(
            {
                "99": {
                    "6655": {"games": 8000, "wins": 4400, "win_rate": 0.55},
                    "4645": {"games": 7000, "wins": 3780, "win_rate": 0.54},
                    "3089": {"games": 6000, "wins": 3300, "win_rate": 0.55},
                    "3157": {"games": 4000, "wins": 2120, "win_rate": 0.53},
                },
                "236": {
                    "6676": {"games": 8000, "wins": 4240, "win_rate": 0.53},
                    "3031": {"games": 7000, "wins": 3780, "win_rate": 0.54},
                    "6696": {"games": 6000, "wins": 3180, "win_rate": 0.53},
                    "3036": {"games": 4500, "wins": 2430, "win_rate": 0.54},
                },
            }
        ),
        encoding="utf-8",
    )
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "", False),
        ds_dir,
    )
    return store


def _create_synthetic_flywheel_db(
    db_path: Path,
    *,
    populate_slots: bool = False,
) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE warehouse_matches (
                match_key TEXT PRIMARY KEY,
                dataset_patch TEXT,
                dataset_mode TEXT,
                duration_s INTEGER,
                played_at_ms INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE warehouse_ledger (
                match_key TEXT,
                team_id INTEGER,
                hero_id TEXT,
                won INTEGER,
                slot1_item TEXT,
                slot2_item TEXT,
                slot3_item TEXT,
                final_items_json TEXT,
                selected_augments_json TEXT,
                kills INTEGER,
                deaths INTEGER,
                assists INTEGER
            )
            """
        )

        # Match 1: valid 16.24/normal 10-player match >= 600s
        conn.execute(
            "INSERT INTO warehouse_matches VALUES (?, ?, ?, ?, ?)",
            ("m_valid_1", "16.24", "normal", 900, 2000000),
        )
        team100_heroes = [
            ("99", ["6655", "4645", "3089", "3157", "3020"], ["1068"], ("6655", "4645", "3089")),
            ("236", ["6676", "3031", "6696", "3036"], [], ("6676", "3031", "6696")),
            ("103", ["6655", "4645", "3089", "3157"], [], ("", "", "")),
            ("112", ["2503", "4645", "3089", "3157"], ["1002"], ("", "", "")),
            # Winner with only 3 non-boot complete items (< min_complete_items=4) -> excluded
            ("51", ["6676", "3031", "3036", "3020"], [], ("", "", "")),
        ]
        team200_heroes = [
            ("54", ["3075", "3110", "3143", "3068"]),
            ("32", ["3075", "3110", "3143", "3068"]),
            ("18", ["3031", "6676", "3036", "3020"]),
            ("222", ["3031", "6676", "3036", "3020"]),
            ("36", ["3084", "3068", "3110", "3143"]),
        ]
        for hid, items, augs, slots in team100_heroes:
            s1, s2, s3 = slots if populate_slots else ("", "", "")
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("m_valid_1", 100, hid, 1, s1, s2, s3, json.dumps(items), json.dumps(augs), 8, 4, 10),
            )
        for hid, items in team200_heroes:
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("m_valid_1", 200, hid, 0, "", "", "", json.dumps(items), "[]", 4, 8, 6),
            )

        # Match 2: too short (< 600s) -> filtered out by SQL
        conn.execute(
            "INSERT INTO warehouse_matches VALUES (?, ?, ?, ?, ?)",
            ("m_short", "16.24", "normal", 500, 3000000),
        )
        for idx in range(10):
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("m_short", 100 if idx < 5 else 200, "99", 1 if idx < 5 else 0, "6655", "4645", "3089", json.dumps(["6655", "4645", "3089", "3157"]), "[]", 5, 5, 5),
            )

        # Match 3: wrong mode (first-prismatic) -> filtered out by SQL
        conn.execute(
            "INSERT INTO warehouse_matches VALUES (?, ?, ?, ?, ?)",
            ("m_prismatic", "16.24", "first-prismatic", 950, 4000000),
        )
        for idx in range(10):
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("m_prismatic", 100 if idx < 5 else 200, "99", 1 if idx < 5 else 0, "6655", "4645", "3089", json.dumps(["6655", "4645", "3089", "3157"]), "[]", 5, 5, 5),
            )

        # Match 4: partial match (< 10 players) -> filtered out
        conn.execute(
            "INSERT INTO warehouse_matches VALUES (?, ?, ?, ?, ?)",
            ("m_partial", "16.24", "normal", 900, 5000000),
        )
        for idx in range(6):
            conn.execute(
                "INSERT INTO warehouse_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("m_partial", 100 if idx < 3 else 200, "99", 1 if idx < 3 else 0, "", "", "", json.dumps(["6655", "4645", "3089", "3157"]), "[]", 5, 5, 5),
            )

        conn.commit()
    finally:
        conn.close()


def test_gold_scenarios_schema_coverage_and_1624_id_integrity() -> None:
    raw = json.loads(GOLD_FILE.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "1.0"
    scenarios = load_gold_scenarios(GOLD_FILE)
    assert len(scenarios) == 28

    # Frozen dataclass contract
    with pytest.raises(FrozenInstanceError):
        scenarios[0].hero_id = "1"  # type: ignore[misc]

    # All 13 blind-audited augments covered
    blind_augs_seen = {
        aid
        for sc in scenarios
        if sc.category == "blind_audit_v1"
        for aid in sc.selected_augments
    }
    assert BLIND_AUDITED_13 <= blind_augs_seen

    # Categories present
    cats = {sc.category for sc in scenarios}
    assert cats == {"blind_audit_v1", "systemic_guard", "preservation"}

    # Every hero_id and item_id exists in 16.24 bundled_seed
    store = load_1624_benchmark_store(BUNDLED_SEED)
    for sc in scenarios:
        assert store.get_hero(sc.hero_id) is not None, f"Invalid hero_id {sc.hero_id} in {sc.scenario_id}"
        for ehid, eitems in (*sc.enemy_specs, *sc.ally_specs):
            assert store.get_hero(ehid) is not None, f"Invalid comp hero_id {ehid} in {sc.scenario_id}"
            for iid in eitems:
                assert not store.get_item_info(iid).name.startswith("装备#"), f"Invalid item {iid}"

        all_referenced_items: list[str] = list(sc.my_items) + list(sc.must_exclude_plan) + list(sc.expect_slot1_any_of)
        if sc.must_include_top_k is not None:
            all_referenced_items.extend(sc.must_include_top_k[1])
        if sc.must_exclude_top_k is not None:
            all_referenced_items.extend(sc.must_exclude_top_k[1])
        for iid in all_referenced_items:
            assert len(iid) == 4 and iid.isdigit(), f"Non-4-digit item {iid} in {sc.scenario_id}"
            info = store.get_item_info(iid)
            assert not info.name.startswith("装备#"), f"Item {iid} missing in 16.24 seed ({sc.scenario_id})"

    # Evaluate against offline 16.24 store
    gold_report = evaluate_gold_scenarios(store, scenarios)
    assert gold_report["track"] == "gold_blind_audit"
    assert gold_report["total"] == 28
    assert gold_report["trap_checks_total"] >= 20
    assert gold_report["preservation_total"] == 5
    assert len(gold_report["results"]) == 28


def test_flywheel_pending_vs_active_slot_order_ndcg3_and_no_blackbox_score(tmp_path: Path) -> None:
    store = _create_synthetic_store(tmp_path)
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scenarios": [
                    {
                        "scenario_id": "S_LUX_CLEAN",
                        "source_ref": "test",
                        "category": "preservation",
                        "description": "Lux core item check",
                        "hero_id": "99",
                        "selected_augments": [],
                        "my_items": [],
                        "my_gold": 3000,
                        "expect_slot1_any_of": ["6655"],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 1) Empty slot1_item -> PENDING_V165_TELEMETRY & slot_order_ndcg3 is None
    db_pending = tmp_path / "flywheel_pending.db"
    _create_synthetic_flywheel_db(db_pending, populate_slots=False)
    report_pending = run_full_build_eval(tmp_path, gold_path, db_pending, max_matches=300)

    assert set(report_pending.keys()) == {
        "schema_version",
        "generated_at",
        "patch",
        "track1_gold",
        "track2_flywheel",
    }
    for banned_score_key in ("score", "overall_score", "total_score", "combined_score", "composite_score"):
        assert banned_score_key not in report_pending

    t2_pend = report_pending["track2_flywheel"]
    assert t2_pend["matches_evaluated"] == 1
    assert t2_pend["winners_evaluated"] == 4  # 5th winner had only 3 non-boot complete items
    assert t2_pend["slot_order_ndcg3"] is None
    assert t2_pend["slot_order_status"] == "PENDING_V165_TELEMETRY"
    assert set(t2_pend["cohorts"].keys()) == {"all", "regular", "special"}
    assert set(t2_pend["invariants"].keys()) == set(INVARIANT_KEYS)
    # Endgame armor tanks on team200 cause 236 Lucian to leak 3036 in endgame probe on current v1.6.5,
    # while clean 0-item slot1_in_final_rate remains unaffected.
    assert t2_pend["cohorts"]["all"]["slot1_in_final_rate"] >= 0.5

    # 2) Populated slot1_item..slot3_item -> ACTIVE & slot_order_ndcg3 float in [0, 1]
    db_active = tmp_path / "flywheel_active.db"
    _create_synthetic_flywheel_db(db_active, populate_slots=True)
    t2_act = evaluate_flywheel_winners(store, db_active, max_matches=300)
    assert t2_act["slot_order_status"] == "ACTIVE"
    assert isinstance(t2_act["slot_order_ndcg3"], float)
    assert 0.0 <= t2_act["slot_order_ndcg3"] <= 1.0
    assert t2_act["slot_order_rows"] == 2

    # Ordered NDCG@3 property check: exact match > swapped slot1/slot2
    exact = _compute_ordered_ndcg3(["6655", "4645", "3089"], ["6655", "4645", "3089"])
    swapped = _compute_ordered_ndcg3(["4645", "6655", "3089"], ["6655", "4645", "3089"])
    disjoint = _compute_ordered_ndcg3(["3084", "3068", "3075"], ["6655", "4645", "3089"])
    assert exact == pytest.approx(1.0)
    assert swapped < exact
    assert disjoint == 0.0


def test_compare_build_eval_reports_and_markdown_hygiene() -> None:
    baseline = {
        "schema_version": "1.0",
        "generated_at": "2026-12-18T00:00:00+00:00",
        "patch": "16.24",
        "track1_gold": {
            "total": 2,
            "passed": 1,
            "pass_rate": 0.5,
            "trap_checks_total": 1,
            "trap_checks_passed": 0,
            "trap_interception_rate": 0.0,
            "preservation_total": 1,
            "preservation_passed": 1,
            "preservation_pass_rate": 1.0,
            "by_category": {
                "blind_audit_v1": {"total": 1, "passed": 0, "pass_rate": 0.0},
                "systemic_guard": {"total": 0, "passed": 0, "pass_rate": 0.0},
                "preservation": {"total": 1, "passed": 1, "pass_rate": 1.0},
            },
            "results": [
                {"scenario_id": "A", "category": "blind_audit_v1", "passed": False, "failures": ["leaked 3031*"]},
                {"scenario_id": "B", "category": "preservation", "passed": True, "failures": []},
            ],
        },
        "track2_flywheel": {
            "dataset_patch": "16.24",
            "dataset_mode": "normal",
            "matches_evaluated": 300,
            "winners_evaluated": 1000,
            "slot_order_ndcg3": None,
            "slot_order_status": "PENDING_V165_TELEMETRY",
            "cohorts": {
                "all": {
                    "n": 1000,
                    "slot1_in_final_rate": 0.70,
                    "top3_hit_rate": 0.85,
                    "top5_recall": 0.45,
                    "off_meta_or_neg_top1_rate": 0.12,
                    "transformative_trigger_rate": 0.80,
                    "allow_off_profile_trigger_rate": 0.50,
                },
                "regular": {
                    "n": 100,
                    "slot1_in_final_rate": 0.75,
                    "top3_hit_rate": 0.88,
                    "top5_recall": 0.50,
                    "off_meta_or_neg_top1_rate": 0.05,
                    "transformative_trigger_rate": 0.0,
                    "allow_off_profile_trigger_rate": 0.0,
                },
                "special": {
                    "n": 900,
                    "slot1_in_final_rate": 0.69,
                    "top3_hit_rate": 0.84,
                    "top5_recall": 0.44,
                    "off_meta_or_neg_top1_rate": 0.13,
                    "transformative_trigger_rate": 0.89,
                    "allow_off_profile_trigger_rate": 0.56,
                },
            },
            "invariants": {k: (10 if k == "slot1_late_pen_under_armor_violations" else 0) for k in INVARIANT_KEYS},
            "top_missed_slot1_items": [{"item_id": "3031", "item_name": "无尽~测试*", "count": 12}],
        },
    }
    candidate = {
        "schema_version": "1.0",
        "generated_at": "2026-12-18T01:00:00+00:00",
        "patch": "16.24",
        "track1_gold": {
            "total": 2,
            "passed": 2,
            "pass_rate": 1.0,
            "trap_checks_total": 1,
            "trap_checks_passed": 1,
            "trap_interception_rate": 1.0,
            "preservation_total": 1,
            "preservation_passed": 1,
            "preservation_pass_rate": 1.0,
            "by_category": {
                "blind_audit_v1": {"total": 1, "passed": 1, "pass_rate": 1.0},
                "systemic_guard": {"total": 0, "passed": 0, "pass_rate": 0.0},
                "preservation": {"total": 1, "passed": 1, "pass_rate": 1.0},
            },
            "results": [
                {"scenario_id": "A", "category": "blind_audit_v1", "passed": True, "failures": []},
                {"scenario_id": "B", "category": "preservation", "passed": True, "failures": []},
            ],
        },
        "track2_flywheel": {
            "dataset_patch": "16.24",
            "dataset_mode": "normal",
            "matches_evaluated": 300,
            "winners_evaluated": 1000,
            "slot_order_ndcg3": 0.8125,
            "slot_order_status": "ACTIVE",
            "cohorts": {
                "all": {
                    "n": 1000,
                    "slot1_in_final_rate": 0.75,
                    "top3_hit_rate": 0.89,
                    "top5_recall": 0.49,
                    "off_meta_or_neg_top1_rate": 0.04,
                    "transformative_trigger_rate": 0.25,
                    "allow_off_profile_trigger_rate": 0.08,
                },
                "regular": {
                    "n": 100,
                    "slot1_in_final_rate": 0.76,
                    "top3_hit_rate": 0.88,
                    "top5_recall": 0.50,
                    "off_meta_or_neg_top1_rate": 0.04,
                    "transformative_trigger_rate": 0.0,
                    "allow_off_profile_trigger_rate": 0.0,
                },
                "special": {
                    "n": 900,
                    "slot1_in_final_rate": 0.75,
                    "top3_hit_rate": 0.89,
                    "top5_recall": 0.49,
                    "off_meta_or_neg_top1_rate": 0.04,
                    "transformative_trigger_rate": 0.28,
                    "allow_off_profile_trigger_rate": 0.09,
                },
            },
            "invariants": {k: 0 for k in INVARIANT_KEYS},
            "top_missed_slot1_items": [],
        },
    }

    diff = compare_build_eval_reports(baseline, candidate)
    assert diff["track1_gold"]["pass_rate"]["delta"] == pytest.approx(0.5)
    assert diff["track1_gold"]["trap_interception_rate"]["delta"] == pytest.approx(1.0)
    assert diff["track1_gold"]["passed_delta"] == 1
    assert diff["track1_gold"]["newly_passed_ids"] == ["A"]
    assert diff["track1_gold"]["regressed_ids"] == []

    t2_diff = diff["track2_flywheel"]
    assert t2_diff is not None
    assert t2_diff["cohorts"]["all"]["slot1_in_final_rate"]["delta"] == pytest.approx(0.05)
    assert t2_diff["cohorts"]["all"]["transformative_trigger_rate"]["delta"] == pytest.approx(-0.55)
    assert t2_diff["slot_order_ndcg3"]["delta"] is None
    assert t2_diff["invariants"]["slot1_late_pen_under_armor_violations"]["delta"] == -10

    md_base = render_build_eval_markdown(baseline)
    md_cand = render_build_eval_markdown(candidate, comparison=diff)
    for md in (md_base, md_cand):
        assert "*" not in md
        assert "~" not in md
        assert "～" not in md
        low = md.lower()
        for token in FORBIDDEN_HYPERBOLE_TOKENS:
            assert token.lower() not in low


def test_cli_runner_exit_codes_0_and_2(tmp_path: Path) -> None:
    store = _create_synthetic_store(tmp_path)
    assert store.get_hero("99") is not None
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scenarios": [
                    {
                        "scenario_id": "CLI_LUX",
                        "source_ref": "cli-test",
                        "category": "preservation",
                        "description": "Lux cli smoke",
                        "hero_id": "99",
                        "selected_augments": [],
                        "my_items": [],
                        "my_gold": 3000,
                        "expect_slot1_any_of": ["6655"],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "flywheel.db"
    _create_synthetic_flywheel_db(db_path, populate_slots=True)
    out_json = tmp_path / "out.json"
    out_md = tmp_path / "out.md"

    # Success run (exit 0)
    res_ok = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(CLI_SCRIPT),
            "--seed-dir",
            str(tmp_path),
            "--gold-file",
            str(gold_path),
            "--flywheel-db",
            str(db_path),
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res_ok.returncode == 0, res_ok.stderr
    assert out_json.is_file()
    assert out_md.is_file()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded["track1_gold"]["passed"] == 1
    assert loaded["track2_flywheel"]["slot_order_status"] == "ACTIVE"
    md_text = out_md.read_text(encoding="utf-8")
    assert "*" not in md_text and "~" not in md_text and "～" not in md_text

    # Compare baseline run (exit 0)
    out_md_cmp = tmp_path / "out_cmp.md"
    res_cmp = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(CLI_SCRIPT),
            "--seed-dir",
            str(tmp_path),
            "--gold-file",
            str(gold_path),
            "--skip-flywheel",
            "--compare-baseline",
            str(out_json),
            "--out-md",
            str(out_md_cmp),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res_cmp.returncode == 0, res_cmp.stderr
    assert "基线前后对比" in out_md_cmp.read_text(encoding="utf-8")

    # Missing required inputs -> exit code 2
    for bad_args in (
        ["--seed-dir", str(tmp_path / "missing_seed"), "--gold-file", str(gold_path), "--skip-flywheel"],
        ["--seed-dir", str(tmp_path), "--gold-file", str(tmp_path / "missing_gold.json"), "--skip-flywheel"],
        ["--seed-dir", str(tmp_path), "--gold-file", str(gold_path), "--flywheel-db", str(tmp_path / "missing.db")],
        ["--seed-dir", str(tmp_path), "--gold-file", str(gold_path), "--skip-flywheel", "--compare-baseline", str(tmp_path / "missing_base.json")],
    ):
        res_bad = subprocess.run(
            [sys.executable, "-X", "utf8", str(CLI_SCRIPT), *bad_args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert res_bad.returncode == 2


def test_evaluate_flywheel_winners_respects_max_ingested_at_cutoff(tmp_path: Path) -> None:
    store = _create_synthetic_store(tmp_path)
    db_path = tmp_path / "flywheel_cutoff.db"
    _create_synthetic_flywheel_db(db_path, populate_slots=False)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("ALTER TABLE warehouse_matches ADD COLUMN ingested_at TEXT DEFAULT '2026-12-18T04:00:00Z'")
        conn.execute(
            "UPDATE warehouse_matches SET ingested_at = '2026-12-17T03:00:00Z' WHERE match_key = 'm_valid_1'"
        )
        conn.commit()
    finally:
        conn.close()

    included = evaluate_flywheel_winners(
        store,
        db_path,
        max_matches=50,
        max_ingested_at="2026-12-17T03:51:01Z",
    )
    assert included["matches_evaluated"] == 1
    assert included["max_ingested_at"] == "2026-12-17T03:51:01Z"

    excluded = evaluate_flywheel_winners(
        store,
        db_path,
        max_matches=50,
        max_ingested_at="2026-12-16T00:00:00Z",
    )
    assert excluded["matches_evaluated"] == 0
    assert excluded["winners_evaluated"] == 0
