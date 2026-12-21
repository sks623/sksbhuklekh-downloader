"""Run one Telegram request in Cloud Run using a single multi-village session."""
import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from cloud.checkpoints import DriveCheckpoints
from cloud.drive_sync import validate_village_key
from cloud.run_scrape import (
    PhaseTimings,
    TelegramNotifier,
    archived_export_state,
    completed_villages,
    format_progress_text,
    run_cloud_scrape,
    select_telegram_artifacts,
)
from cloud.village_exports import VillageExports
from src.catalog import Catalog
from src.portable_controller import PortableConfig, PortableController
from src.portable_processes import ProcessClient
from src.presentation_exports import bundle_exports, join_workbooks, prepare_exports


GCS_CONFIG = "[cloud-storage]\ntype = google cloud storage\nenv_auth = true\nbucket_policy_only = true\nno_check_bucket = true\n"
RECOVERY_CONTROLS = (("resume", "Resume"), ("new", "New session"))
DEFAULT_LOCK_POLL_SECONDS = 45
TERMINAL_STATUSES = {"completed", "completed_with_unresolved", "paused", "stopped"}


class Coordinator:
    def __init__(self):
        self.job_id = os.environ["BHULEKH_JOB_ID"]
        self.generation = int(os.environ["BHULEKH_GENERATION"])
        self.execution = os.environ["CLOUD_RUN_EXECUTION"]
        self.token = os.environ["BHULEKH_CLOUD_RUN_TOKEN"]
        base = urlsplit(os.environ["BHULEKH_CONTROL_URL"].rstrip("/"))
        if base.scheme != "https" or not base.hostname or base.path or base.query or base.username or base.fragment:
            raise ValueError("BHULEKH_CONTROL_URL must be the HTTPS base URL of the Worker")
        self.url = base.geturl() + "/cloud-runner"

    def _request(self, action, fields):
        data = json.dumps(dict(fields, action=action, id=self.job_id, generation=self.generation,
                               execution=self.execution)).encode()
        request = Request(self.url, data=data, headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
            "User-Agent": "BhulekhDownloader/1.0 (Cloud Run)",
        })
        with urlopen(request, timeout=20) as response:
            return json.load(response)

    async def call(self, action, **fields):
        for attempt in range(3):
            try:
                return await asyncio.to_thread(self._request, action, fields)
            except HTTPError as exc:
                if exc.code < 500 and exc.code != 429:
                    raise
                if attempt == 2:
                    raise
            except OSError:
                if attempt == 2:
                    raise
            await asyncio.sleep(attempt + 1)


class VillageControl:
    """Adapt the existing scraper to a job that handles several villages."""
    def __init__(self, coordinator, village):
        self.coordinator = coordinator
        self.village = village
        self.job_id = coordinator.job_id
        self.generation = coordinator.generation

    async def call(self, action, **fields):
        if action == "claim":
            return await self.coordinator.call("poll")
        if action == "finish":
            return {"ok": True}  # Finish the outer job after every village has settled.
        return await self.coordinator.call(action, village=self.village, **fields)


def configure_storage():
    """Prefer dedicated Google Drive rclone config when provided; otherwise use GCS."""
    drive_base = os.environ.get("BHULEKH_DRIVE_REMOTE_BASE", "").strip().rstrip("/")
    if os.environ.get("GDRIVE_RCLONE_CONF", "").strip() and drive_base:
        os.environ.pop("RCLONE_CONFIG", None)
        return drive_base
    bucket = os.environ["BHULEKH_GCS_BUCKET"]
    configure_bucket(bucket)
    return f"cloud-storage:{bucket}/bhulekh"


def configure_bucket(bucket):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,220}[a-z0-9]", bucket):
        raise ValueError("BHULEKH_GCS_BUCKET must be a bucket name")
    os.environ["GDRIVE_RCLONE_CONF"] = GCS_CONFIG
    # The attached Cloud Run service account is the only storage identity.
    os.environ.pop("RCLONE_CONFIG", None)


