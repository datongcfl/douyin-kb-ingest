"""QProcess wrapper for scripts/douyin_kb_worker.py."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


PIPELINE_ROOT = Path(__file__).resolve().parent.parent
WORKER_SCRIPT = PIPELINE_ROOT / "scripts" / "douyin_kb_worker.py"
DEFAULT_CONFIG = PIPELINE_ROOT / "config" / "kb_ingest.json"
LOGS_DIR = PIPELINE_ROOT / "logs"
PAUSE_FLAG = PIPELINE_ROOT / "state" / "pause.flag"


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


class PipelineWorker(QObject):
    log_line = Signal(str)
    event = Signal(dict)
    progress = Signal(dict)
    finished = Signal(int, str)
    error = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._proc: Optional[QProcess] = None
        self._events_file: Optional[Path] = None
        self._file_pos = 0
        self._watch_timer: Optional[QTimer] = None
        self._cumulative_progress: dict = {}
        self._stderr_tail = ""
        self._last_event_time = 0.0
        self._last_wait_log_time = 0.0
        self._stdout_tail_lines: list[str] = []

    def configure(
        self,
        config_path: str,
        urls: List[str],
        mode: str = "like",
        skip_download: bool = False,
        skip_transcribe: bool = False,
        retry_failed: bool = False,
        use_edge_reuse: bool = True,  # 2026-07-30: 默认 True, GUI 也用 Edge 复用 (不打扰用户)
    ) -> None:
        self._config_path = config_path
        self._urls = urls
        self._mode = mode
        self._skip_download = skip_download
        self._skip_transcribe = skip_transcribe
        self._retry_failed = retry_failed
        self._use_edge_reuse = use_edge_reuse

    def start(self) -> None:
        if self._proc is not None:
            return

        self._events_file = LOGS_DIR / f"{_today()}-events.jsonl"
        self._file_pos = self._events_file.stat().st_size if self._events_file.exists() else 0

        from scripts.utils import extract_url
        clean_urls: list[str] = []
        for u in self._urls:
            url = extract_url(u)
            if url:
                clean_urls.append(url)
            elif u.startswith("https://"):
                clean_urls.append(u)
            else:
                self.error.emit(f"无效链接: {u!r}\n请粘贴包含 https:// 的抖音分享链接。")
                self.log_line.emit(f">>> 拒绝启动：无效链接 = {u!r}\n")
                self.finished.emit(-1, "invalid URL")
                return
        self._urls = clean_urls

        args: List[str] = ["--config", str(self._config_path), "--mode", self._mode]
        for url in self._urls:
            args.extend(["--url", url])
        if self._skip_download:
            args.append("--skip-download")
        if self._skip_transcribe:
            args.append("--skip-transcribe")
        if self._retry_failed:
            args.append("--retry-failed")
        if self._use_edge_reuse:  # 2026-07-30: Edge 复用 cookies, 不弹扫码
            args.append("--use-edge-reuse")

        env = QProcess.systemEnvironment()
        env.append("PYTHONUNBUFFERED=1")
        env.append("PYTHONIOENCODING=utf-8")
        env.append("PYTHONUTF8=1")

        self._proc = QProcess(self)
        self._proc.setProcessChannelMode(QProcess.SeparateChannels)
        self._proc.setWorkingDirectory(str(PIPELINE_ROOT))
        self._proc.setEnvironment(env)
        self._proc.readyReadStandardOutput.connect(self._on_stdout)
        self._proc.readyReadStandardError.connect(self._on_stderr)
        self._proc.finished.connect(self._on_finished)
        self._proc.errorOccurred.connect(self._on_error)

        self._proc.start(sys.executable, [str(WORKER_SCRIPT)] + args)
        self._last_event_time = time.monotonic()
        self._last_wait_log_time = self._last_event_time

        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(400)
        self._watch_timer.timeout.connect(self._poll_events_file)
        self._watch_timer.start()

    def stop(self) -> None:
        if self._proc is None or self._proc.state() == QProcess.NotRunning:
            self._stop_watcher()
            return
        if sys.platform == "win32":
            pid = self._proc.processId()
            if pid > 0:
                import subprocess as _sp

                try:
                    _sp.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        timeout=5,
                        creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
                    )
                except Exception:
                    self._proc.kill()
        else:
            self._proc.terminate()
            if not self._proc.waitForFinished(5000):
                self._proc.kill()
        self._proc.waitForFinished(3000)
        self._stop_watcher()
        # 清理可能残留的暂停标志
        self.clear_pause_flag()

    def set_pause_flag(self) -> None:
        """创建暂停标志文件，子进程检测到后会在当前任务完成后暂停。"""
        PAUSE_FLAG.parent.mkdir(parents=True, exist_ok=True)
        PAUSE_FLAG.write_text("paused", encoding="utf-8")

    def clear_pause_flag(self) -> None:
        """删除暂停标志文件，子进程恢复处理。"""
        try:
            PAUSE_FLAG.unlink(missing_ok=True)
        except Exception:
            pass

    def is_paused(self) -> bool:
        return PAUSE_FLAG.exists()

    def _stop_watcher(self) -> None:
        if self._watch_timer is not None:
            self._watch_timer.stop()
            self._watch_timer = None

    def _on_stdout(self) -> None:
        if self._proc is None:
            return
        # Detailed worker output is still written to the log file. The GUI uses
        # structured events so users only see actionable stage information.
        # 仍保留最近若干行在内存里（不展示），子进程异常退出时可用于诊断——
        # 之前这里直接丢弃，异常退出时只能看到 stderr 最后一行，真正的报错经常在 stdout。
        data = self._proc.readAllStandardOutput().data().decode("utf-8", "replace")
        if data:
            lines = [line.strip() for line in data.splitlines() if line.strip()]
            if lines:
                self._stdout_tail_lines.extend(lines)
                self._stdout_tail_lines = self._stdout_tail_lines[-20:]

    def _on_stderr(self) -> None:
        if self._proc is None:
            return
        data = self._proc.readAllStandardError().data().decode("utf-8", "replace")
        if data:
            lines = [line.strip() for line in data.splitlines() if line.strip()]
            if lines:
                self._stderr_tail = lines[-1]

    def _on_finished(self, exit_code: int, status) -> None:  # type: ignore[override]
        self._stop_watcher()
        # 子进程结束前可能还有未轮询完的 events.jsonl（run_finished 的权威 stats）。
        # 同步强制读一次，确保 GUI 弹窗的"成功/失败/跳过"统计取到 worker 权威值，
        # 而不是回退到事件累加计数（可能因竞态漏计 download 阶段失败）。
        self._poll_events_file()
        if exit_code == 0:
            summary = "任务执行完成"
        else:
            # 异常退出时优先用 stderr 最后一行；没有的话回退到 stdout 尾部最后一行，
            # 这样即便报错只打到了 stdout，用户也能在弹窗里看到点线索。
            summary = (
                self._stderr_tail
                or (self._stdout_tail_lines[-1] if self._stdout_tail_lines else "")
                or f"任务异常退出，错误代码 {exit_code}"
            )
        self.finished.emit(exit_code, summary)

    def _on_error(self, err) -> None:  # type: ignore[override]
        if self._proc:
            self.error.emit(f"子进程错误: {err} - {self._proc.errorString()}")

    def _poll_events_file(self) -> None:
        if self._events_file is None or not self._events_file.exists():
            return
        try:
            size = self._events_file.stat().st_size
        except OSError:
            return
        if size < self._file_pos:
            self._file_pos = 0
        if size == self._file_pos:
            self._emit_wait_log_if_needed()
            return
        try:
            with self._events_file.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(self._file_pos)
                for line in f:
                    self._handle_event_line(line)
                self._file_pos = f.tell()
        except OSError:
            pass

    def _emit_wait_log_if_needed(self) -> None:
        if self._proc is None or self._proc.state() == QProcess.NotRunning:
            return
        now = time.monotonic()
        if now - self._last_event_time < 20 or now - self._last_wait_log_time < 30:
            return
        phase = self._cumulative_progress.get("phase") or "处理中"
        if phase in {"解析下载", "已启动"}:
            message = "[等待] 仍在解析或下载视频，抖音页面响应慢时会多等一会儿\n"
        elif phase == "语音转写":
            message = "[等待] 仍在语音转文字，长视频或 CPU 转写会比较慢\n"
        else:
            message = f"[等待] 仍在{phase}，请稍候\n"
        self.log_line.emit(message)
        self._last_wait_log_time = now

    def _handle_event_line(self, raw: str) -> None:
        raw = raw.strip()
        if not raw:
            return
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            return
        self._last_event_time = time.monotonic()
        self.event.emit(ev)

        etype = ev.get("event", "")
        payload = ev.get("payload", {}) if isinstance(ev.get("payload"), dict) else {}
        if etype == "run_started":
            self._cumulative_progress = {
                "phase": "已启动",
                "run_id": ev.get("run_id", ""),
                "total": payload.get("total_urls", 0),
                "current": 0,
                "detail": f"开始处理 {payload.get('total_urls', 0)} 个链接",
            }
        elif etype == "inline_download_started":
            self._cumulative_progress.update(
                {
                    "phase": "解析下载",
                    "total": payload.get("url_count", 0),
                    "detail": f"正在下载 {payload.get('url_count', 0)} 个链接",
                }
            )
        elif etype in (
            "inline_download_failed",
            "inline_video_downloaded",
            "media_kb_exported",
            "media_transcribe_failed",
            "media_processing_failed",
            "duplicate_skipped",
            "media_skipped_long",
            "media_cleanup_done",
            "media_cleanup_failed",
        ):
            self._cumulative_progress["current"] = self._cumulative_progress.get("current", 0) + 1
            if etype == "inline_download_failed":
                rid = payload.get("aweme_id", "") or payload.get("reason", "")
                detail = f"下载失败：{payload.get('reason', '无效/占位视频')} ({rid})"
            elif etype == "duplicate_skipped":
                detail = payload.get("message") or f"重复视频，已入库过：{payload.get('aweme_id', '未知')}"
            elif etype == "media_processing_failed":
                detail = f"处理失败：{payload.get('error', '未知错误')}"
            elif etype == "media_transcribe_failed":
                detail = f"转写失败：{payload.get('message') or payload.get('error', '未知错误')}"
            elif etype == "media_kb_exported":
                detail = payload.get("message") or f"入库成功：{payload.get('aweme_id', payload.get('note_path', ''))}"
            elif etype == "media_skipped_long":
                detail = payload.get("message") or "视频超过配置时长，已跳过"
            elif etype == "media_cleanup_done":
                detail = payload.get("message") or "已清理本地下载文件"
            elif etype == "media_cleanup_failed":
                detail = f"清理失败：{payload.get('error', '未知错误')}"
            else:
                detail = f"下载完成：{payload.get('aweme_id', '')}"
            self._cumulative_progress["detail"] = detail
        elif etype == "media_scan_finished":
            deferred_failed = int(payload.get("deferred_failed", 0) or 0)
            detail = f"找到 {payload.get('count', 0)} 个媒体文件"
            if deferred_failed:
                detail += f"，另有历史失败 {deferred_failed} 个已保留"
            self._cumulative_progress.update(
                {
                    "phase": "扫描文件",
                    "total": payload.get("count", 0),
                    "detail": detail,
                }
            )
        elif etype == "media_processing_started":
            self._cumulative_progress.update(
                {
                    "phase": "语音转写",
                    "detail": f"正在处理视频 {payload.get('aweme_id', '未知')}",
                }
            )
        elif etype == "media_transcribe_started":
            self._cumulative_progress.update(
                {
                    "phase": "语音转写",
                    "detail": payload.get("message") or "开始语音转文字",
                }
            )
        elif etype in ("media_transcribe_chunk_started", "media_transcribe_chunk_finished"):
            self._cumulative_progress.update(
                {
                    "phase": "分段转写",
                    "total": payload.get("chunk_total", 0),
                    "current": payload.get("chunk_index", 0),
                    "detail": payload.get("message") or "长视频分段转写中",
                }
            )
        elif etype == "media_export_summary":
            self._cumulative_progress["detail"] = payload.get("message") or (
                f"新增入库 {payload.get('exported', 0)} 条，"
                f"失败 {payload.get('failed', 0)} 条，"
                f"重复 {payload.get('duplicates', 0)} 条，"
                f"其他跳过 {payload.get('skipped', 0)} 条，"
                f"清理 {payload.get('cleaned', 0)} 项"
            )
        elif etype == "run_finished":
            self._cumulative_progress.update({"phase": "已完成", "detail": payload.get("summary", "完成")})
        elif etype == "run_failed":
            self._cumulative_progress.update({"phase": "失败", "detail": payload.get("error", "失败")})
        elif etype == "run_paused":
            self._cumulative_progress.update({"phase": "已暂停", "detail": "等待恢复…"})
        elif etype == "run_resumed":
            self._cumulative_progress.update({"phase": "处理中", "detail": "已恢复处理"})
        elif etype == "retry_failed_reset":
            self._cumulative_progress.update({"phase": "重试", "detail": f"已重置 {payload.get('count', 0)} 条失败记录"})
        elif etype == "retry_failed_empty":
            self._cumulative_progress.update({"phase": "重试", "detail": "没有失败记录"})

        self.progress.emit(dict(self._cumulative_progress))
