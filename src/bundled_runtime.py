"""One-file runtime setup only: reuse compatible files, restore missing files locally."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath


def digest(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle,'sha256').hexdigest()


def save_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix='.tmp') as handle:
        temporary=Path(handle.name)
        handle.write(json.dumps(value,separators=(',',':')).encode());handle.flush();os.fsync(handle.fileno())
    try:os.replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)


@contextmanager
def setup_lock(path,deadline):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as handle:
        handle.seek(0)
        if not handle.read(1):handle.write(b'0');handle.flush()
        while True:
            handle.seek(0)
            try:
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic()>=deadline:raise RuntimeError('Another runtime setup did not finish. Close that application and try again.')
                time.sleep(.1)
        try:yield
        finally:
            handle.seek(0)
            if os.name=='nt':msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(handle.fileno(),fcntl.LOCK_UN)


class BundledRuntime:
    def __init__(self,assets,root,timeout=180,report=print):
        self.assets,self.root=Path(assets),Path(root)
        self.manifest=json.loads((self.assets/'runtime_manifest.json').read_text(encoding='utf-8'))
        state_folder=self.manifest.get('state_folder','.sks-runtime')
        if Path(state_folder).name!=state_folder or state_folder in ('.','..'):
            raise ValueError('Invalid runtime state folder')
        self.state=self.root/state_folder/self.manifest['runtime_id']
        self.deadline=time.monotonic()+timeout
        self.report=report
        for entry in self.manifest['files']:
            relative=PurePosixPath(entry['path'])
            if relative.is_absolute() or '..' in relative.parts or '\\' in str(relative) or ':' in str(relative):
                raise ValueError('Invalid runtime resource path')

    def check_deadline(self):
        if time.monotonic()>=self.deadline:raise RuntimeError('Browser setup timed out. Restart the application to resume setup.')

    def inspect(self,base,receipt):
        bad,known=[],{}
        for entry in self.manifest['files']:
            self.check_deadline()
            path=base/entry['path']
            try:
                stat=path.stat();stamp=[stat.st_size,stat.st_mtime_ns]
                if not path.is_file() or stat.st_size!=entry['size']:bad.append(entry);continue
                if receipt.get(entry['path'])!=stamp and digest(path)!=entry['sha256']:bad.append(entry);continue
                known[entry['path']]=stamp
            except OSError:bad.append(entry)
        return bad,known

    def receipt(self,base):
        try:
            value=json.loads((self.state/'ready.json').read_text())
            return value['files'] if value['path']==str(base.resolve()) else {}
        except (OSError,ValueError,KeyError):return {}

    def remember(self,base,known):
        save_json(self.state/'ready.json',{'runtime_id':self.manifest['runtime_id'],'path':str(base.resolve()),'files':known})

    def restore(self,base,bad):
        payload=self.assets/self.manifest['payload']
        self.report(f'Preparing browser: restoring {len(bad)} missing or damaged files. Please keep this window open.',flush=True)
        required=sum(entry['size'] for entry in bad)
        base.mkdir(parents=True,exist_ok=True)
        if shutil.disk_usage(base).free<required+100*1024*1024:
            raise RuntimeError('Not enough free disk space for browser setup. Move the EXE to a writable folder with more free space.')
        if not payload.is_file() or digest(payload)!=self.manifest['payload_sha256']:
            self.report('Embedded browser resources are unavailable. Downloading the matching browser once…',flush=True)
            from playwright._impl._driver import compute_driver_executable
            node,cli=compute_driver_executable()
            env=dict(os.environ,PLAYWRIGHT_BROWSERS_PATH=str(base))
            env.setdefault('PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT','30000')
            subprocess.run([str(node),str(cli),'install','chromium'],env=env,check=True,timeout=max(1,self.deadline-time.monotonic()))
            return 'downloaded'
        with zipfile.ZipFile(payload) as archive:
            for entry in bad:
                self.check_deadline()
                path=base/entry['path'];path.parent.mkdir(parents=True,exist_ok=True)
                info=archive.getinfo(entry['path'])
                if info.file_size!=entry['size']:raise RuntimeError('Invalid embedded browser resource')
                temporary=None
                try:
                    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix='.tmp') as target:
                        temporary=Path(target.name)
                        with archive.open(info) as source:shutil.copyfileobj(source,target,1024*1024)
                        target.flush();os.fsync(target.fileno())
                    if digest(temporary)!=entry['sha256']:raise RuntimeError('Browser resource checksum failed')
                    os.replace(temporary,path)
                finally:
                    if temporary:temporary.unlink(missing_ok=True)
        return 'restored'

    def ensure(self,candidates=()):
        self.root.mkdir(parents=True,exist_ok=True)
        with setup_lock(self.state.parent/'setup.lock',self.deadline):
            own=self.root/'ms-playwright'
            for candidate in dict.fromkeys([*(Path(p) for p in candidates),own]):
                if not candidate.is_dir():continue
                bad,known=self.inspect(candidate,self.receipt(candidate))
                if not bad:
                    self.remember(candidate,known)
                    self.report('Matching browser is ready; no installation or download needed.',flush=True)
                    return candidate,'reused'
            bad,known=self.inspect(own,self.receipt(own))
            action=self.restore(own,bad)
            bad,known=self.inspect(own,{})
            if bad:raise RuntimeError('Browser setup is incomplete. Restart the application to repair it.')
            self.remember(own,known)
            self.report('Browser is ready. Future launches will reuse these files.',flush=True)
            return own,action


def configure_runtime(root,assets):
    """Only the single-file distribution supplies this manifest; source UI stays unchanged."""
    assets=Path(assets)/'assets/packaging'
    if not (assets/'runtime_manifest.json').is_file():return None
    if os.name!='nt' or sys.maxsize<=2**32 or sys.getwindowsversion().major<10:
        raise RuntimeError('This build requires Windows 10/11 64-bit. Use the Windows x64 release on a compatible computer.')
    candidates=[Path(root)/'ms-playwright']
    existing=os.environ.get('PLAYWRIGHT_BROWSERS_PATH')
    if existing and existing!='0':candidates.append(Path(existing))
    local=os.environ.get('LOCALAPPDATA')
    if local:candidates.append(Path(local)/'ms-playwright')
    path,action=BundledRuntime(assets,root).ensure(candidates)
    os.environ['PLAYWRIGHT_BROWSERS_PATH']=str(path.resolve())
    return {'path':str(path.resolve()),'action':action}


def open_dashboard(url):
    """Use the default browser, with bundled Chromium as a no-system-browser fallback."""
    import webbrowser
    if webbrowser.open(url):return
    root=Path(os.environ['PLAYWRIGHT_BROWSERS_PATH'])
    browser=next(root.glob('chromium-*/chrome-win*/chrome.exe'),None)
    if browser is None:raise RuntimeError('No dashboard browser is available')
    subprocess.Popen([str(browser),'--app='+url,'--user-data-dir='+str(root.parent/'dashboard_profile')],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
