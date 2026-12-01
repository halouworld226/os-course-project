"""Compare real TCP scheduling runs, validating every output pixel.

Defaults measure without artificial worker delay. --delay-ms is an explicitly
labeled demonstration, never a substitute for the zero-delay measurements.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import queue
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from client import request
from smoke import serial_reference

POLICIES = ("priority", "fifo", "round_robin")
# Same bytes, order, desired send times, operations and priority for every run.
WORKLOAD = (
    ("normal_large", 0, 512, 256, "grayscale", False),
    ("normal_medium", 10, 384, 256, "invert", False),
    ("high_small", 20, 130, 67, "invert", True),
    ("normal_short", 30, 256, 192, "grayscale", False),
    ("high_medium", 40, 193, 129, "grayscale", True),
    ("normal_last", 50, 320, 256, "invert", False),
)


def source_image(width, height):
    data = bytes((i * 17 + i // 97) % 256 for i in range(width * height * 3))
    return f"P6\n{width} {height}\n255\n".encode("ascii") + data


@contextmanager
def server(executable, directory, policy, delay_ms, log_path):
    env = dict(os.environ, OS_SCHED_POLICY=policy, OS_DEMO_DELAY_MS=str(delay_ms),
               OS_CACHE_BLOCKS="0", OS_RECOVERY="1")
    # Explicitly fix cache configuration so each policy has identical IO.
    with log_path.open("wb") as log:
        process = subprocess.Popen([str(executable), "0", str(directory)],
                                   stdout=subprocess.PIPE, stderr=log, env=env)
        startup = queue.Queue()
        threading.Thread(target=lambda: startup.put(process.stdout.readline()), daemon=True).start()
        try:
            try:
                line = startup.get(timeout=30)
            except queue.Empty as error:
                raise RuntimeError("TCP server startup timed out") from error
            if not line.startswith(b"PORT "):
                raise RuntimeError(f"TCP startup failed; inspect {log_path}")
            yield int(line.split()[1]), process.pid
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()


def observe(port, job_id, deadline):
    while time.monotonic() < deadline:
        status = json.loads(request(port, f"AUTH admin demo123\nSTATUS {job_id}"))
        if status["state"] in ("complete", "failed"):
            return status, time.perf_counter()
        time.sleep(.01)
    raise TimeoutError(f"job {job_id} did not complete before deadline")


def submit_and_observe(port, index, source, baseline_mono, timeout):
    _, offset, _, _, operation, high = WORKLOAD[index]
    wait = baseline_mono + offset / 1000 - time.perf_counter()
    if wait > 0:
        time.sleep(wait)
    sent = time.perf_counter()
    sent_wall = time.time_ns() / 1_000_000
    command = f"AUTH alice demo123\nENQUEUE {operation.upper()}" + (" HIGH" if high else "")
    job_id = request(port, command, source).decode("ascii")
    accepted = time.perf_counter()
    status, finished = observe(port, job_id, time.monotonic() + timeout)
    return index, job_id, sent, sent_wall, accepted, status, finished


def run_once(args, policy, repeat, sources, references):
    prefix = f"{repeat:02d}-{policy}"
    with tempfile.TemporaryDirectory(prefix="os-policy-") as directory:
        with server(args.server, directory, policy, args.delay_ms,
                    args.output / f"{prefix}.server.log") as (port, pid):
            capabilities = json.loads(request(port, "AUTH admin demo123\nEXTENSIONS"))
            if capabilities.get("policy") != policy or capabilities.get("recovery") is not True:
                raise AssertionError(f"extension policy/recovery configuration mismatch: {capabilities}")
            if capabilities.get("cache", {}).get("capacity") != 0:
                raise AssertionError(f"cache was not disabled for controlled comparison: {capabilities}")
            baseline_mono = time.perf_counter()
            baseline_wall_ms = time.time_ns() / 1_000_000
            with ThreadPoolExecutor(max_workers=len(WORKLOAD)) as observers:
                # Each arrival has its own client; slow admission of an earlier
                # image must not postpone later requests and bias policy input.
                pending = [observers.submit(submit_and_observe, port, index, source,
                                            baseline_mono, args.timeout)
                           for index, source in enumerate(sources)]
                jobs = []
                for future in pending:
                    index, job_id, sent, sent_wall, accepted, status, finished = future.result(timeout=args.timeout + 5)
                    if status["state"] != "complete":
                        raise AssertionError(f"job failed: {status}")
                    if status.get("events_truncated"):
                        raise AssertionError("cannot benchmark truncated event history")
                    events = status["events"]
                    dispatched = [e for e in events if e["event"] == "tile_dispatched"]
                    committed = [e for e in events if e["event"] == "tile_committed"]
                    if not dispatched or len({e["tile_id"] for e in committed}) != status["tile_total"]:
                        raise AssertionError("missing dispatch/unique tile completion evidence")
                    if len(committed) != status["tile_total"] or any(e["attempt_id"] != 1 for e in dispatched):
                        raise AssertionError("benchmark encountered duplicate commits or retry noise")
                    output = request(port, f"AUTH alice demo123\nGET {job_id}")
                    if output != references[index]:
                        raise AssertionError(f"pixel mismatch for {job_id}")
                    name, offset, width, height, operation, high = WORKLOAD[index]
                    first = min(e["timestamp_ms"] for e in dispatched)
                    last = max(e["timestamp_ms"] for e in committed)
                    jobs.append({
                        "name": name, "job_id": job_id, "priority": "high" if high else "normal",
                        "width": width, "height": height, "operation": operation,
                        "planned_arrival_ms": offset, "actual_arrival_ms": (sent - baseline_mono) * 1000,
                        "arrival_lateness_ms": (sent - baseline_mono) * 1000 - offset,
                        "submission_wall_ms": sent_wall, "acceptance_ms": (accepted - sent) * 1000,
                        "first_dispatch_wall_ms": first,
                        "first_dispatch_wait_ms": max(0, first - sent_wall),
                        "last_commit_wall_ms": last,
                        "completion_observed_ms": (finished - baseline_mono) * 1000,
                        "turnaround_ms": (finished - sent) * 1000,
                        "source_sha256": hashlib.sha256(sources[index]).hexdigest(),
                        "output_sha256": hashlib.sha256(output).hexdigest(),
                        "pixels_verified": True, "status": status,
                    })
            elapsed = max(job["completion_observed_ms"] for job in jobs) / 1000
            waits = [job["first_dispatch_wait_ms"] for job in jobs]
            return {
                "policy": policy, "repeat": repeat, "server_pid": pid,
                "extension_configuration": capabilities,
                "baseline_wall_ms": baseline_wall_ms, "jobs": jobs,
                "wall_seconds": elapsed, "throughput_jobs_per_second": len(jobs) / elapsed,
                "throughput_pixels_per_second": sum(w * h for _, _, w, h, _, _ in WORKLOAD) / elapsed,
                "mean_first_dispatch_wait_ms": statistics.mean(waits),
                "max_first_dispatch_wait_ms": max(waits),
                "mean_turnaround_ms": statistics.mean(job["turnaround_ms"] for job in jobs),
                "max_arrival_lateness_ms": max(job["arrival_lateness_ms"] for job in jobs),
            }


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path, help="extension-enabled executable")
    parser.add_argument("--output", type=Path, default=ROOT / ".local-deployment" / "policy-benchmark")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--delay-ms", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("at least three repeats are required")
    if not 0 <= args.delay_ms <= 1000 or args.timeout <= 0:
        parser.error("delay must be 0..1000 ms and timeout must be positive")
    args.server = args.server.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=True)
    # Avoid overwriting evidence from a previous benchmark or mixing delay modes.
    if any(args.output.iterdir()):
        parser.error("output directory must be empty; use a distinct directory for each benchmark")
    sources = [source_image(w, h) for _, _, w, h, _, _ in WORKLOAD]
    references = [serial_reference(source, spec[4]) for source, spec in zip(sources, WORKLOAD)]
    evidence = {
        "schema": 1, "mode": "measurement" if args.delay_ms == 0 else "artificial-delay demonstration",
        "transport": "tcp", "delay_ms": args.delay_ms, "cache_blocks": 0, "recovery": True,
        "repeats": args.repeats, "workers": 4, "tile_edge": 64,
        "environment": {"platform": platform.platform(), "python": platform.python_version(),
                        "cpu_count": os.cpu_count(), "server": str(args.server),
                        "server_sha256": hashlib.sha256(args.server.read_bytes()).hexdigest()},
        "measurement_notes": [
            "First-dispatch wait starts before TCP ENQUEUE, including request and durable admission work.",
            "Backend event times have 1 ms resolution; sub-ms negative waits are clamped to zero.",
            "Turnaround ends at first observed published complete status; polling interval is 10 ms.",
            "Throughput is six jobs divided by wall time from workload start to last observed completion.",
            "Six independent clients use identical intended send offsets; actual offsets expose OS jitter.",
            "Policy order rotates each repetition; each run uses a fresh image and server.",
            "The authenticated EXTENSIONS endpoint confirms the active policy and enabled recovery.",
        ], "runs": [],
    }
    for repeat in range(args.repeats):
        policies = POLICIES[repeat % 3:] + POLICIES[:repeat % 3]
        for policy in policies:
            run = run_once(args, policy, repeat + 1, sources, references)
            evidence["runs"].append(run)
            (args.output / "raw.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print(f"{repeat + 1}/{args.repeats} {policy}: {run['wall_seconds']:.3f} s, "
                  f"wait mean/max {run['mean_first_dispatch_wait_ms']:.2f}/"
                  f"{run['max_first_dispatch_wait_ms']:.2f} ms, exact pixels", flush=True)
    summaries = []
    for policy in POLICIES:
        runs = [run for run in evidence["runs"] if run["policy"] == policy]
        jobs = [job for run in runs for job in run["jobs"]]
        summaries.append({
            "policy": policy, "repeats": len(runs), "delay_ms": args.delay_ms,
            "mean_wall_seconds": statistics.mean(run["wall_seconds"] for run in runs),
            "stdev_wall_seconds": statistics.stdev(run["wall_seconds"] for run in runs),
            "mean_throughput_jobs_per_second": statistics.mean(run["throughput_jobs_per_second"] for run in runs),
            "mean_first_dispatch_wait_ms": statistics.mean(job["first_dispatch_wait_ms"] for job in jobs),
            "max_first_dispatch_wait_ms": max(job["first_dispatch_wait_ms"] for job in jobs),
            "mean_high_wait_ms": statistics.mean(job["first_dispatch_wait_ms"] for job in jobs if job["priority"] == "high"),
            "mean_normal_wait_ms": statistics.mean(job["first_dispatch_wait_ms"] for job in jobs if job["priority"] == "normal"),
            "mean_turnaround_ms": statistics.mean(job["turnaround_ms"] for job in jobs),
        })
    evidence["summary"] = summaries
    evidence["result"] = "passed"
    (args.output / "raw.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    write_csv(args.output / "summary.csv", summaries)
    write_csv(args.output / "runs.csv", [{k: v for k, v in run.items() if k not in ("jobs", "extension_configuration")}
                                       for run in evidence["runs"]])
    write_csv(args.output / "jobs.csv", [dict(policy=run["policy"], repeat=run["repeat"],
              **{k: v for k, v in job.items() if k != "status"})
              for run in evidence["runs"] for job in run["jobs"]])
    print(f"PASS {len(evidence['runs'])} real TCP runs; evidence: {args.output}")


if __name__ == "__main__":
    main()
