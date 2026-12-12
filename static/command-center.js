/* StorePulse Ops — feature-branch event-to-action operations UI.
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
const TYPES={cold_chain:'Refrigeration fault',staff_absence:'Shift coverage gap',supplier_delay:'Supplier late',demand_spike:'Demand surge',stock_mismatch:'Stock discrepancy',courier_delay:'Courier delay',power_outage:'Power disruption',customer_complaint:'Quality complaint',safety_hazard:'Safety hazard',receiving_shortage:'Inbound delivery shortage',pick_face_empty:'Picking shelf empty',near_expiry_batch:'Near-expiry quality batch',rider_handoff_delay:'Packed order awaiting rider',peak_staff_gap:'Peak demand with picker absence'};
let coordinationEventId=null;
let coordinationShownEvents=[],coordinationPendingEvents=[],coordinationRevealHandle=null,coordinationBusy=false;
let refreshTimer=null;
let info=null,state=null,selectedEvidence='inventory',activeRun='',traceEvents=[],agentResults={},currentDiff=null,undoInterval=null,undoRun=null,noticeTimeout=null;
let socket=null,micCtx=null,playCtx=null,micStream=null,worklet=null,players=[],playCursor=0,activeSubmit=false;
let voiceModelReady=false,voicePacketCount=0,voiceError='',silentSink=null,lastVoiceLevel=0,voiceTalkStarted=false;
let voiceTransmitted=0,voiceNonSilent=0,voiceLastSpeechAt=0,voiceStartedAt=0,voiceLastResponseAt=0;
let voiceSignalWatch=null,voicePaused=false,voiceTestAudio=null,voiceTestInProgress=false,voiceNoInputReported=false;
let speechBubble=null,voiceOutcome=null,modelSpoke=false,voiceResultTimer=null;
let voicePreroll=[]; // Bounded PCM captured while Gemini finishes connecting.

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
function setBusy(on){
 activeSubmit=on;
 $('submit-natural').disabled=on||!!socket||!info?.text_enabled;
 $('vision-btn').disabled=on||!info?.text_enabled;
 $('mic').disabled=on||!info?.voice_enabled;
}
function renderStats(s){
 const o=s.operations||{},m=o.metrics||{},ev=s.active_events||[];
 $('metric-events').textContent=ev.length;
 $('metric-held').innerHTML=`${m.held_units??0} <em>units</em>`;
 $('metric-orders').textContent=m.orders_need_review??0;
 $('metric-tasks').textContent=m.open_tasks??0;
 $('metric-staff').innerHTML=`${m.pickers_available??3} <em>/ ${o.staff?.pickers_scheduled??3}</em>`;
 $('state-revision').textContent=`State revision ${o.revision??0}`;
 const risk=(s.risk_summary||'No active disruptions reported');
 $('risk-summary').textContent=risk;
 const banner=document.querySelector('.incident-banner');banner.classList.toggle('has-risk',ev.length>0);banner.classList.toggle('compound-risk',ev.length>1);
 $('situation-level').textContent=ev.length>1?'COMPOUND':ev.length===1?'ATTENTION':'NORMAL';
 $('event-chips').innerHTML=ev.length?ev.map(e=>`<button class="event-chip" type="button" data-resolve="${safe(e.id)}" title="Resolve reported event (supervisor approval required)">${safe(TYPES[e.kind]||words(e.kind))} <span aria-hidden="true">×</span></button>`).join(''):'<span class="muted-text">No active field reports</span>';
 $('side-approvals').textContent=(s.proposals||[]).filter(a=>a.status==='proposed').length;
}
const EFFECT_NAMES={ticket:'Maintenance work order',inventory_hold:'Inventory inspection hold',order_review:'Order exception review',order_exception:'Order exception review',quality_review:'Quality review',chat:'Internal coordination notice',call:'Technician contact request',staffing_review:'Workforce coverage review',coverage_review:'Workforce coverage review',stock_review:'Replenishment review',replenishment_review:'Replenishment review',cycle_count:'Cycle count',dispatch_review:'Dispatch review',route_review:'Route review',workload_review:'Capacity review',safety_review:'Safety inspection',power_review:'Facilities task',cross_event_review:'Continuity case',continuity_review:'Continuity case',stock_transfer:'Inter-store transfer proposal',customer_message:'Customer message proposal'};
function actionTier(a){if(a.outcome?.tier!==undefined)return a.outcome.tier;if(a.kind==='stock_transfer'||a.kind==='customer_message'||a.kind==='call'||a.kind==='picking_priority_override')return 2;if(a.kind==='dispose_stock'||a.kind==='refund'||a.kind==='release_stock')return 3;return 0;}
function renderDecisions(s){
 const pending=(s.proposals||[]).filter(x=>x.status==='proposed');$('decision-count').textContent=`${pending.length} pending`;
 $('decision-list').innerHTML=pending.length?pending.map(a=>{
  const tier=actionTier(a);return `<article class="decision-card"><div class="decision-top"><strong>${safe(a.title)}</strong><span class="tier ${tier===3?'t3':''}">TIER ${tier}</span></div><p>${safe(a.reason)}</p><div class="decision-footer"><span class="status-flag pending">${tier===3?'HUMAN DECISION ONLY':'AWAITING AUTHORIZATION'}</span>${tier===3?'':`<button class="btn small secondary" type="button" data-approve="${safe(a.id)}">Review & approve</button>`}</div></article>`;
 }).join(''):'<div class="empty-block">No supervisor approvals outstanding. Automatic internal effects are shown in the execution ledger.</div>';
}
function ledgerEventName(e){return e?.kind==='receiving_shortage'?'Receiving shortage':e?.kind?(TYPES[e.kind]||words(e.kind)):'Store event';}
function buildEffectGroups(s){
 const events=new Map([...(s.event_history||[]),...(s.active_events||[])].map(e=>[e.id,e]));
 const actions=new Map((s.history||[]).map(a=>[a.id,a]));
 const groups=new Map();
 for(const effect of (s.operations?.recent_effects||[])){
  const action=actions.get(effect.action_id),payload=action?.payload||{};
  const direct=payload.source_event;
  const related=[...new Set(Array.isArray(payload.related_events)?payload.related_events.filter(Boolean):[])].sort();
  const eventKey=String(action?.event_key||'');
  const id=direct||((related.length===1)?related[0]:null)||(!eventKey.startsWith('combined:')&&eventKey.startsWith('evt_')?eventKey.split(':')[0]:null);
  const key=id?'event:'+id:related.length?'shared:'+related.join(','):eventKey.startsWith('combined:')?'legacy:'+effect.action_id:'unlinked';
  if(!groups.has(key))groups.set(key,{key,id,event:events.get(id),related:related.map(x=>({id:x,event:events.get(x)})),kind:id?'event':related.length?'shared':eventKey.startsWith('combined:')?'legacy':'unlinked',effects:[],latest:effect.at});
  const group=groups.get(key);group.effects.push({...effect,reversed:action?.status==='undone'});
  if(String(effect.at)>String(group.latest))group.latest=effect.at;
 }
 return [...groups.values()].sort((a,b)=>String(b.latest).localeCompare(String(a.latest)));
}
function renderEffects(s){
 const root=$('effects-ledger');const previous=new Map([...root.querySelectorAll('details[data-ledger-group]')].map(el=>[el.dataset.ledgerGroup,el.open]));
 const groups=buildEffectGroups(s);
 root.innerHTML=groups.length?groups.map((g,i)=>{
  const title=g.kind==='event'?ledgerEventName(g.event):g.kind==='shared'?'Cross-event coordination':g.kind==='legacy'?'Cross-event coordination (historical)':'Unlinked historical effects';
  const count=g.effects.length,undone=g.effects.filter(e=>e.reversed).length;
  const meta=g.id?'<span class="ledger-event-id">'+safe(g.id)+'</span>':g.kind==='shared'?g.related.map(r=>'<span class="ledger-event-id" title="'+safe(ledgerEventName(r.event))+'">'+safe(r.id)+'</span>').join(''):'<span class="ledger-event-id">Original event link unavailable</span>';
  const status=g.event?.active===1||g.event?.active===true?'Active':g.event?.active===0||g.event?.active===false?'Resolved / closed':'';
  const rows=g.effects.slice().reverse().map(e=>`<article class="ledger-item ${e.reversed?'ledger-reversed':''}"><header><strong><span class="ledger-effect-mark" aria-hidden="true">${e.reversed?'↶':'✓'}</span> ${safe(EFFECT_NAMES[e.kind]||words(e.kind))}</strong><time>${safe(fmt(e.at))}</time></header><p>${(e.changes||[]).map(safe).join(' · ')}</p><small>${e.reversed?'REVERSED':'LOCAL TRANSACTION'} · ${safe(e.action_id)}</small></article>`).join('');
  return `<details class="ledger-event-group" data-ledger-group="${safe(g.key)}" ${(previous.has(g.key)?previous.get(g.key):i===0)?'open':''}><summary><div class="ledger-event-heading"><span class="ledger-event-symbol" aria-hidden="true">↳</span><div><strong>${safe(title)}</strong><div class="ledger-event-meta">${meta}${status?'<span>'+safe(status)+'</span>':''}</div></div></div><div class="ledger-event-right"><span>${count} update${count===1?'':'s'}${undone?' · '+undone+' reversed':''}</span><time>${safe(fmt(g.latest))}</time><span class="ledger-chevron" aria-hidden="true">⌄</span></div></summary><div class="ledger-event-effects">${rows}</div></details>`;
 }).join(''):'<div class="empty-block">No internal updates recorded yet. Report a store event to begin.</div>';
}
function renderEvidence(s){const o=s.operations||{};const mode=selectedEvidence;let rows='';
 if(mode==='inventory'){
  rows=`<table class="data-table"><thead><tr><th>SKU / ITEM</th><th>ZONE</th><th>ON HAND</th><th>HELD</th><th>AVAILABLE</th><th>STATUS</th></tr></thead><tbody>${Object.entries(o.inventory||{}).map(([sku,x])=>`<tr><td>${safe(x.name)}<br><span class="muted-text">${safe(sku)}</span></td><td>${safe(x.zone)}</td><td class="metric-num">${x.on_hand}</td><td class="metric-num">${x.held}</td><td class="metric-num">${x.on_hand-x.held}</td><td><span class="data-tag ${x.held?'warn':'ok'}">${x.held?'Inspection hold':'Available'}</span></td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='receiving'){
  const receipts=o.receiving||[];
  rows=receipts.length?`<table class="data-table"><thead><tr><th>RECEIPT</th><th>SUPPLIER</th><th>PRODUCT</th><th>EXPECTED</th><th>COUNTED</th><th>SHORT</th><th>STATUS</th></tr></thead><tbody>${receipts.slice(-25).reverse().map(x=>`<tr><td class="key">${safe(x.id)}</td><td>${safe(x.supplier_id)}</td><td>${safe(x.sku)}</td><td>${safe(x.expected)}</td><td>${safe(x.counted)}</td><td><span class="data-tag warn">${safe(x.shortfall)}</span></td><td>${safe(words(x.status))}</td></tr>`).join('')}</tbody></table><p class="helper">Physical recount and verification are required before accepted-stock adjustments.</p>`:'<div class="empty-block">No receiving discrepancies recorded.</div>';
 }else if(mode==='pickfaces'){
  const faces=o.pick_faces||{};
  rows=`<div class="muted-line">Pick-face counts are reported; reserve units require physical verification before any movement.</div>
  <table class="data-table"><thead><tr><th>PRODUCT</th><th>PICK LOCATION</th><th>FACE UNITS</th><th>RESERVE UNITS</th><th>REPORTED STATUS</th></tr></thead>
  <tbody>${Object.entries(faces).map(([sku,x])=>`<tr><td class="key">${safe(sku)}</td><td>${safe(x.location)}</td>
  <td class="metric-num">${safe(x.face_units)}</td><td class="metric-num">${safe(x.reserve_units)}</td>
  <td><span class="data-tag ${x.status==='reported_empty'?'warn':'ok'}">${safe(words(x.status))}</span></td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='batches'){
  const batches=o.quality_batches||{};
  rows=`<div class="muted-line">Digital quality holds require qualified physical inspection before stock release or disposal.</div>
  <table class="data-table"><thead><tr><th>BATCH</th><th>SKU</th><th>UNITS</th><th>DAYS TO EXPIRY</th><th>ON HOLD</th><th>REVIEW STATUS</th></tr></thead>
  <tbody>${Object.entries(batches).map(([id,x])=>`<tr><td class="key">${safe(id)}</td><td>${safe(x.sku)}</td><td>${safe(x.quantity)}</td>
  <td>${safe(x.reported_days_until_expiry??x.days_until_expiry)}</td><td>${safe(x.held_qty??0)}</td>
  <td><span class="data-tag ${x.status==='inspection_hold'?'warn':'ok'}">${safe(words(x.supervisor_review||x.status))}</span></td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='handoffs'){
  const handoffs=o.handoff_exceptions||[];
  rows=handoffs.length?`<div class="muted-line">Packed orders requiring dispatch review. No rider has been automatically assigned.</div>
  <table class="data-table"><thead><tr><th>ORDER</th><th>WAIT (MIN)</th><th>REPORTED STATUS</th><th>UPDATED</th></tr></thead><tbody>
  ${handoffs.slice(-20).reverse().map(x=>`<tr><td class="key">${safe(x.order_id)}</td><td class="metric-num">${safe(x.wait_minutes)}</td>
  <td><span class="data-tag warn">${safe(words(x.status))}</span></td><td>${safe(fmt(x.reviewed_at||x.created_at))}</td></tr>`).join('')}</tbody></table>`:'<div class="empty-block">No handoff exceptions recorded.</div>';
 }else if(mode==='orders'){
  const all=o.orders||[];const flagged=all.filter(x=>x.attention);const prioritized=all.filter(x=>x.priority==='expedite');const display=[...new Map([...prioritized,...flagged,...all].map(x=>[x.id,x])).values()];rows=`<div class="muted-line">${flagged.length} flagged for human review from ${all.length} sample orders. No customer order has been cancelled.</div><table class="data-table"><thead><tr><th>ORDER</th><th>SKU</th><th>REPORTED STATUS</th><th>DUE IN</th><th>ATTENTION</th><th>PICKING PRIORITY</th></tr></thead><tbody>${display.slice(0,18).map(x=>`<tr><td>${safe(x.id)}</td><td>${safe(x.sku)}</td><td>${safe(words(x.status))}</td><td>${safe(x.due_in_minutes)} min</td><td><span class="data-tag ${x.attention?'warn':'ok'}">${x.attention?'Needs review':'None'}</span></td><td><span class="data-tag ${x.priority==='expedite'?'warn':'ok'}">${x.priority==='expedite'?'Expedite (approved)':'Standard'}</span></td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='staff'){
  const x=o.staff||{};rows=`<table class="data-table"><thead><tr><th>ROLE</th><th>SCHEDULED</th><th>REPORTED ABSENT</th><th>AVAILABLE</th><th>COVERAGE</th></tr></thead><tbody><tr><td>Pickers</td><td>${x.pickers_scheduled??'—'}</td><td>${x.pickers_reported_absent??0}</td><td>${Math.max(0,(x.pickers_scheduled??0)-(x.pickers_reported_absent??0))}</td><td><span class="data-tag ${(x.pickers_reported_absent??0)?'warn':'ok'}">${safe(words(x.coverage))}</span></td></tr><tr><td>Cashiers</td><td>${x.cashiers_scheduled??'—'}</td><td>${x.cashiers_reported_absent??0}</td><td>${Math.max(0,(x.cashiers_scheduled??0)-(x.cashiers_reported_absent??0))}</td><td>Reported roster</td></tr></tbody></table><p class="helper">Workforce status is reported; no employees are reassigned by this agent.</p>`;
  const load=o.capacity_pressure||[];
  if(load.length)rows+=`<div class="muted-line" style="margin:16px 0 8px">Recent workload reports</div>
  <table class="data-table"><thead><tr><th>ADDITIONAL ORDERS</th><th>AVAILABLE PICKERS</th><th>OPEN ORDERS</th><th>STATUS</th></tr></thead><tbody>
  ${load.slice(-8).reverse().map(x=>`<tr><td>${safe(x.reported_extra_orders)}</td><td>${safe(x.pickers_available)}</td>
  <td>${safe(x.existing_open_orders)}</td><td>${safe(words(x.status))}</td></tr>`).join('')}</tbody></table>`;
 }else if(mode==='supply'){
  const x=o.inbound||{},del=o.deliveries||{};rows=`<table class="data-table"><thead><tr><th>SUPPLIER / ROUTE</th><th>STATUS</th><th>REPORTED DELAY</th><th>VERIFICATION</th></tr></thead><tbody>${Object.entries(x).map(([id,v])=>`<tr><td>${safe(v.name)} <span class="muted-text">${safe(id)}</span></td><td>${safe(words(v.eta_status))}</td><td>${v.eta_delay_minutes||0} min</td><td><span class="data-tag warn">Not supplier-confirmed</span></td></tr>`).join('')}<tr><td>Delivery routes</td><td>${del.active_routes??'—'} active</td><td>${del.reported_delays_minutes??0} min</td><td><span class="data-tag warn">Reported only</span></td></tr></tbody></table>`;
 }else{
  const work=[...(o.work_orders||[]).map(x=>({kind:'Work order',...x})),...(o.tasks||[]).map(x=>({kind:'Task',...x}))];rows=work.length?`<table class="data-table"><thead><tr><th>REFERENCE</th><th>TYPE</th><th>TITLE / ASSIGNMENT</th><th>STATUS</th></tr></thead><tbody>${work.slice(-25).reverse().map(x=>`<tr><td class="key">${safe(x.id)}</td><td>${safe(x.kind)}</td><td>${safe(x.title)}</td><td><span class="data-tag ${x.status==='open'?'warn':'ok'}">${safe(words(x.status))}</span></td></tr>`).join('')}</tbody></table>`:'<div class="empty-block">No work orders or follow-up tasks are open.</div>';
 }
 $('evidence-content').innerHTML=rows;
}
function render(s){state=s;renderStats(s);renderDecisions(s);renderEffects(s);renderEvidence(s);renderMap(s);renderDomainViews(s);renderCoordination(s);}
async function refresh(){if(activeSubmit)return;try{render(await api('/api/state'));}catch(e){notice(e.message,true,false)}}
async function approve(id){if(!sessionStorage.getItem('lifesync_supervisor')){document.querySelector('.auth-gate')?.setAttribute('open','');notice('Open Supervisor credentials and save your token to authorize this action.',true);return;}
 if(!window.confirm('Authorize this action? Check its target and scope. External delivery depends on administrator configuration.'))return;
 try{const r=await api('/api/actions/'+encodeURIComponent(id)+'/approve','POST',{reason:'Authorized by on-duty supervisor'},true);if(r.plan)render(r.plan);else await refresh();notice('Decision recorded. Review the execution ledger for verified effects.');}catch(e){notice(e.message,true);await refresh()}}
async function resolveEvent(id){if(!window.confirm('Mark this reported event resolved? Existing inventory holds and tasks will NOT be reversed automatically.'))return;try{const r=await api('/api/events/'+encodeURIComponent(id)+'/resolve','POST',{},true);render(r);notice('Report resolved. The action plan was recalculated; previously committed effects remain for review.');}catch(e){notice(e.message,true)}}
async function resetStore(){if(!window.confirm('Reset all workspace event records, inventory holds, tasks and audit history? This cannot be undone.'))return;try{const r=await api('/api/demo/reset','POST',{},true);activeRun='';traceEvents=[];coordinationEventId=null;coordinationShownEvents=[];coordinationPendingEvents=[];clearTimeout(coordinationRevealHandle);coordinationRevealHandle=null;coordinationBusy=false;currentDiff=null;agentResults={};render(r.state);renderAgents();renderTrace();renderDiff();notice('Workspace records reset. External systems were not contacted.')}catch(e){notice(e.message,true)}}
function geminiFailureLabel(reason){
 const labels={
   timeout:'Gemini request timed out',
   quota_or_rate_limit:'Gemini usage or rate limit reached',
   authentication_or_access:'Gemini API access rejected',
   model_unavailable:'Gemini model not available for this key',
   provider_unavailable:'Gemini service temporarily unavailable',
   invalid_model_response:'Gemini returned an invalid structured result',
   cancelled:'Gemini request was interrupted',
   provider_error:'Gemini request failed'
 };
 return labels[reason]||'Gemini request could not complete';
}
function analysisSourceLabel(source){
 if(source==='gemini')return 'Gemini analysis';
 if(source==='rules_fallback')return 'Policy analysis (AI unavailable)';
 if(source==='rules')return 'Policy-based analysis';
 return 'Assessment in progress';
}
function renderAgents(){
 $('agent-grid').innerHTML=AGENTS.map(a=>{
  const x=agentResults[a.id]||{},st=x.phase||'ready';
  const working=st==='started'||st==='tool_call';
  const label=st==='finished'||st==='finding'?'Assessment ready':working?'Checking store records':st==='fallback'?'Using verified store policies':'Awaiting report';
  const source=working?'':x.source?analysisSourceLabel(x.source):'';
  const failure='';
  const when=x.updatedAt?' · '+fmt(x.updatedAt):'';
  return `<article class="agent-card ${st==='finished'?'done':working?'working':st==='fallback'?'fallback':''}"><span class="agent-monogram">${a.initial}</span><div class="agent-data"><strong>${safe(a.title)}</strong><small>${safe(label)}${source?' · '+safe(source):''}${failure?safe(failure):''}${safe(when)}</small><p>${safe(x.summary|| (working?'Reading the relevant store records…':'Awaiting the next store event.'))}</p></div></article>`;
 }).join('');
}
function renderTrace(){const out=$('trace-stream');out.innerHTML=traceEvents.length?traceEvents.slice(-50).map(e=>{const p=e.payload||{};const detail=e.phase==='finding'?(p.finding?.summary||'Finding recorded')+' · '+analysisSourceLabel(p.finding?.source):e.phase==='tool_call'?'Read: '+(p.tools||[]).join(', '):e.phase==='action'?(p.changes||[]).join('; '):e.phase==='fallback'?geminiFailureLabel(p.reason)+'; policy-based analysis used':e.phase==='plan'?`Response updated: ${p.diff?.added?.length||0} new actions, ${p.diff?.removed?.length||0} superseded, ${p.diff?.changed?.length||0} revised`:(p.reason||p.role||e.phase);return `<div class="trace-line ${safe(e.phase)}"><time>${safe(fmt(e.at))}</time><strong>${safe(e.agent)}</strong><span>${safe(detail||e.phase)}</span></div>`;}).join(''):'No agent executions yet.'; if(!out.hidden)out.scrollTop=out.scrollHeight;}
function presentNextCoordinationEvent(){
 coordinationRevealHandle=null;
 const next=coordinationPendingEvents.shift();
 if(!next)return;
 coordinationShownEvents.push(next);
 if(next.phase==='finished')coordinationBusy=false;
 renderCoordination(state);
 if(coordinationPendingEvents.length){
   coordinationRevealHandle=setTimeout(presentNextCoordinationEvent,220);
 }
}
function queueCoordinationEvent(evt,immediate=false){
 if(immediate){
  coordinationShownEvents.push(evt);
  if(evt.phase==='finished')coordinationBusy=false;
  return;
 }
 coordinationPendingEvents.push(evt);
 if(!coordinationRevealHandle){
   // The pause is only for readability; timestamps and outcomes come from the real trace.
   coordinationRevealHandle=setTimeout(presentNextCoordinationEvent,150);
 }
}
function showCoordinationChecking(message='StorePulse is checking store context and next actions…'){
 if(!coordinationBusy){
  clearTimeout(coordinationRevealHandle);coordinationRevealHandle=null;
  coordinationShownEvents=[];coordinationPendingEvents=[];
 }
 coordinationBusy=true;
 const label=$('coordination-state');
 if(label)label.textContent='Checking next actions';
 const summary=$('coordination-summary');
 if(summary)summary.textContent=message;
 renderCoordination(state);
}
function onTrace(evt,immediate=false){
 if(!evt?.run_id)return;
 if(evt.run_id!==activeRun){
  activeRun=evt.run_id;traceEvents=[];agentResults={};
  clearTimeout(coordinationRevealHandle);coordinationRevealHandle=null;
  coordinationShownEvents=[];coordinationPendingEvents=[];coordinationBusy=true;
  $('current-run').textContent=`${evt.run_id} · ${fmt(evt.at)}`;
 }
 if(traceEvents.some(x=>x.agent===evt.agent&&x.phase===evt.phase&&x.at===evt.at&&JSON.stringify(x.payload||{})===JSON.stringify(evt.payload||{})))return;
 traceEvents.push(evt);const p=evt.payload||{};
 if(evt.agent==='Coordination')queueCoordinationEvent(evt,immediate);
 if(evt.agent==='Intake'&&evt.phase==='started')coordinationBusy=true;
 if(AGENTS.some(x=>x.id===evt.agent)){const existing=agentResults[evt.agent]||{};agentResults[evt.agent]={...existing,phase:evt.phase,source:p.finding?.source||p.source||existing.source,summary:p.finding?.summary||existing.summary,updatedAt:evt.at||existing.updatedAt,failureReason:evt.phase==='fallback'?(p.reason||'provider_error'):existing.failureReason};}
 if(evt.phase==='plan'&&p.diff){currentDiff={diff:p.diff,version:p.version,conflicts:p.conflicts||[]};renderDiff();}
 renderAgents();renderTrace();renderAgentRunHealth();renderCoordination(state);
 if(evt.phase==='action'||evt.phase==='plan'||(evt.agent==='Coordination'&&evt.phase==='applied')){
  clearTimeout(refreshTimer);refreshTimer=setTimeout(refresh,300);
 }
}

/* A factual live cascade: each step comes from an action status emitted by the
   orchestrator, or from the persisted action/operations ledger after a refresh. */
