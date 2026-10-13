Option Explicit
Dim fs, shell, root, python
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fs.GetParentFolderName(fs.GetParentFolderName(WScript.ScriptFullName))
python = fs.BuildPath(root, ".venv\Scripts\pythonw.exe")
If Not fs.FileExists(python) Or Not fs.FileExists(fs.BuildPath(root, "frontend\dist\index.html")) Then
  MsgBox "Run uv sync --frozen --extra desktop, then npm ci and npm run build in frontend. See README_DESKTOP.md.", 16, "Felinema"
  WScript.Quit 1
End If
shell.CurrentDirectory = root
shell.Run Chr(34) & python & Chr(34) & " -m desktop.app", 0, False
