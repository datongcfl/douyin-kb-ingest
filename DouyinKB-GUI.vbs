Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
WshShell.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.Environment("Process")("PYTHONIOENCODING") = "utf-8"
WshShell.Environment("Process")("PYTHONUTF8") = "1"
localAppData = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%")
pythonwPath = localAppData & "\Programs\Python\Python314\pythonw.exe"
If fso.FileExists(pythonwPath) Then
    WshShell.Run pythonwPath & " -m gui.app", 1, False
Else
    WshShell.Run "pythonw -m gui.app", 1, False
End If
