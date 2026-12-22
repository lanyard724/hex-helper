"""Three-sheet LOL V16.23 Hextech main window for HexBuildCalibrator."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QFocusEvent,
    QFontMetrics,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from hex_helper.calibrator.baseline_loader import OfflineBaselineBundle
from hex_helper.calibrator.logger_store import CalibrationLoggerStore
from hex_helper.calibrator.models import (
    INSIGHT_CATEGORY_OPTIONS,
    BaselineRecord,
    CalibrationEntry,
    ExpertProfile,
    GlobalInsightEntry,
)
from hex_helper.calibrator.ui.advice_panel import AdvicePanel
from hex_helper.calibrator.ui.item_picker_dialog import (
    ItemPickerDialog,
    render_item_icon_pixmap,
)
from hex_helper.calibrator.ui.slot_grid_editor import SlotGridEditor
from hex_helper.data.locale_pack import t2s_normalize
from hex_helper.ui.hextech_widgets import (
    HextechActionButton,
    HextechInteractiveCard,
    HextechNavButton,
)
from hex_helper.ui.pinyin_match import to_pinyin_initials
from hex_helper.ui.theme import (
    BASE_OVERLAY_QSS,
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
    RARITY_COLORS,
    TEXT_FAINT,
    TEXT_MUTED,
    body_font,
    display_font,
    init_hextech_fonts,
    load_app_icon,
    load_app_pixmap,
)

_TAB_TITLES: tuple[str, str, str] = ("特殊流派校准", "英雄常规校准", "高分玩家理解")
_SPECIAL_CATEGORIES: tuple[str, ...] = ("全部", "奶盾", "灼烧", "坦度", "攻速暴击", "蓝量", "质变")
_STATUS_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("edited", "已改"),
    ("confirmed", "已认同"),
    ("unseen", "未看"),
)
_STATUS_PREFIX: dict[str, str] = {
    "unseen": "[·]",
    "confirmed": "[✓]",
    "tweaked": "[改]",
    "rewritten": "[改]",
}
_STATUS_ZH: dict[str, str] = {
    "unseen": "未看",
    "confirmed": "已认同",
    "tweaked": "已微调",
    "rewritten": "整套重写",
}
_INSIGHT_CAT_LABELS: dict[str, str] = dict(INSIGHT_CATEGORY_OPTIONS)


def _matches_special_category(rec: BaselineRecord, cat: str) -> bool:
    """Category keyword filter aligned strictly with lookup_window._matches_special_category."""
    if cat == "全部":
        return True
    blob = f"{rec.name} {rec.subtitle} {rec.mechanic} {rec.default_playstyle_tip}"
    if cat == "奶盾":
        return any(k in blob for k in ("奶", "盾", "治疗", "护盾", "蝴蝶", "蜜蜂"))
    if cat == "灼烧":
        return any(k in blob for k in ("灼烧", "火焰", "烧", "持续伤害", "导管", "炎"))
    if cat == "坦度":
        return any(k in blob for k in ("坦", "护甲", "魔抗", "心之钢", "装甲", "生命值", "体型"))
    if cat == "攻速暴击":
        return any(k in blob for k in ("暴击", "攻速", "普攻", "特效", "射手", "穿甲"))
    if cat == "蓝量":
        return any(k in blob for k in ("法力", "蓝量", "蓝", "冷却", "技能急速"))
    if cat == "质变":
        return bool(rec.extra_meta.get("shifts_profile")) or any(
            k in blob for k in ("质变", "转", "双修", "魔武", "变阵")
        )
    return True


def _matches_special_search(rec: BaselineRecord, query: str) -> bool:
    """Match special augment baseline by CN name, aliases, rarity label, mechanic, or pinyin."""
    q = (query or "").strip().lower()
    if not q:
        return True
    q_fold = t2s_normalize(q).lower()
    if q == rec.target_id.lower():
        return True

    rarity_zh = RARITY_COLORS.get(rec.rarity, (GOLD_PRIMARY, ""))[1]
    fields = (rec.name, *rec.aliases, rec.subtitle, rec.mechanic, rarity_zh)
    for val in fields:
        if not val:
            continue
        v_low = val.lower()
        v_fold = t2s_normalize(v_low).lower()
        if q in v_low or (q_fold and q_fold in v_fold):
            return True

    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q)
    if not has_cjk:
        q_py = "".join(ch for ch in q if ch.isascii() and ch.isalnum())
        if q_py:
            name_py = str(rec.extra_meta.get("pinyin") or to_pinyin_initials(rec.name)).lower()
            if q_py in name_py:
                return True
            for alias in rec.aliases:
                if q_py in to_pinyin_initials(alias).lower():
                    return True
    return False


def _matches_hero_search(rec: BaselineRecord, query: str) -> bool:
    """Match hero baseline by CN name, title, aliases, or pinyin initials."""
    q = (query or "").strip().lower()
    if not q:
        return True
    q_fold = t2s_normalize(q).lower()
    if q == rec.target_id.lower():
        return True

    fields = (rec.name, rec.subtitle, *rec.aliases, rec.category)
    for val in fields:
        if not val:
            continue
        v_low = val.lower()
        v_fold = t2s_normalize(v_low).lower()
        if q in v_low or (q_fold and q_fold in v_fold):
            return True

    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q)
    if not has_cjk:
        q_py = "".join(ch for ch in q if ch.isascii() and ch.isalnum())
        if q_py:
            py_pool = (
                str(rec.extra_meta.get("pinyin") or "").lower(),
                to_pinyin_initials(rec.name).lower(),
                to_pinyin_initials(rec.subtitle).lower(),
            )
            if any(q_py in py for py in py_pool if py):
                return True
            for alias in rec.aliases:
                if q_py in to_pinyin_initials(alias).lower():
                    return True
    return False


def _matches_status_filter(status: str, filter_key: str) -> bool:
    if filter_key == "all":
        return True
    if filter_key == "edited":
        return status in ("tweaked", "rewritten")
    if filter_key == "confirmed":
        return status == "confirmed"
    if filter_key == "unseen":
        return status == "unseen"
    return True


def _open_folder_in_explorer(folder: Path) -> bool:
    """Open local folder using OS shell without blocking the UI thread."""
    target = Path(folder)
    if sys.platform == "win32":
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        except Exception:
            pass
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))))


class _HextechCanvasWidget(QWidget):
    """Cached deep-sea obsidian/navy gradient canvas matching LOL V16.23 Client background."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bg_cache: QPixmap | None = None
        self._motes = (
            (0.24, 0.22, 1.5, 42),
            (0.46, 0.16, 1.7, 50),
            (0.66, 0.28, 1.4, 38),
            (0.80, 0.20, 1.6, 46),
            (0.55, 0.44, 1.3, 34),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._bg_cache = None
        super().resizeEvent(event)

    def _rebuild_cache(self) -> QPixmap:
        w, h = max(1, self.width()), max(1, self.height())
        pm = QPixmap(w, h)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        bg = QLinearGradient(0.0, 0.0, 0.0, float(h))
        bg.setColorAt(0.0, QColor("#040E1A"))
        bg.setColorAt(0.42, QColor("#09192D"))
        bg.setColorAt(1.0, QColor("#020810"))
        p.fillRect(0, 0, w, h, QBrush(bg))

        glow = QRadialGradient(QPointF(w * 0.54, h * 0.28), max(w, h) * 0.48)
        glow.setColorAt(0.0, QColor(14, 160, 188, 42))
        glow.setColorAt(0.48, QColor(10, 52, 86, 22))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, QBrush(glow))

        p.setPen(Qt.PenStyle.NoPen)
        for mx, my, radius, alpha in self._motes:
            p.setBrush(QColor(200, 170, 110, alpha))
            p.drawEllipse(QPointF(w * mx, h * my), radius, radius)

        p.setPen(QPen(QColor(GOLD_DARK), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0))

        top_gold = QLinearGradient(0.0, 0.0, float(w), 0.0)
        top_gold.setColorAt(0.0, QColor(GOLD_DARK))
        top_gold.setColorAt(0.22, QColor(GOLD_PRIMARY))
        top_gold.setColorAt(0.50, QColor(GOLD_CREAM))
        top_gold.setColorAt(0.78, QColor(GOLD_METAL))
        top_gold.setColorAt(1.0, QColor(GOLD_DARK))
        p.fillRect(QRectF(0.0, 0.0, float(w), 2.0), QBrush(top_gold))
        p.end()
        self._bg_cache = pm
        return pm

    def paintEvent(self, _event) -> None:  # noqa: N802
        pm = self._bg_cache or self._rebuild_cache()
        p = QPainter(self)
        p.drawPixmap(0, 0, pm)
        p.end()


class _ChipFlowLayout(QLayout):
    """Height-for-width wrapping flow layout for related hero/item/augment tag chips."""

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
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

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
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        for item in self._items:
            hint = item.sizeHint()
            nxt_x = x + hint.width() + self._h_space
            if nxt_x - self._h_space > eff.right() + 1 and line_h > 0:
                x = eff.x()
                y = y + line_h + self._v_space
                nxt_x = x + hint.width() + self._h_space
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = nxt_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


class _InsightPlainTextEdit(QPlainTextEdit):
    """Large free-form argument editor that flushes pending saves immediately on focus out."""

    focus_lost = Signal()

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.focus_lost.emit()


