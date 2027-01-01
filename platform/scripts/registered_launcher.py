"""Owned Windows launcher for the registered synthetic workbench.

No process-name or PID-based killing. Stop uses a nonce-bound local file read
only by the child created by this launcher. Direct P4/registered CLI unaffected.
"""
from __future__ import annotations
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from contextlib import contextmanager
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/"src"
MODE="stage1-registered-synthetic-only"
TOKEN=re.compile(r"[0-9a-f]{64}")
ATTEMPT=re.compile(r"[0-9a-f]{32}")
STATE_ROOT=ROOT/"data"/"registered-launcher"


class LaunchError(RuntimeError):
    pass


def atomic(path,value):
    temporary=path.with_name(path.name+".tmp-"+secrets.token_hex(8))
    temporary.write_text(json.dumps(value,sort_keys=True,separators=(",",":")),encoding="utf8")
    temporary.replace(path)


def read_json(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size>8192:return None
        value=json.loads(path.read_bytes())
        return value if type(value) is dict else None
    except (OSError,ValueError,TypeError,RecursionError):return None


def owner_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def port_dir(port):
    if type(port) is not int or not 1024<=port<=65535:raise LaunchError("Port must be 1024 through 65535.")
    path=STATE_ROOT/str(port)
    if STATE_ROOT.is_symlink() or STATE_ROOT.resolve()!=STATE_ROOT or path.is_symlink() or path.resolve()!=path:
        raise LaunchError("Invalid launcher control directory.")
    path.mkdir(parents=True,exist_ok=True)
    if path.resolve()!=path:raise LaunchError("Invalid launcher control directory.")
    return path


def attempt_path(base,attempt):
    if type(attempt) is not str or not ATTEMPT.fullmatch(attempt):raise LaunchError("Invalid launcher attempt identity.")
    path=base/attempt
    if path.is_symlink() or path.resolve()!=base.resolve()/attempt:raise LaunchError("Invalid launcher attempt directory.")
    return path


@contextmanager
def lock(base):
    path=base/"control.lock"
    if path.is_symlink():raise LaunchError("Invalid launcher lock.")
    with path.open("a+b") as f:
        f.seek(0,2)
        if f.tell()==0:f.write(b"0");f.flush()
        f.seek(0)
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:raise LaunchError("Another launcher operation is active; retry shortly.") from exc
        try:yield
        finally:
            f.seek(0)
            if os.name=="nt":msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f,fcntl.LOCK_UN)


def load_active(base,port):
    record=base/"active.json"
    value=read_json(record)
    if value is None:
        if record.exists() or record.is_symlink():raise LaunchError("Invalid launcher ownership record; no process was touched.")
        return None
    if (set(value)!={"schema_version","port","pid","token","attempt","data_dir"} or type(value["schema_version"]) is not int or value["schema_version"]!=1
            or type(value["port"]) is not int or value["port"]!=port or type(value["pid"]) is not int or value["pid"]<=0
            or type(value["token"]) is not str or not TOKEN.fullmatch(value["token"])
            or type(value["data_dir"]) is not str):
        raise LaunchError("Launcher ownership record is invalid; no process was touched.")
    attempt_path(base,value["attempt"])
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def fetch_local(port,path,max_bytes):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    try:
        with opener.open(f"http://127.0.0.1:{port}{path}",timeout=2) as response:
            raw=response.read(max_bytes+1)
            if response.status!=200 or len(raw)>max_bytes:return None
            return raw
    except (OSError,urllib.error.URLError,ValueError):return None


def challenge_proof(token,challenge,port,pid):
    # Domain-separated HMAC: a public health hash or captured old proof cannot
    # prove ownership of a fresh random challenge.
    message=f"registered-launcher-v1:{challenge}:{port}:{pid}".encode("ascii")
    return hmac.new(bytes.fromhex(token),message,hashlib.sha256).hexdigest()


