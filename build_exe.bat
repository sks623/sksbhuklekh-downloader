@echo off
setlocal
cd /d "%~dp0"
echo Building versioned Bhulekh Portable v4.0.0
python -m PyInstaller --clean --noconfirm --workpath build\portable_v4 BhulekhScraper.spec
if errorlevel 1 exit /b 1
python -m src.package_portable
if errorlevel 1 exit /b 1
echo Portable release is under dist (see the printed release path)
pause
