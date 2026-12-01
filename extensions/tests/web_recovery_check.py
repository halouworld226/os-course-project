"""Actual HTTP state reconciliation after backend resume and older-snapshot restore."""
import argparse
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.error import HTTPError

from recovery_check import Server, until, ROOT
from client import request
from smoke import serial_reference
from web import WebApp, handler_for
sys.path.insert(0, str(ROOT / 'extensions/backup'))
from backup import backup_image, restore_image
from http_network_check import client


@contextmanager
def website(server, directory, app_class):
    app = app_class(lambda command, payload: request(server.port, command, payload), directory, serialize_backend=False)
    http = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(app))
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{http.server_port}'
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)
        app.close()


def run(executable, app_class):
    source = b'P6\n512 256\n255\n' + bytes((3, 79, 230)) * (512 * 256)
    with tempfile.TemporaryDirectory(prefix='os-web-resume-') as directory:
        root = Path(directory)
        data, web_data = root / 'data', root / 'web'
        web_data.mkdir()
        manifest = web_data / 'web-jobs.json'
        server = Server(executable, data, 500)
        try:
            job = server.send('ENQUEUE INVERT', source, 'alice').decode()
            before = server.status(job)
            manifest.write_text(json.dumps({'ticket': {'ticket': 'ticket', 'job_id': job, 'owner': 'alice',
                'operation': 'invert', 'priority': 'normal', 'state': 'running', 'status': before}}), encoding='utf-8')
        finally:
            server.close()
        server = Server(executable, data, 250)
        try:
            with website(server, web_data, app_class) as base:
                alice = client(base, 'alice')
                live = json.loads(alice('/api/jobs/ticket'))
                assert live['state'] in ('queued', 'running', 'complete'), live
                final = until(lambda: json.loads(alice('/api/jobs/ticket')), lambda s: s['state'] == 'complete', 30)
                assert final['job_id'] == job
                assert alice('/api/jobs/ticket/download') == serial_reference(source, 'invert')
        finally:
            server.close()
        backup_image(data / 'disk.img', root / 'snapshot')
        # A job created after the snapshot remains in the old web manifest.
        small = b'P6\n1 1\n255\n\x03\x10\x25'
        server = Server(executable, data, 0)
        try:
            later = server.send('SUBMIT GRAYSCALE', small, 'alice').decode()
            records = json.loads(manifest.read_text(encoding='utf-8'))
            records['later'] = {'ticket': 'later', 'job_id': later, 'owner': 'alice', 'operation': 'grayscale',
                'priority': 'normal', 'state': 'complete', 'status': server.status(later)}
            manifest.write_text(json.dumps(records), encoding='utf-8')
        finally:
            server.close()
        restore_image(root / 'snapshot', data / 'disk.img')
        server = Server(executable, data, 0)
        try:
            with website(server, web_data, app_class) as base:
                alice, bob, admin = (client(base, user) for user in ('alice', 'bob', 'admin'))
                listing = json.loads(alice('/api/jobs'))['jobs']
                stale = next(item for item in listing if item['job_id'] == later)
                assert stale['state'] == 'unavailable', stale
                assert json.loads(bob('/api/jobs'))['jobs'] == []
                assert alice('/api/jobs/ticket/download') == serial_reference(source, 'invert')
                assert json.loads(admin('/api/extensions'))['recovery'] is True
                try:
                    bob('/api/extensions')
                    raise AssertionError('ordinary user read extension management state')
                except HTTPError as error:
                    assert error.code == 403
        finally:
            server.close()
    print('PASS actual HTTP: original ticket resumes, exact download, older-restore stale record unavailable, owner isolation, extension status')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('server')
    parser.add_argument('--base', action='store_true')
    args = parser.parse_args()
    app_class = WebApp
    if not args.base:
        from extensions.integration.web_recovery import with_recovery
        app_class = with_recovery(WebApp)
    run(args.server, app_class)
