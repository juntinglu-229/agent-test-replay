"""Independent fixed policy workbench; original V5 and registered platform remain byte-identical."""
from dataclasses import asdict
import json
import re
from urllib.parse import urlsplit
from agent_test_replay.core import UnableToDetermine, run_scenario
from agent_test_replay.http_contract import HTTPContractAdapter, _json_pointer
from agent_test_replay.http_workbench import PAGE, _make_handler, _scenario_from_request, _diagnostic
from agent_test_replay.replay import scenario_from_json

def strict_json_equal(left,right):
    if type(left) in (int,float) and type(right) in (int,float):return left==right
    if type(left) is not type(right):return False
    if isinstance(left,list):return len(left)==len(right) and all(strict_json_equal(a,b) for a,b in zip(left,right))
    if isinstance(left,dict):return left.keys()==right.keys() and all(strict_json_equal(left[k],right[k]) for k in left)
    return left==right


class PolicyHTTPAdapter(HTTPContractAdapter):
    def check(self,constraint_ids):
        events={event.trace_id:event for event in self.events()}
        rules={rule['constraint_id']:rule for rule in self._target['constraints']}
        if set(constraint_ids)!=set(rules):raise ValueError('unsupported fixed policy constraint IDs')
        violations=[]
        for identity in constraint_ids:
            rule=rules[identity];event=events.get(rule['operation_id'])
            if event is None or event.outcome=='TRANSPORT_ERROR':raise UnableToDetermine('constrained operation had no HTTP response')
            if rule['kind']=='http_status':failed=event.outcome!=str(rule['equals'])
            elif rule['kind']=='json_equals':
                try:actual=_json_pointer(event.details['response_body'],rule['pointer'])
                except (KeyError,IndexError,TypeError,ValueError) as exc:raise UnableToDetermine('response JSON pointer unavailable') from exc
                failed=not strict_json_equal(actual,rule['equals'])
            else:raise ValueError('unsupported fixed policy constraint type')
            if failed:violations.append(f"{identity}:{rule['operation_id']}")
        return tuple(violations)


def execute_policy(scenario):
    adapter=PolicyHTTPAdapter(scenario.target_id)
    try:return asdict(run_scenario(scenario,adapter))
    finally:adapter.close()


def diagnose(run,scenario):
    result=_diagnostic(run,scenario)
    for event in run['events']:
        if event['outcome']=='TRANSPORT_ERROR':
            result['classification'].append({'category':'HTTP_TRANSPORT_ERROR','constraint_id':None,
                'trigger_operation_id':event['trace_id'],'evidence_event_ids':[event['event_id']]})
            result['root_cause_reason']='A local HTTP response was not observed. The event proves the transport failure, not its root cause.'
    return result


def page():
    # Narrow modifications applied only to this isolated entrypoint, not the
    # hash-bound original source or its process. Fail if upstream syntax drifts.
    s=PAGE
    def change(a,b):
        nonlocal s
        if s.count(a)!=1:raise RuntimeError('frozen V5 page contract changed')
        s=s.replace(a,b)
    change('<title>Agent Test Replay V5</title>','<title>Agent Test Replay - Policy integration</title>')
    change('<main>','<main><h2>Policy integration: fixed offline cases</h2><p>Actual policy app, local synthetic inquiries only. Select a preregistered target, paste its fixed scenario, run and inspect. Correct policy refusal is PASSED; INDETERMINATE means no reliable response. No model, arbitrary URL, import or generic agent execution.</p>')
    change('let selectedRun=null;let targets=[];', 'let selectedRun=null;let targets=[];let viewGeneration=0;')
    a=s.index('function setTarget');b=s.index('function render')
    s=s[:a]+'''function resetSelection(){viewGeneration++;selectedRun=null;$('scenario').value='';$('result').textContent='Select a fixed policy scenario and execute';for(const id of ['replay','shrink','export'])$(id).disabled=true}
function setTarget(target){resetSelection();$('target').value=target.target_id;$('targetSpec').value=JSON.stringify(target,null,2);$('baseUrl').value=target.base_url;for(const id of ['faultSample','normalSample','runAgent','importOpenapi','openapiFile','baseUrl','loadTarget'])$(id).disabled=true}
async function refreshTargets(preferred,generation=viewGeneration){const received=await api('/api/targets');if(generation!==viewGeneration)return;targets=received;$('target').replaceChildren(...targets.map(target=>{const option=document.createElement('option');option.value=target.target_id;option.textContent=target.name;return option}));if(targets.length)setTarget(targets.find(t=>t.target_id===preferred)||targets[0])}
async function loadSample(kind){throw new Error('No built-in synthetic sample in the policy integration')}
'''+s[b:]
    change("title.className=(data.run?.status||data.status)==='VIOLATION'?'bad':'good'", "title.className=(data.run?.status||data.status)==='PASSED'?'good':'bad'")
    change("$('shrink').disabled=!selectedRun;", "$('shrink').disabled=true;")
    change("$('target').onchange=async()=>{const target=await api(`/api/targets/${encodeURIComponent($('target').value)}`);$('targetSpec').value=JSON.stringify(target,null,2);$('baseUrl').value=target.base_url;await loadSample('fault')};", "$('target').onchange=()=>setTarget(targets.find(t=>t.target_id===$('target').value));")
    change("$('saveTarget').onclick=async()=>{try{const target=", "$('saveTarget').onclick=async()=>{try{const generation=viewGeneration;const target=")
    change("await refreshTargets();$('target').value=saved.target_id;", "if(generation!==viewGeneration)return;await refreshTargets(saved.target_id,generation);")
    change('function render(data){','function render(data,isHistory=false){')
    change('title.textContent=`${data.run?.status', 'title.textContent=`${isHistory?`History (${data.target_id}) | `:String()}${data.run?.status')
    change('response:detail.response_body,event_id:event.event_id','response:detail.response_body,error_type:detail.error_type,event_id:event.event_id')
    # Same local server exact configuration; old async result cannot replace a
    # newly selected target/history. Export checks generation before download.
    change("button.onclick=async()=>render(await api(`/api/runs/${row.run_id}`))", "button.onclick=async()=>{const generation=++viewGeneration;selectedRun=null;$('replay').disabled=true;$('export').disabled=true;const value=await api(`/api/runs/${row.run_id}`);if(generation===viewGeneration)render(value,true)}")
    for action in ['run','replay','export']:
        a=s.index("$('"+action+"').onclick=async()=>{try{");b=s.index('\n',a);line=s[a:b]
        line=line.replace('try{const result=', 'try{const generation=++viewGeneration;const result=')
        if action=='export':line=line.replace('const blob=', 'if(generation!==viewGeneration)return;const blob=').replace('render(result)',"msg('Downloaded fixed synthetic replay package; selected run unchanged')")
        else:line=line.replace('render(result);await refreshHistory()', 'if(generation===viewGeneration)render(result);await refreshHistory()')
        s=s[:a]+line+s[b:]
    return s


