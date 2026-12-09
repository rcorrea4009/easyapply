@echo off
REM ── Job Auto-Apply launcher ── double-click to start. Close this window to stop.
title Job Auto-Apply
cd /d "%~dp0"

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo Created .env - fill in your SEEK and LinkedIn login, save, then close Notepad.
    notepad ".env"
)

set PY=python
if exist "..\venv\Scripts\python.exe" set PY=..\venv\Scripts\python.exe

if not exist "data\.installed" (
    echo Installing requirements - first run only...
    %PY% -m pip install -r requirements.txt || goto :err
    %PY% -m playwright install chromium || goto :err
    if not exist data mkdir data
    echo ok > data\.installed
)

echo Opening http://localhost:5055 ...
%PY% app.py
pause
exit /b

:err
echo Something went wrong installing. Make sure Python is installed.
pause
