"""Windows source-delivery wrapper; no server/engine changes and no automatic installs."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
SCRIPT=Path(__file__).resolve()
DEFAULT_PORT=8908

class LaunchError(Exception):
    pass

def dependencies():
    if sys.version_info < (3,11):raise LaunchError('Python 3.11+ required. Nothing was installed.')
    if os.name!='nt':raise LaunchError('These .cmd wrappers are Windows-only. See README for manual entry.')
    try:import psutil
    except ImportError as e:raise LaunchError('Missing psutil. Install requirements-delivery.txt manually, then retry; nothing installed.') from e
    return psutil

@contextmanager
def own_slot(control):
    import msvcrt
    control.mkdir(parents=True,exist_ok=True)
    with (control/'owner.lock').open('a+b') as f:
        if f.seek(0,2)==0:f.write(b'0');f.flush()
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as e:raise LaunchError('This delivery instance is already active or starting; use health.cmd or choose another port.') from e
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def ensure_free(port):
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            s.bind(('127.0.0.1',port))
    except OSError as e:raise LaunchError('Port is occupied or unavailable. No existing process was stopped. Choose a different --port.') from e

def write_owner(path,state):
    temp=path.with_name('owner-'+secrets.token_hex(12)+'.tmp')
    with temp.open('x',encoding='utf-8') as f:json.dump(state,f)
    os.replace(temp,path)

def read_owned(control,port,psutil):
    try:
        o=json.loads((control/'owner.json').read_text(encoding='utf-8'))
        if set(o)!={'pid','created','port','token','state'} or o['state']!='running' or type(o['pid']) is not int or type(o['created']) not in (int,float) or o['port']!=port or type(o['token']) is not str or len(o['token'])!=64 or not all(c in '0123456789abcdef' for c in o['token']):raise ValueError('owner shape')
        process=psutil.Process(o['pid'])
        if abs(process.create_time()-o['created'])>0.001:raise ValueError('process reused')
        args=process.cmdline()
        if not any(os.path.normcase(os.path.abspath(a))==os.path.normcase(str(SCRIPT)) for a in args[1:]):raise ValueError('wrong launcher')
        if not any(c.status==psutil.CONN_LISTEN and c.laddr.ip=='127.0.0.1' and c.laddr.port==port for c in process.net_connections(kind='tcp')):raise ValueError('not owner listener')
        return o
    except (OSError,ValueError,KeyError,TypeError,psutil.Error) as e:raise LaunchError('No verified running instance owned by this extracted folder and port. No process was stopped.') from e

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

def check_health(control,port,psutil):
    o=read_owned(control,port,psutil)
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        with opener.open(f'http://127.0.0.1:{port}/health',timeout=3) as r:
            if r.status!=200:raise ValueError('not healthy')
            raw=r.read(4097)
        if len(raw)>4096:raise ValueError('oversize health')
        v=json.loads(raw)
        if v.get('status')!='ok' or v.get('mode')!='qa-console-product-v1':raise ValueError('wrong health')
        if read_owned(control,port,psutil)!=o:raise ValueError('owner changed')
    except (OSError,ValueError,TypeError) as e:raise LaunchError('Owned instance did not return the expected local QA Studio health.') from e
    return o,v

def start(control,port,psutil,policy=None,study=None):
    with own_slot(control):
        ensure_free(port)
        try:from qa_console import serve
        except ImportError as e:raise LaunchError('Missing runtime dependency. Install requirements-delivery.txt manually; no automatic install.') from e
        token=secrets.token_hex(32);owner=control/'owner.json';marker=control/('stop-'+token+'.request')
        state={'pid':os.getpid(),'created':psutil.Process().create_time(),'port':port,'token':token,'state':'running'}
        with serve(control/'data',policy,port,study) as (base,_):
            write_owner(owner,state)
            print(f'Agent Test Replay QA Studio: {base}',flush=True)
            print('Local only. Keep this window open. Run stop.cmd with the same port, or press Ctrl+C.',flush=True)
            try:
                while not marker.is_file():time.sleep(.25)
            except KeyboardInterrupt:pass
        write_owner(owner,{**state,'state':'stopped'})
        print('Owned QA Studio stopped.',flush=True)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['start','stop','health']);p.add_argument('--port',type=int,default=DEFAULT_PORT);p.add_argument('--policy',type=Path);p.add_argument('--study',type=Path);a=p.parse_args(argv)
    if not 1024<=a.port<=65535:p.error('port must be 1024-65535')
    if a.action!='start' and (a.policy or a.study):p.error('--policy/--study are start-only')
    control=ROOT/'workbench-data'/'delivery'/str(a.port)
    try:
        psutil=dependencies()
        if a.action=='start':start(control,a.port,psutil,a.policy,a.study)
        elif a.action=='health':
            o,v=check_health(control,a.port,psutil);print(f"Owned healthy QA Studio: http://127.0.0.1:{a.port}/ (PID {o['pid']})")
        else:
            o=read_owned(control,a.port,psutil);marker=control/('stop-'+o['token']+'.request')
            try:
                with marker.open('x',encoding='ascii') as f:f.write('stop\n')
            except FileExistsError:pass
            print('Stop requested for verified owned instance only. Wait for its start window to finish.')
        return 0
    except (LaunchError,OSError,ValueError) as e:print(f'ERROR: {e}',file=sys.stderr);return 1

if __name__=='__main__':raise SystemExit(main())
