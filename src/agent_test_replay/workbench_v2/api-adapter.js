const isObj = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const nonEmpty = v => typeof v === 'string' && v.trim() !== '';
const fpOf = v => nonEmpty(v) ? v : Array.isArray(v) && v.every(nonEmpty) ? v.slice() : null;
const fpKey = v => JSON.stringify(Array.isArray(v) ? v : [v]);

function normalizeRun(raw, baseline = null) {
  const src = isObj(raw) ? raw : {};
  const fp = fpOf(src.fingerprint);
  const baselineValue = isObj(baseline) ? baseline.fingerprint : baseline;
  const baselineFp = fpOf(baselineValue);
  const steps = Array.isArray(src.steps) ? src.steps : [];
  const events = steps.map(step => {
    const s = isObj(step) ? step : {};
    return {
      id: s.operation_id,
      kind: s.kind,
      status: s.outcome,
      payload: { result: s.result, error: s.error }
    };
  });
  const violations = Array.isArray(src.violations) ? src.violations.slice() : [];
  const shrinkKeys = ['original_length', 'reduced_length', 'attempt_count', 'exhausted', 'reduced_scenario'];
  const isShrink = shrinkKeys.some(k => Object.prototype.hasOwnProperty.call(src, k));
  const shrink = isShrink ? {
    before: src.original_length ?? null,
    after: src.reduced_length ?? null,
    attempts: src.attempt_count ?? null,
    exhausted: typeof src.exhausted === 'boolean' ? src.exhausted : null
  } : null;
  const hasBackendError = Boolean(src.error);
  let replay = typeof src.replay_matches === 'boolean' ? src.replay_matches : null;
  const sameFp=fp!==null&&baselineFp!==null ? fpKey(fp)===fpKey(baselineFp) : null;
  const comparableStatus=isObj(baseline)&&nonEmpty(baseline.status)&&nonEmpty(src.status);
  const expectedMatch=sameFp===null?null:comparableStatus?sameFp&&baseline.status===src.status:sameFp===false?false:null;
  const conflict=replay!==null&&expectedMatch!==null&&replay!==expectedMatch;
  if (conflict) replay = null;
  const okId = nonEmpty(src.run_id);
  const okStatus = nonEmpty(src.status);
  const missing = [];
  if (!okId) missing.push('run_id');
  if (!okStatus) missing.push('status');
  let error = null;
  if (hasBackendError) error = src.error;
  else if (missing.length) error = `missing ${missing.join(', ')}`;
  else if (conflict) error = 'replay_matches conflicts with fingerprint';
  return {
    run_id: okId ? src.run_id : null,
    status: okStatus ? src.status : null,
    fingerprint: fp,
    baseline_fingerprint: baselineFp,
    baseline_status: isObj(baseline) && nonEmpty(baseline.status) ? baseline.status : null,
    events,
    violations,
    shrink,
    replay_matches: replay,
    valid: !hasBackendError && missing.length === 0 && !conflict,
    error
  };
}

window.ReplayResponse={normalizeRun};
