import copy
import uuid
import pytest
from src.catalog import Catalog,parse_khatas
from src.direct_browser import direct_url
from src.dispatcher import Dispatcher
from src.portable_controller import PortableConfig
from src.portable_store import FolderLock,JsonStore,expiry,make_record
from src.portable_export import export_session


def village(n):
    return {'district_code':'6','district_name':'District','tahasil_code':'3','tahasil_name':'Tahasil','village_code':str(n),'village_name':f'Village {n}'}


def session(count=25,workers=7):
    return {'id':uuid.uuid4().hex,'created_at':'2026-10-01T00:00:00+00:00','status':'running','stage':'discovery','transition_count':0,'config':{'workers':workers},'revision':0,'tasks':{},'logs':[],
            'villages':{f'6/3/{i}':{'village':village(i),'status':'pending'} for i in range(count)}}


def test_streaming_one_village_per_worker_then_balanced():
    state=session(); d=Dispatcher(state)
    for i in range(7):
        d.register(village(i),[str(n) for n in range(100)],lambda _:False)
        assert len(state['allocations'][str(i+1)])==100
        assert all(state['tasks'][k]['village']==village(i) for k in state['allocations'][str(i+1)])
    d.register(village(7),['1','1/1'],lambda _:False)
    assert '6/3/7' in state['ready_villages']
    for key in state['allocations']['1']: state['tasks'][key]['status']='done'
    assert d.next('1')['village']==village(7)
    active=next(t for t in state['tasks'].values() if t['status']=='inflight')
    for i in range(8,25): d.register(village(i),['1'],lambda _:False)
    assert state['stage']=='balanced' and state['transition_count']==1
    assert active['status']=='inflight' and active['owner']=='1'
    assert active['key'] not in sum(state['allocations'].values(),[])
    d.finish_discovery(); assert state['transition_count']==1
    sizes=[len(q) for q in state['allocations'].values()]
    assert max(sizes)-min(sizes)<=1


def test_2500_minus_350_assignment_and_village_contiguity():
    state=session(); d=Dispatcher(state)
    for i in range(24):d.register(village(i),[str(n) for n in range(100)],lambda _:False)
    for t in list(state['tasks'].values())[:350]:t['status']='done'
    d.register(village(24),[str(n) for n in range(100)],lambda _:False)
    sizes=[len(q) for q in state['allocations'].values()]
    assert sorted(sizes)==[307]*6+[308]
    all_keys=sum(state['allocations'].values(),[])
    assert len(set(all_keys))==2150
    for allocation in state['allocations'].values():
        sequence=[state['tasks'][k]['village']['village_code'] for k in allocation]
        blocks=[v for i,v in enumerate(sequence) if i==0 or v!=sequence[i-1]]
        assert len(blocks)==len(set(blocks))
    state['allocations']['1']=[]
    stolen=d.next('1');assert stolen and stolen['owner']=='1'


def test_deferred_records_wait_for_first_pass():
    state=session(1,2);d=Dispatcher(state);d.register(village(0),['1','2'],lambda _:False)
    first=d.next('1');first.update(status='deferred',attempts=1)
    assert not d.retry_ready()
    second=d.next('2');second.update(status='done')
    assert d.retry_ready()
    retried=d.next('1');assert retried['attempts']==1
    retried.update(status='unresolved',attempts=3)
    assert d.terminal()


def test_balancing_keeps_active_village_first():
    state=session(3,2);d=Dispatcher(state)
    d.register(village(0),['1','2','3','4'],lambda _:False)
    d.register(village(1),['1','2','3','4'],lambda _:False)
    first=d.next('1');second=d.next('2')
    d.register(village(2),['1','2','3','4'],lambda _:False)
    assert state['tasks'][state['allocations']['1'][0]]['village']==first['village']
    assert state['tasks'][state['allocations']['2'][0]]['village']==second['village']
    assert first['status']==second['status']=='inflight'
    assert sorted(map(len,state['allocations'].values()))==[5,5]


