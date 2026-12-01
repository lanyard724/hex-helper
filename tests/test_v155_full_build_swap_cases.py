"""Curated full-build swap & EdgeBuildDrawer regression cases for HexHelper v1.5.5."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

import hex_helper.app as app_mod
from hex_helper.bridge.protocol import CoachAdviceItem, CoachAdvicePayload
from hex_helper.data.provider import AugmentInfo, DatasetDescriptor, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.matchup_optimizer import (
    ELIXIR_IDS,
    DynamicItemRec,
    FullBuildSwapAnalysis,
    FullBuildSwapCandidate,
    MatchupThreatProfile,
    NextBuyPlan,
    analyze_matchup_threats,
    build_next_buy_plan,
    evaluate_full_build_swap,
)
from hex_helper.ui.edge_drawer import EdgeBuildDrawer


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _make_swap_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "3110": ItemStaticInfo("3110", "冰霜之心", 2500, ("Armor", "Mana"), {"FlatArmorMod": 75.0, "FlatMPPoolMod": 400.0}, category="complete_equipment"),
        "3075": ItemStaticInfo("3075", "荆棘之甲", 2450, ("Health", "Armor"), {"FlatHPPoolMod": 150.0, "FlatArmorMod": 75.0}, category="complete_equipment", has_grievous=True),
        "3143": ItemStaticInfo("3143", "兰顿之兆", 2700, ("Health", "Armor"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 75.0}, category="complete_equipment"),
        "6662": ItemStaticInfo("6662", "冰脉护手", 2900, ("Health", "Armor", "OnHit"), {"FlatHPPoolMod": 300.0, "FlatArmorMod": 50.0}, category="complete_equipment"),
        "2502": ItemStaticInfo("2502", "无终恨意", 2800, ("Health", "Armor"), {"FlatHPPoolMod": 400.0, "FlatArmorMod": 50.0}, category="complete_equipment"),
        "6665": ItemStaticInfo("6665", "千变者贾修", 3200, ("Health", "Armor", "SpellBlock"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 45.0, "FlatSpellBlockMod": 45.0}, category="complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health", "HealthRegen"), {"FlatHPPoolMod": 900.0}, category="complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health", "HealthRegen"), {"FlatHPPoolMod": 1000.0}, category="complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, category="complete_equipment"),
        "3042": ItemStaticInfo("3042", "魔切", 2900, ("Damage", "Mana", "OnHit"), {"FlatPhysicalDamageMod": 35.0, "FlatMPPoolMod": 1000.0}, category="complete_equipment"),
        "3004": ItemStaticInfo("3004", "魔宗", 2900, ("Damage", "Mana", "OnHit"), {"FlatPhysicalDamageMod": 35.0, "FlatMPPoolMod": 500.0}, category="complete_equipment"),
        "3040": ItemStaticInfo("3040", "炽天使之拥", 2900, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 70.0, "FlatMPPoolMod": 1000.0}, category="complete_equipment"),
        "3003": ItemStaticInfo("3003", "大天使之杖", 2900, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 70.0, "FlatMPPoolMod": 600.0}, category="complete_equipment"),
        "2510": ItemStaticInfo("2510", "黄昏与黎明", 3100, ("Health", "AttackSpeed", "SpellDamage", "OnHit"), {"FlatHPPoolMod": 300.0, "FlatMagicDamageMod": 60.0, "PercentAttackSpeedMod": 0.20}, category="complete_equipment"),
        "3087": ItemStaticInfo("3087", "斯塔缇克电刃", 3000, ("Damage", "AttackSpeed", "SpellDamage", "OnHit"), {"FlatPhysicalDamageMod": 45.0, "FlatMagicDamageMod": 45.0, "PercentAttackSpeedMod": 0.30}, category="complete_equipment"),
        "4633": ItemStaticInfo("4633", "裂隙制造者", 3100, ("Health", "SpellDamage", "SpellVamp"), {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 70.0}, category="complete_equipment"),
        "3153": ItemStaticInfo("3153", "破败王者之刃", 3200, ("Damage", "AttackSpeed", "LifeSteal", "OnHit"), {"FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.25}, category="complete_equipment"),
        "3124": ItemStaticInfo("3124", "鬼索的狂暴之刃", 3000, ("Damage", "AttackSpeed", "SpellDamage", "OnHit"), {"FlatPhysicalDamageMod": 30.0, "FlatMagicDamageMod": 30.0, "PercentAttackSpeedMod": 0.25}, category="complete_equipment"),
        "3146": ItemStaticInfo("3146", "海克斯科技枪刃", 3000, ("Damage", "LifeSteal", "SpellDamage", "SpellVamp"), {"FlatPhysicalDamageMod": 40.0, "FlatMagicDamageMod": 80.0}, category="complete_equipment"),
        "6333": ItemStaticInfo("6333", "死亡之舞", 3300, ("Armor", "Damage", "AbilityHaste"), {"FlatArmorMod": 50.0, "FlatPhysicalDamageMod": 60.0}, category="complete_equipment"),
        "3026": ItemStaticInfo("3026", "守护天使", 3200, ("Armor", "Damage"), {"FlatArmorMod": 45.0, "FlatPhysicalDamageMod": 55.0}, category="complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3400, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3036": ItemStaticInfo("3036", "多米尼克领主的致意", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment", has_grievous=True),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3000, ("Health", "Damage"), {"FlatHPPoolMod": 450.0, "FlatPhysicalDamageMod": 45.0}, category="complete_equipment", has_grievous=True),
        "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 50.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3085": ItemStaticInfo("3085", "卢安娜的飓风", 2650, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.40, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 60.0, "FlatSpellBlockMod": 40.0}, category="complete_equipment"),
        "3091": ItemStaticInfo("3091", "智慧末刃", 2800, ("AttackSpeed", "SpellBlock", "OnHit"), {"PercentAttackSpeedMod": 0.50, "FlatSpellBlockMod": 45.0}, category="complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100.0, "FlatMPPoolMod": 600.0}, category="complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3500, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 95.0}, category="complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"),
        "3165": ItemStaticInfo("3165", "莫雷洛秘典", 2850, ("Health", "SpellDamage"), {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 75.0}, category="complete_equipment", has_grievous=True),
        "3157": ItemStaticInfo("3157", "中娅沙漏", 3250, ("SpellDamage", "Armor"), {"FlatMagicDamageMod": 105.0, "FlatArmorMod": 50.0}, category="complete_equipment"),
        "3102": ItemStaticInfo("3102", "女妖面纱", 3000, ("SpellDamage", "SpellBlock"), {"FlatMagicDamageMod": 105.0, "FlatSpellBlockMod": 40.0}, category="complete_equipment"),
        "3020": ItemStaticInfo("3020", "法师之靴", 1100, ("Boots", "MagicPenetration"), {"FlatMovementSpeedMod": 45.0}, category="other"),
        "3006": ItemStaticInfo("3006", "狂战士胫甲", 1100, ("Boots", "AttackSpeed"), {"FlatMovementSpeedMod": 45.0, "PercentAttackSpeedMod": 0.30}, category="other"),
        "2138": ItemStaticInfo("2138", "钢铁合剂", 500, ("Health", "Consumable"), {}, category="other"),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable", "SpellDamage"), {}, category="other"),
        "2140": ItemStaticInfo("2140", "愤怒合剂", 500, ("Consumable", "Damage"), {}, category="other"),
    }
    static.champions_by_id = {
        "516": "奥恩",
        "106": "沃利贝尔",
        "222": "金克丝",
        "99": "拉克丝",
        "13": "瑞兹",
    }
    static.champion_aliases = {
        "516": "Ornn",
        "106": "Volibear",
        "222": "Jinx",
        "99": "Lux",
        "13": "Ryze",
    }
    static.augment_map = {
        "3049": AugmentInfo("3049", "装甲冲击", "gold", ""),
        "1996": AugmentInfo("1996", "升级：耀光", "gold", ""),
        "1138": AugmentInfo("1138", "渴血", "silver", ""),
        "3058": AugmentInfo("3058", "嗡嗡怪兽", "gold", ""),
        "1054": AugmentInfo("1054", "物法皆修", "prismatic", ""),
    }

    ds_dir = tmp_path / "ds_swap"
    _write_json(
        ds_dir / "augments.json",
        {aid: {"name": info.name, "rarity": info.rarity} for aid, info in static.augment_map.items()},
    )
    _write_json(
        ds_dir / "heroes.json",
        {
            "516": {"name": "奥恩", "title": "山隐之焰", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.04, "rank": 15},
            "106": {"name": "沃利贝尔", "title": "不灭狂雷", "games": 80000, "wins": 41440, "win_rate": 0.518, "pick_rate": 0.05, "rank": 12},
            "222": {"name": "金克丝", "title": "暴走萝莉", "games": 100000, "wins": 52000, "win_rate": 0.52, "pick_rate": 0.08, "rank": 5},
            "99": {"name": "拉克丝", "title": "光辉女郎", "games": 90000, "wins": 46800, "win_rate": 0.52, "pick_rate": 0.07, "rank": 8},
            "13": {"name": "瑞兹", "title": "符文法师", "games": 60000, "wins": 30000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 25},
        },
    )
    _write_json(
        ds_dir / "core_builds.json",
        {
            "516": [{"items": ["3084", "3110", "3075"], "ordered": True, "games": 10000, "wins": 5400, "win": 0.54, "pick": 0.30}],
            "106": [{"items": ["2510", "4633", "3124"], "ordered": True, "games": 12000, "wins": 6360, "win": 0.53, "pick": 0.25}],
            "222": [{"items": ["3031", "6676", "3085"], "ordered": True, "games": 20000, "wins": 10800, "win": 0.54, "pick": 0.35}],
            "99": [{"items": ["6655", "4645", "3089"], "ordered": True, "games": 18000, "wins": 9720, "win": 0.54, "pick": 0.35}],
            "13": [{"items": ["3040", "3089", "3135"], "ordered": True, "games": 15000, "wins": 7800, "win": 0.52, "pick": 0.30}],
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "516": {
                "3110": {"games": 8000, "wins": 4320, "win_rate": 0.54},
                "3075": {"games": 7500, "wins": 4050, "win_rate": 0.54},
                "3143": {"games": 6000, "wins": 3240, "win_rate": 0.54},
                "6662": {"games": 5000, "wins": 2650, "win_rate": 0.53},
                "2502": {"games": 5500, "wins": 2970, "win_rate": 0.54},
                "6665": {"games": 5200, "wins": 2808, "win_rate": 0.54},
            },
            "106": {
                "2510": {"games": 9000, "wins": 4860, "win_rate": 0.54},
                "4633": {"games": 8500, "wins": 4590, "win_rate": 0.54},
                "3087": {"games": 2000, "wins": 1020, "win_rate": 0.51},
                "3153": {"games": 1800, "wins": 918, "win_rate": 0.51},
                "3124": {"games": 6000, "wins": 3240, "win_rate": 0.54},
                "3146": {"games": 1500, "wins": 780, "win_rate": 0.52},
            },
            "222": {
                "3031": {"games": 18000, "wins": 9720, "win_rate": 0.54},
                "6676": {"games": 16000, "wins": 8640, "win_rate": 0.54},
                "3085": {"games": 4000, "wins": 2040, "win_rate": 0.51},
                "3033": {"games": 9000, "wins": 4860, "win_rate": 0.54},
                "6333": {"games": 5000, "wins": 2700, "win_rate": 0.54},
            },
            "99": {
                "6655": {"games": 15000, "wins": 8100, "win_rate": 0.54},
                "4645": {"games": 13000, "wins": 7020, "win_rate": 0.54},
                "3089": {"games": 4000, "wins": 2160, "win_rate": 0.54},
                "3165": {"games": 5000, "wins": 2650, "win_rate": 0.53},
            },
            "13": {
                "3040": {"games": 12000, "wins": 6240, "win_rate": 0.52},
                "3084": {"games": 10000, "wins": 5200, "win_rate": 0.52},
                "3089": {"games": 2000, "wins": 1020, "win_rate": 0.51},
            },
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False), ds_dir)
    return store


def _heavy_ad_threat() -> MatchupThreatProfile:
    return MatchupThreatProfile(
        enemy_armor_score=0.5,
        enemy_hp_score=1.0,
        enemy_mr_score=0.5,
        enemy_ad_ratio=0.82,
        enemy_ap_ratio=0.18,
        enemy_heal_score=0.5,
        enemy_shield_score=0.5,
        enemy_cc_score=1.0,
        ally_has_grievous=True,
        ally_has_shield_break=True,
        top_threat_name="劫",
        top_threat_kda="14/3/5",
        top_threat_type="AD",
        summary_tags=("敌方重AD(82%)",),
    )


def _high_heal_threat() -> MatchupThreatProfile:
    return MatchupThreatProfile(
        enemy_armor_score=1.2,
        enemy_hp_score=1.5,
        enemy_mr_score=0.8,
        enemy_ad_ratio=0.55,
        enemy_ap_ratio=0.45,
        enemy_heal_score=3.4,
        enemy_shield_score=0.5,
        enemy_cc_score=1.0,
        ally_has_grievous=False,
        ally_has_shield_break=True,
        top_threat_name="索拉卡",
        top_threat_kda="2/3/25",
        top_threat_type="MIXED",
        summary_tags=("敌方高回复(缺重伤)",),
    )


def _balanced_low_threat() -> MatchupThreatProfile:
    return MatchupThreatProfile(
        enemy_armor_score=1.0,
        enemy_hp_score=1.5,
        enemy_mr_score=1.0,
        enemy_ad_ratio=0.50,
        enemy_ap_ratio=0.50,
        enemy_heal_score=0.6,
        enemy_shield_score=0.4,
        enemy_cc_score=0.8,
        ally_has_grievous=True,
        ally_has_shield_break=True,
        top_threat_name="拉克丝",
        top_threat_kda="6/6/10",
        top_threat_type="MIXED",
        summary_tags=("均衡局势",),
    )


def test_case_1_armor_core_protection_3049(tmp_path: Path) -> None:
    store = _make_swap_store(tmp_path)
    armor_6 = ("3110", "3075", "3143", "6662", "2502", "6665")
    sa = evaluate_full_build_swap(
        store,
        "516",
        armor_6,
        3500.0,
        (),
        threat=_heavy_ad_threat(),
        selected_augments=("3049",),
        profile="TANK",
    )
    protected_ids = {iid for iid, _nm, _why in sa.protected_items}
    assert protected_ids == set(armor_6)
    assert sa.replaceable_items == ()
    assert sa.recommended_swap is None
    assert sa.prefer_elixir is True

    plan = build_next_buy_plan(
        store,
        "516",
        armor_6,
        3500.0,
        [],
        threat=_heavy_ad_threat(),
        selected_augments=("3049",),
        preferred_profile="TANK",
    )
    assert plan is not None
    assert plan.is_full_build is True
    assert plan.target.item_id == "2138"
    assert plan.swap_analysis == sa


def test_case_2_volibear_seq51_forensic_replay(tmp_path: Path) -> None:
    store = _make_swap_store(tmp_path)
    voli_items = ("3042", "2510", "3087", "4633", "3153", "3124")
    voli_augs = ("1996", "1138", "3058", "1054")
    enemies = [
        PlayerLiveInfo("e1", "劫", "Zed", "CHAOS", False, 16, 15, 2, 5, ("6676", "3036")),
        PlayerLiveInfo("e2", "金克丝", "Jinx", "CHAOS", False, 15, 10, 4, 8, ("3031", "3085")),
        PlayerLiveInfo("e3", "德莱文", "Draven", "CHAOS", False, 15, 9, 4, 4, ("3031", "6676")),
        PlayerLiveInfo("e4", "奥恩", "Ornn", "CHAOS", False, 15, 2, 4, 12, ("3075", "3110")),
        PlayerLiveInfo("e5", "拉克丝", "Lux", "CHAOS", False, 15, 4, 6, 10, ("6655",)),
    ]
    threat = analyze_matchup_threats(store, [], enemies)
    sa = evaluate_full_build_swap(
        store,
        "106",
        voli_items,
        3500.0,
        (),
        threat=threat,
        selected_augments=voli_augs,
        profile="HYBRID",
    )
    # 3146 海克斯科技枪刃 must NEVER be recommended as a swap target
    assert sa.recommended_swap is None or sa.recommended_swap.buy_item_id != "3146"
    # With replaceable non-core slot (3087/3153), proposes anti-AD defensive swap
    assert sa.recommended_swap is not None
    assert sa.recommended_swap.buy_item_id in ("6333", "3143", "3026")
    assert "卖【" in sa.recommended_swap.reason and "→换【" in sa.recommended_swap.reason

    # Verify clean fallback to elixir if all 6 slots are core-protected (e.g., 3049 armor shock core)
    sa_all_core = evaluate_full_build_swap(
        store,
        "516",
        ("3110", "3075", "3143", "6662", "2502", "6665"),
        3500.0,
        (),
        threat=threat,
        selected_augments=("3049",),
        profile="TANK",
    )
    assert sa_all_core.recommended_swap is None
    assert sa_all_core.prefer_elixir is True


def test_case_3_five_plus_boots_sells_boots_for_6th_item(tmp_path: Path) -> None:
    store = _make_swap_store(tmp_path)
    for hero_id, items, boots_id, prof in (
        ("222", ("3031", "3036", "6676", "3085", "3153", "3006"), "3006", "AD"),
        ("99", ("6655", "4645", "3089", "3135", "3157", "3020"), "3020", "AP"),
    ):
        dyn_recs = [
            DynamicItemRec(
                "6333" if prof == "AD" else "3165",
                "死亡之舞" if prof == "AD" else "莫雷洛秘典",
                3300 if prof == "AD" else 2850,
                True,
                0,
                92.0,
                0.54,
                5000,
                ("补第6大件",),
                (),
            )
        ]
        sa = evaluate_full_build_swap(
            store,
            hero_id,
            items,
            2800.0,
            dyn_recs,
            threat=_balanced_low_threat(),
            profile=prof,
        )
        assert sa.full_build_mode == "five_plus_boots"
        rep_ids = {iid for iid, _nm, _why in sa.replaceable_items}
        assert boots_id in rep_ids
        assert sa.recommended_swap is not None
        assert sa.recommended_swap.sell_item_id == boots_id
        assert "卖【" in sa.recommended_swap.reason and "→换【" in sa.recommended_swap.reason


def test_case_4_high_heal_enemy_zero_gw_swaps_to_anti_heal(tmp_path: Path) -> None:
    store = _make_swap_store(tmp_path)
    jinx_6 = ("3031", "6676", "3085", "3153", "6333", "3156")
    sa = evaluate_full_build_swap(
        store,
        "222",
        jinx_6,
        3000.0,
        (),
        threat=_high_heal_threat(),
        profile="AD",
    )
    assert sa.recommended_swap is not None
    assert sa.recommended_swap.gap_type == "anti_heal"
    assert sa.recommended_swap.buy_item_id in ("3033", "3165", "3075")
    assert "卖【" in sa.recommended_swap.reason and "→换【" in sa.recommended_swap.reason
    assert ("回复" in sa.recommended_swap.reason) or ("重伤" in sa.recommended_swap.reason)

    serialized = app_mod.HexHelperController._serialize_full_build_swap_analysis(sa)
    assert serialized["prefer_elixir"] is False
    assert serialized["recommended_swap"]["buy_item_id"] == sa.recommended_swap.buy_item_id
    assert any(g.startswith("anti_heal(") for g in serialized["urgent_counter_gaps"])


def test_case_5_stacked_tear_and_heartsteel_protection(tmp_path: Path) -> None:
    store = _make_swap_store(tmp_path)

    # 1. Stacked Seraph's (3040) + Heartsteel (3084)
    ryze_6 = ("3040", "3084", "3089", "4645", "3135", "3102")
    sa_ap = evaluate_full_build_swap(
        store,
        "13",
        ryze_6,
        3500.0,
        (),
        threat=_high_heal_threat(),
        profile="AP",
    )
    ap_prot_ids = {iid for iid, _nm, _why in sa_ap.protected_items}
    ap_prot_names = {nm for _iid, nm, _why in sa_ap.protected_items}
    ap_rep_ids = {iid for iid, _nm, _why in sa_ap.replaceable_items}
    assert "3084" in ap_prot_ids and "心之钢" in ap_prot_names
    assert ("3003" in ap_prot_ids or "3040" in ap_prot_ids) and "炽天使之拥" in ap_prot_names
    assert "3084" not in ap_rep_ids and "3003" not in ap_rep_ids and "3040" not in ap_rep_ids
    if sa_ap.recommended_swap is not None:
        assert sa_ap.recommended_swap.sell_item_id not in ("3084", "3003", "3040")

    # 2. Stacked Muramana (3042) + Heartsteel (3084)
    ad_6 = ("3042", "3084", "3031", "6676", "3085", "3153")
    sa_ad = evaluate_full_build_swap(
        store,
        "222",
        ad_6,
        3500.0,
        (),
        threat=_high_heal_threat(),
        profile="AD",
    )
    ad_prot_ids = {iid for iid, _nm, _why in sa_ad.protected_items}
    ad_prot_names = {nm for _iid, nm, _why in sa_ad.protected_items}
    ad_rep_ids = {iid for iid, _nm, _why in sa_ad.replaceable_items}
    assert "3084" in ad_prot_ids and "心之钢" in ad_prot_names
    assert ("3004" in ad_prot_ids or "3042" in ad_prot_ids) and "魔切" in ad_prot_names
    assert "3084" not in ad_rep_ids and "3004" not in ad_rep_ids and "3042" not in ad_rep_ids
    if sa_ad.recommended_swap is not None:
        assert sa_ad.recommended_swap.sell_item_id not in ("3084", "3004", "3042")


def test_case_6_balanced_six_items_elixir_only(tmp_path: Path) -> None:
    store = _make_swap_store(tmp_path)
    # Mixed defensive stats (>=25 armor and >=25 MR) + balanced low threat -> no urgent counter gap
    balanced_6 = ("3031", "6676", "3085", "3153", "6333", "3156")
    sa = evaluate_full_build_swap(
        store,
        "222",
        balanced_6,
        3500.0,
        (),
        threat=_balanced_low_threat(),
        profile="AD",
    )
    assert sa.prefer_elixir is True
    assert sa.recommended_swap is None

    plan = build_next_buy_plan(
        store,
        "222",
        balanced_6,
        3500.0,
        [],
        threat=_balanced_low_threat(),
        preferred_profile="AD",
    )
    assert plan is not None
    assert plan.is_full_build is True
    assert plan.target.item_id in ELIXIR_IDS


def test_case_7_edge_drawer_unclipped_swap_rendering_and_prefixes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qapp = QApplication.instance() or QApplication([])
    store = _make_swap_store(tmp_path)

    class _FakeScreen:
        def geometry(self) -> QRect:
            return QRect(0, 0, 1920, 1080)

        def devicePixelRatio(self) -> float:  # noqa: N802
            return 1.0

    fake_scr = _FakeScreen()
    monkeypatch.setattr(EdgeBuildDrawer, "_active_screen", lambda self: fake_scr)
    monkeypatch.setattr(QGuiApplication, "screenAt", staticmethod(lambda _pt: fake_scr))

    drawer = EdgeBuildDrawer(initial_size=[340, 640])
    drawer.set_expanded(True)
    drawer.show()

    voli_6 = ("3042", "2510", "3087", "4633", "3153", "3124")
    swap_reason = "卖【斯塔缇克电刃】→换【死亡之舞】：敌方3AD高爆发且我方0护甲"
    swap_buy_now = "可先卖【斯塔缇克电刃】→换【死亡之舞】：补抗爆发容错"
    swap_cand = FullBuildSwapCandidate(
        sell_item_id="3087",
        sell_item_name="斯塔缇克电刃",
        sell_refund=2100,
        buy_item_id="6333",
        buy_item_name="死亡之舞",
        buy_price=3300,
        net_gold_needed=1200,
        affordable_now=True,
        gap_type="anti_ad_burst",
        urgency="critical",
        reason=swap_reason,
    )
    sa_6 = FullBuildSwapAnalysis(
        is_full_build=True,
        full_build_mode="six_complete",
        recommended_swap=swap_cand,
        prefer_elixir=False,
        summary=swap_reason,
    )
    dd_rec = DynamicItemRec("6333", "死亡之舞", 3300, True, 1200, 98.0, 0.54, 4000, (swap_reason,), ())
    elx_rec = DynamicItemRec("2139", "巫术合剂", 500, True, 0, 85.0, None, 0, ("先磕巫术合剂",), ("合剂",))
    plan_6 = NextBuyPlan(
        target=elx_rec,
        effective_cost=500,
        affordable_now=True,
        gold_gap=0,
        buy_now_hint="先磕巫术合剂",
        remaining_build_path=(),
        backup=dd_rec,
        is_full_build=True,
        full_build_mode="six_complete",
        active_profile="HYBRID",
        swap_analysis=sa_6,
    )

    # 1. Coach swap advice at width=340 renders full unclipped sell->buy text
    drawer.refresh_match_view(store, "106", ["1996", "3058"], voli_6, 3000.0, _heavy_ad_threat(), [dd_rec], next_plan=plan_6)
    drawer.set_coach_advice(
        CoachAdvicePayload(
            request_id="req-swap-1",
            next_items=[
                CoachAdviceItem("6333", "死亡之舞", "必须换装", swap_reason),
            ],
            buy_now=swap_buy_now,
            build_path=[],
            tactical_summary="卖电刃换死亡之舞顶住刺客切入",
        ),
        allow_auto_expand=False,
    )
    qapp.processEvents()

    assert drawer._expanded_w == 340
    assert "卖【斯塔缇克电刃】→换【死亡之舞】" in drawer.next_reason_lbl.text()
    assert "…" not in drawer.next_reason_lbl.text()
    assert "卖【斯塔缇克电刃】→换【死亡之舞】" in drawer.buy_now_lbl.text()
    assert "…" not in drawer.buy_now_lbl.text()

    # 2. +200G gold drift with items unchanged MUST preserve sell/swap wording in buy_now_lbl
    drawer.refresh_match_view(store, "106", ["1996", "3058"], voli_6, 3200.0, _heavy_ad_threat(), [dd_rec], next_plan=plan_6)
    qapp.processEvents()
    assert "卖" in drawer.buy_now_lbl.text()
    assert "换" in drawer.buy_now_lbl.text()

    # 3. Local six_complete fallback with backup swap uses "局势可换：" (NEVER "卖鞋可换：")
    drawer.set_coach_advice(None)
    drawer.refresh_match_view(store, "106", ["1996", "3058"], voli_6, 3200.0, _heavy_ad_threat(), [dd_rec], next_plan=plan_6)
    qapp.processEvents()
    assert drawer.backup_item_lbl.text().startswith("局势可换：")
    assert not drawer.backup_item_lbl.text().startswith("卖鞋可换：")

    # 4. Local five_plus_boots fallback with backup swap uses "卖鞋可换："
    boots_5 = ("3031", "3036", "6676", "3085", "3153", "3006")
    boots_swap_reason = "卖【狂战士胫甲】→换【死亡之舞】：五件+二鞋资金充足"
    sa_boots = FullBuildSwapAnalysis(
        is_full_build=True,
        full_build_mode="five_plus_boots",
        recommended_swap=FullBuildSwapCandidate(
            sell_item_id="3006",
            sell_item_name="狂战士胫甲",
            sell_refund=770,
            buy_item_id="6333",
            buy_item_name="死亡之舞",
            buy_price=3300,
            net_gold_needed=2530,
            affordable_now=True,
            gap_type="boots_to_6th",
            urgency="medium",
            reason=boots_swap_reason,
        ),
        prefer_elixir=True,
        summary=boots_swap_reason,
    )
    dd_boots_bak = DynamicItemRec("6333", "死亡之舞", 3300, True, 2530, 95.0, 0.54, 4000, (boots_swap_reason,), ())
    plan_boots = NextBuyPlan(
        target=DynamicItemRec("2140", "愤怒合剂", 500, True, 0, 100.0, None, 0, ("5大件+狂战士胫甲满格",), ("合剂",)),
        effective_cost=500,
        affordable_now=True,
        gold_gap=0,
        buy_now_hint="先磕愤怒合剂",
        remaining_build_path=(),
        backup=dd_boots_bak,
        is_full_build=True,
        full_build_mode="five_plus_boots",
        active_profile="AD",
        swap_analysis=sa_boots,
    )
    drawer.refresh_match_view(store, "222", [], boots_5, 2800.0, _balanced_low_threat(), [dd_boots_bak], next_plan=plan_boots)
    qapp.processEvents()
    assert drawer.backup_item_lbl.text().startswith("卖鞋可换：")

    drawer.close()
