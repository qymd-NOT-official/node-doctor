' node-doctor 隐藏启动器：双击运行，不弹黑窗口。
' 开机自启：给本文件建个快捷方式，扔进 shell:startup
' （Win+R 输入 shell:startup 回车打开的那个文件夹）。
Set sh = CreateObject("Wscript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = here
sh.Run "pythonw """ & here & "\node_doctor.py""", 0, False
