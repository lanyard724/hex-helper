"""V1.6.3 Heartsteel policy tests against bundled 16.24/normal seed."""

from __future__ import annotations

from pathlib import Path

import pytest

from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.special_builds import BUNDLED_DB_PATH, SpecialAugmentDatabase
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.heartsteel_policy import (
    HEARTSTEEL_ITEM_ID,
    HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS,
    classify_enemy_frontline_counts,
    compute_heartsteel_comp_adjustment,
    is_natural_heartsteel_hero,
)
from hex_helper.scoring.matchup_optimizer import (
    _prioritize_unowned_multi_force_items,
    analyze_inventory_slots,
    analyze_matchup_threats,
    build_next_buy_plan,
    compute_item_buy_now,
    optimize_next_items,
    reconcile_match_build_plan,
    reconcile_match_build_plan_with_trace,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_SEED_ROOT = REPO_ROOT / "build" / "bundled_seed"
BUNDLED_1624_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.24" / "normal"


def _load_1624_store() -> DataStore:
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.24",
            mode="normal",
            mode_label="常规",
            path="patches/16.24/normal",
            snapshot_at="2026-12-13T11:00:00+08:00",
            bands=True,
            seq=27,
        ),
        BUNDLED_1624_NORMAL,
    )
    return store


def _enemy(
    name: str,
    *,
    raw_name: str = "",
    items: tuple[str, ...] = (),
) -> PlayerLiveInfo:
    return PlayerLiveInfo(
        riot_id=f"e_{name}",
        champion_name=name,
        raw_champion_name=raw_name or name,
        team="CHAOS",
        is_dead=False,
        level=3,
        kills=0,
        deaths=0,
        assists=0,
        item_ids=items,
    )


def test_heartsteel_constants_and_static_assets() -> None:
    store = _load_1624_store()
    assert HEARTSTEEL_ITEM_ID == "3084"
    assert store.get_item_info(HEARTSTEEL_ITEM_ID).name == "心之钢"

    expected_whitelist = {
        "1152": "钢化你心",
        "1353": "坦克引擎",
        "1002": "尖端发明家",
        "1041": "歌利亚巨人",
        "1204": "叠角龙",
        "1181": "重量级打击手",
        "1001": "泰坦的坚决",
    }
    assert HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS == frozenset(expected_whitelist.keys())
    for aid, expected_name in expected_whitelist.items():
        aug = store.get_augment(aid)
        assert aug is not None and aug.name == expected_name


def test_no_circular_import_with_matchup_optimizer_and_team_comp() -> None:
    import hex_helper.scoring.heartsteel_policy as hp
    import hex_helper.scoring.matchup_optimizer as mo
    import hex_helper.scoring.team_comp as tc

    assert hp.HEARTSTEEL_ITEM_ID == "3084"
    assert hasattr(mo, "optimize_next_items")
    assert hasattr(tc, "_ENGAGE_TANK_HERO_IDS")