const DEPARTMENT_ICON_PATHS={
 Receiving:'<rect x="3" y="4" width="18" height="6" rx="1"/><rect x="3" y="14" width="18" height="6" rx="1"/><path d="M8 7h8M8 17h8"/>',
 Inventory:'<path d="m12 3 9 5-9 5-9-5 9-5ZM3 8v9l9 5 9-5V8M12 13v9"/>',
 Fulfilment:'<path d="M6 8h12l-1 13H7L6 8ZM9 9V6a3 3 0 0 1 6 0v3"/>',
 Replenishment:'<path d="M3 6h11v11H3zM14 9h4l3 4v4h-7M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM18 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z"/>',
 Supervisor:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>',
 Workforce:'<circle cx="9" cy="8" r="3"/><path d="M3 21v-2a6 6 0 0 1 12 0v2M17 5a3 3 0 0 1 0 6M19 14c1.6.8 2 2 2 5v2"/>',
 Dispatch:'<path d="M3 6h11v11H3zM14 9h4l3 4v4h-7M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM18 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z"/>',
 Picking:'<path d="M5 9h14v10H5zM8 9V6h8v3M8 14h8"/>',
 Delivery:'<path d="M3 6h11v11H3zM14 9h4l3 4v4h-7M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM18 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z"/>',
 Maintenance:'<path d="M14 7a5 5 0 0 0-6 6L3 18l3 3 5-5a5 5 0 0 0 6-6l-3 3-3-3 3-3Z"/>',
 Safety:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="M12 7v6M12 17h.01"/>',
 Quality:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
 Facilities:'<path d="M5 21V8l7-5 7 5v13M9 21v-6h6v6M9 10h.01M15 10h.01"/>',
 Operations:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>'
};
function departmentIcon(name){
 const path=DEPARTMENT_ICON_PATHS[name]||DEPARTMENT_ICON_PATHS.Operations;
 return '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'+path+'</svg>';
}

