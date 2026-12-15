import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from src.english_labels import EnglishLabels
from src.portable_store import make_record, record_key, village_key
from src.presentation_api import artifact, manifest, check_local_action
from src.presentation_exports import prepare_exports


def sample():
    villages = [dict(district_code='6',district_name='District',tahasil_code='3',tahasil_name='Tahasil',village_code=str(i),village_name='Village '+str(i)) for i in (1,2)]
    state = {'id':'a'*32,'tasks':{},'villages':{}}
    latest = {}
    for village in villages:
        key = village_key(village)
        state['villages'][key] = {'village':village,'status':'discovered','count':1}
        task_key = record_key(village,'1')
        state['tasks'][task_key] = {'key':task_key,'village':village,'khata':'1','status':'done','attempts':1}
        latest[task_key] = make_record(village,'1',{'tenant':'Tenant','plots':[['10','','','1.00','']]},state['id'])
    return state,latest


def test_english_labels_enrich_copies_not_authoritative_identity(tmp_path):
    path=tmp_path/'names.json';path.write_text(json.dumps({'names':{'Village':'English Village'}}))
    labels=EnglishLabels(path);original={'village_name':'Village','village_code':'1'}
    enriched=labels.village(original)
    assert enriched['village_name_en']=='English Village' and original=={'village_name':'Village','village_code':'1'}


def test_both_export_layouts_preserve_records_and_keep_villages_distinct(tmp_path,monkeypatch):
    monkeypatch.setattr('src.presentation_exports.EnglishLabels',lambda:SimpleNamespace(names={'Village 1':'First Village','Village 2':'Second Village'},english=lambda n:{'Village 1':'First Village','Village 2':'Second Village'}[n]))
    state,latest=sample();before=copy.deepcopy((state,latest))
    combined=prepare_exports(tmp_path,state,latest,'combined')
    split=prepare_exports(tmp_path,state,latest,'per_village')
    assert len(combined['files'])==1 and len(split['files'])==2
    assert Path(split['bundle']['path']).is_file()
    for index,item in enumerate(split['files'],1):
        w=load_workbook(item['path'],read_only=True);rows=list(w['RoR Data'].values)
        assert rows[0][5]=='Village name (English)'
        assert len(rows)==2 and rows[1][4]=='Village '+str(index)
        assert rows[1][5] in ('First Village','Second Village')
        assert w.sheetnames==['RoR Data','Coverage','Unresolved'];w.close()
    assert (state,latest)==before


def test_export_keeps_unknown_discovery_separate_and_locked_file_does_not_change_capture(tmp_path,monkeypatch):
    state,latest=sample();v=state['villages']['6/3/2'];v.update(status='unresolved',count=None,error='Discovery failed')
    state['tasks'].pop('6/3/2/1');latest.pop('6/3/2/1')
    result=prepare_exports(tmp_path,state,latest,'per_village')
    w=load_workbook(result['files'][1]['path'],read_only=True)
    coverage=list(w['Coverage'].values)[1]
    assert coverage[3]=='unresolved' and coverage[4] is None
    assert len(list(w['Unresolved'].values))==2;w.close()
    before=copy.deepcopy(state)
    monkeypatch.setattr('src.presentation_exports.os.replace',lambda *_: (_ for _ in ()).throw(PermissionError('Locked file')))
    with pytest.raises(PermissionError):prepare_exports(tmp_path,state,latest,'combined')
    assert state==before


def test_local_open_rejects_cross_origin_unknown_files_and_tampered_paths(tmp_path):
    request=SimpleNamespace(headers={'origin':'https://unrelated.example'},base_url='http://127.0.0.1:8000/')
    with pytest.raises(HTTPException) as error:check_local_action(request)
    assert error.value.status_code==403
    with pytest.raises(HTTPException):artifact({'files':[]},'unknown')
    sid='a'*32;folder=tmp_path/'exports'/sid/'downloads'/'combined';folder.mkdir(parents=True)
    (folder/'manifest.json').write_text(json.dumps({'folder':str(folder),'files':[{'token':'bad','path':str(tmp_path/'outside.xlsx')}]}))
    with pytest.raises(HTTPException):manifest(SimpleNamespace(root=tmp_path),sid,'combined')


def test_saved_export_paths_follow_portable_folder_after_transfer(tmp_path):
    import shutil
    state,latest=sample()
    original=tmp_path/'original';moved=tmp_path/'moved'
    prepare_exports(original,state,latest,'per_village')
    shutil.copytree(original,moved)
    result=manifest(SimpleNamespace(root=moved),state['id'],'per_village')
    assert Path(result['folder']).is_relative_to(moved)
    for item in result['files']+[result['bundle']]:
        assert Path(item['path']).is_relative_to(moved) and Path(item['path']).is_file()


def test_open_actions_use_only_the_saved_file_and_folder(tmp_path,monkeypatch):
    import asyncio
    import os
    from src.presentation_api import open_saved,OpenChoice
    if os.name!='nt':pytest.skip('Windows open action')
    state,latest=sample();result=prepare_exports(tmp_path,state,latest,'combined')
    calls=[]
    monkeypatch.setattr('src.presentation_api.os.startfile',lambda path:calls.append(path))
    request=SimpleNamespace(headers={'origin':'http://127.0.0.1:8000'},base_url='http://127.0.0.1:8000/',app=SimpleNamespace(state=SimpleNamespace(controller=SimpleNamespace(root=tmp_path))))
    asyncio.run(open_saved(request,state['id'],OpenChoice(mode='combined',token='combined')))
    asyncio.run(open_saved(request,state['id'],OpenChoice(mode='combined',token='folder')))
    assert calls==[result['files'][0]['path'],result['folder']]
