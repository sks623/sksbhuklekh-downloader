import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from src.db import Database
from src.persistence import CaptureStore, RecordWriter
from src.ror_parser import parse_ror, validate_identity
from src.http_scraper import delta_tokens, HttpRorSession


def village(db):
    with db.connect() as c:
        tid = c.execute("INSERT INTO tahasils(name,dropdown_value) VALUES ('T','3')").lastrowid
        vid = c.execute("INSERT INTO villages(tahasil_id,name,dropdown_value) VALUES (?,'V','508')", (tid,)).lastrowid
    return tid, vid


def options(n):
    return [{'index': i+1, 'value': f'v{i}', 'text': f'{i+1}/A'} for i in range(n)]


def record(tid, vid, i=1, value='v0', plots=None):
    return {'tahasil_id': tid, 'village_id': vid, 'khatiyan_number': i, 'data': {'khatiyan_value': value, 'khatiyan_text': f'{i}/A', 'tenant': 'ଓଡ଼ିଆ', 'plots': plots or [['1','Land','','1.0','']]}}


def test_large_village_shares_atomic_batches(tmp_path):
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    run, _ = db.create_discovery_run(3, [vid])
    discovery = db.claim_job('discover', run_id=run)
    db.register_options(vid, options(8531))
    assert db.expand_discovery(discovery['id'], 'missing_and_failed') == 8531
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = list(pool.map(lambda worker: db.claim_job(worker, run_id=run), ['w1','w2','w3']))
    assert len({j['id'] for j in jobs}) == 3
    assigned = [kid for j in jobs for kid in j['khata_ids']]
    assert len(assigned) == len(set(assigned)) == 300
    assert all(len(j['khata_ids']) <= 100 for j in jobs)
    assert len(db.job_list(run_id=run, limit=100)) == 87


def test_reordered_options_keep_identity_and_resume(tmp_path):
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    original = options(3)
    bound = db.register_options(vid, original)
    db.save_ror(tid, vid, bound[0]['khatiyan_number'], record(tid,vid)['data'])
    reordered = [{**o, 'index': i+1} for i,o in enumerate(reversed(original))]
    bound2 = db.register_options(vid, reordered)
    row = next(r for r in bound2 if r['option_value'] == 'v0')
    assert row['id'] == bound[0]['id']
    assert row['status'] == 'scraped'
    assert row['option_index'] == 3
    assert db.batch_khatas([row['id']]) == []


def test_legacy_binding_uses_text_and_preserves_unknown_records(tmp_path):
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    db.save_ror(tid, vid, 1, {'khatiyan_text':'2/A', 'plots':[]})
    db.save_ror(tid, vid, 2, {'khatiyan_text':'unmatched', 'plots':[]})
    rows = db.register_options(vid, options(2))
    existing = next(r for r in rows if r['option_value']=='v1')
    assert existing['khatiyan_number'] == 1 and existing['status']=='scraped'
    with db.connect() as c:
        assert c.execute('SELECT count(*) FROM ror_records').fetchone()[0] == 2
        assert c.execute('SELECT active FROM khatiyans WHERE khatiyan_number=2').fetchone()[0] == 0


def test_exhausted_last_job_reconciles_run(tmp_path):
    db = Database(tmp_path/'p.db')
    _, vid = village(db)
    run, _ = db.create_discovery_run(1,[vid])
    j = db.claim_job('w', max_attempts=1,run_id=run)
    db.finish_job(j['id'],'retry','portal failed')
    assert db.claim_job('w',max_attempts=1,run_id=run) is None
    assert db.current_run_dashboard(run)['run']['status'] == 'error'


@pytest.mark.asyncio
async def test_writer_acknowledges_only_committed_records(tmp_path):
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    db.register_options(vid, options(1))
    writer = RecordWriter(db,flush_seconds=0.02)
    await writer.start()
    future = await writer.submit(record(tid,vid))
    assert not future.done()
    assert db.batch_khatas([1])[0]['status']=='not_scraped'
    assert await future == 1
    assert db.batch_khatas([1]) == []
    await writer.close()


