"""Build the opt-in C++ extensions without modifying the base build outputs."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', default='g++')
    parser.add_argument('--output', type=Path, default=ROOT / 'build-extensions')
    parser.add_argument('--test', action='store_true')
    args = parser.parse_args()
    compiler = shutil.which(args.compiler)
    if not compiler and Path(args.compiler).is_file():
        compiler = str(Path(args.compiler).resolve())
    if not compiler and os.name == 'nt' and args.compiler == 'g++':
        candidate = Path('D:/Dev/Dev-Cpp/TDM-GCC-64/bin/g++.exe')
        if candidate.is_file():
            compiler = str(candidate)
    if not compiler:
        parser.error('C++17 compiler not found; use --compiler FULL_PATH')
    os.environ['PATH'] = str(Path(compiler).parent) + os.pathsep + os.environ.get('PATH', '')
    if os.name == 'nt' and not shutil.which('node') and Path('C:/Program Files/nodejs/node.exe').is_file():
        os.environ['PATH'] += os.pathsep + 'C:/Program Files/nodejs'
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    suffix = '.exe' if os.name == 'nt' else ''

    def run(command, timeout=300):
        print('Running', ' '.join(map(str, command)), flush=True)
        subprocess.run(list(map(str, command)), cwd=ROOT, check=True, timeout=timeout)

    def build(name, sources, network=False):
        command = [compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Wpedantic', '-Werror',
                   '-pthread', '-DOS_EXTENSIONS', '-I', ROOT / 'src']
        if os.name == 'nt':
            command += ['-D_WIN32_WINNT=0x0601', '-DWINVER=0x0601']
        command += [ROOT / source for source in sources]
        if network and os.name == 'nt':
            command += ['-lws2_32']
        target = output / (name + suffix)
        run(command + ['-o', target])
        return target

    server = build('os_server', ['src/server.cpp', 'src/net.cpp', 'src/image.cpp', 'src/worker.cpp',
        'src/scheduler.cpp', 'src/job_scheduler.cpp', 'src/storage.cpp', 'src/inode_fs.cpp',
        'extensions/recovery/checkpoint.cpp'], True)
    if args.test:
        os.environ.update(OS_RECOVERY='1', OS_CACHE_BLOCKS='256', OS_SCHED_POLICY='priority', OS_DEMO_DELAY_MS='0',
                          OS_TEST_SERVER=str(server))
        cache = build('cache_check', ['extensions/tests/cache_check.cpp', 'src/inode_fs.cpp'])
        policy = build('policy_check', ['extensions/tests/policy_check.cpp'])
        aging = build('aging_check', ['extensions/tests/aging_check.cpp'])
        fixture = build('recovery_fixture', ['extensions/tests/recovery_fixture.cpp',
            'extensions/recovery/checkpoint.cpp', 'src/inode_fs.cpp', 'src/image.cpp'])
        with tempfile.TemporaryDirectory(prefix='os-ext-cache-') as directory:
            run([cache, directory])
        run([policy])
        run([aging])
        run([sys.executable, ROOT / 'tests/strict_priority_check.py', server])
        run([sys.executable, ROOT / 'tests/demo_termination_check.py', server])
        run([sys.executable, ROOT / 'extensions/tests/config_check.py', server])
        run([sys.executable, ROOT / 'extensions/tests/recovery_boundaries.py', server, fixture])
        run([sys.executable, ROOT / 'extensions/tests/recovery_pressure.py', server, fixture])
        for script, flags in [('tests/smoke.py', ['--tcp']), ('tests/protocol_check.py', []),
            ('tests/cancellation_check.py', ['--tcp']), ('tests/session_check.py', []), ('tests/web_smoke.py', ['--session']),
            ('tests/acceptance.py', ['--tcp']), ('tests/http_network_check.py', []),
            ('tests/web_priority_check.py', []), ('tests/web_reconcile_check.py', []),
            ('tests/catalog_check.py', []), ('tests/http_check.py', []),
            ('tests/client_wait_check.py', []), ('tests/disk_full_check.py', []),
            ('extensions/tests/recovery_check.py', ['--evidence', output / 'recovery-evidence.json'])]:
            run([sys.executable, ROOT / script, server, *flags])
        run([sys.executable, ROOT / 'extensions/tests/test_backup.py'])
        run([sys.executable, ROOT / 'extensions/tests/backup_recovery_check.py', server])
        run([sys.executable, ROOT / 'extensions/tests/web_recovery_check.py', server])
    print('Extension build and requested checks completed.', flush=True)


if __name__ == '__main__':
    main()
