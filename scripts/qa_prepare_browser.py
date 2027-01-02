"""Actual local browser acceptance for explicit no-execution matching baseline preparation."""
from __future__ import annotations
import argparse,json,subprocess,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from qa_console import serve
from qa_compare import verify_pair

def check(out,edge,port=8918):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);actions=[];errors=[];external=[];posts=[]
    with serve(out/'data',port=port) as (base,c),sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)))
        def gate(route):
            r=route.request
            if not r.url.startswith(base+'/'):external.append(r.url);route.abort();return
            if r.method=='POST':posts.append(r.url[len(base):])
            route.continue_()
        page.route('**/*',gate)
        def mark(t):actions.append(t)
        def counts(n):assert len(c.history())==n and len(posts)==n and set(posts)=={'/api/run'} and not c.reproduction.history()
        def pick_fault():
            page.locator('.historyrow').filter(has_text=fault[:10]).click();expect(page.locator('#status')).to_have_text('已阻断');expect(page.locator('#technical-json')).to_contain_text(fault)
        def guide():
            page.locator('#triage-find').click();expect(page.locator('#triage-prepare')).to_be_visible();expect(page.locator('#triage-message')).to_contain_text('容量 6 / 数量 2');counts(1)
        def prepared():
            expect(page.locator('#prepare-note')).to_contain_text('尚未执行');expect(page.locator('#prepare-note')).to_contain_text(fault[:10]);expect(page.locator('#prepare-return')).to_be_visible();expect(page.locator('#limit')).to_have_value('6');expect(page.locator('#quantity')).to_have_value('2');expect(page.locator('.target').nth(1)).to_have_attribute('aria-pressed','true');expect(page.locator('.preset').nth(0)).to_have_attribute('aria-pressed','true');expect(page.locator('#run')).to_be_focused();expect(page.locator('#status')).to_have_text('尚未开始');counts(1)
        def prepare(keyboard=False):
            guide()
            if keyboard:page.locator('#triage-prepare').focus();page.keyboard.press('Enter')
            else:page.locator('#triage-prepare').click()
            prepared()
        def invalidated():expect(page.locator('#prepare-note')).not_to_be_visible();expect(page.locator('#prepare-return')).not_to_be_visible();expect(page.locator('#triage-prepare')).not_to_be_visible();counts(1)
        try:
            page.goto(base,wait_until='networkidle');expect(page.locator('#triage-prepare')).not_to_be_visible();expect(page.locator('#prepare-note')).not_to_be_visible()
            page.locator('.target').nth(1).click();page.locator('.preset').nth(1).click();page.locator('#advanced').evaluate('(e)=>{e.open=true}');page.locator('#limit').fill('6');page.locator('#quantity').fill('2');page.locator('#run').click();expect(page.locator('#status')).to_have_text('已阻断',timeout=90000);v=json.loads(page.locator('#technical-json').text_content());fault=v['id'];assert v['config']['limit']==6 and v['config']['quantity']==2;page.locator('#refresh-history').click();expect(page.locator('#pair-right option[value="registered:'+fault+'"]')).to_have_count(1);counts(1);mark('actual nondefault 6/2 fault only')
            prepare();page.locator('#prepare-note').locator('xpath=ancestor::section[1]').screenshot(path=str(out/'desktop-prepared.png'));mark('explicit prepare pre-fills normal 6/2, original short reference, no execution/POST')
            page.locator('#quantity').fill('3');invalidated();mark('manual parameter change immediately invalidates preparation')
            pick_fault();prepare();page.locator('.preset').nth(1).click();invalidated();mark('manual preset change invalidates')
            pick_fault();prepare();page.locator('.target').nth(0).click();invalidated();mark('manual target change invalidates')
            pick_fault();prepare();pick_fault();invalidated();mark('manual history selection invalidates')
            prepare();page.locator('#pair-right').select_option('registered:'+fault);invalidated();mark('manual pair change invalidates prepared state')
            pick_fault();guide();page.locator('#advanced').evaluate('(e)=>{e.open=true}');page.locator('#limit').fill('7');expect(page.locator('#triage-prepare')).not_to_be_visible();expect(page.locator('#triage-message')).to_contain_text('准备提示已失效');counts(1);mark('manual edit invalidates existing no-match offer before preparation')
            page.evaluate("""() => {const original=window.fetch;window.fetch=async (...args)=>{const r=await original(...args);if(window.prepareDelay&&String(args[0])==='/api/history'){window.prepareDelay=false;await new Promise(x=>setTimeout(x,700));}return r;};window.prepareDelay=true;}""");page.locator('#triage-find').click()
            for _ in range(100):
                if page.evaluate('window.prepareDelay===false'):break
                page.wait_for_timeout(10)
            assert page.evaluate('window.prepareDelay===false');page.locator('#quantity').fill('3');expect(page.locator('#triage-message')).to_contain_text('设置已更改');expect(page.locator('#triage-prepare')).not_to_be_visible();counts(1);mark('delayed actual no-match history cannot restore offer after manual setting change')
            prepare();page.locator('#prepare-return').click();expect(page.locator('#status')).to_have_text('已阻断');expect(page.locator('#technical-json')).to_contain_text(fault);invalidated();mark('read-only original fault return before explicit work, no new jobs')
            page.set_viewport_size({'width':390,'height':844});prepare(keyboard=True);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#prepare-note').locator('xpath=ancestor::section[1]').screenshot(path=str(out/'mobile-prepared.png'));page.keyboard.press('Enter');expect(page.locator('#status')).to_have_text('执行完成',timeout=90000);normal=json.loads(page.locator('#technical-json').text_content())['id'];assert normal!=fault;expect(page.locator('#prepare-note')).to_contain_text('已由你明确发起');expect(page.locator('#prepare-return')).to_be_enabled(timeout=15000);counts(2);v=c.get('registered',normal);assert v['config']['limit']==6 and v['config']['quantity']==2 and v['preset']=='normal' and v['qa']=='PASS';mark('mobile keyboard explicit existing Run alone creates one matching normal (6/2)')
            page.locator('#prepare-return').focus();page.keyboard.press('Enter');expect(page.locator('#status')).to_have_text('已阻断');expect(page.locator('#technical-json')).to_contain_text(fault);expect(page.locator('#prepare-note')).not_to_be_visible();counts(2);page.locator('#triage-find').click();expect(page.locator('#pair-guide-status')).to_contain_text('找到 1 条');expect(page.locator('#pair-left')).to_have_value('registered:'+normal);expect(page.locator('#pair-right')).to_have_value('registered:'+fault);expect(page.locator('#triage-prepare')).not_to_be_visible();page.locator('#pair-run').focus();page.keyboard.press('Enter');expect(page.locator('#pair-result')).to_be_visible();expect(page.locator('#pair-fields tr').first).to_contain_text('! 4');expect(page.locator('#pair-fingerprints')).to_contain_text('order:retry-idempotency-violation|checkout');counts(2);page.locator('#pair-compare').screenshot(path=str(out/'mobile-comparison.png'));mark('original failure read-only after normal; existing guide picks actual exact 6/2 normal, explicit contrast only')
            q=json.loads(page.locator('#pair-receipt').text_content())['receipt'];assert (q['left_record_id'],q['right_record_id'])==(normal,fault)
            with page.expect_download() as dl:page.locator('#pair-export').click()
            dl.value.save_as(out/'pair.json')
            with page.expect_download() as dl:page.locator('#pair-anchor-export').click()
            dl.value.save_as(out/'independent-anchor.json');a=json.loads((out/'independent-anchor.json').read_bytes());assert a=={'schema':'qa-independent-anchor-receipt-v1','pair_sha256':q['sha256'],'left_anchor_sha256':q['left_anchor_sha256'],'right_anchor_sha256':q['right_anchor_sha256']};assert verify_pair((out/'pair.json').read_bytes(),a['pair_sha256'],a['left_anchor_sha256'],a['right_anchor_sha256'])['verified'];cmd=[sys.executable,'-B','scripts/qa_compare.py',str(out/'pair.json'),'--expected-pair-sha256',a['pair_sha256'],'--expected-left-anchor-sha256',a['left_anchor_sha256'],'--expected-right-anchor-sha256',a['right_anchor_sha256']];proof=json.loads(subprocess.run(cmd,check=True,capture_output=True,text=True,encoding='utf8').stdout);assert proof['verified'];counts(2);mark('actual paired and independent receipt download / CLI verified, only 2 explicit run POSTs')
        finally:
            (out/'partial-browser-report.json').write_text(json.dumps({'actions':actions,'errors':errors,'external':external,'posts':posts},indent=2),encoding='utf8');browser.close()
    assert not errors and not external
    report={'actions':actions,'errors':errors,'external':external,'posts':posts,'fault':fault,'normal':normal,'pair_sha256':q['sha256'],'verified':proof,'scope':'fixed local synthetic workflow; prepare/return are read-only'};(out/'browser-report.json').write_text(json.dumps(report,indent=2),encoding='utf8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);p.add_argument('--port',type=int,default=8918);a=p.parse_args();print(json.dumps(check(a.out,a.edge,a.port),ensure_ascii=False))
