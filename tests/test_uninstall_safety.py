from __future__ import annotations

import importlib.util
import io
import os
import re
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from hex_helper.cloud import updater
from hex_helper.setup.uninstall_guard import (
    SAFE_UNINSTALL_MARKER,
    get_desktop_dir,
    heal_legacy_uninstall_script,
    is_drive_root,
    is_legacy_unsafe_uninstall_script,
    is_protected_system_or_shared_dir,
    normalize_user_chosen_install_dir,
    validate_install_dir,
    write_safe_uninstall_script,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_installer_gui():
    spec = importlib.util.spec_from_file_location(
        "hex_installer_gui_safety", REPO_ROOT / "packaging" / "installer_gui.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_validate_install_dir_blocks_roots_shared_dirs_and_special_chars(tmp_path: Path) -> None:
    assert is_drive_root(Path("C:\\"))
    assert is_drive_root(Path("D:\\"))
    assert is_drive_root(Path("D:"))
    assert is_drive_root("\\\\server\\share")
    assert not is_drive_root(Path("D:\\HexHelper"))

    protected_samples: list[Path | str] = [
        "C:\\",
        "D:\\",
        "D:",
        "\\\\fileserver\\public",
        Path(os.environ.get("SystemRoot", r"C:\Windows")),
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",
        Path.home(),
        get_desktop_dir(),
        Path.home() / "Downloads",
    ]
    for env_key in ("ProgramFiles", "LOCALAPPDATA", "APPDATA", "TEMP", "PUBLIC"):
        val = os.environ.get(env_key, "").strip()
        if val:
            protected_samples.append(Path(val))
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        protected_samples.append(Path(local_app) / "Programs")

    for bad in protected_samples:
        assert is_protected_system_or_shared_dir(bad), f"Expected protected: {bad}"
        with pytest.raises(ValueError, match="禁止直接安装"):
            validate_install_dir(bad)

    for bad_char_name in ('bad"dir', "bad&dir", "bad%dir", "bad|dir", "bad!dir"):
        with pytest.raises(ValueError):
            validate_install_dir(tmp_path / bad_char_name)

    good_spaced = tmp_path / "Program Files" / "Hex Helper (Test)"
    good_cn = tmp_path / "海克斯助手 (正式版)"
    assert validate_install_dir(good_spaced) == good_spaced.resolve()
    assert validate_install_dir(good_cn) == good_cn.resolve()


def test_normalize_user_chosen_install_dir(tmp_path: Path) -> None:
    assert normalize_user_chosen_install_dir(Path("D:\\")) == Path("D:\\HexHelper")
    assert normalize_user_chosen_install_dir(Path("D:")) == Path("D:\\HexHelper")

    desktop = get_desktop_dir()
    assert normalize_user_chosen_install_dir(desktop) == desktop / "HexHelper"

    games_dir = tmp_path / "Games"
    games_dir.mkdir(parents=True)
    (games_dir / "steam_app.txt").write_text("keep", encoding="utf-8")
    assert normalize_user_chosen_install_dir(games_dir) == games_dir / "HexHelper"

    empty_dir = tmp_path / "CleanFolder"
    empty_dir.mkdir(parents=True)
    assert normalize_user_chosen_install_dir(empty_dir) == empty_dir

    named_dir = games_dir / "HexHelper"
    named_dir.mkdir(parents=True)
    (named_dir / "other.txt").write_text("note", encoding="utf-8")
    assert normalize_user_chosen_install_dir(named_dir) == named_dir

    existing_install = tmp_path / "CustomLoc"
    existing_install.mkdir(parents=True)
    (existing_install / "HexHelper.exe").write_bytes(b"MZ")
    (existing_install / "foreign.txt").write_text("ok", encoding="utf-8")
    assert normalize_user_chosen_install_dir(existing_install) == existing_install


def test_safe_uninstall_preserves_foreign_files_in_shared_dir_via_real_cmd(tmp_path: Path) -> None:
    shared_dir = tmp_path / "Shared Games (Test)"
    (shared_dir / "_internal" / "hex_helper").mkdir(parents=True)
    (shared_dir / "_internal" / "base_library.zip").write_bytes(b"PK")
    (shared_dir / "_internal" / "hex_helper" / "main.py").write_text("pass", encoding="utf-8")
    (shared_dir / "HexHelper.exe").write_bytes(b"MZ")
    (shared_dir / "apply_update.bat").write_text("@echo off\r\n", encoding="utf-8")

    foreign_file = shared_dir / "important_other_app.txt"
    foreign_file.write_text("never-delete-user-data", encoding="utf-8")
    foreign_sub = shared_dir / "other_app" / "data.bin"
    foreign_sub.parent.mkdir(parents=True)
    foreign_sub.write_bytes(b"\x01\x02\x03\x04")

    fake_desktop_lnk = tmp_path / "Desk" / "HexHelper.lnk"
    fake_desktop_lnk.parent.mkdir(parents=True)
    fake_desktop_lnk.write_bytes(b"LNK")

    fake_sm_dir = tmp_path / "StartMenu" / "HexHelper"
    fake_sm_dir.mkdir(parents=True)
    (fake_sm_dir / "HexHelper.lnk").write_bytes(b"LNK")
    (fake_sm_dir / "卸载 HexHelper.lnk").write_bytes(b"LNK")

    uninstall_cmd = write_safe_uninstall_script(
        shared_dir,
        desktop_lnk=fake_desktop_lnk,
        start_menu_dir=fake_sm_dir,
        remove_registry=False,
    )
    cmd_text = uninstall_cmd.read_text(encoding="utf-8")
    assert SAFE_UNINSTALL_MARKER in cmd_text
    assert not is_legacy_unsafe_uninstall_script(cmd_text)
    assert not re.search(r"rmdir\s+/s\s+/q[^\r\n]*HEX_UNINST_DIR", cmd_text, re.IGNORECASE)

    subprocess.run(["cmd.exe", "/c", str(uninstall_cmd)], cwd=str(shared_dir), check=True)

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and (
        (shared_dir / "HexHelper.exe").exists() or uninstall_cmd.exists() or (shared_dir / "_internal").exists()
    ):
        time.sleep(0.1)

    assert not (shared_dir / "HexHelper.exe").exists()
    assert not (shared_dir / "apply_update.bat").exists()
    assert not (shared_dir / "_internal").exists()
    assert not uninstall_cmd.exists()
    assert not fake_desktop_lnk.exists()
    assert not fake_sm_dir.exists()

    assert shared_dir.is_dir()
    assert foreign_file.read_text(encoding="utf-8") == "never-delete-user-data"
    assert foreign_sub.read_bytes() == b"\x01\x02\x03\x04"


def test_safe_uninstall_removes_empty_dedicated_dir_via_real_cmd(tmp_path: Path) -> None:
    dedicated_dir = tmp_path / "Apps" / "Hex Helper (Dedicated)"
    (dedicated_dir / "_internal" / "packaging").mkdir(parents=True)
    (dedicated_dir / "_internal" / "packaging" / "apply_update.bat").write_text("@echo off\r\n", encoding="utf-8")
    (dedicated_dir / "HexHelper.exe").write_bytes(b"MZ")

    fake_desktop_lnk = tmp_path / "Desk2" / "HexHelper.lnk"
    fake_desktop_lnk.parent.mkdir(parents=True)
    fake_desktop_lnk.write_bytes(b"LNK")
    fake_sm_dir = tmp_path / "StartMenu2" / "HexHelper"
    fake_sm_dir.mkdir(parents=True)
    (fake_sm_dir / "HexHelper.lnk").write_bytes(b"LNK")

    uninstall_cmd = write_safe_uninstall_script(
        dedicated_dir,
        desktop_lnk=fake_desktop_lnk,
        start_menu_dir=fake_sm_dir,
        remove_registry=False,
    )
    subprocess.run(["cmd.exe", "/c", str(uninstall_cmd)], cwd=str(dedicated_dir), check=True)

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and dedicated_dir.exists():
        time.sleep(0.1)

    assert not dedicated_dir.exists()
    assert not fake_desktop_lnk.exists()
    assert not fake_sm_dir.exists()


def test_heal_legacy_uninstall_script_neutralizes_dangerous_cmd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    portable_dir = tmp_path / "PortableOnly"
    portable_dir.mkdir(parents=True)
    (portable_dir / "HexHelper.exe").write_bytes(b"MZ")
    assert heal_legacy_uninstall_script(portable_dir) is False
    assert not (portable_dir / "uninstall_hexhelper.cmd").exists()

    sim_protected = tmp_path / "SimulatedProtectedRoot"
    (sim_protected / "_internal" / "hex_helper").mkdir(parents=True)
    (sim_protected / "_internal" / "hex_helper" / "main.py").write_text("pass", encoding="utf-8")
    (sim_protected / "HexHelper.exe").write_bytes(b"MZ")
    foreign_keep = sim_protected / "user_important.docx"
    foreign_keep.write_text("keep-safe", encoding="utf-8")

    fake_desk = tmp_path / "FakeDesk" / "HexHelper.lnk"
    fake_desk.parent.mkdir(parents=True)
    fake_desk.write_bytes(b"LNK")
    fake_sm = tmp_path / "FakeSM" / "HexHelper"
    fake_sm.mkdir(parents=True)
    (fake_sm / "HexHelper.lnk").write_bytes(b"LNK")

    legacy_cmd = sim_protected / "uninstall_hexhelper.cmd"
    legacy_cmd.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        'cd /d "%TEMP%"\r\n'
        f'set "HEX_UNINST_DIR={sim_protected}"\r\n'
        "taskkill /F /IM HexHelper.exe >nul 2>&1\r\n"
        f'if exist "{fake_desk}" del /F /Q "{fake_desk}" >nul 2>&1\r\n'
        f'if exist "{fake_sm}" rmdir /S /Q "{fake_sm}" >nul 2>&1\r\n'
        'start /min "" cmd /c "ping 127.0.0.1 -n 2 >nul & rmdir /S /Q "%%HEX_UNINST_DIR%%""\r\n',
        encoding="utf-8",
    )
    assert is_legacy_unsafe_uninstall_script(legacy_cmd.read_text(encoding="utf-8"))

    monkeypatch.setenv("ProgramData", str(sim_protected))
    assert heal_legacy_uninstall_script(sim_protected) is True

    healed_text = legacy_cmd.read_text(encoding="utf-8")
    assert SAFE_UNINSTALL_MARKER in healed_text
    assert not is_legacy_unsafe_uninstall_script(healed_text)
    assert 'rd "%HEX_UNINST_DIR%"' not in healed_text
    assert not re.search(r"rmdir\s+/s\s+/q[^\r\n]*HEX_UNINST_DIR", healed_text, re.IGNORECASE)

    # Idempotent once healed
    assert heal_legacy_uninstall_script(sim_protected) is False

    subprocess.run(["cmd.exe", "/c", str(legacy_cmd)], cwd=str(sim_protected), check=True)
    assert not (sim_protected / "HexHelper.exe").exists()
    assert not (sim_protected / "_internal").exists()
    assert not legacy_cmd.exists()
    assert not fake_desk.exists()
    assert not fake_sm.exists()
    assert sim_protected.is_dir()
    assert foreign_keep.read_text(encoding="utf-8") == "keep-safe"


def test_apply_update_bat_guards_and_updater_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bat_file = REPO_ROOT / "packaging" / "apply_update.bat"
    bat_disk = bat_file.read_text(encoding="utf-8").replace("\r\n", "\n")
    bat_embed = updater.HARDENED_APPLY_UPDATE_BAT.replace("\r\n", "\n")
    assert bat_disk == bat_embed
    assert updater.SAFE_APPLY_UPDATE_MARKER in bat_disk

    assert updater._format_bat_dir_arg(Path("D:\\")) == "D:\\"
    assert updater._format_bat_dir_arg(Path("D:")) == "D:\\"
    assert updater._format_bat_dir_arg(Path("D:\\HexHelper\\")) == "D:\\HexHelper"

    test_bat = tmp_path / "apply_guard_test.bat"
    test_bat.write_bytes(bat_file.read_bytes())
    target_app = tmp_path / "HexTarget"
    target_app.mkdir(parents=True)
    (target_app / "HexHelper.exe").write_bytes(b"MZ")

    # 1. STAGE_DIR == APP_DIR must exit 4 without deleting target_app
    rc_same = subprocess.call(["cmd.exe", "/c", "call", str(test_bat), "0", str(target_app), str(target_app)])
    assert rc_same == 4
    assert (target_app / "HexHelper.exe").is_file()

    # 2. STAGE_DIR == %TEMP% must exit 4 without deleting TEMP contents
    fake_temp = tmp_path / "FakeTempDir"
    fake_temp.mkdir(parents=True)
    (fake_temp / "keep_me.txt").write_text("intact", encoding="utf-8")
    monkeypatch.setenv("TEMP", str(fake_temp))
    monkeypatch.setenv("TMP", str(fake_temp))
    rc_temp = subprocess.call(["cmd.exe", "/c", "call", str(test_bat), "0", str(fake_temp), str(target_app)])
    assert rc_temp == 4
    assert (fake_temp / "keep_me.txt").read_text(encoding="utf-8") == "intact"

    # 3. Drive root STAGE_DIR ("D:\") must exit 4 immediately
    rc_root = subprocess.call(["cmd.exe", "/c", "call", str(test_bat), "0", "D:\\", str(target_app)])
    assert rc_root == 4
    assert test_bat.is_file()

    # 4. perform_install rejects bare drive root and zip symlinks before extracting
    installer_gui = _load_installer_gui()
    payload_ok = tmp_path / "payload_ok.zip"
    with zipfile.ZipFile(payload_ok, "w") as zf:
        zf.writestr("HexHelper.exe", b"MZ")

    with pytest.raises(ValueError, match="禁止直接安装"):
        installer_gui.perform_install(
            payload_zip=payload_ok,
            install_dir=Path("D:\\"),
            create_desktop_shortcut=False,
            create_start_menu=False,
            register_uninstall=False,
        )

    payload_sym = tmp_path / "payload_symlink.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zi = zipfile.ZipInfo("evil_link")
        zi.external_attr = 0o120777 << 16
        zf.writestr(zi, b"C:\\Windows\\System32")
    payload_sym.write_bytes(buf.getvalue())

    with pytest.raises(ValueError, match="符号链接"):
        installer_gui.perform_install(
            payload_zip=payload_sym,
            install_dir=tmp_path / "ValidTarget",
            create_desktop_shortcut=False,
            create_start_menu=False,
            register_uninstall=False,
        )

    assert (
        installer_gui.main(["--silent", "--install-dir", "D:\\", "--no-launch", "--no-shortcuts"])
        == 2
    )
