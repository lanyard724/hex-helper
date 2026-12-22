"""Regression suite for fun-first special augment builds, Sion Heavy Hitter fix, and 20 new Patch 16.23 augments."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from hex_helper.data.provider import (
    AugmentInfo,
    CoreBuild,
    DatasetDescriptor,
    HeroStat,
    ItemRecStat,
    ItemStaticInfo,
)
from hex_helper.data.special_builds import (
    SUPPORT_TANK_AURA_ITEM_IDS,
    get_special_augment_db,
)
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import evaluate_augment_synergies
from hex_helper.scoring.matchup_optimizer import (
    PROFILE_COUNTER_ITEMS,
    MatchupThreatProfile,
    _evaluate_augment_synergies_from_entries,
    build_next_buy_plan,
    optimize_next_items,
    reconcile_match_build_plan,
    reconcile_match_build_plan_with_trace,
)

ROOT = Path(__file__).resolve().parents[1]
BUNDLED_SEED_ROOT = ROOT / "build" / "bundled_seed"
BUNDLED_FIRST_PRISMATIC = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "first-prismatic"
BUNDLED_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "normal"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _load_bundled_store(band_dir: Path, band_mode: str, band_label: str) -> DataStore:
    static = StaticAssetsManager(BUNDLED_SEED_ROOT)
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.23", band_mode, band_label, f"patches/16.23/{band_mode}", "local", False),
        band_dir,
    )
    return store


def _build_synthetic_sion_ryze_rell_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda u: b"{}")
    static.items = {
        "1028": ItemStaticInfo("1028", "红水晶", 400, ("Health",), {"FlatHPPoolMod": 150.0}, "", "component"),
        "1031": ItemStaticInfo("1031", "锁子甲", 800, ("Armor",), {"FlatArmorMod": 40.0}, "", "component"),
        "3067": ItemStaticInfo("3067", "燃烧宝石", 800, ("Health", "AbilityHaste"), {"FlatHPPoolMod": 200.0}, "", "component"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health", "HealthRegen"), {"FlatHPPoolMod": 900.0}, "", "complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health", "HealthRegen"), {"FlatHPPoolMod": 1000.0}, "", "complete_equipment"),
        "3748": ItemStaticInfo("3748", "巨型九头蛇", 3300, ("Health", "Damage", "OnHit"), {"FlatHPPoolMod": 600.0, "FlatPhysicalDamageMod": 40.0}, "", "complete_equipment"),
        "2501": ItemStaticInfo("2501", "霸王血铠", 3300, ("Health", "Damage"), {"FlatHPPoolMod": 550.0, "FlatPhysicalDamageMod": 40.0}, "", "complete_equipment"),
        "3181": ItemStaticInfo("3181", "破舰者", 3000, ("Health", "Damage"), {"FlatHPPoolMod": 500.0, "FlatPhysicalDamageMod": 40.0}, "", "complete_equipment"),
        "6631": ItemStaticInfo("6631", "挺进破坏者", 3300, ("Health", "Damage", "AttackSpeed"), {"FlatHPPoolMod": 450.0, "FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.25}, "", "complete_equipment"),
        "3073": ItemStaticInfo("3073", "海克斯注力刚壁", 3000, ("Health", "Damage", "AttackSpeed"), {"FlatHPPoolMod": 450.0, "FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.20}, "", "complete_equipment"),
        "3078": ItemStaticInfo("3078", "三相之力", 3333, ("Health", "Damage", "AttackSpeed", "OnHit"), {"FlatHPPoolMod": 333.0, "FlatPhysicalDamageMod": 36.0, "PercentAttackSpeedMod": 0.30}, "", "complete_equipment"),
        "2510": ItemStaticInfo("2510", "黄昏与黎明", 3100, ("Health", "SpellDamage", "AttackSpeed", "OnHit"), {"FlatHPPoolMod": 300.0, "FlatMagicDamageMod": 60.0, "PercentAttackSpeedMod": 0.20}, "", "complete_equipment"),
        "2502": ItemStaticInfo("2502", "无终恨意", 2800, ("Health", "Armor"), {"FlatHPPoolMod": 400.0, "FlatArmorMod": 50.0}, "", "complete_equipment", components=("1031", "3067")),
        "3075": ItemStaticInfo("3075", "荆棘之甲", 2450, ("Health", "Armor"), {"FlatHPPoolMod": 150.0, "FlatArmorMod": 75.0}, "", "complete_equipment", has_grievous=True, components=("3076", "1031")),
        "3068": ItemStaticInfo("3068", "日炎圣盾", 2800, ("Health", "Armor"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 50.0}, "", "complete_equipment", components=("6660", "1031")),
        "6664": ItemStaticInfo("6664", "璀璨回响", 2800, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 40.0}, "", "complete_equipment"),
        "2524": ItemStaticInfo("2524", "班德尔音管", 2300, ("Health", "Armor", "SpellBlock"), {"FlatHPPoolMod": 200.0, "FlatArmorMod": 20.0, "FlatSpellBlockMod": 20.0}, "", "complete_equipment", components=("3067", "1029")),
        "3050": ItemStaticInfo("3050", "基克的聚合", 2200, ("Health", "Armor", "SpellBlock"), {"FlatHPPoolMod": 300.0, "FlatArmorMod": 25.0, "FlatSpellBlockMod": 25.0}, "", "complete_equipment", components=("3067", "1029")),
        "3109": ItemStaticInfo("3109", "骑士之誓", 2300, ("Health", "Armor"), {"FlatHPPoolMod": 200.0, "FlatArmorMod": 40.0}, "", "complete_equipment", components=("3067", "1031")),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock", "HealthRegen"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, "", "complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的回声", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100.0, "FlatMPPoolMod": 600.0}, "", "complete_equipment"),
        "3003": ItemStaticInfo("3003", "大天使之杖", 2900, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 70.0, "FlatMPPoolMod": 600.0}, "", "complete_equipment"),
        "3118": ItemStaticInfo("3118", "残疫", 2700, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 90.0, "FlatMPPoolMod": 600.0}, "", "complete_equipment"),
        "2503": ItemStaticInfo("2503", "黯炎火炬", 2800, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 80.0, "FlatMPPoolMod": 600.0}, "", "complete_equipment"),
        "6657": ItemStaticInfo("6657", "时光之杖", 2600, ("Health", "SpellDamage", "Mana"), {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 45.0, "FlatMPPoolMod": 500.0}, "", "complete_equipment"),
        "2522": ItemStaticInfo("2522", "实现器", 2800, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 90.0, "FlatMPPoolMod": 300.0}, "", "complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3500, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, "", "complete_equipment"),
        "3110": ItemStaticInfo("3110", "冰霜之心", 2500, ("Armor", "Mana"), {"FlatArmorMod": 75.0, "FlatMPPoolMod": 400.0}, "", "complete_equipment"),
        "3119": ItemStaticInfo("3119", "凛冬之临", 2400, ("Health", "Mana"), {"FlatHPPoolMod": 550.0, "FlatMPPoolMod": 500.0}, "", "complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("Health", "SpellDamage", "ManaRegen"), {"FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 25.0}, "", "complete_equipment"),
        "3504": ItemStaticInfo("3504", "炽热香炉", 2200, ("SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 45.0}, "", "complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3500, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 75.0, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 60.0, "FlatSpellBlockMod": 40.0}, "", "complete_equipment"),
        "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 50.0, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
    }
    ds_dir = tmp_path / "ds_fun"
    _write_json(
        ds_dir / "heroes.json",
        {
            "14": {"name": "赛恩", "title": "亡灵战神", "games": 400000, "wins": 200800, "win_rate": 0.502, "pick_rate": 0.04, "rank": 20},
            "99": {"name": "拉克丝", "title": "光辉", "games": 300000, "wins": 150000, "win_rate": 0.50, "pick_rate": 0.05, "rank": 15},
            "222": {"name": "金克丝", "title": "暴走萝莉", "games": 300000, "wins": 150000, "win_rate": 0.50, "pick_rate": 0.05, "rank": 10},
        },
    )
    _write_json(
        ds_dir / "augments.json",
        {
            "1041": {"name": "歌利亚巨人", "rarity": "prismatic"},
            "1181": {"name": "重量级打击手", "rarity": "silver"},
            "1020": {"name": "黎明使者的坚决", "rarity": "gold"},
            "3059": {"name": "没法力，没问题", "rarity": "silver"},
            "1325": {"name": "玻璃大炮", "rarity": "prismatic"},
        },
    )
    _write_json(ds_dir / "hero_augments.json", {"14": {}, "99": {}, "222": {}})
    _write_json(
        ds_dir / "core_builds.json",
        {
            "14": [{"items": ["3084", "3083", "2502"], "ordered": True, "games": 90000, "wins": 45000, "win": 0.50, "pick": 0.30}],
            "99": [{"items": ["6655", "3089", "3118"], "ordered": True, "games": 90000, "wins": 46800, "win": 0.52, "pick": 0.30}],
            "222": [{"items": ["3031", "6676", "3156"], "ordered": True, "games": 90000, "wins": 45000, "win": 0.50, "pick": 0.30}],
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "14": {
                "3084": {"games": 190000, "wins": 93100, "win_rate": 0.49, "low_sample": False},
                "3083": {"games": 130000, "wins": 65000, "win_rate": 0.50, "low_sample": False},
                "2501": {"games": 58000, "wins": 29000, "win_rate": 0.50, "low_sample": False},
                "3748": {"games": 44000, "wins": 22000, "win_rate": 0.50, "low_sample": False},
                "2502": {"games": 50000, "wins": 25000, "win_rate": 0.50, "low_sample": False},
                "3075": {"games": 30000, "wins": 15000, "win_rate": 0.50, "low_sample": False},
                "3068": {"games": 7000, "wins": 3500, "win_rate": 0.50, "low_sample": False},
                "2524": {"games": 95, "wins": 57, "win_rate": 0.60, "low_sample": False},
                "3050": {"games": 200, "wins": 100, "win_rate": 0.50, "low_sample": False},
                "3109": {"games": 800, "wins": 416, "win_rate": 0.52, "low_sample": False},
            },
            "99": {
                "6655": {"games": 90000, "wins": 46800, "win_rate": 0.52, "low_sample": False},
                "3089": {"games": 65000, "wins": 35100, "win_rate": 0.54, "low_sample": False},
                "3003": {"games": 40000, "wins": 20800, "win_rate": 0.52, "low_sample": False},
                "3118": {"games": 50000, "wins": 26000, "win_rate": 0.52, "low_sample": False},
                "2503": {"games": 30000, "wins": 15600, "win_rate": 0.52, "low_sample": False},
                "6657": {"games": 25000, "wins": 13000, "win_rate": 0.52, "low_sample": False},
                "2522": {"games": 20000, "wins": 10400, "win_rate": 0.52, "low_sample": False},
                "6617": {"games": 2000, "wins": 1040, "win_rate": 0.52, "low_sample": False},
            },
            "222": {
                "3031": {"games": 90000, "wins": 45900, "win_rate": 0.51, "low_sample": False},
                "6676": {"games": 70000, "wins": 35700, "win_rate": 0.51, "low_sample": False},
                "3156": {"games": 20000, "wins": 10200, "win_rate": 0.51, "low_sample": False},
            },
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "test", False), ds_dir)
    return store


def test_special_db_expansion_integrity_and_mechanics():
    db = get_special_augment_db()
    assert len(db.entries) >= 90

    expected_new = {
        "3016": "伤不过三",
        "3053": "热舞怪兽",
        "1001": "泰坦的坚决",
        "1018": "巨像的勇气",
        "1020": "黎明使者的坚决",
        "2139": "豪猪",
        "1047": "关键暴击",
        "1079": "战争交响乐",
        "1390": "超凡邪恶",
        "1180": "超强大脑",
        "1133": "魔法飞弹",
        "2132": "术士果汁盒",
        "3129": "吸元秘术",
        "1115": "最万用的瞄准镜",
        "1325": "玻璃大炮",
        "3149": "一起抱抱",
        "1420": "咏叹奏鸣",
        "2111": "邦！",
        "2135": "针插垫",
    }
    for aid, name in expected_new.items():
        by_id = db.get_by_id(aid)
        assert by_id is not None and by_id.name == name
        by_name = db.get_by_name(name)
        assert by_name is not None and by_name.augment_id == aid
        for iid in (*by_id.force_items, *by_id.core_items):
            assert iid.isdigit() and len(iid) == 4

    # 1181 is transformative with off-profile support & 450+ HP threshold
    e1181 = db.get_by_id("1181")
    assert e1181 is not None and e1181.transformative is True and e1181.allow_off_profile is True
    assert e1181.exclude_support_aura is True and e1181.min_stat_thresholds_dict.get("FlatHPPoolMod", 0) >= 450

    # Generic burn 3068 removed from 1041 & 1353
    for non_burn_hp_id in ("1041", "1353"):
        entry = db.get_by_id(non_burn_hp_id)
        assert entry is not None and "3068" not in entry.core_items

    # Support-tank aura IDs no longer injected into generic TANK counters
    assert not (set(PROFILE_COUNTER_ITEMS["TANK"]) & SUPPORT_TANK_AURA_ITEM_IDS)


def test_stat_thresholds_and_glass_cannon_synergy_evaluation(tmp_path: Path):
    store = _build_synthetic_sion_ryze_rell_store(tmp_path)
    sp_entries = [get_special_augment_db().resolve_for_hero(store, aid, "14", profile="TANK") for aid in ("1041", "1181")]
    entries = [e for e in sp_entries if e is not None]

    # Low-HP defensive/support-aura items MUST receive 0.0 synergy from 1041+1181
    for low_hp_id in ("3075", "2524", "3050", "3109", "3068"):
        syn, _ = _evaluate_augment_synergies_from_entries(entries, store.get_item_info(low_hp_id), owned_complete_count=1)
        assert syn == 0.0, f"Unexpected augment synergy on {low_hp_id}: {syn}"

    # Shared top-core items (3748, 2501, 3083) break above old 6.0 cap, while HP+AS (3078/2510) still qualify
    syn_titan, _ = _evaluate_augment_synergies_from_entries(entries, store.get_item_info("3748"), owned_complete_count=1)
    assert syn_titan > 7.5
    syn_tri, _ = _evaluate_augment_synergies_from_entries(entries, store.get_item_info("3078"), owned_complete_count=1)
    assert syn_tri > 2.0

    # 3059 zero-mana ManaRegen (6617) MUST NOT trigger synergy; calibrated AP core (2503 / 3089) stays positive
    syn_moon, _ = evaluate_augment_synergies(store, ("3059",), store.get_item_info("6617"), "99", profile="AP")
    assert syn_moon == 0.0
    syn_real, _ = evaluate_augment_synergies(store, ("3059",), store.get_item_info("2503"), "99", profile="AP")
    assert syn_real > 0.0
    syn_cap, _ = evaluate_augment_synergies(store, ("3059",), store.get_item_info("3089"), "99", profile="AP")
    assert syn_cap > 0.0

    # 1325 玻璃大炮 penalizes HP stackers like Heartsteel (3084) / Warmog's (3083)
    syn_glass_hs, _ = evaluate_augment_synergies(store, ("1325",), store.get_item_info("3084"), "99", profile="AP")
    assert syn_glass_hs < 0.0


def test_sion_heavy_hitter_fun_priority_and_phantom_component_fix_synthetic(tmp_path: Path):
    store = _build_synthetic_sion_ryze_rell_store(tmp_path)
    enemies = [
        PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 12, 5, 3, 4, ("6697", "6333")),
        PlayerLiveInfo("e2", "金克丝", "Jinx", "CHAOS", False, 12, 6, 3, 5, ("3032", "3085")),
        PlayerLiveInfo("e3", "德莱文", "Draven", "CHAOS", False, 12, 4, 4, 3, ("6676", "3031")),
        PlayerLiveInfo("e4", "索拉卡", "Soraka", "CHAOS", False, 11, 1, 2, 12, ("6617",)),
    ]

    # Scenario A: owned=(3084, 1028), augs=(1041, 1181) -> fun core > 3075, zero support aura
    thr_a, recs_a = optimize_next_items(
        store, "14", ("3084", "1028"), 1500.0, ("1041", "1181"), (), enemies, limit=8, collect_breakdown=True
    )
    ids_a = [r.item_id for r in recs_a]
    assert ids_a[0] in ("3083", "3748", "2501")
    for fun_id in ("3083", "3748", "2501"):
        assert ids_a.index(fun_id) < ids_a.index("3075")
    assert not (set(ids_a[:4]) & SUPPORT_TANK_AURA_ITEM_IDS)

    # Scenario B: owned=(3084, 3083, 3075, 1031, 3067) -> 2502 consumes 1031+3067 cleanly; 2524/3050/3109/3068 absent
    thr_b, recs_b = optimize_next_items(
        store, "14", ("3084", "3083", "3075", "1031", "3067"), 1800.0, ("1041", "1181", "1020"), (), enemies, limit=10
    )
    plan_b = build_next_buy_plan(
        store, "14", ("3084", "3083", "3075", "1031", "3067"), 1800.0, recs_b, threat=thr_b, selected_augments=("1041", "1181", "1020")
    )
    assert plan_b is not None
    assert plan_b.remaining_build_ids[0] == "2502"
    assert not (set(plan_b.remaining_build_ids) & {"2524", "3050", "3109", "3068"})
    assert "3748" in plan_b.remaining_build_ids and "2501" in plan_b.remaining_build_ids


def test_reconciler_protects_locked_fun_core_from_passive_tank_counter_hijack(tmp_path: Path):
    store = _build_synthetic_sion_ryze_rell_store(tmp_path)
    heavy_ad_heal = MatchupThreatProfile(
        enemy_armor_score=1.0,
        enemy_hp_score=1.2,
        enemy_mr_score=0.5,
        enemy_ad_ratio=0.72,
        enemy_ap_ratio=0.28,
        enemy_heal_score=2.8,
        enemy_shield_score=0.5,
        enemy_cc_score=1.0,
        ally_has_grievous=False,
        ally_has_shield_break=True,
        top_threat_name="亚托克斯",
        top_threat_kda="5/2/3",
        top_threat_type="AD",
        summary_tags=("敌方重AD", "敌方高回复"),
    )

    # Locked 3748 under 1041+1181 at 1 item (3084) MUST NOT be hijacked by passive tank GW 3075
    lock, plan = reconcile_match_build_plan(
        store,
        ("3084",),
        ["3748", "3083", "2501"],
        "3748",
        ["3075", "3748", "3083"],
        allow_overhaul=False,
        hero_id="14",
        selected_augments=("1041", "1181"),
        active_profile="TANK",
        threat=heavy_ad_heal,
    )
    lock_tr, plan_tr, trace = reconcile_match_build_plan_with_trace(
        store,
        ("3084",),
        ["3748", "3083", "2501"],
        "3748",
        ["3075", "3748", "3083"],
        allow_overhaul=False,
        hero_id="14",
        selected_augments=("1041", "1181"),
        active_profile="TANK",
        threat=heavy_ad_heal,
    )
    assert (lock, plan) == (lock_tr, plan_tr)
    assert lock == "3748" and plan[0] == "3748" and trace["overridden"] is False

    # Non-overhaul midgame contract: Jinx keeps locked 3031 at slot 1 and slots counter Maw (3156) later
    heavy_ap = MatchupThreatProfile(
        enemy_armor_score=0.5,
        enemy_hp_score=1.0,
        enemy_mr_score=0.5,
        enemy_ad_ratio=0.25,
        enemy_ap_ratio=0.75,
        enemy_heal_score=0.5,
        enemy_shield_score=0.5,
        enemy_cc_score=1.0,
        ally_has_grievous=True,
        ally_has_shield_break=True,
        top_threat_name="拉克丝",
        top_threat_kda="6/2/4",
        top_threat_type="AP",
        summary_tags=("敌方重AP(75%)",),
    )
    lock_j, plan_j = reconcile_match_build_plan(
        store,
        (),
        ["3031", "6676"],
        "3031",
        ["3156", "3031", "6676"],
        allow_overhaul=False,
        hero_id="222",
        selected_augments=(),
        threat=heavy_ap,
    )
    lock_j_tr, plan_j_tr, trace_j = reconcile_match_build_plan_with_trace(
        store,
        (),
        ["3031", "6676"],
        "3031",
        ["3156", "3031", "6676"],
        allow_overhaul=False,
        hero_id="222",
        selected_augments=(),
        threat=heavy_ap,
    )
    assert (lock_j, plan_j) == (lock_j_tr, plan_j_tr)
    assert lock_j == "3031" and plan_j[0] == "3031" and trace_j["overridden"] is False
    assert "3156" in plan_j


def test_3059_no_mana_no_problem_taric_tank_keeps_mana_items_only():
    sp_tank = get_special_augment_db().resolve(None, "3059")
    assert sp_tank is not None
    t_over = sp_tank.apply_profile_override("TANK")
    assert t_over.shifts_profile == ""
    assert t_over.force_items == ()
    assert "3119" in t_over.core_items and "3068" not in t_over.core_items and "3003" not in t_over.core_items


@pytest.mark.skipif(
    not (BUNDLED_FIRST_PRISMATIC / "heroes.json").is_file(),
    reason="Bundled 16.23 first-prismatic dataset absent",
)
def test_real_1623_sion_heavy_hitter_and_ryze_mana_no_problem_replay():
    fp_store = _load_bundled_store(BUNDLED_FIRST_PRISMATIC, "first-prismatic", "首发棱彩")
    enemies = [
        PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 12, 5, 3, 4, ("6697", "6333")),
        PlayerLiveInfo("e2", "金克丝", "Jinx", "CHAOS", False, 12, 6, 3, 5, ("3032", "3085")),
        PlayerLiveInfo("e3", "德莱文", "Draven", "CHAOS", False, 12, 4, 4, 3, ("6676", "3031")),
        PlayerLiveInfo("e4", "布里茨", "Blitzcrank", "CHAOS", False, 11, 1, 4, 9, ("3084",)),
        PlayerLiveInfo("e5", "索拉卡", "Soraka", "CHAOS", False, 11, 1, 2, 12, ("6617",)),
    ]

    thr_a, recs_a = optimize_next_items(
        fp_store,
        "14",
        ("3084", "1028"),
        1500.0,
        ("1041", "1181"),
        (),
        enemies,
        limit=8,
        data_band_mode="first-prismatic",
        collect_breakdown=True,
    )
    ids_a = [r.item_id for r in recs_a]
    assert ids_a[0] in ("3083", "3748", "2501")
    for fun_id in ("3083", "3748", "2501"):
        assert ids_a.index(fun_id) < ids_a.index("3075")
    assert not (set(ids_a[:4]) & (SUPPORT_TANK_AURA_ITEM_IDS | {"3068", "6664"}))
    plan_a = build_next_buy_plan(
        fp_store,
        "14",
        ("3084", "1028"),
        1500.0,
        recs_a,
        threat=thr_a,
        selected_augments=("1041", "1181"),
        data_band_mode="first-prismatic",
    )
    assert plan_a is not None
    assert any(iid in ("3748", "2501") for iid in plan_a.remaining_build_ids[:2])
    assert not (set(plan_a.remaining_build_ids) & (SUPPORT_TANK_AURA_ITEM_IDS | {"3068", "6664"}))

    # Scenario B: no phantom sunk-component credit on 2524/3068/3050/3109
    thr_b, recs_b = optimize_next_items(
        fp_store,
        "14",
        ("3084", "3083", "3075", "1031", "3067"),
        1800.0,
        ("1041", "1181", "1020"),
        (),
        enemies,
        limit=10,
        data_band_mode="first-prismatic",
    )
    plan_b = build_next_buy_plan(
        fp_store,
        "14",
        ("3084", "3083", "3075", "1031", "3067"),
        1800.0,
        recs_b,
        threat=thr_b,
        selected_augments=("1041", "1181", "1020"),
        data_band_mode="first-prismatic",
    )
    assert plan_b is not None
    assert plan_b.remaining_build_ids[0] == "2502"
    assert not (set(plan_b.remaining_build_ids) & {"2524", "3050", "3109", "3068"})
    assert "2501" in plan_b.remaining_build_ids and "3748" in plan_b.remaining_build_ids

    # Ryze (13) with 3059 没法力，没问题 should strongly favor high-mana AP items on normal seed
    norm_store = _load_bundled_store(BUNDLED_NORMAL, "normal", "常规")
    _, ryze_recs = optimize_next_items(
        norm_store, "13", (), 1400.0, ("3059",), (), enemies, limit=6
    )
    assert any(r.item_id in ("3003", "6657", "6655", "3118", "2503", "3119") for r in ryze_recs[:3])

    # Rell (526) without transformative carry augments preserves native tank priority
    _, rell_recs = optimize_next_items(norm_store, "526", (), 1400.0, (), (), (), limit=5)
    rell_ids = [r.item_id for r in rell_recs]
    assert len(rell_ids) >= 3 and "3156" not in rell_ids
