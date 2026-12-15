"""Headless cloud orchestrator using unmodified PortableController and presentation_exports."""
import argparse
import asyncio
import copy
import json
import mimetypes
import multiprocessing
import os
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.catalog import Catalog
from src.config.settings import ROOT_DIR
from src.portable_controller import PortableConfig, PortableController
from src.portable_processes import ProcessClient
from src.presentation_exports import presentation_child
from cloud.drive_sync import drive_configured, pull_for_villages, push_session_outputs

TELEGRAM_MAX_BYTES = 49 * 1024 * 1024
TERMINAL_STATUSES = {"completed", "completed_with_unresolved", "paused", "stopped"}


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
                return None
            print(f"[Telegram {method} HTTP {exc.code}] {detail}", flush=True)
            return None
        except (URLError, OSError, ValueError) as exc:
            print(f"[Telegram {method} error] {exc}", flush=True)
            return None

    def send_message(self, text):
        result = self._post_json("sendMessage", {"chat_id": self.chat_id, "text": text})
        if result and result.get("ok"):
            return result["result"]["message_id"]
        return None

    def edit_message(self, message_id, text):
        if not message_id or text == self.last_text:
            return
        self.last_text = text
        self._post_json(
            "editMessageText",
            {"chat_id": self.chat_id, "message_id": int(message_id), "text": text},
        )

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
        except (HTTPError, URLError, OSError, ValueError) as exc:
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
    provisional = " (discovering...)" if metrics.get("provisional") else ""
    reason = f"\nNote: {session['reason']}" if session.get("reason") else ""
    return (
        f"Bhulekh Cloud Worker [{status}]\n"
        f"Stage: {stage} | Mode: {export_mode}\n"
        f"Villages: {v_done}/{total_villages} discovered (unresolved: {v_unres})\n"
        f"Khatas: {assigned} total{provisional}\n"
        f"Saved: {saved} | Reused fresh: {reused} | Remaining: {remaining} | Unresolved: {unresolved}\n"
        f"Elapsed: {int(elapsed_seconds)}s"
        f"{reason}"
    )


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
    workers=7,
    export_mode="per_village",
    data_root=None,
    chat_id="",
    status_message_id=None,
    bot_token="",
    sync_drive=True,
    controller_factory=PortableController,
    export_runner=None,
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

    use_drive = sync_drive and drive_configured()
    if use_drive:
        if notifier.enabled and status_message_id:
            notifier.edit_message(
                status_message_id,
                f"Syncing cached records from Google Drive for {len(selected_villages)} village(s)...",
            )
        await asyncio.to_thread(pull_for_villages, data_root, expanded_keys)

    controller = controller_factory(data_root)
    started = time.monotonic()
    last_notify = 0.0
    session_id = None
    final_snapshot = None
    export_result = None

    try:
        await controller.open()
        config = PortableConfig(workers=workers)
        session_id = await controller.start(selected_villages, config)

        while True:
            snap = controller.progress()
            final_snapshot = snap
            session_info = snap.get("session") or {}
            status = session_info.get("status", "")
            settling = snap.get("settling", False)
            now_t = time.monotonic()
            if notifier.enabled and status_message_id and (now_t - last_notify >= 5.0 or (status in TERMINAL_STATUSES and not settling)):
                notifier.edit_message(
                    status_message_id,
                    format_progress_text(snap, len(selected_villages), now_t - started, export_mode),
                )
                last_notify = now_t
            if status in TERMINAL_STATUSES and not settling:
                break
            await asyncio.sleep(0.5)

        session_state = await controller.writer.call("load", session_id, timeout=30)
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

    if use_drive and session_id:
        if notifier.enabled and status_message_id:
            notifier.edit_message(
                status_message_id,
                format_progress_text(final_snapshot or {}, len(selected_villages), time.monotonic() - started, export_mode)
                + "\nSyncing records & exports to Google Drive...",
            )
        await asyncio.to_thread(push_session_outputs, data_root, session_id, expanded_keys)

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

    if notifier.enabled:
        sent_any = False
        for idx, artifact_path in enumerate(to_send):
            ok = notifier.send_document(artifact_path, caption=caption if idx == 0 else artifact_path.name)
            sent_any = sent_any or ok
        if oversized:
            names = ", ".join(p.name for p in oversized)
            notifier.send_message(
                f"Note: {names} exceeded Telegram's 50 MB upload limit and was saved to Google Drive (session {session_id[:8]})."
            )
        if not sent_any and not oversized:
            notifier.send_message(f"Scrape finished ({final_status}), but no export file was produced.")
        elif status_message_id:
            notifier.edit_message(
                status_message_id,
                format_progress_text(final_snapshot or {}, len(selected_villages), time.monotonic() - started, export_mode)
                + "\nDone! Files delivered.",
            )

    return {
        "session_id": session_id,
        "status": final_status,
        "metrics": metrics,
        "export": export_result,
        "sent_files": [str(p) for p in to_send],
        "oversized_files": [str(p) for p in oversized],
    }


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description="Run Bhulekh Portable scraper headlessly in the cloud.")
    parser.add_argument("--villages", required=True, help="Comma-separated village keys or TAHASIL:<d>/<t>")
    parser.add_argument("--workers", type=int, default=7, help="Concurrent browser workers (1..15)")
    parser.add_argument("--export-mode", choices=["per_village", "combined"], default="per_village")
    parser.add_argument("--data-root", default=str(ROOT_DIR / "portable_data"))
    parser.add_argument("--chat-id", default=os.environ.get("TELEGRAM_CHAT_ID", ""))
    parser.add_argument("--status-message-id", default=os.environ.get("TELEGRAM_STATUS_MESSAGE_ID", ""))
    parser.add_argument("--no-drive-sync", action="store_true")
    args = parser.parse_args()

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
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] not in ("completed", "completed_with_unresolved"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
