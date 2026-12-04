"""Zero-Qt immutable data structures, stat normalization, and combat rating engine for match recap cards."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

_STAT_KEY_MAP: dict[str, str] = {
    "ad": "ad",
    "attackdamage": "ad",
    "attack_damage": "ad",
    "ap": "ap",
    "abilitypower": "ap",
    "ability_power": "ap",
    "hp": "hp",
    "maxhealth": "hp",
    "max_health": "hp",
    "health": "hp",
    "armor": "armor",
    "arm": "armor",
    "mr": "mr",
    "magicresist": "mr",
    "magic_resist": "mr",
    "spellblock": "mr",
    "ah": "ah",
    "abilityhaste": "ah",
    "ability_haste": "ah",
    "as": "as",
    "attackspeed": "as",
    "attack_speed": "as",
    "ms": "ms",
    "movespeed": "ms",
    "move_speed": "ms",
}

_KDA_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)\s*$")


@dataclass(frozen=True)
class MatchRecapData:
    """Immutable snapshot of a completed ARAM Mayhem match for multi-template rendering & history."""

    hero_id: str
    hero_name: str
    hero_icon_path: str = ""
    won: int = -1  # 1 = 胜利, 0 = 惜败, -1 = 激战局
    kda: str = ""
    duration_s: int = 0
    team_kills: str = ""
    is_first_prismatic: bool = False
    augments: tuple[tuple[str, str], ...] = ()  # (name, rarity) up to 6
    combo_title: str = ""
    combo_completed: bool = False
    item_entries: tuple[tuple[str, str], ...] = ()  # (item_name, icon_path) up to 6
    item_ids: tuple[str, ...] = ()  # parallel raw item IDs for async icon hydration
    ai_highlight: str = ""  # Retained for telemetry/UI compatibility; intentionally not drawn on cards
    dataset_patch: str = "26.23"
    # v2 telemetry & visual fields
    augment_icon_paths: tuple[str, ...] = ()  # parallel local PNG paths for up to 6 augments
    final_stats: dict[str, float] = field(default_factory=dict)
    damage_dealt: int = 0
    damage_share: float = 0.0
    damage_taken: int = 0
    heal_and_shield: int = 0
    gold_earned: int = 0
    kill_participation: float = 0.0
    match_score: float = 0.0
    rating_grade: str = ""
    mvp_badge: str = ""  # "MVP" | "SVP" | ""
    skin_id: int = 0
    skin_name: str = ""
    skin_splash_path: str = ""
    skin_loading_path: str = ""
    skin_center_path: str = ""
    hero_alias: str = ""
    # v1.5.7 local player identity & recap history metadata (never sent to cloud telemetry)
    player_name: str = ""
    game_id: int = 0
    queue_id: int = 0
    played_at_ms: int = 0


def normalize_final_stats(raw_stats: dict[str, float] | None) -> dict[str, float]:
    """Normalize LiveClient or canonical stat dictionaries into {ad, ap, hp, armor, mr, ah, as, ms}."""
    if not isinstance(raw_stats, dict) or not raw_stats:
        return {}
    out: dict[str, float] = {}
    for raw_k, raw_v in raw_stats.items():
        norm_k = _STAT_KEY_MAP.get(str(raw_k or "").strip().lower())
        if not norm_k:
            continue
        try:
            val = float(raw_v)
        except (TypeError, ValueError):
            continue
        if val != val or val < 0.0:
            continue
        out[norm_k] = val
    return out


def _grade_for_score(score: float) -> str:
    if score >= 12.8:
        return "S+"
    if score >= 11.0:
        return "S"
    if score >= 9.5:
        return "A+"
    if score >= 8.0:
        return "A"
    return "B"


def compute_match_rating(
    kda: str | float = "",
    won: int = -1,
    damage_share: float = 0.0,
    damage_taken_share: float = 0.0,
    kp: float = 0.0,
    gold_per_min: float = 0.0,
) -> tuple[float, str, str]:
    """Compute a transparent 0.0-16.0 ARAM Mayhem combat rating."""
    has_kda = False
    kda_ratio = 0.0
    if isinstance(kda, (int, float)):
        v = float(kda)
        if v > 0.0:
            kda_ratio = v
            has_kda = True
    elif isinstance(kda, str) and kda.strip():
        m = _KDA_RE.match(kda)
        if m:
            k, d, a = int(m.group(1)), int(m.group(2)), int(m.group(3))
            has_kda = True
            if d == 0:
                kda_ratio = min(12.0, (k + a) * 0.85) if (k + a) > 0 else 0.0
            else:
                kda_ratio = (k + a) / float(d)

    def _norm_share(val: float) -> float:
        try:
            f = float(val or 0.0)
        except (TypeError, ValueError):
            return 0.0
        if f <= 0.0:
            return 0.0
        return min(1.0, f / 100.0 if f > 1.0 else f)

    dmg_s = _norm_share(damage_share)
    tank_s = _norm_share(damage_taken_share)
    kp_s = _norm_share(kp)
    try:
        gpm = max(0.0, float(gold_per_min or 0.0))
    except (TypeError, ValueError):
        gpm = 0.0

    has_combat = (dmg_s > 0.0) or (tank_s > 0.0) or (kp_s > 0.0) or (gpm > 0.0)
    if not has_kda and not has_combat:
        return 0.0, "", ""

    win_bonus = 0.9 if won == 1 else (-0.2 if won == 0 else 0.0)
    if has_combat:
        kda_pts = min(4.2, kda_ratio * 0.82)
        dmg_pts = min(3.4, max(0.0, dmg_s - 0.10) * 14.0)
        tank_pts = min(2.4, max(0.0, tank_s - 0.15) * 11.0)
        combat_pts = min(4.2, dmg_pts + tank_pts * 0.72)
        kp_pts = min(1.8, max(0.0, kp_s - 0.35) * 4.0)
        gpm_pts = min(1.0, max(0.0, (gpm - 750.0) / 550.0))
        raw_score = 4.4 + kda_pts + combat_pts + kp_pts + gpm_pts + win_bonus
    else:
        raw_score = 5.4 + min(5.6, kda_ratio * 1.05) + (1.2 if won == 1 else (-0.3 if won == 0 else 0.0))

    score = round(max(1.0, min(16.0, raw_score)), 1)
    grade = _grade_for_score(score)
    if won == 1 and score >= 12.8:
        badge = "MVP"
    elif won == 0 and score >= 12.0:
        badge = "SVP"
    else:
        badge = ""
    return score, grade, badge


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool):
        return default
    try:
        f = float(val)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


def match_recap_to_dict(data: MatchRecapData) -> dict[str, Any]:
    """Serialize MatchRecapData into a plain JSON-safe dictionary."""
    return {
        "hero_id": str(data.hero_id or ""),
        "hero_name": str(data.hero_name or ""),
        "hero_icon_path": str(data.hero_icon_path or ""),
        "won": int(data.won),
        "kda": str(data.kda or ""),
        "duration_s": max(0, int(data.duration_s or 0)),
        "team_kills": str(data.team_kills or ""),
        "is_first_prismatic": bool(data.is_first_prismatic),
        "augments": [[str(n), str(r)] for n, r in (data.augments or ())[:6]],
        "combo_title": str(data.combo_title or ""),
        "combo_completed": bool(data.combo_completed),
        "item_entries": [[str(n), str(p)] for n, p in (data.item_entries or ())[:6]],
        "item_ids": [str(x) for x in (data.item_ids or ())[:6]],
        "ai_highlight": str(data.ai_highlight or ""),
        "dataset_patch": str(data.dataset_patch or "26.23"),
        "augment_icon_paths": [str(x) for x in (data.augment_icon_paths or ())[:6]],
        "final_stats": {str(k): _safe_float(v) for k, v in (data.final_stats or {}).items()},
        "damage_dealt": max(0, int(data.damage_dealt or 0)),
        "damage_share": _safe_float(data.damage_share, 0.0),
        "damage_taken": max(0, int(data.damage_taken or 0)),
        "heal_and_shield": max(0, int(data.heal_and_shield or 0)),
        "gold_earned": max(0, int(data.gold_earned or 0)),
        "kill_participation": _safe_float(data.kill_participation, 0.0),
        "match_score": _safe_float(data.match_score, 0.0),
        "rating_grade": str(data.rating_grade or ""),
        "mvp_badge": str(data.mvp_badge or ""),
        "skin_id": max(0, int(data.skin_id or 0)),
        "skin_name": str(data.skin_name or ""),
        "skin_splash_path": str(data.skin_splash_path or ""),
        "skin_loading_path": str(data.skin_loading_path or ""),
        "skin_center_path": str(data.skin_center_path or ""),
        "hero_alias": str(data.hero_alias or ""),
        "player_name": str(data.player_name or ""),
        "game_id": max(0, int(data.game_id or 0)),
        "queue_id": max(0, int(data.queue_id or 0)),
        "played_at_ms": max(0, int(data.played_at_ms or 0)),
    }


def match_recap_from_dict(raw: Any) -> MatchRecapData | None:
    """Deserialize a JSON dictionary into MatchRecapData with full defensive validation."""
    if not isinstance(raw, dict):
        return None
    augs: list[tuple[str, str]] = []
    for row in raw.get("augments") or ():
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            augs.append((str(row[0] or ""), str(row[1] or "silver")))
    items: list[tuple[str, str]] = []
    for row in raw.get("item_entries") or ():
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            items.append((str(row[0] or ""), str(row[1] or "")))
    won_raw = _safe_int(raw.get("won"), -1)
    won = won_raw if won_raw in (-1, 0, 1) else -1
    return MatchRecapData(
        hero_id=str(raw.get("hero_id") or ""),
        hero_name=str(raw.get("hero_name") or ""),
        hero_icon_path=str(raw.get("hero_icon_path") or ""),
        won=won,
        kda=str(raw.get("kda") or ""),
        duration_s=max(0, _safe_int(raw.get("duration_s"), 0)),
        team_kills=str(raw.get("team_kills") or ""),
        is_first_prismatic=bool(raw.get("is_first_prismatic", False)),
        augments=tuple(augs[:6]),
        combo_title=str(raw.get("combo_title") or ""),
        combo_completed=bool(raw.get("combo_completed", False)),
        item_entries=tuple(items[:6]),
        item_ids=tuple(str(x or "") for x in (raw.get("item_ids") or ())[:6]),
        ai_highlight=str(raw.get("ai_highlight") or ""),
        dataset_patch=str(raw.get("dataset_patch") or "26.23"),
        augment_icon_paths=tuple(str(x or "") for x in (raw.get("augment_icon_paths") or ())[:6]),
        final_stats=normalize_final_stats(raw.get("final_stats")),
        damage_dealt=max(0, _safe_int(raw.get("damage_dealt"), 0)),
        damage_share=max(0.0, min(1.0, _safe_float(raw.get("damage_share"), 0.0))),
        damage_taken=max(0, _safe_int(raw.get("damage_taken"), 0)),
        heal_and_shield=max(0, _safe_int(raw.get("heal_and_shield"), 0)),
        gold_earned=max(0, _safe_int(raw.get("gold_earned"), 0)),
        kill_participation=max(0.0, min(1.0, _safe_float(raw.get("kill_participation"), 0.0))),
        match_score=max(0.0, min(16.0, _safe_float(raw.get("match_score"), 0.0))),
        rating_grade=str(raw.get("rating_grade") or ""),
        mvp_badge=str(raw.get("mvp_badge") or ""),
        skin_id=max(0, _safe_int(raw.get("skin_id"), 0)),
        skin_name=str(raw.get("skin_name") or ""),
        skin_splash_path=str(raw.get("skin_splash_path") or ""),
        skin_loading_path=str(raw.get("skin_loading_path") or ""),
        skin_center_path=str(raw.get("skin_center_path") or ""),
        hero_alias=str(raw.get("hero_alias") or ""),
        player_name=str(raw.get("player_name") or ""),
        game_id=max(0, _safe_int(raw.get("game_id"), 0)),
        queue_id=max(0, _safe_int(raw.get("queue_id"), 0)),
        played_at_ms=max(0, _safe_int(raw.get("played_at_ms"), 0)),
    )


@dataclass(frozen=True)
class StatCellSpec:
    full_label: str
    short_label: str
    value: str
    highlighted: bool


@dataclass(frozen=True)
class CombatSummarySpec:
    has_dmg: bool
    headline_label: str
    headline_val: str
    right_tag: str
    fill_ratio: float
    is_carry: bool
    cells: tuple[tuple[str, str, str], ...]  # (label, value, color_role: 'cream'|'cyan'|'gold'|'muted')


_STAT_DISPLAY_SPECS: tuple[tuple[str, str, str, float], ...] = (
    ("ad", "攻击", "AD", 450.0),
    ("ap", "法强", "AP", 750.0),
    ("hp", "生命", "HP", 8000.0),
    ("ah", "急速", "AH", 140.0),
    ("armor", "护甲", "ARM", 300.0),
    ("mr", "魔抗", "MR", 220.0),
    ("as", "攻速", "AS", 2.5),
    ("ms", "移速", "MS", 520.0),
)
_TEAM_KILLS_RE = re.compile(r"^\s*(\d+)\s*[:\-/]\s*(\d+)\s*$")


def normalize_rarity(rarity: str) -> str:
    raw = (rarity or "").strip().lower()
    if raw in ("prismatic", "prism", "棱彩", "彩色", "彩"):
        return "prismatic"
    if raw in ("gold", "golden", "黄金", "金"):
        return "gold"
    return "silver"


def format_duration(duration_s: int) -> str:
    sec = max(0, int(duration_s or 0))
    if sec <= 0:
        return ""
    mins, rem = divmod(sec, 60)
    return f"{mins:02d}:{rem:02d}"


def format_cn_metric(value: int) -> str:
    v = max(0, int(value or 0))
    if v <= 0:
        return "--"
    if v >= 10_000:
        return f"{v / 10_000.0:.1f}万"
    return f"{v:,}"


def format_gold_k(value: int) -> str:
    v = max(0, int(value or 0))
    if v <= 0:
        return "--"
    if v >= 1000:
        return f"{v / 1000.0:.1f}K"
    return str(v)


def format_stat_value(key: str, val: float) -> str:
    if key == "as":
        return f"{val:.2f}"
    iv = int(round(val))
    if key == "hp" and iv >= 1000:
        return f"{iv:,}"
    return str(iv)


def parse_kda(kda: str) -> tuple[str, str, str, str] | None:
    m = _KDA_RE.match(kda or "")
    if not m:
        return None
    k_str, d_str, a_str = m.group(1), m.group(2), m.group(3)
    k, d, a = int(k_str), int(d_str), int(a_str)
    if d == 0:
        ratio = "PERFECT" if (k + a) > 0 else "0.0 KDA"
    else:
        ratio = f"{(k + a) / d:.1f} KDA"
    return k_str, d_str, a_str, ratio


def derive_kill_participation(data: MatchRecapData) -> float:
    kp = float(data.kill_participation or 0.0)
    if kp > 0.0:
        return min(1.0, kp / 100.0 if kp > 1.0 else kp)
    m_kda = _KDA_RE.match(data.kda or "")
    m_tk = _TEAM_KILLS_RE.match(data.team_kills or "")
    if m_kda and m_tk:
        k, _d, a = int(m_kda.group(1)), int(m_kda.group(2)), int(m_kda.group(3))
        my_team_k = int(m_tk.group(1))
        if my_team_k > 0:
            return min(1.0, (k + a) / float(my_team_k))
    return 0.0


def resolve_rating(data: MatchRecapData) -> tuple[float, str, str]:
    """Resolve explicit or auto-computed (score, grade, badge) for header rendering."""
    if float(data.match_score or 0.0) > 0.0:
        sc = round(max(0.1, min(16.0, float(data.match_score))), 1)
        grade = (data.rating_grade or "").strip() or _grade_for_score(sc)
        badge = (data.mvp_badge or "").strip().upper()
        if badge not in ("MVP", "SVP"):
            badge = ""
        return sc, grade, badge

    kp_eff = derive_kill_participation(data)
    gpm = (
        (float(data.gold_earned) / (float(data.duration_s) / 60.0))
        if (data.gold_earned > 0 and data.duration_s >= 60)
        else 0.0
    )
    sc, grade, badge = compute_match_rating(
        kda=data.kda,
        won=data.won,
        damage_share=data.damage_share,
        damage_taken_share=0.0,
        kp=kp_eff,
        gold_per_min=gpm,
    )
    if (data.rating_grade or "").strip():
        grade = data.rating_grade.strip()
    if (data.mvp_badge or "").strip():
        b_raw = data.mvp_badge.strip().upper()
        badge = b_raw if b_raw in ("MVP", "SVP") else ""
    return sc, grade, badge


def visible_skin_name(data: MatchRecapData) -> str:
    s = (data.skin_name or "").strip()
    if not s or s.lower() == "default" or s == (data.hero_name or "").strip():
        return ""
    return s


def hero_display_name(data: MatchRecapData) -> str:
    return (data.hero_name or data.hero_id or "未知英雄").strip()


def hero_code_and_watermark(data: MatchRecapData) -> tuple[str, str]:
    hid_raw = (data.hero_id or "").strip()
    hero_code = hid_raw.zfill(3) if hid_raw.isdigit() else ((hid_raw.upper() or "HEX")[:6])
    skin_part = str(int(data.skin_id)) if int(data.skin_id or 0) > 0 else "BASE"
    file_tag = f"FILE // {hero_code}-{skin_part}"
    alias_clean = (data.hero_alias or "").strip().upper()
    if not alias_clean and hid_raw.isascii() and hid_raw and not hid_raw.isdigit():
        alias_clean = hid_raw.upper()
    watermark = alias_clean or "ARAM MAYHEM"
    return file_tag, watermark


def meta_parts(data: MatchRecapData, *, include_patch: bool = True) -> list[str]:
    parts: list[str] = []
    tk = (data.team_kills or "").strip()
    if tk:
        parts.append(f"人头 {tk}")
    dur = format_duration(data.duration_s)
    if dur:
        parts.append(dur)
    if include_patch:
        patch = (data.dataset_patch or "26.23").strip()
        parts.append(f"PATCH {patch}")
    return parts


def prepare_stat_items(data: MatchRecapData) -> tuple[bool, list[StatCellSpec]]:
    norm = normalize_final_stats(data.final_stats)
    out: list[StatCellSpec] = []
    for key, zh_lbl, en_lbl, mayhem_th in _STAT_DISPLAY_SPECS:
        if key in norm and norm[key] > 0.0:
            val = norm[key]
            out.append(
                StatCellSpec(
                    full_label=f"{zh_lbl} {en_lbl}",
                    short_label=en_lbl,
                    value=format_stat_value(key, val),
                    highlighted=val >= mayhem_th,
                )
            )
    if out:
        return True, out[:8]

    prism_c = sum(1 for _, r in data.augments[:6] if normalize_rarity(r) == "prismatic")
    gold_c = sum(1 for _, r in data.augments[:6] if normalize_rarity(r) == "gold")
    silv_c = sum(1 for _, r in data.augments[:6] if normalize_rarity(r) == "silver")
    aug_desc = "·".join(
        part
        for part in (
            f"{prism_c}棱彩" if prism_c else "",
            f"{gold_c}黄金" if gold_c else "",
            f"{silv_c}白银" if silv_c else "",
        )
        if part
    ) or "暂无强化"
    parsed_kda = parse_kda(data.kda)
    kda_ratio_s = parsed_kda[3] if parsed_kda else (data.kda or "--")
    item_cnt = len(data.item_entries[:6])
    build_desc = f"{item_cnt}/6 满神装" if item_cnt >= 6 else (f"{item_cnt} 件出装" if item_cnt else "待采集")
    mode_desc = "首棱彩局" if data.is_first_prismatic else ("体系成型" if data.combo_completed else "海克斯大乱斗")
    kda_hi = bool(parsed_kda and (parsed_kda[3] == "PERFECT" or float(parsed_kda[3].split()[0]) >= 5.0))
    fallback = [
        StatCellSpec("KDA 效率", "KDA", kda_ratio_s, kda_hi),
        StatCellSpec("海克斯品质", "品质", aug_desc, prism_c >= 2),
        StatCellSpec("终局出装", "出装", build_desc, item_cnt >= 6),
        StatCellSpec("对局特征", "模式", mode_desc, data.combo_completed or data.is_first_prismatic),
    ]
    return False, fallback


def prepare_combat_summary(data: MatchRecapData) -> CombatSummarySpec:
    raw_share = float(data.damage_share or 0.0)
    dmg_share = min(1.0, raw_share / 100.0 if raw_share > 1.0 else max(0.0, raw_share))
    kp_val = derive_kill_participation(data)
    has_dmg = int(data.damage_dealt or 0) > 0 or dmg_share > 0.0

    if has_dmg:
        dmg_txt = format_cn_metric(data.damage_dealt)
        share_pct = int(round(dmg_share * 100.0))
        is_carry = share_pct >= 30
        right_tag = f"占比 {share_pct}%" if share_pct > 0 else "已统计"
        fill_ratio = max(0.08, min(1.0, dmg_share * 2.2)) if dmg_share > 0.0 else 0.55
        hl_label, hl_val = "对英雄输出", dmg_txt
    else:
        kp_pct = int(round(kp_val * 100.0))
        is_carry = False
        hl_label = "团战参与率"
        hl_val = f"{kp_pct}%" if kp_pct > 0 else "同步完成"
        score_v, grade_v, _ = resolve_rating(data)
        right_tag = f"战力 {grade_v} · {score_v:.1f}" if score_v > 0.0 else "基础战绩"
        fill_ratio = max(
            0.18,
            min(1.0, kp_val if kp_val > 0.0 else (score_v / 16.0 if score_v > 0.0 else 0.45)),
        )

    kp_disp = f"{int(round(kp_val * 100.0))}%" if kp_val > 0.0 else "--"
    has_any_eog = any(
        int(v or 0) > 0 for v in (data.damage_taken, data.heal_and_shield, data.gold_earned, data.damage_dealt)
    )
    if has_any_eog:
        cells = (
            ("承受伤害", format_cn_metric(data.damage_taken), "ink"),
            ("治疗护盾", format_cn_metric(data.heal_and_shield), "cyan"),
            ("参团率 KP", kp_disp, "cream" if kp_val >= 0.70 else "ink"),
            ("全场经济", format_gold_k(data.gold_earned), "gold"),
        )
    else:
        parsed_k = parse_kda(data.kda)
        dur_s = format_duration(data.duration_s) or "--"
        cells = (
            ("击杀", parsed_k[0] if parsed_k else "--", "cream"),
            ("助攻", parsed_k[2] if parsed_k else "--", "cyan"),
            ("参团率 KP", kp_disp, "gold"),
            ("对局时长", dur_s, "ink"),
        )
    return CombatSummarySpec(
        has_dmg=has_dmg,
        headline_label=hl_label,
        headline_val=hl_val,
        right_tag=right_tag,
        fill_ratio=fill_ratio,
        is_carry=is_carry,
        cells=cells,
    )
