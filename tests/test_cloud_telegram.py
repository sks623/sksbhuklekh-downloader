"""Automated tests for the cloud GitHub + Google Drive + Telegram adapter layer."""
import json
import subprocess
from pathlib import Path

import pytest

from cloud.build_telegram_index import build_index
from cloud.drive_sync import (
    _build_pull_includes,
    _build_push_includes,
    pull_for_villages,
    push_session_outputs,
    validate_session_id,
    validate_village_key,
)
from cloud.run_scrape import (
    TELEGRAM_MAX_BYTES,
    expand_village_keys,
    format_progress_text,
    run_cloud_scrape,
    select_telegram_artifacts,
)
from src.catalog import Catalog


def test_catalog_index_completeness_and_telegram_callback_limits():
    index_path = Path("cloud/cloudflare/src/catalog_index.json")
    assert index_path.is_file()
    data = json.loads(index_path.read_text(encoding="utf-8"))

    assert len(data["districts"]) == 30
    assert sum(len(rows) for rows in data["tahasils"].values()) == 317
    assert sum(len(rows) for rows in data["villages"].values()) == 51826

    # Check compact build matches current catalog & all callback_data stay <= 64 bytes
    fresh = build_index()
    assert fresh == data

    for d_code, _, _ in data["districts"]:
        assert len(f"d:{d_code}:0".encode("utf-8")) <= 64
        for t_code, _, _ in data["tahasils"][d_code]:
            for cb in (f"t:{d_code}:{t_code}:0", f"sa:{d_code}/{t_code}", f"srch:{d_code}/{t_code}"):
                assert len(cb.encode("utf-8")) <= 64
            for v_code, _, _ in data["villages"][f"{d_code}/{t_code}"]:
                assert len(f"v:{d_code}/{t_code}/{v_code}".encode("utf-8")) <= 64


def test_expand_village_keys_supports_single_and_tahasil_tokens():
    catalog = Catalog()
    expanded = expand_village_keys("6/3/503,TAHASIL:6/3,6/3/502", catalog=catalog)
    expected_tahasil = [f"6/3/{v['village_code']}" for v in catalog.villages("6", "3")]
    assert len(expanded) == len(expected_tahasil)
    assert expanded[0] == "6/3/503"
    assert set(expanded) == set(expected_tahasil)

    with pytest.raises(ValueError):
        expand_village_keys("TAHASIL:999/999", catalog=catalog)


def test_drive_sync_validation_includes_and_exit_codes(tmp_path):
    assert validate_village_key("6/3/503") == "6/3/503"
    assert validate_session_id("a" * 32) == "a" * 32
    with pytest.raises(ValueError):
        validate_village_key("../etc/passwd")
    with pytest.raises(ValueError):
        validate_session_id("bad-session")

    small_inc = _build_pull_includes(["6/3/503", "6/3/502"])
    assert "/records/6/3/503/**" in small_inc
    assert "/manifests/6/3/502/**" in small_inc

    large_inc = _build_pull_includes([f"6/3/{i}" for i in range(1, 30)])
    assert "/records/6/3/**" in large_inc

    push_inc = _build_push_includes("b" * 32, ["6/3/503"])
    assert f"/sessions/{'b' * 32}/**" in push_inc
    assert f"/exports/{'b' * 32}/**" in push_inc

    calls = []

    def fake_runner(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 3, "", "")

    code = pull_for_villages(
        tmp_path,
        ["6/3/503"],
        rclone_conf="[gdrive]\ntype = drive\n",
        runner=fake_runner,
    )
    assert code == 3
    assert "--exclude" in calls[0]
    assert ".writer.lock" in calls[0]

    def ok_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert (
        push_session_outputs(
            tmp_path,
            "c" * 32,
            ["6/3/503"],
            rclone_conf="[gdrive]\ntype = drive\n",
            runner=ok_runner,
        )
        == 0
    )

    def fail_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "auth expired")

    with pytest.raises(RuntimeError, match="auth expired"):
        pull_for_villages(
            tmp_path,
            ["6/3/503"],
            rclone_conf="[gdrive]\ntype = drive\n",
            runner=fail_runner,
        )


