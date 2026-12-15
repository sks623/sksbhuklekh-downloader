# Session index

## 2 October 2026 — UI, startup recovery and single-EXE distribution

Completed the Odia/English search UI and verification workbook, preserving scraper/storage code. Fixed competing source launches and blocked initialization feedback; all three original sessions remained visible. The user confirmed normal scraping works.

Packaged a single EXE with version-locked Chromium/headless shell, complete application runtime and original Bhulekh icon. Compatible existing runtimes are reused; only missing/changed files are restored. No recurring download/update check, global Chrome replacement or recipient Python setup. Captured records and credentials are excluded; portable_data remains writable beside the EXE.

Created and installed the validated SKS EXE Export skill, including dependency audit, runtime template and Playwright/Selenium guidance. Final regression suite: 108 passed. Isolated EXE-only testing on this Windows computer removed developer/runtime paths and blocked downloads; cold/warm setup, browser/writer operation, file repair, empty sessions and duplicate launch passed. A genuinely different Windows machine was not available. See TODO_SINGLE_EXE.md and logs/single_exe_verification.json for final artifacts/evidence.

| Session | Result |
|---|---|
| 1 October 2026 — portable v4 | Implemented approved two-stage village assignment, JSON migration/storage, direct browser fetching and bounded supervision; current details below |
| 1 October 2026 — browser rounds/HTTP | Historical summaries retained below |
| 30 September 2026 — initial speed upgrade | Historical summaries retained below |

# Portable v4 — 1–2 October 2026

Latest plan is implemented in the portable backend: seven browsers default, configurable one to fifteen; two XML discovery lanes; whole-village initial assignment; balanced unstarted work after discovery; contiguous village blocks and active-village preference. Direct Playwright URLs are production; HTTP RoR remains disabled.

One JSON writer fsyncs before acknowledgements, with delta session journals/atomic snapshots and rebuildable indexes. Source SQLite import verified 7,079 historical records and 27,989 plots; original retained. They cover 7,078 unique khata identities; both versions of the one repeated identity are preserved. Complete displayed identities match for 5,861 rows; 1,218 older rows require refresh before reuse. Three-month per-khata freshness uses calendar arithmetic in IST. The real dashboard session reused all 879 fresh records and exported Excel without another RoR fetch.

Hard subprocess deadlines/Windows Job Objects isolate hangs. Failed records are deferred until first-pass completion, then up to three distinct browsers; portal-wide failures receive three health checks and pause. A fault test caught a hung-writer reconciliation delay; recovery now kills/reopens the writer before scanning durable records. Copy-folder resume/freshness and active-village affinity tests were added.

Canonical Odia khata labels and portal wire values are separated. A real special-khata request with verified wire mapping matched all previous fields and plot rows. Screenshot outputs/portable_dashboard_final.jpg records the simplified interface.

Isolated bounded sample: all fifteen khatas saved at each count; one worker12.05s, seven8.89s, fifteen15.53s including startup/export. Offline8,531-version JSON replay median2.50s, repeated one-plot HTML parsing108.73s. These are limited measurements, not a full-village speed promise or an equivalent complete-pipeline storage ranking.

Detailed integration prompt/file list is INTEGRATION_HANDOFF.md. Source/docs backup archive/pre_portable_20261001_221627. Final validation: 94 full-suite tests passed; 33 final focused portable tests passed, including concurrent Start rejection. Live same-browser cross-village requests matched all fields and plots, including a 211-plot record. Queue splices and atomic journal compaction prevent growing quota rewrites; repeated user pauses do not exhaust a khata failure budget. The final release is dated 2 October 2026. Package evidence is recorded in logs/release_portable_v4.json.

---

# Browser defaults and deferred retry rounds — 1 October 2026

The latest user instruction supersedes the earlier restriction on changing workers. Browser is now the production default in the controller, API, CLI, dashboard, and saved settings. Five concurrent workers are the default and supported maximum. The user wants one attempt per khata per round, with failed/missed original targets repartitioned only after every worker finishes and submitted writes are durable. Rounds continue until complete or stopped/paused; zero-progress rounds back off interruptibly. Healthy sessions persist; broken sessions are closed and rebuilt for later records. Failed discovery and interrupted jobs are included in later rounds. SQLite storage errors stop the run instead of triggering portal retries.

The additive run columns `retry_round` and `round_active` prevent false completion between passes and expose the pass number. Retry batches fan out small remaining sets across the available lanes. Completed force-run targets are excluded through last_run_id; missing-only/failed-only runs retain their original scope. Prior failed jobs become cancelled/superseded while errors remain available in history.

`INTEGRATION_HANDOFF.md` documents exact files, path/catalog requirements, a copyable AI-coder prompt, backend service ownership, and UI acceptance checks. The handoff ZIP contains source, tests, documentation, requirements, mapping, and a consistent SQLite snapshot. Prior source/database/executable backup: `archive/browser_rounds_20261001_100038/`.

Completed benchmark before these changes: browser whole run 411.7 s; paired first-round browser 846.56 s vs HTTP 1150.61 s; final HTTP-only whole run 677.66 s, all 879 records/2723 plots matched, 17 recoveries. Timing bases/network conditions differ. No five-worker full-village speed claim has been established. HTTP certificates remain stored for explicit experimental tools but normal browser runs do not consume them.

Validation: 61 tests passed; frozen v3.2.0 package and real Chromium/parser smoke passed. Rebuilt `dist/BhulekhScraper.exe` and `dist/BhulekhScraper-v3.2-browser.exe`. Deliverables: `INTEGRATION_HANDOFF.md` and `handoff/BhulekhBrowserBackend.zip`. Existing 2,097 RoRs/10,873 plots are hash-identical; SQLite quick_check is OK.

---

