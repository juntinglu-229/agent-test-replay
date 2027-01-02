"""Real Edge portable reproduction acceptance across a source export and a fresh owned workspace."""
from pathlib import Path
import argparse,json,shutil,subprocess,sys
from playwright.sync_api import sync_playwright,expect
from qa_console import serve,sha
from qa_compare import verify_pair

def check(source_pair,source_receipt,out,edge,handoff_receipt=None):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);handoff=out/'handoff';handoff.mkdir();dest=out/'destination'
    source_pair=Path(source_pair).resolve();source_receipt=Path(source_receipt).resolve();original=source_pair.read_bytes();receipt_bytes=source_receipt.read_bytes();receipt=json.loads(receipt_bytes)
    assert verify_pair(original,receipt['sha256'],receipt['left_anchor_sha256'],receipt['right_anchor_sha256'])['verified']
    pair=handoff/'source-pair.json';anchors=handoff/'source-independent-receipt.json';shutil.copyfile(source_pair,pair);shutil.copyfile(source_receipt,anchors)
    assert pair.read_bytes()==original and anchors.read_bytes()==receipt_bytes;actions=[];errors=[];external=[];downloads=[];allowed=[]
    def mark(x):actions.append(x)
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:external.append(r.url) if not any(r.url.startswith(x+'/') for x in allowed) else None)
        try:
            with serve(dest) as (base,c):
                allowed.append(base);page.goto(base,wait_until='networkidle');expect(page.locator('#repro-preview-btn')).to_be_disabled();expect(page.locator('#repro-start')).to_be_disabled();assert not c.history() and not c.reproduction.history();mark('fresh independent destination and no implicit execution')
                page.locator('#repro-file').set_input_files(str(pair));page.locator('#repro-pair-sha').fill('0'*64);page.locator('#repro-left-sha').fill(receipt['left_anchor_sha256']);page.locator('#repro-right-sha').fill(receipt['right_anchor_sha256'])
                page.locator('#repro-preview-btn').click();expect(page.locator('#repro-alert')).to_contain_text('整体 SHA 不一致');assert not c.history() and not c.reproduction.history();mark('wrong original hash rejected with zero tasks')
                page.locator('#repro-pair-sha').fill(receipt['sha256']);page.locator('#repro-preview-btn').click();expect(page.locator('#repro-preview-result')).to_be_visible();expect(page.locator('#repro-recipe')).to_contain_text('容量 8 / 数量 3');expect(page.locator('#repro-start')).to_be_enabled();assert not c.history() and not c.reproduction.history();mark('actual file and separate three anchors validated, preview zero tasks')
                page.locator('#repro-left-sha').fill('0'*64);expect(page.locator('#repro-start')).to_be_disabled();expect(page.locator('#repro-preview-result')).not_to_be_visible();assert not c.history();mark('changed input invalidates prior preview')
                page.locator('#repro-left-sha').fill(receipt['left_anchor_sha256']);page.locator('#repro-preview-btn').click();expect(page.locator('#repro-start')).to_be_enabled()
                if handoff_receipt:
                    # These actual bytes were produced with a separate source UI download.
                    hr=Path(handoff_receipt).read_bytes();v=json.loads(hr)
                    assert v=={'schema':'qa-independent-anchor-receipt-v1','pair_sha256':receipt['sha256'],'left_anchor_sha256':receipt['left_anchor_sha256'],'right_anchor_sha256':receipt['right_anchor_sha256']}
                    def input_receipt(raw):page.locator('#repro-receipt-file').set_input_files({'name':'independent.json','mimeType':'application/json','buffer':raw})
                    def zero():assert not c.history() and not c.reproduction.history()
                    invalid=[b'{}',b'x'*1025,b'\xef\xbb\xbf'+hr,hr.replace(b'"schema":',b'"schema":"x","schema":',1),hr.replace(b'"schema":',b'"\\u0073chema":',1),json.dumps({**v,'unexpected':'x'}).encode(),json.dumps({**v,'left_anchor_sha256':1}).encode()]
                    for raw in invalid:
                        input_receipt(raw);expect(page.locator('#repro-alert')).to_be_visible();expect(page.locator('#repro-start')).to_be_disabled();expect(page.locator('#repro-preview-btn')).to_be_disabled();expect(page.locator('#repro-pair-sha')).to_have_value('');zero()
                    mark('actual malformed duplicate escaped BOM oversize extra nonstring receipts reject; stale preview invalidated, zero jobs')
                    # Same bytes from another independent receipt file are not identity proof for this pair.
                    input_receipt(json.dumps({**v,'pair_sha256':'0'*64}).encode());expect(page.locator('#repro-preview-btn')).to_be_enabled();page.locator('#repro-preview-btn').click();expect(page.locator('#repro-alert')).to_be_visible();expect(page.locator('#repro-start')).to_be_disabled();zero();mark('stale whole-pair anchor rejects with zero jobs')
                    input_receipt(json.dumps({**v,'left_anchor_sha256':v['right_anchor_sha256'],'right_anchor_sha256':v['left_anchor_sha256']}).encode());expect(page.locator('#repro-preview-btn')).to_be_enabled();page.locator('#repro-preview-btn').click();expect(page.locator('#repro-alert')).to_be_visible();expect(page.locator('#repro-start')).to_be_disabled();zero();mark('swapped valid-format anchors rejected by existing backend, zero jobs')
                    input_receipt(hr);expect(page.locator('#repro-receipt-status')).to_contain_text('尚未核验证据');expect(page.locator('#repro-pair-sha')).to_have_value(v['pair_sha256']);expect(page.locator('#repro-start')).to_be_disabled();zero();mark('separately selected actual independent receipt only fills anchors and does not execute')
                    page.locator('#repro-preview-btn').focus();page.keyboard.press('Enter');expect(page.locator('#repro-start')).to_be_enabled();zero();mark('keyboard explicit preview of verified receipt produces zero jobs')
                    page.locator('#repro-left-sha').fill('0'*64);expect(page.locator('#repro-receipt-file')).to_have_value('');expect(page.locator('#repro-start')).to_be_disabled();zero();mark('manual edit clears receipt and invalidates prior preview')
                    input_receipt(hr);expect(page.locator('#repro-preview-btn')).to_be_enabled();page.locator('#repro-preview-btn').click();expect(page.locator('#repro-start')).to_be_enabled();zero()
                    expect(page.locator('#repro-receipt-status')).to_contain_text('已核验；预览未执行');page.locator('#reproduce').screenshot(path=str(out/'desktop-receipt-preview.png'))
                page.locator('#reproduce').screenshot(path=str(out/'desktop-preview.png'))
                # Lose only the first real start response; the actual server processes it first.
                dropped=[]
                def lose(route):
                    if not dropped:
                        response=route.fetch();dropped.append(response.status);route.abort('failed')
                    else:route.continue_()
                page.route('**/api/reproduce/start',lose)
                page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#repro-start').focus();page.keyboard.press('Enter')
                expect(page.locator('#repro-retry')).to_be_visible(timeout=15000);assert dropped==[202];assert len(c.history())==2 and len(c.reproduction.history())==1;mark('mobile explicit keyboard start; actual response loss after two accepted runs')
                initial_ids={x['id'] for x in c.history()};group=c.reproduction.history()[0]['id']
                page.locator('#repro-retry').focus();page.keyboard.press('Enter');expect(page.locator('#repro-status')).to_have_text('已复现 · 一致',timeout=90000);expect(page.locator('#repro-recipe')).to_contain_text('本组已提交');expect(page.locator('#repro-start')).to_have_text('本组已提交');expect(page.locator('#repro-start')).to_be_disabled();assert {x['id'] for x in c.history()}==initial_ids and len(initial_ids)==2;mark('retry same identity creates no additional jobs')
                expect(page.locator('#repro-comparison')).to_be_visible();expect(page.locator('#repro-fields tr').first).to_contain_text('3 / 6');expect(page.locator('#repro-fields .matched')).to_have_count(5)
                expect(page.locator('#repro-fingerprint')).to_contain_text('order:retry-idempotency-violation|checkout');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#reproduce').screenshot(path=str(out/'mobile-result.png'));mark('actual new business fields/fingerprint match, no mobile overflow')
                actual=c.reproduction.view(group);assert actual['matches'] is True and len({actual['left']['id'],actual['right']['id'],receipt['left_record_id'],receipt['right_record_id']})==4
                assert actual['fresh']['right_fingerprints']==actual['recipe']['original']['right_fingerprints'];mark('original/new four independent identities and exact fingerprint')
                page.set_viewport_size({'width':1440,'height':900});page.locator('#reproduce').screenshot(path=str(out/'desktop-result.png'))
                page.locator('#repro-open-pair').click();expect(page.locator('#pair-summary')).to_contain_text('受控故障对照');expect(page.locator('#pair-fields tr').first).to_contain_text('! 6');r=json.loads(page.locator('#pair-receipt').text_content())['receipt']
                assert {r['left_record_id'],r['right_record_id']}==initial_ids;mark('opens existing pair workflow bound to fresh run identities')
                with page.expect_download() as pending:page.locator('#pair-export').click()
                download=out/'fresh-pair.json';pending.value.save_as(download)
                cmd=[sys.executable,'-B','scripts/qa_compare.py',str(download),'--expected-pair-sha256',r['sha256'],'--expected-left-anchor-sha256',r['left_anchor_sha256'],'--expected-right-anchor-sha256',r['right_anchor_sha256']]
                cli=subprocess.run(cmd,check=True,capture_output=True,text=True,encoding='utf8');assert json.loads(cli.stdout)['verified'];assert sha(download.read_bytes())==r['sha256'];downloads.append({'fresh_pair_sha256':r['sha256'],'original_pair_sha256':receipt['sha256'],'verified':json.loads(cli.stdout)})
                (out/'fresh-independent-receipt.json').write_text(json.dumps(r,indent=2),encoding='utf8');mark('actual new pair downloaded and independently verified')
                page.unroute('**/api/reproduce/start',lose)
            # Actual server closes and opens same destination, without reimport or auto-submission.
            with serve(dest) as (base,c):
                allowed.append(base);page.goto(base,wait_until='networkidle');expect(page.locator('#repro-history option[value="'+group+'"]')).to_have_count(1)
                assert len(c.history())==2 and len(c.reproduction.history())==1
                page.set_viewport_size({'width':390,'height':844});page.locator('#repro-history').focus();page.keyboard.press('ArrowDown');page.keyboard.press('Enter')
                expect(page.locator('#repro-status')).to_have_text('已复现 · 一致');assert len(c.history())==2;mark('actual server restart and mobile keyboard history reopen, no new jobs')
                page.set_viewport_size({'width':768,'height':1024});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');mark('tablet no overflow')
            assert source_pair.read_bytes()==original and source_receipt.read_bytes()==receipt_bytes;mark('source pair and independent receipt unchanged')
        finally:
            report={'actions':actions,'downloads':downloads,'errors':errors,'external':external,'source_sha256':sha(original),'source_receipt_sha256':sha(receipt_bytes)};(out/'partial-browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');browser.close()
    if errors or external:raise ValueError('unexpected browser error/request')
    (out/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source-pair',type=Path,required=True);p.add_argument('--source-receipt',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);p.add_argument('--handoff-receipt',type=Path);a=p.parse_args();print(json.dumps(check(a.source_pair,a.source_receipt,a.out,a.edge,a.handoff_receipt),ensure_ascii=False))
