"""Replay only observed WebForms actions, guarded by browser parity verification."""
import hashlib
import json
import time
import asyncio
from playwright.async_api import Error as PlaywrightError
from urllib.parse import urljoin, urlsplit, unquote
from src.config.selectors import RorSelectors as S
from src.playwright_scraper import PortalError
from src.ror_parser import form_state, option_snapshot, parse_ror, soup_html, validate_identity

ENGINE_VERSION = 'observed-webforms-v3'


def fingerprint(options, actions, skip_return=False):
    profile = {key: {'url': value['url'], 'method': value['method'],
                     'fields': sorted(value['payload'])} for key, value in actions.items()}
    return hashlib.sha256(json.dumps([ENGINE_VERSION, skip_return, options, profile], sort_keys=True).encode()).hexdigest()


def delta_tokens(text):
    """ASP.NET AJAX lengths count UTF-16 code units, not UTF-8 bytes."""
    pos = 0
    while pos < len(text):
        parts = []
        for _ in range(3):
            end = text.find('|', pos)
            if end < 0:
                raise PortalError('Malformed AJAX response')
            parts.append(text[pos:end])
            pos = end + 1
        try:
            length = int(parts[0])
        except ValueError as exc:
            raise PortalError('Unknown AJAX response encoding') from exc
        start, units = pos, 0
        while pos < len(text) and units < length:
            units += 2 if ord(text[pos]) > 0xFFFF else 1
            pos += 1
        if units != length or pos >= len(text) or text[pos] != '|':
            raise PortalError('Truncated AJAX response')
        yield parts[1], parts[2], text[start:pos]
        pos += 1


