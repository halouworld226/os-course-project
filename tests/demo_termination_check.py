"""The admin demo kill route terminates an owned real worker and recovers."""
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acceptance import until
from client import LocalSession
from demo import ProcessDemo
from web import WebApp, ppm_to_bmp


def main(server):
    env = dict(os.environ, OS_WORKERS="4", OS_DEMO_DELAY_MS="300", OS_DEMO_AUTO_HALF="0")
    source = b"P6\n256 256\n255\n" + bytes((20, 70, 210)) * (256 * 256)
    with tempfile.TemporaryDirectory(prefix="os-demo-terminate-") as directory:
        with LocalSession(server, Path(directory) / "backend", env=env) as session:
            def send(command, payload=None, user="admin"):
                return session.request("AUTH " + user + " demo123\n" + command, payload)

            app = WebApp(send, directory)
            demo = ProcessDemo(server, directory, ppm_to_bmp)
            # Keep the actual C++ protocol/worker implementation; only transport
            # uses its supported pipes so this test also works without sockets.
            demo.send = send
            demo.process = session.process
            app.demo = demo
            app.sessions.update(review_admin="admin", review_alice="alice")
            admin = {"Cookie": "os_session=review_admin"}
            ordinary = {"Cookie": "os_session=review_alice"}
            job_id = None
            try:
                path = "/api/demo/terminate?pid="
                assert app.dispatch("POST", path + "1", {}, b"")[0] == 401
                assert app.dispatch("POST", path + "1", ordinary, b"")[0] == 403
                for invalid in ("", "0", "-1", "1\nKILL 2", "not-a-pid"):
                    assert app.dispatch("POST", path + quote(invalid, safe=""), admin, b"")[0] == 409
                job_id = send("ENQUEUE INVERT", source).decode()
                queues = until(lambda: json.loads(send("QUEUES")), lambda value: len(value["workers"]) == 4)
                pid = queues["workers"][0]["pid"]
                code, _, payload = app.dispatch("POST", path + str(pid), admin, b"")
                assert code == 200 and json.loads(payload)["terminated"] is True, (code, payload)
                final = until(lambda: json.loads(send("STATUS " + job_id)),
                              lambda value: value["state"] in ("complete", "failed"))
                assert final["state"] == "complete", final
                events = final["events"]
                assert any(event["event"] == "worker_exit" and event["worker_pid"] == pid for event in events)
                assert any(event["event"] == "tile_requeued" for event in events)
                committed = [event["tile_id"] for event in events if event["event"] == "tile_committed"]
                assert len(committed) == len(set(committed)) == 16
                assert send("GET " + job_id) == b"P6\n256 256\n255\n" + bytes((235, 185, 45)) * (256 * 256)
                assert app.dispatch("POST", path + str(pid), admin, b"")[0] == 409
                demo.process = None
                assert app.dispatch("POST", path + "1", admin, b"")[0] == 409
            finally:
                if job_id:
                    try:
                        send("CANCEL " + job_id)
                    except ValueError:
                        pass
                demo.process = None  # LocalSession owns the child process lifecycle.
                app.close()
    print("PASS: demo admin kill, PID validation, real exit/retry, unique tiles and exact result")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
