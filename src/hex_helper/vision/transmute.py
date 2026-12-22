"""Secondary OCR resolver for Transmute / Random-Grant augments (质变：黄金阶 / 质变：棱彩阶 / 质变：混沌 / 潘朵拉的盒子).

Uses 3 read-only visual channels (100% ACE-safe, zero memory hooks):
1. Bottom-left in-game chat system notification (`获得了 ...` / `质变 ...`)
2. Center / upper-center screen reveal toast / card popup right after picker closes
3. Live cursor hover-tooltip auto-capture (when the player hovers over the newly rolled augment icon on HUD or Tab)
"""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from hex_helper.data.locale_pack import get_transmute_cues, normalize_client_locale, t2s_normalize
from hex_helper.data.provider import AugmentInfo
from hex_helper.vision.capture import WindowRect
from hex_helper.vision.detector import filter_excluded_lines
from hex_helper.vision.matcher import AugmentMatcher, normalize_ocr_text
from hex_helper.vision.ocr_winrt import OcrLine, WinRtOcrEngine


@dataclass(frozen=True)
class TransmuteSpec:
    augment_id: str
    name: str
    expected_count: int  # 0 = dynamic (replaces_all -> prior augment count)
    target_rarity: str | None  # "silver" | "gold" | "prismatic" | None (any)
    replaces_all: bool = False


TRANSMUTE_SPECS: dict[str, TransmuteSpec] = {
    "1237": TransmuteSpec("1237", "质变：黄金阶", expected_count=1, target_rarity="gold", replaces_all=False),
    "1238": TransmuteSpec("1238", "质变：棱彩阶", expected_count=1, target_rarity="prismatic", replaces_all=False),
    "1243": TransmuteSpec("1243", "质变：混沌", expected_count=2, target_rarity=None, replaces_all=False),
    "12317": TransmuteSpec("12317", "潘朵拉的盒子", expected_count=0, target_rarity=None, replaces_all=True),
}

# Augments that can never be the final rolled target of a transmute secondary scan
NON_TARGET_AUGMENT_IDS: frozenset[str] = frozenset(
    {
        "1237",   # 质变：黄金阶
        "1238",   # 质变：棱彩阶
        "1243",   # 质变：混沌
        "12317",  # 潘朵拉的盒子
        "1402",   # 属性叠属性叠属性！
        "1403",   # 属性叠属性！
        "1404",   # 属性！
    }
)

_CHAT_STRONG_CUES: tuple[str, ...] = ("获得", "质变", "变成", "转化", "强化符文", "随机获得")
_BRACKET_RE = re.compile(r"[【\[「《〖]([^】\]」》〗]{1,20})[】\]」》〗]")
_AFTER_CUE_RE = re.compile(r"(?:获得了?|质变为|质变|变成了?|转化为|强化符文[:：]?)\s*[:：\-—>]*\s*(.+)")
_NON_AUGMENT_TOOLTIP_CUES: tuple[str, ...] = (
    "点击以购买",
    "出售价格",
    "法力消耗",
    "生命值消耗",
    "能量消耗",
    "合成路线",
    "唯一被动",
)
_RARITY_LABELS: tuple[str, ...] = ("棱彩阶", "黄金阶", "白银阶", "棱彩", "黄金", "白银", "强化符文")
_WS_RE = re.compile(r"\s+")


def _compact_ws(text: str) -> str:
    """Windows WinRT zh-Hans-CN OCR inserts spaces between CJK glyphs; collapse them before cue matching."""
    return _WS_RE.sub("", str(text or ""))


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def get_cursor_pos() -> tuple[int, int] | None:
    try:
        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def _classify_cursor_zone_with_rel(
    cursor_pos: tuple[int, int] | None,
    game_rect: WindowRect | None,
    frame_width: int = 0,
    frame_height: int = 0,
) -> tuple[str, float | None, float | None]:
    """Classify screen cursor coordinates into ('bottom_hud' | 'tab_zone' | 'other', x_rel, y_rel)."""
    if cursor_pos is None or game_rect is None:
        return "other", None, None
    cx_scr, cy_scr = cursor_pos
    if not (
        game_rect.left <= cx_scr <= game_rect.right
        and game_rect.top <= cy_scr <= game_rect.bottom
    ):
        return "other", None, None
    fw = frame_width if frame_width > 0 else max(1, game_rect.width)
    fh = frame_height if frame_height > 0 else max(1, game_rect.height)
    rx = cx_scr - game_rect.left
    ry = cy_scr - game_rect.top
    x_rel = rx / max(1, fw)
    y_rel = ry / max(1, fh)
    if (0.14 <= x_rel <= 0.86) and (y_rel >= 0.72):
        return "bottom_hud", round(x_rel, 4), round(y_rel, 4)
    if (0.12 <= x_rel <= 0.88) and (0.16 <= y_rel < 0.72):
        return "tab_zone", round(x_rel, 4), round(y_rel, 4)
    return "other", round(x_rel, 4), round(y_rel, 4)


def classify_cursor_zone(
    cursor_pos: tuple[int, int] | None,
    game_rect: WindowRect | None,
    frame_width: int = 0,
    frame_height: int = 0,
) -> str:
    """Classify screen cursor position into 'bottom_hud' | 'tab_zone' | 'other'."""
    zone, _, _ = _classify_cursor_zone_with_rel(cursor_pos, game_rect, frame_width, frame_height)
    return zone


def is_transmute_augment(augment_id: str) -> bool:
    return str(augment_id) in TRANSMUTE_SPECS


