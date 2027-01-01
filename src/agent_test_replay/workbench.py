"""Local, dependency-free web workbench with durable run history."""





import json


import sqlite3


import threading


import uuid


from dataclasses import asdict, replace


from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


from pathlib import Path





from .core import Scenario


from .replay import execute_fresh, load_scenario, scenario_from_json


from .shrink import shrink, shrink_json


from .safe_log import make_logger
from .evidence_packet import build_packet
from .evidence_batch import summarize_batch
from urllib.parse import urlsplit, parse_qs








ROOT = Path(__file__).resolve().parents[2]


SAMPLES = ROOT / "samples"


PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Agent Test Replay 工作台</title>


<style>body{font:15px system-ui;margin:0;background:#f4f6fa;color:#172033}header{background:#18243a;color:white;padding:18px 4vw}main{max-width:1200px;margin:20px auto;padding:0 16px;display:grid;grid-template-columns:1fr 1fr;gap:16px}.card{background:white;border:1px solid #dce2ec;border-radius:10px;padding:16px}textarea{width:100%;height:350px;font:13px ui-monospace;box-sizing:border-box}button,select{padding:9px 13px;margin:5px;border:1px solid #bbc6d8;border-radius:6px;background:#fff;cursor:pointer}button.primary{background:#315fc2;color:#fff;border:0}.wide{grid-column:1/-1}.timeline{border-left:2px solid #a9bbdf;padding-left:12px}.item{margin:12px 0;padding:9px;background:#f5f7fb;border-radius:6px}.bad{color:#ad2433}.ok{color:#14734b}pre{white-space:pre-wrap;overflow-wrap:anywhere}@media(max-width:800px){main{display:block}.card{margin-bottom:12px}}</style>


<header><b>Agent Test Replay</b>　跨系统场景执行、故障回放与证据工作台 <a style="color:white" href="/workbench-v2/">新版证据工作台</a></header><main>


<section class="card"><h3>选择目标与样例</h3><select id="target"><option value="order">订单流程</option><option value="document">文档 REST</option></select><select id="sample"><option value="fault">人工故障场景</option><option value="normal">正常场景</option><option value="noisy">含无关步骤的故障</option></select><button id="load">载入样例</button><p>编辑 JSON 操作序列与初始状态，然后执行。</p><button class="primary" id="run">执行场景</button><button id="replay">回放选中运行</button><button id="shrink">缩减失败场景</button><span id="msg"></span></section>


<section class="card"><h3>场景编辑器</h3><textarea id="scenario" spellcheck="false"></textarea></section>


<section class="card wide"><h3>运行时间线 / 报告</h3><div id="result">选择样例后运行。</div></section><section class="card wide"><h3>持久化运行历史</h3><button id="refresh">刷新</button><div id="history"></div></section></main>


<script>let selected=null;const $=x=>document.getElementById(x);async function api(path,body){let r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});let j=await r.json();if(!r.ok)throw Error(j.error||r.status);return j}function setmsg(s){$('msg').textContent=s}async function load(){let t=$('target').value,s=$('sample').value;let name=t==='order'?(s==='normal'?'late_payment_normal.json':s==='noisy'?'late_payment_noisy_fault.json':'late_payment_fault.json'):(s==='normal'?'document_normal.json':s==='noisy'?'document_noisy_fault.json':'document_fault.json');$('scenario').value=JSON.stringify(await api('/api/sample/'+name),null,2)}function render(run){selected=run.run_id||run.id;let html='<b class="'+(run.status==='PASSED'?'ok':run.status==='VIOLATION'?'bad':'')+'">'+run.status+'</b>　运行 '+selected+(run.replay_matches===undefined?'':'　回放指纹：'+(run.replay_matches?'匹配':'不匹配'))+'<div class="timeline">';for(let s of (run.steps||[]))html+='<div class="item"><b>'+s.operation_id+' · '+s.kind+'</b> — '+s.outcome+(s.error?'<div class="bad">'+s.error+'</div>':'')+'<pre>'+JSON.stringify(s.result||{},null,2)+'</pre></div>';html+='</div><h4>约束 / 指纹 / 最终状态</h4><pre>'+JSON.stringify({violations:run.violations,fingerprint:run.fingerprint,final_state:run.final_state,events:run.events},null,2)+'</pre>';if(run.reduced_scenario)html+='<h4>缩减前后</h4><pre>'+JSON.stringify({before:run.original_length,after:run.reduced_length,attempts:run.attempt_count,scenario:run.reduced_scenario},null,2)+'</pre>';if(run.diagnosis)html+='<h4>诊断证据</h4><pre>'+JSON.stringify(run.diagnosis,null,2)+'</pre>';$('result').innerHTML=html}async function refresh(){let h=await api('/api/history');$('history').innerHTML=h.map(x=>'<div class="item"><button data-id="'+x.id+'">打开</button> <b>'+x.status+'</b> '+x.target_id+' · '+x.kind+' · '+x.created_at+'</div>').join('');document.querySelectorAll('[data-id]').forEach(b=>b.onclick=async()=>render(await api('/api/runs/'+b.dataset.id)))}$('load').onclick=()=>load().catch(e=>setmsg(e.message));$('run').onclick=async()=>{try{let x=await api('/api/run',{scenario:JSON.parse($('scenario').value)});render(x);setmsg('已保存')}catch(e){setmsg(e.message)}};$('replay').onclick=async()=>{try{render(await api('/api/runs/'+selected+'/replay',{}))}catch(e){setmsg(e.message)}};$('shrink').onclick=async()=>{try{render(await api('/api/runs/'+selected+'/shrink',{}))}catch(e){setmsg(e.message)}};$('refresh').onclick=()=>refresh().catch(e=>setmsg(e.message));load();refresh();</script></html>'''








class RunStore:


    def __init__(self, path: str | Path) -> None:


        self.path = str(path)


        self.lock = threading.Lock()


        with sqlite3.connect(self.path) as db:


            db.execute("PRAGMA journal_mode=WAL")


            db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, target_id TEXT, kind TEXT, status TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, payload TEXT NOT NULL)")





    def save(self, kind: str, scenario: Scenario, run: dict) -> str:


        identity = str(uuid.uuid4())


        payload = {"scenario": asdict(scenario), "run": run}


        with self.lock, sqlite3.connect(self.path, timeout=10) as db:


            db.execute("INSERT INTO runs(id,target_id,kind,status,payload) VALUES(?,?,?,?,?)",


                       (identity, scenario.target_id, kind, run["status"], json.dumps(payload, ensure_ascii=False)))


        return identity





    def get(self, identity: str) -> dict:


        with self.lock, sqlite3.connect(self.path, timeout=10) as db:


            row = db.execute("SELECT payload FROM runs WHERE id=?", (identity,)).fetchone()


        if not row:


            raise KeyError("run not found")


        return json.loads(row[0])





    def history(self) -> list[dict]:


        with self.lock, sqlite3.connect(self.path, timeout=10) as db:


            db.row_factory = sqlite3.Row


            return [dict(row) for row in db.execute("SELECT id,target_id,kind,status,created_at FROM runs ORDER BY created_at DESC,rowid DESC LIMIT 100")]








def _run_dict(run) -> dict:


    return asdict(run)








def make_handler(store: RunStore):


    logger = make_logger("workbench")


    class Handler(BaseHTTPRequestHandler):


        def log_message(self, fmt, *args):


            pass





        def send(self, status: int, value) -> None:


            body = value.encode() if isinstance(value, str) else json.dumps(value, ensure_ascii=False).encode()


            self.send_response(status)


            self.send_header("Content-Type", "text/html; charset=utf-8" if isinstance(value, str) else "application/json; charset=utf-8")


            self.send_header("Content-Length", str(len(body)))


            self.end_headers(); self.wfile.write(body)





        def body(self):


            length = int(self.headers.get("Content-Length", "0"))


            if length <= 0 or length > 1_000_000:


                raise ValueError("request body size invalid")


            return json.loads(self.rfile.read(length))





        def do_GET(self):


            try:


                if self.path == "/": self.send(200, PAGE)


                elif self.path in {"/workbench-v2/", "/workbench-v2/index.html", "/workbench-v2/style.css", "/workbench-v2/viewmodel.js", "/workbench-v2/api-adapter.js", "/workbench-v2/app.js"}:

                    name = self.path.rsplit("/", 1)[-1] or "index.html"

                    asset = Path(__file__).with_name("workbench_v2") / name

                    data = asset.read_bytes()

                    kind = {"html":"text/html","css":"text/css","js":"application/javascript"}[name.rsplit(".",1)[-1]]

                    self.send_response(200)

                    self.send_header("Content-Type", kind + "; charset=utf-8")

                    self.send_header("Content-Length", str(len(data)))

                    self.send_header("X-Content-Type-Options", "nosniff")

                    self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")

                    self.end_headers()

                    self.wfile.write(data)

                elif urlsplit(self.path).path == "/api/evidence":
                    params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    if set(params) - {"original_id", "replay_id", "shrink_id"} or "original_id" not in params or any(len(v)!=1 or not v[0].strip() for v in params.values()):
                        raise ValueError("evidence requires one original_id and optional unique replay_id/shrink_id")
                    def evidence_run(key):
                        if key not in params: return None
                        identity = params[key][0]
                        record = store.get(identity)
                        value = dict(record["run"]); value["run_id"] = identity
                        for field in ("scenario_id","target_id","adapter_version","seed"):
                            if field not in value and field in record["scenario"]: value[field] = record["scenario"][field]
                        return value
                    packet = build_packet(evidence_run("original_id"), evidence_run("replay_id"), evidence_run("shrink_id"))
                    packet["provenance"] = "caller-selected run IDs; field comparison only; server parent lineage is not recorded"
                    self.send(200, packet)
                elif self.path.startswith("/api/sample/"):


                    name = self.path.rsplit("/",1)[-1]


                    if name not in {p.name for p in SAMPLES.glob("*.json")}: raise ValueError("unknown sample")


                    self.send(200, json.loads((SAMPLES/name).read_text(encoding="utf-8")))


                elif self.path == "/api/history": self.send(200, store.history())


                elif self.path.startswith("/api/runs/"):


                    self.send(200, store.get(self.path.rsplit("/",1)[-1]))


                elif self.path == "/health": self.send(200, {"status":"ok"})


                else: self.send(404, {"error":"not found"})


            except (ValueError, KeyError, json.JSONDecodeError) as exc: self.send(400, {"error":str(exc)})





        def do_POST(self):


            try:


                data = self.body()


                if self.path == "/api/evidence/batch":
                    if not isinstance(data, dict) or set(data) != {"cases"} or not isinstance(data["cases"], list) or len(data["cases"]) > 50:
                        raise ValueError("batch requires a cases list with at most 50 entries")
                    def batch_record(identity):
                        if not isinstance(identity, str) or not identity.strip() or identity != identity.strip() or len(identity) > 256:
                            raise ValueError("invalid run ID")
                        record = store.get(identity)
                        value = dict(record["run"]); value["run_id"] = identity
                        for field in ("scenario_id","target_id","adapter_version","seed"):
                            if field not in value and field in record["scenario"]: value[field] = record["scenario"][field]
                        return value
                    rows = []
                    for case in data["cases"]:
                        if not isinstance(case, dict):
                            rows.append(None)
                            continue
                        cid = case.get("case_id")
                        if set(case) - {"case_id", "original_id", "replay_id", "shrink_id"} or "original_id" not in case:
                            rows.append({"case_id": cid, "packet": None})
                            continue
                        try:
                            original = batch_record(case["original_id"])
                            replayed = batch_record(case["replay_id"]) if "replay_id" in case else None
                            shrunk = batch_record(case["shrink_id"]) if "shrink_id" in case else None
                            packet = build_packet(original, replayed, shrunk)
                        except (ValueError, KeyError):
                            packet = None
                        rows.append({"case_id": cid, "packet": packet})
                    result = summarize_batch(rows)
                    result["provenance"] = "caller-selected run IDs; field comparison only; server parent lineage is not recorded"
                    self.send(200, result)

                elif self.path == "/api/run":


                    scenario = scenario_from_json(data["scenario"])


                    run = execute_fresh(scenario); value = _run_dict(run)


                    value["run_id"] = store.save("execute", scenario, value)


                    self.send(200, value)


                elif self.path.startswith("/api/runs/") and self.path.endswith("/replay"):


                    identity = self.path.split("/")[3]; saved = store.get(identity)


                    scenario = scenario_from_json(saved["scenario"])


                    run = execute_fresh(scenario); value = _run_dict(run)


                    value["replay_matches"] = run.status == saved["run"]["status"] and list(run.fingerprint) == saved["run"]["fingerprint"]


                    value["run_id"] = store.save("replay", scenario, value); self.send(200, value)


                elif self.path.startswith("/api/runs/") and self.path.endswith("/shrink"):


                    identity = self.path.split("/")[3]; saved = store.get(identity)


                    scenario = scenario_from_json(saved["scenario"]); result = shrink(scenario); value = shrink_json(result)


                    value["status"] = "REDUCED"; value["violations"] = list(result.fingerprint)


                    value["fingerprint"] = list(result.fingerprint); value["steps"] = []


                    value["reduced_scenario"] = asdict(result.reduced)


                    value["run_id"] = store.save("shrink", result.reduced, value); self.send(200, value)


                else: self.send(404, {"error":"not found"})


            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:


                self.send(400, {"error":str(exc)})


            except Exception as exc:


                logger.error("request_failed", extra={"fields":{"path":self.path,"error_type":type(exc).__name__}})


                self.send(500, {"error":"request failed"})





    return Handler








def serve(host: str = "127.0.0.1", port: int = 8765, db_path: str = "agent-test-replay-workbench.db") -> None:


    server = ThreadingHTTPServer((host, port), make_handler(RunStore(db_path)))


    print(f"Agent Test Replay: http://{host}:{port}", flush=True)


    try: server.serve_forever()


    except KeyboardInterrupt: pass


    finally: server.server_close()











