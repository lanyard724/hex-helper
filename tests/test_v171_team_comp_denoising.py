"""Tests for v1.71 team-comp true/false tank splitting, build quality weighting, and role denoising."""

from __future__ import annotations

from itertools import combinations
import math
from pathlib import Path
import time

from PySide6.QtWidgets import QApplication, QLabel

from hex_helper.data.provider import CoreBuild, HeroStat, ItemStaticInfo
from hex_helper.game.models import ChampSelectState
from hex_helper.scoring.build_eval_benchmark import load_1624_benchmark_store
from hex_helper.scoring.team_comp import (
    _HeroFeat,
    _JUGGERNAUT_HERO_IDS,
    _MIXED_MAGIC_MARKSMAN_HERO_IDS,
    _core_build_quality_weight,
    _extract_feat,
    _score_five,
    analyze_champ_select_pool,
    classify_hero_role,
    is_true_engage_tank,
)
from hex_helper.scoring.matchup_optimizer import HIGH_CC_HEROES
from hex_helper.ui.champ_select_ui import ChampSelectOverlay, analyze_team_needs

SEED_ROOT = Path(__file__).resolve().parent.parent / "build" / "bundled_seed"


class _SyntheticStore:
    def __init__(
        self,
        heroes: dict[str, HeroStat],
        core_builds: dict[str, list[object]],
        items: dict[str, ItemStaticInfo] | None = None,
    ) -> None:
        self._heroes = heroes
        self._core_builds = core_builds
        self._items = items or {
            "tank": ItemStaticInfo(
                "tank",
                "心之钢",
                3000,
                stats={"FlatHPPoolMod": 900.0, "FlatArmorMod": 60.0, "FlatSpellBlockMod": 40.0},
            ),
            "ad": ItemStaticInfo(
                "ad",
                "无尽之刃",
                3400,
                stats={"FlatPhysicalDamageMod": 80.0, "FlatCritChanceMod": 0.25},
            ),
            "ap": ItemStaticInfo(
                "ap",
                "卢登的伙伴",
                2850,
                stats={"FlatMagicDamageMod": 100.0},
            ),
        }

    def get_hero(self, hid: str) -> HeroStat | None:
        return self._heroes.get(str(hid))

    def get_core_builds(self, hid: str) -> list[object]:
        return list(self._core_builds.get(str(hid), ()))

    def get_item_info(self, iid: str) -> ItemStaticInfo | None:
        return self._items.get(str(iid))


def _mk_hero(hid: str, name: str, wr: float = 0.50, rank: int = 50) -> HeroStat:
    return HeroStat(hid, name, name, games=15000, wins=int(15000 * wr), win_rate=wr, pick_rate=0.05, rank=rank)


def test_core_build_quality_weight_formula_and_missing_win_rate_fallback() -> None:
    expected_best = (1000 ** 0.35) * math.exp(0.0) * 1.0
    assert math.isclose(_core_build_quality_weight(1000, 0.53, 0.53), expected_best, rel_tol=1e-9)

    expected_low_wr = (36000 ** 0.35) * math.exp(22.0 * (0.46 - 0.53)) * 1.0
    assert math.isclose(_core_build_quality_weight(36000, 0.46, 0.53), expected_low_wr, rel_tol=1e-9)
    assert expected_best > expected_low_wr

    # Small sample dampening floor at 0.05
    expected_tiny = (1 ** 0.35) * math.exp(0.0) * 0.05
    assert math.isclose(_core_build_quality_weight(0, 0.55, 0.55), expected_tiny, rel_tol=1e-9)

    # Fake CoreBuild lacking win_rate attribute must fall back cleanly to 0.50
    class _BareBuild:
        def __init__(self, items: tuple[str, ...], games: int) -> None:
            self.items = items
            self.games = games

    store = _SyntheticStore(
        heroes={"999": _mk_hero("999", "测试坦克")},
        core_builds={"999": [_BareBuild(("tank",), 500)]},
    )
    assert classify_hero_role("999", store) == "TANK"  # type: ignore[arg-type]


