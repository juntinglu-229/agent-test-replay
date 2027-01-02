"""Independent local professional QA console. No arbitrary targets or proxy."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, re, socket, sqlite3, subprocess, sys, threading, time, uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'platform/src')]
from agent_reliability_poc.registered_workbench import RegisteredJobQueue
from agent_reliability_poc.p3_workbench import QueueConflict, QueueFull
from agent_test_replay.http_workbench import V5Store, _scenario_from_request
from policy_real_acceptance import Policy, config, canonical, pointer
from policy_workbench import execute_policy, strict_json_equal
from pocketbase_report import load as load_study, render as render_study
from pocketbase_decision import build as build_study_decision,BUNDLE_FILE,RECEIPT_FILE
from qa_compare import from_console as compare_records, CompareError
from qa_reproduce import ReproductionStore, ReproductionError, preview as reproduction_preview, IMPORT_BODY_LIMIT

ID = re.compile(r'[a-f0-9]{32}')
KINDS = {'registered', 'policy'}
REG_TARGETS = {'reservation_v1': '预订容量与幂等', 'order_inventory_v1': '订单库存与账本'}
POLICY_CASES = {
    'historical-amount': ('2025 历史金额', '确认全部合成事实，核对历史公式', '正常历史校验'),
    'historical-procedure': ('2026 历史办理流程', '只返回历史证据，不计算当前金额', '正常历史校验'),
    'missing-year': ('缺少购买年份', '要求补充实际日期，不猜测年份', '安全拒绝'),
    'conflicting-years': ('年份冲突', '不跨年份套用政策', '安全拒绝'),
    'current-unknown': ('2027 资格未知', '当前未核实，不给实时资格结论', '安全拒绝'),
    'checker-negative': ('故意错误期望', '将期望金额设为 0，验证检查器识别不一致', '检查器负控'),
}
STATE = {'QUEUED':'排队中','RUNNING':'执行中','SUCCEEDED':'执行完成','BLOCKED':'已阻断','ERROR':'执行错误',
         'INTERRUPTED':'执行中断','PASSED':'校验通过','VIOLATION':'契约不满足','INDETERMINATE':'无可靠响应'}
TERMINAL = {'SUCCEEDED','BLOCKED','ERROR','INTERRUPTED','PASSED','VIOLATION','INDETERMINATE'}
SCHEMA = 'qa-console-product-v1'
POLICY_LABELS = {'/historical_amount':'历史金额','/status':'政策状态','/selection/decision':'版本决策',
                 '/eligibility/state':'资格状态','/validity/current_policy_verified':'当前政策已核实',
                 '/required_facts':'需补充字段','/formula/source_id':'规则来源'}


def sha(raw):
    return sha256(raw).hexdigest()


def valid_id(value):
    return type(value) is str and ID.fullmatch(value) is not None


def fixed_preset(target, preset, limit=None, quantity=None):
    if target not in REG_TARGETS or preset not in {'normal', 'faulty'}:
        raise ValueError('unsupported registered preset')
    if limit is None and quantity is None:
        limit, quantity = 8, 3
    if type(limit) is not int or type(quantity) is not int or not 1 <= quantity <= limit <= 8:
        raise ValueError('invalid bounded quantity')
    return {'schema_version':1,'target':target,'name':REG_TARGETS[target]+(' · 正常' if preset=='normal' else ' · 故障注入'),
            'mode':preset,'limit':limit,'quantity':quantity}


def policy_case(preset):
    if preset not in POLICY_CASES:
        raise ValueError('unknown policy preset')
    return ('historical-amount', True) if preset == 'checker-negative' else (preset, False)


def exact_record(record, preset):
    case, wrong = policy_case(preset)
    target = record['scenario']['initial_fixture']['http_target']
    match = re.fullmatch(r'http://127\.0\.0\.1:([0-9]+)', target['base_url'])
    if not match:
        raise ValueError('nonlocal persisted target')
    expected, raw = config(case, int(match.group(1)), wrong)
    scenario = _scenario_from_request(expected, raw)
    if (canonical(record['scenario']) != canonical(asdict(scenario)) or
        record['target_id'] != expected['target_id'] or record['run']['status'] != record['status']):
        raise ValueError('policy record binding mismatch')
    return case, wrong, expected


def observed_policy(run, target):
    events = run['events']; event = events[0] if len(events) == 1 else None
    body = event.get('details', {}).get('response_body') if event else None
    rows = []
    for rule in target['constraints']:
        if rule['kind'] != 'json_equals':
            continue
        try:
            value = pointer(body, rule['pointer']); present = True
        except (KeyError, TypeError, IndexError):
            value = None; present = False
        rows.append({'label':POLICY_LABELS.get(rule['pointer'],rule['pointer']), 'expected':rule['equals'],
                     'actual':value,'present':present,'match':present and strict_json_equal(value,rule['equals'])})
    return {'status':run['status'], 'fingerprint':list(run['fingerprint']), 'outcomes':[e['outcome'] for e in events], 'fields':rows}


@contextmanager
def connect(path):
    db = sqlite3.connect(path, timeout=5); db.row_factory = sqlite3.Row
    try:
        with db: yield db
    finally:
        db.close()


class PolicyEngine:
    def __init__(self, root, policy_path):
        self.root = Path(root); self.root.mkdir(parents=True,exist_ok=True)
        self.store = V5Store(self.root/'runs.db'); self.db = self.root/'links.sqlite3'
        self.policy = None; self.reason = '未配置独立政策版本'
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='qa-policy')
        with connect(self.db) as db:
            db.execute('create table if not exists link(id text primary key,preset text not null,parent_id text,state text not null,record_id text,created real not null,updated real not null,error text,replay_matched integer,record_sha text,run_id text unique)')
            db.execute("update link set state='INTERRUPTED',error='console_interrupted' where state='RUNNING'")
        if policy_path:
            try:
                runtime = self.root/('runtime-'+uuid.uuid4().hex); runtime.mkdir()
                owned = Policy(policy_path, runtime); owned.start(); self.policy = owned
                self.reason = '已连接实际独立离线政策应用'
            except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):
                self.reason = '独立政策目标不可用；确认精确干净 checkout 后重启工作台'

    @property
    def available(self):
        return self.policy is not None and self.policy.child is not None and self.policy.child.poll() is None

    def link(self, ident):
        if not valid_id(ident): return None
        with connect(self.db) as db:
            r = db.execute('select * from link where id=?',(ident,)).fetchone()
        return dict(r) if r else None

    def create(self, rid, preset, parent=None):
        if not valid_id(rid): raise ValueError('invalid request identity')
        policy_case(preset)
        new = False
        with connect(self.db) as db:
            db.execute('begin immediate')
            old = db.execute('select * from link where id=?',(rid,)).fetchone()
            if old:
                if old['preset'] != preset or old['parent_id'] != parent: raise QueueConflict()
            else:
                if not self.available: raise ValueError('policy unavailable')
                if db.execute("select count(*) from link where state='RUNNING'").fetchone()[0]>=8: raise QueueFull()
                if parent is not None:
                    prior = db.execute('select * from link where id=?',(parent,)).fetchone()
                    if not prior or not prior['record_id'] or prior['preset']!=preset or prior['state'] not in TERMINAL:
                        raise ValueError('invalid replay parent')
                now=time.time()
                db.execute('insert into link values(?,?,?,?,?,?,?,?,?,?,?)',(rid,preset,parent,'RUNNING',None,now,now,None,None,None,None)); new=True
        if new: self.executor.submit(self._execute, rid, preset, parent)
        return self.get(rid)

    def _execute(self, rid, preset, parent):
        rec=None; state='ERROR'; error='policy_execution_error'; matched=None; record_sha=None; run_id=None
        try:
            case,wrong=policy_case(preset); target,raw=config(case,self.policy.port,wrong);scenario=_scenario_from_request(target,raw)
            run=execute_policy(scenario); prior_record=None
            if parent:
                prior_record=self.record(self.link(parent))
                if not prior_record: raise ValueError('unbound replay parent')
                _,_,prior_target=exact_record(prior_record,preset)
                matched=strict_json_equal(observed_policy(run,target),observed_policy(prior_record['run'],prior_target))
            rec=self.store.save_run('replay' if parent else 'execute',scenario,run,parent_id=prior_record['run_id'] if prior_record else None,extra={'replay_matches':matched} if parent else {})
            persisted=self.store.get_run(rec);record_sha=sha(canonical(persisted));run_id=run['run_id'];state=run['status'];error=None
        except Exception:
            rec=None;record_sha=None;run_id=None
        with connect(self.db) as db:
            db.execute('update link set state=?,record_id=?,updated=?,error=?,replay_matched=?,record_sha=?,run_id=? where id=?',
                       (state,rec,time.time(),error,None if matched is None else int(matched),record_sha,run_id,rid))

    def record(self,row):
        if not row or not row['record_id'] or row['state'] not in TERMINAL: return None
        try:
            rec=self.store.get_run(row['record_id']); exact_record(rec,row['preset'])
            if rec['status']!=row['state'] or rec['run']['run_id']!=row['run_id'] or sha(canonical(rec))!=row['record_sha']: return None
            if row['parent_id']:
                if type(row['replay_matched']) is not int or row['replay_matched'] not in (0,1):return None
                parent=self.link(row['parent_id'])
                if parent is None or rec['kind']!='replay' or rec['parent_id']!=parent['record_id'] or rec['extra'].get('replay_matches') is not bool(row['replay_matched']):return None
            elif rec['parent_id'] is not None or rec['kind']!='execute': return None
            return rec
        except (ValueError,KeyError,TypeError):return None

    def export(self,ident):
        row=self.link(ident);rec=self.record(row)
        if not rec or rec['status'] not in {'PASSED','VIOLATION','INDETERMINATE'}:return None
        return canonical({'package_version':1,'scenario':rec['scenario'],'expected_status':rec['run']['status'],
            'expected_fingerprint':rec['run']['fingerprint'],'source_run_id':rec['run_id'],
            'reproduction_command':f"python scripts/replay_policy_export.py replay-{rec['run_id']}.json --help"})

    def get(self,ident):
        row=self.link(ident)
        if not row:return None
        preset=row['preset'];title,desc,tag=POLICY_CASES[preset]
        view={'kind':'policy','id':ident,'request_id':ident,'target':'policy','preset':preset,'title':title,'description':desc,'tag':tag,
              'state':row['state'],'state_label':STATE.get(row['state'],'未知状态'),'created':row['created'],'parent_id':row['parent_id'],
              'replay_matched':None if row['replay_matched'] is None else bool(row['replay_matched']),
              'comparison':[],'timeline':[],'fingerprint':[],'qa':None,'export':None,
              'summary':'实际政策请求正在执行' if row['state']=='RUNNING' else '当前没有可靠执行结果'}
        rec=self.record(row)
        if rec:
            run=rec['run'];case,wrong,target=exact_record(rec,preset);obs=observed_policy(run,target)
            view.update(run_id=run['run_id'],record_id=rec['run_id'],qa=run['status'],fingerprint=run['fingerprint'],comparison=obs['fields'],
                timeline=[{'title':'政策回答 HTTP '+e['outcome'],'status':e['outcome'],'detail':e['trace_id'],'event_id':e['event_id']} for e in run['events']],
                summary=('实际历史回答或正确安全拒绝满足契约' if run['status']=='PASSED' else
                         '故意不正确的期望被识别（不是政策应用故障）' if wrong and run['status']=='VIOLATION' else
                         '真实回答不满足契约' if run['status']=='VIOLATION' else '没有可靠 HTTP 响应；检查独立目标并重新运行'))
            raw=self.export(ident)
            if raw:view['export']={'filename':f"policy-evidence-{rec['run_id']}.json",'sha256':sha(raw),'record_id':rec['run_id'],
                'case':case,'wrong':wrong,'expected_status':run['status'],'fingerprint':run['fingerprint']}
        elif row['record_id']:
            view.update(state='ERROR',state_label=STATE['ERROR'],summary='选定记录与实际证据不匹配')
        return view

    def list(self):
        with connect(self.db) as db: ids=[r[0] for r in db.execute('select id from link order by created desc limit 50')]
        return [self.get(i) for i in ids]

    def close(self):
        self.executor.shutdown(wait=True)
        if self.policy:self.policy.stop()

class DirectoryLease:
    """OS-local exclusive ownership; held for the complete Console lifetime."""
    def __init__(self,root):
        path=root/'.qa-console.lock'
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError('unsafe console lock path')
        self.handle=path.open('a+b')
        try:
            self.handle.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.handle.seek(0,2)
            if self.handle.tell()==0:
                self.handle.write(b'0');self.handle.flush()
        except BaseException as error:
            self.handle.close()
            raise RuntimeError('console directory already owned or lock unavailable') from error

    def close(self):
        if not self.handle.closed:self.handle.close()


class Console:
    def __init__(self,root,policy_path=None,study=None):
        self.study=Path(study).resolve() if study else None
        if self.study:load_study(self.study)
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        marker=self.root/'console-namespace.json';expected={'schema':SCHEMA}
        # Refuse an unrelated directory rather than inserting our marker or lock file.
        if not marker.exists() and any(p.name!='.qa-console.lock' for p in self.root.iterdir()):
            raise ValueError('use a separate empty console data directory')
        self.lease=DirectoryLease(self.root)
        self.registered=None;self.policy=None
        try:
            if marker.exists():
                if marker.is_symlink() or json.loads(marker.read_bytes())!=expected:raise ValueError('wrong console data namespace')
            else:
                if any(p.name!='.qa-console.lock' for p in self.root.iterdir()):raise ValueError('use a separate empty console data directory')
                marker.write_bytes(canonical(expected))
            self.registered=RegisteredJobQueue(self.root/'registered');self.bind_db=self.root/'request-bindings.sqlite3';self.lock=threading.RLock()
            with connect(self.bind_db) as db:db.execute('create table if not exists binding(id text primary key,request_json text not null)')
            self.reproduction=ReproductionStore(self)
            self.policy=PolicyEngine(self.root/'policy',policy_path)
        except BaseException:
            try:
                if self.registered:self.registered.close()
            finally:self.lease.close()
            raise

    def binding(self,rid):
        with connect(self.bind_db) as db:row=db.execute('select request_json from binding where id=?',(rid,)).fetchone()
        return json.loads(row[0]) if row else None

    def bind(self,rid,value):
        if not valid_id(rid):raise ValueError('invalid request identity')
        raw=canonical(value).decode('ascii')
        with connect(self.bind_db) as db:
            db.execute('begin immediate');old=db.execute('select request_json from binding where id=?',(rid,)).fetchone()
            if old and old[0]!=raw:raise QueueConflict()
            if not old:db.execute('insert into binding values(?,?)',(rid,raw))

    def catalog(self):
        targets=[{'id':k,'kind':'registered','title':v,'tag':'合成目标','available':True,
                  'description':'真实执行受控合成业务，验证崩溃接管与独立 QA',
                  'presets':[{'id':'normal','title':'正常幂等','description':'恢复后仅发生一次业务副作用','tag':'正常控制'},
                             {'id':'faulty','title':'注入重复副作用','description':'故意重复业务状态，验证独立 QA 能阻断','tag':'故障注入'}]}
                 for k,v in REG_TARGETS.items()]
        targets.append({'id':'policy','kind':'policy','title':'历史政策咨询','tag':'实际应用','available':self.policy.available,
                        'description':self.policy.reason if self.policy.available else '未连接可用的独立实际政策应用',
                        'presets':[{'id':k,'title':v[0],'description':v[1],'tag':v[2]} for k,v in POLICY_CASES.items()] if self.policy.available else []})
        return {'schema':SCHEMA,'targets':targets,'study_available':self.study is not None}

    def register_view(self,j):
        if j is None:return None
        s=j['scenario'];mode=s['mode'];state=j['state'];qa=j.get('qa_status');observed=j.get('units');goal=s['quantity']
        bound=self.binding(j['request_id'])
        if not bound or bound.get('kind')!='registered' or canonical(bound.get('config'))!=canonical(s):return None
        raw=self.registered.export_bundle(j['id']) if j.get('export') else None
        row={'label':'恢复后只应发生一次业务的单位数量','expected':goal,'actual':observed,'present':type(observed) is int,'match':type(observed) is int and observed==goal}
        view={'kind':'registered','id':j['id'],'request_id':j['request_id'],'target':s['target'],'preset':mode,'config':s,
              'title':REG_TARGETS[s['target']]+(' · 正常' if mode=='normal' else ' · 故障注入'),
              'description':'合成业务恢复测试','tag':'正常控制' if mode=='normal' else '故障注入','state':state,
              'state_label':STATE.get(state,'未知状态'),'created':j['created'],'qa':qa,'comparison':[row],
              'fingerprint':j.get('fingerprint',[]),'timeline':[{'title':t['task_key'],'status':t['status'],'detail':f"尝试 {t['attempt_count']} · fence {t['fence']}"} for t in j.get('tasks',[])],
              'run_id':j.get('run_id'),'summary':'真实任务排队或执行中' if state not in TERMINAL else
              '独立 QA 通过，恢复未产生重复业务' if qa=='PASS' else '独立 QA 阻断错误业务状态' if qa=='FAIL' else '执行结果不可可靠确定；可重新发起同设置新实验',
              'export':None,'expectation_met':j.get('expected_outcome_met'),'parent_id':bound.get('parent_id')}
        if raw and j.get('export'):
            view['export']={'filename':j['export']['filename'],'sha256':sha(raw),'anchors':j['export'],
                            'config_sha256':j['scenario_sha256'],'run_id':j['run_id'],'job_id':j['id']}
        return view

    def get(self,kind,ident):
        if kind=='registered':return self.register_view(self.registered.get(ident))
        if kind=='policy':
            v=self.policy.get(ident)
            if not v:return None
            b=self.binding(v['request_id'])
            if not b or b.get('kind')!='policy' or b.get('preset')!=v['preset'] or b.get('parent_id')!=v['parent_id']:return None
            return v
        return None

    def history(self):
        a=[self.get('registered',r['id']) for r in self.registered.list()[:30]]
        b=[self.get('policy',r['id']) for r in self.policy.list()]
        return sorted([x for x in a+b if x],key=lambda x:x['created'],reverse=True)[:60]

    def submit(self,data):
        if type(data) is not dict or not valid_id(data.get('request_id')):raise ValueError('invalid fixed request')
        allowed={'request_id','target','preset'}
        if set(data) not in (allowed,allowed|{'limit','quantity'}):raise ValueError('unexpected request fields')
        rid,target,preset=data['request_id'],data['target'],data['preset']
        with self.lock:
            if target in REG_TARGETS:
                if 'limit' in data and (type(data['limit']) is not int or type(data['quantity']) is not int):raise ValueError('strict bounded config required')
                cfg=fixed_preset(target,preset,data.get('limit'),data.get('quantity'))
                self.bind(rid,{'kind':'registered','config':cfg,'parent_id':None})
                j,_=self.registered.create(cfg,rid);return self.get('registered',j['id'])
            if target=='policy' and set(data)==allowed:
                policy_case(preset);self.bind(rid,{'kind':'policy','preset':preset,'parent_id':None})
                self.policy.create(rid,preset);return self.get('policy',rid)
        raise ValueError('unsupported target')

    def replay(self,data):
        if type(data) is not dict or set(data)!={'request_id','kind','id'} or not valid_id(data['request_id']) or not valid_id(data['id']) or data['kind'] not in KINDS:
            raise ValueError('invalid replay identity')
        with self.lock:
            prior=self.get(data['kind'],data['id']);rid=data['request_id']
            if not prior or prior['state'] not in TERMINAL or not prior['export']:raise ValueError('selected bound result required')
            if data['kind']=='policy':
                self.bind(rid,{'kind':'policy','preset':prior['preset'],'parent_id':data['id']})
                self.policy.create(rid,prior['preset'],data['id']);return self.get('policy',rid)
            cfg=prior['config'];self.bind(rid,{'kind':'registered','config':cfg,'parent_id':data['id']})
            j,_=self.registered.create(cfg,rid);return self.get('registered',j['id'])

    def export(self,kind,ident):
        return self.registered.export_bundle(ident) if kind=='registered' else self.policy.export(ident) if kind=='policy' else None

    def close(self):
        if self.lease.handle.closed:return
        try:
            if self.policy:self.policy.close()
        finally:
            try:
                if self.registered:self.registered.close()
            finally:self.lease.close()


@contextmanager
def serve(root,policy=None,port=0,study=None):
    console=Console(root,policy,study)
    closing=threading.Event()
    class Server(ThreadingHTTPServer):
        allow_reuse_address=False
        daemon_threads=False
        block_on_close=True
        def server_bind(self):
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            super().server_bind()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup();self.connection.settimeout(5)
        def log_message(self,*a):pass
        def host(self):
            return self.headers.get_all('Host',[])==[f'127.0.0.1:{self.server.server_port}']
        def send(self,status,value,content='application/json; charset=utf-8',filename=None):
            raw=value if type(value) is bytes else json.dumps(value,ensure_ascii=False).encode('utf8')
            self.send_response(status);self.send_header('Content-Type',content);self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            try:
                self.end_headers();self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                self.close_connection=True  # peer cancelled; do not attempt a second response
        def path_only(self):
            p=urlsplit(self.path);return p.path if not p.query and not p.fragment and not p.scheme and not p.netloc else None
        def do_GET(self):
            if not self.host():return self.send(403,{'error':'local Host required'})
            p=self.path_only()
            try:
                if p=='/':return self.send(200,(ROOT/'scripts/qa_console.html').read_bytes(),'text/html; charset=utf-8')
                if p=='/console.js':return self.send(200,(ROOT/'scripts/qa_console.js').read_bytes(),'application/javascript')
                if p=='/health':return self.send(200,{'status':'ok','mode':SCHEMA,'policy_available':console.policy.available})
                if p=='/study' and console.study:
                    rows,payloads,bound=load_study(console.study);_,_,decision=build_study_decision(rows,payloads,bound);return self.send(200,render_study(rows,decision).replace('/package/','/study/package/').replace('/decision/','/study/decision/').encode('utf8'),'text/html; charset=utf-8')
                if console.study and p in {'/study/decision/bundle','/study/decision/receipt'}:
                    bundle,receipt,_=build_study_decision(*load_study(console.study));return self.send(200,bundle if p.endswith('/bundle') else receipt,'application/json',BUNDLE_FILE if p.endswith('/bundle') else RECEIPT_FILE)
                if console.study and (sm:=re.fullmatch(r'/study/package/(0\.22\.[78])/([a-z-]+)',p or '')):
                    _,payloads,bound=load_study(console.study);key=sm.groups()
                    if key in payloads:return self.send(200,payloads[key],'application/json',bound[key]['file'])
                if p=='/api/study' and console.study:
                    rows,_,_=load_study(console.study);return self.send(200,{'cases':[{'version':v,'case':c,'status':r['observed']['status'],'http':r['observed']['http'],'count':r['observed']['count'],'expected':r['expected_count']} for (v,c),r in rows.items()]})
                if p=='/api/catalog':return self.send(200,console.catalog())
                if p=='/api/history':return self.send(200,{'runs':console.history()})
                if p=='/api/reproduce/history':return self.send(200,{'reproductions':console.reproduction.history()})
                reproduction=re.fullmatch(r'/api/reproduce/([a-f0-9]{32})',p or '')
                if reproduction:
                    try:v=console.reproduction.view(reproduction.group(1))
                    except ReproductionError as error:return self.send(422,{'error':error.code})
                    if not v:return self.send(404,{'error':'unknown_reproduction'})
                    return self.send(200,v)

                pair=re.fullmatch(r'/api/compare/(registered|policy)/([a-f0-9]{32})/([a-f0-9]{32})(/export)?',p or '')
                if pair:
                    kind,left,right,action=pair.groups()
                    try:raw,projection,receipt=compare_records(console,kind,left,right)
                    except CompareError as error:return self.send(422,{'error':error.code})
                    except (ValueError,KeyError,TypeError,AttributeError,RecursionError,OverflowError):return self.send(422,{'error':'invalid_evidence'})
                    if action:return self.send(200,raw,'application/json',f"qa-compare-{receipt['sha256'][:16]}.json")
                    return self.send(200,{'selection':{'kind':kind,'left':left,'right':right},'comparison':projection,'receipt':receipt})

                m=re.fullmatch(r'/api/runs/(registered|policy)/([a-f0-9]{32})(/export)?',p or '')
                if m:
                    kind,ident,action=m.groups();r=console.get(kind,ident)
                    if not r:return self.send(404,{'error':'unknown run'})
                    if action:
                        raw=console.export(kind,ident)
                        if not raw or not r['export'] or sha(raw)!=r['export']['sha256']:return self.send(409,{'error':'bound evidence unavailable'})
                        return self.send(200,raw,'application/json',r['export']['filename'])
                    return self.send(200,r)
                return self.send(404,{'error':'not found'})
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error,RecursionError,OverflowError):return self.send(500,{'error':'local evidence unavailable'})
        def do_POST(self):
            self.close_connection=True
            if not self.host():return self.send(403,{'error':'local Host required'})
            if closing.is_set():return self.send(503,{'error':'console shutting down'})
            origin=f'http://127.0.0.1:{self.server.server_port}'
            if self.headers.get_all('Origin',[]) not in ([],[origin]):return self.send(403,{'error':'same origin required'})
            if self.headers.get_all('Content-Type',[])!=['application/json']:return self.send(415,{'error':'JSON required'})
            path=self.path_only()
            if path not in {'/api/run','/api/replay','/api/reproduce/preview','/api/reproduce/start','/api/reproduce/resume'}:return self.send(404,{'error':'not found'})
            maximum=IMPORT_BODY_LIMIT if path in {'/api/reproduce/preview','/api/reproduce/start'} else 4096
            digits=6 if maximum==IMPORT_BODY_LIMIT else 4
            lengths=self.headers.get_all('Content-Length',[])
            if self.headers.get('Transfer-Encoding') or len(lengths)!=1 or not re.fullmatch(r'[0-9]{1,'+str(digits)+r'}',lengths[0]) or not 1<=int(lengths[0])<=maximum:
                return self.send(400,{'error':'bounded body required'})
            self.connection.settimeout(3)
            try:
                raw=self.rfile.read(int(lengths[0]))
                if len(raw)!=int(lengths[0]):raise ValueError('incomplete body')
                def no_duplicates(pairs):
                    d={}
                    for k,v in pairs:
                        if k in d:raise ValueError('duplicate field')
                        d[k]=v
                    return d
                data=json.loads(raw.decode('utf8'),object_pairs_hook=no_duplicates)
                if closing.is_set():return self.send(503,{'error':'console shutting down'})
                if path=='/api/reproduce/preview':return self.send(200,reproduction_preview(data))
                if path=='/api/reproduce/start':result=console.reproduction.start(data)
                elif path=='/api/reproduce/resume':result=console.reproduction.resume(data)
                else:result=console.submit(data) if path=='/api/run' else console.replay(data)
                if not result:raise ValueError('missing binding')
                return self.send(202,result)
            except ReproductionError as error:return self.send(409 if error.code=='identity_conflict' else 422,{'error':error.code})
            except QueueConflict:return self.send(409,{'error':'request identity conflict'})
            except QueueFull:return self.send(429,{'error':'local queue full'})
            except (ValueError,KeyError,TypeError,UnicodeError,RecursionError,TimeoutError,OSError):return self.send(400,{'error':'invalid fixed console request'})
    try:server=Server(('127.0.0.1',port),Handler)
    except BaseException:console.close();raise
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}',console
    finally:
        closing.set()
        server.shutdown();server.server_close();thread.join(timeout=3)
        console.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--policy',type=Path);p.add_argument('--port',type=int,default=8895);p.add_argument('--study',type=Path);a=p.parse_args()
    with serve(a.out,a.policy,a.port,a.study) as (base,_):
        print(base,flush=True)
        try:threading.Event().wait()
        except KeyboardInterrupt:pass
