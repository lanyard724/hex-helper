"""Unit tests for v1.5.8 Track 2D CN 2400 timeline read-only diagnostic probe."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from hex_helper.aram_elo.seed_crawler import (
    LcuMatchHistoryAdapter,
    inspect_cn_timeline_structure,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _build_minimal_game_detail(game_id: int, raw_puuid: str = "raw-probe-puuid-001") -> dict[str, Any]:
    return {
        "gameId": game_id,
        "queueId": 2400,
        "gameDuration": 1080,
        "participantIdentities": [
            {
                "participantId": 1,
                "player": {
                    "puuid": raw_puuid,
                    "gameName": "ProbeUser",
                    "tagLine": "CN1",
                },
            }
        ],
        "participants": [
            {
                "participantId": 1,
                "teamId": 100,
                "championId": 103,
                "stats": {
                    "win": True,
                    "playerAugment1": 1002,
                    "playerAugment2": 1045,
                },
            }
        ],
    }


def _load_cli_module() -> Any:
    script_path = PROJECT_ROOT / "scripts" / "run_m4_seed_pipeline.py"
    spec = importlib.util.spec_from_file_location("run_m4_seed_pipeline", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_inspect_cn_timeline_structure_unavailable_inputs() -> None:
    for bad_payload in (None, [], "not-a-dict", 42, {}, {"frames": None}, {"frames": "bad"}):
        res = inspect_cn_timeline_structure(bad_payload)
        assert res["verdict"] == "TIMELINE_UNAVAILABLE"
        assert res["ok"] is False
        assert res["frames_count"] == 0
        assert res["total_events"] == 0
        assert res["has_item_purchased"] is False
        assert res["has_item_undo"] is False
        assert res["has_item_sold"] is False
        assert res["item_event_types"] == []
        assert res["event_type_counts"] == {}
        assert res["sample_item_event_keys"] == []


def test_inspect_cn_timeline_structure_empty_on_cn_2400_and_no_item_events() -> None:
    empty_res = inspect_cn_timeline_structure({"frames": [{"events": []}]})
    assert empty_res["ok"] is True
    assert empty_res["verdict"] == "TIMELINE_EMPTY_ON_CN_2400"
    assert empty_res["frames_count"] == 1
    assert empty_res["total_events"] == 0
    assert empty_res["has_item_purchased"] is False
    assert empty_res["has_item_undo"] is False
    assert empty_res["has_item_sold"] is False
    assert empty_res["item_event_types"] == []
    assert empty_res["event_type_counts"] == {}
    assert empty_res["sample_item_event_keys"] == []

    zero_frames_res = inspect_cn_timeline_structure({"frames": []})
    assert zero_frames_res["ok"] is True
    assert zero_frames_res["verdict"] == "TIMELINE_EMPTY_ON_CN_2400"
    assert zero_frames_res["frames_count"] == 0
    assert zero_frames_res["total_events"] == 0
    assert zero_frames_res["has_item_purchased"] is False

    combat_only = {
        "frames": [
            {
                "timestamp": 60_000,
                "events": [
                    {"type": "CHAMPION_KILL", "timestamp": 45_000, "killerId": 1, "victimId": 6},
                ],
            }
        ]
    }
    combat_res = inspect_cn_timeline_structure(combat_only)
    assert combat_res["ok"] is True
    assert combat_res["verdict"] == "TIMELINE_NO_ITEM_EVENTS"
    assert combat_res["total_events"] == 1
    assert combat_res["has_item_purchased"] is False
    assert combat_res["event_type_counts"] == {"CHAMPION_KILL": 1}
    assert combat_res["item_event_types"] == []
    assert combat_res["sample_item_event_keys"] == []


def test_inspect_cn_timeline_structure_events_present_with_sorted_keys_and_zero_pii() -> None:
    payload = {
        "frameInterval": 60_000,
        "frames": [
            {
                "timestamp": 0,
                "events": [
                    {
                        "type": "ITEM_PURCHASED",
                        "timestamp": 15_000,
                        "participantId": 1,
                        "itemId": 3118,
                        "puuid": "raw-secret-puuid-999",
                        "summonerName": "SecretSummonerName",
                        "gameName": "SecretNick",
                    },
                    {
                        "type": "ITEM_UNDO",
                        "timestamp": 16_000,
                        "participantId": 1,
                        "beforeId": 3118,
                        "afterId": 0,
                    },
                ],
            },
            {
                "timestamp": 60_000,
                "events": [
                    {
                        "type": "ITEM_PURCHASED",
                        "timestamp": 75_000,
                        "participantId": 2,
                        "itemId": 4645,
                    },
                    {
                        "type": "ITEM_SOLD",
                        "timestamp": 80_000,
                        "participantId": 2,
                        "itemId": 4645,
                    },
                    {
                        "type": "ITEM_DESTROYED",
                        "timestamp": 90_000,
                        "participantId": 1,
                        "itemId": 3003,
                    },
                    {
                        "type": "CHAMPION_KILL",
                        "timestamp": 95_000,
                        "killerId": 1,
                        "victimId": 6,
                    },
                ],
            },
        ],
    }

    res = inspect_cn_timeline_structure(payload)
    assert res["ok"] is True
    assert res["verdict"] == "TIMELINE_EVENTS_PRESENT"
    assert res["frames_count"] == 2
    assert res["total_events"] == 6
    assert res["has_item_purchased"] is True
    assert res["has_item_undo"] is True
    assert res["has_item_sold"] is True
    assert res["event_type_counts"]["ITEM_PURCHASED"] == 2
    assert res["event_type_counts"]["ITEM_UNDO"] == 1
    assert res["event_type_counts"]["ITEM_SOLD"] == 1
    assert res["event_type_counts"]["CHAMPION_KILL"] == 1
    assert res["item_event_types"] == ["ITEM_DESTROYED", "ITEM_PURCHASED", "ITEM_SOLD", "ITEM_UNDO"]

    sample_keys = res["sample_item_event_keys"]
    assert sample_keys == sorted(sample_keys)
    assert {"itemId", "participantId", "timestamp", "type"}.issubset(sample_keys)

    serialized = json.dumps(res, ensure_ascii=False)
    assert "raw-secret-puuid-999" not in serialized
    assert "SecretSummonerName" not in serialized
    assert "SecretNick" not in serialized


def test_lcu_probe_endpoints_with_game_id_compat_and_verdicts(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_puuid = "raw-probe-puuid-12345"
    detail = _build_minimal_game_detail(12345, raw_puuid=raw_puuid)

    scenarios: list[tuple[dict[str, Any] | None, int, str, bool]] = [
        (
            {
                "frames": [
                    {
                        "timestamp": 0,
                        "events": [
                            {"type": "ITEM_PURCHASED", "timestamp": 12_000, "participantId": 1, "itemId": 3118},
                            {"type": "ITEM_UNDO", "timestamp": 13_000, "participantId": 1, "beforeId": 3118, "afterId": 0},
                            {"type": "ITEM_SOLD", "timestamp": 50_000, "participantId": 1, "itemId": 3112},
                        ],
                    }
                ]
            },
            200,
            "TIMELINE_EVENTS_PRESENT",
            True,
        ),
        (
            {"frames": [{"events": []}]},
            200,
            "TIMELINE_EMPTY_ON_CN_2400",
            False,
        ),
        (
            None,
            404,
            "TIMELINE_UNAVAILABLE",
            False,
        ),
    ]

    for tl_payload, tl_status, expected_verdict, expected_purchased in scenarios:
        requested_paths: list[str] = []
        requested_methods: list[str] = []

        def handler(
            req: httpx.Request,
            payload: dict[str, Any] | None = tl_payload,
            status_code: int = tl_status,
        ) -> httpx.Response:
            requested_methods.append(req.method)
            requested_paths.append(req.url.path)
            if req.url.path == "/lol-summoner/v1/current-summoner":
                return httpx.Response(200, json={"puuid": raw_puuid, "gameName": "ProbeUser", "tagLine": "CN1"})
            if req.url.path == "/lol-match-history/v1/games/12345":
                return httpx.Response(200, json=detail)
            if req.url.path == "/lol-match-history/v1/game-timelines/12345":
                if status_code == 200 and payload is not None:
                    return httpx.Response(200, json=payload)
                return httpx.Response(status_code)
            return httpx.Response(404)

        client = httpx.Client(base_url="https://127.0.0.1:29999", transport=httpx.MockTransport(handler))
        adapter = LcuMatchHistoryAdapter(http_client=client, min_interval_s=0.0)
        report = adapter.probe_endpoints(game_id=12345)

        assert set(requested_methods) == {"GET"}
        assert "/lol-match-history/v1/games/12345" in requested_paths
        assert "/lol-match-history/v1/game-timelines/12345" in requested_paths
        assert report["online"] is True
        assert report["probes"]["game_detail"]["ok"] is True
        assert report["probes"]["game_detail"]["queue_id"] == 2400

        tl_probe = report["probes"]["game_timeline"]
        for legacy_key in (
            "frames_count",
            "has_item_purchased",
            "has_item_undo",
            "has_item_sold",
            "item_event_types",
        ):
            assert legacy_key in tl_probe
        assert tl_probe["verdict"] == expected_verdict
        assert tl_probe["has_item_purchased"] is expected_purchased
        assert isinstance(tl_probe["event_type_counts"], dict)
        assert raw_puuid not in json.dumps(report, ensure_ascii=False)
        assert "ProbeUser" not in json.dumps(report, ensure_ascii=False)

    # Minimal mock without current-summoner still probes explicit game_id
    def game_only_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/lol-match-history/v1/games/12345":
            return httpx.Response(200, json=detail)
        if req.url.path == "/lol-match-history/v1/game-timelines/12345":
            return httpx.Response(200, json={"frames": [{"events": []}]})
        return httpx.Response(404)

    game_only_client = httpx.Client(
        base_url="https://127.0.0.1:29999",
        transport=httpx.MockTransport(game_only_handler),
    )
    game_only_adapter = LcuMatchHistoryAdapter(http_client=game_only_client, min_interval_s=0.0)
    game_only_rep = game_only_adapter.probe_endpoints(game_id=12345)
    assert game_only_rep["online"] is True
    assert game_only_rep["probes"]["game_timeline"]["verdict"] == "TIMELINE_EMPTY_ON_CN_2400"

    # Offline adapter gracefully reports offline even with explicit game_id
    monkeypatch.setattr("hex_helper.aram_elo.seed_crawler.find_lcu_credentials", lambda *_a, **_kw: None)
    offline_adapter = LcuMatchHistoryAdapter(preferred_lockfile="Z:/nonexistent/lockfile", min_interval_s=0.0)
    offline_rep = offline_adapter.probe_endpoints(game_id=12345)
    assert offline_rep["online"] is False


def test_run_m4_seed_pipeline_cli_passes_game_id_to_probe_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_mod = _load_cli_module()
    captured_calls: list[int | None] = []

    class _FakeAdapter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def probe_endpoints(self, *, game_id: int | None = None) -> dict[str, Any]:
            captured_calls.append(game_id)
            return {
                "online": False,
                "reason": "offline",
                "target_game_id": game_id,
                "probes": {},
                "contracts": [],
            }

        def close(self) -> None:
            pass

    monkeypatch.setattr(cli_mod, "LcuMatchHistoryAdapter", _FakeAdapter)

    rc_with_id = cli_mod.main(["--mode", "probe", "--game-id", "12345"])
    assert rc_with_id == 0
    out_with_id = json.loads(capsys.readouterr().out)
    assert out_with_id["target_game_id"] == 12345

    rc_default = cli_mod.main(["--mode", "probe"])
    assert rc_default == 0
    out_default = json.loads(capsys.readouterr().out)
    assert out_default["target_game_id"] is None

    assert captured_calls == [12345, None]