class HttpRorSession:
    def __init__(self, scraper, html, skip_return=False):
        if not {'view', 'back'}.issubset(scraper.actions):
            raise PortalError('No observed View RoR / return POST sequence')
        self.request = scraper.context.request
        self.scraper = scraper
        self.actions = dict(scraper.actions)
        self.html, self.soup = html, soup_html(html)
        self.fields = form_state(self.soup)
        self.options, self.expected = list(scraper.options), dict(scraper.expected)
        self.timeout_ms = scraper.timeout_ms
        self.skip_return = skip_return
        self.timings = {}
        self.last_result_html = ''
        self.last_request_seconds = []
        self.last_retry_count = 0
        self._fetched_data = None
        self.signature = fingerprint(self.options, self.actions, skip_return)
        khata = self.soup.select_one(S.KHATIYAN)
        if khata is None:
            raise PortalError('Khata selection is unavailable')
        self.khata_name = khata.get('name')
        self.selected_names = {}
        for selector in (S.DISTRICT, S.TAHASIL, S.VILLAGE):
            el = self.soup.select_one(selector)
            if not el:
                raise PortalError('Selected location is unavailable')
            self.selected_names[el['name']] = self.fields[el['name']]

    async def _send(self, action, overrides=None):
        template = self.actions[action]
        payload = dict(template['payload'])
        # Old chunked ViewState must not survive a newer response.
        for key in list(payload):
            if key.startswith('__VIEWSTATE') and key not in self.fields:
                del payload[key]
        payload.update(self.fields)
        # Event targets and submit controls belong to the observed action.
        for key in ('__EVENTTARGET', '__EVENTARGUMENT'):
            payload[key] = template['payload'].get(key, '')
        payload.update(overrides or {})
        for key, value in self.selected_names.items():
            if action != 'back' and payload.get(key) != value:
                raise PortalError('HTTP selection identity changed')
        started = time.monotonic()
        wire_started = time.monotonic()
        response = await self.request.post(template['url'], form=payload, headers=template['headers'], timeout=self.timeout_ms)
        try:
            if response.status >= 400 or 'BhulekhError' in response.url:
                raise PortalError(f'Portal rejected HTTP action ({response.status})')
            text = await response.text()
            self.last_request_seconds.append(time.monotonic() - wire_started)
            if text.lstrip().startswith('<'):
                self.html, self.soup = text, soup_html(text)
                self.fields = form_state(self.soup)
            else:
                soup = soup_html(self.html)
                updated_hidden = {}
                for kind, name, content in delta_tokens(text):
                    if kind == 'error':
                        raise PortalError(f'HTTP AJAX {kind}')
                    if kind == 'pageRedirect':
                        if content.lower().startswith(('%2f', 'http%3a', 'https%3a')):
                            content = unquote(content)
                        target = urljoin(template['url'], content)
                        if urlsplit(target).netloc != urlsplit(template['url']).netloc or 'BhulekhError' in target:
                            raise PortalError('Portal rejected HTTP redirect')
                        wire_started = time.monotonic()
                        redirected = await self.request.get(target, headers={'referer': template['url']}, timeout=self.timeout_ms)
                        try:
                            if redirected.status >= 400 or 'BhulekhError' in redirected.url:
                                raise PortalError('Portal rejected redirected HTTP request')
                            self.html = await redirected.text()
                            self.last_request_seconds.append(time.monotonic() - wire_started)
                            self.soup = soup_html(self.html)
                            self.fields = form_state(self.soup)
                        finally:
                            await redirected.dispose()
                        return self.html
                    if kind == 'hiddenField':
                        updated_hidden[name] = content
                        el = soup.find('input', attrs={'name': name})
                        if el is None:
                            el = soup.new_tag('input', attrs={'name': name, 'type': 'hidden'})
                            soup.find('form').append(el)
                        el['value'] = content
                    elif kind == 'updatePanel':
                        panel = soup.find(id=name)
                        if panel is None:
                            raise PortalError('Unknown AJAX update panel')
                        panel.clear()
                        fragment = soup_html(content)
                        for child in list((fragment.body or fragment).contents):
                            panel.append(child)
                self.html = str(soup)
                self.soup = soup
                self.fields.update(form_state(soup))
                self.fields.update(updated_hidden)
                count = int(self.fields.get('__VIEWSTATEFIELDCOUNT', '1'))
                for key in list(self.fields):
                    suffix = key.removeprefix('__VIEWSTATE')
                    if key.startswith('__VIEWSTATE') and suffix.isdigit() and int(suffix) >= count:
                        del self.fields[key]
                        el = soup.find('input', attrs={'name': key})
                        if el:
                            el.decompose()
                self.html = str(soup)
            return self.html
        finally:
            await response.dispose()
            self.timings[action] = self.timings.get(action, 0) + time.monotonic()-started

    async def scrape_option(self, option):
        self.last_request_seconds = []
        self.last_retry_count = 0
        self._fetched_data = None
        try:
            return await self._scrape_once(option)
        except PlaywrightError as exc:
            if not transient_network_error(exc):
                raise
            # A POST may have reached the server before its response was lost.
            # Never replay uncertain WebForms tokens blindly.
            data, html = self._fetched_data, self.last_result_html
            timings, requests = self.timings, self.last_request_seconds
            signature = self.signature
            started = time.monotonic()
            await asyncio.sleep(0.5)
            await self.scraper.ensure_village(self.scraper.tahasil_value,self.scraper.village_value,rebuild=True)
            refreshed = HttpRorSession(self.scraper,await self.scraper.page.content(),skip_return=self.skip_return)
            if refreshed.signature != signature:
                raise PortalError('HTTP profile changed during network recovery') from exc
            self.__dict__.update(refreshed.__dict__)
            self.timings, self.last_request_seconds, self.last_retry_count = timings, requests, 1
            self.timings['network_recovery'] = self.timings.get('network_recovery',0)+time.monotonic()-started
            if data is not None:
                # The result was already validated; only return navigation failed.
                self.last_result_html = html
                return data
            return await self._scrape_once(option)

    async def _scrape_once(self, option):
        found = next((o for o in option_snapshot(self.soup) if o['value'] == option['value']), None)
        if not found or found['text'] != option['text']:
            raise PortalError('HTTP khata options changed')
        selection_html, selection_fields = self.html, dict(self.fields)
        if 'select_khata' in self.actions:
            await self._send('select_khata', {self.khata_name: option['value']})
        html = await self._send('view', {self.khata_name: option['value']})
        started = time.monotonic()
        try:
            data = parse_ror(self.soup)
            validate_identity(data, {**self.expected, 'khata': option['text']}, require_displayed=True)
        except ValueError as exc:
            raise PortalError(str(exc)) from exc
        data.update(khatiyan_value=option['value'], khatiyan_text=option['text'])
        self.last_result_html = html
        self._fetched_data = data
        self.timings['parse'] = self.timings.get('parse', 0) + time.monotonic()-started
        if self.skip_return:
            # This protocol is used in production only with its own 100-record
            # certificate. Replay the previously observed selection form.
            self.html, self.fields = selection_html, selection_fields
            self.soup = soup_html(selection_html)
        else:
            await self._send('back')
        return data


