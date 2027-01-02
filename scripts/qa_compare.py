"""Bounded, read-only paired QA evidence. No target execution or external requests."""
from __future__ import annotations
import argparse
from hashlib import sha256
import json, math, re, sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'platform/scripts')]
from verify_registered_export import verify as verify_registered
from policy_real_acceptance import verify_export as verify_policy, pointer
from policy_workbench import strict_json_equal

SCHEMA='qa-console-paired-evidence-v1'
MAX_BYTES=256*1024
HEX=re.compile(r'[a-f0-9]{64}')
JOB=re.compile(r'[a-f0-9]{32}')
UUID=re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
POLICY_PRESETS={'historical-amount','historical-procedure','missing-year','conflicting-years','current-unknown','checker-negative'}
PTR_LABELS={'/historical_amount':'历史金额','/formula/source_id':'规则来源','/eligibility/state':'资格状态',
            '/status':'政策状态','/selection/decision':'版本决策','/validity/current_policy_verified':'当前政策已核实','/required_facts':'需补充字段'}
VALUE_LABELS={'A2','unknown','archive_only','claim','unverified_answer','year_missing','ambiguous','current','purchase_date','historical_estimate','eligible','ineligible','verified_answer','confirmed','year_conflict','A1','V26-DEADLINE'}
TARGET_LABELS={'reservation_v1':'预订容量与幂等','order_inventory_v1':'订单库存与账本','policy':'历史政策咨询'}


class CompareError(ValueError):
    """Only fixed explanatory error codes cross the HTTP boundary."""
    def __init__(self,code):self.code=code;super().__init__(code)


def require(ok,code='invalid_evidence'):
    if not ok:raise CompareError(code)


def exact(o,keys):require(type(o) is dict and set(o)==set(keys.split()))


def digest(raw):return sha256(raw).hexdigest()


def canonical(obj):return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')


def strict_load(raw,max_bytes=MAX_BYTES):
    require(type(raw) is bytes and 1<=len(raw)<=max_bytes)
    def pairs(items):
        out={}
        for k,v in items:
            require(k not in out);out[k]=v
        return out
    def reject_const(_):raise CompareError('invalid_evidence')
    return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=reject_const)


def ishex(s):return type(s) is str and HEX.fullmatch(s) is not None


def isjob(s):return type(s) is str and JOB.fullmatch(s) is not None


def isuuid(s):return type(s) is str and UUID.fullmatch(s) is not None


def finite_value(v):
    # Never copy arbitrary response strings or whole source objects into paired evidence.
    if v is None or type(v) is bool:return True
    if type(v) in (int,float):return math.isfinite(v) and abs(v)<=10000000
    if type(v) is str:return v in VALUE_LABELS
    if type(v) is list:return len(v)<=8 and all(type(x) is str and x in VALUE_LABELS for x in v)
    return False


def policy_preset(case,wrong):
    require(type(wrong) is bool and type(case) is str)
    require(case in POLICY_PRESETS-{'checker-negative'})
    require(not wrong or case=='historical-amount')
    return 'checker-negative' if wrong else case


def policy_projection(record):
    """Select only exact known policy constraints from a verified persisted record."""
    run=record['run']; events=run['events'];require(type(events) is list and len(events)==1,'unavailable')
    event=events[0];outcome=event['outcome'];body=event.get('details',{}).get('response_body')
    require(type(outcome) is str and (outcome=='TRANSPORT_ERROR' or re.fullmatch(r'[1-5][0-9]{2}',outcome)),'unavailable')
    fields=[]
    rules=record['scenario']['initial_fixture']['http_target']['constraints']
    for rule in rules:
        if rule['kind']!='json_equals':continue
        try:value=pointer(body,rule['pointer']);present=True
        except (KeyError,IndexError,TypeError,ValueError):value=None;present=False
        require(not present or finite_value(value),'unsupported_projection')
        fields.append({'pointer':rule['pointer'],'present':present,'actual':value})
    return {'outcome':outcome,'fields':fields}


def verify_policy_projection(proj,package):
    exact(proj,'outcome fields');outcome=proj['outcome'];require(type(outcome) is str and (outcome=='TRANSPORT_ERROR' or re.fullmatch(r'[1-5][0-9]{2}',outcome)))
    constraints=package['scenario']['initial_fixture']['http_target']['constraints'];rules=[r for r in constraints if r['kind']=='json_equals']
    require(type(proj['fields']) is list and len(proj['fields'])==len(rules))
    rows=[];fps=[];missing=outcome=='TRANSPORT_ERROR'
    if outcome!='TRANSPORT_ERROR' and outcome!='200':fps.append('http-ok|answer')
    for field,rule in zip(proj['fields'],rules):
        exact(field,'pointer present actual');require(field['pointer']==rule['pointer'] and field['pointer'] in PTR_LABELS and type(field['present']) is bool)
        require((field['present'] and finite_value(field['actual'])) or (not field['present'] and field['actual'] is None))
        if outcome=='TRANSPORT_ERROR':require(not field['present'])
        match=field['present'] and strict_json_equal(field['actual'],rule['equals'])
        if not field['present']:missing=True
        elif not match:fps.append(rule['constraint_id']+'|'+rule['operation_id'])
        rows.append({'key':field['pointer'],'label':PTR_LABELS[field['pointer']],'expected':rule['equals'],'observed':field['actual'],'present':field['present'],'match':match})
    state='INDETERMINATE' if missing else 'VIOLATION' if fps else 'PASSED'
    fps=[] if missing else sorted(fps)
    require(state==package['expected_status'] and fps==package['expected_fingerprint'],'policy_projection_mismatch')
    return {'state':state,'fingerprints':fps,'http':outcome,'fields':rows}


