@echo off
title Job Auto-Apply - start automatically
cd /d "%~dp0"
echo.
echo  This makes Job Auto-Apply start by itself, hidden, every time you log in to
echo  Windows, and restart itself if it ever stops. You won't need to open anything.
echo.

call :findpy
if not defined PY (
    echo  [PROBLEM] Python isn't installed. Double-click run_jobbot.bat first - it explains how.
    goto :stop
)
fc /b requirements.txt data\.installed >nul 2>&1
if errorlevel 1 (
    echo  [FIRST] Double-click run_jobbot.bat once, let it finish installing and open the app,
    echo  close its window, then run this file again.
    goto :stop
)

set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
> "%STARTUP%\Job Auto-Apply.vbs" echo CreateObject("WScript.Shell").Run """%~dp0background_service.bat""", 0, False
if not exist "%STARTUP%\Job Auto-Apply.vbs" (
    echo  [PROBLEM] Couldn't add it to Windows start-up. Send me a screenshot of this window.
    goto :stop
)
echo  [OK] It will now start by itself whenever you log in.

echo.
echo  The app only works while the laptop is awake. Keep the laptop awake when it's
choice /c YN /m " plugged in, even with the lid closed"
if errorlevel 2 goto :skippower
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT
echo  [OK] Plugged in: never sleeps, and closing the lid does nothing. On battery: unchanged.
:skippower

echo.
echo  Starting it now in the background...
wscript "%STARTUP%\Job Auto-Apply.vbs"
ping -n 8 127.0.0.1 >nul
start "" http://localhost:5055
echo  [OK] Done. Your browser should open the app. On your phone use the address on the
echo  Accounts tab. To turn this off, double-click uninstall_autostart.bat.

:stop
echo.
pause
exit /b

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
