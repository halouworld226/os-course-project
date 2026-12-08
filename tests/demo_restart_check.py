"""Incomplete demo clients can be abandoned without interrupting admitted work."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession
from demo import ProcessDemo
from web import WebApp, ppm_to_bmp

def run(server):
    with tempfile.TemporaryDirectory() as directory, LocalSession(server, directory) as session:
        app = WebApp(session.request, directory, serialize_backend=False)
        app.demo = ProcessDemo(server, directory, ppm_to_bmp, sender=app.send)
        app.sessions.update(admin='admin', user='alice')
        admin = {'Cookie':'os_session=admin'}
        images = [b'P6\n129 129\n255\n' + bytes((30+i,80,140))*(129*129) for i in range(4)]
        payload = {'operation':'invert','images':[base64.b64encode(i).decode() for i in images]}
        def call(method, path, data=None, headers=admin):
            code, _, body = app.dispatch(method,path,headers,json.dumps(data).encode() if data is not None else b'')
            return code,json.loads(body)
        def wait_finished():
            end=time.monotonic()+15
            while True:
                snapshot=call('GET','/api/demo')[1]
                if snapshot['state']!='running':return snapshot
                assert time.monotonic()<end
                time.sleep(.02)
        try:
            app.send('DELAY 200')
            code,first=call('POST','/api/demo/start',payload)
            assert code==202
            assert first['state']=='waiting', first
            token=call('POST',f'/api/demo/client-login?slot=0&run={first["run_id"]}',{'username':'alice','password':'demo123'}, {})[1]['token']
            client={'X-Demo-Token':token}
            assert app.dispatch('POST','/api/demo/submit',client,images[0])[0]==202
            job_id=app.demo.jobs[0]['id']
            assert call('POST','/api/demo/reset',{'run_id':first['run_id']})[0]==409
            final=wait_finished()
            assert final['state']=='waiting' and final['can_reset']
            assert final['jobs'][0]['status']['state']=='complete'
            assert call('POST','/api/demo/start',payload)[0]==409
            assert call('POST','/api/demo/reset',{}, {'Cookie':'os_session=user'})[0]==403
            assert call('POST','/api/demo/reset',{'run_id':'stale'})[0]==409
            assert call('POST','/api/demo/reset',{'run_id':first['run_id']})[0]==200
            assert app.send('GET '+job_id).startswith(b'P6')
            assert call('GET','/api/me',headers=client)[0]==401
            for _ in range(2):
                code,started=call('POST','/api/demo/start',payload)
                assert code==202 and started['run_id']!=first['run_id']
                try:
                    app.demo.submit(0,images[0],run_id=first['run_id'])
                    raise AssertionError('stale run submitted into new run')
                except ValueError:pass
                for index,image in enumerate(images):app.demo.submit(index,image,run_id=started['run_id'])
                finished=wait_finished()
                assert finished['state']=='complete'
                assert all(j['verification']['passed'] for j in finished['jobs'])
            print('PASS: partial round reset, busy protection, owner/run isolation, preserved results and two complete rounds')
        finally:app.close()

if __name__=='__main__':run(sys.argv[1])
