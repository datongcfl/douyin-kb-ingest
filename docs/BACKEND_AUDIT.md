# 抖音采集后端 · 架构与工程审计报告 (Backend Audit)

- 对应版本：`douyin-kb-ingest v0.4.13+`
- 审计范围：`gui/pipeline_worker.py`、`scripts/`（共 6,334 行）、`douyin_scheduled_run.py`（438 行）、`tests/`
- 审计目的：对标前端的 `UI-Primer-Audit-2026-11-30.md`，为中间层与后端建立**可核对的架构图、状态机契约、可靠性门禁与重构路线**。

---

## 1. 系统分层与数据流向

```text
[PySide6 GUI] (gui/main_window.py + primer_ui.py)
      │  启动子进程 & 读取 stdout JSON 事件流
      ▼
[PipelineWorker] (gui/pipeline_worker.py)
      │  python -m scripts.douyin_kb_worker --config ...
      ▼
[核心调度与落库] (scripts/douyin_kb_worker.py · 2,669 行)
      ├── 1. 预检与 Cookie：preflight.py / douyin_login.py / cookies.local.json
      ├── 2. 链接解析与下载：douyin_dl_inline.py / utils.py
      ├── 3. 语音转录：transcribers/ (base.py + 讯飞 / 腾讯 / 阿里 / 本地 SenseVoice)
      ├── 4. LLM 加工：kb_processor.py (DeepSeek / Claude / Ollama)
      ├── 5. Obsidian 归档：write_obsidian_note() -> YAML + Markdown
      └── 6. 状态持久化：SQLite (jobs.sqlite)
```

---

## 2. 任务状态机与幂等契约

`jobs` 表以 `media_path UNIQUE` 为主键锚点，配合 `aweme_id` 做二次去重：

```text
[未入库] ──▶ processing ──▶ exported (写入 Obsidian 成功，可触发媒体清理)
                 │
                 ├──▶ failed   (下载/转录/写入任一步异常，保留 error_message)
                 └──▶ skipped  (无语音/纯图文 _is_no_video_content)
```

* **僵尸任务恢复**：`mark_stale_processing_jobs(max_age_seconds=1800)` 自动将超过 30 分钟卡死的 `processing` 任务回收为 `failed`。
* **失败重试**：`reset_failed_jobs()` 收集失败记录的 `source_url` 并在 `--retry-failed` 时重新入队；已 `exported` 的 `aweme_id` 通过 `db_is_aweme_exported()` 跳过，保证重跑幂等。

---

## 3. 已达标项（做得扎实的地方）

* **进程隔离清晰**：GUI 与后端通过 `PipelineWorker` 子进程 + JSON 事件流解耦，界面不会因下载或模型推理卡死，也不直接操作 SQLite。
* **多引擎抽象规范**：`scripts/transcribers/base.py` 定义了统一的 `Transcriber` 抽象基类、`TranscriptResult` 数据类与 `TranscriberFactory` 工厂，云端引擎接入结构清晰。
* **Cookie 与密钥安全意识**：`scrub_cookie_block()` 与 `_restrict_file_permissions()` 将登录态剥离到独立 `cookies.local.json`，`_warn_plaintext_keys()` 对明文密钥发出告警。
* **文件读写编码一致**：全量 AST 扫描确认 `scripts/` 与 `douyin_scheduled_run.py` 中所有 `open()`、`read_text()`、`write_text()` 均显式指定了 UTF-8 编码，且无裸 `except:` 与 `shell=True`。

---

## 4. 审计发现与风险清单

| 编号 | 级别 | 问题位置 | 现象与风险 | 状态 / 建议 |
|---|---|---|---|---|
| **BE-01** | **P1** | `scripts/preflight.py:60`<br>`scripts/transcribers/base.py:116`<br>`scripts/transcribers/local_sensevoice.py:157` | `subprocess.run(..., text=True)` 未显式指定 `encoding="utf-8", errors="replace"`，且部分缺少 `timeout=`；Windows GBK 环境下遇到中文路径或长音频易报 `UnicodeDecodeError` 或卡死 | **已修复**（已补全编码、容错与超时，并纳入回归测试） |
| **BE-02** | **P1** | `scripts/douyin_kb_worker.py` (2,669 行) | 单体巨型文件，同时承担配置、SQLite、Cookie 迁移、下载、音频切片、推理、Obsidian 写笔记和 CLI 入口 8 类职责，后期改动牵一发动全身 | **待拆分**：建议按 `db_store.py`、`cookie_store.py`、`note_writer.py` 拆出 |
| **BE-03** | **P1** | `scripts/douyin_kb_worker.py` L1580–1927 vs `scripts/transcribers/local_sensevoice.py` | 本地 SenseVoice/Whisper 存在两套并行实现，参数变更或清理 tag 逻辑容易出现行为分叉 | **待收敛**：统一由 `TranscriberFactory` 调度，移除 worker 内重复推理代码 |
| **BE-04** | **P2** | `scripts/douyin_kb_worker.py:64` (`load_config`) | 缺乏集中式配置 Schema 校验（目前依赖各处 `.get(...) or {}` 兜底），配置字段拼写错误或类型不对时直到运行中途才暴露 | **待补齐**：启动阶段增加 `validate_config(cfg)` 明确报错 |
| **BE-05** | **P2** | `tests/` | 核心链路如 `write_obsidian_note()`、`kb_processor.process_transcript()`、`db_is_aweme_exported()` 与定时日报解析缺少单元测试保护 | **部分补齐**：已新增 `test_ui_and_backend_hardening.py`，主链路测试待扩充 |

---

## 5. 后续工程演进建议（最小投入高收益）

1. **先补主链路测试再拆分**：在动 `douyin_kb_worker.py` 之前，先给 `write_obsidian_note()` 和 `db_upsert()` / `db_is_aweme_exported()` 补 5–8 个单元测试作为安全网。
2. **收敛 `douyin_kb_worker.py`**：优先把 SQLite 操作（L158–347）和 Obsidian 笔记生成（L1928–2076）抽成独立模块，把主文件压到 1,000 行以内。
3. **固定 CI / 本地提交门禁**：每次提交前运行 `pytest -q`，确保前端 3 页签结构测试与后端子进程/重试测试全部通过后再打标签发布。
