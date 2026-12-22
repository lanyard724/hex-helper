"""Independent high-band build aggregator, Gate A/Gate B anti-vanity gates, and isolated overlay exporter."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from hex_helper.aram_elo.timeline_items import (
    CompletedItemCatalog,
    canonicalize_item_id,
    compute_high_band_blend_weight,
)


@dataclass(frozen=True)
class HighBandCohortConfig:
    """Anti-vanity selection & per-hero gating thresholds for the high-band builds model."""

    min_player_rating_floor: float = 2850.0
    top_quantile: float = 0.90
    min_player_games: int = 3
    min_player_prior_conf: float = 0.75
    allow_anonymous: bool = False
    full_lobby_avg_threshold: float = 3000.0
    full_lobby_weight: float = 1.5
    min_hero_beta_games: int = 20
    min_hero_full_games: int = 50
    min_core_build_games: int = 2
    min_aug_item_games: int = 3
    gate_b_min_heroes: int = 30
    gate_b_min_jsd: float = 0.08
    gate_b_min_item_coverage: float = 0.90
    gate_b_min_slot_coverage: float = 0.50
    gate_a_min_matches: int = 3000
    gate_a_min_rated_players: int = 500
    gate_a_min_auc: float = 0.56
    gate_a_max_brier: float = 0.246
    gate_a_max_ece: float = 0.03
    gate_a_max_role_spread: float = 1.0


def _quantile_sorted(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = max(0.0, min(1.0, q)) * (len(sorted_vals) - 1)
    lo = int(math_floor := int(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - math_floor
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _atomic_write_text(path: Path, content: str) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            Path(tmp_name).unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return raw


def _rating_is_confident(r: Any, cfg: HighBandCohortConfig) -> bool:
    if r is None:
        return False
    return (int(getattr(r, "games_count", 0)) >= cfg.min_player_games) or (
        float(getattr(r, "prior_confidence", 0.0)) >= cfg.min_player_prior_conf
    )


def select_high_band_cohort_samples(
    matches: Sequence[Any],
    ratings: Mapping[str, Any],
    cfg: HighBandCohortConfig | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Select genuine high-skilled non-outlier builds and enforce per-hero minimum sample gating."""
    from hex_helper.aram_elo.rating_lab import _compute_match_contributions, _is_valid_match

    conf = cfg or HighBandCohortConfig()
    confident_scores = sorted(
        float(getattr(r, "rating", 2500.0))
        for r in ratings.values()
        if _rating_is_confident(r, conf)
    )
    q_cutoff = _quantile_sorted(confident_scores, conf.top_quantile) if len(confident_scores) >= 10 else 0.0
    threshold = max(float(conf.min_player_rating_floor), q_cutoff)

    raw_samples: list[dict[str, Any]] = []
    raw_hero_counts: dict[str, int] = defaultdict(int)

    for m in matches:
        if not _is_valid_match(m):
            continue
        if m.auth_tier != "logged_in" and not conf.allow_anonymous:
            continue
        contribs = _compute_match_contributions(m)
        if sum(1 for c in contribs.values() if c.is_afk_or_poisoned) >= 2:
            continue

        lobby_avg = sum(
            float(getattr(ratings.get(p.puuid_hash), "rating", 2500.0))
            for p in m.participants
        ) / max(1, len(m.participants))
        weight = conf.full_lobby_weight if lobby_avg >= conf.full_lobby_avg_threshold else 1.0

        for p in m.participants:
            cm = contribs.get(p.puuid_hash)
            if cm is None or cm.is_afk_or_poisoned or cm.is_carried_outlier:
                continue
            r_obj = ratings.get(p.puuid_hash)
            if not _rating_is_confident(r_obj, conf):
                continue
            if float(getattr(r_obj, "rating", 0.0)) < threshold:
                continue
            hid = str(getattr(p, "hero_id", "") or "").strip()
            if not hid:
                continue
            raw_hero_counts[hid] += 1
            raw_samples.append(
                {
                    "match_key": m.match_key,
                    "hero_id": hid,
                    "won": 1 if int(getattr(p, "won", 0)) == 1 else 0,
                    "weight": float(weight),
                    "slot1_2_3_items": tuple(getattr(p, "slot1_2_3_items", ()) or ()),
                    "final_items": tuple(getattr(p, "final_items", ()) or ()),
                    "selected_augments": tuple(getattr(p, "selected_augments", ()) or ()),
                }
            )

    qualified_hero_counts = {
        hid: cnt
        for hid, cnt in sorted(raw_hero_counts.items())
        if cnt >= conf.min_hero_beta_games
    }
    gated_samples = [row for row in raw_samples if row["hero_id"] in qualified_hero_counts]
    return gated_samples, qualified_hero_counts


