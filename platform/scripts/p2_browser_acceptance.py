"""Standalone developer acceptance for this synthetic localhost app only."""
import argparse,json,threading,time,hashlib,os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from agent_reliability_poc.p2_workbench import create_server

def main():
    p=argparse.ArgumentParser();p.add_argument("--out",type=Path,required=True);p.add_argument("--browser-executable",type=Path);a=p.parse_args();out=a.out.resolve();out.mkdir(exist_ok=False,parents=True);server=create_server(out/"queue",0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();url=f"http://127.0.0.1:{server.server_port}/";actions=[];screens=[];errors=[]
    def record(name,viewport):actions.append({"action":name,"viewport":viewport,"passed":True})
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=str(a.browser_executable) if a.browser_executable else None,headless=True,args=["--disable-background-networking","--no-first-run","--no-default-browser-check"])
            for name,w,h in [("desktop",1440,900),("tablet",1024,768),("mobile",390,844)]:
                ctx=browser.new_context(viewport={"width":w,"height":h});ctx.route("**/*",lambda route:route.continue_() if route.request.url.startswith(url) else route.abort());page=ctx.new_page();page.on("pageerror",lambda e:errors.append(str(e)));page.goto(url,wait_until="networkidle")
                expect(page.locator('#start')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');record('home responsive and start visible',name)
                if name=="desktop":
                    page.locator('input[value=normal]').check();record('select normal',name)
                    page.locator('#start').click();expect(page.locator('#start')).to_be_disabled();record('submit and duplicate click locked',name)
                    expect(page.locator('#run-title')).to_have_text('正常恢复');expect(page.locator('#tasks .task')).to_have_count(4);record('four task status rows',name)
                    expect(page.locator('#run-status')).to_have_text('已通过',timeout=30000);expect(page.locator('#progress-label')).to_contain_text('4 / 4');expect(page.locator('#fixed-result')).to_have_text('PASS');expect(page.locator('#actual-result')).to_have_text('PASS');expect(page.locator('#history button')).to_have_count(1);record('normal actual completion and dual pass',name)
                    page.locator('#evidence-panel summary').click();expect(page.locator('#evidence-content')).to_contain_text('LEASE_EXPIRED');expect(page.locator('#evidence-content')).to_contain_text('STALE_RESULT_REJECTED');record('open real execution evidence',name)
                    page.locator('#evidence-panel summary').click();expect(page.locator('#evidence-panel')).not_to_have_attribute('open','');record('collapse technical evidence',name)
                    page.locator('#new-run').click();expect(page.locator('#start')).to_be_enabled();record('explicit new independent run',name)
                    page.locator('input[value=faulty]').check();page.locator('#start').click();expect(page.locator('#run-status')).to_have_text('已阻断',timeout=30000);expect(page.locator('#actual-result')).to_have_text('FAIL');expect(page.locator('#fixed-result')).to_have_text('FAIL');record('faulty actual blocked dual fail',name)
                    page.locator('#evidence-panel summary').click();expect(page.locator('#evidence-content')).to_contain_text('actual-run:capacity-exceeded');record('open faulty fingerprint',name)
                    page.locator('#history button').last.click();expect(page.locator('#run-status')).to_have_text('已通过');record('return to earlier run',name)
                    page.locator('#refresh').click();expect(page.locator('#history button')).to_have_count(2);record('refresh history preserves identity',name)
                elif name=="tablet":
                    # Real POST applied once, then response intentionally lost; retry must reuse ID.
                    lost=[False]
                    def intercept(route):
                        if route.request.method=='POST' and not lost[0]:
                            lost[0]=True;response=route.fetch();assert response.status==201;route.abort()
                        else:route.continue_()
                    page.route(url+'api/jobs',intercept);page.locator('input[value=normal]').check();page.locator('#start').click();expect(page.locator('#notice')).to_contain_text('提交未确认');record('response loss actionable and retry',name)
                    page.locator('#start').click();expect(page.locator('#notice')).to_contain_text('已恢复到同一次提交');expect(page.locator('#run-status')).to_have_text('已通过',timeout=30000);expect(page.locator('#history button')).to_have_count(3);record('retry same request no extra job',name)
                    page.locator('#evidence-panel summary').click();expect(page.locator('#evidence-content')).to_contain_text('actual_run_evidence');record('tablet actual evidence',name)
                else:
                    page.locator('input[value=faulty]').check();page.locator('#start').click();expect(page.locator('#run-status')).to_have_text('已阻断',timeout=30000);expect(page.locator('#history button')).to_have_count(4);record('mobile fault independent run',name)
                    page.locator('#evidence-panel summary').click();expect(page.locator('#evidence-content')).to_contain_text('actual-run:capacity-exceeded');record('mobile evidence visible',name)
                    page.locator('#new-run').click();expect(page.locator('#start')).to_be_enabled();record('mobile independent start reset',name)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');shot=out/f"{name}.png";page.screenshot(path=str(shot),full_page=True);screens.append({"viewport":name,"width":w,"height":h,"sha256":hashlib.sha256(shot.read_bytes()).hexdigest()});ctx.close()
            browser.close()
        assert len(actions)>=12 and not errors
        jobs=server.jobs.list();assert len(jobs)==4 and sum(j['state']=='SUCCEEDED' for j in jobs)==2 and sum(j['state']=='BLOCKED' for j in jobs)==2
        result={"status":"passed","browser":"Chromium-compatible standalone headless developer test","actions":actions,"screenshots":screens,"jobs":jobs,"page_errors":errors}
        (out/'browser-proof.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding='utf8');print(json.dumps({"actions":len(actions),"viewports":len(screens),"jobs":len(jobs),"page_errors":len(errors)}));
    finally:server.shutdown();server.server_close();server.jobs.close();thread.join()
if __name__=='__main__':main()
