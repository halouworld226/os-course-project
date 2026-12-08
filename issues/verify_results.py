"""Check published result checksums and recompute the statistics used in READMEs."""
import gzip
import hashlib
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


for part in ['aging','cache']:
    folder = ROOT/part/'results'
    for name,digest in read(folder/'sha256.json').items():
        assert hashlib.sha256((folder/name).read_bytes()).hexdigest()==digest, name

folder = ROOT/'aging/results'
raw = gzip.decompress((folder/'raw.json.gz').read_bytes())
assert hashlib.sha256(raw).hexdigest()==read(folder/'provenance.json')['original_raw_sha256']
aging = json.loads(raw)
assert aging['result']=='passed' and len(aging['runs'])==12
assert all(r['pixels_verified'] for r in aging['runs'])
assert sum(len(r['jobs']) for r in aging['runs'])==60
assert read(folder/'summary.json')==aging['summary']
for row in aging['summary']:
    group=[r for r in aging['runs'] if (r['scenario'],r['policy'])==(row['scenario'],row['policy'])]
    assert len(group)==3
    for key,value in row.items():
        if key.startswith('mean_'):
            assert abs(value-statistics.mean(r[key[5:]] for r in group))<1e-8
        if key.startswith('stdev_'):
            assert abs(value-statistics.stdev(r[key[6:]] for r in group))<1e-8

signatures={}
for name,processes,drops in [('page-cache',135,13554),('capacity64',27,117)]:
    folder=ROOT/'cache/results'/name
    metadata=read(folder/'metadata.json')
    rows=[json.loads(line) for line in (folder/'raw.jsonl').read_text().splitlines()]
    assert metadata['all_bytes_verified'] and metadata['successful_processes']==processes
    assert len(rows)==2*processes and sum(r['drop_calls'] for r in rows)==drops
    for row in rows:
        assert row['byte_equality_verified']
        assert row['files']==signatures.setdefault(row['scenario'],row['files'])
        if row['page_cache_mode']=='cold_each_read':
            assert row['resident_pages_before_read_max']==row['resident_pages_before_read_min']==0
        if row['capacity_blocks']==16384 and row['phase']=='repeated_read':
            assert row['hits']==55368 and row['misses']==row['evictions']==row['linux_read_bytes']==0
    for row in read(folder/'summary.json'):
        group=[r for r in rows if all(r[k]==row[k] for k in ['scenario','phase','capacity_blocks','page_cache_mode'])]
        assert len(group)==3 and row['median_ms']==statistics.median(r['elapsed_ms'] for r in group)
        assert row['min_ms']==min(r['elapsed_ms'] for r in group) and row['max_ms']==max(r['elapsed_ms'] for r in group)
        for key,value in row.items():
            if key.startswith('median_') and key!='median_ms':
                assert value==statistics.median(r[key[7:]] for r in group)
print('PASS: checksums, 12 aging runs / 60 images, 162 cache processes / 13671 verified drops, all published statistics')
