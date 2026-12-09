"""Run sequential, order-balanced real InodeFs measurements in fresh processes.

Compile cache_workload.cpp with src/inode_fs.cpp, -O2 -std=c++17 -DOS_EXTENSIONS
and -Isrc. Timing excludes provisioning, verification and hashing. OS caches
remain enabled. disk_reads means application data-region read calls, NOT device IO.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import time


SCENARIOS = ("whole65", "whole512", "whole2048", "hotspot64", "fullscan2048")
CAPACITIES = (0, 256, 4096)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New output directory; existing paths refused")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--compiler-bin", type=Path, default=Path("D:/Dev/Dev-Cpp/TDM-GCC-64/bin"))
    parser.add_argument("--smoke", action="store_true", help="One read per phase; correctness only, not final evidence")
    parser.add_argument("--keep-images", action="store_true")
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    args = parser.parse_args()
    if args.repeats < 1 or (not args.smoke and args.repeats < 3):
        parser.error("Final measurements require at least 3 repetitions")
    executable = args.exe.resolve(strict=True)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    work = output / "images"
    work.mkdir()
    env = dict(os.environ)
    env["PATH"] = str(args.compiler_bin.resolve()) + os.pathsep + env.get("PATH", "")
    git = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    meta = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "source_head": git.stdout.strip(), "executable": str(executable),
        "executable_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
        "python": sys.version, "platform": platform.platform(), "repeats": args.repeats,
        "smoke_only": args.smoke, "capacities": CAPACITIES, "scenarios": args.scenarios,
        "order": "Capacity rotation per repetition; scenarios also rotate per repetition",
        "cold_definition": "First application read after reopen; OS caches are NOT flushed",
        "disk_reads_definition": "Application data-region read calls, not physical device IO",
        "memory_definition": "4096 * capacity is payload limit; list/hash/container overhead is additional",
        "timing_definition": "fs.read plus output retention/allocation; excludes setup, equality checks, hashes and output destruction",
        "timer": "Windows QueryPerformanceCounter; std::chrono::steady_clock on other platforms",
        "hotspot_definition": "16 stored 64x64 PPM crops from 2048 source; assumes separate preview files exist",
        "source_sha256": {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [Path(__file__).resolve(), Path(__file__).with_name("cache_workload.cpp").resolve(),
                         Path("src/inode_fs.cpp").resolve(), Path("extensions/cache/block_cache.hpp").resolve()]
        },
    }
    (output / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    rows = []
    file_signatures = {}
    started = time.monotonic()
    with (output / "raw.jsonl").open("x", encoding="utf-8") as raw:
        for repeat in range(args.repeats):
            scenarios = args.scenarios[repeat % len(args.scenarios):] + args.scenarios[:repeat % len(args.scenarios)]
            for scenario in scenarios:
                capacities = CAPACITIES[repeat % 3:] + CAPACITIES[:repeat % 3]
                for order, capacity in enumerate(capacities):
                    run_directory = work / f"r{repeat + 1}-{scenario}-c{capacity}"
                    command = [str(executable), str(run_directory), str(capacity), scenario]
                    if args.smoke:
                        command.append("--smoke")
                    completed = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180)
                    (output / f"r{repeat + 1}-{scenario}-c{capacity}.stderr.txt").write_text(completed.stderr, encoding="utf-8")
                    if completed.returncode:
                        raise RuntimeError(f"Workload failed ({completed.returncode}): {command}\n{completed.stderr}")
                    records = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
                    assert len(records) == 2 and {r["phase"] for r in records} == {"first_read", "repeated_read"}
                    for record in records:
                        assert record["scenario"] == scenario and record["capacity_blocks"] == capacity
                        assert record["byte_equality_verified"] and record["entries_after"] <= capacity
                        signature = record["files"]
                        assert signature == file_signatures.setdefault(scenario, signature), "Inputs/outputs differ across cache capacities"
                        working_blocks = sum(file["data_blocks"] for file in signature)
                        rounds = record["read_operations"] // len(signature)
                        if capacity == 0:
                            assert record["disk_reads"] == 2 * working_blocks * rounds and record["hits"] == 0
                        if capacity >= working_blocks and record["phase"] == "repeated_read":
                            assert record["disk_reads"] == 0 and record["misses"] == 0, "Fitting warm working set must stay resident"
                        if capacity and all(file["data_blocks"] > capacity for file in signature):
                            assert record["disk_reads"] == 2 * working_blocks * rounds, "Oversized two-pass scan must expose thrashing"
                        record.update(repetition=repeat + 1, capacity_order=order + 1)
                        raw.write(json.dumps(record) + "\n")
                        raw.flush()
                        rows.append(record)
                    if not args.keep_images:
                        # Only remove this exact child created by the current invocation.
                        assert run_directory.resolve().parent == work.resolve()
                        shutil.rmtree(run_directory)
                    print(f"PASS r{repeat + 1} {scenario} capacity={capacity}", flush=True)
    fields = [key for key in rows[0] if key != "files"]
    with (output / "raw.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    summary = []
    for scenario in args.scenarios:
        for phase in ("first_read", "repeated_read"):
            base = [r for r in rows if r["scenario"] == scenario and r["phase"] == phase and r["capacity_blocks"] == 0]
            for capacity in CAPACITIES:
                group = [r for r in rows if r["scenario"] == scenario and r["phase"] == phase and r["capacity_blocks"] == capacity]
                median = statistics.median(r["elapsed_ms"] for r in group)
                summary.append({
                    "scenario": scenario, "phase": phase, "capacity_blocks": capacity,
                    "repetitions": len(group), "median_ms": median,
                    "min_ms": min(r["elapsed_ms"] for r in group), "max_ms": max(r["elapsed_ms"] for r in group),
                    "uncached_median_divided_by_median": statistics.median(r["elapsed_ms"] for r in base) / median if median > 0 else None,
                    **{f"median_{key}": statistics.median(r[key] for r in group)
                       for key in ("hits", "misses", "disk_reads", "evictions", "entries_after", "bytes_read", "read_operations")},
                    "payload_budget_bytes": capacity * 4096,
                })
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    with (output / "summary.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    meta.update(completed_utc=datetime.now(timezone.utc).isoformat(), total_seconds=time.monotonic() - started,
                successful_processes=len(rows) // 2, all_bytes_verified=True)
    (output / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Complete: {len(rows) // 2} fresh processes; results at {output}", flush=True)


if __name__ == "__main__":
    main()
