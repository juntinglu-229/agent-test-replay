'use strict';
const $ = id => document.getElementById(id);
const terminal = new Set(['SUCCEEDED','BLOCKED','ERROR','INTERRUPTED','PASSED','VIOLATION','INDETERMINATE']);
const labels = {QUEUED:'排队中',RUNNING:'执行中',SUCCEEDED:'执行完成',BLOCKED:'已阻断',ERROR:'执行错误',INTERRUPTED:'已中断',PASSED:'校验通过',VIOLATION:'契约不满足',INDETERMINATE:'无可靠响应'};
let catalog=[], target=null, preset=null, selected=null, epoch=0, pending=null, historyEpoch=0, busy=false;
let prepareEpoch=0, prepareOffer=null, preparation=null;
function el(tag,text,cls){const x=document.createElement(tag); if(text!==undefined)x.textContent=text; if(cls)x.className=cls; return x;}
function show(id,yes){$(id).hidden=!yes;}
function alert(msg=''){ $('alert').textContent=msg;show('alert',!!msg); }
function button(text,cls,onClick){let x=el('button',text,cls);x.type='button';x.addEventListener('click',onClick);return x;}
function fmt(v){return v===null?'无':v===undefined?'未返回':typeof v==='string'?v:JSON.stringify(v);}
function stateClass(s){return Object.hasOwn(labels,s)?s:'';}
function status(s){$('status').className='status '+stateClass(s);$('status').textContent=labels[s]||'未知状态';}
function resetView(text='当前运行'){selected=null;$('view-label').textContent=text;show('empty',true);show('result',false);$('status').className='status';$('status').textContent='尚未开始';$('download-message').textContent='';$('technical').open=false;show('result-actions',false);show('triage-find',false);clearPrepareOffer();triageMessage();}
function check(v){if(!v||!['registered','policy'].includes(v.kind)||!/^[a-f0-9]{32}$/.test(v.id)||!/^[a-f0-9]{32}$/.test(v.request_id)||typeof v.target!=='string'||typeof v.preset!=='string'||!Object.hasOwn(labels,v.state))throw Error('响应缺少有效身份');return v;}
function bindMatch(v,expect){check(v);if(Object.entries(expect).some(([k,val])=>k==='config'?(!v.config||Object.keys(v.config).length!==Object.keys(val).length||Object.keys(val).some(x=>v.config[x]!==val[x])):v[k]!==val))throw Error('响应身份与当前任务不一致');return v;}
function sleep(ms){return new Promise(r=>setTimeout(r,ms));}
async function req(path,data){let init={cache:'no-store'};if(data!==undefined)Object.assign(init,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const r=await fetch(path,init);if(!r.ok)throw Error('本地请求失败（HTTP '+r.status+'）');return r.json();}
function path(v){return '/api/runs/'+v.kind+'/'+v.id;}
function refreshControls(){$('run').disabled=busy||!!pending||!target||!target.available||!preset;show('retry',!!pending&&!busy);$('retry').disabled=busy;renderPreparation();}
function setTarget(t){invalidatePreparation();epoch++;pending=null;busy=false;target=t;preset=t?.presets[0]||null;alert();resetView();renderTargets();renderPresets();refreshControls();}
function renderTargets(){const root=$('targets');root.replaceChildren();for(const t of catalog){const b=button('','target',()=>setTarget(t));b.disabled=!t.available;b.setAttribute('aria-pressed',String(t===target));b.append(el('span',t.tag+(t.available?'':' · 未连接'),'target-type'),el('strong',t.title),el('small',t.description));root.append(b);}}
function renderPresets(){const root=$('presets');root.replaceChildren();$('target-tag').textContent=target?target.tag:'';$('target-description').textContent=target?target.description:'请选择可用目标';show('advanced',target?.kind==='registered');for(const p of target?.presets||[]){const b=button('','preset',()=>{invalidatePreparation();epoch++;pending=null;busy=false;preset=p;resetView();alert();renderPresets();refreshControls();});b.setAttribute('aria-pressed',String(p===preset));const content=el('span');content.append(el('strong',p.title),el('small',p.description));b.append(content,el('span',p.tag,'tag'));root.append(b);}}
function verifier(v){const e=v.export;if(!e)return null;if(v.kind==='registered'){const a=e.anchors;return 'python platform/scripts/verify_registered_export.py '+e.filename+' --expected-job '+e.job_id+' --expected-request-sha256 '+a.request_id_sha256+' --expected-run '+e.run_id+' --expected-config-sha256 '+e.config_sha256+' --expected-result-sha256 '+a.source_result_sha256+' --expected-payload-sha256 '+a.payload_sha256;}return 'python scripts/verify_policy_export.py '+e.filename+' --case '+e.case+' --expected-record-id '+e.record_id+' --expected-sha256 '+e.sha256+' --expected-status '+e.expected_status+' --expected-fingerprint-json '+JSON.stringify(JSON.stringify(e.fingerprint))+(e.wrong?' --wrong-checker-control':'');}
function render(v,historical=false){selected=check(v);status(v.state);$('view-label').textContent=historical?'历史记录 · 查看，不会重新执行':'当前运行';show('empty',false);show('result',true);$('result-title').textContent=v.title;$('result-summary').textContent=v.summary;$('download-message').textContent='';const chips=$('result-chips');chips.replaceChildren(el('span',v.tag,'tag'));if(v.qa)chips.append(el('span','独立 QA: '+v.qa,'tag'));if(typeof v.expectation_met==='boolean')chips.append(el('span',v.expectation_met?'预设故障期望符合':'预设故障期望不符合','tag'));if(v.parent_id)chips.append(el('span','新独立重放','tag'));if(typeof v.replay_matched==='boolean')chips.append(el('span',v.replay_matched?'重放与前次一致':'重放与前次不同','tag'));
 const comparisons=$('comparison');comparisons.replaceChildren();for(const r of v.comparison||[]){const tr=el('tr');tr.append(el('td',r.label),el('td',fmt(r.expected)),el('td',r.present?fmt(r.actual):'未取得',r.match?'match':'mismatch'));comparisons.append(tr);}show('compare',comparisons.children.length>0);
 $('fingerprint').textContent=v.fingerprint?.length?'故障指纹：'+v.fingerprint.join(' · '):'';show('fingerprint',!!v.fingerprint?.length);
 const timeline=$('timeline');timeline.replaceChildren();for(const t of v.timeline||[]){const li=el('div',undefined,'event');li.append(el('b',t.title),el('span',t.status+' · '+t.detail));timeline.append(li);}
 $('technical-json').textContent=JSON.stringify({id:v.id,request_id:v.request_id,run_id:v.run_id,record_id:v.record_id,config:v.config,export:v.export,verify:verifier(v)},null,2);
 show('technical',!!v.timeline?.length||!!v.export);const actionable=terminal.has(v.state)&&!!v.export;show('result-actions',actionable);show('replay',actionable);show('export',actionable);show('triage-find',triageEvidence(v,'faulty'));clearPrepareOffer();triageMessage();$('triage-find').disabled=false;$('export').disabled=false;$('replay').disabled=false;
}
async function poll(v,k,historical=false){let expected={kind:v.kind,id:v.id,request_id:v.request_id,target:v.target,preset:v.preset};if(v.kind==='registered')expected.config=v.config;for(let n=0;n<240&&!terminal.has(v.state);n++){await sleep(650);if(k!==epoch)return;v=bindMatch(await req(path(v)),expected);if(k!==epoch)return;render(v,historical);}if(k===epoch&&!terminal.has(v.state))alert('任务仍在运行；请通过运行历史刷新查看。');}
function nonce(){return crypto.randomUUID().replaceAll('-','');}
async function sendPending(){if(!pending||busy)return;const save=pending,k=++epoch;busy=true;resetView(save.path.endsWith('replay')?'当前独立重放':'当前运行');alert();refreshControls();try{let v=bindMatch(await req(save.path,save.data),save.expect);if(k!==epoch)return;pending=null;render(v);await poll(v,k);if(k===epoch)await loadHistory();}catch(e){if(k===epoch)alert(e.message+(pending?'。可用同一身份重试，不会重复运行。':'。已取得提交确认，请刷新运行历史查看真实状态。'));}finally{if(k===epoch){busy=false;refreshControls();}}}
$('run').addEventListener('click',()=>{if(busy||pending||!target||!preset)return;const data={request_id:nonce(),target:target.id,preset:preset.id};if(target.kind==='registered'){data.limit=Number($('limit').value);data.quantity=Number($('quantity').value);if(!Number.isInteger(data.limit)||!Number.isInteger(data.quantity)||data.quantity<1||data.limit>8||data.quantity>data.limit){alert('请输入 1–8 范围内且不超过容量的请求数量。');return;}}if(preparation){if(preparationMatches(target,preset,data.limit,data.quantity)){preparation.phase='submitted';renderPreparation();}else invalidatePreparation();}else clearPrepareOffer();const expect={request_id:data.request_id,kind:target.kind,target:data.target,preset:data.preset};if(target.kind==='registered')expect.config={schema_version:1,target:data.target,name:target.title+(data.preset==='normal'?' · 正常':' · 故障注入'),mode:data.preset,limit:data.limit,quantity:data.quantity};pending={path:'/api/run',data,expect};sendPending();});
$('retry').addEventListener('click',sendPending);
$('replay').addEventListener('click',()=>{if(busy||pending||!selected?.export)return;invalidatePreparation();const v=selected,data={request_id:nonce(),kind:v.kind,id:v.id};pending={path:'/api/replay',data,expect:{request_id:data.request_id,kind:v.kind,target:v.target,preset:v.preset,parent_id:v.id,...(v.kind==='registered'?{config:v.config}:{})}};sendPending();});
$('export').addEventListener('click',async()=>{const v=selected,k=epoch;if(!v?.export)return;$('export').disabled=true;try{const r=await fetch(path(v)+'/export',{cache:'no-store'});if(!r.ok)throw Error('绑定证据不可用');const bytes=await r.arrayBuffer();const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');if(k!==epoch||selected?.id!==v.id)return;if(digest!==v.export.sha256)throw Error('证据 SHA256 不匹配');const a=el('a');a.href=URL.createObjectURL(new Blob([bytes],{type:'application/json'}));a.download=v.export.filename;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000);$('download-message').textContent='已下载绑定证据；可展开高级证据获得离线核验命令。';}catch(e){if(k===epoch)$('download-message').textContent=e.message;}finally{if(k===epoch&&selected?.id===v.id)$('export').disabled=false;}});
async function pickHistory(v){invalidatePreparation();const k=++epoch;pending=null;busy=false;resetView('正在读取选中历史记录');refreshControls();try{const r=bindMatch(await req(path(v)),{id:v.id,kind:v.kind,request_id:v.request_id,target:v.target,preset:v.preset,...(v.kind==='registered'?{config:v.config}:{})});if(k!==epoch)return;render(r,true);await poll(r,k,true);}catch(e){if(k===epoch)alert(e.message);}}
async function loadStudy(){try{const x=await req('/api/study');const root=$('study');root.replaceChildren(el('h2','真实开源回归 · PocketBase'),el('p','已验证的历史对照报告，不会启动或测试新的应用。','subtext'));const cases=x.cases.filter(r=>r.case==='escaped-literal-percent');for(const r of cases)root.append(el('p','v'+r.version+' · HTTP '+r.http+' · '+r.count+'/'+r.expected+' · '+r.status));const a=el('a','打开真实报告与绑定证据');a.href='/study';a.className='secondary';root.append(a);show('study',true);show('study-link',true);}catch(e){show('study',false);show('study-link',false);}}
async function loadHistory(){const h=++historyEpoch;try{const r=await req('/api/history');if(h!==historyEpoch)return;const root=$('history-list');root.replaceChildren();pairHistory(r.runs||[]);if(!r.runs?.length){root.append(el('p','暂无运行记录','fine'));return;}for(const v of r.runs){check(v);const b=button('','historyrow',()=>pickHistory(v));const name=el('span');name.append(el('strong',v.title),el('small',new Date(v.created*1000).toLocaleString('zh-CN')+' · '+v.id.slice(0,10)));b.append(name,el('span',labels[v.state],'status '+stateClass(v.state)));root.append(b);}}catch(e){if(h===historyEpoch)$('history-list').textContent='历史读取失败：'+e.message;}}
$('refresh-history').addEventListener('click',loadHistory);
(async()=>{try{const c=await req('/api/catalog');if(c.schema!=='qa-console-product-v1'||!Array.isArray(c.targets))throw Error('未知服务契约');catalog=c.targets;$('connection').textContent='本地引擎已连接';setTarget(catalog.find(t=>t.available)||null);await loadHistory();if(c.study_available)await loadStudy();}catch(e){$('connection').textContent='本地引擎未连接';alert(e.message);}})();

/* Read-only paired comparison; selection and async response epochs are independent of current-run state. */
let pairRows=new Map(),pairEpoch=0,pairReceipt=null,pairBusy=false;
const pairError={same_run:'请选择两个不同的已完成运行。',different_target:'只能比较同一个目标。请选择相同业务。',different_condition:'测试条件不同。容量、数量或固定政策案例必须一致。',unavailable:'至少一份独立证据不可用或尚未完成，请刷新历史并重选。',unsupported_projection:'目标返回了不支持的字段投影；不生成可能误导的对照。',policy_projection_mismatch:'政策投影与已绑定原证据不一致，请重新运行后选择。',invalid_evidence:'证据无法独立核验，已拒绝生成对照。',invalid_selection:'运行身份无效，重新选择。'};
function pairMessage(msg=''){ $('pair-alert').textContent=msg;show('pair-alert',!!msg); }
function pairReset(){pairEpoch++;pairReceipt=null;pairBusy=false;show('pair-empty',true);$('pair-empty').textContent='先完成两次可验证运行；对照不会重新执行或影响当前结果。';show('pair-result',false);$('pair-export').disabled=true;$('pair-download-status').textContent='';$('pair-technical').open=false;show('pair-anchor-export',false);show('pair-repro-link',false);$('pair-handoff-note').textContent='';$('pair-guide-status').textContent='';show('pair-guide-status',false);}
function pairKey(v){return v.kind+':'+v.id;}
function pairIdentity(v){return v.kind==='registered'?v.export.job_id:v.export.record_id;}
function pairSelected(){return [pairRows.get($('pair-left').value),pairRows.get($('pair-right').value)];}
function pairValidate(a,b){if(!a||!b)return '';if(a.kind!==b.kind||a.target!==b.target)return pairError.different_target;if(a.id===b.id)return pairError.same_run;if(a.kind==='registered'&&(a.config.limit!==b.config.limit||a.config.quantity!==b.config.quantity||a.config.schema_version!==b.config.schema_version))return pairError.different_condition;if(a.kind==='policy'&&a.preset!==b.preset)return pairError.different_condition;return '';}
function pairControls(){const [a,b]=pairSelected(),error=pairValidate(a,b);$('pair-run').disabled=pairBusy||!a||!b||!!error;if(error)pairMessage(error);}
function pairHistory(runs){
 const old=pairSelected().map(v=>v?pairKey(v)+':'+v.export.sha256:'');const keys=[$('pair-left').value,$('pair-right').value];
 pairRows=new Map(runs.filter(v=>v.export&&terminal.has(v.state)).map(v=>[pairKey(v),v]));
 for(const [i,id] of ['pair-left','pair-right'].entries()){const x=$(id);const first=el('option',i===0?'选择参考运行':'选择候选运行');first.value='';x.replaceChildren(first);for(const [key,v] of pairRows){const o=el('option',v.title+' · '+(labels[v.state]||v.state)+(v.kind==='registered'?' · '+v.config.limit+'/'+v.config.quantity:'')+' · '+v.id.slice(0,8));o.value=key;x.append(o);}x.value=pairRows.has(keys[i])?keys[i]:'';}
 const next=pairSelected().map(v=>v?pairKey(v)+':'+v.export.sha256:'');if(old.some((v,i)=>v!==next[i])){pairReset();pairMessage();}pairControls();
}
for(const id of ['pair-left','pair-right'])$(id).addEventListener('change',()=>{invalidatePreparation();pairReset();pairMessage();pairControls();});
function pairPath(a,b){return '/api/compare/'+a.kind+'/'+a.id+'/'+b.id;}
/* Guided triage selects already-recorded local evidence only, never submits a task. */
function triageMessage(msg=''){$('triage-message').textContent=msg;show('triage-message',!!msg);}
function clearPrepareOffer(){prepareOffer=null;show('triage-prepare',false);}
function invalidatePreparation(){const hadOffer=!!prepareOffer;prepareEpoch++;clearPrepareOffer();preparation=null;renderPreparation();if(hadOffer)triageMessage('设置或选择已更改，原准备提示已失效；请重新查找。');}
function preparationMatches(t,p,limit,quantity){const c=preparation?.fault?.config;return !!c&&t?.kind==='registered'&&t.id===c.target&&p?.id==='normal'&&limit===c.limit&&quantity===c.quantity;}
function renderPreparation(){const value=preparation;show('prepare-note',!!value);show('prepare-return',!!value);$('prepare-return').disabled=busy||!!pending;$('triage-prepare').disabled=busy||!!pending;if(!value){$('prepare-note').textContent='';return;}
 const f=value.fault,c=f.config;const id=f.id.slice(0,10);$('prepare-note').textContent=(value.phase==='submitted'?'已由你明确发起此正常运行，实际提交与结果见右侧。':'已准备正常运行，尚未执行。请核对参数后另点开始真实测试。')+' 容量 '+c.limit+' / 数量 '+c.quantity+'；原故障 '+id+'… 可只读返回。';
}
for(const id of ['limit','quantity'])for(const event of ['input','change'])$(id).addEventListener(event,invalidatePreparation);
$('prepare-return').addEventListener('click',()=>{if(!preparation||busy||pending)return;const f=preparation.fault;pickHistory(f);});
$('triage-prepare').addEventListener('click',()=>{
 const o=prepareOffer;if(!o||busy||pending||o.epoch!==epoch||o.pairEpoch!==pairEpoch||o.prepareEpoch!==prepareEpoch||!triageSameRecord(o.fault,selected)){clearPrepareOffer();return;}
 const t=catalog.find(x=>x.kind==='registered'&&x.id===o.fault.target&&x.available===true),normal=t?.presets.find(x=>x.id==='normal');if(!t||!normal){clearPrepareOffer();triageMessage('当前正常场景不可用；没有准备或运行。');return;}
 const f=o.fault,c=f.config;setTarget(t);preset=normal;renderPresets();$('limit').value=String(c.limit);$('quantity').value=String(c.quantity);$('advanced').open=true;
 preparation={fault:f,phase:'prepared'};refreshControls();$('run').scrollIntoView({block:'center'});$('run').focus({preventScroll:true});
});
function triageEvidence(v,mode){
 const c=v?.config,e=v?.export,hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x),id=x=>typeof x==='string'&&/^[a-f0-9]{32}$/.test(x);
 if(v?.kind!=='registered'||!id(v.id)||!id(v.request_id)||!['reservation_v1','order_inventory_v1'].includes(v.target)||v.preset!==mode||!Number.isFinite(v.created)||!c||Object.keys(c).sort().join(',')!=='limit,mode,name,quantity,schema_version,target'||c.schema_version!==1||c.target!==v.target||c.mode!==mode||typeof c.name!=='string'||!Number.isInteger(c.limit)||!Number.isInteger(c.quantity)||c.quantity<1||c.quantity>c.limit||c.limit>8||!e||e.job_id!==v.id||typeof v.run_id!=='string'||!v.run_id||e.run_id!==v.run_id||!hex(e.sha256)||!hex(e.config_sha256)||!e.anchors||!['request_id_sha256','source_result_sha256','payload_sha256'].every(k=>hex(e.anchors[k]))||!Array.isArray(v.fingerprint))return false;
 return mode==='normal'?v.state==='SUCCEEDED'&&v.qa==='PASS'&&v.fingerprint.length===0:v.state==='BLOCKED'&&v.qa==='FAIL'&&v.fingerprint.length>0&&v.fingerprint.every(x=>typeof x==='string'&&x.length>0);
}
function triageSameRecord(a,b){return triageEvidence(a,'faulty')&&triageEvidence(b,'faulty')&&a.id===b.id&&a.request_id===b.request_id&&a.run_id===b.run_id&&a.export.sha256===b.export.sha256&&a.export.config_sha256===b.export.config_sha256&&a.created===b.created&&a.fingerprint.length===b.fingerprint.length&&a.fingerprint.every((x,i)=>x===b.fingerprint[i])&&['request_id_sha256','source_result_sha256','payload_sha256'].every(k=>a.export.anchors[k]===b.export.anchors[k])&&Object.keys(a.config).every(k=>a.config[k]===b.config[k]);}
function triageNormal(a,b){return triageEvidence(a,'normal')&&a.id!==b.id&&a.target===b.target&&a.config.schema_version===b.config.schema_version&&a.config.limit===b.config.limit&&a.config.quantity===b.config.quantity;}
$('triage-find').addEventListener('click',async()=>{
 const v=selected,k=epoch,p=pairEpoch,z=prepareEpoch;if(!triageEvidence(v,'faulty')||$('triage-find').disabled)return;clearPrepareOffer();
 if(pairBusy){triageMessage('当前正在生成对照，请完成后重试。');return;}
 $('triage-find').disabled=true;triageMessage('正在查找同条件的已核验正常运行；不会创建任务。');
 try{
  const r=await req('/api/history');if(k!==epoch||!triageSameRecord(v,selected))return;
  if(p!==pairEpoch||pairBusy){triageMessage('其他对照选择已更改，未覆盖；可重新查找。');return;}if(z!==prepareEpoch){triageMessage('设置已更改，未准备正常运行；可重新查找。');return;}
  if(!Array.isArray(r.runs)||r.runs.length>60)throw Error('无法读取可靠运行历史，请稍后重试。');const runs=r.runs;runs.forEach(check);if(new Set(runs.map(pairKey)).size!==runs.length)throw Error('运行历史含重复身份，无法可靠选择对照。');
  const found=runs.filter(x=>x.kind==='registered'&&x.id===v.id);if(found.length!==1||!triageSameRecord(v,found[0]))throw Error('所选故障不在当前可核验历史中；请刷新历史或重新明确执行。');
  const normals=runs.filter(x=>triageNormal(x,v)).sort((a,b)=>b.created-a.created||a.id.localeCompare(b.id));
  const condition='容量 '+v.config.limit+' / 数量 '+v.config.quantity;
  if(!normals.length){const label=catalog.find(t=>t.id===v.target)?.title||v.target;triageMessage('最近历史没有同条件已通过 QA 的正常运行。可准备「'+label+'」、'+condition+'，核对后另点开始真实测试；本次未创建任务。');prepareOffer={fault:v,epoch:k,pairEpoch:p,prepareEpoch:z};show('triage-prepare',true);return;}
  pairHistory(runs);pairReset();
  $('pair-left').value=pairKey(normals[0]);$('pair-right').value=pairKey(found[0]);const [a,b]=pairSelected();if(!a||!b||!triageNormal(a,b)||!triageSameRecord(v,b)||pairValidate(a,b))throw Error('对照选择已变化，请重试。');
  pairMessage();pairControls();$('pair-guide-status').textContent='找到 '+normals.length+' 条同条件正常运行（'+condition+'），已选择最新已通过独立 QA 的正常 A；B 为所选故障。请核对后生成只读对照，或手动修改选择。';show('pair-guide-status',true);$('pair-empty').textContent='已预选两次已记录运行。核对 A/B 后点击生成对照；不会重新执行。';
  triageMessage('已为所选故障预选同条件正常对照；请核对并生成，不会重新运行。');$('pair-compare').scrollIntoView({block:'start'});$('pair-run').focus({preventScroll:true});
 }catch(e){if(k===epoch&&triageSameRecord(v,selected))triageMessage(e.message);}
 finally{if(k===epoch&&triageSameRecord(v,selected))$('triage-find').disabled=false;}
});
function pairVerifyPreview(r,a,b){
 const q=r?.receipt,c=r?.comparison,s=r?.selection;const hex=v=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
 if(!q||!c||!s||s.kind!==a.kind||s.left!==a.id||s.right!==b.id||q.schema!=='qa-console-paired-evidence-v1'||!hex(q.sha256)||!hex(q.left_anchor_sha256)||!hex(q.right_anchor_sha256)||q.left_record_id!==pairIdentity(a)||q.right_record_id!==pairIdentity(b)||q.left_package_sha256!==a.export.sha256||q.right_package_sha256!==b.export.sha256||c.left.record_id!==q.left_record_id||c.right.record_id!==q.right_record_id||c.target!==a.target||c.kind!==a.kind)throw Error('对照身份与选定的两份证据不一致。');
 const mode=a.kind==='registered'&&a.preset!==b.preset?'controlled_fault_contrast':'same_conditions';
 const condition=a.kind==='registered'?{schema_version:a.config.schema_version,target:a.target,limit:a.config.limit,quantity:a.config.quantity}:{preset:a.preset};if(c.mode!==mode||!c.condition||Object.keys(c.condition).length!==Object.keys(condition).length||Object.keys(condition).some(k=>c.condition[k]!==condition[k])||c.left.mode!==a.preset||c.right.mode!==b.preset||c.left.state!==a.state||c.right.state!==b.state||!Array.isArray(c.fields)||!c.fingerprints)throw Error('对照条件与选定运行不一致。');return r;
}
function pairMode(v){return v==='normal'?'正常控制':v==='faulty'?'故意故障注入':v==='checker-negative'?'故意错误检查器':({'historical-amount':'2025 历史金额','historical-procedure':'2026 历史办理流程','missing-year':'缺少购买年份','conflicting-years':'年份冲突','current-unknown':'2027 资格未知'}[v]||v);}
function pairFieldValue(v,present,match){return !present?'— 无可靠观测':(match?'✓ ':'! ')+fmt(v);}
const anchorSchema='qa-independent-anchor-receipt-v1';
const anchorKeys=['pair_sha256','left_anchor_sha256','right_anchor_sha256'];
function anchorReceipt(q){return {schema:anchorSchema,pair_sha256:q.sha256,left_anchor_sha256:q.left_anchor_sha256,right_anchor_sha256:q.right_anchor_sha256};}
function handoffEligible(c){
 const a=c?.left,b=c?.right,t=c?.condition?.target,qty=c?.condition?.quantity,limit=c?.condition?.limit;
 if(c?.kind!=='registered'||c.mode!=='controlled_fault_contrast'||a?.mode!=='normal'||b?.mode!=='faulty'||a.state!=='SUCCEEDED'||a.qa!=='PASS'||b.state!=='BLOCKED'||b.qa!=='FAIL'||c.uncertain||c.condition.schema_version!==1||!Number.isInteger(qty)||!Number.isInteger(limit)||qty<1||qty>limit||limit>8)return false;
 const allowed={reservation_v1:['actual-run:capacity-exceeded|inventory-after','actual-run:reservation-quantity-exceeded|inventory-after','actual-run:retry-idempotency-violation|reserve-retry'],order_inventory_v1:['order:negative-stock|checkout','order:stock-conservation|checkout','order:ledger-reconciliation|checkout','order:retry-idempotency-violation|checkout']}[t];
 if(!allowed||!Array.isArray(c.fingerprints?.left)||c.fingerprints.left.length||!Array.isArray(c.fingerprints?.right)||!c.fingerprints.right.length||!c.fingerprints.right.every(f=>allowed.includes(f)))return false;
 const expected={units:qty,available:limit-qty,reused:true,orders:1,ledger:7*qty},fields=t==='reservation_v1'?['units','available','reused']:['units','available','reused','orders','ledger'];
 if(!Array.isArray(c.fields)||c.fields.length!==fields.length||!c.fields.every((f,i)=>f.key===fields[i]&&f.left_present&&f.right_present&&f.expected===expected[f.key]&&f.left===f.expected&&(f.key==='reused'?typeof f.right==='boolean':Number.isInteger(f.right)&&f.right>=({available:-128,units:1,orders:0,ledger:0}[f.key])&&f.right<=({available:128,units:128,orders:16,ledger:1024}[f.key])))||!c.fields.some(f=>f.right!==f.expected))return false;
 return [a,b].every(x=>x.trace?.attempts===5&&x.trace?.effects===1);
}
function pairRender(r){
 let c=r.comparison,q=r.receipt;show('pair-empty',false);show('pair-result',true);$('pair-export').disabled=false;
 const changes=c.fields.filter(f=>f.change==='different').length,unknown=c.fields.filter(f=>f.change==='unknown').length;
 $('pair-summary').textContent=(c.mode==='controlled_fault_contrast'?'受控故障对照：只改变正常 / 故障注入模式。':'同条件复测：固定目标与条件相同。')+' '+c.target_label+(c.kind==='registered'?' · 容量 '+c.condition.limit+' / 数量 '+c.condition.quantity:' · '+pairMode(c.condition.preset))+' · '+changes+' 项观测不同'+(unknown?' · '+unknown+' 项未知':'')+'。'+(c.uncertain?'至少一侧没有可靠结果；不能判定稳定性。':'差异和指纹来自已记录证据；不声称自动发现根因。');
 const sides=$('pair-sides');sides.replaceChildren();for(const [label,v] of [['参考 A',c.left],['候选 B',c.right]]){const x=el('div',undefined,'pair-side');x.append(el('strong',label+' · '+pairMode(v.mode)),el('span',labels[v.state]||v.state,'status '+stateClass(v.state)),el('p','独立 QA：'+v.qa),el('small','证据 '+v.record_id.slice(0,12)+'…'));sides.append(x);}
 const fields=$('pair-fields');fields.replaceChildren();for(const f of c.fields){const tr=el('tr'),key=el('td',f.label);key.append(el('small','期望：'+fmt(f.expected)));let cls=f.change==='unknown'?'unknown':f.change==='different'?'changed':'';tr.append(key,el('td',pairFieldValue(f.left,f.left_present,f.left_match),cls+' '+(f.left_match?'matched':'unmatched')),el('td',pairFieldValue(f.right,f.right_present,f.right_match),cls+' '+(f.right_match?'matched':'unmatched')));fields.append(tr);}
 const fp=$('pair-fingerprints');fp.replaceChildren(el('strong','独立故障指纹变化'));if(c.fingerprints.comparable)fp.append(el('span','B 新增：'+(c.fingerprints.added.join(' · ')||'无')),el('span','B 消失：'+(c.fingerprints.removed.join(' · ')||'无')));else fp.append(el('span','未知：至少一侧无可靠结果，不推断指纹新增或消失。'),el('span','A 已记录：'+(c.fingerprints.left.join(' · ')||'无')),el('span','B 已记录：'+(c.fingerprints.right.join(' · ')||'无')));
 const filename='qa-compare-'+q.sha256.slice(0,16)+'.json';const cmd='python scripts/qa_compare.py '+filename+' --expected-pair-sha256 '+q.sha256+' --expected-left-anchor-sha256 '+q.left_anchor_sha256+' --expected-right-anchor-sha256 '+q.right_anchor_sha256;
 $('pair-receipt').textContent=JSON.stringify({condition:c.condition,left_trace:c.left.trace,right_trace:c.right.trace,receipt:q,verify:cmd},null,2);
 const eligible=handoffEligible(c);pairReceipt={receipt:q,filename,path:pairPath(...pairSelected()),eligible};
 show('pair-anchor-export',eligible);show('pair-repro-link',eligible);
 $('pair-handoff-note').textContent=eligible?'移交到新工作区：分别保存成对证据和独立核验回执。回执需经可信独立渠道另行核对保存；它不是签名或安全传输证明。':'此对照仅供查看和下载：跨工作区复现只支持固定登记合成目标的正常 A / 故障 B 完整已验结果。';
}
$('pair-run').addEventListener('click',async()=>{
 const [a,b]=pairSelected();if(!a||!b||pairValidate(a,b)||pairBusy)return;pairReset();const k=pairEpoch;pairBusy=true;pairMessage('正在核对所选两次运行的独立证据…');pairControls();
 try{const response=await fetch(pairPath(a,b),{cache:'no-store'}),r=await response.json();if(k!==pairEpoch)return;if(!response.ok)throw Error(pairError[r.error]||'对照暂不可用，请刷新并重选。');pairVerifyPreview(r,a,b);pairRender(r);pairMessage();}
 catch(e){if(k===pairEpoch)pairMessage(e.message);}
 finally{if(k===pairEpoch){pairBusy=false;pairControls();}}
});
$('pair-export').addEventListener('click',async()=>{
 const selected=pairReceipt,k=pairEpoch;if(!selected)return;$('pair-export').disabled=true;
 try{const r=await fetch(selected.path+'/export',{cache:'no-store'});if(!r.ok)throw Error('绑定成对证据不可用');const bytes=await r.arrayBuffer();const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),v=>v.toString(16).padStart(2,'0')).join('');
 if(k!==pairEpoch||selected!==pairReceipt)return;if(digest!==selected.receipt.sha256)throw Error('成对证据已变化，请重新生成对照。');const link=el('a');link.href=URL.createObjectURL(new Blob([bytes],{type:'application/json'}));link.download=selected.filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),1000);$('pair-download-status').textContent='已下载成对证据。两份原始单次证明已保留，可离线核验。';}
 catch(e){if(k===pairEpoch)$('pair-download-status').textContent=e.message;}
 finally{if(k===pairEpoch&&selected===pairReceipt)$('pair-export').disabled=false;}
});

