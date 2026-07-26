"""转写适配器基类。

所有转写 provider 必须实现 Transcriber 基类，统一输出格式。
"""
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class TranscriptResult:
    """统一的转写结果格式。"""
    text: str
    segments: list[dict[str, Any]] = field(default_factory=list)
    provider: str = "unknown"
    duration: float = 0.0
    confidence: Optional[float] = None
    error: Optional[str] = None
    success: bool = True

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "segments": self.segments,
            "provider": self.provider,
            "duration": self.duration,
            "confidence": self.confidence,
            "error": self.error,
            "success": self.success,
        }


class Transcriber(ABC):
    """转写适配器基类。"""

    PROVIDER_NAME = "base"

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self._initialized = False

    @abstractmethod
    def initialize(self) -> bool:
        """初始化转写器。返回 True 表示初始化成功。"""
        pass

    @abstractmethod
    def transcribe(self, audio_path: Path) -> TranscriptResult:
        """转写音频文件。"""
        pass

    @abstractmethod
    def supports_duration(self, duration_seconds: float) -> bool:
        """检查是否支持指定时长的音频。"""
        pass

    def is_initialized(self) -> bool:
        return self._initialized

    def close(self) -> None:
        """清理资源。"""
        pass

    # -- shared helpers for subclasses ---------------------------------------

    @staticmethod
    def _find_ffprobe(config: dict[str, Any]) -> str | None:
        """Locate ffprobe: configured path first, then PATH, then None."""
        import shutil

        ffprobe = shutil.which("ffprobe")
        configured = config.get("ffmpeg_path", "")
        if configured:
            configured_dir = Path(configured).parent if configured else None
            if configured_dir and configured_dir.exists():
                ffprobe_exe = configured_dir / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
                if ffprobe_exe.exists():
                    ffprobe = str(ffprobe_exe)
        return ffprobe

    def _get_audio_duration(self, audio_path: Path) -> float:
        """Get audio duration in seconds via ffprobe. Returns 0.0 on failure."""
        import subprocess

        ffprobe = self._find_ffprobe(self.config)
        if not ffprobe:
            return 0.0
        try:
            result = subprocess.run(
                [ffprobe, "-v", "quiet", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
                capture_output=True, text=True,
            )
            return float(result.stdout.strip()) if result.stdout.strip() else 0.0
        except Exception:
            return 0.0


class TranscriberFactory:
    """转写器工厂，根据配置创建对应的转写器。"""

    _registry: dict[str, type[Transcriber]] = {}

    @classmethod
    def register(cls, provider_name: str):
        def decorator(subclass: type[Transcriber]):
            cls._registry[provider_name] = subclass
            return subclass
        return decorator

    @classmethod
    def create(cls, provider_name: str, config: dict[str, Any]) -> Optional[Transcriber]:
        provider_name = provider_name.lower()
        if provider_name in cls._registry:
            return cls._registry[provider_name](config)

        aliases = {
            "local": "local_sensevoice",
            "sensevoice": "local_sensevoice",
            "xfyun": "xfyun_asr",
            "xunfei": "xfyun_asr",
            "tencent": "tencent_asr",
            "tx": "tencent_asr",
            "aliyun": "ali_asr",
            "ali": "ali_asr",
            "dashscope": "ali_asr",
        }
        if provider_name in aliases:
            provider_class = cls._registry.get(aliases[provider_name])
            return provider_class(config) if provider_class else None

        return None

    @classmethod
    def list_providers(cls) -> list[str]:
        return list(cls._registry.keys())


class TranscriptionError(Exception):
    """转写错误异常。"""
    pass


class ProviderNotAvailableError(TranscriptionError):
    """Provider 不可用异常（用于降级）。"""
    pass


class AudioTooLongError(TranscriptionError):
    """音频过长异常。"""
    pass
