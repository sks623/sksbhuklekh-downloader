"""Duplicate launches must not hide sessions or bypass the writer lock."""
import io
import json
from pathlib import Path
from fastapi.testclient import TestClient
from src.startup_instances import find_existing,folder_identity,APPLICATION
from src.portable_store import FolderLock


def test_existing_dashboard_matches_folder_and_ready_application(tmp_path,monkeypatch):
    import src.startup_instances as instances
    responses={8000:{'application':APPLICATION,'folder_id':folder_identity(tmp_path/'other'),'ready':True},
               8001:{'application':APPLICATION,'folder_id':folder_identity(tmp_path),'ready':False},
               8002:{'application':APPLICATION,'folder_id':folder_identity(tmp_path),'ready':True}}
    def response(url,timeout):
        port=int(url.split(':')[2].split('/')[0])
        if port not in responses:raise OSError('not listening')
        return io.BytesIO(json.dumps(responses[port]).encode())
    monkeypatch.setattr(instances,'urlopen',response)
    assert find_existing(tmp_path)=='http://127.0.0.1:8002'


def test_reopened_launcher_reuses_dashboard_without_creating_server(tmp_path,monkeypatch):
    import launcher,uvicorn,src.startup_instances as instances
    opened=[]
    monkeypatch.setenv('BHULEKH_ROOT',str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv('PLAYWRIGHT_BROWSERS_PATH',str(tmp_path/'ms-playwright'))
    monkeypatch.setattr(launcher,'app_root',lambda:tmp_path)
    monkeypatch.setattr(launcher.sys,'argv',['launcher.py'])
    monkeypatch.setattr(instances,'find_existing',lambda root:'http://127.0.0.1:8000')
    monkeypatch.setattr(launcher.webbrowser,'open',opened.append)
    monkeypatch.setattr(uvicorn,'run',lambda *a,**k: (_ for _ in ()).throw(AssertionError('Duplicate server started')))
    launcher.main()
    assert opened==['http://127.0.0.1:8000']


def test_locked_startup_can_reconnect_and_reload_saved_sessions(tmp_path,monkeypatch):
    import src.portable_web as web
    from src.portable_store import JsonStore
    data=tmp_path/'portable_data'
    # Minimal terminal session verifies history can be read after reconnect.
    store=JsonStore(data)
    state={'id':'b'*32,'created_at':'2026-10-02T00:00:00+00:00','status':'completed','revision':1,'tasks':{},'allocations':{},'villages':{},'logs':[]}
    store.checkpoint(state)
    lock=FolderLock(data);lock.acquire()
    monkeypatch.setattr(web,'ROOT_DIR',tmp_path)
    monkeypatch.setenv('BHULEKH_DATA_ROOT',str(data))
    try:
        with TestClient(web.app) as client:
            startup=client.get('/api/ui/startup').json()
            assert not startup['ready'] and 'Another Bhulekh' in startup['error']
            assert client.get('/api/sessions').status_code==503
            assert client.post('/api/sessions/start',json={'village_keys':['6/3/503'],'workers':7}).status_code==503
            assert not client.post('/api/ui/startup/retry').json()['ready']
            lock.release()
            assert client.post('/api/ui/startup/retry').json()['ready']
            assert client.get('/api/sessions').json()[0]['id']==state['id']
            assert client.post('/api/ui/startup/retry',headers={'Origin':'https://unrelated.example'}).status_code==403
    finally:lock.release()
