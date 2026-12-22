"""Regression tests for v1.6.1 special augment hero mechanism gating & multi-role filtering."""

from __future__ import annotations

import json
from pathlib import Path

from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.special_builds import (
    NO_BONUS_HP_HERO_IDS,
    get_special_augment_db,
)
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import NO_ULT_FORBIDDEN_ITEM_IDS, get_augment_forbidden_item_ids
from hex_helper.scoring.matchup_optimizer import (
    build_next_buy_plan,
    infer_unified_hero_profile,
    optimize_next_items,
)

_SEED_DIR = (
    Path("build/bundled_seed")
    if Path("build/bundled_seed").is_dir()
    else Path(__file__).resolve().parents[1] / "build" / "bundled_seed"
)


def _load_bundled_1623_store() -> DataStore:
    static = StaticAssetsManager(_SEED_DIR, fetcher=lambda u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.23",
            mode="normal",
            mode_label="常规",
            path="patches/16.23/normal",
            snapshot_at="bundled_seed",
            bands=True,
        ),
        _SEED_DIR / "datasets" / "16.23" / "normal",
    )
    return store


def test_pyke_and_lux_1015_circle_of_death_mechanism_guard() -> None:
    store = _load_bundled_1623_store()
    db = get_special_augment_db()
    banned_cod_ids = {"6617", "3107", "3083", "3084", "3065"}
    enemies = [PlayerLiveInfo("e1", "艾克", "Ekko", "CHAOS", False, 11, 4, 2, 3, ("3152",))]

    assert "555" in NO_BONUS_HP_HERO_IDS

    # Pyke (555) + 1015 across 0-3 completed items + resolve_for_hero().to_coach_dict()
    for prof in ("", "AD", "TANK", "SUPPORT"):
        sp_pyke = db.resolve_for_hero(store, "1015", "555", profile=prof)
        assert sp_pyke is not None
        assert sp_pyke.transformative is False
        assert sp_pyke.allow_off_profile is False
        assert sp_pyke.force_items == ()
        assert sp_pyke.boost <= 1.8
        assert not (set(sp_pyke.core_items) & banned_cod_ids)
        coach = sp_pyke.to_coach_dict(store, hero_id="555", profile=prof)
        assert coach["force_items"] == []
        for banned in banned_cod_ids:
            assert all(banned not in x for x in coach["core_items"])

    for owned in ((), ("6697",), ("6697", "6696"), ("6697", "6696", "6699")):
        thr, recs = optimize_next_items(store, "555", owned, 3500.0, ["1015"], (), enemies, limit=6)
        assert not ({r.item_id for r in recs} & banned_cod_ids)
        plan = build_next_buy_plan(store, "555", owned, 3500.0, recs, threat=thr, selected_augments=["1015"])
        assert plan is not None
        assert plan.target.item_id not in banned_cod_ids
        assert not (set(plan.remaining_build_ids) & banned_cod_ids)
        assert plan.pivot_banner_text == ""

    # Lux (99) + 1015 is downgraded (neither self-heal tank nor enchanter support)
    sp_lux = db.resolve_for_hero(store, "1015", "99", profile="AP")
    assert sp_lux is not None
    assert sp_lux.transformative is False
    assert sp_lux.allow_off_profile is False
    assert sp_lux.force_items == ()
    assert sp_lux.boost <= 1.8
    assert not (set(sp_lux.core_items) & banned_cod_ids)
    lux_coach = sp_lux.to_coach_dict(store, hero_id="99", profile="AP")
    assert lux_coach["force_items"] == []
    for banned in banned_cod_ids:
        assert all(banned not in x for x in lux_coach["core_items"])

    thr_lux, recs_lux = optimize_next_items(store, "99", (), 3500.0, ["1015"], (), enemies, limit=6)
    assert not ({r.item_id for r in recs_lux} & banned_cod_ids)
    plan_lux = build_next_buy_plan(store, "99", (), 3500.0, recs_lux, threat=thr_lux, selected_augments=["1015"])
    assert plan_lux is not None and plan_lux.pivot_banner_text == ""


