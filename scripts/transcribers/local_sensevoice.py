"""本地 SenseVoice-Small 转写适配器。"""
import logging
import os
import re
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from .base import (
    Transcriber,
    TranscriberFactory,
    TranscriptResult,
    ProviderNotAvailableError,
)

logger = logging.getLogger(__name__)


@TranscriberFactory.register("local_sensevoice")
class LocalSenseVoiceTranscriber(Transcriber):
    """本地 SenseVoice-Small 转写适配器。"""

    PROVIDER_NAME = "local_sensevoice"

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self._model = None
        self._model_name = ""
        self._device = "cpu"

    def initialize(self) -> bool:
        try:
            from funasr import AutoModel
        except ImportError as exc:
            logger.warning("未安装 funasr，本地转写不可用: %s", exc)
            return False

        model_name = self.config.get("sensevoice_model", "iic/SenseVoiceSmall")
        self._device = self.config.get("device", "cpu")

        try:
            logger.info("加载 SenseVoice 模型: %s, device: %s", model_name, self._device)
            self._model = AutoModel(
                model=model_name,
                trust_remote_code=True,
                device=self._device,
                disable_update=True,
            )
            self._model_name = model_name
            self._initialized = True
            logger.info("SenseVoice 模型加载成功")
            return True
        except Exception as exc:
            logger.error("SenseVoice 模型加载失败: %s", exc)
            return False

    def transcribe(self, audio_path: Path) -> TranscriptResult:
        if not self._model:
            return TranscriptResult(
                text="",
                provider=self.PROVIDER_NAME,
                error="模型未初始化",
                success=False,
            )

        chunk_seconds = self.config.get("chunk_seconds", 300)
        max_duration = self.config.get("local_max_duration_seconds", self.config.get("max_duration_seconds", 300))

        duration = self._get_audio_duration(audio_path)
        if duration > max_duration:
            return TranscriptResult(
                text="",
                provider=self.PROVIDER_NAME,
                duration=duration,
                error=f"音频时长 {duration:.1f} 秒超过最大限制 {max_duration} 秒",
                success=False,
            )

        all_texts = []
        all_segments = []
        empty_reason = ""

        if duration > 600:
            chunks = self._split_audio(audio_path, chunk_seconds)
            logger.info("长视频分块处理：%.1f秒 → %d块", duration, len(chunks))
            if not chunks:
                return TranscriptResult(
                    text="",
                    provider=self.PROVIDER_NAME,
                    duration=duration,
                    error="长音频分块失败：未能生成可转写的音频片段",
                    success=False,
                )
        else:
            chunks = [(audio_path, 0.0)]

        try:
            for i, (chunk_path, offset) in enumerate(chunks):
                logger.info("转写片段 [%d/%d]，偏移 %.0fs", i + 1, len(chunks), offset)
                try:
                    lang = self.config.get("language", "zh") or "zh"
                    result = self._model.generate(input=str(chunk_path), language=lang)
                    raw_output = result[0] if isinstance(result, list) and result else {"text": ""}
                    raw_text = raw_output.get("text", "")

                    clean_text = self._clean_tags(raw_text)
                    if clean_text:
                        all_texts.append(clean_text)

                        for seg in self._parse_segments(raw_text, offset):
                            all_segments.append(seg)
                    elif "<|nospeech|>" in raw_text or "<|BGM|>" in raw_text:
                        empty_reason = "未检测到人声（可能只有背景音乐）"

                except Exception as chunk_exc:
                    logger.warning("片段 [%d/%d] 转写失败: %s", i + 1, len(chunks), chunk_exc)
        finally:
            if len(chunks) > 1:
                for chunk_path, _ in chunks:
                    if chunk_path != audio_path:
                        chunk_path.unlink(missing_ok=True)

        return TranscriptResult(
            text="\n".join(all_texts),
            segments=all_segments,
            provider=self.PROVIDER_NAME,
            duration=duration,
            confidence=None,
            success=True,
            empty_reason=empty_reason if not all_texts else "",
        )

    def supports_duration(self, duration_seconds: float) -> bool:
        max_duration = self.config.get("local_max_duration_seconds", self.config.get("max_duration_seconds", 300))
        return duration_seconds <= max_duration

    def _split_audio(self, audio_path: Path, chunk_seconds: int) -> list[tuple[Path, float]]:
        """Split a 16 kHz mono WAV without asking ffmpeg to write segment files.

        Windows can deny ffmpeg's segment muxer write access to a temp folder.
        Reading/writing PCM frames with the standard library avoids that failure
        and keeps exact frame offsets for transcription timestamps.
        """
        if audio_path.suffix.lower() == ".wav":
            try:
                tmpdir = Path(tempfile.mkdtemp(prefix="douyin-asr-chunks-"))
                chunks: list[tuple[Path, float]] = []
                with wave.open(str(audio_path), "rb") as source:
                    params = source.getparams()
                    frames_per_chunk = max(1, int(source.getframerate() * max(1, chunk_seconds)))
                    index = 0
                    while True:
                        frames = source.readframes(frames_per_chunk)
                        if not frames:
                            break
                        destination = tmpdir / f"chunk_{index:04d}.wav"
                        with wave.open(str(destination), "wb") as output:
                            # The preprocessed WAV is written through ffmpeg stdout, so
                            # its header can report an unknown 0x7fffffff frame count.
                            # Never copy that nframes value into each new chunk.
                            output.setnchannels(params.nchannels)
                            output.setsampwidth(params.sampwidth)
                            output.setframerate(params.framerate)
                            output.setcomptype(params.comptype, params.compname)
                            output.writeframes(frames)
                        chunks.append((destination, index * float(chunk_seconds)))
                        index += 1
                if chunks:
                    return chunks
                logger.warning("WAV 分块结果为空: %s", audio_path)
                return []
            except Exception as exc:
                logger.warning("WAV 分块失败: %s", exc)
                return []

        try:
            import subprocess

            # Reuse base-class ffprobe finder (ffmpeg lives next to ffprobe)
            ffprobe = self._find_ffprobe(self.config)
            ffmpeg = None
            if ffprobe:
                ffmpeg = str(Path(ffprobe).parent / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
                if not Path(ffmpeg).exists():
                    ffmpeg = None
            if not ffmpeg:
                import shutil
                ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                logger.warning("未找到 ffmpeg，无法切分非 WAV 音频")
                return []

            tmpdir = Path(tempfile.mkdtemp(prefix="douyin-asr-chunks-"))
            pattern = tmpdir / "chunk_%04d.wav"

            cmd = [
                ffmpeg, "-y", "-i", str(audio_path),
                "-vn", "-ac", "1", "-ar", "16000",
                "-f", "segment", "-segment_time", str(chunk_seconds),
                "-reset_timestamps", "1",
                str(pattern),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            chunks = sorted(tmpdir.glob("chunk_*.wav"))
            if proc.returncode != 0 or not chunks:
                logger.warning("ffmpeg 切分失败: %s", (proc.stderr or "")[-800:])
                return []
            return [(chunk, index * float(chunk_seconds)) for index, chunk in enumerate(chunks)]
        except Exception as exc:
            logger.warning("音频分块失败: %s", exc)
            return []

    def _clean_tags(self, text: str) -> str:
        text = re.sub(r"<\|\w+\|>", "", text)
        text = re.sub(r"<\|\d+\.\d+\|>", "", text)
        return text.strip()

    def _parse_segments(self, raw_text: str, offset: float) -> list[dict[str, Any]]:
        segments = []
        if not raw_text:
            return segments

        sentences = re.split(r"[。！？\.\!\?]+", raw_text)
        sentences = [s.strip() for s in sentences if s.strip()]

        if not sentences:
            return segments

        avg_duration_per_sentence = 3.0
        for i, sentence in enumerate(sentences):
            clean_sentence = self._clean_tags(sentence)
            if not clean_sentence:
                continue
            start = offset + i * avg_duration_per_sentence
            end = start + avg_duration_per_sentence
            segments.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "text": clean_sentence,
                "confidence": 0.9,
            })

        return segments

    def close(self) -> None:
        if self._model:
            del self._model
            self._model = None
        self._initialized = False
