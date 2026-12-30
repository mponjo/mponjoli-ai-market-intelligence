@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MPONJOLI AI Market Intelligence - Setup
echo ============================================================
echo   MPONJOLI AI MARKET INTELLIGENCE - SETUP
echo ============================================================
echo.

rem ---- 1. Find Python 3.12 (64-bit) -------------------------------------------
set "PYEXE="
py -3.12 -c "import sys" >nul 2>&1 && set "PYEXE=py -3.12"
if not defined PYEXE (
    python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1 && set "PYEXE=python"
)
if not defined PYEXE (
    echo [ERROR] Python 3.12 was not found.
    echo         Install Python 3.12 64-bit from https://www.python.org/downloads/windows/
    echo         and tick "Add python.exe to PATH" during installation. Then run SETUP.bat again.
    pause
    exit /b 1
)
echo [OK] Using: %PYEXE%
%PYEXE% -c "import sys, struct; print('     Python', sys.version.split()[0], struct.calcsize('P') * 8, 'bit'); sys.exit(0 if struct.calcsize('P') == 8 else 1)"
if errorlevel 1 (
    echo [ERROR] 64-bit Python is required by the MetaTrader5 package.
    pause
    exit /b 1
)
%PYEXE% -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>&1
if errorlevel 1 echo [WARNING] This project targets Python 3.12. Another version was found; it will be tried.

rem ---- 2. Virtual environment ---------------------------------------------------
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Creating virtual environment .venv ...
    %PYEXE% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Could not create the virtual environment.
        pause
        exit /b 1
    )
)
set "VPY=.venv\Scripts\python.exe"

rem ---- 3. Dependencies ----------------------------------------------------------
echo.
echo Installing dependencies (this can take a few minutes) ...
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ERROR] Dependency installation failed. Check your internet connection and the messages above.
    pause
    exit /b 1
)

rem ---- 4. Validate packages -------------------------------------------------------
echo.
"%VPY%" scripts\check_install.py
if errorlevel 1 (
    echo [ERROR] Package validation failed - see the messages above.
    pause
    exit /b 1
)

rem ---- 5. Local configuration -----------------------------------------------------
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo [OK] Created .env from .env.example
) else (
    echo [OK] Existing .env kept
)
if not exist "logs" mkdir logs
if not exist "run" mkdir run

echo.
echo ============================================================
echo   SETUP COMPLETE
echo   1. Open MetaTrader 5 and log in to your account.
echo   2. Double-click START.bat
echo   Optional: add your Anthropic API key in the dashboard (Settings).
echo ============================================================
pause
exit /b 0
