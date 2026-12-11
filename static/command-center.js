/* LifeSync Ops — feature-branch incident command UI.
   Every metric, effect, proposal and agent event comes from the backend.
   Sample inputs are explicitly synthetic. No external integration is called here. */
'use strict';
const $ = id => document.getElementById(id);
const safe = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = t => {try{return new Date(t).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'});}catch{return '—'}};
const words = s => String(s||'').replace(/_/g,' ').replace(/\b\w/g,x=>x.toUpperCase());
const AGENTS=[
 {id:'Cold Chain & Inventory',title:'Cold chain & inventory',initial:'CI'},
 {id:'Order Fulfilment',title:'Order fulfilment',initial:'OF'},
 {id:'Workforce',title:'Workforce capacity',initial:'WF'},
 {id:'Supplier & Replenishment',title:'Supplier & replenishment',initial:'SR'},
 {id:'Dispatch & Delivery',title:'Dispatch & delivery',initial:'DD'},
 {id:'Safety & Compliance',title:'Safety & compliance',initial:'SC'}
];
const TYPES={cold_chain:'Refrigeration fault',staff_absence:'Shift coverage gap',supplier_delay:'Supplier late',demand_spike:'Demand surge',stock_mismatch:'Stock discrepancy',courier_delay:'Courier delay',power_outage:'Power disruption',customer_complaint:'Quality complaint',safety_hazard:'Safety hazard'};
const PRESETS={
 cold_chain:{kind:'cold_chain',equipment_id:'CHILL-01',temperature_c:12,note:'Worker reports dairy chiller not cooling; reported display 12°C'},
 staff_absence:{kind:'staff_absence',role:'picker',note:'One picker unavailable for the current shift'},
 supplier_delay:{kind:'supplier_delay',supplier_id:'DAIRY-07',delay_minutes:180,note:'Dairy shipment reported three hours late'},
 demand_spike:{kind:'demand_spike',affected_orders:65,note:'Picking queue increasing during peak demand'},
 stock_mismatch:{kind:'stock_mismatch',sku:'MILK-1L',note:'Milk 1 L shelf count differs from system record'},
 courier_delay:{kind:'courier_delay',route_id:'ROUTE-02',delay_minutes:45,note:'Rider on route 02 reporting an estimated 45 minute delay'},
 power_outage:{kind:'power_outage',note:'Power interruption reported by store worker; backup not verified'},
 customer_complaint:{kind:'customer_complaint',sku:'CURD-500',note:'Customer reported an issue with curd packaging'},
 safety_hazard:{kind:'safety_hazard',zone:'AISLE-03',note:'Worker reported a spill in aisle three'}
};
let info=null,state=null,selectedEvidence='inventory',activeRun='',traceEvents=[],agentResults={},currentDiff=null,undoInterval=null,undoRun=null,noticeTimeout=null;
let socket=null,micCtx=null,playCtx=null,micStream=null,worklet=null,players=[],playCursor=0,activeSubmit=false;

async function api(url,method='GET',body=null,supervisor=false){
 const headers={};if(method!=='GET')headers['Content-Type']='application/json';
 if(supervisor)headers['X-Supervisor-Token']=sessionStorage.getItem('lifesync_supervisor')||'';
 const response=await fetch(url,{method,headers,body:body!==null?JSON.stringify(body):undefined});
 if(response.status===401){location.assign('/login');throw Error('Session expired. Sign in again.');}
 const result=await response.json().catch(()=>({}));
 if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail||result));
 return result;
}
function notice(message,error=false,autoHide=true){const el=$('notice');el.textContent=message;el.classList.toggle('error',error);el.hidden=false;clearTimeout(noticeTimeout);if(autoHide)noticeTimeout=setTimeout(()=>el.hidden=true,8500);}
function setBusy(on){activeSubmit=on;for(const el of [$('run-cascade'),$('run-single'),$('submit-natural'),$('vision-btn')])el.disabled=on||((el.id==='submit-natural'||el.id==='vision-btn')&&!info?.text_enabled);}
function renderStats(s){
 const o=s.operations||{},m=o.metrics||{},ev=s.active_events||[];
 $('metric-events').textContent=ev.length;
 $('metric-held').innerHTML=`${m.held_units??0} <em>units</em>`;
 $('metric-orders').textContent=m.orders_need_review??0;
 $('metric-tasks').textContent=m.open_tasks??0;
 $('metric-staff').innerHTML=`${m.pickers_available??3} <em>/ ${o.staff?.pickers_scheduled??3}</em>`;
 $('plan-version').textContent=`v${s.version??0}`;
 $('plan-source').textContent=ev.length?`${ev.length} active event${ev.length===1?'':'s'}`:'Awaiting input';
 $('state-revision').textContent=`State revision ${o.revision??0}`;
 const risk=(s.risk_summary||'No active disruptions reported');
 $('risk-summary').textContent=risk;
 const banner=document.querySelector('.incident-banner');banner.classList.toggle('has-risk',ev.length>0);banner.classList.toggle('compound-risk',ev.length>1);
 $('situation-level').textContent=ev.length>1?'COMPOUND':ev.length===1?'ATTENTION':'NORMAL';
 $('event-chips').innerHTML=ev.length?ev.map(e=>`<button class="event-chip" type="button" data-resolve="${safe(e.id)}" title="Resolve reported event (supervisor approval required)">${safe(TYPES[e.kind]||words(e.kind))} <span aria-hidden="true">×</span></button>`).join(''):'<span class="muted-text">No active field reports</span>';
 $('side-approvals').textContent=(s.proposals||[]).filter(a=>a.status==='proposed').length;
}
const EFFECT_NAMES={ticket:'Maintenance work order',inventory_hold:'Inventory inspection hold',order_review:'Order exception review',order_exception:'Order exception review',quality_review:'Quality review',chat:'Internal coordination notice',call:'Technician contact request',staffing_review:'Workforce coverage review',coverage_review:'Workforce coverage review',stock_review:'Replenishment review',replenishment_review:'Replenishment review',cycle_count:'Cycle count',dispatch_review:'Dispatch review',route_review:'Route review',workload_review:'Capacity review',safety_review:'Safety inspection',power_review:'Facilities task',cross_event_review:'Continuity case',continuity_review:'Continuity case',stock_transfer:'Inter-store transfer proposal',customer_message:'Customer message proposal'};
function actionTier(a){if(a.outcome?.tier!==undefined)return a.outcome.tier;if(a.kind==='stock_transfer'||a.kind==='customer_message'||a.kind==='call')return 2;if(a.kind==='dispose_stock'||a.kind==='refund'||a.kind==='release_stock')return 3;return 0;}
function renderDecisions(s){
 const pending=(s.proposals||[]).filter(x=>x.status==='proposed');$('decision-count').textContent=`${pending.length} pending`;
 $('decision-list').innerHTML=pending.length?pending.map(a=>{
  const tier=actionTier(a);return `<article class="decision-card"><div class="decision-top"><strong>${safe(a.title)}</strong><span class="tier ${tier===3?'t3':''}">TIER ${tier}</span></div><p>${safe(a.reason)}</p><div class="decision-footer"><span class="status-flag pending">${tier===3?'HUMAN DECISION ONLY':'AWAITING AUTHORIZATION'}</span>${tier===3?'':`<button class="btn small secondary" type="button" data-approve="${safe(a.id)}">Review & approve</button>`}</div></article>`;
 }).join(''):'<div class="empty-block">No supervisor approvals outstanding. Automatic internal effects are shown in the execution ledger.</div>';
}
function renderEffects(s){const effects=s.operations?.recent_effects||[];
 $('effects-ledger').innerHTML=effects.length?effects.slice(0,12).map(e=>{
  const changes=e.changes||[];return `<article class="ledger-item"><header><strong>✓ ${safe(EFFECT_NAMES[e.kind]||words(e.kind))}</strong><time>${safe(fmt(e.at))}</time></header><p>${changes.map(safe).join(' · ')}</p><small>LOCAL TRANSACTION · ${safe(e.action_id)}</small></article>`;
 }).join(''):'<div class="empty-block">No operational changes have been committed to the synthetic store. Submit a report to begin.</div>';
}
function renderEvidence(s){const o=s.operations||{};const mode=selectedEvidence;let rows='';
 if(mode==='inventory'){
  rows=`<table class="data-table"><thead><tr><th>SKU / ITEM</th><th>ZONE</th><th>ON HAND</th><th>HELD</th><th>AVAILABLE</th><th>STATUS</th></tr></thead><tbody>${Object.entries(o.inventory||{}).map(([sku,x])=>`<tr><td>${safe(x.name)}<br><span class="muted-text">${safe(sku)}</span></td><td>${safe(x.zone)}</td><td class="metric-num">${x.on_hand}</td><td class="metric-num">${x.held}</td><td class="metric-num">${x.on_hand-x.held}</td><td><span class="data-tag ${x.held?'warn':'ok'}">${x.held?'Inspection hold':'Available'}</span></td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='orders'){
  const all=o.orders||[];const flagged=all.filter(x=>x.attention);rows=`<div class="muted-line">${flagged.length} flagged for human review from ${all.length} synthetic orders. No customer order has been cancelled.</div><table class="data-table"><thead><tr><th>ORDER</th><th>SKU</th><th>REPORTED STATUS</th><th>DUE IN</th><th>ATTENTION</th></tr></thead><tbody>${(flagged.length?flagged:all.slice(0,8)).slice(0,18).map(x=>`<tr><td>${safe(x.id)}</td><td>${safe(x.sku)}</td><td>${safe(words(x.status))}</td><td>${safe(x.due_in_minutes)} min</td><td><span class="data-tag ${x.attention?'warn':'ok'}">${x.attention?'Needs review':'None'}</span></td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='staff'){
  const x=o.staff||{};rows=`<table class="data-table"><thead><tr><th>ROLE</th><th>SCHEDULED</th><th>REPORTED ABSENT</th><th>AVAILABLE</th><th>COVERAGE</th></tr></thead><tbody><tr><td>Pickers</td><td>${x.pickers_scheduled??'—'}</td><td>${x.pickers_reported_absent??0}</td><td>${Math.max(0,(x.pickers_scheduled??0)-(x.pickers_reported_absent??0))}</td><td><span class="data-tag ${(x.pickers_reported_absent??0)?'warn':'ok'}">${safe(words(x.coverage))}</span></td></tr><tr><td>Cashiers</td><td>${x.cashiers_scheduled??'—'}</td><td>${x.cashiers_reported_absent??0}</td><td>${Math.max(0,(x.cashiers_scheduled??0)-(x.cashiers_reported_absent??0))}</td><td>Reported roster</td></tr></tbody></table><p class="helper">Workforce status is reported; no employees are reassigned by this agent.</p>`;
 }else if(mode==='supply'){
  const x=o.inbound||{},del=o.deliveries||{};rows=`<table class="data-table"><thead><tr><th>SUPPLIER / ROUTE</th><th>STATUS</th><th>REPORTED DELAY</th><th>VERIFICATION</th></tr></thead><tbody>${Object.entries(x).map(([id,v])=>`<tr><td>${safe(v.name)} <span class="muted-text">${safe(id)}</span></td><td>${safe(words(v.eta_status))}</td><td>${v.eta_delay_minutes||0} min</td><td><span class="data-tag warn">Not supplier-confirmed</span></td></tr>`).join('')}<tr><td>Delivery routes</td><td>${del.active_routes??'—'} active</td><td>${del.reported_delays_minutes??0} min</td><td><span class="data-tag warn">Reported only</span></td></tr></tbody></table>`;
 }else{
  const work=[...(o.work_orders||[]).map(x=>({kind:'Work order',...x})),...(o.tasks||[]).map(x=>({kind:'Task',...x}))];rows=work.length?`<table class="data-table"><thead><tr><th>REFERENCE</th><th>TYPE</th><th>TITLE / ASSIGNMENT</th><th>STATUS</th></tr></thead><tbody>${work.slice(-25).reverse().map(x=>`<tr><td class="key">${safe(x.id)}</td><td>${safe(x.kind)}</td><td>${safe(x.title)}</td><td><span class="data-tag ${x.status==='open'?'warn':'ok'}">${safe(words(x.status))}</span></td></tr>`).join('')}</tbody></table>`:'<div class="empty-block">No work orders or follow-up tasks are open.</div>';
 }
 $('evidence-content').innerHTML=rows;
}
function render(s){state=s;renderStats(s);renderDecisions(s);renderEffects(s);renderEvidence(s);renderMap(s);}
async function refresh(){if(activeSubmit)return;try{render(await api('/api/state'));}catch(e){notice(e.message,true,false)}}
async function approve(id){if(!sessionStorage.getItem('lifesync_supervisor')){document.querySelector('.auth-gate')?.setAttribute('open','');notice('Open Supervisor credentials and save your token to authorize this action.',true);return;}
 if(!window.confirm('Authorize this single proposed action? In this preview external integrations remain disabled; review the recorded outcome.'))return;
 try{const r=await api('/api/actions/'+encodeURIComponent(id)+'/approve','POST',{reason:'Authorized by on-duty supervisor'},true);if(r.plan)render(r.plan);else await refresh();notice('Decision recorded. Review the execution ledger for verified effects.');}catch(e){notice(e.message,true);await refresh()}}
