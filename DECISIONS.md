# Architectural decisions

## 2 October 2026 — single EXE with cached app-local Chromium

- Preserve the working Playwright engine; it has no ChromeDriver dependency. Embed its pinned full/headless Chromium and associated tooling in a compressed payload, rather than requiring Python/Chrome installation on recipients.
- Reuse an existing compatible runtime before setup. Verify content on first use and cheap size/mtime receipts thereafter; restore individual missing/changed files. Download the pinned runtime only if embedded resources are unavailable. Do not globally update a user's browser or OS.
- Include a custom land-parcel/location ICO, an empty data store and no provider credentials. Source tests and real records remain separate from shareable artifacts.
- Single-file bootloader extraction adds startup time even when browser setup is cached. Report measured cold/warm times and limit compatibility claims to Windows x64; a clean second machine remains a separate deployment check.
- Install SKS EXE Export as a reusable skill that audits the active engine and handles Playwright versus Selenium appropriately.

## 1 October 2026 — portable browser redesign

- The latest approved plan supersedes the historical five-worker/SQLite/unlimited-round configuration. Default seven simultaneous browsers, configurable one to fifteen; HTTP RoR stays experimental/off.
- Stream discovery and first-pass scraping: assign whole ready villages initially. After discovery, rebalance unstarted khatas only and continuously share consecutive village blocks. Prefer each worker's active village to reduce switches.
- Preserve canonical Unicode khata identity separately from the portal wire value. API display strings are not always valid direct URL values; use verified cached or dropdown mappings.
- Normal persistence is JSON Lines with fsync acknowledgement, one writer, snapshots/journal and rebuildable indexes. This is chosen for requested portability and inspectability, not a claim that JSON is universally faster than SQLite.
- Preserve source SQLite read-only. Import existing 7,079 records/27,989 plots with original times, deterministic version IDs and verified counts/checksum.
- Freshness is three calendar months per khata, IST arithmetic with month-end clamp, frozen assessment time per session, UTC storage/IST display.
- Browser/XML/writer operations have hard parent deadlines. Windows Job Objects allow owned process-tree termination. Storage failure pauses separately; reconciling a fresh writer recovers durable-but-unacknowledged saves.
- Three distinct-browser attempts bound record retries. Confirmed portal outage pauses after three health checks without spending every target's retry budget. No fixed rest after recycling.
- Ship a versioned EXE with matching Chromium and portable_data. Keep previous releases. Validate locally and report that an actual second physical Windows computer has not been tested.
