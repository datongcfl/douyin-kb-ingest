# 抖音采集 GUI · Primer 完整审计

- 版本：`v0.4.13`
- 日期：2026-11-30
- 审计对象：PySide6 GUI（主窗口、五个页签、设置页、Obsidian 面板、旧配置/失败重试对话框、主题层）
- 审计依据：GitHub Primer skill `ch01/02/05/06/07/08/10/11` + 新增 `ch14`（桌面审计）+ `cheatsheet.md` + `patterns.md`
- 审计方法：
  1. 静态代码检查（尺寸、颜色、可访问名称、快捷键、拖放、旧对话框）
  2. 控件树导出（可访问名称、目标尺寸、密码模式）
  3. WCAG 对比度计算（light/dark token）
  4. 运行时截图（浅色、深色、1280×860、1120×700）
  5. 数据一致性复现（设置页 vs 引擎卡保存冲突）
- 结论：**审计时共 30 项发现**：P0 ×1、P1 ×12、P2 ×13、P3 ×4。**A01–A13、B01–B13、C01–C04 均已处理并复验**；剩余 0 项，残余风险见下。

> 审计开始时未改业务代码；随后按 A01→A13→B01→B13→C01→C04 顺序修复，专项测试与主界面/设置页回归均通过。

## 0. 修复进度（2026-11-30 更新）

| ID | 问题 | 状态 | 验证 |
|---|---|---|---|
| A01 | 设置保存覆盖引擎选择 | 已修 | 8 项专项测试：否/是分支、reload、保存不覆盖 |
| A02 | API Key/Secret 明文 | 已修 | 5 个密钥字段 Password；显示/隐藏切换 |
| A03 | 假 Ctrl+Enter / 拖放 | 已修 | Ctrl+Enter 触发、.txt drop、helper 导入 |
| A04 | 链接/模式无标签、裸枚举 | 已修 | label+buddy+accessName；中文 label + data |
| A05 | 边框 1.43/1.55:1 | 已修 | border_control 3.5:1 / 3.77:1 |
| A06 | 16px/20px 目标 | 已修 | Checkbox 24px、Link 28px |
| A07 | 下拉无箭头 | 已修 | 明暗 chevron 截图可见 |
| A08 | 重新加载/取消重复 | 已修 | 移除重复入口；“放弃更改”语义明确 |
| A09 | 未保存离开无保护 | 已修 | 切页 No/Yes、关窗 Cancel/Discard/Save；12 项 |
| A10 | Obsidian 空表 | 已修 | 空表 Blankslate；目录未创建/无笔记两态；6 项 |
| A11 | 旧式失败重试 | 已修 | 标题/说明/四列表格/主按钮；9 项 + 截图 |
| A12 | 阶段只靠颜色 | 已修 | ○/●/✓/!；7 项 |
| A13 | 最小窗口高度 | 已修（目标场景） | 1120×700；2560×1440@200% 逻辑 1280×720 可容纳 |

### P2 / P3

| ID | 问题 | 状态 | 验证 |
|---|---|---|---|
| B01 | 原始枚举值 | 已修 | 中文显示 + raw data；模式/Caption 去 raw |
| B02 | Checkbox 重复标签 | 已修 | 7 个布尔项统一“启用” |
| B03 | List/Table/Log 无名 | 已修 | 设置分类/历史/日志/Obsidian 表 |
| B04 | Label 无 buddy | 已修 | 47 个字段全部 setBuddy |
| B05 | 状态无读屏播报 | 已修 | QAccessibleEvent；进度/错误/完成 |
| B06 | 无跨分类搜索 | 已修 | QCompleter 47 项，可跳分类 |
| B07 | 固定 px 风险 | 已修（主要风险） | URL 88–112、导航 180–220、提示词 76–120；模式仍固定 104 |
| B08 | 路径只能 tooltip | 已修 | 复制路径 / 打开目录 |
| B09 | 旧 ConfigDialog | 已修 | 兼容壳；主入口移除 |
| B10 | 快捷方式不可复现 | 已修 | install_shortcut.ps1 + README，实测 ICO/参数 |
| B11 | 版本/巡检/本地工具 | 已修 | 版本只留窗口标题；巡检改“定时任务：已关闭” |
| B12 | 禁用按钮无解释 | 已修 | 暂停/停止 tooltip |
| B13 | 导航下划线 2.15:1 | 已修 | 浅色 #bc4c00 → 4.73:1 |
| C01 | 装饰字形 | 已修 | 阶段箭头移除；历史改“已入库/失败”文字 |
| C02 | 结果 emoji | 已修 | 纯文本计数 |
| C03 | 阶段 11px | 已修 | 12px |
| C04 | 22px 图标/低信息 chip | 已修 | 24px；移除“本地工具” |

