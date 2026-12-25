const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = {listKind:'session',offset:0, next:null, sid:null, session:null, stats:null, tab:'timeline', events:[], parallelGroups:[], parallelByEvent:new Map(), parallelNote:'', cursor:null, request:0, listRequest:0, features:[], adapters:[], purposes:[], unclassified:[], classifying:false, stopClassification:false};
function hasFeature(...names) { return names.every(name=>state.features.includes(name)); }
function canImport() { return hasFeature('import')&&state.adapters.includes('codex'); }
function canBranch() { return hasFeature('inputs')&&(hasFeature('replay')||(hasFeature('native_resume')&&state.session?.agent==='codex')); }
function applyFeatures(config) {
  state.features=config.features;
  state.adapters=config.adapters;
  state.purposes=config.classification_taxonomy?.categories||[];
  document.querySelectorAll('[data-feature]').forEach(node=>node.hidden=!hasFeature(...node.dataset.feature.split(' ')));
  $('#import').hidden=$('#demo').hidden=!canImport();
  $('#category').hidden=!hasFeature('classification');
  if(!hasFeature('classification'))$('#category').value='';
  if(!hasFeature('inputs')&&state.tab==='inputs')state.tab='timeline';
  document.querySelectorAll('[data-tab]').forEach(button=>button.classList.toggle('active',button.dataset.tab===state.tab));
  if(!hasFeature('raw_archive')&&eventView==='raw')setEventView('table');
  const enabled=(config.feature_catalog||[]).filter(feature=>feature.enabled);
  $('#feature-summary').textContent=`Optional features · ${enabled.length} enabled`;
  $('#feature-list').innerHTML='<p>The trace explorer is always available. Complete raw data is preserved from configured sources, even when analysis or archive inspection is disabled.</p>'+(enabled.length?'<ul>'+enabled.map(feature=>`<li><strong>${esc(feature.name.replaceAll('_',' '))}</strong> · ${esc(feature.description)}</li>`).join('')+'</ul>':'<p>No optional features are enabled. Browse the sessions and events already in this database.</p>');
  const signals=[['otlp_logs','logs'],['otlp_traces','traces']].filter(([feature])=>hasFeature(feature)).map(([,label])=>label);
  $('#ingestion-hint').textContent=signals.length?`${hasFeature('import')?'Import sessions or send':'Send'} OpenTelemetry ${signals.join(' and ')} to this service.`:hasFeature('import')?'Import sessions to inspect a fixed dataset. Live telemetry is disabled.':'Browse the existing dataset. Import and live telemetry are disabled.';
  $('#environment-note').hidden=config.environment!=='dev';
  $('#environment-note').textContent=`DEV · ${config.database_name} · Live telemetry ${signals.length?signals.join(' and '):'disabled — fixed imports and snapshots'}`;
}
let noticeTimer, searchTimer;
let usageRequest=0, usageReport=null;
let eventView='table', eventRawRequest=0, eventLineageRequest=0;
try { const saved=localStorage.getItem('agentboard-event-view');if(['json','raw'].includes(saved))eventView=saved; } catch { /* Storage may be disabled. */ }
function notice(text, error=false) { $('#notice').textContent=text; $('#notice').hidden=false; $('#notice').className=error?'error':''; clearTimeout(noticeTimer); noticeTimer=setTimeout(()=>$('#notice').hidden=true, error?12000:5000); }
async function api(path, options={}) {
  const token=sessionStorage.getItem('agentboard-token');
  const headers={...(token?{Authorization:`Bearer ${token}`} : {}),...options.headers};
  const response=await fetch(path,{...options,headers});
  if (!response.ok) { let message; try { const error=await response.json();message=typeof error.detail==='string'?error.detail:JSON.stringify(error.detail);if(error.capture_status==='retained')message+=` Original data retained as capture ${error.capture_id}.`; } catch { message=response.statusText; } throw Error(message); }
  return response;
}
async function json(path, options) { return (await api(path,options)).json(); }
function run(fn) {
  return async (...args)=>{
    try { return await fn(...args); }
    catch(e) { notice(e.message,true); }
  };
}
async function busy(button, fn) { button.disabled=true; try { return await fn(); } finally { button.disabled=false; } }
function duration(ms) { if(ms==null)return '—'; if(ms<1000)return `${ms.toFixed(ms<10?1:0)} ms`; if(ms<60000)return `${(ms/1000).toFixed(1)} s`; return `${(ms/60000).toFixed(1)} min`; }
function date(value) { return new Date(value).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}); }
function download(text, name, type='application/x-ndjson') { const url=URL.createObjectURL(new Blob([text],{type}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000); }
async function loadSessions() {
  const request=++state.listRequest;
  const params=new URLSearchParams({limit:20,offset:state.offset,q:$('#search').value,identity_kind:state.listKind});
  if(hasFeature('classification'))params.set('category',$('#category').value);
  params.set('producer',$('#producer').value);
  const data=await json(`/api/v1/sessions?${params}`);
  if(request!==state.listRequest)return;
  state.next=data.next_offset;
  state.unclassified=data.items.filter(s=>s.identity_kind==='session'&&s.producer!=='agentboard'&&!s.classification).map(s=>s.id);
  $('#purpose-controls').hidden=state.listKind!=='session'||!state.features.includes('classification');
  $('#classify-page').disabled=state.classifying||!state.unclassified.length;
  $('#classify-page').textContent=`✧ Classify this page (${state.unclassified.length})`;
  const unattributed=state.listKind==='unattributed';
  const counts=data.identity_counts||{};
  $('#total').textContent=data.total;$('#nav-count').textContent=counts.session||0;
  $('#session-count').textContent=counts.session||0;
  $('#unattributed-count').textContent=(counts.unattributed_trace||0)+(counts.unattributed_resource||0);
  $('#list-title').textContent=unattributed?'Unattributed telemetry':'Sessions';
  $('#total-label').textContent=unattributed?'UNATTRIBUTED GROUPS IN THIS VIEW':'SESSIONS IN THIS VIEW';
  $('#identity-column').textContent=unattributed?'TELEMETRY GROUP':'SESSION'; $('#search').placeholder=unattributed?'Search telemetry…':'Search sessions…'; $('#search').setAttribute('aria-label',unattributed?'Search telemetry':'Search sessions');
  $('#identity-note').textContent=unattributed?'These records have no unambiguous conversation identity. Each trace or resource group remains inspectable; it is not counted as a Codex session.':'Sessions are grouped by recorded conversation identity. Counts include imported and observed sessions, including automatic reviewers; they are not a count of human conversations.';
  $('#empty').hidden=data.items.length>0; if(!data.items.length&&unattributed)$('#empty').innerHTML='<h2>No unattributed telemetry matches</h2><p>Change the search or filter.</p>'; else if(!data.items.length)$('#empty').innerHTML=`<h2>No matching sessions</h2><p>${canImport()?'Import a rollout, load the demo, or change the filter.':'No sessions match this view. Change the search or filter.'} Background traces appear under Unattributed telemetry.</p>`;
  $('#sessions').innerHTML=data.items.map(s=>`<tr tabindex="0" data-id="${esc(s.id)}"><td><span class="session-name">${esc(s.title==='Untitled session'&&s.identity_kind!=='session'?'Unattributed telemetry':s.title)}</span><span class="session-sub">${esc(s.id.slice(0,28))}${s.producer==='agentboard'?' · AgentBoard-generated':''}${s.input_origin?.origin==='internal'?' · Internal agent/reviewer':''}</span></td><td><span class="pill">${esc(s.agent)}</span></td><td${hasFeature('classification')?'':' hidden'}>${s.classification?`<span class="pill category">${esc(purposeLabel(s.classification.category))}</span> ${s.classification.dummy?'<span class="pill dummy">dummy</span>':''}`:s.producer==='agentboard'?'<span class="muted">Excluded</span>':'<span class="muted">Unclassified</span>'}</td><td>${date(String(s.started_at))}</td><td>↗</td></tr>`).join('');
  $('#page-info').textContent=data.total?`${state.offset+1}–${state.offset+data.items.length} of ${data.total} ${unattributed?'telemetry groups':'sessions'}`:'No sessions found';
  $('#prev').disabled=state.offset===0;$('#next').disabled=state.next===null;
  document.querySelectorAll('[data-id]').forEach(row=>{const open=()=>location.hash=encodeURIComponent(row.dataset.id);row.onclick=open;row.onkeydown=e=>{if(e.key==='Enter')open();};});
}
function purposeLabel(category) { const current=category==='bug-fixing'||category==='debugging'?'coding':category;return state.purposes.find(p=>p.id===current)?.label||category; }
function renderClassification(s) {
  const c=hasFeature('classification')?s.classification:null;$('#classification').hidden=!c;
  if(c)$('#classification').innerHTML=`<span class="pill category">${esc(purposeLabel(c.category))}</span>${esc(c.reason)} <span class="muted">· ${esc(c.model)} · ${c.dummy?'Inferred (dummy)':c.provider==='external'?'External agent (unverified)':'Model-generated'}${c.truncated?' · Partial transcript':''}${c.classified_at?' · '+esc(date(c.classified_at)):''}</span>`;
}
async function classifyPage() {
  if(!hasFeature('classification')||state.classifying)return;
  const ids=[...state.unclassified];if(!ids.length)return;
  state.classifying=true;state.stopClassification=false;
  $('#classify-page').disabled=true;$('#stop-classification').hidden=false;
  const progress=$('#classification-progress');progress.hidden=false;
  let completed=0,failed=0,dummy=0,skipped=0;
  const errors=[];
  try {
    for(const [index,sid] of ids.entries()) {
      if(state.stopClassification)break;
      progress.textContent=`Classifying ${index+1} of ${ids.length}…`;
      try {
        const session=await json(`/api/v1/sessions/${encodeURIComponent(sid)}`);
        if(session.producer==='agentboard'||session.classification){skipped++;continue;}
        const result=await json(`/api/v1/sessions/${encodeURIComponent(sid)}/classify`,{method:'POST'});
        completed++;if(result.dummy)dummy++;
        if(state.sid===sid&&state.session){state.session.classification=result;renderClassification(state.session);}
      } catch(e) { failed++;errors.push(`${sid}: ${e.message}`); }
    }
    progress.textContent=`${state.stopClassification?'Stopped. ':''}${completed} classified${dummy?` (${dummy} dummy)`:''}, ${skipped} skipped, ${failed} failed.${errors.length?' '+errors.join(' · '):''}`;
  } finally {
    state.classifying=false;$('#stop-classification').hidden=true;
    await loadSessions();
  }
}
async function openSession(sid) {
  ++usageRequest;usageReport=null;$('#usage-model').value='';$('#usage-export').disabled=true;$('#usage-pagination').hidden=true;$('#usage-content').innerHTML='<p class="usage-empty">Loading token usage…</p>';
  $('#dashboard-view').hidden=true;$('#session-tags-save').disabled=true;$('#session-tags').disabled=true;
  const request=++state.request; state.sid=sid;state.events=[];state.cursor=null;state.parallelGroups=[];state.parallelByEvent=new Map();$('#parallel-summary').hidden=true;
  $('#list-view').hidden=true;$('#detail-view').hidden=false;$('#event-list').innerHTML='<div class="loading">Loading trace…</div>';
  const [s,stats,archives]=await Promise.all([json(`/api/v1/sessions/${encodeURIComponent(sid)}`),json(`/api/v1/sessions/${encodeURIComponent(sid)}/stats`),hasFeature('raw_archive','export')?json(`/api/v1/sessions/${encodeURIComponent(sid)}/raw-imports`):{items:[]}]);
  if(request!==state.request)return;
  $('#export-raw').hidden=!archives.items.length;
  const unidentified=s.identity_kind!=='session'; $('#elapsed-label').textContent=unidentified?'RECORDED TIME RANGE':'SESSION ELAPSED'; $('#elapsed-note').textContent=unidentified?'First start to last recorded end':'Includes gaps between turns'; $('#back').textContent=state.listKind==='unattributed'?'← Unattributed telemetry':'← All sessions'; state.session=s;$('#session-tags-save').disabled=false;$('#session-tags').disabled=false;$('#session-tags').value=(s.tags||[]).join(', ');$('#session-title').textContent=unidentified&&s.title==='Untitled session'?'Unattributed telemetry':s.title;$('#session-id').textContent=s.id;$('#session-agent').textContent=`${s.agent.toUpperCase()} ${unidentified?'· UNATTRIBUTED TELEMETRY':'SESSION'}${s.metadata.dummy?' · DUMMY MODEL':''}${s.metadata.agentboard_fixture?.partial_session?' · REDACTED SESSION SLICE':''}`;
  $('#breadcrumbs').textContent=unidentified?'Workspace / Unattributed telemetry / Trace':'Workspace / Sessions / Trace'; $('#detail-identity-note').hidden=!unidentified; $('#detail-identity-note').textContent='This group has no unambiguous conversation identity. It preserves unattributed telemetry and is not counted as a Codex session.';renderClassification(s);
  if(s.input_origin?.origin==='internal') {
    const parent=s.input_origin.parent_session_id;
    $('#session-agent').textContent+=' · INTERNAL AGENT/REVIEWER';
    $('#detail-identity-note').hidden=false;
    $('#detail-identity-note').innerHTML='Internal agent/reviewer session, inferred from recorded source metadata. Inputs remain inspectable under All events.'+(parent?` Parent session: <a href="#${esc(encodeURIComponent(parent))}">${esc(parent)}</a>.`:' No parent session ID recorded.');
  }
  const sources=new Set(stats.sources||stats.timing.map(t=>t.source));if(!sources.size)sources.add(s.agent==='replay'?'replay':s.agent==='otel'?'otlp_trace':'codex_jsonl');
  const available=[...sources];
  if(hasFeature('unified_timeline')&&(sources.has('codex_jsonl')||sources.has('codex_item')))available.unshift('unified');
  const source=$('#source');source.innerHTML=available.map(value=>`<option value="${esc(value)}">${esc(sourceLabel(value))}</option>`).join('');source.value=available[0];
  $('#producer-note').hidden=s.producer!=='agentboard';
  $('#producer-note').textContent='AgentBoard-generated session. Retained for inspection and excluded from purpose classification.';
  $('#classify').hidden=unidentified||s.producer==='agentboard'||!state.features.includes('classification');
  if(hasFeature('token_usage'))run(()=>loadUsage())();
  await loadEvents();
}
async function loadUsage(more=false, refresh=false) {
  if(!hasFeature('token_usage'))return;
  const request=++usageRequest,sid=state.sid;
  const params=new URLSearchParams({model_override:$('#usage-model').value});
  if(!refresh&&usageReport?.archive)params.set('import_id',usageReport.archive.id);
  if(more&&usageReport?.next_cursor)params.set('after',usageReport.next_cursor);
  const detailsOpen=$('#usage-record-details')?.open;
  $('#usage-export').disabled=true;
  try {
    const report=await json(`/api/v1/sessions/${encodeURIComponent(sid)}/usage?${params}`);
    if(request!==usageRequest||sid!==state.sid)return;
    if(more&&usageReport)report.items=[...usageReport.items,...report.items];
    usageReport=report;
    const selected=report.model_override||'';
    $('#usage-model').innerHTML='<option value="">Recorded models</option>'+Object.keys(report.pricing.models).map(model=>`<option value="${esc(model)}">${esc(model)}</option>`).join('');
    $('#usage-model').value=selected;
    $('#usage-content').innerHTML=usageHTML(report);
    if($('#usage-record-details'))$('#usage-record-details').open=!!detailsOpen;
    $('#usage-export').disabled=!hasFeature('export')||!report.archive;
    $('#usage-pagination').hidden=report.next_cursor===null;
  } catch(error) {
    if(request!==usageRequest||sid!==state.sid)return;
    $('#usage-content').innerHTML=`<p class="usage-empty">Unable to load token usage: ${esc(error.message)}</p>`;
    $('#usage-pagination').hidden=true;
  }
}
async function loadEvents(more=false) {
  if(state.tab==='inputs'&&!hasFeature('inputs'))return;
  const request=++state.request,sid=state.sid;
  const source=$('#source').value;
  const params=new URLSearchParams({limit:200,after:more?(state.cursor||0):0,source,q:$('#event-search').value});
  if(state.tab==='inputs')params.set('kind','user');
  if(state.tab==='timeline')params.set('timeline','true');
  let page,stats,parallel;
  if(source==='unified'&&hasFeature('unified_timeline')) {
    page=await json(`/api/v1/sessions/${encodeURIComponent(sid)}/unified?${params}`);
    stats=page.stats;parallel=page.parallel;
  } else {
    [page,stats,parallel]=await Promise.all([json(`/api/v1/sessions/${encodeURIComponent(sid)}/events?${params}`),json(`/api/v1/sessions/${encodeURIComponent(sid)}/stats?source=${encodeURIComponent(source)}`),hasFeature('parallel_groups')?json(`/api/v1/sessions/${encodeURIComponent(sid)}/parallel-groups?source=${encodeURIComponent(source)}`):null]);
  }
  if(request!==state.request)return;
  state.stats=stats;
  state.events=more?[...state.events,...page.items]:page.items;state.cursor=page.next_cursor;
  if(!hasFeature('parallel_groups')||!parallel)parallel={items:[],note:''};
  state.parallelGroups=parallel.items;state.parallelNote=parallel.note;state.parallelByEvent=new Map(parallel.items.flatMap(g=>g.event_ids.map(id=>[id,g])));
  $('#elapsed').textContent=duration(stats.elapsed_ms);$('#input-count').textContent=stats.counts.user||0;
  $('#input-quality').textContent=['unified','codex_jsonl'].includes(source)?'Human authorship inferred':'Authorship not verified';
  for(const kind of ['llm','tool','user_wait']) {
    const groups=stats.timing.filter(t=>t.kind===kind);
    const measured=groups.find(t=>t.timing==='measured'),estimated=groups.find(t=>t.timing==='estimated');const selected=source==='unified'&&kind==='llm'?(estimated||measured):(measured||estimated);
    $(`#${kind}-time`).textContent=duration(selected?.active_ms);
    const unfinished=groups.filter(t=>t.active_ms==null).reduce((count,t)=>count+t.count,0);
    $(`#${kind}-quality`).textContent=selected?`${source==='unified'?sourceLabel(selected.source)+' · ':''}${selected.timing} · ${selected.count} ${kind==='user_wait'?'wait':'span'}${selected.count===1?'':'s'}${measured&&estimated?' · other timing also present':''}${unfinished?` · ${unfinished} unfinished`:''}`:unfinished?`${unfinished} unfinished · duration unavailable`:kind==='user_wait'?'No recorded waits':'No timed spans available';
  }
  $('#timing-note').textContent=(source==='codex_item'?'LLM item timings cover output streaming only, not full response latency. ':source==='otlp_log'?'LLM log timings measure transport requests, not necessarily the full response. ':'')+stats.note+' Timeline also shows other recorded spans; these are excluded from LLM, tool, and user-wait totals.';
  $('#event-info').textContent=`${state.events.length} events loaded${state.cursor?' · more available':''} · ${source.replaceAll('_',' ')}`;
  $('#more').hidden=state.cursor===null;renderEvents();
}
function setEventView(view,save=false) {
  eventView=view==='json'||(view==='raw'&&hasFeature('raw_archive'))?view:'table';
  $('#event-table-view').hidden=eventView!=='table';
  $('#event-json-view').hidden=eventView!=='json';
  $('#event-raw-view').hidden=eventView!=='raw';
  document.querySelectorAll('[data-event-view]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.eventView===eventView)));
  if(save)try { localStorage.setItem('agentboard-event-view',eventView); } catch { /* Keep the choice in memory when storage is unavailable. */ }
  $('#event-dialog').scrollTop=0;
}
async function loadEventRaw(event) {
  if(!hasFeature('raw_archive'))return;
  const request=++eventRawRequest;
  $('#event-raw-status').textContent='Loading source lines…';
  $('#event-raw-lines').replaceChildren();
  const ids=event.unified?.source_event_ids||[event.id];
  try {
    const results=await Promise.all(ids.map(id=>json(`/api/v1/sessions/${encodeURIComponent(event.session_id)}/events/${encodeURIComponent(id)}/raw`)));
    if(request!==eventRawRequest)return;
    const lines=new Map();
    for(const result of results)for(const line of result.lines) {
      const key=`${result.archive.id}:${line.line_number}`;
      if(!lines.has(key))lines.set(key,{...line,archive:result.archive});
    }
    const missing=results.filter(result=>!result.available);
    $('#event-raw-status').textContent=lines.size
      ? `${lines.size} source line${lines.size===1?'':'s'}${ids.length>1?` across ${ids.length} normalized events`:''}. Original JSONL text is preserved. Only records representing this event are shown; calculation-only boundaries are excluded.${missing.length?' Some source mappings are unavailable.':''}`
      : [...new Set(missing.map(result=>result.reason))].join(' ');
    for(const line of [...lines.values()].sort((a,b)=>a.archive.id-b.archive.id||a.line_number-b.line_number)) {
      const section=document.createElement('section'), label=document.createElement('p'), pre=document.createElement('pre');
      label.className='raw-line-label';
      label.textContent=`Line ${line.line_number} · Archive #${line.archive.id} · SHA-256 ${line.archive.sha256}`;
      pre.textContent=line.text;
      section.append(label,pre);$('#event-raw-lines').append(section);
    }
  } catch(error) {
    if(request===eventRawRequest)$('#event-raw-status').textContent=`Unable to load source lines: ${error.message}`;
  }
}
async function loadEventLineage(event) {
  if(!hasFeature('field_lineage'))return;
  const request=++eventLineageRequest;
  if(!['codex_jsonl','codex_item'].includes(event.source))return;
  $('#event-source-note').textContent='Loading verified field lineage…';
  try {
    const ids=event.unified?.source_event_ids||[event.id];
    const results=await Promise.all(ids.map(id=>json(`/api/v1/sessions/${encodeURIComponent(event.session_id)}/events/${encodeURIComponent(id)}/lineage`)));
    if(request!==eventLineageRequest)return;
    $('#event-fields').innerHTML=lineageTable(event,results,esc);
    bindLineageSources($('#event-fields'),results);
    $('#event-source-note').textContent='Expand a source beneath a field to inspect its exact archived record and JSON path. Context and calculation boundaries appear here.'+(hasFeature('raw_archive')?' Raw JSONL shows actual event records.':'')+' Unknown means no verified mapping is available.';
  } catch(error) {
    if(request===eventLineageRequest) {
      $('#event-fields').replaceChildren();
      $('#event-source-note').textContent=`Unable to load field lineage: ${error.message}`;
    }
  }
}
function inspectEvent(event) {
  const description=describeEvent(event);
  const labels={normalized:'Normalized',calculated:'Calculated',inferred:'Inferred',model_generated:'Model-generated',unavailable:'Unavailable',unknown:'Unknown'};
  const valueHTML=value=>{
    const text=typeof value==='string'?value:JSON.stringify(value,null,2)??'null';
    return text.length>110?`<details class="field-value"><summary>View value (${text.length.toLocaleString()} characters)</summary><pre>${esc(text)}</pre></details>`:`<code>${esc(text===''?'""':text)}</code>`;
  };
  const group=state.parallelByEvent.get(event.id);
  $('#event-parallel').hidden=!group;
  if(group){$('#event-parallel-title').textContent=`Parallel ${group.display_label||group.label} · Inferred`;$('#event-parallel-summary').textContent=`${group.tool_count} tools · peak ${group.max_concurrency} at once · ${duration(group.overlap_ms)} overlapping time. ${state.parallelNote}`;$('#event-parallel-json').textContent=JSON.stringify(group,null,2);}
  $('#event-title').textContent=event.name;
  $('#event-summary').textContent=description.summary;
  $('#event-basis').textContent=event.attributes?.basis?`Method: ${event.attributes.basis}`:'';
  $('#event-basis').hidden=!event.attributes?.basis;
  $('#event-fields').innerHTML='<tr><td colspan="3">Loading field lineage…</td></tr>';
  if(!hasFeature('field_lineage')||!['codex_jsonl','codex_item'].includes(event.source))$('#event-fields').innerHTML=description.fields.map(f=>`<tr><th scope="row"><code>${esc(f.field)}</code>${valueHTML(f.value)}</th><td><span class="origin ${f.origin}">${labels[f.origin]}</span></td><td>${esc(f.explanation)}</td></tr>`).join('');
  $('#event-evidence').hidden=!description.evidence;
  $('#event-evidence').open=false;
  $('#event-evidence-title').textContent=description.evidence?.label||'Preserved source data';
  $('#event-evidence-json').textContent=description.evidence?JSON.stringify(description.evidence.data,null,2):'';
  $('#event-source-note').textContent=description.evidence?'The preserved source data below is separate from AgentBoard’s normalized event.':'Field origins describe AgentBoard’s normalization.'+(hasFeature('raw_archive')?' Open Raw JSONL for verified source lines when available.':'');
  $('#event-json').textContent=JSON.stringify(event,null,2);
  loadEventRaw(event);
  loadEventLineage(event);
  setEventView(eventView);
  $('#event-dialog').showModal();
  $('#event-dialog').scrollTop=0;
}
function sourceLabel(source) { return ({unified:'Unified timeline',codex_jsonl:'Rollout',codex_item:'Item timing',otlp_trace:'OTel traces',otlp_log:'OTel logs',replay:'Model replay'})[source]||source; }
function eventContext(event) {
  const match=event.unified;
  if(match?.match_status==='matched')return 'Rollout + item timing · exact identity match';
  if(match?.match_status==='child')return sourceLabel(event.source)+' · child operation (recorded parent)';
  return sourceLabel(event.source)+(match?' · '+(match.match_status==='ambiguous'?'ambiguous match':'unmatched identity'):'');
}
function parallelBadge(event) {
  const group=state.parallelByEvent.get(event.id);
  return group?`<span class="parallel-badge" title="Inferred from recorded interval overlap; peak ${group.max_concurrency} tools at once">Parallel ${esc(group.display_label||group.label)}</span>`:'';
}
function renderParallelSummary(events) {
  const panel=$('#parallel-summary');
  panel.hidden=!hasFeature('parallel_groups')||state.tab==='inputs';
  if(panel.hidden)return;
  const shown=new Set(events.map(e=>e.id));
  const groups=state.parallelGroups;
  const visible=groups.map(g=>({group:g,count:g.event_ids.filter(id=>shown.has(id)).length})).filter(g=>g.count);
  const view=$('#source').value==='unified'?'view':'source';
  const title=groups.length?`${groups.length} parallel group${groups.length===1?'':'s'} in this ${view}`:`No parallel groups detected in this ${view}`;
  const missing=!(state.stats?.counts.tool)?'No tool events are recorded in this source. ':'';
  panel.innerHTML=`<strong>${title}</strong><p>${missing}Inferred from overlapping recorded tool intervals. Groups use all recorded intervals for each source, including events outside this view.${groups.length?'':' No detected overlap does not establish that all calls ran sequentially.'}</p>`+(groups.length&&!visible.length?'<p>No group members match the loaded view.</p>':'')+`<div class="parallel-cards">${visible.map(({group:g,count})=>`<div class="parallel-card"><strong>Parallel ${esc(g.display_label||g.label)}</strong><span>${g.tool_count} tools · peak ${g.max_concurrency} at once</span><span>${duration(g.overlap_ms)} overlapping time${count<g.tool_count?` · ${count}/${g.tool_count} tools shown`:''}</span></div>`).join('')}</div>`;
}
function renderEvents() {
  $('#export').textContent=state.tab==='inputs'?'↓ Export inputs':$('#source').value==='unified'?'↓ Export source records':'↓ Export JSONL';
  const events=state.tab==='timeline'&&$('#source').value!=='unified'?state.events.filter(e=>['llm','tool','user_wait'].includes(e.kind)||e.end_time!=null):state.events;
  renderParallelSummary(events);
  if(!events.length){
    const counts=state.stats?.counts||{};
    const total=Object.values(counts).reduce((sum,count)=>sum+count,0);
    const operations=state.stats?.timeline_count||0;
    const noOperations=state.tab==='timeline'&&!operations;
    const title=noOperations?'No timed events recorded':'No matching events';
    const message=noOperations?`${total} event${total===1?'':'s'} in this source; none have a recorded interval or an open LLM, tool, or user-wait operation. Open All events to inspect the recorded data.`:$('#event-search').value?'Clear or change the event filter, or choose another source.':state.tab==='inputs'?'No user inputs are recorded in this source. Choose another source or open All events.':'No events are recorded in this source.';
    $('#event-list').innerHTML=`<div class="empty"><h2>${title}</h2><p>${message}</p></div>`;return;
  }
  if(state.tab==='timeline') {
    const sorted=[...events].sort((a,b)=>Number(timestampNs(a.start_time)-timestampNs(b.start_time)));
    const start=timestampNs(sorted[0].start_time);let end=start+1n;for(const e of sorted){const n=timestampNs(e.end_time||e.start_time);if(n>end)end=n;}
    const range=Number(end-start);
    $('#event-list').innerHTML='<div class="timeline-head"><span>OPERATION</span><span>RELATIVE TIMELINE · LOADED EVENTS</span><span>DURATION</span></div>'+sorted.map(e=>{const a=Number(timestampNs(e.start_time)-start)/range*100;const ms=e.end_time?Number(timestampNs(e.end_time)-timestampNs(e.start_time))/1e6:null;const width=e.end_time?Math.max(.3,Number(timestampNs(e.end_time)-timestampNs(e.start_time))/range*100):.3;return `<div tabindex="0" class="timeline-row${e.unified?.match_status==='child'?' child-operation':''}" data-event="${esc(e.id)}"><div class="event-name"><i class="dot ${e.kind}"></i>${e.unified?.match_status==='child'?'↳ ':''}${esc(e.name)}${['user','assistant'].includes(e.kind)?`<span class="message-preview">${esc((e.text||'').slice(0,180))}</span>`:''}<small>${e.kind==='event'?'other span · ':''}${$('#source').value==='unified'?esc(eventContext(e))+' · ':''}${esc(e.timing)}${e.status!=='ok'?' · '+esc(e.status):''}</small>${parallelBadge(e)}</div><div class="track"><div class="bar ${e.kind}${e.end_time==null?' instant':''}" style="left:${Math.min(a,99.7)}%;width:${Math.min(width,100-a)}%"></div></div><span class="event-duration">${e.end_time==null&&!['llm','tool','user_wait'].includes(e.kind)?'event':duration(ms)}</span></div>`;}).join('');
  } else if(state.tab==='inputs') {
    $('#event-list').innerHTML=events.map((e,i)=>`<article class="input-card"><div class="input-card-head"><span>INPUT ${i+1} · ${date(e.start_time)}${e.attributes?.input_attribution?.origin==='human'?' · Inferred human':''}</span><div class="actions"><button class="button small" data-event="${esc(e.id)}">Inspect</button>${canBranch()?`<button class="button small" data-branch="${esc(e.id)}">Branch & edit ↗</button>`:''}</div></div><pre>${esc(e.text||'[Prompt content not recorded]')}</pre></article>`).join('');
  } else {
    $('#event-list').innerHTML=events.map(e=>`<div tabindex="0" class="event-row" data-event="${esc(e.id)}"><span class="pill">${esc(e.kind)}</span><span>${esc(e.name)} ${parallelBadge(e)}${$('#source').value==='unified'?`<small>${esc(eventContext(e))}</small>`:''}</span><span>${date(e.start_time)}</span></div>`).join('');
  }
  document.querySelectorAll('[data-event]').forEach(el=>{const open=()=>inspectEvent(state.events.find(e=>e.id===el.dataset.event));el.onclick=open;el.onkeydown=e=>{if(e.key==='Enter')open();};});
  document.querySelectorAll('[data-branch]').forEach(el=>el.onclick=()=>{state.input=el.dataset.branch;$('#replacement').value=state.events.find(e=>e.id===state.input).text;$('#native-plan').hidden=!hasFeature('native_resume')||state.session.agent!=='codex';$('#replay').hidden=!hasFeature('replay');$('#branch-note').textContent=[hasFeature('replay')?'Model replay continues the transcript with the configured model.':'',hasFeature('native_resume')&&state.session.agent==='codex'?'Native Codex branching produces a plan to run locally.':''].filter(Boolean).join(' ')+' Earlier files are not restored.';$('#branch-dialog').showModal();});
}
async function route() {
  const dashboard=location.hash==='#/usage'||location.hash.startsWith('#/usage?');
  $('#dashboard-nav').classList.toggle('active',dashboard);$('#home').classList.toggle('active',!dashboard);
  if(dashboard&&hasFeature('token_usage')){state.request++;state.listRequest++;state.sid=null;$('#list-view').hidden=true;$('#detail-view').hidden=true;$('#dashboard-view').hidden=false;$('#breadcrumbs').textContent='Workspace / Usage dashboard';await loadDashboard();return;}
  ++dashboardRequest;$('#dashboard-view').hidden=true;
  const sid=dashboard?'':decodeURIComponent(location.hash.slice(1));if(sid){await openSession(sid);}else{state.request++;state.sid=null;$('#list-view').hidden=false;$('#detail-view').hidden=true;$('#breadcrumbs').textContent='Workspace / Sessions';await loadSessions();} }
$('#back').onclick=()=>{location.hash='';};
$('#home').onclick=run(async()=>{state.listKind='session';state.offset=0;document.querySelectorAll('[data-list-kind]').forEach(b=>b.classList.toggle('active',b.dataset.listKind==='session'));if(location.hash)location.hash='';else await loadSessions();});
document.querySelectorAll('[data-event-view]').forEach(button=>button.onclick=()=>setEventView(button.dataset.eventView,true));
$('#refresh').onclick=run(loadSessions);$('#prev').onclick=run(async()=>{state.offset=Math.max(0,state.offset-20);await loadSessions();});$('#next').onclick=run(async()=>{state.offset=state.next;await loadSessions();});
$('#search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(run(async()=>{state.offset=0;await loadSessions();}),250);};
document.querySelectorAll('[data-list-kind]').forEach(button=>button.onclick=run(async()=>{state.listKind=button.dataset.listKind;state.offset=0;document.querySelectorAll('[data-list-kind]').forEach(b=>b.classList.toggle('active',b===button));await loadSessions();}));
$('#producer').onchange=()=>{state.offset=0;run(loadSessions)();};
$('#category').onchange=run(async()=>{state.offset=0;await loadSessions();});
$('#import').onclick=()=>{if(canImport())$('#file').click();};
$('#file').onchange=run(async()=>{if(!canImport())return;const files=[...$('#file').files];let last;for(const file of files){const result=await json('/api/v1/import/codex',{method:'POST',headers:{'Content-Type':'application/x-ndjson'},body:file});last=result.session_ids[0];notice(`Imported ${file.name}: ${result.inserted_events} new events`);}$('#file').value='';await loadSessions();if(last)location.hash=encodeURIComponent(last);});
$('#demo').onclick=run(()=>busy($('#demo'),async()=>{if(!canImport())return;const response=await fetch('/static/demo.jsonl');if(!response.ok)throw Error('Demo fixture unavailable');const result=await json('/api/v1/import/codex',{method:'POST',headers:{'Content-Type':'application/x-ndjson'},body:await response.text()});notice('Demo imported. Explore the recorded session.');location.hash=encodeURIComponent(result.session_ids[0]);}));
document.querySelectorAll('[data-tab]').forEach(button=>button.onclick=run(async()=>{if(button.dataset.tab==='inputs'&&!hasFeature('inputs'))return;state.tab=button.dataset.tab;document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b===button));await loadEvents();}));
$('#source').onchange=run(()=>loadEvents());$('#more').onclick=run(()=>loadEvents(true));$('#event-search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(run(()=>loadEvents()),250);};
$('#classify-page').onclick=run(classifyPage);
$('#stop-classification').onclick=()=>{state.stopClassification=true;};
$('#classify').onclick=run(()=>busy($('#classify'),async()=>{if(!hasFeature('classification')||state.session?.producer==='agentboard')return;const sid=state.sid;const result=await json(`/api/v1/sessions/${encodeURIComponent(sid)}/classify`,{method:'POST'});if(state.sid===sid){state.session.classification=result;renderClassification(state.session);}notice(result.dummy?`Classified with dummy model: ${result.fallback_reason}`:'Session purpose classified');}));
$('#export').onclick=run(()=>busy($('#export'),async()=>{if(!hasFeature('export'))return;const response=await api(`/api/v1/sessions/${encodeURIComponent(state.sid)}/export${state.tab==='inputs'?'?kind=user':''}`);download(await response.text(),'agentboard-events.jsonl');}));
async function branch(mode){if(!hasFeature('inputs',mode==='codex-plan'?'native_resume':'replay'))return;const replacement=$('#replacement').value;if(!replacement.trim())throw Error('Enter a replacement input');const result=await json(`/api/v1/sessions/${encodeURIComponent(state.sid)}/${mode}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input_id:state.input,replacement})});$('#branch-dialog').close();if(mode==='codex-plan'){download(JSON.stringify(result,null,2),'codex-branch-plan.json','application/json');notice('Plan downloaded. Use agentboard resume to execute locally.');}else{notice(result.dummy?'Replay completed with dummy model':'Replay completed');location.hash=encodeURIComponent(result.session_id);}}
$('#replay').onclick=run(()=>busy($('#replay'),()=>branch('replay')));$('#native-plan').onclick=run(()=>busy($('#native-plan'),()=>branch('codex-plan')));
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
$('#token').onclick=()=>{$('#api-token').value=sessionStorage.getItem('agentboard-token')||'';$('#token-dialog').showModal();};
$('#save-token').onclick=run(async()=>{sessionStorage.setItem('agentboard-token',$('#api-token').value);$('#token-dialog').close();await init();});
window.onhashchange=run(route);
async function init() {
  try {
    const config=await json('/api/v1/config');
    applyFeatures(config);
    const selectedCategory=$('#category').value;
    $('#category').innerHTML='<option value="">All purposes</option><option value="unclassified">Unclassified</option>'+state.purposes.map(p=>`<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('');
    $('#category').value=selectedCategory;
    $('#purpose-note').textContent=config.model_mode==='dummy'?'Dummy mode uses test keyword rules. Classify only the unclassified sessions on this page.':'Run the configured model for unclassified sessions on this page.'+(config.model_mode==='auto'?' Offline requests fall back to labeled dummy results.':'');
    $('#endpoint-hint').textContent=location.host;
    $('#connection').textContent=config.environment==='dev'?'● Connected · DEV':'● Connected';
    await route();
  } catch(error) {
    $('#connection').textContent='○ Connection required';
    throw error;
  }
}
run(init)();

$('#export-raw').onclick=run(()=>busy($('#export-raw'),async()=>{if(!hasFeature('raw_archive','export'))return;const response=await api(`/api/v1/sessions/${encodeURIComponent(state.sid)}/raw`);download(await response.arrayBuffer(),'rollout.jsonl');}));
$('#usage-model').onchange=run(()=>loadUsage());
$('#usage-refresh').onclick=run(()=>busy($('#usage-refresh'),()=>loadUsage(false,true)));
$('#usage-more').onclick=run(()=>busy($('#usage-more'),()=>loadUsage(true)));
$('#usage-export').onclick=run(()=>busy($('#usage-export'),async()=>{
  if(!hasFeature('token_usage','export')||!usageReport?.archive)return;
  const params=new URLSearchParams({model_override:usageReport.model_override||'',import_id:usageReport.archive.id});
  const response=await api(`/api/v1/sessions/${encodeURIComponent(state.sid)}/usage/export?${params}`);
  download(await response.text(),'agentboard-usage.json','application/json');
}));

let dashboardRequest=0,dashboardReport=null,dashboardMetadata={};
function dashboardOptions(selector,values,label,selected='') {
  $(selector).innerHTML=`<option value="">${esc(label)}</option>`+values.map(value=>`<option value="${esc(value)}">${esc(value)}</option>`).join('');
  if(selected&&!values.includes(selected))$(selector).innerHTML+=`<option value="${esc(selected)}">${esc(selected)}</option>`;
  $(selector).value=selected;
}
function renderDashboardMetadata() {
  $('#dashboard-metadata-chips').innerHTML=Object.entries(dashboardMetadata).map(([key,value])=>`<button type="button" class="button small" data-metadata-remove="${esc(key)}" aria-label="Remove metadata filter ${esc(key)}">${esc(key)} = ${esc(JSON.stringify(value))} ×</button>`).join('');
  document.querySelectorAll('[data-metadata-remove]').forEach(button=>button.onclick=()=>{delete dashboardMetadata[button.dataset.metadataRemove];renderDashboardMetadata();});
}
async function loadDashboard() {
  if(!hasFeature('token_usage'))return;
  const request=++dashboardRequest;$('#dashboard-filter-fields').disabled=true;
  const params=new URLSearchParams(location.hash.split('?')[1]||'');
  $('#dashboard-content').innerHTML='<p class="loading">Calculating usage across matching sessions…</p>';
  $('#dashboard-pagination').hidden=true;
  try {
    const data=await json(`/api/v1/usage-summary?${params}`);
    if(request!==dashboardRequest||$('#dashboard-view').hidden)return;
    dashboardReport=data;dashboardMetadata=data.filters.metadata;
    $('#dashboard-start').value=data.filters.start?.slice(0,10)||'';
    const end=data.filters.end?new Date(data.filters.end):null;
    if(end)end.setUTCDate(end.getUTCDate()-1);
    $('#dashboard-end').value=end?end.toISOString().slice(0,10):'';
    $('#dashboard-period').value=data.filters.start||data.filters.end?'custom':'all';
    $('#dashboard-search').value=data.filters.q;$('#dashboard-producer').value=data.filters.producer;
    $('#dashboard-tags').value=data.filters.tags.join(', ');
    dashboardOptions('#dashboard-agent',data.facets.agents,'All agents',data.filters.agent);
    dashboardOptions('#dashboard-model',data.facets.models,'All models',data.filters.model);
    dashboardOptions('#dashboard-metadata-key',Object.keys(data.facets.metadata),'Choose a field');
    dashboardOptions('#dashboard-metadata-value',[],'Choose a value');
    $('#dashboard-tag-options').innerHTML=data.facets.tags.map(tag=>`<option value="${esc(tag)}"></option>`).join('');
    renderDashboardMetadata();
    $('#dashboard-content').innerHTML=dashboardHTML(data);
    const offset=Number(params.get('offset')||0);
    $('#dashboard-pagination').hidden=!data.summary.sessions;
    $('#dashboard-page-info').textContent=`${data.items.length?offset+1:0}–${offset+data.items.length} of ${data.summary.sessions} sessions`;
    $('#dashboard-prev').disabled=offset===0;$('#dashboard-next').disabled=data.next_offset===null;
  } catch(error) {
    if(request!==dashboardRequest)return;
    $('#dashboard-content').innerHTML=`<div class="panel empty"><h2>Could not load usage</h2><p>${esc(error.message)}</p><p>Adjust the filters or refresh to try again.</p></div>`;
  } finally {
    if(request===dashboardRequest)$('#dashboard-filter-fields').disabled=false;
  }
}
function submitDashboard() {
  const params=dashboardParams({start:$('#dashboard-start').value,end:$('#dashboard-end').value,
    q:$('#dashboard-search').value,agent:$('#dashboard-agent').value,producer:$('#dashboard-producer').value,
    model:$('#dashboard-model').value,tags:$('#dashboard-tags').value,metadata:dashboardMetadata});
  const hash=`#/usage${params.size?'?'+params:''}`;
  if(location.hash===hash)return loadDashboard();
  location.hash=hash;
}
$('#dashboard-filters').onsubmit=run(event=>{event.preventDefault();return submitDashboard();});
$('#dashboard-refresh').onclick=run(()=>loadDashboard());
$('#dashboard-reset').onclick=run(()=>{if(location.hash==='#/usage')return loadDashboard();location.hash='#/usage';});
$('#dashboard-period').onchange=()=>{
  const period=$('#dashboard-period').value;
  if(period==='custom')return;
  let start='',end='';
  if(period!=='all'){const now=new Date();end=now.toISOString().slice(0,10);now.setUTCDate(now.getUTCDate()-Number(period)+1);start=now.toISOString().slice(0,10);}
  $('#dashboard-start').value=start;$('#dashboard-end').value=end;
};
for(const id of ['start','end'])$(`#dashboard-${id}`).onchange=()=>{$('#dashboard-period').value='custom';};
$('#dashboard-metadata-key').onchange=()=>dashboardOptions('#dashboard-metadata-value',dashboardReport?.facets.metadata[$('#dashboard-metadata-key').value]||[],'Choose a value');
$('#dashboard-add-metadata').onclick=run(()=>{
  const key=$('#dashboard-metadata-key').value,value=$('#dashboard-metadata-value').value;
  if(!key||!value)throw Error('Choose a metadata field and value');
  dashboardMetadata={...dashboardMetadata,[key]:JSON.parse(value)};renderDashboardMetadata();
});
for(const direction of ['prev','next'])$(`#dashboard-${direction}`).onclick=run(()=>{
  const params=new URLSearchParams(location.hash.split('?')[1]||'');
  params.set('offset',direction==='next'?dashboardReport.next_offset:Math.max(0,Number(params.get('offset')||0)-20));
  location.hash=`#/usage?${params}`;
});
$('#session-tags-form').onsubmit=run(async event=>{
  event.preventDefault();
  const sid=state.sid,tags=$('#session-tags').value.split(',').map(tag=>tag.trim()).filter(Boolean);
  await busy($('#session-tags-save'),async()=>{
    const result=await json(`/api/v1/sessions/${encodeURIComponent(sid)}/tags`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({tags})});
    if(state.sid===sid){state.session.tags=result.tags;$('#session-tags').value=result.tags.join(', ');}
    notice('Session tags saved');
  });
});