@pytest.mark.asyncio
async def test_writer_failure_preserves_retryable_state(tmp_path):
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    db.register_options(vid, options(1))
    writer = RecordWriter(db,flush_seconds=0.01)
    await writer.start()
    future = await writer.submit(record(tid,vid,value='wrong'))
    with pytest.raises(ValueError):
        await future
    assert db.batch_khatas([1])[0]['status']=='not_scraped'
    with pytest.raises(ValueError):
        await writer.close()


@pytest.mark.parametrize('mode',['csv','jsonl'])
def test_spool_recovery_bulk_import_is_idempotent(tmp_path,mode):
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    db.register_options(vid, options(1))
    store = CaptureStore(db,mode,tmp_path/f'capture.{mode}')
    store.save([record(tid,vid)])
    assert store.conn.execute('SELECT count(*) FROM ror_records').fetchone()[0] == 0
    # Simulate process exit after acknowledgement, before final normalization.
    store.handle.close(); store.conn.close()
    recovered = CaptureStore(db,mode,tmp_path/f'capture.{mode}')
    assert recovered.replay() == 1
    assert recovered.replay() == 0
    recovered.close()
    with db.connect() as c:
        assert c.execute('SELECT count(*) FROM plot_records').fetchone()[0] == 1
        assert c.execute('SELECT count(*) FROM capture_pending').fetchone()[0] == 0


def test_parser_handles_nested_tables_totals_and_blank_fields():
    html = '''<span id="gvfront_ctl02_lblName">Tenant</span><table><tr><td><table>
    <tr><th>Plot Number</th><th>Kisam</th><th>Details</th><th>Area</th><th>Remarks</th></tr>
    <tr><td>12/1</td><td>Land</td><td></td><td>1.0</td><td></td></tr>
    <tr><td>Total</td><td></td><td></td><td>1.0</td><td></td></tr></table></td></tr></table>'''
    data = parse_ror(html)
    assert data['plots'] == [['12/1','Land','','1.0','']]
    assert data['water_tax'] == ''
    empty = parse_ror('<span id="gvfront_ctl02_lblName"></span><table><tr><th>Plot Number</th><th>Kisam</th><th>Area</th><th>Remarks</th></tr></table>')
    assert empty['plots'] == []


def test_identity_gate_rejects_mismatch_or_missing_evidence():
    with pytest.raises(ValueError):
        validate_identity({'displayed_identity':{}}, {}, require_displayed=True)
    with pytest.raises(ValueError):
        validate_identity({'displayed_identity':{'khata':'wrong'}},{'khata':'1'})


def test_observed_odia_identity_and_padded_zero_option():
    from src.ror_parser import option_snapshot
    html='''<span id="gvfront_ctl02_lblName">T</span><span id="gvfront_ctl02_lblKhatiyanslNo">0</span>
      <table><tr><td>ମୌଜା : V</td><td>ତହସିଲ : T</td></tr><tr><td>ଜିଲ୍ଲା : D</td></tr></table>'''
    data=parse_ror(html)
    validate_identity(data,{'village':'V','district':'D','tahasil':'T','khata':'0'},require_displayed=True)
    parsed=option_snapshot('<select id="ctl00_ContentPlaceHolder1_ddlBindData"><option value="-1">--Select--</option><option value="0   ">0</option></select>')
    assert parsed==[{'index':1,'value':'0   ','text':'0'}]


def test_ajax_delta_lengths_and_errors():
    value = 'ଓଡ଼ିଆ😀|x'
    length = len(value.encode('utf-16-le'))//2
    assert list(delta_tokens(f'{length}|hiddenField|__VIEWSTATE|{value}|')) == [('hiddenField','__VIEWSTATE',value)]
    with pytest.raises(RuntimeError):
        list(delta_tokens('100|hiddenField|x|short|'))


def test_dashboard_aggregates_workers_for_same_village(tmp_path):
    db = Database(tmp_path/'p.db')
    _, vid = village(db)
    run, _ = db.create_discovery_run(3,[vid])
    for i in range(3):
        db.set_worker(f'w{i}',status='running',current_village_id=vid,current_khatiyan=i+1)
    row = db.current_run_dashboard(run)['villages'][0]
    assert len(row['worker_ids']) == 3 and row['status']=='running'