**剩余**：0 项。

**残余风险**：B07 模式下拉保留 104px 固定宽度以避免 1120 宽度下底栏溢出；A13 在 1920×1080@200%（逻辑 960×540）下仍需要 compact 布局。

最终回归：A01–A13 专项 75 项、B/C 专项 29 项；主界面 12/12；设置页 13/13；事件循环 `event_loop_exit 0`。

> A13 残余：1920×1080@200% 逻辑 960×540 仍小于 1120 最小宽度，需要 compact 布局。
> B07 残余：模式下拉固定 104px，长文案/更大字号需再做响应式换行。

---

## 1. 通过项

这些已经达到或接近 Primer 要求，不需要返工：

- **颜色 token**：`gui/` 内除 `theme.py` 外没有硬编码 hex/rgb（grep 结果为空）。
- **文字对比度**：正文/ muted / caption 在 light/dark 都 ≥ 5.7:1；primary 按钮文字 4.52:1（light）/ 4.63:1（dark），过 AA。
- **应用图标**：16–256 px PNG + ICO；窗口图标、桌面快捷方式图标已确认；AppUserModelID 已设置（任务栏图标未单独截图验收，见第 9 节）。
- **设置载体**：47 个字段已从 820×700 弹窗迁到独立设置页，左侧 9 个分类，显式保存 + 放弃更改，保存保留未知字段与类型（回归 13/13）。
- **导航层级**：五个页签、选中态有下划线 + 字重，不是单纯换色；1120×700 下底栏不溢出。
- **圆角**：核心控件统一 6px token；药丸 Counter、圆形状态点、2px 进度条、滚动条滑块为明确例外。
- **纯图标按钮**：主题切换、关闭 Banner 都有 `accessibleName` + tooltip；引擎卡有名称和 checked 状态。
- **设置字段**：每个字段都有 `accessibleName`；引擎 provider 显示“科大讯飞/本地 SenseVoice”，配置仍写规范值。
- **反馈**：停止前有具体确认；历史空状态/日志空状态有说明；剪贴板 Banner 可关闭、可一键填入。
- **验证**：`py_compile` 通过；主界面回归 12/12；设置页回归 13/13。

（审计截图含本机路径/账号信息，未纳入公开仓库）

---

## 2. P0 · 已修（审计时 P0）

### A01 · 设置页保存会覆盖引擎卡的选择（静默数据丢失）— 已修

- **位置**：`gui/primer_ui.py:1035`（引擎卡直接写配置）、`gui/settings_page.py:398`（设置页保存全部字段）、`gui/primer_ui.py:191`（切页不 reload）
- **问题**：同一个 `transcribe.provider` 有两套保存模型。引擎卡点击立即写 JSON；设置页是显式保存，且切页回来不重新加载。设置页持有旧快照，点“保存”会把刚切换的引擎覆盖回去。
- **复现**（临时配置，真实运行）：
  ```
  initial provider xfyun_asr
  after engine click local_sensevoice
  settings still shows xfyun_asr
  after settings save xfyun_asr max_items 25
  ```
- **规范**：ch10「保存模式页面级统一」「同页不混用」；ch14「Save model conflict」
- **建议**：
  - 选一个权威入口：要么引擎卡只导航到设置页，要么设置页保存前先 reload/检测冲突。
  - 加 dirty + revision 检查；快捷动作写配置后刷新设置页，或在保存时提示“配置已被其他页面修改”。
  - 修复前不要把这个版本当“可发布”。

---

## 3. P1 · 已修 12 项 / 待修 0 项

### A02 · API Key / Secret 全部明文显示 — 已修

- **位置**：`gui/settings_page.py:300`（QLineEdit 默认 Normal）；字段定义 `gui/config_dialog.py:63-85`
- **涉及**：`xfyun_api_key`、`xfyun_api_secret`、`tencent_secret_key`、`ali_api_key`、`llm.api_key`
- **规范**：ch11 表单/隐私；ch14 密钥掩码
- **建议**：`QLineEdit.EchoMode.Password` + 显式“显示/隐藏”按钮；不要写日志；保存后不清空。

### A03 · 承诺了 Ctrl+Enter 和拖入 .txt，但没有实现 — 已修

