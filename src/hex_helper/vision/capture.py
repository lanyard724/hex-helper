"""DXGI (dxcam) + MSS screen capture with black-frame assertion and game window geometry."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.OpenDesktopW.argtypes = [ctypes.c_wchar_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_user32.OpenDesktopW.restype = wintypes.HANDLE
_user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
_user32.SetThreadDesktop.restype = wintypes.BOOL
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetClientRect.argtypes = [wintypes.HWND, wintypes.LPVOID]
_user32.GetClientRect.restype = wintypes.BOOL
_user32.ClientToScreen.argtypes = [wintypes.HWND, wintypes.LPVOID]
_user32.ClientToScreen.restype = wintypes.BOOL
_user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
_user32.FindWindowW.restype = wintypes.HWND
_user32.GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_NON_GAME_WINDOW_CLASSES: frozenset[str] = frozenset(
    {"RCLIENT", "Chrome_WidgetWin_1", "MozillaWindowClass", "ApplicationFrameWindow"}
)
_E_ACCESSDENIED = -2147024891
_E_ACCESSDENIED_U32 = 0x80070005
_DXCAM_COM_RELEASE_PATCHED: bool = False


def _patch_dxcam_safe_com_release() -> bool:
    """Idempotently eliminate comtypes double-Release UAF in dxcam StageSurface & DXGIDuplicator.

    In dxcam 0.3.0, both StageSurface.release() and DXGIDuplicator.release() manually invoke
    `.Release()` on comtypes POINTER(IUnknown) smart pointers whose `__del__` already releases
    the owned COM reference on reassignment to None (triggering 0xC0000000 refcount underflow
    and intermittent 0xC0000005 native crashes under multi-threaded load).
    """
    global _DXCAM_COM_RELEASE_PATCHED
    if _DXCAM_COM_RELEASE_PATCHED:
        return True
    try:
        from dxcam.core.dxgi_duplicator import DXGIDuplicator
        from dxcam.core.stagesurf import StageSurface
    except Exception:
        return False

    def _safe_stagesurf_release(self: object) -> None:
        self.width = 0  # type: ignore[attr-defined]
        self.height = 0  # type: ignore[attr-defined]
        # Drop derived IDXGISurface view before base ID3D11Texture2D so comtypes __del__
        # decrements refcount strictly 2 -> 1 -> 0 with zero use-after-free.
        self.interface = None  # type: ignore[attr-defined]
        self.texture = None  # type: ignore[attr-defined]

    def _safe_duplicator_release(self: object) -> None:
        # Per Microsoft DXGI Desktop Duplication contract, release acquired ID3D11Texture2D
        # before calling ReleaseFrame() and dropping IDXGIOutputDuplication (1 -> 0 via comtypes __del__).
        self.texture = None  # type: ignore[attr-defined]
        if getattr(self, "duplicator", None) is not None:
            try:
                self.release_frame()  # type: ignore[attr-defined]
            except Exception:
                pass
            self.duplicator = None  # type: ignore[attr-defined]

    StageSurface.release = _safe_stagesurf_release  # type: ignore[method-assign]
    DXGIDuplicator.release = _safe_duplicator_release  # type: ignore[method-assign]
    _DXCAM_COM_RELEASE_PATCHED = True
    return True


def _is_com_access_denied(exc: BaseException) -> bool:
    """Detect COM E_ACCESSDENIED (-2147024891 / 0x80070005) across COMError, OSError, and wrappers."""
    for attr in ("hresult", "winerror"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and (val == _E_ACCESSDENIED or (val & 0xFFFFFFFF) == _E_ACCESSDENIED_U32):
            return True
    if exc.args and isinstance(exc.args[0], int):
        code = exc.args[0]
        if code == _E_ACCESSDENIED or (code & 0xFFFFFFFF) == _E_ACCESSDENIED_U32:
            return True
    text = str(exc)
    low = text.lower()
    return str(_E_ACCESSDENIED) in text or "80070005" in low or "e_accessdenied" in low


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


@dataclass(frozen=True)
class WindowRect:
    left: int
    top: int
    width: int
    height: int
    hwnd: int = 0

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def as_bbox(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)


@dataclass(frozen=True)
class CaptureResult:
    frame_bgr: np.ndarray | None
    backend: str
    is_black: bool
    mean_luma: float


def attach_default_desktop() -> bool:
    """Ensure current thread is attached to WinSta0\\Default when running from isolated subshells."""
    try:
        h_desk = _user32.OpenDesktopW("Default", 0, False, 0x10000000)
        if h_desk:
            _user32.SetThreadDesktop(h_desk)
            return True
    except Exception:
        pass
    return False


def get_primary_screen_rect() -> WindowRect:
    w = int(_user32.GetSystemMetrics(0))
    h = int(_user32.GetSystemMetrics(1))
    return WindowRect(0, 0, max(1, w), max(1, h), 0)


def _client_rect_screen(hwnd: int) -> WindowRect | None:
    if not hwnd or not _user32.IsWindowVisible(hwnd):
        return None
    rect = _RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    w = int(rect.right - rect.left)
    h = int(rect.bottom - rect.top)
    if w < 320 or h < 200:
        return None
    pt = _POINT(0, 0)
    if not _user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    return WindowRect(int(pt.x), int(pt.y), w, h, int(hwnd))


def _get_window_class_name(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        get_cls = getattr(_user32, "GetClassNameW", None)
        if not callable(get_cls):
            return ""
        buf = ctypes.create_unicode_buffer(128)
        n = int(get_cls(int(hwnd), buf, len(buf)) or 0)
        return str(buf.value or "").strip() if n > 0 else ""
    except Exception:
        return ""


def _iter_game_window_hwnds() -> list[int]:
    """Return candidate League of Legends in-game HWNDs (strictly excluding LCU RCLIENT & browsers)."""
    find_fn = getattr(_user32, "FindWindowW", None)
    if not callable(find_fn):
        return []
    hwnds: list[int] = []
    seen: set[int] = set()
    for title in ("League of Legends (TM) Client", "League of Legends", None):
        hwnd = int(find_fn("RiotWindowClass", title) or 0)
        if hwnd and hwnd not in seen:
            seen.add(hwnd)
            hwnds.append(hwnd)
    # Fallback strictly to the exact in-game window title (never bare 'League of Legends' which matches RCLIENT)
    fb_hwnd = int(find_fn(None, "League of Legends (TM) Client") or 0)
    if fb_hwnd and fb_hwnd not in seen and _get_window_class_name(fb_hwnd) not in _NON_GAME_WINDOW_CLASSES:
        seen.add(fb_hwnd)
        hwnds.append(fb_hwnd)
    return hwnds


def find_game_window() -> WindowRect | None:
    """Find the active League of Legends in-game window client rect (strictly excluding LCU RCLIENT)."""
    for hwnd in _iter_game_window_hwnds():
        rect = _client_rect_screen(hwnd)
        if rect is not None:
            return rect
    return None


def is_game_window_minimized() -> bool:
    """Return True when a League of Legends in-game window exists and is currently minimized (IsIconic)."""
    is_iconic_fn = getattr(_user32, "IsIconic", None)
    if not callable(is_iconic_fn):
        return False
    try:
        for hwnd in _iter_game_window_hwnds():
            if is_iconic_fn(hwnd):
                return True
    except Exception:
        return False
    return False


def find_lcu_window() -> WindowRect | None:
    """Find the League Client lobby/champ-select window rect for overlay docking."""
    for title in ("League of Legends", "英雄联盟"):
        hwnd = _user32.FindWindowW("RCLIENT", title)
        if not hwnd:
            hwnd = _user32.FindWindowW(None, title)
        rect = _client_rect_screen(hwnd)
        if rect is not None:
            return rect
    return None


def is_hwnd_foreground(hwnd: int) -> bool:
    if not hwnd:
        return False
    try:
        fg = int(_user32.GetForegroundWindow() or 0)
        return fg == int(hwnd)
    except Exception:
        return False


def is_game_or_overlay_foreground(
    game_hwnd: int,
    *,
    exclude_hwnds: tuple[int, ...] | set[int] = (),
) -> bool:
    """Return True when the game window or a same-process non-excluded overlay is foreground."""
    try:
        target = int(game_hwnd or 0)
        fg = int(_user32.GetForegroundWindow() or 0)
        if target and fg == target:
            return True
        if not target or not _user32.IsWindow(target) or _user32.IsIconic(target):
            return False
        excluded = {int(h) for h in exclude_hwnds if h}
        if fg != 0 and fg not in excluded:
            pid = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            if int(pid.value) == os.getpid():
                return True
    except Exception:
        return False
    return False


def is_black_frame(frame_bgr: np.ndarray | None) -> tuple[bool, float]:
    """Assert non-empty, non-black frame per DirectX swapchain reality check."""
    if frame_bgr is None or frame_bgr.size == 0:
        return True, 0.0
    # Fast strided pre-check (60-200x faster on 1440p/4K); only scan full frame if sample looks black
    if frame_bgr.ndim >= 2 and frame_bgr.shape[0] >= 32 and frame_bgr.shape[1] >= 32:
        sample = frame_bgr[::16, ::16]
        if int(np.max(sample)) > 8:
            s_mean = float(np.mean(sample))
            if s_mean > 2.5:
                return False, s_mean
    max_val = int(np.max(frame_bgr))
    mean_val = float(np.mean(frame_bgr))
    return (max_val <= 0 or mean_val <= 1.0), mean_val


class ScreenCapturer:
    """DXGI Desktop Duplication (dxcam) primary screen capturer with frame-cache + non-sticky MSS fallback."""

    _DXCAM_MAX_INIT_FAILS = 5
    _DXCAM_RECOVERY_SPIKE_MS = 60.0
    _DXCAM_CONSECUTIVE_NONE_PROBE_LIMIT = 8
    _DXCAM_PROBE_DIFF_THRESHOLD = 4.0

    def __init__(self, prefer_dxcam: bool = True, lazy: bool = True) -> None:
        self._prefer_dxcam = prefer_dxcam
        self._dx_cam = None
        self._mss = None
        self._backend = "lazy"
        self._initialized = False
        self._consecutive_black = 0
        self._consecutive_dx_none: int = 0
        self._dx_fail_count = 0
        self._dx_retry_after_mono = 0.0
        self._last_dx_frame: np.ndarray | None = None
        self._last_dx_region: tuple[int, int, int, int] | None = None
        self._last_dx_full: np.ndarray | None = None
        self._last_dx_full_bbox: tuple[int, int, int, int] | None = None
        self._last_dx_full_is_desktop: bool = False
        self._cached_hits = 0
        self._dxcam_fallback_warned = False
        if not lazy:
            self._init_backends()

    def _try_create_dxcam(self) -> bool:
        try:
            if "comtypes" not in sys.modules and not hasattr(sys, "coinit_flags"):
                # Align comtypes with MTA threads (COINIT_MULTITHREADED=0) to avoid RPC_E_CHANGED_MODE
                sys.coinit_flags = 0  # type: ignore[attr-defined]
            import dxcam

            _patch_dxcam_safe_com_release()

            try:
                cam = dxcam.create(output_color="BGR")
            except Exception as create_exc:
                if _is_com_access_denied(create_exc):
                    logger.debug("dxcam E_ACCESSDENIED during create; attaching default desktop and retrying once")
                    attach_default_desktop()
                    cam = dxcam.create(output_color="BGR")
                else:
                    raise

            if cam is not None:
                self._dx_cam = cam
                self._backend = "dxcam"
                self._consecutive_dx_none = 0
                return True
            if not self._dxcam_fallback_warned:
                self._dxcam_fallback_warned = True
                logger.warning("dxcam init failed, falling back to mss: dxcam.create returned None")
        except Exception as exc:
            if not self._dxcam_fallback_warned:
                self._dxcam_fallback_warned = True
                logger.warning("dxcam init failed, falling back to mss: %s", exc)
            else:
                logger.debug("dxcam init unavailable: %s", exc)
        self._dx_cam = None
        return False

    def _init_backends(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        if self._prefer_dxcam and self._try_create_dxcam():
            return
        self._ensure_mss(set_active=True)

    def _ensure_mss(self, *, set_active: bool = True) -> None:
        if self._mss is None:
            import mss

            self._mss = mss.mss()
        if set_active:
            self._backend = "mss"

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def consecutive_black_frames(self) -> int:
        return self._consecutive_black

    @property
    def cached_frame_hits(self) -> int:
        return self._cached_hits

    def _store_dx_cache(self, frame: np.ndarray, region: tuple[int, int, int, int] | None) -> None:
        self._last_dx_frame = frame
        self._last_dx_region = region
        fh, fw = frame.shape[:2]
        if region is None:
            self._last_dx_full = frame
            self._last_dx_full_bbox = (0, 0, fw, fh)
            self._last_dx_full_is_desktop = True
        elif fw >= 800 and fh >= 480:
            self._last_dx_full = frame
            self._last_dx_full_bbox = region
            self._last_dx_full_is_desktop = False

    def _lookup_dx_cache(self, region: tuple[int, int, int, int] | None) -> np.ndarray | None:
        if self._last_dx_frame is not None and region == self._last_dx_region:
            self._cached_hits += 1
            return self._last_dx_frame
        if region is None and self._last_dx_full is not None and self._last_dx_full_is_desktop:
            self._cached_hits += 1
            return self._last_dx_full
        if region is not None and self._last_dx_full is not None and self._last_dx_full_bbox is not None:
            fl, ft, fr, fb = self._last_dx_full_bbox
            rl, rt, rr, rb = region
            if rl >= fl and rt >= ft and rr <= fr and rb <= fb and rr > rl and rb > rt:
                x0, y0 = rl - fl, rt - ft
                x1, y1 = rr - fl, rb - ft
                fh, fw = self._last_dx_full.shape[:2]
                if 0 <= x0 < x1 <= fw and 0 <= y0 < y1 <= fh:
                    self._cached_hits += 1
                    if x0 == 0 and y0 == 0 and x1 == fw and y1 == fh:
                        return self._last_dx_full
                    return self._last_dx_full[y0:y1, x0:x1]
        return None

    def _region_fits_dxcam(self, region: tuple[int, int, int, int] | None) -> bool:
        if region is None or self._dx_cam is None:
            return True
        rl, rt, rr, rb = region
        if rr <= rl or rb <= rt or rl < 0 or rt < 0:
            return False
        cam_w = int(getattr(self._dx_cam, "width", 0) or 0)
        cam_h = int(getattr(self._dx_cam, "height", 0) or 0)
        if cam_w > 0 and cam_h > 0 and (rr > cam_w or rb > cam_h):
            return False
        return True

    def _trip_dxcam_failure(
        self,
        reason: str,
        region: tuple[int, int, int, int] | None,
    ) -> tuple[np.ndarray | None, str]:
        if self._dx_cam is not None:
            try:
                release_fn = getattr(self._dx_cam, "release", None)
                if callable(release_fn):
                    release_fn()
                del self._dx_cam
            except Exception:
                pass
            self._dx_cam = None
        self._consecutive_dx_none = 0
        self._last_dx_frame = None
        self._last_dx_region = None
        self._last_dx_full = None
        self._last_dx_full_bbox = None
        self._last_dx_full_is_desktop = False
        self._dx_fail_count += 1
        self._dx_retry_after_mono = time.monotonic() + min(30.0, 2.5 * self._dx_fail_count)
        sticky = self._dx_fail_count >= self._DXCAM_MAX_INIT_FAILS
        logger.debug(
            "dxcam %s (fail_count=%d/%d, sticky=%s), falling back to mss",
            reason,
            self._dx_fail_count,
            self._DXCAM_MAX_INIT_FAILS,
            sticky,
        )
        self._ensure_mss(set_active=sticky)
        frame = self._grab_mss(region)
        return frame, "mss"

    def grab(self, region: tuple[int, int, int, int] | None = None) -> CaptureResult:
        """Capture region=(left, top, right, bottom) as BGR ndarray with black-frame validation."""
        if not self._initialized:
            self._init_backends()

        # Auto-recover DXGI dxcam after transient Alt-Tab / mode-switch ACCESS_LOST once cooldown expires
        if (
            self._prefer_dxcam
            and self._dx_cam is None
            and self._backend == "dxcam"
            and self._dx_fail_count < self._DXCAM_MAX_INIT_FAILS
            and time.monotonic() >= self._dx_retry_after_mono
        ):
            if not self._try_create_dxcam():
                self._dx_fail_count += 1
                self._dx_retry_after_mono = time.monotonic() + min(30.0, 2.5 * self._dx_fail_count)
                if self._dx_fail_count >= self._DXCAM_MAX_INIT_FAILS:
                    self._ensure_mss(set_active=True)

        frame: np.ndarray | None = None
        used = self._backend
        got_fresh_dx = False

        if self._backend == "dxcam" and self._dx_cam is not None:
            if not self._region_fits_dxcam(region):
                # Multi-monitor / out-of-primary bounds: grab single frame via mss without killing dxcam
                self._ensure_mss(set_active=False)
                frame = self._grab_mss(region)
                used = "mss"
            else:
                try:
                    dup_before = getattr(self._dx_cam, "_duplicator", None)
                    t0 = time.monotonic()
                    # Always capture fixed full desktop on dxcam and slice sub-regions in NumPy so
                    # StageSurface never changes size or destroys/rebuilds D3D11 staging textures mid-picker.
                    raw_frame = self._dx_cam.grab(region=None)
                    if raw_frame is not None:
                        self._consecutive_dx_none = 0
                        fh, fw = raw_frame.shape[:2]
                        full_bbox = (0, 0, fw, fh)
                        self._store_dx_cache(raw_frame, None)
                        if region is None or region == full_bbox:
                            frame = raw_frame
                            used = "dxcam"
                            got_fresh_dx = True
                        else:
                            rl, rt, rr, rb = region
                            if 0 <= rl < rr <= fw and 0 <= rt < rb <= fh:
                                frame = raw_frame[rt:rb, rl:rr]
                                used = "dxcam"
                                got_fresh_dx = True
                            else:
                                self._ensure_mss(set_active=False)
                                frame = self._grab_mss(region)
                                used = "mss"
                    elif (
                        (dup_before is not None and getattr(self._dx_cam, "_duplicator", None) is not dup_before)
                        or (time.monotonic() - t0) * 1000.0 >= self._DXCAM_RECOVERY_SPIKE_MS
                    ):
                        frame, used = self._trip_dxcam_failure("dxcam_internal_recovery", region)
                    else:
                        self._consecutive_dx_none += 1
                        cached = self._lookup_dx_cache(region)
                        tripped = False
                        if self._consecutive_dx_none >= self._DXCAM_CONSECUTIVE_NONE_PROBE_LIMIT:
                            self._ensure_mss(set_active=False)
                            probe = self._grab_mss(region)
                            stale = False
                            if probe is not None:
                                if cached is None or cached.shape != probe.shape:
                                    stale = True
                                else:
                                    diff = float(np.mean(np.abs(probe.astype(np.int16) - cached.astype(np.int16))))
                                    stale = diff >= self._DXCAM_PROBE_DIFF_THRESHOLD
                            if stale:
                                frame, used = self._trip_dxcam_failure("dxcam_stale_none_probe", region)
                                tripped = True
                            else:
                                self._consecutive_dx_none = 0

                        if not tripped:
                            if cached is not None:
                                frame = cached
                                used = "dxcam"
                            else:
                                # Cold static desktop before first flip: one-shot mss without overwriting self._backend!
                                self._ensure_mss(set_active=False)
                                frame = self._grab_mss(region)
                                used = "mss"
                                if frame is not None and not is_black_frame(frame)[0]:
                                    self._store_dx_cache(frame, region)
                except Exception as exc:
                    logger.debug("dxcam grab failed transiently, single-frame mss fallback: %s", exc)
                    frame, used = self._trip_dxcam_failure("dxcam_exception", region)
        else:
            self._ensure_mss(set_active=(self._backend != "dxcam"))
            frame = self._grab_mss(region)
            used = "mss"

        black, mean_luma = is_black_frame(frame)
        if black:
            self._consecutive_black += 1
            # Auto-switch backend after consecutive black frames
            if self._consecutive_black >= 3 and used == "dxcam":
                self._ensure_mss(set_active=True)
                frame2 = self._grab_mss(region)
                black2, mean2 = is_black_frame(frame2)
                if not black2:
                    self._consecutive_black = 0
                    return CaptureResult(frame2, "mss", False, mean2)
        else:
            self._consecutive_black = 0
            if got_fresh_dx:
                self._dx_fail_count = 0

        return CaptureResult(frame, used, black, mean_luma)

    def _grab_mss(self, region: tuple[int, int, int, int] | None) -> np.ndarray | None:
        if self._mss is None:
            return None
        if region is None:
            mon = self._mss.monitors[1]
        else:
            l, t, r, b = region
            mon = {"left": int(l), "top": int(t), "width": max(1, int(r - l)), "height": max(1, int(b - t))}
        raw = self._mss.grab(mon)
        arr = np.asarray(raw, dtype=np.uint8)
        if arr.ndim == 3 and arr.shape[2] == 4:
            return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
        return arr

    def close(self) -> None:
        if self._dx_cam is not None:
            try:
                release_fn = getattr(self._dx_cam, "release", None)
                if callable(release_fn):
                    release_fn()
                del self._dx_cam
            except Exception:
                pass
            self._dx_cam = None
        if self._mss is not None:
            try:
                self._mss.close()
            except Exception:
                pass
            self._mss = None
