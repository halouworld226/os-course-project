"""Actual HTTP clients -> web bridge -> actual TCP C++ service acceptance."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acceptance import backend, until
from smoke import serial_reference
from web import WebApp, handler_for


@contextmanager
def website(send, directory):
    app = WebApp(send, directory, serialize_backend=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(app))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app.close()


def client(base, user):
    opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def call(path, body=None):
        with opener.open(Request(base + path, data=body), timeout=20) as response:
            return response.read()

    call("/api/login", json.dumps({"username": user, "password": "demo123"}).encode())
    return call


def main(executable):
    previous = os.environ.get("OS_DEMO_DELAY_MS")
    os.environ["OS_DEMO_DELAY_MS"] = "100"
    try:
        with tempfile.TemporaryDirectory(prefix="os-http-network-") as directory:
            with backend(executable, Path(directory) / "backend", True) as send:
                with website(send, Path(directory) / "web") as base:
                    alice, bob, admin = (client(base, user) for user in ("alice", "bob", "admin"))
                    normal = b"P6\n512 512\n255\n" + bytes((20, 70, 210)) * (512 * 512)
                    high = b"P6\n65 65\n255\n" + bytes((5, 90, 200)) * (65 * 65)
                    with ThreadPoolExecutor(max_workers=2) as clients:
                        futures = [clients.submit(call, "/api/jobs?operation=grayscale", normal) for call in (alice, bob)]
                        tickets = [json.loads(f.result(timeout=15))["ticket"] for f in futures]
                    queues = until(lambda: json.loads(admin("/api/queues")), lambda q: len(q["workers"]) == 4)
                    pid = queues["workers"][0]["pid"]
                    admin(f"/api/workers/{pid}/terminate", b"")
                    high_ticket = json.loads(bob("/api/jobs?operation=invert&priority=high", high))["ticket"]
                    high_record = until(lambda: json.loads(bob(f"/api/jobs/{high_ticket}")), lambda j: j["state"] in ("complete", "failed"))
                    assert high_record["state"] == "complete", high_record
                    records = [json.loads(call(f"/api/jobs/{ticket}")) for call, ticket in zip((alice, bob), tickets)]
                    assert any(record["state"] != "complete" for record in records)
                    for call, ticket in zip((alice, bob), tickets):
                        record = until(lambda: json.loads(call(f"/api/jobs/{ticket}")), lambda j: j["state"] in ("complete", "failed"))
                        assert record["state"] == "complete", record
                        assert call(f"/api/jobs/{ticket}/download") == serial_reference(normal, "grayscale")
                        assert call(f"/api/jobs/{ticket}/tiles/0")[:2] == b"BM"
                    assert bob(f"/api/jobs/{high_ticket}/download") == serial_reference(high, "invert")
                    assert any(e["event"] == "worker_exit" for job in json.loads(admin("/api/jobs"))["jobs"] for e in job["status"]["events"])
                    try:
                        bob(f"/api/jobs/{tickets[0]}/download")
                    except HTTPError as error:
                        assert error.code == 404
                    else:
                        raise AssertionError("HTTP ownership isolation failed")
                # New web state directory: persistent catalog must rediscover jobs.
                with website(send, Path(directory) / "fresh-web") as base:
                    admin = client(base, "admin")
                    assert len(json.loads(admin("/api/jobs"))["jobs"]) == 3
                    alice, bob = client(base, "alice"), client(base, "bob")
                    ticket = json.loads(alice("/api/jobs", normal))["ticket"]
                    path = f"/api/jobs/{ticket}"
                    until(lambda: json.loads(alice(path)), lambda job: bool(job.get("job_id")))
                    try:
                        bob(path + "/cancel", b"")
                    except HTTPError as error:
                        assert error.code == 404
                    else:
                        raise AssertionError("HTTP accepted cross-user cancellation")
                    assert json.loads(admin(path + "/cancel", b""))["state"] == "cancelled"
                    assert json.loads(alice(path + "/cancel", b""))["state"] == "cancelled"
                    try:
                        alice(path + "/download")
                    except HTTPError as error:
                        assert error.code == 409
                    else:
                        raise AssertionError("HTTP accepted a cancelled download")
        print("PASS: actual HTTP/TCP, simultaneous users, third high-priority job, admin recovery, exact pixels and fresh-web discovery")
    finally:
        if previous is None:
            os.environ.pop("OS_DEMO_DELAY_MS", None)
        else:
            os.environ["OS_DEMO_DELAY_MS"] = previous


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
