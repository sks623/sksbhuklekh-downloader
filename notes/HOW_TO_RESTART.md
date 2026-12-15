# 🔄 HOW TO RESTART SESSION AFTER COMPUTER RESTART

## Quick Start (3 Steps):

### Step 1: Open Terminal/Command Prompt
```bash
# Press Win + R, type "cmd" and press Enter
# OR
# Press Win + X and select "Terminal" or "PowerShell"
```

### Step 2: Navigate to Project Folder
```bash
cd "C:\Users\HP\Desktop\bhulekh scrapping"
```

### Step 3: Run the Script
```bash
python bhulekh_undetected.py
```

That's it! The script will run automatically.

---

## 📋 Prerequisites Check

Before running, make sure:

### 1. Python is Installed
```bash
python --version
```
Should show: `Python 3.x.x`

If not installed, download from: https://www.python.org/downloads/

### 2. Packages are Installed
```bash
pip list | findstr "undetected-chromedriver selenium"
```

If packages are missing, run:
```bash
install_requirements.bat
```
OR
```bash
pip install undetected-chromedriver selenium
```

### 3. Chrome Browser is Installed
- Make sure Google Chrome is installed and updated
- The script uses Chrome for automation

---

## 🚀 Full Restart Steps (Detailed)

### Method 1: Using Batch File (Easiest)

**Create a new file: `run_scraper.bat`**

```batch
@echo off
echo Starting Bhulekh RoR Scraper...
echo.
cd "C:\Users\HP\Desktop\bhulekh scrapping"
python bhulekh_undetected.py
pause
```

**Then just double-click `run_scraper.bat`** to run the script!

---

### Method 2: Using Command Prompt

1. **Open Command Prompt:**
   - Press `Win + R`
   - Type `cmd`
   - Press Enter

2. **Navigate to folder:**
   ```bash
   cd "C:\Users\HP\Desktop\bhulekh scrapping"
   ```

3. **Run the script:**
   ```bash
   python bhulekh_undetected.py
   ```

---

### Method 3: Using PowerShell

1. **Open PowerShell:**
   - Press `Win + X`
   - Select "Windows PowerShell" or "Terminal"

2. **Navigate to folder:**
   ```powershell
   cd "C:\Users\HP\Desktop\bhulekh scrapping"
   ```

3. **Run the script:**
   ```powershell
   python bhulekh_undetected.py
   ```

---

### Method 4: Using VS Code (If Installed)

1. Open VS Code
2. Open folder: `C:\Users\HP\Desktop\bhulekh scrapping`
3. Open file: `bhulekh_undetected.py`
4. Press `F5` or click "Run" button
5. Or use terminal in VS Code: `python bhulekh_undetected.py`

---

## 🔧 Troubleshooting After Restart

### Issue 1: "Python is not recognized"
**Problem:** Python not in PATH

**Solution:**
- Reinstall Python and check "Add Python to PATH" during installation
- OR add Python to PATH manually:
  - Search "Environment Variables" in Windows
  - Add Python installation path (e.g., `C:\Python313\`)

### Issue 2: "No module named 'undetected_chromedriver'"
**Problem:** Packages not installed

**Solution:**
```bash
pip install undetected-chromedriver selenium
```

### Issue 3: ChromeDriver version mismatch
**Problem:** Chrome browser updated after restart

**Solution:**
- The script uses `version_main=None` which auto-downloads correct version
- If issues persist, update Chrome browser to latest version

### Issue 4: Script redirected to error page
**Problem:** Website detecting automation

**Solution:**
- This is normal on first try
- Script automatically retries via homepage
- If persistent, try:
  - Clear Chrome cache manually
  - Restart script
  - Check internet connection

---

## 📁 What Happens When Script Runs

The script will:
1. ✅ Open Chrome browser (visible window)
2. ✅ Navigate to Bhulekh Odisha website
3. ✅ Select KALAHANDI district
4. ✅ Select first Tahasl
5. ✅ Select first Village
6. ✅ Select first Khatiyan
7. ✅ Click View ROR
8. ✅ Extract data

**Output files created:**
- `01_initial_page.html`
- `02_after_village_selection.html`
- `03_after_search_type.html`
- `04_ror_result.html`
- `05_extracted_data.txt` ← **Main output with ROR data**

**Execution time:** ~60 seconds (with pauses)

---

## 🔄 For Claude AI Assistant (Next Session)

When resuming work with Claude:

1. **Tell Claude to read CLAUDE.md first:**
   ```
   "Read CLAUDE.md file to understand the project"
   ```

2. **CLAUDE.md contains:**
   - Complete project overview
   - All technical details
   - Element IDs and workflow
   - Solved issues
   - How to modify the script

3. **Claude can then:**
   - Understand the project instantly
   - Help modify the script
   - Add new features
   - Debug issues
   - Extract data in different formats

---

## 💡 Quick Commands Reference

```bash
# Navigate to project
cd "C:\Users\HP\Desktop\bhulekh scrapping"

# Run script
python bhulekh_undetected.py

# Install/Update packages
pip install --upgrade undetected-chromedriver selenium

# Check Python version
python --version

# Check installed packages
pip list

# View output data
type 05_extracted_data.txt
```

---

## 📞 Additional Help

If you need to:
- **Modify selections** → Edit `bhulekh_undetected.py`
- **Extract different data** → Ask Claude to read CLAUDE.md and help
- **Run for multiple villages** → Ask Claude to add loop functionality
- **Save as CSV/JSON** → Ask Claude to add data parsing

**Remember:** The project is fully working. Just run the script and it will extract ROR data automatically!
