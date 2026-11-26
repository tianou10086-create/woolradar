Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
CurrentDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = CurrentDir

Dim candidates(3)
candidates(0) = WshShell.ExpandEnvironmentStrings("%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\pythonw.exe")
candidates(1) = WshShell.ExpandEnvironmentStrings("%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe")
candidates(2) = WshShell.ExpandEnvironmentStrings("%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe")
candidates(3) = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe")

Dim pyExe
pyExe = "pythonw"
For Each c In candidates
    If fso.FileExists(c) Then
        pyExe = c
        Exit For
    End If
Next

WshShell.Run """" & pyExe & """ main.py --lan --tray --no-browser", 0, False