def test_pyke_enchanter_and_bonus_hp_guards_keep_1152_all_173_exempt() -> None:
    store = _load_bundled_1623_store()
    db = get_special_augment_db()
    enchanter_ids = {"6617", "2526", "3107", "6621", "3504", "6616", "4011"}
    bonus_hp_ids = {"3084", "3083", "3065", "2502", "3748", "2501", "3068", "6664", "3119"}

    # Pyke (555) + enchanter pool augments (3163/1095/2104/1005/3149) strip 6617/enchanter items
    for aid in ("3163", "1095", "2104", "1005", "3149"):
        sp = db.resolve_for_hero(store, aid, "555", profile="AD")
        assert sp is not None
        assert sp.force_items == ()
        assert sp.transformative is False
        assert sp.allow_off_profile is False
        assert not (set(sp.core_items) & enchanter_ids)

    _, recs_3163 = optimize_next_items(store, "555", (), 3500.0, ["3163"], (), (), limit=6)
    assert not ({r.item_id for r in recs_3163} & enchanter_ids)

    # Real-pool SUPPORT Sona (37) + 3163 keeps force_items=("6617",); AD Senna (235) & out-of-pool Brand (63) unbind 6617
    sp_sona_bf = db.resolve_for_hero(store, "3163", "37", profile="SUPPORT")
    assert sp_sona_bf is not None and sp_sona_bf.force_items == ("6617",) and sp_sona_bf.transformative is True
    sp_senna_bf = db.resolve_for_hero(store, "3163", "235", profile="AD")
    assert sp_senna_bf is not None and sp_senna_bf.force_items == ()
    sp_brand_bf = db.resolve_for_hero(store, "3163", "63", profile="AP")
    assert sp_brand_bf is not None and sp_brand_bf.force_items == () and sp_brand_bf.transformative is False

    # Pyke (555) + 1181 (and other bonus-HP builds) strip HP/enchanter items & clear TANK shifts
    for aid in ("1181", "1041", "2102", "3053", "1018", "1319", "1361", "1324"):
        sp = db.resolve_for_hero(store, aid, "555", profile="AD")
        assert sp is not None
        assert sp.force_items == ()
        assert sp.transformative is False
        assert sp.allow_off_profile is False
        assert sp.shifts_profile != "TANK"
        assert not (set(sp.core_items) & (bonus_hp_ids | enchanter_ids))

    _, recs_1181 = optimize_next_items(store, "555", (), 3500.0, ["1181"], (), (), limit=6)
    assert not ({r.item_id for r in recs_1181} & (bonus_hp_ids | enchanter_ids))

    # 1152 (钢化你心) remains EXEMPT across all 173 heroes (including Pyke 555) gating 3084
    hero_augs = json.loads((_SEED_DIR / "datasets" / "16.23" / "normal" / "hero_augments.json").read_text(encoding="utf-8"))
    all_hids = sorted(hero_augs.keys(), key=lambda x: int(x))
    assert len(all_hids) == 173 and "555" in all_hids
    for hid in all_hids:
        sp_1152 = db.resolve_for_hero(store, "1152", hid)
        assert sp_1152 is not None and sp_1152.force_items == ("3084",) and sp_1152.shifts_profile == "TANK"
    thr_p, recs_p1152 = optimize_next_items(store, "555", (), 1400.0, ["1152"], (), (), limit=4)
    plan_p = build_next_buy_plan(store, "555", (), 1400.0, recs_p1152, threat=thr_p, selected_augments=["1152"])
    assert recs_p1152[0].item_id == "3084"
    assert plan_p is not None and plan_p.target.item_id == "3084"


