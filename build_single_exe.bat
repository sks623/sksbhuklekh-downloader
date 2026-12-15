@echo off
setlocal
cd /d "%~dp0"
echo Building a single Windows EXE with matching Chromium and an empty data store.
python scripts\build_app_icon.py
if errorlevel 1 exit /b 1
if not exist assets\packaging\runtime_manifest.json (
  echo Build the runtime payload first with scripts\build_single_payload.py --cache YOUR_MATCHING_PLAYWRIGHT_CACHE
  exit /b 1
)
python -m PyInstaller --noconfirm --workpath build\single_exe BhulekhScraper-Single.spec
if errorlevel 1 exit /b 1
echo Built dist\BhulekhScraper-v4.0.0-single.exe
echo Share this EXE only. It creates writable data and runtime folders on the recipient computer.
