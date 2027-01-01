"""Isolated V5 workbench for local HTTP and captured agent-tool traces."""

import argparse
import json
import re
import sqlite3
import threading
import uuid
from dataclasses import asdict, replace
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .core import Operation, Scenario
from .http_contract import HTTP_ADAPTER_VERSION, import_openapi, validate_target_spec
from .replay import execute_fresh, scenario_from_json
from .reservation_service import SyntheticReservationService
from .reservation_agent import run_deterministic_reservation_agent
from .safe_log import redact
from .shrink import shrink, shrink_json


ROOT = Path(__file__).resolve().parents[2]
OPENAPI_PATH = ROOT / "samples" / "reservation-tools-openapi.json"
MAX_API_BODY = 2 * 1024 * 1024
DEFAULT_PORT = 8766
BUILTIN_MODES = {"http-reservation-faulty": "faulty", "http-reservation-normal": "normal"}


class V5Store:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS targets (target_id TEXT PRIMARY KEY, name TEXT NOT NULL, spec TEXT NOT NULL, updated_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, target_id TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, parent_id TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL)")

    def save_target(self, target: dict) -> None:
        validate_target_spec(target)
        with self.lock, sqlite3.connect(self.path, timeout=10) as db:
            db.execute("INSERT INTO targets VALUES(?,?,?,?) ON CONFLICT(target_id) DO UPDATE SET name=excluded.name,spec=excluded.spec,updated_at=excluded.updated_at",
                       (target["target_id"], target["name"], json.dumps(target, ensure_ascii=False),
                        datetime.now(timezone.utc).isoformat()))

    def get_target(self, identity: str) -> dict:
        with self.lock, sqlite3.connect(self.path, timeout=10) as db:
            row = db.execute("SELECT spec FROM targets WHERE target_id=?", (identity,)).fetchone()
        if row is None:
            raise KeyError("target not found")
        return validate_target_spec(json.loads(row[0]))

    def targets(self) -> list[dict]:
        with self.lock, sqlite3.connect(self.path, timeout=10) as db:
            rows = db.execute("SELECT spec FROM targets ORDER BY name,target_id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def save_run(self, kind: str, scenario: Scenario, run: dict,
                 parent_id: str | None = None, extra: dict | None = None) -> str:
        identity = str(uuid.uuid4())
        payload = {"scenario": asdict(scenario), "run": run, "extra": extra or {}}
        with self.lock, sqlite3.connect(self.path, timeout=10) as db:
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                       (identity, scenario.target_id, kind, run["status"], parent_id,
                        datetime.now(timezone.utc).isoformat(), json.dumps(redact(payload), ensure_ascii=False)))
        return identity

    def get_run(self, identity: str) -> dict:
        with self.lock, sqlite3.connect(self.path, timeout=10) as db:
            row = db.execute("SELECT run_id,target_id,kind,status,parent_id,created_at,payload FROM runs WHERE run_id=?",
                             (identity,)).fetchone()
        if row is None:
            raise KeyError("run not found")
        return {"run_id": row[0], "target_id": row[1], "kind": row[2], "status": row[3],
                "parent_id": row[4], "created_at": row[5], **json.loads(row[6])}

    def history(self) -> list[dict]:
        with self.lock, sqlite3.connect(self.path, timeout=10) as db:
            rows = db.execute("SELECT run_id,target_id,kind,status,parent_id,created_at FROM runs ORDER BY rowid DESC LIMIT 100").fetchall()
        return [{"run_id": row[0], "target_id": row[1], "kind": row[2], "status": row[3],
                 "parent_id": row[4], "created_at": row[5]} for row in rows]


def _scenario_from_request(target: dict, raw: dict) -> Scenario:
    if type(raw) is not dict or set(raw) != {"scenario_id", "seed", "operations"}:
        raise ValueError("scenario editor requires scenario_id, seed, and operations")
    if not isinstance(raw["scenario_id"], str) or not raw["scenario_id"]:
        raise ValueError("scenario_id is required")
    if type(raw["seed"]) is not int or raw["seed"] < 0:
        raise ValueError("seed must be a nonnegative integer")
    if type(raw["operations"]) is not list:
        raise ValueError("operations must be a list")
    operations = []
    for item in raw["operations"]:
        if type(item) is not dict or set(item) != {"operation_id", "endpoint_id", "path_params",
                                                  "query", "body", "depends_on", "tool_call_id", "tool_name"}:
            raise ValueError("invalid scenario operation fields")
        payload = {key: item[key] for key in ("endpoint_id", "path_params", "query", "body",
                                              "depends_on", "tool_call_id", "tool_name")}
        operations.append(Operation(item["operation_id"], "http_request", payload))
    return Scenario(raw["scenario_id"], target["target_id"], HTTP_ADAPTER_VERSION, raw["seed"],
                    {"http_target": target}, tuple(operations),
                    tuple(item["constraint_id"] for item in target["constraints"]))