# HTTP update — 1 October 2026

The user authorized HTTP enablement and fair benchmark tooling, while explicitly prohibiting worker scheduling changes. `src/worker.py` is unchanged (SHA256 c497369c26271e81dbca65255b22f6717e21f2438e450a18505a499bd91238b7); default workers remain three, maximum five, with shared 100-khata batches. No automatic worker/engine performance tuning was performed.

Latest run 9: village 121, ଅର୍କାବାହାଲି, 879 khatas, three workers; all 879 durably saved, zero failures, 411.7 s including final exports. Current production database has 2,097 RoR and 10,873 plot records.

HTTP verification passed 100 independent live browser comparisons for village 121. Setting `http:121` is verified with fingerprint 83fd6446f539d2bf897fd451893e85409e907401943f35a3640ff25d0f3ca47d; the observed return request remains enabled. Automatic mode now uses HTTP for this village after session setup. Other villages require their own gate. Do not force certificates or treat fallback fetches as HTTP in benchmarks.

HTTP now refreshes browser selection/form state once after a transient connection loss. It does not blindly replay uncertain POST tokens. If the RoR was already parsed and validated and only the return failed, it preserves that data without re-fetching the record. Repeated network failures and identity errors retain existing browser fallback.

New `benchmark-http` compares identical adjacent blocks in alternating browser/HTTP and HTTP/browser order, reversing each block's order on repeat two. It fixes worker count/storage, counts durable results, includes recoveries in elapsed time, excludes setup/warmup and exports into separate fields, and refuses mismatches. Production records and tuning settings are untouched. Request timings are diagnostics with different browser/API bases and must not be subtracted from parallel wall time.

It also replays the same captured response HTML with external requests blocked, comparing browser rendering/extraction to direct parsing plus identical persistence. This is a component benchmark; it excludes live transport, WebForms navigation/return, and server capacity. The initial replay pilot preceded an explicit zero-delay scheduling yield; processing medians remain useful (115 ms browser, 28 ms direct parsing), while small-block durable totals include a two-second flush deadline.

Pilot report `logs/http_comparison_121.json`: 20 spread-out khatas, three workers, two rounds, 40 matches per engine. Live block totals: browser 56.246 s, HTTP 62.444 s, including one HTTP recovery. HTTP was faster in the second round but not overall. Full-village HTTP superiority remains unproven; the new command lets the user measure it fairly.

Validated 54 tests, source and frozen package/browser smoke, and frozen HTTP CLI help. Rebuilt `dist/BhulekhScraper.exe` and `dist/BhulekhScraper-v3.1-http.exe`; release checks/hashes are in `logs/release_http_20261001.json`. All 2,097 RoR and 10,873 plot records hash-identically to the pre-update database. Backups before this update are in `archive/http_upgrade_20261001/`. The executable supports `benchmark-http` and `verify-http`; README contains the exact commands. Restart the dashboard to load the new HTTP recovery code, select village 121, and Force re-scrape to fetch already completed records.

The proposed future formula `min(15, ceil(N/500))` is feasible as a target, not a strict maximum when N exceeds 7,500. It gives 10 workers for 5,000, 15 for 7,500, and 15 averaging 533–534 records for 8,000. More workers can overload local browsers or the portal; capacity must be measured with independent sessions. No implementation of that proposal was authorized or made.

---

# Session summary — 30 September 2026

User approved implementing the speed/reliability plan. v3.1 uses shared batches of 100 actual khata IDs, three independent persistent browser sessions by default, explicit navigation recovery, a dedicated durable writer, and final exports outside the fetching loop. Stable values replace option position as identity. Existing records and old CHECK constraints are preserved by additive migrations.

SQLite won the full 8,531-record/62,271-plot replay, three repetitions per candidate, including resume, normalization and CSV/Excel. Medians: SQLite 13.713 s, JSONL 15.794 s, CSV 19.194 s. Saved selection is SQLite. Raw append time alone was not the decision metric.

The five-record browser pilot completed in 56.5/43.0/34.6 s with one/two/three workers. Five workers had a startup timeout. No production tuning was saved because at least 100 correct records per configuration are required.

HTTP replay supports actual AJAX redirect and return sequences with browser-associated cookies. Local 100-record parity passes. Live portal comparisons reached 14 matches before return timeouts; the no-return variant failed too. The live certificate remains unverified, so production falls back to Playwright. Re-run `python main.py verify-http --village-id 335 --with-return --parallel 1` when responsive. Do not force-enable HTTP or claim sustained full-village throughput.

Original snapshot: 1,218 RoR and 8,150 plot records. Backup: `archive/speed_upgrade_20260930/scraping_progress_before.db`; source archive: `source_before.zip`. Live pilots and verification do not save fetched land records into the production database.

Validation includes the current pytest suite, real Chromium/HTTP fixture, storage replay, SQLite integrity/record preservation, JavaScript syntax and frozen executable smoke checks. See README for operating commands and ARCHITECTURE for recovery details. Historical notes under notes/ remain for reference.

## Final release verification

The full current suite passed 46 tests; the additional real-khata-label regression passed separately (47 passing tests in total). JavaScript syntax, source browser smoke, frozen dashboard imports/assets and frozen Chromium/parser smoke passed. SQLite quick_check is OK and all 1,218 RoR/8,150 plot records hash-identically to the original backup.

Rebuilt executables: `dist/BhulekhScraper.exe` and `dist/BhulekhScraper-v3.1.exe`. The old executable is preserved as `archive/speed_upgrade_20260930/BhulekhScraper-v3.0.exe`. Release hashes and checks are recorded in `logs/release_v3_1.json`; build output is in `logs/build_v3_1.log`. The optional `--self-test --self-test-browser` package check uses a temporary test database and the installed matching Chromium cache.