def test_classify_enemy_frontline_counts_zero_items_and_tank_item_conversion() -> None:
    store = _load_1624_store()

    five_tanks = [
        _enemy("奥恩"),
        _enemy("赛恩"),
        _enemy("蒙多医生"),
        _enemy("诺提勒斯"),
        _enemy("蕾欧娜"),
    ]
    assert classify_enemy_frontline_counts(store, five_tanks) == (5, 5)

    five_squishies = [
        _enemy("凯特琳"),
        _enemy("拉克丝"),
        _enemy("金克丝"),
        _enemy("泽拉斯"),
        _enemy("迦娜"),
    ]
    assert classify_enemy_frontline_counts(store, five_squishies) == (0, 0)

    # All core melee champions (tanks, juggernauts, bruisers, assassins, melee supports)
    named_melee = [
        "诺提勒斯", "蕾欧娜", "布隆", "锤石", "阿利斯塔", "布里茨", "派克", "塔里克", "塔姆", "芮尔",
        "努努和威朗普", "阿木木", "波比", "奥恩", "赛恩", "蒙多医生", "瑟庄妮", "扎克", "科加斯", "慎",
        "拉莫斯", "加里奥", "瑟提", "德莱厄斯", "盖伦", "莫德凯撒", "俄洛伊", "约里克", "沃利贝尔", "赫卡里姆",
        "亚托克斯", "卡蜜尔", "艾瑞莉娅", "贾克斯", "李青", "蔚", "嘉文四世", "赵信", "克烈", "雷克塞",
        "乌迪尔", "斯卡纳", "茂凯", "墨菲特", "内瑟斯", "特朗德尔", "奎桑提", "安蓓萨",
    ]
    for hero_name in named_melee:
        m, _ = classify_enemy_frontline_counts(store, [_enemy(hero_name)])
        assert m == 1, f"{hero_name} should be classified as melee"

    # Semi-ranged juggernauts / frontline engage specialists
    assert classify_enemy_frontline_counts(store, [_enemy("厄加特")]) == (0, 1)
    assert classify_enemy_frontline_counts(store, [_enemy("纳尔")]) == (0, 1)
    assert classify_enemy_frontline_counts(store, [_enemy("斯维因")]) == (0, 1)
    assert classify_enemy_frontline_counts(store, [_enemy("锤石")]) == (1, 1)
    assert classify_enemy_frontline_counts(store, [_enemy("洛")]) == (1, 1)

    # Ranged mages / hybrids / ADCs should remain non-melee, non-frontline at 00:00
    for ranged_name in (
        "乐芙兰", "弗拉基米尔", "奈德丽", "阿狸", "杰斯", "阿萝拉",
        "崔斯特", "凯尔", "提莫", "凯南", "安妮", "娑娜",
    ):
        assert classify_enemy_frontline_counts(store, [_enemy(ranged_name)]) == (0, 0), ranged_name

    # Squishy building tank armor/HP items (including 6-digit ARAM item IDs) counts as frontline
    tank_cait_armor = _enemy("凯特琳", items=("3075",))
    tank_lux_6d = _enemy("拉克丝", items=("223075",))
    tank_jinx_hp = _enemy("金克丝", items=("3084",))
    tank_xerath_6d_hp = _enemy("泽拉斯", items=("223084", "1028"))
    assert classify_enemy_frontline_counts(store, [tank_cait_armor]) == (0, 1)
    assert classify_enemy_frontline_counts(store, [tank_lux_6d]) == (0, 1)
    assert classify_enemy_frontline_counts(store, [tank_jinx_hp]) == (0, 1)
    assert classify_enemy_frontline_counts(store, [tank_xerath_6d_hp]) == (0, 1)

    # raw_champion_name fallback and unknown hero handling
    assert classify_enemy_frontline_counts(
        store, [_enemy("", raw_name="game_character_displayname_Ornn")]
    ) == (1, 1)
    assert classify_enemy_frontline_counts(store, [_enemy("UnknownHero")]) == (0, 0)
    assert classify_enemy_frontline_counts(
        store, [_enemy("UnknownHero", items=("3075",))]
    ) == (0, 1)


def test_is_natural_heartsteel_hero_positive_and_negative_samples() -> None:
    store = _load_1624_store()

    positive_tanks = [
        ("516", "TANK"),  # 奥恩
        ("14", "TANK"),   # 赛恩
        ("36", "TANK"),   # 蒙多医生
        ("111", "TANK"),  # 诺提勒斯
        ("113", "TANK"),  # 瑟庄妮
        ("223", "TANK"),  # 塔姆
        ("12", "TANK"),   # 阿利斯塔
        ("875", "TANK"),  # 瑟提
        ("98", "TANK"),   # 慎
        ("154", "TANK"),  # 扎克
        ("6", "TANK"),    # 厄加特
    ]
    for hid, prof in positive_tanks:
        assert is_natural_heartsteel_hero(store, hid, prof) is True, f"Expected True for {hid}/{prof}"

    negative_squishies = [
        ("1", "AP"),      # 安妮
        ("51", "AD"),     # 凯特琳
        ("51", "TANK"),   # 凯特琳 forced TANK profile still rejected
        ("99", "AP"),     # 拉克丝
        ("99", "TANK"),   # 拉克丝 forced TANK profile still rejected
        ("222", "AD"),    # 金克丝
        ("101", "AP"),    # 泽拉斯
        ("40", "SUPPORT"),  # 迦娜
        ("37", "SUPPORT"),  # 娑娜
        ("145", "AD"),    # 卡莎
        ("8", "AP"),      # 弗拉基米尔
        ("7", "AP"),      # 乐芙兰
        ("55", "AD"),     # 卡特琳娜
        ("238", "AD"),    # 劫
        ("555", "AD"),    # 派克
        ("114", "AD"),    # 菲奥娜 (wr_delta < -0.04)
        ("497", "TANK"),  # 洛
    ]
    for hid, prof in negative_squishies:
        assert is_natural_heartsteel_hero(store, hid, prof) is False, f"Expected False for {hid}/{prof}"

    assert is_natural_heartsteel_hero(store, None, "TANK") is False
    assert is_natural_heartsteel_hero(store, "999999", "TANK") is False


