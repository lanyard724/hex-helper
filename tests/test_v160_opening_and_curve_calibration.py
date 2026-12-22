"""Regression tests for HexHelper v1.6.0 opening guardian stratification and mid-late item curve."""

from __future__ import annotations

import json
from pathlib import Path

from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.matchup_optimizer import (
    _MELEE_AP_SKIRMISH_HERO_IDS,
    _NON_MARKSMAN_RANGED_HERO_IDS,
    _STARTER_GUARDIAN_IDS,
    analyze_inventory_slots,
    build_next_buy_plan,
    compute_aram_opening_buy_hint,
    optimize_next_items,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLED_ROOT = REPO_ROOT / "build" / "bundled_seed"
BUNDLED_STATIC = BUNDLED_ROOT / "static"
BUNDLED_NORMAL = BUNDLED_ROOT / "datasets" / "16.23" / "normal"


def _load_bundled_store() -> DataStore:
    assert (BUNDLED_STATIC / "ddragon_items.json").is_file()
    assert (BUNDLED_NORMAL / "heroes.json").is_file()
    static = StaticAssetsManager(BUNDLED_ROOT, fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "bundled_seed", False),
        BUNDLED_NORMAL,
    )
    return store


def test_opening_hero_sets_exist_in_tencent_heroes() -> None:
    raw = json.loads((BUNDLED_STATIC / "tencent_heroes.json").read_text(encoding="utf-8"))
    heroes = (
        {str(h["heroId"]) for h in raw.get("hero", [])}
        if isinstance(raw, dict) and "hero" in raw
        else set(map(str, raw))
    )
    assert sorted(_MELEE_AP_SKIRMISH_HERO_IDS - heroes) == []
    assert sorted(_NON_MARKSMAN_RANGED_HERO_IDS - heroes) == []


