import hashlib
import time
import trimesh
from fastapi.testclient import TestClient
from backend.main import app


def wait_for(client, identifier, status):
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        job=client.get('/api/jobs/'+identifier).json()
        assert job['status']!='error',job.get('error')
        if job['status']==status: return job
        time.sleep(.15)
    raise AssertionError('Worker timeout')


def test_full_worker_review_export_flow():
    raw=trimesh.creation.box(extents=[30,20,4]).export(file_type='stl')
    with TestClient(app) as client:
        assert client.get('/api/health').status_code==200
        response=client.post('/api/jobs',files={'file':('fixture.stl',raw,'application/octet-stream')})
        assert response.status_code==202,response.text
        identifier=response.json()['id'];base='/api/jobs/'+identifier
        job=wait_for(client,identifier,'review')
        assert job['payload']['sha256']==hashlib.sha256(raw).hexdigest()
        assert client.get(base+'/files/original.stl').content==raw
        assert client.get(base+'/files/model.step').status_code==403
        assert client.post(base+'/approve').status_code==409
        assert client.post(base+'/build',json={'units':'mm','plane_id':999,'thickness_mm':3}).status_code==400
        assert client.post(base+'/build',json={'units':'mm','plane_id':0,'thickness_mm':3}).status_code==202
        job=wait_for(client,identifier,'cad_review')
        assert job['payload']['cad']['valid']
        assert job['payload']['deviation']['rms']>=0
        assert client.get(base+'/files/model.step').status_code==403
        assert client.post(base+'/approve').status_code==200
        step=client.get(base+'/files/model.step')
        assert step.status_code==200 and b'ISO-10303-21' in step.content
        assert client.post(base+'/build',json={'units':'mm','plane_id':0,'thickness_mm':6}).status_code==202
        assert client.get(base+'/files/model.step').status_code==403
        wait_for(client,identifier,'cad_review')
        assert client.get(base+'/files/original.stl').content==raw
        assert client.get(base+'/files/job.log').status_code==200


def test_input_and_local_origin_guards():
    with TestClient(app) as client:
        assert client.post('/api/jobs',files={'file':('bad.exe',b'x')}).status_code==400
        assert client.get('/api/jobs/invalid').status_code==404
        assert client.post('/api/jobs',headers={'origin':'https://example.com'}).status_code==403


def test_invalid_mesh_reports_worker_error_and_keeps_source():
    raw=b'not a triangle mesh'
    with TestClient(app) as client:
        response=client.post('/api/jobs',files={'file':('broken.stl',raw)})
        identifier=response.json()['id'];base='/api/jobs/'+identifier
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            job=client.get(base).json()
            if job['status']=='error': break
            time.sleep(.1)
        assert job['status']=='error' and job['error']
        assert client.get(base+'/files/original.stl').content==raw
        assert b'Traceback' in client.get(base+'/files/job.log').content


def test_surface_reconstruction_worker_and_review_gate():
    raw=trimesh.creation.icosphere(subdivisions=2,radius=8).export(file_type='stl')
    with TestClient(app) as client:
        response=client.post('/api/jobs',files={'file':('sphere.stl',raw)})
        identifier=response.json()['id'];base='/api/jobs/'+identifier
        wait_for(client,identifier,'review')
        response=client.post(base+'/reconstruct',json={'units':'mm','scope':'all_scanned_surfaces','tolerance_mm':.3,'patch_size_mm':15})
        assert response.status_code==202,response.text
        job=wait_for(client,identifier,'cad_review')
        report=job['payload']['cad']
        assert report['model_type']=='surface_candidate'
        assert report['fitted_patches']>0
        assert report['step_validation']['valid']
        assert not report['complete_cover_certified'] and not report['solid']
        assert report['fitted_source_faces']+report['unresolved_facets']==report['source_nondegenerate_faces']
        assert 'cad_to_scan' in job['payload']['deviation']
        assert client.get(base+'/files/model.step').status_code==403
        assert client.get(base+'/files/reconstruction_report.json').status_code==200
        assert client.get(base+'/files/surface_patches.json').status_code==200
        assert client.get(base+'/files/original.stl').content==raw
