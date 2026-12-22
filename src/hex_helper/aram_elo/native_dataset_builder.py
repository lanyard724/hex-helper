"""Self-owned native dataset compiler from HexHelper's flywheel warehouse and static Riot/Tencent assets.

Generates DataStore-compatible dataset trees (``index.json``, ``latest.json``,
``<patch>/<mode>/*.json``, and ``bands/high/*.json``) with SHA-256 manifests using
exclusively HexHelper's own anonymized telemetry warehouse (``flywheel_warehouse.db``)
and official static game metadata (DDragon, CDragon, Tencent hero list).

Lazy-imports ``sqlite3`` only inside the SQLite reader so client startup bundles
never pull ``_sqlite3.pyd`` into top-level imports (see DL-10).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from hex_helper.aram_elo.timeline_items import (
    CompletedItemCatalog,
    canonicalize_item_id,
)

TENCENT_ITEM_ICON_TMPL = "https://game.gtimg.cn/images/lol/act/img/item/{item_id}.png"

# Internal non-selectable marker IDs excluded from hero_augments.json
EXCLUDED_MARKER_AUGMENT_IDS: frozenset[str] = frozenset({"1337", "3176"})

# Mechanics-based item-altering / quest augments excluded from clean item recommendations
# (derived from CDragon kQuest/upgrade mechanics + Riot ARAM Mayhem item-granting rules)
BASE_ITEM_DISTORTION_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1134",  # 亮出你的剑
        "1152",  # 钢化你心
        "1154",  # 海牛阿福的勇士
        "1156",  # 沃格勒特的巫师帽
        "1317",
        "1318",
        "1319",
        "1320",
        "1336",
        "1337",
        "1338",
        "1340",
        "1343",
        "1361",  # 艾卡西亚的陷落
        "1379",
        "1411",
        "1996",
        "2140",
        "2141",  # 终极九头蛇
        "2143",  # 升级：焚天
        "2157",
        "3049",
        "3081",  # 命运之武器
        "3150",
        "7001",
        "7007",
        "7009",
    }
)

# Purely reactive counter/situational items de-prioritized when condensing 4-6 items into a 3-item core spine
REACTIVE_COUNTER_ITEM_IDS: frozenset[str] = frozenset(
    {
        "3165",  # 莫雷洛秘典
        "3033",  # 凡性的提醒
        "6609",  # 炼金朋克链锯剑
        "3075",  # 荆棘之甲
        "6695",  # 巨蛇之牙
        "3139",  # 水银弯刀
        "3156",  # 玛莫提乌斯之噬
        "3814",  # 夜之锋刃
        "3102",  # 女妖面纱
    }
)

# Late-slot % penetration and grievous wounds items cannot be slot-1 Destiny Weapon (3081) targets
DESTINY_FORBIDDEN_SLOT1_IDS: frozenset[str] = frozenset(
    {
        "3036",  # 多米尼克领主的致意
        "3033",  # 凡性的提醒
        "6694",  # 赛瑞尔达的怨恨
        "3135",  # 虚空之杖
        "3137",  # 蜕生
        "3165",  # 莫雷洛秘典
        "6609",  # 炼金朋克链锯剑
        "3075",  # 荆棘之甲
    }
)

# Mechanics-based stage buckets for deterministic [slot1, slot2, slot3] ordering when exact buy order is absent
EARLY_STARTER_ITEM_IDS: frozenset[str] = frozenset(
    {
        "6655",  # 卢登的回声
        "2503",  # 黯炎火炬
        "3118",  # 残疫
        "6657",  # 时光之杖
        "3003",  # 大天使之杖
        "3004",  # 魔宗
        "3119",  # 凛冬之临
        "2526",  # 细语之歌
        "3078",  # 三相之力
        "3508",  # 夺萃之镰
        "3100",  # 巫妖之祸
        "3032",  # 育恩塔尔荒野箭
        "6676",  # 收集者
        "6697",  # 狂妄
        "6698",  # 亵渎九头蛇
        "3074",  # 贪欲九头蛇
        "6631",  # 挺进破坏者
        "6692",  # 星蚀
        "3153",  # 破败王者之刃
        "6672",  # 海妖杀手
        "3087",  # 斯塔缇克电刃
        "3115",  # 纳什之牙
        "6653",  # 兰德里的折磨
        "4646",  # 风暴狂涌
        "3084",  # 心之钢
        "3068",  # 日炎圣盾
        "6664",  # 璀璨回响
        "6617",  # 月石再生器
        "6620",  # 赫利亚的回响
        "3504",  # 炽热香炉
        "6616",  # 流水法杖
        "3050",  # 基克的聚合
        "2524",  # 班德尔音管
        "3190",  # 钢铁烈阳之匣
        "3430",  # 毁坏仪式
    }
)

LATE_CAPSTONE_ITEM_IDS: frozenset[str] = frozenset(
    {
        "3089",  # 灭世者的死亡之帽
        "3031",  # 无尽之刃
        "3036",  # 多米尼克领主的致意
        "3033",  # 凡性的提醒
        "6694",  # 赛瑞尔达的怨恨
        "3135",  # 虚空之杖
        "3137",  # 蜕生
        "8010",  # 放血者的诅咒
        "3083",  # 狂徒铠甲
        "3072",  # 饮血剑
        "6333",  # 死亡之舞
        "3053",  # 斯特拉克的挑战护手
        "2501",  # 霸王血铠
        "6665",  # 千变者贾修
        "4645",  # 影焰
    }
)

RARITY_MAP: dict[str, str] = {
    "ksilver": "silver",
    "kgold": "gold",
    "kprismatic": "prismatic",
    "silver": "silver",
    "gold": "gold",
    "prismatic": "prismatic",
}


@dataclass(frozen=True)
class LedgerRow:
    match_key: str
    patch: str
    mode: str
    duration_s: int
    played_at_ms: int
    match_avg_elo: float
    hero_id: str
    won: int
    rating_before: float
    slot_items: tuple[str, ...]
    final_items: tuple[str, ...]
    selected_augments: tuple[str, ...]


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_json(path: Path, payload: Any) -> dict[str, Any]:
    raw = (json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(path, raw)
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
    }


def _safe_parse_json_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        data = json.loads(raw)
    except Exception:
        return ()
    if not isinstance(data, list):
        return ()
    out: list[str] = []
    for item in data:
        s = str(item or "").strip()
        if s:
            out.append(s)
    return tuple(out)


def load_warehouse_rows_from_sqlite(db_path: Path | str) -> list[LedgerRow]:
    """Read all valid match-participant rows from HexHelper's flywheel SQLite warehouse."""
    import sqlite3  # Lazy import: never load _sqlite3 at client startup (DL-10)

    src = Path(db_path)
    if not src.is_file():
        raise FileNotFoundError(f"Flywheel warehouse database not found: {src}")

    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        cur = con.cursor()
        sql = """
            SELECT
                m.match_key,
                m.dataset_patch,
                m.dataset_mode,
                COALESCE(m.duration_s, 0),
                COALESCE(m.played_at_ms, 0),
                COALESCE(m.match_avg_elo, 2000.0),
                l.hero_id,
                COALESCE(l.won, 0),
                COALESCE(l.rating_before, 2000.0),
                COALESCE(l.slot1_item, ''),
                COALESCE(l.slot2_item, ''),
                COALESCE(l.slot3_item, ''),
                COALESCE(l.final_items_json, '[]'),
                COALESCE(l.selected_augments_json, '[]')
            FROM warehouse_ledger l
            JOIN warehouse_matches m ON l.match_key = m.match_key
            WHERE COALESCE(m.duration_s, 0) >= 240
        """
        rows: list[LedgerRow] = []
        for rec in cur.execute(sql):
            mode_raw = str(rec[2] or "normal").strip().lower()
            mode_norm = "first-prismatic" if mode_raw == "first-prismatic" else "normal"
            hid = str(rec[6] or "").strip()
            if not hid:
                continue
            slots = tuple(s for s in (str(rec[9]).strip(), str(rec[10]).strip(), str(rec[11]).strip()) if s)
            rows.append(
                LedgerRow(
                    match_key=str(rec[0]),
                    patch=str(rec[1] or "").strip(),
                    mode=mode_norm,
                    duration_s=int(rec[3] or 0),
                    played_at_ms=int(rec[4] or 0),
                    match_avg_elo=float(rec[5] or 2000.0),
                    hero_id=hid,
                    won=1 if int(rec[7] or 0) == 1 else 0,
                    rating_before=float(rec[8] or 2000.0),
                    slot_items=slots,
                    final_items=_safe_parse_json_list(rec[12]),
                    selected_augments=_safe_parse_json_list(rec[13]),
                )
            )
        return rows
    finally:
        con.close()


