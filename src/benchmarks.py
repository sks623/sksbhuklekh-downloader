"""Reproducible storage replay; live engine checks never claim unmeasured speed."""
import json
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path
from src.db import Database
from src.persistence import CaptureStore
from src.csv_exporter import export_run_csv
from src.excel_exporter import generate_final_excel
import asyncio


def replay_storage(db, count=8531, repeats=3, report_path=None, include_excel=True, select=True):
    with db.connect() as conn:
        samples = [json.loads(row[0]) for row in conn.execute('SELECT raw_json FROM ror_records WHERE raw_json IS NOT NULL ORDER BY id DESC LIMIT 200')]
    if not samples:
        samples = [{'tenant': 'Benchmark', 'plots': [[str(i), 'Land', '', '1.00', ''] for i in range(1, n+1)]} for n in (0,1,3,10,50)]
    measurements = {mode: [] for mode in ('sqlite', 'csv', 'jsonl')}
    breakdown = {mode: [] for mode in measurements}
    for repeat in range(repeats):
        # Rotate candidates to avoid always giving the same one a cold machine.
        modes = list(measurements)
        for mode in modes[repeat % 3:] + modes[:repeat % 3]:
            with tempfile.TemporaryDirectory(prefix='bhulekh-storage-') as temporary:
                root = Path(temporary)
                scratch = Database(root/'progress.db')
                with scratch.connect() as conn:
                    tid = conn.execute("INSERT INTO tahasils(name,name_alias,dropdown_value) VALUES ('Benchmark','Benchmark','1')").lastrowid
                    vid = conn.execute("INSERT INTO villages(tahasil_id,name,name_alias,dropdown_value) VALUES (?,'Benchmark','Benchmark','1')", (tid,)).lastrowid
                options = [{'index': i, 'value': str(i), 'text': str(i)} for i in range(1, count+1)]
                scratch.register_options(vid, options)
                records = []
                for i, option in enumerate(options):
                    data = dict(samples[i % len(samples)])
                    data.update(khatiyan_value=option['value'], khatiyan_text=option['text'])
                    records.append({'tahasil_id': tid, 'village_id': vid, 'khatiyan_number': i+1, 'data': data})
                expected_plots = sum(len(r['data'].get('plots') or []) for r in records)
                started = time.perf_counter()
                store = CaptureStore(scratch, mode, root/f'capture.{mode}')
                for offset in range(0, count, 50):
                    store.save(records[offset:offset+50])
                captured = time.perf_counter()
                store.close()  # Includes spool-to-SQLite import for file candidates.
                imported = time.perf_counter()
                # Re-open the capture and run recovery as a real restart would.
                resumed = CaptureStore(scratch, mode, root/f'capture.{mode}')
                resumed.replay()
                resumed.close()
                export_run_csv(scratch, [vid], output_dir=root/'outputs')
                if include_excel:
                    generate_final_excel(scratch, [vid], output_dir=root/'outputs')
                elapsed = time.perf_counter()-started
                with scratch.connect() as conn:
                    saved = conn.execute("SELECT count(*) FROM khatiyans WHERE status='scraped'").fetchone()[0]
                    plots = conn.execute('SELECT count(*) FROM plot_records').fetchone()[0]
                    pending = conn.execute('SELECT count(*) FROM capture_pending').fetchone()[0]
                if saved != count or plots != expected_plots or pending:
                    raise AssertionError(f'{mode}: replay lost records or plots')
                measurements[mode].append(elapsed)
                breakdown[mode].append({'capture_seconds': captured-started, 'import_seconds': imported-captured, 'recovery_and_export_seconds': elapsed-(imported-started)})
                print(f'Storage {mode} repeat {repeat+1}/{repeats}: {elapsed:.3f}s ({count} records, {plots} plots)', flush=True)
    medians = {mode: statistics.median(values) for mode, values in measurements.items()}
    fastest = min(medians, key=medians.get)
    winner = 'sqlite' if medians['sqlite'] <= medians[fastest]*1.05 else fastest
    result = {'records': count, 'repeats': repeats, 'include_excel': include_excel, 'seconds': measurements, 'median_seconds': medians, 'breakdown': breakdown, 'selected': winner, 'method': 'FULL durable commits; file candidates include progress ledger, normalization, resume, and exports'}
    if select:
        db.set_setting('storage', winner)
    if report_path:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