function coordinationStatus(phase){
 return ({queued:'Queued',executing:'Applying',applied:'Updated',approval_required:'Needs approval',
          review_required:'Needs review',human_only:'Human decision',failed:'Failed'}[phase]||'Queued');
}
function renderCoordination(snapshot=state){
 const panel=$('coordination-panel');if(!panel)return;
 const entries=coordinationShownEvents;
 const overview=entries.find(e=>e.phase==='overview');
 const evtId=overview?.payload?.event_id||traceEvents.find(e=>e.agent==='Intake'&&e.phase==='finished')?.payload?.event_id;
 const latest=(snapshot?.active_events||[]).find(e=>e.id===evtId)||null;
 const steps=new Map();
 for(const e of entries){
  const p=e.payload||{};if(!p.action_id)continue;
  const old=steps.get(p.action_id)||{};
  steps.set(p.action_id,{...old,id:p.action_id,department:p.department||old.department||'Operations',
    title:p.title||old.title||'Operational update',kind:p.kind||old.kind,phase:e.phase,
    changes:p.changes||old.changes||[],reason:p.reason||old.reason||''});
 }
 for(const step of steps.values()){
   const record=(snapshot?.history||[]).find(a=>a.id===step.id);
   if(record){
    if(record.status==='executed_demo'||record.status==='executed_real'||record.status==='confirmed'){
      step.phase='applied';
      const effect=(snapshot?.operations?.recent_effects||[]).find(x=>x.action_id===step.id);
      if(effect?.changes?.length)step.changes=effect.changes;
    }else if(record.status==='superseded')step.phase='review_required';
    else if(record.status==='failed')step.phase='failed';
   }
 }
 const count=[...steps.values()].filter(x=>x.phase==='applied').length;
 const pending=[...steps.values()].filter(x=>x.phase==='approval_required'||x.phase==='human_only'||x.phase==='review_required').length;
 const inProgress=[...steps.values()].some(x=>x.phase==='queued'||x.phase==='executing');
 $('coordination-state').textContent=steps.size?(inProgress||coordinationPendingEvents.length?'StorePulse is coordinating next actions':count+' updated · '+pending+' awaiting review'):(coordinationBusy?'StorePulse is checking next actions':evtId?'Checking recorded store context':'Waiting for event');
 const details=latest?.details||{};
 const headline=latest?(TYPES[latest.kind]||words(latest.kind))+
  (details.expected_quantity!=null&&details.received_quantity!=null?' · '+(details.expected_quantity-details.received_quantity)+' '+(details.sku||'')+' units short':'')
  :'Store context and operational actions';
 $('coordination-summary').textContent=steps.size?headline:coordinationBusy?'StorePulse is checking inventory, orders, receiving, staffing and other connected store records…':'When a report arrives, approved internal updates and pending decisions appear here as they are recorded.';
 const metrics=snapshot?.operations?.metrics||{};
 const metricData=[['Internal updates',count],['Pending decisions',pending],['Orders under review',metrics.orders_need_review??0],
                   ['Open follow-ups',metrics.open_tasks??0]];
 $('coordination-metrics').innerHTML=steps.size?metricData.map(([name,value])=>
  '<div class="coordination-metric"><strong>'+safe(value)+'</strong><span>'+safe(name)+'</span></div>').join(''):'';
 $('coordination-steps').innerHTML=steps.size?[...steps.values()].map((step,i)=>{
   const description=step.phase==='applied'?(step.changes.join(' · ')||'Internal record updated'):
    step.phase==='approval_required'?'Waiting for supervisor authorization; no external action performed':
    step.phase==='human_only'?'Requires qualified human decision':
    step.phase==='executing'?'Applying approved changes to operational records':
    step.reason||'Reviewing store context and dependencies';
   return '<article class="coord-step" data-status="'+safe(step.phase)+'">'+
    '<div class="coord-step-index" title="'+safe(step.department)+'">'+departmentIcon(step.department)+'</div><div>'+
    '<span class="coord-dept">'+String(i+1).padStart(2,'0')+' · '+safe(step.department)+'</span><h3>'+safe(step.title)+'</h3>'+
    '<p>'+safe(description)+'</p><button type="button" class="coord-inspect" data-coordination-inspect="'+safe(step.department)+'" data-coordination-kind="'+safe(step.kind||'')+'">Inspect record</button></div>'+
    '<span class="coord-step-status">'+safe(coordinationStatus(step.phase))+'</span></article>';
 }).join(''):coordinationBusy?'<div class="coord-checking"><span class="coord-checking-spinner" aria-hidden="true"></span><div><strong>StorePulse is checking what needs to happen next</strong><p>Reading the shared store context and evaluating affected departments…</p></div></div>':'<div class="empty-block">Listening for a new report. No actions have been generated yet.</div>';
 $('coordination-review').hidden=!pending;
}
async function loadRunTrace(runId){
 if(!runId)return;
 try{
  const r=await api('/api/agents/trace?run_id='+encodeURIComponent(runId)+'&limit=250');
  const events=r.events||[];
  if(activeRun!==runId)return;
  if(!traceEvents.length||traceEvents[0].run_id!==runId){
   traceEvents=[];coordinationShownEvents=[];coordinationPendingEvents=[];
   clearTimeout(coordinationRevealHandle);coordinationRevealHandle=null;
  }
  for(const e of events)onTrace(e);
  renderCoordination(state);
 }catch(e){console.warn('Coordination trace unavailable:',e.message)}
}

