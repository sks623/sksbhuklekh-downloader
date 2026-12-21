"""Targeted Google Drive sync preserving the local portable_data/ directory layout."""
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

DEFAULT_REMOTE_BASE = "gdrive:portable_data"
KEY_PATTERN = re.compile(r"^\d+/\d+/\d+$")
SESSION_PATTERN = re.compile(r"^[a-f0-9]{32}$")


def validate_village_key(key):
    if not KEY_PATTERN.fullmatch(str(key)):
        raise ValueError(f"Invalid village key: {key}")
    return str(key)


def validate_session_id(session_id):
    if not SESSION_PATTERN.fullmatch(str(session_id)):
        raise ValueError(f"Invalid session ID: {session_id}")
    return str(session_id)


def drive_configured(rclone_conf=None):
    return bool(
        (rclone_conf or os.environ.get("GDRIVE_RCLONE_CONF", "")).strip()
        or os.environ.get("RCLONE_CONFIG", "").strip()
    )


@contextmanager
def rclone_config_file(rclone_conf=None):
    """Yield path to a temporary rclone config file when GDRIVE_RCLONE_CONF is provided."""
    raw = (rclone_conf if rclone_conf is not None else os.environ.get("GDRIVE_RCLONE_CONF", "")).strip()
    if raw:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".conf", delete=False) as handle:
            handle.write(raw + "\n")
            temp_path = Path(handle.name)
        try:
            yield str(temp_path)
        finally:
            temp_path.unlink(missing_ok=True)
    else:
        existing = os.environ.get("RCLONE_CONFIG", "").strip()
        if not existing:
            raise RuntimeError("Google Drive sync requested without GDRIVE_RCLONE_CONF or RCLONE_CONFIG")
        yield existing


def _build_pull_includes(village_keys, *, exact=False):
    keys = [validate_village_key(k) for k in dict.fromkeys(village_keys)]
    lines = ["/migration.json"]
    if len(keys) > 25 and not exact:
        tahasils = sorted({k.rsplit("/", 1)[0] for k in keys})
        for dt in tahasils:
            lines.extend([f"/records/{dt}/**", f"/manifests/{dt}/**", f"/indexes/{dt}/**"])
    else:
        for k in keys:
            lines.extend([f"/records/{k}/**", f"/manifests/{k}/**", f"/indexes/{k}/**"])
    return lines


def _build_push_includes(session_id, village_keys):
    sid = validate_session_id(session_id)
    keys = [validate_village_key(k) for k in dict.fromkeys(village_keys)]
    lines = [f"/sessions/{sid}/**", f"/exports/{sid}/**"]
    if len(keys) > 25:
        tahasils = sorted({k.rsplit("/", 1)[0] for k in keys})
        for dt in tahasils:
            lines.extend([f"/records/{dt}/**", f"/manifests/{dt}/**", f"/indexes/{dt}/**"])
    else:
        for k in keys:
            lines.extend([f"/records/{k}/**", f"/manifests/{k}/**", f"/indexes/{k}/**"])
    return lines


def _run_rclone_copy(source, dest, include_lines, config_path, runner=subprocess.run):
    if not shutil.which("rclone") and runner is subprocess.run:
        raise RuntimeError("rclone binary is not installed in PATH")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as inc:
        inc.write("- **/.writer.lock\n- **/*.tmp*\n")
        inc.writelines(f"+ {pattern}\n" for pattern in include_lines)
        inc.write("- **\n")
        inc_path = Path(inc.name)
    try:
        cmd = [
            "rclone",
            "copy",
            str(source),
            str(dest),
            "--config",
            str(config_path),
            "--filter-from",
            str(inc_path),
            "--transfers",
            "16",
            "--checkers",
            "16",
            "--fast-list",
            "--create-empty-src-dirs=false",
        ]
        return runner(cmd, check=False, capture_output=True, text=True, timeout=300)
    finally:
        inc_path.unlink(missing_ok=True)


def pull_for_villages(data_root, village_keys, remote_base=None, rclone_conf=None, runner=subprocess.run, *, exact=False):
    """Download existing records/manifests/indexes for selected villages from Google Drive."""
    root = Path(data_root)
    root.mkdir(parents=True, exist_ok=True)
    remote = (remote_base or os.environ.get("GDRIVE_REMOTE_BASE") or DEFAULT_REMOTE_BASE).rstrip("/")
    includes = _build_pull_includes(village_keys, exact=exact)
    with rclone_config_file(rclone_conf) as cfg:
        proc = _run_rclone_copy(remote, str(root), includes, cfg, runner=runner)
    # rclone exit code 3 (directory not found) is expected on the very first run before Drive has data.
    if proc.returncode not in (0, 3):
        raise RuntimeError(f"Google Drive pull failed (code {proc.returncode}): {proc.stderr.strip()}")
    return proc.returncode


def push_session_outputs(data_root, session_id, village_keys, remote_base=None, rclone_conf=None, runner=subprocess.run):
    """Upload updated records, manifests, indexes, session state, and exports to Google Drive."""
    root = Path(data_root)
    remote = (remote_base or os.environ.get("GDRIVE_REMOTE_BASE") or DEFAULT_REMOTE_BASE).rstrip("/")
    includes = _build_push_includes(session_id, village_keys)
    with rclone_config_file(rclone_conf) as cfg:
        proc = _run_rclone_copy(str(root), remote, includes, cfg, runner=runner)
    if proc.returncode != 0:
        raise RuntimeError(f"Google Drive push failed (code {proc.returncode}): {proc.stderr.strip()}")
    return proc.returncode
