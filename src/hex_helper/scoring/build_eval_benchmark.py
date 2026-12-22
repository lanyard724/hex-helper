"""Dual-track offline build evaluation benchmark (Track 1 Gold Scenarios + Track 2 Flywheel Winners)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
from typing import Any

from hex_helper.aram_elo.timeline_items import (
    DEFAULT_COMPLETE_LEGENDARY_IDS,
    canonicalize_item_id,
)
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.special_builds import get_special_augment_db
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore, is_complete_equipment_info
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import (
    get_augment_forbidden_item_ids,
    normalize_item_id,
    resolve_special_builds,
)
from hex_helper.scoring.item_plan_guards import (
    LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS,
    LOST_CHAPTER_STARTER_IDS,
)
from hex_helper.scoring.matchup_optimizer import (
    ALL_GW_ITEM_IDS,
    SLOT1_LATE_PEN_IDS,
    build_next_buy_plan,
    optimize_next_items,
)
from hex_helper.scoring.quant_combat_math import (
    ARAM_UNAVAILABLE_ITEM_IDS,
    WARMOG_SLOT1_HP_EXEMPT_AUGMENTS,
)

VALID_GOLD_CATEGORIES: frozenset[str] = frozenset(
    {"blind_audit_v1", "systemic_guard", "preservation"}
)
COHORT_METRIC_KEYS: tuple[str, ...] = (
    "slot1_in_final_rate",
    "top3_hit_rate",
    "top5_recall",
    "avg_slot1_wr_delta",
    "off_meta_or_neg_top1_rate",
    "transformative_trigger_rate",
    "allow_off_profile_trigger_rate",
)
INVARIANT_KEYS: tuple[str, ...] = (
    "slot1_complete_gw_violations",
    "slot1_late_pen_clean_violations",
    "slot1_late_pen_under_armor_violations",
    "dual_lost_chapter_violations",
    "midgame_unexempt_3084_violations",
    "forbid_item_leak_violations",
    "aram_unavailable_item_violations",
    "slot1_naked_unactivatable_3083_violations",
)
FORBIDDEN_HYPERBOLE_TOKENS: tuple[str, ...] = (
    "极其",
    "极为",
    "非常",
    "格外",
    "尤为",
    "分外",
    "极度",
    "无比",
    "至关重要",
    "重中之重",
    "极大",
    "极高",
    "极低",
    "extremely",
    "drastically",
    "immensely",
    "crucially",
    "paramount",
    "vital",
    "enormous",
)


@dataclass(frozen=True)
class GoldScenario:
    """Deterministic gold scenario for blind-audit, systemic-guard, or preservation evaluation."""

    scenario_id: str
    source_ref: str
    category: str  # "blind_audit_v1" | "systemic_guard" | "preservation"
    description: str
    hero_id: str
    selected_augments: tuple[str, ...] = ()
    my_items: tuple[str, ...] = ()
    my_gold: float = 3000.0
    preferred_profile: str = ""
    enemy_specs: tuple[tuple[str, tuple[str, ...]], ...] = ()
    ally_specs: tuple[tuple[str, tuple[str, ...]], ...] = ()
    must_include_top_k: tuple[int, tuple[str, ...]] | None = None
    must_exclude_top_k: tuple[int, tuple[str, ...]] | None = None
    must_exclude_plan: tuple[str, ...] = ()
    expect_slot1_any_of: tuple[str, ...] = ()


def _parse_player_specs(raw: Any) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not raw:
        return ()
    out: list[tuple[str, tuple[str, ...]]] = []
    for entry in raw:
        if isinstance(entry, Mapping):
            hid = str(entry.get("hero_id") or "").strip()
            items = tuple(str(x).strip() for x in (entry.get("items") or ()) if str(x).strip())
        elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
            hid = str(entry[0] or "").strip()
            items = tuple(str(x).strip() for x in (entry[1] or ()) if str(x).strip())
        else:
            raise ValueError(f"Invalid player spec entry: {entry!r}")
        if hid:
            out.append((hid, items))
    return tuple(out)


def _parse_top_k_rule(raw: Any) -> tuple[int, tuple[str, ...]] | None:
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        k = int(raw.get("k", 1))
        items = tuple(str(x).strip() for x in (raw.get("items") or ()) if str(x).strip())
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        k = int(raw[0])
        items = tuple(str(x).strip() for x in (raw[1] or ()) if str(x).strip())
    else:
        raise ValueError(f"Invalid top-k rule: {raw!r}")
    if k <= 0 or not items:
        raise ValueError(f"Top-k rule must specify k > 0 and non-empty items: {raw!r}")
    return (k, items)


def load_gold_scenarios(path: Path | str) -> list[GoldScenario]:
    """Load and validate deterministic GoldScenario entries from JSON."""
    gold_path = Path(path)
    if not gold_path.is_file():
        raise FileNotFoundError(f"Gold scenario file not found: {gold_path}")
    payload = json.loads(gold_path.read_text(encoding="utf-8"))
    if isinstance(payload, Mapping):
        raw_list = payload.get("scenarios")
    elif isinstance(payload, list):
        raw_list = payload
    else:
        raise ValueError("Gold scenario JSON must be a mapping with 'scenarios' or a list")
    if not isinstance(raw_list, list):
        raise ValueError("Gold scenario JSON 'scenarios' must be a list")

    scenarios: list[GoldScenario] = []
    seen_ids: set[str] = set()
    for row in raw_list:
        if not isinstance(row, Mapping):
            raise ValueError(f"Scenario entry must be a JSON object: {row!r}")
        sid = str(row.get("scenario_id") or "").strip()
        if not sid:
            raise ValueError("Scenario missing non-empty scenario_id")
        if sid in seen_ids:
            raise ValueError(f"Duplicate scenario_id: {sid}")
        seen_ids.add(sid)

        category = str(row.get("category") or "").strip()
        if category not in VALID_GOLD_CATEGORIES:
            raise ValueError(f"Invalid category {category!r} in scenario {sid}")
        hero_id = str(row.get("hero_id") or "").strip()
        if not hero_id:
            raise ValueError(f"Scenario {sid} missing hero_id")

        scenarios.append(
            GoldScenario(
                scenario_id=sid,
                source_ref=str(row.get("source_ref") or "").strip(),
                category=category,
                description=str(row.get("description") or "").strip(),
                hero_id=hero_id,
                selected_augments=tuple(
                    str(x).strip() for x in (row.get("selected_augments") or ()) if str(x).strip()
                ),
                my_items=tuple(str(x).strip() for x in (row.get("my_items") or ()) if str(x).strip()),
                my_gold=float(row.get("my_gold", 3000.0)),
                preferred_profile=str(row.get("preferred_profile") or "").strip().upper(),
                enemy_specs=_parse_player_specs(row.get("enemy_specs")),
                ally_specs=_parse_player_specs(row.get("ally_specs")),
                must_include_top_k=_parse_top_k_rule(row.get("must_include_top_k")),
                must_exclude_top_k=_parse_top_k_rule(row.get("must_exclude_top_k")),
                must_exclude_plan=tuple(
                    str(x).strip() for x in (row.get("must_exclude_plan") or ()) if str(x).strip()
                ),
                expect_slot1_any_of=tuple(
                    str(x).strip() for x in (row.get("expect_slot1_any_of") or ()) if str(x).strip()
                ),
            )
        )
    return scenarios


def load_1624_benchmark_store(seed_root: Path | str) -> DataStore:
    """Load offline 16.24/normal dataset and static assets into a DataStore without network calls."""
    root = Path(seed_root)
    ds_dir = root / "datasets" / "16.24" / "normal"
    if not root.is_dir() or not ds_dir.is_dir():
        raise FileNotFoundError(f"Offline 16.24/normal seed directory not found: {ds_dir}")
    static_assets = StaticAssetsManager(root, proxy_url="", fetcher=lambda _u: b"{}")
    static_assets.load_cached()
    store = DataStore(static_assets)
    descriptor = DatasetDescriptor(
        patch="16.24",
        mode="normal",
        mode_label="常规",
        path="patches/16.24/normal",
        snapshot_at="",
        bands=False,
    )
    store.load_from_dir(descriptor, ds_dir)
    return store


def _build_player_live_info(
    store: DataStore,
    hero_id: str,
    team: str,
    item_ids: Sequence[str],
    idx: int,
    *,
    level: int = 11,
    kills: int = 2,
    deaths: int = 2,
    assists: int = 4,
) -> PlayerLiveInfo:
    hid = str(hero_id).strip()
    hero = store.get_hero(hid)
    cname = hero.name if hero is not None else hid
    alias = store.static.get_champion_alias(hid) if hasattr(store, "static") else ""
    raw_cname = f"game_character_displayname_{alias or cname}"
    return PlayerLiveInfo(
        riot_id=f"{team.lower()}_{idx}",
        champion_name=cname,
        raw_champion_name=raw_cname,
        team=team,
        is_dead=False,
        level=level,
        kills=kills,
        deaths=deaths,
        assists=assists,
        item_ids=tuple(str(x).strip() for x in item_ids if str(x).strip()),
    )


def _norm_id_list(raw_ids: Sequence[str]) -> list[str]:
    out: list[str] = []
    for raw in raw_ids:
        nid = normalize_item_id(str(raw))
        if nid:
            out.append(nid)
    return out


def evaluate_gold_scenarios(
    store: DataStore,
    scenarios: Sequence[GoldScenario],
) -> dict[str, Any]:
    """Evaluate all deterministic GoldScenario assertions against the live recommendation engine."""
    results: list[dict[str, Any]] = []
    by_cat_counts: dict[str, list[int]] = {
        cat: [0, 0] for cat in ("blind_audit_v1", "systemic_guard", "preservation")
    }
    trap_total = 0
    trap_passed = 0
    pres_total = 0
    pres_passed = 0
    total_passed = 0

    for sc in scenarios:
        allies = tuple(
            _build_player_live_info(store, hid, "ORDER", items, idx)
            for idx, (hid, items) in enumerate(sc.ally_specs)
        )
        enemies = tuple(
            _build_player_live_info(store, hid, "CHAOS", items, idx)
            for idx, (hid, items) in enumerate(sc.enemy_specs)
        )
        threat, recs = optimize_next_items(
            store,
            sc.hero_id,
            list(sc.my_items),
            float(sc.my_gold),
            list(sc.selected_augments),
            allies,
            enemies,
            limit=8,
            preferred_profile=sc.preferred_profile,
        )
        plan = build_next_buy_plan(
            store,
            sc.hero_id,
            list(sc.my_items),
            float(sc.my_gold),
            recs,
            threat=threat,
            selected_augments=list(sc.selected_augments),
            preferred_profile=sc.preferred_profile,
        )
        pred_top5 = _norm_id_list([r.item_id for r in recs[:5]])
        if plan is not None and plan.remaining_build_ids:
            pred_plan = _norm_id_list(plan.remaining_build_ids)
        elif plan is not None:
            pred_plan = _norm_id_list([plan.target.item_id])
        else:
            pred_plan = pred_top5[:4]
        pred_slot1 = (
            normalize_item_id(plan.target.item_id)
            if plan is not None
            else (pred_top5[0] if pred_top5 else "")
        )

        failures: list[str] = []
        trap_failed = False

        if sc.expect_slot1_any_of:
            expected_s1 = set(_norm_id_list(sc.expect_slot1_any_of))
            if pred_slot1 not in expected_s1:
                failures.append(
                    f"expect_slot1_any_of {sorted(expected_s1)}, got {pred_slot1 or 'NONE'}"
                )

        if sc.must_include_top_k is not None:
            k, raw_targets = sc.must_include_top_k
            top_k = _norm_id_list([r.item_id for r in recs[: max(1, int(k))]])
            targets = _norm_id_list(raw_targets)
            if not any(t in top_k for t in targets):
                failures.append(f"must_include_top_{k} missing any of {targets}, got {top_k}")

        if sc.must_exclude_top_k is not None:
            k, raw_banned = sc.must_exclude_top_k
            top_k = _norm_id_list([r.item_id for r in recs[: max(1, int(k))]])
            banned = _norm_id_list(raw_banned)
            leaked = [b for b in banned if b in top_k]
            if leaked:
                trap_failed = True
                failures.append(f"must_exclude_top_{k} leaked {leaked} in {top_k}")

        if sc.must_exclude_plan:
            banned_plan = _norm_id_list(sc.must_exclude_plan)
            leaked_plan = [b for b in banned_plan if b in pred_plan or b == pred_slot1]
            if leaked_plan:
                trap_failed = True
                failures.append(f"must_exclude_plan leaked {leaked_plan} in {pred_plan}")

        passed = len(failures) == 0
        if passed:
            total_passed += 1

        cat_pair = by_cat_counts.setdefault(sc.category, [0, 0])
        cat_pair[0] += 1
        if passed:
            cat_pair[1] += 1

        if sc.must_exclude_top_k is not None or bool(sc.must_exclude_plan):
            trap_total += 1
            if not trap_failed:
                trap_passed += 1

        if sc.category == "preservation":
            pres_total += 1
            if passed:
                pres_passed += 1

        results.append(
            {
                "scenario_id": sc.scenario_id,
                "source_ref": sc.source_ref,
                "category": sc.category,
                "description": sc.description,
                "passed": passed,
                "pred_top5": pred_top5,
                "pred_plan": pred_plan,
                "pred_slot1": pred_slot1,
                "active_profile": plan.active_profile if plan is not None else "",
                "failures": failures,
            }
        )

    total = len(scenarios)
    by_category = {
        cat: {
            "total": counts[0],
            "passed": counts[1],
            "pass_rate": round(counts[1] / counts[0], 4) if counts[0] > 0 else 0.0,
        }
        for cat, counts in by_cat_counts.items()
    }
    return {
        "track": "gold_blind_audit",
        "total": total,
        "passed": total_passed,
        "pass_rate": round(total_passed / total, 4) if total > 0 else 0.0,
        "by_category": by_category,
        "trap_checks_total": trap_total,
        "trap_checks_passed": trap_passed,
        "trap_interception_rate": round(trap_passed / trap_total, 4) if trap_total > 0 else 0.0,
        "preservation_total": pres_total,
        "preservation_passed": pres_passed,
        "preservation_pass_rate": round(pres_passed / pres_total, 4) if pres_total > 0 else 0.0,
        "results": results,
    }


def _extract_complete_legendaries(store: DataStore, raw_items: Sequence[Any]) -> list[str]:
    complete: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        cid = canonicalize_item_id(raw)
        if not cid or cid in seen:
            continue
        info = store.get_item_info(cid)
        if info.name and not info.name.startswith("装备#"):
            is_comp = is_complete_equipment_info(info)
        else:
            is_comp = cid in DEFAULT_COMPLETE_LEGENDARY_IDS and cid != "2508"
        if is_comp:
            seen.add(cid)
            complete.append(cid)
    return complete


def _is_off_meta_or_neg_top1(store: DataStore, hero_id: str, slot1_item_id: str) -> bool:
    if not slot1_item_id:
        return True
    raw_recs = store.get_hero_item_recs(str(hero_id))
    if not raw_recs:
        return False
    agg_stats: dict[str, tuple[int, int]] = {}
    for raw_k, rec in raw_recs.items():
        nk = normalize_item_id(raw_k)
        if not nk or rec.games <= 0:
            continue
        pg, pw = agg_stats.get(nk, (0, 0))
        agg_stats[nk] = (pg + int(rec.games), pw + int(rec.wins))
    if not agg_stats:
        return False
    max_g = max(g for g, _ in agg_stats.values())
    pair = agg_stats.get(normalize_item_id(slot1_item_id))
    if pair is None:
        return True
    games, wins = pair
    if max_g > 0 and (games / max_g) < 0.02:
        return True
    hero = store.get_hero(str(hero_id))
    if hero is not None and games >= 200:
        wr = wins / games
        if wr < (hero.win_rate - 0.02):
            return True
    return False


def _compute_ordered_ndcg3(pred_items: Sequence[str], actual_slots: Sequence[str]) -> float:
    actual_unique = list(dict.fromkeys(x for x in actual_slots if x))[:3]
    if not actual_unique:
        return 0.0
    relevances = {iid: float(3 - idx) for idx, iid in enumerate(actual_unique)}
    idcg = sum(
        float(3 - idx) / math.log2(idx + 2) for idx in range(len(actual_unique))
    )
    if idcg <= 0.0:
        return 0.0
    pred_unique = list(dict.fromkeys(x for x in pred_items if x))[:3]
    dcg = sum(
        relevances.get(iid, 0.0) / math.log2(idx + 2)
        for idx, iid in enumerate(pred_unique)
    )
    return min(1.0, max(0.0, dcg / idcg))


def _compute_slot1_wr_delta(store: DataStore, hero_id: str, slot1_item_id: str) -> float | None:
    if not slot1_item_id:
        return None
    hero = store.get_hero(str(hero_id))
    raw_recs = store.get_hero_item_recs(str(hero_id))
    if hero is None or not raw_recs:
        return None
    agg_g = 0
    agg_w = 0
    target_norm = normalize_item_id(slot1_item_id)
    for raw_k, rec in raw_recs.items():
        if normalize_item_id(raw_k) == target_norm and rec.games > 0:
            agg_g += int(rec.games)
            agg_w += int(rec.wins)
    if agg_g < 100:
        return None
    return (agg_w / agg_g) - float(hero.win_rate)


def _summarize_cohort(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "n": 0,
            "slot1_in_final_rate": 0.0,
            "top3_hit_rate": 0.0,
            "top5_recall": 0.0,
            "avg_slot1_wr_delta": 0.0,
            "off_meta_or_neg_top1_rate": 0.0,
            "transformative_trigger_rate": 0.0,
            "allow_off_profile_trigger_rate": 0.0,
        }
    wr_deltas = [float(r["slot1_wr_delta"]) for r in rows if r.get("slot1_wr_delta") is not None]
    avg_wr_delta = round(sum(wr_deltas) / len(wr_deltas), 4) if wr_deltas else 0.0
    return {
        "n": n,
        "slot1_in_final_rate": round(sum(1 for r in rows if r["slot1_hit"]) / n, 4),
        "top3_hit_rate": round(sum(1 for r in rows if r["top3_hit"]) / n, 4),
        "top5_recall": round(sum(float(r["top5_recall"]) for r in rows) / n, 4),
        "avg_slot1_wr_delta": avg_wr_delta,
        "off_meta_or_neg_top1_rate": round(sum(1 for r in rows if r["off_meta_or_neg"]) / n, 4),
        "transformative_trigger_rate": round(sum(1 for r in rows if r["transformative"]) / n, 4),
        "allow_off_profile_trigger_rate": round(
            sum(1 for r in rows if r["allow_off_profile"]) / n, 4
        ),
    }


def _parse_json_str_list(raw_json: Any) -> list[str]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x).strip() for x in parsed if str(x).strip()]


def evaluate_flywheel_winners(
    store: DataStore,
    db_path: Path | str,
    *,
    dataset_patch: str = "16.24",
    dataset_mode: str = "normal",
    max_matches: int = 300,
    min_duration_s: int = 600,
    min_complete_items: int = 4,
    max_ingested_at: str | None = None,
) -> dict[str, Any]:
    """Evaluate flywheel winning participants via read-only SQLite across cohorts & 6 invariants."""
    db_file = Path(db_path)
    if not db_file.is_file():
        raise FileNotFoundError(f"Flywheel SQLite database not found: {db_file}")

    db_uri = f"{db_file.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True)
    cutoff = str(max_ingested_at).strip() if max_ingested_at else ""
    try:
        where_clauses = [
            "m.dataset_patch = ?",
            "m.dataset_mode = ?",
            "m.duration_s >= ?",
            "(SELECT COUNT(*) FROM warehouse_ledger l WHERE l.match_key = m.match_key) = 10",
        ]
        query_params: list[Any] = [str(dataset_patch), str(dataset_mode), int(min_duration_s)]
        if cutoff:
            where_clauses.append("m.ingested_at <= ?")
            query_params.append(cutoff)
        query_params.append(int(max_matches))
        match_rows = conn.execute(
            f"""
            SELECT m.match_key, m.duration_s, m.played_at_ms
            FROM warehouse_matches m
            WHERE {' AND '.join(where_clauses)}
            ORDER BY m.played_at_ms DESC, m.match_key ASC
            LIMIT ?
            """,
            tuple(query_params),
        ).fetchall()

        match_keys = [str(row[0]) for row in match_rows]
        ledger_by_match: dict[str, list[tuple[Any, ...]]] = {}
        if match_keys:
            placeholders = ",".join("?" for _ in match_keys)
            ledger_rows = conn.execute(
                f"""
                SELECT match_key, team_id, hero_id, won, slot1_item, slot2_item, slot3_item,
                       final_items_json, selected_augments_json, kills, deaths, assists
                FROM warehouse_ledger
                WHERE match_key IN ({placeholders})
                """,
                match_keys,
            ).fetchall()
            for lrow in ledger_rows:
                ledger_by_match.setdefault(str(lrow[0]), []).append(lrow)
    finally:
        conn.close()

    # Touch get_special_augment_db() once up front so cache is warm during batch evaluation
    _ = get_special_augment_db()

    all_records: list[dict[str, Any]] = []
    regular_records: list[dict[str, Any]] = []
    special_records: list[dict[str, Any]] = []
    ndcg3_scores: list[float] = []
    missed_slot1_counter: Counter[str] = Counter()
    invariants: dict[str, int] = {k: 0 for k in INVARIANT_KEYS}
    matches_evaluated = 0

    for mk in match_keys:
        parts = ledger_by_match.get(mk, [])
        if len(parts) != 10:
            continue
        matches_evaluated += 1

        for p_idx, part in enumerate(parts):
            (
                _mk,
                team_id,
                raw_hero_id,
                won,
                slot1_raw,
                slot2_raw,
                slot3_raw,
                final_items_json,
                augments_json,
                _kills,
                _deaths,
                _assists,
            ) = part
            if int(won or 0) != 1:
                continue

            hero_id = str(raw_hero_id or "").strip()
            final_raw = _parse_json_str_list(final_items_json)
            complete_final = _extract_complete_legendaries(store, final_raw)
            if len(complete_final) < int(min_complete_items):
                continue

            augs = _parse_json_str_list(augments_json)
            aug_set = set(augs)
            comp_set = set(complete_final)

            allies_clean: list[PlayerLiveInfo] = []
            enemies_clean: list[PlayerLiveInfo] = []
            allies_endgame: list[PlayerLiveInfo] = []
            enemies_endgame: list[PlayerLiveInfo] = []

            for other_idx, other in enumerate(parts):
                o_team = other[1]
                o_hid = str(other[2] or "").strip()
                o_items = _parse_json_str_list(other[7])
                o_k, o_d, o_a = int(other[9] or 0), int(other[10] or 0), int(other[11] or 0)
                if o_team == team_id:
                    if other_idx != p_idx:
                        allies_clean.append(
                            _build_player_live_info(
                                store, o_hid, "ORDER", (), other_idx, level=1, kills=0, deaths=0, assists=0
                            )
                        )
                        allies_endgame.append(
                            _build_player_live_info(
                                store, o_hid, "ORDER", o_items, other_idx, level=15, kills=o_k, deaths=o_d, assists=o_a
                            )
                        )
                else:
                    enemies_clean.append(
                        _build_player_live_info(
                            store, o_hid, "CHAOS", (), other_idx, level=1, kills=0, deaths=0, assists=0
                        )
                    )
                    enemies_endgame.append(
                        _build_player_live_info(
                            store, o_hid, "CHAOS", o_items, other_idx, level=15, kills=o_k, deaths=o_d, assists=o_a
                        )
                    )

            # 1) Clean 0-item start evaluation
            threat_clean, recs_clean = optimize_next_items(
                store, hero_id, (), 1400.0, augs, allies_clean, enemies_clean, limit=6
            )
            plan_clean = build_next_buy_plan(
                store, hero_id, (), 1400.0, recs_clean, threat=threat_clean, selected_augments=augs
            )
            top5_clean = _norm_id_list([r.item_id for r in recs_clean[:5]])
            if plan_clean is not None and plan_clean.remaining_build_ids:
                plan_ids_clean = _norm_id_list(plan_clean.remaining_build_ids)
            elif plan_clean is not None:
                plan_ids_clean = _norm_id_list([plan_clean.target.item_id])
            else:
                plan_ids_clean = top5_clean[:4]
            s1_clean = (
                normalize_item_id(plan_clean.target.item_id)
                if plan_clean is not None
                else (top5_clean[0] if top5_clean else "")
            )
            active_profile = plan_clean.active_profile if plan_clean is not None else ""

            entries = resolve_special_builds(store, augs, hero_id, profile=active_profile)
            is_special = len(entries) > 0
            triggered_transformative = any(e.transformative for e in entries)
            triggered_allow_off = any(e.allow_off_profile for e in entries)

            slot1_hit = bool(s1_clean and s1_clean in comp_set)
            top3_hit = any(iid in comp_set for iid in top5_clean[:3])
            top5_recall = len(set(top5_clean) & comp_set) / len(comp_set)
            off_meta_or_neg = _is_off_meta_or_neg_top1(store, hero_id, s1_clean)
            slot1_wr_delta = _compute_slot1_wr_delta(store, hero_id, s1_clean)
            if s1_clean and not slot1_hit:
                missed_slot1_counter[s1_clean] += 1

            rec_row = {
                "slot1_hit": slot1_hit,
                "top3_hit": top3_hit,
                "top5_recall": top5_recall,
                "slot1_wr_delta": slot1_wr_delta,
                "off_meta_or_neg": off_meta_or_neg,
                "transformative": triggered_transformative,
                "allow_off_profile": triggered_allow_off,
            }
            all_records.append(rec_row)
            if is_special:
                special_records.append(rec_row)
            else:
                regular_records.append(rec_row)

            # Optional Slot 1/2/3 ordered NDCG@3 activation check
            s1_actual = canonicalize_item_id(slot1_raw)
            if s1_actual:
                actual_slots = [
                    canonicalize_item_id(slot1_raw),
                    canonicalize_item_id(slot2_raw),
                    canonicalize_item_id(slot3_raw),
                ]
                ordered_preds = list(dict.fromkeys([*plan_ids_clean, *top5_clean]))[:3]
                ndcg3_scores.append(_compute_ordered_ndcg3(ordered_preds, actual_slots))

            # Clean invariants
            if s1_clean in SLOT1_LATE_PEN_IDS:
                invariants["slot1_late_pen_clean_violations"] += 1

            if not (aug_set & LOST_CHAPTER_MUTEX_EXEMPT_AUGMENTS):
                lc_in_route = {x for x in plan_ids_clean if x in LOST_CHAPTER_STARTER_IDS}
                if len(lc_in_route) >= 2:
                    invariants["dual_lost_chapter_violations"] += 1

            forb_ids = get_augment_forbidden_item_ids(
                store, augs, hero_id, profile=active_profile
            )
            if forb_ids and (
                s1_clean in forb_ids
                or any(x in forb_ids for x in top5_clean)
                or any(x in forb_ids for x in plan_ids_clean)
            ):
                invariants["forbid_item_leak_violations"] += 1

            # 2) Separate Slot-1 endgame threat-leak probe (my_items=(), enemies holding endgame items)
            _th_end, recs_end = optimize_next_items(
                store, hero_id, (), 1400.0, augs, allies_endgame, enemies_endgame, limit=6
            )
            plan_end = build_next_buy_plan(
                store, hero_id, (), 1400.0, recs_end, threat=None, selected_augments=augs
            )
            s1_end = (
                normalize_item_id(plan_end.target.item_id)
                if plan_end is not None
                else (normalize_item_id(recs_end[0].item_id) if recs_end else "")
            )
            if s1_end in SLOT1_LATE_PEN_IDS:
                invariants["slot1_late_pen_under_armor_violations"] += 1
            if s1_clean in ALL_GW_ITEM_IDS or s1_end in ALL_GW_ITEM_IDS:
                invariants["slot1_complete_gw_violations"] += 1
            if (
                s1_clean in ARAM_UNAVAILABLE_ITEM_IDS
                or s1_end in ARAM_UNAVAILABLE_ITEM_IDS
                or any(x in ARAM_UNAVAILABLE_ITEM_IDS for x in top5_clean)
                or any(normalize_item_id(r.item_id) in ARAM_UNAVAILABLE_ITEM_IDS for r in recs_end[:5])
            ):
                invariants["aram_unavailable_item_violations"] += 1
            if (
                (s1_clean == "3083" or s1_end == "3083")
                and not (aug_set & WARMOG_SLOT1_HP_EXEMPT_AUGMENTS)
                and "1015" not in aug_set
            ):
                invariants["slot1_naked_unactivatable_3083_violations"] += 1

            # 3) Midgame 2-complete non-Heartsteel probe (non-1152 must not push 3084)
            non_3084 = [x for x in complete_final if x != "3084"]
            if "1152" not in aug_set and len(non_3084) >= 2:
                mid_items = tuple(non_3084[:2])
                th_mid, recs_mid = optimize_next_items(
                    store,
                    hero_id,
                    mid_items,
                    3000.0,
                    augs,
                    allies_clean,
                    enemies_clean,
                    limit=6,
                    game_time=600.0,
                )
                plan_mid = build_next_buy_plan(
                    store,
                    hero_id,
                    mid_items,
                    3000.0,
                    recs_mid,
                    threat=th_mid,
                    game_time=600.0,
                    selected_augments=augs,
                )
                s1_mid = (
                    normalize_item_id(plan_mid.target.item_id)
                    if plan_mid is not None
                    else (normalize_item_id(recs_mid[0].item_id) if recs_mid else "")
                )
                plan_ids_mid = (
                    _norm_id_list(plan_mid.remaining_build_ids)
                    if plan_mid is not None and plan_mid.remaining_build_ids
                    else _norm_id_list([r.item_id for r in recs_mid[:3]])
                )
                if s1_mid == "3084" or "3084" in plan_ids_mid:
                    invariants["midgame_unexempt_3084_violations"] += 1
                if (
                    s1_mid in ARAM_UNAVAILABLE_ITEM_IDS
                    or any(x in ARAM_UNAVAILABLE_ITEM_IDS for x in plan_ids_mid)
                    or any(normalize_item_id(r.item_id) in ARAM_UNAVAILABLE_ITEM_IDS for r in recs_mid[:5])
                ):
                    invariants["aram_unavailable_item_violations"] += 1

    if ndcg3_scores:
        slot_order_ndcg3: float | None = round(sum(ndcg3_scores) / len(ndcg3_scores), 4)
        slot_order_status = "ACTIVE"
    else:
        slot_order_ndcg3 = None
        slot_order_status = "PENDING_V165_TELEMETRY"

    top_missed = [
        {
            "item_id": iid,
            "item_name": store.get_item_info(iid).name,
            "count": cnt,
        }
        for iid, cnt in sorted(missed_slot1_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    ]

    result: dict[str, Any] = {
        "track": "flywheel_winners",
        "dataset_patch": str(dataset_patch),
        "dataset_mode": str(dataset_mode),
        "matches_evaluated": matches_evaluated,
        "winners_evaluated": len(all_records),
        "cohorts": {
            "all": _summarize_cohort(all_records),
            "regular": _summarize_cohort(regular_records),
            "special": _summarize_cohort(special_records),
        },
        "slot_order_ndcg3": slot_order_ndcg3,
        "slot_order_status": slot_order_status,
        "slot_order_rows": len(ndcg3_scores),
        "invariants": invariants,
        "top_missed_slot1_items": top_missed,
    }
    if cutoff:
        result["max_ingested_at"] = cutoff
    return result


def run_full_build_eval(
    seed_root: Path | str,
    gold_path: Path | str,
    flywheel_db: Path | str | None = None,
    *,
    max_matches: int = 300,
    max_ingested_at: str | None = None,
) -> dict[str, Any]:
    """Run dual-track build evaluation returning strictly separate Track 1 & Track 2 results."""
    store = load_1624_benchmark_store(seed_root)
    scenarios = load_gold_scenarios(gold_path)
    track1_gold = evaluate_gold_scenarios(store, scenarios)
    track2_flywheel = (
        evaluate_flywheel_winners(
            store,
            flywheel_db,
            max_matches=max_matches,
            max_ingested_at=max_ingested_at,
        )
        if flywheel_db is not None
        else None
    )
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "patch": "16.24",
        "track1_gold": track1_gold,
        "track2_flywheel": track2_flywheel,
    }


def compare_build_eval_reports(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute per-track metric deltas between two dual-track evaluation reports (zero black-box score)."""
    b_t1 = baseline.get("track1_gold") or {}
    c_t1 = candidate.get("track1_gold") or {}

    def _float_diff(b_val: Any, c_val: Any) -> dict[str, float | None]:
        if b_val is None or c_val is None:
            return {
                "baseline": round(float(b_val), 6) if b_val is not None else None,
                "candidate": round(float(c_val), 6) if c_val is not None else None,
                "delta": None,
            }
        bf = float(b_val)
        cf = float(c_val)
        return {
            "baseline": round(bf, 6),
            "candidate": round(cf, 6),
            "delta": round(cf - bf, 6),
        }

    b_pass_map = {
        str(r.get("scenario_id")): bool(r.get("passed"))
        for r in (b_t1.get("results") or [])
        if isinstance(r, Mapping) and r.get("scenario_id")
    }
    c_pass_map = {
        str(r.get("scenario_id")): bool(r.get("passed"))
        for r in (c_t1.get("results") or [])
        if isinstance(r, Mapping) and r.get("scenario_id")
    }
    common_ids = sorted(set(b_pass_map.keys()) & set(c_pass_map.keys()))
    newly_passed = [sid for sid in common_ids if (not b_pass_map[sid]) and c_pass_map[sid]]
    regressed = [sid for sid in common_ids if b_pass_map[sid] and (not c_pass_map[sid])]

    track1_diff = {
        "pass_rate": _float_diff(b_t1.get("pass_rate", 0.0), c_t1.get("pass_rate", 0.0)),
        "trap_interception_rate": _float_diff(
            b_t1.get("trap_interception_rate", 0.0), c_t1.get("trap_interception_rate", 0.0)
        ),
        "preservation_pass_rate": _float_diff(
            b_t1.get("preservation_pass_rate", 0.0), c_t1.get("preservation_pass_rate", 0.0)
        ),
        "passed_delta": int(c_t1.get("passed", 0)) - int(b_t1.get("passed", 0)),
        "newly_passed_ids": newly_passed,
        "regressed_ids": regressed,
    }

    b_t2 = baseline.get("track2_flywheel")
    c_t2 = candidate.get("track2_flywheel")
    track2_diff: dict[str, Any] | None = None
    if isinstance(b_t2, Mapping) and isinstance(c_t2, Mapping):
        b_cohorts = b_t2.get("cohorts") or {}
        c_cohorts = c_t2.get("cohorts") or {}
        cohort_diffs: dict[str, dict[str, Any]] = {}
        for cname in ("all", "regular", "special"):
            bc = b_cohorts.get(cname) or {}
            cc = c_cohorts.get(cname) or {}
            cohort_diffs[cname] = {
                mkey: _float_diff(bc.get(mkey), cc.get(mkey))
                for mkey in COHORT_METRIC_KEYS
            }

        b_inv = b_t2.get("invariants") or {}
        c_inv = c_t2.get("invariants") or {}
        inv_diffs = {
            ikey: {
                "baseline": int(b_inv.get(ikey, 0)),
                "candidate": int(c_inv.get(ikey, 0)),
                "delta": int(c_inv.get(ikey, 0)) - int(b_inv.get(ikey, 0)),
            }
            for ikey in INVARIANT_KEYS
        }
        track2_diff = {
            "cohorts": cohort_diffs,
            "slot_order_ndcg3": _float_diff(
                b_t2.get("slot_order_ndcg3"), c_t2.get("slot_order_ndcg3")
            ),
            "invariants": inv_diffs,
        }

    return {
        "track1_gold": track1_diff,
        "track2_flywheel": track2_diff,
    }


