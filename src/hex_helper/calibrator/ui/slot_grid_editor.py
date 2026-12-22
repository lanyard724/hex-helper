"""Red-accented 2x3 Hextech 6-slot ordered parallel item grid editor."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from hex_helper.calibrator.item_catalog import CalibratorItemCatalog
from hex_helper.calibrator.models import (
    MAX_ITEMS_PER_SLOT,
    MAX_SLOTS,
    BuildSlot,
    SlotItemEntry,
    normalize_slots,
)
from hex_helper.calibrator.ui.item_picker_dialog import (
    ItemPickerDialog,
    render_item_icon_pixmap,
)
from hex_helper.ui.hextech_widgets import HextechInteractiveCard
from hex_helper.ui.theme import (
    BG_NAVY,
    BG_OBSIDIAN,
    BG_SURFACE,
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

_CRIMSON_DARK = "#5C191B"
_CRIMSON_BORDER = "#8C2629"
_CRIMSON_BRIGHT = "#C93B3B"
_CRIMSON_BAR = "#B91C1C"


class _CrimsonSlotCard(HextechInteractiveCard):
    """Deep-sea black-gold card with subtle dark crimson accent for build slots."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(accent_color=_CRIMSON_BAR, parent=parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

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
        bg.setColorAt(0.0, QColor(int(18 + 10 * t), int(14 + 8 * t), int(24 + 10 * t), 236))
        bg.setColorAt(1.0, QColor(int(6 + 5 * t), int(10 + 7 * t), int(18 + 9 * t), 242))
        p.fillRect(QRectF(0.0, 0.0, card_w, card_h), QBrush(bg))

        # Subtle antique-gold top bevel hairline
        p.setPen(QPen(QColor(200, 170, 110, int(28 + 44 * t)), 1.0))
        p.drawLine(QPointF(3.0, 1.0), QPointF(card_w - 2.0, 1.0))

        # Dark crimson-bronze rim brightening smoothly on hover
        border_c = QColor(
            int(128 + (201 - 128) * t),
            int(34 + (64 - 34) * t),
            int(38 + (64 - 38) * t),
            int(155 + 90 * t),
        )
        p.setPen(QPen(border_c, 1.0))
        p.drawRect(QRectF(0.5, 0.5, card_w - 1.0, card_h - 1.0))

        # Left crimson accent bar + gentle inner aura on hover
        p.fillRect(QRectF(0.0, 0.0, 3.0, card_h), QColor(_CRIMSON_BRIGHT if t > 0.45 else _CRIMSON_BAR))
        if t > 0.05:
            glow = QLinearGradient(3.0, 0.0, 44.0, 0.0)
            glow.setColorAt(0.0, QColor(185, 28, 28, int(44 * t)))
            glow.setColorAt(1.0, QColor(185, 28, 28, 0))
            p.fillRect(QRectF(3.0, 1.0, 42.0, card_h - 2.0), QBrush(glow))
        p.end()


