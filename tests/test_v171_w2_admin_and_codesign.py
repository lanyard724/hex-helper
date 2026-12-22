"""Unit tests for v1.7.1 W2-1 non-admin guard, config fields, and signtool hook."""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from hex_helper.config import (
    AppConfig,
    RecapVisibilityOptions,
    load_config,
    save_config,
)
from hex_helper.setup import admin_guard

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_build_release_module(name: str = "build_windows_release_w2_test"):
    script_path = REPO_ROOT / "scripts" / "build_windows_release.py"
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. admin_guard.py
# ---------------------------------------------------------------------------


def test_guard_non_admin_direct_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEX_SKIP_ADMIN_GUARD", raising=False)
    monkeypatch.setattr(admin_guard, "is_process_elevated", lambda: False)
    called = {"relaunch": 0}
    monkeypatch.setattr(
        admin_guard,
        "relaunch_unelevated",
        lambda argv: called.__setitem__("relaunch", called["relaunch"] + 1) or True,
    )

    should_exit, warning = admin_guard.guard_non_admin_launch(["HexHelper.exe"])
    assert (should_exit, warning) == (False, "")
    assert called["relaunch"] == 0


def test_guard_elevated_relaunch_success_exits_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEX_SKIP_ADMIN_GUARD", raising=False)
    monkeypatch.setattr(admin_guard, "is_process_elevated", lambda: True)
    seen_argv: list[list[str]] = []
    monkeypatch.setattr(
        admin_guard,
        "relaunch_unelevated",
        lambda argv: seen_argv.append(list(argv)) or True,
    )

    should_exit, warning = admin_guard.guard_non_admin_launch(["HexHelper.exe", "--minimized"])
    assert (should_exit, warning) == (True, "")
    assert seen_argv == [["HexHelper.exe", "--minimized"]]


def test_guard_elevated_relaunch_failure_falls_back_to_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEX_SKIP_ADMIN_GUARD", raising=False)
    monkeypatch.setattr(admin_guard, "is_process_elevated", lambda: True)
    monkeypatch.setattr(admin_guard, "relaunch_unelevated", lambda argv: False)

    should_exit, warning = admin_guard.guard_non_admin_launch(["HexHelper.exe"])
    assert should_exit is False
    assert warning == admin_guard.ELEVATION_WARNING_TEXT


def test_guard_relaunch_flag_prevents_infinite_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEX_SKIP_ADMIN_GUARD", raising=False)
    calls = {"elev": 0, "relaunch": 0}
    monkeypatch.setattr(
        admin_guard,
        "is_process_elevated",
        lambda: calls.__setitem__("elev", calls["elev"] + 1) or True,
    )
    monkeypatch.setattr(
        admin_guard,
        "relaunch_unelevated",
        lambda argv: calls.__setitem__("relaunch", calls["relaunch"] + 1) or True,
    )

    should_exit, warning = admin_guard.guard_non_admin_launch(
        ["HexHelper.exe", admin_guard.UNELEVATED_RELAUNCH_FLAG]
    )
    assert (should_exit, warning) == (False, "")
    assert calls == {"elev": 0, "relaunch": 0}


def test_guard_disabled_by_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEX_SKIP_ADMIN_GUARD", "1")
    calls = {"elev": 0, "relaunch": 0}
    monkeypatch.setattr(
        admin_guard,
        "is_process_elevated",
        lambda: calls.__setitem__("elev", calls["elev"] + 1) or True,
    )
    monkeypatch.setattr(
        admin_guard,
        "relaunch_unelevated",
        lambda argv: calls.__setitem__("relaunch", calls["relaunch"] + 1) or True,
    )

    assert admin_guard.guard_non_admin_launch(["HexHelper.exe"]) == (False, "")
    assert calls == {"elev": 0, "relaunch": 0}

    monkeypatch.setenv("CUSTOM_SKIP_GUARD", "1")
    monkeypatch.delenv("HEX_SKIP_ADMIN_GUARD", raising=False)
    assert admin_guard.guard_non_admin_launch(["HexHelper.exe"], disabled_env="CUSTOM_SKIP_GUARD") == (
        False,
        "",
    )
    assert calls == {"elev": 0, "relaunch": 0}


