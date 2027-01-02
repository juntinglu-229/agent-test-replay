"""Real local Edge guided fault triage, using only existing owned synthetic engine."""
from __future__ import annotations
import argparse,json,subprocess,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from qa_console import serve,sha
from qa_compare import verify_pair

def check(out,edge,port=8918,policy=None):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);actions=[];errors=[];external=[];posts=[]
    with serve(out/'data',policy,port=port) as (base,c),sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)))
        def gate(route):
            r=route.request
            if not r.url.startswith(base+'/'):external.append(r.url);route.abort();return
            if r.method=='POST':posts.append(r.url[len(base):])
            route.continue_()
        page.route('**/*',gate)
        def mark(s):actions.append(s)
        def run(t,preset,expected,qty=3):
            page.locator('.target').nth(t).click();page.locator('.preset').nth(preset).click()
            page.locator('#advanced').evaluate('(e)=>{e.open=true}');page.locator('#limit').fill('8');page.locator('#quantity').fill(str(qty));page.locator('#run').click();expect(page.locator('#status')).to_have_text(expected,timeout=90000)
            v=json.loads(page.locator('#technical-json').text_content());page.locator('#refresh-history').click();key='registered:'+v['id'];expect(page.locator('#pair-left option[value="'+key+'"]')).to_have_count(1,timeout=10000);return v['id']
        def pick(id,expected):
            page.locator('.historyrow').filter(has_text=id[:10]).click();expect(page.locator('#status')).to_have_text(expected);expect(page.locator('#technical-json')).to_contain_text(id)
        def same_counts(n):assert len(c.history())==n and len(posts)==n and set(posts)=={'/api/run'}
        def choose(a,b):page.locator('#pair-left').select_option('registered:'+a);page.locator('#pair-right').select_option('registered:'+b)
        def delay():
            page.evaluate("""() => {if(!window.realGuideFetch){window.realGuideFetch=window.fetch;window.fetch=async (...args)=>{const r=await window.realGuideFetch(...args);if(window.guideDelay&&String(args[0])==='/api/history'){window.guideDelay=false;await new Promise(x=>setTimeout(x,700));}return r;};}window.guideDelay=true;}""")
            page.locator('#triage-find').click()
            for _ in range(100):
                if page.evaluate('window.guideDelay===false'):break
                page.wait_for_timeout(10)
            assert page.evaluate('window.guideDelay===false')
        try:
            page.goto(base,wait_until='networkidle');expect(page.locator('#triage-find')).not_to_be_visible()
            fault=run(1,1,'已阻断');expect(page.locator('#triage-find')).to_be_visible();page.locator('#triage-find').click();expect(page.locator('#triage-message')).to_contain_text('没有同条件');expect(page.locator('#triage-message')).to_contain_text('容量 8 / 数量 3');expect(page.locator('#pair-left')).to_have_value('');same_counts(1);page.locator('#result').screenshot(path=str(out/'desktop-no-baseline.png'));mark('actual fault first and no compatible normal; clear conditions and zero implicit jobs')
            wrong=run(1,0,'执行完成',2);expect(page.locator('#triage-find')).not_to_be_visible();other=run(0,0,'执行完成');expect(page.locator('#triage-find')).not_to_be_visible();choose(wrong,fault);pick(fault,'已阻断');page.locator('#triage-find').click();expect(page.locator('#triage-message')).to_contain_text('没有同条件');expect(page.locator('#pair-left')).to_have_value('registered:'+wrong);expect(page.locator('#pair-right')).to_have_value('registered:'+fault);same_counts(3);mark('real wrong quantity and wrong target excluded; prior manual selection not overwritten')
            a1=run(1,0,'执行完成');a2=run(1,0,'执行完成');assert c.get('registered',a2)['created']>c.get('registered',a1)['created'];pick(fault,'已阻断');expect(page.locator('#triage-find')).to_be_visible();page.locator('#result').screenshot(path=str(out/'desktop-fault-action.png'))
            page.locator('#triage-find').click();expect(page.locator('#pair-guide-status')).to_contain_text('找到 2 条');expect(page.locator('#pair-left')).to_have_value('registered:'+a2);expect(page.locator('#pair-right')).to_have_value('registered:'+fault);expect(page.locator('#pair-run')).to_be_focused();expect(page.locator('#pair-result')).not_to_be_visible();expect(page.locator('#pair-empty')).to_contain_text('已预选两次');same_counts(5);mark('two independent exact normals; newest selected as A, selected fault stays B, explicit compare required')
            page.locator('#pair-compare').screenshot(path=str(out/'desktop-guide.png'));page.keyboard.press('Enter');expect(page.locator('#pair-result')).to_be_visible();expect(page.locator('#pair-fields tr').first).to_contain_text('! 6');expect(page.locator('#pair-fingerprints')).to_contain_text('order:retry-idempotency-violation|checkout');expect(page.locator('#status')).to_have_text('已阻断');expect(page.locator('#technical-json')).to_contain_text(fault);same_counts(5);mark('real verified comparison generated only on explicit action, current run untouched')
            q=json.loads(page.locator('#pair-receipt').text_content())['receipt'];assert (q['left_record_id'],q['right_record_id'])==(a2,fault)
            with page.expect_download() as dl:page.locator('#pair-export').click()
            dl.value.save_as(out/'pair.json')
            with page.expect_download() as dl:page.locator('#pair-anchor-export').click()
            dl.value.save_as(out/'independent-anchor.json');r=json.loads((out/'independent-anchor.json').read_bytes());assert r=={'schema':'qa-independent-anchor-receipt-v1','pair_sha256':q['sha256'],'left_anchor_sha256':q['left_anchor_sha256'],'right_anchor_sha256':q['right_anchor_sha256']};assert verify_pair((out/'pair.json').read_bytes(),r['pair_sha256'],r['left_anchor_sha256'],r['right_anchor_sha256'])['verified'];cmd=[sys.executable,'-B','scripts/qa_compare.py',str(out/'pair.json'),'--expected-pair-sha256',r['pair_sha256'],'--expected-left-anchor-sha256',r['left_anchor_sha256'],'--expected-right-anchor-sha256',r['right_anchor_sha256']];proof=json.loads(subprocess.run(cmd,check=True,capture_output=True,text=True,encoding='utf8').stdout);assert proof['verified'];same_counts(5);mark('actual paired and independent receipt downloads verified offline')
            choose(a1,fault);expect(page.locator('#pair-guide-status')).not_to_be_visible();page.locator('#pair-run').click();expect(page.locator('#pair-result')).to_be_visible();assert json.loads(page.locator('#pair-receipt').text_content())['receipt']['left_record_id']==a1;same_counts(5);mark('manual alternate normal remains effective and verified')
            pick(fault,'已阻断');delay();pick(a1,'执行完成');page.wait_for_timeout(850);expect(page.locator('#triage-find')).not_to_be_visible();expect(page.locator('#pair-left')).to_have_value('registered:'+a1);expect(page.locator('#technical-json')).to_contain_text(a1);same_counts(5);mark('delayed actual guide history cannot overwrite newer selected run')
            pick(fault,'已阻断');choose(a2,fault);delay();page.locator('#pair-left').select_option('registered:'+a1);expect(page.locator('#triage-message')).to_contain_text('未覆盖');expect(page.locator('#pair-left')).to_have_value('registered:'+a1);same_counts(5);mark('delayed actual guide history cannot overwrite newer manual pair')
            page.set_viewport_size({'width':390,'height':844});pick(fault,'已阻断');page.locator('#triage-find').focus();page.keyboard.press('Enter');expect(page.locator('#pair-guide-status')).to_contain_text('找到 2 条');expect(page.locator('#pair-run')).to_be_focused();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#pair-compare').screenshot(path=str(out/'mobile-guide.png'));page.keyboard.press('Enter');expect(page.locator('#pair-result')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#pair-compare').screenshot(path=str(out/'mobile-compare.png'));same_counts(5);mark('390px historical keyboard guide and compare, no horizontal overflow')
            assert len(c.history())==5 and len(posts)==5 and not c.reproduction.history();mark('all guided actions read-only, only five explicitly authorized initial test runs')
            if policy:
                page.locator('.target').nth(2).click();page.locator('.preset').nth(2).click();page.locator('#run').click();expect(page.locator('#status')).to_have_text('校验通过',timeout=90000);expect(page.locator('#triage-find')).not_to_be_visible();same_counts(6);mark('actual offline policy safe refusal is not a registered fault contrast')
        finally:
            (out/'partial-browser-report.json').write_text(json.dumps({'actions':actions,'errors':errors,'external':external,'explicit_run_posts':posts},indent=2),encoding='utf8');browser.close()
    assert not errors and not external
    report={'actions':actions,'errors':errors,'external':external,'explicit_run_posts':posts,'fault':fault,'wrong_quantity':wrong,'wrong_target':other,'older_normal':a1,'newest_normal':a2,'pair_sha256':q['sha256'],'verified':proof,'scope':'fixed local synthetic failure contrast, not causal diagnosis'};(out/'browser-report.json').write_text(json.dumps(report,indent=2),encoding='utf8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);p.add_argument('--port',type=int,default=8918);p.add_argument('--policy',type=Path);a=p.parse_args();print(json.dumps(check(a.out,a.edge,a.port,a.policy),ensure_ascii=False))
