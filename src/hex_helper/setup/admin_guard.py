"""Non-admin launch guard using explorer.exe token downgrade on Windows."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from collections.abc import Sequence

logger = logging.getLogger(__name__)

UNELEVATED_RELAUNCH_FLAG = "--unelevated-relaunch"
ELEVATION_WARNING_TEXT = "当前以管理员权限运行，建议改为普通用户启动以降低国服风控误报风险"

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_DUPLICATE = 0x0002
_TOKEN_QUERY = 0x0008
_MAXIMUM_ALLOWED = 0x02000000
_SECURITY_IMPERSONATION = 2
_TOKEN_PRIMARY = 1
_TOKEN_ELEVATION_CLASS = 20
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def _get_pid_session_id(pid: int) -> int | None:
    """Return the Windows Terminal Services session ID for pid, or None if unavailable."""
    if os.name != "nt" or pid <= 0:
        return None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
        sid = wintypes.DWORD(0)
        if kernel32.ProcessIdToSessionId(int(pid), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:
        pass
    return None


def _get_current_session_id() -> int | None:
    if os.name != "nt":
        return None
    return _get_pid_session_id(os.getpid())


def _is_token_elevated(advapi32: object, h_token: object) -> bool | None:
    """Return True if token is elevated, False if non-elevated, None if query fails."""
    try:
        from ctypes import wintypes

        elev = wintypes.DWORD(0)
        ret_len = wintypes.DWORD(0)
        ok = advapi32.GetTokenInformation(  # type: ignore[attr-defined]
            h_token,
            _TOKEN_ELEVATION_CLASS,
            ctypes.byref(elev),
            ctypes.sizeof(elev),
            ctypes.byref(ret_len),
        )
        if not ok:
            return None
        return bool(elev.value)
    except Exception:
        return None


def is_process_elevated() -> bool:
    """Return True iff the current Windows process holds administrator privileges."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _find_explorer_pids() -> list[int]:
    """Locate running explorer.exe PIDs in the current Windows session via optional psutil."""
    try:
        import psutil
    except ImportError:
        logger.warning("psutil unavailable; cannot locate explorer.exe for unelevated relaunch")
        return []
    cur_sid = _get_current_session_id()
    pids: list[int] = []
    try:
        for proc in psutil.process_iter(["pid", "name"]):
            info = proc.info or {}
            name = str(info.get("name") or "").lower()
            pid = info.get("pid")
            if name == "explorer.exe" and isinstance(pid, int) and pid > 0:
                if cur_sid is not None:
                    proc_sid = _get_pid_session_id(pid)
                    if proc_sid is not None and proc_sid != cur_sid:
                        continue
                pids.append(pid)
    except Exception as exc:
        logger.warning("Failed to enumerate explorer.exe processes: %s", exc)
        return []
    return pids


def _build_relaunch_command(argv: Sequence[str]) -> tuple[str, str]:
    """Build (application_path, command_line) ensuring UNELEVATED_RELAUNCH_FLAG is present."""
    exe = str(sys.executable)
    raw_args = [str(arg) for arg in argv]

    if getattr(sys, "frozen", False):
        if raw_args and (
            raw_args[0].lower().endswith(".exe")
            or os.path.normcase(os.path.abspath(raw_args[0])) == os.path.normcase(os.path.abspath(exe))
        ):
            full_args = [exe, *raw_args[1:]]
        else:
            full_args = [exe, *raw_args]
    else:
        if raw_args and os.path.normcase(os.path.abspath(raw_args[0])) == os.path.normcase(os.path.abspath(exe)):
            full_args = list(raw_args)
        else:
            full_args = [exe, *raw_args]

    if UNELEVATED_RELAUNCH_FLAG not in full_args:
        full_args.append(UNELEVATED_RELAUNCH_FLAG)
    return exe, subprocess.list2cmdline(full_args)


def _is_valid_handle(handle: object) -> bool:
    val = getattr(handle, "value", handle)
    return isinstance(val, int) and val != 0 and val != _INVALID_HANDLE_VALUE


