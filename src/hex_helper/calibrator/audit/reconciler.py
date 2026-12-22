"""Offline big-data reconciler, SHA-256 feedback pack verifier, and trace extractor."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any
import zipfile

from hex_helper.aram_elo.rating_lab import WarehouseMatchSample, load_warehouse_matches
from hex_helper.calibrator.audit.rule_checker import (
    RuleFinding,
    check_calibrated_build_rules,
)
from hex_helper.calibrator.baseline_loader import (
    BASELINE_PATCH,
    DATASET_MODE,
    DATASET_PATCH,
    resolve_bundled_seed_dir,
)
from hex_helper.calibrator.item_catalog import CalibratorItemCatalog
from hex_helper.calibrator.models import (
    BuildSlot,
    CalibrationEntry,
    CalibrationWorkspaceState,
    SlotDiffSummary,
)
from hex_helper.data.hero_signatures import HeroSignatureDatabase
from hex_helper.data.item_exclusions import ItemExclusionDatabase
from hex_helper.data.provider import DatasetDescriptor, ItemRecStat
from hex_helper.data.special_builds import SpecialAugmentBuild, SpecialAugmentDatabase
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import TEAR_STACKED_IDS, TEAR_STACKED_TO_BASE, DataStore
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.ui.theme import resolve_assets_dir

LABEL_RULE_CONFLICT = "RULE_CONFLICT"
LABEL_CONFLICT_LOW_WR = "CONFLICT_LOW_WR"
LABEL_HIGH_ELO_ALPHA = "HIGH_ELO_ALPHA"
LABEL_DATA_CONFIRMED = "DATA_CONFIRMED"
LABEL_NEUTRAL_INSUFFICIENT = "NEUTRAL_INSUFFICIENT_DATA"

ALL_AUDIT_LABELS: tuple[str, ...] = (
    LABEL_RULE_CONFLICT,
    LABEL_CONFLICT_LOW_WR,
    LABEL_HIGH_ELO_ALPHA,
    LABEL_DATA_CONFIRMED,
    LABEL_NEUTRAL_INSUFFICIENT,
)

LABEL_PRECEDENCE: dict[str, int] = {
    LABEL_RULE_CONFLICT: 5,
    LABEL_CONFLICT_LOW_WR: 4,
    LABEL_HIGH_ELO_ALPHA: 3,
    LABEL_DATA_CONFIRMED: 2,
    LABEL_NEUTRAL_INSUFFICIENT: 1,
}

MIN_SAMPLE_GAMES = 30
FLYWHEEL_MIN_GAMES = 20
ALPHA_MAX_PICK_RATE = 0.08
ALPHA_MIN_WR_DELTA = 0.010
CONFIRMED_MIN_WR_DELTA = 0.005
LOW_WR_MAX_DELTA = -0.015

_REQUIRED_PACK_FILES: tuple[str, ...] = (
    "calibration_state.json",
    "calibration_events.jsonl",
)

_EDIT_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "replace_slot_item",
        "add_parallel_item",
        "remove_slot_item",
        "move_item_within_slot",
        "swap_slots",
        "toggle_force_flag",
        "set_trap_items",
        "update_advice",
        "mark_confirmed_as_is",
        "reset_target_to_baseline",
    }
)


@dataclass
class LoadedFeedbackPack:
    """Verified (or integrity-annotated) exported calibration feedback `.zip`."""

    pack_path: Path
    manifest: dict[str, Any]
    state: CalibrationWorkspaceState
    events: list[dict[str, Any]]
    integrity_ok: bool
    integrity_errors: list[str]


def _empty_workspace_state() -> CalibrationWorkspaceState:
    return CalibrationWorkspaceState(
        schema_version="1.0",
        patch=BASELINE_PATCH,
        app_version="",
        session_id="",
        created_at="",
        updated_at="",
    )


def load_feedback_zip(zip_path: Path) -> LoadedFeedbackPack:
    """Load an exported calibration feedback `.zip` and validate manifest SHA-256 + sizes."""
    path = Path(zip_path)
    errors: list[str] = []
    manifest: dict[str, Any] = {}
    state = _empty_workspace_state()
    events: list[dict[str, Any]] = []

    if not path.is_file():
        return LoadedFeedbackPack(
            pack_path=path,
            manifest=manifest,
            state=state,
            events=events,
            integrity_ok=False,
            integrity_errors=[f"Feedback archive not found: {path}"],
        )

    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "manifest.json" not in names:
                errors.append("Missing manifest.json in archive")
            else:
                try:
                    raw_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    if isinstance(raw_manifest, dict):
                        manifest = raw_manifest
                    else:
                        errors.append("manifest.json must be a JSON object")
                except Exception as exc:
                    errors.append(f"Invalid manifest.json: {exc}")

            files_meta = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
            if not files_meta:
                errors.append("manifest.json missing 'files' checksum table")

            for req_name in _REQUIRED_PACK_FILES:
                if req_name not in files_meta:
                    errors.append(f"manifest.json missing required file entry: {req_name}")

            verified_blobs: dict[str, bytes] = {}
            for fname, meta in files_meta.items():
                if fname not in names:
                    errors.append(f"Archive missing manifest-listed file: {fname}")
                    continue
                if not isinstance(meta, Mapping):
                    errors.append(f"Invalid manifest entry metadata for {fname}")
                    continue
                try:
                    blob = zf.read(fname)
                except Exception as exc:
                    errors.append(f"Failed reading {fname}: {exc}")
                    continue
                verified_blobs[fname] = blob

                expected_sha = str(meta.get("sha256") or "").strip().lower()
                actual_sha = hashlib.sha256(blob).hexdigest().lower()
                if not expected_sha:
                    errors.append(f"Missing sha256 in manifest for {fname}")
                elif actual_sha != expected_sha:
                    errors.append(
                        f"SHA-256 mismatch for {fname}: expected {expected_sha}, got {actual_sha}"
                    )

                if "size" in meta and meta.get("size") is not None:
                    expected_size = int(meta["size"])
                    if len(blob) != expected_size:
                        errors.append(
                            f"Size mismatch for {fname}: expected {expected_size}, got {len(blob)}"
                        )

            state_blob = verified_blobs.get("calibration_state.json")
            if state_blob is None and "calibration_state.json" in names:
                try:
                    state_blob = zf.read("calibration_state.json")
                except Exception as exc:
                    errors.append(f"Failed reading calibration_state.json: {exc}")
            if state_blob is not None:
                try:
                    raw_state = json.loads(state_blob.decode("utf-8"))
                    if isinstance(raw_state, dict):
                        state = CalibrationWorkspaceState.from_dict(raw_state)
                    else:
                        errors.append("calibration_state.json must be a JSON object")
                except Exception as exc:
                    errors.append(f"Invalid calibration_state.json: {exc}")

            events_blob = verified_blobs.get("calibration_events.jsonl")
            if events_blob is None and "calibration_events.jsonl" in names:
                try:
                    events_blob = zf.read("calibration_events.jsonl")
                except Exception as exc:
                    errors.append(f"Failed reading calibration_events.jsonl: {exc}")
            if events_blob is not None:
                for line_no, raw_line in enumerate(events_blob.decode("utf-8", errors="replace").splitlines(), start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                        if isinstance(parsed, dict):
                            events.append(parsed)
                        else:
                            errors.append(f"calibration_events.jsonl line {line_no} is not a JSON object")
                    except Exception as exc:
                        errors.append(f"Corrupt JSONL at calibration_events.jsonl line {line_no}: {exc}")
    except zipfile.BadZipFile as exc:
        errors.append(f"Corrupt zip archive: {exc}")
    except Exception as exc:
        errors.append(f"Failed opening archive {path}: {exc}")

    return LoadedFeedbackPack(
        pack_path=path,
        manifest=manifest,
        state=state,
        events=events,
        integrity_ok=(len(errors) == 0),
        integrity_errors=errors,
    )


def _submitter_label(index: int) -> str:
    """Map 0-based pack index to deterministic anonymous label Submitter-A..Z / AA.."""
    n = index
    letters: list[str] = []
    while True:
        letters.append(chr(ord("A") + (n % 26)))
        n = n // 26 - 1
        if n < 0:
            break
    return f"Submitter-{''.join(reversed(letters))}"


def _entry_is_active(entry: CalibrationEntry, diff: SlotDiffSummary) -> bool:
    return (
        entry.status != "unseen"
        or entry.edit_count > 0
        or bool(entry.advice_text.strip())
        or bool(entry.condition_tags)
        or diff.changed
    )


def _extract_focus_item_ids(diff: SlotDiffSummary) -> list[str]:
    """Return ordered unique normalized item IDs added, replaced-to, or promoted."""
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(raw_id: str) -> None:
        nid = normalize_item_id(raw_id)
        if nid and nid not in seen:
            seen.add(nid)
            ordered.append(nid)

    for item in diff.added_items:
        _add(str(item.get("item_id", "")))
    for item in diff.added_parallel:
        _add(str(item.get("item_id", "")))
    for pair in diff.replaced_pairs:
        _add(str(pair.get("to_item_id", "")))
    for mv in diff.moved_items:
        if int(mv.get("to_slot", 99)) < int(mv.get("from_slot", 99)):
            _add(str(mv.get("item_id", "")))
    for ro in diff.within_slot_reorders:
        if int(ro.get("to_pos", 99)) < int(ro.get("from_pos", 99)):
            _add(str(ro.get("item_id", "")))
    for fc in diff.force_changes:
        if bool(fc.get("to_force", False)):
            _add(str(fc.get("item_id", "")))
    return ordered


def _classify_item_stats(
    *,
    wr_delta: float | None,
    pick_rate: float | None,
    has_sufficient_sample: bool,
) -> str:
    if not has_sufficient_sample or wr_delta is None:
        return LABEL_NEUTRAL_INSUFFICIENT
    if wr_delta <= LOW_WR_MAX_DELTA:
        return LABEL_CONFLICT_LOW_WR
    if (
        wr_delta >= ALPHA_MIN_WR_DELTA
        and pick_rate is not None
        and pick_rate <= ALPHA_MAX_PICK_RATE
    ):
        return LABEL_HIGH_ELO_ALPHA
    if wr_delta >= CONFIRMED_MIN_WR_DELTA:
        return LABEL_DATA_CONFIRMED
    return LABEL_NEUTRAL_INSUFFICIENT


def _higher_precedence_label(labels: Sequence[str]) -> str:
    best = LABEL_NEUTRAL_INSUFFICIENT
    best_rank = LABEL_PRECEDENCE[best]
    for lbl in labels:
        rank = LABEL_PRECEDENCE.get(lbl, 0)
        if rank > best_rank:
            best = lbl
            best_rank = rank
    return best


def _merge_hero_item_recs(recs: Mapping[str, ItemRecStat]) -> dict[str, dict[str, Any]]:
    """Aggregate hero item stats by normalized ID without double-counting mirrored Tear keys."""
    merged: dict[str, dict[str, Any]] = {}
    for raw_iid, rec in recs.items():
        raw_s = str(raw_iid).strip()
        nid = normalize_item_id(raw_s)
        if not nid:
            continue
        if raw_s in TEAR_STACKED_IDS and TEAR_STACKED_TO_BASE.get(raw_s, "") in recs:
            continue
        g = max(0, int(rec.games or 0))
        w = max(0, min(g, int(rec.wins or 0))) if g > 0 else 0
        if w == 0 and g > 0 and rec.win_rate > 0:
            w = max(0, min(g, int(round(rec.win_rate * g))))
        bucket = merged.setdefault(nid, {"games": 0, "wins": 0, "raw_keys": []})
        bucket["games"] += g
        bucket["wins"] += w
        bucket["raw_keys"].append(raw_s)
    for bucket in merged.values():
        g = int(bucket["games"])
        w = int(bucket["wins"])
        bucket["win_rate"] = (w / g) if g > 0 else None
    return merged


def _build_flywheel_index(
    matches: Sequence[WarehouseMatchSample],
) -> dict[str, Any]:
    hero_totals: dict[str, list[int]] = {}
    hero_items: dict[tuple[str, str], list[int]] = {}
    aug_totals: dict[str, list[int]] = {}
    aug_items: dict[tuple[str, str], list[int]] = {}
    overall = [0, 0]

    for match in matches:
        for p in match.participants:
            hid = str(p.hero_id or "").strip()
            won = 1 if int(p.won) == 1 else 0
            overall[0] += 1
            overall[1] += won

            raw_items = p.final_items or p.slot1_2_3_items
            norm_items = {
                nid for nid in (normalize_item_id(x) for x in raw_items) if nid
            }
            aug_ids = {str(a).strip() for a in p.selected_augments if str(a).strip()}

            if hid:
                ht = hero_totals.setdefault(hid, [0, 0])
                ht[0] += 1
                ht[1] += won
                for nid in norm_items:
                    hi = hero_items.setdefault((hid, nid), [0, 0])
                    hi[0] += 1
                    hi[1] += won

            for aid in aug_ids:
                at = aug_totals.setdefault(aid, [0, 0])
                at[0] += 1
                at[1] += won
                for nid in norm_items:
                    ai = aug_items.setdefault((aid, nid), [0, 0])
                    ai[0] += 1
                    ai[1] += won

    return {
        "match_count": len(matches),
        "overall": {"games": overall[0], "wins": overall[1]},
        "hero_totals": {k: {"games": v[0], "wins": v[1]} for k, v in hero_totals.items()},
        "hero_items": {k: {"games": v[0], "wins": v[1]} for k, v in hero_items.items()},
        "aug_totals": {k: {"games": v[0], "wins": v[1]} for k, v in aug_totals.items()},
        "aug_items": {k: {"games": v[0], "wins": v[1]} for k, v in aug_items.items()},
    }


def _aggregate_special_augment_dataset_items(
    store: DataStore,
    augment_id: str,
) -> tuple[dict[str, dict[str, Any]], int, float | None]:
    """Aggregate conditional item stats from hero_augment_items across all heroes."""
    aid = str(augment_id or "").strip()
    by_item: dict[str, dict[str, Any]] = {}
    total_aug_item_games = 0
    baseline_games_sum = 0
    baseline_wins_sum = 0

    for hero in store.all_heroes():
        dd = store.get_augment_item_data(hero.hero_id, aid, band_mode="all")
        if dd is None or not dd.items:
            continue
        if dd.baseline_games > 0:
            baseline_games_sum += int(dd.baseline_games)
            baseline_wins_sum += int(dd.baseline_wins)
        for it in dd.items:
            nid = normalize_item_id(it.item_id)
            if not nid:
                continue
            g = max(0, int(it.games or 0))
            w = max(0, min(g, int(it.wins or 0))) if g > 0 else 0
            cg = max(0, int(it.control_games or 0))
            cw = max(0, min(cg, int(it.control_wins or 0))) if cg > 0 else 0
            total_aug_item_games += g
            bucket = by_item.setdefault(
                nid,
                {"games": 0, "wins": 0, "control_games": 0, "control_wins": 0, "hero_count": 0},
            )
            bucket["games"] += g
            bucket["wins"] += w
            bucket["control_games"] += cg
            bucket["control_wins"] += cw
            bucket["hero_count"] += 1

    fallback_baseline_wr = (
        (baseline_wins_sum / baseline_games_sum) if baseline_games_sum > 0 else None
    )
    return by_item, total_aug_item_games, fallback_baseline_wr


def _extract_target_traces(
    events: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Extract ordered selection sequences, search queries, edit counts, and dwell ms per target."""
    traces: dict[tuple[str, str], dict[str, Any]] = {}
    active_target: tuple[str, str] | None = None

    def _bucket(ttype: str, tid: str) -> dict[str, Any]:
        key = (ttype, tid)
        if key not in traces:
            traces[key] = {
                "selection_sequence": [],
                "search_queries": [],
                "event_edit_count": 0,
                "event_dwell_ms": 0,
            }
        return traces[key]

    for ev in events:
        if not isinstance(ev, Mapping):
            continue
        etype = str(ev.get("event_type") or "").strip()
        ttype = str(ev.get("target_type") or "").strip()
        tid = str(ev.get("target_id") or "").strip()

        if etype == "open_target" and ttype and tid:
            active_target = (ttype, tid)
            _bucket(ttype, tid)
            continue

        if etype == "search":
            query = str(ev.get("query") or "").strip()
            if not query:
                continue
            target_key = (ttype, tid) if (ttype and tid) else active_target
            if target_key is not None:
                b = _bucket(*target_key)
                if not b["search_queries"] or b["search_queries"][-1] != query:
                    b["search_queries"].append(query)
            continue

        if not (ttype and tid):
            continue
        b = _bucket(ttype, tid)

        if etype == "dwell":
            b["event_dwell_ms"] += max(0, int(ev.get("dwell_ms") or 0))
            continue

        if etype in _EDIT_EVENT_TYPES:
            b["event_edit_count"] += 1
            step: dict[str, Any] = {
                "ts": str(ev.get("ts") or ""),
                "op": etype,
            }
            for field_name in (
                "slot_index",
                "pos",
                "item_id",
                "from_item_id",
                "to_item_id",
                "from_pos",
                "to_pos",
                "slot_a",
                "slot_b",
                "from_force",
                "to_force",
                "from_traps",
                "to_traps",
                "condition_tags",
                "status",
            ):
                if field_name in ev:
                    step[field_name] = ev[field_name]
            b["selection_sequence"].append(step)

    return traces


