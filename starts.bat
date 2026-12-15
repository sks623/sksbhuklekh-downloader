@echo off
setlocal
title Bhulekh Odisha Scraper - One Click Start
cd /d "%~dp0"

echo ============================================
echo   Bhulekh Odisha Scraper
echo   One Click Start
echo ============================================
echo.

IF EXIST "venv\Scripts\activate.bat" (
    echo [INFO] Activating virtual environment...
    call "venv\Scripts\activate.bat"
) ELSE (
    echo [INFO] No venv found. Using system Python.
)

set SETUP_MARKER=.setup_complete
python -c "import fastapi,playwright,openpyxl,uvicorn,bs4,lxml; from importlib.metadata import version; assert version('playwright') == '1.58.0'" >nul 2>nul
IF %ERRORLEVEL% NEQ 0 goto setup
python -c "from pathlib import Path; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); ok=Path(p.chromium.executable_path).is_file(); p.stop(); raise SystemExit(0 if ok else 1)" >nul 2>nul
IF %ERRORLEVEL% NEQ 0 goto setup
IF NOT EXIST "%SETUP_MARKER%" echo setup complete > "%SETUP_MARKER%"
goto start_app

:setup
echo [INFO] First run or missing dependency found. Installing/repairing requirements...
python -m pip install -r requirements.txt
IF %ERRORLEVEL% NEQ 0 goto setup_failed
python -m playwright install chromium
IF %ERRORLEVEL% NEQ 0 goto setup_failed
echo setup complete > "%SETUP_MARKER%"

:start_app
echo.
echo [INFO] Starting dashboard...
echo [INFO] If port 8000 is busy, the app will automatically use the next free port.
echo.
python main.py
goto done

:setup_failed
echo.
echo [ERROR] Setup failed. If this is the first launch, connect to internet and try again.
pause
exit /b 1

:done
echo.
IF %ERRORLEVEL% NEQ 0 (
    echo [ERROR] App exited with an error.
) ELSE (
    echo [INFO] App closed.
)
pause
