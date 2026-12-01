"""Test image states at admission, tile publication and final publication boundaries."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from recovery_check import Server, until
from smoke import serial_reference


def run(server_path, fixture):
    source = b'P6\n65 65\n255\n' + bytes((i * 17) % 256 for i in range(65 * 65 * 3))
    for mode in ['prepared', 'all_tiles', 'missing_commit', 'final_image', 'unaccepted', 'exhausted']:
        with tempfile.TemporaryDirectory(prefix='os-boundary-') as directory:
            subprocess.run([fixture, directory, mode], check=True)
            server = Server(server_path, directory, 0)
            try:
                if mode == 'unaccepted':
                    assert json.loads(server.send('LIST'))['jobs'] == []
                    assert json.loads(server.send('ACTIVE'))['jobs'] == []
                else:
                    status = until(lambda: server.status('1000-0'), lambda s: s['state'] in ('complete', 'failed'))
                    if mode == 'exhausted':
                        assert status['state'] == 'failed', status
                        assert not any(e['attempt_id'] > 3 for e in status['events'])
                    else:
                        assert status['state'] == 'complete', status
                        assert server.send('GET 1000-0', user='alice') == serial_reference(source, 'invert')
                        commits = [e for e in status['events'] if e['event'] == 'tile_committed']
                        assert len(commits) == len({e['tile_id'] for e in commits}) == 4
                        if mode != 'prepared':
                            dispatches = [e for e in status['events'] if e['event'] == 'tile_dispatched']
                            assert len(dispatches) == 4 and all(e['worker_pid'] == 100 for e in dispatches)
                # A rejected/exhausted recovery job must not poison later admissions.
                new_id = server.send('SUBMIT GRAYSCALE', source, 'bob').decode()
                assert server.send('GET ' + new_id, user='bob') == serial_reference(source, 'grayscale')
            finally:
                server.close()
        print('PASS recovery boundary:', mode)
    for mode in ['corrupt', 'unknown_event', 'wrong_job']:
        with tempfile.TemporaryDirectory(prefix='os-corrupt-checkpoint-') as directory:
            subprocess.run([fixture, directory, mode], check=True)
            before = (Path(directory) / 'disk.img').read_bytes()
            result = subprocess.run([server_path, '--stdio', directory], input=b'LIST\n', capture_output=True, timeout=10)
            assert result.returncode != 0 and b'invalid' in result.stderr, (mode, result.stderr)
            # Bad checkpoint must not trigger destructive cleanup.
            assert before == (Path(directory) / 'disk.img').read_bytes()
        print('PASS invalid checkpoint rejected without modifying image:', mode)


if __name__ == '__main__':
    run(str(Path(sys.argv[1]).resolve()), str(Path(sys.argv[2]).resolve()))
