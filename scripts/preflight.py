# -*- coding: utf-8 -*-
"""离线运行前体检：配置、依赖、Cookie、模型、密钥、目录。

不访问网络，不读取/输出 Cookie 值，不修改配置。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "kb_ingest.json"


def _check(check_id: str, label: str, status: str, detail: str, fix: str = "") -> dict[str, Any]:
    return {"id": check_id, "label": label, "status": status, "detail": detail, "fix": fix}


def _expand(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve()


def _has_env(name: str) -> bool:
    return bool(str(name or "").strip() and os.environ.get(str(name).strip(), "").strip())


def _cookie_path(cfg: dict[str, Any]) -> Path:
    raw = str((cfg.get("downloader") or {}).get("cookie_file", "") or "").strip()
    if raw:
        return _expand(raw)
    return Path(os.environ.get("APPDATA", "")) / "douyin_kb_ingest" / "cookies.local.json"


def _model_path(cfg: dict[str, Any]) -> Path | None:
    model = str((cfg.get("transcribe") or {}).get("sensevoice_model", "iic/SenseVoiceSmall") or "").strip()
    if model not in {"iic/SenseVoiceSmall", "iic--SenseVoiceSmall"}:
        return None
    cache = Path(os.environ.get("MODELSCOPE_CACHE", "")) if os.environ.get("MODELSCOPE_CACHE") else Path.home() / ".cache" / "modelscope"
    return cache / "models" / "iic--SenseVoiceSmall" / "snapshots" / "master" / "model.pt"


def model_is_ready(config_path: str | Path = DEFAULT_CONFIG) -> bool:
    """Return True only when the default SenseVoice model is complete."""
    try:
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except Exception:
        return False
    path = _model_path(cfg)
    if path is None:
        return False
    incomplete = path.with_suffix(path.suffix + ".incomplete")
    try:
        return path.exists() and path.stat().st_size > 900_000_000 and not incomplete.exists()
    except OSError:
        return False


def _check_ffmpeg(cfg: dict[str, Any]) -> dict[str, Any]:
    configured = str((cfg.get("transcribe") or {}).get("ffmpeg_path", "") or "").strip()
    ffmpeg = _expand(configured) if configured else None
    if not ffmpeg or not ffmpeg.exists():
        found = shutil.which("ffmpeg")
        ffmpeg = Path(found) if found else None
    if not ffmpeg:
        return _check("ffmpeg", "ffmpeg", "error", "未找到 ffmpeg", "设置 transcribe.ffmpeg_path 或安装 ffmpeg")
    try:
        proc = subprocess.run([str(ffmpeg), "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        version = (proc.stdout or proc.stderr or "").splitlines()[0][:100]
        status = "ok" if proc.returncode == 0 else "warn"
        return _check("ffmpeg", "ffmpeg", status, version or str(ffmpeg), "检查 ffmpeg 可执行权限")
    except Exception as exc:
        return _check("ffmpeg", "ffmpeg", "error", f"{ffmpeg}: {exc}", "检查 ffmpeg 路径/权限")


def _check_cookie(cfg: dict[str, Any]) -> dict[str, Any]:
    path = _cookie_path(cfg)
    if not path.exists():
        return _check("cookie", "登录 Cookie", "error", f"缺失：{path}", "日志页点“登录/刷新”扫码")
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        return _check("cookie", "登录 Cookie", "error", f"格式错误：{exc}", "重新登录/刷新 Cookie")
    if not isinstance(data, dict) or not data.get("sessionid"):
        return _check("cookie", "登录 Cookie", "error", "没有 sessionid", "日志页点“登录/刷新”扫码")
    guard = urllib.parse.unquote(str(data.get("sid_guard", "")))
    expiry = ""
    try:
        expiry = datetime.fromtimestamp(int(guard.split("|")[1])).strftime("%Y-%m-%d")
    except Exception:
        pass
    detail = f"已保存（客户端到期 {expiry}）" if expiry else "已保存 sessionid"
    return _check("cookie", "登录 Cookie", "ok", detail, "过期时点“登录/刷新”")


def _check_cookie_online(cfg: dict[str, Any]) -> dict[str, Any]:
    """Live check through /user/self; only called when explicitly requested."""
    path = _cookie_path(cfg)
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        return _check("cookie", "登录 Cookie", "error", f"无法读取：{exc}", "重新登录/刷新 Cookie")
    if not isinstance(data, dict) or not data.get("sessionid"):
        return _check("cookie", "登录 Cookie", "error", "没有 sessionid", "重新登录/刷新 Cookie")
    try:
        from scripts.douyin_dl_inline import DouyinDownloader
        valid = bool(DouyinDownloader.check_cookies_valid(data))
    except Exception as exc:
        return _check("cookie", "登录 Cookie（在线）", "warn", f"在线验证异常：{exc}", "检查 Playwright/网络")
    if valid:
        return _check("cookie", "登录 Cookie（在线）", "ok", "在线验证通过", "")
    return _check("cookie", "登录 Cookie（在线）", "error", "在线验证失败", "重新登录/刷新 Cookie")


def _check_model(cfg: dict[str, Any], provider: str, local_enabled: bool) -> dict[str, Any]:
    path = _model_path(cfg)
    if path is None:
        return _check("model", "本地 SenseVoice 模型", "warn", "使用非默认模型，未做路径检查", "确认模型已在本机")
    incomplete = path.with_suffix(path.suffix + ".incomplete")
    if path.exists() and path.stat().st_size > 900_000_000 and not incomplete.exists():
        return _check("model", "本地 SenseVoice 模型", "ok", f"已就绪（{path.stat().st_size // 1024 // 1024}MB）", "")
    if not path.exists():
        detail = "未下载"
    else:
        detail = f"不完整（{path.stat().st_size // 1024 // 1024}MB）"
    status = "warn" if provider != "local_sensevoice" and not local_enabled else "error"
    return _check("model", "本地 SenseVoice 模型", status, detail, "日志页点“下载模型”，或让首次本地转写完成下载")


def _check_keys(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    t = cfg.get("transcribe") or {}
    provider = str(t.get("provider", "")).lower()
    fallback = str(t.get("fallback_provider", "")).lower()
    allowed = bool(t.get("allow_local_fallback", False))
    cloud = {"xfyun": "xfyun", "xfyun_asr": "xfyun", "tencent": "tencent", "tencent_asr": "tencent", "ali": "ali", "ali_asr": "ali"}
    checks: list[dict[str, Any]] = []
    for name in (provider, fallback):
        kind = cloud.get(name)
        if not kind:
            continue
        if kind == "xfyun":
            ok = bool(t.get("xfyun_api_key") or _has_env(t.get("xfyun_api_key_env", "XFYUN_API_KEY"))) and bool(
                t.get("xfyun_api_secret") or _has_env(t.get("xfyun_api_secret_env", "XFYUN_API_SECRET"))
            )
            detail = "已配置（未验证）" if ok else "未配置 API Key/Secret"
        elif kind == "tencent":
            ok = bool(t.get("tencent_secret_id") or _has_env(t.get("tencent_secret_id_env", "TENCENT_SECRET_ID"))) and bool(
                t.get("tencent_secret_key") or _has_env(t.get("tencent_secret_key_env", "TENCENT_SECRET_KEY"))
            )
            detail = "已配置（未验证）" if ok else "未配置 SecretId/SecretKey"
        else:
            ok = bool(t.get("ali_api_key") or _has_env(t.get("ali_api_key_env", "DASHSCOPE_API_KEY")))
            detail = "已配置（未验证）" if ok else "未配置 API Key"
        status = "warn" if ok else ("warn" if allowed else "error")
        fix = "" if ok else ("可依赖本地 SenseVoice 兜底" if allowed else "填写密钥，或开启本地兜底")
        checks.append(_check(f"key:{kind}", f"云端密钥 · {name}", status, detail, fix))
    return checks


def _check_llm(cfg: dict[str, Any]) -> dict[str, Any]:
    llm = cfg.get("llm") or {}
    if not llm.get("enabled", False):
        return _check("llm", "LLM 加工", "ok", "已关闭", "")
    ok = bool(llm.get("api_key") or _has_env(llm.get("api_key_env", "DEEPSEEK_API_KEY")))
    if ok or str(llm.get("backend", "")).lower() == "ollama":
        return _check("llm", "LLM 加工", "ok", "已配置", "")
    return _check("llm", "LLM 加工", "warn", "未配置 API Key，可能跳过/兜底", "填写 LLM Key 或关闭 LLM")


def run_preflight(config_path: str | Path = DEFAULT_CONFIG, online: bool = False) -> dict[str, Any]:
    path = Path(config_path)
    checks: list[dict[str, Any]] = []
    if not path.exists():
        return {
            "ok": False,
            "config": str(path),
            "checks": [_check("config", "配置文件", "error", f"不存在：{path}", "复制示例配置后填写")],
            "summary": {"ok": 0, "warn": 0, "error": 1},
        }
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "ok": False,
            "config": str(path),
            "checks": [_check("config", "配置文件", "error", f"解析失败：{exc}", "检查 JSON 格式")],
            "summary": {"ok": 0, "warn": 0, "error": 1},
        }
    checks.append(_check("config", "配置文件", "ok", str(path), ""))
    checks.append(_check("python", "Python", "ok", sys.version.split()[0], ""))
    checks.append(_check("pyside", "PySide6", "ok" if importlib.util.find_spec("PySide6") else "warn",
                         "已安装" if importlib.util.find_spec("PySide6") else "未安装（CLI 可不用）", "GUI 需要 PySide6"))
    checks.append(_check("playwright", "Playwright", "ok" if importlib.util.find_spec("playwright") else "error",
                         "已安装" if importlib.util.find_spec("playwright") else "未安装", "python -m pip install playwright && python -m playwright install chromium"))
    checks.append(_check_ffmpeg(cfg))
    checks.append(_check_cookie_online(cfg) if online else _check_cookie(cfg))
    t = cfg.get("transcribe") or {}
    provider = str(t.get("provider", "")).lower()
    local_enabled = bool(t.get("allow_local_fallback", False)) or provider in {"local", "local_sensevoice", "sensevoice"}
    checks.extend(_check_keys(cfg))
    checks.append(_check_model(cfg, provider, local_enabled))
    checks.append(_check_llm(cfg))

    kb = _expand((cfg.get("knowledge_base") or {}).get("inbox_dir", "")) if (cfg.get("knowledge_base") or {}).get("inbox_dir") else None
    if kb:
        parent = kb if kb.exists() else kb.parent
        writable = parent.exists() and os.access(parent, os.W_OK)
        checks.append(_check("inbox", "Obsidian Inbox", "ok" if writable else "warn",
                             str(kb), "确保目录可写；首次入库会自动创建"))
    dl = _expand((cfg.get("downloader") or {}).get("download_dir", "")) if (cfg.get("downloader") or {}).get("download_dir") else None
    if dl:
        parent = dl if dl.exists() else dl.parent
        writable = parent.exists() and os.access(parent, os.W_OK)
        checks.append(_check("download", "下载目录", "ok" if writable else "warn", str(dl), "确保目录可写"))
    try:
        free_gb = shutil.disk_usage(PROJECT_ROOT).free / 1024**3
        checks.append(_check("disk", "磁盘空间", "ok" if free_gb >= 2 else "warn", f"{free_gb:.1f} GB 可用", "至少保留 2GB"))
    except Exception:
        pass

    summary = {"ok": 0, "warn": 0, "error": 0}
    for c in checks:
        summary[c["status"]] = summary.get(c["status"], 0) + 1
    return {"ok": summary["error"] == 0, "config": str(path), "checks": checks, "summary": summary}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--online", action="store_true", help="在线验证 Cookie（较慢）")
    a = ap.parse_args()
    result = run_preflight(a.config, online=a.online)
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"ok={result['ok']} summary={result['summary']}")
        for c in result["checks"]:
            print(f"[{c['status']}] {c['label']}: {c['detail']}")
    raise SystemExit(0 if result["ok"] else 1)
