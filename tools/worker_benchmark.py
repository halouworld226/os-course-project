"""Independent peak-load benchmark for the real C++ TCP service."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import math
import os
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from client import request  # noqa: E402


def percentile(values, fraction):
    values = sorted(values)
    at = (len(values) - 1) * fraction
    low = math.floor(at)
    return values[low] + (values[math.ceil(at)] - values[low]) * (at - low)


def convergence(rows):
    for index in range(2, len(rows)):
        previous, current = rows[index - 1], rows[index]
        before = rows[index - 2]
        gain1 = previous["images_per_s"] / before["images_per_s"] - 1
        gain2 = current["images_per_s"] / previous["images_per_s"] - 1
        if gain1 < .05 and gain2 < .05 and current["latency_p95_s"] <= before["latency_p95_s"] * 1.10:
            return before["workers"]
    return None


def images(count=80):
    """Unique P6 images, logarithmically distributed from about 10 KiB to 2 MiB."""
    result = []
    for index in range(count):
        target = round(10 * 1024 * (200 ** (index / max(1, count - 1))))
        width = max(8, round(math.sqrt(target / 3) * (1 + (index % 7) * .025)))
        height = max(8, round(target / (3 * width)))
        if width > 2048 or height > 2048:
            raise ValueError("generated image exceeds server limit")
        length = width * height * 3
        pattern = bytes((position * 17 + index * 29) % 256 for position in range(768))
        pixels = (pattern * (length // len(pattern) + 1))[:length]
        header = f"P6\n{width} {height}\n255\n".encode()
        source = header + pixels
        expected = header + pixels.translate(bytes.maketrans(bytes(range(256)), bytes(255 - x for x in range(256))))
        result.append((source, expected, math.ceil(width / 64) * math.ceil(height / 64)))
    return result


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def call(port, command, payload=None):
    return request(port, "AUTH alice demo123\n" + command, payload)


def run_one(executable, dataset, count, output, progress):
    with tempfile.TemporaryDirectory(prefix=f"workers-{count}-", dir=output) as data:
        port = free_port()
        env = os.environ.copy()
        env.update(OS_WORKERS=str(count), OS_MAX_JOBS="80", OS_DISK_MIB="512", OS_DEMO_DELAY_MS="0")
        toolchain = ROOT / ".local-deployment" / "llvm-mingw-20241217-ucrt-x86_64" / "bin"
        if toolchain.is_dir():
            env["PATH"] = str(toolchain) + os.pathsep + env.get("PATH", "")
        log_path = output / f"workers-{count}-{time.time_ns()}.log"
        with log_path.open("wb") as log:
            server = subprocess.Popen([str(executable), str(port), data], cwd=ROOT,
                                      env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError(f"server exited: {log_path}")
                    try:
                        call(port, "LIST")
                        break
                    except (OSError, ValueError):
                        time.sleep(.05)
                else:
                    raise TimeoutError("server did not start")

                submitted = {}
                started = time.perf_counter()
                occupancy = []
                monitor_stop = threading.Event()

                def monitor():
                    while not monitor_stop.is_set():
                        try:
                            snapshot = json.loads(request(port, "AUTH admin demo123\nQUEUES"))
                            occupancy.append((len(snapshot["workers"]),
                                              len(snapshot["high_queue"]) + len(snapshot["normal_queue"])))
                        except (OSError, ValueError, KeyError):
                            pass
                        monitor_stop.wait(.1)

                monitor_thread = threading.Thread(target=monitor, daemon=True)
                monitor_thread.start()

                def submit(item):
                    index, (source, _, _) = item
                    request_start = time.perf_counter()
                    job_id = call(port, "ENQUEUE INVERT", source).decode().strip()
                    return index, job_id, request_start, time.perf_counter()

                # Four short-lived TCP senders stay below the server's eight-connection limit.
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for future in as_completed([pool.submit(submit, item) for item in enumerate(dataset)]):
                        index, job_id, request_start, accepted = future.result()
                        submitted[index] = (job_id, request_start, accepted)

                def finish(item):
                    index, (job_id, request_start, accepted) = item
                    while True:
                        state = json.loads(call(port, "STATUS " + job_id))
                        if state["state"] == "complete":
                            return index, request_start, accepted, time.perf_counter(), state
                        if state["state"] in {"failed", "cancelled"}:
                            raise RuntimeError(f"job {index}: {state['state']}")
                        time.sleep(.05)

                completed = []
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for future in as_completed([pool.submit(finish, item) for item in submitted.items()]):
                        completed.append(future.result())
                elapsed = time.perf_counter() - started
                monitor_stop.set()
                monitor_thread.join(timeout=2)
                # Validate after timing so downloads and Python comparison do not affect throughput.
                for index, _, _, _, state in completed:
                    expected = dataset[index][1]
                    if call(port, "GET " + submitted[index][0]) != expected:
                        raise RuntimeError(f"image {index} differs from reference")
                    if state["tile_complete"] != dataset[index][2]:
                        raise RuntimeError(f"image {index} has incomplete tile count")
                latencies = [end - begin for _, begin, _, end, _ in completed]
                accept = [accepted - begin for _, begin, accepted, _, _ in completed]
                payload_mib = sum(len(item[0]) for item in dataset) / 1048576
                result = dict(workers=count, images=len(dataset), elapsed_s=elapsed,
                              images_per_s=len(dataset) / elapsed, input_mib_per_s=payload_mib / elapsed,
                              latency_p50_s=percentile(latencies, .5),
                              latency_p95_s=percentile(latencies, .95),
                              latency_p99_s=percentile(latencies, .99),
                              enqueue_p95_s=percentile(accept, .95),
                              busy_workers_mean=statistics.mean(item[0] for item in occupancy) if occupancy else 0,
                              worker_occupancy=(statistics.mean(item[0] for item in occupancy) / count) if occupancy else 0,
                              queue_depth_peak=max((item[1] for item in occupancy), default=0),
                              verified=len(completed), total_tiles=sum(item[2] for item in dataset))
                progress(f"{count} worker：{elapsed:.2f} 秒，{result['images_per_s']:.2f} 张/秒，{len(dataset)}/{len(dataset)} 图像校验通过")
                return result
            finally:
                if "monitor_stop" in locals():
                    monitor_stop.set()
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


def experiment(max_workers, executable, progress, sample_count=80, repeats=3, on_row=None):
    if not 4 <= max_workers <= 50:
        raise ValueError("worker 上限须在 4～50 之间")
    if not executable.is_file():
        raise FileNotFoundError(f"请先编译服务端：{executable}")
    output = ROOT / "build" / "worker-benchmarks" / time.strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True, exist_ok=True)
    dataset = images(sample_count)
    sample_dir = output / "dataset"
    sample_dir.mkdir()
    for index, (source, _, _) in enumerate(dataset):
        (sample_dir / f"image-{index + 1:02d}.ppm").write_bytes(source)
    (output / "dataset.json").write_text(json.dumps([
        dict(index=i, bytes=len(source), tiles=tiles) for i, (source, _, tiles) in enumerate(dataset)], indent=2), encoding="utf-8")
    rows = []
    raw = []
    for count in range(4, max_workers + 1):
        trials = []
        for trial in range(repeats):
            progress(f"正在测试 {count} worker，第 {trial + 1}/{repeats} 次 ...")
            measurement = run_one(executable, dataset, count, output, progress)
            raw.append(dict(measurement, trial=trial + 1))
            trials.append(measurement)
            with (output / "runs.csv").open("w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, raw[0].keys())
                writer.writeheader()
                writer.writerows(raw)
        row = {key: (statistics.median(item[key] for item in trials) if isinstance(trials[0][key], float)
                     else trials[0][key]) for key in trials[0]}
        row["relative_speedup"] = rows[0]["elapsed_s"] / row["elapsed_s"] if rows else 1.0
        row["relative_efficiency"] = row["relative_speedup"] * 4 / count
        rows.append(row)
        with (output / "results.csv").open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        if on_row:
            on_row(row)
    return output, rows


def interface(executable):
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.title("工作进程数量实验")
    root.geometry("1050x740")
    top = tk.Frame(root, padx=16, pady=12)
    top.pack(fill="x")
    tk.Label(top, text="80 张不同 PPM 图像 · 10 KiB～2 MiB · 真实 C++ 服务", font=("Microsoft YaHei", 13, "bold")).pack(anchor="w")
    controls = tk.Frame(top, pady=8)
    controls.pack(anchor="w")
    tk.Label(controls, text="最大 worker 数（4～50）：").pack(side="left")
    maximum = tk.StringVar(value="16")
    tk.Entry(controls, textvariable=maximum, width=6).pack(side="left")
    status = tk.StringVar(value="点击开始。每个进程数使用独立磁盘镜像，结果实时保存为 CSV。")
    tk.Label(top, textvariable=status, anchor="w").pack(fill="x")
    canvas = tk.Canvas(root, background="#f7fafb")
    canvas.pack(fill="both", expand=True, padx=16, pady=8)
    data = []

    def draw():
        canvas.delete("all")
        if not data:
            return
        w = max(800, canvas.winfo_width())
        h = max(560, canvas.winfo_height())
        panels = [("80 张完成总时间（秒，低更好）", "elapsed_s", "#bd6b16"),
                  ("吞吐量（张/秒，高更好）", "images_per_s", "#008577"),
                  ("P95 完成时间（秒，低更好）", "latency_p95_s", "#23547c"),
                  ("相对并行效率（4 worker 为基线）", "relative_efficiency", "#79539d")]
        for panel, (title, key, color) in enumerate(panels):
            x0 = 60 + panel % 2 * (w / 2)
            y0 = 35 + panel // 2 * (h / 2)
            pw, ph = w / 2 - 105, h / 2 - 90
            values = [row[key] for row in data]
            maximum_value = max(values) * 1.12 or 1
            canvas.create_text(x0, y0 - 15, text=title, anchor="w", font=("Microsoft YaHei", 10, "bold"))
            canvas.create_line(x0, y0 + ph, x0 + pw, y0 + ph, fill="#9bb2bc")
            canvas.create_line(x0, y0, x0, y0 + ph, fill="#9bb2bc")
            points = []
            for index, row in enumerate(data):
                x = x0 + index * pw / max(1, len(data) - 1)
                y = y0 + ph - row[key] / maximum_value * ph
                points += [x, y]
                canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=color, outline=color)
                if index % max(1, len(data) // 8) == 0:
                    canvas.create_text(x, y0 + ph + 12, text=str(row["workers"]), font=("Arial", 8))
            if len(points) > 2:
                canvas.create_line(*points, fill=color, width=2)
            canvas.create_text(x0, y0 + ph + 30, text="worker 数", anchor="w")
            canvas.create_text(x0 + pw, y0 - 12, text=f"峰值 {max(values):.2f}", anchor="e")

    canvas.bind("<Configure>", lambda _: draw())

    def start():
        try:
            limit = int(maximum.get())
            if not 4 <= limit <= 50:
                raise ValueError()
        except ValueError:
            messagebox.showerror("输入错误", "请输入 4～50 的整数")
            return
        button.config(state="disabled")
        data.clear()
        draw()

        def progress(message):
            root.after(0, status.set, message)

        def work():
            try:
                output, rows = experiment(limit, executable, progress,
                                       on_row=lambda row: root.after(0, lambda r=row: (data.append(r), draw())))
                knee = convergence(rows)
                progress(f"完成。{'初步收敛点：' + str(knee) + ' worker。' if knee else '测量范围内未出现连续两档小于 5% 的增益。'} 数据：{output / 'results.csv'}")
            except Exception as error:
                root.after(0, messagebox.showerror, "实验中断", str(error))
                progress(f"实验中断：{error}")
            finally:
                root.after(0, button.config, {"state": "normal"})

        threading.Thread(target=work, daemon=True).start()

    button = tk.Button(controls, text="开始实验", command=start, background="#008577", foreground="white")
    button.pack(side="left", padx=15)
    root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-workers", type=int, help="run without the GUI")
    parser.add_argument("--sample-count", type=int, default=80, help=argparse.SUPPRESS)
    parser.add_argument("--repeats", type=int, default=3, help="repetitions per worker count (default: 3)")
    parser.add_argument("--server", type=Path, default=ROOT / "build" / "benchmark" / ("os_server.exe" if os.name == "nt" else "os_server"))
    args = parser.parse_args()
    if args.max_workers is None:
        interface(args.server)
    else:
        location, results = experiment(args.max_workers, args.server, print, args.sample_count, args.repeats)
        print(f"CSV: {location / 'results.csv'}")
        print(f"初步收敛点: {convergence(results) or '未观察到'}")
