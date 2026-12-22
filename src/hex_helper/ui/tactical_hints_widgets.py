"""Compact Hextech tactical hint widgets: skill-order chip, trap warnings bar, and slot popover."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QGuiApplication, QMouseEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from hex_helper.data.hero_insights import HeroSkillOrder
from hex_helper.scoring.trap_warnings import SlotAlternativeRec, TrapWarningRec
from hex_helper.ui.theme import (
    CYAN_GLOW,
    GOLD_CREAM,
    GOLD_PRIMARY,
    TEXT_MUTED,
)
from hex_helper.ui.win32_window import (
    apply_capture_exclusion,
    apply_overlay_styles,
    clamp_to_screen_rect,
    show_no_activate,
)

__all__ = [
    "SkillOrderChip",
    "SlotAlternativesPopover",
    "TrapWarningsBar",
]

_MAX_VISIBLE_TRAP_WARNINGS = 2
_MAX_VISIBLE_ALTERNATIVES = 3
_MAX_WIDGET_HEIGHT = 16777215


class SkillOrderChip(QFrame):
    """Single-line 20px capsule showing champion skill-max order with level-aware collapse."""

    CHIP_HEIGHT = 20

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._order: HeroSkillOrder | None = None
        self._compact_in_game = True
        self._player_level = 1
        self._expanded = True
        self._last_state_key: tuple[str, str, bool, bool] | None = None

        self.setObjectName("SkillOrderChip")
        self.setFixedHeight(self.CHIP_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet(
            f"""
            QFrame#SkillOrderChip {{
                background-color: rgba(4, 14, 26, 222);
                border: 1px solid rgba(200, 170, 110, 165);
                border-radius: 10px;
            }}
            QFrame#SkillOrderChip:hover {{
                border: 1px solid {GOLD_PRIMARY};
                background-color: rgba(9, 20, 40, 238);
            }}
            """
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(7, 0, 8, 0)
        layout.setSpacing(5)

        self._dot = QLabel(self)
        self._dot.setFixedSize(5, 5)
        self._dot.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._dot.setStyleSheet(f"background-color: {CYAN_GLOW}; border-radius: 2px; border: none;")
        layout.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self._label = QLabel("", self)
        self._label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._label.setStyleSheet(
            f"color: {GOLD_CREAM}; font-size: 11px; font-weight: 600; background: transparent; border: none;"
        )
        layout.addWidget(self._label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def set_skill_order(
        self,
        order: HeroSkillOrder | None,
        *,
        player_level: int = 1,
        compact_in_game: bool = True,
    ) -> None:
        """Bind a HeroSkillOrder; hides cleanly when order is None."""
        if order is None:
            self._order = None
            self._last_state_key = None
            self._label.setText("")
            self.setToolTip("")
            self.hide()
            return

        lvl = max(1, int(player_level or 1))
        compact = bool(compact_in_game)
        self._order = order
        self._player_level = lvl
        self._compact_in_game = compact

        state_key = (order.hero_id, order.max_order, compact, lvl <= 6)
        if state_key != self._last_state_key:
            self._last_state_key = state_key
            self._expanded = (not compact) or (lvl <= 6)

        self.setCursor(
            Qt.CursorShape.PointingHandCursor if compact else Qt.CursorShape.ArrowCursor
        )
        self._sync_view()
        self.show()

    def is_expanded(self) -> bool:
        return self._expanded

    def display_text(self) -> str:
        return self._label.text()

    def toggle_expanded(self) -> None:
        if self._order is None or not self._compact_in_game:
            return
        self._expanded = not self._expanded
        self._sync_view()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._order is not None
            and self._compact_in_game
        ):
            self.toggle_expanded()
            event.accept()
            return
        super().mousePressEvent(event)

    def _build_tooltip(self, order: HeroSkillOrder) -> str:
        lines: list[str] = [f"加点：{order.max_order}"]
        if order.priority:
            lines.append(f"优先级：{order.priority}")
        if order.early_6:
            lines.append(f"前6级：{''.join(order.early_6)}")
        if order.note:
            lines.append(order.note)
        return "\n".join(lines)

    def _sync_view(self) -> None:
        order = self._order
        if order is None:
            return
        if self._compact_in_game:
            text = f"加点：{order.max_order}" if self._expanded else "加点▸"
        else:
            parts = [f"主副加点：{order.max_order}"]
            if order.priority:
                parts.append(order.priority)
            if order.early_6:
                parts.append(f"前6: {''.join(order.early_6)}")
            text = " · ".join(parts)
        self._label.setText(text)
        self.setToolTip(self._build_tooltip(order))
        self.adjustSize()


class TrapWarningsBar(QFrame):
    """Collapsible drawer-bottom micro-bar (20px collapsed) listing up to 2 trap-item warnings."""

    COLLAPSED_HEIGHT = 20

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._warnings: tuple[TrapWarningRec, ...] = ()
        self._expanded = False

        self.setObjectName("TrapWarningsBar")
        self.setFixedHeight(self.COLLAPSED_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet(
            f"""
            QFrame#TrapWarningsBar {{
                background-color: rgba(4, 14, 26, 226);
                border: 1px solid rgba(200, 170, 110, 145);
                border-radius: 3px;
            }}
            QFrame#TrapWarningsBar:hover {{
                border: 1px solid {GOLD_PRIMARY};
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header = QFrame(self)
        self._header.setFixedHeight(self.COLLAPSED_HEIGHT - 2)
        self._header.setCursor(Qt.CursorShape.PointingHandCursor)
        self._header.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._header.setStyleSheet("background: transparent; border: none;")
        hdr_layout = QHBoxLayout(self._header)
        hdr_layout.setContentsMargins(7, 0, 7, 0)
        hdr_layout.setSpacing(4)

        self._header_label = QLabel("", self._header)
        self._header_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._header_label.setStyleSheet(
            f"color: {GOLD_PRIMARY}; font-size: 11px; font-weight: 600; background: transparent; border: none;"
        )
        hdr_layout.addWidget(self._header_label, 1, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self._header)

        self._details = QFrame(self)
        self._details.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._details.setStyleSheet(
            f"background-color: rgba(9, 20, 40, 232); border-top: 1px solid rgba(120, 90, 40, 120);"
        )
        self._details_layout = QVBoxLayout(self._details)
        self._details_layout.setContentsMargins(7, 4, 7, 5)
        self._details_layout.setSpacing(3)
        self._details.hide()
        root.addWidget(self._details)

        self._row_labels: list[QLabel] = []
        self.hide()

    def set_warnings(self, warnings: Sequence[TrapWarningRec]) -> None:
        """Update warning items; hides completely on empty input and stays collapsed by default."""
        items = tuple(warnings or ())
        if not items:
            self._warnings = ()
            self._expanded = False
            self._clear_rows()
            self._details.hide()
            self._header_label.setText("")
            self.setFixedHeight(self.COLLAPSED_HEIGHT)
            self.hide()
            return

        self._warnings = items
        self._rebuild_rows(items[:_MAX_VISIBLE_TRAP_WARNINGS])
        self._sync_view()
        self.show()

    def is_expanded(self) -> bool:
        return self._expanded

    def toggle_expanded(self) -> None:
        if not self._warnings:
            return
        self._expanded = not self._expanded
        self._sync_view()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._warnings:
            if event.position().y() <= float(self.COLLAPSED_HEIGHT + 2):
                self.toggle_expanded()
                event.accept()
                return
        super().mousePressEvent(event)

    def _clear_rows(self) -> None:
        for lbl in self._row_labels:
            self._details_layout.removeWidget(lbl)
            lbl.deleteLater()
        self._row_labels.clear()

    def _rebuild_rows(self, shown: Sequence[TrapWarningRec]) -> None:
        self._clear_rows()
        for warn in shown:
            accent = "#F87171" if warn.severity == "high" else GOLD_PRIMARY
            lbl = QLabel(
                f"{warn.item_name} → 改选 {warn.alternative_name}：{warn.reason}",
                self._details,
            )
            lbl.setWordWrap(True)
            lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            lbl.setStyleSheet(
                f"""
                QLabel {{
                    color: {GOLD_CREAM};
                    font-size: 11px;
                    padding-left: 5px;
                    border: none;
                    border-left: 2px solid {accent};
                    background: transparent;
                }}
                """
            )
            self._details_layout.addWidget(lbl)
            self._row_labels.append(lbl)

    def _sync_view(self) -> None:
        count = len(self._warnings)
        arrow = "▾" if self._expanded else "▸"
        self._header_label.setText(f"⚠ 避坑提示 ({count}) {arrow}")
        if self._expanded:
            self._details.show()
            self.setMinimumHeight(self.COLLAPSED_HEIGHT)
            self.setMaximumHeight(_MAX_WIDGET_HEIGHT)
            self.adjustSize()
        else:
            self._details.hide()
            self.setFixedHeight(self.COLLAPSED_HEIGHT)


