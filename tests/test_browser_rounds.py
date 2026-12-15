import asyncio
from collections import Counter

import pytest

from src.db import Database
from src.playwright_scraper import PortalError
from src.worker import RunConfig, WorkerController
def village(db):
    with db.connect() as conn:
        tid=conn.execute("INSERT INTO tahasils(name,dropdown_value) VALUES ('T','3')").lastrowid
        vid=conn.execute("INSERT INTO villages(tahasil_id,name,dropdown_value) VALUES (?,'V','508')",(tid,)).lastrowid
    return tid,vid

def options(n):
    return [{'index':i+1,'value':f'v{i}','text':f'{i+1}/A'} for i in range(n)]

def record(tid,vid,i=1,value='v0'):
    return {'tahasil_id':tid,'village_id':vid,'khatiyan_number':i,'data':{'khatiyan_value':value,'khatiyan_text':f'{i}/A','tenant':'Test','plots':[]}}


def install_fake(monkeypatch, db, tid, vid, count, fetch, setup=None):
    import src.worker as worker
    class Fake:
        def __init__(self, **kw): self.options=options(count); self.timings={}
        async def start(self):
            if setup: await setup()
        async def close(self): pass
        async def ensure_village(self,*a,**kw): pass
        async def screenshot_error(self,*a): pass
        async def scrape_option(self,option):
            await fetch(option)
            return record(tid,vid,int(option['index']),option['value'])['data']
    monkeypatch.setattr(worker,'BhulekhPlaywrightScraper',Fake)
    controller=WorkerController(db)
    async def export(*a): pass
    monkeypatch.setattr(controller,'_export',export)
    return controller


@pytest.mark.asyncio
async def test_five_lanes_overlap_and_misses_wait_for_round_barrier(tmp_path,monkeypatch):
    db=Database(tmp_path/'p.db');tid,vid=village(db)
    db.set_setting(f'http:{vid}',{'verified':True,'matched':100})
    db.set_setting('engine','auto')
    import src.worker as worker
    def forbidden_http(*a,**kw):raise AssertionError('A cached certificate must not switch a default run to HTTP')
    monkeypatch.setattr(worker,'HttpRorSession',forbidden_http)
    calls=[];attempts=Counter();active=0;peak=0;gate=asyncio.Event()
    async def fetch(option):
        nonlocal active,peak
        value=option['value'];attempts[value]+=1;calls.append(value)
        if attempts[value]>1:
            assert len(attempts)==20  # No first-round target remains unattempted.
            with db.connect() as conn:
                assert conn.execute("SELECT count(*) FROM scrape_jobs WHERE run_id=? AND status='running' AND attempts>1",(controller.current_run_id,)).fetchone()[0]==0
        active+=1;peak=max(peak,active)
        if active==5:gate.set()
        try:
            await asyncio.wait_for(gate.wait(),5)
            await asyncio.sleep(0.005)
            if value in {'v0','v1','v2','v3','v4'} and attempts[value]==1:
                raise PortalError('One missed record')
        finally: active-=1
    controller=install_fake(monkeypatch,db,tid,vid,20,fetch)
    assert RunConfig().workers==5 and RunConfig().engine=='browser'
    await asyncio.wait_for(controller.run_cli(RunConfig(village_ids=[vid],khata_batch_size=2,cooldown_seconds=0)),20)
    assert peak==5
    assert len(calls)==25 and all(attempts[f'v{i}']==(2 if i<5 else 1) for i in range(20))
    assert db.village_by_id(vid)['scraped_khatiyans']==20
    dashboard=db.current_run_dashboard(controller.current_run_id)
    assert dashboard['run']['status']=='completed' and dashboard['run']['retry_round']==2


@pytest.mark.asyncio
async def test_setup_failure_is_rediscovered_next_round(tmp_path,monkeypatch):
    db=Database(tmp_path/'p.db');tid,vid=village(db);starts=0;calls=[]
    async def setup():
        nonlocal starts
        starts+=1
        if starts==1:raise PortalError('Browser startup failed')
    async def fetch(o):calls.append(o['value'])
    controller=install_fake(monkeypatch,db,tid,vid,7,fetch,setup)
    await asyncio.wait_for(controller.run_cli(RunConfig(village_ids=[vid],cooldown_seconds=0)),15)
    assert len(calls)==len(set(calls))==7
    assert db.current_run_dashboard(controller.current_run_id)['run']['retry_round']==2


