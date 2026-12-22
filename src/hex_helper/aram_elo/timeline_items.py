"""Timeline Slot 1/2/3 completed-item reconstructor and bands/high/ 5-file dataset builder."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from hex_helper.data.store import (
    SIX_DIGIT_ITEM_ALIASES,
    TEAR_STACKED_TO_BASE,
    _BOOT_ITEM_IDS,
    _MAYHEM_ITEM_PREFIXES,
    _TRINKET_AND_FREE_ITEM_IDS,
)

# ARAM 950G Guardian starter items (not completed legendary items for Slot 1/2/3 tracking)
ARAM_GUARDIAN_STARTER_IDS: frozenset[str] = frozenset(
    {
        "2051",  # 守护者号角
        "3112",  # 守护者法球
        "3177",  # 守护者之刃
        "3184",  # 守护者战锤
    }
)

# Common consumables / potions / elixirs / starter components never eligible as Slot 1/2/3 legendaries
_NON_LEGENDARY_EXTRA_IDS: frozenset[str] = frozenset(
    {
        "2003",  # 生命药水
        "2031",  # 复用型药水
        "2055",  # 控制守卫
        "2138",  # 钢铁合剂
        "2139",  # 巫术合剂
        "2140",  # 愤怒合剂
        "2150",  # 贪欲合剂
        "2151",  # 技能合剂
        "2152",  # 力量合剂
        "2403",  # 小兵去质器
        "2420",  # 探索者的护臂散件/旧秒表
        "2421",  # 碎裂秒表
        "3070",  # 女神之泪
        "3801",  # 晶体护腕
        "3802",  # 遗失的章节
        "3803",  # 万世催化石
    }
)

# Built-in fallback catalog of standard ARAM / Mayhem completed legendary items when item_metadata.json is absent.
DEFAULT_COMPLETE_LEGENDARY_IDS: frozenset[str] = frozenset(
    {
        # AP / Mage / Burn / Pen
        "2503", "2504", "2508", "2510", "2517", "2520", "2522", "2524", "2525", "2526",
        "3003", "3026", "3031", "3032", "3033", "3036", "3039", "3040", "3041", "3046",
        "3050", "3053", "3065", "3068", "3071", "3072", "3074", "3075", "3078", "3083",
        "3084", "3085", "3087", "3089", "3091", "3094", "3095", "3100", "3102", "3107",
        "3109", "3110", "3115", "3116", "3118", "3119", "3121", "3124", "3135", "3137",
        "3139", "3142", "3143", "3146", "3152", "3153", "3156", "3157", "3161", "3165",
        "3179", "3181", "3190", "3193", "3222", "3302", "3430", "3504", "3508", "3742",
        "3748", "3814", "4005", "4011", "4401", "4403", "4628", "4629", "4633", "4636",
        "4637", "4644", "4645", "4646", "6333", "6609", "6610", "6616", "6617", "6620",
        "6621", "6631", "6632", "6653", "6655", "6657", "6662", "6664", "6665", "6672",
        "6673", "6675", "6676", "6692", "6694", "6695", "6696", "6697", "6698", "6699",
        "6701", "8001", "8010", "8020", "2065", "2501", "2502", "3002", "3004", "3042",
        "3025", "3011", "3012",
    }
)

HIGH_BAND_MIN_FULL_GAMES = 200
HIGH_BAND_MIN_BLEND_GAMES = 20
HIGH_BAND_BLEND_DENOM = 300.0
LOW_SAMPLE_THRESHOLD_HERO = 50
LOW_SAMPLE_THRESHOLD_ENTRY = 30


def canonicalize_item_id(item_id: str | int | None) -> str:
    """Normalize 6-digit Mayhem aliases and stacked Tear transforms to a canonical 4-digit item ID."""
    if item_id is None or isinstance(item_id, bool):
        return ""
    s = str(item_id).strip()
    if not s or not s.isdigit():
        return ""
    if int(s) <= 0:
        return ""
    s = SIX_DIGIT_ITEM_ALIASES.get(s, s)
    if len(s) == 6 and s[:2] in _MAYHEM_ITEM_PREFIXES:
        s = s[2:]
    return TEAR_STACKED_TO_BASE.get(s, s)


@dataclass(frozen=True)
class CompletedItemCatalog:
    """Authoritative classifier deciding whether an item ID is a completed legendary equipment item."""

    complete_ids: frozenset[str]
    item_names: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def default(cls) -> CompletedItemCatalog:
        return cls(complete_ids=DEFAULT_COMPLETE_LEGENDARY_IDS)

    @classmethod
    def from_item_metadata_dict(cls, meta: Mapping[str, Any]) -> CompletedItemCatalog:
        complete: set[str] = set()
        names: dict[str, str] = {}
        for raw_id, entry in meta.items():
            if not isinstance(entry, Mapping):
                continue
            cid = canonicalize_item_id(raw_id)
            if not cid:
                continue
            name = str(entry.get("name") or "").strip()
            if name and cid not in names:
                names[cid] = name
            if cid in _BOOT_ITEM_IDS or cid in _TRINKET_AND_FREE_ITEM_IDS:
                continue
            if cid in ARAM_GUARDIAN_STARTER_IDS or cid in _NON_LEGENDARY_EXTRA_IDS:
                continue
            category = str(entry.get("category") or "").strip().lower()
            types = {str(t) for t in (entry.get("types") or [])}
            gold = int(entry.get("total") or entry.get("gold") or 0)
            into_list = entry.get("into") or []
            if types & {"Boots", "Consumable", "Trinket"}:
                continue
            if name.endswith("靴") or name.endswith("胫甲"):
                continue
            if category == "complete_equipment":
                complete.add(cid)
            elif gold >= 2200 and not into_list:
                complete.add(cid)
        if not complete:
            complete = set(DEFAULT_COMPLETE_LEGENDARY_IDS)
        return cls(complete_ids=frozenset(complete), item_names=names)

    @classmethod
    def from_item_metadata_file(cls, path: Path | str) -> CompletedItemCatalog:
        p = Path(path)
        if not p.is_file():
            return cls.default()
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return cls.default()
        return cls.from_item_metadata_dict(raw)

    def is_completed_legendary(self, item_id: str | int | None) -> bool:
        cid = canonicalize_item_id(item_id)
        if not cid:
            return False
        if (
            cid in _BOOT_ITEM_IDS
            or cid in _TRINKET_AND_FREE_ITEM_IDS
            or cid in ARAM_GUARDIAN_STARTER_IDS
            or cid in _NON_LEGENDARY_EXTRA_IDS
        ):
            return False
        return cid in self.complete_ids

    def item_name(self, item_id: str) -> str:
        cid = canonicalize_item_id(item_id)
        return str(self.item_names.get(cid) or f"装备#{cid or item_id}")


@dataclass(frozen=True)
class PlayerSlotSequence:
    """Reconstructed chronological Slot 1 / 2 / 3 completed legendary purchases for one participant."""

    participant_id: int
    slot1_2_3_items: tuple[str, ...]
    slot_timestamps_ms: tuple[int, ...]
    purchased_legendaries_all: tuple[str, ...]
    undo_rollbacks: int = 0
    sold_legendaries: tuple[str, ...] = field(default_factory=tuple)


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def reconstruct_slot_sequences_from_timeline(
    timeline_payload: Mapping[str, Any] | None,
    *,
    catalog: CompletedItemCatalog | None = None,
    max_slots: int = 3,
) -> dict[int, PlayerSlotSequence]:
    """Reconstruct chronological Slot 1/2/3 completed legendary items per participantId.

    Handles LCU / Riot match timeline item events:
      - ITEM_PURCHASED: records completed legendary purchase in chronological order.
      - ITEM_UNDO: rolls back mistaken purchase (beforeId == legendary) or restores
        an undone sell (afterId == legendary) without double-counting slots.
      - ITEM_SOLD: marks legendary as sold (preserves historical slot if already kept,
        and allows ITEM_UNDO to cleanly restore without creating a duplicate slot).
      - ITEM_DESTROYED: ignored for legendary slot rollback because Tear transforms
        (e.g. 3003 -> 3040) emit ITEM_DESTROYED followed by transformed item creation
        which canonicalizes to the same base ID.
    """
    if not isinstance(timeline_payload, Mapping):
        return {}

    frames = timeline_payload.get("frames")
    if not isinstance(frames, list) or not frames:
        info = timeline_payload.get("info")
        if isinstance(info, Mapping):
            frames = info.get("frames")
    if not isinstance(frames, list) or not frames:
        return {}

    cat = catalog or CompletedItemCatalog.default()
    cap = max(1, int(max_slots))

    # Flatten and sort all item events strictly by (timestamp, frame_index, event_index)
    item_events: list[tuple[int, int, int, Mapping[str, Any]]] = []
    for f_idx, frame in enumerate(frames):
        if not isinstance(frame, Mapping):
            continue
        events = frame.get("events")
        if not isinstance(events, list):
            continue
        for e_idx, ev in enumerate(events):
            if not isinstance(ev, Mapping):
                continue
            ev_type = str(ev.get("type") or "").strip().upper()
            if ev_type not in ("ITEM_PURCHASED", "ITEM_UNDO", "ITEM_SOLD", "ITEM_DESTROYED"):
                continue
            ts = max(0, _safe_int(ev.get("timestamp"), 0))
            item_events.append((ts, f_idx, e_idx, ev))

    item_events.sort(key=lambda row: (row[0], row[1], row[2]))

    # Per-participant state:
    #   history: list of [canonical_item_id, purchase_timestamp_ms] in true purchase order
    #   active_owned: multiset Counter of currently held canonical legendaries
    #   sold_stack: list of canonical item IDs sold (for undo-of-sell detection)
    #   undo_rollbacks: count of rolled-back legendary purchases
    histories: dict[int, list[tuple[str, int]]] = defaultdict(list)
    active_owned: dict[int, Counter[str]] = defaultdict(Counter)
    sold_records: dict[int, list[str]] = defaultdict(list)
    undo_counts: dict[int, int] = defaultdict(int)
    seen_pids: set[int] = set()

    for ts, _f_idx, _e_idx, ev in item_events:
        pid = _safe_int(ev.get("participantId"), 0)
        if pid <= 0:
            continue
        seen_pids.add(pid)
        ev_type = str(ev.get("type") or "").strip().upper()

        if ev_type == "ITEM_PURCHASED":
            raw_iid = ev.get("itemId")
            if not cat.is_completed_legendary(raw_iid):
                continue
            cid = canonicalize_item_id(raw_iid)
            if not cid:
                continue
            active_owned[pid][cid] += 1
            # Deduplicate identical canonical legendary (e.g. Tear transform or re-buy of same item)
            if all(existing_cid != cid for existing_cid, _ in histories[pid]):
                histories[pid].append((cid, ts))

        elif ev_type == "ITEM_SOLD":
            raw_iid = ev.get("itemId")
            if not cat.is_completed_legendary(raw_iid):
                continue
            cid = canonicalize_item_id(raw_iid)
            if not cid:
                continue
            if active_owned[pid][cid] > 0:
                active_owned[pid][cid] -= 1
            sold_records[pid].append(cid)

        elif ev_type == "ITEM_UNDO":
            before_raw = ev.get("beforeId")
            after_raw = ev.get("afterId")
            before_leg = cat.is_completed_legendary(before_raw)
            after_leg = cat.is_completed_legendary(after_raw)
            before_cid = canonicalize_item_id(before_raw) if before_leg else ""
            after_cid = canonicalize_item_id(after_raw) if after_leg else ""

            # Case A: Player bought legendary `before_cid` and hit Undo -> roll back purchase
            if before_cid and before_cid != after_cid:
                if active_owned[pid][before_cid] > 0:
                    active_owned[pid][before_cid] -= 1
                # Remove the most recent matching entry from history if no longer owned
                if active_owned[pid][before_cid] <= 0:
                    hist = histories[pid]
                    for idx in range(len(hist) - 1, -1, -1):
                        if hist[idx][0] == before_cid:
                            hist.pop(idx)
                            undo_counts[pid] += 1
                            break

            # Case B: Player sold legendary `after_cid` and hit Undo -> restore ownership without duplicate slot
            if after_cid and after_cid != before_cid:
                active_owned[pid][after_cid] += 1
                solds = sold_records[pid]
                for idx in range(len(solds) - 1, -1, -1):
                    if solds[idx] == after_cid:
                        solds.pop(idx)
                        break
                if all(existing_cid != after_cid for existing_cid, _ in histories[pid]):
                    histories[pid].append((after_cid, ts))

        # ITEM_DESTROYED intentionally does not pop legendary history (handles Tear upgrade 3003 -> 3040)

    out: dict[int, PlayerSlotSequence] = {}
    for pid in sorted(seen_pids):
        hist = histories.get(pid, [])
        all_ids = tuple(cid for cid, _ in hist)
        slot_slice = hist[:cap]
        out[pid] = PlayerSlotSequence(
            participant_id=pid,
            slot1_2_3_items=tuple(cid for cid, _ in slot_slice),
            slot_timestamps_ms=tuple(ts for _, ts in slot_slice),
            purchased_legendaries_all=all_ids,
            undo_rollbacks=undo_counts.get(pid, 0),
            sold_legendaries=tuple(sold_records.get(pid, [])),
        )
    return out


def compute_high_band_blend_weight(games: int) -> float:
    """Smooth blend weight between high band and all band: 0 (<20), games/300 (20..199), 1.0 (>=200)."""
    g = max(0, int(games))
    if g < HIGH_BAND_MIN_BLEND_GAMES:
        return 0.0
    if g >= HIGH_BAND_MIN_FULL_GAMES:
        return 1.0
    return round(min(1.0, g / HIGH_BAND_BLEND_DENOM), 6)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_high_band_dataset(
    matches: Iterable[Any],
    *,
    hero_meta: Mapping[str, Mapping[str, Any]] | None = None,
    catalog: CompletedItemCatalog | None = None,
    min_core_build_games: int = 1,
    min_aug_item_games: int = 1,
) -> dict[str, Any]:
    """Aggregate filtered top-Elo matches into the exact 5-file bands/high/ dataset + slot breakdown.

    Compatible with `DatasetSyncer.HIGH_BAND_DATASET_FILES` and `DataStore.load_from_dir()`:
      1. `bands/high/heroes.json`
      2. `bands/high/hero_augments.json`
      3. `bands/high/hero_item_recommendations.json`
      4. `bands/high/core_builds.json` (ordered=True strictly from Slot 1/2/3 purchase sequences!)
      5. `bands/high/hero_augment_items.json`
      + Bonus `bands/high/hero_slot_items.json` (explicit Slot 1 / 2 / 3 item stats & item_global_bias).
    """
    cat = catalog or CompletedItemCatalog.default()
    h_meta = hero_meta or {}

    hero_gw: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [games, wins]
    hero_aug_gw: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    hero_item_gw: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    hero_core_gw: dict[str, dict[tuple[str, ...], list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    hero_aug_item_gw: dict[str, dict[str, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )
    # hero_id -> slot_str ("1"|"2"|"3") -> item_id -> [games, wins]
    hero_slot_item_gw: dict[str, dict[str, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )

    total_matches = 0
    total_player_rows = 0

    for match in matches:
        players = getattr(match, "players", None)
        if players is None and isinstance(match, Mapping):
            players = match.get("players") or match.get("participants") or []
        if not players:
            continue
        total_matches += 1
        for p in players:
            if isinstance(p, Mapping):
                hid = str(p.get("hero_id") or "").strip()
                won = 1 if int(p.get("won", 0)) == 1 else 0
                slot_items = tuple(p.get("slot1_2_3_items") or ())
                final_items = tuple(p.get("final_items") or ())
                augs = tuple(p.get("selected_augments") or ())
            else:
                hid = str(getattr(p, "hero_id", "") or "").strip()
                won = 1 if int(getattr(p, "won", 0)) == 1 else 0
                slot_items = tuple(getattr(p, "slot1_2_3_items", ()) or ())
                final_items = tuple(getattr(p, "final_items", ()) or ())
                augs = tuple(getattr(p, "selected_augments", ()) or ())

            if not hid:
                continue
            total_player_rows += 1
            hero_gw[hid][0] += 1
            hero_gw[hid][1] += won

            # Deduplicated augments per player
            seen_augs: list[str] = []
            for raw_aid in augs:
                aid = str(raw_aid).strip()
                if aid and aid not in seen_augs:
                    seen_augs.append(aid)
                    hero_aug_gw[hid][aid][0] += 1
                    hero_aug_gw[hid][aid][1] += won

            # Canonical completed items (union of slot1_2_3_items and completed final_items, deduplicated)
            seen_items: set[str] = set()
            for raw_iid in (*slot_items, *final_items):
                cid = canonicalize_item_id(raw_iid)
                if not cid or cid in seen_items or not cat.is_completed_legendary(cid):
                    continue
                seen_items.add(cid)
                hero_item_gw[hid][cid][0] += 1
                hero_item_gw[hid][cid][1] += won

            # Ordered Slot 1 / 2 / 3 sequences (strictly from real timeline purchase order)
            clean_slots: list[str] = []
            for raw_sid in slot_items:
                cid = canonicalize_item_id(raw_sid)
                if cid and cid not in clean_slots and cat.is_completed_legendary(cid):
                    clean_slots.append(cid)
                if len(clean_slots) >= 3:
                    break

            for idx, cid in enumerate(clean_slots, start=1):
                hero_slot_item_gw[hid][str(idx)][cid][0] += 1
                hero_slot_item_gw[hid][str(idx)][cid][1] += won

            if len(clean_slots) >= 2:
                seq_key = tuple(clean_slots[:3])
                hero_core_gw[hid][seq_key][0] += 1
                hero_core_gw[hid][seq_key][1] += won

            # Augment x completed item co-occurrence
            for aid in seen_augs:
                for cid in seen_items:
                    hero_aug_item_gw[hid][aid][cid][0] += 1
                    hero_aug_item_gw[hid][aid][cid][1] += won

    # 1. heroes.json (ranked by win_rate with sample stability)
    hero_ranking_keys: list[tuple[str, float, int]] = []
    for hid, (g, w) in hero_gw.items():
        wr = (w / g) if g > 0 else 0.5
        hero_ranking_keys.append((hid, wr, g))
    hero_ranking_keys.sort(key=lambda row: (-row[1], -row[2], row[0]))
    rank_by_hero = {hid: rank for rank, (hid, _, _) in enumerate(hero_ranking_keys, start=1)}

    heroes_json: dict[str, dict[str, Any]] = {}
    for hid in sorted(hero_gw.keys(), key=lambda x: (int(x) if x.isdigit() else 999999, x)):
        g, w = hero_gw[hid]
        wr = round(w / g, 6) if g > 0 else 0.5
        pr = round(g / max(1, total_player_rows), 6)
        meta_entry = h_meta.get(hid) if isinstance(h_meta.get(hid), Mapping) else {}
        heroes_json[hid] = {
            "games": g,
            "wins": w,
            "win_rate": wr,
            "pick_rate": pr,
            "rank": rank_by_hero.get(hid, 999),
            "name": str(meta_entry.get("name") or f"英雄#{hid}"),
            "title": str(meta_entry.get("title") or ""),
            "low_sample": g < LOW_SAMPLE_THRESHOLD_HERO,
            "blend_weight": compute_high_band_blend_weight(g),
        }

    # 2. hero_augments.json
    hero_augments_json: dict[str, dict[str, dict[str, Any]]] = {}
    for hid, aug_map in sorted(hero_aug_gw.items()):
        inner: dict[str, dict[str, Any]] = {}
        for aid, (g, w) in sorted(aug_map.items()):
            inner[aid] = {
                "games": g,
                "wins": w,
                "win_rate": round(w / g, 6) if g > 0 else 0.5,
                "low_sample": g < LOW_SAMPLE_THRESHOLD_ENTRY,
            }
        hero_augments_json[hid] = inner

    # 3. hero_item_recommendations.json
    hero_item_recs_json: dict[str, dict[str, dict[str, Any]]] = {}
    for hid, item_map in sorted(hero_item_gw.items()):
        inner_i: dict[str, dict[str, Any]] = {}
        for iid, (g, w) in sorted(item_map.items()):
            inner_i[iid] = {
                "games": g,
                "wins": w,
                "win_rate": round(w / g, 6) if g > 0 else 0.5,
                "low_sample": g < LOW_SAMPLE_THRESHOLD_ENTRY,
            }
        hero_item_recs_json[hid] = inner_i

    # 4. core_builds.json (ordered=True strictly from Slot 1/2/3)
    core_builds_json: dict[str, list[dict[str, Any]]] = {}
    for hid, seq_map in sorted(hero_core_gw.items()):
        h_games = max(1, hero_gw[hid][0])
        entries: list[dict[str, Any]] = []
        for seq_items, (g, w) in seq_map.items():
            if g < min_core_build_games:
                continue
            entries.append(
                {
                    "items": list(seq_items),
                    "ordered": True,
                    "games": g,
                    "wins": w,
                    "win": round(w / g, 6) if g > 0 else 0.5,
                    "pick": round(g / h_games, 6),
                }
            )
        entries.sort(key=lambda e: (-e["games"], -e["win"], e["items"]))
        core_builds_json[hid] = entries[:20]

    # 5. hero_augment_items.json
    hero_augment_items_json: dict[str, dict[str, dict[str, Any]]] = {}
    for hid, aug_map in sorted(hero_aug_item_gw.items()):
        aug_out: dict[str, dict[str, Any]] = {}
        for aid, item_map in sorted(aug_map.items()):
            ag, aw = hero_aug_gw[hid][aid]
            item_rows: list[dict[str, Any]] = []
            for iid, (g, w) in item_map.items():
                if g < min_aug_item_games:
                    continue
                total_ig, total_iw = hero_item_gw[hid][iid]
                ctrl_g = max(0, total_ig - g)
                ctrl_w = max(0, total_iw - w)
                item_rows.append(
                    {
                        "item": iid,
                        "name": cat.item_name(iid),
                        "games": g,
                        "wins": w,
                        "low_sample": g < LOW_SAMPLE_THRESHOLD_ENTRY,
                        "control": {"games": ctrl_g, "wins": ctrl_w},
                        "style": "",
                    }
                )
            item_rows.sort(key=lambda r: (-r["games"], -(r["wins"] / max(1, r["games"])), r["item"]))
            if item_rows:
                aug_out[aid] = {
                    "baseline": {"games": ag, "wins": aw},
                    "items": item_rows[:25],
                    "total": ag,
                    "source": "hex_top_elo_pipeline",
                }
        if aug_out:
            hero_augment_items_json[hid] = aug_out

    # 6. Bonus hero_slot_items.json (explicit Slot 1 / 2 / 3 breakdown + top-band item_global_bias)
    hero_slot_items_json: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for hid, slot_map in sorted(hero_slot_item_gw.items()):
        slot_out: dict[str, dict[str, dict[str, Any]]] = {}
        for slot_str in ("1", "2", "3"):
            imap = slot_map.get(slot_str)
            if not imap:
                continue
            slot_total = max(1, sum(gw[0] for gw in imap.values()))
            slot_out[slot_str] = {
                iid: {
                    "games": g,
                    "wins": w,
                    "win_rate": round(w / g, 6) if g > 0 else 0.5,
                    "pick_rate": round(g / slot_total, 6),
                    "low_sample": g < LOW_SAMPLE_THRESHOLD_ENTRY,
                }
                for iid, (g, w) in sorted(imap.items(), key=lambda kv: (-kv[1][0], kv[0]))
            }
        if slot_out:
            hero_slot_items_json[hid] = slot_out

    # Compute high-band independent item_global_bias (weighted excess WR over hero WR across >=2 heroes)
    bias_num: dict[str, float] = defaultdict(float)
    bias_den: dict[str, int] = defaultdict(int)
    bias_heroes: dict[str, int] = defaultdict(int)
    for hid, imap in hero_item_gw.items():
        hg, hw = hero_gw[hid]
        if hg <= 0:
            continue
        h_wr = hw / hg
        for iid, (g, w) in imap.items():
            if g >= 5 and (g / hg) >= 0.08:
                delta = (w / g) - h_wr
                bias_num[iid] += delta * g
                bias_den[iid] += g
                bias_heroes[iid] += 1

    item_global_bias = {
        iid: round(max(-0.06, min(0.06, bias_num[iid] / den)), 6)
        for iid, den in sorted(bias_den.items())
        if bias_heroes[iid] >= 2 and den > 0
    }

    return {
        "summary": {
            "matches": total_matches,
            "player_rows": total_player_rows,
            "heroes_covered": len(heroes_json),
            "full_release_heroes": sum(
                1 for h in heroes_json.values() if int(h["games"]) >= HIGH_BAND_MIN_FULL_GAMES
            ),
            "blended_heroes": sum(
                1
                for h in heroes_json.values()
                if HIGH_BAND_MIN_BLEND_GAMES <= int(h["games"]) < HIGH_BAND_MIN_FULL_GAMES
            ),
            "item_global_bias": item_global_bias,
        },
        "files": {
            "bands/high/heroes.json": heroes_json,
            "bands/high/hero_augments.json": hero_augments_json,
            "bands/high/hero_item_recommendations.json": hero_item_recs_json,
            "bands/high/core_builds.json": core_builds_json,
            "bands/high/hero_augment_items.json": hero_augment_items_json,
            "bands/high/hero_slot_items.json": hero_slot_items_json,
        },
    }


def export_high_band_dataset(
    dataset_dir: Path | str,
    bundle: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Write all bands/high/ JSON files atomically under dataset_dir and return SHA-256 manifest."""
    base = Path(dataset_dir)
    files = bundle.get("files") or {}
    manifest: dict[str, dict[str, Any]] = {}
    for rel_path, obj in files.items():
        target = base / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(raw)
        tmp.replace(target)
        manifest[str(rel_path)] = {
            "sha256": _sha256_bytes(raw),
            "bytes": len(raw),
        }
    return manifest
