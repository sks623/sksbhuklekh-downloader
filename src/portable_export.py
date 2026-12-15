import os
import re
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from src.portable_store import date, IST, village_key


def natural(value):
    return tuple((0,int(p)) if p.isdigit() else (1,p.casefold()) for p in re.split(r'(\d+)', str(value)))


def export_session(root, session, latest):
    folder = Path(root) / 'exports' / session['id']; folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'SORTED_ROR.xlsx'
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('RoR Data')
    fields = ['tenant','water_tax','rent','cess','other_cess','description','special_case','publication_date','tax_date']
    sheet.append(['District','District code','Tahasil','Tahasil code','Village','Village code','Khata','Fetched at IST',*fields,'Plot','Kisam','Kisam details','Area','Remarks'])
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
            sheet.append(["'"+s if isinstance(s,str) and s.startswith(('=','+','-','@')) else s for s in values]); rows += 1
    coverage = workbook.create_sheet('Coverage')
    coverage.append(['Village','Code','Discovery status','Known total','Saved','Reused','Unresolved','Remaining','Error'])
    for key, village in session['villages'].items():
        grouped = [t for t in tasks if village_key(t['village']) == key]
        counts = {s: sum(t['status']==s for t in grouped) for s in ('done','reused','unresolved')}
        coverage.append([village['village']['village_name'],key,village['status'],village.get('count'),counts['done'],counts['reused'],counts['unresolved'],len(grouped)-sum(counts.values()),village.get('error','')])
    unresolved = workbook.create_sheet('Unresolved')
    unresolved.append(['Village','Code','Khata','Status','Attempts','Error'])
    for t in tasks:
        if t['status'] not in ('done','reused'):
            unresolved.append([t['village']['village_name'],village_key(t['village']),t['khata'].strip(),t['status'],t['attempts'],t.get('error','')])
    for key,v in session['villages'].items():
        if v['status']=='unresolved': unresolved.append([v['village']['village_name'],key,'Unknown','Discovery unresolved',0,v.get('error','')])
    temporary = folder / 'SORTED_ROR.tmp.xlsx'
    workbook.save(temporary)
    with temporary.open('r+b') as handle: os.fsync(handle.fileno())
    os.replace(temporary,path)
    return {'path': str(path), 'rows':rows}
