import asyncio
import os
import time
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from urllib.parse import parse_qsl
from playwright.async_api import Error as PlaywrightError, async_playwright
from src.config.selectors import RorSelectors as S
from src.config.settings import BASE_URL, DEFAULT_HEADLESS, KALAHANDI_DISTRICT_VALUE, LOG_DIR
from src.ror_parser import option_snapshot, parse_ror, validate_identity

class PortalError(RuntimeError):
    pass

class PageState(StrEnum):
    SELECTION = 'selection'
    LOADING = 'loading'
    RESULT = 'result'
    ERROR = 'error'

class BhulekhPlaywrightScraper:
    def __init__(self, headless=DEFAULT_HEADLESS, timeout_ms=20000):
        self.headless, self.timeout_ms = headless, timeout_ms
        self.playwright = self.browser = self.context = self.page = None
        self.state = PageState.LOADING
        self.tahasil_value = self.village_value = None
        self.options, self.expected, self.timings, self.actions = [], {}, {}, {}
        self._action = None

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *args):
        await self.close()

    @contextmanager
    def timed(self, phase):
        start = time.monotonic()
        try:
            yield
        finally:
            self.timings[phase] = self.timings.get(phase, 0) + time.monotonic()-start

    async def start(self):
        try:
            self.playwright = await async_playwright().start()
            self.browser = await self.playwright.chromium.launch(
                headless=self.headless,
                executable_path=os.environ.get('BHULEKH_CHROMIUM_EXECUTABLE') or None,
                args=['--disable-blink-features=AutomationControlled'],
            )
            self.context = await self.browser.new_context(viewport={'width': 1366, 'height': 768}, locale='en-IN', timezone_id='Asia/Kolkata')
            self.page = await self.context.new_page()
            self.page.set_default_timeout(self.timeout_ms)
            self.page.on('request', self._observe_request)
            self.page.on('dialog', lambda dialog: dialog.dismiss())
        except BaseException:
            await self.close()
            raise

    def _observe_request(self, request):
        if self._action and (request.is_navigation_request() or request.resource_type in {'xhr', 'fetch'}):
            if request.method == 'POST' and request.post_data:
                self.actions[self._action] = {'url': request.url, 'method': request.method, 'payload': dict(parse_qsl(request.post_data, keep_blank_values=True)), 'headers': {k:v for k,v in request.headers.items() if k.lower() in {'content-type', 'x-microsoftajax', 'x-requested-with', 'referer'}}}

    async def close(self):
        for resource, method in ((self.context, 'close'), (self.browser, 'close'), (self.playwright, 'stop')):
            if resource:
                try:
                    await getattr(resource, method)()
                except (Exception, asyncio.CancelledError):
                    pass
        self.context = self.browser = self.playwright = self.page = None

    async def detect_state(self):
        self.state = await self._page().evaluate('''() => {
          if (/BhulekhError/i.test(location.href)) return 'error';
          const prm = window.Sys?.WebForms?.PageRequestManager?.getInstance();
          if (prm?.get_isInAsyncPostBack()) return 'loading';
          if (document.querySelector('#gvfront_ctl02_lblName')) return 'result';
          if (document.querySelector('#ctl00_ContentPlaceHolder1_ddlDistrict')) return 'selection';
          return 'loading';
        }''')
        return self.state

    async def bootstrap(self):
        with self.timed('setup'):
            await self._page().goto(BASE_URL, wait_until='domcontentloaded', timeout=self.timeout_ms)
            if await self.detect_state() == PageState.ERROR:
                raise PortalError('Portal redirected to BhulekhError')
            await self._page().locator(S.DISTRICT).wait_for()
        self.tahasil_value = self.village_value = None

    async def _change(self, selector, value=None, *, index=None, child=None, click=False):
        page = self._page()
        if await self.detect_state() != PageState.SELECTION:
            raise PortalError('Selection controls are not ready')
        locator = page.locator(selector)
        metadata = await locator.evaluate("el => ({postback: /__doPostBack|WebForm_DoPostBackWithOptions/.test(el.getAttribute('onchange') || el.getAttribute('onclick') || ''), selected: el.value})")
        if not click and value is not None and metadata['selected'] == value:
            if child:
                await self.wait_options(child, 1)
            return
        marker = f'b{time.monotonic_ns()}'
        await page.evaluate('''marker => {
          window.__bhulekhTransition = {marker, done: false};
          const prm = window.Sys?.WebForms?.PageRequestManager?.getInstance();
          if (prm) {const handler = () => {window.__bhulekhTransition.done = true; prm.remove_endRequest(handler);}; prm.add_endRequest(handler);}
        }''', marker)
        async def act():
            if click:
                await locator.click()
            elif value is not None:
                await locator.select_option(value=value)
            else:
                await locator.select_option(index=index)
        with self.timed('selection'):
            self.state = PageState.LOADING
            if metadata['postback']:
                async with page.expect_response(lambda r: r.request.method == 'POST' and (r.request.is_navigation_request() or r.request.resource_type in {'xhr','fetch'}), timeout=self.timeout_ms) as pending:
                    await act()
                response = await pending.value
                if response.status >= 400:
                    raise PortalError(f'Postback HTTP {response.status}')
                await page.wait_for_function("marker => document.readyState !== 'loading' && (window.__bhulekhTransition?.marker !== marker || window.__bhulekhTransition.done || !window.Sys?.WebForms?.PageRequestManager)", arg=marker)
            else:
                await act()
            await page.wait_for_function("() => !window.Sys?.WebForms?.PageRequestManager?.getInstance()?.get_isInAsyncPostBack()")
            if await self.detect_state() == PageState.ERROR:
                raise PortalError('Portal error after selection')
            if child:
                await self.wait_options(child, 1)

    async def prepare_tahasil(self, tahasil_value):
        await self.bootstrap()
        await self._change(S.DISTRICT, KALAHANDI_DISTRICT_VALUE, child=S.TAHASIL)
        await self._change(S.TAHASIL, str(tahasil_value), child=S.VILLAGE)
        self.tahasil_value = str(tahasil_value)
        self.expected = {'district': await self._selected_text(S.DISTRICT), 'tahasil': await self._selected_text(S.TAHASIL)}

    async def select_village_and_load_khatiyans(self, village_value):
        if await self.detect_state() == PageState.RESULT:
            await self.back_to_khatiyan_list()
        await self._change(S.VILLAGE, str(village_value))
        radio = self._page().locator(S.KHATIYAN_RADIO)
        if not await radio.is_checked():
            await self._change(S.KHATIYAN_RADIO, click=True, child=S.KHATIYAN)
        else:
            await self.wait_options(S.KHATIYAN, 1)
        self.village_value = str(village_value)
        self.expected['village'] = await self._selected_text(S.VILLAGE)
        self.options = option_snapshot(await self._page().content())
        self.state = PageState.SELECTION
        return len(self.options)

    async def ensure_village(self, tahasil_value, village_value, rebuild=False):
        if rebuild or str(tahasil_value) != self.tahasil_value or await self.detect_state() in {PageState.ERROR, PageState.LOADING}:
            await self.prepare_tahasil(tahasil_value)
        if str(village_value) != self.village_value or rebuild:
            await self.select_village_and_load_khatiyans(village_value)
        elif await self.detect_state() == PageState.RESULT:
            await self.back_to_khatiyan_list()

    async def _verify_selection(self, option):
        for selector, value in ((S.DISTRICT, KALAHANDI_DISTRICT_VALUE), (S.TAHASIL, self.tahasil_value), (S.VILLAGE, self.village_value), (S.KHATIYAN, option['value'])):
            if await self._page().locator(selector).input_value() != value:
                raise PortalError('Selected record identity changed')

    async def scrape_option(self, option):
        if await self.detect_state() == PageState.RESULT:
            await self.back_to_khatiyan_list()
        if await self.detect_state() != PageState.SELECTION:
            raise PortalError('Not on khata selection page')
        current = next((o for o in self.options if o['value'] == option['value']), None)
        if not current or current['text'] != option['text']:
            raise PortalError('Cached khata is no longer present; rediscovery required')
        self._action = 'select_khata'
        try:
            await self._change(S.KHATIYAN, option['value'])
        finally:
            self._action = None
        await self._verify_selection(option)
        with self.timed('fetch'):
            self._action = 'view'
            try:
                async with self._page().expect_response(lambda r: r.request.is_navigation_request() or r.request.resource_type in {'xhr','fetch'}, timeout=self.timeout_ms) as pending:
                    await self._page().locator(S.VIEW_ROR).click()
                response = await pending.value
                if response.status >= 400:
                    raise PortalError(f'RoR HTTP {response.status}')
                await self._page().locator(S.TENANT).wait_for(state='attached')
            finally:
                self._action = None
        if await self.detect_state() != PageState.RESULT:
            raise PortalError('Expected a fresh RoR result')
        with self.timed('parse'):
            data = await self.extract_ror()
            validate_identity(data, {**self.expected, 'khata': option['text']})
        data.update(khatiyan_text=option['text'], khatiyan_value=option['value'])
        self.state = PageState.RESULT
        return data

    async def scrape_khatiyan(self, khatiyan_index):
        option = next((o for o in self.options if o['index'] == khatiyan_index), None)
        if not option:
            raise PortalError('Khata index is not in the verified option snapshot')
        return await self.scrape_option(option)

    async def back_to_khatiyan_list(self):
        page = self._page()
        state = await self.detect_state()
        if state == PageState.SELECTION:
            return
        if state != PageState.RESULT or not await self._page().locator(S.BACK_TO_KHATIYAN).count():
            raise PortalError('Return control is absent; rebuild selection state')
        with self.timed('return'):
            self._action = 'back'
            try:
                async with page.expect_response(lambda r: r.request.method == 'POST' and (r.request.is_navigation_request() or r.request.resource_type in {'xhr','fetch'}), timeout=self.timeout_ms) as pending:
                    await page.locator(S.BACK_TO_KHATIYAN).click()
                response = await pending.value
                if response.status >= 400:
                    raise PortalError(f'Return HTTP {response.status}')
                await page.wait_for_function("selectors => document.readyState !== 'loading' && selectors.every(s => document.querySelector(s)) && !window.Sys?.WebForms?.PageRequestManager?.getInstance()?.get_isInAsyncPostBack()", arg=[S.DISTRICT,S.TAHASIL,S.VILLAGE,S.KHATIYAN])
                await self.wait_options(S.KHATIYAN, 1)
            finally:
                self._action = None
        if await self.detect_state() != PageState.SELECTION:
            raise PortalError('Return did not restore selection page')

    async def extract_ror(self):
        return parse_ror(await self._page().content())

    async def screenshot_error(self, name):
        try:
            folder = Path(LOG_DIR) / 'errors'
            folder.mkdir(parents=True, exist_ok=True)
            await self._page().screenshot(path=str(folder/f'{name}_{time.time_ns()}.png'), timeout=3000)
        except Exception:
            pass

    async def select_dropdown(self, selector, value=None, index=None):
        await self._change(selector, value=value, index=index)

    async def wait_options(self, selector, min_count):
        await self._page().wait_for_function("([s,n]) => {const e=document.querySelector(s); return e && !e.disabled && e.options.length>=n && !window.Sys?.WebForms?.PageRequestManager?.getInstance()?.get_isInAsyncPostBack();}", arg=[selector,min_count])

    async def option_count(self, selector):
        return await self._page().locator(f'{selector} option').count()

    async def _selected_text(self, selector):
        return await self._page().locator(selector).evaluate("el => el.options[el.selectedIndex]?.text.trim() || ''")

    def _page(self):
        if self.page is None:
            raise PortalError('Browser page is not started')
        return self.page

async def retry_async(label, func, attempts=3, base_delay=0.5, recover=None):
    last = None
    for attempt in range(attempts):
        try:
            return await func()
        except (PlaywrightError, PortalError, RuntimeError) as exc:
            last = exc
            if attempt+1 == attempts:
                break
            if recover:
                await recover()
            await asyncio.sleep(base_delay * 2**attempt)
    raise PortalError(f'{label} failed after {attempts} attempts: {last}')
