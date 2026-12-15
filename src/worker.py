import asyncio
from dataclasses import dataclass, replace
import json
import time
from playwright.async_api import Error as PlaywrightError

from src.config.settings import DEFAULT_CHUNK_SIZE, DEFAULT_HEADLESS, DEFAULT_OUTPUT_MODE
from src.csv_exporter import export_run_csv
from src.persistence import RecordWriter
from src.http_scraper import HttpRorSession, safe_error
from src.db import Database
from src.playwright_scraper import BhulekhPlaywrightScraper, PortalError

# Historical SQLite controller retained for regression tools. Production uses
# PortableController (seven workers, maximum fifteen).
DEFAULT_WORKERS = MAX_WORKERS = 5


@dataclass
class RunConfig:
    workers: int = DEFAULT_WORKERS
    chunk_size: int = DEFAULT_CHUNK_SIZE
    headless: bool = DEFAULT_HEADLESS
    output_mode: str = DEFAULT_OUTPUT_MODE
    tahasil_id: int | None = None
    village_ids: list[int] | None = None
    force: bool = False
    cooldown_after_success: int = 0
    failure_cooldown_threshold: int = 5
    cooldown_seconds: int = 180
    max_job_attempts: int = 3
    retry_failed_only: bool = False
    run_mode: str = "missing_and_failed"
    khata_batch_size: int = 100
    engine: str = "browser"
    storage: str = "auto"


