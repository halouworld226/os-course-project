"""Linux page-cache controls for the existing deterministic cache workload.

Requires explicit permission to clear the shared Linux kernel page cache.
Runs sequentially, with balanced mode/capacity order; never changes production code.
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
import time

from cache_benchmark import CAPACITIES, SCENARIOS

MODES = ('normal', 'cold_start', 'cold_each_read')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(record, scenario, capacity, mode, signatures):
    assert record['scenario'] == scenario and record['capacity_blocks'] == capacity
    assert record['page_cache_mode'] == mode and record['byte_equality_verified']
    assert record['entries_after'] <= capacity
    assert record['files'] == signatures.setdefault(scenario, record['files'])
    blocks = sum(f['data_blocks'] for f in record['files'])
    rounds = record['read_operations'] // len(record['files'])
    if capacity == 0:
        assert record['disk_reads'] == 2 * blocks * rounds and record['hits'] == 0
    if capacity >= blocks and record['phase'] == 'repeated_read':
        assert record['disk_reads'] == record['misses'] == 0
    if capacity and all(f['data_blocks'] > capacity for f in record['files']):
        assert record['disk_reads'] == 2 * blocks * rounds
    expected_drops = (record['read_operations'] if mode == 'cold_each_read' else
                      int(mode == 'cold_start' and record['phase'] == 'first_read'))
    assert record['drop_calls'] == expected_drops
    if mode == 'cold_each_read':
        assert record['resident_pages_before_read_min'] == record['resident_pages_before_read_max'] == 0
    if mode == 'cold_start' and record['phase'] == 'first_read':
        assert record['resident_pages_before_read_min'] == 0
    assert record['linux_read_bytes'] >= 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--scenarios', nargs='+', choices=SCENARIOS, default=list(SCENARIOS))
    parser.add_argument('--modes', nargs='+', choices=MODES, default=list(MODES))
    parser.add_argument('--capacities', nargs='+', type=int, choices=[0,256,4096,16384], default=list(CAPACITIES),
                        help='Cache capacity in 4096-byte blocks; include 0 as baseline')
    args = parser.parse_args()
    if args.repeats < (1 if args.smoke else 3):
        parser.error('Final evidence requires at least 3 repeats')
    if 0 not in args.capacities or len(set(args.capacities)) != len(args.capacities):
        parser.error('Capacities must be unique and include 0')
    exe, out = args.exe.resolve(strict=True), args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    work = out / 'images'
    work.mkdir()
    source_paths = [Path('src/inode_fs.cpp'), Path('src/inode_fs.hpp'),
                    Path('extensions/cache/block_cache.hpp')]
    source_paths += [Path(__file__).with_name(name) for name in
                     ['cache_workload.cpp', 'cache_page_control.hpp', 'cache_benchmark.py', 'cold_cache_benchmark.py']]
    metadata = {
        'started_utc': datetime.now(timezone.utc).isoformat(),
        'source_head': subprocess.check_output(['git', '-c', 'safe.directory='+str(Path.cwd()), 'rev-parse', 'HEAD'], text=True).strip(),
        'platform': platform.platform(), 'uid': os.getuid(),
        'compiler': subprocess.check_output(['g++', '--version'], text=True),
        'executable_sha256': sha(exe), 'source_sha256': {str(p): sha(p) for p in source_paths},
        'repeats': args.repeats, 'smoke_only': args.smoke,
        'modes': args.modes, 'scenarios': args.scenarios, 'capacities': args.capacities,
        'drop_method': 'syncfs(image fd) once after provisioning in ALL modes; write 1 to /proc/sys/vm/drop_caches before selected logical reads',
        'drop_verification': 'mincore entire 64 MiB image; abort unless every page nonresident immediately after every drop',
        'timing': 'Sum per-fs.read monotonic timings including result allocation/retention; exclude syncfs, drop_caches, mincore, proc IO sampling, equality checks and hashes',
        'modes_definition': {'normal': 'No OS eviction; matched instrumentation control',
                             'cold_start': 'Evict once before first logical read; subsequent reads may warm Linux cache',
                             'cold_each_read': 'Evict before EVERY logical read; preserve application LRU across reads; artificial stress condition'},
        'io_definition': '/proc/self/io read_bytes sampled immediately around each fs.read; Linux storage-layer accounting, NOT proof of physical host SSD reads',
        'order': 'Scenario and capacity rotations per repeat; mode rotation by repeat+scenario+capacity; serial fresh processes',
        'limitations': ['drop_caches is global to the Docker/WSL2 kernel',
                        'Host Windows/VHD/controller caches are not cleared',
                        'The existing FILE buffer and Linux within-read readahead remain active',
                        'Prior benchmark used whole-phase timing; new normal control uses the same per-read instrumentation as cold modes'],
    }
    def save():
        (out/'metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    save()
    rows, signatures = [], {}
    started = time.monotonic()
    with (out/'raw.jsonl').open('x', encoding='utf-8') as raw:
        for rep in range(args.repeats):
            scenarios = args.scenarios[rep % len(args.scenarios):] + args.scenarios[:rep % len(args.scenarios)]
            offset = rep % len(args.capacities)
            capacities = args.capacities[offset:] + args.capacities[:offset]
            for si, scenario in enumerate(scenarios):
                for ci, capacity in enumerate(capacities):
                    offset = (rep + si + ci) % len(args.modes)
                    modes = args.modes[offset:] + args.modes[:offset]
                    for mi, mode in enumerate(modes):
                        name = f'r{rep+1}-{scenario}-c{capacity}-{mode}'
                        directory = work/name
                        command = [str(exe), str(directory), str(capacity), scenario]
                        if args.smoke:
                            command.append('--smoke')
                        env = dict(os.environ, OS_BENCH_PAGE_CACHE=mode)
                        run_start = time.monotonic()
                        completed = subprocess.run(command, env=env, text=True, capture_output=True, timeout=900)
                        (out/(name+'.stderr.txt')).write_text(completed.stderr, encoding='utf-8')
                        if completed.returncode:
                            raise RuntimeError(f'{name}: {completed.stderr}')
                        records = [json.loads(line) for line in completed.stdout.splitlines() if line]
                        assert len(records) == 2 and [r['phase'] for r in records] == ['first_read', 'repeated_read']
                        for record in records:
                            validate(record, scenario, capacity, mode, signatures)
                            record.update(repetition=rep+1, capacity_order=ci+1, mode_order=mi+1)
                            raw.write(json.dumps(record)+'\n')
                            raw.flush()
                            rows.append(record)
                        assert directory.resolve().parent == work.resolve()
                        shutil.rmtree(directory)
                        print(f'PASS {name} wall={time.monotonic()-run_start:.2f}s', flush=True)
    fields = [k for k in rows[0] if k != 'files']
    with (out/'raw.csv').open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    summary = []
    for mode in args.modes:
        for scenario in args.scenarios:
            for phase in ('first_read', 'repeated_read'):
                selected = [r for r in rows if (r['page_cache_mode'], r['scenario'], r['phase']) == (mode, scenario, phase)]
                base = statistics.median(r['elapsed_ms'] for r in selected if r['capacity_blocks'] == 0)
                for capacity in args.capacities:
                    group = [r for r in selected if r['capacity_blocks'] == capacity]
                    median = statistics.median(r['elapsed_ms'] for r in group)
                    summary.append(dict(page_cache_mode=mode, scenario=scenario, phase=phase,
                        capacity_blocks=capacity, repetitions=len(group), median_ms=median,
                        min_ms=min(r['elapsed_ms'] for r in group), max_ms=max(r['elapsed_ms'] for r in group),
                        speedup=base/median,
                        **{'median_'+k: statistics.median(r[k] for r in group) for k in
                           ['hits','misses','disk_reads','evictions','linux_read_bytes','drop_calls','drop_elapsed_ms_excluded','read_operations']}))
    (out/'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    metadata.update(completed_utc=datetime.now(timezone.utc).isoformat(), total_seconds=time.monotonic()-started,
                    successful_processes=len(rows)//2, all_bytes_verified=True,
                    verified_drop_calls=sum(r['drop_calls'] for r in rows))
    save()
    print(f'Complete: {len(rows)//2} processes, {metadata["verified_drop_calls"]} verified OS page-cache drops', flush=True)


if __name__ == '__main__':
    main()
