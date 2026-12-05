"""Exercise cooperative cancellation with a real scheduler, store and web bridge."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from acceptance import backend, until
from smoke import serial_reference
from web import WebApp
from web_smoke import login
from extensions.integration.web_recovery import with_recovery


def rejected(action):
    try:
        action()
    except ValueError:
        return
    raise AssertionError("backend unexpectedly accepted the request")


def main(server, tcp):
    os.environ.update(OS_WORKERS="1", OS_DEMO_DELAY_MS="150", OS_RECOVERY="1")
    large = b"P6\n512 256\n255\n" + bytes((20, 70, 210)) * (512 * 256)
    small = b"P6\n1 1\n255\n" + bytes((50, 100, 150))
    with tempfile.TemporaryDirectory() as directory:
        disk = Path(directory) / "backend"
        with backend(server, disk, tcp) as send:
            def admin(command):
                return json.loads(send("AUTH admin demo123\n" + command))

            initial = admin("INODES")
            pids = admin("QUEUES")["slots"]
            app = with_recovery(WebApp)(send, directory, serialize_backend=False)
            try:
                alice, bob, manager = [login(app, name) for name in ("alice", "bob", "admin")]
                def http(method, path, who, data=b"", expected=200):
                    code, _, payload = app.dispatch(method, path, who, data)
                    assert code == expected, (code, payload)
                    return json.loads(payload)

                ticket = http("POST", "/api/jobs", alice, large, 202)["ticket"]
                path = "/api/jobs/" + ticket
                job = until(lambda: http("GET", path, alice),
                            lambda j: j.get("status", {}).get("tile_complete", 0) > 0)
                job_id = job["job_id"]
                assert admin("INODES")["free_blocks"] < initial["free_blocks"]
                queued = send("AUTH bob demo123\nENQUEUE INVERT", small).decode()
                # All earlier normal tiles still precede this job on the sole worker.
                assert admin("CANCEL " + queued)["events"] == []
                survivor = send("AUTH bob demo123\nENQUEUE INVERT", small).decode()
                rejected(lambda: send("AUTH bob demo123\nCANCEL " + job_id))
                http("POST", path + "/cancel", bob, expected=404)
                cancelled = http("POST", path + "/cancel", alice)
                assert cancelled["state"] == "cancelled"
                assert http("POST", path + "/cancel", manager) == cancelled
                assert admin("CANCEL " + job_id) == cancelled["status"]
                assert all(j["job_id"] != job_id for j in admin("ACTIVE")["jobs"])
                queues = admin("QUEUES")
                assert all(t["job_id"] != job_id for t in queues["normal_queue"])
                http("GET", path + "/download", alice, expected=409)
                rejected(lambda: send("AUTH alice demo123\nTILE " + job_id + " 0"))
                until(lambda: admin("STATUS " + survivor), lambda j: j["state"] == "complete")
                assert send("AUTH bob demo123\nGET " + survivor) == serial_reference(small, "invert")
                assert admin("QUEUES")["slots"] == pids
                assert admin("STATUS " + job_id) == cancelled["status"]
                rejected(lambda: admin("CANCEL " + survivor))
                assert http("GET", path, alice)["state"] == "cancelled"

                # Compare exact allocation against the same survivor alone on a fresh disk.
                with backend(server, Path(directory) / "control", tcp) as control:
                    control("AUTH bob demo123\nSUBMIT INVERT", small)
                    baseline = json.loads(control("AUTH admin demo123\nINODES"))
                stats = admin("INODES")
                assert (stats["used"], stats["free_blocks"]) == (baseline["used"], baseline["free_blocks"])
                # Race a cancellation against the last (only) tile's return.
                for delay in (0, .145, .15, .155, .25):
                    target = send("AUTH alice demo123\nENQUEUE INVERT", small).decode()
                    time.sleep(delay)
                    try:
                        terminal = admin("CANCEL " + target)
                    except ValueError:
                        until(lambda: admin("STATUS " + target), lambda j: j["state"] == "complete")
                        assert send("AUTH alice demo123\nGET " + target) == serial_reference(small, "invert")
                    else:
                        assert terminal["state"] == "cancelled"
                        rejected(lambda: send("AUTH alice demo123\nGET " + target))
            finally:
                app.close()
        with backend(server, disk, tcp) as reopened:
            assert not json.loads(reopened("AUTH admin demo123\nACTIVE"))["jobs"]
            ids = {j["job_id"] for j in json.loads(reopened("AUTH admin demo123\nLIST"))["jobs"]}
            assert survivor in ids and not {job_id, queued} & ids
            app = with_recovery(WebApp)(reopened, directory, serialize_backend=False)
            try:
                alice = login(app, "alice")
                assert http("GET", path, alice)["state"] == "cancelled"
            finally:
                app.close()
    print("PASS: cancellation, permissions, cleanup, late results, publication race and reopen")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()), "--tcp" in sys.argv)