def test_opening_1400g_guardian_stratification_positive_and_negative() -> None:
    from hex_helper.data.provider import ItemRecStat

    store = _load_bundled_store()
    # Ensure 6676 is in Aatrox's candidate pool for deterministic double-lethality discount verification
    store._item_recs.setdefault("266", {}).setdefault("6676", ItemRecStat("6676", 40, 20, 0.50, False))

    # 1. 近战/技能型 AD（剑魔 266 / 安蓓萨 799 / 劫 238）：主推 3177 守护者之刃
    for hid in ("266", "799", "238"):
        hint_6699 = compute_aram_opening_buy_hint(store, "AD", "6699", (), 1400.0, 20.0, hero_id=hid)
        assert hint_6699.startswith("开局1400G：守护者之刃(950G)+长剑(350G)")
        assert "残暴之力" in hint_6699
        assert len(hint_6699.split(" · ")[0]) <= 32 and len(hint_6699) <= 72

        hint_6697 = compute_aram_opening_buy_hint(store, "AD", "6697", (), 1400.0, 20.0, hero_id=hid)
        assert hint_6697.startswith("开局1400G：守护者之刃(950G)+长剑(350G)")
        assert "考尔菲德的战锤" in hint_6697

    # 2. 非章节近战/拼命型 AP（龙女 102 / 阿卡丽 84 / 铁男 82）：主推 3112 守护者法球且绝不推女神之泪
    for hid in ("102", "84", "82"):
        hint = compute_aram_opening_buy_hint(store, "AP", "6653", (), 1400.0, 20.0, hero_id=hid)
        assert hint.startswith("开局1400G：守护者法球(950G)+增幅典籍(400G)")
        assert "女神之泪" not in hint
        assert len(hint.split(" · ")[0]) <= 32 and len(hint) <= 72

    # 3. 仅当首件配方明确含 3070 女神之泪（如魔宗 3004）时，配装才出现女神之泪(400G)
    tear_hint = compute_aram_opening_buy_hint(store, "AD", "3004", (), 1400.0, 20.0, hero_id="266")
    assert "守护者之刃(950G)+女神之泪(400G)" in tear_hint

    # 4. 章节法师（阿狸 103 / 拉克丝 99，首件 6655 含 3802）维持大散件主推、守护者法球次选
    for hid in ("103", "99"):
        hint = compute_aram_opening_buy_hint(store, "AP", "6655", (), 1400.0, 20.0, hero_id=hid)
        assert hint.startswith("开局1400G：遗失的章节(1200G)")
        assert "守护者法球(950G)" in hint

    # 5. 普攻暴击 ADC（女警 51 / 金克丝 222，含首件 3031 与穿甲暴击装 6676）维持大散件主推、3184 守护者战锤次选
    for hid in ("51", "222"):
        for target_id in ("3031", "6676"):
            hint = compute_aram_opening_buy_hint(store, "AD", target_id, (), 1400.0, 20.0, hero_id=hid)
            assert not hint.startswith("开局1400G：守护者")
            assert "守护者战锤(950G)" in hint

    # 6. 无 hero_id 位置参数向后兼容
    assert compute_aram_opening_buy_hint(store, "AD", "6696", (), 1400.0, 20.0).startswith(
        "开局1400G：守护者之刃(950G)"
    )
    assert "守护者战锤(950G)" in compute_aram_opening_buy_hint(store, "AD", "3031", (), 1400.0, 20.0)

    # 7. build_next_buy_plan 透传 hero_id 端到端对比（剑魔 266 vs 女警 51）与守护者槽位特征
    t_aa, r_aa = optimize_next_items(store, "266", (), 1400.0, [], (), ())
    p_aa = build_next_buy_plan(store, "266", (), 1400.0, r_aa, threat=t_aa, game_time=20.0)
    assert p_aa is not None and p_aa.is_opening_buy is True
    assert "守护者之刃(950G)" in p_aa.buy_now_hint.split(" · ")[0]
    assert {"3177", "3184", "3112", "2051"} <= _STARTER_GUARDIAN_IDS
    inv_g = analyze_inventory_slots(store, ("3177",))
    assert inv_g.occupied_slots == 1 and inv_g.complete_items == ()

    t_cait, r_cait = optimize_next_items(store, "51", (), 1400.0, [], (), ())
    p_cait = build_next_buy_plan(store, "51", (), 1400.0, r_cait, threat=t_cait, game_time=20.0)
    assert p_cait is not None and p_cait.is_opening_buy is True
    assert "守护者战锤(950G)" in p_cait.buy_now_hint
    assert not p_cait.buy_now_hint.startswith("开局1400G：守护者")

    t_jinx, r_jinx = optimize_next_items(store, "222", (), 1400.0, [], (), ())
    p_jinx = build_next_buy_plan(store, "222", (), 1400.0, r_jinx, threat=t_jinx, game_time=20.0)
    assert p_jinx is not None and p_jinx.is_opening_buy is True
    assert "守护者战锤(950G)" in p_jinx.buy_now_hint
    assert not p_jinx.buy_now_hint.startswith("开局1400G：守护者")

    # 8. 暴击型远程射手即使首件含穿甲/无暴击成装（如 6696 公理圆弧），仍保留大散件主推 + 3184 次选
    for hid in ("51", "236", "119", "104", "42", "166", "202"):
        hint = compute_aram_opening_buy_hint(store, "AD", "6696", (), 1400.0, 20.0, hero_id=hid)
        assert not hint.startswith("开局1400G：守护者")
        assert "守护者战锤(950G)" in hint

    # 9. 技能穿甲远程 AD（杰斯 126 / 韦鲁斯 110）保持 3177 守护者之刃主推
    for hid, tid in (("126", "6697"), ("110", "6699")):
        hint = compute_aram_opening_buy_hint(store, "AD", tid, (), 1400.0, 20.0, hero_id=hid)
        assert hint.startswith("开局1400G：守护者之刃(950G)")

    # 10. 6 位别名 target_item_id（126697）直接调用也经 normalize_item_id 识别配方散件
    alias_hint = compute_aram_opening_buy_hint(store, "AD", "126697", (), 1400.0, 20.0, hero_id="266")
    assert alias_hint.startswith("开局1400G：守护者之刃(950G)+长剑(350G)")
    assert "考尔菲德的战锤" in alias_hint


