"""v1.7.1 P2 regression tests:
1. Slot-1 anchor_gap starter isolation & core_tail guard (Preset 1C, 173-hero sweep + anti-false-positive).
2. Augment 1098 (急急小子) dual-source live Ability Haste gating, R1/R2 cue, R3/R4 continuous discount,
   R4 high-haste protection, tier_downgraded S+↓ badge rendering & render_sig invalidation.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.scoring.augment_combo import evaluate_picker_combos
from hex_helper.scoring.augment_live_stats import (
    estimate_effective_ability_haste,
    evaluate_haste_1098_live_adjustment,
)
from hex_helper.scoring.matchup_optimizer import optimize_next_items
from hex_helper.scoring.tier import rank_picker_cards, score_hero_augment
from hex_helper.ui.augment_overlay import AugmentBadgeRenderItem, AugmentBadgesOverlay

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_SEED = REPO_ROOT / "build" / "bundled_seed"


@pytest.fixture(scope="module")
def bundled_store() -> DataStore:
    static = StaticAssetsManager(BUNDLED_SEED, fetcher=lambda u: b"{}")
    static.load_cached()
    store = DataStore(static)
    ds_dir = BUNDLED_SEED / "datasets" / "16.24" / "normal"
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "local", False),
        ds_dir,
    )
    assert store.is_loaded, f"Bundled seed failed to load from {ds_dir}"
    return store


def _qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_p2_slot1_anchor_gap_fixes_corki_and_affected_starters_no_blacklist(
    bundled_store: DataStore,
) -> None:
    """Preset 1C restores mainstream consensus starters across all affected champions without blacklisting 6696."""
    def _mk_player(hid: str, name: str, team: str):
        return SimpleNamespace(
            champion_name=name,
            raw_champion_name=name,
            hero_id=hid,
            team=team,
            is_dead=False,
            level=6,
            kills=0,
            deaths=0,
            assists=0,
            item_ids=(),
            summoner_spells=("闪现", "雪球"),
        )

    enemies = [
        _mk_player("81", "Ezreal", "CHAOS"),
        _mk_player("103", "Ahri", "CHAOS"),
        _mk_player("222", "Jinx", "CHAOS"),
        _mk_player("89", "Leona", "CHAOS"),
        _mk_player("64", "LeeSin", "CHAOS"),
    ]
    allies = [
        _mk_player("99", "Lux", "ORDER"),
        _mk_player("111", "Nautilus", "ORDER"),
    ]

    expected_not_late_or_def = {
        "42": {"6696", "6333", "3156", "3102", "3072"},   # 库奇
        "119": {"6696", "6333", "3156", "3102", "3072"},  # 德莱文
        "104": {"6696", "6333", "3156", "3102", "3072"},  # 格雷福斯
        "360": {"6696", "6333", "3156", "3102", "3072"},  # 莎弥拉
        "7": {"3102", "6333", "3156"},                    # 乐芙兰
        "51": {"6696", "6333", "3156", "3102", "3072"},   # 凯特琳
        "18": {"3031", "3072", "6696", "6333"},           # 崔丝塔娜
        "804": {"3031", "3072", "6696", "6333"},          # 芸阿娜
        "29": {"3031", "3072", "6696", "6333"},           # 图奇
        "523": {"3031", "3072", "6696", "6333"},          # 厄斐琉斯
        "238": {"6333", "3156", "3102"},                  # 劫
        "121": {"6333", "3156", "3102"},                  # 卡兹克
        "246": {"6333", "3156", "3102"},                  # 奇亚娜
        "59": {"6333", "3156", "3102"},                   # 嘉文四世
        "110": {"6696", "6333", "3156", "3102"},          # 韦鲁斯
    }
    for hid, forbidden_top1 in expected_not_late_or_def.items():
        _plan, recs = optimize_next_items(
            bundled_store,
            hid,
            (),
            1400.0,
            (),
            allies,
            enemies,
        )
        assert recs, f"No recs for hero {hid}"
        top1 = recs[0].item_id
        assert top1 not in forbidden_top1, (
            f"Hero {hid} slot0 top1={top1} ({recs[0].name}) regressed into {forbidden_top1}"
        )

    # Corki specifically returns 6676 Collector mainstream starter (not 6696)
    _c_plan, corki_recs = optimize_next_items(
        bundled_store,
        "42",
        (),
        1400.0,
        (),
        allies,
        enemies,
    )
    assert corki_recs[0].item_id == "6676"

    # Anti-false-positive: 6696 is NOT blacklisted — Pyke 555 with 3060 still gets 6696 in Top-3
    _p3060_plan, pyke_3060_recs = optimize_next_items(
        bundled_store,
        "555",
        (),
        1400.0,
        ("3060",),  # 单曲红人
        allies,
        enemies,
    )
    assert "6696" in [r.item_id for r in pyke_3060_recs[:3]]

    # Anti-false-positive: Darius 122 suppresses 3084 Heartsteel on slot 0 vs all-squishy enemies
    squishy_enemies = [
        _mk_player("81", "Ezreal", "CHAOS"),
        _mk_player("103", "Ahri", "CHAOS"),
        _mk_player("222", "Jinx", "CHAOS"),
        _mk_player("99", "Lux", "CHAOS"),
        _mk_player("51", "Caitlyn", "CHAOS"),
    ]
    _d_plan, darius_recs = optimize_next_items(
        bundled_store,
        "122",
        (),
        1400.0,
        (),
        allies,
        squishy_enemies,
    )
    assert darius_recs[0].item_id != "3084"

    # Full 173-hero slot0 invariant check: zero 3026, zero naked 3083 top-1
    for hero in bundled_store.all_heroes():
        hid = str(hero.hero_id)
        _hp, recs = optimize_next_items(
            bundled_store,
            hid,
            (),
            1400.0,
            (),
            allies,
            enemies,
        )
        top4 = [r.item_id for r in recs[:4]]
        assert "3026" not in top4, f"Hero {hid} recommended ARAM-unavailable 3026"
        if top4:
            assert top4[0] != "3083", f"Hero {hid} recommended naked unactivatable 3083 as top1"


def test_p2_estimate_effective_ability_haste_dual_source_and_6digit(
    bundled_store: DataStore,
) -> None:
    """Dual-source Ability Haste parses DataDragon description, handles 6-digit ARAM IDs, and prefers max(live, fallback)."""
    # No live stats -> fallback parses ddragon_items.json description (2503 黯炎火炬 + 4629 星界驱驰 + 3158 明朗鞋)
    ah_items, has_live = estimate_effective_ability_haste(
        bundled_store,
        "45",
        my_items=["222503", "4629", "3158"],
        selected_augments=[],
        my_stats=None,
    )
    assert has_live is False
    assert ah_items >= 50.0

    # Live stat higher than items -> uses live stat
    ah_live, has_live2 = estimate_effective_ability_haste(
        bundled_store,
        "45",
        my_items=[],
        selected_augments=[],
        my_stats={"abilityHaste": 68.0},
    )
    assert has_live2 is True
    assert ah_live == 68.0

    # Zero-haste burst AP items (Shadowflame 4645 + Rabadon 3089) stay at 0
    ah_zero, has_live3 = estimate_effective_ability_haste(
        bundled_store,
        "45",
        my_items=["4645", "3089"],
        selected_augments=[],
        my_stats={"abilityHaste": 0.0},
    )
    assert has_live3 is True
    assert ah_zero == 0.0


def test_p2_haste_1098_r1_r2_cue_r3_r4_continuous_discount_and_r4_high_haste_protection(
    bundled_store: DataStore,
) -> None:
    """1098 急急小子: R1/R2 0-AH keeps score + explains; R3/R4 0-AH discounts & downgrades badge; R4 high-AH protects."""
    aug_1098 = bundled_store.get_augment("1098")
    assert aug_1098 is not None
    # Pair with two other silver/gold cards for Veigar 45
    hero_augs = bundled_store.get_hero_augments("45")
    other_ids = [aid for aid in hero_augs if aid != "1098" and bundled_store.get_augment(aid) is not None][:2]
    offered = [aug_1098, bundled_store.get_augment(other_ids[0]), bundled_store.get_augment(other_ids[1])]

    def _run_round(round_idx: int, items: list[str], ah: float):
        verdict = evaluate_picker_combos(
            bundled_store,
            "45",
            ["1001"] * max(0, round_idx - 1),
            items,
            [(i, a) for i, a in enumerate(offered)],
            round_index=round_idx,
            my_stats={"abilityHaste": ah},
        )
        combo_by_slot = {c.slot_index: c for c in verdict.cards}
        scored = []
        for idx, aug in enumerate(offered):
            ha = hero_augs[aug.augment_id]
            sc = score_hero_augment(
                aug.augment_id,
                aug.name,
                aug.rarity,
                bundled_store.get_hero("45").win_rate,
                ha.wins,
                ha.games,
                rarity_dist=bundled_store.get_hero_rarity_distribution("45", aug.rarity),
            )
            scored.append((idx, sc))
        decisions, _banner = rank_picker_cards(
            scored,
            combo_by_slot=combo_by_slot,
            round_index=round_idx,
        )
        return combo_by_slot[0], decisions[0]

    # R1 AH=0: keeps big-data high score (combo_shift == 0), emits info cue "待堆急速起效"
    c_r1, d_r1 = _run_round(1, [], 0.0)
    assert c_r1.combo_delta == 0.0
    assert d_r1.combo_shift == 0.0
    assert d_r1.shift_kind == "info"
    assert "待堆急速" in d_r1.shift_reason
    assert d_r1.tier_downgraded is False

    # R3 AH=0 (burst AP no haste): -8.5 discount, tier_downgraded=True
    c_r3, d_r3 = _run_round(3, ["4645", "3089"], 0.0)
    assert c_r3.combo_delta == pytest.approx(-8.5, abs=0.1)
    assert d_r3.combo_shift == pytest.approx(-8.5, abs=0.1)
    assert d_r3.tier_downgraded is True
    assert "0急速折价" in d_r3.shift_label

    # R3 AH=25 (midway taper): smooth continuous discount strictly between -8.5 and 0
    adj_mid = evaluate_haste_1098_live_adjustment(
        bundled_store,
        "45",
        my_items=[],
        selected_augments=[],
        eff_round=3,
        my_stats={"abilityHaste": 25.0},
    )
    assert -8.5 < adj_mid.delta < 0.0

    # R4 AH=0: -16.0 heavy discount, tier_downgraded=True
    c_r4_zero, d_r4_zero = _run_round(4, ["4645", "3089", "3135"], 0.0)
    assert c_r4_zero.combo_delta == pytest.approx(-16.0, abs=0.1)
    assert d_r4_zero.combo_shift == pytest.approx(-16.0, abs=0.1)
    assert d_r4_zero.tier_downgraded is True
    assert "末轮无急速" in d_r4_zero.shift_label

    # R4 AH=65 (high haste): no negative blind stage decay, exact +2.0 stat_bonus preserved
    c_r4_hi, d_r4_hi = _run_round(4, ["2503", "4629", "3158"], 65.0)
    assert c_r4_hi.verdict == "stat_bonus"
    assert c_r4_hi.stage_shift >= 0.0
    assert d_r4_hi.combo_shift == pytest.approx(2.0, abs=0.1)
    assert d_r4_hi.final_hex_score > d_r4_hi.base_hex_score
    assert "高急速即效" in d_r4_hi.shift_label
    assert d_r4_hi.tier_downgraded is False


def test_p2_overlay_badge_renders_tier_downgraded_and_updates_render_sig(
    bundled_store: DataStore,
) -> None:
    """_SingleBadgeCard renders S+↓ on tier_downgraded and AugmentBadgesOverlay updates when tier_downgraded flips."""
    _qapp()
    ov = AugmentBadgesOverlay()
    try:
        aug_1098 = bundled_store.get_augment("1098")
        # Use deterministic high-confidence sample count so tier_downgraded S+↓ rendering is independent of seed volume
        sc = score_hero_augment(
            "1098",
            aug_1098.name,
            aug_1098.rarity,
            bundled_store.get_hero("45").win_rate,
            85,
            120,
            rarity_dist=bundled_store.get_hero_rarity_distribution("45", aug_1098.rarity),
        )
        assert sc.tier == "S+"

        d_normal, _ = rank_picker_cards([(0, sc)], combo_by_slot={}, round_index=1)
        d_down, _ = rank_picker_cards(
            [(0, sc)],
            combo_by_slot={
                0: SimpleNamespace(
                    verdict="round_decay",
                    verdict_label="0急速折价",
                    combo_delta=-8.5,
                    reason="第3轮仅0技能急速",
                )
            },
            round_index=3,
        )
        assert d_normal[0].tier_downgraded is False
        assert d_down[0].tier_downgraded is True

        ov.render_cards(
            [AugmentBadgeRenderItem(slot_index=0, score=sc, screen_box=(200, 300, 440, 620), is_best=False, unified=d_normal[0])],
            screen_rect=(0, 0, 1920, 1080),
        )
        labels_before = [lbl.text() for lbl in ov.findChildren(QLabel)]
        assert any("S+" in t and "S+↓" not in t for t in labels_before)

        ov.render_cards(
            [AugmentBadgeRenderItem(slot_index=0, score=sc, screen_box=(200, 300, 440, 620), is_best=False, unified=d_down[0])],
            screen_rect=(0, 0, 1920, 1080),
        )
        labels_after = [lbl.text() for lbl in ov.findChildren(QLabel)]
        assert any("S+↓" in t for t in labels_after)
    finally:
        ov.close()
        ov.deleteLater()


def test_p2_augment_live_stats_static_id_integrity_against_1624_seed(
    bundled_store: DataStore,
) -> None:
    """AGENTS.md §1 static ID truth gate: AUGMENT_ABILITY_HASTE_MAP & _ITEM_ABILITY_HASTE_FALLBACK match 16.24 seed."""
    import json
    import re
    from hex_helper.scoring.augment_live_stats import (
        AUGMENT_ABILITY_HASTE_MAP,
        _ITEM_ABILITY_HASTE_FALLBACK,
    )

    # 1. Every augment ID in AUGMENT_ABILITY_HASTE_MAP must exist in 16.24 seed and genuinely grant global AH
    expected_aug_names = {
        "1004": "回归基本功",
        "1030": "尤里卡",
        "1068": "循环往复",
        "1388": "无限循环往复",
        "2018": "纯粹主义者 - 术师",
    }
    assert set(AUGMENT_ABILITY_HASTE_MAP.keys()) == set(expected_aug_names.keys())
    for aid, exp_name in expected_aug_names.items():
        aug = bundled_store.get_augment(aid)
        assert aug is not None, f"Missing augment {aid} in 16.24 seed"
        assert aug.name == exp_name, f"Augment {aid} name mismatch: {aug.name} != {exp_name}"

    # Misaligned non-haste augments (1036 火上浇油, 1097 巫师式思考, 1129 神射法师) MUST NOT inflate AH
    for bad_aid in ("1036", "1097", "1129", "1088"):
        ah_bad, _ = estimate_effective_ability_haste(
            bundled_store, "45", my_items=["3089"], selected_augments=[bad_aid], my_stats={"abilityHaste": 0.0}
        )
        assert ah_bad == 0.0, f"Non-global-haste augment {bad_aid} leaked AH={ah_bad}"

    # Real global-haste augments (1068 循环往复, 1388 无限循环往复) protect 1098 in R4 even when my_stats is absent
    for good_aid in ("1068", "1388"):
        adj_good = evaluate_haste_1098_live_adjustment(
            bundled_store, "45", my_items=["3089"], selected_augments=[good_aid], eff_round=4, my_stats=None
        )
        assert adj_good.verdict == "stat_bonus"
        assert adj_good.bypass_negative_stage_shift is True

    # 2. Every item in _ITEM_ABILITY_HASTE_FALLBACK must match 16.24 ddragon_items.json (3161 passive allowlisted)
    raw_dd = json.loads((BUNDLED_SEED / "static" / "ddragon_items.json").read_text(encoding="utf-8"))
    dd_items = raw_dd.get("data", raw_dd)
    pat = re.compile(r"<(?:attention|ornnBonus)>\s*(\d+)\s*</(?:attention|ornnBonus)>\s*(?:技能急速|技能加速)")
    passive_allowlist = {"3161"}
    for iid, val in _ITEM_ABILITY_HASTE_FALLBACK.items():
        assert iid in dd_items, f"Fallback item {iid} missing from 16.24 ddragon_items.json"
        if iid in passive_allowlist:
            continue
        found = pat.findall(str(dd_items[iid].get("description") or ""))
        dd_ah = float(found[0]) if found else 0.0
        assert float(val) == dd_ah, f"Item {iid} ({dd_items[iid].get('name')}) fallback {val} != DDragon {dd_ah}"

    # 3. Verify Ornn upgrade 228002 (<ornnBonus>20</ornnBonus>技能急速) parses cleanly
    ah_ornn, _ = estimate_effective_ability_haste(bundled_store, "45", my_items=["228002"], my_stats=None)
    assert ah_ornn >= 20.0

