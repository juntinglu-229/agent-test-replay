"""Bounded offline handoff for the one recorded real PocketBase #4704 release study."""
from __future__ import annotations
import argparse,json,re,sys
from pathlib import Path
from pocketbase_regression import PINS,CASES,canonical,sha
from pocketbase_evidence import verify_bytes,uuid4

SCHEMA='pocketbase-4704-release-decision-v1'
RECEIPT_SCHEMA='pocketbase-4704-decision-receipt-v1'
ORDER=tuple((v,c) for v in sorted(PINS) for c in sorted(CASES))
BUNDLE_LIMIT=128*1024
RECEIPT_LIMIT=16*1024
ID_KEYS=('record_id','run_id','event_id','repeat_record_id','repeat_run_id','repeat_event_id')
BUNDLE_FILE='pocketbase-4704-release-decision.json'
RECEIPT_FILE='pocketbase-4704-independent-receipt.json'


def require(ok,why):
    if not ok:raise ValueError(why)


def exact(value,keys):
    require(type(value) is dict and set(value)==set(keys),'invalid exact fields')


def ishex(value):return type(value) is str and re.fullmatch(r'[a-f0-9]{64}',value) is not None


def decode(raw,limit):
    require(type(raw) is bytes and 1<=len(raw)<=limit,'invalid bounded canonical input size')
    def unique(pairs):
        d={}
        for key,value in pairs:
            require(key not in d,'duplicate JSON field');d[key]=value
        return d
    try:
        value=json.loads(raw,object_pairs_hook=unique)
        require(canonical(value)==raw,'noncanonical JSON bytes')
        return value
    except (TypeError,UnicodeError,RecursionError,OverflowError) as e:raise ValueError('invalid canonical JSON') from e


def read_bounded(path,limit):
    path=Path(path)
    with path.open('rb') as f:raw=f.read(limit+1)
    require(1<=len(raw)<=limit,'invalid bounded input size')
    return raw


def derive_decision(packages):
    require(set(packages)==set(ORDER),'incomplete release matrix')
    ids=[];status_counts={v:{'passed':0,'violations':0} for v in PINS};controls=0
    for key in ORDER:
        version,case=key;p=packages[key];o=p['observed'];ids.extend(p[k] for k in ID_KEYS)
        require(o['http']=='200' and type(o['request_attempts']) is int and o['request_attempts']==1 and p['repeat_matched'] is True,'request/repeat contract mismatch')
        old_defect=key==('0.22.7','escaped-literal-percent')
        if old_defect:
            require(o['status']=='VIOLATION' and o['codes']==['code%'] and o['count']==1 and p['expected_count']==3 and o['fingerprint']==['ordered-codes|list','total-items|list'],'historical defect matrix mismatch')
            status_counts[version]['violations']+=1
        else:
            require(o['status']=='PASSED' and o['codes']==list(CASES[case][1]) and o['count']==len(CASES[case][1]) and not o['fingerprint'],'fixed or control matrix mismatch')
            status_counts[version]['passed']+=1
        if case!='escaped-literal-percent':controls+=1
    require(len(ids)==len(set(ids))==60 and all(uuid4(x) for x in ids),'cross-package record/run/event identities reused')
    require(controls==8 and status_counts=={'0.22.7':{'passed':4,'violations':1},'0.22.8':{'passed':5,'violations':0}},'preregistered matrix mismatch')
    def focus(v):
        p=packages[(v,'escaped-literal-percent')];o=p['observed']
        return {'version':v,'expected':p['expected_count'],'actual':o['count'],'codes':o['codes'],'status':o['status'],'fingerprint':o['fingerprint']}
    return {'known_issue':'PocketBase #4704','historical_observation':'known_regression_reproduced_and_fixed_in_pinned_release','older':focus('0.22.7'),'newer':focus('0.22.8'),'controls':{'passed':controls,'total':8},'versions':status_counts,'budget':{'primary_cases_each_release':5,'requests_per_package':1,'http_200_packages':10,'recorded_repeat_matched_packages':10},'scope':'fixed historical evidence projections; offline verification does not reconstruct the original database or repeat values, and is not a signature or arbitrary release gate'}


