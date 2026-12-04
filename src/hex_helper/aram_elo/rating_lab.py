"""Local 5000-scale multi-dimensional rating calibration lab, high-band hard gate, and temporal backtest."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import random
import sqlite3
from typing import Any, Mapping, Sequence

from hex_helper.aram_elo.engine import DEFAULT_LOGISTIC_SCALE_D, _glicko_g, _sigmoid, spearman_correlation
from hex_helper.aram_elo.protocol import MAX_VALID_DURATION_S, MAYHEM_VALID_QUEUE_IDS, MIN_VALID_DURATION_S, hash_puuid


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) else default
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else default
    try:
        fval = float(str(val).strip())
        return fval if math.isfinite(fval) else default
    except (TypeError, ValueError):
        return default


def _parse_json_value(raw: Any, expect: type) -> Any:
    if isinstance(raw, expect):
        return raw
    if isinstance(raw, tuple) and expect is list:
        return list(raw)
    if isinstance(raw, Mapping) and expect is dict:
        return dict(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text in ("[]", "{}", "null", "None"):
            return expect()
        try:
            loaded = json.loads(text)
            if isinstance(loaded, expect):
                return loaded
        except ValueError:
            pass
    return expect()


@dataclass(frozen=True)
class RatingLabConfig:
    """Locked configuration & Wave 4 readiness thresholds for the 5000-scale rating lab."""

    scale_center: float = 2500.0
    scale_min: float = 400.0
    scale_max: float = 5000.0
    logistic_scale_d: float = DEFAULT_LOGISTIC_SCALE_D
    logged_in_weight: float = 1.0
    anonymous_weight: float = 0.5
    prior_weight: float = 1.6
    batch_prior_sigma: float = 950.0
    batch_anchor_sigma: float = 180.0
    batch_max_iters: int = 200
    batch_tol: float = 1e-3
    perf_residual_cap: float = 150.0
    min_rated_games: int = 5
    init_rd: float = 300.0
    min_rd: float = 110.0
    max_rd: float = 350.0
    high_band_min_rating: float = 3600.0
    high_band_min_rated_players: int = 4
    allow_anonymous_high: bool = False
    min_hero_picks: int = 5
    gate_min_matches: int = 3000
    gate_min_rated_players: int = 500
    gate_min_auc: float = 0.56
    gate_max_brier: float = 0.245
    gate_min_high_matches: int = 500
    gate_min_item_coverage: float = 0.90

    @property
    def glicko_scale_c(self) -> float:
        return self.logistic_scale_d / math.log(10.0)


@dataclass(frozen=True)
class WarehouseParticipantSample:
    """Zero-PII per-player ledger sample enriched with optional pre-game lobby prior."""

    puuid_hash: str
    team_id: int
    hero_id: str
    won: int
    final_items: tuple[str, ...] = ()
    slot1_2_3_items: tuple[str, ...] = ()
    selected_augments: tuple[str, ...] = ()
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    damage_to_champions: int = 0
    gold_earned: int = 0
    rank_prior: int = 0
    aram_wr: float = 0.0
    aram_games: int = 0
    prior_kda: float = 0.0
    hidden_history: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "puuid_hash", str(self.puuid_hash or "").strip().lower())
        object.__setattr__(self, "team_id", int(self.team_id))
        object.__setattr__(self, "hero_id", str(self.hero_id or "").strip())
        object.__setattr__(self, "won", 1 if int(self.won) == 1 else 0)
        for attr in ("final_items", "slot1_2_3_items", "selected_augments"):
            object.__setattr__(self, attr, tuple(str(x).strip() for x in (getattr(self, attr) or ()) if str(x).strip()))
        for attr in ("kills", "deaths", "assists", "damage_to_champions", "gold_earned", "aram_games"):
            object.__setattr__(self, attr, max(0, int(getattr(self, attr))))
        object.__setattr__(self, "rank_prior", max(0, min(5000, int(self.rank_prior))))
        object.__setattr__(self, "aram_wr", _clamp(float(self.aram_wr), 0.0, 1.0))
        object.__setattr__(self, "prior_kda", max(0.0, float(self.prior_kda)))
        object.__setattr__(self, "hidden_history", bool(self.hidden_history))


@dataclass(frozen=True)
class WarehouseMatchSample:
    """Zero-PII 10-player match sample loaded from warehouse or simulation."""

    match_key: str
    queue_id: int
    duration_s: int
    played_at_ms: int
    dataset_patch: str = ""
    dataset_mode: str = "normal"
    auth_tier: str = "anonymous"
    winning_team_id: int = 0
    participants: tuple[WarehouseParticipantSample, ...] = ()
    lobby_prior: dict[str, Any] = field(default_factory=dict)
    ingested_at: str = ""
    reporter_user_id: int | None = None

    def __post_init__(self) -> None:
        parts = tuple(self.participants or ())
        object.__setattr__(self, "match_key", str(self.match_key or "").strip())
        object.__setattr__(self, "queue_id", int(self.queue_id))
        object.__setattr__(self, "duration_s", int(self.duration_s))
        object.__setattr__(self, "played_at_ms", int(self.played_at_ms))
        object.__setattr__(self, "dataset_patch", str(self.dataset_patch or "").strip())
        mode_clean = str(self.dataset_mode or "").strip().lower()
        object.__setattr__(self, "dataset_mode", "first-prismatic" if mode_clean == "first-prismatic" else "normal")
        auth_clean = str(self.auth_tier or "").strip().lower()
        resolved_auth = "logged_in" if (auth_clean == "logged_in" or self.reporter_user_id is not None) else "anonymous"
        object.__setattr__(self, "auth_tier", resolved_auth)
        win_tid = int(self.winning_team_id or 0)
        if win_tid not in (100, 200):
            win_tid = next((p.team_id for p in parts if p.won == 1 and p.team_id in (100, 200)), 0)
        object.__setattr__(self, "winning_team_id", win_tid)
        object.__setattr__(self, "participants", parts)
        object.__setattr__(self, "lobby_prior", dict(self.lobby_prior) if isinstance(self.lobby_prior, Mapping) else {})
        object.__setattr__(self, "ingested_at", str(self.ingested_at or "").strip())


@dataclass(frozen=True)
class PlayerContributionMetrics:
    """Per-match combat contribution & AFK / carried-outlier diagnostic metrics."""

    kp: float
    dmg_share: float
    gold_eff: float
    dpm: float
    perf_zscore: float
    is_afk_or_poisoned: bool
    is_carried_outlier: bool


@dataclass(frozen=True)
class CalibratedPlayerRating:
    """Calibrated 5000-scale player rating with prior, BT equilibrium, and perf residual breakdown."""

    puuid_hash: str
    rating: float
    bt_rating: float
    prior_rating: float
    prior_confidence: float
    perf_residual: float
    mean_perf_z: float
    games_count: int
    wins_count: int
    logged_in_games: int
    anonymous_games: int
    effective_weight: float
    valid_perf_games: int
    rd: float
    is_rated: bool
    seed_anchor_rating: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "puuid_hash": self.puuid_hash, "rating": round(self.rating, 4), "bt_rating": round(self.bt_rating, 4),
            "prior_rating": round(self.prior_rating, 4), "prior_confidence": round(self.prior_confidence, 4),
            "perf_residual": round(self.perf_residual, 4), "mean_perf_z": round(self.mean_perf_z, 4),
            "games_count": self.games_count, "wins_count": self.wins_count,
            "logged_in_games": self.logged_in_games, "anonymous_games": self.anonymous_games,
            "effective_weight": round(self.effective_weight, 4), "valid_perf_games": self.valid_perf_games,
            "rd": round(self.rd, 4), "is_rated": self.is_rated, "seed_anchor_rating": self.seed_anchor_rating,
        }


@dataclass(frozen=True)
class RatingLabReport:
    """Complete temporal backtest, separation JSD, and Wave 4 readiness gate report."""

    total_matches: int
    train_matches: int
    test_matches: int
    test_matches_evaluated: int
    total_players: int
    rated_players_count: int
    logged_in_matches: int
    anonymous_matches: int
    afk_or_poisoned_rows: int
    carried_outlier_rows: int
    item_coverage_rate: float
    model_brier: float
    baseline_brier: float
    model_log_loss: float
    baseline_log_loss: float
    roc_auc: float
    test_accuracy: float
    calibration_ece: float
    rating_quantiles: dict[str, float]
    high_band_qualified_matches: int
    high_band_qualified_heroes: int
    build_separation_jsd: float
    wave4_readiness_gate: dict[str, Any]
    test_predictions: tuple[float, ...] = ()
    test_outcomes: tuple[int, ...] = ()
    tier_summary: dict[str, Any] = field(default_factory=dict)
    spearman_with_prior: float = 0.0

    def to_dict(self, *, include_raw_predictions: bool = False) -> dict[str, Any]:
        keys = (
            "total_matches", "train_matches", "test_matches", "test_matches_evaluated",
            "total_players", "rated_players_count", "logged_in_matches", "anonymous_matches",
            "afk_or_poisoned_rows", "carried_outlier_rows", "item_coverage_rate",
            "model_brier", "baseline_brier", "model_log_loss", "baseline_log_loss",
            "roc_auc", "test_accuracy", "calibration_ece", "high_band_qualified_matches",
            "high_band_qualified_heroes", "build_separation_jsd", "spearman_with_prior",
        )
        payload: dict[str, Any] = {k: getattr(self, k) for k in keys}
        payload["rating_quantiles"] = dict(self.rating_quantiles)
        payload["wave4_readiness_gate"] = dict(self.wave4_readiness_gate)
        payload["tier_summary"] = dict(self.tier_summary)
        if include_raw_predictions:
            payload["test_predictions"] = list(self.test_predictions)
            payload["test_outcomes"] = list(self.test_outcomes)
        return payload


def compute_player_contribution(
    participant: WarehouseParticipantSample, team_kills: int, team_damage: int, duration_s: int,
) -> PlayerContributionMetrics:
    """Compute per-match combat share, AFK/poisoned detection, carried-outlier flag, and perf z-score."""
    k, a = max(0, int(participant.kills)), max(0, int(participant.assists))
    dmg, gold = max(0, int(participant.damage_to_champions)), max(0, int(participant.gold_earned))
    won = 1 if int(participant.won) == 1 else 0
    tk, td, dur_s = max(1, int(team_kills)), max(1, int(team_damage)), max(0, int(duration_s))

    kp, dmg_share, gold_eff = (k + a) / tk, dmg / td, dmg / max(1, gold)
    dpm = dmg / max(1.0, dur_s / 60.0)
    is_afk = (dmg == 0) or (dur_s >= 480 and dmg < 1500 and (k + a) <= 1) or (len(participant.final_items) == 0)
    is_carried = is_afk or (won == 1 and kp < 0.35 and dmg_share < 0.12 and a < 0.50 * tk)
    perf_z = _clamp(0.45 * (kp - 0.55) / 0.20 + 0.40 * (dmg_share - 0.20) / 0.08 + 0.15 * (gold_eff - 1.50) / 0.60, -2.0, 2.0)
    return PlayerContributionMetrics(kp=kp, dmg_share=dmg_share, gold_eff=gold_eff, dpm=dpm, perf_zscore=perf_z, is_afk_or_poisoned=is_afk, is_carried_outlier=is_carried)


def estimate_prior_rating_5000(
    aram_wr: float, aram_games: int, rank_prior: int, hidden_history: bool, cfg: RatingLabConfig,
) -> tuple[float, float]:
    """Estimate objective 5000-scale pre-game prior (rating, confidence) with zero login inflation."""
    center = float(cfg.scale_center)
    eff_games = 0 if hidden_history else max(0, int(aram_games))
    clean_wr = _clamp(float(aram_wr), 0.0, 1.0)
    clean_rank = max(0, int(rank_prior))

    wr_shrink = (eff_games * clean_wr + 10.0 * 0.5) / (eff_games + 10.0) if eff_games > 0 else 0.5
    wr_prior = center + (wr_shrink - 0.5) * 3200.0
    rank_mapped = center + (clean_rank - 2200.0) * 0.85 if clean_rank > 0 else center

    if eff_games > 0 and clean_rank > 0:
        prior_r = 0.65 * wr_prior + 0.35 * rank_mapped
    elif eff_games > 0:
        prior_r = wr_prior
    elif clean_rank > 0:
        prior_r = center + 0.5 * (rank_mapped - center)
    else:
        prior_r = center

    prior_conf = min(1.0, eff_games / 15.0) if eff_games > 0 else (0.25 if clean_rank > 0 else 0.0)
    return _clamp(prior_r, cfg.scale_min, cfg.scale_max), prior_conf


def _is_valid_match(match: WarehouseMatchSample) -> bool:
    if not match.match_key or len(match.match_key) > 128 or match.queue_id not in MAYHEM_VALID_QUEUE_IDS:
        return False
    if match.duration_s < MIN_VALID_DURATION_S or match.duration_s > MAX_VALID_DURATION_S or len(match.participants) != 10:
        return False
    seen: set[str] = set()
    t100, t200 = [], []
    for p in match.participants:
        if not p.puuid_hash or not p.hero_id or p.puuid_hash in seen or p.won not in (0, 1) or p.team_id not in (100, 200):
            return False
        seen.add(p.puuid_hash)
        (t100 if p.team_id == 100 else t200).append(p)
    if len(t100) != 5 or len(t200) != 5:
        return False
    w100, w200 = {p.won for p in t100}, {p.won for p in t200}
    return len(w100) == 1 and len(w200) == 1 and next(iter(w100)) != next(iter(w200))


def _compute_match_contributions(match: WarehouseMatchSample) -> dict[str, PlayerContributionMetrics]:
    out: dict[str, PlayerContributionMetrics] = {}
    for tid in (100, 200):
        team_players = [p for p in match.participants if p.team_id == tid]
        tk, td = sum(p.kills for p in team_players), sum(p.damage_to_champions for p in team_players)
        for p in team_players:
            out[p.puuid_hash] = compute_player_contribution(p, tk, td, match.duration_s)
    return out


def _index_lobby_priors(lobby_prior: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    raw_list = lobby_prior.get("per_player_priors") if isinstance(lobby_prior, Mapping) else None
    if not isinstance(raw_list, (list, tuple)):
        return {}
    return {str(e.get("puuid_hash") or "").strip().lower(): e for e in raw_list if isinstance(e, Mapping) and str(e.get("puuid_hash") or "").strip()}


def _resolve_participant_prior(
    participant: WarehouseParticipantSample, lobby_map: Mapping[str, Mapping[str, Any]], cfg: RatingLabConfig,
) -> tuple[float, float]:
    lp = lobby_map.get(participant.puuid_hash, {})
    aram_wr = participant.aram_wr if (participant.aram_games > 0 or participant.aram_wr > 0.0) else _safe_float(lp.get("aram_wr"), 0.0)
    aram_games = participant.aram_games if participant.aram_games > 0 else _safe_int(lp.get("aram_games"), 0)
    rank_prior = participant.rank_prior if participant.rank_prior > 0 else _safe_int(lp.get("rank_prior"), 0)
    hidden = bool(participant.hidden_history or lp.get("hidden_history", False))
    return estimate_prior_rating_5000(aram_wr, aram_games, rank_prior, hidden, cfg)


def _optimize_bt_map(
    valid_matches: Sequence[tuple[tuple[int, ...], tuple[int, ...], float, float]],
    prior_means: Sequence[float],
    prior_prec: Sequence[float],
    cfg: RatingLabConfig,
) -> list[float]:
    n_players = len(prior_means)
    theta = list(prior_means)
    if not valid_matches:
        return theta

    c = cfg.glicko_scale_c
    inv_c, inv_5c, hess_coeff = 1.0 / c, 1.0 / (5.0 * c), 1.0 / (25.0 * c * c)

    def _log_posterior(vec: Sequence[float]) -> float:
        val = 0.0
        for t100, t200, y, w_m in valid_matches:
            diff = ((sum(vec[i] for i in t100) - sum(vec[j] for j in t200)) * 0.2) * inv_c
            log_1p = (diff + math.log1p(math.exp(-min(50.0, diff)))) if diff >= 0.0 else math.log1p(math.exp(max(-50.0, diff)))
            val += w_m * (y * diff - log_1p)
        return val - 0.5 * sum(prior_prec[i] * ((vec[i] - prior_means[i]) ** 2) for i in range(n_players))

    curr_lp = _log_posterior(theta)
    prev_grad: list[float] | None = None
    prev_z: list[float] | None = None
    prev_dir: list[float] | None = None

    for _it in range(cfg.batch_max_iters):
        grad = [-prior_prec[i] * (theta[i] - prior_means[i]) for i in range(n_players)]
        hess_diag = list(prior_prec)
        for t100, t200, y, w_m in valid_matches:
            p = _sigmoid(((sum(theta[i] for i in t100) - sum(theta[j] for j in t200)) * 0.2) * inv_c)
            r, w_h = w_m * (y - p) * inv_5c, w_m * max(1e-6, p * (1.0 - p)) * hess_coeff
            for i in t100:
                grad[i] += r
                hess_diag[i] += w_h
            for j in t200:
                grad[j] -= r
                hess_diag[j] += w_h

        z = [grad[i] / max(1e-12, hess_diag[i]) for i in range(n_players)]
        direction = list(z)
        if prev_grad is not None and prev_z is not None and prev_dir is not None:
            den = sum(g * pz for g, pz in zip(prev_grad, prev_z))
            if den > 1e-18:
                beta = max(0.0, min(2.0, sum(g * (zi - pzi) for g, zi, pzi in zip(grad, z, prev_z)) / den))
                cand_dir = [z[i] + beta * prev_dir[i] for i in range(n_players)]
                if sum(g * d for g, d in zip(grad, cand_dir)) > 0.0:
                    direction = cand_dir

        match_diff0 = [((sum(theta[i] for i in t100) - sum(theta[j] for j in t200)) * 0.2) * inv_c for t100, t200, _, _ in valid_matches]
        match_dd = [((sum(direction[i] for i in t100) - sum(direction[j] for j in t200)) * 0.2) * inv_c for t100, t200, _, _ in valid_matches]
        prior_d2 = sum(prior_prec[i] * direction[i] * direction[i] for i in range(n_players))
        prior_d0 = sum(prior_prec[i] * (theta[i] - prior_means[i]) * direction[i] for i in range(n_players))

        alpha = 0.0
        for _ls in range(4):
            d1, d2 = -(prior_d0 + alpha * prior_d2), prior_d2
            for idx_m, (_, _, y, w_m) in enumerate(valid_matches):
                dm = match_dd[idx_m]
                p = _sigmoid(match_diff0[idx_m] + alpha * dm)
                d1 += w_m * (y - p) * dm
                d2 += w_m * p * (1.0 - p) * dm * dm
            if d2 <= 1e-18:
                break
            step_a = d1 / d2
            alpha = max(0.0, min(4.0, alpha + step_a))
            if abs(step_a) < 1e-4:
                break

        best_theta, best_lp, chosen_scale = theta, curr_lp, 0.0
        for scales, d_vec in (((alpha, alpha * 0.5, alpha * 0.2, 0.05), direction), ((0.5, 0.2, 0.05, 0.01), z)):
            for scale in scales:
                if scale <= 0.0:
                    continue
                cand = [_clamp(theta[i] + scale * d_vec[i], cfg.scale_min, cfg.scale_max) for i in range(n_players)]
                cand_lp = _log_posterior(cand)
                if cand_lp >= curr_lp - 1e-12:
                    best_theta, best_lp, chosen_scale, direction = cand, cand_lp, scale, d_vec
                    break
            if chosen_scale > 0.0:
                break

        max_step = max(abs(best_theta[i] - theta[i]) for i in range(n_players)) if chosen_scale > 0.0 else 0.0
        prev_grad, prev_z, prev_dir, theta, curr_lp = grad, z, direction, best_theta, best_lp
        if max_step <= cfg.batch_tol:
            break
    return theta


def calibrate_5000_ratings(
    matches: Sequence[WarehouseMatchSample],
    *,
    seed_anchors: Mapping[str, float] | None = None,
    config: RatingLabConfig | None = None,
) -> dict[str, CalibratedPlayerRating]:
    """Calibrate 5000-scale player ratings via weighted 5v5 Bradley-Terry MAP + team-demeaned perf residual."""
    cfg = config or RatingLabConfig()
    anchors = {str(k).strip().lower(): _clamp(float(v), cfg.scale_min, cfg.scale_max) for k, v in (seed_anchors or {}).items() if str(k).strip()}

    pid_to_idx: dict[str, int] = {}
    idx_to_pid: list[str] = []
    games_count, wins_count, logged_games, anon_games, valid_perf_games = [], [], [], [], []
    eff_weight_sum, perf_z_sum, best_prior_obs = [], [], []

    def _intern(pid: str) -> int:
        idx = pid_to_idx.get(pid)
        if idx is None:
            idx = len(idx_to_pid)
            pid_to_idx[pid] = idx
            idx_to_pid.append(pid)
            for lst in (games_count, wins_count, logged_games, anon_games, valid_perf_games):
                lst.append(0)
            eff_weight_sum.append(0.0)
            perf_z_sum.append(0.0)
            best_prior_obs.append((-1.0, -1, cfg.scale_center))
        return idx

    valid_matches: list[tuple[tuple[int, ...], tuple[int, ...], float, float]] = []
    seen_keys: set[str] = set()
    for m in matches:
        if not _is_valid_match(m) or m.match_key in seen_keys:
            continue
        seen_keys.add(m.match_key)
        w_m = cfg.logged_in_weight if m.auth_tier == "logged_in" else cfg.anonymous_weight
        t100_p = [p for p in m.participants if p.team_id == 100]
        t200_p = [p for p in m.participants if p.team_id == 200]
        valid_matches.append((tuple(_intern(p.puuid_hash) for p in t100_p), tuple(_intern(p.puuid_hash) for p in t200_p), 1.0 if t100_p[0].won == 1 else 0.0, w_m))
        lobby_map, contribs = _index_lobby_priors(m.lobby_prior), _compute_match_contributions(m)

        for p in m.participants:
            i = pid_to_idx[p.puuid_hash]
            games_count[i] += 1
            wins_count[i] += p.won
            logged_games[i] += int(m.auth_tier == "logged_in")
            anon_games[i] += int(m.auth_tier != "logged_in")
            eff_weight_sum[i] += w_m
            pr_r, pr_conf = _resolve_participant_prior(p, lobby_map, cfg)
            cur_conf, cur_ts, _ = best_prior_obs[i]
            if (pr_conf > cur_conf) or (pr_conf == cur_conf and m.played_at_ms >= cur_ts):
                best_prior_obs[i] = (pr_conf, m.played_at_ms, pr_r)

        for team_players in (t100_p, t200_p):
            active = [p for p in team_players if not contribs[p.puuid_hash].is_afk_or_poisoned]
            if len(active) >= 2:
                team_mean_z = sum(contribs[p.puuid_hash].perf_zscore for p in active) / len(active)
                for p in active:
                    i = pid_to_idx[p.puuid_hash]
                    valid_perf_games[i] += 1
                    perf_z_sum[i] += contribs[p.puuid_hash].perf_zscore - team_mean_z

    for seed_pid in anchors:
        _intern(seed_pid)
    if not idx_to_pid:
        return {}

    prior_means, prior_confs, prior_prec = [], [], []
    for i, pid in enumerate(idx_to_pid):
        obs_conf, _, obs_r = best_prior_obs[i]
        eff_conf, eff_prior = max(0.0, obs_conf), (obs_r if obs_conf >= 0.0 else cfg.scale_center)
        if pid in anchors:
            prior_means.append(anchors[pid])
            prior_confs.append(max(eff_conf, 1.0))
            prior_prec.append(1.0 / (cfg.batch_anchor_sigma ** 2))
        else:
            prior_means.append(eff_prior)
            prior_confs.append(eff_conf)
            prior_prec.append((1.0 / (cfg.batch_prior_sigma ** 2)) * (1.0 + cfg.prior_weight * eff_conf))

    theta = _optimize_bt_map(valid_matches, prior_means, prior_prec, cfg)
    eff_info, inv_c = [0.0] * len(idx_to_pid), 1.0 / cfg.glicko_scale_c
    for t100, t200, _, w_m in valid_matches:
        p = _sigmoid(((sum(theta[i] for i in t100) - sum(theta[j] for j in t200)) * 0.2) * inv_c)
        for idx in (*t100, *t200):
            eff_info[idx] += w_m * 4.0 * p * (1.0 - p)

    out: dict[str, CalibratedPlayerRating] = {}
    for i, pid in enumerate(idx_to_pid):
        bt_r = _clamp(theta[i], cfg.scale_min, cfg.scale_max)
        v_games = valid_perf_games[i]
        mean_z = (perf_z_sum[i] / v_games) if v_games > 0 else 0.0
        perf_res = _clamp(mean_z * 60.0 * min(1.0, v_games / 5.0), -cfg.perf_residual_cap, cfg.perf_residual_cap)
        out[pid] = CalibratedPlayerRating(
            puuid_hash=pid, rating=_clamp(bt_r + perf_res, cfg.scale_min, cfg.scale_max), bt_rating=bt_r,
            prior_rating=prior_means[i], prior_confidence=prior_confs[i], perf_residual=perf_res, mean_perf_z=mean_z,
            games_count=games_count[i], wins_count=wins_count[i], logged_in_games=logged_games[i],
            anonymous_games=anon_games[i], effective_weight=eff_weight_sum[i], valid_perf_games=v_games,
            rd=_clamp(cfg.init_rd / math.sqrt(1.0 + eff_info[i] / 6.0), cfg.min_rd, cfg.max_rd),
            is_rated=games_count[i] >= cfg.min_rated_games, seed_anchor_rating=anchors.get(pid),
        )
    return out


def _player_has_confidence(r: CalibratedPlayerRating | None, cfg: RatingLabConfig) -> bool:
    return r is not None and ((r.games_count >= cfg.min_rated_games) or (r.games_count >= 1 and r.prior_confidence >= 0.8))


def select_qualified_high_band_samples(
    matches: Sequence[WarehouseMatchSample], ratings: Mapping[str, CalibratedPlayerRating], config: RatingLabConfig | None = None,
) -> tuple[list[WarehouseMatchSample], dict[str, list[tuple[str, int]]]]:
    """Select strict >=3600 high-band logged-in matches and non-outlier hero final item counts."""
    cfg = config or RatingLabConfig()
    qualified: list[WarehouseMatchSample] = []
    hero_item_counters: dict[str, Counter[str]] = defaultdict(Counter)

    for m in matches:
        if not _is_valid_match(m) or (m.auth_tier != "logged_in" and not cfg.allow_anonymous_high):
            continue
        contribs = _compute_match_contributions(m)
        if sum(1 for c in contribs.values() if c.is_afk_or_poisoned) >= 2:
            continue
        player_ratings = [ratings.get(p.puuid_hash) for p in m.participants]
        match_avg = sum((r.rating if r is not None else cfg.scale_center) for r in player_ratings) / len(m.participants)
        if match_avg < cfg.high_band_min_rating:
            continue
        if sum(1 for r in player_ratings if _player_has_confidence(r, cfg)) < cfg.high_band_min_rated_players:
            continue
        qualified.append(m)
        for p in m.participants:
            if not contribs[p.puuid_hash].is_carried_outlier:
                for item_id in dict.fromkeys(p.final_items):
                    hero_item_counters[p.hero_id][item_id] += 1

    ranked_items = {hid: sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0])) for hid, cnt in sorted(hero_item_counters.items())}
    return qualified, ranked_items


def _normalize_item_count_map(raw_counts: Mapping[str, int] | Sequence[tuple[str, int]]) -> dict[str, int]:
    pairs = raw_counts.items() if isinstance(raw_counts, Mapping) else raw_counts
    return {str(k): int(v) for k, v in pairs if int(v) > 0}


def compute_build_jsd(
    high_item_counts: Mapping[str, Mapping[str, int] | Sequence[tuple[str, int]]],
    all_item_counts: Mapping[str, Mapping[str, int] | Sequence[tuple[str, int]]],
    *,
    min_hero_picks: int = 5,
) -> float:
    """Compute mean symmetric base-2 Jensen-Shannon divergence across shared heroes meeting min_hero_picks."""
    hero_jsds: list[float] = []
    for hero_id in sorted(set(high_item_counts.keys()) & set(all_item_counts.keys())):
        c_high, c_all = _normalize_item_count_map(high_item_counts[hero_id]), _normalize_item_count_map(all_item_counts[hero_id])
        total_high, total_all = sum(c_high.values()), sum(c_all.values())
        if total_high < min_hero_picks or total_all < min_hero_picks:
            continue
        kl_p = kl_q = 0.0
        for item_id in set(c_high.keys()) | set(c_all.keys()):
            p, q = c_high.get(item_id, 0) / total_high, c_all.get(item_id, 0) / total_all
            m = 0.5 * (p + q)
            if p > 0.0:
                kl_p += p * math.log2(p / m)
            if q > 0.0:
                kl_q += q * math.log2(q / m)
        hero_jsds.append(_clamp(0.5 * (kl_p + kl_q), 0.0, 1.0))
    return (sum(hero_jsds) / len(hero_jsds)) if hero_jsds else 0.0


def _average_ranks(values: Sequence[float]) -> list[float]:
    indexed = sorted(enumerate(values), key=lambda kv: kv[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def compute_roc_auc(y_true: Sequence[int], y_score: Sequence[float]) -> float:
    """Compute exact rank-based ROC-AUC in pure Python."""
    if len(y_true) != len(y_score) or not y_true:
        return 0.5
    n_pos = sum(1 for y in y_true if y == 1)
    n_neg = len(y_true) - n_pos
    if n_pos == 0 or n_neg == 0:
        return 0.5
    sum_pos = sum(r for r, y in zip(_average_ranks(y_score), y_true) if y == 1)
    return _clamp((sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg), 0.0, 1.0)


def compute_calibration_ece(y_true: Sequence[int], y_prob: Sequence[float], *, num_bins: int = 10) -> float:
    """Compute equal-width Expected Calibration Error over [0, 1]."""
    if len(y_true) != len(y_prob) or not y_true:
        return 0.0
    n = len(y_true)
    counts, sum_y, sum_p = [0] * num_bins, [0.0] * num_bins, [0.0] * num_bins
    for y, p in zip(y_true, y_prob):
        pc = _clamp(p, 0.0, 1.0)
        idx = min(num_bins - 1, max(0, int(pc * num_bins)))
        counts[idx] += 1
        sum_y[idx] += float(y)
        sum_p[idx] += pc
    return sum((c / n) * abs((sum_y[i] / c) - (sum_p[i] / c)) for i, c in enumerate(counts) if c > 0)


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = _clamp(q, 0.0, 1.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    return float(sorted_vals[lo] * (1.0 - (pos - lo)) + sorted_vals[hi] * (pos - lo))


def _predict_match_prob(
    match: WarehouseMatchSample, ratings: Mapping[str, CalibratedPlayerRating], anchors: Mapping[str, float], cfg: RatingLabConfig,
) -> float:
    c, lobby_map = cfg.glicko_scale_c, _index_lobby_priors(match.lobby_prior)

    def _rp(p: WarehouseParticipantSample) -> tuple[float, float]:
        if p.puuid_hash in ratings:
            st = ratings[p.puuid_hash]
            return st.rating, st.rd / c
        if p.puuid_hash in anchors:
            return anchors[p.puuid_hash], 125.0 / c
        pr_r, pr_conf = _resolve_participant_prior(p, lobby_map, cfg)
        return pr_r, (cfg.init_rd * (1.0 - 0.25 * pr_conf)) / c

    t100_rp = [_rp(p) for p in match.participants if p.team_id == 100]
    t200_rp = [_rp(p) for p in match.participants if p.team_id == 200]
    avg100, avg200 = sum(r for r, _ in t100_rp) / 5.0, sum(r for r, _ in t200_rp) / 5.0
    mean_phi_sq = (sum(phi * phi for _, phi in t100_rp) + sum(phi * phi for _, phi in t200_rp)) / 10.0
    return _sigmoid(_glicko_g(math.sqrt(max(0.0, mean_phi_sq))) * (avg100 - avg200) / c)


def _build_wave4_gate(
    *, total_matches: int, rated_count: int, eval_n: int, roc_auc: float, model_brier: float,
    baseline_brier: float, high_matches_count: int, item_coverage_rate: float, cfg: RatingLabConfig,
) -> dict[str, Any]:
    checks: dict[str, dict[str, Any]] = {
        "total_matches": {"passed": total_matches >= cfg.gate_min_matches, "actual": total_matches, "threshold": cfg.gate_min_matches},
        "rated_players": {"passed": rated_count >= cfg.gate_min_rated_players, "actual": rated_count, "threshold": cfg.gate_min_rated_players},
        "roc_auc": {"passed": eval_n > 0 and roc_auc >= cfg.gate_min_auc, "actual": round(roc_auc, 6), "threshold": cfg.gate_min_auc},
        "model_brier": {"passed": eval_n > 0 and model_brier <= cfg.gate_max_brier and model_brier < baseline_brier, "actual": round(model_brier, 6), "threshold": cfg.gate_max_brier},
        "high_band_qualified_matches": {"passed": high_matches_count >= cfg.gate_min_high_matches, "actual": high_matches_count, "threshold": cfg.gate_min_high_matches},
        "item_coverage_rate": {"passed": item_coverage_rate >= cfg.gate_min_item_coverage, "actual": round(item_coverage_rate, 6), "threshold": cfg.gate_min_item_coverage},
    }
    reasons: list[str] = []
    msg_map = {
        "total_matches": f"total_matches_below_threshold: {total_matches} < {cfg.gate_min_matches}",
        "rated_players": f"rated_players_below_threshold: {rated_count} < {cfg.gate_min_rated_players}",
        "roc_auc": f"roc_auc_below_threshold: {roc_auc:.4f} < {cfg.gate_min_auc:.4f}",
        "model_brier": f"model_brier_not_ready: {model_brier:.4f} (threshold <= {cfg.gate_max_brier:.4f}, baseline {baseline_brier:.4f})",
        "high_band_qualified_matches": f"high_band_matches_below_threshold: {high_matches_count} < {cfg.gate_min_high_matches} (min_rating={cfg.high_band_min_rating:.0f})",
        "item_coverage_rate": f"item_coverage_below_threshold: {item_coverage_rate:.4f} < {cfg.gate_min_item_coverage:.4f}",
    }
    for key, msg in msg_map.items():
        if not checks[key]["passed"]:
            reasons.append(msg)
    return {"passed": len(reasons) == 0, "checks": checks, "blocking_reasons": reasons}


def evaluate_rating_lab_backtest(
    matches: Sequence[WarehouseMatchSample], *, seed_anchors: Mapping[str, float] | None = None, config: RatingLabConfig | None = None,
) -> RatingLabReport:
    """Run chronological 80%/20% backtest, separation JSD, and Wave 4 readiness gate checks."""
    cfg = config or RatingLabConfig()
    anchors = {str(k).strip().lower(): _clamp(float(v), cfg.scale_min, cfg.scale_max) for k, v in (seed_anchors or {}).items() if str(k).strip()}

    sorted_matches = sorted({m.match_key: m for m in matches if _is_valid_match(m)}.values(), key=lambda m: (m.played_at_ms, m.ingested_at, m.match_key))
    total_matches = len(sorted_matches)
    logged_in_matches = sum(1 for m in sorted_matches if m.auth_tier == "logged_in")

    afk_rows = outlier_rows = nonempty_item_rows = total_participant_rows = 0
    all_item_counters: dict[str, Counter[str]] = defaultdict(Counter)
    for m in sorted_matches:
        contribs = _compute_match_contributions(m)
        for p in m.participants:
            total_participant_rows += 1
            nonempty_item_rows += int(bool(p.final_items))
            c_m = contribs[p.puuid_hash]
            afk_rows += int(c_m.is_afk_or_poisoned)
            if c_m.is_carried_outlier:
                outlier_rows += 1
            else:
                for item_id in dict.fromkeys(p.final_items):
                    all_item_counters[p.hero_id][item_id] += 1

    item_coverage_rate = (nonempty_item_rows / total_participant_rows) if total_participant_rows > 0 else 0.0
    split_idx = max(1, min(total_matches - 1, int(total_matches * 0.8))) if total_matches >= 2 else total_matches
    train_slice, test_slice = sorted_matches[:split_idx], sorted_matches[split_idx:]
    train_ratings = calibrate_5000_ratings(train_slice, seed_anchors=anchors, config=cfg) if train_slice else {}
    full_ratings = calibrate_5000_ratings(sorted_matches, seed_anchors=anchors, config=cfg) if sorted_matches else {}

    preds = [_predict_match_prob(m, train_ratings, anchors, cfg) for m in test_slice]
    outcomes = [1 if m.winning_team_id == 100 else 0 for m in test_slice]
    eval_n = len(outcomes)
    if eval_n > 0:
        model_brier = sum((p - y) ** 2 for p, y in zip(preds, outcomes)) / eval_n
        baseline_brier = sum((0.5 - y) ** 2 for y in outcomes) / eval_n
        model_log_loss = sum(-(y * math.log(max(1e-6, min(1.0 - 1e-6, p))) + (1 - y) * math.log(max(1e-6, min(1.0 - 1e-6, 1.0 - p)))) for p, y in zip(preds, outcomes)) / eval_n
        baseline_log_loss = math.log(2.0)
        roc_auc = compute_roc_auc(outcomes, preds)
        test_accuracy = sum(1 for p, y in zip(preds, outcomes) if (p >= 0.5 and y == 1) or (p < 0.5 and y == 0)) / eval_n
        calibration_ece = compute_calibration_ece(outcomes, preds, num_bins=10)
    else:
        model_brier, baseline_brier, model_log_loss, baseline_log_loss, roc_auc, test_accuracy, calibration_ece = (
            0.25, 0.25, math.log(2.0), math.log(2.0), 0.5, 0.0, 0.0,
        )

    rated_list = [r for r in full_ratings.values() if r.is_rated]
    pool_q = sorted(r.rating for r in (rated_list if rated_list else full_ratings.values()))
    rating_quantiles = (
        {"min": round(pool_q[0], 2), "p10": round(_quantile(pool_q, 0.10), 2), "p25": round(_quantile(pool_q, 0.25), 2),
         "p50": round(_quantile(pool_q, 0.50), 2), "p75": round(_quantile(pool_q, 0.75), 2), "p90": round(_quantile(pool_q, 0.90), 2),
         "p95": round(_quantile(pool_q, 0.95), 2), "p99": round(_quantile(pool_q, 0.99), 2), "max": round(pool_q[-1], 2),
         "mean": round(sum(pool_q) / len(pool_q), 2)}
        if pool_q else {}
    )

    qualified_high, high_item_counts = select_qualified_high_band_samples(sorted_matches, full_ratings, cfg)
    build_jsd = compute_build_jsd(high_item_counts, all_item_counters, min_hero_picks=cfg.min_hero_picks)

    below_2500 = [r.rating for r in full_ratings.values() if r.rating < 2500.0]
    mid_band = [r.rating for r in full_ratings.values() if 2500.0 <= r.rating < cfg.high_band_min_rating]
    high_band = [r.rating for r in full_ratings.values() if r.rating >= cfg.high_band_min_rating]
    tier_summary = {
        "players_below_2500": len(below_2500), "players_2500_to_3599": len(mid_band), "players_3600_plus": len(high_band),
        "mean_rating_below_2500": round(sum(below_2500) / len(below_2500), 2) if below_2500 else 0.0,
        "mean_rating_mid": round(sum(mid_band) / len(mid_band), 2) if mid_band else 0.0,
        "mean_rating_high_3600_plus": round(sum(high_band) / len(high_band), 2) if high_band else 0.0,
        "max_rating": round(max((r.rating for r in full_ratings.values()), default=0.0), 2),
    }

    prior_paired = [(r.prior_rating, r.rating) for r in full_ratings.values() if r.prior_confidence > 0.0]
    spearman_prior = spearman_correlation([x for x, _ in prior_paired], [y for _, y in prior_paired]) if len(prior_paired) >= 2 else 0.0
    wave4_gate = _build_wave4_gate(
        total_matches=total_matches, rated_count=len(rated_list), eval_n=eval_n, roc_auc=roc_auc,
        model_brier=model_brier, baseline_brier=baseline_brier, high_matches_count=len(qualified_high),
        item_coverage_rate=item_coverage_rate, cfg=cfg,
    )

    return RatingLabReport(
        total_matches=total_matches, train_matches=len(train_slice), test_matches=len(test_slice),
        test_matches_evaluated=eval_n, total_players=len(full_ratings), rated_players_count=len(rated_list),
        logged_in_matches=logged_in_matches, anonymous_matches=total_matches - logged_in_matches,
        afk_or_poisoned_rows=afk_rows, carried_outlier_rows=outlier_rows, item_coverage_rate=item_coverage_rate,
        model_brier=model_brier, baseline_brier=baseline_brier, model_log_loss=model_log_loss,
        baseline_log_loss=baseline_log_loss, roc_auc=roc_auc, test_accuracy=test_accuracy,
        calibration_ece=calibration_ece, rating_quantiles=rating_quantiles,
        high_band_qualified_matches=len(qualified_high), high_band_qualified_heroes=len(high_item_counts),
        build_separation_jsd=build_jsd, wave4_readiness_gate=wave4_gate,
        test_predictions=tuple(preds), test_outcomes=tuple(outcomes), tier_summary=tier_summary,
        spearman_with_prior=round(spearman_prior, 4),
    )


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table_name});").fetchall()}


def load_warehouse_matches(db_path: Path | str, *, dataset_patch: str = "", dataset_mode: str = "") -> list[WarehouseMatchSample]:
    """Load zero-PII matches from local flywheel_warehouse.db or server hex_server.db (read-only)."""
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"WAREHOUSE_DB_NOT_FOUND: {path}")

    clean_patch = str(dataset_patch or "").strip()
    clean_mode_filter = str(dataset_mode or "").strip().lower()
    if clean_mode_filter and clean_mode_filter not in ("normal", "first-prismatic"):
        clean_mode_filter = "normal"

    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {str(r["name"]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table';").fetchall()}
        if "warehouse_matches" in tables and "warehouse_ledger" in tables:
            match_table, ledger_table = "warehouse_matches", "warehouse_ledger"
        elif "hex_elo_matches" in tables and "hex_elo_match_ledger" in tables:
            match_table, ledger_table = "hex_elo_matches", "hex_elo_match_ledger"
        else:
            raise RuntimeError("WAREHOUSE_SCHEMA_INVALID: expected warehouse_matches/warehouse_ledger or hex_elo_matches/hex_elo_match_ledger")

        m_cols, l_cols = _table_columns(conn, match_table), _table_columns(conn, ledger_table)
        sel_m = [c for c in ("match_key", "queue_id", "dataset_patch", "dataset_mode", "auth_tier", "reporter_user_id", "lobby_prior_json", "duration_s", "played_at_ms", "winning_team_id", "ingested_at") if c in m_cols]
        order_parts = [c for c in ("played_at_ms", "ingested_at", "match_key") if c in m_cols]
        order_sql = f" ORDER BY {', '.join(f'{c} ASC' for c in order_parts)}" if order_parts else ""
        where_sql = " WHERE dataset_patch = ?" if (clean_patch and "dataset_patch" in m_cols) else ""
        raw_matches = conn.execute(f"SELECT {', '.join(sel_m)} FROM {match_table}{where_sql}{order_sql};", [clean_patch] if where_sql else []).fetchall()

        sel_l = [c for c in ("match_key", "puuid_hash", "team_id", "hero_id", "won", "slot1_item", "slot2_item", "slot3_item", "final_items_json", "kills", "deaths", "assists", "damage_to_champions", "gold_earned", "selected_augments_json") if c in l_cols]
        raw_ledger = conn.execute(f"SELECT {', '.join(sel_l)} FROM {ledger_table} ORDER BY match_key ASC, team_id ASC, puuid_hash ASC;").fetchall()
    finally:
        conn.close()

    ledger_by_match: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in raw_ledger:
        d = dict(row)
        mk = str(d.get("match_key") or "").strip()
        if mk:
            ledger_by_match[mk].append(d)

    samples: list[WarehouseMatchSample] = []
    for m_row in raw_matches:
        md = dict(m_row)
        mk, patch_val = str(md.get("match_key") or "").strip(), str(md.get("dataset_patch") or "").strip()
        if clean_patch and patch_val != clean_patch:
            continue
        mode_norm = "first-prismatic" if str(md.get("dataset_mode") or "").strip().lower() == "first-prismatic" else "normal"
        if clean_mode_filter and mode_norm != clean_mode_filter:
            continue

        rep_uid = _safe_int(md.get("reporter_user_id"), -1) if md.get("reporter_user_id") is not None else None
        prior_dict = _parse_json_value(md.get("lobby_prior_json"), dict)
        prior_map = _index_lobby_priors(prior_dict)
        participants = []
        for lr in ledger_by_match.get(mk, ()):
            pid = str(lr.get("puuid_hash") or "").strip().lower()
            lp = prior_map.get(pid, {})
            slots = tuple(str(lr.get(col) or "").strip() for col in ("slot1_item", "slot2_item", "slot3_item") if str(lr.get(col) or "").strip())
            participants.append(
                WarehouseParticipantSample(
                    puuid_hash=pid, team_id=_safe_int(lr.get("team_id"), 0), hero_id=str(lr.get("hero_id") or "").strip(),
                    won=1 if _safe_int(lr.get("won"), 0) == 1 else 0,
                    final_items=tuple(str(x).strip() for x in _parse_json_value(lr.get("final_items_json"), list) if str(x).strip()),
                    slot1_2_3_items=slots,
                    selected_augments=tuple(str(x).strip() for x in _parse_json_value(lr.get("selected_augments_json"), list) if str(x).strip()),
                    kills=_safe_int(lr.get("kills"), 0), deaths=_safe_int(lr.get("deaths"), 0), assists=_safe_int(lr.get("assists"), 0),
                    damage_to_champions=_safe_int(lr.get("damage_to_champions"), 0), gold_earned=_safe_int(lr.get("gold_earned"), 0),
                    rank_prior=_safe_int(lp.get("rank_prior"), 0), aram_wr=_safe_float(lp.get("aram_wr"), 0.0),
                    aram_games=_safe_int(lp.get("aram_games"), 0), prior_kda=_safe_float(lp.get("kda"), 0.0),
                    hidden_history=bool(lp.get("hidden_history", False)),
                )
            )
        samples.append(
            WarehouseMatchSample(
                match_key=mk, queue_id=_safe_int(md.get("queue_id"), 0), duration_s=_safe_int(md.get("duration_s"), 0),
                played_at_ms=_safe_int(md.get("played_at_ms"), 0), dataset_patch=patch_val, dataset_mode=mode_norm,
                auth_tier=str(md.get("auth_tier") or "anonymous"), winning_team_id=_safe_int(md.get("winning_team_id"), 0),
                participants=tuple(participants), lobby_prior=prior_dict, ingested_at=str(md.get("ingested_at") or "").strip(),
                reporter_user_id=rep_uid,
            )
        )
    return samples


def simulate_rating_lab_matches(
    *, rng_seed: int = 20261204, match_count: int = 450, include_high_tiers: bool = True, logistic_scale_d: float = DEFAULT_LOGISTIC_SCALE_D,
) -> tuple[list[WarehouseMatchSample], dict[str, float]]:
    """Generate a synthetic 5000-scale multi-tier ARAM: Mayhem dataset with priors, combat stats, and builds."""
    rng = random.Random(rng_seed)
    c = logistic_scale_d / math.log(10.0)
    tier_specs = (
        (("T1_low", 18, 1500.0, 120.0), ("T2_mid", 22, 2500.0, 150.0), ("T3_high", 20, 3680.0, 140.0), ("T4_apex", 14, 4450.0, 110.0))
        if include_high_tiers else (("T1_low", 20, 1500.0, 120.0), ("T2_mid", 24, 2500.0, 150.0))
    )
    hero_pool = ("1", "22", "51", "99", "103", "134", "222", "266", "120", "236")
    casual_builds = {"1": ("3083", "3116", "3003", "3020"), "22": ("3085", "3031", "3094", "3006"), "51": ("3094", "3087", "3031", "3006"), "99": ("3118", "3116", "3003", "3020"), "103": ("3118", "3116", "3157", "3020"), "134": ("3118", "3003", "3116", "3020"), "222": ("3085", "3087", "3031", "3006"), "266": ("3083", "3075", "3065", "3111"), "120": ("3083", "3075", "3068", "3111"), "236": ("3094", "3085", "3508", "3158")}
    high_builds = {"1": ("6655", "4645", "3089", "3135"), "22": ("6672", "3124", "3036", "3006"), "51": ("6676", "3031", "3036", "3006"), "99": ("6655", "4645", "3089", "3135"), "103": ("6655", "4645", "3089", "3135"), "134": ("6655", "4645", "3089", "3135"), "222": ("6672", "3031", "3036", "3006"), "266": ("6610", "6333", "3053", "3111"), "120": ("3161", "6333", "3053", "3111"), "236": ("3508", "3031", "3036", "3158")}

    true_skills, tier_members, seed_anchors = {}, {}, {}
    for tier_name, count, mean_r, std_r in tier_specs:
        tier_members[tier_name] = []
        for idx in range(count):
            pid = hash_puuid(f"lab-sim-{tier_name}-{idx:03d}")
            true_skills[pid] = round(_clamp(rng.gauss(mean_r, std_r), 850.0, 4900.0), 2)
            tier_members[tier_name].append(pid)

    if include_high_tiers:
        for pid in tier_members["T4_apex"][:6]:
            seed_anchors[pid] = round(true_skills[pid] + rng.uniform(-35.0, 35.0), 2)
        for pid in tier_members["T3_high"][:4]:
            seed_anchors[pid] = round(true_skills[pid] + rng.uniform(-40.0, 40.0), 2)

    all_pids = [pid for members in tier_members.values() for pid in members]
    base_ts_ms, matches = 1_764_500_000_000, []

    for m_idx in range(match_count):
        if include_high_tiers:
            roll = rng.random()
            if roll < 0.35:
                ten = rng.sample(tier_members["T3_high"] + tier_members["T4_apex"], 10)
            elif roll < 0.70:
                ten = rng.sample(rng.choice([tier_members["T1_low"] + tier_members["T2_mid"], tier_members["T2_mid"] + tier_members["T3_high"]]), 10)
            else:
                ten = rng.sample(all_pids, 10)
        else:
            ten = rng.sample(all_pids, 10)

        rng.shuffle(ten)
        t100_pids, t200_pids = ten[:5], ten[5:]
        avg100, avg200 = sum(true_skills[p] for p in t100_pids) / 5.0, sum(true_skills[p] for p in t200_pids) / 5.0
        t100_won = 1 if rng.random() < _sigmoid((avg100 - avg200) / c) else 0
        heroes = list(hero_pool)
        rng.shuffle(heroes)
        lobby_avg_true = (avg100 + avg200) * 0.5
        is_high_lobby = include_high_tiers and lobby_avg_true >= 3550.0
        auth_tier = "logged_in" if (is_high_lobby or rng.random() < 0.6) else "anonymous"

        participants, prior_entries = [], []
        for idx, pid in enumerate(t100_pids + t200_pids):
            team_id, hid, skill = (100 if idx < 5 else 200), heroes[idx], true_skills[pid]
            won = t100_won if team_id == 100 else (1 - t100_won)
            items = high_builds[hid] if (skill >= 3500.0 and rng.random() < 0.88) else casual_builds[hid]
            rel = (skill - lobby_avg_true) / 1000.0
            k = max(1, int(round(9 + 4 * won + 3 * rel + rng.gauss(0, 2))))
            d = max(1, int(round(8 - 2 * won - rel + rng.gauss(0, 2))))
            a = max(2, int(round(14 + 5 * won + 2 * rel + rng.gauss(0, 3))))
            dmg = max(5000, int(round(24000 + 5000 * won + 4500 * rel + rng.gauss(0, 3500))))
            gold = max(7000, int(round(13500 + 2000 * won + rng.gauss(0, 1200))))
            if m_idx % 37 == 0 and idx == 0 and not is_high_lobby:
                dmg = k = a = 0
            aram_games = rng.randint(8, 25)
            aram_wr = _clamp(_sigmoid((skill - 2500.0) / 900.0) + rng.gauss(0.0, 0.04), 0.25, 0.85)
            rank_prior = int(_clamp(skill * 0.8 + 400.0 + rng.gauss(0.0, 150.0), 1000, 4800))
            hidden = rng.random() < 0.08
            participants.append(WarehouseParticipantSample(
                puuid_hash=pid, team_id=team_id, hero_id=hid, won=won, final_items=items, slot1_2_3_items=items[:3],
                kills=k, deaths=d, assists=a, damage_to_champions=dmg, gold_earned=gold,
                rank_prior=rank_prior, aram_wr=round(aram_wr, 4), aram_games=aram_games, hidden_history=hidden,
            ))
            prior_entries.append({"puuid_hash": pid, "rank_prior": rank_prior, "aram_wr": round(aram_wr, 4), "aram_games": aram_games, "kda": round((k + a) / max(1, d), 2), "hidden_history": hidden})

        matches.append(WarehouseMatchSample(
            match_key=f"cn:2400:{910_000_000 + m_idx}", queue_id=2400, duration_s=rng.randint(900, 1440),
            played_at_ms=base_ts_ms + m_idx * 600_000, dataset_patch="16.23", dataset_mode="normal",
            auth_tier=auth_tier, winning_team_id=100 if t100_won == 1 else 200,
            participants=tuple(participants), lobby_prior={"scouted_count": 10, "per_player_priors": prior_entries},
        ))
    return matches, seed_anchors
