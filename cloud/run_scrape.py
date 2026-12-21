"""Headless cloud orchestrator using unmodified PortableController and presentation_exports."""
import argparse
import asyncio
import copy
import http.client
import json
import mimetypes
import multiprocessing
import os
import ssl
import time
import tempfile
import sys
from contextlib import contextmanager
import uuid
from html import escape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.catalog import Catalog
from src.config.settings import ROOT_DIR
from src.portable_controller import PortableConfig, PortableController
from src.portable_processes import ProcessClient
from src.presentation_exports import bundle_exports, presentation_child
from src.portable_store import village_key
from cloud.drive_sync import drive_configured
from cloud.checkpoints import DriveCheckpoints
from cloud.job_control import JobControl, control_failure
from cloud.village_exports import VillageExports

TELEGRAM_MAX_BYTES = 49 * 1024 * 1024
TERMINAL_STATUSES = {"completed", "completed_with_unresolved", "paused", "stopped"}
BUTTON_STYLES = {
    "stop": "danger", "force": "danger", "resume": "success", "files": "success",
    "restart": "primary", "retry": "primary", "new": "primary",
}


def format_telegram_card(text):
    title, *lines = text.splitlines()
    body = []
    for line in lines:
        if line.startswith(("█", "░")):
            bar, _, label = line.partition(" ")
            body.append(f"<code>{bar}</code> <b>{escape(label)}</b>")
        else:
            body.append(escape(line))
    return f"<b>{escape(title)}</b>" + ("\n\n" + "\n".join(body) if body else "")


def expand_village_keys(raw_value, catalog=None):
    """Expand comma-separated village keys and TAHASIL:<d>/<t> tokens into distinct village keys."""
    catalog = catalog or Catalog()
    items = [item.strip() for item in str(raw_value or "").split(",") if item.strip()]
    expanded = []
    seen = set()
    for item in items:
        if item.startswith("TAHASIL:"):
            dt = item.split(":", 1)[1].strip()
            parts = dt.split("/")
            if len(parts) != 2:
                raise ValueError(f"Invalid tahasil token: {item}")
            rows = catalog.villages(parts[0], parts[1])
            if not rows:
                raise ValueError(f"No villages found for tahasil {dt}")
            for row in rows:
                key = f"{row['district_code']}/{row['tahasil_code']}/{row['village_code']}"
                if key not in seen:
                    seen.add(key)
                    expanded.append(key)
        else:
            if item not in seen:
                seen.add(item)
                expanded.append(item)
    if not expanded:
        raise ValueError("No villages specified")
    return expanded


class TelegramNotifier:
    """Minimal standard-library Telegram Bot API client for progress edits and file uploads."""

    def __init__(self, token, chat_id):
        self.token = (token or "").strip()
        self.chat_id = str(chat_id or "").strip()
        self.last_text = None
        self.job_id = None
        self.generation = None
        self.controls = ()
        self.retry_at = 0

    @property
    def enabled(self):
        return bool(self.token and self.chat_id)

    def _post_json(self, method, payload, timeout=15):
        if not self.enabled:
            return None
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if "message is not modified" in detail:
                return {"ok": True}
            self._rate_limit(exc.code, detail)
            print(f"[Telegram {method} HTTP {exc.code}] {detail}", flush=True)
            return None
        except (URLError, OSError, ValueError) as exc:
            print(f"[Telegram {method} error] {exc}", flush=True)
            return None

    def _rate_limit(self, code, detail):
        if code != 429:
            return
        try:
            delay = max(1, int(json.loads(detail)["parameters"]["retry_after"]))
        except (ValueError, KeyError, TypeError):
            delay = 15
        self.retry_at = time.monotonic() + delay

    def send_message(self, text):
        result = self._post_json("sendMessage", {"chat_id": self.chat_id, "text": text})
        if result and result.get("ok"):
            return result["result"]["message_id"]
        return None

    def edit_message(self, message_id, text):
        if not message_id or time.monotonic() < self.retry_at:
            return
        signature = (text, self.controls, self.generation)
        if signature == self.last_text:
            return
        payload = {
            "chat_id": self.chat_id, "message_id": int(message_id),
            "text": format_telegram_card(text), "parse_mode": "HTML",
        }
        if self.job_id:
            payload["reply_markup"] = {"inline_keyboard": [[
                {"text": label, "style": BUTTON_STYLES[action], "callback_data": (
                    f"job:{action}:{self.job_id}:{self.generation}" if action == "force"
                    else f"job:{action}:{self.job_id}"
                )}
                for action, label in self.controls
            ]] if self.controls else []}
        result = self._post_json("editMessageText", payload)
        if result and result.get("ok"):
            self.last_text = signature

    def send_document(self, file_path, caption=""):
        if not self.enabled:
            return False
        path = Path(file_path)
        if not path.is_file():
            return False
        boundary = f"----BhulekhBoundary{uuid.uuid4().hex}"
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        head_parts = []
        for name, value in (("chat_id", self.chat_id), ("caption", caption[:1024])):
            head_parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
            )
        head_parts.append((
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"document\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8"))
        prefix = b"".join(head_parts)
        suffix = f"\r\n--{boundary}--\r\n".encode("utf-8")
        file_size = path.stat().st_size
        content_length = len(prefix) + file_size + len(suffix)
        conn = None
        try:
            conn = http.client.HTTPSConnection("api.telegram.org", timeout=120, context=ssl.create_default_context())
            conn.putrequest("POST", f"/bot{self.token}/sendDocument")
            conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            conn.putheader("Content-Length", str(content_length))
            conn.endheaders()
            conn.send(prefix)
            with path.open("rb") as handle:
                while chunk := handle.read(256 * 1024):
                    conn.send(chunk)
            conn.send(suffix)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 400:
                self._rate_limit(resp.status, raw)
                print(f"[Telegram sendDocument HTTP {resp.status}]", flush=True)
                return False
            data = json.loads(raw)
            return bool(data.get("ok"))
        except (OSError, http.client.HTTPException, ValueError) as exc:
            print(f"[Telegram sendDocument error] {exc}", flush=True)
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass


