"""Safe fixed synthetic PocketBase evidence export, independent offline verification and replay."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import sqlite3
import uuid
from pocketbase_regression import PINS,CASES,CODES,Target,canonical,sha,write,fixed_scenario,execute,project,observed_match
from policy_workbench import strict_json_equal

SCHEMA='pocketbase-4704-evidence-v1'
KEYS={'schema','version','upstream_commit','archive_sha256','case','query','expected_codes','expected_count','observed','record_id','run_id','event_id','repeat_record_id','repeat_run_id','repeat_event_id','repeat_matched'}
OBS_KEYS={'http','status','codes','count','fingerprint','request_attempts','semantic_oracle_pass'}
def uuid4(value):
    try:return type(value) is str and str(uuid.UUID(value))==value and uuid.UUID(value).version==4
    except (ValueError,AttributeError):return False

def strict_load(path):
    return strict_load_bytes(Path(path).read_bytes())

def strict_load_bytes(raw):
    if type(raw) is not bytes or len(raw)>32768:raise ValueError('evidence exceeds fixed size')
    def no_dupes(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise ValueError('duplicate JSON field')
            d[k]=v
        return d
    p=json.loads(raw,object_pairs_hook=no_dupes)
    if canonical(p)!=raw:raise ValueError('noncanonical evidence bytes')
    return raw,p

def derive(code_list,count,case):
    if type(count) is not int or count<0 or type(code_list) is not list or any(type(x) is not str or x not in CODES for x in code_list) or len(code_list)!=count or len(set(code_list))!=len(code_list) or code_list!=sorted(code_list):raise ValueError('invalid fixed synthetic observations')
    expected=list(CASES[case][1]); violations=[]
    if code_list!=expected:violations.append('ordered-codes|list')
    if count!=len(expected):violations.append('total-items|list')
    return ('VIOLATION' if violations else 'PASSED',violations,not violations)

def verify(path,version,case,expected_record,expected_sha):
    return verify_bytes(Path(path).read_bytes(),version,case,expected_record,expected_sha)

def verify_bytes(raw,version,case,expected_record,expected_sha):
    raw,p=strict_load_bytes(raw)
    if version not in PINS or case not in CASES or not uuid4(expected_record) or not re.fullmatch(r'[a-f0-9]{64}',expected_sha):raise ValueError('invalid external anchors')
    if sha(raw)!=expected_sha or type(p) is not dict or set(p)!=KEYS or p['schema']!=SCHEMA:raise ValueError('schema or external SHA mismatch')
    if (p['version'],p['case'],p['record_id'])!=(version,case,expected_record):raise ValueError('external version/case/record mismatch')
    expected=list(CASES[case][1]);pin=PINS[version]
    if p['upstream_commit']!=pin['commit'] or p['archive_sha256']!=pin['archive_sha256'] or p['query']!=CASES[case][0] or p['expected_codes']!=expected or type(p['expected_count']) is not int or p['expected_count']!=len(expected):raise ValueError('preregistered contract mismatch')
    identities=[p[k] for k in ('record_id','run_id','event_id','repeat_record_id','repeat_run_id','repeat_event_id')]
    if not all(uuid4(x) for x in identities) or len(set(identities))!=6 or p['repeat_matched'] is not True:raise ValueError('invalid record identity/replay binding')
    obs=p['observed']
    if type(obs) is not dict or set(obs)!=OBS_KEYS or obs['http']!='200' or type(obs['request_attempts']) is not int or obs['request_attempts']!=1:raise ValueError('invalid bounded observed schema')
    status,fingerprint,oracle=derive(obs['codes'],obs['count'],case)
    if obs['status']!=status or obs['fingerprint']!=fingerprint or obs['semantic_oracle_pass'] is not oracle:raise ValueError('observation does not satisfy independently derived checker result')
    return p

def bound_packages(out):
    out=Path(out).resolve();summary=json.loads((out/'summary.json').read_bytes())
    if summary.get('preregistered_matrix_satisfied') is not True:raise ValueError('unaccepted matrix: preserve original evidence, do not export accepted study')
    conn=sqlite3.connect((out/'replay.db').as_uri()+'?mode=ro',uri=True)
    try:
        rows=conn.execute('select run_id,target_id,kind,status,parent_id,payload from runs order by rowid').fetchall();by_id={r[0]:r for r in rows}
        if len(rows)!=20:raise ValueError('unexpected persisted run count')
        packages=[]
        for row in summary['rows']:
            version,case=row['version'],row['case'];original=by_id[row['record_id']];repeat=by_id[row['repeat_record_id']]
            if original[2]!='execute' or original[4] is not None or repeat[2]!='replay' or repeat[4]!=original[0] or original[1]!=repeat[1]:raise ValueError('persisted parent link mismatch')
            a,b=json.loads(original[5]),json.loads(repeat[5]);target=a['scenario']['initial_fixture']['http_target'];match=re.fullmatch(r'http://127\.0\.0\.1:([0-9]+)',target['base_url'])
            if not match or original[1]!=a['scenario']['target_id'] or canonical(a['scenario'])!=canonical(asdict(fixed_scenario(version,case,int(match.group(1))))) or canonical(b['scenario'])!=canonical(a['scenario']):raise ValueError('persisted exact fixed scenario mismatch')
            pa,pb=project(version,case,a['run']),project(version,case,b['run'])
            for k in ('http','status','run_id','event_id','observed_codes','observed_count','fingerprint','request_attempts','semantic_oracle_pass'):
                if not strict_json_equal(pa[k],row[k]):raise ValueError('summary and persisted event mismatch')
            if not observed_match(pa,pb) or b['extra'].get('replay_matches') is not True or pb['run_id']!=row['repeat_run_id'] or pb['event_id']!=row['repeat_event_id']:raise ValueError('persisted replay mismatch')
            for proj,db_row in ((pa,original),(pb,repeat)):
                status,fp,oracle=derive(proj['observed_codes'],proj['observed_count'],case)
                if proj['http']!='200' or proj['status']!=status or db_row[3]!=status or proj['fingerprint']!=fp or proj['semantic_oracle_pass'] is not oracle:raise ValueError('persisted status or fingerprint differs from independent actual projection')
            expected_violation=(version,case)==('0.22.7','escaped-literal-percent')
            if pa['status']!=('VIOLATION' if expected_violation else 'PASSED') or (expected_violation and pa['observed_codes']!=['code%']):raise ValueError('actual persisted release regression matrix differs from preregistration')
            p={'schema':SCHEMA,'version':version,'upstream_commit':PINS[version]['commit'],'archive_sha256':PINS[version]['archive_sha256'],'case':case,'query':CASES[case][0],
               'expected_codes':list(CASES[case][1]),'expected_count':len(CASES[case][1]),'observed':{'http':pa['http'],'status':pa['status'],'codes':pa['observed_codes'],'count':pa['observed_count'],'fingerprint':pa['fingerprint'],'request_attempts':pa['request_attempts'],'semantic_oracle_pass':pa['semantic_oracle_pass']},
               'record_id':original[0],'run_id':pa['run_id'],'event_id':pa['event_id'],'repeat_record_id':repeat[0],'repeat_run_id':pb['run_id'],'repeat_event_id':pb['event_id'],'repeat_matched':True}
            anchor={'version':version,'case':case,'record_id':original[0],'sha256':sha(canonical(p)),'file':f'{version}-{case}.json'};packages.append((p,anchor))
        if len(packages)!=10 or {(p['version'],p['case']) for p,a in packages}!={(v,c) for v in PINS for c in CASES}:raise ValueError('incomplete fixed DB matrix')
        return packages
    finally:conn.close()

def export_study(out):
    out=Path(out).resolve();packages=bound_packages(out);package_dir=out/'packages';package_dir.mkdir(exist_ok=False);anchors=[]
    for p,a in packages:
        path=package_dir/a['file'];write(path,p);verify(path,a['version'],a['case'],a['record_id'],a['sha256']);anchors.append(a)
    write(out/'external-anchors.json',{'db_runs':20,'anchors':anchors});return anchors

def replay(path,version,case,record,hash_value,assets,out):
    package=verify(path,version,case,record,hash_value);out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);target=Target(version,assets,out/'owned-target')
    try:
        target.start();target.seed();before=target.assert_fixture();target.assert_owned_local();_,run=execute(version,case,target.port);actual=project(version,case,run);after=target.assert_fixture()
        if after!=before:raise ValueError('actual fixture changed during replay')
        keys={'http':'http','status':'status','codes':'observed_codes','count':'observed_count','fingerprint':'fingerprint','request_attempts':'request_attempts','semantic_oracle_pass':'semantic_oracle_pass'}
        matched=all(strict_json_equal(package['observed'][k],actual[v]) for k,v in keys.items());result={'replay_matches':matched,'version':version,'case':case,'run_id':actual['run_id'],'event_id':actual['event_id'],'observed':{k:actual[v] for k,v in keys.items()},'listener':target.listener,'fixture_unchanged':after==before,'owned_loopback_connection_samples':target.connection_checks}
    finally:target.stop()
    result['owned_exit_code']=target.exit_code;write(out/'replay-result.json',result);return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);subs=p.add_subparsers(dest='action',required=True);e=subs.add_parser('export');e.add_argument('--study',required=True,type=Path)
    for action in ('verify','replay'):
        s=subs.add_parser(action);s.add_argument('package',type=Path);s.add_argument('--version',choices=PINS,required=True);s.add_argument('--case',choices=CASES,required=True);s.add_argument('--expected-record',required=True);s.add_argument('--expected-sha256',required=True)
        if action=='replay':s.add_argument('--assets',required=True,type=Path);s.add_argument('--out',required=True,type=Path)
    a=p.parse_args()
    try:
        if a.action=='export': print('exported verified packages',len(export_study(a.study)))
        elif a.action=='verify':verify(a.package,a.version,a.case,a.expected_record,a.expected_sha256);print('VERIFIED: fixed synthetic package and external selected version/case/record/SHA anchors; not a signature')
        else:
            result=replay(a.package,a.version,a.case,a.expected_record,a.expected_sha256,a.assets,a.out);print(json.dumps(result));raise SystemExit(0 if result['replay_matches'] else 1)
    except (ValueError,TypeError,KeyError,OSError,AssertionError,RecursionError) as exc:
        print('REJECTED: invalid fixed evidence or external binding');raise SystemExit(2)
