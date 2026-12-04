"""Unit tests for v1.5.8 split high-band status resolution (augments vs items SSOT)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hex_helper.config import AppConfig
from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import ChampSelectState
from hex_helper.ui.champ_select_ui import ChampSelectOverlay
from hex_helper.ui.data_band_status import (
    resolve_champ_select_band_header,
    resolve_drawer_band_notice,
    resolve_lookup_band_hint,
    resolve_store_high_flags,
)
from hex_helper.ui.edge_drawer import EdgeBuildDrawer
from hex_helper.ui.legacy_telemetry_notice import LEGACY_TELEMETRY_NOTICE_ID, USER_AGREEMENT_VERSION
from hex_helper.ui.lookup_window import LookupWindow


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _build_temp_dataset(
    base_dir: Path,
    *,
    high_augments: bool = False,
    high_item_recs: bool = False,
    high_core_builds: bool = False,
) -> Path:
    """Create a minimal on-disk dataset matching all-rank and optional bands/high splits."""
    _write_json(
        base_dir / "heroes.json",
        {
            "105": {
                "name": "菲兹",
                "title": "潮汐海灵",
                "games": 100000,
                "wins": 50000,
                "win_rate": 0.50,
                "pick_rate": 0.04,
                "rank": 20,
            }
        },
    )
    _write_json(base_dir / "augments.json", {"1002": {"name": "尖端发明家", "rarity": "gold"}})
    _write_json(
        base_dir / "hero_augments.json",
        {"105": {"1002": {"games": 5000, "wins": 2500, "win_rate": 0.50}}},
    )
    _write_json(
        base_dir / "core_builds.json",
        {
            "105": [
                {
                    "items": ["4645", "3100"],
                    "ordered": True,
                    "games": 20000,
                    "wins": 10000,
                    "win": 0.50,
                    "pick": 0.40,
                }
            ]
        },
    )
    _write_json(
        base_dir / "hero_item_recommendations.json",
        {
            "105": {
                "3100": {"games": 20000, "wins": 10000, "win_rate": 0.50, "low_sample": False},
                "4645": {"games": 20000, "wins": 10000, "win_rate": 0.50, "low_sample": False},
            }
        },
    )

    hi_dir = base_dir / "bands" / "high"
    if high_augments:
        _write_json(
            hi_dir / "heroes.json",
            {
                "105": {
                    "name": "菲兹",
                    "title": "潮汐海灵",
                    "games": 8000,
                    "wins": 4240,
                    "win_rate": 0.53,
                    "pick_rate": 0.04,
                    "rank": 12,
                }
            },
        )
        _write_json(
            hi_dir / "hero_augments.json",
            {"105": {"1002": {"games": 600, "wins": 330, "win_rate": 0.55}}},
        )
    if high_item_recs:
        _write_json(
            hi_dir / "hero_item_recommendations.json",
            {
                "105": {
                    "3100": {"games": 600, "wins": 360, "win_rate": 0.60, "low_sample": False},
                }
            },
        )
    if high_core_builds:
        _write_json(
            hi_dir / "core_builds.json",
            {
                "105": [
                    {
                        "items": ["3100", "4645"],
                        "ordered": True,
                        "games": 1200,
                        "wins": 672,
                        "win": 0.56,
                        "pick": 0.45,
                    }
                ]
            },
        )
    return base_dir


def _load_temp_store(
    tmp_path: Path,
    name: str,
    *,
    patch: str = "16.23",
    bands_desc: bool = False,
    high_augments: bool = False,
    high_item_recs: bool = False,
    high_core_builds: bool = False,
) -> DataStore:
    ds_dir = _build_temp_dataset(
        tmp_path / name / patch / "normal",
        high_augments=high_augments,
        high_item_recs=high_item_recs,
        high_core_builds=high_core_builds,
    )
    static = StaticAssetsManager(cache_dir=tmp_path / f"static_{name}", fetcher=lambda _u: b"{}")
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch=patch,
            mode="normal",
            mode_label="常规",
            path=f"patches/{patch}/normal",
            snapshot_at="test",
            bands=bands_desc,
        ),
        ds_dir,
    )
    return store


class _LegacyBandMethodStore:
    """Mock store implementing only legacy has_high_band() without split flags."""

    def __init__(self, has_high: bool) -> None:
        self._has_high = has_high
        self.descriptor = DatasetDescriptor("16.22", "normal", "常规", "patches/16.22/normal", "", has_high)

    def has_high_band(self) -> bool:
        return self._has_high


class _PartialSplitMethodStore:
    """Mock store implementing split has_high_augments() / has_high_items()."""

    def __init__(self, aug: bool, items: bool) -> None:
        self._aug = aug
        self._items = items

    def has_high_augments(self) -> bool:
        return self._aug

    def has_high_items(self) -> bool:
        return self._items

    def has_high_band(self) -> bool:
        return self._aug or self._items


def test_real_datastore_three_band_datasets_and_lookup_hint(tmp_path: Path) -> None:
    # 1. No bands/high directory at all
    store_all = _load_temp_store(tmp_path, "no_high", patch="16.23", bands_desc=False)
    assert store_all.has_high_augments() is False
    assert store_all.has_high_items() is False
    assert store_all.has_high_band() is False
    assert resolve_store_high_flags(store_all) == (False, False)

    txt, color, tip = resolve_lookup_band_hint(store_all)
    assert txt == "当前版本全量数据"
    assert color == "#A09B8C"
    assert "全量数据" in tip

    # 2. Only bands/high/heroes.json + hero_augments.json (mirrors live 16.23/normal state)
    store_aug_only = _load_temp_store(
        tmp_path,
        "aug_only",
        patch="16.23",
        bands_desc=True,
        high_augments=True,
        high_item_recs=False,
        high_core_builds=False,
    )
    assert store_aug_only.has_high_augments() is True
    assert store_aug_only.has_high_items() is False
    assert store_aug_only.has_high_band() is True
    assert resolve_store_high_flags(store_aug_only) == (True, False)

    txt2, color2, tip2 = resolve_lookup_band_hint(store_aug_only)
    assert txt2 == "仅高分海克斯 · 出装全量"
    assert color2 == "#FBBF24"
    assert "高分海克斯" in tip2 and "全量" in tip2

    # 3a. Full high band (augments + hero_item_recommendations + core_builds)
    store_full = _load_temp_store(
        tmp_path,
        "full_high",
        patch="16.22",
        bands_desc=True,
        high_augments=True,
        high_item_recs=True,
        high_core_builds=True,
    )
    assert store_full.has_high_augments() is True
    assert store_full.has_high_items() is True
    assert store_full.has_high_band() is True
    assert resolve_store_high_flags(store_full) == (True, True)

    txt3, color3, tip3 = resolve_lookup_band_hint(store_full)
    assert txt3 == "✓ 支持高分 Top5%"
    assert color3 == "#0AC8B9"
    assert "高分" in tip3

    # 3b. High band with core_builds.json (without hero_item_recommendations.json) still counts as has_high_items=True
    store_core_only = _load_temp_store(
        tmp_path,
        "core_only",
        patch="16.22",
        bands_desc=True,
        high_augments=True,
        high_item_recs=False,
        high_core_builds=True,
    )
    assert store_core_only.has_high_augments() is True
    assert store_core_only.has_high_items() is True
    assert resolve_store_high_flags(store_core_only) == (True, True)


def test_duck_typed_and_legacy_store_backward_compatibility(tmp_path: Path) -> None:
    assert resolve_store_high_flags(None) == (False, False)
    assert resolve_lookup_band_hint(None)[:2] == ("当前版本全量数据", "#A09B8C")

    # Legacy mock with only has_high_band()
    assert resolve_store_high_flags(_LegacyBandMethodStore(True)) == (True, True)
    assert resolve_lookup_band_hint(_LegacyBandMethodStore(True))[:2] == ("✓ 支持高分 Top5%", "#0AC8B9")
    assert resolve_store_high_flags(_LegacyBandMethodStore(False)) == (False, False)
    assert resolve_lookup_band_hint(_LegacyBandMethodStore(False))[:2] == ("当前版本全量数据", "#A09B8C")

    # Legacy mock with only descriptor.bands attribute
    desc_true_store = SimpleNamespace(descriptor=SimpleNamespace(bands=True))
    desc_false_store = SimpleNamespace(descriptor=SimpleNamespace(bands=False))
    assert resolve_store_high_flags(desc_true_store) == (True, True)
    assert resolve_lookup_band_hint(desc_true_store)[:2] == ("✓ 支持高分 Top5%", "#0AC8B9")
    assert resolve_store_high_flags(desc_false_store) == (False, False)
    assert resolve_lookup_band_hint(desc_false_store)[:2] == ("当前版本全量数据", "#A09B8C")

    # Unloaded DataStore with legacy direct _has_high_band mutation (mirrors test_ui_v151_c2)
    static = StaticAssetsManager(cache_dir=tmp_path / "static_legacy", fetcher=lambda _u: b"{}")
    legacy_ds = DataStore(static)
    legacy_ds._has_high_band = True
    assert resolve_store_high_flags(legacy_ds) == (True, True)
    legacy_ds._has_high_band = False
    assert resolve_store_high_flags(legacy_ds) == (False, False)

    # Edge fallback: items=True but augments=False resolves to full-rank lookup hint
    items_only_mock = _PartialSplitMethodStore(False, True)
    assert resolve_store_high_flags(items_only_mock) == (False, True)
    assert resolve_lookup_band_hint(items_only_mock)[:2] == ("当前版本全量数据", "#A09B8C")


@pytest.mark.parametrize(
    ("band_mode", "has_high_band", "has_high_items", "exp_visible", "exp_text"),
    [
        # 2-argument legacy compatibility (has_high_items=None -> fallback to has_high_band)
        ("blended", False, None, True, "⚠ 当前补丁无前5%统计，已自动回退全量数据"),
        ("blended", True, None, False, ""),
        ("high", False, None, True, "⚠ 当前补丁无前5%统计，已自动回退全量数据"),
        ("high", True, None, False, ""),
        ("all", False, None, False, ""),
        ("all", True, None, False, ""),
        # 3-argument split high-band states
        ("high", True, False, True, "⚠ 当前补丁仅含高分海克斯，出装已回退全量数据"),
        ("blended", True, False, True, "⚠ 当前补丁仅含高分海克斯，出装已回退全量数据"),
        ("high", True, True, False, ""),
        ("blended", True, True, False, ""),
        ("all", True, False, False, ""),
        (" HIGH ", False, False, True, "⚠ 当前补丁无前5%统计，已自动回退全量数据"),
        ("", False, False, False, ""),
    ],
)
def test_resolve_drawer_band_notice_states(
    band_mode: str,
    has_high_band: bool,
    has_high_items: bool | None,
    exp_visible: bool,
    exp_text: str,
) -> None:
    visible, text, tooltip = resolve_drawer_band_notice(band_mode, has_high_band, has_high_items)
    assert visible is exp_visible
    assert text == exp_text
    if exp_visible:
        assert tooltip
        assert "全量" in tooltip
    else:
        assert tooltip == ""


def test_resolve_champ_select_band_header_states() -> None:
    store_none = _PartialSplitMethodStore(False, False)
    store_aug_only = _PartialSplitMethodStore(True, False)
    store_full = _PartialSplitMethodStore(True, True)

    # 1. No high band in high/blended -> yellow fallback notice (#FDE68A)
    txt, css, tip = resolve_champ_select_band_header("16.23 · 常规", "high", store_none)
    assert txt == "16.23 · 常规 · 无前5%统计已回退全量"
    assert "#FDE68A" in css
    assert "font-size: 10px" in css
    assert "全量" in tip

    txt_noprefix, css_noprefix, _ = resolve_champ_select_band_header("", "blended", store_none)
    assert txt_noprefix == "无前5%统计已回退全量"
    assert "#FDE68A" in css_noprefix

    # 2. High augments only -> cyan header (#0AC8B9) + explicit tooltip explaining item fallback
    txt_ao_hi, css_ao_hi, tip_ao_hi = resolve_champ_select_band_header("16.23 · 常规", "high", store_aug_only)
    assert txt_ao_hi == "16.23 · 常规 · 高分5%"
    assert "#0AC8B9" in css_ao_hi
    assert "font-size: 11px" in css_ao_hi
    assert "海克斯" in tip_ao_hi and "出装" in tip_ao_hi and "全量" in tip_ao_hi

    txt_ao_bl, css_ao_bl, tip_ao_bl = resolve_champ_select_band_header("16.23 · 常规", "blended", store_aug_only)
    assert txt_ao_bl == "16.23 · 常规 · 均衡高分"
    assert "#0AC8B9" in css_ao_bl
    assert "出装" in tip_ao_bl and "全量" in tip_ao_bl

    # 3. Full high band (augments + items) -> cyan header (#0AC8B9) + standard high-band tooltip
    txt_fu_hi, css_fu_hi, tip_fu_hi = resolve_champ_select_band_header("16.22 · 常规", "high", store_full)
    assert txt_fu_hi == "16.22 · 常规 · 高分5%"
    assert "#0AC8B9" in css_fu_hi
    assert "高分分段统计" in tip_fu_hi
    assert "回退全量" not in tip_fu_hi

    txt_fu_bl, css_fu_bl, _ = resolve_champ_select_band_header("", "blended", store_full)
    assert txt_fu_bl == "均衡高分"
    assert "#0AC8B9" in css_fu_bl

    # 4. All-rank mode ("all") -> gold version prefix (#C8AA6E) and empty tooltip regardless of store
    for st in (store_none, store_aug_only, store_full):
        txt_all, css_all, tip_all = resolve_champ_select_band_header("16.23 · 常规", "all", st)
        assert txt_all == "16.23 · 常规"
        assert "#C8AA6E" in css_all
        assert "font-size: 11px" in css_all
        assert tip_all == ""


def test_data_band_status_module_has_no_pyside6_dependency() -> None:
    module_path = Path(__file__).resolve().parent.parent / "src" / "hex_helper" / "ui" / "data_band_status.py"
    tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])
    assert "PySide6" not in imported_roots
    assert "PyQt6" not in imported_roots
    assert "PyQt5" not in imported_roots


def _qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_real_pyside6_lookup_window_split_hints_and_legacy_notice_bar(tmp_path: Path) -> None:
    app = _qt_app()
    ack_calls = 0
    opt_out_calls = 0

    def _on_ack() -> None:
        nonlocal ack_calls
        ack_calls += 1

    def _on_opt_out() -> None:
        nonlocal opt_out_calls
        opt_out_calls += 1

    cfg = AppConfig(telemetry_enabled=True, acknowledged_notices=[])
    lw = LookupWindow(
        cfg=cfg,
        on_ack_telemetry_notice=_on_ack,
        on_opt_out_telemetry=_on_opt_out,
    )
    lw.resize(980, 660)
    lw.show()
    app.processEvents()

    assert lw.legacy_telemetry_notice_bar is not None
    assert lw.legacy_telemetry_notice_bar.isVisible() is True

    store_none = _load_temp_store(tmp_path, "lw_none", bands_desc=False)
    store_aug_only = _load_temp_store(tmp_path, "lw_aug", bands_desc=True, high_augments=True)
    store_full = _load_temp_store(
        tmp_path,
        "lw_full",
        bands_desc=True,
        high_augments=True,
        high_item_recs=True,
        high_core_builds=True,
    )

    lw.bind_store(store_none)
    assert lw.data_band_hint_lbl.text() == "当前版本全量数据"
    lw.bind_store(store_aug_only)
    assert lw.data_band_hint_lbl.text() == "仅高分海克斯 · 出装全量"
    assert "高分海克斯" in lw.data_band_hint_lbl.toolTip()
    lw.bind_store(store_full)
    assert lw.data_band_hint_lbl.text() == "✓ 支持高分 Top5%"

    # Wallet with current v1.5.8 agreement version hides notice bar cleanly and stays hidden across settings save
    lw.refresh_legacy_telemetry_notice({"terms_version": USER_AGREEMENT_VERSION})
    assert lw.legacy_telemetry_notice_bar.isVisible() is False
    lw._save_clicked()
    app.processEvents()
    assert lw.legacy_telemetry_notice_bar.isVisible() is False

    # Legacy wallet keeps notice visible until acknowledged or opted out
    lw.refresh_legacy_telemetry_notice({"terms_version": "v1.5.6-202612"})
    assert lw.legacy_telemetry_notice_bar.isVisible() is True

    lw.legacy_telemetry_notice_bar.opt_out_btn.click()
    app.processEvents()
    assert opt_out_calls == 1
    assert cfg.telemetry_enabled is False
    assert LEGACY_TELEMETRY_NOTICE_ID in cfg.acknowledged_notices
    assert lw.telemetry_chk.isChecked() is False
    assert lw.legacy_telemetry_notice_bar.isVisible() is False

    cfg2 = AppConfig(telemetry_enabled=True, acknowledged_notices=[])
    lw2 = LookupWindow(cfg=cfg2, on_ack_telemetry_notice=_on_ack)
    lw2.show()
    app.processEvents()
    assert lw2.legacy_telemetry_notice_bar is not None
    lw2.legacy_telemetry_notice_bar.ack_btn.click()
    app.processEvents()
    assert ack_calls == 1
    assert cfg2.telemetry_enabled is True
    assert LEGACY_TELEMETRY_NOTICE_ID in cfg2.acknowledged_notices
    assert lw2.legacy_telemetry_notice_bar.isVisible() is False

    lw.close()
    lw2.close()
    app.processEvents()


def test_real_pyside6_drawer_and_champ_select_split_high_band_status(tmp_path: Path) -> None:
    app = _qt_app()

    drawer = EdgeBuildDrawer()
    drawer.set_data_band_status("high", False)
    assert not drawer.band_fallback_lbl.isHidden()
    assert "无前5%统计" in drawer.band_fallback_lbl.text()

    drawer.set_data_band_status("blended", True, has_high_items=False)
    assert not drawer.band_fallback_lbl.isHidden()
    assert "仅含高分海克斯" in drawer.band_fallback_lbl.text()
    assert "出装已回退全量数据" in drawer.band_fallback_lbl.text()

    drawer.set_data_band_status("high", True, True)
    assert drawer.band_fallback_lbl.isHidden()
    drawer.close()

    store_none = _load_temp_store(tmp_path, "cs_none", bands_desc=False)
    store_aug_only = _load_temp_store(tmp_path, "cs_aug", bands_desc=True, high_augments=True)
    store_full = _load_temp_store(
        tmp_path,
        "cs_full",
        bands_desc=True,
        high_augments=True,
        high_item_recs=True,
        high_core_builds=True,
    )

    ov = ChampSelectOverlay()
    cs = ChampSelectState(2400, "KIWI", True, "105", ("105",), ())

    ov.update_state(cs, store_none, data_band_mode="high")
    app.processEvents()
    assert "无前5%统计已回退全量" in ov.patch_lbl.text()

    ov.update_state(cs, store_aug_only, data_band_mode="high")
    app.processEvents()
    assert "高分5%" in ov.patch_lbl.text()
    assert "出装自动回退全量数据" in ov.patch_lbl.toolTip()

    ov.update_state(cs, store_full, data_band_mode="blended")
    app.processEvents()
    assert "均衡高分" in ov.patch_lbl.text()
    assert "高分分段统计" in ov.patch_lbl.toolTip()

    ov.update_state(cs, store_full, data_band_mode="all")
    app.processEvents()
    assert "高分" not in ov.patch_lbl.text()
    assert ov.patch_lbl.toolTip() == ""

    ov.close()
    app.processEvents()