def combine_workbooks(files, output):
    return join_workbooks(files, output)


def read_cpu_seconds():
    """Return total CPU seconds consumed by this process and its waited-for children."""
    try:
        import resource
        own = resource.getrusage(resource.RUSAGE_SELF)
        kids = resource.getrusage(resource.RUSAGE_CHILDREN)
        return own.ru_utime + own.ru_stime + kids.ru_utime + kids.ru_stime
    except ImportError:
        return time.process_time()


def format_usage_summary(started_wall, started_cpu):
    """Build billable Cloud Run vCPU-seconds/GiB-seconds and actual CPU-seconds metrics."""
    elapsed = max(0.0, time.monotonic() - started_wall)
    actual_cpu = max(0.0, read_cpu_seconds() - started_cpu)
    vcpus = float(os.environ.get("BHULEKH_CLOUD_RUN_VCPUS", "4"))
    mem_gib = float(os.environ.get("BHULEKH_CLOUD_RUN_MEMORY_GIB", "16"))
    vcpu_seconds = elapsed * vcpus
    gib_seconds = elapsed * mem_gib
    metrics = {
        "event": "cloud_run_usage",
        "elapsed_seconds": round(elapsed, 2),
        "vcpus": vcpus,
        "memory_gib": mem_gib,
        "vcpu_seconds": round(vcpu_seconds, 2),
        "gib_seconds": round(gib_seconds, 2),
        "actual_cpu_seconds": round(actual_cpu, 2),
    }
    line = (
        f"Compute: {vcpu_seconds:.1f} vCPU-sec · {gib_seconds:.1f} GiB-sec "
        f"({elapsed:.1f}s wall · {actual_cpu:.1f}s actual CPU)"
    )
    return metrics, line


def _build_subscriber_notifiers(primary_notifier, inputs, subscribers):
    """Build notifier instances for primary requester and any attached subscribers."""
    primary_chat = str(inputs.get("chat_id") or getattr(primary_notifier, "chat_id", "") or "primary")
    primary_msg = str(inputs.get("status_message_id") or "")
    seen = {primary_chat: (primary_notifier, primary_msg)}
    token = getattr(primary_notifier, "token", "")
    for sub in subscribers or ():
        chat_id = str(sub.get("chat_id") or "").strip()
        msg_id = str(sub.get("status_message_id") or "").strip()
        if not chat_id or not msg_id or chat_id in seen:
            continue
        extra = TelegramNotifier(token, chat_id)
        extra.job_id = getattr(primary_notifier, "job_id", None)
        extra.generation = getattr(primary_notifier, "generation", None)
        extra.controls = getattr(primary_notifier, "controls", ())
        seen[chat_id] = (extra, msg_id)
    return list(seen.values())


async def _broadcast_edit(primary_notifier, inputs, subscribers, text):
    targets = _build_subscriber_notifiers(primary_notifier, inputs, subscribers)
    for n, _ in targets:
        n.controls = primary_notifier.controls
    await asyncio.gather(*(asyncio.to_thread(n.edit_message, mid, text) for n, mid in targets), return_exceptions=True)


async def _broadcast_send_document(primary_notifier, inputs, subscribers, path, caption):
    targets = _build_subscriber_notifiers(primary_notifier, inputs, subscribers)
    results = await asyncio.gather(*(asyncio.to_thread(n.send_document, path, caption) for n, _ in targets), return_exceptions=True)
    return sum(1 for r in results if r is True), len(targets)


def _filter_non_empty_artifacts(items):
    """Never deliver unresolved/empty zero-row village workbooks."""
    kept = []
    for item in items:
        if "rows" in item and int(item.get("rows") or 0) <= 0:
            continue
        p = Path(item.get("path", ""))
        if p.is_file():
            kept.append(item)
    return kept


