# Bhulekh Portable v4: integration handoff for the target application's AI coder

## UI update contract (2 October 2026)

Share `handoff/BhulekhPortableBackend-v4.0.0-ui2.zip` for this UI update. It adds `src/english_labels.py`, `src/presentation_api.py`, `src/presentation_exports.py`, `data/english_names.json`, `scripts/build_english_catalog.py`, `tests/test_presentation.py`, `BhulekhScraper-UI.spec`, `build_ui_exe.bat`, `TODO_UI.md`, `notes/UI_DESIGN_PLAN.md`, and the verification catalog Excel to the file list below. `portable_web.py` registers the additive router; original capture endpoints and core ownership remain unchanged.

The ui2 startup repair adds `src/startup_instances.py`, `tests/test_startup.py`, and `TODO_STARTUP_FIX.md`. The launcher checks bounded localhost health endpoints for the same canonical data folder and reuses a ready dashboard. GET `/api/ui/startup` reports folder identity, path, readiness and startup error; GET `/api/ui/startup/owner` locates its ready local dashboard; same-origin POST `/api/ui/startup/retry` retries the original controller initialization after the owner closes. Do not bypass FolderLock or discard saved sessions. Keep event streaming alive even if session-history loading fails; disable Start/Resume while initialization is unavailable and default to New session after reconnect.

Keep Odia names and composite village codes as authoritative identity. Display `village_name (village_name_en)` and filter English/Odia/code locally. English labels are precomputed GLM-5.3-Flash transliterations, with one spelling per unique source name. No provider key may enter frontend code, source bundles or EXEs. The catalog Excel contains English columns for human review; editing that Excel alone does not change the bundled JSON labels.

Default the session selector to New session; do not auto-load historical output. Provide Select all/Deselect all, combined/per-village Excel choice, visible saved paths, Download/Open file/Open folder, and Download all ZIP for per-village output. The cream/charcoal/terracotta design and animation guidelines are in `notes/UI_DESIGN_PLAN.md` and `DESGIN CUES.md`.

Use `/api/ui/catalog/districts`, `/tahasils?district_code=...`, `/villages?district_code=...&tahasil_code=...` for enriched display copies. `/api/ui/sessions/{id}` adds village summaries without changing assignments. Store the export choice via GET/POST `/api/ui/exports/{id}/choice`; list files via GET `/api/ui/exports/{id}?mode=combined|per_village`; POST `/prepare` with `{mode:...}` after capture settles. GET `/download/{token}?mode=...` downloads a manifest-listed artifact. POST `/open` with `{mode:...,token:"folder"|file_token}` opens only validated local saved paths. Opening controls are same-origin Windows actions, never arbitrary paths.

Export preparation runs in a separate bounded process using copies of saved session/record data. It extends the original generator's results with English display columns. It cannot fetch records, change freshness or alter retry status. Leave the original `SORTED_ROR.xlsx` intact. Upgrade by replacing the EXE after shutdown while preserving the installation's existing `portable_data` folder.

Updated 2 October 2026. This is the current contract, superseding the historical five-worker SQLite handoff. The goal is fast concurrent scraping, bounded recovery, and honest target coverage in a different program with its own UI.

## 1. What to share

For running on another Windows computer, share the complete `dist/BhulekhPortable-v4.0.0_20261002.zip`. It includes the versioned EXE, matching Chromium, portable JSON data and operating instructions. Copying only the EXE cannot transfer records or Resume state.

For another AI coder, share `handoff/BhulekhPortableBackend-v4.0.0.zip`. This contains the following source layout, documentation, catalog and focused tests. It excludes captured personal land-record data, old Selenium code, historical SQL/HTTP engines, build caches and browser binaries. Supply `portable_data/` separately only if that integration needs your saved records/sessions. The original SQLite database is needed only for an explicit legacy import and should remain backed up.

