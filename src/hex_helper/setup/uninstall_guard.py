"""Install-path guard, safe whitelist uninstaller generator, and legacy self-healer."""

from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

SAFE_UNINSTALL_MARKER = "REM HEX_SAFE_UNINSTALL_V2"
UNINSTALL_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\HexHelper"
_APP_NAME = "HexHelper"
_FORBIDDEN_BATCH_CHARS = frozenset('"\r\n\x00&|<>^%!')
_LEGACY_RMDIR_SELF_RE = re.compile(r"rmdir\s+/s\s+/q[^\r\n]*HEX_UNINST_DIR", re.IGNORECASE)
_DESKTOP_LNK_RE = re.compile(r'if\s+exist\s+"([^"\r\n]+\.lnk)"\s+del\s+/F\s+/Q', re.IGNORECASE)
_SM_DIR_LEGACY_RE = re.compile(r'if\s+exist\s+"([^"\r\n]+)"\s+rmdir\s+/S\s+/Q', re.IGNORECASE)
_SM_LNK_SAFE_RE = re.compile(r'if\s+exist\s+"([^"\r\n]+)\\HexHelper\.lnk"\s+del\s+/F\s+/Q', re.IGNORECASE)


def _has_forbidden_batch_chars(raw: str) -> bool:
    return any(ch in _FORBIDDEN_BATCH_CHARS for ch in raw)


def _validate_batch_path_chars(path: Path | str, *, label: str = "路径") -> str:
    raw = str(path).strip()
    if not raw:
        raise ValueError(f"{label}不能为空。")
    if _has_forbidden_batch_chars(raw):
        raise ValueError(f"{label}包含不支持的特殊字符: {raw!r}")
    return raw


def _get_special_folder(csidl: int) -> Path | None:
    if os.name != "nt":
        return None
    try:
        buf = ctypes.create_unicode_buffer(260)
        rc = ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        if rc == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        return None
    return None


def get_desktop_dir() -> Path:
    """Return user's Windows Desktop directory (CSIDL_DESKTOPDIRECTORY fallback ~/Desktop)."""
    folder = _get_special_folder(0x0010)
    return folder if folder is not None else (Path.home() / "Desktop")


def get_start_menu_programs_dir() -> Path:
    """Return user's Windows Start Menu Programs root directory."""
    folder = _get_special_folder(0x0002)
    if folder is not None:
        return folder
    appdata = os.environ.get("APPDATA", "").strip()
    base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def get_start_menu_app_dir(app_name: str = _APP_NAME) -> Path:
    """Return HexHelper's dedicated Start Menu subdirectory."""
    return get_start_menu_programs_dir() / app_name


def is_drive_root(path: Path | str) -> bool:
    """Return True when path is empty, a bare drive (D:), drive root (D:\\), or UNC share root."""
    raw = str(path).strip()
    if not raw:
        return True
    norm_raw = raw.replace("/", "\\").rstrip("\\")
    if not norm_raw:
        return True
    if len(norm_raw) == 2 and norm_raw[0].isalpha() and norm_raw[1] == ":":
        return True
    if norm_raw.startswith("\\\\"):
        parts = [p for p in norm_raw[2:].split("\\") if p]
        if len(parts) <= 2:
            return True
    try:
        resolved = Path(raw).resolve()
    except Exception:
        return True
    if resolved.parent == resolved:
        return True
    res_norm = os.path.normpath(str(resolved)).rstrip("\\")
    if len(res_norm) == 2 and res_norm[0].isalpha() and res_norm[1] == ":":
        return True
    if res_norm.startswith("\\\\"):
        parts = [p for p in res_norm[2:].split("\\") if p]
        if len(parts) <= 2:
            return True
    return False