def test_1004_filter_core_items_by_hero_and_yuumi_sona_1015_preservation() -> None:
    store = _load_bundled_1623_store()
    db = get_special_augment_db()

    # Gangplank (41) + 1004 with (3508, 3031): 3161 is filtered out of core_items & NOT in Top 3; 2517 & ult ban stay
    sp_gp = db.resolve_for_hero(store, "1004", "41", profile="AD")
    assert sp_gp is not None and sp_gp.filter_core_items_by_hero is True
    assert "3161" not in sp_gp.core_items
    assert "2517" in sp_gp.core_items
    assert get_augment_forbidden_item_ids(store, ["1004"], "41", profile="AD") == NO_ULT_FORBIDDEN_ITEM_IDS

    thr_gp, recs_gp = optimize_next_items(
        store, "41", ("3508", "3031"), 3500.0, ["1004"], (), (), limit=6
    )
    assert "3161" not in [r.item_id for r in recs_gp[:3]]
    assert "2517" in [r.item_id for r in recs_gp[:3]]
    assert not ({r.item_id for r in recs_gp} & NO_ULT_FORBIDDEN_ITEM_IDS)
    plan_gp = build_next_buy_plan(
        store, "41", ("3508", "3031"), 3500.0, recs_gp, threat=thr_gp, selected_augments=["1004"]
    )
    assert plan_gp is not None and not (set(plan_gp.remaining_build_ids) & NO_ULT_FORBIDDEN_ITEM_IDS)

    # Aatrox (266) + 1004 keeps 3161 and 6333
    sp_aa = db.resolve_for_hero(store, "1004", "266", profile="AD")
    assert sp_aa is not None and "3161" in sp_aa.core_items and "6333" in sp_aa.core_items
    _, recs_aa = optimize_next_items(store, "266", (), 3500.0, ["1004"], (), (), limit=6)
    aa_top4 = [r.item_id for r in recs_aa[:4]]
    assert "3161" in aa_top4 and "6333" in aa_top4

    # Yuumi (350) + 1015 preserves 8010 -> 3065 -> 3083 Warmog laser sequence (preferred_profile="TANK")
    thr_y, recs_y0 = optimize_next_items(
        store, "350", (), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_y0[0].item_id == "8010"
    plan_y = build_next_buy_plan(
        store, "350", (), 3500.0, recs_y0, threat=thr_y, selected_augments=["1015"], preferred_profile="TANK"
    )
    assert plan_y is not None and plan_y.remaining_build_ids[:3] == ("8010", "3065", "3083")
    _, recs_y1 = optimize_next_items(
        store, "350", ("8010",), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_y1[0].item_id == "3065"
    _, recs_y2 = optimize_next_items(
        store, "350", ("8010", "3065"), 3500.0, ["1015"], (), (), limit=6, preferred_profile="TANK"
    )
    assert recs_y2[0].item_id == "3083"

    # Sona (37) + 1015 preserves enchanter Moonstone build & SUPPORT override (allow_off_profile closed in v1.7)
    assert infer_unified_hero_profile("37", store, selected_augments=["1015"]) == "SUPPORT"
    sp_sona = db.resolve_for_hero(store, "1015", "37", profile="SUPPORT")
    assert sp_sona is not None and sp_sona.force_items == () and sp_sona.allow_off_profile is False
    assert "6617" in sp_sona.core_items
    thr_s, recs_sona = optimize_next_items(store, "37", (), 3500.0, ["1015"], (), (), limit=6)
    assert recs_sona[0].item_id == "6617"
    plan_sona = build_next_buy_plan(
        store, "37", (), 3500.0, recs_sona, threat=thr_s, selected_augments=["1015"]
    )
    assert plan_sona is not None and plan_sona.pivot_banner_text == ""
def test_multi_role_filter_and_self_heal_1015_and_non_pruned_fun_augments() -> None:
    store = _load_bundled_1623_store()
    db = get_special_augment_db()

    # v1.7 expanded hero big-data filtering across multi-role & calibrated augments (including 1048/1029/1002/1054)
    flagged = {e.augment_id for e in db.entries if e.filter_core_items_by_hero}
    assert {"1004", "3060", "1204", "1048", "1029", "1002", "1054"}.issubset(flagged)
    for aid in ("1048", "1029", "1002", "1054"):
        sp = db.get_by_id(aid)
        assert sp is not None and sp.filter_core_items_by_hero is True

    # 3060 filters multi-role haste items per hero (GP keeps 6696 not 3161; Lux keeps AP haste not 3161)
    sp_3060_gp = db.resolve_for_hero(store, "3060", "41", profile="AD")
    assert sp_3060_gp is not None and "6696" in sp_3060_gp.core_items and "3161" not in sp_3060_gp.core_items
    sp_3060_lux = db.resolve_for_hero(store, "3060", "99", profile="AP")
    assert sp_3060_lux is not None and "3118" in sp_3060_lux.core_items and "3161" not in sp_3060_lux.core_items

    # 1204 filters stackable items per hero (Sion keeps 3084 not 3003; Lux keeps 3003 not 3084)
    sp_1204_sion = db.resolve_for_hero(store, "1204", "14", profile="TANK")
    assert sp_1204_sion is not None and "3084" in sp_1204_sion.core_items and "3003" not in sp_1204_sion.core_items
    sp_1204_lux = db.resolve_for_hero(store, "1204", "99", profile="AP")
    assert sp_1204_lux is not None and "3003" in sp_1204_lux.core_items and "3084" not in sp_1204_lux.core_items

    # 1048 isolates AP Lux from 3430/3031 crit trap while preserving 3031 for AD crit carry (Lucian 236)
    sp_1048_lux = db.resolve_for_hero(store, "1048", "99", profile="AP")
    assert sp_1048_lux is not None and "3430" not in sp_1048_lux.core_items and "3031" not in sp_1048_lux.core_items
    sp_1048_lucian = db.resolve_for_hero(store, "1048", "236", profile="AD")
    assert sp_1048_lucian is not None and "3031" in sp_1048_lucian.core_items

    # Self-heal/tank frontliners (154 Zac / 36 Mundo, TANK profile) keep full 1015 Circle of Death build with 3065 forced
    for hid in ("154", "36"):
        sp_heal = db.resolve_for_hero(store, "1015", hid, profile="TANK")
        assert sp_heal is not None and sp_heal.transformative is True and sp_heal.allow_off_profile is False
        assert sp_heal.force_items == ("3065",)
