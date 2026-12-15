@echo off
setlocal
title Bhulekh Odisha Scraper
cd /d "%~dp0"

echo ============================================
echo   Bhulekh Odisha Scraper
echo   Fast dashboard start
echo ============================================
echo.

IF EXIST "venv\Scripts\activate.bat" (
    call "venv\Scripts\activate.bat"
)

echo [INFO] Starting dashboard. No install will run from start.bat.
echo [INFO] If setup is missing, run starts.bat once.
echo.
python main.py

IF %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Dashboard failed to start.
    echo [ACTION] Run starts.bat once to install or repair requirements.
    pause
)
