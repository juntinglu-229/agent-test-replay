"""Explicit local delivery demo/acceptance. Requires installed Playwright and Edge; no automatic install."""
from __future__ import annotations
import argparse,json,re,subprocess,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from qa_compare import verify_pair

def check(base,out,edge):
    if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}',base):raise ValueError('explicit local loopback only')
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False)
    actions=[];errors=[];external=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)))
        def gate(route):
            if route.request.url.startswith(base+'/'):route.continue_()
            else:external.append(route.request.url);route.abort()
        page.route('**/*',gate)
        try:
            page.goto(base,wait_until='networkidle');expect(page.locator('.target')).to_have_count(3)
            expect(page.locator('#run')).to_be_enabled();b=page.locator('#run').bounding_box();assert b['y']+b['height']<=900
            page.screenshot(path=str(out/'desktop-first.png'));actions.append('desktop first screen and real default synthetic CTA')
            def run(preset,expected):
                page.locator('.target').nth(1).click();page.locator('.preset').nth(preset).click();page.locator('#run').click();expect(page.locator('#status')).to_have_text(expected,timeout=90000)
                v=json.loads(page.locator('#technical-json').text_content());page.locator('#refresh-history').click();key='registered:'+v['id'];expect(page.locator('#pair-left option[value="'+key+'"]')).to_have_count(1,timeout=10000);return key,v
            a,normal=run(0,'执行完成');actions.append('actual order normal passed')
            b,fault=run(1,'已阻断');actions.append('actual order duplicate fault independently blocked')
            page.locator('#result').screenshot(path=str(out/'desktop-fault.png'))
            page.locator('#pair-left').select_option(a);page.locator('#pair-right').select_option(b);page.locator('#pair-run').click();expect(page.locator('#pair-result')).to_be_visible();expect(page.locator('#pair-fields tr').first).to_contain_text('! 6');expect(page.locator('#pair-anchor-export')).to_be_visible();actions.append('actual A/B difference from 3 to 6 and handoff available');page.locator('#pair-compare').screenshot(path=str(out/'desktop-compare.png'))
            q=json.loads(page.locator('#pair-receipt').text_content())['receipt']
            with page.expect_download() as d:page.locator('#pair-export').click()
            d.value.save_as(out/'pair.json');page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#pair-anchor-export').focus()
            with page.expect_download() as d:page.keyboard.press('Enter')
            d.value.save_as(out/'independent-anchor.json');page.locator('#pair-compare').screenshot(path=str(out/'mobile-compare.png'));actions.append('mobile keyboard separate receipt download, no overflow')
            ar=json.loads((out/'independent-anchor.json').read_bytes());assert ar=={'schema':'qa-independent-anchor-receipt-v1','pair_sha256':q['sha256'],'left_anchor_sha256':q['left_anchor_sha256'],'right_anchor_sha256':q['right_anchor_sha256']}
            proof=verify_pair((out/'pair.json').read_bytes(),q['sha256'],q['left_anchor_sha256'],q['right_anchor_sha256']);assert proof['verified'];cmd=[sys.executable,'-B',str(Path(__file__).with_name('qa_compare.py')),str(out/'pair.json'),'--expected-pair-sha256',q['sha256'],'--expected-left-anchor-sha256',q['left_anchor_sha256'],'--expected-right-anchor-sha256',q['right_anchor_sha256']];cli=subprocess.run(cmd,check=True,capture_output=True,text=True,encoding='utf8');assert json.loads(cli.stdout)['verified'];actions.append('offline independent CLI with saved anchors verified')
            page.goto(base,wait_until='networkidle');page.set_viewport_size({'width':390,'height':844});expect(page.locator('#run')).to_be_enabled();box=page.locator('#run').bounding_box();assert box['y']+box['height']<=844 and page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=str(out/'mobile-first.png'));actions.append('mobile complete first-screen CTA')
        finally:browser.close()
    assert not errors and not external
    report={'actions':actions,'errors':errors,'external':external,'normal_id':normal['id'],'fault_id':fault['id'],'pair_sha256':q['sha256'],'receipt_fields':sorted(ar),'proof':proof,'scope':'actual local synthetic demo, unsigned evidence'};(out/'delivery-smoke.json').write_text(json.dumps(report,indent=2),encoding='utf-8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--url',default='http://127.0.0.1:8908');p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);a=p.parse_args();print(json.dumps(check(a.url,a.out,a.edge),ensure_ascii=False))
