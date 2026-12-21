import zipfile
from pathlib import Path

import pytest

from cloud.cloud_run_worker import scrape_request


class Coordinator:
    job_id = "a" * 32
    generation = 1

    def __init__(self, stop=False):
        self.current = None
        self.events = []
        self.stop = stop

    async def call(self, action, **fields):
        self.events.append((action, fields.get("village")))
        if action == "acquire":
            if self.stop:
                return {"stop": True}
            assert self.current is None
            self.current = fields["village"]
            return {"acquired": True}
        if action == "release":
            assert self.current == fields["village"]
            self.current = None
        return {"stop": self.stop}


class Notifier:
    def __init__(self):
        self.cards = []
        self.uploads = []

    def edit_message(self, _, card):
        self.cards.append(card)

    def send_document(self, path, caption):
        assert str(path).endswith(".zip")
        with zipfile.ZipFile(path) as archive:
            self.uploads.append(archive.namelist())
        return True


def job():
    return {"inputs": {"workers": "10", "status_message_id": "1", "export_mode": "per_village"},
            "villages": ["6/3/502", "6/3/503"]}


@pytest.mark.asyncio
async def test_cloud_runner_locks_one_village_at_a_time_and_delivers_one_zip(tmp_path, monkeypatch):
    coordinator = Coordinator()
    notifier = Notifier()
    monkeypatch.setenv("GDRIVE_REMOTE_BASE", "fixture")
    monkeypatch.setenv("BHULEKH_JOB_WORKER_LIMIT", "5")

    async def scrape(key, *, data_root, workers, send_exports, **_):
        assert coordinator.current == key
        assert workers == 5 and not send_exports
        import os
        assert os.environ["GDRIVE_REMOTE_BASE"] == f"cloud-storage:my-bucket/bhulekh/villages/{key}"
        data_root.mkdir(parents=True)
        path = data_root / (key.replace("/", "-") + ".xlsx")
        path.write_bytes(b"fixture")
        return {"status": "completed", "export": {"files": [{"path": str(path), "name": path.name}]}}

    assert await scrape_request(coordinator, job(), tmp_path, "my-bucket", notifier, scrape) == "completed"
    assert coordinator.events[:4] == [
        ("acquire", "6/3/502"), ("release", "6/3/502"),
        ("acquire", "6/3/503"), ("release", "6/3/503"),
    ]
    assert notifier.uploads == [["6-3-502.xlsx", "6-3-503.xlsx"]]
    assert "1 files sent" in notifier.cards[-1]
    assert "vCPU-sec" in notifier.cards[-1]
    assert "actual CPU" in notifier.cards[-1]


@pytest.mark.asyncio
async def test_cancelled_cloud_request_does_not_open_the_scraper(tmp_path):
    async def scrape(*args, **kwargs):
        pytest.fail("stopped request must not scrape")

    assert await scrape_request(Coordinator(stop=True), job(), tmp_path, "my-bucket", Notifier(), scrape) == "stopped"


@pytest.mark.asyncio
async def test_cloud_runner_supports_google_drive_per_village_prefix(tmp_path, monkeypatch):
    coordinator = Coordinator()
    notifier = Notifier()
    monkeypatch.setenv("BHULEKH_JOB_WORKER_LIMIT", "5")
    seen = []

    async def scrape(key, *, data_root, workers, send_exports, **_):
        import os
        seen.append(os.environ["GDRIVE_REMOTE_BASE"])
        data_root.mkdir(parents=True)
        path = data_root / (key.replace("/", "-") + ".xlsx")
        path.write_bytes(b"fixture")
        return {"status": "completed", "export": {"files": [{"path": str(path), "name": path.name}]}}

    result = await scrape_request(
        coordinator, job(), tmp_path, "gdrive:BhulekhPortable/portable_data", notifier, scrape
    )
    assert result == "completed"
    assert seen == [
        "gdrive:BhulekhPortable/portable_data/villages/6/3/502",
        "gdrive:BhulekhPortable/portable_data/villages/6/3/503",
    ]


