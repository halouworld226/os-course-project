"""Verify opt-in runtime configuration and authenticated statistics on real TCP."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from recovery_check import Server
from smoke import serial_reference


def run(executable):
    source = b'P6\n1 1\n255\n\x10\x40\xff'
    with tempfile.TemporaryDirectory(prefix='os-config-') as directory:
        for policy in ['priority', 'fifo', 'round_robin', 'aging']:
            data = Path(directory) / policy
            server = Server(executable, data, 0, {'OS_CACHE_BLOCKS': '0', 'OS_RECOVERY': '0',
                                                'OS_SCHED_POLICY': policy, 'OS_AGING_MS': '1234'})
            try:
                info = json.loads(server.send('EXTENSIONS'))
                assert info['policy'] == policy and info['recovery'] is False and info['cache']['capacity'] == 0
                assert info['aging_ms'] == 1234
                job = server.send('SUBMIT INVERT', source, 'alice').decode()
                assert server.send('GET ' + job, user='alice') == serial_reference(source, 'invert')
                try:
                    server.send('EXTENSIONS', user='bob')
                    raise AssertionError('unprivileged management request accepted')
                except ValueError:
                    pass
            finally:
                server.close()
        for variable, value in [('OS_CACHE_BLOCKS', '-1'), ('OS_RECOVERY', 'true'), ('OS_SCHED_POLICY', 'unknown'),
                                ('OS_AGING_MS', '0'), ('OS_AGING_MS', '-1'), ('OS_AGING_MS', '600001'),
                                ('OS_AGING_MS', '1x')]:
            env = dict(os.environ, OS_CACHE_BLOCKS='256', OS_RECOVERY='1', OS_SCHED_POLICY='priority', OS_AGING_MS='1000')
            env[variable] = value
            result = subprocess.run([executable, '--stdio', str(Path(directory) / variable)], env=env,
                input=b'LIST\n', capture_output=True, timeout=10)
            assert result.returncode != 0 and variable.encode() in result.stderr, result.stderr
    print('PASS runtime configuration: all policies, cache/recovery disabled, exact pixels, admin-only statistics, invalid settings rejected')


if __name__ == '__main__':
    run(str(Path(sys.argv[1]).resolve()))