def test_seed_1624_restores_malphite_ashe_and_excludes_mixed_magic_marksmen() -> None:
    store = load_1624_benchmark_store(SEED_ROOT)

    # 22 艾希: remains AD and is NOT an engage tank despite CC kit
    assert classify_hero_role("22", store) == "AD"
    assert is_true_engage_tank("22", store) is False

    # 14 赛恩, 111 诺提勒斯, 89 蕾欧娜, 12 阿利斯塔 & 516 奥恩 recover true engage TANK classification
    for tank_hid in ("14", "111", "89", "12", "516"):
        assert classify_hero_role(tank_hid, store) == "TANK"
        assert is_true_engage_tank(tank_hid, store) is True

    # Mixed/magic marksmen never masquerade as pure physical AD fill
    for hid in _MIXED_MAGIC_MARKSMAN_HERO_IDS:
        assert classify_hero_role(hid, store) != "AD", f"hero {hid} should not classify as pure AD"

    # Juggernauts are never true engage tanks in 16.24 seed
    for hid in ("36", "223", "875", "82", "86"):
        assert is_true_engage_tank(hid, store) is False, f"juggernaut {hid} must not be engage tank"

    # Soft-support enchanters (especially 350 Yuumi with 6617+2526+3109) must never be classified as TANK / engage frontline
    for hid in ("16", "37", "40", "117", "267", "350", "427", "902"):
        assert classify_hero_role(hid, store) != "TANK", f"enchanter {hid} must not classify as TANK"
        assert is_true_engage_tank(hid, store) is False, f"enchanter {hid} must not be engage tank"


