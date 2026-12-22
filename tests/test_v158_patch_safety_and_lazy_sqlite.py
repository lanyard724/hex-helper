"""Regression tests for lazy sqlite3 loading in aram_elo and _internal/ patch compatibility gates."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
SCRIPTS_ROOT = REPO_ROOT / "scripts"


def _load_script_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_base_library_bytes(entries: dict[str, bytes], *, date_time: tuple[int, int, int, int, int, int]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for member_name, payload in entries.items():
            zi = zipfile.ZipInfo(filename=member_name, date_time=date_time)
            zf.writestr(zi, payload)
    return buf.getvalue()


def _write_bundle_dir(
    bundle_dir: Path,
    *,
    exe_bytes: bytes = b"MZ-exe",
    extra_internal: dict[str, bytes] | None = None,
    seed_bytes: bytes = b'{"patch": "16.23"}',
    agreement_bytes: bytes = b"agreement v1",
    base_lib_entries: dict[str, bytes] | None = None,
    base_lib_dt: tuple[int, int, int, int, int, int] = (2026, 12, 5, 1, 0, 0),
) -> None:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "HexHelper.exe").write_bytes(exe_bytes)
    internal = bundle_dir / "_internal"
    (internal / "bundled_seed" / "datasets").mkdir(parents=True, exist_ok=True)
    (internal / "bundled_seed" / "datasets" / "index.json").write_bytes(seed_bytes)
    (internal / "hex_helper" / "assets").mkdir(parents=True, exist_ok=True)
    (internal / "hex_helper" / "assets" / "user_agreement.md").write_bytes(agreement_bytes)
    (internal / "Qt6Core.dll").write_bytes(b"qt6core")
    lib_entries = base_lib_entries or {"json/__init__.pyc": b"pyc-json", "os.pyc": b"pyc-os"}
    (internal / "base_library.zip").write_bytes(_make_base_library_bytes(lib_entries, date_time=base_lib_dt))
    for rel, content in (extra_internal or {}).items():
        target = bundle_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _zip_bundle(bundle_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(bundle_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=p.relative_to(bundle_dir).as_posix())


def test_aram_elo_import_skips_rating_lab_and_sqlite3_in_isolated_subprocess() -> None:
    code = """
import sys
sys.path.insert(0, r"{src}")
sys.modules["sqlite3"] = None
sys.modules["_sqlite3"] = None

import hex_helper.aram_elo as ae
import hex_helper.aram_elo.protocol as proto

assert proto.MAYHEM_VALID_QUEUE_IDS
assert "hex_helper.aram_elo.rating_lab" not in sys.modules
assert "calibrate_5000_ratings" in dir(ae)

from hex_helper.aram_elo import calibrate_5000_ratings
assert callable(calibrate_5000_ratings)
assert "hex_helper.aram_elo.rating_lab" in sys.modules

try:
    getattr(ae, "does_not_exist_xyz")
except AttributeError:
    pass
else:
    raise AssertionError("Expected AttributeError for unknown attribute")
