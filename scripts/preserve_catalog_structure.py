"""Graft artifact-authored English cells into the original XLSX package.

The artifact export is the authoring source. Original XML parts, styles,
filters, panes, hidden rows, hyperlinks and metadata remain authoritative.
"""
from copy import deepcopy
from pathlib import Path
import zipfile
from lxml import etree as E

ROOT=Path(__file__).resolve().parents[1]
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
Q=lambda name:'{'+NS+'}'+name


def main():
    original=ROOT/'archive/pre_ui_20261002_093745/odisha_bhulekh_codes.xlsx'
    authored=ROOT/'outputs/odisha_bhulekh_codes_ENGLISH.tmp.xlsx'
    target=ROOT/'outputs/odisha_bhulekh_codes_VERIFIED.tmp.xlsx'
    with zipfile.ZipFile(original) as old,zipfile.ZipFile(authored) as new:
        strings=[]
        if 'xl/sharedStrings.xml' in new.namelist():
            strings=[''.join(item.itertext()) for item in E.fromstring(new.read('xl/sharedStrings.xml'))]
        changed={}
        for number,col,last in [(1,'C',31),(2,'E',318),(3,'G',51827),(4,None,13)]:
            name=f'xl/worksheets/sheet{number}.xml'
            tree=E.fromstring(old.read(name));generated=E.fromstring(new.read(name))
            rows={int(r.get('r')):r for r in tree.find(Q('sheetData'))}
            for row in generated.find(Q('sheetData')):
                row_number=int(row.get('r'))
                for cell in row:
                    coordinate=cell.get('r')
                    if not ((col and coordinate.startswith(col)) or (col is None and row_number in (12,13))):continue
                    copy=deepcopy(cell)
                    # New English cells reuse the adjacent original formatting;
                    # existing style IDs and every original cell stay intact.
                    existing=rows.get(row_number)
                    if existing is None:
                        existing=E.SubElement(tree.find(Q('sheetData')),Q('row'),r=str(row_number));rows[row_number]=existing
                    adjacent=next((c for c in existing if col and c.get('r')==chr(ord(col)-1)+str(row_number)),None)
                    copy.attrib.pop('s',None)
                    if adjacent is not None and adjacent.get('s'):copy.set('s',adjacent.get('s'))
                    if copy.get('t')=='s':
                        value=strings[int(copy.find(Q('v')).text)]
                        copy.remove(copy.find(Q('v')));copy.set('t','inlineStr')
                        E.SubElement(E.SubElement(copy,Q('is')),Q('t')).text=value
                    existing.append(copy)
            dimension=tree.find(Q('dimension'))
            if dimension is not None:dimension.set('ref',f'A1:{col or "D"}{last}')
            if col:
                cols=tree.find(Q('cols'))
                if cols is None:
                    cols=E.Element(Q('cols'));tree.insert(list(tree).index(tree.find(Q('sheetData'))),cols)
                E.SubElement(cols,Q('col'),min=str(ord(col)-64),max=str(ord(col)-64),width='30',customWidth='1')
                auto_filter=tree.find(Q('autoFilter'))
                if auto_filter is not None:auto_filter.set('ref',f'A1:{col}{last}')
            changed[name]=E.tostring(tree,encoding='utf-8')
        with zipfile.ZipFile(target,'w') as output:
            for info in old.infolist():output.writestr(info,changed.get(info.filename,old.read(info.filename)))
    print(target)


if __name__=='__main__':main()