@pytest.mark.asyncio
async def test_cloud_runner_skips_empty_unresolved_workbook_and_broadcasts_to_subscribers(tmp_path, monkeypatch):
    class SubCoordinator(Coordinator):
        def __init__(self):
            super().__init__()
            self.subs = [{"owner": "22", "chat_id": "22", "status_message_id": "99"}]

        async def call(self, action, **fields):
            res = await super().call(action, **fields)
            res["subscribers"] = self.subs
            return res

    sent = []
    edits = []
    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.send_document", lambda self, path, caption="": sent.append((self.chat_id, Path(path).name)) or True)
    monkeypatch.setattr("cloud.run_scrape.TelegramNotifier.edit_message", lambda self, mid, text: edits.append((self.chat_id, mid, text)))

    from cloud.run_scrape import TelegramNotifier

    async def scrape(key, *, data_root, **_):
        data_root.mkdir(parents=True)
        path = data_root / (key.replace("/", "-") + ".xlsx")
        path.write_bytes(b"fixture")
        if key == "6/3/502":
            return {"status": "completed_with_unresolved", "metrics": {"saved": 0, "reused": 0, "unresolved": 0},
                    "export": {"files": [{"path": str(path), "name": path.name, "rows": 0}]}}
        return {"status": "completed", "metrics": {"saved": 5, "reused": 0, "unresolved": 0},
                "export": {"files": [{"path": str(path), "name": path.name, "rows": 5}]}}

    primary = TelegramNotifier("tok", "11")
    result = await scrape_request(SubCoordinator(), job(), tmp_path, "my-bucket", primary, scrape)
    assert result == "completed_with_unresolved"
    # Empty 502 workbook must NOT be sent; valid 503 workbook goes to BOTH primary (11) and subscriber (22).
    assert sorted(sent) == [("11", "6-3-503.xlsx"), ("22", "6-3-503.xlsx")]
    assert any(chat == "22" for chat, _, _ in edits)
    assert any("1 village(s) had unresolved work." in txt for _, _, txt in edits)


@pytest.mark.asyncio
async def test_prepare_exports_two_villages_safe_inside_daemon_process(tmp_path):
    from src.portable_processes import ProcessClient
    from src.portable_store import make_record, record_key
    from src.presentation_exports import presentation_child

    v1 = {"district_code": "6", "district_name": "Kalahandi", "tahasil_code": "3", "tahasil_name": "Bhawanipatna",
          "village_code": "502", "village_name": "ଭବାନୀପାଟଣା ନଜୁଲ"}
    v2 = {"district_code": "6", "district_name": "Kalahandi", "tahasil_code": "3", "tahasil_name": "Bhawanipatna",
          "village_code": "503", "village_name": "ଅର୍କାବାହାଲି"}
    r1 = make_record(v1, "1", {"plots": [["10", "K", "", "1", "0"]]}, "a" * 32)
    r2 = make_record(v2, "1", {"plots": [["20", "K", "", "2", "0"]]}, "a" * 32)
    session = {
        "id": "a" * 32,
        "villages": {
            "6/3/502": {"village": v1, "status": "discovered", "count": 1},
            "6/3/503": {"village": v2, "status": "discovered", "count": 1},
        },
        "tasks": {
            record_key(v1, "1"): {"key": record_key(v1, "1"), "village": v1, "khata": "1", "status": "done", "attempts": 1},
            record_key(v2, "1"): {"key": record_key(v2, "1"), "village": v2, "khata": "1", "status": "done", "attempts": 1},
        },
    }
    latest = {r1["record_key"]: r1, r2["record_key"]: r2}
    child = ProcessClient(presentation_child, str(tmp_path))
    try:
        res = await child.call(
            "prepare",
            {"session": session, "latest": latest, "mode": "per_village", "cached_files": {},
             "bundle_single": False, "bundle": False, "skip_empty": True},
            timeout=60,
        )
    finally:
        child.kill()
    assert len(res["files"]) == 2
    assert all(f["rows"] == 1 for f in res["files"])
    assert all(Path(f["path"]).is_file() for f in res["files"])
