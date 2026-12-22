from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace

SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.config import AppConfig
from hex_helper.scoring.matchup_optimizer import _normalize_band_mode
from hex_helper.ui.data_band_status import (
    HIGH_BAND_BETA_WARNING_BODY,
    HIGH_BAND_BETA_WARNING_TITLE,
    resolve_hero_high_band_badge,
)


def test_config_beta_flags_default_false_and_roundtrip() -> None:
    cfg = AppConfig()
    assert cfg.high_band_beta_enabled is False
    assert cfg.high_band_beta_acked is False
    loaded = AppConfig.from_dict({"high_band_beta_enabled": True, "high_band_beta_acked": True})
    assert loaded.high_band_beta_enabled is True
    assert loaded.high_band_beta_acked is True
    assert HIGH_BAND_BETA_WARNING_TITLE
    assert "高分段" in HIGH_BAND_BETA_WARNING_BODY
    assert _normalize_band_mode("high_beta") == "high_beta"


def test_resolve_hero_high_band_badge_honestly_reports_samples_or_fallback() -> None:
    mock_store = SimpleNamespace(
        has_high_band=lambda: False,
        has_high_items=lambda: True,
        has_self_high_items=lambda: True,
        get_high_band_hero_sample_count=lambda hid: 48 if str(hid) == "99" else 0,
    )
    vis_off, _, _, _ = resolve_hero_high_band_badge(mock_store, "99", beta_enabled=False, band_mode="all")
    assert vis_off is False

    vis_hit, txt_hit, _, _ = resolve_hero_high_band_badge(mock_store, "99", beta_enabled=True, band_mode="high_beta")
    assert vis_hit is True and "48" in txt_hit and "Beta" in txt_hit

    vis_fb, txt_fb, _, _ = resolve_hero_high_band_badge(mock_store, "103", beta_enabled=True, band_mode="high_beta")
    assert vis_fb is True and "回退全量" in txt_fb


def test_real_pyside6_lookup_modal_and_drawer_css_restore(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication, QMessageBox
    from hex_helper.ui import lookup_window as lw_mod
    from hex_helper.ui.edge_drawer import EdgeBuildDrawer

    app = QApplication.instance() or QApplication([])
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(lw_mod.QMessageBox, "question", staticmethod(lambda *a, **kw: answers.pop(0)))

    cfg = AppConfig()
    lw = lw_mod.LookupWindow(cfg=cfg)
    lw._switch_page(3, force=True)
    lw.high_band_beta_chk.setChecked(True)
    app.processEvents()
    assert lw.high_band_beta_chk.isChecked() is False and cfg.high_band_beta_acked is False
    lw.high_band_beta_chk.setChecked(True)
    app.processEvents()
    assert lw.high_band_beta_chk.isChecked() is True and cfg.high_band_beta_acked is True
    lw.close()

    drawer = EdgeBuildDrawer()
    drawer.set_data_band_status("high_beta", False, True, hero_id="103", beta_enabled=True)
    assert "回退全量" in drawer.band_fallback_lbl.text()
    drawer.set_data_band_status("high", False, False, beta_enabled=False)
    assert "#C89B3C" in drawer.band_fallback_lbl.styleSheet()
    drawer.close()
    app.processEvents()
