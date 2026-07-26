"""腾讯云录音文件识别适配器（异步 CreateRecTask API）。

支持最长 5 小时音频，自动轮询直到转写完成。
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .base import (
    Transcriber,
    TranscriberFactory,
    TranscriptResult,
    ProviderNotAvailableError,
)

logger = logging.getLogger(__name__)


@TranscriberFactory.register("tencent_asr")
class TencentASRTranscriber(Transcriber):
    """腾讯云录音文件识别适配器 — CreateRecTask + DescribeTaskStatus。"""

    PROVIDER_NAME = "tencent"

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        # 明文优先、环境变量兜底（与讯飞/阿里一致），便于把密钥移出配置文件
        self._secret_id = config.get("tencent_secret_id", "") or os.environ.get(
            config.get("tencent_secret_id_env", "TENCENT_SECRET_ID"), "")
        self._secret_key = config.get("tencent_secret_key", "") or os.environ.get(
            config.get("tencent_secret_key_env", "TENCENT_SECRET_KEY"), "")
        self._region = config.get("tencent_region", "ap-beijing")

    def initialize(self) -> bool:
        if not self._secret_id or not self._secret_key:
            logger.warning("腾讯云ASR配置不完整，需要 secret_id、secret_key")
            return False
        self._initialized = True
        logger.info("腾讯云录音文件识别初始化成功")
        return True

    def transcribe(self, audio_path: Path) -> TranscriptResult:
        if not self._initialized:
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, error="未初始化", success=False)

        duration = self._get_audio_duration(audio_path)
        audio_data = self._read_audio(audio_path)
        if not audio_data:
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, error="音频文件读取失败", success=False)

        try:
            logger.info("腾讯云录音文件识别：%d bytes, %.1fs", len(audio_data), duration)

            # 1) 提交任务
            task_id = self._create_task(audio_data)
            logger.info("腾讯云任务已创建，TaskId=%s", task_id)

            # 2) 轮询结果
            poll_interval = int(self.config.get("xfyun_poll_interval_seconds", 15) or 15)
            timeout = int(self.config.get("xfyun_timeout_seconds", 900) or 900)
            result_text = self._poll_task(task_id, poll_interval, timeout)

            if not result_text:
                return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                        error="腾讯云返回结果为空", success=False)

            sentences = [s.strip() for s in result_text.replace("。", "。\n").split("\n") if s.strip()]
            full_text = "\n".join(sentences)

            return TranscriptResult(
                text=full_text,
                segments=[{"start": 0, "end": duration, "text": full_text, "confidence": 0.95}],
                provider=self.PROVIDER_NAME,
                duration=duration,
                confidence=0.95,
                success=True,
            )

        except ProviderNotAvailableError:
            raise
        except Exception as exc:
            logger.exception("腾讯云录音文件识别失败")
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration,
                                    error=str(exc), success=False)

    def supports_duration(self, duration_seconds: float) -> bool:
        # 录音文件识别支持最长 5 小时
        return duration_seconds <= 18000

    # -- helpers ---------------------------------------------------------------

    def _read_audio(self, audio_path: Path) -> bytes:
        try:
            return audio_path.read_bytes()
        except Exception as exc:
            logger.error("读取音频文件失败: %s", exc)
            return b""

    def _create_task(self, audio_data: bytes) -> int:
        """Submit audio via CreateRecTask, return TaskId."""
        resp = self._call_api("CreateRecTask", {
            "EngineModelType": "16k_zh",
            "ChannelNum": 1,
            "ResTextFormat": 1,      # 带标点
            "SourceType": 1,         # base64 数据
            "DataLen": len(audio_data),
            "Data": base64.b64encode(audio_data).decode(),
        })
        data = resp.get("Response", {}).get("Data", {})
        task_id = data.get("TaskId")
        if not task_id:
            err = resp.get("Response", {}).get("Error", {})
            raise ProviderNotAvailableError(
                f"CreateRecTask 失败: {err.get('Code', 'Unknown')} - {err.get('Message', str(resp))}"
            )
        return int(task_id)

    def _poll_task(self, task_id: int, interval: int, timeout: int) -> str:
        """Poll DescribeTaskStatus until completion or timeout."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            resp = self._call_api("DescribeTaskStatus", {"TaskId": task_id})
            data = resp.get("Response", {}).get("Data", {})
            status = data.get("Status", -1)
            if status == 2:  # success
                result = data.get("Result", "")
                logger.info("腾讯云转写完成，%d 字符", len(result))
                return result
            if status == 3:  # failed
                err = data.get("ErrorMsg", "未知错误")
                raise ProviderNotAvailableError(f"腾讯云转写失败: {err}")
            # 0=waiting, 1=processing
            logger.info("腾讯云转写处理中，status=%s，%d 秒后重试", status, interval)
            time.sleep(interval)
        raise ProviderNotAvailableError(f"腾讯云转写超时 ({timeout}s), TaskId={task_id}")

    # -- TC3-HMAC-SHA256 signing ------------------------------------------------

    def _call_api(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        """Sign and call a Tencent Cloud API v3 endpoint."""
        import urllib.request

        service = "asr"
        endpoint = f"{service}.tencentcloudapi.com"
        timestamp = int(time.time())
        date = time.strftime("%Y-%m-%d", time.gmtime(timestamp))
        payload = json.dumps(params)
        credential_scope = f"{date}/{service}/tc3_request"
        hashed_payload = hashlib.sha256(payload.encode()).hexdigest()

        canonical_request = (
            f"POST\n/\n\n"
            f"content-type:application/json\n"
            f"host:{endpoint}\n\n"
            f"content-type;host\n"
            f"{hashed_payload}"
        )
        string_to_sign = (
            f"TC3-HMAC-SHA256\n{timestamp}\n{credential_scope}\n"
            f"{hashlib.sha256(canonical_request.encode()).hexdigest()}"
        )
        secret_date = hmac.new(("TC3" + self._secret_key).encode(), date.encode(), hashlib.sha256).digest()
        secret_service = hmac.new(secret_date, service.encode(), hashlib.sha256).digest()
        secret_signing = hmac.new(secret_service, b"tc3_request", hashlib.sha256).digest()
        signature = hmac.new(secret_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()

        authorization = (
            f"TC3-HMAC-SHA256 "
            f"Credential={self._secret_id}/{credential_scope}, "
            f"SignedHeaders=content-type;host, "
            f"Signature={signature}"
        )

        headers = {
            "Authorization": authorization,
            "Content-Type": "application/json",
            "Host": endpoint,
            "X-TC-Action": action,
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": "2019-06-14",
            "X-TC-Region": self._region,
        }

        url = f"https://{endpoint}/"
        req = urllib.request.Request(url, data=payload.encode(), headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            if e.code in (401, 403):
                raise ProviderNotAvailableError(f"腾讯云鉴权失败 ({e.code}): {body}")
            raise ProviderNotAvailableError(f"腾讯云 HTTP {e.code}: {body}")
        except Exception as exc:
            raise ProviderNotAvailableError(f"腾讯云网络不可用: {exc}")