@pytest.mark.parametrize("aug_id", sorted(HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS))
def test_compute_heartsteel_adjustment_squishy_whitelist_exempts(aug_id: str) -> None:
    store = _load_1624_store()
    res = compute_heartsteel_comp_adjustment(
        store,
        "516",
        "TANK",
        selected_augments=[aug_id],
        my_items=[],
        owned_complete_count=0,
        enemy_frontline_count=0,
        enemy_melee_count=0,
        enemy_count=5,
    )
    assert res == (0.0, False, "", "")


def test_compute_heartsteel_comp_adjustment_all_paths() -> None:
    store = _load_1624_store()

    # 1. Full squishy (0 melee, 0 frontline) without whitelist augment -> -6.8 + suppress_core
    for owned_cnt in (0, 1):
        delta, suppress, tag, reason = compute_heartsteel_comp_adjustment(
            store, "516", "TANK", [], [], owned_cnt, 0, 0, 5
        )
        assert delta == -6.8
        assert suppress is True
        assert tag == "无前排慎出钢"
        assert "全脆皮" in reason

    # 2. Single frontline/melee without whitelist augment -> -5.4 + suppress_core
    for fl, melee in ((1, 1), (1, 0), (0, 1)):
        delta, suppress, tag, reason = compute_heartsteel_comp_adjustment(
            store, "516", "TANK", [], [], 0, fl, melee, 5
        )
        assert delta == -5.4
        assert suppress is True
        assert tag == "无前排慎出钢"
        assert "前排偏少" in reason

    # 3. Non-whitelist tank augments (1018 巨像的勇气, 2076 保持坚定) do NOT exempt full squishy gate
    for non_wl_aug in ("1018", "2076"):
        delta, suppress, tag, _ = compute_heartsteel_comp_adjustment(
            store, "516", "TANK", [non_wl_aug], [], 0, 0, 0, 5
        )
        assert delta == -6.8
        assert suppress is True
        assert tag == "无前排慎出钢"

    # 4. Two or more completed items skip squishy gate
    assert compute_heartsteel_comp_adjustment(
        store, "516", "TANK", [], ["3068", "3065"], 2, 0, 0, 5
    ) == (0.0, False, "", "")

    # 5. Multi-frontline boost on slot 0 for natural Heartsteel tanks (including AP-inferred Nunu)
    d4, s4, t4, r4 = compute_heartsteel_comp_adjustment(
        store, "516", "TANK", [], [], 0, 4, 4, 5
    )
    assert (d4, s4, t4, r4) == (3.6, False, "多前排易叠钢", "敌方4名前排易触发叠层，首件推荐心之钢")

    d5, s5, t5, r5 = compute_heartsteel_comp_adjustment(
        store, "36", "TANK", [], [], 0, 5, 5, 5
    )
    assert (d5, s5, t5, r5) == (3.6, False, "多前排易叠钢", "敌方5名前排易触发叠层，首件推荐心之钢")

    d3, s3, t3, r3 = compute_heartsteel_comp_adjustment(
        store, "14", "TANK", [], [], 0, 3, 3, 5
    )
    assert (d3, s3, t3, r3) == (3.0, False, "多前排易叠钢", "敌方3名前排易触发叠层，首件推荐心之钢")

    d2, s2, t2, r2 = compute_heartsteel_comp_adjustment(
        store, "223", "TANK", [], [], 0, 2, 2, 5
    )
    assert (d2, s2, t2, r2) == (1.4, False, "多前排易叠钢", "敌方双前排易叠层，心之钢收益提升")

    # 6. Multi-frontline boost NOT applied when owned_complete_count >= 1
    assert compute_heartsteel_comp_adjustment(
        store, "516", "TANK", [], ["3068"], 1, 4, 4, 5
    ) == (0.0, False, "", "")

    # 7. Multi-frontline boost NOT applied to non-Heartsteel squishies (Lux / Caitlyn / Annie)
    for hid, prof in (("99", "AP"), ("99", "TANK"), ("51", "AD"), ("1", "AP")):
        assert compute_heartsteel_comp_adjustment(
            store, hid, prof, [], [], 0, 4, 4, 5
        ) == (0.0, False, "", "")

    # 8. invested_credit >= 1200 exempts squishy suppression; < 1200 still suppresses
    assert compute_heartsteel_comp_adjustment(
        store, "516", "TANK", [], ["1011"], 0, 0, 0, 5, invested_credit=1200
    ) == (0.0, False, "", "")
    delta_900, sup_900, _, _ = compute_heartsteel_comp_adjustment(
        store, "516", "TANK", [], ["1011"], 0, 0, 0, 5, invested_credit=900
    )
    assert delta_900 == -6.8 and sup_900 is True

    # 9. enemy_count < 3 exempts adjustment
    for cnt in (0, 1, 2):
        assert compute_heartsteel_comp_adjustment(
            store, "516", "TANK", [], [], 0, 0, 0, cnt
        ) == (0.0, False, "", "")


