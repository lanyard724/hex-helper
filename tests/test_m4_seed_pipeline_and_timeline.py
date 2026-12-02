"""Unit & integration tests for M4 top-Elo seed BFS crawl pipeline, LCU read-only probe, timeline Slot 1/2/3, and bands/high/ export."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from hex_helper.aram_elo import (
    CompletedItemCatalog,
    LcuMatchHistoryAdapter,
    SeedAccount,
    SeedCrawlConfig,
    TopEloSeedCrawler,
    build_high_band_dataset,
    canonicalize_item_id,
    compute_high_band_blend_weight,
    export_high_band_dataset,
    extract_flywheel_match_from_lcu,
    hash_puuid,
    reconstruct_slot_sequences_from_timeline,
    select_top_band_matches,
    solve_batch_ratings,
)
from hex_helper.data.aramhex_sync import HIGH_BAND_DATASET_FILES, sha256_file
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore


def _build_lcu_game_detail(
    game_id: int,
    puuids_100: list[str],
    puuids_200: list[str],
    *,
    queue_id: int = 2400,
    duration_s: int = 1150,
    t100_won: bool = True,
    early_surrender: bool = False,
    omit_augments: bool = False,
    duration_in_ms: bool = False,
) -> dict[str, Any]:
    heroes_100 = [1, 22, 51, 99, 103]
    heroes_200 = [120, 134, 222, 236, 266]
    identities: list[dict[str, Any]] = []
    participants: list[dict[str, Any]] = []

    all_rows = [
        (idx + 1, 100, puuids_100[idx], heroes_100[idx], t100_won)
        for idx in range(5)
    ] + [
        (idx + 6, 200, puuids_200[idx], heroes_200[idx], not t100_won)
        for idx in range(5)
    ]
    for pid, team_id, raw_puuid, champ_id, won in all_rows:
        identities.append(
            {
                "participantId": pid,
                "player": {
                    "puuid": raw_puuid,
                    "summonerId": 10000 + pid,
                    "gameName": f"Player{pid}",
                    "tagLine": "CN1",
                },
            }
        )
        stats: dict[str, Any] = {
            "win": won,
            "kills": 10,
            "deaths": 6,
            "assists": 18,
            "item0": 3118,
            "item1": 4645,
            "item2": 3089,
            "item3": 3020,
            "item4": 0,
            "item5": 0,
            "totalDamageDealtToChampions": 42000,
            "goldEarned": 16500,
            "gameEndedInEarlySurrender": early_surrender,
        }
        if not omit_augments:
            stats["playerAugment1"] = 1002
            stats["playerAugment2"] = 1045
            stats["playerAugment3"] = 3018
            stats["playerAugment4"] = 3081
        participants.append(
            {
                "participantId": pid,
                "teamId": team_id,
                "championId": champ_id,
                "stats": stats,
            }
        )

    return {
        "gameId": game_id,
        "platformId": "HN1",
        "queueId": queue_id,
        "gameDuration": duration_s * 1000 if duration_in_ms else duration_s,
        "gameCreation": 1_764_500_000_000 + game_id,
        "gameVersion": "16.23.840.6595",
        "gameEndedInEarlySurrender": early_surrender,
        "teams": [
            {"teamId": 100, "win": "Win" if t100_won else "Fail"},
            {"teamId": 200, "win": "Fail" if t100_won else "Win"},
        ],
        "participantIdentities": identities,
        "participants": participants,
    }


def _build_lcu_timeline_for_10() -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    for pid in range(1, 11):
        # 950G Guardian starter + boots -> excluded; then 3 legendaries in order
        events.extend(
            [
                {"type": "ITEM_PURCHASED", "timestamp": 15_000, "participantId": pid, "itemId": 3112},
                {"type": "ITEM_PURCHASED", "timestamp": 90_000, "participantId": pid, "itemId": 3020},
                {"type": "ITEM_PURCHASED", "timestamp": 240_000, "participantId": pid, "itemId": 3118},
                {"type": "ITEM_PURCHASED", "timestamp": 540_000, "participantId": pid, "itemId": 4645},
                {"type": "ITEM_PURCHASED", "timestamp": 840_000, "participantId": pid, "itemId": 3089},
            ]
        )
    return {"frames": [{"timestamp": 0, "events": events}]}


def test_seed_crawler_is_strictly_read_only_get_only() -> None:
    """AST guard proving seed_crawler.py never issues HTTP write mutations (POST/PUT/DELETE/PATCH)."""
    src_path = Path(__file__).resolve().parent.parent / "src" / "hex_helper" / "aram_elo" / "seed_crawler.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden_attrs = {"post", "put", "delete", "patch"}
    found_mutations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr.lower() in forbidden_attrs:
                found_mutations.append(node.func.attr)
    assert not found_mutations, f"Found non-GET HTTP calls in seed_crawler.py: {found_mutations}"


def test_timeline_slot123_handles_starters_boots_undo_sold_tear_and_mayhem_aliases() -> None:
    timeline = {
        "frames": [
            {
                "timestamp": 60_000,
                "events": [
                    # Participant 1: Guardian Orb (starter), Sorc Shoes (boots), buys wrong Rabadon (3089) then UNDOs,
                    # then buys Malignance (3118), Archangel's (3003) -> transforms to Seraph's (3040), then Shadowflame (4645),
                    # accidentally sells 4645 then UNDOs sell, then buys 4th item Void Staff (3135).
                    {"type": "ITEM_PURCHASED", "timestamp": 10_000, "participantId": 1, "itemId": 3112},
                    {"type": "ITEM_PURCHASED", "timestamp": 20_000, "participantId": 1, "itemId": 2003},
                    {"type": "ITEM_PURCHASED", "timestamp": 120_000, "participantId": 1, "itemId": 3020},
                    {"type": "ITEM_PURCHASED", "timestamp": 200_000, "participantId": 1, "itemId": 3089},
                    {"type": "ITEM_UNDO", "timestamp": 202_000, "participantId": 1, "beforeId": 3089, "afterId": 0},
                    {"type": "ITEM_PURCHASED", "timestamp": 205_000, "participantId": 1, "itemId": 3118},
                    {"type": "ITEM_PURCHASED", "timestamp": 420_000, "participantId": 1, "itemId": 3003},
                    {"type": "ITEM_DESTROYED", "timestamp": 550_000, "participantId": 1, "itemId": 3003},
                    {"type": "ITEM_PURCHASED", "timestamp": 550_500, "participantId": 1, "itemId": 3040},
                    {"type": "ITEM_PURCHASED", "timestamp": 680_000, "participantId": 1, "itemId": 4645},
                    {"type": "ITEM_SOLD", "timestamp": 700_000, "participantId": 1, "itemId": 4645},
                    {"type": "ITEM_UNDO", "timestamp": 701_000, "participantId": 1, "beforeId": 0, "afterId": 4645},
                    {"type": "ITEM_PURCHASED", "timestamp": 920_000, "participantId": 1, "itemId": 3135},
                    # Participant 2: Mayhem 6-digit item aliases 667666 (Collector -> 6676), 223031 (IE -> 3031), 223094 (RFC -> 3094)
                    {"type": "ITEM_PURCHASED", "timestamp": 15_000, "participantId": 2, "itemId": 3184},
                    {"type": "ITEM_PURCHASED", "timestamp": 260_000, "participantId": 2, "itemId": 667666},
                    {"type": "ITEM_PURCHASED", "timestamp": 510_000, "participantId": 2, "itemId": 223031},
                    {"type": "ITEM_PURCHASED", "timestamp": 780_000, "participantId": 2, "itemId": 223094},
                ],
            }
        ]
    }

    seqs = reconstruct_slot_sequences_from_timeline(timeline)
    p1 = seqs[1]
    assert p1.slot1_2_3_items == ("3118", "3003", "4645")
    assert p1.purchased_legendaries_all == ("3118", "3003", "4645", "3135")
    assert p1.undo_rollbacks == 1
    assert p1.sold_legendaries == ()

    p2 = seqs[2]
    assert p2.slot1_2_3_items == ("6676", "3031", "3094")
    assert canonicalize_item_id("667666") == "6676"
    assert canonicalize_item_id("3040") == "3003"

    # Missing timeline returns empty map (never fabricates slot order)
    assert reconstruct_slot_sequences_from_timeline(None) == {}
    assert reconstruct_slot_sequences_from_timeline({}) == {}


def test_lcu_extraction_filters_450_short_remake_and_merges_eog_augments() -> None:
    p100 = [f"raw-puuid-a-{i}" for i in range(5)]
    p200 = [f"raw-puuid-b-{i}" for i in range(5)]

    # Rejects 450 classic ARAM
    g450 = _build_lcu_game_detail(101, p100, p200, queue_id=450)
    rec450, r450 = extract_flywheel_match_from_lcu(g450)
    assert rec450 is None and r450 == "unsupported_queue_id:450"

    # Rejects <300s short match
    g_short = _build_lcu_game_detail(102, p100, p200, duration_s=299)
    rec_s, rs = extract_flywheel_match_from_lcu(g_short)
    assert rec_s is None and rs.startswith("duration_too_short")

    # Rejects early surrender
    g_es = _build_lcu_game_detail(103, p100, p200, early_surrender=True)
    rec_es, res = extract_flywheel_match_from_lcu(g_es)
    assert rec_es is None and res == "early_surrender"

    # Valid 2400 match with ms duration, omitted game-detail augments merged from EOG fallback, and no timeline -> empty slots
    g_ok = _build_lcu_game_detail(104, p100, p200, duration_s=1120, duration_in_ms=True, omit_augments=True)
    eog_fb = {
        "all_players_final": [
            {"team_id": 100, "hero_id": "1", "augments_probed": [3086, 1029, 3118, 1011]},
        ]
    }
    rec_ok, reason_ok = extract_flywheel_match_from_lcu(g_ok, timeline=None, eog_snapshot=eog_fb)
    assert rec_ok is not None and reason_ok == "ok"
    assert rec_ok.duration_s == 1120
    assert rec_ok.dataset_patch == "16.23"
    assert rec_ok.timeline_available is False
    hero1 = next(p for p in rec_ok.players if p.hero_id == "1")
    assert hero1.selected_augments == ("3086", "1029", "3118", "1011")
    assert hero1.slot1_2_3_items == ()
    # Zero raw PII leaked anywhere in payload
    payload_str = json.dumps(rec_ok.to_telemetry_payload(), ensure_ascii=False)
    assert "raw-puuid-" not in payload_str
    assert "Player1" not in payload_str


def test_lcu_adapter_probe_mocked_live_and_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    p100 = [f"live-a-{i}" for i in range(5)]
    p200 = [f"live-b-{i}" for i in range(5)]
    detail = _build_lcu_game_detail(55501, p100, p200, queue_id=2400)
    timeline = _build_lcu_timeline_for_10()
    requested_methods: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requested_methods.append(req.method)
        path = req.url.path
        if path == "/lol-summoner/v1/current-summoner":
            return httpx.Response(200, json={"puuid": p100[0], "summonerId": 999, "gameName": "Alan", "tagLine": "CN1"})
        if path.endswith("/matches"):
            return httpx.Response(200, json={"games": {"games": [{"gameId": 55501, "queueId": 2400, "gameDuration": 1150}]}})
        if path == "/lol-match-history/v1/games/55501":
            return httpx.Response(200, json=detail)
        if path == "/lol-match-history/v1/game-timelines/55501":
            return httpx.Response(200, json=timeline)
        return httpx.Response(404)

    http_client = httpx.Client(base_url="https://127.0.0.1:29999", transport=httpx.MockTransport(handler))
    adapter = LcuMatchHistoryAdapter(http_client=http_client, min_interval_s=0.0)
    report = adapter.probe_endpoints()

    assert set(requested_methods) == {"GET"}
    assert report["online"] is True
    assert report["probes"]["current_summoner"]["puuid_hash"] == hash_puuid(p100[0])
    assert report["probes"]["game_detail"]["participants_count"] == 10
    assert report["probes"]["game_timeline"]["has_item_purchased"] is True
    assert p100[0] not in json.dumps(report, ensure_ascii=False)

    # Offline adapter gracefully reports offline status without crashing (even if live LCU is open on host)
    monkeypatch.setattr("hex_helper.aram_elo.seed_crawler.find_lcu_credentials", lambda *_a, **_kw: None)
    offline_adapter = LcuMatchHistoryAdapter(preferred_lockfile="Z:/nonexistent/lockfile", min_interval_s=0.0)
    offline_rep = offline_adapter.probe_endpoints()
    assert offline_rep["online"] is False
    assert len(offline_rep["contracts"]) >= 5


def test_top_elo_bfs_crawler_and_high_band_datastore_roundtrip(tmp_path: Path) -> None:
    seed_p = "seed-apex-puuid-001"
    hidden_p = "peer-hidden-puuid-002"
    open_p = "peer-open-puuid-003"

    g1_t100 = [seed_p, hidden_p, open_p, "p-a4", "p-a5"]
    g1_t200 = ["p-b1", "p-b2", "p-b3", "p-b4", "p-b5"]
    g2_t100 = [open_p, "p-c2", "p-c3", "p-c4", "p-c5"]
    g2_t200 = ["p-d1", "p-d2", "p-d3", "p-d4", "p-d5"]

    details = {
        2001: _build_lcu_game_detail(2001, g1_t100, g1_t200, queue_id=2400, duration_s=1180, t100_won=True),
        2002: _build_lcu_game_detail(2002, g2_t100, g2_t200, queue_id=2402, duration_s=1240, t100_won=False),
        2003: _build_lcu_game_detail(2003, g1_t100, g1_t200, queue_id=2400, duration_s=900, early_surrender=True),
    }
    timelines = {
        2001: _build_lcu_timeline_for_10(),
        2002: _build_lcu_timeline_for_10(),
    }

    class _MockSource:
        def resolve_riot_id(self, game_name: str, tag_line: str) -> str | None:
            if game_name == "林北星" and tag_line == "33712":
                return seed_p
            return None

        def fetch_player_matches(self, puuid: str, *, beg_index: int = 0, end_index: int = 19) -> list[dict[str, Any]]:
            if puuid == seed_p:
                return [
                    {"gameId": 2001, "queueId": 2400, "gameDuration": 1180},
                    {"gameId": 9450, "queueId": 450, "gameDuration": 1100},  # Dropped: 450 classic ARAM
                    {"gameId": 9420, "queueId": 420, "gameDuration": 1800},  # Dropped: 420 SR Ranked
                    {"gameId": 9299, "queueId": 2400, "gameDuration": 240},  # Dropped: <300s
                    {"gameId": 2003, "queueId": 2400, "gameDuration": 900},  # Dropped: early surrender in detail
                ]
            if puuid == hidden_p:
                return []  # Simulates CN hidden match history
            if puuid == open_p:
                return [
                    {"gameId": 2001, "queueId": 2400, "gameDuration": 1180},  # Duplicate gameId
                    {"gameId": 2002, "queueId": 2402, "gameDuration": 1240},  # Hop-1 discovery
                ]
            return []

        def fetch_game_detail(self, game_id: int) -> dict[str, Any] | None:
            return details.get(game_id)

        def fetch_game_timeline(self, game_id: int) -> dict[str, Any] | None:
            return timelines.get(game_id)

    jsonl_path = tmp_path / "crawled_zero_pii.jsonl"
    crawler = TopEloSeedCrawler(
        _MockSource(),
        config=SeedCrawlConfig(max_depth=1, max_players=15, max_matches=50),
    )
    crawl_res = crawler.crawl(
        [SeedAccount(source="tournament_top", riot_id="林北星#33712", anchor_rating=4379.0)],
        output_jsonl_path=jsonl_path,
    )

    assert crawl_res.stats.seeds_resolved == 1
    assert crawl_res.stats.valid_matches_collected == 2
    assert crawl_res.stats.dropped_queue_450 == 1
    assert crawl_res.stats.dropped_other_queue == 1
    assert crawl_res.stats.dropped_short_duration == 1
    assert crawl_res.stats.dropped_early_surrender == 1
    assert crawl_res.stats.duplicate_matches_skipped == 1
    assert crawl_res.stats.hidden_history_players >= 1
    assert crawl_res.stats.timeline_hits == 2

    # Hidden player still captured inside seed's valid match 2001 with hashed identity
    hidden_hash = hash_puuid(hidden_p)
    assert any(p.puuid_hash == hidden_hash for p in crawl_res.matches[0].players)

    # Zero raw PUUIDs or Riot IDs persisted to JSONL
    raw_disk = jsonl_path.read_text(encoding="utf-8")
    assert seed_p not in raw_disk
    assert hidden_p not in raw_disk
    assert "林北星" not in raw_disk

    # Batch solve -> top-band slice -> export all 5 bands/high/ files -> load into real DataStore!
    batch = solve_batch_ratings(crawl_res.matches, seed_anchors=crawl_res.seed_anchors)
    top_matches, cutoff_elo = select_top_band_matches(crawl_res.matches, batch.states, top_pct=1.0)
    assert len(top_matches) == 2
    assert cutoff_elo > 1500.0

    bundle = build_high_band_dataset(
        top_matches,
        hero_meta={"1": {"name": "安妮", "title": "黑暗之女"}, "103": {"name": "阿狸", "title": "九尾妖狐"}},
    )
    dataset_dir = tmp_path / "datasets" / "16.23" / "normal"
    dataset_dir.mkdir(parents=True, exist_ok=True)
    # Minimal base dataset files so DataStore loads cleanly alongside our newly exported bands/high/
    (dataset_dir / "heroes.json").write_text(
        json.dumps({"1": {"name": "安妮", "title": "黑暗之女", "games": 1000, "wins": 500, "win_rate": 0.5, "pick_rate": 0.05, "rank": 1}}),
        encoding="utf-8",
    )
    (dataset_dir / "augments.json").write_text(
        json.dumps({"1002": {"name": "终极刷新", "rarity": "gold"}, "3081": {"name": "宿命", "rarity": "prismatic"}}),
        encoding="utf-8",
    )
    (dataset_dir / "hero_augments.json").write_text(json.dumps({"1": {"1002": {"games": 100, "wins": 55, "win_rate": 0.55}}}), encoding="utf-8")
    (dataset_dir / "hero_spells.json").write_text("{}", encoding="utf-8")
    (dataset_dir / "core_builds.json").write_text("{}", encoding="utf-8")
    (dataset_dir / "hero_augment_items.json").write_text("{}", encoding="utf-8")
    (dataset_dir / "hero_item_recommendations.json").write_text("{}", encoding="utf-8")
    (dataset_dir / "item_metadata.json").write_text("{}", encoding="utf-8")

    manifest = export_high_band_dataset(dataset_dir, bundle)
    for req_rel in HIGH_BAND_DATASET_FILES:
        fpath = dataset_dir / req_rel
        assert fpath.is_file(), f"Missing required high-band file: {req_rel}"
        assert sha256_file(fpath) == manifest[req_rel]["sha256"]

    # Verify ordered Slot 1/2/3 core build preserved
    cb = json.loads((dataset_dir / "bands/high/core_builds.json").read_text(encoding="utf-8"))
    assert cb["1"][0]["items"] == ["3118", "4645", "3089"]
    assert cb["1"][0]["ordered"] is True

    # Load into real DataStore and assert has_high_band() == True
    store = DataStore(StaticAssetsManager(tmp_path / "static_cache"))
    desc = DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "2026-12-01", True)
    store.load_from_dir(desc, dataset_dir)
    assert store.has_high_band() is True
    assert compute_high_band_blend_weight(10) == 0.0
    assert 0.0 < compute_high_band_blend_weight(150) < 1.0
    assert compute_high_band_blend_weight(200) == 1.0


def test_completed_item_catalog_reads_real_local_1623_item_metadata_if_present() -> None:
    local_meta = Path.home() / "AppData" / "Local" / "HexHelper" / "cache" / "datasets" / "16.23" / "normal" / "item_metadata.json"
    if not local_meta.is_file():
        return
    cat = CompletedItemCatalog.from_item_metadata_file(local_meta)
    assert cat.is_completed_legendary("3089") is True  # Rabadon's Deathcap
    assert cat.is_completed_legendary("3118") is True  # Malignance
    assert cat.is_completed_legendary("1001") is False  # Boots
    assert cat.is_completed_legendary("3020") is False  # Sorcerer's Shoes
    assert cat.is_completed_legendary("3112") is False  # Guardian's Orb (950G starter)
