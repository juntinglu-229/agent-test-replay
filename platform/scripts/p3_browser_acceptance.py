"""Real Microsoft Edge interaction against the local P3 workbench."""
from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path

from agent_reliability_poc.p3_workbench import create_server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--browser-executable", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    browser_path = args.browser_executable
    if browser_path and not browser_path.is_file():
        raise FileNotFoundError("browser executable not found")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is not available in this Python environment") from exc
    server = create_server(out / "queue-data", 0)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    actions = []
    page_errors = []
    browser = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(browser_path) if browser_path else None, headless=True, args=["--disable-background-networking"])
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(f"http://127.0.0.1:{server.server_port}/") else route.abort())
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                actions.append("load-real-workbench-page")
                assert page.locator("#connection").inner_text() == "● 本机受控合成服务"
                actions.append("confirm-local-health-status")
                page.locator("#name").fill("P3 normal boundary")
                actions.append("fill-normal-case-name")
                page.locator("#mode").select_option("normal")
                actions.append("select-normal-mode")
                page.locator("#capacity").fill("2")
                actions.append("set-normal-capacity")
                page.locator("#quantity").fill("2")
                actions.append("set-normal-quantity")
                page.get_by_role("button", name="验证配置并运行 →").click()
                actions.append("submit-normal-config")
                page.locator("#state.SUCCEEDED").wait_for(timeout=30000)
                actions.append("observe-normal-terminal-result")
                assert "配置 SHA-256：" in page.locator("#hash").inner_text()
                assert "占用数量 2" in page.locator("#message").inner_text()
                page.locator("#evidence-button").click()
                page.locator("#evidence").filter(has_text="actual_run_evidence").wait_for()
                actions.append("open-and-read-normal-current-run-evidence")
                page.screenshot(path=str(out / "normal-run.png"), full_page=True)

                normal_evidence = json.loads(page.locator("#evidence").inner_text())
                normal_job_id = normal_evidence["run_id"]
                normal_hash = normal_evidence["scenario_sha256"]
                page.locator("#new-run").click()
                actions.append("request-independent-run")
                page.locator("#name").fill("P3 duplicate below capacity")
                actions.append("fill-fault-case-name")
                page.locator("#mode").select_option("faulty")
                actions.append("select-fault-injection")
                page.locator("#capacity").fill("8")
                actions.append("set-fault-capacity")
                page.locator("#quantity").fill("3")
                actions.append("set-fault-quantity")
                page.get_by_role("button", name="验证配置并运行 →").click()
                actions.append("submit-fault-config")
                page.locator("#state.BLOCKED").wait_for(timeout=30000)
                actions.append("observe-fault-blocked-result")
                page.locator("#failure").filter(has_text="retry-idempotency-violation").wait_for()
                assert "reserved=6 / capacity=8" in page.locator("#failure").inner_text()
                page.locator("#evidence-button").click()
                page.locator("#evidence").filter(has_text="retry-idempotency-violation").wait_for()
                actions.append("open-and-read-fault-evidence")
                fault_evidence = json.loads(page.locator("#evidence").inner_text())
                page.screenshot(path=str(out / "faulty-run.png"), full_page=True)
                page.locator("#refresh").click()
                actions.append("refresh-real-run-history")
                assert page.locator("#history button").count() == 2
                page.locator("#history button").nth(1).click()
                page.locator("#title").filter(has_text="P3 normal boundary").wait_for()
                actions.append("select-earlier-run-from-history")
                page.locator("#evidence-button").click()
                page.locator("#evidence").filter(has_text="retry_is_idempotent").wait_for()
                actions.append("reopen-selected-run-evidence")
                page.screenshot(path=str(out / "history-selection.png"), full_page=True)
                selected_evidence = json.loads(page.locator("#evidence").inner_text())
                assert selected_evidence["run_id"] == normal_job_id
                assert selected_evidence["scenario_sha256"] == normal_hash
                assert fault_evidence["run_id"] != normal_job_id
                assert fault_evidence["scenario_sha256"] != normal_hash
                assert not page_errors, f"browser page errors: {page_errors}"
                result = {"contract_version": "p3-edge-acceptance-v1", "url": f"http://127.0.0.1:{server.server_port}/",
                          "browser": "Chromium-compatible developer browser", "browser_actions": len(actions), "actions": actions,
                          "page_errors": page_errors, "normal_run_id": normal_job_id,
                          "normal_scenario_sha256": normal_hash,
                          "faulty_run_id": fault_evidence["run_id"],
                          "faulty_scenario_sha256": fault_evidence["scenario_sha256"],
                          "normal_state": "SUCCEEDED", "fault_state": "BLOCKED",
                          "fault_invariant_fingerprint": fault_evidence["qa"]["checks"]["actual_run_evidence"].get("fingerprint", [])}
                (out / "browser-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(json.dumps(result, ensure_ascii=False))
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        server.jobs.close()
        server_thread.join(timeout=5)


if __name__ == "__main__":
    main()