def _evaluate_hero_item(
    *,
    item_id: str,
    item_name: str,
    hero_id: str,
    hero_wr: float,
    equip_denom: int,
    merged_recs: Mapping[str, Mapping[str, Any]],
    core_item_stats: Mapping[str, dict[str, Any]],
    fw_index: Mapping[str, Any] | None,
    store: DataStore,
) -> dict[str, Any]:
    ds_rec = merged_recs.get(item_id)
    ds_games = int(ds_rec["games"]) if ds_rec else 0
    ds_wins = int(ds_rec["wins"]) if ds_rec else 0
    ds_wr = float(ds_rec["win_rate"]) if (ds_rec and ds_rec["win_rate"] is not None) else None
    ds_pr = (ds_games / equip_denom) if (equip_denom > 0 and ds_games > 0) else None
    ds_delta = (ds_wr - hero_wr) if ds_wr is not None else None

    fw_games = 0
    fw_wins = 0
    fw_wr: float | None = None
    fw_delta: float | None = None
    fw_pr: float | None = None
    fw_hero_wr: float | None = None
    if fw_index is not None:
        ht = fw_index["hero_totals"].get(hero_id)
        hi = fw_index["hero_items"].get((hero_id, item_id))
        if ht and ht["games"] > 0:
            fw_hero_wr = ht["wins"] / ht["games"]
        if hi and hi["games"] > 0:
            fw_games = int(hi["games"])
            fw_wins = int(hi["wins"])
            fw_wr = fw_wins / fw_games
            base_wr = fw_hero_wr if (ht and ht["games"] >= FLYWHEEL_MIN_GAMES and fw_hero_wr is not None) else hero_wr
            fw_delta = fw_wr - base_wr
            if ht and ht["games"] > 0:
                fw_pr = fw_games / ht["games"]

    use_flywheel = ds_games < MIN_SAMPLE_GAMES and fw_games >= FLYWHEEL_MIN_GAMES
    if ds_games >= MIN_SAMPLE_GAMES:
        source = "16.24_hero_recs"
        eff_games = ds_games
        eff_wins = ds_wins
        eff_wr = ds_wr
        eff_base_wr = hero_wr
        eff_delta = ds_delta
        eff_pr = ds_pr
        sufficient = True
    elif use_flywheel:
        source = "flywheel_warehouse"
        eff_games = fw_games
        eff_wins = fw_wins
        eff_wr = fw_wr
        eff_base_wr = fw_hero_wr if fw_hero_wr is not None else hero_wr
        eff_delta = fw_delta
        eff_pr = fw_pr
        sufficient = True
    elif ds_games + fw_games >= MIN_SAMPLE_GAMES and ds_games > 0 and fw_games > 0:
        source = "combined_16.24_and_flywheel"
        eff_games = ds_games + fw_games
        eff_wins = ds_wins + fw_wins
        eff_wr = eff_wins / eff_games
        eff_base_wr = hero_wr
        eff_delta = eff_wr - eff_base_wr
        eff_pr = (eff_games / (equip_denom + (fw_index["hero_totals"].get(hero_id, {}).get("games", 0) if fw_index else 0))) if equip_denom > 0 else fw_pr
        sufficient = True
    else:
        source = "insufficient"
        eff_games = ds_games + fw_games
        eff_wins = ds_wins + fw_wins
        eff_wr = ds_wr if ds_wr is not None else fw_wr
        eff_base_wr = hero_wr
        eff_delta = ds_delta if ds_delta is not None else fw_delta
        eff_pr = ds_pr if ds_pr is not None else fw_pr
        sufficient = False

    item_label = _classify_item_stats(
        wr_delta=eff_delta,
        pick_rate=eff_pr,
        has_sufficient_sample=sufficient,
    )
    core_info = core_item_stats.get(item_id)
    return {
        "item_id": item_id,
        "item_name": item_name,
        "source": source,
        "sample_games": eff_games,
        "wins": eff_wins,
        "win_rate": round(eff_wr, 6) if eff_wr is not None else None,
        "baseline_win_rate": round(eff_base_wr, 6) if eff_base_wr is not None else None,
        "wr_delta": round(eff_delta, 6) if eff_delta is not None else None,
        "pick_rate": round(eff_pr, 6) if eff_pr is not None else None,
        "in_core_builds": core_info is not None,
        "core_build_max_pick_rate": round(core_info["max_pick_rate"], 6) if core_info else None,
        "flywheel_games": fw_games,
        "flywheel_wins": fw_wins,
        "flywheel_win_rate": round(fw_wr, 6) if fw_wr is not None else None,
        "flywheel_wr_delta": round(fw_delta, 6) if fw_delta is not None else None,
        "global_bias": round(float(store.get_item_global_bias(item_id)), 6),
        "synergy_match": None,
        "item_label": item_label,
    }


