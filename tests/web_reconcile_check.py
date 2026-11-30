"""Reconcile an ENQUEUE/list race using a real completed C++ job."""

import json
from pathlib import Path
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession, sample_ppm
from web import WebApp
from web_smoke import login


def main(executable):
    with tempfile.TemporaryDirectory(prefix="os-web-reconcile-") as directory:
        with LocalSession(executable, directory) as session:
            ready, release = threading.Event(), threading.Event()
            fail_status = threading.Event()

            def backend(command, payload=None):
                if "\nENQUEUE " in command:
                    job_id = session.request(command, payload)
                    deadline = time.monotonic() + 10
                    while json.loads(session.request(b"STATUS ".decode() + job_id.decode()))["state"] != "complete":
                        assert time.monotonic() < deadline
                        time.sleep(.01)
                    ready.set()
                    assert release.wait(timeout=5)
                    return job_id
                if "\nSTATUS " in command and fail_status.is_set():
                    fail_status.clear()
                    raise ValueError("server is busy; retry shortly")
                return session.request(command, payload)

            app = WebApp(backend, directory, serialize_backend=False)
            try:
                alice = login(app, "alice")
                code, _, body = app.dispatch("POST", "/api/jobs", alice, sample_ppm())
                assert code == 202
                ticket = json.loads(body)["ticket"]
                assert ready.wait(timeout=10)
                # The backend has committed the job but the submit thread has
                # not yet received its ID. Reconciliation discovers it first.
                app.dispatch("GET", "/api/jobs", alice, b"")
                if "--no-overload" not in sys.argv:
                    fail_status.set()
                release.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    with app.lock:
                        record = dict(app.jobs[ticket])
                    if record["state"] in ("complete", "failed"):
                        break
                    time.sleep(.02)
                assert record["state"] == "complete", "one transient STATUS overload must not fail the accepted job"
                jobs = json.loads(app.dispatch("GET", "/api/jobs", alice, b"")[2])["jobs"]
                assert len(jobs) == 1 and jobs[0]["ticket"] == ticket, "catalog import duplicated the original submitted ticket"
            finally:
                release.set()
                app.close()
    print("PASS: atomic job binding/catalog deduplication and transient status-overload recovery")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
