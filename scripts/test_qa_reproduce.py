"""Actual source/destination reproduction and controlled partial submission regressions."""
import hashlib,json,uuid,time,sqlite3,socket,shutil
from pathlib import Path
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import pytest
from qa_console import serve
from qa_compare import build_pair,verify_pair,canonical,digest
from qa_reproduce import preview,ReproductionError
from test_qa_console import request,json_req
from test_qa_compare import run_registered,fetch_pair,compare_path,policy_unit_side
from agent_reliability_poc.p3_workbench import QueueFull

def payload(raw,receipt):
    return {'pair_utf8':raw.decode('utf8'),'anchors':{'pair_sha256':receipt['sha256'],'left_anchor_sha256':receipt['left_anchor_sha256'],'right_anchor_sha256':receipt['right_anchor_sha256']}}

@pytest.fixture(scope='module')
def source_bundles(tmp_path_factory):
    root=tmp_path_factory.mktemp('actual-source');handoff=tmp_path_factory.mktemp('exported-pairs')
    with serve(root) as (base,c):
        a=run_registered(base,'order_inventory_v1','normal',8,3);b=run_registered(base,'order_inventory_v1','faulty',8,3)
        x=run_registered(base,'order_inventory_v1','normal',7,3);y=run_registered(base,'order_inventory_v1','faulty',7,3)
        repeat=run_registered(base,'order_inventory_v1','normal',8,3)
        result={}
        for name,left,right in [('original',a,b),('different',x,y),('reversed',b,a),('same',a,repeat)]:
            v,raw=fetch_pair(base,left,right);r=v['receipt'];f=handoff/(name+'.json');f.write_bytes(raw);receipt=handoff/(name+'-receipt.json');receipt.write_text(json.dumps(r),encoding='utf8')
            result[name]={'pair':f,'receipt':receipt,'data':payload(raw,r),'source_ids':(left['id'],right['id'])}
        assert len(c.history())==5
    return result

def wait_repro(base,id):
    for _ in range(220):
        code,v=json_req(base,'/api/reproduce/'+id);assert code==200
        if v['state'] not in ('RUNNING',):return v
        time.sleep(.35)
    pytest.fail('reproduction did not reach terminal')

def rows(path,sql):
    with closing(sqlite3.connect(path)) as db:return db.execute(sql).fetchall()

def count(c):
    return (len(rows(c.bind_db,'select id from binding')),len(rows(c.registered.db,'select id from job')),len(rows(c.reproduction.path,'select id from reproduction')))

def test_actual_cross_workspace_import_preview_start_concurrent_and_restart(tmp_path,source_bundles):
    src=source_bundles['original'];root=tmp_path/'destination';files=tmp_path/'handoff';files.mkdir()
    pf=files/'pair.json';rf=files/'separate-receipt.json';shutil.copyfile(src['pair'],pf);shutil.copyfile(src['receipt'],rf)
    original=src['pair'].read_bytes();receipt=json.loads(rf.read_bytes());data=payload(pf.read_bytes(),receipt);ident=uuid.uuid4().hex
    with serve(root) as (base,c):
        before=count(c);code,p=json_req(base,'/api/reproduce/preview',data);assert code==200 and p['preview_only'] and p['recipe']['target']=='order_inventory_v1'
        assert p['recipe']['limit']==8 and p['recipe']['quantity']==3 and count(c)==before==(0,0,0)
        assert json_req(base,'/api/reproduce/history')[1]=={'reproductions':[]}
        with ThreadPoolExecutor(max_workers=3) as ex:result=list(ex.map(lambda _:json_req(base,'/api/reproduce/start',dict(data,request_id=ident)),range(3)))
        assert all(code==202 for code,v in result)
        assert len({(v['left']['id'],v['right']['id']) for _,v in result})==1
        v=wait_repro(base,ident);assert v['state']=='MATCHED' and v['matches'] is True and count(c)==(3,2,1)
        new=(v['left']['id'],v['right']['id']);assert len(set(new+src['source_ids']))==4
        assert [(f['left'],f['right']) for f in v['fresh']['fields']]==[(3,6),(5,2),(True,False),(1,2),(21,42)]
        assert v['fresh']['right_fingerprints']==['order:retry-idempotency-violation|checkout']
        left,right=(c.get('registered',i) for i in new);p,raw=fetch_pair(base,left,right)
        assert p['comparison']['left']['record_id']==new[0] and p['comparison']['right']['record_id']==new[1]
        stored=rows(c.reproduction.path,'select recipe_json,left_request,right_request,left_job,right_job from reproduction')[0]
        assert 'package_utf8' not in stored[0] and 'pair_utf8' not in stored[0] and str(src['pair']) not in stored[0]
        assert stored[3:]==new and stored[1]!=stored[2]
        assert c.binding(ident)=={'kind':'reproduction','recipe_sha256':v['recipe_sha256'],'left_request':stored[1],'right_request':stored[2]}
        assert json_req(base,'/api/run',{'request_id':ident,'target':'order_inventory_v1','preset':'normal','limit':8,'quantity':3})[0]==409
        assert json_req(base,'/api/reproduce/start',dict(data,request_id=stored[1]))[0]==409
        code,v2=json_req(base,'/api/reproduce/start',dict(source_bundles['different']['data'],request_id=ident));assert code==409 and v2['error']=='identity_conflict' and count(c)==(3,2,1)
    assert src['pair'].read_bytes()==original
    with serve(root) as (base,c):
        code,v=json_req(base,'/api/reproduce/'+ident);assert code==200 and v['state']=='MATCHED'
        assert (v['left']['id'],v['right']['id'])==new and count(c)==(3,2,1)
        assert len(json_req(base,'/api/reproduce/history')[1]['reproductions'])==1
        code,resumed=json_req(base,'/api/reproduce/resume',{'request_id':ident});assert code==202 and resumed['state']=='MATCHED' and count(c)==(3,2,1)