def test_e2e_heartsteel_comp_policy_on_1624_normal(tmp_path: Path) -> None:
    store = _load_1624_store()
    sp_db = SpecialAugmentDatabase(bundled_path=BUNDLED_DB_PATH, user_override_path=tmp_path / "none.json")
    asserted_1353_top3_heroes: set[str] = set()
    five_tanks = [
        _enemy("奥恩"),
        _enemy("赛恩"),
        _enemy("蒙多医生"),
        _enemy("诺提勒斯"),
        _enemy("蕾欧娜"),
    ]
    five_squishies = [
        _enemy("凯特琳"),
        _enemy("拉克丝"),
        _enemy("金克丝"),
        _enemy("泽拉斯"),
        _enemy("迦娜"),
    ]

    # Threat analyzer exposes melee/frontline counts without breaking legacy enemy_tank_count
    thr_tanks = analyze_matchup_threats(store, (), five_tanks)
    assert thr_tanks.enemy_melee_count == 5
    assert thr_tanks.enemy_frontline_count == 5
    assert thr_tanks.enemy_tank_count == 0

    thr_sq = analyze_matchup_threats(store, (), five_squishies)
    assert thr_sq.enemy_melee_count == 0
    assert thr_sq.enemy_frontline_count == 0
    assert thr_sq.enemy_tank_count == 0

    # Natural tanks vs 5 tanks -> 3084 Heartsteel Top-1; vs 5 squishies w/o aug -> suppressed out of Top-1
    for hid in ("516", "36", "14", "111"):
        _, recs_t = optimize_next_items(
            store, hid, (), 1400.0, (), (), five_tanks, limit=6, collect_breakdown=True
        )
        assert recs_t[0].item_id == "3084"
        assert recs_t[0].score_breakdown["matchup_counter"] >= 3.6
        assert "多前排易叠钢" in recs_t[0].tags

        _, recs_sq = optimize_next_items(
            store, hid, (), 1400.0, (), (), five_squishies, limit=12, collect_breakdown=True
        )
        assert recs_sq[0].item_id != "3084"
        rec_hs_sq = next((r for r in recs_sq if r.item_id == "3084"), None)
        if rec_hs_sq is not None:
            assert rec_hs_sq.score_breakdown["core_progression"] == 0.0
            assert rec_hs_sq.score_breakdown["penalties"] <= -6.8
            assert "无前排慎出钢" in rec_hs_sq.tags

        # Whitelist augments exempt full-squishy suppression and keep 3084 recommended
        # (v1.7 blind audit demoted 1002 so 1002 no longer forces 3084 into 5 squishies)
        for aug in ("1152", "1353", "1041"):
            _, recs_wl = optimize_next_items(
                store, hid, (), 1400.0, (aug,), (), five_squishies, limit=10, collect_breakdown=True
            )
            rec_hs_wl = next((r for r in recs_wl if r.item_id == "3084"), None)
            assert rec_hs_wl is not None, f"3084 missing for {hid}/{aug}"
            assert rec_hs_wl.score_breakdown["penalties"] == 0.0
            assert "无前排慎出钢" not in rec_hs_wl.tags

            sp_raw = sp_db.resolve(store, aug)
            sp_resolved = sp_db.resolve_for_hero(store, aug, hid)
            gated_by_special = bool(
                sp_raw is not None
                and "3084" in sp_raw.force_items
                and (sp_resolved is None or "3084" not in sp_resolved.force_items)
            )
            if not gated_by_special:
                assert "3084" in [r.item_id for r in recs_wl[:3]]
                if aug == "1353":
                    asserted_1353_top3_heroes.add(hid)

        # Negative check: demoted 1002 does NOT force 3084 into Top 2 vs 5 squishies on Ornn (516)
        if hid == "516":
            _, recs_1002 = optimize_next_items(
                store, hid, (), 1400.0, ("1002",), (), five_squishies, limit=6, collect_breakdown=True
            )
            assert "3084" not in [r.item_id for r in recs_1002[:2]]

    assert {"516", "36", "111"} <= asserted_1353_top3_heroes

    # Non-Heartsteel squishies (Annie / Caitlyn) vs 5 pure tanks must NOT recommend 3084
    for hid in ("1", "51"):
        _, recs_nt = optimize_next_items(store, hid, (), 1400.0, (), (), five_tanks, limit=8)
        assert "3084" not in [r.item_id for r in recs_nt]


