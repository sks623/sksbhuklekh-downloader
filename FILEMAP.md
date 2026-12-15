# File map — active v4.0.0

Single EXE packaging: `src/bundled_runtime.py` performs app-local reuse/setup/repair without changing scraper logic. `scripts/build_single_payload.py` packages the pinned Chromium directories into `assets/packaging/browser-runtime.zip` with a manifest. `scripts/build_app_icon.py` generates the app icon. `BhulekhScraper-Single.spec` and `build_single_exe.bat` build the one-file distribution. `scripts/verify_single_exe.py`, `tests/test_bundled_runtime.py`, `TODO_SINGLE_EXE.md`, and `notes/SINGLE_EXE_RUN.md` document and verify cold/warm/repair behavior. Startup repair is in `src/startup_instances.py` and the launcher/web presentation adapter; the actual scraper/store remain unchanged.

UI update additions: `src/english_labels.py` enriches presentation copies from `data/english_names.json`; `src/presentation_api.py` provides UI-only catalog/session/export routes; `src/presentation_exports.py` produces English-labelled combined/per-village workbooks in a separate process. `scripts/build_english_catalog.py` builds the credential-free label cache; `odisha_bhulekh_codes.xlsx` provides manual verification. `BhulekhScraper-UI.spec`/`build_ui_exe.bat` build the UI update. `TODO_UI.md` records validation and `notes/UI_DESIGN_PLAN.md` captures the visual contract. The protected controller/dispatcher/browser/store/parser/migration/original export/launcher remain unchanged.

| File | Responsibility |
|---|---|
| main.py, launcher.py | Source/frozen entry point, freeze_support, root/browser paths, local dashboard and smoke check |
| src/web.py, src/portable_web.py | Single-page FastAPI app, lifecycle, catalog/session/progress/export APIs |
| src/catalog.py | Bundled hierarchy, XML khata discovery and validation |
| data/odisha_catalog.json | Versioned 30-district/317-tahasil/51,826-village catalog derived from supplied Excel |
| src/dispatcher.py | Whole-village stage, balanced remaining tasks, village affinity and deferred retries |
| src/portable_controller.py | Session ownership, subprocess lifecycle, deadlines, health checks and progress |
| src/portable_processes.py | Spawned browser/XML/writer RPC and Windows process-tree containment |
| src/direct_browser.py | Direct RoR URL, canonical/wire mapping, displayed identity checks, dropdown fallback |
| src/playwright_scraper.py | Explicit-wait dropdown page object used only for discovery fallback |
| src/ror_parser.py, src/config/selectors.py | HTML fields/plots and identity parsing, portal selectors |
| src/portable_store.py | JSONL durability, lock, history/freshness, snapshots/journal/index recovery |
| src/portable_migration.py | Restartable read-only import of preserved source SQLite |
| src/portable_export.py | Naturally sorted Excel with coverage/unresolved sheets |
| src/templates/portable.html, src/static/portable.css, src/static/portable.js | Single-page local dashboard |
| src/portable_benchmark.py, src/portable_probe.py | Isolated component/live benchmarks and bounded developer probes |
| tests/test_portable.py, tests/test_portable_processes.py, tests/test_web_upload.py | Current scheduling, durability, recovery, migration compatibility and API tests |
| BhulekhScraper.spec, build_exe.bat, src/package_portable.py | Versioned frozen executable and portable runtime/data packaging |
| portable_data/ | Authoritative writable records, manifests, sessions, indexes and exports |
| database/scraping_progress.db | Preserved legacy SQLite source/backup; not used for normal capture |
| outputs/portable_dashboard.png | Verified dashboard screenshot |
| logs/portable_*.json | Inspectable benchmark/probe results |
| INTEGRATION_HANDOFF.md | Exact source-sharing and replacement-UI integration contract |
| archive/pre_portable_20261001_221627/ | Pre-v4 source/documentation backup |
| src/worker.py, src/db.py, old HTTP modules | Preserved legacy implementation and regression tests; not production entry path |
| old_code/, notes/, old_outputs/ | Historical Selenium implementations and earlier notes |
