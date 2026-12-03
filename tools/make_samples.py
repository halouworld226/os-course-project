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
    width = height = 512
    for name in ("normal-2", "normal-3", "normal-4"):
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                if name == "normal-2":
                    sun = (x - 365) ** 2 + (y - 118) ** 2 < 55 ** 2
                    hill = y > 300 + 42 * ((x // 85) % 2) - (x % 85) // 2
                    color = (244, 184, 72) if sun else (36, 105, 88) if hill else (
                        70 + y // 7, 116 + y // 5, 191 - y // 8)
                elif name == "normal-3":
                    building = y > 230 + ((x // 48 * 37) % 170)
                    window = (x % 48) // 10 in (1, 3) and y % 40 < 13
                    color = (255, 220, 105) if building and window else (
                        (33, 48, 78) if building else (109 + y // 15, 169 - y // 9, 211 - y // 12))
                else:
                    distance = int(((x - 256) ** 2 + (y - 256) ** 2) ** .5)
                    band = (distance // 28) % 4
                    color = ((42, 174, 174), (255, 184, 76), (211, 72, 99), (64, 85, 153))[band]
                pixels.extend(color)
        image = f"P6\n{width} {height}\n255\n".encode("ascii") + pixels
        path = args.output / (name + ".ppm")
        path.write_bytes(image)
        print(path, f"{width}x{height}", f"{len(image)} bytes")


if __name__ == "__main__":
    main()
