#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Douyin likes/favorites -> local transcript -> Obsidian Inbox.

This wrapper keeps third-party downloading separate from knowledge-base export.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

# Ensure the project root is on sys.path so "scripts.<module>" imports work
# when the worker is launched as ``python scripts/douyin_kb_worker.py``.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# v0.2 inline downloader — Playwright + <video> element capture (no subprocess)
from scripts.douyin_dl_inline import DouyinDownloader
from scripts.utils import is_placeholder_src as _is_placeholder_src


AWEME_RE = re.compile(r"(?<!\d)(\d{15,25})(?!\d)")
COOKIE_PLACEHOLDER_KEYS = (
    "msToken",
    "ttwid",
    "odin_tt",
    "passport_csrf_token",
    "sid_guard",
    "sessionid",
)
MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
CUDA_DLL_DIRS_ADDED = False


@dataclass
class RunContext:
    config: dict[str, Any]
    config_path: Path
    run_id: str
    log_file: Path
    event_file: Path
    state_db: Path
    # 分享文案上下文：url -> (share_text, tags)
    share_hints: dict[str, tuple[str, list[str]]] = field(default_factory=dict)


def load_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _warn_plaintext_keys(config: dict[str, Any]) -> None:
    """检测配置中非空的明文密钥字段并告警（ENGINEERING §2.1 防倒退）。"""
    candidates = {
        "transcribe": [
            "xfyun_api_key", "xfyun_api_secret",
            "tencent_secret_id", "tencent_secret_key",
            "ali_api_key",
        ],
        "llm": ["api_key"],
    }
    found: list[str] = []
    for section, keys in candidates.items():
        sec = config.get(section) or {}
        for key in keys:
            if str(sec.get(key, "") or "").strip():
                found.append(f"{section}.{key}")
    if found:
        logging.warning(
            "检测到明文密钥字段（建议改用环境变量 *_env）：%s", ", ".join(found)
        )


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_context(config_path: Path) -> RunContext:
    config = load_config(config_path)
    # 明文 key 启动告警（ENGINEERING §2.1 防倒退）：key 字段非空即告警，
    # 提醒应走 *_env 环境变量，避免生产密钥落盘配置文件。
    _warn_plaintext_keys(config)
    log_dir = ensure_dir(Path(config["runtime"]["log_dir"]))
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    date_id = datetime.now().strftime("%Y-%m-%d")
    log_file = log_dir / f"{date_id}-run.log"
    event_file = log_dir / f"{date_id}-events.jsonl"
    state_db = Path(config["runtime"]["state_db"])
    ensure_dir(state_db.parent)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )
    return RunContext(config, config_path, run_id, log_file, event_file, state_db)


def emit(ctx: RunContext, event: str, **payload: Any) -> None:
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "run_id": ctx.run_id,
        "event": event,
        "payload": payload,   # ← GUI 侧用 ev["payload"] 提取，不再摊到根级
    }
    with ctx.event_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def explain_transcribe_error(error: str, *, provider: str = "") -> str:
    """Return a user-facing explanation for known ASR provider failures."""
    raw = str(error or "").strip()
    if not raw:
        return "转写失败：未知错误。"

    provider_name = provider or "转写服务"
    if "讯飞" in raw or provider.lower() in {"xfyun", "xunfei", "xfyun_asr"}:
        provider_name = "讯飞转写"

    parts = [f"{provider_name}失败：{raw}"]
    if "status=-1" in raw:
        parts.append("服务端已接收音频，但最终判定任务失败。")
    if "failType': 6" in raw or '"failType": 6' in raw or "failType=6" in raw:
        parts.append(
            "failType=6 通常需要按音频内容/格式排查：视频可能太短、有效人声太少、背景音乐占比高，"
            "或该 AAC 音轨被云端转写服务拒绝。"
        )
    if "originalDuration" in raw:
        match = re.search(r"originalDuration['\"]?\s*:\s*(\d+)", raw)
        if match:
            ms = int(match.group(1))
            parts.append(f"云端识别到的原始音频时长约 {ms / 1000:.1f} 秒。")
    parts.append("当前未启用降级转写，所以该条已保留为可重试失败；可换一个有清晰人声的视频，或启用本地/其他云转写兜底后重试。")
    return " ".join(parts)


def init_db(ctx: RunContext) -> None:
    with sqlite3.connect(ctx.state_db) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                aweme_id TEXT,
                media_path TEXT NOT NULL UNIQUE,
                source_url TEXT,
                title TEXT,
                status TEXT NOT NULL,
                transcript_path TEXT,
                obsidian_path TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_aweme_id ON jobs(aweme_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)"
        )


def reset_failed_jobs(ctx: RunContext) -> tuple[int, list[str]]:
    """重置失败记录以便重试。

    返回 (重置的转写/入库失败条数, 待重新下载的 URL 列表)。

    - 转写/入库失败（failed / failed_retryable）：文件在磁盘，重置为
      'downloaded' 让 process_downloaded_media 重新处理。
    - 下载失败（failed_download）：磁盘无文件，无法靠扫描重试，改为把
      其 source_url 收集进返回列表，由调用方加入下载列表重新下载。
    """
    now = datetime.now().isoformat(timespec="seconds")
    retry_urls: list[str] = []
    with sqlite3.connect(ctx.state_db) as conn:
        rows = conn.execute(
            """
            SELECT id, aweme_id, media_path, error_message FROM jobs
            WHERE status IN ('failed', 'failed_retryable')
              AND (aweme_id IS NULL OR aweme_id = '' OR aweme_id NOT IN (
                  SELECT aweme_id FROM jobs WHERE status = 'kb_exported' AND aweme_id != ''
              ))
              AND NOT (status = 'failed_retryable' AND error_message LIKE 'stale %')
            """
        ).fetchall()
        if not rows:
            logging.info("没有转写/入库失败记录需要重置")
        else:
            for row in rows:
                conn.execute(
                    "UPDATE jobs SET status = 'downloaded', error_message = '', updated_at = ? WHERE id = ?",
                    (now, row[0]),
                )
            logging.info("已重置 %d 条转写/入库失败记录为 downloaded", len(rows))
            emit(ctx, "retry_failed_reset", count=len(rows), aweme_ids=[r[1] for r in rows])

        # 下载失败：收集 source_url 用于重新下载，并清理占位记录
        dl_rows = conn.execute(
            "SELECT aweme_id, source_url FROM jobs WHERE status = 'failed_download' AND source_url != ''"
        ).fetchall()
        if dl_rows:
            retry_urls = [r[1] for r in dl_rows]
            conn.execute("DELETE FROM jobs WHERE status = 'failed_download'")
            logging.info("收集 %d 条下载失败待重试的 URL", len(dl_rows))
            emit(ctx, "retry_download_collected", count=len(dl_rows), urls=retry_urls)
    return len(rows), retry_urls


def prune_false_failures(ctx: RunContext) -> int:
    """Remove failure rows that are duplicate successes or impossible to retry."""
    with sqlite3.connect(ctx.state_db) as conn:
        cur = conn.execute(
            """
            DELETE FROM jobs
            WHERE status IN ('failed', 'failed_retryable', 'failed_download')
              AND aweme_id != ''
              AND aweme_id IN (
                  SELECT aweme_id FROM jobs
                  WHERE status = 'kb_exported' AND aweme_id != ''
              )
            """
        )
        removed = cur.rowcount
        # 旧版本把中断中的 transcribe_pending 误标成了 failed_retryable；
        # 这些不是真失败，媒体还在时退回待处理，让下一轮重新扫描。
        recovered = 0
        stale_rows = conn.execute(
            """
            SELECT id, aweme_id, media_path FROM jobs
            WHERE status = 'failed_retryable' AND error_message LIKE 'stale %'
            """
        ).fetchall()
        now = datetime.now().isoformat(timespec="seconds")
        for row in stale_rows:
            media_ok = bool(row[2] and Path(row[2]).exists())
            already_exported = bool(
                row[1]
                and conn.execute(
                    "SELECT 1 FROM jobs WHERE aweme_id = ? AND status = 'kb_exported' LIMIT 1",
                    (row[1],),
                ).fetchone()
            )
            if media_ok and not already_exported:
                conn.execute(
                    "UPDATE jobs SET status = 'transcribe_pending', error_message = ?, updated_at = ? WHERE id = ?",
                    ("上次运行中断，等待重新处理", now, row[0]),
                )
                recovered += 1
    if removed or recovered:
        logging.info("已清理 %d 条重复/误报失败记录，恢复 %d 条中断任务", removed, recovered)
        emit(ctx, "false_failures_pruned", count=removed, recovered=recovered)
    return removed


def mark_stale_processing_jobs(ctx: RunContext, max_age_seconds: int = 1800) -> int:
    """Recover interrupted in-flight jobs without turning them into failures."""
    now = datetime.now()
    cutoff = datetime.fromtimestamp(time.time() - max_age_seconds).isoformat(timespec="seconds")
    stale_statuses = ("processing", "transcribe_pending", "llm_pending")
    recovered = 0
    failed = 0
    with sqlite3.connect(ctx.state_db) as conn:
        rows = conn.execute(
            """
            SELECT id, aweme_id, status, updated_at, media_path
            FROM jobs
            WHERE status IN (?, ?, ?) AND updated_at < ?
            """,
            (*stale_statuses, cutoff),
        ).fetchall()
        for row in rows:
            media_exists = bool(row[4] and Path(row[4]).exists())
            already_exported = bool(
                row[1]
                and conn.execute(
                    "SELECT 1 FROM jobs WHERE aweme_id = ? AND status = 'kb_exported' LIMIT 1",
                    (row[1],),
                ).fetchone()
            )
            if media_exists and not already_exported:
                conn.execute(
                    "UPDATE jobs SET status = 'transcribe_pending', error_message = ?, updated_at = ? WHERE id = ?",
                    (f"上次运行中断（{row[2]}），等待重新处理", now.isoformat(timespec="seconds"), row[0]),
                )
                recovered += 1
            else:
                conn.execute(
                    "UPDATE jobs SET status = 'failed_retryable', error_message = ?, updated_at = ? WHERE id = ?",
                    (f"stale {row[2]} from previous interrupted run at {row[3]}", now.isoformat(timespec="seconds"), row[0]),
                )
                failed += 1
    if recovered or failed:
        logging.warning("中断任务恢复 %d 条，保留为失败 %d 条", recovered, failed)
        emit(ctx, "stale_processing_reset", count=recovered + failed, recovered=recovered, failed=failed, aweme_ids=[r[1] for r in rows])
    return recovered + failed

def db_get_status(ctx: RunContext, media_path: Path) -> str | None:
    with sqlite3.connect(ctx.state_db) as conn:
        row = conn.execute(
            "SELECT status FROM jobs WHERE media_path = ?",
            (str(media_path),),
        ).fetchone()
    return row[0] if row else None


def db_get_exported_aweme_ids(ctx: RunContext) -> set[str]:
    """Return the set of aweme_id that have been fully exported to the KB.

    Used by the inline downloader to stop paginating the like list as soon
    as it reaches a video that was already processed (likes are ordered
    newest-first, so everything beyond that point is also old).
    """
    with sqlite3.connect(ctx.state_db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT aweme_id FROM jobs WHERE status IN ('kb_exported', 'skipped_no_video') AND aweme_id != ''"
        ).fetchall()
    return {r[0] for r in rows}


def db_is_aweme_exported(ctx: RunContext, aweme_id: str) -> bool:
    """Check whether an aweme_id already has a kb_exported row.

    Used to deduplicate across file-path changes: the same video
    downloaded to a different path should not be exported twice.
    """
    if not aweme_id:
        return False
    with sqlite3.connect(ctx.state_db) as conn:
        row = conn.execute(
            "SELECT 1 FROM jobs WHERE aweme_id = ? AND status = 'kb_exported' LIMIT 1",
            (aweme_id,),
        ).fetchone()
    return row is not None


