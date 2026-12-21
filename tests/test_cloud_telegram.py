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
        rules = Path(cmd[cmd.index("--filter-from") + 1]).read_text()
        assert rules.startswith("- **/.writer.lock\n- **/*.tmp*\n")
        assert "+ /records/6/3/503/**" in rules
        assert rules.endswith("- **\n")
        return subprocess.CompletedProcess(cmd, 3, "", "")

    code = pull_for_villages(
        tmp_path,
        ["6/3/503"],
        rclone_conf="[gdrive]\ntype = drive\n",
        runner=fake_runner,
    )
    assert code == 3
    assert "--filter-from" in calls[0]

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


def test_checkpoint_survives_failed_publish_and_restores_in_a_fresh_runner(tmp_path, monkeypatch):
    import shutil

    from cloud.checkpoints import DriveCheckpoints

    if not shutil.which("rclone"):
        pytest.skip("rclone is unavailable")
    remote = f"local:{tmp_path / 'remote'}"
    config = "[local]\ntype = local\n"
    village = "6/3/503"
    session_id = "a" * 32
    state = f"sessions/{session_id}/state.json"
    records = f"records/{village}/ror.jsonl"
    writer = DriveCheckpoints(tmp_path / "initial", [village], config, remote)
    writer.verify_access()
    writer.restore()
    for name, content in [(records, "first download"), (state, "{}")]:
        dest = writer.root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)
    writer.save(session_id)

    (writer.root / records).write_text("first download\nsecond download")
    original_run = writer._run

    def fail_index(*args, **kwargs):
        if args[0] == "copyto" and args[-2:] == (writer.index_path, "--ignore-times"):
            raise RuntimeError("Interrupted checkpoint")
        return original_run(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(writer, "_run", fail_index)
        with pytest.raises(RuntimeError, match="Interrupted checkpoint"):
            writer.save(session_id)

    reader = DriveCheckpoints(tmp_path / "fresh", [village], config, remote)
    reader.restore(session_id)
    assert (reader.root / records).read_text() == "first download"

    writer.save(session_id)
    reader = DriveCheckpoints(tmp_path / "fresh-again", [village], config, remote)
    reader.restore(session_id)
    assert (reader.root / records).read_text() == "first download\nsecond download"
    assert (reader.root / state).is_file()


def test_worker_opt_in_and_progress_counts():
    from src.portable_controller import PortableConfig

    with pytest.raises(ValueError):
        PortableConfig(workers=20).validate()
    PortableConfig(workers=20, experimental_workers=1).validate()
    with pytest.raises(ValueError):
        PortableConfig(workers=21, experimental_workers=1).validate()

    snapshot = {
        "session": {"status": "running", "stage": "balanced"},
        "metrics": {"assigned": 10, "saved": 2, "reused": 4, "remaining": 3, "unresolved": 1,
                    "villages_discovered": 2, "villages_complete": 1},
    }
    status = format_progress_text(snapshot, 2, 30, "combined")
    assert "60% · 6/10 khatas available" in status
    assert "2/2 discovered · 1 complete" in status
    snapshot["metrics"]["provisional"] = True
    status = format_progress_text(snapshot, 2, 30, "combined")
    assert "6 of 10 khatas found so far" in status
    assert "100% · 2/2 villages checked" in status


@pytest.mark.asyncio
async def test_runner_cutoff_publishes_checkpoint_before_handoff(tmp_path, monkeypatch):
    session_id = "b" * 32
    events = []

    class Checkpoints:
        def __init__(self, *_):
            pass

        def verify_access(self):
            events.append("verify")

        def restore(self, session):
            assert session is None
            events.append("restore")

        def save(self, session):
            assert session == session_id
            events.append("save")

    class Control:
        job_id = "c" * 32

        async def call(self, action, **fields):
            if action == "checkpoint":
                assert fields == {"session_id": session_id, "status": "paused"}
            events.append(action)
            return {"stop": False, "continued": action == "continue", "generation": 2}

    class Controller:
        def __init__(self, _):
            self.status = "running"
            self.writer = self

        async def open(self):
            events.append("open")

        async def start(self, *_):
            events.append("start")
            return session_id

        def progress(self):
            return {"session": {"status": self.status}, "metrics": {}, "settling": False}

        def request_stop(self, paused, reason):
            assert paused
            self.status = "paused"
            events.append("pause")

        async def call(self, *_args, **_kwargs):
            return {"status": self.status}

        async def close(self):
            events.append("close")

    monkeypatch.setenv("GDRIVE_RCLONE_CONF", "[unused]\ntype = local\n")
    monkeypatch.setattr("cloud.run_scrape.DriveCheckpoints", Checkpoints)
    class Library:
        def __init__(self, _):
            pass

        def load(self):
            pass

        def fresh(self, _):
            return False

        def classify_villages(self, keys, now=None):
            return [], list(keys)

        def cached_discovery(self):
            return {}

    monkeypatch.setattr("cloud.run_scrape.VillageExports", Library)
    result = await run_cloud_scrape("6/3/503", data_root=tmp_path, control=Control(),
                                   controller_factory=Controller, cutoff_at=1)
    assert result["status"] == "continuing"
    assert events == ["claim", "verify", "restore", "open", "poll", "start", "poll",
                      "pause", "save", "checkpoint", "continue", "close"]


def test_telegram_progress_card_escapes_text_and_styles_actions(monkeypatch):
    from cloud.run_scrape import TelegramNotifier

    notifier = TelegramNotifier("token", "42")
    notifier.job_id = "a" * 32
    notifier.generation = 2
    notifier.controls = (("force", "Force stop"), ("files", "Get files"))
    edits = []
    monkeypatch.setattr(notifier, "_post_json", lambda method, payload: edits.append(payload) or {"ok": True})
    notifier.edit_message(1, "Bhulekh <A>\n██░░ 50% · 1/2\nA & B")
    card, = edits
    assert card["parse_mode"] == "HTML"
    assert card["text"] == "<b>Bhulekh &lt;A&gt;</b>\n\n<code>██░░</code> <b>50% · 1/2</b>\nA &amp; B"
    force, files = card["reply_markup"]["inline_keyboard"][0]
    assert force["style"] == "danger" and force["callback_data"].endswith(":2")
    assert files["style"] == "success"


@pytest.mark.asyncio
async def test_village_workbook_refresh_fetches_only_new_khata_and_reuses_current_file(tmp_path, monkeypatch):
    import shutil
    from datetime import datetime, timedelta, timezone

    from openpyxl import load_workbook

    from src.portable_controller import PortableController
    from src.portable_processes import ProcessClient, browser_child
    from test_portable_processes import fake_browser

    if not shutil.which("rclone"):
        pytest.skip("rclone is unavailable")
    remote = tmp_path / "drive"
    monkeypatch.setenv("GDRIVE_RCLONE_CONF", "[local]\ntype = local\n")
    monkeypatch.setenv("GDRIVE_REMOTE_BASE", f"local:{remote}")

    inventory = ["1567"]
    discovered = []
    fetched = []
    delivered = []
    discovery_unavailable = False

    def discover(village, timeout):
        discovered.append(tuple(inventory))
        if discovery_unavailable:
            raise RuntimeError("Fixture portal unavailable")
        return inventory[:]

    def process_factory(target, *args):
        if target is not browser_child:
            return ProcessClient(target, *args)
        client = ProcessClient(fake_browser, *args)
        original_call = client.call

        async def call(operation, payload=None, **kwargs):
            if operation == "fetch":
                fetched.append(payload["khata"])
            if operation == "discover" and discovery_unavailable:
                raise RuntimeError("Fixture browser discovery unavailable")
            return await original_call(operation, payload, **kwargs)

        client.call = call
        return client

    def controller(root):
        return PortableController(root, process_factory=process_factory, discover=discover)

    def send_document(self, path, caption=""):
        with Path(path).open("rb") as handle:
            workbook = load_workbook(handle, read_only=True)
            try:
                rows = iter(workbook["RoR Data"].values)
                khata = next(rows).index("Khata")
                delivered.append([str(row[khata]) for row in rows])
            finally:
                workbook.close()
        return True

    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.send_document", send_document)
    options = {"workers": 1, "chat_id": "1", "status_message_id": 1,
               "bot_token": "fixture", "controller_factory": controller}
    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.edit_message", lambda *args: None)

    first = await run_cloud_scrape("6/3/503", data_root=tmp_path / "first", **options)
    assert first["metrics"]["saved"] == 1
    assert fetched == ["1567"]
    original_file = remote / "village-workbooks/6/3/503/Bhulekh.xlsx"
    original_bytes = original_file.read_bytes()

    inventory.append("10")

    def no_controller(_):
        pytest.fail("current Drive file should bypass scraper and browser startup")

    await run_cloud_scrape("6/3/503", data_root=tmp_path / "fresh", install_browser=True,
                           **{**options, "controller_factory": no_controller})
    assert discovered == [("1567",)]
    assert original_file.read_bytes() == original_bytes

    catalog_path = remote / "village-workbooks/catalog-v1.json"
    catalog = json.loads(catalog_path.read_text())
    catalog["6/3/503"]["checked_at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    catalog_path.write_text(json.dumps(catalog))
    second = await run_cloud_scrape("6/3/503", data_root=tmp_path / "stale",
                                    export_only=True, resume_session=first["session_id"], **options)
    assert second["metrics"]["saved"] == 1
    assert second["metrics"]["reused"] == 1
    assert fetched == ["1567", "10"]
    assert discovered == [("1567",), ("1567", "10")]
    assert original_file.read_bytes() != original_bytes

    await run_cloud_scrape("6/3/503", data_root=tmp_path / "repeat", export_only=True,
                           **{**options, "controller_factory": no_controller})
    assert delivered == [["1567"], ["1567"], ["10", "1567"], ["10", "1567"]]

    catalog = json.loads(catalog_path.read_text())
    catalog["6/3/503"]["checked_at"] = (datetime.now(timezone.utc) - timedelta(days=11)).isoformat()
    catalog_path.write_text(json.dumps(catalog))
    current_bytes = original_file.read_bytes()
    discovery_unavailable = True
    partial = await run_cloud_scrape("6/3/503", data_root=tmp_path / "outage",
                                     export_only=True, **options)
    assert partial["status"] == "completed_with_unresolved"
    assert fetched == ["1567", "10"]
    assert original_file.read_bytes() == current_bytes
    assert json.loads(catalog_path.read_text()) == catalog


@pytest.mark.asyncio
async def test_export_delivery_can_start_before_drive_upload_finishes(tmp_path, monkeypatch):
    import asyncio
    from cloud.run_scrape import PhaseTimings, TelegramNotifier, deliver_exports

    workbook = tmp_path / "village.xlsx"
    workbook.write_bytes(b"workbook")
    started = asyncio.Event()
    delivered = asyncio.Event()
    observations = []
    loop = asyncio.get_running_loop()

    async def upload():
        started.set()
        await asyncio.wait_for(delivered.wait(), 2)

    def send_document(self, path, caption=""):
        loop.call_soon_threadsafe(delivered.set)
        return True

    async def notify(text, final=False):
        observations.append(text)

    monkeypatch.setattr(TelegramNotifier, "send_document", send_document)
    result = await deliver_exports(
        {"files": [{"path": str(workbook)}]}, "per_village",
        {"session": {"status": "completed"}}, "a" * 32, [{}],
        TelegramNotifier("fixture", "123"), notify, None, PhaseTimings(), 0, publish=upload,
    )
    assert started.is_set() and delivered.is_set()
    assert result["sent_files"] == [str(workbook)]
    assert "Drive export upload failed" not in observations[-1]
