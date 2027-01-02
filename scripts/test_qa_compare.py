"""Paired comparison regression. Registered cases actually run; policy pure unit cases are explicitly synthetic."""
import hashlib,json,uuid,time,sqlite3,socket
from pathlib import Path
from contextlib import closing
import pytest
from qa_console import serve
from qa_compare import (CompareError, verify_pair, build_pair, canonical, digest,
                        policy_side, verify_side, strict_load, from_console)
from test_qa_console import request,json_req,wait
from policy_real_acceptance import config, canonical as policy_canonical
from agent_test_replay.http_workbench import _scenario_from_request
from dataclasses import asdict

def run_registered(base,target,preset,limit=8,quantity=3):
    payload={'request_id':uuid.uuid4().hex,'target':target,'preset':preset,'limit':limit,'quantity':quantity}
    code,v=json_req(base,'/api/run',payload);assert code==202
    return wait(base,v)

def compare_path(a,b):return '/api/compare/'+a['kind']+'/'+a['id']+'/'+b['id']

@pytest.fixture(scope='module')
def actual_registered(tmp_path_factory):
    with serve(tmp_path_factory.mktemp('compare-real')) as (base,c):
        a=run_registered(base,'order_inventory_v1','normal')
        b=run_registered(base,'order_inventory_v1','faulty')
        repeat=run_registered(base,'order_inventory_v1','normal')
        changed=run_registered(base,'order_inventory_v1','normal',8,2)
        other=run_registered(base,'reservation_v1','normal')
        yield base,c,a,b,repeat,changed,other

def fetch_pair(base,a,b):
    path=compare_path(a,b);code,result=json_req(base,path);assert code==200
    code,raw=request(base,path+'/export');assert code==200
    p=result['receipt'];assert verify_pair(raw,p['sha256'],p['left_anchor_sha256'],p['right_anchor_sha256'])['verified']
    return result,raw

def test_actual_controlled_order_quantities_and_evidence(actual_registered):
    base,c,a,b,repeat,changed,other=actual_registered
    v,raw=fetch_pair(base,a,b);p=v['comparison'];assert p['mode']=='controlled_fault_contrast'
    fields={x['key']:x for x in p['fields']}
    assert [(fields[k]['left'],fields[k]['right']) for k in ('units','available','reused','orders','ledger')]==[(3,6),(5,2),(True,False),(1,2),(21,42)]
    assert p['left']['state']=='SUCCEEDED' and p['right']['state']=='BLOCKED' and p['status_changed']
    assert p['fingerprints']['added']==['order:retry-idempotency-violation|checkout'] and not p['fingerprints']['removed']
    assert p['left']['trace']['attempts']==p['right']['trace']['attempts']==5
    assert p['left']['trace']['effects']==p['right']['trace']['effects']==1
    original=json.loads(raw)
    assert digest(original['left']['package_utf8'].encode())==a['export']['sha256']
    assert digest(original['right']['package_utf8'].encode())==b['export']['sha256']
    assert a['request_id'].encode() not in raw and b['request_id'].encode() not in raw

def test_actual_same_condition_and_swapped_direction(actual_registered):
    base,c,a,b,repeat,_,_=actual_registered
    v,_=fetch_pair(base,a,repeat);assert v['comparison']['mode']=='same_conditions'
    assert all(x['change']=='same' for x in v['comparison']['fields'])
    swapped,_=fetch_pair(base,b,a);assert swapped['comparison']['fingerprints']['removed']==['order:retry-idempotency-violation|checkout']
    assert swapped['comparison']['fields'][0]['left']==6 and swapped['comparison']['fields'][0]['right']==3