class WorkerController:
    def __init__(self, db: Database | None = None):
        self.db = db or Database()
        self.tasks: list[asyncio.Task] = []
        self.stop_event = asyncio.Event()
        self.pause_event = asyncio.Event()
        self.current_run_id: int | None = None
        self.config = RunConfig()
        self._start_lock = asyncio.Lock()
        self._scrapers = {}
        self._worker_counts = {}

    @property
    def running(self) -> bool:
        return any(not task.done() for task in self.tasks)

    async def start(self, config: RunConfig) -> dict:
        async with self._start_lock:
            return await self._start(config)

    async def _start(self, config: RunConfig) -> dict:
        if self.running:
            return {"started": False, "message": "A run is already active", "run_id": self.current_run_id}
        config.workers = max(1, min(MAX_WORKERS, int(config.workers)))
        config.khata_batch_size = max(1, min(100, int(config.khata_batch_size)))
        if config.engine not in {'auto', 'browser'} or config.storage not in {'auto','sqlite','csv','jsonl'}:
            raise ValueError('Invalid engine or storage mode')
        if config.engine == 'auto':
            config = replace(config, engine=await asyncio.to_thread(self.db.get_setting, 'engine', 'browser'))
        self.config = config
        self.stop_event.clear()
        self.pause_event.clear()
        await asyncio.to_thread(self.db.archive_open_jobs, 'Superseded by new run')
        mode = 'force' if config.force else 'failed_only' if config.retry_failed_only else config.run_mode
        run_id, job_count = await asyncio.to_thread(self.db.create_discovery_run, config.workers, config.village_ids, config.tahasil_id, mode)
        self.current_run_id = run_id
        self._scrapers = {}
        self._worker_counts = {}
        if config.engine == 'browser' and job_count:
            await asyncio.to_thread(self.db.set_round_active, run_id, True)
        self._active_limit = config.workers
        await asyncio.to_thread(self.db.log, f'Run {run_id}: {job_count} discovery jobs; {config.khata_batch_size}-khata batches')
        if not job_count:
            return {'started': False, 'run_id': run_id, 'jobs': 0, 'message': 'No villages matched this run.'}
        self.tasks = [asyncio.create_task(self._supervise(config, mode))]
        return {'started': True, 'run_id': run_id, 'jobs': job_count}

    async def run_cli(self, config: RunConfig) -> None:
        await self.start(config)
        await asyncio.gather(*self.tasks)

    def pause(self) -> dict:
        if not self.running:
            self.db.log("Pause requested but no worker is active", "WARN")
            return {"ok": False, "message": "No active worker is running."}
        self.stop_event.set()
        self.db.mark_run_stopped(self.current_run_id, "paused")
        self.db.log("Pause requested; workers will close browsers after the current khata", "WARN")
        return {"ok": True, "message": "Pause requested. Browser sessions will close after the current khata."}

    async def resume(self) -> dict:
        if self.running:
            return {"started": False, "message": "Workers are still closing. Try resume again in a few seconds.", "run_id": self.current_run_id}
        config = self.config
        if not config.village_ids and not config.tahasil_id:
            dashboard = await asyncio.to_thread(self.db.current_run_dashboard, self.current_run_id)
            ids = [row['id'] for row in dashboard.get('villages', [])]
            if not ids:
                return {"started": False, "message": "No previous selected villages are available to resume.", "run_id": None}
            config = replace(config, village_ids=ids)
        resume_mode = config.run_mode if config.run_mode in {"missing_only", "failed_only", "missing_and_failed"} else "missing_and_failed"
        resume_config = replace(config, force=False, run_mode=resume_mode, retry_failed_only=resume_mode == 'failed_only')
        self.db.log("Resume requested; opening fresh browser sessions and scraping only remaining khatas", "WARN")
        return await self.start(resume_config)

    def stop(self) -> dict:
        self.stop_event.set()
        self.db.log("Stop requested by user", "WARN")
        self.db.mark_run_stopped(self.current_run_id, "stopped")
        if not self.running:
            self.db.reset_running_jobs("Stopped with no active worker tasks")
            self.db.clear_worker_state("Stopped; no active worker tasks")
        return {"ok": True, "message": "Stop requested. Browser sessions will close after the current khata."}

    def recover_frozen(self) -> dict:
        self.stop_event.set()
        self.db.mark_run_stopped(self.current_run_id, "stopped")
        recovered = self.db.recover_interrupted_run("Recovered manually from frozen run")
        self.db.clear_worker_state("Recovered frozen state; no active run")
        self.db.log("Recover frozen requested; stale workers cleared and browsers asked to close", "WARN")
        return {"ok": True, "recovered": recovered}

    async def _supervise(self, config, mode):
        started = time.monotonic()
        selected_storage = await asyncio.to_thread(self.db.get_setting, 'storage', 'sqlite') if config.storage == 'auto' else config.storage
        writer = RecordWriter(self.db, mode=selected_storage)
        children = []
        try:
            await writer.start()
            round_number = 1
            while not self.stop_event.is_set():
                before = writer.saved
                await asyncio.to_thread(self.db.log, f'Round {round_number}: {config.workers} concurrent {config.engine} workers; one attempt per khata')
                loop = self._worker_loop if config.engine == 'browser' else self._legacy_worker_loop
                children = [asyncio.create_task(loop(f'worker-{i+1}', i+1, config, mode, writer)) for i in range(config.workers)]
                outcomes = await asyncio.gather(*children, return_exceptions=True)
                for outcome in outcomes:
                    if isinstance(outcome, BaseException):
                        await asyncio.to_thread(self.db.log, f'Worker terminated; uncommitted work deferred: {outcome}', 'ERROR')
                await writer.queue.join()
                if writer.error:
                    raise writer.error
                if self.stop_event.is_set() or config.engine != 'browser':
                    break
                remaining = await asyncio.to_thread(self.db.queue_remaining_round, self.current_run_id, mode == 'force', config.khata_batch_size, config.workers)
                if not remaining:
                    break
                round_number += 1
                await asyncio.to_thread(self.db.log, f'Round {round_number}: redistributed {remaining} remaining khatas/discovery jobs after all workers finished')
                if writer.saved == before:
                    await self._cooldown('coordinator', config, 'The entire round made no progress; remaining work is queued')
            await writer.close()
            if config.engine == 'browser':
                await asyncio.to_thread(self.db.set_round_active, self.current_run_id, False)
            await asyncio.to_thread(self.db.reconcile_run, self.current_run_id)
            village_ids = [v['id'] for v in (await asyncio.to_thread(self.db.current_run_dashboard, self.current_run_id))['villages']]
            if village_ids:
                await self._export(village_ids, config.output_mode)
        except asyncio.CancelledError:
            self.stop_event.set()
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)
            await writer.close()
            raise
        except Exception as exc:
            self.stop_event.set()
            await asyncio.to_thread(self.db.log, f'Run failed: {exc}', 'ERROR')
            await asyncio.to_thread(self.db.mark_run_stopped, self.current_run_id, 'error')
            if writer.task and not writer.task.done():
                try:
                    await writer.close()
                except Exception as close_error:
                    await asyncio.to_thread(self.db.log, f'Writer shutdown error preserved: {close_error}', 'ERROR')
        finally:
            for scraper in self._scrapers.values():
                if scraper:
                    await scraper.close()
            self._scrapers.clear()
            for worker_id, (successes, failures) in self._worker_counts.items():
                await asyncio.to_thread(self.db.set_worker, worker_id, status='stopped', current_job_id=None, current_village_id=None, current_khatiyan=None, success_count=successes, failed_count=failures, message='Run finished')
            if config.engine == 'browser':
                await asyncio.to_thread(self.db.set_round_active, self.current_run_id, False)
            elapsed = time.monotonic()-started
            await asyncio.to_thread(self.db.log, f'Run timing: {writer.saved} durable records in {elapsed:.1f}s; storage {writer.save_seconds:.3f}s; {(writer.saved*3600/elapsed if elapsed else 0):.1f} khatas/hour')

    async def _export(self, village_ids, output_mode):
        from src.excel_exporter import generate_final_excel
        for label, fn, args in (
            ('CSV', export_run_csv, (self.db, village_ids, output_mode)),
            ('Excel', generate_final_excel, (self.db, village_ids)),
        ):
            try:
                result = await asyncio.to_thread(fn, *args)
                await asyncio.to_thread(self.db.log, f'{label} export completed: {result}')
            except Exception as exc:
                await asyncio.to_thread(self.db.log, f'{label} export failed; fetched records remain saved: {exc}', 'ERROR')

    async def _worker_loop(self, worker_id, worker_index, config, mode, writer):
        """One attempt per record; only the coordinator schedules another round."""
        success_count, failed_count = self._worker_counts.get(worker_id, (0, 0))
        scraper = self._scrapers.get(worker_id)
        job = None
        async def status(**fields):
            await asyncio.to_thread(self.db.set_worker, worker_id, success_count=success_count, failed_count=failed_count, **fields)
        async def discard_session():
            nonlocal scraper
            if scraper:
                await scraper.close()
            scraper = None
            self._scrapers[worker_id] = None
        try:
            await status(status='starting', message='Claiming shared work for this round')
            while not self.stop_event.is_set():
                job = await asyncio.to_thread(self.db.claim_job, worker_id, 1, self.current_run_id)
                if not job:
                    if await asyncio.to_thread(self.db.open_job_count, self.current_run_id):
                        await status(status='waiting', message='Waiting for other workers to finish this round')
                        await asyncio.sleep(0.2)
                        continue
                    break
                village_id = job['village_ids'][0]
                village = await asyncio.to_thread(self.db.village_by_id, village_id)
                pending = []
                missed = False
                try:
                    await status(status='running', current_job_id=job['id'], current_village_id=village_id, message=f'{village["name"]}: {job["job_kind"]}')
                    if scraper is None:
                        scraper = BhulekhPlaywrightScraper(headless=config.headless)
                        self._scrapers[worker_id] = scraper
                        await scraper.start()
                    await scraper.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'])
                    if job['job_kind'] == 'discovery':
                        await asyncio.to_thread(self.db.register_options, village_id, scraper.options)
                        count = await asyncio.to_thread(self.db.expand_discovery, job['id'], mode, config.khata_batch_size)
                        await asyncio.to_thread(self.db.mark_village_complete_if_done, village_id)
                        await asyncio.to_thread(self.db.log, f'{village["name"]}: discovered {len(scraper.options)} khatas; queued {count} records', 'INFO', worker_id)
                        continue
                    khatas = await asyncio.to_thread(self.db.batch_khatas, job['khata_ids'], mode == 'force', self.current_run_id)
                    for khata in khatas:
                        if self.stop_event.is_set():
                            break
                        option = {'value': khata['option_value'], 'text': khata['option_text'], 'index': khata['option_index']}
                        await status(status='running', current_khatiyan=option['text'], message=f'{village["name"]}: fetching {option["text"]}')
                        try:
                            if scraper is None:
                                scraper = BhulekhPlaywrightScraper(headless=config.headless)
                                self._scrapers[worker_id] = scraper
                                await scraper.start()
                                await scraper.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'])
                            data = await scraper.scrape_option(option)
                        except (PlaywrightError, PortalError, ValueError) as exc:
                            missed = True
                            failed_count += 1
                            message = safe_error(exc)
                            await asyncio.to_thread(self.db.mark_failed, village['tahasil_id'], village_id, khata['khatiyan_number'], message)
                            await asyncio.to_thread(self.db.log, f'Khata {option["text"]} deferred to the next round: {message}', 'WARN', worker_id)
                            if scraper:
                                await scraper.screenshot_error(f'{worker_id}_khata_{khata["id"]}')
                            await discard_session()
                            continue
                        # Storage failures stop the run; they never become portal retries.
                        pending.append(await writer.submit({'tahasil_id':village['tahasil_id'], 'village_id':village_id, 'khatiyan_number':khata['khatiyan_number'], 'run_id':self.current_run_id, 'data':data}))
                    results = await asyncio.gather(*pending)
                    success_count += len(results)
                    pending = []
                    await asyncio.to_thread(self.db.mark_village_complete_if_done, village_id)
                    await asyncio.to_thread(self.db.finish_job, job['id'], 'retry' if self.stop_event.is_set() else 'failed' if missed else 'done', 'Missed work deferred until the round finishes' if missed else '')
                    await asyncio.to_thread(self.db.log, f'Batch {job["id"]}: {len(results)} durably saved; browser timing {json.dumps(scraper.timings) if scraper else "{}"}', 'INFO', worker_id)
                except Exception as exc:
                    outcomes = await asyncio.gather(*pending, return_exceptions=True)
                    success_count += sum(not isinstance(r, BaseException) for r in outcomes)
                    await asyncio.to_thread(self.db.finish_job, job['id'], 'failed', safe_error(exc))
                    await asyncio.to_thread(self.db.log, f'Batch {job["id"]} deferred to the next round: {safe_error(exc)}', 'ERROR', worker_id)
                    await discard_session()
                    if writer.error or any(isinstance(r, BaseException) for r in outcomes):
                        self.stop_event.set()
                        raise
        finally:
            if job and await asyncio.to_thread(self.db.defer_running_job, job['id']):
                await discard_session()
            self._worker_counts[worker_id] = (success_count, failed_count)
            self._scrapers[worker_id] = scraper
            await status(status='stopped' if self.stop_event.is_set() else 'waiting', current_job_id=None, current_khatiyan=None, message='Stopped' if self.stop_event.is_set() else 'Round finished; waiting for coordinator')

    async def _legacy_worker_loop(self, worker_id, worker_index, config, mode, writer):
        success_count = failed_count = failures = successes_since_rest = 0
        scraper = None
        http = None
        http_village = None
        async def log(message, level='INFO'):
            await asyncio.to_thread(self.db.log, message, level, worker_id)
        async def status(**fields):
            await asyncio.to_thread(self.db.set_worker, worker_id, success_count=success_count, failed_count=failed_count, **fields)
        async def restore(village):
            nonlocal scraper, http, http_village
            http = None
            http_village = None
            try:
                await scraper.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'], rebuild=True)
            except Exception:
                if scraper:
                    await scraper.close()
                scraper = BhulekhPlaywrightScraper(headless=config.headless)
                await scraper.start()
                await scraper.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'], rebuild=True)
        try:
            await status(status='starting', message='Waiting for shared work')
            while not self.stop_event.is_set():
                if worker_index > self._active_limit:
                    await status(status='cooling_down', message='Concurrency reduced after portal failures')
                    if not await asyncio.to_thread(self.db.open_job_count, self.current_run_id):
                        break
                    await asyncio.sleep(0.5)
                    continue
                job = await asyncio.to_thread(self.db.claim_job, worker_id, config.max_job_attempts, self.current_run_id)
                if not job:
                    if await asyncio.to_thread(self.db.open_job_count, self.current_run_id):
                        await asyncio.sleep(0.2)
                        continue
                    break
                village_id = job['village_ids'][0]
                village = await asyncio.to_thread(self.db.village_by_id, village_id)
                pending = []
                job_error = False
                try:
                    await status(status='running', current_job_id=job['id'], current_village_id=village_id, message=f'{village["name"]}: {job["job_kind"]}')
                    if scraper is None:
                        scraper = BhulekhPlaywrightScraper(headless=config.headless)
                        await scraper.start()
                    if http_village != village_id:
                        http = None
                        http_village = None
                        await scraper.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'])
                    if job['job_kind'] == 'discovery':
                        await asyncio.to_thread(self.db.register_options, village_id, scraper.options)
                        count = await asyncio.to_thread(self.db.expand_discovery, job['id'], mode, config.khata_batch_size)
                        await asyncio.to_thread(self.db.mark_village_complete_if_done, village_id)
                        await log(f'{village["name"]}: discovered {len(scraper.options)} khatas; queued {count} pending records')
                        continue
                    khatas = await asyncio.to_thread(self.db.batch_khatas, job['khata_ids'], mode == 'force', self.current_run_id)
                    certificate = await asyncio.to_thread(self.db.get_setting, f'http:{village_id}', {})
                    if http is not None and not certificate.get('verified'):
                        await restore(village)
                    for khata in khatas:
                        if self.stop_event.is_set():
                            break
                        option = {'value': khata['option_value'], 'text': khata['option_text'], 'index': khata['option_index']}
                        await status(status='running', current_job_id=job['id'], current_village_id=village_id, current_khatiyan=option['text'], message=f'{village["name"]}: fetching {option["text"]}')
                        data = None
                        for attempt in range(2):
                            if self.stop_event.is_set():
                                break
                            try:
                                if http:
                                    data = await http.scrape_option(option)
                                else:
                                    data = await scraper.scrape_option(option)
                                break
                            except (PlaywrightError, PortalError, ValueError) as exc:
                                message = safe_error(exc)
                                if http is not None:
                                    certificate = {**certificate, 'verified': False, 'error': message}
                                    await asyncio.to_thread(self.db.set_setting, f'http:{village_id}', certificate)
                                await log(f'Khata {option["text"]}: {message}; restoring session', 'WARN')
                                if attempt == 0:
                                    with scraper.timed('retry'):
                                        await restore(village)
                                        await asyncio.sleep(0.5)
                                else:
                                    await scraper.screenshot_error(f'{worker_id}_khata_{khata["id"]}')
                                    await asyncio.to_thread(self.db.mark_failed, village['tahasil_id'], village_id, khata['khatiyan_number'], message)
                        if data is None:
                            if self.stop_event.is_set():
                                break
                            failed_count += 1
                            failures += 1
                            job_error = True
                            if failures >= config.failure_cooldown_threshold:
                                self._active_limit = max(1, self._active_limit-1)
                                await self._cooldown(worker_id, config, f'{failures} consecutive portal failures')
                                failures = 0
                            continue
                        # Disk failures propagate to the batch, never mark a fetch as failed.
                        future = await writer.submit({'tahasil_id': village['tahasil_id'], 'village_id': village_id, 'khatiyan_number': khata['khatiyan_number'], 'run_id': self.current_run_id, 'data': data})
                        pending.append(future)
                        failures = 0
                        successes_since_rest += 1
                        if http is None and config.engine != 'browser' and certificate.get('verified') and certificate.get('matched', 0) >= 100:
                            try:
                                await scraper.back_to_khatiyan_list()
                                candidate = HttpRorSession(scraper, await scraper.page.content(), skip_return=certificate.get('skip_return', False))
                                if candidate.signature == certificate.get('fingerprint'):
                                    http, http_village = candidate, village_id
                                    await log('Using HTTP engine verified against 100 browser records')
                            except Exception as exc:
                                await log(f'HTTP unavailable; using browser: {safe_error(exc)}', 'WARN')
                        if config.cooldown_after_success and successes_since_rest >= config.cooldown_after_success:
                            await self._cooldown(worker_id, config, 'Configured success cooldown')
                            successes_since_rest = 0
                    results = await asyncio.gather(*pending)
                    success_count += len(results)
                    await asyncio.to_thread(self.db.mark_village_complete_if_done, village_id)
                    interrupted = self.stop_event.is_set()
                    await asyncio.to_thread(self.db.finish_job, job['id'], 'retry' if interrupted else 'failed' if job_error else 'done', 'Interrupted' if interrupted else 'Some records failed' if job_error else '')
                    await log(f'Batch {job["id"]}: {len(results)} durably saved; browser timing {json.dumps(scraper.timings)}; HTTP timing {json.dumps(http.timings) if http else "{}"}; writer {writer.save_seconds:.3f}s')
                except Exception as exc:
                    if scraper:
                        await scraper.screenshot_error(f'{worker_id}_job_{job["id"]}')
                    outcomes = await asyncio.gather(*pending, return_exceptions=True)
                    success_count += sum(not isinstance(r, BaseException) for r in outcomes)
                    await asyncio.to_thread(self.db.finish_job, job['id'], 'retry', safe_error(exc))
                    await log(f'Batch {job["id"]} returned to retry: {safe_error(exc)}', 'ERROR')
                    if writer.error:
                        self.stop_event.set()
                        raise
                    failures += 1
                    if scraper:
                        await scraper.close()
                    scraper = None
                    http = http_village = None
                    if failures >= config.failure_cooldown_threshold:
                        self._active_limit = max(1, self._active_limit-1)
                        await self._cooldown(worker_id, config, 'Repeated setup failures')
                        failures = 0
        finally:
            if scraper:
                await scraper.close()
            await status(status='stopped', message='Worker stopped')

    async def _cooldown(self, worker_id, config, reason):
        seconds = max(0, int(config.cooldown_seconds))
        await asyncio.to_thread(self.db.log, f'Backoff {seconds}s: {reason}', 'WARN', worker_id)
        deadline = asyncio.get_running_loop().time() + seconds
        while not self.stop_event.is_set() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(min(1, deadline-asyncio.get_running_loop().time()))
