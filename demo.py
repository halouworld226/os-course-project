"""Four independent TCP clients sharing one C++ server and four real workers."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading

from client import request


USERS = ('alice', 'bob', 'alice', 'bob')


class ProcessDemo:
    def __init__(self, executable, directory, convert, sender=None):
        self.sender = sender
        self.executable = executable
        self.directory = Path(directory) / 'process-demos'
        self.convert = convert
        self.lock = threading.RLock()
        self.process = None
        self.log = None
        self.port = None
        self.jobs = []
        self.run_id = None

    def send(self, command, payload=None, user='admin'):
        if self.sender:
            return self.sender(command, payload, user)
        return request(self.port, 'AUTH ' + user + ' demo123\n' + command, payload)

    def reference(self, source, operation):
        bmp = bytearray(self.convert(source))
        width = int.from_bytes(bmp[18:22], 'little')
        height = int.from_bytes(bmp[22:26], 'little')
        stride = (width * 3 + 3) & ~3
        for y in range(height):
            for x in range(width):
                p = 54 + y * stride + x * 3
                b, g, r = bmp[p:p + 3]
                if operation == 'invert':
                    bmp[p:p + 3] = bytes((255-b, 255-g, 255-r))
                else:
                    gray = (299*r + 587*g + 114*b + 500) // 1000
                    bmp[p:p + 3] = bytes((gray, gray, gray))
        return bytes(bmp)

    def start(self, sources, operation):
        with self.lock:
            if self.run_id and any(j['status'] is None or j['status']['state'] not in ('complete', 'failed', 'cancelled') for j in self.snapshot()['jobs']):
                raise ValueError('当前轮次尚未结束：请等待已提交任务完成；若有客户端未提交，请使用“放弃未提交客户端并重置”。')
            if operation not in ('grayscale', 'invert') or len(sources) != 4:
                raise ValueError('请选择处理方式和四张 PPM 图片。')
            if len(set(sources)) != 4:
                raise ValueError('四个客户端需要四张不同的 PPM 图片。')
            expected = [self.reference(source, operation) for source in sources]
            if sum((int.from_bytes(e[18:22], 'little') + 63)//64 *
                   ((int.from_bytes(e[22:26], 'little') + 63)//64) for e in expected) < 32:
                raise ValueError('四张图片合计至少需要 32 个图块。')
            self.close()
            self.run_id = secrets.token_hex(12)
            self.operation = operation
            self.jobs = [{'id': None, 'user': USERS[i], 'source': sources[i], 'expected': expected[i],
                          'result': None, 'verification': None, 'submitting': False} for i in range(4)]
            if self.sender:
                return self.snapshot()
            directory = self.directory / secrets.token_hex(8)
            directory.mkdir(parents=True)
            self.log = (directory / 'server.log').open('wb')
            env = dict(os.environ, OS_DEMO_DELAY_MS='350', OS_DEMO_AUTO_HALF='1')
            toolchain = Path(__file__).resolve().parent / '.local-deployment' / 'llvm-mingw-20241217-ucrt-x86_64' / 'bin'
            if os.name == 'nt' and toolchain.is_dir():
                env['PATH'] = str(toolchain) + os.pathsep + env.get('PATH', '')
            self.process = subprocess.Popen([str(Path(self.executable).resolve()), '0', str(directory)],
                stdout=subprocess.PIPE, stderr=self.log, env=env)
            try:
                line = self.process.stdout.readline().decode('ascii').strip()
                if not line.startswith('PORT '):
                    raise ValueError('C++ 服务启动失败。')
                self.port = int(line[5:])
                self.operation = operation
                self.jobs = [{'id': None, 'user': USERS[i], 'source': sources[i], 'expected': expected[i],
                              'result': None, 'verification': None, 'submitting': False} for i in range(4)]
                return self.snapshot()
            except Exception:
                self.close()
                raise

    def reset(self, run_id=None):
        with self.lock:
            if run_id is not None and run_id != self.run_id:
                raise ValueError('演示轮次已变化，请刷新后重试。')
            snapshot = self.snapshot()
            if self.run_id and not snapshot.get('can_reset'):
                raise ValueError('仍有已提交或正在提交的任务，请等待完成后再重置。')
            self.close()
            return self.snapshot()

    def submit(self, index, source, run_id=None):
        with self.lock:
            if run_id is not None and run_id != self.run_id:
                raise ValueError('演示会话已结束，请打开当前轮次的客户端链接。')
            if not self.run_id or index not in range(4) or len(self.jobs) != 4:
                raise ValueError('演示客户端尚未就绪。')
            record = self.jobs[index]
            if record['id']:
                return record['id']
            if source != record['source']:
                raise ValueError('客户端提交的图片与选定图片不一致。')
            if record['submitting']:
                raise ValueError('客户端正在提交图片。')
            record['submitting'] = True
            user, operation = record['user'], self.operation
        try:
            job_id = self.send('ENQUEUE ' + operation.upper(), source, user).decode('ascii')
        except Exception:
            with self.lock:
                record['submitting'] = False
            raise
        with self.lock:
            record['id'] = job_id
            record['submitting'] = False
            return job_id

    def snapshot(self):
        with self.lock:
            if not self.run_id:
                return {'state': 'idle', 'jobs': []}
            queues = json.loads(self.send('QUEUES'))
            jobs = []
            for record in self.jobs:
                if not record['id']:
                    jobs.append({'status': None, 'user': record['user'], 'verification': None})
                    continue
                status = record.get('status')
                if not status or status['state'] not in ('complete', 'failed', 'cancelled'):
                    status = json.loads(self.send('STATUS ' + record['id'], user=record['user']))
                    record['status'] = status
                if status['state'] == 'complete' and record['verification'] is None:
                    record['result'] = self.send('GET ' + record['id'], user=record['user'])
                    actual = self.convert(record['result'])
                    commits = [e['tile_id'] for e in status['events'] if e['event'] == 'tile_committed']
                    unique = len(commits) == len(set(commits)) == status['tile_total']
                    record['verification'] = {'pixels_equal': actual == record['expected'],
                        'unique_tiles': unique, 'passed': actual == record['expected'] and unique,
                        'expected_sha256': hashlib.sha256(record['expected']).hexdigest(),
                        'actual_sha256': hashlib.sha256(actual).hexdigest()}
                jobs.append({'status': status, 'user': record['user'],
                             'verification': record['verification']})
            terminal = ('complete', 'failed', 'cancelled')
            active = any(record['submitting'] for record in self.jobs) or any(
                job['status'] and job['status']['state'] not in terminal for job in jobs)
            missing = any(job['status'] is None for job in jobs)
            state = 'running' if active else 'waiting' if missing else \
                    'failed' if any(job['status']['state'] != 'complete' for job in jobs) else 'complete'
            for record, job in zip(self.jobs, jobs):
                job['client_state'] = 'submitting' if record['submitting'] else job['status']['state'] if job['status'] else 'not_submitted'
            return {'state': state, 'jobs': jobs, 'queues': queues, 'run_id': self.run_id, 'can_reset': not active}

    def terminate(self, pid):
        with self.lock:
            if not self.sender and (not self.process or self.process.poll() is not None):
                raise ValueError('演示服务尚未启动。')
            if not pid or not pid.isascii() or not pid.isdecimal() or int(pid) == 0:
                raise ValueError('无效的工作进程 PID。')
            # The C++ service verifies that this PID is one of its busy workers.
            # Use the same real KILL/reap/requeue path as ordinary admin requests.
            return json.loads(self.send('KILL ' + str(int(pid))))

    def tile(self, index, tile):
        with self.lock:
            if not 0 <= index < len(self.jobs):
                raise ValueError('无效的客户端编号。')
            return self.send(f"TILE {self.jobs[index]['id']} {tile}", user=self.jobs[index]['user'])

    def download(self, index):
        with self.lock:
            if not 0 <= index < len(self.jobs) or self.jobs[index]['result'] is None:
                raise ValueError('图片尚未完成。')
            return self.jobs[index]['result']

    def close(self):
        with self.lock:
            if self.process:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
                self.process.stdout.close()
                self.process = None
            if self.log:
                self.log.close()
                self.log = None
            self.port = None
            self.jobs = []
            self.run_id = None
