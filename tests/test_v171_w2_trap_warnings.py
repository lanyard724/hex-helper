"""Unit tests for v1.7.1 W2-5 trap_warnings leaf scoring module."""

from __future__ import annotations

import ast
import pathlib
import time
from dataclasses import dataclass

from hex_helper.scoring.quant_combat_math import WITS_END_NATURAL_WHITELIST_HERO_IDS
from hex_helper.scoring.trap_warnings import (
    LEGAL_LUDENS_HERO_IDS,
    NO_MANA_HERO_IDS,
    SlotAlternativeRec,
    TrapWarningRec,
    build_slot_alternatives,
    evaluate_trap_warnings,
)


@dataclass(frozen=True)
class _FakeThreat:
    enemy_ap_ratio: float = 0.0
    enemy_armor_score: float = 0.0
    enemy_mr_score: float = 0.0
    has_high_armor_tank: bool = False


@dataclass(frozen=True)
class _FakeRec:
    item_id: str
    name: str
    score: float
    price: int
    reasons: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


def test_leaf_module_does_not_import_matchup_optimizer_or_app() -> None:
    src = pathlib.Path("src/hex_helper/scoring/trap_warnings.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"matchup_optimizer", "app"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = set(alias.name.split("."))
                assert not (parts & forbidden), f"forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            parts = set(mod.split("."))
            assert not (parts & forbidden), f"forbidden import-from: {mod}"


def test_constants_exactness_and_disjointness() -> None:
    assert LEGAL_LUDENS_HERO_IDS == frozenset(
        {"142", "101", "99", "145", "161", "115", "63", "112", "45", "134"}
    )
    assert LEGAL_LUDENS_HERO_IDS.isdisjoint(NO_MANA_HERO_IDS)
    # Azir (268), Yorick (83), Aphelios (523) have mana and must not appear in NO_MANA_HERO_IDS.
    assert "268" not in NO_MANA_HERO_IDS
    assert "83" not in NO_MANA_HERO_IDS
    assert "523" not in NO_MANA_HERO_IDS
    for hid in ("86", "55", "84", "238", "64", "92", "8", "85", "68", "82", "36", "154", "266", "234", "875", "777", "157", "107", "240", "150", "233", "102", "421", "98"):
        assert hid in NO_MANA_HERO_IDS


def test_trap1_heavy_ap_wits_end_vs_whitelist() -> None:
    threat = _FakeThreat(enemy_ap_ratio=0.68)
    # Non-whitelist AD hero triggers trap warning (including 6-digit variant ID normalization).
    res = evaluate_trap_warnings(
        hero_id="51",
        profile="AD",
        owned_items=("3031",),
        owned_complete_count=1,
        selected_augments=(),
        threat=threat,
        ally_ap_count=1,
        candidate_ids=("223091", "3156"),
    )
    assert len(res) == 1
    w = res[0]
    assert isinstance(w, TrapWarningRec)
    assert w.item_id == "3091"
    assert w.alternative_id == "3156"
    assert w.severity == "high"
    assert len(w.reason) <= 24

    # Every hero in WITS_END_NATURAL_WHITELIST_HERO_IDS has zero false positive.
    for hid in WITS_END_NATURAL_WHITELIST_HERO_IDS:
        assert (
            evaluate_trap_warnings(
                hero_id=hid,
                profile="AD",
                owned_items=("3153",),
                owned_complete_count=1,
                selected_augments=(),
                threat=threat,
                ally_ap_count=1,
                candidate_ids=("3091",),
            )
            == ()
        )


def test_trap2_low_ally_ap_abyssal_mask() -> None:
    threat = _FakeThreat(enemy_ap_ratio=0.58)
    res = evaluate_trap_warnings(
        hero_id="12",
        profile="TANK",
        owned_items=("3050",),
        owned_complete_count=1,
        selected_augments=(),
        threat=threat,
        ally_ap_count=1,
        candidate_ids=("8020", "2504"),
    )
    assert len(res) == 1
    assert res[0].item_id == "8020"
    assert res[0].alternative_id == "2504"
    assert res[0].severity == "medium"
    assert len(res[0].reason) <= 24

    # Ally AP >= 2 does not trigger.
    assert (
        evaluate_trap_warnings(
            hero_id="12",
            profile="TANK",
            owned_items=("3050",),
            owned_complete_count=1,
            selected_augments=(),
            threat=threat,
            ally_ap_count=2,
            candidate_ids=("8020", "2504"),
        )
        == ()
    )


def test_trap3_high_armor_bork_over_ldr() -> None:
    res = evaluate_trap_warnings(
        hero_id="222",
        profile="AD",
        owned_items=("3031",),
        owned_complete_count=1,
        selected_augments=(),
        threat=_FakeThreat(enemy_armor_score=2.8, has_high_armor_tank=True),
        ally_ap_count=1,
        candidate_ids=("3153", "3036"),
    )
    assert len(res) == 1
    assert res[0].item_id == "3153"
    assert res[0].alternative_id == "3036"
    assert res[0].severity == "high"
    assert len(res[0].reason) <= 24

    # Already owns LDR -> no warning.
    assert (
        evaluate_trap_warnings(
            hero_id="222",
            profile="AD",
            owned_items=("3031", "3036"),
            owned_complete_count=2,
            selected_augments=(),
            threat=_FakeThreat(enemy_armor_score=3.0, has_high_armor_tank=True),
            ally_ap_count=1,
            candidate_ids=("3153",),
        )
        == ()
    )


def test_trap4_control_tank_slot0_heartsteel_and_1152_exempt() -> None:
    res = evaluate_trap_warnings(
        hero_id="111",  # 诺提勒斯
        profile="TANK",
        owned_items=(),
        owned_complete_count=0,
        selected_augments=(),
        threat=_FakeThreat(enemy_ap_ratio=0.35),
        ally_ap_count=2,
        candidate_ids=("3084", "3050"),
    )
    assert len(res) == 1
    assert res[0].item_id == "3084"
    assert res[0].alternative_id == "3050"
    assert res[0].severity == "high"
    assert len(res[0].reason) <= 24

    # 1152 quest flow exempts control tank cleanly.
    assert (
        evaluate_trap_warnings(
            hero_id="111",
            profile="TANK",
            owned_items=(),
            owned_complete_count=0,
            selected_augments=("1152",),
            threat=_FakeThreat(enemy_ap_ratio=0.35),
            ally_ap_count=2,
            candidate_ids=("3084", "3050"),
        )
        == ()
    )

    # Whitelist augment (e.g. 1353) also exempts.
    assert (
        evaluate_trap_warnings(
            hero_id="89",
            profile="TANK",
            owned_items=(),
            owned_complete_count=0,
            selected_augments=("1353",),
            threat=_FakeThreat(enemy_ap_ratio=0.35),
            ally_ap_count=2,
            candidate_ids=("3084", "3050"),
        )
        == ()
    )


def test_trap5_no_mana_and_late_lost_chapter_plus_legal_ludens_safe() -> None:
    # Manaless AP hero picking Malignance/Torch/Luden's always triggers high-severity warning.
    res_akali = evaluate_trap_warnings(
        hero_id="84",
        profile="AP",
        owned_items=(),
        owned_complete_count=0,
        selected_augments=(),
        threat=_FakeThreat(enemy_mr_score=1.0),
        ally_ap_count=2,
        candidate_ids=("226655", "4645"),
    )
    assert len(res_akali) == 1
    assert res_akali[0].item_id == "6655"
    assert res_akali[0].alternative_id == "4645"
    assert res_akali[0].severity == "high"
    assert len(res_akali[0].reason) <= 24

    # Legal Luden's champions at 0 or 1 completed items: zero false positives.
    for hid in ("142", "101", "99", "145"):
        for cnt in (0, 1):
            assert (
                evaluate_trap_warnings(
                    hero_id=hid,
                    profile="AP",
                    owned_items=("4645",) if cnt == 1 else (),
                    owned_complete_count=cnt,
                    selected_augments=(),
                    threat=_FakeThreat(enemy_mr_score=0.5),
                    ally_ap_count=2,
                    candidate_ids=("6655", "2503", "3118"),
                )
                == ()
            )

    # Late game (2+ completed, no 3802, no exempt aug) triggers warning switching to 3135 vs MR.
    res_late = evaluate_trap_warnings(
        hero_id="99",
        profile="AP",
        owned_items=("4645", "3089"),
        owned_complete_count=2,
        selected_augments=(),
        threat=_FakeThreat(enemy_mr_score=2.4),
        ally_ap_count=2,
        candidate_ids=("2503",),
    )
    assert len(res_late) == 1
    assert res_late[0].item_id == "2503"
    assert res_late[0].alternative_id == "3135"
    assert len(res_late[0].reason) <= 24

    # Exempt by holding Lost Chapter (3802) or augments 1056/1311/2062.
    assert (
        evaluate_trap_warnings(
            hero_id="99",
            profile="AP",
            owned_items=("4645", "3089", "223802"),
            owned_complete_count=2,
            selected_augments=(),
            threat=_FakeThreat(),
            ally_ap_count=2,
            candidate_ids=("3118",),
        )
        == ()
    )
    for exempt_aug in ("1056", "1311", "2062"):
        assert (
            evaluate_trap_warnings(
                hero_id="99",
                profile="AP",
                owned_items=("4645", "3089"),
                owned_complete_count=2,
                selected_augments=(exempt_aug,),
                threat=_FakeThreat(),
                ally_ap_count=2,
                candidate_ids=("6655",),
            )
            == ()
        )

    # Non-empty candidate list with no Lost Chapter starter suppresses late LC fallback warning (DL-11 m-1).
    assert (
        evaluate_trap_warnings(
            hero_id="99",
            profile="AP",
            owned_items=("4645", "3089"),
            owned_complete_count=2,
            selected_augments=(),
            threat=_FakeThreat(enemy_mr_score=2.4),
            ally_ap_count=2,
            candidate_ids=("3135", "3157"),
        )
        == ()
    )

    # AP-leaning HYBRID Kaisa skips physical 3153->3036 armor-pen warning (DL-11 M-2).
    assert (
        evaluate_trap_warnings(
            hero_id="145",
            profile="HYBRID",
            owned_items=("3087", "4645", "2510"),
            owned_complete_count=3,
            selected_augments=(),
            threat=_FakeThreat(enemy_armor_score=3.4, has_high_armor_tank=True),
            ally_ap_count=2,
            candidate_ids=("3135", "3089"),
            owned_item_lean="AP",
        )
        == ()
    )


def test_max_warnings_cap_and_owned_suppression() -> None:
    threat = _FakeThreat(enemy_ap_ratio=0.72, enemy_armor_score=3.4, has_high_armor_tank=True)
    res = evaluate_trap_warnings(
        hero_id="51",
        profile="HYBRID",
        owned_items=("4645", "3089"),
        owned_complete_count=2,
        selected_augments=(),
        threat=threat,
        ally_ap_count=1,
        candidate_ids=("3091", "3153", "6655"),
        max_warnings=2,
    )
    assert len(res) == 2
    for w in res:
        assert w.severity in ("high", "medium")
        assert len(w.reason) <= 24

    # Already holding 3091 suppresses reporting "avoid 3091".
    res_owned = evaluate_trap_warnings(
        hero_id="51",
        profile="AD",
        owned_items=("3091",),
        owned_complete_count=1,
        selected_augments=(),
        threat=_FakeThreat(enemy_ap_ratio=0.72),
        ally_ap_count=1,
        candidate_ids=("3091",),
    )
    assert res_owned == ()


def test_build_slot_alternatives_tags_and_dedup() -> None:
    pool = (
        _FakeRec("2504", "败魔", 10.2, 2900, ("重AP魔抗盾",), ("防AP",)),
        _FakeRec("222504", "败魔", 9.8, 2900, ("重复变体",), ("防AP",)),
        _FakeRec("8020", "深渊面具", 9.9, 2650, ("全队法伤增幅",), ("重AP团战增伤",)),
        _FakeRec("3190", "钢铁烈阳之匣", 9.4, 2200, ("群体护盾保脆皮",), ("保排护核",)),
        _FakeRec("3050", "基克的聚合", 8.7, 2200, ("开团增伤",), ("开团协同",)),
    )
    alts = build_slot_alternatives(
        pool,
        threat=_FakeThreat(enemy_ap_ratio=0.68),
        ally_ap_count=3,
        my_profile="TANK",
        max_count=3,
    )
    assert len(alts) == 3
    assert [a.item_id for a in alts] == ["2504", "8020", "3190"]
    assert alts[0].scene_tag == "抗法优先"
    assert alts[1].scene_tag == "己方多AP"
    assert alts[2].scene_tag == "保脆皮"
    for alt in alts:
        assert isinstance(alt, SlotAlternativeRec)
        assert 1 <= len(alt.scene_tag) <= 8

    # Custom overly long tag still clipped safely to <= 8 chars.
    long_tag_pool = (_FakeRec("9999", "自定义装", 5.0, 2000, (), ("这是一个超过八个字的长标签",)),)
    alts_fallback = build_slot_alternatives(
        (_FakeRec("9998", "首件装", 6.0, 2500, (), ()), *long_tag_pool),
        threat=None,
        max_count=2,
    )
    assert len(alts_fallback) == 2
    assert alts_fallback[0].scene_tag == "核心首选"
    assert len(alts_fallback[1].scene_tag) <= 8


def test_performance_100_calls_under_5ms_avg() -> None:
    threat = _FakeThreat(enemy_ap_ratio=0.68, enemy_armor_score=3.1, enemy_mr_score=2.2, has_high_armor_tank=True)
    pool = (
        _FakeRec("3156", "玛莫提乌斯之噬", 10.5, 3100, ("抗法护盾",), ("防AP",)),
        _FakeRec("3036", "多米尼克领主的致意", 10.1, 3300, ("打坦穿甲",), ("打坦对策",)),
        _FakeRec("3033", "凡性的提醒", 9.6, 3300, ("重伤穿甲",), ("重伤",)),
        _FakeRec("6695", "巨蛇之牙", 9.2, 2500, ("破盾",), ("破盾",)),
    )
    start = time.perf_counter()
    for _ in range(100):
        warns = evaluate_trap_warnings(
            hero_id="51",
            profile="AD",
            owned_items=("3031", "3094"),
            owned_complete_count=2,
            selected_augments=(),
            threat=threat,
            ally_ap_count=1,
            candidate_ids=("3091", "3153", "3156", "3036"),
            max_warnings=2,
        )
        alts = build_slot_alternatives(pool, threat=threat, ally_ap_count=1, my_profile="AD", max_count=3)
        assert len(warns) == 2
        assert len(alts) == 3
    avg_ms = (time.perf_counter() - start) * 1000.0 / 100.0
    assert avg_ms < 5.0, f"avg call too slow: {avg_ms:.3f}ms"