- **位置**：`gui/primer_ui.py:239` 占位符 `…（Ctrl + Enter 提交）`；全项目 `QShortcut/keyPressEvent` 为空；无 `setAcceptDrops/dragEnterEvent/dropEvent`
- **规范**：ch02「文案要真实」；ch11「键盘完整」
- **建议**：实现 Ctrl+Enter 提交与文件 drop；否则删掉这两句承诺。

### A04 · 链接输入框和模式下拉没有 Label / accessibleName — 已修

- **位置**：`gui/primer_ui.py:234-239`（QTextEdit 仅 placeholder）；`:255-258`（QComboBox 仅 tooltip）
- **问题**：placeholder 不是 label（ch11 明确反模式）；模式下拉读屏只读当前值，不知道字段名。
- **建议**：加可见“链接”“模式”标签，`setBuddy` + `setAccessibleName`；模式显示中文（见 B01）。

### A05 · 输入框边框对比度只有 1.43:1（light）/ 1.55:1（dark）— 已修

- **位置**：`gui/theme.py:26` `border #d1d9e0`；`:57` `border #30363d`
- **证据**：
  ```
  LIGHT border/bg 1.43:1
  DARK  border/bg 1.55:1
  ```
- **规范**：ch11 非文本对比 ≥ 3:1；ch02 边框是控件可辨认的底线
- **建议**：输入框/下拉/表格边界使用 ≥3:1 的边框 token（或更深背景差）；焦点环 accent 5.19:1 可保留。不要为了“淡”牺牲可辨认性。

### A06 · Checkbox 和文字链接触控目标小于 24×24 — 已修

- **证据**（控件树）：
  ```
  QCheckBox  size=784x16  text=存入 YAML
  QCheckBox  size=784x16  text=显示
  QPushButton#Link size=61x20 text=复制 MD
  QPushButton#Link size=34x20 text=清空
  QPushButton#Link size=60x20 text=重新加载
  ```
- **规范**：ch11 触控目标 ≥24×24
- **建议**：`QCheckBox { min-height: 24px; }`、Link 按钮 `min-height: 24px` + padding；整行可点。

### A07 · 下拉框没有可见箭头，看起来像只读文本框 — 已修

- **位置**：`gui/theme.py:232` 只设置 `QComboBox::drop-down { width:18px; }`，未画 `down-arrow`
- **证据**：`combo-no-arrow.png`（放大后右侧完全空白）
- **规范**：ch05 Select；ch11 控件可辨认
- **建议**：加 chevron（QSS image/SVG 或自绘），light/dark 都验证；不要只靠“能点开”来暗示。

### A08 · 设置页“重新加载”和“取消”做同一件事 — 已修

- **位置**：`gui/settings_page.py:199`（重新加载 → reload）、`:204`（取消 → `_on_cancel` → `reload`）
- **问题**：两个按钮效果相同；“取消”在页面语境里也不清楚是取消什么。
- **规范**：ch10 显式保存；ch14 设置页审计
- **建议**：只留一个“放弃更改”次要按钮 + “保存”主按钮；去掉“重新加载”。

### A09 · 设置页有未保存修改时，切页/关窗没有保护 — 已修

- **位置**：`gui/settings_page.py:379` 只改底部状态文字；`gui/primer_ui.py:191` 切页不检查；`gui/main_window.py:824 closeEvent` 只停 worker/存几何
- **规范**：ch10「未保存离开提醒」；ch14「未保存保护」
- **建议**：dirty 标记 + 切页/关闭确认；提供“放弃/继续编辑/保存”。

### A10 · Obsidian 空表没有 Blankslate — 已修

- **位置**：`gui/obsidian_panel.py:112-125` 只有 QTableView；空数据时是一张空白表
- **证据**：`obsidian-empty.png`
- **规范**：ch10 空状态 = 原因 + 一个下一步；ch07 Blankslate
- **建议**：空时显示“还没有归档笔记 / 下次入库会出现在这里”+“去工作台粘贴链接”；表头可隐藏。

### A11 · 失败重试仍是旧式对话框 — 已修

- **位置**：`gui/main_window.py:682-736`
- **证据**：`failed-retry.png`：QDialog + QListWidget + 四行纯文本 + 默认按钮
- **问题**：与新的设置页/主界面不是一套设计；列表不可排序/筛选，错误信息拥挤。
- **规范**：ch07 Dialog 契约；ch10 列表/空状态
- **建议**：改成 Primer 表格（标题/ID/错误/时间/行操作）或独立页；保留“立即重试”主按钮 + 关闭。

