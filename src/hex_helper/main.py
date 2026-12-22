"""HexHelper desktop entrypoint with Windows single-instance mutex, preflight check, and logging."""

from __future__ import annotations

import argparse
import ctypes
import faulthandler
import inspect
import json
import logging
import os
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, TextIO

from hex_helper.config import get_app_data_dir, load_config, save_config
from hex_helper.edition import is_commercial_edition, is_devlab_allowed
from hex_helper.logging_ring import install_match_log_handler, sanitize_log_text
from hex_helper.setup.preflight import run_windows_preflight


_CRASH_FAULT_FH: TextIO | None = None
_PREV_SYS_EXCEPTHOOK: Any = None
_PREV_THREAD_EXCEPTHOOK: Any = None
_QUOTED_WIN_USER_PATH_RE = re.compile(r'(?i)(["\'][A-Z]:[/\\]Users[/\\])[^/\\"\'<>|:*?\r\n]+(?=[/\\])')
_WIN_USER_PATH_RE = re.compile(r'(?i)([A-Z]:[/\\]Users[/\\])[^/\\\s"\'<>|]+')


def _sanitize_crash_text(text: str) -> str:
    cleaned = sanitize_log_text(text)
    cleaned = _QUOTED_WIN_USER_PATH_RE.sub(r"\1<USER>", cleaned)
    return _WIN_USER_PATH_RE.sub(r"\1<USER>", cleaned)


def _install_crash_hooks(data_dir: Path, log: logging.Logger) -> None:
    """Enable native faulthandler dump + unhandled Python exception hooks for primary instance."""
    global _CRASH_FAULT_FH, _PREV_SYS_EXCEPTHOOK, _PREV_THREAD_EXCEPTHOOK
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    crash_path = log_dir / "crash_fault.log"
    prev_path = log_dir / "crash_fault.prev.log"
    try:
        if crash_path.is_file() and crash_path.stat().st_size > 0:
            raw_prev = crash_path.read_text(encoding="utf-8", errors="replace").strip()
            if raw_prev:
                snippet = _sanitize_crash_text(raw_prev[:3500])
                log.error("Previous native crash dump detected (%s):\n%s", crash_path.name, snippet)
                try:
                    prev_path.write_text(_sanitize_crash_text(raw_prev[:32768]), encoding="utf-8")
                except Exception:
                    pass
    except Exception:
        log.debug("Failed reading previous crash_fault.log", exc_info=True)

    fh: TextIO | None = None
    try:
        if _CRASH_FAULT_FH is not None:
            try:
                faulthandler.disable()
            except Exception:
                pass
            try:
                _CRASH_FAULT_FH.close()
            except Exception:
                pass
            _CRASH_FAULT_FH = None
        fh = crash_path.open("w", encoding="utf-8", errors="replace")
        faulthandler.enable(file=fh, all_threads=True)
        _CRASH_FAULT_FH = fh
        fh = None
    except Exception:
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass
        log.debug("Failed enabling faulthandler crash dump", exc_info=True)

    if _PREV_SYS_EXCEPTHOOK is None:
        _PREV_SYS_EXCEPTHOOK = sys.excepthook

        def _sys_hook(exc_type: type[BaseException], exc_val: BaseException, exc_tb: Any) -> None:
            if isinstance(exc_type, type) and not issubclass(exc_type, KeyboardInterrupt):
                try:
                    log.critical("Unhandled main-thread exception", exc_info=(exc_type, exc_val, exc_tb))
                    for h in logging.getLogger().handlers:
                        try:
                            h.flush()
                        except Exception:
                            pass
                except Exception:
                    pass
            prev = _PREV_SYS_EXCEPTHOOK
            if callable(prev):
                prev(exc_type, exc_val, exc_tb)

        sys.excepthook = _sys_hook

    if _PREV_THREAD_EXCEPTHOOK is None and hasattr(threading, "excepthook"):
        _PREV_THREAD_EXCEPTHOOK = threading.excepthook

        def _thread_hook(args: Any) -> None:
            exc_type = getattr(args, "exc_type", Exception)
            if isinstance(exc_type, type) and not issubclass(exc_type, KeyboardInterrupt):
                try:
                    tname = getattr(getattr(args, "thread", None), "name", "unknown")
                    log.critical(
                        "Unhandled exception in background thread %s",
                        tname,
                        exc_info=(exc_type, getattr(args, "exc_value", None), getattr(args, "exc_traceback", None)),
                    )
                    for h in logging.getLogger().handlers:
                        try:
                            h.flush()
                        except Exception:
                            pass
                except Exception:
                    pass
            prev = _PREV_THREAD_EXCEPTHOOK
            if callable(prev):
                prev(args)

        threading.excepthook = _thread_hook


