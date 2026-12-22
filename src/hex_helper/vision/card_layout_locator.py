"""Pure OpenCV/NumPy augment picker card-layout locator and reroll transition guard.

Zero third-party dependencies beyond cv2 and numpy (preserves DL-10 thin overlay updates).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Sequence

import cv2
import numpy as np

_MOTION_MAX_W = 160
_MOTION_MAX_H = 90
_LOCATOR_MAX_WORK_W = 640
_BAND_Y0_RATIO = 0.16
_BAND_Y1_RATIO = 0.86


@dataclass(frozen=True)
class CardBox:
    x: int
    y: int
    w: int
    h: int
    rarity_hint: str
    confidence: float


def _to_small_gray(frame: np.ndarray | None, max_w: int = _MOTION_MAX_W, max_h: int = _MOTION_MAX_H) -> np.ndarray | None:
    if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
        return None
    if frame.ndim == 3:
        if frame.shape[2] >= 3:
            gray = cv2.cvtColor(frame[:, :, :3], cv2.COLOR_BGR2GRAY)
        elif frame.shape[2] == 1:
            gray = frame[:, :, 0]
        else:
            return None
    elif frame.ndim == 2:
        gray = frame
    else:
        return None

    h, w = gray.shape[:2]
    if h <= 0 or w <= 0:
        return None
    scale = min(1.0, float(max_w) / float(w), float(max_h) / float(h))
    if scale < 1.0:
        tw = max(1, min(max_w, int(round(w * scale))))
        th = max(1, min(max_h, int(round(h * scale))))
        gray = cv2.resize(gray, (tw, th), interpolation=cv2.INTER_AREA)
    return gray


def compute_frame_motion_energy(
    prev_gray: np.ndarray | None,
    cur_gray: np.ndarray | None,
) -> float:
    """Compute normalized mean absolute frame diff (0..255) on <=160x90 grayscale frames."""
    p = _to_small_gray(prev_gray)
    c = _to_small_gray(cur_gray)
    if p is None or c is None:
        return 0.0
    if p.shape[:2] != c.shape[:2]:
        th, tw = c.shape[:2]
        interp = cv2.INTER_AREA if (p.shape[0] > th or p.shape[1] > tw) else cv2.INTER_LINEAR
        p = cv2.resize(p, (tw, th), interpolation=interp)
    diff = np.abs(c.astype(np.float32) - p.astype(np.float32))
    energy = float(np.mean(diff))
    return max(0.0, min(255.0, energy))


class RerollTransitionGuard:
    """Cooldown hysteresis filter suppressing reroll/refresh animation transition frames."""

    def __init__(self, motion_threshold: float = 10.0, settle_frames: int = 2) -> None:
        self.motion_threshold = max(0.0, float(motion_threshold))
        self.settle_frames = max(0, int(settle_frames))
        self._prev_gray: np.ndarray | None = None
        self._cooldown: int = 0

    def reset(self) -> None:
        self._prev_gray = None
        self._cooldown = 0

    def update(self, frame_gray: np.ndarray) -> tuple[bool, float]:
        """Return (is_transition_frame, motion_energy).

        Sets _cooldown = settle_frames whenever motion_energy >= motion_threshold and holds
        transition=True until settle_frames consecutive frames fall below threshold.
        """
        cur = _to_small_gray(frame_gray)
        if cur is None:
            return (self._cooldown > 0), 0.0
        if self._prev_gray is None:
            self._prev_gray = cur
            return False, 0.0

        energy = compute_frame_motion_energy(self._prev_gray, cur)
        self._prev_gray = cur

        if energy >= self.motion_threshold:
            self._cooldown = self.settle_frames
            return True, energy

        if self._cooldown > 0:
            self._cooldown -= 1
            if self._cooldown > 0:
                return True, energy
        return False, energy


def _compute_rarity_masks(bgr: np.ndarray, hsv: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (gold_mask, prism_mask, silver_mask) boolean masks aligned with detector.py conventions."""
    pts = bgr.astype(np.int16)
    b, g, r = pts[..., 0], pts[..., 1], pts[..., 2]
    low = np.minimum(np.minimum(b, g), r)
    high = np.maximum(np.maximum(b, g), r)
    h_ch, s_ch, v_ch = hsv[..., 0], hsv[..., 1], hsv[..., 2]

    gold_bgr = (r >= 115) & (g >= 75) & (b <= 140) & ((r - g) >= 8) & ((r - b) >= 35)
    gold_hsv = (h_ch >= 12) & (h_ch <= 34) & (s_ch >= 80) & (v_ch >= 85)
    gold_mask = gold_bgr | gold_hsv

    prism_mask = (
        (s_ch >= 85)
        & (v_ch >= 95)
        & (((h_ch >= 115) & (h_ch <= 179)) | ((h_ch >= 82) & (h_ch <= 112)))
    )

    silver_mask = (low >= 78) & (high <= 245) & ((high - low) <= 36) & (b >= r - 12) & (s_ch <= 58)
    return gold_mask, prism_mask, silver_mask