def test_relaunch_unelevated_returns_false_without_explorer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admin_guard, "_find_explorer_pids", lambda: [])
    assert admin_guard.relaunch_unelevated(["HexHelper.exe"]) is False


def test_build_relaunch_command_appends_flag_once() -> None:
    exe, cmd = admin_guard._build_relaunch_command(["app.py", "--minimized"])
    assert exe == str(sys.executable)
    assert cmd.count(admin_guard.UNELEVATED_RELAUNCH_FLAG) == 1
    assert "--minimized" in cmd

    _, cmd2 = admin_guard._build_relaunch_command(["app.py", admin_guard.UNELEVATED_RELAUNCH_FLAG])
    assert cmd2.count(admin_guard.UNELEVATED_RELAUNCH_FLAG) == 1


def test_main_arg_parser_accepts_unelevated_relaunch_flag() -> None:
    from hex_helper import main as main_mod

    parser = main_mod.build_arg_parser()
    args = parser.parse_args([admin_guard.UNELEVATED_RELAUNCH_FLAG, "--minimized", "--no-wizard"])
    assert args.unelevated_relaunch is True
    assert args.minimized is True
    assert args.no_wizard is True
    assert admin_guard.UNELEVATED_RELAUNCH_FLAG not in parser.format_help()


def test_main_passes_effective_argv_to_admin_guard_without_argparse_exit2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hex_helper import main as main_mod

    seen_argv: list[list[str]] = []

    def fake_guard(argv):
        seen_argv.append(list(argv))
        return True, ""

    monkeypatch.setattr(admin_guard, "guard_non_admin_launch", fake_guard)
    rc = main_mod.main([admin_guard.UNELEVATED_RELAUNCH_FLAG, "--minimized"])
    assert rc == 0
    assert seen_argv == [[admin_guard.UNELEVATED_RELAUNCH_FLAG, "--minimized"]]


def test_find_explorer_pids_filters_by_current_session(monkeypatch: pytest.MonkeyPatch) -> None:
    import psutil

    fake_procs = [
        types.SimpleNamespace(info={"pid": 1001, "name": "explorer.exe"}),
        types.SimpleNamespace(info={"pid": 2002, "name": "explorer.exe"}),
        types.SimpleNamespace(info={"pid": 3003, "name": "notepad.exe"}),
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: fake_procs)
    monkeypatch.setattr(admin_guard, "_get_current_session_id", lambda: 2)
    monkeypatch.setattr(admin_guard, "_get_pid_session_id", lambda pid: 1 if pid == 1001 else 2)

    assert admin_guard._find_explorer_pids() == [2002]


def test_relaunch_unelevated_skips_when_explorer_token_also_elevated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if admin_guard.os.name != "nt":
        pytest.skip("Windows-only Win32 token path")

    create_calls = {"count": 0}

    class _FakeFn:
        def __init__(self, impl):
            self._impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args, **kwargs):
            return self._impl(*args, **kwargs)

    fake_k32 = types.SimpleNamespace(
        OpenProcess=_FakeFn(lambda access, inherit, pid: 111),
        CloseHandle=_FakeFn(lambda h: True),
    )

    def fake_open_token(h_proc, access, out_ptr):
        out_ptr._obj.value = 222
        return True

    fake_adv = types.SimpleNamespace(
        OpenProcessToken=_FakeFn(fake_open_token),
        GetTokenInformation=_FakeFn(lambda *a: True),
        DuplicateTokenEx=_FakeFn(lambda *a: True),
        CreateProcessWithTokenW=_FakeFn(lambda *a: create_calls.__setitem__("count", create_calls["count"] + 1) or True),
    )

    monkeypatch.setattr(admin_guard, "_find_explorer_pids", lambda: [4321])
    monkeypatch.setattr(
        admin_guard.ctypes,
        "WinDLL",
        lambda name, use_last_error=True: fake_k32 if name == "kernel32" else fake_adv,
    )
    monkeypatch.setattr(admin_guard, "_is_token_elevated", lambda adv, tok: True)

    assert admin_guard.relaunch_unelevated(["HexHelper.exe"]) is False
    assert create_calls["count"] == 0


# ---------------------------------------------------------------------------
# 2. config.py fields & packaging/hex_helper.iss
# ---------------------------------------------------------------------------


