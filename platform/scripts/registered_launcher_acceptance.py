"""Real Windows start/stop wrappers from an unrelated cwd, on owned test ports."""
from __future__ import annotations
import argparse
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import time
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import urllib.request

ROOT=pathlib.Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as s:s.bind(("127.0.0.1",0));return s.getsockname()[1]


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--out",required=True,type=pathlib.Path);args=ap.parse_args()
    if os.name!="nt":raise SystemExit("This acceptance is Windows-specific.")
    shell=shutil.which("pwsh.exe") or shutil.which("powershell.exe")
    if not shell:raise SystemExit("PowerShell executable unavailable")
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False);cwd=out/"unrelated-cwd";cwd.mkdir()
    data=out/"owned-data";port=free_port();records={};active=False
    def invoke(name,*args,python=sys.executable):
        cmd=[shell,"-NoLogo","-NoProfile","-File",str(ROOT/name),*map(str,args),"-PythonExe",python]
        return subprocess.run(cmd,cwd=cwd,capture_output=True,text=True,encoding="utf8",errors="replace",timeout=100)
    def parse(r):
        assert r.returncode==0,r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    def fetch(base,path,body=None):
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req=urllib.request.Request(base+path,data=None if body is None else json.dumps(body).encode(),headers={} if body is None else {"Origin":base,"Content-Type":"application/json"})
        with opener.open(req,timeout=3) as response:return response.status,response.read()
    try:
        missing=invoke("start-registered-workbench.ps1","-Port",port,"-Data",data,"-NoBrowser",python=str(out/"missing-python.exe"))
        assert missing.returncode!=0 and "Python executable not found" in missing.stderr+missing.stdout
        records["missing_python"]={"exit_nonzero":True,"clear_message":True}
        # A real isolated missing-import runtime, not a fake success result.
        fake=out/"missing-runtime"/"platform";(fake/"scripts").mkdir(parents=True)
        shutil.copy2(ROOT/"platform/scripts/registered_launcher.py",fake/"scripts/registered_launcher.py")
        package=fake/"src"/"agent_reliability_poc";package.mkdir(parents=True);(package/"__init__.py").write_text("")
        (package/"registered_workbench.py").write_text("import nonexistent_synthetic_dependency_for_launcher_test\n")
        miss=subprocess.run([sys.executable,str(fake/"scripts/registered_launcher.py"),"start","--port",str(port),"--data",str(out/"unused"),"--no-browser"],cwd=cwd,capture_output=True,text=True,timeout=10)
        assert miss.returncode!=0 and "Missing runtime dependency" in miss.stderr and not (fake/"data").exists()
        records["missing_dependency"]={"exit_nonzero":True,"clear_message":True,"no_runtime_created":True}
        # Real unrelated listener remains intact; no kill or automatic alternative.
        with socket.socket() as held:
            held.bind(("127.0.0.1",0));held.listen(1);occupied=held.getsockname()[1]
            denied=invoke("start-registered-workbench.ps1","-Port",occupied,"-Data",out/"blocked-data","-NoBrowser")
            assert denied.returncode!=0 and "occupied" in denied.stderr+denied.stdout and held.getsockname()[1]==occupied and not (out/"blocked-data").exists()
            denied_stop=invoke("stop-registered-workbench.ps1","-Port",occupied)
            assert denied_stop.returncode!=0 and held.getsockname()[1]==occupied
            records["occupied_port"]={"start_refused":True,"stop_refused":True,"listener_still_bound":True,"no_data_created":True}
        first=parse(invoke("start-registered-workbench.ps1","-Port",port,"-Data",data,"-NoBrowser"));active=True
        assert first["status"]=="started" and first["health"]==first["page"]==200
        base=f"http://127.0.0.1:{port}";code,raw=fetch(base,"/health");h=json.loads(raw)
        assert code==200 and h["mode"]=="stage1-registered-synthetic-only" and len(h["launcher_instance"])==64
        code,page=fetch(base,"/");assert code==200 and b"registered-synthetic-evidence-v1" in page
        second=parse(invoke("start-registered-workbench.ps1","-Port",port,"-Data",data,"-NoBrowser"))
        assert second["status"]=="already_running" and second["pid"]==first["pid"]
        records["actual_start"]={"pid":first["pid"],"port":port,"health":200,"page":200,"same_pid_idempotent_start":True,"cwd_independent":True}
        # Real job and evidence must survive controlled same-data restart.
        cfg={"schema_version":1,"target":"order_inventory_v1","name":"Launcher synthetic persistence","mode":"normal","limit":8,"quantity":3}
        code,raw=fetch(base,"/api/jobs",{"request_id":"launcher-test-request-0001","scenario":cfg});assert code==201;job=json.loads(raw)["id"]
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            _,raw=fetch(base,"/api/jobs/"+job);j=json.loads(raw)
            if j["state"] in {"SUCCEEDED","BLOCKED","ERROR","INTERRUPTED"}:break
            time.sleep(.15)
        assert j["state"]=="SUCCEEDED" and "export" in j;rid=j["run_id"]
        stopped=parse(invoke("stop-registered-workbench.ps1","-Port",port));active=False
        assert stopped["status"]=="stopped" and stopped["pid"]==first["pid"]
        already=parse(invoke("stop-registered-workbench.ps1","-Port",port));assert already["status"]=="already_stopped"
        restarted=parse(invoke("start-registered-workbench.ps1","-Port",port,"-Data",data,"-NoBrowser"));active=True
        assert restarted["status"]=="started" and restarted["pid"]!=first["pid"]
        _,raw=fetch(base,"/api/jobs/"+job);preserved=json.loads(raw)
        assert preserved["run_id"]==rid and preserved["state"]=="SUCCEEDED" and preserved["export"]==j["export"]
        _,raw=fetch(base,"/api/jobs");assert len(json.loads(raw)["jobs"])==1
        # Capture a public health and one real challenge reply before owned stop;
        # the fake server later replays both without knowing the child's nonce.
        _,replay_health=fetch(base,"/health")
        _,replay_proof=fetch(base,"/launcher-proof/"+("1"*64))
        final_stop=parse(invoke("stop-registered-workbench.ps1","-Port",port));active=False
        assert final_stop["status"]=="stopped" and final_stop["pid"]==restarted["pid"]
        records["restart"]={"old_pid":first["pid"],"new_pid":restarted["pid"],"job_id":job,"run_id":rid,"same_run":True,"same_export_anchor":True,"job_count":1,"only_owned_stopped":True}
        control=ROOT/"platform"/"data"/"registered-launcher"/str(port);owner=json.loads((control/"active.json").read_bytes())
        receipt=control/owner["attempt"]/"stopped.json";saved=receipt.read_bytes()
        class Fake(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path=="/health":raw=replay_health
                elif self.path.startswith("/launcher-proof/"):raw=replay_proof
                else:raw=b"STAGE 1 registered-synthetic-evidence-v1"
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        fake=None;thread=None
        try:
            # Test-only emulation of an unclean old owner exit: omit its receipt.
            receipt.unlink()
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                try:fake=ThreadingHTTPServer(("127.0.0.1",port),Fake);break
                except OSError:time.sleep(.25)
            assert fake is not None,"test fake listener could not bind after the owned child stopped"
            thread=threading.Thread(target=fake.serve_forever,daemon=True);thread.start()
            stale_start=invoke("start-registered-workbench.ps1","-Port",port,"-Data",data,"-NoBrowser")
            assert stale_start.returncode!=0 and "occupied" in stale_start.stderr+stale_start.stdout
            started=time.monotonic();stale_stop=invoke("stop-registered-workbench.ps1","-Port",port);elapsed=time.monotonic()-started
            assert stale_stop.returncode!=0 and "not verified" in stale_stop.stderr+stale_stop.stdout and elapsed<10
            assert fetch(base,"/health")[1]==replay_health
            records["fake_replayed_health_and_proof"]={"start_refused":True,"stop_refused":True,"seconds_to_stop_refusal":elapsed,"unrelated_listener_still_alive":True}
        finally:
            if fake:
                fake.shutdown();fake.server_close();thread.join(5)
            receipt.write_bytes(saved)
        result={"verified":True,"checks":records}
    except Exception as e:
        result={"verified":False,"checks":records,"error_type":type(e).__name__,"error":str(e)[:200]}
    finally:
        if active:
            cleanup=invoke("stop-registered-workbench.ps1","-Port",port)
            records["owned_cleanup"]={"exit_code":cleanup.returncode}
        (out/"launcher-result.json").write_text(json.dumps(result,indent=2),encoding="utf8");print(json.dumps(result))
    if not result["verified"]:raise SystemExit(1)


if __name__=="__main__":main()
