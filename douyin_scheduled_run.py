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
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent  # douyin_kb_ingest
WORKER = ROOT / "scripts" / "douyin_kb_worker.py"
CONFIG = ROOT / "config" / "kb_ingest.json"
LOG_PATH = ROOT / "logs" / "scheduled_run.log"
LAST_RUN = ROOT / "state" / ".last_full_run"
DIGEST_DIR = ROOT / "daily_digest"
# 外部知识库路径（本机部署时可设环境变量 KB_SCHEDULER / KB_VAULT 覆盖）
KB_SCHEDULER = Path(os.environ.get("KB_SCHEDULER", "")) if os.environ.get("KB_SCHEDULER") else None
KB_VAULT = Path(os.environ.get("KB_VAULT", "")) if os.environ.get("KB_VAULT") else None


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


# ---------------------------------------------------------------------------
# 每日成绩单
# ---------------------------------------------------------------------------


def _load_today_events() -> list[dict[str, Any]]:
    """读取今天的 events.jsonl，返回事件列表。"""
    today = datetime.now().strftime("%Y-%m-%d")
    events_file = ROOT / "logs" / f"{today}-events.jsonl"
    if not events_file.exists():
        return []
    events = []
    for line in events_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def _parse_provider_status() -> dict[str, dict[str, Any]]:
    """从 run.log 解析各转写服务的成功/失败次数。"""
    today = datetime.now().strftime("%Y-%m-%d")
    run_log = ROOT / "logs" / f"{today}-run.log"
    status: dict[str, dict[str, Any]] = {
        "xfyun": {"ok": 0, "fail": 0, "last_error": ""},
        "tencent": {"ok": 0, "fail": 0, "last_error": ""},
        "local": {"ok": 0, "fail": 0, "last_error": ""},
    }
    if not run_log.exists():
        return status
    text = run_log.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if "provider [xfyun] 转写成功" in line:
            status["xfyun"]["ok"] += 1
        elif "provider [xfyun] 不可用" in line:
            status["xfyun"]["fail"] += 1
            m = re.search(r"讯飞上传失败: (.+)", line)
            if m:
                status["xfyun"]["last_error"] = m.group(1).strip()[:120]
        elif "provider [tencent] 转写成功" in line:
            status["tencent"]["ok"] += 1
        elif "provider [tencent] 不可用" in line:
            status["tencent"]["fail"] += 1
            m = re.search(r"CreateRecTask 失败: (.+)", line)
            if m:
                status["tencent"]["last_error"] = m.group(1).strip()[:120]
        elif "本地转写" in line and "成功" in line:
            status["local"]["ok"] += 1
        elif "local_sensevoice" in line and ("成功" in line or "转写完成" in line):
            status["local"]["ok"] += 1
    return status


def _check_alerts() -> list[str]:
    """检查各种告警条件。"""
    alerts: list[str] = []
    # Cookie 过期
    if (ROOT / "state" / "cookie_expired.flag").exists():
        alerts.append("Cookie 已过期，采集可能受限，请重新登录抖音")
    # 风控
    if (ROOT / "state" / "risk_control.flag").exists():
        alerts.append("触发风控（连续下载失败），建议暂停采集 1-2 天")
    # 投递区
    dropzone = KB_VAULT / "_dropzone" if KB_VAULT else None
    if dropzone is None or not dropzone.exists():
        alerts.append("知识库投递区丢失（kb_collector 报 NO_DROPZONE），请运行 kb_collector.py setup")
    # 讯飞连续失败
    provider = _parse_provider_status()
    if provider["xfyun"]["fail"] > 0 and provider["xfyun"]["ok"] == 0:
        alerts.append(
            f"讯飞今日全部失败（{provider['xfyun']['fail']} 次），"
            f"错误：{provider['xfyun']['last_error'] or '未知'}"
        )
    return alerts


def _short_title(note_path: str) -> str:
    """从笔记路径提取简短标题。"""
    name = Path(note_path).stem
    # 去掉采集日期前缀 2026-07-28_
    name = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", name)
    # 去掉原始视频日期前缀 2026-05-25_
    name = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", name)
    # 去掉 aweme_id 后缀 _7643807769309511013
    name = re.sub(r"_\d{16,}$", "", name)
    # 去掉话题标签 #xxx #yyy
    name = re.sub(r"\s*#[^\s#]+", "", name).strip()
    # 截断
    if len(name) > 40:
        name = name[:37] + "..."
    return name


