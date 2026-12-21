"""Run one Telegram request in Cloud Run, holding only one village lock at a time."""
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

from openpyxl import Workbook, load_workbook

from cloud.drive_sync import validate_village_key
from cloud.run_scrape import TelegramNotifier, run_cloud_scrape, select_telegram_artifacts
from src.presentation_exports import bundle_exports


GCS_CONFIG = "[cloud-storage]\ntype = google cloud storage\nenv_auth = true\nbucket_policy_only = true\nno_check_bucket = true\n"
RECOVERY_CONTROLS = (("resume", "Resume"), ("new", "New session"))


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
    combined = Workbook(write_only=True)
    sheets = {}
    for item in files:
        with Path(item["path"]).open("rb") as handle:
            source = load_workbook(handle, read_only=True)
            try:
                for original in source:
                    rows = iter(original.values)
                    header = next(rows, None)
                    if header is None:
                        continue
                    if original.title not in sheets:
                        sheet = combined.create_sheet(original.title)
                        sheet.freeze_panes = "A2"
                        sheet.append(header)
                        sheets[original.title] = sheet
                    for row in rows:
                        sheets[original.title].append(row)
            finally:
                source.close()
    combined.save(output)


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


async def scrape_request(coordinator, job, root, remote_root, notifier, scrape=run_cloud_scrape):
    started_wall = time.monotonic()
    started_cpu = read_cpu_seconds()
    if "://" not in remote_root and ":" not in remote_root:
        remote_root = f"cloud-storage:{remote_root}/bhulekh"
    remote_root = remote_root.rstrip("/")
    inputs = job["inputs"]
    message_id = inputs["status_message_id"]
    villages = job["villages"]
    worker_limit = min(15, max(1, int(os.environ.get("BHULEKH_JOB_WORKER_LIMIT", "10"))))
    workers = max(1, min(worker_limit, int(inputs["workers"])))
    last_update = 0.0

    async def update(text, force=False):
        nonlocal last_update
        if force or time.monotonic() - last_update >= 4:
            await asyncio.to_thread(notifier.edit_message, message_id, text)
            last_update = time.monotonic()

    notifier.controls = (("stop", "Stop"),)
    await update(f"⬇️ Bhulekh · Cloud Run started\n{len(villages)} villages · {workers} browser workers", True)
    files = []
    unresolved = 0
    total_saved = 0
    total_reused = 0
    total_unresolved_khatas = 0
    for position, key in enumerate(villages, 1):
        key = validate_village_key(key)
        while True:
            lease = await coordinator.call("acquire", village=key)
            if lease.get("stop"):
                return "stopped"
            if lease.get("acquired"):
                break
            await update(f"⏳ Bhulekh · Waiting for a shared village\nVillage {position}/{len(villages)}")
            await asyncio.sleep(8)

        checkpoint = lease.get("checkpoint") or {}
        existing = checkpoint.get("status")
        retry = job.get("action") == "retry" and existing == "completed_with_unresolved"
        resume = checkpoint.get("session") if retry or existing in ("paused", "stopped") else None

        async def progress(text):
            title, _, detail = text.partition("\n")
            important = ("Khatas:" in text) or ("Already saved:" in text) or ("Saving records" in text) or ("Discovering" in text)
            await update(f"{title}\nVillage {position}/{len(villages)} · {len(files)} files ready\n{detail}", force=important)

        try:
            # Each invocation is sequential within this process. No second execution can write
            # to this village's prefix while the coordinator lease is held.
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
        files.extend((result.get("export") or {}).get("files", []))

    if (await coordinator.call("poll"))["stop"]:
        return "stopped"
    mode = inputs["export_mode"]
    export = {"files": files}
    if mode == "combined" and len(files) > 1:
        await update("📄 Bhulekh · Preparing the combined workbook", True)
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
        if (await coordinator.call("poll"))["stop"]:
            return "stopped"
        # Telegram imposes per-chat send limits. Transient failures leave the saved
        # workbooks available via Get files.
        if await asyncio.to_thread(notifier.send_document, path, f"Bhulekh · {path.name}"):
            delivered += 1
        if len(selected) > 1:
            await asyncio.sleep(1)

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
    if unresolved:
        text += f"\n{unresolved} villages had unresolved work."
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
