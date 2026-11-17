@echo off
rem 保留控制台启动，便于查看 Python 错误。
cd /d "%~dp0"
python.exe "%~dp0app.py"
pause
