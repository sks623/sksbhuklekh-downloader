"""HTTP comparison without changing the production worker scheduler.

Adjacent live pairs reduce time-of-day bias; captured-HTML replay removes the
external network for the rendering/parsing/persistence component only.
"""
import asyncio
import hashlib
import json
import statistics
import tempfile
import time
from contextlib import AsyncExitStack
from pathlib import Path

from src.db import Database
from src.http_scraper import HttpRorSession, safe_error
from src.persistence import RecordWriter
from src.playwright_scraper import BhulekhPlaywrightScraper, PortalError
from src.ror_parser import parse_ror, soup_html, validate_identity


def pair_order(round_number, block_number):
    return ('browser', 'http') if (round_number + block_number) % 2 == 0 else ('http', 'browser')


def evenly_spaced(options, count):
    if not 1 <= count <= len(options):
        raise ValueError(f'Requested {count} records; village contains {len(options)}')
    indices = [0] if count == 1 else [i*(len(options)-1)//(count-1) for i in range(count)]
    return [options[i] for i in indices]


def replay_html(html):
    """Keep actual result layout/data, remove scripts and volatile form controls."""
    soup = soup_html(html)
    for element in soup.find_all(['script', 'input', 'button', 'base', 'iframe']):
        element.decompose()
    for element in soup.find_all(True):
        for name in list(element.attrs):
            if name.lower().startswith('on'):
                del element.attrs[name]
    return str(soup)


def summarize_pairs(pairs):
    valid = [p for p in pairs if p['matches'] == p['records'] and p['records'] > 0]
    if len(valid) != len(pairs) or not valid:
        return {'valid': False, 'winner': None}
    totals = {engine: sum(p[engine]['seconds'] for p in valid) for engine in ('browser','http')}
    ratios = [p['browser']['seconds']/p['http']['seconds'] for p in valid]
    return {'valid': True, 'winner': min(totals, key=totals.get),
            'durable_seconds': totals, 'median_paired_browser_over_http': statistics.median(ratios),
            'min_paired_browser_over_http': min(ratios), 'max_paired_browser_over_http': max(ratios),
            'median_fetch_record_seconds':{engine:statistics.median(p[engine]['median_fetch_record_seconds'] for p in valid) for engine in totals},
            'records_per_engine': sum(p['records'] for p in valid)}


def scratch_writer(root, engine, location):
    db = Database(root/f'{engine}.db')
    with db.connect() as conn:
        tid = conn.execute('INSERT INTO tahasils(name,dropdown_value) VALUES (?,?)', (location['tahasil_name'], location['tahasil_dropdown_value'])).lastrowid
        vid = conn.execute('INSERT INTO villages(name,tahasil_id,dropdown_value) VALUES (?,?,?)', (location['name'], tid, location['dropdown_value'])).lastrowid
    return db, tid, vid, RecordWriter(db)


async def compare_blocks(options, pools, writers, fetch, expected, repeats, block_size, progress, capture=None):
    pairs = []
    mappings = {engine:{r['option_value']:r['khatiyan_number'] for r in db.register_options(vid, options)}
                for engine,(db,_,vid,_) in writers.items()}
    for repeat in range(repeats):
        for block_number, start in enumerate(range(0, len(options), block_size)):
            block = options[start:start+block_size]
            order = pair_order(repeat, block_number)
            pair = {'round': repeat+1, 'block': block_number+1, 'records': len(block), 'order': list(order),
                    'identifiers_sha256': hashlib.sha256(json.dumps([o['value'] for o in block]).encode()).hexdigest()}
            results = {}
            for engine in order:
                db, tid, vid, writer = writers[engine]
                mapping = mappings[engine]
                started = time.perf_counter()
                collected, request_seconds, fetch_seconds = {}, [], []
                retries = []
                async def lane(index, client):
                    acknowledgements = []
                    for option in block[index::len(pools[engine])]:
                        fetch_started = time.perf_counter()
                        data, html, timings = await fetch(engine, client, option)
                        fetch_seconds.append(time.perf_counter()-fetch_started)
                        retries.append(getattr(client,'last_retry_count',0))
                        validate_identity(data, {**expected, 'khata': option['text']}, require_displayed=True)
                        collected[option['value']] = data
                        request_seconds.extend(timings)
                        if capture is not None and engine == 'http':
                            capture.setdefault(option['value'], {'option': option, 'data': data, 'html': html})
                        acknowledgements.append(await writer.submit({'tahasil_id':tid, 'village_id':vid,
                            'khatiyan_number':mapping[option['value']], 'data':data}))
                    await asyncio.gather(*acknowledgements)
                outcomes = await asyncio.gather(*(lane(i, c) for i,c in enumerate(pools[engine])), return_exceptions=True)
                failures = [r for r in outcomes if isinstance(r, BaseException)]
                if failures:
                    raise PortalError(safe_error(failures[0]))
                pair[engine] = {'seconds': time.perf_counter()-started, 'durable_records':len(collected),
                                'median_fetch_record_seconds':statistics.median(fetch_seconds),
                                'fetch_worker_seconds_sum':sum(fetch_seconds),
                                'network_recoveries':sum(retries),
                                'completed_request_timings':len(request_seconds),
                                'median_request_seconds':statistics.median(request_seconds) if request_seconds else None,
                                'request_seconds_sum':sum(request_seconds)}
                results[engine] = collected
            pair['matches'] = sum(results['browser'].get(o['value']) == results['http'].get(o['value']) for o in block)
            pairs.append(pair)
            progress(f'{repeat+1}/{repeats}, block {block_number+1}: {pair["matches"]}/{len(block)} matches; browser {pair["browser"]["seconds"]:.2f}s, HTTP {pair["http"]["seconds"]:.2f}s')
            if pair['matches'] != len(block):
                raise PortalError('Paired results differ; comparison is invalid')
    return pairs


async def close_writers(writers):
    for _,_,_,writer in writers.values():
        await writer.close()


async def offline_replay(captures, location, expected, workers, repeats=2, block_size=20, progress=print):
    """No portal requests. Local component test, not a full protocol simulation."""
    captured = list(captures.values())
    if not captured:
        raise ValueError('No captured responses to replay')
    options = [row['option'] for row in captured]
    prepared = {row['option']['value']:replay_html(row['html']) for row in captured}
    # Sanitizing the page must preserve all parsed data and displayed identity.
    for row in captured:
        parsed = parse_ror(prepared[row['option']['value']])
        parsed.update(khatiyan_value=row['option']['value'], khatiyan_text=row['option']['text'])
        if parsed != row['data']:
            raise PortalError('Replay sanitization changed result data')
    with tempfile.TemporaryDirectory(prefix='bhulekh-offline-') as temporary:
        writers = {e:scratch_writer(Path(temporary), e, location) for e in ('browser','http')}
        try:
            for *_,writer in writers.values():
                await writer.start()
            async with AsyncExitStack() as stack:
                pages = []
                for _ in range(workers):
                    scraper = await stack.enter_async_context(BhulekhPlaywrightScraper())
                    await scraper.context.route('**/*', lambda route: route.abort())
                    pages.append(scraper.page)
                async def fetch(engine, client, option):
                    html = prepared[option['value']]
                    if engine == 'browser':
                        await client.set_content(html, wait_until='domcontentloaded')
                        html = await client.content()
                    else:
                        # Real HTTP completion yields to the event loop before
                        # parsing. Model that scheduling point without a delay.
                        await asyncio.sleep(0)
                    data = parse_ror(html)
                    data.update(khatiyan_value=option['value'], khatiyan_text=option['text'])
                    return data, '', []
                pairs = await compare_blocks(options, {'browser':pages, 'http':[None]*workers}, writers,
                    fetch, expected, repeats, block_size, lambda s:progress('Offline '+s))
        finally:
            await close_writers(writers)
    return {'scope':'Same captured HTML; browser rendering/extraction vs direct HTML parsing, plus identical durable SQLite writes. External requests blocked. Excludes portal setup, postbacks, return navigation and server capacity.',
            'external_network_requests':0, 'pairs':pairs, 'summary':summarize_pairs(pairs)}


async def benchmark_http(db, village_id, records=100, workers=3, repeats=2, block_size=20, report_path=None, include_replay=True):
    if not 1 <= workers <= 5 or repeats < 2 or records < 1 or block_size < 1:
        raise ValueError('Use 1–5 fixed workers, at least two repeats, and positive record/block counts')
    location = db.village_by_id(village_id)
    if not location:
        raise ValueError('Unknown village')
    certificate = db.get_setting(f'http:{village_id}', {})
    if not certificate.get('verified') or certificate.get('matched',0) < 100:
        raise PortalError('Run verify-http for this village before comparing HTTP')
    report = {'village_id':village_id, 'workers_per_engine':workers, 'requested_records':records, 'repeats':repeats,
              'status':'running', 'method':'Adjacent identical khata blocks; alternating AB/BA order with reversed order on the next round; fixed workers/storage; no resume skips, fallback or auto-tuning.',
              'network_note':'Live pairing reduces drift; it cannot eliminate external network or server variability. Do not subtract summed request durations from parallel wall time.'}
    report['request_metric_note'] = 'Browser: individual document/XHR/fetch timings. HTTP: completed API calls, which may include automatic redirects. Diagnostic timings are not directly interchangeable; retries/recovery remain inside measured wall time.'
    captures = {}
    try:
        with tempfile.TemporaryDirectory(prefix='bhulekh-http-paired-') as temporary:
            writers = {e:scratch_writer(Path(temporary),e,location) for e in ('browser','http')}
            try:
                for *_,writer in writers.values():
                    await writer.start()
                async with AsyncExitStack() as stack:
                    pools = {'browser':[], 'http':[]}
                    setup = {}
                    for engine in pools:
                        started = time.perf_counter()
                        for _ in range(workers):
                            scraper = await stack.enter_async_context(BhulekhPlaywrightScraper(timeout_ms=30000))
                            await scraper.ensure_village(location['tahasil_dropdown_value'],location['dropdown_value'])
                            await scraper.scrape_option(scraper.options[0])
                            await scraper.back_to_khatiyan_list()
                            if engine == 'http':
                                client = HttpRorSession(scraper,await scraper.page.content(),skip_return=certificate.get('skip_return',False))
                                if client.signature != certificate.get('fingerprint'):
                                    raise PortalError('Verified HTTP profile changed; rerun verification')
                            else:
                                client = scraper
                                client.benchmark_requests = []
                                def note(request, client=client):
                                    if request.resource_type in {'document','xhr','fetch'}:
                                        timing = request.timing
                                        if timing['responseEnd'] >= 0:
                                            client.benchmark_requests.append(timing['responseEnd']/1000)
                                client.page.on('requestfinished', note)
                            pools[engine].append(client)
                        setup[engine] = time.perf_counter()-started
                    options = evenly_spaced(pools['browser'][0].options,records)
                    expected = dict(pools['browser'][0].expected)
                    async def fetch(engine, client, option):
                        if engine == 'browser':
                            client.benchmark_requests.clear()
                            data = await client.scrape_option(option)
                            await client.back_to_khatiyan_list()
                            return data,'',list(client.benchmark_requests)
                        data = await client.scrape_option(option)
                        return data,client.last_result_html,list(client.last_request_seconds)
                    report['live_pairs'] = await compare_blocks(options,pools,writers,fetch,expected,repeats,block_size,
                        lambda s:print('Live '+s,flush=True),captures)
                    report['live_summary'] = summarize_pairs(report['live_pairs'])
                    report['setup_and_warmup_seconds'] = setup
            finally:
                await close_writers(writers)
            from src.csv_exporter import export_run_csv
            from src.excel_exporter import generate_final_excel
            exports = {}
            for engine,(scratch,_,vid,_) in writers.items():
                started=time.perf_counter()
                await asyncio.to_thread(export_run_csv,scratch,[vid],'per_village',Path(temporary)/engine)
                await asyncio.to_thread(generate_final_excel,scratch,[vid],Path(temporary)/engine)
                exports[engine]=time.perf_counter()-started
            report['final_export_seconds'] = exports
        if include_replay:
            report['offline_replay'] = await offline_replay(captures,location,expected,workers,repeats,block_size,
                lambda s:print(s,flush=True))
        report['status'] = 'completed'
    except Exception as exc:
        report['status'], report['error'] = 'invalid',safe_error(exc)
    if report_path:
        path=Path(report_path);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report
