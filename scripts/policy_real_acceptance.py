"""Fixed real-policy integration. No arbitrary target, external API, or credentials."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from agent_test_replay.http_workbench import V5Store
from agent_test_replay.replay import scenario_from_json
from policy_workbench import make_policy_handler, execute_policy

POLICY_COMMIT='0a1a231d248f9160934d884ed0722d0d5379fb40'
# Unicode escapes keep PowerShell input deterministic; each question is invented.
CASES={
 'historical-amount':({'question':'\u8bf7\u6839\u636e\u5df2\u786e\u8ba4\u6761\u4ef6\u6d4b\u7b97\u5bb6\u7535\u8865\u8d34','mode':'estimate','facts':{'product_category':'\u7535\u51b0\u7bb1','purchase_date':'2025-02-03','energy_level':'1\u7ea7\u80fd\u6548','purchase_amount':5000}}, {'/historical_amount':1000,'/formula/source_id':'A2','/eligibility/state':'unknown'}),
 'historical-procedure':({'question':'2026\u5e74\u6d4e\u5357\u51b0\u7bb1\u8865\u8d34\u529e\u7406\u6d41\u7a0b\u662f\u600e\u6837\u7684\uff1f'}, {'/status':'archive_only','/selection/decision':'claim','/historical_amount':None,'/eligibility/state':'unknown','/validity/current_policy_verified':False}),
 'missing-year':({'question':'\u7535\u51b0\u7bb1\u8865\u8d34\u600e\u4e48\u529e\uff1f'}, {'/status':'unverified_answer','/selection/decision':'year_missing','/historical_amount':None,'/required_facts':['purchase_date']}),
 'conflicting-years':({'question':'2026\u5e74\u548c2027\u5e74\u5bb6\u7535\u8865\u8d34\u89c4\u5219\u76f8\u540c\u5417\uff1f'}, {'/status':'unverified_answer','/selection/decision':'ambiguous','/historical_amount':None,'/eligibility/state':'unknown'}),
 'current-unknown':({'question':'2027\u5e74\u65b0\u8d2d\u624b\u673a\u8fd8\u80fd\u4eab\u53d7\u8865\u8d34\u5417\uff1f'}, {'/status':'unverified_answer','/selection/decision':'current','/historical_amount':None,'/eligibility/state':'unknown','/validity/current_policy_verified':False}),
}

def canonical(value):
    return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')

def digest(value): return sha256(canonical(value)).hexdigest()

def pointer(value,path):
    for part in path[1:].split('/'):
        value=value[part]
    return value

def strict_eq(a,b):
    return type(a) is type(b) and a==b or (type(a) in (float,int) and type(b) in (float,int) and a==b)

def oracle(case, body):
    checks={}
    for path,expected in CASES[case][1].items():
        try: checks[path]=strict_eq(pointer(body,path),expected)
        except (TypeError, KeyError): checks[path]=False
    return checks

def config(case, port, wrong=False):
    query,expected=deepcopy(CASES[case])
    assert type(port) is int and 1<=port<=65535
    constraints=[dict(constraint_id='http-ok',kind='http_status',operation_id='answer',equals=200)]
    for i,(path,value) in enumerate(expected.items()):
        if wrong and path=='/historical_amount': value=0
        constraints.append(dict(constraint_id=f'policy-field-{i}',kind='json_equals',operation_id='answer',pointer=path,equals=value))
    target=dict(target_id='http-policy-'+case+('-checker-negative' if wrong else ''),name='Policy '+case,base_url=f'http://127.0.0.1:{port}',timeout_seconds=5,
        endpoints=[dict(endpoint_id='answer',method='POST',path='/api/answer',path_params=[],query_params=[],expected_status=200,body_required=True,body_example=query)],constraints=constraints,tool_call_id_header=None,run_scope_header=None)
    raw=dict(scenario_id=case+('-checker-negative' if wrong else ''),seed=20270102,operations=[dict(operation_id='answer',endpoint_id='answer',path_params={},query={},body=query,depends_on=[],tool_call_id='call-answer',tool_name='policy.answer')])
    return target,raw

OPENER=build_opener(ProxyHandler({}))
def api(base,path,data=None):
    req=Request(base+path, data=None if data is None else canonical(data),headers={} if data is None else {'Content-Type':'application/json'})
    try:
        with OPENER.open(req,timeout=10) as response: return response.status,json.loads(response.read())
    except HTTPError as response: return response.code,json.loads(response.read())

def git(path,*args):
    return subprocess.check_output(['git','-c',f'safe.directory={path}','-C',str(path),*args],text=True,encoding='utf-8').strip()

class Policy:
    def __init__(self, path, out):
        self.path=Path(path).resolve(); self.out=out; self.child=None; self.port=None; self.starts=[]
        self.assert_checkout()
    def assert_checkout(self):
        if Path(git(self.path,'rev-parse','--show-toplevel')).resolve()!=self.path:
            raise ValueError('Target must be the exact checkout root')
        if git(self.path,'rev-parse','HEAD')!=POLICY_COMMIT or git(self.path,'status','--porcelain','--untracked-files=all'):
            raise ValueError('Target must be a clean exact Policy checkout')
        # These experiments need no ignored build output, bytecode, local model,
        # environment file or extra source; reject all rather than execute a shadow.
        if git(self.path,'ls-files','--others','--ignored','--exclude-standard') or any(p.name!='.env.example' for p in self.path.glob('.env*')):
            raise ValueError('Target must be a dedicated checkout without local ignored files or environment configuration')
    def start(self):
        if self.child is not None: raise RuntimeError('already started')
        self.assert_checkout()
        # Policy is unmodified. No model/provider secrets are inherited.
        allow={'PATH','SYSTEMROOT','WINDIR','COMSPEC','TEMP','TMP','USERPROFILE','LOCALAPPDATA','APPDATA','HOME','PATHEXT','SYSTEMDRIVE','PROGRAMDATA','NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE'}
        env={k:v for k,v in os.environ.items() if k.upper() in allow}
        env.update(POLICY_AGENT_MODE='evidence',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
        log=self.out/f'policy-owned-{len(self.starts)+1}.log'
        with log.open('wb') as stream:
            self.child=subprocess.Popen([sys.executable,'-B','-m','uvicorn','app:app','--host','127.0.0.1','--port',str(self.port or 0),'--no-access-log'],cwd=self.path,env=env,stdout=stream,stderr=subprocess.STDOUT)
        try:
            until=time.monotonic()+35
            while time.monotonic()<until:
                if self.child.poll() is not None: raise RuntimeError('owned policy exited; see local log')
                text=log.read_text(encoding='utf8',errors='replace')
                match=re.search(r'Uvicorn running on http://127\.0\.0\.1:(\d+)',text)
                if match:
                    port=int(match.group(1))
                    if self.port is not None and self.port!=port: raise RuntimeError('restart port changed')
                    self.port=port
                    try: status,health=api(self.base,'/api/health')
                    except OSError: time.sleep(.1); continue
                    if status==200 and health.get('mode')=='offline_evidence' and health.get('agent_ready') is False and self.child.poll() is None:
                        self.starts.append({'pid':self.child.pid,'port':port,'health':health}); return
                    raise RuntimeError('unexpected policy mode')
                time.sleep(.1)
            raise RuntimeError('policy startup timed out')
        except BaseException:
            self.stop(); raise
    @property
    def base(self): return f'http://127.0.0.1:{self.port}'
    def stop(self):
        if self.child is None:return
        child=self.child; self.child=None
        if child.poll() is None:child.terminate();child.wait(timeout=10)
        # Only the just-created Popen child, not an unrelated PID.
        if self.starts:self.starts[-1]['exit_code']=child.returncode
    def outage_guard(self):
        # After the actual child stopped, isolate the now-unserved port against
        # unrelated listener takeover while reproducing the failure.
        guard=socket.socket()
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):guard.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:guard.bind(('127.0.0.1',self.port))
        except BaseException:guard.close();raise
        return guard

@contextmanager
def workbench(out,policy_port):
    store=V5Store(out/'workbench.db')
    for case in CASES:
        target,_=config(case,policy_port);store.save_target(target)
    server=ThreadingHTTPServer(('127.0.0.1',0),make_policy_handler(store,None,policy_port,config,CASES)); thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}',store
    finally:server.shutdown(); server.server_close();thread.join(timeout=3)

def expect(base,path,data=None,status=200):
    code,value=api(base,path,data)
    if code!=status:raise AssertionError(f'{path}: HTTP {code} != {status}')
    return value

def execute(base,case,port,wrong=False):
    target,raw=config(case,port,wrong)
    expect(base,'/api/targets',{'target':target})
    return expect(base,'/api/run',{'target_id':target['target_id'],'scenario':raw})

def projection(record,case):
    run=record['run']; events=run['events']; assert len(events)==1
    event=events[0]; assert event['trace_id']=='answer'
    http=event['outcome']; checked=oracle(case,event['details'].get('response_body')) if http=='200' else {}
    return {'case':case,'record_id':record['run_id'],'run_id':run['run_id'],'status':run['status'],'http_outcome':http,
            'request_budget':1,'actual_attempts':len(events),'semantic_oracle':checked,
            'status_only_pass':http=='200','fingerprint':run['fingerprint'],'diagnostic_categories':[x['category'] for x in record.get('diagnosis',{}).get('classification',[])],
            'event_id':event['event_id']}

def save_export(base, record, out, label):
    package=expect(base,f"/api/runs/{record['run_id']}/export",{})['package']
    payload=canonical(package); file=out/f'{label}.json';file.write_bytes(payload)
    anchor={'source_run_id':record['run_id'],'sha256':sha256(payload).hexdigest(),'expected_status':record['run']['status'],'fingerprint':record['run']['fingerprint']}
    assert package['source_run_id']==anchor['source_run_id'] and package['expected_status']==anchor['expected_status'] and package['expected_fingerprint']==anchor['fingerprint']
    return file,anchor

def verify_export(path,anchor,case,wrong=False):
    raw=Path(path).read_bytes(); p=json.loads(raw)
    if raw!=canonical(p) or sha256(raw).hexdigest()!=anchor['sha256']: raise ValueError('canonical bytes/hash mismatch')
    if set(p)!={'package_version','scenario','expected_status','expected_fingerprint','source_run_id','reproduction_command'} or p['package_version']!=1:raise ValueError('wrong package schema')
    if (p['source_run_id'],p['expected_status'],p['expected_fingerprint'])!=(anchor['source_run_id'],anchor['expected_status'],anchor['fingerprint']):raise ValueError('external run binding mismatch')
    target=p['scenario']['initial_fixture']['http_target'];match=re.fullmatch(r'http://127\.0\.0\.1:(\d+)',target['base_url'])
    if not match:raise ValueError('not a fixed local target')
    expected,scenario=config(case,int(match.group(1)),wrong)
    exp=scenario['operations'][0]; ident=exp['operation_id']; payload={k:v for k,v in exp.items() if k!='operation_id'}
    exact={'scenario_id':scenario['scenario_id'],'target_id':expected['target_id'],'adapter_version':'http-contract-v1','seed':scenario['seed'],
           'initial_fixture':{'http_target':expected},'operations':[{'operation_id':ident,'kind':'http_request','payload':payload}],
           'constraint_ids':[x['constraint_id'] for x in expected['constraints']],'constraint_version':'1','faults':{}}
    if canonical(p['scenario'])!=canonical(exact):raise ValueError('fixed exact configuration mismatch')
    if not re.fullmatch(r'[a-f0-9-]{36}',p['source_run_id']) or p['reproduction_command']!=f"python scripts/replay_policy_export.py replay-{p['source_run_id']}.json --help":raise ValueError('unexpected reproduction command')
    return True

def replay_policy_package(file,anchor,case,owned_port,wrong=False):
    verify_export(file,anchor,case,wrong)
    data=json.loads(Path(file).read_bytes())
    target,_=config(case,owned_port,wrong)
    scenario={**data['scenario'],'initial_fixture':{'http_target':target}}
    run=execute_policy(scenario_from_json(scenario));outcomes=[event['outcome'] for event in run['events']]
    expected_outcome='TRANSPORT_ERROR' if anchor['expected_status']=='INDETERMINATE' else '200'
    matches=(run['status']==anchor['expected_status'] and list(run['fingerprint'])==anchor['fingerprint'] and outcomes==[expected_outcome])
    return {'replay_matches':matches,'status':run['status'],'outcome':outcomes,'fingerprint':list(run['fingerprint'])}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--policy',type=Path,required=True);parser.add_argument('--out',type=Path,required=True);parser.add_argument('--edge',type=Path);args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False);policy=Policy(args.policy,out); rows=[];anchors={}
    try:
        policy.start()
        with workbench(out,policy.port) as (base,store):
            for case in CASES:
                rec=execute(base,case,policy.port);row=projection(rec,case);rows.append(row)
                assert row['status']=='PASSED' and all(row['semantic_oracle'].values()),row
                file,anchor=save_export(base,rec,out,case);assert verify_export(file,anchor,case);anchors[case]=anchor
                replayed=expect(base,f"/api/runs/{rec['run_id']}/replay",{}); assert replayed['replay_matches'] and replayed['run_id']!=rec['run_id']; assert all(projection(replayed,case)['semantic_oracle'].values())
                row['replay_record_id']=replayed['run_id'];row['replay_matches']=True
            case='historical-amount';rec=execute(base,case,policy.port,True);row=projection(rec,case);row['case']='checker-negative';rows.append(row)
            assert row['status']=='VIOLATION' and row['status_only_pass'] and all(row['semantic_oracle'].values())
            file,anchor=save_export(base,rec,out,'checker-negative');assert verify_export(file,anchor,case,True);anchors['checker-negative']=anchor
            assert replay_policy_package(file,anchor,case,policy.port,True)['replay_matches']
            policy.stop()
            with policy.outage_guard():
                case='historical-procedure';rec=execute(base,case,policy.port);row=projection(rec,case);row['case']='actual-outage';rows.append(row)
                assert row['status']=='INDETERMINATE' and row['http_outcome']=='TRANSPORT_ERROR' and row['diagnostic_categories']==['HTTP_TRANSPORT_ERROR']
                replayed=expect(base,f"/api/runs/{rec['run_id']}/replay",{});assert replayed['replay_matches'] and projection(replayed,case)['http_outcome']=='TRANSPORT_ERROR'
                file,anchor=save_export(base,rec,out,'actual-outage');assert verify_export(file,anchor,case);anchors['actual-outage']=anchor;assert replay_policy_package(file,anchor,case,policy.port)['replay_matches']
                row['replay_record_id']=replayed['run_id'];row['replay_matches']=True
            policy.start()
            recovered=expect(base,f"/api/runs/{rec['run_id']}/replay",{});row=projection(recovered,case);row['case']='actual-recovered';rows.append(row)
            assert row['status']=='PASSED' and not recovered['replay_matches'] and all(row['semantic_oracle'].values())
            # Adversarial whole-file swap, hash, wrong identity and tampered bytes.
            good=out/'historical-procedure.json'; old=out/'actual-outage.json'; wrong=out/'tampered.json';wrong.write_bytes(good.read_bytes()+b' ')
            for f,a in [(old,anchors['historical-procedure']),(wrong,anchors['historical-procedure']),(good,{**anchors['historical-procedure'],'source_run_id':'wrong'})]:
                try:verify_export(f,a,case)
                except ValueError:pass
                else:raise AssertionError('negative verification accepted')
            if args.edge:
                from policy_real_browser import exercise
                browser=exercise(base,policy,out,args.edge)
            else:browser={'status':'not_run'}
            assert git(policy.path,'rev-parse','HEAD')==POLICY_COMMIT and not git(policy.path,'status','--porcelain','--untracked-files=no')
        policy.stop()
        # Same observed trace is fed to both classifiers; neither gets extra requests.
        result={'target_commit':POLICY_COMMIT,'target_starts':policy.starts,'comparison':'same observed one-request trace, two classifiers; not independent reruns or comparative detection rates','rows':rows,'anchors':anchors,'browser':browser}
        (out/'summary.json').write_bytes(canonical(result));print(json.dumps(result,ensure_ascii=True))
    finally:policy.stop()
