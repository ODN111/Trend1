@echo off
setlocal
cd /d "%~dp0"
title MARK 2 PRO v10.3.6 - Diagnostic Run

if not exist .venv\Scripts\python.exe (
  echo Build environment not found. Run BUILD_WINDOWS.bat first.
  pause
  exit /b 1
)

echo Starting MARK 2 PRO with a visible diagnostic console...
echo Runtime log: %APPDATA%\TechnoInvestSMC\MARK2_PRO_v10_crash.log
echo.
.venv\Scripts\python.exe main.py
set "MARK2_EXIT=%ERRORLEVEL%"

echo.
echo MARK 2 PRO exit code: %MARK2_EXIT%
if not "%MARK2_EXIT%"=="0" call OPEN_CRASH_LOG.bat
pause
exit /b %MARK2_EXIT%
