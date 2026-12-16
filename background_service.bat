@echo off
REM Runs Job Auto-Apply with no window and restarts it if it stops.
REM Started by Windows at log-in (see install_autostart.bat). Log: data\service.log
cd /d "%~dp0"
if not exist data mkdir data
set NO_BROWSER=1
set PYTHONIOENCODING=utf-8
set PYTHONUNBUFFERED=1
call :findpy
if not defined PY (
    echo [%date% %time%] Python not found - run run_jobbot.bat once to see why. >> data\service.log
    exit /b
)
if exist data\stop_service del data\stop_service

:loop
if exist data\stop_service goto :eof
REM already running (e.g. you opened run_jobbot.bat)? just check again in a minute
netstat -ano | findstr /r /c:"127.0.0.1:5055 .*LISTENING" /c:"0.0.0.0:5055 .*LISTENING" >nul
if not errorlevel 1 (
    ping -n 61 127.0.0.1 >nul
    goto loop
)
for %%A in (data\service.log) do if %%~zA GTR 5000000 move /y data\service.log data\service.old.log >nul
echo [%date% %time%] starting the app >> data\service.log
%PY% app.py >> data\service.log 2>&1
if exist data\stop_service goto :eof
echo [%date% %time%] the app stopped - restarting in 15 seconds >> data\service.log
ping -n 16 127.0.0.1 >nul
goto loop

:findpy
set PY=
if exist "..\venv\Scripts\python.exe" set PY=..\venv\Scripts\python.exe
if not defined PY call :try py
if not defined PY call :try python
exit /b

:try
%1 -c "import sys; assert sys.version_info >= (3, 9)" >nul 2>&1
if not errorlevel 1 set PY=%1
exit /b
