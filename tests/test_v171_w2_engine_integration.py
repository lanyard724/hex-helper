"""End-to-end engine integration tests for v1.7.1 W2 wiring (store, augment_combo, matchup_optimizer, version)."""

from __future__ import annotations

from pathlib import Path

import hex_helper
from hex_helper import edition
from hex_helper.data.provider import AugmentInfo, DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.augment_combo import evaluate_picker_combos
from hex_helper.scoring.matchup_optimizer import (
    analyze_matchup_threats,
    build_next_buy_plan,
    optimize_next_items,
)


ROOT = Path(__file__).resolve().parents[1]
SEED_ROOT = ROOT / "build" / "bundled_seed"


def _load_seed_store() -> DataStore:
    static = StaticAssetsManager(SEED_ROOT, proxy_url="")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "seed", False),
        SEED_ROOT / "datasets" / "16.24" / "normal",
    )
    return store


def test_version_bumped_to_1_7_1_and_dev_edition_preserved() -> None:
    assert hex_helper.__version__ == "1.7.1.2"
    assert edition.APP_VERSION == "1.7.1.2"
    assert edition._COMPILED_EDITION == "dev"
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "1.7.1.2"' in pyproject


def test_store_delegates_independent_dl07_empirical_flags() -> None:
    store = _load_seed_store()
    assert store.has_augment_stage_empirical() is True
    assert store.has_augment_matchup_empirical() is True
    assert store.has_recap_percentiles() is True


def test_picker_combo_populates_stage_matchup_summary_and_skew() -> None:
    store = _load_seed_store()
    heavy_ad_enemies = (
        PlayerLiveInfo("e1", "劫", "Zed", "CHAOS", False, 10, 8, 2, 4, ("6692", "6697")),
        PlayerLiveInfo("e2", "金克丝", "Jinx", "CHAOS", False, 10, 7, 2, 5, ("3032", "3031")),
        PlayerLiveInfo("e3", "德莱文", "Draven", "CHAOS", False, 10, 6, 3, 4, ("6676", "3031")),
        PlayerLiveInfo("e4", "潘森", "Pantheon", "CHAOS", False, 10, 5, 3, 6, ("6697", "6333")),
        PlayerLiveInfo("e5", "蕾欧娜", "Leona", "CHAOS", False, 10, 1, 4, 12, ("2502", "3075")),
    )
    threat = analyze_matchup_threats(store, (), heavy_ad_enemies)
    offered = [
        (0, AugmentInfo(augment_id="1152", name="钢化你心", rarity="gold")),
        (1, AugmentInfo(augment_id="1358", name="弹球", rarity="gold")),
        (2, AugmentInfo(augment_id="1328", name="暴击律动", rarity="gold")),
    ]
    verdict = evaluate_picker_combos(
        store,
        "89",
        [],
        (),
        offered,
        round_index=1,
        threat=threat,
        summoner_spells=("闪现", "雪球"),
    )
    assert "第1选" in verdict.stage_matchup_summary
    assert "物理占比" in verdict.stage_matchup_summary
    c0 = verdict.cards[0]
    assert c0.stage_shift > 0.0


def test_build_next_buy_plan_populates_alternatives_and_trap_warnings() -> None:
    store = _load_seed_store()
    me = PlayerLiveInfo("me", "金克丝", "Jinx", "ORDER", False, 12, 6, 3, 8, ("3032",))
    heavy_ap = (
        PlayerLiveInfo("e1", "辛德拉", "Syndra", "CHAOS", False, 12, 7, 2, 5, ("6655", "4645")),
        PlayerLiveInfo("e2", "维克托", "Viktor", "CHAOS", False, 12, 6, 3, 6, ("2503", "6653")),
        PlayerLiveInfo("e3", "泽拉斯", "Xerath", "CHAOS", False, 12, 5, 2, 7, ("6655", "4645")),
        PlayerLiveInfo("e4", "拉克丝", "Lux", "CHAOS", False, 12, 4, 3, 8, ("3118", "4646")),
        PlayerLiveInfo("e5", "安妮", "Annie", "CHAOS", False, 12, 3, 4, 9, ("6653", "3116")),
    )
    threat, recs = optimize_next_items(store, "222", me.item_ids, 2200.0, (), (me,), heavy_ap, my_player=me)
    plan = build_next_buy_plan(
        store,
        "222",
        me.item_ids,
        2200.0,
        recs,
        threat=threat,
        ally_ap_count=1,
    )
    assert plan is not None
    assert 2 <= len(plan.alternatives) <= 3
    for alt in plan.alternatives:
        assert 0 < len(alt.scene_tag) <= 8
    assert len(plan.trap_warnings) <= 2
    for tw in plan.trap_warnings:
        assert len(tw.reason) <= 24