def db_upsert(
    ctx: RunContext,
    media_path: Path,
    status: str,
    *,
    aweme_id: str = "",
    source_url: str = "",
    title: str = "",
    transcript_path: Path | None = None,
    obsidian_path: Path | None = None,
    error_message: str = "",
) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(ctx.state_db) as conn:
        conn.execute(
            """
            INSERT INTO jobs (
                aweme_id, media_path, source_url, title, status,
                transcript_path, obsidian_path, error_message, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(media_path) DO UPDATE SET
                aweme_id = excluded.aweme_id,
                source_url = excluded.source_url,
                title = excluded.title,
                status = excluded.status,
                transcript_path = excluded.transcript_path,
                obsidian_path = excluded.obsidian_path,
                error_message = excluded.error_message,
                updated_at = excluded.updated_at
            """,
            (
                aweme_id,
                str(media_path),
                source_url,
                title,
                status,
                str(transcript_path) if transcript_path else "",
                str(obsidian_path) if obsidian_path else "",
                error_message,
                now,
                now,
            ),
        )


def yaml_scalar(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _expand_path(raw: str) -> Path:
    return Path(os.path.expandvars(raw)).expanduser()


def _read_cookie_json(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        logging.warning("读取 Cookie JSON 失败: %s", path)
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if v}


def _write_cookie_json(path: Path, cookies: dict[str, str]) -> None:
    ensure_dir(path.parent)
    path.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    _restrict_file_permissions(path)


def _restrict_file_permissions(path: Path) -> None:
    """Windows 上把 cookie 文件 ACL 收紧为当前用户可读写（ENGINEERING §2.2 P0-2）。"""
    if os.name != "nt":
        return
    try:
        import subprocess as _sp

        # 移除继承，仅保留当前用户（Domain\user）与 SYSTEM/Administrators
        _sp.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{os.getlogin()}:F"],
            capture_output=True, timeout=10,
        )
        logging.debug("cookie 文件权限已收紧: %s", path)
    except Exception as exc:  # noqa: BLE001 - 权限收紧失败不应导致写入失败
        logging.warning("cookie 文件权限收紧失败 %s: %s", path, exc)


def scrub_cookie_block(yaml_text: str) -> str:
    lines = yaml_text.splitlines()
    out: list[str] = []
    in_cookies = False
    indent = ""
    for line in lines:
        if not in_cookies and line.strip() == "cookies:":
            out.append(line)
            in_cookies = True
            indent = ""
            continue
        if in_cookies:
            if line and not line.startswith((" ", "\t")):
                in_cookies = False
            elif line.strip():
                if ":" in line:
                    key = line.split(":", 1)[0].strip()
                    out.append(f"  {key}: \"\"")
                    continue
                out.append(line)
                continue
        out.append(line)
    return "\n".join(out) + "\n"


def load_existing_cookies(config_path: Path, repo_dir: Path | None, cookie_file: Path | None = None) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if cookie_file is not None:
        cookies.update(_read_cookie_json(cookie_file))
    try:
        import yaml

        if config_path.exists():
            existing = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            existing_cookies = existing.get("cookies") or {}
            if isinstance(existing_cookies, dict):
                cookies.update({str(k): str(v) for k, v in existing_cookies.items() if v})
    except Exception:
        logging.warning("读取现有 Cookie 失败: %s", config_path)

    # 兼容旧部署：外部下载器存在时仍读取其 Cookie；仓库已移除则跳过。
    if repo_dir is not None:
        cookie_json = repo_dir / "config" / "cookies.json"
        if cookie_json.exists():
            cookies.update(_read_cookie_json(cookie_json))

    return cookies


def load_manual_urls(ctx: RunContext) -> list[str]:
    from scripts.utils import extract_url, parse_share_context

    path_value = ctx.config["downloader"].get("manual_urls_path", "")
    if not path_value:
        return []
    path = Path(path_value)
    if not path.exists():
        ensure_dir(path.parent)
        path.write_text("# 一行一个抖音视频链接\n", encoding="utf-8")
        return []
    urls: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        url = extract_url(line)
        if url:
            title_hint, tags = parse_share_context(line)
            if title_hint or tags:
                ctx.share_hints[url] = (title_hint, tags)
            urls.append(url)
        else:
            urls.append(line)
    return urls


def write_downloader_config(
    ctx: RunContext,
    *,
    urls_override: list[str] | None = None,
    mode_override: str | None = None,
) -> Path:
    downloader = ctx.config["downloader"]
    config_path = Path(downloader["config_path"])
    ensure_dir(config_path.parent)
    download_dir = Path(downloader["download_dir"])
    ensure_dir(download_dir)
    repo_value = downloader.get("repo_dir", "")
    repo_dir = Path(repo_value) if repo_value else None
    cookie_file = downloader.get("cookie_file", "")
    existing_cookies = load_existing_cookies(
        config_path,
        repo_dir,
        _expand_path(cookie_file) if cookie_file else None,
    )

    mode = mode_override or downloader.get("mode", "like")
    max_items = int(downloader.get("max_items", 0))  # 0 = unlimited
    thread = int(downloader.get("thread", 3))
    target_url = downloader["target_url"]
    manual_urls = load_manual_urls(ctx)
    # 与 inline 模式一致：命令行 --url 优先，否则合并"手动链接 + 喜欢列表"
    if urls_override:
        links = list(urls_override)
    else:
        links = list(manual_urls)
        if target_url and target_url not in links:
            links.append(target_url)

    if mode not in {"post", "like", "mix", "music", "collect", "collectmix"}:
        raise ValueError(f"Unsupported downloader.mode: {mode}")

    number = {
        "post": 0,
        "like": 0,
        "allmix": 0,
        "mix": 0,
        "music": 0,
        "collect": 0,
        "collectmix": 0,
    }
    number[mode] = max_items

    link_lines = "\n".join(f"  - {url}" for url in links)

    cookie_lines = """  msToken: ""
  ttwid: ""
  odin_tt: ""
  passport_csrf_token: ""
  sid_guard: """""
    if downloader.get("persist_cookies_in_config"):
        cookie_lines = "\n".join(
            f"  {key}: {yaml_scalar(value)}"
            for key, value in sorted(existing_cookies.items())
        ) or cookie_lines

    content = f"""# Auto-generated by douyin_kb_ingest. Edit kb_ingest.json, not this file.
link:
{link_lines}

path: {yaml_scalar(str(download_dir))}

music: true
cover: true
avatar: true
json: true

start_time: ""
end_time: ""
folderstyle: true
filename_template: "{{date}}_{{title}}_{{id}}"
folder_template: "{{date}}_{{title}}_{{id}}"
author_dir: "nickname_uid"
download_pinned: false

mode:
  - {mode}

number:
  post: {number["post"]}
  like: {number["like"]}
  allmix: {number["allmix"]}
  mix: {number["mix"]}
  music: {number["music"]}
  collect: {number["collect"]}
  collectmix: {number["collectmix"]}

increase:
  post: true
  like: true
  allmix: false
  mix: true
  music: true

thread: {thread}
retry_times: 3
proxy: ""
database: true
database_path: {yaml_scalar(str(config_path.parent / "dy_downloader.db"))}

progress:
  quiet_logs: true

transcript:
  enabled: false
  model: gpt-4o-mini-transcribe
  output_dir: ""
  response_formats:
    - txt
    - json
  api_url: https://api.openai.com/v1/audio/transcriptions
  api_key_env: OPENAI_API_KEY
  api_key: ""

browser_fallback:
  enabled: true
  headless: false
  max_scrolls: 240
  idle_rounds: 8
  wait_timeout_seconds: 600

comments:
  enabled: false
  include_replies: false
  max_comments: 0
  page_size: 20

live:
  max_duration_seconds: 0
  chunk_size: 65536
  idle_timeout_seconds: 30

notifications:
  enabled: false
  on_success: true
  on_failure: true
  providers: []

server:
  max_jobs: 500
  job_ttl_seconds: 86400

cookies:
{cookie_lines}
"""
    config_path.write_text(content, encoding="utf-8")
    logging.info("下载器配置已生成: %s", config_path)
    emit(
        ctx,
        "downloader_config_ready",
        path=str(config_path),
        mode=mode,
        max_items=max_items,
        link_source="manual_urls" if manual_urls else "target_url",
        link_count=len(links),
    )
    return config_path


def validate_target(ctx: RunContext, urls_override: list[str] | None = None) -> None:
    if urls_override:
        return
    if load_manual_urls(ctx):
        return

    downloader = ctx.config["downloader"]
    mode = downloader.get("mode", "like")
    target_url = downloader.get("target_url", "")

    if not target_url or "REPLACE_WITH_YOUR_SEC_UID" in target_url:
        raise ValueError(
            "请先在 kb_ingest.json 里配置 downloader.target_url。"
            "喜欢列表请填写真实的 https://www.douyin.com/user/{sec_uid} 主页链接。"
        )

    if mode == "like" and "/user/" not in target_url:
        raise ValueError("mode=like 需要 /user/{sec_uid} 主页链接。")

    if mode in {"collect", "collectmix"} and "favorite_collection" not in target_url:
        raise ValueError(
            "mode=collect/collectmix 需要 "
            "https://www.douyin.com/user/self?showTab=favorite_collection"
        )


def extract_aweme_id_from_url(url: str) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    modal_id = (query.get("modal_id") or [""])[0].strip()
    if modal_id.isdigit():
        return modal_id

    match = re.search(r"/video/(\d{15,25})", parsed.path)
    if match:
        return match.group(1)

    match = AWEME_RE.search(url)
    return match.group(1) if match else ""


SHORT_URL_HOSTS = {"v.douyin.com", "www.iesdouyin.com", "share.douyin.com"}


def is_short_url(url: str) -> bool:
    parsed = urlparse(url)
    return (parsed.hostname or "").lower() in SHORT_URL_HOSTS


async def resolve_short_url_to_full(url: str) -> str:
    """Follow short URL redirect with Playwright to get the final full URL.

    Douyin short links (v.douyin.com/xxxxx) do not contain a numeric aweme_id.
    We open them in a headless browser, let the redirect happen, then return
    the final URL which can be parsed by extract_aweme_id_from_url.
    """
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()
        try:
            # networkidle may never settle on some pages; fall back gracefully
            try:
                await page.goto(url, wait_until="networkidle", timeout=15000)
            except Exception:
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=10000)
                except Exception:
                    pass
            final_url = page.url
        finally:
            await context.close()
            await browser.close()
    return final_url


DOUYIN_COOKIE_DOMAINS = (".douyin.com", "www.douyin.com", ".iesdouyin.com")