def owns_health(owner):
    raw=fetch_local(owner["port"],"/health",4096)
    if not raw:return False
    try:
        h=json.loads(raw)
        if h!={"status":"ok","mode":MODE,"launcher_instance":owner_digest(owner["token"])}:return False
        challenge=secrets.token_hex(32)
        reply=fetch_local(owner["port"],"/launcher-proof/"+challenge,4096)
        if not reply:return False
        proof=json.loads(reply)
        if (type(proof) is not dict or set(proof)!={"challenge","pid","proof"}
                or proof["challenge"]!=challenge or type(proof["pid"]) is not int or proof["pid"]!=owner["pid"]
                or type(proof["proof"]) is not str or not TOKEN.fullmatch(proof["proof"])):return False
        return hmac.compare_digest(proof["proof"],challenge_proof(owner["token"],challenge,owner["port"],owner["pid"]))
    except (ValueError,TypeError,KeyError):return False


def page_ok(port):
    raw=fetch_local(port,"/",262144)
    return raw is not None and b"STAGE 1" in raw and b"registered-synthetic-evidence-v1" in raw


def port_free(port):
    try:
        with socket.socket() as s:
            if os.name=="nt" and hasattr(socket,"SO_EXCLUSIVEADDRUSE"):s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            s.bind(("127.0.0.1",port))
        return True
    except OSError:return False


def check_runtime():
    if sys.version_info<(3,11):raise LaunchError("Python 3.11 or newer is required. Install it manually; no installation was attempted.")
    if not (SRC/"agent_reliability_poc"/"registered_workbench.py").is_file():
        raise LaunchError("Missing local source/runtime module. Use a complete checkout; no installation was attempted.")
    sys.path.insert(0,str(SRC))
    try:from agent_reliability_poc.registered_workbench import create_registered_server
    except (ImportError,ModuleNotFoundError) as exc:
        raise LaunchError("Missing runtime dependency or source module. Install the documented requirements manually; no installation was attempted.") from exc
    return create_registered_server


def show_ready(owner,no_browser,already=False):
    url=f"http://127.0.0.1:{owner['port']}/"
    print(json.dumps({"status":"already_running" if already else "started","pid":owner["pid"],"url":url,"health":200,"page":200}))
    if not no_browser:
        try:webbrowser.open(url,new=2)
        except Exception:print("Browser did not open automatically. Open the printed local URL manually.",file=sys.stderr)