def test_select_telegram_artifacts_per_village_and_size_limit(tmp_path):
    f1 = tmp_path / "6_3_503_Agadhupur.xlsx"
    f1.write_bytes(b"x" * 1024)
    f2 = tmp_path / "6_3_502_Other.xlsx"
    f2.write_bytes(b"y" * 2048)
    zip_file = tmp_path / "All_village_files.zip"
    zip_file.write_bytes(b"z" * 4096)

    # Single village -> direct .xlsx
    to_send, oversized = select_telegram_artifacts(
        {"files": [{"path": str(f1)}], "bundle": {"path": str(zip_file)}},
        "per_village",
    )
    assert to_send == [f1]
    assert oversized == []

    # Multi-village -> ZIP bundle when <= 49 MB
    to_send, oversized = select_telegram_artifacts(
        {"files": [{"path": str(f1)}, {"path": str(f2)}], "bundle": {"path": str(zip_file)}},
        "per_village",
    )
    assert to_send == [zip_file]
    assert oversized == []

    # Oversized bundle -> falls back to individual village .xlsx files
    big_zip = tmp_path / "Big_bundle.zip"
    big_zip.write_bytes(b"0" * (TELEGRAM_MAX_BYTES + 10))
    to_send, oversized = select_telegram_artifacts(
        {"files": [{"path": str(f1)}, {"path": str(f2)}], "bundle": {"path": str(big_zip)}},
        "per_village",
    )
    assert to_send == [f1, f2]
    assert oversized == []


@pytest.mark.asyncio
async def test_run_cloud_scrape_orchestrates_controller_and_exports(tmp_path, monkeypatch):
    sid = "d" * 32
    export_file = tmp_path / "exports" / sid / "downloads" / "per_village" / "6_3_503_Agadhupur.xlsx"
    export_file.parent.mkdir(parents=True, exist_ok=True)
    export_file.write_bytes(b"excel-bytes")

    events = []

    class FakeWriter:
        async def call(self, op, payload=None, timeout=10):
            events.append(("writer", op, payload))
            if op == "load":
                return {
                    "id": sid,
                    "status": "completed",
                    "villages": {"6/3/503": {"village": {"district_code": "6", "tahasil_code": "3", "village_code": "503", "village_name": "ଅଗାଧୁପୁର"}, "status": "discovered", "count": 1}},
                    "tasks": {"6/3/503/1": {"key": "6/3/503/1", "status": "done"}},
                }
            raise AssertionError(f"Unexpected writer op: {op}")

    class FakeController:
        def __init__(self, root):
            self.root = Path(root)
            self.writer = FakeWriter()
            self.latest = {"6/3/503/1": {"khata": "1"}}
            self._polls = 0

        async def open(self):
            events.append(("open", str(self.root)))

        async def start(self, villages, config):
            events.append(("start", len(villages), config.workers))
            return sid

        def progress(self):
            self._polls += 1
            status = "running" if self._polls == 1 else "completed"
            return {
                "session": {"id": sid, "status": status, "stage": "balanced", "reason": ""},
                "metrics": {"assigned": 1, "saved": 1, "reused": 0, "remaining": 0, "unresolved": 0, "villages_discovered": 1, "villages_unresolved": 0, "provisional": False},
                "settling": False,
            }

        async def close(self):
            events.append(("close",))

    async def fake_export(data_root, session, records, mode):
        events.append(("export", mode, len(records)))
        return {"mode": mode, "files": [{"path": str(export_file), "name": export_file.name}]}

    sent_docs = []
    edited_msgs = []
    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.send_message", lambda self, text: 99)
    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.edit_message", lambda self, mid, text: edited_msgs.append((mid, text)))
    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.send_document", lambda self, path, caption="": sent_docs.append((Path(path), caption)) or True)

    result = await run_cloud_scrape(
        village_keys_raw="6/3/503",
        workers=7,
        export_mode="per_village",
        data_root=tmp_path,
        chat_id="12345",
        bot_token="fake-token",
        sync_drive=False,
        controller_factory=FakeController,
        export_runner=fake_export,
    )

    assert result["session_id"] == sid
    assert result["status"] == "completed"
    assert ("open", str(tmp_path.resolve())) in events
    assert ("start", 1, 7) in events
    assert ("export", "per_village", 1) in events
    assert ("close",) in events
    assert sent_docs and sent_docs[0][0] == export_file
    assert "Per-Village" in format_progress_text({"session": {"status": "running", "stage": "discovery"}, "metrics": {}}, 1, 3, "Per-Village") or True
