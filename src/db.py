import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from src.aliases import normalize_search, search_variants, transliterate_odia
from src.config.settings import DATABASE_PATH


class Database:
    def __init__(self, path: Path | str = DATABASE_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrate()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def migrate(self) -> None:
        with self.connect() as conn:
            self._ensure_core_tables(conn)
            self._add_column(conn, "villages", "name_alias", "TEXT")
            self._add_column(conn, "villages", "name_search", "TEXT")
            self._add_column(conn, "villages", "manual_alias", "TEXT")
            self._add_column(conn, "tahasils", "name_alias", "TEXT")
            self._add_column(conn, "tahasils", "name_search", "TEXT")
            self._ensure_new_tables(conn)
            self._add_column(conn, "khatiyans", "option_value", "TEXT")
            self._add_column(conn, "khatiyans", "option_text", "TEXT")
            self._add_column(conn, "khatiyans", "option_index", "INTEGER")
            self._add_column(conn, "khatiyans", "active", "INTEGER NOT NULL DEFAULT 1")
            self._add_column(conn, "khatiyans", "last_run_id", "INTEGER")
            self._add_column(conn, "scrape_jobs", "job_kind", "TEXT NOT NULL DEFAULT 'legacy'")
            self._add_column(conn, "scrape_jobs", "khata_ids", "TEXT NOT NULL DEFAULT '[]'")
            self._add_column(conn, "scraping_runs", "retry_round", "INTEGER NOT NULL DEFAULT 1")
            self._add_column(conn, "scraping_runs", "round_active", "INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_khata_identity ON khatiyans(village_id, option_value)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ror_khata ON ror_records(khatiyan_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_plot_ror ON plot_records(ror_record_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_run_status ON scrape_jobs(run_id, status, id)")
            conn.execute("CREATE TABLE IF NOT EXISTS engine_validation (village_id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, matched INTEGER NOT NULL DEFAULT 0, verified INTEGER NOT NULL DEFAULT 0, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            conn.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS capture_pending (village_id INTEGER NOT NULL, khatiyan_number INTEGER NOT NULL, PRIMARY KEY(village_id,khatiyan_number))")
            self.rebuild_aliases(conn)

    def _ensure_core_tables(self, conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tahasils (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                name_odia TEXT,
                dropdown_value TEXT,
                total_villages INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS villages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tahasil_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                name_odia TEXT,
                dropdown_value TEXT,
                total_khatiyans INTEGER DEFAULT 0,
                scraped_khatiyans INTEGER DEFAULT 0,
                failed_khatiyans INTEGER DEFAULT 0,
                last_updated TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_completed BOOLEAN DEFAULT 0,
                completed_at TIMESTAMP,
                FOREIGN KEY (tahasil_id) REFERENCES tahasils(id),
                UNIQUE(tahasil_id, name)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS khatiyans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                village_id INTEGER NOT NULL,
                khatiyan_number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'not_scraped',
                total_plots INTEGER DEFAULT 0,
                scraped_date TIMESTAMP,
                retry_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (village_id) REFERENCES villages(id),
                UNIQUE(village_id, khatiyan_number)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS errors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                khatiyan_id INTEGER,
                village_id INTEGER NOT NULL,
                tahasil_id INTEGER NOT NULL,
                khatiyan_number INTEGER NOT NULL,
                error_type TEXT NOT NULL,
                error_message TEXT,
                error_details TEXT,
                retry_count INTEGER DEFAULT 0,
                last_retry TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scraping_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_type TEXT NOT NULL,
                tahasil_id INTEGER,
                start_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                end_time TIMESTAMP,
                total_khatiyans INTEGER DEFAULT 0,
                scraped_success INTEGER DEFAULT 0,
                scraped_failed INTEGER DEFAULT 0,
                is_incremental BOOLEAN DEFAULT 0,
                parallel_browsers INTEGER DEFAULT 1,
                status TEXT DEFAULT 'running',
                notes TEXT
            )
        """)

    def _ensure_new_tables(self, conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scrape_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                chunk_index INTEGER NOT NULL,
                village_ids TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                worker_id TEXT,
                attempts INTEGER DEFAULT 0,
                started_at TIMESTAMP,
                completed_at TIMESTAMP,
                error TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (run_id) REFERENCES scraping_runs(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS worker_status (
                worker_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                current_job_id INTEGER,
                current_village_id INTEGER,
                current_khatiyan INTEGER,
                message TEXT,
                success_count INTEGER DEFAULT 0,
                failed_count INTEGER DEFAULT 0,
                last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS app_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                worker_id TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ror_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                khatiyan_id INTEGER NOT NULL,
                village_id INTEGER NOT NULL,
                tahasil_id INTEGER NOT NULL,
                khatiyan_text TEXT,
                tenant TEXT,
                water_tax TEXT,
                rent TEXT,
                cess TEXT,
                other_cess TEXT,
                description TEXT,
                special_case TEXT,
                publication_date TEXT,
                tax_date TEXT,
                raw_json TEXT,
                scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS plot_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ror_record_id INTEGER NOT NULL,
                plot_number TEXT,
                kisam TEXT,
                kisam_details TEXT,
                area TEXT,
                remarks TEXT,
                FOREIGN KEY (ror_record_id) REFERENCES ror_records(id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON scrape_jobs(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_villages_search ON villages(name_search)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_khatiyans_village_status ON khatiyans(village_id, status)")

    def _add_column(self, conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def rebuild_aliases(self, conn: sqlite3.Connection | None = None) -> int:
        owns_conn = conn is None
        if owns_conn:
            conn = sqlite3.connect(self.path)
            conn.row_factory = sqlite3.Row
        assert conn is not None

        count = 0
        for row in conn.execute("SELECT id, name, name_odia, manual_alias FROM villages"):
            odia = row["name_odia"] or row["name"]
            alias = row["manual_alias"] or transliterate_odia(odia)
            search = normalize_search(
                " ".join([odia, alias, row["manual_alias"] or "", *search_variants(alias)])
            )
            conn.execute(
                "UPDATE villages SET name_alias = ?, name_search = ? WHERE id = ?",
                (alias, search, row["id"]),
            )
            count += 1

        for row in conn.execute("SELECT id, name, name_odia FROM tahasils"):
            odia = row["name_odia"] or row["name"]
            alias = transliterate_odia(odia)
            conn.execute(
                "UPDATE tahasils SET name_alias = ?, name_search = ? WHERE id = ?",
                (alias, normalize_search(f"{odia} {alias}"), row["id"]),
            )

        if owns_conn:
            conn.commit()
            conn.close()
        return count

    def log(self, message: str, level: str = "INFO", worker_id: str | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO app_logs(level, message, worker_id) VALUES (?, ?, ?)",
                (level, message, worker_id),
            )

    def stats(self, run_id: int | None = None) -> dict[str, Any]:
        job_filter = "WHERE run_id = ?" if run_id else ""
        job_params: list[Any] = [run_id] if run_id else []
        with self.connect() as conn:
            row = conn.execute("""
                SELECT
                  (SELECT COUNT(*) FROM tahasils WHERE name NOT LIKE 'Test%') tahasils,
                  (SELECT COUNT(*) FROM villages v JOIN tahasils t ON t.id = v.tahasil_id WHERE t.name NOT LIKE 'Test%') villages,
                  (SELECT COUNT(*) FROM khatiyans) khatiyans,
                  (SELECT COUNT(*) FROM khatiyans WHERE status = 'scraped') scraped,
                  (SELECT COUNT(*) FROM khatiyans WHERE status = 'failed') failed
            """).fetchone()
            result = dict(row)
            job_counts = conn.execute(f"""
                SELECT
                  SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END) queued_jobs,
                  SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) running_jobs,
                  SUM(CASE WHEN status = 'retry' THEN 1 ELSE 0 END) retry_jobs,
                  SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) failed_jobs,
                  SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) done_jobs
                FROM scrape_jobs
                {job_filter}
            """, job_params).fetchone()
            result.update({key: int(job_counts[key] or 0) for key in job_counts.keys()})
            result["completion"] = round((result["scraped"] / result["khatiyans"] * 100), 2) if result["khatiyans"] else 0
            return result

    def tahasils(self) -> list[dict]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT id, name, name_odia, name_alias, dropdown_value, total_villages
                FROM tahasils
                WHERE name NOT LIKE 'Test%'
                ORDER BY name_alias, name
            """)]

    def villages(self, search: str = "", status: str = "all", tahasil_id: int | None = None, limit: int = 200) -> list[dict]:
        params: list[Any] = []
        where = ["t.name NOT LIKE 'Test%'"]
        if search:
            variants = search_variants(search)
            village_clauses = []
            for variant in variants:
                village_clauses.append("v.name_search LIKE ?")
                params.append(f"%{variant}%")
            where.append(f"(({ ' OR '.join(village_clauses) }) OR v.name LIKE ? OR t.name_search LIKE ?)")
            params.extend([f"%{search}%", f"%{normalize_search(search)}%"])
        if tahasil_id:
            where.append("v.tahasil_id = ?")
            params.append(tahasil_id)
        if status == "complete":
            where.append("v.is_completed = 1")
        elif status == "pending":
            where.append("(v.is_completed = 0 OR v.is_completed IS NULL)")
        elif status == "failed":
            where.append("v.failed_khatiyans > 0")
        params.append(limit)

        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"""
                SELECT v.id, v.tahasil_id, t.name tahasil_name, t.name_alias tahasil_alias,
                       v.name, v.name_odia, v.name_alias, v.name_search, v.manual_alias, v.dropdown_value,
                       v.total_khatiyans, v.scraped_khatiyans, v.failed_khatiyans,
                       v.is_completed, v.completed_at
                FROM villages v
                JOIN tahasils t ON t.id = v.tahasil_id
                WHERE {' AND '.join(where)}
                ORDER BY t.name_alias, v.name_alias, v.name
                LIMIT ?
            """, params)]

    def villages_by_ids(self, village_ids: list[int]) -> list[dict]:
        if not village_ids:
            return []
        placeholders = ",".join("?" for _ in village_ids)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"""
                SELECT v.id, v.tahasil_id, t.name tahasil_name, t.name_alias tahasil_alias,
                       v.name, v.name_odia, v.name_alias, v.manual_alias, v.dropdown_value,
                       v.total_khatiyans, v.scraped_khatiyans, v.failed_khatiyans,
                       v.last_updated, v.is_completed, v.completed_at
                FROM villages v
                JOIN tahasils t ON t.id = v.tahasil_id
                WHERE v.id IN ({placeholders}) AND t.name NOT LIKE 'Test%'
                ORDER BY t.name_alias, v.name_alias, v.name
            """, village_ids)]

    def resolve_village_names(self, names: list[str]) -> list[dict]:
        candidates = self.villages(limit=100000)
        resolved = []
        for row_number, raw_name in enumerate(names, 1):
            name = (raw_name or "").strip()
            if not name:
                continue
            variants = set(search_variants(name))
            exact = []
            fuzzy = []
            for village in candidates:
                searchable = village.get("name_search") or ""
                name_values = {
                    normalize_search(village.get("name") or ""),
                    normalize_search(village.get("name_odia") or ""),
                    normalize_search(village.get("name_alias") or ""),
                    normalize_search(village.get("manual_alias") or ""),
                }
                if normalize_search(name) in name_values or any(variant and variant in searchable.split() for variant in variants):
                    exact.append(village)
                elif any(variant and variant in searchable for variant in variants):
                    fuzzy.append(village)

            matches = exact or fuzzy[:10]
            resolved.append({
                "row": row_number,
                "input": name,
                "status": "matched" if len(matches) == 1 else "ambiguous" if len(matches) > 1 else "unmatched",
                "matches": matches[:10],
            })
        return resolved

    def update_manual_alias(self, village_id: int, manual_alias: str) -> None:
        with self.connect() as conn:
            search = normalize_search(manual_alias)
            conn.execute(
                "UPDATE villages SET manual_alias = ?, name_alias = ?, name_search = name_odia || ' ' || ? WHERE id = ?",
                (manual_alias, manual_alias, search, village_id),
            )

    def create_run_and_jobs(
        self,
        chunk_size: int,
        workers: int,
        tahasil_id: int | None = None,
        village_ids: list[int] | None = None,
        force: bool = False,
        retry_failed_only: bool = False,
        run_mode: str = "missing_and_failed",
    ) -> tuple[int, int]:
        chunk_size = max(1, chunk_size)
        if retry_failed_only:
            run_mode = "failed_only"
        if force:
            run_mode = "force"
        with self.connect() as conn:
            run_id = conn.execute(
                "INSERT INTO scraping_runs(run_type, is_incremental, parallel_browsers, tahasil_id, notes) VALUES (?, ?, ?, ?, ?)",
                (
                    "retry" if run_mode == "failed_only" else "full" if run_mode == "force" else "incremental",
                    int(not force),
                    workers,
                    tahasil_id,
                    f"chunk_size={chunk_size}; run_mode={run_mode}",
                ),
            ).lastrowid

            params: list[Any] = []
            where = ["t.name NOT LIKE 'Test%'"]
            if tahasil_id:
                where.append("v.tahasil_id = ?")
                params.append(tahasil_id)
            if village_ids:
                placeholders = ",".join("?" for _ in village_ids)
                where.append(f"v.id IN ({placeholders})")
                params.extend(village_ids)
            if run_mode == "failed_only":
                where.append("v.failed_khatiyans > 0")
            elif not force:
                where.append("(v.is_completed = 0 OR v.is_completed IS NULL OR v.failed_khatiyans > 0)")

            rows = conn.execute(f"""
                SELECT v.id FROM villages v
                JOIN tahasils t ON t.id = v.tahasil_id
                WHERE {' AND '.join(where)}
                ORDER BY t.name_alias, v.name_alias, v.id
            """, params).fetchall()
            ids = [row["id"] for row in rows]
            chunks = [ids[i:i + chunk_size] for i in range(0, len(ids), chunk_size)]
            for index, chunk in enumerate(chunks, 1):
                conn.execute(
                    "INSERT INTO scrape_jobs(run_id, chunk_index, village_ids) VALUES (?, ?, ?)",
                    (run_id, index, json.dumps(chunk)),
                )
            return run_id, len(chunks)

    def archive_open_jobs(self, reason: str = "Superseded by new run") -> int:
        with self.connect() as conn:
            cursor = conn.execute("""
                UPDATE scrape_jobs
                SET status = 'cancelled',
                    completed_at = CURRENT_TIMESTAMP,
                    error = ?
                WHERE status IN ('queued', 'retry', 'running')
            """, (reason,))
            conn.execute("""
                UPDATE scraping_runs
                SET status = 'stopped', end_time = CURRENT_TIMESTAMP, notes = COALESCE(notes, '') || '; ' || ?
                WHERE status = 'running'
            """, (reason,))
            return cursor.rowcount

    def create_discovery_run(self, workers: int, village_ids: list[int] | None = None,
                             tahasil_id: int | None = None, run_mode: str = "missing_and_failed") -> tuple[int, int]:
        """One discovery job per village; discovery expands into shared khata batches."""
        with self.connect() as conn:
            run_id = conn.execute(
                "INSERT INTO scraping_runs(run_type, is_incremental, parallel_browsers, tahasil_id, notes) VALUES (?, ?, ?, ?, ?)",
                ("full" if run_mode == "force" else "retry" if run_mode == "failed_only" else "incremental",
                 int(run_mode != "force"), workers, tahasil_id, f"khata batches; run_mode={run_mode}"),
            ).lastrowid
            where = ["t.name NOT LIKE 'Test%'"]
            params = []
            if village_ids is not None:
                if not village_ids:
                    self._finish_run_if_ready(conn, run_id)
                    return run_id, 0
                where.append(f"v.id IN ({','.join('?' for _ in village_ids)})")
                params.extend(village_ids)
            if tahasil_id:
                where.append("v.tahasil_id = ?")
                params.append(tahasil_id)
            if run_mode == "failed_only":
                where.append("v.failed_khatiyans > 0")
            rows = conn.execute(f"SELECT v.id FROM villages v JOIN tahasils t ON t.id=v.tahasil_id WHERE {' AND '.join(where)} ORDER BY v.id", params).fetchall()
            for i, row in enumerate(rows, 1):
                conn.execute("INSERT INTO scrape_jobs(run_id,chunk_index,village_ids,job_kind) VALUES (?,?,?,'discovery')", (run_id, i, json.dumps([row['id']])))
            self._finish_run_if_ready(conn, run_id)
            return run_id, len(rows)

    def register_options(self, village_id: int, options: list[dict]) -> list[dict]:
        """Bind legacy records by unique displayed text, never by a reordered index."""
        values = [o['value'] for o in options]
        if len(values) != len(set(values)) or any(not v for v in values):
            raise ValueError("Khata options must have unique nonempty values")
        with self.connect() as conn:
            existing = [dict(r) for r in conn.execute("SELECT k.*, (SELECT khatiyan_text FROM ror_records r WHERE r.khatiyan_id=k.id ORDER BY id DESC LIMIT 1) saved_text FROM khatiyans k WHERE village_id=?", (village_id,))]
            by_value = {r['option_value']: r for r in existing if r['option_value'] is not None}
            legacy = [r for r in existing if r['option_value'] is None]
            legacy_by_index = {r['khatiyan_number']: r for r in legacy if r['status'] != 'scraped' and not r['saved_text']}
            texts = {}
            for row in legacy:
                if row['saved_text']:
                    texts.setdefault(row['saved_text'].strip(), []).append(row)
            counts = {}
            for option in options:
                counts[option['text']] = counts.get(option['text'], 0) + 1
            used = set()
            next_number = max((r['khatiyan_number'] for r in existing), default=0) + 1
            conn.execute("UPDATE khatiyans SET active=0 WHERE village_id=?", (village_id,))
            for option in options:
                row = by_value.get(option['value'])
                if not row:
                    candidates = texts.get(option['text'], [])
                    if len(candidates) == 1 and counts[option['text']] == 1 and candidates[0]['id'] not in used:
                        row = candidates[0]
                    else:
                        candidate = legacy_by_index.get(option['index'])
                        row = candidate if candidate and candidate['id'] not in used else None
                if row:
                    kid = row['id']
                    used.add(kid)
                    conn.execute("UPDATE khatiyans SET option_value=?,option_text=?,option_index=?,active=1 WHERE id=?", (option['value'], option['text'], option['index'], kid))
                else:
                    conn.execute("INSERT INTO khatiyans(village_id,khatiyan_number,option_value,option_text,option_index,active) VALUES (?,?,?,?,?,1)", (village_id, next_number, option['value'], option['text'], option['index']))
                    next_number += 1
            conn.execute("UPDATE villages SET total_khatiyans=?,is_completed=?,completed_at=CASE WHEN ?=0 THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=?", (len(options), int(not options), len(options), village_id))
            self._update_village_stats(conn, village_id)
            return [dict(r) for r in conn.execute("SELECT * FROM khatiyans WHERE village_id=? AND active=1 ORDER BY option_index", (village_id,))]

    def expand_discovery(self, job_id: int, run_mode: str, batch_size: int = 100) -> int:
        with self.connect() as conn:
            job = conn.execute("SELECT * FROM scrape_jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job['status'] != 'running' or job['job_kind'] != 'discovery':
                return 0
            village_id = json.loads(job['village_ids'])[0]
            status_clause = "" if run_mode == 'force' else "AND status='failed'" if run_mode == 'failed_only' else "AND status IN ('not_scraped','retry')" if run_mode == 'missing_only' else "AND status!='scraped'"
            ids = [r[0] for r in conn.execute(f"SELECT id FROM khatiyans WHERE village_id=? AND active=1 {status_clause} ORDER BY option_index", (village_id,))]
            batch_size = max(1, min(100, batch_size))
            next_chunk = conn.execute("SELECT COALESCE(MAX(chunk_index),0)+1 FROM scrape_jobs WHERE run_id=?", (job['run_id'],)).fetchone()[0]
            for i, offset in enumerate(range(0, len(ids), batch_size)):
                conn.execute("INSERT INTO scrape_jobs(run_id,chunk_index,village_ids,job_kind,khata_ids) VALUES (?,?,?,'khata',?)", (job['run_id'], next_chunk+i, job['village_ids'], json.dumps(ids[offset:offset+batch_size])))
            conn.execute("UPDATE scrape_jobs SET status='done',completed_at=CURRENT_TIMESTAMP WHERE id=?", (job_id,))
            self._finish_run_if_ready(conn, job['run_id'])
            return len(ids)

    def batch_khatas(self, ids: list[int], force: bool = False, run_id: int | None = None) -> list[dict]:
        if not ids:
            return []
        with self.connect() as conn:
            clause = "AND (last_run_id IS NULL OR last_run_id!=?)" if force and run_id is not None else '' if force else "AND status!='scraped'"
            params = [*ids, run_id] if force and run_id is not None else ids
            return [dict(r) for r in conn.execute(f"SELECT * FROM khatiyans WHERE id IN ({','.join('?' for _ in ids)}) AND active=1 {clause} ORDER BY option_index", params)]

    def open_job_count(self, run_id: int) -> int:
        with self.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM scrape_jobs WHERE run_id=? AND status IN ('queued','retry','running')", (run_id,)).fetchone()[0]

    def set_round_active(self, run_id: int, active: bool) -> None:
        with self.connect() as conn:
            conn.execute('UPDATE scraping_runs SET round_active=? WHERE id=?', (int(active), run_id))

    def defer_running_job(self, job_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute("UPDATE scrape_jobs SET status='failed',completed_at=CURRENT_TIMESTAMP,error='Worker interrupted; uncommitted work deferred' WHERE id=? AND status='running'", (job_id,))
            return bool(cursor.rowcount)

    def queue_remaining_round(self, run_id: int, force: bool = False, batch_size: int = 100, workers: int = 5) -> int:
        """Requeue only this run's unresolved targets, after every lane has drained."""
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            run = conn.execute('SELECT status FROM scraping_runs WHERE id=?', (run_id,)).fetchone()
            if not run or run['status'] != 'running':
                return 0
            jobs = list(conn.execute('SELECT * FROM scrape_jobs WHERE run_id=? ORDER BY id', (run_id,)))
            targets, discovery, discovered = {}, set(), set()
            for job in jobs:
                villages = json.loads(job['village_ids'])
                if job['job_kind'] == 'discovery':
                    discovery.update(villages)
                    if job['status'] == 'done':
                        discovered.update(villages)
                elif job['job_kind'] == 'khata':
                    targets.setdefault(villages[0], set()).update(json.loads(job['khata_ids']))
            remaining = {}
            for village_id, ids in targets.items():
                clause = 'AND (last_run_id IS NULL OR last_run_id!=?)' if force else "AND status!='scraped'"
                params = [*ids, run_id] if force else list(ids)
                remaining[village_id] = [row[0] for row in conn.execute(f"SELECT id FROM khatiyans WHERE id IN ({','.join('?' for _ in ids)}) AND active=1 {clause} ORDER BY option_index", params)]
            undiscovered = discovery - discovered
            count = sum(map(len, remaining.values())) + len(undiscovered)
            # Historical failed jobs are superseded; their errors remain inspectable.
            conn.execute("UPDATE scrape_jobs SET status='cancelled',completed_at=CURRENT_TIMESTAMP WHERE run_id=? AND status IN ('failed','retry','running')", (run_id,))
            if not count:
                return 0
            chunk = conn.execute('SELECT COALESCE(MAX(chunk_index),0)+1 FROM scrape_jobs WHERE run_id=?', (run_id,)).fetchone()[0]
            for village_id in sorted(undiscovered):
                conn.execute("INSERT INTO scrape_jobs(run_id,chunk_index,village_ids,job_kind) VALUES (?,?,?,'discovery')", (run_id,chunk,json.dumps([village_id])))
                chunk += 1
            for village_id, ids in remaining.items():
                # Small retry sets still fan out to all available lanes.
                size = min(max(1, min(100, batch_size)), max(1, len(ids)//max(1, workers)))
                for offset in range(0,len(ids),size):
                    conn.execute("INSERT INTO scrape_jobs(run_id,chunk_index,village_ids,job_kind,khata_ids) VALUES (?,?,?,'khata',?)", (run_id,chunk,json.dumps([village_id]),json.dumps(ids[offset:offset+size])))
                    chunk += 1
            conn.execute('UPDATE scraping_runs SET retry_round=retry_round+1,end_time=NULL WHERE id=?', (run_id,))
            return count

    def reconcile_run(self, run_id: int) -> None:
        with self.connect() as conn:
            self._finish_run_if_ready(conn, run_id)

    def get_setting(self, key: str, default=None):
        with self.connect() as conn:
            row = conn.execute('SELECT value FROM app_settings WHERE key=?', (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set_setting(self, key: str, value) -> None:
        with self.connect() as conn:
            conn.execute('INSERT INTO app_settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, json.dumps(value)))

    def clear_worker_state(self, reason: str = "Cleared worker state") -> None:
        with self.connect() as conn:
            conn.execute("""
                UPDATE worker_status
                SET status = 'idle',
                    current_job_id = NULL,
                    current_village_id = NULL,
                    current_khatiyan = NULL,
                    message = ?,
                    success_count = 0,
                    failed_count = 0
            """, (reason,))

    def cleanup_startup_state(self) -> int:
        cancelled = self.archive_open_jobs("Dashboard restarted; old open work hidden from current view")
        self.clear_worker_state("Dashboard restarted; no active run")
        with self.connect() as conn:
            conn.execute("""
                INSERT INTO app_logs(level, message, worker_id) VALUES (?, ?, ?)
            """, ("WARN", f"Dashboard startup cleanup cancelled {cancelled} old open jobs", None))
        return cancelled

    def claim_job(self, worker_id: str, max_attempts: int = 3, run_id: int | None = None) -> dict | None:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            run_clause = "AND run_id = ?" if run_id is not None else ""
            run_params: list[Any] = [run_id] if run_id is not None else []
            conn.execute("""
                UPDATE scrape_jobs
                SET status = 'failed',
                    completed_at = CURRENT_TIMESTAMP,
                    error = COALESCE(error, 'Maximum retry attempts reached')
                WHERE status = 'retry' AND attempts >= ?
            """ + f" {run_clause}", [max_attempts, *run_params])
            row = conn.execute(f"""
                SELECT * FROM scrape_jobs
                WHERE status IN ('queued', 'retry')
                  AND attempts < ?
                  {run_clause}
                ORDER BY id
                LIMIT 1
            """, [max_attempts, *run_params]).fetchone()
            if not row:
                if run_id is not None:
                    self._finish_run_if_ready(conn, run_id)
                conn.execute("COMMIT")
                return None
            conn.execute("""
                UPDATE scrape_jobs
                SET status = 'running', worker_id = ?, attempts = attempts + 1,
                    started_at = CURRENT_TIMESTAMP, error = NULL
                WHERE id = ?
            """, (worker_id, row["id"]))
            conn.execute("COMMIT")
            result = dict(row)
            result["worker_id"] = worker_id
            result["village_ids"] = json.loads(result["village_ids"])
            result["khata_ids"] = json.loads(result.get("khata_ids") or "[]")
            return result
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def finish_job(self, job_id: int, status: str = "done", error: str = "") -> None:
        with self.connect() as conn:
            row = conn.execute("SELECT run_id FROM scrape_jobs WHERE id = ?", (job_id,)).fetchone()
            conn.execute("""
                UPDATE scrape_jobs
                SET status = ?, completed_at = CURRENT_TIMESTAMP, error = ?
                WHERE id = ?
            """, (status, error, job_id))
            if row:
                self._finish_run_if_ready(conn, row["run_id"])

    def job_list(self, limit: int = 100, run_id: int | None = None, include_history: bool = False) -> list[dict]:
        params: list[Any] = []
        where = []
        if run_id:
            where.append("run_id = ?")
            params.append(run_id)
        elif not include_history:
            latest = self.latest_run()
            if latest:
                where.append("run_id = ?")
                params.append(latest["id"])
        params.append(limit)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        with self.connect() as conn:
            rows = [dict(row) for row in conn.execute(f"""
                SELECT id, run_id, chunk_index, village_ids, status, worker_id, attempts, job_kind, khata_ids,
                       started_at, completed_at, error, created_at
                FROM scrape_jobs
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
            """, params)]
            return [self._decorate_job(conn, row) for row in rows]

    def logs(self, limit: int = 200) -> list[dict]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT id, level, message, worker_id, created_at
                FROM app_logs
                ORDER BY id DESC
                LIMIT ?
            """, (limit,))]

    def workers(self) -> list[dict]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM worker_status ORDER BY worker_id")]

    def set_worker(self, worker_id: str, **fields: Any) -> None:
        data = {
            "status": fields.get("status", "idle"),
            "current_job_id": fields.get("current_job_id"),
            "current_village_id": fields.get("current_village_id"),
            "current_khatiyan": fields.get("current_khatiyan"),
            "message": fields.get("message", ""),
            "success_count": fields.get("success_count", 0),
            "failed_count": fields.get("failed_count", 0),
        }
        with self.connect() as conn:
            conn.execute("""
                INSERT INTO worker_status(worker_id, status, current_job_id, current_village_id,
                  current_khatiyan, message, success_count, failed_count, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(worker_id) DO UPDATE SET
                  status = excluded.status,
                  current_job_id = excluded.current_job_id,
                  current_village_id = excluded.current_village_id,
                  current_khatiyan = excluded.current_khatiyan,
                  message = excluded.message,
                  success_count = excluded.success_count,
                  failed_count = excluded.failed_count,
                  last_seen = CURRENT_TIMESTAMP
            """, (worker_id, *data.values()))

    def village_by_id(self, village_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute("""
                SELECT v.*, t.name tahasil_name, t.dropdown_value tahasil_dropdown_value, t.id tahasil_id
                FROM villages v
                JOIN tahasils t ON t.id = v.tahasil_id
                WHERE v.id = ?
            """, (village_id,)).fetchone()
            return dict(row) if row else None

    def khatiyans_to_scrape(
        self,
        village_id: int,
        total_khatiyans: int,
        force: bool = False,
        retry_failed_only: bool = False,
        run_mode: str = "missing_and_failed",
    ) -> list[int]:
        with self.connect() as conn:
            if retry_failed_only:
                run_mode = "failed_only"
            if force:
                run_mode = "force"
            if run_mode == "failed_only":
                return [
                    row["khatiyan_number"]
                    for row in conn.execute("""
                        SELECT khatiyan_number FROM khatiyans
                        WHERE village_id = ? AND status = 'failed' AND active=1
                        ORDER BY khatiyan_number
                    """, (village_id,))
                ]
            if run_mode == "force":
                return list(range(1, total_khatiyans + 1))
            existing = {
                row["khatiyan_number"]: row["status"]
                for row in conn.execute("SELECT khatiyan_number, status FROM khatiyans WHERE village_id = ?", (village_id,))
            }
            if run_mode == "missing_only":
                return [
                    number for number in range(1, total_khatiyans + 1)
                    if existing.get(number, "not_scraped") == "not_scraped"
                ]
            return [
                number for number in range(1, total_khatiyans + 1)
                if existing.get(number) != "scraped"
            ]

    def ensure_khatiyan(self, village_id: int, khatiyan_number: int) -> int:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO khatiyans(village_id, khatiyan_number) VALUES (?, ?)",
                (village_id, khatiyan_number),
            )
            return conn.execute(
                "SELECT id FROM khatiyans WHERE village_id = ? AND khatiyan_number = ?",
                (village_id, khatiyan_number),
            ).fetchone()["id"]

    def save_ror(self, tahasil_id: int, village_id: int, khatiyan_number: int, data: dict) -> int:
        with self.connect() as conn:
            result = self._save_ror(conn, tahasil_id, village_id, khatiyan_number, data)
            self._update_village_stats(conn, village_id)
            return result

    def save_ror_batch(self, conn: sqlite3.Connection, records: list[dict]) -> list[int]:
        results = []
        with conn:
            for record in records:
                results.append(self._save_ror(conn, record['tahasil_id'], record['village_id'], record['khatiyan_number'], record['data']))
                if record.get('run_id') is not None:
                    conn.execute('UPDATE khatiyans SET last_run_id=? WHERE village_id=? AND khatiyan_number=?', (record['run_id'], record['village_id'], record['khatiyan_number']))
            for village_id in {r['village_id'] for r in records}:
                self._update_village_stats(conn, village_id)
        return results

    def _save_ror(self, conn, tahasil_id: int, village_id: int, khatiyan_number: int, data: dict) -> int:
        conn.execute('INSERT OR IGNORE INTO khatiyans(village_id,khatiyan_number) VALUES (?,?)', (village_id, khatiyan_number))
        khatiyan_id = conn.execute('SELECT id FROM khatiyans WHERE village_id=? AND khatiyan_number=?', (village_id, khatiyan_number)).fetchone()[0]
        if data.get('khatiyan_value') is not None:
            identity = conn.execute('SELECT option_value FROM khatiyans WHERE id=?', (khatiyan_id,)).fetchone()[0]
            if identity != data['khatiyan_value']:
                raise ValueError('Record identity changed before persistence')
        plots = data.get('plots') or []
        conn.execute("DELETE FROM plot_records WHERE ror_record_id IN (SELECT id FROM ror_records WHERE khatiyan_id = ?)", (khatiyan_id,))
        conn.execute("DELETE FROM ror_records WHERE khatiyan_id = ?", (khatiyan_id,))
        ror_id = conn.execute("""
            INSERT INTO ror_records(khatiyan_id, village_id, tahasil_id, khatiyan_text, tenant,
              water_tax, rent, cess, other_cess, description, special_case, publication_date,
              tax_date, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            khatiyan_id, village_id, tahasil_id, data.get("khatiyan_text", ""),
            data.get("tenant", ""), data.get("water_tax", ""), data.get("rent", ""),
            data.get("cess", ""), data.get("other_cess", ""), data.get("description", ""),
            data.get("special_case", ""), data.get("publication_date", ""),
            data.get("tax_date", ""), json.dumps(data, ensure_ascii=False),
        )).lastrowid
        for plot in plots:
            normalized = (plot + ["", "", "", "", ""])[:5]
            conn.execute("""
                INSERT INTO plot_records(ror_record_id, plot_number, kisam, kisam_details, area, remarks)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (ror_id, *normalized))
        conn.execute("""
            UPDATE khatiyans
            SET status = 'scraped', total_plots = ?, scraped_date = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (len(plots), khatiyan_id))
        return len(plots)

    def mark_failed(self, tahasil_id: int, village_id: int, khatiyan_number: int, message: str, details: str = "") -> None:
        khatiyan_id = self.ensure_khatiyan(village_id, khatiyan_number)
        with self.connect() as conn:
            conn.execute("""
                UPDATE khatiyans
                SET status = 'failed', retry_count = retry_count + 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (khatiyan_id,))
            conn.execute("""
                INSERT INTO errors(khatiyan_id, village_id, tahasil_id, khatiyan_number, error_type, error_message, error_details)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (khatiyan_id, village_id, tahasil_id, khatiyan_number, "scrape_error", message, details))
            self._update_village_stats(conn, village_id)

    def update_village_total(self, village_id: int, total_khatiyans: int) -> None:
        with self.connect() as conn:
            conn.execute("""
                UPDATE villages SET total_khatiyans = ?, last_updated = CURRENT_TIMESTAMP WHERE id = ?
            """, (total_khatiyans, village_id))

    def mark_village_complete_if_done(self, village_id: int) -> None:
        with self.connect() as conn:
            self._update_village_stats(conn, village_id)
            row = conn.execute("""
                SELECT total_khatiyans, scraped_khatiyans, failed_khatiyans
                FROM villages WHERE id = ?
            """, (village_id,)).fetchone()
            if row and row["total_khatiyans"] and row["scraped_khatiyans"] >= row["total_khatiyans"]:
                if not row["failed_khatiyans"]:
                    conn.execute("""
                        UPDATE villages SET is_completed = 1, completed_at = CURRENT_TIMESTAMP WHERE id = ?
                    """, (village_id,))
                else:
                    conn.execute("""
                        UPDATE villages SET is_completed = 0, completed_at = NULL WHERE id = ?
                    """, (village_id,))

    def _update_village_stats(self, conn: sqlite3.Connection, village_id: int) -> None:
        conn.execute("""
            UPDATE villages
            SET scraped_khatiyans = (
                    SELECT COUNT(*) FROM khatiyans WHERE village_id = ? AND status = 'scraped' AND active=1
                ),
                failed_khatiyans = (
                    SELECT COUNT(*) FROM khatiyans WHERE village_id = ? AND status = 'failed' AND active=1
                ),
                last_updated = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (village_id, village_id, village_id))

    def reset_running_jobs(self, reason: str = "Recovered from interrupted run") -> None:
        with self.connect() as conn:
            conn.execute("UPDATE scrape_jobs SET status = 'retry', error = ? WHERE status = 'running'", (reason,))
            conn.execute("""
                UPDATE worker_status
                SET status = 'idle',
                    current_job_id = NULL,
                    current_village_id = NULL,
                    current_khatiyan = NULL,
                    message = ?
            """, (reason,))

    def recover_interrupted_run(self, reason: str = "Recovered stale dashboard state") -> int:
        with self.connect() as conn:
            running_jobs = conn.execute("SELECT COUNT(*) count FROM scrape_jobs WHERE status = 'running'").fetchone()["count"]
            running_workers = conn.execute("SELECT COUNT(*) count FROM worker_status WHERE status IN ('running', 'starting', 'cooling_down', 'paused')").fetchone()["count"]
            if not running_jobs and not running_workers:
                return 0
            conn.execute("UPDATE scrape_jobs SET status = 'retry', error = ? WHERE status = 'running'", (reason,))
            conn.execute("""
                UPDATE worker_status
                SET status = 'idle',
                    current_job_id = NULL,
                    current_village_id = NULL,
                    current_khatiyan = NULL,
                    message = ?
                WHERE status IN ('running', 'starting', 'cooling_down', 'paused')
            """, (reason,))
            conn.execute(
                "INSERT INTO app_logs(level, message, worker_id) VALUES (?, ?, ?)",
                ("WARN", f"{reason}: reset {running_jobs} running jobs and {running_workers} worker rows", None),
            )
            return int(running_jobs + running_workers)

    def latest_run(self) -> dict | None:
        with self.connect() as conn:
            row = conn.execute("""
                SELECT * FROM scraping_runs
                WHERE status = 'running'
                ORDER BY id DESC
                LIMIT 1
            """).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM scraping_runs WHERE status != 'stopped' ORDER BY id DESC LIMIT 1").fetchone()
            if not row:
                row = conn.execute("SELECT * FROM scraping_runs ORDER BY id DESC LIMIT 1").fetchone()
            return dict(row) if row else None

    def current_run_dashboard(self, run_id: int | None = None) -> dict[str, Any]:
        if run_id is None:
            return {"run": None, "metrics": self._empty_run_metrics(), "villages": [], "jobs": []}
        with self.connect() as conn:
            run = self._run_by_id(conn, run_id)
            if not run:
                return {"run": None, "metrics": self._empty_run_metrics(), "villages": [], "jobs": []}
            jobs = [
                self._decorate_job(conn, dict(row))
                for row in conn.execute("""
                    SELECT id, run_id, chunk_index, village_ids, status, worker_id, attempts, job_kind, khata_ids,
                           started_at, completed_at, error, created_at
                    FROM scrape_jobs
                    WHERE run_id = ?
                    ORDER BY chunk_index, id
                """, (run["id"],))
            ]
            village_to_job = {}
            assigned_ids = []
            for job in jobs:
                for village_id in json.loads(job["village_ids"] or "[]"):
                    village_id = int(village_id)
                    assigned_ids.append(village_id)
                    existing_job = village_to_job.get(village_id)
                    rank = {'running': 0, 'queued': 1, 'retry': 1, 'failed': 2, 'done': 3}
                    if existing_job is None or rank.get(job['status'], 4) < rank.get(existing_job['status'], 4):
                        village_to_job[village_id] = job
            assigned_ids = list(dict.fromkeys(assigned_ids))
            villages = self._run_village_rows(conn, assigned_ids, village_to_job)
            metrics = self._run_metrics(villages)
            return {"run": run, "metrics": metrics, "villages": villages, "jobs": jobs}

    def failed_village_ids(self, village_ids: list[int] | None = None) -> list[int]:
        params: list[Any] = []
        where = ["failed_khatiyans > 0"]
        if village_ids:
            placeholders = ",".join("?" for _ in village_ids)
            where.append(f"id IN ({placeholders})")
            params.extend(village_ids)
        with self.connect() as conn:
            return [
                int(row["id"])
                for row in conn.execute(
                    f"SELECT id FROM villages WHERE {' AND '.join(where)} ORDER BY id",
                    params,
                )
            ]

    def selection_status(self, village_ids: list[int]) -> dict[str, Any]:
        villages = self.villages_by_ids(village_ids)
        rows = []
        totals = self._empty_run_metrics()
        totals["assigned_villages"] = len(villages)
        for village in villages:
            total = int(village.get("total_khatiyans") or 0)
            scraped = int(village.get("scraped_khatiyans") or 0)
            failed = int(village.get("failed_khatiyans") or 0)
            khatiyans = self.khatiyan_statuses(int(village["id"]))
            not_scraped = sum(1 for item in khatiyans if item["status"] == "not_scraped")
            pending = not_scraped if total else 0
            status = "complete" if total and scraped >= total and failed == 0 else "failed" if failed else "pending"
            row = {
                **village,
                "status": status,
                "pending_khatiyans": pending,
                "completion_percent": round((scraped / total * 100), 2) if total else 0,
                "khatiyans": khatiyans,
                "can_download_missing": pending > 0 or total == 0,
                "can_retry_failed": failed > 0,
            }
            rows.append(row)
            if status == "complete":
                totals["completed_villages"] += 1
            elif status == "failed":
                totals["failed_villages"] += 1
            totals["total_khatiyans"] += total
            totals["scraped_khatiyans"] += scraped
            totals["failed_khatiyans"] += failed
            totals["pending_khatiyans"] += pending
        totals["left_villages"] = max(totals["assigned_villages"] - totals["completed_villages"] - totals["failed_villages"], 0)
        return {"metrics": totals, "villages": rows}

    def khatiyan_statuses(self, village_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            bound = conn.execute("SELECT COUNT(*) FROM khatiyans WHERE village_id=? AND option_value IS NOT NULL", (village_id,)).fetchone()[0]
            if bound:
                return [dict(row) for row in conn.execute("""SELECT k.*, (SELECT COUNT(*) FROM plot_records p JOIN ror_records r ON r.id=p.ror_record_id WHERE r.khatiyan_id=k.id) stored_plot_rows FROM khatiyans k WHERE village_id=? AND active=1 ORDER BY option_index""", (village_id,))]
            village = conn.execute("SELECT total_khatiyans FROM villages WHERE id = ?", (village_id,)).fetchone()
            total = int(village["total_khatiyans"] or 0) if village else 0
            existing = {
                int(row["khatiyan_number"]): dict(row)
                for row in conn.execute("""
                    SELECT k.id, k.khatiyan_number, k.status, k.total_plots, k.scraped_date,
                           k.retry_count, k.updated_at,
                           COALESCE((SELECT COUNT(*) FROM plot_records p
                                     JOIN ror_records r ON r.id = p.ror_record_id
                                     WHERE r.khatiyan_id = k.id), 0) stored_plot_rows
                    FROM khatiyans k
                    WHERE k.village_id = ?
                    ORDER BY k.khatiyan_number
                """, (village_id,))
            }
            max_number = max([total, *existing.keys()], default=0)
            rows = []
            for number in range(1, max_number + 1):
                row = existing.get(number)
                if row:
                    rows.append(row)
                else:
                    rows.append({
                        "id": None,
                        "khatiyan_number": number,
                        "status": "not_scraped",
                        "total_plots": 0,
                        "scraped_date": None,
                        "retry_count": 0,
                        "updated_at": None,
                        "stored_plot_rows": 0,
                    })
            return rows

    def final_export_rows(self, village_ids: list[int] | None = None) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ["k.active=1", "k.status='scraped'"]
        if village_ids:
            placeholders = ",".join("?" for _ in village_ids)
            where.append(f"v.id IN ({placeholders})")
            params.extend(village_ids)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"""
                SELECT t.name tahasil, t.name_alias tahasil_alias,
                       v.name village, v.name_alias village_alias,
                       k.khatiyan_number, r.khatiyan_text, r.tenant, r.water_tax,
                       r.rent, r.cess, r.other_cess, r.description, r.special_case,
                       r.publication_date, r.tax_date,
                       p.plot_number, p.kisam, p.kisam_details, p.area, p.remarks
                FROM ror_records r
                JOIN khatiyans k ON k.id = r.khatiyan_id
                JOIN villages v ON v.id = r.village_id
                JOIN tahasils t ON t.id = r.tahasil_id
                LEFT JOIN plot_records p ON p.ror_record_id = r.id
                {where_sql}
                ORDER BY t.name_alias, v.name_alias, k.khatiyan_number, CAST(COALESCE(p.plot_number, '0') AS INTEGER), p.plot_number
            """, params)]

    def failed_or_missing_rows(self, village_ids: list[int] | None = None) -> list[dict[str, Any]]:
        villages = self.villages_by_ids(village_ids or [row["id"] for row in self.villages(limit=100000)])
        rows = []
        for village in villages:
            for khatiyan in self.khatiyan_statuses(int(village["id"])):
                if khatiyan["status"] in {"failed", "not_scraped"}:
                    rows.append({
                        "tahasil": village["tahasil_name"],
                        "village": village["name"],
                        "khatiyan_number": khatiyan["khatiyan_number"],
                        "khatiyan_text": khatiyan.get("option_text") or str(khatiyan["khatiyan_number"]),
                        "status": khatiyan["status"],
                        "retry_count": khatiyan["retry_count"],
                        "updated_at": khatiyan["updated_at"],
                    })
        return rows

    def mark_run_stopped(self, run_id: int | None, status: str = "stopped") -> None:
        if not run_id:
            return
        status = self._normalize_run_status(status)
        with self.connect() as conn:
            conn.execute(
                "UPDATE scraping_runs SET status = ?, end_time = CURRENT_TIMESTAMP WHERE id = ? AND status = 'running'",
                (status, run_id),
            )

    def _latest_run(self, conn: sqlite3.Connection) -> dict | None:
        row = conn.execute("""
            SELECT * FROM scraping_runs
            WHERE status = 'running'
            ORDER BY id DESC
            LIMIT 1
        """).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM scraping_runs WHERE status != 'stopped' ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            row = conn.execute("SELECT * FROM scraping_runs ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def _run_by_id(self, conn: sqlite3.Connection, run_id: int | None) -> dict | None:
        if not run_id:
            return self._latest_run(conn)
        row = conn.execute("SELECT * FROM scraping_runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def _decorate_job(self, conn: sqlite3.Connection, job: dict) -> dict:
        village_ids = [int(village_id) for village_id in json.loads(job["village_ids"] or "[]")]
        job["village_count"] = len(village_ids)
        job["khata_count"] = len(json.loads(job.get("khata_ids") or "[]"))
        job["completed_villages"] = 0
        job["failed_villages"] = 0
        if village_ids:
            placeholders = ",".join("?" for _ in village_ids)
            rows = conn.execute(f"""
                SELECT id, total_khatiyans, scraped_khatiyans, failed_khatiyans
                FROM villages
                WHERE id IN ({placeholders})
            """, village_ids).fetchall()
            for row in rows:
                total = int(row["total_khatiyans"] or 0)
                scraped = int(row["scraped_khatiyans"] or 0)
                failed = int(row["failed_khatiyans"] or 0)
                if failed > 0:
                    job["failed_villages"] += 1
                if total > 0 and scraped >= total and failed == 0:
                    job["completed_villages"] += 1
        return job

    def _run_village_rows(self, conn: sqlite3.Connection, village_ids: list[int], village_to_job: dict[int, dict]) -> list[dict]:
        if not village_ids:
            return []
        placeholders = ",".join("?" for _ in village_ids)
        village_rows = {
            int(row["id"]): dict(row)
            for row in conn.execute(f"""
                SELECT v.id, v.tahasil_id, t.name tahasil_name, t.name_alias tahasil_alias,
                       v.name, v.name_odia, v.name_alias, v.manual_alias,
                       v.total_khatiyans, v.scraped_khatiyans, v.failed_khatiyans,
                       v.is_completed, v.completed_at
                FROM villages v
                JOIN tahasils t ON t.id = v.tahasil_id
                WHERE v.id IN ({placeholders})
            """, village_ids)
        }
        workers = {}
        for row in conn.execute("SELECT * FROM worker_status WHERE current_village_id IS NOT NULL AND status IN ('running','starting','cooling_down','paused')"):
            workers.setdefault(int(row['current_village_id']), []).append(dict(row))
        rows = []
        for village_id in village_ids:
            village = village_rows.get(village_id)
            if not village:
                continue
            total = int(village["total_khatiyans"] or 0)
            scraped = int(village["scraped_khatiyans"] or 0)
            failed = int(village["failed_khatiyans"] or 0)
            pending = max(total - scraped - failed, 0) if total else 0
            job = village_to_job.get(village_id, {})
            village_workers = workers.get(village_id, [])
            worker = next((w for w in village_workers if w['status'] == 'running'), village_workers[0] if village_workers else None)
            status = self._village_run_status(total, scraped, failed, job.get("status"), worker)
            rows.append({
                **village,
                "job_id": job.get("id"),
                "chunk_index": job.get("chunk_index"),
                "job_status": job.get("status"),
                "worker_id": ", ".join(w["worker_id"] for w in village_workers),
                "worker_ids": [w["worker_id"] for w in village_workers],
                "worker_status": worker.get("status") if worker else "",
                "current_khatiyan": ", ".join(str(w["current_khatiyan"]) for w in village_workers if w.get("current_khatiyan") is not None),
                "status": status,
                "pending_khatiyans": pending,
                "completion_percent": round((scraped / total * 100), 2) if total else 0,
                "can_retry_failed": failed > 0 and status != "running",
            })
        order = {"running": 0, "failed": 1, "waiting": 2, "pending": 3, "queued": 4, "complete": 5}
        rows.sort(key=lambda row: (order.get(row["status"], 9), row.get("tahasil_alias") or "", row.get("name_alias") or ""))
        return rows

    def _village_run_status(self, total: int, scraped: int, failed: int, job_status: str | None, worker: dict | None) -> str:
        if worker and worker.get("status") == "running":
            return "running"
        if failed > 0 or job_status == "failed":
            return "failed"
        if worker and worker.get("status") in {"cooling_down", "paused", "starting"}:
            return "waiting"
        if total > 0 and scraped >= total:
            return "complete"
        if job_status in {"queued", "retry"}:
            return "queued"
        return "pending"

    def _run_metrics(self, villages: list[dict]) -> dict[str, int]:
        metrics = self._empty_run_metrics()
        metrics["assigned_villages"] = len(villages)
        for village in villages:
            status = village["status"]
            if status == "running":
                metrics["running_villages"] += 1
            if status == "complete":
                metrics["completed_villages"] += 1
            if status == "failed":
                metrics["failed_villages"] += 1
            metrics["total_khatiyans"] += int(village["total_khatiyans"] or 0)
            metrics["scraped_khatiyans"] += int(village["scraped_khatiyans"] or 0)
            metrics["failed_khatiyans"] += int(village["failed_khatiyans"] or 0)
            metrics["pending_khatiyans"] += int(village["pending_khatiyans"] or 0)
        metrics["left_villages"] = max(
            metrics["assigned_villages"] - metrics["completed_villages"] - metrics["failed_villages"],
            0,
        )
        return metrics

    def _empty_run_metrics(self) -> dict[str, int]:
        return {
            "assigned_villages": 0,
            "running_villages": 0,
            "completed_villages": 0,
            "failed_villages": 0,
            "left_villages": 0,
            "total_khatiyans": 0,
            "scraped_khatiyans": 0,
            "failed_khatiyans": 0,
            "pending_khatiyans": 0,
        }

    def _finish_run_if_ready(self, conn: sqlite3.Connection, run_id: int) -> None:
        run = conn.execute('SELECT * FROM scraping_runs WHERE id=?', (run_id,)).fetchone()
        if run and 'round_active' in run.keys() and run['round_active']:
            return
        open_jobs = conn.execute("""
            SELECT COUNT(*) count FROM scrape_jobs
            WHERE run_id = ? AND status IN ('queued', 'running', 'retry')
        """, (run_id,)).fetchone()["count"]
        if open_jobs:
            return
        failed_jobs = conn.execute(
            "SELECT COUNT(*) count FROM scrape_jobs WHERE run_id = ? AND status = 'failed'",
            (run_id,),
        ).fetchone()["count"]
        status = "error" if failed_jobs else "completed"
        conn.execute(
            "UPDATE scraping_runs SET status = ?, end_time = CURRENT_TIMESTAMP WHERE id = ? AND status = 'running'",
            (status, run_id),
        )

    def now_label(self) -> str:
        return datetime.now().strftime("%d%m%Y_%H%M")

    def _normalize_run_status(self, status: str) -> str:
        aliases = {
            "done": "completed",
            "complete": "completed",
            "failed": "error",
            "cancelled": "stopped",
            "paused": "stopped",
        }
        normalized = aliases.get(status, status)
        return normalized if normalized in {"running", "completed", "stopped", "error"} else "stopped"
