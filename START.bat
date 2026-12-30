@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MPONJOLI AI Market Intelligence - Start
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" (
    echo [ERROR] The environment is not installed. Run SETUP.bat first.
    pause
    exit /b 1
)
if not exist ".env" copy ".env.example" ".env" >nul

for /f "usebackq delims=" %%P in (`"%VPY%" scripts\launcher.py port`) do set "PORT=%%P"
if not defined PORT set "PORT=8765"

rem ---- already running? -> just open the dashboard (no duplicate instance) ----
"%VPY%" scripts\launcher.py running
if not errorlevel 1 (
    echo MPONJOLI AI is already running.
    start "" "http://127.0.0.1:%PORT%/"
    exit /b 0
)

rem ---- environment check ----
"%VPY%" -c "import fastapi, uvicorn, numpy, pandas, anthropic" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Required packages are missing. Run SETUP.bat again.
    pause
    exit /b 1
)

rem ---- MT5 terminal check (start it if a path is configured) ----
"%VPY%" scripts\launcher.py mt5
if not errorlevel 1 goto mt5_ok
set "MT5PATH="
for /f "usebackq tokens=1,* delims==" %%A in (".env") do if /i "%%A"=="MT5_TERMINAL_PATH" set "MT5PATH=%%B"
if not defined MT5PATH goto mt5_warn
if not exist "%MT5PATH%" goto mt5_warn
echo Starting MetaTrader 5 ...
start "" "%MT5PATH%"
timeout /t 8 /nobreak >nul
goto mt5_ok
:mt5_warn
echo [WARNING] MetaTrader 5 is not running. Open MT5 and log in.
echo           The application will keep retrying the connection.
:mt5_ok

rem ---- start the server (minimised window) ----
if not exist "logs" mkdir logs
echo Starting MPONJOLI AI Market Intelligence on http://127.0.0.1:%PORT%/ ...
start "MPONJOLI AI Market Intelligence (server)" /min "%VPY%" -m app.run
"%VPY%" scripts\launcher.py wait 150
if errorlevel 1 (
    echo [ERROR] The application did not start. See logs\app.log for details.
    pause
    exit /b 1
)
start "" "http://127.0.0.1:%PORT%/"
echo Dashboard opened in your browser. Use STOP.bat to stop the application.
timeout /t 3 >nul
exit /b 0
