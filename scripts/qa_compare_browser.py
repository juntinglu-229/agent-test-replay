"""Real Edge paired workflow acceptance, using only the owned local console and fixed targets."""
import argparse,json,subprocess,sys,time
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from qa_console import serve,sha
from qa_compare import verify_pair

def check(policy,out,edge):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);actions=[];errors=[];external=[];exports=[]
    def mark(s):actions.append(s)
    with serve(out/'run-data',policy,0) as (base,engine),sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:external.append(r.url) if not r.url.startswith(base+'/') else None)
        def run(target,preset,expected,quantity=3):
            page.locator('.target').nth(target).click();page.locator('.preset').nth(preset).click()
            if target!=2 and quantity!=3:
                page.locator('#advanced summary').click();page.locator('#quantity').fill(str(quantity))
            elif target!=2:
                page.locator('#quantity').evaluate("(e)=>{e.value='3'}")
            page.locator('#run').click();expect(page.locator('#status')).to_have_text(expected,timeout=90000)
            v=json.loads(page.locator('#technical-json').text_content());page.locator('#refresh-history').click()
            kind='policy' if target==2 else 'registered';value=kind+':'+v['id']
            expect(page.locator('#pair-left option[value="'+value+'"]')).to_have_count(1,timeout=10000)
            return value,v
        def select(a,b):
            page.locator('#pair-left').select_option(a);page.locator('#pair-right').select_option(b)
        def compare(a,b,expected):
            select(a,b);expect(page.locator('#pair-run')).to_be_enabled();page.locator('#pair-run').click()
            expect(page.locator('#pair-result')).to_be_visible();expect(page.locator('#pair-summary')).to_contain_text(expected)
            return json.loads(page.locator('#pair-receipt').text_content())
        def download(name,receipt):
            selected=receipt['receipt']
            with page.expect_download(timeout=15000) as d:page.locator('#pair-export').click()
            path=out/(name+'.json');d.value.save_as(path);assert sha(path.read_bytes())==selected['sha256']
            checked=verify_pair(path.read_bytes(),selected['sha256'],selected['left_anchor_sha256'],selected['right_anchor_sha256'])
            cmd=[sys.executable,'-B','scripts/qa_compare.py',str(path),'--expected-pair-sha256',selected['sha256'],'--expected-left-anchor-sha256',selected['left_anchor_sha256'],'--expected-right-anchor-sha256',selected['right_anchor_sha256']]
            result=subprocess.run(cmd,check=True,capture_output=True,text=True,encoding='utf-8');assert json.loads(result.stdout)['verified']
            (out/(name+'-external-receipt.json')).write_text(json.dumps(selected,indent=2),encoding='utf8')
            exports.append({'name':path.name,'sha256':selected['sha256'],'verified':checked,'independent_cli':json.loads(result.stdout)})
            mark('actual paired download and separate offline verifier '+name)
        try:
            page.goto(base,wait_until='networkidle');expect(page.locator('.target')).to_have_count(3);expect(page.locator('#pair-empty')).to_be_visible();expect(page.locator('#pair-run')).to_be_disabled();mark('empty state requires actual history')
            b=page.locator('#run').bounding_box();assert b['y']+b['height']<=900;mark('existing desktop first-screen CTA intact')
            a,_=run(1,0,'执行完成');mark('actual order normal baseline')
            b,_=run(1,1,'已阻断');mark('actual same-target injected duplicate')
            r,_=run(1,0,'执行完成');mark('actual independent same-condition repeat')
            original=page.locator('#result-title').text_content()
            pair=compare(a,b,'受控故障对照');expect(page.locator('#pair-summary')).to_contain_text('5 项观测不同');expect(page.locator('#pair-summary')).to_contain_text('容量 8 / 数量 3');expect(page.locator('#pair-sides')).to_contain_text('已阻断')
            row=page.locator('#pair-fields tr').first;expect(row).to_contain_text('✓ 3');expect(row).to_contain_text('! 6');expect(row.locator('td').nth(1)).to_have_class('changed matched');expect(row.locator('td').nth(2)).to_have_class('changed unmatched')
            expect(page.locator('#pair-fingerprints')).to_contain_text('order:retry-idempotency-violation|checkout');assert page.locator('#result-title').text_content()==original;mark('actual 3→6, five changed fields and fingerprint; current run untouched')
            page.locator('#pair-compare').scroll_into_view_if_needed();page.screenshot(path=str(out/'desktop-pair.png'),full_page=False);page.locator('#pair-compare').screenshot(path=str(out/'comparison-card.png'))
            download('order-normal-vs-fault',pair)
            expect(page.locator('#pair-anchor-export')).to_be_visible();expect(page.locator('#pair-repro-link')).to_be_visible()
            expect(page.locator('#pair-handoff-note')).to_contain_text('可信独立渠道')
            page.locator('#pair-anchor-export').focus()
            with page.expect_download() as d:page.keyboard.press('Enter')
            handoff=out/'order-independent-anchor.json';d.value.save_as(handoff);actual=json.loads(handoff.read_bytes());q=pair['receipt']
            assert actual=={'schema':'qa-independent-anchor-receipt-v1','pair_sha256':q['sha256'],'left_anchor_sha256':q['left_anchor_sha256'],'right_anchor_sha256':q['right_anchor_sha256']}
            assert verify_pair((out/'order-normal-vs-fault.json').read_bytes(),actual['pair_sha256'],actual['left_anchor_sha256'],actual['right_anchor_sha256'])['verified']
            mark('separate keyboard receipt download: exact four fields and verified against actual paired download')
            reverse=compare(b,a,'受控故障对照');expect(page.locator('#pair-fingerprints')).to_contain_text('B 消失：order:retry-idempotency-violation|checkout');expect(page.locator('#pair-anchor-export')).not_to_be_visible();expect(page.locator('#pair-repro-link')).not_to_be_visible();expect(page.locator('#pair-handoff-note')).to_contain_text('仅供查看');mark('swapped direction explains removal and hides handoff')
            same=compare(a,r,'同条件复测');expect(page.locator('#pair-summary')).to_contain_text('0 项观测不同');expect(page.locator('#pair-anchor-export')).not_to_be_visible();expect(page.locator('#pair-repro-link')).not_to_be_visible();mark('same-mode independent repeat verified; handoff hidden')
            download('order-normal-vs-repeat',same)
            select(a,a);expect(page.locator('#pair-run')).to_be_disabled();expect(page.locator('#pair-alert')).to_contain_text('两个不同');expect(page.locator('#pair-result')).not_to_be_visible();mark('same-run refusal')
            other,_=run(0,0,'执行完成');select(a,other);expect(page.locator('#pair-run')).to_be_disabled();expect(page.locator('#pair-alert')).to_contain_text('同一个目标');mark('actual different target refused')
            changed,_=run(1,0,'执行完成',quantity=2);select(a,changed);expect(page.locator('#pair-run')).to_be_disabled();expect(page.locator('#pair-alert')).to_contain_text('测试条件不同');mark('actual quantity mismatch refused')
            # Delay only the first actual response; then choose new valid pair and confirm latest is stable.
            page.evaluate('''() => {const original=window.fetch;window.fetch=async (...args)=>{const response=await original(...args);if(window.delayPair && String(args[0]).startsWith('/api/compare/')){window.delayPair=false;await new Promise(x=>setTimeout(x,700));}return response;};window.delayPair=true;}''')
            select(a,b);page.locator('#pair-run').click()
            for _ in range(100):
                if page.evaluate('window.delayPair===false'):break
                page.wait_for_timeout(10)
            assert page.evaluate('window.delayPair===false');select(a,r);page.locator('#pair-run').click();expect(page.locator('#pair-summary')).to_contain_text('同条件复测');page.wait_for_timeout(850);expect(page.locator('#pair-summary')).to_contain_text('0 项观测不同');mark('actual delayed old comparison cannot overwrite selection')
            p1,_=run(2,2,'校验通过');p2,_=run(2,2,'校验通过');mark('two actual policy safe refusals')
            pp=compare(p1,p2,'同条件复测');expect(page.locator('#pair-fields')).to_contain_text('purchase_date');expect(page.locator('#pair-summary')).to_contain_text('0 项观测不同');expect(page.locator('#pair-anchor-export')).not_to_be_visible();expect(page.locator('#pair-repro-link')).not_to_be_visible();mark('actual typed policy same-case comparison; handoff hidden')
            download('policy-missing-year-repeat',pp)
            neg,_=run(2,5,'契约不满足');select(p1,neg);expect(page.locator('#pair-run')).to_be_disabled();expect(page.locator('#pair-alert')).to_contain_text('固定政策案例必须一致');mark('different actual policy checker/case refusal')
            # Mobile selection recovery and keyboard comparison, not a layout-only screenshot.
            page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            select(a,b);page.locator('#pair-run').focus();page.keyboard.press('Enter');expect(page.locator('#pair-summary')).to_contain_text('受控故障对照');expect(page.locator('#pair-export')).to_be_enabled();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');expect(page.locator('#pair-anchor-export')).to_be_visible();expect(page.locator('#pair-repro-link')).to_be_visible();mark('390px keyboard recovery and actual compare without horizontal overflow; eligible handoff restored')
            page.locator('#pair-compare').screenshot(path=str(out/'mobile-comparison-card.png'));page.locator('#pair-compare').scroll_into_view_if_needed();page.screenshot(path=str(out/'mobile-pair.png'),full_page=False)
            page.set_viewport_size({'width':768,'height':1024});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');mark('tablet no horizontal overflow')
            assert len(engine.history())==8;mark('comparison and downloads do not create jobs')
        finally:
            (out/'partial-browser-report.json').write_text(json.dumps({'actions':actions,'exports':exports,'errors':errors,'external':external},ensure_ascii=False,indent=2),encoding='utf8');browser.close()
    if errors or external:raise ValueError('unexpected browser error/request')
    report={'actions':actions,'exports':exports,'errors':errors,'external':external};(out/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--policy',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);a=p.parse_args();print(json.dumps(check(a.policy,a.out,a.edge),ensure_ascii=False))
