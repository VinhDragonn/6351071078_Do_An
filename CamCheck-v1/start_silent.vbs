' Chay run_app_unadmin.py an bang Python he thong
Dim fso, shell, scriptDir, appScript, command
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
appScript = fso.BuildPath(scriptDir, "run_app_unadmin.py")

command = "cmd /c cd /d """ & scriptDir & """ && python """ & appScript & """"
shell.Run command, 0, False
