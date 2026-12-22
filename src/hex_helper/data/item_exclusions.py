"""ARAM item shop mutual-exclusion database & quest/component exemption evaluator."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

from hex_helper.config import get_app_data_dir
from hex_helper.data.store import SIX_DIGIT_ITEM_ALIASES, _MAYHEM_ITEM_PREFIXES

logger = logging.getLogger(__name__)

BUNDLED_ITEM_EXCLUSIONS_PATH = (
    Path(__file__).resolve().parents[1] / "assets" / "item_exclusion_groups.json"
)

# Evolved / merged Mayhem quest items whose 6-digit IDs MUST NOT lose their `22` prefix.
_PRESERVED_6DIGIT_IDS: frozenset[str] = frozenset({"226668", "223069", "228002"})

_FALLBACK_EXCLUSION_DATA: dict[str, Any] = {
    "schema_version": 1,
    "patch": "16.24.1",
    "groups": [
        {"group_id": "last_whisper", "label_cn": "穿甲系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3033", "3035", "3036", "3071", "3302", "6694"]},
        {"group_id": "void_pen", "label_cn": "法穿系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3135", "3137", "3302", "4630", "8010"]},
        {"group_id": "cleave", "label_cn": "九头蛇系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3074", "3077", "3748", "6631", "6698", "226668"]},
        {"group_id": "lifeline", "label_cn": "救主灵刃系", "max_ownable": 1, "enforce_in_plan": True, "items": ["2525", "3003", "3040", "3053", "3155", "3156", "6673"]},
        {"group_id": "immolate", "label_cn": "献祭系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3068", "6660", "6664", "223069"]},
        {"group_id": "spellblade", "label_cn": "耀光咒刃系", "max_ownable": 1, "enforce_in_plan": True, "items": ["2510", "3057", "3078", "3100", "3508", "6662"]},
        {"group_id": "annul", "label_cn": "法术护盾系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3102", "3814", "4632"]},
        {"group_id": "tear_unstacked", "label_cn": "未叠满女神泪", "max_ownable": 1, "enforce_in_plan": True, "items": ["2526", "3003", "3004", "3070", "3119"]},
        {"group_id": "tear_pair_archangel", "label_cn": "大天使/炽天使", "max_ownable": 1, "enforce_in_plan": True, "items": ["3003", "3040"]},
        {"group_id": "tear_pair_manamune", "label_cn": "魔宗/魔切", "max_ownable": 1, "enforce_in_plan": True, "items": ["3004", "3042"]},
        {"group_id": "tear_pair_fimbul", "label_cn": "凛冬/末日寒冬", "max_ownable": 1, "enforce_in_plan": True, "items": ["3119", "3121"]},
        {"group_id": "tear_pair_diadem", "label_cn": "耳语头环/歌之权冠", "max_ownable": 1, "enforce_in_plan": True, "items": ["2526", "2530"]},
        {"group_id": "quicksilver", "label_cn": "水银系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3139", "3140"]},
        {"group_id": "eternity", "label_cn": "永恒系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3803", "6657"]},
        {"group_id": "thornmail", "label_cn": "反甲系", "max_ownable": 1, "enforce_in_plan": True, "items": ["3075", "3076"]},
        {"group_id": "spectral_cutlass", "label_cn": "幽魂弯刀系", "max_ownable": 1, "enforce_in_plan": True, "items": ["4003", "4004"]},
        {"group_id": "wooglet_deathcap", "label_cn": "沃格勒特-大帽", "max_ownable": 1, "enforce_in_plan": True, "items": ["3089", "228002"]},
        {"group_id": "wooglet_zhonya", "label_cn": "沃格勒特-中娅", "max_ownable": 1, "enforce_in_plan": True, "items": ["2420", "2421", "3157", "228002"]},
        {"group_id": "guardian", "label_cn": "守护者出门装", "max_ownable": 1, "enforce_in_plan": True, "items": ["2051", "3112", "3177", "3184"]},
        {"group_id": "boots", "label_cn": "鞋子", "max_ownable": 1, "enforce_in_plan": True, "items": ["1001", "1111", "2422", "3005", "3006", "3008", "3009", "3010", "3013", "3020", "3047", "3111", "3117", "3158", "3168", "3170", "3171", "3172", "3173", "3174", "3175", "3176"]},
    ],
    "component_upgrades": {
        "1001": ["3006", "3008", "3009", "3010", "3013", "3020", "3047", "3111", "3158"],
        "2420": ["3157"],
        "2421": ["3157"],
        "3035": ["3033", "3036", "6694"],
        "3057": ["2510", "3078", "3100", "3508", "6662"],
        "3070": ["2526", "3003", "3004", "3119"],
        "3076": ["3075"],
        "3077": ["3074", "3748", "6631", "6698"],
        "3140": ["3139"],
        "3155": ["3156"],
        "3803": ["6657"],
        "4003": ["4004"],
        "4630": ["3135", "3137"],
        "4632": ["3102"],
        "6660": ["3068", "6664"],
    },
    "quest_exceptions": [
        {"augment_id": "2141", "name": "终极九头蛇", "group_id": "cleave", "allowed_items": ["3074", "3077", "3748", "6698"], "merged_item_id": "226668"},
        {"augment_id": "1361", "name": "艾卡西亚的陷落", "group_id": "immolate", "allowed_items": ["3068", "6660", "6664"], "merged_item_id": "223069"},
    ],
    "soft_plan_groups": [
        {
            "group_id": "lost_chapter_mana_core",
            "label_cn": "遗失的章节蓝量核心系",
            "items": ["2503", "6655", "3118"],
            "exempt_augments": ["1056", "1311"],
        },
    ],
}


def normalize_exclusion_item_id(raw_id: str | int | None) -> str:
    """Normalize an item ID for exclusion checks WITHOUT collapsing evolved Tears or merged quest items."""
    if raw_id is None or isinstance(raw_id, bool):
        return ""
    s = str(raw_id).strip()
    if not s:
        return ""
    if s in _PRESERVED_6DIGIT_IDS:
        return s
    s = SIX_DIGIT_ITEM_ALIASES.get(s, s)
    if s in _PRESERVED_6DIGIT_IDS:
        return s
    if len(s) == 6 and s[:2] in _MAYHEM_ITEM_PREFIXES and s[2:].isdigit():
        s = s[2:]
    return s


@dataclass(frozen=True)
class ItemExclusionGroup:
    group_id: str
    label_cn: str
    items: frozenset[str]
    max_ownable: int = 1
    enforce_in_plan: bool = True


@dataclass(frozen=True)
class QuestExclusionException:
    augment_id: str
    group_id: str
    allowed_items: frozenset[str]
    merged_item_id: str = ""
    name: str = ""


@dataclass(frozen=True)
class SoftPlanExclusionGroup:
    """Soft build-plan mutual exclusion group (non-shop-locked redundant core lines)."""

    group_id: str
    label_cn: str
    items: frozenset[str]
    exempt_augments: frozenset[str] = frozenset()


class ItemExclusionDatabase:
    """Lookup engine for Riot ARAM mutual-exclusion groups, component upgrades, and quest exemptions."""

    def __init__(
        self,
        bundled_path: Path = BUNDLED_ITEM_EXCLUSIONS_PATH,
        user_override_path: Path | None = None,
    ) -> None:
        self._groups: dict[str, ItemExclusionGroup] = {}
        self._item_to_groups: dict[str, tuple[str, ...]] = {}
        self._component_upgrades: dict[str, frozenset[str]] = {}
        self._quest_exceptions: dict[str, list[QuestExclusionException]] = {}
        self._soft_plan_groups: dict[str, SoftPlanExclusionGroup] = {}
        self._item_to_soft_groups: dict[str, tuple[str, ...]] = {}

        loaded = False
        if bundled_path.exists():
            loaded = self._load_file(bundled_path)
        if not loaded:
            self._load_payload(_FALLBACK_EXCLUSION_DATA)

        override = user_override_path or (get_app_data_dir() / "item_exclusion_groups.json")
        if override.exists() and override != bundled_path:
            self._load_file(override)

    def _load_file(self, path: Path) -> bool:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to parse item exclusion DB %s: %s", path, exc)
            return False
        if not isinstance(raw, dict):
            return False
        self._load_payload(raw)
        return bool(self._groups)

    def _load_payload(self, raw: dict[str, Any]) -> None:
        groups: dict[str, ItemExclusionGroup] = {}
        item_to_groups_acc: dict[str, list[str]] = {}
        for g in raw.get("groups") or ():
            if not isinstance(g, dict):
                continue
            gid = str(g.get("group_id") or "").strip()
            if not gid:
                continue
            items = frozenset(
                nid
                for nid in (normalize_exclusion_item_id(x) for x in (g.get("items") or ()))
                if nid
            )
            if not items:
                continue
            grp = ItemExclusionGroup(
                group_id=gid,
                label_cn=str(g.get("label_cn") or gid).strip(),
                items=items,
                max_ownable=max(1, int(g.get("max_ownable") or 1)),
                enforce_in_plan=bool(g.get("enforce_in_plan", True)),
            )
            groups[gid] = grp
            for iid in items:
                acc = item_to_groups_acc.setdefault(iid, [])
                if gid not in acc:
                    acc.append(gid)

        upgrades: dict[str, frozenset[str]] = {}
        for comp_raw, targets_raw in (raw.get("component_upgrades") or {}).items():
            cnorm = normalize_exclusion_item_id(comp_raw)
            if not cnorm or not isinstance(targets_raw, (list, tuple, set)):
                continue
            tnorms = frozenset(
                nid
                for nid in (normalize_exclusion_item_id(x) for x in targets_raw)
                if nid and nid != cnorm
            )
            if tnorms:
                upgrades[cnorm] = tnorms

        quests: dict[str, list[QuestExclusionException]] = {}
        for q in raw.get("quest_exceptions") or ():
            if not isinstance(q, dict):
                continue
            aid = str(q.get("augment_id") or "").strip()
            gid = str(q.get("group_id") or "").strip()
            if not aid or not gid:
                continue
            allowed = frozenset(
                nid
                for nid in (normalize_exclusion_item_id(x) for x in (q.get("allowed_items") or ()))
                if nid
            )
            merged = normalize_exclusion_item_id(q.get("merged_item_id") or "")
            quests.setdefault(gid, []).append(
                QuestExclusionException(
                    augment_id=aid,
                    group_id=gid,
                    allowed_items=allowed,
                    merged_item_id=merged,
                    name=str(q.get("name") or "").strip(),
                )
            )

        soft_groups: dict[str, SoftPlanExclusionGroup] = {}
        item_to_soft_acc: dict[str, list[str]] = {}
        raw_soft = raw.get("soft_plan_groups")
        if raw_soft is None:
            raw_soft = _FALLBACK_EXCLUSION_DATA.get("soft_plan_groups") or ()
        for sg in raw_soft or ():
            if not isinstance(sg, dict):
                continue
            sgid = str(sg.get("group_id") or "").strip()
            if not sgid:
                continue
            s_items = frozenset(
                nid
                for nid in (normalize_exclusion_item_id(x) for x in (sg.get("items") or ()))
                if nid
            )
            if len(s_items) < 2:
                continue
            exempt = frozenset(
                str(a).strip() for a in (sg.get("exempt_augments") or ()) if str(a).strip()
            )
            soft_groups[sgid] = SoftPlanExclusionGroup(
                group_id=sgid,
                label_cn=str(sg.get("label_cn") or sgid).strip(),
                items=s_items,
                exempt_augments=exempt,
            )
            for iid in s_items:
                acc = item_to_soft_acc.setdefault(iid, [])
                if sgid not in acc:
                    acc.append(sgid)

        if groups:
            self._groups = groups
            self._item_to_groups = {iid: tuple(gids) for iid, gids in item_to_groups_acc.items()}
            self._component_upgrades = upgrades
            self._quest_exceptions = quests
            self._soft_plan_groups = soft_groups
            self._item_to_soft_groups = {
                iid: tuple(gids) for iid, gids in item_to_soft_acc.items()
            }

    @property
    def groups(self) -> dict[str, ItemExclusionGroup]:
        return dict(self._groups)

    @property
    def soft_plan_groups(self) -> dict[str, SoftPlanExclusionGroup]:
        return dict(self._soft_plan_groups)

    def get_group(self, group_id: str) -> ItemExclusionGroup | None:
        return self._groups.get(group_id)

    def _is_component_upgrade(
        self,
        owned_norm: str,
        cand_norm: str,
        store: Any | None = None,
    ) -> bool:
        if not owned_norm or not cand_norm or owned_norm == cand_norm:
            return False
        if cand_norm in self._component_upgrades.get(owned_norm, ()):
            return True
        if store is not None and hasattr(store, "get_item_info"):
            try:
                owned_info = store.get_item_info(owned_norm)
                # Guard against Tier-2 boots expanding into SR Tier-3 boots or complete items aliasing siblings
                if (
                    owned_info.category == "complete_equipment"
                    or (owned_info.category == "boots" and owned_norm != "1001")
                    or owned_info.gold >= 2200
                ):
                    return False
                cand_info = store.get_item_info(cand_norm)
                for comp in cand_info.components or ():
                    if normalize_exclusion_item_id(comp) == owned_norm:
                        return True
            except Exception:
                return False
        return False

    def _is_quest_exempt(
        self,
        group_id: str,
        id_a: str,
        id_b: str,
        selected_aug_set: set[str],
        owned_norm_set: set[str],
    ) -> bool:
        if not selected_aug_set:
            return False
        for qex in self._quest_exceptions.get(group_id, ()):
            if qex.augment_id not in selected_aug_set:
                continue
            if qex.merged_item_id and qex.merged_item_id in owned_norm_set:
                continue
            if id_a in qex.allowed_items and id_b in qex.allowed_items:
                return True
        return False

    def find_owned_conflict(
        self,
        candidate_id: str | int,
        owned_items: Sequence[str | int],
        *,
        selected_augments: Sequence[str | int] = (),
        store: Any | None = None,
    ) -> tuple[str, str] | None:
        """Return `(owned_norm_id, group_id)` if `candidate_id` cannot be bought alongside `owned_items`."""
        cid = normalize_exclusion_item_id(candidate_id)
        if not cid:
            return None
        cand_groups = self._item_to_groups.get(cid)
        if not cand_groups:
            return None

        owned_norm_list: list[str] = []
        owned_norm_set: set[str] = set()
        for raw in owned_items or ():
            oid = normalize_exclusion_item_id(raw)
            if oid and oid not in owned_norm_set:
                owned_norm_set.add(oid)
                owned_norm_list.append(oid)
        if not owned_norm_list:
            return None

        aug_set = {str(a).strip() for a in (selected_augments or ()) if str(a).strip()}
        cand_group_set = set(cand_groups)

        for oid in owned_norm_list:
            if oid == cid:
                continue
            owned_groups = self._item_to_groups.get(oid)
            if not owned_groups:
                continue
            shared = cand_group_set.intersection(owned_groups)
            if not shared:
                continue
            if self._is_component_upgrade(oid, cid, store=store):
                continue
            for gid in sorted(shared):
                if self._is_quest_exempt(gid, oid, cid, aug_set, owned_norm_set):
                    continue
                return oid, gid
        return None

    def is_mutually_exclusive_with_owned(
        self,
        candidate_id: str | int,
        owned_items: Sequence[str | int],
        *,
        selected_augments: Sequence[str | int] = (),
        store: Any | None = None,
    ) -> bool:
        """Return True iff `candidate_id` violates a shop mutual-exclusion rule against `owned_items`."""
        return (
            self.find_owned_conflict(
                candidate_id,
                owned_items,
                selected_augments=selected_augments,
                store=store,
            )
            is not None
        )

    def are_mutually_exclusive_in_plan(
        self,
        item_a: str | int,
        item_b: str | int,
        *,
        selected_augments: Sequence[str | int] = (),
        owned_items: Sequence[str | int] = (),
        store: Any | None = None,
    ) -> bool:
        """Return True iff two distinct planned items cannot coexist in a coherent future build plan."""
        _ = store  # Kept for signature symmetry with owned exclusion helpers
        na = normalize_exclusion_item_id(item_a)
        nb = normalize_exclusion_item_id(item_b)
        if not na or not nb or na == nb:
            return False
        ga = self._item_to_groups.get(na)
        gb = self._item_to_groups.get(nb)
        if not ga or not gb:
            return False
        shared = set(ga).intersection(gb)
        if not shared:
            return False

        aug_set = {str(a).strip() for a in (selected_augments or ()) if str(a).strip()}
        owned_norm_set = {
            nid
            for nid in (normalize_exclusion_item_id(x) for x in (owned_items or ()))
            if nid
        }
        for gid in sorted(shared):
            grp = self._groups.get(gid)
            if grp is None or not grp.enforce_in_plan:
                continue
            if self._is_quest_exempt(gid, na, nb, aug_set, owned_norm_set):
                continue
            return True
        return False

    def find_soft_plan_conflict(
        self,
        candidate_id: str | int,
        existing_items: Sequence[str | int],
        *,
        selected_augments: Sequence[str | int] = (),
        store: Any | None = None,
    ) -> tuple[str, str] | None:
        """Return `(existing_norm_id, group_id)` if `candidate_id` duplicates a soft-exclusive core line."""
        _ = store
        cid = normalize_exclusion_item_id(candidate_id)
        if not cid:
            return None
        cand_groups = self._item_to_soft_groups.get(cid)
        if not cand_groups:
            return None

        aug_set = {str(a).strip() for a in (selected_augments or ()) if str(a).strip()}
        cand_group_set = set(cand_groups)
        seen_existing: set[str] = set()
        for raw in existing_items or ():
            eid = normalize_exclusion_item_id(raw)
            if not eid or eid == cid or eid in seen_existing:
                continue
            seen_existing.add(eid)
            egroups = self._item_to_soft_groups.get(eid)
            if not egroups:
                continue
            shared = cand_group_set.intersection(egroups)
            for gid in sorted(shared):
                sgrp = self._soft_plan_groups.get(gid)
                if sgrp is None:
                    continue
                if aug_set and (aug_set & sgrp.exempt_augments):
                    continue
                return eid, gid
        return None

    def is_soft_plan_exclusive_with(
        self,
        candidate_id: str | int,
        existing_items: Sequence[str | int],
        *,
        selected_augments: Sequence[str | int] = (),
        store: Any | None = None,
    ) -> bool:
        """Return True iff `candidate_id` violates a soft build-plan mutual-exclusion rule."""
        return (
            self.find_soft_plan_conflict(
                candidate_id,
                existing_items,
                selected_augments=selected_augments,
                store=store,
            )
            is not None
        )


@lru_cache(maxsize=1)
def get_item_exclusion_db() -> ItemExclusionDatabase:
    """Return process-wide cached ItemExclusionDatabase."""
    return ItemExclusionDatabase()
