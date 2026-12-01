"""Near-full images must not require copying already durable recovery records/results."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from recovery_check import Server, until
from smoke import serial_reference


def run(executable, fixture):
    failures = []
    source = b'P6\n65 65\n255\n' + bytes((i * 17) % 256 for i in range(65 * 65 * 3))
    for mode in ['full_scan', 'final_image_full']:
        try:
            with tempfile.TemporaryDirectory(prefix='os-recovery-pressure-') as directory:
                subprocess.run([fixture, directory, mode], check=True)
                server = Server(executable, directory, 0)
                try:
                    if mode == 'full_scan':
                        assert server.send('GET 999-0', user='bob') == source
                        assert any(j['job_id'] == '999-0' for j in json.loads(server.send('LIST'))['jobs'])
                    else:
                        status = until(lambda: server.status('1000-0'), lambda s: s['state'] in ('complete', 'failed'))
                        assert status['state'] == 'complete', status
                        assert server.send('GET 1000-0', user='alice') == serial_reference(source, 'invert')
                finally:
                    server.close()
            print('PASS recovery disk pressure:', mode)
        except Exception as error:
            failures.append((mode, str(error)))
            print('FAIL recovery disk pressure:', mode, str(error)[:250])
    assert not failures, failures


if __name__ == '__main__':
    run(str(Path(sys.argv[1]).resolve()), str(Path(sys.argv[2]).resolve()))
