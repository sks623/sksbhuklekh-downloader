import os
import re
from pathlib import Path
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from src.portable_store import date, IST, village_key
from src.ror_parser import is_junk_plot_row


def natural(value):
    return tuple((0,int(p)) if p.isdigit() else (1,p.casefold()) for p in re.split(r'(\d+)', str(value)))


def _escape_formula(value):
    return "'" + value if isinstance(value, str) and value.startswith(('=', '+', '-', '@')) else value


def export_session(root, session, latest, *, target=None, english_names=None):
    path = Path(target) if target else Path(root) / 'exports' / session['id'] / 'SORTED_ROR.xlsx'
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('RoR Data')
    fields = ('tenant','water_tax','rent','cess','other_cess','description','special_case','publication_date','tax_date')
    has_english = english_names is not None
    header_font = Font(name='Calibri', size=11, bold=True, color='FFFDF9')
    header_fill = PatternFill('solid', fgColor='2D2926')

    def append_header(target_sheet, values, village_column):
        if has_english:
            values = list(values)
            values.insert(village_column + 1, 'Village name (English)')
            target_sheet.freeze_panes = 'A2'
            target_sheet.column_dimensions['A'].width = 24
            target_sheet.column_dimensions['B' if village_column == 0 else 'F'].width = 28
            cells = []
            for value in values:
                cell = WriteOnlyCell(target_sheet, value=value)
                cell.font = header_font
                cell.fill = header_fill
                cells.append(cell)
            target_sheet.append(cells)
        else:
            target_sheet.append(values)

    def append_row(target_sheet, values, village_column):
        if has_english:
            label = english_names.get(str(values[village_column]), '')
            values.insert(village_column + 1, label)
        target_sheet.append(values)

    append_header(sheet, ['District','District code','Tahasil','Tahasil code','Village','Village code','Khata','Fetched at IST',*fields,'Plot','Kisam','Kisam details','Area','Remarks'], 4)
    tasks = sorted(session['tasks'].values(), key=lambda t: (natural(t['village']['district_code']), natural(t['village']['tahasil_code']), natural(t['village']['village_code']), natural(t['khata'].strip())))
    rows = 0
    empty_plots = [['', '', '', '', '']]
    for task in tasks:
        if task['status'] not in ('done','reused'): continue
        item = latest.get(task['key'])
        if not item: raise ValueError('Committed record missing during export')
        v, d = item['village'], item['data']
        stamp = date(item.get('fetched_at'))
        v_name = v['village_name']
        if has_english:
            head = [
                _escape_formula(v['district_name']), _escape_formula(v['district_code']),
                _escape_formula(v['tahasil_name']), _escape_formula(v['tahasil_code']),
                _escape_formula(v_name), _escape_formula(english_names.get(str(v_name), '')),
                _escape_formula(v['village_code']), _escape_formula(item['khata']),
                stamp.astimezone(IST).strftime('%d/%m/%Y %H:%M:%S IST') if stamp else '',
                *(_escape_formula(d.get(k, '')) for k in fields),
            ]
        else:
            head = [
                _escape_formula(v['district_name']), _escape_formula(v['district_code']),
                _escape_formula(v['tahasil_name']), _escape_formula(v['tahasil_code']),
                _escape_formula(v_name), _escape_formula(v['village_code']),
                _escape_formula(item['khata']),
                stamp.astimezone(IST).strftime('%d/%m/%Y %H:%M:%S IST') if stamp else '',
                *(_escape_formula(d.get(k, '')) for k in fields),
            ]
        raw_plots = [p for p in d.get('plots', []) if not is_junk_plot_row(p)]
        plots = sorted(raw_plots, key=lambda p: natural(p[0])) if raw_plots else empty_plots
        for plot in plots:
            if len(plot) < 5:
                plot = (list(plot) + ['', '', '', '', ''])[:5]
            sheet.append(head + [_escape_formula(s) for s in plot[:5]])
            rows += 1
    coverage = workbook.create_sheet('Coverage')
    append_header(coverage, ['Village','Code','Discovery status','Known total','Saved','Reused','Unresolved','Remaining','Error'], 0)
    tasks_by_village = {}
    for task in tasks:
        tasks_by_village.setdefault(village_key(task['village']), []).append(task)
    for key, village in session['villages'].items():
        grouped = tasks_by_village.get(key, [])
        counts = {s: sum(t['status']==s for t in grouped) for s in ('done','reused','unresolved')}
        append_row(coverage, [village['village']['village_name'],key,village['status'],village.get('count'),counts['done'],counts['reused'],counts['unresolved'],len(grouped)-sum(counts.values()),village.get('error','')], 0)
    unresolved = workbook.create_sheet('Unresolved')
    append_header(unresolved, ['Village','Code','Khata','Status','Attempts','Error'], 0)
    for t in tasks:
        if t['status'] not in ('done','reused'):
            append_row(unresolved, [t['village']['village_name'],village_key(t['village']),t['khata'].strip(),t['status'],t['attempts'],t.get('error','')], 0)
    for key,v in session['villages'].items():
        if v['status']=='unresolved': append_row(unresolved, [v['village']['village_name'],key,'Unknown','Discovery unresolved',0,v.get('error','')], 0)
    temporary = path.with_suffix('.tmp.xlsx')
    workbook.save(temporary)
    with temporary.open('r+b') as handle: os.fsync(handle.fileno())
    os.replace(temporary,path)
    return {'path': str(path), 'rows':rows}