class _ElidedItemButton(QAbstractButton):
    """Clickable 24x24 icon + elided item name trigger that never blows out column widths."""

    def __init__(
        self,
        pixmap: QPixmap,
        name: str,
        *,
        is_force: bool = False,
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pixmap = pixmap
        self._name = name
        self._is_force = is_force
        self._hovered = False
        self.setText(name)
        self.setToolTip(tooltip or name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(0)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(96, 26)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, 26)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        w, h = float(self.width()), float(self.height())
        if self._hovered:
            p.setBrush(QColor(200, 170, 110, 22))
            p.setPen(QPen(QColor(200, 170, 110, 85), 1.0))
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 2.0, 2.0)

        icon_y = int(round((h - 24.0) * 0.5))
        if not self._pixmap.isNull():
            p.drawPixmap(2, icon_y, self._pixmap)

        text_left = 30.0
        text_w = max(8, int(w - text_left - 2.0))
        font = display_font(9, bold=True, letter_spacing=0.2) if self._is_force else body_font(9, bold=True)
        p.setFont(font)
        fm = QFontMetrics(font)
        elided = fm.elidedText(self._name, Qt.TextElideMode.ElideRight, text_w)
        p.setPen(QColor(GOLD_CREAM if (self._is_force or self._hovered) else "#E2DAC6"))
        p.drawText(
            QRectF(text_left, 0.0, float(text_w), h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided,
        )
        p.end()


class _SlotCardWidget(_CrimsonSlotCard):
    """Single build slot card holding 0..4 vertical ordered item rows and inline actions."""

    def __init__(self, slot_index: int, editor: SlotGridEditor, parent: QWidget | None = None) -> None:
        super().__init__(parent=parent)
        self.slot_index = slot_index
        self._editor = editor
        self._items_container_widgets: list[QWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(9, 7, 8, 7)
        root.setSpacing(5)

        # Header: slot index label, item count badge, and <- / -> neighbor swap buttons
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)

        self._title_lbl = QLabel(f"槽位 {slot_index + 1}", self)
        self._title_lbl.setFont(display_font(10, bold=True, letter_spacing=0.5))
        self._title_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        self._title_lbl.setMinimumWidth(0)

        self._count_lbl = QLabel(f"0/{MAX_ITEMS_PER_SLOT}", self)
        self._count_lbl.setFont(body_font(8, bold=True))
        self._count_lbl.setStyleSheet(
            f"color: {TEXT_MUTED}; background: rgba(1, 10, 19, 170); "
            f"border: 1px solid {_CRIMSON_DARK}; border-radius: 2px; padding: 0px 4px;"
        )

        self._swap_left_btn = QPushButton("←", self)
        self._swap_left_btn.setObjectName("SlotHeaderActionBtn")
        self._swap_left_btn.setFixedSize(22, 20)
        self._swap_left_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._swap_left_btn.setToolTip(f"与槽位 {slot_index} 交换顺位" if slot_index > 0 else "已是最前槽位")
        self._swap_left_btn.setEnabled(slot_index > 0)
        self._swap_left_btn.clicked.connect(
            lambda: self._editor.slot_swap_requested.emit(self.slot_index, self.slot_index - 1)
        )

        self._swap_right_btn = QPushButton("→", self)
        self._swap_right_btn.setObjectName("SlotHeaderActionBtn")
        self._swap_right_btn.setFixedSize(22, 20)
        self._swap_right_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._swap_right_btn.setToolTip(
            f"与槽位 {slot_index + 2} 交换顺位" if slot_index < MAX_SLOTS - 1 else "已是最后槽位"
        )
        self._swap_right_btn.setEnabled(slot_index < MAX_SLOTS - 1)
        self._swap_right_btn.clicked.connect(
            lambda: self._editor.slot_swap_requested.emit(self.slot_index, self.slot_index + 1)
        )

        header.addWidget(self._title_lbl)
        header.addWidget(self._count_lbl)
        header.addStretch(1)
        header.addWidget(self._swap_left_btn)
        header.addWidget(self._swap_right_btn)
        root.addLayout(header)

        # Ordered parallel items area (0..4)
        self._items_layout = QVBoxLayout()
        self._items_layout.setContentsMargins(0, 0, 0, 0)
        self._items_layout.setSpacing(4)
        root.addLayout(self._items_layout)

        self._empty_lbl = QLabel("空槽位 — 点击下方添加装备", self)
        self._empty_lbl.setFont(body_font(9))
        self._empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_lbl.setMinimumWidth(0)
        self._empty_lbl.setStyleSheet(
            f"color: {TEXT_FAINT}; border: 1px dashed {_CRIMSON_DARK}; "
            "border-radius: 2px; padding: 6px 4px; background: rgba(1, 10, 19, 110);"
        )
        self._items_layout.addWidget(self._empty_lbl)

        root.addStretch(1)

        # Footer: + 添加并列 (disabled at 4 items)
        self._add_btn = QPushButton("+ 添加并列", self)
        self._add_btn.setObjectName("SlotAddParallelBtn")
        self._add_btn.setFixedHeight(24)
        self._add_btn.setMinimumWidth(0)
        self._add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_btn.clicked.connect(self._on_add_clicked)
        root.addWidget(self._add_btn)

    def set_slot(self, slot: BuildSlot, catalog: CalibratorItemCatalog) -> None:
        self._clear_rows()
        entries = list(slot.items)
        count = len(entries)
        self._count_lbl.setText(f"{count}/{MAX_ITEMS_PER_SLOT}")
        self._empty_lbl.setVisible(count == 0)

        for pos, entry in enumerate(entries):
            row_w = self._build_item_row(pos, count, entry, entries, catalog)
            self._items_layout.addWidget(row_w)
            self._items_container_widgets.append(row_w)

        can_add = count < MAX_ITEMS_PER_SLOT
        self._add_btn.setEnabled(can_add)
        self._add_btn.setToolTip(
            "向当前槽位追加并列备选装备" if can_add else f"每格最多 {MAX_ITEMS_PER_SLOT} 件并列装备"
        )

    def _clear_rows(self) -> None:
        for w in self._items_container_widgets:
            self._items_layout.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._items_container_widgets.clear()

    def _build_item_row(
        self,
        pos: int,
        total: int,
        entry: SlotItemEntry,
        all_entries: list[SlotItemEntry],
        catalog: CalibratorItemCatalog,
    ) -> QFrame:
        row = QFrame(self)
        row.setObjectName("SlotItemRow")
        row.setProperty("force", "true" if entry.is_force else "false")
        row.setMinimumWidth(0)
        row_bg = "#131722" if entry.is_force else "#08121E"
        row_border = GOLD_METAL if entry.is_force else _CRIMSON_DARK
        row.setStyleSheet(
            f"QFrame#SlotItemRow {{ background-color: {row_bg}; "
            f"border: 1px solid {row_border}; border-radius: 2px; }}"
        )

        hl = QHBoxLayout(row)
        hl.setContentsMargins(4, 2, 4, 2)
        hl.setSpacing(2)

        cat_item = catalog.get(entry.item_id)
        item_name = catalog.display_name(entry.item_id)
        pixmap = self._editor.get_item_pixmap(entry.item_id, item_name)
        gold_note = f" ({cat_item.gold}G)" if cat_item and cat_item.gold > 0 else ""
        force_note = " · 已设必出★" if entry.is_force else ""
        tooltip = f"{item_name}{gold_note}{force_note}\n点击图标或名称搜索替换装备"

        item_btn = _ElidedItemButton(
            pixmap,
            item_name,
            is_force=entry.is_force,
            tooltip=tooltip,
            parent=row,
        )
        exclude_other = {e.item_id for e in all_entries if e.item_id != entry.item_id}
        item_btn.clicked.connect(
            lambda _checked=False, p=pos, cur_id=entry.item_id, ex=exclude_other: self._on_replace_clicked(
                p, cur_id, ex
            )
        )
        hl.addWidget(item_btn, 1)

        force_btn = QPushButton("★", row)
        force_btn.setObjectName("SlotForceBtn")
        force_btn.setCheckable(True)
        force_btn.setChecked(entry.is_force)
        force_btn.setFixedSize(20, 20)
        force_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        force_btn.setToolTip("取消必出标记" if entry.is_force else "标记为必出装备 (★)")
        force_btn.clicked.connect(
            lambda _checked=False, p=pos: self._editor.force_toggle_requested.emit(self.slot_index, p)
        )

        up_btn = QPushButton("↑", row)
        up_btn.setObjectName("SlotMiniActionBtn")
        up_btn.setFixedSize(19, 20)
        up_btn.setEnabled(pos > 0)
        up_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        up_btn.setToolTip("上移格内优先级")
        up_btn.clicked.connect(
            lambda _checked=False, p=pos: self._editor.item_move_within_requested.emit(
                self.slot_index, p, p - 1
            )
        )

        down_btn = QPushButton("↓", row)
        down_btn.setObjectName("SlotMiniActionBtn")
        down_btn.setFixedSize(19, 20)
        down_btn.setEnabled(pos < total - 1)
        down_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        down_btn.setToolTip("下移格内优先级")
        down_btn.clicked.connect(
            lambda _checked=False, p=pos: self._editor.item_move_within_requested.emit(
                self.slot_index, p, p + 1
            )
        )

        rm_btn = QPushButton("×", row)
        rm_btn.setObjectName("SlotRemoveBtn")
        rm_btn.setFixedSize(19, 20)
        rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rm_btn.setToolTip("移除该装备")
        rm_btn.clicked.connect(
            lambda _checked=False, p=pos: self._editor.item_remove_requested.emit(self.slot_index, p)
        )

        hl.addWidget(force_btn)
        hl.addWidget(up_btn)
        hl.addWidget(down_btn)
        hl.addWidget(rm_btn)
        return row

    def _on_replace_clicked(self, pos: int, current_item_id: str, exclude_ids: set[str]) -> None:
        picked = self._editor.open_item_picker(
            title=f"替换槽位 {self.slot_index + 1} 顺位 #{pos + 1}",
            exclude_ids=exclude_ids,
        )
        if picked and picked != current_item_id:
            self._editor.item_replace_requested.emit(self.slot_index, pos, picked)

    def _on_add_clicked(self) -> None:
        cur_slot = self._editor.current_slot(self.slot_index)
        if len(cur_slot.items) >= MAX_ITEMS_PER_SLOT:
            return
        exclude_ids = {e.item_id for e in cur_slot.items}
        picked = self._editor.open_item_picker(
            title=f"向槽位 {self.slot_index + 1} 添加并列装备",
            exclude_ids=exclude_ids,
        )
        if picked:
            self._editor.item_add_parallel_requested.emit(self.slot_index, picked)


class SlotGridEditor(QFrame):
    """2x3 red-accented Hextech 6-slot build editor with 0..4 vertical ordered items per slot."""

    item_replace_requested = Signal(int, int, str)
    item_add_parallel_requested = Signal(int, str)
    item_remove_requested = Signal(int, int)
    item_move_within_requested = Signal(int, int, int)
    slot_swap_requested = Signal(int, int)
    force_toggle_requested = Signal(int, int)
    search_performed = Signal(str, int)

    def __init__(self, catalog: CalibratorItemCatalog, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SlotGridEditor")
        self._catalog = catalog
        self._slots: list[BuildSlot] = normalize_slots([])
        self._pixmap_cache: dict[tuple[str, str], QPixmap] = {}
        self._slot_cards: list[_SlotCardWidget] = []

        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._build_ui()
        self._apply_styles()
        self.load_slots(self._slots)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        banner = QHBoxLayout()
        banner.setContentsMargins(0, 0, 0, 0)
        banner.setSpacing(8)

        title_lbl = QLabel("六格顺位出装编辑区", self)
        title_lbl.setFont(display_font(11, bold=True, letter_spacing=0.8))
        title_lbl.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")

        sub_lbl = QLabel("点击名称替换 · ★ 必出 · ↑↓ 格内顺位 · ←→ 换槽位 · 每格至多 4 件并列", self)
        sub_lbl.setFont(body_font(9))
        sub_lbl.setMinimumWidth(0)
        sub_lbl.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent;")

        banner.addWidget(title_lbl)
        banner.addWidget(sub_lbl, 1)
        root.addLayout(banner)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        for row_idx in range(2):
            grid.setRowStretch(row_idx, 1)

        for idx in range(MAX_SLOTS):
            card = _SlotCardWidget(idx, self, parent=self)
            self._slot_cards.append(card)
            row_idx, col_idx = divmod(idx, 3)
            grid.addWidget(card, row_idx, col_idx)

        root.addLayout(grid)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            f"""
            QFrame#SlotGridEditor {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(18, 12, 18, 226),
                    stop:1 rgba(5, 11, 20, 236)
                );
                border: 1px solid {_CRIMSON_BORDER};
                border-top: 2px solid {_CRIMSON_BRIGHT};
                border-radius: 2px;
            }}
            QFrame#SlotGridEditor QPushButton#SlotHeaderActionBtn {{
                background-color: {BG_NAVY};
                border: 1px solid {_CRIMSON_DARK};
                border-radius: 2px;
                padding: 0px;
                color: {GOLD_PRIMARY};
                font-size: 11px;
                font-weight: bold;
            }}
            QFrame#SlotGridEditor QPushButton#SlotHeaderActionBtn:hover:enabled {{
                border: 1px solid {GOLD_PRIMARY};
                color: {GOLD_CREAM};
                background-color: #1D1620;
            }}
            QFrame#SlotGridEditor QPushButton#SlotHeaderActionBtn:disabled {{
                color: {TEXT_FAINT};
                border-color: #2B171B;
                background-color: {BG_OBSIDIAN};
            }}
            QFrame#SlotGridEditor QPushButton#SlotForceBtn {{
                background-color: {BG_SURFACE};
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                padding: 0px;
                color: {TEXT_FAINT};
                font-size: 11px;
            }}
            QFrame#SlotGridEditor QPushButton#SlotForceBtn:hover {{
                border-color: {GOLD_PRIMARY};
                color: {GOLD_PRIMARY};
            }}
            QFrame#SlotGridEditor QPushButton#SlotForceBtn:checked {{
                background-color: #2E220D;
                border: 1px solid {GOLD_METAL};
                color: #FDE68A;
            }}
            QFrame#SlotGridEditor QPushButton#SlotMiniActionBtn {{
                background-color: {BG_SURFACE};
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                padding: 0px;
                color: {GOLD_PRIMARY};
                font-size: 10px;
                font-weight: bold;
            }}
            QFrame#SlotGridEditor QPushButton#SlotMiniActionBtn:hover:enabled {{
                border-color: {GOLD_PRIMARY};
                color: {GOLD_CREAM};
                background-color: #1A2636;
            }}
            QFrame#SlotGridEditor QPushButton#SlotMiniActionBtn:disabled {{
                color: #3E4042;
                border-color: #1E242B;
                background-color: {BG_OBSIDIAN};
            }}
            QFrame#SlotGridEditor QPushButton#SlotRemoveBtn {{
                background-color: #1E1014;
                border: 1px solid {_CRIMSON_DARK};
                border-radius: 2px;
                padding: 0px;
                color: #FCA5A5;
                font-size: 11px;
                font-weight: bold;
            }}
            QFrame#SlotGridEditor QPushButton#SlotRemoveBtn:hover {{
                background-color: #45161B;
                border-color: {_CRIMSON_BRIGHT};
                color: #FFFFFF;
            }}
            QFrame#SlotGridEditor QPushButton#SlotAddParallelBtn {{
                background-color: #111824;
                border: 1px dashed {_CRIMSON_BORDER};
                border-radius: 2px;
                padding: 2px 8px;
                color: {GOLD_PRIMARY};
                font-size: 10px;
                font-weight: bold;
            }}
            QFrame#SlotGridEditor QPushButton#SlotAddParallelBtn:hover:enabled {{
                background-color: #1C1A24;
                border: 1px solid {GOLD_PRIMARY};
                color: {GOLD_CREAM};
            }}
            QFrame#SlotGridEditor QPushButton#SlotAddParallelBtn:disabled {{
                color: {TEXT_FAINT};
                border: 1px dashed #2B171B;
                background-color: {BG_OBSIDIAN};
            }}
            """
        )

    def get_item_pixmap(self, item_id: str, fallback_label: str) -> QPixmap:
        key = (item_id, fallback_label)
        cached = self._pixmap_cache.get(key)
        if cached is not None and not cached.isNull():
            return cached
        pm = render_item_icon_pixmap(self._catalog.get(item_id), fallback_label, 24)
        self._pixmap_cache[key] = pm
        return pm

    def current_slot(self, slot_index: int) -> BuildSlot:
        return self._slots[slot_index]

    def slot_card(self, slot_index: int) -> _SlotCardWidget:
        return self._slot_cards[slot_index]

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

    def load_slots(self, slots: Sequence[BuildSlot]) -> None:
        """Load 6 ordered build slots into the 2x3 grid."""
        self._slots = normalize_slots(slots)
        for idx, card in enumerate(self._slot_cards):
            card.set_slot(self._slots[idx], self._catalog)
