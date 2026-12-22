"""Read-only quality audit for local flywheel_warehouse.db (coverage, telemetry join, augments, graph connectivity)."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Iterator

_BUNDLED_AUGMENTS_GLOB = ("build", "bundled_seed", "datasets")
_BUNDLED_CDRAGON_AUGMENTS_PATH = ("build", "bundled_seed", "static", "cdragon_augments.json")
IGNORED_INTERNAL_AUGMENT_IDS: frozenset[str] = frozenset({"3176"})


@contextmanager
def _ro_conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000;")
        yield conn
    finally:
        conn.close()


def _table_cols(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    return {str(r["name"]) for r in rows}


def _load_default_known_augments() -> set[str]:
    repo_root = Path(__file__).resolve().parents[3]
    ds_root = repo_root.joinpath(*_BUNDLED_AUGMENTS_GLOB)
    known: set[str] = set()
    if ds_root.is_dir():
        for aug_file in ds_root.glob("*/*/augments.json"):
            if not aug_file.is_file():
                continue
            try:
                raw = json.loads(aug_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(raw, dict):
                for k in raw:
                    ks = str(k).strip()
                    if ks:
                        known.add(ks)

    cdragon_file = repo_root.joinpath(*_BUNDLED_CDRAGON_AUGMENTS_PATH)
    if cdragon_file.is_file():
        try:
            raw_cdragon = json.loads(cdragon_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw_cdragon = None
        entries = (
            raw_cdragon
            if isinstance(raw_cdragon, list)
            else (list(raw_cdragon.values()) if isinstance(raw_cdragon, dict) else [])
        )
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if not str(entry.get("nameTRA") or "").strip():
                continue
            aid = str(entry.get("id") or "").strip()
            if aid and aid != "0":
                known.add(aid)
    return known


def _compute_graph_stats(match_players: dict[str, list[str]]) -> tuple[int, int, int, float]:
    """Compute distinct players, connected components, and largest component share via union-find."""
    parent: dict[str, str] = {}
    rank: dict[str, int] = {}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        if rank[ra] < rank[rb]:
            ra, rb = rb, ra
        parent[rb] = ra
        if rank[ra] == rank[rb]:
            rank[ra] += 1

    for plist in match_players.values():
        clean = [p for p in plist if p]
        if not clean:
            continue
        for p in clean:
            if p not in parent:
                parent[p] = p
                rank[p] = 0
        head = clean[0]
        for p in clean[1:]:
            union(head, p)

    total = len(parent)
    if total == 0:
        return 0, 0, 0, 0.0
    comp_sizes: Counter[str] = Counter(find(p) for p in parent)
    largest = max(comp_sizes.values())
    return total, len(comp_sizes), largest, round(largest / total, 4)


def audit_warehouse_quality(
    db_path: Path | str,
    *,
    known_augment_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Audit flywheel_warehouse.db coverage, telemetry join rate, unknown augments, graph fragments, and alerts."""
    db_file = Path(db_path)
    if str(db_path) == ":memory:" or not db_file.is_file():
        return {
            "exists": False,
            "matches_total": 0,
            "ledger_rows_total": 0,
            "final_items_coverage_rate": 0.0,
            "slot_items_coverage_rate": 0.0,
            "combat_ext_coverage_rate": 0.0,
            "lobby_prior_coverage_rate": 0.0,
            "telemetry_rows_total": 0,
            "telemetry_joined_rows": 0,
            "telemetry_join_rate": 0.0,
            "augment_catalog_hit_rate": 0.0,
            "unknown_augments": [],
            "ignored_internal_augment_hits": {},
            "region_breakdown": {},
            "players_total": 0,
            "players_ge5_games": 0,
            "connected_components": 0,
            "largest_component_players": 0,
            "largest_component_share": 0.0,
            "role_perf_spread": 0.0,
            "alerts": [],
        }

    use_default_catalog = known_augment_ids is None
    known_augs = (
        {str(x).strip() for x in known_augment_ids if str(x).strip()}
        if known_augment_ids is not None
        else _load_default_known_augments()
    )
    ignored_internal_hits: Counter[str] = Counter()

    with _ro_conn(db_file) as conn:
        m_cols = _table_cols(conn, "warehouse_matches")
        l_cols = _table_cols(conn, "warehouse_ledger")
        t_cols = _table_cols(conn, "warehouse_telemetry")

        matches_total = 0
        lobby_prior_matches = 0
        region_counts: Counter[str] = Counter()
        match_dur: dict[str, int] = {}
        if m_cols:
            has_prior = "lobby_prior_json" in m_cols
            has_dur = "duration_s" in m_cols
            q_cols = ["match_key"]
            q_cols.append("lobby_prior_json" if has_prior else "'' AS lobby_prior_json")
            q_cols.append("duration_s" if has_dur else "900 AS duration_s")
            for row in conn.execute(f"SELECT {', '.join(q_cols)} FROM warehouse_matches;").fetchall():
                matches_total += 1
                mk = str(row["match_key"] or "")
                prefix = mk.split(":", 1)[0].strip().lower() if ":" in mk else "unknown"
                region_counts[prefix or "unknown"] += 1
                match_dur[mk] = max(300, int(row["duration_s"] or 900))
                prior_txt = str(row["lobby_prior_json"] or "").strip()
                if prior_txt not in ("", "{}", "null"):
                    lobby_prior_matches += 1

        ledger_rows = 0
        final_ok = 0
        slot_ok = 0
        combat_ok = 0
        aug_total = 0
        aug_hits = 0
        unknown_augs: Counter[str] = Counter()
        player_games: Counter[str] = Counter()
        match_players: dict[str, list[str]] = {}
        hero_dpm_vals: dict[str, list[float]] = {}
        all_dpms: list[float] = []

        if l_cols:
            has_combat_ext = {"damage_taken", "ally_heal_shield", "cc_time_s"}.issubset(l_cols)
            combat_select = (
                "damage_taken, ally_heal_shield, cc_time_s"
                if has_combat_ext
                else "0 AS damage_taken, 0 AS ally_heal_shield, 0 AS cc_time_s"
            )
            sql = (
                "SELECT match_key, puuid_hash, hero_id, slot1_item, slot2_item, slot3_item, "
                f"final_items_json, selected_augments_json, damage_to_champions, {combat_select} "
                "FROM warehouse_ledger;"
            )
            for row in conn.execute(sql).fetchall():
                ledger_rows += 1
                mk = str(row["match_key"] or "")
                ph = str(row["puuid_hash"] or "").strip().lower()
                hid = str(row["hero_id"] or "").strip()
                if ph:
                    player_games[ph] += 1
                    match_players.setdefault(mk, []).append(ph)

                if str(row["final_items_json"] or "").strip() not in ("", "[]", "null"):
                    final_ok += 1
                if (
                    str(row["slot1_item"] or "").strip()
                    or str(row["slot2_item"] or "").strip()
                    or str(row["slot3_item"] or "").strip()
                ):
                    slot_ok += 1
                if (
                    int(row["damage_taken"] or 0) > 0
                    or int(row["ally_heal_shield"] or 0) > 0
                    or int(row["cc_time_s"] or 0) > 0
                ):
                    combat_ok += 1

                dmg = max(0, int(row["damage_to_champions"] or 0))
                mins = match_dur.get(mk, 900) / 60.0
                if hid and dmg > 0 and mins > 0:
                    dpm = dmg / mins
                    hero_dpm_vals.setdefault(hid, []).append(dpm)
                    all_dpms.append(dpm)

                raw_augs = str(row["selected_augments_json"] or "[]").strip()
                try:
                    parsed_augs = json.loads(raw_augs) if raw_augs else []
                except ValueError:
                    parsed_augs = []
                if isinstance(parsed_augs, list):
                    for aid_raw in parsed_augs:
                        aid = str(aid_raw or "").strip()
                        if not aid or aid == "0":
                            continue
                        if use_default_catalog and aid in IGNORED_INTERNAL_AUGMENT_IDS:
                            ignored_internal_hits[aid] += 1
                            continue
                        aug_total += 1
                        if known_augs and aid in known_augs:
                            aug_hits += 1
                        elif known_augs:
                            unknown_augs[aid] += 1

        telemetry_rows = 0
        telemetry_joined = 0
        if t_cols:
            telemetry_rows = int(conn.execute("SELECT COUNT(*) FROM warehouse_telemetry;").fetchone()[0])
            if m_cols and "match_key" in t_cols and "match_key" in m_cols:
                telemetry_joined = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM warehouse_telemetry t "
                        "JOIN warehouse_matches m ON t.match_key = m.match_key;"
                    ).fetchone()[0]
                )

    final_cov = round(final_ok / ledger_rows, 4) if ledger_rows > 0 else 0.0
    slot_cov = round(slot_ok / ledger_rows, 4) if ledger_rows > 0 else 0.0
    combat_cov = round(combat_ok / ledger_rows, 4) if ledger_rows > 0 else 0.0
    prior_cov = round(lobby_prior_matches / matches_total, 4) if matches_total > 0 else 0.0
    join_rate = round(telemetry_joined / telemetry_rows, 4) if telemetry_rows > 0 else 0.0
    aug_hit_rate = round(aug_hits / aug_total, 4) if aug_total > 0 else 0.0

    players_total, components, largest_comp, largest_share = _compute_graph_stats(match_players)
    players_ge5 = sum(1 for c in player_games.values() if c >= 5)

    role_perf_spread = 0.0
    if len(all_dpms) >= 20:
        g_mean = sum(all_dpms) / len(all_dpms)
        g_var = sum((x - g_mean) ** 2 for x in all_dpms) / len(all_dpms)
        g_std = math.sqrt(g_var) if g_var > 0 else 1.0
        hero_z_means = [
            ((sum(vals) / len(vals)) - g_mean) / g_std
            for vals in hero_dpm_vals.values()
            if len(vals) >= 10
        ]
        if len(hero_z_means) >= 2:
            role_perf_spread = round(max(hero_z_means) - min(hero_z_means), 4)

    alerts: list[str] = []
    if ledger_rows > 0:
        if slot_cov == 0.0:
            alerts.append("SLOT_ORDER_ZERO")
        if combat_cov == 0.0:
            alerts.append("COMBAT_EXT_ZERO")
    if telemetry_rows > 0:
        if telemetry_joined == 0:
            alerts.append("TELEMETRY_JOIN_ZERO")
        elif join_rate < 0.5:
            alerts.append("TELEMETRY_JOIN_LOW")
    if players_total >= 50 and largest_share < 0.5:
        alerts.append("GRAPH_FRAGMENTED")

    return {
        "exists": True,
        "matches_total": matches_total,
        "ledger_rows_total": ledger_rows,
        "final_items_coverage_rate": final_cov,
        "slot_items_coverage_rate": slot_cov,
        "combat_ext_coverage_rate": combat_cov,
        "lobby_prior_coverage_rate": prior_cov,
        "telemetry_rows_total": telemetry_rows,
        "telemetry_joined_rows": telemetry_joined,
        "telemetry_join_rate": join_rate,
        "augment_catalog_hit_rate": aug_hit_rate,
        "unknown_augments": [
            {"augment_id": aid, "count": cnt} for aid, cnt in unknown_augs.most_common(10)
        ],
        "ignored_internal_augment_hits": dict(ignored_internal_hits.most_common()),
        "region_breakdown": dict(region_counts.most_common()),
        "players_total": players_total,
        "players_ge5_games": players_ge5,
        "connected_components": components,
        "largest_component_players": largest_comp,
        "largest_component_share": largest_share,
        "role_perf_spread": role_perf_spread,
        "alerts": alerts,
    }
