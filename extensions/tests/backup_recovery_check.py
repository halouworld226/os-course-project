"""Snapshot an interrupted real job, restore it, then resume and verify output."""
import json
from pathlib import Path
import sys
import tempfile

from recovery_check import Server, until
from smoke import serial_reference
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backup'))
from backup import backup_image, restore_image, verify_backup


def run(executable):
    source = b'P6\n512 256\n255\n' + bytes((7, 91, 233)) * (512 * 256)
    with tempfile.TemporaryDirectory(prefix='os-backup-resume-') as directory:
        root = Path(directory)
        original = root / 'original'
        server = Server(executable, original, 150)
        try:
            job = server.send('ENQUEUE GRAYSCALE', source, 'alice').decode()
            before = until(lambda: server.status(job), lambda s: 0 < s['tile_complete'] < s['tile_total'])
        finally:
            server.close()  # kills actual server while incomplete
        backup_image(original / 'disk.img', root / 'snapshot')
        assert verify_backup(root / 'snapshot')['verified']
        restored = root / 'restored'
        restored.mkdir()
        restore_image(root / 'snapshot', restored / 'disk.img')
        assert (original / 'disk.img').read_bytes() == (restored / 'disk.img').read_bytes()
        server = Server(executable, restored, 0)
        try:
            status = until(lambda: server.status(job), lambda s: s['state'] in ('complete', 'failed'))
            assert status['state'] == 'complete', status
            assert server.send('GET ' + job, user='alice') == serial_reference(source, 'grayscale')
            old = {e['tile_id'] for e in before['events'] if e['event'] == 'tile_committed'}
            commits = [e for e in status['events'] if e['event'] == 'tile_committed']
            assert len(commits) == len({e['tile_id'] for e in commits}) == status['tile_total']
            assert old.issubset({e['tile_id'] for e in commits})
            stats = json.loads(server.send('EXTENSIONS'))
            assert stats['recovery'] and stats['cache']['hits'] > 0, stats
        finally:
            server.close()
    print('PASS combined: cached real job, crash, full backup, verify, restore, resume same ID, unique commits, exact pixels')


if __name__ == '__main__':
    run(sys.argv[1])
