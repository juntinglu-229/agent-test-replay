"""Real Microsoft Edge first-use, accessibility, responsive and recovery acceptance for P4."""
from __future__ import annotations
import argparse, json, threading
from pathlib import Path
from agent_reliability_poc.p3_workbench import create_server


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--out',required=True,type=Path); parser.add_argument('--browser-executable',type=Path); args=parser.parse_args()
    out=args.out.resolve(); out.mkdir(parents=True,exist_ok=False)
    edge=args.browser_executable
    if edge is not None and not edge.is_file(): raise FileNotFoundError('browser executable not found')
    from playwright.sync_api import sync_playwright
    server=create_server(out/'queue-data',0); thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    actions=[]; errors=[]; browser=None
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=str(edge) if edge else None,headless=True)
            page=browser.new_page(viewport={'width':1365,'height':900})
            page.on('pageerror',lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.server_port}/',wait_until='domcontentloaded'); actions.append('open-fresh-homepage')
            assert '检查重试会不会重复产生业务副作用' in page.locator('h1').inner_text(); actions.append('read-product-purpose')
            assert '本次 Worker 和独立 QA' in page.locator('.intro').inner_text(); actions.append('confirm-live-run-disclosure')
            assert page.locator('#connection').inner_text()=='● 本机合成服务就绪'; actions.append('confirm-health')
            assert not page.locator('#config-panel').evaluate('(e)=>e.open'); actions.append('confirm-simple-default-view')

            # Keyboard activation is a real browser event and starts a genuine fault run.
            page.locator('#preset-faulty').focus(); page.keyboard.press('Enter'); actions.append('keyboard-activate-fault-example')
            page.locator('#state.BLOCKED').wait_for(timeout=30000); actions.append('observe-fault-result-blocked')
            page.locator('#failure').filter(has_text='retry-idempotency-violation').wait_for(); actions.append('read-actionable-idempotency-reason')
            assert '实际预约 6 / 容量 8' in page.locator('#failure').inner_text(); actions.append('verify-under-capacity-fault-evidence')
            page.locator('#evidence-button').click(); page.locator('#evidence').filter(has_text='actual_run_evidence').wait_for(); actions.append('expand-technical-evidence')
            faulty=json.loads(page.locator('#evidence').inner_text()); page.screenshot(path=str(out/'faulty-example.png'),full_page=True)
            page.locator('#evidence-button').click(); assert page.locator('#evidence').evaluate('(e)=>e.classList.contains("hidden")'); actions.append('collapse-technical-evidence')

            page.locator('#preset-normal').click(); actions.append('run-fixed-normal-example')
            page.locator('#state.SUCCEEDED').wait_for(timeout=30000); actions.append('observe-normal-qa-pass')
            assert '本次占用 1' in page.locator('#message').inner_text(); actions.append('verify-normal-business-summary')
            page.locator('#evidence-button').click(); page.locator('#evidence').filter(has_text='actual_run_evidence').wait_for(); actions.append('expand-normal-run-evidence')
            normal=json.loads(page.locator('#evidence').inner_text()); page.screenshot(path=str(out/'normal-example.png'),full_page=True)

            page.locator('#config-panel > summary').click(); actions.append('open-constrained-configuration')
            page.locator('#capacity').fill('0'); page.locator('#submit').click(); assert page.locator('#capacity').evaluate('(e)=>!e.checkValidity()'); actions.append('reject-invalid-capacity-in-browser')
            assert page.locator('#state').inner_text()=='SUCCEEDED'; actions.append('confirm-invalid-input-caused-no-new-run')
            page.locator('#new-run').click(); page.locator('#capacity').fill('1'); page.locator('#quantity').fill('1'); page.locator('#name').fill('P4 recovery after invalid input'); page.locator('#submit').click(); actions.append('recover-and-submit-valid-custom-case')
            page.locator('#state.SUCCEEDED').wait_for(timeout=30000); actions.append('observe-recovered-custom-case')
            page.locator('#refresh').click(); page.locator('#history button').nth(0).wait_for(); assert page.locator('#history button').count()==3; actions.append('refresh-three-real-run-history')
            page.locator('#history button').nth(2).click(); page.locator('#state.BLOCKED').wait_for(); actions.append('reopen-past-fault-run-from-history')

            page.set_viewport_size({'width':390,'height':844}); page.wait_for_timeout(150); dimensions=page.evaluate('({width:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth})'); assert dimensions['scroll']<=dimensions['width'],dimensions; actions.append('verify-mobile-width-no-horizontal-overflow')
            page.screenshot(path=str(out/'mobile-first-use.png'),full_page=True)
            assert normal['run_id'] != faulty['run_id']; assert normal['scenario_sha256'] != faulty['scenario_sha256']; assert not errors,errors
            result={'contract_version':'p4-edge-first-use-v1','url':f'http://127.0.0.1:{server.server_port}/','browser':str(edge) if edge else 'Playwright Chromium','action_count':len(actions),'actions':actions,'page_errors':errors,'mobile_dimensions':dimensions,'normal_run_id':normal['run_id'],'normal_state':'SUCCEEDED','fault_run_id':faulty['run_id'],'fault_state':'BLOCKED','fault_fingerprint':faulty['qa']['checks']['actual_run_evidence'].get('fingerprint',[]),'custom_recovery_state':'SUCCEEDED'}
            (out/'browser-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); print(json.dumps(result,ensure_ascii=False))
            browser.close(); browser=None
    except Exception as exc:
        (out/'browser-failure.json').write_text(json.dumps({'contract_version':'p4-edge-failure-v1','completed_actions':actions,'error_type':type(exc).__name__,'error':str(exc),'page_errors':errors},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        raise
    finally:
        if browser:
            if browser.is_connected(): browser.close()
        server.shutdown(); server.server_close(); server.jobs.close(); thread.join(timeout=5)

if __name__=='__main__': main()
