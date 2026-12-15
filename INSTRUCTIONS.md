# Operating Bhulekh Portable v4

For a new recipient, use `BhulekhScraper-v4.0.0-single.exe`: copy just this file to a writable Windows 10/11 x64 folder and double-click it. It includes Chromium and reuses compatible existing browser files; otherwise it extracts them locally once. No Python, Node, Chrome or ChromeDriver installation is needed. Missing files are repaired without rewriting healthy files. It creates a new portable_data folder automatically. Internet is still required for portal scraping. Keep the console open. Detailed instructions: notes/SINGLE_EXE_RUN.md.

The current UI update is `BhulekhScraper-v4.0.0-ui2.exe`; its scraper engine remains v4.0.0. Close an existing installation before replacing only its executable. Keep its `portable_data` and matching browser folder intact.

Opening this installation again reuses its running dashboard. If another version still owns the folder, use that running window or close its console and click Retry connection. The application disables Start and session controls until the folder is available and displays the actual data path. Do not delete the writer lock. Earlier sessions appear when the saved folder connects; New session remains the initial default.

Villages show Odia name (English name) and code. Type English letters in the search box. Select all covers the entire populated tahasil, even with an active search; Deselect all clears all selections. New session is initially selected. Choose a historical session explicitly for Resume or saved output.

Choose All villages in one file or One file per village. The lower panel is blank until a session starts or is deliberately selected. Once files are prepared, use their displayed saved paths, Open file, Open folder or Download. Download makes an additional browser copy; Open file opens the saved original. Per-village files can be downloaded together as a ZIP. Prepare/Regenerate files uses saved records only and does not scrape again.

`odisha_bhulekh_codes.xlsx` includes English columns for manual verification. Runtime search labels are bundled in the EXE; no API key is required at runtime.

1. Extract the complete portable ZIP into a writable folder on Windows x64. Keep the EXE, ms-playwright and portable_data together. Start the EXE and leave its console open.
2. Select a district and tahasil. All villages show name and code. Search or Select All; choose one to fifteen workers (default seven).
3. Click Start. XML discovery runs alongside browser scraping. Totals are provisional until discovery ends. The stage then switches to balanced processing, retaining village blocks and active requests.
4. Newly saved and reused fresh records are separate counts. Three failed browser-instance attempts become unresolved. Discovery failures have unknown counts; they are not counted as empty villages.
5. Pause or Stop returns promptly; wait for the settling indicator to clear before Resume/New Session. Resume restores the same session. New Session freezes a new freshness-assessment time and clears displayed logs.
6. A portal outage or storage problem pauses with a reason. Resolve the cause and Resume. Retry unresolved explicitly restarts unresolved record budgets and failed discovery.
7. On completion, download Excel. A locked Excel file does not invalidate captured records; close it and use Retry Excel.
8. To move computers, close the app, copy the whole release folder, then Resume the selected session. Copying only the EXE loses saved data. Never copy live files while the writer is active.

The production engine is browser-only. No user API key, SQL setup or Python installation is needed for the portable package. Older command examples under notes/archive refer to earlier versions.