def _load_static_hero_catalog(static_dir: Path) -> dict[str, dict[str, Any]]:
    """Load 173 champion definitions from official Tencent static hero_list.js cache."""
    path = static_dir / "tencent_heroes.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    heroes_list = raw.get("hero", []) if isinstance(raw, dict) else []
    catalog: dict[str, dict[str, Any]] = {}
    for h in heroes_list:
        if not isinstance(h, dict):
            continue
        hid = str(h.get("heroId", "")).strip()
        if not hid:
            continue
        # Tencent static schema stores short champion name in 'title' and epithet in 'name'
        cn_name = str(h.get("title") or h.get("name") or hid).strip()
        cn_title = str(h.get("name") or "").strip()
        roles = tuple(str(r).strip().lower() for r in (h.get("roles") or ()) if str(r).strip())
        catalog[hid] = {
            "name": cn_name,
            "title": cn_title,
            "roles": roles,
        }
    return catalog


def _load_static_augment_catalog(static_dir: Path) -> tuple[dict[str, dict[str, str]], frozenset[str]]:
    """Load ARAM augments and derive CDragon quest/upgrade distortion augment IDs."""
    path = static_dir / "cdragon_augments.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    entries = raw if isinstance(raw, list) else list(raw.values()) if isinstance(raw, dict) else []
    augments: dict[str, dict[str, str]] = {}
    distortion_ids: set[str] = set(BASE_ITEM_DISTORTION_AUGMENT_IDS)
    for item in entries:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("id", "")).strip()
        if not aid or aid in EXCLUDED_MARKER_AUGMENT_IDS:
            continue
        name = str(item.get("nameTRA") or item.get("simpleNameTRA") or item.get("augmentNameId") or aid).strip()
        rar_raw = str(item.get("rarity", "gold")).strip().lower()
        rarity = RARITY_MAP.get(rar_raw, "gold")
        aug_name_id = str(item.get("augmentNameId", ""))
        tags = {str(t) for t in (item.get("augmentDisplayTags") or ())}
        if aug_name_id.startswith("ARAM_") or int(aid) >= 1000:
            augments[aid] = {"name": name, "rarity": rarity}
        if name.startswith("升级：") or name.startswith("升级:"):
            distortion_ids.add(aid)
    return augments, frozenset(distortion_ids)


