@echo off
rem 静默启动桌面小程序；错误诊断请使用 run_app_debug.bat。
cd /d "%~dp0"
start "" pythonw.exe "%~dp0app.py"
