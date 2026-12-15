"""Build a version-locked embedded Chromium ZIP and a verifiable runtime manifest."""
import argparse
import hashlib
import json
import zipfile
from importlib.metadata import version
from pathlib import Path
from playwright._impl._driver import compute_driver_executable

ROOT=Path(__file__).resolve().parents[1]


def build(cache,output):
    cache,output=Path(cache),Path(output);output.mkdir(parents=True,exist_ok=True)
    _,cli=compute_driver_executable()
    registry=json.loads((Path(cli).parent/'browsers.json').read_text())['browsers']
    folders=[('chromium_headless_shell' if item['name']=='chromium-headless-shell' else item['name'])+'-'+item['revision']
             for item in registry if item['name'] in ('chromium','chromium-headless-shell','ffmpeg','winldd')]
    for folder in folders:
        if not (cache/folder).is_dir():raise FileNotFoundError(f'Install matching Playwright browsers before building: {cache/folder}')
    files=[];payload=output/'browser-runtime.zip'
    with zipfile.ZipFile(payload,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as bundle:
        for folder in folders:
            for file in sorted((cache/folder).rglob('*')):
                if not file.is_file():continue
                relative=file.relative_to(cache).as_posix()
                with file.open('rb') as source:sha=hashlib.file_digest(source,'sha256').hexdigest()
                files.append({'path':relative,'size':file.stat().st_size,'sha256':sha})
                bundle.write(file,relative)
    with payload.open('rb') as source:sha=hashlib.file_digest(source,'sha256').hexdigest()
    result={'schema_version':1,'app_id':'BhulekhScraper','state_folder':'.bhulekh-runtime','runtime_id':'playwright-'+version('playwright')+'-win64-'+sha[:12],
            'playwright_version':version('playwright'),'payload':payload.name,'payload_sha256':sha,
            'unpacked_size':sum(item['size'] for item in files),'folders':folders,'files':files}
    (output/'runtime_manifest.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({'payload_bytes':payload.stat().st_size,'unpacked_bytes':result['unpacked_size'],'files':len(files),'folders':folders}))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=ROOT/'assets/packaging')
    options=parser.parse_args();build(options.cache,options.output)
