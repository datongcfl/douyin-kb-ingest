"""主窗口：Primer 风格外壳 + 采集流程控制。

布局：
    - 顶部 Header + UnderlineNav（工作台 / 转录与模型 / Obsidian 归档 / 定时与日志）
    - 工作台：链接输入卡、运行状态条、最近任务与笔记预览
    - 其余页：引擎选择、Obsidian 列表、日志与定时任务入口
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QProcess, Qt, QTimer, QSettings
from PySide6.QtGui import QAction, QFontDatabase, QIcon, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
import os
import subprocess
import sys
import time
import urllib.parse

from . import __version__
from .obsidian_panel import ObsidianPanel
from .pipeline_worker import DEFAULT_CONFIG, PIPELINE_ROOT, PipelineWorker
from .primer_ui import ENGINE_SHORT, PrimerShellMixin


def _today_str() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d")


class MainWindow(PrimerShellMixin, QMainWindow):
    def __init__(self, initial_config: Optional[Path] = None) -> None:
        super().__init__()
        self.setWindowTitle(f"抖音采集 v{__version__}")
        icon_path = Path(__file__).resolve().parent / "assets" / "app_icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1280, 860)
        self.setMinimumSize(900, 520)

        self._config_path: Optional[Path] = initial_config or DEFAULT_CONFIG
        self._worker: Optional[PipelineWorker] = None
        self._terminal_event_seen = False
        self._exported_count = 0
        self._failed_count = 0
        self._skipped_count = 0
        self._active_process_mode = "all"
        self._last_run_stats: dict[str, int] = {}
        self._autoscroll = True
        self._log_lines: list[tuple[str, str]] = []  # (category, text) 用于筛选

        self._build_ui()
        self._update_config_label()
        self._apply_config_to_ui()
        self._restore_geometry()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self._build_primer_shell()

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------

    def _update_config_label(self) -> None:
        exists = bool(self._config_path and self._config_path.exists())
        if hasattr(self, "_config_label"):
            if exists:
                self._config_label.setText(f"配置: {self._config_path}")
            else:
                self._config_label.setText("(未找到配置)")
        if not exists:
            self._config_path = None

    def _apply_config_to_ui(self) -> None:
        """根据当前配置同步 UI 的状态（Obsidian 路径、Whisper 路径等）。"""
        if self._config_path is None:
            return
        try:
            with self._config_path.open("r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            return

        inbox = (cfg.get("knowledge_base") or {}).get("inbox_dir", "")
        if inbox:
            if hasattr(self, "_obsidian_panel"):
                self._obsidian_panel.set_vault(Path(inbox), "")
        if hasattr(self, "_engine_badge"):
            self._refresh_engine_badge()
        self._set_obsidian_path_label()
        self._load_recent_notes()

        # 检查 Cookie 状态
        self._check_cookie_status()

    def _refresh_engine_badge(self) -> None:
        """把配置里的 provider 规范值映射为界面短名。"""
        if not hasattr(self, "_engine_badge"):
            return
        try:
            provider = str(
                (self._config_json().get("transcribe") or {}).get(
                    "provider", "local_sensevoice"
                )
            )
        except Exception:
            provider = "local_sensevoice"
        if hasattr(self, "_canonical_engine"):
            provider = self._canonical_engine(provider)
        label = ENGINE_SHORT.get(provider, provider)
        self._engine_badge.setText(label)
        self._engine_badge.setToolTip(f"当前语音转录引擎：{label}")

    def _edit_config(self) -> None:
        if hasattr(self, "_settings_page"):
            self._settings_page.set_path(self._config_path or DEFAULT_CONFIG)
            btn = self._nav_group.button(2)
            if btn is not None:
                btn.setChecked(True)
            self._switch_page(2)

    def _check_cookie_status(self) -> None:
        """检查 Cookie 文件是否存在，并解析 sid_guard 过期时间。"""
        if not hasattr(self, "_cookie_status_label"):
            return
        cookie_paths = [
            Path(os.environ.get("APPDATA", "")) / "douyin_kb_ingest" / "cookies.local.json",
            PIPELINE_ROOT / "config" / "cookies.json",
        ]
        for p in cookie_paths:
            if not p.exists():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(data, dict) or not data.get("sessionid"):
                continue
            sid_guard = urllib.parse.unquote(str(data.get("sid_guard", "")))
            parts = sid_guard.split("|")
            expires = None
            if len(parts) >= 2:
                try:
                    expires = int(parts[1])
                except ValueError:
                    expires = None
            text = "Cookie · 已保存"
            if expires is not None:
                text += f"（{time.strftime('%Y-%m-%d', time.localtime(expires))}）"
            tip = "已保存登录 Cookie；实际可用性以任务请求为准"
            status = "ok"
            for attr in ("_cookie_status_label", "_log_cookie_status_label"):
                label = getattr(self, attr, None)
                if label is not None:
                    label.setText(text)
                    label.setProperty("status", status)
                    label.setToolTip(tip)
                    self._repolish(label)
            return
        for attr in ("_cookie_status_label", "_log_cookie_status_label"):
            label = getattr(self, attr, None)
            if label is not None:
                label.setText("Cookie · 缺失")
                label.setProperty("status", "error")
                label.setToolTip("未找到登录 Cookie，请点“登录/刷新”")
                self._repolish(label)

    # ------------------------------------------------------------------
    # URL 持久化与输入操作
    # ------------------------------------------------------------------

    def _manual_urls_path(self) -> Path:
        """返回 manual_urls.txt 的路径。"""
        return PIPELINE_ROOT / "input" / "manual_urls.txt"

    def _load_manual_urls(self) -> None:
        """启动时从 manual_urls.txt 加载已有链接到输入框。"""
        path = self._manual_urls_path()
        if not path.exists():
            return
        try:
            text = path.read_text(encoding="utf-8")
            urls: list[str] = []
            for line in text.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    urls.append(line)
            if urls:
                self._url_edit.setPlainText("\n".join(urls))
        except Exception:
            pass

    def _save_manual_urls(self, urls: list[str]) -> None:
        """将链接保存到 manual_urls.txt。"""
        path = self._manual_urls_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        header = "# 一行一个抖音视频链接\n"
        path.write_text(header + "\n".join(urls) + "\n", encoding="utf-8")

    def _clear_input(self) -> None:
        """清空输入框。"""
        self._url_edit.clear()

    def _dedup_urls(self) -> None:
        """去除输入框中重复的链接，保留首次出现的位置。"""
        text = self._url_edit.toPlainText()
        seen: set[str] = set()
        kept: list[str] = []
        removed = 0
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                kept.append(line)
                continue
            if stripped in seen:
                removed += 1
                continue
            seen.add(stripped)
            kept.append(line)
        if removed > 0:
            self._url_edit.setPlainText("\n".join(kept))
            self._detail_label.setText(f"已去除 {removed} 个重复链接")
        else:
            self._detail_label.setText("没有重复链接")

    def _import_urls(self) -> None:
        """从文件导入链接。"""
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择链接文件", "", "文本文件 (*.txt);;所有文件 (*.*)"
        )
        if not paths:
            return
        self._import_url_files(paths)

    def _import_url_files(self, paths: list[str]) -> None:
        """从一组 .txt 路径导入链接；供文件选择与拖放共用。"""
        imported: list[str] = []
        try:
            for raw_path in paths:
                path = Path(raw_path)
                if not path.exists() or not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for line in text.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        imported.append(line)
            if imported:
                existing = self._url_edit.toPlainText().strip()
                if existing:
                    self._url_edit.setPlainText(existing + "\n" + "\n".join(imported))
                else:
                    self._url_edit.setPlainText("\n".join(imported))
                self._detail_label.setText(f"已导入 {len(imported)} 个链接")
            else:
                QMessageBox.information(self, "导入", "文件中没有有效链接")
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))

    def _export_log(self) -> None:
        """导出当前日志到文件。"""
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", f"douyin_kb_log_{_today_str()}.txt", "文本文件 (*.txt)"
        )
        if not path:
            return
        try:
            Path(path).write_text(self._log.toPlainText(), encoding="utf-8")
            self._detail_label.setText(f"日志已导出: {Path(path).name}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def _open_dir(self, kind: str) -> None:
        """打开下载/日志/知识库目录。"""
        if kind == "download":
            target = PIPELINE_ROOT / "downloaded"
        elif kind == "log":
            target = PIPELINE_ROOT / "logs"
        elif kind == "kb":
            if self._config_path is None:
                return
            try:
                with self._config_path.open("r", encoding="utf-8") as f:
                    cfg = json.load(f)
                target = Path((cfg.get("knowledge_base") or {}).get("inbox_dir", ""))
            except Exception:
                return
        else:
            return
        target.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])

    # ------------------------------------------------------------------
    # URL 解析
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_urls(text: str) -> list[str]:
        """从输入文本中提取抖音链接。支持直接粘贴抖音分享文案。"""
        from scripts.utils import extract_url
        urls: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            url = extract_url(line)
            urls.append(url if url else line)
        return urls

    # ------------------------------------------------------------------
    # 启动 / 停止
    # ------------------------------------------------------------------

    def _on_start(self) -> None:
        if self._worker is not None:
            return
        process = self._process_combo.currentData() or "all"
        self._active_process_mode = process
        urls = self._parse_urls(self._url_edit.toPlainText())
        if process != "process_only" and not urls:
            QMessageBox.warning(self, "无 URL", "请至少输入一个抖音链接")
            return
        if self._config_path is None:
            QMessageBox.warning(self, "未配置", "请先选择或创建配置文件")
            self._edit_config()
            if self._config_path is None:
                return
        if process == "process_only":
            urls = []

        # 持久化保存到 manual_urls.txt（仅处理已下载时不覆盖输入）
        if urls:
            self._save_manual_urls(urls)

        # 重置计数器
        self._exported_count = 0
        self._failed_count = 0
        self._skipped_count = 0
        self._last_run_stats = {}
        self._current_url_idx = 0
        self._input_urls = urls

        config_path = str(self._config_path)
        mode = self._mode_combo.currentData() or "like"
        skip_dl = process == "process_only"
        skip_tr = process == "download_only"

        # 写入远程 profile URL（如有）
        # 当前版本通过 --url 透传
        worker = PipelineWorker(self)
        worker.configure(
            config_path=config_path,
            urls=urls,
            mode=mode,
            skip_download=skip_dl,
            skip_transcribe=skip_tr,
            use_edge_reuse=False,
        )
        worker.log_line.connect(self._append_log)
        worker.event.connect(self._on_event)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.error.connect(self._on_error_msg)

        self._worker = worker
        self._terminal_event_seen = False
        self._set_running(True)
        self._progress.setRange(0, 0)  # busy indicator
        self._progress.setValue(0)
        self._phase_label.setText("启动中")
        self._detail_label.setText(
            f"扫描已下载视频" if process == "process_only" else f"准备处理 {len(urls)} 个链接"
        )
        self._current_url_label.setVisible(False)

        worker.start()

    def _on_stop(self) -> None:
        if self._worker is not None:
            reply = QMessageBox.question(
                self,
                "确认停止",
                "确定要停止当前任务吗？\n下载/转写中途停止可能导致临时文件残留。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.Yes:
                self._append_log("\n[停止] 正在终止子进程…\n")
                self._worker.stop()

    def _on_pause_toggle(self) -> None:
        """暂停/继续切换。"""
        if self._worker is None:
            return
        if self._worker.is_paused():
            self._worker.clear_pause_flag()
            self._start_btn.setText("继续" if self._worker.is_paused() else "暂停")
            self._append_log("[恢复] 已发送继续信号\n")
        else:
            self._worker.set_pause_flag()
            self._start_btn.setText("继续")
            self._append_log("[暂停] 当前视频处理完后将暂停，点「继续」恢复\n")

    def _set_running(self, running: bool) -> None:
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(running)
        self._url_edit.setEnabled(not running)
        self._mode_combo.setEnabled(not running)
        self._process_combo.setEnabled(not running)
        self._import_btn.setEnabled(not running)
        self._more_btn.setEnabled(not running)
        self._apply_running_state(running)

    # ------------------------------------------------------------------
    # 信号回调
    # ------------------------------------------------------------------

    def _append_log(self, text: str) -> None:
        """追加日志并按类别缓存，支持后续筛选。"""
        category = self._classify_log(text)
        self._log_lines.append((category, text))
        # 只在当前筛选匹配时显示
        if self._should_show_log(category):
            self._log.moveCursor(QTextCursor.End)
            self._log.insertPlainText(text)
            if self._autoscroll:
                self._log.moveCursor(QTextCursor.End)

    @staticmethod
    def _classify_log(text: str) -> str:
        """根据日志前缀分类。"""
        if "[下载" in text or "[解析" in text:
            return "下载"
        if "[转写" in text or "[分段" in text:
            return "转写"
        if "[入库" in text:
            return "入库"
        if "[失败" in text or "[异常" in text or "[下载失败" in text:
            return "错误"
        return "全部"

    def _should_show_log(self, category: str) -> bool:
        """当前筛选是否显示该类别。"""
        current = self._log_filter_combo.currentText() if hasattr(self, "_log_filter_combo") else "全部"
        return current == "全部" or category == current

    def _apply_log_filter(self) -> None:
        """重新渲染日志区。"""
        self._log.clear()
        for category, text in self._log_lines:
            if self._should_show_log(category):
                self._log.moveCursor(QTextCursor.End)
                self._log.insertPlainText(text)
        if self._autoscroll:
            self._log.moveCursor(QTextCursor.End)

    def _on_autoscroll_toggled(self, checked: bool) -> None:
        self._autoscroll = checked
        if checked:
            self._log.moveCursor(QTextCursor.End)

    def _clear_log(self) -> None:
        self._log.clear()
        self._log_lines.clear()

    def _on_error_msg(self, msg: str) -> None:
        self._detail_label.setText(f"! {msg}")
        self._detail_label.setProperty("state", "error")
        self._repolish(self._detail_label)
        self._announce(msg, alert=True)
        QTimer.singleShot(5000, self._clear_detail_error)

    def _clear_detail_error(self) -> None:
        self._detail_label.setProperty("state", "normal")
        self._repolish(self._detail_label)

    def _on_event(self, ev: dict) -> None:
        etype = ev.get("event", "")
        p = ev.get("payload", {}) if isinstance(ev.get("payload"), dict) else {}
        if etype == "run_started":
            self._append_log("\n[启动] 任务已启动\n")
            self._mark_stage(0)
            self._set_live_state("running", "处理中")
            if hasattr(self, "_input_urls") and self._input_urls:
                self._current_url_label.setText(f"当前: {self._input_urls[0]}")
                self._current_url_label.setToolTip(self._input_urls[0])
                self._current_url_label.setVisible(True)
        elif etype == "profile_url_resolved":
            self._append_log("[解析] 链接解析完成\n")
            self._current_url_idx = getattr(self, "_current_url_idx", 0) + 1
            if hasattr(self, "_input_urls") and self._current_url_idx < len(self._input_urls):
                self._current_url_label.setText(f"当前: {self._input_urls[self._current_url_idx]}")
                self._current_url_label.setToolTip(self._input_urls[self._current_url_idx])
                self._current_url_label.setVisible(True)
        elif etype == "inline_download_started":
            self._append_log(
                f"[解析] 正在解析 {p.get('url_count', 0)} 个链接并获取视频列表\n"
            )
        elif etype == "inline_video_downloaded":
            self._append_log(
                f"[下载] 视频 {p.get('aweme_id', '未知')} 下载完成\n"
            )
        elif etype == "inline_download_finished":
            items = int(p.get("items", 0) or 0)
            if items:
                self._append_log(f"[下载] 下载阶段完成，新增 {items} 个视频\n")
            else:
                self._append_log("[下载] 没有下载到新视频，后续只检查本地未处理文件\n")
        elif etype == "media_scan_finished":
            deferred_failed = int(p.get("deferred_failed", 0) or 0)
            self._append_log(
                f"[扫描] 找到 {p.get('count', 0)} 个待检查媒体文件"
                + (f"；另有历史失败 {deferred_failed} 个已保留，需点“失败重试”才会重试" if deferred_failed else "")
                + "\n"
            )
        elif etype == "media_processing_started":
            pass
        elif etype == "media_transcribe_started":
            self._append_log(f"[转写] {p.get('message', '开始语音转文字')}\n")
            self._mark_stage(1)
        elif etype == "media_transcribe_chunk_started":
            self._append_log(f"[分段] {p.get('message', '正在转写音频片段')}\n")
        elif etype == "media_transcribe_chunk_finished":
            self._append_log(f"[分段] {p.get('message', '音频片段转写完成')}\n")
        elif etype == "duplicate_skipped":
            self._skipped_count += 1
            self._append_log(
                f"[跳过] {p.get('message') or '重复视频，已成功入库过，本次不重复处理'}\n"
            )
        elif etype == "media_skipped_long":
            self._skipped_count += 1
            self._append_log(f"[跳过] {p.get('message', '视频过长，已按配置跳过')}\n")
        elif etype == "media_kb_exported":
            self._exported_count += 1
            self._append_log(
                f"[入库] {p.get('message') or ('视频 ' + p.get('aweme_id', '未知') + ' 已成功写入知识库')}\n"
            )
            # 运行中实时刷新 Obsidian 面板
            if hasattr(self, "_obsidian_panel"):
                self._obsidian_panel.refresh()
            self._add_exported_history(p)
        elif etype == "media_cleanup_done":
            self._append_log(f"[清理] {p.get('message', '已清理本地下载文件')}\n")
        elif etype == "media_cleanup_failed":
            self._append_log(f"[清理] 清理失败：{p.get('error', '未知错误')}\n")
        elif etype == "media_no_speech":
            self._skipped_count += 1
            self._append_log(
                f"[跳过] {p.get('message') or '未检测到人声（可能只有 BGM）'}\n"
            )
            if hasattr(self, "_detail_label"):
                self._detail_label.setText("未检测到人声，已跳过；原视频保留")
        elif etype == "media_transcribe_failed":
            self._failed_count += 1
            self._append_log(
                f"[转写失败] 视频 {p.get('aweme_id', '未知')}：{p.get('message') or p.get('error', '未知错误')}\n"
            )
            self._add_failed_history(p, "转写失败")
        elif etype == "media_processing_failed":
            self._failed_count += 1
            self._append_log(
                f"[失败] 视频 {p.get('aweme_id', '未知')}：{p.get('error', '未知错误')}\n"
            )
            self._add_failed_history(p, "处理失败")
        elif etype == "media_export_summary":
            self._mark_stage(3)
            self._last_run_stats = {
                "exported": int(p.get("exported", self._exported_count) or 0),
                "downloaded": int(p.get("downloaded", 0) or 0),
                "failed": int(p.get("failed", self._failed_count) or 0),
                "skipped": int(p.get("skipped", self._skipped_count) or 0)
                + int(p.get("duplicates", 0) or 0),
            }
            self._exported_count = self._last_run_stats["exported"]
            self._failed_count = self._last_run_stats["failed"]
            self._skipped_count = self._last_run_stats["skipped"]
            self._append_log(f"[汇总] {p.get('message', '处理完成')}\n")
        elif etype == "inline_download_failed":
            self._failed_count += 1
            self._append_log(
                f"[下载失败] {p.get('reason', '未知原因')}\n"
            )
            self._add_failed_history(
                {"aweme_id": p.get("aweme_id", ""), "error": p.get("reason", "未知原因")},
                "下载失败",
            )
        elif etype == "run_failed":
            self._terminal_event_seen = True
            self._append_log(f"[结束] 任务失败：{p.get('error', '任务执行失败')}\n")
        elif etype == "run_finished":
            self._terminal_event_seen = True
            stats = p.get("stats", {}) if isinstance(p.get("stats"), dict) else {}
            if stats:
                self._last_run_stats = {
                    "exported": int(stats.get("exported", self._exported_count) or 0),
                    "downloaded": int(stats.get("downloaded", 0) or 0),
                    "failed": int(stats.get("failed", self._failed_count) or 0),
                    "skipped": int(stats.get("skipped", self._skipped_count) or 0)
                    + int(stats.get("duplicates", 0) or 0),
                }
                self._exported_count = self._last_run_stats["exported"]
                self._failed_count = self._last_run_stats["failed"]
                self._skipped_count = self._last_run_stats["skipped"]
            self._append_log("[结束] 任务完成\n")
        elif etype == "run_paused":
            self._append_log("[暂停] 任务已暂停，等待恢复…\n")
            self._phase_label.setText("已暂停")
        elif etype == "run_resumed":
            self._append_log("[恢复] 任务已恢复\n")
            self._phase_label.setText("处理中")
        elif etype == "retry_failed_reset":
            self._append_log(f"[重试] 已重置 {p.get('count', 0)} 条失败记录\n")
        elif etype == "retry_download_collected":
            self._append_log(f"[重试] 将重新下载 {p.get('count', 0)} 条下载失败的视频\n")
        elif etype == "retry_failed_empty":
            self._append_log("[重试] 没有失败记录\n")

    def _on_progress(self, info: dict) -> None:
        phase = info.get("phase", "")
        current = info.get("current", 0)
        total = info.get("total", 0)
        detail = info.get("detail", "")

        self._phase_label.setText(phase or "空闲")
        self._sync_stage_from_phase(phase)
        if total > 0:
            self._progress.setRange(0, total)
            self._progress.setValue(min(current, total))
        else:
            # busy indicator
            self._progress.setRange(0, 0)
            self._progress.setValue(0)
        # 截断长文本
        display = detail if len(detail) <= 80 else detail[:77] + "…"
        self._detail_label.setText(display)
        self._announce(f"{phase}。{display}" if display else phase)

    def _on_finished(self, exit_code: int, summary: str) -> None:
        self._worker = None
        self._set_running(False)
        # 清理暂停标志
        try:
            from .pipeline_worker import PAUSE_FLAG
            PAUSE_FLAG.unlink(missing_ok=True)
        except Exception:
            pass
        if not self._terminal_event_seen:
            if exit_code == 0:
                self._append_log("[结束] 任务完成\n")
            else:
                self._append_log(f"[异常] {summary}\n")
        self._phase_label.setText("完成" if exit_code == 0 else f"异常退出 ({exit_code})")
        self._finish_stages(exit_code == 0)
        self._announce(self._phase_label.text(), alert=exit_code != 0)
        self._progress.setRange(0, 1)
        self._progress.setValue(1 if exit_code == 0 else 0)
        # 刷新 Obsidian 列表，可能多了新笔记
        if hasattr(self, "_obsidian_panel"):
            self._obsidian_panel.refresh()
        final_exported = int(self._last_run_stats.get("exported", self._exported_count) or 0)
        final_downloaded = int(self._last_run_stats.get("downloaded", 0) or 0)
        final_failed = int(self._last_run_stats.get("failed", self._failed_count) or 0)
        final_skipped = int(self._last_run_stats.get("skipped", self._skipped_count) or 0)
        download_only = getattr(self, "_active_process_mode", "all") == "download_only"

        # 系统通知（窗口可能在后台）
        if exit_code == 0:
            if download_only:
                title = "下载完成"
                msg = f"已下载/就绪 {final_downloaded} 条，失败 {final_failed} 条，跳过 {final_skipped} 条"
            else:
                title = "任务完成"
                msg = f"成功 {final_exported} 条，失败 {final_failed} 条，跳过 {final_skipped} 条"
        else:
            title = "任务异常"
            msg = summary or f"错误代码 {exit_code}"
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            if QSystemTrayIcon.isSystemTrayAvailable():
                if not hasattr(self, "_tray"):
                    self._tray = QSystemTrayIcon(self)
                    self._tray.setIcon(self.windowIcon())
                    self._tray.show()
                self._tray.showMessage(title, msg, QSystemTrayIcon.Information, 5000)
        except Exception:
            pass

        # 闪烁任务栏图标
        try:
            from PySide6.QtGui import QWindow
            self.windowHandle().alert()
        except Exception:
            pass

        # 结果汇总弹窗
        if exit_code == 0:
            if download_only:
                result_text = (
                    f"下载完成！\n\n已下载/就绪：{final_downloaded} 条\n"
                    f"失败：{final_failed} 条\n跳过：{final_skipped} 条"
                )
            else:
                result_text = (
                    f"处理完成！\n\n成功入库：{final_exported} 条\n"
                    f"失败：{final_failed} 条\n跳过：{final_skipped} 条"
                )
            QMessageBox.information(self, title, result_text)
        else:
            QMessageBox.warning(self, title, f"任务异常退出。\n\n{msg}")

    def _on_note_open(self, path: Path) -> None:
        self._detail_label.setText(f"已打开: {path.name}")

    def _show_preflight(self) -> None:
        from .preflight_dialog import PreflightDialog

        dlg = PreflightDialog(self._config_path or DEFAULT_CONFIG, self)
        dlg.exec()

    def _start_model_download(self) -> None:
        """在后台下载/加载本地 SenseVoice 模型，进度写入日志。"""
        proc = getattr(self, "_model_proc", None)
        if proc is not None and proc.state() != QProcess.NotRunning:
            return
        from scripts.preflight import model_is_ready

        if model_is_ready(self._config_path or DEFAULT_CONFIG):
            self._append_log("[模型] 本地模型已完整，跳过重复下载。\n")
            QMessageBox.information(self, "模型", "本地 SenseVoice 模型已完整，无需重复下载。")
            return
        script = PIPELINE_ROOT / "scripts" / "download_model.py"
        if not script.exists():
            QMessageBox.warning(self, "模型", f"找不到模型脚本：{script}")
            return
        self._append_log("\n[模型] 开始下载/加载本地 SenseVoice（约 936MB，请保持窗口打开）…\n")
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda p=proc: self._append_log(bytes(p.readAllStandardOutput()).decode("utf-8", "replace"))
        )
        proc.finished.connect(self._on_model_download_finished)
        proc.start(sys.executable, [str(script)])
        self._model_proc = proc

    def _on_model_download_finished(self, code: int, status) -> None:
        self._model_proc = None
        self._append_log(f"[模型] 下载/加载结束（code={code}）\n")
        self._check_cookie_status()

    def _start_cookie_check(self) -> None:
        """在线验证登录 Cookie（headless Chromium 访问 /user/self）。"""
        proc = getattr(self, "_cookie_check_proc", None)
        if proc is not None and proc.state() != QProcess.NotRunning:
            return
        script = PIPELINE_ROOT / "scripts" / "check_cookie_online.py"
        if not script.exists():
            QMessageBox.warning(self, "Cookie", f"找不到检查脚本：{script}")
            return
        self._check_cookie_status()
        self._cookie_check_output = ""
        if hasattr(self, "_cookie_status_label"):
            self._cookie_status_label.setText("Cookie · 验证中…")
        self._append_log("\n[Cookie] 正在在线验证登录态…\n")
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda p=proc: setattr(
                self,
                "_cookie_check_output",
                getattr(self, "_cookie_check_output", "") + bytes(p.readAllStandardOutput()).decode("utf-8", "replace"),
            )
        )
        proc.finished.connect(self._on_cookie_check_finished)
        proc.start(sys.executable, [str(script)])
        self._cookie_check_proc = proc

    def _on_cookie_check_finished(self, code: int, status) -> None:
        self._cookie_check_proc = None
        output = getattr(self, "_cookie_check_output", "")
        if "COOKIE_ONLINE_VALID" in output:
            text = "Cookie · 在线验证通过"
            state = "ok"
            self._append_log("[Cookie] 在线验证通过\n")
        else:
            text = "Cookie · 在线验证失败"
            state = "error"
            self._append_log("[Cookie] 在线验证失败；请重新登录/刷新\n")
        if hasattr(self, "_cookie_status_label"):
            self._cookie_status_label.setText(text)
            self._cookie_status_label.setProperty("status", state)
            self._cookie_status_label.setToolTip(
                "已通过 /user/self 在线验证" if state == "ok" else "在线验证失败；请登录/刷新 Cookie"
            )
            self._repolish(self._cookie_status_label)

    def _start_login(self) -> None:
        """打开可见浏览器扫码登录，保存新的 cookies.local.json。"""
        proc = getattr(self, "_login_proc", None)
        if proc is not None and proc.state() != QProcess.NotRunning:
            return
        script = PIPELINE_ROOT / "scripts" / "douyin_login.py"
        if not script.exists():
            QMessageBox.warning(self, "登录", f"找不到登录脚本：{script}")
            return
        self._append_log("\n[登录] 正在打开登录窗口，请用抖音 App 扫码…\n")
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda p=proc: self._append_log(bytes(p.readAllStandardOutput()).decode("utf-8", "replace"))
        )
        proc.finished.connect(self._on_login_finished)
        proc.start(sys.executable, [str(script)])
        self._login_proc = proc

    def _on_login_finished(self, code: int, status) -> None:
        self._login_proc = None
        self._check_cookie_status()
        self._append_log(f"[登录] 登录窗口已关闭（code={code}）\n")

    # ------------------------------------------------------------------
    # 失败重试
    # ------------------------------------------------------------------

    def _show_failed_dialog(self) -> None:
        """显示失败记录对话框，支持直接重试。"""
        import sqlite3

        db_path = PIPELINE_ROOT / "state" / "jobs.sqlite"
        if not db_path.exists():
            QMessageBox.information(self, "失败重试", "数据库不存在，还没有运行记录。")
            return

        try:
            conn = sqlite3.connect(str(db_path))
            rows = conn.execute(
                """
                SELECT aweme_id, title, error_message, updated_at
                FROM jobs
                WHERE status IN ('failed', 'failed_retryable', 'failed_download')
                  AND (status != 'failed_download' OR source_url != '')
                  AND (aweme_id IS NULL OR aweme_id = '' OR aweme_id NOT IN (
                      SELECT aweme_id FROM jobs WHERE status = 'kb_exported' AND aweme_id != ''
                  ))
                  AND NOT (status = 'failed_retryable' AND error_message LIKE 'stale %')
                ORDER BY updated_at DESC
                """
            ).fetchall()
            conn.close()
        except Exception as exc:
            QMessageBox.warning(self, "查询失败", str(exc))
            return

        if not rows:
            QMessageBox.information(self, "失败重试", "没有失败记录，一切正常！")
            return

        # Primer 风格：标题 + 说明 + 表格 + 明确主按钮
        dlg = QDialog(self)
        dlg.setWindowTitle("失败重试")
        dlg.resize(760, 480)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        title = QLabel("失败重试")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        header = QLabel(f"共 {len(rows)} 条失败记录。点「立即重试」会重置这些记录并重新处理。")
        header.setObjectName("Muted")
        header.setWordWrap(True)
        lay.addWidget(header)

        table = QTableWidget(len(rows), 4)
        table.setHorizontalHeaderLabels(["标题", "抖音 ID", "错误", "时间"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.verticalHeader().setVisible(False)
        table.setAccessibleName("失败记录")
        table_header = table.horizontalHeader()
        table_header.setSectionResizeMode(0, QHeaderView.Stretch)
        table_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table_header.setSectionResizeMode(2, QHeaderView.Stretch)
        table_header.setSectionResizeMode(3, QHeaderView.ResizeToContents)

        for r, row in enumerate(rows):
            aweme_id = row[0] or "未知"
            item_title = row[1] or "无标题"
            error = row[2] or "未知错误"
            updated = row[3] or ""
            title_item = QTableWidgetItem(str(item_title))
            title_item.setToolTip(str(item_title))
            error_item = QTableWidgetItem(str(error))
            error_item.setToolTip(str(error))
            for c, item in enumerate(
                (title_item, QTableWidgetItem(str(aweme_id)), error_item, QTableWidgetItem(str(updated)))
            ):
                table.setItem(r, c, item)
        lay.addWidget(table, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dlg.reject)
        footer.addWidget(close_btn)
        retry_btn = QPushButton("立即重试")
        retry_btn.setObjectName("Primary")
        retry_btn.setDefault(True)
        retry_btn.clicked.connect(dlg.accept)
        footer.addWidget(retry_btn)
        lay.addLayout(footer)

        if dlg.exec() != QDialog.Accepted:
            return

        # 如果有 worker 在跑，先停掉
        if self._worker is not None:
            QMessageBox.warning(self, "失败重试", "请先停止当前任务再重试。")
            return

        # 用 --retry-failed 启动
        if self._config_path is None:
            QMessageBox.warning(self, "失败重试", "请先选择配置文件。")
            return

        worker = PipelineWorker(self)
        worker.configure(
            config_path=str(self._config_path),
            urls=[],
            mode=self._mode_combo.currentData() or "like",
            retry_failed=True,
            use_edge_reuse=False,
        )
        worker.log_line.connect(self._append_log)
        worker.event.connect(self._on_event)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.error.connect(self._on_error_msg)

        self._worker = worker
        self._terminal_event_seen = False
        self._set_running(True)
        self._progress.setRange(0, 0)
        self._progress.setValue(0)
        self._phase_label.setText("重试失败记录")
        self._detail_label.setText(f"正在重置 {len(rows)} 条失败记录")

        worker.start()

    # ------------------------------------------------------------------
    # 关于对话框
    # ------------------------------------------------------------------

    def _show_about(self) -> None:
        """显示关于对话框。"""
        QMessageBox.about(
            self,
            "关于",
            f"<h3>抖音采集</h3>"
            f"<p>版本 v{__version__}</p>"
            f"<p>下载抖音视频 → 语音转写 → 自动写入知识库</p>"
            f"<hr>"
            f"<p>技术栈: PySide6 + faster-whisper + Playwright</p>"
            f"<p>配置文件: {self._config_path}</p>",
        )

    # ------------------------------------------------------------------
    # 窗口几何保存/恢复
    # ------------------------------------------------------------------

    def _restore_geometry(self) -> None:
        """从 QSettings 恢复窗口大小和位置。"""
        settings = QSettings("douyin-kb", "MainWindow")
        geo = settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        state = settings.value("windowState")
        if state:
            self.restoreState(state)
        splitter = getattr(self, "_workspace_splitter", None)
        if splitter:
            sizes = settings.value("primerSplitterSizes")
            if sizes:
                try:
                    splitter.setSizes([int(s) for s in sizes])
                except (TypeError, ValueError):
                    pass

    def _save_geometry(self) -> None:
        """保存窗口大小和位置到 QSettings。"""
        settings = QSettings("douyin-kb", "MainWindow")
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("windowState", self.saveState())
        splitter = getattr(self, "_workspace_splitter", None)
        if splitter:
            settings.setValue("primerSplitterSizes", splitter.sizes())

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:  # type: ignore[override]
        settings_page = getattr(self, "_settings_page", None)
        if settings_page is not None and settings_page.is_dirty():
            reply = QMessageBox.question(
                self,
                "设置未保存",
                "设置页有未保存的修改。关闭前是否保存？",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if reply == QMessageBox.Cancel:
                event.ignore()
                return
            if reply == QMessageBox.Save:
                settings_page._on_save()
                if settings_page.is_dirty():
                    event.ignore()
                    return
        if self._worker is not None:
            reply = QMessageBox.question(
                self,
                "任务运行中",
                "任务正在下载或转写，关闭会中断当前任务。确定关闭吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            self._worker.stop()
        self._save_geometry()
        super().closeEvent(event)