def test_juggernauts_do_not_trigger_fake_frontline_jump_while_engage_tanks_do() -> None:
    # Exact frontline delta verification: 0 tank (-9.5) vs 1 non-engage juggernaut (-8.2) = +1.3 (not +6.5)
    f_ap = _HeroFeat("p1", "法师", "AP", 0.50, False, False, 0.0, 0.0, False, 0.0)
    f_ad = _HeroFeat("d1", "射手", "AD", 0.50, False, False, 0.0, 0.0, False, 0.0)
    f_jug = _HeroFeat("j1", "重装", "TANK", 0.50, False, False, 0.0, 0.0, False, 0.0)
    f_eng = _HeroFeat("e1", "开团坦", "TANK", 0.50, False, False, 0.0, 0.0, True, 0.0)

    s_zero = _score_five((f_ap, f_ap, f_ad, f_ad, f_ap), "climb")
    s_jug = _score_five((f_ap, f_ap, f_ad, f_ad, f_jug), "climb")
    s_eng = _score_five((f_ap, f_ap, f_ad, f_ad, f_eng), "climb")
    assert math.isclose(s_jug - s_zero, 1.3, abs_tol=1e-6)
    assert math.isclose(s_eng - s_zero, 15.0, abs_tol=1e-6)

    # 4 squishies + 1 replaced slot, bench with Mundo(36)/Tahm(223)/Sett(875)/tank-Morde(82) vs Alistar(12)/Rell(526)/Malphite(54)
    heroes = {
        "9001": _mk_hero("9001", "射手甲", 0.50),
        "9002": _mk_hero("9002", "射手乙", 0.50),
        "9003": _mk_hero("9003", "法师甲", 0.50),
        "9004": _mk_hero("9004", "法师乙", 0.50),
        "9005": _mk_hero("9005", "我的法师", 0.50),
        "36": _mk_hero("36", "蒙多医生", 0.50),
        "223": _mk_hero("223", "塔姆", 0.50),
        "875": _mk_hero("875", "瑟提", 0.50),
        "82": _mk_hero("82", "莫德凯撒", 0.50),
        "12": _mk_hero("12", "阿利斯塔", 0.50),
        "526": _mk_hero("526", "芮尔", 0.50),
        "54": _mk_hero("54", "墨菲特", 0.50),
    }
    cb_ap = [CoreBuild(("ap",), True, 5000, 2500, 0.50, 0.4)]
    cb_ad = [CoreBuild(("ad",), True, 5000, 2500, 0.50, 0.4)]
    cb_tk = [CoreBuild(("tank",), True, 5000, 2500, 0.50, 0.4)]
    builds: dict[str, list[object]] = {
        "9001": cb_ad,
        "9002": cb_ad,
        "9003": cb_ap,
        "9004": cb_ap,
        "9005": cb_ap,
        "36": cb_tk,
        "223": cb_tk,
        "875": cb_tk,
        "82": cb_tk,  # tank-item-shifted Mordekaiser
        "12": cb_tk,
        "526": cb_tk,
        "54": cb_tk,
    }
    store = _SyntheticStore(heroes, builds)

    res = analyze_champ_select_pool(
        my_hero_id="9005",
        team_hero_ids=("9001", "9002", "9003", "9004", "9005"),
        bench_hero_ids=("36", "223", "875", "82", "12", "526", "54"),
        store=store,  # type: ignore[arg-type]
        goal_mode="climb",
    )

    for jid in ("36", "223", "875", "82"):
        assert is_true_engage_tank(jid, store) is False  # type: ignore[arg-type]
        delta, reason = res.swap_deltas[jid]
        assert reason not in ("补重装前排", "补前排开团"), f"unexpected reason for {jid}: {reason}"
        assert delta < 5.0, f"juggernaut {jid} got inflated delta={delta}"

    for eid in ("12", "526", "54"):
        assert is_true_engage_tank(eid, store) is True  # type: ignore[arg-type]
        delta, reason = res.swap_deltas[eid]
        assert reason == "补前排开团", f"expected engage reason for {eid}, got {reason}"
        assert delta >= 14.0, f"engage tank {eid} delta too low: {delta}"

    assert res.best_swap is not None
    assert res.best_swap.hero_id in ("12", "526", "54")
    assert res.best_swap.reason == "补前排开团"

    # Verify _find_best_five matches brute-force _score_five across juggernaut/engage mix (including 4-tank case)
    all_ids = ("9001", "9002", "9003", "9004", "36", "223", "875", "82", "12", "526")
    feats = [f for hid in all_ids if (f := _extract_feat(hid, store)) is not None]  # type: ignore[arg-type]
    bf_res = analyze_champ_select_pool(
        my_hero_id="9001",
        team_hero_ids=all_ids[:5],
        bench_hero_ids=all_ids[5:],
        store=store,  # type: ignore[arg-type]
        goal_mode="climb",
    )
    assert bf_res.best_five is not None
    expected_best = max(_score_five(comb, "climb") for comb in combinations(feats, 5))
    assert bf_res.best_five.score == expected_best


