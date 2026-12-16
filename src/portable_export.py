import os
import re
from pathlib import Path
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from src.portable_store import date, IST, village_key


def natural(value):
    return tuple((0,int(p)) if p.isdigit() else (1,p.casefold()) for p in re.split(r'(\d+)', str(value)))


def export_session(root, session, latest, *, target=None, english_names=None):
    path = Path(target) if target else Path(root) / 'exports' / session['id'] / 'SORTED_ROR.xlsx'
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('RoR Data')
    fields = ['tenant','water_tax','rent','cess','other_cess','description','special_case','publication_date','tax_date']
    def append(sheet, values, village_column, header=False):
        if english_names is not None:
            label = 'Village name (English)' if header else english_names.get(str(values[village_column]), '')
            values.insert(village_column + 1, label)
            if header:
                sheet.freeze_panes = 'A2'
                sheet.column_dimensions['A'].width = 24
                sheet.column_dimensions['B' if village_column == 0 else 'F'].width = 28
                cells = []
                for value in values:
                    cell = WriteOnlyCell(sheet, value=value)
                    cell.font = Font(name='Calibri', size=11, bold=True, color='FFFDF9')
                    cell.fill = PatternFill('solid', fgColor='2D2926')
                    cells.append(cell)
                values = cells
        sheet.append(values)

    append(sheet, ['District','District code','Tahasil','Tahasil code','Village','Village code','Khata','Fetched at IST',*fields,'Plot','Kisam','Kisam details','Area','Remarks'], 4, header=True)
    tasks = sorted(session['tasks'].values(), key=lambda t: (natural(t['village']['district_code']), natural(t['village']['tahasil_code']), natural(t['village']['village_code']), natural(t['khata'].strip())))
    rows = 0
    for task in tasks:
        if task['status'] not in ('done','reused'): continue
        item = latest.get(task['key'])
        if not item: raise ValueError('Committed record missing during export')
        v,d = item['village'],item['data']
        stamp = date(item.get('fetched_at'))
        head = [v['district_name'],v['district_code'],v['tahasil_name'],v['tahasil_code'],v['village_name'],v['village_code'],item['khata'],stamp.astimezone(IST).strftime('%d/%m/%Y %H:%M:%S IST') if stamp else '',*[d.get(k,'') for k in fields]]
        for plot in sorted(d.get('plots',[]), key=lambda p: natural(p[0])) or [['']*5]:
            values = head + plot
            # Portal text must never turn into spreadsheet formulas.
            append(sheet, ["'"+s if isinstance(s,str) and s.startswith(('=','+','-','@')) else s for s in values], 4); rows += 1
    coverage = workbook.create_sheet('Coverage')
    append(coverage, ['Village','Code','Discovery status','Known total','Saved','Reused','Unresolved','Remaining','Error'], 0, header=True)
    tasks_by_village = {}
    for task in tasks:
        tasks_by_village.setdefault(village_key(task['village']), []).append(task)
    for key, village in session['villages'].items():
        grouped = tasks_by_village.get(key, [])
        counts = {s: sum(t['status']==s for t in grouped) for s in ('done','reused','unresolved')}
        append(coverage, [village['village']['village_name'],key,village['status'],village.get('count'),counts['done'],counts['reused'],counts['unresolved'],len(grouped)-sum(counts.values()),village.get('error','')], 0)
    unresolved = workbook.create_sheet('Unresolved')
    append(unresolved, ['Village','Code','Khata','Status','Attempts','Error'], 0, header=True)
    for t in tasks:
        if t['status'] not in ('done','reused'):
            append(unresolved, [t['village']['village_name'],village_key(t['village']),t['khata'].strip(),t['status'],t['attempts'],t.get('error','')], 0)
    for key,v in session['villages'].items():
        if v['status']=='unresolved': append(unresolved, [v['village']['village_name'],key,'Unknown','Discovery unresolved',0,v.get('error','')], 0)
    temporary = path.with_suffix('.tmp.xlsx')
    workbook.save(temporary)
    with temporary.open('r+b') as handle: os.fsync(handle.fileno())
    os.replace(temporary,path)
    return {'path': str(path), 'rows':rows}
