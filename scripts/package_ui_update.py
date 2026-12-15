"""Package the UI update without copying or changing the running application's data."""
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.package_portable import package
from src.portable_store import FolderLock


def main():
    labels = json.loads((ROOT/'data/english_names.json').read_text(encoding='utf-8'))
    assert labels['complete'] and labels['village_names_complete'] == 51826
    previous = ROOT/'dist/BhulekhPortable-v4.0.0_20261002'
    staging = ROOT/'outputs/ui_release_input'
    staging.mkdir(parents=True, exist_ok=True)
    if (staging/'portable_data').exists(): raise ValueError('Staging already contains data; inspect it before repeating')
    lock = FolderLock(previous/'portable_data'); lock.acquire()
    try:
        shutil.copytree(previous/'portable_data', staging/'portable_data', ignore=shutil.ignore_patterns('.writer.lock','*.tmp'))
    finally: lock.release()
    for name in ('README.md','INSTRUCTIONS.md','INTEGRATION_HANDOFF.md','ARCHITECTURE.md'):
        shutil.copy2(ROOT/name, staging/name)
    executable = ROOT/'dist/BhulekhScraper-v4.0.0-ui1.exe'
    output = ROOT/'dist/BhulekhPortable-v4.0.0-ui1_20261002'
    result = package(staging, output, previous/'ms-playwright', executable)
    # Add the verification catalog and explain the snapshot before finalizing ZIP.
    shutil.copy2(ROOT/'odisha_bhulekh_codes.xlsx', output/'odisha_bhulekh_codes.xlsx')
    note = 'UI update; unchanged v4.0.0 engine. English labels cover all 51,826 catalog village entries.\nData in this full release is the closed 2 October v4.0.0 release snapshot.\nUPGRADING: close your app, replace its EXE only, and keep its existing portable_data and matching ms-playwright folders. Never overwrite newer data with this snapshot.\n'
    (output/'UI_UPDATE.txt').write_text(note, encoding='utf-8')
    metadata = json.loads((output/'RELEASE.json').read_text())
    metadata.update(ui_version='ui1', english_villages=51826, data_snapshot='closed v4.0.0 release, 2026-10-02')
    (output/'RELEASE.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    with zipfile.ZipFile(result['zip'], 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file in output.rglob('*'):
            if file.is_file(): archive.write(file, file.relative_to(output.parent))
    upgrade = ROOT/'dist/BhulekhUI-Upgrade-v4.0.0-ui1.zip'
    with zipfile.ZipFile(upgrade, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in (executable.name,'odisha_bhulekh_codes.xlsx','UI_UPDATE.txt','INSTRUCTIONS.md'):
            archive.write(output/name, name)
    with zipfile.ZipFile(ROOT/'handoff/BhulekhPortableBackend-v4.0.0.zip') as previous_bundle:
        sources = previous_bundle.namelist()
    sources += ['src/english_labels.py','src/presentation_api.py','src/presentation_exports.py',
                'data/english_names.json','scripts/build_english_catalog.py','scripts/package_ui_update.py',
                'scripts/verify_english_excel.py','scripts/preserve_catalog_structure.py','tests/test_presentation.py','BhulekhScraper-UI.spec',
                'build_ui_exe.bat','TODO_UI.md','notes/UI_DESIGN_PLAN.md','DESGIN CUES.md',
                'Minimal Village Dashboard Mockup.png','odisha_bhulekh_codes.xlsx',
                'archive/pre_ui_20261002_093745/odisha_bhulekh_codes.xlsx',
                'logs/ui_protected_baseline.json','logs/ui_excel_verification.json']
    handoff = ROOT/'handoff/BhulekhPortableBackend-v4.0.0-ui1.zip'
    with zipfile.ZipFile(handoff, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in dict.fromkeys(sources): archive.write(ROOT/name, name)
    print(json.dumps({'portable':result['zip'],'upgrade':str(upgrade),'handoff':str(handoff),
                      'exe_sha256':hashlib.sha256(executable.read_bytes()).hexdigest()},indent=2))


if __name__ == '__main__': main()