def verify_bundle(raw,receipt_raw):
    require(type(raw) is bytes and 1<=len(raw)<=BUNDLE_LIMIT,'invalid bounded bundle size')
    receipt=decode(receipt_raw,RECEIPT_LIMIT);exact(receipt,('schema','bundle_sha256','anchors'))
    require(receipt['schema']==RECEIPT_SCHEMA and ishex(receipt['bundle_sha256']) and sha(raw)==receipt['bundle_sha256'],'independent bundle SHA mismatch')
    body=decode(raw,BUNDLE_LIMIT);exact(body,('schema','packages'))
    require(body['schema']==SCHEMA and type(body['packages']) is list and len(body['packages'])==len(ORDER),'incomplete fixed decision packages')
    anchors=receipt['anchors'];require(type(anchors) is list and len(anchors)==len(ORDER),'incomplete independent anchors')
    packages={}
    for key,p,a in zip(ORDER,body['packages'],anchors):
        version,case=key;exact(a,('version','case','record_id','sha256'))
        require((a['version'],a['case'])==key and uuid4(a['record_id']) and ishex(a['sha256']),'wrong ordered independent anchor')
        require(type(p) is dict,'invalid package object')
        verified=verify_bytes(canonical(p),version,case,a['record_id'],a['sha256']);packages[key]=verified
    return {'verified':True,'bundle_sha256':receipt['bundle_sha256'],'package_count':len(packages),'decision':derive_decision(packages)}


def build(rows,payloads,bound):
    """Only a caller with existing local study loader's bound rows/payloads may export."""
    require(set(rows)==set(payloads)==set(bound)==set(ORDER),'incomplete bound study')
    packages=[];anchors=[]
    for key in ORDER:
        version,case=key;a=bound[key];exact(a,('version','case','record_id','sha256','file'))
        require((a['version'],a['case'])==key and a['file']==f'{version}-{case}.json','wrong original anchor')
        p=verify_bytes(payloads[key],version,case,a['record_id'],a['sha256'])
        require(canonical(p)==canonical(rows[key]),'bound package observation mismatch')
        packages.append(p);anchors.append({k:a[k] for k in ('version','case','record_id','sha256')})
    raw=canonical({'schema':SCHEMA,'packages':packages});receipt=canonical({'schema':RECEIPT_SCHEMA,'bundle_sha256':sha(raw),'anchors':anchors})
    result=verify_bundle(raw,receipt);return raw,receipt,result['decision']


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='mode',required=True)
    export=sub.add_parser('export');export.add_argument('--study',type=Path,required=True);export.add_argument('--out',type=Path,required=True)
    verify=sub.add_parser('verify');verify.add_argument('--bundle',type=Path,required=True);verify.add_argument('--receipt',type=Path,required=True);a=p.parse_args(argv)
    try:
        if a.mode=='export':
            from pocketbase_report import load
            raw,receipt,decision=build(*load(a.study));a.out.mkdir(parents=True,exist_ok=False);(a.out/BUNDLE_FILE).write_bytes(raw);(a.out/RECEIPT_FILE).write_bytes(receipt);print(json.dumps({'exported':True,'bundle_sha256':sha(raw),'decision':decision},ensure_ascii=True))
        else:
            result=verify_bundle(read_bounded(a.bundle,BUNDLE_LIMIT),read_bounded(a.receipt,RECEIPT_LIMIT));print(json.dumps(result,ensure_ascii=True))
        return 0
    except (ValueError,OSError,TypeError,KeyError,AttributeError,RecursionError,OverflowError) as e:
        print('REFUSED: invalid or unbound fixed historical evidence',file=sys.stderr);return 1

if __name__=='__main__':raise SystemExit(main())
