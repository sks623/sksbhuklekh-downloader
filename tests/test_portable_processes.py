import asyncio
import os
import time
import pytest
from src.portable_processes import ProcessClient,browser_child,writer_child
from src.portable_controller import PortableController,PortableConfig
from src.portable_store import JsonStore


def fake_browser(commands,replies,gate):
    gate.wait()
    while True:
        ident,op,payload=commands.get()
        if op=='close':replies.put((ident,True,None));return
        if op=='start':replies.put((ident,True,True));continue
        if op=='fetch':
            khata=payload['khata'].strip()
            if khata=='hang':
                while True:time.sleep(1)
            if khata=='missing':replies.put((ident,False,'Record unavailable'));continue
            replies.put((ident,True,{'tenant':'Test','plots':[],'pid':os.getpid(),'displayed_identity':{'khata':khata}}))
        elif op=='discover':replies.put((ident,True,['1']))


def hung_writer(commands,replies,gate,root):
    gate.wait()
    ident,_,_=commands.get()
    while True:time.sleep(1)


def saving_hangs(commands,replies,gate,root):
    gate.wait();store=JsonStore(root)
    while True:
        ident,op,payload=commands.get()
        if op=='save':
            while True:time.sleep(1)
        if op=='open':result={'latest':store.latest,'sessions':[]}
        elif op=='checkpoint':store.checkpoint(payload);result=True
        elif op=='delta':store.checkpoint_delta(payload);result=True
        elif op=='manifest':store.manifest(*payload);result=True
        else:result=None
        replies.put((ident,True,result))


def export_locked(commands,replies,gate,root):
    from pathlib import Path
    gate.wait();store=JsonStore(root)
    while True:
        ident,op,payload=commands.get()
        try:
            if op=='open':result={'latest':store.latest,'sessions':store.sessions()}
            elif op=='save':store.save_records(payload);result=True
            elif op=='checkpoint':store.checkpoint(payload);result=True
            elif op=='delta':store.checkpoint_delta(payload);result=True
            elif op=='manifest':store.manifest(*payload);result=True
            elif op=='load':result=store.load_session(payload)
            elif op=='export':
                if not (Path(root)/'unlock_export').exists():raise PermissionError('Workbook locked')
                from src.portable_export import export_session
                result=export_session(root,payload,store.latest)
            else:raise ValueError(op)
            replies.put((ident,True,result))
        except Exception as exc:replies.put((ident,False,str(exc)))


def all_errors(commands,replies,gate,logpath):
    gate.wait()
    while True:
        ident,op,payload=commands.get()
        if op=='close':replies.put((ident,True,None));return
        if op=='start':replies.put((ident,True,True));continue
        if op=='fetch':
            if payload['village']['village_code']=='156':
                with open(logpath,'a') as h:h.write('health\n')
            replies.put((ident,False,'Portal unavailable'))


def make_village(n):
    return {'district_code':'6','district_name':'District','tahasil_code':'3','tahasil_name':'Tahasil','village_code':str(n),'village_name':'Village '+str(n)}


@pytest.mark.asyncio
async def test_process_deadline_and_tree_termination():
    client=ProcessClient(hung_writer,'unused')
    start=time.monotonic()
    try:
        with pytest.raises(asyncio.TimeoutError):await client.call('open',timeout=.2)
    finally:client.kill()
    assert time.monotonic()-start<3 and not client.process.is_alive()


@pytest.mark.asyncio
async def test_controller_streams_retries_recycles_and_resumes(tmp_path):
    launched=[]
    def factory(target,*args):
        client=ProcessClient(fake_browser if target is browser_child else target,*args)
        if target is browser_child:launched.append(client)
        return client
    def discover(village,timeout):
        if village['village_code']!='0':time.sleep(1.5)
        return ['1','2','missing'] if village['village_code']=='0' else ['1','2']
    ctl=PortableController(tmp_path,factory,discover)
    await ctl.open()
    try:
        await ctl.start([make_village(i) for i in range(5)],PortableConfig(workers=2,recycle_after=1,record_timeout=1,error_pause_seconds=0))
        observed_streaming=False
        deadline=time.monotonic()+40
        while not ctl.runner.done() and time.monotonic()<deadline:
            p=ctl.progress()
            if p['metrics']['saved'] and p['metrics']['provisional']:observed_streaming=True
            await asyncio.sleep(.05)
        assert ctl.runner.done(),ctl.progress()
        assert observed_streaming
        assert ctl.session['status']=='completed_with_unresolved',ctl.progress()
        assert ctl.dispatcher.metrics()['saved']==10
        missing=next(t for t in ctl.session['tasks'].values() if t['khata']=='missing')
        assert missing['attempts']==3 and missing['status']=='unresolved'
        assert len(launched)>=10
        assert ctl.session['export']['path']
        sid=ctl.session['id']
    finally:await ctl.close()
    recovered=JsonStore(tmp_path).load_session(sid)
    assert recovered['stage']=='balanced' and recovered['transition_count']==1
    assert sum(t['status']=='done' for t in recovered['tasks'].values())==10


