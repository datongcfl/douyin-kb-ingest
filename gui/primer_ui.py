"""Primer 风格界面外壳。

只负责“外观 + 交互组织”，采集逻辑仍由 MainWindow + PipelineWorker 承担。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAccessible,
    QAccessibleEvent,
    QBrush,
    QColor,
    QFontDatabase,
    QIcon,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from . import theme as primer_theme
from .history_delegate import HistoryDelegate
from .obsidian_panel import ObsidianPanel
from .pipeline_worker import PIPELINE_ROOT
from .settings_page import SettingsPage

ENGINE_META = [
    ("local_sensevoice", "本地 SenseVoice", "离线运行，支持 CUDA GPU 加速", "本地"),
    ("xfyun_asr", "科大讯飞语音转写", "适合中文长视频与带口音音频", "云端"),
    ("ali_asr", "阿里云智能语音", "高并发批量转写速度最快", "云端"),
    ("tencent_asr", "腾讯云 ASR", "支持标点预测与多人对话区分", "云端"),
]
ENGINE_SHORT = {
    "local_sensevoice": "SenseVoice",
    "xfyun_asr": "科大讯飞",
    "ali_asr": "阿里云",
    "tencent_asr": "腾讯云",
}
MODE_OPTIONS = [
    ("喜欢列表", "like"),
    ("作品", "post"),
    ("收藏", "collect"),
    ("单条", "video"),
]
ENGINE_ALIASES = {
    "local": "local_sensevoice",
    "sensevoice": "local_sensevoice",
    "local_sensevoice": "local_sensevoice",
    "xfyun": "xfyun_asr",
    "xunfei": "xfyun_asr",
    "xfyun_asr": "xfyun_asr",
    "ali": "ali_asr",
    "aliyun": "ali_asr",
    "dashscope": "ali_asr",
    "ali_asr": "ali_asr",
    "tencent": "tencent_asr",
    "tx": "tencent_asr",
    "tencent_asr": "tencent_asr",
}
DOUYIN_URL_RE = re.compile(
    r"https?://(?:v\.douyin\.com|www\.douyin\.com|www\.iesdouyin\.com|share\.douyin\.com)/[^\s\"'<>]+",
    re.IGNORECASE,
)


class UrlTextEdit(QTextEdit):
    """链接输入框：Ctrl+Enter 提交，支持拖入 .txt。"""

    submit_requested = Signal()
    files_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if (
            event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and event.modifiers() & Qt.ControlModifier
        ):
            self.submit_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _txt_paths(mime) -> list[str]:
        if not mime.hasUrls():
            return []
        return [
            url.toLocalFile()
            for url in mime.urls()
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".txt")
        ]

    def dragEnterEvent(self, event) -> None:  # type: ignore[override]
        if self._txt_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # type: ignore[override]
        paths = self._txt_paths(event.mimeData())
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class PrimerShellMixin:
    """把 MainWindow 的界面替换为 Primer 外壳。"""

    # ------------------------------------------------------------------
    # 外壳
    # ------------------------------------------------------------------
    def _build_primer_shell(self) -> None:
        self.setMinimumSize(1120, 700)
        self.resize(1280, 860)

        root = QWidget()
        root.setObjectName("Root")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_primer_header())

        self._pages = QStackedWidget()
        self._pages.setObjectName("Pages")
        self._pages.addWidget(self._build_workspace_page())
        self._pages.addWidget(self._build_asr_page())
        self._pages.addWidget(self._build_obsidian_page())
        self._pages.addWidget(self._build_logs_page())
        self._pages.addWidget(self._build_settings_page())
        outer.addWidget(self._pages, 1)

        self.setCentralWidget(root)

        self._nav_group.idClicked.connect(self._switch_page)
        self._switch_page(0)
        self._apply_theme_from_settings()
        self._load_schedule_state()
        QApplication.clipboard().dataChanged.connect(self._refresh_clipboard)

    def _build_primer_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("Header")
        box = QVBoxLayout(header)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(20, 12, 20, 6)
        top.setSpacing(8)

        icon = QLabel()
        icon.setObjectName("AppIcon")
        icon.setFixedSize(24, 24)
        icon.setScaledContents(True)
        icon_path = Path(__file__).resolve().parent / "assets" / "app_icon_256.png"
        if icon_path.exists():
            icon.setPixmap(QIcon(str(icon_path)).pixmap(24, 24))
        else:
            icon.setText("◈")
        top.addWidget(icon)

        app_name = QLabel("抖音采集")
        app_name.setObjectName("RepoTitle")
        top.addWidget(app_name)

        top.addStretch(1)

        self._engine_badge = QLabel("SenseVoice")
        self._engine_badge.setObjectName("StatusChip")
        self._engine_badge.setToolTip("当前语音转录引擎")
        top.addWidget(self._engine_badge)

        self._sched_badge = QLabel("定时任务：已关闭")
        self._sched_badge.setObjectName("StatusChip")
        self._sched_badge.setToolTip("Windows 定时任务状态")
        top.addWidget(self._sched_badge)

        self._theme_btn = QPushButton("◐")
        self._theme_btn.setObjectName("IconButton")
        self._theme_btn.setFixedSize(30, 30)
        self._theme_btn.setCursor(Qt.PointingHandCursor)
        self._theme_btn.setAccessibleName("切换深浅主题")
        self._theme_btn.setToolTip("切换深浅主题")
        self._theme_btn.clicked.connect(self._toggle_theme)
        top.addWidget(self._theme_btn)

        box.addLayout(top)

        nav = QHBoxLayout()
        nav.setContentsMargins(12, 0, 12, 0)
        nav.setSpacing(2)
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[QPushButton] = []
        for idx, text in enumerate(("工作台", "转录与模型", "Obsidian 归档", "定时与日志", "设置")):
            btn = QPushButton(text)
            btn.setObjectName("Nav")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setAccessibleName(text)
            if idx == 0:
                btn.setChecked(True)
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            nav.addWidget(btn)
        nav.addStretch(1)
        box.addLayout(nav)
        return header

    def _switch_page(self, index: int) -> None:
        if not hasattr(self, "_pages"):
            return
        current = self._pages.currentIndex()
        if (
            current == 4
            and index != 4
            and hasattr(self, "_settings_page")
            and self._settings_page.is_dirty()
        ):
            reply = QMessageBox.question(
                self,
                "设置未保存",
                "设置页有未保存的修改，切换页签不会保存这些修改。是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                btn = self._nav_group.button(4)
                if btn is not None:
                    btn.setChecked(True)
                return
        self._pages.setCurrentIndex(index)

    # ------------------------------------------------------------------
    # 工作台
    # ------------------------------------------------------------------
    def _build_workspace_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(16)

        # 剪贴板提示 Banner
        self._clip_banner = QFrame()
        self._clip_banner.setObjectName("Banner")
        banner_lay = QHBoxLayout(self._clip_banner)
        banner_lay.setContentsMargins(12, 8, 12, 8)
        banner_lay.setSpacing(8)
        self._clip_btn = QPushButton("检测到剪贴板链接")
        self._clip_btn.setObjectName("BannerLink")
        self._clip_btn.setCursor(Qt.PointingHandCursor)
        self._clip_btn.clicked.connect(self._use_clipboard)
        banner_lay.addWidget(self._clip_btn, 1)
        clip_close = QPushButton("✕")
        clip_close.setObjectName("BannerClose")
        clip_close.setFixedSize(24, 24)
        clip_close.setToolTip("关闭提示")
        clip_close.setAccessibleName("关闭剪贴板提示")
        clip_close.clicked.connect(self._dismiss_clipboard)
        banner_lay.addWidget(clip_close)
        self._clip_banner.setVisible(False)
        lay.addWidget(self._clip_banner)

        # 输入卡片
        input_card = QFrame()
        input_card.setObjectName("Card")
        input_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._input_card = input_card
        input_box = QVBoxLayout(input_card)
        input_box.setContentsMargins(0, 0, 0, 0)
        input_box.setSpacing(0)

        input_header = QWidget()
        ih = QHBoxLayout(input_header)
        ih.setContentsMargins(12, 10, 12, 0)
        ih.setSpacing(8)
        self._url_label = QLabel("抖音链接")
        self._url_label.setObjectName("FieldLabel")
        ih.addWidget(self._url_label)
        ih.addStretch(1)
        input_hint = QLabel("一行一个")
        input_hint.setObjectName("Muted")
        ih.addWidget(input_hint)
        input_box.addWidget(input_header)

        self._url_edit = UrlTextEdit()
        self._url_edit.setObjectName("UrlInput")
        self._url_edit.setAcceptRichText(False)
        self._url_edit.setTabChangesFocus(True)
        self._url_edit.setAccessibleName("抖音链接输入")
        self._url_edit.setPlaceholderText(
            "粘贴链接 / 口令，或拖入 .txt 文件（Ctrl + Enter 提交）\n"
            "支持视频、主页、合集链接"
        )
        self._url_edit.setMinimumHeight(88)
        self._url_edit.setMaximumHeight(112)
        self._url_label.setBuddy(self._url_edit)
        self._url_edit.submit_requested.connect(self._on_start)
        self._url_edit.files_dropped.connect(self._import_url_files)
        input_box.addWidget(self._url_edit)

        footer = QFrame()
        footer.setObjectName("CardFooter")
        footer_lay = QHBoxLayout(footer)
        footer_lay.setContentsMargins(12, 8, 12, 8)
        footer_lay.setSpacing(8)

        mode_label = QLabel("下载模式")
        mode_label.setObjectName("Muted")
        footer_lay.addWidget(mode_label)

        self._mode_combo = QComboBox()
        for label, value in MODE_OPTIONS:
            self._mode_combo.addItem(label, value)
        self._mode_combo.setFixedWidth(104)
        self._mode_combo.setAccessibleName("下载模式")
        self._mode_combo.setToolTip("选择下载范围：喜欢列表 / 作品 / 收藏 / 单条链接")
        mode_label.setBuddy(self._mode_combo)
        footer_lay.addWidget(self._mode_combo)

        self._want_dl = self._make_chip("下载视频", True)
        self._want_dl.setToolTip("关闭后本次不下载，仅对已下载的视频补转写和入库")
        footer_lay.addWidget(self._want_dl)

        self._want_tr = self._make_chip("转写入库", True)
        self._want_tr.setToolTip("关闭后只下载视频，不转写、不写笔记")
        footer_lay.addWidget(self._want_tr)

        footer_lay.addStretch(1)

        self._import_btn = self._make_small_button("导入文件", "从 .txt 文件导入链接")
        self._import_btn.clicked.connect(self._import_urls)
        footer_lay.addWidget(self._import_btn)

        self._dedup_btn = self._make_small_button("去重", "去除输入框中重复的链接")
        self._dedup_btn.clicked.connect(self._dedup_urls)
        footer_lay.addWidget(self._dedup_btn)

        self._clear_input_btn = self._make_small_button("清空", "清空输入框")
        self._clear_input_btn.clicked.connect(self._clear_input)
        footer_lay.addWidget(self._clear_input_btn)

        divider = QFrame()
        divider.setObjectName("ToolbarDivider")
        divider.setFixedSize(1, 20)
        footer_lay.addWidget(divider)

        self._start_btn = QPushButton("开始入库")
        self._start_btn.setObjectName("Primary")
        self._start_btn.setMinimumHeight(32)
        self._start_btn.setCursor(Qt.PointingHandCursor)
        self._start_btn.clicked.connect(self._on_start)
        footer_lay.addWidget(self._start_btn)

        self._pause_btn = QPushButton("暂停")
        self._pause_btn.setEnabled(False)
        self._pause_btn.setToolTip("当前视频处理完后暂停；任务运行时可用")
        self._pause_btn.clicked.connect(self._on_pause_toggle)
        footer_lay.addWidget(self._pause_btn)

        self._stop_btn = QPushButton("停止")
        self._stop_btn.setObjectName("Danger")
        self._stop_btn.setEnabled(False)
        self._stop_btn.setToolTip("任务运行时可用；空闲时没有可停止的任务")
        self._stop_btn.clicked.connect(self._on_stop)
        footer_lay.addWidget(self._stop_btn)

        input_box.addWidget(footer)
        lay.addWidget(input_card)

        # 状态条
        status_card = QFrame()
        status_card.setObjectName("Card")
        status_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._status_card = status_card
        status_box = QVBoxLayout(status_card)
        status_box.setContentsMargins(16, 12, 16, 12)
        status_box.setSpacing(10)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self._live_dot = QLabel()
        self._live_dot.setObjectName("LiveDot")
        self._live_dot.setProperty("state", "idle")
        status_row.addWidget(self._live_dot)

        self._phase_label = QLabel("就绪，等待任务")
        self._phase_label.setObjectName("LiveMsg")
        status_row.addWidget(self._phase_label)

        self._detail_label = QLabel("")
        self._detail_label.setObjectName("Detail")
        self._detail_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        status_row.addWidget(self._detail_label, 1)

        self._stage_labels: list[QLabel] = []
        stages = ["1. 解析下载", "2. 语音转录", "3. LLM 提炼", "4. 写入归档"]
        self._stage_bases = list(stages)
        for idx, text in enumerate(stages):
            if idx:
                sep = QFrame()
                sep.setObjectName("StageSep")
                sep.setFixedSize(1, 12)
                status_row.addWidget(sep)
            stage = QLabel(f"○ {text}")
            stage.setObjectName("Stage")
            stage.setProperty("state", "idle")
            self._stage_labels.append(stage)
            status_row.addWidget(stage)

        status_box.addLayout(status_row)

        self._progress = QProgressBar()
        self._progress.setObjectName("ThinProgress")
        self._progress.setTextVisible(False)
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        status_box.addWidget(self._progress)

        self._current_url_label = QLabel("")
        self._current_url_label.setObjectName("Muted")
        self._current_url_label.setMaximumWidth(640)
        self._current_url_label.setVisible(False)
        status_box.addWidget(self._current_url_label)

        lay.addWidget(status_card)

        # 任务列表 + 笔记预览
        split = QSplitter(Qt.Horizontal)
        split.setObjectName("WorkspaceSplitter")
        split.setChildrenCollapsible(False)
        self._workspace_splitter = split

        history_card = QFrame()
        history_card.setObjectName("Card")
        history_box = QVBoxLayout(history_card)
        history_box.setContentsMargins(0, 0, 0, 0)
        history_box.setSpacing(0)

        history_header = QFrame()
        history_header.setObjectName("CardHeader")
        hh = QHBoxLayout(history_header)
        hh.setContentsMargins(14, 8, 14, 8)
        hh.setSpacing(8)
        hh_title = QLabel("最近入库任务")
        hh_title.setObjectName("SectionTitle")
        hh.addWidget(hh_title)
        self._history_count = QLabel("0")
        self._history_count.setObjectName("Counter")
        hh.addWidget(self._history_count)
        hh.addStretch(1)
        self._clear_hist_btn = QPushButton("清空")
        self._clear_hist_btn.setObjectName("Link")
        self._clear_hist_btn.clicked.connect(self._clear_history)
        hh.addWidget(self._clear_hist_btn)
        history_box.addWidget(history_header)

        self._history_empty = QLabel("还没有入库记录 · 完成一次采集后会出现在这里")
        self._history_empty.setObjectName("EmptyHint")
        self._history_empty.setWordWrap(True)
        history_box.addWidget(self._history_empty)

        self._history = QListWidget()
        self._history.setObjectName("HistoryList")
        self._history.setItemDelegate(
            HistoryDelegate(self._history, dark_provider=lambda: getattr(self, "_dark", False))
        )
        self._history.setUniformItemSizes(True)
        self._history.setSpacing(0)
        self._history.setAccessibleName("最近入库任务")
        self._history.setWordWrap(True)
        self._history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._history.itemSelectionChanged.connect(self._on_history_selected)
        history_box.addWidget(self._history, 1)
        split.addWidget(history_card)

        preview_card = QFrame()
        preview_card.setObjectName("Card")
        preview_box = QVBoxLayout(preview_card)
        preview_box.setContentsMargins(0, 0, 0, 0)
        preview_box.setSpacing(0)

        preview_header = QFrame()
        preview_header.setObjectName("CardHeader")
        ph = QHBoxLayout(preview_header)
        ph.setContentsMargins(14, 8, 14, 8)
        ph.setSpacing(8)
        ph_title = QLabel("笔记预览")
        ph_title.setObjectName("SectionTitle")
        ph.addWidget(ph_title)
        ph.addStretch(1)
        self._copy_preview_btn = QPushButton("复制 MD")
        self._copy_preview_btn.setObjectName("Link")
        self._copy_preview_btn.clicked.connect(self._copy_preview)
        ph.addWidget(self._copy_preview_btn)
        preview_box.addWidget(preview_header)

        preview_body = QWidget()
        pb = QVBoxLayout(preview_body)
        pb.setContentsMargins(14, 12, 14, 14)
        pb.setSpacing(6)
        self._preview_title = QLabel("暂无笔记")
        self._preview_title.setObjectName("SectionTitle")
        self._preview_title.setWordWrap(True)
        pb.addWidget(self._preview_title)

        self._preview_body = QPlainTextEdit()
        self._preview_body.setObjectName("NotePreview")
        self._preview_body.setReadOnly(True)
        self._preview_body.setPlaceholderText("选择左侧任务，或完成一次入库后在这里查看笔记内容。")
        pb.addWidget(self._preview_body, 1)
        preview_box.addWidget(preview_body, 1)
        split.addWidget(preview_card)

        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([640, 420])
        lay.addWidget(split, 1)
        return page

    # ------------------------------------------------------------------
    # 转录与模型
    # ------------------------------------------------------------------
    def _build_asr_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(16)

        title = QLabel("转录与模型")
        title.setObjectName("PageTitle")
        lay.addWidget(title)
        sub = QLabel("选择默认语音识别后端，切换后下一次任务生效")
        sub.setObjectName("Muted")
        lay.addWidget(sub)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self._engine_group = QButtonGroup(self)
        self._engine_group.setExclusive(True)
        self._engine_buttons: dict[str, QPushButton] = {}

        for idx, (provider, name, desc, kind) in enumerate(ENGINE_META):
            btn = self._make_engine_card(provider, name, desc, kind)
            self._engine_group.addButton(btn)
            self._engine_buttons[provider] = btn
            btn.clicked.connect(lambda checked, p=provider: self._on_engine_clicked(p, checked))
            grid.addWidget(btn, idx // 2, idx % 2)
        lay.addLayout(grid)

        self._engine_status = QLabel("当前使用：SenseVoice")
        self._engine_status.setObjectName("Muted")
        lay.addWidget(self._engine_status)

        note = QLabel(
            "说明：云端引擎需要在“设置”页填写对应密钥；未配置时任务会按配置自动降级。"
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Obsidian
    # ------------------------------------------------------------------
    def _build_obsidian_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("Obsidian 归档")
        title.setObjectName("PageTitle")
        header.addWidget(title)
        self._obsidian_path_label = QLabel("")
        self._obsidian_path_label.setObjectName("Muted")
        self._obsidian_path_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        header.addWidget(self._obsidian_path_label, 1)

        open_btn = QPushButton("打开目录")
        open_btn.clicked.connect(lambda: self._open_dir("kb"))
        header.addWidget(open_btn)

        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(lambda: self._obsidian_panel.refresh())
        header.addWidget(refresh_btn)
        lay.addLayout(header)

        sub = QLabel("已导出的 Markdown 笔记；双击可在系统中打开")
        sub.setObjectName("Muted")
        lay.addWidget(sub)

        card = QFrame()
        card.setObjectName("Card")
        card_box = QVBoxLayout(card)
        card_box.setContentsMargins(12, 12, 12, 12)
        self._obsidian_panel = ObsidianPanel(self)
        self._obsidian_panel.open_requested.connect(self._on_note_open)
        panel_toolbar = self._obsidian_panel.findChild(QToolBar)
        if panel_toolbar is not None:
            panel_toolbar.setObjectName("ObsidianToolbar")
            panel_toolbar.hide()
        card_box.addWidget(self._obsidian_panel)
        lay.addWidget(card, 1)
        return page

    # ------------------------------------------------------------------
    # 定时与日志
    # ------------------------------------------------------------------
    def _build_logs_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        title = QLabel("定时与日志")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        sched_card = QFrame()
        sched_card.setObjectName("Card")
        sc = QHBoxLayout(sched_card)
        sc.setContentsMargins(16, 12, 16, 12)
        sc.setSpacing(12)

        sched_text = QVBoxLayout()
        sched_text.setSpacing(2)
        sched_title = QLabel("后台定时巡检")
        sched_title.setObjectName("SectionTitle")
        sched_text.addWidget(sched_title)
        self._sched_state_label = QLabel("正在读取任务状态…")
        self._sched_state_label.setObjectName("Muted")
        sched_text.addWidget(self._sched_state_label)
        sc.addLayout(sched_text, 1)

        sched_btn = QPushButton("打开任务计划")
        sched_btn.clicked.connect(self._open_task_scheduler)
        sc.addWidget(sched_btn)
        lay.addWidget(sched_card)

        tools_card = QFrame()
        tools_card.setObjectName("Card")
        tc = QHBoxLayout(tools_card)
        tc.setContentsMargins(12, 10, 12, 10)
        tc.setSpacing(8)
        for text, slot in (
            ("下载目录", lambda: self._open_dir("download")),
            ("日志目录", lambda: self._open_dir("log")),
            ("知识库", lambda: self._open_dir("kb")),
            ("失败重试", self._show_failed_dialog),
            ("体检", self._show_preflight),
            ("模型", self._start_model_download),
            ("登录/刷新", self._start_login),
            ("关于", self._show_about),
        ):
            btn = self._make_small_button(text, text)
            btn.clicked.connect(slot)
            tc.addWidget(btn)

        self._cookie_status_label = QLabel("Cookie：检查中…")
        self._cookie_status_label.setObjectName("CookieStatus")
        tc.addWidget(self._cookie_status_label)

        check_cookie = self._make_small_button("检查 Cookie", "重新检查登录态")
        check_cookie.clicked.connect(self._check_cookie_status)
        tc.addWidget(check_cookie)
        tc.addStretch(1)
        lay.addWidget(tools_card)

        log_card = QFrame()
        log_card.setObjectName("Card")
        log_box = QVBoxLayout(log_card)
        log_box.setContentsMargins(0, 0, 0, 0)
        log_box.setSpacing(0)

        log_header = QFrame()
        log_header.setObjectName("CardHeader")
        lh = QHBoxLayout(log_header)
        lh.setContentsMargins(14, 8, 14, 8)
        lh.setSpacing(8)
        lh_title = QLabel("运行日志")
        lh_title.setObjectName("SectionTitle")
        lh.addWidget(lh_title)
        lh.addStretch(1)

        lh.addWidget(QLabel("筛选"))
        self._log_filter_combo = QComboBox()
        self._log_filter_combo.addItems(["全部", "下载", "转写", "入库", "错误"])
        self._log_filter_combo.setFixedWidth(88)
        self._log_filter_combo.currentIndexChanged.connect(self._apply_log_filter)
        lh.addWidget(self._log_filter_combo)

        self._autoscroll_btn = self._make_small_button("自动滚动", "日志自动滚动到底部")
        self._autoscroll_btn.setCheckable(True)
        self._autoscroll_btn.setChecked(True)
        self._autoscroll_btn.toggled.connect(self._on_autoscroll_toggled)
        lh.addWidget(self._autoscroll_btn)

        self._export_log_btn = self._make_small_button("导出", "导出当前日志")
        self._export_log_btn.clicked.connect(self._export_log)
        lh.addWidget(self._export_log_btn)

        self._clear_log_btn = self._make_small_button("清空", "清空日志窗口")
        self._clear_log_btn.clicked.connect(self._clear_log)
        lh.addWidget(self._clear_log_btn)
        log_box.addWidget(log_header)

        self._log = QPlainTextEdit()
        self._log.setObjectName("Log")
        self._log.setAccessibleName("运行日志")
        self._log.setReadOnly(True)
        self._log.setLineWrapMode(QPlainTextEdit.NoWrap)
        self._log.setMaximumBlockCount(5000)
        self._log.setPlaceholderText("任务开始后，这里会显示实时日志")
        families = set(QFontDatabase.families())
        for family in ("Cascadia Mono", "Consolas", "Microsoft YaHei UI"):
            if family in families:
                font = self._log.font()
                font.setFamily(family)
                font.setPointSize(9)
                self._log.setFont(font)
                break
        log_box.addWidget(self._log, 1)
        lay.addWidget(log_card, 1)
        return page

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------
    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._settings_page = SettingsPage(self._config_path, self)
        self._settings_page.saved.connect(self._on_settings_saved)
        lay.addWidget(self._settings_page)
        return page

    def _on_settings_saved(self) -> None:
        self._update_config_label()
        self._apply_config_to_ui()
        if hasattr(self, "_detail_label"):
            self._detail_label.setText("设置已保存")
        self._announce("设置已保存")

    def _announce(self, text: str, alert: bool = False) -> None:
        """把关键状态变化发给读屏；重复文本不刷屏。"""
        if not text or not hasattr(self, "_phase_label"):
            return
        if text == getattr(self, "_last_announced", ""):
            return
        self._last_announced = text
        self._phase_label.setAccessibleName(text)
        event_type = QAccessible.Event.Alert if alert else QAccessible.Event.NameChanged
        QAccessible.updateAccessibility(QAccessibleEvent(self._phase_label, event_type))

    # ------------------------------------------------------------------
    # 小部件与主题
    # ------------------------------------------------------------------
    @staticmethod
    def _make_small_button(text: str, tooltip: str = "") -> QPushButton:
        btn = QPushButton(text)
        if tooltip:
            btn.setToolTip(tooltip)
        return btn

    def _make_engine_card(self, provider: str, name: str, desc: str, kind: str) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("EngineCard")
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(86)
        btn.setAccessibleName(f"{name}（{kind}）")
        btn.setToolTip(f"{name}（{kind}）：{desc}")

        box = QVBoxLayout(btn)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel(name)
        title.setObjectName("EngineTitle")
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        top.addWidget(title)
        top.addStretch(1)
        badge = QLabel(kind)
        badge.setObjectName("Chip")
        badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        top.addWidget(badge)
        box.addLayout(top)

        sub = QLabel(desc)
        sub.setObjectName("EngineDesc")
        sub.setWordWrap(True)
        sub.setAttribute(Qt.WA_TransparentForMouseEvents)
        box.addWidget(sub)
        box.addStretch(1)
        return btn

    def _make_chip(self, label: str, checked: bool) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("Chip")
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setText(f"{label} · {'开' if checked else '关'}")
        btn.setAccessibleName(label)
        btn.toggled.connect(lambda value, b=btn, name=label: b.setText(f"{name} · {'开' if value else '关'}"))
        return btn

    def _settings(self) -> QSettings:
        return QSettings("douyin-kb", "MainWindow")

    def _apply_theme_from_settings(self) -> None:
        dark = str(self._settings().value("theme", "light")) == "dark"
        self._dark = dark
        app = QApplication.instance()
        if app is not None:
            primer_theme.apply_theme(app, dark)
        if hasattr(self, "_theme_btn"):
            self._theme_btn.setText("☀" if dark else "◐")
            self._theme_btn.setToolTip("切换到浅色主题" if dark else "切换到深色主题")

    def _toggle_theme(self) -> None:
        self._dark = not getattr(self, "_dark", False)
        self._settings().setValue("theme", "dark" if self._dark else "light")
        app = QApplication.instance()
        if app is not None:
            primer_theme.apply_theme(app, self._dark)
        if hasattr(self, "_theme_btn"):
            self._theme_btn.setText("☀" if self._dark else "◐")
            self._theme_btn.setToolTip("切换到浅色主题" if self._dark else "切换到深色主题")
        for widget in self.findChildren(QLabel):
            self._repolish(widget)
        for widget in self.findChildren(QPushButton):
            self._repolish(widget)
        if hasattr(self, "_history"):
            self._history.viewport().update()
        self._refresh_history_colors()

    @staticmethod
    def _repolish(widget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    # ------------------------------------------------------------------
    # 运行状态 / 阶段
    # ------------------------------------------------------------------
    def _apply_running_state(self, running: bool) -> None:
        if hasattr(self, "_start_btn"):
            self._start_btn.setText("入库中…" if running else "开始入库")
        if running:
            self._set_live_state("running", "处理中")
        elif getattr(self, "_stage_idx", -1) < 0:
            self._set_live_state("idle", "就绪，等待任务")

    def _set_live_state(self, state: str, message: str | None = None) -> None:
        if hasattr(self, "_live_dot"):
            self._live_dot.setProperty("state", state)
            self._repolish(self._live_dot)
        if message and hasattr(self, "_phase_label"):
            self._phase_label.setText(message)

    def _mark_stage(self, index: int, error: bool = False) -> None:
        self._stage_idx = index
        marks = {"done": "✓", "active": "●", "error": "!", "idle": "○"}
        for i, label in enumerate(getattr(self, "_stage_labels", [])):
            if i < index:
                state = "done"
            elif i == index:
                state = "error" if error else "active"
            else:
                state = "idle"
            label.setProperty("state", state)
            base = getattr(self, "_stage_bases", [])[i] if i < len(getattr(self, "_stage_bases", [])) else ""
            label.setText(f"{marks[state]} {base}".strip())
            self._repolish(label)

    def _finish_stages(self, ok: bool) -> None:
        if not hasattr(self, "_stage_labels"):
            return
        mark = "✓" if ok else "!"
        state = "done" if ok else "error"
        for i, label in enumerate(self._stage_labels):
            label.setProperty("state", state)
            base = self._stage_bases[i] if i < len(getattr(self, "_stage_bases", [])) else ""
            label.setText(f"{mark} {base}".strip())
            self._repolish(label)
        self._stage_idx = len(self._stage_labels)
        self._set_live_state("done" if ok else "error", "完成" if ok else "异常结束")

    def _sync_stage_from_phase(self, phase: str) -> None:
        text = phase or ""
        if any(key in text for key in ("下载", "解析", "链接")):
            self._mark_stage(0)
        elif any(key in text for key in ("转写", "转录", "分段", "语音")):
            self._mark_stage(1)
        elif any(key in text for key in ("LLM", "提炼", "加工", "分析")):
            self._mark_stage(2)
        elif any(key in text for key in ("入库", "归档", "写入", "导出")):
            self._mark_stage(3)

    # ------------------------------------------------------------------
    # 历史任务 / 笔记预览
    # ------------------------------------------------------------------
    def _config_json(self) -> dict:
        path = getattr(self, "_config_path", None)
        if path is None:
            return {}
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _inbox_dir(self) -> Path:
        cfg = self._config_json()
        inbox = (cfg.get("knowledge_base") or {}).get("inbox_dir", "")
        return Path(inbox) if inbox else PIPELINE_ROOT / "downloaded"

    def _load_recent_notes(self) -> None:
        if not hasattr(self, "_history"):
            return
        self._history.clear()
        inbox = self._inbox_dir()
        files: list[Path] = []
        if inbox.exists():
            files = sorted(inbox.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]
        for path in files:
            try:
                mtime = datetime.fromtimestamp(path.stat().st_mtime).strftime("%H:%M")
            except OSError:
                mtime = ""
            self._history_add(
                title=self._pretty_note_title(path),
                meta=f"已入库 · {mtime}",
                path=path,
                status="ok",
                select=False,
            )
        self._update_history_count()
        if self._history.count():
            self._history.setCurrentRow(0)
        else:
            self._preview_title.setText("暂无笔记")
            self._preview_body.setPlainText("")

    @staticmethod
    def _pretty_note_title(path: Path) -> str:
        name = path.stem
        name = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", name)
        name = re.sub(r"_\d{6,}$", "", name)
        return name or path.stem

    def _history_add(
        self,
        title: str,
        meta: str,
        body: str = "",
        path: Path | None = None,
        status: str = "ok",
        select: bool = True,
    ) -> None:
        if not hasattr(self, "_history"):
            return
        if path is not None:
            for i in range(self._history.count()):
                existing = self._history.item(i).data(Qt.UserRole) or {}
                if existing.get("path") == str(path):
                    return
        data = {
            "title": title,
            "meta": meta,
            "body": body,
            "path": str(path) if path else "",
            "status": status,
        }
        prefix = "已入库" if status == "ok" else "失败"
        item = QListWidgetItem(f"{prefix}  {title}\n{meta}")
        item.setData(Qt.UserRole, data)
        item.setToolTip(title)
        self._style_history_item(item, status)
        self._history.insertItem(0, item)
        while self._history.count() > 60:
            self._history.takeItem(self._history.count() - 1)
        self._update_history_count()
        if select:
            self._history.setCurrentItem(item)

    def _style_history_item(self, item: QListWidgetItem, status: str) -> None:
        tokens = primer_theme.DARK if getattr(self, "_dark", False) else primer_theme.LIGHT
        color = tokens["danger"] if status != "ok" else tokens["fg"]
        item.setForeground(QBrush(QColor(color)))

    def _refresh_history_colors(self) -> None:
        if not hasattr(self, "_history"):
            return
        for i in range(self._history.count()):
            item = self._history.item(i)
            data = item.data(Qt.UserRole) or {}
            self._style_history_item(item, str(data.get("status", "ok")))

    def _update_history_count(self) -> None:
        if hasattr(self, "_history_count"):
            self._history_count.setText(str(self._history.count()))
        if hasattr(self, "_history_empty"):
            self._history_empty.setVisible(self._history.count() == 0)

    def _on_history_selected(self) -> None:
        item = self._history.currentItem() if hasattr(self, "_history") else None
        if item is None:
            return
        data = item.data(Qt.UserRole) or {}
        title = str(data.get("title", ""))
        body = str(data.get("body", ""))
        path = data.get("path", "")
        if path:
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
                body = self._strip_front_matter(text)
            except Exception:
                pass
        self._preview_title.setText(title or "笔记预览")
        self._preview_body.setPlainText(body[:8000] if body else "（这条任务没有可预览的正文）")
        self._preview_body.moveCursor(QTextCursor.Start)

    @staticmethod
    def _strip_front_matter(text: str) -> str:
        if text.startswith("---"):
            end = text.find("\n---", 3)
            if end != -1:
                return text[end + 4 :].lstrip("\n")
        return text

    def _copy_preview(self) -> None:
        if hasattr(self, "_preview_body"):
            QApplication.clipboard().setText(self._preview_body.toPlainText())

    def _clear_history(self) -> None:
        if hasattr(self, "_history"):
            self._history.clear()
        self._update_history_count()
        if hasattr(self, "_preview_title"):
            self._preview_title.setText("暂无笔记")
            self._preview_body.setPlainText("")

    def _add_exported_history(self, payload: dict) -> None:
        note_path = payload.get("note_path") or payload.get("path") or ""
        path = Path(note_path) if note_path else None
        title = self._pretty_note_title(path) if path else (
            payload.get("message") or f"视频 {payload.get('aweme_id', '')}"
        )
        engine = ENGINE_SHORT.get(self._current_engine(), "转录")
        meta = f"{engine} · {datetime.now().strftime('%H:%M')}"
        self._history_add(title=title, meta=meta, path=path, status="ok")

    def _add_failed_history(self, payload: dict, label: str) -> None:
        aweme_id = payload.get("aweme_id", "")
        error = payload.get("error") or payload.get("message") or "未知错误"
        title = f"视频 {aweme_id} {label}" if aweme_id else label
        meta = str(error)[:120]
        self._history_add(title=title, meta=meta, body=str(error), status="fail")

    # ------------------------------------------------------------------
    # 剪贴板
    # ------------------------------------------------------------------
    def _refresh_clipboard(self) -> None:
        if not hasattr(self, "_clip_banner") or getattr(self, "_worker", None) is not None:
            return
        text = QApplication.clipboard().text() or ""
        match = DOUYIN_URL_RE.search(text)
        if not match:
            return
        url = match.group(0).rstrip("，。,.;；)】]")
        if url == getattr(self, "_clip_text", ""):
            return
        if url == getattr(self, "_clip_dismissed", ""):
            return
        self._clip_text = url
        self._clip_btn.setText(f"检测到剪贴板链接：{url[:72]} · 点击立即入库")
        self._clip_banner.setVisible(True)

    def _use_clipboard(self) -> None:
        url = getattr(self, "_clip_text", "")
        if url and hasattr(self, "_url_edit"):
            current = self._url_edit.toPlainText().strip()
            merged = f"{current}\n{url}".strip() if current else url
            self._url_edit.setPlainText(merged)
            self._url_edit.moveCursor(QTextCursor.End)
            self._url_edit.setFocus()
        if hasattr(self, "_clip_banner"):
            self._clip_banner.setVisible(False)

    def _dismiss_clipboard(self) -> None:
        if hasattr(self, "_clip_banner"):
            self._clip_banner.setVisible(False)
        self._clip_dismissed = getattr(self, "_clip_text", "")

    # ------------------------------------------------------------------
    # 引擎与定时状态
    # ------------------------------------------------------------------
    @staticmethod
    def _canonical_engine(provider: str) -> str:
        return ENGINE_ALIASES.get((provider or "").lower(), "local_sensevoice")

    def _current_engine(self) -> str:
        cfg = self._config_json()
        provider = (cfg.get("transcribe") or {}).get("provider", "local_sensevoice")
        return self._canonical_engine(str(provider))

    def _load_engine_state(self) -> None:
        if not hasattr(self, "_engine_buttons"):
            return
        provider = self._current_engine()
        btn = self._engine_buttons.get(provider)
        if btn is not None:
            btn.setChecked(True)
        short = ENGINE_SHORT.get(provider, provider)
        if hasattr(self, "_engine_status"):
            self._engine_status.setText(f"当前使用：{short}　·　下一次任务生效")
        if hasattr(self, "_engine_badge"):
            self._engine_badge.setText(short)
        self._engine_badge.setToolTip(f"当前语音转录引擎：{short}")

    def _on_engine_clicked(self, provider: str, checked: bool) -> None:
        if not checked:
            return
        path = getattr(self, "_config_path", None)
        if path is None:
            return
        settings_page = getattr(self, "_settings_page", None)
        if settings_page is not None and settings_page.is_dirty():
            reply = QMessageBox.question(
                self,
                "设置页有未保存修改",
                "设置页里有未保存的修改。切换引擎会重新加载设置页并丢弃这些修改，是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self._load_engine_state()
                return
        cfg = self._config_json()
        transcribe = cfg.setdefault("transcribe", {})
        transcribe["provider"] = provider
        if provider != "local_sensevoice":
            fallback = "tencent_asr" if provider != "tencent_asr" else "xfyun_asr"
            transcribe["fallback_provider"] = fallback
        try:
            self._write_config_json(Path(path), cfg)
        except Exception as exc:
            if hasattr(self, "_engine_status"):
                self._engine_status.setText(f"写入配置失败：{exc}")
            self._load_engine_state()
            return
        short = ENGINE_SHORT.get(provider, provider)
        if settings_page is not None:
            settings_page.reload()
        if hasattr(self, "_engine_status"):
            self._engine_status.setText(f"已切换为 {short}　·　下一次任务生效")
        if hasattr(self, "_engine_badge"):
            self._engine_badge.setText(short)
        if hasattr(self, "_detail_label"):
            self._detail_label.setText(f"转录引擎已切换为 {short}")

    @staticmethod
    def _write_config_json(path: Path, data: dict) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def _load_schedule_state(self) -> None:
        enabled = False
        detail = "未查询到计划任务"
        try:
            proc = subprocess.run(
                ["schtasks", "/query", "/tn", "抖音知识库采集", "/fo", "list"],
                capture_output=True,
                text=True,
                encoding="gbk",
                errors="replace",
                timeout=6,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode == 0:
                if "已禁用" in out or "Disabled" in out:
                    detail = "已安装（当前禁用）"
                elif "正在运行" in out or "Running" in out:
                    enabled = True
                    detail = "已启用（正在运行）"
                else:
                    enabled = True
                    detail = "已启用"
            else:
                detail = "未安装或查询失败"
        except Exception as exc:
            detail = f"查询失败：{exc}"

        if hasattr(self, "_sched_badge"):
            self._sched_badge.setText("定时任务：已启用" if enabled else "定时任务：已关闭")
            self._sched_badge.setToolTip(detail)
        if hasattr(self, "_sched_state_label"):
            self._sched_state_label.setText(f"每晚 22:00 自动处理 input/ 待入库链接 · {detail}")

    @staticmethod
    def _open_task_scheduler() -> None:
        try:
            subprocess.Popen(["mmc", "taskschd.msc"], shell=False)
        except Exception:
            pass

    def _set_obsidian_path_label(self) -> None:
        if not hasattr(self, "_obsidian_path_label"):
            return
        path = self._inbox_dir()
        exists_note = "" if path.exists() else "（目录尚未创建，下次入库会自动建立）"
        self._obsidian_path_label.setText(f"归档目录：{path}{exists_note}")
        self._obsidian_path_label.setToolTip(str(path))
        self._obsidian_path_label.setMaximumWidth(720)
