@echo off
REM Job Auto-Apply launcher. Double-click to start. Close this window to stop.
title Job Auto-Apply
cd /d "%~dp0"
echo.
echo  Job Auto-Apply is starting...
echo  Folder: %CD%
echo.
netstat -ano | findstr /r /c:"127.0.0.1:5055 .*LISTENING" /c:"0.0.0.0:5055 .*LISTENING" >nul
if not errorlevel 1 (
    echo  It's already running in the background - opening it in your browser.
    start "" http://localhost:5055
    ping -n 4 127.0.0.1 >nul
    exit /b
)

REM ---- find Python (the "python" Microsoft Store shortcut does nothing, so test it really runs)
set PY=
if exist "..\venv\Scripts\python.exe" set PY=..\venv\Scripts\python.exe
if not defined PY call :try py
if not defined PY call :try python
if not defined PY (
    echo  [PROBLEM] Python is not installed, or not on PATH.
    echo  Install it from https://www.python.org/downloads/
    echo  and TICK "Add python.exe to PATH" on the first screen of the installer.
    echo  Then double-click this file again.
    goto :stop
)
echo  Using Python: %PY%

if not exist data mkdir data

REM ---- install / update packages when requirements.txt changed
fc /b requirements.txt data\.installed >nul 2>&1
if errorlevel 1 (
    echo  Installing what the app needs - takes a few minutes the first time...
    %PY% -m pip install -r requirements.txt || goto :piperr
    %PY% -m playwright install chromium || goto :piperr
    copy /y requirements.txt data\.installed >nul
)

echo.
echo  Starting. Your browser will open at http://localhost:5055
echo  Keep this window open while you use the app. Close it to stop.
echo.
set PYTHONIOENCODING=utf-8
%PY% app.py
echo.
echo  [The app stopped.] If there is an error above, send a screenshot of this window.
goto :stop

:piperr
echo.
echo  [PROBLEM] Installing failed - see the message above. Check you're online and try again.

:stop
echo.
pause
exit /b

:try
%1 -c "import sys; assert sys.version_info >= (3, 9)" >nul 2>&1
if not errorlevel 1 set PY=%1
exit /b
