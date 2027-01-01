"""Actual Edge/Chromium acceptance of the local registered two-target panel."""
from __future__ import annotations
import argparse,json,threading
from pathlib import Path
from agent_reliability_poc.registered_workbench import create_registered_server


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--out",type=Path,required=True);ap.add_argument("--browser-executable",type=Path);args=ap.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    from playwright.sync_api import sync_playwright
    server=create_registered_server(out/"queue-data",0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    actions=[];errors=[];rows=[];browser=None;post_ids=[]
    def mark(action):actions.append(action)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=str(args.browser_executable) if args.browser_executable else None,headless=True)
            page=browser.new_page(viewport={"width":1365,"height":900})
            page.on("pageerror",lambda e:errors.append(str(e)))
            base=f"http://127.0.0.1:{server.server_port}"
            lost={"done":False}
            def intercept(route):
                if route.request.method=="POST":
                    post_ids.append(route.request.post_data_json["request_id"])
                    if not lost["done"]:
                        response=route.fetch();assert response.status==201
                        lost["done"]=True;route.abort("failed");return
                route.continue_()
            page.route("**/api/jobs",intercept)
            page.goto(base,wait_until="domcontentloaded");page.locator("#connection").filter(has_text="双目标服务在线").wait_for()
            assert page.locator("#target").input_value()=="reservation_v1";assert page.locator("#technical").is_hidden()
            mark("fresh-home-default-reservation-no-old-result")
            page.locator("#preset-normal").focus();page.keyboard.press("Enter");mark("keyboard-reservation-normal")
            page.locator("#retry").wait_for();assert lost["done"];mark("actual-first-post-response-lost")
            page.locator("#retry").click();mark("same-request-retry")
            page.locator("#state.SUCCEEDED").wait_for(timeout=30000);assert page.locator("#qa").inner_text()=="PASS" and page.locator("#units").inner_text()=="3"
            assert len(post_ids)==2 and post_ids[0]==post_ids[1]
            assert not page.locator("#technical").evaluate("(e)=>e.open");mark("reservation-normal-pass-deduplicated-and-json-collapsed")
            def capture(target,mode,state):
                page.locator("#technical > summary").click();page.locator("#evidence").filter(has_text="registered-target-execution-v1").wait_for()
                value=json.loads(page.locator("#evidence").inner_text());assert value["scenario"]["target"]==target and value["scenario"]["mode"]==mode
                assert value["run_status"]==state and value["run_id"] in page.locator("#run-id").inner_text()
                rows.append({"target":target,"mode":mode,"state":state,"run_id":value["run_id"],"fingerprint":value["qa"].get("fingerprint",value["qa"].get("checks",{}).get("actual_run_evidence",{}).get("fingerprint",[]))})
                page.locator("#technical > summary").click();assert not page.locator("#technical").evaluate("(e)=>e.open")
                return value
            capture("reservation_v1","normal","SUCCEEDED");mark("reservation-real-evidence-expand-collapse")
            page.screenshot(path=str(out/"reservation-normal.png"),full_page=True)
            page.locator("#target").select_option("order_inventory_v1");assert "账本" in page.locator("#target-rules").inner_text();mark("choose-order-target")
            page.locator("#preset-faulty").focus();page.keyboard.press("Enter");page.locator("#state.BLOCKED").wait_for(timeout=30000)
            assert page.locator("#qa").inner_text()=="FAIL" and page.locator("#units").inner_text()=="6"
            assert "order:retry-idempotency-violation|checkout" in page.locator("#failure").inner_text();mark("keyboard-order-fault-blocked-with-actionable-reason")
            value=capture("order_inventory_v1","faulty","BLOCKED");assert value["qa"]["observed"]["stock"]["remaining_stock"]==2 and value["qa"]["observed"]["stock"]["ledger_credit"]==42
            mark("order-fault-under-capacity-and-ledger-real-evidence")
            page.screenshot(path=str(out/"order-fault.png"),full_page=True)
            page.locator("#preset-normal").click();page.locator("#state.SUCCEEDED").wait_for(timeout=30000)
            assert page.locator("#qa").inner_text()=="PASS" and page.locator("#units").inner_text()=="3";capture("order_inventory_v1","normal","SUCCEEDED");mark("order-normal-real-pass")
            page.locator("#target").select_option("reservation_v1");page.locator("#config-panel > summary").click();page.locator("#mode").select_option("faulty")
            page.locator("#limit").fill("2");page.locator("#quantity").fill("3");page.locator("#submit").click();assert "请求数量" in page.locator("#notice").inner_text();mark("invalid-custom-quantity-no-new-post")
            assert len(post_ids)==4
            page.locator("#limit").fill("8");page.locator("#quantity").fill("3");page.locator("#name").fill("Custom reservation fault");page.locator("#submit").click()
            page.locator("#state.BLOCKED").wait_for(timeout=30000);assert page.locator("#units").inner_text()=="6";capture("reservation_v1","faulty","BLOCKED");mark("valid-custom-reservation-fault-real-block")
            page.locator("#refresh").click();page.locator("#history button").nth(3).wait_for();assert page.locator("#history button").count()==4
            mark("exact-four-unique-jobs")
            page.locator("#history button").nth(3).click();page.locator("#view-label").filter(has_text="历史记录").wait_for()
            assert rows[0]["run_id"] in page.locator("#run-id").inner_text();assert len(post_ids)==5;mark("history-selection-not-new-execution")
            page.set_viewport_size({"width":390,"height":844});page.wait_for_timeout(150)
            dims=page.evaluate("({width:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth})")
            assert dims["scroll"]<=dims["width"],dims;mark("390px-mobile-no-horizontal-overflow")
            page.screenshot(path=str(out/"mobile-history.png"),full_page=True)
            assert len({x["run_id"] for x in rows})==4 and not errors
            result={"action_count":len(actions),"actions":actions,"page_errors":errors,"mobile_dimensions":dims,"rows":rows,
                    "post_attempts":len(post_ids),"unique_post_ids":len(set(post_ids)),"lost_response_retry_same_id":post_ids[0]==post_ids[1]}
            (out/"browser-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8");print(json.dumps(result,ensure_ascii=False),flush=True)
            browser.close();browser=None
    except Exception as e:
        (out/"browser-failure.json").write_text(json.dumps({"actions":actions,"errors":errors,"type":type(e).__name__,"message":str(e)},ensure_ascii=False,indent=2),encoding="utf8")
        raise
    finally:
        if browser and browser.is_connected():browser.close()
        server.shutdown();server.server_close();server.jobs.close();thread.join(5)


if __name__=="__main__":main()
