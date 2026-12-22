"""Hextech item picker dialog with real-time CN/pinyin/slang search and offline icon rendering."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetrics,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from hex_helper.calibrator.item_catalog import (
    CATALOG_CATEGORY_OPTIONS,
    CATEGORY_BOOTS,
    CATEGORY_COMPLETE,
    CATEGORY_COMPONENT,
    CATEGORY_GUARDIAN,
    CalibratorItemCatalog,
    CatalogItem,
)
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.ui.hextech_widgets import HextechActionButton
from hex_helper.ui.theme import (
    BG_ELEVATED,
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

_CATEGORY_BADGE_STYLE: dict[str, tuple[str, str, str]] = {
    CATEGORY_COMPLETE: ("#241C0C", GOLD_CREAM, GOLD_METAL),
    CATEGORY_BOOTS: ("#072530", "#7CF8EE", CYAN_GLOW),
    CATEGORY_GUARDIAN: ("#1C1826", "#E9D5FF", "#8B5CF6"),
    CATEGORY_COMPONENT: ("#182028", "#CBD5E1", "#64748B"),
}


def render_item_icon_pixmap(
    item: CatalogItem | None,
    fallback_label: str,
    size: int = 24,
) -> QPixmap:
    """Render item icon from local PNG or paint a Hextech deep-sea/gold vector monogram badge."""
    sz = max(12, int(size))
    if item is not None and item.icon_path is not None:
        icon_file = Path(item.icon_path)
        if icon_file.is_file():
            src = QPixmap(str(icon_file))
            if not src.isNull():
                pm = QPixmap(sz, sz)
                pm.fill(Qt.GlobalColor.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

                clip = QPainterPath()
                clip.addRoundedRect(QRectF(0.5, 0.5, sz - 1.0, sz - 1.0), 2.0, 2.0)
                p.save()
                p.setClipPath(clip)
                scaled = src.scaled(
                    sz,
                    sz,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                sx = max(0, (scaled.width() - sz) // 2)
                sy = max(0, (scaled.height() - sz) // 2)
                p.drawPixmap(0, 0, scaled, sx, sy, sz, sz)
                p.restore()

                p.setPen(QPen(QColor(GOLD_BRONZE), 1.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(QRectF(0.5, 0.5, sz - 1.0, sz - 1.0), 2.0, 2.0)
                p.end()
                return pm

    # Deterministic Hextech obsidian/gold vector initial badge when offline icon is unavailable.
    raw_label = str(fallback_label or "").strip()
    if not raw_label and item is not None:
        raw_label = str(item.name or "").strip()
    monogram = raw_label[0].upper() if raw_label else "?"

    pm = QPixmap(sz, sz)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    rect = QRectF(0.5, 0.5, sz - 1.0, sz - 1.0)
    bg_grad = QLinearGradient(0.0, 0.0, float(sz), float(sz))
    bg_grad.setColorAt(0.0, QColor(BG_ELEVATED))
    bg_grad.setColorAt(0.55, QColor(BG_NAVY))
    bg_grad.setColorAt(1.0, QColor(BG_OBSIDIAN))
    p.setBrush(QBrush(bg_grad))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(rect, 2.5, 2.5)

    cx, cy = sz * 0.5, sz * 0.5
    aura = QRadialGradient(QPointF(cx, cy), sz * 0.48)
    aura.setColorAt(0.0, QColor(10, 200, 185, 42))
    aura.setColorAt(0.55, QColor(200, 155, 60, 24))
    aura.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(rect, QBrush(aura))

    # Subtle inner Hextech diamond filigree
    d = sz * 0.34
    diamond = QPainterPath()
    diamond.moveTo(cx, cy - d)
    diamond.lineTo(cx + d, cy)
    diamond.lineTo(cx, cy + d)
    diamond.lineTo(cx - d, cy)
    diamond.closeSubpath()
    p.setPen(QPen(QColor(200, 170, 110, 68), 0.9))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(diamond)

    # Metallic antique-gold rim
    rim_grad = QLinearGradient(0.0, 0.0, 0.0, float(sz))
    rim_grad.setColorAt(0.0, QColor(GOLD_CREAM))
    rim_grad.setColorAt(0.45, QColor(GOLD_METAL))
    rim_grad.setColorAt(1.0, QColor(GOLD_BRONZE))
    p.setPen(QPen(QBrush(rim_grad), max(1.0, sz * 0.055)))
    p.drawRoundedRect(rect, 2.5, 2.5)

    pt = max(8, int(round(sz * 0.46)))
    p.setFont(display_font(pt, bold=True, letter_spacing=0.0))
    text_rect = QRectF(0.0, -0.5, float(sz), float(sz))
    p.setPen(QColor(1, 10, 19, 220))
    p.drawText(text_rect.translated(0.0, 1.0), Qt.AlignmentFlag.AlignCenter, monogram)
    p.setPen(QColor(GOLD_CREAM))
    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, monogram)
    p.end()
    return pm


class _PickerItemDelegate(QStyledItemDelegate):
    """Paints each catalog item row with 24x24 icon, name, slang hint, gold price, and category pill."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._icon_cache: dict[str, QPixmap] = {}

    def clear_cache(self) -> None:
        self._icon_cache.clear()

    def _get_pixmap(self, item: CatalogItem) -> QPixmap:
        cached = self._icon_cache.get(item.item_id)
        if cached is not None and not cached.isNull():
            return cached
        pm = render_item_icon_pixmap(item, item.name, 24)
        self._icon_cache[item.item_id] = pm
        return pm

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        return QSize(max(240, option.rect.width()), 40)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: N802
        item: CatalogItem | None = index.data(Qt.ItemDataRole.UserRole + 1)
        if item is None:
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(2.0, 1.5, -2.0, -1.5)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if is_selected:
            bg = QColor("#122B3E")
            border = QColor(CYAN_GLOW)
        elif is_hover:
            bg = QColor("#0F2034")
            border = QColor(GOLD_PRIMARY)
        else:
            bg = QColor("#081322")
            border = QColor(70, 55, 20, 120)

        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.2 if is_selected else 1.0))
        painter.drawRoundedRect(r, 2.0, 2.0)

        if is_selected:
            painter.fillRect(QRectF(r.left(), r.top(), 3.0, r.height()), QColor(CYAN_GLOW))

        # 24x24 icon
        pm = self._get_pixmap(item)
        icon_x = int(round(r.left() + 8.0))
        icon_y = int(round(r.top() + (r.height() - 24.0) * 0.5))
        painter.drawPixmap(icon_x, icon_y, pm)

        # Right-aligned category pill
        cat_bg, cat_fg, cat_border = _CATEGORY_BADGE_STYLE.get(
            item.category,
            ("#182028", GOLD_CREAM, GOLD_BRONZE),
        )
        cat_font = body_font(9, bold=True)
        painter.setFont(cat_font)
        cat_fm = QFontMetrics(cat_font)
        cat_text = item.category_label or item.category
        cat_w = max(44.0, float(cat_fm.horizontalAdvance(cat_text) + 14))
        cat_rect = QRectF(r.right() - cat_w - 8.0, r.top() + 9.0, cat_w, r.height() - 18.0)
        painter.setBrush(QColor(cat_bg))
        painter.setPen(QPen(QColor(cat_border), 1.0))
        painter.drawRoundedRect(cat_rect, 2.0, 2.0)
        painter.setPen(QColor(cat_fg))
        painter.drawText(cat_rect, Qt.AlignmentFlag.AlignCenter, cat_text)

        # Gold price label left of category pill
        gold_font = body_font(10, bold=True)
        painter.setFont(gold_font)
        gold_text = f"{item.gold}G" if item.gold > 0 else "-"
        gold_w = 56.0
        gold_rect = QRectF(cat_rect.left() - gold_w - 6.0, r.top(), gold_w, r.height())
        painter.setPen(QColor(GOLD_PRIMARY))
        painter.drawText(gold_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, gold_text)

        # Item name + subtle slang hint
        name_left = float(icon_x + 24 + 10)
        name_right = gold_rect.left() - 8.0
        avail_w = max(40.0, name_right - name_left)

        name_font = display_font(10, bold=True, letter_spacing=0.3)
        painter.setFont(name_font)
        name_fm = QFontMetrics(name_font)
        alias_hint = f" · {' / '.join(item.aliases[:2])}" if item.aliases else ""
        name_w = name_fm.horizontalAdvance(item.name)

        if alias_hint and name_w + 36 < avail_w:
            name_rect = QRectF(name_left, r.top(), float(name_w + 2), r.height())
            painter.setPen(QColor(GOLD_CREAM))
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, item.name)

            hint_font = body_font(9, bold=False)
            painter.setFont(hint_font)
            hint_fm = QFontMetrics(hint_font)
            hint_elided = hint_fm.elidedText(alias_hint, Qt.TextElideMode.ElideRight, int(avail_w - name_w - 4))
            hint_rect = QRectF(name_left + name_w + 2.0, r.top(), avail_w - name_w - 2.0, r.height())
            painter.setPen(QColor(TEXT_MUTED))
            painter.drawText(hint_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, hint_elided)
        else:
            elided = name_fm.elidedText(item.name, Qt.TextElideMode.ElideRight, int(avail_w))
            name_rect = QRectF(name_left, r.top(), avail_w, r.height())
            painter.setPen(QColor(GOLD_CREAM))
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        painter.restore()