def start(port,data,no_browser):
    check_runtime()
    base=port_dir(port)
    path=Path(data);path=(path if path.is_absolute() else ROOT/path).resolve()
    with lock(base):
        previous=load_active(base,port)
        if previous and owns_health(previous) and page_ok(port):
            if Path(previous["data_dir"])!=path:raise LaunchError("This port already has an owned instance using a different data directory. Stop it first.")
            show_ready(previous,no_browser,True);return
        if not port_free(port):raise LaunchError(f"Port {port} is occupied by another or unverified listener. Nothing was stopped. Choose a free port.")
        token=secrets.token_hex(32);attempt=secrets.token_hex(16);folder=attempt_path(base,attempt);folder.mkdir()
        env={**os.environ,"PYTHONPATH":str(SRC),"ATR_LAUNCH_TOKEN":token,"ATR_LAUNCH_ATTEMPT":attempt}
        command=[sys.executable,str(Path(__file__).resolve()),"child","--port",str(port),"--data",str(path)]
        flags=(subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=="nt" else 0
        with (folder/"stdout.txt").open("wb") as out,(folder/"stderr.txt").open("wb") as err:
            proc=subprocess.Popen(command,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=out,stderr=err,creationflags=flags,
                                  start_new_session=os.name!="nt")
        owner={"schema_version":1,"port":port,"pid":proc.pid,"token":token,"attempt":attempt,"data_dir":str(path)}
        deadline=time.monotonic()+20
        try:
            while time.monotonic()<deadline:
                if proc.poll() is not None:
                    failure=read_json(folder/"failure.json")
                    reason=failure.get("reason") if failure else "child exited before readiness"
                    raise LaunchError(f"Registered service did not start: {reason}. No other listener was stopped.")
                ready=read_json(folder/"ready.json")
                if ready=={"pid":proc.pid,"port":port,"instance":owner_digest(token)} and owns_health(owner) and page_ok(port):
                    atomic(base/"active.json",owner)
                    show_ready(owner,no_browser);return
                time.sleep(.15)
            raise LaunchError("Owned service did not report health/page readiness in 20 seconds.")
        except Exception:
            # Popen is the exact process handle created above, never a PID lookup.
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:pass
            raise


def stop(port):
    base=port_dir(port)
    with lock(base):
        owner=load_active(base,port)
        if owner is None:
            raise LaunchError("No launcher-owned instance recorded for this port. Nothing was stopped.")
        folder=attempt_path(base,owner["attempt"])
        stopped=read_json(folder/"stopped.json")
        if stopped=={"pid":owner["pid"],"instance":owner_digest(owner["token"]),"status":"stopped"}:
            print(json.dumps({"status":"already_stopped","pid":owner["pid"],"port":port}));return
        if not owns_health(owner):
            raise LaunchError("The recorded instance is not verified at this port. No process was stopped.")
        atomic(folder/"stop.json",{"pid":owner["pid"],"token":owner["token"]})
        deadline=time.monotonic()+75
        while time.monotonic()<deadline:
            if read_json(folder/"stopped.json")=={"pid":owner["pid"],"instance":owner_digest(owner["token"]),"status":"stopped"}:
                print(json.dumps({"status":"stopped","pid":owner["pid"],"port":port}));return
            time.sleep(.2)
        raise LaunchError("Owned service has not confirmed shutdown (possibly finishing a run). No process was forcibly terminated.")


def child(port,data):
    # Child entry is internal: a valid launcher-created local attempt is required.
    token=os.environ.pop("ATR_LAUNCH_TOKEN",None);attempt=os.environ.pop("ATR_LAUNCH_ATTEMPT",None)
    if type(token) is not str or not TOKEN.fullmatch(token):raise LaunchError("Missing owned launcher control capability.")
    folder=attempt_path(port_dir(port),attempt)
    if not folder.is_dir() or (folder/"ready.json").exists():raise LaunchError("Invalid child launch attempt.")
    instance=owner_digest(token);server=None;done=threading.Event()
    try:
        create=check_runtime()
        def prove(challenge):
            return {"challenge":challenge,"pid":os.getpid(),"proof":challenge_proof(token,challenge,port,os.getpid())}
        server=create(Path(data),port,launcher_instance=instance,launcher_proof=prove)
        def watch():
            while not done.wait(.15):
                if read_json(folder/"stop.json")=={"pid":os.getpid(),"token":token}:
                    server.shutdown();return
        monitor=threading.Thread(target=watch,daemon=True);monitor.start()
        atomic(folder/"ready.json",{"pid":os.getpid(),"port":port,"instance":instance})
        server.serve_forever()
        server.server_close();server.jobs.close()
        atomic(folder/"stopped.json",{"pid":os.getpid(),"instance":instance,"status":"stopped"})
    except Exception as exc:
        # Store a bounded reason code, not exception paths/raw local logs.
        reason="port unavailable or data directory already owned" if isinstance(exc,(OSError,RuntimeError)) else "runtime startup or shutdown error"
        atomic(folder/"failure.json",{"reason":reason,"exception_type":type(exc).__name__})
        if server is not None:
            try:server.server_close();server.jobs.close()
            except Exception:pass
        raise
    finally:done.set()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["start","stop","child"])
    parser.add_argument("--port",type=int,default=8893)
    parser.add_argument("--data",default="data/registered-panel")
    parser.add_argument("--no-browser",action="store_true")
    a=parser.parse_args()
    try:
        if a.action=="start":start(a.port,a.data,a.no_browser)
        elif a.action=="stop":stop(a.port)
        else:child(a.port,a.data)
    except (LaunchError,OSError,ValueError) as exc:
        print(str(exc),file=sys.stderr);raise SystemExit(1)


if __name__=="__main__":main()
