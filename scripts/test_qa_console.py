"""New product console fixed registration, identity and local-boundary regression."""
import json,socket,time,uuid,urllib.request,urllib.error,sqlite3
from pathlib import Path
import pytest
from qa_console import serve, Console, fixed_preset, sha
from agent_reliability_poc.p3_workbench import QueueConflict

OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def request(base,path,data=None,headers=None):
    h={'Content-Type':'application/json'};h.update(headers or {})
    raw=None if data is None else data if isinstance(data,bytes) else json.dumps(data).encode()
    r=urllib.request.Request(base+path,data=raw,headers=h)
    try:
        with OPENER.open(r,timeout=10) as res:return res.status,res.read()
    except urllib.error.HTTPError as e:return e.code,e.read()
def json_req(base,path,data=None):
    code,raw=request(base,path,data);return code,json.loads(raw)
def wait(base,v):
    for _ in range(160):
        if v['state'] not in ('QUEUED','RUNNING'):return v
        time.sleep(.4);code,v=json_req(base,'/api/runs/'+v['kind']+'/'+v['id']);assert code==200
    pytest.fail('run did not reach terminal')
def test_namespace_rejects_existing_directory(tmp_path):
    (tmp_path/'unrelated').write_text('frozen')
    with pytest.raises(ValueError):Console(tmp_path)
def test_fixed_presets_types():
    assert fixed_preset('reservation_v1','normal')['quantity']==3
    for x,y in [(True,1),(8,True),(0,1),(8,9),(9,3),(8,-1),('8',3),(8,3.0)]:
        with pytest.raises(ValueError):fixed_preset('reservation_v1','normal',x,y)
def test_local_request_boundary_and_no_effect(tmp_path):
    with serve(tmp_path) as (base,c):
        code,cat=json_req(base,'/api/catalog');assert code==200;assert cat['targets'][2]['available'] is False
        b={'request_id':uuid.uuid4().hex,'target':'reservation_v1','preset':'normal'}
        for path,headers,expected in [('/api/run',{'Host':'external.invalid'},403),('/api/run',{'Origin':'http://external.invalid'},403),('/api/run',{'Content-Type':'text/plain'},415),('/wrong',{},404)]:
            # Header-only early rejection; Windows may reset if an unread body is present.
            from urllib.parse import urlsplit
            port=urlsplit(base).port
            with socket.create_connection(('127.0.0.1',port)) as s:
                req={'Host':f'127.0.0.1:{port}','Content-Type':'application/json','Content-Length':'1','Connection':'close'};req.update(headers)
                s.sendall(('POST '+path+' HTTP/1.1\r\n'+''.join(f'{k}: {v}\r\n' for k,v in req.items())+'\r\n').encode());assert int(s.recv(1024).split()[1])==expected
        for bad in [dict(b,url='http://127.0.0.1'),dict(b,target='http://127.0.0.1'),dict(b,preset='wrong'),dict(b,limit=True,quantity=1),dict(b,limit=None,quantity=None),dict(b,target='policy',preset='missing-year'),dict(b,request_id='personal-data')]:
            assert json_req(base,'/api/run',bad)[0]==400
        assert request(base,'/api/run',b'{"request_id":"a","request_id":"b"}')[0]==400
        assert request(base,'/api/run',b'['*1200+b']'*1200)[0]==400
        assert json_req(base,'/api/runs/registered/'+'a'*32)[0]==404
        assert request(base,'/api/history',headers={'Host':'external.invalid'})[0]==403
        assert json_req(base,'/api/history')[1]['runs']==[]
        # Unavailable target had a request binding but no started job or effect.
        assert c.registered.list()==[] and c.policy.list()==[]
