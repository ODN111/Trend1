@echo off
setlocal
set "MARK2_LOG_DIR=%APPDATA%\TechnoInvestSMC"
set "MARK2_LOG=%MARK2_LOG_DIR%\MARK2_PRO_v10_crash.log"
if not exist "%MARK2_LOG_DIR%" mkdir "%MARK2_LOG_DIR%"
if not exist "%MARK2_LOG%" (
  echo MARK 2 PRO has not recorded an error yet.>"%MARK2_LOG%"
)
start "" notepad.exe "%MARK2_LOG%"
endlocal