def test_e2e_destiny_3081_first_item_only_and_no_2623_reason() -> None:
    store = _load_1624_store()

    # 0 complete items on Aurelion Sol (136): 3081 emits 命运绑定 & positive destiny_synergy
    _, recs_0 = optimize_next_items(
        store, "136", (), 1400.0, ["3081"], (), (), limit=10, collect_breakdown=True
    )
    destiny_recs = [r for r in recs_0 if "命运绑定" in r.tags]
    assert destiny_recs
    assert any(r.score_breakdown["destiny_synergy"] > 0.0 for r in destiny_recs)

    # >=1 complete item (6653 owned): destiny_synergy == 0.0, augment_synergy == 0.0, zero 命运绑定 / 3081 template leak
    _, recs_1 = optimize_next_items(
        store, "136", ("6653",), 3000.0, ["3081"], (), (), limit=12, collect_breakdown=True
    )
    for rec in recs_1:
        assert "命运绑定" not in rec.tags
        assert not any("首件传说装绑定" in t for t in rec.tags)
        assert not any("命运之武器" in rsn for rsn in rec.reasons)
        assert not any("26.23" in rsn for rsn in rec.reasons)
        assert rec.score_breakdown["destiny_synergy"] == 0.0
        assert rec.score_breakdown["augment_synergy"] == 0.0


def test_e2e_1152_steel_your_heart_all_173_heroes_r2_and_exit_boundaries() -> None:
    store = _load_1624_store()
    heroes = store.all_heroes()
    assert len(heroes) == 173

    # Full 173-hero R2 verification (1 complete item owned, gt=300s, no high-sunk non-3084 components)
    for h in heroes:
        cbs = store.get_core_builds(h.hero_id)
        first_item = next((c for cb in cbs[:1] for c in cb.items if c != "3084"), "3068")
        _, recs_r2 = optimize_next_items(
            store, h.hero_id, (first_item,), 3500.0, ["1152"], (), (), limit=4, game_time=300.0
        )
        assert recs_r2[0].item_id == "3084", (
            f"1152 R2 failed for {h.hero_id} ({h.name}): top1={recs_r2[0]}"
        )
        assert any("钢化你心任务尽早补出心之钢开始叠钢" in rsn for rsn in recs_r2[0].reasons)

    # R3 early (<480s, 2 complete items) still forces 3084 for Senna / Annie / Hecarim / Yasuo
    for hid, owned_2 in (
        ("235", ("3087", "6617")),
        ("1", ("3118", "6653")),
        ("120", ("2517", "6333")),
        ("157", ("3032", "6333")),
    ):
        _, recs_r3 = optimize_next_items(
            store, hid, owned_2, 3500.0, ["1152"], (), (), limit=4, game_time=420.0
        )
        assert recs_r3[0].item_id == "3084"

    # Exit forced push at >=3 complete items OR (2 complete items and game_time >= 480s)
    for owned_exit, gt_exit in (
        (("3083", "2502"), 600.0),
        (("3083", "2502", "2501"), 600.0),
    ):
        _, recs_exit = optimize_next_items(
            store, "516", owned_exit, 3500.0, ["1152"], (), (), limit=8, game_time=gt_exit
        )
        for rec in recs_exit:
            assert "任务首件必出" not in rec.tags
            assert "任务必出" not in rec.tags
            assert not any("钢化你心任务" in rsn for rsn in rec.reasons)

    _, recs_senna_exit = optimize_next_items(
        store, "235", ("3087", "124011"), 3500.0, ["1152"], (), (), limit=4, game_time=600.0
    )
    for rec in recs_senna_exit:
        assert "任务首件必出" not in rec.tags
        assert "任务必出" not in rec.tags
        assert not any("钢化你心任务" in rsn for rsn in rec.reasons)


