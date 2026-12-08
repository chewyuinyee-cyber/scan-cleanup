import json
import sqlite3
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('YUINS_DATA', ROOT/'data')).resolve()
DATA.mkdir(parents=True, exist_ok=True)


def connect():
    db = sqlite3.connect(DATA/'jobs.sqlite', timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, name TEXT, status TEXT, payload TEXT, error TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP)')
    return db


def get(job_id):
    with connect() as db:
        row = db.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
    if row is None: raise KeyError(job_id)
    result = dict(row)
    result['payload'] = json.loads(result['payload'])
    return result


def update(job_id, status, payload=None, error=None):
    with connect() as db:
        if payload is None: payload = get(job_id)['payload']
        db.execute('UPDATE jobs SET status=?,payload=?,error=?,updated=CURRENT_TIMESTAMP WHERE id=?',
                   (status,json.dumps(payload),error,job_id))
