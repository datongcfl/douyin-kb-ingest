"""Obsidian 笔记列表面板: 列出已导出的 md 文件并提供「打开」动作。

依赖信号::

    open_requested(Path)     – 用户在文件列表中点打开
    refresh_requested()      – 用户点刷新
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFileIconProvider,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

try:
    from send2trash import send2trash
except ImportError:
    send2trash = None


class NoteFileModel:
    """轻量表格数据: 列 = [文件名, 修改时间, 路径]。"""

    HEADERS = ["文件名", "修改时间", "完整路径"]

    def __init__(self) -> None:
        self._rows: list[tuple[str, str, Path]] = []

    def refresh(self, root: Optional[Path]) -> int:
        self._rows.clear()
        if root is None or not root.exists():
            return 0
        for dirpath, _dirs, files in os.walk(root):
            for fn in sorted(files):
                if not fn.endswith(".md"):
                    continue
                p = Path(dirpath) / fn
                try:
                    st = p.stat()
                    mtime = self._fmt_time(st.st_mtime)
                except OSError:
                    mtime = ""
                self._rows.append((fn, mtime, p))
        # 最近修改在前
        self._rows.sort(key=lambda r: r[1], reverse=True)
        return len(self._rows)

    @staticmethod
    def _fmt_time(ts: float) -> str:
        from datetime import datetime
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")

    def row_count(self) -> int:
        return len(self._rows)

    def data(self, row: int, col: int):
        return self._rows[row][col]

    def path_at(self, row: int) -> Path:
        return self._rows[row][2]


class ObsidianPanel(QWidget):
    open_requested = Signal(Path)
    refresh_requested = Signal()

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        vault_path: Optional[Path] = None,
        subfolder: str = "",
    ) -> None:
        super().__init__(parent)
        self._vault: Optional[Path] = vault_path
        self._subfolder = subfolder
        self._model = NoteFileModel()

        self._build_ui()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        toolbar = QToolBar()
        self._count_label = QLabel("(未加载)")
        toolbar.addWidget(self._count_label)
        toolbar.addSeparator()
        act_refresh = QAction("刷新", self)
        act_refresh.triggered.connect(self.refresh)
        toolbar.addAction(act_refresh)
        layout.addWidget(toolbar)

        self._table = QTableView()
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QTableView.SelectRows)
        self._table.setContextMenuPolicy(Qt.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._on_context_menu)
        self._table.doubleClicked.connect(self._on_double_click)

        self._table.setAccessibleName("Obsidian 归档笔记")
        header = self._table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)

        layout.addWidget(self._table)

        self._empty = QLabel("还没有归档笔记\n完成一次入库后，这里会显示 Markdown 文件。")
        self._empty.setObjectName("EmptyHint")
        self._empty.setAlignment(Qt.AlignCenter)
        self._empty.setWordWrap(True)
        layout.addWidget(self._empty, 1)
        self._build_empty_table_model()

    def set_vault(self, vault: Optional[Path], subfolder: str = "") -> None:
        self._vault = vault
        self._subfolder = subfolder
        self.refresh()

    def refresh(self) -> None:
        root = self._root()
        count = self._model.refresh(root)
        root_exists = root is not None and root.exists()
        self._count_label.setText(f"{count} 个笔记" if root_exists else "(目录不存在)")
        self._refresh_table_model()
        self._table.setVisible(count > 0)
        self._empty.setVisible(count == 0)
        if count == 0:
            self._empty.setText(
                "归档目录尚未创建\n完成一次入库后会自动创建并显示笔记。"
                if not root_exists
                else "还没有归档笔记\n完成一次入库后，这里会显示 Markdown 文件。"
            )
        self.refresh_requested.emit()

    # ------------------------------------------------------------------
    def _root(self) -> Optional[Path]:
        if self._vault is None:
            return None
        if self._subfolder:
            return self._vault / self._subfolder
        return self._vault

    def _build_empty_table_model(self) -> None:
        """首次显示时给表格一个空模型。"""
        from PySide6.QtGui import QStandardItemModel
        tm = QStandardItemModel(0, 3, self)
        tm.setHorizontalHeaderLabels(self._model.HEADERS)
        self._table.setModel(tm)

    def _refresh_table_model(self) -> None:
        """每次刷新时重建一个 QStandardItemModel。

        对于 Obsidian vault 里的几十个文件来说足够了，避免引入
        自定义 QAbstractTableModel 的样板。
        """
        from PySide6.QtGui import QStandardItem, QStandardItemModel

        tm = QStandardItemModel(self._model.row_count(), 3, self)
        tm.setHorizontalHeaderLabels(self._model.HEADERS)
        for r in range(self._model.row_count()):
            for c in range(3):
                tm.setItem(r, c, QStandardItem(str(self._model.data(r, c))))
        self._table.setModel(tm)

    def _selected_path(self) -> Optional[Path]:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._model.path_at(rows[0].row())

    def _on_double_click(self, index) -> None:  # type: ignore[override]
        p = self._model.path_at(index.row())
        self._open_file(p)
        self.open_requested.emit(p)

    def _on_context_menu(self, pos) -> None:  # type: ignore[override]
        p = self._selected_path()
        if p is None:
            return
        menu = QMenu(self)
        act_open = menu.addAction("打开")
        act_reveal = menu.addAction("定位到文件")
        act_copy_path = menu.addAction("复制路径")
        menu.addSeparator()
        act_delete = menu.addAction("删除文件")
        chosen = menu.exec(self._table.mapToGlobal(pos))
        if chosen is act_open:
            self._open_file(p)
            self.open_requested.emit(p)
        elif chosen is act_reveal:
            self._reveal_file(p)
        elif chosen is act_copy_path:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(str(p))
        elif chosen is act_delete:
            self._delete_file(p)

    # ------------------------------------------------------------------
    @staticmethod
    def _open_file(p: Path) -> None:
        try:
            if sys.platform == "win32":
                os.startfile(p)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception as exc:
            QMessageBox.warning(None, "打开失败", str(exc))

    @staticmethod
    def _reveal_file(p: Path) -> None:
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", f"/select,{p}"])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p.parent)])
        except Exception as exc:
            QMessageBox.warning(None, "定位失败", str(exc))

    def _delete_file(self, p: Path) -> None:
        """删除笔记文件（优先移到回收站，无 send2trash 则永久删除）。"""
        reply = QMessageBox.question(
            self,
            "确认删除",
            f"确定要删除以下文件吗？\n\n{p.name}\n\n"
            + ("文件将移到回收站。" if send2trash else "⚠️ 文件将被永久删除，不可恢复！"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            if send2trash:
                send2trash(str(p))
            else:
                p.unlink()
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(None, "删除失败", str(exc))
