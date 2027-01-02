"""Portable registered comparison reproduction using the existing durable queue only."""
from __future__ import annotations
from contextlib import contextmanager
import json, math, sqlite3, sys, time, uuid
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"platform/src"))
from qa_compare import CompareError, canonical, digest, ishex, isjob, strict_load, verify_pair, from_console as compare_records
from agent_reliability_poc.p3_workbench import QueueConflict, QueueFull

SCHEMA='qa-registered-reproduction-v1'
TARGETS={'reservation_v1','order_inventory_v1'}
FINGERPRINTS={
    'reservation_v1':{'actual-run:capacity-exceeded|inventory-after','actual-run:reservation-quantity-exceeded|inventory-after','actual-run:retry-idempotency-violation|reserve-retry'},
    'order_inventory_v1':{'order:negative-stock|checkout','order:stock-conservation|checkout','order:ledger-reconciliation|checkout','order:retry-idempotency-violation|checkout'}}
FIELDS={'reservation_v1':('units','available','reused'),'order_inventory_v1':('units','available','reused','orders','ledger')}
TERMINAL={'SUCCEEDED','BLOCKED','ERROR','INTERRUPTED','FAILED'}
PAIR_LIMIT=256*1024
IMPORT_BODY_LIMIT=512*1024


class ReproductionError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)


def require(ok,code='invalid_recipe'):
    if not ok:raise ReproductionError(code)


def exact(value,keys):require(type(value) is dict and set(value)==set(keys.split()))


def integer(v,lo,hi):return type(v) is int and lo<=v<=hi


def snapshot(comparison):
    """Only bounded semantic fields, not original request IDs, URLs, trace payloads or elapsed time."""
    require(comparison['kind']=='registered','unsupported_pair')
    return {'left_state':comparison['left']['state'],'right_state':comparison['right']['state'],
            'left_qa':comparison['left']['qa'],'right_qa':comparison['right']['qa'],
            'left_fingerprints':comparison['fingerprints']['left'],'right_fingerprints':comparison['fingerprints']['right'],
            'fields':[{'key':f['key'],'expected':f['expected'],'left':f['left'],'right':f['right']} for f in comparison['fields']],
            'left_trace':{k:comparison['left']['trace'][k] for k in ('attempts','effects')},
            'right_trace':{k:comparison['right']['trace'][k] for k in ('attempts','effects')}}


def validate_recipe(recipe):
    exact(recipe,'schema target limit quantity source original')
    require(recipe['schema']==SCHEMA and recipe['target'] in TARGETS and integer(recipe['limit'],1,8) and integer(recipe['quantity'],1,recipe['limit']))
    target,limit,qty=recipe['target'],recipe['limit'],recipe['quantity']
    src=recipe['source'];exact(src,'pair_sha256 left_anchor_sha256 right_anchor_sha256 left_record_id right_record_id')
    require(all(ishex(src[k]) for k in ('pair_sha256','left_anchor_sha256','right_anchor_sha256')) and isjob(src['left_record_id']) and isjob(src['right_record_id']) and src['left_record_id']!=src['right_record_id'])
    o=recipe['original'];exact(o,'left_state right_state left_qa right_qa left_fingerprints right_fingerprints fields left_trace right_trace')
    require((o['left_state'],o['right_state'],o['left_qa'],o['right_qa'])==('SUCCEEDED','BLOCKED','PASS','FAIL'),'unsupported_pair')
    require(type(o['left_fingerprints']) is list and o['left_fingerprints']==[] and type(o['right_fingerprints']) is list and len(o['right_fingerprints'])>=1 and
            all(type(x) is str and x in FINGERPRINTS[target] for x in o['right_fingerprints']) and sorted(set(o['right_fingerprints']))==o['right_fingerprints'])
    expected={'units':qty,'available':limit-qty,'reused':True,'orders':1,'ledger':7*qty}
    require(type(o['fields']) is list and len(o['fields'])==len(FIELDS[target]))
    for f,key in zip(o['fields'],FIELDS[target]):
        exact(f,'key expected left right');require(f['key']==key)
        exp=expected[key];require(type(f['expected']) is type(exp) and f['expected']==exp and type(f['left']) is type(exp) and f['left']==exp)
        right=f['right']
        if key=='reused':require(type(right) is bool)
        elif key=='available':require(integer(right,-128,128))
        elif key=='units':require(integer(right,1,128))
        elif key=='orders':require(integer(right,0,16))
        else:require(integer(right,0,1024))
    require(any(type(f['right']) is not type(f['expected']) or f['right']!=f['expected'] for f in o['fields']))
    for key in ('left_trace','right_trace'):
        t=o[key];exact(t,'attempts effects');require(type(t['attempts']) is int and t['attempts']==5 and type(t['effects']) is int and t['effects']==1)
    return recipe


