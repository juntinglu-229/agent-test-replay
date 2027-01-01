"""Local developer workbench: bounded durable job queue and actual P1 execution."""
from __future__ import annotations
import argparse,json,os,re,sqlite3,threading,time,uuid,subprocess
from contextlib import contextmanager,closing
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
from .store import Store
from .runner import ROOT,DEFAULT_REPLAY_ROOT,_start_replay_service
from .replay_adapter import _verify_replay_source
from .p1_benchmark import _execute_one

MODES={"normal","faulty"}; TERMINAL={"SUCCEEDED","BLOCKED","ERROR","INTERRUPTED"}
JOB_ID=re.compile(r"^[0-9a-f]{32}$"); REQUEST_ID=re.compile(r"^[A-Za-z0-9_-]{16,80}$")

class QueueConflict(Exception):pass
class QueueFull(Exception):pass

class JobQueue:
    def __init__(self,root:Path):
        self.root=root.resolve();self.root.mkdir(parents=True,exist_ok=True);self.db=self.root/"queue.sqlite3";self.stop=threading.Event();self.wake=threading.Event();self.lockfile=(self.root/"queue.lock").open("a+b");self.lockfile.seek(0,2)
        if self.lockfile.tell()==0:self.lockfile.write(b"0");self.lockfile.flush()
        self.lockfile.seek(0)
        try:
            if os.name=="nt":
                import msvcrt;msvcrt.locking(self.lockfile.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl;fcntl.flock(self.lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except Exception:self.lockfile.close();raise RuntimeError("queue already owned by another local workbench")
        with self.connect() as d:
            d.execute("PRAGMA journal_mode=WAL");d.execute("CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,mode TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,error_code TEXT)")
            d.execute("UPDATE job SET state='INTERRUPTED',error_code='server_interrupted',updated=? WHERE state='RUNNING'",(time.time(),))
        self.thread=threading.Thread(target=self.loop,name="p2-job-queue",daemon=True);self.thread.start()
    @contextmanager
    def connect(self):
        d=sqlite3.connect(self.db,timeout=5);d.row_factory=sqlite3.Row
        try:
            with d:yield d
        finally:d.close()
    def create(self,mode,request_id):
        if mode not in MODES or type(request_id) is not str or not REQUEST_ID.fullmatch(request_id):raise ValueError("invalid_request")
        with self.connect() as d:
            d.execute("BEGIN IMMEDIATE");row=d.execute("SELECT * FROM job WHERE request_id=?",(request_id,)).fetchone()
            if row:
                if row["mode"]!=mode:raise QueueConflict()
                return dict(row),False
            if d.execute("SELECT count(*) FROM job WHERE state IN ('QUEUED','RUNNING')").fetchone()[0]>=8:raise QueueFull()
            now=time.time();i=uuid.uuid4().hex;d.execute("INSERT INTO job VALUES(?,?,?,?,?,?,NULL)",(i,request_id,mode,"QUEUED",now,now));row=d.execute("SELECT * FROM job WHERE id=?",(i,)).fetchone()
        self.wake.set();return dict(row),True
    def list(self):
        with self.connect() as d:return [dict(r) for r in d.execute("SELECT id,mode,state,created,updated,error_code FROM job ORDER BY created DESC LIMIT 50")]
    def get(self,i):
        if not JOB_ID.fullmatch(i):return None
        with self.connect() as d:row=d.execute("SELECT id,mode,state,created,updated,error_code FROM job WHERE id=?",(i,)).fetchone()
        if not row:return None
        job=dict(row);db=self.root/i/"workflow.sqlite3";job["tasks"]=[];job["run_id"]=None
        if db.exists():
            try:
                with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as c:
                    c.row_factory=sqlite3.Row;run=c.execute("SELECT run_id,status FROM run LIMIT 1").fetchone()
                    if run:
                        job["run_id"]=run["run_id"];job["run_state"]=run["status"]
                        job["tasks"]=[dict(t) for t in c.execute("SELECT task_key,status,fence,attempt_count FROM task WHERE run_id=? ORDER BY CASE task_key WHEN 'policy' THEN 1 WHEN 'inventory_before' THEN 2 WHEN 'reserve' THEN 3 ELSE 4 END",(run["run_id"],))]
            except sqlite3.OperationalError:pass
        job["evidence_available"]=(self.root/i/"result.json").is_file()
        if job["evidence_available"]:
            proof=self.evidence(i);job["booked"]=proof["booked"];job["qa"]={k:v["qa_status"] for k,v in proof["qa"]["checks"].items()};job["combined_qa"]=proof["qa"]["qa_status"]
        return job
    def evidence(self,i):
        if not JOB_ID.fullmatch(i):return None
        p=self.root/i/"result.json"
        if not p.is_file():return None
        raw=json.loads(p.read_text(encoding="utf8"));return {k:raw[k] for k in ("run_id","mode","booked","qa","run_status","tasks","attempts","effects","audit_events","stale_probes","crashes","elapsed_seconds")}
    def loop(self):
        while not self.stop.is_set():
            with self.connect() as d:
                d.execute("BEGIN IMMEDIATE");row=d.execute("SELECT * FROM job WHERE state='QUEUED' ORDER BY created,id LIMIT 1").fetchone()
                if row:d.execute("UPDATE job SET state='RUNNING',updated=? WHERE id=?",(time.time(),row["id"]))
            if not row:self.wake.wait(.2);self.wake.clear();continue
            i,mode=row["id"],row["mode"];out=self.root/i;service=None
            try:
                out.mkdir(exist_ok=False)
                for n in ("replay-reservation-normal.json","replay-reservation-fault.json"):
                    if not _verify_replay_source(ROOT/"fixtures"/n,DEFAULT_REPLAY_ROOT):raise RuntimeError("frozen_replay_dependency_changed")
                service,base=_start_replay_service(DEFAULT_REPLAY_ROOT)
                with Store(out/"workflow.sqlite3") as store:case=_execute_one(store,out/"workflow.sqlite3",base,DEFAULT_REPLAY_ROOT,out,{"index":1,"mode":mode,"interruptions":["reserve_post_response_pre_receipt"]},.8)
                p=out/"result.tmp";p.write_text(json.dumps(case,ensure_ascii=False,indent=2)+"\n",encoding="utf8");p.replace(out/"result.json")
                state=case["run_status"] if case["run_status"] in {"SUCCEEDED","BLOCKED"} else "ERROR";err=None if state in {"SUCCEEDED","BLOCKED"} else "unexpected_run_state"
            except Exception as exc:
                state,err="ERROR","execution_failed"
                if out.is_dir():(out/"error.json").write_text(json.dumps({"type":type(exc).__name__}),encoding="utf8")
            finally:
                if service is not None:
                    service.terminate()
                    try:service.wait(timeout=5)
                    except subprocess.TimeoutExpired:service.kill();service.wait(timeout=5)
            with self.connect() as d:d.execute("UPDATE job SET state=?,error_code=?,updated=? WHERE id=?",(state,err,time.time(),i))
    def close(self):
        self.stop.set();self.wake.set();self.thread.join(20)
        if not self.thread.is_alive():self.lockfile.close()

# Handler is deliberately local, no CORS, bounded JSON and no arbitrary URLs or paths.
def create_server(root:Path,port:int=8890):
    queue=JobQueue(root);page=(Path(__file__).parent/"p2_workbench.html").read_bytes()
    class Handler(BaseHTTPRequestHandler):
        def host(self):
            h=self.headers.get_all("Host",[])
            if len(h)!=1:return None
            val=h[0].lower().strip();return val if val in {f"localhost:{self.server.server_port}",f"127.0.0.1:{self.server.server_port}"} else None
        def send(self,status,payload,ctype="application/json; charset=utf-8"):
            raw=payload if type(payload) is bytes else json.dumps(payload,ensure_ascii=False).encode("utf8");self.send_response(status);self.send_header("Content-Type",ctype);self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'");self.send_header("X-Frame-Options","DENY");self.end_headers();self.wfile.write(raw)
        def do_GET(self):
            if not self.host():return self.send(403,{"error":"host_not_allowed"})
            path=urlsplit(self.path).path
            if path=="/":return self.send(200,page,"text/html; charset=utf-8")
            if path=="/health":return self.send(200,{"status":"ok","mode":"local-synthetic-workbench"})
            if path=="/api/jobs":return self.send(200,{"jobs":queue.list()})
            match=re.fullmatch(r"/api/jobs/([0-9a-f]{32})(/evidence)?",path)
            if match:
                i=match.group(1);result=queue.evidence(i) if match.group(2) else queue.get(i)
                return self.send(200,result) if result else self.send(404,{"error":"not_found"})
            return self.send(404,{"error":"not_found"})
        def reject_post(self,status,error):
            # On Windows closing with unread bounded request bytes can reset the
            # connection before the rejection arrives. Discard only a declared
            # small body, with timeout; never parse or execute rejected requests.
            lengths=self.headers.get_all("Content-Length",[])
            if len(lengths)==1 and lengths[0].isdigit() and 0<int(lengths[0])<=1024 and not self.headers.get("Transfer-Encoding"):
                try:self.connection.settimeout(2);self.rfile.read(int(lengths[0]))
                except OSError:pass
            return self.send(status,{"error":error})
        def do_POST(self):
            host=self.host()
            if not host:return self.reject_post(403,"host_not_allowed")
            if self.headers.get_all("Origin",[])!=[f"http://{host}"] or self.headers.get("Sec-Fetch-Site","") not in {"","same-origin"}:return self.reject_post(403,"origin_not_allowed")
            if self.path!="/api/jobs":return self.reject_post(404,"not_found")
            if self.headers.get_all("Content-Type",[])!=["application/json"] or self.headers.get("Transfer-Encoding"):return self.reject_post(415,"json_required")
            lengths=self.headers.get_all("Content-Length",[])
            if len(lengths)!=1 or not lengths[0].isdigit() or not 1<=int(lengths[0])<=1024:return self.reject_post(400,"invalid_length")
            try:
                self.connection.settimeout(2)
                raw=self.rfile.read(int(lengths[0]))
                if len(raw)!=int(lengths[0]):raise ValueError()
                value=json.loads(raw)
                if type(value) is not dict or set(value)!={"mode","request_id"} or type(value["mode"]) is not str:raise ValueError()
                job,created=queue.create(value["mode"],value["request_id"])
                return self.send(201 if created else 200,{"id":job["id"],"state":job["state"],"created":created})
            except QueueConflict:return self.send(409,{"error":"request_id_conflict"})
            except QueueFull:return self.send(429,{"error":"queue_full"})
            except OSError:return self.send(400,{"error":"request_timeout"})
            except (ValueError,TypeError,UnicodeDecodeError):return self.send(400,{"error":"invalid_request"})
        def do_OPTIONS(self):return self.send(405,{"error":"method_not_allowed"})
        def log_message(self,*args):pass
    class Server(ThreadingHTTPServer):request_queue_size=32
    try:server=Server(("127.0.0.1",port),Handler);server.jobs=queue;return server
    except Exception:queue.close();raise

def main():
    p=argparse.ArgumentParser();p.add_argument("--port",type=int,default=8890);p.add_argument("--data",type=Path,default=Path("data/p2-workbench"));a=p.parse_args();server=create_server(a.data,a.port);print(f"P2 workbench http://127.0.0.1:{server.server_port}/",flush=True)
    try:server.serve_forever()
    finally:server.server_close();server.jobs.close()
if __name__=="__main__":main()
