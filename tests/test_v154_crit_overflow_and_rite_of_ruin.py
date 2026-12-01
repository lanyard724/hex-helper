"""Tests for HexHelper v1.5.4 Crit-Overflow guard, Rite of Ruin (3430) AD support, and non-transformative augment gating."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from hex_helper.bridge.protocol import CoachRequestPayload
from hex_helper.coach.gemini_coach import (
    _build_profile_scoped_glossary,
    _is_item_profile_compatible,
    build_high_snr_prompt_payload,
)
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
from hex_helper.scoring.build_synergy import estimate_committed_item_crit_chance
from hex_helper.scoring.matchup_optimizer import (
    _is_item_off_active_profile,
    build_next_buy_plan,
    compute_crit_overflow_item_penalty,
    optimize_next_items,
    reconcile_match_build_plan_with_trace,
)

LIVE_CACHE_ROOT = Path(os.environ.get("LOCALAPPDATA", r"C:\Users\Administrator\AppData\Local")) / "HexHelper" / "cache"
LIVE_1623_NORMAL = LIVE_CACHE_ROOT / "datasets" / "16.23" / "normal"


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _load_live_1623_store() -> DataStore:
    static = StaticAssetsManager(LIVE_CACHE_ROOT)
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.23",
            mode="normal",
            mode_label="常规",
            path="patches/16.23/normal",
            snapshot_at="test",
            bands=False,
        ),
        LIVE_1623_NORMAL,
    )
    return store


def _make_crit_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "3032": ItemStaticInfo("3032", "育恩塔尔荒野箭", 3000, ("Damage", "AttackSpeed", "CriticalStrike"), {"FlatPhysicalDamageMod": 50.0, "PercentAttackSpeedMod": 0.45, "FlatCritChanceMod": 0.0}, category="complete_equipment"),
        "3430": ItemStaticInfo("3430", "毁坏仪式", 3000, ("SpellDamage", "CriticalStrike"), {"FlatMagicDamageMod": 50.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "6333": ItemStaticInfo("6333", "死亡之舞", 3300, ("Damage", "Armor"), {"FlatPhysicalDamageMod": 60.0, "FlatArmorMod": 50.0}, category="complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3400, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3046": ItemStaticInfo("3046", "幻影之舞", 2650, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.65, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3086": ItemStaticInfo("3086", "狂热", 1200, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.16, "FlatCritChanceMod": 0.15}, category="component"),
        "3036": ItemStaticInfo("3036", "多米尼克领主的致意", 3000, ("Damage", "ArmorPenetration", "CriticalStrike"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3033": ItemStaticInfo("3033", "凡性的提醒", 3200, ("Damage", "ArmorPenetration", "CriticalStrike"), {"FlatPhysicalDamageMod": 35.0, "FlatCritChanceMod": 0.25}, category="complete_equipment", has_grievous=True),
        "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {"FlatMagicDamageMod": 130.0}, category="complete_equipment"),
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage", "Mana"), {"FlatMagicDamageMod": 100.0}, category="complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"),
        "3085": ItemStaticInfo("3085", "卢安娜的飓风", 2650, ("AttackSpeed", "CriticalStrike"), {"PercentAttackSpeedMod": 0.40, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
        "3078": ItemStaticInfo("3078", "三相之力", 3333, ("Damage", "Health", "AttackSpeed"), {"FlatPhysicalDamageMod": 36.0, "FlatHPPoolMod": 333.0}, category="complete_equipment"),
        "3071": ItemStaticInfo("3071", "黑色切割者", 3000, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "3153": ItemStaticInfo("3153", "破败王者之刃", 3200, ("Damage", "AttackSpeed", "LifeSteal"), {"FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.25}, category="complete_equipment"),
        "3072": ItemStaticInfo("3072", "饮血剑", 3400, ("Damage", "LifeSteal"), {"FlatPhysicalDamageMod": 80.0}, category="complete_equipment"),
        "3156": ItemStaticInfo("3156", "玛莫提乌斯之噬", 3100, ("Damage", "SpellBlock"), {"FlatPhysicalDamageMod": 60.0, "FlatSpellBlockMod": 40.0}, category="complete_equipment"),
        "3026": ItemStaticInfo("3026", "守护天使", 3200, ("Damage", "Armor"), {"FlatPhysicalDamageMod": 55.0, "FlatArmorMod": 45.0}, category="complete_equipment"),
        "6673": ItemStaticInfo("6673", "不朽盾弓", 3000, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 55.0, "FlatCritChanceMod": 0.25}, category="complete_equipment"),
    }
    static.champions_by_id = {"157": "亚索", "777": "永恩", "222": "金克丝"}
    static.champion_aliases = {"157": "Yasuo", "777": "Yone", "222": "Jinx"}
    static.augment_map = {
        "3078": AugmentInfo("3078", "鼓声暴起，低音轰鸣", "gold", ""),
        "1047": AugmentInfo("1047", "关键暴击", "gold", ""),
        "1336": AugmentInfo("1336", "升级：无尽之刃", "prismatic", ""),
    }
    ds_dir = tmp_path / "ds_crit"
    _write_json(
        ds_dir / "heroes.json",
        {
            "157": {"name": "亚索", "title": "疾风剑豪", "games": 200, "wins": 104, "win_rate": 0.52, "pick_rate": 0.06, "rank": 5},
            "777": {"name": "永恩", "title": "封魔剑魂", "games": 200, "wins": 104, "win_rate": 0.52, "pick_rate": 0.06, "rank": 7},
            "222": {"name": "金克丝", "title": "暴走萝莉", "games": 200, "wins": 104, "win_rate": 0.52, "pick_rate": 0.06, "rank": 6},
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "157": {
                "3032": {"games": 120, "wins": 68, "win_rate": 0.57},
                "3430": {"games": 110, "wins": 63, "win_rate": 0.57},
                "6333": {"games": 100, "wins": 56, "win_rate": 0.56},
                "3031": {"games": 95, "wins": 52, "win_rate": 0.55},
                "3153": {"games": 85, "wins": 45, "win_rate": 0.53},
                "3046": {"games": 80, "wins": 44, "win_rate": 0.55},
                "3036": {"games": 60, "wins": 33, "win_rate": 0.55},
                "3033": {"games": 60, "wins": 32, "win_rate": 0.53},
            },
            "777": {
                "3032": {"games": 120, "wins": 68, "win_rate": 0.57},
                "3430": {"games": 110, "wins": 63, "win_rate": 0.57},
                "6333": {"games": 100, "wins": 56, "win_rate": 0.56},
                "3031": {"games": 95, "wins": 52, "win_rate": 0.55},
            },
            "222": {
                "3032": {"games": 120, "wins": 66, "win_rate": 0.55},
                "3085": {"games": 110, "wins": 60, "win_rate": 0.55},
                "3031": {"games": 100, "wins": 56, "win_rate": 0.56},
                "3046": {"games": 80, "wins": 42, "win_rate": 0.52},
            },
        },
    )
    _write_json(
        ds_dir / "core_builds.json",
        {
            "157": [
                {"items": ["3032", "3430", "3046", "6333"], "ordered": True, "games": 80, "wins": 48, "win": 0.60, "pick": 0.40},
            ],
            "777": [
                {"items": ["3032", "3430", "6333"], "ordered": True, "games": 80, "wins": 47, "win": 0.59, "pick": 0.40},
            ],
            "222": [
                {"items": ["3032", "3085", "3031"], "ordered": True, "games": 80, "wins": 47, "win": 0.59, "pick": 0.40},
            ],
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False), ds_dir)
    return store


def test_3430_allowed_on_ad_while_pure_ap_blocked_and_glossary_scoped(tmp_path: Path) -> None:
    store = _make_crit_store(tmp_path)
    assert _is_item_off_active_profile(store, "3430", "AD") is False
    assert _is_item_profile_compatible(store, "3430", "AD") is True
    for ap_only in ("3089", "6655", "4645"):
        assert _is_item_off_active_profile(store, ap_only, "AD") is True
        assert _is_item_profile_compatible(store, ap_only, "AD") is False

    for hid, hname, expect_3430 in (("157", "亚索", True), ("777", "永恩", True), ("222", "金克丝", False)):
        req = CoachRequestPayload(
            request_id="req-g",
            trigger_reason="death_recall",
            timestamp="",
            dataset_patch="16.23",
            my_hero={"hero_id": hid, "name": hname, "items": []},
            committed_build_plan={"selected_archetype": "AD"},
        )
        glossary = _build_profile_scoped_glossary(
            req=req,
            store=store,
            hid=hid,
            profile="AD",
            inv_status={"status": "building", "has_tier2_boots": False},
            owned_complete_ids=set(),
            local_top_ids=set(),
            include_sig_hint=True,
        )
        assert ("3430" in glossary) is expect_3430


def test_crit_overflow_penalty_exemptions_and_early_yuntal(tmp_path: Path) -> None:
    store = _make_crit_store(tmp_path)
    # 1. Early Yun Tal (< 300s) + Rite of Ruin on Yasuo already counts 100% committed crit
    crit_committed = estimate_committed_item_crit_chance(store, "157", ("3032", "3430"), ())
    assert crit_committed == pytest.approx(1.0)

    # 2. 3046 phantom dancer penalized heavily & omitted from top-4 and build_next_buy_plan padding
    enemies = [PlayerLiveInfo("e1", "拉克丝", "Lux", "CHAOS", False, 11, 2, 2, 4, ("6655",))]
    threat, recs = optimize_next_items(store, "157", ("3032", "3430", "6333"), 3500.0, [], [], enemies, limit=4, game_time=240.0)
    assert "3046" not in [r.item_id for r in recs]
    assert "3031" in [r.item_id for r in recs]

    threat2, recs2 = optimize_next_items(store, "157", ("3032", "3430"), 3500.0, [], [], enemies, limit=4, game_time=240.0)
    plan = build_next_buy_plan(store, "157", ("3032", "3430"), 3500.0, recs2, threat=threat2, game_time=240.0)
    assert plan is not None
    assert "3046" not in plan.remaining_build_ids

    # 3. Direct penalty checks: 3046 <= -5.5, 3031 == 0.0, 3036/3033 exempted (-0.8) when needed
    pen_pd, sc_pd, sp_pd, _ = compute_crit_overflow_item_penalty(store, "3046", "157", ("3032", "3430", "6333"))
    assert pen_pd <= -5.5 and sc_pd and sp_pd
    pen_ie, _, _, _ = compute_crit_overflow_item_penalty(store, "3031", "157", ("3032", "3430", "6333"))
    assert pen_ie == 0.0
    pen_ldr, _, _, _ = compute_crit_overflow_item_penalty(
        store, "3036", "157", ("3032", "3430", "6333"), has_high_armor_tank=True
    )
    assert pen_ldr == pytest.approx(-0.8)
    pen_mr, _, _, _ = compute_crit_overflow_item_penalty(
        store, "3033", "157", ("3032", "3430", "6333"), is_active_gw_counter=True
    )
    assert pen_mr == pytest.approx(-0.8)

    # 4. Coach payload reports 100% crit on build planning trigger
    req = CoachRequestPayload(
        request_id="req-c",
        trigger_reason="death_recall",
        timestamp="",
        dataset_patch="16.23",
        my_hero={"hero_id": "157", "name": "亚索", "items": ["育恩塔尔荒野箭", "毁坏仪式"], "game_time_s": 240.0},
    )
    payload = build_high_snr_prompt_payload(req, store)
    assert payload["my_hero"]["crit_chance_pct"] == 100


def test_jinx_1047_and_upgrade_ie_1336_handling_and_synthetic_no_overfilter(tmp_path: Path) -> None:
    store = _make_crit_store(tmp_path)
    # Jinx (222) + Key Crit 1047 (50%) + 2 crit items (3032 + 3085 = 50%) -> 100%
    pen_no_upg, _, _, _ = compute_crit_overflow_item_penalty(
        store, "3046", "222", ("3032", "3085"), ("1047",)
    )
    assert pen_no_upg <= -5.5

    # Owning Upgrade: Infinity Edge (1336) converts overflow crit -> light -1.0 discount
    pen_upg, sc_upg, _, _ = compute_crit_overflow_item_penalty(
        store, "3046", "222", ("3032", "3085"), ("1047", "1336")
    )
    assert pen_upg == pytest.approx(-1.0) and sc_upg is False

    # Synthetic small fixture must NOT strip 3078 non-transformative core_items
    sp = get_special_augment_db().resolve_for_hero(store, "3078", "157")
    assert sp is not None and len(sp.core_items) > 0


def test_stale_full_crit_lock_cleanup_and_1200g_protection(tmp_path: Path) -> None:
    store = _make_crit_store(tmp_path)
    new_lock, new_plan, trace = reconcile_match_build_plan_with_trace(
        store,
        my_items=("3032", "3430"),
        committed_plan=["3046", "6333"],
        locked_next_item="3046",
        proposed_ids=["3031", "6333"],
        allow_overhaul=False,
        hero_id="157",
        active_profile="AD",
    )
    assert new_lock != "3046"
    assert "3046" not in new_plan
    assert trace["override_reason"] == "crit_overflow_cleanup"

    # With >= 1200G component credit in 3046 (simulate via item with components >= 1200G), preserve lock
    store.static.items["3046"] = ItemStaticInfo(
        "3046",
        "幻影之舞",
        2650,
        ("AttackSpeed", "CriticalStrike"),
        {"PercentAttackSpeedMod": 0.65, "FlatCritChanceMod": 0.25},
        components=("3086",),
        category="complete_equipment",
    )
    kept_lock, _, kept_trace = reconcile_match_build_plan_with_trace(
        store,
        my_items=("3032", "3430", "3086"),
        committed_plan=["3046", "6333"],
        locked_next_item="3046",
        proposed_ids=["3031", "6333"],
        allow_overhaul=False,
        hero_id="157",
        active_profile="AD",
    )
    assert kept_lock == "3046"
    assert kept_trace["override_reason"] != "crit_overflow_cleanup"


@pytest.mark.skipif(not LIVE_1623_NORMAL.exists(), reason="Local 16.23/normal dataset not present")
def test_live_1623_yasuo_yone_and_3078_hero_gating() -> None:
    store = _load_live_1623_store()
    enemies = [PlayerLiveInfo("e1", "拉克丝", "Lux", "CHAOS", False, 11, 2, 2, 4, ("6655",))]

    # 1. Yasuo (157) + aug=3078 at 0 items -> 3032 & 3430 Top 2, 6333 not #1
    _, recs0 = optimize_next_items(store, "157", (), 3200.0, ["3078"], [], enemies, limit=4)
    assert recs0[0].item_id in ("3032", "3430")
    assert set(r.item_id for r in recs0[:2]) == {"3032", "3430"}
    assert recs0[0].item_id != "6333"

    # 2. Yasuo owning 3032 + 6333 -> 3430 #1, fighter items 3078/3071/6610/3161 absent from 3078 core & Top 4
    sp_yasuo = get_special_augment_db().resolve_for_hero(store, "3078", "157")
    assert sp_yasuo is not None
    for fighter_id in ("3078", "3071", "6610", "3161"):
        assert fighter_id not in sp_yasuo.core_items
    _, recs2 = optimize_next_items(store, "157", ("3032", "6333"), 3200.0, ["3078"], [], enemies, limit=4)
    assert recs2[0].item_id == "3430"
    for fighter_id in ("3078", "3071", "6610", "3161"):
        assert fighter_id not in [r.item_id for r in recs2]

    # 3. reconcile with locked 3430 retains 3430 without profile_drift_cleanup
    kept_lock, _, trace = reconcile_match_build_plan_with_trace(
        store,
        my_items=("3032", "6333"),
        committed_plan=["3430", "3031"],
        locked_next_item="3430",
        proposed_ids=["3031"],
        allow_overhaul=False,
        hero_id="157",
        active_profile="AD",
    )
    assert kept_lock == "3430"
    assert trace["override_reason"] != "profile_drift_cleanup"

    # 4. Yone (777) keeps 3430 and drops 3046/6673 once at full crit
    _, yone_full = optimize_next_items(store, "777", ("3032", "3430"), 3400.0, [], [], enemies, limit=4)
    assert "3046" not in [r.item_id for r in yone_full]
    assert "6673" not in [r.item_id for r in yone_full]

    # 5. Non-transformative 3078 gate keeps fighter items on Jax/Darius/Fiora, strips on Yasuo/Yone/Jinx
    for bruiser_id in ("24", "122", "114"):
        sp_b = get_special_augment_db().resolve_for_hero(store, "3078", bruiser_id)
        assert sp_b is not None and len(sp_b.core_items) >= 1
    for crit_carry in ("157", "777", "222"):
        sp_c = get_special_augment_db().resolve_for_hero(store, "3078", crit_carry)
        assert sp_c is not None
        assert "3071" not in sp_c.core_items and "3078" not in sp_c.core_items
