import json
import time

from fastapi.testclient import TestClient

from backend import scanprep_server as server

ORIGIN = {'Origin': 'http://127.0.0.1:8600'}


def _job(root, job_id='a' * 32, name='3 + 2 + 1'):
    (root / job_id).mkdir()
    state = dict(id=job_id, name=name, created=time.time(), status='done', scans=[{}, {}, {}],
                 result=dict(triangles=1000, dimensions=[88.1, 105.6, 34.8], watertight=False))
    (root / job_id / 'state.json').write_text(json.dumps(state))
    return job_id


def test_projects_list_rename_and_thumbnail(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'DATA', tmp_path)
    job = _job(tmp_path)
    client = TestClient(server.app)
    listed = client.get('/api/jobs').json()
    assert listed[0]['scans'] == 3 and listed[0]['triangles'] == 1000 and listed[0]['thumbnail'] is False

    assert client.patch(f'/api/jobs/{job}', json={'name': '  Bracket v2 '}, headers=ORIGIN).json()['name'] == 'Bracket v2'
    assert client.get(f'/api/jobs/{job}').json()['name'] == 'Bracket v2'
    assert client.patch(f'/api/jobs/{job}', json={'name': '   '}, headers=ORIGIN).status_code == 400

    jpeg = b'\xff\xd8\xff\xe0' + b'0' * 100
    assert client.put(f'/api/jobs/{job}/thumbnail', content=b'not a jpeg', headers=ORIGIN).status_code == 400
    assert client.put(f'/api/jobs/{job}/thumbnail', content=jpeg, headers=ORIGIN).status_code == 200
    assert client.get(f'/api/jobs/{job}/thumbnail').content == jpeg
    assert client.get('/api/jobs').json()[0]['thumbnail'] is True
    # Another site cannot rename or overwrite pictures.
    evil = {'Origin': 'http://example.com'}
    assert client.patch(f'/api/jobs/{job}', json={'name': 'x'}, headers=evil).status_code == 403
    assert client.put(f'/api/jobs/{job}/thumbnail', content=jpeg, headers=evil).status_code == 403