def _load_static_item_catalog(
    static_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[str, ...]], CompletedItemCatalog]:
    """Build item_metadata.json, item tags map, and CompletedItemCatalog purely from Riot DataDragon static JSON."""
    path = static_dir / "ddragon_items.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    data = raw.get("data", {}) if isinstance(raw, dict) else {}

    item_meta: dict[str, dict[str, Any]] = {}
    item_tags: dict[str, tuple[str, ...]] = {}
    completed_ids: set[str] = set()

    for raw_iid, info in data.items():
        if not isinstance(info, dict):
            continue
        iid = str(raw_iid).strip()
        if not iid:
            continue
        gold_info = info.get("gold") or {}
        gold_total = int(gold_info.get("total", 0) or 0)
        purchasable = bool(gold_info.get("purchasable", True))
        tags = tuple(str(t) for t in (info.get("tags") or ()))
        maps = info.get("maps") or {}
        aram_ok = bool(maps.get("12", True)) if isinstance(maps, dict) and maps else True
        into = info.get("into") or []
        name = str(info.get("name") or iid).strip()

        is_boot = "Boots" in tags
        is_consumable = "Consumable" in tags or "Trinket" in tags
        if is_boot:
            cat = "boots"
        elif aram_ok and purchasable and not is_consumable and gold_total >= 2100 and not into:
            cat = "complete_equipment"
            completed_ids.add(iid)
        elif aram_ok and not is_consumable and gold_total >= 2200 and iid in {"3040", "3042", "3121", "2530"}:
            cat = "complete_equipment"
            completed_ids.add(iid)
        else:
            cat = "other"

        item_tags[iid] = tags
        item_meta[iid] = {
            "name": name,
            "category": cat,
            "gold": gold_total,
            "icon": TENCENT_ITEM_ICON_TMPL.format(item_id=iid),
        }

    # Build CompletedItemCatalog directly from DDragon-derived metadata + built-in ARAM defaults
    default_cat = CompletedItemCatalog.default()
    merged_completed = frozenset(completed_ids | default_cat.complete_ids)
    names_map = {iid: str(meta.get("name") or iid) for iid, meta in item_meta.items()}
    return item_meta, item_tags, CompletedItemCatalog(complete_ids=merged_completed, item_names=names_map)