async def benchmark_live(db, village_id, worker_counts=(1,2,3,5), engines=('baseline','browser','auto'), records=20, timeout=300, report_path=None):
    """Bounded real-portal comparisons in disposable databases; source records untouched."""
    from src.playwright_scraper import BhulekhPlaywrightScraper
    from src.http_scraper import HttpRorSession
    from src.persistence import RecordWriter
    from src.config.selectors import RorSelectors as S
    from src.ror_parser import validate_identity
    location = db.village_by_id(village_id)
    if not location:
        raise ValueError('Unknown village id')
    certificate = db.get_setting(f'http:{village_id}', {})
    results = []
    for engine in engines:
        for workers in worker_counts:
            errors, fetched, used_http = [], set(), set()
            started = time.monotonic()
            with tempfile.TemporaryDirectory(prefix='bhulekh-live-') as temporary:
                scratch = Database(Path(temporary)/'progress.db')
                with scratch.connect() as conn:
                    tid = conn.execute("INSERT INTO tahasils(name,dropdown_value) VALUES (?,?)", (location['tahasil_name'], location['tahasil_dropdown_value'])).lastrowid
                    vid = conn.execute("INSERT INTO villages(name,tahasil_id,dropdown_value) VALUES (?,?,?)", (location['name'], tid, location['dropdown_value'])).lastrowid
                writer = RecordWriter(scratch)
                await writer.start()
                queue = asyncio.Queue()
                async def task(index):
                    futures = []
                    try:
                        async with BhulekhPlaywrightScraper(timeout_ms=30000 if engine=='baseline' else 20000) as scraper:
                            await scraper.ensure_village(location['tahasil_dropdown_value'], location['dropdown_value'])
                            http = None
                            if engine == 'auto' and certificate.get('verified') and certificate.get('matched',0)>=100:
                                await scraper.scrape_option(scraper.options[0])
                                await scraper.back_to_khatiyan_list()
                                candidate = HttpRorSession(scraper, await scraper.page.content(), skip_return=certificate.get('skip_return', False))
                                if candidate.signature == certificate.get('fingerprint'):
                                    http = candidate
                                    used_http.add(index)
                            while not queue.empty():
                                option = queue.get_nowait()
                                try:
                                    if http:
                                        data = await http.scrape_option(option)
                                    elif engine == 'baseline':
                                        # Original round trip and index-based selection, with shared
                                        # parsing so measurements compare equal output semantics.
                                        await scraper.page.locator(f'{S.KHATIYAN} option').nth(option['index']).inner_text()
                                        await scraper.page.locator(S.KHATIYAN).select_option(index=option['index'])
                                        await scraper.page.locator(S.VIEW_ROR).click(force=True)
                                        await scraper.page.locator(S.TENANT).wait_for()
                                        data = await scraper.extract_ror()
                                        validate_identity(data,{**scraper.expected,'khata':option['text']})
                                        data.update(khatiyan_text=option['text'],khatiyan_value=option['value'])
                                        await scraper.page.locator(S.BACK_TO_KHATIYAN).click(force=True)
                                        await scraper.page.locator(S.KHATIYAN).wait_for()
                                    else:
                                        data = await scraper.scrape_option(option)
                                    future = await writer.submit({'tahasil_id':tid,'village_id':vid,'khatiyan_number':option['benchmark_number'],'data':data})
                                    futures.append((option['value'],future))
                                except Exception as exc:
                                    errors.append(str(exc))
                                    if engine != 'baseline':
                                        await scraper.ensure_village(location['tahasil_dropdown_value'],location['dropdown_value'],rebuild=True)
                                    http = None
                                finally:
                                    queue.task_done()
                    except Exception as exc:
                        errors.append(str(exc))
                    finally:
                        for value,future in futures:
                            try:
                                await future
                                fetched.add(value)
                            except Exception as exc:
                                errors.append(str(exc))
                async def run():
                    # Discovery is measured, with independent worker sessions afterward.
                    async with BhulekhPlaywrightScraper() as discover:
                        await discover.ensure_village(location['tahasil_dropdown_value'],location['dropdown_value'])
                        selected = discover.options[:records]
                    bound = scratch.register_options(vid,selected)
                    for option,row in zip(selected,bound):
                        queue.put_nowait({**option,'benchmark_number':row['khatiyan_number']})
                    await asyncio.gather(*(task(i) for i in range(workers)))
                try:
                    await asyncio.wait_for(run(),timeout)
                except Exception as exc:
                    errors.append(f'{type(exc).__name__}: {exc}')
                finally:
                    await writer.close()
                export_run_csv(scratch,[vid],output_dir=Path(temporary)/'outputs')
                generate_final_excel(scratch,[vid],output_dir=Path(temporary)/'outputs')
            elapsed = time.monotonic()-started
            result = {'engine':engine,'workers':workers,'seconds':elapsed,'durable_records':len(fetched),'khatas_per_hour':len(fetched)*3600/elapsed,'errors':errors,'http_workers':len(used_http),'baseline_note':'Original index-based round trip with shared parsing' if engine=='baseline' else ''}
            results.append(result)
            print(json.dumps(result),flush=True)
            # No reason to repeat failed connectivity with more concurrency.
            if not fetched and errors:
                break
        if results[-1]['durable_records']==0 and results[-1]['errors']:
            break
    eligible = [r for r in results if not r['errors'] and r['durable_records']==records and r['engine']!='baseline']
    best = max(eligible,key=lambda r:r['khatas_per_hour']) if eligible and records >= 100 else None
    report = {'village_id':village_id,'records_per_configuration':records,'results':results,'selected':best,'http_verified':bool(certificate.get('verified')), 'selection_note':'At least 100 correct records per configuration required for automatic tuning'}
    if best:
        db.set_setting('worker_limit',best['workers'])
        db.set_setting('engine',best['engine'])
    if report_path:
        path=Path(report_path);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report
