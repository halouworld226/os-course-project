"""Independent peak-load benchmark for the real C++ TCP service."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import math
import os
import shutil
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
from ecs_model import PROFILES, ResourceGroup, DEFAULT_MODEL, predict, priority_for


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
        if gain1 < .05 and gain2 < .05 and current["completion_p95_s"] <= before["completion_p95_s"] * 1.10:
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


def run_one(executable, dataset, count, output, progress, profile=None):
    with tempfile.TemporaryDirectory(prefix=f"workers-{count}-", dir=output) as data:
        port = free_port()
        env = os.environ.copy()
        env.update(OS_WORKERS=str(count), OS_MAX_JOBS="80", OS_DISK_MIB="512", OS_DEMO_DELAY_MS="0")
        toolchain = ROOT / ".local-deployment" / "llvm-mingw-20241217-ucrt-x86_64" / "bin"
        if toolchain.is_dir():
            env["PATH"] = str(toolchain) + os.pathsep + env.get("PATH", "")
        log_path = output / f"workers-{count}-{time.time_ns()}.log"
        with log_path.open("wb") as log:
            limits = ResourceGroup(profile, data).__enter__() if profile else None
            command = limits.command(executable, port, data) if limits else [str(executable), str(port), data]
            server = subprocess.Popen(command, cwd=ROOT,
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
                    command = "ENQUEUE INVERT" + (" HIGH" if priority_for(index) == "high" else "")
                    job_id = call(port, command, source).decode().strip()
                    return index, job_id, request_start, time.perf_counter()

                def finish(index, job_id, request_start, accepted):
                    while True:
                        state = json.loads(call(port, "STATUS " + job_id))
                        if state["state"] == "complete":
                            return index, request_start, accepted, time.perf_counter(), state
                        if state["state"] in {"failed", "cancelled"}:
                            raise RuntimeError(f"job {index}: {state['state']}")
                        time.sleep(.05)

                # Poll admitted jobs while later images are still being submitted.
                # This records early completions instead of assigning them the
                # time at which submission of the entire batch finishes.
                poll_futures = []
                with ThreadPoolExecutor(max_workers=4) as poll_pool:
                    with ThreadPoolExecutor(max_workers=4) as submit_pool:
                        for future in as_completed([submit_pool.submit(submit, item) for item in enumerate(dataset)]):
                            index, job_id, request_start, accepted = future.result()
                            submitted[index] = (job_id, request_start, accepted)
                            poll_futures.append(poll_pool.submit(finish, index, job_id, request_start, accepted))
                    completed = [future.result() for future in as_completed(poll_futures)]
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
                    if state["priority"] != priority_for(index):
                        raise RuntimeError(f"image {index} priority mismatch")
                batch_completion = [end - started for _, _, _, end, _ in completed]
                high_completion = [end - started for index, _, _, end, _ in completed if priority_for(index) == "high"]
                normal_completion = [end - started for index, _, _, end, _ in completed if priority_for(index) == "normal"]
                latencies = [end - begin for _, begin, _, end, _ in completed]
                accept = [accepted - begin for _, begin, accepted, _, _ in completed]
                payload_mib = sum(len(item[0]) for item in dataset) / 1048576
                result = dict(workers=count, images=len(dataset), elapsed_s=elapsed,
                              images_per_s=len(dataset) / elapsed, input_mib_per_s=payload_mib / elapsed,
                              completion_mean_s=statistics.mean(batch_completion),
                              completion_p50_s=percentile(batch_completion, .5),
                              completion_p95_s=percentile(batch_completion, .95),
                              completion_p99_s=percentile(batch_completion, .99),
                              high_completion_mean_s=statistics.mean(high_completion),
                              normal_completion_mean_s=statistics.mean(normal_completion),
                              latency_p50_s=percentile(latencies, .5),
                              latency_p95_s=percentile(latencies, .95),
                              latency_p99_s=percentile(latencies, .99),
                              enqueue_p95_s=percentile(accept, .95),
                              busy_workers_mean=statistics.mean(item[0] for item in occupancy) if occupancy else 0,
                              worker_occupancy=(statistics.mean(item[0] for item in occupancy) / count) if occupancy else 0,
                              queue_depth_peak=max((item[1] for item in occupancy), default=0),
                              verified=len(completed), total_tiles=sum(item[2] for item in dataset))
                if limits:
                    result.update(limits.metrics())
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
                if limits:
                    limits.__exit__(None, None, None)


def write_svg(path, rows, profile_key):
    from html import escape
    panels = [("平均完成时间 / 秒", "completion_mean_s"), ("吞吐量 / 张每秒", "images_per_s"),
              ("P95 完成时间 / 秒", "completion_p95_s"), ("相对并行效率", "relative_efficiency"),
              ("高优先级平均完成 / 秒", "high_completion_mean_s"), ("普通优先级平均完成 / 秒", "normal_completion_mean_s")]
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="1110" viewBox="0 0 1100 1110">',
             '<rect width="1100" height="1110" fill="#f7fafb"/>',
             f'<text x="40" y="30" font-size="18" font-weight="bold">{escape(PROFILES[profile_key]["name"] if profile_key else "本机无限额")}：worker 数量实验</text>',
             '<text x="40" y="52" font-size="12">青绿实线＝真实测量；红色虚线＝按 experiment.json 假设计算的理论模型</text>']
    for panel, (title, key) in enumerate(panels):
        left = 65 + panel % 2 * 550
        top = 105 + panel // 2 * 350
        width, height = 430, 250
        theoretical = [r.get('theory_' + key) for r in rows]
        maximum = max([r[key] for r in rows] + [v for v in theoretical if v is not None]) * 1.1 or 1
        parts += [f'<text x="{left}" y="{top-18}" font-size="14" font-weight="bold">{escape(title)}</text>',
                  f'<path d="M {left} {top} V {top+height} H {left+width}" fill="none" stroke="#9bb2bc"/>']
        def points(values):
            return ' '.join(f'{left+i*width/max(1,len(rows)-1):.1f},{top+height-v/maximum*height:.1f}' for i,v in enumerate(values))
        parts.append(f'<polyline points="{points([r[key] for r in rows])}" fill="none" stroke="#008577" stroke-width="3"/>')
        if all(v is not None for v in theoretical):
            parts.append(f'<polyline points="{points(theoretical)}" fill="none" stroke="#b02432" stroke-width="2" stroke-dasharray="7 5"/>')
        for i, row in enumerate(rows):
            x = left+i*width/max(1,len(rows)-1)
            if i % max(1,len(rows)//8) == 0:
                parts.append(f'<text x="{x:.1f}" y="{top+height+18}" font-size="10" text-anchor="middle">{row["workers"]}</text>')
        parts.append(f'<text x="{left+width}" y="{top-18}" font-size="10" text-anchor="end">最大值 {maximum/1.1:.2f}</text>')
    parts.append('</svg>')
    path.write_text('\n'.join(parts), encoding='utf-8')


def experiment(max_workers, executable, progress, sample_count=80, repeats=3, on_row=None, profile_key=None, model=None):
    if not 4 <= max_workers <= 50:
        raise ValueError("worker 上限须在 4～50 之间")
    if not executable.is_file():
        raise FileNotFoundError(f"请先编译服务端：{executable}")
    profile = PROFILES[profile_key] if profile_key else None
    model = model or DEFAULT_MODEL
    output = ROOT / "build" / "worker-benchmarks" / time.strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True, exist_ok=True)
    dataset = images(sample_count)
    (output / "experiment.json").write_text(json.dumps({"profile": profile_key, "spec": profile, "model": model, "repeats": repeats, "images": sample_count, "priority_rule": "index%4 in (0,3)=high; (1,2)=normal",
                                                    "completion_origin": "batch submission start"}, ensure_ascii=False, indent=2), encoding="utf-8")
    sample_dir = output / "dataset"
    sample_dir.mkdir()
    for index, (source, _, _) in enumerate(dataset):
        (sample_dir / f"image-{index + 1:02d}.ppm").write_bytes(source)
    (output / "dataset.json").write_text(json.dumps([
        dict(index=i, bytes=len(source), tiles=tiles, priority=priority_for(i)) for i, (source, _, tiles) in enumerate(dataset)], indent=2), encoding="utf-8")
    rows = []
    raw = []
    for count in range(4, max_workers + 1):
        trials = []
        for trial in range(repeats):
            progress(f"正在测试 {count} worker，第 {trial + 1}/{repeats} 次 ...")
            measurement = run_one(executable, dataset, count, output, progress, profile)
            raw.append(dict(measurement, trial=trial + 1))
            trials.append(measurement)
            with (output / "runs.csv").open("w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, raw[0].keys())
                writer.writeheader()
                writer.writerows(raw)
        row = {key: (statistics.median(item[key] for item in trials) if isinstance(trials[0][key], float)
                     else trials[0][key]) for key in trials[0]}
        if profile:
            row.update(predict(dataset, count, profile, model))
            row["theory_relative_efficiency"] = (rows[0]["theory_elapsed_s"] / row["theory_elapsed_s"] * 4 / count) if rows else 1.0
        row["relative_speedup"] = rows[0]["elapsed_s"] / row["elapsed_s"] if rows else 1.0
        row["relative_efficiency"] = row["relative_speedup"] * 4 / count
        rows.append(row)
        with (output / "results.csv").open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        if on_row:
            on_row(row)
    write_svg(output / "curves.svg", rows, profile_key)
    return output, rows



def run_in_wsl(max_workers, profile_key, progress, on_row):
    """Windows Tk front end; benchmark and resource limits run in Ubuntu."""
    ubuntu_root = ROOT.parent
    linux_root = "/home/osdev/operating_system_proj"
    wsl = ["wsl", "-d", "Ubuntu-24.04", "-u", "root", "--"]
    source = "/mnt/" + ROOT.drive[0].lower() + ROOT.as_posix()[2:]
    export_base = ubuntu_root / "benchmark-results"
    export_base.mkdir(exist_ok=True)
    export_linux = "/mnt/" + export_base.drive[0].lower() + export_base.as_posix()[2:]
    progress("同步实验脚本到 Ubuntu...")
    for filename in ("worker_benchmark.py", "ecs_model.py", "ecs_profiles.json"):
        subprocess.run(wsl + ["cp", source + "/tools/" + filename, linux_root + "/tools/" + filename], check=True)
    command = wsl + ["python3", linux_root + "/tools/worker_benchmark.py",
                     "--max-workers", str(max_workers), "--server", linux_root + "/build/benchmark/os_server",
                     "--export-dir", export_linux, "--json-progress"]
    if profile_key:
        command += ["--profile", profile_key]
    rows = []
    export_name = None
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace", bufsize=1) as process:
        for line in process.stdout:
            line = line.strip().replace("\x00", "")
            if line.startswith("ROW_JSON="):
                row = json.loads(line[len("ROW_JSON="):])
                rows.append(row)
                on_row(row)
            elif line.startswith("EXPORT_NAME="):
                export_name = line[len("EXPORT_NAME="):]
            elif line and not line.startswith("wsl:") and "\uFFFD" not in line:
                progress(line)
        if process.wait() != 0:
            raise RuntimeError("Ubuntu 实验进程执行失败，请查看窗口中的进度信息")
    if not export_name:
        raise RuntimeError("Ubuntu 未返回实验结果目录")
    return export_base / export_name, rows


def interface(executable):
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.title("工作进程数量实验")
    root.geometry("1050x940")
    top = tk.Frame(root, padx=16, pady=12)
    top.pack(fill="x")
    tk.Label(top, text="80 张不同 PPM 图像 · 高/普通各 40 张 · 10 KiB～2 MiB · 真实 C++ 服务", font=("Microsoft YaHei", 13, "bold")).pack(anchor="w")
    controls = tk.Frame(top, pady=8)
    controls.pack(anchor="w")
    tk.Label(controls, text="最大 worker 数（4～50）：").pack(side="left")
    maximum = tk.StringVar(value="16")
    tk.Entry(controls, textvariable=maximum, width=6).pack(side="left")
    tk.Label(controls, text="  ECS 配置：").pack(side="left")
    profile_choice = tk.StringVar(value="本机无限额")
    choices = {"本机无限额": None, **{value["name"]: key for key, value in PROFILES.items()}}
    tk.OptionMenu(controls, profile_choice, *choices).pack(side="left")
    profile_detail = tk.StringVar()
    def show_profile(*_):
        chosen = choices[profile_choice.get()]
        if chosen is None:
            profile_detail.set("本机无限额：在 Ubuntu 中使用当前机器资源；不绘制 ECS 理论曲线。")
        else:
            spec = PROFILES[chosen]
            profile_detail.set(f"{spec['vcpus']} vCPU · {spec['memory_gib']} GiB 内存 · 磁盘 {spec['iops']:,} IOPS / {spec['disk_gbps']} Gbit/s（实例基准额度）")
    profile_choice.trace_add("write", show_profile)
    show_profile()
    tk.Label(top, textvariable=profile_detail, anchor="w", foreground="#536b78").pack(fill="x")
    status = tk.StringVar(value="点击开始。每个进程数使用独立磁盘镜像，结果实时保存为 CSV。")
    tk.Label(top, textvariable=status, anchor="w").pack(fill="x")
    tk.Label(top, text="理论曲线假设：每像素 CPU 0.02 微秒；每图块 IPC 0.10 毫秒、串行处理 0.30 毫秒、4 次磁盘操作、3 份写入。", anchor="w", foreground="#536b78").pack(fill="x")
    canvas = tk.Canvas(root, background="#f7fafb")
    canvas.pack(fill="both", expand=True, padx=16, pady=8)
    data = []

    def draw():
        canvas.delete("all")
        if not data:
            return
        w = max(800, canvas.winfo_width())
        h = max(780, canvas.winfo_height())
        panels = [("每张平均完成时间（秒，低更好）", "completion_mean_s", "#bd6b16"),
                  ("吞吐量（张/秒，高更好）", "images_per_s", "#008577"),
                  ("P95 完成时间（秒，低更好）", "completion_p95_s", "#23547c"),
                  ("相对并行效率（4 worker 为基线）", "relative_efficiency", "#79539d"),
                  ("高优先级平均完成时间（秒）", "high_completion_mean_s", "#b36a18"),
                  ("普通优先级平均完成时间（秒）", "normal_completion_mean_s", "#28678d")]
        for panel, (title, key, color) in enumerate(panels):
            x0 = 60 + panel % 2 * (w / 2)
            y0 = 35 + panel // 2 * (h / 3)
            pw, ph = w / 2 - 105, h / 3 - 90
            values = [row[key] for row in data]
            theory_key = "theory_" + key
            theoretical = [row.get(theory_key) for row in data]
            maximum_value = max(values + [v for v in theoretical if v is not None]) * 1.12 or 1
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
            if all(v is not None for v in theoretical):
                predicted = []
                for index, value in enumerate(theoretical):
                    predicted += [x0 + index * pw / max(1, len(data) - 1), y0 + ph - value / maximum_value * ph]
                if len(predicted) > 2:
                    canvas.create_line(*predicted, fill="#b02432", width=2, dash=(5, 4))
            canvas.create_text(x0 + pw, y0 + ph + 30, text="实线：实测  ·  红虚线：理论模型", anchor="e", font=("Microsoft YaHei", 8))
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
                chosen = choices[profile_choice.get()]
                add_row = lambda row: root.after(0, lambda r=row: (data.append(r), draw()))
                if os.name == "nt":
                    output, rows = run_in_wsl(limit, chosen, progress, add_row)
                else:
                    output, rows = experiment(limit, executable, progress, profile_key=chosen, on_row=add_row)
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
    parser.add_argument("--export-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--json-progress", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--profile", choices=PROFILES, help="ECS 资源限额配置；须在 Linux 中以 root 运行")
    parser.add_argument("--repeats", type=int, default=3, help="repetitions per worker count (default: 3)")
    parser.add_argument("--server", type=Path, default=ROOT / "build" / "benchmark" / ("os_server.exe" if os.name == "nt" else "os_server"))
    args = parser.parse_args()
    if args.max_workers is None:
        interface(args.server)
    else:
        row_callback = (lambda row: print("ROW_JSON=" + json.dumps(row), flush=True)) if args.json_progress else None
        location, results = experiment(args.max_workers, args.server, print, args.sample_count, args.repeats,
                                       profile_key=args.profile, on_row=row_callback)
        if args.export_dir:
            destination = args.export_dir / location.name
            destination.mkdir(parents=True, exist_ok=True)
            for name in ("experiment.json", "dataset.json", "runs.csv", "results.csv", "curves.svg"):
                shutil.copy2(location / name, destination / name)
            print("EXPORT_NAME=" + location.name, flush=True)
        print(f"CSV: {location / 'results.csv'}")
        print(f"初步收敛点: {convergence(results) or '未观察到'}")
