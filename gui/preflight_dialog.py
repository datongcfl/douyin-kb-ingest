# -*- coding: utf-8 -*-
"""Primer 风格的运行前体检对话框。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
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
        self._config_path = config_path
        self._result = run_preflight(config_path)
        self._build()

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        title = QLabel("运行前体检")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        self._summary = QLabel("")
        self._summary.setObjectName("Muted")
        lay.addWidget(self._summary)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["状态", "检查", "详情", "建议"])
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setWordWrap(True)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self._table, 1)

        footer = QHBoxLayout()
        self._online_check = QCheckBox("在线验证 Cookie（约 10–20 秒）")
        self._online_check.setToolTip("勾选后重新体检会访问 /user/self，验证登录态是否真实有效")
        footer.addWidget(self._online_check)
        footer.addStretch(1)
        rerun = QPushButton("重新体检")
        rerun.clicked.connect(self._rerun)
        footer.addWidget(rerun)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        lay.addLayout(footer)

        self._render()

    def _render(self) -> None:
        s = self._result.get("summary", {})
        online = self._online_check.isChecked() if hasattr(self, "_online_check") else False
        prefix = "在线体检" if online else "离线体检"
        if self._result.get("ok"):
            text = f"{prefix}：可运行 · {s.get('ok', 0)} 项正常，{s.get('warn', 0)} 项提醒"
            self._summary.setProperty("state", "success")
        else:
            text = f"{prefix}：有阻塞项 · {s.get('error', 0)} 项错误，{s.get('warn', 0)} 项提醒"
            self._summary.setProperty("state", "error")
        self._summary.setText(text)
        self._summary.style().unpolish(self._summary)
        self._summary.style().polish(self._summary)

        checks = self._result.get("checks", [])
        self._table.setRowCount(len(checks))
        colors = {"ok": "#1a7f37", "warn": "#9a6700", "error": "#d1242f"}
        marks = {"ok": "✓", "warn": "!", "error": "×"}
        for r, c in enumerate(checks):
            status = c.get("status", "")
            mark = QTableWidgetItem(marks.get(status, "?"))
            mark.setForeground(QBrush(QColor(colors.get(status, "#59636e"))))
            self._table.setItem(r, 0, mark)
            self._table.setItem(r, 1, QTableWidgetItem(c.get("label", "")))
            self._table.setItem(r, 2, QTableWidgetItem(c.get("detail", "")))
            self._table.setItem(r, 3, QTableWidgetItem(c.get("fix", "")))
        self._table.resizeRowsToContents()

    def _rerun(self) -> None:
        online = self._online_check.isChecked()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._result = run_preflight(self._config_path, online=online)
        finally:
            QApplication.restoreOverrideCursor()
        self._render()
