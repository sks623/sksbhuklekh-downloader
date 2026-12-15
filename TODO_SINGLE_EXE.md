# Single EXE and SKS export skill — 2 October 2026

- [x] Audit required runtime and supported target systems: Windows x64, pinned Playwright/Chromium; no ChromeDriver needed.
- [x] Bundle Python, application libraries, catalogs/UI and matching Chromium in one executable, without captured records or credentials.
- [x] Add bounded first-run setup, cached subsequent starts, automatic local repair and visible errors; preserve the scraper core.
- [x] Create and embed an appropriate Bhulekh icon.
- [x] Verify cold/warm starts, missing-file repair, browser operation, duplicate launch and fresh empty sessions in an isolated folder. Final EXE-only tests removed developer PATH/runtime overrides and blocked download access. Cold 22.836 s, warm 6.898 s, missing-browser repair 8.085 s, including writer/browser smoke tests.
- [x] Create, validate and install the reusable sks-exe-export skill; exercise its import audit and managed-runtime template.
- [x] Build and publish the local EXE, checksums and non-coder instructions: dist/BhulekhScraper-v4.0.0-single.exe, matching .sha256 file and notes/SINGLE_EXE_RUN.md.

The target is compatible Windows x64, not arbitrary operating systems. This Playwright application does not use ChromeDriver. Managed runtimes must match pinned application libraries, rather than the newest independently released browser. Existing records and a running source application must not be replaced or stopped for packaging tests.

Final verification: 108 regression tests passed. All 11 protected scraper/storage/config files and all 35 existing captured JSON files are unchanged. The standalone EXE is 393,045,515 bytes and contains a custom icon and embedded browser payload, without captured records. The frozen test starts with an empty session history. Testing used this Windows computer with isolated folders/environment; a different physical computer or clean VM was not available.

Installed skill: C:/Users/hp/.codex/skills/sks-exe-export/SKILL.md, invoked as $sks-exe-export. Skill validation and import-audit execution passed. Portable backup: handoff/SKS-EXE-Export-skill.zip. Detailed evidence: logs/single_exe_verification.json.