class _ExpertProfileDialog(QDialog):
    """Modal dialog editing the 4 ExpertProfile fields (nickname, server, rank_tier, notes)."""

    def __init__(self, current: ExpertProfile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExpertProfileDialog")
        self.setWindowTitle("校准人档案设置")
        self.setModal(True)
        self.resize(460, 340)
        self.setMinimumSize(400, 300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QLabel("校准人档案（随反馈包存档，盲审阶段自动脱敏隔离）", self)
        hdr.setFont(display_font(11, bold=True, letter_spacing=0.6))
        hdr.setWordWrap(True)
        hdr.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")
        root.addWidget(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        lbl_nick = QLabel("昵称：", self)
        self.nickname_edit = QLineEdit(current.nickname, self)
        self.nickname_edit.setPlaceholderText("例如：小岚")

        lbl_srv = QLabel("大区：", self)
        self.server_edit = QLineEdit(current.server, self)
        self.server_edit.setPlaceholderText("例如：艾欧尼亚 / 峡谷之巅 / 韩服")

        lbl_rank = QLabel("段位：", self)
        self.rank_edit = QLineEdit(current.rank_tier, self)
        self.rank_edit.setPlaceholderText("例如：大师 / 宗师 / 王者 / 乱斗高分段")

        lbl_notes = QLabel("备注：", self)
        lbl_notes.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.notes_edit = QPlainTextEdit(current.notes, self)
        self.notes_edit.setPlaceholderText("擅长位置、常用英雄池或打法习惯（选填）...")
        self.notes_edit.setMinimumHeight(90)

        for lbl in (lbl_nick, lbl_srv, lbl_rank, lbl_notes):
            lbl.setFont(body_font(10, bold=True))
            lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")

        grid.addWidget(lbl_nick, 0, 0)
        grid.addWidget(self.nickname_edit, 0, 1)
        grid.addWidget(lbl_srv, 1, 0)
        grid.addWidget(self.server_edit, 1, 1)
        grid.addWidget(lbl_rank, 2, 0)
        grid.addWidget(self.rank_edit, 2, 1)
        grid.addWidget(lbl_notes, 3, 0)
        grid.addWidget(self.notes_edit, 3, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel_btn = HextechActionButton("取消", variant="gold", height=32, parent=self)
        cancel_btn.clicked.connect(self.reject)
        save_btn = HextechActionButton("保存档案", variant="cyan", height=32, parent=self)
        save_btn.clicked.connect(self.accept)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

        self.setStyleSheet(
            BASE_OVERLAY_QSS
            + f"""
            QDialog#ExpertProfileDialog {{
                background-color: {BG_OBSIDIAN};
                border: 1px solid {GOLD_BRONZE};
            }}
            QDialog#ExpertProfileDialog QPlainTextEdit {{
                background-color: {BG_NAVY};
                border: 1px solid {GOLD_BRONZE};
                border-radius: 2px;
                padding: 6px 8px;
                color: {GOLD_CREAM};
            }}
            QDialog#ExpertProfileDialog QPlainTextEdit:focus {{
                border: 1px solid {CYAN_GLOW};
            }}
            """
        )

    def profile(self) -> ExpertProfile:
        return ExpertProfile(
            nickname=self.nickname_edit.text().strip(),
            server=self.server_edit.text().strip(),
            rank_tier=self.rank_edit.text().strip(),
            notes=self.notes_edit.toPlainText().strip(),
        )


class _EntityPickerDialog(QDialog):
    """Searchable modal picker for selecting related heroes or special augments in Sheet 3."""

    def __init__(
        self,
        records: Sequence[BaselineRecord],
        *,
        title: str,
        placeholder: str,
        matcher: Callable[[BaselineRecord, str], bool],
        exclude_ids: set[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EntityPickerDialog")
        self._records = list(records)
        self._matcher = matcher
        self._exclude = set(exclude_ids or ())
        self._selected_id = ""

        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(460, 480)
        self.setMinimumSize(360, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        title_lbl = QLabel(title, self)
        title_lbl.setFont(display_font(12, bold=True, letter_spacing=0.6))
        title_lbl.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")
        root.addWidget(title_lbl)

        self._search_edit = QLineEdit(self)
        self._search_edit.setPlaceholderText(placeholder)
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.setFixedHeight(32)
        self._search_edit.textChanged.connect(self._refresh)
        self._search_edit.installEventFilter(self)
        root.addWidget(self._search_edit)

        self._list = QListWidget(self)
        self._list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._list.itemDoubleClicked.connect(lambda _it: self._confirm())
        self._list.installEventFilter(self)
        root.addWidget(self._list, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel_btn = HextechActionButton("取消", variant="gold", height=30, parent=self)
        cancel_btn.clicked.connect(self.reject)
        self._ok_btn = HextechActionButton("确认添加", variant="cyan", height=30, parent=self)
        self._ok_btn.clicked.connect(self._confirm)
        footer.addWidget(cancel_btn)
        footer.addWidget(self._ok_btn)
        root.addLayout(footer)

        self.setStyleSheet(
            BASE_OVERLAY_QSS
            + f"""
            QDialog#EntityPickerDialog {{
                background-color: {BG_OBSIDIAN};
                border: 1px solid {GOLD_BRONZE};
            }}
            QDialog#EntityPickerDialog QListWidget {{
                background-color: #040B14;
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                outline: none;
            }}
            QDialog#EntityPickerDialog QListWidget::item {{
                padding: 7px 10px;
                border-bottom: 1px solid rgba(70, 55, 20, 75);
                color: {GOLD_CREAM};
            }}
            QDialog#EntityPickerDialog QListWidget::item:selected {{
                background-color: #122B3E;
                border-left: 3px solid {CYAN_GLOW};
                color: #FFFFFF;
            }}
            """
        )
        self._refresh()
        self._search_edit.setFocus()

    def _refresh(self) -> None:
        q = self._search_edit.text().strip()
        self._list.clear()
        for rec in self._records:
            if rec.target_id in self._exclude:
                continue
            if not self._matcher(rec, q):
                continue
            if rec.target_type == "special_augment":
                r_label = RARITY_COLORS.get(rec.rarity, (GOLD_PRIMARY, ""))[1]
                tag = f"[{r_label}] " if r_label else ""
                alias_s = f" ({'/'.join(rec.aliases[:2])})" if rec.aliases else ""
                label = f"{tag}{rec.name}{alias_s}"
            else:
                sub = f" · {rec.subtitle}" if rec.subtitle else ""
                label = f"{rec.name}{sub}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, rec.target_id)
            self._list.addItem(item)
        has = self._list.count() > 0
        self._ok_btn.setEnabled(has)
        if has:
            self._list.setCurrentRow(0)

    def _confirm(self) -> None:
        item = self._list.currentItem() or (self._list.item(0) if self._list.count() > 0 else None)
        if item is None:
            return
        self._selected_id = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if self._selected_id:
            self.accept()

    def selected_id(self) -> str:
        return self._selected_id

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            key = event.key()
            if watched is self._search_edit:
                if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                    cnt = self._list.count()
                    if cnt > 0:
                        delta = 1 if key == Qt.Key.Key_Down else -1
                        cur = max(0, min(cnt - 1, max(0, self._list.currentRow()) + delta))
                        self._list.setCurrentRow(cur)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._confirm()
                    return True
            elif watched is self._list and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._confirm()
                return True
        return super().eventFilter(watched, event)


class _ExportSuccessDialog(QDialog):
    """Hextech export completion dialog with one-click open containing folder button."""

    def __init__(self, zip_path: Path, stats: dict[str, int], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExportSuccessDialog")
        self.setWindowTitle("校准反馈包导出成功")
        self.setModal(True)
        self.resize(500, 220)
        self.setMinimumSize(420, 200)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        title = QLabel("已生成离线校准反馈包 (.zip)", self)
        title.setFont(display_font(12, bold=True, letter_spacing=0.6))
        title.setStyleSheet(f"color: {CYAN_GLOW}; background: transparent;")
        root.addWidget(title)

        summary = QLabel(
            f"包含进度：流派 {stats['special_touched']}/{stats['special_total']} · "
            f"英雄 {stats['hero_touched']}/{stats['hero_total']} · "
            f"高分理解 {stats['global_insights_count']} 条",
            self,
        )
        summary.setFont(body_font(10, bold=True))
        summary.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")
        root.addWidget(summary)

        path_lbl = QLabel(str(zip_path), self)
        path_lbl.setFont(body_font(9))
        path_lbl.setWordWrap(True)
        path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_lbl.setStyleSheet(
            f"color: {GOLD_PRIMARY}; background-color: {BG_NAVY}; "
            f"border: 1px solid {GOLD_DARK}; border-radius: 2px; padding: 6px 8px;"
        )
        root.addWidget(path_lbl)
        root.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        open_btn = HextechActionButton("打开所在文件夹", variant="gold", height=32, parent=self)
        open_btn.clicked.connect(lambda: _open_folder_in_explorer(zip_path.parent))
        ok_btn = HextechActionButton("完成", variant="cyan", height=32, parent=self)
        ok_btn.clicked.connect(self.accept)
        footer.addWidget(open_btn)
        footer.addWidget(ok_btn)
        root.addLayout(footer)

        self.setStyleSheet(
            BASE_OVERLAY_QSS
            + f"""
            QDialog#ExportSuccessDialog {{
                background-color: {BG_OBSIDIAN};
                border: 1px solid {CYAN_MID};
            }}
            """
        )


class CalibratorMainWindow(QMainWindow):
    """Standalone LOL V16.23 Hextech 3-sheet build calibration workspace window."""

    def __init__(
        self,
        baseline: OfflineBaselineBundle,
        store: CalibrationLoggerStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.baseline = baseline
        self.store = store

        self._current_page_index: int = 0
        self._special_category: str = "全部"
        self._special_status_filter: str = "all"
        self._hero_status_filter: str = "all"

        self._current_special_id: str = ""
        self._current_hero_id: str = ""
        self._current_insight_id: str | None = None

        self._filtered_special: list[BaselineRecord] = []
        self._filtered_heroes: list[BaselineRecord] = []
        self._special_item_by_id: dict[str, QListWidgetItem] = {}
        self._hero_item_by_id: dict[str, QListWidgetItem] = {}

        self._insight_hero_ids: list[str] = []
        self._insight_item_ids: list[str] = []
        self._insight_augment_ids: list[str] = []
        self._insight_chip_widgets: list[QWidget] = []
        self._loading_insight: bool = False
        self._insight_dirty: bool = False

        self._active_dwell_target: tuple[str, str] | None = None
        self._active_dwell_started_mono: float | None = None

        self._special_search_log_timer = QTimer(self)
        self._special_search_log_timer.setSingleShot(True)
        self._special_search_log_timer.setInterval(350)
        self._special_search_log_timer.timeout.connect(self._log_special_search)

        self._hero_search_log_timer = QTimer(self)
        self._hero_search_log_timer.setSingleShot(True)
        self._hero_search_log_timer.setInterval(350)
        self._hero_search_log_timer.timeout.connect(self._log_hero_search)

        self._insight_save_timer = QTimer(self)
        self._insight_save_timer.setSingleShot(True)
        self._insight_save_timer.setInterval(400)
        self._insight_save_timer.timeout.connect(self._flush_insight_edits)

        init_hextech_fonts()
        self.setObjectName("CalibratorMainWindow")
        self.setWindowTitle("HEXHELPER · 高分装备校准器 26.24")
        self.setWindowIcon(load_app_icon())
        self.resize(1280, 820)
        self.setMinimumSize(1024, 680)

        self._build_ui()
        self._apply_styles()
        self._refresh_profile_button()
        self._refresh_progress()
        self._populate_special_list(select_first=True)
        self._populate_hero_list(select_first=True, log_open=False)
        self._refresh_insight_list(select_id=None)

    def _build_ui(self) -> None:
        self.canvas = _HextechCanvasWidget(self)
        self.setCentralWidget(self.canvas)

        root = QVBoxLayout(self.canvas)
        root.setContentsMargins(1, 2, 1, 1)
        root.setSpacing(0)

        # === Top Header Bar ===
        self.topbar = QFrame(self.canvas)
        self.topbar.setObjectName("CalibratorTopBar")
        self.topbar.setFixedHeight(68)
        tb = QHBoxLayout(self.topbar)
        tb.setContentsMargins(10, 0, 10, 0)
        tb.setSpacing(6)

        self.emblem_lbl = QLabel(self.topbar)
        self.emblem_lbl.setFixedSize(28, 28)
        self.emblem_lbl.setPixmap(load_app_pixmap(28))
        self.emblem_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.emblem_lbl.setStyleSheet("border: none; background: transparent;")

        self.title_lbl = QLabel("HEXHELPER · 高分装备校准器 26.24", self.topbar)
        self.title_lbl.setFont(display_font(10, bold=True, letter_spacing=0.2))
        self.title_lbl.setStyleSheet(f"border: none; background: transparent; color: {GOLD_CREAM};")

        tb.addWidget(self.emblem_lbl)
        tb.addWidget(self.title_lbl)
        tb.addSpacing(4)

        self.nav_btns: list[HextechNavButton] = []
        for idx, label in enumerate(_TAB_TITLES):
            btn = HextechNavButton(label, active=(idx == 0), parent=self.topbar)
            btn.setMinimumWidth(116)
            btn.clicked.connect(lambda _checked=False, i=idx: self.switch_page(i))
            self.nav_btns.append(btn)
            tb.addWidget(btn)

        tb.addStretch(1)

        meta_col = QWidget(self.topbar)
        meta_col.setStyleSheet("background: transparent; border: none;")
        meta_lay = QVBoxLayout(meta_col)
        meta_lay.setContentsMargins(0, 4, 0, 4)
        meta_lay.setSpacing(3)

        self.profile_btn = QPushButton("", meta_col)
        self.profile_btn.setObjectName("CalibratorProfileBtn")
        self.profile_btn.setFont(body_font(9, bold=True))
        self.profile_btn.setFixedHeight(26)
        self.profile_btn.setMaximumWidth(215)
        self.profile_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.profile_btn.clicked.connect(self._open_profile_dialog)

        self.progress_lbl = QLabel("流派 0/92 · 英雄 0/173 · 理解 0", meta_col)
        self.progress_lbl.setObjectName("CalibratorProgressLbl")
        self.progress_lbl.setFont(body_font(8, bold=True))
        self.progress_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.progress_lbl.setStyleSheet(f"border: none; background: transparent; color: {CYAN_GLOW};")

        meta_lay.addWidget(self.profile_btn, 0, Qt.AlignmentFlag.AlignRight)
        meta_lay.addWidget(self.progress_lbl, 0, Qt.AlignmentFlag.AlignRight)
        tb.addWidget(meta_col)

        self.export_btn = HextechActionButton("导出校准反馈包 (.zip)", variant="cyan", height=36, parent=self.topbar)
        self.export_btn.set_scaled_metrics(height=36, min_width=178, font_pt=10)
        self.export_btn.clicked.connect(self._on_export_clicked)
        tb.addWidget(self.export_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        root.addWidget(self.topbar)

        self.recovery_banner: QLabel | None = None
        if getattr(self.store, "recovery_warning", ""):
            banner = QLabel(self.store.recovery_warning, self.canvas)
            banner.setObjectName("CalibratorRecoveryBanner")
            banner.setFont(body_font(9, bold=True))
            banner.setWordWrap(True)
            banner.setStyleSheet(
                f"background-color: #2A1E0E; color: {GOLD_CREAM}; "
                f"border-bottom: 1px solid {GOLD_METAL}; padding: 6px 14px;"
            )
            root.addWidget(banner)
            self.recovery_banner = banner

        # === Stacked 3-Sheet Body ===
        self.pages = QStackedWidget(self.canvas)
        self.pages.setStyleSheet("background: transparent;")
        root.addWidget(self.pages, 1)

        self._build_special_sheet()
        self._build_hero_sheet()
        self._build_insight_sheet()

    def _build_special_sheet(self) -> None:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

        # Left column: Search + 7 category pills + 4 status pills + 92 special augments list
        left = QWidget(page)
        left.setFixedWidth(280)
        left.setStyleSheet("background: transparent;")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(7)

        self.special_search = QLineEdit(left)
        self.special_search.setPlaceholderText("搜索流派名称 / 俗称 / 拼音首字母...")
        self.special_search.setClearButtonEnabled(True)
        self.special_search.setFixedHeight(32)
        self.special_search.textChanged.connect(self._on_special_search_changed)
        ll.addWidget(self.special_search)

        cat_wrap = QWidget(left)
        cat_wrap.setStyleSheet("background: transparent;")
        cat_grid = QGridLayout(cat_wrap)
        cat_grid.setContentsMargins(0, 0, 0, 0)
        cat_grid.setSpacing(4)
        self._special_cat_group = QButtonGroup(self)
        self._special_cat_group.setExclusive(True)
        self.special_cat_btns: dict[str, QPushButton] = {}
        for idx, cat in enumerate(_SPECIAL_CATEGORIES):
            btn = QPushButton(cat, cat_wrap)
            btn.setObjectName("FilterPillBtn")
            btn.setCheckable(True)
            btn.setChecked(cat == self._special_category)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, c=cat: self._set_special_category(c))
            self._special_cat_group.addButton(btn)
            self.special_cat_btns[cat] = btn
            cat_grid.addWidget(btn, idx // 4, idx % 4)
        ll.addWidget(cat_wrap)

        st_wrap = QWidget(left)
        st_wrap.setStyleSheet("background: transparent;")
        st_lay = QHBoxLayout(st_wrap)
        st_lay.setContentsMargins(0, 0, 0, 0)
        st_lay.setSpacing(4)
        self._special_status_group = QButtonGroup(self)
        self._special_status_group.setExclusive(True)
        self.special_status_btns: dict[str, QPushButton] = {}
        for key, label in _STATUS_FILTERS:
            btn = QPushButton(label, st_wrap)
            btn.setObjectName("StatusPillBtn")
            btn.setCheckable(True)
            btn.setChecked(key == self._special_status_filter)
            btn.setFixedHeight(23)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._set_special_status_filter(k))
            self._special_status_group.addButton(btn)
            self.special_status_btns[key] = btn
            st_lay.addWidget(btn, 1)
        ll.addWidget(st_wrap)

        self.special_list = QListWidget(left)
        self.special_list.setObjectName("CalibratorList")
        self.special_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.special_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.special_list.currentRowChanged.connect(self._on_special_row_changed)
        ll.addWidget(self.special_list, 1)
        lay.addWidget(left)

        # Right scroll pane
        self.special_scroll = QScrollArea(page)
        self.special_scroll.setWidgetResizable(True)
        self.special_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.special_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.special_scroll.viewport().setStyleSheet("background: transparent;")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(container)
        rl.setContentsMargins(2, 0, 6, 8)
        rl.setSpacing(10)

        self.special_header_card = HextechInteractiveCard(CYAN_GLOW, parent=container)
        hl = QVBoxLayout(self.special_header_card)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(5)

        self.sp_title_lbl = QLabel("请选择左侧特殊流派", self.special_header_card)
        self.sp_title_lbl.setFont(display_font(15, bold=True, letter_spacing=0.6))
        self.sp_title_lbl.setWordWrap(True)
        self.sp_title_lbl.setStyleSheet(f"border: none; background: transparent; color: {GOLD_CREAM};")

        self.sp_sub_lbl = QLabel("", self.special_header_card)
        self.sp_sub_lbl.setFont(body_font(10, bold=True))
        self.sp_sub_lbl.setWordWrap(True)
        self.sp_sub_lbl.setStyleSheet(f"border: none; background: transparent; color: {CYAN_GLOW};")

        self.sp_mech_lbl = QLabel("", self.special_header_card)
        self.sp_mech_lbl.setFont(body_font(10))
        self.sp_mech_lbl.setWordWrap(True)
        self.sp_mech_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sp_mech_lbl.setStyleSheet(f"border: none; background: transparent; color: {GOLD_CREAM};")

        hl.addWidget(self.sp_title_lbl)
        hl.addWidget(self.sp_sub_lbl)
        hl.addWidget(self.sp_mech_lbl)
        rl.addWidget(self.special_header_card)

        self.special_slot_editor = SlotGridEditor(self.baseline.item_catalog, parent=container)
        self._wire_slot_editor("special_augment", self.special_slot_editor)
        rl.addWidget(self.special_slot_editor)

        self.special_advice_panel = AdvicePanel(self.baseline.item_catalog, parent=container)
        self._wire_advice_panel("special_augment", self.special_advice_panel)
        rl.addWidget(self.special_advice_panel)
        rl.addStretch(1)

        self.special_scroll.setWidget(container)
        lay.addWidget(self.special_scroll, 1)
        self.pages.addWidget(page)

    def _build_hero_sheet(self) -> None:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

        # Left column: Search + Status filter + 173 hero list
        left = QWidget(page)
        left.setFixedWidth(280)
        left.setStyleSheet("background: transparent;")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(7)

        self.hero_search = QLineEdit(left)
        self.hero_search.setPlaceholderText("搜索英雄（中文名 / 称号 / 拼音首字母）...")
        self.hero_search.setClearButtonEnabled(True)
        self.hero_search.setFixedHeight(32)
        self.hero_search.textChanged.connect(self._on_hero_search_changed)
        ll.addWidget(self.hero_search)

        st_wrap = QWidget(left)
        st_wrap.setStyleSheet("background: transparent;")
        st_lay = QHBoxLayout(st_wrap)
        st_lay.setContentsMargins(0, 0, 0, 0)
        st_lay.setSpacing(4)
        self._hero_status_group = QButtonGroup(self)
        self._hero_status_group.setExclusive(True)
        self.hero_status_btns: dict[str, QPushButton] = {}
        for key, label in _STATUS_FILTERS:
            btn = QPushButton(label, st_wrap)
            btn.setObjectName("StatusPillBtn")
            btn.setCheckable(True)
            btn.setChecked(key == self._hero_status_filter)
            btn.setFixedHeight(23)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._set_hero_status_filter(k))
            self._hero_status_group.addButton(btn)
            self.hero_status_btns[key] = btn
            st_lay.addWidget(btn, 1)
        ll.addWidget(st_wrap)

        self.hero_list = QListWidget(left)
        self.hero_list.setObjectName("CalibratorList")
        self.hero_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.hero_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hero_list.currentRowChanged.connect(self._on_hero_row_changed)
        ll.addWidget(self.hero_list, 1)
        lay.addWidget(left)

        # Right scroll pane
        self.hero_scroll = QScrollArea(page)
        self.hero_scroll.setWidgetResizable(True)
        self.hero_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.hero_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hero_scroll.viewport().setStyleSheet("background: transparent;")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(container)
        rl.setContentsMargins(2, 0, 6, 8)
        rl.setSpacing(10)

        self.hero_header_card = HextechInteractiveCard(CYAN_GLOW, parent=container)
        hl = QVBoxLayout(self.hero_header_card)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(4)

        self.hr_title_lbl = QLabel("请选择左侧英雄", self.hero_header_card)
        self.hr_title_lbl.setFont(display_font(15, bold=True, letter_spacing=0.6))
        self.hr_title_lbl.setWordWrap(True)
        self.hr_title_lbl.setStyleSheet(f"border: none; background: transparent; color: {GOLD_CREAM};")

        self.hr_sub_lbl = QLabel("", self.hero_header_card)
        self.hr_sub_lbl.setFont(body_font(10, bold=True))
        self.hr_sub_lbl.setWordWrap(True)
        self.hr_sub_lbl.setStyleSheet(f"border: none; background: transparent; color: {CYAN_GLOW};")

        hl.addWidget(self.hr_title_lbl)
        hl.addWidget(self.hr_sub_lbl)
        rl.addWidget(self.hero_header_card)

        self.hero_slot_editor = SlotGridEditor(self.baseline.item_catalog, parent=container)
        self._wire_slot_editor("hero", self.hero_slot_editor)
        rl.addWidget(self.hero_slot_editor)

        self.hero_advice_panel = AdvicePanel(self.baseline.item_catalog, parent=container)
        self._wire_advice_panel("hero", self.hero_advice_panel)
        rl.addWidget(self.hero_advice_panel)
        rl.addStretch(1)

        self.hero_scroll.setWidget(container)
        lay.addWidget(self.hero_scroll, 1)
        self.pages.addWidget(page)

    def _build_insight_sheet(self) -> None:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

        # Left column: Category filter + New button + Existing insights list
        left = QWidget(page)
        left.setFixedWidth(280)
        left.setStyleSheet("background: transparent;")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)

        filter_lbl = QLabel("分类筛选", left)
        filter_lbl.setFont(body_font(9, bold=True))
        filter_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        ll.addWidget(filter_lbl)

        self.insight_filter_combo = QComboBox(left)
        self.insight_filter_combo.setFixedHeight(30)
        self.insight_filter_combo.addItem("全部", "all")
        for key, label in INSIGHT_CATEGORY_OPTIONS:
            self.insight_filter_combo.addItem(label, key)
        self.insight_filter_combo.currentIndexChanged.connect(self._on_insight_filter_changed)
        ll.addWidget(self.insight_filter_combo)

        self.new_insight_btn = HextechActionButton("+ 新建理解条目", variant="cyan", height=32, parent=left)
        self.new_insight_btn.clicked.connect(self._on_new_insight_clicked)
        ll.addWidget(self.new_insight_btn)

        self.insight_list = QListWidget(left)
        self.insight_list.setObjectName("CalibratorList")
        self.insight_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.insight_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.insight_list.currentRowChanged.connect(self._on_insight_row_changed)
        ll.addWidget(self.insight_list, 1)
        lay.addWidget(left)

        # Right scroll pane
        self.insight_scroll = QScrollArea(page)
        self.insight_scroll.setWidgetResizable(True)
        self.insight_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.insight_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.insight_scroll.viewport().setStyleSheet("background: transparent;")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(container)
        rl.setContentsMargins(2, 0, 6, 8)
        rl.setSpacing(10)

        self.insight_card = HextechInteractiveCard(GOLD_PRIMARY, parent=container)
        cl = QVBoxLayout(self.insight_card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_title = QLabel("高分玩家通用理解与版本大局观", self.insight_card)
        hdr_title.setFont(display_font(13, bold=True, letter_spacing=0.6))
        hdr_title.setStyleSheet(f"border: none; background: transparent; color: {GOLD_CREAM};")
        self.insight_save_status_lbl = QLabel("", self.insight_card)
        self.insight_save_status_lbl.setFont(body_font(9, bold=True))
        self.insight_save_status_lbl.setStyleSheet(f"border: none; background: transparent; color: {CYAN_GLOW};")
        hdr_row.addWidget(hdr_title)
        hdr_row.addStretch(1)
        hdr_row.addWidget(self.insight_save_status_lbl)
        cl.addLayout(hdr_row)

        self.insight_empty_hint = QLabel(
            "点击左侧「+ 新建理解条目」，沉淀通用出装法则、装备联动、克制思路或常见误区",
            self.insight_card,
        )
        self.insight_empty_hint.setWordWrap(True)
        self.insight_empty_hint.setFont(body_font(10))
        self.insight_empty_hint.setStyleSheet(
            f"color: {TEXT_MUTED}; background: rgba(4, 17, 30, 180); "
            f"border: 1px dashed {GOLD_DARK}; border-radius: 2px; padding: 10px;"
        )
        cl.addWidget(self.insight_empty_hint)

        form_row = QHBoxLayout()
        form_row.setSpacing(10)

        title_lbl = QLabel("条目标题：", self.insight_card)
        title_lbl.setFont(body_font(10, bold=True))
        title_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        self.insight_title_edit = QLineEdit(self.insight_card)
        self.insight_title_edit.setPlaceholderText("例如：先攻/双穿何时优于传统第一件、26.24 软辅必出顺序...")
        self.insight_title_edit.setFixedHeight(32)
        self.insight_title_edit.textChanged.connect(self._on_insight_field_edited)

        cat_lbl = QLabel("分类：", self.insight_card)
        cat_lbl.setFont(body_font(10, bold=True))
        cat_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        self.insight_category_combo = QComboBox(self.insight_card)
        self.insight_category_combo.setFixedHeight(32)
        self.insight_category_combo.setMinimumWidth(190)
        for key, label in INSIGHT_CATEGORY_OPTIONS:
            self.insight_category_combo.addItem(label, key)
        self.insight_category_combo.currentIndexChanged.connect(self._on_insight_category_changed)

        form_row.addWidget(title_lbl)
        form_row.addWidget(self.insight_title_edit, 1)
        form_row.addWidget(cat_lbl)
        form_row.addWidget(self.insight_category_combo)
        cl.addLayout(form_row)

        # Related tags picker toolbar + chips area
        tag_hdr = QHBoxLayout()
        tag_hdr.setSpacing(6)
        rel_lbl = QLabel("关联标签（选填）：", self.insight_card)
        rel_lbl.setFont(body_font(10, bold=True))
        rel_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")

        self.insight_add_hero_btn = QPushButton("+ 关联英雄", self.insight_card)
        self.insight_add_hero_btn.setObjectName("InsightPickerBtn")
        self.insight_add_hero_btn.setFixedHeight(26)
        self.insight_add_hero_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.insight_add_hero_btn.clicked.connect(self._on_add_insight_hero)

        self.insight_add_item_btn = QPushButton("+ 关联装备", self.insight_card)
        self.insight_add_item_btn.setObjectName("InsightPickerBtn")
        self.insight_add_item_btn.setFixedHeight(26)
        self.insight_add_item_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.insight_add_item_btn.clicked.connect(self._on_add_insight_item)

        self.insight_add_augment_btn = QPushButton("+ 关联海克斯", self.insight_card)
        self.insight_add_augment_btn.setObjectName("InsightPickerBtn")
        self.insight_add_augment_btn.setFixedHeight(26)
        self.insight_add_augment_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.insight_add_augment_btn.clicked.connect(self._on_add_insight_augment)

        tag_hdr.addWidget(rel_lbl)
        tag_hdr.addWidget(self.insight_add_hero_btn)
        tag_hdr.addWidget(self.insight_add_item_btn)
        tag_hdr.addWidget(self.insight_add_augment_btn)
        tag_hdr.addStretch(1)
        cl.addLayout(tag_hdr)

        self._insight_chips_host = QWidget(self.insight_card)
        sp_chips = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sp_chips.setHeightForWidth(True)
        self._insight_chips_host.setSizePolicy(sp_chips)
        self._insight_chips_host.setStyleSheet("background: transparent;")
        self._insight_chips_flow = _ChipFlowLayout(self._insight_chips_host, margin=0, spacing=6)
        cl.addWidget(self._insight_chips_host)

        body_lbl = QLabel("高分理解正文论述（支持自动存盘）", self.insight_card)
        body_lbl.setFont(body_font(10, bold=True))
        body_lbl.setStyleSheet(f"color: {GOLD_PRIMARY}; background: transparent;")
        cl.addWidget(body_lbl)

        self.insight_content_edit = _InsightPlainTextEdit(self.insight_card)
        self.insight_content_edit.setObjectName("InsightContentEdit")
        self.insight_content_edit.setPlaceholderText(
            "可详细阐述：\n"
            "1. 某类装备/海克斯在高分对局中的真实优先级与顺位判断；\n"
            "2. 特定英雄组合或对局节奏下的出装思路与常见误区；\n"
            "3. 当前 26.24 大乱斗版本的环境变化与关键细节。"
        )
        self.insight_content_edit.setMinimumHeight(240)
        self.insight_content_edit.textChanged.connect(self._on_insight_field_edited)
        self.insight_content_edit.focus_lost.connect(self._flush_insight_edits)
        cl.addWidget(self.insight_content_edit, 1)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.insight_delete_btn = HextechActionButton("删除条目", variant="gold", height=32, parent=self.insight_card)
        self.insight_delete_btn.clicked.connect(self._on_delete_insight_clicked)
        self.insight_save_btn = HextechActionButton("保存条目", variant="cyan", height=32, parent=self.insight_card)
        self.insight_save_btn.clicked.connect(self._on_save_insight_clicked)
        action_row.addWidget(self.insight_delete_btn)
        action_row.addStretch(1)
        action_row.addWidget(self.insight_save_btn)
        cl.addLayout(action_row)

        rl.addWidget(self.insight_card, 1)
        self.insight_scroll.setWidget(container)
        lay.addWidget(self.insight_scroll, 1)
        self.pages.addWidget(page)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            BASE_OVERLAY_QSS
            + f"""
            QFrame#CalibratorTopBar {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(3, 12, 22, 245),
                    stop:1 rgba(1, 10, 19, 236)
                );
                border-bottom: 1px solid rgba(120, 90, 40, 175);
            }}
            QPushButton#CalibratorProfileBtn {{
                background-color: rgba(8, 20, 35, 225);
                border: 1px solid {GOLD_BRONZE};
                border-radius: 2px;
                padding: 2px 10px;
                color: {GOLD_CREAM};
            }}
            QPushButton#CalibratorProfileBtn:hover {{
                border: 1px solid {CYAN_GLOW};
                background-color: rgba(12, 32, 50, 238);
                color: #FFFFFF;
            }}
            QPushButton#FilterPillBtn, QPushButton#StatusPillBtn {{
                background-color: rgba(8, 18, 32, 205);
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                padding: 0px 4px;
                color: {TEXT_MUTED};
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#FilterPillBtn:hover, QPushButton#StatusPillBtn:hover {{
                border-color: {GOLD_PRIMARY};
                color: {GOLD_CREAM};
            }}
            QPushButton#FilterPillBtn:checked {{
                background-color: rgba(10, 200, 185, 48);
                border: 1px solid {CYAN_GLOW};
                color: {GOLD_CREAM};
                font-weight: bold;
            }}
            QPushButton#StatusPillBtn:checked {{
                background-color: rgba(200, 155, 60, 45);
                border: 1px solid {GOLD_METAL};
                color: {GOLD_CREAM};
                font-weight: bold;
            }}
            QPushButton#InsightPickerBtn {{
                background-color: {BG_SURFACE};
                border: 1px solid {CYAN_DEEP};
                border-radius: 2px;
                padding: 2px 10px;
                color: {GOLD_CREAM};
                font-size: 11px;
                font-weight: bold;
            }}
            QPushButton#InsightPickerBtn:hover {{
                border: 1px solid {CYAN_GLOW};
                background-color: #0B2436;
            }}
            QListWidget#CalibratorList {{
                background-color: rgba(1, 10, 19, 224);
                border: 1px solid {GOLD_DARK};
                border-radius: 2px;
                outline: 0;
                padding: 2px;
            }}
            QListWidget#CalibratorList::item {{
                padding: 7px 9px;
                border-bottom: 1px solid rgba(70, 55, 20, 75);
                color: {GOLD_CREAM};
            }}
            QListWidget#CalibratorList::item:hover {{
                background-color: rgba(18, 40, 62, 215);
            }}
            QListWidget#CalibratorList::item:selected {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 rgba(200, 170, 110, 58),
                    stop:1 rgba(12, 34, 54, 232)
                );
                border-left: 3px solid {GOLD_PRIMARY};
                color: #FFFFFF;
            }}
            QPlainTextEdit#InsightContentEdit {{
                background-color: {BG_OBSIDIAN};
                border: 1px solid {GOLD_BRONZE};
                border-radius: 2px;
                padding: 8px 10px;
                color: {GOLD_CREAM};
                font-size: 12px;
                selection-background-color: {CYAN_DEEP};
            }}
            QPlainTextEdit#InsightContentEdit:focus {{
                border: 1px solid {CYAN_GLOW};
            }}
            """
        )

    # ------------------------------------------------------------------
    # Signal wiring for SlotGridEditor and AdvicePanel
    # ------------------------------------------------------------------
    def _wire_slot_editor(self, target_type: str, editor: SlotGridEditor) -> None:
        editor.item_replace_requested.connect(
            lambda s_idx, pos, iid, tt=target_type: self._handle_slot_mutation(
                tt,
                lambda tid: self.store.replace_slot_item(tt, tid, s_idx, pos, iid),
            )
        )
        editor.item_add_parallel_requested.connect(
            lambda s_idx, iid, tt=target_type: self._handle_slot_mutation(
                tt,
                lambda tid: self.store.add_parallel_item(tt, tid, s_idx, iid),
            )
        )
        editor.item_remove_requested.connect(
            lambda s_idx, pos, tt=target_type: self._handle_slot_mutation(
                tt,
                lambda tid: self.store.remove_slot_item(tt, tid, s_idx, pos),
            )
        )
        editor.item_move_within_requested.connect(
            lambda s_idx, fp, tp, tt=target_type: self._handle_slot_mutation(
                tt,
                lambda tid: self.store.move_item_within_slot(tt, tid, s_idx, fp, tp),
            )
        )
        editor.slot_swap_requested.connect(
            lambda sa, sb, tt=target_type: self._handle_slot_mutation(
                tt,
                lambda tid: self.store.swap_slots(tt, tid, sa, sb),
            )
        )
        editor.force_toggle_requested.connect(
            lambda s_idx, pos, tt=target_type: self._handle_slot_mutation(
                tt,
                lambda tid: self.store.toggle_force_flag(tt, tid, s_idx, pos),
            )
        )
        editor.search_performed.connect(
            lambda q, cnt, tt=target_type: self._log_picker_search(tt, "item_picker", q, cnt)
        )

    def _wire_advice_panel(self, target_type: str, panel: AdvicePanel) -> None:
        panel.confirm_as_is_clicked.connect(
            lambda tt=target_type: self._handle_advice_mutation(
                tt,
                lambda tid: self.store.mark_confirmed_as_is(tt, tid),
                reload_slots=False,
            )
        )
        panel.reset_default_clicked.connect(
            lambda tt=target_type: self._handle_advice_mutation(
                tt,
                lambda tid: self.store.reset_target_to_baseline(tt, tid),
                reload_slots=True,
            )
        )
        panel.condition_tags_changed.connect(
            lambda tags, tt=target_type: self._handle_advice_mutation(
                tt,
                lambda tid: self.store.update_advice(tt, tid, condition_tags=tags),
                reload_slots=False,
            )
        )
        panel.advice_text_changed.connect(
            lambda txt, tt=target_type: self._handle_advice_mutation(
                tt,
                lambda tid: self.store.update_advice(tt, tid, advice_text=txt),
                reload_slots=False,
            )
        )
        panel.trap_items_changed.connect(
            lambda traps, tt=target_type: self._handle_advice_mutation(
                tt,
                lambda tid: self.store.set_trap_items(tt, tid, traps),
                reload_slots=False,
            )
        )
        panel.search_performed.connect(
            lambda q, cnt, tt=target_type: self._log_picker_search(tt, "trap_item_picker", q, cnt)
        )

    def _active_target_id(self, target_type: str) -> str:
        return self._current_special_id if target_type == "special_augment" else self._current_hero_id

    def _log_picker_search(self, target_type: str, scope: str, query: str, count: int) -> None:
        self.store.record_search(
            scope,
            query,
            count,
            target_type=target_type,
            target_id=self._active_target_id(target_type),
        )

    def _handle_slot_mutation(
        self,
        target_type: str,
        mutator: Callable[[str], CalibrationEntry],
    ) -> None:
        target_id = self._active_target_id(target_type)
        if not target_id:
            return
        panel = self.special_advice_panel if target_type == "special_augment" else self.hero_advice_panel
        panel.flush_pending_text()
        try:
            entry = mutator(target_id)
        except (ValueError, IndexError, KeyError):
            entry = self.store.get_or_init_entry(target_type, target_id)
        self._sync_target_widgets(target_type, target_id, entry, reload_slots=True)

    def _handle_advice_mutation(
        self,
        target_type: str,
        mutator: Callable[[str], CalibrationEntry],
        *,
        reload_slots: bool,
    ) -> None:
        target_id = self._active_target_id(target_type)
        if not target_id:
            return
        entry = mutator(target_id)
        self._sync_target_widgets(target_type, target_id, entry, reload_slots=reload_slots)

    def _sync_target_widgets(
        self,
        target_type: str,
        target_id: str,
        entry: CalibrationEntry,
        *,
        reload_slots: bool,
    ) -> None:
        if target_type == "special_augment":
            rec = self.baseline.special_by_id.get(target_id)
            if rec is None:
                return
            if reload_slots:
                self.special_slot_editor.load_slots(entry.calibrated_slots)
            self.special_advice_panel.load_entry(rec, entry)
            item = self._special_item_by_id.get(target_id)
            if item is not None:
                self._apply_special_item_presentation(item, rec, entry.status)
        else:
            rec = self.baseline.hero_by_id.get(target_id)
            if rec is None:
                return
            if reload_slots:
                self.hero_slot_editor.load_slots(entry.calibrated_slots)
            self.hero_advice_panel.load_entry(rec, entry)
            item = self._hero_item_by_id.get(target_id)
            if item is not None:
                self._apply_hero_item_presentation(item, rec, entry.status)
        self._refresh_progress()

    # ------------------------------------------------------------------
    # Header actions: navigation, profile, progress, export
    # ------------------------------------------------------------------
    def _entry_status(self, target_type: str, target_id: str) -> str:
        entries = (
            self.store.state.special_entries
            if target_type == "special_augment"
            else self.store.state.hero_entries
        )
        ent = entries.get(target_id)
        return ent.status if ent is not None else "unseen"

    def _refresh_profile_button(self) -> None:
        prof = self.store.state.expert_profile
        parts = [p for p in (prof.nickname, prof.server, prof.rank_tier) if p]
        if parts:
            full_text = f"{prof.nickname or '未填昵称'} · {prof.server or '未填大区'} · {prof.rank_tier or '未填段位'}"
        else:
            full_text = "校准人：昵称 · 大区 · 段位"
        fm = QFontMetrics(self.profile_btn.font())
        elided = fm.elidedText(full_text, Qt.TextElideMode.ElideRight, 190)
        self.profile_btn.setText(elided)
        tip_lines = [
            f"昵称：{prof.nickname or '未填写'}",
            f"大区：{prof.server or '未填写'}",
            f"段位：{prof.rank_tier or '未填写'}",
        ]
        if prof.notes:
            tip_lines.append(f"备注：{prof.notes}")
        tip_lines.append("点击编辑校准人档案")
        self.profile_btn.setToolTip("\n".join(tip_lines))

    def _refresh_progress(self) -> None:
        stats = self.store.get_progress_stats()
        self.progress_lbl.setText(
            f"流派 {stats['special_touched']}/{stats['special_total']} · "
            f"英雄 {stats['hero_touched']}/{stats['hero_total']} · "
            f"理解 {stats['global_insights_count']}"
        )

    def _open_profile_dialog(self) -> None:
        dlg = _ExpertProfileDialog(self.store.state.expert_profile, self)
        if dlg.exec() == int(QDialog.DialogCode.Accepted):
            self.store.update_expert_profile(dlg.profile())
            self._refresh_profile_button()

    def switch_page(self, index: int) -> None:
        """Switch between Sheet 1 (0), Sheet 2 (1), and Sheet 3 (2) with dwell & text flush."""
        if index < 0 or index >= self.pages.count():
            return
        if index == self._current_page_index:
            return
        self.flush_all_pending()
        self._commit_dwell()

        self._current_page_index = index
        self.pages.setCurrentIndex(index)
        for i, btn in enumerate(self.nav_btns):
            btn.set_active(i == index)

        if index == 0 and self._current_special_id:
            self.store.record_open_target("special_augment", self._current_special_id)
            self._begin_dwell("special_augment", self._current_special_id)
        elif index == 1 and self._current_hero_id:
            self.store.record_open_target("hero", self._current_hero_id)
            self._begin_dwell("hero", self._current_hero_id)

    def export_to_path(self, out_path: Path) -> Path:
        """Flush all pending text/dwell edits and export SHA-256 verified feedback .zip."""
        self.flush_all_pending()
        self._commit_dwell()
        saved = self.store.export_feedback_zip(Path(out_path))
        if self._current_page_index == 0 and self._current_special_id:
            self._begin_dwell("special_augment", self._current_special_id)
        elif self._current_page_index == 1 and self._current_hero_id:
            self._begin_dwell("hero", self._current_hero_id)
        return saved

    def _on_export_clicked(self) -> None:
        prof = self.store.state.expert_profile
        nick_slug = "".join(
            ch for ch in (prof.nickname or "expert") if ch.isalnum() or "\u4e00" <= ch <= "\u9fff"
        )[:16] or "expert"
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        default_path = self.store.workspace_dir / f"hex_calibration_{self.baseline.patch}_{nick_slug}_{stamp}.zip"
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "导出校准反馈包 (.zip)",
            str(default_path),
            "ZIP 压缩包 (*.zip)",
        )
        if not chosen:
            return
        try:
            saved = self.export_to_path(Path(chosen))
        except OSError as exc:
            QMessageBox.warning(
                self,
                "导出失败",
                f"无法写入目标路径，请换一个可写目录重试。\n\n错误详情：{exc}",
            )
            return
        dlg = _ExportSuccessDialog(saved, self.store.get_progress_stats(), self)
        dlg.exec()

    # ------------------------------------------------------------------
    # Dwell time & edit flushing
    # ------------------------------------------------------------------
    def _begin_dwell(self, target_type: str, target_id: str) -> None:
        self._active_dwell_target = (target_type, target_id)
        self._active_dwell_started_mono = time.monotonic()

    def _commit_dwell(self) -> None:
        if self._active_dwell_target is None or self._active_dwell_started_mono is None:
            return
        tt, tid = self._active_dwell_target
        elapsed = time.monotonic() - self._active_dwell_started_mono
        self._active_dwell_target = None
        self._active_dwell_started_mono = None
        if elapsed > 0.0:
            ms = max(1, int(round(elapsed * 1000.0)))
            self.store.record_dwell(tt, tid, ms)

    def flush_all_pending(self) -> None:
        """Flush buffered text edits across AdvicePanels and Sheet 3 Insight editor."""
        self.special_advice_panel.flush_pending_text()
        self.hero_advice_panel.flush_pending_text()
        self._flush_insight_edits()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._special_search_log_timer.stop()
        self._hero_search_log_timer.stop()
        self.flush_all_pending()
        self._commit_dwell()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Sheet 1: Special Augments
    # ------------------------------------------------------------------
    def _apply_special_item_presentation(
        self,
        item: QListWidgetItem,
        rec: BaselineRecord,
        status: str,
    ) -> None:
        prefix = _STATUS_PREFIX.get(status, "[·]")
        r_label = RARITY_COLORS.get(rec.rarity, (GOLD_PRIMARY, ""))[1]
        r_tag = f"[{r_label}] " if r_label else ""
        alias_s = f" ({'/'.join(rec.aliases[:2])})" if rec.aliases else ""
        item.setText(f"{prefix} {r_tag}{rec.name}{alias_s}")
        if status in ("tweaked", "rewritten"):
            item.setForeground(QColor("#FDE68A"))
        elif status == "confirmed":
            item.setForeground(QColor("#7CF8EE"))
        else:
            item.setForeground(QColor(GOLD_CREAM))
        item.setToolTip(f"{rec.name} ({r_label or '流派'}) · 状态：{_STATUS_ZH.get(status, status)}")

    def _on_special_search_changed(self, _text: str) -> None:
        self._special_search_log_timer.start()
        self._populate_special_list(select_first=True)

    def _log_special_search(self) -> None:
        q = self.special_search.text().strip()
        if q:
            self.store.record_search("special_list", q, len(self._filtered_special))

    def _set_special_category(self, category: str) -> None:
        if self._special_category == category:
            return
        self._special_category = category
        self._populate_special_list(select_first=True)

    def _set_special_status_filter(self, status_key: str) -> None:
        if self._special_status_filter == status_key:
            return
        self._special_status_filter = status_key
        self._populate_special_list(select_first=True)

    def _populate_special_list(self, *, select_first: bool = False) -> None:
        prev_id = self._current_special_id
        q = self.special_search.text().strip()

        self._filtered_special = [
            rec
            for rec in self.baseline.special_records
            if _matches_special_category(rec, self._special_category)
            and _matches_special_search(rec, q)
            and _matches_status_filter(
                self._entry_status("special_augment", rec.target_id),
                self._special_status_filter,
            )
        ]

        self.special_list.blockSignals(True)
        self.special_list.clear()
        self._special_item_by_id.clear()
        target_row = -1
        for idx, rec in enumerate(self._filtered_special):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, rec.target_id)
            st = self._entry_status("special_augment", rec.target_id)
            self._apply_special_item_presentation(item, rec, st)
            self.special_list.addItem(item)
            self._special_item_by_id[rec.target_id] = item
            if prev_id and rec.target_id == prev_id:
                target_row = idx

        if self._filtered_special:
            if target_row < 0 and select_first:
                target_row = 0
            if target_row >= 0:
                self.special_list.setCurrentRow(target_row)
        self.special_list.blockSignals(False)

        if self._filtered_special and target_row >= 0:
            rec = self._filtered_special[target_row]
            if rec.target_id != prev_id:
                if prev_id:
                    self.special_advice_panel.flush_pending_text()
                    if self._current_page_index == 0:
                        self._commit_dwell()
                self._activate_special_record(rec, log_open=(self._current_page_index == 0))
        else:
            if prev_id:
                self.special_advice_panel.flush_pending_text()
                if self._current_page_index == 0:
                    self._commit_dwell()
            self._current_special_id = ""
            self.sp_title_lbl.setText("未找到匹配的特殊流派")
            self.sp_sub_lbl.setText("请尝试清空搜索词或切换分类 / 状态筛选")
            self.sp_mech_lbl.setText("")
            self.special_slot_editor.setEnabled(False)
            self.special_advice_panel.setEnabled(False)

    def _on_special_row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._filtered_special):
            return
        self.special_advice_panel.flush_pending_text()
        if self._current_page_index == 0:
            self._commit_dwell()
        self._activate_special_record(self._filtered_special[row], log_open=(self._current_page_index == 0))

    def _activate_special_record(self, rec: BaselineRecord, *, log_open: bool) -> None:
        self._current_special_id = rec.target_id
        self.special_slot_editor.setEnabled(True)
        self.special_advice_panel.setEnabled(True)

        entry = (
            self.store.record_open_target("special_augment", rec.target_id)
            if log_open
            else self.store.get_or_init_entry("special_augment", rec.target_id)
        )
        r_label = RARITY_COLORS.get(rec.rarity, (GOLD_PRIMARY, ""))[1]
        self.sp_title_lbl.setText(f"{rec.name}  [{r_label}]" if r_label else rec.name)

        sub_parts = [f"定位：{rec.subtitle or '特殊流派'}"]
        if rec.aliases:
            sub_parts.append(f"俗称：{' / '.join(rec.aliases)}")
        if rec.extra_meta.get("transformative"):
            sub_parts.append("⚡ 触发自动允许变阵")
        if rec.extra_meta.get("allow_off_profile"):
            sub_parts.append("支持跨系出装豁免")
        shifts = str(rec.extra_meta.get("shifts_profile") or "").strip()
        if shifts:
            sub_parts.append(f"定位切至 {shifts}")
        self.sp_sub_lbl.setText("  |  ".join(sub_parts))
        self.sp_mech_lbl.setText(f"机制：{rec.mechanic or '暂无补充机制说明'}")

        self.special_slot_editor.load_slots(entry.calibrated_slots)
        self.special_advice_panel.load_entry(rec, entry)
        if log_open:
            self._begin_dwell("special_augment", rec.target_id)

    # ------------------------------------------------------------------
    # Sheet 2: Heroes
    # ------------------------------------------------------------------
    def _apply_hero_item_presentation(
        self,
        item: QListWidgetItem,
        rec: BaselineRecord,
        status: str,
    ) -> None:
        prefix = _STATUS_PREFIX.get(status, "[·]")
        sub = f" · {rec.subtitle}" if rec.subtitle else ""
        item.setText(f"{prefix} {rec.name}{sub}")
        if status in ("tweaked", "rewritten"):
            item.setForeground(QColor("#FDE68A"))
        elif status == "confirmed":
            item.setForeground(QColor("#7CF8EE"))
        else:
            item.setForeground(QColor(GOLD_CREAM))
        item.setToolTip(f"{rec.name}{sub} · 状态：{_STATUS_ZH.get(status, status)}")

    def _on_hero_search_changed(self, _text: str) -> None:
        self._hero_search_log_timer.start()
        self._populate_hero_list(select_first=True, log_open=(self._current_page_index == 1))

    def _log_hero_search(self) -> None:
        q = self.hero_search.text().strip()
        if q:
            self.store.record_search("hero_list", q, len(self._filtered_heroes))

    def _set_hero_status_filter(self, status_key: str) -> None:
        if self._hero_status_filter == status_key:
            return
        self._hero_status_filter = status_key
        self._populate_hero_list(select_first=True, log_open=(self._current_page_index == 1))

    def _populate_hero_list(self, *, select_first: bool = False, log_open: bool = True) -> None:
        prev_id = self._current_hero_id
        q = self.hero_search.text().strip()

        self._filtered_heroes = [
            rec
            for rec in self.baseline.hero_records
            if _matches_hero_search(rec, q)
            and _matches_status_filter(
                self._entry_status("hero", rec.target_id),
                self._hero_status_filter,
            )
        ]

        self.hero_list.blockSignals(True)
        self.hero_list.clear()
        self._hero_item_by_id.clear()
        target_row = -1
        for idx, rec in enumerate(self._filtered_heroes):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, rec.target_id)
            st = self._entry_status("hero", rec.target_id)
            self._apply_hero_item_presentation(item, rec, st)
            self.hero_list.addItem(item)
            self._hero_item_by_id[rec.target_id] = item
            if prev_id and rec.target_id == prev_id:
                target_row = idx

        if self._filtered_heroes:
            if target_row < 0 and select_first:
                target_row = 0
            if target_row >= 0:
                self.hero_list.setCurrentRow(target_row)
        self.hero_list.blockSignals(False)

        if self._filtered_heroes and target_row >= 0:
            rec = self._filtered_heroes[target_row]
            if rec.target_id != prev_id:
                if prev_id:
                    self.hero_advice_panel.flush_pending_text()
                    if self._current_page_index == 1:
                        self._commit_dwell()
                self._activate_hero_record(rec, log_open=log_open)
        else:
            if prev_id:
                self.hero_advice_panel.flush_pending_text()
                if self._current_page_index == 1:
                    self._commit_dwell()
            self._current_hero_id = ""
            self.hr_title_lbl.setText("未找到匹配英雄")
            self.hr_sub_lbl.setText("请尝试清空搜索词或切换状态筛选")
            self.hero_slot_editor.setEnabled(False)
            self.hero_advice_panel.setEnabled(False)

    def _on_hero_row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._filtered_heroes):
            return
        self.hero_advice_panel.flush_pending_text()
        if self._current_page_index == 1:
            self._commit_dwell()
        self._activate_hero_record(self._filtered_heroes[row], log_open=(self._current_page_index == 1))

    def _activate_hero_record(self, rec: BaselineRecord, *, log_open: bool) -> None:
        self._current_hero_id = rec.target_id
        self.hero_slot_editor.setEnabled(True)
        self.hero_advice_panel.setEnabled(True)

        entry = (
            self.store.record_open_target("hero", rec.target_id)
            if log_open
            else self.store.get_or_init_entry("hero", rec.target_id)
        )
        title = f"{rec.name} · {rec.subtitle}" if rec.subtitle else rec.name
        self.hr_title_lbl.setText(title)

        sub_parts = [f"招牌定位：{rec.category or '常规通用'}"]
        roles = [str(r) for r in (rec.extra_meta.get("roles") or ()) if str(r).strip()]
        if roles:
            sub_parts.append(f"职业标签：{' / '.join(roles)}")
        extra_aliases = [a for a in rec.aliases if a != rec.subtitle]
        if extra_aliases:
            sub_parts.append(f"别名：{' / '.join(extra_aliases[:3])}")
        self.hr_sub_lbl.setText("  |  ".join(sub_parts))

        self.hero_slot_editor.load_slots(entry.calibrated_slots)
        self.hero_advice_panel.load_entry(rec, entry)
        if log_open:
            self._begin_dwell("hero", rec.target_id)

    # ------------------------------------------------------------------
    # Sheet 3: High-ELO Global Insights
    # ------------------------------------------------------------------
    def _set_insight_form_enabled(self, enabled: bool) -> None:
        self.insight_empty_hint.setVisible(not enabled)
        self.insight_title_edit.setEnabled(enabled)
        self.insight_category_combo.setEnabled(enabled)
        self.insight_add_hero_btn.setEnabled(enabled)
        self.insight_add_item_btn.setEnabled(enabled)
        self.insight_add_augment_btn.setEnabled(enabled)
        self.insight_content_edit.setEnabled(enabled)
        self.insight_save_btn.setEnabled(enabled)
        self.insight_delete_btn.setEnabled(enabled)

    def _refresh_insight_list(self, *, select_id: str | None = None) -> None:
        cat_filter = str(self.insight_filter_combo.currentData() or "all")
        insights = [
            g
            for g in self.store.state.global_insights
            if cat_filter == "all" or g.category == cat_filter
        ]

        target_id = select_id if select_id is not None else self._current_insight_id
        self.insight_list.blockSignals(True)
        self.insight_list.clear()
        target_row = -1
        for idx, g in enumerate(insights):
            cat_lbl = _INSIGHT_CAT_LABELS.get(g.category, g.category)
            item = QListWidgetItem(f"[{cat_lbl}] {g.title or '(无标题)'}")
            item.setData(Qt.ItemDataRole.UserRole, g.insight_id)
            self.insight_list.addItem(item)
            if target_id and g.insight_id == target_id:
                target_row = idx

        if insights and target_row < 0:
            target_row = 0
        if target_row >= 0:
            self.insight_list.setCurrentRow(target_row)
        self.insight_list.blockSignals(False)

        if insights and target_row >= 0:
            chosen_id = str(self.insight_list.item(target_row).data(Qt.ItemDataRole.UserRole))
            chosen = next((g for g in insights if g.insight_id == chosen_id), None)
            if chosen is not None:
                self._load_insight_into_form(chosen)
                return

        self._current_insight_id = None
        self._load_empty_insight_form()

    def _load_empty_insight_form(self) -> None:
        self._loading_insight = True
        try:
            self._insight_save_timer.stop()
            self._insight_dirty = False
            self.insight_title_edit.setText("")
            self.insight_category_combo.setCurrentIndex(0)
            self.insight_content_edit.setPlainText("")
            self._insight_hero_ids = []
            self._insight_item_ids = []
            self._insight_augment_ids = []
            self._rebuild_insight_chips()
            self.insight_save_status_lbl.setText("")
            self._set_insight_form_enabled(False)
        finally:
            self._loading_insight = False

    def _load_insight_into_form(self, g: GlobalInsightEntry) -> None:
        self._loading_insight = True
        try:
            self._insight_save_timer.stop()
            self._insight_dirty = False
            self._current_insight_id = g.insight_id
            self._set_insight_form_enabled(True)
            self.insight_title_edit.setText(g.title)
            idx = self.insight_category_combo.findData(g.category)
            self.insight_category_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.insight_content_edit.setPlainText(g.content)
            self._insight_hero_ids = list(g.related_hero_ids)
            self._insight_item_ids = list(g.related_item_ids)
            self._insight_augment_ids = list(g.related_augment_ids)
            self._rebuild_insight_chips()
            self.insight_save_status_lbl.setText("已同步")
        finally:
            self._loading_insight = False

    def _on_insight_filter_changed(self, _index: int) -> None:
        self._flush_insight_edits()
        self._refresh_insight_list(select_id=self._current_insight_id)

    def _on_insight_row_changed(self, row: int) -> None:
        if row < 0:
            return
        item = self.insight_list.item(row)
        if item is None:
            return
        new_id = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not new_id or new_id == self._current_insight_id:
            return
        self._flush_insight_edits()
        target = next((g for g in self.store.state.global_insights if g.insight_id == new_id), None)
        if target is not None:
            self._load_insight_into_form(target)

    def _on_new_insight_clicked(self) -> None:
        self._flush_insight_edits()
        cat_filter = str(self.insight_filter_combo.currentData() or "all")
        default_cat = cat_filter if cat_filter != "all" else "general_meta"
        created = self.store.upsert_global_insight(
            category=default_cat,
            title="未命名高分理解",
            content="",
        )
        self._refresh_insight_list(select_id=created.insight_id)
        self._refresh_progress()
        self.insight_title_edit.setFocus()
        self.insight_title_edit.selectAll()

    def _on_insight_field_edited(self) -> None:
        if self._loading_insight or self._current_insight_id is None:
            return
        self._insight_dirty = True
        self.insight_save_status_lbl.setText("编辑中...")
        self._insight_save_timer.start()

    def _on_insight_category_changed(self, _index: int) -> None:
        if self._loading_insight or self._current_insight_id is None:
            return
        self._insight_dirty = True
        self._flush_insight_edits()

    def _flush_insight_edits(self) -> None:
        if self._insight_save_timer.isActive():
            self._insight_save_timer.stop()
        if self._loading_insight or self._current_insight_id is None:
            return
        if not self._insight_dirty:
            return
        self._save_current_insight()

    def _save_current_insight(self) -> None:
        if self._current_insight_id is None:
            return
        cat = str(self.insight_category_combo.currentData() or "general_meta")
        title = self.insight_title_edit.text().strip()
        content = self.insight_content_edit.toPlainText().strip()
        saved = self.store.upsert_global_insight(
            insight_id=self._current_insight_id,
            category=cat,
            title=title,
            content=content,
            related_hero_ids=list(self._insight_hero_ids),
            related_item_ids=list(self._insight_item_ids),
            related_augment_ids=list(self._insight_augment_ids),
        )
        self._insight_dirty = False
        self.insight_save_status_lbl.setText("已自动保存")
        self._refresh_progress()

        cat_filter = str(self.insight_filter_combo.currentData() or "all")
        if cat_filter != "all" and saved.category != cat_filter:
            self._refresh_insight_list(select_id=None)
            return
        for idx in range(self.insight_list.count()):
            it = self.insight_list.item(idx)
            if it is not None and str(it.data(Qt.ItemDataRole.UserRole)) == saved.insight_id:
                cat_lbl = _INSIGHT_CAT_LABELS.get(saved.category, saved.category)
                it.setText(f"[{cat_lbl}] {saved.title or '(无标题)'}")
                break

    def _on_save_insight_clicked(self) -> None:
        self._insight_save_timer.stop()
        if self._current_insight_id is None:
            return
        self._save_current_insight()
        self.insight_save_status_lbl.setText("已保存")

    def _on_delete_insight_clicked(self) -> None:
        self._insight_save_timer.stop()
        self._insight_dirty = False
        if not self._current_insight_id:
            return
        self.store.delete_global_insight(self._current_insight_id)
        self._current_insight_id = None
        self._refresh_insight_list(select_id=None)
        self._refresh_progress()

    def _on_add_insight_hero(self) -> None:
        if self._current_insight_id is None:
            return
        dlg = _EntityPickerDialog(
            self.baseline.hero_records,
            title="选择关联英雄",
            placeholder="搜索英雄中文名 / 称号 / 拼音首字母...",
            matcher=_matches_hero_search,
            exclude_ids=set(self._insight_hero_ids),
            parent=self,
        )
        if dlg.exec() == int(QDialog.DialogCode.Accepted):
            hid = dlg.selected_id()
            if hid and hid not in self._insight_hero_ids:
                self._insight_hero_ids.append(hid)
                self._rebuild_insight_chips()
                self._save_current_insight()

    def _on_add_insight_item(self) -> None:
        if self._current_insight_id is None:
            return
        dlg = ItemPickerDialog(
            self.baseline.item_catalog,
            self,
            title="选择关联装备",
            exclude_ids=set(self._insight_item_ids),
            on_search=lambda q, cnt: self.store.record_search("insight_item_picker", q, cnt),
        )
        if dlg.exec() == int(QDialog.DialogCode.Accepted):
            iid = dlg.selected_item_id()
            if iid and iid not in self._insight_item_ids:
                self._insight_item_ids.append(iid)
                self._rebuild_insight_chips()
                self._save_current_insight()

    def _on_add_insight_augment(self) -> None:
        if self._current_insight_id is None:
            return
        dlg = _EntityPickerDialog(
            self.baseline.special_records,
            title="选择关联特殊海克斯",
            placeholder="搜索海克斯名称 / 俗称 / 拼音...",
            matcher=_matches_special_search,
            exclude_ids=set(self._insight_augment_ids),
            parent=self,
        )
        if dlg.exec() == int(QDialog.DialogCode.Accepted):
            aid = dlg.selected_id()
            if aid and aid not in self._insight_augment_ids:
                self._insight_augment_ids.append(aid)
                self._rebuild_insight_chips()
                self._save_current_insight()

    def _remove_insight_tag(self, kind: str, entity_id: str) -> None:
        if kind == "hero":
            self._insight_hero_ids = [x for x in self._insight_hero_ids if x != entity_id]
        elif kind == "item":
            self._insight_item_ids = [x for x in self._insight_item_ids if x != entity_id]
        elif kind == "augment":
            self._insight_augment_ids = [x for x in self._insight_augment_ids if x != entity_id]
        self._rebuild_insight_chips()
        self._save_current_insight()

    def _rebuild_insight_chips(self) -> None:
        for w in self._insight_chip_widgets:
            self._insight_chips_flow.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._insight_chip_widgets.clear()

        for hid in self._insight_hero_ids:
            rec = self.baseline.hero_by_id.get(hid)
            label = rec.name if rec is not None else f"英雄#{hid}"
            chip = self._make_tag_chip("hero", hid, f"英雄：{label}", border_color=GOLD_METAL)
            self._insight_chips_flow.addWidget(chip)
            self._insight_chip_widgets.append(chip)

        for iid in self._insight_item_ids:
            name = self.baseline.item_catalog.display_name(iid)
            pm = render_item_icon_pixmap(self.baseline.item_catalog.get(iid), name, 18)
            chip = self._make_tag_chip("item", iid, name, icon_pm=pm, border_color=CYAN_MID)
            self._insight_chips_flow.addWidget(chip)
            self._insight_chip_widgets.append(chip)

        for aid in self._insight_augment_ids:
            rec = self.baseline.special_by_id.get(aid)
            label = rec.name if rec is not None else f"海克斯#{aid}"
            chip = self._make_tag_chip("augment", aid, f"海克斯：{label}", border_color="#A855F7")
            self._insight_chips_flow.addWidget(chip)
            self._insight_chip_widgets.append(chip)

        self._insight_chips_flow.invalidate()
        self._insight_chips_host.updateGeometry()

    def _make_tag_chip(
        self,
        kind: str,
        entity_id: str,
        label: str,
        *,
        icon_pm: QPixmap | None = None,
        border_color: str,
    ) -> QFrame:
        chip = QFrame(self._insight_chips_host)
        chip.setObjectName("InsightTagChip")
        chip.setFixedHeight(26)
        chip.setStyleSheet(
            f"QFrame#InsightTagChip {{ background-color: {BG_ELEVATED}; "
            f"border: 1px solid {border_color}; border-radius: 2px; }}"
        )
        hl = QHBoxLayout(chip)
        hl.setContentsMargins(5, 2, 5, 2)
        hl.setSpacing(5)
        if icon_pm is not None and not icon_pm.isNull():
            ico = QLabel(chip)
            ico.setFixedSize(18, 18)
            ico.setPixmap(icon_pm)
            ico.setStyleSheet("background: transparent;")
            hl.addWidget(ico)

        txt = QLabel(label, chip)
        txt.setFont(body_font(9, bold=True))
        txt.setStyleSheet(f"color: {GOLD_CREAM}; background: transparent;")
        hl.addWidget(txt)

        rm = QPushButton("×", chip)
        rm.setFixedSize(16, 16)
        rm.setCursor(Qt.CursorShape.PointingHandCursor)
        rm.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #FCA5A5; "
            "font-weight: bold; padding: 0px; }"
            "QPushButton:hover { color: #FFFFFF; }"
        )
        rm.clicked.connect(lambda _checked=False, k=kind, eid=entity_id: self._remove_insight_tag(k, eid))
        hl.addWidget(rm)
        return chip

    # ------------------------------------------------------------------
    # Smoke / DPI layout diagnostics
    # ------------------------------------------------------------------
    def check_header_buttons_unclipped(self) -> tuple[bool, list[str]]:
        """Verify topbar primary buttons fit within parent bounds without clipping."""
        issues: list[str] = []
        QApplication.processEvents()
        tb_rect = self.topbar.rect()
        for btn in (*self.nav_btns, self.export_btn):
            if not btn.isVisible():
                issues.append(f"Button {btn.text()!r} is not visible")
                continue
            top_left = btn.mapTo(self.topbar, QPoint(0, 0))
            bot_right = btn.mapTo(self.topbar, QPoint(btn.width(), btn.height()))
            if top_left.x() < 0 or top_left.y() < 0:
                issues.append(f"Button {btn.text()!r} clipped at top-left {top_left.x()},{top_left.y()}")
            if bot_right.x() > tb_rect.width() + 1 or bot_right.y() > tb_rect.height() + 1:
                issues.append(
                    f"Button {btn.text()!r} overflows topbar ({bot_right.x()},{bot_right.y()} vs {tb_rect.width()},{tb_rect.height()})"
                )
        if not self.profile_btn.isVisible():
            issues.append("Profile button is not visible")
        return (len(issues) == 0), issues

    def current_special_id(self) -> str:
        return self._current_special_id

    def current_hero_id(self) -> str:
        return self._current_hero_id

    def current_insight_id(self) -> str | None:
        return self._current_insight_id