def format_progress_text(snapshot, total_villages, elapsed_seconds, export_mode):
    session = snapshot.get("session") or {}
    metrics = snapshot.get("metrics") or {}
    status = session.get("status", "starting")
    stage = session.get("stage", "discovery")
    assigned = metrics.get("assigned", 0)
    saved = metrics.get("saved", 0)
    reused = metrics.get("reused", 0)
    remaining = metrics.get("remaining", 0)
    unresolved = metrics.get("unresolved", 0)
    v_done = metrics.get("villages_discovered", 0)
    v_unres = metrics.get("villages_unresolved", 0)
    complete = metrics.get("villages_complete", 0)
    available = saved + reused
    if metrics.get("provisional"):
        checked = v_done + v_unres
        progress = progress_bar(checked, total_villages) + " villages checked"
        progress += f"\n{available:,} of {assigned:,} khatas found so far"
    elif assigned:
        progress = progress_bar(available, assigned) + " khatas available"
    else:
        progress = f"{available:,}/{assigned:,} khatas available"
    reason = f"\n{session['reason']}" if session.get("reason") else ""
    icon = {
        "completed": "✅", "completed_with_unresolved": "⚠️",
        "paused": "⏸", "stopped": "⏹",
    }.get(status, "🔎" if metrics.get("provisional") else "⬇️")
    return (
        f"{icon} Bhulekh · {status.replace('_', ' ').title()}\n"
        f"{stage.title()} | {'Per-Village' if export_mode == 'per_village' else 'Combined'}\n"
        f"Villages · {v_done:,}/{total_villages:,} discovered · {complete:,} complete · {v_unres:,} unresolved\n"
        f"{progress}\n"
        f"Newly saved {saved:,} · Reused {reused:,} · Remaining {remaining:,} · Unresolved {unresolved:,}\n"
        f"Elapsed {int(elapsed_seconds) // 60}m {int(elapsed_seconds) % 60}s{reason}"
    )


