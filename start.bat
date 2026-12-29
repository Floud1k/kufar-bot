@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title Kufar bot

if exist ".venv\ok" goto run

set "PYCMD="
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul && set "PYCMD=py -3"
if not defined PYCMD python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul && set "PYCMD=python"
if defined PYCMD goto install

echo Python 3.10+ not found. Installing it with winget...
winget install -e --id Python.Python.3.13 --scope user
echo.
echo When Python is installed, close this window and run start.bat again.
echo If winget failed, install Python from https://www.python.org/downloads/
pause
exit /b 1

:install
echo Installing, first run takes a couple of minutes...
%PYCMD% -m venv .venv || goto fail
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto fail
echo ok> ".venv\ok"

echo.
echo Checking Kufar...
".venv\Scripts\python.exe" -m bot.selftest "stone island"
echo.

:run
rem One line on purpose: the update may replace this file while it runs.
".venv\Scripts\python.exe" -m bot.update & if errorlevel 10 (start "" "%~f0" & exit)
".venv\Scripts\python.exe" -m bot.setup || goto fail
echo.
echo Bot is running. Keep this window open. Close it to stop the bot.
".venv\Scripts\python.exe" -m bot.main
echo Bot stopped.
pause
exit /b

:fail
echo.
echo Something went wrong. Send a screenshot of this window.
pause
exit /b 1
