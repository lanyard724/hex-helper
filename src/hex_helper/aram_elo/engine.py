"""HexHelper exclusive ARAM: Mayhem Elo / Glicko-2 rating engine (detached from SR Ranked, uncapped apex)."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
from typing import Any, Iterable, Mapping, Sequence

from hex_helper.aram_elo.protocol import (
    FlywheelMatchRecord,
    FlywheelPlayerRecord,
    MAYHEM_VALID_QUEUE_IDS,
    hash_puuid,
    validate_flywheel_match,
)

UNRATED_DISPLAY_LABEL = "暂无评分"
DEFAULT_BASE_RATING = 2000.0
DEFAULT_LOGISTIC_SCALE_D = 600.0
DEFAULT_INIT_RD = 300.0
DEFAULT_MIN_RD = 110.0
DEFAULT_MAX_RD = 350.0
DEFAULT_INIT_VOLATILITY = 0.06
DEFAULT_SYSTEM_TAU = 0.5
DEFAULT_MIN_RATING_FLOOR = 400.0
DEFAULT_MAX_SINGLE_MATCH_DELTA = 120.0
DEFAULT_MIN_RATED_GAMES = 5
_GLICKO_CONVERGENCE_TOL = 1e-6


@dataclass(frozen=True)
class EloConfig:
    """Hyperparameters for HexHelper ARAM Elo / Glicko-2 (explicitly no 4200 upper hard cap)."""

    base_rating: float = DEFAULT_BASE_RATING
    logistic_scale_d: float = DEFAULT_LOGISTIC_SCALE_D
    init_rd: float = DEFAULT_INIT_RD
    min_rd: float = DEFAULT_MIN_RD
    max_rd: float = DEFAULT_MAX_RD
    init_volatility: float = DEFAULT_INIT_VOLATILITY
    system_tau: float = DEFAULT_SYSTEM_TAU
    min_rating_floor: float = DEFAULT_MIN_RATING_FLOOR
    max_rating_cap: float | None = None  # Explicitly uncapped so apex players naturally exceed 4200/4500+
    max_single_match_delta: float = DEFAULT_MAX_SINGLE_MATCH_DELTA
    min_rated_games: int = DEFAULT_MIN_RATED_GAMES
    # Batch cold-start MAP solver hyperparameters
    batch_prior_sigma: float = 1400.0
    batch_anchor_sigma: float = 180.0
    batch_max_iters: int = 200
    batch_tol: float = 1e-3

    @property
    def glicko_scale_c(self) -> float:
        return self.logistic_scale_d / math.log(10.0)


@dataclass
class PlayerEloState:
    """Persistent zero-PII ARAM: Mayhem rating state for one puuid_hash."""

    puuid_hash: str
    rating: float = DEFAULT_BASE_RATING
    rd: float = DEFAULT_INIT_RD
    volatility: float = DEFAULT_INIT_VOLATILITY
    games_count: int = 0
    wins_count: int = 0
    last_played_at_ms: int = 0
    seed_anchor_rating: float | None = None
    seed_source: str = ""

    @property
    def win_rate(self) -> float:
        return round(self.wins_count / self.games_count, 4) if self.games_count > 0 else 0.0

    def copy(self) -> PlayerEloState:
        return PlayerEloState(
            puuid_hash=self.puuid_hash,
            rating=float(self.rating),
            rd=float(self.rd),
            volatility=float(self.volatility),
            games_count=int(self.games_count),
            wins_count=int(self.wins_count),
            last_played_at_ms=int(self.last_played_at_ms),
            seed_anchor_rating=self.seed_anchor_rating,
            seed_source=self.seed_source,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "puuid_hash": self.puuid_hash,
            "rating": round(float(self.rating), 3),
            "rd": round(float(self.rd), 3),
            "volatility": round(float(self.volatility), 6),
            "games_count": int(self.games_count),
            "wins_count": int(self.wins_count),
            "win_rate": self.win_rate,
            "last_played_at_ms": int(self.last_played_at_ms),
            "seed_anchor_rating": self.seed_anchor_rating,
            "seed_source": self.seed_source,
        }


@dataclass(frozen=True)
class PlayerRatingView:
    """UI / LobbyScout display projection enforcing the <5 games / hidden history unrated gate."""

    puuid_hash: str
    is_rated: bool
    status: str  # "rated" | "unrated_insufficient_games" | "unrated_hidden_history"
    display_rating: int | None
    display_label: str
    games_count: int
    wins_count: int
    win_rate: float
    rd: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "puuid_hash": self.puuid_hash,
            "is_rated": self.is_rated,
            "status": self.status,
            "display_rating": self.display_rating,
            "display_label": self.display_label,
            "games_count": self.games_count,
            "wins_count": self.wins_count,
            "win_rate": self.win_rate,
            "rd": round(self.rd, 2),
        }


@dataclass(frozen=True)
class TeamLobbyAverageSummary:
    """Blue/My vs Red/Enemy lobby average HexElo summary excluding unrated/hidden players."""

    my_avg_rating: int | None
    my_rated_count: int
    my_total_count: int
    enemy_avg_rating: int | None
    enemy_rated_count: int
    enemy_total_count: int
    rating_gap: int | None
    expected_my_win_prob: float | None
    summary_text: str

    @property
    def my_unrated_count(self) -> int:
        return max(0, self.my_total_count - self.my_rated_count)

    @property
    def enemy_unrated_count(self) -> int:
        return max(0, self.enemy_total_count - self.enemy_rated_count)


@dataclass(frozen=True)
class PlayerMatchDelta:
    """Auditable per-player rating transition for one match ledger row."""

    puuid_hash: str
    team_id: int
    won: int
    rating_before: float
    rating_after: float
    delta: float
    rd_before: float
    rd_after: float
    volatility_after: float
    expected_win_prob: float
    effective_k: float


@dataclass(frozen=True)
class MatchEloUpdateResult:
    """Result of applying one match to HexAramEloEngine."""

    match_key: str
    applied: bool
    duplicate: bool
    reason: str
    team100_avg_before: float = 0.0
    team200_avg_before: float = 0.0
    deltas: tuple[PlayerMatchDelta, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class BatchSolveReport:
    """Convergence report and player states from offline cold-start iterative MAP equilibrium."""

    states: dict[str, PlayerEloState]
    iterations: int
    converged: bool
    max_final_step: float
    initial_log_posterior: float
    final_log_posterior: float
    valid_matches_used: int
    skipped_matches: int
    duplicate_matches: int
    anchor_mae: float | None


def _sigmoid(x: float) -> float:
    if x >= 0.0:
        z = math.exp(-min(50.0, x))
        return 1.0 / (1.0 + z)
    z = math.exp(max(-50.0, x))
    return z / (1.0 + z)


def _glicko_g(phi: float) -> float:
    return 1.0 / math.sqrt(1.0 + (3.0 * phi * phi) / (math.pi * math.pi))


def _update_glicko2_volatility(
    phi: float,
    sigma: float,
    delta: float,
    v: float,
    tau: float,
) -> float:
    """Exact Glicko-2 Illinois root-finding volatility update bounded to [0.02, 0.15]."""
    a = math.log(max(1e-8, sigma * sigma))
    tau_sq = max(1e-6, tau * tau)
    phi_sq = phi * phi
    delta_sq = delta * delta

    def _f(x: float) -> float:
        ex = math.exp(max(-30.0, min(30.0, x)))
        denom = phi_sq + v + ex
        term1 = (ex * (delta_sq - phi_sq - v - ex)) / (2.0 * denom * denom)
        term2 = (x - a) / tau_sq
        return term1 - term2

    A = a
    if delta_sq > (phi_sq + v):
        B = math.log(delta_sq - phi_sq - v)
    else:
        k = 1
        while k <= 32 and _f(a - k * tau) < 0.0:
            k += 1
        B = a - k * tau

    fA = _f(A)
    fB = _f(B)
    for _ in range(48):
        if abs(B - A) <= _GLICKO_CONVERGENCE_TOL:
            break
        denom = fB - fA
        if abs(denom) < 1e-12:
            break
        C = A + (A - B) * fA / denom
        fC = _f(C)
        if fC * fB <= 0.0:
            A = B
            fA = fB
        else:
            fA *= 0.5
        B = C
        fB = fC

    new_sigma = math.exp(A / 2.0)
    return max(0.02, min(0.15, new_sigma))


def resolve_player_rating_view(
    state: PlayerEloState | None,
    *,
    puuid_hash: str = "",
    hidden_history: bool = False,
    min_rated_games: int = DEFAULT_MIN_RATED_GAMES,
    allow_ledger_when_hidden: bool = False,
) -> PlayerRatingView:
    """Resolve display rating enforcing the <5 games and hidden-history '暂无评分' gate.

    Never falls back to a synthetic 1900 rating or Summoner's Rift rank tier.
    """
    pid = (state.puuid_hash if state is not None else puuid_hash) or ""
    games = int(state.games_count) if state is not None else 0
    wins = int(state.wins_count) if state is not None else 0
    wr = state.win_rate if state is not None else 0.0
    rd = float(state.rd) if state is not None else DEFAULT_INIT_RD

    if hidden_history and not (allow_ledger_when_hidden and games >= min_rated_games):
        return PlayerRatingView(
            puuid_hash=pid,
            is_rated=False,
            status="unrated_hidden_history",
            display_rating=None,
            display_label=UNRATED_DISPLAY_LABEL,
            games_count=games,
            wins_count=wins,
            win_rate=wr,
            rd=rd,
        )

    if state is None or games < max(1, int(min_rated_games)):
        return PlayerRatingView(
            puuid_hash=pid,
            is_rated=False,
            status="unrated_insufficient_games",
            display_rating=None,
            display_label=UNRATED_DISPLAY_LABEL,
            games_count=games,
            wins_count=wins,
            win_rate=wr,
            rd=rd,
        )

    rounded = int(round(state.rating))
    return PlayerRatingView(
        puuid_hash=pid,
        is_rated=True,
        status="rated",
        display_rating=rounded,
        display_label=str(rounded),
        games_count=games,
        wins_count=wins,
        win_rate=wr,
        rd=rd,
    )


def compute_team_expected_win_prob(
    team_a_avg: float,
    team_b_avg: float,
    *,
    opp_rd: float | None = None,
    config: EloConfig | None = None,
) -> float:
    """Compute 5v5 Team A expected win probability against Team B."""
    cfg = config or EloConfig()
    c = cfg.glicko_scale_c
    g = _glicko_g(opp_rd / c) if (opp_rd is not None and opp_rd > 0.0) else 1.0
    return _sigmoid(g * (team_a_avg - team_b_avg) / c)


def compute_lobby_team_averages(
    my_views: Sequence[PlayerRatingView],
    enemy_views: Sequence[PlayerRatingView],
    *,
    config: EloConfig | None = None,
) -> TeamLobbyAverageSummary:
    """Compute ally vs enemy average HexElo strictly over rated players (unrated excluded from denominator)."""
    my_rated = [v.display_rating for v in my_views if v.is_rated and v.display_rating is not None]
    enemy_rated = [v.display_rating for v in enemy_views if v.is_rated and v.display_rating is not None]

    my_avg = int(round(sum(my_rated) / len(my_rated))) if my_rated else None
    enemy_avg = int(round(sum(enemy_rated) / len(enemy_rated))) if enemy_rated else None

    gap = (my_avg - enemy_avg) if (my_avg is not None and enemy_avg is not None) else None
    exp_prob = (
        round(compute_team_expected_win_prob(float(my_avg), float(enemy_avg), config=config), 4)
        if (my_avg is not None and enemy_avg is not None)
        else None
    )

    my_part = (
        f"我方均分 {my_avg} ({len(my_rated)}/{len(my_views)}人有分)"
        if my_avg is not None
        else f"我方均分 暂无评分 (0/{len(my_views)}人有分)"
    )
    enemy_part = (
        f"敌方均分 {enemy_avg} ({len(enemy_rated)}/{len(enemy_views)}人有分)"
        if enemy_avg is not None
        else f"敌方均分 暂无评分 (0/{len(enemy_views)}人有分)"
    )
    summary_text = f"{my_part} vs {enemy_part}"
    if gap is not None and abs(gap) >= 120:
        summary_text += " · 我方均值占优" if gap > 0 else " · 敌方均值占优"

    return TeamLobbyAverageSummary(
        my_avg_rating=my_avg,
        my_rated_count=len(my_rated),
        my_total_count=len(my_views),
        enemy_avg_rating=enemy_avg,
        enemy_rated_count=len(enemy_rated),
        enemy_total_count=len(enemy_views),
        rating_gap=gap,
        expected_my_win_prob=exp_prob,
        summary_text=summary_text,
    )


def compute_5v5_glicko2_step(
    team100_states: Sequence[PlayerEloState],
    team200_states: Sequence[PlayerEloState],
    winning_team_id: int,
    *,
    played_at_ms: int = 0,
    config: EloConfig | None = None,
) -> tuple[float, float, list[PlayerMatchDelta]]:
    """Pure simultaneous 5v5 Team Glicko-2 update step (stateless, deterministic, order-invariant)."""
    cfg = config or EloConfig()
    if len(team100_states) != 5 or len(team200_states) != 5:
        raise ValueError("compute_5v5_glicko2_step requires strictly 5v5 players")
    if winning_team_id not in (100, 200):
        raise ValueError("winning_team_id must be 100 or 200")

    c = cfg.glicko_scale_c
    phi_min = cfg.min_rd / c
    phi_max = cfg.max_rd / c

    def _pre_phi(st: PlayerEloState) -> float:
        phi = max(phi_min, min(phi_max, st.rd / c))
        if played_at_ms > 0 and st.last_played_at_ms > 0 and played_at_ms > st.last_played_at_ms:
            inactive_weeks = max(0.0, (played_at_ms - st.last_played_at_ms) / (7.0 * 86_400_000.0))
            if inactive_weeks >= 1.0:
                phi = min(phi_max, math.sqrt(phi * phi + (st.volatility * st.volatility) * inactive_weeks))
        return phi

    mu100 = [(s.rating - cfg.base_rating) / c for s in team100_states]
    mu200 = [(s.rating - cfg.base_rating) / c for s in team200_states]
    phi100 = [_pre_phi(s) for s in team100_states]
    phi200 = [_pre_phi(s) for s in team200_states]

    avg_r100 = sum(s.rating for s in team100_states) / 5.0
    avg_r200 = sum(s.rating for s in team200_states) / 5.0
    avg_mu100 = sum(mu100) / 5.0
    avg_mu200 = sum(mu200) / 5.0

    rms_phi100 = math.sqrt(sum(p * p for p in phi100) / 5.0)
    rms_phi200 = math.sqrt(sum(p * p for p in phi200) / 5.0)

    deltas: list[PlayerMatchDelta] = []
    team_configs = (
        (100, team100_states, mu100, phi100, avg_mu100, avg_mu200, rms_phi200, 1 if winning_team_id == 100 else 0),
        (200, team200_states, mu200, phi200, avg_mu200, avg_mu100, rms_phi100, 1 if winning_team_id == 200 else 0),
    )

    for team_id, states, mus, phis, my_avg_mu, opp_avg_mu, opp_rms_phi, won in team_configs:
        g_opp = _glicko_g(opp_rms_phi)
        exp_prob = _sigmoid(g_opp * (my_avg_mu - opp_avg_mu))
        exp_clamped = max(1e-4, min(1.0 - 1e-4, exp_prob))
        v = 1.0 / (g_opp * g_opp * exp_clamped * (1.0 - exp_clamped))
        score_err = float(won) - exp_prob
        imp_delta = v * g_opp * score_err

        for st, mu_i, phi_i in zip(states, mus, phis):
            new_sigma = _update_glicko2_volatility(phi_i, st.volatility, imp_delta, v, cfg.system_tau)
            phi_star = min(phi_max, math.sqrt(phi_i * phi_i + new_sigma * new_sigma))
            new_phi = max(phi_min, 1.0 / math.sqrt((1.0 / (phi_star * phi_star)) + (1.0 / v)))
            effective_k = c * (new_phi * new_phi) * g_opp
            raw_delta_r = effective_k * score_err
            clamped_delta_r = max(-cfg.max_single_match_delta, min(cfg.max_single_match_delta, raw_delta_r))
            new_rating = max(cfg.min_rating_floor, st.rating + clamped_delta_r)
            if cfg.max_rating_cap is not None:
                new_rating = min(cfg.max_rating_cap, new_rating)
            actual_delta = new_rating - st.rating

            deltas.append(
                PlayerMatchDelta(
                    puuid_hash=st.puuid_hash,
                    team_id=team_id,
                    won=won,
                    rating_before=round(st.rating, 4),
                    rating_after=round(new_rating, 4),
                    delta=round(actual_delta, 4),
                    rd_before=round(st.rd, 4),
                    rd_after=round(new_phi * c, 4),
                    volatility_after=round(new_sigma, 6),
                    expected_win_prob=round(exp_prob, 6),
                    effective_k=round(effective_k, 4),
                )
            )

    return round(avg_r100, 4), round(avg_r200, 4), deltas


class HexAramEloEngine:
    """Stateful incremental 5v5 ARAM: Mayhem Glicko-2 engine with idempotent match ledger."""

    def __init__(
        self,
        config: EloConfig | None = None,
        *,
        initial_states: Mapping[str, PlayerEloState] | None = None,
    ) -> None:
        self.config = config or EloConfig()
        self.players: dict[str, PlayerEloState] = {
            pid: st.copy() for pid, st in (initial_states or {}).items()
        }
        self.processed_match_keys: set[str] = set()
        self.ledger: list[MatchEloUpdateResult] = []

    def get_or_create_player(self, puuid_hash: str) -> PlayerEloState:
        st = self.players.get(puuid_hash)
        if st is None:
            st = PlayerEloState(
                puuid_hash=puuid_hash,
                rating=self.config.base_rating,
                rd=self.config.init_rd,
                volatility=self.config.init_volatility,
            )
            self.players[puuid_hash] = st
        return st

    def register_seed_anchor(
        self,
        puuid_hash: str,
        anchor_rating: float,
        *,
        seed_source: str = "tournament_top",
        initial_rd: float = 125.0,
    ) -> PlayerEloState:
        """Anchor a verified top-Elo seed account to its benchmark scale (no 4200 ceiling)."""
        st = self.players.get(puuid_hash)
        if st is None:
            st = PlayerEloState(
                puuid_hash=puuid_hash,
                rating=max(self.config.min_rating_floor, float(anchor_rating)),
                rd=max(self.config.min_rd, min(self.config.max_rd, float(initial_rd))),
                volatility=self.config.init_volatility,
                seed_anchor_rating=float(anchor_rating),
                seed_source=seed_source,
            )
            self.players[puuid_hash] = st
        else:
            st.seed_anchor_rating = float(anchor_rating)
            st.seed_source = seed_source
            if st.games_count == 0:
                st.rating = max(self.config.min_rating_floor, float(anchor_rating))
                st.rd = max(self.config.min_rd, min(self.config.max_rd, float(initial_rd)))
        return st

    def apply_match(self, match: FlywheelMatchRecord) -> MatchEloUpdateResult:
        """Validate, deduplicate by match_key, and atomically update all 10 players' ratings."""
        ok, reason = validate_flywheel_match(match)
        if not ok:
            return MatchEloUpdateResult(
                match_key=match.match_key,
                applied=False,
                duplicate=False,
                reason=reason,
            )

        if match.match_key in self.processed_match_keys:
            return MatchEloUpdateResult(
                match_key=match.match_key,
                applied=False,
                duplicate=True,
                reason="duplicate_match_key",
            )

        t100_players = [p for p in match.players if p.team_id == 100]
        t200_players = [p for p in match.players if p.team_id == 200]
        t100_states = [self.get_or_create_player(p.puuid_hash) for p in t100_players]
        t200_states = [self.get_or_create_player(p.puuid_hash) for p in t200_players]

        avg100, avg200, deltas = compute_5v5_glicko2_step(
            t100_states,
            t200_states,
            match.winning_team_id,
            played_at_ms=match.played_at_ms,
            config=self.config,
        )

        for d in deltas:
            st = self.players[d.puuid_hash]
            st.rating = d.rating_after
            st.rd = d.rd_after
            st.volatility = d.volatility_after
            st.games_count += 1
            st.wins_count += d.won
            if match.played_at_ms > st.last_played_at_ms:
                st.last_played_at_ms = match.played_at_ms

        self.processed_match_keys.add(match.match_key)
        res = MatchEloUpdateResult(
            match_key=match.match_key,
            applied=True,
            duplicate=False,
            reason="ok",
            team100_avg_before=avg100,
            team200_avg_before=avg200,
            deltas=tuple(deltas),
        )
        self.ledger.append(res)
        return res

    def get_rating_view(
        self,
        puuid_hash: str,
        *,
        hidden_history: bool = False,
        allow_ledger_when_hidden: bool = False,
    ) -> PlayerRatingView:
        return resolve_player_rating_view(
            self.players.get(puuid_hash),
            puuid_hash=puuid_hash,
            hidden_history=hidden_history,
            min_rated_games=self.config.min_rated_games,
            allow_ledger_when_hidden=allow_ledger_when_hidden,
        )