def test_actual_condition_refusals_and_read_only(actual_registered):
    base,c,a,b,repeat,changed,other=actual_registered
    def snap():
        with closing(sqlite3.connect(c.bind_db)) as db:bindings=db.execute('select * from binding order by id').fetchall()
        with closing(sqlite3.connect(c.registered.db)) as db:jobs=db.execute('select * from job order by id').fetchall()
        return bindings,jobs
    prior=snap()
    for x,y,code in [(a,a,'same_run'),(a,changed,'different_condition'),(a,other,'different_target')]:
        for suffix in ('','/export'):
            status,data=json_req(base,compare_path(x,y)+suffix);assert status==422 and data=={'error':code}
    assert json_req(base,'/api/compare/registered/'+a['id']+'/'+('0'*32))[1]['error']=='unavailable'
    assert json_req(base,'/api/compare/unknown/'+a['id']+'/'+b['id'])[0]==404
    assert json_req(base,compare_path(a,b)+'?bad=x')[0]==404
    assert json_req(base,'/api/compare/registered/'+a['id']+'/../export')[0]==404
    assert request(base,compare_path(a,b),headers={'Host':'external.invalid'})[0]==403
    from urllib.parse import urlsplit
    port=urlsplit(base).port
    with socket.create_connection(('127.0.0.1',port)) as sock:
        s=f'POST {compare_path(a,b)} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nContent-Length: 1\r\n\r\n'
        sock.sendall(s.encode());assert int(sock.recv(1024).split()[1])==404
    fetch_pair(base,a,b);fetch_pair(base,a,repeat)
    assert snap()==prior

def test_tamper_rehash_and_older_pair_substitution(actual_registered):
    base,c,a,b,repeat,changed,other=actual_registered;v,raw=fetch_pair(base,a,b);r=v['receipt']
    def verify(data,sha=None,left=None,right=None):
        return verify_pair(data,sha or r['sha256'],left or r['left_anchor_sha256'],right or r['right_anchor_sha256'])
    p=json.loads(raw);p['comparison']['fields'][0]['right']=3;wrong=canonical(p)+b'\n'
    with pytest.raises(CompareError,match='comparison_mismatch'):verify(wrong,digest(wrong))
    p=json.loads(raw);p['left'],p['right']=p['right'],p['left'];wrong=canonical(p)+b'\n'
    with pytest.raises(CompareError,match='external_binding_mismatch'):verify(wrong,digest(wrong))
    _,older=fetch_pair(base,a,repeat)
    with pytest.raises(CompareError,match='external_binding_mismatch'):verify(older,digest(older))
    p=json.loads(raw);p['right']['anchor']['raw_sha256']='0'*64;wrong=canonical(p)+b'\n'
    with pytest.raises(CompareError):verify(wrong,digest(wrong))
    duplicate=raw.replace(b'{"comparison":',b'{"schema":"qa-console-paired-evidence-v1","comparison":',1)
    with pytest.raises(CompareError):verify(duplicate,digest(duplicate))
    with pytest.raises(CompareError):verify(b'['*1300+b']'*1300,'0'*64)

def policy_unit_side(case,wrong=False,actual_override=None,transport=False):
    """Pure contract fixture, not actual application observations; real Edge separately exercises Policy."""
    target,scenario=config(case,12345,wrong);fixed=asdict(_scenario_from_request(target,scenario));rid=str(uuid.uuid4())
    body={}
    for rule in target['constraints']:
        if rule['kind']!='json_equals':continue
        parts=rule['pointer'].split('/')[1:];node=body
        for part in parts[:-1]:node=node.setdefault(part,{})
        node[parts[-1]]=1000.0 if wrong and rule['pointer']=='/historical_amount' else rule['equals']
    if actual_override is not None:body.update(actual_override)
    fps=['policy-field-0|answer'] if wrong else []
    if transport:status='INDETERMINATE';fps=[];body=None
    else:status='VIOLATION' if wrong else 'PASSED'
    raw=policy_canonical({'package_version':1,'scenario':fixed,'expected_status':status,'expected_fingerprint':fps,'source_run_id':rid,'reproduction_command':f'python scripts/replay_policy_export.py replay-{rid}.json --help'})
    record={'run_id':rid,'scenario':fixed,'run':{'events':[{'outcome':'TRANSPORT_ERROR' if transport else '200','details':{'response_body':body}}]}}
    view={'export':{'record_id':rid,'sha256':digest(raw),'case':case,'wrong':wrong,'expected_status':status,'fingerprint':fps}}
    return policy_side(view,raw,record,'a'*64)