async def _run_multi_village_session(
    coordinator, job, root, remote_root, notifier, update_fn, *,
    workers, controller_factory=PortableController,
):
    """Run all queued villages in ONE PortableController session with isolated per-village Drive prefixes."""
    os.environ.setdefault("BHULEKH_SNAPSHOT_INTERVAL", "1000")
    timings = PhaseTimings()
    data_root = Path(root).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    rclone_conf = os.environ.get("GDRIVE_RCLONE_CONF")
    villages = [validate_village_key(k) for k in job["villages"]]
    lock_poll_seconds = max(5, int(os.environ.get("BHULEKH_LOCK_POLL_SECONDS", str(DEFAULT_LOCK_POLL_SECONDS))))
    catalog = Catalog()
    selected_villages = catalog.select(villages)
    village_map = {f"{v['district_code']}/{v['tahasil_code']}/{v['village_code']}": v for v in selected_villages}

    fresh_files = []
    stale_keys = []
    stores = {}
    libraries = {}
    cached_discovery = {}
    cached_files = {}
    total_reused_fast = 0
    restart_from_scratch = job.get("action") == "restart"
    retry_unresolved = job.get("action") == "retry"
    held_locks = []
    subscribers = list(job.get("subscribers") or [])

    try:
        await update_fn(f"🔎 Bhulekh · Checking Drive for {len(villages)} village(s)…", True, subscribers)

        # Acquire locks for all villages; if another job already holds one, poll sparsely (45s).
        for key in villages:
            while True:
                lease = await coordinator.call("acquire", village=key)
                if lease.get("stop"):
                    return "stopped", [], 0, 0, 0, 0, subscribers
                if lease.get("subscribers") is not None:
                    subscribers = lease["subscribers"]
                if lease.get("acquired"):
                    held_locks.append(key)
                    break
                await update_fn(
                    f"⏳ Bhulekh · Downloading is in progress elsewhere\nWaiting for village {key} (next check in {lock_poll_seconds}s)…",
                    True, subscribers,
                )
                await asyncio.sleep(lock_poll_seconds)

        # Step 1: Check each village's isolated Drive cache (10-day rule; nothing expires).
        with timings.measure("Drive check & restore"):
            for key in villages:
                ckpt = DriveCheckpoints(data_root, [key], rclone_conf, f"{remote_root}/villages/{key}")
                lib = VillageExports(ckpt)
                stores[key] = ckpt
                libraries[key] = lib
                await asyncio.to_thread(lib.load)
                if not restart_from_scratch and not retry_unresolved and lib.fresh(key):
                    try:
                        item = await asyncio.to_thread(lib.fetch, key, data_root / "cached-downloads")
                        if int(item.get("rows") or 0) > 0:
                            fresh_files.append(item)
                            total_reused_fast += int(item.get("khatas") or 0)
                            continue
                    except (OSError, RuntimeError, ValueError):
                        pass
                stale_keys.append(key)
                if not restart_from_scratch:
                    await asyncio.to_thread(ckpt.restore, None)

        if not stale_keys:
            return "completed", fresh_files, 0, total_reused_fast, 0, 0, subscribers

        # Step 2: Single multi-village PortableController session for all stale/missing villages.
        controller = controller_factory(data_root)
        controller.render_default_export = False
        session_id = None
        final_snapshot = None
        total_saved = 0
        total_reused = total_reused_fast
        total_unresolved_khatas = 0
        unresolved_villages = 0
        new_files = []

        try:
            await controller.open()
            if (await coordinator.call("poll"))["stop"]:
                return "stopped", fresh_files, 0, total_reused_fast, 0, 0, subscribers
            config = PortableConfig(
                workers=workers,
                xml_timeout=60,
                fallback_timeout=180,
                record_timeout=30,
                first_attempt_timeout=15.0,
                recycle_after=0,
                error_pause_seconds=30.0,
                adaptive_backoff=True,
                restart_browser_on_error=2,
                restart_on_retry=False,
                async_save_queue=True,
                discovery_lanes=10,
                discover_first=True,
                discovery_headstart_seconds=6.0,
                tabs_per_browser=2,
                reuse_saved_forever=not restart_from_scratch,
                batch_persist_seconds=1.0,
                batch_persist_tasks=25,
            )
            stale_village_rows = [village_map[k] for k in stale_keys]
            session_id = await controller.start(stale_village_rows, config)
            await update_fn(
                f"🔎 Bhulekh · Discovering khatas across {len(stale_keys)} village(s) (1 min timeout/village)…",
                True, subscribers,
            )
            started = time.monotonic()
            next_poll = 0.0
            next_progress_calc = 0.0
            discovery_reported = False
            discovery_elapsed = None
            while True:
                snap = controller.progress()
                final_snapshot = snap
                session_info = snap.get("session") or {}
                status = session_info.get("status", "")
                settling = snap.get("settling", False)
                now_t = time.monotonic()
                if now_t >= next_poll:
                    next_poll = now_t + 15
                    poll_res = await coordinator.call("poll")
                    if poll_res.get("subscribers") is not None:
                        subscribers = poll_res["subscribers"]
                    if poll_res.get("stop"):
                        controller.request_stop(reason="Stopped from Telegram")
                metrics = snap.get("metrics") or {}
                if not discovery_reported and not metrics.get("provisional") and metrics.get("villages_discovered", 0) + metrics.get("villages_unresolved", 0) == len(stale_keys):
                    discovery_reported = True
                    discovery_elapsed = round(now_t - started, 2)
                    new_target_count = max(0, int(metrics.get("assigned", 0)) - int(metrics.get("reused", 0)))
                    await update_fn(
                        format_progress_text(snap, len(stale_keys), now_t - started, "per_village")
                        + f"\nAll {workers} workers splitting {new_target_count:,} khatas evenly.",
                        True, subscribers,
                    )
                    next_progress_calc = now_t + 4
                elif now_t >= next_progress_calc:
                    next_progress_calc = now_t + 4
                    snap["metrics"]["villages_complete"] = len(completed_villages(getattr(controller, "session", None)))
                    await update_fn(
                        format_progress_text(snap, len(stale_keys), now_t - started, "per_village"),
                        False, subscribers,
                    )
                if status in TERMINAL_STATUSES and not settling:
                    break
                await asyncio.sleep(0.5)
            scrape_elapsed = round(time.monotonic() - started, 2)

            session_state = await controller.writer.call("load", session_id, timeout=60)
            final_status = final_snapshot["session"]["status"]
            wt = session_state.get("worker_timings") or {}
            print(json.dumps({
                "event": "cloud_run_worker_stats",
                "workers_configured": workers,
                "workers_active": len(wt),
                "discovery_seconds": discovery_elapsed,
                "scrape_wall_seconds": scrape_elapsed,
                "villages": stale_keys,
                "metrics": final_snapshot.get("metrics") or {},
                "lanes": {
                    k: {
                        "saved": v.get("saved", 0),
                        "restarts": v.get("restarts", 0),
                        "tab_resets": v.get("tab_resets", 0),
                        "error_pauses": v.get("error_pauses", 0),
                        "pause_seconds": round(v.get("pause_seconds", 0.0), 1),
                        "fetch_seconds": round(v.get("fetch_seconds", 0.0), 1),
                        "save_seconds": round(v.get("save_seconds", 0.0), 1),
                    }
                    for k, v in sorted(wt.items(), key=lambda p: int(p[0]) if str(p[0]).isdigit() else str(p[0]))
                },
            }), flush=True)
            if final_status in ("stopped", "paused"):
                # Save partial progress per village so nothing downloaded is lost.
                for key in stale_keys:
                    try:
                        await asyncio.to_thread(stores[key].save, session_id)
                        await coordinator.call("checkpoint", village=key, session_id=session_id, status=final_status)
                    except (OSError, RuntimeError, ValueError):
                        pass
                return final_status, fresh_files, 0, total_reused_fast, 0, 0, subscribers

            session_for_export = archived_export_state(session_state, controller.latest)
            done_keys = {t["key"] for t in session_for_export["tasks"].values() if t["status"] in ("done", "reused")}
            records = {k: controller.latest[k] for k in done_keys if k in controller.latest}

            m = final_snapshot.get("metrics") or {}
            total_saved = int(m.get("saved", 0) or 0)
            total_reused += int(m.get("reused", 0) or 0)
            total_unresolved_khatas = int(m.get("unresolved", 0) or 0)
            unresolved_villages = int(m.get("villages_unresolved", 0) or 0) + (
                1 if m.get("unresolved", 0) and not m.get("villages_unresolved", 0) else 0
            )

            # Save raw JSONL checkpoints to Drive FIRST so scraped data is never lost if Excel fails.
            await update_fn("☁️ Bhulekh · Saving raw records to Drive…", True, subscribers)
            save_sem = asyncio.Semaphore(4)

            async def save_raw_village(key):
                async with save_sem:
                    v_info = session_state.get("villages", {}).get(key, {})
                    if v_info.get("status") != "discovered":
                        return
                    await asyncio.to_thread(stores[key].save, session_id)

            raw_save_start = time.monotonic()
            await asyncio.gather(*(save_raw_village(k) for k in stale_keys), return_exceptions=True)
            raw_save_seconds = round(time.monotonic() - raw_save_start, 2)

            # Reuse already-clean Drive workbooks when a village's records did not change.
            for key in sorted(completed_villages(session_state)):
                if key in libraries and libraries[key].unchanged(key):
                    try:
                        cached_files[key] = await asyncio.to_thread(libraries[key].fetch, key, data_root / "cached-downloads")
                    except (OSError, RuntimeError, ValueError):
                        pass

            # Step 3: Render clean per-village Excel files ONCE in parallel in the non-daemon parent process.
            await update_fn("📄 Bhulekh · Preparing clean Excel files…", True, subscribers)
            export_start = time.monotonic()
            export_result = await asyncio.to_thread(
                prepare_exports,
                str(data_root),
                session_for_export,
                records,
                "per_village",
                cached_files,
                False,
                False,
                True,
            )
            export_seconds = round(time.monotonic() - export_start, 2)
            new_files = _filter_non_empty_artifacts(export_result.get("files") or [])

            # Step 4: Publish each village's clean workbook to its isolated Drive prefix.
            await update_fn("☁️ Bhulekh · Uploading clean workbooks to Drive…", True, subscribers)
            artifact_by_key = {a.get("village_key"): a for a in new_files if a.get("village_key")}
            pub_start = time.monotonic()

            async def publish_village(key):
                async with save_sem:
                    v_info = session_state.get("villages", {}).get(key, {})
                    if v_info.get("status") != "discovered":
                        return
                    if key in artifact_by_key:
                        await asyncio.to_thread(libraries[key].publish, [artifact_by_key[key]], session_state, records)
                    await coordinator.call("checkpoint", village=key, session_id=session_id, status=final_status)

            await asyncio.gather(*(publish_village(k) for k in stale_keys), return_exceptions=True)
            pub_seconds = round(time.monotonic() - pub_start, 2)
            print(json.dumps({
                "event": "cloud_run_post_scrape_timings",
                "raw_save_seconds": raw_save_seconds,
                "export_seconds": export_seconds,
                "publish_seconds": pub_seconds,
                "files_rendered": len(new_files),
            }), flush=True)
        finally:
            await controller.close()

        all_files = _filter_non_empty_artifacts(fresh_files + new_files)
        status = "completed_with_unresolved" if unresolved_villages else "completed"
        return status, all_files, total_saved, total_reused, total_unresolved_khatas, unresolved_villages, subscribers
    finally:
        for key in held_locks:
            try:
                await coordinator.call("release", village=key)
            except Exception:
                pass