def solve_batch_ratings(
    matches: Iterable[FlywheelMatchRecord],
    *,
    seed_anchors: Mapping[str, float] | None = None,
    seed_sources: Mapping[str, str] | None = None,
    config: EloConfig | None = None,
) -> BatchSolveReport:
    """Multi-pass cold-start 5v5 Team Bradley-Terry MAP solver with guaranteed monotonic convergence.

    Optimizes the strictly concave regularized log-posterior over a static 10-player match graph
    using preconditioned majorization-minimization with exact log-posterior backtracking.
    Seed anchors establish the absolute rating benchmark (e.g. 4300-4500+ apex scale without a 4200 cap)
    while non-seed players use a wide prior centered at base_rating.
    """
    cfg = config or EloConfig()
    anchors = {str(k): float(v) for k, v in (seed_anchors or {}).items()}
    sources = {str(k): str(v) for k, v in (seed_sources or {}).items()}

    valid_matches: list[tuple[tuple[int, ...], tuple[int, ...], float]] = []
    seen_keys: set[str] = set()
    skipped = 0
    duplicates = 0

    pid_to_idx: dict[str, int] = {}
    idx_to_pid: list[str] = []
    games_count: list[int] = []
    wins_count: list[int] = []
    last_ts: list[int] = []

    def _intern(pid: str) -> int:
        idx = pid_to_idx.get(pid)
        if idx is None:
            idx = len(idx_to_pid)
            pid_to_idx[pid] = idx
            idx_to_pid.append(pid)
            games_count.append(0)
            wins_count.append(0)
            last_ts.append(0)
        return idx

    for m in matches:
        ok, _ = validate_flywheel_match(m)
        if not ok:
            skipped += 1
            continue
        if m.match_key in seen_keys:
            duplicates += 1
            continue
        seen_keys.add(m.match_key)

        t100 = tuple(_intern(p.puuid_hash) for p in m.players if p.team_id == 100)
        t200 = tuple(_intern(p.puuid_hash) for p in m.players if p.team_id == 200)
        y100 = 1.0 if m.winning_team_id == 100 else 0.0
        valid_matches.append((t100, t200, y100))

        for p in m.players:
            i = pid_to_idx[p.puuid_hash]
            games_count[i] += 1
            wins_count[i] += p.won
            if m.played_at_ms > last_ts[i]:
                last_ts[i] = m.played_at_ms

    # Include any anchor seeds that had 0 matches in the graph
    for seed_pid in anchors:
        _intern(seed_pid)

    n_players = len(idx_to_pid)
    if n_players == 0 or not valid_matches:
        states_empty: dict[str, PlayerEloState] = {}
        for pid, idx in pid_to_idx.items():
            r0 = anchors.get(pid, cfg.base_rating)
            states_empty[pid] = PlayerEloState(
                puuid_hash=pid,
                rating=r0,
                rd=125.0 if pid in anchors else cfg.init_rd,
                volatility=cfg.init_volatility,
                games_count=games_count[idx],
                wins_count=wins_count[idx],
                last_played_at_ms=last_ts[idx],
                seed_anchor_rating=anchors.get(pid),
                seed_source=sources.get(pid, ""),
            )
        return BatchSolveReport(
            states=states_empty,
            iterations=0,
            converged=True,
            max_final_step=0.0,
            initial_log_posterior=0.0,
            final_log_posterior=0.0,
            valid_matches_used=0,
            skipped_matches=skipped,
            duplicate_matches=duplicates,
            anchor_mae=0.0 if anchors else None,
        )

    c = cfg.glicko_scale_c
    inv_c = 1.0 / c
    inv_5c = 1.0 / (5.0 * c)
    hess_diag_coeff = 1.0 / (25.0 * c * c)

    prior_mean = [anchors.get(pid, cfg.base_rating) for pid in idx_to_pid]
    # Soft anchor precision for seeds; population ridge precision for regular players
    prior_prec = [
        (1.0 / (cfg.batch_anchor_sigma ** 2))
        if pid in anchors
        else (1.0 / (cfg.batch_prior_sigma ** 2))
        for pid in idx_to_pid
    ]
    theta = list(prior_mean)

    def _log_posterior(vec: list[float]) -> float:
        val = 0.0
        for t100, t200, y in valid_matches:
            diff = ((sum(vec[i] for i in t100) - sum(vec[j] for j in t200)) * 0.2) * inv_c
            # Numerically stable log-likelihood: y * log(sig(diff)) + (1-y) * log(1-sig(diff))
            if diff >= 0.0:
                log_one_plus = diff + math.log1p(math.exp(-min(50.0, diff)))
            else:
                log_one_plus = math.log1p(math.exp(max(-50.0, diff)))
            val += y * diff - log_one_plus
        for i in range(n_players):
            d = vec[i] - prior_mean[i]
            val -= 0.5 * prior_prec[i] * d * d
        return val

    init_lp = _log_posterior(theta)
    curr_lp = init_lp
    converged = False
    max_step = 0.0
    iters_run = 0
    prev_grad: list[float] | None = None
    prev_z: list[float] | None = None
    prev_dir: list[float] | None = None

    for it in range(1, cfg.batch_max_iters + 1):
        iters_run = it
        grad = [-prior_prec[i] * (theta[i] - prior_mean[i]) for i in range(n_players)]
        hess_diag = list(prior_prec)

        for t100, t200, y in valid_matches:
            diff = ((sum(theta[i] for i in t100) - sum(theta[j] for j in t200)) * 0.2) * inv_c
            p = _sigmoid(diff)
            r = (y - p) * inv_5c
            w = max(1e-6, p * (1.0 - p)) * hess_diag_coeff
            for i in t100:
                grad[i] += r
                hess_diag[i] += w
            for j in t200:
                grad[j] -= r
                hess_diag[j] += w

        z = [grad[i] / max(1e-12, hess_diag[i]) for i in range(n_players)]

        # Preconditioned Polak-Ribiere Conjugate Gradient resolves correlated premade blocks rapidly
        if prev_grad is not None and prev_z is not None and prev_dir is not None:
            den = sum(g * pz for g, pz in zip(prev_grad, prev_z))
            if den > 1e-18:
                num = sum(g * (zi - pzi) for g, zi, pzi in zip(grad, z, prev_z))
                beta = max(0.0, min(2.0, num / den))
                direction = [z[i] + beta * prev_dir[i] for i in range(n_players)]
                if sum(g * d for g, d in zip(grad, direction)) <= 0.0:
                    direction = list(z)
            else:
                direction = list(z)
        else:
            direction = list(z)

        # Exact 1D Newton line search along the conjugate ascent direction (concave 1D objective)
        match_diff0 = [
            ((sum(theta[i] for i in t100) - sum(theta[j] for j in t200)) * 0.2) * inv_c
            for t100, t200, _ in valid_matches
        ]
        match_dd = [
            ((sum(direction[i] for i in t100) - sum(direction[j] for j in t200)) * 0.2) * inv_c
            for t100, t200, _ in valid_matches
        ]
        prior_d2 = sum(prior_prec[i] * direction[i] * direction[i] for i in range(n_players))
        prior_d0 = sum(prior_prec[i] * (theta[i] - prior_mean[i]) * direction[i] for i in range(n_players))

        alpha = 0.0
        for _ls in range(4):
            d1 = -(prior_d0 + alpha * prior_d2)
            d2 = prior_d2
            for idx_m, (_, _, y) in enumerate(valid_matches):
                dm = match_dd[idx_m]
                p = _sigmoid(match_diff0[idx_m] + alpha * dm)
                d1 += (y - p) * dm
                d2 += p * (1.0 - p) * dm * dm
            if d2 <= 1e-18:
                break
            step_a = d1 / d2
            alpha = max(0.0, min(4.0, alpha + step_a))
            if abs(step_a) < 1e-4:
                break

        best_theta = theta
        best_lp = curr_lp
        chosen_scale = 0.0
        for scale in (alpha, alpha * 0.5, alpha * 0.2, 0.05):
            if scale <= 0.0:
                continue
            cand = [
                max(cfg.min_rating_floor, theta[i] + scale * direction[i])
                for i in range(n_players)
            ]
            if cfg.max_rating_cap is not None:
                cand = [min(cfg.max_rating_cap, v) for v in cand]
            cand_lp = _log_posterior(cand)
            if cand_lp >= curr_lp - 1e-12:
                best_theta = cand
                best_lp = cand_lp
                chosen_scale = scale
                break

        # Fallback to pure steepest preconditioned ascent if CG direction stalled
        if chosen_scale == 0.0:
            direction = list(z)
            for scale in (0.5, 0.2, 0.05, 0.01):
                cand = [
                    max(cfg.min_rating_floor, theta[i] + scale * direction[i])
                    for i in range(n_players)
                ]
                if cfg.max_rating_cap is not None:
                    cand = [min(cfg.max_rating_cap, v) for v in cand]
                cand_lp = _log_posterior(cand)
                if cand_lp >= curr_lp - 1e-12:
                    best_theta = cand
                    best_lp = cand_lp
                    chosen_scale = scale
                    break

        max_step = max(abs(best_theta[i] - theta[i]) for i in range(n_players)) if chosen_scale > 0 else 0.0
        prev_grad = grad
        prev_z = z
        prev_dir = direction
        theta = best_theta
        curr_lp = best_lp
        if max_step <= cfg.batch_tol:
            converged = True
            break

    # Compute effective match information n_eff_i = 4 * sum(p*(1-p)) to align RD smoothly with online Glicko-2
    eff_games = [0.0] * n_players
    for t100, t200, _y in valid_matches:
        diff = ((sum(theta[i] for i in t100) - sum(theta[j] for j in t200)) * 0.2) * inv_c
        p = _sigmoid(diff)
        info_w = 4.0 * p * (1.0 - p)
        for i in t100:
            eff_games[i] += info_w
        for j in t200:
            eff_games[j] += info_w

    states: dict[str, PlayerEloState] = {}
    anchor_errs: list[float] = []
    for i, pid in enumerate(idx_to_pid):
        rd_val = max(cfg.min_rd, min(cfg.max_rd, cfg.init_rd / math.sqrt(1.0 + eff_games[i] / 6.0)))
        anchor_val = anchors.get(pid)
        if anchor_val is not None:
            anchor_errs.append(abs(theta[i] - anchor_val))
        states[pid] = PlayerEloState(
            puuid_hash=pid,
            rating=round(theta[i], 4),
            rd=round(rd_val, 4),
            volatility=cfg.init_volatility,
            games_count=games_count[i],
            wins_count=wins_count[i],
            last_played_at_ms=last_ts[i],
            seed_anchor_rating=anchor_val,
            seed_source=sources.get(pid, ""),
        )

    return BatchSolveReport(
        states=states,
        iterations=iters_run,
        converged=converged,
        max_final_step=round(max_step, 6),
        initial_log_posterior=round(init_lp, 4),
        final_log_posterior=round(curr_lp, 4),
        valid_matches_used=len(valid_matches),
        skipped_matches=skipped,
        duplicate_matches=duplicates,
        anchor_mae=round(sum(anchor_errs) / len(anchor_errs), 2) if anchor_errs else None,
    )