async function hydrateTrace(){try{const r=await api('/api/agents/trace?limit=150');const events=(r.events||[]);if(!events.length)return;for(const e of events)onTrace(e,true);}catch(e){console.warn('Trace history unavailable:',e.message)}}
function startStream(){const stream=new EventSource('/api/agents/stream');stream.onopen=()=>{$('agent-stream-status').textContent='Stream connected';$('agent-stream-status').classList.add('green')};stream.onerror=()=>{$('agent-stream-status').textContent='Reconnecting…';$('agent-stream-status').classList.remove('green')};stream.onmessage=e=>{try{onTrace(JSON.parse(e.data))}catch(err){console.error('Trace parse:',err)}};}
function renderDiff(){if(!currentDiff){$('diff-version').textContent='Awaiting new report';$('plan-diff').innerHTML='<div class="empty-block" style="grid-column:1/-1">Plan differences appear after the next report.</div>';$('plan-conflicts').textContent='';return;}
 const d=currentDiff.diff||{};$('diff-version').textContent='Updated after latest report';
 $('plan-diff').innerHTML=[['added','Added',d.added||[]],['removed','Superseded',d.removed||[]],['changed','Changed',d.changed||[]]].map(([kind,label,arr])=>`<div class="diff-piece ${kind}"><strong>${arr.length}</strong><span>${label.toUpperCase()}</span><div class="diff-detail">${arr.length?arr.slice(0,4).map(x=>safe(explainKey(x))).join('<br>'):'None'}</div></div>`).join('');
 $('plan-conflicts').textContent=(currentDiff.conflicts||[]).join(' · ');
}
function explainKey(key){const k=String(key);const hit=(state?.history||[]).find(x=>x.event_key===k);return hit?.title||k.split(':').slice(-1)[0].replace(/_/g,' ');}
function renderMap(s){const k=new Set((s.active_events||[]).map(e=>e.kind));const active={equipment:k.has('cold_chain')||k.has('power_outage'),
 inventory:k.has('cold_chain')||k.has('stock_mismatch')||k.has('supplier_delay')||k.has('pick_face_empty')||k.has('near_expiry_batch')||k.has('receiving_shortage'),
 orders:k.has('cold_chain')||k.has('demand_spike')||k.has('courier_delay')||k.has('customer_complaint')||k.has('pick_face_empty')||k.has('near_expiry_batch')||k.has('rider_handoff_delay')||k.has('peak_staff_gap'),
 people:k.has('staff_absence')||k.has('demand_spike')||k.has('peak_staff_gap'),
 supplier:k.has('supplier_delay')||k.has('receiving_shortage'),
 delivery:k.has('courier_delay')||k.has('rider_handoff_delay')};
 const nodes=[['equipment','Equipment',85,50],['inventory','Inventory',287,50],['orders','Orders',490,50],['people','Workforce',85,165],['supplier','Suppliers',287,165],['delivery','Delivery',490,165]];const edges=[[0,1],[1,2],[3,2],[4,1],[5,2],[0,3]];
 $('consequence-map').innerHTML=`<svg viewBox="0 0 575 226" role="img" aria-label="Equipment, stock, orders, workforce, suppliers and delivery dependencies">${edges.map(([a,b])=>{const p=nodes[a],q=nodes[b],on=active[p[0]]&&active[q[0]];return `<path class="graph-edge ${on?'on':''}" d="M ${p[2]} ${p[3]} L ${q[2]} ${q[3]}" />`}).join('')}${nodes.map(([key,name,x,y])=>`<g><rect class="graph-node ${active[key]?'on':''}" x="${x-67}" y="${y-21}" width="134" height="53" rx="9"/><text class="node-name" x="${x}" y="${y+1}" text-anchor="middle">${safe(name)}</text><text class="node-sub" x="${x}" y="${y+17}" text-anchor="middle">${active[key]?'Review impacted':'No report'}</text></g>`).join('')}</svg>`;
}
function applyResult(r){
 if(activeRun!==r.run_id || (traceEvents.length&&traceEvents[0].run_id!==r.run_id)){
  traceEvents=[];clearTimeout(coordinationRevealHandle);coordinationRevealHandle=null;
  coordinationShownEvents=[];coordinationPendingEvents=[];coordinationBusy=true;
 }
 state=r.state;activeRun=r.run_id;render(state);loadRunTrace(r.run_id);agentResults=Object.fromEntries((r.findings||[]).map(x=>[x.agent,{phase:'finished',summary:x.summary,source:x.source}]));renderAgents();renderAgentRunHealth();currentDiff={diff:r.diff,version:r.plan_version,conflicts:r.conflicts};renderDiff();$('current-run').textContent=`${r.run_id} · latest report`;notice(`${r.auto_executed?.length||0} reversible internal actions committed; ${state.proposals.filter(x=>x.status==='proposed').length} decisions awaiting review.`);if(r.auto_executed?.length)startUndo(r.run_id);}
