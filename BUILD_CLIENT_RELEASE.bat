@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MARK 2 PRO v10.4.4-HF1 CLIENT RELEASE

echo =====================================================
echo   MARK 2 PRO v10.4.4-HF1 - CLIENT RELEASE BUILDER
echo   Offline HWID activation enabled
echo =====================================================
echo.

where py >nul 2>&1
if errorlevel 1 (
  echo Python 3 is required. Install Python 3.12 and run again.
  pause
  exit /b 1
)

if not exist .venv\Scripts\python.exe (
  py -3.12 -m venv .venv 2>nul || py -3 -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 goto fail

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist installer_output rmdir /s /q installer_output

pyinstaller --noconfirm --clean Mark2PRO.spec
if errorlevel 1 goto fail

pyinstaller --noconfirm --clean --onefile --windowed --name TechnoInvestResearchLab --icon assets\TechnoInvest.ico --distpath dist\Mark2PRO research_lab_gui.py
if errorlevel 1 goto fail

pyinstaller --noconfirm --clean --onefile --windowed --name TechnoInvestTickDownloader --icon assets\TechnoInvest.ico --distpath dist\Mark2PRO download_20y_ticks.py
if errorlevel 1 goto fail

set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Inno Setup 6 is not installed.
  echo EXE build is ready in dist\Mark2PRO, but installer was not created.
  echo Install Inno Setup 6 and run BUILD_INSTALLER.bat.
  pause
  exit /b 0
)

"%ISCC%" installer.iss
if errorlevel 1 goto fail

echo.
echo =====================================================
echo READY:
echo %CD%\installer_output\MARK_2_PRO_Setup_v10_4_4_HF1_CLIENT.exe
echo =====================================================
pause
exit /b 0

:fail
echo.
echo CLIENT RELEASE BUILD FAILED
pause
exit /b 1