def test_copied_folder_preserves_resume_and_freshness(tmp_path):
    import shutil
    source=tmp_path/'first-computer';destination=tmp_path/'second-computer'
    store=JsonStore(source);v=village(0)
    record=make_record(v,'1',{'plots':[]},'old',timestamp='2026-10-01T00:00:00Z')
    store.save_records([record])
    state=session(1,2);d=Dispatcher(state)
    d.register(v,['1','2'],lambda key:store.fresh(key,state['created_at']))
    state['status']='paused';store.checkpoint(state)
    shutil.copytree(source,destination)
    copied=JsonStore(destination)
    restored=copied.load_session(state['id'])
    assert copied.latest==store.latest
    assert restored['stage']=='balanced' and restored['status']=='paused'
    assert sorted(t['status'] for t in restored['tasks'].values())==['pending','reused']


@pytest.mark.parametrize('stamp,expected',[
    ('2026-10-01T00:00:00Z','2027-01-01T00:00:00+00:00'),
    ('2023-11-30T01:00:00Z','2024-02-29T01:00:00+00:00'),
    ('2026-08-31T20:00:00Z','2026-11-30T20:00:00+00:00'),
    ('2026-01-31T00:00:00Z','2026-04-30T00:00:00+00:00')])
def test_calendar_freshness_ist(stamp,expected): assert expiry(stamp)==expected


def test_history_durable_recovery_and_session_deltas(tmp_path):
    store=JsonStore(tmp_path);v=village(1)
    a=make_record(v,'1/1',{'plots':[]},'first',timestamp='2026-10-01T00:00:00Z')
    store.save_records([a,a]);store.save_records([a])
    assert len((tmp_path/'records/6/3/1/ror.jsonl').read_text(encoding='utf-8').splitlines())==1
    assert store.fresh(a['record_key'],'2026-12-31T00:00:00Z')
    assert not store.fresh(a['record_key'],'2027-01-01T00:00:00Z')
    store.latest[a['record_key']]['identity_verified']=False
    assert not store.fresh(a['record_key'],'2026-10-02T00:00:00Z')
    store.latest[a['record_key']]['identity_verified']=True
    b=make_record(v,'1/1',{'plots':[['2','','','1','']]},'second',timestamp='2027-01-02T00:00:00Z')
    store.save_records([b])
    state=session(1);d=Dispatcher(state);d.register(village(0),['1'],lambda _:False)
    store.checkpoint(copy.deepcopy(state));state['revision']=1;next(iter(state['tasks'].values()))['attempts']=1
    store.checkpoint(copy.deepcopy(state))
    path=tmp_path/'records/6/3/1/ror.jsonl'
    with path.open('ab') as handle:handle.write(b'{"torn":')
    recovered=JsonStore(tmp_path)
    assert len(recovered.versions)==2 and recovered.latest[a['record_key']]['version_id']==b['version_id']
    assert list(path.parent.glob('*.torn-*'))
    assert next(iter(recovered.load_session(state['id'])['tasks'].values()))['attempts']==1


def test_interior_corruption_reported(tmp_path):
    path=tmp_path/'records/6/3/1/ror.jsonl';path.parent.mkdir(parents=True)
    path.write_bytes(b'bad\n{}\n')
    with pytest.raises(RuntimeError,match='Interior'):JsonStore(tmp_path)


def test_folder_exclusive_lock(tmp_path):
    a=FolderLock(tmp_path);b=FolderLock(tmp_path);a.acquire()
    try:
        with pytest.raises(RuntimeError,match='Another'):b.acquire()
    finally:a.release()
    b.acquire();b.release()