class ItemPickerDialog(QDialog):
    """Modal Hextech item search & category picker dialog."""

    def __init__(
        self,
        catalog: CalibratorItemCatalog,
        parent: QWidget | None = None,
        *,
        title: str = "选择装备",
        exclude_ids: set[str] | None = None,
        on_search: Callable[[str, int], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ItemPickerDialog")
        self._catalog = catalog
        self._exclude_ids: set[str] = {
            nid for raw in (exclude_ids or set()) if (nid := normalize_item_id(raw))
        }
        self._on_search = on_search
        self._current_category: str = "all"
        self._selected_id: str = ""
        self._category_buttons: dict[str, QPushButton] = {}

        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(520, 540)
        self.setMinimumSize(380, 400)
        self._build_ui(title)
        self._apply_styles()
        self._refresh_results(notify_search=False)
        self._search_edit.setFocus()

    def _build_ui(self, title: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title_lbl = QLabel(title, self)
        title_lbl.setFont(display_font(12, bold=True, letter_spacing=0.8))
        title_lbl.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")
        hint_lbl = QLabel("支持中文 / 拼音首字母 / 俗称", self)
        hint_lbl.setFont(body_font(9))
        hint_lbl.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent;")
        header.addWidget(title_lbl)
        header.addStretch(1)
        header.addWidget(hint_lbl)
        root.addLayout(header)

        self._search_edit = QLineEdit(self)
        self._search_edit.setObjectName("ItemSearchEdit")
        self._search_edit.setPlaceholderText("搜索装备名称、拼音首字母、俗称或 ID（如：帽子、绿甲、800重伤）...")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.setFixedHeight(34)
        self._search_edit.textChanged.connect(self._on_search_text_changed)
        self._search_edit.installEventFilter(self)
        root.addWidget(self._search_edit)

        cat_row = QHBoxLayout()
        cat_row.setContentsMargins(0, 0, 0, 0)
        cat_row.setSpacing(6)
        self._cat_group = QButtonGroup(self)
        self._cat_group.setExclusive(True)
        for cat_key, cat_label in CATALOG_CATEGORY_OPTIONS:
            btn = QPushButton(cat_label, self)
            btn.setObjectName("PickerCatPill")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(26)
            btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            btn.setChecked(cat_key == self._current_category)
            btn.clicked.connect(lambda _checked, k=cat_key: self._select_category(k))
            self._cat_group.addButton(btn)
            self._category_buttons[cat_key] = btn
            cat_row.addWidget(btn)
        cat_row.addStretch(1)
        self._count_lbl = QLabel("", self)
        self._count_lbl.setFont(body_font(9))
        self._count_lbl.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent;")
        cat_row.addWidget(self._count_lbl)
        root.addLayout(cat_row)

        self._list = QListWidget(self)
        self._list.setObjectName("PickerItemList")
        self._list.setMouseTracking(True)
        self._list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._delegate = _PickerItemDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.itemDoubleClicked.connect(lambda _item: self._confirm_current())
        self._list.installEventFilter(self)
        root.addWidget(self._list, 1)

        self._empty_lbl = QLabel("未找到匹配装备，可尝试中文名、拼音首字母或俗称", self)
        self._empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_lbl.setFont(body_font(10))
        self._empty_lbl.setStyleSheet(f"color: {TEXT_MUTED}; padding: 14px; background: transparent;")
        self._empty_lbl.hide()
        root.addWidget(self._empty_lbl)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(10)
        kbd_hint = QLabel("↑↓ 选择 · Enter 确认 · Esc 取消", self)
        kbd_hint.setFont(body_font(9))
        kbd_hint.setStyleSheet(f"color: {TEXT_FAINT}; background: transparent;")
        footer.addWidget(kbd_hint)
        footer.addStretch(1)

        self._cancel_btn = HextechActionButton("取消", variant="gold", height=32, parent=self)
        self._cancel_btn.clicked.connect(self.reject)
        self._confirm_btn = HextechActionButton("确认选择", variant="cyan", height=32, parent=self)
        self._confirm_btn.clicked.connect(self._confirm_current)
        footer.addWidget(self._cancel_btn)
        footer.addWidget(self._confirm_btn)
        root.addLayout(footer)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            f"""
            QDialog#ItemPickerDialog {{
                background-color: {BG_OBSIDIAN};
                border: 1px solid {GOLD_BRONZE};
                color: {GOLD_CREAM};
            }}
            QDialog#ItemPickerDialog QLineEdit#ItemSearchEdit {{
                background-color: {BG_NAVY};
                border: 1px solid {GOLD_BRONZE};
                border-radius: 2px;
                padding: 4px 10px;
                color: {GOLD_CREAM};
                font-size: 12px;
            }}
            QDialog#ItemPickerDialog QLineEdit#ItemSearchEdit:focus {{
                border: 1px solid {CYAN_GLOW};
            }}
            QDialog#ItemPickerDialog QPushButton#PickerCatPill {{
                background-color: {BG_SURFACE};
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                padding: 2px 10px;
                color: {TEXT_MUTED};
                font-size: 11px;
                font-weight: 600;
            }}
            QDialog#ItemPickerDialog QPushButton#PickerCatPill:hover {{
                border: 1px solid {GOLD_PRIMARY};
                color: {GOLD_CREAM};
            }}
            QDialog#ItemPickerDialog QPushButton#PickerCatPill:checked {{
                background-color: #092634;
                border: 1px solid {CYAN_GLOW};
                color: {GOLD_CREAM};
            }}
            QDialog#ItemPickerDialog QListWidget#PickerItemList {{
                background-color: #040B14;
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                outline: none;
                padding: 3px;
            }}
            QDialog#ItemPickerDialog QScrollBar:vertical {{
                width: 6px;
                background: {BG_OBSIDIAN};
            }}
            QDialog#ItemPickerDialog QScrollBar::handle:vertical {{
                background: {GOLD_BRONZE};
                border-radius: 2px;
                min-height: 24px;
            }}
            QDialog#ItemPickerDialog QScrollBar::handle:vertical:hover {{
                background: {GOLD_PRIMARY};
            }}
            QDialog#ItemPickerDialog QScrollBar::add-line:vertical,
            QDialog#ItemPickerDialog QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            """
        )

    def _select_category(self, category: str) -> None:
        if self._current_category == category:
            return
        self._current_category = category
        self._refresh_results(notify_search=bool(self._search_edit.text().strip()))

    def _on_search_text_changed(self, _text: str) -> None:
        self._refresh_results(notify_search=True)

    def _refresh_results(self, *, notify_search: bool) -> None:
        query = self._search_edit.text().strip()
        raw_hits = self._catalog.search(query, category=self._current_category, limit=200)
        items = [it for it in raw_hits if it.item_id not in self._exclude_ids]

        self._list.clear()
        for it in items:
            row = QListWidgetItem(f"{it.name} · {it.gold}G · {it.category_label}")
            row.setData(Qt.ItemDataRole.UserRole, it.item_id)
            row.setData(Qt.ItemDataRole.UserRole + 1, it)
            self._list.addItem(row)

        has_items = len(items) > 0
        self._list.setVisible(has_items)
        self._empty_lbl.setVisible(not has_items)
        self._confirm_btn.setEnabled(has_items)
        self._count_lbl.setText(f"{len(items)} 项")

        if has_items:
            self._list.setCurrentRow(0)

        if notify_search and query and self._on_search is not None:
            self._on_search(query, len(items))

    def _move_selection(self, delta: int) -> None:
        count = self._list.count()
        if count <= 0:
            return
        cur = self._list.currentRow()
        if cur < 0:
            nxt = 0
        else:
            nxt = max(0, min(count - 1, cur + delta))
        self._list.setCurrentRow(nxt)
        current_item = self._list.item(nxt)
        if current_item is not None:
            self._list.scrollToItem(current_item)

    def _confirm_current(self) -> None:
        count = self._list.count()
        if count <= 0:
            return
        row = self._list.currentItem()
        if row is None:
            row = self._list.item(0)
        if row is None:
            return
        iid = str(row.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not iid:
            return
        self._selected_id = iid
        self.accept()

    def reject(self) -> None:  # noqa: N802
        self._selected_id = ""
        super().reject()

    def selected_item_id(self) -> str:
        """Return confirmed item ID or empty string if cancelled."""
        return self._selected_id

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            key = event.key()
            if watched is self._search_edit:
                if key == Qt.Key.Key_Down:
                    self._move_selection(1)
                    return True
                if key == Qt.Key.Key_Up:
                    self._move_selection(-1)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._confirm_current()
                    return True
            elif watched is self._list:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._confirm_current()
                    return True
        return super().eventFilter(watched, event)