def _close_crash_hooks() -> None:
    """Disable faulthandler, close crash_fault.log handle, and restore exception hooks cleanly."""
    global _CRASH_FAULT_FH, _PREV_SYS_EXCEPTHOOK, _PREV_THREAD_EXCEPTHOOK
    try:
        if faulthandler.is_enabled():
            faulthandler.disable()
    except Exception:
        pass
    if _CRASH_FAULT_FH is not None:
        try:
            _CRASH_FAULT_FH.flush()
            _CRASH_FAULT_FH.close()
        except Exception:
            pass
        _CRASH_FAULT_FH = None
    if _PREV_SYS_EXCEPTHOOK is not None:
        sys.excepthook = _PREV_SYS_EXCEPTHOOK
        _PREV_SYS_EXCEPTHOOK = None
    if _PREV_THREAD_EXCEPTHOOK is not None and hasattr(threading, "excepthook"):
        threading.excepthook = _PREV_THREAD_EXCEPTHOOK
        _PREV_THREAD_EXCEPTHOOK = None


def _setup_logging() -> None:
    data_dir = get_app_data_dir()
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            log_dir / "hex_helper.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
    ]
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )
    install_match_log_handler(data_dir=data_dir)
    # Silence noisy per-second 2999/LCU httpx request logs so hex_helper.log stays clean & actionable
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def _show_fatal_box(title: str, text: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def _resolve_single_instance_mutex_name() -> str:
    return (os.environ.get("HEX_SINGLE_INSTANCE_MUTEX") or "").strip() or "Local\\HexHelperSingleInstance"


def _acquire_single_instance_mutex(mutex_name: str | None = None) -> int | None:
    from hex_helper.ui.win32_window import acquire_single_instance_mutex

    return acquire_single_instance_mutex(mutex_name or _resolve_single_instance_mutex_name())


def _run_preflight_cli(report_out: str | None) -> int:
    data_dir = get_app_data_dir()
    config_path = data_dir / "config.json"
    cfg = load_config(config_path)
    report = run_windows_preflight(cfg, data_dir)
    if report.lol_install is not None:
        save_config(cfg, config_path)
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2)
    if report_out:
        out_path = Path(report_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    if sys.stdout is not None:
        if hasattr(sys.stdout, "reconfigure"):
            try:
                sys.stdout.reconfigure(encoding="utf-8")
            except Exception:
                pass
        print(payload)
    return 0


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="HexHelper - ARAM Mayhem overlay assistant")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to system tray")
    parser.add_argument(
        "--preflight-check-only",
        action="store_true",
        help="Run Windows dependency preflight, output JSON report, and exit without GUI",
    )
    parser.add_argument(
        "--preflight-report-out",
        default="",
        help="Optional output JSON file path for --preflight-check-only",
    )
    parser.add_argument(
        "--no-wizard",
        action="store_true",
        help="Skip the first-run setup wizard dialog on startup",
    )
    parser.add_argument(
        "--devlab",
        action="store_true",
        help="Enable local DevLab flight recorder (non-commercial dev builds only)",
    )
    parser.add_argument(
        "--devlab-roi-snapshots",
        action="store_true",
        help="Enable bounded anomaly ROI crop snapshots in DevLab mode",
    )
    parser.add_argument(
        "--devlab-debug",
        action="store_true",
        help="Enable isolated per-match DEBUG runtime log in DevLab mode",
    )
    parser.add_argument(
        "--unelevated-relaunch",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser


def resolve_devlab_flags(args: argparse.Namespace) -> dict[str, bool]:
    """Resolve effective DevLab flags, unconditionally returning False in commercial builds."""
    if is_commercial_edition() or not is_devlab_allowed():
        return {
            "devlab": False,
            "devlab_roi_snapshots": False,
            "devlab_debug": False,
        }
    return {
        "devlab": bool(getattr(args, "devlab", False)) or _env_truthy("HEX_DEVLAB"),
        "devlab_roi_snapshots": bool(getattr(args, "devlab_roi_snapshots", False)) or _env_truthy("HEX_DEVLAB_ROI"),
        "devlab_debug": bool(getattr(args, "devlab_debug", False)) or _env_truthy("HEX_DEVLAB_DEBUG"),
    }


def main(argv: list[str] | None = None) -> int:
    try:
        from hex_helper.cloud.updater import apply_pending_internal_overlay

        apply_pending_internal_overlay()
    except Exception:
        pass

    effective_argv = list(sys.argv[1:]) if argv is None else list(argv)
    parser = build_arg_parser()
    args = parser.parse_args(effective_argv)

    if args.preflight_check_only:
        return _run_preflight_cli(args.preflight_report_out or None)

    elevation_warning = ""
    try:
        from hex_helper.setup.admin_guard import guard_non_admin_launch

        should_exit_elevated, elevation_warning = guard_non_admin_launch(effective_argv)
        if should_exit_elevated:
            return 0
    except Exception:
        elevation_warning = ""

    devlab_flags = resolve_devlab_flags(args)

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog

    from hex_helper.app import HexHelperController
    from hex_helper.ui.setup_wizard import SetupWizardDialog
    from hex_helper.ui.theme import init_hextech_fonts, load_app_icon
    from hex_helper.ui.win32_window import (
        close_win32_handle,
        create_wake_event,
        derive_wake_event_name,
        signal_wake_event,
    )

    _setup_logging()
    logger = logging.getLogger(__name__)
    if getattr(args, "unelevated_relaunch", False):
        logger.info("Started via non-admin relaunch guard (--unelevated-relaunch)")
    elif elevation_warning:
        logger.warning("Admin launch guard active: %s", elevation_warning)
    try:
        from hex_helper.setup.uninstall_guard import heal_legacy_uninstall_script

        if heal_legacy_uninstall_script():
            logger.warning("Self-healed legacy uninstall_hexhelper.cmd to safe whitelist-only uninstaller")
    except Exception:
        logger.warning("Failed checking/healing legacy uninstall_hexhelper.cmd", exc_info=True)
    mutex_name = _resolve_single_instance_mutex_name()
    wake_name = derive_wake_event_name(mutex_name)
    mutex = _acquire_single_instance_mutex(mutex_name)
    if mutex is None:
        signaled = signal_wake_event(wake_name)
        logger.info("HexHelper is already running; signaled existing instance to wake (signaled=%s).", signaled)
        return 0

    wake_event = create_wake_event(wake_name)
    controller = None
    try:
        data_dir = get_app_data_dir()
        _install_crash_hooks(data_dir, logger)
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HexHelper.AramMayhem.Client.1")
        except Exception:
            pass

        config_path = data_dir / "config.json"
        had_config = config_path.exists()
        cfg = load_config(config_path)
        report = run_windows_preflight(cfg, data_dir)
        if report.lol_install is not None or not had_config:
            save_config(cfg, config_path)

        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        qt_app = QApplication(sys.argv)
        init_hextech_fonts()
        qt_app.setWindowIcon(load_app_icon())
        qt_app.setQuitOnLastWindowClosed(False)

        if not args.no_wizard and (not had_config or not report.all_critical_ok or not cfg.lockfile_path):
            wizard = SetupWizardDialog(cfg, report, data_dir)
            if wizard.exec() != QDialog.DialogCode.Accepted:
                return 0

        try:
            controller_kwargs: dict[str, Any] = {"show_lookup_on_start": not args.minimized}
            sig_params = inspect.signature(HexHelperController.__init__).parameters
            if "wake_event_handle" in sig_params and wake_event:
                controller_kwargs["wake_event_handle"] = wake_event
            if elevation_warning and "elevation_warning" in sig_params:
                controller_kwargs["elevation_warning"] = elevation_warning
            if not is_commercial_edition() and is_devlab_allowed():
                if devlab_flags["devlab"]:
                    os.environ["HEX_DEVLAB"] = "1"
                if devlab_flags["devlab_roi_snapshots"]:
                    os.environ["HEX_DEVLAB_ROI"] = "1"
                if devlab_flags["devlab_debug"]:
                    os.environ["HEX_DEVLAB_DEBUG"] = "1"
                if "devlab_enabled" in sig_params:
                    controller_kwargs["devlab_enabled"] = devlab_flags["devlab"]
                if "devlab_roi_snapshots" in sig_params:
                    controller_kwargs["devlab_roi_snapshots"] = devlab_flags["devlab_roi_snapshots"]
                if "devlab_debug_log" in sig_params:
                    controller_kwargs["devlab_debug_log"] = devlab_flags["devlab_debug"]
            controller = HexHelperController(qt_app, **controller_kwargs)
            port_info = controller.bridge.bound_port if controller.bridge is not None else "cloud"
            logger.info("HexHelper started successfully (mode=%s)", port_info)
        except Exception as exc:
            logger.exception("HexHelper failed during startup")
            _show_fatal_box("HexHelper 启动失败", f"启动异常：{exc}\n请查看日志：{get_app_data_dir() / 'logs' / 'hex_helper.log'}")
            return 1

        return qt_app.exec()
    finally:
        try:
            if controller is not None:
                controller.shutdown()
        finally:
            _close_crash_hooks()
            close_win32_handle(wake_event)
            close_win32_handle(mutex)


if __name__ == "__main__":
    sys.exit(main())
