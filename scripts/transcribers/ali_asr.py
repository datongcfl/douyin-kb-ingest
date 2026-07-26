"""阿里云 DashScope Fun-ASR 适配器（paraformer-v2 模型）。

使用 dashscope SDK，支持本地文件直接上传，无需 OSS。
"""

import logging
import os
from http import HTTPStatus
from pathlib import Path
from typing import Any

from .base import (
    Transcriber,
    TranscriberFactory,
    TranscriptResult,
    ProviderNotAvailableError,
)

logger = logging.getLogger(__name__)


@TranscriberFactory.register("ali_asr")
class AliASRTranscriber(Transcriber):
    """阿里云 DashScope ASR — Fun-ASR / paraformer-v2。"""

    PROVIDER_NAME = "aliyun"

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self._api_key = str(
            config.get("ali_api_key", "")
            or os.environ.get(config.get("ali_api_key_env", "") or "DASHSCOPE_API_KEY", "")
        ).strip()
        self._model = str(config.get("ali_model", "fun-asr")).strip()

    def initialize(self) -> bool:
        if not self._api_key:
            logger.warning("阿里云 ASR 配置不完整，需要 ali_api_key 或 DASHSCOPE_API_KEY 环境变量")
            return False
        try:
            import dashscope  # noqa: F401
        except ImportError:
            logger.warning("未安装 dashscope，请运行: pip install dashscope")
            return False

        dashscope.api_key = self._api_key  # type: ignore[attr-defined]
        self._initialized = True
        logger.info("阿里云 DashScope ASR 初始化成功，模型=%s", self._model)
        return True

    def transcribe(self, audio_path: Path) -> TranscriptResult:
        if not self._initialized:
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, error="未初始化", success=False)

        duration = self._get_audio_duration(audio_path)
        if not audio_path.exists() or audio_path.stat().st_size <= 0:
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                    error="音频文件不存在或为空", success=False)

        try:
            from dashscope.audio.asr import Transcription

            logger.info("阿里云 ASR 提交: %d bytes, %.1fs, model=%s",
                        audio_path.stat().st_size, duration, self._model)

            task = Transcription.async_call(
                model=self._model,
                file_urls=[str(audio_path)],
            )

            if not hasattr(task, 'output') or not task.output:
                raise ProviderNotAvailableError(f"提交任务失败: {task.message if hasattr(task, 'message') else '未知'}")

            task_id = task.output.task_id
            logger.info("阿里云 ASR 任务已创建, task_id=%s", task_id)

            result = Transcription.wait(task=task_id)
            if result.status_code != HTTPStatus.OK:
                raise ProviderNotAvailableError(f"转写失败: {result.message}")

            output = result.output
            if not output:
                return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                        error="返回结果为空", success=False)

            # task_status: SUCCEEDED / FAILED
            if output.get("task_status") != "SUCCEEDED":
                return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                        error=f"任务状态异常: {output.get('task_status')}", success=False)

            # Parse results — fun-asr returns transcription_url or inline text
            results_list = output.get("results", [])
            all_text: list[str] = []
            for item in results_list:
                text = item.get("transcription", "") or item.get("transcription_url", "") or ""
                if text and not text.startswith("http"):
                    all_text.append(text)

            full_text = "\n".join(all_text)
            if not full_text.strip():
                return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                        error="转写结果为空", success=False)

            sentences = [s.strip() for s in full_text.replace("。", "。\n").split("\n") if s.strip()]
            formatted = "\n".join(sentences)

            return TranscriptResult(
                text=formatted,
                segments=[{"start": 0, "end": duration, "text": formatted, "confidence": 0.90}],
                provider=self.PROVIDER_NAME,
                duration=duration,
                confidence=0.90,
                success=True,
            )

        except ProviderNotAvailableError:
            raise
        except Exception as exc:
            logger.exception("阿里云 ASR 失败")
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                    error=str(exc), success=False)

    def supports_duration(self, duration_seconds: float) -> bool:
        # Fun-ASR 支持最长 6 小时
        return duration_seconds <= 21600

    def close(self) -> None:
        self._initialized = False
