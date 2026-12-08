import hashlib
import json
import multiprocessing
import os
import re
import uuid
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field
from typing import Literal
from .store import DATA, ROOT, connect, get, update
from .worker import execute


@asynccontextmanager
async def lifespan(app):
    with connect() as db:
        db.execute("UPDATE jobs SET status='error',error='Server restarted during job; retry analysis or build.' WHERE status IN ('analyzing','building')")
    app.state.pool = ProcessPoolExecutor(max_workers=2,mp_context=multiprocessing.get_context('spawn'))
    yield
    app.state.pool.shutdown(wait=True,cancel_futures=True)


app = FastAPI(title='YUINSWORKS AI CAD',lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1','testserver'])


@app.middleware('http')
async def local_requests(request, call_next):
    # Reject browser writes initiated by other websites to this local service.
    origin = request.headers.get('origin')
    if request.method not in ('GET','HEAD','OPTIONS') and origin and origin not in (
        'http://127.0.0.1:8300','http://localhost:8300','http://127.0.0.1:5173','http://localhost:5173'):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail':'Local dashboard origin required'},status_code=403)
    return await call_next(request)


def job(job_id):
    if not re.fullmatch('[a-f0-9]{32}',job_id): raise HTTPException(404,'Unknown job')
    try: return get(job_id)
    except KeyError: raise HTTPException(404,'Unknown job')


def enqueue(job_id,action,options=None):
    future = app.state.pool.submit(execute,job_id,action,options)
    def finished(f):
        if f.exception(): update(job_id,'error',error=str(f.exception()))
    future.add_done_callback(finished)


@app.get('/api/health')
def health():
    return {'name':app.title,'cad_engine':'CadQuery / OpenCascade','geomagic_target':'Design X 2022.0','integration':'STEP file import'}


@app.get('/api/jobs')
def jobs():
    with connect() as db:
        return [dict(row) for row in db.execute('SELECT id,name,status,error,updated FROM jobs ORDER BY updated DESC')]


@app.post('/api/jobs',status_code=202)
async def upload(file: UploadFile):
    suffix = os.path.splitext(file.filename or '')[1].lower()
    if suffix not in ('.stl','.obj','.ply'): raise HTTPException(400,'Choose STL, OBJ or PLY')
    identifier = uuid.uuid4().hex
    directory = DATA/identifier; directory.mkdir()
    source = 'original'+suffix
    digest = hashlib.sha256(); size = 0
    with (directory/source).open('wb') as stream:
        while chunk := await file.read(1024*1024):
            size += len(chunk)
            if size > 200*1024*1024:
                stream.close(); (directory/source).unlink(); directory.rmdir()
                raise HTTPException(413,'Limit: 200 MiB')
            digest.update(chunk); stream.write(chunk)
    payload = dict(source=source,sha256=digest.hexdigest(),bytes=size)
    with connect() as db:
        db.execute('INSERT INTO jobs(id,name,status,payload) VALUES(?,?,?,?)',
                   (identifier,os.path.basename(file.filename),'analyzing',json.dumps(payload)))
    enqueue(identifier,'analyze')
    return {'id':identifier}


@app.get('/api/jobs/{job_id}')
def detail(job_id:str): return job(job_id)


@app.post('/api/jobs/{job_id}/analyze',status_code=202)
def retry(job_id:str):
    current = job(job_id)
    if current['status'] in ('analyzing','building'): raise HTTPException(409,'Job busy')
    payload = current['payload']
    for key in ('analysis','planes','plan','cad','deviation','progress'): payload.pop(key,None)
    update(job_id,'analyzing',payload); enqueue(job_id,'analyze')
    return {'status':'analyzing'}


class Build(BaseModel):
    units: Literal['mm','cm','m','inch']
    plane_id: int = Field(ge=0)
    thickness_mm: float = Field(gt=0,le=10000,allow_inf_nan=False)


class Reconstruction(BaseModel):
    units: Literal['mm','cm','m','inch']
    scope: Literal['all_scanned_surfaces']
    tolerance_mm: float = Field(default=.3,ge=.05,le=2,allow_inf_nan=False)
    patch_size_mm: float = Field(default=15,ge=3,le=40,allow_inf_nan=False)


@app.post('/api/jobs/{job_id}/reconstruct',status_code=202)
def reconstruct_scan(job_id:str,request:Reconstruction):
    current=job(job_id)
    if current['status'] not in ('review','error','cad_review','approved'):
        raise HTTPException(409,'Wait for scan analysis or the active worker')
    if 'analysis' not in current['payload']: raise HTTPException(409,'Analyze the scan first')
    payload=current['payload']
    for key in ('plan','cad','deviation','progress'): payload.pop(key,None)
    payload['confirmed_units']=request.units
    update(job_id,'building',payload)
    enqueue(job_id,'reconstruct',request.model_dump())
    return {'status':'building','scope':request.scope,'complete_cover_certified':False}


@app.post('/api/jobs/{job_id}/build',status_code=202)
def build(job_id:str, request:Build):
    current = job(job_id)
    if current['status'] not in ('review','error','cad_review','approved'): raise HTTPException(409,'Analyze first; wait for active jobs')
    if not any(p['id']==request.plane_id for p in current['payload'].get('planes',[])):
        raise HTTPException(400,'Select a detected plane')
    payload = current['payload']
    for key in ('plan','cad','deviation','progress'): payload.pop(key,None)
    update(job_id,'building',payload); enqueue(job_id,'build',request.model_dump())
    return {'status':'building'}


@app.post('/api/jobs/{job_id}/approve')
def approve(job_id:str):
    if job(job_id)['status'] != 'cad_review': raise HTTPException(409,'Generate and review CAD first')
    update(job_id,'approved')
    return {'status':'approved'}


@app.get('/api/jobs/{job_id}/files/{name}')
def download(job_id:str,name:str):
    current = job(job_id)
    allowed = {'preview.stl','cad.stl','job.log','plan.json',current['payload']['source']}
    if current['payload'].get('cad',{}).get('model_type')=='surface_candidate':
        allowed |= {'surface_patches.json','reconstruction_report.json'}
    if current['status']=='approved': allowed |= {'model.step'}
    if name not in allowed: raise HTTPException(403,'Review and approve CAD before final export')
    path = DATA/job_id/name
    if not path.is_file(): raise HTTPException(404,'File not ready')
    return FileResponse(path,filename=name)


app.mount('/',StaticFiles(directory=ROOT/'frontend'/'dist',html=True,check_dir=False),name='dashboard')
