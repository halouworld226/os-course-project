"""Four independent TCP clients sharing one C++ server and four real workers."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from client import request


USERS = ('alice', 'bob', 'admin', 'alice')


class ProcessDemo:
    def __init__(self, executable, directory, convert):
        self.executable = executable
        self.directory = Path(directory) / 'process-demos'
        self.convert = convert
        self.lock = threading.RLock()
        self.process = None
        self.log = None
        self.port = None
        self.jobs = []

    def send(self, command, payload=None, user='admin'):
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
            if self.process and any(j['status']['state'] not in ('complete', 'failed') for j in self.snapshot()['jobs']):
                raise ValueError('当前演示正在进行，请等待完成。')
            if operation not in ('grayscale', 'invert') or len(sources) != 4:
                raise ValueError('请选择处理方式和四张 PPM 图片。')
            if len(set(sources)) != 4:
                raise ValueError('四个客户端需要四张不同的 PPM 图片。')
            expected = [self.reference(source, operation) for source in sources]
            if sum((int.from_bytes(e[18:22], 'little') + 63)//64 *
                   ((int.from_bytes(e[22:26], 'little') + 63)//64) for e in expected) < 32:
                raise ValueError('四张图片合计至少需要 32 个图块。')
            self.close()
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
                # Each submission creates its own TCP connection and authenticated client identity.
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = [pool.submit(self.send, 'ENQUEUE ' + operation.upper(), image, USERS[i])
                               for i, image in enumerate(sources)]
                    ids = [future.result().decode('ascii') for future in futures]
                self.jobs = [{'id': ids[i], 'user': USERS[i], 'expected': expected[i],
                              'result': None, 'verification': None} for i in range(4)]
                return self.snapshot()
            except Exception:
                self.close()
                raise

    def snapshot(self):
        with self.lock:
            if not self.process:
                return {'state': 'idle', 'jobs': []}
            queues = json.loads(self.send('QUEUES'))
            jobs = []
            for record in self.jobs:
                status = json.loads(self.send('STATUS ' + record['id'], user=record['user']))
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
            states = [j['status']['state'] for j in jobs]
            state = 'complete' if states and all(s == 'complete' for s in states) else \
                    'failed' if 'failed' in states else 'running'
            return {'state': state, 'jobs': jobs, 'queues': queues}

    def terminate(self, pid):
        with self.lock:
            if not self.process or self.process.poll() is not None:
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
