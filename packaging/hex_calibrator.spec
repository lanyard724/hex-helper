# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir spec for standalone HexBuildCalibrator portable Windows tool."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
SRC_DIR = ROOT / "src"
ASSETS_DIR = SRC_DIR / "hex_helper" / "assets"
STAGED_SEED_DIR = ROOT / "build" / "calibrator_seed"
FALLBACK_SEED_DIR = ROOT / "build" / "bundled_seed"
SEED_DIR = STAGED_SEED_DIR if STAGED_SEED_DIR.is_dir() else FALLBACK_SEED_DIR
ICON_FILE = ASSETS_DIR / "hex_helper.ico"

# Bundle only calibrator-required static assets (fonts, icon, special/hero/exclusion JSONs)
datas: list[tuple[str, str]] = []
_asset_files = (
    "hex_helper.ico",
    "hex_helper.png",
    "special_augment_builds.json",
    "hero_signature_builds.json",
    "item_exclusion_groups.json",
)
for _fname in _asset_files:
    _fpath = ASSETS_DIR / _fname
    if _fpath.is_file():
        datas.append((str(_fpath), "hex_helper/assets"))

_fonts_dir = ASSETS_DIR / "fonts"
if _fonts_dir.is_dir():
    datas.append((str(_fonts_dir), "hex_helper/assets/fonts"))

if SEED_DIR.is_dir():
    datas.append((str(SEED_DIR), "bundled_seed"))

binaries: list[tuple[str, str]] = []
hiddenimports = [
    "httpx",
    "httpcore",
    "h11",
    "anyio",
    "certifi",
    "idna",
    "hex_helper.calibrator",
    "hex_helper.calibrator.models",
    "hex_helper.calibrator.item_catalog",
    "hex_helper.calibrator.baseline_loader",
    "hex_helper.calibrator.logger_store",
    "hex_helper.calibrator.main",
    "hex_helper.calibrator.ui",
    "hex_helper.calibrator.ui.item_picker_dialog",
    "hex_helper.calibrator.ui.slot_grid_editor",
    "hex_helper.calibrator.ui.advice_panel",
    "hex_helper.calibrator.ui.calibrator_window",
    "hex_helper.ui.theme",
    "hex_helper.ui.hextech_widgets",
    "hex_helper.ui.pinyin_match",
    "hex_helper.data.locale_pack",
    "hex_helper.data.locale_catalog_data",
]

excludes = [
    # Strictly exclude offline audit engine, commercial client subsystems, and vision/server stacks
    "hex_helper.calibrator.audit",
    "hex_helper.calibrator.audit.rule_checker",
    "hex_helper.calibrator.audit.reconciler",
    "hex_helper.calibrator.audit.blind_pack",
    "hex_helper.devlab",
    "hex_helper.coach",
    "hex_helper.vision",
    "hex_helper.cloud",
    "hex_helper.bridge",
    "hex_helper.aram_elo",
    "hex_helper.game",
    "hex_helper.setup",
    "hex_helper.app",
    "hex_helper.main",
    "hex_helper.ui.lookup_window",
    "hex_helper.ui.edge_drawer",
    "hex_helper.ui.match_recap_card",
    "hex_helper.ui.recap_dialog",
    "hex_helper.ui.setup_wizard",
    "hex_helper.ui.account_dialogs",
    "sqlite3",
    "_sqlite3",
    "cv2",
    "numpy",
    "PIL",
    "dxcam",
    "comtypes",
    "mss",
    "winrt",
    "psutil",
    "qrcode",
    "google",
    "google.genai",
    "google.auth",
    "google.generativeai",
    "google.api_core",
    "google.protobuf",
    "googleapis_common_protos",
    "pytest",
    "_pytest",
    "tkinter",
    "_tkinter",
    "matplotlib",
    "scipy",
    "torch",
    "torchvision",
    "torchaudio",
    "pandas",
    "fastapi",
    "uvicorn",
    "starlette",
    "flask",
    "sqlalchemy",
    "openai",
    "anthropic",
    "langchain",
    "PyQt6",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtPdf",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
]

a = Analysis(
    [str(SRC_DIR / "hex_helper" / "calibrator" / "main.py")],
    pathex=[str(SRC_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# Defensive strip matching packaging/hex_helper.spec: purge google namespace, audit engine, sqlite3, devlab, vision
_forbidden_exact = {
    "google",
    "sqlite3",
    "_sqlite3",
    "cv2",
    "dxcam",
    "mss",
    "winrt",
    "devlab",
    "hex_helper.devlab",
    "hex_helper.calibrator.audit",
    "hex_helper.coach",
    "hex_helper.vision",
    "hex_helper.cloud",
    "hex_helper.bridge",
    "hex_helper.aram_elo",
}
_forbidden_prefixes = (
    "google.",
    "google/",
    "google\\",
    "genai",
    "sqlite3.",
    "cv2.",
    "dxcam.",
    "mss.",
    "winrt.",
    "hex_helper.calibrator.audit.",
    "hex_helper.devlab.",
    "hex_helper.coach.",
    "hex_helper.vision.",
    "hex_helper.cloud.",
    "hex_helper.bridge.",
    "hex_helper.aram_elo.",
)
_forbidden_data_tokens = (
    "google/genai",
    "google_genai",
    "google/auth",
    "hex_helper/devlab",
    "hex_helper/calibrator/audit",
    "/devlab/",
    "/hero_skins/",
    "datasets/16.23/",
)


def _is_forbidden_module(mod_name: str) -> bool:
    low = str(mod_name).lower()
    if low in _forbidden_exact or low.startswith(_forbidden_prefixes):
        return True
    if ".devlab." in low or low.endswith(".devlab"):
        return True
    return False


def _is_forbidden_data(data_name: str) -> bool:
    norm = str(data_name).lower().replace("\\", "/")
    return any(tok in norm for tok in _forbidden_data_tokens)


a.pure = [entry for entry in a.pure if not _is_forbidden_module(entry[0])]
a.datas = [entry for entry in a.datas if not _is_forbidden_data(entry[0])]
a.binaries = [
    entry
    for entry in a.binaries
    if not any(
        bad in str(entry[0]).lower().replace("\\", "/")
        for bad in ("sqlite3", "_sqlite3", "opencv", "dxcam", "winrt")
    )
]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="HexBuildCalibrator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_FILE) if ICON_FILE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="HexBuildCalibrator",
)