def _clean_md_text(text: Any) -> str:
    """Sanitize any dynamic label so rendered Markdown strictly contains zero '*' / '~' / hyperbole."""
    s = str(text or "")
    s = s.replace("*", "").replace("～", "-").replace("~", "-")
    for token in FORBIDDEN_HYPERBOLE_TOKENS:
        s = s.replace(token, "")
    return s.replace("|", "/")


def _fmt_pct(val: Any) -> str:
    if val is None:
        return "N/A"
    return f"{float(val) * 100.0:.2f}%"


def _fmt_delta_pct(val: Any) -> str:
    if val is None:
        return "N/A"
    return f"{float(val) * 100.0:+.2f}%p"


def render_build_eval_markdown(
    report: Mapping[str, Any],
    comparison: Mapping[str, Any] | None = None,
) -> str:
    """Render a clean dual-track Markdown evaluation report with zero asterisks, tildes, or hyperbole."""
    lines: list[str] = [
        "# HexHelper 正向出装评测报告",
        "",
        f"- 协议版本: {_clean_md_text(report.get('schema_version', '1.0'))}",
        f"- 数据补丁: {_clean_md_text(report.get('patch', '16.24'))}",
        f"- 生成时间: {_clean_md_text(report.get('generated_at', ''))}",
        "",
    ]

    t1 = report.get("track1_gold") or {}
    lines.extend(
        [
            "## Track 1: 金标准确定性场景",
            "",
            "| 指标 | 数值 |",
            "| :--- | :--- |",
            f"| 总场景数 / 通过数 | {int(t1.get('total', 0))} / {int(t1.get('passed', 0))} |",
            f"| 总体通过率 | {_fmt_pct(t1.get('pass_rate', 0.0))} |",
            f"| 陷阱拦截率 ({int(t1.get('trap_checks_passed', 0))}/{int(t1.get('trap_checks_total', 0))}) | {_fmt_pct(t1.get('trap_interception_rate', 0.0))} |",
            f"| 核心保留率 ({int(t1.get('preservation_passed', 0))}/{int(t1.get('preservation_total', 0))}) | {_fmt_pct(t1.get('preservation_pass_rate', 0.0))} |",
            "",
            "### 分类明细",
            "",
            "| 类别 | 通过 / 总数 | 通过率 |",
            "| :--- | :--- | :--- |",
        ]
    )
    by_cat = t1.get("by_category") or {}
    for cat in ("blind_audit_v1", "systemic_guard", "preservation"):
        cstats = by_cat.get(cat) or {}
        lines.append(
            f"| {cat} | {int(cstats.get('passed', 0))} / {int(cstats.get('total', 0))} | {_fmt_pct(cstats.get('pass_rate', 0.0))} |"
        )

    failed_rows = [r for r in (t1.get("results") or []) if not r.get("passed")]
    if failed_rows:
        lines.extend(["", "### 未通过场景", ""])
        for row in failed_rows:
            fails = "; ".join(_clean_md_text(f) for f in (row.get("failures") or ()))
            lines.append(
                f"- {_clean_md_text(row.get('scenario_id'))} ({_clean_md_text(row.get('category'))}): {fails}"
            )

    t2 = report.get("track2_flywheel")
    if isinstance(t2, Mapping):
        ndcg_val = t2.get("slot_order_ndcg3")
        ndcg_disp = f"{float(ndcg_val):.4f}" if ndcg_val is not None else "null"
        lines.extend(
            [
                "",
                "## Track 2: 飞轮胜方实盘回测",
                "",
                f"- 数据切片: {_clean_md_text(t2.get('dataset_patch'))} / {_clean_md_text(t2.get('dataset_mode'))}",
                f"- 评估对局 / 胜方样本: {int(t2.get('matches_evaluated', 0))} / {int(t2.get('winners_evaluated', 0))}",
                f"- 前三格有序指标 (slot_order_ndcg3): {ndcg_disp} ({_clean_md_text(t2.get('slot_order_status'))})",
                "",
                "### 分层核心指标",
                "",
                "| 分层 (n) | Slot1命中率 | Top3命中率 | Top5召回 | 首件16.24胜率差 | 偏门/负胜率Top1 | 质变触发率 | 跨定位触发率 |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        cohorts = t2.get("cohorts") or {}
        for cname in ("all", "regular", "special"):
            cs = cohorts.get(cname) or {}
            lines.append(
                f"| {cname} ({int(cs.get('n', 0))}) | {_fmt_pct(cs.get('slot1_in_final_rate', 0.0))} | "
                f"{_fmt_pct(cs.get('top3_hit_rate', 0.0))} | {_fmt_pct(cs.get('top5_recall', 0.0))} | "
                f"{_fmt_delta_pct(cs.get('avg_slot1_wr_delta'))} | "
                f"{_fmt_pct(cs.get('off_meta_or_neg_top1_rate', 0.0))} | {_fmt_pct(cs.get('transformative_trigger_rate', 0.0))} | "
                f"{_fmt_pct(cs.get('allow_off_profile_trigger_rate', 0.0))} |"
            )

        inv = t2.get("invariants") or {}
        lines.extend(
            [
                "",
                "### 硬不变量门禁",
                "",
                "| 不变量 | 违例次数 |",
                "| :--- | :--- |",
            ]
        )
        for ikey in INVARIANT_KEYS:
            lines.append(f"| {ikey} | {int(inv.get(ikey, 0))} |")

        missed = t2.get("top_missed_slot1_items") or []
        if missed:
            lines.extend(["", "### 高频未命中首件预测", ""])
            for m_item in missed[:5]:
                lines.append(
                    f"- {_clean_md_text(m_item.get('item_id'))} {_clean_md_text(m_item.get('item_name'))}: {int(m_item.get('count', 0))}"
                )

    if isinstance(comparison, Mapping):
        c_t1 = comparison.get("track1_gold") or {}
        lines.extend(
            [
                "",
                "## 基线前后对比 (Baseline vs Candidate)",
                "",
                "| Track 1 指标 | 基线 | 候选 | 变化 |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for mkey, label in (
            ("pass_rate", "总体通过率"),
            ("trap_interception_rate", "陷阱拦截率"),
            ("preservation_pass_rate", "核心保留率"),
        ):
            md = c_t1.get(mkey) or {}
            lines.append(
                f"| {label} | {_fmt_pct(md.get('baseline'))} | {_fmt_pct(md.get('candidate'))} | {_fmt_delta_pct(md.get('delta'))} |"
            )
        newly = c_t1.get("newly_passed_ids") or []
        regressed = c_t1.get("regressed_ids") or []
        lines.append(f"- 新增通过场景 ({len(newly)}): {', '.join(_clean_md_text(x) for x in newly) if newly else '无'}")
        lines.append(f"- 回退场景 ({len(regressed)}): {', '.join(_clean_md_text(x) for x in regressed) if regressed else '无'}")

        c_t2 = comparison.get("track2_flywheel")
        if isinstance(c_t2, Mapping):
            all_diff = (c_t2.get("cohorts") or {}).get("all") or {}
            lines.extend(
                [
                    "",
                    "| Track 2 (all) 指标 | 基线 | 候选 | 变化 |",
                    "| :--- | :--- | :--- | :--- |",
                ]
            )
            for mkey in COHORT_METRIC_KEYS:
                md = all_diff.get(mkey) or {}
                fmt_val = _fmt_delta_pct if mkey == "avg_slot1_wr_delta" else _fmt_pct
                lines.append(
                    f"| {mkey} | {fmt_val(md.get('baseline'))} | {fmt_val(md.get('candidate'))} | {_fmt_delta_pct(md.get('delta'))} |"
                )
            inv_diff = c_t2.get("invariants") or {}
            lines.extend(
                [
                    "",
                    "| 不变量对比 | 基线 | 候选 | 变化 |",
                    "| :--- | :--- | :--- | :--- |",
                ]
            )
            for ikey in INVARIANT_KEYS:
                idiff = inv_diff.get(ikey) or {}
                lines.append(
                    f"| {ikey} | {int(idiff.get('baseline', 0))} | {int(idiff.get('candidate', 0))} | {int(idiff.get('delta', 0)):+d} |"
                )

    return "\n".join(lines) + "\n"
