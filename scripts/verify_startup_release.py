"""Bounded frozen-launch checks against isolated data, with owned-process cleanup."""
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen
import psutil

ROOT=Path(__file__).resolve().parents[1]


def main():
    executable=ROOT/'dist/BhulekhScraper-v4.0.0-ui2.exe'
    env=dict(os.environ,BHULEKH_DATA_ROOT=str(ROOT/'portable_data'))
    result=subprocess.run([str(executable),'--no-open'],env=env,capture_output=True,text=True,timeout=45)
    assert result.returncode==0 and 'already running: http://127.0.0.1:8000' in result.stdout,result.stdout+result.stderr
    print('Frozen duplicate launch reused the live dashboard.',flush=True)
    isolated=ROOT/'outputs/frozen_startup_ui2'
    env['BHULEKH_DATA_ROOT']=str(isolated)
    log=ROOT/'logs/frozen_startup_ui2.log'
    with log.open('w',encoding='utf-8') as output:
        process=subprocess.Popen([str(executable),'--no-open'],env=env,stdout=output,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+45
            state=None
            while time.monotonic()<deadline:
                if process.poll() is not None:raise RuntimeError(log.read_text())
                try:
                    with urlopen('http://127.0.0.1:8001/api/ui/startup',timeout=1) as response:state=json.load(response)
                    if state.get('ready') and Path(state['data_folder']).resolve()==isolated.resolve():break
                except OSError:pass
                time.sleep(.25)
            assert state and state['ready'] and Path(state['data_folder']).resolve()==isolated.resolve(),state
            with urlopen('http://127.0.0.1:8001/api/sessions',timeout=5) as response:assert json.load(response)==[]
            with urlopen('http://127.0.0.1:8001/api/ui/catalog/districts',timeout=5) as response:
                catalog=json.load(response)
            assert len(catalog)==30 and all(row.get('english_name') for row in catalog)
            with urlopen('http://127.0.0.1:8001/',timeout=5) as response:assert b'startupRecovery' in response.read()
            print('Frozen cold startup, writer, recovery UI, empty history and English catalog passed.',flush=True)
        finally:
            try:
                owner=psutil.Process(process.pid)
                for child in reversed(owner.children(recursive=True)):
                    try:child.kill()
                    except psutil.NoSuchProcess:pass
                owner.kill()
            except psutil.NoSuchProcess:pass
            process.wait(timeout=10)


if __name__=='__main__':main()
