@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Please run Setup.cmd first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 preflight.py
if errorlevel 1 goto problem
".venv\Scripts\python.exe" -B -X utf8 start.py --open
if errorlevel 1 goto problem
exit /b 0

:problem
echo Check the message above and the README.
pause
exit /b 1