def _normalize_cmp_variants(path: Path | str) -> set[str]:
    raw = str(path).strip()
    if not raw:
        return set()
    variants: set[str] = set()
    for fn in (lambda p: os.path.abspath(str(p)), lambda p: str(Path(p).resolve())):
        try:
            s = os.path.normcase(os.path.normpath(fn(raw))).rstrip("\\")
            if s:
                variants.add(s)
        except Exception:
            pass
    return variants


def _collect_protected_dirs() -> set[str]:
    """Build normalized set of Windows system and user shared root folders."""
    candidates: list[Path | str] = []

    def add_env(name: str, *subdirs: str) -> None:
        val = os.environ.get(name, "").strip()
        if not val:
            return
        base = Path(val)
        candidates.append(base)
        for sub in subdirs:
            candidates.append(base / sub)

    sys_root_val = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows").strip()
    if sys_root_val:
        sys_root = Path(sys_root_val)
        candidates.extend([sys_root, sys_root / "System32", sys_root / "SysWOW64"])
    candidates.append(r"C:\Windows")

    add_env("ProgramFiles")
    add_env("ProgramFiles(x86)")
    add_env("ProgramW6432")
    add_env("ProgramData")

    sys_drive = (os.environ.get("SystemDrive") or "C:").strip().rstrip("\\/")
    if sys_drive:
        candidates.append(f"{sys_drive}\\Users")
    candidates.append(r"C:\Users")

    home = Path.home()
    if home.parent != home:
        candidates.append(home.parent)
    candidates.append(home)
    add_env("USERPROFILE")

    desktop = get_desktop_dir()
    candidates.append(desktop)
    for sub in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive"):
        candidates.append(home / sub)

    add_env("OneDrive")
    add_env("OneDriveCommercial")
    add_env("OneDriveConsumer")
    add_env("APPDATA")
    add_env("LOCALAPPDATA", "Programs")
    add_env("TEMP")
    add_env("TMP")
    add_env("PUBLIC")

    sm_programs = get_start_menu_programs_dir()
    candidates.append(sm_programs)
    if sm_programs.parent != sm_programs:
        candidates.append(sm_programs.parent)

    protected: set[str] = set()
    for item in candidates:
        protected.update(_normalize_cmp_variants(item))
    return protected


def is_protected_system_or_shared_dir(path: Path | str) -> bool:
    """Return True when path is a drive root, Windows system folder, or user shared root."""
    if is_drive_root(path):
        return True
    protected = _collect_protected_dirs()
    return bool(_normalize_cmp_variants(path) & protected)


def validate_install_dir(install_dir: Path | str) -> Path:
    """Validate target install directory and return its resolved Path, or raise ValueError."""
    raw = _validate_batch_path_chars(install_dir, label="安装路径")
    if is_drive_root(raw) or is_protected_system_or_shared_dir(raw):
        raise ValueError(
            f"禁止直接安装到磁盘根目录或系统/公共文件夹（{raw}），请选择独立子目录（例如 D:\\HexHelper）。"
        )
    try:
        resolved = Path(raw).resolve()
    except Exception as exc:
        raise ValueError(f"无法解析安装路径（{raw}）：{exc}") from exc
    resolved_str = str(resolved)
    if _has_forbidden_batch_chars(resolved_str):
        raise ValueError(f"安装路径包含不支持的特殊字符: {resolved_str!r}")
    if is_drive_root(resolved) or is_protected_system_or_shared_dir(resolved):
        raise ValueError(
            f"禁止直接安装到磁盘根目录或系统/公共文件夹（{resolved_str}），请选择独立子目录（例如 D:\\HexHelper）。"
        )
    return resolved


def normalize_user_chosen_install_dir(chosen: Path, *, app_name: str = _APP_NAME) -> Path:
    """Auto-append app_name when user selects a drive root, shared root, or non-empty shared folder."""
    raw = str(chosen).strip()
    if len(raw) == 2 and raw[0].isalpha() and raw[1] == ":":
        base = Path(f"{raw}\\")
    else:
        base = Path(raw) if raw else Path(chosen)

    if is_drive_root(base) or is_protected_system_or_shared_dir(base):
        return base / app_name

    try:
        if base.exists() and base.is_dir():
            if (
                base.name.lower() != app_name.lower()
                and not (base / "HexHelper.exe").is_file()
                and any(base.iterdir())
            ):
                return base / app_name
    except OSError:
        pass
    return base


