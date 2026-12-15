"""Test the EXE alone with developer paths and browser caches removed from its environment."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen
import psutil

ROOT=Path(__file__).resolve().parents[1]


def main():
    recipient=ROOT/'outputs'/('single_exe_recipient_'+time.strftime('%Y%m%d_%H%M%S'))
    if recipient.exists():raise RuntimeError('Use a new isolated recipient path; do not overwrite an earlier test')
    recipient.mkdir()
    executable=recipient/'BhulekhScraper.exe'
    shutil.copy2(ROOT/'dist/BhulekhScraper-v4.0.0-single.exe',executable)
    env=dict(os.environ)
    for name in ('BHULEKH_ROOT','BHULEKH_DATA_ROOT','PLAYWRIGHT_BROWSERS_PATH'):env.pop(name,None)
    env.update(PATH=os.path.join(os.environ.get('SystemRoot',r'C:\Windows'),'System32'),LOCALAPPDATA=str(recipient/'empty_local_appdata'),
               PLAYWRIGHT_DOWNLOAD_HOST='http://127.0.0.1:9',PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT='1000')
    measurements={}
    def smoke(label):
        start=time.monotonic()
        result=subprocess.run([str(executable),'--self-test','--self-test-browser'],cwd=recipient,env=env,capture_output=True,text=True,timeout=180)
        (ROOT/'logs'/('single_exe_'+label+'.log')).write_text(result.stdout+result.stderr,encoding='utf-8')
        assert result.returncode==0 and '"browser_test": "passed"' in result.stdout,result.stdout+result.stderr
        assert 'Downloading' not in result.stdout and 'downloaded' not in result.stdout
        measurements[label]=round(time.monotonic()-start,3)
        print(label+': '+str(measurements[label])+' seconds; browser/writer passed',flush=True)
        return result.stdout
    assert 'restoring' in smoke('cold')
    cache=recipient/'ms-playwright'
    stamps={str(file.relative_to(cache)):file.stat().st_mtime_ns for file in cache.rglob('*') if file.is_file()}
    assert 'no installation or download needed' in smoke('warm')
    assert stamps=={str(file.relative_to(cache)):file.stat().st_mtime_ns for file in cache.rglob('*') if file.is_file()}
    target=next(cache.glob('chromium_headless_shell-*/chrome-headless-shell-win*/chrome-headless-shell.exe'))
    assert target.resolve().is_relative_to(recipient.resolve())
    target.unlink()  # Owned, generated test runtime only; the embedded copy restores it.
    assert 'restoring 1 missing' in smoke('missing_browser_repair')
    assert all((cache/file).stat().st_mtime_ns==stamp for file,stamp in stamps.items() if cache/file!=target)
    log=ROOT/'logs/single_exe_server.log'
    with log.open('w',encoding='utf-8') as output:
        process=subprocess.Popen([str(executable),'--no-open'],cwd=recipient,env=env,stdout=output,stderr=subprocess.STDOUT)
        try:
            url=None;startup={};deadline=time.monotonic()+90
            while time.monotonic()<deadline:
                if process.poll() is not None:raise RuntimeError(log.read_text())
                match=re.search(r'Bhulekh Portable v4\.0 - (http://127\.0\.0\.1:\d+)',log.read_text())
                if match:
                    url=match.group(1)
                    try:
                        with urlopen(url+'/api/ui/startup',timeout=1) as response:startup=json.load(response)
                        if startup['ready']:break
                    except OSError:pass
                time.sleep(.25)
            assert url and startup['ready'] and Path(startup['data_folder']).resolve()==(recipient/'portable_data').resolve()
            with urlopen(url+'/api/sessions',timeout=5) as response:assert json.load(response)==[]
            with urlopen(url+'/api/ui/catalog/districts',timeout=5) as response:
                districts=json.load(response)
                assert len(districts)==30 and all(row.get('english_name') for row in districts)
            duplicate=subprocess.run([str(executable),'--no-open'],cwd=recipient,env=env,capture_output=True,text=True,timeout=90)
            assert duplicate.returncode==0 and 'already running: '+url in duplicate.stdout,duplicate.stdout+duplicate.stderr
            print('Fresh empty dashboard, English catalog and duplicate launch passed.',flush=True)
        finally:
            try:
                owner=psutil.Process(process.pid)
                for child in reversed(owner.children(recursive=True)):
                    try:child.kill()
                    except psutil.NoSuchProcess:pass
                owner.kill()
            except psutil.NoSuchProcess:pass
            process.wait(timeout=10)
    from PyInstaller.archive.readers import CArchiveReader
    contents=CArchiveReader(str(executable)).toc
    assert 'assets/packaging/browser-runtime.zip' in {name.replace('\\','/') for name in contents}
    assert not any('portable_data/' in name.replace('\\','/') or 'scraping_progress.db' in name for name in contents)
    import pefile
    pe=pefile.PE(str(executable),fast_load=False)
    assert any(entry.id==14 for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries)
    result={'exe':str(executable),'bytes':executable.stat().st_size,'sha256':hashlib.sha256(executable.read_bytes()).hexdigest(),
            'measurements_seconds':measurements,'all_checks':'passed','embedded_icon':True,'bundled_records':False,
            'environment':'Same Windows x64 computer, isolated empty folder/cache and System32-only PATH; download endpoint blocked',
            'different_computer_tested':False}
    (ROOT/'logs/single_exe_verification.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':main()
