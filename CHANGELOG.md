# v4.0.0-single — 2 October 2026

Single EXE distribution with embedded version-locked Chromium/headless shell, media/Windows tooling and custom Bhulekh icon. App-local setup reuses compatible existing runtime files, caches verified receipts, repairs only missing/changed files, and falls back to a bounded matching Playwright download only when embedded resources are unavailable. No recurring online browser update check. Source startup remains unchanged; no captured records or API key is distributed. Installed the reusable SKS EXE Export skill.

# v4.0.0-ui2 — 2 October 2026

Fix duplicate launches competing for the same saved-data folder: reopen the existing local dashboard, display initialization failures with recovery controls, disable Start while unavailable, and preserve event listening if loading session history fails. Startup can reconnect after the owning application closes. Saved records, previous sessions, scraper/worker/parser/store/migration/export logic and the operating-system writer lock remain unchanged.

# v4.0.0-ui1 — 2 October 2026

Presentation-only update: supplied cream/charcoal/terracotta design; restrained accessible animation; New session default; explicit Select all/Deselect all; Odia (English) village labels and English/Odia/code search; batched GLM-5.3-Flash offline label cache and English catalog Excel columns; combined/per-village Excel choice with saved paths and Download/Open file/Open folder. Additional exports use saved copies in an isolated process. Existing core files and records are preserved. No AI key is bundled and no AI requests occur during scraping.

# v4.0.0 — 2 October 2026

Portable JSON capture and verified read-only SQLite migration; full local Odisha catalog; streaming two-stage village/khata dispatcher with seven default/max fifteen browsers; contiguous village affinity; encoded direct URLs and verified Odia wire aliases; isolated subprocess supervision, bounded recovery, deferred three-instance attempts and outage pause; per-khata three-calendar-month freshness/history; single-page dashboard, resumable sessions and final Excel; isolated benchmarks and versioned portable packaging.

Previous source/docs retained in archive/pre_portable_20261001_221627. Earlier entries below are historical.

---

# CHANGELOG - Bhulekh Odisha Scraper

## [v3.2 browser rounds update] 01/10/2026

- Browser is the production default; five concurrent workers are the default and current maximum.
- One attempt per khata per round; unresolved original targets are repartitioned after all lanes and submitted durable writes finish. Successful targets are skipped, including force runs.
- Healthy browser sessions persist across rounds. Failed sessions are discarded; failed discovery and interrupted workers are recovered in later rounds.
- Browser rounds continue until complete or user stop/pause. Whole-round zero progress triggers an interruptible backoff, not repeated immediate khata retries or automatic worker reduction.
- Added integration handoff documentation and a source/tests/catalog/SQLite snapshot package for the target UI application.
- Preserved HTTP tools as experimental; the 879-khata HTTP-only run took 677.66 s versus an earlier browser run's 411.7 s under different network conditions.

## [v3.1 HTTP update] 01/10/2026

- Enabled automatic HTTP fetching for village 121 after 100 independent live browser matches; retained per-village/profile gating and browser fallback.
- Added one bounded HTTP connection recovery using refreshed WebForms state; a validated result survives a failed return request without another fetch.
- Added a fair benchmark with identical adjacent AB/BA record blocks, reversed order on the next round, fixed concurrency/storage, strict parity and durable saving in disposable databases.
- Added captured-HTML replay with external traffic blocked to separate rendering/parsing from live network/server effects; startup, exports, request timing and recoveries are reported separately.
- Added HTTP verification/benchmark command support to the executable. Worker scheduler, counts, maximum of five, and batches remain unchanged.
- Confirmed the latest three-worker browser run saved 879 khatas with zero failures in 411.7 seconds. A 40-result-per-engine pilot had complete parity but mixed speed results.
- Passed 54 tests, including connection loss after server processing and preservation of an already validated result.

## [v3.1] 30/09/2026 — Shared khata batches and durable capture

- Replaced village-sized scheduling with discovery and atomic batches of real khata identifiers; several workers can share a village.
- Added explicit browser states, postback waits, identity verification, session recovery, failure screenshots and phase timing.
- Added bounded dedicated persistence writer, WAL/FULL batched commits and indexes; saved records survive export errors.
- Added observed HTTP protocol replay and a strict 100-record browser parity gate, with browser fallback. Live portal verification has not passed; HTTP remains gated.
- Benchmarked 8,531 records three times per storage format, including recovery and CSV/Excel; selected SQLite (median 13.71 s).
- Added migration compatibility, reordered-option protection, multi-worker progress, resume/force retry protection, storage/live benchmark commands and regression coverage.
- Disabled success-count cooldowns by default. Updated launchers and packaged assets for Playwright 1.58.
- Preserved original database/source and previous executable in the upgrade archive.

## [v3.0] 14/06/2026 - Playwright dashboard rebuild

- Added selected-village scraping and Excel/CSV village upload preview.
- Upload preview now auto-selects single-match villages and shows a tahasil picker for ambiguous village names.
- Added upload-preview checkboxes plus Select uploaded/Clear uploaded controls, and made Start selected include ticked upload rows.
- Added worker cooldown controls to reduce retry storms and portal/session instability.
- Added frozen-run recovery, startup cleanup for interrupted workers, and max job attempts to prevent one bad chunk from blocking progress.
- Replaced the old Selenium/Tkinter runtime with FastAPI + Playwright modules.
- Added 5-village job queue, worker status, app logs, normalized RoR tables, and alias fields.
- Added English offline alias generation for Odia village search.
- Added modern local dashboard and CLI commands.
- Preserved legacy code and outputs in archive folders.
