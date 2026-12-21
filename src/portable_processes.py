"""Killable browser/writer processes, contained by Windows Job Objects."""
import asyncio
import multiprocessing as mp
import os
import queue
import time
import uuid

from src.portable_store import JsonStore


class ProcessTree:
    def __init__(self, process):
        self.process, self.job = process, None
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes as W
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateJobObjectW.restype = W.HANDLE
            kernel.CreateJobObjectW.argtypes = [W.LPVOID, W.LPCWSTR]
            kernel.OpenProcess.restype = W.HANDLE
            kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
            kernel.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
            kernel.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
            kernel.CloseHandle.argtypes = [W.HANDLE]
            kernel.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, W.LPVOID, W.DWORD]
            class BASIC(ctypes.Structure):
                _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', W.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', W.DWORD), ('Affinity', ctypes.c_size_t), ('PriorityClass', W.DWORD), ('SchedulingClass', W.DWORD)]
            class IO(ctypes.Structure):
                _fields_ = [(k, ctypes.c_uint64) for k in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
            class EXT(ctypes.Structure):
                _fields_ = [('BasicLimitInformation', BASIC), ('IoInfo', IO), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
            job = kernel.CreateJobObjectW(None, None)
            limits = EXT(); limits.BasicLimitInformation.LimitFlags = 0x2000
            handle = kernel.OpenProcess(0x0100 | 0x0001, False, process.pid)
            ok = job and handle and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) and kernel.AssignProcessToJobObject(job, handle)
            if handle:
                kernel.CloseHandle(handle)
            if not ok:
                if job: kernel.CloseHandle(job)
                process.terminate()
                process.join(2)
                raise RuntimeError('Cannot contain browser subprocess in a Windows Job Object')
            self.job, self.kernel = job, kernel

    def kill(self):
        if self.job:
            self.kernel.TerminateJobObject(self.job, 1)
            self.kernel.CloseHandle(self.job)
            self.job = None
        elif self.process.is_alive():
            self.process.kill()
        self.process.join(timeout=1)


def browser_child(commands, replies, gate):
    gate.wait()  # Parent establishes process-tree ownership before browser launch.
    from src.direct_browser import DirectBrowser, dropdown_discovery
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    browser = DirectBrowser()
    while True:
        command = commands.get()
        ident, operation, payload = command
        try:
            if operation == 'start':
                loop.run_until_complete(browser.start()); result = True
            elif operation == 'reset_page':
                loop.run_until_complete(browser.reset_page()); result = True
            elif operation == 'fetch':
                result = loop.run_until_complete(browser.scrape(payload['village'], payload['khata'], payload['timeout'],payload.get('request_value'),
                                                               payload.get('respect_retry_after',False)))
                if payload.get('capture'):
                    from pathlib import Path
                    Path(payload['capture']).write_text(loop.run_until_complete(browser.page.content()),encoding='utf-8')
            elif operation == 'dashboard_capture':
                from pathlib import Path
                async def capture():
                    await browser.page.goto(payload['url'],wait_until='domcontentloaded',timeout=10000)
                    await browser.page.locator('#district option[value="6"]').wait_for(state='attached')
                    await browser.page.locator('#district').select_option('6')
                    await browser.page.locator('#tahasil option[value="3"]').wait_for(state='attached')
                    await browser.page.locator('#tahasil').select_option('3')
                    await browser.page.locator('#villages input').first.wait_for(state='attached')
                    await browser.page.locator('#search').fill('503')
                    Path(payload['path']).parent.mkdir(parents=True,exist_ok=True)
                    await browser.page.screenshot(path=payload['path'],full_page=True)
                    return {'screenshot':payload['path']}
                result=loop.run_until_complete(capture())
            elif operation == 'discover':
                timeout_ms = int(payload.get('timeout_ms', 60000)) if isinstance(payload, dict) and 'village' in payload else 60000
                village = payload['village'] if isinstance(payload, dict) and 'village' in payload else payload
                result = loop.run_until_complete(dropdown_discovery(village, timeout_ms=timeout_ms))
            elif operation == 'close':
                loop.run_until_complete(browser.close())
                replies.put((ident, True, None)); break
            else:
                raise ValueError('Unknown browser operation')
            replies.put((ident, True, result))
        except Exception as exc:
            replies.put((ident, False, f'{type(exc).__name__}: {exc}'))


def shared_browser_child(commands, replies, gate):
    """Host multiple isolated Playwright tabs concurrently in one Chromium process."""
    gate.wait()
    from playwright.async_api import async_playwright
    from src.direct_browser import _abort_heavy_assets, _scrape_page

    async def runner():
        loop = asyncio.get_running_loop()
        runtime = await async_playwright().start()
        browser = await runtime.chromium.launch(
            headless=True,
            executable_path=os.environ.get('BHULEKH_CHROMIUM_EXECUTABLE') or None,
            args=['--disable-blink-features=AutomationControlled'],
        )
        context = await browser.new_context(locale='en-IN', timezone_id='Asia/Kolkata')
        await context.route('**/*', _abort_heavy_assets)
        tabs = {}
        tasks = set()

        async def ensure_tab(tab_id):
            page = tabs.get(tab_id)
            if page is None or page.is_closed():
                page = await context.new_page()
                page.on('dialog', lambda d: d.dismiss())
                tabs[tab_id] = page
            return page

        async def handle(ident, operation, payload):
            try:
                if operation == 'start':
                    result = True
                elif operation == 'open_tab':
                    await ensure_tab(payload['tab_id'])
                    result = True
                elif operation == 'reset_tab':
                    tid = payload['tab_id']
                    old = tabs.pop(tid, None)
                    if old and not old.is_closed():
                        try:
                            await old.close()
                        except Exception:
                            pass
                    await ensure_tab(tid)
                    result = True
                elif operation == 'close_tab':
                    old = tabs.pop(payload['tab_id'], None)
                    if old and not old.is_closed():
                        try:
                            await old.close()
                        except Exception:
                            pass
                    result = True
                elif operation == 'fetch_tab':
                    page = await ensure_tab(payload['tab_id'])
                    result = await _scrape_page(
                        page,
                        payload['village'],
                        payload['khata'],
                        payload['timeout'],
                        payload.get('request_value'),
                        payload.get('respect_retry_after', False),
                    )
                else:
                    raise ValueError(f'Unknown shared browser operation: {operation}')
                replies.put((ident, True, result))
            except Exception as exc:
                replies.put((ident, False, f'{type(exc).__name__}: {exc}'))

        try:
            while True:
                ident, operation, payload = await loop.run_in_executor(None, commands.get)
                if operation == 'close':
                    for task in list(tasks):
                        task.cancel()
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)
                    replies.put((ident, True, None))
                    return
                task = asyncio.create_task(handle(ident, operation, payload))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        finally:
            for p in list(tabs.values()):
                try:
                    if not p.is_closed():
                        await p.close()
                except Exception:
                    pass
            try:
                await context.close()
            except Exception:
                pass
            try:
                await browser.close()
            except Exception:
                pass
            try:
                await runtime.stop()
            except Exception:
                pass

    asyncio.run(runner())


