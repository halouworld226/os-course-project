"""Terminal demo diagnostics remain readable after the server evicts history."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo import ProcessDemo
from web import ppm_to_bmp

def run():
    images=[b'P6\n257 129\n255\n'+bytes((20+i,)*3)*(257*129) for i in range(4)]
    phase='running'
    queries=[]
    admitted=0
    def sender(command,payload=None,user='admin'):
        nonlocal admitted
        if command=='QUEUES':return b'{"workers":[],"slots":[],"high_queue":[],"normal_queue":[]}'
        if command.startswith('ENQUEUE '):
            admitted+=1
            return str(admitted).encode()
        if command.startswith('STATUS '):
            index=int(command[7:])-1
            queries.append((phase,index))
            if phase=='evicted':raise ValueError('request failed; see server log')
            state='running' if phase=='running' else ('cancelled','failed','complete','cancelled')[index]
            return json.dumps({'job_id':str(index+1),'state':state,'events':[], 'tile_total':0}).encode()
        if command.startswith('GET '):return images[int(command[4:])-1]
        raise AssertionError(command)
    with tempfile.TemporaryDirectory() as directory:
        demo=ProcessDemo('unused',directory,ppm_to_bmp,sender=sender)
        try:
            demo.start(images,'grayscale')
            for index,image in enumerate(images):demo.submit(index,image)
            assert all(j['status']['state']=='running' for j in demo.snapshot()['jobs'])
            phase='terminal'
            final=demo.snapshot()
            assert [j['status']['state'] for j in final['jobs']]==['cancelled','failed','complete','cancelled']
            assert final['jobs'][2]['verification']['passed']
            phase='evicted'
            assert demo.snapshot()==final
            assert len(queries)==8,queries
            restarted=demo.start(images,'grayscale')
            assert len(restarted['jobs'])==4 and all(j['status'] is None for j in restarted['jobs'])
            assert len(queries)==8
        finally:demo.close()
    print('PASS: live status refresh, immutable terminal cache, diagnostics eviction and new demo run')
if __name__=='__main__':run()
