@echo off
rem Archive Studio launcher (uses pythonw.exe so no console window appears)
start "" "%~dp0venv\Scripts\pythonw.exe" "%~dp0app\main.py" %*
