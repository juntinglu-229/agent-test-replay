'use strict';

const $=id=>document.getElementById(id), create=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n};

const samples={order:{normal:'late_payment_normal.json',fault:'late_payment_fault.json',noisy:'late_payment_noisy_fault.json'},document:{normal:'document_normal.json',fault:'document_fault.json',noisy:'document_noisy_fault.json'}};

let scenario=null,scenarioDraft='',run=null,history=[],busy=false,rawResponse=null,error=null;
let evidenceOriginalId=null,evidenceReplayId=null,evidenceShrinkId=null;
let batchCases=[],batchSeq=0,batchResult=null;
function evidenceTuple(){if(!evidenceOriginalId)return null;return {original_id:evidenceOriginalId,...(evidenceReplayId?{replay_id:evidenceReplayId}:{}),...(evidenceShrinkId?{shrink_id:evidenceShrinkId}:{})}}
function tupleKey(c){return JSON.stringify([c.original_id,c.replay_id||null,c.shrink_id||null])}
function addBatch(){const c=evidenceTuple();if(busy||!c||batchCases.length>=50||batchCases.some(x=>tupleKey(x)===tupleKey(c)))return;batchCases.push({case_id:'case-'+String(++batchSeq).padStart(3,'0'),...c});batchResult=null;render()}
function clearBatch(){if(busy)return;batchCases=[];batchResult=null;render()}
function renderBatch(){
 const c=evidenceTuple(),dup=!!c&&batchCases.some(x=>tupleKey(x)===tupleKey(c));
 $('add-batch').disabled=busy||!c||dup||batchCases.length>=50;$('clear-batch').disabled=busy||!batchCases.length;$('download-batch').disabled=busy||!batchCases.length;
 $('batch-count').textContent=batchCases.length+' / 50 项；仅本次页面会话'+(dup?'；当前组合已加入':'');
 $('batch-cases').replaceChildren(...batchCases.map(x=>{const li=create('li','batch-case');const label=create('span','batch-case-label',x.case_id+' · '+x.original_id.slice(0,8)+(x.replay_id?' / R':'')+(x.shrink_id?' / S':''));const b=create('button','batch-remove','移除');b.setAttribute('aria-label','移除 '+x.case_id);b.disabled=busy;b.onclick=()=>{batchCases=batchCases.filter(c=>c.case_id!==x.case_id);batchResult=null;render()};li.append(label,b);return li}));
 const v=batchResult?.coverage,r=batchResult?.counts?.replay;
 $('batch-result').textContent=v&&r?'有效 '+v.valid_cases+'/'+v.total_rows+'；可比 '+v.replay_comparable+'；匹配 '+r.match+'；不匹配 '+r.mismatch+'；未知 '+r.unknown+'；无效 '+r.invalid+'；匹配率 '+(batchResult.match_rate===null?'—':(batchResult.match_rate*100).toFixed(1)+'%')+'；实际缩短 '+batchResult.counts.actually_shortened:'等待导出实际汇总';
}
async function downloadBatch(){await act(async()=>{if(!batchCases.length)return;const result=await api('/api/evidence/batch',{cases:batchCases.map(x=>({...x}))});if(result.schema_version!=='1.0'||!result.coverage||!result.counts?.replay)throw Error('批量证据响应无效');batchResult=result;const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download='replay-batch-evidence.json';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)})}

function clearEvidence(){evidenceOriginalId=evidenceReplayId=evidenceShrinkId=null}
function eligibleEvidence(r){return !!r?.valid && ['PASSED','VIOLATION'].includes(r.status)}
function selectEvidence(r){clearEvidence();if(eligibleEvidence(r))evidenceOriginalId=r.run_id}


function setScenario(x){scenario=x;scenarioDraft=x?JSON.stringify(x,null,2):'';}

