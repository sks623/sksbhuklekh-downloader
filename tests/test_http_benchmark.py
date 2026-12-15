import pytest
from src.db import Database
from src.http_benchmark import pair_order, evenly_spaced, replay_html, summarize_pairs, benchmark_http
from src.playwright_scraper import PortalError
from src.ror_parser import parse_ror


def test_pair_order_balances_and_reverses_each_identical_block():
    assert [pair_order(0,b) for b in range(4)] == [('browser','http'),('http','browser')]*2
    assert all(pair_order(1,b)==tuple(reversed(pair_order(0,b))) for b in range(4))


def test_sample_spans_village_without_duplicates_or_silent_truncation():
    options=[{'value':str(i)} for i in range(879)]
    sampled=evenly_spaced(options,100)
    assert len({o['value'] for o in sampled})==100
    assert sampled[0]==options[0] and sampled[-1]==options[-1]
    with pytest.raises(ValueError): evenly_spaced(options,880)


def test_replay_preserves_result_fields_and_removes_executable_content():
    html='<html><body onload="fetch(\'/send\')"><input value="session-secret"><script>alert(1)</script><span id="gvfront_ctl02_lblName">Tenant</span><table><tr><th>Plot Number</th><th>Kisam</th><th>Area</th><th>Remarks</th></tr><tr><td>1</td><td>Land</td><td>1</td><td></td></tr></table></body></html>'
    cleaned=replay_html(html)
    assert parse_ror(cleaned)==parse_ror(html)
    assert 'session-secret' not in cleaned and '<script' not in cleaned and 'onload' not in cleaned


def test_invalid_pair_cannot_be_reported_as_a_speed_winner():
    pair={'records':2,'matches':1,'browser':{'seconds':5},'http':{'seconds':1}}
    assert summarize_pairs([pair])=={'valid':False,'winner':None}


@pytest.mark.asyncio
async def test_benchmark_rejects_unverified_http_without_mutating_saved_records(tmp_path):
    db=Database(tmp_path/'p.db')
    with db.connect() as c:
        tid=c.execute("INSERT INTO tahasils(name,dropdown_value) VALUES ('T','3')").lastrowid
        vid=c.execute("INSERT INTO villages(name,tahasil_id,dropdown_value) VALUES ('V',?,'508')",(tid,)).lastrowid
    with pytest.raises(PortalError,match='verify-http'):
        await benchmark_http(db,vid)
    assert db.get_setting('worker_limit') is None
    with db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM scraping_runs').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM ror_records').fetchone()[0]==0
