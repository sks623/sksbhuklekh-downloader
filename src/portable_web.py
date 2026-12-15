import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.catalog import Catalog
from src.config.settings import ASSET_ROOT, ROOT_DIR
from src.portable_controller import PortableConfig, PortableController


async def initialize_controller(app):
    """Startup/retry adapter only; the existing controller still owns the writer."""
    root=app.state.controller.root
    try:
        writer=app.state.controller.writer
        if writer is None or not writer.process.is_alive():
            await app.state.controller.open()
        legacy=ROOT_DIR/'database'/'scraping_progress.db'
        migration=json.loads((root/'migration.json').read_text()) if (root/'migration.json').exists() else {}
        if legacy.exists() and migration.get('schema_version',0)<2:
            result=await app.state.controller.writer.call('migrate',str(legacy),timeout=180)
            app.state.controller.latest=result.pop('latest')
        app.state.initialization_error=''
    except Exception as exc:
        app.state.initialization_error=str(exc)


@asynccontextmanager
async def lifespan(app):
    app.state.catalog=Catalog()
    root=Path(os.environ.get('BHULEKH_DATA_ROOT',str(ROOT_DIR/'portable_data')))
    app.state.controller=PortableController(root)
    app.state.initialization_error='Initializing the saved data folder'
    app.state.startup_lock=asyncio.Lock()
    await initialize_controller(app)
    yield
    await app.state.controller.close()


app=FastAPI(title='Bhulekh Portable Scraper',version='4.0.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory=ASSET_ROOT/'src'/'static'),name='static')

# Additive UI routes: original capture, session and export APIs stay intact.
from src.presentation_api import router as presentation_router
app.include_router(presentation_router)


@app.get('/api/ui/startup')
async def startup(request:Request):
    from src.startup_instances import APPLICATION,folder_identity
    root=request.app.state.controller.root
    return {'application':APPLICATION,'folder_id':folder_identity(root),'data_folder':str(root.resolve()),
            'ready':not bool(request.app.state.initialization_error),'error':request.app.state.initialization_error}


@app.get('/api/ui/startup/owner')
async def startup_owner(request:Request):
    from src.startup_instances import find_existing
    return {'url':await asyncio.to_thread(find_existing,request.app.state.controller.root)}


@app.post('/api/ui/startup/retry')
async def retry_startup(request:Request):
    from src.presentation_api import check_local_action
    check_local_action(request)
    lock=request.app.state.startup_lock
    if lock.locked():raise HTTPException(409,'Saved data is already being opened')
    async with lock:
        if request.app.state.initialization_error:
            await initialize_controller(request.app)
    return await startup(request)


class StartRequest(BaseModel):
    village_keys: list[str]=Field(min_length=1)
    workers: int=Field(7,ge=1,le=15)


class ResumeRequest(BaseModel):
    session_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    retry_unresolved: bool=False


def controller(request):
    if request.app.state.initialization_error:
        raise HTTPException(503,request.app.state.initialization_error)
    return request.app.state.controller


@app.get('/',response_class=HTMLResponse)
async def index():
    return (ASSET_ROOT/'src/templates/portable.html').read_text(encoding='utf-8')


@app.get('/api/catalog/districts')
async def districts(request:Request):
    return request.app.state.catalog.data['districts']


@app.get('/api/catalog/tahasils')
async def tahasils(request:Request,district_code:str):
    return [t for t in request.app.state.catalog.data['tahasils'] if t['district_code']==district_code]


@app.get('/api/catalog/villages')
async def villages(request:Request,district_code:str,tahasil_code:str):
    return request.app.state.catalog.villages(district_code,tahasil_code)


@app.get('/api/progress')
async def progress(request:Request):
    result=request.app.state.controller.progress()
    result['initialization_error']=request.app.state.initialization_error
    return result


@app.get('/api/sessions')
async def sessions(request:Request):
    ctl=controller(request)
    try: return await ctl.writer.call('sessions',timeout=10)
    except Exception as exc: raise HTTPException(503,str(exc))


@app.post('/api/sessions/start')
async def start(request:Request,payload:StartRequest):
    ctl=controller(request)
    try:
        selected=request.app.state.catalog.select(payload.village_keys)
        return {'session_id':await ctl.start(selected,PortableConfig(workers=payload.workers))}
    except ValueError as exc: raise HTTPException(409,str(exc))
    except Exception as exc: raise HTTPException(503,str(exc))


@app.post('/api/sessions/resume')
async def resume(request:Request,payload:ResumeRequest):
    try: return {'session_id':await controller(request).resume(payload.session_id,payload.retry_unresolved)}
    except (ValueError,KeyError) as exc: raise HTTPException(409,str(exc))
    except Exception as exc: raise HTTPException(503,str(exc))


@app.post('/api/sessions/pause')
async def pause(request:Request): return controller(request).request_stop(True)


@app.post('/api/sessions/stop')
async def stop(request:Request): return controller(request).request_stop()


@app.get('/api/events')
async def events(request:Request):
    async def stream():
        while not await request.is_disconnected():
            payload=request.app.state.controller.progress()
            payload['initialization_error']=request.app.state.initialization_error
            yield 'data: '+json.dumps(payload,ensure_ascii=False)+'\n\n'
            await asyncio.sleep(1)
    return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-cache'})


@app.get('/api/exports/{session_id}')
async def download(request:Request,session_id:str):
    import re
    if not re.fullmatch('[a-f0-9]{32}',session_id): raise HTTPException(400,'Invalid session identifier')
    path=controller(request).root/'exports'/session_id/'SORTED_ROR.xlsx'
    if not path.exists(): raise HTTPException(404,'Export is not ready')
    return FileResponse(path,filename=f'Bhulekh_{session_id[:8]}.xlsx')


@app.post('/api/exports/{session_id}/retry')
async def retry_export(request:Request,session_id:str):
    ctl=controller(request)
    import re
    if not re.fullmatch('[a-f0-9]{32}',session_id): raise HTTPException(400,'Invalid session identifier')
    if ctl.runner and not ctl.runner.done(): raise HTTPException(409,'Wait for the current run to settle')
    try:
        session=await ctl.writer.call('load',session_id)
        result=await ctl.writer.call('export',session,timeout=120)
        session['export']=result
        await ctl.writer.call('checkpoint',session)
        if ctl.session and ctl.session['id']==session_id:
            ctl.session['export']=result
            ctl.error=''
        return result
    except Exception as exc: raise HTTPException(503,str(exc))