def discovery_child(commands, replies, gate):
    gate.wait()
    from src.catalog import fetch_khatas
    while True:
        ident,operation,payload=commands.get()
        if operation=='close':
            replies.put((ident,True,None));return
        try:
            result=fetch_khatas(payload['village'],payload['timeout'])
            replies.put((ident,True,result))
        except Exception as exc:replies.put((ident,False,str(exc)))


def writer_child(commands, replies, gate, root):
    gate.wait()
    store = None
    deferred = None
    while True:
        command = deferred if deferred is not None else commands.get()
        deferred = None
        ident, operation, payload = command
        acknowledgements = [ident]
        try:
            if operation == 'open':
                snapshot_interval = int(os.environ.get('BHULEKH_SNAPSHOT_INTERVAL', '100'))
                store = JsonStore(root, snapshot_interval=snapshot_interval)
                result = {'latest': store.latest, 'sessions': store.sessions()}
            elif operation == 'save':
                records = list(payload)
                end = time.monotonic() + .05
                while len(records) < 50:
                    remaining = end - time.monotonic()
                    if remaining <= 0: break
                    try: extra = commands.get(timeout=remaining)
                    except queue.Empty: break
                    if extra[1] != 'save':
                        deferred = extra
                        break
                    records.extend(extra[2]); acknowledgements.append(extra[0])
                store.save_records(records)
                result = True
            elif operation == 'checkpoint':
                store.checkpoint(payload); result = True
            elif operation == 'delta':
                store.checkpoint_delta(payload); result = True
            elif operation == 'manifest':
                store.manifest(*payload); result = True
            elif operation == 'load':
                result = store.load_session(payload)
            elif operation == 'sessions':
                result = store.sessions()
            elif operation == 'export':
                from src.portable_export import export_session
                result = export_session(root,payload,store.latest)
            elif operation == 'migrate':
                from src.catalog import Catalog
                from src.portable_migration import import_sqlite
                result = import_sqlite(store,payload,Catalog())
                result['latest'] = store.latest
            else: raise ValueError('Unknown writer operation')
            for identifier in acknowledgements: replies.put((identifier,True,result))
        except Exception as exc:
            for identifier in acknowledgements: replies.put((identifier,False,f'{type(exc).__name__}: {exc}'))


class ProcessClient:
    def __init__(self, target, *args):
        ctx = mp.get_context('spawn')
        self.commands, self.replies, self.gate = ctx.Queue(maxsize=250), ctx.Queue(), ctx.Event()
        self.process = ctx.Process(target=target, args=(self.commands, self.replies, self.gate, *args), daemon=True)
        self.process.start()
        self.tree = ProcessTree(self.process)
        self.gate.set()
        self.pending = {}
        self.pump = asyncio.create_task(self._pump())

    async def _pump(self):
        while self.process.is_alive():
            try:
                while True:
                    ident, ok, result = self.replies.get_nowait()
                    future = self.pending.pop(ident, None)
                    if future and not future.done():
                        if ok: future.set_result(result)
                        else: future.set_exception(RuntimeError(result))
            except queue.Empty:
                pass
            await asyncio.sleep(.01)
        for future in self.pending.values():
            if not future.done(): future.set_exception(RuntimeError('Subprocess exited'))
        self.pending.clear()

    async def call(self, operation, payload=None, timeout=10):
        ident = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[ident] = future
        start = time.monotonic()
        try:
            while True:
                try:
                    self.commands.put_nowait((ident, operation, payload)); break
                except queue.Full:
                    if time.monotonic()-start >= timeout: raise TimeoutError('Writer queue admission timeout')
                    await asyncio.sleep(.01)
            return await asyncio.wait_for(future, max(.001, timeout-(time.monotonic()-start)))
        finally:
            self.pending.pop(ident, None)

    def kill(self):
        self.tree.kill()
        self.pump.cancel()
        for future in self.pending.values():
            if not future.done(): future.set_exception(RuntimeError('Subprocess terminated'))
        self.pending.clear()
        for q in (self.commands, self.replies):
            q.cancel_join_thread(); q.close()

    async def close(self, timeout=5):
        try:
            await self.call('close', timeout=timeout)
        except Exception:
            pass
        finally:
            self.kill()
