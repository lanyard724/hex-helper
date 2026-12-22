"""Tests for HexHelper v1.5.5 6-match live audit fixes (Tasks A through I)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

import hex_helper.app as app_mod
import hex_helper.bridge.agent_bridge as bridge_mod
from hex_helper.bridge.agent_bridge import AgentBridgeServer
from hex_helper.data.augment_combos import get_augment_combo_db
from hex_helper.data.provider import AugmentInfo, DatasetDescriptor, ItemStaticInfo
from hex_helper.data.special_builds import get_special_augment_db
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.augment_combo import evaluate_picker_combos
from hex_helper.scoring.matchup_optimizer import (
    OFFENSIVE_GW_ITEMS,
    DynamicItemRec,
    NextBuyPlan,
    _clean_committed_and_lock,
    _classify_items_profile,
    _evaluate_augment_synergies_from_entries,
    _evaluate_warmog_cod_state,
    _is_item_off_active_profile,
    compute_item_buy_now,
    infer_unified_hero_profile,
    optimize_next_items,
    reconcile_match_build_plan,
)
from hex_helper.config import NormalizedRect
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.detector import (
    AugmentPickerDetector,
    DetectedCard,
    stitch_same_row_colon_lines,
)
from hex_helper.vision.matcher import AugmentMatcher
from hex_helper.vision.ocr_winrt import OcrLine
from hex_helper.vision.worker import HexVisionWorker


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _make_v155_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "220013": ItemStaticInfo("220013", "魄罗佳肴", 0, (), {}, category="consumable"),
        "1001": ItemStaticInfo("1001", "鞋子", 300, ("Boots",), {"FlatMovementSpeedMod": 25.0}, category="other"),
        "1036": ItemStaticInfo("1036", "长剑", 350, ("Damage",), {"FlatPhysicalDamageMod": 10.0}, category="other"),
        "1037": ItemStaticInfo("1037", "十字镐", 875, ("Damage",), {"FlatPhysicalDamageMod": 25.0}, category="other"),
        "1042": ItemStaticInfo("1042", "短剑", 250, ("AttackSpeed",), {"PercentAttackSpeedMod": 0.10}, category="other"),
        "1043": ItemStaticInfo("1043", "反曲之弓", 700, ("AttackSpeed", "OnHit"), {"PercentAttackSpeedMod": 0.15}, components=("1042",), category="other"),
        "1052": ItemStaticInfo("1052", "增幅典籍", 400, ("SpellDamage",), {"FlatMagicDamageMod": 20.0}, category="other"),
        "1057": ItemStaticInfo("1057", "负极斗篷", 850, ("SpellBlock",), {"FlatSpellBlockMod": 45.0}, category="other"),
        "1053": ItemStaticInfo("1053", "吸血鬼节杖", 900, ("Damage", "LifeSteal"), {"FlatPhysicalDamageMod": 15.0}, category="other"),
        "3057": ItemStaticInfo("3057", "耀光", 900, ("OnHit", "AbilityHaste"), {}, category="other"),
        "3070": ItemStaticInfo("3070", "女神之泪", 400, ("Mana", "ManaRegen"), {"FlatMPPoolMod": 240.0}, category="other"),
        "3108": ItemStaticInfo("3108", "恶魔法典", 850, ("SpellDamage", "AbilityHaste"), {"FlatMagicDamageMod": 25.0}, category="other"),
        "3113": ItemStaticInfo("3113", "以太精魂", 850, ("SpellDamage",), {"FlatMagicDamageMod": 30.0}, components=("1052",), category="other"),
        "3145": ItemStaticInfo("3145", "海克斯科技发电机", 1100, ("SpellDamage",), {"FlatMagicDamageMod": 45.0}, category="other"),
        "3123": ItemStaticInfo("3123", "死刑宣告", 800, ("Damage",), {"FlatPhysicalDamageMod": 15.0}, components=("1036",), category="other", has_grievous=True),
        "3916": ItemStaticInfo("3916", "湮灭宝珠", 800, ("SpellDamage",), {"FlatMagicDamageMod": 25.0}, components=("1052",), category="other", has_grievous=True),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health", "HealthRegen"), {"FlatHPPoolMod": 900.0}, category="complete_equipment"),
        "2502": ItemStaticInfo("2502", "无终恨意", 2800, ("Health", "Armor", "AbilityHaste"), {"FlatHPPoolMod": 400.0, "FlatArmorMod": 50.0}, category="complete_equipment"),
        "2530": ItemStaticInfo("2530", "歌之权冠", 2250, ("Health", "Mana", "ManaRegen"), {"FlatMPPoolMod": 1000.0, "FlatHPPoolMod": 200.0}, category="complete_equipment"),
        "2526": ItemStaticInfo("2526", "耳语头环", 2250, ("Health", "Mana", "ManaRegen"), {"FlatMPPoolMod": 300.0, "FlatHPPoolMod": 200.0}, category="complete_equipment"),
        "6621": ItemStaticInfo("6621", "黎明核心", 2500, ("SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 45.0}, category="complete_equipment"),
        "4011": ItemStaticInfo("4011", "花晓之剑", 2500, ("Health", "SpellDamage", "OnHit"), {"FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 45.0}, category="complete_equipment"),
        "124011": ItemStaticInfo("124011", "花晓之剑", 2350, ("Health", "SpellDamage", "OnHit"), {"FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 45.0}, category="complete_equipment"),
        "3119": ItemStaticInfo("3119", "凛冬之临", 2400, ("Health", "Mana"), {"FlatMPPoolMod": 500.0, "FlatHPPoolMod": 550.0}, components=("3070",), category="complete_equipment"),
        "3121": ItemStaticInfo("3121", "末日寒冬", 2400, ("Health", "Mana"), {"FlatMPPoolMod": 1000.0, "FlatHPPoolMod": 550.0}, category="complete_equipment"),
        "3003": ItemStaticInfo("3003", "大天使之杖", 2900, ("SpellDamage", "Mana"), {"FlatMPPoolMod": 600.0, "FlatMagicDamageMod": 70.0}, components=("3070",), category="complete_equipment"),
        "3040": ItemStaticInfo("3040", "炽天使之拥", 2900, ("SpellDamage", "Mana"), {"FlatMPPoolMod": 1000.0, "FlatMagicDamageMod": 70.0}, category="complete_equipment"),
        "3004": ItemStaticInfo("3004", "魔宗", 2900, ("Damage", "Mana", "OnHit"), {"FlatMPPoolMod": 500.0, "FlatPhysicalDamageMod": 35.0}, components=("3070",), category="complete_equipment"),
        "3042": ItemStaticInfo("3042", "魔切", 2900, ("Damage", "Mana", "OnHit"), {"FlatMPPoolMod": 1000.0, "FlatPhysicalDamageMod": 35.0}, category="complete_equipment"),
        "3110": ItemStaticInfo("3110", "冰霜之心", 2500, ("Armor", "Mana"), {"FlatMPPoolMod": 400.0, "FlatArmorMod": 75.0}, category="complete_equipment"),
        "3075": ItemStaticInfo("3075", "荆棘之甲", 2450, ("Health", "Armor"), {"FlatHPPoolMod": 150.0, "FlatArmorMod": 75.0}, category="complete_equipment", has_grievous=True),
        "3068": ItemStaticInfo("3068", "日炎圣盾", 2700, ("Health", "Armor"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 50.0}, category="complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health", "HealthRegen"), {"FlatHPPoolMod": 1000.0}, category="complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock", "HealthRegen"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, category="complete_equipment"),
        "8010": ItemStaticInfo("8010", "放血者的诅咒", 2900, ("Health", "SpellDamage"), {"FlatHPPoolMod": 400.0, "FlatMagicDamageMod": 65.0}, category="complete_equipment"),
        "8020": ItemStaticInfo("8020", "深渊面具", 2650, ("Health", "SpellBlock"), {"FlatHPPoolMod": 350.0, "FlatSpellBlockMod": 45.0}, category="complete_equipment"),
        "4633": ItemStaticInfo("4633", "裂隙制造者", 3100, ("Health", "SpellDamage", "SpellVamp"), {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 70.0}, category="complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 95.0}, category="complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100.0, "FlatMPPoolMod": 600.0}, category="complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3500, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "3115": ItemStaticInfo("3115", "纳什之牙", 2900, ("AttackSpeed", "SpellDamage", "OnHit"), {"FlatMagicDamageMod": 80.0, "PercentAttackSpeedMod": 0.50}, components=("1043", "1052", "3108"), category="complete_equipment"),
        "3124": ItemStaticInfo("3124", "鬼索的狂暴之刃", 3000, ("Damage", "AttackSpeed", "SpellDamage", "OnHit"), {"FlatMagicDamageMod": 30.0, "FlatPhysicalDamageMod": 30.0, "PercentAttackSpeedMod": 0.25}, components=("1052", "1043", "1037"), category="complete_equipment"),
        "3153": ItemStaticInfo("3153", "破败王者之刃", 3200, ("Damage", "AttackSpeed", "LifeSteal", "OnHit"), {"FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.25}, components=("1053", "1043", "1037"), category="complete_equipment"),
        "3146": ItemStaticInfo("3146", "海克斯科技枪刃", 3000, ("Damage", "LifeSteal", "SpellDamage", "Active", "SpellVamp"), {"FlatMagicDamageMod": 80.0, "FlatPhysicalDamageMod": 40.0}, components=("1053", "3145", "1052"), category="complete_equipment"),
        "3087": ItemStaticInfo("3087", "斯塔缇克电刃", 3000, ("Damage", "AttackSpeed", "SpellDamage", "OnHit"), {"FlatMagicDamageMod": 45.0, "FlatPhysicalDamageMod": 45.0, "PercentAttackSpeedMod": 0.30}, category="complete_equipment"),
        "3508": ItemStaticInfo("3508", "夺萃之镰", 3050, ("Damage", "CriticalStrike", "ManaRegen", "OnHit"), {"FlatCritChanceMod": 0.25, "FlatPhysicalDamageMod": 50.0}, components=("3057",), category="complete_equipment"),
        "3078": ItemStaticInfo("3078", "三相之力", 3333, ("Health", "Damage", "AttackSpeed", "OnHit"), {"FlatHPPoolMod": 333.0, "FlatPhysicalDamageMod": 36.0, "PercentAttackSpeedMod": 0.30}, components=("3057",), category="complete_equipment"),
        "3100": ItemStaticInfo("3100", "巫妖之祸", 2900, ("SpellDamage", "OnHit"), {"FlatMagicDamageMod": 100.0}, components=("3057", "3113", "1052"), category="complete_equipment"),
        "2510": ItemStaticInfo("2510", "黄昏与黎明", 3100, ("Health", "AttackSpeed", "SpellDamage", "OnHit"), {"FlatHPPoolMod": 300.0, "FlatMagicDamageMod": 60.0, "PercentAttackSpeedMod": 0.20}, components=("3057",), category="complete_equipment"),
        "6662": ItemStaticInfo("6662", "冰脉护手", 2900, ("Health", "Armor", "OnHit"), {"FlatHPPoolMod": 300.0, "FlatArmorMod": 50.0}, components=("3057",), category="complete_equipment"),
        "3091": ItemStaticInfo("3091", "智慧末刃", 2800, ("AttackSpeed", "SpellBlock", "OnHit"), {"PercentAttackSpeedMod": 0.50, "FlatSpellBlockMod": 45.0}, components=("1043", "1057", "1043"), category="complete_equipment"),
        "6672": ItemStaticInfo("6672", "海妖杀手", 3000, ("Damage", "AttackSpeed", "OnHit"), {"FlatPhysicalDamageMod": 45.0, "PercentAttackSpeedMod": 0.40}, category="complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("Health", "SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 25.0, "FlatHPPoolMod": 200.0}, category="complete_equipment"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3000, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatCritChanceMod": 0.25, "FlatPhysicalDamageMod": 35.0}, components=("3123",), category="complete_equipment", has_grievous=True),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3000, ("Health", "Damage"), {"FlatHPPoolMod": 450.0, "FlatPhysicalDamageMod": 45.0}, components=("3123",), category="complete_equipment", has_grievous=True),
        "3165": ItemStaticInfo("3165", "莫雷洛秘典", 2850, ("Health", "SpellDamage"), {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 75.0}, components=("3916",), category="complete_equipment", has_grievous=True),
        "2138": ItemStaticInfo("2138", "钢铁合剂", 500, ("Health", "Consumable"), {}, category="other"),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable", "SpellDamage"), {}, category="other"),
        "2140": ItemStaticInfo("2140", "愤怒合剂", 500, ("Consumable", "Damage"), {}, category="other"),
    }
    static.champions_by_id = {
        "44": "塔里克",
        "106": "沃利贝尔",
        "350": "悠米",
        "17": "提莫",
        "99": "拉克丝",
        "516": "奥恩",
    }
    static.champion_aliases = {
        "44": "Taric",
        "106": "Volibear",
        "350": "Yuumi",
        "17": "Teemo",
        "99": "Lux",
        "516": "Ornn",
    }
    static.augment_map = {
        "1071": AugmentInfo("1071", "更万用的瞄准镜", "gold", ""),
        "1051": AugmentInfo("1051", "点亮他们！", "silver", ""),
        "1004": AugmentInfo("1004", "回归基本功", "prismatic", ""),
        "3118": AugmentInfo("3118", "奥术公理", "gold", ""),
        "1011": AugmentInfo("1011", "你摸不到", "prismatic", ""),
        "1112": AugmentInfo("1112", "终极不可阻挡", "silver", ""),
        "1088": AugmentInfo("1088", "终极刷新", "prismatic", ""),
        "3086": AugmentInfo("3086", "小蜜蜂！！！", "gold", ""),
        "1029": AugmentInfo("1029", "虚幻武器", "gold", ""),
        "1996": AugmentInfo("1996", "升级：耀光", "gold", ""),
        "1138": AugmentInfo("1138", "渴血", "silver", ""),
        "3058": AugmentInfo("3058", "嗡嗡怪兽", "gold", ""),
        "1054": AugmentInfo("1054", "物法皆修", "prismatic", ""),
        "3049": AugmentInfo("3049", "装甲冲击", "gold", ""),
        "3059": AugmentInfo("3059", "没法力，没问题", "silver", ""),
        "1015": AugmentInfo("1015", "死亡之环", "prismatic", ""),
        "9001": AugmentInfo("9001", "普通符文甲", "gold", ""),
        "9002": AugmentInfo("9002", "普通符文乙", "gold", ""),
    }

    ds_dir = tmp_path / "ds_v155"
    _write_json(
        ds_dir / "augments.json",
        {aid: {"name": info.name, "rarity": info.rarity} for aid, info in static.augment_map.items()},
    )
    _write_json(
        ds_dir / "heroes.json",
        {
            "44": {"name": "塔里克", "title": "瓦洛兰之盾", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.03, "rank": 10},
            "106": {"name": "沃利贝尔", "title": "不灭狂雷", "games": 80000, "wins": 41440, "win_rate": 0.518, "pick_rate": 0.05, "rank": 12},
            "350": {"name": "悠米", "title": "魔法猫咪", "games": 50000, "wins": 25000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 20},
            "17": {"name": "提莫", "title": "迅捷斥候", "games": 60000, "wins": 30600, "win_rate": 0.51, "pick_rate": 0.04, "rank": 18},
            "99": {"name": "拉克丝", "title": "光辉女郎", "games": 90000, "wins": 46800, "win_rate": 0.52, "pick_rate": 0.07, "rank": 8},
            "516": {"name": "奥恩", "title": "山隐之焰", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.04, "rank": 15},
        },
    )
    _write_json(
        ds_dir / "hero_augments.json",
        {
            "44": {},
            "106": {},
            "350": {
                "1004": {"games": 2000, "wins": 1000, "win_rate": 0.50, "low_sample": False},
                "3118": {"games": 2000, "wins": 1020, "win_rate": 0.51, "low_sample": False},
                "1011": {"games": 1800, "wins": 900, "win_rate": 0.50, "low_sample": False},
                "1112": {"games": 1800, "wins": 900, "win_rate": 0.50, "low_sample": False},
                "1088": {"games": 1800, "wins": 918, "win_rate": 0.51, "low_sample": False},
                "3086": {"games": 3000, "wins": 1560, "win_rate": 0.52, "low_sample": False},
                "1029": {"games": 3000, "wins": 1590, "win_rate": 0.53, "low_sample": False},
            },
            "17": {},
            "99": {},
            "516": {},
        },
    )
    _write_json(
        ds_dir / "core_builds.json",
        {
            "44": [{"items": ["3084", "3119", "2502"], "ordered": True, "games": 10000, "wins": 5400, "win": 0.54, "pick": 0.30}],
            "106": [
                {"items": ["3084", "3110", "3065"], "ordered": True, "games": 12000, "wins": 6360, "win": 0.53, "pick": 0.25},
                {"items": ["3087", "2510", "4633"], "ordered": True, "games": 10000, "wins": 5300, "win": 0.53, "pick": 0.20},
            ],
            "350": [{"items": ["6617", "2526", "6621"], "ordered": True, "games": 10000, "wins": 5400, "win": 0.54, "pick": 0.30}],
            "17": [{"items": ["3115", "6655", "3165"], "ordered": True, "games": 10000, "wins": 5300, "win": 0.53, "pick": 0.25}],
            "99": [{"items": ["6655", "4645", "3089"], "ordered": True, "games": 15000, "wins": 8100, "win": 0.54, "pick": 0.35}],
            "516": [{"items": ["3083", "3065", "3075"], "ordered": True, "games": 10000, "wins": 5400, "win": 0.54, "pick": 0.30}],
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "44": {
                "3084": {"games": 8000, "wins": 4320, "win_rate": 0.54},
                "3119": {"games": 6000, "wins": 3240, "win_rate": 0.54},
                "2502": {"games": 5500, "wins": 2970, "win_rate": 0.54},
                "3110": {"games": 5000, "wins": 2650, "win_rate": 0.53},
            },
            "106": {
                "3084": {"games": 9000, "wins": 4770, "win_rate": 0.53},
                "3110": {"games": 8000, "wins": 4240, "win_rate": 0.53},
                "3065": {"games": 7500, "wins": 3975, "win_rate": 0.53},
                "3115": {"games": 6000, "wins": 3235, "win_rate": 0.5392},
                "3153": {"games": 5000, "wins": 2650, "win_rate": 0.53},
                "3124": {"games": 4500, "wins": 2385, "win_rate": 0.53},
                "3146": {"games": 3700, "wins": 1965, "win_rate": 0.5312},
                "3087": {"games": 7000, "wins": 3750, "win_rate": 0.5358},
                "3508": {"games": 1200, "wins": 624, "win_rate": 0.52},
            },
            "350": {
                "6617": {"games": 6000, "wins": 3240, "win_rate": 0.54},
                "3083": {"games": 1200, "wins": 612, "win_rate": 0.51},
                "3065": {"games": 1000, "wins": 510, "win_rate": 0.51},
                "8010": {"games": 900, "wins": 468, "win_rate": 0.52},
                "4645": {"games": 800, "wins": 424, "win_rate": 0.53},
                "3135": {"games": 600, "wins": 318, "win_rate": 0.53},
                "3115": {"games": 1500, "wins": 810, "win_rate": 0.54},
                "3100": {"games": 1400, "wins": 742, "win_rate": 0.53},
            },
            "17": {
                "3115": {"games": 9000, "wins": 4770, "win_rate": 0.53},
                "3165": {"games": 6500, "wins": 3445, "win_rate": 0.53},
                "3033": {"games": 5500, "wins": 2915, "win_rate": 0.53},
                "6609": {"games": 4500, "wins": 2340, "win_rate": 0.52},
                "3123": {"games": 2000, "wins": 1040, "win_rate": 0.52},
                "3916": {"games": 2000, "wins": 1040, "win_rate": 0.52},
                "3153": {"games": 4000, "wins": 2080, "win_rate": 0.52},
            },
            "99": {
                "6655": {"games": 9000, "wins": 4860, "win_rate": 0.54},
                "4645": {"games": 8000, "wins": 4320, "win_rate": 0.54},
                "3089": {"games": 7500, "wins": 4050, "win_rate": 0.54},
                "3165": {"games": 4000, "wins": 2120, "win_rate": 0.53},
            },
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False), ds_dir)
    return store


def test_task_a_trimmed_fallback_stitch_and_worker_warning(caplog: pytest.LogCaptureFixture) -> None:
    aug_1071 = AugmentInfo("1071", "更万用的瞄准镜", "gold", "")
    matcher = AugmentMatcher(
        [
            aug_1071,
            AugmentInfo("1004", "回归基本功", "prismatic", ""),
            AugmentInfo("3086", "小蜜蜂！！！", "gold", ""),
        ]
    )

    # 1. Tight non-colon same-row stitch merges "更万用" + "的瞄准镜" -> "更万用的瞄准镜" (1071)
    frag_lines = [
        OcrLine("更万用", x=100.0, y=200.0, w=72.0, h=24.0, pass_id=1),
        OcrLine("的瞄准镜", x=178.0, y=201.0, w=96.0, h=24.0, pass_id=1),
    ]
    stitched = stitch_same_row_colon_lines(frag_lines, max_slot_width=240.0, matcher=matcher)
    stitched_texts = [ln.text for ln in stitched]
    assert "更万用的瞄准镜" in stitched_texts
    stitched_hit = matcher.match_line("更万用的瞄准镜")
    assert stitched_hit is not None and stitched_hit.augment.augment_id == "1071"

    # 2. _recover_slot_trimmed_fallback runs cleanly with multi-fragment OCR lines without NameError
    class _TrimmedFragmentOcr:
        def recognize_lines(
            self,
            crop: np.ndarray,
            dual_pass: bool = True,
            force_dual_pass: bool = False,
            skip_clahe: bool = False,
        ) -> list[OcrLine]:
            assert skip_clahe is True
            # Return multi-fragment split lines strictly inside slot 1 trimmed coordinates
            return [
                OcrLine("更万用", x=40.0, y=28.0, w=68.0, h=24.0, pass_id=1),
                OcrLine("的瞄准镜", x=112.0, y=28.0, w=92.0, h=24.0, pass_id=1),
            ]

    det = AugmentPickerDetector(
        _TrimmedFragmentOcr(),  # type: ignore[arg-type]
        matcher,
        NormalizedRect(0.14, 0.24, 0.72, 0.48),
        NormalizedRect(0.14, 0.31, 0.72, 0.14),
    )
    assert det._SLOT_SLICE_RATIOS_3[0][1] > 0.34
    assert det._SLOT_SLICE_RATIOS_3[1][0] < 0.34 and det._SLOT_SLICE_RATIOS_3[1][1] > 0.66
    assert det._SLOT_SLICE_RATIOS_3[2][0] < 0.66

    slot_crop = np.full((140, 420, 3), 24, dtype=np.uint8)
    card_crop = np.full((600, 1400, 3), 24, dtype=np.uint8)
    fb_card, fb_meta, _ms, fb_lines = det._recover_slot_trimmed_fallback(
        slot_crop,
        missing_slot=1,
        sx_start=440,
        sy_start=0,
        title_w=1380,
        title_h=150,
        band_w=1380,
        band_origin_x=270,
        band_origin_y=335,
        card_crop=card_crop,
        tl=270,
        cl=270,
        tt=335,
        ct=260,
        fh=1080,
        exclude_rects=(),
        existing_matches={},
        total_slots=3,
    )
    assert fb_card is not None
    assert fb_card.augment.augment_id == "1071"
    assert fb_meta is not None and fb_meta["recovered"] is True
    assert fb_lines >= 3

    # 3. worker.py logs code-defect NameError at WARNING level (and throttles repeats)
    clock_vals = iter([100.0, 101.0])
    worker = HexVisionWorker(
        capturer=SimpleNamespace(backend="dxgi", consecutive_black_frames=0),
        ocr_engine=SimpleNamespace(),
        clock_fn=lambda: next(clock_vals, 101.0),
    )
    with caplog.at_level(logging.WARNING, logger="hex_helper.vision.worker"):
        worker._log_loop_exception("tick", NameError("name 'sx_end' is not defined"))
        worker._log_loop_exception("tick", NameError("name 'sx_end' is not defined"))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "sx_end" in warnings[0].getMessage()


def test_task_b_taric_tank_support_profile_and_3059_override(tmp_path: Path) -> None:
    store = _make_v155_store(tmp_path)
    taric_items = ("3084", "2502", "2530", "6621", "124011")

    cls_prof = _classify_items_profile(store, taric_items)
    uni_prof = infer_unified_hero_profile("44", store, my_items=taric_items)
    assert cls_prof in ("TANK", "SUPPORT") and cls_prof != "AP"
    assert uni_prof in ("TANK", "SUPPORT") and uni_prof != "AP"

    # 3059 没法力，没问题 on TANK unbinds forced 3003/3119 while keeping TANK profile intact
    sp_tank = get_special_augment_db().resolve_for_hero(store, "3059", "44", profile="TANK")
    assert sp_tank is not None
    assert sp_tank.force_items == ()
    assert sp_tank.shifts_profile == ""

    enemies = [PlayerLiveInfo("e1", "金克丝", "Jinx", "CHAOS", False, 11, 3, 2, 4, ("3031",))]
    _, recs = optimize_next_items(
        store,
        "44",
        ("3084", "2502"),
        3000.0,
        ["3059"],
        [],
        enemies,
        limit=4,
        preferred_profile="TANK",
    )
    rec_ids = [r.item_id for r in recs]
    assert "3003" not in rec_ids
    assert infer_unified_hero_profile("44", store, my_items=("3084", "2502"), selected_augments=("3059",), preferred_profile="TANK") == "TANK"


def test_task_c_bridge_ttl_and_invalidation_epoch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_now = [1000.0]
    monkeypatch.setattr(bridge_mod.time, "monotonic", lambda: fake_now[0])
    bridge = AgentBridgeServer(tmp_path / "bridge", port=0)
    assert bridge.is_coach_online() is False

    bridge.touch_heartbeat()
    fake_now[0] = 1045.0  # 45s < 90.0s TTL
    assert bridge.is_coach_online() is True

    fake_now[0] = 1095.0  # 95s > 90.0s TTL
    assert bridge.is_coach_online() is False

    # Monotonic invalidation rejects pre-invalidation replies without leaving a dangling sentinel lockout
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: fake_now[0])
    app = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    app._coach_invalidation_mono = 0.0
    app._coach_request_dispatched_mono = {"req-pre": 1090.0}
    app._latest_request_id = "req-pre"

    fake_now[0] = 1095.0
    app._mark_coach_invalidated()
    assert app._latest_request_id == ""
    assert app._is_stale_coach_reply("req-pre") is True

    # Simulate offline skip via real trigger_coach_request (bridge offline -> _latest_request_id stays "",
    # no dangling sentinel written), then verify a valid post-invalidation reply is accepted.
    store = _make_v155_store(tmp_path)
    app.store = store
    app.cfg = SimpleNamespace(
        coach_mode="antigravity",
        bridge_enabled=True,
        smart_picker_ai_gate=False,
        auto_trigger_coach=True,
    )
    app._commercial = False
    app._devlab_active = False
    app._cloud_ai_cutoff = False
    app._last_live = None
    app._last_next_plan = None
    app._last_dyn_recs = []
    app._last_threat = None
    app._last_combo_verdict = None
    app._last_combo_plan = None
    app._lobby_scout = None
    app._overlays_hidden_by_user = True
    app._latest_advice = None
    app.ai_calls_this_match = 0
    app.bridge = bridge
    app.gemini_coach = None
    app.sm = SimpleNamespace(
        state=app_mod.GameState.IN_GAME,
        selected_augments=["1029"],
        active_cards=(),
        locked_next_item="",
        committed_plan=[],
        allow_plan_overhaul=False,
        plan_overhaul_reason="",
        manual_profile_override="",
    )
    app.edge_drawer = SimpleNamespace(set_coach_pending=lambda *_a, **_kw: None)
    app.lookup_window = SimpleNamespace()
    app._active_hero_id = lambda: "350"
    app._current_my_stats = lambda: {}
    app._current_game_time_s = lambda: 120.0
    app._current_data_band_mode = lambda: "all"
    app._current_team_profiles = lambda band_mode="all": ([], [])
    app._is_direct_gemini_active = lambda: False
    app._is_any_coach_online = lambda: False
    app._cancel_death_coach_defer = lambda *_a: None
    app._cancel_augment_remove_coach_defer = lambda *_a: None
    app._cancel_inflight_picker_coach = lambda *_a: None
    app._cancel_game_start_coach_defer = lambda *_a: None
    app._set_combo_overlay_plan = lambda *_a: None
    app._render_augment_badges = lambda *_a: None

    fake_now[0] = 1096.0
    app.trigger_coach_request("augment_selected")
    assert app._latest_request_id == ""  # offline skip must NOT write a dangling sentinel

    app._coach_request_dispatched_mono["req-post"] = 1096.0
    assert app._is_stale_coach_reply("req-post") is False
    # Superseding with a newer request only rejects older mismatched IDs
    app._latest_request_id = "req-newer"
    assert app._is_stale_coach_reply("req-newer") is False
    assert app._is_stale_coach_reply("req-post") is True


def test_task_d_6_slot_buy_now_and_discounted_top_items_payload(tmp_path: Path) -> None:
    store = _make_v155_store(tmp_path)
    full_6 = ("3115", "3070", "3153", "3100", "3124", "1057")

    # 6/6 slots occupied + insufficient gold must NEVER suggest unbuyable new leaf components
    eff_cost, aff_now, gap, hint = compute_item_buy_now(store, "3091", full_6, 996.0)
    assert aff_now is False
    assert eff_cost == 1950
    assert gap == 954
    assert "反曲之弓" not in hint
    assert "短剑" not in hint
    assert "满" in hint

    # 6/6 slots occupied, but holding 1042 allows in-place upgrade to 1043 (0 net new slots)
    full_6_with_dagger = ("3115", "3070", "3153", "3100", "3087", "1042")
    _, aff_upg, _, hint_upg = compute_item_buy_now(store, "3124", full_6_with_dagger, 900.0)
    assert aff_upg is False
    assert "反曲之弓" in hint_upg

    # App _build_local_engine_top_items_payload populates discounted effective_cost on ALL items
    # and populates buy_now_hint for locked item even at idx > 0
    _qapp = QApplication.instance() or QApplication([])
    app = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    app.store = store
    app.sm = SimpleNamespace(locked_next_item="3100", committed_plan=["3115", "3100", "3089"])
    rec_3115 = DynamicItemRec("3115", "纳什之牙", 2900, False, 1700, 92.0, 0.54, 5000, ("高攻速",), ())
    rec_3100 = DynamicItemRec("3100", "巫妖之祸", 2900, False, 1000, 90.0, 0.53, 4000, ("咒刃",), ())
    rec_3089 = DynamicItemRec("3089", "灭世者的死亡之帽", 3500, False, 2450, 88.0, 0.54, 3000, ("高法强",), ())
    app._last_dyn_recs = [rec_3115, rec_3100, rec_3089]
    app._last_next_plan = NextBuyPlan(
        target=rec_3115,
        effective_cost=2050,
        affordable_now=False,
        gold_gap=1400,
        buy_now_hint="先买：反曲之弓(700G)",
        remaining_build_path=("纳什之牙", "巫妖之祸"),
        is_full_build=False,
    )
    my_bag = ("1052", "3113")  # 400 + 850 = 1250G credit toward 3100 (and 400G toward 3115)
    payload = app._build_local_engine_top_items_payload(my_bag, 650.0, "AP")
    assert len(payload) == 3
    assert payload[0]["effective_cost"] == 2500  # 2900 - 400 live credit (not stale cached plan.effective_cost=2050)
    assert payload[1]["item_id"] == "3100"
    assert payload[1]["effective_cost"] == 1650  # 2900 - 400 - 850
    assert payload[1]["buy_now_hint"] != ""
    assert payload[2]["effective_cost"] == 3500
    assert payload[2]["buy_now_hint"] == ""


def test_task_e_1004_ult_conflict_3086_1029_synergy_and_hybrid_yuumi_purge(tmp_path: Path) -> None:
    store = _make_v155_store(tmp_path)

    # 1. Bidirectional conflict between 1004 回归基本功 and ULT_CYCLE augments
    ult_offered = [
        (0, store.get_augment("3118")),
        (1, store.get_augment("1011")),
        (2, store.get_augment("1112")),
        (3, store.get_augment("1088")),
    ]
    v_has_1004 = evaluate_picker_combos(
        store, "350", selected_augments=("1004",), my_items=(), offered=ult_offered
    )
    for card_adv in v_has_1004.cards:
        assert card_adv.verdict == "conflict"
        assert card_adv.combo_delta <= -20.0

    for ult_id in ("3118", "1011", "1112", "1088"):
        v_has_ult = evaluate_picker_combos(
            store, "350", selected_augments=(ult_id,), my_items=(), offered=[(0, store.get_augment("1004"))]
        )
        assert v_has_ult.cards[0].verdict == "conflict"
        assert v_has_ult.cards[0].combo_delta <= -20.0

    # 2. 3086 小蜜蜂！！！ <-> 1029 虚幻武器 positive synergy and AUTO_ONHIT not in anti_axes
    cdb = get_augment_combo_db()
    bee_rules = [r for r in cdb.combos_for_augment("3086") if r.required_anchor == "3086"]
    assert bee_rules
    assert "AUTO_ONHIT" not in bee_rules[0].anti_axes

    v_bee_to_ew = evaluate_picker_combos(
        store, "350", selected_augments=("3086",), my_items=(), offered=[(0, store.get_augment("1029"))]
    )
    assert v_bee_to_ew.cards[0].verdict == "synergy"
    assert v_bee_to_ew.cards[0].combo_delta > 0.0

    v_ew_to_bee = evaluate_picker_combos(
        store, "350", selected_augments=("1029",), my_items=(), offered=[(0, store.get_augment("3086"))]
    )
    assert v_ew_to_bee.cards[0].verdict == "synergy"
    assert v_ew_to_bee.cards[0].combo_delta > 0.0

    # 3. HYBRID Yuumi purges stale 6617 月石再生器 lock
    hybrid_items = ("3115", "3153", "3100", "3124")
    cur_lock, clean_comm, purged, purge_reason = _clean_committed_and_lock(
        store,
        hybrid_items,
        ["6617", "6672"],
        "6617",
        ["6672", "3091"],
        hero_id="350",
        active_profile="HYBRID",
        selected_augments=("3086", "1029"),
    )
    assert cur_lock == ""
    assert purged is True
    assert purge_reason == "hybrid_support_cleanup"
    assert "6617" not in clean_comm

    new_lock, new_plan = reconcile_match_build_plan(
        store,
        hybrid_items,
        ["6617", "6672"],
        "6617",
        ["6672", "3091"],
        allow_overhaul=False,
        hero_id="350",
        selected_augments=("3086", "1029"),
        active_profile="HYBRID",
    )
    assert new_lock == "6672"
    assert "6617" not in new_plan


def test_task_f_1996_sheen_isolation_tank_filter_and_gw_dedup(tmp_path: Path) -> None:
    store = _make_v155_store(tmp_path)

    # 1. 1996 升级：耀光 grants ZERO augment synergy / tag boost to non-Sheen 3115, 3124, 3153
    sp_1996 = get_special_augment_db().resolve_for_hero(store, "1996", "106")
    assert sp_1996 is not None
    for non_sheen_id in ("3115", "3124", "3153"):
        syn_bonus, syn_labels = _evaluate_augment_synergies_from_entries(
            [sp_1996], store.get_item_info(non_sheen_id), owned_complete_count=1
        )
        assert syn_bonus == 0.0
        assert syn_labels == []
    sheen_bonus, sheen_labels = _evaluate_augment_synergies_from_entries(
        [sp_1996], store.get_item_info("3078"), owned_complete_count=1
    )
    assert sheen_bonus > 0.0 and sheen_labels

    # 2. TANK filter rejects 3087 & 3508 while preserving Yuumi Circle-of-Death stage-3 exempt_ids
    assert _is_item_off_active_profile(store, "3087", "TANK") is True
    assert _is_item_off_active_profile(store, "3508", "TANK") is True
    enemies_norm = [PlayerLiveInfo("e1", "金克丝", "Jinx", "CHAOS", False, 11, 3, 2, 4, ("3031",))]
    _, tank_recs = optimize_next_items(
        store, "106", ("3084", "2502"), 3200.0, [], [], enemies_norm, limit=8, preferred_profile="TANK"
    )
    tank_ids = {r.item_id for r in tank_recs}
    assert "3087" not in tank_ids
    assert "3508" not in tank_ids

    # Stage-3 Yuumi (3083 + 3065 + 3084 >= 2000 bonus HP, without 8010 so 3135 isn't void_pen-excluded)
    cod_state = _evaluate_warmog_cod_state(
        store,
        "350",
        "TANK",
        "TANK",
        ("3083", "3065", "3084"),
        ["1015"],
        [],
    )
    assert cod_state.active is True and cod_state.stage == 3
    assert "4645" in cod_state.exempt_ids and "3135" in cod_state.exempt_ids

    _, yuumi_stage3 = optimize_next_items(
        store,
        "350",
        ("3083", "3065", "3084"),
        3400.0,
        ["1015"],
        [],
        enemies_norm,
        limit=10,
        preferred_profile="TANK",
    )
    yuumi_s3_ids = {r.item_id for r in yuumi_stage3}
    assert "4645" in yuumi_s3_ids
    assert "3135" in yuumi_s3_ids

    # 3. Cross-profile offensive GW dedup (3033/6609/3123 vs 3165/3916)
    enemies_heal = [PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 11, 2, 1, 10, ("6617", "3065"))]
    _, teemo_no_gw = optimize_next_items(
        store, "17", ("3115",), 3200.0, [], [], enemies_heal, limit=6, preferred_profile="HYBRID"
    )
    assert sum(1 for r in teemo_no_gw if r.item_id in OFFENSIVE_GW_ITEMS) <= 1

    for phys_gw in ("3033", "6609", "3123"):
        _, recs_phys_owned = optimize_next_items(
            store, "17", ("3115", phys_gw), 3200.0, [], [], enemies_heal, limit=6, preferred_profile="HYBRID"
        )
        ids_phys = {r.item_id for r in recs_phys_owned}
        assert "3165" not in ids_phys and "3916" not in ids_phys

    for mag_gw in ("3165", "3916"):
        _, recs_mag_owned = optimize_next_items(
            store, "17", ("3115", mag_gw), 3200.0, [], [], enemies_heal, limit=6, preferred_profile="HYBRID"
        )
        ids_mag = {r.item_id for r in recs_mag_owned}
        assert not (ids_mag & {"3033", "6609", "3123"})


def test_task_g_smart_picker_gate_negative_and_fork_guards(tmp_path: Path) -> None:
    _qapp = QApplication.instance() or QApplication([])
    store = _make_v155_store(tmp_path)
    app = app_mod.HexHelperController.__new__(app_mod.HexHelperController)
    app.cfg = SimpleNamespace(smart_picker_ai_gate=True)
    app.store = store
    app.sm = SimpleNamespace(
        hero_id="350",
        selected_augments=(),
        active_cards=(),
        manual_profile_override="",
    )
    app._active_hero_id = lambda: app.sm.hero_id
    app._last_smart_gate_eval = {}
    app._last_live = None
    app._last_combo_verdict = None
    app._last_picker_expected_slots = 0
    app._last_picker_partial_open = False
    app._current_data_band_mode = lambda: "all"
    app._current_my_stats = lambda: {}
    app._current_game_time_s = lambda: 60.0
    app.SMART_PICKER_GATE_DECISIVE_DELTA = 0.025
    app.SMART_PICKER_GATE_DELTA_GAP = 0.015

    c_bee = DetectedCard(0, store.get_augment("3086"), 0.99, (0, 0, 10, 10), "gold")
    c_9001 = DetectedCard(1, store.get_augment("9001"), 0.99, (20, 0, 30, 10), "gold")
    c_ax = DetectedCard(0, store.get_augment("3118"), 0.99, (0, 0, 10, 10), "gold")
    c_3049 = DetectedCard(1, store.get_augment("3049"), 0.99, (20, 0, 30, 10), "gold")
    c_9002 = DetectedCard(2, store.get_augment("9002"), 0.99, (40, 0, 50, 10), "gold")

    # 1. Negative delta top1 (3086 delta=-0.0311, even with is_below_rarity_par=False) -> NEVER skip
    scored_neg1 = [
        (c_bee, SimpleNamespace(name="小蜜蜂！！！", games=500, delta=-0.0311, is_below_rarity_par=False, percentile=0.82, tier="B")),
        (c_9001, SimpleNamespace(name="普通符文甲", games=500, delta=-0.0472, is_below_rarity_par=True, percentile=0.40, tier="C")),
    ]
    assert app._should_skip_picker_ai_call([c_bee, c_9001], scored_cards=scored_neg1) == (False, "")
    assert app._last_smart_gate_eval["reason"] == "top1_negative_delta"

    # 2. Negative delta top1 (-0.0262) -> NEVER skip
    scored_neg2 = [
        (c_ax, SimpleNamespace(name="奥术公理", games=500, delta=-0.0262, is_below_rarity_par=False, percentile=0.80, tier="B")),
        (c_9001, SimpleNamespace(name="普通符文甲", games=500, delta=-0.0450, is_below_rarity_par=True, percentile=0.45, tier="C")),
    ]
    assert app._should_skip_picker_ai_call([c_ax, c_9001], scored_cards=scored_neg2) == (False, "")
    assert app._last_smart_gate_eval["reason"] == "top1_negative_delta"

    # 3. Transformative fork (Lux AP offered non-S top1 vs 3049 shifts_profile=TANK) -> NEVER skip
    app.sm.hero_id = "99"
    scored_fork = [
        (c_9001, SimpleNamespace(name="普通符文甲", games=500, delta=0.0260, is_below_rarity_par=False, percentile=0.90, tier="A")),
        (c_3049, SimpleNamespace(name="装甲冲击", games=500, delta=0.0050, is_below_rarity_par=False, percentile=0.70, tier="B")),
    ]
    assert app._should_skip_picker_ai_call([c_9001, c_3049], scored_cards=scored_fork) == (False, "")
    assert app._last_smart_gate_eval["reason"] == "transformative_fork"

    # 4. Positive-delta non-fork decisive winner (delta=+0.0498, gap=+0.0675) -> skip allowed
    scored_win = [
        (c_9001, SimpleNamespace(name="普通符文甲", games=500, delta=0.0498, is_below_rarity_par=False, percentile=0.98, tier="S")),
        (c_9002, SimpleNamespace(name="普通符文乙", games=500, delta=-0.0177, is_below_rarity_par=True, percentile=0.35, tier="C")),
    ]
    skip_ok, detail = app._should_skip_picker_ai_call([c_9001, c_9002], scored_cards=scored_win)
    assert skip_ok is True
    assert "+4.98%" in detail
    assert app._last_smart_gate_eval["reason"] == "decisive_local_winner"


def test_task_h_confusable_match_and_top_badge_near_miss_suppression() -> None:
    matcher = AugmentMatcher(
        [
            AugmentInfo("1051", "点亮他们！", "silver", ""),
            AugmentInfo("3058", "嗡嗡怪兽", "gold", ""),
            AugmentInfo("3081", "命运之武器", "gold", ""),
            AugmentInfo("1390", "魔法飞弹", "gold", ""),
            AugmentInfo("1118", "会心治疗", "silver", ""),
        ]
    )
    res_conf = matcher.match_line("占亮他们！")
    assert res_conf is not None
    assert res_conf.augment.augment_id == "1051"
    assert res_conf.score >= 0.85
    assert res_conf.margin >= 0.25

    # Ensure both badge phrases genuinely trigger matcher is_near_miss before detector filtering
    assert matcher.match_line_with_diagnostics("治疗增幅")[1]["is_near_miss"] is True
    assert matcher.match_line_with_diagnostics("魔法克星")[1]["is_near_miss"] is True

    card_roi = NormalizedRect(0.14, 0.24, 0.72, 0.48)
    title_roi = NormalizedRect(0.14, 0.31, 0.72, 0.25)
    game_rect = WindowRect(left=0, top=0, width=2560, height=1440, hwnd=1)
    tl, tt, tr, tb = title_roi.to_pixels(2560, 1440)
    band_w = tr - tl
    assert (tb - tt) >= 200

    class _BadgeOcr:
        def recognize_lines(
            self,
            crop: np.ndarray,
            dual_pass: bool = True,
            force_dual_pass: bool = False,
        ) -> list[OcrLine]:
            if crop.shape[1] != band_w:
                return []
            return [
                OcrLine("嗡嗡怪兽", x=band_w * 0.12, y=180.0, w=160.0, h=36.0),
                OcrLine("命运之武器", x=band_w * 0.45, y=180.0, w=180.0, h=36.0),
                # Top-edge mini-badge strings above main title band
                OcrLine("治疗增幅", x=band_w * 0.14, y=8.0, w=88.0, h=22.0),
                OcrLine("魔法克星", x=band_w * 0.78, y=10.0, w=88.0, h=22.0),
            ]

    det = AugmentPickerDetector(_BadgeOcr(), matcher, card_roi, title_roi)  # type: ignore[arg-type]
    frame = np.full((1440, 2560, 3), 24, dtype=np.uint8)
    out = det.process_frame(frame, game_rect, force=True)
    nm_texts = [nm["raw_text"] for nm in out.diagnostics["near_misses"]]
    assert "治疗增幅" not in nm_texts
    assert "魔法克星" not in nm_texts


def test_task_i_volibear_3146_augment_synergy_capped(tmp_path: Path) -> None:
    store = _make_v155_store(tmp_path)
    augs = ("1996", "1138", "3058", "1054")
    enemies = [PlayerLiveInfo("e1", "金克丝", "Jinx", "CHAOS", False, 14, 5, 2, 4, ("3031", "3036"))]

    _, recs = optimize_next_items(
        store,
        "106",
        ("3042", "2510", "3087", "4633"),
        3200.0,
        augs,
        [],
        enemies,
        limit=10,
        collect_breakdown=True,
    )
    rec_3146 = next(r for r in recs if r.item_id == "3146")
    assert rec_3146.score_breakdown["augment_synergy"] <= 4.0

    sp_entries = [
        e
        for aid in augs
        if (e := get_special_augment_db().resolve_for_hero(store, aid, "106")) is not None
    ]
    syn_bonus, _ = _evaluate_augment_synergies_from_entries(
        sp_entries, store.get_item_info("3146"), owned_complete_count=4
    )
    assert syn_bonus <= 4.0