def _default_scenario(target: dict, kind: str) -> dict:
    return {
        "scenario_id": f"agent-reservation-{kind}",
        "seed": 101,
        "operations": [
            {"operation_id": "inventory-before", "endpoint_id": "inventory-read",
             "path_params": {"sku": "synthetic-slot"}, "query": {}, "body": None,
             "depends_on": [], "tool_call_id": "call-inventory-before", "tool_name": "inventory.check"},
            {"operation_id": "reserve-first", "endpoint_id": "reservation-create-or-retry",
             "path_params": {}, "query": {}, "body": {"sku": "synthetic-slot", "quantity": 1},
             "depends_on": [], "tool_call_id": "call-reserve-1", "tool_name": "inventory.reserve"},
            {"operation_id": "reserve-retry", "endpoint_id": "reservation-create-or-retry",
             "path_params": {}, "query": {}, "body": {"sku": "synthetic-slot", "quantity": 1},
             "depends_on": ["reserve-first"], "tool_call_id": "call-reserve-1",
             "tool_name": "inventory.reserve"},
            {"operation_id": "inventory-after", "endpoint_id": "inventory-read",
             "path_params": {"sku": "synthetic-slot"}, "query": {}, "body": None,
             "depends_on": ["reserve-retry"], "tool_call_id": "call-inventory-after",
             "tool_name": "inventory.check"},
        ],
    }


def _demo_target(service: SyntheticReservationService, mode: str) -> dict:
    target = import_openapi(OPENAPI_PATH.read_bytes(), f"http-reservation-{mode}",
                            f"本地预约工具（{mode}）", f"{service.base_url}/{mode}")
    target["tool_call_id_header"] = "X-Agent-Tool-Call-ID"
    target["run_scope_header"] = "X-ATR-Run-Scope"
    target["constraints"] = [
        {"constraint_id": "first-attempt-returns-503", "kind": "http_status",
         "operation_id": "reserve-first", "equals": 503},
        {"constraint_id": "retry-reuses-tool-result", "kind": "http_status",
         "operation_id": "reserve-retry", "equals": 200},
        {"constraint_id": "retry-does-not-double-reserve", "kind": "json_equals",
         "operation_id": "inventory-after", "pointer": "/reserved", "equals": 1},
    ]
    return validate_target_spec(target)


def _builtin_mode(target: dict, service: SyntheticReservationService) -> str | None:
    """Recognize an unchanged built-in snapshot, never an arbitrary custom target."""
    mode = BUILTIN_MODES.get(target.get("target_id"))
    if mode is None or urlsplit(target["base_url"]).path.rstrip("/") != f"/{mode}":
        return None
    expected = _demo_target(service, mode)
    if {k: v for k, v in target.items() if k != "base_url"} != {
            k: v for k, v in expected.items() if k != "base_url"}:
        return None
    return mode


def _history_scenario(data: dict, service: SyntheticReservationService) -> Scenario:
    """Replay the original contract; only built-in synthetic URLs are ephemeral."""
    scenario = scenario_from_json(data)
    target = scenario.initial_fixture["http_target"]
    mode = _builtin_mode(target, service)
    if mode is None:
        return scenario
    rebound = validate_target_spec({**target, "base_url": f"{service.base_url}/{mode}"})
    return replace(scenario, initial_fixture={**scenario.initial_fixture, "http_target": rebound})


def _reproduction_command(identity: str, scenario_data: dict,
                          service: SyntheticReservationService) -> str:
    command = f"python -m agent_test_replay.http_cli replay replay-{identity}.json"
    mode = _builtin_mode(scenario_data["initial_fixture"]["http_target"], service)
    if mode is None:
        # The recorded custom URL is already stored in the package. The caller must
        # start that controlled service, not substitute the built-in reservation demo.
        return command
    return ("python -m agent_test_replay.http_cli serve --port 8767  # separate terminal\n"
            f"{command} --base-url http://127.0.0.1:8767/{mode}")