$('pair-anchor-export').addEventListener('click',()=>{
 const current=pairReceipt;if(!current?.eligible)return;
 const link=el('a');link.href=URL.createObjectURL(new Blob([JSON.stringify(anchorReceipt(current.receipt))+'\n'],{type:'application/json'}));link.download='qa-independent-anchor-'+current.receipt.sha256.slice(0,16)+'.json';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
 $('pair-download-status').textContent='已另存核验回执。请经独立可信渠道核对保管三项锚，再与成对证据分别交接；回执非签名。';
});
/* Portable, user-authorized reproduction: import and preview never submit jobs. */
let reproEpoch=0,reproPreview=null,reproPending=null,reproActive=null,reproBusy=false,reproHistoryEpoch=0;
const reproIds=['repro-file','repro-pair-sha','repro-left-sha','repro-right-sha','repro-receipt-file'];
const reproErrors={invalid_recipe:'原始证据不符合固定受限复现合同。',invalid_import:'原始文件或独立锚无法验证，请重新核对。',invalid_anchors:'三个独立锚必须为 64 位小写十六进制。',unsupported_pair:'只支持登记合成目标的正常 A / 故障 B 已通过独立校验的成对报告。',identity_conflict:'同一提交身份不能更改原始证据，已拒绝。',corrupt_binding:'持久绑定不完整，停止复现，避免重复任务。',unknown_reproduction:'未找到该复现组。',queue_full:'队列已满，可明确继续未提交部分。',binding_conflict:'绑定冲突，已停止，不能自动重新运行。',submission_error:'暂未确认提交，可按同一身份继续。'};
const reproLabels={RUNNING:'执行中',PARTIAL:'未完整提交',MATCHED:'已复现 · 一致',DIFFERENT:'已完成 · 结果不同',INDETERMINATE:'无可靠结果'};
const reproFieldNames={units:'实际业务数量',available:'剩余库存 / 容量',reused:'重试复用原回执',orders:'订单数量',ledger:'账本总额'};
function reproHash(v){return typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);}
function reproMessage(msg=''){ $('repro-alert').textContent=msg;show('repro-alert',!!msg); }
function reproAnchors(){return {pair_sha256:$('repro-pair-sha').value.trim(),left_anchor_sha256:$('repro-left-sha').value.trim(),right_anchor_sha256:$('repro-right-sha').value.trim()};}
function reproControls(){let ready=$('repro-file').files.length===1&&Object.values(reproAnchors()).every(reproHash);$('repro-preview-btn').disabled=reproBusy||!!reproPending||!ready;$('repro-preview-btn').textContent=reproActive?'再次验证原始证据（不运行）':'验证并预览（不运行）';for(const id of reproIds)$(id).disabled=reproBusy||!!reproPending;$('repro-history').disabled=reproBusy||!!reproPending;$('repro-start').disabled=reproBusy||!!reproPending||!reproPreview||!!reproActive;$('repro-start').textContent=reproActive?'本组已提交':reproPending?'等待提交确认':'开始两次新验证';show('repro-retry',!!reproPending&&!reproBusy);}
function reproClear(){if($('repro-receipt-file').files.length)$('repro-receipt-status').textContent='已选独立回执；当前原证据尚未核验。';reproEpoch++;reproPreview=null;reproActive=null;reproPending=null;$('repro-preview-empty').textContent='先独立校验三锚与完整原始证据。预览阶段零任务、零执行。';show('repro-preview-empty',true);show('repro-preview-result',false);show('repro-result',false);show('repro-resume',false);show('repro-open-pair',false);reproMessage();reproControls();}
$('repro-file').addEventListener('change',()=>{if(!reproBusy&&!reproPending)reproClear();});
const anchorInputs=['repro-pair-sha','repro-left-sha','repro-right-sha'];
for(const id of anchorInputs)for(const event of ['input','change'])$(id).addEventListener(event,()=>{if(!reproBusy&&!reproPending){$('repro-receipt-file').value='';$('repro-receipt-status').textContent='手动输入独立锚。';reproClear();}});
function parseAnchorReceipt(text){
 // The bounded schema is deliberately plain ASCII JSON strings only. Reject escapes/duplicate keys before any JSON parser can collapse them.
 const outer=/^[ \t\r\n]*\{([\s\S]*)\}[ \t\r\n]*$/.exec(text);if(!outer)throw Error('独立回执格式无效。');
 const entries=outer[1].split(',');if(entries.length!==4)throw Error('独立回执必须仅含 schema 和三项锚。');
 const values=Object.create(null);for(const entry of entries){const m=/^[ \t\r\n]*"([a-z0-9_]+)"[ \t\r\n]*:[ \t\r\n]*"([a-z0-9-]+)"[ \t\r\n]*$/.exec(entry);if(!m||!['schema',...anchorKeys].includes(m[1])||Object.hasOwn(values,m[1]))throw Error('独立回执字段无效或重复。');values[m[1]]=m[2];}
 if(values.schema!==anchorSchema||!anchorKeys.every(k=>reproHash(values[k])))throw Error('独立回执 schema 或三项锚无效。');return values;
}
$('repro-receipt-file').addEventListener('change',async()=>{
 if(reproBusy||reproPending)return;reproClear();for(const id of anchorInputs)$(id).value='';$('repro-receipt-status').textContent='';const file=$('repro-receipt-file').files[0];if(!file){reproControls();return;}
 const k=reproEpoch;reproBusy=true;reproControls();try{if(file.size<1||file.size>1024)throw Error('独立回执须为不超过 1 KiB 的 JSON。');const bytes=await file.arrayBuffer();const raw=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes),v=parseAnchorReceipt(raw);if(k!==reproEpoch)return;anchorInputs.forEach((id,i)=>$(id).value=v[anchorKeys[i]]);$('repro-receipt-status').textContent='已读取三项独立锚；尚未核验证据，尚未运行。请显式验证并预览。';}
 catch(e){if(k===reproEpoch){$('repro-receipt-file').value='';reproMessage(e.message);}}
 finally{if(k===reproEpoch){reproBusy=false;reproControls();}}
});
async function reproPost(path,data){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),cache:'no-store'});const v=await r.json();if(!r.ok){const e=Error(reproErrors[v.error]||'本机请求失败（HTTP '+r.status+'）');e.definite=r.status>=400&&r.status<500;throw e;}return v;}
async function digestBytes(bytes){return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');}
function reproTarget(t){return t==='order_inventory_v1'?'订单库存与账本':t==='reservation_v1'?'预订容量与幂等':'未知目标';}
function reproValidatePreview(v,anchors){const r=v?.recipe;if(!v?.preview_only||!reproHash(v.recipe_sha256)||!r||r.schema!=='qa-registered-reproduction-v1'||!['reservation_v1','order_inventory_v1'].includes(r.target)||!Number.isInteger(r.limit)||!Number.isInteger(r.quantity)||r.quantity<1||r.quantity>r.limit||r.limit>8||Object.keys(anchors).some(k=>r.source?.[k]!==anchors[k])||r.original?.left_state!=='SUCCEEDED'||r.original?.right_state!=='BLOCKED')throw Error('预览回执与原始证据身份不一致。');return v;}
function reproRenderPreview(v){const r=v.recipe;$('repro-recipe').textContent=reproTarget(r.target)+' · 容量 '+r.limit+' / 数量 '+r.quantity+' · 已验证原始 A/B；尚未执行。';$('repro-original').replaceChildren(el('strong','原始：正常 A 独立 QA PASS / 故障 B 独立 QA FAIL'),el('p','失败指纹：'+r.original.right_fingerprints.join(' · ')));show('repro-preview-empty',false);show('repro-preview-result',true);if($('repro-receipt-file').files.length)$('repro-receipt-status').textContent='独立锚与当前原证据已核验；预览未执行。';}
$('repro-preview-btn').addEventListener('click',async()=>{
 if(reproBusy||reproPending)return;reproClear();const k=reproEpoch;reproBusy=true;reproControls();reproMessage('正在核验原始文件和独立锚；不会创建运行。');
 try{const file=$('repro-file').files[0],anchors=reproAnchors();if(!file||file.size<1||file.size>262144)throw Error('请选不超过 256 KiB 的成对 JSON。');const bytes=await file.arrayBuffer();if(await digestBytes(bytes)!==anchors.pair_sha256)throw Error('文件与独立整体 SHA 不一致。');const pair_utf8=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes);const data={pair_utf8,anchors};const v=reproValidatePreview(await reproPost('/api/reproduce/preview',data),anchors);if(k!==reproEpoch)return;reproPreview={data,receipt:v};reproRenderPreview(v);reproMessage();}
 catch(e){if(k===reproEpoch)reproMessage(e.message);}
 finally{if(k===reproEpoch){reproBusy=false;reproControls();}}
});
function reproValidate(v,id,sha){if(!v||v.id!==id||!reproHash(v.recipe_sha256)||(sha&&v.recipe_sha256!==sha)||!Object.hasOwn(reproLabels,v.state)||!v.recipe||v.recipe.schema!=='qa-registered-reproduction-v1')throw Error('复现组回执身份不一致。');for(const side of ['left','right'])if(v[side]&&(!/^[a-f0-9]{32}$/.test(v[side].id)||!Object.hasOwn(labels,v[side].state)&&v[side].state!=='FAILED'))throw Error('新运行身份无效。');return v;}
function reproRender(v){reproActive=v;if(reproPreview&&$('repro-receipt-file').files.length)$('repro-receipt-status').textContent='本次原证据和独立锚已核验；新运行状态见结果。';if(reproPreview&&reproPreview.receipt.recipe_sha256===v.recipe_sha256){$('repro-recipe').textContent=reproTarget(v.recipe.target)+' · 容量 '+v.recipe.limit+' / 数量 '+v.recipe.quantity+' · 原始证据已核验；本组已提交。';}else{$('repro-preview-empty').textContent='当前显示已保存复现组；若需新的复现，请独立重新导入。';}show('repro-result',true);$('repro-status').className='status '+v.state;$('repro-status').textContent=reproLabels[v.state];$('repro-result-summary').textContent=({RUNNING:'正在执行当前工作区的两条独立新运行。',PARTIAL:'至少一条尚未确认提交；不会自动重新运行已接受任务。',MATCHED:'新旧业务观察、独立 QA 与完整失败指纹一致。',DIFFERENT:'新运行已核验，但与原证据存在差异，不能称复现成功。',INDETERMINATE:'至少一条缺少可靠证据；不推断通过或失败。'}[v.state])+(v.failure?' '+(reproErrors[v.failure]||'提交需检查。'):'');
 const jobs=$('repro-jobs');jobs.replaceChildren();for(const [side,name] of [['left','新参考 A · 正常'],['right','新候选 B · 故障']]){const item=el('div');item.append(el('b',name));if(v[side])item.append(el('span',labels[v[side].state]||v[side].state,'status '+stateClass(v[side].state)),el('p','新 ID '+v[side].id.slice(0,12)+'…'));else item.append(el('p','尚未提交'));jobs.append(item);}
 const rows=$('repro-fields');rows.replaceChildren();const fresh=v.fresh,original=v.recipe.original;
 show('repro-comparison',!!fresh);show('repro-fingerprint',!!fresh);
 if(fresh){for(const [i,f] of original.fields.entries()){const n=fresh.fields[i];const tr=el('tr');tr.append(el('td',reproFieldNames[f.key]||f.key),el('td',fmt(f.left)+' / '+fmt(f.right)),el('td',fmt(n.left)+' / '+fmt(n.right),f.key===n.key&&f.expected===n.expected&&f.left===n.left&&f.right===n.right?'matched':'unmatched'));rows.append(tr);}
 $('repro-fingerprint').textContent='原失败指纹：'+original.right_fingerprints.join(' · ')+' | 新失败指纹：'+(fresh.right_fingerprints.join(' · ')||'无');}
 show('repro-resume',v.state==='PARTIAL'&&v.retryable);$('repro-resume').disabled=false;show('repro-open-pair',v.comparison_available===true);$('repro-open-pair').disabled=false;reproControls();
}
async function reproPoll(v,k){const id=v.id,sha=v.recipe_sha256;for(let n=0;n<240&&v.state==='RUNNING';n++){await sleep(650);if(k!==reproEpoch)return;v=reproValidate(await req('/api/reproduce/'+id),id,sha);if(k!==reproEpoch)return;reproRender(v);}if(k===reproEpoch&&v.state==='RUNNING')reproMessage('仍运行中，可从已保存的复现组刷新。');}
async function reproLoadHistory(){const h=++reproHistoryEpoch;try{const x=await req('/api/reproduce/history');if(h!==reproHistoryEpoch)return;const sel=$('repro-history'),old=sel.value;sel.replaceChildren(el('option','选择已有复现记录'));sel.firstChild.value='';for(const r of x.reproductions||[]){const o=el('option',r.corrupt?'无法核验复现组 · '+r.id.slice(0,10):reproTarget(r.target)+' · '+r.limit+'/'+r.quantity+' · '+r.id.slice(0,10));o.value=r.id;sel.append(o);}sel.value=Array.from(sel.options).some(o=>o.value===old)?old:'';}catch(e){if(h===reproHistoryEpoch)reproMessage('复现历史暂不可用。');}}
async function reproSend(){if(!reproPending||reproBusy)return;const pending=reproPending,k=++reproEpoch;reproBusy=true;reproControls();reproMessage('正在提交两条新运行；若确认丢失，可重试同一身份。');
 try{let v=reproValidate(await reproPost('/api/reproduce/start',pending.data),pending.data.request_id,pending.sha);if(k!==reproEpoch)return;reproPending=null;reproBusy=false;reproMessage();reproRender(v);await reproLoadHistory();if(k===reproEpoch)$('repro-history').value=v.id;await reproPoll(v,k);if(k===reproEpoch)await loadHistory();}
 catch(e){if(k===reproEpoch){if(e.definite)reproPending=null;reproMessage(e.message+(reproPending?' 可重试同一提交。':' 请从复现历史核对实际状态。'));}}
 finally{if(k===reproEpoch){reproBusy=false;reproControls();}}
}
$('repro-start').addEventListener('click',()=>{if(!reproPreview||reproPending||reproActive||reproBusy)return;reproPending={data:{...reproPreview.data,request_id:nonce()},sha:reproPreview.receipt.recipe_sha256};reproSend();});
$('repro-retry').addEventListener('click',reproSend);
$('repro-resume').addEventListener('click',async()=>{const v=reproActive;if(!v||v.state!=='PARTIAL'||!v.retryable||reproBusy)return;const k=++reproEpoch;reproBusy=true;$('repro-resume').disabled=true;reproControls();reproMessage();try{const n=reproValidate(await reproPost('/api/reproduce/resume',{request_id:v.id}),v.id,v.recipe_sha256);if(k!==reproEpoch)return;reproBusy=false;reproRender(n);await reproPoll(n,k);if(k===reproEpoch)await loadHistory();}catch(e){if(k===reproEpoch)reproMessage(e.message);}finally{if(k===reproEpoch){reproBusy=false;reproControls();$('repro-resume').disabled=false;}}});
$('repro-history').addEventListener('change',async()=>{if(reproBusy||reproPending)return;const id=$('repro-history').value;reproClear();const k=reproEpoch;if(!id)return;try{const v=reproValidate(await req('/api/reproduce/'+id),id,null);if(k!==reproEpoch)return;reproRender(v);await reproPoll(v,k);}catch(e){if(k===reproEpoch)reproMessage(e.message);}});
$('repro-open-pair').addEventListener('click',async()=>{const v=reproActive,k=reproEpoch;if(!v?.comparison_available)return;$('repro-open-pair').disabled=true;try{await loadHistory();if(k!==reproEpoch)return;const a='registered:'+v.left.id,b='registered:'+v.right.id;if(!pairRows.has(a)||!pairRows.has(b))throw Error('新运行已超出当前历史范围，请从相应工作区核验。');pairReset();$('pair-left').value=a;$('pair-right').value=b;pairMessage();pairControls();$('pair-run').click();$('pair-compare').scrollIntoView({block:'start'});}catch(e){if(k===reproEpoch)reproMessage(e.message);}finally{if(k===reproEpoch)$('repro-open-pair').disabled=false;}});
reproControls();reproLoadHistory();