def _evaluate_special_item(
    *,
    item_id: str,
    item_name: str,
    augment_id: str,
    special_entry: SpecialAugmentBuild | None,
    aug_ds_items: Mapping[str, Mapping[str, Any]],
    aug_ds_total_games: int,
    aug_ds_fallback_wr: float | None,
    fw_index: Mapping[str, Any] | None,
    store: DataStore,
) -> dict[str, Any]:
    ds_rec = aug_ds_items.get(item_id)
    cond_games = int(ds_rec["games"]) if ds_rec else 0
    cond_wins = int(ds_rec["wins"]) if ds_rec else 0
    cond_wr = (cond_wins / cond_games) if cond_games > 0 else None
    cond_ctrl_wr: float | None = None
    if ds_rec and int(ds_rec["control_games"]) > 0:
        cond_ctrl_wr = int(ds_rec["control_wins"]) / int(ds_rec["control_games"])
    elif aug_ds_fallback_wr is not None:
        cond_ctrl_wr = aug_ds_fallback_wr
    cond_delta = (
        (cond_wr - cond_ctrl_wr)
        if (cond_wr is not None and cond_ctrl_wr is not None)
        else None
    )
    cond_pr = (
        (cond_games / aug_ds_total_games)
        if (aug_ds_total_games > 0 and cond_games > 0)
        else None
    )

    fw_games = 0
    fw_wins = 0
    fw_wr: float | None = None
    fw_ctrl_wr: float | None = None
    fw_delta: float | None = None
    fw_pr: float | None = None
    if fw_index is not None:
        at = fw_index["aug_totals"].get(augment_id)
        ai = fw_index["aug_items"].get((augment_id, item_id))
        overall = fw_index["overall"]
        overall_wr = (overall["wins"] / overall["games"]) if overall["games"] > 0 else 0.5
        if ai and ai["games"] > 0:
            fw_games = int(ai["games"])
            fw_wins = int(ai["wins"])
            fw_wr = fw_wins / fw_games
            if at and at["games"] > 0:
                fw_pr = fw_games / at["games"]
                non_item_g = int(at["games"]) - fw_games
                non_item_w = int(at["wins"]) - fw_wins
                if non_item_g >= 10:
                    fw_ctrl_wr = non_item_w / non_item_g
                else:
                    fw_ctrl_wr = overall_wr
            else:
                fw_ctrl_wr = overall_wr
            fw_delta = fw_wr - fw_ctrl_wr

    if cond_games >= MIN_SAMPLE_GAMES:
        source = "16.24_augment_items"
        eff_games = cond_games
        eff_wins = cond_wins
        eff_wr = cond_wr
        eff_base_wr = cond_ctrl_wr
        eff_delta = cond_delta
        eff_pr = cond_pr
        sufficient = True
    elif fw_games >= FLYWHEEL_MIN_GAMES:
        source = "flywheel_warehouse"
        eff_games = fw_games
        eff_wins = fw_wins
        eff_wr = fw_wr
        eff_base_wr = fw_ctrl_wr
        eff_delta = fw_delta
        eff_pr = fw_pr
        sufficient = True
    elif cond_games + fw_games >= MIN_SAMPLE_GAMES and cond_games > 0 and fw_games > 0 and cond_ctrl_wr is not None:
        source = "combined_augment_and_flywheel"
        eff_games = cond_games + fw_games
        eff_wins = cond_wins + fw_wins
        eff_wr = eff_wins / eff_games
        eff_base_wr = cond_ctrl_wr
        eff_delta = eff_wr - eff_base_wr
        eff_pr = cond_pr if cond_pr is not None else fw_pr
        sufficient = True
    else:
        source = "insufficient"
        eff_games = cond_games + fw_games
        eff_wins = cond_wins + fw_wins
        eff_wr = cond_wr if cond_wr is not None else fw_wr
        eff_base_wr = cond_ctrl_wr if cond_ctrl_wr is not None else fw_ctrl_wr
        eff_delta = cond_delta if cond_delta is not None else fw_delta
        eff_pr = cond_pr if cond_pr is not None else fw_pr
        sufficient = False

    item_label = _classify_item_stats(
        wr_delta=eff_delta,
        pick_rate=eff_pr,
        has_sufficient_sample=sufficient,
    )
    synergy_match: bool | None = None
    if special_entry is not None:
        synergy_match = bool(
            special_entry.item_meets_stat_or_tag_synergy(store.get_item_info(item_id), item_id)
        )

    return {
        "item_id": item_id,
        "item_name": item_name,
        "source": source,
        "sample_games": eff_games,
        "wins": eff_wins,
        "win_rate": round(eff_wr, 6) if eff_wr is not None else None,
        "baseline_win_rate": round(eff_base_wr, 6) if eff_base_wr is not None else None,
        "wr_delta": round(eff_delta, 6) if eff_delta is not None else None,
        "pick_rate": round(eff_pr, 6) if eff_pr is not None else None,
        "in_core_builds": False,
        "core_build_max_pick_rate": None,
        "flywheel_games": fw_games,
        "flywheel_wins": fw_wins,
        "flywheel_win_rate": round(fw_wr, 6) if fw_wr is not None else None,
        "flywheel_wr_delta": round(fw_delta, 6) if fw_delta is not None else None,
        "global_bias": round(float(store.get_item_global_bias(item_id)), 6),
        "synergy_match": synergy_match,
        "item_label": item_label,
    }


