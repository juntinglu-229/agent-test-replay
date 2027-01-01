const SAFE = /[<>&'\u2028\u2029]/g;
const ESC = { '<': '\\u003c', '>': '\\u003e', '&': '\\u0026', "'": '\\u0027', '\u2028': '\\u2028', '\u2029': '\\u2029' };
const text = v => { if (v == null) return ''; try { return typeof v === 'string' ? v : String(v); } catch (_) { return ''; } };
function safeSummary(payload) {
  let json = 'null';
  try {
    const seen = new WeakSet();
    const out = JSON.stringify(payload, (k, v) => {
      if (typeof v === 'bigint') return v.toString();
      if (v && typeof v === 'object') { if (seen.has(v)) return '[Circular]'; seen.add(v); }
      return v;
    });
    if (typeof out === 'string') json = out;
  } catch (_) {}
  return json.replace(SAFE, c => ESC[c]).slice(0, 100);
}
function buildView(run, filter = '') {
  const src = run && typeof run === 'object' ? run : {};
  const events = Array.isArray(src.events) ? src.events : [];
  const needle = text(filter).trim().toLowerCase(), rows = [];
  let okCount = 0, violationCount = 0;
  for (const raw of events) {
    const e = raw && typeof raw === 'object' ? raw : {};
    const id = text(e.id), kind = text(e.kind), status = text(e.status), st = status.toLowerCase();
    if (st === 'ok') okCount++; else if (st === 'violation' || st === 'error') violationCount++;
    if (needle && ![id.toLowerCase(), kind.toLowerCase(), st].some(s => s.includes(needle))) continue;
    rows.push({ id, kind, status, summary: safeSummary(e.payload) });
  }
  const fp = src.fingerprint, base = src.baseline_fingerprint;
  const fingerprintKey = v => typeof v==='string' && v.trim() ? JSON.stringify([v]) : Array.isArray(v) && v.every(x=>typeof x==='string'&&x.trim()) ? JSON.stringify(v) : null;
  const a=fingerprintKey(fp), b=fingerprintKey(base);
  const matchState = typeof src.replay_matches==='boolean' ? (src.replay_matches ? 'match' : 'mismatch') : a===null || b===null ? 'unknown' : (a===b ? 'match' : 'mismatch');
  return { total: events.length, okCount, violationCount, matchState, rows, empty: rows.length === 0, filterCount: rows.length };
}

window.ReplayVM={buildView};