@pytest.mark.asyncio
async def test_hung_record_does_not_block_healthy_lane(tmp_path):
    def factory(target,*args):return ProcessClient(fake_browser if target is browser_child else target,*args)
    def discover(village,timeout):return ['hang','1','2']
    ctl=PortableController(tmp_path,factory,discover);await ctl.open()
    try:
        await ctl.start([make_village(0)],PortableConfig(workers=2,record_timeout=.3,error_pause_seconds=0))
        await asyncio.wait_for(ctl.runner,25)
        assert ctl.dispatcher.metrics()['saved']==2
        assert ctl.dispatcher.metrics()['unresolved']==1
        assert ctl.session['status']=='completed_with_unresolved'
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_writer_hang_pauses_without_consuming_record_retry_budget(tmp_path):
    def factory(target,*args):
        substitute=fake_browser if target is browser_child else saving_hangs
        return ProcessClient(substitute,*args)
    ctl=PortableController(tmp_path,factory,lambda v,t:['1']);await ctl.open()
    try:
        await ctl.start([make_village(0)],PortableConfig(workers=1,writer_timeout=.5))
        await asyncio.wait_for(ctl.runner,15)
        assert ctl.session['status']=='paused'
        assert ctl.dispatcher.metrics()['saved']==0
        assert ctl.dispatcher.metrics()['unresolved']==0
        assert next(iter(ctl.session['tasks'].values()))['attempts']==0
        assert 'Storage' in ctl.session['reason']
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_pause_then_resume_same_session(tmp_path):
    def factory(target,*args):return ProcessClient(fake_browser if target is browser_child else target,*args)
    ctl=PortableController(tmp_path,factory,lambda v,t:['hang','1','2']);await ctl.open()
    try:
        sid=await ctl.start([make_village(0)],PortableConfig(workers=2,record_timeout=.3,error_pause_seconds=0))
        await asyncio.sleep(.5)
        ctl.request_stop(True)
        await asyncio.wait_for(ctl.runner,15)
        assessment=ctl.session['assessment_at']
        await ctl.resume(sid)
        await asyncio.wait_for(ctl.runner,25)
        assert ctl.session['id']==sid and ctl.session['assessment_at']==assessment
        assert ctl.dispatcher.metrics()['saved']==2
        assert len(ctl.latest)==2
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_portal_outage_three_checks_then_pause(tmp_path):
    log=tmp_path/'health.txt'
    def factory(target,*args):
        return ProcessClient(all_errors,str(log)) if target is browser_child else ProcessClient(target,*args)
    ctl=PortableController(tmp_path,factory,lambda v,t:['bad1','bad2','bad3','bad4']);await ctl.open()
    try:
        await ctl.start([make_village(0)],PortableConfig(workers=2,health_backoff=.01,health_timeout=1,error_pause_seconds=0))
        await asyncio.wait_for(ctl.runner,25)
        assert ctl.session['status']=='paused' and 'three health checks' in ctl.session['reason']
        assert log.read_text().splitlines()==['health']*3
        assert ctl.dispatcher.metrics()['remaining']==4
        assert ctl.dispatcher.metrics()['unresolved']==0
        assert all(t['attempts']<3 for t in ctl.session['tasks'].values())
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_repeated_user_pause_does_not_exhaust_record_attempts(tmp_path):
    def factory(target,*args):return ProcessClient(fake_browser if target is browser_child else target,*args)
    ctl=PortableController(tmp_path,factory,lambda v,t:['hang']);await ctl.open()
    try:
        sid=await ctl.start([make_village(0)],PortableConfig(workers=1,record_timeout=30,close_timeout=.2))
        for cycle in range(3):
            if cycle:await ctl.resume(sid)
            deadline=time.monotonic()+10
            while time.monotonic()<deadline and not any(row['phase']=='fetching' for row in ctl.lanes.values()):await asyncio.sleep(.02)
            assert any(row['phase']=='fetching' for row in ctl.lanes.values())
            ctl.request_stop(True)
            await asyncio.wait_for(ctl.runner,10)
            task=next(iter(ctl.session['tasks'].values()))
            assert task['status']=='deferred' and task['attempts']==0
            assert ctl.dispatcher.metrics()['remaining']==1 and ctl.dispatcher.metrics()['unresolved']==0
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_concurrent_start_requests_create_only_one_run(tmp_path):
    def factory(target,*args):return ProcessClient(fake_browser if target is browser_child else target,*args)
    ctl=PortableController(tmp_path,factory,lambda v,t:['hang']);await ctl.open()
    try:
        requests=await asyncio.gather(*[ctl.start([make_village(0)],PortableConfig(workers=1,close_timeout=.2)) for _ in range(2)],return_exceptions=True)
        ids=[result for result in requests if isinstance(result,str)]
        assert len(ids)==1 and ctl.session['id']==ids[0]
        assert sum(isinstance(result,ValueError) for result in requests)==1
        ctl.request_stop(True);await asyncio.wait_for(ctl.runner,10)
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_locked_export_keeps_run_complete_and_writer_usable(tmp_path):
    launched=[]
    def factory(target,*args):
        if target is browser_child:launched.append(True);target=fake_browser
        elif target is writer_child:target=export_locked
        return ProcessClient(target,*args)
    ctl=PortableController(tmp_path,factory,lambda v,t:['1']);await ctl.open()
    try:
        await ctl.start([make_village(0)],PortableConfig(workers=1))
        await asyncio.wait_for(ctl.runner,20)
        assert ctl.session['status']=='completed' and ctl.dispatcher.metrics()['saved']==1
        assert ctl.session['export']['error'] and ctl.writer.process.is_alive()
        (tmp_path/'unlock_export').touch()
        state=await ctl.writer.call('load',ctl.session['id'])
        result=await ctl.writer.call('export',state)
        assert result['rows']==1 and len(launched)==1
    finally:await ctl.close()


