"""Offline Patch 26.24 baseline loader for special augments (92) and heroes (173)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys

from hex_helper.calibrator.item_catalog import CATEGORY_COMPLETE, CalibratorItemCatalog
from hex_helper.calibrator.models import (
    MAX_ITEMS_PER_SLOT,
    MAX_SLOTS,
    BaselineRecord,
    BuildSlot,
    SlotItemEntry,
)
from hex_helper.data.hero_signatures import HeroSignatureDatabase
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.special_builds import SpecialAugmentDatabase, SpecialSlotTier
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.ui.pinyin_match import to_pinyin_initials
from hex_helper.ui.theme import resolve_assets_dir

BASELINE_PATCH = "26.24"
DATASET_PATCH = "16.24"
DATASET_MODE = "normal"


@dataclass(frozen=True)
class OfflineBaselineBundle:
    """In-memory offline 26.24 baseline catalog and records (strictly zero win-rate data)."""

    patch: str
    seed_dir: Path
    item_catalog: CalibratorItemCatalog
    special_records: list[BaselineRecord]
    hero_records: list[BaselineRecord]
    special_by_id: dict[str, BaselineRecord]
    hero_by_id: dict[str, BaselineRecord]


def resolve_bundled_seed_dir(explicit_dir: Path | None = None) -> Path:
    """Locate offline 26.24 seed directory across explicit path, PyInstaller bundle, and repo."""
    if explicit_dir is not None:
        p = Path(explicit_dir)
        if not p.is_dir():
            raise FileNotFoundError(f"Seed directory not found: {p}")
        return p

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_seed = Path(str(meipass)) / "bundled_seed"
        if frozen_seed.is_dir():
            return frozen_seed

    if getattr(sys, "frozen", False):
        exe_seed = Path(sys.executable).resolve().parent / "bundled_seed"
        if exe_seed.is_dir():
            return exe_seed

    repo_root = Path(__file__).resolve().parents[3]
    calibrator_seed = repo_root / "build" / "calibrator_seed"
    if (calibrator_seed / "datasets" / DATASET_PATCH / DATASET_MODE).is_dir():
        return calibrator_seed

    bundled_seed = repo_root / "build" / "bundled_seed"
    if (bundled_seed / "datasets" / DATASET_PATCH / DATASET_MODE).is_dir():
        return bundled_seed

    raise FileNotFoundError(
        f"Cannot locate offline {DATASET_PATCH}/{DATASET_MODE} bundled_seed directory"
    )


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_probe_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def resolve_workspace_dir(explicit_dir: Path | None = None) -> Path:
    """Resolve persistent workspace directory for calibration state & event logs."""
    if explicit_dir is not None:
        p = Path(explicit_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    env_dir = os.environ.get("HEX_CALIBRATOR_DATA_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    if getattr(sys, "frozen", False):
        sibling = Path(sys.executable).resolve().parent / "calibrator_data"
        if _is_dir_writable(sibling):
            return sibling
        local_app = Path(
            os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        ) / "HexBuildCalibrator"
        local_app.mkdir(parents=True, exist_ok=True)
        return local_app

    repo_root = Path(__file__).resolve().parents[3]
    ws = repo_root / "data" / "calibrator_workspace"
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def build_slots_from_slot_tiers(
    slot_tiers: Sequence[SpecialSlotTier],
    force_items: Sequence[str] = (),
) -> list[BuildSlot]:
    """Reconstruct 6 BuildSlot objects directly from SpecialSlotTier entries."""
    force_set = {normalize_item_id(x) for x in force_items if normalize_item_id(x)}
    buckets: list[list[SlotItemEntry]] = [[] for _ in range(MAX_SLOTS)]
    idx_by_slot: list[dict[str, int]] = [{} for _ in range(MAX_SLOTS)]

    for tier in slot_tiers:
        slot_idx = int(tier.slot) - 1
        if not (0 <= slot_idx < MAX_SLOTS):
            continue
        for raw_id in tier.items:
            nid = normalize_item_id(raw_id)
            if not nid:
                continue
            is_force = bool(tier.force and nid in force_set)
            if nid in idx_by_slot[slot_idx]:
                pos = idx_by_slot[slot_idx][nid]
                if is_force and not buckets[slot_idx][pos].is_force:
                    buckets[slot_idx][pos] = SlotItemEntry(item_id=nid, is_force=True)
                continue
            if len(buckets[slot_idx]) >= MAX_ITEMS_PER_SLOT:
                continue
            idx_by_slot[slot_idx][nid] = len(buckets[slot_idx])
            buckets[slot_idx].append(SlotItemEntry(item_id=nid, is_force=is_force))

    return [BuildSlot(slot_index=i, items=buckets[i]) for i in range(MAX_SLOTS)]


def pack_items_into_slots(ordered_items: Sequence[tuple[str, bool]]) -> list[BuildSlot]:
    """Pack up to 24 ordered items across 6 slots with reverse-slot parallel overflow.

    Items 0..5 go into slots 0..5 at pos=0. Items 6.. append into slots in reverse
    order 5 -> 4 -> 3 -> 2 -> 1 -> 0 while each slot has < MAX_ITEMS_PER_SLOT (4).
    """
    buckets: list[list[SlotItemEntry]] = [[] for _ in range(MAX_SLOTS)]
    seen_per_slot: list[set[str]] = [set() for _ in range(MAX_SLOTS)]

    for idx, (raw_id, is_force) in enumerate(ordered_items):
        nid = normalize_item_id(raw_id)
        if not nid:
            continue
        entry = SlotItemEntry(item_id=nid, is_force=bool(is_force))
        if idx < MAX_SLOTS:
            if nid not in seen_per_slot[idx]:
                seen_per_slot[idx].add(nid)
                buckets[idx].append(entry)
            continue

        offset = idx - MAX_SLOTS
        placed = False
        for step in range(MAX_SLOTS):
            target_slot = MAX_SLOTS - 1 - ((offset + step) % MAX_SLOTS)
            if len(buckets[target_slot]) < MAX_ITEMS_PER_SLOT and nid not in seen_per_slot[target_slot]:
                seen_per_slot[target_slot].add(nid)
                buckets[target_slot].append(entry)
                placed = True
                break
        if not placed:
            break

    return [BuildSlot(slot_index=i, items=buckets[i]) for i in range(MAX_SLOTS)]


def _dedup_ordered_pairs(raw_pairs: Sequence[tuple[str, bool]]) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    idx_by_id: dict[str, int] = {}
    for raw_id, is_force in raw_pairs:
        nid = normalize_item_id(raw_id)
        if not nid:
            continue
        if nid in idx_by_id:
            if is_force and not out[idx_by_id[nid]][1]:
                out[idx_by_id[nid]] = (nid, True)
            continue
        idx_by_id[nid] = len(out)
        out.append((nid, bool(is_force)))
    return out


def _dedup_strings(values: Sequence[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for val in values:
        s = str(val or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


_RE_PCT_STAT = re.compile(r"\d+(?:\.\d+)?%\s*(?:胜率|选取率|出场率)")
_RE_ANY_PCT = re.compile(r"\d+(?:\.\d+)?%")


def _sanitize_blind_note(text: str, *, strip_all_percent: bool = False) -> str:
    """Remove big-data win-rate / pick-rate phrasing from baseline notes for blind calibration."""
    out = str(text or "").strip()
    if not out:
        return ""
    out = _RE_PCT_STAT.sub("", out)
    out = out.replace("大乱斗高胜率实证核心为", "大乱斗常规推荐核心为")
    out = out.replace("最高胜率", "首选")
    out = out.replace("实测胜率", "实测适配")
    out = out.replace("高胜率", "常用")
    out = out.replace("低胜率", "非主流")
    out = out.replace("胜率", "适配度").replace("选取率", "热度").replace("出场率", "热度")
    if strip_all_percent:
        out = _RE_ANY_PCT.sub("", out)
    return re.sub(r"\s{2,}", " ", out).strip()


def load_offline_baseline(
    seed_dir: Path | None = None,
    *,
    extra_icon_dirs: Sequence[Path] = (),
) -> OfflineBaselineBundle:
    """Load offline 26.24 special augments and hero baselines without local user overrides."""
    eff_seed = resolve_bundled_seed_dir(seed_dir)
    item_catalog = CalibratorItemCatalog.from_bundled_seed(
        eff_seed,
        extra_icon_dirs=extra_icon_dirs,
    )

    static_assets = StaticAssetsManager(eff_seed, proxy_url="")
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
    # Explicitly pass user_override_path=bundled_path to disable %LOCALAPPDATA% overrides.
    special_db = SpecialAugmentDatabase(
        bundled_path=special_path,
        user_override_path=special_path,
    )
    hero_sig_db = HeroSignatureDatabase(
        bundled_path=hero_sig_path,
        user_override_path=hero_sig_path,
    )

    special_records: list[BaselineRecord] = []
    special_by_id: dict[str, BaselineRecord] = {}
    for entry in special_db.entries:
        aid = str(entry.augment_id).strip()
        if not aid:
            continue
        if entry.slot_tiers:
            default_slots = build_slots_from_slot_tiers(entry.slot_tiers, entry.force_items)
        else:
            raw_pairs: list[tuple[str, bool]] = [
                (x, True) for x in entry.force_items
            ] + [
                (x, False) for x in entry.core_items
            ]
            ordered_items = _dedup_ordered_pairs(raw_pairs)
            default_slots = pack_items_into_slots(ordered_items)
        default_traps = _dedup_strings([normalize_item_id(x) for x in entry.forbid_items])
        audit_status = _sanitize_blind_note(entry.audit_status, strip_all_percent=True) or "uncalibrated"
        record = BaselineRecord(
            target_type="special_augment",
            target_id=aid,
            name=entry.name,
            subtitle=_sanitize_blind_note(entry.archetype, strip_all_percent=False),
            category=_sanitize_blind_note(entry.archetype, strip_all_percent=False),
            rarity=entry.rarity,
            aliases=entry.aliases,
            mechanic=_sanitize_blind_note(entry.mechanic, strip_all_percent=False),
            default_avoid_note=_sanitize_blind_note(entry.avoid_note, strip_all_percent=False),
            default_playstyle_tip=_sanitize_blind_note(entry.playstyle_tip, strip_all_percent=False),
            default_slots=default_slots,
            default_trap_items=default_traps,
            extra_meta={
                "shifts_profile": entry.shifts_profile,
                "transformative": entry.transformative,
                "allow_off_profile": entry.allow_off_profile,
                "forbid_items": list(default_traps),
                "required_tags": list(entry.required_tags),
                "stat_keys": list(entry.stat_keys),
                "penalize_tags": list(entry.penalize_tags),
                "audit_status": audit_status,
                "pinyin": to_pinyin_initials(entry.name),
            },
        )
        special_records.append(record)
        special_by_id[aid] = record

    # Sort heroes deterministically by CN pinyin/name/ID — never by win_rate.
    heroes_sorted = sorted(
        store.all_heroes(),
        key=lambda h: (
            to_pinyin_initials(h.name),
            h.name,
            int(h.hero_id) if h.hero_id.isdigit() else 999999,
            h.hero_id,
        ),
    )

    hero_records: list[BaselineRecord] = []
    hero_by_id: dict[str, BaselineRecord] = {}
    for hero in heroes_sorted:
        hid = str(hero.hero_id).strip()
        if not hid:
            continue
        sig = hero_sig_db.get(hid, hero.name)
        raw_pairs: list[tuple[str, bool]] = []
        if sig is not None:
            raw_pairs.extend((x, True) for x in sig.starter_items)
            raw_pairs.extend((x, False) for x in sig.signature_items)

        ordered_items = _dedup_ordered_pairs(raw_pairs)
        seen_ids = {iid for iid, _ in ordered_items}

        if len(ordered_items) < MAX_SLOTS:
            core_builds = store.get_core_builds(hid, band_mode="all")
            if core_builds:
                for raw_iid in core_builds[0].items:
                    nid = normalize_item_id(raw_iid)
                    if nid and nid not in seen_ids and item_catalog.get(nid) is not None:
                        seen_ids.add(nid)
                        ordered_items.append((nid, False))
                        if len(ordered_items) >= MAX_SLOTS:
                            break

        if len(ordered_items) < MAX_SLOTS:
            recs = store.get_hero_item_recs(hid, band_mode="all")
            merged_games: dict[str, int] = {}
            for raw_iid, rec in recs.items():
                nid = normalize_item_id(raw_iid)
                cat_item = item_catalog.get(nid)
                if cat_item is None or cat_item.category != CATEGORY_COMPLETE:
                    continue
                merged_games[nid] = merged_games.get(nid, 0) + int(rec.games or 0)
            for nid, _games in sorted(merged_games.items(), key=lambda kv: (-kv[1], kv[0])):
                if nid not in seen_ids:
                    seen_ids.add(nid)
                    ordered_items.append((nid, False))
                    if len(ordered_items) >= MAX_SLOTS:
                        break

        default_slots = pack_items_into_slots(ordered_items)
        default_traps = (
            _dedup_strings([normalize_item_id(x) for x in sig.avoid_passive])
            if sig is not None
            else []
        )
        aliases = tuple(
            a
            for a in _dedup_strings(
                [
                    hero.title,
                    static_assets.hero_aliases.get(hid, ""),
                    static_assets.hero_cn_names.get(hid, ""),
                    static_assets.hero_titles.get(hid, ""),
                ]
            )
            if a != hero.name
        )
        record = BaselineRecord(
            target_type="hero",
            target_id=hid,
            name=hero.name,
            subtitle=_sanitize_blind_note(hero.title, strip_all_percent=True),
            category=_sanitize_blind_note(sig.archetype, strip_all_percent=True) if sig is not None else "",
            rarity="",
            aliases=aliases,
            mechanic="",
            default_avoid_note="",
            default_playstyle_tip=_sanitize_blind_note(sig.note, strip_all_percent=True) if sig is not None else "",
            default_slots=default_slots,
            default_trap_items=default_traps,
            extra_meta={
                "roles": list(static_assets.hero_roles.get(hid, ())),
                "en_alias": static_assets.hero_aliases.get(hid, ""),
                "pinyin": to_pinyin_initials(f"{hero.name} {hero.title}"),
            },
        )
        hero_records.append(record)
        hero_by_id[hid] = record

    return OfflineBaselineBundle(
        patch=BASELINE_PATCH,
        seed_dir=eff_seed,
        item_catalog=item_catalog,
        special_records=special_records,
        hero_records=hero_records,
        special_by_id=special_by_id,
        hero_by_id=hero_by_id,
    )
