"""Reproduce known public PocketBase #4704 using exact real releases and Replay."""
from __future__ import annotations
from dataclasses import asdict
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, HTTPRedirectHandler, Request, build_opener
import psutil

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from agent_test_replay.core import run_scenario
from agent_test_replay.http_workbench import V5Store,_scenario_from_request
from policy_workbench import PolicyHTTPAdapter as StrictLocalHTTPAdapter,strict_json_equal

PINS={
 '0.22.7':{'commit':'ac76166cb2deb725ab98f92f43a7144127e9e345','archive_sha256':'486829cbd3ffd289a0bd06925c53b06e146037cdebd7733fc8e39c60f3b0b875','exe_sha256':'a7a0f7e12b548c36932d7c54b504ed6c29638f0b36e97f78dc4ba0f6e14dd0fb'},
 '0.22.8':{'commit':'8264ead4debff819275b3625679a6627abafb636','archive_sha256':'d761a1b8dd2808c16bd45947d1bd6efe7335c2c37c27446d3b9a13ab7f25f9b1','exe_sha256':'3f41819a5731b8ee359b3cc353297bb8a3d7c92c7936abc0523b1d6ef290beb6'},
}
CODES=('before-code%','code%','codeX','pre-code%tail','unrelated')
CASES={
 'escaped-literal-percent':("code ~ 'code\\%'",('before-code%','code%','pre-code%tail')),
 'explicit-wildcard-control':("code ~ '%code\\%%'",('before-code%','code%','pre-code%tail')),
 'ordinary-contains':("code ~ 'code'",('before-code%','code%','codeX','pre-code%tail')),
 'exact-equality':("code = 'code%'",('code%',)),
 'no-match':("code ~ 'neverfound'",()),
}
LIST_PATH='/api/collections/replay_stock/records'
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None
OPENER=build_opener(ProxyHandler({}),NoRedirect())
def canonical(value):return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
def sha(data):return hashlib.sha256(data).hexdigest()
def write(path,value):Path(path).write_bytes(canonical(value))
def request(base,path,method='GET',body=None,fixture_admin=None):
    if not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}',base) or int(base.rsplit(':',1)[1])>65535:raise ValueError('only owned loopback')
    allowed={'GET':{'/api/health',LIST_PATH+'?sort=code&fields=code'},'POST':{'/api/admins','/api/admins/auth-with-password','/api/collections',LIST_PATH}}
    if path not in allowed.get(method,set()):raise ValueError('unregistered setup path')
    headers={'Accept':'application/json'}
    if body is not None:headers['Content-Type']='application/json'
    if fixture_admin is not None:headers['Authorization']=fixture_admin
    req=Request(base+path,data=None if body is None else canonical(body),headers=headers,method=method)
    try:
        with OPENER.open(req,timeout=5) as resp:status=resp.status;raw=resp.read(65537)
    except HTTPError as resp:status=resp.code;raw=resp.read(65537)
    if len(raw)>65536:raise ValueError('bounded setup response exceeded')
    return status,json.loads(raw)