def safe_error(exc):
    # Playwright API exceptions can include Cookie headers in their call logs.
    return f'{type(exc).__name__}: {str(exc).split("Call log:",1)[0].strip()}'


def transient_network_error(exc):
    message = str(exc).lower()
    return any(token in message for token in ('econnreset','etimedout','econnrefused','err_connection_reset','err_connection_closed','timeout'))


async def verify_http(db, village, headless=True, count=100, skip_return=True, parallel=3):
    from src.playwright_scraper import BhulekhPlaywrightScraper
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
    import asyncio
    if count < 100:
        raise ValueError('HTTP verification requires at least 100 distinct records')
    parallel = max(1, min(3, parallel))
    await asyncio.to_thread(db.set_setting, f'http:{village["id"]}', {'verified':False,'matched':0,'in_progress':True})
    matched = 0
    signatures = set()
    lock = asyncio.Lock()
    async def pair(index):
        nonlocal matched
        async with BhulekhPlaywrightScraper(headless=headless,timeout_ms=30000) as reference, BhulekhPlaywrightScraper(headless=headless,timeout_ms=30000) as candidate:
            for scraper in (reference, candidate):
                await scraper.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'])
            if len(reference.options) < count or reference.options != candidate.options:
                raise PortalError('Need 100 matching distinct khata options')
            async def build_http():
                await candidate.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'], rebuild=True)
                await candidate.scrape_option(candidate.options[0])
                await candidate.back_to_khatiyan_list()
                return HttpRorSession(candidate, await candidate.page.content(), skip_return=skip_return)
            http = await build_http()
            signatures.add(http.signature)
            for option in reference.options[index:count:parallel]:
                baseline = None
                for attempt in range(3):
                    try:
                        baseline = await reference.scrape_option(option)
                        break
                    except PlaywrightTimeoutError:
                        if attempt == 2:
                            raise
                        await reference.ensure_village(village['tahasil_dropdown_value'], village['dropdown_value'], rebuild=True)
                validate_identity(baseline, {**reference.expected, 'khata': option['text']}, require_displayed=True)
                for attempt in range(3):
                    try:
                        fetched = await http.scrape_option(option)
                        break
                    except PlaywrightTimeoutError:
                        if attempt == 2:
                            raise
                        http = await build_http()
                        signatures.add(http.signature)
                if baseline != fetched:
                    raise PortalError(f'Browser / HTTP mismatch for khata {option["text"]}')
                async with lock:
                    matched += 1
                    if matched % 10 == 0:
                        print(f'HTTP verification: {matched}/{count} browser matches', flush=True)
    tasks = [asyncio.create_task(pair(i)) for i in range(parallel)]
    try:
        await asyncio.gather(*tasks)
        if len(signatures) != 1:
            raise PortalError('Portal profile changed during verification')
        result = {'verified': True, 'matched': matched, 'fingerprint': signatures.pop(), 'skip_return':skip_return}
    except Exception as exc:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        result = {'verified': False, 'matched': matched, 'fingerprint': '', 'skip_return':skip_return, 'error':safe_error(exc)}
    await asyncio.to_thread(db.set_setting, f'http:{village["id"]}', result)
    return result
