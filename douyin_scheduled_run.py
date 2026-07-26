# -*- coding: utf-8 -*-
"""抖音采集定时调度器（无人值守）。

由 Windows 任务计划在用户登录时触发，每天自动跑一次完整采集链：
    Cookie 预检(非交互) → 采集(手动链接+喜欢列表) → 知识库扫描/晋升/打扫/备份 → 本系统版本备份

幂等：默认每个自然日最多跑一次（无论登录几次），--force 可忽略。

用法：
    python douyin_scheduled_run.py               # 跑一次（幂等）
    python douyin_scheduled_run.py --force       # 强制跑
    python douyin_scheduled_run.py --install     # 注册"登录触发"计划任务
    python douyin_scheduled_run.py --uninstall   # 删除计划任务
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent  # douyin_kb_ingest
WORKER = ROOT / "scripts" / "douyin_kb_worker.py"
CONFIG = ROOT / "config" / "kb_ingest.json"
LOG_PATH = ROOT / "logs" / "scheduled_run.log"
LAST_RUN = ROOT / "state" / ".last_full_run"
KB_SCHEDULER = Path(r"D:\福昶工作目录\知识库\90_元信息\kb_scheduled_run.py")


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _safe_decode(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("gbk", errors="replace")


def run(cmd: list) -> int:
    log("RUN " + " ".join(str(c) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], capture_output=True, cwd=str(ROOT))
    out = _safe_decode(r.stdout) if r.stdout else ""
    err = _safe_decode(r.stderr) if r.stderr else ""
    for ln in (out.strip().splitlines() or [])[-8:]:
        log("  " + ln)
    if err.strip():
        log("  STDERR " + err.strip()[:300])
    return r.returncode


def _already_ran_today() -> bool:
    if not LAST_RUN.exists():
        return False
    return LAST_RUN.read_text(encoding="utf-8").strip() == datetime.now().strftime("%Y-%m-%d")


def _mark_ran_today() -> None:
    LAST_RUN.parent.mkdir(parents=True, exist_ok=True)
    LAST_RUN.write_text(datetime.now().strftime("%Y-%m-%d"), encoding="utf-8")


def git_backup() -> None:
    """本系统的本地版本备份（无远程仓库）。"""
    log("=== GIT BACKUP START ===")
    subprocess.run(["git", "-C", str(ROOT), "add", "-A"], capture_output=True)
    st = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True)
    if not _safe_decode(st.stdout or b"").strip():
        log("NO_CHANGES — skip commit")
    else:
        msg = f"自动备份 {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        r = subprocess.run(["git", "-C", str(ROOT), "commit", "-m", msg], capture_output=True)
        log(f"COMMIT rc={r.returncode}")
    log("=== GIT BACKUP END ===")


def run_full(force: bool = False) -> None:
    if not force and _already_ran_today():
        log("ALREADY_RAN_TODAY — skip (idempotent; use --force to override)")
        return
    log("=== DOUYIN SCHEDULED FULL START ===")
    # 1. 采集（含 Cookie 非交互预检；手动链接 + 喜欢列表合并处理）
    run([sys.executable, WORKER, "--config", CONFIG, "--auto", "--non-interactive"])
    # 2. 联动知识库：扫描 → 晋升 → 打扫
    #    不用 --mode full：full 有"每日幂等"，当天跑过就跳过，会导致新落入的
    #    笔记得不到及时处理。scan/promote/govern 各自无幂等限制，可放心调用。
    if KB_SCHEDULER.exists():
        run([sys.executable, KB_SCHEDULER, "--mode", "scan"])
        run([sys.executable, KB_SCHEDULER, "--mode", "promote"])
        run([sys.executable, KB_SCHEDULER, "--mode", "govern"])
    else:
        log("KB_SCHEDULER_MISSING — 跳过知识库联动")
    # 3. 本系统版本备份
    git_backup()
    _mark_ran_today()
    log("=== DOUYIN SCHEDULED FULL END ===")


def install() -> None:
    name = "DouyinCollection_Daily"
    cmd = [
        "schtasks", "/Create", "/F",
        "/TN", name,
        "/SC", "ONLOGON",
        "/TR", f'"{sys.executable}" "{Path(__file__).resolve()}"',
        "/RL", "LIMITED",
    ]
    log("INSTALL " + " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode == 0:
        log(f"OK {name}")
        print("计划任务已注册：每次登录自动采集一次（每天最多一次，不定时开机也适用）。")
    else:
        log(f"FAIL: {_safe_decode(r.stderr)}")
        print(f"注册失败: {_safe_decode(r.stderr)}")


def uninstall() -> None:
    r = subprocess.run(
        ["schtasks", "/Delete", "/F", "/TN", "DouyinCollection_Daily"],
        capture_output=True,
    )
    if r.returncode == 0:
        print("已删除: DouyinCollection_Daily")
    else:
        print(f"删除失败/跳过: {_safe_decode(r.stderr)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="抖音采集定时调度器")
    ap.add_argument("--force", action="store_true", help="忽略每日幂等，强制运行")
    ap.add_argument("--install", action="store_true", help="注册登录触发的计划任务")
    ap.add_argument("--uninstall", action="store_true", help="删除计划任务")
    args = ap.parse_args()
    if args.install:
        install()
        return 0
    if args.uninstall:
        uninstall()
        return 0
    run_full(force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
