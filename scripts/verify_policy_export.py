"""Offline validator for the fixed synthetic policy replay package and external anchors."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from policy_real_acceptance import CASES, canonical, verify_export

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('package',type=Path);p.add_argument('--case',choices=CASES,required=True);p.add_argument('--wrong-checker-control',action='store_true')
    p.add_argument('--expected-record-id',required=True);p.add_argument('--expected-sha256',required=True,help='SHA256 of canonical JSON from independently preserved selected record')
    p.add_argument('--expected-status',choices=['PASSED','VIOLATION','INDETERMINATE'],required=True);p.add_argument('--expected-fingerprint-json',required=True)
    args=p.parse_args(); anchor={'source_run_id':args.expected_record_id,'sha256':args.expected_sha256,'expected_status':args.expected_status,'fingerprint':json.loads(args.expected_fingerprint_json)}
    try:
        # The V5 UI downloads pretty JSON; decode/re-encode once so formatting is
        # not the identity. The canonical content is compared to external SHA.
        def no_duplicates(pairs):
            data={}
            for k,v in pairs:
                if k in data:raise ValueError('duplicate JSON key')
                data[k]=v
            return data
        raw=args.package.read_bytes()
        if len(raw)>65536:raise ValueError('package too large')
        item=json.loads(raw,object_pairs_hook=no_duplicates)
        with TemporaryDirectory() as directory:
            file=Path(directory)/'normalized.json';file.write_bytes(canonical(item));verify_export(file,anchor,args.case,args.wrong_checker_control)
    except (OSError,ValueError,TypeError,KeyError,AssertionError,RecursionError) as exc:
        print('REJECTED: invalid content or external anchors');raise SystemExit(1)
    print('VERIFIED: fixed synthetic package canonical content and external selected-record anchors (not a signature or live policy attestation)')
