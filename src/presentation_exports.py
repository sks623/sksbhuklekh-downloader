"""Extra export layouts outside capture/retry scheduling and original exports."""
import copy
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

from src.english_labels import EnglishLabels
from src.portable_export import export_session, natural
from src.portable_store import atomic_json, village_key


def english_workbook(source, target, names):
    # Production export adapter extends existing openpyxl output with one
    # display column; it never edits the capture data or original export.
    from openpyxl import load_workbook, Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    reader = load_workbook(source, read_only=True)
    workbook = Workbook(write_only=True)
    count = 0
    try:
        for old in reader:
            sheet = workbook.create_sheet(old.title)
            index = 4 if old.title == 'RoR Data' else 0
            sheet.freeze_panes = 'A2'
            for row_index, values in enumerate(old.values):
                row = list(values)
                english = 'Village name (English)' if row_index == 0 else names.get(str(row[index]), '')
                row.insert(index+1, english)
                if row_index == 0:
                    cells = []
                    for value in row:
                        cell = WriteOnlyCell(sheet, value=value)
                        cell.font = Font(name='Calibri', size=11, bold=True, color='FFFDF9')
                        cell.fill = PatternFill('solid', fgColor='2D2926')
                        cells.append(cell)
                    sheet.append(cells)
                else:
                    sheet.append(row)
                    if old.title == 'RoR Data': count += 1
            sheet.column_dimensions['A'].width = 24
            sheet.column_dimensions['B' if index == 0 else 'F'].width = 28
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.tmp.xlsx')
        workbook.save(temporary)
        with temporary.open('r+b') as stream: os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        reader.close()
    return count


def prepare_exports(root, session, latest, mode):
    if mode not in ('combined', 'per_village'): raise ValueError('Unknown export layout')
    root = Path(root)
    base = root/'exports'/session['id']/'downloads'/mode
    labels = EnglishLabels()
    files = []
    # Retain every selected village, including unknown discovery failures.
    groups = [None] if mode == 'combined' else sorted(session['villages'], key=natural)
    with tempfile.TemporaryDirectory(prefix='bhulekh-export-') as temporary:
        for group in groups:
            subset = copy.copy(session)
            subset['tasks'] = {k: t for k, t in session['tasks'].items() if group is None or village_key(t['village']) == group}
            subset['villages'] = {k: v for k, v in session['villages'].items() if group is None or k == group}
            subset['id'] = 'render'
            rendered = export_session(temporary, subset, latest)
            if group is None:
                filename, display, token = 'All_villages.xlsx', 'All selected villages', 'combined'
            else:
                village = session['villages'][group]['village']
                english = labels.english(village['village_name']) or 'Village'
                safe = re.sub(r'[^A-Za-z0-9_-]+', '_', english).strip('_')[:72]
                token = group.replace('/', '_')
                filename, display = f'{token}_{safe}.xlsx', f"{village['village_name']} ({english})"
            path = base/filename
            rows = english_workbook(rendered['path'], path, labels.names)
            files.append({'token': token, 'name': filename, 'label': display, 'path': str(path.resolve()), 'rows': rows})
    result = {'mode': mode, 'folder': str(base.resolve()), 'files': files}
    if mode == 'per_village':
        bundle = base/'All_village_files.zip'
        temporary = bundle.with_suffix('.tmp.zip')
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
            for item in files: archive.write(item['path'], item['name'])
        with temporary.open('r+b') as stream: os.fsync(stream.fileno())
        os.replace(temporary, bundle)
        result['bundle'] = {'token': 'bundle', 'name': bundle.name, 'path': str(bundle.resolve())}
    # Persist relative artifact paths so copying portable_data to another
    # computer does not leave stale absolute download/open targets.
    saved = copy.deepcopy(result)
    saved['folder'] = '.'
    for item in saved['files']+([saved['bundle']] if saved.get('bundle') else []):
        item['path'] = item['name']
    atomic_json(base/'manifest.json', saved)
    return result


def presentation_child(commands, replies, gate, root):
    gate.wait()
    while True:
        ident, operation, payload = commands.get()
        try:
            if operation != 'prepare': raise ValueError('Unknown presentation operation')
            result = prepare_exports(root, payload['session'], payload['latest'], payload['mode'])
            replies.put((ident, True, result))
        except Exception as exc:
            replies.put((ident, False, f'{type(exc).__name__}: {exc}'))
