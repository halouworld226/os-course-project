"""Shared provenance and report guards for the local experiment evidence."""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def source_hashes():
    paths = [p for folder in ['src', 'extensions'] for p in (ROOT / folder).rglob('*')
             if p.suffix in ('.cpp', '.hpp')]
    paths.append(ROOT / 'extensions/tools/build.py')
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths)}


def check_provenance(measured, head, binary_hash, sources):
    if (measured['source_head'] != head or measured['server_sha256'] != binary_hash
            or measured['source_sha256'] != sources):
        raise ValueError('Measurement does not match the verified source/build')


def check_configuration(settings):
    if (settings.get('policy') != 'aging' or settings.get('aging_ms') != 1000
            or settings.get('recovery') is not True or settings.get('cache', {}).get('capacity') != 4096):
        raise ValueError(f'Deployment configuration mismatch: {settings}')


def window_counts(runs, policy):
    group = sorted((r for r in runs if r['scenario'] == 'backlog' and r['policy'] == policy),
                   key=lambda r: r['repeat'])
    return '、'.join(f"{r['low_dispatches_in_window']}/4" for r in group)
