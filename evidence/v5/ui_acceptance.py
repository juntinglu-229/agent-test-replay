import json
import os
from urllib.parse import urlsplit
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(os.environ.get("ATR_V5_BROWSER_OUT", str(ROOT / "artifacts" / "v5-browser"))).resolve()
BASE = os.environ.get("ATR_V5_BROWSER_URL", "http://127.0.0.1:8766").rstrip("/")
parsed = urlsplit(BASE)
if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
    raise ValueError("Browser verification requires a bare 127.0.0.1 HTTP URL and explicit port")
EVIDENCE.mkdir(parents=True, exist_ok=True)


def main():
    report = {"url": BASE, "checks": []}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True, args=["--disable-background-networking", "--disable-sync"])
        context = browser.new_context(viewport={"width": 1440, "height": 1200}, accept_downloads=True, service_workers="block")
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(BASE + "/") else route.abort())
        page = context.new_page()
        page.goto(BASE, wait_until="networkidle")
        page.locator("#target").select_option("http-reservation-faulty")
        with page.expect_response(re.compile(r"/api/sample/fault\?")):
            page.locator("#faultSample").click()
        assert "reserve-retry" in page.locator("#scenario").input_value()
        page.locator("#runAgent").click()
        expect(page.locator("#result")).to_contain_text("VIOLATION ·", timeout=5000)
        page.screenshot(path=str(EVIDENCE / "01-agent-fault-execute.png"), full_page=True)
        first_text = page.locator("#result").inner_text()
        match = re.search(r"VIOLATION · ([0-9a-f-]{36})", first_text)
        assert match, first_text
        first_run_id = match.group(1)
        assert ("tool_call_id=call-reserve-1" in first_text and "HTTP 503" in first_text
                and "HTTP 201" in first_text and '"reserved": 2' in first_text)
        report["checks"].append({"action": "execute_fault", "run_id": first_run_id,
                                 "status": "VIOLATION", "tool_call_id_repeated": True,
                                 "observed_http": [503, 201]})

        page.locator("#replay").click()
        expect(page.locator("#result")).to_contain_text("回放指纹：匹配", timeout=5000)
        replay_text = page.locator("#result").inner_text()
        replay_match = re.search(r"VIOLATION · ([0-9a-f-]{36})", replay_text)
        assert replay_match and replay_match.group(1) != first_run_id
        page.screenshot(path=str(EVIDENCE / "02-agent-fault-replay.png"), full_page=True)
        report["checks"].append({"action": "replay", "run_id": replay_match.group(1),
                                 "replay_matches": True, "new_run_id": True})

        page.locator("#shrink").click()
        expect(page.locator("#result")).to_contain_text("回放指纹：匹配", timeout=10000)
        expect(page.locator("#result")).to_contain_text("缩减前后 HTTP 差异：4 → 3 操作", timeout=10000)
        shrink_text = page.locator("#result").inner_text()
        assert "removed_calls" in shrink_text and "retained_calls" in shrink_text
        shrink_match = re.search(r"VIOLATION · ([0-9a-f-]{36})", shrink_text)
        assert shrink_match and shrink_match.group(1) not in {first_run_id, replay_match.group(1)}
        page.screenshot(path=str(EVIDENCE / "03-agent-fault-shrink.png"), full_page=True)
        report["checks"].append({"action": "shrink", "run_id": shrink_match.group(1),
                                 "before_operations": 4,
                                 "after_operations": 3, "replay_matches": True,
                                 "http_diff_visible": True})

        with page.expect_download() as download_info:
            page.locator("#export").click()
        download = download_info.value
        package_path = EVIDENCE / "replay-package.json"
        download.save_as(package_path)
        package = json.loads(package_path.read_text(encoding="utf-8"))
        assert package["package_version"] == 1 and package["expected_status"] == "VIOLATION"
        report["exported_package"] = str(package_path.name)

        page.locator("#target").select_option("http-reservation-normal")
        with page.expect_response(re.compile(r"/api/sample/normal\?")):
            page.locator("#normalSample").click()
        page.locator("#runAgent").click()
        expect(page.locator("#result")).to_contain_text("PASSED ·", timeout=5000)
        normal_text = page.locator("#result").inner_text()
        normal_match = re.search(r"PASSED · ([0-9a-f-]{36})", normal_text)
        assert (normal_match and "HTTP 503" in normal_text and "HTTP 200" in normal_text
                and '"reserved": 1' in normal_text)
        page.screenshot(path=str(EVIDENCE / "04-agent-normal-control.png"), full_page=True)
        report["checks"].append({"action": "normal_control", "run_id": normal_match.group(1),
                                 "status": "PASSED", "observed_http": [503, 200]})
        report["browser"] = "Microsoft Edge via isolated Playwright context"
        report["screenshots"] = ["01-agent-fault-execute.png", "02-agent-fault-replay.png",
                                 "03-agent-fault-shrink.png", "04-agent-normal-control.png"]
        browser.close()
    (EVIDENCE / "ui-acceptance.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
