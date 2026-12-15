# UI update checklist — 2 October 2026

Startup follow-up: see TODO_STARTUP_FIX.md. ui2 repairs competing launches and session-history/startup feedback; the launcher and web startup adapter now handle reconnection. The scraper/storage engine and original captured records remain unchanged. Current upgrade and source bundles end in ui2; ui1 is retained as an older release.

The working scraper, dispatcher, controller, browser/process recovery, catalog source, persistence, migration and existing export generator are protected by recorded SHA-256 checksums. Changes are limited to presentation, additive catalog/export adapters, documentation and packaging.

- [x] Read DESGIN CUES.md and the supplied dashboard mockup; back up current UI and record protected-file checksums.
- [x] Apply the frontend-design skill; implement cream/charcoal/terracotta layout with Designed by SKS.
- [x] Add functional animations, keyboard focus and reduced-motion support; leave the lower panel blank before a run.
- [x] Make New Session the default; load previous sessions only when deliberately selected.
- [x] Provide explicit Select All and Deselect All controls.
- [x] Use GLM-5.3-Flash to transliterate every village name; cache English names beside Odia names and enable English/Odia/code search.
- [x] Add English names beside the original Odia columns in the catalog Excel; verify all original names/codes and all 51,826 village entries.
- [x] Provide All villages in one Excel file / One Excel file per village choices.
- [x] Display the actual saved export path; provide Download, Open File and Open Folder controls.
- [x] Test UI/search/session/export flows; verify protected core files remain byte-for-byte unchanged.
- [x] Rebuild the portable executable and integration source bundle; verify both and report results item by item.

API credentials must remain outside source files, logs, browser code and release artifacts. English transliterations are search labels, not replacements for authoritative Odia names or village codes. This is a one-time catalog build, with no AI calls during scraping.

UI validation: 100 tests passed. Desktop and compact layouts inspected; English search returned two Govindpur rows; Select all selected all 299 populated villages and Deselect all cleared them. An explicitly selected completed 879-khata session produced both export layouts, preserving its committed status. The village workbook download succeeded, and the browser console had no errors. Protected core checksums match for all 12 files. Preview data lives under outputs/ui_preview_data; the running application's data folder was not used for UI tests.

Final validation: 100 tests passed, including folder transfer and Windows file/folder opening targets. GLM-5.3-Flash completed 40,182 unique place labels, covering every one of the 51,826 village entries plus 317 tahasils and 30 districts. The catalog Excel preserves every original cell value/style, hidden row, filter criterion and frozen pane. The original workbook is backed up in archive/pre_ui_20261002_093745. The new frozen EXE passed writer/browser smoke tests and regenerated the 879-khata village workbook through its separate export subprocess. The legacy SQLite checksum is unchanged. No provider credential is present in generated sources/assets.

Verified release outputs: dist/BhulekhUI-Upgrade-v4.0.0-ui1.zip (replace EXE after shutdown; keep existing data), dist/BhulekhPortable-v4.0.0-ui1_20261002.zip (full runtime with the closed earlier release snapshot), and handoff/BhulekhPortableBackend-v4.0.0-ui1.zip (source/catalog/tests/docs; no captured records). Archive CRC checks passed. The EXE's embedded English catalog independently reports complete coverage of 51,826 village entries. Existing Excel filters remain active; clear them in Excel to review all villages.
