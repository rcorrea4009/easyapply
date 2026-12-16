@echo off
title Job Auto-Apply - switch off the anywhere link
cd /d "%~dp0"
call :findts
if not defined TS (
    echo  Tailscale isn't installed, so there's no link to switch off.
    goto :stop
)
%TS% funnel --https=443 off >nul 2>&1
%TS% funnel reset >nul 2>&1
echo.
%TS% funnel status
echo.
echo  [OK] The anywhere link is off. The app still works on this laptop and on your home Wi-Fi.
:stop
echo.
pause
exit /b

:findts
set TS=
where tailscale >nul 2>&1 && set TS=tailscale
if not defined TS if exist "%ProgramFiles%\Tailscale\tailscale.exe" set TS="%ProgramFiles%\Tailscale\tailscale.exe"
exit /b
