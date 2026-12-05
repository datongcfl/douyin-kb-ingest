# 抖音采集（douyin-kb-ingest）

将抖音视频自动下载、转录、归档到知识库的本地工具。支持 GUI 桌面快捷方式启动和命令行运行。

## 系统架构

```text
抖音采集/
├── video_kb_pipeline/          # CLI 手动采集脚本（早期版本，仍可用）
│   ├── douyin_collect.py       #   单条视频采集（需 --cdn-url）
│   ├── batch_process.py        #   批量并行处理
│   ├── douyin_process.py       #   归档文件结构化加工
│   └── models/base/            #   Whisper 模型文件
│
└── douyin_kb_ingest/           # GUI 批量入库工具（主要使用）
    ├── run_gui.bat             #   GUI 启动入口（桌面快捷方式指向这里）
    ├── run_douyin_kb.bat       #   命令行启动入口
    ├── run_douyin_kb.ps1       #   PowerShell 启动脚本
    ├── VERSION
    ├── config/
    │   ├── kb_ingest.json      #   主配置文件（编辑这个）
    │   ├── douyin_like.yml     #   下载器配置（自动生成，勿手改）
    │   └── dy_downloader.db    #   下载器去重数据库
    ├── scripts/
    │   ├── douyin_kb_worker.py #   主工作流（下载→转码→转录→归档）
    │   └── douyin_dl_inline.py #   内嵌 Playwright 下载器
    ├── gui/
    │   ├── app.py              #   GUI 入口
    │   ├── main_window.py      #   主窗口
    │   ├── primer_ui.py        #   Primer 风格界面外壳
    │   ├── theme.py            #   Primer 主题令牌与 QSS
    │   ├── settings_page.py    #   Primer 设置页（分类 + 表单）
    │   ├── assets/             #   应用图标（SVG / PNG / ICO）
    │   ├── config_dialog.py    #   旧版配置对话框（兼容保留）
    │   ├── pipeline_worker.py  #   后台任务线程
    │   └── obsidian_panel.py   #   Obsidian 面板
    ├── input/
    │   └── manual_urls.txt     #   手动提交视频链接（一行一个）
    ├── downloaded/             #   下载的视频文件（临时，归档后清理）
    ├── logs/                   #   日志
    ├── state/                  #   任务状态数据库
    └── _tools/
        ├── ffmpeg.exe          #   音视频转码
        └── ffprobe.exe
```

## 目标流程

```text
启动（桌面快捷方式 或 run_douyin_kb.ps1）
  -> 读取 input/manual_urls.txt 或 config 中的 target_url
  -> 内嵌 Playwright 下载器打开抖音页面
  -> 拦截 aweme/detail API 获取视频 CDN 直链
  -> 下载 MP4 到 downloaded/
  -> 多引擎转写（云端 xfyun/tencent/ali 优先，失败自动降级本地 SenseVoice）
  -> LLM 加工（DeepSeek：纠错/结构化/判断/行动项/标签）
  -> 生成 Markdown 到 知识库\01_Inbox\抖音采集\
  -> 写入 logs 和 state\jobs.sqlite
  -> 清理临时下载文件
```

## 快速开始

### 方式一：桌面快捷方式（推荐）

双击桌面上的「抖音采集-界面」快捷方式，GUI 界面中操作。

界面分为三个页签：工作台（粘贴链接、开始入库、最近任务与笔记预览）、运行与日志（定时巡检、运行日志和工具入口）、设置（分类配置，显式保存，包含转录引擎与 Obsidian 路径）。右上角状态徽章可点击：引擎进入设置中的转写配置，Cookie/定时任务进入运行与日志；旁边可切换深浅主题。

体检默认做快速离线检查；在体检窗口勾选“在线验证 Cookie”再点“重新体检”，会访问 `/user/self` 验证登录态。模型按钮在模型完整时会直接跳过下载。检查 Cookie 按钮执行在线验证。

### 方式二：命令行

```powershell
cd <项目目录>
.\run_douyin_kb.ps1
```

## 配置

主配置文件：`config\kb_ingest.json`

重点字段：

| 字段 | 说明 |
|------|------|
| `downloader.downloader_mode` | `inline` = 使用内嵌 Playwright 下载器 |
| `downloader.target_url` | 抖音主页链接（喜欢列表用真实 `/user/{sec_uid}`） |
| `downloader.mode` | `like` = 喜欢列表，`collect` = 收藏夹 |
| `downloader.max_items` | 每次最多处理数量（0 = 不限） |
| `downloader.manual_urls_path` | 手动链接文件路径 |
| `downloader.proxy` | 代理（如 `http://127.0.0.1:7890`，空 = 不用代理） |
| `transcribe.provider` | 主转写引擎（`xfyun`/`tencent`/`ali`/`local_sensevoice`） |
| `transcribe.fallback_provider` | 失败时兜底引擎（`local_sensevoice` = 本地 SenseVoice，适合短视频） |
| `transcribe.allow_local_fallback` | 是否允许本地重模型兜底（`true` 启用） |
| `knowledge_base.inbox_dir` | 归档目录 |