def _cookies_to_playwright(cookies: dict[str, str]) -> list[dict]:
    """Convert a flat {name: value} cookie dict into Playwright's list-of-object format."""
    result = []
    for name, value in cookies.items():
        if not value:
            continue
        result.append(
            {
                "name": name,
                "value": str(value),
                "domain": ".douyin.com",
                "path": "/",
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        )
    return result


async def _extract_secuid_from_page(page) -> str:
    """Try multiple strategies to find the author's sec_uid on a loaded video page.

    Douyin delivers SSR data via several mechanisms:
      - ``window.SSR_RENDER_DATA`` (older pages)
      - Next.js Flight protocol ``self.__peace_f`` pushes (newer pages — stored as
        JSON-in-HTML that we regex out of the DOM)
      - Inline ``<script>`` blocks containing ``sec_uid``

    We also scan the raw HTML as a last resort.
    """
    # Strategy 1: window.SSR_RENDER_DATA — older SSR payload.
    ssr_json = await page.evaluate(
        "() => { try { return JSON.stringify(window.SSR_RENDER_DATA || null); } catch(e) { return 'null'; } }"
    )
    if ssr_json and ssr_json != "null":
        try:
            import json as _json
            tree = _json.loads(ssr_json)
            for key in ("videoInfo", "awemeDetail", "detail"):
                info = tree.get(key) or {}
                if not isinstance(info, dict):
                    continue
                author = info.get("author") or info.get("authorInfo") or {}
                sec_uid = str(author.get("sec_uid") or "").strip()
                if sec_uid:
                    return sec_uid
        except Exception:
            pass

    # Strategy 2: evaluate on the page — some builds expose it via global JS.
    for expr in (
        "() => { try { return (window.__NEXT_DATA__?.props?.pageProps?.videoInfo?.authorInfo?.sec_uid) || ''; } catch(e) { return ''; } }",
        "() => { try { return (window.__INIT_DATA__?.aweme?.author?.sec_uid) || ''; } catch(e) { return ''; } }",
        "() => { try { return (window.__aweme_detail?.author?.sec_uid) || ''; } catch(e) { return ''; } }",
    ):
        try:
            val = await page.evaluate(expr)
            val = str(val or "").strip()
            if val and val not in ("None", "null", "undefined"):
                return val
        except Exception:
            pass

    # Strategy 3: regex scan of the raw HTML.
    html = await page.content()
    for pat in (
        r'"sec_uid"\s*:\s*"(MS4wLjAB[a-zA-Z0-9_-]+)"',
        r'sec_uid=(MS4wLjAB[a-zA-Z0-9_-]+)',
        r'sec_uid["\s:=]+(MS4wLjAB[a-zA-Z0-9_-]+)',
    ):
        m = re.search(pat, html)
        if m:
            sec_uid = m.group(1).strip()
            if sec_uid:
                return sec_uid
    return ""


async def resolve_profile_url_from_aweme(
    repo_dir: Path | None,
    downloader_config: Path,
    aweme_url: str,
) -> str:
    """Resolve /user/{sec_uid} from an arbitrary Douyin video URL.

    Avoids the Douyin web API (which requires X-Bogus signatures); instead we
    let Playwright load the video page and read the SSR'd author sec_uid.
    Cookies from the downloader config are injected so Douyin serves the real
    video page rather than a captcha wall.
    """
    from playwright.async_api import async_playwright
    import yaml as _yaml

    # Load cookies from downloader config
    cookie_dict: dict[str, str] = {}
    if downloader_config.exists():
        try:
            cfg = _yaml.safe_load(downloader_config.read_text(encoding="utf-8")) or {}
            for key, value in (cfg.get("cookies") or {}).items():
                if value:
                    cookie_dict[str(key)] = str(value)
        except Exception:
            pass

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        if cookie_dict:
            try:
                await context.add_cookies(_cookies_to_playwright(cookie_dict))
            except Exception:
                pass
        page = await context.new_page()
        sec_uid = ""
        target = aweme_url
        try:
            # 1. Navigate to the URL. If it's a short link the redirect brings us
            #    to the full /video/<id> page; if it's already full we land there
            #    directly.
            for wait in ("domcontentloaded",):
                try:
                    await page.goto(target, wait_until=wait, timeout=15000)
                    break
                except Exception:
                    continue

            # 2. After initial load wait a moment for post-DOM JS to populate SSR globals.
            try:
                await page.wait_for_timeout(2000)
            except Exception:
                pass

            # 3. Try to grab the target from the final URL (short link redirect).
            final_url = page.url
            if is_short_url(target) and not is_short_url(final_url):
                logging.info("短链已解析为: %s", final_url)
                target = final_url

            # 4. Pull sec_uid from the loaded page.
            sec_uid = await _extract_secuid_from_page(page)
            if not sec_uid:
                # Retry after a longer wait — some SSR data is deferred.
                try:
                    await page.wait_for_timeout(3000)
                except Exception:
                    pass
                sec_uid = await _extract_secuid_from_page(page)
        finally:
            await context.close()
            await browser.close()

    sec_uid = sec_uid.strip()
    if not sec_uid:
        raise RuntimeError(
            f"Cannot extract author sec_uid from page: {aweme_url}. "
            "The page may require login or the URL may not be a video."
        )

    # 防御性校验：合法 sec_uid 必须以 MS4wLjAB 开头（Base64 编码的 UID 前缀）。
    # 如果 Playwright SSR 抽到的是页面标题而非 sec_uid，这里会立即暴露，
    # 避免把非法字符串写入 kb_ingest.json 导致后续运行全部 skip。
    if not sec_uid.startswith("MS4wLjAB"):
        raise RuntimeError(
            f"Extracted sec_uid looks invalid (not MS4wLjAB-prefixed): {sec_uid!r}. "
            f"Source URL: {aweme_url}. The page may have returned a title/captcha "
            f"instead of real SSR data."
        )

    return f"https://www.douyin.com/user/{sec_uid}"


def resolve_and_save_profile_url(
    ctx: RunContext,
    downloader_config: Path,
    aweme_url: str,
) -> str:
    import asyncio

    repo_value = ctx.config["downloader"].get("repo_dir", "")
    repo_dir = Path(repo_value) if repo_value else None
    profile_url = asyncio.run(
        resolve_profile_url_from_aweme(repo_dir, downloader_config, aweme_url)
    )
    ctx.config["downloader"]["target_url"] = profile_url
    ctx.config["downloader"]["mode"] = "like"
    ctx.config_path.write_text(
        json.dumps(ctx.config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_downloader_config(ctx)
    logging.info("已解析主页链接: %s", profile_url)
    emit(ctx, "profile_url_resolved", source_url=aweme_url, profile_url=profile_url)
    return profile_url


def run_subprocess(
    ctx: RunContext,
    cmd: list[str],
    cwd: Path,
    event_name: str,
    timeout: int = 0,
) -> int:
    logging.info("执行命令: %s", " ".join(cmd))
    emit(ctx, f"{event_name}_started", command=cmd, cwd=str(cwd))
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "TERM": os.environ.get("TERM", "xterm"),
        },
    )
    assert proc.stdout is not None
    with ctx.log_file.open("a", encoding="utf-8") as log:
        for line in proc.stdout:
            line = line.rstrip("\n")
            safe_line = line.encode(
                sys.stdout.encoding or "utf-8",
                errors="replace",
            ).decode(sys.stdout.encoding or "utf-8", errors="replace")
            print(safe_line)
            log.write(line + "\n")
    if timeout > 0:
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            logging.warning("%s 超时 %ds，正在终止", event_name, timeout)
            proc.terminate()
            code = proc.wait(timeout=30)
    else:
        code = proc.wait()
    emit(ctx, f"{event_name}_finished", returncode=code)
    return code


def run_subprocess_with_retry(
    ctx: RunContext,
    cmd: list[str],
    cwd: Path,
    event_name: str,
    retries: int = 2,
    base_delay_seconds: int = 30,
    timeout: int = 0,
) -> int:
    last_code = -1
    for attempt in range(retries + 1):
        code = run_subprocess(ctx, cmd, cwd, event_name, timeout=timeout)
        last_code = code
        if code == 0:
            if attempt > 0:
                logging.info("%s 第 %d/%d 次尝试成功", event_name, attempt + 1, retries + 1)
            return code
        if attempt < retries:
            delay = base_delay_seconds * (2 ** attempt)
            logging.warning(
                "%s 失败（退出码 %d），%ds 后重试（第 %d/%d 次）",
                event_name, code, delay, attempt + 2, retries + 1,
            )
            emit(ctx, f"{event_name}_retry", attempt=attempt + 1, delay=delay, last_code=code)
            time.sleep(delay)
    return last_code


def refresh_cookie(ctx: RunContext, downloader_config: Path) -> None:
    """刷新 Cookie：使用内嵌 Playwright 扫码登录，不再依赖外部下载器仓库。"""
    cookie_file_value = ctx.config["downloader"].get("cookie_file", "")
    save_to = (
        _expand_path(cookie_file_value)
        if cookie_file_value
        else Path(os.environ.get("APPDATA", ".")) / "douyin_kb_ingest" / "cookies.local.json"
    )
    ensure_dir(save_to.parent)
    print("\n[!] Cookie 已过期或不存在，需要重新登录抖音")
    cookies = DouyinDownloader.login_interactive(str(save_to))
    if not cookies:
        raise RuntimeError("cookie refresh cancelled or failed")
    _write_cookie_json(save_to, cookies)
    emit(ctx, "cookie_refreshed", cookie_file=str(save_to), cookie_count=len(cookies))
    migrate_and_scrub_cookies(ctx, downloader_config)


def migrate_and_scrub_cookies(ctx: RunContext, downloader_config: Path, repo_dir: Path | None = None) -> None:
    cookie_file_value = ctx.config["downloader"].get("cookie_file", "")
    if not cookie_file_value:
        return
    cookie_file = _expand_path(cookie_file_value)
    cookies = load_existing_cookies(downloader_config, repo_dir, cookie_file=None)
    if cookies:
        _write_cookie_json(cookie_file, cookies)
        emit(ctx, "cookies_migrated", cookie_file=str(cookie_file), cookie_count=len(cookies))
    if downloader_config.exists():
        downloader_config.write_text(
            scrub_cookie_block(downloader_config.read_text(encoding="utf-8")),
            encoding="utf-8",
        )
        emit(ctx, "downloader_config_cookies_scrubbed", path=str(downloader_config))


def run_downloader(ctx: RunContext, downloader_config: Path) -> None:
    repo_value = ctx.config["downloader"].get("repo_dir", "")
    repo_dir = Path(repo_value) if repo_value else None
    if repo_dir is None or not (repo_dir / "run.py").exists():
        raise RuntimeError("外部下载器已移除或被禁用，请使用 downloader_mode=inline")

    cmd = [sys.executable, "run.py", "-c", str(downloader_config)]
    if ctx.config["downloader"].get("show_warnings", True):
        cmd.append("--show-warnings")

    # downloader 在 anti-bot 触发时会退化为 browser_fallback 滚动，最长可达 600 秒
    timeout = int(ctx.config["runtime"].get("downloader_timeout_seconds", 900))
    code = run_subprocess_with_retry(
        ctx, cmd, repo_dir, "download",
        retries=2, base_delay_seconds=30, timeout=timeout,
    )
    if code != 0:
        raise RuntimeError(f"downloader failed: exit {code}")


# 浏览器指纹池：每次运行随机选一个 UA，降低长期固定指纹被识别的概率
_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]