def _atomic_write_crlf_utf8(target: Path, text: str) -> None:
    payload = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def write_safe_uninstall_script(
    install_dir: Path,
    *,
    desktop_lnk: Path | None = None,
    start_menu_dir: Path | None = None,
    remove_registry: bool = True,
    allow_protected_for_heal: bool = False,
) -> Path:
    """Write a whitelist-only uninstall_hexhelper.cmd that never runs rmdir /S /Q on HEX_UNINST_DIR."""
    raw = _validate_batch_path_chars(install_dir, label="安装路径")
    if allow_protected_for_heal:
        if len(raw) == 2 and raw[0].isalpha() and raw[1] == ":":
            raw = f"{raw}\\"
        resolved_dir = Path(raw).resolve()
        dir_str = str(resolved_dir)
        if _has_forbidden_batch_chars(dir_str):
            raise ValueError(f"安装路径包含不支持的特殊字符: {dir_str!r}")
    else:
        resolved_dir = validate_install_dir(raw)
        dir_str = str(resolved_dir)

    target_desktop_lnk = (
        Path(desktop_lnk) if desktop_lnk is not None else (get_desktop_dir() / f"{_APP_NAME}.lnk")
    )
    target_sm_dir = (
        Path(start_menu_dir) if start_menu_dir is not None else get_start_menu_app_dir(_APP_NAME)
    )
    _validate_batch_path_chars(target_desktop_lnk, label="桌面快捷方式路径")
    _validate_batch_path_chars(target_sm_dir, label="开始菜单目录路径")

    resolved_dir.mkdir(parents=True, exist_ok=True)
    uninstall_cmd = resolved_dir / "uninstall_hexhelper.cmd"

    prefix = dir_str if dir_str.endswith("\\") else f"{dir_str}\\"
    sm_str = str(target_sm_dir)
    sm_prefix = sm_str if sm_str.endswith("\\") else f"{sm_str}\\"

    can_remove_install_dir = (not is_drive_root(resolved_dir)) and (
        not is_protected_system_or_shared_dir(resolved_dir)
    )
    can_remove_sm_dir = (not is_drive_root(target_sm_dir)) and (
        not is_protected_system_or_shared_dir(target_sm_dir)
    )

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        SAFE_UNINSTALL_MARKER,
        'cd /d "%TEMP%"',
        "setlocal EnableExtensions",
        f'set "HEX_UNINST_DIR={dir_str}"',
        'if "%HEX_UNINST_DIR%"=="" exit /b 2',
        'if "%HEX_UNINST_DIR:~-1%"==":" exit /b 2',
        "taskkill /F /IM HexHelper.exe >nul 2>&1",
        "ping 127.0.0.1 -n 2 >nul",
        f'if exist "{target_desktop_lnk}" del /F /Q "{target_desktop_lnk}" >nul 2>&1',
        f'if exist "{sm_prefix}HexHelper.lnk" del /F /Q "{sm_prefix}HexHelper.lnk" >nul 2>&1',
        f'if exist "{sm_prefix}卸载 HexHelper.lnk" del /F /Q "{sm_prefix}卸载 HexHelper.lnk" >nul 2>&1',
    ]
    if can_remove_sm_dir:
        lines.append(f'if exist "{sm_str}" rd "{sm_str}" >nul 2>&1')
    if remove_registry:
        lines.append(f'reg delete "HKCU\\{UNINSTALL_REG_KEY}" /f >nul 2>&1')

    lines.extend(
        [
            f'if exist "{prefix}HexHelper.exe" del /F /Q "{prefix}HexHelper.exe" >nul 2>&1',
            f'if exist "{prefix}apply_update.bat" del /F /Q "{prefix}apply_update.bat" >nul 2>&1',
            f'if exist "{prefix}_internal\\hex_helper" rmdir /S /Q "{prefix}_internal" >nul 2>&1',
            f'if exist "{prefix}_internal\\base_library.zip" rmdir /S /Q "{prefix}_internal" >nul 2>&1',
            f'if exist "{prefix}_internal\\packaging\\apply_update.bat" rmdir /S /Q "{prefix}_internal" >nul 2>&1',
            f'if exist "{prefix}_internal_overlay\\hex_helper" rmdir /S /Q "{prefix}_internal_overlay" >nul 2>&1',
            f'if exist "{prefix}_internal_overlay\\packaging\\apply_update.bat" rmdir /S /Q "{prefix}_internal_overlay" >nul 2>&1',
        ]
    )

    if can_remove_install_dir:
        lines.append(
            '(goto) 2>nul & del /F /Q "%~f0" >nul 2>&1 & rd "%HEX_UNINST_DIR%" >nul 2>&1 & cmd /c exit /b 0'
        )
    else:
        lines.append('(goto) 2>nul & del /F /Q "%~f0" >nul 2>&1 & cmd /c exit /b 0')

    _atomic_write_crlf_utf8(uninstall_cmd, "\n".join(lines) + "\n")
    return uninstall_cmd


