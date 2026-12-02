@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MARK 2 PRO v10 - Windows Builder

echo =====================================================
echo   MARK 2 PRO v10 - build Windows program
echo =====================================================
echo.
where py >nul 2>&1
if errorlevel 1 (
  echo Python 3 is not installed. Trying installation via winget...
  where winget >nul 2>&1
  if errorlevel 1 (
    echo.
    echo Winget not found. Install Python 3.12 from python.org and run this file again.
    pause
    exit /b 1
  )
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  echo.
  echo Python was installed. Close this window and double-click BUILD_WINDOWS.bat again.
  pause
  exit /b 0
)

if not exist .venv\Scripts\python.exe (
  echo Creating isolated build environment...
  py -3.12 -m venv .venv 2>nul || py -3 -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

echo.
echo Building EXE...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
pyinstaller --noconfirm Mark2PRO.spec
if errorlevel 1 (
  echo BUILD FAILED.
  pause
  exit /b 1
)

echo.
echo Building Research Lab helper...
pyinstaller --noconfirm --clean --onefile --windowed --name TechnoInvestResearchLab --icon assets\TechnoInvest.ico --distpath dist\Mark2PRO research_lab_gui.py
if errorlevel 1 (
  echo RESEARCH LAB BUILD FAILED.
  pause
  exit /b 1
)

echo.
echo Building Tick Downloader helper...
pyinstaller --noconfirm --clean --onefile --windowed --name TechnoInvestTickDownloader --icon assets\TechnoInvest.ico --distpath dist\Mark2PRO download_20y_ticks.py
if errorlevel 1 (
  echo TICK DOWNLOADER BUILD FAILED.
  pause
  exit /b 1
)

echo.
echo =====================================================
echo READY:
echo %CD%\dist\Mark2PRO\Mark2PRO.exe
echo =====================================================
start "" "%CD%\dist\Mark2PRO\Mark2PRO.exe"
pause
endlocal
