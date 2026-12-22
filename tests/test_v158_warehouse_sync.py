"""TDD tests for v1.5.8 local flywheel warehouse sync, SHA-256 verification, and safe pruning CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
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
from hex_server.flywheel_ops import get_flywheel_health_summary  # noqa: E402

import flywheel_warehouse_sync as fws  # noqa: E402


BANNED_MD_ADVERBS_RE = re.compile(
    r"(?:极其|极为|非常|格外|尤为|分外|极度|无比|至关重要|重中之重|极大|极高|极低"
    r"|\bextremely\b|\bdrastically\b|\bimmensely\b|\bcrucially\b|\bparamount\b|\bvital\b|\benormous\b)",
    re.I,
)
ABS_HOME_RE = re.compile(
    r"/Users/[A-Za-z0-9_.-]+/|/home/[A-Za-z0-9_.-]+/|file:///[A-Za-z]:/|\b[A-Za-z]:[/\\](?:Users|Documents and Settings)[/\\]"
)


def _h(label: str) -> str:
    return hashlib.sha256(f"hexhelper:v158:warehouse:{label}".encode("utf-8")).hexdigest()[:32]


def _make_match_payload(
    match_key: str,
    *,
    dataset_mode: str = "normal",
    include_prior: bool = True,
    final_items_t100: list[str] | None = None,
    duration_s: int = 1050,
) -> dict[str, Any]:
    t100 = [_h(f"a-{i}") for i in range(5)]
    t200 = [_h(f"b-{i}") for i in range(5)]
    items_a = ["6655", "4645", "3089"] if final_items_t100 is None else final_items_t100
    participants = [
        {
            "puuid_hash": h,
            "team_id": 100,
            "won": 1,
            "hero_id": str(10 + idx),
            "slot1_2_3_items": ["6655", "4645"] if items_a else [],
            "final_items": list(items_a),
            "selected_augments": ["1002", "1315"],
            "kills": 10,
            "deaths": 4,
            "assists": 15,
            "damage_to_champions": 28000,
            "gold_earned": 14500,
        }
        for idx, h in enumerate(t100)
    ] + [
        {
            "puuid_hash": h,
            "team_id": 200,
            "won": 0,
            "hero_id": str(20 + idx),
            "slot1_2_3_items": [],
            "final_items": ["3084", "3083"],
            "selected_augments": ["1077", "1347"],
            "kills": 5,
            "deaths": 10,
            "assists": 9,
            "damage_to_champions": 19000,
            "gold_earned": 12000,
        }
        for idx, h in enumerate(t200)
    ]
    payload: dict[str, Any] = {
        "match_key": match_key,
        "queue_id": 2400,
        "duration_s": duration_s,
        "early_surrender": False,
        "dataset_patch": "16.23",
        "dataset_mode": dataset_mode,
        "played_at_ms": 1_764_500_000_000,
        "participants": participants,
    }
    if include_prior:
        payload["lobby_prior"] = {
            "scouted_count": 10,
            "rated_count": 8,
            "hidden_count": 2,
            "high_wr_player_count": 3,
            "high_rank_player_count": 2,
            "apex_rank_player_count": 0,
            "mean_aram_wr": 0.55,
            "mean_aram_games": 10.5,
            "mean_rank_prior": 2400.0,
            "mean_scout_rating": 2500.0,
            "team100_mean_scout_rating": 2550.0,
            "team200_mean_scout_rating": 2450.0,
            "per_player_priors": [
                {
                    "puuid_hash": h,
                    "rank_prior": 2500,
                    "aram_wr": 0.56,
                    "aram_games": 12,
                    "kda": 3.2,
                    "hidden_history": False,
                }
                for h in t100
            ],
        }
    return payload


def _create_source_db_with_old_and_new(
    db_path: Path,
    *,
    include_telemetry: bool = True,
    old_days: int = 30,
) -> tuple[str, str]:
    store = HexEloStore(db_path)
    store.init_schema()
    store.ingest_flywheel_match(
        _make_match_payload("cn:2400:old-1", dataset_mode="normal", include_prior=False, final_items_t100=[]),
        auth_tier="anonymous",
    )
    store.ingest_flywheel_match(
        _make_match_payload("cn:2400:new-2", dataset_mode="first-prismatic", include_prior=True),
        auth_tier="logged_in",
        reporter_user_id=7,
    )
    old_iso = (datetime.now(timezone.utc) - timedelta(days=old_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent_iso = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with store.write_tx() as conn:
        conn.execute("UPDATE hex_elo_matches SET ingested_at = ? WHERE match_key = 'cn:2400:old-1';", (old_iso,))
        conn.execute("UPDATE hex_elo_matches SET ingested_at = ? WHERE match_key = 'cn:2400:new-2';", (recent_iso,))
        if include_telemetry:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS match_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    match_key TEXT NOT NULL DEFAULT '',
                    hero_id TEXT NOT NULL DEFAULT '',
                    hero_name TEXT NOT NULL DEFAULT '',
                    dataset_patch TEXT NOT NULL DEFAULT '',
                    dataset_mode TEXT NOT NULL DEFAULT '',
                    is_first_prismatic INTEGER NOT NULL DEFAULT 0,
                    selected_augments_json TEXT NOT NULL DEFAULT '[]',
                    ocr_missed_cards INTEGER NOT NULL DEFAULT 0,
                    user_swapped_count INTEGER NOT NULL DEFAULT 0,
                    ai_calls_count INTEGER NOT NULL DEFAULT 0,
                    ai_recs_shown INTEGER NOT NULL DEFAULT 0,
                    ai_recs_adopted INTEGER NOT NULL DEFAULT 0,
                    won INTEGER NOT NULL DEFAULT -1,
                    duration_s INTEGER NOT NULL DEFAULT 0,
                    client_version TEXT NOT NULL DEFAULT '',
                    data_band_mode TEXT NOT NULL DEFAULT 'all',
                    overlay_version TEXT NOT NULL DEFAULT '',
                    auth_tier TEXT NOT NULL DEFAULT 'anonymous',
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                INSERT INTO match_telemetry (
                    user_id, match_key, hero_id, hero_name, dataset_patch, dataset_mode,
                    is_first_prismatic, selected_augments_json, won, duration_s,
                    client_version, data_band_mode, overlay_version, auth_tier, created_at
                ) VALUES (NULL, 'cn:2400:old-1', '10', 'Hero10', '16.23', 'normal', 0, '["1002"]', 1, 1050, '1.5.8', 'all', '', 'anonymous', ?),
                         (7, 'cn:2400:new-2', '11', 'Hero11', '16.23', 'first-prismatic', 1, '["1315"]', 1, 1050, '1.5.8', 'high', '', 'logged_in', ?);
                """,
                (old_iso, recent_iso),
            )
    return old_iso, recent_iso