def build_universal_rating_gate(
    *,
    total_matches: int,
    rated_players: int,
    eval_n: int,
    roc_auc: float,
    model_brier: float,
    baseline_brier: float,
    calibration_ece: float,
    role_perf_spread: float,
    cfg: HighBandCohortConfig | None = None,
) -> dict[str, Any]:
    """Build anti-vanity Gate A for the universal 5000-scale player rating model."""
    conf = cfg or HighBandCohortConfig()
    checks: dict[str, dict[str, Any]] = {
        "total_matches": {
            "passed": total_matches >= conf.gate_a_min_matches,
            "actual": total_matches,
            "threshold": conf.gate_a_min_matches,
        },
        "rated_players": {
            "passed": rated_players >= conf.gate_a_min_rated_players,
            "actual": rated_players,
            "threshold": conf.gate_a_min_rated_players,
        },
        "roc_auc": {
            "passed": eval_n > 0 and roc_auc >= conf.gate_a_min_auc,
            "actual": round(roc_auc, 6),
            "threshold": conf.gate_a_min_auc,
        },
        "model_brier": {
            "passed": eval_n > 0 and model_brier <= conf.gate_a_max_brier and model_brier < baseline_brier,
            "actual": round(model_brier, 6),
            "threshold": conf.gate_a_max_brier,
        },
        "calibration_ece": {
            "passed": eval_n > 0 and calibration_ece <= conf.gate_a_max_ece,
            "actual": round(calibration_ece, 6),
            "threshold": conf.gate_a_max_ece,
        },
        "role_perf_spread": {
            "passed": role_perf_spread <= conf.gate_a_max_role_spread,
            "actual": round(role_perf_spread, 4),
            "threshold": conf.gate_a_max_role_spread,
        },
    }
    msg_map = {
        "total_matches": f"total_matches_below_threshold: {total_matches} < {conf.gate_a_min_matches}",
        "rated_players": f"rated_players_below_threshold: {rated_players} < {conf.gate_a_min_rated_players}",
        "roc_auc": f"roc_auc_below_threshold: {roc_auc:.4f} < {conf.gate_a_min_auc:.4f}",
        "model_brier": f"model_brier_not_ready: {model_brier:.4f} (threshold <= {conf.gate_a_max_brier:.4f}, baseline {baseline_brier:.4f})",
        "calibration_ece": f"calibration_ece_above_threshold: {calibration_ece:.4f} > {conf.gate_a_max_ece:.4f}",
        "role_perf_spread": f"role_perf_spread_above_threshold: {role_perf_spread:.4f} > {conf.gate_a_max_role_spread:.4f}",
    }
    reasons = [msg for key, msg in msg_map.items() if not checks[key]["passed"]]
    return {"passed": len(reasons) == 0, "checks": checks, "blocking_reasons": reasons}


def build_high_band_builds_gate(
    *,
    qualified_heroes_count: int,
    build_jsd: float,
    item_coverage_rate: float,
    slot_coverage_rate: float,
    cfg: HighBandCohortConfig | None = None,
) -> dict[str, Any]:
    """Build anti-vanity Gate B for the isolated high-band builds & overlay model."""
    conf = cfg or HighBandCohortConfig()
    checks: dict[str, dict[str, Any]] = {
        "qualified_heroes": {
            "passed": qualified_heroes_count >= conf.gate_b_min_heroes,
            "actual": qualified_heroes_count,
            "threshold": conf.gate_b_min_heroes,
        },
        "build_jsd": {
            "passed": build_jsd >= conf.gate_b_min_jsd,
            "actual": round(build_jsd, 4),
            "threshold": conf.gate_b_min_jsd,
        },
        "item_coverage_rate": {
            "passed": item_coverage_rate >= conf.gate_b_min_item_coverage,
            "actual": round(item_coverage_rate, 4),
            "threshold": conf.gate_b_min_item_coverage,
        },
        "slot_coverage_rate": {
            "passed": slot_coverage_rate >= conf.gate_b_min_slot_coverage,
            "actual": round(slot_coverage_rate, 4),
            "threshold": conf.gate_b_min_slot_coverage,
        },
    }
    msg_map = {
        "qualified_heroes": f"qualified_heroes_below_threshold: {qualified_heroes_count} < {conf.gate_b_min_heroes}",
        "build_jsd": f"build_jsd_below_threshold: {build_jsd:.4f} < {conf.gate_b_min_jsd:.4f}",
        "item_coverage_rate": f"item_coverage_below_threshold: {item_coverage_rate:.4f} < {conf.gate_b_min_item_coverage:.4f}",
        "slot_coverage_rate": f"slot_coverage_below_threshold: {slot_coverage_rate:.4f} < {conf.gate_b_min_slot_coverage:.4f}",
    }
    reasons = [msg for key, msg in msg_map.items() if not checks[key]["passed"]]
    return {"passed": len(reasons) == 0, "checks": checks, "blocking_reasons": reasons}


