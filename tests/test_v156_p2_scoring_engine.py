"""P2 scoring, asset exclusion, and reconciler regression suite (P2-1, P2-3, P2-5)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from hex_helper.data.augment_combos import get_augment_combo_db
from hex_helper.data.item_exclusions import get_item_exclusion_db
from hex_helper.data.provider import (
    AugmentInfo,
    CoreBuild,
    DatasetDescriptor,
    HeroStat,
    ItemRecStat,
    ItemStaticInfo,
)
from hex_helper.data.special_builds import get_special_augment_db
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.augment_combo import (
    ULT_CYCLE_AUGMENT_IDS,
    build_combo_plan,
    evaluate_picker_combos,
)
from hex_helper.scoring.build_synergy import (
    NO_ULT_FORBIDDEN_ITEM_IDS,
    evaluate_augment_synergies,
    get_augment_forbidden_item_ids,
    get_special_augment_candidate_items,
    resolve_special_builds,
)
from hex_helper.scoring.matchup_optimizer import (
    MatchupThreatProfile,
    _is_urgent_missing_threat_counter,
    build_next_buy_plan,
    compute_warmog_hp_gap,
    evaluate_full_build_swap,
    items_mutually_exclusive_in_plan,
    optimize_next_items,
    reconcile_match_build_plan,
    reconcile_match_build_plan_with_trace,
)
from hex_helper.scoring.tier import AugmentScore, rank_picker_cards

LIVE_CACHE_ROOT = (
    Path(os.environ.get("LOCALAPPDATA", r"C:\Users\Administrator\AppData\Local"))
    / "HexHelper"
    / "cache"
)
LIVE_1623_NORMAL = LIVE_CACHE_ROOT / "datasets" / "16.23" / "normal"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _load_live_1623_store() -> DataStore:
    static = StaticAssetsManager(LIVE_CACHE_ROOT)
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "test", bands=False),
        LIVE_1623_NORMAL,
    )
    return store


def _make_p2_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        # Components
        "1038": ItemStaticInfo("1038", "暴风之剑", 1300, ("Damage",), {"FlatPhysicalDamageMod": 40.0}, category="other"),
        "3133": ItemStaticInfo("3133", "考尔菲德的战锤", 1050, ("Damage", "AbilityHaste"), {"FlatPhysicalDamageMod": 20.0}, category="other"),
        "3134": ItemStaticInfo("3134", "锯齿短匕", 1000, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 20.0}, category="other"),
        "3070": ItemStaticInfo("3070", "女神之泪", 400, ("Mana",), {"FlatMPPoolMod": 240.0}, category="other"),
        # Ult-reliant forbidden items under 1004
        "6696": ItemStaticInfo("6696", "公理圆弧", 2750, ("Damage", "ArmorPenetration", "AbilityHaste"), {"FlatPhysicalDamageMod": 55.0}, components=("3134", "3133"), category="complete_equipment"),
        "226696": ItemStaticInfo("226696", "公理圆弧", 2750, ("Damage", "ArmorPenetration", "AbilityHaste"), {"FlatPhysicalDamageMod": 55.0}, components=("3134", "3133"), category="complete_equipment"),
        "3118": ItemStaticInfo("3118", "残疫", 2700, ("SpellDamage", "Mana", "AbilityHaste"), {"FlatMagicDamageMod": 85.0, "FlatMPPoolMod": 600.0}, category="complete_equipment"),
        "3050": ItemStaticInfo("3050", "基克的聚合", 2200, ("Health", "Armor", "Mana", "AbilityHaste"), {"FlatHPPoolMod": 300.0, "FlatArmorMod": 25.0, "FlatMPPoolMod": 250.0}, category="complete_equipment"),
        "2512": ItemStaticInfo("2512", "猎魔人弩箭", 3000, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.45, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3073": ItemStaticInfo("3073", "海克斯注力刚壁", 3000, ("Damage", "AttackSpeed", "Health", "AbilityHaste"), {"FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.20, "FlatHPPoolMod": 450.0}, category="complete_equipment"),
        # Preserved non-ult haste/ability items
        "3161": ItemStaticInfo("3161", "朔极之矛", 3100, ("Damage", "Health", "AbilityHaste"), {"FlatPhysicalDamageMod": 45.0, "FlatHPPoolMod": 450.0}, components=("3133",), category="complete_equipment"),
        "6675": ItemStaticInfo("6675", "纳沃利烁刃", 2650, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.40, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        # AD / Bruiser / Crit / Counter
        "6333": ItemStaticInfo("6333", "死亡之舞", 3300, ("Damage", "Armor", "AbilityHaste"), {"FlatPhysicalDamageMod": 60.0, "FlatArmorMod": 50.0}, components=("3133",), category="complete_equipment"),
        "6697": ItemStaticInfo("6697", "狂妄", 3000, ("Damage", "ArmorPenetration", "AbilityHaste"), {"FlatPhysicalDamageMod": 60.0}, components=("3134", "3133"), category="complete_equipment"),
        "3071": ItemStaticInfo("3071", "黑色切割者", 3000, ("Damage", "Health", "AbilityHaste"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "6610": ItemStaticInfo("6610", "焚天", 3100, ("Damage", "Health", "AbilityHaste"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "3508": ItemStaticInfo("3508", "夺萃之镰", 2900, ("Damage", "CriticalStrike", "AbilityHaste"), {"FlatPhysicalDamageMod": 60.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3600, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, components=("1038",), category="complete_equipment"),
        "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 50.0, "FlatCritChanceMod": 0.25}, components=("3134",), category="complete_equipment"),
        "3036": ItemStaticInfo("3036", "多米尼克领主的致意", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3200, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment", has_grievous=True),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3000, ("Damage", "Health", "AbilityHaste"), {"FlatPhysicalDamageMod": 45.0, "FlatHPPoolMod": 450.0}, category="complete_equipment", has_grievous=True),
        "6695": ItemStaticInfo("6695", "巨蛇之牙", 2500, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 55.0}, category="complete_equipment", has_shield_break=True),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, ("Damage", "SpellBlock", "AbilityHaste"), {"FlatPhysicalDamageMod": 60.0, "FlatSpellBlockMod": 40.0}, category="complete_equipment"),
        "3139": ItemStaticInfo("3139", "水银弯刀", 3200, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 40.0, "FlatSpellBlockMod": 35.0}, category="complete_equipment"),
        "3053": ItemStaticInfo("3053", "斯特拉克的挑战护手", 3200, ("Health", "Damage"), {"FlatHPPoolMod": 400.0}, category="complete_equipment"),
        # Tear & Mana items + Yuumi CoD items
        "3004": ItemStaticInfo("3004", "魔宗", 2900, ("Damage", "Mana", "AbilityHaste"), {"FlatPhysicalDamageMod": 35.0, "FlatMPPoolMod": 500.0}, components=("3070",), category="complete_equipment"),
        "3042": ItemStaticInfo("3042", "魔切", 2900, ("Damage", "Mana", "AbilityHaste"), {"FlatPhysicalDamageMod": 35.0, "FlatMPPoolMod": 1000.0}, category="complete_equipment"),
        "3003": ItemStaticInfo("3003", "大天使之杖", 2900, ("SpellDamage", "Mana", "AbilityHaste"), {"FlatMagicDamageMod": 70.0, "FlatMPPoolMod": 600.0}, components=("3070",), category="complete_equipment"),
        "3040": ItemStaticInfo("3040", "炽天使之拥", 2900, ("SpellDamage", "Mana", "AbilityHaste"), {"FlatMagicDamageMod": 70.0, "FlatMPPoolMod": 1000.0}, category="complete_equipment"),
        "3119": ItemStaticInfo("3119", "凛冬之临", 2400, ("Health", "Mana", "AbilityHaste"), {"FlatHPPoolMod": 550.0, "FlatMPPoolMod": 500.0}, components=("3070",), category="complete_equipment"),
        "3110": ItemStaticInfo("3110", "冰霜之心", 2500, ("Armor", "Mana", "AbilityHaste"), {"FlatArmorMod": 75.0, "FlatMPPoolMod": 400.0}, category="complete_equipment"),
        "6657": ItemStaticInfo("6657", "时光之杖", 2600, ("Health", "SpellDamage", "Mana"), {"FlatMagicDamageMod": 50.0, "FlatHPPoolMod": 350.0, "FlatMPPoolMod": 500.0}, category="complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana", "AbilityHaste"), {"FlatMagicDamageMod": 100.0, "FlatMPPoolMod": 600.0}, category="complete_equipment"),
        "2503": ItemStaticInfo("2503", "黯炎火炬", 2800, ("SpellDamage", "Mana", "AbilityHaste"), {"FlatMagicDamageMod": 80.0, "FlatMPPoolMod": 600.0}, category="complete_equipment"),
        "2526": ItemStaticInfo("2526", "耳语头环", 2250, ("Health", "Mana", "ManaRegen"), {"FlatMPPoolMod": 300.0, "FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 30.0}, components=("3070",), category="complete_equipment"),
        "2530": ItemStaticInfo("2530", "歌之权冠", 2250, ("Health", "Mana", "ManaRegen"), {"FlatMPPoolMod": 1000.0, "FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 30.0}, category="complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health", "HealthRegen"), {"FlatHPPoolMod": 900.0}, category="complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health", "HealthRegen"), {"FlatHPPoolMod": 1000.0}, category="complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, category="complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("Health", "ManaRegen"), {"FlatMagicDamageMod": 25.0, "FlatHPPoolMod": 200.0}, category="complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3500, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "3165": ItemStaticInfo("3165", "莫雷洛秘典", 2850, ("Health", "SpellDamage"), {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 75.0}, category="complete_equipment", has_grievous=True),
        "3115": ItemStaticInfo("3115", "纳什之牙", 2900, ("AttackSpeed", "SpellDamage", "OnHit"), {"FlatMagicDamageMod": 80.0, "PercentAttackSpeedMod": 0.50}, category="complete_equipment"),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable",), {}, category="consumable"),
        "2140": ItemStaticInfo("2140", "愤怒合剂", 500, ("Consumable",), {}, category="consumable"),
    }
    static.hero_aliases.update({"799": "Ambessa", "517": "Sylas", "222": "Jinx", "13": "Ryze", "350": "Yuumi", "516": "Ornn"})
    static.hero_cn_names.update({"799": "铁血狼母", "517": "解脱者", "222": "暴走萝莉", "13": "符文法师", "350": "魔法猫咪", "516": "山隐之焰"})

    ds_dir = tmp_path / "ds_p2"
    _write_json(
        ds_dir / "heroes.json",
        {
            "799": {"name": "安蓓萨", "title": "铁血狼母", "games": 100000, "wins": 53000, "win_rate": 0.53, "pick_rate": 0.04, "rank": 18},
            "517": {"name": "塞拉斯", "title": "解脱者", "games": 120000, "wins": 60000, "win_rate": 0.50, "pick_rate": 0.06, "rank": 30},
            "222": {"name": "金克丝", "title": "暴走萝莉", "games": 150000, "wins": 78000, "win_rate": 0.52, "pick_rate": 0.08, "rank": 12},
            "13": {"name": "瑞兹", "title": "符文法师", "games": 100000, "wins": 51000, "win_rate": 0.51, "pick_rate": 0.04, "rank": 25},
            "350": {"name": "悠米", "title": "魔法猫咪", "games": 90000, "wins": 45000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 28},
            "516": {"name": "奥恩", "title": "山隐之焰", "games": 90000, "wins": 46800, "win_rate": 0.52, "pick_rate": 0.04, "rank": 20},
        },
    )
    _write_json(
        ds_dir / "augments.json",
        {
            "1004": {"name": "回归基本功", "rarity": "prismatic"},
            "3086": {"name": "小蜜蜂！！！", "rarity": "gold"},
            "1413": {"name": "和我一起困在这里", "rarity": "prismatic"},
            "1056": {"name": "由心及物", "rarity": "silver"},
            "1015": {"name": "死亡之环", "rarity": "prismatic"},
            "1388": {"name": "无限循环往复", "rarity": "prismatic"},
            "1068": {"name": "循环往复", "rarity": "gold"},
            "1030": {"name": "尤里卡", "rarity": "prismatic"},
        },
    )
    _write_json(
        ds_dir / "hero_augments.json",
        {
            "799": {
                "1004": {"games": 3000, "wins": 1710, "win_rate": 0.57},
                "3086": {"games": 2000, "wins": 1100, "win_rate": 0.55},
                "1413": {"games": 1500, "wins": 810, "win_rate": 0.54},
                "1068": {"games": 2500, "wins": 1350, "win_rate": 0.54},
            },
            "517": {"1056": {"games": 2000, "wins": 1060, "win_rate": 0.53}},
            "222": {"1004": {"games": 2000, "wins": 1060, "win_rate": 0.53}},
            "13": {"1056": {"games": 2000, "wins": 1060, "win_rate": 0.53}},
            "350": {"1015": {"games": 2000, "wins": 1100, "win_rate": 0.55}, "1056": {"games": 2000, "wins": 1080, "win_rate": 0.54}},
        },
    )
    _write_json(
        ds_dir / "core_builds.json",
        {
            "799": [
                {"items": ["6696", "6333", "3161"], "ordered": True, "games": 40000, "wins": 22000, "win": 0.55, "pick": 0.40},
                {"items": ["3161", "6333", "3071"], "ordered": True, "games": 20000, "wins": 10800, "win": 0.54, "pick": 0.20},
            ],
            "517": [
                {"items": ["3508", "6333", "3004"], "ordered": True, "games": 25000, "wins": 13500, "win": 0.54, "pick": 0.25},
                {"items": ["6655", "3003", "3089"], "ordered": True, "games": 20000, "wins": 10400, "win": 0.52, "pick": 0.20},
            ],
            "222": [
                {"items": ["3031", "6675", "3036"], "ordered": True, "games": 30000, "wins": 16200, "win": 0.54, "pick": 0.35},
            ],
            "13": [
                {"items": ["3003", "3119", "3089"], "ordered": True, "games": 25000, "wins": 13500, "win": 0.54, "pick": 0.35},
            ],
            "350": [
                {"items": ["6617", "2526", "3089"], "ordered": True, "games": 15000, "wins": 7800, "win": 0.52, "pick": 0.30},
            ],
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "799": {
                "6696": {"games": 70000, "wins": 39900, "win_rate": 0.57},
                "3161": {"games": 65000, "wins": 36400, "win_rate": 0.56},
                "6333": {"games": 60000, "wins": 33000, "win_rate": 0.55},
                "6697": {"games": 45000, "wins": 24750, "win_rate": 0.55},
                "3071": {"games": 40000, "wins": 21600, "win_rate": 0.54},
                "6610": {"games": 38000, "wins": 20520, "win_rate": 0.54},
                "3156": {"games": 25000, "wins": 13500, "win_rate": 0.54},
                "6609": {"games": 12000, "wins": 6360, "win_rate": 0.53},
                "3118": {"games": 3000, "wins": 1620, "win_rate": 0.54},
                "3050": {"games": 3000, "wins": 1620, "win_rate": 0.54},
                "3073": {"games": 5000, "wins": 2700, "win_rate": 0.54},
            },
            "517": {
                "3508": {"games": 30000, "wins": 16200, "win_rate": 0.54},
                "6333": {"games": 28000, "wins": 15120, "win_rate": 0.54},
                "3004": {"games": 22000, "wins": 11660, "win_rate": 0.53},
                "3003": {"games": 20000, "wins": 10600, "win_rate": 0.53},
                "3119": {"games": 15000, "wins": 7950, "win_rate": 0.53},
                "3110": {"games": 12000, "wins": 6360, "win_rate": 0.53},
                "6657": {"games": 35000, "wins": 18200, "win_rate": 0.52},
            },
            "222": {
                "3031": {"games": 50000, "wins": 27500, "win_rate": 0.55},
                "6675": {"games": 45000, "wins": 24750, "win_rate": 0.55},
                "2512": {"games": 40000, "wins": 22400, "win_rate": 0.56},
                "3036": {"games": 35000, "wins": 18900, "win_rate": 0.54},
                "6676": {"games": 30000, "wins": 16200, "win_rate": 0.54},
            },
            "13": {
                "3003": {"games": 40000, "wins": 21600, "win_rate": 0.54},
                "3119": {"games": 35000, "wins": 18900, "win_rate": 0.54},
                "3089": {"games": 30000, "wins": 16500, "win_rate": 0.55},
                "6657": {"games": 28000, "wins": 14840, "win_rate": 0.53},
            },
            "350": {
                "6617": {"games": 20000, "wins": 10800, "win_rate": 0.54},
                "2526": {"games": 18000, "wins": 9720, "win_rate": 0.54},
                "3083": {"games": 5000, "wins": 2650, "win_rate": 0.53},
                "3065": {"games": 4000, "wins": 2120, "win_rate": 0.53},
            },
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "test", bands=False), ds_dir)
    return store


def test_p2_1_1004_ambessa_full_chain_ban_and_3161_6675_preservation(tmp_path: Path) -> None:
    store = _make_p2_store(tmp_path)
    sdb = get_special_augment_db()
    sp_1004 = sdb.get_by_id("1004")
    assert sp_1004 is not None
    assert set(sp_1004.forbid_items) == {"6696", "3118", "3050", "2512", "3073"}
    assert "3161" not in sp_1004.forbid_items
    assert "6675" not in sp_1004.forbid_items
    assert "海克斯注力刚壁3073" in sp_1004.avoid_note

    coach_dict = sp_1004.to_coach_dict(store)
    assert "forbid_items" in coach_dict
    assert any("3073" in x for x in coach_dict["forbid_items"])
    assert any("6696" in x for x in coach_dict["forbid_items"])

    assert NO_ULT_FORBIDDEN_ITEM_IDS == frozenset({"6696", "3118", "3050", "2512", "3073"})
    forbid_ids = get_augment_forbidden_item_ids(store, ["1004"])
    assert forbid_ids == NO_ULT_FORBIDDEN_ITEM_IDS

    # 1. Synergy engine: 1004 + 3086 penalizes 3118 & 226696 with NO positive labels, preserves 3161
    for fid in ("6696", "226696", "3118", "3050", "2512", "3073"):
        sc, lbls = evaluate_augment_synergies(store, ["1004", "3086"], store.get_item_info(fid))
        assert sc <= -12.0
        assert lbls == []
    sc_3161, lbls_3161 = evaluate_augment_synergies(store, ["1004"], store.get_item_info("3161"))
    assert sc_3161 > 0.0 and lbls_3161
    cands_1004, _ = get_special_augment_candidate_items(store, ["1004", "3086"])
    assert not (set(cands_1004) & NO_ULT_FORBIDDEN_ITEM_IDS)

    # 2. Optimizer + Buy Plan across 0/1/2/3 complete items for Ambessa (1004 + 3086)
    enemies = [PlayerLiveInfo("e1", "瑞兹", "Ryze", "CHAOS", False, 11, 3, 2, 4, ("6657",))]
    for owned in ((), ("3161",), ("3161", "6333"), ("3161", "6333", "3071")):
        thr, recs = optimize_next_items(store, "799", owned, 3400.0, ["1004", "3086"], [], enemies, limit=8)
        rec_ids = {r.item_id for r in recs}
        assert not (rec_ids & NO_ULT_FORBIDDEN_ITEM_IDS), f"Forbidden ult item leaked for owned={owned}: {rec_ids}"
        if "3161" not in owned:
            assert "3161" in rec_ids
        plan = build_next_buy_plan(store, "799", owned, 3400.0, recs, threat=thr, selected_augments=["1004", "3086"])
        assert plan is not None
        assert plan.target.item_id not in NO_ULT_FORBIDDEN_ITEM_IDS
        assert not (set(plan.remaining_build_ids) & NO_ULT_FORBIDDEN_ITEM_IDS)

    # 6675 Navori Flickerblade remains completely allowed on Crit ADC (Jinx 222) while 2512 is banned
    _, jinx_recs = optimize_next_items(store, "222", ("3031",), 3400.0, ["1004"], [], enemies, limit=6)
    jinx_ids = {r.item_id for r in jinx_recs}
    assert "6675" in jinx_ids
    assert "2512" not in jinx_ids

    # 3. >=1200G component lock break in reconcile (holds 3134+3133 = 2050G toward 6696 / 226696)
    for locked_bad in ("6696", "226696"):
        lock_plain, plan_plain = reconcile_match_build_plan(
            store,
            ("3134", "3133"),
            [locked_bad, "6333", "3161"],
            locked_bad,
            ["226696", "6333", "3161"],
            allow_overhaul=False,
            hero_id="799",
            selected_augments=("1004",),
        )
        lock_tr, plan_tr, trace = reconcile_match_build_plan_with_trace(
            store,
            ("3134", "3133"),
            [locked_bad, "6333", "3161"],
            locked_bad,
            ["226696", "6333", "3161"],
            allow_overhaul=False,
            hero_id="799",
            selected_augments=("1004",),
        )
        assert (lock_plain, plan_plain) == (lock_tr, plan_tr)
        assert lock_tr == "6333"
        assert "6696" not in plan_tr and "226696" not in plan_tr
        assert trace["overridden"] is True
        assert trace["override_reason"] == "augment_forbidden_item"

    # 4. Full-build swap: 6696 (even as top hero core item) MUST NOT be protected & ranks highest replaceable
    heal_threat = MatchupThreatProfile(
        enemy_armor_score=1.0,
        enemy_hp_score=1.2,
        enemy_mr_score=0.8,
        enemy_ad_ratio=0.55,
        enemy_ap_ratio=0.45,
        enemy_heal_score=3.2,
        enemy_shield_score=0.5,
        enemy_cc_score=1.0,
        ally_has_grievous=False,
        ally_has_shield_break=True,
        top_threat_name="索拉卡",
        top_threat_kda="1/2/20",
        top_threat_type="MIXED",
        summary_tags=("敌方高回复(缺重伤)",),
    )
    ambessa_6 = ("226696", "3161", "6333", "6697", "3071", "3156")
    sa = evaluate_full_build_swap(
        store,
        "799",
        ambessa_6,
        3500.0,
        (),
        threat=heal_threat,
        selected_augments=("1004",),
        profile="AD",
    )
    assert all(iid != "6696" for iid, _nm, _why in sa.protected_items)
    assert sa.replaceable_items[0][0] == "6696"
    assert sa.replaceable_items[0][2] == "海克斯禁用R·废装优先替换"
    assert sa.recommended_swap is not None
    assert sa.recommended_swap.sell_item_id == "6696"
    assert sa.recommended_swap.buy_item_id not in NO_ULT_FORBIDDEN_ITEM_IDS


def test_p2_1_1413_ult_cycle_bidirectional_and_owned_ult_item_conflict(tmp_path: Path) -> None:
    store = _make_p2_store(tmp_path)
    cdb = get_augment_combo_db()
    assert cdb.get_axes("1413") == ("TANK_HP", "ULT_CYCLE")
    assert "1413" in ULT_CYCLE_AUGMENT_IDS

    # 1. Bidirectional conflict between 1004 and 1413
    v_1004_has = evaluate_picker_combos(
        store, "799", selected_augments=("1004",), my_items=(), offered=[(0, store.get_augment("1413"))]
    )
    assert v_1004_has.cards[0].verdict == "conflict"
    assert v_1004_has.cards[0].combo_delta <= -20.0

    v_1413_has = evaluate_picker_combos(
        store, "799", selected_augments=("1413",), my_items=(), offered=[(0, store.get_augment("1004"))]
    )
    assert v_1413_has.cards[0].verdict == "conflict"
    assert v_1413_has.cards[0].combo_delta <= -20.0

    # 2. Reverse conflict: owning any NO_ULT_FORBIDDEN_ITEM_IDS item conflicts with offered 1004
    for owned_ult, expected_name in (
        ("6696", "公理圆弧"),
        ("226696", "公理圆弧"),
        ("3118", "残疫"),
        ("3073", "海克斯注力刚壁"),
    ):
        verdict = evaluate_picker_combos(
            store,
            "799",
            selected_augments=(),
            my_items=(owned_ult,),
            offered=[(0, store.get_augment("1004")), (1, store.get_augment("1068"))],
        )
        c_1004 = verdict.cards[0]
        assert c_1004.verdict == "conflict"
        assert c_1004.combo_delta <= -8.0
        assert expected_name in c_1004.reason

        decs, _ = rank_picker_cards(
            [
                (0, AugmentScore("1004", "回归基本功", "prismatic", "S", 0.56, 0.56, 0.03, 3000, False)),
                (1, AugmentScore("1068", "循环往复", "gold", "A", 0.54, 0.54, 0.01, 2500, False)),
            ],
            combo_by_slot={0: verdict.cards[0], 1: verdict.cards[1]},
        )
        dec_1004 = next(d for d in decs if d.base_score.augment_id == "1004")
        assert dec_1004.shift_kind == "conflict"
        assert dec_1004.combo_shift <= -8.0

        cplan = build_combo_plan(store, "799", (), (owned_ult,), limit=6)
        assert all(t.augment_id != "1004" for t in cplan.recommended_targets)
        assert all("1004" not in o.missing_core_ids for o in cplan.opening_combos)


def test_p2_3_ad_sylas_1056_profile_gating_and_tear_unstacked_plan_guard(tmp_path: Path) -> None:
    store = _make_p2_store(tmp_path)
    ex_db = get_item_exclusion_db()
    assert ex_db.get_group("tear_unstacked").enforce_in_plan is True  # type: ignore[union-attr]
    assert ex_db.are_mutually_exclusive_in_plan("3003", "3119", store=store) is True
    assert ex_db.are_mutually_exclusive_in_plan("3119", "3040", store=store) is False
    assert ex_db.is_mutually_exclusive_with_owned("3119", ["3040"], store=store) is False

    # 1056 profile overrides & AD Sylas isolation
    sp_base = get_special_augment_db().get_by_id("1056")
    assert sp_base is not None and sp_base.allow_off_profile is False

    ad_entries = resolve_special_builds(store, ["1056"], hero_id="517", profile="AD")
    assert len(ad_entries) == 1
    assert ad_entries[0].core_items == ("3004",)
    assert ad_entries[0].force_items == ()
    assert ad_entries[0].allow_off_profile is False

    cands_ad, exempt_ad = get_special_augment_candidate_items(store, ["1056"], hero_id="517", profile="AD")
    assert cands_ad == ["3004"]
    assert not (exempt_ad & {"3003", "3119", "3110", "6657"})

    # AD Sylas holding AD core + 1056 never gets 3003/3119/3110 injected
    enemies = [PlayerLiveInfo("e1", "瑞兹", "Ryze", "CHAOS", False, 11, 2, 2, 4, ("6657",))]
    thr, sylas_recs = optimize_next_items(
        store, "517", ("3508",), 3200.0, ["1056"], [], enemies, limit=8
    )
    sylas_ids = {r.item_id for r in sylas_recs}
    assert not (sylas_ids & {"3003", "3119", "3110", "6657", "3084"})
    assert "3004" in sylas_ids

    # Future plan never queues two unstacked Tear items at once (e.g. Ryze 3003 + 3119)
    _, ryze_recs = optimize_next_items(store, "13", (), 3200.0, ["1056"], [], enemies, limit=8)
    ryze_plan = build_next_buy_plan(store, "13", (), 3200.0, ryze_recs, threat=thr, selected_augments=["1056"])
    assert ryze_plan is not None
    unstacked_in_plan = [x for x in ryze_plan.remaining_build_ids if x in {"2526", "3003", "3004", "3119"}]
    assert len(unstacked_in_plan) <= 1

    # Owning evolved Seraph's (3040) unlocks 3119 in plan while keeping 3003 excluded
    _, ryze_3040_recs = optimize_next_items(store, "13", ("3040",), 3200.0, ["1056"], [], enemies, limit=8)
    ryze_3040_ids = {r.item_id for r in ryze_3040_recs}
    assert "3119" in ryze_3040_ids
    assert "3003" not in ryze_3040_ids
    assert items_mutually_exclusive_in_plan("3119", "3040", store=store) is False


def test_p2_5_reconcile_slot1_anti_flip_flop_under_major_threat(tmp_path: Path) -> None:
    store = _make_p2_store(tmp_path)
    heavy_ap = MatchupThreatProfile(
        enemy_armor_score=0.5,
        enemy_hp_score=1.0,
        enemy_mr_score=0.5,
        enemy_ad_ratio=0.15,
        enemy_ap_ratio=0.85,
        enemy_heal_score=0.5,
        enemy_shield_score=0.5,
        enemy_cc_score=1.0,
        ally_has_grievous=True,
        ally_has_shield_break=True,
        top_threat_name="瑞兹",
        top_threat_kda="10/2/6",
        top_threat_type="AP",
        summary_tags=("敌方重AP(85%)",),
    )

    # 1. Routine death with 0G toward locked 3031 & non-urgent top proposal (6676) MUST keep 3031 at slot 1
    lock1, plan1 = reconcile_match_build_plan(
        store,
        (),
        ["3031", "6676", "3036"],
        "3031",
        ["6676", "3156", "3031", "3036"],
        allow_overhaul=False,
        hero_id="222",
        threat=heavy_ap,
    )
    lock1_tr, plan1_tr, trace1 = reconcile_match_build_plan_with_trace(
        store,
        (),
        ["3031", "6676", "3036"],
        "3031",
        ["6676", "3156", "3031", "3036"],
        allow_overhaul=False,
        hero_id="222",
        threat=heavy_ap,
    )
    assert (lock1, plan1) == (lock1_tr, plan1_tr)
    assert lock1_tr == "3031" and plan1_tr[0] == "3031"
    assert "3156" in plan1_tr[1:4]
    assert trace1["overridden"] is False
    assert trace1["override_reason"] == "threat_counter_reorder"

    # 2. Urgent missing threat counter (3156) at proposed[0] with <800G overrides slot 1
    assert _is_urgent_missing_threat_counter("3156", "3031", heavy_ap, eff_lock_credit=0) is True
    assert _is_urgent_missing_threat_counter("6676", "3031", heavy_ap, eff_lock_credit=0) is False
    assert _is_urgent_missing_threat_counter("3156", "3031", heavy_ap, eff_lock_credit=800) is False

    lock2, plan2, trace2 = reconcile_match_build_plan_with_trace(
        store,
        (),
        ["3031", "6676", "3036"],
        "3031",
        ["3156", "3031", "6676"],
        allow_overhaul=False,
        hero_id="222",
        threat=heavy_ap,
    )
    assert lock2 == "3156" and plan2[0] == "3156"
    assert trace2["overridden"] is True
    assert trace2["override_reason"] == "threat_counter_reorder"

    # 3. With >=800G invested in 3031 (1038 = 1300G), even urgent 3156 slots into slot 2
    lock3, plan3, _ = reconcile_match_build_plan_with_trace(
        store,
        ("1038",),
        ["3031", "6676", "3036"],
        "3031",
        ["3156", "3031", "6676"],
        allow_overhaul=False,
        hero_id="222",
        threat=heavy_ap,
    )
    assert lock3 == "3031" and plan3[:2] == ["3031", "3156"]


def test_p2_compute_warmog_hp_gap_export(tmp_path: Path) -> None:
    store = _make_p2_store(tmp_path)
    allies = [
        PlayerLiveInfo("me", "悠米", "Yuumi", "ORDER", False, 11, 1, 1, 8, ()),
        PlayerLiveInfo("tank", "奥恩", "Ornn", "ORDER", False, 11, 2, 2, 10, ("3084", "3065")),
    ]
    gap_empty = compute_warmog_hp_gap(store, "350", "SUPPORT", "", (), ["1015", "1056"], allies)
    assert gap_empty > 0
    gap_met = compute_warmog_hp_gap(store, "350", "SUPPORT", "", ("2530",), ["1015", "1056"], allies)
    assert gap_met == 0
    assert compute_warmog_hp_gap(store, "350", "SUPPORT", "", (), [], allies) == 0


@pytest.mark.skipif(
    not (LIVE_1623_NORMAL / "heroes.json").is_file(),
    reason="Real 16.23/normal dataset not present locally",
)
def test_p2_real_1623_dataset_smoke_ambessa_1004_1413_and_ad_sylas_1056() -> None:
    store = _load_live_1623_store()
    enemies = [PlayerLiveInfo("e1", "瑞兹", "Ryze", "CHAOS", False, 11, 3, 2, 4, ("6657",))]

    # 1. Ambessa (799) + 1004 at 0 and 1 items (3161): all ult items banned, 3161 preserved
    for owned in ((), ("3161",)):
        thr, recs = optimize_next_items(store, "799", owned, 3400.0, ["1004"], [], enemies, limit=6)
        assert not ({r.item_id for r in recs} & NO_ULT_FORBIDDEN_ITEM_IDS)
        plan = build_next_buy_plan(store, "799", owned, 3400.0, recs, threat=thr, selected_augments=["1004"])
        assert plan is not None
        assert plan.target.item_id not in NO_ULT_FORBIDDEN_ITEM_IDS
        assert not (set(plan.remaining_build_ids) & NO_ULT_FORBIDDEN_ITEM_IDS)

    # 2. AD Sylas (517) + 1056: no 3003/3119/3110 and no 2 unstacked tears in plan
    thr_s, sylas_recs = optimize_next_items(
        store, "517", ("3508", "6333"), 3200.0, ["1056"], [], enemies, limit=8
    )
    assert not ({r.item_id for r in sylas_recs} & {"3003", "3119", "3110"})
    sylas_plan = build_next_buy_plan(
        store, "517", ("3508", "6333"), 3200.0, sylas_recs, threat=thr_s, selected_augments=["1056"]
    )
    assert sylas_plan is not None
    assert not (set(sylas_plan.remaining_build_ids) & {"3003", "3119", "3110"})
    unstacked_plan = [x for x in sylas_plan.remaining_build_ids if x in {"2526", "3003", "3004", "3119"}]
    assert len(unstacked_plan) <= 1

    # 3. 1413 <-> 1004 and owned 6696 -> offered 1004 conflict
    v_1413 = evaluate_picker_combos(
        store, "799", selected_augments=("1413",), my_items=(), offered=[(0, store.get_augment("1004"))]
    )
    assert v_1413.cards[0].verdict == "conflict" and v_1413.cards[0].combo_delta <= -20.0
    v_item = evaluate_picker_combos(
        store, "799", selected_augments=(), my_items=("6696",), offered=[(0, store.get_augment("1004"))]
    )
    assert v_item.cards[0].verdict == "conflict" and v_item.cards[0].combo_delta <= -8.0
