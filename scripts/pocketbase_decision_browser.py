"""Actual read-only report/CLI handoff and adversarial offline checks against a copied finalized study."""
from __future__ import annotations
import argparse,copy,http.client,json,shutil,subprocess,sys
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright,expect
from pocketbase_report import load,serve as serve_report
from pocketbase_decision import build,verify_bundle,BUNDLE_FILE,RECEIPT_FILE,ORDER,BUNDLE_LIMIT,RECEIPT_LIMIT
from pocketbase_evidence import verify_bytes
from pocketbase_regression import canonical,sha
from qa_console import serve as serve_console


def require(ok,reason):
    if not ok:raise ValueError(reason)


def check(study,out,edge,port=8918):
    study=Path(study).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);actions=[];errors=[];external=[];downloads=[];negative=[]
    raw,receipt,decision=build(*load(study));require(verify_bundle(raw,receipt)['verified'],'valid bundle refused')
    require(decision['older']['actual']==1 and decision['newer']['actual']==3 and decision['controls']=={'passed':8,'total':8},'actual matrix mismatch')
    cli_dir=out/'cli-export';cli=subprocess.run([sys.executable,'-B','scripts/pocketbase_decision.py','export','--study',str(study),'--out',str(cli_dir)],check=True,capture_output=True,text=True,encoding='utf8');require(json.loads(cli.stdout)['exported'],'actual CLI export failed');require((cli_dir/BUNDLE_FILE).read_bytes()==raw and (cli_dir/RECEIPT_FILE).read_bytes()==receipt,'CLI bytes differ');actions.append('actual copied study CLI export exact matrix bytes')
    def cli_verify(b,r):
        p=subprocess.run([sys.executable,'-O','-B','scripts/pocketbase_decision.py','verify','--bundle',str(b),'--receipt',str(r)],capture_output=True,text=True,encoding='utf8',timeout=20)
        return p
    p=cli_verify(cli_dir/BUNDLE_FILE,cli_dir/RECEIPT_FILE);require(p.returncode==0 and json.loads(p.stdout)['decision']==decision,'actual offline CLI mismatch');actions.append('offline -O CLI independently recomputed fixed matrix')
    def req(base,method,path,host=None):
        u=urlsplit(base);c=http.client.HTTPConnection(u.hostname,u.port,timeout=4)
        try:
            headers={'Host':host} if host else {}
            if method=='POST':headers['Content-Type']='application/json'
            c.request(method,path,headers=headers);r=c.getresponse();return r.status,r.read()
        finally:c.close()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True);allowed=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        def gate(route):
            if any(route.request.url.startswith(x+'/') for x in allowed):route.continue_()
            else:external.append(route.request.url);route.abort()
        page.route('**/*',gate)
        def browser_pair(base,path,name):
            allowed.append(base);page.goto(base+path,wait_until='networkidle');expect(page.locator('#decision-title')).to_contain_text('#4704');expect(page.locator('.decision-metric strong')).to_have_text(['1 / 3','3 / 3','8 / 8']);expect(page.locator('.decision')).to_contain_text('not a signature');expect(page.locator('.decision')).to_contain_text('10 actual HTTP 200 packages')
            page.locator('.decision').screenshot(path=str(out/(name+'-desktop.png')))
            with page.expect_download() as d:page.locator('#decision-bundle').click()
            b=out/(name+'-bundle.json');d.value.save_as(b)
            page.set_viewport_size({'width':390,'height':844});require(page.evaluate('document.documentElement.scrollWidth<=innerWidth'),'mobile horizontal overflow');page.locator('#decision-receipt').focus()
            with page.expect_download() as d:page.keyboard.press('Enter')
            r=out/(name+'-receipt.json');d.value.save_as(r);page.locator('.decision').screenshot(path=str(out/(name+'-mobile.png')))
            require(b.read_bytes()==raw and r.read_bytes()==receipt,'actual downloaded evidence mismatch');p=cli_verify(b,r);require(p.returncode==0 and json.loads(p.stdout)['decision']==decision,'download offline CLI refused');downloads.append({'entry':name,'bundle_sha256':sha(b.read_bytes()),'receipt_sha256':sha(r.read_bytes()),'verified':True});page.set_viewport_size({'width':1440,'height':900});actions.append(name+' real desktop/mobile, two separate downloads, offline verifier')
        try:
            with serve_report(study) as (base,_):
                browser_pair(base,'/','standalone');require(req(base,'GET','/package/0.22.7/escaped-literal-percent')[0]==200,'old singleton download broken');require(req(base,'POST','/decision/bundle')[0]==405 and req(base,'GET','/decision/bundle','invalid.local')[0]==403 and req(base,'GET','/decision/bundle?x=1')[0]==404 and req(base,'GET','/decision/unknown')[0]==404,'standalone read boundary broken');actions.append('standalone original singleton and GET-only fixed path/Host controls')
            with serve_console(out/'console-data',port=port,study=study) as (base,c):
                browser_pair(base,'/study','console');require(not c.history() and not c.reproduction.history(),'read-only study unexpectedly made jobs');require(req(base,'GET','/study/package/0.22.7/escaped-literal-percent')[0]==200,'console singleton broken');require(req(base,'POST','/study/decision/bundle')[0]==404 and req(base,'GET','/study/decision/receipt','invalid.local')[0]==403 and req(base,'GET','/study/decision/bundle?x=1')[0]==404,'console read boundary broken');require(not c.history() and not c.reproduction.history(),'read boundary made jobs');actions.append('QA Studio read-only study exact downloads and zero jobs')
        finally:browser.close()
    require(not errors and not external,'browser error or external request')
    # Independent receipt must not be inferred from altered bundle; also test internally rehashed wrong matrix.
    obj=json.loads(raw);ar=json.loads(receipt);bad_dir=out/'offline-negative';bad_dir.mkdir()
    def refuse(name,b,r,reason=None):
        bp=bad_dir/(name+'-bundle.json');rp=bad_dir/(name+'-receipt.json');bp.write_bytes(b);rp.write_bytes(r)
        try:verify_bundle(b,r)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError) as e:
            if reason:require(reason in str(e),'unexpected negative rejection '+name)
            why=str(e)
        else:raise ValueError('negative accepted '+name)
        p=cli_verify(bp,rp);require(p.returncode!=0,'offline -O CLI accepted '+name);negative.append({'name':name,'refused':True,'reason':why,'cli_exit':p.returncode})
    def rehash(body,anchors=None):
        b=canonical(body);a=copy.deepcopy(ar if anchors is None else anchors);a['bundle_sha256']=sha(b);return b,canonical(a)
    changed=copy.deepcopy(obj);changed['packages'].pop();b,r=rehash(changed);refuse('missing-case',b,r,'incomplete fixed')
    changed=copy.deepcopy(obj);changed['packages'][1]=copy.deepcopy(changed['packages'][0]);a=copy.deepcopy(ar);a['anchors'][1]['sha256']=sha(canonical(changed['packages'][1]));b,r=rehash(changed,a);refuse('duplicate-case',b,r,'external version/case/record mismatch')
    changed=copy.deepcopy(obj);changed['packages'][0],changed['packages'][-1]=changed['packages'][-1],changed['packages'][0];b,r=rehash(changed);refuse('swapped-packages',b,r)
    swapped=copy.deepcopy(ar);swapped['anchors'][0],swapped['anchors'][1]=swapped['anchors'][1],swapped['anchors'][0];refuse('swapped-anchors',raw,canonical(swapped),'wrong ordered')
    changed=copy.deepcopy(obj);changed['packages'][0]['version']='0.22.8';a=copy.deepcopy(ar);a['anchors'][0]['sha256']=sha(canonical(changed['packages'][0]));b,r=rehash(changed,a);refuse('wrong-version',b,r,'external version/case/record mismatch')
    changed=copy.deepcopy(obj);i=ORDER.index(('0.22.7','escaped-literal-percent'));p=changed['packages'][i];p['observed'].update(codes=p['expected_codes'],count=p['expected_count'],status='PASSED',fingerprint=[],semantic_oracle_pass=True);b=canonical(changed);refuse('tampered-with-original-receipt',b,receipt,'independent bundle SHA')
    a=copy.deepcopy(ar);a['anchors'][i]['sha256']=sha(canonical(p));require(verify_bytes(canonical(p),p['version'],p['case'],p['record_id'],a['anchors'][i]['sha256'])['observed']['status']=='PASSED','single projection negative setup failed');b,r=rehash(changed,a);refuse('coherent-rehashed-fake-all-pass',b,r,'historical defect matrix mismatch')
    changed=copy.deepcopy(obj);p=changed['packages'][1];p['repeat_event_id']=changed['packages'][0]['repeat_event_id'];a=copy.deepcopy(ar);a['anchors'][1]['sha256']=sha(canonical(p));b,r=rehash(changed,a);refuse('global-identity-reuse',b,r,'cross-package')
    a=copy.deepcopy(ar);a['bundle_sha256']=sha(raw+b' ');refuse('noncanonical',raw+b' ',canonical(a),'noncanonical JSON bytes');refuse('oversize',b'x'*(BUNDLE_LIMIT+1),receipt,'bounded bundle');refuse('oversize-receipt',raw,b'x'*(RECEIPT_LIMIT+1),'bounded canonical');refuse('duplicate-fields',raw,b'{"schema":"a","schema":"b"}','duplicate JSON')
    actions.append('12 genuine offline altered-file negatives rejected by normal and -O verifier')
    # A different local copied package+anchor cannot become trusted by the report while actual DB is unchanged.
    tamper=out/'tampered-study-copy';tamper.mkdir();(tamper/'packages').mkdir()
    for name in ('replay.db','summary.json','external-anchors.json'):shutil.copyfile(study/name,tamper/name)
    for p in (study/'packages').glob('*.json'):shutil.copyfile(p,tamper/'packages'/p.name)
    f=tamper/'packages/0.22.7-escaped-literal-percent.json';p=json.loads(f.read_bytes());p['observed'].update(codes=p['expected_codes'],count=p['expected_count'],status='PASSED',fingerprint=[],semantic_oracle_pass=True);f.write_bytes(canonical(p));index=json.loads((tamper/'external-anchors.json').read_bytes());a=next(a for a in index['anchors'] if (a['version'],a['case'])==('0.22.7','escaped-literal-percent'));a['sha256']=sha(f.read_bytes());(tamper/'external-anchors.json').write_bytes(canonical(index))
    try:
        with serve_report(tamper):raise AssertionError('tampered report opened')
    except ValueError:actions.append('rehashed separate copied package+index refused against actual DB before report startup')
    report={'actions':actions,'errors':errors,'external':external,'downloads':downloads,'negative':negative,'decision':decision,'bundle_sha256':sha(raw),'receipt_sha256':sha(receipt),'scope':'fixed actual recorded history; no upstream target execution'};(out/'browser-report.json').write_text(json.dumps(report,indent=2),encoding='utf8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--study',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);p.add_argument('--port',type=int,default=8918);a=p.parse_args();print(json.dumps(check(a.study,a.out,a.edge,a.port),ensure_ascii=True))