def test_config_round_trip_safe_no_hotkey_and_percentile_badge(tmp_path: Path) -> None:
    defaults = AppConfig()
    assert defaults.safe_no_hotkey_mode is False
    assert defaults.recap_visibility.show_percentile_badge is True

    legacy_cfg = AppConfig.from_dict({"recap_visibility": {"show_rating": False}})
    assert legacy_cfg.safe_no_hotkey_mode is False
    assert legacy_cfg.recap_visibility.show_rating is False
    assert legacy_cfg.recap_visibility.show_percentile_badge is True

    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(
        safe_no_hotkey_mode=True,
        recap_visibility=RecapVisibilityOptions(show_percentile_badge=False),
    )
    raw = cfg.to_dict()
    assert raw["safe_no_hotkey_mode"] is True
    assert raw["recap_visibility"]["show_percentile_badge"] is False

    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    assert loaded.safe_no_hotkey_mode is True
    assert loaded.recap_visibility.show_percentile_badge is False

    cfg_false = AppConfig(
        safe_no_hotkey_mode=False,
        recap_visibility=RecapVisibilityOptions(show_percentile_badge=True),
    )
    save_config(cfg_false, cfg_path)
    loaded2 = load_config(cfg_path)
    assert loaded2.safe_no_hotkey_mode is False
    assert loaded2.recap_visibility.show_percentile_badge is True


def test_hex_helper_iss_keeps_lowest_privileges_and_sync_note() -> None:
    iss_path = REPO_ROOT / "packaging" / "hex_helper.iss"
    text = iss_path.read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in text
    first_line = text.splitlines()[0]
    assert "hex_helper_installer.spec" in first_line
    assert "installer_gui.py" in first_line


# ---------------------------------------------------------------------------
# 3. build_windows_release.py codesign hook & sequence
# ---------------------------------------------------------------------------


def test_sign_binary_skipped_when_no_cert(tmp_path: Path) -> None:
    build_mod = _load_build_release_module()
    exe = tmp_path / "HexHelper.exe"
    exe.write_bytes(b"mz")

    res = build_mod.sign_binary_if_configured(exe, cert_path="")
    assert res == {"status": "skipped", "reason": "no_cert", "path": str(exe)}


def test_sign_binary_error_when_signtool_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build_mod = _load_build_release_module()
    exe = tmp_path / "HexHelper.exe"
    exe.write_bytes(b"mz")
    monkeypatch.setattr(build_mod.shutil, "which", lambda name: None)

    res = build_mod.sign_binary_if_configured(exe, signtool_path="", cert_path="cert.pfx")
    assert res["status"] == "error"
    assert res["reason"] == "signtool_not_found"


def test_sign_binary_signs_and_verifies_without_leaking_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    build_mod = _load_build_release_module()
    exe = tmp_path / "HexHelper.exe"
    exe.write_bytes(b"mz")
    secret = "s3cr3t-pfx-pass!"
    monkeypatch.setenv("TEST_CODESIGN_PWD", secret)

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(build_mod.subprocess, "run", fake_run)

    res = build_mod.sign_binary_if_configured(
        exe,
        signtool_path="signtool.exe",
        cert_path="my.pfx",
        password_env="TEST_CODESIGN_PWD",
        timestamp_url="http://ts.example.com",
    )
    assert res["status"] == "signed"
    assert res["verified"] is True
    assert secret not in json.dumps(res)
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err

    assert len(calls) == 2
    assert calls[0] == [
        "signtool.exe",
        "sign",
        "/f",
        "my.pfx",
        "/p",
        secret,
        "/fd",
        "SHA256",
        "/tr",
        "http://ts.example.com",
        "/td",
        "SHA256",
        str(exe),
    ]
    assert calls[1] == ["signtool.exe", "verify", "/pa", "/v", str(exe)]


def test_sign_binary_scrubs_password_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build_mod = _load_build_release_module()
    exe = tmp_path / "HexHelper.exe"
    exe.write_bytes(b"mz")
    secret = "top-secret-pw"
    monkeypatch.setenv("TEST_CODESIGN_PWD", secret)

    def fake_run(cmd, **kwargs):
        return types.SimpleNamespace(returncode=1, stdout="", stderr=f"bad password {secret}")

    monkeypatch.setattr(build_mod.subprocess, "run", fake_run)

    res = build_mod.sign_binary_if_configured(
        exe,
        signtool_path="signtool.exe",
        cert_path="my.pfx",
        password_env="TEST_CODESIGN_PWD",
    )
    assert res["status"] == "error"
    assert res["reason"] == "sign_failed"
    assert secret not in json.dumps(res)
    assert "***" in res["detail"]


