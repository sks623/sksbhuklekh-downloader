"""Responsive coordinator: two-stage dispatch, durable state and killable lanes."""
import asyncio
import copy
import math
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from src.catalog import Catalog,fetch_khatas
from src.dispatcher import Dispatcher
from src.portable_store import FolderLock, date, make_record, now, village_key,record_key,allocation_patch,apply_allocations
from src.portable_processes import ProcessClient, browser_child, shared_browser_child, writer_child, discovery_child


def serialized_control(operation):
    @wraps(operation)
    async def controlled(self,*args,**kwargs):
        async with self.control_lock:
            return await operation(self,*args,**kwargs)
    return controlled


@dataclass
class PortableConfig:
    workers: int = 7
    xml_timeout: float = 60
    launch_timeout: float = 20
    record_timeout: float = 30
    first_attempt_timeout: float = 0.0
    fallback_timeout: float = 180
    close_timeout: float = 5
    writer_timeout: float = 10
    recycle_after: int = 0
    health_backoff: float = 15
    health_timeout: float = 15
    error_pause_seconds: float = 30.0
    adaptive_backoff: bool = False
    restart_browser_on_error: int = 1
    restart_on_retry: bool = True
    async_save_queue: bool = False
    discovery_lanes: int = 10
    discover_first: bool = False
    discovery_headstart_seconds: float = 0.0
    tabs_per_browser: int = 1
    reuse_saved_forever: bool = False
    batch_persist_seconds: float = 0.0
    batch_persist_tasks: int = 1

    experimental_workers: int = 0

    def validate(self):
        if self.experimental_workers not in (0, 1):
            raise ValueError('Experimental workers must be enabled or disabled')
        limit = 20 if self.experimental_workers else 15
        if type(self.workers) is not int or not 1 <= self.workers <= limit:
            raise ValueError(f'Worker count must be an integer between 1 and {limit}')
        if type(self.recycle_after) is not int or self.recycle_after < 0:
            raise ValueError('Recycle count must be a non-negative integer (0 disables recycling)')
        if not math.isfinite(self.error_pause_seconds) or self.error_pause_seconds < 0:
            raise ValueError('Error pause must be finite and non-negative')
        if not math.isfinite(self.first_attempt_timeout) or self.first_attempt_timeout < 0:
            raise ValueError('First attempt timeout must be finite and non-negative')
        if type(self.restart_browser_on_error) is not int or self.restart_browser_on_error < 1:
            raise ValueError('restart_browser_on_error must be an integer >= 1')
        if type(self.discovery_lanes) is not int or not 1 <= self.discovery_lanes <= 20:
            raise ValueError('Discovery lanes must be an integer between 1 and 20')
        if not math.isfinite(self.discovery_headstart_seconds) or self.discovery_headstart_seconds < 0:
            raise ValueError('Discovery headstart must be finite and non-negative')
        if type(self.tabs_per_browser) is not int or not 1 <= self.tabs_per_browser <= 10:
            raise ValueError('tabs_per_browser must be an integer between 1 and 10')
        if not math.isfinite(self.batch_persist_seconds) or self.batch_persist_seconds < 0:
            raise ValueError('Batch persist interval must be finite and non-negative')
        if type(self.batch_persist_tasks) is not int or self.batch_persist_tasks < 1:
            raise ValueError('Batch persist task count must be at least 1')
        non_deadline = {'experimental_workers', 'workers', 'recycle_after', 'error_pause_seconds',
                        'first_attempt_timeout', 'adaptive_backoff', 'restart_browser_on_error',
                        'restart_on_retry', 'async_save_queue', 'discovery_lanes', 'discover_first',
                        'discovery_headstart_seconds', 'tabs_per_browser', 'reuse_saved_forever',
                        'batch_persist_seconds', 'batch_persist_tasks'}
        deadlines = {key: value for key, value in asdict(self).items() if key not in non_deadline}
        if any(not math.isfinite(value) or value <= 0 for value in deadlines.values()):
            raise ValueError('Deadlines must be finite and positive')