class Target:
    def __init__(self,version,assets,out):
        if version not in PINS:raise ValueError('unregistered release')
        self.version=version;self.assets=Path(assets).resolve()/version;self.out=Path(out).resolve();self.child=None;self.port=None;self.setup=[];self.connection_checks=0
    @property
    def base(self):return f'http://127.0.0.1:{self.port}'
    def check_assets(self):
        pin=PINS[self.version];archive=self.assets/f'pocketbase_{self.version}_windows_amd64.zip';exe=self.assets/'pocketbase.exe'
        if archive.stat().st_size>15000000 or exe.stat().st_size>45000000 or sha(archive.read_bytes())!=pin['archive_sha256'] or sha(exe.read_bytes())!=pin['exe_sha256']:raise ValueError('official release fingerprint mismatch')
        return exe
    def start(self):
        exe=self.check_assets();self.out.mkdir(parents=True,exist_ok=False)
        for name in ('data','empty-hooks','empty-migrations','empty-public','home','tmp'):(self.out/name).mkdir()
        # No provider credentials, proxy, cloud credentials or user home/config are inherited.
        allowed={'SYSTEMROOT','WINDIR','COMSPEC','SYSTEMDRIVE','PATHEXT','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS'}
        env={k:v for k,v in os.environ.items() if k.upper() in allowed};home=str(self.out/'home');tmp=str(self.out/'tmp');env.update(HOME=home,USERPROFILE=home,APPDATA=home,LOCALAPPDATA=home,TEMP=tmp,TMP=tmp)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));self.port=sock.getsockname()[1]
        args=[str(exe),'serve','--http',f'127.0.0.1:{self.port}','--dir',str(self.out/'data'),'--hooksDir',str(self.out/'empty-hooks'),'--migrationsDir',str(self.out/'empty-migrations'),'--publicDir',str(self.out/'empty-public'),'--hooksWatch=false','--hooksPool=0','--origins','http://127.0.0.1','--queryTimeout=5']
        with (self.out/'target-local.log').open('wb') as log:self.child=subprocess.Popen(args,cwd=self.out,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            until=time.monotonic()+30
            while time.monotonic()<until:
                if self.child.poll() is not None:raise RuntimeError('owned release exited before ready; inspect local log')
                # Inspect only the Popen child, never unowned processes.
                listeners=[c.laddr for c in psutil.Process(self.child.pid).net_connections(kind='inet') if c.status==psutil.CONN_LISTEN]
                if listeners:
                    if len(listeners)!=1 or listeners[0].ip!='127.0.0.1' or listeners[0].port!=self.port:raise RuntimeError('unexpected PocketBase listener; stop only owned process')
                    try:code,health=request(self.base,'/api/health')
                    except OSError:time.sleep(.1);continue
                    if code==200:
                        self.health=health;self.listener={'pid':self.child.pid,'address':'127.0.0.1','port':self.port};return
                time.sleep(.1)
            raise RuntimeError('owned release startup timed out')
        except BaseException:self.stop();raise
    def assert_owned_local(self):
        if self.child is None or self.child.poll() is not None:raise RuntimeError('owned target not running')
        connections=psutil.Process(self.child.pid).net_connections(kind='inet')
        listeners=[c.laddr for c in connections if c.status==psutil.CONN_LISTEN]
        if len(listeners)!=1 or listeners[0].ip!='127.0.0.1' or listeners[0].port!=self.port:raise RuntimeError('owned target listener changed')
        if any(c.raddr and c.raddr.ip not in ('127.0.0.1','::1') for c in connections):raise RuntimeError('observed unexpected non-loopback target connection')
        self.connection_checks+=1
    def stop(self):
        if self.child is not None:
            child=self.child;self.child=None
            if child.poll() is None:child.terminate();child.wait(timeout=10)
            self.exit_code=child.returncode
    def seed(self):
        # Generated throwaway fixture identity is scoped to this fresh SQLite DB.
        # Never store the admin credential, token, or admin response in Replay.
        password=secrets.token_urlsafe(24);identity='fixture-admin@example.invalid'
        def setup(label,path,body,auth=None):
            self.assert_owned_local();code,data=request(self.base,path,'POST',body,auth);self.setup.append({'step':label,'http':code})
            if code!=200:raise RuntimeError(f'fixture {label} HTTP {code}; no credentials printed')
            return data
        setup('create-local-fixture-admin','/api/admins',{'email':identity,'password':password,'passwordConfirm':password})
        auth=setup('authenticate-local-fixture-admin','/api/admins/auth-with-password',{'identity':identity,'password':password})['token']
        if not isinstance(auth,str) or not auth:raise RuntimeError('fixture auth failed')
        setup('create-synthetic-collection','/api/collections',{'name':'replay_stock','type':'base','listRule':'','viewRule':None,'createRule':None,'updateRule':None,'deleteRule':None,'schema':[{'name':'code','type':'text','required':True}]},auth)
        for value in CODES:setup('create-synthetic-record',LIST_PATH,{'code':value},auth)
        del auth,password
        self.assert_fixture()
    def assert_fixture(self):
        self.assert_owned_local();code,data=request(self.base,LIST_PATH+'?sort=code&fields=code')
        if code!=200 or type(data) is not dict or type(data.get('totalItems')) is not int or data['totalItems']!=len(CODES) or not strict_json_equal(data.get('items'),[{'code':x} for x in CODES]):raise ValueError('actual synthetic fixture differs from preregistration')
        return {'http':code,'total_items':data['totalItems'],'codes':[i['code'] for i in data['items']]}


def config(version,case,port):
    if version not in PINS or case not in CASES or type(port) is not int or not 1<=port<=65535:raise ValueError('fixed version/case and local port required')
    query,codes=CASES[case];query_values={'filter':query,'sort':'code','fields':'code'}
    constraints=[{'constraint_id':'http-ok','kind':'http_status','operation_id':'list','equals':200},
        {'constraint_id':'total-items','kind':'json_equals','operation_id':'list','pointer':'/totalItems','equals':len(codes)},
        {'constraint_id':'ordered-codes','kind':'json_equals','operation_id':'list','pointer':'/items','equals':[{'code':x} for x in codes]}]
    target={'target_id':f'http-pocketbase-{version}-{case}','name':f'PocketBase {version} {case}','base_url':f'http://127.0.0.1:{port}','timeout_seconds':5,
        'endpoints':[{'endpoint_id':'list','method':'GET','path':LIST_PATH,'path_params':[],'query_params':['filter','sort','fields'],'expected_status':200,'body_required':False,'body_example':None}],
        'constraints':constraints,'tool_call_id_header':None,'run_scope_header':None}
    raw={'scenario_id':f'{version}-{case}','seed':20270102,'operations':[{'operation_id':'list','endpoint_id':'list','path_params':{},'query':query_values,'body':None,'depends_on':[],'tool_call_id':'fixed-list','tool_name':'pocketbase.records.list'}]}
    return target,raw


def fixed_scenario(version,case,port):
    target,raw=config(version,case,port);return _scenario_from_request(target,raw)

def execute(version,case,port):
    scenario=fixed_scenario(version,case,port);adapter=StrictLocalHTTPAdapter(scenario.target_id)
    try:return scenario,asdict(run_scenario(scenario,adapter))
    finally:adapter.close()

def project(version,case,run):
    # Independent fixed oracle projects only synthetic codes (not record IDs,
    # timestamps, database path or the transient fixture admin).
    events=run['events'];expected=CASES[case][1]
    if len(events)!=1 or events[0]['trace_id']!='list':raise ValueError('unexpected execution budget')
    event=events[0];body=event['details'].get('response_body');http=event['outcome']
    if type(body) is not dict:return {'version':version,'case':case,'http':http,'status':run['status'],'run_id':run['run_id'],'event_id':event['event_id'],'observed_codes':None,'observed_count':None,'expected_codes':list(expected),'expected_count':len(expected),'request_attempts':1,'status_only_pass':http=='200','semantic_oracle_pass':False,'fingerprint':list(run['fingerprint'])}
    items=body.get('items');count=body.get('totalItems');codes=None
    if type(items) is list and all(type(item) is dict and set(item)=={'code'} and type(item['code']) is str for item in items):codes=[item['code'] for item in items]
    oracle=http=='200' and type(count) is int and count==len(expected) and codes==list(expected)
    return {'version':version,'case':case,'http':http,'status':run['status'],'run_id':run['run_id'],'event_id':event['event_id'],'observed_codes':codes,'observed_count':count,'expected_codes':list(expected),'expected_count':len(expected),'request_attempts':1,'status_only_pass':http=='200','semantic_oracle_pass':oracle,'fingerprint':list(run['fingerprint'])}


def observed_match(a,b):
    keys=('http','status','observed_codes','observed_count','fingerprint','semantic_oracle_pass','request_attempts')
    return all(strict_json_equal(a[k],b[k]) for k in keys)

def run_study(assets,out):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);store=V5Store(out/'replay.db');rows=[];targets=[]
    for version in PINS:
        target=Target(version,assets,out/version)
        try:
            target.start();target.seed();initial=target.assert_fixture()
            for case in CASES:
                target.assert_owned_local();scenario,run=execute(version,case,target.port);row=project(version,case,run)
                store.save_target(scenario.initial_fixture['http_target']);record=store.save_run('execute',scenario,run)
                target.assert_owned_local();scenario2,run2=execute(version,case,target.port);repeat=project(version,case,run2);same=observed_match(row,repeat)
                repeat_record=store.save_run('replay',scenario2,run2,parent_id=record,extra={'replay_matches':same})
                row.update(record_id=record,repeat_record_id=repeat_record,repeat_run_id=repeat['run_id'],repeat_event_id=repeat['event_id'],replay_matches=same)
                rows.append(row)
            final=target.assert_fixture()
            if final!=initial:raise ValueError('actual fixture changed during read-only study')
            targets.append({'version':version,'pin':PINS[version],'listener':target.listener,'health':target.health,'setup':target.setup,'initial_fixture':initial,'final_fixture':final,'owned_loopback_connection_samples':target.connection_checks})
        finally:target.stop()
        targets[-1]['owned_exit_code']=target.exit_code
    expected=all(r['status']=='VIOLATION' and not r['semantic_oracle_pass'] if (r['version'],r['case'])==('0.22.7','escaped-literal-percent') else r['status']=='PASSED' and r['semantic_oracle_pass'] for r in rows)
    expected=expected and len(rows)==10 and {(r['version'],r['case']) for r in rows}=={(v,c) for v in PINS for c in CASES} and all(r['http']=='200' and r['replay_matches'] is True and r['request_attempts']==1 for r in rows)
    old=next((r for r in rows if (r['version'],r['case'])==('0.22.7','escaped-literal-percent')),None)
    expected=expected and old is not None and old['observed_codes']==['code%']
    report={'schema':'pocketbase-4704-study-v1','known_upstream_issue':'https://github.com/pocketbase/pocketbase/discussions/4704','comparison':'same one-request response per case, status-only vs fixed semantic checker; no general detection superiority','primary_requests':len(rows),'repeat_requests':len(rows),'setup_and_fixture_requests_excluded':True,'targets':targets,'rows':rows,'preregistered_matrix_satisfied':expected}
    write(out/'summary.json',report)
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--assets',required=True,type=Path);p.add_argument('--out',required=True,type=Path);a=p.parse_args();result=run_study(a.assets,a.out)
    print(json.dumps({'matrix':result['preregistered_matrix_satisfied'],'rows':[{k:r[k] for k in ('version','case','http','status','observed_codes','fingerprint','replay_matches')} for r in result['rows']]}));raise SystemExit(0 if result['preregistered_matrix_satisfied'] else 1)
