@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
if exist .venv\Scripts\python.exe set "PY=.venv\Scripts\python.exe"
%PY% -m py_compile main.py pro_ui.py ui_localization.py headless_controller.py runtime_guard.py app.py multi_account.py audit_engine.py forensic_filters.py excel_report.py deployment_policy.py execution_readiness.py global_risk.py mtf_engine.py simple_profiles.py portfolio_intelligence.py analytics_log.py herman_recovery.py luiza_strategy.py strategy_genome.py algorithm_packages.py grid_martingale.py research_engine.py research_optimizer.py research_lab_gui.py risk_manager.py trading.py xapi_client.py
if errorlevel 1 goto fail
%PY% -m unittest discover -s tests -v
if errorlevel 1 goto fail
echo.
echo MARK 2 PRO V10.4.3 ALWAYS-ON STABILITY RC CHECK PASSED
pause
exit /b 0
:fail
echo.
echo MARK 2 PRO V10.4.3 ALWAYS-ON STABILITY RC CHECK FAILED
pause
exit /b 1
