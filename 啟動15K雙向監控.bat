@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python monitor_15k.py --capital 300000 --test-alert
pause