def test_catalog_xml_and_encoded_identifiers():
    catalog=Catalog();assert len(catalog.by_key)==51826
    assert all(v['village_name'] and v['village_code'] for v in catalog.villages('6','3'))
    raw=b'<DataSet><Table><okhata_no>0 </okhata_no></Table><Table><okhata_no>1/1</okhata_no></Table></DataSet>'
    assert parse_khatas(raw)==['0 ','1/1']
    with pytest.raises(ValueError):parse_khatas(raw.replace(b'1/1',b'0'))
    with pytest.raises(ValueError):parse_khatas(b'<DataSet><Table><okhata_no/></Table></DataSet>')
    assert 'KhataNo=1%2F1' in direct_url(village(1),'1/1')
    assert 'KhataNo=0' in direct_url(village(1),'0')
    with pytest.raises(ValueError):PortableConfig(workers=16).validate()


@pytest.mark.parametrize('config',[PortableConfig(record_timeout=float('inf')),PortableConfig(writer_timeout=float('nan')),PortableConfig(workers=1.5)])
def test_invalid_deadlines_cannot_disable_supervision(config):
    with pytest.raises(ValueError):config.validate()


def test_launcher_opens_only_after_progress_is_ready(monkeypatch):
    import launcher
    from io import BytesIO
    events=[]
    def response(*args,**kwargs):
        events.append('probe')
        if events.count('probe')==1:raise OSError('Starting')
        return BytesIO(b'{"session":null,"workers":[]}')
    monkeypatch.setattr(launcher,'urlopen',response)
    monkeypatch.setattr(launcher.time,'sleep',lambda seconds:None)
    monkeypatch.setattr(launcher.webbrowser,'open',lambda url:events.append('opened'))
    assert launcher.open_when_ready('http://127.0.0.1:8000',1)
    assert events==['probe','probe','opened']


def test_unicode_display_identity_and_wire_value_are_separate():
    state=session(1);d=Dispatcher(state)
    d.register(village(0),[{'text':'1458/927(\u0b15)','value':'1458/927(xD)'}],lambda _:False)
    task=d.next('1')
    assert task['khata']=='1458/927(\u0b15)' and task['request_value']=='1458/927(xD)'
    assert task['key'].endswith('1458/927(\u0b15)')


def test_checkpoint_delta_preserves_unmodified_tasks(tmp_path):
    store=JsonStore(tmp_path);state=session(1);d=Dispatcher(state)
    d.register(village(0),['1','2'],lambda _:False);store.checkpoint(copy.deepcopy(state))
    key=next(iter(state['tasks']));task=dict(state['tasks'][key]);task['status']='done'
    store.checkpoint_delta({'id':state['id'],'changes':{'revision':1},'tasks':{key:task}})
    recovered=JsonStore(tmp_path).load_session(state['id'])
    assert len(recovered['tasks'])==2 and recovered['tasks'][key]['status']=='done'


def test_allocation_splices_are_small_and_reversible():
    from src.portable_store import allocation_patch,apply_allocations,encode
    before=[str(i) for i in range(8531)]
    patch=allocation_patch(before,before[1:])
    assert len(encode(patch))<100
    for after in [[],before[1:],before[:-100],before+['tail'],['new']+before[10:],list(reversed(before))]:
        state={'allocations':{'1':before.copy()}}
        apply_allocations(state,{'1':allocation_patch(before,after)})
        assert state['allocations']['1']==after


def test_journal_compaction_and_old_journal_crash_recovery(tmp_path):
    from src.portable_store import encode
    store=JsonStore(tmp_path);state=session(1,1);d=Dispatcher(state)
    d.register(village(0),[str(i) for i in range(200)],lambda _:False)
    store.checkpoint(copy.deepcopy(state))
    old_events=[{'full':copy.deepcopy(state)}]
    for revision in range(1,151):
        key=state['allocations']['1'].pop(0)
        task=dict(state['tasks'][key]);task['status']='done'
        payload={'id':state['id'],'changes':{'revision':revision},'tasks':{key:task},'allocation_changes':{'1':{'offset':0,'remove':1,'add':[]}}}
        store.checkpoint_delta(payload)
        old_events.append({k:v for k,v in payload.items() if k!='id'})
    journal=tmp_path/'sessions'/state['id']/'journal.jsonl'
    assert len(journal.read_text(encoding='utf-8').splitlines())==51
    # Crash after snapshot replacement but before journal replacement.
    journal.write_bytes(b''.join(encode(event)+b'\n' for event in old_events))
    restored=JsonStore(tmp_path).load_session(state['id'])
    assert restored['revision']==150 and len(restored['allocations']['1'])==50
    assert sum(t['status']=='done' for t in restored['tasks'].values())==150


