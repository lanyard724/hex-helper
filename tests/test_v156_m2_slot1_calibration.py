"""Regression & smoke tests for v1.5.6 M2 Slot-1 late-item gates and continuous smoothing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hex_helper.data.provider import DatasetDescriptor, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.matchup_optimizer import optimize_next_items

BUNDLED_SEED_ROOT = Path(__file__).resolve().parents[1] / "build" / "bundled_seed"
BUNDLED_1623_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "normal"
BUNDLED_1623_FP = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "first-prismatic"
BUNDLED_STATIC = BUNDLED_SEED_ROOT / "static"


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _build_m2_store(
    tmp_path: Path,
    *,
    static_items: dict[str, ItemStaticInfo],
    heroes: dict[str, dict[str, object]],
    core_builds: dict[str, list[dict[str, object]]],
    item_recs: dict[str, dict[str, dict[str, object]]],
) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache")
    static.items = static_items
    ds = tmp_path / "ds_m2"
    _write_json(ds / "heroes.json", heroes)
    _write_json(ds / "augments.json", {})
    _write_json(ds / "hero_augments.json", {hid: {} for hid in heroes})
    _write_json(ds / "core_builds.json", core_builds)
    _write_json(ds / "hero_item_recommendations.json", item_recs)
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "test", bands=False),
        ds,
    )
    return store


def test_slot1_gates_late_amplifiers_and_unlocks_at_slot2(tmp_path: Path) -> None:
    static_items = {
        "6655": ItemStaticInfo("6655", "卢登的回声", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100, "FlatMPPoolMod": 600}, "", "complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 115}, "", "complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130}, "", "complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 95}, "", "complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3600, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "3085": ItemStaticInfo("3085", "卢安娜的飓风", 2650, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.40, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "3026": ItemStaticInfo("3026", "守护天使", 3200, ("Damage", "Armor"), {"FlatPhysicalDamageMod": 55, "FlatArmorMod": 45}, "", "complete_equipment"),
        "3036": ItemStaticInfo("3036", "多米尼克领主的致意", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "2517": ItemStaticInfo("2517", "无穷饥渴", 3100, ("Damage",), {"FlatPhysicalDamageMod": 65}, "", "complete_equipment"),
        "2501": ItemStaticInfo("2501", "霸王血铠", 3300, ("Damage", "Health"), {"FlatPhysicalDamageMod": 30, "FlatHPPoolMod": 550}, "", "complete_equipment"),
    }
    store = _build_m2_store(
        tmp_path,
        static_items=static_items,
        heroes={
            "103": {"name": "阿狸", "title": "九尾妖狐", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 20},
            "222": {"name": "金克丝", "title": "暴走萝莉", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 21},
            "266": {"name": "亚托克斯", "title": "暗裔剑魔", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 22},
        },
        core_builds={
            "103": [{"items": ["6655", "4645", "3089"], "ordered": True, "games": 60000, "wins": 30600, "win": 0.51, "pick": 0.30}],
            "222": [{"items": ["3031", "3085", "3036"], "ordered": True, "games": 60000, "wins": 30600, "win": 0.51, "pick": 0.30}],
            "266": [{"items": ["2517", "2501"], "ordered": True, "games": 50000, "wins": 25500, "win": 0.51, "pick": 0.25}],
        },
        item_recs={
            "103": {
                "6655": {"games": 80000, "wins": 40800, "win_rate": 0.51, "low_sample": False},
                "3089": {"games": 60000, "wins": 32400, "win_rate": 0.54, "low_sample": False},
                "3135": {"games": 30000, "wins": 15900, "win_rate": 0.53, "low_sample": False},
            },
            "222": {
                "3031": {"games": 80000, "wins": 40800, "win_rate": 0.51, "low_sample": False},
                "3085": {"games": 60000, "wins": 30600, "win_rate": 0.51, "low_sample": False},
                "3026": {"games": 25000, "wins": 13500, "win_rate": 0.54, "low_sample": False},
                "3036": {"games": 45000, "wins": 23850, "win_rate": 0.53, "low_sample": False},
            },
            "266": {
                "2517": {"games": 80000, "wins": 40400, "win_rate": 0.505, "low_sample": False},
                "2501": {"games": 40000, "wins": 21600, "win_rate": 0.54, "low_sample": False},
            },
        },
    )

    _, ahri_slot1 = optimize_next_items(store, "103", (), 1400.0, (), (), (), limit=5, collect_breakdown=True)
    assert ahri_slot1[0].item_id == "6655"
    assert ahri_slot1[0].item_id not in ("3089", "3135")
    rabadon1 = next(r for r in ahri_slot1 if r.item_id == "3089")
    assert rabadon1.score_breakdown["penalties"] <= -5.0

    _, ahri_slot2 = optimize_next_items(store, "103", ("6655",), 3600.0, (), (), (), limit=5, collect_breakdown=True)
    rabadon2 = next(r for r in ahri_slot2 if r.item_id == "3089")
    assert rabadon2.score_breakdown["penalties"] == 0.0

    _, jinx_slot1 = optimize_next_items(store, "222", (), 1400.0, (), (), (), limit=5)
    assert jinx_slot1[0].item_id in ("3031", "3085")
    assert jinx_slot1[0].item_id not in ("3026", "3036")

    _, aatrox_slot1 = optimize_next_items(store, "266", (), 1400.0, (), (), (), limit=5)
    assert aatrox_slot1[0].item_id == "2517"
    assert aatrox_slot1[0].item_id != "2501"


def test_smooth_pop_bonus_scale_eliminates_zero_cliff(tmp_path: Path) -> None:
    static_items = {
        "6655": ItemStaticInfo("6655", "卢登的回声", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100}, "", "complete_equipment"),
        "4628": ItemStaticInfo("4628", "视界专注", 2700, ("SpellDamage",), {"FlatMagicDamageMod": 90}, "", "complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 115}, "", "complete_equipment"),
        "3118": ItemStaticInfo("3118", "残疫", 2700, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 85}, "", "complete_equipment"),
    }
    store = _build_m2_store(
        tmp_path,
        static_items=static_items,
        heroes={"101": {"name": "泽拉斯", "title": "远古巫灵", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 20}},
        core_builds={"101": [{"items": ["6655", "4628", "4645"], "ordered": True, "games": 60000, "wins": 30300, "win": 0.505, "pick": 0.30}]},
        item_recs={
            "101": {
                "6655": {"games": 80000, "wins": 40800, "win_rate": 0.510, "low_sample": False},
                # Mildly negative (-0.15%) core item sits in smooth (-0.40, 0.0) transition zone
                "4628": {"games": 70000, "wins": 34895, "win_rate": 0.4985, "low_sample": False},
                # Deep negative (-1.20%) item sits below -0.40 -> stays at 0.0
                "3118": {"games": 70000, "wins": 34160, "win_rate": 0.488, "low_sample": False},
            }
        },
    )
    _, recs = optimize_next_items(store, "101", (), 1400.0, (), (), (), limit=5, collect_breakdown=True)
    rec_4628 = next(r for r in recs if r.item_id == "4628")
    rec_3118 = next(r for r in recs if r.item_id == "3118")
    assert 0.0 < rec_4628.score_breakdown["adoption_bonus"] < 2.0
    assert rec_3118.score_breakdown["adoption_bonus"] == 0.0


def test_negative_offset_hero_recovers_mainstream_core_starter(tmp_path: Path) -> None:
    static_items = {
        "6655": ItemStaticInfo("6655", "卢登的回声", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100}, "", "complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 115}, "", "complete_equipment"),
        "3118": ItemStaticInfo("3118", "残疫", 2700, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 85}, "", "complete_equipment"),
        "4629": ItemStaticInfo("4629", "星界驱驰", 3000, ("SpellDamage",), {"FlatMagicDamageMod": 75}, "", "complete_equipment"),
        "6696": ItemStaticInfo("6696", "公理圆弧", 2750, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 55}, "", "complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3600, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 50, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "6699": ItemStaticInfo("6699", "电震涡流剑", 3000, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 55}, "", "complete_equipment"),
    }
    store = _build_m2_store(
        tmp_path,
        static_items=static_items,
        heroes={
            "99": {"name": "拉克丝", "title": "光辉", "games": 300000, "wins": 146700, "win_rate": 0.489, "pick_rate": 0.06, "rank": 20},
            "51": {"name": "凯特琳", "title": "皮城女警", "games": 300000, "wins": 149400, "win_rate": 0.498, "pick_rate": 0.06, "rank": 25},
        },
        core_builds={
            "99": [{"items": ["6655", "4645", "3118"], "ordered": True, "games": 90000, "wins": 43740, "win": 0.486, "pick": 0.35}],
            "51": [{"items": ["6676", "3031", "6696"], "ordered": True, "games": 90000, "wins": 43920, "win": 0.488, "pick": 0.35}],
        },
        item_recs={
            "99": {
                "6655": {"games": 120000, "wins": 58200, "win_rate": 0.485, "low_sample": False},
                "4645": {"games": 110000, "wins": 52030, "win_rate": 0.473, "low_sample": False},
                "4629": {"games": 2000, "wins": 982, "win_rate": 0.491, "low_sample": False},
            },
            "51": {
                "3031": {"games": 200000, "wins": 95600, "win_rate": 0.478, "low_sample": False},
                "6676": {"games": 180000, "wins": 85320, "win_rate": 0.474, "low_sample": False},
                "6696": {"games": 80000, "wins": 39120, "win_rate": 0.489, "low_sample": False},
                "6699": {"games": 5000, "wins": 2495, "win_rate": 0.499, "low_sample": False},
            },
        },
    )
    _, lux_recs = optimize_next_items(store, "99", (), 1400.0, (), (), (), limit=4)
    assert lux_recs[0].item_id == "6655"
    _, cait_recs = optimize_next_items(store, "51", (), 1400.0, (), (), (), limit=4)
    assert cait_recs[0].item_id == "6676"


def test_empty_stats_fallback_prevents_3156_and_tank_leaks(tmp_path: Path) -> None:
    # Real offline metadata fallback can leave ItemStaticInfo.stats == {}
    static_items = {
        "6655": ItemStaticInfo("6655", "卢登的回声", 2750, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100}, "", "complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage",), {"FlatMagicDamageMod": 115}, "", "complete_equipment"),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, (), {}, "", "complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, (), {}, "", "complete_equipment"),
        "3109": ItemStaticInfo("3109", "骑士之誓", 2300, ("Health", "Armor"), {"FlatHPPoolMod": 200, "FlatArmorMod": 40}, "", "complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health",), {"FlatHPPoolMod": 900}, "", "complete_equipment"),
        "2502": ItemStaticInfo("2502", "无终恨意", 2800, (), {}, "", "complete_equipment"),
        "2517": ItemStaticInfo("2517", "无穷饥渴", 3100, ("Damage",), {"FlatPhysicalDamageMod": 65}, "", "complete_equipment"),
        "6333": ItemStaticInfo("6333", "死亡之舞", 3300, ("Damage", "Armor"), {"FlatPhysicalDamageMod": 60, "FlatArmorMod": 50}, "", "complete_equipment"),
    }
    store = _build_m2_store(
        tmp_path,
        static_items=static_items,
        heroes={
            "99": {"name": "拉克丝", "title": "光辉", "games": 200000, "wins": 98000, "win_rate": 0.49, "pick_rate": 0.04, "rank": 20},
            "526": {"name": "芮尔", "title": "镕铁少女", "games": 200000, "wins": 106000, "win_rate": 0.53, "pick_rate": 0.03, "rank": 10},
            "266": {"name": "亚托克斯", "title": "暗裔剑魔", "games": 200000, "wins": 96000, "win_rate": 0.48, "pick_rate": 0.04, "rank": 25},
        },
        core_builds={
            "99": [{"items": ["6655", "4645"], "ordered": True, "games": 60000, "wins": 29400, "win": 0.49, "pick": 0.30}],
            "526": [{"items": ["3109", "3084"], "ordered": True, "games": 40000, "wins": 22000, "win": 0.55, "pick": 0.25}],
            "266": [{"items": ["2517", "6333"], "ordered": True, "games": 60000, "wins": 29400, "win": 0.49, "pick": 0.30}],
        },
        item_recs={
            "99": {
                "6655": {"games": 80000, "wins": 39200, "win_rate": 0.49, "low_sample": False},
                "3156": {"games": 500, "wins": 290, "win_rate": 0.58, "low_sample": False},
                "6617": {"games": 1000, "wins": 560, "win_rate": 0.56, "low_sample": False},
            },
            "526": {
                "3109": {"games": 20000, "wins": 11200, "win_rate": 0.56, "low_sample": False},
                "3156": {"games": 400, "wins": 240, "win_rate": 0.60, "low_sample": False},
            },
            "266": {
                "2517": {"games": 60000, "wins": 29400, "win_rate": 0.49, "low_sample": False},
                "2502": {"games": 5000, "wins": 2800, "win_rate": 0.56, "low_sample": False},
            },
        },
    )
    _, lux_recs = optimize_next_items(store, "99", (), 1400.0, (), (), (), limit=8)
    assert all(r.item_id not in ("3156", "6617") for r in lux_recs)

    _, rell_recs = optimize_next_items(store, "526", (), 1400.0, (), (), (), limit=8)
    assert all(r.item_id != "3156" for r in rell_recs)

    _, aatrox_recs = optimize_next_items(store, "266", (), 1400.0, (), (), (), limit=8)
    assert all(r.item_id != "2502" for r in aatrox_recs)


def test_real_1623_12_hero_slot1_smoke() -> None:
    assert BUNDLED_1623_NORMAL.is_dir()
    assert (BUNDLED_STATIC / "ddragon_items.json").is_file()

    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "local", False), BUNDLED_1623_NORMAL)

    expectations = {
        "51": lambda top: top[0] in ("6696", "3031", "6676", "3032", "2523") and "3026" not in top[:3],
        "222": lambda top: top[0] in ("3085", "3031", "2523", "3032"),
        "266": lambda top: top[0] in ("6697", "2517", "6333") and all(x not in top[:3] for x in ("2501", "3083", "2502")),
        "103": lambda top: top[0] == "2503" and "3089" not in top[:3] and "3156" not in top[:5],
        "99": lambda top: top[0] == "6655" and "3156" not in top[:5] and "6617" not in top[:5],
        "62": lambda top: top[0] in ("6697", "6333", "3078", "2517", "3084") and any(x in top[:2] for x in ("3078", "6697", "6333", "2517")),
        "526": lambda top: top[0] in ("3109", "2524", "3084", "6665", "2502") and "3156" not in top[:5],
        "81": lambda top: top[0] == "3078",
        "202": lambda top: top[0] in ("6676", "6696", "6697"),
        "145": lambda top: top[0] in ("6655", "2510") and "3089" not in top[:3],
        "45": lambda top: top[0] in ("6657", "6655", "3003") and "3089" not in top[:3] and "3156" not in top[:5],
        "267": lambda top: top[0] == "6617",
    }
    for hid, predicate in expectations.items():
        _, recs = optimize_next_items(store, hid, (), 1400.0, (), (), (), limit=5)
        top_ids = [r.item_id for r in recs]
        assert predicate(top_ids), f"Hero {hid} unexpected Slot-1 top_ids={top_ids}"
