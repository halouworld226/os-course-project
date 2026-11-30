"""A valid delayed image must not be killed by the client's old 15s limit."""

import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import local_request


def main(executable):
    previous = os.environ.get("OS_DEMO_DELAY_MS")
    os.environ["OS_DEMO_DELAY_MS"] = "1000"
    try:
        with tempfile.TemporaryDirectory(prefix="os-client-wait-") as directory:
            source = b"P6\n512 512\n255\n" + bytes((1, 2, 3)) * (512 * 512)
            job_id = local_request(executable, directory, "AUTH alice demo123\nSUBMIT INVERT", source).decode()
            result = local_request(executable, directory, "AUTH alice demo123\nGET " + job_id)
            assert result == b"P6\n512 512\n255\n" + bytes((254, 253, 252)) * (512 * 512)
    finally:
        if previous is None:
            os.environ.pop("OS_DEMO_DELAY_MS", None)
        else:
            os.environ["OS_DEMO_DELAY_MS"] = previous
    print("PASS: legal synchronous job longer than 15 seconds completes and exports exact pixels")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
