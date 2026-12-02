@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe call BUILD_WINDOWS.bat
call .venv\Scripts\activate.bat
if exist dist_onefile rmdir /s /q dist_onefile
mkdir dist_onefile
pyinstaller --noconfirm --clean --windowed --onefile ^
  --name Mark2PRO ^
  --icon assets\TechnoInvest.ico ^
  --add-data "assets\logo.png;assets" ^
  --add-data "algorithm_library;algorithm_library" ^
  --collect-data certifi ^
  --collect-all truststore ^
  --hidden-import truststore._api ^
  --hidden-import truststore._windows ^
  --distpath dist_onefile ^
  main.py
if errorlevel 1 goto fail
pyinstaller --noconfirm --clean --windowed --onefile --name TechnoInvestResearchLab --icon assets\TechnoInvest.ico --distpath dist_onefile research_lab_gui.py
if errorlevel 1 goto fail
pyinstaller --noconfirm --clean --windowed --onefile --name TechnoInvestTickDownloader --icon assets\TechnoInvest.ico --distpath dist_onefile download_20y_ticks.py
if errorlevel 1 goto fail
echo.
echo Portable EXEs are in: %CD%\dist_onefile
echo Keep all 3 EXE files in the same folder for Research buttons to work.
pause
exit /b 0
:fail
echo ONEFILE BUILD FAILED
pause
exit /b 1
