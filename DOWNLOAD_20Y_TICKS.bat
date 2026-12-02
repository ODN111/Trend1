@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe download_20y_ticks.py
) else (
  py -3 download_20y_ticks.py
)
