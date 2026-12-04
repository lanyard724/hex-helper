"""Client tests for v1.5.6 M3-A read-only LCU flywheel extraction and graceful degradation."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

from hex_helper.app import HexHelperController
from hex_helper.data.provider import ItemStaticInfo
from hex_helper.game.lcu_client import LcuClient


def _make_10p_lcu_game_detail(
    *,
    game_id: int = 88001,
    queue_id: int = 2400,
    duration_s: int = 960,
) -> dict[str, Any]:
    identities = []
    participants = []
    for idx in range(10):
        pid = idx + 1
        team_id = 100 if idx < 5 else 200
        won = team_id == 100
        identities.append(
            {
                "participantId": pid,
                "player": {
                    "puuid": f"raw-secret-puuid-player-{pid}",
                    "summonerName": f"SecretPlayerName_{pid}",
                    "gameName": f"RiotId_{pid}",
                    "tagLine": "CN1",
                },
            }
        )
        participants.append(
            {
                "participantId": pid,
                "teamId": team_id,
                "championId": 100 + pid,
                "stats": {
                    "win": won,
                    "item0": 6655,
                    "item1": 4645,
                    "item2": 3089,
                    "playerAugment0": 1002,
                    "playerAugment1": 1315,
                    "kills": 8,
                    "deaths": 4,
                    "assists": 12,
                },
            }
        )
    return {
        "gameId": game_id,
        "queueId": queue_id,
        "gameDuration": duration_s,
        "gameCreation": 1_764_500_000_000,
        "gameVersion": "16.23.123.4567",
        "platformId": "HN1",
        "participantIdentities": identities,
        "participants": participants,
    }


def _make_10p_lcu_timeline() -> dict[str, Any]:
    # Participant 1 buys 6655 -> 3020(boots) -> 4645 -> mistakenly buys & undoes 3157 -> buys 3089
    events = [
        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 6655, "timestamp": 120_000},
        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 3020, "timestamp": 200_000},
        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 4645, "timestamp": 360_000},
        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 3157, "timestamp": 500_000},
        {"type": "ITEM_UNDO", "participantId": 1, "beforeId": 3157, "afterId": 0, "timestamp": 502_000},
        {"type": "ITEM_PURCHASED", "participantId": 1, "itemId": 3089, "timestamp": 620_000},
    ]
    return {"frames": [{"events": events}]}


def _make_light_controller(*, telemetry_enabled: bool = True, lcu: Any = None, cloud_client: Any = None) -> Any:
    ctrl = object.__new__(HexHelperController)
    ctrl.cfg = SimpleNamespace(telemetry_enabled=telemetry_enabled)
    ctrl.store = SimpleNamespace(
        static=SimpleNamespace(
            items={
                "6655": ItemStaticInfo("6655", "卢登的回声", 2750, ("SpellDamage",), {}, "", "complete_equipment"),
                "4645": ItemStaticInfo("4645", "影焰", 3200, ("SpellDamage",), {}, "", "complete_equipment"),
                "3089": ItemStaticInfo("3089", "灭世者的死亡之帽", 3600, ("SpellDamage",), {}, "", "complete_equipment"),
                "3157": ItemStaticInfo("3157", "中娅沙漏", 3250, ("SpellDamage",), {}, "", "complete_equipment"),
                "3020": ItemStaticInfo("3020", "法师之靴", 1100, ("Boots",), {}, "", "boots"),
            }
        ),
        descriptor=SimpleNamespace(patch="16.23", mode="normal"),
        active_match_mode="normal",
        get_hero=lambda _hid: SimpleNamespace(name="阿狸"),
    )
    ctrl.sm = SimpleNamespace(selected_augments=["1002", "1315"])
    ctrl.detector = None
    ctrl._vision_worker = None
    ctrl._match_max_game_time_s = 960.0
    ctrl._match_last_hero_id = "103"
    ctrl._match_last_hero_name = "阿狸"
    ctrl._match_last_my_items = ("6655", "4645")
    ctrl._match_is_first_prismatic = False
    ctrl._active_hero_id = lambda: "103"
    ctrl._active_match_key = "match-secret-local-key"
    ctrl.ai_recommended_item_ids_shown = {"6655", "4645"}
    ctrl.user_swapped_this_match = 0
    ctrl.ai_calls_this_match = 1
    ctrl._match_telemetry_sent_key = ""
    ctrl.lcu = lcu
    ctrl.cloud_client = cloud_client
    return ctrl


def test_lcu_client_readonly_match_and_timeline_endpoints() -> None:
    calls: list[str] = []
    client = LcuClient()
    client._get_json = lambda path, timeout=1.5: (calls.append(path) or {"ok": True, "path": path})  # type: ignore[method-assign]

    assert client.get_match_history_game_detail(0) is None
    assert client.get_match_history_game_timeline(-5) is None
    assert calls == []

    detail = client.get_match_history_game_detail(987654321)
    timeline = client.get_match_history_game_timeline(987654321)
    assert detail == {"ok": True, "path": "/lol-match-history/v1/games/987654321"}
    assert timeline == {"ok": True, "path": "/lol-match-history/v1/game-timelines/987654321"}


def test_controller_flywheel_collection_zero_pii_and_submission() -> None:
    submitted: list[dict[str, Any]] = []
    done = threading.Event()

    class _MockLcu:
        def __init__(self) -> None:
            self.detail_calls: list[int] = []
            self.timeline_calls: list[int] = []

        def get_match_history_game_detail(self, gid: int) -> dict[str, Any]:
            self.detail_calls.append(gid)
            return _make_10p_lcu_game_detail(game_id=gid, queue_id=2400, duration_s=960)

        def get_match_history_game_timeline(self, gid: int) -> dict[str, Any]:
            self.timeline_calls.append(gid)
            return _make_10p_lcu_timeline()

    class _MockCloud:
        def submit_match_telemetry(self, payload: dict[str, Any]) -> bool:
            submitted.append(payload)
            done.set()
            return True

    lcu = _MockLcu()
    cloud = _MockCloud()
    ctrl = _make_light_controller(telemetry_enabled=True, lcu=lcu, cloud_client=cloud)

    assert ctrl._maybe_submit_match_telemetry(won=1, game_id=88001, queue_id=2400) is True
    assert done.wait(timeout=3.0)
    assert len(submitted) == 1
    assert lcu.detail_calls == [88001]
    assert lcu.timeline_calls == [88001]

    rec = submitted[0]
    assert rec["queue_id"] == 2400
    fw = rec.get("flywheel_match")
    assert isinstance(fw, dict)
    assert fw["match_key"] == "hn1:2400:88001"
    assert len(fw["participants"]) == 10
    # P1 reconstructed slot order excludes boots (3020) and undone item (3157)
    assert fw["participants"][0]["slot1_2_3_items"] == ["6655", "4645", "3089"]

    serialized = json.dumps(rec, ensure_ascii=False)
    assert "raw-secret-puuid-player" not in serialized
    assert "SecretPlayerName_" not in serialized
    assert "RiotId_" not in serialized


def test_controller_flywheel_filters_450_short_disabled_and_lcu_errors() -> None:
    class _SpyLcu:
        def __init__(self, *, fail: bool = False) -> None:
            self.fail = fail
            self.calls = 0

        def get_match_history_game_detail(self, _gid: int) -> dict[str, Any] | None:
            self.calls += 1
            if self.fail:
                raise RuntimeError("LCU timeout")
            return _make_10p_lcu_game_detail()

        def get_match_history_game_timeline(self, _gid: int) -> dict[str, Any] | None:
            return None

    # 1. Classic ARAM (queue 450) skips LCU flywheel extraction completely
    lcu_skip = _SpyLcu()
    ctrl_450 = _make_light_controller(telemetry_enabled=True, lcu=lcu_skip, cloud_client=object())
    assert ctrl_450._collect_flywheel_match_payload(game_id=88002, queue_id=450, duration_s=900) is None
    assert lcu_skip.calls == 0

    # 2. Short duration (<300s) skips LCU flywheel extraction
    assert ctrl_450._collect_flywheel_match_payload(game_id=88002, queue_id=2400, duration_s=240) is None
    assert lcu_skip.calls == 0

    # 3. Telemetry disabled returns False & never uploads
    ctrl_off = _make_light_controller(telemetry_enabled=False, lcu=lcu_skip, cloud_client=object())
    assert ctrl_off._maybe_submit_match_telemetry(won=1, game_id=88002, queue_id=2400) is False
    assert ctrl_off._collect_flywheel_match_payload(game_id=88002, queue_id=2400, duration_s=900) is None

    # 4. LCU exception degrades cleanly to basic telemetry upload without flywheel_match
    submitted: list[dict[str, Any]] = []
    done = threading.Event()

    class _MockCloud:
        def submit_match_telemetry(self, payload: dict[str, Any]) -> bool:
            submitted.append(payload)
            done.set()
            return True

    ctrl_err = _make_light_controller(telemetry_enabled=True, lcu=_SpyLcu(fail=True), cloud_client=_MockCloud())
    assert ctrl_err._maybe_submit_match_telemetry(won=0, game_id=88003, queue_id=2400) is True
    assert done.wait(timeout=3.0)
    assert len(submitted) == 1
    assert "flywheel_match" not in submitted[0]


def test_controller_flywheel_syncs_first_prismatic_mode_and_lobby_prior_before_reset() -> None:
    submitted: list[dict[str, Any]] = []
    done = threading.Event()
    gate = threading.Event()

    class _DelayedLcu:
        def get_match_history_game_detail(self, gid: int) -> dict[str, Any]:
            assert gate.wait(timeout=2.0)
            return _make_10p_lcu_game_detail(game_id=gid, queue_id=2400, duration_s=960)

        def get_match_history_game_timeline(self, _gid: int) -> dict[str, Any]:
            return _make_10p_lcu_timeline()

    class _MockCloud:
        def submit_match_telemetry(self, payload: dict[str, Any]) -> bool:
            submitted.append(payload)
            done.set()
            return True

    ctrl = _make_light_controller(telemetry_enabled=True, lcu=_DelayedLcu(), cloud_client=_MockCloud())
    ctrl.cfg.data_band_mode = "blended"
    ctrl._current_data_band_mode = lambda: str(ctrl.cfg.data_band_mode or "all")  # type: ignore[method-assign]
    ctrl._match_is_first_prismatic = True

    my_team = [
        SimpleNamespace(
            team="ORDER",
            puuid=f"raw-secret-puuid-player-{i}",
            summoner_name=f"SecretPlayerName_{i}",
            hex_rating=3400 + i * 25,
            is_unrated=False,
            rank_prior=3100 + i * 20,
            aram_wr=0.58 + i * 0.01,
            aram_games=18,
            kda=3.2,
            hidden_history=False,
        )
        for i in range(1, 6)
    ]
    enemy_team = [
        SimpleNamespace(
            team="CHAOS",
            puuid=f"raw-secret-puuid-player-{i}",
            summoner_name=f"SecretPlayerName_{i}",
            hex_rating=3200 + i * 15,
            is_unrated=False,
            rank_prior=2900 + i * 15,
            aram_wr=0.52,
            aram_games=14,
            kda=2.5,
            hidden_history=(i == 10),
        )
        for i in range(6, 11)
    ]
    ctrl._lobby_scout = SimpleNamespace(my_team=tuple(my_team), enemy_team=tuple(enemy_team))

    assert ctrl._maybe_submit_match_telemetry(won=1, game_id=88099, queue_id=2400) is True
    # Simulate synchronous post-match cleanup immediately after _maybe_submit_match_telemetry returns (app.py L8531)
    ctrl._lobby_scout = None
    gate.set()

    assert done.wait(timeout=3.0)
    assert len(submitted) == 1
    rec = submitted[0]
    assert rec["dataset_mode"] == "first-prismatic"
    assert rec["is_first_prismatic"] is True
    assert rec["data_band_mode"] == "blended"
    assert rec["overlay_version"] == ""

    fw = rec["flywheel_match"]
    assert fw["dataset_mode"] == "first-prismatic"
    prior = fw.get("lobby_prior")
    assert isinstance(prior, dict)
    assert prior["scouted_count"] == 10
    assert prior["hidden_count"] == 1
    assert len(prior["per_player_priors"]) == 10

    serialized = json.dumps(rec, ensure_ascii=False)
    assert "raw-secret-puuid-player" not in serialized
    assert "SecretPlayerName_" not in serialized
