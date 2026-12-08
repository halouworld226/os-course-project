"""Shared demo service, validated settings, priority admission and token isolation."""
import base64, json, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession
from web import WebApp, ppm_to_bmp
from demo import ProcessDemo

def run(server):
    with tempfile.TemporaryDirectory() as directory, LocalSession(server, directory) as session:
        app = WebApp(session.request, directory, serialize_backend=False)
        app.demo = ProcessDemo(server, directory, ppm_to_bmp, sender=app.send)
        app.sessions['admin'] = 'admin'
        admin = {'Cookie':'os_session=admin'}
        def call(method, path, data=None, headers=admin):
            code, _, body = app.dispatch(method, path, headers, json.dumps(data).encode() if data is not None else b'')
            return code, json.loads(body)
        try:
            for data in ([], None, {'images':None}, {'images':{}}, {'images':[1,2,3,4]}, {'operation':[], 'images':[]}):
                assert call('POST','/api/demo/start',data)[0] in (400,409)
            for value in (-1, 2001, True, '350', None, 1.5):
                assert call('POST','/api/demo/settings',{'delay_ms':value})[0] == 400
            assert call('POST','/api/demo/settings',{'delay_ms':50}) == (200,{'delay_ms':50})
            assert call('GET','/api/demo/settings') == (200,{'delay_ms':50})
            images = [b'P6\n257 129\n255\n' + bytes((19+i,87,201))*(257*129) for i in range(4)]
            code, started = call('POST','/api/demo/start',{'operation':'grayscale','images':[base64.b64encode(i).decode() for i in images]})
            assert code == 202, started
            assert app.demo.process is None
            clients=[]
            for i,name in enumerate(('alice','bob','alice','bob')):
                code,login=call('POST',f'/api/demo/client-login?slot={i}&run={started["run_id"]}',{'username':name,'password':'demo123'}, {})
                assert code==200
                headers={'X-Demo-Token':login['token']};clients.append(headers)
                assert app.dispatch('POST','/api/demo/submit',headers,images[i])[0]==202
            active=json.loads(app.send('ACTIVE'))['jobs']
            assert any(j['job_id']==app.demo.jobs[0]['id'] for j in active)
            assert call('GET','/api/jobs',headers=clients[0])[1]['jobs'][0]['ticket']=='demo-0'
            assert len(call('GET','/api/jobs',headers=clients[0])[1]['jobs'])==1
            deadline=time.monotonic()+20
            while app.demo.snapshot()['state']!='complete':
                assert time.monotonic()<deadline
                time.sleep(.05)
            assert all(j['verification']['passed'] for j in app.demo.snapshot()['jobs'])
            for record in app.demo.snapshot()['jobs']:
                events = record['status']['events']
                first = next(e for e in events if e['event'] == 'tile_dispatched')
                committed = next(e for e in events if e['event'] == 'tile_committed' and e['tile_id'] == first['tile_id'])
                assert committed['timestamp_ms'] - first['timestamp_ms'] >= 40
            assert call('GET','/api/jobs',headers=clients[0])[1]['jobs'][0]['ticket']=='demo-0'
            assert len(call('GET','/api/jobs',headers=clients[0])[1]['jobs'])==1
            try:
                session.request('AUTH alice demo123\nDELAY 100')
                raise AssertionError('non-admin changed delay')
            except ValueError: pass
            listed=json.loads(app.send('LIST'))['jobs']
            assert all(any(j['job_id']==r['id'] for j in listed) for r in app.demo.jobs)
            code, _, submitted = app.dispatch('POST', '/api/jobs?operation=invert', clients[0], images[0])
            assert code == 202
            manual = json.loads(submitted)['ticket']
            deadline=time.monotonic()+10
            while app.jobs[manual]['state'] != 'complete':
                assert time.monotonic()<deadline
                time.sleep(.02)
            visible=call('GET','/api/jobs',headers=clients[0])[1]['jobs']
            assert {job['ticket'] for job in visible} == {'demo-0', manual}
            assert len(call('GET','/api/jobs',headers=clients[2])[1]['jobs']) == 1
            code,result=call('POST','/api/demo/scenario',{'kind':'priority'})
            assert code==202,result
            assert len(result['tickets'])==2
            deadline=time.monotonic()+45
            while not all(app.jobs[t]['state']=='complete' for t in result['tickets']):
                assert time.monotonic()<deadline,[app.jobs[t] for t in result['tickets']]
                time.sleep(.05)
            normal,high=[app.jobs[t]['status'] for t in result['tickets']]
            events=normal['events']+high['events']
            assert any(e['event']=='tile_dispatched' for e in high['events'])
            high_first=min(e['timestamp_ms'] for e in high['events'] if e['event']=='tile_dispatched')
            normal_late=[e for e in normal['events'] if e['event']=='tile_dispatched' and e['timestamp_ms']>high_first]
            assert normal_late
            assert normal['state']==high['state']=='complete'
            deadline=time.monotonic()+3
            while not all(app.jobs[t].get('verification') for t in result['tickets']):
                assert time.monotonic()<deadline
                time.sleep(.02)
            assert all(app.jobs[t]['verification']['passed'] for t in result['tickets'])
            print('PASS shared demo backend, strict settings validation, isolation, exact pixels and priority scenario')
        finally: app.close()
if __name__=='__main__':run(sys.argv[1])
