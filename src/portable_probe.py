"""Bounded developer probe, isolated from production record storage."""
import argparse
import asyncio
import json
import multiprocessing
from pathlib import Path
from src.catalog import Catalog
from src.portable_processes import ProcessClient,browser_child


async def probe(args):
    client=ProcessClient(browser_child)
    try:
        await client.call('start',timeout=20)
        if args.dashboard:
            result=await client.call('dashboard_capture',{'url':args.dashboard,'path':args.output},timeout=20)
        else:
            result=await client.call('fetch',{'village':Catalog().select([args.village_key])[0],'khata':args.khata,'request_value':args.request_value,'timeout':30,'capture':args.output},timeout=30)
            if args.json_output:Path(args.json_output).write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
            result={'identity':result['displayed_identity'],'plots':len(result['plots'])}
        print(json.dumps(result))
    finally: await client.close()


def main():
    multiprocessing.freeze_support()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--village-key',default='6/3/502');p.add_argument('--khata',default='1458/927(\u0b15)')
    p.add_argument('--dashboard');p.add_argument('--output')
    p.add_argument('--request-value')
    p.add_argument('--json-output')
    asyncio.run(probe(p.parse_args()))


if __name__=='__main__':main()
