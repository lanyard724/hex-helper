"""Unit tests for v1.7 Track 1B schema (slot_tiers/audit_meta), baseline alignment & warehouse audit."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import sqlite3
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import flywheel_warehouse_sync as fws
from hex_helper.aram_elo.warehouse_audit import (
    IGNORED_INTERNAL_AUGMENT_IDS,
    _load_default_known_augments,
    audit_warehouse_quality,
)
from hex_helper.calibrator.baseline_loader import (
    build_slots_from_slot_tiers,
    load_offline_baseline,
    resolve_bundled_seed_dir,
)
from hex_helper.data.provider import DatasetDescriptor, ItemStaticInfo
from hex_helper.data.special_builds import (
    SpecialAugmentBuild,
    SpecialAugmentDatabase,
    SpecialSlotTier,
    _parse_entry,
    _parse_slot_tiers,
    _prune_slot_tiers,
)
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_parse_slot_tiers_normalization_validation_and_frozen() -> None:
    raw = [
        {"slot": 0, "items": ["3084"], "force": True},
        {"slot": 7, "items": ["3084"]},
        {"slot": True, "items": ["3084"]},
        {"slot": 1.5, "items": ["3084"]},
        {"slot": "bad", "items": ["3084"]},
        {"slot": 1, "items": ["", "123", "abcd", "12345"]},
        {
            "slot": 1,
            "items": ["123430", "3430", "663039", "3039", "  ", "3084"],
            "force": True,
            "condition": " vs_tank ",
            "note": " first buy ",
        },
        {"slot": "2", "items": ["223032", "3032", "3065"]},
    ]
    parsed = _parse_slot_tiers(raw)
    assert len(parsed) == 2
    assert parsed[0] == SpecialSlotTier(
        slot=1,
        items=("3430", "3039", "3084"),
        force=True,
        condition="vs_tank",
        note="first buy",
    )
    assert parsed[1] == SpecialSlotTier(
        slot=2,
        items=("3032", "3065"),
        force=False,
        condition="",
        note="",
    )

    # Idempotent round-trip on already-parsed tuple
    assert _parse_slot_tiers(parsed) == parsed
    assert _parse_slot_tiers(None) == ()
    assert _parse_slot_tiers("3084") == ()
    assert _parse_slot_tiers({}) == ()

    # Frozen & hashable
    with pytest.raises(FrozenInstanceError):
        parsed[0].slot = 3  # type: ignore[misc]
    assert hash(parsed[0]) is not None


def test_parse_entry_slot_tiers_audit_meta_and_profile_overrides(tmp_path: Path) -> None:
    raw_entry = {
        "id": "1015",
        "name": "死亡之环",
        "rarity": "prismatic",
        "archetype": "治疗激光流",
        "mechanic": "治疗造成伤害",
        "transformative": True,
        "allow_off_profile": False,
        "boost": 3.6,
        "core_items": ["3065", "3084", "2502", "3083", "4633"],
        "force_items": [],
        "required_tags": ["Health", "HealthRegen"],
        "stat_keys": ["FlatHPPoolMod"],
        "penalize_tags": [],
        "avoid_note": "注意站位",
        "playstyle_tip": "贴近触发",
        "slot_tiers": [
            {"slot": 1, "items": ["3065", "4633"], "note": "首件"},
            {"slot": 2, "items": ["3084", "2502"], "condition": "vs_tank"},
        ],
        "profile_overrides": {
            "TANK": {
                "force_items": ["3065"],
                "core_items": ["3065", "3084", "2502", "3083"],
                "slot_tiers": [
                    {"slot": 1, "items": ["3065"], "force": True},
                    {"slot": 2, "items": ["3084", "2502"]},
                ],
            },
            "SUPPORT": {
                "force_items": [],
                "core_items": ["6617", "3107"],
            },
        },
        "audit_meta": {
            "status": "blind_audited_v1",
            "batch": "A",
            "evidence_sources": ["blind_v1", "flywheel_1624"],
        },
    }
    entry = _parse_entry(raw_entry)
    assert hash(entry) is not None
    assert len(entry.slot_tiers) == 2
    assert entry.slot_tiers[0].items == ("3065", "4633")
    assert entry.audit_status == "blind_audited_v1"
    assert entry.audit_meta_dict["batch"] == "A"
    assert tuple(entry.audit_meta_dict["evidence_sources"]) == ("blind_v1", "flywheel_1624")

    # profile_overrides.TANK.slot_tiers must remain parsed SpecialSlotTier tuple (not stringified!)
    tank_applied = entry.apply_profile_override("TANK")
    assert len(tank_applied.slot_tiers) == 2
    assert isinstance(tank_applied.slot_tiers[0], SpecialSlotTier)
    assert tank_applied.slot_tiers[0].force is True
    assert tank_applied.slot_tiers[0].items == ("3065",)

    # profile_overrides.SUPPORT changes core_items without slot_tiers -> stale inherited tiers pruned
    sup_applied = entry.apply_profile_override("SUPPORT")
    assert sup_applied.core_items == ("6617", "3107")
    assert sup_applied.slot_tiers == ()

    # Backward compatibility when slot_tiers & audit_meta are omitted
    legacy = _parse_entry({"id": "9998", "name": "传统条目"})
    assert legacy.slot_tiers == ()
    assert legacy.audit_meta == ()
    assert legacy.audit_status == "uncalibrated"

    # SpecialAugmentDatabase file round-trip
    db_path = tmp_path / "special.json"
    _write_json(db_path, {"patch": "26.24", "archetypes": [raw_entry]})
    db = SpecialAugmentDatabase(bundled_path=db_path, user_override_path=db_path)
    loaded = db.get_by_id("1015")
    assert loaded is not None
    assert loaded.audit_status == "blind_audited_v1"
    assert isinstance(loaded.apply_profile_override("TANK").slot_tiers[0], SpecialSlotTier)


def test_prune_slot_tiers_across_all_four_guards(tmp_path: Path) -> None:
    # Direct unit test of _prune_slot_tiers force synchronization
    raw_tiers = (
        SpecialSlotTier(slot=1, items=("3084", "3065"), force=True, condition="c1"),
        SpecialSlotTier(slot=2, items=("3083",), force=True),
        SpecialSlotTier(slot=3, items=("3107",), force=False),
    )
    pruned = _prune_slot_tiers(raw_tiers, {"3065", "3083"}, {"3083"})
    assert pruned == (
        SpecialSlotTier(slot=1, items=("3065",), force=False, condition="c1"),
        SpecialSlotTier(slot=2, items=("3083",), force=True),
    )

    # 1. apply_profile_override: updating force_items or core_items without slot_tiers prunes stale items/force
    sp_override = _parse_entry(
        {
            "id": "1048",
            "name": "珠光护手",
            "core_items": ["3031", "6676"],
            "force_items": ["3031"],
            "slot_tiers": [
                {"slot": 1, "items": ["3031"], "force": True},
                {"slot": 2, "items": ["6676"]},
            ],
            "profile_overrides": {
                "AP": {"core_items": [], "force_items": []},
                "AD_UNFORCE": {"force_items": []},
            },
        }
    )
    ap_prof = sp_override.apply_profile_override("AP")
    assert ap_prof.slot_tiers == ()
    ad_unforce = sp_override.apply_profile_override("AD_UNFORCE")
    assert ad_unforce.slot_tiers == (
        SpecialSlotTier(slot=1, items=("3031",), force=False),
        SpecialSlotTier(slot=2, items=("6676",), force=False),
    )

    # Build synthetic store for hero gate, mechanism guard, and hero item filter
    static = StaticAssetsManager(cache_dir=tmp_path, fetcher=lambda u: b"{}")
    static.items = {
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health",), {"FlatHPPoolMod": 900}, "", "complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health",), {"FlatHPPoolMod": 1000}, "", "complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400}, "", "complete_equipment"),
        "4633": ItemStaticInfo("4633", "峡谷制造者", 3100, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 70}, "", "complete_equipment"),
        "3157": ItemStaticInfo("3157", "中娅沙漏", 3250, ("SpellDamage", "Armor"), {"FlatMagicDamageMod": 105}, "", "complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130}, "", "complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100}, "", "complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 110}, "", "complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage",), {"FlatMagicDamageMod": 95}, "", "complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 25}, "", "complete_equipment"),
        "3107": ItemStaticInfo("3107", "救赎", 2300, ("SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 30}, "", "complete_equipment"),
        "6697": ItemStaticInfo("6697", "狂妄", 2950, ("Damage",), {"FlatPhysicalDamageMod": 55}, "", "complete_equipment"),
        "3115": ItemStaticInfo("3115", "纳什之牙", 2900, ("AttackSpeed", "SpellDamage"), {"FlatMagicDamageMod": 80}, "", "complete_equipment"),
    }
    ds_dir = tmp_path / "ds_prune"
    _write_json(
        ds_dir / "heroes.json",
        {
            "99": {"name": "拉克丝", "title": "光辉女郎", "games": 100000, "wins": 50000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 20},
            "555": {"name": "派克", "title": "血港鬼影", "games": 100000, "wins": 49000, "win_rate": 0.49, "pick_rate": 0.04, "rank": 40},
            "100": {"name": "门控通过", "title": "测试", "games": 100000, "wins": 50000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 20},
            "101": {"name": "门控失败", "title": "测试", "games": 100000, "wins": 50000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 30},
        },
    )
    _write_json(ds_dir / "augments.json", {})
    _write_json(
        ds_dir / "hero_augments.json",
        {
            "99": {
                "1002": {"games": 2000, "wins": 1020, "win_rate": 0.51, "pick_rate": 0.02},
                "3163": {"games": 10, "wins": 5, "win_rate": 0.50, "pick_rate": 0.0001},
            },
            "555": {},
            "100": {},
            "101": {},
        },
    )
    _write_json(
        ds_dir / "core_builds.json",
        {
            "99": [{"items": ["6655", "4645"], "ordered": True, "games": 10000, "wins": 5000, "win": 0.50, "pick": 0.2}],
            "555": [{"items": ["6697"], "ordered": True, "games": 10000, "wins": 4900, "win": 0.49, "pick": 0.2}],
            "100": [{"items": ["3084", "3083"], "ordered": True, "games": 10000, "wins": 5000, "win": 0.50, "pick": 0.2}],
            "101": [{"items": ["6655"], "ordered": True, "games": 10000, "wins": 5000, "win": 0.50, "pick": 0.2}],
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "99": {
                "6655": {"games": 50000, "wins": 26000, "win_rate": 0.52, "low_sample": False},
                "4645": {"games": 40000, "wins": 20800, "win_rate": 0.52, "low_sample": False},
                "3089": {"games": 35000, "wins": 18200, "win_rate": 0.52, "low_sample": False},
                "3157": {"games": 30000, "wins": 15600, "win_rate": 0.52, "low_sample": False},
                "3135": {"games": 25000, "wins": 12750, "win_rate": 0.51, "low_sample": False},
                # 3115 has low PR (< 2.5% and < 5% share) and negative delta for Lux
                "3115": {"games": 500, "wins": 200, "win_rate": 0.40, "low_sample": False},
            },
            "100": {"3084": {"games": 15000, "wins": 7800, "win_rate": 0.52, "low_sample": False}},
            "101": {"3084": {"games": 1000, "wins": 520, "win_rate": 0.52, "low_sample": False}},
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "", False), ds_dir)

    # 2. apply_hero_gate: failing hero removes 3084 from core_items, force_items, AND slot_tiers
    sp_gate = _parse_entry(
        {
            "id": "1353",
            "name": "坦克引擎",
            "core_items": ["3084", "3083"],
            "force_items": ["3084"],
            "force_item_gate": {"item_id": "3084", "min_pr": 0.08, "min_delta": -0.012},
            "slot_tiers": [
                {"slot": 1, "items": ["3084"], "force": True},
                {"slot": 2, "items": ["3083"]},
            ],
        }
    )
    gated_pass = sp_gate.apply_hero_gate(store, "100")
    assert gated_pass.slot_tiers == sp_gate.slot_tiers
    gated_fail = sp_gate.apply_hero_gate(store, "101")
    assert gated_fail.core_items == ("3083",)
    assert gated_fail.slot_tiers == (SpecialSlotTier(slot=2, items=("3083",), force=False),)

    # 3A. apply_hero_mechanism_guard Rule A (1015 on Lux 99)
    sp_1015 = _parse_entry(
        {
            "id": "1015",
            "name": "死亡之环",
            "core_items": ["3065", "3083", "4633"],
            "force_items": ["3065"],
            "slot_tiers": [
                {"slot": 1, "items": ["3065"], "force": True},
                {"slot": 2, "items": ["3083", "4633"]},
            ],
        }
    )
    guard_a = sp_1015.apply_hero_mechanism_guard(store, "99", profile="AP")
    assert guard_a.core_items == ("4633",)
    assert guard_a.slot_tiers == (SpecialSlotTier(slot=2, items=("4633",), force=False),)

    # 3B. apply_hero_mechanism_guard Rule B (NO_BONUS_HP_HERO_IDS 555 Pyke)
    sp_hp = _parse_entry(
        {
            "id": "1041",
            "name": "歌利亚巨人",
            "shifts_profile": "TANK",
            "core_items": ["3084", "6697"],
            "force_items": ["3084"],
            "slot_tiers": [
                {"slot": 1, "items": ["3084"], "force": True},
                {"slot": 2, "items": ["6697"]},
            ],
        }
    )
    guard_b = sp_hp.apply_hero_mechanism_guard(store, "555", profile="AD")
    assert guard_b.core_items == ("6697",)
    assert guard_b.slot_tiers == (SpecialSlotTier(slot=2, items=("6697",), force=False),)

    # 3C. apply_hero_mechanism_guard Rule C (enchanter 3163 on Lux 99)
    sp_3163 = _parse_entry(
        {
            "id": "3163",
            "name": "迷人蝴蝶",
            "core_items": ["6617", "3107", "4645"],
            "force_items": ["6617"],
            "slot_tiers": [
                {"slot": 1, "items": ["6617"], "force": True},
                {"slot": 2, "items": ["3107"]},
                {"slot": 3, "items": ["4645"]},
            ],
        }
    )
    guard_c = sp_3163.apply_hero_mechanism_guard(store, "99", profile="AP")
    assert guard_c.core_items == ("4645",)
    assert guard_c.slot_tiers == (SpecialSlotTier(slot=3, items=("4645",), force=False),)

    # 4. apply_core_item_hero_filter removes off-role 3115 & non-existent 6697 from slot_tiers
    sp_filter = _parse_entry(
        {
            "id": "3086",
            "name": "小蜜蜂！！！",
            "transformative": False,
            "filter_core_items_by_hero": True,
            "core_items": ["3157", "3115", "4645"],
            "force_items": ["3157"],
            "slot_tiers": [
                {"slot": 1, "items": ["3157"], "force": True},
                {"slot": 2, "items": ["3115"]},
                {"slot": 3, "items": ["4645"]},
            ],
        }
    )
    filtered = sp_filter.apply_core_item_hero_filter(store, "99")
    assert filtered.core_items == ("3157", "4645")
    assert filtered.slot_tiers == (
        SpecialSlotTier(slot=1, items=("3157",), force=True),
        SpecialSlotTier(slot=3, items=("4645",), force=False),
    )


def test_get_slot_tier_bonus_and_to_coach_dict_opt_in() -> None:
    sp = _parse_entry(
        {
            "id": "1015",
            "name": "死亡之环",
            "core_items": ["3065", "3084", "3083"],
            "force_items": ["3065"],
            "slot_tiers": [
                {"slot": 1, "items": ["3065"], "force": True, "note": "核心首件"},
                {"slot": 2, "items": ["3084", "3083"], "condition": "vs_tank"},
            ],
        }
    )
    assert sp.get_slot_tier_bonus("3065", 0) == pytest.approx(0.35)
    assert sp.get_slot_tier_bonus("123065", 0) == pytest.approx(0.35)
    assert sp.get_slot_tier_bonus("3065", 1) == pytest.approx(0.0)
    assert sp.get_slot_tier_bonus("3084", 1) == pytest.approx(0.35)
    assert sp.get_slot_tier_bonus("3083", 1) == pytest.approx(0.35)
    assert sp.get_slot_tier_bonus("9999", 1) == pytest.approx(0.0)
    assert sp.get_slot_tier_bonus("3065", 6) == pytest.approx(0.0)

    # Default include_slot_tiers=False adds zero extra keys
    coach_default = sp.to_coach_dict()
    assert "slot_tiers" not in coach_default

    # include_slot_tiers=True includes compact slot_tiers and obeys hide_midgame_3084
    coach_early = sp.to_coach_dict(owned_complete_count=0, include_slot_tiers=True)
    assert coach_early["slot_tiers"] == [
        {"slot": 1, "items": ["3065"], "force": True, "note": "核心首件"},
        {"slot": 2, "items": ["3084", "3083"], "condition": "vs_tank"},
    ]
    coach_midgame = sp.to_coach_dict(owned_complete_count=2, include_slot_tiers=True)
    assert coach_midgame["slot_tiers"] == [
        {"slot": 1, "items": ["3065"], "force": True, "note": "核心首件"},
        {"slot": 2, "items": ["3083"], "condition": "vs_tank"},
    ]

    # 1152 retains 3084 even at owned_complete_count >= 2
    sp_1152 = _parse_entry(
        {
            "id": "1152",
            "name": "钢化你心",
            "core_items": ["3084"],
            "force_items": ["3084"],
            "slot_tiers": [{"slot": 1, "items": ["3084"], "force": True}],
        }
    )
    coach_1152 = sp_1152.to_coach_dict(owned_complete_count=2, include_slot_tiers=True)
    assert coach_1152["slot_tiers"] == [{"slot": 1, "items": ["3084"], "force": True}]


def test_baseline_loader_slot_tiers_priority_and_audit_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Direct build_slots_from_slot_tiers mapping: 1..6 -> 0..5, dedup, cap at 4, top-level force_items
    tiers = (
        SpecialSlotTier(slot=1, items=("3065", "3084"), force=True),
        SpecialSlotTier(slot=3, items=("123430", "3430", "3089", "3157", "4645", "3135"), force=False),
    )
    slots = build_slots_from_slot_tiers(tiers, force_items=("3065",))
    assert len(slots) == 6
    assert [(e.item_id, e.is_force) for e in slots[0].items] == [("3065", True), ("3084", False)]
    assert slots[1].items == []
    assert [e.item_id for e in slots[2].items] == ["3430", "3089", "3157", "4645"]

    # End-to-end load_offline_baseline with synthetic special_augment_builds.json
    real_assets = REPO_ROOT / "src" / "hex_helper" / "assets"
    fake_assets = tmp_path / "assets"
    fake_assets.mkdir()
    _write_json(
        fake_assets / "special_augment_builds.json",
        {
            "patch": "26.24",
            "archetypes": [
                {
                    "id": "1015",
                    "name": "死亡之环",
                    "archetype": "治疗激光流",
                    "mechanic": "治疗造成伤害",
                    "core_items": ["3065", "3083", "4633"],
                    "force_items": ["3065"],
                    "slot_tiers": [
                        {"slot": 1, "items": ["3065"], "force": True},
                        {"slot": 3, "items": ["3083", "4633"]},
                    ],
                    "audit_meta": {"status": "blind_audited_v1"},
                },
                {
                    "id": "1002",
                    "name": "尖端发明家",
                    "archetype": "冷却缩减流",
                    "mechanic": "装备急速",
                    "core_items": ["3084", "2502"],
                    "force_items": [],
                },
            ],
        },
    )
    (fake_assets / "hero_signature_builds.json").write_text(
        (real_assets / "hero_signature_builds.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr("hex_helper.calibrator.baseline_loader.resolve_assets_dir", lambda: fake_assets)

    bundle = load_offline_baseline(resolve_bundled_seed_dir())
    rec_1015 = bundle.special_by_id["1015"]
    assert rec_1015.extra_meta["audit_status"] == "blind_audited_v1"
    assert [(e.item_id, e.is_force) for e in rec_1015.default_slots[0].items] == [("3065", True)]
    assert rec_1015.default_slots[1].items == []
    assert [e.item_id for e in rec_1015.default_slots[2].items] == ["3083", "4633"]

    rec_1002 = bundle.special_by_id["1002"]
    assert rec_1002.extra_meta["audit_status"] == "uncalibrated"
    assert [e.item_id for e in rec_1002.default_slots[0].items] == ["3084"]
    assert [e.item_id for e in rec_1002.default_slots[1].items] == ["2502"]


def test_warehouse_audit_filters_3176_recognizes_1337_and_aligns_missing_keys(tmp_path: Path) -> None:
    assert IGNORED_INTERNAL_AUGMENT_IDS == frozenset({"3176"})
    default_known = _load_default_known_augments()
    assert "1337" in default_known
    assert "3176" not in default_known

    db_path = tmp_path / "wh_v170.db"
    fws.init_warehouse_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO warehouse_matches (
                match_key, queue_id, dataset_patch, dataset_mode, auth_tier,
                duration_s, played_at_ms, winning_team_id, ingested_at, synced_at, updated_at
            ) VALUES ('hn1:2400:1', 2400, '16.24', 'normal', 'logged_in', 900, 1765000000000, 100, '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z');
            """
        )
        for i in range(10):
            conn.execute(
                """
                INSERT INTO warehouse_ledger (
                    match_key, puuid_hash, team_id, hero_id, won,
                    final_items_json, kills, deaths, assists, damage_to_champions, gold_earned,
                    selected_augments_json
                ) VALUES ('hn1:2400:1', ?, ?, ?, ?, '["6655"]', 5, 4, 8, ?, 12000, ?);
                """,
                (
                    f"{i:032x}",
                    100 if i < 5 else 200,
                    str(10 + i),
                    1 if i < 5 else 0,
                    5000 + i * 3000,
                    '["3176","1002","1337","99999"]',
                ),
            )

    default_report = audit_warehouse_quality(db_path)
    assert default_report["exists"] is True
    assert default_report["ignored_internal_augment_hits"] == {"3176": 10}
    unknown_ids = [item["augment_id"] for item in default_report["unknown_augments"]]
    assert unknown_ids == ["99999"]
    assert default_report["augment_catalog_hit_rate"] == pytest.approx(0.6667, abs=1e-4)

    explicit_report = audit_warehouse_quality(db_path, known_augment_ids={"1002"})
    assert explicit_report["ignored_internal_augment_hits"] == {}
    assert explicit_report["unknown_augments"][0]["augment_id"] == "3176"

    missing_report = audit_warehouse_quality(tmp_path / "does_not_exist.db")
    assert missing_report["exists"] is False
    assert missing_report["ignored_internal_augment_hits"] == {}
    assert set(missing_report.keys()) == set(default_report.keys())