def test_e2e_1361_icathia_contiguous_dual_slots_and_twin_reconciler_parity() -> None:
    store = _load_1624_store()

    # Nunu (20) pivoting from AP plan + Leona (89) pivoting from tank plan, both holding Bami's Cinder (6660)
    scenarios = [
        ("20", ("6660",), ["3152", "4645", "3089"]),
        ("20", ("3152", "6660"), ["4645", "3089", "3135"]),
        ("89", ("6660",), ["3084", "3075", "2502"]),
        ("89", ("3084", "6660"), ["3075", "2502", "3065"]),
    ]
    for hid, owned, old_plan in scenarios:
        thr, recs = optimize_next_items(
            store, hid, owned, 1500.0, ["1361"], (), (), limit=8
        )
        plan = build_next_buy_plan(
            store, hid, owned, 1500.0, recs, threat=thr, selected_augments=["1361"]
        )
        assert plan is not None
        assert set(plan.remaining_build_ids[:2]) == {"6664", "3068"}
        assert set(plan.remaining_build_path[:2]) == {"璀璨回响", "日炎圣盾"}
        exp_head = plan.remaining_build_ids[0]
        assert plan.target.item_id == exp_head

        for allow_overhaul in (False, True):
            lock_plain, plan_plain = reconcile_match_build_plan(
                store,
                owned,
                old_plan,
                old_plan[0],
                list(plan.remaining_build_ids),
                allow_overhaul=allow_overhaul,
                hero_id=hid,
                selected_augments=["1361"],
                threat=thr,
            )
            lock_tr, plan_tr, _trace = reconcile_match_build_plan_with_trace(
                store,
                owned,
                old_plan,
                old_plan[0],
                list(plan.remaining_build_ids),
                allow_overhaul=allow_overhaul,
                hero_id=hid,
                selected_augments=["1361"],
                threat=thr,
            )
            assert (lock_plain, plan_plain) == (lock_tr, plan_tr)
            assert lock_tr == exp_head
            assert plan_tr[:2] == list(plan.remaining_build_ids[:2])

    # Against 5 AD enemies, 3068 leads and 6664 stays contiguous at slot 1 despite lower counter score
    five_ad = [_enemy("凯特琳", items=("3031",)), _enemy("金克丝", items=("3031",)), _enemy("劫", items=("6692",)), _enemy("卢锡安", items=("3508",)), _enemy("德莱文", items=("3031",))]
    thr_ad, recs_ad = optimize_next_items(store, "89", ("6660",), 1500.0, ["1361"], (), five_ad, limit=8)
    plan_ad = build_next_buy_plan(store, "89", ("6660",), 1500.0, recs_ad, threat=thr_ad, selected_augments=["1361"])
    assert plan_ad is not None
    assert plan_ad.target.item_id == "3068"
    assert plan_ad.remaining_build_ids[:2] == ("3068", "6664")

    # Respects existing lock ["3068", "6664"] when component credit ties at 900G under allow_overhaul=False
    l_keep, p_keep, _ = reconcile_match_build_plan_with_trace(
        store,
        ("6660",),
        ["3068", "6664", "3084"],
        "3068",
        ["6664", "3068", "3084"],
        allow_overhaul=False,
        hero_id="89",
        selected_augments=["1361"],
    )
    assert l_keep == "3068" and p_keep[:2] == ["3068", "6664"]

    # After completing 3068, 6664 remains pinned at slot 0; after merging 223069, quest head clears
    lock_one, plan_one, _ = reconcile_match_build_plan_with_trace(
        store,
        ("3068", "6660"),
        ["3152", "4645", "3089"],
        "3152",
        ["6664", "3084", "2502"],
        allow_overhaul=False,
        hero_id="20",
        selected_augments=["1361"],
    )
    assert lock_one == "6664" and plan_one[0] == "6664"

    lock_merged, plan_merged, _ = reconcile_match_build_plan_with_trace(
        store,
        ("223069",),
        ["3084", "3075"],
        "3084",
        ["3084", "3075", "2502"],
        allow_overhaul=False,
        hero_id="89",
        selected_augments=["1361"],
    )
    assert "3068" not in plan_merged and "6664" not in plan_merged
    assert lock_merged == "3084"

    # Negative: 1319 (升级：献祭) keeps Immolate mutual exclusion and NEVER pairs 3068 + 6664
    _, plan_1319 = reconcile_match_build_plan(
        store,
        ("6660",),
        ["3084", "3075"],
        "3084",
        ["6664", "3084", "2502"],
        allow_overhaul=False,
        hero_id="89",
        selected_augments=["1319"],
    )
    assert not ("3068" in plan_1319 and "6664" in plan_1319)


