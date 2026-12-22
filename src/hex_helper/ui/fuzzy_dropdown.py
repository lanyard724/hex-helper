"""Embedded focusless fuzzy-search candidate list for EdgeBuildDrawer pickers."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QFrame, QListWidget, QListWidgetItem


class FuzzyCandidateList(QListWidget):
    """Embedded NoFocus candidate list shown directly below a searchable combo box.

    Never creates a top-level popup window or takes keyboard focus, preventing
    WindowDeactivate flicker and keeping Chinese IME composition intact on QLineEdit.
    """

    candidate_selected = Signal(str, str)

    def __init__(
        self,
        parent=None,
        *,
        max_visible: int = 6,
        variant: str = "gold",
    ) -> None:
        super().__init__(parent)
        self._max_visible = max(1, int(max_visible))
        self._variant = variant
        self._row_height = 22

        self.setObjectName("FuzzyCandidateList")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.viewport().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFrameShape(QFrame.Shape.Box)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setUniformItemSizes(True)
        self.setSpacing(1)
        self.setMouseTracking(True)

        self.apply_variant_style(variant, font_px=11, row_height=self._row_height)
        self.itemClicked.connect(self._on_item_clicked)

    def apply_variant_style(
        self,
        variant: str = "gold",
        *,
        font_px: int = 11,
        row_height: int = 22,
    ) -> None:
        self._variant = variant
        self._row_height = max(18, int(row_height))
        if variant == "transmute":
            bd = "#9333EA"
            bg = "rgba(28, 12, 42, 244)"
            sel_bg = "rgba(168, 85, 247, 130)"
            hov_bg = "rgba(147, 51, 234, 80)"
            fg = "#F5D0FE"
        else:
            bd = "#785A28"
            bg = "rgba(6, 16, 30, 244)"
            sel_bg = "rgba(10, 200, 185, 110)"
            hov_bg = "rgba(200, 170, 110, 65)"
            fg = "#F0E6D2"
        self.setStyleSheet(
            f"QListWidget#FuzzyCandidateList {{ background-color: {bg}; border: 1px solid {bd}; "
            f"border-radius: 2px; padding: 2px; color: {fg}; font-size: {max(9, int(font_px))}px; outline: none; }}"
            f"QListWidget#FuzzyCandidateList::item {{ height: {self._row_height}px; padding: 1px 6px; border-radius: 2px; }}"
            f"QListWidget#FuzzyCandidateList::item:hover {{ background-color: {hov_bg}; }}"
            f"QListWidget#FuzzyCandidateList::item:selected {{ background-color: {sel_bg}; color: #FFFFFF; font-weight: bold; }}"
        )
        self._sync_height()

    def set_candidates(
        self,
        entries: list[tuple[str, str]],
        *,
        max_visible: int | None = None,
    ) -> None:
        cap = max(1, int(max_visible)) if max_visible is not None else self._max_visible
        self.blockSignals(True)
        try:
            self.clear()
            for raw_id, raw_text in entries[:cap]:
                cid = str(raw_id or "").strip()
                text = str(raw_text or "").strip()
                if not cid or not text:
                    continue
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, cid)
                item.setToolTip(text)
                self.addItem(item)
            self.setCurrentRow(-1)
        finally:
            self.blockSignals(False)
        self._sync_height()

    def _sync_height(self) -> None:
        rows = self.count()
        if rows <= 0:
            self.setFixedHeight(0)
            return
        vis_rows = min(self._max_visible, rows)
        h = vis_rows * (self._row_height + 2) + 6
        self.setFixedHeight(h)

    def move_selection(self, delta: int) -> str:
        """Move active highlight row cleanly without grabbing focus."""
        cnt = self.count()
        if cnt <= 0:
            return ""
        cur = self.currentRow()
        if cur < 0:
            nxt = 0 if delta >= 0 else (cnt - 1)
        else:
            nxt = (cur + delta) % cnt
        self.setCurrentRow(nxt)
        item = self.item(nxt)
        if item is not None:
            self.scrollToItem(item)
            return str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        return ""

    def current_candidate_id(self) -> str:
        item = self.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "").strip()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        cid = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if cid:
            self.candidate_selected.emit(cid, item.text())