```text
target-project/
  main.py
  launcher.py
  requirements.txt
  pytest.ini
  BhulekhScraper.spec
  build_exe.bat
  start.bat
  README.md
  INSTRUCTIONS.md
  INTEGRATION_HANDOFF.md
  ARCHITECTURE.md
  FILEMAP.md
  AGENTS.md
  DECISIONS.md
  CHANGELOG.md
  SESSION_SUMMARY.md
  data/
    odisha_catalog.json
  src/
    __init__.py
    web.py
    portable_web.py
    catalog.py
    dispatcher.py
    portable_controller.py
    portable_processes.py
    portable_store.py
    portable_migration.py
    portable_export.py
    direct_browser.py
    playwright_scraper.py
    ror_parser.py
    portable_benchmark.py
    portable_probe.py
    package_portable.py
    config/
      __init__.py
      settings.py
      selectors.py
    templates/
      portable.html
    static/
      portable.css
      portable.js
  tests/
    test_portable.py
    test_portable_processes.py
    test_web_upload.py
```

The supplied Excel is already converted to a versioned catalog. It is not required at runtime. `playwright_scraper.py` remains necessary for bounded dropdown discovery fallback; it is not the per-record fetch engine. `src/worker.py`, `src/db.py`, `src/http_scraper.py` and historical CLI commands must not be wired into the new application's production path.

## 2. Exact instructions to give the AI coder

Copy this brief with the source bundle:

> Integrate this portable Bhulekh backend into our application's UI. Keep the existing PortableController/Dispatcher/ProcessClient/JsonStore ownership and durability boundaries. Use direct-URL headless Playwright for RoR; do not enable experimental HTTP RoR or old Selenium/SQLite scheduling.
>
> Default to seven simultaneous browser workers, configurable from one to fifteen. This means independent live browser subprocesses running concurrently, each with sequential requests in its own session. It does not mean awaiting each worker's whole quota in order. Two independent bounded XML discovery lanes may run alongside scraping.
>
> Stage A: as a complete village manifest arrives, validate/save it, apply per-khata freshness, then assign its eligible khatas to the next free worker. Give each worker one whole village at a time. Additional ready villages queue. Free workers take the next ready village immediately while other discovery continues. Fully fresh villages do not need a browser.
>
> Stage B: after all selected villages have a validated manifest or a terminal discovery failure, balance only unstarted eligible work among the configured available workers. Preserve active requests, committed records and fresh reused records. A worker finishes its current khata and saves it before taking its new allocation. Never wait for all active requests to finish just to rebalance pending work.
>
> Keep khatas from a village consecutive within each lane and prefer the worker's current village. Avoid alternating village 1, village 2, village 3, village 1 per record. Split a large village into consecutive blocks when needed for balance. An idle worker may take an unstarted tail village block from a busier worker. Do not steal an active request or duplicate assignment.
>
> Discover actual identifiers through KhatiyanUnicode; never infer numeric ranges. Keep canonical text and portal request value separately, preserving 0, slash/dot suffixes and Odia identifiers. Use verified cached mappings or a one-time dropdown comparison for non-ASCII identifiers whose URL wire value differs. Validate district, tahasil, village and khata on each result before saving.
>
> All network/browser/storage operations need hard wall-clock deadlines in owned subprocesses. Loading/navigation must not reset a timeout. On a hung browser, terminate only its owned process tree, defer the unfinished khata and continue the other lanes. One failure must not freeze the UI or controller. On a storage timeout kill/reopen the writer and reconcile durable records; pause rather than spend a portal retry budget.
>
> Try a khata once during the first pass, then defer misses until discovery and first-pass requests/writes drain. Allow at most three attempts in distinct browser instances. Exhausted records are unresolved. Three failed independent health checks after errors across lanes pause a confirmed portal outage and preserve budgets. Recycle a browser after 100 durably saved records without a fixed sleep/rest.
>
> Store authoritative data as portable JSON Lines with a single fsync-acknowledging writer, delta session journals, atomic snapshots and rebuildable indexes. Preserve old record versions and original legacy timestamps. Use an OS folder lock. Import old SQLite read-only only when needed; verify counts/checksum before declaring migration finished. Keep the original backup.
>
> Freshness is per canonical khata for three calendar months, calculated in IST with month-end clamping. Store UTC/display IST. Freeze assessment time when a session starts; failed refresh must not advance freshness. New Session checks selected villages anew and reuses fresh records; Resume restores the same session's manifests, stage, attempts and durable remaining work after restart or folder transfer.
>
> Replace only the UI/API adapter as appropriate. Show complete village names and codes, search/multiselect/Select All/Clear, worker count, New Session/Resume/Start/Pause/Stop, assignment stage, provisional discovered totals, reused/newly saved/remaining/unresolved, and per-worker village/khata/phase/restarts/IST time. Selections can span tahasils using composite village keys. Never present failed discovery with unknown khata count as zero or completed coverage.
>
> Generate naturally sorted Excel with coverage and unresolved sheets at completion. Export errors must leave scrape success intact and be retriable without a portal fetch. Bundle the versioned EXE, compatible Chromium and writable portable_data folder. Run the focused tests and process/browser smoke tests, then bounded live validation. Do not promise a sustained speedup based on the small 15-record sample.

