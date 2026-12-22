"""Standalone offline GUI & CLI entrypoint for HexBuildCalibrator (Patch 26.24)."""

from __future__ import annotations

import argparse
import ctypes
import json
from pathlib import Path
import sys
from typing import Any

from hex_helper.calibrator.baseline_loader import (
    load_offline_baseline,
    resolve_bundled_seed_dir,
    resolve_workspace_dir,
)
from hex_helper.calibrator.logger_store import CalibrationLoggerStore


def _enable_windows_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness on Windows before Qt application initialization."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "HexHelper.BuildCalibrator.2624"
        )
    except Exception:
        pass


def _print_json(payload: dict[str, Any]) -> None:
    """Write UTF-8 JSON status safely even under windowed PyInstaller builds."""
    if sys.stdout is None:
        return
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="HexBuildCalibrator - Offline Patch 26.24 Build Calibration Tool",
    )
    parser.add_argument(
        "--seed-dir",
        default="",
        help="Optional explicit path to offline bundled_seed / calibrator_seed directory",
    )
    parser.add_argument(
        "--workspace-dir",
        default="",
        help="Optional explicit persistent workspace directory for state & event logs",
    )
    parser.add_argument(
        "--smoke-export",
        default="",
        help="Non-interactive smoke test: ensure at least 1 persisted entry or export workspace to .zip and exit 0",
    )
    parser.add_argument(
        "--smoke-screenshot",
        default="",
        help="Render live main window, verify buttons unclipped, and save PNG screenshot",
    )
    parser.add_argument(
        "--smoke-exit",
        action="store_true",
        help="Automatically exit cleanly after --smoke-screenshot / smoke checks complete",
    )
    return parser


def _ensure_smoke_seed_edit(store: CalibrationLoggerStore) -> None:
    """Record one deterministic real calibration write if the smoke workspace is brand new."""
    stats = store.get_progress_stats()
    if stats["total_touched"] > 0:
        return
    if store.baseline.special_records:
        first = store.baseline.special_records[0]
        store.record_open_target("special_augment", first.target_id)
        store.mark_confirmed_as_is("special_augment", first.target_id)
        store.record_dwell("special_augment", first.target_id, 120)
    elif store.baseline.hero_records:
        first = store.baseline.hero_records[0]
        store.record_open_target("hero", first.target_id)
        store.mark_confirmed_as_is("hero", first.target_id)
        store.record_dwell("hero", first.target_id, 120)


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    seed_dir = resolve_bundled_seed_dir(Path(args.seed_dir) if args.seed_dir else None)
    workspace_dir = resolve_workspace_dir(
        Path(args.workspace_dir) if args.workspace_dir else None
    )

    baseline = load_offline_baseline(seed_dir=seed_dir)
    store = CalibrationLoggerStore(workspace_dir=workspace_dir, baseline=baseline)

    # Pure non-interactive CLI export smoke mode (no GUI window required)
    if args.smoke_export and not args.smoke_screenshot and not args.smoke_exit:
        _ensure_smoke_seed_edit(store)
        out_zip = store.export_feedback_zip(Path(args.smoke_export))
        stats = store.get_progress_stats()
        _print_json(
            {
                "ok": True,
                "mode": "smoke_export",
                "patch": baseline.patch,
                "seed_dir": str(seed_dir),
                "workspace_dir": str(workspace_dir),
                "zip_path": str(out_zip),
                "zip_size_bytes": out_zip.stat().st_size if out_zip.is_file() else 0,
                "special_total": len(baseline.special_records),
                "hero_total": len(baseline.hero_records),
                "progress": stats,
            }
        )
        return 0

    _enable_windows_dpi_awareness()

    from PySide6.QtCore import QEventLoop, Qt, QTimer
    from PySide6.QtWidgets import QApplication

    from hex_helper.calibrator.ui.calibrator_window import CalibratorMainWindow
    from hex_helper.ui.theme import init_hextech_fonts, load_app_icon

    existing_app = QApplication.instance()
    created_app = existing_app is None
    if created_app:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        qt_app = QApplication([sys.argv[0]] if sys.argv else ["HexBuildCalibrator"])
    else:
        qt_app = existing_app  # type: ignore[assignment]

    init_hextech_fonts()
    qt_app.setWindowIcon(load_app_icon())

    window = CalibratorMainWindow(baseline=baseline, store=store)
    window.show()

    need_smoke_timer = bool(args.smoke_screenshot or args.smoke_exit)
    if not need_smoke_timer:
        return int(qt_app.exec())

    smoke_result: dict[str, Any] = {"ok": True, "exit_code": 0}
    local_loop = QEventLoop() if not created_app else None

    def _finish_smoke_loop(code: int) -> None:
        smoke_result["exit_code"] = code
        if local_loop is not None:
            local_loop.quit()
        else:
            qt_app.exit(code)

    def _run_smoke_actions() -> None:
        qt_app.processEvents()
        unclipped_ok, clip_issues = window.check_header_buttons_unclipped()
        payload: dict[str, Any] = {
            "ok": unclipped_ok,
            "mode": "smoke_gui",
            "patch": baseline.patch,
            "seed_dir": str(seed_dir),
            "workspace_dir": str(workspace_dir),
            "window_size": [window.width(), window.height()],
            "buttons_unclipped": unclipped_ok,
            "clip_issues": clip_issues,
            "special_total": len(baseline.special_records),
            "hero_total": len(baseline.hero_records),
        }

        if args.smoke_screenshot:
            shot_path = Path(args.smoke_screenshot)
            shot_path.parent.mkdir(parents=True, exist_ok=True)
            pixmap = window.grab()
            saved_ok = pixmap.save(str(shot_path), "PNG")
            payload["screenshot_path"] = str(shot_path)
            payload["screenshot_saved"] = bool(saved_ok)
            payload["screenshot_size"] = [pixmap.width(), pixmap.height()]
            if not saved_ok or pixmap.isNull():
                payload["ok"] = False

        if args.smoke_export:
            _ensure_smoke_seed_edit(store)
            out_zip = window.export_to_path(Path(args.smoke_export))
            payload["zip_path"] = str(out_zip)
            payload["zip_size_bytes"] = out_zip.stat().st_size if out_zip.is_file() else 0

        payload["progress"] = store.get_progress_stats()
        _print_json(payload)

        if args.smoke_exit:
            window.close()
            _finish_smoke_loop(0 if payload["ok"] else 1)

    QTimer.singleShot(120, _run_smoke_actions)

    if local_loop is not None:
        local_loop.exec()
        return int(smoke_result["exit_code"])
    return int(qt_app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
