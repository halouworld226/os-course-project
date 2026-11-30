"""Create reproducible P6 demo images without third-party packages."""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "samples")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, width, height in (("normal", 512, 512), ("high", 130, 67), ("edge", 65, 65)):
        pixels = bytes(value for y in range(height) for x in range(width)
                       for value in ((17 * x + 3 * y) % 256, (7 * x + 19 * y) % 256, (10 + x + 11 * y) % 256))
        image = f"P6\n{width} {height}\n255\n".encode("ascii") + pixels
        path = args.output / (name + ".ppm")
        path.write_bytes(image)
        print(path, f"{width}x{height}", f"{len(image)} bytes")


if __name__ == "__main__":
    main()