def test_partial_queue_full_actual_first_job_resume_after_restart(tmp_path,source_bundles,monkeypatch):
    root=tmp_path/'dest';data=dict(source_bundles['original']['data'],request_id=uuid.uuid4().hex);ident=data['request_id']
    with serve(root) as (base,c):
        real=c.submit;calls=[]
        def bounded(item):
            calls.append(item['preset'])
            if len(calls)==2:raise QueueFull()  # controlled queue-full boundary; first job actually accepted
            return real(item)
        monkeypatch.setattr(c,'submit',bounded)
        code,v=json_req(base,'/api/reproduce/start',data);assert code==202 and v['state']=='PARTIAL' and v['failure']=='queue_full' and v['retryable']
        assert v['left'] is not None and v['right'] is None and len(rows(c.registered.db,'select id from job'))==1
        first=v['left']['id'];assert calls==['normal','faulty']
    with serve(root) as (base,c):
        code,v=json_req(base,'/api/reproduce/'+ident);assert code==200 and v['state']=='PARTIAL' and v['left']['id']==first and v['right'] is None
        # No automatic submission on boot; only this explicit user-equivalent resume accepts the remaining side.
        assert len(rows(c.registered.db,'select id from job'))==1
        with ThreadPoolExecutor(max_workers=2) as ex:values=list(ex.map(lambda _:json_req(base,'/api/reproduce/resume',{'request_id':ident}),range(2)))
        assert all(code==202 for code,v in values);assert len({v['right']['id'] for _,v in values})==1
        v=wait_repro(base,ident);assert v['state']=='MATCHED' and v['left']['id']==first and count(c)==(3,2,1)

def test_accepted_before_mapping_recovery_no_duplicate(tmp_path,source_bundles,monkeypatch):
    root=tmp_path/'dest';data=dict(source_bundles['original']['data'],request_id=uuid.uuid4().hex);ident=data['request_id']
    with serve(root) as (base,c):
        real=c.reproduction._set_job;fail=[True]
        def lose(row,side,job):
            if fail[0]:
                fail[0]=False
                raise OSError('controlled failure after real queue acceptance before mapping persistence')
            return real(row,side,job)
        monkeypatch.setattr(c.reproduction,'_set_job',lose)
        code,v=json_req(base,'/api/reproduce/start',data);assert code==202 and v['state']=='PARTIAL' and v['failure']=='submission_error'
        assert v['left']['id'] and v['right'] is None
        first=v['left']['id']
        assert rows(c.reproduction.path,'select left_job,right_job from reproduction')==[(None,None)]
        assert len(rows(c.registered.db,'select id from job'))==1
    with serve(root) as (base,c):
        assert json_req(base,'/api/reproduce/'+ident)[1]['left']['id']==first
        code,v=json_req(base,'/api/reproduce/resume',{'request_id':ident});assert code==202
        v=wait_repro(base,ident);assert v['state']=='MATCHED' and v['left']['id']==first and count(c)==(3,2,1)
        assert rows(c.reproduction.path,'select left_job,right_job from reproduction')[0]==(first,v['right']['id'])