def preview(data,start=False):
    """Read only; require the actual full exported pair and independent anchors again at start."""
    exact(data,'pair_utf8 anchors request_id' if start else 'pair_utf8 anchors')
    if start:require(isjob(data['request_id']),'invalid_identity')
    require(type(data['pair_utf8']) is str,'invalid_import')
    raw=data['pair_utf8'].encode('utf8');require(1<=len(raw)<=PAIR_LIMIT,'invalid_import')
    a=data['anchors'];exact(a,'pair_sha256 left_anchor_sha256 right_anchor_sha256')
    require(all(ishex(v) for v in a.values()),'invalid_anchors')
    try:
        check=verify_pair(raw,a['pair_sha256'],a['left_anchor_sha256'],a['right_anchor_sha256'])
        package=strict_load(raw);c=package['comparison']
    except (CompareError,ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError,OSError) as e:
        raise ReproductionError('invalid_import') from e
    require(check['verified'] and c['kind']=='registered' and c['mode']=='controlled_fault_contrast' and c['left']['mode']=='normal' and c['right']['mode']=='faulty','unsupported_pair')
    condition=c['condition'];exact(condition,'schema_version target limit quantity')
    require(type(condition['schema_version']) is int and condition['schema_version']==1)
    recipe={'schema':SCHEMA,'target':condition['target'],'limit':condition['limit'],'quantity':condition['quantity'],
            'source':{**a,'left_record_id':c['left']['record_id'],'right_record_id':c['right']['record_id']},'original':snapshot(c)}
    validate_recipe(recipe)
    return {'recipe':recipe,'recipe_sha256':digest(canonical(recipe)),'preview_only':not start}


@contextmanager
def connect(path):
    db=sqlite3.connect(path,timeout=5);db.row_factory=sqlite3.Row
    try:
        with db:yield db
    finally:db.close()


