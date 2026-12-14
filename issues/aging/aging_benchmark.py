"""Real TCP priority-versus-aging comparison; artificial delay is explicit.

Each policy gets identical source bytes, desired arrival offsets and runtime
settings. Raw timestamps/queue samples expose admission jitter and contention.
This finite experiment demonstrates starvation risk, not infinite starvation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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
from evidence_checks import source_hashes

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'extensions/tools')]
from client import request
from smoke import serial_reference
from compare_policies import source_image, write_csv


def workload(scenario):
    if scenario == 'backlog':
        # Six 64-tile highs arrive faster than four workers can serve them
        # with the default 60 ms tile delay; at most seven jobs outstanding.
        return sorted([(f'high_{i}', i * 500, 512, True) for i in range(6)] +
                      [('low', 250, 128, False)], key=lambda item: item[1])
    return [('high_0', 0, 64, True), ('low', 250, 64, False), ('high_1', 500, 64, True)]


@contextmanager
def running_server(args, policy, data, log_path):
    env = dict(os.environ, OS_WORKERS='4', OS_SCHED_POLICY=policy,
               OS_AGING_MS=str(args.aging_ms), OS_DEMO_DELAY_MS=str(args.delay_ms),
               OS_CACHE_BLOCKS='0', OS_RECOVERY='0', OS_DEMO_AUTO_HALF='0')
    if os.name == 'nt':
        env['PATH'] = str(args.server.parent) + os.pathsep + 'D:/Dev/Dev-Cpp/TDM-GCC-64/bin' + os.pathsep + env.get('PATH', '')
    with log_path.open('wb') as log:
        process = subprocess.Popen([str(args.server), '0', str(data)],
                                   stdout=subprocess.PIPE, stderr=log, env=env)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
        try:
            line = lines.get(timeout=30)
            if not line.startswith(b'PORT '):
                raise RuntimeError(f'Server startup failed: {log_path}')
            yield int(line.split()[1]), process.pid
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()


def send(port, command, payload=None):
    return request(port, 'AUTH admin demo123\n' + command, payload)


def submit_observe(port, spec, source, origin, timeout):
    name, offset, edge, high = spec
    remaining = origin + offset / 1000 - time.perf_counter()
    if remaining > 0:
        time.sleep(remaining)
    start = time.perf_counter()
    wall_ms = time.time_ns() / 1_000_000
    job_id = send(port, 'ENQUEUE INVERT' + (' HIGH' if high else ''), source).decode()
    accepted = time.perf_counter()
    accepted_wall = time.time_ns() / 1_000_000
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = json.loads(send(port, 'STATUS ' + job_id))
        if status['state'] in ('complete', 'failed', 'cancelled'):
            break
        time.sleep(.02)
    else:
        raise TimeoutError(f'{name} never completed')
    finished = time.perf_counter()
    if status['state'] != 'complete' or status.get('events_truncated'):
        raise AssertionError(f'Invalid final job state/history: {status}')
    events = status['events']
    dispatched = [e for e in events if e['event'] == 'tile_dispatched']
    committed = [e for e in events if e['event'] == 'tile_committed']
    total = ((edge + 63) // 64) ** 2
    if len(dispatched) != total or len(committed) != total or status['tile_total'] != total:
        raise AssertionError('Missing/duplicate dispatch or commit')
    if {e['tile_id'] for e in committed} != set(range(total)) or any(e['attempt_id'] != 1 for e in events):
        raise AssertionError('Retry or invalid tile identity in controlled benchmark')
    first = min(e['timestamp_ms'] for e in dispatched)
    last_dispatch = max(e['timestamp_ms'] for e in dispatched)
    last_commit = max(e['timestamp_ms'] for e in committed)
    return dict(name=name, job_id=job_id, high=high, edge=edge, tiles=total,
                desired_arrival_ms=offset, actual_arrival_ms=(start-origin)*1000,
                arrival_lateness_ms=(start-origin)*1000-offset,
                submission_wall_ms=wall_ms, accepted_wall_ms=accepted_wall,
                acceptance_ms=(accepted-start)*1000,
                first_dispatch_wait_ms=max(0, first-wall_ms),
                max_tile_dispatch_wait_ms=max(0, last_dispatch-wall_ms),
                last_commit_latency_ms=last_commit-wall_ms,
                turnaround_ms=(finished-start)*1000,
                completed_from_origin_ms=(finished-origin)*1000,
                first_dispatch_wall_ms=first,
                pixels_verified=False, source_sha256=hashlib.sha256(source).hexdigest(), events=events)


def run_once(args, policy, scenario, repeat):
    specs = workload(scenario)
    sources = [source_image(edge, edge) for _, _, edge, _ in specs]
    references = {spec[0]: serial_reference(source, 'invert') for spec, source in zip(specs, sources)}
    name = f'{repeat:02d}-{scenario}-{policy}'
    with tempfile.TemporaryDirectory(prefix='os-aging-') as data:
        with running_server(args, policy, data, args.output / (name+'.server.log')) as (port, pid):
            config = json.loads(send(port, 'EXTENSIONS'))
            slots = json.loads(send(port, 'QUEUES'))['slots']
            if (config['policy'] != policy or config['aging_ms'] != args.aging_ms or
                    config['cache']['capacity'] != 0 or config['recovery'] is not False or len(slots) != 4):
                raise AssertionError(f'Configuration mismatch: {config}')
            samples = []
            stop = threading.Event()
            origin = time.perf_counter() + .1
            origin_wall = time.time_ns()/1_000_000 + 100
            sampler_errors = []

            def sample():
                try:
                    while not stop.is_set():
                        snapshot = json.loads(send(port, 'QUEUES'))
                        samples.append(dict(time_ms=(time.perf_counter()-origin)*1000,
                                            wall_ms=time.time_ns()/1_000_000, snapshot=snapshot))
                        stop.wait(.05)
                except Exception as error:
                    sampler_errors.append(str(error))

            sampler = threading.Thread(target=sample, daemon=True)
            sampler.start()
            try:
                with ThreadPoolExecutor(max_workers=len(specs)) as pool:
                    tasks = [pool.submit(submit_observe, port, spec, source, origin, args.timeout)
                             for spec, source in zip(specs, sources)]
                    jobs = [task.result() for task in tasks]
            finally:
                stop.set()
                sampler.join(timeout=35)
            if sampler_errors or sampler.is_alive():
                raise AssertionError(f'Queue observer failed: {sampler_errors}')
            # Download/serial-reference validation occurs after the last job
            # finishes, so it cannot compete with the measured scheduler IO.
            for job in jobs:
                result = send(port, 'GET ' + job['job_id'])
                if result != references[job['name']]:
                    raise AssertionError(f'Pixel mismatch: {job["name"]}')
                job.update(pixels_verified=True, output_sha256=hashlib.sha256(result).hexdigest())
    low = next(j for j in jobs if not j['high'])
    highs = [j for j in jobs if j['high']]
    elapsed = max(j['completed_from_origin_ms'] for j in jobs) / 1000
    window_start = low['accepted_wall_ms']
    window_end = window_start + args.window_ms
    window_samples = [s for s in samples if window_start <= s['wall_ms'] < window_end]
    high_commits_window = [e for j in highs for e in j['events']
                           if e['event'] == 'tile_committed' and window_start <= e['timestamp_ms'] < window_end]
    low_dispatches_window = [e for e in low['events']
                            if e['event'] == 'tile_dispatched' and window_start <= e['timestamp_ms'] < window_end]
    summary = dict(scenario=scenario, policy=policy, repeat=repeat, workers=4,
                   delay_ms=args.delay_ms, aging_ms=args.aging_ms,
                   low_first_dispatch_ms=low['first_dispatch_wait_ms'],
                   low_max_tile_wait_ms=low['max_tile_dispatch_wait_ms'],
                   low_last_commit_ms=low['last_commit_latency_ms'], low_turnaround_ms=low['turnaround_ms'],
                   high_mean_first_dispatch_ms=statistics.mean(j['first_dispatch_wait_ms'] for j in highs),
                   high_mean_turnaround_ms=statistics.mean(j['turnaround_ms'] for j in highs),
                   high_max_turnaround_ms=max(j['turnaround_ms'] for j in highs),
                   high_tiles_in_window=len(high_commits_window),
                   high_tiles_per_second_window=len(high_commits_window)/(args.window_ms/1000),
                   low_dispatches_in_window=len(low_dispatches_window),
                   observed_window_ms=args.window_ms,
                   queue_samples_in_window=len(window_samples),
                   min_sampled_high_backlog=min((len(s['snapshot']['high_queue']) for s in window_samples), default=0),
                   max_arrival_lateness_ms=max(j['arrival_lateness_ms'] for j in jobs),
                   max_admission_ms=max(j['acceptance_ms'] for j in jobs),
                   elapsed_seconds=elapsed, jobs_per_second=len(jobs)/elapsed,
                   pixels_per_second=sum(j['edge']**2 for j in jobs)/elapsed,
                   pixels_verified=all(j['pixels_verified'] for j in jobs))
    # The default backlog design must demonstrate contention. Failure is
    # evidence that this run cannot support a starvation-risk interpretation.
    if scenario == 'backlog' and (len(window_samples) < 10 or summary['min_sampled_high_backlog'] == 0):
        raise AssertionError(f'No sustained sampled high backlog: {summary}')
    return dict(**summary, server_pid=pid, configuration=config, origin_wall_ms=origin_wall,
                jobs=jobs, queue_samples=samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('server', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--delay-ms', type=int, default=60)
    parser.add_argument('--aging-ms', type=int, default=250, help='milliseconds per +1 tile priority step')
    parser.add_argument('--window-ms', type=int, default=2000)
    parser.add_argument('--timeout', type=float, default=90)
    parser.add_argument('--smoke', action='store_true', help='one repeat, verification only')
    args = parser.parse_args()
    if not 1 <= args.aging_ms <= 600000 or not 1 <= args.delay_ms <= 2000 or args.timeout <= 0 or args.window_ms <= 0:
        parser.error('invalid aging/delay/window/timeout bounds')
    if args.smoke:
        args.repeats = 1
    elif args.repeats < 3:
        parser.error('official experiment needs at least three repeats')
    args.server = args.server.resolve(strict=True)
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error('output must be empty; preserve previous evidence')
    evidence = dict(schema=1, mode='smoke verification' if args.smoke else 'artificial-delay scheduling experiment',
                    source_head=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                    source_sha256=source_hashes(), baseline_selection='explicit user selection',
                    platform=platform.platform(), python=platform.python_version(),
                    server=str(args.server), server_sha256=hashlib.sha256(args.server.read_bytes()).hexdigest(),
                    repeats=args.repeats, delay_ms=args.delay_ms, aging_ms=args.aging_ms,
                    aging_model=dict(name='tile-numeric-aging-v2', normal_initial=0, high_initial=4, maximum=255, step_ms=args.aging_ms, tie_break='global_enqueue_fifo', retry='new_waiting_episode'),
                    workers=4, cache_blocks=0, recovery=False, auto_failure=False,
                    workloads={s: workload(s) for s in ('backlog', 'light')},
                    notes=[
                        'Artificial per-tile delay exposes scheduling; these rates are not native compute performance.',
                        'Waits start immediately before ENQUEUE and include admission/network overhead.',
                        'Each tile ages from its enqueue time: min(255, initial + floor(wait_ms / aging_ms)).',
                        'Both classes age; largest effective priority wins, with global enqueue FIFO for ties. Image priority remains unchanged.',
                        'Event timestamps use wall clock with 1 ms precision; queue selection uses monotonic time.',
                        'Final status observed every 20 ms; QUEUES sampled every 50 ms with request overhead.',
                        'Sampled nonempty queues support contention at observation times, not all instants.',
                        'Six finite high jobs sustain backlog; this experiment does not prove infinite starvation.',
                        'Light control finishes before the full 2 s observation window and is not a sustained-throughput measurement.',
                        'Default workload arrives at fixed offsets; actual offsets and admission times are retained.',
                        'Fresh server/filesystem per run; priority order alternates each repeat; every output byte verified.'
                    ], runs=[])
    for repeat in range(1, args.repeats+1):
        policies = ('priority', 'aging') if repeat % 2 else ('aging', 'priority')
        for scenario in ('backlog', 'light'):
            for policy in policies:
                run = run_once(args, policy, scenario, repeat)
                evidence['runs'].append(run)
                (args.output/'raw.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
                print(f'{repeat}/{args.repeats} {scenario} {policy}: low first={run["low_first_dispatch_ms"]:.1f} ms, '
                      f'complete={run["low_turnaround_ms"]:.1f} ms, high window tiles={run["high_tiles_in_window"]}, exact pixels', flush=True)
    excluded = {'jobs', 'queue_samples', 'configuration'}
    runs = [{k: v for k, v in run.items() if k not in excluded} for run in evidence['runs']]
    write_csv(args.output/'runs.csv', runs)
    write_csv(args.output/'jobs.csv', [dict(scenario=r['scenario'], policy=r['policy'], repeat=r['repeat'],
              **{k: v for k, v in job.items() if k != 'events'}) for r in evidence['runs'] for job in r['jobs']])
    metrics = ['low_first_dispatch_ms', 'low_max_tile_wait_ms', 'low_turnaround_ms',
               'high_mean_turnaround_ms', 'high_max_turnaround_ms', 'high_tiles_per_second_window',
               'elapsed_seconds', 'pixels_per_second']
    summary = []
    for scenario in ('backlog', 'light'):
        for policy in ('priority', 'aging'):
            group = [r for r in runs if r['scenario'] == scenario and r['policy'] == policy]
            row = dict(scenario=scenario, policy=policy, repeats=len(group))
            for metric in metrics:
                values = [r[metric] for r in group]
                row['mean_'+metric] = statistics.mean(values)
                row['stdev_'+metric] = statistics.stdev(values) if len(values)>1 else 0
            summary.append(row)
    evidence.update(result='passed', summary=summary)
    (args.output/'raw.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    write_csv(args.output/'summary.csv', summary)
    print(f'PASS {len(runs)} TCP runs; {args.output}', flush=True)


if __name__ == '__main__':
    main()
