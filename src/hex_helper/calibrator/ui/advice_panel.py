"""Blue-accented Hextech advice, condition-tag, trap-item, and baseline-note panel."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFocusEvent, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from hex_helper.calibrator.item_catalog import CalibratorItemCatalog
from hex_helper.calibrator.models import (
    CONDITION_TAG_OPTIONS,
    BaselineRecord,
    CalibrationEntry,
)
from hex_helper.calibrator.ui.item_picker_dialog import (
    ItemPickerDialog,
    render_item_icon_pixmap,
)
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.ui.hextech_widgets import HextechActionButton, HextechInteractiveCard
from hex_helper.ui.theme import (
    BG_NAVY,
    BG_OBSIDIAN,
    BG_SURFACE,
    CYAN_DEEP,
    CYAN_GLOW,
    CYAN_MID,
    GOLD_BRONZE,
    GOLD_CREAM,
    GOLD_DARK,
    GOLD_METAL,
    GOLD_PRIMARY,
    TEXT_FAINT,
    TEXT_MUTED,
    body_font,
    display_font,
)

_STATUS_BADGE_MAP: dict[str, tuple[str, str, str, str]] = {
    "unseen": ("未看", "#141B26", TEXT_MUTED, GOLD_DARK),
    "confirmed": ("认同原推荐", "#072D38", "#7CF8EE", CYAN_GLOW),
    "tweaked": ("已微调", "#28200D", "#FDE68A", GOLD_METAL),
    "rewritten": ("整套重写", "#2B1116", "#FCA5A5", "#DC2626"),
}


class _FlowLayout(QLayout):
    """Responsive wrapping flow layout for condition capsules and trap-item chips."""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_space = spacing
        self._v_space = spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_space
            if next_x - self._h_space > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + self._v_space
                next_x = x + hint.width() + self._h_space
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + margins.bottom()


class _AdviceTextEdit(QPlainTextEdit):
    """QPlainTextEdit that notifies parent immediately on focus loss to prevent lost text."""

    focus_lost = Signal()

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.focus_lost.emit()


class AdvicePanel(HextechInteractiveCard):
    """Blue-accented Hextech advice editor with status controls, condition pills, trap chips & debounced text."""

    confirm_as_is_clicked = Signal()
    reset_default_clicked = Signal()
    condition_tags_changed = Signal(list)
    advice_text_changed = Signal(str)
    trap_items_changed = Signal(list)
    search_performed = Signal(str, int)

    def __init__(self, catalog: CalibratorItemCatalog, parent: QWidget | None = None) -> None:
        super().__init__(accent_color=CYAN_GLOW, parent=parent)
        self.setObjectName("AdvicePanel")
        self._catalog = catalog
        self._loading = False
        self._tag_buttons: dict[str, QPushButton] = {}
        self._trap_items: list[str] = []
        self._trap_chip_widgets: list[QWidget] = []
        self._last_emitted_text: str = ""
        self._pending_dirty: bool = False

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(350)
        self._debounce_timer.timeout.connect(self.flush_pending_text)

        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._build_ui()
        self._apply_styles()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.42)
        w, h = float(self.width()), float(self.height())
        t = self._hover_t

        p.fillRect(QRectF(2.0, h - 2.0, w - 2.0, 2.0), QColor(0, 0, 0, 130))
        p.fillRect(QRectF(w - 2.0, 2.0, 2.0, h - 2.0), QColor(0, 0, 0, 95))

        card_w, card_h = max(4.0, w - 2.0), max(4.0, h - 2.0)
        bg = QLinearGradient(0.0, 0.0, 0.0, card_h)
        bg.setColorAt(0.0, QColor(int(6 + 6 * t), int(24 + 10 * t), int(42 + 12 * t), 236))
        bg.setColorAt(1.0, QColor(int(3 + 3 * t), int(12 + 6 * t), int(24 + 8 * t), 244))
        p.fillRect(QRectF(0.0, 0.0, card_w, card_h), QBrush(bg))

        p.setPen(QPen(QColor(124, 248, 238, int(26 + 38 * t)), 1.0))
        p.drawLine(QPointF(3.0, 1.0), QPointF(card_w - 2.0, 1.0))

        border_c = QColor(
            int(3 + (10 - 3) * t),
            int(151 + (200 - 151) * t),
            int(171 + (185 - 171) * t),
            int(165 + 80 * t),
        )
        p.setPen(QPen(border_c, 1.0))
        p.drawRect(QRectF(0.5, 0.5, card_w - 1.0, card_h - 1.0))

        p.fillRect(QRectF(0.0, 0.0, 3.0, card_h), QColor(CYAN_GLOW))
        if t > 0.05:
            glow = QLinearGradient(3.0, 0.0, 48.0, 0.0)
            glow.setColorAt(0.0, QColor(10, 200, 185, int(44 * t)))
            glow.setColorAt(1.0, QColor(10, 200, 185, 0))
            p.fillRect(QRectF(3.0, 1.0, 46.0, card_h - 2.0), QBrush(glow))
        p.end()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # 1. Top action bar: 认同原推荐 + 状态徽章 + 还原默认推荐
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(8)

        section_lbl = QLabel("思路与条件建议区", self)
        section_lbl.setFont(display_font(11, bold=True, letter_spacing=0.6))
        section_lbl.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")

        self._status_badge = QLabel("未看", self)
        self._status_badge.setObjectName("AdviceStatusBadge")
        self._status_badge.setFont(body_font(9, bold=True))
        self._apply_status_badge("unseen")

        self._confirm_btn = HextechActionButton("认同原推荐", variant="cyan", height=30, parent=self)
        self._confirm_btn.setMinimumWidth(104)
        self._confirm_btn.clicked.connect(self._on_confirm_clicked)

        self._reset_btn = HextechActionButton("还原默认推荐", variant="gold", height=30, parent=self)
        self._reset_btn.setMinimumWidth(112)
        self._reset_btn.clicked.connect(self._on_reset_clicked)

        top_bar.addWidget(section_lbl)
        top_bar.addWidget(self._status_badge)
        top_bar.addStretch(1)
        top_bar.addWidget(self._confirm_btn)
        top_bar.addWidget(self._reset_btn)
        root.addLayout(top_bar)

        # 2. Condition capsule row (CONDITION_TAG_OPTIONS)
        cond_lbl = QLabel("适用对局条件（可多选，免打字快速标注）", self)
        cond_lbl.setFont(body_font(9, bold=True))
        cond_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        root.addWidget(cond_lbl)

        self._cond_host = QWidget(self)
        sp_cond = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sp_cond.setHeightForWidth(True)
        self._cond_host.setSizePolicy(sp_cond)
        self._cond_host.setMinimumWidth(0)
        self._cond_host.setStyleSheet("background: transparent;")
        self._cond_flow = _FlowLayout(self._cond_host, margin=0, spacing=5)
        for tag_key, tag_label in CONDITION_TAG_OPTIONS:
            btn = QPushButton(tag_label, self._cond_host)
            btn.setObjectName("ConditionCapsuleBtn")
            btn.setFont(body_font(9, bold=True))
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(24)
            btn.toggled.connect(self._on_condition_toggled)
            self._tag_buttons[tag_key] = btn
            self._cond_flow.addWidget(btn)
        root.addWidget(self._cond_host)

        # 3. Trap / avoid items row
        trap_header = QHBoxLayout()
        trap_header.setContentsMargins(0, 0, 0, 0)
        trap_header.setSpacing(6)
        trap_lbl = QLabel("陷阱 / 别出装备", self)
        trap_lbl.setFont(body_font(9, bold=True))
        trap_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        trap_hint = QLabel("标记容易坑害队友或拖节奏的误区装备", self)
        trap_hint.setFont(body_font(8))
        trap_hint.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent;")
        trap_header.addWidget(trap_lbl)
        trap_header.addWidget(trap_hint)
        trap_header.addStretch(1)
        root.addLayout(trap_header)

        self._trap_host = QWidget(self)
        sp_trap = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sp_trap.setHeightForWidth(True)
        self._trap_host.setSizePolicy(sp_trap)
        self._trap_host.setMinimumWidth(0)
        self._trap_host.setStyleSheet("background: transparent;")
        self._trap_flow = _FlowLayout(self._trap_host, margin=0, spacing=6)

        self._add_trap_btn = QPushButton("+ 添加陷阱装", self._trap_host)
        self._add_trap_btn.setObjectName("AddTrapItemBtn")
        self._add_trap_btn.setFont(body_font(9, bold=True))
        self._add_trap_btn.setFixedHeight(26)
        self._add_trap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_trap_btn.clicked.connect(self._on_add_trap_clicked)
        self._trap_flow.addWidget(self._add_trap_btn)
        root.addWidget(self._trap_host)

        # 4. Muted read-only baseline reference strip
        ref_box = QFrame(self)
        ref_box.setObjectName("BaselineRefStrip")
        ref_box.setMinimumWidth(0)
        ref_layout = QVBoxLayout(ref_box)
        ref_layout.setContentsMargins(8, 6, 8, 6)
        ref_layout.setSpacing(2)

        ref_title = QLabel("原出装要点 / 打法思路（只读参考）", ref_box)
        ref_title.setFont(body_font(8, bold=True))
        ref_title.setStyleSheet(f"color: {CYAN_GLOW}; background: transparent;")

        self._ref_note_lbl = QLabel("暂无原推荐出装要点", ref_box)
        self._ref_note_lbl.setFont(body_font(9))
        self._ref_note_lbl.setWordWrap(True)
        self._ref_note_lbl.setMinimumWidth(0)
        self._ref_note_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._ref_note_lbl.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent;")

        ref_layout.addWidget(ref_title)
        ref_layout.addWidget(self._ref_note_lbl)
        root.addWidget(ref_box)

        # 5. Free-form advice QPlainTextEdit (350ms debounce + focusOut flush)
        advice_lbl = QLabel("补充建议 / 替换前提说明", self)
        advice_lbl.setFont(body_font(9, bold=True))
        advice_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        root.addWidget(advice_lbl)

        self._advice_edit = _AdviceTextEdit(self)
        self._advice_edit.setObjectName("AdviceFreeTextEdit")
        self._advice_edit.setPlaceholderText(
            "可填写个人高分出装理解、替换前提、对局节奏或避坑理由（自动保存）..."
        )
        self._advice_edit.setMinimumHeight(78)
        self._advice_edit.setMinimumWidth(0)
        self._advice_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._advice_edit.textChanged.connect(self._on_text_changed)
        self._advice_edit.focus_lost.connect(self.flush_pending_text)
        root.addWidget(self._advice_edit, 1)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            f"""
            QFrame#AdvicePanel QPushButton#ConditionCapsuleBtn {{
                background-color: #071928;
                border: 1px solid {CYAN_DEEP};
                border-radius: 2px;
                padding: 2px 9px;
                color: {TEXT_MUTED};
                font-size: 11px;
                font-weight: 600;
            }}
            QFrame#AdvicePanel QPushButton#ConditionCapsuleBtn:hover {{
                border: 1px solid {CYAN_GLOW};
                color: {GOLD_CREAM};
                background-color: #0B2538;
            }}
            QFrame#AdvicePanel QPushButton#ConditionCapsuleBtn:checked {{
                background-color: #0C3A4A;
                border: 1px solid {CYAN_GLOW};
                color: #7CF8EE;
            }}
            QFrame#AdvicePanel QPushButton#AddTrapItemBtn {{
                background-color: #16141C;
                border: 1px dashed {GOLD_BRONZE};
                border-radius: 2px;
                padding: 2px 10px;
                color: {GOLD_PRIMARY};
                font-size: 11px;
                font-weight: bold;
            }}
            QFrame#AdvicePanel QPushButton#AddTrapItemBtn:hover {{
                background-color: #211D28;
                border: 1px solid {GOLD_PRIMARY};
                color: {GOLD_CREAM};
            }}
            QFrame#AdvicePanel QFrame#BaselineRefStrip {{
                background-color: rgba(4, 17, 30, 196);
                border: 1px solid rgba(3, 151, 171, 120);
                border-left: 2px solid {CYAN_MID};
                border-radius: 2px;
            }}
            QFrame#AdvicePanel QPlainTextEdit#AdviceFreeTextEdit {{
                background-color: {BG_OBSIDIAN};
                border: 1px solid {CYAN_DEEP};
                border-radius: 2px;
                padding: 6px 8px;
                color: {GOLD_CREAM};
                font-size: 12px;
                selection-background-color: {CYAN_DEEP};
            }}
            QFrame#AdvicePanel QPlainTextEdit#AdviceFreeTextEdit:focus {{
                border: 1px solid {CYAN_GLOW};
            }}
            """
        )

    def _apply_status_badge(self, status: str) -> None:
        label, bg, fg, border = _STATUS_BADGE_MAP.get(status, _STATUS_BADGE_MAP["unseen"])
        self._status_badge.setText(label)
        self._status_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            "border-radius: 2px; padding: 2px 8px; font-weight: bold;"
        )

    def _rebuild_trap_chips(self) -> None:
        for w in self._trap_chip_widgets:
            self._trap_flow.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._trap_chip_widgets.clear()

        # Remove add button temporarily so newly added chips sit before "+ 添加陷阱装"
        self._trap_flow.removeWidget(self._add_trap_btn)

        for iid in self._trap_items:
            chip = self._build_trap_chip(iid)
            self._trap_flow.addWidget(chip)
            self._trap_chip_widgets.append(chip)

        self._trap_flow.addWidget(self._add_trap_btn)
        self._trap_flow.invalidate()
        self._trap_host.updateGeometry()

    def _build_trap_chip(self, item_id: str) -> QFrame:
        chip = QFrame(self._trap_host)
        chip.setObjectName("TrapItemChip")
        chip.setFixedHeight(26)
        chip.setStyleSheet(
            "QFrame#TrapItemChip { background-color: #1D1218; border: 1px solid #991B1B; "
            "border-radius: 2px; }"
        )
        hl = QHBoxLayout(chip)
        hl.setContentsMargins(4, 2, 4, 2)
        hl.setSpacing(5)

        name = self._catalog.display_name(item_id)
        pm = render_item_icon_pixmap(self._catalog.get(item_id), name, 18)
        icon_lbl = QLabel(chip)
        icon_lbl.setFixedSize(18, 18)
        icon_lbl.setPixmap(pm)
        icon_lbl.setStyleSheet("background: transparent;")

        name_lbl = QLabel(name, chip)
        name_lbl.setFont(body_font(9, bold=True))
        name_lbl.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")

        rm_btn = QPushButton("×", chip)
        rm_btn.setFixedSize(16, 16)
        rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rm_btn.setToolTip(f"移出陷阱/别出装备：{name}")
        rm_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #FCA5A5; "
            "font-weight: bold; padding: 0px; }"
            "QPushButton:hover { color: #FFFFFF; }"
        )
        rm_btn.clicked.connect(lambda _checked=False, tid=item_id: self._remove_trap_item(tid))

        hl.addWidget(icon_lbl)
        hl.addWidget(name_lbl)
        hl.addWidget(rm_btn)
        return chip

    def _remove_trap_item(self, item_id: str) -> None:
        if item_id not in self._trap_items:
            return
        self._trap_items = [x for x in self._trap_items if x != item_id]
        self._rebuild_trap_chips()
        self.trap_items_changed.emit(list(self._trap_items))

    def open_item_picker(self, *, title: str, exclude_ids: set[str] | None = None) -> str:
        dlg = ItemPickerDialog(
            self._catalog,
            self,
            title=title,
            exclude_ids=exclude_ids,
            on_search=self._on_picker_search,
        )
        if dlg.exec() == int(QDialog.DialogCode.Accepted):
            return dlg.selected_item_id()
        return ""

    def _on_picker_search(self, query: str, result_count: int) -> None:
        self.search_performed.emit(query, result_count)

    def _on_add_trap_clicked(self) -> None:
        picked = self.open_item_picker(
            title="添加陷阱 / 别出装备",
            exclude_ids=set(self._trap_items),
        )
        nid = normalize_item_id(picked)
        if nid and nid not in self._trap_items:
            self._trap_items.append(nid)
            self._rebuild_trap_chips()
            self.trap_items_changed.emit(list(self._trap_items))

    def _on_condition_toggled(self, _checked: bool) -> None:
        if self._loading:
            return
        selected = [
            key
            for key, _label in CONDITION_TAG_OPTIONS
            if self._tag_buttons[key].isChecked()
        ]
        self.condition_tags_changed.emit(selected)

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        self._pending_dirty = True
        self._debounce_timer.start()

    def _on_confirm_clicked(self) -> None:
        self.flush_pending_text()
        self.confirm_as_is_clicked.emit()

    def _on_reset_clicked(self) -> None:
        self._debounce_timer.stop()
        self._pending_dirty = False
        self.reset_default_clicked.emit()

    def flush_pending_text(self) -> None:
        """Immediately flush any buffered advice text edits if modified."""
        if self._debounce_timer.isActive():
            self._debounce_timer.stop()
        current = self._advice_edit.toPlainText()
        if self._pending_dirty or current != self._last_emitted_text:
            self._pending_dirty = False
            if current != self._last_emitted_text:
                self._last_emitted_text = current
                self.advice_text_changed.emit(current)

    def load_entry(self, baseline: BaselineRecord, entry: CalibrationEntry) -> None:
        """Populate advice panel state from a BaselineRecord and CalibrationEntry."""
        self._loading = True
        try:
            self._debounce_timer.stop()
            self._pending_dirty = False

            self._apply_status_badge(entry.status)
            has_build_changes = entry.compute_diff().changed
            self._confirm_btn.setEnabled(not has_build_changes)
            self._confirm_btn.setToolTip(
                "已修改出装槽位；若需标记「认同原推荐」请先点击「还原默认推荐」"
                if has_build_changes
                else "确认当前默认推荐无需修改并记入进度"
            )

            active_tags = set(entry.condition_tags)
            for key, btn in self._tag_buttons.items():
                btn.setChecked(key in active_tags)

            new_traps = list(entry.trap_items)
            if new_traps != self._trap_items or not self._trap_chip_widgets and new_traps:
                self._trap_items = new_traps
                self._rebuild_trap_chips()
            elif not new_traps and self._trap_items:
                self._trap_items = []
                self._rebuild_trap_chips()

            note_parts: list[str] = []
            if baseline.default_playstyle_tip:
                note_parts.append(f"打法思路：{baseline.default_playstyle_tip}")
            if baseline.default_avoid_note:
                note_parts.append(f"出装要点：{baseline.default_avoid_note}")
            self._ref_note_lbl.setText(
                "\n".join(note_parts) if note_parts else "暂无原推荐出装要点 / 打法思路"
            )

            self._last_emitted_text = entry.advice_text
            if self._advice_edit.toPlainText() != entry.advice_text:
                self._advice_edit.setPlainText(entry.advice_text)
        finally:
            self._loading = False
