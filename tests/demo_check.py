"""Four TCP clients, four jobs, one worker pool, automatic recovery."""
import base64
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
        app = WebApp(lambda *args: b'', directory)
        app.demo = ProcessDemo(server, directory, ppm_to_bmp)
        app.sessions.update(admin='admin', user='alice')
        admin = {'Cookie': 'os_session=admin'}
        user = {'Cookie': 'os_session=user'}
        images = [b'P6\n257 129\n255\n' + bytes((19+i, 87, 201)) * (257 * 129) for i in range(4)]
        body = json.dumps({'operation': 'grayscale', 'images':
                           [base64.b64encode(image).decode() for image in images]}).encode()
        try:
            assert app.dispatch('POST', '/api/demo/start', user, body)[0] == 403
            assert app.dispatch('GET', '/api/demo', {}, b'')[0] == 401
            code, _, reply = app.dispatch('POST', '/api/demo/start', admin, body)
            assert code == 202, reply
            data = json.loads(reply)
            assert len(data['jobs']) == 4
            ids = [j['status']['job_id'] for j in data['jobs']]
            assert len(set(ids)) == 4
            assert [j['user'] for j in data['jobs']] == ['alice', 'bob', 'admin', 'alice']
            assert app.dispatch('POST', '/api/demo/start', admin, body)[0] == 409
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
