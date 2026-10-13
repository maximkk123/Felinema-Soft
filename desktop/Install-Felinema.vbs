Option Explicit
Dim fs, shell, root, exe
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fs.GetParentFolderName(WScript.ScriptFullName)
exe = fs.BuildPath(root, "Felinema.exe")
If Not fs.FileExists(exe) Or Not fs.FileExists(fs.BuildPath(root, "INSTALL_MANIFEST.json")) Or Not fs.FolderExists(fs.BuildPath(root, "_internal")) Then
  MsgBox "Extract the complete Felinema archive before installing.", 16, "Felinema"
  WScript.Quit 1
End If
shell.CurrentDirectory = root
shell.Run Chr(34) & exe & Chr(34) & " --install --source " & Chr(34) & root & Chr(34), 0, True