## 3. Service boundary

Create one controller for the entire backend/application lifetime, not one per UI request. Start/Resume are serialized in the backend so duplicate concurrent requests cannot create a second browser pool:

```python
controller = PortableController(data_folder)
await controller.open()  # exclusive folder lock and writer
selected = Catalog().select(["6/3/503", "6/3/502"])
session_id = await controller.start(selected, PortableConfig(workers=7))
progress = controller.progress()  # synchronous in-memory snapshot
controller.request_stop(paused=True)  # immediate; cleanup settles independently
await controller.resume(session_id)  # after settling finishes
await controller.close()  # bounded application shutdown
```

Run the controller on its own stable asyncio loop. The UI thread must marshal requests to it. Never nest `asyncio.run()` per click. Do not launch browsers directly in UI callbacks or open JsonStore from multiple writers. The writer subprocess is the sole mutator; use its bounded RPC for sessions/exports/migration. Every Windows/frozen entry point must call `multiprocessing.freeze_support()` under its main guard before launch. Preserve ProcessClient's spawned process gate and Job Object ownership.

`progress().settling` tells the UI that writes/processes/export are still settling after a terminal or paused status. Disable new-run/resume controls until it clears. A stopped session remains resumable. Cancelling an unfinished request for Pause/Stop does not consume its portal failure budget. Completed sessions reject ordinary Resume; explicit Retry unresolved resets only exhausted tasks/failed discovery for another attempt cycle. Do not reset successful timestamps on retry.

## 4. Existing REST contract

| Method and path | Purpose / payload |
|---|---|
| GET /api/catalog/districts | District code/name list |
| GET /api/catalog/tahasils?district_code=6 | Tahasil code/name list |
| GET /api/catalog/villages?district_code=6&tahasil_code=3 | Full village descriptors with names and composite codes |
| POST /api/sessions/start | `{"village_keys":["6/3/503"],"workers":7}` |
| POST /api/sessions/resume | `{"session_id":"32-character hex ID","retry_unresolved":false}` |
| POST /api/sessions/pause | Empty object; prompt response |
| POST /api/sessions/stop | Empty object; prompt response |
| GET /api/sessions | Earlier session summaries |
| GET /api/progress | Session summary, metrics, worker rows, settling, error |
| GET /api/events | SSE progress snapshot each second |
| GET /api/exports/{session_id} | Download local sorted Excel |
| POST /api/exports/{session_id}/retry | Retry export after the current run settles |

Catalog rows use string codes. Village identity is district/tahasil/village together, not village code alone. Selection keys are checked against the bundled catalog. Use the code values, not option positions. Start worker counts outside 1..15 are rejected.

Progress metrics: `assigned` includes every discovered canonical khata; `reused` is fresh successful history; `saved` is newly durable work in this session; `remaining` excludes exhausted unresolved records; `unresolved` counts known failed records; `villages_unresolved` counts unknown discovery coverage. `provisional` is true before discovery completes. Completed-with-unresolved is a finished attempt cycle, not complete data coverage.

## 5. Persistence and migration contract

Copy the complete closed `portable_data/` folder. Its record/journal IDs and code identities have no machine-specific path dependency. Saved export metadata may contain an old path, but download uses the current folder and can regenerate the export locally.

A record contains schema_version, record_key, version_id, canonical khata, source_value/request_value, village descriptor, session_id, source_url, fetched_at, expires_at and complete data/plots. Fetched timestamps are successful fetch times. Preserve blank fields and valid zero-plot records. Do not change khata meaning by converting it to an integer.

