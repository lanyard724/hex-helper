"""Comprehensive UI, dual-layer persistence, blind-calibration, CLI smoke & isolation tests."""

from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import time
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QWidget,
)
import pytest

from hex_helper.calibrator import (
    CalibrationLoggerStore,
    ExpertProfile,
    load_offline_baseline,
    resolve_bundled_seed_dir,
)
from hex_helper.calibrator.main import main as calibrator_cli_main
from hex_helper.calibrator.ui import ItemPickerDialog
from hex_helper.calibrator.ui.calibrator_window import (
    CalibratorMainWindow,
    _matches_special_category,
)
from hex_helper.data.special_builds import SpecialAugmentDatabase
from hex_helper.ui.hextech_widgets import HextechActionButton, HextechNavButton
from hex_helper.ui.lookup_window import LookupWindow
from hex_helper.ui.theme import resolve_assets_dir


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-calibrator-ui"])
    return app


@pytest.fixture(scope="module")
def offline_baseline():
    return load_offline_baseline(resolve_bundled_seed_dir())


def _make_window(tmp_path: Path, offline_baseline) -> tuple[CalibratorMainWindow, CalibrationLoggerStore]:
    ws = tmp_path / "workspace"
    store = CalibrationLoggerStore(ws, offline_baseline)
    win = CalibratorMainWindow(offline_baseline, store)
    win.show()
    QApplication.processEvents()
    return win, store


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_three_sheets_loaded_filters_and_responsive_layout(
    qapp: QApplication,
    tmp_path: Path,
    offline_baseline,
) -> None:
    win, _store = _make_window(tmp_path, offline_baseline)

    # Header elements & 3 nav tabs
    assert win.title_lbl.text() == "HEXHELPER · 高分装备校准器 26.24"
    assert [b.text() for b in win.nav_btns] == ["特殊流派校准", "英雄常规校准", "高分玩家理解"]
    assert win.export_btn.text() == "导出校准反馈包 (.zip)"

    # All 3 right-hand panes are wrapped in resizable QScrollArea
    for scroll in (win.special_scroll, win.hero_scroll, win.insight_scroll):
        assert isinstance(scroll, QScrollArea)
        assert scroll.widgetResizable() is True

    # Minimum size & unclipped buttons at both 1280x820 and 1024x680
    assert win.minimumWidth() == 1024 and win.minimumHeight() == 680
    ok_default, issues_default = win.check_header_buttons_unclipped()
    assert ok_default, f"Clipped at default size: {issues_default}"

    win.resize(1024, 680)
    QApplication.processEvents()
    ok_min, issues_min = win.check_header_buttons_unclipped()
    assert ok_min, f"Clipped at 1024x680: {issues_min}"

    # Sheet 1: 92 special augments loaded with progress prefix & rarity tag
    assert win.special_list.count() == 92
    assert win.special_list.item(0).text().startswith("[·] ")

    # Category filter alignment with lookup_window._matches_special_category across ALL 7 categories & 92 entries
    assets_dir = resolve_assets_dir()
    sp_path = assets_dir / "special_augment_builds.json"
    sp_db = SpecialAugmentDatabase(bundled_path=sp_path, user_override_path=sp_path)
    for cat in ("全部", "奶盾", "灼烧", "坦度", "攻速暴击", "蓝量", "质变"):
        expected_ids = {
            e.augment_id
            for e in sp_db.entries
            if LookupWindow._matches_special_category(e, cat)
        }
        actual_ids = {
            rec.target_id
            for rec in offline_baseline.special_records
            if _matches_special_category(rec, cat)
        }
        assert actual_ids == expected_ids, f"Category {cat!r} mismatch vs lookup_window"

    win.special_cat_btns["奶盾"].click()
    QApplication.processEvents()
    heal_count = win.special_list.count()
    assert 0 < heal_count < 92
    heal_names = [win.special_list.item(i).text() for i in range(heal_count)]
    assert any("迷人蝴蝶" in t for t in heal_names)

    win.special_cat_btns["全部"].click()
    QApplication.processEvents()
    assert win.special_list.count() == 92

    # Slang & pinyin search on Sheet 1
    win.special_search.setText("小蝴蝶")
    QApplication.processEvents()
    assert win.special_list.count() >= 1
    assert "迷人蝴蝶" in win.special_list.item(0).text()

    win.special_search.setText("xhd")
    QApplication.processEvents()
    assert any("迷人蝴蝶" in win.special_list.item(i).text() for i in range(win.special_list.count()))

    win.special_search.setText("")
    QApplication.processEvents()
    assert win.special_list.count() == 92

    # Sheet 2: 173 heroes loaded + search by CN name, title, and pinyin initials
    win.switch_page(1)
    QApplication.processEvents()
    assert win.hero_list.count() == 173
    assert win.hero_list.item(0).text().startswith("[·] ")

    win.hero_search.setText("亚索")
    QApplication.processEvents()
    assert win.hero_list.count() >= 1
    assert "亚索" in win.hero_list.item(0).text()

    win.hero_search.setText("疾风剑豪")
    QApplication.processEvents()
    assert any("亚索" in win.hero_list.item(i).text() for i in range(win.hero_list.count()))

    win.hero_search.setText("jfjh")
    QApplication.processEvents()
    assert any("亚索" in win.hero_list.item(i).text() for i in range(win.hero_list.count()))

    win.hero_search.setText("")
    QApplication.processEvents()
    assert win.hero_list.count() == 173


