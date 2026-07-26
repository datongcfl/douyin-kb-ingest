"""转写适配层模块。

支持多种转写 provider，统一输出格式。

用法：
    from scripts.transcribers import TranscriberFactory, TranscriptResult

    factory = TranscriberFactory()
    transcriber = factory.create("xfyun", config)
    transcriber.initialize()
    result = transcriber.transcribe(audio_path)
"""

from .base import (
    Transcriber,
    TranscriberFactory,
    TranscriptResult,
    TranscriptionError,
    ProviderNotAvailableError,
    AudioTooLongError,
)

from .local_sensevoice import LocalSenseVoiceTranscriber
from .xfyun_asr import XunfeiASRTranscriber
from .tencent_asr import TencentASRTranscriber
from .ali_asr import AliASRTranscriber  # noqa: F401 - registers via decorator

__all__ = [
    "Transcriber",
    "TranscriberFactory",
    "TranscriptResult",
    "TranscriptionError",
    "ProviderNotAvailableError",
    "AudioTooLongError",
    "LocalSenseVoiceTranscriber",
    "XunfeiASRTranscriber",
    "TencentASRTranscriber",
    "AliASRTranscriber",
]