def progress_bar(completed, total):
    percent = min(100, 100 * completed // total) if total else 0
    filled = percent // 10
    return f"{'█' * filled}{'░' * (10 - filled)} {percent}% · {completed:,}/{total:,}"


def recovery_controls(can_resume):
    buttons = (("resume", "Resume"),) if can_resume else ()
    return buttons + (("restart", "Start again"), ("new", "New session"))


def completed_villages(session):
    session = session or {}
    incomplete = {village_key(task["village"]) for task in session.get("tasks", {}).values()
                  if task["status"] not in ("done", "reused")}
    return {key for key, village in session.get("villages", {}).items()
            if village["status"] == "discovered" and key not in incomplete}


def select_telegram_artifacts(export_result, export_mode, fallback_path=None):
    """Choose files <= 49 MB to send to Telegram and list oversized paths."""
    to_send = []
    oversized = []
    files = list(export_result.get("files") or [])
    bundle = export_result.get("bundle")

    if export_mode == "per_village":
        if len(files) == 1:
            candidates = files
        elif bundle:
            bundle_path = Path(bundle["path"])
            if bundle_path.is_file() and bundle_path.stat().st_size <= TELEGRAM_MAX_BYTES:
                candidates = [bundle]
            else:
                candidates = files
        else:
            candidates = files
    else:
        candidates = files

    for item in candidates:
        path = Path(item["path"])
        if not path.is_file():
            continue
        if path.stat().st_size <= TELEGRAM_MAX_BYTES:
            to_send.append(path)
        else:
            oversized.append(path)

    if not to_send and not oversized and fallback_path:
        fb = Path(fallback_path)
        if fb.is_file():
            if fb.stat().st_size <= TELEGRAM_MAX_BYTES:
                to_send.append(fb)
            else:
                oversized.append(fb)

    return to_send, oversized


class PhaseTimings:
    def __init__(self):
        self.elapsed = {}

    @contextmanager
    def measure(self, phase):
        started = time.monotonic()
        try:
            yield
        finally:
            self.elapsed[phase] = self.elapsed.get(phase, 0) + time.monotonic() - started

    def report(self):
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with Path(summary).open("a", encoding="utf-8") as handle:
                handle.write("### Bhulekh timings\n\n| Phase | Seconds |\n| --- | ---: |\n")
                for phase, seconds in self.elapsed.items():
                    handle.write(f"| {phase} | {seconds:.1f} |\n")


def archived_export_state(session, latest):
    tasks = session["tasks"].copy()
    for key, record in latest.items():
        if (key not in tasks and record.get("identity_verified")
                and village_key(record["village"]) in session["villages"]):
            tasks[key] = {"key": key, "khata": record["khata"], "status": "reused",
                          "village": record["village"]}
    return {**session, "tasks": tasks}


async def run_cloud_scrape(
    village_keys_raw,
    workers=10,
    export_mode="per_village",
    data_root=None,
    chat_id="",
    status_message_id=None,
    bot_token="",
    sync_drive=True,
    controller_factory=PortableController,
    export_runner=None,
    resume_session=None,
    retry_unresolved=False,
    export_only=False,
    control=None,
    checkpoint_seconds=1800,
    cutoff_at=None,
    experimental_workers=False,
    install_browser=False,
    timings=None,
    on_progress=None,
    send_exports=True,
):
    timings = timings or PhaseTimings()
    os.environ.setdefault("BHULEKH_SNAPSHOT_INTERVAL", "1000")
    data_root = Path(data_root or (ROOT_DIR / "portable_data")).resolve()
    catalog = Catalog()
    expanded_keys = expand_village_keys(village_keys_raw, catalog=catalog)
    selected_villages = catalog.select(expanded_keys)
    notifier = TelegramNotifier(bot_token, chat_id)

    if notifier.enabled and not status_message_id:
        status_message_id = notifier.send_message(
            f"Preparing cloud worker for {len(selected_villages)} village(s) (workers={workers}, mode={export_mode})..."
        )

    notifier.job_id = control.job_id if control else None
    notifier.generation = getattr(control, "generation", None)
    notifier.controls = (("stop", "Stop"), ("force", "Force stop"))
    async def notify(text, final=False):
        if on_progress:
            await on_progress(text)
        if not (notifier.enabled and status_message_id):
            return
        await asyncio.to_thread(notifier.edit_message, status_message_id, text)
        delay = notifier.retry_at - time.monotonic()
        if final and 0 < delay <= 60:
            await asyncio.sleep(delay)
            await asyncio.to_thread(notifier.edit_message, status_message_id, text)

    try:
        claim = await control.call("claim") if control else {}
    except (OSError, ValueError) as exc:
        reason = control_failure(exc)
        await notify(f"Download could not start. {reason}", final=True)
        raise SystemExit(f"::error title=Cloudflare job startup::{reason}") from None
    if claim.get("stop"):
        await control.call("finish", status="stopped")
        notifier.controls = (("files", "Get files"), ("new", "New session")) if export_only else recovery_controls(resume_session)
        await notify("Stopped before scraping started.")
        return {"status": "stopped"}

    async def storage_failed(text):
        if control:
            await control.call("finish", status="failed")
        notifier.controls = recovery_controls(resume_session)
        await notify(text, final=True)

    checkpoints = None
    library = None
    cached_artifacts = None
    files_request = export_only
    if files_request:
        # Get files works on the requested villages and can start an incremental check.
        resume_session = None
    if sync_drive:
        if not drive_configured():
            await storage_failed("Download could not start. Google Drive credentials are missing.")
            raise SystemExit("::error title=Drive startup::GitHub Actions secret GDRIVE_BOT_RCLONE_CONF is missing.")
        checkpoints = DriveCheckpoints(data_root, expanded_keys, os.environ.get("GDRIVE_RCLONE_CONF"),
                                       os.environ.get("GDRIVE_REMOTE_BASE"))
        await notify(f"Restoring data for {len(selected_villages):,} villages from Google Drive…")
        library = VillageExports(checkpoints)
        try:
            with timings.measure("Drive inventory and restore"):
                await asyncio.to_thread(library.load)
                fresh_keys, stale_keys = library.classify_villages(expanded_keys)
                if (not resume_session and not retry_unresolved and not stale_keys):
                    cache_folder = data_root / "cached-downloads"
                    try:
                        cached_artifacts = [await asyncio.to_thread(library.fetch, key, cache_folder)
                                            for key in expanded_keys]
                    except (OSError, RuntimeError, ValueError):
                        cached_artifacts = None
                if cached_artifacts is None:
                    await asyncio.to_thread(checkpoints.verify_access)
                    await asyncio.to_thread(checkpoints.restore, resume_session)
        except (OSError, RuntimeError, ValueError):
            await storage_failed("Download could not start. Google Drive restore or write verification failed.")
            raise
    elif control or resume_session:
        raise RuntimeError("Telegram jobs and resume require durable storage")

    started = time.monotonic()
    if cached_artifacts is not None:
        await notify("Sending saved village files from Drive…")
        export_result = {"files": cached_artifacts}
        if export_mode == "combined" and len(cached_artifacts) > 1:
            from src.presentation_exports import join_workbooks
            combined = data_root / "cached-downloads" / "All_villages.xlsx"
            with timings.measure("Combined workbook join"):
                rows = await asyncio.to_thread(join_workbooks, cached_artifacts, combined)
            export_result = {"files": [{"path": str(combined), "name": combined.name, "rows": rows}]}
        elif len(cached_artifacts) > 1:
            with timings.measure("ZIP generation"):
                export_result["bundle"] = await asyncio.to_thread(
                    bundle_exports, data_root / "cached-downloads", cached_artifacts,
                )
        session_id = cached_artifacts[0]["session_id"]
        if control:
            await control.call("checkpoint", status="completed", session_id=session_id)
        snapshot = {"session": {"status": "completed", "stage": "saved files"},
                    "metrics": {"reused": sum(item["khatas"] for item in cached_artifacts),
                                "villages_complete": len(cached_artifacts)}}
        return await deliver_exports(
            export_result, export_mode, snapshot, session_id, selected_villages, notifier, notify,
            control, timings, started, cached=True, checkpoints=checkpoints, send_exports=send_exports,
        )

    controller = controller_factory(data_root)
    controller.render_default_export = False
    if library and not resume_session:
        controller.cached_discovery = await asyncio.to_thread(library.cached_discovery)
    if install_browser:
        browser_lock = asyncio.Lock()
        browser_ready = False
        browser_error = None

        async def prepare_browser():
            nonlocal browser_ready, browser_error
            async with browser_lock:
                if browser_ready:
                    return
                if browser_error:
                    raise RuntimeError(browser_error)
                await notify("Setting up Chromium for new or expired records…")
                try:
                    with timings.measure("Chromium setup"):
                        process = await asyncio.create_subprocess_exec(
                            sys.executable, "-m", "playwright", "install", "--with-deps", "chromium",
                        )
                        try:
                            if await asyncio.wait_for(process.wait(), 300):
                                raise RuntimeError("Chromium setup failed")
                        finally:
                            if process.returncode is None:
                                process.kill()
                                await process.wait()
                except (OSError, RuntimeError) as exc:
                    browser_error = "Chromium setup failed. See the GitHub Actions log."
                    raise RuntimeError(browser_error) from exc
                browser_ready = True

        controller.prepare_browser = prepare_browser

    last_notify = 0.0
    session_id = None
    final_snapshot = None
    export_result = None
    village_artifacts = []
    discovery_started = time.monotonic()
    discovery_reported = False

    try:
        await controller.open()
        next_checkpoint = time.monotonic() + checkpoint_seconds
        next_poll = 0
        rollover = False
        checkpoint_pause = False
        if control and (await control.call("poll"))["stop"]:
            await control.call("finish", status="stopped")
            notifier.controls = (("files", "Get files"), ("new", "New session")) if files_request else recovery_controls(resume_session)
            await notify("Stopped before scraping started.")
            return {"status": "stopped"}
        config = PortableConfig(
            workers=workers,
            experimental_workers=int(experimental_workers),
            xml_timeout=60,
            fallback_timeout=180,
            recycle_after=0,
            error_pause_seconds=30.0,
            discovery_lanes=10,
            discover_first=True,
            reuse_saved_forever=True,
            batch_persist_seconds=1.0,
            batch_persist_tasks=25,
        )
        session_id = (await controller.resume(resume_session, retry_unresolved=retry_unresolved)
                      if resume_session else await controller.start(selected_villages, config))
        await notify("Discovering khatas on Bhulekh…")

        while True:
            snap = controller.progress()
            final_snapshot = snap
            session_info = snap.get("session") or {}
            status = session_info.get("status", "")
            settling = snap.get("settling", False)
            now_t = time.monotonic()
            if control and now_t >= next_poll:
                next_poll = now_t + 10
                try:
                    stopped = (await control.call("poll"))["stop"]
                except HTTPError as exc:
                    if exc.code in (401, 403, 409):
                        raise
                    stopped = False
                except OSError:
                    stopped = False
                if stopped:
                    checkpoint_pause = rollover = False
                    controller.request_stop(reason="Stopped from Telegram")
            if status == "running" and checkpoints and not checkpoint_pause and not rollover:
                if cutoff_at and time.time() >= cutoff_at:
                    rollover = control is not None
                    controller.request_stop(paused=True, reason=(
                        "Continuing on a fresh GitHub runner" if rollover else "Runner time limit reached"
                    ))
                elif now_t >= next_checkpoint:
                    checkpoint_pause = True
                    controller.request_stop(paused=True, reason="Saving periodic checkpoint")
            metrics = snap.get("metrics", {})
            if not discovery_reported and metrics.get("assigned") and not metrics.get("provisional"):
                discovery_reported = True
                timings.elapsed["Time until discovery finished"] = now_t - discovery_started
                tasks = (getattr(controller, "session", None) or {}).get("tasks", {})
                targets = [str(task["khata"]).strip()[:24]
                           for task in tasks.values() if task["status"] != "reused"]
                text = format_progress_text(snap, len(selected_villages), now_t - started, export_mode)
                text += f"\nAlready saved: {metrics.get('reused', 0):,}. Queued for this run: {len(targets):,}."
                if targets:
                    text += "\nKhatas: " + ", ".join(targets[:10])
                    if len(targets) > 10:
                        text += f" and {len(targets) - 10:,} more"
                await notify(text)
                last_notify = now_t
            if now_t - last_notify >= 10:
                snap["metrics"]["villages_complete"] = len(completed_villages(getattr(controller, "session", None)))
                await notify(format_progress_text(snap, len(selected_villages), now_t - started, export_mode))
                last_notify = now_t
            if status in TERMINAL_STATUSES and not settling:
                snap["metrics"]["villages_complete"] = len(completed_villages(getattr(controller, "session", None)))
                if checkpoints:
                    await notify("Saving records and session to Google Drive…")
                    with timings.measure("Drive checkpoint upload"):
                        await asyncio.to_thread(checkpoints.save, session_id)
                    if control:
                        stopped = (await control.call("checkpoint", session_id=session_id, status=status))["stop"]
                        if stopped and status == "paused":
                            checkpoint_pause = rollover = False
                            session_info["status"] = status = "stopped"
                if status == "paused" and checkpoint_pause:
                    await controller.resume(session_id)
                    checkpoint_pause = False
                    next_checkpoint = time.monotonic() + checkpoint_seconds
                else:
                    break
            await asyncio.sleep(0.5)

        session_state = await controller.writer.call("load", session_id, timeout=30)
        final_status = final_snapshot["session"]["status"]
        workers_stats = session_state.get("worker_timings", {}).values()
        timings.elapsed["Browser fetches (sum across workers)"] = sum(
            lane.get("fetch_seconds", 0) for lane in workers_stats
        )
        timings.elapsed["Local record saves (sum across workers)"] = sum(
            lane.get("save_seconds", 0) for lane in workers_stats
        )
        if rollover or final_status in ("stopped", "paused"):
            if control:
                action = "continue" if rollover else "finish"
                try:
                    reply = await control.call(action, status=final_status)
                except HTTPError as exc:
                    if not rollover or exc.code != 409:
                        raise
                    notifier.controls = recovery_controls(True)
                    await notify("Checkpoint saved. GitHub rejected continuation. Use Resume to retry.", final=True)
                    return {"session_id": session_id, "status": "paused"}
                if rollover and not reply.get("continued"):
                    rollover = False
                    final_status = "stopped"
                    await control.call("finish", status=final_status)
            if rollover:
                notifier.generation = reply["generation"]
                notifier.controls = (("stop", "Stop"), ("force", "Force stop"))
                await notify("Checkpoint saved · next GitHub job queued.")
            else:
                notifier.controls = recovery_controls(True)
                text = f"{final_status.title()} · checkpoint saved. Choose how to continue."
                if final_status == "paused" and final_snapshot["session"].get("reason"):
                    text += f"\n{final_snapshot['session']['reason']}"
                await notify(text, final=True)
            return {"session_id": session_id, "status": "continuing" if rollover else final_status}

        timings.elapsed["Discovery and scraping (including setup and checkpoints)"] = (
            time.monotonic() - discovery_started
        )
        session_for_export = archived_export_state(session_state, controller.latest)
        keys = {t["key"] for t in session_for_export["tasks"].values() if t["status"] in ("done", "reused")}
        records = {key: controller.latest[key] for key in keys if key in controller.latest}
        cached_files = {}
        if library:
            with timings.measure("Drive workbook downloads"):
                for key in sorted(completed_villages(session_state)):
                    if library.unchanged(key):
                        try:
                            cached_files[key] = await asyncio.to_thread(library.fetch, key, data_root / "cached-downloads")
                        except (OSError, RuntimeError, ValueError):
                            pass  # Rebuild from the committed records.

        async def render(mode):
            if export_runner is not None:
                return await export_runner(data_root, session_for_export, records, mode)
            child = ProcessClient(presentation_child, str(data_root))
            try:
                return await child.call(
                    "prepare", {"session": session_for_export, "latest": records, "mode": mode,
                                "cached_files": cached_files, "bundle_single": False, "bundle": False,
                                "skip_empty": True},
                    timeout=300,
                )
            finally:
                child.kill()

        await notify("Preparing Excel files…")
        with timings.measure("Excel generation and reuse"):
            export_result = await render(export_mode)
            village_artifacts = export_result.get("village_files") or export_result.get("files") or []
        if export_mode == "per_village" and len(export_result["files"]) > 1 and not export_result.get("bundle"):
            await notify("Preparing the ZIP…")
            with timings.measure("ZIP generation"):
                export_result["bundle"] = await asyncio.to_thread(
                    bundle_exports, data_root / "exports" / session_id / "downloads" / "per_village",
                    export_result["files"],
                )
    finally:
        await controller.close()

    async def publish():
        if library and export_runner is None:
            await asyncio.to_thread(library.publish, village_artifacts, session_state, records)

    return await deliver_exports(
        export_result, export_mode, final_snapshot, session_id, selected_villages, notifier, notify,
        control, timings, started,
        publish=publish if checkpoints else None, checkpoints=checkpoints, send_exports=send_exports,
    )


async def deliver_exports(export_result, export_mode, final_snapshot, session_id, selected_villages,
                          notifier, notify, control, timings, started, *,
                          publish=None, checkpoints=None, cached=False, send_exports=True):
    to_send, oversized = select_telegram_artifacts(export_result, export_mode) if send_exports else ([], [])
    metrics = (final_snapshot or {}).get("metrics") or {}
    final_status = ((final_snapshot or {}).get("session") or {}).get("status", "unknown")
    caption = (
        f"Bhulekh Export ({export_mode}) | {final_status}\n"
        f"Villages: {len(selected_villages)} | Saved: {metrics.get('saved', 0)} | "
        f"Reused: {metrics.get('reused', 0)} | Unresolved: {metrics.get('unresolved', 0)}\n"
        f"Session: {session_id[:8] if session_id else 'n/a'} | Time: {int(time.monotonic() - started)}s"
    )

    archive_id = uuid.uuid4().hex if cached else session_id

    async def send():
        sent = []
        stopped = False
        with timings.measure("Telegram upload"):
            if notifier.enabled:
                for artifact_path in to_send:
                    if control and (await control.call("poll"))["stop"]:
                        stopped = True
                        break
                    if await asyncio.to_thread(notifier.send_document, artifact_path,
                                               caption if not sent else artifact_path.name):
                        sent.append(artifact_path)
                    if time.monotonic() < notifier.retry_at:
                        break
        return sent, stopped

    bundle = export_result.get("bundle")
    archive = [Path(bundle["path"])] if bundle else (
        [Path(artifact["path"]) for artifact in export_result["files"] if Path(artifact["path"]).is_file()]
        if export_mode == "combined" else []
    )
    archived = False

    async def upload():
        nonlocal archived
        with timings.measure("Drive workbook and archive upload"):
            if publish:
                await publish()
            if send_exports and checkpoints and archive:
                await asyncio.to_thread(checkpoints.save_exports, archive_id, archive)
                archived = True

    sent_result, published = await asyncio.gather(send(), upload(), return_exceptions=True)
    if isinstance(sent_result, BaseException):
        if isinstance(sent_result, asyncio.CancelledError):
            raise sent_result
        sent, delivery_stopped = [], False
    else:
        sent, delivery_stopped = sent_result
    if isinstance(published, asyncio.CancelledError):
        raise published
    if not send_exports and isinstance(published, BaseException):
        raise RuntimeError("Could not publish the village workbook") from published
    backup_saved = archived
    failed_or_oversized = oversized + [path for path in to_send if path not in sent]
    if (failed_or_oversized and checkpoints and not archived and not delivery_stopped and
            (not cached or archive)):
        try:
            with timings.measure("Drive fallback export upload"):
                await asyncio.to_thread(checkpoints.save_exports, archive_id, failed_or_oversized)
            backup_saved = True
        except (OSError, RuntimeError, ValueError):
            pass

    if control:
        await control.call("finish", status=final_status)
    notifier.controls = (("files", "Get files"), ("new", "New session"))
    if final_status == "completed_with_unresolved":
        notifier.controls += (("retry", "Retry unresolved"),)
    final_text = format_progress_text(final_snapshot or {}, len(selected_villages),
                                      time.monotonic() - started, export_mode)
    if sent:
        final_text += f"\nFiles delivered: {len(sent)}."
    if isinstance(published, BaseException):
        final_text += "\nDrive export upload failed. The saved records can be used to regenerate it."
    if cached:
        final_text = (
            f"✅ Bhulekh · Current files\n{len(selected_villages):,} villages · "
            f"{metrics.get('reused', 0):,} saved khatas"
            + (f"\nFiles delivered: {len(sent)}." if sent else "")
        )
    if oversized or len(sent) < len(to_send):
        if backup_saved:
            folder = os.environ.get("GDRIVE_EXPORT_FOLDER_URL", "")
            final_text += f"\nSome files could not be sent. Private Drive folder: generated-exports/{archive_id}"
            if folder:
                final_text += f"\n{folder}"
        elif cached:
            final_text += "\nSome files could not be sent. They are available in the private village-workbooks folder."
        else:
            final_text += "\nSome files could not be sent. Tap Get files to retry."
    if delivery_stopped:
        final_text += "\nDelivery stopped."
    if send_exports and not sent and not to_send and not oversized:
        final_text += "\nNo export was produced."
    await notify(final_text, final=True)

    return {
        "session_id": session_id,
        "status": final_status,
        "metrics": metrics,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "export": export_result,
        "sent_files": [str(p) for p in sent],
        "oversized_files": [str(p) for p in oversized],
    }


def diagnose_configuration(villages):
    errors = []
    try:
        JobControl(uuid.uuid4().hex, 1).verify_access()
        print("Cloudflare coordinator authentication passed.")
    except RuntimeError as exc:
        errors.append(("Coordinator", str(exc)))
    except (OSError, ValueError) as exc:
        errors.append(("Coordinator", control_failure(exc)))

    config = os.environ.get("GDRIVE_RCLONE_CONF", "").strip()
    if not config:
        errors.append(("Drive", "GDRIVE_BOT_RCLONE_CONF is missing."))
    else:
        try:
            with tempfile.TemporaryDirectory() as directory:
                checkpoints = DriveCheckpoints(directory, expand_village_keys(villages), config,
                                               os.environ.get("GDRIVE_REMOTE_BASE"))
                checkpoints.verify_access()
                checkpoints.restore()
            print("Dedicated Drive write, read and restore checks passed.")
        except (OSError, ValueError, RuntimeError) as exc:
            # Emit only the safe operation summary. Restore errors can contain remote details.
            detail = str(exc)
            if not detail.startswith(("Drive copyto failed", "Drive cat failed")):
                detail = "Check the dedicated Drive remote configuration and folder permissions."
            errors.append(("Drive", detail))

    if not os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        errors.append(("Telegram", "TELEGRAM_BOT_TOKEN is missing in GitHub Actions."))
    for component, message in errors:
        print(f"::error title=Bhulekh {component} configuration::{message}")
    return 1 if errors else 0


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description="Run Bhulekh Portable scraper headlessly in the cloud.")
    parser.add_argument("--villages", required=True, help="Comma-separated village keys or TAHASIL:<d>/<t>")
    parser.add_argument("--workers", type=int, default=10, help="Concurrent browser workers (1–15, or 20 in experimental mode)")
    parser.add_argument("--export-mode", choices=["per_village", "combined"], default="per_village")
    parser.add_argument("--data-root", default=str(ROOT_DIR / "portable_data"))
    parser.add_argument("--chat-id", default=os.environ.get("TELEGRAM_CHAT_ID", ""))
    parser.add_argument("--status-message-id", default=os.environ.get("TELEGRAM_STATUS_MESSAGE_ID", ""))
    parser.add_argument("--no-drive-sync", action="store_true")
    parser.add_argument("--job-id", default="")
    parser.add_argument("--generation", type=int, default=1)
    parser.add_argument("--resume-session", default="")
    parser.add_argument("--retry-unresolved", action="store_true")
    parser.add_argument("--export-only", action="store_true")
    parser.add_argument("--cutoff-at", type=float)
    parser.add_argument("--experimental-workers", action="store_true")
    parser.add_argument("--diagnose", action="store_true")
    parser.add_argument("--prune-exports", action="store_true")
    parser.add_argument("--install-browser", action="store_true")
    args = parser.parse_args()
    if args.diagnose:
        raise SystemExit(diagnose_configuration(args.villages))
    if args.prune_exports:
        config = os.environ.get("GDRIVE_RCLONE_CONF", "").strip()
        if not config:
            parser.error("Drive credentials are required for export cleanup")
        DriveCheckpoints(args.data_root, (), config, os.environ.get("GDRIVE_REMOTE_BASE")).prune_exports()
        return
    if args.retry_unresolved and not args.resume_session:
        parser.error("--retry-unresolved requires --resume-session")
    if args.resume_session:
        from cloud.drive_sync import validate_session_id
        validate_session_id(args.resume_session)
    try:
        control = JobControl(args.job_id, args.generation) if args.job_id else None
    except ValueError as exc:
        notifier = TelegramNotifier(os.environ.get("TELEGRAM_BOT_TOKEN", ""), args.chat_id)
        if notifier.enabled and args.status_message_id:
            notifier.job_id = args.job_id
            notifier.generation = args.generation
            notifier.controls = recovery_controls(bool(args.resume_session))
            notifier.edit_message(args.status_message_id, f"Download could not start. {exc}")
        raise SystemExit(f"::error title=Cloudflare configuration::{exc}") from None

    timings = PhaseTimings()
    if os.environ.get("BHULEKH_RUNNER_STARTED_AT"):
        timings.elapsed["GitHub runner setup"] = max(
            0, time.time() - float(os.environ["BHULEKH_RUNNER_STARTED_AT"])
        )
    if os.environ.get("BHULEKH_QUEUE_SECONDS"):
        timings.elapsed["GitHub runner wait"] = float(os.environ["BHULEKH_QUEUE_SECONDS"])
    try:
        result = asyncio.run(
            run_cloud_scrape(
                village_keys_raw=args.villages,
                workers=args.workers,
                export_mode=args.export_mode,
                data_root=args.data_root,
                chat_id=args.chat_id,
                status_message_id=args.status_message_id or None,
                bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
                sync_drive=not args.no_drive_sync,
                resume_session=args.resume_session or None,
                retry_unresolved=args.retry_unresolved,
                export_only=args.export_only,
                control=control,
                cutoff_at=args.cutoff_at,
                experimental_workers=args.experimental_workers,
                install_browser=args.install_browser, timings=timings,
            )
        )
    finally:
        timings.report()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] not in ("completed", "completed_with_unresolved", "continuing", "paused", "stopped"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
