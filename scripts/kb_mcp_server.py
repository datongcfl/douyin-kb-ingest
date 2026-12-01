# -*- coding: utf-8 -*-
"""本地知识库 MCP Server：给小豆/agent 一个统一的知识库口子。

工具：
  kb_doctor          运行前体检
  kb_status          任务库统计
  kb_search          搜索 Obsidian 知识库
  kb_get             读取一篇笔记
  kb_save            保存小豆分析/任意 Markdown 到 Inbox
  kb_ingest_douyin   调现有抖音采集 agent 跑链接

默认 stdio；也可用 --transport sse --host 127.0.0.1 --port 8765。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

from scripts.preflight import DEFAULT_CONFIG, run_preflight  # noqa: E402

CONFIG = DEFAULT_CONFIG


def _cfg() -> dict[str, Any]:
    return json.loads(Path(CONFIG).read_text(encoding="utf-8"))


def _inbox() -> Path:
    raw = str((_cfg().get("knowledge_base") or {}).get("inbox_dir", "") or "").strip()
    path = Path(os.path.expandvars(os.path.expanduser(raw))) if raw else ROOT / "knowledge_base"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _safe_name(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', "_", title).strip(" ._")
    return (name or "note")[:80]


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    raw = text[3:end].strip()
    body = text[end + 4 :].lstrip("\n")
    try:
        meta = yaml.safe_load(raw) or {}
        return meta if isinstance(meta, dict) else {}, body
    except Exception:
        return {}, body


def _note_summary(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return {}
    meta, body = _split_frontmatter(text)
    return {
        "path": str(path),
        "title": str(meta.get("title") or path.stem),
        "source": str(meta.get("source", "")),
        "source_id": str(meta.get("source_id", "")),
        "tags": meta.get("tags") or [],
        "likes": meta.get("likes"),
        "comments": meta.get("comments"),
        "collects": meta.get("collects"),
        "excerpt": body.strip().replace("\n", " ")[:300],
    }


mcp = FastMCP("douyin-knowledge-base", instructions="本地抖音/Obsidian 知识库：搜索、读取、保存小豆分析、触发抖音采集。")


@mcp.tool()
def kb_doctor() -> dict[str, Any]:
    """运行前体检：配置、ffmpeg、Cookie、模型、密钥、目录。"""
    return run_preflight(CONFIG)


@mcp.tool()
def kb_status() -> dict[str, Any]:
    """返回 jobs.sqlite 的状态计数和最近任务。"""
    cfg = _cfg()
    db = Path(os.path.expandvars(str((cfg.get("runtime") or {}).get("state_db", ROOT / "state" / "jobs.sqlite"))))
    if not db.exists():
        return {"ok": False, "error": "jobs.sqlite 不存在", "db": str(db)}
    import sqlite3

    with sqlite3.connect(str(db)) as conn:
        counts = {row[0]: row[1] for row in conn.execute("select status, count(*) from jobs group by status")}
        recent = [
            {"aweme_id": r[0], "status": r[1], "title": r[2], "error": r[3], "updated_at": r[4]}
            for r in conn.execute(
                "select aweme_id,status,title,error_message,updated_at from jobs order by updated_at desc limit 10"
            )
        ]
    return {"ok": True, "db": str(db), "counts": counts, "recent": recent}


@mcp.tool()
def kb_search(query: str, limit: int = 10) -> dict[str, Any]:
    """在 Obsidian Inbox 中按标题/正文/标签搜索笔记。"""
    q = (query or "").strip().lower()
    rows = []
    for path in _inbox().rglob("*.md"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        meta, body = _split_frontmatter(text)
        haystack = (str(meta.get("title", "")) + "\n" + str(meta.get("tags", "")) + "\n" + body).lower()
        if q and q not in haystack:
            continue
        item = _note_summary(path)
        if item:
            rows.append(item)
    rows.sort(key=lambda x: x["title"])
    return {"ok": True, "query": query, "count": len(rows), "results": rows[: max(1, min(int(limit), 50))]}


@mcp.tool()
def kb_get(path: str) -> dict[str, Any]:
    """读取一篇知识库笔记；path 必须在 Inbox 内。"""
    inbox = _inbox()
    target = Path(path)
    if not target.is_absolute():
        target = inbox / target
    try:
        target = target.resolve()
        target.relative_to(inbox)
    except Exception:
        return {"ok": False, "error": "路径不在知识库 Inbox 内"}
    if not target.exists() or not target.is_file():
        return {"ok": False, "error": "笔记不存在", "path": str(target)}
    text = target.read_text(encoding="utf-8", errors="replace")
    meta, body = _split_frontmatter(text)
    return {"ok": True, "path": str(target), "frontmatter": meta, "body": body}


@mcp.tool()
def kb_save(
    title: str,
    content: str,
    tags: list[str] | None = None,
    source_url: str = "",
    source_id: str = "",
    metrics: dict[str, Any] | None = None,
    kind: str = "xiaodou",
) -> dict[str, Any]:
    """保存小豆分析/任意 Markdown 到知识库；按 source_id 去重。"""
    inbox = _inbox()
    if source_id:
        for p in inbox.rglob("*.md"):
            meta, _ = _split_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
            if str(meta.get("source_id", "")) == str(source_id):
                return {"ok": True, "path": str(p), "deduplicated": True}
    now = datetime.now()
    meta: dict[str, Any] = {
        "title": title,
        "source": source_url or kind,
        "source_id": source_id,
        "created": now.isoformat(timespec="seconds"),
        "tags": tags or [],
        "note_kind": kind,
    }
    if metrics:
        meta["metrics"] = metrics
    filename = f"{now.strftime('%Y-%m-%d')}_{_safe_name(title)}_{now.strftime('%H%M%S')}.md"
    path = inbox / filename
    front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    path.write_text(f"---\n{front}\n---\n\n{content.strip()}\n", encoding="utf-8")
    return {"ok": True, "path": str(path), "deduplicated": False}


@mcp.tool()
def kb_ingest_douyin(urls: list[str], timeout_seconds: int = 1800) -> dict[str, Any]:
    """调用现有抖音采集 agent 跑一次入库；返回最终 JSON（长任务）。"""
    if not urls:
        return {"ok": False, "error": "urls 不能为空"}
    cmd = [sys.executable, str(ROOT / "scripts" / "douyin_agent.py"), "run", "--config", str(CONFIG), "--timeout", str(timeout_seconds)]
    for url in urls:
        cmd.extend(["--url", url])
    env = os.environ.copy()
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout_seconds + 30,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "timeout_seconds": timeout_seconds}
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {"ok": False, "exit_code": proc.returncode, "stderr_tail": (proc.stderr or "")[-1000:]}


def main() -> int:
    global CONFIG
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--transport", choices=["stdio", "sse", "streamable-http"], default="stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    CONFIG = Path(a.config)
    mcp.settings.host = a.host
    mcp.settings.port = a.port
    mcp.run(transport=a.transport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