def test_compute_window_canonical_sha256_order_invariant_and_sensitive() -> None:
    hashes_a = [_h(f"p-{i}") for i in range(10)]
    hashes_b = [_h(f"q-{i}") for i in range(10)]
    row_a = {
        "match_key": "cn:2400:101",
        "queue_id": 2400,
        "duration_s": 900,
        "winning_team_id": 100,
        "puuid_hashes": hashes_a,
    }
    row_b = {
        "match_key": "cn:2400:102",
        "queue_id": 2400,
        "duration_s": 1100,
        "winning_team_id": 200,
        "puuid_hashes": hashes_b,
    }
    sha1 = fws.compute_window_canonical_sha256([row_a, row_b])
    sha2 = fws.compute_window_canonical_sha256(
        [
            {**row_b, "puuid_hashes": list(reversed(hashes_b))},
            {**row_a, "puuid_hashes": [h.upper() for h in reversed(hashes_a)]},
        ]
    )
    assert re.fullmatch(r"[0-9a-f]{64}", sha1)
    assert sha1 == sha2

    sha_diff = fws.compute_window_canonical_sha256([{**row_a, "duration_s": 901}, row_b])
    assert sha_diff != sha1


def test_idempotent_sync_and_anonymous_to_logged_in_upgrade_and_backfill(tmp_path: Path) -> None:
    source_db = tmp_path / "source.db"
    warehouse_db = tmp_path / "wh" / "flywheel_warehouse.db"
    _create_source_db_with_old_and_new(source_db)

    res1 = fws.sync_warehouse_once(
        source_db=source_db,
        warehouse_db=warehouse_db,
        retention_days=14,
        execute_prune=False,
    )
    assert res1["matches_inserted"] == 2
    assert res1["ledger_inserted"] == 20
    assert res1["telemetry_inserted"] == 2

    res2 = fws.sync_warehouse_once(
        source_db=source_db,
        warehouse_db=warehouse_db,
        retention_days=14,
        execute_prune=False,
    )
    assert res2["matches_inserted"] == 0
    assert res2["matches_upgraded"] == 0
    assert res2["ledger_inserted"] == 0
    assert res2["ledger_backfilled"] == 0
    assert res2["telemetry_inserted"] == 0

    # Upgrade anonymous -> logged_in and backfill empty lobby_prior_json & final_items_json on source
    store = HexEloStore(source_db)
    store.ingest_flywheel_match(
        _make_match_payload("cn:2400:old-1", dataset_mode="normal", include_prior=True),
        auth_tier="logged_in",
        reporter_user_id=42,
    )
    with store.write_tx() as conn:
        conn.execute(
            """
            UPDATE hex_elo_match_ledger
            SET final_items_json = '["6655","4645"]'
            WHERE match_key = 'cn:2400:old-1' AND team_id = 100;
            """
        )

    res3 = fws.sync_warehouse_once(
        source_db=source_db,
        warehouse_db=warehouse_db,
        retention_days=14,
        execute_prune=False,
    )
    assert res3["matches_inserted"] == 0
    assert res3["matches_upgraded"] == 1
    assert res3["ledger_backfilled"] == 5

    conn = sqlite3.connect(str(warehouse_db))
    conn.row_factory = sqlite3.Row
    try:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert conn.execute("SELECT COUNT(*) FROM warehouse_matches;").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM warehouse_ledger;").fetchone()[0] == 20
        assert conn.execute("SELECT COUNT(*) FROM warehouse_telemetry;").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM warehouse_sync_runs;").fetchone()[0] == 3

        m_row = conn.execute(
            "SELECT auth_tier, reporter_user_id, lobby_prior_json FROM warehouse_matches WHERE match_key = 'cn:2400:old-1';"
        ).fetchone()
        assert m_row["auth_tier"] == "logged_in"
        assert int(m_row["reporter_user_id"]) == 42
        assert json.loads(m_row["lobby_prior_json"])["scouted_count"] == 10

        l_row = conn.execute(
            "SELECT final_items_json FROM warehouse_ledger WHERE match_key = 'cn:2400:old-1' AND team_id = 100 LIMIT 1;"
        ).fetchone()
        assert json.loads(l_row["final_items_json"]) == ["6655", "4645"]
    finally:
        conn.close()