## Cookie 机制

Cookie 存储位置：`config\cookies.json`（需自行配置，不进版本控制）

这是一个完整的 Cookie JSON 文件，包含 `sessionid`、`msToken`、`ttwid` 等字段。内嵌下载器启动时从此文件加载 Cookie 注入 Playwright 浏览器上下文。

Cookie 失效时需要重新登录获取：

```powershell
.\run_douyin_kb.ps1 -Login
```

> 注意：`douyin_like.yml` 中的 cookies 字段已废弃，实际 Cookie 从上述 JSON 文件加载。

## 手动提交链接

在 `input\manual_urls.txt` 中一行一个视频链接：

```
https://www.douyin.com/video/7577697016496162939
https://v.douyin.com/xxxxxx
```

程序会**同时处理"手动链接"和"喜欢列表（target_url）"**（自动去重，不会重复采集）；命令行临时用 `--url` 指定时优先级最高。

## 密钥管理（重要）

转写/LLM 的 API 密钥**不写在配置文件里**，而是存放在 **Windows 用户环境变量**中（更安全，所有启动方式都生效）：

```
XFYUN_APP_ID / XFYUN_API_KEY / XFYUN_API_SECRET   讯飞转写
TENCENT_SECRET_ID / TENCENT_SECRET_KEY            腾讯转写
DASHSCOPE_API_KEY                                 阿里转写
DEEPSEEK_API_KEY                                  DeepSeek 加工
```

> 用 `setx 变量名 "值"` 设置（设置后需新开终端/重启程序才生效）。`config\kb_ingest.json` 中对应字段留空即可，代码会自动读环境变量。

### 自定义 OpenAI 兼容模型

设置 → LLM 加工 → LLM 后端选 **OpenAI 兼容 / 自定义**，填写：

- **API 地址**：例如 `https://your-gateway.example.com/v1`
- **模型名**：网关要求的模型 ID，例如 `qwen-plus`、`kimi-k2` 或自建模型名
- **API Key**：网关密钥；也可以填 **API Key 环境变量** 名，从环境变量读取

程序按 OpenAI 兼容协议请求：

```text
POST {API 地址}/chat/completions
Authorization: Bearer {API Key}
```

适用于 OpenAI 兼容网关、Qwen/Kimi/Gemini 兼容代理、自建 vLLM/Ollama 网关等。
不支持非 Bearer 鉴权、非 `/chat/completions` 协议的私有接口；这类需要单独适配。

## 命令行参数

```powershell
.\run_douyin_kb.ps1                    # 正常运行
.\run_douyin_kb.ps1 -Login             # 扫码登录刷新 Cookie
.\run_douyin_kb.ps1 -SkipDownload      # 只处理已下载文件
.\run_douyin_kb.ps1 -SkipTranscribe    # 只下载不转录
.\run_douyin_kb.ps1 -OnlyInit          # 只初始化配置
.\run_douyin_kb.ps1 -ResolveProfileUrl "URL"  # 解析真实主页地址
```

## 自动采集（无人值守）

`douyin_scheduled_run.py` 是定时调度器，配合 Windows 计划任务实现"每天自动采集"：

```powershell
python douyin_scheduled_run.py --install     # 注册"登录触发"任务（推荐）
python douyin_scheduled_run.py               # 手动跑一次（每天最多一次，幂等）
python douyin_scheduled_run.py --force       # 强制跑（忽略每日幂等）
python douyin_scheduled_run.py --uninstall   # 删除任务
```

- **登录即触发**：每次登录电脑自动检查，今天采集过就不重复——不定时开机也适用。
- **完整链路**：Cookie 预检 → 采集（手动+喜欢）→ 联动知识库扫描/晋升/打扫/备份 → 本系统版本备份。
- **登录态失效不傻等**：Cookie 过期时记录标记 + 弹 Windows 通知，跳过本次（你看到通知后扫码登录一次即可恢复），不会卡死任务。
- **风控保护**：连续下载失败会疑似风控，自动停止本次并通知，避免加重封禁。

## 日志位置

```text
logs\YYYY-MM-DD-run.log       人看的日志
logs\YYYY-MM-DD-events.jsonl  机器可读事件
state\jobs.sqlite             任务状态、去重、失败原因
```

## 环境要求

- Python 3.14（含 `funasr` + `torch`（本地 SenseVoice 转写兜底）及云转写依赖）
- Playwright Chromium（`python -m playwright install chromium`）
- ffmpeg（已内置在 `_tools/` 目录）
- SenseVoice 模型（首次本地转写时自动下载到 `~/.cache/modelscope`，约 900MB）

## 已知问题与修复记录