class PortableController:
    def __init__(self, root, process_factory=ProcessClient, discover=fetch_khatas):
        self.root = Path(root)
        self.factory, self.discover = process_factory, discover
        self.lock = FolderLock(root)
        self.writer = None
        self.latest, self.session, self.dispatcher = {}, None, None
        self.runner = None
        self.clients, self.lanes = {}, {}
        self.shared_pools = {}
        self.shared_pool_locks = {}
        self.save_queue = None
        self.checkpoint_lock = asyncio.Lock()
        self.control_lock = asyncio.Lock()
        self.browser_slots = None
        self.health_lock = asyncio.Lock()
        self.failures = []
        self.closed = False
        self.error = ''
        self.borrowers = 0
        self.previous_checkpoint = None
        self.last_persist = 0.0
        self.pending_persist = 0
        self.render_default_export = True
        self.cached_discovery = {}
        self.prepare_browser = None

    async def open(self):
        self.lock.acquire()
        try:
            self.writer = self.factory(writer_child, str(self.root))
            result = await self.writer.call('open', timeout=30)
            self.latest = result['latest']
        except Exception:
            if self.writer: self.writer.kill()
            self.lock.release()
            raise

    def log(self, text, level='INFO', lane=None):
        if self.session:
            self.session['logs'].append({'at':now(),'message':text,'level':level,'worker':lane})
            self.session['logs'] = self.session['logs'][-200:]

    async def persist(self):
        async with self.checkpoint_lock:
            self.session['revision'] += 1
            previous=self.previous_checkpoint
            if previous is None:
                operation='checkpoint'
                snapshot=copy.deepcopy(self.session)
            else:
                operation='delta'
                snapshot={'id':self.session['id'],
                          'changes':{k:copy.deepcopy(v) for k,v in self.session.items() if k not in ('tasks','allocations') and previous.get(k)!=v},
                          'tasks':{k:dict(v) for k,v in self.session['tasks'].items() if previous['tasks'].get(k)!=v},
                          'allocation_changes':{lane:allocation_patch(previous.get('allocations',{}).get(lane,[]),queue) for lane,queue in self.session['allocations'].items() if previous.get('allocations',{}).get(lane)!=queue}}
            try:
                await self.writer.call(operation, snapshot, timeout=self.session['config']['writer_timeout'])
                self.last_persist = time.monotonic()
                self.pending_persist = 0
                if operation=='checkpoint':self.previous_checkpoint=snapshot
                else:
                    previous.update(snapshot['changes']);previous['tasks'].update(snapshot['tasks'])
                    apply_allocations(previous,snapshot['allocation_changes'])
            except Exception as exc:
                self.session.update(status='paused', reason=f'Storage failure: {exc}')
                self.error = self.session['reason']
                self.writer.kill()
                raise

    async def maybe_persist(self, force=False):
        cfg = self.session['config']
        interval = float(cfg.get('batch_persist_seconds', 0.0) or 0.0)
        threshold = max(1, int(cfg.get('batch_persist_tasks', 1) or 1))
        self.pending_persist += 1
        if force or interval <= 0 or self.pending_persist >= threshold or (time.monotonic() - self.last_persist) >= interval:
            await self.persist()

    @serialized_control
    async def start(self, villages, config=None):
        if self.runner and not self.runner.done(): raise ValueError('Pause or stop the current session first')
        config = config or PortableConfig(); config.validate()
        if not self.writer.process.is_alive():
            self.writer=self.factory(writer_child,str(self.root))
            self.latest=(await self.writer.call('open',timeout=config.writer_timeout))['latest']
        self.error=''
        sid = uuid.uuid4().hex
        self.session = {'schema_version':1,'id':sid,'created_at':now(),'assessment_at':now(),'status':'running','reason':'',
                        'stage':'discovery','transition_count':0,'config':asdict(config),'revision':0,'tasks':{},'logs':[],
                        'villages':{village_key(v): {'village':v,'status':'pending','error':''} for v in villages},'export':None}
        self.dispatcher = Dispatcher(self.session)
        self.previous_checkpoint=None
        await self.persist()
        self._run()
        return self.session['id']

    def _run(self):
        self.clients, self.lanes, self.failures = {}, {}, []
        self.browser_slots = asyncio.Semaphore(self.session['config']['workers'])
        self.runner = asyncio.create_task(self._supervise())

    @serialized_control
    async def resume(self, sid, retry_unresolved=False):
        if self.runner and not self.runner.done(): raise ValueError('Current session is still settling')
        # Restarting a dead writer reconstructs committed records from JSON.
        if not self.writer.process.is_alive():
            self.writer = self.factory(writer_child, str(self.root))
            self.latest = (await self.writer.call('open', timeout=30))['latest']
        state = await self.writer.call('load', sid)
        if state['status'] in ('completed','completed_with_unresolved') and not retry_unresolved:
            raise ValueError('This session is complete; use Retry unresolved or New Session')
        self.session = state
        self.error=''
        self.previous_checkpoint=None
        self.session.update(status='running', reason='')
        self.session['disabled_workers']=[]
        for task in state['tasks'].values():
            record = self.latest.get(task['key'])
            if record and record['session_id'] == sid:
                task['status'] = 'done'
            elif task['status'] in ('inflight','saving'):
                task['status'] = 'deferred' if task['attempts'] else 'pending'
            elif task['status']=='reused' and not self._fresh(task['key']):
                task['status']='pending'
            if retry_unresolved and task['status'] == 'unresolved':
                task.update(status='deferred',attempts=0,error='')
            if task['status'] == 'deferred' and task['attempts'] >= 3: task['status']='unresolved'
            task['token'] = None
        for village in state['villages'].values():
            if village['status']=='discovering' or (retry_unresolved and village['status']=='unresolved'):
                village['status']='pending'
        if any(v['status']=='pending' for v in state['villages'].values()) and state['stage']=='balanced':
            state['stage']='discovery'
        self.dispatcher = Dispatcher(state)
        if state['stage']=='balanced': self.dispatcher.balance()
        else:
            # Restore remaining village ownership rather than split it on resume.
            self.dispatcher.assign_villages()
        await self.persist()
        self._run()
        return sid

    def request_stop(self, paused=False, reason=''):
        if self.session and self.session['status']=='running':
            self.session.update(status='paused' if paused else 'stopped',reason=reason or ('User paused' if paused else 'User stopped'))
        return self.progress()

    async def _new_browser(self, lane):
        if self.prepare_browser:
            await self.prepare_browser()
        while self.borrowers:
            if self.session['status']!='running': raise asyncio.CancelledError()
            await asyncio.sleep(.05)
        await self.browser_slots.acquire()
        try: client = self.factory(browser_child)
        except BaseException:
            self.browser_slots.release()
            raise
        self.clients[lane] = client
        await client.call('start',timeout=self.session['config']['launch_timeout'])
        return client

    async def _discard(self, lane):
        client = self.clients.pop(lane,None)
        if client:
            try: await client.close(timeout=self.session['config']['close_timeout'])
            finally: self.browser_slots.release()

    async def _borrow_slot(self):
        # Persistent idle sessions also count towards the browser cap.
        self.borrowers += 1
        try:
            deadline=time.monotonic()+self.session['config']['fallback_timeout']
            while self.browser_slots.locked():
                for lane,row in list(self.lanes.items()):
                    if row['phase'] in ('waiting','ready','finished') and lane in self.clients:
                        await self._discard(lane)
                        break
                if time.monotonic()>deadline: raise TimeoutError('Browser slot wait exceeded deadline')
                await asyncio.sleep(.05)
            await self.browser_slots.acquire()
        finally: self.borrowers -= 1

    async def _discover_villages(self):
        queue = asyncio.Queue()
        for item in self.session['villages'].values():
            if item['status']=='pending': queue.put_nowait(item['village'])
        async def discover_lane():
            service=self.factory(discovery_child) if self.discover is fetch_khatas and not queue.empty() else None
            try:
                while not queue.empty() and self.session['status']=='running':
                    village = queue.get_nowait(); key = village_key(village)
                    self.session['villages'][key]['status']='discovering'
                    cached = self.cached_discovery.get(key)
                    if cached and all(self._fresh(record_key(village, row['text'])) for row in cached):
                        self.dispatcher.register(village, cached, self._fresh)
                        await self.persist()
                        continue
                    khatas, error = None, ''
                    for attempt in range(3):
                        started_xml = time.monotonic()
                        try:
                            # stdlib request has a socket deadline; outer deadline also bounds coordinator waiting.
                            xml_timeout = self.session['config']['xml_timeout']
                            khatas = await service.call('xml',{'village':village,'timeout':xml_timeout},timeout=xml_timeout+2) if service else await asyncio.wait_for(asyncio.to_thread(self.discover,village,xml_timeout),xml_timeout+2)
                            if khatas:
                                self.log(f"XML discovered {village['village_name']} ({key}): {len(khatas)} khatas in {time.monotonic()-started_xml:.1f}s")
                                break
                            error = 'Unexpected empty XML list'
                        except Exception as exc:
                            error=f"{exc} ({time.monotonic()-started_xml:.1f}s)"
                            if service:
                                service.kill()
                                service=self.factory(discovery_child)
                        if self.session['status']!='running': return
                        if attempt < 2:
                            await asyncio.sleep(1 if attempt == 0 else 3)
                    original_khatas=khatas
                    needs_mapping=False
                    if khatas:
                        mapped=[]
                        for raw in khatas:
                            saved=self.latest.get(record_key(village,raw),{})
                            wire=(saved.get('legacy_option_value') or saved.get('data',{}).get('request_value')) if saved.get('identity_verified',False) else None
                            if not raw.strip().isascii() and wire is None and not self._fresh(record_key(village,raw)):
                                needs_mapping=True
                            mapped.append({'text':raw,'value':wire or raw})
                        khatas=mapped
                    if (not khatas or needs_mapping) and self.session['status']=='running':
                        # Fallback borrows a configured browser slot; never creates an extra browser.
                        if self.prepare_browser:
                            await self.prepare_browser()
                        await self._borrow_slot()
                        try:
                            client = self.factory(browser_child)
                            try:
                                k_timeout_ms = int(min(self.session['config']['xml_timeout'], 60) * 1000)
                                khatas = await client.call('discover', {'village': village, 'timeout_ms': max(60000, k_timeout_ms)}, timeout=self.session['config']['fallback_timeout'])
                                if original_khatas and {k['text'].strip() for k in khatas}!={k.strip() for k in original_khatas}:
                                    raise ValueError('API and dropdown khata lists differ; rediscovery required')
                            except Exception as exc:
                                error=str(exc);khatas=None
                            finally: await client.close(timeout=self.session['config']['close_timeout'])
                        finally: self.browser_slots.release()
                    if self.session['status']!='running': return
                    if khatas is not None:
                        await self.writer.call('manifest',(village,khatas),timeout=self.session['config']['writer_timeout'])
                        self.dispatcher.register(village,khatas,self._fresh)
                        self.log(f"Discovered {village['village_name']} ({key}): {len(khatas)} khatas")
                    else:
                        self.dispatcher.discovery_failed(village,error)
                        self.log(f'Discovery unresolved: {key}: {error}','ERROR')
                    await self.persist()
            finally:
                if service: service.kill()
        lane_count = max(1, min(queue.qsize() or 1, int(self.session['config'].get('discovery_lanes', 10))))
        if self.discover is not fetch_khatas:
            lane_count = min(lane_count, 2)
        await asyncio.gather(*(discover_lane() for _ in range(lane_count)))
        self.dispatcher.finish_discovery()

    def _fresh(self,key):
        item = self.latest.get(key)
        if not item or not item.get('identity_verified', False):
            return False
        if self.session['config'].get('reuse_saved_forever', False):
            return True
        return bool(date(item.get('expires_at')) and date(self.session['assessment_at']) < date(item['expires_at']))

    async def _shared_pool(self, lane):
        tabs_per = max(1, int(self.session['config'].get('tabs_per_browser', 1) or 1))
        pool_id = (int(lane) - 1) // tabs_per
        lock = self.shared_pool_locks.setdefault(pool_id, asyncio.Lock())
        async with lock:
            client = self.shared_pools.get(pool_id)
            if client is not None and client.process.is_alive():
                return pool_id, client
            if client is not None:
                client.kill()
            if self.prepare_browser:
                await self.prepare_browser()
            client = self.factory(shared_browser_child)
            await client.call('start', timeout=self.session['config']['launch_timeout'])
            self.shared_pools[pool_id] = client
            return pool_id, client

    async def _close_shared_pools(self):
        for pool_id, client in list(self.shared_pools.items()):
            self.shared_pools.pop(pool_id, None)
            try:
                client.kill()
            except Exception:
                pass

    async def _save_pump(self):
        """Background writer draining completed records in batches so lanes never wait on fsync."""
        while True:
            first = await self.save_queue.get()
            batch = [first]
            while len(batch) < 50:
                try:
                    extra = self.save_queue.get_nowait()
                    batch.append(extra)
                except asyncio.QueueEmpty:
                    break
            items = [entry['item'] for entry in batch]
            save_start = time.monotonic()
            try:
                await self.writer.call('save', items, timeout=self.session['config']['writer_timeout'])
                elapsed = time.monotonic() - save_start
                per_item = elapsed / max(1, len(batch))
                for entry in batch:
                    task = entry['task']
                    item = entry['item']
                    row = self.lanes.get(entry['lane'])
                    if row is not None:
                        row['save_seconds'] += per_item
                        row['saved'] += 1
                    self.latest[task['key']] = item
                    task.update(status='done', error='', token=None)
                await self.maybe_persist()
            except Exception as exc:
                for entry in batch:
                    task = entry['task']
                    if task['status'] != 'done':
                        task['attempts'] = max(0, task['attempts'] - 1)
                        task.update(status='deferred', token=None, error=str(exc))
                self.request_stop(True, f'Storage write failed: {exc}')
                self.writer.kill()
                break
            finally:
                for _ in batch:
                    self.save_queue.task_done()

    async def _lane(self,lane):
        browser = None; successes = 0; launch_failures = 0
        transient_failures = 0
        consecutive_errors = 0
        use_dedicated = int(self.session['config'].get('tabs_per_browser', 1) or 1) <= 1
        shared_client = None
        self.lanes[lane] = {
            'phase':'waiting','saved':0,'restarts':0,'tab_resets':0,
            'error_pauses':0,'pause_seconds':0.0,'last_progress':now(),
            'current':None,'fetch_seconds':0.0,'save_seconds':0.0,
        }
        while self.session['status']=='running':
            self.dispatcher.retry_ready()
            task = self.dispatcher.next(lane)
            if task is None:
                if self.dispatcher.terminal(): break
                self.lanes[lane]['phase']='waiting'
                await asyncio.sleep(.05); continue
            row = self.lanes[lane]
            row.update(phase='starting',current={'village':task['village']['village_name'],'khata':task['khata'].strip()},last_progress=now())
            dispatched = False
            try:
                cfg = self.session['config']
                recycle_after = int(cfg.get('recycle_after', 0) or 0)
                restart_on_retry = bool(cfg.get('restart_on_retry', True))
                need_recycle = (recycle_after > 0 and successes >= recycle_after) or (restart_on_retry and task['attempts'] > 0)
                if use_dedicated:
                    if self.clients.get(lane) is not browser: browser = None
                    if browser is None or not browser.process.is_alive() or need_recycle:
                        if browser:
                            await self._discard(lane); row['restarts'] += 1
                        browser = await self._new_browser(lane); successes = 0
                        launch_failures = 0
                else:
                    if shared_client is None or not shared_client.process.is_alive() or need_recycle:
                        _, shared_client = await self._shared_pool(lane)
                        await shared_client.call('open_tab', {'tab_id': lane}, timeout=cfg['launch_timeout'])
                        successes = 0
                        launch_failures = 0
                token = uuid.uuid4().hex
                attempt_timeout = (
                    float(cfg['first_attempt_timeout'])
                    if float(cfg.get('first_attempt_timeout', 0.0) or 0.0) > 0 and task['attempts'] == 0
                    else float(cfg['record_timeout'])
                )
                task.update(token=token,attempts=task['attempts']+1,status='inflight',last_started=now())
                if float(cfg.get('batch_persist_seconds', 0.0) or 0.0) <= 0:
                    await self.persist()  # Persist attempt/ownership immediately when unbatched.
                row.update(phase='fetching',last_progress=now())
                dispatched = True
                fetch_start = time.monotonic()
                if use_dedicated:
                    data = await browser.call(
                        'fetch',
                        {'village':task['village'],'khata':task['khata'],'request_value':task.get('request_value'),
                         'timeout':attempt_timeout,'respect_retry_after':cfg.get('experimental_workers',False)},
                        timeout=attempt_timeout,
                    )
                else:
                    data = await shared_client.call(
                        'fetch_tab',
                        {'tab_id':lane,'village':task['village'],'khata':task['khata'],
                         'request_value':task.get('request_value'),'timeout':attempt_timeout,
                         'respect_retry_after':cfg.get('experimental_workers',False)},
                        timeout=attempt_timeout,
                    )
                row['fetch_seconds'] += time.monotonic() - fetch_start
                if task['token'] != token: continue
                task['status'] = 'saving'; row['phase'] = 'saving'
                item = make_record(task['village'], task['khata'], data, self.session['id'], version_id=token)
                if self.save_queue is not None:
                    await self.save_queue.put({'lane': lane, 'task': task, 'item': item})
                else:
                    save_start = time.monotonic()
                    await self.writer.call('save', [item], timeout=cfg['writer_timeout'])
                    row['save_seconds'] += time.monotonic() - save_start
                    self.latest[task['key']] = item
                    task.update(status='done', error='', token=None)
                    row['saved'] += 1
                    await self.maybe_persist()
                successes += 1
                row.update(last_progress=now(), phase='ready', current=None)
                self.failures = []
                transient_failures = 0
                consecutive_errors = 0
            except asyncio.CancelledError:
                if task['status'] not in ('done','reused'):
                    if task['status'] in ('inflight','saving') and self.session['status']!='running':
                        task['attempts']=max(0,task['attempts']-1)
                    task['status']='deferred'
                raise
            except Exception as exc:
                if task['status']=='done': raise
                if row['phase']=='saving' and self.save_queue is None:
                    task['attempts']=max(0,task['attempts']-1)
                    self.request_stop(True,f'Storage write failed: {exc}')
                    self.writer.kill()
                cfg = self.session['config']
                task.update(status='unresolved' if task['attempts']>=3 else 'deferred',error=str(exc),token=None)
                consecutive_errors += 1
                restart_threshold = int(cfg.get('restart_browser_on_error', 1) or 1)
                proc_dead = (
                    (use_dedicated and (browser is None or not browser.process.is_alive()))
                    or (not use_dedicated and (shared_client is None or not shared_client.process.is_alive()))
                )
                must_restart_browser = proc_dead or consecutive_errors >= restart_threshold
                self.log(f"{task['khata'].strip()}: {exc}",'WARNING',lane)
                if must_restart_browser:
                    # 2nd+ consecutive error (or dead process): close this worker's browser/tab and launch a fresh dedicated browser ONLY for this worker.
                    row.update(phase='restarting', restarts=row['restarts']+1, last_progress=now())
                    if use_dedicated:
                        await self._discard(lane); browser = None
                    elif shared_client is not None:
                        try:
                            if shared_client.process.is_alive():
                                await shared_client.call('close_tab', {'tab_id': lane}, timeout=cfg['close_timeout'])
                        except Exception:
                            pass
                        shared_client = None
                        use_dedicated = True  # Isolate the failing worker into its own fresh browser; siblings stay untouched!
                    successes = 0
                else:
                    # 1st error on a live browser: reset only the tab and keep sibling/browser alive.
                    row.update(phase='resetting_tab', tab_resets=row['tab_resets']+1, last_progress=now())
                    try:
                        if use_dedicated:
                            await browser.call('reset_page', timeout=cfg['close_timeout'])
                        else:
                            await shared_client.call('reset_tab', {'tab_id': lane}, timeout=cfg['close_timeout'])
                    except Exception:
                        if use_dedicated:
                            await self._discard(lane); browser = None
                        else:
                            shared_client = None
                            use_dedicated = True
                        row['restarts'] += 1
                        successes = 0
                if self.session['status']!='running': break
                if not dispatched:
                    launch_failures+=1
                    task['status']='pending'
                    self.session['allocations'][lane].insert(0,task['key'])
                    if launch_failures>=3:
                        disabled=self.session.setdefault('disabled_workers',[])
                        if lane not in disabled: disabled.append(lane)
                        for key in self.session['allocations'][lane]:
                            self.session['tasks'][key]['owner']=None
                        self.session['allocations'][lane]=[]
                        if self.session['stage']=='discovery':
                            self.session['ready_villages'].insert(0,village_key(task['village']))
                            self.dispatcher.assign_villages()
                        else:self.dispatcher.balance()
                        self.log(f'Worker {lane} disabled after three launch failures; other workers continue','ERROR',lane)
                        if len(disabled)>=cfg['workers']:
                            self.request_stop(True,'All browsers failed to launch after three attempts; work preserved')
                        await self.persist()
                        break
                    row['phase']='backoff'
                    await asyncio.sleep(min(launch_failures,3))
                elif not str(exc).startswith('PortalThrottle: '):
                    await self._check_outage(lane,task)
                await self.persist()
                message = str(exc)
                throttled = message.startswith('PortalThrottle: ')
                retry_after = int(message.split(': ', 1)[1]) if throttled else 0
                error_pause = float(cfg.get('error_pause_seconds', 0.0) or 0.0)
                transient = (throttled or isinstance(exc, TimeoutError) or 'net::ERR_' in message or
                             message.startswith(('PortalError:', 'TimeoutError:', 'Subprocess')))
                if dispatched and self.session['status'] == 'running' and task['status'] in ('deferred', 'unresolved'):
                    if cfg.get('adaptive_backoff', False):
                        schedule = (2.0, 10.0, max(30.0, error_pause))
                        base_delay = schedule[min(consecutive_errors - 1, len(schedule) - 1)]
                        delay = max(base_delay, retry_after)
                    elif cfg.get('experimental_workers') and transient:
                        transient_failures += 1
                        delay = max(60 if transient_failures == 1 else 120, retry_after, error_pause)
                    elif error_pause > 0 or retry_after > 0:
                        delay = max(error_pause, retry_after)
                    else:
                        delay = 0.0
                    if delay > 0:
                        row['phase'] = 'backoff'
                        row['error_pauses'] = row.get('error_pauses', 0) + 1
                        row['pause_seconds'] = row.get('pause_seconds', 0.0) + delay
                        action_note = 'restarting browser' if must_restart_browser else 'resetting tab'
                        self.log(f'Worker {lane} pausing {delay:.0f}s ({action_note}, error #{consecutive_errors}); other workers continue', 'WARNING', lane)
                        end_pause = time.monotonic() + delay
                        while self.session['status'] == 'running' and time.monotonic() < end_pause:
                            await asyncio.sleep(min(0.5, end_pause - time.monotonic()))
        if use_dedicated:
            await self._discard(lane)
        elif shared_client is not None and shared_client.process.is_alive():
            try:
                await shared_client.call('close_tab', {'tab_id': lane}, timeout=self.session['config']['close_timeout'])
            except Exception:
                pass
        self.lanes[lane]['phase']='disabled' if lane in self.session.get('disabled_workers',[]) else 'finished'

    async def _check_outage(self,lane,task):
        stamp=time.monotonic()
        self.failures=[p for p in self.failures if stamp-p[0]<60]
        self.failures.append((stamp,lane,task['key']))
        if len(self.failures)<3 or len({p[1] for p in self.failures})<min(2,self.session['config']['workers']): return
        async with self.health_lock:
            if self.session['status']!='running' or not self.failures: return
            control=next((item for item in self.latest.values() if item.get('identity_verified',False)),None)
            if control is None:
                # Verified public example also supports brand-new portable folders.
                control={'village':Catalog().by_key['6/1/156'],'khata':'109','data':{}}
            self.log('Checking portal availability after errors across workers','WARNING')
            for check in range(3):
                if self.session['status']!='running': return
                await self._borrow_slot()
                try:
                    client=self.factory(browser_child)
                    try:
                        await client.call('start',timeout=self.session['config']['launch_timeout'])
                        await client.call('fetch',{'village':control['village'],'khata':control['khata'],'request_value':control.get('legacy_option_value') or control.get('data',{}).get('request_value'),'timeout':self.session['config']['health_timeout']},timeout=self.session['config']['health_timeout'])
                        self.failures=[]; return
                    except Exception: pass
                    finally: await client.close(timeout=self.session['config']['close_timeout'])
                finally: self.browser_slots.release()
                if check<2:
                    for _ in range(max(1,int(self.session['config']['health_backoff']*10))):
                        if self.session['status']!='running': return
                        await asyncio.sleep(.1)
            for _,_,key in self.failures:
                failed=self.session['tasks'][key]
                if failed['status'] in ('deferred','unresolved'):
                    failed['attempts']=max(0,failed['attempts']-1); failed['status']='deferred'
            self.request_stop(True,'Portal unavailable after three health checks; remaining work preserved')

    async def _supervise(self):
        started=time.monotonic()
        cfg = self.session['config']
        discover_first = bool(cfg.get('discover_first', False))
        headstart = float(cfg.get('discovery_headstart_seconds', 0.0) or 0.0)
        self.save_queue = asyncio.Queue(maxsize=200) if cfg.get('async_save_queue', False) else None
        save_task = asyncio.create_task(self._save_pump()) if self.save_queue is not None else None
        children = []
        if save_task is not None:
            children.append(save_task)
        try:
            if discover_first:
                # Phase 1: discover all queued villages first using concurrent async XML lanes.
                discovery_task = asyncio.create_task(self._discover_villages())
                children.append(discovery_task)
                headstart_deadline = started + headstart if headstart > 0 else None
                workers_started = False
                while not discovery_task.done() and self.session['status'] == 'running':
                    if (
                        not workers_started
                        and headstart_deadline is not None
                        and time.monotonic() >= headstart_deadline
                        and any(v.get('status') == 'discovered' for v in self.session['villages'].values())
                    ):
                        workers_started = True
                        self.log(f'Starting workers early after {headstart:.0f}s while remaining XML completes', 'INFO')
                        children.extend(asyncio.create_task(self._lane(str(i))) for i in range(1, cfg['workers'] + 1))
                    await asyncio.sleep(.1)
                if discovery_task.done() and not discovery_task.cancelled() and discovery_task.exception():
                    raise discovery_task.exception()
                if self.session['status'] == 'running' and not self.dispatcher.terminal() and not workers_started:
                    # Phase 2: split N unstarted khatas evenly (N/workers) and launch all workers simultaneously.
                    self.dispatcher.balance()
                    await self.persist()
                    children.extend(asyncio.create_task(self._lane(str(i))) for i in range(1, cfg['workers'] + 1))
            else:
                children.append(asyncio.create_task(self._discover_villages()))
                children.extend(asyncio.create_task(self._lane(str(i))) for i in range(1,cfg['workers']+1))
            while self.session['status']=='running':
                for child in children:
                    if child.done() and not child.cancelled() and child.exception(): raise child.exception()
                if self.dispatcher.terminal():
                    counts=self.dispatcher.metrics()
                    self.session.update(status='completed_with_unresolved' if counts['unresolved'] or counts['villages_unresolved'] else 'completed',finished_at=now())
                    break
                await asyncio.sleep(.1)
        except Exception as exc:
            self.session.update(status='paused',reason=f'Recovery required: {exc}')
            self.log(self.session['reason'],'ERROR')
        finally:
            if self.save_queue is not None and save_task is not None and not save_task.done():
                try:
                    await asyncio.wait_for(self.save_queue.join(), 30)
                except (asyncio.TimeoutError, Exception):
                    pass
            for child in children: child.cancel()
            try: await asyncio.wait_for(asyncio.gather(*children,return_exceptions=True),self.session['config']['close_timeout']+1)
            except asyncio.TimeoutError: pass
            self.save_queue = None
            await self._close_shared_pools()
            for client in list(self.clients.values()): client.kill()
            self.clients.clear()
            for row in self.lanes.values():
                row.update(phase=self.session['status'],current=None)
            try:
                # Reconcile saves acknowledged just before cancellation, or committed without an acknowledgement.
                # A cancelled save may still be queued in a live but hung writer.
                # Reopen in a fresh process and reconcile only durable JSON lines.
                self.writer.kill()
                self.writer=self.factory(writer_child,str(self.root))
                result=await self.writer.call('open',timeout=self.session['config']['writer_timeout'])
                self.latest=result['latest']
                self.previous_checkpoint=None
                for t in self.session['tasks'].values():
                    item=self.latest.get(t['key'])
                    if item and item['session_id']==self.session['id']: t.update(status='done',token=None)
                    elif t['status'] in ('inflight','saving'): t.update(status='deferred',token=None)
                await self.persist()
                if self.render_default_export and self.session['status'].startswith('completed'):
                    start=time.monotonic()
                    self.session['export']=await self.writer.call('export',copy.deepcopy(self.session),timeout=120)
                    self.session['export']['seconds']=time.monotonic()-start
                    await self.persist()
            except Exception as exc:
                self.error=str(exc)
                self.log(f'Final save/export error: {exc}','ERROR')
                if self.session['status'].startswith('completed'):
                    self.session['export']={'error':str(exc)}
                    try:
                        if isinstance(exc,TimeoutError) or not self.writer.process.is_alive():
                            self.writer.kill()
                            self.writer=self.factory(writer_child,str(self.root))
                            self.latest=(await self.writer.call('open',timeout=self.session['config']['writer_timeout']))['latest']
                            self.previous_checkpoint=None
                        await self.persist()
                    except Exception: pass
            self.session['elapsed_seconds']=self.session.get('elapsed_seconds',0)+time.monotonic()-started
            self.session['worker_timings']=copy.deepcopy(self.lanes)
            try: await self.persist()
            except Exception: pass

    def progress(self):
        if not self.session: return {'session':None,'workers':[],'error':self.error,'settling':False}
        workers=[]
        for lane,row in self.lanes.items():
            assigned=[t for t in self.session['tasks'].values() if t['owner']==lane]
            workers.append({'id':lane,**row,'saved':sum(t['status']=='done' for t in assigned),'assigned':len(assigned),'remaining':sum(t['status'] not in ('done','reused','unresolved') for t in assigned)})
        return {'session':{k:v for k,v in self.session.items() if k not in ('tasks','allocations','ready_villages','villages')},'metrics':self.dispatcher.metrics(),'workers':workers,'error':self.error,'settling':bool(self.runner and not self.runner.done() and self.session['status']!='running')}

    async def close(self):
        self.request_stop(True,'Application closed; resume this session')
        if self.runner:
            try: await asyncio.wait_for(asyncio.shield(self.runner),12)
            except (asyncio.TimeoutError,asyncio.CancelledError): self.runner.cancel()
        await self._close_shared_pools()
        for client in list(self.clients.values()): client.kill()
        if self.writer: self.writer.kill()
        self.lock.release()