@pytest.mark.asyncio
async def test_parallel_controller_finishes_and_export_failure_does_not_rescrape(tmp_path,monkeypatch):
    from src.worker import WorkerController, RunConfig
    import src.worker as worker
    db = Database(tmp_path/'p.db')
    tid, vid = village(db)
    fetched = []
    worker_ids = set()
    class Fake:
        def __init__(self,**kw):
            self.options = options(25); self.timings = {}; self.actions = {}
        async def start(self): pass
        async def close(self): pass
        async def ensure_village(self,*a,**kw): pass
        async def scrape_option(self,option):
            worker_ids.add(id(self)); fetched.append(option['value']); await asyncio.sleep(0.002)
            return record(tid,vid,value=option['value'])['data']
    monkeypatch.setattr(worker,'BhulekhPlaywrightScraper',Fake)
    def locked(*a,**kw): raise PermissionError('file open in Excel')
    monkeypatch.setattr(worker,'export_run_csv',locked)
    import src.excel_exporter as excel
    monkeypatch.setattr(excel,'generate_final_excel',locked)
    controller = WorkerController(db)
    await controller.run_cli(RunConfig(workers=3,village_ids=[vid],khata_batch_size=5,engine='browser'))
    assert len(worker_ids)==3
    assert len(fetched)==len(set(fetched))==25
    assert db.current_run_dashboard(controller.current_run_id)['run']['status']=='completed'
    assert db.village_by_id(vid)['scraped_khatiyans']==25
    assert any('fetched records remain saved' in r['message'] for r in db.logs())


@pytest.mark.asyncio
async def test_pause_and_resume_does_not_refetch_committed_records(tmp_path,monkeypatch):
    import src.worker as worker
    db=Database(tmp_path/'p.db');tid,vid=village(db)
    controller=worker.WorkerController(db)
    fetched=[]
    class Fake:
        def __init__(self,**kw): self.options=options(8);self.timings={};self.actions={}
        async def start(self): pass
        async def close(self): pass
        async def ensure_village(self,*a,**kw): pass
        async def scrape_option(self,o):
            fetched.append(o['value'])
            if len(fetched)==3: controller.pause()
            return {**record(tid,vid,value=o['value'])['data'],'khatiyan_text':o['text']}
    async def export(*a): pass
    monkeypatch.setattr(worker,'BhulekhPlaywrightScraper',Fake)
    monkeypatch.setattr(controller,'_export',export)
    await controller.run_cli(worker.RunConfig(workers=1,village_ids=[vid],engine='browser'))
    assert db.village_by_id(vid)['scraped_khatiyans']==3
    assert not controller.running
    assert (await controller.resume())['started']
    await asyncio.gather(*controller.tasks)
    assert len(fetched)==len(set(fetched))==8
    assert db.village_by_id(vid)['scraped_khatiyans']==8


def test_old_check_constraints_support_new_run_modes(tmp_path):
    db=Database(tmp_path/'p.db');_,vid=village(db)
    with db.connect() as c:
        c.execute("DROP TABLE scraping_runs")
        c.execute("CREATE TABLE scraping_runs(id INTEGER PRIMARY KEY,run_type TEXT CHECK(run_type IN ('full','incremental','retry','single_tahasil')),is_incremental INTEGER,parallel_browsers INTEGER,tahasil_id INTEGER,notes TEXT,status TEXT DEFAULT 'running' CHECK(status IN ('running','completed','stopped','error')),start_time TEXT DEFAULT CURRENT_TIMESTAMP,end_time TEXT)")
    for mode in ('missing_only','missing_and_failed','failed_only','force'):
        db.create_discovery_run(1,[vid],run_mode=mode)
    db.archive_open_jobs()
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM scraping_runs WHERE status='stopped'").fetchone()[0]>=3


