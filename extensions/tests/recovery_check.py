"""Kill the actual server, restart its image, and verify unique resumed output."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from client import request
from smoke import serial_reference


def until(fn, predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if predicate(value):
            return value
        time.sleep(.02)
    raise AssertionError(f'timed out: {value}')


class Server:
    def __init__(self, executable, directory, delay=200, settings=None):
        self.log = tempfile.TemporaryFile()
        env = dict(os.environ, OS_DEMO_DELAY_MS=str(delay), OS_SCHED_POLICY='priority')
        env.update(settings or {})
        self.process = subprocess.Popen([str(Path(executable).resolve()), '0', str(directory)],
            stdout=subprocess.PIPE, stderr=self.log, env=env)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(self.process.stdout.readline()), daemon=True).start()
        try:
            line = lines.get(timeout=30)
            assert line.startswith(b'PORT '), line
            self.port = int(line.split()[1])
        except BaseException:
            self.kill()
            self.log.seek(0)
            print(self.log.read().decode(errors='replace')[-3000:])
            self.close()
            raise

    def send(self, command, payload=None, user='admin'):
        return request(self.port, f'AUTH {user} demo123\n{command}', payload)

    def status(self, job):
        return json.loads(self.send('STATUS ' + job))

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=10)

    def close(self):
        self.kill()
        self.process.stdout.close()
        self.log.close()


def alive(pid):
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_uint32()
        assert kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259
    finally:
        kernel.CloseHandle(handle)


def run(executable, evidence=None):
    source = b'P6\n512 256\n255\n' + bytes((19, 77, 211)) * (512 * 256)
    with tempfile.TemporaryDirectory(prefix='os-resume-') as directory:
        first = Server(executable, directory)
        try:
            job = first.send('ENQUEUE INVERT HIGH', source, 'alice').decode()
            before = until(lambda: first.status(job), lambda s: 0 < s['tile_complete'] < s['tile_total'])
            pids = [w['pid'] for w in json.loads(first.send('QUEUES'))['workers']]
            first.kill()
            until(lambda: [pid for pid in pids if alive(pid)], lambda remaining: not remaining, 8)
        finally:
            first.close()
        second = Server(executable, directory, 300)
        try:
            resumed = second.status(job)  # fails on the original server: no startup recovery
            assert resumed['tile_complete'] >= before['tile_complete'], (before, resumed)
            # A second crash must preserve IDs, counters and attempt history too.
            until(lambda: second.status(job), lambda s: s['tile_complete'] > before['tile_complete'])
            second.kill()
        finally:
            second.close()
        third = Server(executable, directory, 0)
        try:
            result = until(lambda: third.status(job), lambda s: s['state'] in ('complete', 'failed'), 45)
            assert result['state'] == 'complete', result
            assert third.send('GET ' + job, user='alice') == serial_reference(source, 'invert')
            commits = [e['tile_id'] for e in result['events'] if e['event'] == 'tile_committed']
            assert len(commits) == len(set(commits)) == result['tile_total'], commits
            old_commits = {e['tile_id'] for e in before['events'] if e['event'] == 'tile_committed'}
            old_dispatches = [e for e in before['events'] if e['event'] == 'tile_dispatched' and e['tile_id'] in old_commits]
            for event in old_dispatches:
                matching = [e for e in result['events'] if e['event'] == 'tile_dispatched' and e['tile_id'] == event['tile_id']]
                assert matching == [event], matching
            try:
                third.send('GET ' + job, user='bob')
                raise AssertionError('resumed ownership lost')
            except ValueError:
                pass
            assert result['priority'] == 'high'
            assert len(json.loads(third.send('LIST'))['jobs']) == 1
            if evidence:
                Path(evidence).parent.mkdir(parents=True, exist_ok=True)
                Path(evidence).write_text(json.dumps({'result': 'passed', 'before_crash': before, 'final': result}, indent=2), encoding='utf-8')
        finally:
            third.close()
    print('PASS recovery: two actual server crashes, child exit, original ID/owner/priority, reused tiles, unique commits, exact pixels')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('server')
    parser.add_argument('--evidence')
    args = parser.parse_args()
    run(args.server, args.evidence)