- **Headless 占位视频**：抖音检测到 headless 浏览器时返回占位视频（`uuu_265.mp4`）。已通过拦截 `aweme/v1/web/aweme/detail` API 获取真实 CDN 直链解决。
- **GBK 编码崩溃**：Windows 终端默认 GBK 编码导致转录阶段 `tuple index out of range`。`run_douyin_kb.ps1` 已设置 `PYTHONIOENCODING=utf-8`。
- **`.pyc` 缓存**：修改源码后需清理 `scripts/__pycache__/` 下的 `.pyc` 文件，否则 Python 3.11 可能加载旧代码。

## 启动时的链接与剪贴板

- 启动不再自动把 `input/manual_urls.txt` 回填到输入框，输入框默认是空的。
- 剪贴板里已有的旧链接不会在启动时弹出 Banner；只有应用启动后新复制抖音链接才提示。
- 关闭一次剪贴板提示后，同一链接不会反复弹出；换新链接仍会提示。
- `manual_urls.txt` 仍会在开始任务时写入，供定时/脚本流程使用，不用于恢复输入框。

## 登录态

- 启动时检查 `%APPDATA%\douyin_kb_ingest\cookies.local.json`，显示“Cookie · 已保存（客户端到期日）/ 缺失”。客户端到期日不等于服务端失效，实际以任务请求为准。
- 过期或缺失时，到“定时与日志”页点 **登录/刷新**，用抖音 App 扫码一次；Cookie 会写回上述文件。
- GUI 任务默认使用保存的 Cookie（`use_edge_reuse=False`），不再依赖 Edge 关闭或复制 profile。
- 如果要从 Edge 同步，建议先关闭 Edge 让 Cookies 解锁，或在 Edge 启动参数中开启 CDP；日常使用应用内扫码更稳。

## Agent / CLI

不需要 GUI 时，用稳定的 JSON 入口：

```powershell
# 离线体检（不访问网络，不输出 Cookie/密钥）
python scripts\douyin_agent.py doctor --config config\kb_ingest.json

# 查看任务库状态
python scripts\douyin_agent.py status --config config\kb_ingest.json

# 运行一次；最终输出 JSON，包含 run_id、final_event、events
python scripts\douyin_agent.py run --config config\kb_ingest.json --url "https://v.douyin.com/..." --timeout 1800
```

`doctor` 返回 `checks[]`（`id/label/status/detail/fix`），状态为 `ok/warn/error`；有 error 时退出码为 1。

### GUI 体检与模型

- “定时与日志”页有 **体检** 按钮，显示配置、依赖、Cookie、模型、密钥、目录的检查结果。
- **模型** 按钮在后台下载/加载本地 SenseVoice（约 936MB），进度写入运行日志；下载期间不要关闭窗口。
- 空转写会标记为 `no_speech`（未检测到人声/可能只有 BGM），不会混在普通失败重试里。

### 小豆 / MCP 知识库插件

小豆是闭源 App，不能直接改安装包。公开资料提到它支持第三方 MCP/连接器；如果 App 里有“MCP/连接器”入口，可直接接本地知识库服务：

```powershell
# stdio（本机 agent 用）
python scripts\kb_mcp_server.py --config config\kb_ingest.json

# SSE / HTTP（小豆连接器用；只绑本机，别直接暴露公网）
python scripts\kb_mcp_server.py --config config\kb_ingest.json --transport sse --host 127.0.0.1 --port 8765
```

连接地址：`http://127.0.0.1:8765/sse`

提供的 MCP 工具：

- `kb_doctor`：运行前体检
- `kb_status`：任务状态
- `kb_search`：搜索 Obsidian Inbox
- `kb_get`：读取笔记
- `kb_save`：保存小豆分析（标题/正文/标签/来源/点赞等 metrics），按 `source_id` 去重
- `kb_ingest_douyin`：调用现有采集 agent 跑链接

安全性：当前 MCP Server 没有内置鉴权，**只应绑定 127.0.0.1**。手机小豆要连接时，优先用同一台电脑的本地网络 + SSH/VPN 隧道；不要把 8765 直接映射到公网。

如果小豆 App 没有 MCP 入口，就不能往里“装插件”；替代方案是把小豆导出的文本/JSON 通过 `kb_save` 或 `python scripts\douyin_agent.py` 导入。

## 桌面快捷方式

仓库自带安装脚本，图标固定指向 `gui/assets/app_icon.ico`，工作目录指向仓库根目录：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_shortcut.ps1
```

默认在桌面创建 `抖音采集.lnk`，目标为 `pythonw.exe -m gui.app`。需要指定 Python 或快捷方式路径时：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_shortcut.ps1 `
  -Pythonw "C:\Path\To\pythonw.exe" `
  -ShortcutPath "C:\Users\你\Desktop\抖音采集-界面.lnk"
```

## 注意

- 不建议把下载目录直接放进 Obsidian Vault。Vault 只接收最终 Markdown。
- 抖音页面和接口会变化，失败时优先看 `logs`，不要盲目重复全量下载。
- `douyin_like.yml` 由程序自动生成，请勿手动编辑——改 `kb_ingest.json` 即可。