async function api(path,body){const resp=await fetch(path,body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await resp.json();if(!resp.ok||data.error)throw new Error(data.error||('HTTP '+resp.status));return data}

function controls(){ $('download-evidence').disabled=busy||!evidenceOriginalId; $('execute').disabled=busy||!scenario;$('replay').disabled=busy||!run||!run.valid;$('shrink').disabled=busy||!run||!run.valid;$('fixture').disabled=busy;$('sample-type').disabled=busy;$('refresh-history').disabled=busy;$('reset-sample').disabled=busy;$('scenario').disabled=busy;$('notice').textContent=error?'实际请求错误：'+error:busy?'处理中，请稍候…':'本机真实 V2 引擎；所有运行持久化保存。'}

function render(){

 controls();renderBatch();if($('scenario').value!==scenarioDraft)$('scenario').value=scenarioDraft;const v=ReplayVM.buildView(run&&run.valid?run:null,$('filter').value);

 $('total').textContent=v.total;$('ok').textContent=v.okCount;$('violation').textContent=v.violationCount;$('violations-count').textContent=run?.violations?.length||0;

 $('run-status').textContent=run?run.status||'ERROR':'未运行';$('run-status').className='badge '+(run?.status==='VIOLATION'?'violation':run?.status==='REDUCED'?'ok':'');$('run-id').textContent=run?.run_id||'先执行场景';

 const list=$('events');list.replaceChildren();if(!v.rows.length)list.append(create('p','muted',run?.shrink?'真实缩减响应未返回逐步运行记录，查看右侧缩减结果。':run?'没有符合条件的事件':'等待运行场景'));

 v.rows.forEach((r,i)=>{const detail=create('details','event-detail');const row=create('summary','event-row');const originalIndex=run?.events?.findIndex(e=>e.id===r.id);row.append(create('span','event-number',String(originalIndex>=0?originalIndex+1:i+1).padStart(2,'0')),create('strong','event-name',r.id+' · '+r.kind),create('span','chip '+(r.status==='OK'?'ok':r.status==='VIOLATION'||r.status==='ERROR'?'violation':''),r.status||'UNKNOWN'),create('code','event-summary',r.summary));const raw=run?.events?.find(e=>e.id===r.id)?.payload;const full=create('pre','raw-pre event-full',JSON.stringify(raw??null,null,2));detail.append(row,full);list.append(detail)});

 if(run?.shrink && Array.isArray(rawResponse?.reduced_scenario?.operations)){

  const box=create('div','reduced-plan');box.append(create('h3','','缩减后场景计划（非逐步执行记录）'));const ul=create('ul','reduced-plan-list');

  rawResponse.reduced_scenario.operations.forEach(op=>ul.append(create('li','',String(op.operation_id||'')+' · '+String(op.kind||''))));box.append(ul);list.append(box);

 }

 $('result-count').textContent=v.filterCount+' / '+v.total+' 个实际步骤；独立约束违规 '+(run?.violations?.length||0)+' 项';

 $('fingerprint').textContent=run?.fingerprint?(run.fingerprint.length===0?'[] · 无约束违规':JSON.stringify(run.fingerprint)):'尚无有效指纹';

 $('fingerprint').className='fingerprint '+(Array.isArray(run?.fingerprint)&&run.fingerprint.length===0?'good':'');

 const compare=run?.error?'unknown':v.matchState;$('compare').textContent={match:'指纹匹配',mismatch:'指纹不匹配',unknown:'未知'}[compare];$('compare').className='badge '+(compare==='match'?'ok':compare==='mismatch'?'violation':'');

 $('compare-description').textContent=run?.error||(typeof run?.replay_matches==='boolean'?'依据后端真实回放判定：'+String(run.replay_matches):!run?.baseline_fingerprint?'未提供有效历史基准，不宣称匹配。':run?.shrink?'缩减结果与原失败指纹按实际字段对比；后端未提供 replay_matches。':'来自实际V2响应；后端replay_matches='+String(run.replay_matches));

 $('shrink-info').textContent=run?.shrink?run.shrink.before+' → '+run.shrink.after+' 步，尝试 '+run.shrink.attempts:'暂未缩减';$('run-json').textContent=rawResponse?JSON.stringify(rawResponse,null,2):'{}';

 $('history').replaceChildren(...history.map(x=>{const b=create('button','history-item');b.append(create('strong','history-status',String(x.status||'UNKNOWN')+' · '+String(x.kind||'')),create('span','history-meta',String(x.target_id||'')),create('small','history-meta',String(x.created_at||'')));b.dataset.runId=x.id;b.title=x.id;b.disabled=busy;b.onclick=()=>openRun(x.id);return b}));

}

async function act(fn){if(busy)return;busy=true;error=null;render();try{await fn()}catch(e){error=e.message||String(e)}finally{busy=false;render()}}

async function loadSample(){await act(async()=>{setScenario(await api('/api/sample/'+samples[$('fixture').value][$('sample-type').value]));run=null;rawResponse=null;clearEvidence();history=await api('/api/history')})}

async function execute(){await act(async()=>{run=null;rawResponse=null;clearEvidence();let parsed;try{parsed=JSON.parse(scenarioDraft)}catch(e){throw Error('场景 JSON 无效：'+e.message)}if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw Error('场景必须为 JSON 对象');rawResponse=await api('/api/run',{scenario:parsed});scenario=parsed;run=ReplayResponse.normalizeRun(rawResponse,null);if(!run.valid)throw Error(run.error||'响应无效');selectEvidence(run);history=await api('/api/history')})}

async function replay(){await act(async()=>{const base=run;rawResponse=await api('/api/runs/'+encodeURIComponent(base.run_id)+'/replay',{});run=ReplayResponse.normalizeRun(rawResponse,base);if(!run.valid)throw Error(run.error||'响应无效');if(eligibleEvidence(base)&&eligibleEvidence(run)){evidenceOriginalId=base.run_id;evidenceReplayId=run.run_id;evidenceShrinkId=null}else selectEvidence(run);history=await api('/api/history')})}

async function shrink(){await act(async()=>{const base=run;rawResponse=await api('/api/runs/'+encodeURIComponent(base.run_id)+'/shrink',{});run=ReplayResponse.normalizeRun(rawResponse,base);if(!run.valid)throw Error(run.error||'响应无效');if(eligibleEvidence(base)&&base.status==='VIOLATION'){if(base.run_id!==evidenceReplayId||!evidenceOriginalId){evidenceOriginalId=base.run_id;evidenceReplayId=null}evidenceShrinkId=run.run_id}else clearEvidence();history=await api('/api/history')})}

async function openRun(id){await act(async()=>{const saved=await api('/api/runs/'+encodeURIComponent(id));setScenario(saved.scenario);rawResponse={...saved.run,run_id:id};run=ReplayResponse.normalizeRun(rawResponse,null);if(!run.valid)throw Error(run.error||'响应无效');selectEvidence(run)})}

async function downloadEvidence(){await act(async()=>{if(!evidenceOriginalId)throw Error('没有可验证原运行');const params=new URLSearchParams({original_id:evidenceOriginalId});if(evidenceReplayId)params.set('replay_id',evidenceReplayId);if(evidenceShrinkId)params.set('shrink_id',evidenceShrinkId);const packet=await api('/api/evidence?'+params.toString());const url=URL.createObjectURL(new Blob([JSON.stringify(packet,null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download='replay-evidence-'+evidenceOriginalId.slice(0,8)+'.json';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)})}
$('download-evidence').onclick=downloadEvidence;$('add-batch').onclick=addBatch;$('clear-batch').onclick=clearBatch;$('download-batch').onclick=downloadBatch;$('execute').onclick=execute;$('replay').onclick=replay;$('shrink').onclick=shrink;$('fixture').onchange=loadSample;$('sample-type').onchange=loadSample;$('refresh-history').onclick=()=>act(async()=>{history=await api('/api/history')});$('reset-sample').onclick=loadSample;$('scenario').oninput=()=>{scenarioDraft=$('scenario').value};$('filter').oninput=render;

window.demo={state:()=>JSON.parse(JSON.stringify({scenario,run,history,busy,error,evidence:{original:evidenceOriginalId,replay:evidenceReplayId,shrink:evidenceShrinkId},batch:{cases:batchCases,result:batchResult}})),execute,replay,shrink};render();loadSample();

