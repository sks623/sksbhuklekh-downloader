# Bhulekh Portable Scraper v4.0.0

## Share a single executable

`dist/BhulekhScraper-v4.0.0-single.exe` embeds matching Chromium and the complete application runtime. A recipient on compatible Windows 10/11 x64 can put just that EXE in a writable folder and open it without Python, Node, Chrome, ChromeDriver or SQL setup. Existing matching browser files are reused; missing files are extracted once and repaired individually when needed. Normal startup makes no browser update/download request. Records are initially empty and save beside the EXE in portable_data. See `notes/SINGLE_EXE_RUN.md` for exact first-run/transfer behavior. `build_single_exe.bat` is its build entry point; `BhulekhScraper-UI.spec` remains the smaller upgrade variant with an external runtime.

## UI update: English village search and Excel choices

The `v4.0.0-ui2` release keeps the same scraping engine and repairs duplicate-launch/startup feedback. Villages display their original Odia names with English transliterations in brackets and their codes. Search matches English letters, Odia or village code. The offline English catalog was generated in batches using GLM-5.3-Flash; no AI requests or credentials are needed while scraping. Review the English columns in `odisha_bhulekh_codes.xlsx` before treating a spelling as official.

New session is the default. Choose an earlier session deliberately to inspect it or Resume. Select all selects the entire currently populated tahasil, including rows hidden by search; Deselect all clears the selection across tahasils. Choose All villages in one file or One file per village before starting. After durable scraping completes, the selected Excel layout is prepared from saved records in a separate process. Each file shows its absolute saved path and Download/Open file controls; Open folder shows the saved directory. Per-village output also has a Download all ZIP.

To upgrade an existing installation, close it, replace its EXE with `BhulekhScraper-v4.0.0-ui2.exe`, and retain its existing `portable_data` and matching `ms-playwright` folders. Never replace newer saved data with a release snapshot. Source developers can use `build_ui_exe.bat`; the original build remains available.

Opening the same installation again reuses its local dashboard. If an older application owns the data folder, Start and session actions show an explicit unavailable state; close the owning console and use Retry connection. Session history becomes available once the folder opens. The writer lock remains enforced.

Production now uses direct-URL Playwright browsers, seven concurrent workers by default (one to fifteen), and portable JSON storage. The older SQLite/browser-round implementation is retained for reference; its records are imported without modifying the original database.

## Start and move to another computer

Use the versioned portable release under `dist/BhulekhPortable-v4.0.0_20261002/`. Extract the whole ZIP to a writable folder, then double-click `BhulekhScraper-v4.0.0.exe`. Keep the console open. The single-page dashboard opens on a free local port starting at 8000.

Move the **entire release folder**, including `portable_data/` and `ms-playwright/`. JSON records, timestamps, and resumable sessions live beside the EXE; Chromium is included. Python, SQL installation, and browser downloads are unnecessary on the target Windows x64 computer. Shut down the application before copying its data. The catalog is bundled inside the EXE.

For source development, install `requirements.txt`, install matching Chromium once with `python -m playwright install chromium`, then run `start.bat` or `python main.py`. The public discovery API needs no key. `BHULEKH_DATA_ROOT` can override the portable data location; ordinary launches use the EXE's own folder.

## Assignment and speed

Select district and tahasil, then villages by **name and code**. The local catalog contains 30 districts, 317 tahasils, and 51,826 villages. Search, Select All, and Clear Selection are available.

Two XML discovery lanes obtain complete actual khata lists. The first eligible village goes to the first free browser worker; the next goes to another free worker. Scraping starts while discovery continues. A worker stays within its village until it finishes that initial allocation; other discovered villages wait in a ready queue. Fresh villages need no browser.

When all selected villages are discovered or explicitly unresolved, only **unstarted eligible work** is balanced across the available workers. Active requests and saved records are retained. Each allocation contains consecutive village blocks; the active village is preferred at its front. A free lane takes a consecutive tail block from a busier lane. Large villages can therefore use several workers without alternating villages per khata.