def test_legacy_snapshot_without_v158_columns_is_compatible(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy_source.db"
    warehouse_db = tmp_path / "wh" / "flywheel_warehouse.db"
    old_iso = (datetime.now(timezone.utc) - timedelta(days=25)).strftime("%Y-%m-%dT%H:%M:%SZ")

    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE hex_elo_players (
            puuid_hash TEXT PRIMARY KEY,
            rating REAL NOT NULL DEFAULT 2000.0,
            rd REAL NOT NULL DEFAULT 300.0,
            volatility REAL NOT NULL DEFAULT 0.06,
            games_count INTEGER NOT NULL DEFAULT 0,
            wins_count INTEGER NOT NULL DEFAULT 0,
            seed_anchor_rating REAL,
            seed_source TEXT NOT NULL DEFAULT '',
            last_played_at_ms INTEGER NOT NULL DEFAULT 0,
            last_match_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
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
        CREATE TABLE match_telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO hex_elo_matches VALUES ('cn:2400:leg-1', 2400, '16.22', 950, 1764000000000, 2000.0, 2000.0, 2000.0, 100, ?);",
        (old_iso,),
    )
    for idx in range(10):
        team_id = 100 if idx < 5 else 200
        won = 1 if team_id == 100 else 0
        conn.execute(
            "INSERT INTO hex_elo_match_ledger VALUES ('cn:2400:leg-1', ?, ?, ?, ?, 2000.0, 2015.0, 15.0, 280.0, '6655', '', '', '[\"1002\"]');",
            (_h(f"leg-{idx}"), team_id, str(10 + idx), won),
        )
    conn.execute("INSERT INTO match_telemetry (created_at) VALUES (?);", (old_iso,))
    conn.commit()
    conn.close()

    res = fws.sync_warehouse_once(
        source_db=legacy_db,
        warehouse_db=warehouse_db,
        retention_days=14,
        execute_prune=False,
    )
    assert res["matches_inserted"] == 1
    assert res["ledger_inserted"] == 10
    assert res["telemetry_inserted"] == 1

    wh = sqlite3.connect(str(warehouse_db))
    wh.row_factory = sqlite3.Row
    try:
        m_row = wh.execute("SELECT dataset_mode, auth_tier, lobby_prior_json FROM warehouse_matches;").fetchone()
        assert m_row["dataset_mode"] == "normal"
        assert m_row["auth_tier"] == "anonymous"
        assert m_row["lobby_prior_json"] == "{}"
        l_row = wh.execute("SELECT final_items_json, kills, damage_to_champions FROM warehouse_ledger LIMIT 1;").fetchone()
        assert l_row["final_items_json"] == "[]"
        assert int(l_row["kills"]) == 0
        assert int(l_row["damage_to_champions"]) == 0
    finally:
        wh.close()


def test_sha256_archive_export_and_tamper_blocks_prune(tmp_path: Path) -> None:
    source_db = tmp_path / "source.db"
    warehouse_db = tmp_path / "wh" / "flywheel_warehouse.db"
    archive_dir = tmp_path / "archives"
    _create_source_db_with_old_and_new(source_db)

    res_ok = fws.sync_warehouse_once(
        source_db=source_db,
        warehouse_db=warehouse_db,
        archive_dir=archive_dir,
        retention_days=14,
        execute_prune=False,
    )
    archive_path = Path(res_ok["archive_file"])
    manifest_path = Path(res_ok["manifest_file"])
    assert archive_path.is_file() and archive_path.name.endswith(".jsonl.gz")
    assert manifest_path.is_file() and manifest_path.name.endswith(".sha256")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["window_matches_count"] == 1
    assert manifest["canonical_sha256"] == res_ok["window_sha256"]
    assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == manifest["archive_file_sha256"]

    with gzip.open(archive_path, "rt", encoding="utf-8") as gz:
        exported_rows = [json.loads(line) for line in gz if line.strip()]
    assert len(exported_rows) == 1
    assert exported_rows[0]["match_key"] == "cn:2400:old-1"
    assert len(exported_rows[0]["participants"]) == 10
    assert fws.compute_window_canonical_sha256(exported_rows) == manifest["canonical_sha256"]

    # Tamper with local warehouse match in prune window -> must block archive & prune
    wh = sqlite3.connect(str(warehouse_db))
    wh.execute("UPDATE warehouse_matches SET duration_s = duration_s + 77 WHERE match_key = 'cn:2400:old-1';")
    wh.commit()
    wh.close()

    archives_before = set(archive_dir.iterdir())
    with pytest.raises(RuntimeError, match="SHA256|mismatch"):
        fws.sync_warehouse_once(
            source_db=source_db,
            warehouse_db=warehouse_db,
            archive_dir=archive_dir,
            retention_days=14,
            execute_prune=True,
        )
    assert set(archive_dir.iterdir()) == archives_before

    # Source DB must remain completely untouched
    health = get_flywheel_health_summary(source_db, retention_days=14)
    assert health["matches_total"] == 2
    assert health["telemetry_rows_total"] == 2


def test_dry_run_zero_delete_and_execute_prune_local_source_and_retention_guard(tmp_path: Path) -> None:
    source_db = tmp_path / "source.db"
    warehouse_db = tmp_path / "wh" / "flywheel_warehouse.db"
    _create_source_db_with_old_and_new(source_db)

    # Retention < 7 without --allow-short-retention-for-test must fail
    rc_guard = fws.main(
        [
            "--source-db",
            str(source_db),
            "--warehouse-db",
            str(warehouse_db),
            "--retention-days",
            "3",
            "--execute-prune",
        ]
    )
    assert rc_guard != 0
    assert get_flywheel_health_summary(source_db, retention_days=14)["matches_total"] == 2

    # Dry-run: zero delete on source DB
    rc_dry = fws.main(
        [
            "--source-db",
            str(source_db),
            "--warehouse-db",
            str(warehouse_db),
            "--retention-days",
            "14",
            "--dry-run",
        ]
    )
    assert rc_dry == 0
    h_dry = get_flywheel_health_summary(source_db, retention_days=14)
    assert h_dry["matches_total"] == 2
    assert h_dry["telemetry_rows_total"] == 2

    # Execute prune: deletes old rows on source DB, preserves players & full local warehouse
    rc_exec = fws.main(
        [
            "--source-db",
            str(source_db),
            "--warehouse-db",
            str(warehouse_db),
            "--retention-days",
            "14",
            "--execute-prune",
            "--note",
            "pytest-prune",
        ]
    )
    assert rc_exec == 0

    h_after = get_flywheel_health_summary(source_db, retention_days=14)
    assert h_after["matches_total"] == 1
    assert h_after["ledger_rows_total"] == 10
    assert h_after["players_total"] == 10
    assert h_after["telemetry_rows_total"] == 1
    assert h_after["last_archive"] is not None
    assert h_after["last_archive"]["note"] == "pytest-prune"

    wh = sqlite3.connect(str(warehouse_db))
    try:
        assert wh.execute("SELECT COUNT(*) FROM warehouse_matches;").fetchone()[0] == 2
        assert wh.execute("SELECT COUNT(*) FROM warehouse_ledger;").fetchone()[0] == 20
        assert wh.execute("SELECT COUNT(*) FROM warehouse_telemetry;").fetchone()[0] == 2
    finally:
        wh.close()

    # Subsequent sync after remote/source prune must still pass SHA-256 verification cleanly
    rc_next = fws.main(
        [
            "--source-db",
            str(source_db),
            "--warehouse-db",
            str(warehouse_db),
            "--retention-days",
            "14",
            "--dry-run",
        ]
    )
    assert rc_next == 0


def test_ssh_host_execute_prune_mock_and_not_deployed_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    remote_backing_db = tmp_path / "remote_backing.db"
    _create_source_db_with_old_and_new(remote_backing_db)
    warehouse_db = tmp_path / "wh" / "flywheel_warehouse.db"
    ssh_key = tmp_path / "test_gce_key"
    ssh_key.write_text("dummy-key-material", encoding="utf-8")

    recorded_calls: list[dict[str, Any]] = []

    def _make_fake_run(*, fail_not_deployed: bool) -> Any:
        def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            recorded_calls.append({"cmd": list(cmd), "input": kwargs.get("input")})
            exe = cmd[0]
            if exe == "ssh":
                remote_cmd = cmd[-1]
                if "rm -f" in remote_cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if "sudo -u hexserver" in remote_cmd and kwargs.get("input") and "prune_archived_flywheel_rows" in str(kwargs.get("input")):
                    if fail_not_deployed:
                        return subprocess.CompletedProcess(
                            cmd,
                            1,
                            stdout="",
                            stderr="ModuleNotFoundError: No module named 'hex_server.flywheel_ops'\n",
                        )
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "pruned_matches": 1,
                                "pruned_ledger_rows": 10,
                                "pruned_telemetry_rows": 1,
                            }
                        ),
                        stderr="",
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout="OK\n", stderr="")
            if exe == "scp":
                local_target = Path(cmd[-1])
                local_target.parent.mkdir(parents=True, exist_ok=True)
                src_conn = sqlite3.connect(str(remote_backing_db))
                dst_conn = sqlite3.connect(str(local_target))
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            raise AssertionError(f"Unexpected subprocess command: {cmd}")

        return _fake_run

    monkeypatch.setattr(subprocess, "run", _make_fake_run(fail_not_deployed=False))
    res = fws.sync_warehouse_once(
        ssh_host="ops@203.0.113.10",
        warehouse_db=warehouse_db,
        ssh_key=ssh_key,
        retention_days=14,
        execute_prune=True,
    )
    assert res["pruned_matches"] == 1
    assert res["pruned_ledger_rows"] == 10
    assert res["pruned_telemetry_rows"] == 1

    ssh_calls = [c for c in recorded_calls if c["cmd"][0] == "ssh"]
    scp_calls = [c for c in recorded_calls if c["cmd"][0] == "scp"]
    assert len(scp_calls) == 1
    assert ssh_calls[0]["cmd"][:7] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-i", str(ssh_key)]
    assert "mode=ro" in str(ssh_calls[0]["input"])
    assert ".backup(" in str(ssh_calls[0]["input"])
    assert any("rm -f" in c["cmd"][-1] and "/tmp/hex_fw_snap_" in c["cmd"][-1] for c in ssh_calls)

    prune_calls = [c for c in ssh_calls if "prune_archived_flywheel_rows" in str(c["input"] or "")]
    assert len(prune_calls) == 1
    assert "sudo -u hexserver /opt/hex-helper/venv/bin/python -" in prune_calls[0]["cmd"][-1]
    assert res["window_sha256"] in str(prune_calls[0]["input"])
    assert "archive_sha256" in str(prune_calls[0]["input"])

    # Missing remote hex_server.flywheel_ops must fail with REMOTE_FLYWHEEL_OPS_NOT_DEPLOYED
    recorded_calls.clear()
    warehouse_db_2 = tmp_path / "wh2" / "flywheel_warehouse.db"
    monkeypatch.setattr(subprocess, "run", _make_fake_run(fail_not_deployed=True))
    rc_err = fws.main(
        [
            "--ssh-host",
            "ops@203.0.113.10",
            "--warehouse-db",
            str(warehouse_db_2),
            "--ssh-key",
            str(ssh_key),
            "--retention-days",
            "14",
            "--execute-prune",
        ]
    )
    captured = capsys.readouterr()
    assert rc_err != 0
    assert "REMOTE_FLYWHEEL_OPS_NOT_DEPLOYED" in (captured.err + captured.out)

    # Explicit missing SSH key must fail fast with SSH_KEY_NOT_FOUND
    with pytest.raises(FileNotFoundError, match="SSH_KEY_NOT_FOUND"):
        fws.sync_warehouse_once(
            ssh_host="ops@203.0.113.10",
            warehouse_db=tmp_path / "wh_missing_key.db",
            ssh_key=tmp_path / "does_not_exist_key",
        )

    # Remote SSH snapshot failure must raise SSH_SNAPSHOT_FAILED (never fake data)
    def _failing_snapshot_ssh(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 255, stdout="", stderr="Permission denied (publickey)")

    monkeypatch.setattr(subprocess, "run", _failing_snapshot_ssh)
    with pytest.raises(RuntimeError, match="SSH_SNAPSHOT_FAILED"):
        fws.sync_warehouse_once(
            ssh_host="ops@203.0.113.10",
            warehouse_db=tmp_path / "wh_ssh_fail.db",
            ssh_key=ssh_key,
        )