def run_downloader_inline(
    ctx: RunContext,
    downloader_config: Path,
    *,
    urls_override: list[str] | None = None,
    mode_override: str | None = None,
) -> tuple[int, int]:
    """Playwright + SSR inline downloader — replaces subprocess run.py dependency.

    Mirrors run_downloader()'s download_dir/layout contract so downstream
    find_media_files() / transcribe / Obsidian export work unchanged.
    """
    downloader_cfg = ctx.config["downloader"]
    download_dir = Path(downloader_cfg["download_dir"])
    ensure_dir(download_dir)
    repo_value = downloader_cfg.get("repo_dir", "")
    repo_dir = Path(repo_value) if repo_value else None

    # --- resolve URLs (manual list + likes target, merged) ------------------
    # 命令行 --url 优先级最高（临时测试用）；否则把"手动链接"与"喜欢列表"合并处理，
    # 让自动抓喜欢与手动贴链接可以共存（旧版是短路 OR，有手动链接就跳过喜欢列表）。
    manual_urls = load_manual_urls(ctx)
    if urls_override:
        raw_urls = list(urls_override)
    else:
        raw_urls = list(manual_urls)
        target_url = downloader_cfg.get("target_url", "")
        if target_url and target_url not in raw_urls:
            raw_urls.append(target_url)
    mode = mode_override or downloader_cfg.get("mode", "like")
    max_items = int(downloader_cfg.get("max_items", 0))  # 0 = unlimited

    # --- cookies -------------------------------------------------------------
    cookie_file = downloader_cfg.get("cookie_file", "")
    cookies = load_existing_cookies(
        downloader_config,
        repo_dir,
        _expand_path(cookie_file) if cookie_file else None,
    )
    if not cookies:
        logging.warning("内嵌下载器未加载到 Cookie，页面解析可能失败")

    # --- user-agent：每次运行从池中随机选一个，避免长期固定指纹 ---------------
    user_agent = random.choice(_UA_POOL)
    # --- 代理（可选，来自 config，默认空=不用代理）---------------------------
    proxy = str(downloader_cfg.get("proxy", "") or "")
    # --- Edge 复用开关 (2026-07-30 新增) -----------------------------------
    use_edge_reuse = bool(ctx.config.get("runtime", {}).get("reuse_edge_user_data", False))

    downloader = DouyinDownloader(
        cookies=cookies,
        download_dir=str(download_dir),
        user_agent=user_agent,
        headless=True,
        proxy=proxy,
        reuse_edge_user_data=use_edge_reuse,
    )

    emit(
        ctx,
        "inline_download_started",
        url_count=len(raw_urls),
        mode=mode,
        max_items=max_items,
        has_cookies=bool(cookies),
    )

    downloaded_count = 0
    video_attempts = 0
    video_success = 0
    consecutive_fail = 0  # 连续下载失败计数：用于风控疑似检测

    try:
        downloader.launch()
        logging.info("内嵌下载器已启动，URL 数量: %d", len(raw_urls))

        for idx, raw_url in enumerate(raw_urls, 1):
            url = (raw_url or "").strip()
            if not url:
                continue

            # manual_urls entry may be a short URL → resolve first
            target_url = url
            if is_short_url(target_url):
                try:
                    target_url = downloader.resolve_short_url(target_url)
                    logging.info("短链解析成功: %s -> %s", url, target_url)
                    # 分享文案上下文跟着短链迁移到完整 URL
                    if url in ctx.share_hints:
                        ctx.share_hints[target_url] = ctx.share_hints.pop(url)
                except Exception:
                    logging.warning("短链解析失败: %s", url)
                    continue

            url_type = downloader.classify_url(target_url)
            logging.info("[%d/%d] 处理 %s 链接: %s", idx, len(raw_urls), url_type, target_url)

            if url_type == "video":
                video_attempts += 1
                result = _download_single_video(ctx, downloader, target_url, download_dir)
                if result > 0:
                    video_success += 1
                    downloaded_count += result
                    consecutive_fail = 0
                elif result < 0:
                    consecutive_fail = 0  # 图文/空作品跳过，不是失败，不计入风控
                else:
                    consecutive_fail += 1
                    if consecutive_fail >= 3:
                        _handle_risk_control(ctx)
                        break

            elif url_type == "profile":
                # /user/self?modal_id=xxx 带了具体视频 ID → 只下载那个视频
                modal_id = ""
                if "modal_id=" in target_url:
                    m = re.search(r"modal_id=(\d{15,25})", target_url)
                    if m:
                        modal_id = m.group(1)
                if modal_id:
                    logging.info("profile 链接含 modal_id=%s，作为单视频下载", modal_id)
                    video_attempts += 1
                    result = _download_single_video(ctx, downloader,
                                                     f"https://www.douyin.com/video/{modal_id}",
                                                     download_dir)
                    if result > 0:
                        video_success += 1
                        downloaded_count += result
                    continue

                sec_uid = _extract_secuid_from_url(target_url)
                # /user/self 等特殊 URL 需要从页面中解析出真实的 sec_uid
                if not sec_uid and "/user/self" in target_url:
                    logging.info("/user/self 链接，从页面解析 sec_uid...")
                    sec_uid = downloader.resolve_self_secuid()
                    if sec_uid:
                        logging.info("解析到自身 sec_uid: %s...", sec_uid[:16])
                if not sec_uid:
                    logging.warning("无法从 %s 提取 sec_uid，已跳过", target_url)
                    continue
                downloaded_count += _fetch_profile_and_download(
                    ctx, downloader, sec_uid, mode, max_items, download_dir
                )

            else:
                logging.warning("无法识别 %s 的链接类型，已跳过", target_url)

            # 拟人限速：多个链接之间随机停顿，避免零延迟连续硬刷触发风控
            if idx < len(raw_urls):
                delay = random.uniform(3, 8)
                logging.info("拟人延时 %.1fs", delay)
                time.sleep(delay)

    finally:
        downloader.close()
        logging.info("内嵌下载器已退出")
        emit(ctx, "inline_download_finished", items=downloaded_count)

    failed_count = video_attempts - video_success
    if failed_count > 0:
        logging.warning(
            "内嵌下载器：成功 %d 个，失败 %d 个（无效/占位视频）",
            video_success, failed_count,
        )
    return downloaded_count, failed_count


def _extract_secuid_from_url(url: str) -> str:
    """Pull sec_uid out of a /user/{sec_uid} profile URL."""
    parsed = urlparse(url)
    match = re.search(r"/user/([A-Za-z0-9_-]{10,})", parsed.path)
    return match.group(1) if match else ""


def _is_no_video_content(aweme_data: dict) -> bool:
    """检测图文/空作品：时长明确为 0 且无码率信息 → 没有视频流，无法下载与转写。

    抖音图文作品（图片+音乐）没有视频流，play_addr 指向占位/音乐文件，
    下载必然"无效（占位或截断）"。识别后应记录跳过，而非反复重试。

    注意：必须区分 duration_ms 为 None（fetch 不完整，应重试）和明确为 0
    （真无视频流）。fetch 偶尔只返回标题不返回时长，若把 None 当 0 会误判
    正常视频为图文，导致漏采。

    Fix 2026-07-30: fetch_video_page 的 fallback 路径（_ROUTER_DATA / <video>
    currentSrc）会返回 {duration_ms: 0, video: {play_addr: {url_list: [真URL]}}}
    这种"duration=0 但有真 CDN URL"的 dict。旧的 duration+bit_rate 双重判断
    100% 误判这种为"无视频流"。新增 URL guard：有真 play_addr URL 就直接
    返回 False，不再用 duration/bit_rate 误判。
    """
    if not aweme_data:
        return False
    video = aweme_data.get("video") or {}
    play_addr = video.get("play_addr") or {}
    urls = play_addr.get("url_list") or []
    real_urls = [u for u in urls if isinstance(u, str) and u.startswith("http") and not _is_placeholder_src(u)]
    if real_urls:
        # 有真 CDN URL → 一定有视频流, 跳过误判
        return False
    duration = aweme_data.get("duration_ms")  # 保留 None，不用 `or 0`
    bit_rate = video.get("bit_rate") or []
    return duration == 0 and not bit_rate


def _download_single_video(
    ctx: RunContext, downloader: "DouyinDownloader", target_url: str, download_dir: Path
) -> int:
    """Download one video by aweme_id (extracted from URL / modal_id).

    CDN URLs expire quickly — on failure, re-fetch the video page for fresh
    URLs and retry up to 2 additional times.

    Returns 1 if a file was saved, else 0.
    """
    aweme_id = extract_aweme_id_from_url(target_url)
    if not aweme_id:
        logging.warning("无法从 %s 提取 aweme_id", target_url)
        return 0

    max_attempts = 3
    for attempt in range(max_attempts):
        try:
            aweme_data = downloader.fetch_video_page(aweme_id)
            if not aweme_data:
                logging.warning("视频页解析失败（第 %d 次）: %s", attempt + 1, aweme_id)
                if attempt < max_attempts - 1:
                    time.sleep(2 ** attempt + random.uniform(0, 1))  # 指数退避
                continue
            # 图文/空作品：无视频流，下载和转写都没意义 → 记录跳过（返回 -1，区别于下载失败）
            if _is_no_video_content(aweme_data):
                # 防御性日志: 2026-07-30 修复后, 这种"误判"应不再发生, 但保留日志方便下次失败排查
                _v = aweme_data.get("video") or {}
                _pa = _v.get("play_addr") or {}
                _urls = _pa.get("url_list") or []
                logging.warning(
                    "[diag] _is_no_video_content=True for %s (duration_ms=%s, bit_rate_n=%d, play_addr_n=%d, first_url=%s)",
                    aweme_id,
                    aweme_data.get("duration_ms"),
                    len(_v.get("bit_rate") or []),
                    len(_urls),
                    (_urls[0] or "")[:120] if _urls else "",
                )
                # 防 fetch 不稳定误判：再抓一次确认（第二次拿到视频流就继续下载）
                recheck = downloader.fetch_video_page(aweme_id)
                if recheck and not _is_no_video_content(recheck):
                    logging.info("%s 二次抓取拿到视频流，非图文作品，继续下载", aweme_id)
                    aweme_data = recheck
                else:
                    # 已采集成功的不回退为 skipped（应对视频状态变化或抓取异常）
                    if db_is_aweme_exported(ctx, aweme_id):
                        logging.info("%s 已采集过，忽略本次无视频流检测", aweme_id)
                        return 0
                    logging.info("检测到图文/空作品（无视频流），记录并跳过: %s", aweme_id)
                    db_upsert(
                        ctx, Path("downloaded") / "_no_video" / aweme_id,
                        "skipped_no_video", aweme_id=aweme_id, source_url=target_url,
                        error_message="图文/空作品，无视频流，无法转写",
                    )
                    emit(ctx, "inline_video_skipped_no_video", aweme_id=aweme_id)
                    return -1
            saved = downloader.download_video(aweme_data, download_dir)
            if saved:
                emit(ctx, "inline_video_downloaded", aweme_id=aweme_id, path=str(saved))
                return 1
            if attempt < max_attempts - 1:
                logging.info("CDN 下载失败，重新抓取页面获取新 URL（第 %d/%d 次）",
                             attempt + 2, max_attempts)
                time.sleep(2 ** attempt + random.uniform(0, 1))  # 指数退避
        except Exception:
            logging.exception("视频下载异常（第 %d 次）: %s", attempt + 1, aweme_id)
            if attempt < max_attempts - 1:
                time.sleep(2 ** attempt + random.uniform(0, 1))  # 指数退避

    emit(ctx, "inline_download_failed", aweme_id=aweme_id,
         reason=f"下载失败（已重试 {max_attempts} 次）")
    # 下载失败落库：记录 aweme_id + 源 URL，便于"失败重试"重新下载。
    # media_path 用占位路径（磁盘无文件），process_downloaded_media 不会处理它，
    # 但 reset_failed_jobs 会据此收集 source_url 加入重试下载列表。
    db_upsert(
        ctx,
        Path("downloads") / "_failed_download" / aweme_id,
        "failed_download",
        aweme_id=aweme_id,
        source_url=target_url,
        error_message=f"下载失败（已重试 {max_attempts} 次）",
    )
    return 0