async function resolveEvent(id){if(!window.confirm('Mark this reported event resolved? Existing inventory holds and tasks will NOT be reversed automatically.'))return;try{const r=await api('/api/events/'+encodeURIComponent(id)+'/resolve','POST',{},true);render(r);notice('Report resolved. The action plan was recalculated; previously committed effects remain for review.');}catch(e){notice(e.message,true)}}
async function resetStore(){if(!window.confirm('Reset all synthetic incidents, inventory holds, tasks, audit entries and test records? This cannot be undone.'))return;try{const r=await api('/api/demo/reset','POST',{},true);activeRun='';traceEvents=[];currentDiff=null;agentResults={};render(r.state);renderAgents();renderTrace();renderDiff();notice('Synthetic test store reset. The existing main staging site was not changed.')}catch(e){notice(e.message,true)}}
function renderAgents(){ $('agent-grid').innerHTML=AGENTS.map(a=>{const x=agentResults[a.id]||{},st=x.phase||'ready',source=x.source||'',label=st==='finished'?'Assessed':st==='started'||st==='tool_call'?'Working':st==='fallback'?'Rule fallback':st==='finding'?'Finding ready':'Awaiting report';return `<article class="agent-card ${st==='finished'?'done':st==='started'||st==='tool_call'?'working':st==='fallback'?'fallback':''}"><span class="agent-monogram">${a.initial}</span><div class="agent-data"><strong>${safe(a.title)}</strong><small>${safe(label)}${source?' · '+safe(source):''}</small><p>${safe(x.summary||'No new findings for this specialist.')}</p></div></article>`}).join(''); }
function renderTrace(){const out=$('trace-stream');out.innerHTML=traceEvents.length?traceEvents.slice(-50).map(e=>{const p=e.payload||{};const detail=e.phase==='finding'?p.finding?.summary:e.phase==='tool_call'?'Read: '+(p.tools||[]).join(', '):e.phase==='action'?(p.changes||[]).join('; '):e.phase==='plan'?`Plan v${p.version}: ${p.diff?.added?.length||0} added, ${p.diff?.removed?.length||0} removed, ${p.diff?.changed?.length||0} changed`:(p.reason||p.role||e.phase);return `<div class="trace-line ${safe(e.phase)}"><time>${safe(fmt(e.at))}</time><strong>${safe(e.agent)}</strong><span>${safe(detail||e.phase)}</span></div>`;}).join(''):'No agent executions yet.'; if(!out.hidden)out.scrollTop=out.scrollHeight;}
function onTrace(evt){if(!evt?.run_id)return;if(evt.run_id!==activeRun){activeRun=evt.run_id;traceEvents=[];agentResults={};$('current-run').textContent=`${evt.run_id} · ${fmt(evt.at)}`;}
 if(traceEvents.some(x=>x.agent===evt.agent&&x.phase===evt.phase&&x.at===evt.at))return;traceEvents.push(evt);const p=evt.payload||{};
 if(AGENTS.some(x=>x.id===evt.agent)){const existing=agentResults[evt.agent]||{};agentResults[evt.agent]={...existing,phase:evt.phase,source:p.source||existing.source,summary:p.finding?.summary||existing.summary};}
 if(evt.phase==='plan'&&p.diff){currentDiff={diff:p.diff,version:p.version,conflicts:p.conflicts||[]};renderDiff();}
 renderAgents();renderTrace();}