def is_legacy_unsafe_uninstall_script(text: str) -> bool:
    """Return True if an existing uninstall script lacks the V2 marker or uses recursive rmdir on HEX_UNINST_DIR."""
    if not text or SAFE_UNINSTALL_MARKER not in text:
        return True
    return bool(_LEGACY_RMDIR_SELF_RE.search(text))


def _extract_existing_shortcut_targets(text: str) -> tuple[Path | None, Path | None]:
    desktop_lnk: Path | None = None
    sm_dir: Path | None = None

    m_desk = _DESKTOP_LNK_RE.search(text)
    if m_desk:
        cand = m_desk.group(1).strip()
        if cand and not _has_forbidden_batch_chars(cand):
            desktop_lnk = Path(cand)

    m_sm = _SM_DIR_LEGACY_RE.search(text)
    if m_sm:
        cand_sm = m_sm.group(1).strip()
        if cand_sm and "_internal" not in cand_sm.lower() and not _has_forbidden_batch_chars(cand_sm):
            sm_dir = Path(cand_sm)
    if sm_dir is None:
        m_sm_safe = _SM_LNK_SAFE_RE.search(text)
        if m_sm_safe:
            cand_sm = m_sm_safe.group(1).strip()
            if cand_sm and not _has_forbidden_batch_chars(cand_sm):
                sm_dir = Path(cand_sm)
    return desktop_lnk, sm_dir


def heal_legacy_uninstall_script(app_dir: Path | None = None) -> bool:
    """Detect and atomically replace a legacy destructive uninstall_hexhelper.cmd in app_dir."""
    if app_dir is None:
        if not getattr(sys, "frozen", False):
            return False
        resolved_dir = Path(sys.executable).resolve().parent
    else:
        resolved_dir = Path(app_dir).resolve()

    uninstall_cmd = resolved_dir / "uninstall_hexhelper.cmd"
    if not uninstall_cmd.is_file():
        return False

    try:
        text = uninstall_cmd.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    if not is_legacy_unsafe_uninstall_script(text):
        return False

    desktop_lnk, sm_dir = _extract_existing_shortcut_targets(text)
    write_safe_uninstall_script(
        resolved_dir,
        desktop_lnk=desktop_lnk,
        start_menu_dir=sm_dir,
        remove_registry=True,
        allow_protected_for_heal=True,
    )
    logger.warning("Replaced legacy unsafe uninstall_hexhelper.cmd at %s", uninstall_cmd)
    return True
