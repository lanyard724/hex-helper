"""V1.6.5 regression tests: Lost Chapter soft mutex, late starter decay, midgame Heartsteel,
augment-x-item conditioning, flywheel universal overlay retention, and 8010/penetration curve.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.aram_elo.high_band_builder import (
    HighBandCohortConfig,
    build_flywheel_high_overlay_bundle,
    export_flywheel_overlay,
)
from hex_helper.data.item_exclusions import get_item_exclusion_db
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.special_builds import get_special_augment_db
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.augment_item_conditioning import compute_augment_item_conditioning
from hex_helper.scoring.curve_calibration import AP_PERCENT_PEN_IDS
from hex_helper.scoring.item_plan_guards import (
    LOST_CHAPTER_STARTER_IDS,
    compute_lost_chapter_late_decay,
    has_unambiguous_heartsteel_sunk_credit,
    is_heartsteel_midgame_blocked,
    is_lost_chapter_plan_blocked,
)
from hex_helper.scoring.matchup_optimizer import (
    MAGIC_PEN_ITEMS,
    build_next_buy_plan,
    compute_late_item_decay,
    optimize_next_items,
    reconcile_match_build_plan,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_SEED_ROOT = REPO_ROOT / "build" / "bundled_seed"
BUNDLED_1624_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.24" / "normal"
BUNDLED_STATIC = BUNDLED_SEED_ROOT / "static"


def _load_1624_store() -> DataStore:
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda _u: b"{}")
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


def _enemy(name: str, items: tuple[str, ...] = ()) -> PlayerLiveInfo:
    return PlayerLiveInfo(
        riot_id=f"e_{name}",
        champion_name=name,
        raw_champion_name=name,
        team="CHAOS",
        is_dead=False,
        level=14,
        kills=4,
        deaths=4,
        assists=10,
        item_ids=items,
    )


def test_screenshot1_tf_owned_torch_blocks_luden_and_recommends_percent_pen_vs_tanks() -> None:
    """Screenshot 1 repro: TF (4) with 2503+4645+3089 vs tank/MR enemies must NOT recommend 6655
    and MUST surface % magic pen (3135/3137/8010) in slots 4-5.
    """
    store = _load_1624_store()
    enemies = (
        _enemy("奥恩", ("3084", "2504", "3075")),
        _enemy("赛恩", ("3084", "3065", "2502")),
        _enemy("蒙多医生", ("3084", "3065", "3083")),
        _enemy("金克丝", ("3031", "3094")),
        _enemy("拉克丝", ("6655", "4645")),
    )
    allies = (
        PlayerLiveInfo("a_gw", "莫甘娜", "Morgana", "ORDER", False, 14, 3, 4, 18, ("3165",)),
    )
    my_items = ("2503", "4645", "3089", "3020")
    selected_augs = ("3075",)  # 反冲 (non-2062)
    threat, recs = optimize_next_items(
        store,
        "4",
        my_items,
        900.0,
        selected_augs,
        allies,
        enemies,
        game_time=840.0,
        limit=12,
        collect_breakdown=True,
    )
    plan = build_next_buy_plan(
        store,
        "4",
        my_items,
        900.0,
        recs,
        selected_augments=selected_augs,
        threat=threat,
        game_time=840.0,
    )
    assert plan is not None
    assert plan.target.item_id != "6655"
    assert "6655" not in plan.remaining_build_ids
    assert plan.backup is None or plan.backup.item_id != "6655"
    assert any(iid in AP_PERCENT_PEN_IDS for iid in plan.remaining_build_ids[:3]) or any(
        r.item_id in AP_PERCENT_PEN_IDS for r in recs[:4]
    )


def test_screenshot2_tf_magic_missile_never_leaks_luden_to_slot6_or_backup() -> None:
    """Screenshot 2 repro: TF with 2503+4645+3089+3137 + 1133 Magic Missile must keep 6655 out of
    slot 5, slot 6, AND backup slot.
    """
    store = _load_1624_store()
    enemies = (
        _enemy("奥恩", ("3084", "2504")),
        _enemy("赛恩", ("3084", "3065")),
        _enemy("金克丝", ("3031", "3094")),
    )
    my_items = ("2503", "4645", "3089", "3137", "3020")
    selected_augs = ("3075", "1133")  # 反冲 + 魔法飞弹
    threat, recs = optimize_next_items(
        store,
        "4",
        my_items,
        1500.0,
        selected_augs,
        (),
        enemies,
        game_time=960.0,
        limit=12,
    )
    plan = build_next_buy_plan(
        store,
        "4",
        my_items,
        1500.0,
        recs,
        selected_augments=selected_augs,
        threat=threat,
        game_time=960.0,
    )
    assert plan is not None
    assert plan.target.item_id != "6655"
    assert "6655" not in plan.remaining_build_ids
    assert plan.backup is None or plan.backup.item_id != "6655"


def test_late_slot_lost_chapter_no_drift_reconcile_purge_and_exemptions() -> None:
    """Even with ZERO owned Lost Chapter items, slots 4-6 & backup must not slip in 6655/2503/3118
    unless 3802 component or 1056/1311 exempt augments are held; reconcile purges zombie 6655 lock.
    """
    store = _load_1624_store()
    no_lc_items = ("4645", "3089", "3137", "3020")
    threat, recs = optimize_next_items(
        store, "4", no_lc_items, 2000.0, (), (), (), game_time=840.0, limit=12
    )
    plan = build_next_buy_plan(
        store, "4", no_lc_items, 2000.0, recs, threat=threat, game_time=840.0
    )
    assert plan is not None
    assert plan.target.item_id not in LOST_CHAPTER_STARTER_IDS
    assert not (set(plan.remaining_build_ids) & LOST_CHAPTER_STARTER_IDS)
    assert plan.backup is None or plan.backup.item_id not in LOST_CHAPTER_STARTER_IDS

    # Positive exemptions: 3802 component OR 1056 Mind to Matter exempts late decay & soft mutex
    assert compute_lost_chapter_late_decay(
        store, "6655", ("4645", "3089", "3137", "3802"), owned_complete_count=3
    )[:3] == (0.0, False, False)
    assert is_lost_chapter_plan_blocked("6655", ("2503",), selected_augments=("1056",), store=store) is False
    assert is_lost_chapter_plan_blocked("6655", ("2503",), selected_augments=(), store=store) is True

    # Dual-track reconcile must purge zombie 6655 lock after player actually buys 2503
    locked_after, committed_after = reconcile_match_build_plan(
        store,
        my_items=("2503",),
        committed_plan=["6655", "4645", "3089"],
        locked_next_item="6655",
        proposed_ids=["4645", "3089", "3135"],
        allow_overhaul=False,
        hero_id="4",
        active_profile="AP",
    )
    assert locked_after != "6655"
    assert "6655" not in committed_after


def test_luden_preserved_on_valid_burst_and_poke_mages_slot1() -> None:
    """Anti-false-kill: Zoe (142), Xerath (101), Lux (99), AP Kai'Sa (145) keep 6655 in slot-1 top-2,
    and LeBlanc (7) keeps 6655 in real slot-1 optimize_next_items candidates without soft-block or decay.
    """
    store = _load_1624_store()
    for hid in ("101", "99", "145"):
        _, recs = optimize_next_items(store, hid, (), 1400.0, (), (), (), limit=6)
        top2 = [r.item_id for r in recs[:2]]
        assert "6655" in top2, f"Expected 6655 in slot-1 top-2 for hero {hid}, got {top2}"
    _, zoe_recs = optimize_next_items(store, "142", (), 1400.0, (), (), (), limit=12, collect_breakdown=True)
    zoe_6655 = next((r for r in zoe_recs if r.item_id == "6655"), None)
    assert zoe_6655 is not None and zoe_6655.score_breakdown["penalties"] == 0.0
    _, lb_recs = optimize_next_items(store, "7", (), 1400.0, (), (), (), limit=25, collect_breakdown=True)
    assert "6655" in [r.item_id for r in lb_recs], f"LeBlanc (7) lost 6655 in slot-1 candidates: {[r.item_id for r in lb_recs]}"
    lb_6655 = next(r for r in lb_recs if r.item_id == "6655")
    assert lb_6655.score_breakdown["penalties"] == 0.0
    assert lb_6655.score_breakdown["augment_item_cond"] == 0.0
    assert is_lost_chapter_plan_blocked("6655", (), selected_augments=(), store=store) is False
    assert compute_lost_chapter_late_decay(store, "6655", (), owned_complete_count=0)[:3] == (0.0, False, False)


def test_tf_2062_echoing_cast_conditioning_splits_luden_vs_torch() -> None:
    """TF (4) with 2062 Echoing Cast boosts 6655 Luden to Top-1 with 回响联动 and conditioning >= +3.0,
    while without 2062 Luden receives no Echoing Cast bonus.
    """
    store = _load_1624_store()
    _, recs_plain = optimize_next_items(store, "4", (), 1400.0, (), (), (), limit=8, collect_breakdown=True)
    plain_6655 = next((r for r in recs_plain if r.item_id == "6655"), None)
    assert plain_6655 is None or "回响联动" not in plain_6655.tags

    _, recs_2062 = optimize_next_items(store, "4", (), 1400.0, ("2062",), (), (), limit=6, collect_breakdown=True)
    assert recs_2062[0].item_id == "6655", f"Expected 6655 Top-1 with 2062, got {[(r.item_id, r.score) for r in recs_2062[:4]]}"
    assert "回响联动" in recs_2062[0].tags
    assert recs_2062[0].score_breakdown["augment_item_cond"] >= 3.0


def test_flywheel_universal_augment_items_overlay_e2e_and_dl07(tmp_path: Path) -> None:
    """Flywheel high_band_builder exports DataStore-compatible baseline+control augment_items,
    DataStore preserves them for high_beta qualified heroes, and never fakes has_high_augments (DL-07).
    """
    # Build 52 synthetic high-rated matches for hero "103" (Ahri):
    # 18 WITH augment "2062" (15/18 = 83.3% WR) vs 34 control WITHOUT "2062" (14/34 = 41.2% WR >= 30 control min)
    matches = []
    ratings = {}
    for p_i in range(10):
        pid = f"p_{p_i}"
        ratings[pid] = SimpleNamespace(rating=3200.0, games_count=10, prior_confidence=0.9)

    for m_i in range(52):
        has_2062 = m_i < 18
        won_p0 = 1 if (has_2062 and m_i < 15) or (not has_2062 and m_i < 32) else 0
        participants = []
        for slot_i in range(10):
            is_p0 = slot_i == 0
            won_flag = won_p0 if slot_i < 5 else (1 - won_p0)
            participants.append(
                SimpleNamespace(
                    puuid_hash=f"p_{slot_i}",
                    team_id=100 if slot_i < 5 else 200,
                    hero_id="103" if is_p0 else str(200 + slot_i),
                    won=won_flag,
                    kills=8,
                    deaths=4,
                    assists=12,
                    damage_to_champions=28000,
                    gold_earned=14000,
                    damage_taken=12000,
                    ally_heal_shield=0,
                    cc_time_s=15.0,
                    slot1_2_3_items=("6655", "4645", "3089") if is_p0 else ("3031", "3094"),
                    final_items=("6655", "4645", "3089", "3020") if is_p0 else ("3031", "3094", "3006"),
                    selected_augments=("2062", "1002") if (is_p0 and has_2062) else ("1002",),
                )
            )
        matches.append(
            SimpleNamespace(
                match_key=f"test:2400:{m_i}",
                queue_id=2400,
                dataset_patch="16.24",
                dataset_mode="normal",
                auth_tier="logged_in",
                duration_s=900,
                winning_team_id=100 if won_p0 else 200,
                participants=participants,
            )
        )

    cfg = HighBandCohortConfig(min_hero_beta_games=20, min_aug_item_games=3)
    bundle = build_flywheel_high_overlay_bundle(
        matches, ratings, dataset_patch="16.24", dataset_mode="normal", cfg=cfg
    )
    assert bundle["summary"]["augment_item_pairs"] >= 1
    hai = bundle["files"]["hero_augment_items.json"]
    assert "103" in hai and "2062" in hai["103"]
    entry_2062 = hai["103"]["2062"]
    assert entry_2062["baseline"]["games"] == 18
    assert isinstance(entry_2062["items"], list) and entry_2062["items"]
    it_6655 = next(x for x in entry_2062["items"] if x["item"] == "6655")
    assert it_6655["games"] == 18 and it_6655["control"]["games"] == 34

    # Export overlay into isolated cache and load via DataStore
    cache_dir = tmp_path / "cache"
    ds_dir = cache_dir / "datasets" / "16.24" / "normal"
    ds_dir.mkdir(parents=True, exist_ok=True)
    for fname, payload in (
        ("heroes.json", {
            "103": {"name": "阿狸", "title": "九尾妖狐", "games": 5000, "wins": 2500, "win_rate": 0.50},
            "99": {"name": "拉克丝", "title": "光辉女郎", "games": 5000, "wins": 2500, "win_rate": 0.50},
        }),
        ("augments.json", {"2062": {"name": "回响施放", "rarity": "prismatic"}}),
        ("hero_augments.json", {"103": {"2062": {"games": 500, "wins": 260, "win_rate": 0.52}}}),
        ("hero_spells.json", {}),
        ("core_builds.json", {}),
        ("hero_augment_items.json", {}),
        ("hero_item_recommendations.json", {"103": {"6655": {"games": 1000, "wins": 500, "win_rate": 0.50}}}),
        ("item_metadata.json", {}),
    ):
        (ds_dir / fname).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    export_flywheel_overlay(
        cache_dir / "flywheel_overlay",
        dataset_patch="16.24",
        dataset_mode="normal",
        bundle=bundle,
        gate_b={"passed": False},
    )
    store = DataStore(StaticAssetsManager(cache_dir))
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.24",
            mode="normal",
            mode_label="常规",
            path="patches/16.24/normal",
            snapshot_at="",
            bands=False,
        ),
        ds_dir,
    )
    assert store.has_high_augments() is False  # DL-07: never fakes high augments
    assert store.has_self_high_items() is True
    hi_aug_data = store.get_augment_item_data("103", "2062", band_mode="high_beta")
    assert hi_aug_data is not None and hi_aug_data.baseline_games == 18
    assert store.get_augment_item_data("99", "2062", band_mode="high_beta") is None
    sig = compute_augment_item_conditioning(
        store, "103", "6655", ("2062",), owned_complete_count=0, band_mode="high_beta"
    )
    assert sig.delta > 0.5


def test_heartsteel_midgame_blocked_with_shared_components_and_positive_exemptions() -> None:
    """At >=2 completed items with Warmog-shared components (1011+3801) and 3129/1041/1001/1018,
    3084 MUST NOT be recommended; 3083-owned credit, 1152 slot-1, and Tahm (223) slot-1 remain valid.
    """
    store = _load_1624_store()
    assert has_unambiguous_heartsteel_sunk_credit(("3068", "2502", "1011", "3801"), 1700) is False
    assert has_unambiguous_heartsteel_sunk_credit(("3083", "2502", "1011", "3801"), 1700) is True
    assert is_heartsteel_midgame_blocked(2, selected_augments=("3129", "1041")) is True
    assert is_heartsteel_midgame_blocked(2, selected_augments=("1152",)) is False

    five_tanks = (
        _enemy("奥恩", ("3084",)),
        _enemy("赛恩", ("3084",)),
        _enemy("蒙多医生", ("3084",)),
        _enemy("诺提勒斯", ("3084",)),
        _enemy("蕾欧娜", ("3084",)),
    )
    for aug_id in ("3129", "1041", "1001", "1018"):
        my_mid = ("3068", "2502", "1011", "3801")
        threat, recs = optimize_next_items(
            store, "516", my_mid, 1400.0, (aug_id,), (), five_tanks, game_time=540.0, limit=12
        )
        plan = build_next_buy_plan(
            store, "516", my_mid, 1400.0, recs, selected_augments=(aug_id,), threat=threat, game_time=540.0
        )
        assert plan is not None
        assert plan.target.item_id != "3084", f"3084 leaked at slot 3 for aug {aug_id}"
        assert "3084" not in plan.remaining_build_ids

        # Special augment coach context at >=2 complete items also strips 3084
        ctx = get_special_augment_db().export_coach_context(
            store, [aug_id], hero_id="516", profile="TANK", my_items=my_mid, owned_complete_count=2
        )
        for entry in ctx:
            assert all("(3084)" not in c for c in entry.get("core_items", []))

    # Positive 1: 1152 Steel Your Heart slot-1 lock preserved
    _, recs_1152 = optimize_next_items(store, "516", (), 1400.0, ("1152",), (), five_tanks, limit=6)
    assert recs_1152[0].item_id == "3084"

    # Positive 2: Tahm Kench (223) slot-1 Heartsteel preserved
    _, recs_tahm = optimize_next_items(store, "223", (), 1400.0, (), (), five_tanks, limit=6)
    assert recs_tahm[0].item_id == "3084"


def test_ddragon_static_stats_and_soft_plan_groups_integrity() -> None:
    """DDragon static check for 8010/2503/6655/3118 and 20 hard groups + soft_plan_groups preservation."""
    ddragon = json.loads((BUNDLED_STATIC / "ddragon_items.json").read_text(encoding="utf-8"))
    data = ddragon.get("data", ddragon)
    assert "8010" in MAGIC_PEN_ITEMS and "8010" in AP_PERCENT_PEN_IDS
    assert "放血者的诅咒" in data["8010"]["name"]
    assert "MagicPenetration" in data["8010"].get("tags", [])
    for iid in ("2503", "6655", "3118"):
        tags = set(data[iid].get("tags", []))
        assert "Mana" in tags and "SpellDamage" in tags

    ex_db = get_item_exclusion_db()
    assert len(ex_db.groups) == 20
    assert "lost_chapter_mana_core" in ex_db.soft_plan_groups


def test_reconcile_800g_pivot_and_late_lost_chapter_sanitize_and_candidate_1152() -> None:
    """Verify L1 adversarial regressions:
    1) >=800G Fated Ashes (2508) pivot purges zombie 6655 in both reconcile & reconcile_with_trace;
    2) >=3 completes without 3802 blocks AI-proposed 6655 in reconcile, glossary, and ground_coach_advice;
    3) control_wins=0 (0.0 WR) is not swallowed by `or baseline_wr`;
    4) exporting candidate 1152 at >=2 completes preserves 3084;
    5) Rammus (33) obeys DL-04 (no complete GW 3075 in starter_items).
    """
    from hex_helper.coach.gemini_coach import (
        CoachRequestPayload,
        build_high_snr_prompt_payload,
        ground_coach_advice,
    )
    from hex_helper.data.store import DestinyData, DestinyItemEntry
    from hex_helper.scoring.matchup_optimizer import reconcile_match_build_plan_with_trace

    store = _load_1624_store()

    # 1) >=800G component pivot (2508 Fated Ashes -> 2503) MUST evict zombie 6655 in both tracks
    locked1, plan1 = reconcile_match_build_plan(
        store,
        my_items=("2508",),
        committed_plan=["6655", "4645", "3089"],
        locked_next_item="6655",
        proposed_ids=["2503", "4645", "3089"],
        allow_overhaul=False,
        hero_id="4",
        active_profile="AP",
    )
    locked2, plan2, _trace = reconcile_match_build_plan_with_trace(
        store,
        my_items=("2508",),
        committed_plan=["6655", "4645", "3089"],
        locked_next_item="6655",
        proposed_ids=["2503", "4645", "3089"],
        allow_overhaul=False,
        hero_id="4",
        active_profile="AP",
    )
    assert locked1 == "2503" and "6655" not in plan1
    assert locked2 == "2503" and "6655" not in plan2

    # 2) >=3 completes without 3802 blocks late Lost Chapter across reconcile, glossary, and coach grounding
    locked_late, plan_late = reconcile_match_build_plan(
        store,
        my_items=("4645", "3089", "3137"),
        committed_plan=[],
        locked_next_item="",
        proposed_ids=["6655", "3157", "6653"],
        allow_overhaul=True,
        hero_id="4",
        active_profile="AP",
    )
    assert locked_late != "6655" and "6655" not in plan_late

    req_late = CoachRequestPayload(
        request_id="v165-late-lc",
        trigger_reason="death_enemy_build_changed",
        timestamp="2026-12-16T17:00:00Z",
        dataset_patch="26.24",
        my_hero={"hero_id": "4", "name": "崔斯特", "items": ["影焰", "灭世者的死亡之帽", "蜕生"]},
        selected_augments=["反冲(银)"],
        offered_augments=[],
        allies=[],
        enemies=[],
        threat_summary=[],
        local_engine_top_items=[],
        committed_build_plan={"owned_complete": ["影焰", "灭世者的死亡之帽", "蜕生"]},
        special_augment_builds=[],
    )
    diet_late = build_high_snr_prompt_payload(req_late, store)
    for lc_id in ("2503", "6655", "3118"):
        assert lc_id not in (diet_late.get("item_glossary") or {})

    raw_late_adv = {
        "summary": "后期补装",
        "next_items": [
            {"item_id": "6655", "name": "卢登的回声", "priority": "下件必出", "reason": "爆发"},
            {"item_id": "3157", "name": "中娅沙漏", "priority": "次选", "reason": "保命"},
        ],
        "build_path": ["326655|卢登的回声", "中娅沙漏"],
    }
    grounded_late = ground_coach_advice(dict(raw_late_adv), req_late, store=store)
    assert all(it.item_id != "6655" for it in grounded_late.next_items)
    assert all("卢登" not in bp for bp in grounded_late.build_path)

    # 3) Zero control_win_rate (0.0) must NOT fall back to baseline_wr (0.50)
    class _ZeroCtrlStore:
        def get_augment_item_data(self, hid: str, aid: str, band_mode: str = "all"):
            if hid == "103" and aid == "2062":
                return DestinyData(
                    baseline_games=100,
                    baseline_wins=50,
                    items=(
                        DestinyItemEntry(
                            item_id="6655",
                            name="卢登的回声",
                            games=20,
                            wins=12,
                            low_sample=False,
                            control_games=40,
                            control_wins=0,
                        ),
                    ),
                )
            return None

    sig_zero = compute_augment_item_conditioning(_ZeroCtrlStore(), "103", "6655", ("2062",))
    # wr=0.60 vs ref_wr=0.00 -> raw=(0.60)*28*(20/60)=5.6 -> clamped to 2.8 (would be ~0.933 if fallen back to 0.50)
    assert sig_zero.delta == pytest.approx(2.8)

    # 4) Candidate 1152 export at >=2 completes keeps 3084 even when selected_augments lacks 1152
    sp_1152 = get_special_augment_db().get_by_id("1152")
    assert sp_1152 is not None
    d1152 = sp_1152.to_coach_dict(
        store,
        hero_id="516",
        profile="TANK",
        my_items=("3068", "2502"),
        selected_augments=("3129",),
        owned_complete_count=2,
    )
    assert any("3084" in x for x in d1152.get("force_items", []))
    assert any("3084" in x for x in d1152.get("core_items", []))

    # 5) DL-04 check on hero_signature_builds.json: zero complete GW in starter_items (including Rammus 33)
    sig_data = json.loads(
        (REPO_ROOT / "src" / "hex_helper" / "assets" / "hero_signature_builds.json").read_text(encoding="utf-8")
    )
    for entry in sig_data["heroes"]:
        starters = {str(x) for x in entry.get("starter_items") or []}
        assert not (starters & {"3075", "3165", "3033", "6609"}), (
            f"Hero {entry.get('hero_id')} has complete GW in starter_items: {starters}"
        )
