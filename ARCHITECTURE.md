# Portable browser architecture — v4.0.0

## Single-file distribution

The single EXE embeds a ZIP of version-matched Chromium/headless shell/FFmpeg/Windows tooling plus a SHA-256 manifest. Its launcher invokes `src.bundled_runtime` before starting application services. Setup reuses an already-compatible app-local/shared runtime, or restores individual missing files into the persistent browser folder. A separate bounded setup lock serializes extraction; it does not replace the data writer lock. Receipts validate file size/mtime locally on warm starts. Missing embedded resources permit one bounded official Playwright install, without system Python/pip or a recurring update check. Source launches retain their previous behavior.

The executable contains no captured records. Writable records/sessions stay beside it in portable_data; read-only packaged resources unpack under PyInstaller's temporary asset directory. Worker subprocesses inherit the selected runtime path. Multiprocessing freeze support runs before setup. The original browser/dispatcher/controller/store/parser/migration/export code is unchanged.

## Ownership

The FastAPI process owns the in-memory session, dispatcher, OS data-folder lock and process supervisor. The interface communicates through REST and server-sent events. Portal and disk operations are RPC calls to killable spawned subprocesses; Playwright is never launched in the UI request handler.

- Two discovery subprocesses perform sequential bounded XML requests, at most two simultaneously.
- One browser subprocess per configured worker owns a Playwright runtime, Chromium and one page. Windows Job Objects contain its complete descendant tree before launch.
- One writer subprocess exclusively appends JSON records/manifests/session journals and creates exports. Its queue is bounded at 250 commands. Concurrent save commands can collect up to 50 records for at most 50 ms, then flush/fsync before acknowledgements.
- Discovery fallback and health-check browsers borrow a configured browser slot, parking idle sessions if needed. They do not exceed the worker browser cap.

## State and scheduling

Session stages are `discovery` and `balanced`. Village states are pending, discovering, discovered and unresolved. Record states are pending, inflight, saving, done, reused, deferred and unresolved.

During discovery, a complete manifest is saved before its village becomes eligible for assignment. Free lanes claim whole ready villages; no village is initially split. A failed/empty XML response receives two bounded attempts and then one dropdown fallback. Unexpected empty discovery requires browser confirmation. Non-ASCII identifiers with no cached wire mapping receive a one-time dropdown lookup, checked against the complete API identifier set.

The final discovery result changes the stage exactly once for the normal session. Balancing excludes inflight, saving, done and reused tasks. Pending tasks receive equal quotas (difference at most one). First assign pending tasks from each lane's active/recent village, then fill quotas from contiguous village groups. Continuous work sharing transfers only a consecutive tail block of pending tasks; it never steals an active request.

The supervisor/dispatcher mutate state on one asyncio loop. Start and Resume share a control lock, so concurrent requests cannot create duplicate runners/browser pools. A task is reserved before any await, preventing duplicate concurrent assignment. Each actual attempt has a persisted unique token. Persistence uses changed task records, small queue splices and top-level deltas instead of sending full growing state or allocation lists per khata. Full atomic snapshots are written initially, every 100 revisions, and on terminal/pause checkpoints. After the snapshot is durable, the journal is atomically compacted. Recovery starts from the snapshot and replays newer revisions, so a crash before journal replacement cannot replay old queue pops twice.

A completion barrier includes pending/inflight/saving work. Deferred records become pending only once all first-pass work drains and discovery ends. Each retry uses a newly created browser; max three browser-instance attempts. Repeated launch errors disable the affected lane after three launch attempts and redistribute unstarted work; all lanes disabled pauses the session. Resume re-enables lanes.

## Deadlines and recovery

| Operation | Default seconds |
|---|---:|
| XML attempt | 15 |
| Browser launch | 20 |
| Record navigation + readiness + parsing | 30 |
| Dropdown discovery fallback | 90 |
| Browser graceful close | 5 |
| Writer acknowledgement | 10 |
| Health-check record fetch | 15 |

RPC deadlines are wall-clock deadlines and are not renewed by navigation or loading. XML attempts use separate replacement service processes after errors. Browser close times out into process-tree termination. Healthy sessions recycle after 100 durable saves without a fixed rest. The supervisor observes task failures at 100 ms intervals; it does not await an entire worker quota before observing another lane.

After errors across lanes, three fresh-browser control requests check portal health with interruptible backoff (15 seconds default). A confirmed outage pauses, restores the affected failure-event budgets, and retains unstarted work. An isolated unavailable record reaches unresolved after three distinct attempts.

A save timeout kills the writer immediately, pauses the session and does not consume the record's portal retry budget. Settling kills/reopens the writer and scans fsynced complete JSON lines to reconcile committed-but-unacknowledged results. Stop/Pause responses do not wait for cleanup; cancelling an unfinished request does not consume its failure budget. App close has a bounded 12-second coordinator wait, then kills owned children and releases the lock. Startup recovery scans have bounded parent RPC waits. Excel generation has a 120-second export deadline; errors do not change record success.

## Portable data

```
portable_data/
  .writer.lock
  records/<d>/<t>/<v>/ror.jsonl
  manifests/<d>/<t>/<v>/khatas.json
  sessions/<session-id>/journal.jsonl
  sessions/<session-id>/state.json
  indexes/<d>/<t>/<v>/latest.json
  exports/<session-id>/SORTED_ROR.xlsx
  migration.json
```

Record identity is district/tahasil/village plus trimmed **canonical actual khata**. A separate request_value/source_value retains the portal's wire identifier. JSON records include schema/version ID, village names/codes, data/plots, displayed and requested identities, source URL, session ID, successful-fetch UTC timestamp and calendar expiry. Previous versions are append-only. fsync precedes save acknowledgement. Indexes update every 100 records or five seconds and flush at terminal checkpoints; they are not the durability authority.

Freshness uses the session's assessment timestamp and latest successful record expiry, calculated by adding three months in IST with month-end clamping. Migration timestamps are preserved; unknown times remain expired. Read-only SQLite online backup provides a coherent source view, deterministic version IDs make import restartable, and record/plot counts plus checksum are verified before the final migration report.

Moving the closed portable folder preserves identity and resume. Export downloads construct the current folder path, so an old absolute path saved as export metadata is not used to access files. Normal runtime needs neither SQLite nor an installed SQL server. Existing source SQLite remains unchanged.

## Integration

`src.web:app` now reexports `src.portable_web:app`. `src.worker`, `src.db`, HTTP experiment modules and prior CLI commands are historical/regression-only. A different UI should own one `PortableController` instance for its lifetime and keep the controller, writer and subprocess boundaries intact. The exact API and copied-source list are in `INTEGRATION_HANDOFF.md`.