def test_real_duplicate_identity_and_history(tmp_path):
    with serve(tmp_path) as (base,c):
        rid=uuid.uuid4().hex;b={'request_id':rid,'target':'reservation_v1','preset':'normal'}
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as ex:
            responses=list(ex.map(lambda _:json_req(base,'/api/run',b),range(4)))
        assert all(code==202 for code,v in responses);assert len({v['id'] for code,v in responses})==1
        assert json_req(base,'/api/run',dict(b,target='order_inventory_v1'))[0]==409
        v=wait(base,responses[0][1]);assert v['state']=='SUCCEEDED' and v['comparison'][0]['actual']==3
        path='/api/runs/registered/'+v['id'];code,raw=request(base,path+'/export');assert code==200 and sha(raw)==v['export']['sha256']
        assert len(json_req(base,'/api/history')[1]['runs'])==1
        code,child=json_req(base,'/api/replay',{'request_id':uuid.uuid4().hex,'kind':'registered','id':v['id']});assert code==202 and child['parent_id']==v['id'] and child['id']!=v['id']
        assert wait(base,child)['state']=='SUCCEEDED';assert len(json_req(base,'/api/history')[1]['runs'])==2
    with serve(tmp_path) as (base,c):
        assert len(json_req(base,'/api/history')[1]['runs'])==2
        assert request(base,path+'/export')[1]==raw
def test_unavailable_study_is_not_faked(tmp_path):
    with serve(tmp_path) as (base,_):
        assert json_req(base,'/api/catalog')[1]['study_available'] is False
        assert json_req(base,'/api/study')[0]==404
        assert json_req(base,'/study')[0]==404

def test_directory_lifecycle_real_processes(tmp_path):
    import subprocess,sys,hashlib
    from qa_console import ROOT
    command="""import sys;sys.path.insert(0,'scripts');from qa_console import serve
with serve(sys.argv[1]) as (base,_):
 print(base,flush=True)
 input()"""
    def start(path):
        return subprocess.Popen([sys.executable,'-B','-c',command,str(path)],cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    def ready(proc):
        url=proc.stdout.readline().strip()
        assert url.startswith('http://127.0.0.1:')
        assert json_req(url,'/health')[0]==200
        return url
    def finish(proc):
        if proc.poll() is None:
            proc.stdin.write('stop\n');proc.stdin.flush()
            assert proc.wait(timeout=20)==0
    def snapshot(root):
        return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file() and p.name.endswith(('.db','.sqlite3','-wal','-shm'))}
    one=tmp_path/'one';two=tmp_path/'two';a=start(one);b=None;other=None;recover=None
    try:
        url=ready(a);before=snapshot(one);assert before
        b=start(one);out,err=b.communicate(timeout=15)
        assert b.returncode!=0 and 'console directory already owned' in err and 'http://127.0.0.1:' not in out
        assert snapshot(one)==before and json_req(url,'/health')[0]==200
        other=start(two);other_url=ready(other);assert other_url!=url
        finish(a);finish(other)
        recover=start(one);ready(recover)
        # Forced exit is restricted to our own test child; OS lock must release.
        recover.terminate();recover.wait(timeout=15);recover=start(one);ready(recover);finish(recover)
    finally:
        for proc in (a,b,other,recover):
            if proc is not None and proc.poll() is None:
                proc.terminate();proc.wait(timeout=15)

@pytest.mark.parametrize("finish_body",[True,False])
def test_shutdown_drains_http_before_directory_release(tmp_path,finish_body):
    import queue,threading
    from urllib.parse import urlsplit
    ready=queue.Queue();leave=threading.Event();finished=threading.Event()
    def owner():
        try:
            with serve(tmp_path) as (base,_):
                ready.put(base);leave.wait(timeout=15)
        finally:finished.set()
    t=threading.Thread(target=owner);t.start();base=ready.get(timeout=10);port=urlsplit(base).port
    try:
        body=json.dumps({'request_id':uuid.uuid4().hex,'target':'reservation_v1','preset':'normal'}).encode()
        with socket.create_connection(('127.0.0.1',port),timeout=5) as client:
            headers=f'POST /api/run HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n'.encode()
            client.sendall(headers+body[:1]);time.sleep(.15);leave.set();time.sleep(.25)
            assert not finished.is_set()
            with pytest.raises(RuntimeError,match='console directory already owned'):Console(tmp_path)
            if finish_body:client.sendall(body[1:])
            response=client.recv(1024);assert int(response.split()[1])==(503 if finish_body else 400)
        t.join(timeout=10);assert finished.is_set()
        with serve(tmp_path) as (base,c):
            assert json_req(base,'/api/history')[1]['runs']==[]
            with sqlite3.connect(c.bind_db) as db:assert db.execute('select count(*) from binding').fetchone()[0]==0
    finally:leave.set();t.join(timeout=10)
