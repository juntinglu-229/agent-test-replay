"""Real owned Edge acceptance for QA Console; no external browser traffic."""
import argparse,json,subprocess,sys,time,uuid
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from qa_console import serve,sha
from pocketbase_evidence import verify as verify_pb

def check(policy,study,out,edge):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);actions=[];errors=[];external=[];exports=[]
    def mark(label): actions.append(label)
    with serve(out/'run-data',policy,0,study) as (base,engine),sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:external.append(r.url) if not r.url.startswith(base+'/') else None)
        def status(expected):
            expect(page.locator('#status')).to_have_text(expected,timeout=90000)
            current=page.locator('#technical-json').text_content();return json.loads(current)
        def download(name):
            before=page.locator('#status').text_content();technical=json.loads(page.locator('#technical-json').text_content())
            with page.expect_download(timeout=15000) as d:page.locator('#export').click()
            f=out/(name+'.json');d.value.save_as(f);e=technical['export'];assert sha(f.read_bytes())==e['sha256']
            assert page.locator('#status').text_content()==before
            if 'anchors' in e:
                a=e['anchors'];cmd=[sys.executable,'-B','platform/scripts/verify_registered_export.py',str(f),'--expected-job',e['job_id'],'--expected-request-sha256',a['request_id_sha256'],'--expected-run',e['run_id'],'--expected-config-sha256',e['config_sha256'],'--expected-result-sha256',a['source_result_sha256'],'--expected-payload-sha256',a['payload_sha256']]
            else:
                cmd=[sys.executable,'-B','scripts/verify_policy_export.py',str(f),'--case',e['case'],'--expected-record-id',e['record_id'],'--expected-sha256',e['sha256'],'--expected-status',e['expected_status'],'--expected-fingerprint-json',json.dumps(e['fingerprint'])]
                if e['wrong']:cmd.append('--wrong-checker-control')
            r=subprocess.run(cmd,check=True,capture_output=True,text=True,encoding='utf-8');exports.append({'name':f.name,'sha256':e['sha256'],'result':r.stdout.strip()});mark('real download + independent CLI '+name);return technical
        try:
            page.goto(base,wait_until='networkidle');expect(page.locator('.target')).to_have_count(3);expect(page.locator('#run')).to_be_enabled();assert page.locator('#run').bounding_box()['y']+page.locator('#run').bounding_box()['height']<=900;mark('desktop visible CTA')
            page.screenshot(path=str(out/'desktop-first.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');b=page.locator('#run').bounding_box();assert b['y']+b['height']<=844;expect(page.locator('#empty .glyph')).to_have_text('◷');mark('mobile complete first-screen CTA and neutral waiting state');page.screenshot(path=str(out/'mobile-first.png'),full_page=True);page.set_viewport_size({'width':1440,'height':900})
            page.locator('#run').dblclick();first=status('执行完成');expect(page.locator('#comparison')).to_contain_text('3');expect(page.locator('.historyrow')).to_have_count(1);mark('reservation normal real run and duplicate click single job')
            page.locator('#technical summary').click();expect(page.locator('#timeline .event')).to_have_count(4);mark('four actual task timeline')
            download('reservation-normal')
            page.locator('#replay').click();new=status('执行完成');assert new['id']!=first['id'];mark('new independent replay identity')
            page.locator('.target').nth(1).click();page.locator('.preset').nth(1).click();page.locator('#run').click();status('已阻断');expect(page.locator('#comparison')).to_contain_text('6');expect(page.locator('#status')).to_have_class('status BLOCKED');expect(page.locator('#comparison .mismatch')).to_have_text('6');mark('order injected duplicate independently blocked visibly red')
            page.screenshot(path=str(out/'desktop-fault.png'),full_page=True);download('order-fault')
            page.locator('.target').nth(2).click();page.locator('.preset').nth(2).click();page.locator('#run').click();status('校验通过');expect(page.locator('#comparison')).to_contain_text('purchase_date');mark('actual policy safe missing-year')
            download('policy-missing')
            page.locator('.preset').nth(5).click();page.locator('#run').click();status('契约不满足');expect(page.locator('#result-summary')).to_contain_text('不是政策应用故障');mark('actual policy deliberate wrong-checker control')
            download('policy-checker-negative')
            page.locator('#replay').click();status('契约不满足');expect(page.locator('#result-chips')).to_contain_text('重放与前次一致');mark('actual policy repeat matches')
            page.locator('#refresh-history').click();expect(page.locator('.historyrow')).to_have_count(6);page.locator('.historyrow').last.click();status('执行完成');expect(page.locator('#view-label')).to_contain_text('历史记录');mark('actual history does not rerun')
            # Delay only the actual first history response after fetching from the real local server.
            old=page.locator('.historyrow').last;newest=page.locator('.historyrow').first
            page.evaluate('''() => { const original=window.fetch; window.fetch=async (...args)=>{const r=await original(...args);if(window.delayNextHistory && String(args[0]).startsWith('/api/runs/')){window.delayNextHistory=false;await new Promise(x=>setTimeout(x,700));}return r;};window.delayNextHistory=true;}''')
            old.click();expect(page.locator('#replay')).not_to_be_visible()
            for _ in range(100):
                if page.evaluate('window.delayNextHistory===false'):break
                page.wait_for_timeout(10)
            assert page.evaluate('window.delayNextHistory===false')
            newest.click();status('契约不满足')
            page.wait_for_timeout(850);expect(page.locator('#status')).to_have_text('契约不满足');expect(page.locator('#result-title')).to_contain_text('故意错误期望');mark('actual late history response cannot override newer selection')

            page.locator('#study a').click();expect(page.locator('h1')).to_contain_text('One real regression');expect(page.locator('.card.failure')).to_have_count(1);mark('real PocketBase history read-only')
            card=page.locator('.card[data-version="0.22.7"][data-case="escaped-literal-percent"]');expect(card.locator('.count')).to_have_text('1 / 3');card.locator('summary').click()
            with page.expect_download() as d:card.locator('.download').click()
            f=out/'pocketbase-old.json';d.value.save_as(f);from pocketbase_report import load
            _,_,a=load(study);row=a[('0.22.7','escaped-literal-percent')];verify_pb(f,row['version'],row['case'],row['record_id'],row['sha256']);mark('historical real regression verified download')
            page.goto(base,wait_until='networkidle');page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');mark('mobile no overflow')
            page.locator('.target').nth(1).focus();page.keyboard.press('Enter');expect(page.locator('.target').nth(1)).to_have_attribute('aria-pressed','true');mark('mobile keyboard selection')
            page.locator('.preset').nth(1).focus();page.keyboard.press('Enter');expect(page.locator('.preset').nth(1)).to_have_attribute('aria-pressed','true');mark('mobile keyboard preset')
            page.locator('#run').focus();page.keyboard.press('Enter');status('已阻断');expect(page.locator('#run')).to_be_enabled();expect(page.locator('#replay')).to_be_enabled();expect(page.locator('#export')).to_be_enabled();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');mark('mobile keyboard actual run, legitimate next actions enabled')
            page.screenshot(path=str(out/'mobile-fault.png'),full_page=True)
            page.set_viewport_size({'width':768,'height':1024});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');mark('tablet no overflow')
        finally:
            (out/'partial-browser-report.json').write_text(json.dumps({'actions':actions,'exports':exports,'errors':errors,'external':external},ensure_ascii=False,indent=2),encoding='utf-8');browser.close()
    if errors or external:raise ValueError('unexpected browser error/request')
    report={'actions':actions,'exports':exports,'errors':errors,'external':external};(out/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');return report
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--policy',type=Path,required=True);p.add_argument('--study',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--edge',type=Path,required=True);a=p.parse_args();print(json.dumps(check(a.policy,a.study,a.out,a.edge),ensure_ascii=False))
