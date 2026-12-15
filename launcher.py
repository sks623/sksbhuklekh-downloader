"""Portable v4 entry point; optional single-file managed browser setup."""
import asyncio
import json
import multiprocessing
import os
import socket
import sys
import threading
import time
import webbrowser
from urllib.error import URLError
from urllib.request import urlopen
from pathlib import Path

def app_root():
    return Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent

def open_url(url):
    assets=Path(getattr(sys,'_MEIPASS',app_root()))
    if getattr(sys,'frozen',False) and (assets/'assets/packaging/runtime_manifest.json').is_file():
        from src.bundled_runtime import open_dashboard
        open_dashboard(url)
    else:webbrowser.open(url)

def find_free_port(host,preferred_port):
    for port in range(preferred_port,preferred_port+20):
        with socket.socket() as sock:
            try: sock.bind((host,port)); return port
            except OSError: pass
    raise RuntimeError('No local dashboard port is available')

def open_when_ready(url,deadline=240):
    end=time.monotonic()+deadline
    while time.monotonic()<end:
        try:
            with urlopen(url+'/api/progress',timeout=.5) as response:
                state=json.load(response)
            if 'session' in state and 'workers' in state:
                open_url(url)
                return True
        except (OSError,URLError,ValueError):pass
        time.sleep(.2)
    return False

def main():
    multiprocessing.freeze_support()
    root=app_root()
    os.environ.setdefault('BHULEKH_ROOT',str(root))
    if getattr(sys,'frozen',False):
        from src.bundled_runtime import configure_runtime
        try:configure_runtime(root,Path(getattr(sys,'_MEIPASS',root)))
        except Exception as exc:
            text='Browser setup could not finish. '+str(exc)+'\n\nKeep the EXE in a writable folder and try again. Your saved records are unchanged.'
            print(text,flush=True)
            if '--no-open' not in sys.argv and '--self-test' not in sys.argv:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None,text,'Bhulekh startup',0x10)
            raise SystemExit(1)
    if not os.environ.get('PLAYWRIGHT_BROWSERS_PATH'):
        local=root/'ms-playwright'
        cached=Path(os.environ.get('LOCALAPPDATA',''))/'ms-playwright'
        os.environ['PLAYWRIGHT_BROWSERS_PATH']=str(local if local.exists() else cached)
    if '--self-test' in sys.argv:
        from src.catalog import Catalog
        from src.portable_processes import ProcessClient,browser_child,writer_child
        import tempfile
        async def check():
            with tempfile.TemporaryDirectory(prefix='bhulekh-v4-check-') as folder:
                writer=ProcessClient(writer_child,folder)
                try: await writer.call('open',timeout=30)
                finally: writer.kill()
                if '--self-test-browser' in sys.argv:
                    browser=ProcessClient(browser_child)
                    try: await browser.call('start',timeout=20)
                    finally: await browser.close()
        asyncio.run(check())
        print(json.dumps({'version':'4.0.0','self_test':'passed','villages':len(Catalog().by_key),'browser_test':'passed' if '--self-test-browser' in sys.argv else 'not requested'}))
        return
    # Reopening the same installation should reuse its dashboard instead of
    # launching a second server that cannot acquire the existing writer lock.
    from src.startup_instances import find_existing
    existing=find_existing(Path(os.environ.get('BHULEKH_DATA_ROOT',str(root/'portable_data'))))
    if existing:
        print(f'Bhulekh is already running: {existing}',flush=True)
        if '--no-open' not in sys.argv: open_url(existing)
        return
    import uvicorn
    port=find_free_port('127.0.0.1',8000)
    url=f'http://127.0.0.1:{port}'
    print(f'Bhulekh Portable v4.0 - {url} | Data: {root / "portable_data"}',flush=True)
    if '--no-open' not in sys.argv: threading.Thread(target=open_when_ready,args=(url,),daemon=True).start()
    uvicorn.run('src.web:app',host='127.0.0.1',port=port,reload=False)

if __name__=='__main__': main()
