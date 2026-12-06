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


def call(path, method='GET', body=None, token=None, browser=None):
    headers = {'X-Demo-Token': token} if token else {}
    request = Request(base + path, data=body, headers=headers, method=method)
    with (browser or opener).open(request, timeout=30) as response:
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
    browser = build_opener(HTTPCookieProcessor(CookieJar()))
    username = ('alice', 'bob', 'alice', 'bob')[slot]
    login = json.loads(call(f'/api/demo/client-login?slot={slot}&run={started["run_id"]}',
        'POST', json.dumps({'username': username, 'password': 'demo123'}).encode(), browser=browser))
    token = login['token']
    source = call('/api/demo/source', token=token, browser=browser)
    assert source == images[slot]
    submitted = json.loads(call('/api/demo/submit', 'POST', source, token, browser))
    jobs = json.loads(call('/api/jobs', token=token, browser=browser))['jobs']
    assert any(job['ticket'] == f'demo-{slot}' and job['job_id'] == submitted['job_id'] for job in jobs)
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
ordinary_browser = build_opener(HTTPCookieProcessor(CookieJar()))
first = json.loads(call('/api/demo/client-login?slot=0&run=' + started['run_id'], 'POST',
    json.dumps({'username': 'alice', 'password': 'demo123'}).encode(), browser=ordinary_browser))['token']
with ordinary_browser.open(Request(base + f'/api/jobs/demo-0/source?demo_token={first}'), timeout=30) as response:
    assert response.read().startswith(b'BM')
manual = json.loads(call('/api/jobs?operation=invert&priority=normal', 'POST',
    (root / 'samples' / 'edge.ppm').read_bytes(), first, ordinary_browser))
assert manual['ticket'] != 'demo-0'
deadline = time.monotonic() + 30
while True:
    jobs = json.loads(call('/api/jobs', token=first, browser=ordinary_browser))['jobs']
    normal = next(job for job in jobs if job['ticket'] == manual['ticket'])
    if normal['state'] == 'complete':
        break
    assert normal['state'] != 'failed' and time.monotonic() < deadline, normal
    time.sleep(.25)
print('PASS: four independent clients, exact recovery, source preview and ordinary user submission')
