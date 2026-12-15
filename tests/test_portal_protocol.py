"""Real Chromium and HTTP against a local WebForms fixture; no public-site load."""
import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
import pytest
from src.playwright_scraper import BhulekhPlaywrightScraper, PageState, PortalError
from src.http_scraper import HttpRorSession, verify_http
from src.db import Database


NAMES = {name: f'ctl00$ContentPlaceHolder1${name}' for name in ('ddlDistrict','ddlTahsil','ddlVillage','ddlBindData')}


def page(fields=None, result=False, omit_back=False):
    fields = fields or {}
    def dropdown(name, choices, postback=False):
        selected = fields.get(NAMES[name], '0')
        onchange = "onchange=\"__doPostBack(this.name,'')\"" if postback else ''
        options = ''.join(f'<option value="{value}" {"selected" if str(value)==selected else ""}>{label}</option>' for value,label in choices)
        return f'<select name="{NAMES[name]}" id="ctl00_ContentPlaceHolder1_{name}" {onchange}>{options}</select>'
    if result:
        value = fields.get(NAMES['ddlBindData'],'1')
        controls = ''.join(f'<input type="hidden" name="{name}" value="{html.escape(fields.get(name,"0"))}">' for name in NAMES.values())
        content = f'''<span id="gvfront_ctl02_lblName">Tenant {value}</span>
          <span id="lblDistrict">District</span><span id="lblTahasil">Tahasil</span><span id="lblVillage">Village</span><span id="lblKhataNo">{value}</span>
          <table><tr><th>Plot Number</th><th>Kisam</th><th>Details</th><th>Area</th><th>Remarks</th></tr>
          <tr><td>{value}</td><td>Land</td><td></td><td>1</td><td></td></tr></table>'''
        if not omit_back:
            content += '<button id="btnKhatiyan" name="back" value="1">Back</button>'
    else:
        controls = dropdown('ddlDistrict',[('0','Select'),('6','District')],True)
        controls += dropdown('ddlTahsil',[('0','Select'),('3','Tahasil')],True)
        controls += dropdown('ddlVillage',[('0','Select'),('508','Village')],True)
        controls += dropdown('ddlBindData',[('0','Select')]+[(str(i),str(i)) for i in range(1,101)])
        content = '<input type="radio" id="ctl00_ContentPlaceHolder1_rbtnRORSearchtype_0" checked><button id="ctl00_ContentPlaceHolder1_btnRORFront" name="view" value="1">View</button>'
    return f'''<html><body><form method="post"><input type="hidden" name="__VIEWSTATE" value="fresh">
      <input type="hidden" name="__EVENTTARGET" value=""><input type="hidden" name="__EVENTARGUMENT" value="">{controls}{content}</form>
      <script>function __doPostBack(target,arg) {{document.forms[0].elements.__EVENTTARGET.value=target;document.forms[0].submit();}}</script></body></html>'''


@pytest.fixture
def portal(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a): pass
        def do_GET(self): self.respond(page())
        def do_POST(self):
            fields = {k:v[-1] for k,v in parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode(),keep_blank_values=True).items()}
            self.respond(page(fields,result=bool(fields.get('view')) and not fields.get('back')))
        def respond(self,text):
            data=text.encode()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    monkeypatch.setattr('src.playwright_scraper.BASE_URL',f'http://127.0.0.1:{server.server_port}/')
    yield server
    server.shutdown();server.server_close();thread.join()


@pytest.mark.asyncio
async def test_browser_postbacks_result_return_and_http_replay(portal):
    async with BhulekhPlaywrightScraper(timeout_ms=5000) as scraper:
        await scraper.ensure_village('3','508')
        assert len(scraper.options)==100
        first=await scraper.scrape_option(scraper.options[0])
        await scraper.back_to_khatiyan_list()
        http=HttpRorSession(scraper,await scraper.page.content())
        assert await http.scrape_option(scraper.options[0])==first
        second=await http.scrape_option(scraper.options[1])
        assert second['tenant']=='Tenant 2'
        assert second['khatiyan_value']=='2'


@pytest.mark.asyncio
async def test_missing_return_control_fails_immediately(portal):
    async with BhulekhPlaywrightScraper(timeout_ms=5000) as scraper:
        await scraper.page.set_content(page(result=True,omit_back=True))
        with pytest.raises(PortalError,match='Return control is absent'):
            await scraper.back_to_khatiyan_list()