def test_equal_revision_old_full_cannot_override_new_snapshot(tmp_path):
    from src.portable_store import atomic_json
    store=JsonStore(tmp_path);state=session(1);store.checkpoint(copy.deepcopy(state))
    newer=copy.deepcopy(state);newer['export']={'path':'new-export'}
    atomic_json(tmp_path/'sessions'/state['id']/'state.json',newer)
    restored=JsonStore(tmp_path).load_session(state['id'])
    assert restored['export']==newer['export']


def test_export_natural_order_zero_plots_and_locked_file(tmp_path,monkeypatch):
    from openpyxl import load_workbook
    state=session(1);d=Dispatcher(state);v=village(0);d.register(v,['10','2','1/1'],lambda _:False)
    latest={}
    for task in state['tasks'].values():
        task['status']='done';latest[task['key']]=make_record(v,task['khata'],{'tenant':'=bad','plots':[]},state['id'])
    result=export_session(tmp_path,state,latest)
    w=load_workbook(result['path'],read_only=True);rows=list(w['RoR Data'].values)
    assert [r[6] for r in rows[1:]]==['1/1','2','10']
    assert all(r[8]=="'=bad" for r in rows[1:])
    assert 'Unresolved' in w.sheetnames;w.close()
    monkeypatch.setattr('src.portable_export.os.replace',lambda *_: (_ for _ in ()).throw(PermissionError('locked')))
    with pytest.raises(PermissionError):export_session(tmp_path,state,latest)
    assert all(t['status']=='done' for t in state['tasks'].values())


def test_legacy_import_preserves_unverified_history_without_fresh_reuse(tmp_path):
    import hashlib
    import json
    import sqlite3
    from types import SimpleNamespace
    from src.portable_migration import import_sqlite
    from src.portable_store import record_key
    source=tmp_path/'legacy.db'
    c=sqlite3.connect(source)
    c.executescript('''
        CREATE TABLE tahasils(id INTEGER,dropdown_value TEXT);
        CREATE TABLE villages(id INTEGER,dropdown_value TEXT);
        CREATE TABLE khatiyans(id INTEGER,option_value TEXT,option_text TEXT,scraped_date TEXT);
        CREATE TABLE ror_records(id INTEGER,khatiyan_id INTEGER,village_id INTEGER,tahasil_id INTEGER,khatiyan_text TEXT,raw_json TEXT,scraped_at TEXT);
        CREATE TABLE plot_records(id INTEGER,ror_record_id INTEGER,plot_number TEXT,kisam TEXT,kisam_details TEXT,area TEXT,remarks TEXT);
        INSERT INTO tahasils VALUES(1,'1'); INSERT INTO villages VALUES(1,'1');
        INSERT INTO khatiyans VALUES(1,'1','1','2026-10-01T00:00:00+00:00'),(2,'2','2','2026-10-01T00:00:00+00:00');
        INSERT INTO plot_records VALUES(1,1,'10','','','1.00','');
    ''')
    v={'district_code':'6','tahasil_code':'1','village_code':'1','district_name':'District','tahasil_name':'Tahasil','village_name':'Village'}
    actual={'district':'District','tahasil':'Tahasil','village':'Village','khata':'1'}
    c.executemany('INSERT INTO ror_records VALUES(?,?,?,?,?,?,?)',[(1,1,1,1,'1',json.dumps({'displayed_identity':actual}),'2026-10-01T00:00:00+00:00'),(2,2,1,1,'2','{}','2026-10-01T00:00:00+00:00')])
    c.commit();c.close()
    checksum=hashlib.sha256(source.read_bytes()).hexdigest()
    store=JsonStore(tmp_path/'json');catalog=SimpleNamespace(by_key={'6/1/1':v})
    report=import_sqlite(store,source,catalog)
    assert report['records']==2 and report['plots']==1
    assert report['identity_verified']==1 and report['requires_identity_refresh']==1
    assert store.fresh(record_key(v,'1'),'2026-10-02T00:00:00+00:00')
    assert not store.fresh(record_key(v,'2'),'2026-10-02T00:00:00+00:00')
    assert store.latest[record_key(v,'2')]['data']['displayed_identity']=={}
    assert store.latest[record_key(v,'2')]['fetched_at']=='2026-10-01T00:00:00+00:00'
    import_sqlite(store,source,catalog)
    assert len(store.versions)==2
    assert hashlib.sha256(source.read_bytes()).hexdigest()==checksum


