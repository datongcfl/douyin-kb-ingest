"""单元测试: 密钥解析 env 优先、明文仅 fallback（审查 #1/#4 修复）。"""
import os

from scripts.transcribers.base import Transcriber


def test_env_priority_over_plaintext(monkeypatch):
    """环境变量存在时，优先使用 env，忽略配置明文。"""
    monkeypatch.setenv("DASHSCOPE_API_KEY", "env-key")
    config = {"ali_api_key": "plain-key", "ali_api_key_env": "DASHSCOPE_API_KEY"}
    got = Transcriber._resolve_secret(config, "ali_api_key", "ali_api_key_env", "DASHSCOPE_API_KEY")
    assert got == "env-key"


def test_plaintext_fallback_when_env_absent(monkeypatch):
    """env 缺失时，回退到配置明文（并应触发告警，仅验证返回值）。"""
    monkeypatch.delenv("XFYUN_API_KEY", raising=False)
    config = {"xfyun_api_key": "plain-key", "xfyun_api_key_env": "XFYUN_API_KEY"}
    got = Transcriber._resolve_secret(config, "xfyun_api_key", "xfyun_api_key_env", "XFYUN_API_KEY")
    assert got == "plain-key"


def test_empty_when_both_absent(monkeypatch):
    monkeypatch.delenv("TENCENT_SECRET_ID", raising=False)
    got = Transcriber._resolve_secret(
        {"tencent_secret_id": "", "tencent_secret_id_env": "TENCENT_SECRET_ID"},
        "tencent_secret_id", "tencent_secret_id_env", "TENCENT_SECRET_ID",
    )
    assert got == ""