@pytest.mark.asyncio
@pytest.mark.parametrize('lost_action',['view','back'])
async def test_http_connection_reset_restores_tokens_and_preserves_valid_result(portal,lost_action):
    from playwright.async_api import Error
    async with BhulekhPlaywrightScraper(timeout_ms=5000) as scraper:
        await scraper.ensure_village('3','508')
        await scraper.scrape_option(scraper.options[0])
        await scraper.back_to_khatiyan_list()
        session=HttpRorSession(scraper,await scraper.page.content())
        real=session.request
        calls=[]
        class LostResponse:
            lost=False
            async def post(self,url,**kw):
                action='back' if kw['form'].get('back') else 'view'
                calls.append(action)
                response=await real.post(url,**kw)
                if action==lost_action and not self.lost:
                    self.lost=True
                    await response.dispose()
                    raise Error('read ECONNRESET')
                return response
        session.request=LostResponse()
        data=await session.scrape_option(scraper.options[1])
        assert data['tenant']=='Tenant 2' and data['khatiyan_value']=='2'
        assert session.last_retry_count==1
        # Recovery switches back to the browser-associated request client.
        assert calls.count('view')==1
        assert (await session.scrape_option(scraper.options[2]))['tenant']=='Tenant 3'


@pytest.mark.asyncio
async def test_100_record_http_verification_gate(portal,tmp_path):
    db=Database(tmp_path/'p.db')
    with db.connect() as c:
        tid=c.execute("INSERT INTO tahasils(name,dropdown_value) VALUES ('T','3')").lastrowid
        vid=c.execute("INSERT INTO villages(name,tahasil_id,dropdown_value) VALUES ('V',?,'508')",(tid,)).lastrowid
    result=await verify_http(db,db.village_by_id(vid))
    assert result.get('verified'),result
    assert result['matched']==100
    assert db.get_setting(f'http:{vid}')['verified'] is True
    from src.http_benchmark import benchmark_http
    report=await benchmark_http(db,vid,records=4,workers=1,repeats=2,block_size=2)
    assert report['status']=='completed',report
    assert report['live_summary']['records_per_engine']==8
    assert all(p['matches']==p['records'] for p in report['live_pairs'])
    assert report['offline_replay']['external_network_requests']==0
    assert report['offline_replay']['summary']['valid']
    assert db.get_setting('worker_limit') is None
    with db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM ror_records').fetchone()[0]==0


@pytest.mark.asyncio
async def test_ajax_refreshes_csrf_and_removes_old_viewstate_chunks():
    from types import SimpleNamespace
    from src.ror_parser import option_snapshot
    def token(kind,name,value):
        return f'{len(value.encode("utf-16-le"))//2}|{kind}|{name}|{value}|'
    html=page().replace('</form>','<input name="csrfval" type="hidden" value="old"><input type="hidden" name="__VIEWSTATE1" value="stale"></form>')
    class Response:
        status=200;url='https://example.test/view'
        disposed=False
        async def text(self): return token('hiddenField','csrfval','new')+token('hiddenField','__VIEWSTATEFIELDCOUNT','1')+token('hiddenField','__VIEWSTATE','fresh')
        async def dispose(self): self.disposed=True
    response=Response()
    class Request:
        async def post(self,*a,**kw): return response
    scraper=SimpleNamespace(actions={k:{'url':response.url,'method':'POST','payload':{},'headers':{}} for k in ('view','back')},context=SimpleNamespace(request=Request()),options=option_snapshot(html),expected={},timeout_ms=1000)
    session=HttpRorSession(scraper,html)
    await session._send('view')
    assert session.fields['csrfval']=='new'
    assert session.fields['__VIEWSTATE']=='fresh'
    assert '__VIEWSTATE1' not in session.fields
    assert response.disposed


@pytest.mark.asyncio
async def test_ajax_redirect_follows_same_origin_and_disposes_both_responses():
    from types import SimpleNamespace
    from src.ror_parser import option_snapshot
    target='/result'
    class Response:
        status=200;disposed=False
        def __init__(self,url,text): self.url=url;self.value=text
        async def text(self): return self.value
        async def dispose(self): self.disposed=True
    post=Response('https://example.test/view',f'{len(target)}|pageRedirect||{target}|')
    get=Response('https://example.test/result',page(result=True))
    class Request:
        async def post(self,*a,**kw): return post
        async def get(self,url,**kw):
            assert url==get.url
            return get
    scraper=SimpleNamespace(actions={k:{'url':post.url,'method':'POST','payload':{},'headers':{}} for k in ('view','back')},context=SimpleNamespace(request=Request()),options=option_snapshot(page()),expected={},timeout_ms=1000)
    session=HttpRorSession(scraper,page())
    assert 'Tenant 1' in await session._send('view')
    assert post.disposed and get.disposed