@pytest.mark.asyncio
async def test_zero_progress_round_backs_off_and_can_be_stopped(tmp_path,monkeypatch):
    db=Database(tmp_path/'p.db');tid,vid=village(db);calls=[];waits=[]
    async def fetch(o):calls.append(o['value']);raise PortalError('Unavailable')
    controller=install_fake(monkeypatch,db,tid,vid,6,fetch)
    async def cooldown(*a):waits.append(a);controller.stop()
    monkeypatch.setattr(controller,'_cooldown',cooldown)
    await asyncio.wait_for(controller.run_cli(RunConfig(village_ids=[vid],khata_batch_size=1)),15)
    assert len(calls)==len(set(calls))==6
    assert len(waits)==1 and not controller.running
    assert db.current_run_dashboard(controller.current_run_id)['run']['status']=='stopped'


def test_retry_scope_preserves_failed_only_and_force_saved_records(tmp_path):
    db=Database(tmp_path/'p.db');tid,vid=village(db)
    rows=db.register_options(vid,options(5))
    db.mark_failed(tid,vid,rows[1]['khatiyan_number'],'earlier failure')
    run,_=db.create_discovery_run(5,[vid],run_mode='failed_only');db.set_round_active(run,True)
    discovery=db.claim_job('discover',1,run);db.expand_discovery(discovery['id'],'failed_only')
    job=db.claim_job('w',1,run);db.finish_job(job['id'],'failed','missed')
    assert db.queue_remaining_round(run,False,100,5)==1
    retried=db.claim_job('w',1,run)
    assert retried['khata_ids']==[rows[1]['id']]
    db.archive_open_jobs()
    force,_=db.create_discovery_run(5,[vid],run_mode='force');db.set_round_active(force,True)
    discovery=db.claim_job('discover',1,force);db.expand_discovery(discovery['id'],'force')
    job=db.claim_job('w',1,force)
    from src.persistence import CaptureStore
    store=CaptureStore(db)
    store.save([{**record(tid,vid,rows[0]['khatiyan_number']), 'run_id':force}]);store.close()
    db.finish_job(job['id'],'failed','worker crash')
    assert db.queue_remaining_round(force,True,100,5)==4
    jobs=[db.claim_job(f'w{i}',1,force) for i in range(4)]
    ids=[kid for job in jobs for kid in job['khata_ids']]
    assert len(ids)==len(set(ids))==4 and rows[0]['id'] not in ids


@pytest.mark.asyncio
async def test_retry_rounds_continue_beyond_old_attempt_limit(tmp_path,monkeypatch):
    db=Database(tmp_path/'p.db');tid,vid=village(db);attempts=Counter()
    async def fetch(o):
        attempts[o['value']]+=1
        if o['value']=='v0' and attempts['v0']<5:raise PortalError('Temporarily unavailable')
    controller=install_fake(monkeypatch,db,tid,vid,6,fetch)
    await asyncio.wait_for(controller.run_cli(RunConfig(village_ids=[vid],khata_batch_size=1,cooldown_seconds=0)),20)
    assert attempts['v0']==5 and all(attempts[f'v{i}']==1 for i in range(1,6))
    run=db.current_run_dashboard(controller.current_run_id)['run']
    assert run['retry_round']==5 and run['status']=='completed'


@pytest.mark.asyncio
async def test_storage_failure_stops_instead_of_creating_fetch_retry_rounds(tmp_path,monkeypatch):
    db=Database(tmp_path/'p.db');tid,vid=village(db);calls=[]
    async def fetch(o):calls.append(o['value'])
    controller=install_fake(monkeypatch,db,tid,vid,6,fetch)
    def failed_save(*a):raise OSError('Disk unavailable')
    monkeypatch.setattr(db,'save_ror_batch',failed_save)
    await asyncio.wait_for(controller.run_cli(RunConfig(village_ids=[vid],khata_batch_size=1,cooldown_seconds=0)),15)
    run=db.current_run_dashboard(controller.current_run_id)['run']
    assert run['status']=='error' and run['retry_round']==1
    assert len(calls)==len(set(calls)) and not controller.running


@pytest.mark.asyncio
async def test_interrupted_worker_cannot_leave_other_lanes_waiting_forever(tmp_path,monkeypatch):
    db=Database(tmp_path/'p.db');tid,vid=village(db);attempts=Counter()
    async def fetch(o):
        attempts[o['value']]+=1
        if o['value']=='v0' and attempts['v0']==1:raise asyncio.CancelledError()
    controller=install_fake(monkeypatch,db,tid,vid,6,fetch)
    await asyncio.wait_for(controller.run_cli(RunConfig(village_ids=[vid],khata_batch_size=1,cooldown_seconds=0)),15)
    assert attempts['v0']==2 and all(attempts[f'v{i}']==1 for i in range(1,6))
    assert db.village_by_id(vid)['scraped_khatiyans']==6
    assert db.current_run_dashboard(controller.current_run_id)['run']['status']=='completed'
