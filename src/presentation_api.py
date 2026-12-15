"""UI-only catalog/export APIs. No capture or assignment behavior is changed."""
import asyncio
import copy
import json
import os
import re
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from src.english_labels import EnglishLabels
from src.portable_processes import ProcessClient
from src.presentation_exports import presentation_child
from src.portable_store import village_key, atomic_json

router = APIRouter(prefix='/api/ui')


class ExportChoice(BaseModel):
    mode: Literal['combined', 'per_village'] = 'combined'


class OpenChoice(ExportChoice):
    token: str = 'folder'


def validate_id(session_id):
    if not re.fullmatch('[a-f0-9]{32}', session_id): raise HTTPException(400, 'Invalid session identifier')


def check_local_action(request):
    origin = request.headers.get('origin')
    if origin and origin != str(request.base_url).rstrip('/'):
        raise HTTPException(403, 'Open files from the local dashboard only')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, 'Cross-site request denied')


@router.get('/sessions/{session_id}')
async def session_view(request: Request, session_id: str):
    validate_id(session_id)
    ctl = request.app.state.controller
    if ctl.session and ctl.session['id'] == session_id:
        state = ctl.session
        response = ctl.progress()
    else:
        try: state = await ctl.writer.call('load', session_id, timeout=10)
        except (KeyError, RuntimeError): raise HTTPException(404, 'Session not found')
        from src.dispatcher import Dispatcher
        response = {'session':{k:v for k,v in state.items() if k not in ('tasks','allocations','ready_villages','villages')}, 'metrics':Dispatcher(state).metrics(), 'workers':[], 'settling':False}
    summaries = {k: {'status':v['status'], 'count':v.get('count'), 'done':0, 'unresolved':0, 'workers':[]} for k,v in state['villages'].items()}
    for task in state['tasks'].values():
        entry = summaries[village_key(task['village'])]
        if task['status'] in ('done','reused'): entry['done'] += 1
        if task['status'] == 'unresolved': entry['unresolved'] += 1
        if task['status'] in ('inflight','saving') and task['owner'] not in entry['workers']: entry['workers'].append(task['owner'])
    response['village_summaries'] = summaries
    return response


def manifest(ctl, sid, mode):
    path = ctl.root/'exports'/sid/'downloads'/mode/'manifest.json'
    if not path.exists(): raise HTTPException(404, 'Prepare these files first')
    result = json.loads(path.read_text(encoding='utf-8'))
    # Validate persisted manifests too; never pass arbitrary paths to the OS.
    base = (ctl.root/'exports'/sid/'downloads'/mode).resolve()
    items = result['files']+([result['bundle']] if result.get('bundle') else [])
    for item in items:
        path = Path(item['path'])
        path = (path if path.is_absolute() else base/path).resolve()
        if not path.is_relative_to(base): raise HTTPException(400, 'Invalid export path')
        item['path'] = str(path)
    folder = Path(result['folder'])
    if (folder if folder.is_absolute() else base/folder).resolve() != base: raise HTTPException(400, 'Invalid export folder')
    result['folder'] = str(base)
    return result


@router.get('/exports/{session_id}/choice')
async def export_choice(request: Request, session_id: str):
    validate_id(session_id)
    path = request.app.state.controller.root/'exports'/session_id/'layout.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'mode':'combined'}


@router.post('/exports/{session_id}/choice')
async def save_export_choice(request: Request, session_id: str, payload: ExportChoice):
    validate_id(session_id);check_local_action(request)
    path = request.app.state.controller.root/'exports'/session_id/'layout.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, payload.model_dump())
    return payload.model_dump()


@router.get('/catalog/districts')
async def districts(request: Request):
    labels = EnglishLabels()
    return [labels.place(r) for r in request.app.state.catalog.data['districts']]


@router.get('/catalog/tahasils')
async def tahasils(request: Request, district_code: str):
    labels = EnglishLabels()
    return [labels.place(r) for r in request.app.state.catalog.data['tahasils'] if r['district_code'] == district_code]


@router.get('/catalog/villages')
async def villages(request: Request, district_code: str, tahasil_code: str):
    labels = EnglishLabels()
    return [labels.village(r) for r in request.app.state.catalog.villages(district_code, tahasil_code)]


@router.get('/exports/{session_id}')
async def outputs(request: Request, session_id: str, mode: Literal['combined','per_village'] = 'combined'):
    validate_id(session_id)
    try: return manifest(request.app.state.controller, session_id, mode)
    except HTTPException as exc:
        if exc.status_code == 404: return {'mode': mode, 'files': [], 'folder': ''}
        raise


@router.post('/exports/{session_id}/prepare')
async def prepare(request: Request, session_id: str, payload: ExportChoice):
    validate_id(session_id);check_local_action(request)
    ctl = request.app.state.controller
    lock = getattr(request.app.state, 'presentation_lock', None)
    if lock is None:
        lock = request.app.state.presentation_lock = asyncio.Lock()
    if lock.locked(): raise HTTPException(409, 'An export is already being prepared')
    async with lock:
        if ctl.runner and not ctl.runner.done(): raise HTTPException(409, 'Wait for scraping and durable writes to finish')
        child = None
        try:
            session = await ctl.writer.call('load', session_id, timeout=10)
            if session['status'] not in ('completed','completed_with_unresolved','stopped','paused'):
                raise HTTPException(409, 'This session is still running')
            keys = {t['key'] for t in session['tasks'].values() if t['status'] in ('done','reused')}
            records = {k: copy.deepcopy(ctl.latest[k]) for k in keys if k in ctl.latest}
            child = ProcessClient(presentation_child, str(ctl.root))
            # Large village exports get an explicit bounded deadline. This
            # process owns no browser and never occupies the capture writer.
            result = await child.call('prepare', {'session':session, 'latest':records, 'mode':payload.mode}, timeout=300)
            return result
        except HTTPException: raise
        except Exception as exc: raise HTTPException(503, 'Records remain saved. Export failed: '+str(exc))
        finally:
            if child: child.kill()


def artifact(result, token):
    items = result['files']+([result['bundle']] if result.get('bundle') else [])
    item = next((f for f in items if f['token'] == token), None)
    if not item: raise HTTPException(404, 'Unknown export file')
    if not Path(item['path']).is_file(): raise HTTPException(404, 'Saved export file is missing')
    return item


@router.get('/exports/{session_id}/download/{token}')
async def download(request: Request, session_id: str, token: str, mode: Literal['combined','per_village'] = 'combined'):
    validate_id(session_id)
    item = artifact(manifest(request.app.state.controller,session_id,mode),token)
    return FileResponse(item['path'], filename=item['name'])


@router.post('/exports/{session_id}/open')
async def open_saved(request: Request, session_id: str, payload: OpenChoice):
    validate_id(session_id);check_local_action(request)
    result = manifest(request.app.state.controller,session_id,payload.mode)
    path = result['folder'] if payload.token == 'folder' else artifact(result,payload.token)['path']
    if os.name != 'nt': raise HTTPException(501, 'Opening local files is supported by the Windows application')
    try: await asyncio.to_thread(os.startfile, path)
    except OSError as exc: raise HTTPException(503, 'Could not open this path: '+str(exc))
    return {'opened':True,'path':path}
