Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
ScriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
config = fso.BuildPath(ScriptDir, "config\kb_ingest.json")
pipeline = fso.BuildPath(ScriptDir, "scripts\kb_full_pipeline.py")
WshShell.Run "python """ & pipeline & """ --config """ & config & """", 0, False
Set WshShell = Nothing