def _load_hero_starter_hints(assets_dir: Path | None) -> dict[str, tuple[str, ...]]:
    """Read our own authored hero_signature_builds.json starter hints for deterministic slot ordering."""
    if assets_dir is None:
        return {}
    sig_path = assets_dir / "hero_signature_builds.json"
    if not sig_path.is_file():
        return {}
    try:
        data = json.loads(sig_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    heroes = data.get("heroes") if isinstance(data, dict) else None
    if not isinstance(heroes, dict):
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for hid, entry in heroes.items():
        if not isinstance(entry, dict):
            continue
        starters = tuple(
            canonicalize_item_id(x)
            for x in (entry.get("starter_items") or ())
            if canonicalize_item_id(x)
        )
        if starters:
            out[str(hid)] = starters
    return out


def _build_default_hero_spells(hero_catalog: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Generate role-based transparent ARAM spell defaults (0 fabricated games)."""
    out: dict[str, dict[str, Any]] = {}
    for hid, info in sorted(hero_catalog.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 999999):
        roles = set(info.get("roles") or ())
        if "tank" in roles or "fighter" in roles or "assassin" in roles:
            combos = [("4+32", 0.51), ("4+6", 0.50)]
        elif "marksman" in roles:
            combos = [("4+6", 0.51), ("4+21", 0.50)]
        elif "support" in roles:
            combos = [("4+3", 0.51), ("4+7", 0.50)]
        else:
            combos = [("4+21", 0.51), ("4+32", 0.50)]
        out[hid] = {
            combo: {
                "games": 0,
                "wins": 0,
                "win_rate": wr,
                "low_sample": True,
            }
            for combo, wr in combos
        }
    return out


def _wilson_lower_bound(wins: int, games: int, z: float = 1.64485) -> float:
    if games <= 0:
        return 0.0
    p = wins / games
    denom = 1.0 + (z * z) / games
    centre = p + (z * z) / (2.0 * games)
    margin = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * games)) / games)
    return max(0.0, (centre - margin) / denom)


def _extract_core_3_tuple(
    row: LedgerRow,
    catalog: CompletedItemCatalog,
    hero_item_freq: Mapping[str, int],
    starter_hints: tuple[str, ...],
) -> tuple[tuple[str, ...], bool] | None:
    """Extract a canonical 3-item core spine from exact slot history or final inventory."""
    if len(row.slot_items) >= 3:
        clean_slots: list[str] = []
        for raw_id in row.slot_items:
            cid = canonicalize_item_id(raw_id)
            if cid and cid not in clean_slots and catalog.is_completed_legendary(cid):
                clean_slots.append(cid)
            if len(clean_slots) == 3:
                return tuple(clean_slots), True

    # Filter final inventory to completed legendary items
    seen: list[str] = []
    for raw_id in row.final_items:
        cid = canonicalize_item_id(raw_id)
        if cid and cid not in seen and catalog.is_completed_legendary(cid):
            seen.append(cid)
    if len(seen) < 3:
        return None

    # When holding >3 completed items, drop reactive counter items first so the 3-item spine stays core
    pool = list(seen)
    if len(pool) > 3:
        non_reactive = [iid for iid in pool if iid not in REACTIVE_COUNTER_ITEM_IDS]
        if len(non_reactive) >= 3:
            pool = non_reactive

    starter_set = set(starter_hints)
    # Pick top 3 core items by (starter hint, hero item frequency)
    if len(pool) > 3:
        pool.sort(
            key=lambda iid: (
                1 if iid in starter_set else 0,
                1 if iid in EARLY_STARTER_ITEM_IDS else 0,
                hero_item_freq.get(iid, 0),
                iid,
            ),
            reverse=True,
        )
        pool = pool[:3]

    # Deterministically order [slot1, slot2, slot3] by game-mechanics stage
    def _stage_key(iid: str) -> tuple[int, int, int, str]:
        if iid in starter_set:
            stage = 0
            hint_idx = starter_hints.index(iid)
        elif iid in EARLY_STARTER_ITEM_IDS:
            stage = 1
            hint_idx = 0
        elif iid in LATE_CAPSTONE_ITEM_IDS:
            stage = 3
            hint_idx = 0
        else:
            stage = 2
            hint_idx = 0
        return (stage, hint_idx, -hero_item_freq.get(iid, 0), iid)

    pool.sort(key=_stage_key)
    return tuple(pool), False


def _aggregate_heroes_and_augments(
    rows: Sequence[LedgerRow],
    hero_catalog: Mapping[str, Mapping[str, Any]],
    aug_catalog: Mapping[str, Mapping[str, str]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    hero_gw: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    ha_gw: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))

    for row in rows:
        hs = hero_gw[row.hero_id]
        hs[0] += 1
        hs[1] += row.won
        for aid in dict.fromkeys(row.selected_augments):
            if aid in EXCLUDED_MARKER_AUGMENT_IDS:
                continue
            if aug_catalog and aid not in aug_catalog:
                continue
            aslot = ha_gw[row.hero_id][aid]
            aslot[0] += 1
            aslot[1] += row.won

    total_part = max(1, sum(v[0] for v in hero_gw.values()))

    # Rank heroes by empirical-Bayes-smoothed win rate (prior=25 toward 0.50)
    ranked_ids: list[tuple[float, int, str]] = []
    for hid in hero_catalog:
        g, w = hero_gw.get(hid, (0, 0))
        sm_wr = (w + 12.5) / (g + 25.0)
        ranked_ids.append((sm_wr, g, hid))
    ranked_ids.sort(key=lambda x: (-x[0], -x[1], int(x[2]) if x[2].isdigit() else 999999))
    rank_map = {hid: idx + 1 for idx, (_, _, hid) in enumerate(ranked_ids)}

    heroes_json: dict[str, dict[str, Any]] = {}
    for hid, info in sorted(hero_catalog.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 999999):
        g, w = hero_gw.get(hid, (0, 0))
        wr = round(w / g, 6) if g > 0 else 0.5
        heroes_json[hid] = {
            "name": info["name"],
            "title": info["title"],
            "games": g,
            "wins": w,
            "win_rate": wr,
            "pick_rate": round(g / total_part, 6),
            "rank": rank_map.get(hid, len(hero_catalog)),
            "low_sample": g < 30,
        }

    ha_json: dict[str, dict[str, dict[str, Any]]] = {}
    for hid in sorted(hero_catalog.keys(), key=lambda x: int(x) if x.isdigit() else 999999):
        inner: dict[str, dict[str, Any]] = {}
        for aid, (g, w) in sorted(ha_gw.get(hid, {}).items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 999999):
            if g <= 0:
                continue
            inner[aid] = {
                "games": g,
                "wins": w,
                "win_rate": round(w / g, 6),
                "low_sample": g < 15,
            }
        ha_json[hid] = inner

    return heroes_json, ha_json


def _infer_item_style(cid: str, item_tags: Mapping[str, tuple[str, ...]]) -> str:
    tags = set(item_tags.get(cid) or ())
    if "ManaRegen" in tags and "SpellDamage" in tags and cid in {"6617", "6620", "3504", "6616", "6621", "3222", "2065", "4005", "3107"}:
        return "SUPPORT"
    if "SpellDamage" in tags and "Damage" not in tags:
        return "AP"
    if "Damage" in tags or "CriticalStrike" in tags or "AttackSpeed" in tags:
        return "AD"
    if "Armor" in tags or "SpellBlock" in tags or "Health" in tags:
        return "TANK"
    return ""


def _aggregate_equipment_tables(
    rows: Sequence[LedgerRow],
    hero_catalog: Mapping[str, Mapping[str, Any]],
    item_meta: Mapping[str, Mapping[str, Any]],
    item_tags: Mapping[str, tuple[str, ...]],
    catalog: CompletedItemCatalog,
    distortion_augments: frozenset[str],
    starter_hints: Mapping[str, tuple[str, ...]],
) -> dict[str, Any]:
    equip_all_gw: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    equip_clean_gw: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    items_raw_gw: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    items_clean_gw: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    hero_aug_gw: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    hero_aug_item_gw: dict[str, dict[str, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )

    clean_rows_by_hero: dict[str, list[LedgerRow]] = defaultdict(list)

    for row in rows:
        if row.duration_s < 300:
            continue
        hid = row.hero_id
        if hid not in hero_catalog:
            continue

        # Raw table (all participants)
        ea = equip_all_gw[hid]
        ea[0] += 1
        ea[1] += row.won

        completed_seen: list[str] = []
        for raw_iid in (*row.slot_items, *row.final_items):
            cid = canonicalize_item_id(raw_iid)
            if cid and cid not in completed_seen and catalog.is_completed_legendary(cid):
                completed_seen.append(cid)
                slot = items_raw_gw[hid][cid]
                slot[0] += 1
                slot[1] += row.won

        # Augment-item conditioning table (all participants, including 3081 Destiny Weapon)
        unique_augs = [a for a in dict.fromkeys(row.selected_augments) if a not in EXCLUDED_MARKER_AUGMENT_IDS]
        # For 3081 (Destiny Weapon), Riot binds strictly to the player's first completed legendary item;
        # never attribute late-slot % pen or grievous wounds items as a slot-1 Destiny Weapon target.
        destiny_slot1_candidates: list[str] = []
        if "3081" in unique_augs:
            if row.slot_items:
                c0 = canonicalize_item_id(row.slot_items[0])
                if c0 and catalog.is_completed_legendary(c0) and c0 not in DESTINY_FORBIDDEN_SLOT1_IDS:
                    destiny_slot1_candidates = [c0]
            if not destiny_slot1_candidates:
                h_hints_set = set(starter_hints.get(hid, ()))
                eligible_d = [c for c in completed_seen if c not in DESTINY_FORBIDDEN_SLOT1_IDS]
                if eligible_d:
                    # Prefer explicit early/destiny starters (e.g. 2517, 3153, 4646, 3084, 6665, 6621, starter hints)
                    eligible_d.sort(
                        key=lambda c: (
                            0
                            if c in {"2517", "3153", "4646", "3084", "6665", "6621", "6657", "3146", "3032"}
                            else (1 if c in h_hints_set or c in EARLY_STARTER_ITEM_IDS else (3 if c in LATE_CAPSTONE_ITEM_IDS else 2)),
                            c,
                        )
                    )
                    destiny_slot1_candidates = [eligible_d[0]]

        for aid in unique_augs:
            aslot = hero_aug_gw[hid][aid]
            aslot[0] += 1
            aslot[1] += row.won
            target_items = destiny_slot1_candidates if aid == "3081" else completed_seen
            for cid in target_items:
                aislot = hero_aug_item_gw[hid][aid][cid]
                aislot[0] += 1
                aislot[1] += row.won

        # Clean recommendation table (exclude participants holding quest/upgrade distortion augments)
        if any(a in distortion_augments for a in unique_augs):
            continue

        ec = equip_clean_gw[hid]
        ec[0] += 1
        ec[1] += row.won
        clean_rows_by_hero[hid].append(row)
        for cid in completed_seen:
            cslot = items_clean_gw[hid][cid]
            cslot[0] += 1
            cslot[1] += row.won

    # Build equipment_heroes.json & equipment_recommendation_heroes.json
    equip_heroes_json: dict[str, dict[str, Any]] = {}
    equip_rec_heroes_json: dict[str, dict[str, Any]] = {}
    for hid in sorted(hero_catalog.keys(), key=lambda x: int(x) if x.isdigit() else 999999):
        ga, wa = equip_all_gw.get(hid, (0, 0))
        gc, wc = equip_clean_gw.get(hid, (0, 0))
        equip_heroes_json[hid] = {
            "games": ga,
            "wins": wa,
            "win_rate": round(wa / ga, 6) if ga > 0 else 0.5,
            "low_sample": ga < 30,
        }
        equip_rec_heroes_json[hid] = {
            "games": gc,
            "wins": wc,
            "win_rate": round(wc / gc, 6) if gc > 0 else 0.5,
            "low_sample": gc < 30,
        }

    # Build hero_items_raw.json (all observed items) & hero_item_recommendations.json (denoised >=3 games when dense)
    def _serialize_item_map(
        src: Mapping[str, Mapping[str, list[int]]],
        *,
        denoise_min_games: int = 1,
    ) -> dict[str, dict[str, dict[str, Any]]]:
        res: dict[str, dict[str, dict[str, Any]]] = {}
        for hid in sorted(hero_catalog.keys(), key=lambda x: int(x) if x.isdigit() else 999999):
            raw_map = src.get(hid, {})
            dense_cnt = sum(1 for gw in raw_map.values() if gw[0] >= denoise_min_games)
            eff_min = denoise_min_games if dense_cnt >= 12 else 1
            inner: dict[str, dict[str, Any]] = {}
            for cid, (g, w) in sorted(raw_map.items()):
                if g < eff_min:
                    continue
                inner[cid] = {
                    "games": g,
                    "wins": w,
                    "win_rate": round(w / g, 6),
                    "low_sample": g < 15,
                }
            res[hid] = inner
        return res

    items_raw_json = _serialize_item_map(items_raw_gw, denoise_min_games=1)
    items_clean_json = _serialize_item_map(items_clean_gw, denoise_min_games=3)

    # Helper to classify coarse archetype of a 3-item tuple purely from DDragon static stats
    def _tuple_archetype(items_seq: Sequence[str]) -> str:
        ap = ad = tk = 0
        for cid in items_seq:
            tags = set(item_tags.get(cid) or ())
            if "SpellDamage" in tags:
                ap += 1
            if "Damage" in tags or "CriticalStrike" in tags or "AttackSpeed" in tags:
                ad += 1
            if "Armor" in tags or "SpellBlock" in tags or ("Health" in tags and "SpellDamage" not in tags and "Damage" not in tags):
                tk += 1
        if tk >= 2:
            return "TANK"
        if ap >= 2:
            return "AP"
        if ad >= 2:
            return "AD"
        return "MIXED"

    # Build core_builds.json (ordered 3-item core spines per hero, preserving viable archetype diversity)
    core_builds_json: dict[str, list[dict[str, Any]]] = {}
    for hid in sorted(hero_catalog.keys(), key=lambda x: int(x) if x.isdigit() else 999999):
        h_rows = clean_rows_by_hero.get(hid, [])
        freq = {cid: gw[0] for cid, gw in items_clean_gw.get(hid, {}).items()}
        h_hints = starter_hints.get(hid, ())

        tuple_gw: dict[tuple[str, ...], list[Any]] = defaultdict(lambda: [0, 0, False])
        three_item_total = 0
        for row in h_rows:
            extracted = _extract_core_3_tuple(row, catalog, freq, h_hints)
            if extracted is None:
                continue
            seq, is_ord = extracted
            three_item_total += 1
            slot = tuple_gw[seq]
            slot[0] += 1
            slot[1] += row.won
            slot[2] = bool(slot[2] or is_ord)

        denom = max(1, three_item_total)
        entries: list[dict[str, Any]] = []
        min_g = 2 if any(v[0] >= 2 for v in tuple_gw.values()) else 1
        for seq, (g, w, is_ord) in tuple_gw.items():
            if g < min_g:
                continue
            entries.append(
                {
                    "items": list(seq),
                    "ordered": bool(is_ord),
                    "games": g,
                    "wins": w,
                    "win": round(w / g, 6),
                    "pick": round(g / denom, 6),
                    "_arch": _tuple_archetype(seq),
                }
            )
        # Anchor sorting by volume * (0.50 + 0.50 * wilson_lb) so high-volume cores outrank 3-game lucky spikes
        entries.sort(
            key=lambda e: (
                e["games"] >= 3,
                round(e["games"] * (0.50 + 0.50 * _wilson_lower_bound(e["wins"], e["games"])), 6),
                e["games"],
                e["win"],
                e["items"],
            ),
            reverse=True,
        )
        selected_raw: list[dict[str, Any]] = entries[:3]
        if len(entries) > 3:
            seen_archs = {e["_arch"] for e in selected_raw}
            diverse_pick = next(
                (
                    e
                    for e in entries[3:]
                    if e["_arch"] not in seen_archs and e["games"] >= max(3, int(denom * 0.03))
                ),
                None,
            )
            selected_raw.append(diverse_pick if diverse_pick is not None else entries[3])
        selected = [{k: v for k, v in e.items() if not k.startswith("_")} for e in selected_raw]

        # Fallback if a rare hero had no >=3-item clean games: build single spine from top-3 observed items
        if not selected and len(freq) >= 3:
            top3 = sorted(freq.keys(), key=lambda cid: (-freq[cid], cid))[:3]
            g_est = max(1, min(freq[c] for c in top3))
            base_g, base_w = equip_clean_gw.get(hid, (1, 0))
            base_wr = (base_w / base_g) if base_g > 0 else 0.5
            w_est = int(round(g_est * base_wr))
            selected = [
                {
                    "items": top3,
                    "ordered": False,
                    "games": g_est,
                    "wins": w_est,
                    "win": round(w_est / g_est, 6),
                    "pick": round(g_est / max(1, base_g), 6),
                }
            ]
        core_builds_json[hid] = selected

    # Build hero_augment_items.json (with baseline + control counts for augment_item_conditioning)
    hero_aug_items_json: dict[str, dict[str, dict[str, Any]]] = {}
    for hid in sorted(hero_catalog.keys(), key=lambda x: int(x) if x.isdigit() else 999999):
        aug_out: dict[str, dict[str, Any]] = {}
        hero_item_totals = items_raw_gw.get(hid, {})
        for aid, imap in sorted(hero_aug_item_gw.get(hid, {}).items()):
            bl_g, bl_w = hero_aug_gw.get(hid, {}).get(aid, (0, 0))
            if bl_g <= 0:
                continue
            min_pair_g = 1 if aid == "3081" else 2
            entries_ai: list[dict[str, Any]] = []
            for cid, (g, w) in sorted(imap.items()):
                if g < min_pair_g:
                    continue
                tot_g, tot_w = hero_item_totals.get(cid, (g, w))
                ctrl_g = max(0, tot_g - g)
                ctrl_w = max(0, min(ctrl_g, tot_w - w))
                entries_ai.append(
                    {
                        "item": cid,
                        "name": str((item_meta.get(cid) or {}).get("name") or cid),
                        "games": g,
                        "wins": w,
                        "win_rate": round(w / g, 6),
                        "low_sample": g < 15,
                        "control": {
                            "games": ctrl_g,
                            "wins": ctrl_w,
                        },
                        "style": _infer_item_style(cid, item_tags),
                    }
                )
            if entries_ai:
                entries_ai.sort(key=lambda e: (-e["games"], -e["win_rate"], e["item"]))
                aug_out[aid] = {
                    "baseline": {"games": bl_g, "wins": bl_w},
                    "items": entries_ai[:10],
                }
        if aug_out:
            hero_aug_items_json[hid] = aug_out

    return {
        "equipment_heroes.json": equip_heroes_json,
        "equipment_recommendation_heroes.json": equip_rec_heroes_json,
        "hero_items_raw.json": items_raw_json,
        "hero_item_recommendations.json": items_clean_json,
        "core_builds.json": core_builds_json,
        "hero_augment_items.json": hero_aug_items_json,
    }


def _quantile(vals: Sequence[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    pos = max(0.0, min(1.0, q)) * (len(s) - 1)
    lo = int(pos)
    hi = min(len(s) - 1, lo + 1)
    frac = pos - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def build_native_datasets(
    *,
    warehouse_db: Path | str,
    static_dir: Path | str,
    output_datasets_dir: Path | str,
    assets_dir: Path | str | None = None,
    target_patches: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Compile 100% self-owned native datasets from flywheel_warehouse.db into output_datasets_dir."""
    static_root = Path(static_dir)
    out_root = Path(output_datasets_dir)
    assets_root = Path(assets_dir) if assets_dir is not None else None

    rows = load_warehouse_rows_from_sqlite(warehouse_db)
    if not rows:
        raise RuntimeError(f"No valid match rows found in {warehouse_db}")

    hero_catalog = _load_static_hero_catalog(static_root)
    aug_catalog_all, distortion_augments = _load_static_augment_catalog(static_root)
    item_meta, item_tags, item_catalog = _load_static_item_catalog(static_root)
    starter_hints = _load_hero_starter_hints(assets_root)
    default_spells = _build_default_hero_spells(hero_catalog)

    by_patch: dict[str, list[LedgerRow]] = defaultdict(list)
    by_patch_mode: dict[tuple[str, str], list[LedgerRow]] = defaultdict(list)
    for r in rows:
        if not r.patch:
            continue
        by_patch[r.patch].append(r)
        by_patch_mode[(r.patch, r.mode)].append(r)

    patches = sorted(
        (str(p) for p in (target_patches if target_patches is not None else by_patch.keys())),
        reverse=True,
    )
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    index_datasets: list[dict[str, Any]] = []
    latest_payload: dict[str, Any] | None = None
    seq_counter = len(patches) * 2

    def _patch_ver_tuple(p_str: str) -> tuple[int, ...]:
        parts: list[int] = []
        for seg in p_str.split("."):
            if seg.isdigit():
                parts.append(int(seg))
        return tuple(parts) or (0,)

    for patch in patches:
        patch_all_rows = by_patch.get(patch, [])
        if not patch_all_rows:
            continue
        # Strictly include augments actually observed in this patch (e.g. 237 in 16.23, 238 in 16.24)
        patch_obs_augs: set[str] = set()
        for r in patch_all_rows:
            for aid in r.selected_augments:
                if aid and aid not in EXCLUDED_MARKER_AUGMENT_IDS:
                    patch_obs_augs.add(aid)
        aug_catalog = {
            aid: info
            for aid, info in aug_catalog_all.items()
            if aid in patch_obs_augs
        } or aug_catalog_all
        # Pool equipment rows across patches <= current patch (same ARAM item system) to maximize statistical stability
        p_ver = _patch_ver_tuple(patch)
        equip_pool_rows = [r for r in rows if r.patch and _patch_ver_tuple(r.patch) <= p_ver]
        patch_equip = _aggregate_equipment_tables(
            equip_pool_rows,
            hero_catalog,
            item_meta,
            item_tags,
            item_catalog,
            distortion_augments,
            starter_hints,
        )

        # High-band cutoff: top quartile of match_avg_elo within this equipment pool
        patch_match_elos = list({r.match_key: r.match_avg_elo for r in equip_pool_rows if r.match_avg_elo > 0}.values())
        elo_p75 = _quantile(patch_match_elos, 0.75) if patch_match_elos else 2000.0
        patch_high_rows = [r for r in equip_pool_rows if r.match_avg_elo >= elo_p75]
        high_equip = _aggregate_equipment_tables(
            patch_high_rows,
            hero_catalog,
            item_meta,
            item_tags,
            item_catalog,
            distortion_augments,
            starter_hints,
        )

        for mode in ("normal", "first-prismatic"):
            mode_rows = by_patch_mode.get((patch, mode), [])
            if not mode_rows:
                continue

            mode_label = "常规" if mode == "normal" else "活动：首次必棱彩"
            mode_dir = out_root / patch / mode
            mode_dir.mkdir(parents=True, exist_ok=True)

            heroes_json, ha_json = _aggregate_heroes_and_augments(mode_rows, hero_catalog, aug_catalog)

            mode_match_elos = list({r.match_key: r.match_avg_elo for r in mode_rows if r.match_avg_elo > 0}.values())
            mode_p75 = _quantile(mode_match_elos, 0.75) if mode_match_elos else elo_p75
            mode_high_rows = [r for r in mode_rows if r.match_avg_elo >= mode_p75]
            hi_heroes_json, hi_ha_json = _aggregate_heroes_and_augments(mode_high_rows, hero_catalog, aug_catalog)

            files_manifest: dict[str, dict[str, Any]] = {}
            core_payloads: dict[str, Any] = {
                "heroes.json": heroes_json,
                "augments.json": aug_catalog,
                "hero_augments.json": ha_json,
                "hero_spells.json": default_spells,
                "item_metadata.json": item_meta,
                **patch_equip,
            }
            for fname, payload in sorted(core_payloads.items()):
                files_manifest[fname] = _write_json(mode_dir / fname, payload)

            # High-band native flywheel slice
            high_payloads: dict[str, Any] = {
                "bands/high/heroes.json": hi_heroes_json,
                "bands/high/hero_augments.json": hi_ha_json,
                "bands/high/hero_item_recommendations.json": high_equip["hero_item_recommendations.json"],
                "bands/high/hero_items_raw.json": high_equip["hero_items_raw.json"],
                "bands/high/core_builds.json": high_equip["core_builds.json"],
                "bands/high/hero_augment_items.json": high_equip["hero_augment_items.json"],
                "bands/high/equipment_recommendation_heroes.json": high_equip["equipment_recommendation_heroes.json"],
            }
            for rel_f, payload in sorted(high_payloads.items()):
                files_manifest[rel_f] = _write_json(mode_dir / rel_f, payload)

            unique_matches = len({r.match_key for r in mode_rows})
            equip_matches = len({r.match_key for r in equip_pool_rows if r.duration_s >= 300})
            ts_list = [r.played_at_ms for r in mode_rows if r.played_at_ms > 0]
            win_start = (
                datetime.fromtimestamp(min(ts_list) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if ts_list
                else ""
            )
            win_end = (
                datetime.fromtimestamp(max(ts_list) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if ts_list
                else ""
            )

            meta_obj = {
                "schema_version": 1,
                "source": "HexHelper Native Flywheel Warehouse",
                "license": "Proprietary - HexHelper Self-Owned Anonymous Telemetry",
                "patch": patch,
                "mode": mode,
                "mode_label": mode_label,
                "label": f"{patch} 版本 · {mode_label}（自有飞轮统计）",
                "snapshot_at": now_iso,
                "seq": seq_counter,
                "bands": True,
                "high_band_rule": f"HexHelper 自有对局均分 P75 以上（>= {round(mode_p75, 1)}）",
                "matches": {
                    "valid": unique_matches,
                    "equipment_pool_matches": equip_matches,
                },
                "hero_participations": len(mode_rows),
                "heroes": len(heroes_json),
                "window": {
                    "start": win_start,
                    "end": win_end,
                },
                "equipment": {
                    "denominator": "equipment_heroes.json",
                    "recommendation_denominator": "equipment_recommendation_heroes.json",
                    "excluded_augment_ids": sorted(int(x) for x in distortion_augments if x.isdigit()),
                    "minimum_duration_s": 300,
                },
                "notes": [
                    "本数据集完全由 HexHelper 自有匿名脱敏飞轮对局仓与 Riot/腾讯公开静态元数据编译生成。",
                    "海克斯与英雄分模式独立统计；装备与核心三件套汇总同版本满 300 秒有效对局并剔除任务/升装类海克斯干扰。",
                ],
                "files": files_manifest,
            }
            _write_json(mode_dir / "meta.json", meta_obj)

            rel_path = f"{patch}/{mode}"
            desc_entry = {
                "patch": patch,
                "mode": mode,
                "mode_label": mode_label,
                "label": meta_obj["label"],
                "path": rel_path,
                "snapshot_at": now_iso,
                "bands": True,
                "seq": seq_counter,
                "matches": unique_matches,
                "matches_detail": {"valid": unique_matches},
            }
            index_datasets.append(desc_entry)
            if latest_payload is None and mode == "normal":
                latest_payload = {
                    **desc_entry,
                    "files": files_manifest,
                }
            seq_counter -= 1

    if latest_payload is None and index_datasets:
        latest_payload = dict(index_datasets[0])

    index_obj = {
        "schema_version": 1,
        "source": "HexHelper Native Flywheel Warehouse",
        "generated_at": now_iso,
        "datasets": index_datasets,
    }
    _write_json(out_root / "index.json", index_obj)
    if latest_payload is not None:
        _write_json(out_root / "latest.json", latest_payload)

    return {
        "generated_at": now_iso,
        "datasets": index_datasets,
        "output_dir": str(out_root),
    }
