"""Replay a verified fixed policy package using a new exact owned local Policy process."""
import argparse
import json
from pathlib import Path
from policy_real_acceptance import CASES, Policy, canonical, replay_policy_package, verify_export

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('package',type=Path);p.add_argument('--policy',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--case',choices=CASES,required=True);p.add_argument('--wrong-checker-control',action='store_true');p.add_argument('--state',choices=['healthy','outage'],required=True)
    p.add_argument('--expected-record-id',required=True);p.add_argument('--expected-sha256',required=True);p.add_argument('--expected-status',choices=['PASSED','VIOLATION','INDETERMINATE'],required=True);p.add_argument('--expected-fingerprint-json',required=True)
    args=p.parse_args();anchor={'source_run_id':args.expected_record_id,'sha256':args.expected_sha256,'expected_status':args.expected_status,'fingerprint':json.loads(args.expected_fingerprint_json)}
    def no_duplicates(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise ValueError('duplicate JSON field')
            d[k]=v
        return d
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    raw=args.package.read_bytes()
    if len(raw)>65536:raise ValueError('package exceeds size limit')
    file=out/'normalized.json';file.write_bytes(canonical(json.loads(raw,object_pairs_hook=no_duplicates)))
    verify_export(file,anchor,args.case,args.wrong_checker_control)
    policy=Policy(args.policy,out)
    try:
        policy.start()
        if args.state=='outage':
            policy.stop()
            with policy.outage_guard():result=replay_policy_package(file,anchor,args.case,policy.port,args.wrong_checker_control)
        else:result=replay_policy_package(file,anchor,args.case,policy.port,args.wrong_checker_control)
        policy.stop();result['target_starts']=policy.starts
        (out/'replay.json').write_bytes(canonical(result));print(json.dumps(result));raise SystemExit(0 if result['replay_matches'] else 1)
    finally:policy.stop()
