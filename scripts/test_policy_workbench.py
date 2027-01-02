"""Independent new-entrypoint regression; frozen V5 tests are unchanged."""
import copy
import http.client
import json
from pathlib import Path
import socket
from urllib.parse import urlsplit
import pytest
from policy_real_acceptance import CASES,api,canonical,config,execute,oracle,save_export,verify_export,workbench
from policy_workbench import page

@pytest.fixture
def closed_target(tmp_path):
    with socket.socket() as guard:
        guard.bind(('127.0.0.1',0));port=guard.getsockname()[1]
        with workbench(tmp_path,port) as (base,store):yield base,store,port


def test_actual_closed_port_event_replay_export_and_external_anchor(closed_target,tmp_path):
    base,store,port=closed_target;case='historical-procedure';record=execute(base,case,port)
    assert record['run']['status']=='INDETERMINATE' and record['run']['steps'][0]['outcome']=='ERROR'
    e=record['run']['events'][0];assert e['outcome']=='TRANSPORT_ERROR'
    assert record['diagnosis']['classification']==[{'category':'HTTP_TRANSPORT_ERROR','constraint_id':None,'trigger_operation_id':'answer','evidence_event_ids':[e['event_id']]}]
    assert record['diagnosis']['root_cause']=='UNKNOWN'
    status,again=api(base,f"/api/runs/{record['run_id']}/replay",{});assert status==200 and again['replay_matches'] and again['run_id']!=record['run_id']
    assert again['run']['events'][0]['outcome']=='TRANSPORT_ERROR'
    status,history=api(base,f"/api/runs/{record['run_id']}");assert status==200 and history['diagnosis']['classification']==record['diagnosis']['classification']
    path,anchor=save_export(base,record,tmp_path,'original');assert verify_export(path,anchor,case)
    swapped,other=save_export(base,again,tmp_path,'replayed')
    with pytest.raises(ValueError):verify_export(swapped,anchor,case)
    with pytest.raises(ValueError):verify_export(path,{**anchor,'source_run_id':other['source_run_id']},case)
    assert len(store.history())==2

@pytest.mark.parametrize('change',['url','question','extra','mode','null','import','agent','unknown'])
def test_fixed_input_rejects_variants_without_runs(closed_target,change):
    base,store,port=closed_target;target,raw=config('historical-procedure',port)
    original=canonical(config('historical-procedure',port));persisted=canonical(store.get_target(target['target_id']))
    if change=='url':target['base_url']='http://127.0.0.1:8051';endpoint='/api/targets';data={'target':target}
    elif change=='import':endpoint='/api/targets/import';data={}
    elif change=='agent':endpoint='/api/agent-run';data={'target_id':target['target_id'],'scenario':raw}
    else:
        endpoint='/api/run';data={'target_id':target['target_id'],'scenario':raw}
        if change=='question':raw['operations'][0]['body']['question']='different question'
        elif change=='extra':raw['operations'][0]['body']['unknown']=True
        elif change=='mode':raw['operations'][0]['body']['mode']='estimate'
        elif change=='null':data['scenario']=None
        elif change=='unknown':data['target_id']='http-other'
    assert api(base,endpoint,data)[0] in (400,404)
    assert store.history()==[]
    assert canonical(config('historical-procedure',port))==original
    assert canonical(store.get_target('http-policy-historical-procedure'))==persisted

@pytest.mark.parametrize('header,value,status',[('Host','example.test:1234',403),('Origin','http://example.test:1234',403),('Content-Type','text/plain',415)])
def test_write_header_boundary_no_runs(closed_target,header,value,status):
    base,store,port=closed_target;parts=urlsplit(base);target,raw=config('historical-procedure',port);connection=http.client.HTTPConnection(parts.hostname,parts.port,timeout=3)
    try:
        headers={'Content-Type':'application/json',header:value};body=canonical({'target_id':target['target_id'],'scenario':raw});connection.request('POST','/api/run',body=body,headers=headers);response=connection.getresponse();assert response.status==status;response.read()
    finally:connection.close()
    assert store.history()==[]


def test_strict_independent_oracle_does_not_equate_false_and_zero():
    assert oracle('current-unknown',{'status':'unverified_answer','selection':{'decision':'current'},'historical_amount':None,'eligibility':{'state':'unknown'},'validity':{'current_policy_verified':0}})['/validity/current_policy_verified'] is False
    assert 'Policy integration: fixed offline cases' in page()


def test_actual_http_adapter_strict_nested_json_and_independent_oracle(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from policy_workbench import strict_json_equal
    assert not strict_json_equal({'outer':[False]}, {'outer':[0]})
    assert strict_json_equal({'outer':[1000.0]}, {'outer':[1000]})
    body={'status':'unverified_answer','selection':{'decision':'current'},'historical_amount':None,'eligibility':{'state':'unknown'},'validity':{'current_policy_verified':0}}
    class Control(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']));raw=canonical(body);self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    # Explicit crafted regression response ONLY; real integration targets the
    # unmodified actual Policy application, never this control.
    server=ThreadingHTTPServer(('127.0.0.1',0),Control);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with workbench(tmp_path,server.server_port) as (base,store):
            rec=execute(base,'current-unknown',server.server_port)
            assert rec['run']['status']=='VIOLATION' and rec['run']['fingerprint']==['policy-field-4|answer']
            assert not oracle('current-unknown',body)['/validity/current_policy_verified']
            body['validity']['current_policy_verified']=False
            rec=execute(base,'current-unknown',server.server_port)
            assert rec['run']['status']=='PASSED' and all(oracle('current-unknown',body).values())
    finally:server.shutdown();server.server_close();thread.join(timeout=2)
