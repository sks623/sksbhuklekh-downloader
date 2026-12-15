"""v4 replaces Excel-upload village selection with the full local catalog."""
from fastapi.testclient import TestClient
from src.web import app

def test_portable_catalog_and_worker_validation(tmp_path,monkeypatch):
    import src.portable_web as web
    monkeypatch.setattr(web,'ROOT_DIR',tmp_path)
    monkeypatch.setenv('BHULEKH_DATA_ROOT',str(tmp_path/'portable_data'))
    with TestClient(app) as client:
        assert len(client.get('/api/catalog/districts').json())==30
        rows=client.get('/api/catalog/villages?district_code=6&tahasil_code=3').json()
        assert len(rows)==289 and all(r['village_name'] and r['village_code'] for r in rows)
        assert client.post('/api/sessions/start',json={'village_keys':['6/3/503'],'workers':16}).status_code==422
        assert client.post('/api/sessions/start',json={'village_keys':['not-a-village'],'workers':7}).status_code==409
        assert client.get('/api/progress').json()['session'] is None
        assert 'Portable JSON' in client.get('/').text