### A12 · 阶段状态只靠颜色区分 — 已修

- **位置**：`gui/theme.py:371-383`；`gui/primer_ui.py` 阶段标签文字固定
- **问题**：done/active/idle 仅颜色/字重变化，没有 ✓/●/文字状态；色觉障碍用户无法区分。
- **规范**：ch11「颜色不是唯一编码」
- **建议**：done 加 ✓，active 加 ● 或“进行中”，error 加 !；或增加状态文本。

### A13 · 最小窗口 1120×760，在 200% 缩放下可能放不下 — 已修（目标场景）

- **位置**：`gui/main_window.py:65`、`gui/primer_ui.py:85`
- **证据**：本机屏幕 2560×1440、DPR 1；200% 时可用逻辑高度约 720，小于最小高度 760；请求 1000×700 被强制为 1120×760。
- **规范**：ch11 200% 缩放不丢内容；ch02 窄屏换形态
- **建议**：降低最小高度/允许内容滚动/做 compact 布局；至少在 125% 和 200% 下验收。

---

## 4. P2 · 已修 13 项

### B01 · 主界面/设置页直接暴露内部枚举值 — 已修

- **位置**：`gui/primer_ui.py:256` `like/post/collect/video`；`gui/config_dialog.py` 的 `inline|subprocess`、`cpu|cuda|auto`、`autodialect|autominor`
- **规范**：ch02 文案清楚、同一概念同一叫法；ch14 文案审查
- **建议**：显示“喜欢/作品/收藏/单条链接”“内嵌（推荐）/外部进程”“CPU/GPU/自动”“普通话/自动方言”，原值放 `userData`。

### B02 · Checkbox 文字重复行标签 — 已修

- **位置**：`gui/settings_page.py` `BOOL_TEXTS`；例如标签“Cookie 存入 YAML 配置”+ checkbox“存入 YAML”，标签“显示警告”+“显示”，标签“允许本地兜底”+“允许”。
- **建议**：checkbox 只留“启用”或纯开关；完整语义放行标签/accessibleName。

### B03 · List/Table/Log 没有可访问名称 — 已修

- **证据**：`SettingsNav`、`HistoryList`、`Log`、`QTableView` 的 `accessibleName` 为空。
- **规范**：ch11 名称/角色；ch08 表格名称属于表。
- **建议**：`setAccessibleName("设置分类"/"最近入库任务"/"运行日志"/"Obsidian 归档笔记")`；表格再加关联标题。

### B04 · 设置字段 Label 没有 `setBuddy` — 已修

- **位置**：`gui/settings_page.py:248` 只创建 QLabel，未 `setBuddy(field)`。
- **影响**：字段有 accessibleName，读屏可读；但点击标签不会聚焦字段，关联弱。
- **建议**：`field_label.setBuddy(field)`；对包装容器取内部 QLineEdit/QComboBox。

### B05 · 进度/错误/保存状态没有读屏播报 — 已修

- **位置**：`gui/main_window.py:582 _on_progress`、`_on_event` 只改 QLabel 文本；没有 QAccessibleEvent/live region。
- **规范**：ch11 通知与消息必须可被读屏发现。
- **建议**：关键状态变化发 `QAccessibleEvent`（NameChanged/Alert）或提供可聚焦状态区。

### B06 · 设置页 47 个字段没有跨分类搜索/过滤 — 已修

- **位置**：`gui/settings_page.py` 只有左侧分类；没有搜索框。
- **规范**：ch10 搜索 vs 过滤；ch14 设置页审计
- **建议**：在分类上方加过滤框（按字段名/key 过滤），或明确“按分类查找”。

### B07 · 固定 px 尺寸在缩放/长文案下有裁切风险 — 已修

- **位置**：`gui/primer_ui.py:242` URL 88px、`:257` 模式 92px、`:359` 当前链接 640px；`gui/settings_page.py:153` 导航 196px、`:248-249` 标签 170–230px、`:295` 提示词 76px。
- **规范**：ch02 rem/缩放；ch11 200%
- **建议**：优先 `min-height`/size policy；长文本用省略 + 完整入口；200% 截图复验。

### B08 · 配置文件完整路径只能靠 tooltip — 已修

- **位置**：`gui/settings_page.py:338` 视觉只显示文件名，完整路径在 tooltip；键盘用户看不到。
- **规范**：ch11 截断必须可补救；ch08 title 对键盘不可用。
- **建议**：提供“复制路径/打开所在目录”按钮，或可展开的路径文本。

