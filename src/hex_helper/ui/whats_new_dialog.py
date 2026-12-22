"""Hextech-themed post-update What's New dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from hex_helper.ui.hextech_widgets import HextechActionButton
from hex_helper.ui.theme import display_font, load_app_icon


def _split_note_lines(changelog: str) -> list[str]:
    out: list[str] = []
    for raw in str(changelog or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("- ", "• ", "· ")):
            line = line[2:].strip()
        if line:
            out.append(line)
    return out


class WhatsNewDialog(QDialog):
    """Display release notes for the current version using Hextech dark-blue/gold styling."""

    def __init__(
        self,
        version: str,
        changelog: str,
        *,
        title: str = "",
        important_notice: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        ver = str(version or "").strip()
        header_text = (title or "").strip() or (f"HexHelper v{ver} 更新公告" if ver else "HexHelper 更新公告")
        self.setWindowTitle(header_text)
        self.setWindowIcon(load_app_icon())
        self.setModal(True)
        self.setMinimumWidth(480)
        self.resize(540, 490)
        self.setStyleSheet(
            """
            QDialog {
                background: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 #091428,
                    stop:1 #040E1A
                );
                color: #F0E6D2;
            }
            QScrollArea {
                background-color: #040E1A;
                border: 1px solid #463714;
                border-radius: 2px;
            }
            QScrollBar:vertical {
                background: #040E1A;
                width: 6px;
                margin: 2px 1px 2px 0;
            }
            QScrollBar::handle:vertical {
                background: #785A28;
                border-radius: 3px;
                min-height: 24px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        hdr = QLabel(header_text)
        hdr.setTextFormat(Qt.TextFormat.PlainText)
        hdr.setFont(display_font(14, bold=True, letter_spacing=1.0))
        hdr.setStyleSheet("color: #C8AA6E; background: transparent; border: none;")
        root.addWidget(hdr)

        sub = QLabel(f"当前已升级至 v{ver} · 主要更新内容如下：" if ver else "当前版本主要更新内容如下：")
        sub.setTextFormat(Qt.TextFormat.PlainText)
        sub.setStyleSheet("color: #0AC8B9; font-size: 11px; background: transparent; border: none;")
        root.addWidget(sub)

        notice_txt = str(important_notice or "").strip()
        self.important_notice_lbl: QLabel | None = None
        if notice_txt:
            notice_box = QFrame()
            notice_box.setStyleSheet(
                "QFrame { background-color: rgba(120, 74, 18, 120); border: 1px solid #C8AA6E; "
                "border-left: 3px solid #FBBF24; border-radius: 2px; }"
            )
            nl = QVBoxLayout(notice_box)
            nl.setContentsMargins(12, 10, 12, 10)
            nl.setSpacing(4)
            nh = QLabel("重要服务公告")
            nh.setTextFormat(Qt.TextFormat.PlainText)
            nh.setStyleSheet("color: #FDE68A; font-size: 11px; font-weight: bold; background: transparent; border: none;")
            nb = QLabel(notice_txt)
            nb.setTextFormat(Qt.TextFormat.PlainText)
            nb.setWordWrap(True)
            nb.setStyleSheet("color: #F0E6D2; font-size: 12px; font-weight: bold; background: transparent; border: none;")
            nl.addWidget(nh)
            nl.addWidget(nb)
            root.addWidget(notice_box)
            self.important_notice_lbl = nb

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QFrame()
        content.setStyleSheet("QFrame { background-color: #040E1A; border: none; }")
        c_lay = QVBoxLayout(content)
        c_lay.setContentsMargins(14, 12, 14, 12)
        c_lay.setSpacing(8)

        lines = _split_note_lines(changelog) or ["包含体验优化、数据更新与稳定性修复。"]
        for line in lines:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            bullet = QLabel("◈")
            bullet.setStyleSheet("color: #0AC8B9; font-size: 11px; background: transparent; border: none;")
            bullet.setFixedWidth(12)
            bullet.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
            lbl = QLabel(line)
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #F0E6D2; font-size: 12px; background: transparent; border: none;")
            row.addWidget(bullet)
            row.addWidget(lbl, 1)
            c_lay.addLayout(row)
        c_lay.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.ok_btn = HextechActionButton("知道了", variant="gold", height=32)
        self.ok_btn.setMinimumWidth(112)
        self.ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.ok_btn)
        root.addLayout(btn_row)
