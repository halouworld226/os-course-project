"""Fill the real fixed-capacity image and verify rollback and continued service."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession


def main(executable):
    previous = os.environ.get("OS_DEMO_DELAY_MS")
    os.environ["OS_DEMO_DELAY_MS"] = "0"
    source = b"P6\n2048 2048\n255\n" + bytes((9, 99, 199)) * (2048 * 2048)
    reference = b"P6\n2048 2048\n255\n" + bytes((246, 156, 56)) * (2048 * 2048)
    try:
        with tempfile.TemporaryDirectory(prefix="os-disk-full-") as directory:
            with LocalSession(executable, directory) as session:
                completed = []
                failed = False
                terminal_failure = False
                for index in range(4):
                    # Three maximum jobs fill most of the disk. A smaller
                    # fourth source fits, but its tiles/result cannot all fit,
                    # exercising asynchronous cleanup rather than create-only
                    # rejection. Per-tile block rounding is part of capacity.
                    submission = source if index < 3 else b"P6\n2048 512\n255\n" + bytes((9, 99, 199)) * (2048 * 512)
                    try:
                        job_id = session.request("ENQUEUE INVERT", submission).decode()
                    except ValueError:
                        failed = True
                        break
                    deadline = time.monotonic() + 90
                    while True:
                        status = json.loads(session.request(f"STATUS {job_id}"))
                        if status["state"] in ("complete", "failed"):
                            break
                        assert time.monotonic() < deadline, status["tile_complete"]
                        time.sleep(.05)
                    if status["state"] == "failed":
                        failed = True
                        terminal_failure = True
                        assert json.loads(session.request("ACTIVE"))["jobs"] == [], "failed jobs must not remain active"
                        assert len(status["events"]) <= 64, "terminal failure history must be bounded"
                        break
                    assert session.request(f"GET {job_id}") == reference
                    completed.append(job_id)
                assert failed and completed and terminal_failure, "test must reach admitted-job storage failure"
                small = session.request("SUBMIT INVERT", b"P6\n1 1\n255\n\x01\x02\x03").decode()
                assert session.request(f"GET {small}") == b"P6\n1 1\n255\n\xfe\xfd\xfc"
                assert session.request(f"GET {completed[0]}") == reference
            with LocalSession(executable, directory) as session:
                assert session.request(f"GET {completed[0]}") == reference
                assert len(json.loads(session.request("LIST"))["jobs"]) == len(completed) + 1
            print(f"PASS: {len(completed)} maximum images, real disk full, bounded failure history, rollback, subsequent job and reopen")
    finally:
        if previous is None:
            os.environ.pop("OS_DEMO_DELAY_MS", None)
        else:
            os.environ["OS_DEMO_DELAY_MS"] = previous


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
