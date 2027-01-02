"""Actual isolated Edge browser interactions against the V5 workbench."""
from hashlib import sha256
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect as pw_expect
from policy_real_acceptance import config,expect,projection,save_export,verify_export,canonical


def exercise(base,policy,out,executable):
    errors=[];external=[];checks=[];downloads=[]
    def mark(name):checks.append(name)
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(executable),headless=True)
        page=browser.new_page(viewport={'width':1280,'height':800},accept_downloads=True)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:external.append(r.url) if not r.url.startswith(base+'/') else None)
        def select(case,wrong=False):
            target, raw=config(case,policy.port,wrong)
            # User configures through the actual editor and saves using the web UI.
            page.locator('#targetSpec').fill(json.dumps(target,ensure_ascii=False))
            with page.expect_response(lambda r:r.url==base+'/api/targets' and r.request.method=='POST') as response:
                page.locator('#saveTarget').click()
            assert response.value.status==200
            pw_expect(page.locator('#target')).to_have_value(target['target_id']);pw_expect(page.locator('#scenario')).to_have_value('')
            for id in ('faultSample','normalSample','runAgent','loadTarget'):pw_expect(page.locator('#'+id)).to_be_disabled()
            page.locator('#scenario').fill(json.dumps(raw,ensure_ascii=False));mark('configure '+target['target_id'])
        def execute_ui(case,status):
            with page.expect_response(lambda r:r.url==base+'/api/run') as response:page.locator('#run').click()
            assert response.value.status==200;rec=response.value.json();assert rec['run']['status']==status
            pw_expect(page.locator('#result h3')).to_contain_text(status)
            pw_expect(page.locator('#result h3')).to_have_class('good' if status=='PASSED' else 'bad')
            mark('actual UI '+status);return rec
        def download(rec,case,wrong=False):
            # Obtain expected anchor via separate server record and package route,
            # never from the untrusted browser download bytes.
            _,anchor=save_export(base,rec,out,'browser-anchor-'+case+('-negative' if wrong else ''))
            before=page.locator('#result h3').inner_text()
            with page.expect_download() as pending:page.locator('#export').click()
            path=out/('browser-'+case+('-negative' if wrong else '')+'.json');pending.value.save_as(path)
            normalized=out/(path.stem+'-canonical.json');normalized.write_bytes(canonical(json.loads(path.read_bytes())))
            assert verify_export(normalized,anchor,case,wrong)
            pw_expect(page.locator('#result h3')).to_have_text(before);mark('download preserves selected actual run status')
            downloads.append({'name':path.name,'raw_sha256':sha256(path.read_bytes()).hexdigest(),'external_anchor':anchor});mark('download and independently verify '+case)
        try:
            page.goto(base,wait_until='networkidle');pw_expect(page.locator('#target option').first).to_have_count(1);assert not errors
            select('historical-amount');rec=execute_ui('historical-amount','PASSED');assert all(projection(rec,'historical-amount')['semantic_oracle'].values());download(rec,'historical-amount')
            select('historical-amount',True);rec=execute_ui('historical-amount','VIOLATION');pw_expect(page.locator('#result')).to_contain_text('BUSINESS_STATE_CONSTRAINT');download(rec,'historical-amount',True);page.screenshot(path=str(out/'browser-semantic-negative.png'),full_page=True)
            select('historical-procedure');policy.stop()
            with policy.outage_guard():
                rec=execute_ui('historical-procedure','INDETERMINATE');pw_expect(page.locator('#result')).to_contain_text('HTTP_TRANSPORT_ERROR');page.screenshot(path=str(out/'browser-outage.png'),full_page=True)
                with page.expect_response(lambda r:r.url.endswith('/replay')) as response:page.locator('#replay').click()
                replay=response.value.json();assert replay['replay_matches'] and projection(replay,'historical-procedure')['http_outcome']=='TRANSPORT_ERROR';pw_expect(page.locator('#result h3')).to_contain_text(replay['run_id']);mark('actual outage replay')
                download(replay,'historical-procedure')
            policy.start()
            # Restore selected historical outage and physically rerun after restart.
            page.evaluate('''() => { const original=window.fetch; window.fetch=async (path,options)=>{ const r=await original(path,options); if(/^\/api\/runs\/[a-f0-9-]+$/.test(path) && !options?.method)await new Promise(resolve=>setTimeout(resolve,650)); return r; }; }''')
            rows=page.locator('#history button'); row=rows.filter(has_text='INDETERMINATE').first;row.click();pw_expect(page.locator('#replay')).to_be_disabled();pw_expect(page.locator('#export')).to_be_disabled();mark('pending history disables actions');pw_expect(page.locator('#result h3')).to_contain_text('INDETERMINATE');pw_expect(page.locator('#result h3')).to_contain_text('History (http-policy-historical-procedure)');mark('history explicitly labeled with target')
            with page.expect_response(lambda r:r.url.endswith('/replay')) as response:page.locator('#replay').click()
            result=response.value.json();assert result['run']['status']=='PASSED' and not result['replay_matches'];pw_expect(page.locator('#result h3')).to_contain_text('PASSED');mark('physical policy restart and UI replay recovery')
            # Delay a real server save response at the browser, then switch target.
            # The request really executes; only its arrival order is intentionally changed.
            page.evaluate('''() => { const original=window.fetch; window.fetch=async (path,options)=>{ const response=await original(path,options); if(path==='/api/targets' && options?.method==='POST')await new Promise(r=>setTimeout(r,650)); return response; }; }''')
            target,_=config('historical-amount',policy.port);page.locator('#targetSpec').fill(json.dumps(target,ensure_ascii=False))
            with page.expect_response(lambda r:r.url==base+'/api/targets' and r.request.method=='POST') as actual:page.locator('#saveTarget').click()
            assert actual.value.status==200;page.locator('#target').select_option('http-policy-missing-year');page.wait_for_timeout(850)
            assert page.locator('#target').input_value()=='http-policy-missing-year'
            assert json.loads(page.locator('#targetSpec').input_value())['target_id']=='http-policy-missing-year';pw_expect(page.locator('#scenario')).to_have_value('');mark('late actual save cannot replace newly selected target')
            # Mobile real view and keyboard; switching fixed targets must clear stale editor/result.
            page.set_viewport_size({'width':390,'height':844});page.locator('#target').select_option('http-policy-current-unknown');pw_expect(page.locator('#faultSample')).to_be_disabled();pw_expect(page.locator('#scenario')).to_have_value('');mark('mobile fixed target selection rejects builtin sample')
            page.locator('#target').select_option('http-policy-missing-year');pw_expect(page.locator('#scenario')).to_have_value('');pw_expect(page.locator('#replay')).to_be_disabled();pw_expect(page.locator('#runAgent')).to_be_disabled();mark('mobile custom switch clears old run and sample')
            _,raw=config('missing-year',policy.port);page.locator('#scenario').fill(json.dumps(raw,ensure_ascii=False));page.locator('#run').focus()
            with page.expect_response(lambda r:r.url==base+'/api/run') as response:page.keyboard.press('Enter')
            rec=response.value.json();assert rec['run']['status']=='PASSED' and all(projection(rec,'missing-year')['semantic_oracle'].values());pw_expect(page.locator('#result h3')).to_contain_text('PASSED');page.screenshot(path=str(out/'browser-mobile-missing-year.png'),full_page=True);mark('mobile keyboard safe refusal PASSED')
        finally:
            browser.close()
    assert not errors and not external,(errors,external)
    report={'status':'passed','checks':checks,'downloads':downloads,'page_errors':errors,'external_requests':external}
    (out/'browser-summary.json').write_bytes(canonical(report));return report
