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
        ("transcribe.provider",              "主转写引擎", "combo:local_sensevoice|xfyun_asr|ali_asr|tencent_asr"),
        ("transcribe.fallback_provider",     "降级引擎", "combo:none|local_sensevoice|xfyun_asr|tencent_asr"),
        ("transcribe.allow_local_fallback",  "允许本地兜底", "bool"),
        ("transcribe.language",              "语言", "combo:zh|en|autodialect"),
        ("transcribe.preprocess_audio",      "预处理音频 (ffmpeg)", "bool"),
        ("transcribe.ffmpeg_path",           "FFmpeg 路径", "text"),
        ("transcribe.chunk_seconds",         "分段秒数", "text"),
        ("transcribe.max_duration_seconds",  "最大时长（秒）", "text"),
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
        ("llm.backend",                      "LLM 后端", "combo:deepseek|claude|ollama|openai_compatible|auto"),
        ("llm.api_key",                      "API Key", "text"),
        ("llm.api_key_env",                  "API Key 环境变量", "text"),
        ("llm.model",                        "模型名", "text"),
        ("llm.base_url",                     "API 地址", "text"),
        ("llm.max_tokens",                   "最大 Token 数", "text"),
        ("llm.temperature",                  "温度 (0-2)", "text"),
        ("llm.ollama_model",                "Ollama 模型名", "text"),
        ("llm.prompt_template",             "长文本提示词模板", "multiline"),
        ("llm.short_prompt_template",       "短文本提示词模板", "multiline"),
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

PROVIDER_ALIASES = {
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
    "none": "none",
}


def canonical_provider(value) -> str:
    text = str(value or "").strip()
    return PROVIDER_ALIASES.get(text.lower(), text)


SECRET_KEYS = {
    "transcribe.xfyun_api_key",
    "transcribe.xfyun_api_secret",
    "transcribe.tencent_secret_key",
    "transcribe.ali_api_key",
    "llm.api_key",
}

COMBO_LABELS = {
    "downloader.mode": {
        "like": "喜欢列表",
        "post": "作品",
        "collect": "收藏",
        "video": "单条链接",
    },
    "downloader.downloader_mode": {
        "inline": "内嵌（推荐）",
        "subprocess": "外部进程",
    },
    "transcribe.language": {
        "zh": "中文",
        "en": "英文",
        "autodialect": "自动识别",
    },
    "transcribe.device": {
        "cpu": "CPU",
        "cuda": "GPU",
        "auto": "自动",
    },
    "transcribe.xfyun_language": {
        "autodialect": "自动方言",
        "autominor": "自动中英混合",
    },
    "transcribe.ali_model": {
        "fun-asr": "Fun-ASR",
        "paraformer-v2": "Paraformer v2",
    },
    "llm.backend": {
        "deepseek": "DeepSeek",
        "claude": "Claude",
        "ollama": "Ollama",
        "openai_compatible": "OpenAI 兼容 / 自定义",
        "auto": "自动",
    },
}


class ConfigDialog(QDialog):
    """兼容壳：旧配置弹窗已废弃，配置统一在设置页编辑。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        path: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("配置已迁移")
        self.resize(420, 150)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        msg = QLabel("配置已迁移到主窗口的“设置”页。请关闭此窗口，点击顶部“设置”。")
        msg.setWordWrap(True)
        lay.addWidget(msg)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        lay.addWidget(close_btn, 0)

    def saved_path(self) -> Optional[Path]:
        return None
