from pathlib import Path

from openpyxl import load_workbook

from src.db import Database
from src.excel_exporter import generate_final_excel


def seed(db: Database):
    with db.connect() as conn:
        tid = conn.execute(
            "INSERT INTO tahasils(name, name_odia, dropdown_value) VALUES ('T1', 'T1', '1')"
        ).lastrowid
        for index in range(12):
            conn.execute(
                "INSERT INTO villages(tahasil_id, name, name_odia, dropdown_value) VALUES (?, ?, ?, ?)",
                (tid, f"V{index}", f"V{index}", str(index)),
            )
    db.rebuild_aliases()
    return tid


def test_create_five_village_jobs(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    run_id, count = db.create_run_and_jobs(chunk_size=5, workers=3, tahasil_id=tahasil_id)
    assert run_id > 0
    assert count == 3
    jobs = db.job_list()
    sizes = sorted(len(__import__("json").loads(job["village_ids"])) for job in jobs)
    assert sizes == [2, 5, 5]


def test_claim_job_marks_running(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    job = db.claim_job("worker-test")
    assert job is not None
    assert job["worker_id"] == "worker-test"
    assert len(job["village_ids"]) == 5


def test_create_jobs_from_selected_village_ids(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    selected = [row["id"] for row in db.villages(tahasil_id=tahasil_id, limit=4)]
    _, count = db.create_run_and_jobs(chunk_size=5, workers=1, village_ids=selected)
    assert count == 1
    job = db.claim_job("worker-selected")
    assert job["village_ids"] == selected


def test_retry_job_stops_after_max_attempts(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    job = db.claim_job("worker-test", max_attempts=2)
    assert job is not None
    db.finish_job(job["id"], "retry", "portal timeout")
    job = db.claim_job("worker-test", max_attempts=2)
    assert job is not None
    db.finish_job(job["id"], "retry", "portal timeout again")
    assert db.claim_job("worker-test", max_attempts=2) is not None
    failed = [item for item in db.job_list(limit=10) if item["id"] == job["id"]][0]
    assert failed["status"] == "failed"


def test_claim_job_can_be_limited_to_current_run(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    old_run_id, _ = db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    old_job = db.claim_job("old-worker", run_id=old_run_id)
    db.finish_job(old_job["id"], "retry", "old retry")
    new_run_id, _ = db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    new_job = db.claim_job("new-worker", run_id=new_run_id)
    assert new_job is not None
    assert new_job["run_id"] == new_run_id


def test_archive_open_jobs_cancels_previous_queue(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    cancelled = db.archive_open_jobs("new run")
    assert cancelled == 3
    assert all(job["status"] == "cancelled" for job in db.job_list(limit=10))


def test_current_run_dashboard_uses_latest_non_cancelled_run(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    old_run_id, _ = db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    db.archive_open_jobs("new run")
    new_run_id, _ = db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    dashboard = db.current_run_dashboard()
    assert dashboard["run"] is None
    dashboard = db.current_run_dashboard(new_run_id)
    assert dashboard["run"]["id"] == new_run_id
    assert dashboard["run"]["id"] != old_run_id
    assert dashboard["metrics"]["assigned_villages"] == 12


def test_current_run_village_progress_counts_failed_and_pending_khatas(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    selected = [row["id"] for row in db.villages(tahasil_id=tahasil_id, limit=1)]
    run_id, _ = db.create_run_and_jobs(chunk_size=5, workers=1, village_ids=selected)
    village_id = selected[0]
    db.update_village_total(village_id, 3)
    db.save_ror(tahasil_id, village_id, 1, {"plots": [["1", "A", "", "", ""]]})
    db.mark_failed(tahasil_id, village_id, 2, "timeout")
    dashboard = db.current_run_dashboard(run_id)
    row = dashboard["villages"][0]
    assert row["status"] == "failed"
    assert row["scraped_khatiyans"] == 1
    assert row["failed_khatiyans"] == 1
    assert row["pending_khatiyans"] == 1
    assert row["can_retry_failed"] is True
    assert dashboard["metrics"]["failed_villages"] == 1
    assert dashboard["metrics"]["pending_khatiyans"] == 1


def test_retry_failed_run_contains_only_villages_with_failed_khatas(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    selected = [row["id"] for row in db.villages(tahasil_id=tahasil_id, limit=3)]
    db.update_village_total(selected[0], 2)
    db.mark_failed(tahasil_id, selected[0], 1, "timeout")
    _, count = db.create_run_and_jobs(chunk_size=5, workers=1, village_ids=selected, retry_failed_only=True)
    assert count == 1
    job = db.claim_job("retry-worker")
    assert job["village_ids"] == [selected[0]]
    assert db.khatiyans_to_scrape(selected[0], 2, retry_failed_only=True) == [1]


def test_recover_interrupted_run_resets_running_state(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    db.create_run_and_jobs(chunk_size=5, workers=1, tahasil_id=tahasil_id)
    job = db.claim_job("worker-test")
    db.set_worker("worker-test", status="running", current_job_id=job["id"], message="stuck")
    recovered = db.recover_interrupted_run("test recovery")
    assert recovered == 2
    stats = db.stats()
    assert stats["running_jobs"] == 0
    assert stats["retry_jobs"] == 1
    worker = db.workers()[0]
    assert worker["status"] == "idle"
    assert worker["message"] == "test recovery"


def test_startup_cleanup_hides_old_run_but_preserves_scraped_data(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    selected = [row["id"] for row in db.villages(tahasil_id=tahasil_id, limit=1)]
    db.create_run_and_jobs(chunk_size=5, workers=1, village_ids=selected)
    job = db.claim_job("worker-test")
    db.update_village_total(selected[0], 2)
    db.save_ror(tahasil_id, selected[0], 1, {"plots": [["1", "A", "", "", ""]]})
    db.set_worker("worker-test", status="running", current_job_id=job["id"], message="stuck")

    db.cleanup_startup_state()

    assert db.current_run_dashboard()["run"] is None
    status = db.selection_status(selected)
    assert status["villages"][0]["scraped_khatiyans"] == 1
    assert status["villages"][0]["pending_khatiyans"] == 1
    assert db.stats()["running_jobs"] == 0


def test_khatiyans_to_scrape_resume_modes(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    village_id = db.villages(tahasil_id=tahasil_id, limit=1)[0]["id"]
    db.update_village_total(village_id, 4)
    db.save_ror(tahasil_id, village_id, 1, {"plots": [["1", "A", "", "", ""]]})
    db.mark_failed(tahasil_id, village_id, 2, "timeout")

    assert db.khatiyans_to_scrape(village_id, 4, run_mode="missing_only") == [3, 4]
    assert db.khatiyans_to_scrape(village_id, 4, run_mode="failed_only") == [2]
    assert db.khatiyans_to_scrape(village_id, 4, run_mode="missing_and_failed") == [2, 3, 4]
    assert db.khatiyans_to_scrape(village_id, 4, force=True) == [1, 2, 3, 4]


def test_final_excel_excludes_total_rows_and_sorts(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    tahasil_id = seed(db)
    villages = db.villages(tahasil_id=tahasil_id, limit=2)
    first_id = villages[0]["id"]
    second_id = villages[1]["id"]
    db.update_village_total(first_id, 1)
    db.update_village_total(second_id, 1)
    db.save_ror(tahasil_id, second_id, 1, {
        "khatiyan_text": "1",
        "tenant": "B",
        "plots": [["2", "P", "", "", ""], ["", "Total", "", "", ""]],
    })
    db.save_ror(tahasil_id, first_id, 1, {
        "khatiyan_text": "1",
        "tenant": "A",
        "plots": [["1", "P", "", "", ""], ["", "total", "", "", ""]],
    })

    result = generate_final_excel(db, [second_id, first_id], output_dir=tmp_path / "outputs")
    workbook = load_workbook(result["path"])
    sheet = workbook["ROR Data"]
    rows = list(sheet.iter_rows(min_row=2, values_only=True))
    assert result["rows"] == 2
    assert all("total" not in str(row[13]).lower() for row in rows)
    assert [row[11] for row in rows] == sorted([row[11] for row in rows])


def test_resolve_village_names_for_upload_preview(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    seed(db)
    result = db.resolve_village_names(["V1", "missing village"])
    assert result[0]["status"] == "matched"
    assert result[0]["matches"][0]["name"] == "V1"
    assert result[1]["status"] == "unmatched"


def test_resolve_village_names_marks_duplicate_tehsils_ambiguous(tmp_path: Path):
    db = Database(tmp_path / "progress.db")
    with db.connect() as conn:
        t1 = conn.execute(
            "INSERT INTO tahasils(name, name_odia, dropdown_value) VALUES ('T1', 'T1', '1')"
        ).lastrowid
        t2 = conn.execute(
            "INSERT INTO tahasils(name, name_odia, dropdown_value) VALUES ('T2', 'T2', '2')"
        ).lastrowid
        conn.execute(
            "INSERT INTO villages(tahasil_id, name, name_odia, dropdown_value) VALUES (?, 'Same Village', 'Same Village', '1')",
            (t1,),
        )
        conn.execute(
            "INSERT INTO villages(tahasil_id, name, name_odia, dropdown_value) VALUES (?, 'Same Village', 'Same Village', '2')",
            (t2,),
        )
    db.rebuild_aliases()
    result = db.resolve_village_names(["Same Village"])
    assert result[0]["status"] == "ambiguous"
    assert len(result[0]["matches"]) == 2
