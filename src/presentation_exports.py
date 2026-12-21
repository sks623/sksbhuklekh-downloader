"""Extra export layouts outside capture/retry scheduling and original exports."""
import concurrent.futures
import copy
import multiprocessing
import os
import re
import shutil
import zipfile
from pathlib import Path

from openpyxl import Workbook, load_workbook

from src.english_labels import EnglishLabels
from src.portable_export import export_session, natural
from src.portable_store import atomic_json, village_key


def _export_one_village(args):
    root, subset, latest_subset, path_str, english_names = args
    rows = export_session(root, subset, latest_subset, target=Path(path_str), english_names=english_names)['rows']
    return path_str, rows


def join_workbooks(files, output):
    """Stream already-formatted per-village workbooks into one combined Excel file."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    combined = Workbook(write_only=True)
    sheets = {}
    rows_total = 0
    for item in files:
        with Path(item['path']).open('rb') as handle:
            source = load_workbook(handle, read_only=True)
            try:
                for original in source:
                    rows = iter(original.values)
                    header = next(rows, None)
                    if header is None:
                        continue
                    if original.title not in sheets:
                        sheet = combined.create_sheet(original.title)
                        sheet.freeze_panes = 'A2'
                        sheet.append(header)
                        sheets[original.title] = sheet
                    target = sheets[original.title]
                    for row in rows:
                        target.append(row)
                        if original.title == 'RoR Data':
                            rows_total += 1
            finally:
                source.close()
    temporary = output.with_suffix('.tmp.xlsx')
    combined.save(temporary)
    with temporary.open('r+b') as handle:
        os.fsync(handle.fileno())
    os.replace(temporary, output)
    return rows_total


def prepare_exports(root, session, latest, mode, cached_files=None, bundle_single=True, bundle=True, skip_empty=False):
    if mode not in ('combined', 'per_village'):
        raise ValueError('Unknown export layout')
    base = Path(root) / 'exports' / session['id'] / 'downloads' / mode
    labels = EnglishLabels()
    english_names = labels.names
    cached_files = cached_files or {}
    tasks_by_village = {}
    for key, task in session['tasks'].items():
        tasks_by_village.setdefault(village_key(task['village']), {})[key] = task

    groups = sorted(session['villages'], key=natural)
    # Build per-village clean workbooks once (in parallel when multiple need rendering).
    per_village_base = Path(root) / 'exports' / session['id'] / 'downloads' / 'per_village'
    village_entries = []
    to_render = []
    for group in groups:
        village = session['villages'][group]['village']
        english = labels.english(village['village_name']) or 'Village'
        safe = re.sub(r'[^A-Za-z0-9_-]+', '_', english).strip('_')[:72]
        token = group.replace('/', '_')
        filename, display = f"{token}_{safe}.xlsx", f"{village['village_name']} ({english})"
        group_tasks = tasks_by_village.get(group, {})
        if skip_empty and (
            session['villages'][group].get('status') != 'discovered'
            or not any(t['status'] in ('done', 'reused') for t in group_tasks.values())
        ):
            continue
        path = (per_village_base if mode == 'combined' else base) / filename
        cached = cached_files.get(group)
        entry = {'token': token, 'name': filename, 'label': display, 'path': str(path.resolve()),
                 'rows': 0, 'village_key': group}
        if cached:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cached['path'], path)
            entry['rows'] = cached['rows']
        else:
            subset = {**session, 'tasks': group_tasks, 'villages': {group: session['villages'][group]}}
            latest_subset = {k: latest[k] for k in group_tasks if k in latest}
            to_render.append((entry, (str(root), subset, latest_subset, str(path), english_names)))
        village_entries.append(entry)

    if len(to_render) == 1:
        entry, args = to_render[0]
        _, rows = _export_one_village(args)
        entry['rows'] = rows
    elif len(to_render) > 1:
        if multiprocessing.current_process().daemon:
            # Daemon subprocesses cannot spawn child workers; render sequentially safely.
            for entry, args in to_render:
                _, rows = _export_one_village(args)
                entry['rows'] = rows
        else:
            max_workers = min(4, len(to_render), os.cpu_count() or 2)
            with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as pool:
                for entry, (_, rows) in zip(
                    (e for e, _ in to_render),
                    pool.map(_export_one_village, (a for _, a in to_render)),
                ):
                    entry['rows'] = rows

    if skip_empty:
        village_entries = [e for e in village_entries if int(e.get('rows', 0) or 0) > 0]

    if mode == 'combined':
        combined_path = base / 'All_villages.xlsx'
        if len(village_entries) == 1:
            combined_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(village_entries[0]['path'], combined_path)
            combined_rows = village_entries[0]['rows']
        elif village_entries:
            combined_rows = join_workbooks(village_entries, combined_path)
        else:
            combined_rows = export_session(root, session, latest, target=combined_path, english_names=english_names)['rows']
        files = [{'token': 'combined', 'name': 'All_villages.xlsx', 'label': 'All selected villages',
                  'path': str(combined_path.resolve()), 'rows': combined_rows, 'village_key': None}]
        result = {'mode': mode, 'folder': str(base.resolve()), 'files': files, 'village_files': village_entries}
    else:
        files = village_entries
        result = {'mode': mode, 'folder': str(base.resolve()), 'files': files}

    if bundle and mode == 'per_village' and (len(files) > 1 or bundle_single):
        result['bundle'] = bundle_exports(base, files)
    # Persist relative artifact paths so copying portable_data to another
    # computer does not leave stale absolute download/open targets.
    saved = copy.deepcopy(result)
    saved['folder'] = '.'
    for item in saved['files'] + ([saved['bundle']] if saved.get('bundle') else []) + saved.get('village_files', []):
        item['path'] = item['name']
    atomic_json(base / 'manifest.json', saved)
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
            result = prepare_exports(
                root, payload['session'], payload['latest'], payload['mode'],
                payload.get('cached_files'), payload.get('bundle_single', True),
                payload.get('bundle', True), payload.get('skip_empty', False),
            )
            replies.put((ident, True, result))
        except Exception as exc:
            replies.put((ident, False, f'{type(exc).__name__}: {exc}'))
