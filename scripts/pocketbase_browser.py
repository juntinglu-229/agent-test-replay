"""Real Edge user checks for the recorded actual PocketBase comparison report."""
import argparse,json
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from pocketbase_report import serve
from pocketbase_evidence import verify
from pocketbase_regression import sha,write

def check(study,out,edge):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False);actions=[];errors=[];external=[];downloads=[]
    with serve(study) as (base,anchors),sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(edge),headless=True);page=browser.new_page(viewport={'width':1280,'height':800},accept_downloads=True);page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:external.append(r.url) if not r.url.startswith(base+'/') else None)
        try:
            page.goto(base,wait_until='networkidle');expect(page.locator('h1')).to_contain_text('One real regression');expect(page.locator('aside')).to_contain_text('Recorded local experiment');actions.append('desktop actual recorded-report clarity')
            cards={v:page.locator(f'.card[data-version="{v}"][data-case="escaped-literal-percent"]') for v in ('0.22.7','0.22.8')}
            expect(cards['0.22.7'].locator('.pill')).to_have_text('VIOLATION');expect(cards['0.22.7'].locator('.count')).to_have_text('1 / 3');expect(cards['0.22.7'].locator('.codes')).to_have_text('code%');actions.append('actual old 200 wrong projection')
            expect(cards['0.22.8'].locator('.pill')).to_have_text('PASSED');expect(cards['0.22.8'].locator('.count')).to_have_text('3 / 3');expect(cards['0.22.8'].locator('.codes')).to_have_text('before-code%, code%, pre-code%tail');actions.append('actual fixed 200 expected projection')
            expect(page.locator('.card')).to_have_count(10);expect(page.locator('.card.success')).to_have_count(9);expect(page.locator('.card.failure')).to_have_count(1);actions.append('all real preregistered control rows')
            for v,card in cards.items():
                card.locator('summary').click();expect(card.locator('details')).to_have_attribute('open','');expect(card.locator('details')).to_contain_text('ordered-codes|list' if v=='0.22.7' else 'Fingerprint: none');actions.append('actual persisted fingerprint '+v)
                with page.expect_download() as pending:card.locator('.download').click()
                a=anchors[(v,'escaped-literal-percent')];path=out/a['file'];pending.value.save_as(path);verify(path,v,a['case'],a['record_id'],a['sha256']);downloads.append({'version':v,'file':path.name,'sha256':sha(path.read_bytes()),'record_id':a['record_id']});actions.append('actual download and independent verify '+v)
            page.screenshot(path=str(out/'desktop.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844});
            if not page.evaluate('document.documentElement.scrollWidth<=innerWidth'):raise ValueError('mobile horizontal overflow')
            actions.append('mobile no horizontal overflow')
            detail=cards['0.22.7'].locator('summary');detail.focus();page.keyboard.press('Enter');expect(cards['0.22.7'].locator('details')).not_to_have_attribute('open','');actions.append('mobile keyboard details')
            page.screenshot(path=str(out/'mobile.png'),full_page=True)
        finally:browser.close()
    if errors or external:raise ValueError('browser had errors or external requests')
    report={'actions':actions,'downloads':downloads,'page_errors':errors,'external_requests':external};write(out/'browser-summary.json',report);return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--study',required=True,type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--edge',required=True,type=Path);a=p.parse_args();print(json.dumps(check(a.study,a.out,a.edge)))
