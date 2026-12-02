"""Unit & synthetic multi-tier backtest tests for HexHelper exclusive ARAM: Mayhem Elo / Glicko-2 engine."""

from __future__ import annotations

from hex_helper.aram_elo import (
    EloConfig,
    FlywheelMatchRecord,
    FlywheelPlayerRecord,
    HexAramEloEngine,
    PlayerEloState,
    UNRATED_DISPLAY_LABEL,
    compute_5v5_glicko2_step,
    compute_lobby_team_averages,
    compute_team_expected_win_prob,
    evaluate_backtest_metrics,
    hash_puuid,
    resolve_player_rating_view,
    simulate_multitier_ecosystem,
    solve_batch_ratings,
)


def _make_simple_match(
    match_key: str,
    t100_hashes: list[str],
    t200_hashes: list[str],
    *,
    t100_won: bool = True,
    queue_id: int = 2400,
    duration_s: int = 1100,
    played_at_ms: int = 1_764_500_000_000,
) -> FlywheelMatchRecord:
    players = [
        FlywheelPlayerRecord(
            puuid_hash=h,
            team_id=100,
            won=1 if t100_won else 0,
            hero_id=str(idx + 1),
            slot1_2_3_items=("3118", "4645", "3089"),
        )
        for idx, h in enumerate(t100_hashes)
    ] + [
        FlywheelPlayerRecord(
            puuid_hash=h,
            team_id=200,
            won=0 if t100_won else 1,
            hero_id=str(idx + 11),
            slot1_2_3_items=("6672", "3085", "3031"),
        )
        for idx, h in enumerate(t200_hashes)
    ]
    return FlywheelMatchRecord(
        match_key=match_key,
        game_id=abs(hash(match_key)) % 10_000_000 + 1,
        queue_id=queue_id,
        duration_s=duration_s,
        players=tuple(players),
        dataset_patch="16.23",
        played_at_ms=played_at_ms,
        early_surrender=False,
        timeline_available=True,
    )


def test_5v5_team_expectation_dynamic_k_and_uncapped_apex() -> None:
    p_even = compute_team_expected_win_prob(2500.0, 2500.0)
    assert abs(p_even - 0.5) < 1e-9

    p_adv = compute_team_expected_win_prob(3000.0, 2400.0)
    p_dis = compute_team_expected_win_prob(2400.0, 3000.0)
    assert p_adv > 0.85
    assert abs((p_adv + p_dis) - 1.0) < 1e-9

    # Placement player (RD=300) moves faster than veteran (RD=110) in same match
    t100 = [
        PlayerEloState(hash_puuid("newbie"), rating=2000.0, rd=300.0),
        PlayerEloState(hash_puuid("vet"), rating=2000.0, rd=110.0),
        PlayerEloState(hash_puuid("a3"), rating=2000.0, rd=150.0),
        PlayerEloState(hash_puuid("a4"), rating=2000.0, rd=150.0),
        PlayerEloState(hash_puuid("a5"), rating=2000.0, rd=150.0),
    ]
    t200 = [PlayerEloState(hash_puuid(f"b{i}"), rating=2000.0, rd=150.0) for i in range(5)]
    _, _, deltas = compute_5v5_glicko2_step(t100, t200, winning_team_id=100)
    by_id = {d.puuid_hash: d for d in deltas}
    assert by_id[hash_puuid("newbie")].delta > by_id[hash_puuid("vet")].delta * 2.0
    assert by_id[hash_puuid("newbie")].rd_after < by_id[hash_puuid("newbie")].rd_before

    # Uncapped apex: seed starting at 4350 climbs above 4400+ without any 4200 cap!
    eng = HexAramEloEngine()
    apex_h = hash_puuid("apex-seed-no-cap")
    eng.register_seed_anchor(apex_h, 4350.0, seed_source="tournament_top")
    allies = [apex_h] + [hash_puuid(f"ally-{i}") for i in range(4)]
    enemies = [hash_puuid(f"enemy-{i}") for i in range(5)]
    for h in allies[1:] + enemies:
        eng.register_seed_anchor(h, 4350.0, seed_source="high_elo_premade")
    for k in range(8):
        res = eng.apply_match(_make_simple_match(f"cn:2400:{7000 + k}", allies, enemies, t100_won=True))
        assert res.applied is True
    assert eng.players[apex_h].rating > 4450.0
    view = eng.get_rating_view(apex_h)
    assert view.is_rated is True and view.display_rating is not None and view.display_rating > 4450


