# Startup and session-history fix — 2 October 2026

- [x] Identify why Start and session history stopped working: two source servers used the same portable_data folder; the newer server correctly failed to acquire the older server's writer lock.
- [x] Keep the operating-system writer lock and existing records intact.
- [x] Reuse the running dashboard when the same installation is opened again.
- [x] Show startup failures clearly, disable unavailable session actions, and provide Open running application / Retry connection recovery controls.
- [x] Keep progress listening active even if session-history loading fails.
- [x] Test locked startup, retry after owner closes, session-history recovery, same-folder matching, and duplicate launch behavior.
- [x] Restore the real dashboard on port 8000; verify all three original saved sessions are listed, with New session remaining the initial default.
- [x] Click Start through the interface: Arkabahali discovery found 879 khatas; all 879 fresh records were reused, remaining/unresolved were zero, and Excel output completed.
- [x] Finish the full regression suite and frozen executable checks: 103 tests passed; writer/browser smoke tests, duplicate launch, isolated cold startup, recovery routes and English catalog passed.
- [x] Package the ui2 executable update and refreshed integration source bundle; ZIP CRC checks passed. Both bundles exclude captured data.

Changes are limited to the launcher, web startup adapter, presentation assets, a local instance-discovery helper, tests, and packaging/documentation. The scraper, dispatcher, browser processes, parser, JSON store, migration and export engine are unchanged. No lock file is deleted or bypassed. Existing sessions remain in portable_data/sessions; the Start verification adds one new completed session.

Proof: outputs/startup_fixed.png. The live dashboard is http://127.0.0.1:8000/.

Checksums confirm all 11 protected scraper/storage/config files and all 35 existing JSON record files are unchanged. The original SQLite checksum is unchanged. Only launcher.py changed among the original protected-file list, for duplicate-start prevention. The original three sessions remain available; the verification session is a fourth entry.

Update: dist/BhulekhUI-Upgrade-v4.0.0-ui2.zip. Integration sources: handoff/BhulekhPortableBackend-v4.0.0-ui2.zip. Upgrade in the same installation folder after closing the existing console; retain portable_data and ms-playwright.