def _fetch_profile_and_download(
    ctx: RunContext,
    downloader: "DouyinDownloader",
    sec_uid: str,
    mode: str,
    max_items: int,
    download_dir: Path,
) -> int:
    """Fetch a profile (post/like) list and download every new video.

    Returns the number of files saved.
    """
    import random as _random

    # 增量续传：传入已处理过的 aweme_id，翻到已处理过的视频就停
    existing_ids = db_get_exported_aweme_ids(ctx) if mode == "like" else None
    items = downloader.fetch_profile_videos(
        sec_uid, mode=mode, max_items=max_items,
        max_scrolls=12, existing_ids=existing_ids,
    )
    video_items = [it for it in items if it.get("aweme_id")]
    logging.info(
        "profile %s: fetched %d items (%d videos)",
        sec_uid[:16], len(items), len(video_items),
    )

    # 防封：单次最多下载上限 + 随机间隔
    max_dl = int(ctx.config["runtime"].get("max_downloads_per_run", 10) or 10)
    if max_dl > 0 and len(video_items) > max_dl:
        logging.warning("本次需下载 %d 个，超过上限 %d，只处理前 %d 个",
                        len(video_items), max_dl, max_dl)
        video_items = video_items[:max_dl]

    saved_count = 0
    for vi_idx, vi in enumerate(video_items, 1):
        # ── 防封：真人行为模拟 ──
        if vi_idx > 1:
            # 基础间隔 5~15 秒（刷视频的自然节奏）
            delay = _random.uniform(5.0, 15.0)
            # 每 2~3 个视频后，有 60% 概率来一次长停顿（放手机/切屏）
            if vi_idx % _random.randint(2, 3) == 0 and _random.random() < 0.6:
                extra = _random.uniform(20.0, 45.0)
                logging.info("防封：模拟离开，额外等待 %.0f 秒...", extra)
                time.sleep(extra)
            logging.info("防封等待 %.1f 秒后下载下一个...", delay)
            time.sleep(delay)

        try:
            saved = downloader.download_video(vi, download_dir)
            if saved:
                saved_count += 1
                emit(
                    ctx,
                    "inline_video_downloaded",
                    aweme_id=vi.get("aweme_id", ""),
                    path=str(saved),
                    profile_index=vi_idx,
                )
        except Exception:
            logging.exception("主页视频下载失败: %s", vi.get("aweme_id"))
    return saved_count


def extract_aweme_id(path: Path) -> str:
    candidates = [path.stem, path.parent.name]
    for candidate in candidates:
        match = AWEME_RE.search(candidate)
        if match:
            return match.group(1)
    return ""


def title_from_path(path: Path) -> str:
    name = path.parent.name if path.parent.name else path.stem
    name = re.sub(r"[_-]?\d{15,25}$", "", name)
    return name.strip("_- ") or path.stem


def safe_filename(value: str, limit: int = 80) -> str:
    value = re.sub(r'[\\/:*?"<>|]', "_", value).strip()
    value = re.sub(r"\s+", " ", value)
    return (value[:limit].rstrip() or "未命名")


def find_media_files(ctx: RunContext) -> list[Path]:
    download_dir = Path(ctx.config["downloader"]["download_dir"])
    extensions = {x.lower() for x in ctx.config["runtime"]["media_extensions"]}
    files = [
        p for p in download_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in extensions and ".tmp" not in p.name.lower()
    ]
    files.sort(key=lambda p: p.stat().st_mtime)
    return files


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def cleanup_downloaded_media(ctx: RunContext, media_path: Path, reason: str) -> bool:
    download_dir = Path(ctx.config["downloader"]["download_dir"]).resolve()
    if not media_path.exists():
        return False
    # 保留期：下载后保留 N 个自然日再清理（0 = 立即清理，旧行为）。
    # 用原始视频文件 mtime 代表下载时间；按跨自然日判断，符合"第二天删"的直觉，
    # 避免"精确 24 小时"在白天下载+凌晨定时跑时退化成"隔一天才删"。
    retention = int(ctx.config.get("runtime", {}).get("cleanup_retention_days", 0))
    if retention > 0:
        try:
            age_days = (date.today() - date.fromtimestamp(media_path.stat().st_mtime)).days
        except OSError:
            age_days = 0
        if age_days < retention:
            logging.info(
                "保留下载文件（保留期 %d 天，当前 %d 天）: %s",
                retention,
                age_days,
                media_path,
            )
            emit(
                ctx,
                "media_cleanup_deferred",
                media_path=str(media_path),
                reason=reason,
                age_days=age_days,
                retention_days=retention,
                message=f"原视频暂存，{retention - age_days} 天后再清理：{media_path.name}",
            )
            return False
    target: Path
    if media_path.parent != download_dir and _is_inside(media_path.parent, download_dir):
        target = media_path.parent
    elif _is_inside(media_path, download_dir):
        target = media_path
    else:
        logging.warning("拒绝清理下载目录外的文件: %s", media_path)
        emit(
            ctx,
            "media_cleanup_failed",
            media_path=str(media_path),
            reason=reason,
            error="路径不在下载目录内，已拒绝清理",
        )
        return False

    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

        parent = target.parent
        while parent != download_dir and _is_inside(parent, download_dir):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

        logging.info("已清理下载文件: %s", target)
        emit(
            ctx,
            "media_cleanup_done",
            media_path=str(media_path),
            cleaned_path=str(target),
            reason=reason,
            message=f"已清理本地下载文件：{target.name}",
        )
        return True
    except Exception as exc:  # noqa: BLE001 - cleanup should not fail the ingest.
        logging.warning("清理下载文件失败: %s - %s", target, exc)
        emit(
            ctx,
            "media_cleanup_failed",
            media_path=str(media_path),
            cleaned_path=str(target),
            reason=reason,
            error=str(exc),
        )
        return False


def _require_audio_track(path: str) -> None:
    """Fail fast with a clear error if the media has no audio stream.

    The inline downloader can capture Douyin's 'video unavailable' placeholder
    (uuu_265.mp4) or a truncated file — both lack an audio track, which makes
    faster-whisper raise an opaque ``IndexError``. Probe first so the batch
    marks the file failed (and keeps going) instead of crashing.
    """
    try:
        import av
    except Exception:
        return  # av unavailable — let faster-whisper attempt; if it fails, it fails
    try:
        with av.open(path) as container:
            if not list(container.streams.audio):
                raise ValueError(
                    f"no audio track in {path} — likely a Douyin placeholder/truncated "
                    "download, not a real video. Re-run the download."
                )
    except ValueError:
        raise
    except Exception as exc:  # unreadable container == corrupt download
        raise ValueError(f"cannot read media {path}: {exc}") from exc


def _media_duration_seconds(path: Path) -> float | None:
    try:
        import av
    except Exception:
        return None
    try:
        with av.open(str(path)) as container:
            if container.duration:
                return float(container.duration / av.time_base)
            durations = [
                float(stream.duration * stream.time_base)
                for stream in container.streams
                if stream.duration is not None and stream.time_base is not None
            ]
            return max(durations) if durations else None
    except Exception:
        return None


def _format_seconds(seconds: float | int | None) -> str:
    if seconds is None:
        return "未知"
    total = max(0, int(round(float(seconds))))
    minutes, sec = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}小时{minutes}分{sec}秒"
    if minutes:
        return f"{minutes}分{sec}秒"
    return f"{sec}秒"


def _get_sensevoice_model(options: dict[str, Any]):
    """加载 SenseVoice-Small 模型（单例缓存）。"""
    from funasr import AutoModel

    model_name = options.get("sensevoice_model", "iic/SenseVoiceSmall")
    device = options.get("device", "cpu")
    key = (model_name, device)

    if key not in MODEL_CACHE:
        logging.info("正在加载本地 SenseVoice 模型（首次使用需下载约 900MB，请保持窗口打开）...")
        try:
            MODEL_CACHE[key] = AutoModel(
                model=model_name,
                trust_remote_code=True,
                device=device,
                disable_update=True,
            )
        except Exception as exc:
            raise RuntimeError(
                f"SenseVoice 模型加载失败：{model_name}。"
                "请确认已安装 funasr 和 torch。"
            ) from exc
    return MODEL_CACHE[key], model_name, device


def _get_whisper_model(options: dict[str, Any]):
    """[已废弃] 保留以兼容旧配置，新代码请使用 _get_sensevoice_model。"""
    from faster_whisper import WhisperModel

    model_arg = options.get("model_path") or options.get("model", "base")
    configured_path = str(options.get("model_path") or "").strip()
    if configured_path and not Path(configured_path).exists():
        raise RuntimeError(
            f"本地转写模型不存在：{configured_path}。请检查[转写设置]中的模型路径。")
    device = options.get("device", "cpu")
    if device == "auto":
        device = "cuda" if shutil.which("nvidia-smi") else "cpu"
    if device == "cuda":
        _ensure_cuda_dll_dirs()
    compute_type = options.get("compute_type", "int8")
    key = (str(model_arg), str(device), str(compute_type))
    if key not in MODEL_CACHE:
        try:
            MODEL_CACHE[key] = WhisperModel(model_arg, device=device, compute_type=compute_type)
        except Exception as exc:
            model_name = options.get("model", "base")
            raise RuntimeError(
                f"转写模型 [{model_name}] 加载失败。当前没有可用的本地模型，"
                "联网下载也未成功；请配置本地模型路径后重试。"
            ) from exc
    return MODEL_CACHE[key], model_arg, device, compute_type


def _configured_ffmpeg(options: dict[str, Any]) -> str | None:
    configured = os.path.expandvars(str(options.get("ffmpeg_path") or "").strip())
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent.parent / path
        if path.exists():
            return str(path)
    return shutil.which("ffmpeg")


def _ensure_cuda_dll_dirs() -> None:
    global CUDA_DLL_DIRS_ADDED
    if CUDA_DLL_DIRS_ADDED:
        return
    candidates: list[Path] = []
    cuda_path = os.environ.get("CUDA_PATH")
    if cuda_path:
        candidates.append(Path(cuda_path) / "bin")
    cuda_root = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA")
    if cuda_root.exists():
        candidates.extend(sorted((p / "bin" for p in cuda_root.glob("v12.*")), reverse=True))
        candidates.extend(sorted((p / "bin" for p in cuda_root.glob("v13.*")), reverse=True))
    existing = [p for p in candidates if p.exists()]
    for path in existing:
        try:
            os.add_dll_directory(str(path))
        except Exception:
            pass
    if existing:
        current_path = os.environ.get("PATH", "")
        os.environ["PATH"] = ";".join(str(p) for p in existing) + ";" + current_path
    CUDA_DLL_DIRS_ADDED = True


def _ffmpeg_input_path(media_path: Path, tmpdir: Path) -> Path:
    """ffmpeg on Windows may fail on non-ASCII paths; stage a safe copy."""
    try:
        if str(media_path).isascii():
            return media_path
        safe = tmpdir / ("input" + media_path.suffix.lower())
        if not safe.exists():
            shutil.copy2(media_path, safe)
        return safe
    except Exception as exc:
        logging.warning("媒体路径含非 ASCII 字符，暂存失败: %s", exc)
        return media_path