def test_champ_select_ui_warns_when_team_only_has_juggernaut_tank(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    store = load_1624_benchmark_store(SEED_ROOT)

    # 2 AD (22 艾希, 236 卢锡安) + 2 AP (99 拉克丝, 103 阿狸) + 1 non-engage juggernaut (36 蒙多医生)
    msg_jug, warn_jug, needed_jug = analyze_team_needs(("22", "236", "99", "103", "36"), store)
    assert warn_jug is True
    assert "TANK" in needed_jug
    assert "缺开团前排" in msg_jug
    assert "阵容均衡" not in msg_jug

    # Replacing Mundo with true engage tank Alistar (12) achieves balanced comp
    msg_eng, warn_eng, needed_eng = analyze_team_needs(("22", "236", "99", "103", "12"), store)
    assert warn_eng is False
    assert needed_eng == set()
    assert msg_eng.startswith("✓ 阵容均衡")

    # Overlay bench must not put [补前排] gap badge on Mundo (36) while placing it on Alistar (12)
    orig_icons_dir = store.static.icons_dir
    store.static.icons_dir = tmp_path
    try:
        ov = ChampSelectOverlay()
        ov.update_state(
            ChampSelectState(
                queue_id=2400,
                game_mode="KIWI",
                is_mayhem=True,
                my_hero_id="99",
                team_hero_ids=("22", "236", "99", "103", "36"),
                bench_hero_ids=("875", "12"),
            ),
            store,
        )
        app.processEvents()
        all_labels = [lbl.text() for lbl in ov.rows_body.findChildren(QLabel)]
        assert any("补前排" in t for t in all_labels)
        # Ensure Sett row (non-engage juggernaut) doesn't carry [补前排]
        sett_idx = next(i for i, t in enumerate(all_labels) if "瑟提" in t)
        alistar_idx = next(i for i, t in enumerate(all_labels) if "阿利斯塔" in t)
        assert alistar_idx < sett_idx
        assert "[补前排]" not in all_labels[sett_idx + 1]
        ov.close()
        app.processEvents()
    finally:
        store.static.icons_dir = orig_icons_dir


def test_seed_1624_all_173_heroes_role_regression_and_c15_5_perf() -> None:
    store = load_1624_benchmark_store(SEED_ROOT)
    heroes = store.all_heroes()
    assert len(heroes) == 173

    role_counts: dict[str, int] = {"AP": 0, "AD": 0, "TANK": 0, "SUPPORT": 0}
    engage_count = 0
    for h in heroes:
        role = classify_hero_role(h.hero_id, store)
        assert role in ("AP", "AD", "TANK", "SUPPORT")
        role_counts[role] += 1
        eng = is_true_engage_tank(h.hero_id, store)
        if eng:
            assert role == "TANK"
            engage_count += 1
        if h.hero_id in _JUGGERNAUT_HERO_IDS and h.name not in HIGH_CC_HEROES:
            assert eng is False, f"juggernaut {h.hero_id} ({h.name}) must not be engage tank"

    assert role_counts["TANK"] >= 15
    assert role_counts["AD"] >= 20
    assert role_counts["AP"] >= 40
    assert role_counts["SUPPORT"] >= 10
    assert engage_count >= 12

    pool_ids = [h.hero_id for h in heroes[:15]]
    t0 = time.perf_counter()
    res = analyze_champ_select_pool(
        my_hero_id=pool_ids[0],
        team_hero_ids=pool_ids[:5],
        bench_hero_ids=pool_ids[5:],
        store=store,
        goal_mode="climb",
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res.best_five is not None
    assert res.best_five.evaluated_combos == 3003
    assert elapsed_ms < 40.0


def test_v171_p2_champ_select_blind_audit_invariants_and_truthful_reasons() -> None:
    store = load_1624_benchmark_store(SEED_ROOT)

    # 1. Kit-faithful role & engage classification across previously misclassified champions
    assert classify_hero_role("517", store) == "AP"  # Sylas never masquerades as AD
    for phys_id in ("5", "19", "24", "235"):  # Xin Zhao, Warwick, Jax, Senna
        assert classify_hero_role(phys_id, store) != "AP", f"hero {phys_id} must not classify as AP"
    for ench_id in ("16", "37", "40", "43", "117", "267", "350", "427", "888", "902"):
        assert classify_hero_role(ench_id, store) == "SUPPORT", f"enchanter {ench_id} must be SUPPORT"
        ft = _extract_feat(ench_id, store)
        assert ft is not None and ft.damage_profile == "LOW" and ft.has_sustain is True

    # Rakan (497) & Leona (89) recover true engage tank + CC
    for eid in ("497", "89"):
        ft = _extract_feat(eid, store)
        assert ft is not None and ft.role == "TANK" and ft.is_engage_tank is True and ft.has_cc is True

    # Non-engage / Heartsteel-drift / Warden heroes never classify as engage tank
    for non_eng in ("6", "50", "131", "150", "421", "44", "78", "98", "201"):
        assert is_true_engage_tank(non_eng, store) is False, f"hero {non_eng} must not be engage tank"

    # 2. Pure self-heal / self-shield fighters & tanks NEVER get team sustain or emit 补盾奶拉扯
    self_sustain_only = (
        "8", "9", "19", "36", "50", "57", "64", "77", "82", "92", "106",
        "111", "120", "122", "141", "154", "223", "266", "360", "420", "517", "526", "875",
    )
    for hid in self_sustain_only:
        ft = _extract_feat(hid, store)
        assert ft is not None and ft.has_sustain is False, f"self-sustain hero {hid} must not have team sustain"

    # Case 1 (NGA #6 Rell): team already has Leona(89) + Soraka(16); none of bench emits 补盾奶拉扯
    c1 = analyze_champ_select_pool("81", ("81", "89", "16", "222", "103"), ("526", "141", "875", "111", "36", "40"), store, "climb")
    for bid, (_delta, reason) in c1.swap_deltas.items():
        assert reason != "补盾奶拉扯", f"unexpected 补盾奶拉扯 for {bid} when Soraka already on team"

    # Case 4 (5 AD): real AP Ahri & Aurelion Sol carry 补AP badge; Xin Zhao / Warwick / Jax / Senna never emit 破纯AD困局
    c4 = analyze_champ_select_pool("157", ("157", "777", "51", "238", "202"), ("19", "5", "24", "235", "136", "103"), store, "climb")
    assert c4.bench_gap_badges.get("103") == "补AP"
    assert c4.swap_deltas["103"][1] == "破纯AD困局"
    for fake_ap in ("19", "5", "24", "235"):
        assert c4.bench_gap_badges.get(fake_ap, "") == ""
        assert c4.swap_deltas[fake_ap][1] != "破纯AD困局"

    # Case 5 (2 enchanters + 3 AD): BEST_FIVE never builds 3+ supports or <=1 carry
    c5 = analyze_champ_select_pool("37", ("37", "267", "22", "126", "221"), ("57", "79", "223", "497", "44", "888"), store, "climb")
    assert "TANK" in c5.needed_roles and "AP" in c5.needed_roles
    assert c5.best_five is not None
    b5_feats = [_extract_feat(hid, store) for hid in c5.best_five.hero_ids]
    assert sum(1 for f in b5_feats if f is not None and f.role == "SUPPORT") <= 2
    assert sum(1 for f in b5_feats if f is not None and f.damage_profile in ("AD", "AP", "HYBRID")) >= 2

    # Case 8 (Low-WR Akali 44.0%): no +30pt cliff and sub-50% WR replacements never say 高胜率补强
    c8 = analyze_champ_select_pool("84", ("84", "53", "15", "202", "112"), ("360", "266", "902", "800", "1", "427"), store, "climb")
    for bid in ("360", "266", "800", "1"):
        delta, reason = c8.swap_deltas[bid]
        assert delta <= 16.0, f"low-WR cliff inflated delta={delta} for {bid}"
        assert reason != "高胜率补强", f"sub-50% hero {bid} must not emit 高胜率补强"
        assert reason != "补盾奶拉扯"

    # Case 9 (Fun mode): enchanter Soraka never out-ceilings carry Draven or emits 高上限爽局核
    c9 = analyze_champ_select_pool("98", ("98", "145", "412", "126", "711"), ("81", "119", "16", "8", "82", "901"), store, "fun")
    assert c9.best_swap is not None and c9.best_swap.hero_id == "119" and c9.best_swap.reason == "高上限爽局核"
    assert c9.swap_deltas["16"][1] != "高上限爽局核"
    assert c9.swap_deltas["901"][1] == "高上限爽局核"

    # SSOT parity: analyze_team_needs matches analyze_champ_select_pool needed_roles
    for team in (("22", "236", "99", "103", "36"), ("37", "267", "22", "126", "221"), ("14", "516", "89", "13", "15")):
        _msg, _warn, ui_needed = analyze_team_needs(team, store)
        core = analyze_champ_select_pool(None, team, (), store, "climb")
        assert ui_needed == set(core.needed_roles)
