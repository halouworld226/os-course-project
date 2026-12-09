"""Linux resource limits and a transparent deterministic tile-work model."""
import heapq
import json
import math
import os
from pathlib import Path
import sys
import time

PROFILES = json.loads((Path(__file__).with_name('ecs_profiles.json')).read_text(encoding='utf-8'))


class ResourceGroup:
    def __init__(self, profile, data_path):
        self.profile = profile
        self.path = None
        self.data_path = Path(data_path)

    def __enter__(self):
        if sys.platform != 'linux' or os.geteuid() != 0:
            raise RuntimeError('ECS 限额实验须在 Ubuntu 中以 root 运行')
        root = Path('/sys/fs/cgroup')
        control = root / 'cgroup.subtree_control'
        enabled = control.read_text().split()
        missing = [name for name in ('cpu', 'memory', 'io') if name not in enabled]
        if missing:
            control.write_text(' '.join('+' + name for name in missing))
        self.path = root / f'ecs-image-bench-{os.getpid()}-{time.time_ns()}'
        self.path.mkdir()
        try:
            (self.path / 'cpu.max').write_text(f"{self.profile['vcpus'] * 100000} 100000")
            (self.path / 'memory.max').write_text(str(self.profile['memory_gib'] * 1024**3))
            device = os.stat(self.data_path).st_dev
            major, minor = os.major(device), os.minor(device)
            bps = round(self.profile['disk_gbps'] * 1e9 / 8)
            (self.path / 'io.max').write_text(f'{major}:{minor} riops={self.profile["iops"]} wiops={self.profile["iops"]} rbps={bps} wbps={bps}')
            return self
        except Exception:
            self.path.rmdir()
            raise

    def command(self, executable, port, data):
        return ['bash', '-c', 'echo $$ > "$1"; shift; exec "$@"',
                'ecs-cgroup', str(self.path / 'cgroup.procs'), str(executable), str(port), str(data)]

    def metrics(self):
        cpu = dict(line.split() for line in (self.path / 'cpu.stat').read_text().splitlines())
        return {'cpu_throttled_s': int(cpu.get('throttled_usec', 0)) / 1e6,
                'memory_peak_mib': int((self.path / 'memory.peak').read_text()) / 1048576}

    def __exit__(self, *_):
        for _ in range(30):
            try:
                self.path.rmdir()
                break
            except OSError:
                time.sleep(.1)


def priority_for(index):
    return 'high' if index % 4 in (0, 3) else 'normal'


def predict(dataset, workers, profile, model):
    """All 80 jobs arrive at t=0; workers, vCPUs and disk are finite resources.

    Times are seconds. Parameters are declared assumptions, never inferred from
    the result being compared. Disk work includes tile writes and metadata.
    """
    worker_heap = [0.0] * workers
    cpu_heap = [0.0] * profile['vcpus']
    heapq.heapify(worker_heap)
    heapq.heapify(cpu_heap)
    disk_ready = 0.0
    job_finishes = [0.0] * len(dataset)
    iops_time = model['io_ops_per_tile'] / profile['iops']
    disk_bps = profile['disk_gbps'] * 1e9 / 8
    # All images enter at t=0. High-priority tiles dispatch before normal tiles.
    order = sorted(range(len(dataset)), key=lambda index: priority_for(index) != 'high')
    for index in order:
        source = dataset[index][0]
        header_end = source.find(b'\n', source.find(b'\n', source.find(b'\n') + 1) + 1) + 1
        dimensions = source[:header_end].split()
        width, height = int(dimensions[1]), int(dimensions[2])
        finish = 0.0
        for y in range(0, height, 64):
            for x in range(0, width, 64):
                pixels = min(64, width-x) * min(64, height-y)
                available_worker = heapq.heappop(worker_heap)
                available_cpu = heapq.heappop(cpu_heap)
                cpu_start = max(available_worker, available_cpu)
                cpu_end = cpu_start + pixels * model['cpu_us_per_pixel'] / 1e6
                heapq.heappush(cpu_heap, cpu_end)
                disk_start = max(cpu_end + model['ipc_ms_per_tile'] / 1000, disk_ready)
                disk_duration = max(iops_time, pixels * 3 * model['write_copies'] / disk_bps)
                disk_ready = disk_start + disk_duration + model['serial_ms_per_tile'] / 1000
                heapq.heappush(worker_heap, disk_ready)
                finish = max(finish, disk_ready)
        job_finishes[index] = finish
    elapsed = max(job_finishes)
    ordered = sorted(job_finishes)
    at = (len(ordered)-1)*.95
    p95 = ordered[math.floor(at)] + (ordered[math.ceil(at)]-ordered[math.floor(at)])*(at-math.floor(at))
    return {'theory_elapsed_s': elapsed, 'theory_images_per_s': len(dataset)/elapsed,
            'theory_completion_mean_s': sum(job_finishes) / len(job_finishes),
            'theory_completion_p95_s': p95,
            'theory_high_completion_mean_s': sum(job_finishes[i] for i in range(len(dataset)) if priority_for(i) == 'high') / (len(dataset) // 2),
            'theory_normal_completion_mean_s': sum(job_finishes[i] for i in range(len(dataset)) if priority_for(i) == 'normal') / ((len(dataset) + 1) // 2)}

DEFAULT_MODEL = {'cpu_us_per_pixel': 0.02, 'ipc_ms_per_tile': 0.10,
                 'serial_ms_per_tile': 0.30, 'io_ops_per_tile': 4, 'write_copies': 3}