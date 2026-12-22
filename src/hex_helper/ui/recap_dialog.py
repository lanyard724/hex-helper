"""Hextech post-match recap dialog, visibility customization editor, and local 20-match history browser."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from hex_helper.config import (
    DEFAULT_RECAP_TEMPLATE,
    RecapVisibilityOptions,
)
from hex_helper.data.recap_history import RecapHistoryEntry
from hex_helper.edition import PAYMENT_AND_REG_SUSPENDED
from hex_helper.data.recap_models import (
    MatchRecapData,
    format_cn_metric,
    format_duration,
    format_gold_k,
    resolve_rating,
    visible_skin_name,
)
from hex_helper.ui.hextech_widgets import HextechActionButton
from hex_helper.ui.match_recap_card import (
    COLLECTOR_TEMPLATE_IDS,
    RECAP_TEMPLATE_ORDER,
    RECAP_TEMPLATES,
    _safe_filename_part,
    get_recap_template_spec,
    normalize_recap_template,
    render_match_recap_image,
)
from hex_helper.ui.recap_palette import _load_local_image, mono_font, sans_font
from hex_helper.ui.theme import BASE_OVERLAY_QSS, load_app_icon

_COPY_BTN_DEFAULT_TEXT = "📋 一键复制战报图"
_COPY_BTN_COPIED_TEXT = "✓ 已复制，去群里 Ctrl+V 粘贴！"
_SAVE_BTN_DEFAULT_TEXT = "💾 保存图片"
_SAVE_BTN_SAVED_TEXT = "✓ 已保存图片"

_DIALOG_QSS = (
    BASE_OVERLAY_QSS
    + """
    QDialog {
        background-color: #040E1A;
        border: 1px solid #C8AA6E;
        font-family: "Microsoft YaHei UI", "Segoe UI Symbol", "Segoe UI", sans-serif;
    }
    QDialog QLabel {
        font-family: "Microsoft YaHei UI", "Segoe UI Symbol", "Segoe UI", sans-serif;
    }
    QFrame#RecapTemplateBar {
        background-color: #061322;
        border: 1px solid #463714;
        border-left: 3px solid #C8AA6E;
        border-radius: 2px;
    }
    QFrame#RecapCustomPanel, QFrame#RecapHistoryPanel {
        background-color: #061425;
        border: 1px solid #463714;
        border-left: 3px solid #0AC8B9;
        border-radius: 2px;
    }
    QPushButton#RecapTemplateChip {
        background-color: #081828;
        color: #A09B8C;
        border: 1px solid #463714;
        border-radius: 2px;
        padding: 4px 8px;
        font-size: 11px;
        font-weight: bold;
    }
    QPushButton#RecapTemplateChip:hover {
        border-color: #C8AA6E;
        color: #F0E6D2;
        background-color: #0B2034;
    }
    QPushButton#RecapTemplateChip:checked {
        background-color: #0B2A3C;
        color: #F0E6D2;
        border: 1px solid #0AC8B9;
    }
    QPushButton#RecapPanelToggleBtn {
        background-color: #091B2E;
        color: #C8AA6E;
        border: 1px solid #785A28;
        border-radius: 2px;
        padding: 4px 9px;
        font-size: 11px;
        font-weight: bold;
    }
    QPushButton#RecapPanelToggleBtn:hover {
        background-color: #0E2740;
        color: #F0E6D2;
        border-color: #C8AA6E;
    }
    QPushButton#RecapPanelToggleBtn:checked {
        background-color: #0B2E3E;
        color: #5EEAD4;
        border: 1px solid #0AC8B9;
    }
    QPushButton#RecapSeriesBtn {
        background-color: #081828;
        color: #A09B8C;
        border: 1px solid #463714;
        border-radius: 2px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: bold;
    }
    QPushButton#RecapSeriesBtn:hover {
        border-color: #C8AA6E;
        color: #F0E6D2;
    }
    QPushButton#RecapSeriesBtn:checked {
        background-color: #16263A;
        color: #F0E6D2;
        border: 1px solid #C8AA6E;
    }
    QFrame#RecapPreviewFrame {
        background-color: #020912;
        border: 1px solid #785A28;
        border-top: 2px solid #C8AA6E;
        border-radius: 2px;
    }
    QCheckBox#RecapVisCheck {
        color: #E2D9C5;
        font-size: 11px;
        spacing: 6px;
        background: transparent;
    }
    QCheckBox#RecapVisCheck::indicator {
        width: 14px;
        height: 14px;
        border: 1px solid #785A28;
        border-radius: 2px;
        background-color: #040E1A;
    }
    QCheckBox#RecapVisCheck::indicator:checked {
        border-color: #0AC8B9;
        background-color: #0AC8B9;
    }
    QRadioButton#RecapScaleRadio {
        color: #E2D9C5;
        font-size: 11px;
        spacing: 5px;
        background: transparent;
    }
    QLineEdit#RecapIdEdit {
        background-color: #030A13;
        color: #F0E6D2;
        border: 1px solid #463714;
        border-radius: 2px;
        padding: 4px 8px;
        font-size: 11px;
    }
    QLineEdit#RecapIdEdit:focus {
        border-color: #0AC8B9;
    }
    QScrollArea#RecapHistoryScroll,
    QWidget#RecapHistoryHost {
        background-color: #040E1A;
        border: 1px solid #2A384A;
        border-radius: 2px;
    }
    QFrame#RecapHistoryRow {
        background-color: #071626;
        border: 1px solid #2B3B4E;
        border-radius: 2px;
    }
    QFrame#RecapHistoryRow[active="true"] {
        background-color: #0B273A;
        border: 1px solid #0AC8B9;
    }
    QPushButton#RecapHistorySelectBtn {
        background: transparent;
        border: none;
        color: #F0E6D2;
        text-align: left;
        font-size: 11px;
        padding: 4px 6px;
    }
    QPushButton#RecapHistorySelectBtn:hover {
        color: #5EEAD4;
    }
    QPushButton#RecapHistoryDelBtn {
        background-color: #161822;
        color: #D96674;
        border: 1px solid #5A2832;
        border-radius: 2px;
        padding: 2px 7px;
        font-size: 11px;
    }
    QPushButton#RecapHistoryDelBtn:hover {
        background-color: #2B1822;
        border-color: #D96674;
        color: #F5B8C0;
    }
    """
)


def _format_played_at(played_at_ms: int) -> str:
    ms = int(played_at_ms or 0)
    if ms <= 0:
        return "刚刚"
    try:
        return datetime.fromtimestamp(ms / 1000.0).strftime("%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "--"


class RecapVisibilityEditorWidget(QFrame):
    """Reusable Hextech editor for the 8 recap visibility toggles, player ID override & 2x/3x scale."""

    def __init__(
        self,
        options: RecapVisibilityOptions | None = None,
        *,
        on_changed: Callable[[RecapVisibilityOptions], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("RecapCustomPanel")
        self._on_changed = on_changed
        self._suppress_emit = False
        opts = options if options is not None else RecapVisibilityOptions()

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(7)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title = QLabel("自定义战报卡显示内容与画质", self)
        title.setFont(sans_font(12, bold=True))
        title.setStyleSheet("color: #C8AA6E; background: transparent; border: none;")
        hdr.addWidget(title)
        hdr.addStretch(1)

        self.reset_btn = QPushButton("恢复默认", self)
        self.reset_btn.setObjectName("RecapPanelToggleBtn")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_defaults)
        hdr.addWidget(self.reset_btn)
        root.addLayout(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)

        defs: tuple[tuple[str, str], ...] = (
            ("show_player_name", "玩家 ID"),
            ("show_result", "胜负结论"),
            ("show_rating", "评分与 MVP/SVP"),
            ("show_skin_name", "皮肤名称"),
            ("show_combo_tag", "羁绊 / 组合标签"),
            ("show_stats", "终局属性面板"),
            ("show_combat_data", "战绩伤害数据"),
            ("show_match_meta", "场次元信息 (版本/时长)"),
            ("show_percentile_badge", "同英雄分位微徽章"),
        )
        self.checkboxes: dict[str, QCheckBox] = {}
        for idx, (field_name, label_txt) in enumerate(defs):
            cb = QCheckBox(label_txt, self)
            cb.setObjectName("RecapVisCheck")
            cb.setChecked(bool(getattr(opts, field_name, True)))
            cb.stateChanged.connect(self._emit_current)
            row_i, col_i = divmod(idx, 4)
            grid.addWidget(cb, row_i, col_i)
            self.checkboxes[field_name] = cb
        root.addLayout(grid)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)

        id_lbl = QLabel("自定义 ID", self)
        id_lbl.setFont(sans_font(11, bold=True))
        id_lbl.setStyleSheet("color: #94A3B8; background: transparent; border: none;")
        bottom_row.addWidget(id_lbl)

        self.player_id_edit = QLineEdit(self)
        self.player_id_edit.setObjectName("RecapIdEdit")
        self.player_id_edit.setPlaceholderText("留空则自动使用本局游戏内 ID")
        self.player_id_edit.setText(opts.player_name_override)
        self.player_id_edit.setMaximumWidth(230)
        self.player_id_edit.textChanged.connect(self._emit_current)
        bottom_row.addWidget(self.player_id_edit)

        scale_lbl = QLabel("输出倍率", self)
        scale_lbl.setFont(sans_font(11, bold=True))
        scale_lbl.setStyleSheet("color: #94A3B8; background: transparent; border: none;")
        bottom_row.addWidget(scale_lbl)

        self.scale_group = QButtonGroup(self)
        self.scale_2x_radio = QRadioButton("2× 高清 (推荐)", self)
        self.scale_2x_radio.setObjectName("RecapScaleRadio")
        self.scale_3x_radio = QRadioButton("3× 超分 (4K 级)", self)
        self.scale_3x_radio.setObjectName("RecapScaleRadio")
        self.scale_group.addButton(self.scale_2x_radio, 2)
        self.scale_group.addButton(self.scale_3x_radio, 3)
        self.scale_2x_radio.setChecked(int(opts.render_scale or 2) != 3)
        self.scale_3x_radio.setChecked(int(opts.render_scale or 2) == 3)
        self.scale_group.idToggled.connect(self._on_scale_toggled)
        bottom_row.addWidget(self.scale_2x_radio)
        bottom_row.addWidget(self.scale_3x_radio)
        bottom_row.addStretch(1)
        root.addLayout(bottom_row)

        self._sync_id_edit_enabled(opts.show_player_name)

    def _sync_id_edit_enabled(self, show_player_name: bool) -> None:
        self.player_id_edit.setEnabled(bool(show_player_name))

    def _on_scale_toggled(self, _btn_id: int, checked: bool) -> None:
        if checked:
            self._emit_current()

    def _reset_defaults(self) -> None:
        self.set_options(RecapVisibilityOptions())
        self._emit_current()

    def _emit_current(self) -> None:
        opts = self.get_options()
        self._sync_id_edit_enabled(opts.show_player_name)
        if self._suppress_emit or self._on_changed is None:
            return
        self._on_changed(opts)

    def get_options(self) -> RecapVisibilityOptions:
        return RecapVisibilityOptions(
            show_player_name=self.checkboxes["show_player_name"].isChecked(),
            show_result=self.checkboxes["show_result"].isChecked(),
            show_rating=self.checkboxes["show_rating"].isChecked(),
            show_skin_name=self.checkboxes["show_skin_name"].isChecked(),
            show_combo_tag=self.checkboxes["show_combo_tag"].isChecked(),
            show_stats=self.checkboxes["show_stats"].isChecked(),
            show_combat_data=self.checkboxes["show_combat_data"].isChecked(),
            show_match_meta=self.checkboxes["show_match_meta"].isChecked(),
            show_percentile_badge=self.checkboxes["show_percentile_badge"].isChecked(),
            player_name_override=self.player_id_edit.text().strip(),
            render_scale=3 if self.scale_3x_radio.isChecked() else 2,
        )

    def set_options(self, options: RecapVisibilityOptions) -> None:
        self._suppress_emit = True
        try:
            for key, cb in self.checkboxes.items():
                cb.setChecked(bool(getattr(options, key, True)))
            self.player_id_edit.setText(options.player_name_override)
            is_3x = int(options.render_scale or 2) == 3
            self.scale_3x_radio.setChecked(is_3x)
            self.scale_2x_radio.setChecked(not is_3x)
            self._sync_id_edit_enabled(options.show_player_name)
        finally:
            self._suppress_emit = False


class RecapVisibilitySettingsDialog(QDialog):
    """Standalone pre-config dialog opened from LookupWindow [⚙] when no local match history exists."""

    def __init__(
        self,
        *,
        template: str = DEFAULT_RECAP_TEMPLATE,
        visibility: RecapVisibilityOptions | None = None,
        on_save: Callable[[str, RecapVisibilityOptions], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._template_id = normalize_recap_template(template)
        self._visibility = visibility if visibility is not None else RecapVisibilityOptions()
        self._on_save = on_save

        self.setWindowTitle("HexHelper · 战报卡默认显示与画质设置")
        self.setWindowIcon(load_app_icon())
        self.setModal(True)
        self.setStyleSheet(_DIALOG_QSS)
        self.setMinimumWidth(640)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = QLabel("⚙ 海克斯战报卡 · 全局默认显示设置", self)
        title.setFont(sans_font(15, bold=True, letter_spacing=0.6))
        title.setStyleSheet("color: #F0E6D2; background: transparent; border: none;")
        root.addWidget(title)

        hint = QLabel(
            "当前暂无本地海克斯大乱斗战报记录；打完一局系统会自动生成并保留最近 20 场。可先预设默认版式与显示项：",
            self,
        )
        hint.setWordWrap(True)
        hint.setFont(sans_font(11, bold=False))
        hint.setStyleSheet("color: #5EEAD4; background: transparent; border: none;")
        root.addWidget(hint)

        tpl_row = QHBoxLayout()
        tpl_row.setSpacing(8)
        tpl_lbl = QLabel("默认版式", self)
        tpl_lbl.setFont(sans_font(12, bold=True))
        tpl_lbl.setStyleSheet("color: #C8AA6E; background: transparent; border: none;")
        tpl_row.addWidget(tpl_lbl)

        self.template_combo = QComboBox(self)
        for tid in RECAP_TEMPLATE_ORDER:
            spec = RECAP_TEMPLATES[tid]
            series_tag = "高定" if tid in COLLECTOR_TEMPLATE_IDS else "经典"
            aspect = "9:16 竖屏" if spec.logical_height > spec.logical_width else "横屏"
            self.template_combo.addItem(f"[{series_tag}·{aspect}] {spec.short_label} · {spec.display_name}", tid)
            if tid == self._template_id:
                self.template_combo.setCurrentIndex(self.template_combo.count() - 1)
        tpl_row.addWidget(self.template_combo, 1)
        root.addLayout(tpl_row)

        self.editor = RecapVisibilityEditorWidget(self._visibility, parent=self)
        root.addWidget(self.editor)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        self.cancel_btn = HextechActionButton("取消", variant="gold", height=34, parent=self)
        self.cancel_btn.setMinimumWidth(92)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn = HextechActionButton("保存设置", variant="cyan", height=34, parent=self)
        self.save_btn.setMinimumWidth(120)
        self.save_btn.clicked.connect(self._handle_save)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.save_btn)
        root.addLayout(btn_row)

        self.adjustSize()

    @property
    def selected_template(self) -> str:
        tid = self.template_combo.currentData()
        return normalize_recap_template(str(tid or self._template_id))

    @property
    def selected_visibility(self) -> RecapVisibilityOptions:
        return self.editor.get_options()

    def _handle_save(self) -> None:
        self._template_id = self.selected_template
        self._visibility = self.editor.get_options()
        if self._on_save is not None:
            self._on_save(self._template_id, self._visibility)
        self.accept()


class MatchRecapDialog(QDialog):
    """Hextech post-match preview modal with grouped 10-template bar, custom editor, 20-match history & share."""

    def __init__(
        self,
        data: MatchRecapData,
        parent: QWidget | None = None,
        *,
        card_width: int | None = None,
        card_height: int | None = None,
        template: str = DEFAULT_RECAP_TEMPLATE,
        visibility: RecapVisibilityOptions | None = None,
        history_entries: Sequence[RecapHistoryEntry] | None = None,
        active_entry_id: str = "",
        open_custom_panel: bool = False,
        lifecycle_state=None,
        snoozed: bool = False,
        on_core_action=None,
        on_recap_action: Callable[[str, bool], None] | None = None,
        on_template_changed: Callable[[str], None] | None = None,
        on_visibility_changed: Callable[[RecapVisibilityOptions], None] | None = None,
        on_select_history: Callable[[str], None] | None = None,
        on_delete_history: Callable[[str], None] | None = None,
        on_clear_history: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.data = data
        self._card_width_override = card_width
        self._card_height_override = card_height
        self._template_id: str = normalize_recap_template(template)
        self._active_series: str = "collector" if self._template_id in COLLECTOR_TEMPLATE_IDS else "classic"
        # Keep pure default visibility when omitted so Dialog(data).card_image == render_match_recap_image(data)
        self._visibility: RecapVisibilityOptions = (
            visibility if visibility is not None else RecapVisibilityOptions()
        )
        self._history_entries: list[RecapHistoryEntry] = list(history_entries or ())
        self._active_entry_id: str = str(active_entry_id or "").strip()
        self._on_core_action = on_core_action
        self._on_recap_action = on_recap_action
        self._on_template_changed = on_template_changed
        self._on_visibility_changed = on_visibility_changed
        self._on_select_history = on_select_history
        self._on_delete_history = on_delete_history
        self._on_clear_history = on_clear_history
        self._close_action_emitted: bool = False
        self._recap_cta_action = ""
        self._confirm_clear_armed = False

        self._card_image: QImage = self._render_with_current_opts()

        hero_label = (data.hero_name or data.hero_id or "对局").strip()
        self.setWindowTitle(f"HexHelper · {hero_label} 高光战报卡")
        self.setWindowIcon(load_app_icon())
        self.setModal(True)
        self.setStyleSheet(_DIALOG_QSS)

        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(self._reset_copy_btn_text)

        self._save_reset_timer = QTimer(self)
        self._save_reset_timer.setSingleShot(True)
        self._save_reset_timer.timeout.connect(self._reset_save_btn_text)

        self._clear_confirm_timer = QTimer(self)
        self._clear_confirm_timer.setSingleShot(True)
        self._clear_confirm_timer.timeout.connect(self._disarm_clear_confirm)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        # Top header bar
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(10)
        title_lbl = QLabel("✦ 海克斯局末高光战报卡", self)
        title_lbl.setFont(sans_font(15, bold=True, letter_spacing=0.8))
        title_lbl.setStyleSheet("color: #F0E6D2; background: transparent; border: none;")

        hint_lbl = QLabel("一键复制图片，去微信 / QQ / NGA / 贴吧直接 Ctrl+V 粘贴", self)
        hint_lbl.setFont(sans_font(11, bold=False))
        hint_lbl.setStyleSheet("color: #0AC8B9; background: transparent; border: none;")
        hdr_row.addWidget(title_lbl)
        hdr_row.addStretch(1)
        hdr_row.addWidget(hint_lbl)
        root.addLayout(hdr_row)

        # Grouped 18-template bar (series filter + horizontal row + 9:16 portrait row)
        tpl_bar = QFrame(self)
        tpl_bar.setObjectName("RecapTemplateBar")
        tb_v = QVBoxLayout(tpl_bar)
        tb_v.setContentsMargins(10, 6, 10, 6)
        tb_v.setSpacing(5)

        row_series = QHBoxLayout()
        row_series.setSpacing(6)
        series_lbl = QLabel("风格系列", tpl_bar)
        series_lbl.setFont(sans_font(11, bold=True))
        series_lbl.setStyleSheet("color: #F0E6D2; background: transparent; border: none;")
        row_series.addWidget(series_lbl)

        self.collector_series_btn = QPushButton("✦ 高定典藏 (8)", tpl_bar)
        self.collector_series_btn.setObjectName("RecapSeriesBtn")
        self.collector_series_btn.setCheckable(True)
        self.collector_series_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collector_series_btn.clicked.connect(lambda _c=False: self._set_series("collector"))
        row_series.addWidget(self.collector_series_btn)

        self.classic_series_btn = QPushButton("◈ 经典全息 (10)", tpl_bar)
        self.classic_series_btn.setObjectName("RecapSeriesBtn")
        self.classic_series_btn.setCheckable(True)
        self.classic_series_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.classic_series_btn.clicked.connect(lambda _c=False: self._set_series("classic"))
        row_series.addWidget(self.classic_series_btn)

        row_series.addStretch(1)
        self.custom_toggle_btn = QPushButton("⚙ 自定义显示", tpl_bar)
        self.custom_toggle_btn.setObjectName("RecapPanelToggleBtn")
        self.custom_toggle_btn.setCheckable(True)
        self.custom_toggle_btn.setChecked(bool(open_custom_panel))
        self.custom_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.custom_toggle_btn.clicked.connect(self._toggle_custom_panel)
        row_series.addWidget(self.custom_toggle_btn)

        self.history_toggle_btn = QPushButton(self._history_toggle_label(), tpl_bar)
        self.history_toggle_btn.setObjectName("RecapPanelToggleBtn")
        self.history_toggle_btn.setCheckable(True)
        self.history_toggle_btn.setChecked(False)
        self.history_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.history_toggle_btn.clicked.connect(self._toggle_history_panel)
        row_series.addWidget(self.history_toggle_btn)

        row_land = QHBoxLayout()
        row_land.setSpacing(6)
        land_lbl = QLabel("横屏战报", tpl_bar)
        land_lbl.setFont(sans_font(11, bold=True))
        land_lbl.setStyleSheet("color: #C8AA6E; background: transparent; border: none;")
        row_land.addWidget(land_lbl)

        row_port = QHBoxLayout()
        row_port.setSpacing(6)
        port_lbl = QLabel("9:16 竖屏", tpl_bar)
        port_lbl.setFont(sans_font(11, bold=True))
        port_lbl.setStyleSheet("color: #5EEAD4; background: transparent; border: none;")
        row_port.addWidget(port_lbl)

        self.template_buttons: dict[str, QPushButton] = {}
        for tpl_id in RECAP_TEMPLATE_ORDER:
            spec = RECAP_TEMPLATES[tpl_id]
            btn = QPushButton(spec.short_label, tpl_bar)
            btn.setObjectName("RecapTemplateChip")
            btn.setCheckable(True)
            btn.setChecked(tpl_id == self._template_id)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"{spec.display_name}（{spec.logical_width}×{spec.logical_height}）\n{spec.subtitle}")
            btn.clicked.connect(lambda _checked=False, tid=tpl_id: self.set_template(tid, emit_change=True))
            if spec.logical_height > spec.logical_width:
                row_port.addWidget(btn)
            else:
                row_land.addWidget(btn)
            self.template_buttons[tpl_id] = btn

        row_land.addStretch(1)
        row_port.addStretch(1)
        self.template_size_label = QLabel("", tpl_bar)
        self.template_size_label.setFont(mono_font(10, bold=False, letter_spacing=0.6))
        self.template_size_label.setStyleSheet("color: #94A3B8; background: transparent; border: none;")
        row_port.addWidget(self.template_size_label)

        tb_v.addLayout(row_series)
        tb_v.addLayout(row_land)
        tb_v.addLayout(row_port)
        self._sync_series_buttons()
        root.addWidget(tpl_bar)

        # Collapsible Custom Visibility Panel
        self.custom_panel = RecapVisibilityEditorWidget(
            self._visibility,
            on_changed=self._on_editor_visibility_changed,
            parent=self,
        )
        self.custom_panel.setVisible(bool(open_custom_panel))
        root.addWidget(self.custom_panel)

        # Collapsible 20-Match History Panel
        self.history_panel = QFrame(self)
        self.history_panel.setObjectName("RecapHistoryPanel")
        hp_lay = QVBoxLayout(self.history_panel)
        hp_lay.setContentsMargins(10, 8, 10, 8)
        hp_lay.setSpacing(6)

        hp_hdr = QHBoxLayout()
        hp_hdr.setSpacing(8)
        hp_title = QLabel("近 20 场海克斯大乱斗本地战绩（点击立即重绘）", self.history_panel)
        hp_title.setFont(sans_font(12, bold=True))
        hp_title.setStyleSheet("color: #5EEAD4; background: transparent; border: none;")
        hp_hdr.addWidget(hp_title)

        self.history_count_lbl = QLabel("", self.history_panel)
        self.history_count_lbl.setFont(mono_font(10, bold=True))
        self.history_count_lbl.setStyleSheet("color: #94A3B8; background: transparent; border: none;")
        hp_hdr.addWidget(self.history_count_lbl)
        hp_hdr.addStretch(1)

        self.cancel_clear_btn = QPushButton("取消", self.history_panel)
        self.cancel_clear_btn.setObjectName("RecapPanelToggleBtn")
        self.cancel_clear_btn.setVisible(False)
        self.cancel_clear_btn.clicked.connect(self._disarm_clear_confirm)
        hp_hdr.addWidget(self.cancel_clear_btn)

        self.clear_history_btn = QPushButton("清空全部", self.history_panel)
        self.clear_history_btn.setObjectName("RecapHistoryDelBtn")
        self.clear_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_history_btn.clicked.connect(self._handle_clear_click)
        hp_hdr.addWidget(self.clear_history_btn)
        hp_lay.addLayout(hp_hdr)

        self.history_scroll = QScrollArea(self.history_panel)
        self.history_scroll.setObjectName("RecapHistoryScroll")
        self.history_scroll.setWidgetResizable(True)
        self.history_scroll.setMinimumHeight(132)
        self.history_scroll.setMaximumHeight(196)
        self.history_scroll.viewport().setStyleSheet("background-color: #040E1A;")
        self._history_list_host = QWidget(self.history_scroll)
        self._history_list_host.setObjectName("RecapHistoryHost")
        self._history_list_lay = QVBoxLayout(self._history_list_host)
        self._history_list_lay.setContentsMargins(6, 6, 6, 6)
        self._history_list_lay.setSpacing(5)
        self.history_scroll.setWidget(self._history_list_host)
        hp_lay.addWidget(self.history_scroll)

        self.history_panel.setVisible(False)
        root.addWidget(self.history_panel)
        self._rebuild_history_rows()

        # Preview card container
        preview_frame = QFrame(self)
        preview_frame.setObjectName("RecapPreviewFrame")
        pf_lay = QVBoxLayout(preview_frame)
        pf_lay.setContentsMargins(6, 6, 6, 6)

        self.preview_label = QLabel(preview_frame)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setStyleSheet("background: transparent; border: none;")
        pf_lay.addWidget(self.preview_label)
        root.addWidget(preview_frame)

        # Optional post-match outer nudge strip (outside exported PNG image)
        self.core_nudge_bar: QFrame | None = None
        if lifecycle_state is not None and not snoozed and not PAYMENT_AND_REG_SUSPENDED:
            from hex_helper.ui.hex_seal_overlay import CoreEnergyState

            nudge_txt = ""
            nudge_btn_txt = ""
            nudge_action = ""
            if lifecycle_state == CoreEnergyState.GUEST_UNCLAIMED:
                nudge_txt = "◈ 本局尚未启用 AI 战报点评 · 领取 450 免费积分，下局解锁 10 人开局定盘与专属高光复盘"
                nudge_btn_txt = "免费领 450 积分"
                nudge_action = "register"
            elif lifecycle_state == CoreEnergyState.CORRODED_TRIAL_END:
                nudge_txt = "◇ 本局 AI 高光点评处于休眠封印 · 充能后解锁下局 10 人定盘与精准散件反制（服务期内有效）"
                nudge_btn_txt = "查看差异 / 充能"
                nudge_action = "preview"
            elif lifecycle_state == CoreEnergyState.CORRODED_RETURNING:
                nudge_txt = "◇ AI 核心能量已耗尽 · 一键补能恢复下局 10 人实时推演与高光战报点评"
                nudge_btn_txt = "快速补能"
                nudge_action = "recharge"
            elif lifecycle_state == CoreEnergyState.TRIAL_LOW:
                nudge_txt = "✦ 免费体验额度即将用尽 · 小额按量分摊算力（¥5 起，服务期内有效，未消耗实付可退）"
                nudge_btn_txt = "去充能"
                nudge_action = "recharge"

            if nudge_txt:
                self._recap_cta_action = nudge_action
                bar = QFrame(self)
                bar.setStyleSheet(
                    "QFrame { background-color: rgba(8, 22, 36, 225); border: 1px solid #785A28; "
                    "border-left: 3px solid #0AC8B9; border-radius: 2px; }"
                )
                bl = QHBoxLayout(bar)
                bl.setContentsMargins(10, 6, 10, 6)
                bl.setSpacing(10)
                nl = QLabel(nudge_txt)
                nl.setWordWrap(True)
                nl.setStyleSheet("border: none; background: transparent; color: #E2D9C5; font-size: 11px; font-weight: bold;")
                nb = HextechActionButton(
                    nudge_btn_txt, variant="cyan" if nudge_action == "register" else "gold", height=26, parent=bar
                )
                nb.clicked.connect(self._trigger_core_nudge)
                bl.addWidget(nl, 1)
                bl.addWidget(nb)
                root.addWidget(bar)
                self.core_nudge_bar = bar

        # Bottom Hextech action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.copy_btn = HextechActionButton(_COPY_BTN_DEFAULT_TEXT, variant="cyan", height=38, parent=self)
        self.copy_btn.setMinimumWidth(264)
        self.copy_btn.clicked.connect(self.copy_to_clipboard)

        self.save_btn = HextechActionButton(_SAVE_BTN_DEFAULT_TEXT, variant="gold", height=38, parent=self)
        self.save_btn.setMinimumWidth(132)
        self.save_btn.clicked.connect(self.save_image_dialog)

        self.close_btn = HextechActionButton("关闭", variant="gold", height=38, parent=self)
        self.close_btn.setMinimumWidth(96)
        self.close_btn.clicked.connect(self.accept)

        btn_row.addWidget(self.copy_btn)
        btn_row.addWidget(self.save_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.close_btn)
        root.addLayout(btn_row)

        self._apply_preview_pixmap()
        self.adjustSize()

    @property
    def card_image(self) -> QImage:
        return self._card_image

    @property
    def current_template(self) -> str:
        return self._template_id

    @property
    def current_visibility(self) -> RecapVisibilityOptions:
        return self._visibility

    @property
    def visibility_editor(self) -> RecapVisibilityEditorWidget:
        return self.custom_panel

    def _history_toggle_label(self) -> str:
        n = len(self._history_entries)
        return f"📜 近 20 场 ({n})" if n > 0 else "📜 近 20 场"

    def _render_with_current_opts(self) -> QImage:
        return render_match_recap_image(
            self.data,
            width=self._card_width_override,
            height=self._card_height_override,
            template=self._template_id,
            visibility=self._visibility,
        )

    def _apply_preview_pixmap(self) -> None:
        max_disp_w = 840
        max_disp_h = 560
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            ag = screen.availableGeometry()
            if ag.width() > 0:
                max_disp_w = min(max_disp_w, max(480, ag.width() - 140))
            if ag.height() > 0:
                max_disp_h = min(max_disp_h, max(360, ag.height() - 320))

        dpr = max(1.0, float(self._card_image.devicePixelRatio() or 1.0))
        log_w = self._card_image.width() / dpr
        log_h = self._card_image.height() / dpr
        scale = min(1.0, max_disp_w / max(1.0, log_w), max_disp_h / max(1.0, log_h))
        disp_w = max(160, int(round(log_w * scale)))
        disp_h = max(160, int(round(log_h * scale)))
        disp_dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))

        scaled_img = self._card_image.scaled(
            max(1, int(round(disp_w * disp_dpr))),
            max(1, int(round(disp_h * disp_dpr))),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pm = QPixmap.fromImage(scaled_img)
        pm.setDevicePixelRatio(disp_dpr)
        self.preview_label.setPixmap(pm)

        spec = get_recap_template_spec(self._template_id)
        scale_tag = f"{int(round(dpr))}×"
        self.template_size_label.setText(
            f"{self._card_image.width()} × {self._card_image.height()} ({scale_tag})  ·  {spec.display_name}"
        )
        for tid, btn in self.template_buttons.items():
            prev = btn.blockSignals(True)
            btn.setChecked(tid == self._template_id)
            btn.blockSignals(prev)

    def _rerender_card(self) -> None:
        self._card_image = self._render_with_current_opts()
        self._apply_preview_pixmap()
        self.adjustSize()

    def _toggle_custom_panel(self, checked: bool) -> None:
        self.custom_panel.setVisible(bool(checked))
        if checked and self.history_panel.isVisible():
            self.history_panel.setVisible(False)
            self.history_toggle_btn.setChecked(False)
            self._disarm_clear_confirm()
        self.adjustSize()

    def _toggle_history_panel(self, checked: bool) -> None:
        self.history_panel.setVisible(bool(checked))
        if checked and self.custom_panel.isVisible():
            self.custom_panel.setVisible(False)
            self.custom_toggle_btn.setChecked(False)
        if not checked:
            self._disarm_clear_confirm()
        self.adjustSize()

    def _on_editor_visibility_changed(self, opts: RecapVisibilityOptions) -> None:
        self._visibility = opts
        self._rerender_card()
        if self._on_visibility_changed is not None:
            self._on_visibility_changed(opts)

    def _rebuild_history_rows(self) -> None:
        while self._history_list_lay.count():
            item = self._history_list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        self.history_toggle_btn.setText(self._history_toggle_label())
        self.history_count_lbl.setText(f"{len(self._history_entries)} / 20")
        self.clear_history_btn.setEnabled(bool(self._history_entries))
        if hasattr(self, "history_scroll"):
            target_h = 64 if not self._history_entries else min(196, max(72, len(self._history_entries) * 58 + 16))
            self.history_scroll.setMinimumHeight(target_h)

        if not self._history_entries:
            empty_lbl = QLabel("暂无已保存的本地海克斯战绩（打完一局海克斯大乱斗自动归档）", self._history_list_host)
            empty_lbl.setFont(sans_font(11, bold=False))
            empty_lbl.setStyleSheet("color: #64748B; background: transparent; border: none; padding: 10px;")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._history_list_lay.addWidget(empty_lbl)
            self._history_list_lay.addStretch(1)
            return

        for entry in self._history_entries:
            rec = entry.recap
            row = QFrame(self._history_list_host)
            row.setObjectName("RecapHistoryRow")
            row.setMinimumHeight(48)
            is_active = bool(self._active_entry_id and entry.entry_id == self._active_entry_id)
            row.setProperty("active", is_active)

            rlay = QHBoxLayout(row)
            rlay.setContentsMargins(6, 4, 6, 4)
            rlay.setSpacing(8)

            ico_lbl = QLabel(row)
            ico_lbl.setFixedSize(28, 28)
            ico_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hero_img = _load_local_image(rec.hero_icon_path)
            if hero_img is not None:
                ico_scaled = hero_img.scaled(
                    56,
                    56,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                pm_ico = QPixmap.fromImage(ico_scaled)
                pm_ico.setDevicePixelRatio(2.0)
                ico_lbl.setPixmap(pm_ico)
                ico_lbl.setStyleSheet("border: 1px solid #C8AA6E; border-radius: 3px; background: #040B14;")
            else:
                ch = ((rec.hero_name or rec.hero_id or "?").strip()[:1] or "?").upper()
                ico_lbl.setText(ch)
                ico_lbl.setFont(sans_font(12, bold=True))
                ico_lbl.setStyleSheet(
                    "border: 1px solid #785A28; border-radius: 3px; background: #081828; color: #F0E6D2;"
                )
            rlay.addWidget(ico_lbl)

            res_ch = "胜" if rec.won == 1 else ("败" if rec.won == 0 else "局")
            sc, gr, badge = resolve_rating(rec)
            badge_part = f" {badge}" if badge else ""
            vis_skin = visible_skin_name(rec)
            skin_part = f" · {vis_skin}" if vis_skin else ""
            dur_part = format_duration(rec.duration_s)
            dur_seg = f" ({dur_part})" if dur_part else ""
            ts_part = _format_played_at(entry.played_at_ms)
            line1 = (
                f"{'▶ ' if is_active else ''}[{res_ch}] {rec.hero_name or rec.hero_id}"
                f"{skin_part} · {rec.kda or '--'} · {gr} {sc:.1f}{badge_part} · {ts_part}{dur_seg}"
            )
            aug_names = " / ".join(a[0] for a in rec.augments[:4] if a and a[0]) or "暂无海克斯"
            combat_segs: list[str] = []
            if int(rec.damage_dealt or 0) > 0:
                combat_segs.append(f"输出 {format_cn_metric(rec.damage_dealt)}")
            if int(rec.damage_taken or 0) > 0:
                combat_segs.append(f"承伤 {format_cn_metric(rec.damage_taken)}")
            if int(rec.gold_earned or 0) > 0:
                combat_segs.append(f"经济 {format_gold_k(rec.gold_earned)}")
            combat_txt = " · ".join(combat_segs)
            line2 = f"海克斯：{aug_names}" + (f"  |  {combat_txt}" if combat_txt else "")

            sel_btn = QPushButton(f"{line1}\n{line2}", row)
            sel_btn.setObjectName("RecapHistorySelectBtn")
            sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            sel_btn.clicked.connect(lambda _c=False, eid=entry.entry_id: self._handle_select_entry(eid))
            rlay.addWidget(sel_btn, 1)

            del_btn = QPushButton("删除", row)
            del_btn.setObjectName("RecapHistoryDelBtn")
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.clicked.connect(lambda _c=False, eid=entry.entry_id: self._handle_delete_entry(eid))
            rlay.addWidget(del_btn)

            self._history_list_lay.addWidget(row)
        self._history_list_lay.addStretch(1)

    def _handle_select_entry(self, entry_id: str) -> None:
        self._active_entry_id = entry_id
        for entry in self._history_entries:
            if entry.entry_id == entry_id:
                self.update_data(entry.recap, entry_id=entry_id)
                break
        if self._on_select_history is not None:
            self._on_select_history(entry_id)
        self._rebuild_history_rows()

    def _handle_delete_entry(self, entry_id: str) -> None:
        self._history_entries = [e for e in self._history_entries if e.entry_id != entry_id]
        self._rebuild_history_rows()
        if self._on_delete_history is not None:
            self._on_delete_history(entry_id)

    def _disarm_clear_confirm(self) -> None:
        self._confirm_clear_armed = False
        self.clear_history_btn.setText("清空全部")
        self.cancel_clear_btn.setVisible(False)

    def _handle_clear_click(self) -> None:
        if not self._history_entries:
            return
        if not self._confirm_clear_armed:
            self._confirm_clear_armed = True
            self.clear_history_btn.setText("确认清空全部？")
            self.cancel_clear_btn.setVisible(True)
            self._clear_confirm_timer.start(4000)
            return
        self.confirm_clear_history()

    def confirm_clear_history(self) -> None:
        self._clear_confirm_timer.stop()
        self._disarm_clear_confirm()
        self._history_entries = []
        self._active_entry_id = ""
        self._rebuild_history_rows()
        if self._on_clear_history is not None:
            self._on_clear_history()

    def set_history_entries(
        self,
        entries: Sequence[RecapHistoryEntry],
        *,
        active_entry_id: str | None = None,
    ) -> None:
        self._history_entries = list(entries)
        if active_entry_id is not None:
            self._active_entry_id = str(active_entry_id or "").strip()
        self._rebuild_history_rows()

    def set_visibility(self, options: RecapVisibilityOptions, *, emit_change: bool = True) -> None:
        self._visibility = options
        self.custom_panel.set_options(options)
        self._rerender_card()
        if emit_change and self._on_visibility_changed is not None:
            self._on_visibility_changed(options)

    def _sync_series_buttons(self) -> None:
        is_collector = self._active_series == "collector"
        if hasattr(self, "collector_series_btn"):
            prev_c = self.collector_series_btn.blockSignals(True)
            self.collector_series_btn.setChecked(is_collector)
            self.collector_series_btn.blockSignals(prev_c)
        if hasattr(self, "classic_series_btn"):
            prev_k = self.classic_series_btn.blockSignals(True)
            self.classic_series_btn.setChecked(not is_collector)
            self.classic_series_btn.blockSignals(prev_k)
        if hasattr(self, "template_buttons"):
            for tid, btn in self.template_buttons.items():
                btn.setVisible((tid in COLLECTOR_TEMPLATE_IDS) == is_collector)

    def _set_series(self, series: str) -> None:
        self._active_series = "collector" if series == "collector" else "classic"
        self._sync_series_buttons()
        self.adjustSize()

    def set_template(self, template_id: str, *, emit_change: bool = True) -> None:
        """Switch the active recap card template in-place and re-render the preview."""
        norm = normalize_recap_template(template_id)
        changed = norm != self._template_id
        self._template_id = norm
        self._active_series = "collector" if norm in COLLECTOR_TEMPLATE_IDS else "classic"
        self._sync_series_buttons()
        self._rerender_card()
        if emit_change and changed and self._on_template_changed is not None:
            self._on_template_changed(norm)

    def update_data(self, data: MatchRecapData, *, entry_id: str | None = None) -> None:
        """Re-render the recap card in-place preserving the currently active template & visibility."""
        self.data = data
        if entry_id is not None:
            self._active_entry_id = str(entry_id or "").strip()
        hero_label = (data.hero_name or data.hero_id or "对局").strip()
        self.setWindowTitle(f"HexHelper · {hero_label} 高光战报卡")
        self._rerender_card()

    def default_save_filename(self) -> str:
        hero_part = _safe_filename_part(self.data.hero_name or self.data.hero_id or "match")
        return f"HexHelper_{hero_part}_战报.png"

    def _trigger_core_nudge(self) -> None:
        if self._recap_cta_action and self._on_core_action is not None:
            self._on_core_action(self._recap_cta_action)

    def _reset_copy_btn_text(self) -> None:
        self.copy_btn.setText(_COPY_BTN_DEFAULT_TEXT)

    def _reset_save_btn_text(self) -> None:
        self.save_btn.setText(_SAVE_BTN_DEFAULT_TEXT)

    def _emit_recap_action(self, action: str, ok: bool) -> None:
        if self._on_recap_action is not None:
            self._on_recap_action(str(action), bool(ok))

    def _emit_close_once(self) -> None:
        if self._close_action_emitted:
            return
        self._close_action_emitted = True
        self._emit_recap_action("close", True)

    def copy_to_clipboard(self) -> QImage:
        cb = QGuiApplication.clipboard()
        ok = False
        if cb is not None and not self._card_image.isNull():
            cb.setImage(self._card_image)
            ok = True
        self.copy_btn.setText(_COPY_BTN_COPIED_TEXT)
        self._copy_reset_timer.start(2600)
        self._emit_recap_action("copy", ok)
        return self._card_image

    def save_to_path(self, path: str | Path) -> bool:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        return bool(self._card_image.save(str(target), "PNG"))

    def save_image_dialog(self) -> str:
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "保存海克斯战报图",
            self.default_save_filename(),
            "PNG 图片 (*.png)",
        )
        if not chosen:
            self._emit_recap_action("save", False)
            return ""
        if self.save_to_path(chosen):
            self.save_btn.setText(_SAVE_BTN_SAVED_TEXT)
            self._save_reset_timer.start(2200)
            self._emit_recap_action("save", True)
            return chosen
        self._emit_recap_action("save", False)
        return ""

    def accept(self) -> None:
        self._emit_close_once()
        super().accept()

    def reject(self) -> None:
        self._emit_close_once()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._emit_close_once()
        super().closeEvent(event)
