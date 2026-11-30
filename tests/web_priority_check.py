"""An accepted high-priority job must reach C++ while two normal jobs run."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession
from web import WebApp
from web_smoke import login


def main(executable):
    previous = os.environ.get("OS_DEMO_DELAY_MS")
    os.environ["OS_DEMO_DELAY_MS"] = "250"
    try:
        with tempfile.TemporaryDirectory(prefix="os-web-priority-") as directory:
            with LocalSession(executable, directory) as session:
                app = WebApp(session.request, directory, serialize_backend=False)
                try:
                    alice, bob = login(app, "alice"), login(app, "bob")
                    normal = b"P6\n512 256\n255\n" + bytes((10, 80, 200)) * (512 * 256)
                    tickets = []
                    for user in (alice, bob):
                        code, _, body = app.dispatch("POST", "/api/jobs", user, normal)
                        assert code == 202, body
                        tickets.append((json.loads(body)["ticket"], user))
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        records = [json.loads(app.dispatch("GET", f"/api/jobs/{t}", u, b"")[2]) for t, u in tickets]
                        if all("job_id" in r for r in records):
                            break
                        time.sleep(.02)
                    assert all("job_id" in r for r in records), records
                    code, _, body = app.dispatch("POST", "/api/jobs?priority=high", alice, b"P6\n1 1\n255\n\x01\x02\x03")
                    assert code == 202, body
                    ticket = json.loads(body)["ticket"]
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        high = json.loads(app.dispatch("GET", f"/api/jobs/{ticket}", alice, b"")[2])
                        if high["state"] == "complete":
                            break
                        time.sleep(.02)
                    assert high["state"] == "complete", "web submission threads hid the accepted high-priority job from C++"
                    normal_status = json.loads(session.request(f"STATUS {records[0]['job_id']}"))
                    assert normal_status["tile_complete"] < normal_status["tile_total"], normal_status
                    print("PASS: third high-priority web job completes while two normal jobs remain")
                finally:
                    app.close()
    finally:
        if previous is None:
            os.environ.pop("OS_DEMO_DELAY_MS", None)
        else:
            os.environ["OS_DEMO_DELAY_MS"] = previous


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
