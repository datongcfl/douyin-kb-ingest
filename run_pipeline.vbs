Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "python ""D:\福昶工作目录\抖音采集\douyin_kb_ingest\scripts\kb_full_pipeline.py"" --config ""D:\福昶工作目录\抖音采集\douyin_kb_ingest\config\kb_ingest.json""", 0, False
Set WshShell = Nothing