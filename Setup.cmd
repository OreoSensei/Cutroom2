@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto problem
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto problem
".venv\Scripts\python.exe" -B -X utf8 preflight.py
if errorlevel 1 goto problem
echo Setup complete. Open Start Cutroom.cmd to begin.
pause
exit /b 0

:problem
echo Setup did not finish. Check the message above and the README.
pause
exit /b 1
