"""Regression & symmetry matrix for threat_analyzer, anti-heal policy & drawer override."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from hex_helper.bridge.protocol import CoachRequestPayload
from hex_helper.coach.gemini_coach import (
    _build_comp_summary,
    _classify_roster_player,
    build_high_snr_prompt_payload,
    ground_coach_advice,
)
from hex_helper.data.provider import DatasetDescriptor, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.matchup_optimizer import (
    _is_urgent_missing_threat_counter,
    analyze_matchup_threats,
    build_next_buy_plan,
    optimize_next_items,
    reconcile_match_build_plan,
)
from hex_helper.scoring.threat_analyzer import (
    HEAL_ITEM_IDS,
    SLOT1_COMPLETE_GW_IDS,
    compute_gw_item_adjustment,
    compute_gw_pressure,
    effective_component_credit_for_item,
    score_enemy_heal_contribution,
)
from hex_helper.ui.edge_drawer import EdgeBuildDrawer

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_STATIC = REPO_ROOT / "build" / "bundled_seed" / "static"
BUNDLED_NORMAL = REPO_ROOT / "build" / "bundled_seed" / "datasets" / "16.23" / "normal"


def _load_bundled_seed_store() -> DataStore:
    bundled_root = REPO_ROOT / "build" / "bundled_seed"
    if not (BUNDLED_STATIC / "ddragon_items.json").exists() or not (BUNDLED_NORMAL / "heroes.json").exists():
        pytest.skip("bundled_seed dataset not present in repo")
    static = StaticAssetsManager(bundled_root, fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False),
        BUNDLED_NORMAL,
    )
    return store


def _make_synthetic_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path, fetcher=lambda _u: b"{}")
    static.items = {
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100.0}, category="complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3500, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "6653": ItemStaticInfo("6653", "兰德里的折磨", 3000, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 70.0, "FlatHPPoolMod": 300.0}, category="complete_equipment"),
        "3165": ItemStaticInfo("3165", "莫雷洛秘典", 2850, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 75.0, "FlatHPPoolMod": 350.0}, "重伤", "complete_equipment", components=("3916", "1052"), has_grievous=True),
        "3916": ItemStaticInfo("3916", "湮灭宝珠", 800, ("SpellDamage",), {"FlatMagicDamageMod": 25.0}, "重伤", "component", has_grievous=True),
        "1052": ItemStaticInfo("1052", "增幅典籍", 400, ("SpellDamage",), {"FlatMagicDamageMod": 20.0}, category="component"),
        "3108": ItemStaticInfo("3108", "恶魔法典", 850, ("SpellDamage",), {"FlatMagicDamageMod": 35.0}, category="component"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, "重伤", "complete_equipment", has_grievous=True),
        "3123": ItemStaticInfo("3123", "死刑宣告", 800, ("Damage",), {"FlatPhysicalDamageMod": 15.0}, "重伤", "component", has_grievous=True),
        "6609": ItemStaticInfo("6609", "炼金朋克链锯剑", 3000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 45.0, "FlatHPPoolMod": 450.0}, "重伤", "complete_equipment", has_grievous=True),
        "3075": ItemStaticInfo("3075", "荆棘之甲", 2450, ("Health", "Armor"), {"FlatHPPoolMod": 150.0, "FlatArmorMod": 75.0}, "重伤", "complete_equipment", has_grievous=True),
        "3076": ItemStaticInfo("3076", "棘刺背心", 800, ("Armor",), {"FlatArmorMod": 30.0}, "重伤", "component", has_grievous=True),
        "3111": ItemStaticInfo("3111", "水银之靴", 1250, ("Boots", "SpellBlock"), {"FlatSpellBlockMod": 20.0}, category="boots"),
        "3147": ItemStaticInfo("3147", "幽魂面具", 1300, ("Health", "SpellDamage"), {"FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 30.0}, category="component"),
        "6697": ItemStaticInfo("6697", "亵渎九头蛇", 3200, ("Damage",), {"FlatPhysicalDamageMod": 55.0}, category="complete_equipment"),
        "3142": ItemStaticInfo("3142", "幽梦之灵", 2800, ("Damage",), {"FlatPhysicalDamageMod": 55.0}, category="complete_equipment"),
        "3153": ItemStaticInfo("3153", "破败王者之刃", 3200, ("Damage", "LifeSteal"), {"FlatPhysicalDamageMod": 40.0, "PercentLifeStealMod": 0.1}, category="complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, category="complete_equipment"),
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("Health", "SpellDamage", "ManaRegen"), {"FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 25.0}, category="complete_equipment"),
        "2139": ItemStaticInfo("2139", "巫术合剂", 500, ("Consumable",), {}, category="consumable"),
    }
    static.hero_cn_names = {"99": "拉克丝", "103": "阿狸", "112": "维克托", "238": "劫", "141": "凯隐", "57": "茂凯", "517": "塞拉斯", "16": "索拉卡", "36": "蒙多医生"}
    static.hero_aliases = {"99": "Lux", "103": "Ahri", "112": "Viktor", "238": "Zed", "141": "Kayn", "57": "Maokai", "517": "Sylas", "16": "Soraka", "36": "DrMundo"}
    ds_dir = tmp_path / "ds"
    ds_dir.mkdir(parents=True, exist_ok=True)
    (ds_dir / "meta.json").write_text(json.dumps({"patch": "16.23", "mode": "normal"}), encoding="utf-8")
    (ds_dir / "heroes.json").write_text(
        json.dumps({"99": {"name": "拉克丝", "games": 10000, "wins": 5200, "win_rate": 0.52}}),
        encoding="utf-8",
    )
    (ds_dir / "augments.json").write_text(json.dumps({}), encoding="utf-8")
    (ds_dir / "hero_augments.json").write_text(json.dumps({"99": {}}), encoding="utf-8")
    (ds_dir / "core_builds.json").write_text(
        json.dumps({"99": [{"items": ["6655", "4645", "3089"], "ordered": True, "games": 4000, "wins": 2200, "win_rate": 0.55, "pick_rate": 0.45}]}),
        encoding="utf-8",
    )
    (ds_dir / "hero_item_recommendations.json").write_text(
        json.dumps(
            {
                "99": {
                    "6655": {"games": 8000, "wins": 4240, "win_rate": 0.53},
                    "4645": {"games": 6500, "wins": 3510, "win_rate": 0.54},
                    "3089": {"games": 5000, "wins": 2750, "win_rate": 0.55},
                    "3165": {"games": 3000, "wins": 1410, "win_rate": 0.47},
                }
            }
        ),
        encoding="utf-8",
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False), ds_dir)
    return store


def test_heal_item_ids_ddragon_integrity() -> None:
    """Verify HEAL_ITEM_IDS contains only valid DDragon sustain items (no 3111 boots / 3147 Guise)."""
    assert "3111" not in HEAL_ITEM_IDS
    assert "3147" not in HEAL_ITEM_IDS
    items_file = BUNDLED_STATIC / "ddragon_items.json"
    if not items_file.exists():
        pytest.skip("bundled ddragon_items.json missing")
    raw = json.loads(items_file.read_text(encoding="utf-8"))
    data = raw.get("data", raw)
    for iid in HEAL_ITEM_IDS:
        assert iid in data, f"HEAL_ITEM_IDS missing from DDragon: {iid}"
        tags = set(data[iid].get("tags") or ())
        assert "Boots" not in tags, f"Boot item leaked into HEAL_ITEM_IDS: {iid}"


def test_bundled_1623_slot1_mages_never_push_morello_against_high_heal() -> None:
    """On 0 completed items, Ahri/Lux/Viktor must NEVER recommend 3165 first; emit 3916 hint instead."""
    store = _load_bundled_seed_store()
    enemies = [
        PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 6, 1, 1, 5, ("6617",)),
        PlayerLiveInfo("e2", "蒙多医生", "DrMundo", "CHAOS", False, 6, 2, 1, 3, ("3065",)),
    ]
    for hid in ("103", "99", "112"):
        threat, recs = optimize_next_items(store, hid, (), 1400.0, (), (), enemies, limit=4)
        assert threat.enemy_heal_score >= 2.2
        assert recs
        assert recs[0].item_id not in SLOT1_COMPLETE_GW_IDS
        assert recs[0].item_id not in ("3916", "3123")
        plan = build_next_buy_plan(store, hid, (), 1400.0, recs, threat=threat)
        assert plan is not None
        assert plan.target.item_id not in SLOT1_COMPLETE_GW_IDS
        assert plan.early_gw_component_id == "3916"
        assert "湮灭宝珠" in plan.early_gw_component_hint


def test_negative_matrix_boots_guise_and_burst_offhealer_builds(tmp_path: Path) -> None:
    """3x Mercury Treads + 2x Haunting Guise + Lethality Kayn + AP Maokai + burst Sylas must NOT trigger GW."""
    store = _make_synthetic_store(tmp_path)
    enemies = [
        PlayerLiveInfo("e1", "凯隐", "Kayn", "CHAOS", False, 11, 4, 2, 3, ("6697", "3142", "3111")),
        PlayerLiveInfo("e2", "茂凯", "Maokai", "CHAOS", False, 11, 2, 3, 6, ("6653", "4645", "3147")),
        PlayerLiveInfo("e3", "塞拉斯", "Sylas", "CHAOS", False, 11, 3, 2, 4, ("6655", "4645", "3111", "3147")),
        PlayerLiveInfo("e4", "劫", "Zed", "CHAOS", False, 11, 2, 2, 1, ("3142", "3111")),
    ]
    threat, recs = optimize_next_items(store, "99", ("6655",), 3200.0, (), (), enemies, limit=4)
    assert threat.enemy_heal_score < 1.25
    assert recs[0].item_id != "3165"

    # Also verify single- truths match in gemini_coach roster summary
    coach_e1 = _classify_roster_player({"champion": "凯隐", "items": ["亵渎九头蛇", "幽梦之灵", "水银之靴"]}, store, {"亵渎九头蛇": "6697", "幽梦之灵": "3142", "水银之靴": "3111"})
    direct_score, _ = score_enemy_heal_contribution(store, champion_name="凯隐", item_ids=("6697", "3142", "3111"))
    assert coach_e1["heal_score"] == pytest.approx(direct_score, abs=1e-6)
    assert direct_score < 0.5


def test_holding_800g_oblivion_orb_does_not_rush_morello_early(tmp_path: Path) -> None:
    """Holding 3916 in slots 0-2 must NOT trigger >=700G rush bonus or lock switch to 3165."""
    store = _make_synthetic_store(tmp_path)
    enemies = [
        PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 11, 2, 1, 8, ("6617",)),
        PlayerLiveInfo("e2", "蒙多医生", "DrMundo", "CHAOS", False, 11, 3, 1, 4, ("3065",)),
    ]
    # 1 completed item + 800G 3916 in bag
    assert effective_component_credit_for_item(store, "3165", ("6655", "3916"), 1, 800) == 0
    # Once player buys extra 400G Amplifying Tome (total 1200G), remaining credit is 400G (<700G), still not rushed
    assert effective_component_credit_for_item(store, "3165", ("6655", "3916", "1052"), 1, 1200) == 400
    # Once 3+ completed items are owned, 800G credit counts normally to finish Morello
    assert effective_component_credit_for_item(store, "3165", ("6655", "4645", "3089", "3916"), 3, 800) == 800

    _, recs_early = optimize_next_items(store, "99", ("6655", "3916"), 2500.0, (), (), enemies, limit=4)
    assert recs_early[0].item_id != "3165"
    new_lock, _ = reconcile_match_build_plan(
        store,
        ("6655", "3916"),
        ["4645", "3089"],
        "4645",
        ["4645", "3165", "3089"],
    )
    assert new_lock == "4645"

    # At 3 completed items, 3916 upgrades naturally to 3165
    _, recs_late = optimize_next_items(store, "99", ("6655", "4645", "3089", "3916"), 2200.0, (), (), enemies, limit=4)
    assert recs_late[0].item_id == "3165"


def test_continuous_rolling_gw_curve_and_ally_coverage_tiers(tmp_path: Path) -> None:
    """Verify monotonic smooth rolling GW curve (no step cliff) and active/passive ally coverage tiers."""
    store = _make_synthetic_store(tmp_path)
    vals = [
        compute_gw_item_adjustment(
            item_id="3165",
            hero_id="99",
            my_items=("6655", "4645"),
            my_gold=2900.0,
            owned_complete_count=2,
            enemy_heal_score=h,
            ally_has_active_grievous=False,
            ally_only_passive_grievous=False,
            enemy_backline_heal_count=1,
            is_non_crit_ad_bruiser=False,
            eff_def_scale=1.0,
            fun_def_mult=1.0,
            extra_non_gw_credit=0,
        ).pos_delta
        for h in (1.20, 1.50, 1.80, 2.20, 2.80, 3.40)
    ]
    assert vals[0] == 0.0
    assert 0.0 < vals[1] < vals[2] < vals[3] < vals[4] < vals[5] <= 6.0
    assert compute_gw_pressure(1.5) < compute_gw_pressure(2.0) < compute_gw_pressure(3.0)

    # Easy AOE applier (Lux 99) gets higher GW priority than single-target burst (Zed 238) on 1 item
    lux_adj = compute_gw_item_adjustment(
        item_id="3165", hero_id="99", my_items=("6655",), my_gold=2000.0,
        owned_complete_count=1, enemy_heal_score=2.4, ally_has_active_grievous=False,
        ally_only_passive_grievous=False, enemy_backline_heal_count=1, is_non_crit_ad_bruiser=False,
        eff_def_scale=1.0, fun_def_mult=1.0, extra_non_gw_credit=0,
    ).pos_delta
    zed_adj = compute_gw_item_adjustment(
        item_id="3033", hero_id="238", my_items=("6697",), my_gold=2000.0,
        owned_complete_count=1, enemy_heal_score=2.4, ally_has_active_grievous=False,
        ally_only_passive_grievous=False, enemy_backline_heal_count=1, is_non_crit_ad_bruiser=False,
        eff_def_scale=1.0, fun_def_mult=1.0, extra_non_gw_credit=0,
    ).pos_delta
    assert lux_adj > zed_adj > 0.0

    # 6-digit Mayhem ally active GW (223165) counts as active GW coverage
    enemies = [PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 11, 2, 1, 9, ("6617",)), PlayerLiveInfo("e2", "蒙多医生", "DrMundo", "CHAOS", False, 11, 3, 2, 4, ("3065",))]
    allies_6digit = [PlayerLiveInfo("a1", "阿狸", "Ahri", "ORDER", False, 11, 4, 2, 8, ("223165",))]
    thr_6d = analyze_matchup_threats(store, allies_6digit, enemies)
    assert thr_6d.ally_has_active_grievous is True
    assert thr_6d.ally_only_passive_grievous is False

    # Ally with only Thornmail (3075) vs Soraka sets ally_only_passive_grievous=True
    allies_thorn = [PlayerLiveInfo("a1", "茂凯", "Maokai", "ORDER", False, 11, 1, 2, 9, ("3075",))]
    thr_th = analyze_matchup_threats(store, allies_thorn, enemies)
    assert thr_th.ally_has_active_grievous is False
    assert thr_th.ally_only_passive_grievous is True
    assert thr_th.enemy_backline_heal_count >= 1


def test_slot1_urgent_override_and_ground_coach_advice_reject_gw(tmp_path: Path) -> None:
    """Slot 1 urgent override and ground_coach_advice must block complete GW at 0 completed items and when suppressed."""
    store = _make_synthetic_store(tmp_path)
    enemies = [
        PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 6, 2, 1, 8, ("6617",)),
        PlayerLiveInfo("e2", "蒙多医生", "DrMundo", "CHAOS", False, 6, 3, 1, 3, ("3065",)),
    ]
    thr = analyze_matchup_threats(store, (), enemies)
    # 0 completed items -> 3165 must NEVER override slot-1 lock 6655
    assert _is_urgent_missing_threat_counter("3165", "6655", thr, eff_lock_credit=0, owned_complete_count=0) is False
    # 1 completed item -> allowed when heal threat active and no ally active GW
    assert _is_urgent_missing_threat_counter("3165", "4645", thr, eff_lock_credit=0, owned_complete_count=1) is True

    # ground_coach_advice drops 3165 at slot 1 (0 complete)
    req_slot1 = CoachRequestPayload(
        request_id="req-gw-slot1",
        timestamp="ts",
        dataset_patch="26.23",
        trigger_reason="game_start",
        my_hero={"hero_id": "99", "name": "拉克丝", "items": [], "gold": 1400},
        committed_build_plan={"owned_complete": [], "local_hard_guards": {"forbid_slot1": ["3089", "3165"]}},
    )
    adv_slot1 = ground_coach_advice(
        {
            "next_items": [
                {"item_id": "3165", "name": "莫雷洛秘典", "priority": "下件必出", "reason": "敌高回复"},
                {"item_id": "6655", "name": "卢登的伙伴", "priority": "次选", "reason": "清线核心"},
            ],
            "build_path": ["莫雷洛秘典", "卢登的伙伴", "影焰"],
            "tactical_summary": "拉扯输出",
            "opening_brief": {"enemy_threat": "双回复", "augment_goal": "法术", "opening_buy": "遗失"},
        },
        req_slot1,
        store,
    )
    assert adv_slot1.next_items[0].item_id == "6655"
    assert adv_slot1.build_path[0] == "卢登的伙伴"

    # ground_coach_advice strips all GW under suppress override and falls back to local_engine_top_items
    req_supp = CoachRequestPayload(
        request_id="req-gw-suppress",
        timestamp="ts",
        dataset_patch="26.23",
        trigger_reason="gw_override_changed",
        my_hero={"hero_id": "99", "name": "拉克丝", "items": ["卢登的伙伴"], "gold": 2900},
        committed_build_plan={"owned_complete": ["卢登的伙伴"], "local_hard_guards": {"gw_override": "suppress"}},
        local_engine_top_items=[{"item_id": "4645", "name": "影焰", "price": 3200}],
    )
    adv_supp = ground_coach_advice(
        {
            "next_items": [{"item_id": "3165", "name": "莫雷洛秘典", "priority": "下件必出", "reason": "重伤"}],
            "build_path": ["莫雷洛秘典", "影焰"],
            "next_augment_goal": "",
            "tactical_summary": "打爆发",
            "swap_sell_id": "",
        },
        req_supp,
        store,
    )
    assert adv_supp.next_items[0].item_id == "4645"
    assert "莫雷洛秘典" not in adv_supp.build_path

    # High-SNR payload keeps gw_override and comp_summary reflects suppress cleanly
    slim = build_high_snr_prompt_payload(req_supp, store)
    assert slim["committed_build_plan"]["local_hard_guards"]["gw_override"] == "suppress"
    comp = _build_comp_summary(
        {
            "role": "AP",
            "has_gw": False,
            "has_active_gw": False,
            "has_passive_gw": False,
            "has_shield_break": False,
        },
        [],
        [
            {
                "role": "AP",
                "ad_power": 0,
                "ap_power": 100,
                "heal_score": 3.0,
                "is_backline_healer": True,
                "shield_score": 0,
                "has_snowball": False,
                "kills": 3,
                "deaths": 1,
                "assists": 2,
                "name": "索拉卡",
            }
        ],
        [],
        gw_override="suppress",
    )
    assert "缺重伤" not in comp
    assert "标记免出重伤" in comp


def test_drawer_three_state_gw_override_and_early_hint(tmp_path: Path, monkeypatch) -> None:
    """Verify drawer 3-state button cycling (auto -> force -> suppress -> auto) & early 800G hint label."""
    app = QApplication.instance() or QApplication([])

    class _FakeScreen:
        def geometry(self) -> QRect:
            return QRect(0, 0, 1920, 1080)

        def devicePixelRatio(self) -> float:  # noqa: N802
            return 1.0

    fake_scr = _FakeScreen()
    monkeypatch.setattr(EdgeBuildDrawer, "_active_screen", lambda self: fake_scr)
    monkeypatch.setattr(QGuiApplication, "screenAt", staticmethod(lambda _pt: fake_scr))
    store = _make_synthetic_store(tmp_path)
    cycles: list[str] = []
    drawer = EdgeBuildDrawer(on_cycle_gw_override=lambda m: cycles.append(m))
    try:
        drawer.set_expanded(True)
        drawer.show()
        assert drawer.gw_override_btn.text() == "重伤:自动"

        drawer.gw_override_btn.click()
        assert cycles[-1] == "force"
        assert drawer.gw_override_btn.text() == "重伤:急需"

        drawer.gw_override_btn.click()
        assert cycles[-1] == "suppress"
        assert drawer.gw_override_btn.text() == "重伤:免出"

        drawer.gw_override_btn.click()
        assert cycles[-1] == "auto"
        assert drawer.gw_override_btn.text() == "重伤:自动"

        enemies = [
            PlayerLiveInfo("e1", "索拉卡", "Soraka", "CHAOS", False, 6, 2, 1, 5, ("6617",)),
            PlayerLiveInfo("e2", "蒙多医生", "DrMundo", "CHAOS", False, 6, 2, 1, 3, ("3065",)),
        ]
        thr, recs = optimize_next_items(store, "99", (), 1400.0, (), (), enemies, limit=4)
        plan = build_next_buy_plan(store, "99", (), 1400.0, recs, threat=thr)
        drawer.refresh_match_view(store, "99", (), (), 1400.0, thr, recs, next_plan=plan)
        app.processEvents()
        assert not drawer.early_gw_hint_lbl.isHidden()
        assert "湮灭宝珠" in drawer.early_gw_hint_lbl.text()

        # Reset for new match hides early hint & resets button
        drawer.set_gw_override_mode("auto")
        assert drawer.gw_override_btn.text() == "重伤:自动"
    finally:
        drawer.close()
        app.processEvents()