def registered_side(view,raw):
    e=view['export'];a=e['anchors']
    anchor={'kind':'registered','record_id':e['job_id'],'raw_sha256':e['sha256'],
            'expected':{'job_id':e['job_id'],'request_sha256':a['request_id_sha256'],'run_id':e['run_id'],'config_sha256':e['config_sha256'],
                        'result_sha256':a['source_result_sha256'],'payload_sha256':a['payload_sha256']}}
    require(view['id']==e['job_id'],'unavailable')
    return {'anchor':anchor,'package_utf8':raw.decode('utf8'),'projection':None}


def policy_side(view,raw,record,record_sha):
    e=view['export'];require(record['run_id']==e['record_id'] and ishex(record_sha),'unavailable')
    proj=policy_projection(record)
    anchor={'kind':'policy','record_id':e['record_id'],'raw_sha256':e['sha256'],
            'source_record_sha256':record_sha,'projection_sha256':digest(canonical(proj)),
            'case':e['case'],'wrong':e['wrong'],'expected_status':e['expected_status'],'fingerprint':e['fingerprint']}
    return {'anchor':anchor,'package_utf8':raw.decode('utf8'),'projection':proj}


def verify_side(side):
    exact(side,'anchor package_utf8 projection');a=side['anchor'];require(type(a) is dict and type(side['package_utf8']) is str)
    raw=side['package_utf8'].encode('utf8');require(1<=len(raw)<=65536 and ishex(a.get('raw_sha256')) and digest(raw)==a['raw_sha256'])
    if a.get('kind')=='registered':
        exact(a,'kind record_id raw_sha256 expected');require(isjob(a['record_id']) and side['projection'] is None)
        verify_registered(raw,a['expected']);p=strict_load(raw,32768)['payload'];require(a['record_id']==p['job_id'])
        q=p['qa'];c=p['config'];ex=p['execution'];bus=q['business'];order=c['target']=='order_inventory_v1'
        fields=[{'key':'units','label':'实际业务单位','expected':c['quantity'],'observed':p['units_observed'],'present':True},
                {'key':'available','label':'剩余库存' if order else '可用容量','expected':c['limit']-c['quantity'],'observed':bus['stock']['remaining_stock'] if order else bus['inventory']['available'],'present':True},
                {'key':'reused','label':'重试复用原回执','expected':True,'observed':bus['retry_receipt_reused'],'present':True}]
        if order:fields += [{'key':'orders','label':'订单数量','expected':1,'observed':bus['stock']['order_count'],'present':True},
                           {'key':'ledger','label':'账本总额（合成单位）','expected':7*c['quantity'],'observed':bus['stock']['ledger_credit'],'present':True}]
        for x in fields:x['match']=strict_json_equal(x['observed'],x['expected'])
        return {'kind':'registered','record_id':a['record_id'],'target':c['target'],'mode':c['mode'],'condition':{k:c[k] for k in ('schema_version','target','limit','quantity')},
                'state':p['run_status'],'qa':q['status'],'fingerprints':q['fingerprint'],'fields':fields,
                'trace':{'attempts':ex['attempt_count'],'effects':ex['effect_count'],'tasks':ex['tasks'],'crash_http_status':ex['crash_http_status'],
                         'stale_finish_rejected':ex['stale_finish_rejected'],'stale_effect_rejected':ex['stale_effect_rejected']}}
    if a.get('kind')=='policy':
        exact(a,'kind record_id raw_sha256 source_record_sha256 projection_sha256 case wrong expected_status fingerprint')
        require(isuuid(a['record_id']) and ishex(a['source_record_sha256']) and ishex(a['projection_sha256']) and digest(canonical(side['projection']))==a['projection_sha256'])
        preset=policy_preset(a['case'],a['wrong']);require(a['expected_status'] in ('PASSED','VIOLATION','INDETERMINATE'))
        package=strict_load(raw,65536)
        require(type(package['package_version']) is int and package['package_version']==1)
        # Existing fixed-scenario independent verifier uses a temporary local file, never runs a target.
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'package.json';path.write_bytes(raw)
            verify_policy(path,{'source_run_id':a['record_id'],'sha256':a['raw_sha256'],'expected_status':a['expected_status'],'fingerprint':a['fingerprint']},a['case'],a['wrong'])
        proj=verify_policy_projection(side['projection'],package)
        return {'kind':'policy','record_id':a['record_id'],'target':'policy','mode':preset,'condition':{'preset':preset},
                'state':proj['state'],'qa':proj['state'],'fingerprints':proj['fingerprints'],'fields':proj['fields'],'trace':{'http':proj['http']}}
    raise CompareError('invalid_evidence')


