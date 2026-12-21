"""Durable cloud checkpoints. The index is replaced only after blobs are verified."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path, PurePosixPath

from .drive_sync import DEFAULT_REMOTE_BASE, pull_for_villages, rclone_config_file, validate_session_id


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class DriveCheckpoints:
    def __init__(self, root, villages, config, remote=None):
        self.root = Path(root)
        self.villages = tuple(villages)
        self.config = config
        self.remote = (remote or DEFAULT_REMOTE_BASE).rstrip("/")
        self.index = {}
        self.index_loaded = False
        self._verified = False
        self.index_path = f"{self.remote}/checkpoint-index-v1.json"

    def _run(self, *args, missing=False):
        with rclone_config_file(self.config) as config_path:
            proc = subprocess.run(
                ["rclone", *args, "--config", config_path], capture_output=True, timeout=300,
            )
        if proc.returncode == 0:
            return proc.stdout
        if missing and proc.returncode in (3, 4):
            return None
        error = proc.stderr.decode(errors="replace").lower()
        for markers, hint in [
            (("didn't find section", "config file not found"), "Check the rclone remote name and config section."),
            (("invalid_grant", "invalid_client", "unable to refresh", "no token"), "Reauthorize the dedicated Google account."),
            (("403", "insufficient", "forbidden"), "Check Google Drive API access and folder write permissions."),
            (("directory not found", "404"), "Check the dedicated Drive folder and remote base."),
        ]:
            if any(marker in error for marker in markers):
                raise RuntimeError(f"Drive {args[0]} failed. {hint}")
        raise RuntimeError(f"Drive {args[0]} failed (exit {proc.returncode})")

    def _selected(self, name, session_id):
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Invalid path in checkpoint index")
        if name == "migration.json":
            return True
        if session_id and name.startswith(f"sessions/{session_id}/"):
            return True
        return any(name.startswith(f"{kind}/{village}/")
                   for kind in ("records", "manifests", "indexes") for village in self.villages)

    def verify_access(self):
        if self._verified:
            return
        # Challenge the same folder used for checkpoints, including write access.
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe"
            payload = uuid.uuid4().hex.encode()
            probe.write_bytes(payload)
            remote_probe = f"{self.remote}/checkpoint-probe"
            self._run("copyto", str(probe), remote_probe, "--ignore-times")
            if self._run("cat", remote_probe) != payload:
                raise RuntimeError("Drive write verification failed")
        self._verified = True

    def load_index(self):
        if not self.index_loaded:
            raw = self._run("cat", self.index_path, missing=True)
            self.index = json.loads(raw) if raw is not None else {}
            self.index_loaded = True

    def restore(self, session_id=None):
        self.load_index()
        if not self.index:
            pull_for_villages(self.root, self.villages, self.remote, self.config, exact=True)
        selected = {name: checksum for name, checksum in self.index.items()
                    if self._selected(name, session_id)}
        if session_id and f"sessions/{session_id}/state.json" not in selected:
            raise RuntimeError("The selected session has no committed checkpoint")
        if not selected:
            return
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            hashes = set(selected.values())
            if any(not isinstance(h, str) or len(h) != 64 or
                   any(c not in "0123456789abcdef" for c in h) for h in hashes):
                raise ValueError("Invalid checksum in checkpoint index")
            listing = staging / "files"
            listing.write_text("\n".join(sorted(hashes)) + "\n")
            blobs = staging / "blobs"
            self._run("copy", f"{self.remote}/checkpoint-blobs-v1", str(blobs),
                      "--files-from-raw", str(listing), "--transfers", "16", "--checkers", "16", "--fast-list")
            for checksum in hashes:
                if digest(blobs / checksum) != checksum:
                    raise RuntimeError("Drive checkpoint integrity verification failed")
            for name, checksum in selected.items():
                dest = self.root / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(blobs / checksum, dest)

    def save(self, session_id):
        # Upload changed content by hash, leaving the old index usable during upload.
        next_index = self.index.copy()
        folders = [self.root / "sessions" / session_id]
        folders.extend(self.root / kind / village
                       for kind in ("records", "manifests", "indexes") for village in self.villages)
        existing_hashes = set(self.index.values())
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            blobs = staging / "blobs"
            blobs.mkdir()
            files = [path for folder in folders for path in folder.rglob("*") if path.is_file()]
            if (self.root / "migration.json").exists():
                files.append(self.root / "migration.json")
            for path in files:
                if path.name == ".writer.lock" or ".tmp" in path.name:
                    continue
                checksum = digest(path)
                next_index[path.relative_to(self.root).as_posix()] = checksum
                if checksum not in existing_hashes and not (blobs / checksum).exists():
                    shutil.copyfile(path, blobs / checksum)
            state = f"sessions/{session_id}/state.json"
            if state not in next_index:
                raise RuntimeError("Controller did not write a session checkpoint")
            if any(blobs.iterdir()):
                remote_blobs = f"{self.remote}/checkpoint-blobs-v1"
                self._run("copy", str(blobs), remote_blobs, "--immutable", "--checksum",
                          "--transfers", "16", "--checkers", "16")
            index = staging / "index.json"
            index.write_text(json.dumps(next_index, separators=(",", ":")), encoding="utf-8")
            self._run("copyto", str(index), self.index_path, "--ignore-times")
            if self._run("cat", self.index_path) != index.read_bytes():
                raise RuntimeError("Drive checkpoint index verification failed")
        self.index = next_index

    def save_exports(self, session_id, paths):
        target = f"{self.remote}/generated-exports/{validate_session_id(session_id)}"
        for path in paths:
            path = Path(path)
            self._run("copyto", str(path), f"{target}/{path.name}", "--checksum")

    def prune_exports(self):
        self._run("delete", f"{self.remote}/generated-exports", "--min-age", "30d", missing=True)


class VillageStoreGroup:
    """Coordinate isolated per-village DriveCheckpoints under a shared remote root."""

    def __init__(self, root, villages, config, remote_root):
        self.root = Path(root)
        self.villages = tuple(villages)
        self.config = config
        self.remote_root = remote_root.rstrip("/")
        self.stores = {
            key: DriveCheckpoints(self.root / key, [key], config, f"{self.remote_root}/villages/{key}")
            for key in self.villages
        }

    def store(self, key):
        return self.stores[key]
