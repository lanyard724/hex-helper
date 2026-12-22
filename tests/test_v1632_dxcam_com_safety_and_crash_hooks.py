"""v1.6.3.2 regression tests: dxcam COM double-release UAF fix, fixed-surface slicing, & faulthandler crash hooks."""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import hex_helper
from hex_helper import edition as edition_mod
from hex_helper import main as main_mod
from hex_helper.vision import capture as capture_mod
from hex_helper.vision.capture import ScreenCapturer


def test_version_bumped_to_1632_and_dev_edition_intact() -> None:
    assert hex_helper.__version__ == "1.7.1.2"
    assert edition_mod.APP_VERSION == "1.7.1.2"
    assert edition_mod._COMPILED_EDITION == "dev"


def test_patch_dxcam_safe_com_release_drop_order_and_idempotency(monkeypatch: pytest.MonkeyPatch) -> None:
    import dxcam.core.dxgi_duplicator as dup_mod
    import dxcam.core.stagesurf as stage_mod

    monkeypatch.setattr(capture_mod, "_DXCAM_COM_RELEASE_PATCHED", False)
    assert capture_mod._patch_dxcam_safe_com_release() is True
    assert capture_mod._DXCAM_COM_RELEASE_PATCHED is True
    assert capture_mod._patch_dxcam_safe_com_release() is True

    explicit_release_calls: list[str] = []
    drop_order: list[str] = []

    class _TrackedComPtr:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        def Release(self) -> int:
            explicit_release_calls.append(self.tag)
            return 0

        def __del__(self) -> None:
            drop_order.append(self.tag)

    # 1. StageSurface.release MUST drop interface BEFORE texture, never call explicit Release(), and be idempotent
    surf = stage_mod.StageSurface.__new__(stage_mod.StageSurface)
    surf.width = 2560
    surf.height = 1440
    surf.texture = _TrackedComPtr("stage_texture")
    surf.interface = _TrackedComPtr("stage_interface")
    surf.release()
    surf.release()  # idempotent second call (DisplayRecoveryHandler retry loop)
    assert explicit_release_calls == []
    assert drop_order == ["stage_interface", "stage_texture"]
    assert surf.width == 0 and surf.height == 0
    assert surf.interface is None and surf.texture is None

    # 2. DXGIDuplicator.release MUST drop texture -> release_frame() -> drop duplicator, never call duplicator.Release()
    drop_order.clear()
    dup = dup_mod.DXGIDuplicator.__new__(dup_mod.DXGIDuplicator)
    dup.duplicator = _TrackedComPtr("duplicator")
    dup.texture = _TrackedComPtr("dup_texture")
    dup.release_frame = lambda: (drop_order.append("release_frame") or True)  # type: ignore[method-assign]
    dup.release()
    dup.release()  # idempotent second call
    assert explicit_release_calls == []
    assert drop_order == ["dup_texture", "release_frame", "duplicator"]
    assert dup.texture is None and dup.duplicator is None


def test_screen_capturer_fixed_desktop_slicing_cache_isolation_and_bounds() -> None:
    full = np.full((1440, 2560, 3), 40, dtype=np.uint8)
    full[300:420, 500:1700] = 175
    grab_regions_seen: list[Any] = []
    seq: list[np.ndarray | None] = [full, full, None, None]

    class _SpyDxCam:
        width = 2560
        height = 1440

        def grab(self, region=None):
            grab_regions_seen.append(region)
            return seq.pop(0) if seq else None

    cap = ScreenCapturer(prefer_dxcam=True, lazy=True)
    cap._initialized = True
    cap._dx_cam = _SpyDxCam()
    cap._backend = "dxcam"
    mss_regions: list[Any] = []
    cap._ensure_mss = lambda *, set_active=True: None  # type: ignore[method-assign]
    cap._grab_mss = lambda r: (mss_regions.append(r) or np.full((120, 400, 3), 88, dtype=np.uint8))  # type: ignore[method-assign]

    r_full = cap.grab(region=(0, 0, 2560, 1440))
    r_band = cap.grab(region=(500, 300, 1700, 420))
    # Subsequent None on sub-region AND None on full-region both hit desktop cache cleanly
    r_band_cached = cap.grab(region=(500, 300, 1700, 420))
    r_full_cached = cap.grab(region=(0, 0, 2560, 1440))

    assert grab_regions_seen == [None, None, None, None]
    assert r_full.backend == "dxcam" and r_full.frame_bgr is full
    assert r_band.backend == "dxcam" and r_band.frame_bgr is not None and r_band.frame_bgr.shape == (120, 1200, 3)
    assert int(r_band.frame_bgr[10, 10, 0]) == 175
    assert r_band_cached.backend == "dxcam" and r_band_cached.frame_bgr is not None and int(r_band_cached.frame_bgr[10, 10, 0]) == 175
    assert r_full_cached.backend == "dxcam" and r_full_cached.frame_bgr is full

    # Out-of-bounds multi-monitor sub-region falls back for single frame to MSS without killing dxcam
    r_oob = cap.grab(region=(2560, 0, 2960, 120))
    assert r_oob.backend == "mss" and cap.backend == "dxcam"
    assert mss_regions == [(2560, 0, 2960, 120)]

    # Cold-start windowed MSS cache (non-desktop) MUST NOT be returned for grab(region=None)
    cap2 = ScreenCapturer(prefer_dxcam=True, lazy=True)
    cap2._initialized = True
    cap2._backend = "dxcam"
    cap2._dx_cam = SimpleNamespace(width=2560, height=1440, grab=lambda region=None: None)
    win_frame = np.full((1080, 1920, 3), 70, dtype=np.uint8)
    desktop_frame = np.full((1440, 2560, 3), 90, dtype=np.uint8)
    cap2._ensure_mss = lambda *, set_active=True: None  # type: ignore[method-assign]
    cap2._grab_mss = lambda r: desktop_frame if r is None else win_frame  # type: ignore[method-assign]

    rw = cap2.grab(region=(320, 180, 2240, 1260))
    assert rw.frame_bgr is win_frame
    assert cap2._last_dx_full_is_desktop is False
    # Asking for region=None MUST NOT return the 1920x1080 windowed crop
    rd = cap2.grab(region=None)
    assert rd.frame_bgr is desktop_frame and rd.frame_bgr.shape == (1440, 2560, 3)

    # Small (<800x480) full desktop frame still caches sub-region hits on subsequent None
    small = np.full((240, 320, 3), 50, dtype=np.uint8)
    small[20:60, 40:100] = 199
    s_seq: list[np.ndarray | None] = [small, None]
    cap3 = ScreenCapturer(prefer_dxcam=True, lazy=True)
    cap3._initialized = True
    cap3._backend = "dxcam"
    cap3._dx_cam = SimpleNamespace(width=320, height=240, grab=lambda region=None: s_seq.pop(0) if s_seq else None)
    assert cap3.grab(region=(40, 20, 100, 60)).frame_bgr is not None
    r_small_cached = cap3.grab(region=(40, 20, 100, 60))
    assert r_small_cached.backend == "dxcam" and r_small_cached.frame_bgr is not None
    assert r_small_cached.frame_bgr.shape == (40, 60, 3) and int(r_small_cached.frame_bgr[0, 0, 0]) == 199