function startUndo(id){clearInterval(undoInterval);undoRun=id;const banner=$('undo-banner');banner.hidden=false;let left=5;$('undo-seconds').textContent=left;undoInterval=setInterval(()=>{left--;if(left<=0){clearInterval(undoInterval);banner.hidden=true;undoRun=null;}else $('undo-seconds').textContent=left},1000);}
async function undoLatest(){if(!undoRun)return;try{const r=await api(`/api/agents/${encodeURIComponent(undoRun)}/undo`,'POST',{});clearInterval(undoInterval);$('undo-banner').hidden=true;undoRun=null;render(r.state);notice('Reversible internal changes undone. External actions were not contacted.');}catch(e){notice(e.message,true)}}
function showTypedOutcome(result){
 const event=(result.state?.active_events||[]).find(x=>x.id===result.event_id);
 const label=TYPES[event?.kind]||'Store event';
 const completed=(result.auto_executed||[]).length;
 const pending=(result.state?.proposals||[]).filter(x=>x.status==='proposed'&&
   (x.payload?.source_event===result.event_id||String(x.event_key||'').startsWith('combined:')))
   .filter(x=>actionTier(x)===2||['receipt_supervisor_ack','expiry_supervisor_ack','rider_supervisor_ack'].includes(x.kind))
   .map(x=>x.title).slice(0,3);
 showVoiceOutcome({
   event_id:result.event_id,
   title:label,
   headline:completed?label+' recorded. '+completed+' internal store update'+(completed===1?' was':'s were')+' completed.':
     label+' recorded. No internal updates have been confirmed yet.',
   auto_executed:completed,
   pending,
   next_step:pending.length?
     'The relevant teams can review the recorded work. A supervisor must authorize the outstanding decision before any consequential action.':
     'Review the affected store records and assigned tasks. Reported facts still require the appropriate on-site verification.',
   next_destination:pending.length?'decisions':'evidence'
 });
}
async function runNatural(){
 if(activeSubmit||socket)return;
 const txt=$('natural-report').value.trim();
 if(txt.length<5){notice('Describe the event with a little more detail before submitting.',true);return;}
 $('voice-result').hidden=true;voiceOutcome=null;
 setBusy(true);
 showCoordinationChecking('StorePulse is understanding the report and checking affected teams…');
 try{
  const interpreted=await api('/api/events/interpret','POST',{text:txt});
  const r=await api('/api/agents/intake','POST',interpreted.draft);
  applyResult(r);
  showTypedOutcome(r);
 }catch(e){notice('The report needs clarification: '+e.message,true,false);}
 finally{setBusy(false);}
}
async function runVision(){const file=$('photo-file').files?.[0];if(!file){notice('Select a chiller, stock or safety photo first.',true);return;}if(file.size>1_000_000){notice('Photo must be 1MB or smaller.',true);return;}setBusy(true);try{const data=await new Promise((res,rej)=>{const reader=new FileReader();reader.onload=()=>res(reader.result.split(',')[1]);reader.onerror=rej;reader.readAsDataURL(file)});const r=await api('/api/vision/intake','POST',{image_base64:data,mime_type:file.type});applyResult(r);}catch(e){notice(e.message,true)}finally{setBusy(false)}}
async function generateHandover(){try{const r=await api('/api/agents/handover');$('handover-content').innerHTML=`<div>${safe(r.lines.join('\n'))}</div><button type="button" class="btn small secondary" id="speak-briefing" style="margin-top:10px">Speak briefing</button>`;$('speak-briefing').addEventListener('click',()=>{if(!('speechSynthesis'in window)){notice('Speech playback unavailable in this browser.',true);return;}window.speechSynthesis.cancel();const u=new SpeechSynthesisUtterance(r.lines.join('. '));u.rate=.97;window.speechSynthesis.speak(u);});}catch(e){notice(e.message,true)}}
async function downloadAudit(){try{const r=await fetch('/api/reports/incident.pdf',{headers:{'X-Supervisor-Token':sessionStorage.getItem('lifesync_supervisor')||''}});if(!r.ok)throw Error('Supervisor token required to export the incident record.');const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='storepulse-operational-incident-record.pdf';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){notice(e.message,true)}}
async function simulateTelemetry(){try{const r=await api('/api/telemetry/simulate','POST',{asset:'CHILL-01',observed_temperature_c:5.5,change_per_minute_c:0.1,monitoring_alert_threshold_c:8,horizon_minutes:60});$('forecast-result').textContent=`Projected monitoring threshold in ${r.forecast.minutes_to_monitoring_alert} minutes. ${r.created_event?'An event was recorded.':'No event was recorded.'} This is not a food-safety prediction.`;if(r.created_event)applyResult(r.pipeline);}catch(e){notice(e.message,true)}}
function showEvidence(name){selectedEvidence=name;document.querySelectorAll('[data-evidence]').forEach(el=>{const yes=el.dataset.evidence===name;el.classList.toggle('selected',yes);el.setAttribute('aria-selected',String(yes))});if(state)renderEvidence(state);}
// Gemini Live audio bridge; never inserts provider keys in client-side JavaScript.
// Model transcription is incremental. Merge fragments into one bubble per speaker turn.
function mergeSpeech(previous,fragment){
 const a=String(previous||'').trim(),b=String(fragment||'').trim();
 if(!b)return a;if(!a)return b;
 if(b===a||a.endsWith(b))return a;if(b.startsWith(a))return b;
 let overlap=0;for(let n=Math.min(a.length,b.length);n>0;n--){if(a.slice(-n).toLowerCase()===b.slice(0,n).toLowerCase()){overlap=n;break;}}
 const suffix=b.slice(overlap);
 const glue=/^[,.:;!?°%)]/.test(suffix)||/\s$/.test(a)?'':' ';
 return (a+glue+suffix).replace(/\s+([,.:;!?°%])/g,'$1');
}
function finishTranscript(){speechBubble=null;}
function say(w,chunk){
 const speaker=w==='operator'?'Worker':'StorePulse';
 if(!speechBubble||speechBubble.speaker!==speaker){
   finishTranscript();const p=document.createElement('p');p.className='voice-utterance';
   const b=document.createElement('b');b.textContent=speaker+': ';
   const span=document.createElement('span');p.append(b,span);$('transcript').appendChild(p);
   speechBubble={speaker,span,text:''};
 }
 speechBubble.text=mergeSpeech(speechBubble.text,chunk);speechBubble.span.textContent=speechBubble.text;
 $('transcript').scrollTop=$('transcript').scrollHeight;
}
function setVoiceFlow(stage){
 document.querySelectorAll('.voice-flow span').forEach((node,i)=>{node.classList.toggle('active',i===stage);node.classList.toggle('completed',i<stage);});
}
function showVoiceOutcome(d){
 voiceOutcome=d;setVoiceFlow(3);const box=$('voice-result');if(!box)return;box.hidden=false;
 $('voice-result-title').textContent=d.title||'Report coordinated';
 $('voice-result-event-id').textContent=d.event_id||'';$('voice-result-event-id').hidden=!d.event_id;
 $('voice-result-summary').textContent=d.headline||'Report recorded; review the operational changes.';
 $('voice-result-done').textContent=String(d.auto_executed??0)+' internal update'+(Number(d.auto_executed)===1?'':'s')+' recorded';
 $('voice-pending-row').hidden=!d.pending?.length;
 $('voice-result-pending').textContent=d.pending?.length?'Supervisor review required: '+d.pending.join('; '):'';
 $('voice-result-next').textContent=d.next_step||'Review the assigned tasks and any supervisor approvals.';
 $('voice-result-decisions').textContent=d.next_destination==='decisions'?'Review supervisor decision':'View assigned tasks';
}
function speakVoiceOutcome(){
 if(!voiceOutcome||!('speechSynthesis' in window))return;
 speechSynthesis.cancel();const u=new SpeechSynthesisUtterance(voiceOutcome.headline+' '+voiceOutcome.next_step);u.lang='en-IN';u.rate=.95;speechSynthesis.speak(u);
}
function playback(b64){if(!playCtx)return;const raw=Uint8Array.from(atob(b64),c=>c.charCodeAt(0)),count=Math.floor(raw.length/2),buffer=playCtx.createBuffer(1,count,24000),view=new DataView(raw.buffer);for(let i=0;i<count;i++)buffer.getChannelData(0)[i]=view.getInt16(i*2,true)/32768;const src=playCtx.createBufferSource();src.buffer=buffer;src.connect(playCtx.destination);playCursor=Math.max(playCtx.currentTime+.03,playCursor);src.start(playCursor);playCursor+=count/24000;players.push(src);src.onended=()=>players=players.filter(x=>x!==src)}
function stopPlayback(){players.forEach(p=>{try{p.stop()}catch{}});players=[];if(playCtx)playCursor=playCtx.currentTime;}
function voiceStage(id,text){const node=$(id);if(node)node.textContent=text;}
function voiceFailure(message){voiceError=message;const node=$('voice-problem');if(node){node.hidden=false;node.textContent=message;}voiceStage('voice-status',message);notice(message,true,false);}
// Microphone permission is not proof that a usable signal exists.
function micConstraints(){
 const id=$('voice-device')?.value||'';
 const raw=Boolean($('voice-raw')?.checked);
 return {audio:{channelCount:1,...(id?{deviceId:{exact:id}}:{}),
   echoCancellation:!raw,noiseSuppression:!raw,autoGainControl:!raw}};
}
function signalPercent(rms){
 if(!Number.isFinite(rms)||rms<=0.00002)return 0;
 return Math.min(100,Math.max(1,Math.round((20*Math.log10(rms)+60)*2)));
}
async function listMicrophoneDevices(){
 const select=$('voice-device');if(!select||!navigator.mediaDevices?.enumerateDevices)return;
 const preferred=select.value;
 const devices=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='audioinput');
 select.replaceChildren(new Option('System default microphone',''));
 devices.forEach((device,i)=>{if(device.deviceId)select.add(new Option(device.label||('Microphone '+(i+1)),device.deviceId));});
 if([...select.options].some(option=>option.value===preferred))select.value=preferred;
 voiceStage('voice-source','Available microphone sources: '+devices.length+'. Selected: '+(select.selectedOptions[0]?.textContent||'System default')+'.');
}
function micCaptureDetails(stream){
 const track=stream.getAudioTracks()[0];if(!track)return;
 const settings=track.getSettings?.()||{};
 voiceStage('voice-source','Captured from: '+(track.label||'Unnamed input')+' · '+(settings.sampleRate||'device')+' Hz · '+(track.enabled?'enabled':'disabled')+' · '+(track.muted?'MUTED':'unmuted'));
}
async function checkVoiceReadiness(){
 if(socket){voiceFailure('Stop the Gemini session before testing or switching your microphone.');return;}
 if(voiceTestInProgress)return;
 voiceTestInProgress=true;voiceTestAudio=null;$('voice-play-test').disabled=true;
 voiceStage('voice-test-result','Listening locally for 4 seconds. Speak continuously into the selected microphone.');
 voiceStage('check-capture','Testing actual samples…');
 voiceStage('check-websocket','Not needed for local mic test');
 voiceStage('check-gemini','Not needed for local mic test');
 $('voice-problem').hidden=true;
 let stream,context,node,sink;let packets=0,nonSilent=0,peak=0;
 const chunks=[];
 try{
  if(!window.isSecureContext&&!['localhost','127.0.0.1'].includes(location.hostname))throw Error('HTTPS is required for microphone capture.');
  if(!navigator.mediaDevices?.getUserMedia||!window.AudioWorkletNode)throw Error('Browser does not support getUserMedia and AudioWorklet. Use recent Chrome or Edge.');
  stream=await navigator.mediaDevices.getUserMedia(micConstraints());
  await listMicrophoneDevices();micCaptureDetails(stream);
  voiceStage('check-mic','Permission granted');
  const track=stream.getAudioTracks()[0];
  if(!track||track.muted||!track.enabled)throw Error('Microphone device is disabled or muted. Check the operating system microphone input settings.');
  context=new AudioContext();await context.resume();
  await context.audioWorklet.addModule('/static/pcm-worklet.js?v=voice-check-2');
  node=new AudioWorkletNode(context,'lifesync-microphone');
  sink=context.createGain();sink.gain.value=0;
  context.createMediaStreamSource(stream).connect(node);node.connect(sink);sink.connect(context.destination);
  node.port.onmessage=e=>{
   if(e.data instanceof ArrayBuffer){packets++;chunks.push(new Int16Array(e.data));}
   else if(e.data?.type==='level'){
    const rms=e.data.rms||0;peak=Math.max(peak,e.data.peak||0);
    if(rms>=0.0018)nonSilent++;
    const pct=signalPercent(rms);$('voice-meter-fill').style.width=pct+'%';
    voiceStage('voice-chunks',packets+' packets · '+nonSilent+' with signal');
   }
  };
  await new Promise(resolve=>setTimeout(resolve,4000));
  const total=chunks.reduce((n,c)=>n+c.length,0);
  const pcm=new Int16Array(total);let offset=0;
  for(const x of chunks){pcm.set(x,offset);offset+=x.length;}
  voiceTestAudio=pcm;$('voice-play-test').disabled=total===0;
  if(nonSilent>=3){
   voiceStage('check-capture','Speech signal detected');
   voiceStage('voice-test-result','Mic test passed: '+nonSilent+' non-silent frames; peak '+Math.round(peak*100)+'%. Click Listen to hear your recording, then start Gemini voice.');
  }else{
   voiceStage('check-capture','SILENCE detected');
   voiceStage('voice-test-result','Captured '+packets+' PCM frames but almost no sound. Select another microphone, unmute it in system settings and repeat this test.');
   voiceFailure('Microphone input is silent even though permission was granted. Check the selected input device and OS mute settings.');
  }
 }catch(e){voiceStage('check-capture','Input test failed');voiceFailure((e.name||'Mic')+': '+e.message);}
 finally{
  try{node?.disconnect();sink?.disconnect();}catch{}
  stream?.getTracks().forEach(t=>t.stop());
  if(context)try{await context.close();}catch{}
  voiceTestInProgress=false;
 }
}
async function playTestAudio(){
 if(!voiceTestAudio?.length)return;
 const ctx=new AudioContext();await ctx.resume();
 const b=ctx.createBuffer(1,voiceTestAudio.length,16000);
 const ch=b.getChannelData(0);for(let i=0;i<voiceTestAudio.length;i++)ch[i]=voiceTestAudio[i]/32768;
 const src=ctx.createBufferSource();src.buffer=b;src.connect(ctx.destination);src.start();
 src.onended=()=>ctx.close().catch(()=>{});
}
function setMicrophoneLabel(label){
 const element=$('mic-label');if(element)element.textContent=label;
 const button=$('mic');button.setAttribute('aria-label',label);button.title=label;
}
async function stopMicrophone(reason='Disconnected'){
 const previous=socket;socket=null;voiceModelReady=false;
 try{if(previous&&previous.readyState===WebSocket.OPEN)previous.send(JSON.stringify({type:'audio_end'}));}catch{}
 try{previous?.close(1000,'Client disconnected');}catch{}
 worklet?.disconnect();worklet=null;
 silentSink?.disconnect();silentSink=null;
 micStream?.getTracks().forEach(track=>track.stop());micStream=null;
 if(micCtx){try{await micCtx.close();}catch{}micCtx=null;}
 stopPlayback();if(playCtx){try{await playCtx.close();}catch{}playCtx=null;}
 setMicrophoneLabel('Speak report');$('mic').setAttribute('aria-pressed','false');$('mic').closest('.report-composer').classList.remove('is-live');updateVoiceWave(0);$('voice-status').textContent=reason;
 $('submit-natural').disabled=activeSubmit||!info?.text_enabled;
 voiceStage('check-capture','Stopped');voiceStage('check-websocket','Disconnected');
 voiceStage('check-gemini','Not connected');
 
 if($('voice-meter-fill'))$('voice-meter-fill').style.width='0%';
 if($('finish-voice')){$('finish-voice').disabled=true;$('finish-voice').textContent='Done speaking';}
 clearInterval(voiceSignalWatch);voiceSignalWatch=null;voicePaused=false;voicePreroll=[];lastVoiceLevel=0;
}
function updateVoiceWave(level){
 const bars=document.querySelectorAll('#view-report .voice-wave i');
 bars.forEach((bar,i)=>{const envelope=0.3+0.7*Math.sin(Math.PI*(i+1)/(bars.length+1));bar.style.height=(3+Math.min(100,Math.max(0,level))*0.26*envelope)+'px';});
}
async function toggleMicrophone(){
 if(socket){await stopMicrophone('Voice stopped');return;}
 if($('mic').getAttribute('aria-pressed')==='true')return;
 if(!info?.voice_enabled){voiceFailure('Voice is not configured.');return;}
 if(!window.isSecureContext&&!['localhost','127.0.0.1'].includes(location.hostname)){voiceFailure('HTTPS is required for microphone capture.');return;}
 $('mic').setAttribute('aria-pressed','true');$('mic').closest('.report-composer').classList.add('is-live');
 $('voice-session').hidden=false;
 $('submit-natural').disabled=true;
 clearTimeout(voiceResultTimer);voiceOutcome=null;modelSpoke=false;
 $('voice-result').hidden=true;setVoiceFlow(0);speechBubble=null;$('transcript').replaceChildren();
 voiceError='';$('voice-problem').hidden=true;voicePacketCount=0;voiceTalkStarted=false;voiceTransmitted=0;voiceNonSilent=0;voiceLastSpeechAt=0;voiceStartedAt=Date.now();voicePaused=false;voiceNoInputReported=false;voiceLastResponseAt=0;voicePreroll=[];lastVoiceLevel=0;
 if(!info?.voice_enabled){voiceFailure('Gemini credentials are not configured on this staging service. Check its Render environment settings.');return;}
 if(!window.isSecureContext&&!['localhost','127.0.0.1'].includes(location.hostname)){voiceFailure('HTTPS is required for microphone capture.');return;}
 try{
  voiceStage('voice-status','Requesting microphone permission…');
  micStream=await navigator.mediaDevices.getUserMedia(micConstraints());
  await listMicrophoneDevices();micCaptureDetails(micStream);
  const micTrack=micStream.getAudioTracks()[0];
  if(micTrack){micTrack.onmute=()=>voiceFailure('Selected microphone became muted. Check your device and OS settings.');micTrack.onended=()=>{if(socket)voiceFailure('Microphone input ended. Reconnect and restart the voice session.');};}
  voiceStage('check-mic','Permission granted');
  micCtx=new AudioContext();await micCtx.resume();
  playCtx=new AudioContext();await playCtx.resume();
  await micCtx.audioWorklet.addModule('/static/pcm-worklet.js?v=voice-check-2');
  worklet=new AudioWorkletNode(micCtx,'lifesync-microphone');
  silentSink=micCtx.createGain();silentSink.gain.value=0;
  micCtx.createMediaStreamSource(micStream).connect(worklet);worklet.connect(silentSink);silentSink.connect(micCtx.destination);
  voiceStage('check-capture','Recording');voiceStage('voice-status','Connecting to server…');
  const proto=location.protocol==='https:'?'wss':'ws';
  const ws=new WebSocket(`${proto}://${location.host}/ws/live`);socket=ws;ws.binaryType='arraybuffer';
  worklet.port.onmessage=e=>{
   if(e.data instanceof ArrayBuffer){
    voicePacketCount++;
    // Gemini's server-side VAD expects continuous PCM. Filtering low-level packets
    // clipped quiet Telugu/Hindi speech and could leave the provider idle.
    if(!voicePaused && ws.readyState===WebSocket.OPEN){
      if(!voiceModelReady){
        voicePreroll.push(e.data);
        if(voicePreroll.length>30)voicePreroll.shift(); // only 1.2s, never unbounded audio
      }else if(ws.bufferedAmount<256_000){
        ws.send(e.data);voiceTransmitted++;
      }else if(voicePacketCount%50===0){
        voiceStage('voice-guidance','Network is slow: microphone audio is temporarily backlogged. Continue speaking or reconnect.');
      }
    }
    if(voicePacketCount%12===0)voiceStage('voice-chunks',voicePacketCount+' captured · '+voiceTransmitted+' transmitted · '+voiceNonSilent+' with signal');
   }else if(e.data?.type==='level'){
    const rms=e.data.rms||0;const level=signalPercent(rms);lastVoiceLevel=level;
    $('voice-meter-fill').style.width=level+'%';updateVoiceWave(voicePaused?0:level);
    if(rms>=0.0007){voiceNonSilent++;voiceLastSpeechAt=Date.now();voiceTalkStarted=true;voiceNoInputReported=false;}
   }else if(e.data?.type==='input_missing'){
    voiceStage('check-capture','No microphone samples reaching audio processor');
   }
  };
  clearInterval(voiceSignalWatch);
  voiceSignalWatch=setInterval(()=>{
   if(!socket)return;
   const duration=Date.now()-voiceStartedAt;
   if(duration>7000&&!voiceTalkStarted&&!voiceNoInputReported){
     voiceNoInputReported=true;voiceStage('check-capture','Silent audio — no usable speech');
     voiceStage('voice-guidance','Gemini is connected but receives no spoken signal. Stop voice, select the microphone source and use the four-second local test.');
   }
   if(duration>28000&&!voiceTalkStarted&&!voicePaused&&!voiceLastResponseAt&&voiceModelReady){
     const message='No speech was detected in this session. Choose your microphone and use Check microphone, then start again.';
     stopMicrophone(message).then(()=>voiceFailure(message));
   }
   if(voiceTalkStarted&&Date.now()-voiceLastSpeechAt>11000&&!voiceLastResponseAt&&!voicePaused){
     voiceStage('voice-guidance','Captured speech but Gemini has not replied. Click Finish report; if it remains silent, try a different Live model.');
   }
  },1000);
  ws.onopen=()=>{voiceStage('check-websocket','Connected');voiceStage('voice-status','Connecting voice…');setMicrophoneLabel('Stop microphone');};
  ws.onmessage=async e=>{
   let d;try{d=JSON.parse(e.data);}catch{return;}
   if(d.type==='ready'){
    voiceModelReady=true;voiceStage('check-gemini','Session ready');voiceStage('voice-status','Listening…');
    // Preserve the start of a report spoken while the upstream handshake completed.
    for(const packet of voicePreroll){
      if(ws.readyState!==WebSocket.OPEN||ws.bufferedAmount>=256_000)break;
      ws.send(packet);voiceTransmitted++;
    }
    voicePreroll=[];
    voiceStage('voice-guidance','Describe the issue once; StorePulse asks only for missing required facts.');
    if($('finish-voice'))$('finish-voice').disabled=false;
    // Connection status is not a chat message.
   }else if(d.type==='audio'){voiceLastResponseAt=Date.now();playback(d.data);}
   else if(d.type==='interrupted')stopPlayback();
   else if(d.type==='transcript'){
    say(d.speaker,d.text);voiceTalkStarted=true;voiceLastResponseAt=Date.now();
    if(d.speaker==='operator'&&!voiceOutcome){setVoiceFlow(1);showCoordinationChecking('StorePulse is listening and checking which store operations could be affected…');}
    if(d.speaker==='lifesync'&&voiceOutcome){modelSpoke=true;clearTimeout(voiceResultTimer);}
   }else if(d.type==='turn_end'){finishTranscript();}
   else if(d.type==='transport'){voiceStage('voice-transport','Server received '+d.received_packets+' PCM frames · '+d.signal_packets+' with signal · peak '+d.peak_pct+'%');}
   else if(d.type==='applied'){
    showVoiceOutcome(d);await refresh();if(d.run_id)loadRunTrace(d.run_id);
    notice('Response coordinated; verified actions and next steps are below.');
    if(d.run_id&&Number(d.auto_executed)>0)startUndo(d.run_id);
    voicePaused=true;voiceLastResponseAt=Date.now();modelSpoke=false;
    voiceStage('voice-status','Report coordinated · next steps ready');
    $('finish-voice').textContent='Start new report';$('finish-voice').disabled=false;
    clearTimeout(voiceResultTimer);voiceResultTimer=setTimeout(()=>{
     if(voiceOutcome&&!modelSpoke)voiceStage('voice-guidance','Use Read next steps aloud if Gemini did not speak the outcome.');
    },5000);
   }else if(d.type==='draft')say('StorePulse','Draft ready.');
   else if(d.type==='error')voiceFailure('Gemini Live returned an error: '+d.message);
  };
  ws.onerror=()=>{voiceStage('check-websocket','Connection error');voiceFailure('Voice connection failed. Check browser network access and Render service logs.');};
  ws.onclose=evt=>{
   if(socket!==ws)return;
   let reason=voiceError;
   if(!reason){reason=evt.code===1008?'Voice session rejected (authentication or model access). Sign in again and check the Gemini model.':(!voiceModelReady?'Gemini session did not become ready. Check model availability, Gemini API access and Render logs.':`Voice session closed (code ${evt.code}).`);}
   stopMicrophone(reason).then(()=>{if(evt.code!==1000)voiceFailure(reason)});
  };
 }catch(e){
  const reason=e.name==='NotAllowedError'?'Microphone access denied. Allow this site to use the microphone and retry.':e.name==='NotFoundError'?'No microphone found.':`Voice setup failed: ${e.message}`;
  await stopMicrophone(reason);voiceFailure(reason);
 }
}
function finishVoiceReport(){
 if(!socket||socket.readyState!==WebSocket.OPEN||!voiceModelReady){voiceFailure('Start and connect a Gemini Live session first.');return;}
 if(voiceOutcome){stopMicrophone('Ready for next report').then(toggleMicrophone);return;}
 if(voicePaused){voicePaused=false;$('finish-voice').textContent='Done speaking';voiceLastResponseAt=0;
  voiceStage('voice-status','Listening again');voiceStage('voice-guidance','Speak your next report.');return;}
 if(!voiceTalkStarted){voiceFailure('No audio signal detected. Verify microphone input using Check microphone before sending to Gemini.');return;}
 voicePaused=true;updateVoiceWave(0);setVoiceFlow(2);socket.send(JSON.stringify({type:'audio_end'}));
 $('finish-voice').textContent='Resume listening';
 voiceStage('voice-status','Processing your report…');
 voiceStage('voice-guidance','Gemini is processing your speech. If no reply arrives, the problem is upstream rather than browser capture; an alternative Live model may help.');
}
const VIEW_NAMES={overview:'LIVE OPERATIONS',report:'REPORT STORE EVENT',agents:'AI COORDINATION',decisions:'APPROVALS & DECISIONS',evidence:'STORE RECORDS',handover:'SHIFT HANDOVER'};
function routeView(){
 const requested=(location.hash||'#overview').slice(1);const key=VIEW_NAMES[requested]?requested:'overview';
 document.querySelectorAll('[data-workspace]').forEach(view=>{view.hidden=view.dataset.workspace!==key;});
 document.querySelectorAll('[data-nav-view]').forEach(link=>{const yes=link.dataset.navView===key;link.classList.toggle('active',yes);if(yes)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');});
 const crumb=document.querySelector('.breadcrumb');if(crumb)crumb.textContent='OPERATIONS  /  KONDAPUR-01  /  '+VIEW_NAMES[key];
 document.title='StorePulse Ops | '+VIEW_NAMES[key].replace(/(^|\s)\S/g,s=>s.toUpperCase());
 window.scrollTo({top:0,behavior:'instant'});
}
function contextRow(title,description,tone=''){return `<div class="context-row ${tone}"><strong>${safe(title)}</strong><span>${safe(description)}</span></div>`;}
function metricTile(label,value,detail=''){return `<div class="mini-metric"><span>${safe(label)}</span><strong>${safe(value)}</strong><small>${safe(detail)}</small></div>`;}
function renderDomainViews(s){
 const o=s.operations||{},m=o.metrics||{},events=s.active_events||[],inventory=o.inventory||{},pending=(s.proposals||[]).filter(a=>a.status==='proposed');
 const eventHtml=events.map(e=>{
  const d=e.details||{};let target=d.equipment_id||d.sku||d.role||d.supplier_id||d.route_id||d.zone||'Shift operations';
  let specifics=[d.temperature_c!=null?`${d.temperature_c}°C reported`:null,d.delay_minutes!=null?`${d.delay_minutes} min reported delay`:null,d.affected_orders!=null?`+${d.affected_orders} reported orders`:null,d.expected_quantity!=null&&d.received_quantity!=null?`${d.expected_quantity-d.received_quantity} units short`:null].filter(Boolean).join(' · ');
  return contextRow(`${TYPES[e.kind]||words(e.kind)} · ${target}`,`${specifics? specifics+' · ':''}${(d.note||'No additional field note').slice(0,145)} · ${words(d.source||'reported')}`, 'attention');
 }).join('');
 $('situation-events').innerHTML=eventHtml||'<div class="empty-block">No currently active incident reports. Record a disruption to see dependent operations.</div>';
 const p=[];
 if((m.empty_pick_faces||0)>0)p.push(contextRow('Picking locations to verify',`${m.empty_pick_faces} pick faces reported empty; a reserve-stock check is needed.`,'attention'));
 if((m.batches_held||0)>0)p.push(contextRow('Quality batches awaiting inspection',`${m.batches_held} batch(es) held digitally for qualified quality review.`,'attention'));
 if((m.packed_handoff_exceptions||0)>0)p.push(contextRow('Packed orders waiting for dispatch',`${m.packed_handoff_exceptions} packed orders have open rider handoff exceptions.`,'attention'));
 if((m.peak_pressure_reports||0)>0)p.push(contextRow('Shift workload pressure',`${m.peak_pressure_reports} capacity pressure reports require shift review.`,'attention'));
 if((m.receiving_open||0)>0)p.push(contextRow('Inbound receiving discrepancies',`${m.receiving_open} open receipt exceptions · ${m.receiving_short_units||0} units short in reported deliveries. Recount before accepting stock.`,'attention'));
 if((m.held_units||0)>0)p.push(contextRow('Cold-chain inspection hold',`${m.held_units} units digitally held from picking pending human inspection.`,'attention'));
 if((m.orders_need_review||0)>0)p.push(contextRow('Fulfilment exception queue',`${m.orders_need_review} orders awaiting review; no automatic cancellation or promise changes.`,'attention'));
 if((o.staff?.pickers_reported_absent||0)>0)p.push(contextRow('Picking capacity',`${m.pickers_available} of ${o.staff.pickers_scheduled} scheduled pickers reported available.`,'attention'));
 for(const [id,x] of Object.entries(o.inbound||{}))if(x.eta_delay_minutes>0)p.push(contextRow(`Receiving · ${id}`,`${x.eta_delay_minutes} min delay reported; supplier confirmation still pending.`,'attention'));
 if((m.open_tasks||0)>0)p.push(contextRow('Outstanding follow-ups',`${m.open_tasks} open store tasks require owner action.`));
 if(pending.length)p.push(contextRow('Supervisor decisions',`${pending.length} pending requests in Decision queue.`));
 $('situation-priorities').innerHTML=p.join('')||'<div class="empty-block">No operational exceptions recorded in the current workspace.</div>';
 $('priority-orders').innerHTML=(o.orders||[]).filter(x=>x.attention).sort((a,b)=>(a.due_in_minutes??999)-(b.due_in_minutes??999)).slice(0,5).map(x=>`<div class="priority-order"><div><strong>${safe(x.id)}</strong><small>${safe(x.sku)} · ${safe(words(x.status))}</small></div><span class="data-tag warn">Seeded due ${safe(x.due_in_minutes)} min</span></div>`).join('')||'<div class="empty-block">No orders are currently flagged for review.</div>';
 $('situation-updated').textContent='Updated '+new Date().toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit'});
 $('evidence-time').textContent='Updated '+new Date().toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit'});
 $('evidence-totals').innerHTML=metricTile('Usable inventory',m.available_units??'—','Units in workspace')+metricTile('On inspection hold',m.held_units??0,'Not available to pick')+metricTile('Orders requiring review',m.orders_need_review??0,`${m.orders_total||0} seeded orders`)+metricTile('Work orders',m.open_work_orders??0,'Open in store twin');
 const tierCount=[0,0,0,0];for(const a of pending)tierCount[actionTier(a)]++;
 $('decision-policy').innerHTML=metricTile('Pending decisions',pending.length,'Awaiting supervisor')+metricTile('Tier 2 / consequential',tierCount[2],'Explicit approval')+metricTile('Human-only actions',tierCount[3],'Never automated')+metricTile('Committed internal actions',(o.recent_effects||[]).length,'Latest entries in ledger');
 const unverified=(o.observations||[]).filter(x=>x.verification==='reported_unverified').length;
 const backlog=[...((o.tasks||[]).filter(t=>t.status==='open').slice(-8).reverse().map(t=>contextRow(`${t.id} · ${t.category||'Operations'}`,`${t.title} · Status: ${t.status}`))),...pending.slice(0,5).map(a=>contextRow('Awaiting approval',a.title,'attention'))];
 if(unverified)backlog.unshift(contextRow('Reported observations',`${unverified} observations not marked independently verified.`,'attention'));
 $('handover-risks').innerHTML=backlog.join('')||'<div class="empty-block">No tasks or approvals awaiting handover.</div>';
 $('handover-latest').innerHTML=(o.recent_effects||[]).slice(0,5).map(e=>contextRow(EFFECT_NAMES[e.kind]||words(e.kind),`${(e.changes||[]).join(' · ')} · ${fmt(e.at)}`)).join('')||'<div class="empty-block">No completed internal updates yet.</div>';
 renderAgentRunHealth();
}
function renderAgentRunHealth(){
 const arr=traceEvents,agents=new Set(arr.filter(x=>AGENTS.some(a=>a.id===x.agent)).map(x=>x.agent));
 const finish=arr.filter(x=>x.phase==='finished');const fallback=arr.filter(x=>x.phase==='fallback');
 const calls=arr.filter(x=>x.phase==='tool_call');const events=arr.filter(x=>x.phase==='action');
 $('agent-run-health').innerHTML=metricTile('Specialists active',`${agents.size} / ${AGENTS.length}`,'Latest recorded run')+metricTile('Agent results',finish.length,'Finished trace entries')+metricTile('Policy recovery',fallback.length,'Model-unavailable assessments')+metricTile('Read-only tool queries',calls.length,'Execution trace');
 const recovered=AGENTS.map(a=>agentResults[a.id]).filter(x=>x?.source==='rules_fallback');
 const reasons=[...new Set(recovered.map(x=>x.failureReason).filter(Boolean))];
 const warning=recovered.length?`<div class="agent-provider-notice" role="status"><strong>${safe(reasons.length?reasons.map(geminiFailureLabel).join('; '):'Gemini specialist analysis unavailable')}</strong><div>${recovered.length} of ${AGENTS.length} specialist assessments used policy-based analysis. Provider details remain in the execution trace.</div></div>`:'';
 const summaries=AGENTS.filter(a=>agentResults[a.id]?.summary).map(a=>{const x=agentResults[a.id];return contextRow(a.title,`${x.summary} · ${x.source==='rules_fallback'?'Policy analysis':analysisSourceLabel(x.source)}${x.updatedAt?' · '+fmt(x.updatedAt):''}`)});
 $('agent-run-findings').innerHTML=warning+(summaries.join('')||'<div class="empty-block">No specialist findings yet. Report an event to observe parallel execution.</div>');
}
function bind(){
 document.querySelectorAll('[data-evidence]').forEach(el=>el.addEventListener('click',()=>showEvidence(el.dataset.evidence)));
 $('submit-natural').addEventListener('click',runNatural);
 $('natural-report').addEventListener('keydown',e=>{
   if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();runNatural();}
 });
 $('vision-btn').addEventListener('click',runVision);
 $('mic').addEventListener('click',toggleMicrophone);
 $('undo-action').addEventListener('click',undoLatest);
 $('coordination-review').addEventListener('click',()=>{location.hash='#decisions';routeView();});
 document.addEventListener('click',e=>{
  const btn=e.target.closest('[data-coordination-inspect]');if(!btn)return;
  const kind=btn.dataset.coordinationKind||'';
  const toOverride=kind.startsWith('pick_face')?'pickfaces':kind.startsWith('expiry')?'batches':kind.startsWith('rider_')?'handoffs':kind==='capacity_pressure_record'?'staff':null;
  const to=toOverride||({Receiving:'receiving',Inventory:'inventory',Fulfilment:'orders',
             Replenishment:'work',Workforce:'staff',Dispatch:'supply',
             Maintenance:'work',Facilities:'work',Safety:'work',Quality:'work',
             Operations:'work',Picking:'pickfaces',Delivery:'handoffs'})[btn.dataset.coordinationInspect];
  if(btn.dataset.coordinationInspect==='Supervisor'){location.hash='#decisions';routeView();return;}
  showEvidence(to||'work');location.hash='#evidence';routeView();
 });
 $('save-token').addEventListener('click',()=>{const value=$('supervisor-token').value.trim();if(!value){notice('Enter the supervisor token.',true);return;}sessionStorage.setItem('lifesync_supervisor',value);$('supervisor-token').value='';$('token-status').textContent='Saved for session';notice('Supervisor token saved in this browser session.');});
 $('reset-store').addEventListener('click',resetStore);$('download-pdf').addEventListener('click',downloadAudit);$('generate-handover').addEventListener('click',generateHandover);$('simulate-telemetry').addEventListener('click',simulateTelemetry);
 $('trace-toggle').addEventListener('click',()=>{const el=$('trace-stream');el.hidden=!el.hidden;$('trace-toggle').textContent=el.hidden?'Show details':'Hide details'});
 document.addEventListener('click',e=>{const approved=e.target.closest('[data-approve]');if(approved)approve(approved.dataset.approve);const resolved=e.target.closest('[data-resolve]');if(resolved)resolveEvent(resolved.dataset.resolve);});
 document.querySelectorAll('.nav-link').forEach(link=>link.addEventListener('click',()=>setTimeout(routeView,0)));
 window.addEventListener('hashchange',routeView);
 $('voice-check').addEventListener('click',checkVoiceReadiness);
 $('voice-play-test').addEventListener('click',playTestAudio);
 $('voice-device').addEventListener('change',()=>voiceStage('voice-test-result','Device changed. Click Check microphone to test the selected input before starting Gemini voice.'));
 $('finish-voice').addEventListener('click',finishVoiceReport);
 $('voice-read-result').addEventListener('click',speakVoiceOutcome);
 $('voice-result-decisions').addEventListener('click',()=>{const to=voiceOutcome?.next_destination==='decisions'?'decisions':'evidence';if(to==='evidence')showEvidence('work');location.hash='#'+to;routeView();});
 document.addEventListener('pointerdown',e=>{const p=$('voice-health-panel');if(p?.open&&!p.contains(e.target))p.open=false;});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('voice-health-panel')?.open)$('voice-health-panel').open=false;});
 $('token-status').textContent=sessionStorage.getItem('lifesync_supervisor')?'Saved for session':'Not saved';
}
async function initialize(){
 bind();renderAgents();renderDiff();$('clock').textContent=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date())+' IST';
 try{info=await api('/api/info');if(info.public_guest_demo){$('logout-form').hidden=true;$('guest-demo-notice').hidden=false;}$('model-source').textContent=info.agents_llm_enabled?'Specialists: Gemini + policy fallback':'Specialists: deterministic rules';$('integration-source').textContent=info.mode==='LIVE_EXTERNAL'?'External execution enabled · verify connected adapters':'External integrations inactive';$('connection-status').innerHTML='<span class="live-dot"></span> '+(info.mode==='LIVE_EXTERNAL'?'EXTERNAL EXECUTION ENABLED':'INTERNAL WORKFLOWS ACTIVE');$('nlp-availability').textContent=info.text_enabled?'Speak or type in English, Hindi or Telugu.':'Gemini text intake is unavailable. Configure a server-side key to report by typing or voice.';$('voice-status').textContent=info.voice_enabled?'Tap the mic to speak':'Microphone unavailable';voiceStage('check-gemini',info.voice_enabled?'Configured · not tested':'Not configured');$('mic').disabled=!info.voice_enabled;$('submit-natural').disabled=!info.text_enabled;$('vision-btn').disabled=!info.text_enabled;
  await refresh();await hydrateTrace();startStream();routeView();setInterval(refresh,4500);
 }catch(e){notice('Unable to initialize command center: '+e.message,true,false)}
}
initialize();