def test_policy_projection_fixed_same_case_and_unknown_contract_unit():
    a=policy_unit_side('missing-year');b=policy_unit_side('missing-year')
    raw,p,r=build_pair(a,b);assert p['mode']=='same_conditions' and not p['uncertain']
    assert verify_pair(raw,r['sha256'],r['left_anchor_sha256'],r['right_anchor_sha256'])['target']=='policy'
    c=policy_unit_side('missing-year',transport=True);raw,p,r=build_pair(a,c)
    assert p['uncertain'] and all(x['change']=='unknown' for x in p['fields']) and not p['fingerprints']['comparable'] and not p['fingerprints']['added'] and not p['fingerprints']['removed']
    assert verify_pair(raw,r['sha256'],r['left_anchor_sha256'],r['right_anchor_sha256'])['verified']
    fault=policy_unit_side('historical-amount',True);lost=policy_unit_side('historical-amount',True,transport=True);_,p,_=build_pair(fault,lost);assert p['fingerprints']['left']==['policy-field-0|answer'] and not p['fingerprints']['comparable'] and p['fingerprints']['removed']==[]
    for x,y in [(a,policy_unit_side('historical-procedure')),(policy_unit_side('historical-amount'),policy_unit_side('historical-amount',True))]:
        with pytest.raises(CompareError,match='different_condition'):build_pair(x,y)

def test_policy_projection_strict_types_and_privacy_unit():
    # Python false==0 must not promote a changed field. No arbitrary response text is exported.
    with pytest.raises(CompareError,match='policy_projection_mismatch'):
        verify_side(policy_unit_side('historical-amount',actual_override={'historical_amount':True}))
    with pytest.raises(CompareError,match='unsupported_projection'):
        policy_unit_side('missing-year',actual_override={'status':'PRIVATE-ARBITRARY-RESPONSE'})
    a=policy_unit_side('missing-year');b=policy_unit_side('missing-year');raw,p,r=build_pair(a,b)
    changed=json.loads(raw);side=changed['right'];side['projection']['fields'][0]['actual']='archive_only';side['anchor']['projection_sha256']=digest(canonical(side['projection']))
    modified=canonical(changed)+b'\n'
    with pytest.raises(CompareError,match='external_binding_mismatch'):
        verify_pair(modified,digest(modified),r['left_anchor_sha256'],r['right_anchor_sha256'])
    with pytest.raises(CompareError,match='policy_projection_mismatch'):
        verify_side(side)

def test_compare_strict_json_limits():
    for raw in (b'{"a":1,"a":2}',b'{"x":NaN}',b'{"x":Infinity}',b' '*262145):
        with pytest.raises((CompareError,ValueError)):strict_load(raw)


def test_actual_capacity_mismatch_refuses_valid_second_run(actual_registered):
    base,c,a,b,repeat,changed,other=actual_registered
    different_capacity=run_registered(base,'order_inventory_v1','normal',limit=7,quantity=3)
    assert different_capacity['state']=='SUCCEEDED' and different_capacity['config']['limit']==7
    assert a['config']['quantity']==different_capacity['config']['quantity']==3 and a['config']['limit']==8
    for suffix in ('','/export'):
        code,data=json_req(base,compare_path(a,different_capacity)+suffix)
        assert code==422 and data=={'error':'different_condition'}


def test_actual_persisted_result_bytes_tamper_refuses_and_recovers(actual_registered):
    # The module-scoped temporary store is owned solely by this test suite.
    # Never operate on a running user's workbench, and restore exact original bytes.
    base,c,a,b,repeat,changed,other=actual_registered
    path=c.registered.root/b['id']/'result.json'
    original=path.read_bytes()
    candidate=json.loads(original);candidate['units_observed']=3
    tampered=canonical(candidate)+b'\n'
    assert tampered!=original
    prior_ids={v['id'] for v in c.registered.list()}
    try:
        path.write_bytes(tampered)
        for suffix in ('','/export'):
            code,data=json_req(base,compare_path(a,b)+suffix)
            assert code==422 and data=={'error':'unavailable'}
        assert {v['id'] for v in c.registered.list()}==prior_ids
    finally:path.write_bytes(original)
    assert path.read_bytes()==original
    v,raw=fetch_pair(base,a,b)
    assert v['comparison']['right']['state']=='BLOCKED' and v['comparison']['fields'][0]['right']==6
