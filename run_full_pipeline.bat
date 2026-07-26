@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"

echo.
echo ============================================
echo   抖音知识库全自动管线
echo   采集 - 转录 - LLM加工 - 入库 - 蒸馏
echo ============================================
echo.

REM 检查 Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python
    pause
    exit /b 1
)

REM Cookie 过期时会自动弹浏览器让你扫码登录
echo [提示] Cookie 过期时会弹出浏览器让你扫码登录
echo.

powershell -ExecutionPolicy Bypass -File "%~dp0run_full_pipeline.ps1" %*

echo.
echo 完成。窗口将在 10 秒后关闭...
timeout /t 10 >nul
