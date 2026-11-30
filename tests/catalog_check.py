"""Completed jobs remain discoverable from the inode image without a web manifest."""

import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession, sample_ppm
from web import WebApp
from web_smoke import login


def main(executable):
    with tempfile.TemporaryDirectory(prefix="os-catalog-") as directory:
        with LocalSession(executable, directory) as session:
            job_id = session.request("AUTH alice demo123\nSUBMIT INVERT", sample_ppm()).decode()
        with LocalSession(executable, directory) as session:
            listing = json.loads(session.request("AUTH alice demo123\nLIST"))["jobs"]
            assert listing == [{"job_id": job_id, "owner": "alice"}], listing
            assert json.loads(session.request("AUTH bob demo123\nLIST"))["jobs"] == []
            assert json.loads(session.request("AUTH admin demo123\nLIST"))["jobs"] == listing
            app = WebApp(session.request, directory, serialize_backend=False)
            try:
                alice, bob, admin = (login(app, user) for user in ("alice", "bob", "admin"))
                for headers in (alice, admin):
                    code, _, body = app.dispatch("GET", "/api/jobs", headers, b"")
                    jobs = json.loads(body)["jobs"]
                    assert code == 200 and len(jobs) == 1, body
                    record = jobs[0]
                    assert record["job_id"] == job_id and record["state"] == "complete", record
                    code, _, image = app.dispatch("GET", f"/api/jobs/{record['ticket']}/download", headers, b"")
                    assert code == 200 and image == session.request(f"GET {job_id}")
                assert json.loads(app.dispatch("GET", "/api/jobs", bob, b"")[2])["jobs"] == []
            finally:
                app.close()
    print("PASS: persistent C++ catalog, owner filtering and web discovery without web-jobs.json")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