def test_e2e_six_slot_three_state_buy_now_and_reason_disambiguation() -> None:
    store = _load_1624_store()

    # 1. Karthus 6-complete full build -> is_full_build hint
    karthus_6 = ("6653", "3118", "4645", "3135", "3102", "3157")
    inv_k = analyze_inventory_slots(store, karthus_6, profile="AP")
    assert inv_k.is_full_build is True
    assert inv_k.components == ()
    _, _, _, hint_k = compute_item_buy_now(store, "3089", karthus_6, 4000.0)
    assert hint_k == "已满神装，优先磕合剂或按需换装，无需腾位出【灭世者的死亡之帽】"

    # 2. Volibear 5 complete items + 1031 Chain Vest (in-progress component)
    voli_5_comp = ("3084", "3068", "3065", "2502", "3083", "1031")
    inv_v = analyze_inventory_slots(store, voli_5_comp, profile="TANK")
    assert inv_v.is_full_build is False
    assert inv_v.components == ("1031",)
    _, _, _, hint_v_miss = compute_item_buy_now(store, "2504", voli_5_comp, 4000.0)
    assert hint_v_miss == "格子已满且无本件散件，先合已有散件成装或腾位再出【败魔】"
    _, aff_v_hit, _, hint_v_hit = compute_item_buy_now(store, "3075", voli_5_comp, 4000.0)
    assert aff_v_hit is True and "直接合成【荆棘之甲】" in hint_v_hit

    _, recs_v = optimize_next_items(store, "106", voli_5_comp, 4000.0, (), (), (), limit=15)
    rec_kaenic = next(r for r in recs_v if r.item_id == "2504")
    assert "满格无散件" in rec_kaenic.tags
    assert "格子已满且无本件散件，优先合成已有散件成装" in rec_kaenic.reasons

    # 3. 6 slots occupied with NO in-progress components (4 completes + 1001 boots + 2051 Guardian's Horn)
    no_comp_full = ("3084", "3068", "3065", "2502", "1001", "2051")
    inv_nc = analyze_inventory_slots(store, no_comp_full, profile="TANK")
    assert inv_nc.is_full_build is False
    assert inv_nc.occupied_slots == 6
    assert inv_nc.components == ()
    _, _, _, hint_nc = compute_item_buy_now(store, "2504", no_comp_full, 4000.0)
    assert hint_nc == "格子已满，先腾出装备栏位再出【败魔】"
    _, recs_nc = optimize_next_items(store, "106", no_comp_full, 4000.0, (), (), (), limit=15)
    rec_kaenic_nc = next(r for r in recs_nc if r.item_id == "2504")
    assert "格子已满，先腾出装备栏位再出新装" in rec_kaenic_nc.reasons
    assert not any("散件" in rsn for rsn in rec_kaenic_nc.reasons)


