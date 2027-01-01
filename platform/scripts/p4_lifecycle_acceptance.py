"""Real P4 CLI startup, occupied-port, graceful-stop and persistent-history acceptance."""
from __future__ import annotations
import argparse, json, os, signal, socket, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); return s.getsockname()[1]

def request(url,method='GET',body=None,headers=None,timeout=2):
    req=urllib.request.Request(url,data=body,method=method,headers=headers or {})
    # Keep local acceptance traffic on loopback even if the developer has a system proxy.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req,timeout=timeout) as r: return r.status,r.read()

def start(root,port,data,out):
    env=os.environ.copy(); env['PYTHONPATH']=str(root/'src')
    flags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name=='nt' else 0
    p=subprocess.Popen([sys.executable,'-m','agent_reliability_poc.p3_workbench','--port',str(port),'--data',str(data)],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',creationflags=flags)
    out.append(p); return p

def wait_health(port,p):
    deadline=time.time()+15
    while time.time()<deadline:
        if p.poll() is not None: raise RuntimeError('cli_exited_before_health')
        try:
            status,raw=request(f'http://127.0.0.1:{port}/health')
            if status==200: return json.loads(raw)
        except Exception: time.sleep(.15)
    raise TimeoutError('health_timeout')

def graceful_stop(p):
    if p.poll() is not None: return True
    if os.name=='nt': p.send_signal(signal.CTRL_BREAK_EVENT)
    else: p.send_signal(signal.SIGINT)
    try: p.wait(timeout=10)
    except subprocess.TimeoutExpired: return False
    # Windows console Ctrl-Break is reported as STATUS_CONTROL_C_EXIT even
    # when Python's finally block has closed the HTTP server and DB lock.
    return p.returncode in {0, -1073741510, 3221225786}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--out',required=True,type=Path); a=ap.parse_args(); out=a.out.resolve(); out.mkdir(parents=True,exist_ok=False); root=Path.cwd(); owned=[]; result={'contract_version':'p4-cli-lifecycle-v1','checks':{},'owned_pids':[]}
    try:
        # A separate bound socket proves the app reports real port conflict and does not displace its owner.
        with socket.socket() as held:
            held.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,0); held.bind(('127.0.0.1',0)); held.listen(1); blocked=held.getsockname()[1]
            contender=start(root,blocked,out/'conflict-data',owned); code=contender.wait(timeout=10); stderr=contender.stderr.read(); result['checks']['occupied_port']={'port':blocked,'cli_exit_code':code,'stderr_nonempty':bool(stderr.strip()),'existing_listener_still_bound':held.fileno()>=0 and held.getsockname()[1]==blocked}
            assert code!=0 and stderr.strip() and result['checks']['occupied_port']['existing_listener_still_bound']
        port=free_port(); data=out/'fresh-data'; first=start(root,port,data,owned); health=wait_health(port,first); status,html=request(f'http://127.0.0.1:{port}/'); assert status==200 and b'Agent' in html
        result['checks']['fresh_start']={'port':port,'health':health,'page_status':status,'page_marker':b'Agent' in html,'pid':first.pid}
        scenario={'schema_version':1,'name':'P4 restart persistence','mode':'normal','capacity':2,'quantity':1,'invariants':['capacity_not_exceeded','retry_is_idempotent']}; rid='p4lifecycle000001'; payload=json.dumps({'request_id':rid,'scenario':scenario}).encode()
        headers={'Content-Type':'application/json','Origin':f'http://127.0.0.1:{port}'}; code,raw=request(f'http://127.0.0.1:{port}/api/jobs','POST',payload,headers); created=json.loads(raw); job_id=created['id']; deadline=time.time()+30; job=None
        while time.time()<deadline:
            _,raw=request(f'http://127.0.0.1:{port}/api/jobs/{job_id}'); job=json.loads(raw)
            if job['state'] in {'SUCCEEDED','BLOCKED','ERROR','INTERRUPTED'}: break
            time.sleep(.15)
        assert job and job['state']=='SUCCEEDED'; first_stopped=graceful_stop(first); assert first_stopped
        second=start(root,port,data,owned); health2=wait_health(port,second); _,raw=request(f'http://127.0.0.1:{port}/api/jobs/{job_id}'); persisted=json.loads(raw); assert persisted['state']=='SUCCEEDED' and persisted['run_id']==job['run_id']
        second_stopped=graceful_stop(second); assert second_stopped
        result['checks']['record_persist_restart']={'post_status':code,'job_id':job_id,'run_id':job['run_id'],'before_restart_state':job['state'],'after_restart_state':persisted['state'],'same_run_id':persisted['run_id']==job['run_id'],'restart_health':health2,'first_stop_exit':first.returncode,'second_stop_exit':second.returncode,'graceful_stops':first_stopped and second_stopped}
        result['verified']=True
    except Exception as e:
        result['error']={'type':type(e).__name__,'message':str(e)}; result['verified']=False
    finally:
        for p in owned:
            if p.poll() is None:
                try: p.terminate(); p.wait(timeout=4)
                except Exception: pass
            result['owned_pids'].append({'pid':p.pid,'return_code':p.poll()})
        (out/'lifecycle-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False))
    if not result['verified']: raise SystemExit(1)

if __name__=='__main__': main()
