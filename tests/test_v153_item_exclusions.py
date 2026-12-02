"""Tests for HexHelper v1.5.3 ARAM shop item mutual-exclusion database, planner, AI coach, and drawer."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from hex_helper.bridge.protocol import CoachAdviceItem, CoachAdvicePayload, CoachRequestPayload
from hex_helper.coach.gemini_coach import (
    COACH_SYSTEM_INSTRUCTION,
    _build_profile_scoped_glossary,
    build_high_snr_prompt_payload,
    ground_coach_advice,
)
from hex_helper.data.item_exclusions import (
    BUNDLED_ITEM_EXCLUSIONS_PATH,
    ItemExclusionDatabase,
    get_item_exclusion_db,
    normalize_exclusion_item_id,
)
from hex_helper.data.provider import AugmentInfo, CoreBuild, DatasetDescriptor, HeroStat, ItemRecStat, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.matchup_optimizer import (
    DynamicItemRec,
    MatchupThreatProfile,
    NextBuyPlan,
    build_next_buy_plan,
    get_hero_build_templates,
    is_item_mutually_exclusive_with_owned,
    items_mutually_exclusive_in_plan,
    optimize_next_items,
    reconcile_match_build_plan,
    reconcile_match_build_plan_with_trace,
)
from hex_helper.ui.edge_drawer import EdgeBuildDrawer

SERVER_ROOT = Path(__file__).resolve().parent.parent / "server"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from hex_server import coach_gateway as server_gw  # noqa: E402


def _make_exclusion_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        # LastWhisper + AD GW
        "3035": ItemStaticInfo("3035", "最后的轻语", 1450, ("Damage",), {"FlatPhysicalDamageMod": 20.0}, category="component"),
        "3036": ItemStaticInfo("3036", "多米尼克领主的致意", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, components=("3035",), category="complete_equipment"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3200, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, components=("3035", "3123"), category="complete_equipment", has_grievous=True),
        "3071": ItemStaticInfo("3071", "黑色切割者", 3000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "3302": ItemStaticInfo("3302", "界弓", 3000, ("Damage", "AttackSpeed"), {"FlatPhysicalDamageMod": 30.0, "PercentAttackSpeedMod": 0.35}, category="complete_equipment"),
        "6694": ItemStaticInfo("6694", "赛瑞尔达的怨恨", 3000, ("Damage",), {"FlatPhysicalDamageMod": 45.0}, components=("3035",), category="complete_equipment"),
        "3123": ItemStaticInfo("3123", "死刑宣告", 800, ("Damage",), {"FlatPhysicalDamageMod": 15.0}, category="component", has_grievous=True),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3100, ("Damage", "Health"), {"FlatPhysicalDamageMod": 45.0, "FlatHPPoolMod": 450.0}, components=("3123",), category="complete_equipment", has_grievous=True),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3400, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 50.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        # VoidPen + AP
        "4630": ItemStaticInfo("4630", "枯萎珠宝", 1100, ("SpellDamage",), {"FlatMagicDamageMod": 30.0}, category="component"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage",), {"FlatMagicDamageMod": 95.0}, components=("4630",), category="complete_equipment"),
        "3137": ItemStaticInfo("3137", "蜕生", 2850, ("SpellDamage",), {"FlatMagicDamageMod": 60.0}, components=("4630",), category="complete_equipment"),
        "8010": ItemStaticInfo("8010", "放血者的诅咒", 2900, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 60.0, "FlatHPPoolMod": 350.0}, category="complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage",), {"FlatMagicDamageMod": 100.0}, category="complete_equipment"),
        "3165": ItemStaticInfo("3165", "莫雷洛秘典", 2850, ("SpellDamage",), {"FlatMagicDamageMod": 75.0}, category="complete_equipment", has_grievous=True),
        # Cleave + Ult Hydra quest
        "3077": ItemStaticInfo("3077", "提亚马特", 1200, ("Damage",), {"FlatPhysicalDamageMod": 20.0}, category="component"),
        "3748": ItemStaticInfo("3748", "巨型九头蛇", 3300, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 600.0}, components=("3077",), category="complete_equipment"),
        "6631": ItemStaticInfo("6631", "挺进破坏者", 3300, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 450.0}, components=("3077",), category="complete_equipment"),
        "3074": ItemStaticInfo("3074", "贪欲九头蛇", 3300, ("Damage",), {"FlatPhysicalDamageMod": 65.0}, components=("3077",), category="complete_equipment"),
        "6698": ItemStaticInfo("6698", "亵渎九头蛇", 3200, ("Damage",), {"FlatPhysicalDamageMod": 55.0}, components=("3077",), category="complete_equipment"),
        "226668": ItemStaticInfo("226668", "终极九头蛇", 5000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 80.0, "FlatHPPoolMod": 600.0}, category="complete_equipment"),
        # Lifeline + Tear
        "3070": ItemStaticInfo("3070", "女神之泪", 400, ("Mana",), category="component"),
        "3003": ItemStaticInfo("3003", "大天使之杖", 2900, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 70.0}, components=("3070",), category="complete_equipment"),
        "3040": ItemStaticInfo("3040", "炽天使之拥", 2900, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 70.0}, category="complete_equipment"),
        "3119": ItemStaticInfo("3119", "凛冬之临", 2400, ("Health", "Mana"), {"FlatHPPoolMod": 550.0}, components=("3070",), category="complete_equipment"),
        "3155": ItemStaticInfo("3155", "海克斯饮魔刀", 1300, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 25.0, "FlatSpellBlockMod": 25.0}, category="component"),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 60.0, "FlatSpellBlockMod": 40.0}, components=("3155",), category="complete_equipment"),
        "3053": ItemStaticInfo("3053", "斯特拉克的挑战护手", 3200, ("Damage", "Health"), {"FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "6673": ItemStaticInfo("6673", "不朽盾弓", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 55.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "2525": ItemStaticInfo("2525", "原生质护带", 2500, ("Health", "Armor"), {"FlatHPPoolMod": 300.0, "FlatArmorMod": 30.0}, category="complete_equipment"),
        # Immolate + Quest
        "6660": ItemStaticInfo("6660", "斑比的熔渣", 900, ("Health",), {"FlatHPPoolMod": 150.0}, category="component"),
        "3068": ItemStaticInfo("3068", "日炎圣盾", 2700, ("Health", "Armor"), {"FlatHPPoolMod": 350.0, "FlatArmorMod": 50.0}, components=("6660",), category="complete_equipment"),
        "6664": ItemStaticInfo("6664", "璀璨回响", 2900, ("Health", "SpellBlock"), {"FlatHPPoolMod": 450.0, "FlatSpellBlockMod": 40.0}, components=("6660",), category="complete_equipment"),
        "223069": ItemStaticInfo("223069", "虚空献祭", 5000, ("Health",), {"FlatHPPoolMod": 600.0}, category="complete_equipment"),
        # Spellblade & Annul
        "3057": ItemStaticInfo("3057", "耀光", 900, ("Mana",), category="component"),
        "3078": ItemStaticInfo("3078", "三相之力", 3333, ("Damage", "Health", "AttackSpeed"), {"FlatPhysicalDamageMod": 36.0}, components=("3057",), category="complete_equipment"),
        "3508": ItemStaticInfo("3508", "夺萃之镰", 2900, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 60.0, "FlatCritChanceMod": 0.25}, components=("3057",), category="complete_equipment"),
        "6662": ItemStaticInfo("6662", "冰脉护手", 2900, ("Armor", "Health"), {"FlatArmorMod": 50.0, "FlatHPPoolMod": 350.0}, components=("3057",), category="complete_equipment"),
        "3100": ItemStaticInfo("3100", "巫妖之祸", 2900, ("SpellDamage",), {"FlatMagicDamageMod": 100.0}, components=("3057",), category="complete_equipment"),
        "2510": ItemStaticInfo("2510", "黄昏与黎明", 3100, ("Damage", "Health"), {"FlatHPPoolMod": 300.0}, components=("3057",), category="complete_equipment"),
        "4632": ItemStaticInfo("4632", "翠绿屏障", 1600, ("SpellDamage", "SpellBlock"), {"FlatMagicDamageMod": 40.0}, category="component"),
        "3102": ItemStaticInfo("3102", "女妖面纱", 3000, ("SpellDamage", "SpellBlock"), {"FlatMagicDamageMod": 105.0}, components=("4632",), category="complete_equipment"),
        "3814": ItemStaticInfo("3814", "夜之锋刃", 3000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 50.0}, category="complete_equipment"),
        # Counter / defense / boots / elixirs
        "3153": ItemStaticInfo("3153", "破败王者之刃", 3200, ("Damage", "AttackSpeed"), {"FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.25}, category="complete_equipment"),
        "3026": ItemStaticInfo("3026", "守护天使", 3200, ("Damage", "Armor"), {"FlatPhysicalDamageMod": 55.0}, category="complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health",), {"FlatHPPoolMod": 900.0}, category="complete_equipment"),
        "3006": ItemStaticInfo("3006", "狂战士胫甲", 1100, ("Boots",), category="boots"),
        "3020": ItemStaticInfo("3020", "法师之靴", 1100, ("Boots",), category="boots"),
        "3111": ItemStaticInfo("3111", "水银之靴", 1250, ("Boots",), category="boots"),
        "2138": ItemStaticInfo("2138", "钢铁合剂", 500, ("Consumable",), category="consumable"),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable",), category="consumable"),
        "2140": ItemStaticInfo("2140", "愤怒合剂", 500, ("Consumable",), category="consumable"),
    }
    static.hero_aliases.update({"222": "Jinx", "99": "Lux", "164": "Camille", "13": "Ryze", "266": "Aatrox", "16": "Soraka", "36": "DrMundo"})
    static.hero_cn_names.update({"222": "暴走萝莉", "99": "光辉女郎", "164": "青钢影", "13": "符文法师", "266": "暗裔剑魔", "16": "众星之子", "36": "祖安狂人"})

    store = DataStore(static)
    store.descriptor = DatasetDescriptor("16.23", "normal", "常规", "datasets/16.23/normal", "2026-11-29", True)
    store._heroes["222"] = HeroStat("222", "金克丝", "暴走萝莉", 400000, 208000, 0.52, 0.08, 12, False)
    store._heroes["99"] = HeroStat("99", "拉克丝", "光辉女郎", 450000, 234000, 0.52, 0.09, 10, False)
    store._heroes["164"] = HeroStat("164", "卡蜜尔", "青钢影", 200000, 102000, 0.51, 0.04, 30, False)
    store._heroes["13"] = HeroStat("13", "瑞兹", "符文法师", 220000, 110000, 0.50, 0.04, 35, False)
    store._heroes["266"] = HeroStat("266", "亚托克斯", "暗裔剑魔", 250000, 127500, 0.51, 0.05, 25, False)
    store._heroes["16"] = HeroStat("16", "索拉卡", "众星之子", 180000, 93600, 0.52, 0.04, 22, False)
    store._heroes["36"] = HeroStat("36", "蒙多医生", "祖安狂人", 190000, 98800, 0.52, 0.04, 20, False)

    # Deliberately include mutually exclusive pairs in core build #1 (3036 + 3033) to test deduplication
    store._core_builds["222"] = [
        CoreBuild(("6676", "3031", "3036", "3033", "3153"), True, 20000, 10800, 0.54, 0.30),
        CoreBuild(("3031", "3036", "3026"), True, 10000, 5200, 0.52, 0.15),
    ]
    store._core_builds["99"] = [
        CoreBuild(("6655", "3089", "3135"), True, 25000, 13500, 0.54, 0.35),
    ]
    store._core_builds["164"] = [
        CoreBuild(("3078", "3748", "3053"), True, 15000, 7800, 0.52, 0.30),
    ]
    store._core_builds["13"] = [
        CoreBuild(("3040", "3119", "3089"), True, 18000, 9360, 0.52, 0.32),
    ]
    store._item_recs["222"] = {
        "3031": ItemRecStat("3031", 30000, 16200, 0.54, False),
        "3036": ItemRecStat("3036", 25000, 13500, 0.54, False),
        "3033": ItemRecStat("3033", 22000, 12100, 0.55, False),
        "6694": ItemRecStat("6694", 8000, 4240, 0.53, False),
        "3071": ItemRecStat("3071", 6000, 3120, 0.52, False),
        "6609": ItemRecStat("6609", 1500, 795, 0.53, False),
        "3153": ItemRecStat("3153", 14000, 7280, 0.52, False),
        "3026": ItemRecStat("3026", 12000, 6240, 0.52, False),
        "6676": ItemRecStat("6676", 28000, 14840, 0.53, False),
        "3156": ItemRecStat("3156", 7000, 3640, 0.52, False),
    }
    store._item_recs["99"] = {
        "6655": ItemRecStat("6655", 30000, 16200, 0.54, False),
        "3089": ItemRecStat("3089", 26000, 14560, 0.56, False),
        "3135": ItemRecStat("3135", 20000, 11000, 0.55, False),
        "3137": ItemRecStat("3137", 15000, 8100, 0.54, False),
        "3165": ItemRecStat("3165", 12000, 6360, 0.53, False),
    }
    store._augments = {
        "2141": AugmentInfo("2141", "终极九头蛇", "prismatic", "九头蛇任务完成后合为终极九头蛇"),
        "1361": AugmentInfo("1361", "艾卡西亚的陷落", "prismatic", "献祭装备任务"),
    }
    return store


def test_bundled_exclusion_db_schema_and_groups() -> None:
    assert BUNDLED_ITEM_EXCLUSIONS_PATH.exists()
    raw = json.loads(BUNDLED_ITEM_EXCLUSIONS_PATH.read_text(encoding="utf-8"))
    assert len(raw["groups"]) == 20

    db = get_item_exclusion_db()
    assert len(db.groups) == 20
    for gid in ("last_whisper", "void_pen", "cleave", "lifeline", "immolate", "spellblade", "annul", "tear_unstacked"):
        assert db.get_group(gid) is not None

    assert db.get_group("tear_unstacked").enforce_in_plan is True  # type: ignore[union-attr]
    lifeline = db.get_group("lifeline")
    assert lifeline is not None
    assert {"2525", "3003", "3040", "3053", "3155", "3156", "6673"}.issubset(lifeline.items)

    # Evolved Tears and merged Mayhem 6-digit IDs MUST NOT strip their prefix
    assert normalize_exclusion_item_id("226668") == "226668"
    assert normalize_exclusion_item_id("223069") == "223069"
    assert normalize_exclusion_item_id("228002") == "228002"
    assert normalize_exclusion_item_id("223040") == "3040"


def test_exclusion_core_groups_components_evolved_tears_and_quests(tmp_path: Path) -> None:
    store = _make_exclusion_store(tmp_path)
    db = get_item_exclusion_db()

    # 1) LastWhisper & VoidPen & dual-group Terminus (3302)
    for bad in ("3033", "3071", "3302", "6694"):
        assert db.is_mutually_exclusive_with_owned(bad, ["3036"], store=store)
    for bad in ("3137", "3302", "8010"):
        assert db.is_mutually_exclusive_with_owned(bad, ["3135"], store=store)
    for bad in ("3036", "3033", "3135", "3137"):
        assert db.is_mutually_exclusive_with_owned(bad, ["3302"], store=store)

    # 2) Cleave, Lifeline (including 2525 & 3003/3040), Spellblade, Annul, Immolate
    for bad in ("6631", "3074", "6698"):
        assert db.is_mutually_exclusive_with_owned(bad, ["3748"], store=store)
    for bad in ("3156", "3053", "2525", "3003", "3040"):
        assert db.is_mutually_exclusive_with_owned(bad, ["6673"], store=store)
    for bad in ("3053", "3156", "6673", "3003", "3040"):
        assert db.is_mutually_exclusive_with_owned(bad, ["2525"], store=store)
    for bad in ("3508", "6662", "3100", "2510"):
        assert db.is_mutually_exclusive_with_owned(bad, ["3078"], store=store)
    assert db.is_mutually_exclusive_with_owned("3814", ["3102"], store=store)
    assert db.is_mutually_exclusive_with_owned("6664", ["3068"], store=store)

    # 3) Component upgrades allowed ONLY along actual upgrade paths
    for upg in ("3036", "3033", "6694"):
        assert not db.is_mutually_exclusive_with_owned(upg, ["3035"], store=store)
    for non_upg in ("3071", "3302"):
        assert db.is_mutually_exclusive_with_owned(non_upg, ["3035"], store=store)

    assert not db.is_mutually_exclusive_with_owned("3156", ["3155"], store=store)
    for non_upg in ("3053", "6673", "2525", "3003"):
        assert db.is_mutually_exclusive_with_owned(non_upg, ["3155"], store=store)

    for upg in ("3135", "3137"):
        assert not db.is_mutually_exclusive_with_owned(upg, ["4630"], store=store)
    for non_upg in ("8010", "3302"):
        assert db.is_mutually_exclusive_with_owned(non_upg, ["4630"], store=store)

    for upg in ("3074", "3748", "6631", "6698"):
        assert not db.is_mutually_exclusive_with_owned(upg, ["3077"], store=store)
    for upg in ("3003", "3004", "3119", "2526"):
        assert not db.is_mutually_exclusive_with_owned(upg, ["3070"], store=store)

    # 4) Evolved Seraph's Embrace (3040) unlocks Fimbulwinter (3119), keeps 3003 & Lifeline locked
    assert db.is_mutually_exclusive_with_owned("3119", ["3003"], store=store)
    assert not db.is_mutually_exclusive_with_owned("3119", ["3040"], store=store)
    assert db.is_mutually_exclusive_with_owned("3003", ["3040"], store=store)
    for lifeline_other in ("3053", "3156", "6673", "2525"):
        assert db.is_mutually_exclusive_with_owned(lifeline_other, ["3040"], store=store)

    assert db.are_mutually_exclusive_in_plan("3003", "3119", store=store) is True
    assert not db.are_mutually_exclusive_in_plan("3040", "3119", store=store)
    assert db.are_mutually_exclusive_in_plan("3036", "3033", store=store)

    # 5) Quest exemptions: 2141 (终极九头蛇) & 1361 (艾卡西亚的陷落)
    assert not db.is_mutually_exclusive_with_owned("3074", ["3748"], selected_augments=["2141"], store=store)
    assert not db.is_mutually_exclusive_with_owned("6698", ["3748"], selected_augments=["2141"], store=store)
    assert db.is_mutually_exclusive_with_owned("6631", ["3748"], selected_augments=["2141"], store=store)
    for blocked_after_merge in ("3074", "3748", "6698", "6631"):
        assert db.is_mutually_exclusive_with_owned(
            blocked_after_merge, ["226668"], selected_augments=["2141"], store=store
        )

    assert not db.is_mutually_exclusive_with_owned("6664", ["3068"], selected_augments=["1361"], store=store)
    for blocked_after_imm in ("3068", "6664"):
        assert db.is_mutually_exclusive_with_owned(
            blocked_after_imm, ["223069"], selected_augments=["1361"], store=store
        )


def test_optimizer_templates_buy_plan_and_reconcile_enforces_exclusions(tmp_path: Path) -> None:
    store = _make_exclusion_store(tmp_path)

    # Templates deduplicate mutually exclusive items inside core_builds (3036 kept, 3033 dropped)
    templates = get_hero_build_templates(store, "222")
    assert templates
    assert "3036" in templates[0].items
    assert "3033" not in templates[0].items

    # Jinx owning 3036 vs heavy-heal enemies -> 3033/6694/3071 excluded; 6609 (Chempunk) injected
    heal_enemies = [
        PlayerLiveInfo("e1", "亚托克斯", "Aatrox", "CHAOS", False, 11, 2, 1, 1, ()),
        PlayerLiveInfo("e2", "索拉卡", "Soraka", "CHAOS", False, 11, 0, 1, 5, ()),
        PlayerLiveInfo("e3", "蒙多医生", "DrMundo", "CHAOS", False, 11, 1, 2, 2, ()),
    ]
    threat, recs = optimize_next_items(
        store,
        "222",
        my_items=("6676", "3031", "3036"),
        my_gold=1800.0,
        selected_augments=(),
        allies=(),
        enemies=heal_enemies,
        limit=6,
    )
    assert threat.enemy_heal_score >= 1.8
    rec_ids = [r.item_id for r in recs]
    assert not (set(rec_ids) & {"3033", "6694", "3071", "3302"})
    assert "6609" in rec_ids

    plan = build_next_buy_plan(
        store,
        "222",
        ("6676", "3031", "3036"),
        1800.0,
        recs,
        threat=threat,
    )
    assert plan is not None
    assert plan.target.item_id != "3033"
    assert not (set(plan.remaining_build_ids) & {"3033", "6694", "3071", "3302"})
    for idx_a, id_a in enumerate(plan.remaining_build_ids):
        for id_b in plan.remaining_build_ids[idx_a + 1 :]:
            assert not items_mutually_exclusive_in_plan(id_a, id_b, store=store)

    # 5+boots full-build backup swap rejects mutually exclusive candidate at index 0
    recs_with_conflict = [
        DynamicItemRec("3033", "凡性的提醒", 3200, True, 0, 99.0, 0.56, 10000, ("重伤",), ("重伤",)),
        DynamicItemRec("3026", "守护天使", 3200, True, 0, 90.0, 0.54, 10000, ("复活",), ("保命",)),
    ]
    full_plan = build_next_buy_plan(
        store,
        "222",
        ("6676", "3031", "3036", "3153", "6609", "3006"),
        3500.0,
        recs_with_conflict,
    )
    assert full_plan is not None
    assert full_plan.is_full_build is True
    assert full_plan.backup is not None and full_plan.backup.item_id == "3026"

    # Reconciler & trace parity: owning 3036 unconditionally purges locked 3033 even when allow_overhaul=False
    lock_only, plan_only = reconcile_match_build_plan(
        store,
        ("6676", "3036"),
        ["3033", "3031", "3153"],
        "3033",
        ["3031", "3153", "3026"],
        allow_overhaul=False,
        active_profile="AD",
    )
    lock_tr, plan_tr, trace = reconcile_match_build_plan_with_trace(
        store,
        ("6676", "3036"),
        ["3033", "3031", "3153"],
        "3033",
        ["3031", "3153", "3026"],
        allow_overhaul=False,
        active_profile="AD",
    )
    assert (lock_only, plan_only) == (lock_tr, plan_tr)
    assert "3033" not in plan_tr
    assert lock_tr != "3033"
    assert trace["override_reason"] == "mutually_exclusive_owned"


def test_gemini_coach_glossary_and_grounding_filter_exclusions(tmp_path: Path) -> None:
    assert COACH_SYSTEM_INSTRUCTION == server_gw.COACH_SYSTEM_INSTRUCTION
    assert len(COACH_SYSTEM_INSTRUCTION) <= 1000

    store = _make_exclusion_store(tmp_path)

    # 1) _build_profile_scoped_glossary excludes 3033 when 3036 owned & injects 6609
    req_jinx = CoachRequestPayload(
        request_id="req-lw",
        trigger_reason="pre_death_warmup",
        timestamp="ts",
        dataset_patch="16.23",
        my_hero={"hero_id": "222", "name": "金克丝", "gold": 1200, "items": ["多米尼克领主的致意"]},
        committed_build_plan={"owned_complete": ["多米尼克领主的致意"], "allow_overhaul": False},
    )
    glossary_ad = _build_profile_scoped_glossary(
        req=req_jinx,
        store=store,
        hid="222",
        profile="AD",
        inv_status={"status": "building", "has_tier2_boots": False},
        owned_complete_ids={"3036"},
        local_top_ids=set(),
        include_sig_hint=False,
        owned_raw_ids=["3036"],
    )
    assert not (set(glossary_ad.keys()) & {"3033", "3071", "3302", "6694"})
    assert "6609" in glossary_ad

    # 2) Evolved 3040 keeps 3119 eligible in high-SNR payload while excluding Lifeline (3053/3156/6673/2525) & 3003
    req_seraph = CoachRequestPayload(
        request_id="req-3040",
        trigger_reason="pre_death_warmup",
        timestamp="ts",
        dataset_patch="16.23",
        my_hero={"hero_id": "13", "name": "瑞兹", "gold": 1500, "items": ["炽天使之拥"]},
        committed_build_plan={"owned_complete": ["炽天使之拥"], "allow_overhaul": False},
        hero_signature_hint={"signature_items": ["3119", "3003", "3053", "3156", "6673", "2525"]},
        local_engine_top_items=[],
    )
    glossary_seraph = _build_profile_scoped_glossary(
        req=req_seraph,
        store=store,
        hid="13",
        profile="HYBRID",
        inv_status={"status": "building", "has_tier2_boots": False},
        owned_complete_ids={"3040"},
        local_top_ids=set(),
        include_sig_hint=True,
        owned_raw_ids=["3040"],
    )
    assert "3119" in glossary_seraph
    assert not (set(glossary_seraph.keys()) & {"3003", "3053", "3156", "6673", "2525"})

    # 3) ground_coach_advice drops mutually exclusive next_items & intra-path conflicts, keeps swaps
    stats: dict[str, int] = {}
    grounded = ground_coach_advice(
        {
            "augment_pick_advice": "",
            "next_augment_goal": "",
            "buy_now": "买无尽组件",
            "build_path": ["凡性的提醒", "虚空之杖", "蜕生", "灭世者的死亡之帽"],
            "next_items": [
                {"item_id": "3033", "name": "凡性的提醒", "priority": "下件必出", "reason": "补重伤"},
                {"item_id": "3031", "name": "无尽之刃", "priority": "次选", "reason": "拉满暴击"},
                {"item_id": "3033", "name": "凡性的提醒", "priority": "必须换装", "reason": "卖大轻语换重伤弓"},
            ],
            "tactical_summary": "后排安全输出",
        },
        req_jinx,
        store,
        stats_out=stats,
    )
    assert [it.item_id for it in grounded.next_items] == ["3031", "3033"]
    assert grounded.build_path == ["虚空之杖", "灭世者的死亡之帽"]
    assert stats["mutually_exclusive_blocked"] == 3
    assert stats["total_blocked"] >= 3


def test_edge_drawer_filters_stale_cached_coach_exclusion_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    store = _make_exclusion_store(tmp_path)

    class _FakeScreen:
        def geometry(self) -> QRect:
            return QRect(0, 0, 1920, 1080)

        def devicePixelRatio(self) -> float:  # noqa: N802
            return 1.0

    fake_scr = _FakeScreen()
    monkeypatch.setattr(EdgeBuildDrawer, "_active_screen", lambda self: fake_scr)
    monkeypatch.setattr(QGuiApplication, "screenAt", staticmethod(lambda _pt: fake_scr))

    drawer = EdgeBuildDrawer()
    drawer.set_expanded(True)
    drawer.show()

    r_ie = DynamicItemRec("3031", "无尽之刃", 3400, False, 2000, 90.0, 0.54, 10000, ("高暴击伤害",), ("暴击",))
    recs = [r_ie]
    next_plan = NextBuyPlan(
        target=r_ie,
        effective_cost=3400,
        affordable_now=False,
        gold_gap=2000,
        buy_now_hint="先买暴风大剑",
        remaining_build_path=("无尽之刃",),
        remaining_build_ids=("3031",),
    )

    drawer.set_committed_plan(["3033", "3031"], "3033")
    drawer.set_coach_advice(
        CoachAdvicePayload(
            request_id="req-stale",
            next_items=[
                CoachAdviceItem("3033", "凡性的提醒", "下件必出", "补重伤"),
                CoachAdviceItem("3031", "无尽之刃", "次选", "暴击核心"),
            ],
            buy_now="买死刑宣告",
            build_path=["凡性的提醒", "无尽之刃"],
            tactical_summary="跟紧前排拉扯",
        ),
        allow_auto_expand=False,
    )
    # Player has now bought Lord Dominik's Regards (3036) in-game while cached AI advice still names 3033
    drawer.refresh_match_view(
        store,
        "222",
        [],
        ("6676", "3036"),
        1400.0,
        None,
        recs,
        next_plan=next_plan,
    )
    app.processEvents()

    assert "凡性的提醒" not in drawer.next_item_title_lbl.text()
    assert "无尽之刃" in drawer.next_item_title_lbl.text()
    assert "凡性的提醒" not in drawer.roadmap_body_lbl.text()
    assert "无尽之刃" in drawer.roadmap_body_lbl.text()
    drawer.close()