### B09 · 旧 `ConfigDialog` 仍是第二套配置实现 — 已修

- **位置**：`gui/config_dialog.py:106`；`gui/main_window.py:135` fallback 仍在。
- **问题**：`multiline` 在旧对话框退化为单行；provider 别名处理只做了一部分；字段/文案会与新设置页漂移。
- **规范**：ch14「同一设置只有一个入口」
- **建议**：删除旧对话框，或让它只做“跳转到设置页”的兼容壳。

### B10 · 桌面快捷方式图标不可由仓库复现 — 已修

- **现状**：`抖音采集-界面.lnk` 的图标是手工改的，仓库里没有安装脚本/文档。
- **规范**：ch14 应用外壳
- **建议**：加 `scripts/install_shortcut.ps1`（或 README 步骤），指向 `gui/assets/app_icon.ico`。

### B11 · 版本/“巡检关”/“本地工具”信息重复或偏术语 — 已修

- **位置**：窗口标题 `抖音采集 v0.4.13`（`main_window.py:60`）与页头版本 chip（`primer_ui.py:139`）；`巡检关` 为内部叫法。
- **规范**：ch01 Anything added dilutes；ch02 文案清楚
- **建议**：版本只留一处；改成“定时任务：已关闭/已启用”；“本地工具”如无信息量可删。

### B12 · 空闲时“暂停/停止”禁用但没有解释 — 已修

- **位置**：`gui/primer_ui.py` 初始化 `setEnabled(False)`；暂停有 tooltip，停止没有。
- **规范**：ch05「禁用是最后手段，必须解释」
- **建议**：停止补 tooltip/状态提示；或运行前隐藏，运行中显示。

### B13 · 浅色导航选中下划线对比度 2.15:1 — 已修

- **证据**：`nav_active #fd8c73` on `#f6f8fa` = 2.15:1。
- **规范**：ch11 非文本状态 ≥3:1。
- **建议**：加深下划线颜色，或保留下划线同时加粗/加前置标记（当前已有字重变化，但仍建议提高对比）。

---

## 5. P3 · 已修 4 项

### C01 · 装饰性字形可能被读屏读出 — 已修

- **位置**：阶段之间的 `›`、历史项的 `✓/✕` 都是 QLabel 文本。
- **建议**：装饰箭头用图标并设置隐藏/空名称；状态符号保留但有文字说明。

### C02 · 结果弹窗使用 emoji — 已修

- **位置**：`gui/main_window.py:670` `✅/❌/⏭️`
- **建议**：改成纯文本计数，或统一用应用内图标；避免跨平台字体差异。

### C03 · 阶段文字 11px 偏小 — 已修

- **位置**：`gui/theme.py:371` `QLabel#Stage font-size:11px`
- **建议**：至少 12px；在 200% 下复验。

### C04 · 页头图标 22px 不在 Octicon 16/24 网格；“本地工具”chip 信息量低 — 已修

- **位置**：`gui/primer_ui.py:126` 22×22；`:143` 本地工具
- **建议**：用 24px 或按 DPI 选 16/24；评估 chip 是否必要。

---

## 6. 按章节对照

| 章节 | 通过 | 未通过 |
|---|---|---|
| ch02 Foundations | 内容层级、字体、token 色 | 边框对比、原始枚举文案、版本重复 |
| ch05 Actions/Forms | 字段可访问名称、显式保存 | 下拉箭头、24px 目标、Label buddy、Checkbox 文案 |
| ch06 Navigation/Layout | 五页签、设置整页、1120 宽 | 200% 缩放最小高度 |
| ch07 Overlays/Feedback | 停止确认、剪贴板 Banner | 旧失败重试对话框、Obsidian 空状态 |
| ch08 Identity/Data | 历史计数、表头 | Table accessibleName、路径列密度 |
| ch10 Patterns | 设置页整页、显式保存 | 保存冲突、未保存保护、设置无搜索 |
| ch11 Accessibility | 图标按钮名称、文字对比 | 输入名称、24px、边框、缩放、状态播报 |
| ch14 Desktop | 图标/标题/设置页/快捷方式 | 下拉箭头、密钥掩码、旧 Dialog、快捷方式可复现 |

---

## 7. 修复顺序建议

**第一批（发布前必须）**

