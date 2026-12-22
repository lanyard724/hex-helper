from __future__ import annotations

from pathlib import Path
import sys

SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.aram_elo.live_slot_tracker import LiveSlotOrderTracker
from hex_helper.aram_elo.protocol import (
    FlywheelPlayerRecord,
    LobbyPlayerPrior,
    build_lobby_prior_from_scout,
    extract_flywheel_match_from_lcu,
)
from hex_helper.aram_elo.timeline_items import (
    CompletedItemCatalog,
    reconstruct_slot_sequences_from_timeline,
)


def test_live_slot_tracker_records_order_and_rolls_back_quick_undo() -> None:
    cat = CompletedItemCatalog.default()
    tracker = LiveSlotOrderTracker(catalog=cat, undo_grace_s=25.0)
    tracker.observe_players([(100, "99", ("3802", "6655"))], game_time_s=180.0)
    tracker.observe_players([(100, "99", ("6655", "4645"))], game_time_s=195.0)
    # Undo 4645 within grace window (10s < 25s) and buy 3157 instead
    tracker.observe_players([(100, "99", ("6655", "3157"))], game_time_s=205.0)
    tracker.observe_players([(100, "99", ("6655", "3157", "3089"))], game_time_s=420.0)
    slot_map = tracker.export_slot1_2_3_map()
    assert slot_map[(100, "99")] == ("6655", "3157", "3089")


def test_timeline_reconstructor_accepts_nested_info_frames() -> None:
    payload = {
        "info": {
            "frames": [
                {
                    "events": [
                        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 6655, "timestamp": 120000},
                        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 4645, "timestamp": 360000},
                    ]
                }
            ]
        }
    }
    res = reconstruct_slot_sequences_from_timeline(payload, catalog=CompletedItemCatalog.default())
    assert res[1].slot1_2_3_items == ("6655", "4645")


def test_extract_flywheel_match_uses_live_fallback_and_combat_ext() -> None:
    participants = []
    identities = []
    for idx in range(1, 11):
        tid = 100 if idx <= 5 else 200
        hid = 90 + idx
        puuid = f"puuid-{idx}"
        identities.append({"participantId": idx, "player": {"puuid": puuid}})
        participants.append(
            {
                "participantId": idx,
                "teamId": tid,
                "championId": hid,
                "stats": {
                    "win": tid == 100,
                    "item0": 6655,
                    "item1": 4645,
                    "kills": 5,
                    "deaths": 3,
                    "assists": 10,
                    "totalDamageDealtToChampions": 18000,
                    "goldEarned": 12000,
                    "totalDamageTaken": 24000,
                    "totalHealsOnTeammates": 4200,
                    "totalDamageShieldedOnTeammates": 1800,
                    "timeCCingOthers": 36,
                    "playerAugment0": 1002,
                },
            }
        )
    detail = {
        "gameId": 99887766,
        "queueId": 2400,
        "gameDuration": 900,
        "gameVersion": "16.23.1",
        "platformId": "HN1",
        "participantIdentities": identities,
        "participants": participants,
    }
    rec, reason = extract_flywheel_match_from_lcu(
        detail,
        timeline=None,
        live_slot_fallback={(100, "91"): ("6655", "4645", "3089")},
    )
    assert reason == "ok" and rec is not None
    p1 = rec.players[0]
    assert p1.slot1_2_3_items == ("6655", "4645", "3089")
    assert p1.damage_taken == 24000
    assert p1.ally_heal_shield == 6000
    assert p1.cc_time_s == 36
    assert FlywheelPlayerRecord.from_dict(p1.to_dict()).damage_taken == 24000
    assert LobbyPlayerPrior.from_dict({"puuid_hash": "a" * 32, "premade_size": 4}).premade_size == 4


def test_live_slot_tracker_drops_ambiguous_same_team_duplicate_hero_and_premade_groups() -> None:
    from types import SimpleNamespace

    cat = CompletedItemCatalog.default()
    tracker = LiveSlotOrderTracker(catalog=cat)
    tracker.observe_players([(100, "99", ("6655",)), (100, "99", ("4645",))], game_time_s=200.0)
    assert (100, "99") not in tracker.export_slot1_2_3_map()

    snap = SimpleNamespace(
        my_team=[
            SimpleNamespace(team="ORDER", puuid="p1", hex_rating=2700, is_unrated=False, rank_prior=2400, aram_wr=0.58, aram_games=20, kda=3.4, hidden_history=False, premade_group="G1"),
            SimpleNamespace(team="ORDER", puuid="p2", hex_rating=2650, is_unrated=False, rank_prior=2350, aram_wr=0.55, aram_games=18, kda=3.1, hidden_history=False, premade_group="G1"),
            SimpleNamespace(team="ORDER", puuid="p3", hex_rating=2500, is_unrated=False, rank_prior=2200, aram_wr=0.50, aram_games=12, kda=2.8, hidden_history=False, premade_group=""),
        ],
        enemy_team=[],
    )
    prior = build_lobby_prior_from_scout(snap)
    assert prior is not None
    sizes = [lp.premade_size for lp in prior.per_player_priors]
    assert sizes == [2, 2, 1]
