"""Unit-level safety/contract tests; synthetic fixtures here are not study evidence."""
import copy, json, uuid
from pathlib import Path
import pytest
from pocketbase_regression import PINS,CASES,CODES,config,canonical,sha,write,Target,request
from pocketbase_evidence import SCHEMA,derive,verify
from fetch_pocketbase_assets import unpack


def package(version='0.22.7',case='escaped-literal-percent'):
    expected=list(CASES[case][1]);observed=['code%'] if (version,case)==('0.22.7','escaped-literal-percent') else expected[:]
    status,fp,oracle=derive(observed,len(observed),case);ids={k:str(uuid.uuid4()) for k in ('record_id','run_id','event_id','repeat_record_id','repeat_run_id','repeat_event_id')}
    return {'schema':SCHEMA,'version':version,'upstream_commit':PINS[version]['commit'],'archive_sha256':PINS[version]['archive_sha256'],'case':case,'query':CASES[case][0],'expected_codes':expected,'expected_count':len(expected),'observed':{'http':'200','status':status,'codes':observed,'count':len(observed),'fingerprint':fp,'request_attempts':1,'semantic_oracle_pass':oracle},**ids,'repeat_matched':True}


def check(tmp_path,p,anchor=None):
    f=tmp_path/'unit-package.json';write(f,p);a=anchor or (p['version'],p['case'],p['record_id'],sha(f.read_bytes()));return verify(f,*a)

@pytest.mark.parametrize('version',PINS)
def test_known_case_unit_contract(tmp_path,version):
    p=package(version);assert check(tmp_path,p)==p

@pytest.mark.parametrize('field',['version','commit','archive','query','expected','count-bool','attempt-bool','codes-unknown','codes-order','count-wrong','fingerprint','status','oracle-bool','replay-false','same-run','extra'])
def test_even_rehashed_invalid_package_rejects(tmp_path,field):
    p=package('0.22.8');anchor=(p['version'],p['case'],p['record_id'])
    if field=='version':p['version']='unknown'
    if field=='commit':p['upstream_commit']='0'*40
    if field=='archive':p['archive_sha256']='a'*64
    if field=='query':p['query']='different'
    if field=='expected':p['expected_codes']=[]
    if field=='count-bool':p['observed']['count']=True
    if field=='attempt-bool':p['observed']['request_attempts']=True
    if field=='codes-unknown':p['observed']['codes'][0]='outside-fixture'
    if field=='codes-order':p['observed']['codes'].reverse()
    if field=='count-wrong':p['observed']['count']=1
    if field=='fingerprint':p['observed']['fingerprint']=['invented']
    if field=='status':p['observed']['status']='VIOLATION'
    if field=='oracle-bool':p['observed']['semantic_oracle_pass']=1
    if field=='replay-false':p['repeat_matched']=False
    if field=='same-run':p['repeat_run_id']=p['run_id']
    if field=='extra':p['private_extra']='noncontract'
    with pytest.raises(ValueError):check(tmp_path,p,(*anchor,sha(canonical(p))))


def test_whole_old_substitution_and_tampered_bytes(tmp_path):
    old,new=package('0.22.7'),package('0.22.8');a=(new['version'],new['case'],new['record_id'],sha(canonical(new)))
    with pytest.raises(ValueError):check(tmp_path,old,a)
    f=tmp_path/'invalid.json';f.write_bytes(canonical(old)+b' ')
    with pytest.raises(ValueError):verify(f,old['version'],old['case'],old['record_id'],sha(f.read_bytes()))
    f.write_bytes(b'{"schema":"a","schema":"b"}')
    with pytest.raises(ValueError):verify(f,old['version'],old['case'],old['record_id'],sha(f.read_bytes()))


def test_finite_exact_configuration_and_no_external_setup():
    for v in PINS:
        for c in CASES:
            t,s=config(v,c,12345);assert t['base_url']=='http://127.0.0.1:12345';assert t['endpoints'][0]['method']=='GET';assert s['operations'][0]['query']['filter']==CASES[c][0];assert len(s['operations'])==1;assert t['tool_call_id_header'] is None
    for args in [('unknown','escaped-literal-percent',12345),('0.22.7','other',12345),('0.22.7','no-match',True)]:
        with pytest.raises(ValueError):config(*args)
    with pytest.raises(ValueError):request('https://example.invalid','/api/health')
    with pytest.raises(ValueError):request('http://127.0.0.1:12345','/api/unknown')


def test_unverified_asset_refused_before_any_executable_or_extract(tmp_path):
    asset=tmp_path/'assets'/'0.22.7';asset.mkdir(parents=True);(asset/'pocketbase_0.22.7_windows_amd64.zip').write_bytes(b'not official');(asset/'pocketbase.exe').write_bytes(b'not executable')
    t=Target('0.22.7',tmp_path/'assets',tmp_path/'runtime')
    with pytest.raises(ValueError):t.start()
    assert t.child is None and not t.out.exists()
    with pytest.raises(ValueError):unpack('0.22.7',b'not official',tmp_path/'unpack')
    assert not (tmp_path/'unpack').exists()


def test_fixture_gate_cannot_be_disabled_with_python_optimize(tmp_path):
    import subprocess,sys
    code='''import sys
sys.path.insert(0,'scripts')
import pocketbase_regression as m
x=m.Target('0.22.7','.', '.')
x.assert_owned_local=lambda:None
m.request=lambda *a,**k:(200,{'totalItems':1,'items':[{'code':'code%'}]})
try:x.assert_fixture()
except ValueError:print('explicit fixture refusal')
else:raise SystemExit(9)
'''
    p=subprocess.run([sys.executable,'-O','-B','-c',code],capture_output=True,text=True,timeout=10)
    assert p.returncode==0 and 'explicit fixture refusal' in p.stdout
