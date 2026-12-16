"""Headless cloud orchestrator using unmodified PortableController and presentation_exports."""
import argparse
import asyncio
import copy
import json
import mimetypes
import multiprocessing
import os
import time
import tempfile
import uuid
from html import escape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.catalog import Catalog
from src.dispatcher import Dispatcher
from src.config.settings import ROOT_DIR
from src.portable_controller import PortableConfig, PortableController
from src.portable_processes import ProcessClient
from src.presentation_exports import presentation_child
from cloud.drive_sync import drive_configured
from cloud.checkpoints import DriveCheckpoints
from cloud.job_control import JobControl, control_failure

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
        parts = []
        for name, value in (("chat_id", self.chat_id), ("caption", caption[:1024])):
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
            )
        file_header = (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"document\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
        file_bytes = path.read_bytes()
        footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
        body = b"".join(parts) + file_header + file_bytes + footer
        url = f"https://api.telegram.org/bot{self.token}/sendDocument"
        req = Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return bool(data.get("ok"))
        except HTTPError as exc:
            self._rate_limit(exc.code, exc.read().decode("utf-8", errors="replace"))
            print(f"[Telegram sendDocument HTTP {exc.code}]", flush=True)
            return False
        except (URLError, OSError, ValueError) as exc:
            print(f"[Telegram sendDocument error] {exc}", flush=True)
            return False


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


def villages_complete(session):
    session = session or {}
    incomplete = {key.rsplit("/", 1)[0] for key, task in session.get("tasks", {}).items()
                  if task["status"] not in ("done", "reused")}
    return sum(v["status"] == "discovered" and key not in incomplete
               for key, v in session.get("villages", {}).items())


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
):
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
    if sync_drive:
        if not drive_configured():
            await storage_failed("Download could not start. Google Drive credentials are missing.")
            raise SystemExit("::error title=Drive startup::GitHub Actions secret GDRIVE_BOT_RCLONE_CONF is missing.")
        checkpoints = DriveCheckpoints(data_root, expanded_keys, os.environ.get("GDRIVE_RCLONE_CONF"),
                                       os.environ.get("GDRIVE_REMOTE_BASE"))
        await notify(f"Restoring data for {len(selected_villages):,} villages from Google Drive…")
        try:
            await asyncio.to_thread(checkpoints.verify_access)
            await asyncio.to_thread(checkpoints.restore, resume_session)
        except (OSError, RuntimeError, ValueError):
            await storage_failed("Download could not start. Google Drive restore or write verification failed.")
            raise
    elif control or resume_session:
        raise RuntimeError("Telegram jobs and resume require durable storage")

    controller = controller_factory(data_root)
    started = time.monotonic()
    last_notify = 0.0
    session_id = None
    final_snapshot = None
    export_result = None

    try:
        await controller.open()
        next_checkpoint = time.monotonic() + checkpoint_seconds
        next_poll = 0
        rollover = False
        checkpoint_pause = False
        if control and (await control.call("poll"))["stop"]:
            await control.call("finish", status="stopped")
            notifier.controls = (("files", "Get files"), ("new", "New session")) if export_only else recovery_controls(resume_session)
            await notify("Stopped before scraping started.")
            return {"status": "stopped"}
        if export_only:
            session_id = resume_session
            final_snapshot = {"session": {"status": "completed", "stage": "export"}}
        else:
            config = PortableConfig(workers=workers, experimental_workers=int(experimental_workers))
            session_id = (await controller.resume(resume_session, retry_unresolved=retry_unresolved)
                          if resume_session else await controller.start(selected_villages, config))

        while not export_only:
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
            if now_t - last_notify >= 10:
                snap["metrics"]["villages_complete"] = villages_complete(getattr(controller, "session", None))
                await notify(format_progress_text(snap, len(selected_villages), now_t - started, export_mode))
                last_notify = now_t
            if status in TERMINAL_STATUSES and not settling:
                snap["metrics"]["villages_complete"] = villages_complete(getattr(controller, "session", None))
                if checkpoints:
                    await notify("Saving records and session to Google Drive…")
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
        if export_only:
            if session_state["status"] not in ("completed", "completed_with_unresolved"):
                raise RuntimeError("The saved session is still incomplete")
            final_snapshot["session"]["status"] = session_state["status"]
            final_snapshot["metrics"] = Dispatcher(session_state).metrics()
            final_snapshot["metrics"]["villages_complete"] = villages_complete(session_state)
        final_status = final_snapshot["session"]["status"]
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

        if checkpoints and not export_only and final_status == "completed" and not final_snapshot["metrics"]["saved"]:
            if control:
                await control.call("finish", status="completed")
            notifier.controls = (("files", "Get files"), ("new", "New session"))
            text = "Already up to date. All discovered khatas were reused."
            await notify(text + (" Tap Get files for your export." if control else ""), final=True)
            return {"session_id": session_id, "status": "completed", "metrics": final_snapshot["metrics"]}

        await notify("Preparing Excel and ZIP files…")
        keys = {t["key"] for t in session_state["tasks"].values() if t["status"] in ("done", "reused")}
        records = {k: copy.deepcopy(controller.latest[k]) for k in keys if k in controller.latest}

        if export_runner is not None:
            export_result = await export_runner(data_root, session_state, records, export_mode)
        else:
            child = ProcessClient(presentation_child, str(data_root))
            try:
                export_result = await child.call(
                    "prepare",
                    {"session": session_state, "latest": records, "mode": export_mode},
                    timeout=300,
                )
            finally:
                child.kill()
    finally:
        await controller.close()

    if checkpoints:
        await asyncio.to_thread(checkpoints.save_exports, session_id)

    fallback_xlsx = data_root / "exports" / session_id / "SORTED_ROR.xlsx" if session_id else None
    to_send, oversized = select_telegram_artifacts(export_result or {}, export_mode, fallback_path=fallback_xlsx)

    metrics = (final_snapshot or {}).get("metrics") or {}
    final_status = ((final_snapshot or {}).get("session") or {}).get("status", "unknown")
    caption = (
        f"Bhulekh Export ({export_mode}) | {final_status}\n"
        f"Villages: {len(selected_villages)} | Saved: {metrics.get('saved', 0)} | "
        f"Reused: {metrics.get('reused', 0)} | Unresolved: {metrics.get('unresolved', 0)}\n"
        f"Session: {session_id[:8] if session_id else 'n/a'} | Time: {int(time.monotonic() - started)}s"
    )

    sent = []
    delivery_stopped = False
    if notifier.enabled:
        for artifact_path in to_send:
            if control and (await control.call("poll"))["stop"]:
                delivery_stopped = True
                break
            if await asyncio.to_thread(notifier.send_document, artifact_path,
                                       caption if not sent else artifact_path.name):
                sent.append(artifact_path)
            if time.monotonic() < notifier.retry_at:
                break
    if control:
        await control.call("finish", status=final_status)
    notifier.controls = (("files", "Get files"), ("new", "New session"))
    if final_status == "completed_with_unresolved":
        notifier.controls += (("retry", "Retry unresolved"),)
    final_text = format_progress_text(final_snapshot or {}, len(selected_villages),
                                      time.monotonic() - started, export_mode)
    if sent:
        final_text += f"\nFiles delivered: {len(sent)}."
    if oversized or len(sent) < len(to_send):
        if checkpoints:
            folder = os.environ.get("GDRIVE_EXPORT_FOLDER_URL", "")
            final_text += f"\nSome files could not be sent. Private Drive folder: generated-exports/{session_id}"
            if folder:
                final_text += f"\n{folder}"
        else:
            final_text += "\nSome files could not be sent."
    if delivery_stopped:
        final_text += "\nDelivery stopped."
    if not sent and not to_send and not oversized:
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
    args = parser.parse_args()
    if args.diagnose:
        raise SystemExit(diagnose_configuration(args.villages))
    if (args.export_only or args.retry_unresolved) and not args.resume_session:
        parser.error("--export-only and --retry-unresolved require --resume-session")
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
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] not in ("completed", "completed_with_unresolved", "continuing", "paused", "stopped"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