def _diagnostic(run: dict, scenario: dict) -> dict:
    config = scenario["initial_fixture"]["http_target"]
    constraints = {item["constraint_id"]: item for item in config["constraints"]}
    classes = []
    for violation in run.get("violations", []):
        identity = violation.split(":", 1)[0]
        trigger = violation.split(":", 1)[1] if ":" in violation else None
        rule = constraints.get(identity, {})
        classes.append({
            "category": "HTTP_RESPONSE_MISMATCH" if rule.get("kind") == "http_status"
            else "BUSINESS_STATE_CONSTRAINT" if rule.get("kind") in {"json_equals", "json_differs"}
            else "UNKNOWN",
            "constraint_id": identity,
            "trigger_operation_id": trigger,
            "evidence_event_ids": [event["event_id"] for event in run.get("events", [])
                                   if event.get("trace_id") == trigger],
        })
    grouped = {}
    for event in run.get("events", []):
        tool_id = event.get("details", {}).get("tool_call_id")
        if tool_id:
            grouped.setdefault(tool_id, []).append({"operation_id": event.get("trace_id"),
                                                    "http_status": event.get("outcome"),
                                                    "event_id": event.get("event_id")})
    retries = {identity: events for identity, events in grouped.items() if len(events) > 1}
    return {
        "classification": classes,
        "repeated_tool_call_ids": retries,
        "root_cause": "UNKNOWN",
        "root_cause_reason": "HTTP trace proves repeated tool_call_id and observed responses/state; it does not prove whether the agent retry policy, tool implementation, or their contract caused the incident.",
        "model_or_call_order_mismatch": "NOT_ASSESSED: no model-generated trace was used; the captured operation order is shown as evidence.",
    }


PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Agent Test Replay V5</title>
<style>
:root{font:15px system-ui;color:#172033;background:#f3f5f8}body{margin:0}header{background:#14243d;color:white;padding:16px 4vw}main{max-width:1440px;margin:18px auto;padding:0 18px}.flow{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.step{background:#e7edf6;border:1px solid #cbd7e7;border-radius:8px;padding:9px 13px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.card{background:white;border:1px solid #d7dfea;border-radius:10px;padding:16px;min-width:0}.wide{grid-column:1/-1}textarea{box-sizing:border-box;width:100%;min-height:260px;font:13px ui-monospace,Consolas,monospace;padding:10px;border:1px solid #bbc8d8;border-radius:7px}input,select,button{font:inherit;padding:8px 10px;margin:4px;border:1px solid #aebdd0;border-radius:6px;background:white}button.primary{background:#2858b8;color:white;border:0}button:disabled{opacity:.45}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:520px;overflow:auto;background:#f5f7fa;padding:10px;border-radius:7px}.timeline{display:grid;gap:10px}.event{border-left:4px solid #7596ce;padding:9px 12px;background:#f7f9fc}.bad{color:#ad2636}.good{color:#16714d}.muted{color:#617087}.history button{display:inline-block}.small{font-size:13px}@media(max-width:900px){.grid{display:block}.card{margin-bottom:12px}}
</style><header><b>Agent Test Replay · V5</b>　真实本地 HTTP 轨迹、重放和最小故障证据</header><main>
<div class="flow"><div class="step">1 接入目标</div><div class="step">2 场景与约束</div><div class="step">3 执行</div><div class="step">4 失败证据</div><div class="step">5 回放</div><div class="step">6 最小序列</div><div class="step">7 导出回归</div></div>
<p class="small">只允许明确选择的本机回环 HTTP 测试服务；不支持认证凭据、外网或生产请求。运行记录保存在候选目录独立数据库。示例是固定工具轨迹，不调用模型。</p>
<div class="grid">
<section class="card"><h3>1 · 接入目标</h3><select id="target"></select><p>本机 OpenAPI JSON：<input id="openapiFile" type="file" accept="application/json,.json"></p><label>选定 loopback base URL <input id="baseUrl" size="42" placeholder="http://127.0.0.1:端口"></label><p><button id="importOpenapi">导入本地 OpenAPI JSON</button><button id="loadTarget">编辑所选目标</button><button id="saveTarget">保存手工定义</button></p><textarea id="targetSpec" spellcheck="false"></textarea></section>
<section class="card"><h3>2 · 场景与约束</h3><p>可编辑工具操作、tool_call_id、参数依赖和顺序。预约示例可由无模型确定性 Agent 按实际 HTTP 响应决定重试。</p><button id="faultSample">载入注入缺陷轨迹</button><button id="normalSample">载入正常对照</button><button class="primary" id="runAgent">运行确定性多工具 Agent</button><button id="run">直接执行编辑轨迹</button><textarea id="scenario" spellcheck="false"></textarea></section>
<section class="card wide"><h3>3–7 · 运行时间线 / 失败证据 / 回放 / 最小序列 / 导出</h3><p><button id="replay" disabled>在新隔离命名空间回放</button><button id="shrink" disabled>按依赖缩减并回放</button><button id="export" disabled>导出可重放 JSON</button><span id="message" aria-live="polite"></span></p><div id="result" class="timeline">选择本机目标并执行场景。</div></section>
<section class="card wide"><h3>本地目标与持久化运行</h3><div id="history" class="history"></div></section></div></main>
<script>
const $=id=>document.getElementById(id);let selectedRun=null;let targets=[];
async function api(path,body){const options=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};const response=await fetch(path,options);const result=await response.json();if(!response.ok)throw new Error(result.error||`HTTP ${response.status}`);return result}
function msg(text,bad=false){$('message').textContent=text;$('message').className=bad?'bad':'good'}
function print(parent,value){const pre=document.createElement('pre');pre.textContent=JSON.stringify(value,null,2);parent.appendChild(pre)}
function setTarget(target){$('target').value=target.target_id;$('targetSpec').value=JSON.stringify(target,null,2);$('baseUrl').value=target.base_url;loadSample('fault')}
async function refreshTargets(){targets=await api('/api/targets');$('target').replaceChildren(...targets.map(target=>{const option=document.createElement('option');option.value=target.target_id;option.textContent=target.name;return option}));if(targets.length)setTarget(targets[0])}
async function loadSample(kind){const targetId=$('target').value;const sample=await api(`/api/sample/${kind}?target_id=${encodeURIComponent(targetId)}`);$('scenario').value=JSON.stringify(sample,null,2)}
function render(data){selectedRun=data.run_id||data.id||null;$('replay').disabled=!selectedRun;$('shrink').disabled=!selectedRun;$('export').disabled=!selectedRun;const root=$('result');root.replaceChildren();const title=document.createElement('h3');title.textContent=`${data.run?.status||data.status||'UNKNOWN'} · ${data.run_id||''}`;title.className=(data.run?.status||data.status)==='VIOLATION'?'bad':'good';root.appendChild(title);if(data.replay_matches!==undefined){const match=document.createElement('p');match.textContent=`回放指纹：${data.replay_matches?'匹配':'不匹配'}`;match.className=data.replay_matches?'good':'bad';root.appendChild(match)}const run=data.run||data;const stage=document.createElement('div');stage.className='event';stage.textContent=`操作步骤：${(run.steps||[]).length} · HTTP事件：${(run.events||[]).length} · 约束：${(run.violations||[]).join(', ')||'无违规'}`;root.appendChild(stage);for(const event of run.events||[]){const item=document.createElement('div');item.className='event';const detail=event.details||{};const label=document.createElement('b');label.textContent=`${event.trace_id} · ${detail.tool_name||event.kind} · tool_call_id=${detail.tool_call_id||'—'} · HTTP ${event.outcome}`;item.appendChild(label);print(item,{method:detail.method,url:detail.url,request:detail.request_body,response:detail.response_body,event_id:event.event_id});root.appendChild(item)}if(run.fingerprint){const fp=document.createElement('p');fp.textContent=`稳定故障指纹：${JSON.stringify(run.fingerprint)}`;root.appendChild(fp)}if(data.diagnosis){const h=document.createElement('h4');h.textContent='证据分类（根因不确定时保留 UNKNOWN）';root.appendChild(h);print(root,data.diagnosis)}if(data.http_diff){const h=document.createElement('h4');h.textContent=`缩减前后 HTTP 差异：${data.original_length} → ${data.reduced_length} 操作`;root.appendChild(h);print(root,data.http_diff);print(root,{reduced_scenario:data.reduced_scenario,attempt_count:data.attempt_count,replay_matches:data.replay_matches})}if(data.package){const h=document.createElement('h4');h.textContent='可重放 JSON 与命令';root.appendChild(h);print(root,data.package)}}
async function refreshHistory(){const rows=await api('/api/history');const root=$('history');root.replaceChildren();for(const row of rows){const button=document.createElement('button');button.textContent=`打开 ${row.status} · ${row.target_id} · ${row.kind}`;button.onclick=async()=>render(await api(`/api/runs/${row.run_id}`));root.appendChild(button)}}
$('target').onchange=async()=>{const target=await api(`/api/targets/${encodeURIComponent($('target').value)}`);$('targetSpec').value=JSON.stringify(target,null,2);$('baseUrl').value=target.base_url;await loadSample('fault')};
$('loadTarget').onclick=async()=>{try{const target=await api(`/api/targets/${encodeURIComponent($('target').value)}`);$('targetSpec').value=JSON.stringify(target,null,2);$('baseUrl').value=target.base_url;msg('目标定义已载入编辑器')}catch(error){msg(error.message,true)}};
$('saveTarget').onclick=async()=>{try{const target=JSON.parse($('targetSpec').value);const saved=await api('/api/targets',{target});await refreshTargets();$('target').value=saved.target_id;msg('目标定义已验证并保存')}catch(error){msg(error.message,true)}};
$('importOpenapi').onclick=async()=>{try{const file=$('openapiFile').files[0];if(!file)throw new Error('先选择本地 OpenAPI JSON 文件');if(file.size>2*1024*1024)throw new Error('OpenAPI JSON 最大 2 MiB');const document=JSON.parse(await file.text());const targetId=`http-custom-${crypto.randomUUID().slice(0,8)}`;const target=await api('/api/targets/import',{document,target_id:targetId,name:file.name,base_url:$('baseUrl').value});await refreshTargets();$('target').value=target.target_id;$('targetSpec').value=JSON.stringify(target,null,2);$('baseUrl').value=target.base_url;msg('OpenAPI 已离线归一化；请补充本地约束后保存')}catch(error){msg(error.message,true)}};
$('faultSample').onclick=()=>loadSample('fault').catch(error=>msg(error.message,true));$('normalSample').onclick=()=>loadSample('normal').catch(error=>msg(error.message,true));
$('run').onclick=async()=>{try{const result=await api('/api/run',{target_id:$('target').value,scenario:JSON.parse($('scenario').value)});render(result);await refreshHistory();msg('已记录实际 HTTP 请求与响应')}catch(error){msg(error.message,true)}};
$('runAgent').onclick=async()=>{try{const result=await api('/api/agent-run',{target_id:$('target').value,scenario:JSON.parse($('scenario').value)});render(result);await refreshHistory();msg('Agent 已按实际工具响应完成调用；tool_call_id、参数和返回已记录')}catch(error){msg(error.message,true)}};
$('replay').onclick=async()=>{try{const result=await api(`/api/runs/${selectedRun}/replay`,{});render(result);await refreshHistory()}catch(error){msg(error.message,true)}};
$('shrink').onclick=async()=>{try{const result=await api(`/api/runs/${selectedRun}/shrink`,{});render(result);await refreshHistory()}catch(error){msg(error.message,true)}};
$('export').onclick=async()=>{try{const result=await api(`/api/runs/${selectedRun}/export`,{});const blob=new Blob([JSON.stringify(result.package,null,2)],{type:'application/json'});const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=`replay-${selectedRun}.json`;link.click();URL.revokeObjectURL(link.href);render(result)}catch(error){msg(error.message,true)}};
refreshTargets().then(refreshHistory).catch(error=>msg(error.message,true));
</script></html>'''


def _make_handler(store: V5Store, service: SyntheticReservationService):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return None

        def _local_origin(self) -> str | None:
            hosts = self.headers.get_all("Host", [])
            if len(hosts) != 1:
                return None
            host = hosts[0]
            if not re.fullmatch(r"(?:127\.0\.0\.1|localhost):[0-9]+", host, re.I):
                return None
            # Exact bound HTTP port prevents a different localhost service from
            # posing as the workbench's origin. Canonical ports avoid ambiguity.
            parsed = urlsplit("http://" + host)
            try:
                if parsed.port != self.server.server_port or host.rsplit(":", 1)[1] != str(parsed.port):
                    return None
            except ValueError:
                return None
            return f"http://{host.lower()}"

        def _host_ok(self):
            return self._local_origin() is not None

        def _deny_write(self, status: int, message: str):
            self.close_connection = True
            # Discard a bounded, already declared raw body before closing. Windows
            # may reset a socket with unread bytes; never parse or dispatch denied
            # requests and never wait indefinitely for a slow sender.
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) == 1 and not self.headers.get_all("Transfer-Encoding", []):
                try:
                    size = int(lengths[0])
                    if 0 < size <= MAX_API_BODY:
                        timeout = self.connection.gettimeout()
                        try:
                            self.connection.settimeout(0.5)
                            self.rfile.read(size)
                        finally:
                            self.connection.settimeout(timeout)
                except (ValueError, OSError):
                    pass
            self._send(status, {"error": message})

        def _write_guard(self):
            local_origin = self._local_origin()
            if local_origin is None:
                self._deny_write(403, "exact local Host required")
                return False
            origins = self.headers.get_all("Origin", [])
            fetch_sites = self.headers.get_all("Sec-Fetch-Site", [])
            # Native HTTP clients need not send Origin. A browser-supplied Origin
            # must be exactly same-origin; even same-site/alias/other-port is denied.
            if (len(origins) > 1 or (origins and origins[0] != local_origin)
                    or len(fetch_sites) > 1
                    or (fetch_sites and fetch_sites[0] != "same-origin")):
                self._deny_write(403, "same-origin write required")
                return False
            types = self.headers.get_all("Content-Type", [])
            if len(types) != 1 or not re.fullmatch(
                    r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?',
                    types[0], re.I):
                self._deny_write(415, "application/json UTF-8 required")
                return False
            return True

        def _send(self, status: int, payload):
            is_html = isinstance(payload, str)
            value = payload if is_html else redact(payload)
            body = value.encode("utf-8") if is_html else json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8" if is_html
                             else "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise ValueError("invalid content length") from exc
            if not 1 <= size <= MAX_API_BODY:
                raise ValueError("request must be between 1 byte and 2 MiB")
            try:
                return json.loads(self.rfile.read(size).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("request body must be UTF-8 JSON") from exc

        def do_GET(self):
            if not self._host_ok():
                self._send(403, {"error": "local Host required"})
                return
            path = urlsplit(self.path).path
            try:
                if path == "/":
                    self._send(200, PAGE)
                elif path == "/health":
                    self._send(200, {"status": "ok", "workbench": "127.0.0.1",
                                     "service": service.base_url, "database": str(store.path)})
                elif path == "/api/targets":
                    self._send(200, store.targets())
                elif path.startswith("/api/targets/"):
                    identity = path.rsplit("/", 1)[-1]
                    self._send(200, store.get_target(identity))
                elif path == "/api/history":
                    self._send(200, store.history())
                elif path.startswith("/api/sample/"):
                    kind = path.rsplit("/", 1)[-1]
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    target_ids = query.get("target_id", [])
                    if len(target_ids) != 1:
                        raise ValueError("exactly one target_id query parameter is required")
                    target = store.get_target(target_ids[0])
                    if target["target_id"] not in {"http-reservation-faulty", "http-reservation-normal"}:
                        raise ValueError("no preset sample is registered for this target")
                    if kind not in {"fault", "normal"}:
                        raise ValueError("sample must be fault or normal")
                    self._send(200, _default_scenario(target, kind))
                elif path.startswith("/api/runs/"):
                    identity = path.rsplit("/", 1)[-1]
                    self._send(200, store.get_run(identity))
                else:
                    self._send(404, {"error": "not found"})
            except KeyError as exc:
                self._send(404, {"error": str(exc).strip("'")})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send(400, {"error": str(exc)})
            except Exception as exc:
                self._send(500, {"error": f"{type(exc).__name__}: request failed"})

        def do_POST(self):
            if not self._write_guard():
                return
            path = urlsplit(self.path).path
            try:
                data = self._body()
                if path == "/api/targets/import":
                    target = import_openapi(data["document"], data["target_id"],
                                            data["name"], data["base_url"])
                    if target["target_id"] in BUILTIN_MODES:
                        raise ValueError("built-in target IDs are reserved; use a custom ID")
                    store.save_target(target)
                    self._send(201, target)
                elif path == "/api/targets":
                    target = validate_target_spec(data["target"])
                    mode = BUILTIN_MODES.get(target["target_id"])
                    if mode is not None:
                        if target != _demo_target(service, mode):
                            raise ValueError("built-in target IDs are reserved; use a custom ID")
                        self._send(200, target)
                    else:
                        store.save_target(target)
                        self._send(200, target)
                elif path == "/api/run":
                    target = store.get_target(data["target_id"])
                    scenario = _scenario_from_request(target, data["scenario"])
                    run = execute_fresh(scenario)
                    payload = asdict(run)
                    identity = store.save_run("execute", scenario, payload)
                    result = store.get_run(identity)
                    result.update({"run_id": identity, "diagnosis": _diagnostic(payload, asdict(scenario))})
                    self._send(200, result)
                elif path == "/api/agent-run":
                    target = store.get_target(data["target_id"])
                    scenario = _scenario_from_request(target, data["scenario"])
                    captured, run_value = run_deterministic_reservation_agent(scenario)
                    payload = asdict(run_value)
                    identity = store.save_run("agent", captured, payload)
                    result = store.get_run(identity)
                    result.update({"run_id": identity, "diagnosis": _diagnostic(payload, asdict(captured))})
                    self._send(200, result)
                elif re.fullmatch(r"/api/runs/[^/]+/replay", path):
                    identity = path.split("/")[3]
                    original = store.get_run(identity)
                    scenario = _history_scenario(original["scenario"], service)
                    run = asdict(execute_fresh(scenario))
                    same = (run["status"] == original["run"]["status"]
                            and list(run["fingerprint"]) == original["run"]["fingerprint"])
                    new_id = store.save_run("replay", scenario, run, parent_id=identity,
                                             extra={"replay_matches": same})
                    result = store.get_run(new_id)
                    result.update({"run_id": new_id, "replay_matches": same,
                                   "diagnosis": _diagnostic(run, asdict(scenario))})
                    self._send(200, result)
                elif re.fullmatch(r"/api/runs/[^/]+/shrink", path):
                    identity = path.split("/")[3]
                    original = store.get_run(identity)
                    scenario = _history_scenario(original["scenario"], service)
                    reduced = shrink(scenario, max_attempts=80)
                    run = asdict(execute_fresh(reduced.reduced))
                    same = run["status"] == "VIOLATION" and tuple(run["fingerprint"]) == reduced.fingerprint
                    new_id = store.save_run("shrink", reduced.reduced, run, parent_id=identity,
                                             extra={"replay_matches": same,
                                                    "shrink": shrink_json(reduced)})
                    result = store.get_run(new_id)
                    before = original["run"].get("events", [])
                    after = run.get("events", [])
                    retained = {event.get("trace_id") for event in after}
                    result.update({"run_id": new_id, "replay_matches": same,
                                   "original_length": len(reduced.original.operations),
                                   "reduced_length": len(reduced.reduced.operations),
                                   "attempt_count": len(reduced.attempts),
                                   "reduced_scenario": asdict(reduced.reduced),
                                   "diagnosis": _diagnostic(run, asdict(reduced.reduced)),
                                   "http_diff": {"removed_calls": [event for event in before
                                                                    if event.get("trace_id") not in retained],
                                                 "retained_calls": after}})
                    self._send(200, result)
                elif re.fullmatch(r"/api/runs/[^/]+/export", path):
                    identity = path.split("/")[3]
                    record = store.get_run(identity)
                    package = {"package_version": 1, "scenario": record["scenario"],
                               "expected_status": record["run"]["status"],
                               "expected_fingerprint": record["run"]["fingerprint"],
                               "source_run_id": identity,
                               "reproduction_command": _reproduction_command(
                                   identity, record["scenario"], service)}
                    result = {"run_id": identity, "package": package}
                    self._send(200, result)
                else:
                    self._send(404, {"error": "not found"})
            except KeyError as exc:
                self._send(404, {"error": str(exc).strip("'")})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send(400, {"error": str(exc)})
            except Exception as exc:
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    return Handler


def serve(port: int = DEFAULT_PORT, db_path: str | Path = "workbench-data/v5-workbench.db") -> None:
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    store = V5Store(db_path)
    service = SyntheticReservationService()
    for mode in ("faulty", "normal"):
        store.save_target(_demo_target(service, mode))
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(store, service))
    server.daemon_threads = True
    try:
        print(f"V5 workbench http://127.0.0.1:{port} database={store.path} service={service.base_url}", flush=True)
        server.serve_forever()
    finally:
        server.shutdown()
        server.server_close()
        service.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", default="workbench-data/v5-workbench.db")
    args = parser.parse_args()
    serve(args.port, args.db)


if __name__ == "__main__":
    main()
