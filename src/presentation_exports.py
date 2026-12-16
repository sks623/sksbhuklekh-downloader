"""Extra export layouts outside capture/retry scheduling and original exports."""
import copy
import os
import re
import shutil
import zipfile
from pathlib import Path

from src.english_labels import EnglishLabels
from src.portable_export import export_session, natural
from src.portable_store import atomic_json, village_key


def prepare_exports(root, session, latest, mode, cached_files=None, bundle_single=True, bundle=True):
    if mode not in ('combined', 'per_village'):
        raise ValueError('Unknown export layout')
    base = Path(root) / 'exports' / session['id'] / 'downloads' / mode
    labels = EnglishLabels()
    files = []
    cached_files = cached_files or {}
    tasks_by_village = {}
    for key, task in session['tasks'].items():
        tasks_by_village.setdefault(village_key(task['village']), {})[key] = task
    groups = [None] if mode == 'combined' else sorted(session['villages'], key=natural)
    for group in groups:
        if group is None:
            filename, display, token = 'All_villages.xlsx', 'All selected villages', 'combined'
            subset = session
        else:
            village = session['villages'][group]['village']
            english = labels.english(village['village_name']) or 'Village'
            safe = re.sub(r'[^A-Za-z0-9_-]+', '_', english).strip('_')[:72]
            token = group.replace('/', '_')
            filename, display = f"{token}_{safe}.xlsx", f"{village['village_name']} ({english})"
            subset = {**session, 'tasks': tasks_by_village.get(group, {}),
                      'villages': {group: session['villages'][group]}}
        path = base / filename
        cached = cached_files.get(group)
        if cached:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cached['path'], path)
            rows = cached['rows']
        else:
            rows = export_session(root, subset, latest, target=path, english_names=labels.names)['rows']
        files.append({'token': token, 'name': filename, 'label': display, 'path': str(path.resolve()),
                      'rows': rows, 'village_key': group})
    result = {'mode': mode, 'folder': str(base.resolve()), 'files': files}
    if bundle and mode == 'per_village' and (len(files) > 1 or bundle_single):
        result['bundle'] = bundle_exports(base, files)
    # Persist relative artifact paths so copying portable_data to another
    # computer does not leave stale absolute download/open targets.
    saved = copy.deepcopy(result)
    saved['folder'] = '.'
    for item in saved['files']+([saved['bundle']] if saved.get('bundle') else []):
        item['path'] = item['name']
    atomic_json(base/'manifest.json', saved)
    return result


def bundle_exports(base, files):
    base.mkdir(parents=True, exist_ok=True)
    bundle = base / 'All_village_files.zip'
    temporary = bundle.with_suffix('.tmp.zip')
    # XLSX files are already compressed.
    with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_STORED) as archive:
        for item in files:
            archive.write(item['path'], item['name'])
    with temporary.open('r+b') as stream:
        os.fsync(stream.fileno())
    os.replace(temporary, bundle)
    return {'token': 'bundle', 'name': bundle.name, 'path': str(bundle.resolve())}


def presentation_child(commands, replies, gate, root):
    gate.wait()
    while True:
        ident, operation, payload = commands.get()
        try:
            if operation != 'prepare': raise ValueError('Unknown presentation operation')
            result = prepare_exports(root, payload['session'], payload['latest'], payload['mode'], payload.get('cached_files'), payload.get('bundle_single', True), payload.get('bundle', True))
            replies.put((ident, True, result))
        except Exception as exc:
            replies.put((ident, False, f'{type(exc).__name__}: {exc}'))
