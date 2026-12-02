"""Regression tests for v1.5.6 P0 hard-bug fixes (Augments, Optimizer, Reconciler, TeamComp, Fallback UI)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtWidgets import QApplication

import hex_helper.coach.gemini_coach as client_coach
from hex_helper.data.augment_combos import get_augment_combo_db
from hex_helper.data.hero_signatures import get_hero_signature_db
from hex_helper.data.provider import AugmentInfo, CoreBuild, DatasetDescriptor, HeroStat, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import ChampSelectState, PlayerLiveInfo
from hex_helper.scoring.augment_combo import evaluate_picker_combos, infer_match_build_profile
from hex_helper.scoring.matchup_optimizer import (
    HIGH_CC_HEROES,
    _infer_static_default_profile,
    build_next_buy_plan,
    compute_aram_opening_buy_hint,
    get_hero_build_templates,
    infer_unified_hero_profile,
    optimize_next_items,
    reconcile_match_build_plan,
    reconcile_match_build_plan_with_trace,
)
from hex_helper.scoring.team_comp import (
    _hero_low_wr_penalty,
    _score_five,
    analyze_champ_select_pool,
    classify_hero_role,
)
from hex_helper.ui.champ_select_ui import ChampSelectOverlay
from hex_helper.ui.edge_drawer import EdgeBuildDrawer


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _common_static_items() -> dict[str, ItemStaticInfo]:
    return {
        "1001": ItemStaticInfo("1001", "速度之靴", 300, ("Boots",), {}, "", "boots"),
        "1038": ItemStaticInfo("1038", "暴风之剑", 1300, ("Damage",), {"FlatPhysicalDamageMod": 40}, "", "other"),
        "3133": ItemStaticInfo("3133", "考尔菲德的战锤", 1050, ("Damage", "AbilityHaste"), {"FlatPhysicalDamageMod": 20}, "", "other"),
        "3802": ItemStaticInfo("3802", "遗失的章节", 1200, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 40, "FlatMPPoolMod": 300}, "", "other"),
        "3134": ItemStaticInfo("3134", "锯齿短匕", 1000, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 20}, "", "other"),
        "3070": ItemStaticInfo("3070", "女神之泪", 400, ("Mana",), {"FlatMPPoolMod": 240}, "", "other"),
        "3112": ItemStaticInfo("3112", "守护者法球", 950, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 50, "FlatHPPoolMod": 150}, "", "other"),
        "2051": ItemStaticInfo("2051", "守护者号角", 950, ("Health",), {"FlatHPPoolMod": 150}, "", "other"),
        "3184": ItemStaticInfo("3184", "守护者战锤", 950, ("Damage", "Health"), {"FlatPhysicalDamageMod": 25, "FlatHPPoolMod": 150}, "", "other"),
        "3177": ItemStaticInfo("3177", "守护者之刃", 950, ("Damage", "Health", "AbilityHaste"), {"FlatPhysicalDamageMod": 30, "FlatHPPoolMod": 150}, "", "other"),
        # Bruiser / AD / Crit / Tank / Functional items
        "6333": ItemStaticInfo("6333", "死亡之舞", 3300, ("Damage", "Armor"), {"FlatPhysicalDamageMod": 60, "FlatArmorMod": 50}, "", "complete_equipment", components=("3133",)),
        "3078": ItemStaticInfo("3078", "三相之力", 3333, ("Damage", "Health", "AttackSpeed"), {"FlatPhysicalDamageMod": 36, "FlatHPPoolMod": 333, "PercentAttackSpeedMod": 0.30}, "", "complete_equipment"),
        "2517": ItemStaticInfo("2517", "无穷饥渴", 3100, ("Damage", "AbilityHaste"), {"FlatPhysicalDamageMod": 65}, "", "complete_equipment", components=("3133",)),
        "6610": ItemStaticInfo("6610", "焚天", 3100, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40, "FlatHPPoolMod": 400}, "", "complete_equipment"),
        "6697": ItemStaticInfo("6697", "狂妄", 3000, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 60}, "", "complete_equipment", components=("3134",)),
        "6696": ItemStaticInfo("6696", "公理圆弧", 2750, ("Damage", "ArmorPenetration"), {"FlatPhysicalDamageMod": 55}, "", "complete_equipment", components=("3134",)),
        "6676": ItemStaticInfo("6676", "收集者", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 50, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3600, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70, "FlatCritChanceMod": 0.25}, "", "complete_equipment", components=("1038",)),
        "3004": ItemStaticInfo("3004", "魔宗", 2900, ("Damage", "Mana"), {"FlatPhysicalDamageMod": 35, "FlatMPPoolMod": 500}, "", "complete_equipment"),
        "3053": ItemStaticInfo("3053", "斯特拉克的挑战护手", 3200, ("Health",), {"FlatHPPoolMod": 400}, "", "complete_equipment"),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 60, "FlatSpellBlockMod": 40}, "", "complete_equipment"),
        "3139": ItemStaticInfo("3139", "水银弯刀", 3200, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 40, "FlatSpellBlockMod": 35}, "", "complete_equipment"),
        "4401": ItemStaticInfo("4401", "自然之力", 2800, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400, "FlatSpellBlockMod": 55}, "", "complete_equipment"),
        "2504": ItemStaticInfo("2504", "败魔", 2900, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400, "FlatSpellBlockMod": 80}, "", "complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400, "FlatSpellBlockMod": 50}, "", "complete_equipment"),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 45, "FlatHPPoolMod": 450}, "", "complete_equipment", has_grievous=True),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3300, ("Damage", "CriticalStrike", "ArmorPenetration"), {"FlatPhysicalDamageMod": 35, "FlatCritChanceMod": 0.25}, "", "complete_equipment", has_grievous=True),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health",), {"FlatHPPoolMod": 900}, "", "complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health",), {"FlatHPPoolMod": 1000}, "", "complete_equipment"),
        "2502": ItemStaticInfo("2502", "无终恨意", 2800, ("Health", "Armor", "SpellBlock"), {"FlatHPPoolMod": 400, "FlatArmorMod": 25, "FlatSpellBlockMod": 25}, "", "complete_equipment"),
        "3109": ItemStaticInfo("3109", "骑士之誓", 2300, ("Health", "Armor"), {"FlatHPPoolMod": 200, "FlatArmorMod": 40}, "", "complete_equipment"),
        "2524": ItemStaticInfo("2524", "班德尔音管", 2300, ("Health", "Armor", "SpellBlock"), {"FlatHPPoolMod": 200, "FlatArmorMod": 20, "FlatSpellBlockMod": 20}, "", "complete_equipment"),
        "8020": ItemStaticInfo("8020", "深渊面具", 2650, ("Health", "SpellBlock"), {"FlatHPPoolMod": 350, "FlatSpellBlockMod": 45}, "", "complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100, "FlatMPPoolMod": 600}, "", "complete_equipment", components=("3802",)),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 115}, "", "complete_equipment"),
        "4005": ItemStaticInfo("4005", "帝国指令", 2250, ("SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 60}, "", "complete_equipment"),
        "3118": ItemStaticInfo("3118", "残疫", 2700, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 85, "FlatMPPoolMod": 600}, "", "complete_equipment", components=("3802",)),
        "4628": ItemStaticInfo("4628", "视界专注", 2700, ("SpellDamage",), {"FlatMagicDamageMod": 90}, "", "complete_equipment"),
        "3153": ItemStaticInfo("3153", "破败王者之刃", 3200, ("Damage", "AttackSpeed"), {"FlatPhysicalDamageMod": 40, "PercentAttackSpeedMod": 0.25}, "", "complete_equipment"),
        "3085": ItemStaticInfo("3085", "卢安娜的飓风", 2650, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.40, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("SpellDamage", "ManaRegen"), {"FlatMagicDamageMod": 25}, "", "complete_equipment"),
    }


def _build_synthetic_store(
    tmp_path: Path,
    heroes: dict[str, dict[str, object]],
    core_builds: dict[str, list[dict[str, object]]],
    item_recs: dict[str, dict[str, dict[str, object]]],
    augments: dict[str, dict[str, str]] | None = None,
    hero_augs: dict[str, dict[str, dict[str, object]]] | None = None,
    *,
    with_high_band: bool = False,
) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache")
    static.items = _common_static_items()
    ds = tmp_path / "ds_v156"
    _write_json(ds / "heroes.json", heroes)
    _write_json(ds / "augments.json", augments or {
        "1392": {"name": "神圣雪球", "rarity": "prismatic"},
        "1315": {"name": "快中求稳", "rarity": "silver"},
        "1347": {"name": "吵闹鬼", "rarity": "silver"},
        "1077": {"name": "灵魂虹吸", "rarity": "gold"},
        "1033": {"name": "灵巧", "rarity": "silver"},
    })
    _write_json(ds / "hero_augments.json", hero_augs or {hid: {} for hid in heroes})
    _write_json(ds / "core_builds.json", core_builds)
    _write_json(ds / "hero_item_recommendations.json", item_recs)
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "test", bands=with_high_band),
        ds,
    )
    return store


def test_b1_golden_snowball_1392_and_universal_survival_not_penalized_on_ad_crit(tmp_path: Path) -> None:
    cdb = get_augment_combo_db()
    assert "SHIELD_HEAL" not in cdb.get_axes("1392")
    assert "TANK_HP" not in cdb.get_axes("1392")
    assert "MOBILITY_DASH" in cdb.get_axes("1392")

    # Universal survival / mobility / resist cards must NOT carry SHIELD_HEAL conflict axes
    for aid in ("1392", "1098", "1301", "1315", "1347", "1034", "1375", "3264", "1057", "1060", "1401", "2073", "3051", "1074", "2144"):
        assert "SHIELD_HEAL" not in cdb.get_axes(aid), f"{aid} must not carry SHIELD_HEAL"

    # 1392 must not force tank snowball_engage_bomb as a core opener when offered/picked on AD crit carry
    snowball_rule = cdb._by_id.get("snowball_engage_bomb")
    assert snowball_rule is not None and "1392" not in snowball_rule.core_augments

    store = _build_synthetic_store(
        tmp_path,
        heroes={"81": {"name": "伊泽瑞尔", "title": "探险家", "games": 200000, "wins": 96000, "win_rate": 0.48, "pick_rate": 0.08, "rank": 35}},
        core_builds={"81": [{"items": ["3078", "3004", "3031"], "ordered": True, "games": 90000, "wins": 45000, "win": 0.50, "pick": 0.30}]},
        item_recs={"81": {"3078": {"games": 80000, "wins": 40000, "win_rate": 0.50, "low_sample": False}}},
        hero_augs={"81": {
            "1392": {"games": 3000, "wins": 1590, "win_rate": 0.53, "low_sample": False},
            "1315": {"games": 2500, "wins": 1300, "win_rate": 0.52, "low_sample": False},
            "1347": {"games": 2000, "wins": 1020, "win_rate": 0.51, "low_sample": False},
        }},
    )
    verdict = evaluate_picker_combos(
        store,
        "81",
        ("1077",),
        ("3078", "3004", "3031"),
        [
            (0, store.get_augment("1392")),
            (1, store.get_augment("1315")),
            (2, store.get_augment("1347")),
        ],
        round_index=2,
    )
    assert verdict.profile.primary_profile == "AD"
    for adv in verdict.cards:
        assert adv.verdict != "conflict", f"{adv.augment_id} {adv.name} unexpectedly conflicted: {adv}"
        assert "降权" not in adv.reason
        assert adv.combo_delta >= 0.0

    # Even if picked in R1 before items, 1392 must NOT flip Ezreal into TANK
    prof_r1 = infer_match_build_profile(store, "81", ("1392",), ())
    assert prof_r1.primary_profile != "TANK"


def test_b2_rell_functional_tank_wukong_bias_templates_and_full_core_scan(tmp_path: Path) -> None:
    sig_db = get_hero_signature_db()
    wukong_sig = sig_db.get("62")
    rell_sig = sig_db.get("526")
    assert wukong_sig is not None and "6333" in wukong_sig.starter_items and "3084" not in wukong_sig.starter_items
    assert rell_sig is not None and "3109" in rell_sig.starter_items and "2524" in rell_sig.starter_items and "3084" not in rell_sig.starter_items

    store = _build_synthetic_store(
        tmp_path,
        heroes={
            "526": {"name": "芮尔", "title": "镕铁少女", "games": 270000, "wins": 146826, "win_rate": 0.5438, "pick_rate": 0.02, "rank": 8},
            "62": {"name": "孙悟空", "title": "齐天大圣", "games": 477000, "wins": 238166, "win_rate": 0.4993, "pick_rate": 0.04, "rank": 22},
            # Global bias anchors so 6333 (+2.1% global bias) and 2517 (+2.9% global bias) mimic 16.23 skew
            "9991": {"name": "均势对照A", "title": "对照A", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.05, "rank": 30},
            "9992": {"name": "均势对照B", "title": "对照B", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.05, "rank": 31},
            # Hero with first 2 small TANK builds and larger 3rd-4th AP builds to verify full core_builds scan
            "7777": {"name": "全扫对照", "title": "测试", "games": 100000, "wins": 50000, "win_rate": 0.50, "pick_rate": 0.02, "rank": 50},
        },
        core_builds={
            "526": [
                {"items": ["3084", "2502", "3083"], "ordered": True, "games": 88158, "wins": 48452, "win": 0.5496, "pick": 0.30},
                {"items": ["3084", "3083", "2502"], "ordered": True, "games": 155312, "wins": 82828, "win": 0.5333, "pick": 0.40},
            ],
            "62": [
                {"items": ["6610", "3078", "6333"], "ordered": True, "games": 48499, "wins": 25006, "win": 0.5156, "pick": 0.15},
                {"items": ["126697", "6676", "3031"], "ordered": True, "games": 51437, "wins": 26017, "win": 0.5058, "pick": 0.16},
                {"items": ["3084", "3083", "6610"], "ordered": True, "games": 40000, "wins": 19900, "win": 0.4975, "pick": 0.12},
            ],
            "7777": [
                {"items": ["3084", "3083", "2502"], "ordered": True, "games": 2000, "wins": 1000, "win": 0.50, "pick": 0.05},
                {"items": ["3084", "3065", "2502"], "ordered": True, "games": 2000, "wins": 1000, "win": 0.50, "pick": 0.05},
                {"items": ["6655", "4645", "3118"], "ordered": True, "games": 45000, "wins": 23850, "win": 0.53, "pick": 0.45},
            ],
        },
        item_recs={
            "526": {
                "3084": {"games": 138706, "wins": 72640, "win_rate": 0.5237, "low_sample": False},
                "3083": {"games": 99842, "wins": 52946, "win_rate": 0.5303, "low_sample": False},
                "2502": {"games": 89176, "wins": 47352, "win_rate": 0.5310, "low_sample": False},
                "3109": {"games": 2832, "wins": 1614, "win_rate": 0.5699, "low_sample": False},
                "2524": {"games": 1704, "wins": 955, "win_rate": 0.5604, "low_sample": False},
                "8020": {"games": 2687, "wins": 1475, "win_rate": 0.5489, "low_sample": False},
            },
            "62": {
                "6333": {"games": 146572, "wins": 74884, "win_rate": 0.5109, "low_sample": False},
                "6697": {"games": 105111, "wins": 51967, "win_rate": 0.4944, "low_sample": False},
                "6610": {"games": 82668, "wins": 40656, "win_rate": 0.4918, "low_sample": False},
                "3084": {"games": 82487, "wins": 39882, "win_rate": 0.4835, "low_sample": False},
                "2517": {"games": 77572, "wins": 40593, "win_rate": 0.5233, "low_sample": False},
                "3078": {"games": 70556, "wins": 35320, "win_rate": 0.5006, "low_sample": False},
                "6696": {"games": 22114, "wins": 11336, "win_rate": 0.5126, "low_sample": False},
                "6676": {"games": 92167, "wins": 44655, "win_rate": 0.4845, "low_sample": False},
                "3031": {"games": 49379, "wins": 24408, "win_rate": 0.4943, "low_sample": False},
            },
            "9991": {
                "6333": {"games": 120000, "wins": 62640, "win_rate": 0.522, "low_sample": False},
                "2517": {"games": 120000, "wins": 63600, "win_rate": 0.530, "low_sample": False},
            },
            "9992": {
                "6333": {"games": 120000, "wins": 62640, "win_rate": 0.522, "low_sample": False},
                "2517": {"games": 120000, "wins": 63600, "win_rate": 0.530, "low_sample": False},
            },
            "7777": {
                "6655": {"games": 30000, "wins": 15900, "win_rate": 0.53, "low_sample": False},
            },
        },
    )

    # 1. Rell: high-WR 3109 & 2524 beat negative-WR 3084; 3084 gets zero popularity/core/signature boost
    _, rell_recs = optimize_next_items(store, "526", (), 1400.0, (), (), (), limit=10, collect_breakdown=True)
    rell_ids = [r.item_id for r in rell_recs]
    assert rell_ids[0] == "3109" and "2524" in rell_ids[:2]
    assert "3084" not in rell_ids[:3]
    hs_rell = next(r for r in rell_recs if r.item_id == "3084")
    assert hs_rell.score_breakdown["base_winrate"] < 0.0
    assert hs_rell.score_breakdown["adoption_bonus"] == 0.0
    assert hs_rell.score_breakdown["core_progression"] == 0.0
    assert hs_rell.score_breakdown["hero_signature"] == 0.0

    # 2. Wukong template wins by WR (0.5156 6610+3078+6333 beats 0.5058 126697+6676+3031)
    ad_tmpl = next(t for t in get_hero_build_templates(store, "62") if t.profile == "AD")
    assert ad_tmpl.items == ("6610", "3078", "6333")

    # 3. Wukong: 6333 stays positive base_winrate (not flipped negative by bias), negative 6697/6610 lose to 2517, tank 3084 filtered on AD profile
    _, wk_recs = optimize_next_items(store, "62", (), 1400.0, (), (), (), limit=20, collect_breakdown=True)
    wk_map = {r.item_id: r for r in wk_recs}
    assert wk_map["6333"].score_breakdown["base_winrate"] > 0.0
    assert wk_recs[0].item_id in ("6333", "2517", "3078", "6696")
    assert "3084" not in wk_map
    for loser in ("6697", "6610"):
        assert wk_map[loser].score_breakdown["adoption_bonus"] == 0.0
        assert wk_map[loser].score_breakdown["core_progression"] == 0.0
        assert wk_map[loser].score_breakdown["hero_signature"] == 0.0
        assert wk_map[loser].score < wk_map["2517"].score

    # 4. Full core_builds scan (beyond [:2]) picks dominant 3rd AP build over two small 2k Tank builds
    assert _infer_static_default_profile(store, "7777") == "AP"
    assert infer_unified_hero_profile("7777", store, my_items=(), selected_augments=()) == "AP"


def test_b3_wukong_80pct_ap_dynamic_slots_2_to_5_6609_and_3053_mr_exemption(tmp_path: Path) -> None:
    store = _build_synthetic_store(
        tmp_path,
        heroes={"62": {"name": "孙悟空", "title": "齐天大圣", "games": 200000, "wins": 100000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 22}},
        core_builds={"62": [{"items": ["6333", "3078", "2517"], "ordered": True, "games": 50000, "wins": 25750, "win": 0.515, "pick": 0.30}]},
        item_recs={
            "62": {
                "6333": {"games": 80000, "wins": 41200, "win_rate": 0.515, "low_sample": False},
                "3078": {"games": 50000, "wins": 25500, "win_rate": 0.510, "low_sample": False},
                "2517": {"games": 40000, "wins": 20800, "win_rate": 0.520, "low_sample": False},
                "3053": {"games": 17000, "wins": 8415, "win_rate": 0.495, "low_sample": False},
                "3156": {"games": 19000, "wins": 9538, "win_rate": 0.502, "low_sample": False},
                "4401": {"games": 3500, "wins": 1715, "win_rate": 0.490, "low_sample": False},
                "2504": {"games": 8800, "wins": 4136, "win_rate": 0.470, "low_sample": False},
                "3065": {"games": 17000, "wins": 8160, "win_rate": 0.480, "low_sample": False},
                "6609": {"games": 4400, "wins": 1936, "win_rate": 0.440, "low_sample": False},
                "3033": {"games": 18000, "wins": 8640, "win_rate": 0.480, "low_sample": False},
            }
        },
    )
    heavy_ap_cc_heal = [
        PlayerLiveInfo("e1", "莫甘娜", "Morgana", "CHAOS", False, 10, 4, 2, 10, ("6655", "4645")),
        PlayerLiveInfo("e2", "维迦", "Veigar", "CHAOS", False, 10, 6, 1, 6, ("3118",)),
        PlayerLiveInfo("e3", "弗拉基米尔", "Vladimir", "CHAOS", False, 10, 5, 2, 8, ("4645",)),
        PlayerLiveInfo("e4", "索拉卡", "Soraka", "CHAOS", False, 10, 1, 2, 14, ("6617", "3065")),
        PlayerLiveInfo("e5", "金克丝", "Jinx", "CHAOS", False, 10, 3, 4, 2, ("3031",)),
    ]

    # 1. At 0 items, build_next_buy_plan keeps damage/core slot 1 but re-scores slots 2-4 with higher def_scale
    thr, recs0 = optimize_next_items(store, "62", (), 1400.0, (), (), heavy_ap_cc_heal, limit=8)
    assert thr.enemy_ap_ratio >= 0.65 and thr.enemy_cc_score >= 2.2 and thr.enemy_heal_score >= 1.8
    plan = build_next_buy_plan(store, "62", (), 1400.0, recs0, threat=thr, game_time=25.0)
    assert plan is not None
    assert len(plan.remaining_build_ids) >= 3
    assert any(iid in {"3156", "3053", "4401", "2504", "3065", "3139", "6609"} for iid in plan.remaining_build_ids[1:])

    # 2. At 1 item on melee non-crit AD bruiser vs heavy AP + CC + heal: 3053 & exempted tank MR appear, 6609 wins offensive GW slot ahead of 3033
    _, recs1 = optimize_next_items(store, "62", ("6333",), 3200.0, (), (), heavy_ap_cc_heal, limit=20)
    r1_ids = [r.item_id for r in recs1]
    assert "3053" in r1_ids
    assert any(mr_id in r1_ids for mr_id in ("4401", "2504", "3065"))
    assert "6609" in r1_ids and "3033" not in r1_ids
    assert r1_ids.index("6609") <= 3
    # Control without heavy enemy heal leaves higher-WR 3033 above 6609
    _, recs_no_enemy = optimize_next_items(store, "62", ("6333",), 3200.0, (), (), (), limit=20)
    assert "3033" in [r.item_id for r in recs_no_enemy]

    # 3. Reconciler locks slot 1 when >=800G components owned (3133=1050G toward 6333) while unlocking slots 2-5
    lock, rplan, trace = reconcile_match_build_plan_with_trace(
        store,
        ("3133",),
        ["6333", "6697", "6610", "3078"],
        "6333",
        list(plan.remaining_build_ids),
        allow_overhaul=False,
        hero_id="62",
        threat=thr,
    )
    lock_plain, rplan_plain = reconcile_match_build_plan(
        store,
        ("3133",),
        ["6333", "6697", "6610", "3078"],
        "6333",
        list(plan.remaining_build_ids),
        allow_overhaul=False,
        hero_id="62",
        threat=thr,
    )
    assert (lock, rplan) == (lock_plain, rplan_plain)
    assert lock == "6333" and rplan[0] == "6333"
    assert rplan[: len(plan.remaining_build_ids)] == list(plan.remaining_build_ids)
    assert any(iid in {"3156", "3053", "4401", "2504", "3065", "3139", "6609"} for iid in rplan[1:4])
    assert "6697" not in rplan[:4] and "6610" not in rplan[:4]
    assert trace["override_reason"] == "threat_counter_reorder"


def test_b4_team_comp_tf_vs_morde_low_wr_engage_tank_climb_and_ashe_ad(tmp_path: Path) -> None:
    assert "芮尔" in HIGH_CC_HEROES and "奥恩" in HIGH_CC_HEROES
    assert _hero_low_wr_penalty(0.47) == 0.0
    assert _hero_low_wr_penalty(0.46) > 0.0
    assert _hero_low_wr_penalty(0.44) - _hero_low_wr_penalty(0.455) > (_hero_low_wr_penalty(0.455) - _hero_low_wr_penalty(0.47))

    store = _build_synthetic_store(
        tmp_path,
        heroes={
            "99": {"name": "拉克丝", "title": "光辉女郎", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.05, "rank": 20},
            "103": {"name": "阿狸", "title": "九尾妖狐", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.05, "rank": 21},
            "236": {"name": "卢锡安", "title": "圣枪游侠", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.05, "rank": 22},
            "4": {"name": "崔斯特", "title": "卡牌大师", "games": 50000, "wins": 28200, "win_rate": 0.564, "pick_rate": 0.05, "rank": 2},
            "81": {"name": "伊泽瑞尔", "title": "探险家", "games": 50000, "wins": 25000, "win_rate": 0.50, "pick_rate": 0.05, "rank": 30},
            "82": {"name": "莫德凯撒", "title": "铁铠冥魂", "games": 50000, "wins": 22500, "win_rate": 0.450, "pick_rate": 0.03, "rank": 150},
            "526": {"name": "芮尔", "title": "镕铁少女", "games": 50000, "wins": 27200, "win_rate": 0.544, "pick_rate": 0.02, "rank": 8},
            "22": {"name": "艾希", "title": "寒冰射手", "games": 100000, "wins": 44000, "win_rate": 0.440, "pick_rate": 0.08, "rank": 160},
        },
        core_builds={
            "99": [{"items": ["6655", "4645"], "ordered": True, "games": 10000, "wins": 5200, "win": 0.52, "pick": 0.4}],
            "103": [{"items": ["6655", "4645"], "ordered": True, "games": 10000, "wins": 5200, "win": 0.52, "pick": 0.4}],
            "236": [{"items": ["3031", "6676"], "ordered": True, "games": 10000, "wins": 5200, "win": 0.52, "pick": 0.4}],
            "4": [{"items": ["6655", "4645"], "ordered": True, "games": 10000, "wins": 5640, "win": 0.564, "pick": 0.4}],
            "81": [{"items": ["3078", "3004"], "ordered": True, "games": 10000, "wins": 5000, "win": 0.50, "pick": 0.4}],
            "82": [{"items": ["3084", "3065", "2502"], "ordered": True, "games": 20000, "wins": 9000, "win": 0.45, "pick": 0.4}],
            "526": [{"items": ["3084", "2502", "3083"], "ordered": True, "games": 20000, "wins": 10880, "win": 0.544, "pick": 0.4}],
            "22": [
                {"items": ["4005", "3118", "4628"], "ordered": True, "games": 80000, "wins": 33600, "win": 0.42, "pick": 0.5},
                {"items": ["3153", "3085", "3031"], "ordered": True, "games": 20000, "wins": 9200, "win": 0.46, "pick": 0.2},
            ],
        },
        item_recs={h: {} for h in ("99", "103", "236", "4", "81", "82", "526", "22")},
    )

    # 1. Ashe (22) Mandate/Malignance poke trap must STILL classify as AD marksman
    assert classify_hero_role("22", store) == "AD"

    # 2. Replacing 56.4% TF (4) with 45.0% Juggernaut Mordekaiser (82) MUST be negative; Juggernaut NEVER emits 补前排开团
    comp_morde = analyze_champ_select_pool("4", ("99", "103", "236", "81", "4"), ("82",), store, goal_mode="climb")
    morde_delta, morde_reason = comp_morde.swap_deltas["82"]
    assert morde_delta < 0.0
    assert morde_reason == "补重装前排" and morde_reason != "补前排开团"
    assert comp_morde.best_swap is None

    # 3. Replacing low-WR slot with Engage Tank Rell (526) triggers 补前排开团
    comp_rell = analyze_champ_select_pool("4", ("99", "103", "236", "81", "4"), ("526",), store, goal_mode="climb")
    assert comp_rell.swap_deltas["526"][1] == "补前排开团"
    assert comp_rell.swap_deltas["526"][0] > 0.0

    # 4. Climb mode removes ceiling_bonus edge
    from hex_helper.scoring.team_comp import _HeroFeat

    hi_ceil = _HeroFeat("x1", "高上限", "AD", 0.50, False, False, 0.0, 6.5, False, 0.0)
    no_ceil = _HeroFeat("x2", "常规", "AD", 0.50, False, False, 0.0, 0.0, False, 0.0)
    assert _score_five((hi_ceil,), "climb") == _score_five((no_ceil,), "climb")
    assert _score_five((hi_ceil,), "fun") > _score_five((no_ceil,), "fun")


def test_b5_high_band_fallback_ui_and_950g_guardian_opening_visibility(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    store_no_high = _build_synthetic_store(
        tmp_path,
        heroes={
            "103": {"name": "阿狸", "title": "九尾妖狐", "games": 50000, "wins": 26000, "win_rate": 0.52, "pick_rate": 0.05, "rank": 20},
            "36": {"name": "蒙多医生", "title": "祖安狂人", "games": 40000, "wins": 21200, "win_rate": 0.53, "pick_rate": 0.04, "rank": 15},
            "236": {"name": "卢锡安", "title": "圣枪游侠", "games": 60000, "wins": 30600, "win_rate": 0.51, "pick_rate": 0.06, "rank": 25},
            "238": {"name": "劫", "title": "影流之主", "games": 50000, "wins": 25000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 35},
            "99": {"name": "拉克丝", "title": "光辉女郎", "games": 55000, "wins": 28600, "win_rate": 0.52, "pick_rate": 0.05, "rank": 22},
        },
        core_builds={
            "103": [{"items": ["6655", "4645"], "ordered": True, "games": 10000, "wins": 5300, "win": 0.53, "pick": 0.4}],
            "36": [{"items": ["3084", "3083"], "ordered": True, "games": 10000, "wins": 5300, "win": 0.53, "pick": 0.4}],
            "236": [{"items": ["3031", "3085"], "ordered": True, "games": 10000, "wins": 5100, "win": 0.51, "pick": 0.4}],
            "238": [{"items": ["6696", "6697"], "ordered": True, "games": 10000, "wins": 5100, "win": 0.51, "pick": 0.4}],
            "99": [{"items": ["6655", "4645"], "ordered": True, "games": 10000, "wins": 5200, "win": 0.52, "pick": 0.4}],
        },
        item_recs={h: {} for h in ("103", "36", "236", "238", "99")},
        with_high_band=False,
    )
    assert store_no_high.has_high_band() is False

    # 1. ChampSelectOverlay surfaces high-band fallback notice AND clarifies 阵容分
    ov = ChampSelectOverlay()
    cs = ChampSelectState(2400, "KIWI", True, "103", ("103", "36", "236", "99"), ("238",))
    ov.update_state(cs, store_no_high, data_band_mode="high")
    app.processEvents()
    assert "无前5%统计已回退全量" in ov.patch_lbl.text()
    assert "阵容分" in ov.team_score_lbl.text()
    assert "阵容分" in ov.best_five_hdr_lbl.text()
    ov.update_state(cs, store_no_high, data_band_mode="all")
    app.processEvents()
    assert "无前5%统计已回退全量" not in ov.patch_lbl.text()
    ov.close()

    # 2. EdgeBuildDrawer surfaces high-band fallback notice cleanly under high/blended
    drawer = EdgeBuildDrawer()
    drawer.set_data_band_status("blended", False)
    assert not drawer.band_fallback_lbl.isHidden()
    assert "无前5%统计" in drawer.band_fallback_lbl.text() and "全量" in drawer.band_fallback_lbl.text()
    drawer.set_data_band_status("blended", True)
    assert drawer.band_fallback_lbl.isHidden()
    drawer.close()

    # 3. 950G Guardian starter visibility across AP / TANK / AD-Crit / AD-Caster openings
    ap_hint = compute_aram_opening_buy_hint(store_no_high, "AP", "6655", (), 1400.0, 20.0)
    tank_hint = compute_aram_opening_buy_hint(store_no_high, "TANK", "3084", (), 1400.0, 20.0)
    crit_hint = compute_aram_opening_buy_hint(store_no_high, "AD", "3031", (), 1400.0, 20.0)
    leth_hint = compute_aram_opening_buy_hint(store_no_high, "AD", "6696", (), 1400.0, 20.0)
    assert "守护者法球" in ap_hint and "950G" in ap_hint and "遗失的章节" in ap_hint
    assert "守护者号角" in tank_hint and "950G" in tank_hint
    assert "守护者战锤" in crit_hint and "950G" in crit_hint
    assert "守护者之刃" in leth_hint and "950G" in leth_hint

    assert "2-5格可插队" in client_coach.COACH_SYSTEM_INSTRUCTION
