from __future__ import annotations

from pathlib import Path
import sqlite3
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import flywheel_warehouse_sync as fws
from hex_helper.aram_elo.warehouse_audit import audit_warehouse_quality


def test_warehouse_audit_detects_slot_zero_unknown_augments_and_unjoined_telemetry(tmp_path: Path) -> None:
    db_path = tmp_path / "wh.db"
    fws.init_warehouse_schema(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO warehouse_matches (
                match_key, queue_id, dataset_patch, dataset_mode, auth_tier,
                duration_s, played_at_ms, winning_team_id, ingested_at, synced_at, updated_at
            ) VALUES ('hn1:2400:1', 2400, '16.23', 'normal', 'logged_in', 900, 1765000000000, 100, '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z');
            """
        )
        for i in range(10):
            conn.execute(
                """
                INSERT INTO warehouse_ledger (
                    match_key, puuid_hash, team_id, hero_id, won,
                    final_items_json, kills, deaths, assists, damage_to_champions, gold_earned,
                    selected_augments_json
                ) VALUES ('hn1:2400:1', ?, ?, ?, ?, '["6655"]', 5, 4, 8, ?, 12000, ?);
                """,
                (f"{i:032x}", 100 if i < 5 else 200, str(10 + i), 1 if i < 5 else 0, 5000 + i * 3000, '["3176","1002"]'),
            )
        conn.execute(
            """
            INSERT INTO warehouse_telemetry (
                dedup_key, match_key, hero_id, dataset_patch, dataset_mode,
                created_at, synced_at
            ) VALUES ('k1', 'dead-session-hash', '10', '16.23', 'normal', '2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z');
            """
        )
    report = audit_warehouse_quality(db_path, known_augment_ids={"1002"})
    assert report["slot_items_coverage_rate"] == 0.0
    assert report["telemetry_join_rate"] == 0.0
    assert report["unknown_augments"][0]["augment_id"] == "3176"
    assert "SLOT_ORDER_ZERO" in report["alerts"]
    assert "TELEMETRY_JOIN_ZERO" in report["alerts"]