def test_crash_hooks_sanitize_all_paths_prevent_fd_leak_and_log_unhandled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True)
    crash_file = log_dir / "crash_fault.log"
    crash_file.write_text(
        'File "C:\\Users\\John Doe\\AppData\\Local\\HexHelper\\main.py", line 1\n'
        'Also c:/users/SecretPlayer/Desktop/test.py and Bearer sk-secret-token-123456\n',
        encoding="utf-8",
    )

    test_log = logging.getLogger("test.v1632.crash_hooks")
    orig_sys_hook = sys.excepthook
    orig_thread_hook = threading.excepthook

    with caplog.at_level(logging.ERROR, logger="test.v1632.crash_hooks"):
        main_mod._install_crash_hooks(tmp_path, test_log)
        try:
            assert faulthandler.is_enabled() is True
            matched = [r.message for r in caplog.records if "Previous native crash dump detected" in r.message]
            assert len(matched) == 1
            msg = matched[0]
            assert "John Doe" not in msg and "Doe" not in msg
            assert "SecretPlayer" not in msg
            assert "sk-secret-token-123456" not in msg
            assert r'C:\Users\<USER>\AppData' in msg
            assert "c:/users/<USER>/Desktop" in msg

            prev_txt = (log_dir / "crash_fault.prev.log").read_text(encoding="utf-8")
            assert "John Doe" not in prev_txt and "SecretPlayer" not in prev_txt

            called_prev: list[str] = []
            main_mod._PREV_SYS_EXCEPTHOOK = lambda et, ev, tb: called_prev.append(str(ev))
            try:
                raise RuntimeError("sim_main_crash")
            except RuntimeError:
                et, ev, tb = sys.exc_info()
                assert et is not None and ev is not None
                sys.excepthook(et, ev, tb)
            assert called_prev == ["sim_main_crash"]
            assert any("Unhandled main-thread exception" in r.message for r in caplog.records)

            called_tprev: list[str] = []
            main_mod._PREV_THREAD_EXCEPTHOOK = lambda a: called_tprev.append(str(a.exc_value))
            fake_args = SimpleNamespace(
                exc_type=ValueError,
                exc_value=ValueError("sim_worker_crash"),
                exc_traceback=None,
                thread=SimpleNamespace(name="HexVisionWorker"),
            )
            threading.excepthook(fake_args)  # type: ignore[arg-type]
            assert called_tprev == ["sim_worker_crash"]
            assert any("HexVisionWorker" in r.message for r in caplog.records)
        finally:
            main_mod._PREV_SYS_EXCEPTHOOK = orig_sys_hook
            main_mod._PREV_THREAD_EXCEPTHOOK = orig_thread_hook
            main_mod._close_crash_hooks()

    assert faulthandler.is_enabled() is False
    assert main_mod._CRASH_FAULT_FH is None

    # Verify faulthandler.enable failure does NOT leak _CRASH_FAULT_FH
    monkeypatch.setattr(faulthandler, "enable", lambda **_kw: (_ for _ in ()).throw(OSError("fh_fail")))
    try:
        main_mod._install_crash_hooks(tmp_path / "fail_case", test_log)
        assert main_mod._CRASH_FAULT_FH is None
    finally:
        main_mod._PREV_SYS_EXCEPTHOOK = orig_sys_hook
        main_mod._PREV_THREAD_EXCEPTHOOK = orig_thread_hook
        main_mod._close_crash_hooks()
