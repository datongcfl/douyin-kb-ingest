"""主窗口: 组合 URL 输入 / 配置面板 / 运行控制 / 日志 / Obsidian 列表。

布局 (上下分区)::

    ┌──────────────────────────────────────────────────────────┐
    │ 顶部工具栏: 配置路径 | 编辑配置 | 启动/停止/暂停          │
    ├──────────────────────────────────────────────────────────┤
    │ 输入区: URL 文本框 | 模式选择 | 限制数 | skip 选项        │
    ├────────────────────┬─────────────────────────────────────┤
    │ 日志 (QPlainText)  │ Obsidian 笔记列表                   │
    ├────────────────────┴─────────────────────────────────────┤
    │ 状态栏: phase | progressBar | last event summary          │
    └──────────────────────────────────────────────────────────┘
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QSettings
from PySide6.QtGui import QAction, QFontDatabase, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
import os
import subprocess
import sys

from . import __version__
from .config_dialog import ConfigDialog
from .obsidian_panel import ObsidianPanel
from .pipeline_worker import DEFAULT_CONFIG, PIPELINE_ROOT, PipelineWorker


def _today_str() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d")


class MainWindow(QMainWindow):
    def __init__(self, initial_config: Optional[Path] = None) -> None:
        super().__init__()
        self.setWindowTitle(f"抖音知识库入库工具 v{__version__}")
        self.resize(1400, 720)
        self.setMinimumWidth(1200)

        self._config_path: Optional[Path] = initial_config or DEFAULT_CONFIG
        self._worker: Optional[PipelineWorker] = None
        self._terminal_event_seen = False
        self._exported_count = 0
        self._failed_count = 0
        self._skipped_count = 0
        self._last_run_stats: dict[str, int] = {}
        self._autoscroll = True
        self._log_lines: list[tuple[str, str]] = []  # (category, text) 用于筛选

        self._build_ui()
        self._build_toolbar()
        self._update_config_label()
        self._apply_config_to_ui()
        self._load_manual_urls()
        self._restore_geometry()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)

        # ---- 输入区 ----
        input_group = QGroupBox("输入")
        input_layout = QVBoxLayout(input_group)

        self._url_edit = QTextEdit()
        # 关键：浏览器复制的链接往往是 <a href="url">标题</a> 富文本格式，
        # QTextEdit 默认接受富文本粘贴会把链接显示文字（如"抖音精选电脑版"）写入，
        # 导致 worker 拿到页面标题而非真实 URL。setAcceptRichText(False) 强制
        # 走 text/plain 通道，拿到的是 https:// 开头的原始 URL。
        self._url_edit.setAcceptRichText(False)
        self._url_edit.setPlaceholderText(
            "一行一个抖音链接，例如:\n"
            "https://www.douyin.com/video/7660828293830382821\n"
            "https://www.douyin.com/user/MS4wLjABAAAAPlsT"
        )
        self._url_edit.setMaximumHeight(100)
        input_layout.addWidget(self._url_edit)

        # 输入区按钮行：清空 | 导入文件 | 去重
        input_btns = QHBoxLayout()
        self._clear_input_btn = QPushButton("清空")
        self._clear_input_btn.setToolTip("清空输入框中的所有链接")
        self._clear_input_btn.clicked.connect(self._clear_input)
        input_btns.addWidget(self._clear_input_btn)

        self._import_btn = QPushButton("导入文件")
        self._import_btn.setToolTip("从 .txt 文件导入链接，每行一个")
        self._import_btn.clicked.connect(self._import_urls)
        input_btns.addWidget(self._import_btn)

        self._dedup_btn = QPushButton("去重")
        self._dedup_btn.setToolTip("去除输入框中重复的链接")
        self._dedup_btn.clicked.connect(self._dedup_urls)
        input_btns.addWidget(self._dedup_btn)

        input_btns.addStretch(1)
        input_layout.addLayout(input_btns)

        opts = QHBoxLayout()
        opts.addWidget(QLabel("模式:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(["like", "post", "collect", "video"])
        self._mode_combo.setToolTip("like/post/collect for profiles; video for individual URLs")
        opts.addWidget(self._mode_combo)

        self._want_dl = QCheckBox("下载视频")
        self._want_tr = QCheckBox("转写并生成笔记")
        self._want_dl.setChecked(True)
        self._want_tr.setChecked(True)
        self._want_dl.setToolTip("取消勾选：本次不下载，仅对已下载的视频补转写+入库")
        self._want_tr.setToolTip("取消勾选：只下载视频、不转写文本（适合先批量攒素材）")
        opts.addWidget(self._want_dl)
        opts.addWidget(self._want_tr)
        opts.addStretch(1)
        input_layout.addLayout(opts)

        root.addWidget(input_group)

        # ---- 中部: 日志 + Obsidian 笔记列表 ----
        splitter = QSplitter(Qt.Horizontal, self)

        log_wrap = QWidget()
        log_layout = QVBoxLayout(log_wrap)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_header = QHBoxLayout()
        log_header.addWidget(QLabel("运行日志"))
        log_header.addStretch(1)

        # 日志级别筛选
        self._log_filter_combo = QComboBox()
        self._log_filter_combo.addItems(["全部", "下载", "转写", "入库", "错误"])
        self._log_filter_combo.setMaximumWidth(80)
        self._log_filter_combo.setToolTip("按类别筛选日志")
        self._log_filter_combo.currentIndexChanged.connect(self._apply_log_filter)
        log_header.addWidget(QLabel("筛选:"))
        log_header.addWidget(self._log_filter_combo)

        self._autoscroll_btn = QPushButton("自动滚动")
        self._autoscroll_btn.setCheckable(True)
        self._autoscroll_btn.setChecked(True)
        self._autoscroll_btn.setToolTip("开启时日志自动滚动到底部，关闭后可自由查看历史")
        self._autoscroll_btn.toggled.connect(self._on_autoscroll_toggled)
        log_header.addWidget(self._autoscroll_btn)

        self._export_log_btn = QPushButton("导出")
        self._export_log_btn.setToolTip("将当前日志导出到文件")
        self._export_log_btn.clicked.connect(self._export_log)
        log_header.addWidget(self._export_log_btn)
        self._clear_log_btn = QPushButton("清空")
        self._clear_log_btn.clicked.connect(self._clear_log)
        log_header.addWidget(self._clear_log_btn)
        log_layout.addLayout(log_header)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setLineWrapMode(QPlainTextEdit.NoWrap)
        self._log.setMaximumBlockCount(5000)  # 防内存溢出
        log_font = self._log.font()
        families = set(QFontDatabase.families())
        for family in ("Microsoft YaHei UI", "Microsoft YaHei", "SimSun", "NSimSun", "Consolas"):
            if family in families:
                log_font.setFamily(family)
                break
        log_font.setPointSize(9)
        self._log.setFont(log_font)
        log_layout.addWidget(self._log)
        splitter.addWidget(log_wrap)

        self._obsidian_panel = ObsidianPanel(self)
        self._obsidian_panel.open_requested.connect(self._on_note_open)
        splitter.addWidget(self._obsidian_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        root.addWidget(splitter, 1)

        # ---- 底部状态栏 ----
        self._status = QStatusBar()
        self.setStatusBar(self._status)

        self._phase_label = QLabel("空闲")
        self._progress = QProgressBar()
        self._progress.setMaximumWidth(240)
        self._progress.setFormat("%v / %m")
        self._detail_label = QLabel("")
        self._detail_label.setWordWrap(False)

        self._status.addWidget(self._phase_label, 0)
        self._status.addWidget(self._progress, 0)
        self._status.addWidget(self._detail_label, 1)

        # 当前处理链接指示
        self._current_url_label = QLabel("")
        self._current_url_label.setStyleSheet("color: #666; font-style: italic;")
        self._current_url_label.setMaximumWidth(300)
        self._status.addPermanentWidget(self._current_url_label)

        self.setCentralWidget(central)

    def _build_toolbar(self) -> None:
        tb = QToolBar("主工具栏", self)
        tb.setMovable(False)
        self.addToolBar(tb)

        self._config_label = QLabel()
        tb.addWidget(self._config_label)
        tb.addSeparator()

        act_edit_cfg = QAction("编辑配置", self)
        act_edit_cfg.triggered.connect(self._edit_config)
        tb.addAction(act_edit_cfg)
        tb.addSeparator()

        self._start_btn = QPushButton("▶ 启动")
        self._start_btn.setStyleSheet("QPushButton { font-weight: bold; padding: 4px 16px; }")
        self._start_btn.clicked.connect(self._on_start)
        tb.addWidget(self._start_btn)

        self._pause_btn = QPushButton("⏸ 暂停")
        self._pause_btn.setEnabled(False)
        self._pause_btn.setToolTip("暂停后当前处理的视频完成后停止，再点恢复继续")
        self._pause_btn.clicked.connect(self._on_pause_toggle)
        tb.addWidget(self._pause_btn)

        self._stop_btn = QPushButton("■ 停止")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop)
        tb.addWidget(self._stop_btn)
        tb.addSeparator()

        act_open_dl = QAction("下载目录", self)
        act_open_dl.triggered.connect(lambda: self._open_dir("download"))
        tb.addAction(act_open_dl)

        act_open_log = QAction("日志目录", self)
        act_open_log.triggered.connect(lambda: self._open_dir("log"))
        tb.addAction(act_open_log)
        tb.addSeparator()

        act_open_kb = QAction("知识库", self)
        act_open_kb.triggered.connect(lambda: self._open_dir("kb"))
        tb.addAction(act_open_kb)
        tb.addSeparator()

        self._cookie_status_label = QLabel("Cookie: 检查中…")
        tb.addWidget(self._cookie_status_label)
        act_check_cookie = QAction("检查Cookie", self)
        act_check_cookie.triggered.connect(self._check_cookie_status)
        tb.addAction(act_check_cookie)
        tb.addSeparator()

        act_retry_failed = QAction("失败重试", self)
        act_retry_failed.triggered.connect(self._show_failed_dialog)
        tb.addAction(act_retry_failed)

        act_about = QAction("关于", self)
        act_about.triggered.connect(self._show_about)
        tb.addAction(act_about)

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------

    def _update_config_label(self) -> None:
        if self._config_path and self._config_path.exists():
            self._config_label.setText(f"配置: {self._config_path}")
        else:
            self._config_label.setText("(未找到配置)")
            self._config_path = None

    def _apply_config_to_ui(self) -> None:
        """根据当前配置同步 UI 的状态（Obsidian 路径、Whisper 路径等）。"""
        if self._config_path is None:
            return
        try:
            with self._config_path.open("r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            return

        inbox = (cfg.get("knowledge_base") or {}).get("inbox_dir", "")
        if inbox:
            self._obsidian_panel.set_vault(Path(inbox), "")

        # 检查 Cookie 状态
        self._check_cookie_status()

    def _edit_config(self) -> None:
        path = self._config_path or DEFAULT_CONFIG
        dlg = ConfigDialog(self, path=path)
        if dlg.exec() == ConfigDialog.Accepted:
            new = dlg.saved_path()
            if new:
                self._config_path = new
            self._update_config_label()
            self._apply_config_to_ui()

    def _check_cookie_status(self) -> None:
        """检查 Cookie 文件是否存在且非空。"""
        if not hasattr(self, "_cookie_status_label"):
            return
        # 检查两个可能的 Cookie 位置
        cookie_paths = [
            Path(os.environ.get("APPDATA", "")) / "douyin_kb_ingest" / "cookies.local.json",
            PIPELINE_ROOT / "config" / "cookies.json",
        ]
        found = False
        for p in cookie_paths:
            if p.exists():
                try:
                    content = p.read_text(encoding="utf-8", errors="replace").strip()
                    if content and content != "{}" and len(content) > 20:
                        self._cookie_status_label.setText("Cookie: ✅ 有效")
                        self._cookie_status_label.setStyleSheet("color: green;")
                        found = True
                        break
                except Exception:
                    pass
        if not found:
            self._cookie_status_label.setText("Cookie: ❌ 缺失")
            self._cookie_status_label.setStyleSheet("color: #d33;")

    # ------------------------------------------------------------------
    # URL 持久化与输入操作
    # ------------------------------------------------------------------

    def _manual_urls_path(self) -> Path:
        """返回 manual_urls.txt 的路径。"""
        return PIPELINE_ROOT / "input" / "manual_urls.txt"

    def _load_manual_urls(self) -> None:
        """启动时从 manual_urls.txt 加载已有链接到输入框。"""
        path = self._manual_urls_path()
        if not path.exists():
            return
        try:
            text = path.read_text(encoding="utf-8")
            urls: list[str] = []
            for line in text.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    urls.append(line)
            if urls:
                self._url_edit.setPlainText("\n".join(urls))
        except Exception:
            pass

    def _save_manual_urls(self, urls: list[str]) -> None:
        """将链接保存到 manual_urls.txt。"""
        path = self._manual_urls_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        header = "# 一行一个抖音视频链接\n"
        path.write_text(header + "\n".join(urls) + "\n", encoding="utf-8")

    def _clear_input(self) -> None:
        """清空输入框。"""
        self._url_edit.clear()

    def _dedup_urls(self) -> None:
        """去除输入框中重复的链接，保留首次出现的位置。"""
        text = self._url_edit.toPlainText()
        seen: set[str] = set()
        kept: list[str] = []
        removed = 0
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                kept.append(line)
                continue
            if stripped in seen:
                removed += 1
                continue
            seen.add(stripped)
            kept.append(line)
        if removed > 0:
            self._url_edit.setPlainText("\n".join(kept))
            self._detail_label.setText(f"已去除 {removed} 个重复链接")
        else:
            self._detail_label.setText("没有重复链接")

    def _import_urls(self) -> None:
        """从文件导入链接。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择链接文件", "", "文本文件 (*.txt);;所有文件 (*.*)"
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            imported: list[str] = []
            for line in text.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    imported.append(line)
            if imported:
                existing = self._url_edit.toPlainText().strip()
                if existing:
                    self._url_edit.setPlainText(existing + "\n" + "\n".join(imported))
                else:
                    self._url_edit.setPlainText("\n".join(imported))
                self._detail_label.setText(f"已导入 {len(imported)} 个链接")
            else:
                QMessageBox.information(self, "导入", "文件中没有有效链接")
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))

    def _export_log(self) -> None:
        """导出当前日志到文件。"""
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", f"douyin_kb_log_{_today_str()}.txt", "文本文件 (*.txt)"
        )
        if not path:
            return
        try:
            Path(path).write_text(self._log.toPlainText(), encoding="utf-8")
            self._detail_label.setText(f"日志已导出: {Path(path).name}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def _open_dir(self, kind: str) -> None:
        """打开下载/日志/知识库目录。"""
        if kind == "download":
            target = PIPELINE_ROOT / "downloaded"
        elif kind == "log":
            target = PIPELINE_ROOT / "logs"
        elif kind == "kb":
            if self._config_path is None:
                return
            try:
                with self._config_path.open("r", encoding="utf-8") as f:
                    cfg = json.load(f)
                target = Path((cfg.get("knowledge_base") or {}).get("inbox_dir", ""))
            except Exception:
                return
        else:
            return
        target.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])

    # ------------------------------------------------------------------
    # URL 解析
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_urls(text: str) -> list[str]:
        """从输入文本中提取抖音链接。支持直接粘贴抖音分享文案。"""
        from scripts.utils import extract_url
        urls: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            url = extract_url(line)
            urls.append(url if url else line)
        return urls

    # ------------------------------------------------------------------
    # 启动 / 停止
    # ------------------------------------------------------------------

    def _on_start(self) -> None:
        if self._worker is not None:
            return
        urls = self._parse_urls(self._url_edit.toPlainText())
        if not urls:
            QMessageBox.warning(self, "无 URL", "请至少输入一个抖音链接")
            return
        if self._config_path is None:
            QMessageBox.warning(self, "未配置", "请先选择或创建配置文件")
            self._edit_config()
            if self._config_path is None:
                return

        # 持久化保存到 manual_urls.txt
        self._save_manual_urls(urls)

        # 重置计数器
        self._exported_count = 0
        self._failed_count = 0
        self._skipped_count = 0
        self._last_run_stats = {}
        self._current_url_idx = 0
        self._input_urls = urls

        config_path = str(self._config_path)
        mode = self._mode_combo.currentText()
        skip_dl = not self._want_dl.isChecked()
        skip_tr = not self._want_tr.isChecked()

        # 写入远程 profile URL（如有）
        # 当前版本通过 --url 透传
        worker = PipelineWorker(self)
        worker.configure(
            config_path=config_path,
            urls=urls,
            mode=mode,
            skip_download=skip_dl,
            skip_transcribe=skip_tr,
        )
        worker.log_line.connect(self._append_log)
        worker.event.connect(self._on_event)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.error.connect(self._on_error_msg)

        self._worker = worker
        self._terminal_event_seen = False
        self._set_running(True)
        self._progress.setRange(0, 0)  # busy indicator
        self._progress.setValue(0)
        self._phase_label.setText("启动中")
        self._detail_label.setText(f"准备处理 {len(urls)} 个链接")

        worker.start()

    def _on_stop(self) -> None:
        if self._worker is not None:
            reply = QMessageBox.question(
                self,
                "确认停止",
                "确定要停止当前任务吗？\n下载/转写中途停止可能导致临时文件残留。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.Yes:
                self._append_log("\n[停止] 正在终止子进程…\n")
                self._worker.stop()

    def _on_pause_toggle(self) -> None:
        """暂停/恢复切换。"""
        if self._worker is None:
            return
        if self._worker.is_paused():
            self._worker.clear_pause_flag()
            self._pause_btn.setText("⏸ 暂停")
            self._append_log("[恢复] 已发送恢复信号\n")
        else:
            self._worker.set_pause_flag()
            self._pause_btn.setText("▶ 恢复")
            self._append_log("[暂停] 当前视频处理完后将暂停，点「恢复」继续\n")

    def _set_running(self, running: bool) -> None:
        self._start_btn.setEnabled(not running)
        self._pause_btn.setEnabled(running)
        self._pause_btn.setText("⏸ 暂停")
        self._stop_btn.setEnabled(running)
        self._url_edit.setEnabled(not running)
        self._mode_combo.setEnabled(not running)
        self._want_dl.setEnabled(not running)
        self._want_tr.setEnabled(not running)

    # ------------------------------------------------------------------
    # 信号回调
    # ------------------------------------------------------------------

    def _append_log(self, text: str) -> None:
        """追加日志并按类别缓存，支持后续筛选。"""
        category = self._classify_log(text)
        self._log_lines.append((category, text))
        # 只在当前筛选匹配时显示
        if self._should_show_log(category):
            self._log.moveCursor(QTextCursor.End)
            self._log.insertPlainText(text)
            if self._autoscroll:
                self._log.moveCursor(QTextCursor.End)

    @staticmethod
    def _classify_log(text: str) -> str:
        """根据日志前缀分类。"""
        if "[下载" in text or "[解析" in text:
            return "下载"
        if "[转写" in text or "[分段" in text:
            return "转写"
        if "[入库" in text:
            return "入库"
        if "[失败" in text or "[异常" in text or "[下载失败" in text:
            return "错误"
        return "全部"

    def _should_show_log(self, category: str) -> bool:
        """当前筛选是否显示该类别。"""
        current = self._log_filter_combo.currentText() if hasattr(self, "_log_filter_combo") else "全部"
        return current == "全部" or category == current

    def _apply_log_filter(self) -> None:
        """重新渲染日志区。"""
        self._log.clear()
        for category, text in self._log_lines:
            if self._should_show_log(category):
                self._log.moveCursor(QTextCursor.End)
                self._log.insertPlainText(text)
        if self._autoscroll:
            self._log.moveCursor(QTextCursor.End)

    def _on_autoscroll_toggled(self, checked: bool) -> None:
        self._autoscroll = checked
        if checked:
            self._log.moveCursor(QTextCursor.End)

    def _clear_log(self) -> None:
        self._log.clear()
        self._log_lines.clear()

    def _on_error_msg(self, msg: str) -> None:
        self._detail_label.setText(f"⚠ {msg}")
        self._detail_label.setStyleSheet("color: #d33;")
        QTimer.singleShot(5000, lambda: self._detail_label.setStyleSheet(""))

    def _on_event(self, ev: dict) -> None:
        etype = ev.get("event", "")
        p = ev.get("payload", {}) if isinstance(ev.get("payload"), dict) else {}
        if etype == "run_started":
            self._append_log("\n[启动] 任务已启动\n")
            if hasattr(self, "_input_urls") and self._input_urls:
                self._current_url_label.setText(f"当前: {self._input_urls[0]}")
        elif etype == "profile_url_resolved":
            self._append_log("[解析] 链接解析完成\n")
            self._current_url_idx = getattr(self, "_current_url_idx", 0) + 1
            if hasattr(self, "_input_urls") and self._current_url_idx < len(self._input_urls):
                self._current_url_label.setText(f"当前: {self._input_urls[self._current_url_idx]}")
        elif etype == "inline_download_started":
            self._append_log(
                f"[解析] 正在解析 {p.get('url_count', 0)} 个链接并获取视频列表\n"
            )
        elif etype == "inline_video_downloaded":
            self._append_log(
                f"[下载] 视频 {p.get('aweme_id', '未知')} 下载完成\n"
            )
        elif etype == "inline_download_finished":
            items = int(p.get("items", 0) or 0)
            if items:
                self._append_log(f"[下载] 下载阶段完成，新增 {items} 个视频\n")
            else:
                self._append_log("[下载] 没有下载到新视频，后续只检查本地未处理文件\n")
        elif etype == "media_scan_finished":
            deferred_failed = int(p.get("deferred_failed", 0) or 0)
            self._append_log(
                f"[扫描] 找到 {p.get('count', 0)} 个待检查媒体文件"
                + (f"；另有历史失败 {deferred_failed} 个已保留，需点“失败重试”才会重试" if deferred_failed else "")
                + "\n"
            )
        elif etype == "media_processing_started":
            pass
        elif etype == "media_transcribe_started":
            self._append_log(f"[转写] {p.get('message', '开始语音转文字')}\n")
        elif etype == "media_transcribe_chunk_started":
            self._append_log(f"[分段] {p.get('message', '正在转写音频片段')}\n")
        elif etype == "media_transcribe_chunk_finished":
            self._append_log(f"[分段] {p.get('message', '音频片段转写完成')}\n")
        elif etype == "duplicate_skipped":
            self._skipped_count += 1
            self._append_log(
                f"[跳过] {p.get('message') or '重复视频，已成功入库过，本次不重复处理'}\n"
            )
        elif etype == "media_skipped_long":
            self._skipped_count += 1
            self._append_log(f"[跳过] {p.get('message', '视频过长，已按配置跳过')}\n")
        elif etype == "media_kb_exported":
            self._exported_count += 1
            self._append_log(
                f"[入库] {p.get('message') or ('视频 ' + p.get('aweme_id', '未知') + ' 已成功写入知识库')}\n"
            )
            # 运行中实时刷新 Obsidian 面板
            self._obsidian_panel.refresh()
        elif etype == "media_cleanup_done":
            self._append_log(f"[清理] {p.get('message', '已清理本地下载文件')}\n")
        elif etype == "media_cleanup_failed":
            self._append_log(f"[清理] 清理失败：{p.get('error', '未知错误')}\n")
        elif etype == "media_transcribe_failed":
            self._failed_count += 1
            self._append_log(
                f"[转写失败] 视频 {p.get('aweme_id', '未知')}：{p.get('message') or p.get('error', '未知错误')}\n"
            )
        elif etype == "media_processing_failed":
            self._failed_count += 1
            self._append_log(
                f"[失败] 视频 {p.get('aweme_id', '未知')}：{p.get('error', '未知错误')}\n"
            )
        elif etype == "media_export_summary":
            self._last_run_stats = {
                "exported": int(p.get("exported", self._exported_count) or 0),
                "failed": int(p.get("failed", self._failed_count) or 0),
                "skipped": int(p.get("skipped", self._skipped_count) or 0)
                + int(p.get("duplicates", 0) or 0),
            }
            self._exported_count = self._last_run_stats["exported"]
            self._failed_count = self._last_run_stats["failed"]
            self._skipped_count = self._last_run_stats["skipped"]
            self._append_log(f"[汇总] {p.get('message', '处理完成')}\n")
        elif etype == "inline_download_failed":
            self._failed_count += 1
            self._append_log(
                f"[下载失败] {p.get('reason', '未知原因')}\n"
            )
        elif etype == "run_failed":
            self._terminal_event_seen = True
            self._append_log(f"[结束] 任务失败：{p.get('error', '任务执行失败')}\n")
        elif etype == "run_finished":
            self._terminal_event_seen = True
            stats = p.get("stats", {}) if isinstance(p.get("stats"), dict) else {}
            if stats:
                self._last_run_stats = {
                    "exported": int(stats.get("exported", self._exported_count) or 0),
                    "failed": int(stats.get("failed", self._failed_count) or 0),
                    "skipped": int(stats.get("skipped", self._skipped_count) or 0)
                    + int(stats.get("duplicates", 0) or 0),
                }
                self._exported_count = self._last_run_stats["exported"]
                self._failed_count = self._last_run_stats["failed"]
                self._skipped_count = self._last_run_stats["skipped"]
            self._append_log("[结束] 任务完成\n")
        elif etype == "run_paused":
            self._append_log("[暂停] 任务已暂停，等待恢复…\n")
            self._phase_label.setText("已暂停")
        elif etype == "run_resumed":
            self._append_log("[恢复] 任务已恢复\n")
            self._phase_label.setText("处理中")
        elif etype == "retry_failed_reset":
            self._append_log(f"[重试] 已重置 {p.get('count', 0)} 条失败记录\n")
        elif etype == "retry_download_collected":
            self._append_log(f"[重试] 将重新下载 {p.get('count', 0)} 条下载失败的视频\n")
        elif etype == "retry_failed_empty":
            self._append_log("[重试] 没有失败记录\n")

    def _on_progress(self, info: dict) -> None:
        phase = info.get("phase", "")
        current = info.get("current", 0)
        total = info.get("total", 0)
        detail = info.get("detail", "")

        self._phase_label.setText(phase or "空闲")
        if total > 0:
            self._progress.setRange(0, total)
            self._progress.setValue(min(current, total))
        else:
            # busy indicator
            self._progress.setRange(0, 0)
            self._progress.setValue(0)
        # 截断长文本
        display = detail if len(detail) <= 80 else detail[:77] + "…"
        self._detail_label.setText(display)

    def _on_finished(self, exit_code: int, summary: str) -> None:
        self._worker = None
        self._set_running(False)
        # 清理暂停标志
        if hasattr(self, '_pause_btn'):
            try:
                from .pipeline_worker import PAUSE_FLAG
                PAUSE_FLAG.unlink(missing_ok=True)
            except Exception:
                pass
        if not self._terminal_event_seen:
            if exit_code == 0:
                self._append_log("[结束] 任务完成\n")
            else:
                self._append_log(f"[异常] {summary}\n")
        self._phase_label.setText("完成" if exit_code == 0 else f"异常退出 ({exit_code})")
        self._progress.setRange(0, 1)
        self._progress.setValue(1 if exit_code == 0 else 0)
        # 刷新 Obsidian 列表，可能多了新笔记
        self._obsidian_panel.refresh()
        final_exported = int(self._last_run_stats.get("exported", self._exported_count) or 0)
        final_failed = int(self._last_run_stats.get("failed", self._failed_count) or 0)
        final_skipped = int(self._last_run_stats.get("skipped", self._skipped_count) or 0)

        # 系统通知（窗口可能在后台）
        if exit_code == 0:
            title = "任务完成"
            msg = f"成功 {final_exported} 条，失败 {final_failed} 条，跳过 {final_skipped} 条"
        else:
            title = "任务异常"
            msg = summary or f"错误代码 {exit_code}"
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            if QSystemTrayIcon.isSystemTrayAvailable():
                if not hasattr(self, "_tray"):
                    self._tray = QSystemTrayIcon(self)
                    self._tray.setIcon(self.windowIcon())
                    self._tray.show()
                self._tray.showMessage(title, msg, QSystemTrayIcon.Information, 5000)
        except Exception:
            pass

        # 闪烁任务栏图标
        try:
            from PySide6.QtGui import QWindow
            self.windowHandle().alert()
        except Exception:
            pass

        # 结果汇总弹窗
        if exit_code == 0:
            QMessageBox.information(
                self,
                title,
                f"处理完成！\n\n✅ 成功入库：{final_exported} 条\n❌ 失败：{final_failed} 条\n⏭️ 跳过：{final_skipped} 条",
            )
        else:
            QMessageBox.warning(self, title, f"任务异常退出。\n\n{msg}")

    def _on_note_open(self, path: Path) -> None:
        self._detail_label.setText(f"已打开: {path.name}")

    # ------------------------------------------------------------------
    # 失败重试
    # ------------------------------------------------------------------

    def _show_failed_dialog(self) -> None:
        """显示失败记录对话框，支持直接重试。"""
        import sqlite3

        db_path = PIPELINE_ROOT / "state" / "jobs.sqlite"
        if not db_path.exists():
            QMessageBox.information(self, "失败重试", "数据库不存在，还没有运行记录。")
            return

        try:
            conn = sqlite3.connect(str(db_path))
            rows = conn.execute(
                "SELECT aweme_id, title, error_message, updated_at "
                "FROM jobs WHERE status IN ('failed', 'failed_retryable', 'failed_download') ORDER BY updated_at DESC"
            ).fetchall()
            conn.close()
        except Exception as exc:
            QMessageBox.warning(self, "查询失败", str(exc))
            return

        if not rows:
            QMessageBox.information(self, "失败重试", "没有失败记录，一切正常！")
            return

        # 可滚动对话框：列表常驻可见，底部按钮不被长文本挤出屏幕
        dlg = QDialog(self)
        dlg.setWindowTitle("失败重试")
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)
        header = QLabel(f"共 {len(rows)} 条失败记录，点「立即重试」将重置这些记录并重新处理：")
        header.setWordWrap(True)
        lay.addWidget(header)

        list_widget = QListWidget(dlg)
        for i, row in enumerate(rows, 1):
            aweme_id = row[0] or "未知"
            title = row[1] or "无标题"
            error = (row[2] or "未知错误")[:80]
            updated = row[3] or ""
            item = QListWidgetItem(
                f"{i}. {title}\n   抖音ID: {aweme_id}\n   错误: {error}\n   时间: {updated}"
            )
            list_widget.addItem(item)
        lay.addWidget(list_widget)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
        ok_btn = buttons.button(QDialogButtonBox.Ok)
        cancel_btn = buttons.button(QDialogButtonBox.Cancel)
        ok_btn.setText("立即重试")
        cancel_btn.setText("关闭")
        buttons.accepted.connect(dlg.accept)  # type: ignore[attr-defined]
        buttons.rejected.connect(dlg.reject)  # type: ignore[attr-defined]
        lay.addWidget(buttons)

        if dlg.exec() != QDialog.Accepted:
            return

        # 如果有 worker 在跑，先停掉
        if self._worker is not None:
            QMessageBox.warning(self, "失败重试", "请先停止当前任务再重试。")
            return

        # 用 --retry-failed 启动
        if self._config_path is None:
            QMessageBox.warning(self, "失败重试", "请先选择配置文件。")
            return

        worker = PipelineWorker(self)
        worker.configure(
            config_path=str(self._config_path),
            urls=[],
            mode=self._mode_combo.currentText(),
            retry_failed=True,
        )
        worker.log_line.connect(self._append_log)
        worker.event.connect(self._on_event)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.error.connect(self._on_error_msg)

        self._worker = worker
        self._terminal_event_seen = False
        self._set_running(True)
        self._progress.setRange(0, 0)
        self._progress.setValue(0)
        self._phase_label.setText("重试失败记录")
        self._detail_label.setText(f"正在重置 {len(rows)} 条失败记录")

        worker.start()

    # ------------------------------------------------------------------
    # 关于对话框
    # ------------------------------------------------------------------

    def _show_about(self) -> None:
        """显示关于对话框。"""
        QMessageBox.about(
            self,
            "关于",
            f"<h3>抖音知识库入库工具</h3>"
            f"<p>版本 v{__version__}</p>"
            f"<p>下载抖音视频 → 语音转写 → 自动写入知识库</p>"
            f"<hr>"
            f"<p>技术栈: PySide6 + faster-whisper + Playwright</p>"
            f"<p>配置文件: {self._config_path}</p>",
        )

    # ------------------------------------------------------------------
    # 窗口几何保存/恢复
    # ------------------------------------------------------------------

    def _restore_geometry(self) -> None:
        """从 QSettings 恢复窗口大小和位置。"""
        settings = QSettings("douyin-kb", "MainWindow")
        geo = settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        state = settings.value("windowState")
        if state:
            self.restoreState(state)
        splitter = self.findChild(QSplitter)
        if splitter:
            sizes = settings.value("splitterSizes")
            if sizes:
                try:
                    splitter.setSizes([int(s) for s in sizes])
                except (TypeError, ValueError):
                    pass

    def _save_geometry(self) -> None:
        """保存窗口大小和位置到 QSettings。"""
        settings = QSettings("douyin-kb", "MainWindow")
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("windowState", self.saveState())
        splitter = self.findChild(QSplitter)
        if splitter:
            settings.setValue("splitterSizes", splitter.sizes())

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._worker is not None:
            self._worker.stop()
        self._save_geometry()
        super().closeEvent(event)
