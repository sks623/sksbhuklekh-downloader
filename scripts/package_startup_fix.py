"""Package ui2 without reading or copying live captured data."""
import hashlib
import json
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def main():
    executable=ROOT/'dist/BhulekhScraper-v4.0.0-ui2.exe'
    assert executable.is_file(), 'Build the ui2 executable first'
    note=ROOT/'notes/UI2_UPDATE.txt'
    note.write_text(
        'Bhulekh v4.0.0-ui2: duplicate-launch and startup/session-history repair.\n'
        'Close the existing Bhulekh console before upgrading. Replace its EXE with '
        'BhulekhScraper-v4.0.0-ui2.exe in the SAME installation folder.\n'
        'Keep your existing portable_data and matching ms-playwright folders. '
        'This update contains no captured records and cannot replace saved data.\n'
        'Opening the installation again reuses its running dashboard. If an older '
        'window owns the data folder, close its console and use Retry connection. '
        'Do not delete the writer lock. New session remains the initial default.\n',encoding='utf-8')
    upgrade=ROOT/'dist/BhulekhUI-Upgrade-v4.0.0-ui2.zip'
    with zipfile.ZipFile(upgrade,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for file,name in ((executable,executable.name),(ROOT/'odisha_bhulekh_codes.xlsx','odisha_bhulekh_codes.xlsx'),
                          (note,'UI_UPDATE.txt'),(ROOT/'INSTRUCTIONS.md','INSTRUCTIONS.md')):
            archive.write(file,name)
    with zipfile.ZipFile(ROOT/'handoff/BhulekhPortableBackend-v4.0.0-ui1.zip') as previous:
        sources=previous.namelist()
    sources+=['src/startup_instances.py','tests/test_startup.py','TODO_STARTUP_FIX.md',
              'scripts/package_startup_fix.py','scripts/verify_startup_release.py','notes/UI2_UPDATE.txt']
    handoff=ROOT/'handoff/BhulekhPortableBackend-v4.0.0-ui2.zip'
    with zipfile.ZipFile(handoff,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for name in dict.fromkeys(sources):archive.write(ROOT/name,name)
    for path in (upgrade,handoff):
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            assert not any(name.startswith('portable_data/') for name in archive.namelist())
    print(json.dumps({'upgrade':str(upgrade),'handoff':str(handoff),
                      'exe_sha256':hashlib.sha256(executable.read_bytes()).hexdigest()},indent=2))


if __name__=='__main__':main()
