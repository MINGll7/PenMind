@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0run.py" (
    start "" pythonw.exe -X utf8 "%~dp0run.py" %*
) else (
    start "" "%~dp0runtime\pythonw.exe" -I -B -X utf8 "%~dp0app\run.py" %*
)
