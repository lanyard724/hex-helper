"""Zero-PII M3/M4 match flywheel data protocol, salted PUUID hashing, and LCU payload extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
import re
from typing import Any, Mapping, Sequence

from hex_helper.aram_elo.timeline_items import (
    CompletedItemCatalog,
    canonicalize_item_id,
    reconstruct_slot_sequences_from_timeline,
)

# Public protocol salt for deterministic cross-client / server one-way PUUID hashing (non-secret; zero raw PII stored).
DEFAULT_PUUID_HASH_SALT = "hexhelper:aram-elo:v1:2026"
PUUID_HASH_HEX_LEN = 32  # 128-bit truncated SHA-256 hex digest

# Strict ARAM: Mayhem queue whitelist (explicitly excludes 450 classic ARAM and 420/440 SR Ranked).
MAYHEM_VALID_QUEUE_IDS: frozenset[int] = frozenset({2400, 2401, 2402})
CLASSIC_ARAM_QUEUE_ID = 450
MIN_VALID_DURATION_S = 300
MAX_VALID_DURATION_S = 14400

_PUUID_HASH_RE = re.compile(r"^[0-9a-f]{16,64}$")
_PATCH_RE = re.compile(r"^(\d+\.\d+)")

_AUGMENT_KEYS: tuple[str, ...] = (
    "playerAugment0",
    "playerAugment1",
    "playerAugment2",
    "playerAugment3",
    "playerAugment4",
    "playerAugment5",
    "playerAugment6",
    "PLAYER_AUGMENT_0",
    "PLAYER_AUGMENT_1",
    "PLAYER_AUGMENT_2",
    "PLAYER_AUGMENT_3",
    "PLAYER_AUGMENT_4",
    "PLAYER_AUGMENT_5",
    "PLAYER_AUGMENT_6",
    "augment1",
    "augment2",
    "augment3",
    "augment4",
    "augment5",
    "augment6",
)
_AUGMENT_LIST_KEYS: tuple[str, ...] = (
    "augments",
    "cherryAugments",
    "CHERRY_AUGMENTS",
    "playerAugments",
)


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) else default
    if isinstance(val, str):
        text = val.strip()
        if not text:
            return default
        try:
            return int(text)
        except ValueError:
            try:
                fval = float(text)
            except ValueError:
                return default
            return int(fval) if math.isfinite(fval) else default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else default
    if isinstance(val, str):
        text = val.strip()
        if not text:
            return default
        try:
            fval = float(text)
        except ValueError:
            return default
        return fval if math.isfinite(fval) else default
    try:
        fval = float(val)
    except (TypeError, ValueError):
        return default
    return fval if math.isfinite(fval) else default


def _clamp_int(val: Any, lo: int, hi: int, default: int = 0) -> int:
    return max(lo, min(hi, _safe_int(val, default)))


def _clamp_float(val: Any, lo: float, hi: float, default: float = 0.0) -> float:
    return max(lo, min(hi, _safe_float(val, default)))


def _normalize_dataset_mode(dataset_mode: str | None) -> str:
    clean = str(dataset_mode or "").strip().lower()
    return "first-prismatic" if clean == "first-prismatic" else "normal"


def hash_puuid(raw_puuid: str, *, salt: str = DEFAULT_PUUID_HASH_SALT) -> str:
    """Compute a deterministic irreversible salted SHA-256 hex digest (zero raw PII)."""
    clean = str(raw_puuid or "").strip().lower()
    if not clean:
        raise ValueError("raw_puuid must be a non-empty string")
    digest = hashlib.sha256(f"{salt}:{clean}".encode("utf-8")).hexdigest()
    return digest[:PUUID_HASH_HEX_LEN]


def is_valid_puuid_hash(value: str | None) -> bool:
    """Return True iff value is a valid lowercase hex puuid_hash (rejects raw UUIDs / Riot IDs)."""
    if not isinstance(value, str):
        return False
    return bool(_PUUID_HASH_RE.match(value))


def build_match_key(
    game_id: int,
    *,
    platform_id: str = "cn",
    queue_id: int = 2400,
) -> str:
    """Build canonical cross-client match_key so all 10 players map to one idempotent match."""
    gid = max(0, _safe_int(game_id, 0))
    if gid <= 0:
        raise ValueError("game_id must be a positive integer")
    plat = re.sub(r"[^a-z0-9_-]", "", str(platform_id or "cn").strip().lower()) or "cn"
    qid = max(0, _safe_int(queue_id, 2400))
    return f"{plat}:{qid}:{gid}"


def normalize_patch_version(game_version: str | None) -> str:
    """Extract major.minor patch string (e.g. '16.23') from full LCU gameVersion."""
    raw = str(game_version or "").strip()
    m = _PATCH_RE.match(raw)
    return m.group(1) if m else raw[:16]


@dataclass(frozen=True)
class FlywheelPlayerRecord:
    """Zero-PII per-player record for one ARAM: Mayhem match (M3/M4 shared contract)."""

    puuid_hash: str
    team_id: int  # 100 (Blue/ORDER) or 200 (Red/CHAOS)
    won: int  # 0 or 1
    hero_id: str
    slot1_2_3_items: tuple[str, ...] = field(default_factory=tuple)
    final_items: tuple[str, ...] = field(default_factory=tuple)
    selected_augments: tuple[str, ...] = field(default_factory=tuple)
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    damage_to_champions: int = 0
    gold_earned: int = 0
    damage_taken: int = 0
    ally_heal_shield: int = 0
    cc_time_s: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "puuid_hash": self.puuid_hash,
            "team_id": int(self.team_id),
            "won": int(self.won),
            "hero_id": str(self.hero_id),
            "slot1_2_3_items": list(self.slot1_2_3_items),
            "final_items": list(self.final_items),
            "selected_augments": list(self.selected_augments),
            "kills": int(self.kills),
            "deaths": int(self.deaths),
            "assists": int(self.assists),
            "damage_to_champions": int(self.damage_to_champions),
            "gold_earned": int(self.gold_earned),
            "damage_taken": max(0, int(self.damage_taken)),
            "ally_heal_shield": max(0, int(self.ally_heal_shield)),
            "cc_time_s": max(0, int(self.cc_time_s)),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FlywheelPlayerRecord:
        return cls(
            puuid_hash=str(data.get("puuid_hash") or "").strip().lower(),
            team_id=_safe_int(data.get("team_id"), 0),
            won=1 if _safe_int(data.get("won"), 0) == 1 else 0,
            hero_id=str(data.get("hero_id") or "").strip(),
            slot1_2_3_items=tuple(str(x).strip() for x in (data.get("slot1_2_3_items") or []) if str(x).strip())[:3],
            final_items=tuple(str(x).strip() for x in (data.get("final_items") or []) if str(x).strip())[:7],
            selected_augments=tuple(str(x).strip() for x in (data.get("selected_augments") or []) if str(x).strip())[:6],
            kills=max(0, _safe_int(data.get("kills"), 0)),
            deaths=max(0, _safe_int(data.get("deaths"), 0)),
            assists=max(0, _safe_int(data.get("assists"), 0)),
            damage_to_champions=max(0, _safe_int(data.get("damage_to_champions"), 0)),
            gold_earned=max(0, _safe_int(data.get("gold_earned"), 0)),
            damage_taken=max(0, _safe_int(data.get("damage_taken"), 0)),
            ally_heal_shield=max(0, _safe_int(data.get("ally_heal_shield"), 0)),
            cc_time_s=max(0, _safe_int(data.get("cc_time_s"), 0)),
        )


@dataclass(frozen=True)
class LobbyPlayerPrior:
    """Zero-PII pre-game strength prior for one lobby participant."""

    puuid_hash: str
    rank_prior: int = 0
    aram_wr: float = 0.0
    aram_games: int = 0
    kda: float = 0.0
    hidden_history: bool = False
    premade_size: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "puuid_hash", str(self.puuid_hash or "").strip().lower())
        object.__setattr__(self, "rank_prior", _clamp_int(self.rank_prior, 0, 5000))
        object.__setattr__(self, "aram_wr", _clamp_float(self.aram_wr, 0.0, 1.0))
        object.__setattr__(self, "aram_games", _clamp_int(self.aram_games, 0, 100))
        object.__setattr__(self, "kda", _clamp_float(self.kda, 0.0, 100.0))
        object.__setattr__(self, "hidden_history", bool(self.hidden_history))
        object.__setattr__(self, "premade_size", _clamp_int(self.premade_size, 1, 5))

    def to_dict(self) -> dict[str, Any]:
        return {
            "puuid_hash": self.puuid_hash,
            "rank_prior": int(self.rank_prior),
            "aram_wr": float(self.aram_wr),
            "aram_games": int(self.aram_games),
            "kda": float(self.kda),
            "hidden_history": bool(self.hidden_history),
            "premade_size": int(self.premade_size),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LobbyPlayerPrior:
        return cls(
            puuid_hash=str(data.get("puuid_hash") or "").strip().lower(),
            rank_prior=_clamp_int(data.get("rank_prior"), 0, 5000),
            aram_wr=_clamp_float(data.get("aram_wr"), 0.0, 1.0),
            aram_games=_clamp_int(data.get("aram_games"), 0, 100),
            kda=_clamp_float(data.get("kda"), 0.0, 100.0),
            hidden_history=bool(data.get("hidden_history", False)),
            premade_size=_clamp_int(data.get("premade_size", 1), 1, 5),
        )


@dataclass(frozen=True)
class LobbyPriorSummary:
    """Aggregate zero-PII pre-game lobby strength prior summary."""

    scouted_count: int = 0
    rated_count: int = 0
    hidden_count: int = 0
    high_wr_player_count: int = 0
    high_rank_player_count: int = 0
    apex_rank_player_count: int = 0
    mean_aram_wr: float = 0.0
    mean_aram_games: float = 0.0
    mean_rank_prior: float = 0.0
    mean_scout_rating: float = 0.0
    team100_mean_scout_rating: float = 0.0
    team200_mean_scout_rating: float = 0.0
    per_player_priors: tuple[LobbyPlayerPrior, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "scouted_count", _clamp_int(self.scouted_count, 0, 10))
        object.__setattr__(self, "rated_count", _clamp_int(self.rated_count, 0, 10))
        object.__setattr__(self, "hidden_count", _clamp_int(self.hidden_count, 0, 10))
        object.__setattr__(self, "high_wr_player_count", _clamp_int(self.high_wr_player_count, 0, 10))
        object.__setattr__(self, "high_rank_player_count", _clamp_int(self.high_rank_player_count, 0, 10))
        object.__setattr__(self, "apex_rank_player_count", _clamp_int(self.apex_rank_player_count, 0, 10))
        object.__setattr__(self, "mean_aram_wr", _clamp_float(self.mean_aram_wr, 0.0, 1.0))
        object.__setattr__(self, "mean_aram_games", _clamp_float(self.mean_aram_games, 0.0, 100.0))
        object.__setattr__(self, "mean_rank_prior", _clamp_float(self.mean_rank_prior, 0.0, 5000.0))
        object.__setattr__(self, "mean_scout_rating", _clamp_float(self.mean_scout_rating, 0.0, 5000.0))
        object.__setattr__(self, "team100_mean_scout_rating", _clamp_float(self.team100_mean_scout_rating, 0.0, 5000.0))
        object.__setattr__(self, "team200_mean_scout_rating", _clamp_float(self.team200_mean_scout_rating, 0.0, 5000.0))
        normalized_priors: list[LobbyPlayerPrior] = []
        for entry in self.per_player_priors or ():
            if isinstance(entry, LobbyPlayerPrior):
                normalized_priors.append(entry)
            elif isinstance(entry, Mapping):
                normalized_priors.append(LobbyPlayerPrior.from_dict(entry))
            if len(normalized_priors) >= 10:
                break
        object.__setattr__(self, "per_player_priors", tuple(normalized_priors))

    def to_dict(self) -> dict[str, Any]:
        return {
            "scouted_count": int(self.scouted_count),
            "rated_count": int(self.rated_count),
            "hidden_count": int(self.hidden_count),
            "high_wr_player_count": int(self.high_wr_player_count),
            "high_rank_player_count": int(self.high_rank_player_count),
            "apex_rank_player_count": int(self.apex_rank_player_count),
            "mean_aram_wr": float(self.mean_aram_wr),
            "mean_aram_games": float(self.mean_aram_games),
            "mean_rank_prior": float(self.mean_rank_prior),
            "mean_scout_rating": float(self.mean_scout_rating),
            "team100_mean_scout_rating": float(self.team100_mean_scout_rating),
            "team200_mean_scout_rating": float(self.team200_mean_scout_rating),
            "per_player_priors": [p.to_dict() for p in self.per_player_priors[:10]],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LobbyPriorSummary:
        raw_priors = data.get("per_player_priors")
        if not isinstance(raw_priors, (list, tuple)):
            raw_priors = ()
        priors = tuple(
            LobbyPlayerPrior.from_dict(p)
            for p in raw_priors
            if isinstance(p, Mapping)
        )[:10]
        return cls(
            scouted_count=_clamp_int(data.get("scouted_count"), 0, 10),
            rated_count=_clamp_int(data.get("rated_count"), 0, 10),
            hidden_count=_clamp_int(data.get("hidden_count"), 0, 10),
            high_wr_player_count=_clamp_int(data.get("high_wr_player_count"), 0, 10),
            high_rank_player_count=_clamp_int(data.get("high_rank_player_count"), 0, 10),
            apex_rank_player_count=_clamp_int(data.get("apex_rank_player_count"), 0, 10),
            mean_aram_wr=_clamp_float(data.get("mean_aram_wr"), 0.0, 1.0),
            mean_aram_games=_clamp_float(data.get("mean_aram_games"), 0.0, 100.0),
            mean_rank_prior=_clamp_float(data.get("mean_rank_prior"), 0.0, 5000.0),
            mean_scout_rating=_clamp_float(data.get("mean_scout_rating"), 0.0, 5000.0),
            team100_mean_scout_rating=_clamp_float(data.get("team100_mean_scout_rating"), 0.0, 5000.0),
            team200_mean_scout_rating=_clamp_float(data.get("team200_mean_scout_rating"), 0.0, 5000.0),
            per_player_priors=priors,
        )


def build_lobby_prior_from_scout(
    snapshot: Any,
    *,
    salt: str = DEFAULT_PUUID_HASH_SALT,
) -> LobbyPriorSummary | None:
    """Extract a zero-PII aggregate and per-player pre-game strength prior from a LobbyScout snapshot."""
    if snapshot is None:
        return None
    my_team = tuple(getattr(snapshot, "my_team", ()) or ())
    enemy_team = tuple(getattr(snapshot, "enemy_team", ()) or ())
    cards = list(my_team) + list(enemy_team)
    if not cards:
        return None

    rated_count = 0
    hidden_count = 0
    high_wr_player_count = 0
    high_rank_player_count = 0
    apex_rank_player_count = 0

    wr_values: list[float] = []
    games_values: list[int] = []
    rank_prior_values: list[int] = []
    rated_scores: list[float] = []
    team100_scores: list[float] = []
    team200_scores: list[float] = []

    seen_hashes: set[str] = set()
    per_player_priors: list[LobbyPlayerPrior] = []
    group_counts: dict[tuple[int, str], int] = {}
    for card in cards:
        if card is None:
            continue
        team_str = str(getattr(card, "team", "") or "").strip().upper()
        team_id = 200 if team_str == "CHAOS" else 100
        grp = str(getattr(card, "premade_group", "") or "").strip()
        if grp:
            group_counts[(team_id, grp)] = group_counts.get((team_id, grp), 0) + 1

    for card in cards:
        if card is None:
            continue
        team_str = str(getattr(card, "team", "") or "").strip().upper()
        team_id = 200 if team_str == "CHAOS" else 100

        hex_rating = _clamp_float(getattr(card, "hex_rating", 0), 0.0, 5000.0)
        is_unrated = bool(getattr(card, "is_unrated", False))
        is_rated = (not is_unrated) and hex_rating > 0.0

        rank_prior = _clamp_int(getattr(card, "rank_prior", 0), 0, 5000)
        aram_wr_raw = _clamp_float(getattr(card, "aram_wr", 0.0), 0.0, 1.0)
        aram_wr = round(aram_wr_raw, 4)
        aram_games = _clamp_int(getattr(card, "aram_games", 0), 0, 100)
        kda = round(_clamp_float(getattr(card, "kda", 0.0), 0.0, 100.0), 2)
        hidden_history = bool(getattr(card, "hidden_history", False))

        if is_rated:
            rated_count += 1
            rated_scores.append(hex_rating)
            if team_id == 200:
                team200_scores.append(hex_rating)
            else:
                team100_scores.append(hex_rating)
        if hidden_history:
            hidden_count += 1
        if aram_games >= 5 and aram_wr_raw >= 0.58:
            high_wr_player_count += 1
        if rank_prior >= 2850:
            high_rank_player_count += 1
        if rank_prior >= 3250:
            apex_rank_player_count += 1

        if aram_games > 0:
            wr_values.append(aram_wr)
        games_values.append(aram_games)
        if rank_prior > 0:
            rank_prior_values.append(rank_prior)

        raw_puuid = str(getattr(card, "puuid", "") or "").strip()
        if raw_puuid:
            puuid_hash = hash_puuid(raw_puuid, salt=salt)
            if puuid_hash not in seen_hashes and len(per_player_priors) < 10:
                seen_hashes.add(puuid_hash)
                grp = str(getattr(card, "premade_group", "") or "").strip()
                premade_size = _clamp_int(group_counts.get((team_id, grp), 1), 1, 5) if grp else 1
                per_player_priors.append(
                    LobbyPlayerPrior(
                        puuid_hash=puuid_hash,
                        rank_prior=rank_prior,
                        aram_wr=aram_wr,
                        aram_games=aram_games,
                        kda=kda,
                        hidden_history=hidden_history,
                        premade_size=premade_size,
                    )
                )

    if not games_values:
        return None

    return LobbyPriorSummary(
        scouted_count=min(10, len(games_values)),
        rated_count=min(10, rated_count),
        hidden_count=min(10, hidden_count),
        high_wr_player_count=min(10, high_wr_player_count),
        high_rank_player_count=min(10, high_rank_player_count),
        apex_rank_player_count=min(10, apex_rank_player_count),
        mean_aram_wr=round(sum(wr_values) / len(wr_values), 4) if wr_values else 0.0,
        mean_aram_games=round(sum(games_values) / len(games_values), 2),
        mean_rank_prior=round(sum(rank_prior_values) / len(rank_prior_values), 2) if rank_prior_values else 0.0,
        mean_scout_rating=round(sum(rated_scores) / len(rated_scores), 2) if rated_scores else 0.0,
        team100_mean_scout_rating=round(sum(team100_scores) / len(team100_scores), 2) if team100_scores else 0.0,
        team200_mean_scout_rating=round(sum(team200_scores) / len(team200_scores), 2) if team200_scores else 0.0,
        per_player_priors=tuple(per_player_priors),
    )


@dataclass(frozen=True)
class FlywheelMatchRecord:
    """Zero-PII 10-player match record shared by M3 telemetry upload and M4 seed crawler/Elo engine."""

    match_key: str
    game_id: int
    queue_id: int
    duration_s: int
    players: tuple[FlywheelPlayerRecord, ...]
    dataset_patch: str = ""
    played_at_ms: int = 0
    early_surrender: bool = False
    timeline_available: bool = False
    dataset_mode: str = "normal"
    lobby_prior: LobbyPriorSummary | None = None

    @property
    def winning_team_id(self) -> int:
        for p in self.players:
            if p.won == 1 and p.team_id in (100, 200):
                return p.team_id
        return 0

    def to_telemetry_payload(self) -> dict[str, Any]:
        """Serialize strictly to the M3/M4 server FlywheelMatchPayload wire contract (zero PII)."""
        payload: dict[str, Any] = {
            "match_key": self.match_key,
            "queue_id": int(self.queue_id),
            "duration_s": int(self.duration_s),
            "early_surrender": bool(self.early_surrender),
            "dataset_patch": self.dataset_patch,
            "dataset_mode": _normalize_dataset_mode(self.dataset_mode),
            "played_at_ms": int(self.played_at_ms),
            "participants": [p.to_dict() for p in self.players],
        }
        if self.lobby_prior is not None:
            payload["lobby_prior"] = self.lobby_prior.to_dict()
        return payload

    def to_dict(self) -> dict[str, Any]:
        payload = self.to_telemetry_payload()
        payload["game_id"] = int(self.game_id)
        payload["timeline_available"] = bool(self.timeline_available)
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FlywheelMatchRecord:
        raw_players = data.get("participants")
        if raw_players is None:
            raw_players = data.get("players") or []
        players = tuple(
            FlywheelPlayerRecord.from_dict(p)
            for p in raw_players
            if isinstance(p, Mapping)
        )
        raw_prior = data.get("lobby_prior")
        lobby_prior = (
            LobbyPriorSummary.from_dict(raw_prior)
            if isinstance(raw_prior, Mapping)
            else None
        )
        return cls(
            match_key=str(data.get("match_key") or "").strip(),
            game_id=max(0, _safe_int(data.get("game_id"), 0)),
            queue_id=max(0, _safe_int(data.get("queue_id"), 0)),
            duration_s=max(0, _safe_int(data.get("duration_s"), 0)),
            players=players,
            dataset_patch=str(data.get("dataset_patch") or "").strip(),
            played_at_ms=max(0, _safe_int(data.get("played_at_ms"), 0)),
            early_surrender=bool(data.get("early_surrender", False)),
            timeline_available=bool(data.get("timeline_available", any(bool(p.slot1_2_3_items) for p in players))),
            dataset_mode=_normalize_dataset_mode(data.get("dataset_mode")),
            lobby_prior=lobby_prior,
        )


def validate_flywheel_match(match: FlywheelMatchRecord) -> tuple[bool, str]:
    """Validate queue whitelist, minimum duration, 5v5 structure, outcome consistency, and Zero-PII."""
    if not match.match_key or len(match.match_key) > 128:
        return False, "invalid_match_key"
    if match.queue_id not in MAYHEM_VALID_QUEUE_IDS:
        return False, f"unsupported_queue_id:{match.queue_id}"
    if match.early_surrender:
        return False, "early_surrender"
    if match.duration_s < MIN_VALID_DURATION_S:
        return False, f"duration_too_short:{match.duration_s}"
    if match.duration_s > MAX_VALID_DURATION_S:
        return False, f"duration_too_long:{match.duration_s}"
    if len(match.players) != 10:
        return False, f"invalid_player_count:{len(match.players)}"

    team100: list[FlywheelPlayerRecord] = []
    team200: list[FlywheelPlayerRecord] = []
    seen_hashes: set[str] = set()

    for p in match.players:
        if not is_valid_puuid_hash(p.puuid_hash):
            return False, "invalid_or_raw_puuid_hash"
        if p.puuid_hash in seen_hashes:
            return False, "duplicate_puuid_hash"
        seen_hashes.add(p.puuid_hash)
        if p.team_id == 100:
            team100.append(p)
        elif p.team_id == 200:
            team200.append(p)
        else:
            return False, f"invalid_team_id:{p.team_id}"
        if p.won not in (0, 1):
            return False, "invalid_won_flag"
        if not p.hero_id:
            return False, "missing_hero_id"

    if len(team100) != 5 or len(team200) != 5:
        return False, f"unbalanced_teams:{len(team100)}v{len(team200)}"

    w100 = {p.won for p in team100}
    w200 = {p.won for p in team200}
    if len(w100) != 1 or len(w200) != 1:
        return False, "inconsistent_team_outcome"
    if next(iter(w100)) == next(iter(w200)):
        return False, "both_teams_same_outcome"

    return True, "ok"


def _extract_augments_from_participant(participant: Mapping[str, Any], stats: Mapping[str, Any]) -> tuple[str, ...]:
    found: list[str] = []
    seen: set[str] = set()

    def _push(raw_v: Any) -> None:
        if isinstance(raw_v, Mapping):
            aid = _safe_int(raw_v.get("id") or raw_v.get("augmentId"), 0)
        else:
            aid = _safe_int(raw_v, 0)
        if aid > 0:
            s = str(aid)
            if s not in seen:
                seen.add(s)
                found.append(s)

    for container in (stats, participant):
        for key in _AUGMENT_KEYS:
            if key in container:
                _push(container.get(key))
        for list_key in _AUGMENT_LIST_KEYS:
            raw_list = container.get(list_key)
            if isinstance(raw_list, (list, tuple)):
                for entry in raw_list:
                    _push(entry)
    return tuple(found[:6])


def _extract_final_items_from_stats(stats: Mapping[str, Any]) -> tuple[str, ...]:
    out: list[str] = []
    for slot in range(6):
        raw_v = stats.get(f"item{slot}")
        if raw_v is None:
            raw_v = stats.get(f"ITEM{slot}")
        cid = canonicalize_item_id(raw_v)
        if cid:
            out.append(cid)
    return tuple(out)


def _index_eog_fallback_augments(eog_snapshot: Mapping[str, Any] | None) -> dict[tuple[int, str], tuple[str, ...]]:
    """Index unique (team_id, hero_id) -> augments_probed from EOG snapshot as fallback when game detail omits them."""
    if not isinstance(eog_snapshot, Mapping):
        return {}
    all_players = eog_snapshot.get("all_players_final")
    if not isinstance(all_players, list):
        return {}
    counts: dict[tuple[int, str], int] = {}
    augs_map: dict[tuple[int, str], tuple[str, ...]] = {}
    for entry in all_players:
        if not isinstance(entry, Mapping):
            continue
        tid = _safe_int(entry.get("team_id"), 0)
        hid = str(entry.get("hero_id") or "").strip()
        if tid not in (100, 200) or not hid:
            continue
        key = (tid, hid)
        counts[key] = counts.get(key, 0) + 1
        raw_augs = entry.get("augments_probed") or ()
        cleaned = tuple(str(_safe_int(a, 0)) for a in raw_augs if _safe_int(a, 0) > 0)[:6]
        if cleaned:
            augs_map[key] = cleaned
    return {k: v for k, v in augs_map.items() if counts.get(k, 0) == 1}


def extract_flywheel_match_from_lcu(
    game_detail: Mapping[str, Any],
    *,
    timeline: Mapping[str, Any] | None = None,
    eog_snapshot: Mapping[str, Any] | None = None,
    catalog: CompletedItemCatalog | None = None,
    salt: str = DEFAULT_PUUID_HASH_SALT,
    platform_id: str = "",
    dataset_mode: str = "normal",
    lobby_prior: LobbyPriorSummary | None = None,
    live_slot_fallback: Mapping[tuple[int, str], Sequence[str]] | None = None,
) -> tuple[FlywheelMatchRecord | None, str]:
    """Convert raw read-only LCU /games/{id} + /game-timelines/{id} payloads into a validated Zero-PII record.

    Returns `(record, "ok")` on valid ARAM: Mayhem match, or `(None, reason)` if filtered/invalid.
    """
    if not isinstance(game_detail, Mapping):
        return None, "invalid_game_detail"

    game_id = max(0, _safe_int(game_detail.get("gameId"), 0))
    if game_id <= 0:
        return None, "missing_game_id"

    queue_id = max(0, _safe_int(game_detail.get("queueId"), 0))
    if queue_id not in MAYHEM_VALID_QUEUE_IDS:
        return None, f"unsupported_queue_id:{queue_id}"

    dur = max(0, _safe_int(game_detail.get("gameDuration"), 0))
    if dur > 86400:
        dur //= 1000
    if dur < MIN_VALID_DURATION_S:
        return None, f"duration_too_short:{dur}"

    early_surrender = bool(game_detail.get("gameEndedInEarlySurrender", False))
    if not early_surrender and isinstance(eog_snapshot, Mapping):
        early_surrender = bool(eog_snapshot.get("game_ended_in_early_surrender", False))

    # Map participantId -> raw PUUID (strictly hashed immediately; never stored in output)
    pid_to_raw_puuid: dict[int, str] = {}
    for ident in game_detail.get("participantIdentities") or []:
        if not isinstance(ident, Mapping):
            continue
        pid = _safe_int(ident.get("participantId"), 0)
        player_obj = ident.get("player")
        raw_puuid = ""
        if isinstance(player_obj, Mapping):
            raw_puuid = str(player_obj.get("puuid") or "").strip()
            if not raw_puuid:
                sid = _safe_int(player_obj.get("summonerId"), 0)
                if sid > 0:
                    raw_puuid = f"sid:{sid}"
        if pid > 0 and raw_puuid:
            pid_to_raw_puuid[pid] = raw_puuid

    cat = catalog or CompletedItemCatalog.default()
    # Optional timeline Slot 1/2/3 reconstruction (strictly empty tuple when timeline unavailable)
    slot_seqs = reconstruct_slot_sequences_from_timeline(timeline, catalog=cat) if timeline else {}
    eog_aug_fallback = _index_eog_fallback_augments(eog_snapshot)

    # Team-level win fallback from `teams` array
    team_win_map: dict[int, int] = {}
    for team in game_detail.get("teams") or []:
        if not isinstance(team, Mapping):
            continue
        tid = _safe_int(team.get("teamId"), 0)
        win_val = team.get("win")
        if tid in (100, 200) and win_val is not None:
            if isinstance(win_val, bool):
                team_win_map[tid] = 1 if win_val else 0
            else:
                team_win_map[tid] = 1 if str(win_val).strip().lower() in ("win", "true", "1") else 0

    players: list[FlywheelPlayerRecord] = []
    for part in game_detail.get("participants") or []:
        if not isinstance(part, Mapping):
            continue
        pid = _safe_int(part.get("participantId"), 0)
        team_id = _safe_int(part.get("teamId"), 0)
        champ_id = _safe_int(part.get("championId"), 0)
        stats = part.get("stats") if isinstance(part.get("stats"), Mapping) else {}

        if stats.get("gameEndedInEarlySurrender") or stats.get("GAME_ENDED_IN_EARLY_SURRENDER"):
            early_surrender = True

        raw_puuid = pid_to_raw_puuid.get(pid) or str(part.get("puuid") or "").strip()
        if not raw_puuid:
            return None, f"missing_puuid_for_participant:{pid}"

        if "win" in stats:
            won = 1 if bool(stats.get("win")) else 0
        elif "WIN" in stats:
            won = 1 if _safe_int(stats.get("WIN"), 0) > 0 else 0
        elif team_id in team_win_map:
            won = team_win_map[team_id]
        else:
            return None, f"missing_win_flag_for_participant:{pid}"

        augs = _extract_augments_from_participant(part, stats)
        if not augs and (team_id, str(champ_id)) in eog_aug_fallback:
            augs = eog_aug_fallback[(team_id, str(champ_id))]

        seq = slot_seqs.get(pid)
        slot_items = seq.slot1_2_3_items if seq is not None else ()
        if not slot_items and isinstance(live_slot_fallback, Mapping) and champ_id > 0:
            fb_raw = live_slot_fallback.get((team_id, str(champ_id)))
            if fb_raw:
                cleaned_fb: list[str] = []
                for iid in fb_raw:
                    cid = canonicalize_item_id(iid)
                    if cid and cid not in cleaned_fb and cat.is_completed_legendary(cid):
                        cleaned_fb.append(cid)
                    if len(cleaned_fb) >= 3:
                        break
                slot_items = tuple(cleaned_fb)

        heals_on_allies = max(
            0,
            _safe_int(stats.get("totalHealsOnTeammates", stats.get("TOTAL_HEALS_ON_TEAMMATES")), 0),
        )
        shields_on_allies = max(
            0,
            _safe_int(
                stats.get("totalDamageShieldedOnTeammates", stats.get("TOTAL_DAMAGE_SHIELDED_ON_TEAMMATES")),
                0,
            ),
        )

        players.append(
            FlywheelPlayerRecord(
                puuid_hash=hash_puuid(raw_puuid, salt=salt),
                team_id=team_id,
                won=won,
                hero_id=str(champ_id) if champ_id > 0 else "",
                slot1_2_3_items=slot_items,
                final_items=_extract_final_items_from_stats(stats),
                selected_augments=augs,
                kills=max(0, _safe_int(stats.get("kills", stats.get("CHAMPIONS_KILLED")), 0)),
                deaths=max(0, _safe_int(stats.get("deaths", stats.get("NUM_DEATHS")), 0)),
                assists=max(0, _safe_int(stats.get("assists", stats.get("ASSISTS")), 0)),
                damage_to_champions=max(
                    0,
                    _safe_int(
                        stats.get("totalDamageDealtToChampions", stats.get("TOTAL_DAMAGE_DEALT_TO_CHAMPIONS")),
                        0,
                    ),
                ),
                gold_earned=max(0, _safe_int(stats.get("goldEarned", stats.get("GOLD_EARNED")), 0)),
                damage_taken=max(
                    0,
                    _safe_int(stats.get("totalDamageTaken", stats.get("TOTAL_DAMAGE_TAKEN")), 0),
                ),
                ally_heal_shield=heals_on_allies + shields_on_allies,
                cc_time_s=max(
                    0,
                    _safe_int(stats.get("timeCCingOthers", stats.get("TIME_CCING_OTHERS")), 0),
                ),
            )
        )

    if early_surrender:
        return None, "early_surrender"

    resolved_platform = platform_id or str(game_detail.get("platformId") or "cn")
    played_at_ms = max(0, _safe_int(game_detail.get("gameCreation"), 0))
    if 0 < played_at_ms < 10_000_000_000:
        played_at_ms *= 1000

    resolved_prior = (
        lobby_prior
        if isinstance(lobby_prior, LobbyPriorSummary)
        else (LobbyPriorSummary.from_dict(lobby_prior) if isinstance(lobby_prior, Mapping) else None)
    )
    record = FlywheelMatchRecord(
        match_key=build_match_key(game_id, platform_id=resolved_platform, queue_id=queue_id),
        game_id=game_id,
        queue_id=queue_id,
        duration_s=dur,
        players=tuple(players),
        dataset_patch=normalize_patch_version(game_detail.get("gameVersion")),
        played_at_ms=played_at_ms,
        early_surrender=False,
        timeline_available=bool(slot_seqs),
        dataset_mode=_normalize_dataset_mode(dataset_mode),
        lobby_prior=resolved_prior,
    )
    ok, reason = validate_flywheel_match(record)
    if not ok:
        return None, reason
    return record, "ok"