def compare_sides(left,right):
    a,b=verify_side(left),verify_side(right)
    require(a['kind']==b['kind'] and a['target']==b['target'],'different_target')
    require(a['record_id']!=b['record_id'],'same_run')
    require(strict_json_equal(a['condition'],b['condition']),'different_condition')
    mode='controlled_fault_contrast' if a['kind']=='registered' and a['mode']!=b['mode'] else 'same_conditions'
    require(len(a['fields'])==len(b['fields']))
    fields=[]
    for x,y in zip(a['fields'],b['fields']):
        require(x['key']==y['key'] and strict_json_equal(x['expected'],y['expected']))
        comparable=x['present'] and y['present']
        fields.append({'key':x['key'],'label':x['label'],'expected':x['expected'],'left':x['observed'],'right':y['observed'],
                       'left_present':x['present'],'right_present':y['present'],'left_match':x['match'],'right_match':y['match'],
                       'change':'unknown' if not comparable else 'same' if strict_json_equal(x['observed'],y['observed']) else 'different'})
    old,new=set(a['fingerprints']),set(b['fingerprints'])
    uncertain=a['state']=='INDETERMINATE' or b['state']=='INDETERMINATE'
    return {'kind':a['kind'],'target':a['target'],'target_label':TARGET_LABELS[a['target']],'mode':mode,'condition':a['condition'],
            'left':{k:a[k] for k in ('record_id','mode','state','qa','trace')},'right':{k:b[k] for k in ('record_id','mode','state','qa','trace')},
            'fields':fields,'fingerprints':{'left':sorted(old),'right':sorted(new),'comparable':not uncertain,'added':[] if uncertain else sorted(new-old),'removed':[] if uncertain else sorted(old-new)},
            'status_changed':a['state']!=b['state'],'uncertain':uncertain,
            'scope':'recorded_independent_local_runs_not_causal_attestation'}


def build_pair(left,right):
    projection=compare_sides(left,right)
    payload={'schema':SCHEMA,'left':left,'right':right,'comparison':projection}
    raw=canonical(payload)+b'\n';require(len(raw)<=MAX_BYTES)
    receipt={'schema':SCHEMA,'sha256':digest(raw),'left_anchor_sha256':digest(canonical(left['anchor'])),'right_anchor_sha256':digest(canonical(right['anchor'])),
             'left_record_id':left['anchor']['record_id'],'right_record_id':right['anchor']['record_id'],'left_package_sha256':left['anchor']['raw_sha256'],'right_package_sha256':right['anchor']['raw_sha256']}
    return raw,projection,receipt


def verify_pair(raw,expected_sha,expected_left,expected_right):
    require(all(ishex(x) for x in (expected_sha,expected_left,expected_right)) and digest(raw)==expected_sha,'external_binding_mismatch')
    p=strict_load(raw);exact(p,'schema left right comparison');require(p['schema']==SCHEMA and raw==canonical(p)+b'\n')
    require(digest(canonical(p['left']['anchor']))==expected_left and digest(canonical(p['right']['anchor']))==expected_right,'external_binding_mismatch')
    actual=compare_sides(p['left'],p['right']);require(canonical(actual)==canonical(p['comparison']),'comparison_mismatch')
    return {'verified':True,'schema':SCHEMA,'scope':actual['scope'],'target':actual['target'],'mode':actual['mode'],'left':actual['left']['record_id'],'right':actual['right']['record_id']}


def from_console(console,kind,left_id,right_id):
    require(kind in ('registered','policy') and isjob(left_id) and isjob(right_id),'invalid_selection')
    require(left_id!=right_id,'same_run')
    sides=[]
    for ident in (left_id,right_id):
        view=console.get(kind,ident)
        require(view is not None and view.get('export') is not None,'unavailable')
        raw=console.export(kind,ident)
        require(raw is not None and digest(raw)==view['export']['sha256'],'unavailable')
        if kind=='registered':sides.append(registered_side(view,raw))
        else:
            link=console.policy.link(ident);record=console.policy.record(link)
            require(link is not None and record is not None,'unavailable')
            sides.append(policy_side(view,raw,record,link['record_sha']))
    return build_pair(*sides)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('file',type=Path)
    for name in ('pair-sha256','left-anchor-sha256','right-anchor-sha256'):p.add_argument('--expected-'+name,required=True)
    a=p.parse_args()
    try:
        require(1<=a.file.stat().st_size<=MAX_BYTES)
        result=verify_pair(a.file.read_bytes(),a.expected_pair_sha256,a.expected_left_anchor_sha256,a.expected_right_anchor_sha256)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        print(json.dumps({'verified':False,'error':'invalid_comparison_or_external_binding'}));raise SystemExit(1)
    print(json.dumps(result))


if __name__=='__main__':main()