def test_strict_import_refusals_and_no_records(tmp_path,source_bundles):
    orig=source_bundles['original']['data'];root=tmp_path/'dest'
    with serve(root) as (base,c):
        variants=[dict(orig,raw_path='C:/forbidden'),dict(orig,command='echo forbidden'),dict(orig,anchors=dict(orig['anchors'],left_anchor_sha256='0'*64)),
                  {'pair_utf8':source_bundles['different']['data']['pair_utf8'],'anchors':orig['anchors']},source_bundles['reversed']['data'],source_bundles['same']['data'],
                  dict(orig,pair_utf8='x'*262145),dict(orig,pair_utf8='{"schema":"unknown"}')]
        p=json.loads(orig['pair_utf8']);p['comparison']['fields'][0]['right']=3;raw=canonical(p)+b'\n';variants.append({'pair_utf8':raw.decode(),'anchors':dict(orig['anchors'],pair_sha256=digest(raw))})
        # A synthetically constructed valid policy proof is expressly out of import scope.
        raw,_,r=build_pair(policy_unit_side('missing-year'),policy_unit_side('missing-year'));variants.append(payload(raw,r))
        for bad in variants:
            for path,body in [('/api/reproduce/preview',bad),('/api/reproduce/start',dict(bad,request_id=uuid.uuid4().hex))]:
                code,v=json_req(base,path,body);assert code==422,(path,code,v)
        assert request(base,'/api/reproduce/preview',b'{"a":1,"a":2}')[0]==400
        assert request(base,'/api/reproduce/preview',b'['*1200+b']'*1200)[0]==400
        assert json_req(base,'/api/reproduce/resume',{'request_id':'0'*32})[0]==422
        assert json_req(base,'/api/reproduce/'+'0'*32)[0]==404
        assert request(base,'/api/reproduce/history',headers={'Host':'external.invalid'})[0]==403
        from urllib.parse import urlsplit
        port=urlsplit(base).port
        for path,headers,status in [('/api/reproduce/preview',{'Content-Length':'524289'},400),('/api/run',{'Content-Length':'4097'},400),('/api/reproduce/start',{'Origin':'http://external.invalid'},403),('/api/reproduce/preview',{'Host':'external.invalid'},403),('/api/reproduce/start',{'Content-Type':'text/plain'},415)]:
            with socket.create_connection(('127.0.0.1',port),timeout=5) as sock:
                h={'Host':f'127.0.0.1:{port}','Content-Type':'application/json','Content-Length':'1','Connection':'close'};h.update(headers)
                sock.sendall(('POST '+path+' HTTP/1.1\r\n'+''.join(f'{k}: {v}\r\n' for k,v in h.items())+'\r\n').encode())
                assert int(sock.recv(1024).split()[1])==status
        assert count(c)==(0,0,0)

def test_corrupt_stored_recipe_is_never_reexecuted(tmp_path,source_bundles):
    root=tmp_path/'dest';data=dict(source_bundles['original']['data'],request_id=uuid.uuid4().hex);ident=data['request_id']
    with serve(root) as (base,c):
        code,v=json_req(base,'/api/reproduce/start',data);assert code==202
        v=wait_repro(base,ident);assert v['state']=='MATCHED'
        original=rows(c.reproduction.path,'select recipe_json,recipe_sha256 from reproduction')[0]
        different=preview(source_bundles['different']['data'])['recipe'];changed=canonical(different).decode('ascii');assert changed!=original[0]
        try:
            with closing(sqlite3.connect(c.reproduction.path)) as db:
                with db:db.execute('update reproduction set recipe_json=?,recipe_sha256=? where id=?',(changed,digest(changed.encode()),ident))
            assert json_req(base,'/api/reproduce/'+ident)[0]==422
            assert json_req(base,'/api/reproduce/resume',{'request_id':ident})[0]==422
            assert count(c)==(3,2,1)
            assert json_req(base,'/api/reproduce/history')[1]['reproductions']==[{'id':ident,'corrupt':True}]
        finally:
            with closing(sqlite3.connect(c.reproduction.path)) as db:
                with db:db.execute('update reproduction set recipe_json=?,recipe_sha256=? where id=?',(*original,ident))
        assert json_req(base,'/api/reproduce/'+ident)[1]['state']=='MATCHED'

def test_independent_binding_crash_before_group_insert(tmp_path,source_bundles):
    root=tmp_path/'dest';data=dict(source_bundles['original']['data'],request_id=uuid.uuid4().hex);ident=data['request_id']
    sha=preview(source_bundles['original']['data'])['recipe_sha256'];left,right=uuid.uuid4().hex,uuid.uuid4().hex
    with serve(root) as (base,c):
        # Controlled interruption exactly after independent binding commit, before group insert or queue submission.
        c.bind(ident,{'kind':'reproduction','recipe_sha256':sha,'left_request':left,'right_request':right})
        assert count(c)==(1,0,0)
    with serve(root) as (base,c):
        code,v=json_req(base,'/api/reproduce/start',data);assert code==202
        v=wait_repro(base,ident);assert v['state']=='MATCHED' and count(c)==(3,2,1)
        assert rows(c.reproduction.path,'select left_request,right_request from reproduction')==[(left,right)]
