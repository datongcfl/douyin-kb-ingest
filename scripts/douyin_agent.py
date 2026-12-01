# -*- coding: utf-8 -*-
"""面向 agent 的稳定 JSON CLI（doctor / status / run）。

设计目标：agent 只需要读 JSON，不需要理解 GUI 或内部配置对象。
所有输出都是 JSON；不输出 Cookie/密钥值。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.preflight import DEFAULT_CONFIG, run_preflight  # noqa: E402

WORKER = ROOT / "scripts" / "douyin_kb_worker.py"


def _load_cfg(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _db_path(cfg: dict[str, Any]) -> Path:
    raw = str((cfg.get("runtime") or {}).get("state_db", "") or "").strip()
    return Path(os.path.expandvars(raw)).resolve() if raw else ROOT / "state" / "jobs.sqlite"


def _events_path(cfg: dict[str, Any]) -> Path:
    log_dir = Path(os.path.expandvars(str((cfg.get("runtime") or {}).get("log_dir", ROOT / "logs")))).resolve()
    return log_dir / f"{datetime.now().strftime('%Y-%m-%d')}-events.jsonl"


def _recent_run(events_path: Path) -> tuple[str, list[dict[str, Any]]]:
    if not events_path.exists():
        return "", []
    events: list[dict[str, Any]] = []
    for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except Exception:
            continue
    if not events:
        return "", []
    run_id = events[-1].get("run_id", "")
    selected = [e for e in events if e.get("run_id") == run_id]
    return run_id, selected[-80:]


def cmd_doctor(args: argparse.Namespace) -> int:
    result = run_preflight(args.config)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _load_cfg(Path(args.config))
    db = _db_path(cfg)
    payload: dict[str, Any] = {"ok": True, "config": args.config, "db": str(db), "counts": {}, "recent": []}
    if not db.exists():
        payload.update(ok=False, error="jobs.sqlite 不存在")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1
    try:
        with sqlite3.connect(str(db)) as conn:
            for status, count in conn.execute("select status, count(*) from jobs group by status order by count(*) desc"):
                payload["counts"][status] = count
            for row in conn.execute(
                "select aweme_id, status, title, error_message, updated_at from jobs order by updated_at desc limit 10"
            ):
                payload["recent"].append(
                    {"aweme_id": row[0], "status": row[1], "title": row[2], "error": row[3], "updated_at": row[4]}
                )
    except Exception as exc:
        payload.update(ok=False, error=str(exc))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


def cmd_run(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config)
    pre = run_preflight(cfg_path)
    if not pre.get("ok") and not args.force:
        print(json.dumps({"ok": False, "stage": "preflight", "error": "preflight_failed", "doctor": pre}, ensure_ascii=False, indent=2))
        return 1
    cfg = _load_cfg(cfg_path)
    events = _events_path(cfg)
    before = events.stat().st_size if events.exists() else 0
    worker_args = [sys.executable, str(WORKER), "--config", str(cfg_path), "--non-interactive"]
    for url in args.url:
        worker_args.extend(["--url", url])
    if args.skip_download:
        worker_args.append("--skip-download")
    if args.skip_transcribe:
        worker_args.append("--skip-transcribe")
    if args.retry_failed:
        worker_args.append("--retry-failed")
    env = os.environ.copy()
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    started = time.time()
    try:
        proc = subprocess.run(
            worker_args,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=args.timeout,
        )
        exit_code = proc.returncode
        stderr_tail = (proc.stderr or "")[-1200:]
    except subprocess.TimeoutExpired:
        print(json.dumps({"ok": False, "stage": "run", "error": "timeout", "timeout_seconds": args.timeout}, ensure_ascii=False, indent=2))
        return 124
    run_id, recent = _recent_run(events)
    # 只取本次运行新增的事件；worker 会在 events.jsonl 追加。
    if before and events.exists():
        new_text = events.read_text(encoding="utf-8", errors="replace")[before:]
        new_events: list[dict[str, Any]] = []
        for line in new_text.splitlines():
            try:
                new_events.append(json.loads(line))
            except Exception:
                continue
        recent = new_events[-80:] if new_events else recent
        run_id = (new_events[-1].get("run_id", "") if new_events else run_id)
    final = next((e for e in reversed(recent) if e.get("event") in {"run_finished", "run_failed"}), None)
    payload = {
        "ok": exit_code == 0 and (final is not None),
        "command": "run",
        "run_id": run_id,
        "exit_code": exit_code,
        "elapsed_seconds": round(time.time() - started, 1),
        "final_event": final,
        "events": recent,
        "events_path": str(events),
        "stderr_tail": stderr_tail if exit_code != 0 else "",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else (exit_code or 1)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="抖音采集 agent JSON CLI")
    sub = ap.add_subparsers(dest="command", required=True)

    d = sub.add_parser("doctor", help="离线体检，输出 JSON")
    d.add_argument("--config", default=str(DEFAULT_CONFIG))
    d.set_defaults(func=cmd_doctor)

    s = sub.add_parser("status", help="查看任务状态")
    s.add_argument("--config", default=str(DEFAULT_CONFIG))
    s.set_defaults(func=cmd_status)

    r = sub.add_parser("run", help="运行一次入库，输出最终 JSON")
    r.add_argument("--config", default=str(DEFAULT_CONFIG))
    r.add_argument("--url", action="append", required=True, help="可重复")
    r.add_argument("--skip-download", action="store_true")
    r.add_argument("--skip-transcribe", action="store_true")
    r.add_argument("--retry-failed", action="store_true")
    r.add_argument("--timeout", type=int, default=1800)
    r.add_argument("--force", action="store_true", help="忽略 preflight 错误继续")
    r.set_defaults(func=cmd_run)
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
