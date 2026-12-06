"""Four TCP clients, four jobs, one worker pool, automatic recovery."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo import ProcessDemo
from web import WebApp, ppm_to_bmp


def run(server):
    with tempfile.TemporaryDirectory() as directory:
        app = WebApp(lambda command, payload=None: b'{"jobs":[]}' if command.endswith('\nLIST') else b'', directory)
        app.demo = ProcessDemo(server, directory, ppm_to_bmp)
        app.sessions.update(admin='admin', user='alice')
        admin = {'Cookie': 'os_session=admin'}
        user = {'Cookie': 'os_session=user'}
        images = [b'P6\n257 129\n255\n' + bytes((19+i, 87, 201)) * (257 * 129) for i in range(4)]
        body = json.dumps({'operation': 'grayscale', 'images':
                           [base64.b64encode(image).decode() for image in images]}).encode()
        try:
            assert app.dispatch('GET', '/?demo_slot=0', {}, b'')[2] == app.dispatch('GET', '/', {}, b'')[2]
            assert app.dispatch('POST', '/api/demo/start', user, body)[0] == 403
            assert app.dispatch('GET', '/api/demo', {}, b'')[0] == 401
            code, _, reply = app.dispatch('POST', '/api/demo/start', admin, body)
            assert code == 202, reply
            data = json.loads(reply)
            assert len(data['jobs']) == 4
            assert all(j['status'] is None for j in data['jobs'])
            assert [j['user'] for j in data['jobs']] == ['alice', 'bob', 'alice', 'bob']
            assert app.dispatch('POST', '/api/demo/start', admin, body)[0] == 409
            clients = []
            for i, name in enumerate(('alice', 'bob', 'alice', 'bob')):
                login_body = json.dumps({'username': name, 'password': 'demo123'}).encode()
                code, _, reply = app.dispatch('POST', f'/api/demo/client-login?slot={i}&run={data["run_id"]}', {}, login_body)
                assert code == 200, reply
                client = json.loads(reply)
                assert client['username'] == name and client['role'] == 'user'
                clients.append({'X-Demo-Token': client['token']})
            assert app.dispatch('GET', '/api/jobs', clients[0], b'')[0] == 200
            assert json.loads(app.dispatch('GET', '/api/jobs', clients[0], b'')[2])['jobs'] == []
            assert app.dispatch('GET', '/api/demo', clients[0], b'')[0] == 403
            assert app.dispatch('POST', '/api/demo/submit', clients[0], images[1])[0] == 409
            assert app.dispatch('POST', '/api/demo/client-login?slot=0&run=wrong', admin,
                                json.dumps({'username': 'alice', 'password': 'demo123'}).encode())[0] == 409
            assert app.dispatch('POST', f'/api/demo/client-login?slot=0&run={data["run_id"]}', {}, b'[]')[0] == 401
            assert app.dispatch('POST', f'/api/demo/client-login?slot=0&run={data["run_id"]}', {},
                                b'{"username":"alice","password":123}')[0] == 401
            with ThreadPoolExecutor(max_workers=4) as pool:
                replies = list(pool.map(lambda i: app.dispatch('POST', '/api/demo/submit', clients[i],
                    app.dispatch('GET', '/api/demo/source', clients[i], b'')[2]), range(4)))
            assert all(code == 202 for code, _, _ in replies), replies
            ids = [json.loads(reply)['job_id'] for _, _, reply in replies]
            assert len(set(ids)) == 4
            assert app.dispatch('POST', '/api/demo/submit', clients[0], images[0])[0] == 202
            assert app.dispatch('GET', '/api/jobs/demo-1', clients[0], b'')[0] == 403
            data = app.demo.snapshot()
            deadline = time.monotonic() + 45
            observed = set()
            while data['state'] != 'complete':
                assert data['state'] != 'failed' and time.monotonic() < deadline
                observed.update(w['pid'] for w in data['queues']['slots'] if w['pid'])
                time.sleep(.1)
                data = app.demo.snapshot()
            assert len(observed) >= 4
            assert all(j['verification']['passed'] for j in data['jobs'])
            events = [e for j in data['jobs'] for e in j['status']['events']]
            assert sum(e['event'] == 'worker_exit' for e in events) == 1
            assert sum(e['event'] == 'tile_requeued' for e in events) == 1
            for i in range(4):
                code, _, output = app.dispatch('GET', f'/api/demo/download?client={i}', admin, b'')
                assert code == 200 and output.startswith(b'P6\n257 129\n255\n')
            print('PASS: four TCP clients, four distinct images/jobs, real workers, one recovery, exact pixels')
        finally:
            app.close()


if __name__ == '__main__':
    run(sys.argv[1])
