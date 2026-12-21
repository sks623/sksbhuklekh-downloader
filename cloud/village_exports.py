"""Private Drive workbooks backed by the committed raw-record checkpoint."""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cloud.checkpoints import digest
from cloud.drive_sync import validate_session_id, validate_village_key
from src.portable_store import date, village_key

EXPORT_SCHEMA_VERSION = 2


class VillageExports:
    def __init__(self, checkpoints):
        self.checkpoints = checkpoints
        self.remote = f"{checkpoints.remote}/village-workbooks"
        self.catalog_path = f"{self.remote}/catalog-v1.json"
        self.entries = {}
        self.unavailable = set()

    def load(self):
        self.checkpoints.load_index()
        raw = self.checkpoints._run("cat", self.catalog_path, missing=True)
        self.entries = json.loads(raw) if raw else {}

    def record_digest(self, key):
        return self.checkpoints.index.get(f"records/{key}/ror.jsonl")

    def fresh(self, key, now=None):
        entry = self.entries.get(key)
        if not entry or not self.record_digest(key) or entry.get("record_digest") != self.record_digest(key):
            return False
        manifest = self.checkpoints.index.get(f"manifests/{key}/khatas.json")
        if not manifest or entry.get("manifest_digest") != manifest:
            return False
        if int(entry.get("export_schema", 1) or 1) < EXPORT_SCHEMA_VERSION:
            return False
        if int(entry.get("rows", 0) or 0) <= 0:
            return False
        now = now or datetime.now(timezone.utc)
        checked = date(entry.get("checked_at"))
        return bool(checked and checked <= now < checked + timedelta(days=10))

    def classify_villages(self, keys, now=None):
        fresh_keys, stale_keys = [], []
        for key in keys:
            if self.fresh(key, now=now):
                fresh_keys.append(key)
            else:
                stale_keys.append(key)
        return fresh_keys, stale_keys

    def workbook_url_path(self, key):
        return f"{self.remote}/{validate_village_key(key)}/Bhulekh.xlsx"

    def fetch(self, key, folder):
        entry = self.entries[key]
        dest = Path(folder) / validate_village_key(key) / "Bhulekh.xlsx"
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.checkpoints._run("copyto", self.workbook_url_path(key), str(dest), "--ignore-times")
            if digest(dest) != entry["sha256"]:
                raise RuntimeError("Saved village workbook checksum mismatch")
        except (OSError, RuntimeError, ValueError):
            self.unavailable.add(key)
            raise
        return {**entry, "path": str(dest), "village_key": key}

    def unchanged(self, key):
        entry = self.entries.get(key)
        records = self.record_digest(key)
        return bool(
            records
            and entry
            and entry["record_digest"] == records
            and int(entry.get("export_schema", 1) or 1) >= EXPORT_SCHEMA_VERSION
            and int(entry.get("rows", 0) or 0) > 0
        )

    def cached_discovery(self):
        cached = {}
        for key in self.checkpoints.villages:
            if self.fresh(key):
                path = self.checkpoints.root / "manifests" / key / "khatas.json"
                cached[key] = json.loads(path.read_text(encoding="utf-8"))["khatas"]
        return cached

    def publish(self, artifacts, session, records):
        # Publish the workbook before its catalog entry. A failed or interrupted
        # update cannot make an unverified file eligible for the fast path.
        tasks_by_village = {}
        for task in session["tasks"].values():
            tasks_by_village.setdefault(village_key(task["village"]), []).append(task)

        updated = self.entries.copy()
        for artifact in artifacts:
            key = artifact["village_key"]
            if not key:
                continue
            village = session["villages"][key]
            tasks = tasks_by_village.get(key, [])
            if village["status"] != "discovered" or not tasks or any(
                task["status"] not in ("done", "reused") for task in tasks
            ):
                continue
            if int(artifact.get("rows", 0) or 0) <= 0:
                continue
            manifest_path = f"manifests/{key}/khatas.json"
            manifest = json.loads((self.checkpoints.root / manifest_path).read_text(encoding="utf-8"))
            record_digest = self.record_digest(key)
            if not record_digest:
                continue
            path = Path(artifact["path"])
            checksum = digest(path)
            if key in self.unavailable or self.entries.get(key, {}).get("sha256") != checksum:
                self.checkpoints._run("copyto", str(path), self.workbook_url_path(key), "--checksum")
            updated[key] = {
                "record_digest": record_digest,
                "manifest_digest": self.checkpoints.index[manifest_path],
                "checked_at": manifest["discovered_at"],
                "next_expiry": min(records[t["key"]]["expires_at"] for t in tasks),
                "session_id": validate_session_id(session["id"]),
                "sha256": checksum,
                "khatas": len(tasks),
                "rows": artifact["rows"],
                "name": artifact["name"],
                "export_schema": EXPORT_SCHEMA_VERSION,
            }
        if updated != self.entries:
            with tempfile.TemporaryDirectory() as tmp:
                catalog = Path(tmp) / "catalog.json"
                catalog.write_text(json.dumps(updated, separators=(",", ":")), encoding="utf-8")
                self.checkpoints._run("copyto", str(catalog), self.catalog_path, "--ignore-times")
            self.entries = updated
