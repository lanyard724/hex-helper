"""Tests for HexHelper v1.5.4 Yuumi (350) Circle-of-Death (1015) Warmog 2000-HP engine and gating."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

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
from hex_helper.scoring.matchup_optimizer import build_next_buy_plan, optimize_next_items

LIVE_CACHE_ROOT = Path(os.environ.get("LOCALAPPDATA", r"C:\Users\Administrator\AppData\Local")) / "HexHelper" / "cache"
LIVE_1623_NORMAL = LIVE_CACHE_ROOT / "datasets" / "16.23" / "normal"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "src" / "hex_helper" / "assets"
BUNDLED_SEED_ROOT = Path(__file__).resolve().parent.parent / "build" / "bundled_seed"
BUNDLED_1623_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.23" / "normal"


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _load_bundled_1623_store() -> DataStore:
    assert BUNDLED_1623_NORMAL.is_dir()
    assert (BUNDLED_SEED_ROOT / "static" / "ddragon_items.json").is_file()
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.23",
            mode="normal",
            mode_label="常规",
            path="patches/16.23/normal",
            snapshot_at="bundled",
            bands=False,
        ),
        BUNDLED_1623_NORMAL,
    )
    return store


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


def _make_yuumi_cod_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"")
    static.items = {
        "6617": ItemStaticInfo("6617", "月石再生器", 2200, ("ManaRegen", "Health"), {"FlatMagicDamageMod": 25.0, "FlatHPPoolMod": 200.0}, category="complete_equipment"),
        "2526": ItemStaticInfo("2526", "耳语头环", 2250, ("Mana", "Health", "ManaRegen"), {"FlatMPPoolMod": 300.0, "FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 30.0}, category="complete_equipment"),
        "2530": ItemStaticInfo("2530", "歌之权冠", 2250, ("Mana", "Health", "ManaRegen"), {"FlatMPPoolMod": 1000.0, "FlatHPPoolMod": 200.0, "FlatMagicDamageMod": 30.0}, category="complete_equipment"),
        "3107": ItemStaticInfo("3107", "救赎", 2300, ("ManaRegen", "Heal"), {"FlatMagicDamageMod": 0.0}, category="complete_equipment"),
        "6621": ItemStaticInfo("6621", "黎明核心", 2500, ("ManaRegen", "SpellDamage"), {"FlatMagicDamageMod": 45.0}, category="complete_equipment"),
        "6616": ItemStaticInfo("6616", "流水法杖", 2250, ("ManaRegen", "SpellDamage"), {"FlatMagicDamageMod": 35.0}, category="complete_equipment"),
        "3504": ItemStaticInfo("3504", "炽热香炉", 2200, ("ManaRegen", "SpellDamage"), {"FlatMagicDamageMod": 45.0}, category="complete_equipment"),
        "3083": ItemStaticInfo("3083", "狂徒铠甲", 3100, ("Health", "HealthRegen"), {"FlatHPPoolMod": 1000.0}, category="complete_equipment"),
        "3065": ItemStaticInfo("3065", "振奋盔甲", 2700, ("Health", "SpellBlock", "HealthRegen"), {"FlatHPPoolMod": 400.0, "FlatSpellBlockMod": 50.0}, category="complete_equipment"),
        "8010": ItemStaticInfo("8010", "放血者的诅咒", 2900, ("SpellDamage", "Health"), {"FlatMagicDamageMod": 65.0, "FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "8020": ItemStaticInfo("8020", "深渊面具", 2650, ("Health", "SpellBlock"), {"FlatHPPoolMod": 350.0, "FlatSpellBlockMod": 45.0}, category="complete_equipment"),
        "4633": ItemStaticInfo("4633", "裂隙制造者", 3100, ("SpellDamage", "Health", "SpellVamp"), {"FlatMagicDamageMod": 70.0, "FlatHPPoolMod": 350.0}, category="complete_equipment"),
        "2525": ItemStaticInfo("2525", "原生质护带", 2500, ("Health", "Armor"), {"FlatHPPoolMod": 300.0, "FlatArmorMod": 30.0}, category="complete_equipment"),
        "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 110.0}, category="complete_equipment"),
        "3135": ItemStaticInfo("3135", "虚空之杖", 3000, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 95.0}, category="complete_equipment"),
        "3137": ItemStaticInfo("3137", "蜕生", 2850, ("SpellDamage", "MagicPenetration"), {"FlatMagicDamageMod": 60.0}, category="complete_equipment"),
        "3119": ItemStaticInfo("3119", "凛冬之临", 2400, ("Health", "Mana"), {"FlatHPPoolMod": 550.0, "FlatMPPoolMod": 500.0}, category="complete_equipment"),
        "3109": ItemStaticInfo("3109", "骑士之誓", 2300, ("Health", "Armor"), {"FlatHPPoolMod": 200.0, "FlatArmorMod": 40.0}, category="complete_equipment"),
        "6610": ItemStaticInfo("6610", "焚天", 3100, ("Damage", "Health"), {"FlatPhysicalDamageMod": 40.0, "FlatHPPoolMod": 400.0}, category="complete_equipment"),
        "3146": ItemStaticInfo("3146", "海克斯科技枪刃", 3250, ("Damage", "SpellDamage", "SpellVamp"), {"FlatPhysicalDamageMod": 40.0, "FlatMagicDamageMod": 80.0}, category="complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health", "HealthRegen"), {"FlatHPPoolMod": 900.0}, category="complete_equipment"),
    }
    static.champions_by_id = {"350": "悠米", "516": "奥恩", "99": "拉克丝"}
    static.champion_aliases = {"350": "Yuumi", "516": "Ornn", "99": "Lux"}
    static.augment_map = {
        "1015": AugmentInfo("1015", "死亡之环", "prismatic", ""),
        "1056": AugmentInfo("1056", "由心及物", "silver", ""),
    }
    ds_dir = tmp_path / "ds_yuumi"
    _write_json(
        ds_dir / "heroes.json",
        {
            "350": {"name": "悠米", "title": "魔法猫咪", "games": 10000, "wins": 5000, "win_rate": 0.50, "pick_rate": 0.04, "rank": 30},
            "516": {"name": "奥恩", "title": "山隐之焰", "games": 10000, "wins": 5200, "win_rate": 0.52, "pick_rate": 0.04, "rank": 20},
        },
    )
    _write_json(
        ds_dir / "hero_item_recommendations.json",
        {
            "350": {
                "6617": {"games": 6000, "wins": 3300, "win_rate": 0.55},
                "2526": {"games": 5000, "wins": 2700, "win_rate": 0.54},
                "6621": {"games": 4500, "wins": 2430, "win_rate": 0.54},
                "3107": {"games": 4000, "wins": 2120, "win_rate": 0.53},
                "3504": {"games": 3500, "wins": 1820, "win_rate": 0.52},
                "6616": {"games": 3200, "wins": 1664, "win_rate": 0.52},
                "3083": {"games": 1200, "wins": 612, "win_rate": 0.51},
                "3065": {"games": 1000, "wins": 510, "win_rate": 0.51},
                "8010": {"games": 900, "wins": 468, "win_rate": 0.52},
                "8020": {"games": 800, "wins": 416, "win_rate": 0.52},
                "4633": {"games": 750, "wins": 390, "win_rate": 0.52},
                "4645": {"games": 700, "wins": 364, "win_rate": 0.52},
                "3146": {"games": 60, "wins": 34, "win_rate": 0.56},
                "6610": {"games": 50, "wins": 28, "win_rate": 0.56},
            },
        },
    )
    _write_json(
        ds_dir / "core_builds.json",
        {
            "350": [
                {"items": ["6617", "2526", "6621"], "ordered": True, "games": 3000, "wins": 1680, "win": 0.56, "pick": 0.30},
            ],
            "516": [
                {"items": ["3084", "3065", "3075"], "ordered": True, "games": 3000, "wins": 1650, "win": 0.55, "pick": 0.30},
            ],
        },
    )
    store = DataStore(static)
    store.load_from_dir(DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "", False), ds_dir)
    return store


def test_yuumi_1015_blocks_6610_and_3146_across_states(tmp_path: Path) -> None:
    store = _make_yuumi_cod_store(tmp_path)
    enemies = [PlayerLiveInfo("e1", "艾克", "Ekko", "CHAOS", False, 11, 4, 2, 3, ("3152",))]
    for owned in ((), ("6617",), ("3083",)):
        _, recs = optimize_next_items(store, "350", owned, 3500.0, ["1015"], [], enemies, limit=6)
        ids = {r.item_id for r in recs}
        assert "6610" not in ids, f"6610 leaked with owned={owned}"
        assert "3146" not in ids, f"3146 leaked with owned={owned}"


def test_yuumi_1015_default_enchanter_path_no_spirit_visage_bind(tmp_path: Path) -> None:
    store = _make_yuumi_cod_store(tmp_path)
    enemies = [PlayerLiveInfo("e1", "金克丝", "Jinx", "CHAOS", False, 11, 4, 2, 3, ("3031",))]
    _, recs = optimize_next_items(store, "350", (), 3200.0, ["1015"], [], enemies, limit=4)
    top2 = [r.item_id for r in recs[:2]]
    assert any(x in top2 for x in ("6617", "2526"))
    assert "3065" not in top2
    ctx = get_special_augment_db().export_coach_context(
        store, ["1015"], hero_id="350", profile="SUPPORT", my_items=()
    )
    assert len(ctx) == 1
    assert "3065" not in " ".join(ctx[0].get("force_items", []))
    assert len(ctx[0]["avoid_note"]) <= 90


def test_yuumi_1015_anti_naked_warmog_guard(tmp_path: Path) -> None:
    store = _make_yuumi_cod_store(tmp_path)
    enemies = [PlayerLiveInfo("e1", "金克丝", "Jinx", "CHAOS", False, 11, 4, 2, 3, ("3031",))]
    _, recs = optimize_next_items(
        store,
        "350",
        (),
        3500.0,
        ["1015"],
        [],
        enemies,
        limit=4,
        preferred_profile="TANK",
    )
    assert recs[0].item_id != "3083"
    assert any(r.item_id in ("3065", "8010", "8020") for r in recs[:3])


def test_yuumi_1015_warmog_unlit_rescue_prioritizes_hp_and_blocks_knights_vow(tmp_path: Path) -> None:
    store = _make_yuumi_cod_store(tmp_path)
    enemies = [PlayerLiveInfo("e1", "艾克", "Ekko", "CHAOS", False, 11, 4, 2, 3, ("3152",))]
    _, recs = optimize_next_items(store, "350", ("3083",), 3200.0, ["1015"], [], enemies, limit=6)
    ids = [r.item_id for r in recs]
    assert "3109" not in ids
    hp_bridges = [i for i, iid in enumerate(ids) if iid in ("3065", "8010", "8020", "4633")]
    zero_hp_supps = [i for i, iid in enumerate(ids) if iid in ("3107", "6621", "6616", "3504")]
    assert hp_bridges
    if zero_hp_supps:
        assert min(hp_bridges) < min(zero_hp_supps)


def test_yuumi_1015_1056_with_2530_activates_warmog_top1(tmp_path: Path) -> None:
    store = _make_yuumi_cod_store(tmp_path)
    allies = [
        PlayerLiveInfo("me", "悠米", "Yuumi", "ORDER", False, 11, 1, 1, 8, ("2530",)),
        PlayerLiveInfo("tank", "奥恩", "Ornn", "ORDER", False, 11, 2, 2, 10, ("3084", "3065")),
    ]
    enemies = [PlayerLiveInfo("e1", "金克丝", "Jinx", "CHAOS", False, 11, 4, 2, 3, ("3031",))]
    _, recs = optimize_next_items(
        store, "350", ("2530",), 3200.0, ["1015", "1056"], allies, enemies, limit=4
    )
    assert recs[0].item_id == "3083"


def test_yuumi_1015_lit_warmog_amps_magic_damage_and_respects_void_pen_exclusion(tmp_path: Path) -> None:
    store = _make_yuumi_cod_store(tmp_path)
    enemies = [PlayerLiveInfo("e1", "奥恩", "Ornn", "CHAOS", False, 14, 2, 2, 8, ("3084", "3065", "4401"))]
    _, recs = optimize_next_items(
        store,
        "350",
        ("3083", "3065", "8010"),
        3400.0,
        ["1015"],
        [],
        enemies,
        limit=6,
    )
    ids = [r.item_id for r in recs]
    assert any(x in ids for x in ("4645", "8020", "4633"))
    assert "3135" not in ids
    assert "3137" not in ids


@pytest.mark.skipif(not LIVE_1623_NORMAL.exists(), reason="Local 16.23/normal dataset not present")
def test_live_1623_yuumi_augment_pool_and_recommendations() -> None:
    combos = json.loads((ASSETS_DIR / "augment_combos.json").read_text(encoding="utf-8"))
    rules = {r["id"]: r for r in combos["combos"]}
    assert "350" in rules["enchanter_butterfly_circle"]["hero_bonus"]
    yw = rules["yuumi_circle_warmog_laser"]

    hero_augs = json.loads((LIVE_1623_NORMAL / "hero_augments.json").read_text(encoding="utf-8"))
    yuumi_pool = set(hero_augs["350"].keys())
    for aid in [*yw["core_augments"], *yw["follow_ups"]]:
        assert str(aid) in yuumi_pool, f"Out-of-pool augment {aid} found in yuumi_circle_warmog_laser"

    store = _load_live_1623_store()
    enemies = [PlayerLiveInfo("e1", "艾克", "Ekko", "CHAOS", False, 11, 3, 2, 4, ("3152",))]
    for owned in ((), ("6617",), ("3083",)):
        _, recs = optimize_next_items(store, "350", owned, 3500.0, ["1015"], [], enemies, limit=6)
        ids = {r.item_id for r in recs}
        assert "6610" not in ids
        assert "3146" not in ids


def test_yuumi_1015_tank_3slot_warmog_order_bundled_seed() -> None:
    store = _load_bundled_1623_store()
    thr, recs = optimize_next_items(
        store, "350", (), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs[0].item_id == "8010"
    plan = build_next_buy_plan(
        store,
        "350",
        (),
        3500.0,
        recs,
        threat=thr,
        selected_augments=["1015"],
        preferred_profile="TANK",
    )
    assert plan is not None
    assert plan.remaining_build_ids[:3] == ("8010", "3065", "3083")

    _, recs_after_8010 = optimize_next_items(
        store, "350", ("8010",), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_after_8010[0].item_id == "3065"

    _, recs_after_3065 = optimize_next_items(
        store, "350", ("3065",), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_after_3065[0].item_id == "8010"

    _, recs_before_3083 = optimize_next_items(
        store, "350", ("8010", "3065"), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_before_3083[0].item_id == "3083"


def test_yuumi_1015_plus_3149_match00088_resists_enchanter_hijack() -> None:
    store = _load_bundled_1623_store()

    _, recs_0 = optimize_next_items(
        store, "350", (), 3500.0, ["1015", "3149"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_0[0].item_id == "8010"
    assert recs_0[0].item_id not in ("6617", "6621", "3107", "3504")

    _, recs_8010 = optimize_next_items(
        store, "350", ("8010",), 3500.0, ["1015", "3149"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_8010[0].item_id == "3065"

    _, recs_3065 = optimize_next_items(
        store, "350", ("3065",), 3500.0, ["1015", "3149"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_3065[0].item_id == "8010"

    _, recs_2 = optimize_next_items(
        store,
        "350",
        ("8010", "3065"),
        3500.0,
        ["1015", "3149"],
        (),
        (),
        limit=6,
        preferred_profile="TANK",
    )
    assert recs_2[0].item_id == "3083"

    _, recs_3 = optimize_next_items(
        store,
        "350",
        ("8010", "3065", "3083"),
        3500.0,
        ["1015", "3149"],
        (),
        (),
        limit=6,
        preferred_profile="TANK",
    )
    assert recs_3[0].item_id in ("4645", "8020", "4633", "3135")
    assert recs_3[0].item_id not in ("6617", "6621", "3107", "3504", "6616")


def test_yuumi_1015_plus_3149_default_enchanter_path_preserved() -> None:
    store = _load_bundled_1623_store()
    _, recs = optimize_next_items(
        store, "350", (), 3500.0, ["1015", "3149"], (), (), limit=6, preferred_profile=""
    )
    top2 = [r.item_id for r in recs[:2]]
    assert any(x in top2 for x in ("6617", "2526"))


@pytest.mark.parametrize("augs", (["1015"], ["1015", "3149"]))
@pytest.mark.parametrize("pref", ("TANK", ""))
def test_yuumi_1015_stage2_and_stage3_enforces_2000_hp_and_resists_3149(
    augs: list[str],
    pref: str,
) -> None:
    store = _load_bundled_1623_store()

    # Warmog only -> push 400-HP multiplier pieces (3065/8010), never 2526/6617 or 350-HP pieces
    _, recs_3083 = optimize_next_items(
        store, "350", ("3083",), 3500.0, augs, (), (), limit=6, preferred_profile=pref
    )
    assert recs_3083[0].item_id in ("3065", "8010")
    assert recs_3083[0].item_id not in ("2526", "6617", "4633", "8020")

    # 3065 + Warmog (1568 bonus HP, needs 386 raw HP) -> 8010 (400 HP -> 2016 >= 2000) beats 4633/8020/2526/6617
    _, recs_3065_3083 = optimize_next_items(
        store, "350", ("3065", "3083"), 3500.0, augs, (), (), limit=6, preferred_profile=pref
    )
    assert recs_3065_3083[0].item_id == "8010"

    # 8010 + Warmog (1568 bonus HP, needs 386 raw HP) -> 3065 (400 HP -> 2016 >= 2000) beats 2526/6617/4633/8020
    _, recs_8010_3083 = optimize_next_items(
        store, "350", ("8010", "3083"), 3500.0, augs, (), (), limit=6, preferred_profile=pref
    )
    assert recs_8010_3083[0].item_id == "3065"

    # Stage 3 lit Warmog (8010 + 3065 + 3083 = 2016 >= 2000) -> magic amp item, no enchanter hijack even with 3149 & pref=""
    _, recs_lit = optimize_next_items(
        store, "350", ("8010", "3065", "3083"), 3500.0, augs, (), (), limit=6, preferred_profile=pref
    )
    assert recs_lit[0].item_id in ("4645", "8020", "4633", "3135")
    assert recs_lit[0].item_id not in ("6617", "2526", "6621", "3107", "3504", "6616")
