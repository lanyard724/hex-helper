"""Tests for v1.5.8 client flywheel protocol extension and LobbyScout zero-PII strength prior extraction."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_ROOT = REPO_ROOT / "server"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from hex_server.elo_store import (  # noqa: E402
    FlywheelMatchPayload,
    LobbyPlayerPriorPayload,
    LobbyPriorPayload,
)

from hex_helper.aram_elo.protocol import (  # noqa: E402
    DEFAULT_PUUID_HASH_SALT,
    FlywheelMatchRecord,
    FlywheelPlayerRecord,
    LobbyPlayerPrior,
    LobbyPriorSummary,
    build_lobby_prior_from_scout,
    extract_flywheel_match_from_lcu,
    hash_puuid,
    is_valid_puuid_hash,
)
from hex_helper.game.lobby_scout import (  # noqa: E402
    LobbyScoutSnapshot,
    PlayerScoutCard,
    scout_lobby_readonly,
)


class _Mock10PlayerLcu:
    def __init__(self, *, current_puuid: str = "raw-p-0") -> None:
        self.current_puuid = current_puuid
        self.calls: list[str] = []
        self._ranks: dict[str, dict[str, Any] | None] = {
            "raw-p-0": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "MASTER", "division": "I"}}},
            "raw-p-1": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "DIAMOND", "division": "I"}}},
            "raw-p-2": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "PLATINUM", "division": "II"}}},
            "raw-p-3": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "GOLD", "division": "II"}}},
            "raw-p-4": None,
            "raw-e-0": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "CHALLENGER", "division": "I"}}},
            "raw-e-1": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "DIAMOND", "division": "IV"}}},
            "raw-e-2": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "EMERALD", "division": "IV"}}},
            "raw-e-3": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "SILVER", "division": "I"}}},
            "raw-e-4": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "BRONZE", "division": "III"}}},
        }

    def get_current_summoner(self) -> dict[str, Any]:
        self.calls.append("current_summoner")
        return {"puuid": self.current_puuid}

    def get_gameflow_session(self) -> dict[str, Any]:
        self.calls.append("session")
        return {
            "gameData": {
                "teamOne": [
                    {"puuid": f"raw-p-{i}", "summonerName": f"AllySecretName_{i}", "championId": 100 + i}
                    for i in range(5)
                ],
                "teamTwo": [
                    {"puuid": f"raw-e-{i}", "summonerName": f"EnemySecretName_{i}", "championId": 200 + i}
                    for i in range(5)
                ],
            }
        }

    def get_ranked_stats(self, puuid: str) -> dict[str, Any] | None:
        self.calls.append(f"ranked:{puuid}")
        return self._ranks.get(puuid)

    def get_match_history(self, puuid: str, count: int = 15) -> list[dict[str, Any]]:
        self.calls.append(f"history:{puuid}")
        if puuid in ("raw-p-4", "raw-e-2"):
            return []  # Hidden history / zero games
        if puuid == "raw-p-3":
            # Only 4 games, 75% WR (<5 games -> not high_wr_player_count)
            return [
                {
                    "gameId": 9100 + i,
                    "queueId": 2400,
                    "participants": [{"stats": {"win": i < 3, "kills": 7, "deaths": 5, "assists": 12}}],
                }
                for i in range(4)
            ]
        wins = 8 if puuid in ("raw-p-0", "raw-e-0") else (6 if puuid == "raw-p-1" else 4)
        total = 10
        return [
            {
                "gameId": 8000 + i,
                "queueId": 2400,
                "participants": [{"stats": {"win": i < wins, "kills": 9, "deaths": 4, "assists": 13}}],
            }
            for i in range(total)
        ]


def _make_10p_lcu_game_detail(game_id: int = 99001) -> dict[str, Any]:
    identities: list[dict[str, Any]] = []
    participants: list[dict[str, Any]] = []
    for idx in range(10):
        pid = idx + 1
        team_id = 100 if idx < 5 else 200
        raw_puuid = f"raw-p-{idx}" if idx < 5 else f"raw-e-{idx - 5}"
        sname = f"AllySecretName_{idx}" if idx < 5 else f"EnemySecretName_{idx - 5}"
        identities.append(
            {
                "participantId": pid,
                "player": {
                    "puuid": raw_puuid,
                    "summonerName": sname,
                    "gameName": f"RiotNick_{idx}",
                    "tagLine": "CN1",
                },
            }
        )
        participants.append(
            {
                "participantId": pid,
                "teamId": team_id,
                "championId": (100 + idx) if idx < 5 else (200 + idx - 5),
                "stats": {
                    "win": team_id == 100,
                    "item0": 6655,
                    "item1": 4645,
                    "item2": 3089,
                    "playerAugment0": 1002,
                    "playerAugment1": 1315,
                    "kills": 10,
                    "deaths": 5,
                    "assists": 14,
                    "totalDamageDealtToChampions": 28000,
                    "goldEarned": 14800,
                },
            }
        )
    return {
        "gameId": game_id,
        "queueId": 2400,
        "gameDuration": 1080,
        "gameCreation": 1_764_500_000_000,
        "gameVersion": "16.23.456.7890",
        "platformId": "HN1",
        "participantIdentities": identities,
        "participants": participants,
    }


def test_player_scout_card_rank_prior_and_backward_compat() -> None:
    legacy_positional = PlayerScoutCard(
        "p1", "名", "120", "战争之影", "ORDER", 3500, "大师", 0.65, 10, 4.2, "", "", False, True
    )
    assert legacy_positional.is_unrated is False
    assert legacy_positional.rank_prior == 0

    lcu = _Mock10PlayerLcu(current_puuid="raw-p-0")
    snap = scout_lobby_readonly(lcu, store=None, my_puuid="raw-p-0", pace_s=0.0)  # type: ignore[arg-type]
    assert snap is not None
    assert isinstance(snap, LobbyScoutSnapshot)
    # Zero extra LCU requests: 1 session + 10 ranked + 10 match history
    assert lcu.calls.count("session") == 1
    assert sum(1 for c in lcu.calls if c.startswith("ranked:")) == 10
    assert sum(1 for c in lcu.calls if c.startswith("history:")) == 10
    assert len(lcu.calls) == 21

    by_puuid = {c.puuid: c for c in snap.my_team + snap.enemy_team}
    assert by_puuid["raw-p-0"].rank_prior == 3250
    assert by_puuid["raw-p-1"].rank_prior == 2910
    assert by_puuid["raw-p-2"].rank_prior == 2270
    assert by_puuid["raw-p-3"].rank_prior == 2020
    assert by_puuid["raw-p-4"].rank_prior == 0
    assert by_puuid["raw-e-0"].rank_prior == 3850
    assert by_puuid["raw-e-1"].rank_prior == 2790
    # Hidden history retains ranked tier base prior even when unrated in ARAM
    assert by_puuid["raw-e-2"].hidden_history is True
    assert by_puuid["raw-e-2"].is_unrated is True
    assert by_puuid["raw-e-2"].hex_rating == 0
    assert by_puuid["raw-e-2"].rank_prior == 2440


def test_build_lobby_prior_from_scout_counts_means_teams_and_zero_pii() -> None:
    assert build_lobby_prior_from_scout(None) is None
    assert build_lobby_prior_from_scout(SimpleNamespace(my_team=(), enemy_team=())) is None

    # Local player is on teamTwo (CHAOS) -> verify team == "CHAOS" maps to team200, "ORDER" to team100
    my_cards = (
        PlayerScoutCard("c-0", "NameC0", "1", "A", "CHAOS", 3400, "大师", 0.58, 5, 3.2, "", "", False, True, False, 3250),
        PlayerScoutCard("c-1", "NameC1", "2", "B", "CHAOS", 2600, "钻一", 0.75, 4, 4.0, "", "", False, False, False, 2850),
        PlayerScoutCard("c-2", "NameC2", "3", "C", "CHAOS", 0, "暂无评分", 0.0, 0, 0.0, "", "", True, False, True, 2849),
    )
    enemy_cards = (
        PlayerScoutCard("o-0", "NameO0", "4", "D", "ORDER", 3100, "钻一", 0.60, 10, 3.5, "", "", False, False, False, 3249),
        PlayerScoutCard("o-1", "NameO1", "5", "E", "ORDER", 0, "暂无评分", 0.0, 0, 0.0, "", "", False, False, True, 0),
    )
    snap = SimpleNamespace(my_team=my_cards, enemy_team=enemy_cards)
    summary = build_lobby_prior_from_scout(snap)
    assert summary is not None
    assert summary.scouted_count == 5
    assert summary.rated_count == 3
    assert summary.hidden_count == 1
    # Only c-0 (games=5, wr=0.58) and o-0 (games=10, wr=0.60) qualify; c-1 has games=4 < 5
    assert summary.high_wr_player_count == 2
    # c-0 (3250), c-1 (2850), o-0 (3249) qualify >= 2850; c-2 (2849) does not
    assert summary.high_rank_player_count == 3
    # Only c-0 (3250) qualifies >= 3250; o-0 (3249) does not
    assert summary.apex_rank_player_count == 1

    assert summary.mean_aram_wr == pytest.approx((0.58 + 0.75 + 0.60) / 3.0, abs=1e-4)
    assert summary.mean_aram_games == pytest.approx((5 + 4 + 0 + 10 + 0) / 5.0, abs=1e-4)
    assert summary.mean_rank_prior == pytest.approx((3250 + 2850 + 2849 + 3249) / 4.0, abs=1e-2)
    assert summary.mean_scout_rating == pytest.approx((3400 + 2600 + 3100) / 3.0, abs=1e-2)
    assert summary.team100_mean_scout_rating == pytest.approx(3100.0, abs=1e-2)
    assert summary.team200_mean_scout_rating == pytest.approx((3400 + 2600) / 2.0, abs=1e-2)

    assert len(summary.per_player_priors) == 5
    expected_hashes = {hash_puuid(c.puuid, salt=DEFAULT_PUUID_HASH_SALT) for c in my_cards + enemy_cards}
    assert {p.puuid_hash for p in summary.per_player_priors} == expected_hashes
    assert all(is_valid_puuid_hash(p.puuid_hash) for p in summary.per_player_priors)

    serialized = json.dumps(summary.to_dict(), ensure_ascii=False)
    for raw in ("c-0", "c-1", "c-2", "o-0", "o-1", "NameC0", "NameC1", "NameC2", "NameO0", "NameO1"):
        assert raw not in serialized

    # Missing aram_games / rank_prior / rated players fall back cleanly to 0.0
    all_empty = build_lobby_prior_from_scout(
        SimpleNamespace(
            my_team=(PlayerScoutCard("x1", "HiddenName", "1", "A", "ORDER", 0, "暂无评分", 0.5, 0, 0.0, "", "", True, False, True, 0),),
            enemy_team=(),
        )
    )
    assert all_empty is not None
    assert all_empty.mean_aram_wr == 0.0
    assert all_empty.mean_aram_games == 0.0
    assert all_empty.mean_rank_prior == 0.0
    assert all_empty.mean_scout_rating == 0.0
    assert all_empty.team100_mean_scout_rating == 0.0
    assert all_empty.team200_mean_scout_rating == 0.0


def test_lobby_prior_immutability_clamping_dedup_and_server_pydantic_parity() -> None:
    # Duplicate PUUIDs, empty PUUID, >10 cards, and dirty/out-of-range floats
    cards = [
        SimpleNamespace(
            puuid=" Dup-Puuid ",
            summoner_name="SecretA",
            team="ORDER",
            hex_rating=6200,
            aram_wr=1.7,
            aram_games=180,
            kda=250.0,
            hidden_history=False,
            is_unrated=False,
            rank_prior=5900,
        ),
        SimpleNamespace(
            puuid="dup-puuid",
            summoner_name="SecretDup",
            team="ORDER",
            hex_rating=-100,
            aram_wr=-0.5,
            aram_games=-3,
            kda=float("nan"),
            hidden_history=True,
            is_unrated=True,
            rank_prior=-20,
        ),
        SimpleNamespace(
            puuid="",
            summoner_name="EmptyPuuidSlot",
            team="CHAOS",
            hex_rating=2400,
            aram_wr=0.55,
            aram_games=8,
            kda=float("inf"),
            hidden_history=False,
            is_unrated=False,
            rank_prior=2200,
        ),
    ] + [
        SimpleNamespace(
            puuid=f"extra-player-{i}",
            summoner_name=f"ExtraSecret_{i}",
            team="CHAOS" if i % 2 else "ORDER",
            hex_rating=2300 + i * 20,
            aram_wr=0.52,
            aram_games=10,
            kda=2.5,
            hidden_history=False,
            is_unrated=False,
            rank_prior=2250,
        )
        for i in range(11)
    ]

    summary = build_lobby_prior_from_scout(SimpleNamespace(my_team=cards[:7], enemy_team=cards[7:]))
    assert summary is not None
    assert summary.scouted_count == 10
    assert len(summary.per_player_priors) == 10
    assert summary.per_player_priors[0].rank_prior == 5000
    assert summary.per_player_priors[0].aram_wr == 1.0
    assert summary.per_player_priors[0].aram_games == 100
    assert summary.per_player_priors[0].kda == 100.0
    assert summary.mean_aram_wr <= 1.0
    assert summary.mean_aram_games <= 100.0
    assert summary.mean_rank_prior <= 5000.0
    assert summary.mean_scout_rating <= 5000.0

    # Frozen immutability
    with pytest.raises(FrozenInstanceError):
        summary.scouted_count = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        summary.per_player_priors[0].rank_prior = 100  # type: ignore[misc]

    # Round-trip & server Pydantic validation
    restored = LobbyPriorSummary.from_dict(summary.to_dict())
    assert restored == summary
    server_prior = LobbyPriorPayload.model_validate(summary.to_dict())
    assert server_prior.scouted_count == 10
    assert len(server_prior.per_player_priors) == 10

    # Direct clamping via from_dict matches LobbyPlayerPriorPayload / LobbyPriorPayload bounds
    clamped_player = LobbyPlayerPrior.from_dict(
        {
            "puuid_hash": hash_puuid("clamp-test"),
            "rank_prior": 9999,
            "aram_wr": 2.5,
            "aram_games": 250,
            "kda": float("inf"),
            "hidden_history": True,
        }
    )
    LobbyPlayerPriorPayload.model_validate(clamped_player.to_dict())
    assert clamped_player.rank_prior == 5000
    assert clamped_player.aram_wr == 1.0
    assert clamped_player.aram_games == 100
    assert clamped_player.kda == 0.0

    clamped_summary = LobbyPriorSummary.from_dict(
        {
            "scouted_count": 99,
            "rated_count": -5,
            "mean_aram_wr": 3.0,
            "mean_aram_games": 500.0,
            "mean_rank_prior": 8000.0,
            "mean_scout_rating": float("nan"),
            "team100_mean_scout_rating": -50.0,
            "team200_mean_scout_rating": 6500.0,
            "per_player_priors": [clamped_player.to_dict() for _ in range(12)],
        }
    )
    LobbyPriorPayload.model_validate(clamped_summary.to_dict())
    assert clamped_summary.scouted_count == 10
    assert clamped_summary.rated_count == 0
    assert clamped_summary.mean_aram_wr == 1.0
    assert clamped_summary.mean_aram_games == 100.0
    assert clamped_summary.mean_rank_prior == 5000.0
    assert clamped_summary.mean_scout_rating == 0.0
    assert clamped_summary.team100_mean_scout_rating == 0.0
    assert clamped_summary.team200_mean_scout_rating == 5000.0
    assert len(clamped_summary.per_player_priors) == 10


def test_flywheel_match_record_and_lcu_extraction_server_parity() -> None:
    lcu = _Mock10PlayerLcu(current_puuid="raw-p-0")
    snap = scout_lobby_readonly(lcu, store=None, my_puuid="raw-p-0", pace_s=0.0)  # type: ignore[arg-type]
    assert snap is not None
    prior = build_lobby_prior_from_scout(snap)
    assert prior is not None

    rec, reason = extract_flywheel_match_from_lcu(
        _make_10p_lcu_game_detail(99001),
        dataset_mode="first-prismatic",
        lobby_prior=prior,
    )
    assert rec is not None and reason == "ok"
    assert rec.dataset_mode == "first-prismatic"
    assert rec.lobby_prior == prior

    payload = rec.to_telemetry_payload()
    assert payload["dataset_mode"] == "first-prismatic"
    assert payload["lobby_prior"] == prior.to_dict()

    # End-to-end compatibility with server FlywheelMatchPayload (extra="forbid")
    validated = FlywheelMatchPayload.model_validate(payload)
    assert validated.dataset_mode == "first-prismatic"
    assert validated.lobby_prior is not None
    assert validated.lobby_prior.scouted_count == 10

    serialized = json.dumps(payload, ensure_ascii=False)
    for i in range(5):
        assert f"raw-p-{i}" not in serialized
        assert f"raw-e-{i}" not in serialized
        assert f"AllySecretName_{i}" not in serialized
        assert f"EnemySecretName_{i}" not in serialized
        assert f"RiotNick_{i}" not in serialized

    # Round-trip to_dict / from_dict preserves dataset_mode and lobby_prior
    reloaded = FlywheelMatchRecord.from_dict(rec.to_dict())
    assert reloaded == rec

    # Legacy record without dataset_mode / lobby_prior defaults cleanly and omits lobby_prior in wire payload
    legacy_players = tuple(
        FlywheelPlayerRecord(
            puuid_hash=hash_puuid(f"leg-{i}"),
            team_id=100 if i < 5 else 200,
            won=1 if i < 5 else 0,
            hero_id=str(10 + i),
        )
        for i in range(10)
    )
    legacy_rec = FlywheelMatchRecord(
        match_key="cn:2400:99002",
        game_id=99002,
        queue_id=2400,
        duration_s=950,
        players=legacy_players,
        dataset_patch="16.23",
    )
    legacy_wire = legacy_rec.to_telemetry_payload()
    assert legacy_wire["dataset_mode"] == "normal"
    assert "lobby_prior" not in legacy_wire
    FlywheelMatchPayload.model_validate(legacy_wire)

    bad_mode_rec = FlywheelMatchRecord(
        match_key="cn:2400:99003",
        game_id=99003,
        queue_id=2400,
        duration_s=950,
        players=legacy_players,
        dataset_patch="16.23",
        dataset_mode="unexpected-mode",
    )
    assert bad_mode_rec.to_telemetry_payload()["dataset_mode"] == "normal"

    legacy_loaded = FlywheelMatchRecord.from_dict(
        {
            "match_key": "cn:2400:99004",
            "game_id": 99004,
            "queue_id": 2400,
            "duration_s": 950,
            "dataset_patch": "16.23",
            "participants": [p.to_dict() for p in legacy_players],
        }
    )
    assert legacy_loaded.dataset_mode == "normal"
    assert legacy_loaded.lobby_prior is None
