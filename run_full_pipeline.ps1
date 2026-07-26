# 抖音知识库全自动采集 + 蒸馏 一键启动脚本
# 用法：双击 run_full_pipeline.bat 或放到 Windows 启动目录
# 开机自动运行本脚本，完成 采集→转写→LLM加工→入库→扫描→自动晋升 全流程

param(
    [switch]$SkipDownload,
    [switch]$SkipTranscribe,
    [string]$Config
)

$ErrorActionPreference = "Continue"

# 强制 UTF-8：解决 Windows 中文控制台乱码
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 >$null 2>&1

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$WorkerScript = Join-Path $Root "scripts\douyin_kb_worker.py"
$ConfigPath = if ($Config) { $Config } else { Join-Path $Root "config\kb_ingest.json" }
$ScheduledRun = "D:\福昶工作目录\知识库\90_元信息\kb_scheduled_run.py"

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  抖音知识库全自动管线 v0.5" -ForegroundColor Cyan
Write-Host "  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan

# ── 步骤 1: 抖音采集 → 转录 → LLM 加工 → 入库 ──
Write-Host "`n[1/3] Douyin Collect + Transcribe + LLM + Export..." -ForegroundColor Yellow

$WorkerArgs = @("--config", $ConfigPath, "--auto")
if ($SkipDownload) { $WorkerArgs += "--skip-download" }
if ($SkipTranscribe) { $WorkerArgs += "--skip-transcribe" }

Set-Location $Root
$exitCode = 0
$collectOutput = ""
try {
    $collectOutput = & python $WorkerScript @WorkerArgs 2>&1 | Out-String
    $exitCode = $LASTEXITCODE
} catch {
    Write-Host "[Collect] Error: $_" -ForegroundColor Red
    $exitCode = 1
}

if ($exitCode -ne 0) {
    Write-Host "[Collect] Exit code $exitCode, continue..." -ForegroundColor DarkYellow
}

# ── 步骤 2: 知识库扫描 ──
Write-Host "`n[2/3] Inbox Scan..." -ForegroundColor Yellow
try {
    $null = & python $ScheduledRun --mode scan 2>&1
    Write-Host "[Scan] Done" -ForegroundColor Green
} catch {
    Write-Host "[Scan] Error: $_" -ForegroundColor Red
}

# ── 步骤 3: 规则化自动晋升 ──
Write-Host "`n[3/3] Auto-Promote..." -ForegroundColor Yellow
try {
    $promoteOutput = & python $ScheduledRun --mode promote 2>&1 | Out-String
    Write-Host "[Promote] Done" -ForegroundColor Green
} catch {
    Write-Host "[Promote] Error: $_" -ForegroundColor Red
}

# ── 汇总（纯 ASCII，绝不乱码）──
$logDir = Join-Path $Root "logs"
$todayLog = Join-Path $logDir "$(Get-Date -Format 'yyyy-MM-dd')-run.log"
$statusFile = Join-Path $Root "last_run_status.txt"
$now = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'

$summary = @"
========================================
DouyinKB Pipeline Finished
Time: $now
========================================
Log: $todayLog
Status: $statusFile
========================================
"@

Write-Host "`n$summary" -ForegroundColor Cyan

# 写结果文件（方便任何时候查看）
$collectSummary = "no output"
if ($collectOutput) {
    $lines = $collectOutput -split "`n" | Select-Object -Last 10
    $collectSummary = ($lines -join "`n")
}
@"
DouyinKB Last Run: $now
Exit Code: $exitCode
---
$collectSummary
"@ | Out-File -FilePath $statusFile -Encoding UTF8

if (Test-Path $todayLog) {
    Write-Host "Log: $todayLog" -ForegroundColor Gray
}
Write-Host "Result: $statusFile" -ForegroundColor Gray
}

# 知识库侧的日志
$kbLog = "D:\福昶工作目录\知识库\90_元信息\auto_promote.log"
if (Test-Path $kbLog) {
    Write-Host "蒸馏日志: $kbLog" -ForegroundColor Gray
}
