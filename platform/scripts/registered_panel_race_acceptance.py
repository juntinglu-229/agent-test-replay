"""Real local Edge controls for stale UI replies and mismatched current identities."""
from __future__ import annotations
import argparse,json,threading
from pathlib import Path
from agent_reliability_poc.registered_workbench import create_registered_server


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--out",type=Path,required=True);ap.add_argument("--browser-executable",type=Path);args=ap.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    from playwright.sync_api import sync_playwright
    server=create_registered_server(out/"queue-data",0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    actions=[];errors=[];post_ids=[];browser=None;held={"path":None,"route":None};mutate={"post":True,"get":True}
    def mark(x):actions.append(x)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=str(args.browser_executable) if args.browser_executable else None,headless=True)
            page=browser.new_page(viewport={"width":1365,"height":900});page.on("pageerror",lambda e:errors.append(str(e)))
            base=f"http://127.0.0.1:{server.server_port}"
            def route_handler(route):
                req=route.request;path=req.url.removeprefix(base)
                if req.method=="POST" and path=="/api/jobs":
                    post_ids.append(req.post_data_json["request_id"])
                    if mutate["post"]:
                        mutate["post"]=False;response=route.fetch();assert response.status==201
                        changed=response.json();changed["request_id"]="foreign-request-0001"
                        route.fulfill(status=response.status,content_type="application/json",body=json.dumps(changed));return
                if req.method=="GET" and path.startswith("/api/jobs/") and not path.endswith("/evidence") and mutate["get"]:
                    mutate["get"]=False;response=route.fetch();assert response.status==200
                    changed=response.json();changed["scenario_sha256"]="0"*64
                    route.fulfill(status=200,content_type="application/json",body=json.dumps(changed));return
                if req.method=="GET" and path==held["path"]:
                    held["path"]=None;held["route"]=route;return
                route.continue_()
            page.route("**/api/jobs**",route_handler)
            page.goto(base,wait_until="domcontentloaded");page.locator("#connection").filter(has_text="双目标服务在线").wait_for()
            page.locator("#preset-normal").click();page.locator("#retry").wait_for()
            assert "身份不一致" in page.locator("#notice").inner_text() and page.locator("#qa").inner_text()=="—";mark("wrong-post-request-id-not-rendered-success")
            page.locator("#retry").click();page.locator("#retry").wait_for()
            assert "身份不一致" in page.locator("#notice").inner_text() and page.locator("#qa").inner_text()=="—";mark("wrong-get-digest-not-rendered-success")
            page.locator("#retry").click();page.locator("#state.SUCCEEDED").wait_for(timeout=30000)
            assert len(post_ids)==2 and post_ids[0]==post_ids[1];mark("identity-retry-same-request-actual-pass")
            page.locator("#target").select_option("order_inventory_v1");page.locator("#preset-normal").click();page.locator("#state.SUCCEEDED").wait_for(timeout=30000)
            page.locator("#history button").nth(1).wait_for()
            jobs=page.request.get(base+"/api/jobs").json()["jobs"];assert len(jobs)==2
            b,a=jobs; arun=page.request.get(base+"/api/jobs/"+a["id"]).json()["run_id"];brun=page.request.get(base+"/api/jobs/"+b["id"]).json()["run_id"]
            assert arun!=brun
            def hold(path):
                held["path"]=path;held["route"]=None
            def wait_held():
                for _ in range(30):
                    if held["route"] is not None:return
                    page.wait_for_timeout(30)
                raise AssertionError("expected delayed actual response")
            def release():
                held["route"].continue_();held["route"]=None
                page.wait_for_timeout(750)
            # Older A delayed while newer B is immediately shown. A cannot overwrite B.
            hold("/api/jobs/"+a["id"]);page.locator("#history button").nth(1).click();wait_held()
            page.locator("#history button").nth(0).click();page.locator("#view-label").filter(has_text="历史记录").wait_for()
            page.locator("#run-id").filter(has_text=brun).wait_for();page.wait_for_timeout(650);release()
            assert brun in page.locator("#run-id").inner_text() and arun not in page.locator("#run-id").inner_text();mark("delayed-history-A-cannot-overwrite-latest-B")
            # Older A delayed while the user explicitly starts a new genuine run.
            hold("/api/jobs/"+a["id"]);page.locator("#history button").nth(1).click();wait_held()
            page.locator("#preset-faulty").click();page.locator("#state.BLOCKED").wait_for(timeout=30000)
            current=page.locator("#run-id").inner_text();assert arun not in current and brun not in current
            release();assert page.locator("#run-id").inner_text()==current and "当前执行" in page.locator("#view-label").inner_text();mark("delayed-history-A-cannot-overwrite-new-run")
            # A's technical response delayed; switching to B must keep A's JSON hidden.
            page.locator("#history button").nth(2).wait_for();page.locator("#history button").nth(2).click();page.locator("#run-id").filter(has_text=arun).wait_for()
            hold("/api/jobs/"+a["id"]+"/evidence");page.locator("#technical > summary").click();wait_held()
            page.locator("#history button").nth(1).click();page.locator("#run-id").filter(has_text=brun).wait_for();release()
            assert not page.locator("#technical").evaluate("(e)=>e.open") and arun not in page.locator("#evidence").text_content()
            page.locator("#technical > summary").click();page.locator("#evidence").filter(has_text=brun).wait_for();assert json.loads(page.locator("#evidence").inner_text())["run_id"]==brun
            mark("delayed-technical-A-cannot-overwrite-B-evidence")
            jobs=page.request.get(base+"/api/jobs").json()["jobs"];assert len(jobs)==3 and not errors
            result={"actions":actions,"action_count":len(actions),"page_errors":errors,"actual_unique_jobs":len(jobs),"post_attempts":len(post_ids),"unique_post_ids":len(set(post_ids)),"older_run":arun,"latest_history_run":brun,"current_run":current}
            (out/"race-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8");print(json.dumps(result,ensure_ascii=False),flush=True)
            page.screenshot(path=str(out/"latest-history.png"),full_page=True)
            browser.close();browser=None
    except Exception as e:
        (out/"race-failure.json").write_text(json.dumps({"actions":actions,"type":type(e).__name__,"message":str(e),"page_errors":errors},ensure_ascii=False,indent=2),encoding="utf8")
        raise
    finally:
        if browser and browser.is_connected():browser.close()
        server.shutdown();server.server_close();server.jobs.close();thread.join(5)


if __name__=="__main__":main()
