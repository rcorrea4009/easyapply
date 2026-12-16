@echo off
title Job Auto-Apply - link that works anywhere
cd /d "%~dp0"
echo.
echo  This gives the app a private https link you can open on your phone on ANY network
echo  (4G/5G, work Wi-Fi, anywhere). It uses Tailscale Funnel (free). Only the laptop needs
echo  Tailscale - nothing to install on the phone. Your app password protects it.
echo.

call :findpy
if not defined PY (
    echo  [PROBLEM] Python isn't installed. Double-click run_jobbot.bat first - it explains how.
    goto :stop
)

REM ---- the link is public, so a password is a must: PHONE_ACCESS=yes and a 12+ character APP_PASSWORD
%PY% -c "import sys; from dotenv import dotenv_values as d; v=d('.env'); on=(v.get('PHONE_ACCESS') or '').strip().lower() in ('1','yes','true','on'); pw=(v.get('APP_PASSWORD') or '').strip(); sys.exit(0 if on and len(pw) >= 12 else 1)"
if errorlevel 1 (
    echo  [FIRST] Open .env and make sure it has these two lines, then save and run this again:
    echo.
    echo      PHONE_ACCESS=yes
    echo      APP_PASSWORD=a password of 12 or more characters
    echo.
    echo  12+ characters because anyone on the internet could try to guess it.
    notepad .env
    goto :stop
)

call :findts
if not defined TS (
    echo  [STEP 1] Install Tailscale on this laptop. The download page is opening now.
    echo  Install it, sign in with a Google or Microsoft account, then run this file again.
    start "" https://tailscale.com/download/windows
    goto :stop
)

%TS% status >nul 2>&1
if errorlevel 1 (
    echo  [STEP 2] Sign in to Tailscale - a browser window will open.
    %TS% up
)

echo  Turning on the link. The first time, Tailscale may show a web link to approve
echo  "Funnel" for your account - open it, click Enable, and come back here.
echo.
%TS% funnel --bg 5055
if errorlevel 1 (
    echo.
    echo  [PROBLEM] Tailscale couldn't turn the link on - see the message above, or send me a screenshot.
    goto :stop
)

REM ---- restart the background app so it picks up the .env settings (it restarts itself in ~15s)
if exist "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Job Auto-Apply.vbs" (
    for /f "tokens=5" %%P in ('netstat -ano ^| findstr /r /c:":5055 .*LISTENING"') do taskkill /pid %%P /f >nul 2>&1
)

echo.
echo  [OK] Your link (the https line below) - save it on your phone, it stays the same:
echo.
%TS% funnel status
echo.
echo  It's also on the app's Accounts tab. It works whenever the laptop is on and awake.
echo  To switch the link off: double-click remove_anywhere_link.bat
:stop
echo.
pause
exit /b

:findts
set TS=
where tailscale >nul 2>&1 && set TS=tailscale
if not defined TS if exist "%ProgramFiles%\Tailscale\tailscale.exe" set TS="%ProgramFiles%\Tailscale\tailscale.exe"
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