def test_short_retention_override_and_no_prune_telemetry_and_default_paths(tmp_path: Path) -> None:
    assert fws.DEFAULT_WAREHOUSE_DB == REPO_ROOT / "data" / "flywheel" / "flywheel_warehouse.db"
    assert fws.default_ssh_key_path() == Path.home() / ".ssh" / "google_compute_engine"

    source_db = tmp_path / "source_short.db"
    warehouse_db = tmp_path / "wh_short" / "flywheel_warehouse.db"
    _create_source_db_with_old_and_new(source_db, old_days=5)

    rc = fws.main(
        [
            "--source-db",
            str(source_db),
            "--warehouse-db",
            str(warehouse_db),
            "--retention-days",
            "3",
            "--execute-prune",
            "--allow-short-retention-for-test",
            "--no-prune-telemetry",
        ]
    )
    assert rc == 0
    health = get_flywheel_health_summary(source_db, retention_days=3)
    assert health["matches_total"] == 1
    assert health["telemetry_rows_total"] == 2



def test_daily_report_markdown_hygiene_and_default_env_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_db = tmp_path / "source.db"
    env_wh_db = tmp_path / "custom_env" / "flywheel_warehouse.db"
    _create_source_db_with_old_and_new(source_db)
    monkeypatch.setenv("HEX_FLYWHEEL_WAREHOUSE_DB", str(env_wh_db))

    rc = fws.main(["--source-db", str(source_db), "--retention-days", "14", "--dry-run"])
    assert rc == 0
    assert env_wh_db.is_file()

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    report_dir = env_wh_db.parent / "reports"
    json_path = report_dir / f"flywheel_daily_{today_str}.json"
    md_path = report_dir / f"flywheel_daily_{today_str}.md"
    assert json_path.is_file()
    assert md_path.is_file()

    report_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert report_json["warehouse_totals"]["matches_total"] == 2
    assert report_json["window_verification"]["sha256_verified"] is True

    md_text = md_path.read_text(encoding="utf-8")
    assert "*" not in md_text
    assert "~" not in md_text
    assert "～" not in md_text
    assert not BANNED_MD_ADVERBS_RE.search(md_text)
    assert not ABS_HOME_RE.search(md_text)


def test_print_schtasks_cmd_prints_without_registering(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _forbid_subprocess(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("subprocess.run must never be invoked for --print-schtasks-cmd")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)
    rc = fws.main(["--print-schtasks-cmd", "--ssh-host", "ops@203.0.113.10"])
    captured = capsys.readouterr()
    assert rc == 0
    out = captured.out
    assert "schtasks /Create" in out
    assert "/SC DAILY" in out
    assert "/ST 04:30" in out
    assert "--ssh-host" in out
    assert "ops@203.0.113.10" in out
    assert "flywheel_warehouse_sync.py" in out
