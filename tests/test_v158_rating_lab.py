"""TDD tests for v1.5.8 local 5000-scale rating calibration lab, backtest, and CLI reports."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_ROOT = REPO_ROOT / "server"
SCRIPTS_ROOT = REPO_ROOT / "scripts"
for p in (str(SERVER_ROOT), str(SCRIPTS_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from hex_server.elo_store import HexEloStore  # noqa: E402
import flywheel_warehouse_sync as fws  # noqa: E402

from hex_helper.aram_elo.protocol import hash_puuid  # noqa: E402
from hex_helper.aram_elo.rating_lab import (  # noqa: E402
    CalibratedPlayerRating,
    RatingLabConfig,
    WarehouseMatchSample,
    WarehouseParticipantSample,
    calibrate_5000_ratings,
    compute_build_jsd,
    compute_player_contribution,
    estimate_prior_rating_5000,
    evaluate_rating_lab_backtest,
    load_warehouse_matches,
    select_qualified_high_band_samples,
    simulate_rating_lab_matches,
)
import run_rating_lab  # noqa: E402


BANNED_MD_ADVERBS_RE = re.compile(
    r"(?:极其|极为|非常|格外|尤为|分外|极度|无比|至关重要|重中之重|极大|极高|极低"
    r"|\bextremely\b|\bdrastically\b|\bimmensely\b|\bcrucially\b|\bparamount\b|\bvital\b|\benormous\b)",
    re.I,
)
ABS_HOME_RE = re.compile(
    r"/Users/[A-Za-z0-9_.-]+/|/home/[A-Za-z0-9_.-]+/|file:///[A-Za-z]:/|\b[A-Za-z]:[/\\](?:Users|Documents and Settings)[/\\]"
)


def _h(label: str) -> str:
    return hash_puuid(f"v158-rating-lab-{label}")


def _make_participant(
    label: str,
    team_id: int,
    won: int,
    hero_id: str,
    *,
    final_items: tuple[str, ...] = ("6655", "4645", "3089", "3020"),
    kills: int = 10,
    deaths: int = 5,
    assists: int = 15,
    damage_to_champions: int = 25000,
    gold_earned: int = 14000,
    aram_wr: float = 0.0,
    aram_games: int = 0,
    rank_prior: int = 0,
    hidden_history: bool = False,
) -> WarehouseParticipantSample:
    return WarehouseParticipantSample(
        puuid_hash=_h(label),
        team_id=team_id,
        hero_id=hero_id,
        won=won,
        final_items=final_items,
        kills=kills,
        deaths=deaths,
        assists=assists,
        damage_to_champions=damage_to_champions,
        gold_earned=gold_earned,
        aram_wr=aram_wr,
        aram_games=aram_games,
        rank_prior=rank_prior,
        hidden_history=hidden_history,
    )


def _make_match(
    match_key: str,
    t100: list[WarehouseParticipantSample],
    t200: list[WarehouseParticipantSample],
    *,
    auth_tier: str = "logged_in",
    dataset_mode: str = "normal",
    dataset_patch: str = "16.23",
    duration_s: int = 1080,
    played_at_ms: int = 1_764_500_000_000,
    queue_id: int = 2400,
) -> WarehouseMatchSample:
    winning_team_id = 100 if t100[0].won == 1 else 200
    return WarehouseMatchSample(
        match_key=match_key,
        queue_id=queue_id,
        duration_s=duration_s,
        played_at_ms=played_at_ms,
        dataset_patch=dataset_patch,
        dataset_mode=dataset_mode,
        auth_tier=auth_tier,
        winning_team_id=winning_team_id,
        participants=tuple([*t100, *t200]),
    )


def test_player_contribution_filters_afk_zero_damage_empty_items_and_carried_outlier() -> None:
    # Zero damage -> AFK/poisoned & outlier
    zero_dmg = _make_participant("afk-0", 100, 1, "10", damage_to_champions=0, kills=0, assists=2)
    m_zero = compute_player_contribution(zero_dmg, team_kills=40, team_damage=120000, duration_s=1000)
    assert m_zero.is_afk_or_poisoned is True
    assert m_zero.is_carried_outlier is True

    # Empty final_items -> AFK/poisoned & outlier even with damage
    empty_items = _make_participant("afk-items", 100, 1, "10", final_items=(), damage_to_champions=18000, kills=4, assists=8)
    m_empty = compute_player_contribution(empty_items, team_kills=40, team_damage=120000, duration_s=1000)
    assert m_empty.is_afk_or_poisoned is True
    assert m_empty.is_carried_outlier is True

    # Long match (>= 480s) with tiny damage (< 1500) and <= 1 KP -> AFK/poisoned
    tiny_long = _make_participant("afk-long", 100, 0, "10", damage_to_champions=1100, kills=0, assists=1)
    m_tiny = compute_player_contribution(tiny_long, team_kills=30, team_damage=90000, duration_s=600)
    assert m_tiny.is_afk_or_poisoned is True
    assert m_tiny.is_carried_outlier is True

    # Won game, low KP (<0.35), low dmg_share (<0.12), low assists (<0.50 * team_kills) -> carried outlier (not AFK)
    carried = _make_participant(
        "carried",
        100,
        1,
        "10",
        final_items=("6655", "3020"),
        kills=2,
        assists=8,
        damage_to_champions=10000,
        gold_earned=11000,
    )
    m_carried = compute_player_contribution(carried, team_kills=40, team_damage=120000, duration_s=1000)
    assert m_carried.is_afk_or_poisoned is False
    assert m_carried.is_carried_outlier is True
    assert m_carried.kp == pytest.approx(0.25)
    assert m_carried.dmg_share == pytest.approx(10000 / 120000)

    # Enchanter support: low damage share (0.09 < 0.12) but high assists (24 >= 0.50 * 40) -> NOT carried outlier
    enchanter = _make_participant(
        "enchanter",
        100,
        1,
        "267",
        final_items=("6617", "3504", "3107", "3158"),
        kills=1,
        assists=24,
        damage_to_champions=10800,
        gold_earned=12000,
    )
    m_ench = compute_player_contribution(enchanter, team_kills=40, team_damage=120000, duration_s=1000)
    assert m_ench.is_afk_or_poisoned is False
    assert m_ench.is_carried_outlier is False

    # High-output carry -> clamped perf_zscore <= 2.0
    carry = _make_participant(
        "carry",
        100,
        1,
        "222",
        kills=22,
        assists=18,
        damage_to_champions=60000,
        gold_earned=18000,
    )
    m_carry = compute_player_contribution(carry, team_kills=42, team_damage=120000, duration_s=1000)
    assert m_carry.is_carried_outlier is False
    assert -2.0 <= m_carry.perf_zscore <= 2.0
    assert m_carry.perf_zscore == pytest.approx(2.0)


def test_estimate_prior_rating_5000_exact_branches_and_no_auth_bias() -> None:
    cfg = RatingLabConfig()

    # Branch 1: unhidden + aram_games > 0 + rank_prior > 0 (legacy prior_kda=0.0 fallback)
    r1, c1 = estimate_prior_rating_5000(0.65, 20, 3000, False, cfg)
    wr_shrink = (20 * 0.65 + 10.0 * 0.5) / 30.0
    wr_prior = 2500.0 + (wr_shrink - 0.5) * 2400.0
    rank_mapped = 2500.0 + (3000 - 2200.0) * 0.45
    assert r1 == pytest.approx(0.70 * wr_prior + 0.30 * rank_mapped)
    assert c1 == pytest.approx(1.0)

    # Branch 2: unhidden + aram_games > 0 only
    r2, c2 = estimate_prior_rating_5000(0.60, 10, 0, False, cfg)
    wr_s2 = (10 * 0.60 + 5.0) / 20.0
    assert r2 == pytest.approx(2500.0 + (wr_s2 - 0.5) * 2400.0)
    assert c2 == pytest.approx(10.0 / 15.0)

    # Branch 3: hidden_history suppresses WR even if nonzero, falls back to rank_prior only
    r3, c3 = estimate_prior_rating_5000(0.95, 30, 3200, True, cfg)
    rm3 = 2500.0 + (3200 - 2200.0) * 0.45
    assert r3 == pytest.approx(2500.0 + 0.5 * (rm3 - 2500.0))
    assert c3 == pytest.approx(0.25)

    # Branch 4: missing both -> exact center 2500.0, conf 0.0
    r4, c4 = estimate_prior_rating_5000(0.80, 20, 0, True, cfg)
    assert r4 == pytest.approx(2500.0)
    assert c4 == pytest.approx(0.0)

    r5, c5 = estimate_prior_rating_5000(0.0, 0, 0, False, cfg)
    assert r5 == pytest.approx(2500.0)
    assert c5 == pytest.approx(0.0)


def test_auth_tier_weights_and_rejects_logged_in_privilege_escalation() -> None:
    cfg = RatingLabConfig()
    matches: list[WarehouseMatchSample] = []

    # Group L (logged_in, weight 1.0) vs neutral opponents, and Group A (anonymous, weight 0.5) vs separate neutral opponents
    l_players = [f"grpL-{i}" for i in range(5)]
    l_opp = [f"oppL-{i}" for i in range(5)]
    a_players = [f"grpA-{i}" for i in range(5)]
    a_opp = [f"oppA-{i}" for i in range(5)]

    for m_idx in range(4):
        matches.append(
            _make_match(
                f"cn:2400:L-{m_idx}",
                [_make_participant(p, 100, 1, str(10 + i), kills=10, assists=10, damage_to_champions=20000, gold_earned=13000) for i, p in enumerate(l_players)],
                [_make_participant(p, 200, 0, str(20 + i), kills=6, assists=6, damage_to_champions=15000, gold_earned=11000) for i, p in enumerate(l_opp)],
                auth_tier="logged_in",
                played_at_ms=1_764_500_000_000 + m_idx * 1000,
            )
        )
        matches.append(
            _make_match(
                f"cn:2400:A-{m_idx}",
                [_make_participant(p, 100, 1, str(10 + i), kills=10, assists=10, damage_to_champions=20000, gold_earned=13000) for i, p in enumerate(a_players)],
                [_make_participant(p, 200, 0, str(20 + i), kills=6, assists=6, damage_to_champions=15000, gold_earned=11000) for i, p in enumerate(a_opp)],
                auth_tier="anonymous",
                played_at_ms=1_764_500_000_000 + m_idx * 1000,
            )
        )

    calibrated = calibrate_5000_ratings(matches, config=cfg)
    avg_l = sum(calibrated[_h(p)].bt_rating for p in l_players) / 5.0
    avg_a = sum(calibrated[_h(p)].bt_rating for p in a_players) / 5.0
    assert avg_l > avg_a > 2500.0

    # Strict high-band gate: low-rating logged_in and insufficient-sample logged_in MUST NOT pass
    low_rated_logged_match = matches[0]  # logged_in, ~2600 avg and 4 games < 5
    selected_empty, items_empty = select_qualified_high_band_samples([low_rated_logged_match], calibrated, cfg)
    assert selected_empty == []
    assert items_empty == {}

    # Even if ratings are manually boosted above 3200, insufficient sample (games_count=2, prior_conf=0.0) MUST be blocked
    insufficient_ratings: dict[str, CalibratedPlayerRating] = {}
    for p in l_players + l_opp:
        pid = _h(p)
        insufficient_ratings[pid] = CalibratedPlayerRating(
            puuid_hash=pid,
            rating=3950.0,
            bt_rating=3950.0,
            prior_rating=2500.0,
            prior_confidence=0.0,
            perf_residual=0.0,
            mean_perf_z=0.0,
            games_count=2,
            wins_count=2,
            logged_in_games=2,
            anonymous_games=0,
            effective_weight=2.0,
            valid_perf_games=2,
            rd=220.0,
            is_rated=False,
        )
    sel_insuff, items_insuff = select_qualified_high_band_samples([low_rated_logged_match], insufficient_ratings, cfg)
    assert sel_insuff == []
    assert items_insuff == {}

    # Qualified ratings (>=5 games, >=3200 avg): anonymous blocked, >=2 AFK blocked, 1 outlier item filtered
    def _confident_ratings(score: float) -> dict[str, CalibratedPlayerRating]:
        return {
            pid: CalibratedPlayerRating(
                puuid_hash=pid,
                rating=score,
                bt_rating=score,
                prior_rating=3200.0,
                prior_confidence=0.9,
                perf_residual=0.0,
                mean_perf_z=0.0,
                games_count=8,
                wins_count=5,
                logged_in_games=8,
                anonymous_games=0,
                effective_weight=8.0,
                valid_perf_games=8,
                rd=150.0,
                is_rated=True,
            )
            for pid in (_h(p) for p in l_players + l_opp)
        }

    qualified_ratings = _confident_ratings(3820.0)

    anon_high_match = _make_match(
        "cn:2400:anon-high",
        [_make_participant(p, 100, 1, str(10 + i), final_items=("9991",)) for i, p in enumerate(l_players)],
        [_make_participant(p, 200, 0, str(20 + i), final_items=("9992",)) for i, p in enumerate(l_opp)],
        auth_tier="anonymous",
    )
    two_afk_match = _make_match(
        "cn:2400:two-afk",
        [
            _make_participant(l_players[0], 100, 1, "10", damage_to_champions=0, kills=0, assists=0),
            _make_participant(l_players[1], 100, 1, "11", final_items=(), damage_to_champions=5000),
            *[_make_participant(p, 100, 1, str(10 + i), final_items=("9993",)) for i, p in enumerate(l_players[2:], start=2)],
        ],
        [_make_participant(p, 200, 0, str(20 + i), final_items=("9994",)) for i, p in enumerate(l_opp)],
        auth_tier="logged_in",
    )
    valid_high_with_outlier = _make_match(
        "cn:2400:valid-high",
        [
            # Carried outlier on hero 10 with unique bait item "9999" -> must be excluded from high_item_counts!
            _make_participant(
                l_players[0],
                100,
                1,
                "10",
                final_items=("9999",),
                kills=1,
                assists=4,
                damage_to_champions=6000,
                gold_earned=10000,
            ),
            *[
                _make_participant(
                    p,
                    100,
                    1,
                    str(10 + i),
                    final_items=("3089", "4645"),
                    kills=12,
                    assists=18,
                    damage_to_champions=35000,
                    gold_earned=15000,
                )
                for i, p in enumerate(l_players[1:], start=1)
            ],
        ],
        [
            _make_participant(
                p,
                200,
                0,
                str(20 + i),
                final_items=("6655", "3135"),
                kills=8,
                assists=12,
                damage_to_champions=24000,
                gold_earned=13000,
            )
            for i, p in enumerate(l_opp)
        ],
        auth_tier="logged_in",
    )

    sel_q, items_q = select_qualified_high_band_samples(
        [anon_high_match, two_afk_match, valid_high_with_outlier],
        qualified_ratings,
        cfg,
    )
    assert [m.match_key for m in sel_q] == ["cn:2400:valid-high"]
    assert "10" not in items_q  # carried outlier hero's item excluded
    assert dict(items_q["11"]) == {"3089": 1, "4645": 1}

    # Boundary checks around default 3200.0 high-band threshold
    assert cfg.high_band_min_rating == 3200.0
    sel_pass_3250, _ = select_qualified_high_band_samples([valid_high_with_outlier], _confident_ratings(3250.0), cfg)
    assert [m.match_key for m in sel_pass_3250] == ["cn:2400:valid-high"]
    sel_fail_3150, items_fail_3150 = select_qualified_high_band_samples([valid_high_with_outlier], _confident_ratings(3150.0), cfg)
    assert sel_fail_3150 == []
    assert items_fail_3150 == {}


def test_below_3200_hard_gate_leaves_high_band_empty_and_blocks_wave4() -> None:
    # Only low/mid matches (<3200) -> high band must stay empty (no top-5% quantile relaxation)
    matches, anchors = simulate_rating_lab_matches(
        rng_seed=101,
        match_count=160,
        include_high_tiers=False,
    )
    assert anchors == {}

    report = evaluate_rating_lab_backtest(matches)
    assert report.high_band_qualified_matches == 0
    assert report.build_separation_jsd == 0.0
    assert report.wave4_readiness_gate["passed"] is False
    reasons = report.wave4_readiness_gate["blocking_reasons"]
    assert isinstance(reasons, list) and len(reasons) >= 1
    assert any("high_band" in r and "min_rating=3200" in r for r in reasons)


def test_multitier_backtest_auc_brier_ece_and_jsd_math_exact() -> None:
    matches, seed_anchors = simulate_rating_lab_matches(
        rng_seed=20261204,
        match_count=450,
        include_high_tiers=True,
    )
    report = evaluate_rating_lab_backtest(matches, seed_anchors=seed_anchors)

    # 80% / 20% chronological split check
    assert report.total_matches == 450
    assert report.train_matches == 360
    assert report.test_matches == 90
    assert report.test_matches_evaluated == 90

    # Backtest quality assertions
    assert report.roc_auc >= 0.65
    assert report.model_brier < report.baseline_brier
    assert report.model_log_loss < report.baseline_log_loss
    assert report.high_band_qualified_matches > 0
    assert report.build_separation_jsd > 0.0

    # High vs low tier separation
    ts = report.tier_summary
    assert ts["high_band_min_rating"] == 3200.0
    assert ts["mean_rating_below_2500"] < 2200.0
    assert ts["mean_rating_high_band"] >= 3750.0
    assert ts["max_rating"] > 4100.0

    # Independently recompute model_brier and 10-bin ECE from raw test predictions (< 1e-6 tolerance)
    preds = report.test_predictions
    ys = report.test_outcomes
    assert len(preds) == len(ys) == report.test_matches_evaluated
    recomputed_brier = sum((p - y) ** 2 for p, y in zip(preds, ys)) / len(ys)
    assert abs(recomputed_brier - report.model_brier) < 1e-6

    bins: list[list[tuple[float, int]]] = [[] for _ in range(10)]
    for p, y in zip(preds, ys):
        b_idx = min(9, max(0, int(min(1.0, max(0.0, p)) * 10)))
        bins[b_idx].append((p, y))
    recomputed_ece = sum(
        (len(b) / len(ys)) * abs((sum(y for _, y in b) / len(b)) - (sum(p for p, _ in b) / len(b)))
        for b in bins
        if b
    )
    assert abs(recomputed_ece - report.calibration_ece) < 1e-6

    # Verify JSD properties directly
    assert compute_build_jsd({"1": {"a": 10, "b": 10}}, {"1": {"a": 10, "b": 10}}) == pytest.approx(0.0, abs=1e-9)
    assert compute_build_jsd({"1": {"a": 10}}, {"1": {"b": 10}}) == pytest.approx(1.0, abs=1e-9)
    assert compute_build_jsd({"1": {"a": 3}}, {"1": {"b": 10}}, min_hero_picks=5) == 0.0

    # Even with strong synthetic AUC, < 3000 total matches must keep wave4_readiness_gate["passed"] False
    assert report.wave4_readiness_gate["passed"] is False


def test_load_warehouse_matches_both_dbs_and_cli_reports_hygiene(tmp_path: Path) -> None:
    # 1. Build real HexEloStore source DB -> sync via flywheel_warehouse_sync into flywheel_warehouse.db
    source_db = tmp_path / "hex_server.db"
    warehouse_db = tmp_path / "wh" / "flywheel_warehouse.db"

    store = HexEloStore(source_db)
    store.init_schema()
    t100 = [_h(f"db-a-{i}") for i in range(5)]
    t200 = [_h(f"db-b-{i}") for i in range(5)]

    def _payload(mk: str, mode: str, patch: str, played_ms: int) -> dict[str, Any]:
        return {
            "match_key": mk,
            "queue_id": 2400,
            "duration_s": 1020,
            "early_surrender": False,
            "dataset_patch": patch,
            "dataset_mode": mode,
            "played_at_ms": played_ms,
            "participants": [
                {
                    "puuid_hash": h,
                    "team_id": 100,
                    "won": 1,
                    "hero_id": str(10 + idx),
                    "slot1_2_3_items": ["6655", "4645"],
                    "final_items": ["6655", "4645", "3089"],
                    "selected_augments": ["1002", "1315"],
                    "kills": 12,
                    "deaths": 4,
                    "assists": 16,
                    "damage_to_champions": 31000,
                    "gold_earned": 15000,
                }
                for idx, h in enumerate(t100)
            ]
            + [
                {
                    "puuid_hash": h,
                    "team_id": 200,
                    "won": 0,
                    "hero_id": str(20 + idx),
                    "slot1_2_3_items": ["3084"],
                    "final_items": ["3084", "3083"],
                    "selected_augments": ["1077"],
                    "kills": 5,
                    "deaths": 12,
                    "assists": 9,
                    "damage_to_champions": 18000,
                    "gold_earned": 12000,
                }
                for idx, h in enumerate(t200)
            ],
            "lobby_prior": {
                "scouted_count": 10,
                "rated_count": 8,
                "hidden_count": 2,
                "high_wr_player_count": 2,
                "high_rank_player_count": 1,
                "apex_rank_player_count": 0,
                "mean_aram_wr": 0.56,
                "mean_aram_games": 14.0,
                "mean_rank_prior": 2450.0,
                "mean_scout_rating": 2550.0,
                "team100_mean_scout_rating": 2600.0,
                "team200_mean_scout_rating": 2500.0,
                "per_player_priors": [
                    {
                        "puuid_hash": t100[0],
                        "rank_prior": 2900,
                        "aram_wr": 0.62,
                        "aram_games": 18,
                        "kda": 3.5,
                        "hidden_history": False,
                    }
                ],
            },
        }

    for k in range(6):
        mode = "first-prismatic" if k % 2 == 1 else "normal"
        patch = "16.23" if k < 4 else "16.24"
        store.ingest_flywheel_match(
            _payload(f"cn:2400:db-{k}", mode, patch, 1_764_500_000_000 + k * 60_000),
            auth_tier="logged_in",
            reporter_user_id=7,
        )

    fws.sync_warehouse_once(source_db=source_db, warehouse_db=warehouse_db, retention_days=14, execute_prune=False)

    # Load from both flywheel_warehouse.db and hex_server.db
    wh_all = load_warehouse_matches(warehouse_db)
    srv_all = load_warehouse_matches(source_db)
    assert len(wh_all) == 6 and len(srv_all) == 6
    wh_p0 = next(p for p in wh_all[0].participants if p.puuid_hash == t100[0])
    assert wh_p0.aram_wr == pytest.approx(0.62)
    assert wh_p0.aram_games == 18
    assert wh_p0.rank_prior == 2900
    assert wh_all[0].auth_tier == "logged_in"

    wh_fp = load_warehouse_matches(warehouse_db, dataset_patch="16.23", dataset_mode="first-prismatic")
    assert len(wh_fp) == 2
    assert [m.match_key for m in wh_fp] == ["cn:2400:db-1", "cn:2400:db-3"]

    # Also verify legacy pre-v1.5.8 hex_server.db without optional columns loads cleanly
    legacy_db = tmp_path / "legacy_hex_server.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE hex_elo_matches (
            match_key TEXT PRIMARY KEY,
            queue_id INTEGER NOT NULL,
            dataset_patch TEXT NOT NULL DEFAULT '',
            duration_s INTEGER NOT NULL,
            played_at_ms INTEGER NOT NULL DEFAULT 0,
            team100_avg_before REAL NOT NULL,
            team200_avg_before REAL NOT NULL,
            match_avg_elo REAL NOT NULL,
            winning_team_id INTEGER NOT NULL,
            ingested_at TEXT NOT NULL
        );
        CREATE TABLE hex_elo_match_ledger (
            match_key TEXT NOT NULL,
            puuid_hash TEXT NOT NULL,
            team_id INTEGER NOT NULL,
            hero_id TEXT NOT NULL DEFAULT '',
            won INTEGER NOT NULL,
            rating_before REAL NOT NULL,
            rating_after REAL NOT NULL,
            delta REAL NOT NULL,
            rd_after REAL NOT NULL,
            slot1_item TEXT NOT NULL DEFAULT '',
            slot2_item TEXT NOT NULL DEFAULT '',
            slot3_item TEXT NOT NULL DEFAULT '',
            selected_augments_json TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (match_key, puuid_hash)
        );
        """
    )
    conn.execute(
        "INSERT INTO hex_elo_matches VALUES ('cn:2400:leg-1', 2400, '16.22', 950, 1764000000000, 2000.0, 2000.0, 2000.0, 100, '2026-11-01T00:00:00Z');"
    )
    for idx in range(10):
        tid = 100 if idx < 5 else 200
        conn.execute(
            "INSERT INTO hex_elo_match_ledger VALUES ('cn:2400:leg-1', ?, ?, ?, ?, 2000.0, 2015.0, 15.0, 280.0, '6655', '', '', '[\"1002\"]');",
            (_h(f"leg-{idx}"), tid, str(10 + idx), 1 if tid == 100 else 0),
        )
    conn.commit()
    conn.close()

    leg_matches = load_warehouse_matches(legacy_db)
    assert len(leg_matches) == 1
    assert leg_matches[0].auth_tier == "anonymous"
    assert leg_matches[0].dataset_mode == "normal"
    assert leg_matches[0].participants[0].final_items == ()

    # 2. Run CLI --mode synthetic (default report dir <warehouse_db.parent>/reports) + --seed-anchors
    anchors_file = tmp_path / "seed_anchors.json"
    anchors_file.write_text(json.dumps([{"puuid_hash": t100[0], "anchor_rating": 3900.0}]), encoding="utf-8")

    rc_syn = run_rating_lab.main(
        [
            "--mode",
            "synthetic",
            "--warehouse-db",
            str(warehouse_db),
            "--synthetic-matches",
            "180",
        ]
    )
    assert rc_syn == 0
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    default_reports_dir = warehouse_db.parent / "reports"
    syn_json = default_reports_dir / f"rating_lab_synthetic_{today_str}.json"
    syn_md = default_reports_dir / f"rating_lab_synthetic_{today_str}.md"
    assert syn_json.is_file() and syn_md.is_file()

    # 3. Run CLI --mode warehouse with explicit --out-dir & --seed-anchors
    custom_out = tmp_path / "lab_out"
    rc_wh = run_rating_lab.main(
        [
            "--mode",
            "warehouse",
            "--warehouse-db",
            str(warehouse_db),
            "--seed-anchors",
            str(anchors_file),
            "--out-dir",
            str(custom_out),
        ]
    )
    assert rc_wh == 0
    wh_json = custom_out / f"rating_lab_warehouse_{today_str}.json"
    wh_md = custom_out / f"rating_lab_warehouse_{today_str}.md"
    assert wh_json.is_file() and wh_md.is_file()

    parsed_wh = json.loads(wh_json.read_text(encoding="utf-8"))
    assert parsed_wh["total_matches"] == 6
    assert parsed_wh["tier_summary"]["high_band_min_rating"] == 3200.0
    assert parsed_wh["wave4_readiness_gate"]["passed"] is False

    for md_path in (syn_md, wh_md):
        md_text = md_path.read_text(encoding="utf-8")
        assert "3200 分硬门控合格高分局数" in md_text
        assert "3600 分硬门控" not in md_text
        assert "*" not in md_text
        assert "~" not in md_text
        assert "～" not in md_text
        assert not BANNED_MD_ADVERBS_RE.search(md_text)
        assert not ABS_HOME_RE.search(md_text)

    override_out = tmp_path / "lab_override"
    rc_override = run_rating_lab.main(
        [
            "--mode",
            "warehouse",
            "--warehouse-db",
            str(warehouse_db),
            "--high-band-min-rating",
            "3300",
            "--out-dir",
            str(override_out),
        ]
    )
    assert rc_override == 0
    override_md = (override_out / f"rating_lab_warehouse_{today_str}.md").read_text(encoding="utf-8")
    assert "3300 分硬门控合格高分局数" in override_md

    # 4. Missing warehouse DB returns non-zero cleanly
    rc_missing = run_rating_lab.main(["--mode", "warehouse", "--warehouse-db", str(tmp_path / "nope.db")])
    assert rc_missing != 0


