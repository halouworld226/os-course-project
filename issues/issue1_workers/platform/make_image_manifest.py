"""Regenerate the 80 P6 PPM image metadata from the benchmark generator."""

import csv
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))

from worker_benchmark import images  # noqa: E402
from ecs_model import priority_for  # noqa: E402


def main():
    destination = HERE.parent / "data" / "images.csv"
    with destination.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=(
            "image", "priority", "width", "height", "pixel_bytes",
            "ppm_bytes", "tiles", "sha256"))
        writer.writeheader()
        for index, (source, _, tiles) in enumerate(images()):
            header = source.split(b"\n", 3)
            width, height = map(int, header[1].split())
            writer.writerow(dict(image=index + 1, priority=priority_for(index),
                                 width=width, height=height, pixel_bytes=width * height * 3,
                                 ppm_bytes=len(source), tiles=tiles,
                                 sha256=hashlib.sha256(source).hexdigest()))
    print(destination)


if __name__ == "__main__":
    main()
