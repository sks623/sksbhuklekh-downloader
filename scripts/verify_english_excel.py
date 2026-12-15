"""Read-only verification of English additions and all original catalog cells."""
import hashlib
import copy
import json
import sys
from pathlib import Path
import openpyxl

ROOT = Path(__file__).resolve().parents[1]


def verify(candidate, original):
    labels = json.loads((ROOT/'data/english_names.json').read_text(encoding='utf-8'))
    source = json.loads((ROOT/'data/odisha_catalog.json').read_text(encoding='utf-8'))
    assert labels['complete']
    assert labels['source_sha256'] == hashlib.sha256((ROOT/'data/odisha_catalog.json').read_bytes()).hexdigest()
    assert all(labels['names'].get(v['village_name']) for v in source['villages'])
    before = openpyxl.load_workbook(original, read_only=True)
    after = openpyxl.load_workbook(candidate, read_only=True)
    try:
        assert before.sheetnames == after.sheetnames
        for old in before:
            new = after[old.title]
            for row_number, (old_row,new_row) in enumerate(zip(old.values,new.values),1):
                preserved = tuple(new_row[:old.max_column])
                preserved += (None,)*(old.max_column-len(preserved))
                assert preserved == tuple(old_row), (old.title,row_number,'original values changed')
            assert sum(1 for _ in new.values) >= sum(1 for _ in old.values)
        counts = {}
        for name,col,count in [('Districts',2,30),('Tahasils',4,317),('Villages',6,51826)]:
            rows = list(after[name].values)
            assert len(rows) == count+1
            assert rows[0][col].endswith('(English)')
            for index,row in enumerate(rows[1:],2):
                assert row[col] == labels['names'][row[col-1]], (name,index,'English name mismatch')
            counts[name] = count
    finally: before.close();after.close()
    # Verify original styling, filters, panes and hidden-row layout separately.
    before = openpyxl.load_workbook(original)
    after = openpyxl.load_workbook(candidate)
    for old in before:
        new = after[old.title]
        assert old.freeze_panes == new.freeze_panes, (old.title,'freeze panes changed')
        assert str(old.auto_filter.filterColumn) == str(new.auto_filter.filterColumn), (old.title,'filter criteria changed')
        for row in old:
            for cell in row:
                other = new[cell.coordinate]
                for attribute in ('font','fill','border','alignment','number_format','protection'):
                    assert copy.copy(getattr(cell,attribute)) == copy.copy(getattr(other,attribute)), (old.title,cell.coordinate,attribute,'original style changed')
        for number,dimension in old.row_dimensions.items():
            assert dimension.hidden == new.row_dimensions[number].hidden, (old.title,number,'hidden row changed')
    before.close();after.close()
    baseline = json.loads((ROOT/'logs/ui_protected_baseline.json').read_text())
    assert all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h for p,h in baseline['hashes'].items())
    return {'english_counts':counts,'all_original_values_styles_and_layout':'preserved','protected_core_files':len(baseline['hashes'])}


if __name__ == '__main__':
    candidate = Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'odisha_bhulekh_codes.xlsx'
    original = ROOT/'archive/pre_ui_20261002_093745/odisha_bhulekh_codes.xlsx'
    report = verify(candidate, original)
    (ROOT/'logs/ui_excel_verification.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