def test_curve_calibration_item_ids_match_ddragon() -> None:
    from hex_helper.scoring.curve_calibration import (
        AD_PERCENT_PEN_IDS,
        AP_PERCENT_PEN_IDS,
        COLLECTOR_ID,
        DEATHS_DANCE_ID,
        HUBRIS_ID,
        NON_MARKSMAN_RANGED_HERO_IDS,
        RABADON_ID,
    )

    ddragon = json.loads((BUNDLED_STATIC / "ddragon_items.json").read_text(encoding="utf-8"))
    data = ddragon.get("data", ddragon)
    expected_names = {
        HUBRIS_ID: "狂妄",
        COLLECTOR_ID: "收集者",
        DEATHS_DANCE_ID: "死亡之舞",
        RABADON_ID: "灭世者的死亡之帽",
        "3036": "多米尼克领主的致意",
        "6694": "赛瑞尔达的怨恨",
        "3033": "凡性的提醒",
        "3135": "虚空之杖",
        "3137": "蜕生",
        "8010": "放血者的诅咒",
    }
    assert AD_PERCENT_PEN_IDS == frozenset({"3036", "6694", "3033"})
    assert AP_PERCENT_PEN_IDS == frozenset({"3135", "3137", "8010"})
    assert len(NON_MARKSMAN_RANGED_HERO_IDS) >= 7
    for iid, name_part in expected_names.items():
        assert iid in data and name_part in data[iid]["name"]


def test_double_lethality_collector_discount_and_exemptions() -> None:
    from hex_helper.scoring.curve_calibration import (
        compute_double_lethality_collector_adjustment,
        is_non_crit_melee_ad_fighter,
    )

    from hex_helper.data.provider import ItemRecStat

    store = _load_bundled_store()
    # Ensure 6676 is in Aatrox's candidate pool for deterministic double-lethality discount verification
    store._item_recs.setdefault("266", {}).setdefault("6676", ItemRecStat("6676", 40, 20, 0.50, False))

    # 1. 正例：剑魔(266) 持 6697 与 6位别名 126697 且敌持 226333 时，6676 在 limit=30 非空转下分数严格降权
    enemies_dd = (
        PlayerLiveInfo("E1", "亚托克斯", "Aatrox", "CHAOS", False, 11, 3, 2, 4, ("6699", "226333", "6333"), ("闪现",)),
        PlayerLiveInfo("E2", "潘森", "Pantheon", "CHAOS", False, 11, 2, 3, 5, ("6333",), ("闪现",)),
    )
    thr_hubris, recs_aatrox_hubris = optimize_next_items(
        store, "266", ("126697",), 1600.0, [], (), enemies_dd, limit=30, collect_breakdown=True
    )
    assert thr_hubris.enemy_deaths_dance_count == 2  # 按英雄去重统计
    _, recs_aatrox_clean = optimize_next_items(
        store, "266", ("6699",), 1600.0, [], (), (), limit=30, collect_breakdown=True
    )
    rec_h = next((r for r in recs_aatrox_hubris if r.item_id == "6676"), None)
    rec_c = next((r for r in recs_aatrox_clean if r.item_id == "6676"), None)
    assert rec_h is not None and rec_c is not None
    assert rec_h.score < rec_c.score
    assert rec_h.score_breakdown["penalties"] < rec_c.score_breakdown["penalties"]

    # 2. 6位别名 667666 归一与非暴击近战刺客 劫(238) 命中校验
    assert is_non_crit_melee_ad_fighter(
        "238", "AD", 0.0, frozenset({"51", "222"}), frozenset({"157", "777"}), frozenset({"23", "41", "895"})
    ) is True
    res_zed = compute_double_lethality_collector_adjustment(
        item_id="667666",
        is_non_crit_melee_ad=True,
        owned_complete_count=1,
        has_hubris_in_plan=True,
        enemy_dd_count=1,
        enemy_armor_score=1.6,
        invested_credit=0,
        selected_aug_set=frozenset(),
    )
    assert -3.2 <= res_zed.delta <= -2.0

    # 3. 剑魔(266) 已出 6697 后 build_next_buy_plan 的后续 4 件路线不接 6676
    plan_aa = build_next_buy_plan(store, "266", ("6697",), 1600.0, recs_aatrox_hubris, threat=thr_hubris, game_time=360.0)
    assert plan_aa is not None
    assert "6676" not in plan_aa.remaining_build_ids[:2]

    # 4. 反例：暴击流 / 非射手远程 / 空 hero_id / 1320/1048/3123 海克斯 / 高沉没>=1100G 均豁免折价 0.0
    assert is_non_crit_melee_ad_fighter("", "AD", 0.0, frozenset(), frozenset(), frozenset()) is False
    for ranged_id in ("6", "150", "4", "17"):
        assert is_non_crit_melee_ad_fighter(
            ranged_id, "AD", 0.0, frozenset({"51", "222"}), frozenset({"157", "777"}), frozenset({"23", "41", "895"})
        ) is False

    for aug_id in ("1320", "1048", "3123"):
        exempt_aug = compute_double_lethality_collector_adjustment(
            item_id="6676",
            is_non_crit_melee_ad=True,
            owned_complete_count=1,
            has_hubris_in_plan=True,
            enemy_dd_count=1,
            enemy_armor_score=2.0,
            invested_credit=0,
            selected_aug_set=frozenset({aug_id}),
        )
        assert exempt_aug.delta == 0.0

    exempt_invested = compute_double_lethality_collector_adjustment(
        item_id="6676",
        is_non_crit_melee_ad=True,
        owned_complete_count=1,
        has_hubris_in_plan=True,
        enemy_dd_count=1,
        enemy_armor_score=1.6,
        invested_credit=1100,
        selected_aug_set=frozenset(),
    )
    assert exempt_invested.delta == 0.0

    exempt_adc = compute_double_lethality_collector_adjustment(
        item_id="6676",
        is_non_crit_melee_ad=False,
        owned_complete_count=1,
        has_hubris_in_plan=True,
        enemy_dd_count=1,
        enemy_armor_score=1.6,
        invested_credit=0,
        selected_aug_set=frozenset(),
    )
    assert exempt_adc.delta == 0.0


