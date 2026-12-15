import hashlib
import json
import zipfile
from pathlib import Path
import pytest
from src.bundled_runtime import BundledRuntime,digest


def bundle(tmp_path):
    assets=tmp_path/'assets';assets.mkdir()
    files={'chromium-1/chrome-win/chrome.exe':b'compatible browser','ffmpeg-1/ffmpeg.exe':b'media'}
    payload=assets/'browser-runtime.zip'
    with zipfile.ZipFile(payload,'w') as archive:
        for name,data in files.items():archive.writestr(name,data)
    manifest={'runtime_id':'test-win64-1','payload':payload.name,'payload_sha256':digest(payload),
              'files':[{'path':name,'size':len(data),'sha256':hashlib.sha256(data).hexdigest()} for name,data in files.items()]}
    (assets/'runtime_manifest.json').write_text(json.dumps(manifest))
    return assets,files


def runtime(assets,root):return BundledRuntime(assets,root,report=lambda *a,**k:None)


def test_cold_install_and_warm_reuse_do_not_download_or_reextract(tmp_path,monkeypatch):
    assets,files=bundle(tmp_path);root=tmp_path/'recipient'
    monkeypatch.setattr('src.bundled_runtime.subprocess.run',lambda *a,**k:pytest.fail('Unexpected download'))
    path,action=runtime(assets,root).ensure()
    assert action=='restored' and all((path/name).read_bytes()==data for name,data in files.items())
    timestamps={name:(path/name).stat().st_mtime_ns for name in files}
    monkeypatch.setattr(BundledRuntime,'restore',lambda *a:pytest.fail('Warm launch installed again'))
    assert runtime(assets,root).ensure()==(path,'reused')
    assert timestamps=={name:(path/name).stat().st_mtime_ns for name in files}


def test_existing_compatible_runtime_is_used_without_installing(tmp_path,monkeypatch):
    assets,files=bundle(tmp_path);existing=tmp_path/'already-installed'
    for name,data in files.items():
        path=existing/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    monkeypatch.setattr(BundledRuntime,'restore',lambda *a:pytest.fail('Compatible runtime was reinstalled'))
    root=tmp_path/'new-app'
    assert runtime(assets,root).ensure([existing])==(existing,'reused')
    assert not (root/'ms-playwright').exists()


def test_missing_and_same_size_changed_files_repaired_without_touching_healthy_files(tmp_path):
    assets,files=bundle(tmp_path);root=tmp_path/'recipient';path,_=runtime(assets,root).ensure()
    media=path/'ffmpeg-1/ffmpeg.exe';media_stamp=media.stat().st_mtime_ns
    browser=path/'chromium-1/chrome-win/chrome.exe';browser.unlink()
    assert runtime(assets,root).ensure()[1]=='restored'
    assert media.stat().st_mtime_ns==media_stamp
    browser.write_bytes(b'x'*len(files['chromium-1/chrome-win/chrome.exe']))
    assert runtime(assets,root).ensure()[1]=='restored'
    assert browser.read_bytes()==files['chromium-1/chrome-win/chrome.exe']
    assert media.stat().st_mtime_ns==media_stamp


def test_failed_extraction_is_resumable_and_preserves_unrelated_data(tmp_path,monkeypatch):
    assets,files=bundle(tmp_path);root=tmp_path/'recipient';root.mkdir()
    (root/'records.jsonl').write_text('existing record')
    import src.bundled_runtime as module
    real_replace=module.os.replace
    def fail(source,target):
        if Path(target).name=='chrome.exe':raise PermissionError('Locked browser')
        return real_replace(source,target)
    monkeypatch.setattr(module.os,'replace',fail)
    with pytest.raises(PermissionError):runtime(assets,root).ensure()
    monkeypatch.setattr(module.os,'replace',real_replace)
    assert runtime(assets,root).ensure()[1]=='restored'
    assert (root/'records.jsonl').read_text()=='existing record'


def test_bad_manifest_paths_and_expired_setup_are_bounded(tmp_path):
    assets,_=bundle(tmp_path);path=assets/'runtime_manifest.json';manifest=json.loads(path.read_text())
    manifest['files'][0]['path']='../outside.exe';path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):runtime(assets,tmp_path/'recipient')
    manifest['files'][0]['path']='chromium-1/chrome-win/chrome.exe';path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError,match='timed out'):BundledRuntime(assets,tmp_path/'recipient',timeout=-1).ensure()
