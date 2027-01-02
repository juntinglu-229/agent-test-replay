"""Read-only local report for actual verified PocketBase history; no target control."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit
from pocketbase_regression import CASES,PINS,canonical,sha
from pocketbase_evidence import verify,bound_packages
from pocketbase_decision import build as build_decision,BUNDLE_FILE,RECEIPT_FILE

def load(study):
    study=Path(study).resolve();index_path=study/'external-anchors.json';package_dir=study/'packages'
    if index_path.is_symlink() or package_dir.is_symlink() or (study/'replay.db').is_symlink() or (study/'summary.json').is_symlink():raise ValueError('unsafe report evidence location')
    index=json.loads(index_path.read_bytes())
    database={(p['version'],p['case']):(p,a) for p,a in bound_packages(study)}
    anchors=index['anchors'];expected={(v,c) for v in PINS for c in CASES}
    if type(anchors) is not list or len(anchors)!=len(expected):raise ValueError('incomplete fixed report anchors')
    rows={};payloads={};bound={}
    for a in anchors:
        v,c=a['version'],a['case'];key=(v,c)
        if key not in expected or key in rows or a['file']!=f'{v}-{c}.json':raise ValueError('unsafe/inconsistent report index')
        path=study/'packages'/a['file']
        if path.is_symlink() or path.resolve().parent!=(study/'packages').resolve():raise ValueError('unsafe package path')
        p=verify(path,v,c,a['record_id'],a['sha256']);dbp,dba=database[key]
        if canonical(p)!=canonical(dbp) or a!=dba:raise ValueError('report package does not match actual persisted run')
        rows[key]=p;payloads[key]=path.read_bytes();bound[key]=a
    return rows,payloads,bound

def render(rows,decision=None):
    h=escape
    handoff=''
    if decision is not None:
        old,new,controls,budget=decision['older'],decision['newer'],decision['controls'],decision['budget']
        handoff=f"""<section class="decision" aria-labelledby="decision-title"><h2 id="decision-title">Verified cross-release evidence · #4704</h2><p>Known historical regression reproduced; the pinned fix is observed in these recorded cases.</p><div class="decision-grid"><div class="decision-metric bad"><small>v{h(old['version'])} · {h(old['status'])}</small><strong>{old['actual']} / {old['expected']}</strong><span>escaped literal-percent query</span></div><div class="decision-metric good"><small>v{h(new['version'])} · {h(new['status'])}</small><strong>{new['actual']} / {new['expected']}</strong><span>same expected query</span></div><div class="decision-metric good"><small>Other control cases</small><strong>{controls['passed']} / {controls['total']}</strong><span>across both releases</span></div></div><p>{budget['primary_cases_each_release']} fixed cases per release · {budget['requests_per_package']} GET each · {budget['http_200_packages']} actual HTTP 200 packages · {budget['recorded_repeat_matched_packages']} recorded repeats matched when locally bound.</p><div class="decision-actions"><a id="decision-bundle" href="/decision/bundle">Download complete evidence JSON</a><a id="decision-receipt" href="/decision/receipt">Save independent receipt</a></div><p class="meta">Confirm and preserve the receipt separately through a trusted independent channel. Offline verification recomputes this fixed matrix; it cannot reconstruct the source DB/repeat values and is not a signature, new defect discovery or general release gate.</p></section>"""
    blocks=[]
    for case,(query,expected) in CASES.items():
        cards=[]
        for v in PINS:
            p=rows[(v,case)];o=p['observed'];good=o['status']=='PASSED';label='success' if good else 'failure';fp=' | '.join(o['fingerprint']) or 'none';codes=', '.join(o['codes']) or '(empty)'
            cards.append(f'''<article class="card {label}" data-version="{v}" data-case="{h(case)}"><div class="version">v{v} <span class="pill">{h(o['status'])}</span></div><strong class="count">{o['count']} / {p['expected_count']}</strong><div class="codes">{h(codes)}</div><p class="meta">Actual HTTP {h(o['http'])} &middot; 1 GET &middot; replay matched</p><details><summary>Verified result details</summary><p>Fingerprint: <code>{h(fp)}</code></p><p>Source record: <code>{h(p['record_id'])}</code></p><p>Replay record: <code>{h(p['repeat_record_id'])}</code></p><a class="download" href="/package/{v}/{h(case)}">Download verified evidence JSON</a></details></article>''')
        blocks.append(f'''<section class="case"><h2>{h(case)}</h2><code class="query">{h(query)}</code><p class="expected">Expected codes: {h(', '.join(expected) or '(empty)')}</p><div class="grid">{''.join(cards)}</div></section>''')
    return '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Replay | PocketBase real regression</title><style>