@pytest.mark.asyncio
async def test_discover_first_no_recycle_and_isolated_error_pause(tmp_path):
    launched = []
    def factory(target, *args):
        client = ProcessClient(fake_browser if target is browser_child else target, *args)
        if target is browser_child:
            launched.append(client)
        return client
    def discover(village, timeout):
        return ['1', '2', '3'] if village['village_code'] == '0' else ['4', '5', '6']
    ctl = PortableController(tmp_path, factory, discover)
    await ctl.open()
    try:
        await ctl.start(
            [make_village(0), make_village(1)],
            PortableConfig(workers=2, recycle_after=0, error_pause_seconds=0.5, discover_first=True, reuse_saved_forever=True),
        )
        await asyncio.wait_for(ctl.runner, 25)
        assert ctl.session['status'] == 'completed'
        assert ctl.dispatcher.metrics()['saved'] == 6
        assert ctl.session['stage'] == 'balanced'
        # With recycle_after=0 and no errors, exactly 1 browser per worker is launched (2 total).
        assert len(launched) == 2
    finally:
        await ctl.close()


def _flaky_browser(commands, replies, gate):
    """Fake browser: fails 'bad1' and 'bad2' consecutively, succeeds on everything else, supports reset_page."""
    gate.wait()
    while True:
        ident, op, payload = commands.get()
        if op == 'close':
            replies.put((ident, True, None)); return
        if op in ('start', 'reset_page'):
            replies.put((ident, True, True))
        elif op == 'fetch':
            khata = payload['khata']
            if khata in ('bad1', 'bad2', 'bad3'):
                replies.put((ident, False, f'PortalError: synthetic error on {khata}'))
            else:
                replies.put((ident, True, {'tenant': 'Test', 'plots': [['1', 'K', '', '1', '0']], 'request_value': khata}))
        else:
            replies.put((ident, False, f'Unknown op: {op}'))


@pytest.mark.asyncio
async def test_first_error_resets_tab_second_restarts_browser_only_for_that_worker_and_async_save(tmp_path):
    launched = []
    def factory(target, *args):
        client = ProcessClient(_flaky_browser if target is browser_child else target, *args)
        if target is browser_child:
            launched.append(client)
        return client
    ctl = PortableController(tmp_path, factory, lambda v, t: ['ok1', 'bad1', 'bad2', 'ok2', 'ok3'])
    await ctl.open()
    try:
        cfg = PortableConfig(
            workers=1,
            recycle_after=0,
            error_pause_seconds=0.0,
            adaptive_backoff=False,
            restart_browser_on_error=2,
            restart_on_retry=False,
            first_attempt_timeout=15.0,
            async_save_queue=True,
            discover_first=True,
            discovery_headstart_seconds=6.0,
        )
        cfg.validate()
        await ctl.start([make_village(0)], cfg)
        await asyncio.wait_for(ctl.runner, 25)
        lane = ctl.lanes['1']
        assert ctl.dispatcher.metrics()['saved'] == 3
        assert lane['tab_resets'] >= 1
        assert lane['restarts'] >= 1
        # Async save queue must drain and reconcile every record durably.
        assert len(ctl.latest) == 3
    finally:
        await ctl.close()