1. A01 保存冲突（P0）
2. A02 密钥掩码
3. A03 假快捷键/拖放
4. A04 URL/模式 Label + accessibleName
5. A05 边框对比
6. A06 24px 目标
7. A07 下拉箭头

**第二批（体验/无障碍）**

8. A08 去掉重复的重新加载/取消
9. A09 未保存保护
10. A10 Obsidian 空状态
11. A11 失败重试改版
12. A12 阶段状态加符号
13. A13 缩放/最小窗口

**第三批（清理/一致性）**

14. B01 原始枚举值
15. B02 Checkbox 文案
16. B03/B04 可访问名称/buddy
17. B09 删除旧 ConfigDialog
18. B10 快捷方式安装脚本
19. B11 版本/术语

---

## 8. Skill 优化（本次已落地）

### 发现的 skill 缺口

1. **Web/React 中心**：没有 PySide6/Qt 的控件映射、QSS 伪状态、ICO/AppUserModelID、QSettings、QAccessible。
2. **只有原则，没有审计清单**：`Anything added dilutes`、`Caption 只写格式` 都在，但没有“逐面检查表”，容易只换皮。
3. **没有文案审查项**：副标题、版本重复、路径展示、内部枚举值没有明确检查。
4. **没有“假承诺”检查**：Ctrl+Enter、拖放、下拉箭头这类“看起来有、实际没有”的控件。
5. **没有保存冲突模式**：快捷动作自动保存 vs 整页显式保存，互相覆盖。
6. **没有旧界面清理**：旧 Dialog/旧配置页作为第二套 UI 存活。
7. **没有桌面无障碍数字**：QCheckBox 16px、Link 20px、浅边框 1.43:1 这类 Qt 常见坑。

### 已修改 skill

- 新增 `chapters/ch14-desktop-audit.md`：PySide6/Qt 映射 + 五层审计流程 + A–F 清单 + 常见漏项。
- `SKILL.md`：
  - 章节数 13 → 14，索引加入 ch14
  - 如何使用加入“完整 UI 审计 / 桌面评审”
  - 核心原则加入第 7 条“审计先列表面”
  - 主题索引加入桌面/设置页/文案审查
  - 范围说明明确 ch14 是本地补充，不是 primer.style 原文
- `cheatsheet.md`：
  - 新增“设置页审计 5 问”“桌面 UI 审计 10 分钟版”“文案审查 5 条”“桌面端立刻停手”
- `patterns.md`：
  - 新增 Settings surface selection、Save model conflict、Copy audit、Desktop shell audit

### 还可以继续优化

- 增加一份可直接执行的 Qt 审计脚本模板（导出控件树/名称/尺寸/密码模式/对比度）。
- 增加 NVDA/Narrator 实机检查清单（当前只做了程序化名称检查）。
- 增加 200% 缩放的截图流程（当前是几何计算 + 1120 宽度截图）。
- 把“审计报告模板”（ID/严重度/章节/证据/建议）做成独立文件。

---

## 9. 审计限制

- 没有运行 NVDA/Narrator 实机读屏；可访问名称来自 Qt 控件树与代码检查，不等同于完整 AT 验收。
- 任务栏图标未单独截图验收；窗口图标和快捷方式图标已确认。
- 200% 缩放是几何计算 + 1120 宽截图，没有在 200% DPI 下逐页截图（当前屏幕 DPR=1）。
- 失败重试对话框只截了一张有 1 条失败记录的图；空状态/多行状态未逐一截图。
- 下拉箭头缺失通过放大截图确认；不同 Windows 主题下原生绘制可能有差异。
- 审计时未改业务代码；后续修复与验证见第 0 节。

---

## 10. 证据附件

截图里包含本机绝对路径、抖音账号/主页链接等信息，已从公开仓库移除；如需复核，请在本地 `docs/audit-assets/` 查看，或使用脱敏后的重新截图。

### 对比度原始数据

```
LIGHT
body fg/bg               15.80:1
muted/bg                  6.11:1
accent/bg                 5.19:1
success/bg                5.08:1
danger/bg                 5.24:1
border/bg                 1.43:1   ← 非文本不达标
primary_fg/primary        4.52:1
nav_active/muted          2.15:1   ← 选中下划线不达标

DARK
body fg/bg               16.02:1
muted/bg                  6.50:1
accent/bg                 6.11:1
success/bg                7.45:1
danger/bg                 5.65:1
border/bg                 1.55:1   ← 非文本不达标
primary_fg/primary        4.63:1
nav_active/muted          6.83:1
```
