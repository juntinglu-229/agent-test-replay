"""Actual local database/record/report cross-check; no upstream process or external I/O."""
import argparse,copy,http.client,json,shutil,sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from pocketbase_regression import PINS,CASES,CODES,canonical,sha,write
from pocketbase_evidence import bound_packages,verify
from pocketbase_report import load,serve

def require(condition,reason):
    if not condition:raise ValueError(reason)

def check(study,out):
    study=Path(study).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);checks=[];package_pairs=bound_packages(study);require(len(package_pairs)==10,'wrong package count')
    values,files,anchors=load(study);require(len(values)==10,'wrong report package count');checks.append('10 actual persisted packages independently loaded')
    for version in PINS:
        db=sqlite3.connect((study/version/'data/data.db').as_uri()+'?mode=ro',uri=True)
        try:result=[x[0] for x in db.execute('select code from replay_stock order by code').fetchall()];require(result==list(CODES),'wrong actual upstream fixture')
        finally:db.close()
        checks.append('actual upstream SQLite synthetic fixture exact '+version)
    db=sqlite3.connect((study/'replay.db').as_uri()+'?mode=ro',uri=True)
    try:
        rows=db.execute('select kind,status,parent_id,payload from runs').fetchall();require(len(rows)==20,'wrong actual persisted run count')
        require(sum(x[0]=='execute' for x in rows)==10 and sum(x[0]=='replay' for x in rows)==10 and sum(x[1]=='VIOLATION' for x in rows)==2,'wrong actual matrix summary')
        for kind,status,parent,payload in rows:
            p=json.loads(payload);events=p['run']['events'];require(len(events)==1 and events[0]['details']['method']=='GET' and events[0]['details']['request_body'] is None,'wrong observed request budget/method')
            require(events[0]['trace_id']=='list' and 'authorization' not in json.dumps(p).lower(),'unexpected authorization or operation')
        checks.append('20 actual Replay runs, 10+10, 2 violations, one serialized unauthenticated GET each')
        # Backup read-only actual DB (including committed WAL contents) into a
        # separate private negative-control test folder; never alter original.
        tamper=out/'tampered-copy';tamper.mkdir();backup=sqlite3.connect(tamper/'replay.db')
        try:db.backup(backup)
        finally:backup.close()
    finally:db.close()
    shutil.copyfile(study/'summary.json',tamper/'summary.json');shutil.copyfile(study/'external-anchors.json',tamper/'external-anchors.json');shutil.copytree(study/'packages',tamper/'packages')
    bad=copy.deepcopy(values[('0.22.7','escaped-literal-percent')]);bad['observed'].update(codes=bad['expected_codes'],count=bad['expected_count'],status='PASSED',fingerprint=[],semantic_oracle_pass=True)
    index=json.loads((tamper/'external-anchors.json').read_bytes());a=next(x for x in index['anchors'] if x['version']=='0.22.7' and x['case']=='escaped-literal-percent');file=tamper/'packages'/a['file'];write(file,bad);a['sha256']=sha(file.read_bytes());write(tamper/'external-anchors.json',index)
    # If the external anchor itself is compromised, the standalone verifier
    # checks schema/consistency only; the local report must still reject the
    # fabricated result against the actual persisted database.
    verify(file,a['version'],a['case'],a['record_id'],a['sha256'])
    try:load(tamper)
    except ValueError:checks.append('rehashed package plus index tampering rejected against actual DB')
    else:raise AssertionError('tampered report accepted')
    # Stronger negative: mutate only the copied DB and copied summary into a
    # coherent all-pass observation while leaving matrix=true. The independent
    # checker must not trust that boolean or display one old regression.
    copy_summary=json.loads((tamper/'summary.json').read_bytes());row=next(r for r in copy_summary['rows'] if r['version']=='0.22.7' and r['case']=='escaped-literal-percent');row.update(status='PASSED',observed_codes=list(CASES[row['case']][1]),observed_count=3,semantic_oracle_pass=True,fingerprint=[])
    write(tamper/'summary.json',copy_summary);mutated=sqlite3.connect(tamper/'replay.db')
    try:
        for ident in (row['record_id'],row['repeat_record_id']):
            payload=json.loads(mutated.execute('select payload from runs where run_id=?',(ident,)).fetchone()[0]);run=payload['run'];run['status']='PASSED';run['violations']=[];run['fingerprint']=[];body={'items':[{'code':x} for x in CASES[row['case']][1]],'totalItems':3};run['events'][0]['details']['response_body']=body
            mutated.execute('update runs set status=?,payload=? where run_id=?',('PASSED',json.dumps(payload),ident))
        mutated.commit()
    finally:mutated.close()
    try:bound_packages(tamper)
    except ValueError as exc:
        require('matrix differs' in str(exc),'wrong rejection reason for coherent alternate matrix');checks.append('summary matrix=true cannot admit coherent all-pass copied DB')
    else:raise AssertionError('independent accepted incorrect matrix')
    with serve(study) as (base,_):
        u=urlsplit(base)
        def req(method,path,headers=None):
            c=http.client.HTTPConnection(u.hostname,u.port,timeout=3)
            try:c.request(method,path,headers=headers or {});r=c.getresponse();return r.status,r.read()
            finally:c.close()
        require(req('GET','/')[0]==200,'report homepage failed')
        require(req('GET','/package/0.22.7/escaped-literal-percent')[1]==files[('0.22.7','escaped-literal-percent')],'report download mismatch')
        require(req('GET','/package/0.22.9/escaped-literal-percent')[0]==404,'unknown version not refused')
        require(req('GET','/package/0.22.7/..%2fexternal-anchors.json')[0]==404,'invalid path not refused')
        require(req('GET','/',{'Host':'example.invalid'})[0]==403,'foreign Host not refused')
        require(req('POST','/')[0]==405,'report writes not refused');checks.append('actual report GET/download, unknown/traversal 404, Host403, POST405')
    report={'checks':checks,'actual_upstream_databases':2,'actual_replay_runs':20,'packages':10,'tamper_rejected':True};write(out/'independent-summary.json',report);return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--study',required=True,type=Path);p.add_argument('--out',required=True,type=Path);a=p.parse_args();print(json.dumps(check(a.study,a.out)))