def test_multi_force_quest_prioritize_preserves_sunk_component_order() -> None:
    """_prioritize_unowned_multi_force_items respects sunk component investment across all 3 plan callers."""
    store = _load_1624_store()

    # a) 1361 Leona holding 6660 + 3211 (2150G invested in 6664 vs 900G in 3068) -> 6664 1st, 3068 2nd
    thr_a, recs_a = optimize_next_items(store, "89", ("6660", "3211"), 1500.0, ["1361"], (), (), limit=8)
    plan_a = build_next_buy_plan(store, "89", ("6660", "3211"), 1500.0, recs_a, threat=thr_a, selected_augments=["1361"])
    assert plan_a is not None
    assert plan_a.target.item_id == "6664"
    assert plan_a.remaining_build_ids[:2] == ("6664", "3068")
    for old_plan in (["3068", "6664", "3084", "3075"], ["3084", "3075", "2502"]):
        for ao in (False, True):
            l_p, p_p = reconcile_match_build_plan(
                store,
                ("6660", "3211"),
                old_plan,
                old_plan[0],
                list(plan_a.remaining_build_ids),
                allow_overhaul=ao,
                hero_id="89",
                selected_augments=["1361"],
                threat=thr_a,
            )
            l_t, p_t, _ = reconcile_match_build_plan_with_trace(
                store,
                ("6660", "3211"),
                old_plan,
                old_plan[0],
                list(plan_a.remaining_build_ids),
                allow_overhaul=ao,
                hero_id="89",
                selected_augments=["1361"],
                threat=thr_a,
            )
            assert (l_p, p_p) == (l_t, p_t)
            assert l_t == "6664"
            assert p_t[:2] == ["6664", "3068"]

    # b) 1045 Lux holding 3802 + 2508 (2100G invested in 2503 vs 900G in 6653) -> 2503 1st, 6653 2nd
    thr_b, recs_b = optimize_next_items(store, "99", ("3802", "2508"), 1500.0, ["1045"], (), (), limit=8)
    plan_b = build_next_buy_plan(store, "99", ("3802", "2508"), 1500.0, recs_b, threat=thr_b, selected_augments=["1045"])
    assert plan_b is not None
    assert plan_b.target.item_id == "2503"
    assert plan_b.remaining_build_ids[:2] == ("2503", "6653")
    for old_plan in (["6653", "2503", "3116", "4645"], ["6655", "4645", "3089"]):
        for ao in (False, True):
            l_p, p_p = reconcile_match_build_plan(
                store,
                ("3802", "2508"),
                old_plan,
                old_plan[0],
                list(plan_b.remaining_build_ids),
                allow_overhaul=ao,
                hero_id="99",
                selected_augments=["1045"],
                threat=thr_b,
            )
            l_t, p_t, _ = reconcile_match_build_plan_with_trace(
                store,
                ("3802", "2508"),
                old_plan,
                old_plan[0],
                list(plan_b.remaining_build_ids),
                allow_overhaul=ao,
                hero_id="99",
                selected_augments=["1045"],
                threat=thr_b,
            )
            assert (l_p, p_p) == (l_t, p_t)
            assert l_t == "2503"
            assert p_t[:2] == ["2503", "6653"]

    # c) 2141 Sion holding 1011 + 3077 (2100G invested in 3748 vs 1200G in 3074/6698)
    thr_c, recs_c = optimize_next_items(store, "14", ("1011", "3077"), 1500.0, ["2141"], (), (), limit=8)
    plan_c = build_next_buy_plan(store, "14", ("1011", "3077"), 1500.0, recs_c, threat=thr_c, selected_augments=["2141"])
    assert plan_c is not None
    assert plan_c.target.item_id == "3748"
    assert plan_c.remaining_build_ids[0] == "3748"
    assert set(plan_c.remaining_build_ids[:3]) == {"3748", "3074", "6698"}
    for old_plan, ao, expect_second in (
        (["3074", "3748", "6698", "3053"], False, "3074"),
        (["3074", "3748", "6698", "3053"], True, "3074"),
        (["3748", "3074", "6698", "3053"], False, "3074"),
        (["3748", "3074", "6698", "3053"], True, "6698"),
    ):
        l_p, p_p = reconcile_match_build_plan(
            store,
            ("1011", "3077"),
            old_plan,
            old_plan[0],
            list(plan_c.remaining_build_ids),
            allow_overhaul=ao,
            hero_id="14",
            selected_augments=["2141"],
            threat=thr_c,
        )
        l_t, p_t, _ = reconcile_match_build_plan_with_trace(
            store,
            ("1011", "3077"),
            old_plan,
            old_plan[0],
            list(plan_c.remaining_build_ids),
            allow_overhaul=ao,
            hero_id="14",
            selected_augments=["2141"],
            threat=thr_c,
        )
        assert (l_p, p_p) == (l_t, p_t)
        assert l_t == "3748"
        assert p_t[0] == "3748"
        assert p_t[1] == expect_second
        assert set(p_t[:3]) == {"3748", "3074", "6698"}
    # Also verify canonicalized 6-digit ARAM item IDs honor base_pos ordering
    assert _prioritize_unowned_multi_force_items(
        store,
        ["223074", "223748", "6698", "3053"],
        ("1011", "3077"),
        ["2141"],
        "14",
        limit=4,
    )[:3] == ["3748", "3074", "6698"]