def build_flywheel_high_overlay_bundle(
    matches: Sequence[Any],
    ratings: Mapping[str, Any],
    *,
    dataset_patch: str,
    dataset_mode: str = "normal",
    catalog: CompletedItemCatalog | None = None,
    cfg: HighBandCohortConfig | None = None,
) -> dict[str, Any]:
    """Aggregate hero-gated high-band cohort into isolated DataStore-compatible JSON dicts."""
    conf = cfg or HighBandCohortConfig()
    cat = catalog or CompletedItemCatalog.default()
    mode_norm = "first-prismatic" if str(dataset_mode or "").strip().lower() == "first-prismatic" else "normal"
    mode_matches = [
        m for m in matches
        if ("first-prismatic" if str(getattr(m, "dataset_mode", "normal") or "").strip().lower() == "first-prismatic" else "normal") == mode_norm
    ]
    cohort_rows, hero_counts = select_high_band_cohort_samples(mode_matches, ratings, conf)

    hero_item_gw: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
    hero_core_gw: dict[str, dict[tuple[str, ...], list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
    hero_aug_gw: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
    hero_aug_item_gw: dict[str, dict[str, dict[str, list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
    )
    hero_w_total: dict[str, float] = defaultdict(float)
    slot_nonempty = 0

    for row in cohort_rows:
        hid = row["hero_id"]
        won = float(row["won"])
        w = float(row["weight"])
        hero_w_total[hid] += w
        slot_items = tuple(row["slot1_2_3_items"])
        if slot_items:
            slot_nonempty += 1

        seen_items: list[str] = []
        for raw_iid in (*slot_items, *tuple(row["final_items"])):
            cid = canonicalize_item_id(raw_iid)
            if cid and cid not in seen_items and cat.is_completed_legendary(cid):
                seen_items.append(cid)
                slot = hero_item_gw[hid][cid]
                slot[0] += w
                slot[1] += w * won
                slot[2] += 1

        clean_slots: list[str] = []
        for raw_sid in slot_items:
            cid = canonicalize_item_id(raw_sid)
            if cid and cid not in clean_slots and cat.is_completed_legendary(cid):
                clean_slots.append(cid)
            if len(clean_slots) >= 3:
                break
        if len(clean_slots) >= 2:
            seq_key = tuple(clean_slots)
            cslot = hero_core_gw[hid][seq_key]
            cslot[0] += w
            cslot[1] += w * won
            cslot[2] += 1

        norm_augs = [str(raw_aid or "").strip() for raw_aid in row["selected_augments"]]
        for aid in dict.fromkeys(a for a in norm_augs if a):
            abslot = hero_aug_gw[hid][aid]
            abslot[0] += w
            abslot[1] += w * won
            abslot[2] += 1
            for cid in seen_items:
                aslot = hero_aug_item_gw[hid][aid][cid]
                aslot[0] += w
                aslot[1] += w * won
                aslot[2] += 1

    hero_item_recs_json: dict[str, dict[str, dict[str, Any]]] = {}
    for hid in sorted(hero_counts.keys()):
        inner_i: dict[str, dict[str, Any]] = {}
        for cid, (wg, ww, raw_n) in sorted(hero_item_gw.get(hid, {}).items()):
            inner_i[cid] = {
                "games": int(raw_n),
                "wins": int(round(ww / max(1e-9, wg) * raw_n)) if wg > 0 else 0,
                "win_rate": round(ww / wg, 6) if wg > 0 else 0.5,
                "low_sample": raw_n < 5,
            }
        hero_item_recs_json[hid] = inner_i

    core_builds_json: dict[str, list[dict[str, Any]]] = {}
    for hid, seq_map in sorted(hero_core_gw.items()):
        total_w = max(1e-9, hero_w_total.get(hid, 1.0))
        entries: list[dict[str, Any]] = []
        for seq_items, (wg, ww, raw_n) in seq_map.items():
            if raw_n < conf.min_core_build_games:
                continue
            entries.append(
                {
                    "items": list(seq_items),
                    "ordered": True,
                    "games": int(raw_n),
                    "wins": int(round(ww / max(1e-9, wg) * raw_n)) if wg > 0 else 0,
                    "win": round(ww / wg, 6) if wg > 0 else 0.5,
                    "pick": round(wg / total_w, 6),
                }
            )
        entries.sort(key=lambda e: (-e["games"], -e["win"], e["items"]))
        if entries:
            core_builds_json[hid] = entries[:20]

    hero_aug_items_json: dict[str, dict[str, dict[str, Any]]] = {}
    augment_item_pairs = 0
    for hid, aug_map in sorted(hero_aug_item_gw.items()):
        aug_out: dict[str, Any] = {}
        item_totals_for_hero = hero_item_gw.get(hid, {})
        for aid, item_map in sorted(aug_map.items()):
            ab_wg, ab_ww, ab_raw_n = hero_aug_gw.get(hid, {}).get(aid, [0.0, 0.0, 0])
            bl_games = int(ab_raw_n)
            bl_wins = int(round(ab_ww / max(1e-9, ab_wg) * ab_raw_n)) if ab_wg > 0 else 0
            entries_ai: list[dict[str, Any]] = []
            for cid, (wg, ww, raw_n) in sorted(item_map.items()):
                if raw_n < conf.min_aug_item_games:
                    continue
                item_wins = int(round(ww / max(1e-9, wg) * raw_n)) if wg > 0 else 0
                tot_wg, tot_ww, tot_raw_n = item_totals_for_hero.get(cid, [0.0, 0.0, 0])
                ctrl_raw_n = max(0, int(tot_raw_n) - int(raw_n))
                ctrl_wg = max(0.0, float(tot_wg) - float(wg))
                ctrl_ww = max(0.0, float(tot_ww) - float(ww))
                ctrl_wins = (
                    min(ctrl_raw_n, int(round(ctrl_ww / max(1e-9, ctrl_wg) * ctrl_raw_n)))
                    if ctrl_wg > 0 and ctrl_raw_n > 0
                    else 0
                )
                entries_ai.append(
                    {
                        "item": cid,
                        "games": int(raw_n),
                        "wins": item_wins,
                        "win_rate": round(ww / wg, 6) if wg > 0 else 0.5,
                        "low_sample": raw_n < 15,
                        "control": {
                            "games": ctrl_raw_n,
                            "wins": ctrl_wins,
                        },
                        "style": "",
                    }
                )
            if entries_ai:
                entries_ai.sort(key=lambda e: (-e["games"], -e["win_rate"], e["item"]))
                aug_out[aid] = {
                    "baseline": {
                        "games": bl_games,
                        "wins": bl_wins,
                    },
                    "items": entries_ai[:12],
                }
                augment_item_pairs += 1
        if aug_out:
            hero_aug_items_json[hid] = aug_out

    files = {
        "hero_item_recommendations.json": hero_item_recs_json,
        "core_builds.json": core_builds_json,
        "hero_augment_items.json": hero_aug_items_json,
    }
    digest_src = json.dumps({"counts": hero_counts, "files": files}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    overlay_version = f"fw-{dataset_patch or 'unknown'}-{mode_norm}-{hashlib.sha256(digest_src).hexdigest()[:8]}"
    slot_cov = round(slot_nonempty / len(cohort_rows), 4) if cohort_rows else 0.0
    blend_preview = {hid: compute_high_band_blend_weight(max(cnt * 4, cnt)) for hid, cnt in hero_counts.items()}
    return {
        "overlay_version": overlay_version,
        "summary": {
            "dataset_patch": str(dataset_patch or ""),
            "dataset_mode": mode_norm,
            "qualified_heroes": len(hero_counts),
            "cohort_rows": len(cohort_rows),
            "slot_coverage_rate": slot_cov,
            "augment_item_pairs": augment_item_pairs,
            "hero_sample_counts": hero_counts,
            "blend_weights_preview": blend_preview,
        },
        "files": files,
    }


def export_flywheel_overlay(
    out_dir: Path | str,
    *,
    dataset_patch: str,
    dataset_mode: str,
    bundle: Mapping[str, Any],
    gate_b: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Atomically export high-band overlay JSON files and SHA-256 manifest under <out_dir>/<patch>/<mode>/high/."""
    mode_norm = "first-prismatic" if str(dataset_mode or "").strip().lower() == "first-prismatic" else "normal"
    patch_str = str(dataset_patch or "unknown").strip() or "unknown"
    target_dir = Path(out_dir) / patch_str / mode_norm / "high"
    target_dir.mkdir(parents=True, exist_ok=True)

    file_entries: dict[str, dict[str, Any]] = {}
    for fname, payload in sorted((bundle.get("files") or {}).items()):
        raw = _atomic_write_text(target_dir / fname, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        file_entries[fname] = {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
        }

    summary = bundle.get("summary") or {}
    manifest = {
        "schema_version": 1,
        "overlay_version": str(bundle.get("overlay_version") or f"fw-{patch_str}-{mode_norm}"),
        "dataset_patch": patch_str,
        "dataset_mode": mode_norm,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gate_b_passed": bool(gate_b.get("passed")) if isinstance(gate_b, Mapping) else False,
        "hero_sample_counts": dict(summary.get("hero_sample_counts") or {}),
        "files": file_entries,
    }
    _atomic_write_text(target_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest
