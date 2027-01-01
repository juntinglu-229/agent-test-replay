"""Real browser downloads for both targets/modes, independently verified offline."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
from agent_reliability_poc.registered_workbench import create_registered_server

VERIFIER=Path(__file__).resolve().parent/"verify_registered_export.py"


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--out",type=Path,required=True);ap.add_argument("--browser-executable",type=Path);a=ap.parse_args()
    out=a.out.resolve();out.mkdir(parents=True,exist_ok=False);downloads=out/"downloads";downloads.mkdir()
    from playwright.sync_api import sync_playwright
    server=create_registered_server(out/"queue-data",0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    actions=[];rows=[];errors=[];events=[];browser=None
    def mark(label):actions.append(label)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=str(a.browser_executable) if a.browser_executable else None,headless=True)
            page=browser.new_page(viewport={"width":1365,"height":900},accept_downloads=True)
            page.on("pageerror",lambda x:errors.append(str(x)));page.on("download",lambda item:events.append(item.suggested_filename))
            base=f"http://127.0.0.1:{server.server_port}";page.goto(base,wait_until="domcontentloaded")
            page.locator("#connection").filter(has_text="双目标服务在线").wait_for()
            assert page.locator("#export-area").is_hidden();mark("no-export-before-confirmed-run")
            def selected_job():
                rid=page.locator("#run-id").inner_text().removeprefix("Run ")
                history=page.request.get(base+"/api/jobs").json()["jobs"]
                for row in history:
                    value=page.request.get(base+"/api/jobs/"+row["id"]).json()
                    if value.get("run_id")==rid:return value
                raise AssertionError("selected real job not found")
            def external_anchors(job):
                meta=job["export"]
                return {"job":job["id"],"request-sha256":hashlib.sha256(job["request_id"].encode("ascii")).hexdigest(),
                        "run":job["run_id"],"config-sha256":job["scenario_sha256"],"result-sha256":meta["source_result_sha256"],"payload-sha256":meta["payload_sha256"]}
            def download_verify(job,label,keyboard=False):
                expected=external_anchors(job);assert page.locator("#download-evidence").is_visible()
                with page.expect_download(timeout=10000) as pending:
                    if keyboard:page.locator("#download-evidence").focus();page.keyboard.press("Enter")
                    else:page.locator("#download-evidence").click()
                dl=pending.value;assert dl.suggested_filename==job["export"]["filename"]
                file=downloads/(label+"-"+dl.suggested_filename);dl.save_as(str(file))
                raw=file.read_bytes();assert job["request_id"].encode("ascii") not in raw and b'"request_id":' not in raw
                cmd=[sys.executable,str(VERIFIER),str(file)]
                for k,v in expected.items():cmd.extend(("--expected-"+k,v))
                r=subprocess.run(cmd,capture_output=True,text=True,encoding="utf8",timeout=10);assert r.returncode==0,r.stderr
                verified=json.loads(r.stdout);assert verified["verified"] and verified["run_id"]==job["run_id"]
                page.locator("#verify-command > summary").click();text=page.locator("#verify-text").inner_text()
                for k,v in expected.items():assert "--expected-"+k+" "+v in text
                assert job["request_id"] not in text
                page.locator("#verify-command > summary").click()
                rows.append({"label":label,"job_id":job["id"],"run_id":job["run_id"],"target":job["scenario"]["target"],"mode":job["scenario"]["mode"],"qa":job["qa_status"],"verified":True,
                             "file":file.name,"file_sha256":hashlib.sha256(raw).hexdigest(),"anchors":expected})
                return raw
            cases=[("reservation_v1","normal"),("reservation_v1","faulty"),("order_inventory_v1","normal"),("order_inventory_v1","faulty")]
            for i,(target,mode) in enumerate(cases):
                page.locator("#target").select_option(target)
                if i==3:page.set_viewport_size({"width":390,"height":844})
                page.locator("#preset-"+mode).click();state="SUCCEEDED" if mode=="normal" else "BLOCKED"
                page.locator("#state."+state).wait_for(timeout=30000);job=selected_job()
                assert job["state"]==state and job["scenario"]["target"]==target and job["scenario"]["mode"]==mode
                assert not page.locator("#technical").evaluate("(e)=>e.open")
                download_verify(job,target+"-"+mode,keyboard=i==3)
                mark("verified-real-download-"+target+"-"+mode)
            dims=page.evaluate("({width:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth})");assert dims["scroll"]<=dims["width"]
            page.screenshot(path=str(out/"mobile-order-export.png"),full_page=True);mark("mobile-keyboard-download-no-overflow")
            page.set_viewport_size({"width":1365,"height":900})
            page.locator("#history button").nth(3).wait_for();page.locator("#history button").nth(3).click()
            page.locator("#view-label").filter(has_text="历史记录").wait_for();old=selected_job()
            assert old["run_id"]==rows[0]["run_id"]
            download_verify(old,"history");assert len(page.request.get(base+"/api/jobs").json()["jobs"])==4
            mark("history-download-explicit-no-new-run")
            other=page.request.get(base+"/api/jobs/"+rows[1]["job_id"]+"/export").body()
            # A valid but different old bundle must be refused by the selected UI binding.
            route_path="**/api/jobs/"+old["id"]+"/export"
            page.route(route_path,lambda route:route.fulfill(status=200,content_type="application/json",body=other))
            before=len(events);page.locator("#download-evidence").click();page.locator("#export-status").filter(has_text="下载已拒绝").wait_for()
            assert len(events)==before;page.unroute(route_path);mark("wrong-selected-export-refused-no-download")
            # Hold the selected A export while a newer history selection B resolves.
            held={}
            def delay(route):held["route"]=route
            page.route(route_path,delay);page.locator("#download-evidence").click()
            for _ in range(35):
                if "route" in held:break
                page.wait_for_timeout(30)
            assert "route" in held
            page.locator("#history button").nth(2).click();page.locator("#run-id").filter(has_text=rows[1]["run_id"]).wait_for()
            held["route"].continue_();page.wait_for_timeout(750);assert len(events)==before and rows[1]["run_id"] in page.locator("#run-id").inner_text()
            page.unroute(route_path);mark("late-export-cannot-download-after-selection-change")
            assert len(events)==5 and not errors
            result={"action_count":len(actions),"actions":actions,"page_errors":errors,"actual_download_count":len(events),
                    "distinct_actual_runs":4,"mobile_dimensions":dims,"rows":rows}
            (out/"download-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8");print(json.dumps(result,ensure_ascii=False))
            browser.close();browser=None
    except Exception as e:
        (out/"download-failure.json").write_text(json.dumps({"actions":actions,"error_type":type(e).__name__,"message":str(e),"page_errors":errors},ensure_ascii=False,indent=2),encoding="utf8")
        raise
    finally:
        if browser and browser.is_connected():browser.close()
        server.shutdown();server.server_close();server.jobs.close();thread.join(5)


if __name__=="__main__":main()
