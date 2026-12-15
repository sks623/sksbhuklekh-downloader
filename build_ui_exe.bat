@echo off
setlocal
cd /d "%~dp0"
echo Building the UI update with the unchanged v4.0.0 scraper engine
python -c "import json; s=json.load(open('data/english_names.json', encoding='utf-8')); assert s['complete'], 'Finish the English catalog first'"
if errorlevel 1 exit /b 1
python -m PyInstaller --clean --noconfirm --workpath build\portable_ui BhulekhScraper-UI.spec
if errorlevel 1 exit /b 1
echo Built dist\BhulekhScraper-v4.0.0-ui2.exe
echo Keep your existing portable_data folder when upgrading.