def _rank_list(values: Sequence[float]) -> list[float]:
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


def spearman_correlation(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Compute Spearman rank correlation coefficient in pure Python."""
    if len(xs) != len(ys) or len(xs) < 2:
        return 0.0
    rx = _rank_list(xs)
    ry = _rank_list(ys)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den_x = math.sqrt(sum((a - mx) ** 2 for a in rx))
    den_y = math.sqrt(sum((b - my) ** 2 for b in ry))
    if den_x <= 1e-12 or den_y <= 1e-12:
        return 0.0
    return num / (den_x * den_y)


@dataclass(frozen=True)
class SyntheticEcosystem:
    """Synthetic multi-tier ARAM: Mayhem graph (1200 / 2500 / 3700 / 4400 + mixed premade + noise)."""

    true_skills: dict[str, float]
    tiers: dict[str, str]
    rift_ranks: dict[str, str]  # Intentionally uncorrelated with true_skills to verify SR detachment
    seed_anchors: dict[str, float]
    train_matches: tuple[FlywheelMatchRecord, ...]
    test_matches: tuple[FlywheelMatchRecord, ...]
    low_sample_pids: tuple[str, ...]
    mixed_premade_pids: tuple[str, ...]


def simulate_multitier_ecosystem(
    *,
    rng_seed: int = 20261201,
    train_match_count: int = 520,
    test_match_count: int = 120,
    logistic_scale_d: float = DEFAULT_LOGISTIC_SCALE_D,
) -> SyntheticEcosystem:
    """Generate a realistic multi-tier 5v5 ARAM: Mayhem match graph with mixed premades and noise."""
    rng = random.Random(rng_seed)
    c = logistic_scale_d / math.log(10.0)

    tier_specs = (
        ("T1_low", 16, 1250.0, 120.0),
        ("T2_mid", 20, 2500.0, 160.0),
        ("T3_high", 18, 3700.0, 150.0),
        ("T4_apex", 12, 4400.0, 110.0),
    )
    rift_labels = ("IRON", "BRONZE", "SILVER", "GOLD", "EMERALD", "DIAMOND", "MASTER", "CHALLENGER")
    hero_pool = ("1", "22", "51", "99", "103", "120", "134", "222", "236", "266")
    slot_presets: dict[str, tuple[str, str, str]] = {
        "1": ("3118", "4645", "3089"),
        "22": ("6672", "3085", "3031"),
        "51": ("6676", "3031", "3094"),
        "99": ("3118", "6653", "4645"),
        "103": ("3118", "4645", "3157"),
        "120": ("3161", "6333", "3053"),
        "134": ("3118", "4645", "3089"),
        "222": ("6672", "3085", "3031"),
        "236": ("3508", "3031", "3094"),
        "266": ("6610", "6333", "3053"),
    }
    aug_pool = ("1002", "1018", "1029", "1045", "1113", "1388", "3018", "3081")

    true_skills: dict[str, float] = {}
    tiers: dict[str, str] = {}
    rift_ranks: dict[str, str] = {}
    seed_anchors: dict[str, float] = {}
    tier_members: dict[str, list[str]] = {}

    for tier_name, count, mean_r, std_r in tier_specs:
        members: list[str] = []
        for idx in range(count):
            pid = hash_puuid(f"sim-{tier_name}-{idx:03d}")
            skill = max(950.0, rng.gauss(mean_r, std_r))
            true_skills[pid] = round(skill, 2)
            tiers[pid] = tier_name
            # Deliberately assign random Rift ranks uncorrelated with ARAM skill
            rift_ranks[pid] = rng.choice(rift_labels)
            members.append(pid)
        tier_members[tier_name] = members

    # Anchor half of T4 apex seeds (tournament top leaderboard) + 4 T3 high-elo premade anchors
    for pid in tier_members["T4_apex"][:6]:
        seed_anchors[pid] = round(true_skills[pid] + rng.uniform(-35.0, 35.0), 2)
    for pid in tier_members["T3_high"][:4]:
        seed_anchors[pid] = round(true_skills[pid] + rng.uniform(-40.0, 40.0), 2)

    # Low-sample players (<5 matches) to verify unrated gating
    low_sample_pids: list[str] = []
    for idx in range(4):
        pid = hash_puuid(f"sim-low-sample-{idx:02d}")
        true_skills[pid] = 2800.0
        tiers[pid] = "low_sample"
        rift_ranks[pid] = "CHALLENGER"
        low_sample_pids.append(pid)

    # Mixed-tier 5-stack premade mirroring Screenshot 1 (1 apex ~4400 + 3 mid ~2500 + 1 low ~1250)
    mixed_premade = (
        tier_members["T4_apex"][0],
        tier_members["T2_mid"][0],
        tier_members["T2_mid"][1],
        tier_members["T2_mid"][2],
        tier_members["T1_low"][0],
    )

    core_pids = [
        pid
        for t in ("T1_low", "T2_mid", "T3_high", "T4_apex")
        for pid in tier_members[t]
    ]
    base_ts_ms = 1_764_500_000_000

    def _make_match(match_idx: int, t100: Sequence[str], t200: Sequence[str], *, queue_id: int = 2400, duration_s: int = 1140) -> FlywheelMatchRecord:
        avg100 = sum(true_skills[p] for p in t100) / 5.0
        avg200 = sum(true_skills[p] for p in t200) / 5.0
        prob100 = _sigmoid((avg100 - avg200) / c)
        t100_won = 1 if rng.random() < prob100 else 0

        heroes = list(hero_pool)
        rng.shuffle(heroes)
        players: list[FlywheelPlayerRecord] = []
        for idx, pid in enumerate(t100):
            hid = heroes[idx]
            slots = slot_presets[hid]
            players.append(
                FlywheelPlayerRecord(
                    puuid_hash=pid,
                    team_id=100,
                    won=t100_won,
                    hero_id=hid,
                    slot1_2_3_items=slots,
                    final_items=(*slots, "3020"),
                    selected_augments=tuple(rng.sample(aug_pool, 4)),
                    kills=rng.randint(4, 18),
                    deaths=rng.randint(3, 14),
                    assists=rng.randint(8, 30),
                )
            )
        for idx, pid in enumerate(t200):
            hid = heroes[5 + idx]
            slots = slot_presets[hid]
            players.append(
                FlywheelPlayerRecord(
                    puuid_hash=pid,
                    team_id=200,
                    won=1 - t100_won,
                    hero_id=hid,
                    slot1_2_3_items=slots,
                    final_items=(*slots, "3111"),
                    selected_augments=tuple(rng.sample(aug_pool, 4)),
                    kills=rng.randint(4, 18),
                    deaths=rng.randint(3, 14),
                    assists=rng.randint(8, 30),
                )
            )
        gid = 900_000_000 + match_idx
        return FlywheelMatchRecord(
            match_key=f"cn:{queue_id}:{gid}",
            game_id=gid,
            queue_id=queue_id,
            duration_s=duration_s,
            players=tuple(players),
            dataset_patch="16.23",
            played_at_ms=base_ts_ms + match_idx * 900_000,
            early_surrender=False,
            timeline_available=True,
        )

    def _sample_balanced_lobby() -> tuple[list[str], list[str]]:
        mode = rng.random()
        if mode < 0.14:
            # Mixed-tier 5-stack premade vs balanced mid/high opponents (~2600 avg)
            opp_pool = [p for p in (tier_members["T2_mid"] + tier_members["T3_high"][:6]) if p not in mixed_premade]
            opp = rng.sample(opp_pool, 5)
            return list(mixed_premade), opp
        if mode < 0.72:
            # Adjacent-tier lobby (realistic MMR matchmaking with cross-tier overlap for graph connectivity)
            bucket = rng.choice(
                [
                    tier_members["T1_low"] + tier_members["T2_mid"],
                    tier_members["T2_mid"] + tier_members["T3_high"],
                    tier_members["T3_high"] + tier_members["T4_apex"],
                ]
            )
            ten = rng.sample(bucket, 10)
            # Pair reasonably close teams by alternating sorted true skills with small jitter
            ten.sort(key=lambda p: true_skills[p] + rng.gauss(0.0, 260.0))
            return ten[0::2], ten[1::2]
        # Full-pool cross-tier exhibition match (strong connectivity across tiers)
        ten = rng.sample(core_pids, 10)
        rng.shuffle(ten)
        return ten[:5], ten[5:]

    train_matches: list[FlywheelMatchRecord] = []
    for m_idx in range(train_match_count):
        t100, t200 = _sample_balanced_lobby()
        train_matches.append(_make_match(m_idx + 1, t100, t200))

    # Give low-sample players strictly 2 valid matches (< 5 threshold)
    for k in range(2):
        opp = rng.sample(tier_members["T2_mid"], 5)
        ally = list(low_sample_pids) + [tier_members["T2_mid"][-1]]
        if opp[0] in ally:
            opp = [p for p in tier_members["T3_high"][:5]]
        train_matches.append(_make_match(train_match_count + 10 + k, ally, opp))

    test_matches: list[FlywheelMatchRecord] = []
    for m_idx in range(test_match_count):
        t100, t200 = _sample_balanced_lobby()
        test_matches.append(_make_match(train_match_count + 100 + m_idx, t100, t200))

    return SyntheticEcosystem(
        true_skills=true_skills,
        tiers=tiers,
        rift_ranks=rift_ranks,
        seed_anchors=seed_anchors,
        train_matches=tuple(train_matches),
        test_matches=tuple(test_matches),
        low_sample_pids=tuple(low_sample_pids),
        mixed_premade_pids=mixed_premade,
    )


def evaluate_backtest_metrics(
    ecosystem: SyntheticEcosystem,
    states: Mapping[str, PlayerEloState],
    *,
    config: EloConfig | None = None,
) -> dict[str, Any]:
    """Evaluate Spearman correlation, tier means, apex uncapped max, and held-out Brier / log-loss."""
    cfg = config or EloConfig()
    core_pids = [
        pid for pid, t in ecosystem.tiers.items() if t != "low_sample" and pid in states
    ]
    true_vec = [ecosystem.true_skills[p] for p in core_pids]
    est_vec = [states[p].rating for p in core_pids]
    rho = spearman_correlation(true_vec, est_vec)

    tier_means: dict[str, float] = {}
    for tier_name in ("T1_low", "T2_mid", "T3_high", "T4_apex"):
        vals = [states[p].rating for p in core_pids if ecosystem.tiers[p] == tier_name]
        tier_means[tier_name] = round(sum(vals) / len(vals), 2) if vals else 0.0

    apex_vals = [states[p].rating for p in core_pids if ecosystem.tiers[p] == "T4_apex"]
    apex_max = round(max(apex_vals), 2) if apex_vals else 0.0

    # Held-out predictive calibration on test_matches
    brier_sum = 0.0
    logloss_sum = 0.0
    correct = 0
    evaluated = 0
    for m in ecosystem.test_matches:
        t100 = [states.get(p.puuid_hash) for p in m.players if p.team_id == 100]
        t200 = [states.get(p.puuid_hash) for p in m.players if p.team_id == 200]
        if any(s is None for s in t100) or any(s is None for s in t200):
            continue
        avg100 = sum(s.rating for s in t100 if s is not None) / 5.0
        avg200 = sum(s.rating for s in t200 if s is not None) / 5.0
        pred = compute_team_expected_win_prob(avg100, avg200, config=cfg)
        y = 1.0 if m.winning_team_id == 100 else 0.0
        brier_sum += (pred - y) ** 2
        p_clip = max(1e-6, min(1.0 - 1e-6, pred))
        logloss_sum += -(y * math.log(p_clip) + (1.0 - y) * math.log(1.0 - p_clip))
        if (pred >= 0.5 and y == 1.0) or (pred < 0.5 and y == 0.0):
            correct += 1
        evaluated += 1

    return {
        "evaluated_players": len(core_pids),
        "spearman_rho": round(rho, 4),
        "tier_means": tier_means,
        "apex_max_rating": apex_max,
        "test_matches_evaluated": evaluated,
        "test_brier_score": round(brier_sum / max(1, evaluated), 4),
        "test_log_loss": round(logloss_sum / max(1, evaluated), 4),
        "test_accuracy": round(correct / max(1, evaluated), 4),
        "baseline_brier_score": 0.25,
        "baseline_log_loss": round(math.log(2.0), 4),
    }
