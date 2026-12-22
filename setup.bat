@echo off
rem Archive Studio one-click setup: runs scripts\setup.ps1 (venv + packages + ffmpeg + shortcut)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\setup.ps1" %*
echo.
pause