def _estimate_ring_rarity(
    xl: int,
    y0: int,
    xr: int,
    y1: int,
    gold_mask: np.ndarray,
    prism_mask: np.ndarray,
    silver_mask: np.ndarray,
    valid_mask: np.ndarray,
) -> tuple[str, float, dict[str, float]]:
    """Estimate rarity_hint from the unmasked outer border ring of a candidate card."""
    wh, ww = valid_mask.shape[:2]
    ox0 = max(0, xl - 1)
    oy0 = max(0, y0 - 1)
    ox1 = min(ww, xr + 2)
    oy1 = min(wh, y1 + 2)
    if ox1 <= ox0 + 4 or oy1 <= oy0 + 4:
        return "", 0.0, {"gold": 0.0, "prismatic": 0.0, "silver": 0.0}

    card_w = max(1, xr - xl)
    card_h = max(1, y1 - y0)
    ring_t = max(3, min(10, int(round(min(card_w, card_h) * 0.08))))

    ring = np.zeros((oy1 - oy0, ox1 - ox0), dtype=bool)
    ring[:ring_t, :] = True
    ring[-ring_t:, :] = True
    ring[:, :ring_t] = True
    ring[:, -ring_t:] = True
    ring &= valid_mask[oy0:oy1, ox0:ox1]

    total = float(np.count_nonzero(ring))
    if total < 12.0:
        return "", 0.0, {"gold": 0.0, "prismatic": 0.0, "silver": 0.0}

    g_ratio = float(np.count_nonzero(gold_mask[oy0:oy1, ox0:ox1] & ring)) / total
    p_ratio = float(np.count_nonzero(prism_mask[oy0:oy1, ox0:ox1] & ring)) / total
    s_ratio = float(np.count_nonzero(silver_mask[oy0:oy1, ox0:ox1] & ring)) / total
    ratios = {
        "gold": round(g_ratio, 4),
        "prismatic": round(p_ratio, 4),
        "silver": round(s_ratio, 4),
    }

    # Prefer chromatic gold/prismatic frames over neutral silver snow bleed when both are present.
    chrom_best_name, chrom_best_val = ("gold", g_ratio) if g_ratio >= p_ratio else ("prismatic", p_ratio)
    if chrom_best_val >= 0.035 and s_ratio <= chrom_best_val * 2.5:
        return chrom_best_name, chrom_best_val, ratios

    best_name, best_val = max(
        (("gold", g_ratio), ("prismatic", p_ratio), ("silver", s_ratio)),
        key=lambda item: item[1],
    )
    if best_val >= 0.04:
        return best_name, best_val, ratios
    return "", best_val, ratios


def _find_vertical_peaks(
    signal: np.ndarray,
    x_start: int,
    x_end: int,
    nms_radius: int,
    max_peaks: int = 20,
) -> list[int]:
    """Find strong local-maxima columns within [x_start, x_end) after 1D smoothing and NMS."""
    sub = signal[x_start:x_end]
    if sub.size < 8:
        return []
    kernel = np.array([0.2, 0.6, 0.2], dtype=np.float32)
    smooth = np.convolve(sub, kernel, mode="same")
    med = float(np.median(smooth))
    mad = float(np.median(np.abs(smooth - med)))
    adaptive_thr = max(0.16, med + max(0.08, mad * 3.0))
    thr = min(adaptive_thr, 0.28)
    if float(np.max(smooth)) < thr:
        return []

    raw_peaks: list[tuple[float, int]] = []
    n = smooth.size
    for i in range(n):
        val = float(smooth[i])
        if val < thr:
            continue
        lo = max(0, i - 1)
        hi = min(n, i + 2)
        if val >= float(np.max(smooth[lo:hi])):
            raw_peaks.append((val, x_start + i))

    raw_peaks.sort(key=lambda item: item[0], reverse=True)
    selected: list[int] = []
    for _val, px in raw_peaks:
        if all(abs(px - sx) >= nms_radius for sx in selected):
            selected.append(px)
            if len(selected) >= max_peaks:
                break
    selected.sort()
    return selected


