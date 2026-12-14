"""Run the extension web demo with a persistent C++ backend (Ctrl+C to stop)."""
import argparse
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', choices=['priority', 'fifo', 'round_robin', 'aging'], default='priority')
    parser.add_argument('--aging-ms', type=int, default=250, help='milliseconds per +1 tile priority step, 1..600000')
    parser.add_argument('--cache-blocks', type=int, default=256)
    parser.add_argument('--no-recovery', action='store_true')
    parser.add_argument('--delay-ms', type=int, default=300)
    parser.add_argument('--web-port', type=int, default=8001)
    parser.add_argument('--data', type=Path, default=ROOT / 'demo-data-extensions')
    parser.add_argument('--server', type=Path, default=ROOT / 'build-extensions' / ('os_server.exe' if os.name == 'nt' else 'os_server'))
    args = parser.parse_args()
    if not 0 <= args.cache_blocks <= 65536 or not 0 <= args.delay_ms <= 2000:
        parser.error('cache-blocks must be 0..65536 and delay-ms 0..2000')
    if not 1 <= args.aging_ms <= 600000:
        parser.error('aging-ms must be 1..600000')
    if not args.server.is_file():
        parser.error('build extensions first: python extensions/tools/build.py')
    os.environ.update(OS_SCHED_POLICY=args.policy, OS_AGING_MS=str(args.aging_ms), OS_CACHE_BLOCKS=str(args.cache_blocks),
        OS_RECOVERY='0' if args.no_recovery else '1', OS_DEMO_DELAY_MS=str(args.delay_ms))
    if os.name == 'nt':
        os.environ['PATH'] = 'D:\\Dev\\Dev-Cpp\\TDM-GCC-64\\bin;' + os.environ.get('PATH', '')
    sys.path.insert(0, str(ROOT))
    sys.argv = ['web.py', '--extensions', '--server', str(args.server.resolve()), '--data', str(args.data.resolve()),
                '--web-port', str(args.web_port)]
    print(f'Extensions: policy={args.policy}, aging={args.aging_ms}ms, cache={args.cache_blocks} blocks, recovery={not args.no_recovery}', flush=True)
    runpy.run_path(str(ROOT / 'web.py'), run_name='__main__')


if __name__ == '__main__':
    main()