print("LAZY_OK")
""".format(src=str(SRC_ROOT))
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "LAZY_OK" in proc.stdout


def test_rating_lab_load_warehouse_matches_still_works_with_local_sqlite3_import(tmp_path: Path) -> None:
    from hex_helper.aram_elo import load_warehouse_matches

    db_path = tmp_path / "empty_warehouse.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE warehouse_matches (match_key TEXT PRIMARY KEY, queue_id INTEGER, dataset_patch TEXT, dataset_mode TEXT, duration_s INTEGER, played_at_ms INTEGER, winning_team_id INTEGER);")
        conn.execute("CREATE TABLE warehouse_ledger (match_key TEXT, puuid_hash TEXT, team_id INTEGER, hero_id TEXT, won INTEGER);")
        conn.commit()
    finally:
        conn.close()

    assert load_warehouse_matches(db_path) == []


def test_spec_excludes_rating_lab_hiddenimport() -> None:
    spec_text = (REPO_ROOT / "packaging" / "hex_helper.spec").read_text(encoding="utf-8")
    assert '"hex_helper.aram_elo.rating_lab"' not in spec_text
    assert "'hex_helper.aram_elo.rating_lab'" not in spec_text


def test_patch_compatibility_allows_exe_seed_and_base_library_timestamp_only_changes(tmp_path: Path) -> None:
    build_mod = _load_script_module("build_windows_release_test", SCRIPTS_ROOT / "build_windows_release.py")

    base_dir = tmp_path / "base_bundle"
    _write_bundle_dir(base_dir, exe_bytes=b"MZ-157", seed_bytes=b"seed-157", base_lib_dt=(2026, 12, 4, 21, 0, 0))
    base_zip = tmp_path / "HexHelper_v1.5.7_win64_portable.zip"
    _zip_bundle(base_dir, base_zip)

    next_dir = tmp_path / "next_bundle"
    _write_bundle_dir(
        next_dir,
        exe_bytes=b"MZ-1571",
        seed_bytes=b"seed-1571-updated",
        extra_internal={"_internal/bundled_seed/new.json": b"{}"},
        base_lib_dt=(2026, 12, 5, 16, 0, 0),
    )

    compat = build_mod.check_patch_internal_compatibility(next_dir, base_zip)
    assert compat["compatible"] is True, compat

    patch_zip = tmp_path / "HexHelper_v1.5.7.1_win64_patch.zip"
    out = build_mod._build_patch_zip(next_dir, patch_zip, base_portable_zip=base_zip)
    assert out == patch_zip
    with zipfile.ZipFile(patch_zip, "r") as zf:
        assert zf.namelist() == ["HexHelper.exe"]


@pytest.mark.parametrize(
    ("case_name", "kwargs", "expect_field"),
    [
        (
            "added_sqlite_native",
            {"extra_internal": {"_internal/_sqlite3.pyd": b"pyd", "_internal/sqlite3.dll": b"dll"}},
            "blocking_added",
        ),
        (
            "disallowed_binary_inside_assets",
            {"extra_internal": {"_internal/hex_helper/assets/native_helper.dll": b"dll"}},
            "blocking_added",
        ),
        (
            "changed_base_library_member",
            {"base_lib_entries": {"json/__init__.pyc": b"pyc-json-v2", "os.pyc": b"pyc-os"}},
            "base_library_diff",
        ),
    ],
)
def test_patch_compatibility_blocks_internal_drift(
    tmp_path: Path,
    case_name: str,
    kwargs: dict[str, object],
    expect_field: str,
) -> None:
    build_mod = _load_script_module(f"build_mod_{case_name}", SCRIPTS_ROOT / "build_windows_release.py")

    base_dir = tmp_path / "base_bundle"
    _write_bundle_dir(base_dir)
    base_zip = tmp_path / "HexHelper_v1.5.7_win64_portable.zip"
    _zip_bundle(base_dir, base_zip)

    next_dir = tmp_path / "next_bundle"
    _write_bundle_dir(next_dir, **kwargs)  # type: ignore[arg-type]

    compat = build_mod.check_patch_internal_compatibility(next_dir, base_zip)
    assert compat["compatible"] is False
    if expect_field == "base_library_diff":
        assert compat["base_library_diff"]["changed"] == ["json/__init__.pyc"]
    else:
        assert compat[expect_field]

    with pytest.raises(RuntimeError, match="incompatible"):
        build_mod._build_patch_zip(
            next_dir,
            tmp_path / "HexHelper_v1.5.8_win64_patch.zip",
            base_portable_zip=base_zip,
        )


def test_patch_compatibility_blocks_removed_internal_file(tmp_path: Path) -> None:
    build_mod = _load_script_module("build_mod_removed", SCRIPTS_ROOT / "build_windows_release.py")

    base_dir = tmp_path / "base_bundle"
    _write_bundle_dir(base_dir)
    base_zip = tmp_path / "HexHelper_v1.5.8_win64_portable.zip"
    _zip_bundle(base_dir, base_zip)

    next_dir = tmp_path / "next_bundle"
    _write_bundle_dir(next_dir)
    (next_dir / "_internal" / "hex_helper" / "assets" / "user_agreement.md").unlink()

    compat = build_mod.check_patch_internal_compatibility(next_dir, base_zip)
    assert compat["compatible"] is False
    assert compat["removed"] == ["_internal/hex_helper/assets/user_agreement.md"]


def test_patch_overlay_packs_changed_and_added_whitelisted_assets_without_internal_root(
    tmp_path: Path,
) -> None:
    build_mod = _load_script_module("build_mod_overlay_ok", SCRIPTS_ROOT / "build_windows_release.py")

    base_dir = tmp_path / "base_bundle"
    _write_bundle_dir(
        base_dir,
        extra_internal={
            "_internal/hex_helper/assets/hero_signature_builds.json": b'{"v": 1}',
            "_internal/packaging/apply_update.bat": b"@echo off\r\nREM HEX_SAFE_APPLY_UPDATE_V2\r\n",
        },
    )
    base_zip = tmp_path / "HexHelper_v1.6.2_win64_portable.zip"
    _zip_bundle(base_dir, base_zip)

    next_dir = tmp_path / "next_bundle"
    _write_bundle_dir(
        next_dir,
        exe_bytes=b"MZ-163",
        agreement_bytes=b"agreement v2",
        extra_internal={
            "_internal/hex_helper/assets/hero_signature_builds.json": b'{"v": 2}',
            "_internal/hex_helper/assets/augment_short_mechanics.json": b'{"mechanics": {"1001": "ok"}}',
            "_internal/packaging/apply_update.bat": b"@echo off\r\nREM HEX_SAFE_APPLY_UPDATE_V3\r\n",
        },
    )
    next_zip = tmp_path / "HexHelper_v1.6.3_win64_portable.zip"
    _zip_bundle(next_dir, next_zip)

    compat = build_mod.check_patch_internal_compatibility(next_dir, base_zip)
    assert compat["compatible"] is True, compat
    assert sorted(compat["overlay_files"]) == [
        "_internal/hex_helper/assets/augment_short_mechanics.json",
        "_internal/hex_helper/assets/hero_signature_builds.json",
        "_internal/hex_helper/assets/user_agreement.md",
        "_internal/packaging/apply_update.bat",
    ]

    patch_zip = tmp_path / "HexHelper_v1.6.3_win64_patch.zip"
    build_mod._build_patch_zip(next_dir, patch_zip, base_portable_zip=base_zip)

    with zipfile.ZipFile(patch_zip, "r") as zf:
        names = zf.namelist()
        assert names[0] == "HexHelper.exe"
        assert not any(n == "_internal" or n.startswith("_internal/") for n in names)
        assert "_internal_overlay/hex_helper/assets/hero_signature_builds.json" in names
        assert "_internal_overlay/hex_helper/assets/augment_short_mechanics.json" in names
        assert "_internal_overlay/hex_helper/assets/user_agreement.md" in names
        assert "_internal_overlay/packaging/apply_update.bat" in names

    build_mod.verify_patch_zip_against_portable(patch_zip, next_zip, compat)

    # An exe-only patch zip MUST be rejected when overlay assets changed
    stale_exe_only = tmp_path / "HexHelper_v1.6.3_stale_patch.zip"
    with zipfile.ZipFile(stale_exe_only, "w") as zf:
        zf.writestr("HexHelper.exe", b"MZ-163")
    with pytest.raises(RuntimeError, match="missing required _internal_overlay"):
        build_mod.verify_patch_zip_against_portable(stale_exe_only, next_zip, compat)


def test_v3_apply_update_bat_merges_internal_overlay_without_wiping_dlls(tmp_path: Path) -> None:
    bat_src = REPO_ROOT / "packaging" / "apply_update.bat"
    test_bat = tmp_path / "run_apply_v3.bat"
    test_bat.write_bytes(bat_src.read_bytes())

    app_dir = tmp_path / "AppDir"
    (app_dir / "_internal" / "hex_helper" / "assets").mkdir(parents=True)
    (app_dir / "_internal" / "packaging").mkdir(parents=True)
    (app_dir / "_internal" / "Qt6Core.dll").write_bytes(b"qt6-intact")
    (app_dir / "_internal" / "hex_helper" / "assets" / "hero_signature_builds.json").write_text(
        '{"old": true}', encoding="utf-8"
    )

    stage_dir = tmp_path / "StageOverlay"
    (stage_dir / "_internal_overlay" / "hex_helper" / "assets").mkdir(parents=True)
    (stage_dir / "_internal_overlay" / "packaging").mkdir(parents=True)
    (stage_dir / ".hex_update_stage_marker").write_text("marker\n", encoding="utf-8")
    (stage_dir / "version_stamp.txt").write_text("1.6.3", encoding="utf-8")
    (stage_dir / "_internal_overlay" / "hex_helper" / "assets" / "hero_signature_builds.json").write_text(
        '{"new": true}', encoding="utf-8"
    )
    (stage_dir / "_internal_overlay" / "hex_helper" / "assets" / "augment_short_mechanics.json").write_text(
        '{"mechanics": {"1001": "ok"}}', encoding="utf-8"
    )
    (stage_dir / "_internal_overlay" / "packaging" / "apply_update.bat").write_bytes(bat_src.read_bytes())

    rc = subprocess.call(["cmd.exe", "/c", "call", str(test_bat), "0", str(stage_dir), str(app_dir)])
    assert rc == 0
    assert (app_dir / "_internal" / "Qt6Core.dll").read_bytes() == b"qt6-intact"
    assert (app_dir / "version_stamp.txt").read_text(encoding="utf-8") == "1.6.3"
    assert (app_dir / "_internal" / "hex_helper" / "assets" / "hero_signature_builds.json").read_text(
        encoding="utf-8"
    ) == '{"new": true}'
    assert (app_dir / "_internal" / "hex_helper" / "assets" / "augment_short_mechanics.json").read_text(
        encoding="utf-8"
    ) == '{"mechanics": {"1001": "ok"}}'
    assert "REM HEX_SAFE_APPLY_UPDATE_V3" in (app_dir / "_internal" / "packaging" / "apply_update.bat").read_text(
        encoding="utf-8"
    )
    assert not (app_dir / "_internal_overlay").exists()
    assert not (app_dir / ".hex_update_stage_marker").exists()
    assert not stage_dir.exists()


def test_startup_apply_pending_internal_overlay_handles_legacy_v2_and_blocks_rogue_files(
    tmp_path: Path,
) -> None:
    from hex_helper.cloud.updater import apply_pending_internal_overlay

    # 1. Positive path: legacy V2 apply_update.bat copied _internal_overlay/ into app_dir
    app_dir = tmp_path / "LegacyV2App"
    internal_dir = app_dir / "_internal"
    (internal_dir / "hex_helper" / "assets").mkdir(parents=True)
    (internal_dir / "Qt6Core.dll").write_bytes(b"qt6-preserved")
    (internal_dir / "hex_helper" / "assets" / "special_augment_builds.json").write_text("old", encoding="utf-8")

    overlay_dir = app_dir / "_internal_overlay"
    (overlay_dir / "hex_helper" / "assets").mkdir(parents=True)
    (overlay_dir / "packaging").mkdir(parents=True)
    (overlay_dir / "hex_helper" / "assets" / "special_augment_builds.json").write_text("new-v163", encoding="utf-8")
    (overlay_dir / "packaging" / "apply_update.bat").write_text("REM HEX_SAFE_APPLY_UPDATE_V3\n", encoding="utf-8")

    applied = apply_pending_internal_overlay(app_dir=app_dir, internal_dir=internal_dir)
    assert applied == 2
    assert (internal_dir / "Qt6Core.dll").read_bytes() == b"qt6-preserved"
    assert (internal_dir / "hex_helper" / "assets" / "special_augment_builds.json").read_text(
        encoding="utf-8"
    ) == "new-v163"
    assert (internal_dir / "packaging" / "apply_update.bat").read_text(encoding="utf-8") == (
        "REM HEX_SAFE_APPLY_UPDATE_V3\n"
    )
    assert not overlay_dir.exists()

    # 2. Negative path: non-whitelisted binary inside _internal_overlay MUST NOT be copied
    app_dir2 = tmp_path / "RogueApp"
    internal2 = app_dir2 / "_internal"
    internal2.mkdir(parents=True)
    overlay2 = app_dir2 / "_internal_overlay"
    overlay2.mkdir(parents=True)
    (overlay2 / "evil.dll").write_bytes(b"MZ-evil")
    (overlay2 / "hex_helper" / "assets").mkdir(parents=True)
    (overlay2 / "hex_helper" / "assets" / "evil.pyd").write_bytes(b"MZ-pyd")

    applied2 = apply_pending_internal_overlay(app_dir=app_dir2, internal_dir=internal2)
    assert applied2 == 0
    assert not (internal2 / "evil.dll").exists()
    assert not (internal2 / "hex_helper" / "assets" / "evil.pyd").exists()


def test_resolve_previous_portable_zip_picks_highest_strictly_older_semver(tmp_path: Path) -> None:
    build_mod = _load_script_module("build_mod_resolve", SCRIPTS_ROOT / "build_windows_release.py")
    for ver in ("1.5.6", "1.5.6.1", "1.5.7", "1.5.8", "1.5.9"):
        (tmp_path / f"HexHelper_v{ver}_win64_portable.zip").write_bytes(b"zip")

    prev = build_mod._resolve_previous_portable_zip(tmp_path, "1.5.8")
    assert prev is not None
    assert prev.name == "HexHelper_v1.5.7_win64_portable.zip"


def test_publish_release_cos_blocks_incompatible_patch_before_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pub_mod = _load_script_module("publish_cos_test", SCRIPTS_ROOT / "publish_release_cos.py")

    base_dir = tmp_path / "b157"
    _write_bundle_dir(base_dir)
    base_zip = tmp_path / "HexHelper_v1.5.7_win64_portable.zip"
    _zip_bundle(base_dir, base_zip)

    next_dir = tmp_path / "b158"
    _write_bundle_dir(next_dir, extra_internal={"_internal/_sqlite3.pyd": b"pyd"})
    next_zip = tmp_path / "HexHelper_v1.5.8_win64_portable.zip"
    _zip_bundle(next_dir, next_zip)

    patch_zip = tmp_path / "HexHelper_v1.5.8_win64_patch.zip"
    with zipfile.ZipFile(patch_zip, "w") as zf:
        zf.writestr("HexHelper.exe", b"MZ-158")

    def _forbid_network(*_args, **_kwargs):
        raise AssertionError("Network must not be called when patch compatibility gate fails")

    monkeypatch.setattr(pub_mod.httpx, "Client", _forbid_network)

    rc = pub_mod.main(
        [
            "--version",
            "1.5.8",
            "--file",
            str(next_zip),
            "--patch-file",
            str(patch_zip),
            "--patch-min-version",
            "1.5.7",
            "--username",
            "admin",
            "--password",
            "dummy-pass",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert "_internal/_sqlite3.pyd" in captured.err
    assert "incompatible" in captured.err.lower()


def test_publish_release_cos_blocks_exe_only_patch_when_assets_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pub_mod = _load_script_module("publish_cos_overlay_missing", SCRIPTS_ROOT / "publish_release_cos.py")

    base_dir = tmp_path / "b162"
    _write_bundle_dir(base_dir, agreement_bytes=b"v1")
    base_zip = tmp_path / "HexHelper_v1.6.2_win64_portable.zip"
    _zip_bundle(base_dir, base_zip)

    next_dir = tmp_path / "b163"
    _write_bundle_dir(next_dir, agreement_bytes=b"v2")
    next_zip = tmp_path / "HexHelper_v1.6.3_win64_portable.zip"
    _zip_bundle(next_dir, next_zip)

    patch_zip = tmp_path / "HexHelper_v1.6.3_win64_patch.zip"
    with zipfile.ZipFile(patch_zip, "w") as zf:
        zf.writestr("HexHelper.exe", b"MZ-163")

    def _forbid_network(*_args, **_kwargs):
        raise AssertionError("Network must not be called when required _internal_overlay files are missing")

    monkeypatch.setattr(pub_mod.httpx, "Client", _forbid_network)

    rc = pub_mod.main(
        [
            "--version",
            "1.6.3",
            "--file",
            str(next_zip),
            "--patch-file",
            str(patch_zip),
            "--patch-min-version",
            "1.6.2",
            "--username",
            "admin",
            "--password",
            "dummy-pass",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert "missing required _internal_overlay" in captured.err