def test_unrated_gate_prevents_fake_1900_and_detaches_from_sr_rank() -> None:
    # 0, 1, 4 games -> strictly unrated "暂无评分", never fake 1900
    for games in (0, 1, 4):
        st = PlayerEloState(hash_puuid(f"low-{games}"), rating=2650.0, games_count=games, wins_count=games)
        view = resolve_player_rating_view(st)
        assert view.is_rated is False
        assert view.display_rating is None
        assert view.display_label == UNRATED_DISPLAY_LABEL
        assert view.status == "unrated_insufficient_games"

    # Hidden history -> strictly unrated "暂无评分" even if caller has stale/hidden profile
    st_hidden = PlayerEloState(hash_puuid("hidden-1"), rating=3100.0, games_count=12, wins_count=8)
    view_hidden = resolve_player_rating_view(st_hidden, hidden_history=True)
    assert view_hidden.is_rated is False
    assert view_hidden.display_rating is None
    assert view_hidden.display_label == UNRATED_DISPLAY_LABEL
    assert view_hidden.status == "unrated_hidden_history"

    # Exactly 5 valid games -> rated
    st_five = PlayerEloState(hash_puuid("five-games"), rating=2822.4, games_count=5, wins_count=3)
    view_five = resolve_player_rating_view(st_five)
    assert view_five.is_rated is True
    assert view_five.display_rating == 2822
    assert view_five.display_label == "2822"
    assert view_five.status == "rated"

    # Detachment from Summoner's Rift rank: engine takes zero Rift rank inputs; identical ARAM history -> identical rating
    eng_iron = HexAramEloEngine()
    eng_challenger = HexAramEloEngine()
    a = [hash_puuid(f"det-a-{i}") for i in range(5)]
    b = [hash_puuid(f"det-b-{i}") for i in range(5)]
    for k in range(6):
        m = _make_simple_match(f"cn:2400:{8000 + k}", a, b, t100_won=(k % 3 != 0))
        eng_iron.apply_match(m)
        eng_challenger.apply_match(m)
    assert eng_iron.players[a[0]].rating == eng_challenger.players[a[0]].rating


def test_lobby_team_average_matches_competitor_screenshots_and_excludes_unrated() -> None:
    # Screenshot 1: Blue [2444, 2768, 2096, 2988, 2583] -> 2576 vs Red [1988, 2734, 4379, 2822, 1294] -> 2643
    blue_views = [
        resolve_player_rating_view(PlayerEloState(hash_puuid(f"s1-b{i}"), rating=float(r), games_count=20))
        for i, r in enumerate((2444, 2768, 2096, 2988, 2583))
    ]
    red_views = [
        resolve_player_rating_view(PlayerEloState(hash_puuid(f"s1-r{i}"), rating=float(r), games_count=20))
        for i, r in enumerate((1988, 2734, 4379, 2822, 1294))
    ]
    avg_s1 = compute_lobby_team_averages(blue_views, red_views)
    assert avg_s1.my_avg_rating == 2576 and avg_s1.my_rated_count == 5
    assert avg_s1.enemy_avg_rating == 2643 and avg_s1.enemy_rated_count == 5
    assert avg_s1.rating_gap == -67

    # Screenshot 2: Left [暂无评分, 4403, 3078, 2798, 3190] -> 3367 (4/5) vs Right [3709, 2732, 2822, 3663, 3195] -> 3224 (5/5)
    left_views = [
        resolve_player_rating_view(PlayerEloState(hash_puuid("s2-corki"), rating=1900.0, games_count=2)),
        *[
            resolve_player_rating_view(PlayerEloState(hash_puuid(f"s2-l{i}"), rating=float(r), games_count=25))
            for i, r in enumerate((4403, 3078, 2798, 3190))
        ],
    ]
    right_views = [
        resolve_player_rating_view(PlayerEloState(hash_puuid(f"s2-r{i}"), rating=float(r), games_count=25))
        for i, r in enumerate((3709, 2732, 2822, 3663, 3195))
    ]
    avg_s2 = compute_lobby_team_averages(left_views, right_views)
    assert avg_s2.my_rated_count == 4 and avg_s2.my_unrated_count == 1
    assert avg_s2.my_avg_rating == 3367  # Unrated Corki strictly excluded from denominator!
    assert avg_s2.enemy_rated_count == 5 and avg_s2.enemy_avg_rating == 3224
    assert avg_s2.rating_gap == 143
    assert "我方均值占优" in avg_s2.summary_text


