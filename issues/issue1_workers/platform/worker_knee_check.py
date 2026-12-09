"""Random-order replication around the worker-count knee."""
import argparse
import csv
import json
import random
import statistics
import time
from pathlib import Path

from worker_benchmark import ROOT, images, run_one
from ecs_model import PROFILES

DEFAULT_COUNTS = (4, 16, 24, 32, 34, 35, 36, 37, 40, 44, 50)


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="e_2c4g")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--workers", type=int, nargs="+", default=DEFAULT_COUNTS)
    parser.add_argument("--seed", type=int, default=20261207)
    parser.add_argument("--server", type=Path, default=ROOT / "build" / "benchmark" / "os_server")
    parser.add_argument("--export-dir", type=Path)
    args = parser.parse_args()
    output = ROOT / "build" / "worker-knee" / time.strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True)
    dataset = images()
    rng = random.Random(args.seed)
    raw = []
    for trial in range(1, args.repeats + 1):
        order = list(args.workers)
        rng.shuffle(order)
        print(f"round {trial}: {order}", flush=True)
        for count in order:
            measurement = run_one(args.server, dataset, count, output, print, PROFILES[args.profile])
            raw.append(dict(trial=trial, **measurement))
            write_csv(output / "runs.csv", raw)
    summary = []
    for count in sorted(set(args.workers)):
        trials = [r for r in raw if r["workers"] == count]
        mean_times = [r["completion_mean_s"] for r in trials]
        summary.append(dict(workers=count, repeats=len(trials),
                            completion_median_s=statistics.median(mean_times),
                            completion_mean_s=statistics.mean(mean_times),
                            completion_min_s=min(mean_times),
                            completion_max_s=max(mean_times),
                            completion_sd_s=statistics.stdev(mean_times),
                            p95_median_s=statistics.median(r["completion_p95_s"] for r in trials),
                            throughput_median=statistics.median(r["images_per_s"] for r in trials),
                            high_median_s=statistics.median(r["high_completion_mean_s"] for r in trials),
                            normal_median_s=statistics.median(r["normal_completion_mean_s"] for r in trials)))
    write_csv(output / "summary.csv", summary)
    (output / "experiment.json").write_text(json.dumps(vars(args), default=str, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.export_dir:
        destination = args.export_dir / output.name
        destination.mkdir(parents=True, exist_ok=True)
        for name in ("runs.csv", "summary.csv", "experiment.json"):
            (destination / name).write_bytes((output / name).read_bytes())
        print(f"EXPORTED={destination}", flush=True)
    else:
        print(f"OUTPUT={output}", flush=True)


if __name__ == "__main__":
    main()