param(
    [string]$Pythonw = "",
    [string]$ShortcutPath = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Pythonw) {
    $preferred = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\pythonw.exe"
    if (Test-Path $preferred) {
        $Pythonw = $preferred
    } else {
        $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
        if ($cmd) { $Pythonw = $cmd.Source }
    }
}
if (-not $Pythonw -or -not (Test-Path $Pythonw)) {
    throw "找不到 pythonw.exe。请用 -Pythonw 指定 Python 安装目录下的 pythonw.exe。"
}
if (-not $ShortcutPath) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $ShortcutPath = Join-Path $desktop "抖音采集.lnk"
}
$icon = Join-Path $root "gui\assets\app_icon.ico"
if (-not (Test-Path $icon)) {
    throw "找不到图标：$icon"
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($ShortcutPath)
$shortcut.TargetPath = $Pythonw
$shortcut.Arguments = "-m gui.app"
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = "抖音采集"
$shortcut.Save()

Write-Host "快捷方式已创建：$ShortcutPath"
Write-Host "目标：$Pythonw -m gui.app"
Write-Host "工作目录：$root"
Write-Host "图标：$icon"