def test_midlate_curve_dd_pen_rabadon_and_hard_guards() -> None:
    from hex_helper.scoring.curve_calibration import compute_midlate_curve_adjustment

    from hex_helper.data.provider import ItemRecStat

    store = _load_bundled_store()
    # Ensure 6676 is in Aatrox's candidate pool for deterministic double-lethality discount verification
    store._item_recs.setdefault("266", {}).setdefault("6676", ItemRecStat("6676", 40, 20, 0.50, False))

    # 1. 0 成装首件门禁与 warmog_cod_active 严守（均恒返回 0.0）
    for iid in ("3089", "3036", "6694", "3033", "3135", "3137", "6333"):
        zero_res = compute_midlate_curve_adjustment(
            item_id=iid, profile="AP" if iid in ("3089", "3135", "3137") else "AD",
            is_non_crit_melee_ad=(iid in ("6333", "3036", "6694")),
            is_ranged_marksman=False, owned_complete_count=0, game_time=45.0,
            owned_norm_set=frozenset(), enemy_ad_ratio=0.6, enemy_ap_ratio=0.4,
            enemy_armor_score=1.2, enemy_mr_score=1.0, enemy_heal_score=2.0, enemy_dd_count=1,
            has_high_armor_tank=False, has_mr_stack=False, has_ad_top_threat=False,
            has_unowned_fun_special_core=False, survival_emergency=False,
            warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
            gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
            allows_ad_on_ap=False, allows_ap_on_ad=False,
        )
        assert zero_res.delta == 0.0

        warmog_res = compute_midlate_curve_adjustment(
            item_id=iid, profile="AP" if iid in ("3089", "3135", "3137") else "AD",
            is_non_crit_melee_ad=(iid in ("6333", "3036", "6694")),
            is_ranged_marksman=False, owned_complete_count=2, game_time=540.0,
            owned_norm_set=frozenset({"8010", "3065"}), enemy_ad_ratio=0.5, enemy_ap_ratio=0.5,
            enemy_armor_score=1.2, enemy_mr_score=1.0, enemy_heal_score=2.0, enemy_dd_count=0,
            has_high_armor_tank=False, has_mr_stack=False, has_ad_top_threat=False,
            has_unowned_fun_special_core=False, survival_emergency=False,
            warmog_cod_active=True, gw_override="auto", ally_has_active_gw=False,
            gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
            allows_ad_on_ap=False, allows_ap_on_ad=False,
        )
        assert warmog_res.delta == 0.0

    # 2. 近战 6333 正反例（含 226333 变体与 has_ad_top_threat 折减；排除远程与极端纯 AP 局）
    melee_dd = compute_midlate_curve_adjustment(
        item_id="226333", profile="AD", is_non_crit_melee_ad=True, is_ranged_marksman=False,
        owned_complete_count=1, game_time=420.0, owned_norm_set=frozenset({"6699"}),
        enemy_ad_ratio=0.55, enemy_ap_ratio=0.45, enemy_armor_score=1.0, enemy_mr_score=1.0,
        enemy_heal_score=0.5, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert melee_dd.delta > 0.5
    melee_dd_top_ad = compute_midlate_curve_adjustment(
        item_id="6333", profile="AD", is_non_crit_melee_ad=True, is_ranged_marksman=False,
        owned_complete_count=1, game_time=420.0, owned_norm_set=frozenset({"6699"}),
        enemy_ad_ratio=0.55, enemy_ap_ratio=0.45, enemy_armor_score=1.0, enemy_mr_score=1.0,
        enemy_heal_score=0.5, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=True, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert 0.0 < melee_dd_top_ad.delta < melee_dd.delta

    # DL-05 质变海克斯前 3 件保护缩放
    melee_dd_fun = compute_midlate_curve_adjustment(
        item_id="6333", profile="AD", is_non_crit_melee_ad=True, is_ranged_marksman=False,
        owned_complete_count=1, game_time=420.0, owned_norm_set=frozenset({"6699"}),
        enemy_ad_ratio=0.55, enemy_ap_ratio=0.45, enemy_armor_score=1.0, enemy_mr_score=1.0,
        enemy_heal_score=0.5, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=True, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert 0.0 < melee_dd_fun.delta < melee_dd.delta * 0.6

    # 远程 ADC 与极端纯 AP 局不触发 6333 加权
    ranged_dd = compute_midlate_curve_adjustment(
        item_id="6333", profile="AD", is_non_crit_melee_ad=False, is_ranged_marksman=True,
        owned_complete_count=1, game_time=420.0, owned_norm_set=frozenset({"3031"}),
        enemy_ad_ratio=0.55, enemy_ap_ratio=0.45, enemy_armor_score=1.0, enemy_mr_score=1.0,
        enemy_heal_score=0.5, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert ranged_dd.delta == 0.0
    ap_lobby_dd = compute_midlate_curve_adjustment(
        item_id="6333", profile="AD", is_non_crit_melee_ad=True, is_ranged_marksman=False,
        owned_complete_count=1, game_time=420.0, owned_norm_set=frozenset({"6699"}),
        enemy_ad_ratio=0.15, enemy_ap_ratio=0.85, enemy_armor_score=1.0, enemy_mr_score=1.0,
        enemy_heal_score=0.5, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert ap_lobby_dd.delta == 0.0

    # 3. 3033 严守 DL-08（持 3123、suppress、零回复、非暴击战士、高回复防双叠）与 3036 防双叠
    for bad_3033_kwargs in (
        {"gw_override": "suppress", "gw_pen_delta": 0.0, "is_non_crit_melee_ad": False, "enemy_heal_score": 2.5},
        {"gw_override": "auto", "gw_pen_delta": -1.2, "is_non_crit_melee_ad": False, "enemy_heal_score": 2.5},
        {"gw_override": "auto", "gw_pen_delta": 0.0, "is_non_crit_melee_ad": True, "enemy_heal_score": 2.5},
        {"gw_override": "auto", "gw_pen_delta": 0.0, "is_non_crit_melee_ad": False, "enemy_heal_score": 0.6},
    ):
        r3033 = compute_midlate_curve_adjustment(
            item_id="3033", profile="AD", is_ranged_marksman=not bad_3033_kwargs["is_non_crit_melee_ad"],
            owned_complete_count=2, game_time=660.0, owned_norm_set=frozenset({"3031", "3046"}),
            enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, enemy_armor_score=1.4, enemy_mr_score=1.0,
            enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False, has_ad_top_threat=False,
            has_unowned_fun_special_core=False, survival_emergency=False, warmog_cod_active=False,
            ally_has_active_gw=False, gw_pos_delta=0.0, hit_3036_ally_gw_bonus=False,
            allows_ad_on_ap=False, allows_ap_on_ad=False, **bad_3033_kwargs,
        )
        assert r3033.delta == 0.0

    # 5 盾高回复局 gw_pos_delta=4.5 下 3033 封顶 <= 0.6，且 3036 命中 L3389 时不双叠
    r3033_capped = compute_midlate_curve_adjustment(
        item_id="3033", profile="AD", is_non_crit_melee_ad=False, is_ranged_marksman=True,
        owned_complete_count=2, game_time=660.0, owned_norm_set=frozenset({"3031", "3046"}),
        enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, enemy_armor_score=1.6, enemy_mr_score=1.0,
        enemy_heal_score=2.8, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=4.5, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert 0.0 <= r3033_capped.delta <= 0.6

    r3036_nodup = compute_midlate_curve_adjustment(
        item_id="3036", profile="AD", is_non_crit_melee_ad=False, is_ranged_marksman=True,
        owned_complete_count=3, game_time=800.0, owned_norm_set=frozenset({"3031", "3046", "3072"}),
        enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, enemy_armor_score=2.0, enemy_mr_score=1.0,
        enemy_heal_score=2.4, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=True,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=True,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert r3036_nodup.delta <= 0.3

    # 4. 软辅不触发 3089 大帽爬坡；E2E 端到端检验（女警 51 持 3123 不催合 3033、无坦 3 格穿透与大帽 score_breakdown > 0）
    supp_rabadon = compute_midlate_curve_adjustment(
        item_id="3089", profile="SUPPORT", is_non_crit_melee_ad=False, is_ranged_marksman=False,
        owned_complete_count=2, game_time=660.0, owned_norm_set=frozenset({"6617", "6616"}),
        enemy_ad_ratio=0.5, enemy_ap_ratio=0.5, enemy_armor_score=1.0, enemy_mr_score=1.0,
        enemy_heal_score=0.5, enemy_dd_count=0, has_high_armor_tank=False, has_mr_stack=False,
        has_ad_top_threat=False, has_unowned_fun_special_core=False, survival_emergency=False,
        warmog_cod_active=False, gw_override="auto", ally_has_active_gw=False,
        gw_pos_delta=0.0, gw_pen_delta=0.0, hit_3036_ally_gw_bonus=False,
        allows_ad_on_ap=False, allows_ap_on_ad=False,
    )
    assert supp_rabadon.delta == 0.0

    # 女警 51 持 2 成装 + 3123 死刑宣告 + 高回复无坦局：3033 绝不反超冲顶（curve_calibration 保持 0.0）
    heal_enemies = (
        PlayerLiveInfo("E1", "索拉卡", "Soraka", "CHAOS", False, 12, 1, 2, 14, ("6617",), ("闪现",)),
        PlayerLiveInfo("E2", "悠米", "Yuumi", "CHAOS", False, 12, 0, 1, 16, ("6617",), ("虚弱",)),
    )
    _, recs_cait_3123 = optimize_next_items(
        store, "51", ("6676", "3031", "3123"), 2800.0, [], (), heal_enemies, game_time=660.0, limit=30, collect_breakdown=True
    )
    rec_3033_3123 = next((r for r in recs_cait_3123 if r.item_id == "3033"), None)
    assert rec_3033_3123 is None or rec_3033_3123.score_breakdown["curve_calibration"] == 0.0
    assert recs_cait_3123[0].item_id != "3033"
    assert all(r.item_id != "3033" for r in recs_cait_3123[:5])

    # 无坦局第 3 格 E2E：女警 51 (3036)、剑魔 266 (6694/6333)、阿狸 103 (3135/3137/3089) 均有正向 curve_calibration
    squishy_enemies = (
        PlayerLiveInfo("E1", "拉克丝", "Lux", "CHAOS", False, 12, 3, 4, 6, ("6655", "4645"), ("闪现",)),
        PlayerLiveInfo("E2", "凯特琳", "Caitlyn", "CHAOS", False, 12, 4, 3, 5, ("3031", "3094"), ("闪现",)),
        PlayerLiveInfo("E3", "泽拉斯", "Xerath", "CHAOS", False, 12, 2, 3, 7, ("6655", "4645"), ("闪现",)),
    )
    _, recs_ahri = optimize_next_items(
        store, "103", ("6655", "4645"), 2800.0, [], (), squishy_enemies, game_time=660.0, limit=30, collect_breakdown=True
    )
    assert recs_ahri[0].item_id == "3089"
    for iid in ("3135", "3137", "3089"):
        r_ap = next((r for r in recs_ahri if r.item_id == iid), None)
        assert r_ap is not None and r_ap.score_breakdown["curve_calibration"] > 0.0

    _, recs_ahri_s4 = optimize_next_items(
        store, "103", ("6655", "4645", "3089"), 3000.0, [], (), squishy_enemies, game_time=840.0, limit=30, collect_breakdown=True
    )
    assert any(r.item_id in ("3135", "3137") for r in recs_ahri_s4[:4])

    _, recs_cait_s3 = optimize_next_items(
        store, "51", ("6676", "3031"), 2800.0, [], (), squishy_enemies, game_time=660.0, limit=30, collect_breakdown=True
    )
    r_3036_cait = next((r for r in recs_cait_s3 if r.item_id == "3036"), None)
    assert r_3036_cait is not None and r_3036_cait.score_breakdown["curve_calibration"] > 0.0

    from hex_helper.data.provider import ItemRecStat

    store._item_recs.setdefault("266", {})["3036"] = ItemRecStat("3036", 80, 44, 0.550, False)
    store._item_recs.setdefault("266", {})["6694"] = ItemRecStat("6694", 80, 44, 0.550, False)
    store._item_recs.setdefault("266", {})["6333"] = ItemRecStat("6333", 80, 44, 0.550, False)
    _, recs_aa_s3 = optimize_next_items(
        store, "266", ("6699", "6696"), 2800.0, [], (), squishy_enemies, game_time=660.0, limit=50, collect_breakdown=True
    )
    for iid in ("6694", "3036", "6333"):
        r_aa = next((r for r in recs_aa_s3 if r.item_id == iid), None)
        assert r_aa is not None and r_aa.score_breakdown["curve_calibration"] > 0.0

    # 厄加特(6) 与 纳尔(150) 在 AD 池中作为非射手远程同样不触发近战 6333 加权
    for ranged_bruiser in ("6", "150"):
        _, recs_rb = optimize_next_items(
            store, ranged_bruiser, ("3071",), 2800.0, [], (), squishy_enemies, game_time=450.0,
            limit=30, collect_breakdown=True, preferred_profile="AD"
        )
        r_6333_rb = next((r for r in recs_rb if r.item_id == "6333"), None)
        assert r_6333_rb is not None and r_6333_rb.score_breakdown["curve_calibration"] == 0.0
