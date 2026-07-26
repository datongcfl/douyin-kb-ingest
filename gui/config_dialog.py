"""Edit the common fields in config/kb_ingest.json.

Field types:
    text  — QLineEdit
    bool  — QCheckBox
    dir   — QLineEdit + browse button
    combo — QComboBox with pipe-separated choices (label "字段名 (opt1|opt2|opt3)")
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

# -- Field definitions ---------------------------------------------------------
# format: (config_path, label, kind)
# kind: "text" | "bool" | "dir" | "combo:opt1|opt2|opt3"

_FIELD_GROUPS: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("下载器", [
        ("downloader.download_dir",          "下载目录", "dir"),
        ("downloader.target_url",            "默认抖音 URL", "text"),
        ("downloader.mode",                  "默认模式", "combo:like|post|collect|video"),
        ("downloader.max_items",             "每次最多抓取数", "text"),
        ("downloader.thread",                "线程数", "text"),
        ("downloader.downloader_mode",       "下载器模式", "combo:inline|subprocess"),
        ("downloader.cookie_file",           "Cookie 文件路径", "text"),
        ("downloader.persist_cookies_in_config", "Cookie 存入 YAML 配置", "bool"),
        ("downloader.manual_urls_path",      "手动链接文件路径", "text"),
        ("downloader.show_warnings",         "显示警告", "bool"),
    ]),
    ("转写-通用", [
        ("transcribe.provider",              "转录 Provider (选完去对应标签页配密钥)", "combo:xfyun|tencent|aliyun|local"),
        ("transcribe.fallback_provider",     "降级 Provider", "combo:none|local|xfyun"),
        ("transcribe.allow_local_fallback",  "允许本地兜底", "bool"),
        ("transcribe.language",              "语言", "combo:zh|en|autodialect"),
        ("transcribe.preprocess_audio",      "预处理音频 (ffmpeg)", "bool"),
        ("transcribe.ffmpeg_path",           "FFmpeg 路径", "text"),
        ("transcribe.chunk_seconds",         "分段秒数", "text"),
        ("transcribe.max_duration_seconds",  "最大时长秒数 (0=不限)", "text"),
        ("transcribe.device",                "计算设备", "combo:cpu|cuda|auto"),
    ]),
    ("转写-讯飞", [
        ("transcribe.xfyun_app_id",          "讯飞 APP ID", "text"),
        ("transcribe.xfyun_api_key",         "讯飞 API Key", "text"),
        ("transcribe.xfyun_api_secret",      "讯飞 API Secret", "text"),
        ("transcribe.xfyun_language",        "讯飞语言", "combo:autodialect|autominor"),
        ("transcribe.xfyun_poll_interval_seconds", "轮询间隔(秒)", "text"),
        ("transcribe.xfyun_timeout_seconds", "超时(秒)", "text"),
    ]),
    ("转写-腾讯", [
        ("transcribe.tencent_secret_id",     "腾讯 SecretId", "text"),
        ("transcribe.tencent_secret_key",    "腾讯 SecretKey", "text"),
        ("transcribe.tencent_region",        "腾讯 Region", "text"),
    ]),
    ("转写-本地", [
        ("transcribe.sensevoice_model",      "SenseVoice 模型名", "text"),
        ("transcribe.local_max_duration_seconds", "本地最大时长(秒)", "text"),
    ]),
    ("转写-阿里", [
        ("transcribe.ali_api_key",           "DashScope API Key", "text"),
        ("transcribe.ali_model",             "模型名", "combo:fun-asr|paraformer-v2"),
    ]),
    ("LLM 加工", [
        ("llm.enabled",                      "启用 LLM 加工", "bool"),
        ("llm.backend",                      "LLM 后端", "combo:deepseek|claude|ollama|auto"),
        ("llm.api_key",                      "API Key", "text"),
        ("llm.model",                        "模型名", "text"),
        ("llm.base_url",                     "API 地址", "text"),
        ("llm.max_tokens",                   "最大 Token 数", "text"),
        ("llm.temperature",                  "温度 (0-2)", "text"),
        ("llm.ollama_model",                "Ollama 模型名", "text"),
        ("llm.prompt_template",             "长文本提示词模板 (留空=默认)", "text"),
        ("llm.short_prompt_template",       "短文本提示词模板 (留空=默认)", "text"),
    ]),
    ("知识库", [
        ("knowledge_base.inbox_dir",         "Inbox 目录", "dir"),
    ]),
    ("运行时", [
        ("runtime.max_items_per_run",        "单次最多处理数", "text"),
        ("runtime.max_downloads_per_run",    "单次最多下载数", "text"),
        ("runtime.cleanup_after_export",     "导出后删除本地媒体", "bool"),
        ("runtime.cleanup_duplicate_downloads", "删除重复下载", "bool"),
    ]),
]


class ConfigDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget] = None,
        path: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑配置")
        self.resize(820, 700)

        self._path = path
        self._fields: dict[str, QLineEdit | QCheckBox | QComboBox] = {}
        self._field_labels: dict[str, QLabel] = {}
        self._field_wraps: dict[str, QWidget] = {}
        self._saved: Optional[Path] = None

        self._build_ui()
        if self._path and self._path.exists():
            self._load()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        # 搜索框
        search_layout = QHBoxLayout()
        search_layout.addWidget(QLabel("搜索:"))
        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("输入关键词过滤配置项…")
        self._search_edit.textChanged.connect(self._on_search_changed)
        search_layout.addWidget(self._search_edit)
        layout.addLayout(search_layout)

        self._tab_widget = QTabWidget()

        for tab_name, fields in _FIELD_GROUPS:
            tab = QWidget()
            form = QFormLayout(tab)
            for key, label, kind in fields:
                lbl = QLabel(label + ":")
                if kind.startswith("combo:"):
                    choices = kind[6:].split("|")
                    edit = QComboBox()
                    edit.addItems(choices)
                    edit.setMinimumWidth(200)
                    form.addRow(lbl, edit)
                    self._field_wraps[key] = edit
                elif kind == "dir":
                    edit = QLineEdit()
                    edit.setMinimumWidth(400)
                    wrap = QHBoxLayout()
                    wrap.addWidget(edit)
                    btn = QPushButton("浏览...")
                    btn.clicked.connect(lambda _c, e=edit: self._browse_dir(e))
                    wrap.addWidget(btn)
                    wrap_w = QWidget()
                    wrap_w.setLayout(wrap)
                    form.addRow(lbl, wrap_w)
                    self._field_wraps[key] = wrap_w
                elif kind == "bool":
                    edit = QCheckBox()
                    form.addRow(lbl, edit)
                    self._field_wraps[key] = edit
                else:
                    edit = QLineEdit()
                    edit.setMinimumWidth(400)
                    form.addRow(lbl, edit)
                    self._field_wraps[key] = edit
                self._fields[key] = edit
                self._field_labels[key] = lbl
            self._tab_widget.addTab(tab, tab_name)

        layout.addWidget(self._tab_widget)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _on_search_changed(self, text: str) -> None:
        text = text.strip().lower()
        for key, label in self._field_labels.items():
            match = not text or text in label.text().lower() or text in key.lower()
            label.setVisible(match)
            wrap = self._field_wraps.get(key)
            if wrap:
                wrap.setVisible(match)

    def _browse_dir(self, edit: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择目录", edit.text())
        if d:
            edit.setText(d)

    def _load(self) -> None:
        try:
            cfg = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.warning(self, "配置读取失败", str(exc))
            return

        for key, edit in self._fields.items():
            val = cfg
            for part in key.split("."):
                if isinstance(val, dict):
                    val = val.get(part, "")
                else:
                    val = ""
            if isinstance(edit, QCheckBox):
                edit.setChecked(bool(val))
            elif isinstance(edit, QComboBox):
                idx = edit.findText(str(val))
                if idx >= 0:
                    edit.setCurrentIndex(idx)
                elif edit.count() > 0:
                    edit.setCurrentIndex(0)
            else:
                edit.setText(str(val) if val is not None else "")

    def _on_save(self) -> None:
        if self._path is None:
            p, _ = QFileDialog.getSaveFileName(
                self, "保存配置文件", "", "JSON (*.json)"
            )
            if not p:
                return
            self._path = Path(p)

        try:
            cfg = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            QMessageBox.warning(self, "配置读取失败",
                                f"无法读取配置文件 {self._path}，取消保存。")
            self.reject()
            return

        for key, edit in self._fields.items():
            parts = key.split(".")
            node = cfg
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            if isinstance(edit, QCheckBox):
                node[parts[-1]] = edit.isChecked()
            elif isinstance(edit, QComboBox):
                node[parts[-1]] = edit.currentText()
            else:
                text = edit.text().strip()
                original = node.get(parts[-1])
                if isinstance(original, bool):
                    node[parts[-1]] = text.lower() in {"true", "1", "yes"}
                elif isinstance(original, (int, float)) and text:
                    try:
                        node[parts[-1]] = int(text) if isinstance(original, int) else float(text)
                    except ValueError:
                        node[parts[-1]] = text
                else:
                    node[parts[-1]] = text

        self._path.write_text(
            json.dumps(cfg, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        self._saved = self._path
        self.accept()

    def saved_path(self) -> Optional[Path]:
        return self._saved
