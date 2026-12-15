# Bhulekh: share one EXE

Give the recipient `BhulekhScraper-v4.0.0-single.exe`. Put it in its own writable folder on a compatible Windows 10/11 x64 computer and double-click it. Keep its console open while using the dashboard. Python, pip, Node.js, Google Chrome, ChromeDriver and a SQL installation are not required on that computer.

The executable contains the application, its UI, public Odisha/English-name catalogs, Python libraries, Playwright Node driver, matching Chromium/headless shell, FFmpeg and Windows browser tooling. It contains no captured records, saved sessions or API key. The EXE has a Bhulekh land-parcel/location icon.

On first launch, the app looks locally for its exact compatible browser runtime. If one already exists in this installation or the usual Playwright cache, it reuses it. Otherwise it extracts browser files from the EXE into `ms-playwright/` beside it. This does not install or update the user's desktop Chrome. There is no browser download on an ordinary first launch because the required files are embedded.

Later launches perform local file/receipt checks and reuse healthy files. Missing or changed files are restored individually from the embedded resources; healthy files are left intact. Setup is serialized between simultaneous launches, has a finite deadline and checks SHA-256 content before marking ready. Only if embedded resources are unavailable does it attempt a bounded official Playwright download of the matching version. It does not check for newer browser releases online on each start.

The dashboard normally opens in the user's default browser. Bundled Chromium is available as a fallback if the default-browser opener cannot open it. Internet remains necessary to fetch current Bhulekh records.

The application automatically creates `portable_data/` for JSON records, session history, manifests and Excel outputs. `.bhulekh-runtime/` contains setup receipts/locking metadata. Keep these folders beside the EXE. To transfer saved records later, close the application and copy its folder, including `portable_data/`. Sharing only the EXE gives a new user a fresh dataset.

For an upgrade, close the previous app and put this EXE in its existing writable installation folder while retaining `portable_data/`. Duplicate launches reuse a ready local dashboard for the same folder. Do not delete its writer lock or overwrite existing data with a release snapshot.

The EXE is large because Chromium is included. PyInstaller also unpacks its own temporary resources on each launch, so caching browser setup does not eliminate all boot time. If setup reports a storage or permissions error, move the EXE to a writable folder with enough free space; allow about 2 GB free for the EXE, temporary extraction and persistent browser files, plus space for captured records. The app cannot make an unsupported OS/CPU compatible by updating it.

This build is unsigned. Distribution signing requires a publisher's signing certificate; no certificate is bundled. No security setting is changed during setup.

Reusable skill installed at `C:/Users/hp/.codex/skills/sks-exe-export/SKILL.md`. Invoke it as `$sks-exe-export`; its display name is **SKS EXE Export**. It selects dependencies from the active application, creates an appropriate icon, reuses compatible components and tests first-run, warm-run and repair behavior. Its Selenium branch handles driver compatibility when a future app actually uses Selenium.