class ReproductionStore:
    """No scheduler: groups two existing queue request identities, durably before submission."""
    def __init__(self,console):
        self.console=console;self.path=console.root/'reproduction.sqlite3'
        require(not self.path.is_symlink(),'invalid_store')
        with connect(self.path) as db:
            db.execute('create table if not exists reproduction(id text primary key,recipe_json text not null,recipe_sha256 text not null,left_request text unique not null,right_request text unique not null,left_job text unique,right_job text unique,created real not null,failure text)')

    def row(self,ident):
        require(isjob(ident),'invalid_identity')
        with connect(self.path) as db:r=db.execute('select * from reproduction where id=?',(ident,)).fetchone()
        if r is None:return None
        row=dict(r);raw=row['recipe_json'].encode('ascii');require(digest(raw)==row['recipe_sha256'],'corrupt_binding')
        recipe=strict_load(raw,16384);require(raw==canonical(recipe),'corrupt_binding');validate_recipe(recipe)
        require(isjob(row['left_request']) and isjob(row['right_request']) and row['left_request']!=row['right_request'] and ident not in (row['left_request'],row['right_request']),'corrupt_binding')
        require(self.console.binding(ident)=={'kind':'reproduction','recipe_sha256':row['recipe_sha256'],'left_request':row['left_request'],'right_request':row['right_request']},'corrupt_binding')
        require(type(row['created']) in (int,float) and math.isfinite(row['created']) and row['created']>0,'corrupt_binding')
        require(all(row[k] is None or isjob(row[k]) for k in ('left_job','right_job')) and
                (row['left_job'] is None or row['left_job']!=row['right_job']),'corrupt_binding')
        require(row['failure'] in (None,'queue_full','binding_conflict','submission_error'),'corrupt_binding')
        row['recipe']=recipe;return row

    def _set_failure(self,ident,error):
        with connect(self.path) as db:db.execute('update reproduction set failure=? where id=?',(error,ident))

    def _set_job(self,row,side,job):
        require(side in ('left','right') and isjob(job),'corrupt_binding')
        key=side+'_job'
        with connect(self.path) as db:
            current=db.execute('select '+key+' from reproduction where id=?',(row['id'],)).fetchone()
            require(current is not None and current[0] in (None,job),'corrupt_binding')
            db.execute('update reproduction set '+key+'=? where id=?',(job,row['id']))

    def _find(self,row,side):
        rid=row[side+'_request'];stored=row[side+'_job'];recipe=row['recipe'];preset='normal' if side=='left' else 'faulty'
        with self.console.registered.connect() as db:
            q=db.execute('select id from job where request_id=?',(rid,)).fetchone()
        if q is None:
            require(stored is None,'corrupt_binding')
            return None
        job=q[0];require(stored is None or stored==job,'corrupt_binding')
        view=self.console.get('registered',job)
        require(view is not None and view['request_id']==rid and view['target']==recipe['target'] and view['preset']==preset and
                type(view['config']['limit']) is int and view['config']['limit']==recipe['limit'] and type(view['config']['quantity']) is int and view['config']['quantity']==recipe['quantity'] and view.get('parent_id') is None,'corrupt_binding')
        return view

    def _new_request(self,db,exclude=()):
        for _ in range(8):
            rid=uuid.uuid4().hex
            if rid in exclude or self.console.binding(rid) is not None:continue
            if db.execute('select 1 from reproduction where left_request=? or right_request=?',(rid,rid)).fetchone():continue
            return rid
        raise ReproductionError('submission_error')

    def start(self,data):
        verified=preview(data,True);ident=data['request_id'];recipe=verified['recipe'];raw=canonical(recipe).decode('ascii');sha=verified['recipe_sha256']
        with self.console.lock:
            with connect(self.path) as db:
                db.execute('begin immediate')
                old=db.execute('select recipe_json,recipe_sha256,left_request,right_request from reproduction where id=?',(ident,)).fetchone()
                bound=self.console.binding(ident)
                if old:
                    if old[0]!=raw or old[1]!=sha:raise ReproductionError('identity_conflict')
                    require(bound=={'kind':'reproduction','recipe_sha256':sha,'left_request':old[2],'right_request':old[3]},'corrupt_binding')
                else:
                    if bound is not None:
                        # An owner can crash after the independent binding commits but before the group row.
                        # Recover exactly the already reserved identities; never mint new ones on retry.
                        if type(bound) is not dict or set(bound)!={'kind','recipe_sha256','left_request','right_request'} or bound['kind']!='reproduction' or bound['recipe_sha256']!=sha:
                            raise ReproductionError('identity_conflict')
                        left,right=bound['left_request'],bound['right_request']
                        require(isjob(left) and isjob(right) and len({ident,left,right})==3,'corrupt_binding')
                    else:
                        left=self._new_request(db,(ident,));right=self._new_request(db,(ident,left))
                        try:self.console.bind(ident,{'kind':'reproduction','recipe_sha256':sha,'left_request':left,'right_request':right})
                        except QueueConflict as error:raise ReproductionError('identity_conflict') from error
                    db.execute('insert into reproduction values(?,?,?,?,?,?,?, ?,NULL)',(ident,raw,sha,left,right,None,None,time.time()))
            return self._submit(ident)

    def resume(self,data):
        exact(data,'request_id');require(isjob(data['request_id']),'invalid_identity')
        with self.console.lock:
            return self._submit(data['request_id'])

    def _submit(self,ident):
        row=self.row(ident);require(row is not None,'unknown_reproduction')
        if row['failure']=='binding_conflict':return self.view(ident)
        recipe=row['recipe'];self._set_failure(ident,None)
        for side,preset in [('left','normal'),('right','faulty')]:
            existing=self._find(row,side)
            if existing:
                self._set_job(row,side,existing['id']);continue
            request={'request_id':row[side+'_request'],'target':recipe['target'],'preset':preset,'limit':recipe['limit'],'quantity':recipe['quantity']}
            try:
                v=self.console.submit(request)
                require(v is not None and isjob(v['id']),'submission_error')
                self._set_job(row,side,v['id'])
            except QueueFull:
                self._set_failure(ident,'queue_full');break
            except QueueConflict:
                self._set_failure(ident,'binding_conflict');break
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error):
                self._set_failure(ident,'submission_error');break
        return self.view(ident)

    def view(self,ident):
        row=self.row(ident)
        if row is None:return None
        a,b=self._find(row,'left'),self._find(row,'right')
        def brief(v):return None if v is None else {'id':v['id'],'state':v['state'],'qa':v['qa'],'export_available':v.get('export') is not None}
        out={'id':ident,'recipe':row['recipe'],'recipe_sha256':row['recipe_sha256'],'created':row['created'],
             'left':brief(a),'right':brief(b),'failure':row['failure'],'state':'PARTIAL','retryable':row['failure']!='binding_conflict','comparison_available':False,'fresh':None,'matches':None}
        if a is None or b is None:return out
        out.update(state='RUNNING',retryable=False)
        if a['state'] not in TERMINAL or b['state'] not in TERMINAL:return out
        if not a.get('export') or not b.get('export'):
            out['state']='INDETERMINATE';return out
        try:
            _,comparison,_=compare_records(self.console,'registered',a['id'],b['id'])
            fresh=snapshot(comparison);matches=canonical(fresh)==canonical(row['recipe']['original'])
        except (ValueError,KeyError,TypeError,AttributeError,OSError,RecursionError,OverflowError,sqlite3.Error):
            out['state']='INDETERMINATE';return out
        out.update(state='MATCHED' if matches else 'DIFFERENT',fresh=fresh,matches=matches,comparison_available=True)
        return out

    def history(self):
        with connect(self.path) as db:ids=[r[0] for r in db.execute('select id from reproduction order by created desc limit 30')]
        out=[]
        for ident in ids:
            try:
                r=self.row(ident)
                out.append({'id':ident,'target':r['recipe']['target'],'limit':r['recipe']['limit'],'quantity':r['recipe']['quantity'],'created':r['created']})
            except (ValueError,KeyError,TypeError,UnicodeError,RecursionError):
                if isjob(ident):out.append({'id':ident,'corrupt':True})
        return out