def _prepare_audio_for_transcription(media_path: Path, options: dict[str, Any]) -> tuple[Path, Path | None]:
    if not options.get("preprocess_audio", True):
        return media_path, None
    ffmpeg = _configured_ffmpeg(options)
    if not ffmpeg:
        logging.warning("未找到 ffmpeg，改为直接转写原始媒体文件")
        return media_path, None

    tmpdir = Path(tempfile.mkdtemp(prefix="douyin-kb-audio-"))
    # 讯飞 API 对超长/含特殊字符的文件名签名校验有 bug（100009）
    # 用安全短名避免 — ASCII 字母数字 + 下划线，不超过 60 字符
    safe_stem = re.sub(r"[^A-Za-z0-9_]", "_", media_path.stem)[:60].strip("_") or "audio"
    audio_path = tmpdir / f"{safe_stem}.wav"
    input_path = _ffmpeg_input_path(media_path, tmpdir)
    cmd = [
        str(ffmpeg),
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        str(audio_path),
    ]
    # 部分 Windows 环境会拒绝 ffmpeg 直接创建输出文件（Permission denied）。
    # 让 ffmpeg 输出到 stdout，由 Python 落盘，绕开子进程写权限问题。
    cmd[-1] = "-"
    cmd[-1:-1] = ["-f", "wav"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not proc.stdout:
        logging.warning(
            "ffmpeg 预处理失败，改为直接转写原始媒体文件: %s",
            proc.stderr[-500:].decode("utf-8", "replace"),
        )
        shutil.rmtree(tmpdir, ignore_errors=True)
        return media_path, None
    audio_path.write_bytes(proc.stdout)
    return audio_path, tmpdir


def _prepare_audio_chunks_for_transcription(
    media_path: Path,
    options: dict[str, Any],
    chunk_seconds: int,
) -> tuple[list[tuple[Path, float]], Path | None]:
    if not options.get("preprocess_audio", True):
        return [(media_path, 0.0)], None
    ffmpeg = _configured_ffmpeg(options)
    if not ffmpeg:
        logging.warning("未找到 ffmpeg，长视频无法切片，改为直接转写原始媒体文件")
        return [(media_path, 0.0)], None

    tmpdir = Path(tempfile.mkdtemp(prefix="douyin-kb-chunks-"))
    input_path = _ffmpeg_input_path(media_path, tmpdir)
    pattern = tmpdir / "chunk_%04d.wav"
    cmd = [
        str(ffmpeg),
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-f",
        "segment",
        "-segment_time",
        str(chunk_seconds),
        "-reset_timestamps",
        "1",
        str(pattern),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    chunks = sorted(tmpdir.glob("chunk_*.wav"))
    if proc.returncode != 0 or not chunks:
        logging.warning("ffmpeg 切片失败，改为直接转写原始媒体文件: %s", proc.stderr[-500:])
        shutil.rmtree(tmpdir, ignore_errors=True)
        return [(media_path, 0.0)], None
    return [(chunk, index * float(chunk_seconds)) for index, chunk in enumerate(chunks)], tmpdir


def _transcript_quality(segment_infos: list[dict[str, Any]]) -> dict[str, Any]:
    if not segment_infos:
        return {
            "transcript_quality": "low",
            "avg_logprob": 0.0,
            "low_confidence_segments": 0,
        }
    logprobs = [x["avg_logprob"] for x in segment_infos if x.get("avg_logprob") is not None]
    no_speech = [x["no_speech_prob"] for x in segment_infos if x.get("no_speech_prob") is not None]
    avg_logprob = sum(logprobs) / len(logprobs) if logprobs else 0.0
    max_no_speech = max(no_speech) if no_speech else 0.0
    low_conf = sum(
        1
        for x in segment_infos
        if (x.get("avg_logprob") is not None and x["avg_logprob"] < -1.0)
        or (x.get("no_speech_prob") is not None and x["no_speech_prob"] > 0.6)
    )
    if avg_logprob >= -0.45 and low_conf == 0:
        quality = "high"
    elif avg_logprob >= -1.0 and low_conf <= max(1, len(segment_infos) // 5):
        quality = "medium"
    else:
        quality = "low"
    return {
        "transcript_quality": quality,
        "avg_logprob": avg_logprob,
        "max_no_speech_prob": max_no_speech,
        "low_confidence_segments": low_conf,
    }


def transcribe_media(ctx: RunContext, media_path: Path) -> tuple[str, dict[str, Any]]:
    """使用转写适配层转写媒体文件。支持 provider 切换和降级。"""
    from scripts.transcribers import TranscriberFactory, ProviderNotAvailableError

    options = ctx.config["transcribe"]
    _require_audio_track(str(media_path))
    media_duration = _media_duration_seconds(media_path)
    duration_text = _format_seconds(media_duration)

    t0 = time.time()

    audio_path, tmpdir = _prepare_audio_for_transcription(media_path, options)

    try:
        provider = str(options.get("provider", "local") or "local").lower()
        fallback_provider = str(options.get("fallback_provider", "none") or "none").lower()
        allow_local_fallback = bool(options.get("allow_local_fallback", False))
        result = None
        used_provider = provider
        last_error = ""

        LOCAL_ALIASES = {"local", "sensevoice", "local_sensevoice"}
        is_local = provider in LOCAL_ALIASES

        def _try_one(name: str):
            """尝试单个 provider，返回 (result, error_msg)。"""
            transcriber = TranscriberFactory.create(name, options)
            if not (transcriber and transcriber.initialize()):
                return None, f"{name} 初始化失败或不可用"
            try:
                r = transcriber.transcribe(audio_path)
                if r and r.success:
                    return r, ""
                return None, (r.error if r else "未知错误")
            except Exception as exc:
                return None, str(exc)
            finally:
                transcriber.close()

        if is_local:
            # 本地主转写（无需网络鉴权）
            result, last_error = _try_one(provider)
            used_provider = provider
            if result:
                logging.info(f"本地 provider [{provider}] 转写成功")
        else:
            # 云端链：主 → 第二（如 xfyun → tencent），逐个尝试
            cloud_chain = [provider]
            if (fallback_provider not in {"", "none", "disabled", "off"}
                    and fallback_provider not in LOCAL_ALIASES
                    and fallback_provider != provider):
                cloud_chain.append(fallback_provider)
            for name in cloud_chain:
                r, err = _try_one(name)
                if r:
                    result, used_provider = r, name
                    logging.info(f"provider [{name}] 转写成功")
                    break
                last_error = err
                logging.warning(f"provider [{name}] 不可用: {err}")
            # 云端全失败 → 本地最终兜底（仅在启用时），并弹窗通知
            if result is None and allow_local_fallback:
                _notify_cloud_transcribe_down(last_error)
                r, err = _try_one("local_sensevoice")
                if r:
                    result, used_provider = r, "local_sensevoice"
                    logging.info("本地兜底 [local_sensevoice] 转写成功")
                else:
                    last_error = err
                    logging.error(f"本地兜底 [local_sensevoice] 也失败: {err}")

        if result is None or not result.success:
            error_msg = result.error if result else (last_error or "所有 provider 均不可用")
            error_explanation = explain_transcribe_error(error_msg, provider=used_provider)
            elapsed = time.time() - t0
            logging.error(f"转写失败: {error_msg}")
            logging.error("转写失败解释: %s", error_explanation)
            return "", {
                "language": "zh", "duration": media_duration,
                "media_duration": media_duration,
                "duration_text": duration_text, "elapsed": elapsed,
                "elapsed_text": _format_seconds(elapsed),
                "provider": used_provider,
                "segment_count": 0, "transcript_quality": "low",
                "error": error_msg,
                "error_explanation": error_explanation,
            }

        elapsed = time.time() - t0

        if not result.text.strip():
            logging.warning("转写结果为空")
            return "", {
                "language": "zh", "duration": result.duration,
                "media_duration": media_duration,
                "duration_text": duration_text, "elapsed": elapsed,
                "elapsed_text": _format_seconds(elapsed),
                "provider": result.provider,
                "segment_count": 0, "transcript_quality": "low",
                "empty_reason": result.empty_reason,
            }

        sentences = [s.strip() for s in result.text.split("\n") if s.strip()]
        if not sentences:
            sentences = [result.text.strip()]

        lines = "\n".join(f"[{i+1}] {s}" for i, s in enumerate(sentences))

        quality = "high" if len(sentences) >= 10 and len(result.text) >= 200 else "medium"

        return lines, {
            "language": "zh", "duration": result.duration,
            "media_duration": media_duration,
            "duration_text": duration_text, "elapsed": elapsed,
            "elapsed_text": _format_seconds(elapsed),
            "provider": result.provider,
            "confidence": result.confidence,
            "segment_count": len(sentences),
            "transcript_quality": quality,
            "segments": result.segments,
        }

    finally:
        if tmpdir is not None:
            shutil.rmtree(tmpdir, ignore_errors=True)


def write_obsidian_note(
    ctx: RunContext,
    media_path: Path,
    transcript: str,
    info: dict[str, Any],
    enriched: dict[str, Any] | None = None,
) -> Path:
    from scripts.kb_processor import build_obsidian_sections

    inbox_dir = Path(ctx.config["knowledge_base"]["inbox_dir"])
    inbox_dir = ensure_dir(inbox_dir)
    aweme_id = extract_aweme_id(media_path)
    title = title_from_path(media_path)
    date_str = datetime.now().strftime("%Y-%m-%d")
    source_url = f"https://www.douyin.com/video/{aweme_id}" if aweme_id else ""

    # 分享文案提示：匹配 URL 或 aweme_id
    hint_title = ""
    hint_tags: list[str] = []
    for hint_url, (htext, htags) in ctx.share_hints.items():
        if aweme_id and aweme_id in hint_url:
            hint_title = htext
            hint_tags = htags
            break
        if hint_url == source_url:
            hint_title = htext
            hint_tags = htags
            break
    # 分享文案的标题优先于文件名提取的标题
    if hint_title and len(hint_title) >= 4:
        title = hint_title

    # 读取下载时保存的 data.json 获取点赞/评论/收藏等统计数据
    data_json = media_path.parent / f"{media_path.stem}_data.json"
    stats: dict[str, int] = {}
    if data_json.exists():
        try:
            raw_data = json.loads(data_json.read_text(encoding="utf-8"))
            for k in ("digg_count", "comment_count", "share_count", "collect_count"):
                v = raw_data.get(k, 0)
                if v:
                    stats[k] = int(v)
        except Exception:
            pass
    id_suffix = f"_{aweme_id}" if aweme_id else ""
    filename = f"{date_str}_{safe_filename(title)}{id_suffix}.md"
    out_path = inbox_dir / filename
    counter = 2
    while out_path.exists():
        out_path = inbox_dir / f"{date_str}_{safe_filename(title)}{id_suffix}_{counter}.md"
        counter += 1

    from datetime import timedelta
    created_dt = datetime.now().date()
    verify_dt = created_dt + timedelta(days=30)
    created_iso = created_dt.isoformat()
    verify_iso = verify_dt.isoformat()

    # 用 LLM 加工结果填充占位符
    sections = build_obsidian_sections(enriched, transcript)
    llm_tags = sections.get("tags", [])

    # 合并标签：基础标签 + LLM 推荐标签
    base_tags = [
        "type/video-transcript",
        "domain/video",
        "domain/content",
        "source/douyin",
        "status/draft",
        "project/knowledge-base",
    ]
    # 标签合规：只允许知识库冻结的 5 个命名空间 (type|domain|project|source|status)/*
    # - transcript-quality/* 不再作为标签注入（transcript_quality 字段已单独保存该信息）
    # - 不合规标签（LLM 自由标签、抖音中文 hashtag）一律转入 categories_normalized 人类分类字段
    allowed_tag = re.compile(r"^(type|domain|project|source|status)/[a-z0-9][a-z0-9-]*$")
    all_tags = list(base_tags)
    human_categories: list[str] = []
    for t in llm_tags:
        t = str(t)
        if t in all_tags:
            continue
        if allowed_tag.match(t):
            all_tags.append(t)
        elif t and t not in human_categories:
            human_categories.append(t)
    # 分享文案中提取的 #tag → 人类分类，不进 tags
    for t in hint_tags:
        t = str(t)
        if t and t not in human_categories:
            human_categories.append(t)
    tags_yaml = "\n".join(f"  - {t}" for t in all_tags)
    if human_categories:
        categories_yaml = "categories_normalized:\n" + "\n".join(
            f'  - "{c.replace(chr(34), chr(39))}"' for c in human_categories
        )
    else:
        categories_yaml = ""

    model_name = info.get("model", "sensevoice-sm")
    owner = ctx.config.get("knowledge_base", {}).get("owner", "用户")
    content = f"""---
title: "{title.replace('"', "'")}"
source: "{source_url}"
source_id: "{aweme_id}"
source_path: "{str(media_path)}"
created: "{created_iso}"
owner: {owner}
verify_by_date: "{verify_iso}"
current_status: active_context
status: draft
duration: {float(info.get("duration") or 0):.1f}
transcribe_model: "{model_name}"
transcribe_elapsed: {float(info.get("elapsed", 0)):.1f}
transcript_quality: "{info.get("transcript_quality", "unknown")}"
llm_processed: {json.dumps(bool(enriched))}
segment_count: {int(info.get("segment_count", 0))}
likes: {stats.get("digg_count", 0)}
comments: {stats.get("comment_count", 0)}
shares: {stats.get("share_count", 0)}
collects: {stats.get("collect_count", 0)}
tags:
{tags_yaml}
{categories_yaml}
---

# {title}

## 元数据

- 来源：{source_url or "待补充"}
- 抖音 ID：{aweme_id or "待补充"}
- 媒体文件：`{media_path}`
- 时长：{float(info.get("duration", 0)):.1f}s
- 点赞：{stats.get("digg_count", "-")}　评论：{stats.get("comment_count", "-")}　分享：{stats.get("share_count", "-")}　收藏：{stats.get("collect_count", "-")}
- 转写时间：{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
- 转写模型：{model_name}

{sections["transcript_section"]}

{sections["analysis_section"]}

{sections["judgment_section"]}

{sections["action_section"]}
"""
    out_path.write_text(content, encoding="utf-8")
    return out_path


def process_downloaded_media(ctx: RunContext, skip_transcribe: bool) -> dict[str, int]:
    all_media_files = find_media_files(ctx)
    media_files: list[Path] = []
    deferred_failed = 0
    for media_path in all_media_files:
        existing_status = db_get_status(ctx, media_path)
        if existing_status in {"failed", "failed_retryable"}:
            deferred_failed += 1
            logging.info(
                "跳过历史失败媒体 %s；普通运行不自动重试，需使用失败重试",
                media_path,
            )
            continue
        media_files.append(media_path)
    max_new = int(ctx.config["runtime"].get("max_items_per_run", 0))  # 0 = unlimited
    processed = 0
    downloaded = 0
    failed = 0
    skipped = 0
    duplicates = 0
    cleaned = 0
    logging.info("找到媒体文件: %s，可处理: %s，历史失败保留: %s", len(all_media_files), len(media_files), deferred_failed)
    emit(ctx, "media_scan_finished", count=len(media_files), total_found=len(all_media_files), deferred_failed=deferred_failed)

    pause_flag = ctx.state_db.parent / "pause.flag"

    for media_path in media_files:
        # 暂停检查点
        while pause_flag.exists():
            if not getattr(process_downloaded_media, "_pause_logged", False):
                logging.info("检测到暂停信号，等待恢复…")
                emit(ctx, "run_paused", reason="用户暂停")
                process_downloaded_media._pause_logged = True
            time.sleep(1)
        if getattr(process_downloaded_media, "_pause_logged", False):
            logging.info("暂停已恢复，继续处理")
            emit(ctx, "run_resumed")
            process_downloaded_media._pause_logged = False

        if max_new > 0 and processed >= max_new:
            logging.info("已达到单次处理上限: %s", max_new)
            break
        existing_status = db_get_status(ctx, media_path)
        # Only fully-exported files are permanently skipped.  Files that were
        # "skipped" in a prior --skip_transcribe run must be re-runnable when
        # the flag is removed — otherwise the "test download first, then
        # transcribe" workflow silently leaves forever-skipped rows in the DB.
        if existing_status == "no_speech":
            skipped += 1
            continue
        if existing_status in {"kb_exported", "duplicate_skipped"}:
            cleanup_enabled = (
                existing_status == "kb_exported" and ctx.config["runtime"].get("cleanup_after_export", False)
            ) or (
                existing_status == "duplicate_skipped" and ctx.config["runtime"].get("cleanup_duplicate_downloads", False)
            )
            if cleanup_enabled and cleanup_downloaded_media(ctx, media_path, existing_status):
                cleaned += 1
            skipped += 1
            continue

        aweme_id = extract_aweme_id(media_path)
        title = title_from_path(media_path)
        source_url = f"https://www.douyin.com/video/{aweme_id}" if aweme_id else ""

        # ★ aweme_id 维度去重：同视频即便重下载换了路径也不重复入库
        if aweme_id and db_is_aweme_exported(ctx, aweme_id):
            logging.info("跳过重复 aweme_id %s，文件: %s", aweme_id, media_path)
            emit(
                ctx,
                "duplicate_skipped",
                aweme_id=aweme_id,
                media_path=str(media_path),
                reason="该抖音视频此前已经成功入库，本次不重复处理",
                message=f"重复视频，已入库过：{aweme_id}，本次跳过",
            )
            db_upsert(
                ctx,
                media_path,
                "duplicate_skipped",
                aweme_id=aweme_id,
                source_url=source_url,
                title=title,
                error_message=f"duplicate: aweme_id {aweme_id} already exported under another media_path",
            )
            if ctx.config["runtime"].get("cleanup_duplicate_downloads", False):
                if cleanup_downloaded_media(ctx, media_path, "duplicate_download"):
                    cleaned += 1
            duplicates += 1
            continue

        logging.info("开始处理媒体: %s", media_path)
        emit(ctx, "media_processing_started", media_path=str(media_path), aweme_id=aweme_id)
        db_upsert(
            ctx,
            media_path,
            "downloaded",
            aweme_id=aweme_id,
            source_url=source_url,
            title=title,
        )

        if skip_transcribe:
            db_upsert(
                ctx,
                media_path,
                "downloaded",
                aweme_id=aweme_id,
                source_url=source_url,
                title=title,
                error_message="",
            )
            downloaded += 1
            continue

        transcribe_options = ctx.config.get("transcribe", {})
        duration_seconds = _media_duration_seconds(media_path)
        duration_text = _format_seconds(duration_seconds)
        max_duration = float(transcribe_options.get("max_duration_seconds", 1800) or 0)
        if max_duration and duration_seconds and duration_seconds > max_duration:
            message = (
                f"视频 {aweme_id or '未知'} 时长 {duration_text}，超过配置上限 "
                f"{_format_seconds(max_duration)}，本次跳过"
            )
            logging.info(message)
            emit(
                ctx,
                "media_skipped_long",
                aweme_id=aweme_id,
                media_path=str(media_path),
                duration_seconds=duration_seconds,
                duration_text=duration_text,
                message=message,
            )
            db_upsert(
                ctx,
                media_path,
                "transcribe_pending",
                aweme_id=aweme_id,
                source_url=source_url,
                title=title,
                error_message=message,
            )
            skipped += 1
            continue

        try:
            db_upsert(ctx, media_path, "transcribe_pending", aweme_id=aweme_id)

            emit(
                ctx,
                "media_transcribe_started",
                aweme_id=aweme_id,
                media_path=str(media_path),
                duration_seconds=duration_seconds,
                duration_text=duration_text,
                message=f"视频 {aweme_id or '未知'} 时长 {duration_text}，开始语音转文字",
            )
            transcript, info = transcribe_media(ctx, media_path)

            if not transcript.strip():
                empty_reason = (
                    info.get("empty_reason")
                    or info.get("error_explanation")
                    or info.get("error")
                    or "转写结果为空"
                )
                if info.get("empty_reason"):
                    db_upsert(
                        ctx,
                        media_path,
                        "no_speech",
                        aweme_id=aweme_id,
                        source_url=source_url,
                        title=title,
                        error_message=empty_reason,
                    )
                    emit(
                        ctx,
                        "media_no_speech",
                        media_path=str(media_path),
                        aweme_id=aweme_id,
                        provider=info.get("provider"),
                        duration_text=info.get("duration_text"),
                        message=f"视频 {aweme_id or '未知'} 未检测到人声（可能只有 BGM），本次跳过",
                    )
                    skipped += 1
                    continue
                error_msg = info.get("error", "转写结果为空")
                error_explanation = info.get("error_explanation") or explain_transcribe_error(
                    error_msg,
                    provider=str(info.get("provider", "")),
                )
                db_upsert(
                    ctx,
                    media_path,
                    "failed_retryable",
                    aweme_id=aweme_id,
                    error_message=f"转写失败: {error_explanation}",
                )
                emit(
                    ctx,
                    "media_transcribe_failed",
                    media_path=str(media_path),
                    aweme_id=aweme_id,
                    error=error_msg,
                    message=error_explanation,
                    provider=info.get("provider"),
                    duration_text=info.get("duration_text"),
                )
                failed += 1
                continue

            db_upsert(ctx, media_path, "transcribe_done", aweme_id=aweme_id)

            db_upsert(ctx, media_path, "llm_pending", aweme_id=aweme_id)

            from scripts.kb_processor import process_transcript
            video_meta = {
                "title": title,
                "source": source_url,
                "duration_text": duration_text,
            }
            enriched = process_transcript(transcript, video_meta, ctx.config)
            if enriched:
                info["llm_processed"] = True
                info["llm_tags"] = enriched.get("tags", [])
                logging.info("LLM 加工完成：%s 个观点，%s 个判断，%s 个行动项",
                             len(enriched.get("structured_analysis", [])),
                             len(enriched.get("key_judgments", [])),
                             len(enriched.get("action_items", [])))
            else:
                info["llm_processed"] = False

            obsidian_path = write_obsidian_note(ctx, media_path, transcript, info, enriched=enriched)
            db_upsert(
                ctx,
                media_path,
                "kb_exported",
                aweme_id=aweme_id,
                source_url=source_url,
                title=title,
                obsidian_path=obsidian_path,
            )
            emit(
                ctx,
                "media_kb_exported",
                media_path=str(media_path),
                note_path=str(obsidian_path),
                aweme_id=aweme_id,
                duration_text=info.get("duration_text"),
                elapsed_text=info.get("elapsed_text"),
                transcript_quality=info.get("transcript_quality"),
                message=(
                    f"视频 {aweme_id or '未知'} 已入库；"
                    f"时长 {info.get('duration_text', '未知')}，"
                    f"转写耗时 {info.get('elapsed_text', '未知')}，"
                    f"质量 {info.get('transcript_quality', '未知')}"
                ),
            )
            if ctx.config["runtime"].get("cleanup_after_export", False):
                if cleanup_downloaded_media(ctx, media_path, "kb_exported"):
                    cleaned += 1
            processed += 1
        except Exception as exc:  # noqa: BLE001 - log and keep batch running.
            logging.exception("媒体处理失败: %s", media_path)
            failed += 1
            db_upsert(
                ctx,
                media_path,
                "failed_retryable",
                aweme_id=aweme_id,
                source_url=source_url,
                title=title,
                error_message=str(exc),
            )
            emit(
                ctx,
                "media_processing_failed",
                media_path=str(media_path),
                aweme_id=aweme_id,
                error=str(exc),
            )

    stats = {
        "found": len(media_files),
        "exported": processed,
        "downloaded": downloaded,
        "failed": failed,
        "skipped": skipped,
        "duplicates": duplicates,
        "cleaned": cleaned,
        "deferred_failed": deferred_failed,
    }
    logging.info("媒体导出汇总: %s", stats)
    if skip_transcribe:
        summary_message = (
            f"仅下载完成：已就绪 {downloaded} 条，未转写；"
            f"失败 {failed} 条，重复跳过 {duplicates} 条，其他跳过 {skipped} 条"
        )
    elif processed:
        summary_message = (
            f"本次新增入库 {processed} 条，失败 {failed} 条，"
            f"重复跳过 {duplicates} 条，其他跳过 {skipped} 条，清理 {cleaned} 项"
        )
    elif failed:
        summary_message = (
            f"本次没有新增入库：处理失败 {failed} 条，"
            f"重复跳过 {duplicates} 条，其他跳过 {skipped} 条，清理 {cleaned} 项"
        )
    elif duplicates:
        summary_message = f"本次没有新增入库：发现的 {duplicates} 条均已入库，本次已跳过，清理 {cleaned} 项"
    else:
        summary_message = f"本次没有找到需要新增入库的视频，清理 {cleaned} 项"
    if deferred_failed:
        summary_message += f"；另有历史失败 {deferred_failed} 条已保留，需点“失败重试”才会重试"
    emit(ctx, "media_export_summary", message=summary_message, **stats)
    return stats


def normalize_mode(mode: str | None, default: str) -> str:
    raw = (mode or default or "like").strip()
    if raw == "profile":
        return "like"
    if raw == "video":
        return "post"
    return raw


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Douyin likes/favorites to Obsidian Inbox")
    parser.add_argument("--config", required=True, help="Path to kb_ingest.json")
    parser.add_argument("--url", action="append", dest="urls", help="Douyin URL to process; repeat for batches")
    parser.add_argument(
        "--mode",
        choices=["video", "profile", "post", "like", "mix", "music", "collect", "collectmix"],
        help="Download mode. profile maps to like for compatibility.",
    )
    parser.add_argument("--login", action="store_true", help="Refresh Douyin cookies first")
    parser.add_argument("--skip-download", action="store_true", help="Only process existing downloads")
    parser.add_argument("--skip-transcribe", action="store_true", help="Do not transcribe/export media")
    parser.add_argument("--only-init", action="store_true", help="Only create downloader config and DB")
    parser.add_argument("--resolve-profile-url", help="Resolve /user/{sec_uid} from a self URL containing modal_id")
    parser.add_argument("--retry-failed", action="store_true", help="Reset all failed jobs in DB to pending, then reprocess them")
    parser.add_argument("--auto", action="store_true", help="全自动模式：检测Cookie→过期则提示登录→自动提取主页→采集→入库")
    parser.add_argument("--non-interactive", action="store_true", help="无人值守模式：Cookie失效时不弹浏览器扫码，记录并通知后跳过（配合定时任务）")
    parser.add_argument("--use-edge-reuse", action="store_true", help="复用 Edge 已登录的 User Data (启动临时 msedge, 不打扰用户 Edge 主窗口). 解决 cookies.local.json 缺失/过期")
    return parser.parse_args()


def _cookie_flag_path(ctx: RunContext) -> Path:
    return Path(ctx.config["runtime"]["state_db"]).parent / "cookie_expired.flag"


def _clear_cookie_expired_flag(ctx: RunContext) -> None:
    try:
        flag = _cookie_flag_path(ctx)
        if flag.exists():
            flag.unlink()
    except Exception:
        pass


def _handle_cookie_expired_noninteractive(ctx: RunContext) -> None:
    """无人值守时 Cookie 失效：记录标记 + 弹 Windows 通知，不做交互式扫码。

    用户看到通知后，用 GUI 或 `--auto`（交互模式）扫码登录一次即可恢复；
    登录成功会自动清除标记。
    """
    try:
        _cookie_flag_path(ctx).write_text(
            datetime.now().isoformat(timespec="seconds"), encoding="utf-8"
        )
    except Exception:
        pass
    logging.error("COOKIE_EXPIRED 登录态已失效，无人值守模式跳过扫码。请手动扫码登录（GUI 或 --auto）。")
    # Windows 气泡通知（尽力而为，失败不影响主流程）
    try:
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$n=New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon=[System.Drawing.SystemIcons]::Warning;"
            "$n.BalloonTipTitle='抖音采集提醒';"
            "$n.BalloonTipText='抖音登录态已失效，采集已暂停。请打开采集程序扫码登录一次。';"
            "$n.Visible=$true;$n.ShowBalloonTip(15000)"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, timeout=15,
        )
    except Exception:
        pass


def _notify_cloud_transcribe_down(last_error: str) -> None:
    """所有云端转写都不可用、降级到本地时：弹窗通知用户（本地更慢，需关注密钥/网络）。"""
    logging.error("CLOUD_TRANSCRIBE_DOWN 云端转写均不可用，降级本地 SenseVoice（较慢）。最后错误: %s", last_error[:120])
    try:
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$n=New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon=[System.Drawing.SystemIcons]::Warning;"
            "$n.BalloonTipTitle='抖音采集提醒';"
            "$n.BalloonTipText='云端转写(讯飞/腾讯)均不可用，已切换本地转写（速度较慢）。请检查转写密钥或网络。';"
            "$n.Visible=$true;$n.ShowBalloonTip(15000)"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, timeout=15,
        )
    except Exception:
        pass


def _handle_risk_control(ctx: RunContext) -> None:
    """连续下载失败时疑似触发风控：记录标记 + 通知 + 停止本次采集，避免加重封禁。

    与 Cookie 失效不同：风控是"行为频率"问题，继续硬刷只会更糟，所以直接停。
    用户应降低采集频率、间隔一段时间，或检查账号状态。
    """
    try:
        flag = Path(ctx.config["runtime"]["state_db"]).parent / "risk_control.flag"
        flag.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    except Exception:
        pass
    logging.error("RISK_CONTROL_SUSPECTED 连续 3 次下载失败，疑似触发风控，停止本次采集。建议降低频率或稍后再试。")
    try:
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$n=New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon=[System.Drawing.SystemIcons]::Warning;"
            "$n.BalloonTipTitle='抖音采集提醒';"
            "$n.BalloonTipText='疑似触发抖音风控，本次采集已停止。建议降低频率或稍后再试。';"
            "$n.Visible=$true;$n.ShowBalloonTip(15000)"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, timeout=15,
        )
    except Exception:
        pass


