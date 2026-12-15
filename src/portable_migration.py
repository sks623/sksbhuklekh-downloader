"""One-time, read-only SQLite import. SQLite is never used by normal runs."""
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from src.portable_store import atomic_json, make_record


def import_sqlite(store, source, catalog):
    source = Path(source)
    report_path = store.root / 'migration.json'
    if not source.exists(): return {'status':'no legacy database'}
    # Online backup to memory provides a coherent read-only view even with WAL.
    reader = sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)
    conn=sqlite3.connect(':memory:')
    try: reader.backup(conn)
    finally: reader.close()
    conn.row_factory=sqlite3.Row
    expected=conn.execute('SELECT COUNT(*) FROM ror_records').fetchone()[0]
    plot_columns=[r[1] for r in conn.execute('PRAGMA table_info(plot_records)')]
    if not plot_columns: raise ValueError('Legacy plot table is missing')
    plot_rows=conn.execute('SELECT * FROM plot_records ORDER BY id').fetchall()
    plots={}
    for row in plot_rows:
        r=dict(row)
        plots.setdefault(r['ror_record_id'],[]).append([r.get(k,'') or '' for k in ('plot_number','kisam','kisam_details','area','remarks')])
    sql='''SELECT r.*,k.option_value,k.option_text,k.scraped_date,v.dropdown_value vcode,t.dropdown_value tcode
           FROM ror_records r JOIN khatiyans k ON k.id=r.khatiyan_id
           JOIN villages v ON v.id=r.village_id JOIN tahasils t ON t.id=r.tahasil_id ORDER BY r.id'''
    count=0; migrated_plots=0; verified=0; batch=[]; digest=hashlib.sha256(); checks=[]
    try:
        for row in conn.execute(sql):
            r=dict(row); key='6/'+str(r['tcode'])+'/'+str(r['vcode'])
            village=catalog.by_key.get(key)
            if village is None: raise ValueError(f'Legacy village not in bundled catalog: {key}')
            # KhatiyanUnicode returns displayed Unicode identifiers; old option
            # values can contain a portal-specific legacy character encoding.
            khata=r['khatiyan_text'] or r['option_text'] or r['option_value']
            if khata is None or not str(khata).strip(): raise ValueError(f'Legacy record {r["id"]} has no verified khata identifier')
            original=json.loads(r['raw_json']) if r.get('raw_json') else {}
            displayed=original.get('displayed_identity',{})
            expected_identity={'district':village['district_name'],'tahasil':village['tahasil_name'],'village':village['village_name'],'khata':str(khata).strip()}
            identity_verified=all(k in displayed and re.sub(r'\s+','',str(displayed[k]))==re.sub(r'\s+','',value) for k,value in expected_identity.items())
            verified+=identity_verified
            data={k:r.get(k,'') or '' for k in ('tenant','water_tax','rent','cess','other_cess','description','special_case','publication_date','tax_date')}
            data['plots']=plots.get(r['id'],[])
            data['displayed_identity']=displayed
            data['requested_identity']=expected_identity
            from src.direct_browser import direct_url
            data['source_url']=original.get('source_url') or direct_url(village,r['option_value'] or khata)
            timestamp=r['scraped_at'] or r['scraped_date']
            payload=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))
            version=hashlib.sha256(('legacy-v2:'+str(r['id'])+':'+payload).encode()).hexdigest()
            item=make_record(village,khata,data,'legacy-import',timestamp=timestamp or 'unknown',version_id=version)
            if not timestamp: item['fetched_at']=None
            item['legacy_id']=r['id']
            item['identity_verified']=identity_verified
            if not identity_verified:item['identity_verification_error']='Legacy result lacks complete matching displayed identity; refresh before reuse'
            item['legacy_option_value']=r['option_value']
            batch.append(item); checks.append((item['record_key'],version,len(data['plots'])))
            digest.update(version.encode()); count+=1; migrated_plots+=len(data['plots'])
            if len(batch)==50: store.save_records(batch); batch=[]
        if batch: store.save_records(batch)
        if count!=expected or migrated_plots!=len(plot_rows): raise ValueError('Legacy migration counts did not match')
        if any(version not in store.versions for _,version,_ in checks): raise ValueError('Migration version verification failed')
        report={'schema_version':2,'status':'verified','records':count,'plots':migrated_plots,'identity_verified':verified,'requires_identity_refresh':count-verified,'checksum':digest.hexdigest(),'source':str(source),'source_modified':False}
        atomic_json(report_path,report)
        return report
    finally: conn.close()
