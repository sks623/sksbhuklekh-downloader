"""Direct RoR page object; no selection or return navigation per record."""
import asyncio
import os
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

from playwright.async_api import async_playwright
from src.config.selectors import RorSelectors as S
from src.ror_parser import parse_ror, validate_identity
from src.playwright_scraper import BhulekhPlaywrightScraper, PortalError


class PortalThrottle(RuntimeError):
    pass


def direct_url(village, khata):
    return 'https://bhulekh.ori.nic.in/ViewRoR.aspx?' + urlencode({
        'DistCode': village['district_code'], 'TehCode': village['tahasil_code'],
        'VillCode': village['village_code'], 'KhataNo': str(khata).strip(), 'type': 'front'})


class DirectBrowser:
    def __init__(self):
        self.runtime = self.browser = self.page = None

    async def start(self):
        self.runtime = await async_playwright().start()
        self.browser = await self.runtime.chromium.launch(
            headless=True, executable_path=os.environ.get('BHULEKH_CHROMIUM_EXECUTABLE') or None,
            args=['--disable-blink-features=AutomationControlled'],
        )
        context = await self.browser.new_context(locale='en-IN', timezone_id='Asia/Kolkata')
        self.page = await context.new_page()
        self.page.on('dialog', lambda d: d.dismiss())

    async def scrape(self, village, khata, timeout, request_value=None, respect_retry_after=False):
        start = time.monotonic()
        wire=khata if request_value is None else request_value
        response = await self.page.goto(direct_url(village, wire), wait_until='domcontentloaded', timeout=int(timeout * 1000))
        if respect_retry_after and response and response.status in (429, 503):
            retry_after = response.headers.get('retry-after', '')
            try:
                seconds = int(retry_after) if retry_after.isdecimal() else int(
                    parsedate_to_datetime(retry_after).timestamp() - time.time())
            except (TypeError, ValueError, OverflowError):
                seconds = 0
            raise PortalThrottle(max(0, seconds))
        if 'BhulekhError' in self.page.url:
            raise PortalError('Bhulekh error page')
        remaining = max(0.001, timeout - (time.monotonic() - start))
        await self.page.locator(S.TENANT).wait_for(state='attached', timeout=int(remaining * 1000))
        data = parse_ror(await self.page.content())
        expected = {'district': village['district_name'], 'tahasil': village['tahasil_name'], 'village': village['village_name'], 'khata': str(khata).strip()}
        if any(k not in data['displayed_identity'] for k in expected):
            raise ValueError('Displayed identity is incomplete')
        validation_expected=dict(expected)
        # Direct RoR can echo the legacy wire value for a font-encoded khata.
        # Only the discovery-verified display/value pair permits this alias.
        if request_value is not None and data['displayed_identity']['khata'].strip()==str(wire).strip():
            validation_expected['khata']=str(wire).strip()
        validate_identity(data, validation_expected, require_displayed=True)
        data['requested_identity']=expected
        data['source_url'] = direct_url(village, wire)
        data['request_value'] = str(wire)
        return data

    async def close(self):
        if self.browser:
            await self.browser.close()
        if self.runtime:
            await self.runtime.stop()


async def dropdown_discovery(village, timeout_ms=60000):
    scraper = BhulekhPlaywrightScraper(timeout_ms=timeout_ms)
    try:
        await scraper.start()
        await scraper.bootstrap()
        await scraper._change(S.DISTRICT, village['district_code'], child=S.TAHASIL)
        await scraper._change(S.TAHASIL, village['tahasil_code'], child=S.VILLAGE)
        scraper.tahasil_value = village['tahasil_code']
        await scraper.select_village_and_load_khatiyans(village['village_code'])
        # Match the Unicode API's identifiers, rather than legacy font-encoded
        # dropdown values (which can differ from the displayed khata).
        return [{'text':o['text'],'value':o['value']} for o in scraper.options]
    finally:
        await scraper.close()