def test_force_batch_retry_skips_records_saved_in_current_run(tmp_path):
    db=Database(tmp_path/'p.db');tid,vid=village(db)
    rows=db.register_options(vid,options(2))
    run,_=db.create_discovery_run(1,[vid],run_mode='force')
    store=CaptureStore(db)
    store.save([{**record(tid,vid,rows[0]['khatiyan_number']), 'run_id':run}])
    store.close()
    pending=db.batch_khatas([r['id'] for r in rows],force=True,run_id=run)
    assert [r['option_value'] for r in pending]==['v1']
    assert len(db.batch_khatas([r['id'] for r in rows],force=True,run_id=run+1))==2


def test_verified_empty_village_is_complete(tmp_path):
    db=Database(tmp_path/'p.db');_,vid=village(db)
    db.register_options(vid,[])
    db.mark_village_complete_if_done(vid)
    assert db.village_by_id(vid)['is_completed']==1


@pytest.mark.asyncio
async def test_transient_portal_error_is_saved_in_next_round(tmp_path,monkeypatch):
    import src.worker as worker
    from src.playwright_scraper import BhulekhPlaywrightScraper, PortalError
    db=Database(tmp_path/'p.db');tid,vid=village(db)
    attempts=[];restores=[]
    class Fake:
        def __init__(self,**kw): self.options=options(1);self.timings={};self.actions={}
        timed=BhulekhPlaywrightScraper.timed
        async def start(self): pass
        async def close(self): pass
        async def ensure_village(self,*a,**kw): restores.append(kw.get('rebuild',False))
        async def screenshot_error(self,*a): pass
        async def scrape_option(self,o):
            attempts.append(o['value'])
            if len(attempts)==1: raise PortalError('Expired session')
            return record(tid,vid)['data']
    monkeypatch.setattr(worker,'BhulekhPlaywrightScraper',Fake)
    controller=worker.WorkerController(db)
    async def export(*a): pass
    monkeypatch.setattr(controller,'_export',export)
    await controller.run_cli(worker.RunConfig(workers=1,village_ids=[vid],engine='browser',cooldown_seconds=0))
    assert attempts==['v0','v0'] and len(restores)>=2
    assert db.current_run_dashboard(controller.current_run_id)['run']['retry_round']==2
    assert db.village_by_id(vid)['scraped_khatiyans']==1
    assert db.current_run_dashboard(controller.current_run_id)['run']['status']=='completed'


def test_partial_tahasil_csv_rebuild_keeps_other_villages(tmp_path):
    import csv
    from src.csv_exporter import export_run_csv
    db=Database(tmp_path/'p.db');tid,vid=village(db)
    with db.connect() as c:
        second=c.execute("INSERT INTO villages(tahasil_id,name,dropdown_value) VALUES (?,'Other','other')",(tid,)).lastrowid
    for selected in (vid,second):
        row=db.register_options(selected,options(1))[0]
        db.save_ror(tid,selected,row['khatiyan_number'],record(tid,selected)['data'])
    path=export_run_csv(db,[vid],output_dir=tmp_path/'out')['files'][0]
    with open(path,encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    assert {r['Village'] for r in rows}=={'V','Other'}


def test_plot_mentions_total_in_remarks_is_preserved():
    from src.excel_exporter import is_total_row
    html='<span id="gvfront_ctl02_lblName">T</span><table><tr><th>Plot Number</th><th>Kisam</th><th>Area</th><th>Remarks</th></tr><tr><td>12</td><td>Land</td><td>1</td><td>Total family share</td></tr><tr><td>Total</td><td></td><td>1</td><td></td></tr></table>'
    data=parse_ror(html)
    assert data['plots']==[['12','Land','','1','Total family share']]
    assert not is_total_row({'plot_number':'12','remarks':'Total family share'})
    assert is_total_row({'plot_number':'Total','area':'1'})


def test_pending_report_displays_real_khata_text(tmp_path):
    db=Database(tmp_path/'p.db');_,vid=village(db)
    db.register_options(vid,[{'value':'wire-value','text':'0/12-A','index':1}])
    row=db.failed_or_missing_rows([vid])[0]
    assert row['khatiyan_text']=='0/12-A'
    assert row['khatiyan_number']==1
