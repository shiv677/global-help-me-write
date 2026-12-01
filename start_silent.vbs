Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = dir
pyw = fso.BuildPath(dir, ".venv\Scripts\pythonw.exe")
app = fso.BuildPath(dir, "app.py")
If Not fso.FileExists(pyw) Then
    MsgBox "Missing virtual environment:" & vbCrLf & pyw, vbCritical, "Global Help Me Write"
    WScript.Quit 1
End If
shell.Run """" & pyw & """ """ & app & """", 0, False
