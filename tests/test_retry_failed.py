"""单元测试: 失败重试机制（转写/入库失败重置 + 下载失败收集重试 URL）。

验证审查结论：下载失败必须落库并能在 --retry-failed 时被重新下载。
"""
import sqlite3
import tempfile
from pathlib import Path

import pytest

from scripts.douyin_kb_worker import init_db, reset_failed_jobs, db_upsert


@pytest.fixture
def ctx():
    """构造一个指向临时 DB 的 RunContext 裸对象。"""
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "jobs.sqlite"
    init_db.__wrapped__ if hasattr(init_db, "__wrapped__") else None
    with sqlite3.connect(str(db)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                aweme_id TEXT, media_path TEXT NOT NULL UNIQUE, source_url TEXT,
                title TEXT, status TEXT NOT NULL, transcript_path TEXT,
                obsidian_path TEXT, error_message TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )
            """
        )
    class _Ctx:
        pass
    c = _Ctx()
    c.state_db = db
    return c


def _emit(ctx, etype, **kw):
    pass


def test_reset_transcribe_failure(monkeypatch, ctx):
    monkeypatch.setattr("scripts.douyin_kb_worker.emit", _emit)
    init_db(ctx)
    db_upsert(ctx, Path("dl") / "a.mp4", "failed_retryable", aweme_id="100", error_message="转写失败")
    reset, urls = reset_failed_jobs(ctx)
    assert reset == 1
    assert urls == []
    with sqlite3.connect(str(ctx.state_db)) as conn:
        status = conn.execute(
            "SELECT status, error_message FROM jobs WHERE media_path = ?",
            (str(Path("dl") / "a.mp4"),),
        ).fetchone()
    assert status[0] == "downloaded"
    assert status[1] == ""


def test_collect_download_failure_urls(monkeypatch, ctx):
    monkeypatch.setattr("scripts.douyin_kb_worker.emit", _emit)
    init_db(ctx)
    db_upsert(
        ctx, Path("downloads") / "_failed_download" / "200", "failed_download",
        aweme_id="200", source_url="https://www.douyin.com/video/200",
        error_message="下载失败",
    )
    reset, urls = reset_failed_jobs(ctx)
    assert reset == 0
    assert urls == ["https://www.douyin.com/video/200"]
    # 占位记录应被清理，避免残留
    with sqlite3.connect(str(ctx.state_db)) as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE status = 'failed_download'"
        ).fetchone()[0]
    assert n == 0


def test_mixed_both_kinds(monkeypatch, ctx):
    monkeypatch.setattr("scripts.douyin_kb_worker.emit", _emit)
    init_db(ctx)
    db_upsert(ctx, Path("dl") / "b.mp4", "failed_retryable", aweme_id="300", error_message="入库失败")
    db_upsert(
        ctx, Path("downloads") / "_failed_download" / "400", "failed_download",
        aweme_id="400", source_url="https://www.douyin.com/video/400",
    )
    reset, urls = reset_failed_jobs(ctx)
    assert reset == 1
    assert urls == ["https://www.douyin.com/video/400"]