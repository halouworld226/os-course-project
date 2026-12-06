"""Exercise the four-client demonstration through the live HTTP server."""
import base64
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
import json
from pathlib import Path
import sys
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener


base = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8000'
opener = build_opener(HTTPCookieProcessor(CookieJar()))


def call(path, method='GET', body=None, token=None):
    headers = {'X-Demo-Token': token} if token else {}
    request = Request(base + path, data=body, headers=headers, method=method)
    with opener.open(request, timeout=30) as response:
        return response.read()


call('/api/login', 'POST', json.dumps({'username': 'admin', 'password': 'demo123'}).encode())
root = Path(__file__).resolve().parents[1]
images = [(root / 'samples' / f'{name}.ppm').read_bytes()
          for name in ('normal', 'normal-2', 'normal-3', 'normal-4')]
started = json.loads(call('/api/demo/start', 'POST', json.dumps({
    'operation': 'grayscale',
    'images': [base64.b64encode(image).decode() for image in images]
}).encode()))
assert started.get('run_id') and len(started['jobs']) == 4, started
assert all(job['status'] is None for job in started['jobs'])


def client(slot):
    username = ('alice', 'bob', 'alice', 'bob')[slot]
    login = json.loads(call(f'/api/demo/client-login?slot={slot}&run={started["run_id"]}',
        'POST', json.dumps({'username': username, 'password': 'demo123'}).encode()))
    token = login['token']
    source = call('/api/demo/source', token=token)
    assert source == images[slot]
    submitted = json.loads(call('/api/jobs', 'POST', source, token))
    jobs = json.loads(call('/api/jobs', token=token))['jobs']
    assert len(jobs) == 1 and jobs[0]['job_id'] == submitted['job_id']
    return submitted['job_id']


with ThreadPoolExecutor(max_workers=4) as pool:
    ids = list(pool.map(client, range(4)))
assert len(set(ids)) == 4
deadline = time.monotonic() + 90
while True:
    snapshot = json.loads(call('/api/demo'))
    if snapshot['state'] == 'complete':
        break
    assert snapshot['state'] != 'failed' and time.monotonic() < deadline, snapshot['state']
    time.sleep(.25)
assert all(job['verification']['passed'] for job in snapshot['jobs'])
print('PASS: four independent HTTP clients submitted distinct images over TCP and recovered completely')