class SlotAlternativesPopover(QFrame):
    """Non-activating, capture-excluded floating comparison panel for 2-3 same-slot alternatives."""

    POPOVER_WIDTH = 276

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        allow_screen_recording: bool = False,
    ) -> None:
        super().__init__(parent)
        self._allow_screen_recording = bool(allow_screen_recording)
        self._alternatives: tuple[SlotAlternativeRec, ...] = ()
        self._row_frames: list[QFrame] = []

        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedWidth(self.POPOVER_WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._card = QFrame(self)
        self._card.setObjectName("SlotAlternativesCard")
        self._card.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._card.setStyleSheet(
            f"""
            QFrame#SlotAlternativesCard {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(9, 20, 40, 244),
                    stop:1 rgba(4, 14, 26, 248)
                );
                border: 1px solid {GOLD_PRIMARY};
                border-top: 2px solid {CYAN_GLOW};
                border-radius: 3px;
            }}
            """
        )
        outer.addWidget(self._card)

        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(9, 7, 9, 8)
        card_layout.setSpacing(5)

        title = QLabel("同槽备选对比", self._card)
        title.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        title.setStyleSheet(
            f"color: {GOLD_PRIMARY}; font-size: 11px; font-weight: bold; background: transparent; border: none;"
        )
        card_layout.addWidget(title)

        self._rows_layout = QVBoxLayout()
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(4)
        card_layout.addLayout(self._rows_layout)

    def alternative_count(self) -> int:
        return len(self._alternatives)

    def set_screen_recording_allowed(self, allowed: bool) -> None:
        self._allow_screen_recording = bool(allowed)
        if self.isVisible() or bool(self.internalWinId()):
            apply_capture_exclusion(self, exclude=not self._allow_screen_recording)

    def set_alternatives(self, alts: Sequence[SlotAlternativeRec]) -> None:
        """Populate up to 3 same-slot alternatives with scene tag, price, and concise reason."""
        items = tuple(alts or ())[:_MAX_VISIBLE_ALTERNATIVES]
        self._alternatives = items

        for frame in self._row_frames:
            self._rows_layout.removeWidget(frame)
            frame.deleteLater()
        self._row_frames.clear()

        for alt in items:
            row = self._build_row(alt)
            self._rows_layout.addWidget(row)
            self._row_frames.append(row)

        self._card.adjustSize()
        self.adjustSize()

    def show_near(self, anchor_widget: QWidget | None) -> None:
        """Position next to anchor_widget with screen-bounds clamping and zero focus stealing."""
        if not self._alternatives:
            self.hide()
            return

        self._card.adjustSize()
        self.adjustSize()
        w = max(self.POPOVER_WIDTH, self.width())
        h = max(40, self.height())

        geo = self._resolve_screen_geometry(anchor_widget)
        if anchor_widget is not None:
            top_left = anchor_widget.mapToGlobal(QPoint(0, 0))
            aw = max(1, anchor_widget.width())
            ah = max(1, anchor_widget.height())
            gap = 6
            if top_left.x() + aw * 0.5 > geo.center().x():
                tx = top_left.x() - w - gap
            else:
                tx = top_left.x() + aw + gap
            ty = top_left.y() - max(0, (h - ah) // 4)
        else:
            tx = geo.center().x() - w // 2
            ty = geo.center().y() - h // 2

        cx, cy = clamp_to_screen_rect(tx, ty, w, h, geo, margin=8)
        self.move(cx, cy)
        show_no_activate(
            self,
            click_through=False,
            exclude_from_capture=not self._allow_screen_recording,
        )

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_cap = not self._allow_screen_recording
        apply_overlay_styles(
            self,
            click_through=False,
            force=True,
            exclude_from_capture=exclude_cap,
        )
        apply_capture_exclusion(self, exclude=exclude_cap)

    def _resolve_screen_geometry(self, anchor_widget: QWidget | None) -> QRect:
        screen = None
        if anchor_widget is not None:
            center = anchor_widget.mapToGlobal(
                QPoint(anchor_widget.width() // 2, anchor_widget.height() // 2)
            )
            screen = QGuiApplication.screenAt(center) or anchor_widget.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            return screen.availableGeometry()
        return QRect(0, 0, 1920, 1080)

    def _build_row(self, alt: SlotAlternativeRec) -> QFrame:
        row = QFrame(self._card)
        row.setObjectName("SlotAltRow")
        row.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.setStyleSheet(
            f"""
            QFrame#SlotAltRow {{
                background-color: rgba(1, 10, 19, 200);
                border: 1px solid rgba(120, 90, 40, 125);
                border-radius: 2px;
            }}
            """
        )

        col = QVBoxLayout(row)
        col.setContentsMargins(7, 5, 7, 5)
        col.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(5)

        name_lbl = QLabel(alt.name, row)
        name_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        name_lbl.setStyleSheet(
            f"color: {GOLD_CREAM}; font-size: 12px; font-weight: bold; background: transparent; border: none;"
        )
        top.addWidget(name_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        tag_text = str(alt.scene_tag or "").strip()[:8]
        if tag_text:
            tag_lbl = QLabel(tag_text, row)
            tag_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            tag_lbl.setStyleSheet(
                f"""
                QLabel {{
                    color: {CYAN_GLOW};
                    background-color: rgba(10, 200, 185, 32);
                    border: 1px solid rgba(10, 200, 185, 138);
                    border-radius: 2px;
                    padding: 0px 4px;
                    font-size: 10px;
                    font-weight: 600;
                }}
                """
            )
            top.addWidget(tag_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        top.addStretch(1)

        if int(alt.price or 0) > 0:
            price_lbl = QLabel(f"{int(alt.price)}G", row)
            price_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            price_lbl.setStyleSheet(
                f"color: {GOLD_PRIMARY}; font-size: 11px; font-weight: 600; background: transparent; border: none;"
            )
            top.addWidget(price_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        col.addLayout(top)

        reason_text = str(alt.reason or "").strip()
        if reason_text:
            reason_lbl = QLabel(reason_text, row)
            reason_lbl.setWordWrap(True)
            reason_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            reason_lbl.setStyleSheet(
                f"color: {TEXT_MUTED}; font-size: 11px; background: transparent; border: none;"
            )
            col.addWidget(reason_lbl)

        return row
