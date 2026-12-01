"""Offline Riot items.cdtb.bin.json + DDragon ARAM item mutual-exclusion DB builder.

Generates `src/hex_helper/assets/item_exclusion_groups.json` from Riot's authoritative
`items.cdtb.bin.json` (`mItemGroups`, `mMaxGroupOwnable=1`) and DDragon `from`/`into`
recipe graphs, enriched with ARAM Mayhem quest augment exceptions (`2141`, `1361`).

Usage:
    python scripts/build_item_exclusion_db.py
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "src" / "hex_helper" / "assets" / "item_exclusion_groups.json"
DEFAULT_DDRAGON = Path(
    os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
) / "HexHelper" / "cache" / "static" / "ddragon_items.json"
CDRAGON_ITEMS_BIN_URL = "https://raw.communitydragon.org/latest/game/items.cdtb.bin.json"

_PRESERVED_6DIGIT_IDS: frozenset[str] = frozenset({"226668", "223069", "228002"})
_MAYHEM_PREFIXES: tuple[str, ...] = ("12", "22", "32", "44", "77", "99")
_EVOLVED_OR_SPECIAL_VALID_IDS: frozenset[str] = frozenset(
    {"3040", "3042", "3121", "2530", "3010", "3013", "226668", "223069", "228002"}
)

# Canonical mapping from Riot items.cdtb.bin.json group key (or inner mItemGroupID)
# to (canonical_group_id, label_cn, enforce_in_plan).
_RIOT_GROUP_SPECS: tuple[tuple[tuple[str, ...], str, str, bool], ...] = (
    (("Items/ItemGroups/LastWhisper", "LastWhisper"), "last_whisper", "穿甲系", True),
    (("Items/ItemGroups/VoidPen", "VoidPen"), "void_pen", "法穿系", True),
    (("Items/ItemGroups/CleaveItems", "{c6428663}"), "cleave", "九头蛇系", True),
    (("Items/ItemGroups/LifelineItems", "LifelineItems"), "lifeline", "救主灵刃系", True),
    (("Items/ItemGroups/ImmolateItems", "ImmolateItems"), "immolate", "献祭系", True),
    (("{8b55a7b3}", "{57352a0f}"), "spellblade", "耀光咒刃系", True),
    (("{3fcdbdac}", "{548f93b0}"), "annul", "法术护盾系", True),
    (("Items/ItemGroups/TearItems", "TearItems"), "tear_unstacked", "未叠满女神泪", False),
    (("{2bb000ae}", "{a6ceaee2}"), "tear_pair_archangel", "大天使/炽天使", True),
    (("{29affd88}", "{a4ceabbc}"), "tear_pair_manamune", "魔宗/魔切", True),
    (("{9d42d534}", "3121"), "tear_pair_fimbul", "凛冬/末日寒冬", True),
    (("{f842a497}", "{aa03aa1b}"), "tear_pair_diadem", "耳语头环/歌之权冠", True),
    (("Items/ItemGroups/Quicksilver", "Quicksilver"), "quicksilver", "水银系", True),
    (("Items/ItemGroups/EternityItems", "EternityItems"), "eternity", "永恒系", True),
    (("{87f1e822}", "{d52cd27b}"), "thornmail", "反甲系", True),
    (("{602a9b91}", "4004"), "spectral_cutlass", "幽魂弯刀系", True),
    (("{ac92b6ad}", "3089"), "wooglet_deathcap", "沃格勒特-大帽", True),
    (("{9b3188ed}", "Items/ItemGroups/StopwatchGroup", "StopwatchGroup"), "wooglet_zhonya", "沃格勒特-中娅", True),
    (("Items/ItemGroups/GuardianItems", "GuardianItems"), "guardian", "守护者出门装", True),
    (("Items/ItemGroups/Boots", "Boots"), "boots", "鞋子", True),
)

QUEST_EXCLUSION_EXCEPTIONS: list[dict[str, Any]] = [
    {
        "augment_id": "2141",
        "name": "终极九头蛇",
        "group_id": "cleave",
        "allowed_items": ["3074", "3077", "3748", "6698"],
        "merged_item_id": "226668",
    },
    {
        "augment_id": "1361",
        "name": "艾卡西亚的陷落",
        "group_id": "immolate",
        "allowed_items": ["3068", "6660", "6664"],
        "merged_item_id": "223069",
    },
]

_SUPPLEMENTAL_MEMBERS: dict[str, set[str]] = {
    # Ensure 2420/2421 (Seeker's/Shattered Armguard) share Wooglet/Zhonya exclusion and 3170-3176 Tier-3 boots stay in boots
    "wooglet_zhonya": {"2420", "2421", "3157", "228002"},
    "boots": {
        "1001", "1111", "2422", "3006", "3008", "3009", "3010", "3013",
        "3020", "3047", "3111", "3158", "3170", "3171", "3172", "3173",
        "3174", "3175", "3176",
    },
}


def _norm_exclusion_id(raw_id: str | int) -> str:
    s = str(raw_id or "").strip()
    if s in _PRESERVED_6DIGIT_IDS:
        return s
    if len(s) == 6 and s[:2] in _MAYHEM_PREFIXES and s[2:].isdigit():
        return s[2:]
    return s


def _sort_item_ids(ids: set[str] | list[str]) -> list[str]:
    return sorted(set(ids), key=lambda x: (len(x), int(x) if x.isdigit() else 999999, x))


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _fetch_items_bin(proxy_url: str) -> dict[str, Any]:
    client_kwargs: dict[str, Any] = {"timeout": 45.0, "follow_redirects": True}
    if proxy_url:
        client_kwargs["proxy"] = proxy_url
    try:
        with httpx.Client(**client_kwargs) as client:
            resp = client.get(CDRAGON_ITEMS_BIN_URL)
            resp.raise_for_status()
            return resp.json()
    except Exception:
        if proxy_url:
            with httpx.Client(timeout=45.0, follow_redirects=True) as direct:
                resp = direct.get(CDRAGON_ITEMS_BIN_URL)
                resp.raise_for_status()
                return resp.json()
        raise


def _is_aram_relevant_member(raw_id: str, dd_data: dict[str, Any]) -> bool:
    if raw_id in _EVOLVED_OR_SPECIAL_VALID_IDS:
        return True
    norm = _norm_exclusion_id(raw_id)
    if norm in _EVOLVED_OR_SPECIAL_VALID_IDS:
        return True
    entry = dd_data.get(raw_id) or dd_data.get(norm)
    if not isinstance(entry, dict):
        return False
    maps = entry.get("maps") or {}
    if not maps.get("12"):
        return False
    gold = entry.get("gold") or {}
    if gold.get("purchasable") is False and norm not in ("1111", "2422"):
        return False
    return True


def _extract_groups(bin_data: dict[str, Any], dd_data: dict[str, Any]) -> list[dict[str, Any]]:
    group_objs: dict[str, dict[str, Any]] = {}
    items_by_group_key: dict[str, set[str]] = {}

    for key, val in bin_data.items():
        if not isinstance(val, dict):
            continue
        if "ItemGroup" in str(val.get("__type", "")) or key.startswith("Items/ItemGroups/"):
            group_objs[key] = val
            inner_id = str(val.get("mItemGroupID") or "").strip()
            if inner_id:
                group_objs.setdefault(inner_id, val)

    for _key, val in bin_data.items():
        if not isinstance(val, dict) or val.get("itemID") is None:
            continue
        raw_sid = str(val["itemID"]).strip()
        if not (len(raw_sid) == 4 or raw_sid in _PRESERVED_6DIGIT_IDS or raw_sid[:2] in ("12", "22", "32")):
            continue
        for gkey in val.get("mItemGroups") or []:
            gkey_s = str(gkey)
            items_by_group_key.setdefault(gkey_s, set()).add(raw_sid)
            gobj = group_objs.get(gkey_s)
            if isinstance(gobj, dict):
                inner_id = str(gobj.get("mItemGroupID") or "").strip()
                if inner_id:
                    items_by_group_key.setdefault(inner_id, set()).add(raw_sid)

    out_groups: list[dict[str, Any]] = []
    for riot_keys, canonical_id, label_cn, enforce_in_plan in _RIOT_GROUP_SPECS:
        raw_members: set[str] = set()
        matched_riot_key = riot_keys[0]
        for rk in riot_keys:
            if rk in items_by_group_key:
                matched_riot_key = rk if matched_riot_key == riot_keys[0] else matched_riot_key
                raw_members.update(items_by_group_key[rk])

        filtered: set[str] = set(_SUPPLEMENTAL_MEMBERS.get(canonical_id, set()))
        for rid in raw_members:
            norm = _norm_exclusion_id(rid)
            if rid in _PRESERVED_6DIGIT_IDS:
                filtered.add(rid)
            elif len(norm) == 4 and _is_aram_relevant_member(rid, dd_data):
                filtered.add(norm)
            elif canonical_id == "boots" and len(norm) == 4 and (norm in dd_data or norm in _SUPPLEMENTAL_MEMBERS["boots"]):
                filtered.add(norm)

        # Normalize to canonical 4-digit or preserved 6-digit IDs
        clean_members = {_norm_exclusion_id(x) for x in filtered if x}
        out_groups.append(
            {
                "group_id": canonical_id,
                "label_cn": label_cn,
                "riot_group": matched_riot_key,
                "max_ownable": 1,
                "enforce_in_plan": enforce_in_plan,
                "items": _sort_item_ids(clean_members),
            }
        )
    return out_groups


def _compute_component_upgrades(
    groups: list[dict[str, Any]],
    dd_data: dict[str, Any],
) -> dict[str, list[str]]:
    all_group_items: set[str] = set()
    boots_items: set[str] = set()
    for grp in groups:
        all_group_items.update(grp["items"])
        if grp["group_id"] == "boots":
            boots_items.update(grp["items"])

    # Build direct into edges from DDragon across ARAM/group items
    direct_into: dict[str, set[str]] = {}
    for raw_id, entry in dd_data.items():
        if not isinstance(entry, dict):
            continue
        nid = _norm_exclusion_id(raw_id)
        if not nid:
            continue
        for nxt in entry.get("into") or []:
            nx = _norm_exclusion_id(nxt)
            if nx and nx != nid and nx in all_group_items:
                direct_into.setdefault(nid, set()).add(nx)
        for src in entry.get("from") or []:
            sn = _norm_exclusion_id(src)
            if sn and sn != nid and nid in all_group_items:
                direct_into.setdefault(sn, set()).add(nid)

    # Known component nodes whose upgrade children within the same mutual-exclusion
    # group remain legal purchases (including Riot Tier-2 boots reachable from 1001)
    component_upgrades: dict[str, list[str]] = {}
    for cid in sorted(all_group_items):
        if cid in _PRESERVED_6DIGIT_IDS:
            continue
        dd_entry = dd_data.get(cid) or {}
        tags = set(dd_entry.get("tags") or ())
        gold_total = int((dd_entry.get("gold") or {}).get("total", 0) or 0)
        is_basic_boot = cid == "1001"
        is_component = cid != "3155" and gold_total < 2200 and "Boots" not in tags
        is_hexdrinker = cid == "3155"
        is_stopwatch = cid in ("2420", "2421")
        if not (is_basic_boot or is_component or is_hexdrinker or is_stopwatch):
            continue
        if cid not in direct_into:
            continue

        visited: set[str] = set()
        queue: list[str] = list(direct_into.get(cid, ()))
        while queue:
            cur = queue.pop(0)
            if cur in visited or cur == cid:
                continue
            cur_dd = dd_data.get(cur) or {}
            cur_m12 = bool((cur_dd.get("maps") or {}).get("12", False))
            if is_basic_boot:
                # For 1001 Boots, stop at ARAM Tier-2 boots (plus 3010->3013) without expanding to SR Tier-3 (3170-3176)
                if cur in ("3170", "3171", "3172", "3173", "3174", "3175", "3176"):
                    continue
                if cur in ("3006", "3008", "3009", "3010", "3013", "3020", "3047", "3111", "3158"):
                    visited.add(cur)
                if cur in ("3010",):
                    queue.extend(direct_into.get(cur, ()))
            else:
                if cur in all_group_items and (cur_m12 or cur in _EVOLVED_OR_SPECIAL_VALID_IDS):
                    visited.add(cur)
                    queue.extend(direct_into.get(cur, ()))

        # Keep only targets that share at least one exclusion group with cid
        same_group_targets: set[str] = set()
        for grp in groups:
            gset = set(grp["items"])
            if cid in gset:
                same_group_targets.update(visited & gset)
        if same_group_targets:
            component_upgrades[cid] = _sort_item_ids(same_group_targets)

    return dict(sorted(component_upgrades.items(), key=lambda kv: (len(kv[0]), int(kv[0]) if kv[0].isdigit() else 999999)))


def build_exclusion_payload(
    bin_data: dict[str, Any],
    dd_raw: dict[str, Any],
) -> dict[str, Any]:
    dd_version = str(dd_raw.get("version") or "unknown")
    dd_data = dd_raw.get("data") or {}
    groups = _extract_groups(bin_data, dd_data)
    component_upgrades = _compute_component_upgrades(groups, dd_data)
    return {
        "schema_version": 1,
        "patch": dd_version,
        "source": "Riot CommunityDragon items.cdtb.bin.json + DDragon item.json",
        "groups": groups,
        "component_upgrades": component_upgrades,
        "quest_exceptions": QUEST_EXCLUSION_EXCEPTIONS,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build ARAM item mutual-exclusion JSON DB.")
    parser.add_argument("--bin-path", type=Path, default=None, help="Optional local items.cdtb.bin.json")
    parser.add_argument("--ddragon-path", type=Path, default=DEFAULT_DDRAGON, help="Local ddragon_items.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT, help="Output item_exclusion_groups.json path")
    parser.add_argument(
        "--proxy",
        type=str,
        default=(os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or "http://127.0.0.1:7900"),
        help="HTTP proxy URL for fetching items.cdtb.bin.json",
    )
    args = parser.parse_args()

    if not args.ddragon_path.is_file():
        raise FileNotFoundError(f"Missing DDragon items JSON: {args.ddragon_path}")
    dd_raw = _load_json(args.ddragon_path)
    if args.bin_path is not None:
        bin_data = _load_json(args.bin_path)
    else:
        bin_data = _fetch_items_bin(args.proxy)

    payload = build_exclusion_payload(bin_data, dd_raw)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {args.output} (patch={payload['patch']}, "
        f"groups={len(payload['groups'])}, upgrades={len(payload['component_upgrades'])}, "
        f"quest_exceptions={len(payload['quest_exceptions'])})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
