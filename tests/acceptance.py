"""Reproducible real-backend acceptance, optionally over actual loopback TCP.

Writes machine-readable evidence only after checking independent serial pixels.
No network fallback: --tcp fails if TCP is unavailable.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession, request
from smoke import serial_reference


def until(function, predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = function()
        if predicate(value):
            return value
        time.sleep(.02)
    raise AssertionError(f"Timed out waiting for acceptance condition: {value}")


@contextmanager
def backend(executable, directory, tcp):
    if not tcp:
        with LocalSession(executable, directory) as session:
            yield session.request
        return
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen([executable, "0", str(directory)], stdout=subprocess.PIPE, stderr=log)
        try:
            line = process.stdout.readline()
            assert line.startswith(b"PORT "), "C++ TCP listener failed to start"
            port = int(line.split()[1])
            yield lambda command, payload=None: request(port, command, payload)
        finally:
            process.terminate()
            process.wait(timeout=10)
            process.stdout.close()
            log.seek(0)
            if process.returncode not in (0, 1, -signal.SIGTERM):
                print(log.read().decode(errors="replace")[-2000:], file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("--tcp", action="store_true")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    executable = str(args.server.resolve())
    previous = os.environ.get("OS_DEMO_DELAY_MS")
    os.environ["OS_DEMO_DELAY_MS"] = "180"
    evidence = {"transport": "tcp" if args.tcp else "session", "platform": sys.platform, "jobs": []}
    try:
        with tempfile.TemporaryDirectory(prefix="os-acceptance-") as directory:
            normal = b"P6\n512 256\n255\n" + bytes((10, 80, 200)) * (512 * 256)
            high = b"P6\n65 65\n255\n" + bytes((3, 70, 250)) * (65 * 65)
            with backend(executable, directory, args.tcp) as send:
                barrier = threading.Barrier(2)

                def submit(user):
                    barrier.wait(timeout=5)
                    return send(f"AUTH {user} demo123\nENQUEUE GRAYSCALE", normal).decode()

                with ThreadPoolExecutor(max_workers=2) as clients:
                    futures = [clients.submit(submit, user) for user in ("alice", "bob")]
                    normal_ids = [future.result(timeout=15) for future in futures]
                assert len(set(normal_ids)) == 2
                admin = lambda command: send("AUTH admin demo123\n" + command)
                queues = until(lambda: json.loads(admin("QUEUES")), lambda q: len(q["workers"]) == 4)
                pids = {worker["pid"] for worker in queues["workers"]}
                assert len(pids) == 4
                first_pid = queues["workers"][0]["pid"]
                assert json.loads(admin(f"KILL {first_pid}"))["terminated"]
                until(lambda: json.loads(admin("QUEUES")),
                      lambda q: all(worker["pid"] != first_pid for worker in q["workers"]))
                queues = until(lambda: json.loads(admin("QUEUES")), lambda q: len(q["workers"]) == 4)
                external_pid = queues["workers"][0]["pid"]
                # Only a busy PID reported by this test's freshly spawned server.
                os.kill(external_pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
                high_id = send("AUTH bob demo123\nENQUEUE INVERT HIGH", high).decode()
                high_status = until(lambda: json.loads(admin(f"STATUS {high_id}")), lambda s: s["state"] in ("complete", "failed"))
                assert high_status["state"] == "complete", high_status
                normal_states = [json.loads(admin(f"STATUS {job_id}")) for job_id in normal_ids]
                assert any(s["tile_complete"] < s["tile_total"] for s in normal_states), "high-priority job waited behind all normal work"
                statuses = []
                for job_id in normal_ids:
                    status = until(lambda: json.loads(admin(f"STATUS {job_id}")), lambda s: s["state"] in ("complete", "failed"))
                    assert status["state"] == "complete", status
                    statuses.append(status)
                events = [event for status in statuses for event in status["events"]]
                for pid in (first_pid, external_pid):
                    exits = [e for e in events if e["event"] == "worker_exit" and e["worker_pid"] == pid]
                    assert exits, f"missing exit event for terminated PID {pid}"
                    for event in exits:
                        history = [e for e in events if e["job_id"] == event["job_id"] and e["tile_id"] == event["tile_id"]]
                        names = [e["event"] for e in history]
                        assert names.index("worker_exit") < names.index("tile_requeued")
                        assert any(e["event"] == "tile_dispatched" and e["attempt_id"] > event["attempt_id"] for e in history)
                for status in [*statuses, high_status]:
                    commits = [e["tile_id"] for e in status["events"] if e["event"] == "tile_committed"]
                    assert len(commits) == len(set(commits)) == status["tile_total"] == status["tile_complete"]
                    source = high if status["job_id"] == high_id else normal
                    assert admin(f"GET {status['job_id']}") == serial_reference(source, status["operation"])
                    evidence["jobs"].append(status)
                try:
                    send(f"AUTH alice demo123\nGET {high_id}")
                except ValueError:
                    pass
                else:
                    raise AssertionError("cross-user download accepted")
            with backend(executable, directory, args.tcp) as send:
                assert len(json.loads(send("AUTH admin demo123\nLIST"))["jobs"]) == 3
                assert send(f"AUTH bob demo123\nGET {high_id}") == serial_reference(high, "invert")
            evidence.update(result="passed", checks=["two simultaneous clients", "four real workers", "priority",
                            "administrator kill", "external OS kill", "unique commits", "serial pixels", "ownership", "restart"])
            if args.evidence:
                args.evidence.parent.mkdir(parents=True, exist_ok=True)
                args.evidence.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print("PASS:", ", ".join(evidence["checks"]), "via", evidence["transport"])
    finally:
        if previous is None:
            os.environ.pop("OS_DEMO_DELAY_MS", None)
        else:
            os.environ["OS_DEMO_DELAY_MS"] = previous


if __name__ == "__main__":
    main()
