@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe research_lab_gui.py
) else (
  py -3 research_lab_gui.py
)
