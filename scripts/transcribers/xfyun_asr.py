"""Xunfei large-model long-form ASR adapter."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import random
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .base import ProviderNotAvailableError, Transcriber, TranscriberFactory, TranscriptResult

logger = logging.getLogger(__name__)

BASE_URL = "https://office-api-ist-dx.iflyaisol.com"
UPLOAD_PATH = "/v2/upload"
RESULT_PATH = "/v2/getResult"


@TranscriberFactory.register("xfyun_asr")
class XunfeiASRTranscriber(Transcriber):
    """Xunfei large-model audio transcription adapter.

    @ASSUMPTION: The configured Xunfei product is "录音文件转写大模型",
    authenticated with APPID + APIKey + APISecret.
    """

    PROVIDER_NAME = "xfyun"

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        api_key_env = str(config.get("xfyun_api_key_env") or "XFYUN_API_KEY").strip()
        api_secret_env = str(config.get("xfyun_api_secret_env") or "XFYUN_API_SECRET").strip()
        self._app_id = str(config.get("xfyun_app_id") or os.environ.get("XFYUN_APP_ID", "")).strip()
        self._api_key = self._resolve_secret(
            config, "xfyun_api_key", api_key_env or "", "XFYUN_API_KEY"
        )
        self._api_secret = self._resolve_secret(
            config, "xfyun_api_secret", api_secret_env or "", "XFYUN_API_SECRET"
        )
        self._language = str(config.get("xfyun_language") or "autodialect").strip()
        self._poll_interval = int(config.get("xfyun_poll_interval_seconds", 15) or 15)
        self._timeout = int(config.get("xfyun_timeout_seconds", 900) or 900)
        self._signature_random = ""

    def initialize(self) -> bool:
        if not self._app_id or not self._api_key or not self._api_secret:
            logger.warning("讯飞大模型转写配置不完整，需要 xfyun_app_id、xfyun_api_key、xfyun_api_secret")
            return False
        self._initialized = True
        logger.info("讯飞大模型转写初始化成功")
        return True

    def transcribe(self, audio_path: Path) -> TranscriptResult:
        if not self._initialized:
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, error="未初始化", success=False)

        duration = self._get_audio_duration(audio_path)
        if not self.supports_duration(duration):
            return TranscriptResult(
                text="",
                provider=self.PROVIDER_NAME,
                duration=duration,
                error=f"音频时长超过限制: {duration:.1f}s",
                success=False,
            )

        if not audio_path.exists() or audio_path.stat().st_size <= 0:
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration, error="音频文件不存在或为空", success=False)

        try:
            order_id = self._upload(audio_path, duration)
            payload = self._poll_result(order_id)
            text, segments = self._parse_order_result(payload)
            return TranscriptResult(
                text=text,
                segments=segments,
                provider=self.PROVIDER_NAME,
                duration=duration,
                confidence=None,
                success=bool(text.strip()),
                error="" if text.strip() else "讯飞返回结果为空",
            )
        except ProviderNotAvailableError:
            raise
        except Exception as exc:
            logger.exception("讯飞大模型转写失败")
            return TranscriptResult(text="", provider=self.PROVIDER_NAME, duration=duration, error=str(exc), success=False)

    def supports_duration(self, duration_seconds: float) -> bool:
        max_duration = float(self.config.get("max_duration_seconds", 18_000) or 18_000)
        return duration_seconds <= max_duration

    def _date_time(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())

    def _new_signature_random(self) -> str:
        alphabet = string.ascii_letters + string.digits
        return "".join(random.choice(alphabet) for _ in range(16))

    def _sign(self, params: dict[str, str]) -> str:
        pairs: list[str] = []
        for key in sorted(k for k in params if k != "signature"):
            value = params.get(key, "")
            if value:
                encoded_key = urllib.parse.quote(str(key), safe="")
                encoded_value = urllib.parse.quote(str(value), safe="")
                pairs.append(f"{encoded_key}={encoded_value}")
        base_string = "&".join(pairs)
        digest = hmac.new(
            self._api_secret.encode("utf-8"),
            base_string.encode("utf-8"),
            digestmod=hashlib.sha1,
        ).digest()
        return base64.b64encode(digest).decode("utf-8")

    def _url(self, path: str, params: dict[str, str]) -> str:
        encoded_params = []
        for key, value in params.items():
            encoded_key = urllib.parse.quote(str(key), safe="")
            encoded_value = urllib.parse.quote(str(value), safe="")
            encoded_params.append(f"{encoded_key}={encoded_value}")
        return BASE_URL + path + "?" + "&".join(encoded_params)

    def _upload(self, audio_path: Path, duration: float) -> str:
        data = audio_path.read_bytes()
        self._signature_random = self._new_signature_random()
        params = {
            "appId": self._app_id,
            "accessKeyId": self._api_key,
            "dateTime": self._date_time(),
            "signatureRandom": self._signature_random,
            "fileName": audio_path.name,
            "fileSize": str(len(data)),
            "duration": str(max(1, int(duration * 1000))),
            "language": self._language,
        }
        signature = self._sign(params)
        req = urllib.request.Request(self._url(UPLOAD_PATH, params), data=data, method="POST")
        req.add_header("Content-Type", "application/octet-stream")
        req.add_header("signature", signature)
        response = self._request_json(req)
        code = str(response.get("code", ""))
        if code != "000000":
            raise ProviderNotAvailableError(
                f"讯飞上传失败: {code} {response.get('descInfo') or response.get('desc') or response.get('message')}"
            )
        order_id = str((response.get("content") or {}).get("orderId") or "")
        if not order_id:
            raise ProviderNotAvailableError("讯飞上传成功但未返回 orderId")
        logger.info("讯飞上传成功，orderId=%s", order_id)
        return order_id

    def _poll_result(self, order_id: str) -> dict[str, Any]:
        deadline = time.time() + self._timeout
        last_response: dict[str, Any] = {}
        signature_random = self._signature_random or self._new_signature_random()
        while time.time() < deadline:
            params = {
                "appId": self._app_id,
                "accessKeyId": self._api_key,
                "dateTime": self._date_time(),
                "ts": str(int(time.time())),
                "signatureRandom": signature_random,
                "orderId": order_id,
            }
            signature = self._sign(params)
            req = urllib.request.Request(self._url(RESULT_PATH, params), data=b"{}", method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("signature", signature)
            response = self._request_json(req)
            last_response = response
            code = str(response.get("code", ""))
            if code != "000000":
                raise ProviderNotAvailableError(
                    f"讯飞查询失败: {code} {response.get('descInfo') or response.get('desc') or response.get('message')}"
                )
            content = response.get("content") or {}
            order_info = content.get("orderInfo") or {}
            status = str(order_info.get("status") or content.get("status") or "")
            if status == "4":
                return content
            if status in {"-1", "5"}:
                raise ProviderNotAvailableError(f"讯飞转写失败: status={status}, content={content}")
            logger.info("讯飞转写处理中，status=%s，%s 秒后重试", status or "unknown", self._poll_interval)
            time.sleep(self._poll_interval)
        raise ProviderNotAvailableError(f"讯飞转写超时: orderId={order_id}, last={last_response}")

    def _request_json(self, req: urllib.request.Request) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise ProviderNotAvailableError(f"HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise ProviderNotAvailableError(f"网络不可用: {exc}") from exc

    def _parse_order_result(self, content: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        raw = content.get("orderResult") or content.get("result") or ""
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return raw.strip(), []
        else:
            data = raw

        lattice = data.get("lattice2") or data.get("lattice") or []
        lines: list[str] = []
        segments: list[dict[str, Any]] = []
        for item in lattice:
            json_best = item.get("json_1best") or item.get("json_2best") or ""
            if not json_best:
                continue
            try:
                best = json.loads(json_best) if isinstance(json_best, str) else json_best
            except json.JSONDecodeError:
                continue
            st_block = best.get("st") or {}
            bg = st_block.get("bg") if isinstance(st_block, dict) else 0
            ed = st_block.get("ed") if isinstance(st_block, dict) else bg
            start = float(bg or 0) / 1000
            end = float(ed or bg or 0) / 1000
            rt = st_block.get("rt") if isinstance(st_block, dict) else best.get("rt")
            words: list[str] = []
            for rt_item in rt or []:
                for ws in rt_item.get("ws", []) or []:
                    for cw in ws.get("cw", []) or []:
                        word = str(cw.get("w") or "")
                        if word:
                            words.append(word)
            text = "".join(words).strip()
            if text:
                lines.append(text)
                segments.append({"start": round(start, 2), "end": round(end, 2), "text": text, "confidence": None})
        return "\n".join(lines).strip(), segments
