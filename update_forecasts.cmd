@echo off
setlocal
rem Open the menu of operations. Options are passed on, for example: update_forecasts.cmd --date 2026-12-25
set "NBA_ESTIMATOR_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%NBA_ESTIMATOR_PYTHON%" (
    echo Create the project Python environment in .venv first. See README.md.
    pause
    exit /b 1
)
set "PYTHONPATH=%~dp0src"
"%NBA_ESTIMATOR_PYTHON%" -m nba_win_estimator.launcher --menu %*
set "NBA_ESTIMATOR_RESULT=%errorlevel%"
pause
exit /b %NBA_ESTIMATOR_RESULT%
