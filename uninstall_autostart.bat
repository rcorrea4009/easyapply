@echo off
title Job Auto-Apply - stop starting automatically
cd /d "%~dp0"
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Job Auto-Apply.vbs" >nul 2>&1
if not exist data mkdir data
echo stop > data\stop_service
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /r /c:":5055 .*LISTENING"') do taskkill /pid %%P /f >nul 2>&1
echo.
echo  [OK] Job Auto-Apply stopped and won't start by itself any more.
echo  (Your settings, jobs and .env are untouched. Run install_autostart.bat to turn it back on.)
echo.
echo  Your laptop's sleep settings were not changed back - set them in
echo  Settings ^> System ^> Power if you want it to sleep again.
echo.
pause
