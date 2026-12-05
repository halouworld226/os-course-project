"""A late high-priority tile must precede normal tiles already waiting >4 s."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession
from acceptance import until


def main(server):
    env = dict(os.environ, OS_WORKERS="4", OS_DEMO_DELAY_MS="1000", OS_DEMO_AUTO_HALF="0")
    normal = b"P6\n512 512\n255\n" + bytes((20, 70, 200)) * (512 * 512)
    high = b"P6\n1 1\n255\n" + bytes((10, 30, 80))
    with tempfile.TemporaryDirectory(prefix="os-strict-priority-") as directory:
        with LocalSession(server, directory, env=env) as session:
            def send(command, payload=None):
                return session.request("AUTH admin demo123\n" + command, payload)

            ids = []
            try:
                normal_id = send("ENQUEUE GRAYSCALE", normal).decode()
                ids.append(normal_id)
                assert len(json.loads(send("QUEUES"))["slots"]) == 4
                # Exceed the old aging promotion threshold while normal work remains.
                time.sleep(4.3)
                assert json.loads(send("STATUS " + normal_id))["tile_complete"] < 64
                high_id = send("ENQUEUE INVERT HIGH", high).decode()
                ids.append(high_id)
                accepted_ms = time.time() * 1000
                first = until(lambda: json.loads(send("STATUS " + high_id)),
                              lambda status: bool(status["events"]), timeout=3)
                high_dispatch = next(event for event in first["events"]
                                     if event["event"] == "tile_dispatched")
                normal_status = json.loads(send("STATUS " + normal_id))
                overtakes = [event for event in normal_status["events"]
                             if event["event"] == "tile_dispatched"
                             and accepted_ms < event["timestamp_ms"] < high_dispatch["timestamp_ms"]]
                assert not overtakes, f"normal tiles overtook queued high-priority work: {overtakes}"
                final = until(lambda: json.loads(send("STATUS " + high_id)),
                              lambda status: status["state"] in ("complete", "failed"), timeout=5)
                assert final["state"] == "complete", final
                assert send("GET " + high_id) == b"P6\n1 1\n255\n" + bytes((245, 225, 175))
                assert json.loads(send("STATUS " + normal_id))["tile_complete"] < 64
            finally:
                for job_id in ids:
                    try:
                        send("CANCEL " + job_id)
                    except ValueError:
                        pass  # A completed job is deliberately not cancellable.
    print("PASS: four workers serve a late high-priority tile before aged normal work, exact pixels")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
