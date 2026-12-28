@echo off
setlocal
rem Start the local app on http://127.0.0.1:8501 with the project's .venv. Extra arguments are passed on,
rem for example: start_app.cmd --demo
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Create the project Python environment in .venv and install the project: pip install -e .[app,ensemble]
    pause
    exit /b 1
)
set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" -m nba_win_estimator.app %*
set "NBA_APP_RESULT=%errorlevel%"
if not "%NBA_APP_RESULT%"=="0" pause
exit /b %NBA_APP_RESULT%
