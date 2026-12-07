"""Loopback web demonstration backed by the C++ image-processing service."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import struct
import threading
import time
from urllib.parse import parse_qs, urlsplit

from client import MAX_FRAME, request, sample_ppm


ACCOUNTS = {"alice": "user", "bob": "user", "admin": "admin"}
PASSWORD = "demo123"
STATIC = Path(__file__).resolve().parent / "static"


def ppm_to_bmp(ppm):
    """Convert P6 RGB into a browser-readable BMP without imaging packages."""
    position = 0

    def token():
        nonlocal position
        while position < len(ppm):
            if ppm[position:position + 1].isspace():
                position += 1
            elif ppm[position] == 35:
                end = ppm.find(b"\n", position)
                position = len(ppm) if end < 0 else end + 1
            else:
                break
        start = position
        while position < len(ppm) and not ppm[position:position + 1].isspace() and ppm[position] != 35:
            position += 1
        return ppm[start:position]

    if token() != b"P6":
        raise ValueError("Expected a P6 PPM result")
    width, height, maximum = int(token()), int(token()), int(token())
    if not (1 <= width <= 2048 and 1 <= height <= 2048 and maximum == 255):
        raise ValueError("Invalid PPM dimensions or channel range")
    if position == len(ppm) or not ppm[position:position + 1].isspace():
        raise ValueError("Missing raster separator")
    separator = ppm[position]
    position += 1
    expected = width * height * 3
    if separator == 13 and ppm[position:position + 1] == b"\n" and len(ppm) - position == expected + 1:
        position += 1
    if len(ppm) - position != expected:
        raise ValueError("Invalid PPM raster length")
    stride = (width * 3 + 3) & ~3
    image = bytearray(stride * height)
    for y in range(height):
        source = position + y * width * 3
        target = (height - 1 - y) * stride
        row = ppm[source:source + width * 3]
        image[target:target + width * 3:3] = row[2::3]
        image[target + 1:target + width * 3:3] = row[1::3]
        image[target + 2:target + width * 3:3] = row[0::3]
    header = struct.pack("<2sIHHI", b"BM", 54 + len(image), 0, 0, 54)
    header += struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(image), 2835, 2835, 0, 0)
    return header + image


class WebApp:
    def __init__(self, backend, data_directory, serialize_backend=True):
        self.backend = backend
        self.lock = threading.RLock()
        self.backend_lock = threading.Lock()
        self.serialize_backend = serialize_backend
        # Every admitted job must reach the scheduler, including a high-priority
        # arrival while other submissions are being polled. Admission is capped
        # at eight below, so polling threads cannot hide accepted jobs in a
        # second, priority-blind queue.
        self.executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="image-submit")
        self.sessions = {}
        self.demo_clients = {}
        self.demo = None
        self.manifest = Path(data_directory).resolve() / "web-jobs.json"
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        self.jobs = json.loads(self.manifest.read_text(encoding="utf-8")) if self.manifest.exists() else {}
        for job in self.jobs.values():
            if job["state"] in ("processing", "queued", "running"):
                job.update(state="failed", error="The web bridge restarted before submission completed")

    def close(self):
        self.executor.shutdown(wait=True)
        if self.demo:
            self.demo.close()

    def save(self):
        temporary = self.manifest.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.jobs), encoding="utf-8")
        temporary.replace(self.manifest)

    def send(self, command, payload=None, username="admin"):
        authenticated_command = f"AUTH {username} {PASSWORD}\n{command}"
        # Read-only requests may be retried after a transient busy response or
        # transport error. Never repeat ENQUEUE/SUBMIT/KILL after an ambiguous
        # disconnect: those requests have side effects.
        idempotent = command.split(" ", 1)[0] in {"STATUS", "LIST", "GET", "SOURCE", "TILE", "ACTIVE", "QUEUES", "INODES", "CONFIG"}
        for attempt in range(3):
            try:
                with self.backend_lock if self.serialize_backend else nullcontext():
                    return self.backend(authenticated_command, payload)
            except (OSError, ValueError) as error:
                transient = isinstance(error, OSError) or str(error).startswith("server is busy;")
                if not idempotent or not transient or attempt == 2:
                    raise
                time.sleep(.1 * (attempt + 1))

    def bind_job(self, ticket, job_id):
        with self.lock:
            self.jobs[ticket].update(job_id=job_id, state="queued")
            # LIST can discover a fast completed job before ENQUEUE returns to
            # this thread. Keep the original ticket returned to the HTTP user.
            self.jobs.pop("cpp-" + job_id, None)
            self.save()

    def sync_completed(self, username):
        """The inode image is the source of truth, including CLI-created jobs."""
        if self.serialize_backend:
            return
        listing = json.loads(self.send("LIST", username=username))["jobs"]
        changed = False
        for entry in listing:
            job_id = entry["job_id"]
            with self.lock:
                existing = next((job for job in self.jobs.values() if job.get("job_id") == job_id), None)
                synthetic = "cpp-" + job_id
                if existing and existing["ticket"] != synthetic and synthetic in self.jobs:
                    self.jobs.pop(synthetic)
                    changed = True
                if existing and existing["state"] == "complete":
                    continue
            status = json.loads(self.send(f"STATUS {job_id}", username=username))
            with self.lock:
                existing = next((job for job in self.jobs.values() if job.get("job_id") == job_id), None)
                ticket = existing["ticket"] if existing else "cpp-" + job_id
                self.jobs[ticket] = {**(existing or {}), "ticket": ticket, "job_id": job_id, "owner": entry["owner"],
                                     "operation": status["operation"], "priority": status["priority"],
                                     "state": "complete", "status": status,
                                     "fault_requested": existing.get("fault_requested", False) if existing else False}
                changed = True
        if changed:
            with self.lock:
                self.save()

    def complete(self, ticket, operation, image, fault, priority):
        try:
            with self.lock:
                username = self.jobs[ticket]["owner"]
            verb = "SUBMIT" if self.serialize_backend else "ENQUEUE"
            command = f"{verb} {operation.upper()}" + (" HIGH" if priority == "high" else "") + (" FAULT" if fault else "")
            job_id = self.send(command, image, username).decode("ascii")
            self.bind_job(ticket, job_id)
            while True:
                status = json.loads(self.send(f"STATUS {job_id}", username=username))
                with self.lock:
                    if self.jobs[ticket]["state"] == "cancelled":
                        return
                    self.jobs[ticket].update(state=status["state"], job_id=job_id, status=status)
                    self.save()
                if status["state"] == 'complete' and self.jobs[ticket].get('scenario') and self.demo:
                    actual = ppm_to_bmp(self.send('GET ' + job_id, username=username))
                    expected = self.demo.reference(image, operation)
                    commits = [event['tile_id'] for event in status['events'] if event['event'] == 'tile_committed']
                    unique = len(commits) == len(set(commits)) == status['tile_total']
                    with self.lock:
                        self.jobs[ticket]['verification'] = {'pixels_equal': actual == expected,
                            'unique_tiles': unique, 'passed': actual == expected and unique}
                        self.save()
                if status["state"] in ("complete", "failed", "cancelled"):
                    break
                time.sleep(.3)
        except Exception as error:
            with self.lock:
                if self.jobs[ticket]["state"] == "cancelled":
                    return
                self.jobs[ticket].update(state="failed", error=str(error))
                self.save()

    def demo_snapshot(self):
        snapshot = self.demo.snapshot()
        with self.lock:
            changed = False
            for record in snapshot['jobs']:
                status = record['status']
                if status:
                    ticket = 'cpp-' + status['job_id']
                    job = self.jobs.get(ticket)
                    if job and (job['state'] != status['state'] or job.get('status') != status):
                        job.update(state=status['state'], status=status)
                        changed = True
            if changed:
                self.save()
        return snapshot

    def scenario(self, kind):
        if self.serialize_backend:
            raise ValueError('Scenario requires the persistent C++ service')
        if self.demo and self.demo.run_id:
            self.demo_snapshot()
        # Leave enough time to observe backlog and choose a busy worker manually.
        config = json.loads(self.send('CONFIG'))
        if config['delay_ms'] < 1000:
            self.send('DELAY 1000')
        image = b'P6\n512 512\n255\n' + bytes((23, 91, 187)) * (512 * 512)
        with self.lock:
            pending = sum(j['state'] in ('processing', 'queued', 'running') for j in self.jobs.values())
            count = 2 if kind == 'priority' else 1
            if pending + count > 8:
                raise ValueError('Wait for pending jobs to finish')
            tickets = []
            for index in range(count):
                ticket = secrets.token_hex(12)
                self.jobs[ticket] = {'ticket': ticket, 'owner': 'admin', 'operation': 'invert',
                    'priority': 'high' if index else 'normal', 'fault_requested': False, 'state': 'processing', 'scenario': kind}
                tickets.append(ticket)
            self.save()
        self.executor.submit(self.complete, tickets[0], 'invert', image, False, 'normal')
        if kind == 'priority':
            high_image = (STATIC.parent / 'samples' / 'high.ppm').read_bytes()
            def enqueue_high():
                try:
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        with self.lock:
                            normal = dict(self.jobs[tickets[0]])
                        job_id = normal.get('job_id')
                        if job_id:
                            status = json.loads(self.send('STATUS ' + job_id))
                            queues = json.loads(self.send('QUEUES'))
                            if (any(e['event'] == 'tile_dispatched' for e in status['events']) and
                                    any(t['job_id'] == job_id for t in queues['normal_queue'])):
                                self.complete(tickets[1], 'invert', high_image, False, 'high')
                                return
                        if normal['state'] in ('failed', 'cancelled', 'complete'):
                            break
                        time.sleep(.02)
                    raise ValueError('Normal backlog was not observed; high-priority job was not submitted')
                except Exception as error:
                    with self.lock:
                        self.jobs[tickets[1]].update(state='failed', error=str(error))
                        self.save()
            self.executor.submit(enqueue_high)
        return {'kind': kind, 'tickets': tickets, 'delay_ms': max(config['delay_ms'], 1000)}

    def authenticated(self, headers):
        cookie = SimpleCookie()
        try:
            cookie.load(headers.get("Cookie", ""))
        except Exception:
            return None
        value = cookie.get("os_session")
        with self.lock:
            return self.sessions.get(value.value) if value else None

    @staticmethod
    def response(status, data, mime="application/json", extra=None):
        payload = json.dumps(data).encode("utf-8") if mime == "application/json" else data
        headers = {"Content-Type": mime, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        headers.update(extra or {})
        return status, headers, payload

    def dispatch(self, method, target, headers, body):
        path = urlsplit(target).path
        query = parse_qs(urlsplit(target).query)
        if method == "GET" and path in ('/demo.html', '/worker.html'):
            return self.response(302, b'', 'text/plain', {'Location': '/'})
        if method == "GET" and path in ("/", "/demo-launcher.js", "/app.js", "/tile-state.js", "/tile-loader.js", "/style.css", "/vendor/bootstrap/bootstrap.min.css", "/vendor/bootstrap/bootstrap.bundle.min.js"):
            filename, mime = {"/": ("index.html", "text/html; charset=utf-8"),
                              "/demo-launcher.js": ("demo-launcher.js", "text/javascript; charset=utf-8"),
                              "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                              "/tile-state.js": ("tile-state.js", "text/javascript; charset=utf-8"),
                              "/tile-loader.js": ("tile-loader.js", "text/javascript; charset=utf-8"),
                              "/style.css": ("style.css", "text/css; charset=utf-8"),
                              "/vendor/bootstrap/bootstrap.min.css": ("vendor/bootstrap/bootstrap.min.css", "text/css; charset=utf-8"),
                              "/vendor/bootstrap/bootstrap.bundle.min.js": ("vendor/bootstrap/bootstrap.bundle.min.js", "text/javascript; charset=utf-8")}[path]
            return self.response(200, (STATIC / filename).read_bytes(), mime)
        if method == "POST" and path == "/api/login":
            try:
                credentials = json.loads(body)
                username = credentials.get("username", "")
                valid = username in ACCOUNTS and secrets.compare_digest(credentials.get("password", ""), PASSWORD)
            except (ValueError, TypeError, AttributeError):
                valid = False
            if not valid:
                return self.response(401, {"error": "Invalid demo account or password"})
            session = secrets.token_urlsafe(32)
            with self.lock:
                self.sessions[session] = username
            return self.response(200, {"username": username, "role": ACCOUNTS[username]}, extra={
                "Set-Cookie": f"os_session={session}; HttpOnly; SameSite=Strict; Path=/"})

        username = self.authenticated(headers)
        demo_token = headers.get('X-Demo-Token') or query.get('demo_token', [''])[0]
        demo_client = self.demo_clients.get(demo_token) if demo_token else None
        if demo_client and (not self.demo or self.demo.run_id != demo_client[1]):
            demo_client = None
        if method == 'POST' and path == '/api/demo/client-login':
            if not self.demo:
                return self.response(503, {'error': '演示服务尚未启动。'})
            try:
                slot = int(query.get('slot', ['-1'])[0])
            except ValueError:
                slot = -1
            if slot not in range(4) or len(self.demo.jobs) != 4:
                return self.response(409, {'error': '等待四个客户端作业启动。'})
            if query.get('run', [''])[0] != self.demo.run_id:
                return self.response(409, {'error': '等待本轮演示启动。'})
            try:
                credentials = json.loads(body)
            except (ValueError, TypeError):
                credentials = {}
            if not isinstance(credentials, dict):
                credentials = {}
            password = credentials.get('password', '')
            if (credentials.get('username') != self.demo.jobs[slot]['user'] or
                    not isinstance(password, str) or not secrets.compare_digest(password, PASSWORD)):
                return self.response(401, {'error': '测试账号或密码错误。'})
            token = secrets.token_urlsafe(32)
            self.demo_clients[token] = (slot, self.demo.run_id)
            return self.response(200, {'token': token, 'username': self.demo.jobs[slot]['user'], 'role': 'user'})
        if demo_token and not demo_client:
            return self.response(401, {'error': '演示会话已结束。'})
        if demo_client:
            slot = demo_client[0]
            username = self.demo.jobs[slot]['user']
            if method == 'GET' and path == '/api/me':
                return self.response(200, {'username': username, 'role': 'user'})
            if method == 'POST' and path == '/api/logout':
                self.demo_clients.pop(demo_token, None)
                return self.response(200, {})
            if method == 'GET' and path == '/api/demo/source':
                return self.response(200, self.demo.jobs[slot]['source'], 'image/x-portable-pixmap')
            if method == 'POST' and path == '/api/demo/submit':
                try:
                    job_id = self.demo.submit(slot, body, run_id=demo_client[1])
                    if self.demo.sender:
                        with self.lock:
                            ticket = 'cpp-' + job_id
                            self.jobs.setdefault(ticket, {'ticket': ticket, 'job_id': job_id,
                                'owner': username, 'operation': self.demo.operation, 'priority': 'normal',
                                'state': 'queued', 'fault_requested': False})
                            self.save()
                    return self.response(202, {'ticket': f'demo-{slot}', 'job_id': job_id})
                except (OSError, ValueError) as error:
                    return self.response(409, {'error': str(error)})
            if path.startswith('/api/jobs/demo-'):
                snapshot = self.demo_snapshot()
                if slot >= len(snapshot['jobs']):
                    return self.response(409, {'error': '演示作业尚未就绪。'})
                if path.split('/')[3] != f'demo-{slot}':
                    return self.response(403, {'error': '只能查看本客户端作业。'})
                record = snapshot['jobs'][slot]
                status = record['status']
                ticket = f'demo-{slot}'
                if status is None:
                    return self.response(404, {'error': '作业尚未提交。'})
                job = {'ticket': ticket, 'job_id': status['job_id'], 'owner': record['user'],
                       'operation': status['operation'], 'priority': status['priority'],
                       'state': status['state'], 'status': status, 'fault_requested': True}
                if path == f'/api/jobs/{ticket}':
                    return self.response(200, job)
                if path == f'/api/jobs/{ticket}/source' and status['state'] == 'complete':
                    return self.response(200, ppm_to_bmp(self.demo.jobs[slot]['source']), 'image/bmp')
                if path == f'/api/jobs/{ticket}/preview' and status['state'] == 'complete':
                    return self.response(200, ppm_to_bmp(self.demo.download(slot)), 'image/bmp')
                if path == f'/api/jobs/{ticket}/download' and status['state'] == 'complete':
                    return self.response(200, self.demo.download(slot), 'image/x-portable-pixmap',
                                         {'Content-Disposition': 'attachment; filename="demo-result.ppm"'})
                prefix = f'/api/jobs/{ticket}/tiles/'
                if path.startswith(prefix) and path[len(prefix):].isdecimal():
                    try:
                        return self.response(200, ppm_to_bmp(self.demo.tile(slot, path[len(prefix):])), 'image/bmp')
                    except (OSError, ValueError) as error:
                        return self.response(409, {'error': str(error)})
                return self.response(403, {'error': '只能查看本客户端作业。'})
        if not username:
            return self.response(401, {"error": "Sign in to continue"})
        if path.startswith('/api/demo'):
            if username != 'admin':
                return self.response(403, {'error': '此功能需要管理员账号。'})
            if not self.demo:
                return self.response(503, {'error': '请使用 --server 指定本地 C++ 程序。'})
            try:
                if method == 'POST' and path == '/api/demo/reset':
                    supplied = json.loads(body) if body else {}
                    if not isinstance(supplied, dict) or not isinstance(supplied.get('run_id'), str):
                        return self.response(400, {'error': '请提供当前 run_id。'})
                    result = self.demo.reset(supplied['run_id'])
                    self.demo_clients.clear()
                    return self.response(200, result)
                if path == '/api/demo/settings' and method in ('GET', 'POST'):
                    if method == 'POST':
                        supplied = json.loads(body)
                        delay = supplied.get('delay_ms') if isinstance(supplied, dict) else None
                        if type(delay) is not int or not 0 <= delay <= 2000:
                            return self.response(400, {'error': 'delay_ms must be an integer from 0 to 2000'})
                        return self.response(200, json.loads(self.send(f'DELAY {delay}')))
                    return self.response(200, json.loads(self.send('CONFIG')))
                if method == 'POST' and path == '/api/demo/scenario':
                    supplied = json.loads(body)
                    kind = supplied.get('kind') if isinstance(supplied, dict) else None
                    if kind not in ('priority', 'recovery'):
                        return self.response(400, {'error': 'kind must be priority or recovery'})
                    return self.response(202, self.scenario(kind))
                if method == 'GET' and path == '/api/demo/sample':
                    index = int(query.get('client', ['-1'])[0])
                    if index not in range(4):
                        raise ValueError('无效的客户端编号。')
                    name = ('normal', 'normal-2', 'normal-3', 'normal-4')[index]
                    return self.response(200, (STATIC.parent / 'samples' / (name + '.ppm')).read_bytes(),
                                         'image/x-portable-pixmap')
                if method == 'POST' and path == '/api/demo/start':
                    supplied = json.loads(body) if body else {}
                    if not isinstance(supplied, dict):
                        raise ValueError('请输入包含 images 和 operation 的对象。')
                    raw = supplied.get('images', [])
                    if not isinstance(raw, list) or len(raw) != 4 or any(not isinstance(item, str) for item in raw):
                        raise ValueError('请选择四张 PPM 图片。')
                    sources = [base64.b64decode(item, validate=True) for item in raw]
                    return self.response(202, self.demo.start(sources, supplied.get('operation', 'grayscale')))
                if method == 'GET' and path == '/api/demo':
                    return self.response(200, self.demo_snapshot())
                if method == 'POST' and path == '/api/demo/terminate':
                    return self.response(200, self.demo.terminate(query.get('pid', [''])[0]))
                if method == 'GET' and path == '/api/demo/download':
                    index = int(query.get('client', ['-1'])[0])
                    return self.response(200, self.demo.download(index), 'image/x-portable-pixmap',
                        {'Content-Disposition': 'attachment; filename="demo-result.ppm"'})
                if method == 'GET' and path == '/api/demo/preview':
                    index = int(query.get('client', ['-1'])[0])
                    return self.response(200, ppm_to_bmp(self.demo.download(index)), 'image/bmp')
                if method == 'GET' and path == '/api/demo/tile':
                    tile = query.get('id', [''])[0]
                    if not tile.isdecimal():
                        raise ValueError('无效图块编号。')
                    index = int(query.get('client', ['-1'])[0])
                    pixels = self.demo.tile(index, tile)
                    return self.response(200, ppm_to_bmp(pixels), 'image/bmp')
            except (OSError, ValueError, TypeError) as error:
                return self.response(409, {'error': str(error)})
            return self.response(404, {'error': 'Unknown demo endpoint'})
        if method == "GET" and path == "/api/me":
            return self.response(200, {"username": username, "role": ACCOUNTS[username]})
        if method == "GET" and path in ("/api/active", "/api/queues"):
            if ACCOUNTS[username] != "admin":
                return self.response(403, {"error": "Administrator access required"})
            if self.serialize_backend:
                return self.response(200, {"jobs": [], "high_queue": [], "normal_queue": [], "workers": [], "persistent_service": False})
            try:
                return self.response(200, json.loads(self.send("ACTIVE" if path == "/api/active" else "QUEUES")))
            except (OSError, ValueError) as error:
                return self.response(502, {"error": str(error)})
        if method == "POST" and path == "/api/logout":
            cookie = SimpleCookie(headers.get("Cookie", ""))
            with self.lock:
                self.sessions.pop(cookie["os_session"].value, None)
            return self.response(200, {}, extra={"Set-Cookie": "os_session=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"})
        if method == "POST" and path.startswith("/api/workers/") and path.endswith("/terminate"):
            pid = path.split("/")[3]
            if ACCOUNTS[username] != "admin":
                return self.response(403, {"error": "Administrator access required"})
            if self.serialize_backend or not pid.isdecimal():
                return self.response(400, {"error": "Worker termination requires the persistent C++ TCP service"})
            try:
                result = self.send(f"KILL {pid}").decode("utf-8")
                return self.response(200, {"result": result})
            except (OSError, ValueError, TypeError) as error:
                return self.response(409, {"error": str(error)})
        if method == "GET" and path == "/api/sample":
            return self.response(200, sample_ppm(), "image/x-portable-pixmap", {"Content-Disposition": 'attachment; filename="sample.ppm"'})
        if method == "GET" and path == "/api/inodes":
            if ACCOUNTS[username] != "admin":
                return self.response(403, {"error": "Administrator access required"})
            try:
                return self.response(200, json.loads(self.send("INODES")))
            except (OSError, ValueError) as error:
                return self.response(502, {"error": str(error)})
        if method == "POST" and path == "/api/jobs":
            operation = query.get("operation", ["grayscale"])[0]
            fault = query.get("fault", ["0"])[0] == "1"
            priority = query.get("priority", ["normal"])[0]
            if operation not in ("grayscale", "invert") or priority not in ("normal", "high") or not body or len(body) > MAX_FRAME:
                return self.response(400, {"error": "Select grayscale or invert and upload a P6 PPM below 16 MiB"})
            try:
                ppm_to_bmp(body)
            except (ValueError, IndexError):
                return self.response(400, {"error": "Upload a valid P6 PPM image with dimensions up to 2048 × 2048"})
            with self.lock:
                pending = sum(job["state"] in ("processing", "queued", "running") for job in self.jobs.values())
                if pending >= 8:
                    return self.response(429, {"error": "Eight jobs are pending. Wait for a job to finish"})
                ticket = secrets.token_hex(12)
                self.jobs[ticket] = {"ticket": ticket, "owner": username, "operation": operation,
                                     "priority": priority, "fault_requested": fault, "state": "processing"}
                if demo_client:
                    self.jobs[ticket].update(demo_slot=slot, demo_run=self.demo.run_id)
                self.save()
            self.executor.submit(self.complete, ticket, operation, body, fault, priority)
            return self.response(202, {"ticket": ticket})
        if method == "GET" and path == "/api/jobs":
            try:
                self.sync_completed(username)
            except (OSError, ValueError) as error:
                return self.response(502, {"error": str(error)})
            with self.lock:
                jobs = [dict(job) for job in self.jobs.values() if job["owner"] == username or ACCOUNTS[username] == "admin"]
            if demo_client:
                jobs = [job for job in jobs if job.get('demo_slot') == slot and job.get('demo_run') == self.demo.run_id]
                record = self.demo_snapshot()['jobs'][slot]
                status = record['status']
                if status:
                    jobs.append({'ticket': f'demo-{slot}', 'job_id': status['job_id'],
                                 'owner': username, 'operation': status['operation'],
                                 'priority': status['priority'], 'state': status['state'],
                                 'status': status, 'fault_requested': True})
            if not demo_client and username == 'admin' and self.demo and self.demo.run_id:
                records = self.demo_snapshot()['jobs']
                ids = {record['status']['job_id'] for record in records if record['status']}
                jobs = [job for job in jobs if job.get('job_id') not in ids]
                for index, record in enumerate(records):
                    status = record['status']
                    if status:
                        jobs.append({'ticket': f'cpp-{status["job_id"]}', 'job_id': status['job_id'],
                                     'owner': record['user'], 'operation': status['operation'],
                                     'priority': status['priority'], 'state': status['state'], 'status': status,
                                     'fault_requested': False})
            return self.response(200, {"jobs": jobs})
        if method in ("GET", "POST") and path.startswith("/api/jobs/"):
            pieces = path.split("/")
            ticket = pieces[3]
            with self.lock:
                job = dict(self.jobs.get(ticket, {}))
            if not job and username == 'admin' and ticket.startswith('cpp-') and self.demo:
                for record in self.demo_snapshot()['jobs']:
                    status = record['status']
                    if status and ticket == 'cpp-' + status['job_id']:
                        job = {'ticket': ticket, 'job_id': status['job_id'], 'owner': record['user'],
                               'operation': status['operation'], 'priority': status['priority'],
                               'state': status['state'], 'status': status}
                        break
            if demo_client and (job.get("demo_slot") != slot or job.get("demo_run") != self.demo.run_id):
                return self.response(403, {"error": "只能查看本客户端作业。"})
            if not job or (job["owner"] != username and ACCOUNTS[username] != "admin"):
                return self.response(404, {"error": "Job not found"})
            if method == "POST":
                if pieces[4:] != ["cancel"]:
                    return self.response(404, {"error": "Unknown job endpoint"})
                if job["state"] == "cancelled":
                    return self.response(200, job)
                if not job.get("job_id") or job["state"] not in ("queued", "running"):
                    return self.response(409, {"error": "只能取消已接收且尚未完成的作业"})
                try:
                    status = json.loads(self.send(f"CANCEL {job['job_id']}", username=username))
                except ValueError:
                    return self.response(409, {"error": "取消未确认，请刷新作业状态"})
                except OSError:
                    return self.response(502, {"error": "连接中断，请刷新作业状态"})
                with self.lock:
                    self.jobs[ticket].update(state=status["state"], status=status)
                    self.save()
                    return self.response(200, self.jobs[ticket])
            if len(pieces) == 4:
                return self.response(200, job)
            if len(pieces) == 6 and pieces[4] == "tiles" and pieces[5].isdecimal():
                try:
                    tile = self.send(f"TILE {job['job_id']} {pieces[5]}", username=username)
                    return self.response(200, ppm_to_bmp(tile), "image/bmp")
                except (KeyError, OSError, ValueError) as error:
                    return self.response(409, {"error": str(error)})
            if len(pieces) == 5 and pieces[4] in ("preview", "download", "source"):
                if job["state"] != "complete":
                    return self.response(409, {"error": "The C++ service has not completed this job"})
                try:
                    image = self.send(f"{'SOURCE' if pieces[4] == 'source' else 'GET'} {job['job_id']}", username=username)
                    if pieces[4] == "source":
                        return self.response(200, ppm_to_bmp(image), "image/bmp")
                    if pieces[4] == "preview":
                        return self.response(200, ppm_to_bmp(image), "image/bmp")
                    return self.response(200, image, "image/x-portable-pixmap", {
                        "Content-Disposition": f'attachment; filename="{job["job_id"]}.ppm"'})
                except (OSError, ValueError) as error:
                    return self.response(502, {"error": str(error)})
        return self.response(404, {"error": "Unknown endpoint"})


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size < 0 or size > MAX_FRAME:
                    response = app.response(413, {"error": "Request exceeds the 16 MiB limit"})
                else:
                    body = self.rfile.read(size)
                    if len(body) != size:
                        raise ValueError("Truncated request")
                    response = app.dispatch(self.command, self.path, self.headers, body)
            except (OSError, ValueError) as error:
                response = app.response(400, {"error": str(error)})
            status, headers, payload = response
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = handle_request
        do_POST = handle_request

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="build/os_server", help="C++ executable for a persistent local session")
    parser.add_argument("--data", default="demo-data")
    parser.add_argument("--port", type=int, help="connect to the C++ TCP service on this port")
    parser.add_argument("--web-port", type=int, default=8000)
    parser.add_argument("--extensions", action="store_true", help="reconcile recovered jobs and expose extension statistics")
    args = parser.parse_args()
    session = None
    if args.port:
        backend = lambda command, payload: request(args.port, command, payload)
    else:
        from client import LocalSession
        session = LocalSession(args.server, args.data)
        backend = session.request
    app_class = WebApp
    if args.extensions:
        from extensions.integration.web_recovery import with_recovery
        app_class = with_recovery(WebApp)
    app = app_class(backend, args.data, serialize_backend=False)
    from demo import ProcessDemo
    app.demo = ProcessDemo(args.server, args.data, ppm_to_bmp, sender=app.send)
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.web_port), handler_for(app)) as server:
            print(f"Open http://127.0.0.1:{server.server_port} — alice / bob / admin, password {PASSWORD}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
        if session:
            session.close()


if __name__ == "__main__":
    main()
