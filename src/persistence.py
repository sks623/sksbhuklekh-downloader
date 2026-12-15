"""Bounded, durable capture writer. No browser task performs disk I/O."""
import asyncio
import csv
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class CaptureStore:
    def __init__(self, db, mode="sqlite", path=None):
        if mode not in {"sqlite", "csv", "jsonl"}:
            raise ValueError("Unsupported storage mode")
        self.db, self.mode = db, mode
        self.path = Path(path) if path else db.path.parent / f"capture.{mode}"
        self.conn = sqlite3.connect(db.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.handle = None
        if mode != 'sqlite':
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.handle = self.path.open('a', encoding='utf-8', newline='')

    def save(self, records):
        # Spools retain complete records; SQLite is the idempotent progress ledger.
        if self.handle:
            for record in records:
                if self.mode == 'jsonl':
                    self.handle.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')
                else:
                    for index, plot in enumerate(record['data'].get('plots') or [None]):
                        payload = {k: v for k, v in record['data'].items() if k != 'plots'}
                        payload['_first_plot'] = index == 0
                        payload['_plot_count'] = len(record['data'].get('plots') or [])
                        payload['_run_id'] = record.get('run_id')
                        csv.writer(self.handle).writerow([record['tahasil_id'], record['village_id'], record['khatiyan_number'], json.dumps(payload, ensure_ascii=False), json.dumps(plot, ensure_ascii=False)])
            self.handle.flush()
            os.fsync(self.handle.fileno())
        if self.mode == 'sqlite':
            return self.db.save_ror_batch(self.conn, records)
        results = []
        with self.conn:
            for r in records:
                row = self.conn.execute('SELECT id,option_value FROM khatiyans WHERE village_id=? AND khatiyan_number=?', (r['village_id'], r['khatiyan_number'])).fetchone()
                if not row or row['option_value'] != r['data'].get('khatiyan_value'):
                    raise ValueError('Capture identity changed before acknowledgement')
                count = len(r['data'].get('plots') or [])
                self.conn.execute("UPDATE khatiyans SET status='scraped',total_plots=?,scraped_date=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?", (count, row['id']))
                if r.get('run_id') is not None:
                    self.conn.execute('UPDATE khatiyans SET last_run_id=? WHERE id=?', (r['run_id'], row['id']))
                self.conn.execute('INSERT OR IGNORE INTO capture_pending VALUES (?,?)', (r['village_id'], r['khatiyan_number']))
                results.append(count)
            for village_id in {r['village_id'] for r in records}:
                self.db._update_village_stats(self.conn, village_id)
        return results

    def replay(self):
        """Recover a durably appended spool whose ledger transaction was interrupted."""
        if self.mode == 'sqlite' or not self.path.exists():
            return 0
        records = {}
        with self.path.open(encoding='utf-8', newline='') as source:
            if self.mode == 'jsonl':
                for line in source:
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # A torn final append was never acknowledged.
                    records[(r['village_id'], r['khatiyan_number'])] = r
            else:
                assembling = {}
                for row in csv.reader(source):
                    try:
                        tid, vid, number = map(int, row[:3])
                        data, plot = json.loads(row[3]), json.loads(row[4])
                    except (ValueError, IndexError, json.JSONDecodeError):
                        continue
                    key = (vid, number)
                    first = data.pop('_first_plot', False)
                    expected_count = data.pop('_plot_count', None)
                    run_id = data.pop('_run_id', None)
                    if first:
                        data['plots'] = []
                        assembling[key] = {'tahasil_id': tid, 'village_id': vid, 'khatiyan_number': number, 'data': data, 'run_id':run_id}
                    if key not in assembling:
                        continue
                    if plot is not None:
                        assembling[key]['data']['plots'].append(plot)
                    if len(assembling[key]['data']['plots']) == expected_count:
                        records[key] = assembling[key]
                        assembling.pop(key)
        missing = []
        for r in records.values():
            row = self.conn.execute('SELECT status,option_value FROM khatiyans WHERE village_id=? AND khatiyan_number=?', (r['village_id'], r['khatiyan_number'])).fetchone()
            pending = self.conn.execute('SELECT 1 FROM capture_pending WHERE village_id=? AND khatiyan_number=?', (r['village_id'], r['khatiyan_number'])).fetchone()
            if row and (row['status'] != 'scraped' or pending) and row['option_value'] == r['data'].get('khatiyan_value'):
                missing.append(r)
        for offset in range(0, len(missing), 50):
            batch = missing[offset:offset+50]
            self.db.save_ror_batch(self.conn, batch)
            with self.conn:
                self.conn.executemany('DELETE FROM capture_pending WHERE village_id=? AND khatiyan_number=?', [(r['village_id'], r['khatiyan_number']) for r in batch])
        return len(missing)

    def close(self):
        try:
            if self.handle:
                self.handle.close()
                self.replay()
        finally:
            self.conn.close()


class RecordWriter:
    def __init__(self, db, mode='sqlite', batch_size=50, flush_seconds=2, queue_size=250, spool_path=None):
        self.db, self.mode, self.spool_path = db, mode, spool_path
        self.batch_size, self.flush_seconds = batch_size, flush_seconds
        self.queue = asyncio.Queue(maxsize=queue_size)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bhulekh-writer')
        self.store = None
        self.task = None
        self.error = None
        self.saved = 0
        self.save_seconds = 0.0

    async def _thread(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.executor, fn, *args)

    async def start(self):
        self.store = await self._thread(lambda: CaptureStore(self.db, self.mode, self.spool_path))
        # A changed benchmark winner must still recover the previous capture format.
        for mode in ('csv', 'jsonl'):
            path = self.db.path.parent / f'capture.{mode}'
            if mode != self.mode and path.exists():
                def recover_previous(mode=mode, path=path):
                    previous = CaptureStore(self.db, mode, path)
                    try:
                        previous.replay()
                    finally:
                        previous.close()
                await self._thread(recover_previous)
        await self._thread(self.store.replay)
        self.task = asyncio.create_task(self._run())

    async def submit(self, record):
        if self.error:
            raise self.error
        future = asyncio.get_running_loop().create_future()
        # Retrieval here suppresses unhandled-future warnings on run cancellation;
        # awaiting the future still propagates persistence failures to its owner.
        future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
        await self.queue.put((record, future))
        if self.error and not future.done():
            future.set_exception(self.error)
        return future

    async def _run(self):
        stopping = False
        while not stopping:
            item = await self.queue.get()
            if item is None:
                self.queue.task_done()
                break
            batch = [item]
            deadline = asyncio.get_running_loop().time() + self.flush_seconds
            while len(batch) < self.batch_size:
                try:
                    next_item = await asyncio.wait_for(self.queue.get(), max(0.001, deadline-asyncio.get_running_loop().time()))
                except asyncio.TimeoutError:
                    break
                if next_item is None:
                    self.queue.task_done()
                    stopping = True
                    break
                batch.append(next_item)
            started = time.monotonic()
            try:
                if self.error:
                    raise self.error
                results = await self._thread(self.store.save, [r for r, _ in batch])
                self.saved += len(batch)
                for (_, f), count in zip(batch, results):
                    if not f.done():
                        f.set_result(count)
            except Exception as exc:
                self.error = exc
                for _, f in batch:
                    if not f.done():
                        f.set_exception(exc)
            finally:
                self.save_seconds += time.monotonic() - started
                for _ in batch:
                    self.queue.task_done()

    async def close(self):
        try:
            if self.task:
                await self.queue.put(None)
                await self.task
            if self.store:
                await self._thread(self.store.close)
        finally:
            self.executor.shutdown(wait=False)
        if self.error:
            raise self.error