async def scrape_request(coordinator, job, root, remote_root, notifier, scrape=run_cloud_scrape):
    started_wall = time.monotonic()
    started_cpu = read_cpu_seconds()
    if "://" not in remote_root and ":" not in remote_root:
        remote_root = f"cloud-storage:{remote_root}/bhulekh"
    remote_root = remote_root.rstrip("/")
    inputs = job["inputs"]
    villages = job["villages"]
    worker_limit = min(15, max(1, int(os.environ.get("BHULEKH_JOB_WORKER_LIMIT", "10"))))
    workers = max(1, min(worker_limit, int(inputs["workers"])))
    lock_poll_seconds = max(5, int(os.environ.get("BHULEKH_LOCK_POLL_SECONDS", str(DEFAULT_LOCK_POLL_SECONDS))))
    last_update = 0.0
    subscribers = list(job.get("subscribers") or [])

    async def update(text, force=False, subs=None):
        nonlocal last_update, subscribers
        if subs is not None:
            subscribers = subs
        if force or time.monotonic() - last_update >= 4:
            await _broadcast_edit(notifier, inputs, subscribers, text)
            last_update = time.monotonic()

    notifier.controls = (("stop", "Stop"),)
    await update(f"⬇️ Bhulekh · Cloud Run started\n{len(villages)} villages · {workers} browser workers", True)

    files = []
    unresolved = 0
    total_saved = 0
    total_reused = 0
    total_unresolved_khatas = 0

    if scrape is run_cloud_scrape:
        (
            session_status, files, total_saved, total_reused,
            total_unresolved_khatas, unresolved, subscribers,
        ) = await _run_multi_village_session(
            coordinator, job, root, remote_root, notifier, update, workers=workers,
        )
        if session_status in ("paused", "stopped"):
            return session_status
    else:
        # Custom per-village scrape adapter path (used by unit tests/injectable runners).
        for position, key in enumerate(villages, 1):
            key = validate_village_key(key)
            while True:
                lease = await coordinator.call("acquire", village=key)
                if lease.get("stop"):
                    return "stopped"
                if lease.get("subscribers") is not None:
                    subscribers = lease["subscribers"]
                if lease.get("acquired"):
                    break
                await update(f"⏳ Bhulekh · Waiting for a shared village\nVillage {position}/{len(villages)}")
                await asyncio.sleep(lock_poll_seconds)

            checkpoint = lease.get("checkpoint") or {}
            existing = checkpoint.get("status")
            retry = job.get("action") == "retry" and existing == "completed_with_unresolved"
            resume = checkpoint.get("session") if retry or existing in ("paused", "stopped") else None

            async def progress(text):
                title, _, detail = text.partition("\n")
                important = ("Khatas:" in text) or ("Already saved:" in text) or ("Saving records" in text) or ("Discovering" in text)
                await update(f"{title}\nVillage {position}/{len(villages)} · {len(files)} files ready\n{detail}", force=important)

            try:
                os.environ["GDRIVE_REMOTE_BASE"] = f"{remote_root}/villages/{key}"
                result = await scrape(
                    key, workers=workers, data_root=Path(root) / key, resume_session=resume,
                    retry_unresolved=retry, control=VillageControl(coordinator, key),
                    on_progress=progress, send_exports=False,
                )
            finally:
                await coordinator.call("release", village=key)
            if result["status"] in ("paused", "stopped"):
                return result["status"]
            if result["status"] != "completed":
                unresolved += 1
            m = result.get("metrics") or {}
            total_saved += int(m.get("saved", 0) or 0)
            total_reused += int(m.get("reused", 0) or 0)
            total_unresolved_khatas += int(m.get("unresolved", 0) or 0)
            files.extend(_filter_non_empty_artifacts((result.get("export") or {}).get("files", [])))

    poll_state = await coordinator.call("poll")
    if poll_state.get("subscribers") is not None:
        subscribers = poll_state["subscribers"]
    if poll_state["stop"]:
        return "stopped"
    mode = inputs["export_mode"]
    export = {"files": files}
    if mode == "combined" and len(files) > 1:
        await update("📄 Bhulekh · Joining clean per-village Excel files…", True)
        combined = Path(root) / "All_villages.xlsx"
        await asyncio.to_thread(combine_workbooks, files, combined)
        export = {"files": [{"path": str(combined)}]}
    elif len(files) > 1:
        await update("📦 Bhulekh · Preparing the ZIP", True)
        export["bundle"] = await asyncio.to_thread(bundle_exports, Path(root), files)

    selected, oversized = select_telegram_artifacts(export, mode)
    if oversized and mode == "combined":
        # When a combined workbook is too large, deliver the individual workbooks that fit.
        selected, oversized = select_telegram_artifacts({"files": files}, "per_village")

    delivered = 0
    for path in selected:
        poll_state = await coordinator.call("poll")
        if poll_state.get("subscribers") is not None:
            subscribers = poll_state["subscribers"]
        if poll_state["stop"]:
            return "stopped"
        sent_count, _ = await _broadcast_send_document(notifier, inputs, subscribers, path, f"Bhulekh · {path.name}")
        if sent_count:
            delivered += 1

    metrics, usage_line = format_usage_summary(started_wall, started_cpu)
    print(json.dumps(metrics), flush=True)
    notifier.controls = (("files", "Get files"), ("new", "New session"))
    if unresolved:
        notifier.controls += (("retry", "Retry unresolved"),)
    text = (
        f"✅ Bhulekh · Download finished\n"
        f"{delivered} files sent · {len(villages)} villages selected\n"
        f"Khatas: {total_saved:,} saved · {total_reused:,} reused · {total_unresolved_khatas:,} unresolved\n"
        f"{usage_line}"
    )
    if not selected and not oversized and unresolved:
        text += "\nNo valid Excel file was sent for unresolved/empty villages. Tap Retry unresolved to try again."
    if unresolved:
        text += f"\n{unresolved} village(s) had unresolved work."
    if oversized:
        text += f"\n{len(oversized)} workbook(s) were too large for Telegram."
    if delivered < len(selected):
        text += "\nSome files could not be sent. Tap Get files to try again."
    await update(text, True)
    return "completed_with_unresolved" if unresolved else "completed"


