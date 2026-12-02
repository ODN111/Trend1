@echo off
setlocal
cd /d "%~dp0"
if not exist dist\Mark2PRO\Mark2PRO.exe call BUILD_WINDOWS.bat
where iscc >nul 2>&1
if errorlevel 1 (
  where winget >nul 2>&1
  if errorlevel 1 (
    echo Install Inno Setup 6 and run this file again.
    pause & exit /b 1
  )
  winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements
)
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
"%ISCC%" installer.iss
echo Installer ready in installer_output\MARK_2_PRO_Setup_v10_4_4_HF1_CLIENT.exe
pause
