@echo off
chcp 65001 >nul 2>&1

cd /d "%~dp0"

set FOUND=0
python -c "import PySide6" >nul 2>&1 && set FOUND=1

if "%FOUND%"=="0" (
    echo [run_gui] PySide6 not found, installing...
    pip install PySide6 >gui_install.log 2>&1
    if errorlevel 1 (
        echo [run_gui] Install failed, see gui_install.log
        pause
        exit /b 1
    )
)

start "" /b pythonw -m gui.app %*
exit
