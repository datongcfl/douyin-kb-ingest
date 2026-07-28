@echo off
chcp 65001 >nul 2>&1
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
cd /d "D:\福昶工作目录\抖音采集\douyin_kb_ingest"
python douyin_scheduled_run.py --force
pause
