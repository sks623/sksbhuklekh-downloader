"""Isolated benchmarks never change production records or freshness."""
import argparse
import asyncio
import json
import multiprocessing
import statistics
import tempfile
import time
from pathlib import Path
from src.catalog import Catalog,fetch_khatas
from src.portable_controller import PortableController,PortableConfig
from src.portable_store import JsonStore,make_record,atomic_json
from src.ror_parser import parse_ror


async def live(args):
    village=Catalog().select([args.village_key])[0]
    khatas=await asyncio.to_thread(fetch_khatas,village)
    targets=khatas[:args.records]
    results=[]
    for workers in map(int,args.workers.split(',')):
        with tempfile.TemporaryDirectory(prefix='bhulekh-live-benchmark-') as folder:
            ctl=PortableController(folder,discover=lambda v,t:list(targets))
            await ctl.open()
            start=time.monotonic()
            try:
                await ctl.start([village],PortableConfig(workers=workers))
                try: await asyncio.wait_for(asyncio.shield(ctl.runner),args.timeout)
                except asyncio.TimeoutError:
                    ctl.request_stop(True,'Benchmark time limit reached')
                    try: await asyncio.wait_for(asyncio.shield(ctl.runner),15)
                    except asyncio.TimeoutError: pass
                duration=time.monotonic()-start
                result={'workers':workers,'seconds':duration,'status':ctl.session['status'],**ctl.dispatcher.metrics(),
                        'khatas_per_hour':ctl.dispatcher.metrics()['saved']*3600/duration,'timings':ctl.lanes,'reason':ctl.session.get('reason'),
                        'export':ctl.session.get('export'),'network_variation_eliminated':False}
                results.append(result)
                print(json.dumps(result),flush=True)
            finally: await ctl.close()
    return {'mode':'live','village_key':args.village_key,'records_per_run':len(targets),'results':results}


def replay(args):
    source=JsonStore(args.data_root,read_only=True)
    samples=list(source.latest.values())
    if not samples:raise ValueError('Replay requires saved JSON records')
    runs=[]
    for repeat in range(3):
        with tempfile.TemporaryDirectory(prefix='bhulekh-json-replay-') as folder:
            store=JsonStore(folder);start=time.perf_counter()
            batch=[]
            for index in range(args.records):
                source_record=samples[index%len(samples)]
                batch.append(make_record(source_record['village'],source_record['khata'],source_record['data'],'offline-replay',version_id=f'replay-{index}'))
                if len(batch)==50:store.save_records(batch);batch=[]
            if batch:store.save_records(batch)
            durable=time.perf_counter()-start
            recovered=JsonStore(folder)
            if len(recovered.versions)!=args.records:raise ValueError('Replay durability verification failed')
            runs.append({'seconds':durable,'records':args.records,'bytes':sum(p.stat().st_size for p in Path(folder).rglob('*.jsonl'))})
    result={'mode':'offline-json-replay','scope':'Serialization, JSONL fsync and indexes; HTML parsing separately. Excludes session journaling, browser rendering, queueing and export.','distinct_source_records':len(samples),'runs':runs,'median_seconds':statistics.median(r['seconds'] for r in runs),'network_variation_eliminated':True}
    if args.html:
        html=Path(args.html).read_text(encoding='utf-8')
        start=time.perf_counter()
        for _ in range(args.records):parse_ror(html)
        result['html_parse_seconds']=time.perf_counter()-start
    return result


def main(argv=None):
    multiprocessing.freeze_support()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=['live','replay'],default='replay')
    p.add_argument('--data-root',type=Path,default=Path('portable_data'))
    p.add_argument('--records',type=int,default=8531)
    p.add_argument('--village-key',default='6/3/503')
    p.add_argument('--workers',default='1,7,15')
    p.add_argument('--timeout',type=int,default=300)
    p.add_argument('--html',help='Optional saved real RoR HTML for network-free parsing replay')
    p.add_argument('--output',type=Path,default=Path('logs/portable_benchmark.json'))
    args=p.parse_args(argv)
    if args.records<1 or args.timeout<1 or any(not 1<=int(n)<=15 for n in args.workers.split(',')):p.error('Invalid benchmark limits')
    result=asyncio.run(live(args)) if args.mode=='live' else replay(args)
    atomic_json(args.output,result)
    print(json.dumps(result,indent=2))
