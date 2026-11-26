Set shell = CreateObject("WScript.Shell")
folder = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
pythonw = shell.ExpandEnvironmentStrings("%LocalAppData%\Programs\Python\Python311\pythonw.exe")
If Not CreateObject("Scripting.FileSystemObject").FileExists(pythonw) Then
  pythonw = "pythonw.exe"
End If
shell.CurrentDirectory = folder
shell.Run """" & pythonw & """ """" & folder & "\node_doctor_gui.py"""", 1, False
