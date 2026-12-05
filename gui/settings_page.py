"""Primer 风格设置页。

字段定义复用 config_dialog 的 _FIELD_GROUPS，避免两套配置结构漂移。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .config_dialog import _FIELD_GROUPS, COMBO_LABELS, SECRET_KEYS, canonical_provider

GROUP_LABELS = {
    "下载器": "下载器",
    "转写-通用": "转写 · 通用",
    "转写-讯飞": "转写 · 讯飞",
    "转写-腾讯": "转写 · 腾讯",
    "转写-本地": "转写 · 本地",
    "转写-阿里": "转写 · 阿里",
    "LLM 加工": "LLM 加工",
    "知识库": "知识库",
    "运行时": "运行时",
}

GROUP_DESCRIPTIONS = {
    "下载器": "链接解析、下载目录与并发。当前使用内嵌下载器，无需外部仓库。",
    "转写-通用": "主转写引擎、降级策略、音频预处理与计算设备。",
    "转写-讯飞": "科大讯飞语音转写凭证；留空时该引擎不可用。",
    "转写-腾讯": "腾讯云 ASR 凭证与地域。",
    "转写-本地": "本地 SenseVoice 模型与最长处理时长。",
    "转写-阿里": "阿里云 DashScope 语音识别配置。",
    "LLM 加工": "转写后的结构化提炼；留空 API Key 时使用本地兜底或跳过。",
    "知识库": "Markdown 笔记写入的 Obsidian 目录。",
    "运行时": "单次处理上限与下载文件清理策略。",
}

FIELD_CAPTIONS = {
    "downloader.download_dir": "原始视频暂存目录，归档后按保留策略清理。",
    "downloader.target_url": "喜欢/收藏模式使用的抖音主页链接。",
    "downloader.mode": "喜欢列表/作品/收藏用于主页；单条链接用于单个视频。",
    "downloader.downloader_mode": "内嵌模式使用内置 Playwright；外部进程需要单独安装下载器。",
    "downloader.cookie_file": "登录态文件；留空时只读取 YAML 中的 Cookie。",
    "transcribe.provider": "主引擎；云端失败时按“降级引擎”继续尝试。",
    "transcribe.fallback_provider": "主引擎不可用时的第二选择。",
    "transcribe.preprocess_audio": "用 ffmpeg 统一为 16kHz 单声道，提升转写稳定性。",
    "llm.enabled": "关闭后只保存转写文本，不做结构化提炼。",
    "llm.api_key": "也可用环境变量注入，避免写入配置文件。",
    "llm.api_key_env": "环境变量名；留空则只使用上面的 API Key。",
    "llm.prompt_template": "留空使用内置模板；长文本与短文本可分别配置。",
    "knowledge_base.inbox_dir": "下一次成功入库会自动创建该目录。",
    "runtime.cleanup_after_export": "开启后，成功入库的原始视频按保留期清理。",
}

BOOL_TEXTS = {
    "downloader.persist_cookies_in_config": "启用",
    "downloader.show_warnings": "启用",
    "transcribe.allow_local_fallback": "启用",
    "transcribe.preprocess_audio": "启用",
    "llm.enabled": "启用",
    "runtime.cleanup_after_export": "启用",
    "runtime.cleanup_duplicate_downloads": "启用",
}

PROVIDER_LABELS = {
    "local_sensevoice": "本地 SenseVoice",
    "xfyun_asr": "科大讯飞",
    "ali_asr": "阿里云",
    "tencent_asr": "腾讯云",
    "none": "不使用",
}


def _get_nested(cfg: dict, dotted: str):
    node = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return ""
        node = node.get(part, "")
    return node


def _set_nested(cfg: dict, dotted: str, value) -> None:
    parts = dotted.split(".")
    node = cfg
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


class SettingsPage(QWidget):
    saved = Signal()

    def __init__(self, path: Optional[Path] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._path = Path(path) if path else None
        self._fields: dict[str, QWidget] = {}
        self._wraps: dict[str, QWidget] = {}
        self._field_labels: dict[str, QLabel] = {}
        self._loading = False
        self._dirty = False

        self._build_ui()
        self.reload()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 24)
        outer.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("设置")
        title.setObjectName("PageTitle")
        title_box.addWidget(title)
        header.addLayout(title_box, 1)

        self._path_label = QLabel("")
        self._path_label.setObjectName("Muted")
        self._path_label.setMaximumWidth(360)
        self._path_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        header.addWidget(self._path_label)

        self._copy_path_btn = QPushButton("复制路径")
        self._copy_path_btn.setObjectName("Link")
        self._copy_path_btn.setToolTip("复制完整配置文件路径")
        self._copy_path_btn.setAccessibleName("复制配置路径")
        self._copy_path_btn.clicked.connect(self._copy_path)
        header.addWidget(self._copy_path_btn)

        self._open_path_btn = QPushButton("打开目录")
        self._open_path_btn.setObjectName("Link")
        self._open_path_btn.setToolTip("在文件管理器中打开配置文件所在目录")
        self._open_path_btn.setAccessibleName("打开配置目录")
        self._open_path_btn.clicked.connect(self._open_path_dir)
        header.addWidget(self._open_path_btn)
        outer.addLayout(header)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索设置项（标签或 key）…")
        self._search.setAccessibleName("搜索设置项")
        self._search.setClearButtonEnabled(True)
        self._search.setMinimumWidth(300)
        self._search.setMaximumWidth(420)
        search_row.addWidget(self._search)
        search_row.addStretch(1)
        outer.addLayout(search_row)

        body = QHBoxLayout()
        body.setSpacing(14)

        nav_card = QFrame()
        nav_card.setObjectName("Card")
        nav_card.setMinimumWidth(180)
        nav_card.setMaximumWidth(220)
        nav_box = QVBoxLayout(nav_card)
        nav_box.setContentsMargins(0, 0, 0, 0)
        nav_box.setSpacing(0)

        nav_header = QFrame()
        nav_header.setObjectName("CardHeader")
        nh = QHBoxLayout(nav_header)
        nh.setContentsMargins(12, 8, 12, 8)
        nav_title = QLabel("设置分类")
        nav_title.setObjectName("SectionTitle")
        nh.addWidget(nav_title)
        nav_box.addWidget(nav_header)

        self._nav = QListWidget()
        self._nav.setObjectName("SettingsNav")
        self._nav.setAccessibleName("设置分类")
        self._nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._nav.currentRowChanged.connect(self._on_nav_changed)
        nav_box.addWidget(self._nav, 1)
        body.addWidget(nav_card)

        self._field_group_index: dict[str, int] = {}
        for group_index, (group, fields) in enumerate(_FIELD_GROUPS):
            for key, _label, _kind in fields:
                self._field_group_index[key] = group_index
        search_choices = [
            f"{label} ({key})"
            for _group, fields in _FIELD_GROUPS
            for key, label, _kind in fields
        ]
        self._search_completer = QCompleter(search_choices, self)
        self._search_completer.setCaseSensitivity(Qt.CaseInsensitive)
        self._search_completer.setFilterMode(Qt.MatchContains)
        self._search.setCompleter(self._search_completer)
        self._search_completer.activated[str].connect(self._jump_to_search)
        self._search.returnPressed.connect(lambda: self._jump_to_search(self._search.text()))

        form_card = QFrame()
        form_card.setObjectName("Card")
        form_box = QVBoxLayout(form_card)
        form_box.setContentsMargins(0, 0, 0, 0)
        form_box.setSpacing(0)

        self._stack = QStackedWidget()
        self._stack.setObjectName("SettingsStack")
        for group, fields in _FIELD_GROUPS:
            self._nav.addItem(QListWidgetItem(GROUP_LABELS.get(group, group)))
            self._stack.addWidget(self._build_group_page(group, fields))
        form_box.addWidget(self._stack, 1)
        body.addWidget(form_card, 1)

        outer.addLayout(body, 1)

        footer = QFrame()
        footer.setObjectName("Card")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(14, 10, 14, 10)
        foot.setSpacing(10)
        self._status = QLabel("已加载当前配置")
        self._status.setObjectName("Muted")
        foot.addWidget(self._status, 1)

        self._cancel_btn = QPushButton("放弃更改")
        self._cancel_btn.setToolTip("放弃未保存修改，重新加载当前配置")
        self._cancel_btn.clicked.connect(self._on_cancel)
        foot.addWidget(self._cancel_btn)

        self._save_btn = QPushButton("保存")
        self._save_btn.setObjectName("Primary")
        self._save_btn.clicked.connect(self._on_save)
        foot.addWidget(self._save_btn)
        outer.addWidget(footer)

        self._nav.setCurrentRow(0)

    def _build_group_page(self, group: str, fields: list[tuple[str, str, str]]) -> QWidget:
        page = QWidget()
        page_box = QVBoxLayout(page)
        page_box.setContentsMargins(20, 18, 22, 24)
        page_box.setSpacing(12)

        title = QLabel(GROUP_LABELS.get(group, group))
        title.setObjectName("GroupTitle")
        page_box.addWidget(title)

        desc_text = GROUP_DESCRIPTIONS.get(group, "")
        if desc_text:
            desc = QLabel(desc_text)
            desc.setObjectName("Muted")
            desc.setWordWrap(True)
            page_box.addWidget(desc)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        for key, label, kind in fields:
            field, wrap = self._make_field(key, label, kind)
            self._fields[key] = field
            self._wraps[key] = wrap

            field_label = QLabel(label)
            field_label.setObjectName("FieldLabel")
            field_label.setWordWrap(True)
            field_label.setMinimumWidth(170)
            field_label.setMaximumWidth(230)
            field_label.setBuddy(field)
            self._field_labels[key] = field_label
            form.addRow(field_label, wrap)

        page_box.addLayout(form)
        page_box.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("SettingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(page)
        return scroll

    def _make_field(self, key: str, label: str, kind: str) -> tuple[QWidget, QWidget]:
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)

        field: QWidget
        if kind.startswith("combo:"):
            choices = kind[6:].split("|")
            edit = QComboBox()
            labels = COMBO_LABELS.get(key, {})
            for choice in choices:
                edit.addItem(labels.get(choice, PROVIDER_LABELS.get(choice, choice)), choice)
            edit.setMinimumWidth(260)
            field = edit
            box.addWidget(edit)
        elif kind == "dir":
            row = QHBoxLayout()
            row.setSpacing(8)
            edit = QLineEdit()
            edit.setMinimumWidth(320)
            row.addWidget(edit, 1)
            browse = QPushButton("浏览…")
            browse.clicked.connect(lambda _c, e=edit: self._browse_dir(e))
            row.addWidget(browse)
            box.addLayout(row)
            field = edit
        elif kind == "bool":
            edit = QCheckBox(BOOL_TEXTS.get(key, "启用"))
            field = edit
            box.addWidget(edit)
        elif kind == "multiline":
            edit = QPlainTextEdit()
            edit.setPlaceholderText("留空使用默认模板")
            edit.setMinimumHeight(76)
            edit.setMaximumHeight(120)
            field = edit
            box.addWidget(edit)
        else:
            edit = QLineEdit()
            edit.setMinimumWidth(320)
            field = edit
            if key in SECRET_KEYS:
                edit.setEchoMode(QLineEdit.Password)
                row = QHBoxLayout()
                row.setSpacing(8)
                row.addWidget(edit, 1)
                reveal = QPushButton("显示")
                reveal.setCheckable(True)
                reveal.setAccessibleName(f"显示 {label}")
                reveal.setToolTip(f"显示或隐藏 {label}")

                def _toggle_echo(checked: bool, e=edit, b=reveal) -> None:
                    e.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password)
                    b.setText("隐藏" if checked else "显示")

                reveal.toggled.connect(_toggle_echo)
                row.addWidget(reveal)
                box.addLayout(row)
            else:
                box.addWidget(edit)

        field.setAccessibleName(label)
        field.setToolTip(label)

        caption_text = FIELD_CAPTIONS.get(key, "")
        if caption_text:
            caption = QLabel(caption_text)
            caption.setObjectName("FieldCaption")
            caption.setWordWrap(True)
            box.addWidget(caption)

        if isinstance(field, QLineEdit):
            field.textChanged.connect(self._mark_dirty)
        elif isinstance(field, QPlainTextEdit):
            field.textChanged.connect(self._mark_dirty)
        elif isinstance(field, QCheckBox):
            field.toggled.connect(self._mark_dirty)
        elif isinstance(field, QComboBox):
            field.currentIndexChanged.connect(self._mark_dirty)

        return field, wrap

    # ------------------------------------------------------------------
    def set_path(self, path: Optional[Path]) -> None:
        new_path = Path(path) if path else None
        if new_path != self._path:
            self._path = new_path
            self.reload()
        else:
            self._update_path_label()

    def _update_path_label(self) -> None:
        if self._path:
            self._path_label.setText(f"配置文件：{self._path.name}")
            self._path_label.setToolTip(str(self._path))
            self._path_label.setAccessibleName(f"当前配置文件：{self._path}")
        else:
            self._path_label.setText("尚未选择配置文件")
            self._path_label.setToolTip("")
            self._path_label.setAccessibleName("尚未选择配置文件")

    def reload(self) -> None:
        self._update_path_label()
        if self._path is None or not self._path.exists():
            self._status.setText("未找到配置文件")
            return
        try:
            cfg = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._status.setText(f"读取失败：{exc}")
            return

        self._loading = True
        try:
            for key, field in self._fields.items():
                value = _get_nested(cfg, key)
                if isinstance(field, QCheckBox):
                    field.setChecked(bool(value))
                elif isinstance(field, QComboBox):
                    text = str(value)
                    if key in {"transcribe.provider", "transcribe.fallback_provider"}:
                        text = canonical_provider(text)
                    idx = field.findData(text)
                    if idx < 0:
                        idx = field.findText(str(value))
                    field.setCurrentIndex(idx if idx >= 0 else 0)
                elif isinstance(field, QPlainTextEdit):
                    field.setPlainText("" if value is None else str(value))
                    field.moveCursor(QTextCursor.Start)
                elif isinstance(field, QLineEdit):
                    field.setText("" if value is None else str(value))
                    field.setCursorPosition(0)
        finally:
            self._loading = False
        self._dirty = False
        self._status.setText("已加载当前配置")

    def is_dirty(self) -> bool:
        return self._dirty

    def _mark_dirty(self) -> None:
        if self._loading:
            return
        self._dirty = True
        self._status.setText("有未保存的修改")

    def _browse_dir(self, edit: QLineEdit) -> None:
        start = edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "选择目录", start)
        if chosen:
            edit.setText(chosen)

    def focus_key(self, key: str) -> bool:
        """切到包含指定配置键的分组，并把焦点放到控件上。"""
        index = self._field_group_index.get(key)
        if index is None:
            return False
        self._nav.setCurrentRow(index)
        self._stack.setCurrentIndex(index)
        field = self._fields.get(key)
        if field is not None:
            field.setFocus()
        return True

    def _jump_to_search(self, text: str) -> None:
        key = text.strip()
        if key.endswith(")") and "(" in key:
            key = key.rsplit("(", 1)[1][:-1].strip()
        index = self._field_group_index.get(key)
        if index is not None:
            self._nav.setCurrentRow(index)

    def _copy_path(self) -> None:
        if self._path is None:
            self._status.setText("尚未选择配置文件")
            return
        QApplication.clipboard().setText(str(self._path))
        self._status.setText("配置路径已复制")

    def _open_path_dir(self) -> None:
        if self._path is None:
            self._status.setText("尚未选择配置文件")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._path.parent)))

    def _on_cancel(self) -> None:
        self.reload()
        self._dirty = False
        self._status.setText("已恢复为上次保存的配置")

    def _on_nav_changed(self, index: int) -> None:
        if index >= 0:
            self._stack.setCurrentIndex(index)

    def _on_save(self) -> None:
        if self._path is None:
            chosen, _ = QFileDialog.getSaveFileName(self, "保存配置文件", "", "JSON (*.json)")
            if not chosen:
                return
            self._path = Path(chosen)

        try:
            cfg = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            QMessageBox.warning(
                self,
                "配置读取失败",
                f"无法读取配置文件 {self._path}，本次未保存。",
            )
            return

        for key, field in self._fields.items():
            original = _get_nested(cfg, key)
            if isinstance(field, QCheckBox):
                value = field.isChecked()
            elif isinstance(field, QComboBox):
                value = field.currentData()
                if value is None:
                    value = field.currentText()
            elif isinstance(field, QPlainTextEdit):
                value = field.toPlainText().strip()
            else:
                text = field.text().strip()
                if isinstance(original, bool):
                    value = text.lower() in {"true", "1", "yes"}
                elif isinstance(original, int) and text:
                    try:
                        value = int(text)
                    except ValueError:
                        value = text
                elif isinstance(original, float) and text:
                    try:
                        value = float(text)
                    except ValueError:
                        value = text
                else:
                    value = text
            _set_nested(cfg, key, value)

        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

        self._status.setText("已保存")
        self.reload()
        self._status.setText("已保存")
        self.saved.emit()
