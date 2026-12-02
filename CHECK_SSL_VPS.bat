@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title TechnoInvest Smart Money - VPS TLS diagnostic

echo =====================================================
echo   TechnoInvest Smart Money - VPS TLS diagnostic
echo =====================================================
echo.

if exist .venv\Scripts\python.exe (
  call .venv\Scripts\activate.bat
  python tls_diagnostic.py
  exit /b %errorlevel%
)

where py >nul 2>&1
if errorlevel 1 (
  echo Python was not found. Run BUILD_WINDOWS.bat first, or install Python 3.12.
  pause
  exit /b 1
)

py -3.12 tls_diagnostic.py 2>nul || py -3 tls_diagnostic.py
endlocal
