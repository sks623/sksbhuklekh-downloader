"""Bundle an already built EXE, matching Chromium, and a closed JSON data folder."""
import argparse
import hashlib
import json
import os
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from src.portable_store import FolderLock, atomic_json


def package(root, output, browser_cache, executable):
    root,output,browser_cache,executable=map(Path,(root,output,browser_cache,executable))
    if output.exists():raise ValueError('Release folder already exists; choose a new output path')
    if not executable.is_file():raise FileNotFoundError(executable)
    from playwright._impl._driver import compute_driver_executable
    _,driver_cli=compute_driver_executable()
    browsers=json.loads((Path(driver_cli).parent/'browsers.json').read_text())['browsers']
    wanted=[f"{b['name'].replace('-','_') if b['name']=='chromium-headless-shell' else b['name']}-{b['revision']}" for b in browsers if b['name'] in ('chromium','chromium-headless-shell','ffmpeg')]
    # Windows uses this spelling for the headless shell cache directory.
    for name in wanted:
        if not (browser_cache/name).is_dir():raise FileNotFoundError(f'Matching Chromium runtime missing: {browser_cache/name}')
    lock=FolderLock(root/'portable_data');lock.acquire()
    try:
        output.mkdir(parents=True)
        shutil.copy2(executable,output/executable.name)
        for name in wanted:shutil.copytree(browser_cache/name,output/'ms-playwright'/name)
        for folder in browser_cache.glob('winldd-*'):shutil.copytree(folder,output/'ms-playwright'/folder.name)
        shutil.copytree(root/'portable_data',output/'portable_data',ignore=shutil.ignore_patterns('.writer.lock','*.tmp'))
        for name in ('README.md','INSTRUCTIONS.md','INTEGRATION_HANDOFF.md','ARCHITECTURE.md'):shutil.copy2(root/name,output/name)
        report={'version':'4.0.0','built_at':datetime.now(timezone.utc).isoformat(),'executable':executable.name,
                'executable_sha256':hashlib.sha256(executable.read_bytes()).hexdigest(),'browser_folders':wanted,
                'data_format':'JSON Lines; no SQLite runtime','copy_requires_app_closed':True}
        atomic_json(output/'RELEASE.json',report)
    finally:lock.release()
    archive=output.parent/(output.name+'.zip')
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as bundle:
        for path in output.rglob('*'):
            if path.is_file():bundle.write(path,path.relative_to(output.parent))
    return {'folder':str(output.resolve()),'zip':str(archive.resolve()),**report}


def main():
    root=Path(__file__).resolve().parents[1]
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=root/'dist'/('BhulekhPortable-v4.0.0_'+datetime.now().strftime('%Y%m%d')))
    p.add_argument('--browser-cache',type=Path,default=Path(os.environ.get('LOCALAPPDATA',''))/'ms-playwright')
    p.add_argument('--executable',type=Path,default=root/'dist'/'BhulekhScraper-v4.0.0.exe')
    args=p.parse_args()
    print(json.dumps(package(root,args.output,args.browser_cache,args.executable),indent=2))


if __name__=='__main__':main()
