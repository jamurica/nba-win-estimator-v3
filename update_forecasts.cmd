@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0update_forecasts.ps1" -Menu %*
set "NBA_ESTIMATOR_RESULT=%errorlevel%"
pause
exit /b %NBA_ESTIMATOR_RESULT%
