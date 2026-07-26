param(
    [switch]$Login,
    [switch]$SkipDownload,
    [switch]$SkipTranscribe,
    [switch]$OnlyInit,
    [string]$ResolveProfileUrl
)

# 修复 Windows 终端 GBK 编码导致 rich 库崩溃的问题
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Config = Join-Path $Root "config\kb_ingest.json"
$Worker = Join-Path $Root "scripts\douyin_kb_worker.py"

$ArgsList = @("--config", $Config)
if ($Login) { $ArgsList += "--login" }
if ($SkipDownload) { $ArgsList += "--skip-download" }
if ($SkipTranscribe) { $ArgsList += "--skip-transcribe" }
if ($OnlyInit) { $ArgsList += "--only-init" }
if ($ResolveProfileUrl) { $ArgsList += @("--resolve-profile-url", $ResolveProfileUrl) }

Set-Location $Root
python $Worker @ArgsList
exit $LASTEXITCODE