def test_slot_editor_advice_panel_dwell_and_realtime_persistence(
    qapp: QApplication,
    tmp_path: Path,
    offline_baseline,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, store = _make_window(tmp_path, offline_baseline)

    # Focus target 1002 (尖端发明家)
    idx_1002 = next(
        i for i in range(win.special_list.count())
        if "尖端发明家" in win.special_list.item(i).text()
    )
    win.special_list.setCurrentRow(idx_1002)
    QApplication.processEvents()
    tid = win.current_special_id()
    assert tid == "1002"

    # Drive real SlotGridEditor child widgets + mocked ItemPickerDialog
    monkeypatch.setattr(ItemPickerDialog, "exec", lambda self: int(QDialog.DialogCode.Accepted))
    picks = iter(["3089", "3157", "6696", "3118"])
    monkeypatch.setattr(ItemPickerDialog, "selected_item_id", lambda self: next(picks))

    # 1. Replace slot 0 item 0 -> 3089 via clicking item row button
    card0 = win.special_slot_editor.slot_card(0)
    card0._items_container_widgets[0].findChildren(QAbstractButton)[0].click()
    # 2. Add parallel item to slot 0 -> 3157 via clicking "+ 添加并列"
    card0._add_btn.click()
    # 3. Within-slot reorder (pos 1 -> pos 0) via clicking row 1 "↑" button
    card0._items_container_widgets[1].findChildren(QPushButton)[1].click()
    # 4. Cross-slot swap (slot 0 <-> slot 1) via clicking slot 0 "→" button
    card0._swap_right_btn.click()
    # 5. Force toggle on slot 1 pos 0 via clicking "★" button
    card1 = win.special_slot_editor.slot_card(1)
    card1._items_container_widgets[0].findChildren(QPushButton)[0].click()
    QApplication.processEvents()

    # Check AdvicePanel condition tag pill toggle + "+ 添加陷阱装" button + debounced text
    win.special_advice_panel._tag_buttons["vs_tank"].click()
    win.special_advice_panel._add_trap_btn.click()
    win.special_advice_panel._add_trap_btn.click()
    # Simulate typing in AdvicePanel WITHOUT waiting 350ms, then switch target -> auto flush
    win.special_advice_panel._advice_edit.setPlainText("棱彩对局优先保命与功能性")
    time.sleep(0.02)

    # Switch to next special augment -> must flush pending text AND record dwell for 1002
    other_row = 1 if idx_1002 != 1 else 2
    win.special_list.setCurrentRow(other_row)
    QApplication.processEvents()
    other_id = win.current_special_id()
    assert other_id != tid

    # Confirm second target as-is via AdvicePanel button
    win.special_advice_panel._confirm_btn.click()
    QApplication.processEvents()
    assert "[✓]" in win.special_list.item(other_row).text()
    assert "[改]" in win.special_list.item(idx_1002).text()
    assert "流派 2/92" in win.progress_lbl.text()

    # Test status filter pills on Sheet 1
    win.special_status_btns["confirmed"].click()
    QApplication.processEvents()
    assert win.special_list.count() == 1
    assert other_id == win.current_special_id()

    win.special_status_btns["edited"].click()
    QApplication.processEvents()
    assert win.special_list.count() == 1
    assert win.current_special_id() == "1002"

    # Reset 1002 back to default? Keep 1002 edited, test reset on Hero tab instead
    win.special_status_btns["all"].click()
    QApplication.processEvents()

    # Switch to Sheet 2, edit a hero, verify flush & reset
    win.switch_page(1)
    QApplication.processEvents()
    yasuo_row = next(
        i for i in range(win.hero_list.count())
        if "亚索" in win.hero_list.item(i).text()
    )
    win.hero_list.setCurrentRow(yasuo_row)
    QApplication.processEvents()
    assert win.current_hero_id() == "157"
    win.hero_slot_editor.item_replace_requested.emit(0, 0, "3031")
    win.hero_advice_panel._advice_edit.setPlainText("优先暴击两件套后补防装")
    time.sleep(0.02)

    # Close window -> must flush hero advice text & record dwell
    win.close()
    QApplication.processEvents()

    # Reload from calibration_state.json on disk to assert atomic persistence
    reloaded = CalibrationLoggerStore(store.workspace_dir, offline_baseline)
    ent_1002 = reloaded.state.special_entries["1002"]
    assert ent_1002.status in ("tweaked", "rewritten")
    assert ent_1002.advice_text == "棱彩对局优先保命与功能性"
    assert "vs_tank" in ent_1002.condition_tags
    assert ent_1002.trap_items == ["6696", "3118"]
    assert ent_1002.total_dwell_ms >= 1
    # After swap(0, 1), slot 1 has [3157 (force toggled True), 3089]
    assert ent_1002.calibrated_slots[1].items[0].item_id == "3157"
    assert ent_1002.calibrated_slots[1].items[0].is_force is True
    assert ent_1002.calibrated_slots[1].items[1].item_id == "3089"

    ent_157 = reloaded.state.hero_entries["157"]
    assert ent_157.calibrated_slots[0].items[0].item_id == "3031"
    assert ent_157.advice_text == "优先暴击两件套后补防装"
    assert ent_157.total_dwell_ms >= 1

    # Verify JSONL event stream completeness
    events = _read_jsonl(store.events_path)
    event_types = {ev["event_type"] for ev in events}
    for required_ev in (
        "session_started",
        "open_target",
        "replace_slot_item",
        "add_parallel_item",
        "move_item_within_slot",
        "swap_slots",
        "toggle_force_flag",
        "set_trap_items",
        "update_advice",
        "mark_confirmed_as_is",
        "dwell",
    ):
        assert required_ev in event_types

    # Also verify reset_target_to_baseline through a fresh window
    win2 = CalibratorMainWindow(offline_baseline, reloaded)
    win2.show()
    win2.switch_page(1)
    yasuo_row2 = next(
        i for i in range(win2.hero_list.count())
        if "亚索" in win2.hero_list.item(i).text()
    )
    win2.hero_list.setCurrentRow(yasuo_row2)
    QApplication.processEvents()
    win2.hero_advice_panel._reset_btn.click()
    QApplication.processEvents()
    assert reloaded.state.hero_entries["157"].status == "unseen"
    assert "[·]" in win2.hero_list.item(yasuo_row2).text()
    win2.close()


def test_sheet3_insights_crud_and_expert_profile(
    qapp: QApplication,
    tmp_path: Path,
    offline_baseline,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, store = _make_window(tmp_path, offline_baseline)

    # Test ExpertProfile modal update
    monkeypatch.setattr(
        "hex_helper.calibrator.ui.calibrator_window._ExpertProfileDialog.exec",
        lambda self: int(QDialog.DialogCode.Accepted),
    )
    monkeypatch.setattr(
        "hex_helper.calibrator.ui.calibrator_window._ExpertProfileDialog.profile",
        lambda self: ExpertProfile(
            nickname="阿岚测试",
            server="艾欧尼亚",
            rank_tier="宗师",
            notes="主玩战士与软辅",
        ),
    )
    win.profile_btn.click()
    QApplication.processEvents()
    assert store.state.expert_profile.nickname == "阿岚测试"
    assert "阿岚测试" in win.profile_btn.text()
    assert "艾欧尼亚" in win.profile_btn.text()

    # Switch to Sheet 3
    win.switch_page(2)
    QApplication.processEvents()
    assert win.insight_list.count() == 0
    assert win.insight_title_edit.isEnabled() is False

    # Create new insight
    win.new_insight_btn.click()
    QApplication.processEvents()
    assert win.insight_list.count() == 1
    assert win.insight_title_edit.isEnabled() is True
    assert "理解 1" in win.progress_lbl.text()

    win.insight_title_edit.setText("26.24 法师双穿顺位判断")
    idx_prio = win.insight_category_combo.findData("item_priority")
    win.insight_category_combo.setCurrentIndex(idx_prio)
    win.insight_content_edit.setPlainText("对面两名前排以上优先法穿棒，纯脆皮局影焰收益更高。")

    # Mock ItemPickerDialog for adding related item
    monkeypatch.setattr(ItemPickerDialog, "exec", lambda self: int(QDialog.DialogCode.Accepted))
    monkeypatch.setattr(ItemPickerDialog, "selected_item_id", lambda self: "3135")
    win.insight_add_item_btn.click()
    QApplication.processEvents()

    # Mock _EntityPickerDialog for adding related hero & augment
    monkeypatch.setattr(
        "hex_helper.calibrator.ui.calibrator_window._EntityPickerDialog.exec",
        lambda self: int(QDialog.DialogCode.Accepted),
    )
    monkeypatch.setattr(
        "hex_helper.calibrator.ui.calibrator_window._EntityPickerDialog.selected_id",
        lambda self: "157" if "英雄" in self.windowTitle() else "1002",
    )
    win.insight_add_hero_btn.click()
    win.insight_add_augment_btn.click()
    win.insight_save_btn.click()
    QApplication.processEvents()

    # Reload from disk and verify
    reloaded = CalibrationLoggerStore(store.workspace_dir, offline_baseline)
    assert len(reloaded.state.global_insights) == 1
    ins = reloaded.state.global_insights[0]
    assert ins.title == "26.24 法师双穿顺位判断"
    assert ins.category == "item_priority"
    assert "法穿棒" in ins.content
    assert ins.related_item_ids == ["3135"]
    assert ins.related_hero_ids == ["157"]
    assert ins.related_augment_ids == ["1002"]

    # Category filter test on Sheet 3
    idx_trap = win.insight_filter_combo.findData("trap_item")
    win.insight_filter_combo.setCurrentIndex(idx_trap)
    QApplication.processEvents()
    assert win.insight_list.count() == 0

    win.insight_filter_combo.setCurrentIndex(0)  # all
    QApplication.processEvents()
    assert win.insight_list.count() == 1

    # Delete insight
    win.insight_delete_btn.click()
    QApplication.processEvents()
    assert win.insight_list.count() == 0
    assert "理解 0" in win.progress_lbl.text()

    reloaded_after_del = CalibrationLoggerStore(store.workspace_dir, offline_baseline)
    assert len(reloaded_after_del.state.global_insights) == 0
    win.close()


def test_strict_collector_side_blind_calibration_zero_winrate_leak(
    qapp: QApplication,
    tmp_path: Path,
    offline_baseline,
) -> None:
    win, _store = _make_window(tmp_path, offline_baseline)

    forbidden_terms = ("win_rate", "pick_rate", "胜率", "选用率", "选取率", "出场率", "高胜率", "低胜率")
    re_wr_pr_token = re.compile(r"(?<![A-Za-z])(?:WR|PR)(?![A-Za-z])")
    re_any_pct = re.compile(r"\d+(?:\.\d+)?%")
    re_stat_pct = re.compile(r"\d+(?:\.\d+)?%\s*(?:胜率|选用率|选取率|出场率|胜|选|delta)")

    def _collect_widget_texts(root_widget: QWidget) -> list[tuple[str, str]]:
        texts: list[tuple[str, str]] = []
        for w in [root_widget, *root_widget.findChildren(QWidget)]:
            name = w.objectName() or type(w).__name__
            if isinstance(w, (QLabel, QPushButton, HextechActionButton, HextechNavButton)):
                texts.append((name, w.text()))
            elif isinstance(w, QLineEdit):
                texts.append((name, w.text()))
                texts.append((f"{name}.placeholder", w.placeholderText()))
            elif isinstance(w, QPlainTextEdit):
                texts.append((f"{name}.placeholder", w.placeholderText()))
            elif isinstance(w, QComboBox):
                for i in range(w.count()):
                    texts.append((f"{name}[{i}]", w.itemText(i)))
            if w.toolTip():
                texts.append((f"{name}.tooltip", w.toolTip()))
        return texts

    # Check header + all 3 sheets
    for page_idx in (0, 1, 2):
        win.switch_page(page_idx)
        QApplication.processEvents()
        for src, txt in _collect_widget_texts(win):
            for term in forbidden_terms:
                assert term not in txt, f"Forbidden term {term!r} leaked in page {page_idx} {src}: {txt!r}"
            assert not re_wr_pr_token.search(txt), f"WR/PR token leaked in {src}: {txt!r}"
            assert not re_stat_pct.search(txt), f"Statistical % leaked in {src}: {txt!r}"
            # Sheet 2 (heroes), Sheet 3 (insights), and topbar MUST have zero '%' anywhere
            if page_idx in (1, 2) or src.startswith("Calibrator"):
                assert not re_any_pct.search(txt), f"Unexpected % in page {page_idx} {src}: {txt!r}"

    # Scan ALL 92 rows of special_list and ALL 173 rows of hero_list
    assert win.special_list.count() == 92
    for i in range(win.special_list.count()):
        row_txt = win.special_list.item(i).text()
        for term in forbidden_terms:
            assert term not in row_txt
        assert not re_any_pct.search(row_txt), f"Unexpected % in special_list row {i}: {row_txt!r}"

    assert win.hero_list.count() == 173
    for i in range(win.hero_list.count()):
        row_txt = win.hero_list.item(i).text()
        for term in forbidden_terms:
            assert term not in row_txt
        assert not re_any_pct.search(row_txt), f"Unexpected % in hero_list row {i}: {row_txt!r}"

    win.close()


def test_calibrator_cli_smoke_export_and_screenshot(
    qapp: QApplication,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed_dir = resolve_bundled_seed_dir()
    ws_export = tmp_path / "ws_export"
    zip_out = tmp_path / "exports" / "smoke_pack.zip"

    rc1 = calibrator_cli_main(
        [
            "--seed-dir",
            str(seed_dir),
            "--workspace-dir",
            str(ws_export),
            "--smoke-export",
            str(zip_out),
        ]
    )
    assert rc1 == 0
    assert zip_out.is_file()
    out1 = json.loads(capsys.readouterr().out)
    assert out1["ok"] is True
    assert out1["special_total"] == 92
    assert out1["hero_total"] == 173

    with zipfile.ZipFile(zip_out, "r") as zf:
        names = set(zf.namelist())
        assert names == {
            "calibration_state.json",
            "calibration_events.jsonl",
            "summary_readable.md",
            "manifest.json",
        }
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        for fname, meta in manifest["files"].items():
            assert hashlib.sha256(zf.read(fname)).hexdigest() == meta["sha256"]

    # GUI screenshot + auto-exit smoke
    ws_gui = tmp_path / "ws_gui"
    png_out = tmp_path / "shots" / "smoke_ui.png"
    rc2 = calibrator_cli_main(
        [
            "--seed-dir",
            str(seed_dir),
            "--workspace-dir",
            str(ws_gui),
            "--smoke-screenshot",
            str(png_out),
            "--smoke-exit",
        ]
    )
    assert rc2 == 0
    assert png_out.is_file() and png_out.stat().st_size > 1000
    pm = QPixmap(str(png_out))
    assert not pm.isNull()
    assert pm.width() >= 1024 and pm.height() >= 680
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is True
    assert out2["buttons_unclipped"] is True


def test_commercial_client_and_spec_strict_isolation_dl10() -> None:
    """AST + text scan ensuring commercial entrypoints and spec never import hex_helper.calibrator."""
    repo_root = Path(__file__).resolve().parents[1]
    py_targets = (
        repo_root / "src" / "hex_helper" / "main.py",
        repo_root / "src" / "hex_helper" / "app.py",
        repo_root / "src" / "hex_helper" / "ui" / "lookup_window.py",
    )
    for path in py_targets:
        src = path.read_text(encoding="utf-8")
        assert "hex_helper.calibrator" not in src, f"Forbidden calibrator ref in {path}"
        tree = ast.parse(src, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "calibrator" not in alias.name.lower(), (
                        f"Forbidden import {alias.name!r} in {path}"
                    )
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").lower()
                assert "calibrator" not in mod, f"Forbidden ImportFrom {mod!r} in {path}"
                for alias in node.names:
                    assert "calibrator" not in alias.name.lower(), (
                        f"Forbidden imported symbol {alias.name!r} in {path}"
                    )

    spec_path = repo_root / "packaging" / "hex_helper.spec"
    spec_src = spec_path.read_text(encoding="utf-8")
    for forbidden_token in ("hex_helper.calibrator", "hex_calibrator", "calibrator_seed"):
        assert forbidden_token not in spec_src, f"Forbidden token {forbidden_token!r} in {spec_path}"
