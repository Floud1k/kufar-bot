@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title Kufar test
if not exist ".venv\ok" (echo Run start.bat first & pause & exit /b 1)
".venv\Scripts\python.exe" -m bot.selftest %*
pause