def relaunch_unelevated(argv: Sequence[str]) -> bool:
    """Relaunch self using explorer.exe's primary token on Windows; return True on success."""
    if os.name != "nt":
        return False

    explorer_pids = _find_explorer_pids()
    if not explorer_pids:
        logger.warning("No running explorer.exe found; cannot relaunch unelevated")
        return False

    from ctypes import wintypes

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.DuplicateTokenEx.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.DuplicateTokenEx.restype = wintypes.BOOL
        advapi32.CreateProcessWithTokenW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOW),
            ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        advapi32.CreateProcessWithTokenW.restype = wintypes.BOOL
    except Exception as exc:
        logger.warning("Failed to bind Win32 APIs for unelevated relaunch: %s", exc)
        return False

    app_exe, cmdline = _build_relaunch_command(argv)
    try:
        cwd = (os.path.dirname(app_exe) or None) if getattr(sys, "frozen", False) else (os.getcwd() or None)
    except OSError:
        cwd = None

    for pid in explorer_pids:
        h_proc: int | None = None
        h_token = wintypes.HANDLE()
        h_primary = wintypes.HANDLE()
        pi = _PROCESS_INFORMATION()
        try:
            h_proc = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not _is_valid_handle(h_proc):
                logger.warning(
                    "OpenProcess(explorer pid=%s) failed (winerr=%s)",
                    pid,
                    ctypes.get_last_error(),
                )
                continue

            if not advapi32.OpenProcessToken(
                h_proc,
                _TOKEN_DUPLICATE | _TOKEN_QUERY,
                ctypes.byref(h_token),
            ) or not _is_valid_handle(h_token):
                logger.warning(
                    "OpenProcessToken(explorer pid=%s) failed (winerr=%s)",
                    pid,
                    ctypes.get_last_error(),
                )
                continue

            if _is_token_elevated(advapi32, h_token) is True:
                logger.info(
                    "Skipping explorer pid=%s for unelevated relaunch because explorer token is also elevated",
                    pid,
                )
                continue

            if not advapi32.DuplicateTokenEx(
                h_token,
                _MAXIMUM_ALLOWED,
                None,
                _SECURITY_IMPERSONATION,
                _TOKEN_PRIMARY,
                ctypes.byref(h_primary),
            ) or not _is_valid_handle(h_primary):
                logger.warning(
                    "DuplicateTokenEx(explorer pid=%s) failed (winerr=%s)",
                    pid,
                    ctypes.get_last_error(),
                )
                continue

            si = _STARTUPINFOW()
            si.cb = ctypes.sizeof(_STARTUPINFOW)
            cmd_buf = ctypes.create_unicode_buffer(cmdline)
            ok = advapi32.CreateProcessWithTokenW(
                h_primary,
                0,
                app_exe,
                cmd_buf,
                0,
                None,
                cwd,
                ctypes.byref(si),
                ctypes.byref(pi),
            )
            if not ok:
                logger.warning(
                    "CreateProcessWithTokenW(explorer pid=%s) failed (winerr=%s)",
                    pid,
                    ctypes.get_last_error(),
                )
                continue

            logger.info("Relaunched unelevated process via explorer.exe token (child_pid=%s)", pi.dwProcessId)
            return True
        except Exception as exc:
            logger.warning("Unelevated relaunch via explorer pid=%s failed: %s", pid, exc)
        finally:
            if _is_valid_handle(pi.hThread):
                kernel32.CloseHandle(pi.hThread)
            if _is_valid_handle(pi.hProcess):
                kernel32.CloseHandle(pi.hProcess)
            if _is_valid_handle(h_primary):
                kernel32.CloseHandle(h_primary)
            if _is_valid_handle(h_token):
                kernel32.CloseHandle(h_token)
            if _is_valid_handle(h_proc):
                kernel32.CloseHandle(h_proc)

    return False


def guard_non_admin_launch(
    argv: Sequence[str],
    *,
    disabled_env: str = "HEX_SKIP_ADMIN_GUARD",
) -> tuple[bool, str]:
    """Check admin elevation and downgrade via explorer.exe token if needed.

    Returns (should_exit_parent, warning_text).
    """
    if os.environ.get(disabled_env) == "1" or UNELEVATED_RELAUNCH_FLAG in argv:
        return False, ""
    if not is_process_elevated():
        return False, ""
    if relaunch_unelevated(argv):
        return True, ""
    return False, ELEVATION_WARNING_TEXT