def _longest_active_run(active: np.ndarray, max_gap: int = 4) -> tuple[int, int] | None:
    """Return (start, end_exclusive) of the longest True run bridging small gaps."""
    idx = np.flatnonzero(active)
    if idx.size == 0:
        return None
    best_s = int(idx[0])
    best_e = int(idx[0]) + 1
    cur_s = int(idx[0])
    cur_e = int(idx[0]) + 1
    for v_raw in idx[1:]:
        v = int(v_raw)
        if v - (cur_e - 1) <= max_gap + 1:
            cur_e = v + 1
        else:
            if (cur_e - cur_s) > (best_e - best_s):
                best_s, best_e = cur_s, cur_e
            cur_s = v
            cur_e = v + 1
    if (cur_e - cur_s) > (best_e - best_s):
        best_s, best_e = cur_s, cur_e
    return best_s, best_e


def _score_candidate_box(
    xl: int,
    y0: int,
    xr: int,
    y1: int,
    *,
    full_h: float,
    ref_w: float,
    gray: np.ndarray,
    v_border_hit: np.ndarray,
    h_border_hit: np.ndarray,
    gold_mask: np.ndarray,
    prism_mask: np.ndarray,
    silver_mask: np.ndarray,
    valid_mask: np.ndarray,
    edge_valid_mask: np.ndarray,
) -> dict[str, Any] | None:
    wh, ww = gray.shape[:2]
    xl = max(0, min(ww - 2, int(xl)))
    xr = max(xl + 1, min(ww, int(xr)))
    y0 = max(0, min(wh - 2, int(y0)))
    y1 = max(y0 + 1, min(wh, int(y1)))

    w = xr - xl
    h = y1 - y0
    if w < int(ref_w * 0.095) or w > int(ref_w * 0.275):
        return None
    if h < int(full_h * 0.22) or h > int(full_h * 0.70):
        return None
    box_ar = float(w) / float(max(1, h))
    if box_ar < 0.40 or box_ar > 1.15:
        return None

    # Interior dark card backdrop check (ignoring excluded overlay pixels).
    pad_x = max(2, int(round(w * 0.08)))
    pad_y = max(2, int(round(h * 0.08)))
    ix0, ix1 = min(xr - 1, xl + pad_x), max(xl + 1, xr - pad_x)
    iy0, iy1 = min(y1 - 1, y0 + pad_y), max(y0 + 1, y1 - pad_y)
    int_valid = valid_mask[iy0:iy1, ix0:ix1]
    int_total = float(np.count_nonzero(int_valid))
    if int_total < 20.0:
        return None
    dark_ratio = float(np.count_nonzero((gray[iy0:iy1, ix0:ix1] <= 92) & int_valid)) / int_total
    if dark_ratio < 0.22:
        return None

    # Reject spans split vertically down the middle by another full-height border (card+gap merge).
    mid_x0 = min(xr - 1, xl + int(round(w * 0.20)))
    mid_x1 = max(mid_x0 + 1, xr - int(round(w * 0.20)))
    if mid_x1 > mid_x0:
        mid_valid = edge_valid_mask[y0:y1, mid_x0:mid_x1]
        mid_hits = v_border_hit[y0:y1, mid_x0:mid_x1] & mid_valid
        col_den = np.maximum(1, np.count_nonzero(mid_valid, axis=0))
        col_frac = np.count_nonzero(mid_hits, axis=0) / col_den
        if np.any(np.count_nonzero(mid_valid, axis=0) >= max(8, h // 3)):
            if float(np.max(col_frac)) >= 0.56:
                return None

    # Side border coverage normalized by unmasked rows.
    lx0, lx1 = max(0, xl - 2), min(ww, xl + 4)
    rx0, rx1 = max(0, xr - 4), min(ww, xr + 2)
    l_valid_rows = np.any(edge_valid_mask[y0:y1, lx0:lx1], axis=1)
    r_valid_rows = np.any(edge_valid_mask[y0:y1, rx0:rx1], axis=1)
    l_hit_rows = np.any(v_border_hit[y0:y1, lx0:lx1] & edge_valid_mask[y0:y1, lx0:lx1], axis=1)
    r_hit_rows = np.any(v_border_hit[y0:y1, rx0:rx1] & edge_valid_mask[y0:y1, rx0:rx1], axis=1)
    l_vcount = int(np.count_nonzero(l_valid_rows))
    r_vcount = int(np.count_nonzero(r_valid_rows))
    l_score = float(np.count_nonzero(l_hit_rows)) / float(l_vcount) if l_vcount >= 6 else 0.0
    r_score = float(np.count_nonzero(r_hit_rows)) / float(r_vcount) if r_vcount >= 6 else 0.0

    if l_vcount >= max(10, int(h * 0.25)) and r_vcount >= max(10, int(h * 0.25)):
        side_score = 0.5 * (l_score + r_score)
        if min(l_score, r_score) < 0.22:
            return None
    elif max(l_score, r_score) >= 0.55:
        side_score = 0.72 * max(l_score, r_score)
    else:
        return None

    # Horizontal top & bottom border coverage normalized by unmasked cols.
    ty0, ty1 = max(0, y0 - 2), min(wh, y0 + 5)
    by0, by1 = max(0, y1 - 5), min(wh, y1 + 2)
    t_valid_cols = np.any(edge_valid_mask[ty0:ty1, xl:xr], axis=0)
    b_valid_cols = np.any(edge_valid_mask[by0:by1, xl:xr], axis=0)
    t_hit_cols = np.any(h_border_hit[ty0:ty1, xl:xr] & edge_valid_mask[ty0:ty1, xl:xr], axis=0)
    b_hit_cols = np.any(h_border_hit[by0:by1, xl:xr] & edge_valid_mask[by0:by1, xl:xr], axis=0)
    t_vcount = int(np.count_nonzero(t_valid_cols))
    b_vcount = int(np.count_nonzero(b_valid_cols))
    t_score = float(np.count_nonzero(t_hit_cols)) / float(t_vcount) if t_vcount >= 6 else 0.0
    b_score = float(np.count_nonzero(b_hit_cols)) / float(b_vcount) if b_vcount >= 6 else 0.0

    min_valid_cols = max(8, int(w * 0.25))
    if t_vcount >= min_valid_cols and b_vcount >= min_valid_cols:
        horiz_score = 0.5 * (t_score + b_score)
        if horiz_score < 0.26 or max(t_score, b_score) < 0.34:
            return None
    elif t_vcount >= min_valid_cols and t_score >= 0.45:
        horiz_score = 0.75 * t_score
    elif b_vcount >= min_valid_cols and b_score >= 0.45:
        horiz_score = 0.75 * b_score
    else:
        return None

    rarity_hint, rarity_ratio, _ratios = _estimate_ring_rarity(
        xl,
        y0,
        xr,
        y1,
        gold_mask=gold_mask,
        prism_mask=prism_mask,
        silver_mask=silver_mask,
        valid_mask=valid_mask,
    )

    edge_conf = min(1.0, (0.52 * side_score + 0.48 * horiz_score))
    dark_conf = min(1.0, max(0.0, (dark_ratio - 0.14) / 0.54))
    rarity_conf = min(1.0, rarity_ratio / 0.18) if rarity_hint else 0.0
    confidence = max(0.0, min(1.0, 0.58 * edge_conf + 0.24 * dark_conf + 0.18 * rarity_conf))
    if confidence < 0.40:
        return None

    return {
        "xl": xl,
        "y0": y0,
        "xr": xr,
        "y1": y1,
        "w": w,
        "h": h,
        "cx": 0.5 * float(xl + xr),
        "rarity_hint": rarity_hint,
        "confidence": confidence,
    }


def _refine_vertical_bounds(
    xl: int,
    xr: int,
    *,
    full_h: float,
    v_border_hit: np.ndarray,
    h_border_hit: np.ndarray,
    edge_valid_mask: np.ndarray,
) -> tuple[int, int] | None:
    wh, ww = v_border_hit.shape[:2]
    lx0, lx1 = max(0, xl - 2), min(ww, xl + 4)
    rx0, rx1 = max(0, xr - 4), min(ww, xr + 2)

    l_valid = np.any(edge_valid_mask[:, lx0:lx1], axis=1)
    r_valid = np.any(edge_valid_mask[:, rx0:rx1], axis=1)
    l_hit = np.any(v_border_hit[:, lx0:lx1] & edge_valid_mask[:, lx0:lx1], axis=1)
    r_hit = np.any(v_border_hit[:, rx0:rx1] & edge_valid_mask[:, rx0:rx1], axis=1)

    both_valid = l_valid & r_valid
    active = np.where(
        both_valid,
        l_hit & r_hit,
        (l_hit & l_valid) | (r_hit & r_valid),
    )
    # Allow brief gaps bridged over excluded overlay rows when both flanks are masked.
    active = active | ((~l_valid) & (~r_valid))
    # Do not start/end the card on fully excluded rows.
    run_mask = active.astype(np.uint8)
    run = _longest_active_run(run_mask > 0, max_gap=4)
    if run is None:
        return None
    ry0, ry1 = run

    # Trim leading/trailing fully-excluded padding rows.
    while ry0 < ry1 and (not l_valid[ry0] and not r_valid[ry0]):
        ry0 += 1
    while ry1 > ry0 and (not l_valid[ry1 - 1] and not r_valid[ry1 - 1]):
        ry1 -= 1
    if (ry1 - ry0) < int(full_h * 0.18):
        return None

    # Snap top and bottom to outermost strong horizontal border row near the vertical run endpoints.
    span_valid = np.maximum(1, np.count_nonzero(edge_valid_mask[:, xl:xr], axis=1))
    h_frac = np.count_nonzero(h_border_hit[:, xl:xr] & edge_valid_mask[:, xl:xr], axis=1) / span_valid
    h_ok = np.count_nonzero(edge_valid_mask[:, xl:xr], axis=1) >= max(6, int((xr - xl) * 0.25))

    t_lo = max(0, ry0 - 8)
    t_hi = min(wh, ry0 + 12)
    t_rows = np.flatnonzero((h_frac[t_lo:t_hi] >= 0.34) & h_ok[t_lo:t_hi])
    if t_rows.size > 0:
        ry0 = t_lo + int(t_rows[0])

    b_lo = max(0, ry1 - 12)
    b_hi = min(wh, ry1 + 8)
    b_rows = np.flatnonzero((h_frac[b_lo:b_hi] >= 0.34) & h_ok[b_lo:b_hi])
    if b_rows.size > 0:
        ry1 = b_lo + int(b_rows[-1]) + 1

    return ry0, ry1


def _nms_candidates(cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(cands, key=lambda c: float(c["confidence"]), reverse=True)
    kept: list[dict[str, Any]] = []
    for cand in ordered:
        duplicate = False
        for k in kept:
            ix0 = max(cand["xl"], k["xl"])
            iy0 = max(cand["y0"], k["y0"])
            ix1 = min(cand["xr"], k["xr"])
            iy1 = min(cand["y1"], k["y1"])
            iw = max(0, ix1 - ix0)
            ih = max(0, iy1 - iy0)
            inter = float(iw * ih)
            if inter <= 0.0:
                continue
            area_a = float(cand["w"] * cand["h"])
            area_b = float(k["w"] * k["h"])
            iou = inter / max(1.0, area_a + area_b - inter)
            x_overlap = float(iw) / float(max(1, min(cand["w"], k["w"])))
            if iou > 0.32 or x_overlap > 0.45:
                duplicate = True
                break
        if not duplicate:
            kept.append(cand)
    kept.sort(key=lambda c: float(c["cx"]))
    return kept


def _select_best_cluster(
    cands: list[dict[str, Any]],
    *,
    work_w: int,
    ref_w: float,
    full_h: float,
) -> list[dict[str, Any]]:
    if len(cands) < 3:
        return []
    # Cap combinatorics defensively while keeping top candidates.
    if len(cands) > 14:
        cands = sorted(cands, key=lambda c: float(c["confidence"]), reverse=True)[:14]
        cands.sort(key=lambda c: float(c["cx"]))

    def _valid_group(group: Sequence[dict[str, Any]]) -> tuple[bool, float]:
        ws = [float(c["w"]) for c in group]
        hs = [float(c["h"]) for c in group]
        y0s = [float(c["y0"]) for c in group]
        y1s = [float(c["y1"]) for c in group]
        med_w = float(np.median(ws))
        med_h = float(np.median(hs))
        if med_w <= 1.0 or med_h <= 1.0:
            return False, -1.0
        if (max(ws) - min(ws)) / med_w > 0.24:
            return False, -1.0
        if (max(hs) - min(hs)) / med_h > 0.24:
            return False, -1.0
        if (max(y0s) - min(y0s)) > full_h * 0.10 or (max(y1s) - min(y1s)) > full_h * 0.10:
            return False, -1.0

        steps: list[float] = []
        for a, b in zip(group, group[1:]):
            gap = float(b["xl"] - a["xr"])
            if gap < -0.02 * ref_w or gap > 0.19 * ref_w:
                return False, -1.0
            steps.append(float(b["cx"] - a["cx"]))
        med_step = float(np.median(steps))
        if med_step < 0.13 * ref_w or med_step > 0.36 * ref_w:
            return False, -1.0
        if (max(steps) - min(steps)) / max(1.0, med_step) > 0.26:
            return False, -1.0

        group_mid = 0.5 * (float(group[0]["cx"]) + float(group[-1]["cx"]))
        if abs(group_mid - float(work_w) * 0.5) > 0.17 * ref_w:
            return False, -1.0

        avg_conf = sum(float(c["confidence"]) for c in group) / float(len(group))
        w_var = (max(ws) - min(ws)) / med_w
        y_var = ((max(y0s) - min(y0s)) + (max(y1s) - min(y1s))) / (2.0 * full_h)
        s_var = (max(steps) - min(steps)) / max(1.0, med_step)
        center_pen = abs(group_mid - float(work_w) * 0.5) / max(1.0, ref_w)
        score = avg_conf - 0.18 * w_var - 0.25 * y_var - 0.18 * s_var - 0.12 * center_pen
        return True, score

    n = len(cands)
    best_4: tuple[float, list[dict[str, Any]]] | None = None
    if n >= 4:
        for i in range(n - 3):
            for j in range(i + 1, n - 2):
                for k in range(j + 1, n - 1):
                    for m in range(k + 1, n):
                        grp = (cands[i], cands[j], cands[k], cands[m])
                        ok, sc = _valid_group(grp)
                        if not ok:
                            continue
                        min_c = min(float(c["confidence"]) for c in grp)
                        avg_c = sum(float(c["confidence"]) for c in grp) / 4.0
                        if min_c >= 0.48 and avg_c >= 0.56:
                            if best_4 is None or sc > best_4[0]:
                                best_4 = (sc, list(grp))
    if best_4 is not None:
        return best_4[1]

    best_3: tuple[float, list[dict[str, Any]]] | None = None
    for i in range(n - 2):
        for j in range(i + 1, n - 1):
            for k in range(j + 1, n):
                grp = (cands[i], cands[j], cands[k])
                ok, sc = _valid_group(grp)
                if not ok:
                    continue
                min_c = min(float(c["confidence"]) for c in grp)
                avg_c = sum(float(c["confidence"]) for c in grp) / 3.0
                if min_c >= 0.42 and avg_c >= 0.50:
                    if best_3 is None or sc > best_3[0]:
                        best_3 = (sc, list(grp))
    return best_3[1] if best_3 is not None else []


def locate_augment_card_boxes(
    frame_bgr: np.ndarray,
    *,
    exclude_rects: Sequence[tuple[int, int, int, int]] = (),
) -> tuple[list[CardBox], dict[str, Any]]:
    """Locate 3 or 4 equal-width augment picker cards using pure OpenCV/NumPy features.

    Supports 16:9, 21:9 ultrawide (centered 16:9 domain with slight offset tolerance), and
    125%/150%/175% DPI windowed scaling while masking out `exclude_rects`.
    """
    t0 = time.perf_counter()
    if (
        frame_bgr is None
        or not isinstance(frame_bgr, np.ndarray)
        or frame_bgr.size == 0
        or frame_bgr.ndim != 3
        or frame_bgr.shape[2] < 3
    ):
        return [], {"reason": "invalid_frame", "aspect_ratio": 0.0}

    orig_h, orig_w = frame_bgr.shape[:2]
    if orig_h < 64 or orig_w < 120:
        return [], {"reason": "invalid_frame", "aspect_ratio": 0.0}

    aspect_ratio = float(orig_w) / max(1.0, float(orig_h))
    band_y0 = max(0, int(round(orig_h * _BAND_Y0_RATIO)))
    band_y1 = min(orig_h, int(round(orig_h * _BAND_Y1_RATIO)))
    band_h = band_y1 - band_y0
    if band_h < 32:
        return [], {"reason": "invalid_frame", "aspect_ratio": round(aspect_ratio, 4)}

    work_w = min(orig_w, _LOCATOR_MAX_WORK_W)
    scale = float(work_w) / float(orig_w)
    work_h = max(16, int(round(float(band_h) * scale)))
    full_h = float(orig_h) * scale
    ref_w = min(float(orig_w), float(orig_h) * (16.0 / 9.0)) * scale

    band_src = frame_bgr[band_y0:band_y1, :, :3]
    excl_mask_work = np.zeros((work_h, work_w), dtype=np.uint8)
    any_excluded = False
    if exclude_rects:
        copied_src: np.ndarray | None = None
        for rect in exclude_rects:
            if not rect or len(rect) != 4:
                continue
            rl, rt, rr, rb = rect
            x0 = max(0, min(orig_w, int(min(rl, rr))))
            x1 = max(0, min(orig_w, int(max(rl, rr))))
            y0_o = max(band_y0, min(band_y1, int(min(rt, rb))))
            y1_o = max(band_y0, min(band_y1, int(max(rt, rb))))
            if x1 <= x0 or y1_o <= y0_o:
                continue
            if copied_src is None:
                copied_src = band_src.copy()
            copied_src[y0_o - band_y0 : y1_o - band_y0, x0:x1] = 0
            wx0 = max(0, min(work_w - 1, int(np.floor(x0 * scale))))
            wx1 = max(wx0 + 1, min(work_w, int(np.ceil(x1 * scale))))
            wy0 = max(0, min(work_h - 1, int(np.floor((y0_o - band_y0) * (float(work_h) / float(band_h))))))
            wy1 = max(wy0 + 1, min(work_h, int(np.ceil((y1_o - band_y0) * (float(work_h) / float(band_h))))))
            excl_mask_work[wy0:wy1, wx0:wx1] = 255
            any_excluded = True
        if copied_src is not None:
            band_src = copied_src

    work_bgr = cv2.resize(band_src, (work_w, work_h), interpolation=cv2.INTER_AREA)
    if any_excluded:
        work_bgr[excl_mask_work > 0] = 0
        edge_excl = cv2.dilate(excl_mask_work, np.ones((5, 5), dtype=np.uint8), iterations=1)
        valid_mask = excl_mask_work == 0
        edge_valid_mask = edge_excl == 0
    else:
        valid_mask = np.ones((work_h, work_w), dtype=bool)
        edge_valid_mask = valid_mask

    excluded_area_ratio = float(np.count_nonzero(~valid_mask)) / float(max(1, work_w * work_h))
    if aspect_ratio > 1.85:
        cx_mid = float(work_w) * 0.5
        half_span = ref_w * 0.56
        x_search_0 = max(0, int(round(cx_mid - half_span)))
        x_search_1 = min(work_w, int(round(cx_mid + half_span)))
    else:
        x_search_0 = 0
        x_search_1 = work_w

    if excluded_area_ratio >= 0.92 or (x_search_1 - x_search_0) < int(ref_w * 0.5):
        return [], {
            "reason": "fully_excluded",
            "aspect_ratio": round(aspect_ratio, 4),
            "work_size": (work_w, work_h),
            "search_x_span": (x_search_0, x_search_1),
            "excluded_area_ratio": round(excluded_area_ratio, 4),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    gray = cv2.cvtColor(work_bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(work_bgr, cv2.COLOR_BGR2HSV)
    gold_mask, prism_mask, silver_mask = _compute_rarity_masks(work_bgr, hsv)

    sobel_x = np.abs(cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3))
    sobel_y = np.abs(cv2.Sobel(gray, cv2.CV_16S, 0, 1, ksize=3))
    canny = cv2.Canny(gray, 50, 140) > 0
    if any_excluded:
        sobel_x[~edge_valid_mask] = 0
        sobel_y[~edge_valid_mask] = 0
        canny[~edge_valid_mask] = False

    color_any = (gold_mask | prism_mask | silver_mask) & valid_mask
    color_dilated_x = cv2.dilate(color_any.astype(np.uint8), np.ones((1, 5), dtype=np.uint8)) > 0
    color_dilated_y = cv2.dilate(color_any.astype(np.uint8), np.ones((5, 1), dtype=np.uint8)) > 0

    vert_edge = (canny & (sobel_x >= sobel_y * 0.75)) | ((sobel_x >= 46) & (sobel_x >= sobel_y * 0.75))
    horiz_edge = (canny & (sobel_y >= sobel_x * 0.75)) | ((sobel_y >= 42) & (sobel_y >= sobel_x * 0.75))
    v_border_hit = vert_edge & color_dilated_x & edge_valid_mask
    h_border_hit = horiz_edge & color_dilated_y & edge_valid_mask

    # Path A: vertical border projection peaks paired into card spans.
    col_valid = np.maximum(1, np.count_nonzero(edge_valid_mask, axis=0))
    col_signal = (np.count_nonzero(v_border_hit, axis=0).astype(np.float32)) / col_valid.astype(np.float32)
    nms_radius = max(4, int(round(ref_w * 0.015)))
    v_peaks = _find_vertical_peaks(col_signal, x_search_0, x_search_1, nms_radius=nms_radius, max_peaks=20)

    min_cw = int(ref_w * 0.095)
    max_cw = int(ref_w * 0.275)
    raw_cands: list[dict[str, Any]] = []

    for idx_l, xl in enumerate(v_peaks):
        for xr in v_peaks[idx_l + 1 :]:
            cw = xr - xl
            if cw < min_cw:
                continue
            if cw > max_cw:
                break
            vbounds = _refine_vertical_bounds(
                xl,
                xr,
                full_h=full_h,
                v_border_hit=v_border_hit,
                h_border_hit=h_border_hit,
                edge_valid_mask=edge_valid_mask,
            )
            if vbounds is None:
                continue
            scored = _score_candidate_box(
                xl,
                vbounds[0],
                xr,
                vbounds[1],
                full_h=full_h,
                ref_w=ref_w,
                gray=gray,
                v_border_hit=v_border_hit,
                h_border_hit=h_border_hit,
                gold_mask=gold_mask,
                prism_mask=prism_mask,
                silver_mask=silver_mask,
                valid_mask=valid_mask,
                edge_valid_mask=edge_valid_mask,
            )
            if scored is not None:
                raw_cands.append(scored)

    # Path B: contour rectangles from border-colored edges (handles ornate/beveled frames).
    edge_union = ((v_border_hit | h_border_hit).astype(np.uint8)) * 255
    edge_closed = cv2.morphologyEx(edge_union, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    contours, _ = cv2.findContours(edge_closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    min_ch = int(full_h * 0.22)
    max_ch = int(full_h * 0.70)
    for cnt in contours:
        bx, by, bw, bh = cv2.boundingRect(cnt)
        if bw < min_cw or bw > max_cw or bh < min_ch or bh > max_ch:
            continue
        if bx < x_search_0 or (bx + bw) > x_search_1:
            continue
        scored = _score_candidate_box(
            bx,
            by,
            bx + bw,
            by + bh,
            full_h=full_h,
            ref_w=ref_w,
            gray=gray,
            v_border_hit=v_border_hit,
            h_border_hit=h_border_hit,
            gold_mask=gold_mask,
            prism_mask=prism_mask,
            silver_mask=silver_mask,
            valid_mask=valid_mask,
            edge_valid_mask=edge_valid_mask,
        )
        if scored is not None:
            raw_cands.append(scored)

    dedup_cands = _nms_candidates(raw_cands)
    cluster = _select_best_cluster(dedup_cands, work_w=work_w, ref_w=ref_w, full_h=full_h)

    y_scale = float(band_h) / float(work_h)
    boxes: list[CardBox] = []
    for item in cluster:
        ox = max(0, min(orig_w - 1, int(round(float(item["xl"]) / scale))))
        oy = max(0, min(orig_h - 1, int(round(float(band_y0) + float(item["y0"]) * y_scale))))
        ox1 = max(ox + 1, min(orig_w, int(round(float(item["xr"]) / scale))))
        oy1 = max(oy + 1, min(orig_h, int(round(float(band_y0) + float(item["y1"]) * y_scale))))
        boxes.append(
            CardBox(
                x=ox,
                y=oy,
                w=ox1 - ox,
                h=oy1 - oy,
                rarity_hint=str(item["rarity_hint"]),
                confidence=round(float(item["confidence"]), 4),
            )
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    diag: dict[str, Any] = {
        "reason": "ok" if boxes else "no_card_cluster",
        "aspect_ratio": round(aspect_ratio, 4),
        "work_size": (work_w, work_h),
        "search_x_span": (x_search_0, x_search_1),
        "peak_count": len(v_peaks),
        "candidate_count": len(dedup_cands),
        "layout_count": len(boxes),
        "excluded_area_ratio": round(excluded_area_ratio, 4),
        "elapsed_ms": round(elapsed_ms, 3),
    }
    return boxes, diag
