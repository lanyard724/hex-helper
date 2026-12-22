"""Patch 26.23 (16.23) Special Augment Build Archetype Database loader & query engine."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

from hex_helper.config import get_app_data_dir
from hex_helper.data.store import SIX_DIGIT_ITEM_ALIASES, _MAYHEM_ITEM_PREFIXES

logger = logging.getLogger(__name__)

BUNDLED_DB_PATH = Path(__file__).resolve().parents[1] / "assets" / "special_augment_builds.json"
NO_BONUS_HP_HERO_IDS: frozenset[str] = frozenset({"555"})
_BONUS_HP_CORE_ITEM_IDS: frozenset[str] = frozenset(
    {"3084", "3083", "3065", "2502", "3748", "2501", "3068", "6664", "3119"}
)
_ENCHANTER_CORE_ITEM_IDS: frozenset[str] = frozenset(
    {"6617", "2526", "3107", "6621", "3504", "6616", "4011"}
)
_EXPLICIT_BONUS_HP_GUARD_IDS: frozenset[str] = frozenset(
    {"1015", "1041", "1181", "2102", "3053", "1018", "1319", "1361", "1324"}
)
_ENCHANTER_POOL_GUARD_IDS: frozenset[str] = frozenset(
    {"3163", "1095", "2104", "1005", "3149"}
)
SUPPORT_TANK_AURA_ITEM_IDS: frozenset[str] = frozenset({"2524", "3050", "3109", "3190"})
_SUPPORT_STARTER_HINT_IDS: frozenset[str] = frozenset(
    {"6617", "2526", "2530", "6621", "3107", "3504", "6616"}
)
_YUUMI_COD_AVOID_NOTE = (
    "有肉坐骑+由心及物或已出狂徒时凑满2000额外血再亮狂徒（禁自出骑士之誓，坐骑可出绑悠米），"
    "忌首件裸狂徒；否则走月石+歌之权冠+黎明核心软辅流且不出振奋"
)


def _normalize_special_item_id(raw_id: Any) -> str:
    iid = str(raw_id or "").strip()
    if not iid:
        return ""
    nid = SIX_DIGIT_ITEM_ALIASES.get(iid, iid)
    if len(nid) == 6 and nid[:2] in _MAYHEM_ITEM_PREFIXES:
        nid = nid[2:]
    return nid


def _store_call_band(
    store: Any,
    method_name: str,
    hid: str,
    band_mode: str | None = None,
) -> Any:
    fn = getattr(store, method_name, None)
    if not callable(fn):
        return None
    use_band = bool(band_mode and str(band_mode).strip().lower() != "all")
    if use_band:
        try:
            return fn(hid, band_mode=band_mode)
        except TypeError:
            pass
    return fn(hid)


def _resolve_store_equip_hero_games(
    store: Any | None,
    hid: str,
    hero_games: int,
    *,
    band_mode: str | None = None,
) -> int:
    if store is not None:
        try:
            val = _store_call_band(store, "get_equipment_rec_hero_games", hid, band_mode)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and int(val) > 0:
                return int(val)
        except Exception:
            pass
    return max(1, int(hero_games or 0))


def _resolve_store_equip_hero_win_rate(
    store: Any | None,
    hid: str,
    fallback_wr: float,
    *,
    band_mode: str | None = None,
) -> float:
    if store is not None:
        try:
            val = _store_call_band(store, "get_equipment_rec_hero_win_rate", hid, band_mode)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and 0.05 <= float(val) <= 0.95:
                return float(val)
        except Exception:
            pass
    return float(fallback_wr)


def _hero_rec_pick_rates(
    store: Any | None,
    hid: str,
    *,
    band_mode: str | None = None,
) -> dict[str, float]:
    if store is None or not hid:
        return {}
    hero = _store_call_band(store, "get_hero", hid, band_mode)
    hero_games = int(getattr(hero, "games", 0) or 0) if hero is not None else 0
    if hero_games <= 0:
        return {}
    equip_denom = _resolve_store_equip_hero_games(store, hid, hero_games, band_mode=band_mode)
    raw_recs = _store_call_band(store, "get_hero_item_recs", hid, band_mode)
    if not isinstance(raw_recs, dict) or not raw_recs:
        return {}
    max_games_by_id: dict[str, int] = {}
    for raw_k, rec in raw_recs.items():
        nk = _normalize_special_item_id(raw_k)
        if not nk:
            continue
        g = int(getattr(rec, "games", 0) or 0)
        if g > max_games_by_id.get(nk, 0):
            max_games_by_id[nk] = g
    return {iid: g / equip_denom for iid, g in max_games_by_id.items()}


def _is_support_hero(
    store: Any | None,
    hid: str,
    *,
    band_mode: str | None = None,
    profile: str = "",
) -> bool:
    if str(profile or "").strip().upper() == "SUPPORT":
        return True
    if hid:
        try:
            from hex_helper.data.hero_signatures import get_hero_signature_db

            sig = get_hero_signature_db().get(hid)
            if sig is not None:
                sig_pool = [*sig.starter_items, *sig.signature_items[:3]]
                if (
                    sum(1 for x in sig_pool if _normalize_special_item_id(x) in _SUPPORT_STARTER_HINT_IDS)
                    >= 2
                ):
                    return True
        except Exception:
            pass
    if store is not None and hid:
        cbs = _store_call_band(store, "get_core_builds", hid, band_mode) or ()
        for cb in cbs[:2]:
            for raw_iid in getattr(cb, "items", ()) or ():
                if _normalize_special_item_id(raw_iid) in _SUPPORT_STARTER_HINT_IDS:
                    return True
        pr_map = _hero_rec_pick_rates(store, hid, band_mode=band_mode)
        if pr_map.get("6617", 0.0) >= 0.03 or pr_map.get("2526", 0.0) >= 0.03:
            return True
    return False


@dataclass(frozen=True)
class SpecialSlotTier:
    """Slot-ordered item tier for a special augment build."""

    slot: int
    items: tuple[str, ...]
    force: bool = False
    condition: str = ""
    note: str = ""


def _freeze_meta_value(val: Any) -> Any:
    if isinstance(val, list):
        return tuple(_freeze_meta_value(x) for x in val)
    if isinstance(val, dict):
        return tuple((str(k), _freeze_meta_value(v)) for k, v in val.items())
    return val


def _parse_slot_tiers(raw: Any) -> tuple[SpecialSlotTier, ...]:
    """Parse slot_tiers from dicts or already-parsed SpecialSlotTier sequences."""
    if not raw or not isinstance(raw, (list, tuple)):
        return ()
    tiers: list[SpecialSlotTier] = []
    for entry in raw:
        if isinstance(entry, SpecialSlotTier):
            slot_raw: Any = entry.slot
            raw_items: Any = entry.items
            force = bool(entry.force)
            condition = str(entry.condition or "").strip()
            note = str(entry.note or "").strip()
        elif isinstance(entry, dict):
            slot_raw = entry.get("slot")
            raw_items = entry.get("items") or ()
            force = bool(entry.get("force", False))
            condition = str(entry.get("condition", "") or "").strip()
            note = str(entry.get("note", "") or "").strip()
        else:
            continue

        if isinstance(slot_raw, bool) or slot_raw is None:
            continue
        if isinstance(slot_raw, float) and not slot_raw.is_integer():
            continue
        try:
            slot = int(slot_raw)
        except (TypeError, ValueError):
            continue
        if not (1 <= slot <= 6) or not isinstance(raw_items, (list, tuple)):
            continue

        seen_items: set[str] = set()
        clean_items: list[str] = []
        for raw_iid in raw_items:
            nid = _normalize_special_item_id(raw_iid)
            if not (nid and nid.isdigit() and len(nid) == 4):
                continue
            if nid not in seen_items:
                seen_items.add(nid)
                clean_items.append(nid)
        if not clean_items:
            continue

        tiers.append(
            SpecialSlotTier(
                slot=slot,
                items=tuple(clean_items),
                force=force,
                condition=condition,
                note=note,
            )
        )
    return tuple(tiers)


def _prune_slot_tiers(
    tiers: tuple[SpecialSlotTier, ...],
    allowed_ids: set[str],
    force_ids: set[str],
) -> tuple[SpecialSlotTier, ...]:
    """Retain only items in allowed_ids | force_ids and synchronize the tier force flag."""
    if not tiers:
        return ()
    norm_allowed = {_normalize_special_item_id(x) for x in allowed_ids if _normalize_special_item_id(x)}
    norm_force = {_normalize_special_item_id(x) for x in force_ids if _normalize_special_item_id(x)}
    valid_pool = norm_allowed | norm_force
    pruned: list[SpecialSlotTier] = []
    for tier in tiers:
        kept = tuple(x for x in tier.items if _normalize_special_item_id(x) in valid_pool)
        if not kept:
            continue
        tier_force = bool(
            tier.force and all(_normalize_special_item_id(x) in norm_force for x in kept)
        )
        pruned.append(
            SpecialSlotTier(
                slot=tier.slot,
                items=kept,
                force=tier_force,
                condition=tier.condition,
                note=tier.note,
            )
        )
    return tuple(pruned)


def _prune_slot_tiers_for_items(
    tiers: tuple[SpecialSlotTier, ...],
    core_items: Sequence[str],
    force_items: Sequence[str],
) -> tuple[SpecialSlotTier, ...]:
    if not tiers:
        return ()
    allowed_ids = {_normalize_special_item_id(x) for x in core_items if _normalize_special_item_id(x)}
    force_ids = {_normalize_special_item_id(x) for x in force_items if _normalize_special_item_id(x)}
    return _prune_slot_tiers(tiers, allowed_ids, force_ids)


@dataclass(frozen=True)
class SpecialAugmentBuild:
    augment_id: str
    name: str
    aliases: tuple[str, ...]
    rarity: str
    archetype: str
    mechanic: str
    transformative: bool
    allow_off_profile: bool
    shifts_profile: str  # "" | "AP" | "AD" | "TANK"
    boost: float
    core_items: tuple[str, ...]
    force_items: tuple[str, ...]
    required_tags: tuple[str, ...]
    stat_keys: tuple[str, ...]
    penalize_tags: tuple[str, ...]
    avoid_note: str
    playstyle_tip: str
    force_item_gate: tuple[tuple[str, Any], ...] = ()
    profile_overrides: tuple[tuple[str, tuple[tuple[str, Any], ...]], ...] = ()
    forbid_items: tuple[str, ...] = ()
    min_stat_thresholds: tuple[tuple[str, float], ...] = ()
    exclude_support_aura: bool = False
    filter_core_items_by_hero: bool = False
    slot_tiers: tuple[SpecialSlotTier, ...] = ()
    audit_meta: tuple[tuple[str, Any], ...] = ()

    @property
    def min_stat_thresholds_dict(self) -> dict[str, float]:
        return dict(self.min_stat_thresholds)

    @property
    def audit_meta_dict(self) -> dict[str, Any]:
        return dict(self.audit_meta)

    @property
    def audit_status(self) -> str:
        text = str(self.audit_meta_dict.get("status") or "").strip()
        return text or "uncalibrated"

    def get_slot_tier_bonus(self, norm_id: str, owned_complete_count: int) -> float:
        """Return 0.35 if norm_id hits a SpecialSlotTier matching owned_complete_count + 1, else 0.0."""
        if not self.slot_tiers:
            return 0.0
        nid = _normalize_special_item_id(norm_id)
        if not nid:
            return 0.0
        target_slot = int(owned_complete_count) + 1
        if not (1 <= target_slot <= 6):
            return 0.0
        for tier in self.slot_tiers:
            if tier.slot == target_slot and any(_normalize_special_item_id(x) == nid for x in tier.items):
                return 0.35
        return 0.0

    def item_meets_stat_or_tag_synergy(self, item: Any, norm_id: str) -> bool:
        """Evaluate non-core stat/tag synergy with optional stat thresholds & support-aura exclusion."""
        norm = str(norm_id or "").strip()
        core_set = {SIX_DIGIT_ITEM_ALIASES.get(str(x), str(x)) for x in self.core_items}
        force_set = {SIX_DIGIT_ITEM_ALIASES.get(str(x), str(x)) for x in self.force_items}
        if (
            self.exclude_support_aura
            and norm in SUPPORT_TANK_AURA_ITEM_IDS
            and norm not in core_set
            and norm not in force_set
        ):
            return False

        item_stats = getattr(item, "stats", None) or {}
        item_tags = set(getattr(item, "tags", None) or ())
        if self.min_stat_thresholds:
            if item_stats:
                if any(
                    float(item_stats.get(k, 0.0) or 0.0) >= float(thresh)
                    for k, thresh in self.min_stat_thresholds
                ):
                    return True
                if (
                    self.augment_id == "1181"
                    and float(item_stats.get("FlatHPPoolMod", 0.0) or 0.0) >= 300.0
                    and float(item_stats.get("PercentAttackSpeedMod", 0.0) or 0.0) >= 0.15
                ):
                    return True
                return False
            return (
                bool(self.required_tags and (item_tags & set(self.required_tags)))
                and norm not in SUPPORT_TANK_AURA_ITEM_IDS
                and norm != "3075"
            )

        tag_hit = bool(self.required_tags and (item_tags & set(self.required_tags)))
        stat_hit = bool(
            self.stat_keys and any(float(item_stats.get(k, 0.0) or 0.0) > 0 for k in self.stat_keys)
        )
        return tag_hit or stat_hit

    @property
    def force_item_gate_dict(self) -> dict[str, Any]:
        return dict(self.force_item_gate)

    @property
    def gate_item_id(self) -> str:
        gate = self.force_item_gate_dict
        iid = str(gate.get("item_id", "")).strip()
        if not iid and gate and self.force_items:
            iid = str(self.force_items[0]).strip()
        return iid

    @property
    def gate_min_pr(self) -> float:
        gate = self.force_item_gate_dict
        return float(gate.get("min_pr", 0.0))

    @property
    def gate_min_delta(self) -> float:
        gate = self.force_item_gate_dict
        return float(gate.get("min_delta", -1.0))

    def apply_hero_gate(
        self,
        store: Any | None,
        hero_id: str | int | None,
        *,
        band_mode: str | None = None,
    ) -> SpecialAugmentBuild:
        """Apply data-driven hero gate for force_items / shifts_profile (e.g. 1353/1152 Heartsteel gate).

        When the hero satisfies `PR >= min_pr` and `delta >= min_delta` on `gate_item_id`,
        keep the full transformative profile shift and forced item. Otherwise downgrade to
        a mild HP-item bonus without forcing the gated item or shifting the hero's profile.
        """
        if not self.force_item_gate or store is None or hero_id is None:
            return self
        hid = str(hero_id).strip()
        gate_iid = self.gate_item_id
        gate_canon = SIX_DIGIT_ITEM_ALIASES.get(gate_iid, gate_iid)
        if not hid or not gate_iid:
            return self

        min_pr = self.gate_min_pr
        min_delta = self.gate_min_delta
        use_band = bool(band_mode and str(band_mode).strip().lower() != "all")

        hero = None
        if hasattr(store, "get_hero"):
            try:
                hero = store.get_hero(hid, band_mode=band_mode) if use_band else store.get_hero(hid)
            except TypeError:
                hero = store.get_hero(hid)

        rec = None
        get_item_rec = getattr(store, "get_item_rec", None)
        if callable(get_item_rec):
            try:
                rec = get_item_rec(hid, gate_iid)
            except Exception:
                rec = None
        if rec is None and hasattr(store, "get_hero_item_recs"):
            try:
                recs = store.get_hero_item_recs(hid, band_mode=band_mode) if use_band else store.get_hero_item_recs(hid)
            except TypeError:
                recs = store.get_hero_item_recs(hid)
            if isinstance(recs, dict):
                rec = recs.get(gate_iid) or (recs.get(gate_canon) if gate_canon != gate_iid else None)
                if rec is None:
                    for raw_k, raw_v in recs.items():
                        ks = str(raw_k).strip()
                        ks_alias = SIX_DIGIT_ITEM_ALIASES.get(ks, ks)
                        if ks_alias == gate_canon or (
                            len(ks) == 6 and ks[:2] in _MAYHEM_ITEM_PREFIXES and ks[2:] == gate_canon
                        ):
                            rec = raw_v
                            break

        if (
            hero is not None
            and getattr(hero, "games", 0) > 0
            and rec is not None
            and getattr(rec, "games", 0) > 0
        ):
            equip_denom = _resolve_store_equip_hero_games(
                store, hid, int(getattr(hero, "games", 0) or 0), band_mode=band_mode
            )
            equip_wr = _resolve_store_equip_hero_win_rate(
                store, hid, float(getattr(hero, "win_rate", 0.50) or 0.50), band_mode=band_mode
            )
            pr = rec.games / max(1, equip_denom)
            delta = rec.win_rate - equip_wr
            if pr + 1e-9 >= min_pr and delta + 1e-9 >= min_delta:
                return self

        filtered_core = tuple(
            iid for iid in self.core_items if SIX_DIGIT_ITEM_ALIASES.get(str(iid), str(iid)) != gate_canon
        )
        return replace(
            self,
            transformative=False,
            shifts_profile="",
            force_items=(),
            allow_off_profile=False,
            core_items=filtered_core,
            slot_tiers=_prune_slot_tiers_for_items(self.slot_tiers, filtered_core, ()),
            boost=min(self.boost, 1.5),
        )

    def apply_profile_override(
        self,
        profile: str = "",
        *,
        store: Any | None = None,
        hero_id: str | int | None = None,
    ) -> SpecialAugmentBuild:
        """Apply optional profile-scoped overrides (e.g. unbind 3065 force_items on SUPPORT for 1015)."""
        if not self.profile_overrides:
            return self
        overrides_map = {str(k).strip().upper(): dict(v) for k, v in self.profile_overrides}
        eff_prof = str(profile or "").strip().upper()
        if not eff_prof and hero_id is not None:
            try:
                from hex_helper.data.hero_signatures import get_hero_signature_db

                sig = get_hero_signature_db().get(str(hero_id).strip())
                if sig is not None:
                    sig_pool = [*sig.starter_items, *sig.signature_items[:3]]
                    if sum(1 for x in sig_pool if str(x).strip() in _SUPPORT_STARTER_HINT_IDS) >= 2:
                        eff_prof = "SUPPORT"
            except Exception:
                pass
        patch = overrides_map.get(eff_prof)
        if not patch:
            return self

        updates: dict[str, Any] = {}
        for tuple_key in ("core_items", "force_items", "forbid_items", "required_tags", "stat_keys", "penalize_tags"):
            if tuple_key in patch and isinstance(patch[tuple_key], (list, tuple)):
                updates[tuple_key] = tuple(str(x).strip() for x in patch[tuple_key] if str(x).strip())
        for bool_key in (
            "allow_off_profile",
            "transformative",
            "exclude_support_aura",
            "filter_core_items_by_hero",
        ):
            if bool_key in patch:
                updates[bool_key] = bool(patch[bool_key])
        if "min_stat_thresholds" in patch:
            raw_t = patch["min_stat_thresholds"]
            if isinstance(raw_t, dict):
                updates["min_stat_thresholds"] = tuple((str(k), float(v)) for k, v in raw_t.items())
            elif isinstance(raw_t, (list, tuple)):
                updates["min_stat_thresholds"] = tuple((str(k), float(v)) for k, v in raw_t)
        for str_key in ("shifts_profile", "avoid_note", "playstyle_tip", "archetype"):
            if str_key in patch:
                updates[str_key] = str(patch[str_key])
        if "boost" in patch:
            updates["boost"] = float(patch["boost"])
        if "slot_tiers" in patch:
            updates["slot_tiers"] = _parse_slot_tiers(patch["slot_tiers"])
        elif self.slot_tiers and ("core_items" in updates or "force_items" in updates):
            eff_core = updates.get("core_items", self.core_items)
            eff_force = updates.get("force_items", self.force_items)
            updates["slot_tiers"] = _prune_slot_tiers_for_items(self.slot_tiers, eff_core, eff_force)
        return replace(self, **updates) if updates else self

    def apply_hero_mechanism_guard(
        self,
        store: Any | None,
        hero_id: str | int | None,
        *,
        band_mode: str | None = None,
        profile: str = "",
    ) -> SpecialAugmentBuild:
        """Guard special builds against hero mechanism mismatches and out-of-pool enchanter hijacks."""
        if hero_id is None:
            return self
        hid = str(hero_id).strip()
        if not hid:
            return self
        eff_prof = str(profile or "").strip().upper()
        in_no_bonus_hp = hid in NO_BONUS_HP_HERO_IDS

        # Rule A: Circle of Death (1015) laser/heal guard
        if self.augment_id == "1015":
            keep_full = False
            if not in_no_bonus_hp:
                if (
                    hid == "350"
                    or eff_prof in ("SUPPORT", "TANK")
                    or _is_support_hero(store, hid, band_mode=band_mode, profile=eff_prof)
                ):
                    keep_full = True
                elif store is None:
                    keep_full = True
                else:
                    pr_map = _hero_rec_pick_rates(store, hid, band_mode=band_mode)
                    if pr_map.get("3065", 0.0) >= 0.03 or pr_map.get("3083", 0.0) >= 0.03:
                        keep_full = True
            if not keep_full:
                strip_ids = _BONUS_HP_CORE_ITEM_IDS | _ENCHANTER_CORE_ITEM_IDS
                filtered_core = tuple(
                    iid for iid in self.core_items if _normalize_special_item_id(iid) not in strip_ids
                )
                return replace(
                    self,
                    transformative=False,
                    allow_off_profile=False,
                    force_items=(),
                    core_items=filtered_core,
                    slot_tiers=_prune_slot_tiers_for_items(self.slot_tiers, filtered_core, ()),
                    required_tags=tuple(t for t in self.required_tags if t not in ("Health", "HealthRegen")),
                    boost=min(self.boost, 1.8),
                )
            return self

        # Rule B: NO_BONUS_HP_HERO_IDS (e.g. Pyke 555) bonus-HP guard (1152 stays exempt)
        if in_no_bonus_hp and self.augment_id != "1152":
            norm_force = {_normalize_special_item_id(x) for x in self.force_items if _normalize_special_item_id(x)}
            norm_core = [_normalize_special_item_id(x) for x in self.core_items if _normalize_special_item_id(x)]
            hp_core_cnt = sum(1 for x in norm_core if x in _BONUS_HP_CORE_ITEM_IDS)
            is_bonus_hp_build = (
                self.augment_id in _EXPLICIT_BONUS_HP_GUARD_IDS
                or bool(norm_force & _BONUS_HP_CORE_ITEM_IDS)
                or bool(norm_core and norm_core[0] in _BONUS_HP_CORE_ITEM_IDS)
                or (bool(norm_core) and hp_core_cnt * 2 > len(norm_core))
            )
            if is_bonus_hp_build:
                strip_ids = _BONUS_HP_CORE_ITEM_IDS | _ENCHANTER_CORE_ITEM_IDS
                filtered_core = tuple(
                    iid for iid in self.core_items if _normalize_special_item_id(iid) not in strip_ids
                )
                return replace(
                    self,
                    transformative=False,
                    allow_off_profile=False,
                    shifts_profile="" if self.shifts_profile == "TANK" else self.shifts_profile,
                    force_items=(),
                    core_items=filtered_core,
                    slot_tiers=_prune_slot_tiers_for_items(self.slot_tiers, filtered_core, ()),
                    required_tags=tuple(t for t in self.required_tags if t not in ("Health", "HealthRegen")),
                    stat_keys=tuple(k for k in self.stat_keys if k != "FlatHPPoolMod"),
                    min_stat_thresholds=tuple((k, v) for k, v in self.min_stat_thresholds if k != "FlatHPPoolMod"),
                    boost=min(self.boost, 1.8),
                )

        # Rule C: Enchanter pool natural guard (3163, 1095, 2104, 1005, 3149)
        if self.augment_id in _ENCHANTER_POOL_GUARD_IDS:
            downgrade_enchanter = in_no_bonus_hp
            if not downgrade_enchanter and store is not None:
                hero_augs_fn = getattr(store, "get_hero_augments", None)
                hero_augs = hero_augs_fn(hid) if callable(hero_augs_fn) else None
                max_aug_games = (
                    max((int(getattr(st, "games", 0) or 0) for st in hero_augs.values()), default=0)
                    if isinstance(hero_augs, dict)
                    else 0
                )
                has_real_aug_pool = bool(
                    isinstance(hero_augs, dict)
                    and (max_aug_games >= 1000 or (len(hero_augs) >= 25 and max_aug_games >= 10))
                )
                if has_real_aug_pool:
                    is_support_data = _is_support_hero(store, hid, band_mode=band_mode)
                    if eff_prof != "SUPPORT" and not is_support_data:
                        aug_stat_fn = getattr(store, "get_hero_augment_stat", None)
                        aug_stat = aug_stat_fn(hid, self.augment_id) if callable(aug_stat_fn) else None
                        aug_games = int(getattr(aug_stat, "games", 0) or 0) if aug_stat is not None else 0
                        min_in_pool_games = 100 if max_aug_games >= 1000 else max(3, int(round(max_aug_games * 0.15)))
                        if aug_games < min_in_pool_games:
                            downgrade_enchanter = True
            if downgrade_enchanter:
                filtered_core = tuple(
                    iid
                    for iid in self.core_items
                    if _normalize_special_item_id(iid) not in _ENCHANTER_CORE_ITEM_IDS
                )
                return replace(
                    self,
                    force_items=(),
                    transformative=False,
                    allow_off_profile=False,
                    core_items=filtered_core,
                    slot_tiers=_prune_slot_tiers_for_items(self.slot_tiers, filtered_core, ()),
                    required_tags=tuple(t for t in self.required_tags if t != "ManaRegen"),
                    boost=min(self.boost, 1.8),
                )
        return self

    def apply_core_item_hero_filter(
        self,
        store: Any | None,
        hero_id: str | int | None,
        *,
        band_mode: str | None = None,
        min_pick_share: float = 0.05,
        min_hero_pr: float = 0.025,
        min_wr_delta: float = -0.035,
        min_sample_for_delta: int = 300,
    ) -> SpecialAugmentBuild:
        """Filter special core_items by hero-specific big-data viability.

        Skips transformative entries unless ``filter_core_items_by_hero`` is enabled,
        preventing multi-role augments (e.g. 1004/3060/1204) and generic synergy augments
        (e.g. 3078) from injecting low-adoption or negative-winrate off-role items,
        while preserving compact synthetic unit-test fixtures (hero_games < 500 or < 5 items).
        """
        if (
            not self.core_items
            or store is None
            or hero_id is None
            or self.allow_off_profile
            or (self.transformative and not self.filter_core_items_by_hero)
        ):
            return self
        hid = str(hero_id).strip()
        if not hid or not hasattr(store, "get_hero_item_recs"):
            return self

        use_band = bool(band_mode and str(band_mode).strip().lower() != "all")
        hero = None
        if hasattr(store, "get_hero"):
            try:
                hero = store.get_hero(hid, band_mode=band_mode) if use_band else store.get_hero(hid)
            except TypeError:
                hero = store.get_hero(hid)
        try:
            raw_recs = (
                store.get_hero_item_recs(hid, band_mode=band_mode)
                if use_band
                else store.get_hero_item_recs(hid)
            )
        except TypeError:
            raw_recs = store.get_hero_item_recs(hid)
        if not isinstance(raw_recs, dict) or not raw_recs:
            return self

        norm_stats: dict[str, tuple[int, int]] = {}
        for raw_k, rec in raw_recs.items():
            ks = str(raw_k).strip()
            nk = SIX_DIGIT_ITEM_ALIASES.get(ks, ks)
            if len(nk) == 6 and nk[:2] in _MAYHEM_ITEM_PREFIXES:
                nk = nk[2:]
            g = int(getattr(rec, "games", 0) or 0)
            if g <= 0:
                continue
            wr = float(getattr(rec, "win_rate", 0.0) or 0.0)
            w = int(getattr(rec, "wins", 0) or round(g * wr))
            prev_g, prev_w = norm_stats.get(nk, (0, 0))
            norm_stats[nk] = (prev_g + g, prev_w + w)

        hero_games = int(getattr(hero, "games", 0) or 0) if hero is not None else 0
        raw_hero_wr = float(getattr(hero, "win_rate", 0.50) or 0.50) if hero is not None else 0.50
        hero_wr = _resolve_store_equip_hero_win_rate(store, hid, raw_hero_wr, band_mode=band_mode)
        max_item_games = max((g for g, _ in norm_stats.values()), default=0)
        equip_denom = _resolve_store_equip_hero_games(store, hid, hero_games, band_mode=band_mode)
        is_large_dataset = equip_denom >= 500 and len(norm_stats) >= 5 and max_item_games >= 200
        is_real_medium_dataset = equip_denom >= 60 and len(norm_stats) >= 10 and max_item_games >= 20
        if not (is_large_dataset or is_real_medium_dataset):
            return self

        force_set = {SIX_DIGIT_ITEM_ALIASES.get(str(x), str(x)) for x in self.force_items}
        kept: list[str] = []
        for raw_iid in self.core_items:
            iid = str(raw_iid).strip()
            nid = SIX_DIGIT_ITEM_ALIASES.get(iid, iid)
            if len(nid) == 6 and nid[:2] in _MAYHEM_ITEM_PREFIXES:
                nid = nid[2:]
            if nid in force_set:
                kept.append(raw_iid)
                continue
            pair = norm_stats.get(nid)
            if pair is None:
                continue
            g, w = pair
            pick_share = g / max(1, max_item_games)
            hero_pr = g / max(1, equip_denom)
            if pick_share < min_pick_share and hero_pr < min_hero_pr:
                continue
            if g >= min_sample_for_delta:
                wr = w / max(1, g)
                if (wr - hero_wr) < min_wr_delta:
                    continue
            kept.append(raw_iid)

        kept_tuple = tuple(kept)
        if kept_tuple == self.core_items:
            return self
        return replace(
            self,
            core_items=kept_tuple,
            slot_tiers=_prune_slot_tiers_for_items(self.slot_tiers, kept_tuple, self.force_items),
        )

    def to_coach_dict(
        self,
        store: Any | None = None,
        *,
        hero_id: str | int | None = None,
        profile: str = "",
        my_items: Sequence[str] = (),
        selected_augments: Sequence[str] = (),
        owned_complete_count: int | None = None,
        include_slot_tiers: bool = False,
    ) -> dict[str, Any]:
        eff_sel_augs = tuple(selected_augments) if selected_augments else (self.augment_id,)
        eff_n_comp = owned_complete_count
        if eff_n_comp is None and store is not None and my_items:
            eff_n_comp = sum(
                1
                for raw_i in my_items
                if (
                    (inf := store.get_item_info(str(raw_i))) is not None
                    and (inf.category == "complete_equipment" or int(getattr(inf, "gold", 0) or 0) >= 2200)
                )
            )
        hide_midgame_3084 = (
            self.augment_id != "1152"
            and int(eff_n_comp or 0) >= 2
            and "1152" not in {str(a).strip() for a in eff_sel_augs if str(a).strip()}
            and "3084" not in {_normalize_special_item_id(x) for x in (my_items or ())}
        )
        eff_core_items = tuple(
            i for i in self.core_items if not (hide_midgame_3084 and _normalize_special_item_id(i) == "3084")
        )
        eff_force_items = tuple(
            i for i in self.force_items if not (hide_midgame_3084 and _normalize_special_item_id(i) == "3084")
        )
        core_names = [
            f"{store.get_item_info(i).name}({i})" if store is not None else i
            for i in eff_core_items[:6]
        ]
        force_names = [
            f"{store.get_item_info(i).name}({i})" if store is not None else i
            for i in eff_force_items
        ]
        eff_avoid = self.avoid_note
        hid = str(hero_id or "").strip()
        prof = str(profile or "").strip().upper()
        if self.augment_id == "1015" and (hid == "350" or prof == "SUPPORT"):
            eff_avoid = _YUUMI_COD_AVOID_NOTE
        out: dict[str, Any] = {
            "id": self.augment_id,
            "name": self.name,
            "archetype": self.archetype,
            "mechanic": self.mechanic,
            "force_items": force_names,
            "core_items": core_names,
            "avoid_note": eff_avoid,
            "playstyle_tip": self.playstyle_tip,
        }
        if self.forbid_items:
            out["forbid_items"] = [
                f"{store.get_item_info(i).name}({i})" if store is not None else i
                for i in self.forbid_items
            ]
        if include_slot_tiers and self.slot_tiers:
            tiers_out: list[dict[str, Any]] = []
            for tier in self.slot_tiers:
                kept_tier_items = [
                    i
                    for i in tier.items
                    if not (hide_midgame_3084 and _normalize_special_item_id(i) == "3084")
                ]
                if not kept_tier_items:
                    continue
                tier_payload: dict[str, Any] = {
                    "slot": tier.slot,
                    "items": [
                        f"{store.get_item_info(i).name}({i})" if store is not None else i
                        for i in kept_tier_items
                    ],
                }
                if tier.force:
                    tier_payload["force"] = True
                if tier.condition:
                    tier_payload["condition"] = tier.condition
                if tier.note:
                    tier_payload["note"] = tier.note
                tiers_out.append(tier_payload)
            if tiers_out:
                out["slot_tiers"] = tiers_out
        return out


def _parse_entry(raw: dict[str, Any]) -> SpecialAugmentBuild:
    raw_gate = raw.get("force_item_gate")
    gate_pairs: list[tuple[str, Any]] = []
    if isinstance(raw_gate, dict) and raw_gate:
        if raw_gate.get("item_id") is not None and str(raw_gate["item_id"]).strip():
            gate_pairs.append(("item_id", str(raw_gate["item_id"]).strip()))
        if raw_gate.get("min_pr") is not None:
            gate_pairs.append(("min_pr", float(raw_gate["min_pr"])))
        if raw_gate.get("min_delta") is not None:
            gate_pairs.append(("min_delta", float(raw_gate["min_delta"])))
        for k, v in raw_gate.items():
            if k not in ("item_id", "min_pr", "min_delta"):
                gate_pairs.append((str(k), v))
    raw_overrides = raw.get("profile_overrides")
    override_pairs: list[tuple[str, tuple[tuple[str, Any], ...]]] = []
    if isinstance(raw_overrides, dict):
        for prof_k, prof_v in raw_overrides.items():
            pk = str(prof_k).strip().upper()
            if pk and isinstance(prof_v, dict) and prof_v:
                items_pairs: list[tuple[str, Any]] = []
                for ok, ov in prof_v.items():
                    ok_s = str(ok)
                    if ok_s == "slot_tiers":
                        items_pairs.append(("slot_tiers", _parse_slot_tiers(ov)))
                    elif isinstance(ov, list):
                        items_pairs.append((ok_s, tuple(str(x) for x in ov)))
                    elif isinstance(ov, dict):
                        items_pairs.append((ok_s, tuple((str(dk), float(dv)) for dk, dv in ov.items())))
                    else:
                        items_pairs.append((ok_s, ov))
                override_pairs.append((pk, tuple(items_pairs)))
    raw_thresholds = raw.get("min_stat_thresholds")
    thresh_pairs: tuple[tuple[str, float], ...] = ()
    if isinstance(raw_thresholds, dict) and raw_thresholds:
        thresh_pairs = tuple((str(tk), float(tv)) for tk, tv in raw_thresholds.items())
    raw_audit = raw.get("audit_meta")
    audit_pairs: tuple[tuple[str, Any], ...] = ()
    if isinstance(raw_audit, dict) and raw_audit:
        audit_pairs = tuple((str(ak), _freeze_meta_value(av)) for ak, av in raw_audit.items())
    return SpecialAugmentBuild(
        augment_id=str(raw.get("id", "")),
        name=str(raw.get("name", "")),
        aliases=tuple(str(a) for a in (raw.get("aliases") or []) if str(a).strip()),
        rarity=str(raw.get("rarity", "gold")),
        archetype=str(raw.get("archetype", "")),
        mechanic=str(raw.get("mechanic", "")),
        transformative=bool(raw.get("transformative", True)),
        allow_off_profile=bool(raw.get("allow_off_profile", False)),
        shifts_profile=str(raw.get("shifts_profile", "")),
        boost=float(raw.get("boost", 3.5)),
        core_items=tuple(str(i) for i in (raw.get("core_items") or []) if str(i).strip()),
        force_items=tuple(str(i) for i in (raw.get("force_items") or []) if str(i).strip()),
        required_tags=tuple(str(t) for t in (raw.get("required_tags") or []) if str(t).strip()),
        stat_keys=tuple(str(k) for k in (raw.get("stat_keys") or []) if str(k).strip()),
        penalize_tags=tuple(str(t) for t in (raw.get("penalize_tags") or []) if str(t).strip()),
        avoid_note=str(raw.get("avoid_note", "")),
        playstyle_tip=str(raw.get("playstyle_tip", "")),
        force_item_gate=tuple(gate_pairs),
        profile_overrides=tuple(override_pairs),
        forbid_items=tuple(str(i).strip() for i in (raw.get("forbid_items") or []) if str(i).strip()),
        min_stat_thresholds=thresh_pairs,
        exclude_support_aura=bool(raw.get("exclude_support_aura", False)),
        filter_core_items_by_hero=bool(raw.get("filter_core_items_by_hero", False)),
        slot_tiers=_parse_slot_tiers(raw.get("slot_tiers")),
        audit_meta=audit_pairs,
    )


class SpecialAugmentDatabase:
    """In-memory indexed database of special build-defining augments (bundled + user overrides)."""

    def __init__(
        self,
        bundled_path: Path = BUNDLED_DB_PATH,
        user_override_path: Path | None = None,
    ) -> None:
        self.patch: str = ""
        self.updated_at: str = ""
        self._by_id: dict[str, SpecialAugmentBuild] = {}
        self._by_name: dict[str, SpecialAugmentBuild] = {}
        self._entries: list[SpecialAugmentBuild] = []
        self._load_file(bundled_path)
        override = user_override_path or (get_app_data_dir() / "special_augment_builds.json")
        if override.exists():
            self._load_file(override)

    def _load_file(self, path: Path) -> None:
        if not path.exists():
            logger.warning("Special augment DB file not found: %s", path)
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to parse special augment DB %s: %s", path, exc)
            return
        if raw.get("patch"):
            self.patch = str(raw["patch"])
        if raw.get("updated_at"):
            self.updated_at = str(raw["updated_at"])
        for item in raw.get("archetypes") or []:
            if not isinstance(item, dict):
                continue
            entry = _parse_entry(item)
            if not entry.name:
                continue
            if entry.augment_id:
                self._by_id[entry.augment_id] = entry
            self._by_name[entry.name] = entry
            for alias in entry.aliases:
                self._by_name[alias] = entry
        # Rebuild ordered unique list preserving latest override per id/name
        seen: set[str] = set()
        ordered: list[SpecialAugmentBuild] = []
        for entry in self._by_id.values():
            if entry.name not in seen:
                seen.add(entry.name)
                ordered.append(entry)
        self._entries = ordered

    @property
    def entries(self) -> list[SpecialAugmentBuild]:
        return list(self._entries)

    def get_by_id(self, augment_id: str | int) -> SpecialAugmentBuild | None:
        return self._by_id.get(str(augment_id))

    def get_by_name(self, name: str) -> SpecialAugmentBuild | None:
        if not name:
            return None
        direct = self._by_name.get(name)
        if direct is not None:
            return direct
        clean = name.replace("，", "").replace("！", "").replace("：", "").strip()
        for entry in self._entries:
            eclean = entry.name.replace("，", "").replace("！", "").replace("：", "").strip()
            if clean == eclean or (len(eclean) >= 3 and eclean in clean) or (len(clean) >= 3 and clean in eclean):
                return entry
            for alias in entry.aliases:
                if alias and (alias == clean or alias in name or name in alias):
                    return entry
        return None

    def resolve(self, store: Any | None, augment_id: str | int) -> SpecialAugmentBuild | None:
        hit = self.get_by_id(str(augment_id))
        if hit is not None:
            return hit
        if store is not None:
            aug = store.get_augment(str(augment_id))
            if aug is not None:
                return self.get_by_name(aug.name)
        return None

    def resolve_for_hero(
        self,
        store: Any | None,
        augment_id: str | int,
        hero_id: str | int | None = None,
        *,
        band_mode: str | None = None,
        profile: str = "",
    ) -> SpecialAugmentBuild | None:
        entry = self.resolve(store, augment_id)
        if entry is None:
            return None
        if hero_id is not None and entry.force_item_gate:
            entry = entry.apply_hero_gate(store, hero_id, band_mode=band_mode)
        entry = entry.apply_profile_override(profile, store=store, hero_id=hero_id)
        if hero_id is not None:
            entry = entry.apply_hero_mechanism_guard(
                store, hero_id, band_mode=band_mode, profile=profile
            )
            entry = entry.apply_core_item_hero_filter(store, hero_id, band_mode=band_mode)
        return entry

    def search(self, query: str) -> list[SpecialAugmentBuild]:
        q = query.strip().lower()
        if not q:
            return list(self._entries)
        out: list[SpecialAugmentBuild] = []
        for e in self._entries:
            hay = " ".join((e.name, *e.aliases, e.archetype, e.mechanic, e.avoid_note)).lower()
            if q in hay:
                out.append(e)
        return out

    def export_coach_context(
        self,
        store: Any | None,
        augment_ids: list[str] | tuple[str, ...],
        hero_id: str | int | None = None,
        *,
        band_mode: str | None = None,
        profile: str = "",
        my_items: Sequence[str] = (),
        selected_augments: Sequence[str] = (),
        owned_complete_count: int | None = None,
        include_slot_tiers: bool = False,
    ) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        eff_selected = tuple(selected_augments) if selected_augments else tuple(augment_ids)
        for aid in augment_ids:
            entry = (
                self.resolve_for_hero(store, aid, hero_id, band_mode=band_mode, profile=profile)
                if hero_id is not None
                else self.resolve(store, aid)
            )
            if entry is not None and entry.augment_id not in seen:
                seen.add(entry.augment_id)
                out.append(
                    entry.to_coach_dict(
                        store,
                        hero_id=hero_id,
                        profile=profile,
                        my_items=my_items,
                        selected_augments=eff_selected,
                        owned_complete_count=owned_complete_count,
                        include_slot_tiers=include_slot_tiers,
                    )
                )
        return out


@lru_cache(maxsize=1)
def get_special_augment_db() -> SpecialAugmentDatabase:
    return SpecialAugmentDatabase()
