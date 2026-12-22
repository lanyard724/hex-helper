"""CN-safe floating quick-action bar (zero system hotkeys) and elevation warning banner."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QGuiApplication, QMouseEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from hex_helper.setup.admin_guard import ELEVATION_WARNING_TEXT
from hex_helper.ui.theme import (
    CYAN_GLOW,
    GOLD_CREAM,
    GOLD_METAL,
    GOLD_PRIMARY,
)
from hex_helper.ui.win32_window import (
    apply_capture_exclusion,
    apply_overlay_styles,
    clamp_to_screen_rect,
    show_no_activate,
)

__all__ = [
    "ElevationWarningBanner",
    "SafeQuickBar",
]


class SafeQuickBar(QFrame):
    """Draggable floating 4-button Hextech quick bar requiring zero global keyboard hooks."""

    BUTTON_HEIGHT = 26

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        on_toggle_drawer: Callable[[], None] | None = None,
        on_call_coach: Callable[[], None] | None = None,
        on_calibrate: Callable[[], None] | None = None,
        on_open_lookup: Callable[[], None] | None = None,
        on_pos_changed: Callable[[int, int], None] | None = None,
        allow_screen_recording: bool = False,
    ) -> None:
        super().__init__(parent)
        self.on_toggle_drawer = on_toggle_drawer
        self.on_call_coach = on_call_coach
        self.on_calibrate = on_calibrate
        self.on_open_lookup = on_open_lookup
        self._on_pos_changed = on_pos_changed
        self._allow_screen_recording = bool(allow_screen_recording)
        self._drag_offset: QPoint | None = None
        self._did_drag = False

        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._shell = QFrame(self)
        self._shell.setObjectName("SafeQuickBarShell")
        self._shell.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._shell.setStyleSheet(
            f"""
            QFrame#SafeQuickBarShell {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(9, 20, 40, 232),
                    stop:1 rgba(4, 14, 26, 238)
                );
                border: 1px solid rgba(200, 170, 110, 180);
                border-radius: 4px;
            }}
            QPushButton#SafeQuickBtn {{
                background-color: rgba(17, 30, 46, 210);
                color: {GOLD_CREAM};
                border: 1px solid rgba(120, 90, 40, 160);
                border-radius: 3px;
                padding: 0px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#SafeQuickBtn:hover {{
                background-color: rgba(24, 44, 66, 235);
                border: 1px solid {GOLD_PRIMARY};
                color: #FFFFFF;
            }}
            QPushButton#SafeQuickBtn:pressed {{
                background-color: rgba(9, 20, 40, 245);
                border: 1px solid {CYAN_GLOW};
                color: {CYAN_GLOW};
            }}
            """
        )
        outer.addWidget(self._shell)

        row = QHBoxLayout(self._shell)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(4)

        self._grip = QLabel("⋮", self._shell)
        self._grip.setFixedWidth(12)
        self._grip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._grip.setCursor(Qt.CursorShape.SizeAllCursor)
        self._grip.setToolTip("按住拖动位置")
        self._grip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._grip.setStyleSheet(
            f"color: {CYAN_GLOW}; font-size: 12px; font-weight: bold; background: transparent; border: none;"
        )
        row.addWidget(self._grip, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_drawer = self._make_button("抽屉", "切换推荐抽屉", self._fire_toggle_drawer)
        self.btn_coach = self._make_button("参谋", "召唤 AI 参谋", self._fire_call_coach)
        self.btn_calibrate = self._make_button("校准", "重新校准识别区域", self._fire_calibrate)
        self.btn_lookup = self._make_button("速查", "打开海克斯速查窗", self._fire_open_lookup)

        for btn in (self.btn_drawer, self.btn_coach, self.btn_calibrate, self.btn_lookup):
            row.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._shell.adjustSize()
        self.adjustSize()

    def _make_button(
        self,
        label: str,
        tooltip: str,
        handler: Callable[[], None],
    ) -> QPushButton:
        btn = QPushButton(label, self._shell)
        btn.setObjectName("SafeQuickBtn")
        btn.setFixedHeight(self.BUTTON_HEIGHT)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.clicked.connect(handler)
        return btn

    def _fire_toggle_drawer(self) -> None:
        if callable(self.on_toggle_drawer):
            self.on_toggle_drawer()

    def _fire_call_coach(self) -> None:
        if callable(self.on_call_coach):
            self.on_call_coach()

    def _fire_calibrate(self) -> None:
        if callable(self.on_calibrate):
            self.on_calibrate()

    def _fire_open_lookup(self) -> None:
        if callable(self.on_open_lookup):
            self.on_open_lookup()

    def show_safely(self) -> None:
        """Show on top with zero focus stealing and capture exclusion applied."""
        show_no_activate(
            self,
            click_through=False,
            exclude_from_capture=not self._allow_screen_recording,
        )

    def set_screen_recording_allowed(self, allowed: bool) -> None:
        """Toggle WDA_EXCLUDEFROMCAPTURE dynamically."""
        self._allow_screen_recording = bool(allowed)
        apply_capture_exclusion(self, exclude=not self._allow_screen_recording)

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

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._did_drag = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            target = event.globalPosition().toPoint() - self._drag_offset
            geo = self._resolve_screen_geometry(event.globalPosition().toPoint())
            cx, cy = clamp_to_screen_rect(
                target.x(),
                target.y(),
                self.width(),
                self.height(),
                geo,
                margin=4,
            )
            self.move(cx, cy)
            self._did_drag = True
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            moved = self._did_drag
            self._drag_offset = None
            self._did_drag = False
            if moved and callable(self._on_pos_changed):
                pos = self.pos()
                self._on_pos_changed(pos.x(), pos.y())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _resolve_screen_geometry(self, global_pt: QPoint) -> QRect:
        screen = QGuiApplication.screenAt(global_pt) or self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            return screen.availableGeometry()
        return QRect(0, 0, 1920, 1080)


class ElevationWarningBanner(QFrame):
    """Non-blocking top safety notice shown when running with elevated administrator privileges."""

    dismissed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        text: str = ELEVATION_WARNING_TEXT,
        on_dismiss: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_dismiss = on_dismiss

        self.setObjectName("ElevationWarningBanner")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet(
            f"""
            QFrame#ElevationWarningBanner {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 rgba(48, 34, 12, 236),
                    stop:1 rgba(9, 20, 40, 236)
                );
                border: 1px solid {GOLD_METAL};
                border-left: 3px solid {GOLD_PRIMARY};
                border-radius: 2px;
            }}
            QPushButton#ElevationDismissBtn {{
                background: transparent;
                border: none;
                color: {GOLD_PRIMARY};
                font-size: 13px;
                font-weight: bold;
                padding: 0px 4px;
            }}
            QPushButton#ElevationDismissBtn:hover {{
                color: {GOLD_CREAM};
                background-color: rgba(120, 90, 40, 90);
                border-radius: 2px;
            }}
            """
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(9, 4, 6, 4)
        row.setSpacing(6)

        icon_lbl = QLabel("⚠", self)
        icon_lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        icon_lbl.setStyleSheet(
            f"color: {GOLD_METAL}; font-size: 12px; font-weight: bold; background: transparent; border: none;"
        )
        row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self._text_label = QLabel(str(text or ELEVATION_WARNING_TEXT), self)
        self._text_label.setWordWrap(True)
        self._text_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._text_label.setStyleSheet(
            f"color: {GOLD_CREAM}; font-size: 11px; font-weight: 500; background: transparent; border: none;"
        )
        row.addWidget(self._text_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self._close_btn = QPushButton("×", self)
        self._close_btn.setObjectName("ElevationDismissBtn")
        self._close_btn.setFixedSize(20, 20)
        self._close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.setToolTip("关闭提醒")
        self._close_btn.clicked.connect(self.dismiss)
        row.addWidget(self._close_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def warning_text(self) -> str:
        return self._text_label.text()

    def set_warning_text(self, text: str) -> None:
        self._text_label.setText(str(text or ELEVATION_WARNING_TEXT))

    def dismiss(self) -> None:
        self.hide()
        self.dismissed.emit()
        if callable(self._on_dismiss):
            self._on_dismiss()