Each browser fetches one khata at a time, while all workers run concurrently. Direct RoR URLs avoid repeated dropdown selection and return navigation. Canonical khata text and the actual URL value remain separate; Odia labels sometimes require a different legacy wire value, obtained from migrated mappings or a verified one-time dropdown lookup. HTTP RoR fetching is disabled in normal runs.

## Recovery and completion

Browser launch, navigation/readiness/parsing, XML requests, writer acknowledgements, and shutdown have finite deadlines. Browser subprocess trees are owned by Windows Job Objects and can be killed independently. A hung worker cannot hold the whole application indefinitely.

A failed khata is deferred; other work continues. Deferred records are attempted only after discovery and the first pass drain. Three attempts in distinct browser instances are allowed, then the record is reported unresolved. Healthy browsers are recycled after 100 durably saved records with no scheduled rest. Failures across lanes trigger three independent portal checks; a confirmed outage pauses visibly and preserves work instead of exhausting all record budgets.

Pause and Stop return immediately while bounded cleanup settles. Resume restores the same session, manifests, attempts, stage and remaining work. User cancellation does not exhaust a khata failure budget. A successful append without an acknowledgement is reconciled before resuming. Storage failures pause separately from portal failures. A run with unresolved records or unknown village coverage is never labelled fully successful.

## Records, freshness, and exports

`portable_data/records/<district>/<tahasil>/<village>/ror.jsonl` preserves complete historical record versions. One writer flushes and fsyncs grouped appends before success acknowledgement; Compact JSON session journals, queue splices and atomic snapshots support recovery without repeatedly rewriting worker quotas. Indexes can be rebuilt. Torn final writes are quarantined; interior corruption is reported. An OS folder lock prevents two application writers.

Freshness is per khata for **three calendar months**, calculated in IST with month-end clamping. UTC timestamps are stored; the dashboard shows IST. A session freezes its assessment time. A new session reuses fresh successful records and fetches expired or missing ones. Failed refreshes leave the previous timestamp intact. Unknown legacy timestamps are expired.

The read-only SQLite import verified **7,079 source records and 27,989 plots**. The original `database/scraping_progress.db` remains a backup; normal scraping uses JSON. The migration report contains the verification checksum.

Of those records, 5,861 have complete matching displayed identities. The other 1,218 remain in history but require a verified refresh before freshness reuse. These historical records cover 7,078 unique khata identities; both versions of the repeated identity are preserved. Original timestamps are preserved; importing does not make a record newer.

Naturally sorted Excel is generated after completion with RoR Data, Coverage, and Unresolved sheets. Excel failure leaves records saved; Retry Excel performs no portal fetch.

## Benchmarks

```powershell
python main.py benchmark-portable --mode replay --records 8531 --html logs/portable_special_khata.html --output logs/replay.json
python main.py benchmark-portable --mode live --village-key 6/3/503 --records 15 --workers 1,7,15 --timeout 300 --output logs/live.json
python -m pytest tests -q
python launcher.py --self-test --self-test-browser
```

Benchmarks use temporary stores, preserving production records and freshness. Offline replay isolates local serialization, durable JSON capture, and optional HTML parsing. It does not measure network, browser rendering, session journaling, or export; it is a component benchmark, not a full scraper comparison.

The 1 October bounded live sample saved all 15 records at each setting, including startup and export: one worker 12.05 seconds, seven 8.89 seconds, fifteen 15.53 seconds. This small cold sample does not establish sustained full-village performance; network conditions remain part of live timings. The offline 8,531-version save replay median was 2.50 seconds; parsing the same captured one-plot HTML 8,531 times took 108.73 seconds. These values cannot be compared directly with earlier complete SQLite/CSV/JSON pipeline benchmarks.

See `INTEGRATION_HANDOFF.md` for the exact shareable source list and AI-coder instructions, and `ARCHITECTURE.md` for ownership and recovery details. Historical documentation/source is preserved under `archive/pre_portable_20261001_221627/`.