def auto_preflight(ctx: RunContext, downloader_config: Path, non_interactive: bool = False) -> bool:
    """全自动模式前置步骤：检测 Cookie → 登录 → 提取主页 sec_uid。

    返回 False 表示前置步骤失败（如用户取消登录），应终止运行。
    non_interactive=True 时（无人值守定时任务）：Cookie 失效不弹浏览器扫码，
    而是记录标记 + 通知用户后跳过本次，避免任务卡死。
    """
    downloader_cfg = ctx.config["downloader"]
    repo_value = downloader_cfg.get("repo_dir", "")
    repo_dir = Path(repo_value) if repo_value else None
    cookie_file = downloader_cfg.get("cookie_file", "")
    cookie_path = _expand_path(cookie_file) if cookie_file else None
    cookies = load_existing_cookies(downloader_config, repo_dir, cookie_path)

    if not DouyinDownloader.check_cookies_valid(cookies):
        if non_interactive:
            _handle_cookie_expired_noninteractive(ctx)
            return False
        print("\n[!] Cookie 已过期或不存在，需要重新登录抖音")
        save_to = str(cookie_path) if cookie_path else str(
            Path(os.environ.get("APPDATA", ".")) / "douyin_kb_ingest" / "cookies.local.json"
        )
        new_cookies = DouyinDownloader.login_interactive(save_to)
        if not new_cookies:
            print("[X] 登录未完成，退出")
            return False
        cookies = new_cookies
        if cookie_path:
            _write_cookie_json(cookie_path, cookies)
        print("[OK] 登录成功，继续采集...\n")
    else:
        _clear_cookie_expired_flag(ctx)
        print("[OK] Cookie 有效，跳过登录\n")

    target_url = downloader_cfg.get("target_url", "")
    if "/user/self" in target_url or not target_url or "REPLACE" in target_url:
        print("[..] 正在自动获取你的抖音主页链接...")
        use_edge_reuse = bool(ctx.config.get("runtime", {}).get("reuse_edge_user_data", False))
        dl = DouyinDownloader(
            cookies=cookies,
            download_dir=str(Path(downloader_cfg["download_dir"])),
            headless=True,
            reuse_edge_user_data=use_edge_reuse,
        )
        try:
            dl.launch()
            sec_uid = dl.resolve_self_secuid()
            dl.close()
        except Exception:
            sec_uid = ""
            try:
                dl.close()
            except Exception:
                pass

        if sec_uid and sec_uid.startswith("MS4wLjAB"):
            profile_url = f"https://www.douyin.com/user/{sec_uid}"
            ctx.config["downloader"]["target_url"] = profile_url
            ctx.config["downloader"]["mode"] = "like"
            ctx.config_path.write_text(
                json.dumps(ctx.config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"[OK] 主页链接已自动配置: .../user/{sec_uid[:16]}...")
        else:
            print("[!] 无法自动获取主页链接，将使用当前配置的 URL")

    return True


def main() -> int:
    args = parse_args()
    ctx = setup_context(Path(args.config))
    urls_override = [u.strip() for u in (args.urls or []) if u and u.strip()]
    mode_override = normalize_mode(args.mode, ctx.config["downloader"].get("mode", "like")) if args.mode else None
    # 2026-07-30: Edge 复用开关, 写到 ctx.config["runtime"] 让 run_downloader_inline 读到
    ctx.config.setdefault("runtime", {})["reuse_edge_user_data"] = bool(args.use_edge_reuse)
    if args.use_edge_reuse:
        logging.info("Edge 复用: 启动临时 msedge 复用用户 Edge 已登录态 (不打扰 Edge 主窗口)")
    logging.info("抖音知识库入库启动: %s", ctx.run_id)
    emit(ctx, "run_started", config=str(ctx.config_path), total_urls=len(urls_override) or 1,
         use_edge_reuse=bool(args.use_edge_reuse))

    try:
        init_db(ctx)
        use_inline = ctx.config["downloader"].get("downloader_mode") == "inline"
        downloader_config = (
            write_downloader_config(ctx, urls_override=urls_override or None, mode_override=mode_override)
            if not use_inline
            else Path(ctx.config["downloader"]["config_path"])
        )

        if args.only_init:
            logging.info("仅初始化完成")
            emit(ctx, "run_finished", summary="仅初始化")
            return 0

        if args.auto and not auto_preflight(ctx, downloader_config, non_interactive=args.non_interactive):
            return 1

        if args.resolve_profile_url:
            if args.login:
                refresh_cookie(ctx, downloader_config)
            profile_url = resolve_and_save_profile_url(ctx, downloader_config, args.resolve_profile_url)
            print(f"已解析主页链接：{profile_url}")
            emit(ctx, "run_finished", summary="主页链接解析完成")
            return 0

        validate_target(ctx, urls_override=urls_override or None)

        if args.login:
            refresh_cookie(ctx, downloader_config)

        # 清理已成功视频的重复失败记录，再处理真实失败/中断任务
        prune_false_failures(ctx)

        # 重试失败记录：重置 DB 状态后正常跑
        if args.retry_failed:
            _, retry_urls = reset_failed_jobs(ctx)
            if retry_urls:
                logging.info("将重新下载 %d 条下载失败的视频", len(retry_urls))
                urls_override = list(urls_override) + retry_urls
        else:
            mark_stale_processing_jobs(ctx)

        dl_downloaded = dl_failed = 0
        if not args.skip_download:
            if ctx.config["downloader"].get("downloader_mode") == "inline":
                dl_downloaded, dl_failed = run_downloader_inline(
                    ctx,
                    downloader_config,
                    urls_override=urls_override or None,
                    mode_override=mode_override,
                )
            else:
                run_downloader(ctx, downloader_config)

        stats = process_downloaded_media(ctx, skip_transcribe=args.skip_transcribe)
        # 弹窗统计：把内嵌下载器的下载失败并入 failed，避免 GUI 用 stats 覆盖时吞掉下载失败数
        if dl_failed:
            stats = {**stats, "failed": stats["failed"] + dl_failed, "dl_failed": dl_failed}
        if stats["failed"] > 0 and stats["exported"] == 0 and stats.get("downloaded", 0) == 0:
            emit(ctx, "run_failed", error="所有媒体处理都失败了", stats=stats)
            return 2
        if dl_failed > 0 and stats["exported"] == 0 and stats.get("downloaded", 0) == 0:
            error_msg = f"内嵌下载器全部下载失败（{dl_downloaded + dl_failed} 个中失败 {dl_failed} 个）"
            logging.error(error_msg)
            emit(ctx, "run_failed", error=error_msg, stats={**stats, "dl_failed": dl_failed})
            return 2
        emit(ctx, "run_finished", summary="完成", stats=stats)
        logging.info("抖音知识库入库完成")
        return 0
    except Exception as exc:  # noqa: BLE001 - top-level failure boundary.
        logging.exception("运行失败")
        emit(ctx, "run_failed", error=str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
