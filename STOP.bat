@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MPONJOLI AI Market Intelligence - Stop
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" (
    echo Nothing to stop: the environment is not installed.
    timeout /t 3 >nul
    exit /b 0
)
rem Stops ONLY this application's recorded process (run\app.pid). MT5 and other programs are not touched.
"%VPY%" scripts\launcher.py stop
timeout /t 3 >nul
exit /b 0