def test_perf_residual_team_demeaning_and_wave4_positive_gate() -> None:
    cfg = RatingLabConfig()
    carry = "perf-carry"
    coast = "perf-coast"
    afk_mate = "perf-afk"
    others = [f"perf-other-{i}" for i in range(2)]
    opps = [f"perf-opp-{i}" for i in range(5)]

    matches: list[WarehouseMatchSample] = []
    for k in range(6):
        matches.append(
            _make_match(
                f"cn:2400:perf-{k}",
                [
                    _make_participant(carry, 100, 1, "10", kills=18, assists=18, damage_to_champions=55000, gold_earned=17000),
                    _make_participant(coast, 100, 1, "11", kills=5, assists=16, damage_to_champions=16000, gold_earned=15000),
                    _make_participant(afk_mate, 100, 1, "12", kills=0, assists=0, damage_to_champions=0, gold_earned=7000),
                    _make_participant(others[0], 100, 1, "13", kills=8, assists=14, damage_to_champions=22000, gold_earned=13500),
                    _make_participant(others[1], 100, 1, "14", kills=9, assists=15, damage_to_champions=23000, gold_earned=13500),
                ],
                [_make_participant(p, 200, 0, str(20 + idx), kills=5, assists=10, damage_to_champions=18000, gold_earned=12000) for idx, p in enumerate(opps)],
                played_at_ms=1_764_500_000_000 + k * 60_000,
            )
        )

    calibrated = calibrate_5000_ratings(matches, config=cfg)
    c_carry = calibrated[_h(carry)]
    c_coast = calibrated[_h(coast)]
    c_afk = calibrated[_h(afk_mate)]

    assert c_carry.bt_rating == pytest.approx(c_coast.bt_rating, abs=1e-6)
    assert c_carry.perf_residual > 0.0
    assert c_coast.perf_residual < 0.0
    assert abs(c_carry.perf_residual) <= cfg.perf_residual_cap
    assert c_carry.rating > c_coast.rating
    assert c_afk.valid_perf_games == 0
    assert c_afk.perf_residual == 0.0

    # Verify wave4_readiness_gate passes when all thresholds are met
    sim_matches, sim_anchors = simulate_rating_lab_matches(rng_seed=20261204, match_count=450, include_high_tiers=True)
    custom_cfg = RatingLabConfig(
        gate_min_matches=400,
        gate_min_rated_players=50,
        gate_min_auc=0.60,
        gate_max_brier=0.245,
        gate_min_high_matches=30,
        gate_min_item_coverage=0.90,
    )
    report_pass = evaluate_rating_lab_backtest(sim_matches, seed_anchors=sim_anchors, config=custom_cfg)
    assert report_pass.wave4_readiness_gate["passed"] is True
    assert report_pass.wave4_readiness_gate["blocking_reasons"] == []


def test_estimate_prior_incorporates_kda_signal_and_preserves_monotonicity() -> None:
    cfg = RatingLabConfig()
    lo_r, _ = estimate_prior_rating_5000(0.50, 20, 0, False, cfg, prior_kda=1.6)
    hi_r, _ = estimate_prior_rating_5000(0.50, 20, 0, False, cfg, prior_kda=4.8)
    assert hi_r > lo_r + 120.0
    legacy_r, legacy_c = estimate_prior_rating_5000(0.60, 15, 2500, False, cfg)
    assert legacy_r > 2500.0 and legacy_c == 1.0


def test_role_demeaned_perf_reduces_support_vs_carry_spread() -> None:
    cfg = RatingLabConfig()
    matches, anchors = simulate_rating_lab_matches(rng_seed=20261210, match_count=120, include_high_tiers=True)
    report = evaluate_rating_lab_backtest(matches, seed_anchors=anchors, config=cfg)
    assert report.calibration_temp >= 0.5
    assert report.model_brier <= report.baseline_brier
    assert report.role_perf_spread >= 0.0