def test_junk_plot_rows_removed_and_empty_khata_kept(tmp_path):
    from openpyxl import load_workbook
    from src.portable_controller import PortableConfig
    from src.portable_store import record_key
    from src.ror_parser import is_junk_plot_row, parse_ror

    cfg = PortableConfig(workers=10)
    cfg.validate()
    assert cfg.xml_timeout == 60
    assert cfg.recycle_after == 0
    assert cfg.error_pause_seconds == 30.0

    assert is_junk_plot_row(['6 plots', '', '', '6', '7500'])
    assert is_junk_plot_row(['1 plot', None, None, '0', '0500'])
    assert is_junk_plot_row(['7', '8', '9', '1', '0'])
    assert not is_junk_plot_row(['7', 'ସଡକ', 'ପକ୍କା ସଡକ', '0', '8200'])

    html = (
        '<span id="gvfront_ctl02_lblName">Tenant</span>'
        '<table>'
        '<tr><th>Plot</th><th>Kisam</th><th>Kisam details</th><th>Area</th><th>Remarks</th></tr>'
        '<tr><td>7</td><td>8</td><td>9</td><td>1</td><td>0</td></tr>'
        '<tr><td>66</td><td>ସଡକ</td><td>ପକ୍କା ସଡକ</td><td>0</td><td>8200</td></tr>'
        '<tr><td>1 plot</td><td></td><td></td><td>0</td><td>8200</td></tr>'
        '</table>'
    )
    parsed = parse_ror(html)
    assert parsed['plots'] == [['66', 'ସଡକ', 'ପକ୍କା ସଡକ', '0', '8200']]

    # Legacy saved records containing junk rows must export cleanly and keep blank row for empty khatas.
    v = village(0)
    state = session(1)
    d = Dispatcher(state)
    d.register(v, ['1', '14'], lambda _: False)
    latest = {}
    state['tasks'][record_key(v, '1')]['status'] = 'done'
    state['tasks'][record_key(v, '14')]['status'] = 'done'
    latest[record_key(v, '1')] = make_record(v, '1', {
        'plots': [['6 plots', '', '', '6', '7500'], ['7', '8', '9', '1', '0'], ['66', 'ସଡକ', '', '0', '8200']],
    }, state['id'])
    latest[record_key(v, '14')] = make_record(v, '14', {
        'plots': [['7', '8', '9', '1', '0']],
    }, state['id'])
    result = export_session(tmp_path, state, latest)
    assert result['rows'] == 2
    wb = load_workbook(result['path'], read_only=True)
    try:
        rows = list(wb['RoR Data'].iter_rows(values_only=True))
        header = rows[0]
        pi = header.index('Plot')
        assert [r[pi] for r in rows[1:]] == ['66', None]
    finally:
        wb.close()