def test_run_build_enforces_codesign_sequence_and_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build_mod = _load_build_release_module()
    dist_dir = tmp_path / "dist"
    build_dir = tmp_path / "build"
    edition_file = tmp_path / "edition.py"
    edition_file.write_text(
        'APP_VERSION = "1.0.0"\n_COMPILED_EDITION = "dev"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(build_mod, "ROOT", tmp_path)
    monkeypatch.setattr(build_mod, "DIST_DIR", dist_dir)
    monkeypatch.setattr(build_mod, "BUILD_DIR", build_dir)
    monkeypatch.setattr(build_mod, "SEED_STAGING_DIR", build_dir / "bundled_seed")
    monkeypatch.setattr(build_mod, "PAYLOAD_ZIP", build_dir / "HexHelper_payload.zip")
    monkeypatch.setattr(build_mod, "EDITION_FILE", edition_file)

    events: list[str] = []

    monkeypatch.setattr(build_mod, "stage_bundled_seed", lambda src, dst: (1, 10))
    monkeypatch.setattr(build_mod, "audit_commercial_bundle", lambda d: {"clean": True})
    monkeypatch.setattr(build_mod, "_resolve_patch_base_zip", lambda args: None)

    def fake_run(cmd, **kwargs):
        cmd_str = " ".join(str(x) for x in cmd)
        if "hex_helper.spec" in cmd_str:
            events.append("pyinstaller_app")
            exe = dist_dir / "HexHelper" / "HexHelper.exe"
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"app")
        elif "hex_helper_installer.spec" in cmd_str:
            events.append("pyinstaller_setup")
            setup = dist_dir / "HexHelper_Setup_v1.7.1_win64.exe"
            setup.parent.mkdir(parents=True, exist_ok=True)
            setup.write_bytes(b"setup")
        return subprocess.CompletedProcess(cmd, 0)

    def fake_zip_dir(source_dir: Path, zip_path: Path) -> Path:
        if "portable" in zip_path.name:
            events.append("portable_zip")
        elif "payload" in zip_path.name:
            events.append("payload_zip")
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path.write_bytes(b"zip")
        return zip_path

    def fake_patch_zip(bundle_dir: Path, patch_zip_path: Path, **kwargs) -> Path:
        events.append("patch_zip")
        patch_zip_path.parent.mkdir(parents=True, exist_ok=True)
        patch_zip_path.write_bytes(b"patch")
        return patch_zip_path

    def fake_sign(target_path: Path, **kwargs):
        if target_path.name == "HexHelper.exe":
            events.append("sign_app")
        elif "Setup" in target_path.name:
            events.append("sign_setup")
        return {"status": "signed", "path": str(target_path), "verified": True}

    monkeypatch.setattr(build_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(build_mod, "_zip_directory", fake_zip_dir)
    monkeypatch.setattr(build_mod, "_build_patch_zip", fake_patch_zip)
    monkeypatch.setattr(build_mod, "sign_binary_if_configured", fake_sign)

    args = argparse.Namespace(
        version="1.7.1",
        edition="commercial",
        cloud_api_base="",
        seed_cache_dir=str(tmp_path),
        build_patch_zip=True,
        patch_from_existing=False,
        patch_base_zip="",
        build_setup_exe=True,
        verify_binary=False,
        signtool_path="signtool.exe",
        codesign_cert="fake.pfx",
        codesign_password_env="HEX_CODESIGN_PASSWORD",
        codesign_timestamp_url="http://timestamp.digicert.com",
    )

    manifest = build_mod.run_build(args)
    assert events == [
        "pyinstaller_app",
        "sign_app",
        "portable_zip",
        "patch_zip",
        "payload_zip",
        "pyinstaller_setup",
        "sign_setup",
    ]
    assert manifest["codesign"]["app_exe"]["status"] == "signed"
    assert manifest["codesign"]["setup_exe"]["status"] == "signed"

    written = json.loads((dist_dir / "release_manifest.json").read_text(encoding="utf-8"))
    assert written["codesign"] == manifest["codesign"]
