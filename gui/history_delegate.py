# -*- coding: utf-8 -*-
"""Primer 任务列表行：文档图标 + 标题/元信息 + 状态徽章。"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem


class HistoryDelegate(QStyledItemDelegate):
    def __init__(self, parent=None, dark_provider=None) -> None:
        super().__init__(parent)
        self._dark_provider = dark_provider

    def _is_dark(self, option: QStyleOptionViewItem) -> bool:
        if callable(self._dark_provider):
            return bool(self._dark_provider())
        return option.palette.window().color().lightness() < 128

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # type: ignore[override]
        return QSize(option.rect.width() or 600, 58)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # type: ignore[override]
        data = index.data(Qt.UserRole) or {}
        title = str(data.get("title", index.data(Qt.DisplayRole) or ""))
        meta = str(data.get("meta", ""))
        status = str(data.get("status", "ok"))
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        dark = self._is_dark(option)

        bg = "#ddf4ff" if selected and not dark else "#0c2d4a" if selected else "#f6f8fa" if hovered and not dark else "#21262d" if hovered else "#ffffff" if not dark else "#0d1117"
        border = "#eaeef2" if not dark else "#30363d"
        fg = "#1f2328" if not dark else "#e6edf3"
        muted = "#59636e" if not dark else "#8b949e"
        success = "#1a7f37" if not dark else "#3fb950"
        success_bg = "#dafbe1" if not dark else "#12361f"
        danger = "#d1242f" if not dark else "#f85149"
        danger_bg = "#ffebe9" if not dark else "#4a1d1f"

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = option.rect.adjusted(0, 0, 0, -1)
        painter.fillRect(rect, QColor(bg))
        painter.setPen(QPen(QColor(border), 1))
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())

        # document glyph
        icon = QApplication.style().standardIcon(QStyle.SP_FileIcon)
        icon.paint(painter, rect.left() + 14, rect.top() + 20, 16, 16)

        badge_text = "已归档" if status == "ok" else "失败"
        badge_bg = success_bg if status == "ok" else danger_bg
        badge_fg = success if status == "ok" else danger
        badge_w = 54
        badge_h = 20
        badge_x = rect.right() - badge_w - 14
        badge_y = rect.top() + (rect.height() - badge_h) // 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(badge_bg))
        painter.drawRoundedRect(badge_x, badge_y, badge_w, badge_h, 10, 10)
        badge_font = QFont(option.font)
        badge_font.setPointSizeF(9.5)
        badge_font.setWeight(QFont.DemiBold)
        painter.setFont(badge_font)
        painter.setPen(QColor(badge_fg))
        painter.drawText(badge_x, badge_y, badge_w, badge_h, Qt.AlignCenter, badge_text)

        text_x = rect.left() + 40
        text_w = max(40, badge_x - text_x - 10)
        painter.setPen(QColor(fg))
        title_font = QFont(option.font)
        title_font.setPointSizeF(10.5)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        fm = QFontMetrics(title_font)
        painter.drawText(
            text_x, rect.top() + 11, text_w, 20,
            Qt.AlignLeft | Qt.AlignVCenter,
            fm.elidedText(title, Qt.ElideRight, text_w),
        )

        painter.setPen(QColor(muted))
        meta_font = QFont(option.font)
        meta_font.setPointSizeF(9)
        painter.setFont(meta_font)
        mfm = QFontMetrics(meta_font)
        painter.drawText(
            text_x, rect.top() + 30, text_w, 18,
            Qt.AlignLeft | Qt.AlignVCenter,
            mfm.elidedText(meta, Qt.ElideRight, text_w),
        )
        painter.restore()