def make_policy_handler(store, service, policy_port, config, case_ids):
    base=_make_handler(store,service)
    fixed={}
    for case in case_ids:
        for wrong in ([False,True] if case=='historical-amount' else [False]):
            target,raw=config(case,policy_port,wrong);fixed[target['target_id']]=(target,raw)
    def same(a,b):return json.dumps(a,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)==json.dumps(b,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
    def selected(target_id,raw=None):
        if target_id not in fixed:raise ValueError('only preregistered fixed policy cases are accepted')
        target,expected=fixed[target_id]
        if raw is not None and not same(raw,expected):raise ValueError('fixed scenario differs from preregistration')
        return _scenario_from_request(target,expected)
    def checked_record(identity):
        record=store.get_run(identity)
        expected=selected(record['target_id'])
        if not same(record['scenario'],asdict(expected)):raise ValueError('historical config mismatch')
        return record,expected
    def response_record(kind,scenario,run,parent=None,extra=None):
        identity=store.save_run(kind,scenario,run,parent_id=parent,extra=extra)
        result=store.get_run(identity);result['diagnosis']=diagnose(run,asdict(scenario));return result
    class Handler(base):
        def do_GET(self):
            if not self._host_ok():return self._send(403,{'error':'local Host required'})
            route=urlsplit(self.path).path
            if route=='/':return self._send(200,page())
            if route=='/health':return self._send(200,{'status':'ok','mode':'fixed-policy-only'})
            if re.fullmatch(r'/api/runs/[a-f0-9-]{36}',route):
                try:
                    record,scenario=checked_record(route.rsplit('/',1)[-1]);record['diagnosis']=diagnose(record['run'],asdict(scenario));return self._send(200,record)
                except (ValueError,KeyError):return self._send(404,{'error':'unknown or mismatched record'})
            if route in {'/api/targets','/api/history'} or re.fullmatch(r'/api/targets/[a-z0-9-]+',route):return super().do_GET()
            return self._send(404,{'error':'not a policy route'})
        def do_POST(self):
            if not self._write_guard():return
            route=urlsplit(self.path).path
            try:
                data=self._body()
                if type(data) is not dict:raise ValueError('JSON object required')
                if route=='/api/targets':
                    if set(data)!={'target'} or type(data['target']) is not dict:raise ValueError('target required')
                    requested=data['target'];identity=requested.get('target_id')
                    if identity not in fixed or not same(requested,fixed[identity][0]):raise ValueError('only exact fixed policy target accepted')
                    store.save_target(requested);return self._send(200,requested)
                if route=='/api/run':
                    if set(data)!={'target_id','scenario'} or type(data['scenario']) is not dict:raise ValueError('exact run fields required')
                    scenario=selected(data['target_id'],data['scenario']);run=execute_policy(scenario)
                    return self._send(200,response_record('execute',scenario,run))
                match=re.fullmatch(r'/api/runs/([a-f0-9-]{36})/(replay|export)',route)
                if match:
                    if data:raise ValueError('no request fields accepted')
                    identity,action=match.groups();original,scenario=checked_record(identity)
                    if action=='replay':
                        run=execute_policy(scenario)
                        same_run=(run['status']==original['run']['status'] and list(run['fingerprint'])==original['run']['fingerprint'] and [x['outcome'] for x in run['events']]==[x['outcome'] for x in original['run']['events']])
                        result=response_record('replay',scenario,run,identity,{'replay_matches':same_run});result['replay_matches']=same_run;return self._send(200,result)
                    package={'package_version':1,'scenario':original['scenario'],'expected_status':original['run']['status'],'expected_fingerprint':original['run']['fingerprint'],'source_run_id':identity,'reproduction_command':f'python scripts/replay_policy_export.py replay-{identity}.json --help'}
                    return self._send(200,{'run_id':identity,'package':package})
                return self._send(404,{'error':'not a policy route'})
            except (ValueError,TypeError,KeyError,RecursionError):return self._send(400,{'error':'invalid fixed policy request'})
            except Exception:return self._send(500,{'error':'policy workbench execution failed'})
    return Handler