Acknowledgement means record lines were flushed/fsynced. A queued but uncommitted task remains eligible. Recovery scans complete JSON lines, quarantines torn last writes, rejects interior corruption, and reconciles results by session/record identity. Journal task deltas and queue splices are fsynced before acknowledgement; journals compact only after a durable snapshot, and recovery replays newer revisions; indexes are rebuildable, not a separate authority. Never overwrite the growing history with a new array per save.

Migration is the only SQLite dependency of the new backend. It takes a read-only coherent snapshot, preserves original timestamps and plots, uses deterministic version IDs, and verifies records/plots/checksum. The delivered local import has 7,079 records/27,989 plots. The mapping of historical source rows to district6 follows the old application's actual supported district; extend and verify mapping if importing a different application's schema.

Migration schema 2 marks actual displayed identity verification separately from count/checksum verification: 5,861 source records match all four identity fields; 1,218 lack complete displayed identity and require refresh before reuse. The source contains 7,078 unique khata identities; retain both historical rows for the one repeated identity. Never synthesize a displayed identity from requested catalog values. Preserve these older versions and timestamps. A version-1 import upgrades idempotently without changing the source database.

## 6. Deadlines and process supervision

Default deadlines: XML 15s; launch 20s; record 30s combined; dropdown fallback 90s; graceful close 5s; writer 10s. Parent deadlines apply even when Playwright or urllib keeps moving/loading. Health requests 15s with interruptible 15s backoff. Export 120s, outside capture. The app-close coordinator wait is bounded at 12s before force cleanup.

Never replace these with unlimited waits, networkidle on every page, immediate retry decorators or success-count sleeps. Fixed sleeps in historical Selenium docs are not active requirements. A browser slot includes a persistent idle browser and borrowed fallback/check browsers, keeping the real browser count bounded. XML processes and the writer do not count as browser workers.

## 7. Acceptance checks for the target UI

- First/second ready villages reach different free workers; scraping starts before all manifests are known.
- More than seven ready villages queue; finished lanes take the next village during discovery.
- One discovery-to-balanced transition; active tokens/committed results unchanged; only remaining eligible work reallocated.
- Example 2,500 total minus 350 saved gives 2,150 pending: 308 for one lane, 307 for six, absent fresh/active work.
- Every allocation keeps a village contiguous and puts active-village work first when available; stealing transfers only unstarted contiguous blocks.
- Canonical Unicode/wire alias cannot attach another khata's data. All displayed identities must validate.
- Hangs in launch/navigation/readiness/parsing/XML/close/writer cannot freeze progress or controls. Owned child trees are killed, healthy lanes continue.
- Three separate-browser failures become unresolved; confirmed outage pauses after exactly three health checks without burning all budgets.
- Recycle after 100 acknowledged records retains pending assignments and has no fixed rest.
- Crash or Pause/Stop after an uncertain ACK reconciles complete durable records without duplicate writes.
- Three-month freshness covers leap years/month ends; copied-folder resume preserves session stage/assessment/history.
- Export locking/error affects only export; no repeated portal fetch for saved records.
- UI values/text are escaped; Excel portal fields are guarded against formula execution.

Run `python -m pytest tests/test_portable.py tests/test_portable_processes.py tests/test_web_upload.py -q`, `python launcher.py --self-test --self-test-browser`, JavaScript syntax checks and an actual UI run. The full original project also retains historical regression tests.

## 8. Benchmark interpretation

Live trial: 15 records each, 1/7/15 workers, all correctly saved; 12.05/8.89/15.53 seconds including startup/export. These are cold bounded samples with live network variation, not full-village guarantees. Extra browsers can add CPU/RAM/startup/portal contention, so fifteen is a cap rather than an automatic fastest setting.

Offline replay: 8,531 record versions using 7,079 distinct source records; median 2.50s for serialization/durable JSON appends/indexes, plus 108.73s to parse the same captured one-plot HTML 8,531 times. It isolates those components only and excludes browser rendering, network, queueing, session journaling and export. Use broader plot-count fixtures and longer live runs before selecting sustained production concurrency. Fresh reuse must be reported separately from newly fetched records.

The package was checked locally with its bundled runtime. A physical second computer is still a deployment check for the recipient; do not describe same-machine copied-folder tests as proof of all other machines.