def _summarize_consensus(submissions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    count = len(submissions)
    sub_ids = [str(s["submitter_id"]) for s in submissions]
    labels = [str(s["label"]) for s in submissions]

    slot0_sigs = {
        tuple(str(x) for x in (s["diff"]["slot_order_summary"][0] if s["diff"]["slot_order_summary"] else []))
        for s in submissions
    }
    full_sigs = {
        (
            tuple(tuple(str(x) for x in sl) for sl in s["diff"]["slot_order_summary"]),
            tuple(str(t) for t in s["trap_items"]),
        )
        for s in submissions
    }
    item_sets = [
        {
            str(entry["item_id"])
            for slot in s["calibrated_slots"]
            for entry in slot["items"]
        }
        for s in submissions
    ]
    shared_items = sorted(set.intersection(*item_sets)) if item_sets else []
    union_items = sorted(set.union(*item_sets)) if item_sets else []
    divergent_items = [iid for iid in union_items if iid not in shared_items]

    if count <= 1:
        summary_text = "单人提交"
    elif len(full_sigs) == 1:
        summary_text = f"{count}位提交者完整出装与陷阱完全一致"
    elif len(slot0_sigs) == 1:
        summary_text = f"{count}位提交者首件槽位一致，后续槽位存在 {len(divergent_items)} 项差异"
    else:
        summary_text = f"{count}位提交者存在分歧（含首件顺位差异，共 {len(divergent_items)} 项差异）"

    return {
        "submission_count": count,
        "submitter_ids": sub_ids,
        "labels": labels,
        "slot0_consensus": len(slot0_sigs) <= 1,
        "full_build_consensus": len(full_sigs) <= 1,
        "shared_item_ids": shared_items,
        "divergent_item_ids": divergent_items,
        "summary_text": summary_text,
    }


def reconcile_packs(
    packs: Sequence[LoadedFeedbackPack],
    *,
    seed_dir: Path | None = None,
    flywheel_db: Path | None = None,
) -> dict[str, Any]:
    """Reconcile one or more verified calibration packs against 26.24 offline data and 9 rules."""
    if not packs:
        raise ValueError("At least one LoadedFeedbackPack is required for reconciliation")
    for pack in packs:
        if not pack.integrity_ok:
            raise ValueError(
                f"Feedback pack failed integrity check: {pack.pack_path}: {pack.integrity_errors}"
            )

    eff_seed = resolve_bundled_seed_dir(seed_dir)
    catalog = CalibratorItemCatalog.from_bundled_seed(eff_seed)
    static_assets = StaticAssetsManager(eff_seed, proxy_url="")
    static_assets.load_cached()
    store = DataStore(static_assets)
    descriptor = DatasetDescriptor(
        patch=DATASET_PATCH,
        mode=DATASET_MODE,
        mode_label="常规",
        path=f"patches/{DATASET_PATCH}/{DATASET_MODE}",
        snapshot_at="",
        bands=False,
    )
    store.load_from_dir(descriptor, eff_seed / "datasets" / DATASET_PATCH / DATASET_MODE)

    assets_dir = resolve_assets_dir()
    special_path = assets_dir / "special_augment_builds.json"
    hero_sig_path = assets_dir / "hero_signature_builds.json"
    excl_path = assets_dir / "item_exclusion_groups.json"
    special_db = SpecialAugmentDatabase(
        bundled_path=special_path,
        user_override_path=special_path,
    )
    hero_sig_db = HeroSignatureDatabase(
        bundled_path=hero_sig_path,
        user_override_path=hero_sig_path,
    )
    exclusion_db = ItemExclusionDatabase(
        bundled_path=excl_path,
        user_override_path=excl_path,
    )

    fw_index: dict[str, Any] | None = None
    if flywheel_db is not None:
        fw_matches = load_warehouse_matches(
            flywheel_db,
            dataset_patch=DATASET_PATCH,
            dataset_mode=DATASET_MODE,
        )
        fw_index = _build_flywheel_index(fw_matches)

    has_high_items = bool(store.has_high_items())
    has_high_band = bool(store.has_high_band())
    has_high_augments = bool(store.has_high_augments())
    data_notice = (
        "已加载本地高分段装备校准数据。"
        if has_high_items
        else "当前仅加载离线 26.24 全分段静态数据包（has_high_items=False），未伪造任何高分段装备胜率。"
    )

    submitters: list[dict[str, Any]] = []
    grouped_submissions: dict[tuple[str, str], list[dict[str, Any]]] = {}
    global_insights: list[dict[str, Any]] = []
    skipped_unseen = 0

    for pack_idx, pack in enumerate(packs):
        sub_id = _submitter_label(pack_idx)
        traces_by_target = _extract_target_traces(pack.events)
        touched_count = 0

        all_entries: list[CalibrationEntry] = [
            *pack.state.special_entries.values(),
            *pack.state.hero_entries.values(),
        ]
        for entry in all_entries:
            diff = entry.compute_diff()
            if not _entry_is_active(entry, diff):
                skipped_unseen += 1
                continue
            touched_count += 1

            findings: list[RuleFinding] = check_calibrated_build_rules(
                target_type=entry.target_type,
                target_id=entry.target_id,
                slots=entry.calibrated_slots,
                trap_items=entry.trap_items,
                store=store,
                catalog=catalog,
                special_db=special_db,
                exclusion_db=exclusion_db,
            )

            focus_ids = _extract_focus_item_ids(diff)
            focus_set = set(focus_ids)
            calibrated_item_ids: list[str] = []
            seen_cal_ids: set[str] = set()
            for slot in entry.calibrated_slots:
                for it in slot.items:
                    if it.item_id not in seen_cal_ids:
                        seen_cal_ids.add(it.item_id)
                        calibrated_item_ids.append(it.item_id)
            for fid in focus_ids:
                if fid not in seen_cal_ids:
                    seen_cal_ids.add(fid)
                    calibrated_item_ids.append(fid)

            item_metrics: list[dict[str, Any]] = []
            metrics_by_id: dict[str, dict[str, Any]] = {}

            if entry.target_type == "hero":
                hero_stat = store.get_hero(entry.target_id, band_mode="all")
                hero_wr = hero_stat.win_rate if hero_stat else 0.5
                equip_denom = store.get_equipment_rec_hero_games(entry.target_id, band_mode="all")
                if equip_denom <= 0 and hero_stat is not None:
                    equip_denom = int(hero_stat.games or 0)
                merged_recs = _merge_hero_item_recs(
                    store.get_hero_item_recs(entry.target_id, band_mode="all")
                )
                core_item_stats: dict[str, dict[str, Any]] = {}
                for cb in store.get_core_builds(entry.target_id, band_mode="all"):
                    for raw_cb_id in cb.items:
                        nid_cb = normalize_item_id(raw_cb_id)
                        if not nid_cb:
                            continue
                        prev = core_item_stats.get(nid_cb)
                        if prev is None or cb.pick_rate > prev["max_pick_rate"]:
                            core_item_stats[nid_cb] = {
                                "max_pick_rate": float(cb.pick_rate),
                                "win_rate": float(cb.win_rate),
                                "games": int(cb.games),
                            }

                for iid in calibrated_item_ids:
                    cat_item = catalog.get(iid)
                    iname = cat_item.name if cat_item is not None else store.display_item_name(iid)
                    metric = _evaluate_hero_item(
                        item_id=iid,
                        item_name=iname,
                        hero_id=entry.target_id,
                        hero_wr=hero_wr,
                        equip_denom=equip_denom,
                        merged_recs=merged_recs,
                        core_item_stats=core_item_stats,
                        fw_index=fw_index,
                        store=store,
                    )
                    metric["is_changed_focus"] = iid in focus_set
                    item_metrics.append(metric)
                    metrics_by_id[iid] = metric
            else:
                special_entry = special_db.get_by_id(entry.target_id)
                aug_ds_items, aug_ds_total, aug_ds_fb_wr = _aggregate_special_augment_dataset_items(
                    store, entry.target_id
                )
                for iid in calibrated_item_ids:
                    cat_item = catalog.get(iid)
                    iname = cat_item.name if cat_item is not None else store.display_item_name(iid)
                    metric = _evaluate_special_item(
                        item_id=iid,
                        item_name=iname,
                        augment_id=entry.target_id,
                        special_entry=special_entry,
                        aug_ds_items=aug_ds_items,
                        aug_ds_total_games=aug_ds_total,
                        aug_ds_fallback_wr=aug_ds_fb_wr,
                        fw_index=fw_index,
                        store=store,
                    )
                    metric["is_changed_focus"] = iid in focus_set
                    item_metrics.append(metric)
                    metrics_by_id[iid] = metric

            has_rule_error = any(f.severity == "ERROR" for f in findings)
            if has_rule_error:
                entry_label = LABEL_RULE_CONFLICT
            elif focus_ids:
                entry_label = _higher_precedence_label(
                    [metrics_by_id[fid]["item_label"] for fid in focus_ids if fid in metrics_by_id]
                )
            elif entry.status == "confirmed":
                entry_label = _higher_precedence_label(
                    [m["item_label"] for m in item_metrics]
                )
            else:
                entry_label = LABEL_NEUTRAL_INSUFFICIENT

            raw_trace = traces_by_target.get((entry.target_type, entry.target_id), {})
            eff_dwell_ms = max(
                int(entry.total_dwell_ms or 0),
                int(raw_trace.get("event_dwell_ms") or 0),
            )
            eff_revisions = max(
                int(entry.edit_count or 0),
                int(raw_trace.get("event_edit_count") or 0),
            )

            submission_obj: dict[str, Any] = {
                "submitter_id": sub_id,
                "target_type": entry.target_type,
                "target_id": entry.target_id,
                "target_name": entry.target_name,
                "status": entry.status,
                "condition_tags": list(entry.condition_tags),
                "advice_text": entry.advice_text,
                "baseline_slots": [s.to_dict() for s in entry.baseline_slots],
                "calibrated_slots": [s.to_dict() for s in entry.calibrated_slots],
                "baseline_trap_items": list(entry.baseline_trap_items),
                "trap_items": list(entry.trap_items),
                "diff": diff.to_dict(),
                "focus_item_ids": focus_ids,
                "rule_findings": [f.to_dict() for f in findings],
                "item_metrics": item_metrics,
                "label": entry_label,
                "trace": {
                    "selection_sequence": list(raw_trace.get("selection_sequence") or ()),
                    "search_queries": list(raw_trace.get("search_queries") or ()),
                    "revision_count": eff_revisions,
                    "dwell_ms": eff_dwell_ms,
                    "dwell_seconds": round(eff_dwell_ms / 1000.0, 2),
                },
            }
            grouped_submissions.setdefault((entry.target_type, entry.target_id), []).append(
                submission_obj
            )

        for gi in pack.state.global_insights:
            global_insights.append(
                {
                    "submitter_id": sub_id,
                    "insight_id": gi.insight_id,
                    "category": gi.category,
                    "title": gi.title,
                    "content": gi.content,
                    "related_hero_ids": list(gi.related_hero_ids),
                    "related_item_ids": list(gi.related_item_ids),
                    "related_augment_ids": list(gi.related_augment_ids),
                    "created_at": gi.created_at,
                    "updated_at": gi.updated_at,
                }
            )

        submitters.append(
            {
                "submitter_id": sub_id,
                "pack_path": str(pack.pack_path),
                "session_id": pack.state.session_id,
                "patch": pack.state.patch,
                "app_version": pack.state.app_version,
                "expert_profile": pack.state.expert_profile.to_dict(),
                "integrity_ok": pack.integrity_ok,
                "touched_count": touched_count,
                "global_insights_count": len(pack.state.global_insights),
            }
        )

    sorted_keys = sorted(
        grouped_submissions.keys(),
        key=lambda k: (0 if k[0] == "special_augment" else 1, int(k[1]) if k[1].isdigit() else 999999, k[1]),
    )

    proposals: list[dict[str, Any]] = []
    label_counts: dict[str, int] = {lbl: 0 for lbl in ALL_AUDIT_LABELS}
    proposal_label_counts: dict[str, int] = {lbl: 0 for lbl in ALL_AUDIT_LABELS}
    rule_error_count = 0
    rule_warning_count = 0

    for idx, (ttype, tid) in enumerate(sorted_keys, start=1):
        subs = grouped_submissions[(ttype, tid)]
        proposal_id = f"Proposal-{idx:03d}"
        first_sub = subs[0]
        group_label = _higher_precedence_label([str(s["label"]) for s in subs])
        proposal_label_counts[group_label] = proposal_label_counts.get(group_label, 0) + 1

        for s in subs:
            lbl = str(s["label"])
            label_counts[lbl] = label_counts.get(lbl, 0) + 1
            for rf in s["rule_findings"]:
                if rf["severity"] == "ERROR":
                    rule_error_count += 1
                elif rf["severity"] == "WARNING":
                    rule_warning_count += 1

        target_meta: dict[str, Any] = {}
        if ttype == "special_augment":
            sp = special_db.get_by_id(tid)
            if sp is not None:
                target_meta = {
                    "rarity": sp.rarity,
                    "archetype": sp.archetype,
                    "shifts_profile": sp.shifts_profile,
                    "transformative": sp.transformative,
                }
        else:
            hs = store.get_hero(tid, band_mode="all")
            sig = hero_sig_db.get(tid, str(first_sub["target_name"]))
            if hs is not None:
                target_meta = {
                    "hero_win_rate": round(hs.win_rate, 6),
                    "hero_games": int(hs.games),
                    "archetype": sig.archetype if sig is not None else "",
                }

        proposals.append(
            {
                "proposal_id": proposal_id,
                "target_type": ttype,
                "target_id": tid,
                "target_name": first_sub["target_name"],
                "target_meta": target_meta,
                "baseline_slots": first_sub["baseline_slots"],
                "baseline_trap_items": first_sub["baseline_trap_items"],
                "group_label": group_label,
                "consensus_summary": _summarize_consensus(subs),
                "submissions": subs,
            }
        )

    item_names: dict[str, str] = {
        it.item_id: it.name for it in catalog.all_items()
    }

    return {
        "patch": BASELINE_PATCH,
        "dataset_patch": DATASET_PATCH,
        "dataset_mode": DATASET_MODE,
        "has_high_items": has_high_items,
        "has_high_band": has_high_band,
        "has_high_augments": has_high_augments,
        "data_notice": data_notice,
        "flywheel_used": fw_index is not None,
        "flywheel_match_count": int(fw_index["match_count"]) if fw_index is not None else 0,
        "submitters": submitters,
        "proposals": proposals,
        "global_insights": global_insights,
        "item_names": item_names,
        "summary": {
            "pack_count": len(packs),
            "proposal_count": len(proposals),
            "submission_count": sum(len(p["submissions"]) for p in proposals),
            "skipped_unseen_count": skipped_unseen,
            "global_insights_count": len(global_insights),
            "label_counts": label_counts,
            "proposal_label_counts": proposal_label_counts,
            "rule_error_count": rule_error_count,
            "rule_warning_count": rule_warning_count,
            "has_high_items": has_high_items,
        },
    }