:root{font:15px/1.5 system-ui,sans-serif;color:#182c35;background:#edf2f2}*{box-sizing:border-box}body{margin:0}header{background:#133741;color:white;padding:30px 6vw}header h1{margin:0 0 8px;font-size:clamp(25px,5vw,42px);line-height:1.15}header p{max-width:820px;margin:0;color:#d1e2e3}main{max-width:1100px;margin:0 auto;padding:24px}aside,.decision{border:1px solid #c4d6d8;border-radius:12px;padding:18px;background:white;margin-bottom:22px}aside strong{font-size:18px}.decision h2{margin:0 0 8px;font-size:23px}.decision-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:14px 0}.decision-metric{padding:12px;border-radius:8px;background:#eef5f3;min-width:0}.decision-metric.bad{background:#f8eaea}.decision-metric strong,.decision-metric span,.decision-metric small{display:block;overflow-wrap:anywhere}.decision-metric strong{font-size:28px;color:#245b4e}.decision-metric.bad strong{color:#963942}.decision-actions{display:flex;flex-wrap:wrap;gap:10px}.decision-actions a{padding:10px 12px;border-radius:7px;background:#185b69;color:white;text-decoration:none;font-weight:650}.decision-actions a:focus-visible{outline:3px solid #cb8934;outline-offset:2px}.case{border-top:1px solid #cbd8db;padding:18px 0}.case h2{margin:0 0 6px;font-size:20px}.query{display:block;background:#dfe8e9;padding:8px 12px;border-radius:8px;overflow-wrap:anywhere}.expected{margin:8px 0;color:#40565c}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.card{border-radius:12px;background:white;padding:17px;border:1px solid #c3d4d6;min-width:0;box-shadow:0 2px 5px #213c3f0c}.card.failure{border-left:5px solid #b13e46}.card.success{border-left:5px solid #2d786b}.version{display:flex;justify-content:space-between;align-items:center;font-weight:650}.pill{font-size:12px;letter-spacing:.05em;padding:4px 9px;border-radius:99px;background:#d8e9e4;color:#1a5b49}.failure .pill{background:#f9dfe0;color:#8c2530}.count{font-size:30px;margin:8px 0;display:block}.codes,details code{overflow-wrap:anywhere}.meta{font-size:12px;color:#526e74}summary{cursor:pointer;font-weight:600}.download{display:inline-block;color:#135e71;padding:7px 0}footer{font-size:12px;color:#4c6c72;padding:10px 0 24px}@media(max-width:680px){main{padding:15px}.grid,.decision-grid{grid-template-columns:1fr}header{padding:24px 15px}.card{padding:13px}}
</style><header><h1>One real regression, two actual releases</h1><p>Agent Test Replay captures PocketBase issue #4704: an escaped percent search returned HTTP 200 but omitted expected records. This is a reproduced known historical regression, not a new discovery.</p></header><main><aside><strong>Recorded local experiment, not a live test endpoint.</strong><p>Same five synthetic records, five fixed queries per version, one GET per query, repeated once. Status-only sees all ten HTTP 200 responses; semantic checking flags the one old-version mismatch. No claim of generalized superiority.</p></aside>'''+handoff+''.join(blocks)+'''<footer>Upstream PocketBase v0.22.7 / v0.22.8, MIT. Evidence packages include fixed synthetic inputs, observed code projection and record binding; not signatures or raw database attestations. No credentials or runtime paths in this report.</footer></main></html>'''

@contextmanager
def serve(study):
    rows,payloads,anchors=load(study);bundle,receipt,decision=build_decision(rows,payloads,anchors);page=render(rows,decision).encode('utf8')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def host_ok(self):return self.headers.get_all('Host',[])==[f'127.0.0.1:{self.server.server_port}']
        def send(self,status,body,content='text/plain; charset=utf-8',filename=None):
            self.send_response(status);self.send_header('Content-Type',content);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            self.end_headers();self.wfile.write(body)
        def do_GET(self):
            if not self.host_ok():return self.send(403,b'local Host required')
            p=urlsplit(self.path)
            if p.query or p.fragment or p.scheme or p.netloc:return self.send(404,b'not found')
            if p.path=='/':return self.send(200,page,'text/html; charset=utf-8')
            if p.path=='/decision/bundle':return self.send(200,bundle,'application/json',BUNDLE_FILE)
            if p.path=='/decision/receipt':return self.send(200,receipt,'application/json',RECEIPT_FILE)
            parts=p.path.split('/')
            if len(parts)==4 and parts[1]=='package' and (parts[2],parts[3]) in payloads:
                v,c=parts[2:];return self.send(200,payloads[(v,c)],'application/json',anchors[(v,c)]['file'])
            return self.send(404,b'not found')
        def do_POST(self):
            self.close_connection=True;return self.send(405,b'read-only report')
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}',anchors
    finally:server.shutdown();server.server_close();thread.join(timeout=3)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--study',type=Path,required=True);a=p.parse_args()
    with serve(a.study) as (base,_):
        print(base,flush=True)
        try:threading.Event().wait()
        except KeyboardInterrupt:pass