def generate_daily_digest() -> None:
    """生成每日采集成绩单（Markdown + Windows 通知）。"""
    log("=== DAILY DIGEST START ===")
    today = datetime.now().strftime("%Y-%m-%d")
    events = _load_today_events()

    # --- 采集数据 ---
    exported = [e for e in events if e.get("event") == "media_kb_exported"]
    summary_ev = next((e for e in events if e.get("event") == "media_export_summary"), None)
    summary = summary_ev.get("payload", {}) if summary_ev else {}

    found = summary.get("found", len(exported))
    ok_count = summary.get("exported", len(exported))
    failed = summary.get("failed", 0)
    skipped = summary.get("skipped", 0)
    duplicates = summary.get("duplicates", 0)

    # --- 转写服务状态 ---
    provider = _parse_provider_status()

    # --- 知识库晋升数据（从 scheduled_run.log 最后一条 SUMMARY 提取）---
    kb_promoted = 0
    kb_review = 0
    kb_held = 0
    kb_sched_log = KB_VAULT / "90_元信息" / "scheduled_run.log" if KB_VAULT else None
    if kb_sched_log and kb_sched_log.exists():
        for line in reversed(kb_sched_log.read_text(encoding="utf-8").splitlines()):
            if "SUMMARY promoted=" in line:
                m = re.search(
                    r"promoted=(\d+) review=(\d+) held=(\d+)", line
                )
                if m:
                    kb_promoted, kb_review, kb_held = (
                        int(m.group(1)),
                        int(m.group(2)),
                        int(m.group(3)),
                    )
                break

    # --- 告警 ---
    alerts = _check_alerts()

    # --- 生成 Markdown ---
    lines: list[str] = []
    lines.append(f"# 📋 抖音采集日报 — {today}")
    lines.append("")
    lines.append(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")

    # 采集表格
    lines.append("## 🎬 今日采集")
    lines.append("")
    if exported:
        lines.append("| # | 视频 | 时长 | 转写耗时 | 质量 | 去向 |")
        lines.append("|---|------|------|---------|------|------|")
        for i, ev in enumerate(exported, 1):
            p = ev.get("payload", {})
            title = _short_title(p.get("note_path", ""))
            duration = p.get("duration_text", "?")
            elapsed = p.get("elapsed_text", "?")
            quality = p.get("transcript_quality", "?")
            note = p.get("note_path", "")
            # 判断是否已被晋升
            dest = "01_Inbox/抖音采集"
            if kb_promoted > 0:
                dest = "05_资料库（已自动晋升）"
            lines.append(
                f"| {i} | {title} | {duration} | {elapsed} | {quality} | {dest} |"
            )
    else:
        lines.append("_今日无新采集。_")
    lines.append("")
    lines.append(
        f"**合计：发现 {found} / 入库 {ok_count} / 失败 {failed} "
        f"/ 跳过 {skipped} / 重复 {duplicates}**"
    )
    lines.append("")

    # 转写服务状态
    lines.append("## 🔧 转写服务状态")
    lines.append("")
    lines.append("| 服务 | 状态 | 说明 |")
    lines.append("|------|------|------|")
    for name, label in [("xfyun", "讯飞"), ("tencent", "腾讯"), ("local", "本地SenseVoice")]:
        st = provider[name]
        total = st["ok"] + st["fail"]
        if total == 0:
            icon, desc = "➖", "今日未调用"
        elif st["fail"] == 0:
            icon, desc = "✅", f"{st['ok']}/{total} 成功"
        elif st["ok"] == 0:
            icon, desc = "❌", f"全部失败（{st['fail']} 次）"
            if st["last_error"]:
                desc += f"：{st['last_error']}"
        else:
            icon, desc = "⚠️", f"{st['ok']}/{total} 成功，{st['fail']} 次失败"
            if st["last_error"]:
                desc += f"：{st['last_error']}"
        lines.append(f"| {label} | {icon} | {desc} |")
    lines.append("")

    # 知识库状态
    lines.append("## 📊 知识库状态")
    lines.append("")
    lines.append(f"- 今日自动晋升：**{kb_promoted}** 篇")
    lines.append(f"- 需人工复核：**{kb_review}** 篇")
    lines.append(f"- 保持待审：**{kb_held}** 篇")
    lines.append("")

    # 告警
    if alerts:
        lines.append("## ⚠️ 需要注意")
        lines.append("")
        for a in alerts:
            lines.append(f"- {a}")
        lines.append("")

    # 文件位置
    lines.append("## 📁 文件位置")
    lines.append("")
    lines.append(f"- 采集日志：`logs/{today}-run.log`")
    lines.append(f"- 结构化事件：`logs/{today}-events.jsonl`")
    lines.append(f"- 本日报：`daily_digest/{today}.md`")
    lines.append("")

    digest_text = "\n".join(lines)

    # 写入文件
    DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    digest_path = DIGEST_DIR / f"{today}.md"
    digest_path.write_text(digest_text, encoding="utf-8")
    log(f"DIGEST_WRITTEN {digest_path}")

    # Windows 通知
    _notify_digest(ok_count, failed, provider, alerts)

    log("=== DAILY DIGEST END ===")


def _notify_digest(
    ok_count: int,
    failed: int,
    provider: dict[str, dict[str, Any]],
    alerts: list[str],
) -> None:
    """弹出 Windows 气球通知，简报今日采集结果。"""
    # 组装一句话摘要
    parts = [f"今日采集 {ok_count} 个视频"]
    if failed > 0:
        parts.append(f"{failed} 个失败")
    # 转写状态
    xfyun_down = provider["xfyun"]["fail"] > 0 and provider["xfyun"]["ok"] == 0
    tencent_down = provider["tencent"]["fail"] > 0 and provider["tencent"]["ok"] == 0
    if xfyun_down and tencent_down:
        parts.append("云端转写均不可用，已用本地")
    elif xfyun_down:
        parts.append("讯飞不可用")
    if alerts:
        parts.append(f"{len(alerts)} 条告警")
    text = "，".join(parts) + "。"

    ps = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$n=New-Object System.Windows.Forms.NotifyIcon;"
        "$n.Icon=[System.Drawing.SystemIcons]::Information;"
        "$n.BalloonTipTitle='抖音采集日报';"
        f"$n.BalloonTipText='{text}';"
        "$n.Visible=$true;$n.ShowBalloonTip(15000)"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            timeout=15,
        )
    except Exception:
        pass  # 通知失败不影响主流程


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
    if KB_SCHEDULER and KB_SCHEDULER.exists():
        run([sys.executable, KB_SCHEDULER, "--mode", "scan"])
        run([sys.executable, KB_SCHEDULER, "--mode", "promote"])
        run([sys.executable, KB_SCHEDULER, "--mode", "govern"])
    else:
        log("KB_SCHEDULER_MISSING — 跳过知识库联动")
    # 3. 本系统版本备份
    git_backup()
    # 4. 每日成绩单
    generate_daily_digest()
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