def get_transmute_spec(augment_id: str) -> TransmuteSpec | None:
    return TRANSMUTE_SPECS.get(str(augment_id))


@dataclass
class PendingTransmute:
    source_augment_id: str
    source_name: str
    expected_count: int
    target_rarity: str | None
    started_mono: float
    replaces_all: bool = False
    resolved_ids: list[str] = field(default_factory=list)
    excluded_fading_ids: tuple[str, ...] = ()
    placeholder_replaced: bool = False
    partial_coach_fired: bool = False

    @property
    def remaining_count(self) -> int:
        return max(0, self.expected_count - len(self.resolved_ids))


@dataclass(frozen=True)
class ResolvedTransmuteHit:
    augment: AugmentInfo
    confidence: float
    channel: str  # "chat" | "reveal_banner" | "hover_tooltip" | "hud_hover_sync"
    raw_text: str
    cursor_zone: str = "other"  # "bottom_hud" | "tab_zone" | "other"


class TransmuteRevealWatcher:
    """Multi-channel WinRT OCR watcher that resolves what augment(s) rolled from a Transmute pick."""

    ACTIVE_REVEAL_WINDOW_S = 12.0
    FAST_CHAT_FIRST_WINDOW_S = 1.2
    FADING_PICKER_GRACE_S = 1.8
    HOVER_POLL_INTERVAL_S = 0.55

    def __init__(
        self,
        ocr_engine: WinRtOcrEngine,
        augments: list[AugmentInfo],
        *,
        client_locale: str = "zh_cn",
        use_t2s: bool = False,
    ) -> None:
        self.ocr = ocr_engine
        self._client_locale = normalize_client_locale(client_locale)
        self._use_t2s = bool(use_t2s)
        self._cues = get_transmute_cues(self._client_locale)
        self._all_augments: list[AugmentInfo] = []
        self._votes: dict[str, list[float]] = {}
        self._last_hover_thumb: np.ndarray | None = None
        self._last_hover_cursor: tuple[int, int] | None = None
        self._last_hover_scan_mono: float = 0.0
        self._passive_last_cursor: tuple[int, int] | None = None
        self._passive_steady_since: float = 0.0
        self._passive_last_scan_mono: float = 0.0
        self._passive_last_thumb: np.ndarray | None = None
        self._passive_tab_pending_id: str = ""
        self._passive_tab_pending_mono: float = 0.0
        self._last_trace_diagnostics: dict[str, Any] = {}
        self.update_catalog(augments)

    def set_locale(self, client_locale: str, *, use_t2s: bool | None = None) -> None:
        self._client_locale = normalize_client_locale(client_locale)
        self._cues = get_transmute_cues(self._client_locale)
        if use_t2s is not None:
            self._use_t2s = bool(use_t2s)
        self._votes.clear()
        self._passive_tab_pending_id = ""

    def update_catalog(self, augments: list[AugmentInfo]) -> None:
        self._all_augments = list(augments)

    def reset(self) -> None:
        self._votes.clear()
        self._last_hover_thumb = None
        self._last_hover_cursor = None
        self._last_hover_scan_mono = 0.0
        self._passive_last_cursor = None
        self._passive_steady_since = 0.0
        self._passive_last_scan_mono = 0.0
        self._passive_last_thumb = None
        self._passive_tab_pending_id = ""
        self._passive_tab_pending_mono = 0.0
        self._last_trace_diagnostics = {}

    def last_trace_diagnostics(self) -> dict[str, Any]:
        """Return a shallow copy of the latest privacy-safe channel/cursor_zone trace diagnostics (never stores chat OCR text)."""
        return dict(self._last_trace_diagnostics)

    def _allowed_candidates(
        self,
        pending: PendingTransmute,
        already_owned_ids: set[str],
        now_mono: float,
    ) -> list[AugmentInfo]:
        elapsed = now_mono - pending.started_mono
        blocked = set(NON_TARGET_AUGMENT_IDS) | set(pending.resolved_ids)
        if not pending.replaces_all:
            blocked |= set(already_owned_ids)
        if elapsed <= self.FADING_PICKER_GRACE_S:
            blocked |= set(pending.excluded_fading_ids)

        out: list[AugmentInfo] = []
        for aug in self._all_augments:
            if aug.augment_id in blocked:
                continue
            if pending.target_rarity and aug.rarity != pending.target_rarity:
                continue
            out.append(aug)
        return out

    def _record_vote(self, aug_id: str, now_mono: float, needed: int = 2, window_s: float = 4.0) -> bool:
        hist = [ts for ts in self._votes.get(aug_id, []) if (now_mono - ts) <= window_s]
        hist.append(now_mono)
        self._votes[aug_id] = hist
        return len(hist) >= needed

    def _infer_rarity_hint(self, lines: list[OcrLine]) -> str | None:
        joined = "".join(_compact_ws(l.text) for l in lines)
        joined_t2s = t2s_normalize(joined)
        cues = getattr(self, "_cues", None) or get_transmute_cues("zh_cn")
        for cue in cues.prismatic_cues:
            if cue in joined or t2s_normalize(cue) in joined_t2s:
                return "prismatic"
        for cue in cues.gold_cues:
            if cue in joined or t2s_normalize(cue) in joined_t2s:
                return "gold"
        for cue in cues.silver_cues:
            if cue in joined or t2s_normalize(cue) in joined_t2s:
                return "silver"
        return None

    @staticmethod
    def _strict_match_title(
        matcher: AugmentMatcher,
        text: str,
        *,
        rarity_hint: str | None = None,
        allow_fuzzy_3plus: bool = True,
        has_strong_context: bool = False,
        allow_single_char_bracket: bool = False,
    ) -> tuple[AugmentInfo, float] | None:
        use_t2s = bool(getattr(matcher, "use_t2s", False))
        norm = normalize_ocr_text(text, use_t2s=use_t2s)
        if not norm:
            return None
        if len(norm) == 1:
            if isinstance(matcher, AugmentMatcher) or allow_single_char_bracket:
                res = matcher.match_line(
                    text,
                    rarity_hint=rarity_hint,
                    min_score=0.95,
                    allow_single_char_bracket=allow_single_char_bracket,
                )
            else:
                res = matcher.match_line(text, rarity_hint=rarity_hint, min_score=0.95)
            if res is None:
                return None
            cand_norm = normalize_ocr_text(res.augment.name, use_t2s=use_t2s)
            return (res.augment, 1.0) if norm == cand_norm else None
        query_min = 0.67 if (allow_fuzzy_3plus and has_strong_context) else 0.86
        res = matcher.match_line(text, rarity_hint=rarity_hint, min_score=query_min)
        if res is None:
            return None
        cand_norm = normalize_ocr_text(res.augment.name, use_t2s=use_t2s)
        if len(cand_norm) <= 2:
            # Short 2-char names (e.g. 残忍/冰寒/大腕/力量) require exact match to prevent false positives
            if norm == cand_norm:
                return res.augment, 1.0
            return None
        if norm == cand_norm:
            return res.augment, 1.0
        if allow_fuzzy_3plus and len(norm) <= len(cand_norm) + 4 and res.score >= 0.90:
            return res.augment, res.score
        if (
            allow_fuzzy_3plus
            and has_strong_context
            and len(cand_norm) >= 4
            and abs(len(norm) - len(cand_norm)) <= 2
            and res.score >= 0.68
        ):
            # Tolerates a 1-glyph WinRT OCR misread on a 4+ char title (e.g. 炼狱导冒 -> 炼狱导管 = 0.6975)
            # ONLY when backed by strong structural context (tooltip desc/rarity below or chat/banner grant cue).
            return res.augment, res.score
        return None

    def _has_supporting_desc_below(self, title_line: OcrLine, all_lines: list[OcrLine]) -> bool:
        """Check whether a multi-character description or rarity line sits directly below a title line."""
        cues = getattr(self, "_cues", None) or get_transmute_cues("zh_cn")
        use_t2s = bool(getattr(self, "_use_t2s", False))
        for other in all_lines:
            if other is title_line:
                continue
            dy = other.y - title_line.y
            if 10.0 <= dy <= 190.0 and abs(other.cx - title_line.cx) <= 240.0:
                compact_o = _compact_ws(other.text)
                compact_o_t2s = t2s_normalize(compact_o)
                norm_o = normalize_ocr_text(compact_o, use_t2s=use_t2s)
                if len(norm_o) >= 6 or any(
                    rl in compact_o or t2s_normalize(rl) in compact_o_t2s for rl in cues.rarity_labels
                ):
                    return True
        return False

    @staticmethod
    def _is_chat_noise_line(line_text: str, cues: Any) -> bool:
        """Return True for battle-event or player-chat lines that should not consume follow-up budget."""
        compact = _compact_ws(line_text)
        if not compact:
            return False
        compact_t2s = t2s_normalize(compact)
        strong_cues = (
            getattr(cues, "chat_strong_cues", _CHAT_STRONG_CUES)
            if cues is not None
            else _CHAT_STRONG_CUES
        )
        if any(c in compact or t2s_normalize(c) in compact_t2s for c in strong_cues):
            return False
        non_aug_cues = (
            getattr(cues, "non_augment_tooltip_cues", _NON_AUGMENT_TOOLTIP_CUES)
            if cues is not None
            else _NON_AUGMENT_TOOLTIP_CUES
        )
        if any(bad in compact or t2s_normalize(bad) in compact_t2s for bad in non_aug_cues):
            return True
        if any(ev in compact or ev in compact_t2s for ev in ("击杀了", "摧毁了", "购买了", "发起了", "投降")):
            return True
        if any(tag in compact or tag in compact_t2s for tag in ("[全队]", "[所有人]", "[队伍]", "[私聊]")):
            return True
        head = compact[:12]
        if (":" in head or "：" in head) and not any(
            kw in compact or kw in compact_t2s for kw in ("质变", "升级", "系统", "符文")
        ):
            return True
        return False

    def _scan_chat_lines(
        self,
        lines: list[OcrLine],
        candidates: list[AugmentInfo],
        matcher: AugmentMatcher,
        pending: PendingTransmute,
        now_mono: float,
    ) -> list[ResolvedTransmuteHit]:
        hits: list[ResolvedTransmuteHit] = []
        found_ids: set[str] = set()
        use_t2s = bool(getattr(self, "_use_t2s", False))
        cues = getattr(self, "_cues", None) or get_transmute_cues("zh_cn")
        src_norm = normalize_ocr_text(pending.source_name, use_t2s=use_t2s)
        # Sort longest candidate names first so substring extraction prefers exact full names (e.g. 珠光护手 vs 护手)
        cand_by_len = sorted(
            ((aug, normalize_ocr_text(aug.name, use_t2s=use_t2s)) for aug in candidates),
            key=lambda x: len(x[1]),
            reverse=True,
        )

        def _match_bracket_tokens(text_to_scan: str, *, has_strong_context: bool) -> tuple[int, list[str]]:
            matched_cnt = 0
            matched_norms: list[str] = []
            needed = 1 if has_strong_context else 2
            for tok in _BRACKET_RE.findall(text_to_scan):
                m = self._strict_match_title(
                    matcher,
                    tok,
                    rarity_hint=pending.target_rarity,
                    has_strong_context=has_strong_context,
                    allow_single_char_bracket=True,
                )
                if m is not None and m[0].augment_id not in found_ids:
                    if self._record_vote(m[0].augment_id, now_mono, needed=needed):
                        found_ids.add(m[0].augment_id)
                        # Privacy redline: never persist raw chat OCR text
                        hits.append(ResolvedTransmuteHit(m[0], m[1], "chat", "", cursor_zone="other"))
                        matched_cnt += 1
                        matched_norms.append(normalize_ocr_text(m[0].name, use_t2s=use_t2s))
                        if len(hits) >= pending.remaining_count:
                            break
            return matched_cnt, matched_norms

        def _match_segment(
            seg_text: str,
            *,
            excluded_norms: list[str] | tuple[str, ...] = (),
        ) -> tuple[int, list[str], str]:
            orig_norm = normalize_ocr_text(seg_text, use_t2s=use_t2s)
            remaining_seg = orig_norm
            if src_norm:
                remaining_seg = remaining_seg.replace(src_norm, "")
            for ex in excluded_norms:
                if ex:
                    remaining_seg = remaining_seg.replace(ex, "", 1)

            matched_cnt = 0
            matched_norms: list[str] = []
            unbracketed_seg = _BRACKET_RE.sub("", seg_text)
            has_unbracketed_bang = ("!" in unbracketed_seg) or ("！" in unbracketed_seg)
            for aug, c_norm in cand_by_len:
                if not c_norm or aug.augment_id in found_ids:
                    continue
                if c_norm in remaining_seg:
                    # For 1-2 char names, require whole-segment match so short tokens never hit longer words
                    if len(c_norm) <= 2 and remaining_seg != c_norm:
                        continue
                    # Unbracketed 1-char augments (e.g. 2111 邦！) strictly require explicit '!' / '！'
                    if len(c_norm) == 1 and not has_unbracketed_bang:
                        continue
                    found_ids.add(aug.augment_id)
                    hits.append(ResolvedTransmuteHit(aug, 0.98, "chat", "", cursor_zone="other"))
                    matched_cnt += 1
                    matched_norms.append(c_norm)
                    remaining_seg = remaining_seg.replace(c_norm, "", 1)
                    if len(hits) >= pending.remaining_count:
                        return matched_cnt, matched_norms, remaining_seg

            # Fallback fuzzy match if whole segment is a slightly OCR-noisy 3+ char augment name
            if remaining_seg and len(remaining_seg) >= 3:
                query_text = seg_text if remaining_seg == orig_norm else remaining_seg
                m = self._strict_match_title(
                    matcher,
                    query_text,
                    rarity_hint=pending.target_rarity,
                    has_strong_context=True,
                )
                if m is not None and m[0].augment_id not in found_ids:
                    found_ids.add(m[0].augment_id)
                    hits.append(ResolvedTransmuteHit(m[0], m[1], "chat", "", cursor_zone="other"))
                    matched_cnt += 1
                    matched_norms.append(normalize_ocr_text(m[0].name, use_t2s=use_t2s))
                    remaining_seg = ""
            return matched_cnt, matched_norms, remaining_seg

        idx = 0
        follow_budget = 0
        n_lines = len(lines)
        while idx < n_lines:
            raw = _compact_ws(lines[idx].text)
            if len(raw) < 2:
                idx += 1
                continue
            raw_t2s = t2s_normalize(raw)
            has_strong_cue = any(c in raw or t2s_normalize(c) in raw_t2s for c in cues.chat_strong_cues)

            if not has_strong_cue:
                if self._is_chat_noise_line(raw, cues):
                    idx += 1
                    continue
                if follow_budget <= 0:
                    _match_bracket_tokens(raw, has_strong_context=False)
                    if len(hits) >= pending.remaining_count:
                        return hits
                    idx += 1
                    continue
                follow_budget -= 1
            else:
                follow_budget = 3

            # 1) Explicit bracketed tokens (e.g. "获得了 【死亡之环】" or "[珠光护手] & [炼狱导管]")
            line_cnt, line_norms = _match_bracket_tokens(raw, has_strong_context=True)
            if len(hits) >= pending.remaining_count:
                return hits

            # 2) Strong chat notification sentence or budgeted follow-up augment line
            if has_strong_cue:
                tail_m = cues.after_cue_re.search(raw) or cues.after_cue_re.search(raw_t2s)
                seg_text = tail_m.group(1) if tail_m else raw
            else:
                seg_text = raw

            seg_cnt, seg_norms, remaining_seg = _match_segment(seg_text, excluded_norms=line_norms)
            line_cnt += seg_cnt
            line_norms.extend(seg_norms)
            if len(hits) >= pending.remaining_count:
                return hits

            # 3) Cross-line stitch if current line missed or ended with an unresolved wrapped fragment
            if (line_cnt == 0 or bool(remaining_seg)) and (idx + 1 < n_lines):
                next_raw = _compact_ws(lines[idx + 1].text)
                next_raw_t2s = t2s_normalize(next_raw)
                next_has_strong_cue = any(
                    c in next_raw or t2s_normalize(c) in next_raw_t2s for c in cues.chat_strong_cues
                )
                if next_raw and not next_has_strong_cue and not self._is_chat_noise_line(next_raw, cues):
                    joined = raw + next_raw
                    if has_strong_cue:
                        joined_t2s = t2s_normalize(joined)
                        j_tail_m = cues.after_cue_re.search(joined) or cues.after_cue_re.search(joined_t2s)
                        j_seg_text = j_tail_m.group(1) if j_tail_m else joined
                    else:
                        j_seg_text = joined
                    b_cnt, b_norms = _match_bracket_tokens(j_seg_text, has_strong_context=True)
                    if len(hits) >= pending.remaining_count:
                        return hits
                    s_cnt, _, _ = _match_segment(j_seg_text, excluded_norms=line_norms + b_norms)
                    if (b_cnt + s_cnt) > 0:
                        if len(hits) >= pending.remaining_count:
                            return hits
                        idx += 2
                        continue

            idx += 1
        return hits

    def _scan_reveal_or_tooltip_lines(
        self,
        lines: list[OcrLine],
        matcher: AugmentMatcher,
        pending: PendingTransmute,
        channel: str,
        now_mono: float,
        cursor_zone: str = "other",
    ) -> list[ResolvedTransmuteHit]:
        if not lines:
            return []
        use_t2s = bool(getattr(self, "_use_t2s", False))
        cues = getattr(self, "_cues", None) or get_transmute_cues("zh_cn")
        joined_all = "".join(_compact_ws(l.text) for l in lines)
        joined_t2s = t2s_normalize(joined_all)
        if channel == "hover_tooltip" and any(
            bad in joined_all or t2s_normalize(bad) in joined_t2s for bad in cues.non_augment_tooltip_cues
        ):
            return []

        has_banner_cue = any(c in joined_all or t2s_normalize(c) in joined_t2s for c in cues.chat_strong_cues)
        inferred_rarity = pending.target_rarity or self._infer_rarity_hint(lines)
        hits: list[ResolvedTransmuteHit] = []
        found_ids: set[str] = set()

        for line in lines:
            has_desc = self._has_supporting_desc_below(line, lines)
            has_strong_context = has_desc or (channel != "hover_tooltip" and has_banner_cue)
            m = self._strict_match_title(
                matcher,
                line.text,
                rarity_hint=inferred_rarity,
                has_strong_context=has_strong_context,
            )
            if m is None:
                continue
            aug, conf = m
            if aug.augment_id in found_ids:
                continue

            norm_len = len(normalize_ocr_text(aug.name, use_t2s=use_t2s))
            if channel == "hover_tooltip":
                # Hover tooltips ALWAYS carry description / rarity lines beneath the augment title
                needed = 1 if (has_desc and norm_len >= 3) else 2
            else:
                needed = 1 if (has_banner_cue or (has_desc and norm_len >= 3)) else 2

            if self._record_vote(aug.augment_id, now_mono, needed=needed):
                found_ids.add(aug.augment_id)
                hits.append(ResolvedTransmuteHit(aug, conf, channel, line.text, cursor_zone=cursor_zone))
                if len(hits) >= pending.remaining_count:
                    break
        return hits

    def _scan_crop(
        self,
        frame_bgr: np.ndarray,
        crop_box: tuple[int, int, int, int],
        game_rect: WindowRect,
        exclude_rects: list[tuple[int, int, int, int]],
        *,
        dual_pass: bool = True,
    ) -> list[OcrLine]:
        x0, y0, x1, y1 = crop_box
        crop = frame_bgr[y0:y1, x0:x1]
        if crop.size == 0 or crop.shape[0] < 24 or crop.shape[1] < 40:
            return []
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if float(np.std(gray)) < 10.0:
            return []
        try:
            raw_lines = self.ocr.recognize_lines(crop, dual_pass=dual_pass)
        except TypeError:
            raw_lines = self.ocr.recognize_lines(crop)
        return filter_excluded_lines(raw_lines, game_rect.left + x0, game_rect.top + y0, exclude_rects)

    def process_frame(
        self,
        frame_bgr: np.ndarray,
        game_rect: WindowRect,
        pending: PendingTransmute,
        already_owned_ids: set[str],
        exclude_rects: list[tuple[int, int, int, int]] | None = None,
        cursor_pos: tuple[int, int] | None = None,
        now_mono: float = 0.0,
    ) -> list[ResolvedTransmuteHit]:
        """Inspect active reveal zones + cursor hover tooltip for newly rolled transmute augment(s)."""
        if pending.remaining_count <= 0 or frame_bgr is None or frame_bgr.size == 0:
            return []

        candidates = self._allowed_candidates(pending, already_owned_ids, now_mono)
        if not candidates:
            return []

        matcher = AugmentMatcher(candidates, use_t2s=bool(getattr(self, "_use_t2s", False)))
        excl = exclude_rects or []
        fh, fw = frame_bgr.shape[:2]
        elapsed = now_mono - pending.started_mono
        cursor_zone, x_rel, y_rel = _classify_cursor_zone_with_rel(cursor_pos, game_rect, fw, fh)
        collected: list[ResolvedTransmuteHit] = []
        seen_ids: set[str] = set()
        channels_scanned: list[str] = []
        chat_lines_count = 0
        reveal_lines_count = 0
        hover_lines_count = 0
        total_ocr_ms = 0.0

        def _merge(new_hits: list[ResolvedTransmuteHit]) -> None:
            for h in new_hits:
                if h.augment.augment_id not in seen_ids:
                    seen_ids.add(h.augment.augment_id)
                    collected.append(h)

        def _finalize(out_hits: list[ResolvedTransmuteHit]) -> list[ResolvedTransmuteHit]:
            winning_channel = out_hits[0].channel if out_hits else ""
            winning_zone = out_hits[0].cursor_zone if out_hits else cursor_zone
            # Privacy redline: never store raw chat OCR text in trace diagnostics
            self._last_trace_diagnostics = {
                "mode": "active_transmute",
                "source_augment_id": pending.source_augment_id,
                "target_rarity": pending.target_rarity,
                "elapsed_s": round(elapsed, 3),
                "channels_scanned": list(channels_scanned),
                "channel": winning_channel,
                "cursor_zone": winning_zone,
                "cursor_rel_x": x_rel,
                "cursor_rel_y": y_rel,
                "chat_lines_count": chat_lines_count,
                "reveal_lines_count": reveal_lines_count,
                "hover_lines_count": hover_lines_count,
                "ocr_ms": round(total_ocr_ms, 3),
                "matched_ids": [h.augment.augment_id for h in out_hits],
                "matched_channels": [h.channel for h in out_hits],
                "matched_confidences": [round(float(h.confidence), 4) for h in out_hits],
            }
            return out_hits

        # Channel 1 & 2: Active post-pick reveal window (extend to >=16s for multi-augment Chaos/Pandora)
        effective_window_s = (
            max(self.ACTIVE_REVEAL_WINDOW_S, 16.0)
            if pending.expected_count >= 2
            else self.ACTIVE_REVEAL_WINDOW_S
        )
        if elapsed <= effective_window_s:
            in_fast_chat_window = 0.0 <= elapsed <= self.FAST_CHAT_FIRST_WINDOW_S
            # 1) Bottom-left chat box (system grant announcement) — fast ~36ms single-pass first during 0..1.2s
            channels_scanned.append("chat")
            chat_box = (0, int(fh * 0.48), int(fw * 0.44), int(fh * 0.88))
            t0 = time.perf_counter()
            chat_lines = self._scan_crop(
                frame_bgr,
                chat_box,
                game_rect,
                excl,
                dual_pass=not in_fast_chat_window,
            )
            total_ocr_ms += (time.perf_counter() - t0) * 1000.0
            chat_lines_count = len(chat_lines)
            chat_hits = self._scan_chat_lines(chat_lines, candidates, matcher, pending, now_mono)
            _merge(chat_hits)
            if len(collected) >= pending.remaining_count:
                return _finalize(collected[: pending.remaining_count])

            # 2) Center / upper-center reveal toast / single-or-double card popup
            # During first 0..1.2s, skip heavy reveal_banner OCR if fast chat already hit (only for single-target)
            if pending.expected_count >= 2 or not (in_fast_chat_window and bool(chat_hits)):
                channels_scanned.append("reveal_banner")
                reveal_box = (int(fw * 0.16), int(fh * 0.12), int(fw * 0.84), int(fh * 0.72))
                t0 = time.perf_counter()
                reveal_lines = self._scan_crop(frame_bgr, reveal_box, game_rect, excl, dual_pass=True)
                total_ocr_ms += (time.perf_counter() - t0) * 1000.0
                reveal_lines_count = len(reveal_lines)
                _merge(
                    self._scan_reveal_or_tooltip_lines(
                        reveal_lines, matcher, pending, "reveal_banner", now_mono, cursor_zone="other"
                    )
                )
                if len(collected) >= pending.remaining_count:
                    return _finalize(collected[: pending.remaining_count])

        # Channel 3: Live cursor hover-tooltip auto-capture (always available while transmute is pending!)
        if cursor_pos is not None:
            cx_scr, cy_scr = cursor_pos
            in_game = (
                game_rect.left <= cx_scr <= game_rect.right
                and game_rect.top <= cy_scr <= game_rect.bottom
            )
            in_excl = any(l <= cx_scr <= r and t <= cy_scr <= b for (l, t, r, b) in excl)
            can_scan_hover = (
                elapsed <= effective_window_s
                or (now_mono - self._last_hover_scan_mono) >= self.HOVER_POLL_INTERVAL_S
            )
            if in_game and not in_excl and can_scan_hover:
                self._last_hover_scan_mono = now_mono
                rx = cx_scr - game_rect.left
                ry = cy_scr - game_rect.top
                # LoL tooltips pop above/beside the hovered augment icon on HUD or Tab scoreboard
                half_w = max(240, int(fw * 0.16))
                above_h = max(280, int(fh * 0.28))
                below_h = max(120, int(fh * 0.10))
                hx0 = max(0, rx - half_w)
                hx1 = min(fw, rx + half_w)
                hy0 = max(0, ry - above_h)
                hy1 = min(fh, ry + below_h)
                hover_crop = frame_bgr[hy0:hy1, hx0:hx1]
                if hover_crop.size > 0 and hover_crop.shape[0] >= 40 and hover_crop.shape[1] >= 80:
                    gray = cv2.cvtColor(hover_crop, cv2.COLOR_BGR2GRAY)
                    thumb = cv2.resize(gray, (96, 64), interpolation=cv2.INTER_AREA)
                    cursor_moved = (
                        self._last_hover_cursor is None
                        or abs(cx_scr - self._last_hover_cursor[0]) >= 16
                        or abs(cy_scr - self._last_hover_cursor[1]) >= 16
                    )
                    # Skip unchanged static frame if cursor did not move and no votes pending
                    changed = (
                        cursor_moved
                        or self._last_hover_thumb is None
                        or self._last_hover_thumb.shape != thumb.shape
                        or float(np.mean(np.abs(thumb.astype(np.int16) - self._last_hover_thumb.astype(np.int16)))) >= 0.8
                        or bool(self._votes)
                    )
                    self._last_hover_thumb = thumb
                    self._last_hover_cursor = (cx_scr, cy_scr)
                    if changed and float(np.std(gray)) >= 10.0:
                        channels_scanned.append("hover_tooltip")
                        t0 = time.perf_counter()
                        hover_lines = self._scan_crop(frame_bgr, (hx0, hy0, hx1, hy1), game_rect, excl)
                        total_ocr_ms += (time.perf_counter() - t0) * 1000.0
                        hover_lines_count = len(hover_lines)
                        _merge(
                            self._scan_reveal_or_tooltip_lines(
                                hover_lines,
                                matcher,
                                pending,
                                "hover_tooltip",
                                now_mono,
                                cursor_zone=cursor_zone,
                            )
                        )

        return _finalize(collected[: pending.remaining_count])

    def scan_passive_hud_hover(
        self,
        frame_bgr: np.ndarray,
        game_rect: WindowRect,
        already_owned_ids: set[str],
        exclude_rects: list[tuple[int, int, int, int]] | None = None,
        cursor_pos: tuple[int, int] | None = None,
        now_mono: float = 0.0,
        *,
        require_rarity_match: bool = True,
    ) -> ResolvedTransmuteHit | None:
        """Low-cost passive HUD/Tab hover sync that auto-fills any missing owned augment without manual clicking.

        Runs OCR ONLY when the cursor pauses on the bottom HUD or Tab scoreboard tooltip zone,
        and strictly requires BOTH a valid augment title AND an explicit augment rarity/type cue
        (白银/黄金/棱彩/强化符文) so champion skills and shop items never false-trigger.
        Single-frame auto-commit is restricted to `bottom_hud`; `tab_zone` requires either
        2 consecutive identical frames or explicit `强化符文` header text.
        """
        if cursor_pos is None or frame_bgr is None or frame_bgr.size == 0 or not self._all_augments:
            return None
        cx_scr, cy_scr = cursor_pos
        excl = exclude_rects or []
        if not (
            game_rect.left <= cx_scr <= game_rect.right
            and game_rect.top <= cy_scr <= game_rect.bottom
        ):
            return None
        if any(l <= cx_scr <= r and t <= cy_scr <= b for (l, t, r, b) in excl):
            return None

        fh, fw = frame_bgr.shape[:2]
        rx = cx_scr - game_rect.left
        ry = cy_scr - game_rect.top
        cursor_zone, x_rel, y_rel = _classify_cursor_zone_with_rel(cursor_pos, game_rect, fw, fh)

        def _record_passive_trace(
            *,
            ocr_ran: bool,
            ocr_ms: float = 0.0,
            lines_count: int = 0,
            inferred_rarity: str | None = None,
            hit: ResolvedTransmuteHit | None = None,
            rejected_reason: str = "",
        ) -> None:
            self._last_trace_diagnostics = {
                "mode": "passive_hud_hover",
                "channel": "hud_hover_sync",
                "cursor_zone": cursor_zone,
                "cursor_rel_x": x_rel,
                "cursor_rel_y": y_rel,
                "ocr_ran": ocr_ran,
                "ocr_ms": round(ocr_ms, 3),
                "lines_count": lines_count,
                "inferred_rarity": inferred_rarity,
                "matched_ids": [hit.augment.augment_id] if hit is not None else [],
                "matched_channels": [hit.channel] if hit is not None else [],
                "matched_confidences": [round(float(hit.confidence), 4)] if hit is not None else [],
                "rejected_reason": rejected_reason,
            }

        in_bottom_hud = cursor_zone == "bottom_hud"
        in_tab_zone = cursor_zone == "tab_zone"
        if not (in_bottom_hud or in_tab_zone):
            self._passive_last_cursor = cursor_pos
            self._passive_steady_since = now_mono
            self._passive_tab_pending_id = ""
            _record_passive_trace(ocr_ran=False, rejected_reason="outside_zone")
            return None

        # Track cursor steadiness so fast mouse kiting in combat NEVER invokes OCR (~0% CPU in fights)
        if (
            self._passive_last_cursor is None
            or abs(cx_scr - self._passive_last_cursor[0]) > 22
            or abs(cy_scr - self._passive_last_cursor[1]) > 22
        ):
            self._passive_last_cursor = cursor_pos
            self._passive_steady_since = now_mono
            self._passive_tab_pending_id = ""
            _record_passive_trace(ocr_ran=False, rejected_reason="cursor_moving")
            return None

        min_dwell = 0.18 if in_bottom_hud else 0.32
        if (now_mono - self._passive_steady_since) < min_dwell:
            _record_passive_trace(ocr_ran=False, rejected_reason="dwell_wait")
            return None
        if (now_mono - self._passive_last_scan_mono) < 0.70:
            _record_passive_trace(ocr_ran=False, rejected_reason="scan_cooldown")
            return None

        half_w = max(240, int(fw * 0.16))
        above_h = max(280, int(fh * 0.28))
        below_h = max(120, int(fh * 0.10))
        hx0 = max(0, rx - half_w)
        hx1 = min(fw, rx + half_w)
        hy0 = max(0, ry - above_h)
        hy1 = min(fh, ry + below_h)
        hover_crop = frame_bgr[hy0:hy1, hx0:hx1]
        if hover_crop.size == 0 or hover_crop.shape[0] < 40 or hover_crop.shape[1] < 80:
            _record_passive_trace(ocr_ran=False, rejected_reason="crop_too_small")
            return None

        gray = cv2.cvtColor(hover_crop, cv2.COLOR_BGR2GRAY)
        if float(np.std(gray)) < 10.0:
            _record_passive_trace(ocr_ran=False, rejected_reason="flat_crop")
            return None
        thumb = cv2.resize(gray, (96, 64), interpolation=cv2.INTER_AREA)
        awaiting_tab_confirm = bool(
            in_tab_zone
            and self._passive_tab_pending_id
            and (now_mono - self._passive_tab_pending_mono) <= 4.0
        )
        if (
            not awaiting_tab_confirm
            and self._passive_last_thumb is not None
            and self._passive_last_thumb.shape == thumb.shape
            and float(np.mean(np.abs(thumb.astype(np.int16) - self._passive_last_thumb.astype(np.int16)))) < 0.8
        ):
            _record_passive_trace(ocr_ran=False, rejected_reason="unchanged_crop")
            return None
        self._passive_last_thumb = thumb
        self._passive_last_scan_mono = now_mono

        t0 = time.perf_counter()
        lines = self._scan_crop(frame_bgr, (hx0, hy0, hx1, hy1), game_rect, excl)
        ocr_ms = (time.perf_counter() - t0) * 1000.0
        if not lines:
            self._passive_tab_pending_id = ""
            _record_passive_trace(ocr_ran=True, ocr_ms=ocr_ms, lines_count=0, rejected_reason="no_ocr_lines")
            return None
        cues = getattr(self, "_cues", None) or get_transmute_cues("zh_cn")
        joined_all = "".join(_compact_ws(l.text) for l in lines)
        joined_t2s = t2s_normalize(joined_all)
        if any(bad in joined_all or t2s_normalize(bad) in joined_t2s for bad in cues.non_augment_tooltip_cues):
            self._passive_tab_pending_id = ""
            _record_passive_trace(
                ocr_ran=True, ocr_ms=ocr_ms, lines_count=len(lines), rejected_reason="non_augment_tooltip"
            )
            return None

        inferred_rarity = self._infer_rarity_hint(lines)
        has_augment_noun = any(
            noun in joined_all or t2s_normalize(noun) in joined_t2s for noun in cues.augment_nouns
        )
        if inferred_rarity is None and not has_augment_noun:
            self._passive_tab_pending_id = ""
            _record_passive_trace(
                ocr_ran=True,
                ocr_ms=ocr_ms,
                lines_count=len(lines),
                inferred_rarity=None,
                rejected_reason="no_rarity_cue",
            )
            return None

        blocked = set(NON_TARGET_AUGMENT_IDS) | set(already_owned_ids)
        candidates = [a for a in self._all_augments if a.augment_id not in blocked]
        if not candidates:
            self._passive_tab_pending_id = ""
            _record_passive_trace(
                ocr_ran=True,
                ocr_ms=ocr_ms,
                lines_count=len(lines),
                inferred_rarity=inferred_rarity,
                rejected_reason="no_candidates",
            )
            return None
        matcher = AugmentMatcher(candidates, use_t2s=bool(getattr(self, "_use_t2s", False)))
        saw_rarity_mismatch = False
        for line in lines:
            has_desc = self._has_supporting_desc_below(line, lines)
            if not has_desc:
                continue
            m = self._strict_match_title(
                matcher,
                line.text,
                rarity_hint=inferred_rarity,
                has_strong_context=True,
            )
            if m is None:
                continue
            aug, conf = m
            # Rarity consistency guard: reject when tooltip explicitly names a different rarity tier
            if require_rarity_match and inferred_rarity is not None and aug.rarity and aug.rarity != inferred_rarity:
                saw_rarity_mismatch = True
                continue
            # Single-frame auto-commit restricted to bottom_hud; tab_zone needs header augment noun or 2 consecutive frames
            if in_tab_zone:
                has_header_cue = any(
                    any(
                        noun in _compact_ws(ol.text) or t2s_normalize(noun) in t2s_normalize(_compact_ws(ol.text))
                        for noun in cues.augment_nouns
                    )
                    and (ol.y <= line.y + 90.0)
                    for ol in lines
                )
                if not has_header_cue:
                    if (
                        self._passive_tab_pending_id == aug.augment_id
                        and (now_mono - self._passive_tab_pending_mono) <= 4.0
                    ):
                        self._passive_tab_pending_id = ""
                    else:
                        self._passive_tab_pending_id = aug.augment_id
                        self._passive_tab_pending_mono = now_mono
                        _record_passive_trace(
                            ocr_ran=True,
                            ocr_ms=ocr_ms,
                            lines_count=len(lines),
                            inferred_rarity=inferred_rarity,
                            rejected_reason="tab_zone_await_confirm",
                        )
                        return None
                else:
                    self._passive_tab_pending_id = ""
            else:
                self._passive_tab_pending_id = ""

            hit = ResolvedTransmuteHit(aug, conf, "hud_hover_sync", line.text, cursor_zone=cursor_zone)
            _record_passive_trace(
                ocr_ran=True,
                ocr_ms=ocr_ms,
                lines_count=len(lines),
                inferred_rarity=inferred_rarity,
                hit=hit,
            )
            return hit

        self._passive_tab_pending_id = ""
        _record_passive_trace(
            ocr_ran=True,
            ocr_ms=ocr_ms,
            lines_count=len(lines),
            inferred_rarity=inferred_rarity,
            rejected_reason="rarity_mismatch" if saw_rarity_mismatch else "no_match",
        )
        return None