async def run():
    coordinator = Coordinator()
    try:
        claim = await coordinator.call("claim")
    except HTTPError as exc:
        if exc.code == 409:
            print("A different execution already owns this request.")
            return
        raise
    job = claim["job"]
    inputs = job["inputs"]
    notifier = TelegramNotifier(os.environ["TELEGRAM_BOT_TOKEN"], inputs["chat_id"])
    notifier.job_id = coordinator.job_id
    notifier.generation = coordinator.generation
    status = "failed"
    started_wall = time.monotonic()
    started_cpu = read_cpu_seconds()
    try:
        if claim["stop"]:
            status = "stopped"
        else:
            remote_root = configure_storage()
            with tempfile.TemporaryDirectory(prefix="bhulekh-cloud-run-") as root:
                status = await scrape_request(coordinator, job, root, remote_root, notifier)
    finally:
        await coordinator.call("finish", status=status)
        if status in ("paused", "stopped", "failed"):
            metrics, usage_line = format_usage_summary(started_wall, started_cpu)
            print(json.dumps(metrics), flush=True)
            notifier.controls = RECOVERY_CONTROLS
            text = f"⏸ Bhulekh · {status.title()}\nUse Resume to recover the work already saved.\n{usage_line}"
            await asyncio.to_thread(notifier.edit_message, inputs["status_message_id"], text)


if __name__ == "__main__":
    asyncio.run(run())
