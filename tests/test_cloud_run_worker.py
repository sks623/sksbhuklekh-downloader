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