def test_anti_farming_idempotency_and_invalid_queue_guard() -> None:
    eng = HexAramEloEngine()
    a = [hash_puuid(f"idem-a-{i}") for i in range(5)]
    b = [hash_puuid(f"idem-b-{i}") for i in range(5)]

    m_valid = _make_simple_match("cn:2400:99001", a, b, t100_won=True)
    r1 = eng.apply_match(m_valid)
    assert r1.applied is True and r1.duplicate is False
    rating_after_first = eng.players[a[0]].rating

    # Duplicate submission (e.g. another teammate uploads the same match) -> 0 change
    r2 = eng.apply_match(m_valid)
    assert r2.applied is False and r2.duplicate is True and r2.reason == "duplicate_match_key"
    assert eng.players[a[0]].rating == rating_after_first
    assert eng.players[a[0]].games_count == 1

    # Queue 450 & <300s matches rejected without mutating ratings
    r450 = eng.apply_match(_make_simple_match("cn:450:99002", a, b, queue_id=450))
    assert r450.applied is False and r450.reason == "unsupported_queue_id:450"
    rshort = eng.apply_match(_make_simple_match("cn:2400:99003", a, b, duration_s=180))
    assert rshort.applied is False and rshort.reason.startswith("duration_too_short")
    assert eng.players[a[0]].games_count == 1


def test_multitier_ecosystem_batch_and_online_backtest_convergence() -> None:
    eco = simulate_multitier_ecosystem(rng_seed=20261201, train_match_count=520, test_match_count=120)

    # Inject duplicate match + queue 450 noise to verify batch solver cleans them automatically
    noisy_matches = list(eco.train_matches) + [
        eco.train_matches[0],  # duplicate
        _make_simple_match(
            "cn:450:888888",
            [p.puuid_hash for p in eco.train_matches[0].players[:5]],
            [p.puuid_hash for p in eco.train_matches[0].players[5:]],
            queue_id=450,
        ),
    ]

    report = solve_batch_ratings(noisy_matches, seed_anchors=eco.seed_anchors)
    assert report.converged is True
    assert report.final_log_posterior > report.initial_log_posterior
    assert report.duplicate_matches == 1
    assert report.skipped_matches == 1
    assert report.anchor_mae is not None and report.anchor_mae < 150.0

    metrics = evaluate_backtest_metrics(eco, report.states)
    assert metrics["spearman_rho"] >= 0.90
    tm = metrics["tier_means"]
    assert tm["T1_low"] < tm["T2_mid"] < tm["T3_high"] < tm["T4_apex"]
    assert metrics["apex_max_rating"] > 4200.0  # Uncapped above legacy 4200 ceiling
    assert metrics["test_brier_score"] < 0.22  # Substantially beats 0.25 naive baseline
    assert metrics["test_log_loss"] < 0.62  # Substantially beats 0.6931 naive baseline

    # Mixed 5-stack premade separation: apex player (4400) cleanly separated from low-tier friend (1250)
    premade_apex = report.states[eco.mixed_premade_pids[0]]
    premade_low = report.states[eco.mixed_premade_pids[-1]]
    assert premade_apex.rating - premade_low.rating > 2000.0

    # Low-sample players (<5 valid games) strictly output "暂无评分" despite CHALLENGER Rift tag
    for low_pid in eco.low_sample_pids:
        assert eco.rift_ranks[low_pid] == "CHALLENGER"
        view = resolve_player_rating_view(report.states.get(low_pid), puuid_hash=low_pid)
        assert view.is_rated is False
        assert view.display_rating is None
        assert view.display_label == UNRATED_DISPLAY_LABEL

    # Online incremental Glicko-2 mode initialized with seed anchors also preserves tier ordering & uncapped apex
    eng = HexAramEloEngine(config=EloConfig())
    for pid, anchor in eco.seed_anchors.items():
        eng.register_seed_anchor(pid, anchor)
    for m in eco.train_matches:
        eng.apply_match(m)
    online_metrics = evaluate_backtest_metrics(eco, eng.players)
    otm = online_metrics["tier_means"]
    assert otm["T1_low"] < otm["T2_mid"] < otm["T3_high"] < otm["T4_apex"]
    assert online_metrics["apex_max_rating"] > 4200.0
    assert online_metrics["test_brier_score"] < 0.24
