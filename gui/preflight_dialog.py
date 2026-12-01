# -*- coding: utf-8 -*-
"""Primer 风格的运行前体检对话框。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from scripts.preflight import DEFAULT_CONFIG, run_preflight


class PreflightDialog(QDialog):
    def __init__(self, config_path: str | Path = DEFAULT_CONFIG, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("运行前体检")
        self.resize(760, 500)
        self._result = run_preflight(config_path)
        self._build()

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        title = QLabel("运行前体检")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        s = self._result.get("summary", {})
        if self._result.get("ok"):
            text = f"配置可运行 · {s.get('ok', 0)} 项正常，{s.get('warn', 0)} 项提醒"
            style = "success"
        else:
            text = f"有阻塞项 · {s.get('error', 0)} 项错误，{s.get('warn', 0)} 项提醒"
            style = "error"
        summary = QLabel(text)
        summary.setObjectName("Muted")
        summary.setProperty("state", style)
        lay.addWidget(summary)

        table = QTableWidget(len(self._result.get("checks", [])), 4)
        table.setHorizontalHeaderLabels(["状态", "检查", "详情", "建议"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setWordWrap(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        colors = {"ok": "#1a7f37", "warn": "#9a6700", "error": "#d1242f"}
        marks = {"ok": "✓", "warn": "!", "error": "×"}
        for r, c in enumerate(self._result.get("checks", [])):
            status = c.get("status", "")
            mark_text = marks.get(status, "?")
            mark = QTableWidgetItem(mark_text)
            mark.setForeground(QBrush(QColor(colors.get(status, "#59636e"))))
            table.setItem(r, 0, mark)
            table.setItem(r, 1, QTableWidgetItem(c.get("label", "")))
            table.setItem(r, 2, QTableWidgetItem(c.get("detail", "")))
            table.setItem(r, 3, QTableWidgetItem(c.get("fix", "")))
        table.resizeRowsToContents()
        lay.addWidget(table, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        lay.addLayout(footer)