async function hydrateTrace(){try{const r=await api('/api/agents/trace?limit=150');const events=(r.events||[]);if(!events.length)return;for(const e of events)onTrace(e);}catch(e){console.warn('Trace history unavailable:',e.message)}}
function startStream(){const stream=new EventSource('/api/agents/stream');stream.onopen=()=>{$('agent-stream-status').textContent='Stream connected';$('agent-stream-status').classList.add('green')};stream.onerror=()=>{$('agent-stream-status').textContent='Reconnecting…';$('agent-stream-status').classList.remove('green')};stream.onmessage=e=>{try{onTrace(JSON.parse(e.data))}catch(err){console.error('Trace parse:',err)}};}
function renderDiff(){if(!currentDiff){$('diff-version').textContent='v0 → v0';$('plan-diff').innerHTML='<div class="empty-block" style="grid-column:1/-1">Plan differences appear after the next report.</div>';$('plan-conflicts').textContent='';return;}
 const d=currentDiff.diff||{},n=currentDiff.version||0;$('diff-version').textContent=`v${Math.max(0,n-1)} → v${n}`;
 $('plan-diff').innerHTML=[['added','Added',d.added||[]],['removed','Superseded',d.removed||[]],['changed','Changed',d.changed||[]]].map(([kind,label,arr])=>`<div class="diff-piece ${kind}"><strong>${arr.length}</strong><span>${label.toUpperCase()}</span><div class="diff-detail">${arr.length?arr.slice(0,4).map(x=>safe(explainKey(x))).join('<br>'):'None'}</div></div>`).join('');
 $('plan-conflicts').textContent=(currentDiff.conflicts||[]).join(' · ');
}
function explainKey(key){const k=String(key);const hit=(state?.history||[]).find(x=>x.event_key===k);return hit?.title||k.split(':').slice(-1)[0].replace(/_/g,' ');}
function renderMap(s){const k=new Set((s.active_events||[]).map(e=>e.kind));const active={equipment:k.has('cold_chain')||k.has('power_outage'),inventory:k.has('cold_chain')||k.has('stock_mismatch')||k.has('supplier_delay'),orders:k.has('cold_chain')||k.has('demand_spike')||k.has('courier_delay')||k.has('customer_complaint'),people:k.has('staff_absence')||k.has('demand_spike'),supplier:k.has('supplier_delay'),delivery:k.has('courier_delay')};
 const nodes=[['equipment','Equipment',85,50],['inventory','Inventory',287,50],['orders','Orders',490,50],['people','Workforce',85,165],['supplier','Suppliers',287,165],['delivery','Delivery',490,165]];const edges=[[0,1],[1,2],[3,2],[4,1],[5,2],[0,3]];
 $('consequence-map').innerHTML=`<svg viewBox="0 0 575 226" role="img" aria-label="Equipment, stock, orders, workforce, suppliers and delivery dependencies">${edges.map(([a,b])=>{const p=nodes[a],q=nodes[b],on=active[p[0]]&&active[q[0]];return `<path class="graph-edge ${on?'on':''}" d="M ${p[2]} ${p[3]} L ${q[2]} ${q[3]}" />`}).join('')}${nodes.map(([key,name,x,y])=>`<g><rect class="graph-node ${active[key]?'on':''}" x="${x-67}" y="${y-21}" width="134" height="53" rx="9"/><text class="node-name" x="${x}" y="${y+1}" text-anchor="middle">${safe(name)}</text><text class="node-sub" x="${x}" y="${y+17}" text-anchor="middle">${active[key]?'Review impacted':'No report'}</text></g>`).join('')}</svg>`;
}
async function processEvent(payload){if(activeSubmit)return;setBusy(true);try{notice('Starting six parallel specialists and policy-governed coordination…');const result=await api('/api/agents/intake','POST',{...payload,source:'demo'});applyResult(result);return result;}catch(e){notice(e.message,true,false);throw e;}finally{setBusy(false);}}
function applyResult(r){state=r.state;render(state);activeRun=r.run_id;agentResults=Object.fromEntries((r.findings||[]).map(x=>[x.agent,{phase:'finished',summary:x.summary,source:x.source}]));renderAgents();currentDiff={diff:r.diff,version:r.plan_version,conflicts:r.conflicts};renderDiff();$('current-run').textContent=`${r.run_id} · latest report`;notice(`${r.auto_executed?.length||0} reversible internal actions committed; ${state.proposals.filter(x=>x.status==='proposed').length} decisions awaiting review.`);startUndo(r.run_id);}
function startUndo(id){clearInterval(undoInterval);undoRun=id;const banner=$('undo-banner');banner.hidden=false;let left=5;$('undo-seconds').textContent=left;undoInterval=setInterval(()=>{left--;if(left<=0){clearInterval(undoInterval);banner.hidden=true;}else $('undo-seconds').textContent=left},1000);}
async function undoLatest(){if(!undoRun)return;try{const r=await api(`/api/agents/${encodeURIComponent(undoRun)}/undo`,'POST',{});clearInterval(undoInterval);$('undo-banner').hidden=true;render(r.state);notice('Reversible internal changes undone. External actions were not contacted.');}catch(e){notice(e.message,true)}}
async function runCascade(){if(activeSubmit)return;setBusy(true);try{notice('Replaying connected disruptions against the same synthetic store...');for(const payload of [PRESETS.cold_chain,PRESETS.staff_absence,PRESETS.supplier_delay]){const r=await api('/api/agents/intake','POST',{...payload,source:'demo'});applyResult(r);await new Promise(done=>setTimeout(done,700));}notice('Three reports correlated. Review the new plan, automatic effects and Tier-2 decision queue.');}catch(e){notice(e.message,true,false)}finally{setBusy(false)}}
async function runNatural(){if(activeSubmit)return;const txt=$('natural-report').value.trim();if(txt.length<5){notice('Enter a more complete operational report.',true);return;}setBusy(true);try{notice('Gemini is interpreting the reported facts…');const interpreted=await api('/api/events/interpret','POST',{text:txt});const r=await api('/api/agents/intake','POST',interpreted.draft);applyResult(r);}catch(e){notice('Critical field could not be verified: '+e.message,true,false)}finally{setBusy(false)}}
async function runVision(){const file=$('photo-file').files?.[0];if(!file){notice('Select a chiller, stock or safety photo first.',true);return;}if(file.size>1_000_000){notice('Photo must be 1MB or smaller.',true);return;}setBusy(true);try{const data=await new Promise((res,rej)=>{const reader=new FileReader();reader.onload=()=>res(reader.result.split(',')[1]);reader.onerror=rej;reader.readAsDataURL(file)});const r=await api('/api/vision/intake','POST',{image_base64:data,mime_type:file.type});applyResult(r);}catch(e){notice(e.message,true)}finally{setBusy(false)}}
async function generateHandover(){try{const r=await api('/api/agents/handover');$('handover-content').innerHTML=`<div>${safe(r.lines.join('\n'))}</div><button type="button" class="btn small secondary" id="speak-briefing" style="margin-top:10px">Speak briefing</button>`;$('speak-briefing').addEventListener('click',()=>{if(!('speechSynthesis'in window)){notice('Speech playback unavailable in this browser.',true);return;}window.speechSynthesis.cancel();const u=new SpeechSynthesisUtterance(r.lines.join('. '));u.rate=.97;window.speechSynthesis.speak(u);});}catch(e){notice(e.message,true)}}
async function downloadAudit(){try{const r=await fetch('/api/reports/incident.pdf',{headers:{'X-Supervisor-Token':sessionStorage.getItem('lifesync_supervisor')||''}});if(!r.ok)throw Error('Supervisor token required to export the incident record.');const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='lifesync-synthetic-incident-record.pdf';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){notice(e.message,true)}}
async function simulateTelemetry(){try{const r=await api('/api/telemetry/simulate','POST',{asset:'CHILL-01',observed_temperature_c:5.5,change_per_minute_c:0.1,monitoring_alert_threshold_c:8,horizon_minutes:60});$('forecast-result').textContent=`Simulated monitoring threshold in ${r.forecast.minutes_to_monitoring_alert} minutes. ${r.created_event?'A synthetic incident was raised.':'No incident raised.'} This is not a food-safety prediction.`;if(r.created_event)applyResult(r.pipeline);}catch(e){notice(e.message,true)}}
function showTab(name){document.querySelectorAll('[data-intake]').forEach(el=>{const yes=el.dataset.intake===name;el.classList.toggle('selected',yes);el.setAttribute('aria-selected',String(yes))});document.querySelectorAll('[data-panel]').forEach(el=>el.hidden=el.dataset.panel!==name);}
function showEvidence(name){selectedEvidence=name;document.querySelectorAll('[data-evidence]').forEach(el=>{const yes=el.dataset.evidence===name;el.classList.toggle('selected',yes);el.setAttribute('aria-selected',String(yes))});if(state)renderEvidence(state);}
// Gemini Live audio bridge; never inserts provider keys in client-side JavaScript.
function say(w,text){const p=document.createElement('p');p.innerHTML=`<b>${safe(w)}:</b> ${safe(text)}`;$('transcript').appendChild(p);$('transcript').scrollTop=$('transcript').scrollHeight;}
function playback(b64){if(!playCtx)return;const raw=Uint8Array.from(atob(b64),c=>c.charCodeAt(0)),count=Math.floor(raw.length/2),buffer=playCtx.createBuffer(1,count,24000),view=new DataView(raw.buffer);for(let i=0;i<count;i++)buffer.getChannelData(0)[i]=view.getInt16(i*2,true)/32768;const src=playCtx.createBufferSource();src.buffer=buffer;src.connect(playCtx.destination);playCursor=Math.max(playCtx.currentTime+.03,playCursor);src.start(playCursor);playCursor+=count/24000;players.push(src);src.onended=()=>players=players.filter(x=>x!==src)}
function stopPlayback(){players.forEach(p=>{try{p.stop()}catch{}});players=[];if(playCtx)playCursor=playCtx.currentTime;}
async function stopMicrophone(){const old=socket;socket=null;try{old?.close()}catch{}worklet?.disconnect();worklet=null;micStream?.getTracks().forEach(t=>t.stop());micStream=null;if(micCtx){await micCtx.close();micCtx=null;}stopPlayback();if(playCtx){await playCtx.close();playCtx=null;}$('mic').textContent='Start microphone';$('voice-status').textContent='Disconnected';}
async function toggleMicrophone(){if(socket){await stopMicrophone();return;}try{micStream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}});micCtx=new AudioContext();playCtx=new AudioContext();await playCtx.resume();await micCtx.audioWorklet.addModule('/static/pcm-worklet.js');worklet=new AudioWorkletNode(micCtx,'lifesync-microphone');micCtx.createMediaStreamSource(micStream).connect(worklet);worklet.connect(micCtx.destination);const proto=location.protocol==='https:'?'wss':'ws',ws=new WebSocket(`${proto}://${location.host}/ws/live`);socket=ws;ws.binaryType='arraybuffer';worklet.port.onmessage=e=>{if(ws.readyState===WebSocket.OPEN)ws.send(e.data)};ws.onopen=()=>{$('mic').textContent='Stop microphone';$('voice-status').textContent='Connected to Gemini Live';say('LifeSync','Describe the operational disruption.')};ws.onmessage=e=>{const d=JSON.parse(e.data);if(d.type==='audio')playback(d.data);else if(d.type==='interrupted')stopPlayback();else if(d.type==='transcript')say(d.speaker,d.text);else if(d.type==='applied'){refresh();notice('Gemini intake recorded and passed to policy-governed agents.');if(d.run_id)startUndo(d.run_id);}else if(d.type==='draft')say('LifeSync','Event draft ready.');else if(d.type==='error')notice(d.message,true)};ws.onclose=()=>{if(socket===ws)stopMicrophone()};}catch(e){notice('Voice unavailable: '+e.message,true);await stopMicrophone();}}
function bind(){
 document.querySelectorAll('[data-intake]').forEach(el=>el.addEventListener('click',()=>showTab(el.dataset.intake)));
 document.querySelectorAll('[data-evidence]').forEach(el=>el.addEventListener('click',()=>showEvidence(el.dataset.evidence)));
 $('run-cascade').addEventListener('click',runCascade);$('run-single').addEventListener('click',()=>processEvent(PRESETS[$('event-preset').value]));
 $('submit-natural').addEventListener('click',runNatural);$('vision-btn').addEventListener('click',runVision);$('mic').addEventListener('click',toggleMicrophone);
 $('undo-action').addEventListener('click',undoLatest);
 $('save-token').addEventListener('click',()=>{const value=$('supervisor-token').value.trim();if(!value){notice('Enter the supervisor token.',true);return;}sessionStorage.setItem('lifesync_supervisor',value);$('supervisor-token').value='';$('token-status').textContent='Saved for session';notice('Supervisor token saved in this browser session.');});
 $('reset-store').addEventListener('click',resetStore);$('download-pdf').addEventListener('click',downloadAudit);$('generate-handover').addEventListener('click',generateHandover);$('simulate-telemetry').addEventListener('click',simulateTelemetry);
 $('trace-toggle').addEventListener('click',()=>{const el=$('trace-stream');el.hidden=!el.hidden;$('trace-toggle').textContent=el.hidden?'Show details':'Hide details'});
 document.addEventListener('click',e=>{const approved=e.target.closest('[data-approve]');if(approved)approve(approved.dataset.approve);const resolved=e.target.closest('[data-resolve]');if(resolved)resolveEvent(resolved.dataset.resolve);});
 document.querySelectorAll('.nav-link').forEach(link=>link.addEventListener('click',()=>{document.querySelectorAll('.nav-link').forEach(x=>x.classList.remove('active'));link.classList.add('active')}));
 $('token-status').textContent=sessionStorage.getItem('lifesync_supervisor')?'Saved for session':'Not saved';
}
async function initialize(){
 bind();renderAgents();renderDiff();$('clock').textContent=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date())+' IST';
 try{info=await api('/api/info');$('model-source').textContent=info.agents_llm_enabled?'Specialists: Gemini + policy fallback':'Specialists: deterministic rules';$('integration-source').textContent=info.mode==='LIVE_EXTERNAL'?'External integrations configured':'External integrations disabled';$('nlp-availability').textContent=info.text_enabled?'Gemini configured; intake may incur usage costs.':'Configure Gemini API key in Render to use natural-language reports.';$('voice-status').textContent=info.voice_enabled?'Gemini Live ready':'Gemini credentials not configured';$('mic').disabled=!info.voice_enabled;$('submit-natural').disabled=!info.text_enabled;$('vision-btn').disabled=!info.text_enabled;
  await refresh();await hydrateTrace();startStream();setInterval(refresh,4500);
 }catch(e){notice('Unable to initialize command center: '+e.message,true,false)}
}
initialize();
