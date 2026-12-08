"""Scan Prep web UI (port 8600): upload scans, clean + align, check/fix alignment, merge, download.
Run:  python -m uvicorn backend.scanprep_server:app --host 127.0.0.1 --port 8600"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .scanprep import Options, remove_scan
from .scanprep_worker import read_state, write_state

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('SCANPREP_DATA', ROOT / 'scanprep_data')).resolve()
DATA.mkdir(parents=True, exist_ok=True)
# Uploads are spooled to a temporary file before they reach the job folder. Keep those (and
# the workers' temporary files) next to the job data, not on the system drive: on a nearly full
# C: a large scan fails with "There was an error parsing the body".
TEMP = DATA / '.tmp'
shutil.rmtree(TEMP, ignore_errors=True)   # leftovers of interrupted uploads
TEMP.mkdir(parents=True, exist_ok=True)
for _name in ('TMP', 'TEMP', 'TMPDIR'):
    os.environ[_name] = str(TEMP)          # inherited by the worker processes
import tempfile  # noqa: E402
tempfile.tempdir = str(TEMP)
PORT = int(os.environ.get('SCANPREP_PORT', 8600))
DASHBOARD = 'http://127.0.0.1:8300'
MAX_FILE = 1024 * 1024 * 1024  # 1 GiB per scan
RUNNING = {'preparing', 'realigning', 'editing', 'fusing', 'patching', 'meshediting'}
PROCESSES = {}

app = FastAPI(title='YUINSWORKS Scan Prep')
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1', 'testserver'])


@app.middleware('http')
async def local_only(request, call_next):
    origin = request.headers.get('origin')
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin and origin not in (
            f'http://127.0.0.1:{PORT}', f'http://localhost:{PORT}'):
        return JSONResponse({'detail': 'Local Scan Prep page origin required'}, status_code=403)
    response = await call_next(request)
    # The page's own files (HTML/CSS/JS) must be re-checked on every load, or the browser can mix
    # a new index.html with an old style.css after an update. ETags keep this cheap (304s).
    if not request.url.path.startswith(('/api/', '/vendor/')):
        response.headers['Cache-Control'] = 'no-cache'
    return response


def _job_dir(job_id):
    if not re.fullmatch('[a-f0-9]{32}', job_id) or not (DATA / job_id / 'state.json').is_file():
        raise HTTPException(404, 'Unknown job')
    return DATA / job_id


def _state(job_id):
    job = _job_dir(job_id)
    state = read_state(job)
    process = PROCESSES.get(job_id)
    if state['status'] in RUNNING and (process is None or process.poll() is not None):
        # Worker died without reporting (native crash) or server restarted mid-job.
        code = None if process is None else process.returncode
        # A stopped patch / mesh edit never wrote its result, so the merged mesh it started from is still valid.
        fallback = 'done' if state['status'] in ('patching', 'meshediting') and state.get('result') else 'aligned'
        state.update(status=fallback if state.get('voxel') and state['status'] != 'preparing' else 'error',
                     error=f'Worker stopped unexpectedly (exit {code}); see log' if process else
                     'Interrupted by a server restart; run the step again')
        write_state(job, state)
    return state


def _start(job_id, stage, status, args=None):
    job = _job_dir(job_id)
    state = _state(job_id)
    if state['status'] in RUNNING:
        raise HTTPException(409, 'This job is busy')
    state.update(status=status, error=None, progress=f'Starting {stage}')
    write_state(job, state)
    command = [sys.executable, '-m', 'backend.scanprep_worker', str(job), stage]
    if args is not None:
        (job / 'args.json').write_text(json.dumps(args), encoding='utf-8')
        command.append(str(job / 'args.json'))
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    PROCESSES[job_id] = subprocess.Popen(command, cwd=ROOT, creationflags=flags,
                                         stdout=subprocess.DEVNULL, stderr=(job / 'worker_stderr.txt').open('ab'))
    return {'status': status}


def _summary(state):
    summary = {k: state.get(k) for k in ('id', 'name', 'status', 'error', 'progress', 'created', 'updated')}
    result = state.get('result') or {}
    summary.update(scans=len(state.get('scans', [])), triangles=result.get('triangles'),
                   dimensions=result.get('dimensions'), watertight=result.get('watertight'),
                   thumbnail=(DATA / state['id'] / 'thumb.jpg').is_file())
    return summary


@app.get('/api/info')
def info():
    usage = shutil.disk_usage(DATA)
    return {'data_dir': str(DATA), 'free_gb': round(usage.free / 1e9, 1), 'defaults': vars(Options())}


@app.get('/api/jobs')
def jobs():
    found = []
    for folder in DATA.iterdir():
        if (folder / 'state.json').is_file():
            try:
                found.append(_summary(_state(folder.name)))
            except Exception:
                continue
    return sorted(found, key=lambda s: s.get('created') or 0, reverse=True)


@app.post('/api/jobs', status_code=202)
async def create(files: list[UploadFile], options: str = Form('{}'), name: str = Form('')):
    if not files:
        raise HTTPException(400, 'Add at least one scan')
    try:
        chosen = Options(**{k: v for k, v in json.loads(options).items() if k in vars(Options())})
    except (TypeError, ValueError) as error:
        raise HTTPException(400, f'Bad options: {error}')
    job_id = uuid.uuid4().hex
    job = DATA / job_id
    (job / 'inputs').mkdir(parents=True)
    scans = []
    try:
        for i, upload in enumerate(files):
            original = os.path.basename(upload.filename or f'scan{i}.ply')
            suffix = os.path.splitext(original)[1].lower()
            if suffix not in ('.ply', '.obj', '.stl'):
                raise HTTPException(400, f'{original}: choose PLY, OBJ or STL')
            stored = f'{i:02d}{suffix}'
            size = 0
            with (job / 'inputs' / stored).open('wb') as stream:
                while chunk := await upload.read(4 * 1024 * 1024):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise HTTPException(413, f'{original}: limit is 1 GiB per scan')
                    stream.write(chunk)
            scans.append(dict(name=os.path.splitext(original)[0], original=original, file=stored, bytes=size))
    except Exception:
        shutil.rmtree(job, ignore_errors=True)
        raise
    state = dict(id=job_id, name=name.strip() or ' + '.join(s['name'] for s in scans)[:120],
                 created=time.time(), status='queued', options=vars(chosen), scans=scans)
    write_state(job, state)
    _start(job_id, 'prepare', 'preparing')
    return {'id': job_id}


@app.post('/api/jobs/{job_id}/retry', status_code=202)
def retry(job_id: str):
    """Re-run clean & align on a job whose first step failed or was interrupted (inputs are kept)."""
    state = _state(job_id)
    if state['status'] != 'error' or state.get('voxel'):
        raise HTTPException(409, 'Only a job whose clean & align step failed can be retried')
    return _start(job_id, 'prepare', 'preparing')


@app.get('/api/jobs/{job_id}')
def detail(job_id: str):
    state = _state(job_id)
    log = _job_dir(job_id) / 'log.txt'
    state['log'] = log.read_text(encoding='utf-8', errors='replace')[-6000:] if log.is_file() else ''
    return state


class Realign(BaseModel):
    index: int = Field(ge=0)
    mode: Literal['auto', 'manual']
    source_points: list[list[float]] | None = None
    reference_points: list[list[float]] | None = None


@app.post('/api/jobs/{job_id}/realign', status_code=202)
def realign(job_id: str, request: Realign):
    state = _state(job_id)
    if state['status'] not in ('aligned', 'done'):
        raise HTTPException(409, 'Wait until cleaning and alignment have finished')
    if request.index >= len(state['scans']) or len(state['scans']) < 2:
        raise HTTPException(400, 'Choose one of two or more scans')
    args = {'index': request.index}
    if request.mode == 'manual':
        src, ref = request.source_points or [], request.reference_points or []
        if len(src) < 3 or len(src) != len(ref) or any(len(p) != 3 for p in src + ref):
            raise HTTPException(400, 'Pick at least 3 matching point pairs')
        args.update(source_points=src, reference_points=ref)
    return _start(job_id, 'realign', 'realigning', args)


class Cut(BaseModel):
    matrix: list[float] = Field(min_length=16, max_length=16)
    polygon: list[list[float]] = Field(min_length=3, max_length=5000)
    mode: Literal['delete', 'keep'] = 'delete'


class Edit(BaseModel):
    index: int = Field(ge=0)
    cuts: list[Cut] | None = Field(None, min_length=1, max_length=200)
    deleted: str | None = Field(None, max_length=2_000_000)   # base64 bit flags per preview point
    preview_version: int | None = None


def _ready_scan(job_id, index):
    state = _state(job_id)
    if state['status'] not in ('aligned', 'done'):
        raise HTTPException(409, 'Wait until cleaning and alignment have finished')
    if index >= len(state['scans']):
        raise HTTPException(400, 'Unknown scan')
    return state


@app.post('/api/jobs/{job_id}/edit', status_code=202)
def edit(job_id: str, request: Edit):
    _ready_scan(job_id, request.index)
    if (request.cuts is None) == (request.deleted is None):
        raise HTTPException(400, 'Send either cuts or deleted')
    if request.cuts and any(len(p) != 2 for cut in request.cuts for p in cut.polygon):
        raise HTTPException(400, 'Lasso points must be 2D')
    return _start(job_id, 'edit', 'editing', request.model_dump())


class Specks(BaseModel):
    trim: float = Field(0.8, ge=0, le=10)


@app.post('/api/jobs/{job_id}/specks', status_code=202)
def specks(job_id: str, request: Specks):
    state = _state(job_id)
    if state['status'] not in ('aligned', 'done'):
        raise HTTPException(409, 'Wait until cleaning and alignment have finished')
    if len(state['scans']) < 2:
        raise HTTPException(400, 'Edge speck removal needs two or more scans')
    return _start(job_id, 'specks', 'editing', request.model_dump())


@app.get('/api/jobs/{job_id}/holes')
def holes(job_id: str):
    path = _job_dir(job_id) / 'out' / 'holes.json'
    if not path.is_file():
        raise HTTPException(404, 'Build (or rebuild) the merged mesh first')
    listing = json.loads(path.read_text())
    for hole in listing['holes']:
        hole.pop('loop', None)   # vertex indices stay on the server
    return listing


class Patch(BaseModel):
    holes: list[int] = Field(min_length=1, max_length=100000)
    mesh_version: int


@app.post('/api/jobs/{job_id}/patch', status_code=202)
def patch(job_id: str, request: Patch):
    if _state(job_id)['status'] != 'done':
        raise HTTPException(409, 'Build the merged mesh first')
    return _start(job_id, 'patch', 'patching', request.model_dump())


class MeshEdit(BaseModel):
    deleted: str = Field(max_length=4_000_000)   # base64 bit flags, one per preview.stl triangle
    mesh_version: int


@app.post('/api/jobs/{job_id}/mesh-edit', status_code=202)
def mesh_edit(job_id: str, request: MeshEdit):
    if _state(job_id)['status'] != 'done':
        raise HTTPException(409, 'Build the merged mesh first')
    return _start(job_id, 'meshedit', 'meshediting', request.model_dump())


class MeshSmooth(BaseModel):
    selected: str = Field(max_length=4_000_000)   # base64 bit flags, one per preview.stl triangle
    mesh_version: int
    mode: Literal['smooth', 'even'] = 'smooth'
    max_shift: float = Field(0.3, gt=0, le=5)


@app.post('/api/jobs/{job_id}/mesh-smooth', status_code=202)
def mesh_smooth(job_id: str, request: MeshSmooth):
    if _state(job_id)['status'] != 'done':
        raise HTTPException(409, 'Build the merged mesh first')
    return _start(job_id, 'meshsmooth', 'meshediting', request.model_dump())


@app.post('/api/jobs/{job_id}/mesh-undo', status_code=202)
def mesh_undo(job_id: str):
    state = _state(job_id)
    if state['status'] != 'done':
        raise HTTPException(409, 'Wait until the current step has finished')
    if not state.get('mesh_history'):
        raise HTTPException(409, 'Nothing to undo')
    return _start(job_id, 'meshundo', 'meshediting')


@app.post('/api/jobs/{job_id}/reset/{index}', status_code=202)
def reset(job_id: str, index: int):
    _ready_scan(job_id, index)
    if not (_job_dir(job_id) / f'clean_{index}.auto.ply').is_file():
        raise HTTPException(409, 'No automatic cleanup saved for this scan (job made by an older version)')
    return _start(job_id, 'reset', 'editing', {'index': index})


class Fuse(BaseModel):
    fuse: Literal['auto', 'poisson', 'concat'] = 'auto'
    detail: float = Field(0, ge=0, le=100)
    depth: int = Field(0, ge=0, le=12)
    trim: float = Field(0, ge=0, le=100)
    fill_holes: float = Field(0, ge=-1, le=1000)
    smooth: int = Field(0, ge=0, le=50)
    max_triangles: int = Field(1_500_000, ge=0, le=10_000_000)


@app.post('/api/jobs/{job_id}/fuse', status_code=202)
def fuse(job_id: str, request: Fuse):
    if _state(job_id)['status'] not in ('aligned', 'done'):
        raise HTTPException(409, 'Wait until cleaning and alignment have finished')
    return _start(job_id, 'fuse', 'fusing', {'options': request.model_dump()})


@app.get('/api/jobs/{job_id}/preview/{index}')
def preview(job_id: str, index: int):
    path = _job_dir(job_id) / f'preview_{index}.bin'
    if not path.is_file():
        raise HTTPException(404, 'Preview not ready')
    return FileResponse(path, media_type='application/octet-stream')


@app.get('/api/jobs/{job_id}/files/{name}')
def download(job_id: str, name: str):
    files = {'merged.stl': 'out/merged.stl', 'merged.report.json': 'out/merged.report.json',
             'preview.stl': 'out/preview.stl', 'log.txt': 'log.txt'}
    if name not in files:
        raise HTTPException(404, 'Unknown file')
    state = _state(job_id)
    path = _job_dir(job_id) / files[name]
    if not path.is_file():
        raise HTTPException(404, 'File not ready')
    label = re.sub(r'[^\w.-]+', '_', state['name'])[:60] or 'scan'
    filename = f'{label}_{name}' if name.startswith('merged') else name
    return FileResponse(path, filename=filename)


@app.post('/api/jobs/{job_id}/send-to-dashboard')
def send_to_dashboard(job_id: str):
    import httpx
    state = _state(job_id)
    path = _job_dir(job_id) / 'out' / 'merged.stl'
    if state['status'] != 'done' or not path.is_file():
        raise HTTPException(409, 'Build the merged mesh first')
    if path.stat().st_size > 200 * 1024 * 1024:
        raise HTTPException(413, 'Merged STL is over the dashboard 200 MiB limit; lower max triangles')
    label = re.sub(r'[^\w.-]+', '_', state['name'])[:60] or 'merged'
    try:
        with path.open('rb') as stream:
            response = httpx.post(f'{DASHBOARD}/api/jobs', timeout=300,
                                  files={'file': (f'{label}_merged.stl', stream, 'model/stl')})
    except httpx.HTTPError:
        raise HTTPException(502, 'CAD dashboard is not running on port 8300 - start start.bat first')
    if response.status_code >= 400:
        raise HTTPException(502, f'Dashboard refused the upload: {response.text[:200]}')
    return {'dashboard_job': response.json().get('id'), 'url': DASHBOARD}


@app.delete('/api/jobs/{job_id}/scans/{index}')
def delete_scan(job_id: str, index: int):
    job = _job_dir(job_id)
    state = _ready_scan(job_id, index)
    if len(state['scans']) < 2:
        raise HTTPException(400, 'This is the only scan: delete the whole job instead')

    def log(message):
        with (job / 'log.txt').open('a', encoding='utf-8') as stream:
            stream.write(time.strftime('%H:%M:%S ') + message + '\n')

    try:
        state = remove_scan(job, state, index, log)
    except (ValueError, OSError) as error:
        raise HTTPException(409, f'Could not remove the scan: {error}')
    state.update(error=None, progress='Scan removed')
    write_state(job, state)
    return {'scans': len(state['scans'])}


class Rename(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@app.patch('/api/jobs/{job_id}')
def rename(job_id: str, request: Rename):
    job = _job_dir(job_id)
    state = _state(job_id)
    if state['status'] in RUNNING:
        raise HTTPException(409, 'Wait until the current step has finished, then rename')
    name = request.name.strip()
    if not name:
        raise HTTPException(400, 'Give the project a name')
    state['name'] = name
    write_state(job, state)
    return _summary(state)


MAX_THUMB = 1024 * 1024


@app.put('/api/jobs/{job_id}/thumbnail')
async def save_thumbnail(job_id: str, request: Request):
    """Picture of the model for the Projects page, captured by the browser's viewer."""
    job = _job_dir(job_id)
    data = await request.body()
    if len(data) > MAX_THUMB or not data.startswith(b'\xff\xd8'):
        raise HTTPException(400, 'Expected a JPEG of at most 1 MB')
    temporary = job / 'thumb.jpg.tmp'
    temporary.write_bytes(data)
    os.replace(temporary, job / 'thumb.jpg')
    return {'saved': True}


@app.get('/api/jobs/{job_id}/thumbnail')
def thumbnail(job_id: str):
    path = _job_dir(job_id) / 'thumb.jpg'
    if not path.is_file():
        raise HTTPException(404, 'No picture yet')
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'no-cache'})


@app.delete('/api/jobs/{job_id}')
def delete(job_id: str):
    job = _job_dir(job_id)
    if _state(job_id)['status'] in RUNNING:
        raise HTTPException(409, 'This job is busy')
    shutil.rmtree(job)
    return {'deleted': job_id}


app.mount('/vendor/three', StaticFiles(directory=ROOT / 'frontend' / 'node_modules' / 'three', check_dir=False),
          name='three')
app.mount('/', StaticFiles(directory=ROOT / 'scanprep_ui', html=True), name='ui')
