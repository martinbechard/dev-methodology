"use strict";
const $ = selector => document.querySelector(selector);
const known = value => typeof value === "number" && Number.isFinite(value);
const number = value => known(value) ? value.toLocaleString() : "Unknown";
const text = value => value == null ? "Unknown" : typeof value === "string" ? value : JSON.stringify(value);
const displayLabels = {"full_population": "All relevant records", "measured_records": "Records with measurements", "failed_retained": "Refresh failed; showing saved data", "recorded_zero": "Zero tokens recorded", "no_measured_turns": "No token counts recorded", "partial_usage": "Some token counts are missing", "ordinal_turn_identity": "Turns matched by their order", "unproven_turn_identity": "Turn could not be identified", "conflicting_turn_evidence": "Turn records disagree", "conflicting_turn_usage": "Token counts disagree", "conflicting_turn_attribution": "Records disagree about which work the turn belongs to", "ambiguous_resumed_turn_identity": "Resumed turn could not be matched", "missing_turn_timestamp": "Completion time is missing", "missing_thread_baseline": "Initial token count is missing", "missing_cumulative_usage": "Running token total is missing", "invalid_cumulative_usage_delta": "Running token totals are inconsistent", "live_partial_measurement": "Usage is still being recorded"};
const words = value => value == null ? "Unknown" : displayLabels[String(value)] || String(value).replaceAll("_", " ");
const date = value => {if (value == null) return "Unknown time"; if(typeof value==="string" && /^\d{4}-\d{2}-\d{2}$/.test(value)){const [year,month,day]=value.split("-").map(Number);return new Date(year,month-1,day).toLocaleDateString();} const d = new Date(typeof value === "number" ? value * 1000 : value); return Number.isNaN(d.getTime()) ? "Unknown time" : d.toLocaleString();};
const duration = value => !known(value) ? "Unknown" : value < 60 ? `${Math.round(value)}s` : value < 3600 ? `${Math.round(value / 60)}m` : `${(value / 3600).toFixed(1)}h`;
function el(tag, content, className) {const node = document.createElement(tag); if (content != null) node.textContent = text(content); if (className) node.className = className; return node;}
function badge(value) {return el("span", words(value), `badge ${String(value || "unknown").toLowerCase().replace(/[^a-z]/g, "")}`);}
function empty(message) {return el("p", message, "empty");}
function titled(title, body) {const section = el("section", null, "detail-section"); section.append(el("h3", title), body); return section;}
function total(usage) {return usage && known(usage.input_tokens) && known(usage.output_tokens) ? usage.input_tokens + usage.output_tokens : null;}
function sum(rows, key) {const values = rows.map(row => row.usage?.[key]).filter(known); return values.length ? values.reduce((a,b) => a+b,0) : null;}
function executionDuration(row) {const explicit=row.elapsed_seconds??row.duration_seconds;if(known(explicit))return explicit>=0?explicit:null;return known(row.started_unix)&&known(row.finished_unix)&&row.finished_unix>=row.started_unix?row.finished_unix-row.started_unix:null;}
function itemTitle(item) {return item.title || item.item_id?.replaceAll("-", " ") || "Unidentified item";}
let runtime = null, runtimeConnected = true;
function runtimeHealthy() {return runtimeConnected && runtime?.heartbeat && Date.now()/1000-runtime.heartbeat <= 3*runtime.heartbeat_interval && !["Stopped","Stopping"].includes(runtime.status);}
function runtimeAgent(id) {return runtime?.agents?.find(agent=>agent.role==="development"&&agent.item===id);}
function recordedDecision(item) {
  // A receipt applies only to the exact provider revision it verified.
  return [...(snapshot?.decisions?.jobs||[])].reverse().find(result=>
    result.item_id===item.item_id && result.persisted===true &&
    result.revision===item.revision && result.state===item.effective_state);
}
function executionNotice(item) {
  if(item.stored_state!=="Running")return null;
  if(runtime?.status==="Stopping")return "Harness stopping · execution activity unconfirmed";
  if(runtime?.status==="Stopped")return "Inactive · harness offline";
  if(!runtimeHealthy())return "Execution activity unconfirmed";
  return runtimeAgent(item.item_id)?null:"Inactive · no active execution";
}
function status(item) {
  return item.stored_state || "Unknown";
}

let snapshot = null, selected = null, refreshing = false, selectedStatus = "";
const transparentItems = () => snapshot?.transparency?.items || [];
const itemEvidence = id => transparentItems().find(row => row.item_id === id);
const activityLabels={canceled:"Canceled",cancelled:"Canceled",deferred:"Deferred",awaiting_coordinator:"Waiting for the coordinator",waiting_approval:"Waiting for approval",waiting_review:"Waiting for review",review_complete:"Review complete; next step unconfirmed",blocked:"Blocked",completed:"Completed",ready:"Ready",stopped:"Stopped",holding:"Holding",abandoned:"Abandoned",stalled:"Stalled",user_action_required:"Decision needed",starting:"Starting",active:"Executing",executing:"Executing",running:"Activity unconfirmed",unknown:"Activity unconfirmed"};
function displayStatus(item) {return status(item);}
function decisionFor(item) {
  const outcome=runtime?.outcomes?.[item.item_id];
  const updated=typeof item.updated_at==="number"?item.updated_at:Date.parse(item.updated_at||itemEvidence(item.item_id)?.activity?.last_event_at)/1000;
  if(outcome?.user_action && !recordedDecision(item) && !(updated>outcome.time))return outcome.user_action;
  return itemEvidence(item.item_id)?.user_action;
}
function recordedStatus(value) {return value==="Running"?"In progress":words(value);}
function metric(label, value, format = value => known(value) ? number(value) : text(value)) {const node = el("div"); node.append(el("small", label), el("strong", format(value))); return node;}
function fields(entries) {const list = el("dl", null, "facts"); for (const [name,value] of entries) list.append(el("dt", name), el("dd", value)); return list;}
function liveExecutions() {return (snapshot.executions || []).filter(row => row.source_repository_match === true && row.fixture === false && row.evidence_kind === "live");}
function itemExecutions(id) {return liveExecutions().filter(row => row.item_id === id);}
function selectItem(id) {if (!(snapshot.items || []).some(item => item.item_id === id)) return; selected=id; $("#search").value=""; selectedStatus=""; renderItems(); renderDetail(); $("#detail").scrollIntoView({block:"start"});}
function itemLink(id) {const item=(snapshot.items || []).find(row=>row.item_id===id);if(!item)return el("span",`${id || "Unidentified item"} (not in current item list)`,"detail-id");const button=el("button",itemTitle(item),"queue-link");button.addEventListener("click",()=>selectItem(id));return button;}
let evidenceRequest=0;
async function openEvidence(reference,itemId) {
  const dialog=$("#evidence-dialog"), content=$("#evidence-content"), request=++evidenceRequest;
  content.replaceChildren(el("p","Loading recorded evidence…","muted"));$("#evidence-title").textContent="Evidence";
  if(!dialog.open)dialog.showModal();
  try {
    const params=new URLSearchParams({ref:reference});if(itemId)params.set("item_id",itemId);
    const response=await fetch(`/api/evidence?${params}`,{cache:"no-store",credentials:"omit"});const result=await response.json();
    if(request!==evidenceRequest)return;
    if(!response.ok || result.error)throw new Error(result.error || "Evidence unavailable");
    $("#evidence-title").textContent=result.title || "Recorded evidence";
    content.replaceChildren(fields([["Reference",result.reference || reference],["Type",words(result.kind)],["Item",result.item_id || "General evidence"]]));
    if(result.coverage)content.append(el("p",result.coverage,"notice"));
    if(result.content?.supporting_references?.length){const refs=el("section");refs.append(el("h3","Supporting evidence"));for(const ref of result.content.supporting_references){if(ref.available){const button=el("button",ref.reference,"evidence-link");button.addEventListener("click",()=>openEvidence(ref.reference,ref.item_id));refs.append(button);}else if(ref.url){const link=el("a",ref.reference,"evidence-link");link.href=ref.url;link.target="_blank";link.rel="noopener noreferrer";refs.append(link);}else refs.append(el("p",`${ref.reference} — referenced source is not available in this snapshot`,"legend"));}content.append(refs);}
    if(result.kind==="artifact"){
      const facts=result.content||{};
      content.append(el("p",facts.artifact||"Recorded artifact"),el("p",`Checked ${date(facts.checked_at)}. ${facts.scope||""}`,"legend"));
      if(facts.gap||facts.link_gap)content.append(el("p",facts.gap||facts.link_gap,"notice"));
      for(const binding of facts.accepted_bindings||[]){
        content.append(el("p",binding.current_matches_accepted===true?"The current file matches the approved commit.":binding.current_matches_accepted===false?"The current file differs from the approved commit. Check the changes before relying on it.":"The file could not be compared with the approved commit.",binding.current_matches_accepted===true?"legend":"notice"));
        if(binding.artifact_url){const target=new URL(binding.artifact_url);if(target.protocol==="https:"&&target.hostname==="github.com"){const link=el("a","Open accepted artifact on GitHub","evidence-link");link.href=target.href;link.target="_blank";link.rel="noopener noreferrer";content.append(link,el("p","Opens the exact recorded commit. Remote availability and access have not been checked by this dashboard.","legend"));}}
      }
      const metadata=el("details",null,"evidence-details");metadata.append(el("summary","File hashes and recorded commits"),el("pre",JSON.stringify(facts,null,2),"evidence-json"));content.append(metadata);
    }else content.append(el("pre",JSON.stringify(result.content || {},null,2),"evidence-json"));
  } catch(error) {if(request!==evidenceRequest)return;const retry=el("button","Try again");retry.addEventListener("click",()=>openEvidence(reference,itemId));content.replaceChildren(el("p",`Evidence could not be opened: ${error.message}`,"notice"),retry);}
}
function evidenceDetails(references,itemId=selected) {
  const details=el("details",null,"evidence-details"), refs=[...new Set((Array.isArray(references)?references:references?[references]:[]).map(text))];
  if(!refs.length)return el("span");
  details.dataset.preserveKey=`evidence:${itemId || ""}:${JSON.stringify(refs)}`;details.append(el("summary",`Evidence references${refs.length?` (${refs.length})`:""}`));
  if(!refs.length)details.append(el("p","No reference recorded.","legend"));
  for(const ref of refs){if(ref==="[local path]"){details.append(el("p","The historical record contains a redacted local path; no openable reference was recorded.","legend"));continue;}const button=el("button",ref,"evidence-link");button.addEventListener("click",()=>openEvidence(ref,itemId));details.append(button);}
  return details;
}
function dateSource(item,key) {const provenance=item.date_provenance?.[key];return provenance?.kind==="git"?`${key==="created_at"?"First recorded":"Latest content"} commit${provenance.commit?` ${provenance.commit.slice(0,8)}`:""}`:provenance?.kind==="explicit"?`Recorded ${provenance.field || "date"}`:null;}
function sortItems(items,mode=$("#sort").value || "created-desc") {
  const tie=(a,b)=>String(a.item_id || "").localeCompare(String(b.item_id || ""),"en");
  return [...items].sort((a,b)=>{if(mode==="title")return itemTitle(a).localeCompare(itemTitle(b),"en",{sensitivity:"base"})||tie(a,b);const key=mode.startsWith("updated")?"updated_at":"created_at",first=timestamp(a[key]),second=timestamp(b[key]);if(first==null||second==null)return first==null?(second==null?tie(a,b):1):-1;return (mode.endsWith("asc")?first-second:second-first)||tie(a,b);});
}
function renderStatusPills() {
  const counts=new Map();for(const item of snapshot.items||[])counts.set(displayStatus(item),(counts.get(displayStatus(item))||0)+1);
  const states=["","Running","Ready","User Action Required","Blocked","Completed",...counts.keys()].filter((value,index,all)=>all.indexOf(value)===index);
  const panel=$("#status-pills"),focused=document.activeElement?.closest("#status-pills button")?.dataset.status;
  panel.replaceChildren();
  for(const value of states){const label=value==="User Action Required"?"Needs your action":value||"All",count=value?counts.get(value)||0:snapshot.items.length,button=el("button",`${label} ${number(count)}`,"state-count");button.type="button";button.dataset.status=value;button.setAttribute("aria-pressed",String(selectedStatus===value));button.addEventListener("click",()=>{selectedStatus=value;renderItems();renderDetail();});panel.append(button);if(focused===value)button.focus({preventScroll:true});}
}
function renderItems() {
  if (!snapshot) return;
  renderStatusPills();
  const search = $("#search").value.toLowerCase(), state = selectedStatus;
  const all = snapshot.items || [], items = sortItems(all.filter(item => (!state || displayStatus(item) === state) && `${itemTitle(item)} ${item.item_id}`.toLowerCase().includes(search)));
  $("#clear-filters").hidden=!search&&!state;
  if(!items.some(item=>item.item_id===selected))selected=items[0]?.item_id||null;
  $("#item-count").textContent = `${items.length} / ${all.length}`;
  const list = $("#items"); list.replaceChildren();
  if (!items.length) list.append(empty("No work items match these filters."));
  for (const item of items) {
    const evidence = itemEvidence(item.item_id), row = el("button", null, `item-row${selected === item.item_id ? " selected" : ""}`);
    row.setAttribute("aria-pressed", String(selected === item.item_id)); row.append(el("p", itemTitle(item), "item-title"));
    const meta = el("div", null, "item-meta"); meta.append(badge(displayStatus(item)));if(known(evidence?.attempts?.current))meta.append(el("span",`${number(evidence.attempts.current)} recorded ${evidence.attempts.current===1?"attempt":"attempts"}`)); row.append(meta);if(executionNotice(item))row.append(el("p",executionNotice(item),"item-reason"));const dates=el("div",null,"item-dates");for(const [key,label] of [["created_at","Created"],["updated_at","Updated"]]){const value=el("span",`${label} ${date(item[key])}`);if(dateSource(item,key))value.title=dateSource(item,key);dates.append(value);}row.append(dates);
    if (!runtimeAgent(item.item_id) && (evidence?.lifecycle_context?.reason || evidence?.blocker?.reason)) row.append(el("p", evidence.lifecycle_context?.reason || evidence.blocker.reason, "item-reason"));
    row.addEventListener("click", () => {selected = item.item_id; renderItems(); renderDetail();}); list.append(row);
  }
}
function eventTime(event) {return event.at ?? event.occurred_at ?? event.committed_unix ?? event.finished_unix ?? event.started_unix ?? event.created_at;}
function timestamp(value) {const parsed = typeof value === "number" ? value * 1000 : Date.parse(value); return Number.isFinite(parsed) ? parsed : null;}
const timelineStates=new Map();
function meaningfulEvent(event) {if(event.stage!=="coordination")return true;return /decision|result|fail|block|correct|approv|resolv|verified|defer|cancel|priority_change/i.test(`${event.status||""} ${event.kind||""} ${typeof event.result==="string"?event.result:""}`);}
function timeline(events,key="detail") {
  if(!events.length)return empty("No execution or status-change events were collected. The original work item may contain other history.");
  const panel=el("div",null,"panel timeline"), state=timelineStates.get(key)||{scope:"outcomes",item:"",run:"",attempt:"",stage:"",from:"",to:"",page:0};timelineStates.set(key,state);
  const seen=new Set(), unique=events.filter(event=>{const signature=JSON.stringify(event);if(seen.has(signature))return false;seen.add(signature);return true;});
  const ordered=unique.map((event,index)=>({event,index})).sort((a,b)=>{const x=timestamp(eventTime(a.event)),y=timestamp(eventTime(b.event));return x==null?(y==null?a.index-b.index:1):y==null?-1:y-x||a.index-b.index;});
  const controls=el("div",null,"timeline-filters"), rows=el("div"), navigation=el("div",null,"timeline-navigation");
  const addSelect=(name,label,values)=>{if(!values.some(value=>value!=null&&value!==""))return;const wrapper=el("label",label),input=el("select");input.append(new Option(`All ${label.toLowerCase()}`,""));for(const value of [...new Set(values.filter(value=>value!=null&&value!=="").map(String))].sort())input.append(new Option(value,value));input.value=state[name];input.addEventListener("change",()=>{state[name]=input.value;state.page=0;draw();});wrapper.append(input);controls.append(wrapper);};
  if(key==="global"){const wrapper=el("label","Show"),scope=el("select");scope.append(new Option("Work outcomes & decisions","outcomes"),new Option("All events","all"));scope.value=state.scope||"outcomes";scope.addEventListener("change",()=>{state.scope=scope.value;state.page=0;draw();});wrapper.append(scope);controls.append(wrapper);addSelect("item","Items",events.map(event=>event.item_id));}
  addSelect("run","Runs",events.map(event=>event.run_id));addSelect("attempt","Attempts",events.map(event=>event.attempt));addSelect("stage","Stages",events.map(event=>event.stage||event.kind||event.role));
  for(const [name,label] of [["from","From date"],["to","Through date"]]){const wrapper=el("label",label),input=el("input");input.type="date";input.value=state[name];input.addEventListener("change",()=>{state[name]=input.value;state.page=0;draw();});wrapper.append(input);controls.append(wrapper);}
  const clear=el("button","Clear filters");clear.addEventListener("click",()=>{timelineStates.delete(key);panel.replaceWith(timeline(events,key));});controls.append(clear);panel.append(controls,el("p","Newest first. Date filters use your local time. Events without recorded dates are excluded when a date filter is set.","legend"),rows,navigation);
  function draw() {
    const from=state.from?new Date(`${state.from}T00:00:00`).getTime():null,toDate=state.to?new Date(`${state.to}T00:00:00`):null;if(toDate)toDate.setDate(toDate.getDate()+1);const to=toDate?.getTime();
    const filtered=ordered.filter(({event})=>{const at=timestamp(eventTime(event));return (key!=="global"||state.scope==="all"||meaningfulEvent(event))&&(!state.item||event.item_id===state.item)&&(!state.run||String(event.run_id)===state.run)&&(!state.attempt||String(event.attempt)===state.attempt)&&(!state.stage||(event.stage||event.kind||event.role)===state.stage)&&(from==null||(at!=null&&at>=from))&&(to==null||(at!=null&&at<to));});
    const size=50,pages=Math.max(1,Math.ceil(filtered.length/size));state.page=Math.min(state.page,pages-1);rows.replaceChildren();navigation.replaceChildren();
    if(!filtered.length)rows.append(empty(events.length?"No events match these filters.":"No recorded history in this evidence window."));
    for(const {event} of filtered.slice(state.page*size,(state.page+1)*size)) {
      const row=el("div",null,"event"),description=el("div"),when=el("time",date(eventTime(event)));
      description.append(el("p",event.label||event.summary||"Recorded event"));
      description.append(el("p",`${words(event.stage||event.role||event.kind||"status")} · ${recordedStatus(event.status||event.outcome||event.change||"recorded")}`,"muted"));
      if(event.item_id)description.append(itemLink(event.item_id));
      if(event.run_id || event.attempt!=null || event.operation_id){const metadata=el("details",null,"evidence-details");metadata.append(el("summary","Execution details"),el("p",`Run: ${event.run_id || "Not recorded"} · Attempt: ${event.attempt ?? "Not recorded"}`,"detail-id"));if(event.operation_id)metadata.append(el("p",`Operation: ${event.operation_id}`,"detail-id"));description.append(metadata);}
      if(event.execution)description.append(el("p",`Execution: ${words(event.execution.status)} · Started ${date(event.execution.started_at)} · Finished ${date(event.execution.finished_at)} · ${duration(event.execution.elapsed_seconds)}`,"legend"));
      description.append(evidenceDetails(event.evidence_refs||event.evidence||(event.commit?[`commit:${event.commit}`]:[]),event.item_id||null));row.append(when,description);rows.append(row);
    }
    const previous=el("button","Previous"),next=el("button","Next");previous.disabled=state.page===0;next.disabled=state.page===pages-1;
    previous.addEventListener("click",()=>{state.page--;draw();panel.scrollIntoView({block:"start"});});next.addEventListener("click",()=>{state.page++;draw();panel.scrollIntoView({block:"start"});});
    const count=el("span",`${filtered.length?state.page*size+1:0}–${Math.min((state.page+1)*size,filtered.length)} of ${filtered.length} events · Page ${state.page+1} of ${pages}`,"legend");count.setAttribute("aria-live","polite");navigation.append(previous,count,next);
    if(events.length!==unique.length)navigation.append(el("p",`${events.length-unique.length} identical duplicate records hidden. Different stages and outcomes remain separate.`,"legend"));
  }
  draw();if(unique.length<=1&&key!=="global"&&!state.item&&!state.run&&!state.attempt&&!state.stage&&!state.from&&!state.to){controls.hidden=true;navigation.hidden=true;const explanation=panel.childNodes[1];if(explanation)explanation.hidden=true;}return panel;
}
function stageTable(stages) {
  if (!stages?.length) return empty("No measured stage usage is available.");
  const hasTime=stages.some(stage=>known(stage.elapsed_seconds));
  const wrap = el("div", null, "table-scroll"), table = el("table"), head = el("thead"), headings = el("tr");
  for (const name of ["Stage", "Input", "Output", "Total tokens", ...(hasTime?["Recorded time"]:[]), "Measured / executions"]) headings.append(el("th", name)); head.append(headings); table.append(head);
  const body = el("tbody"); for (const stage of stages) {const row = el("tr"); for (const value of [words(stage.stage),number(stage.input_tokens),number(stage.output_tokens),number(stage.total_tokens),...(hasTime?[duration(stage.elapsed_seconds)]:[]),`${number(stage.measured_executions)} / ${number(stage.executions)}`]) row.append(el("td", value)); body.append(row);} table.append(body); wrap.append(table); return wrap;
}
const detailVersions=new WeakMap();
function sourceFacts(facts,showLabels=false) {
  const content=el("div");
  for(const fact of facts||[]){if(showLabels&&fact.label)content.append(el("strong",fact.label));content.append(el("p",fact.value?.replaceAll("`", "").replaceAll("**", "").replace(/\[([^\]]+)\]\(\[local path\]\)?/g,"$1 (local record unavailable in this dashboard)")),el("p",`${fact.section} · line ${fact.line}`,"legend"));}
  return content;
}
function sourceGroups(groups) {
  const content=el("dl",null,"source-facts");
  for(const [label,facts] of Object.entries(groups||{}))if(facts.length){const value=el("dd");value.append(sourceFacts(facts));content.append(el("dt",label),value);}
  return content;
}
function sourceRecordLink(item) {return evidenceDetails([`provider:${item.item_id}`],item.item_id);}
function renderSourceEvidence(item,panel) {
  const source=item.source_evidence;if(!source)return;
  const completed=item.stored_state==="Completed", blocked=item.stored_state==="Blocked";
  if(completed){
    const delivery=source.delivery||{},scope=delivery["Delivered scope"]||[],section=titled("Recorded delivery",scope.length?sourceFacts(scope):el("p","Delivery summary is not recorded in recognized source fields.","notice"));
    section.append(el("p","The work item is marked Completed. This dashboard has not checked the delivered work.","legend"));
    const lead={};for(const key of ["Completed at","Follow-on work and limitations"])if(delivery[key]?.length)lead[key]=delivery[key];section.append(sourceGroups(lead));
    const proof=el("details",null,"evidence-details");proof.dataset.preserveKey=`delivery:${item.item_id}`;proof.append(el("summary","Commit, artifacts, review and verification"));const more={};for(const [key,value]of Object.entries(delivery))if(!["Delivered scope","Completed at","Follow-on work and limitations"].includes(key))more[key]=value;proof.append(sourceGroups(more));
    for(const link of source.links||[]){const button=el("button",`${link.artifact}${link.exists?"":" — unavailable"}`,"evidence-link");button.addEventListener("click",()=>openEvidence(link.reference,item.item_id));proof.append(button);}
    if(!delivery["Delivery approval"]?.length)proof.append(el("p","No delivery approval was recorded for this code version. Permission to make corrections does not authorize delivery.","notice"));
    section.append(proof,sourceRecordLink(item));panel.append(section);
  }
  if(blocked){
    const section=titled("Recorded blocker",sourceGroups(source.blocker));
    section.append(el("p","This is the recorded blocker. It may have been resolved since the last check.","legend"),fields([["Last blocker check",source.last_verified_at?date(source.last_verified_at):"Unknown"],["Record last read",date(source.observed_at)]]));
    for(const verification of source.blocker_verifications||[])section.append(sourceGroups(verification.facts),el("p",verification.qualifying?"This recorded check addresses the blocker above. The dashboard has not repeated it.":"This check is incomplete or addresses a different blocker, so it cannot tell us when this blocker was last verified.","legend"));
    for(const link of source.recovery_links||[])section.append(link.item_id?itemLink(link.item_id):el("p",`${link.value} — ${link.resolution}`,"notice"));
    section.append(sourceRecordLink(item));panel.append(section);
  }
  if(source.audits?.length){const section=titled("Recorded completion audit",el("p","Audit conclusions are quoted from the source; they are distinct from checks performed by this dashboard.","legend"));for(const audit of source.audits){const lead={},more={};for(const field of audit.fields){const target=["disposition","verified at","owner","next check","next action","revisit condition"].includes(field.label.toLowerCase())?lead:more;(target[field.label]??=[]).push({...field,section:audit.section});}section.append(sourceGroups(lead));const details=el("details",null,"evidence-details");details.append(el("summary","Audit evidence and limitations"),sourceGroups(more));section.append(details);}panel.append(section);}else if(completed)panel.append(el("p","No completion audit was found. Ask the audit owner to record what was checked and any follow-up needed.","notice"));
  if(source.gaps?.length){const details=el("details",null,"evidence-details");details.dataset.preserveKey=`source-gaps:${item.item_id}`;details.append(el("summary",`Source evidence gaps or conflicting values (${source.gaps.length})`));for(const gap of source.gaps)details.append(el("p",gap,"notice"));panel.append(details);}
  if(source.latest_events?.length){const latest=source.latest_events[0],age=timestamp(source.observed_at)!=null&&timestamp(latest.at)!=null?(timestamp(source.observed_at)-timestamp(latest.at))/1000:null;panel.append(titled("Latest dated update",el("p",`${source.latest_events.map(row=>row.section).join("; ")} · ${date(latest.at)}${known(age)&&age>=0?` · ${age>=86400?`${Math.floor(age/86400)} days`:duration(age)} before observation`:""}`)),sourceFacts(source.latest_events.flatMap(event=>event.fields.filter(field=>["outcome","disposition","decision","transition"].includes(field.label.toLowerCase())).map(field=>({...field,section:event.section})))),el("p","Only updates with recorded dates are compared. An undated update may be newer.","legend"));}
}
function renderSourceHistory(item,panel) {
  const source=item.source_evidence;if(!source)return;
  if(source.estimates?.length){const section=titled("Planning estimates",sourceFacts(source.estimates));for(const estimate of source.estimates)section.append(el("p",`Estimate recorded: ${estimate.estimated_at?date(estimate.estimated_at):"exact time unknown"}`,"legend"));section.append(el("p","These are the original estimates, not measured usage.","legend"));panel.append(section);}
  const estimates=(snapshot.estimates||[]).filter(row=>row.item_id===item.item_id);
  if(estimates.length){const details=el("details",null,"evidence-details");details.append(el("summary","Analyst estimates"));for(const estimate of estimates)details.append(el("pre",JSON.stringify(estimate,null,2),"evidence-json"));panel.append(details);}
  const reports=(snapshot.reports||[]).filter(report=>JSON.stringify([report.findings,report.improvements]).includes(item.item_id));
  if(reports.length){const details=el("details",null,"evidence-details");details.append(el("summary","Analyst suggestions"));for(const report of reports)details.append(el("p",`Report ${report.report_id} · ${date(report.created_at)}`,"legend"),el("pre",JSON.stringify({findings:report.findings,improvements:report.improvements},null,2),"evidence-json"));panel.append(details);}
  const history=el("details",null,"evidence-details");history.dataset.preserveKey=`source-history:${item.item_id}`;history.append(el("summary",`Work item history (${source.events?.length||0} ${(source.events?.length||0)===1?"update":"updates"})`),el("p",`Source: ${source.record_location||"Unavailable"} · revision ${source.provider_revision||"Unknown"}. Each section is a work item update, not a separate execution. Dated updates appear newest first; undated updates and ties cannot be ordered.`,"legend"));
  for(const event of source.events||[]){const entry=el("details",null,"source-event");entry.append(el("summary",`${date(event.at)} · ${event.section}`));if(event.time_uncertainty)entry.append(el("p",event.time_uncertainty,"notice"));entry.append(sourceFacts(event.fields.map(field=>({...field,section:event.section})),true));history.append(entry);}
  if(source.identities?.length)history.append(titled("Recorded execution IDs",sourceFacts(source.identities)));
  const records=el("details");records.append(el("summary","Other recorded details"));for(const section of source.sections||[])records.append(el("h4",section.section),sourceFacts(section.fields.map(field=>({...field,section:section.section})),true));history.append(records,sourceRecordLink(item));panel.append(history);
}
function renderMeasurementCoverage(item,rows,panel) {
  const coverage=item.measurement_coverage;if(!coverage)return;
  const section=titled("Workflow execution records",el("p",rows.length?`${rows.length} matching workflow execution ${rows.length===1?"record":"records"} in the configured sources.` : "No workflow execution records were found for this item in the configured logs."));
  section.append(el("p",rows.length?"Only recorded token counts and timings are included.":"Work may still have run. Check Usage for measurements from agent session logs.","legend"));
  const details=el("details",null,"evidence-details");details.append(el("summary","Which records are included?"),el("p",coverage.scope),el("p",coverage.window));if(coverage.configured_window)details.append(el("p",`Source time range: ${text(coverage.configured_window)}`));if(coverage.history_limit!=null)details.append(el("p",`Work item history limit: ${coverage.history_limit}`));for(const note of coverage.notes||[])details.append(el("p",note));section.append(details);panel.append(section);
}

function renderDetail(panel=$("#detail"),itemId=selected) {
  const item=(snapshot.items||[]).find(row=>row.item_id===itemId);
  const version=JSON.stringify([item,item&&status(item),item&&decisionFor(item),itemEvidence(itemId),itemExecutions(itemId),snapshot.decisions?.bindings?.[itemId],decisionJobs.get(itemId)]);
  // Unrelated heartbeat and snapshot events must not replace interactive DOM.
  if(detailVersions.get(panel)===version)return;
  detailVersions.set(panel,version);
  panel.replaceChildren();
  if (!item) {panel.append(empty("Select a work item to inspect its evidence.")); return;}
  const evidence = itemEvidence(item.item_id), rows = itemExecutions(item.item_id), activity = evidence?.activity || {}, attempts = evidence?.attempts || {}, tags = el("div", null, "detail-tags");
  tags.append(badge(displayStatus(item)), badge(item.type || "Work item")); panel.append(tags,el("h2", itemTitle(item)));const identity=el("dl",null,"item-identity");identity.append(el("dt","Item ID"),el("dd",item.item_id,"detail-id"));panel.append(identity);const scheduling=snapshot.transparency?.queue,scheduled=scheduling?.order_available?scheduling.dispatch_order?.find(row=>row.item_id===item.item_id):null;if(scheduled)panel.append(titled("Next scheduled work",fields([[scheduling.paused?"Planned position":"Dispatch position",number(scheduled.position)],["Operation",({assess:"Read-only assessment",resume:"Resume existing work",new:"New implementation"})[scheduled.action]||"Not recorded"],...(scheduled.remaining_gate?[["Next step",scheduled.remaining_gate]]:[])])));else if(scheduling?.eligible_unranked?.includes(item.item_id))panel.append(el("p","Awaiting scheduling.","legend"));
  if(runtimeAgent(item.item_id)||executionNotice(item))panel.append(titled("Current execution",el("p",executionNotice(item)||(runtimeHealthy()?"Development agent is running; confirmed by the current harness heartbeat.":"The last development execution is unconfirmed; no current heartbeat is available."))));
  const userAction=decisionFor(item);
  if(userAction?.question){const currentDecision=status(item)==="User Action Required";const section=titled(currentDecision?"Decision needed":"Decision record",el("p",userAction.question));if(currentDecision)decisionControls(item,section);else for(const option of userAction.options||[])section.append(el("p",actionText(option)));if(userAction.resolution&&!(["unknown","submitted"].includes(decisionJobs.get(item.item_id)?.status)))section.append(fields([[currentDecision?"Decision status":"Recorded resolution",text(userAction.resolution)]]));section.append(evidenceDetails(userAction.evidence_refs,item.item_id));panel.append(section);}
  renderSourceEvidence(item,panel);
  panel.append(fields([["Created",date(item.created_at)],["Last updated",date(item.updated_at)]]));const dateSources=[["created_at","Created"],["updated_at","Updated"]].filter(([key])=>dateSource(item,key)).map(([key,label])=>`${label}: ${dateSource(item,key)}`);if(dateSources.length)panel.append(el("p",dateSources.join(" · "),"legend"));
  if (!evidence) panel.append(el("p", "Activity evidence is unavailable for this item.", "notice"));
  const context=evidence?.lifecycle_context;
  if(context&&!runtimeAgent(item.item_id)&&(context.reason||context.next_action)){const section=titled("Recorded plan",fields([["Reason",text(context.reason)],["Next action",text(context.next_action)],["Decision owner",text(context.decision_owner)],["Recorded",date(context.recorded_at)]]));if(context.resume_condition)section.append(fields([["Resume condition",context.resume_condition]]));section.append(evidenceDetails(context.evidence_refs,item.item_id));panel.append(section);}
  if(item.resumption && status(item)==="Awaiting resumption")panel.append(titled("Resumption required",el("p",item.resumption.next_action)));
  if(item.stored_state && item.stored_state!==status(item))panel.append(fields([["Published backlog status",words(item.stored_state)],["Current dashboard status",status(item)]]));
  const currentFields=[["Last recorded activity",activityLabels[activity.state] || words(activity.state)],["Last recorded event",date(activity.last_event_at)]];
  if(activity.observation_at)currentFields.push(["Activity observed",date(activity.observation_at)]);
  if(evidence?.assigned_owner!=null)currentFields.push(["Assigned owner",text(evidence.assigned_owner)]);
  if(activity.agent!=null)currentFields.push(["Current agent",text(activity.agent)]);
  if(activity.started_at!=null)currentFields.push(["Current activity started",date(activity.started_at)]);
  if(activity.elapsed_seconds!=null)currentFields.push(["Current activity elapsed",duration(activity.elapsed_seconds)]);
  if(!runtimeAgent(item.item_id)&&(activity.last_event_at||activity.agent||activity.started_at||(evidence?.assigned_owner&&evidence.assigned_owner!=="Unowned")))panel.append(titled("Recorded activity",fields(currentFields)),evidenceDetails(activity.evidence,item.item_id));
  const last=evidence?.last_execution;
  if(last){const section=titled("Last execution",fields([["Agent / role",text(last.agent || last.role)],["Step",words(last.step || last.stage)],["Started",date(last.started_at || last.started_unix)],["Finished",date(last.finished_at || last.finished_unix)],["Duration",duration(last.elapsed_seconds ?? last.duration_seconds)]]));section.append(evidenceDetails(last.evidence_refs || last.evidence,item.item_id));panel.append(section);}
  const retry = fields([["Current attempt",number(attempts.current)],["Recorded initial attempt limit",number(attempts.maximum)],["Initial limit reached",attempts.exhausted == null ? "Unknown" : attempts.exhausted ? "Yes" : "No"],[attempts.external_events_label || "Coordinator action requests",number(attempts.out_of_workflow_events)]]);
  if ((attempts.exhausted && ["Blocked","Failed"].includes(status(item)))) retry.classList.add("attention"); if(known(attempts.current)||known(attempts.maximum)||attempts.out_of_workflow_events>0)panel.append(titled("Attempts and limits",retry));
  const blocker=evidence?.blocker || {}; if(!runtimeAgent(item.item_id) && !["Blocked","Completed"].includes(item.stored_state) && (blocker.reason || blocker.next_action) && !(context && ["Ready","Abandoned"].includes(status(item)))) {const section=titled("Blocker & next action", fields([["Reason",blocker.reason || "No blocker reason recorded"],["Owner",text(blocker.owner)],["Next action",text(blocker.next_action)],["Waiting since",date(blocker.since)]]));if(blocker.recovery_item_id){section.append(el("p","Recovery work item","legend"),itemLink(blocker.recovery_item_id));}section.append(evidenceDetails(blocker.evidence_refs,item.item_id));panel.append(section);}
  const verification=el("div",null,"verification-grid"); for(const [key,label] of [["tests","Tests"],["review","Review"],["approval","Approval"],["delivery","Delivered"],["installation","Installed"]]) {const value=evidence?.verification?.[key];if(!value||value==="unknown")continue;const step=el("div"); step.append(el("small",label),badge(value)); verification.append(step);} if(verification.childNodes.length){panel.append(titled("Recorded verification & delivery",verification));panel.append(el("p","Only recorded results are shown; other checks are unconfirmed.","legend"));}
  const approval=evidence?.approval;
  if(approval && (approval.candidate_sha || approval.action || approval.recorded_at || approval.checkpoint_at || approval.evidence_refs?.length)){const entries=[["Status",words(approval.status)]];if(approval.candidate_sha)entries.push(["Exact candidate",approval.candidate_sha]);entries.push(["Approver",approval.approver || "Not recorded"]);if(approval.action)entries.push(["Required action",approval.action]);for(const [key,label] of [["requested_at","Requested"],["recorded_at","Recorded"],["checkpoint_at","Checkpoint observed"]])if(approval[key])entries.push([label,date(approval[key])]);if(approval.disposition)entries.push(["Recorded decision",words(approval.disposition)]);const section=titled(approval.scope==="historical"?"Historical approval record":"Approval record",fields(entries));section.append(evidenceDetails(approval.evidence_refs,item.item_id));panel.append(section);}

  if(rows.length){const metrics=el("div",null,"mini-metrics");for(const [key,label]of [["input_tokens","Measured input"],["output_tokens","Measured output"]])if(known(sum(rows,key)))metrics.append(metric(label,sum(rows,key)));metrics.append(metric("Matching workflow records",rows.length));panel.append(metrics);}const measuredStages=(evidence?.usage?.stages||[]).filter(stage=>[stage.input_tokens,stage.output_tokens,stage.total_tokens,stage.elapsed_seconds].some(known));if(measuredStages.length)panel.append(titled("Recorded usage by stage",stageTable(measuredStages)),el("p",`Totals include only recorded measurements.${measuredStages.some(stage=>known(stage.elapsed_seconds))?" Parallel durations may overlap.":""}`,"legend"));
  renderMeasurementCoverage(item,rows,panel);
  renderSourceHistory(item,panel);
  if (evidence?.dependencies?.length) {const deps=el("div"); for(const dep of evidence.dependencies){const dependency=(snapshot.items||[]).find(row=>row.item_id===dep.item_id),row=el("p");row.append(itemLink(dep.item_id),el("span",` · ${dependency?status(dependency):words(dep.state)}${dependency?"":" (last recorded)"}`,"muted"));deps.append(row);} panel.append(titled("Dependencies",deps));}
  panel.append(titled("Execution and status history",timeline((evidence?.timeline || []).map(event=>({...event,item_id:item.item_id})),`item:${item.item_id}`)));
}
function renderFlow() {
  const flow=snapshot.flow || {}, key=$("#window").value, window=flow.windows?.[key], mode=$("#completed-mode").value;
  const runningUnknown=runtime?.available && !runtimeHealthy() && runtime.status!=="Stopped";
  const items=snapshot.items || [], counts=new Map();for(const item of items)counts.set(displayStatus(item),(counts.get(displayStatus(item))||0)+1);
  const cards=$("#status-cards");cards.replaceChildren();
  for(const state of ["Running","Ready","User Action Required","Blocked","Completed"]){const card=el("article",null,`status-card ${state.toLowerCase().replaceAll(" ","")}`);card.append(el("p",state==="User Action Required"?"Needs your action":state),el("strong",number(counts.get(state)||0)));cards.append(card);}
  const charts=$("#charts"); charts.replaceChildren();
  for(const state of ["Running","Ready","Blocked","Completed"]){
    charts.append(stockChart(state,window?.bins || [],window,state==="Completed"&&mode==="period"));
  }
  const reasons=window?.coverage?.reasons || [], note=$("#flow-note"); note.textContent=window ? `Last ${{"1h":"1 hour","6h":"6 hours","24h":"24 hours"}[key]} · ${number(window.bin_minutes)}-minute intervals · ${date(window.start)} – ${date(window.end)}${reasons.length ? ` · ${reasons.map(reason => ({incomplete_or_ambiguous_history:"Some earlier statuses are missing or conflicting",missing_provider_history:"No status history is available",history_truncated:"Earlier history was omitted"}[reason] || words(reason))).join("; ")}` : ""}` : "Status history unavailable.";
  const flows=$("#period-flows"); flows.replaceChildren(metric("Items recorded Completed in period",window?.completed_unique),metric("Reopenings in this period",window?.reopenings));
  if(flow.current?.unknown_count>0)flows.append(el("p",`${number(flow.current.unknown_count)} items have an unknown status.`,"notice"));flows.append(el("p","Charts show published backlog history; cards show persisted work-item status. Completed during period counts entries into Completed, not net change: the chart counts each interval and the card counts each item once across the selected window. Reopenings are separate; Completed is not proof of delivery.","legend"));
}
function stockChart(state,bins,window,period=false,harness=false) {
  const card=el("article",null,`stock-chart ${state.toLowerCase()}`); card.append(el("h3",period?"Completed during each interval":state==="Ready"?"Ready (including dependency waits)":state==="Running"?(harness?"Running (harness activity)":"Running (published backlog)"):state));
  const valueFor=bin=>period?bin.completed_unique:bin.counts?.[state],values=bins.map(valueFor), valid=values.filter(known);
  if (!valid.length) {card.append(empty("History unavailable")); return card;}
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg"); svg.setAttribute("viewBox","0 0 300 104"); svg.setAttribute("role","img"); svg.setAttribute("aria-label",`${state} items over time. ${valid.length} of ${bins.length} points available. Expand values for exact counts.`);
  const max=Math.max(1,...valid), start=timestamp(window?.start), end=timestamp(window?.end), x=i=>{const at=timestamp(bins[i].end);return start!=null && end>start && at!=null?8+Math.max(0,Math.min(1,(at-start)/(end-start)))*284:8+(bins.length<2?140:i/(bins.length-1)*284);}, y=value=>92-value/max*76;
  const baseline=document.createElementNS(svg.namespaceURI,"path"); baseline.setAttribute("d","M8 92H292"); baseline.setAttribute("class","chart-baseline"); svg.append(baseline);
  let path=""; values.forEach((value,index)=>{if(!known(value)) {path+=" "; return;} const previous=index>0 && known(values[index-1]); path+=`${previous ? "L" : "M"}${x(index)},${y(value)} `; const dot=document.createElementNS(svg.namespaceURI,"circle");dot.setAttribute("cx",x(index));dot.setAttribute("cy",y(value));dot.setAttribute("r","2.5");const title=document.createElementNS(svg.namespaceURI,"title");title.textContent=`${bins[index].end}: ${number(value)}`;dot.append(title);svg.append(dot);});
  const line=document.createElementNS(svg.namespaceURI,"path");line.setAttribute("d",path);line.setAttribute("class","chart-line");svg.append(line);card.append(svg);const axis=el("div",null,"chart-axis");for(const value of [window?.start,window?.end]){const parsed=timestamp(value);axis.append(el("span",parsed==null?"Unknown":new Date(parsed).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})));}card.append(axis,el("p",`0–${number(max)} items · ${bins.length-valid.length} missing points`,"legend"));
  const details=el("details");details.dataset.preserveKey=`chart:${state}:${period?"period":"total"}`;details.append(el("summary","Exact values (UTC)"));const list=el("ol",null,"chart-values");bins.forEach(bin=>list.append(el("li",`${bin.end}: ${number(valueFor(bin))}`)));details.append(list);card.append(details);return card;
}
const queueView={sort:"dispatch",search:"",selected:null};
function queueItem(id) {return (snapshot.items||[]).find(item=>item.item_id===id);}
function queueItemButton(id) {const button=el("button",queueItem(id)?itemTitle(queueItem(id)):id,"queue-link");button.addEventListener("click",()=>openQueueItem(id));return button;}
function openQueueItem(id) {
  if(!queueItem(id))return;
  queueView.selected=id;$("#queue-detail-shell").hidden=false;renderDetail($("#queue-detail"),id);
  for(const row of document.querySelectorAll("[data-queue-item]"))row.classList.toggle("selected",row.dataset.queueItem===id);
}
function orderedQueueRows(rows,mode) {
  const value=(row,key)=>row[key]??queueItem(row.item_id)?.[key],compare=(a,b)=>String(a.item_id).localeCompare(String(b.item_id),"en");
  return [...rows].sort((a,b)=>{if(mode==="dispatch"){const x=a.position,y=b.position;return known(x)&&known(y)?x-y||compare(a,b):known(x)?-1:known(y)?1:compare(a,b);}if(mode==="priority"){const x=value(a,"priority_rank"),y=value(b,"priority_rank");return known(x)&&known(y)?x-y||compare(a,b):known(x)?-1:known(y)?1:compare(a,b);}const key=mode.startsWith("created")?"created_at":"updated_at",x=timestamp(value(a,key)),y=timestamp(value(b,key));return x==null?(y==null?compare(a,b):1):y==null?-1:(mode.endsWith("asc")?x-y:y-x)||compare(a,b);});
}
function queueMatches(row) {return `${itemTitle(queueItem(row.item_id)||row)} ${row.item_id}`.toLowerCase().includes(queueView.search.toLowerCase());}
function queueTable(headings) {const wrap=el("div",null,"table-scroll queue-table-scroll"),table=el("table",null,"queue-table"),head=el("thead"),header=el("tr"),body=el("tbody");for(const label of headings)header.append(el("th",label));head.append(header);table.append(head,body);wrap.append(table);return {wrap,body};}
function waitingSummary(row) {
  const metadata=new Set(["The coordinator has not approved scheduling this version of the item","Resource scope is unknown","Attempt allowance is unknown","Ordinary dispatch mode is unavailable"]);
  const preparation=new Set(["The coordinator must confirm the current item version, required resources, and allowed attempts","The coordinator must confirm the scheduling mode and decide whether recovery is still needed"]);
  const substantive=String(row.reason||"").split(";").map(part=>part.trim()).filter(part=>part&&!metadata.has(part));
  const actions=String(row.next_action||"").split(";").map(part=>part.trim()).filter(part=>part&&!preparation.has(part));
  return {reason:substantive.length?substantive.join("; "):row.reason?"Scheduling details not yet recorded":"No waiting reason recorded",next_action:substantive.length?(actions.join("; ")||"Coordinator must prepare this item for scheduling"):row.reason?"Coordinator must prepare this item for scheduling":row.next_action||"No next action recorded"};
}
function renderHarnessQueue() {
  const panel=$("#queue");panel.replaceChildren();
  const summary=el("section",null,"panel report");
  summary.append(el("h3","Current execution"));
  const healthy=runtimeHealthy();
  summary.append(el("p",!runtimeConnected?"Live connection lost; execution status is unconfirmed.":runtime?.status==="Stopped"?"Harness stopped.":runtime?.status==="Paused"?"New assignments paused; existing agents may finish.":healthy?"Harness is monitoring work.":"Execution status is unconfirmed until a current heartbeat arrives."));
  const agents=runtime?.agents||[];
  for(const agent of agents){const row=el("div",null,"queue-row");row.append(el("strong",`${agent.role} · ${healthy?"active":"last observed"}`));if(agent.item)row.append(itemLink(agent.item));summary.append(row);}
  if(!agents.length&&healthy)summary.append(el("p","No agents were running at the last status update."));
  panel.append(summary);
  const ready=el("section",null,"panel report");ready.append(el("h3","Ready for selection"),el("p","The scheduling agent checks dependencies and previous attempts before choosing work. The next assignments have not been selected.","legend"));
  const candidates=(snapshot.items||[]).filter(item=>status(item)==="Ready");
  for(const item of candidates)ready.append(itemLink(item.item_id),el("br"));
  if(!candidates.length)ready.append(el("p","No backlog items currently recorded Ready."));panel.append(ready);
  const resumptions=(snapshot.items||[]).filter(item=>status(item)==="Awaiting resumption");
  if(resumptions.length){const section=el("section",null,"panel report");section.append(el("h3",`Awaiting resumption (${resumptions.length})`),el("p","These items have unfinished work. The coordinator must decide how to resume it."));
    for(const item of resumptions){const row=el("article",null,"queue-row");row.append(itemLink(item.item_id),el("p",item.resumption.next_action));section.append(row);}panel.append(section);}
  const waiting=el("section",null,"panel report");waiting.append(el("h3","Waiting for action or dependencies"));
  for(const item of snapshot.items||[]){if(!["Blocked","Holding","User Action Required","Awaiting integration","Execution failed"].includes(status(item)))continue;
    const evidence=itemEvidence(item.item_id)||{},row=el("div",null,"queue-row");row.append(itemLink(item.item_id),badge(status(item)));
    const reason=({"Awaiting integration":"Development succeeded; integration has not yet been published.","Execution failed":"The last development attempt failed. Read its result before retrying."})[status(item)]||decisionFor(item)?.question||evidence.blocker?.reason;
    if(reason){const detail=el("details");detail.append(el("summary","Reason and next action"),el("p",reason));if(evidence.blocker?.next_action&&evidence.blocker.next_action!==reason)detail.append(el("p",evidence.blocker.next_action));row.append(detail);}
    else row.append(el("p","Open the item to inspect its recorded dependencies and decision history."));waiting.append(row);
  }panel.append(waiting);$("#queue-detail-shell").hidden=true;
}
function renderQueue() {
  if(runtime?.available || snapshot.transparency?.queue?.producer==="agentic-harness"){renderHarnessQueue();return;}
  const queue=snapshot.transparency?.queue||{},panel=$("#queue"),oldScroll=panel.querySelector?.(".queue-order-scroll")?.scrollTop||0;panel.replaceChildren();
  const prioritySortable=(snapshot.items||[]).some(item=>known(item.priority_rank))||(queue.dispatch_order||[]).some(row=>known(row.priority_rank));if(queueView.sort==="priority"&&!prioritySortable)queueView.sort="dispatch";
  const paused=queue.paused,available=queue.order_available===true && Array.isArray(queue.dispatch_order),slots=queue.slots||{},summary=el("section",null,"panel report queue-summary"),refreshButton=el("button","Refresh queue");
  refreshButton.id="queue-refresh";refreshButton.disabled=refreshing;refreshButton.addEventListener("click",refresh);
  const executionMode=({SOLO:"Serial",MULTITASK:"Parallel"})[queue.scheduling_mode]||"Unknown";
  summary.append(fields([["Execution mode",executionMode],["Dispatching",paused===true?"Paused":paused===false?"Active":"Unknown"],["Execution slots",`${number(slots.occupied)} of ${number(slots.limit)} occupied`],...(queue.calculated_at?[["Calculated",date(queue.calculated_at)]]:[]),...(paused===true&&queue.pause_reason?[["Pause reason",queue.pause_reason]]:[])]),refreshButton);
  if(executionMode!=="Unknown")summary.append(el("p",executionMode==="Serial"?"Run one item at a time. When it finishes or is set aside as blocked, dispatch the next eligible item.":"Dispatch one item per operation to parallel threads within the configured capacity.","legend"));
  if(paused===true)summary.append(el("p","No new items start while dispatch is paused. Already-running work may continue.","legend"));
  if(Number.isInteger(queue.invocation_limit)&&queue.invocation_limit>0)summary.append(el("p",queue.invocation_limit===1?"One operation per dispatcher invocation":`Up to ${number(queue.invocation_limit)} operations per dispatcher invocation`,"legend"));if((queue.dispatch_order||[]).some(row=>row.action==="assess"))summary.append(el("p","Read-only assessments are Coordinator checks, not implementation attempts, and need no execution slot.","legend"));for(const issue of new Set(queue.planning_issues||[]))summary.append(el("p",issue,"notice"));panel.append(summary);
  const section=el("section",null,"panel report"),title=paused===true?"Planned order":"Dispatch order";section.append(el("h3",title));if(available&&(queue.result_id||queue.producer)){const source=el("details",null,"evidence-details");source.dataset.preserveKey="queue-scheduling-source";source.append(el("summary","Scheduling source"),fields([["Producer",text(queue.producer)],["Result",text(queue.result_id)],["Calculated",date(queue.calculated_at)]]));section.append(source);}
  const controls=el("div",null,"queue-controls"),searchLabel=el("label","Find item"),search=el("input"),sortLabel=el("label","Order"),sort=el("select");search.type="search";search.placeholder="Title or item ID";search.value=queueView.search;searchLabel.append(search);
  const modes=[["dispatch",title],...(prioritySortable?[["priority","Priority"]]:[]),["created-desc","Newest created"],["created-asc","Oldest created"],["updated-desc","Recently updated"],["updated-asc","Least recently updated"]];for(const [key,label]of modes)sort.append(new Option(label,key));sort.value=queueView.sort;sortLabel.append(sort);controls.append(searchLabel,sortLabel);section.append(controls);
  const label=el("p",null,"legend"),content=el("div");section.append(label,content);panel.append(section);
  function drawUnranked() {if(queue.eligible_unranked?.length){content.append(el("h4","Awaiting scheduling"));const {wrap,body}=queueTable(["Item","Created","Updated"]);for(const entry of orderedQueueRows(queue.eligible_unranked.map(id=>({item_id:id,priority_rank:queueItem(id)?.priority_rank})),queueView.sort)){const id=entry.item_id,item=queueItem(id);if(!item || !`${itemTitle(item)} ${id}`.toLowerCase().includes(queueView.search.toLowerCase()))continue;const row=el("tr"),cell=el("td");cell.append(queueItemButton(id));if(item.priority!=null&&item.priority!==""&&String(item.priority).toLowerCase()!=="unknown")cell.append(badge(`Priority: ${item.priority}`));row.append(cell,el("td",date(item.created_at)),el("td",date(item.updated_at)));body.append(row);}content.append(wrap);}}
  function drawOrder() {
    label.textContent=queueView.sort==="dispatch"?(available?(paused===true?"Planned positions while dispatch is paused.":"Positions from the scheduler."):queue.eligible_unranked?.length?"Unranked items awaiting a scheduler result.":""):`Sorted by ${modes.find(([key])=>key===queueView.sort)?.[1].toLowerCase()}. ${available?"Dispatch positions are unchanged.":"No dispatch positions are available."}`;
    label.hidden=!label.textContent;content.replaceChildren();if(!available){content.append(empty("Dispatch order unavailable"));if(queue.order_unavailable_reason){const reason=queue.order_unavailable_reason.replace(/^Dispatch order unavailable:?\s*/i,"");if(reason)content.append(el("p",reason,"notice"));}drawUnranked();return;}
    const rows=orderedQueueRows(queue.dispatch_order,queueView.sort).filter(row=>`${itemTitle(queueItem(row.item_id)||row)} ${row.item_id}`.toLowerCase().includes(queueView.search.toLowerCase())),{wrap,body}=queueTable(["Position","Item","Next operation","Why / next batch","Created","Updated"]);wrap.classList.add("queue-order-scroll");
    if(!rows.length){content.append(empty(queue.dispatch_order.length?"No queued items match this filter.":"No ranked items."));drawUnranked();return;}
    for(const row of rows){const item=queueItem(row.item_id)||row,tr=el("tr",null,`${row.next_batch===true?"next-batch ":""}${queueView.selected===row.item_id?"selected":""}`);tr.dataset.queueItem=row.item_id;tr.addEventListener("click",event=>{if(!event?.target?.closest?.("button"))openQueueItem(row.item_id);});const itemCell=el("td"),operation=el("td"),why=el("td");itemCell.append(queueItemButton(row.item_id));const priority=row.priority??item.priority;if(priority!=null&&priority!==""&&String(priority).toLowerCase()!=="unknown")itemCell.append(badge(`Priority: ${priority}`));operation.append(el("strong",({assess:"Read-only assessment",resume:"Resume existing work",new:"New implementation"})[row.action]||"Not recorded"));if(row.remaining_gate)operation.append(el("p",`Next step: ${row.remaining_gate}`));if(row.execution_id){const execution=el("details",null,"evidence-details");execution.append(el("summary","Execution identity"),el("p",row.execution_id));operation.append(execution);}why.append(el("p",row.why||"No scheduling explanation recorded"));if(row.next_batch!==true&&row.batch_reason&&row.batch_reason!=="Invocation limit reached"&&!(row.resource_conflicts||[]).includes(row.batch_reason))why.append(el("p",row.batch_reason,"muted"));for(const conflict of row.resource_conflicts||[])why.append(el("p",`Resource conflict: ${text(conflict)}`,"queue-conflict"));tr.append(el("td",`${row.next_batch===true?"Next batch · ":""}${known(row.position)?number(row.position):"Unknown"}`),itemCell,operation,why,el("td",date(row.created_at??item.created_at)),el("td",date(row.updated_at??item.updated_at)));body.append(tr);}content.append(wrap);wrap.scrollTop=oldScroll;drawUnranked();
  }
  search.addEventListener("input",()=>{queueView.search=search.value;drawOrder();drawWaiting();drawRunning();});sort.addEventListener("change",()=>{queueView.sort=sort.value;drawOrder();drawWaiting();drawRunning();});drawOrder();
  const waiting=el("section",null,"panel report");panel.append(waiting);function drawWaiting(){waiting.replaceChildren();waiting.append(el("h3","Waiting"));if(!Array.isArray(queue.waiting))waiting.append(empty("Waiting details unavailable."));else if(!queue.waiting.filter(queueMatches).length)waiting.append(empty(queue.waiting.length?"No waiting items match this filter.":"No waiting items."));else{const {wrap,body}=queueTable(["Item","Reason","Next action"]);for(const row of orderedQueueRows(queue.waiting.filter(queueMatches),queueView.sort)){const tr=el("tr"),item=el("td"),reason=el("td"),brief=waitingSummary(row),checks=el("details",null,"evidence-details");checks.dataset.preserveKey=`queue-checks:${row.item_id}`;checks.append(el("summary","Scheduling checks"),fields([["Full reason",row.reason||"Not recorded"],["Full next action",row.next_action||"Not recorded"]]));item.append(queueItemButton(row.item_id));reason.append(el("p",brief.reason),checks);tr.append(item,reason,el("td",brief.next_action));body.append(tr);}waiting.append(wrap);}
}drawWaiting();
  const running=el("section",null,"panel report");panel.append(running);function drawRunning(){running.replaceChildren();running.append(el("h3","Current work"));if(!Array.isArray(queue.running))running.append(empty("Running item evidence unavailable."));else if(!queue.running.filter(queueMatches).length)running.append(empty(queue.running.length?"No running items match this filter.":queue.current_work_complete===true?"No items marked Starting or Running and no work reservations recorded.":"No items marked Starting or Running. Work reservations: Unknown."));else for(const row of orderedQueueRows(queue.running.filter(queueMatches),queueView.sort)){const line=el("div",null,"queue-row");line.append(queueItemButton(row.item_id),el("p",row.reason||"Work status unavailable","muted"));if(row.current_work)line.append(el("p",row.current_work));if(row.next_action)line.append(el("p",`Next action: ${row.next_action}`));running.append(line);}if(queue.running?.length)running.append(el("p","These records show assignments; they do not confirm that workers are currently running.","muted"));
  const reservations=el("details",null,"evidence-details");reservations.dataset.preserveKey="queue-reservations";reservations.append(el("summary",`Resource reservations${Array.isArray(queue.resources)?` (${queue.resources.length})`:""}`),el("p",`Checked ${date(queue.resource_observed_at)}`,"muted"));running.append(reservations);if(queue.resource_status==="not_applicable")reservations.append(el("p","Resource reservations are not used during serial recovery."));else if(queue.resource_status!=="available")reservations.append(empty("Resource reservations unavailable."));else if(!queue.resources?.length)reservations.append(empty("No resource reservations recorded."));else for(const reservation of queue.resources){const row=el("div",null,"queue-row");row.append(fields([["Resource",Array.isArray(reservation.resources)?reservation.resources.join(", "):"Unknown"],["Owner",text(reservation.agent)],["Task",text(reservation.task)]]));reservations.append(row);}reservations.append(el("p","Reservations show ownership. They do not establish running workers or occupied execution slots.","legend"));
}drawRunning();
  if(queueView.selected&&queueItem(queueView.selected))openQueueItem(queueView.selected);else{$("#queue-detail-shell").hidden=true;queueView.selected=null;}
}
function copyControl(label, value) {
  const button=el("button",null,"copy-icon");button.type="button";
  button.setAttribute("aria-label",label);button.title=label;
  const icon=document.createElementNS("http://www.w3.org/2000/svg","svg");
  icon.setAttribute("viewBox","0 0 24 24");icon.setAttribute("width","18");icon.setAttribute("height","18");icon.setAttribute("aria-hidden","true");
  const path=document.createElementNS(icon.namespaceURI,"path");path.setAttribute("d","M8 8h12v12H8z M16 8V4H4v12h4");path.setAttribute("fill","none");path.setAttribute("stroke","currentColor");path.setAttribute("stroke-width","1.8");icon.append(path);button.append(icon);
  button.addEventListener("click",async()=>{try{await navigator.clipboard.writeText(value());button.title="Copied";}catch{button.title="Copy failed — select the text and use your browser’s Copy command";}});
  return button;
}
function actionText(value) {return String(value).replace(/\*\*(.*?)\*\*/g,"$1").replace(/`([^`]+)`/g,"$1");}
const decisionJobs=new Map(), decisionDrafts=new Map(), decisionChoices=new Map();
let decisionFormId=0;
const decisionPolls=new Set();
function renderDecisionViews(){if(hasSelectedText()){selectionRefreshPending=true;return;}renderActions();renderDetail();if(queueView.selected)renderDetail($("#queue-detail"),queueView.selected);}
async function submitDecision(item, binding, kind, answer=null) {
  if(kind==="cancel"&&!window.confirm(`Cancel the work item “${itemTitle(item)}”? Its existing work and history will be preserved.`))return;
  decisionJobs.set(item.item_id,{status:"submitted",detail:"Submitting your decision…"});renderDecisionViews();
  try {
    const operationId = crypto.randomUUID().replaceAll("-", "");
    const csrf = snapshot.decisions.csrf;
    const body = JSON.stringify({binding, kind, answer});
    const post = async token => {
      const response = await fetch("/api/decisions", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Decision-Token": token, "X-Submission-Operation": operationId},
        body
      });
      return {ok: response.ok, status: response.status, result: await response.json()};
    };
    let reply;
    try {
      reply = await post(csrf);
    } catch {
      reply = await post(csrf);
    }
    if (reply.status === 403) {
      const response = await fetch("/api/snapshot", {cache: "no-store"});
      const fresh = response.ok ? (await response.json()).decisions?.csrf : null;
      if (typeof fresh === "string" && fresh !== csrf) reply = await post(fresh);
    }
    const {ok, result} = reply;
    if (!ok) throw new Error(result.error || "Decision submission failed");
    decisionJobs.set(item.item_id,result);renderDecisionViews();
    if(result.status==="submitted")pollDecision(item.item_id,result.job);
    else if(result.persisted===true)refresh();
  }catch(error){decisionJobs.set(item.item_id,{status:"unknown",detail:`No confirmed update: ${error.message}. Check the item before submitting again.`});renderDecisionViews();}
}
async function retrySavedDecision(item, saved) {
  decisionJobs.set(item.item_id,{...saved,status:"submitted",detail:"Retrying saved answer…"});renderDecisionViews();
  try {
    const response=await fetch("/api/decisions",{method:"POST",headers:{"Content-Type":"application/json","X-Decision-Token":snapshot.decisions.csrf},body:JSON.stringify({retry_job:saved.job})});
    const result=await response.json();if(!response.ok)throw new Error(result.error||"Retry failed");
    decisionJobs.set(item.item_id,result);renderDecisionViews();
    if(result.status==="submitted")pollDecision(item.item_id,result.job);else if(result.persisted===true)refresh();
  }catch(error){decisionJobs.set(item.item_id,{...saved,detail:`Retry could not be confirmed: ${error.message}`});renderDecisionViews();}
}
async function pollDecision(id,job) {
  decisionPolls.add(job);
  try {
    const response=await fetch(`/api/decisions/${job}`,{cache:"no-store"});
    if(!response.ok)throw new Error("Result unavailable");
    const result=await response.json();const changed=JSON.stringify(decisionJobs.get(id))!==JSON.stringify(result);decisionJobs.set(id,result);if(changed)renderDecisionViews();
    if(result.status==="submitted")setTimeout(()=>pollDecision(id,job),2000);
    else if(result.persisted===true)refresh();
  }catch(error){decisionJobs.set(id,{status:"unknown",detail:"The result could not be confirmed. Check the work-item record before trying again."});renderDecisionViews();}
}
function decisionControls(item,card) {
  card.classList.add("decision-form");
  card.append(copyControl("Copy question",()=>actionText(decisionFor(item)?.question||"")));
  const formId=++decisionFormId;
  const observed=snapshot.decisions?.bindings?.[item.item_id],binding=observed?.question===decisionFor(item)?.question?observed.token:null,result=decisionJobs.get(item.item_id);
  if(result){const message=el("p",`${result.status==="already_resolved"?"Previously resolved":result.persisted===true?"Decision recorded":result.status==="submitted"?"Processing decision":result.status==="rejected"?"Decision not applied":"Result unconfirmed"}: ${result.detail||""}`,result.persisted===true?"decision-success":"notice");message.setAttribute("role","status");card.append(message);if(result.status==="unknown"&&result.job){const retry=el("button","Retry saved answer");retry.type="button";retry.addEventListener("click",()=>retrySavedDecision(item,result));card.append(retry);}if(result.status!=="rejected")return;}
  if(!binding)return;
  const decision=decisionFor(item),options=decision?.options||[];
  const binary=!options.length&&!/\b(which|should|what)\b|can you enable/i.test(decision.question);
  const choices=el("fieldset"),legend=el("legend","Your decision");choices.append(legend);
  const entries=[...(binary?[["allow","Allow request"]]:options.map(option=>[option,actionText(option)])),["answer","Write an answer"],["cancel","Cancel item"]];
  const label=el("label","Your answer"),answer=el("textarea");answer.rows=3;answer.maxLength=8000;answer.value=decisionDrafts.get(item.item_id)||"";answer.addEventListener("input",()=>decisionDrafts.set(item.item_id,answer.value));label.append(answer);
  const initial=decisionChoices.get(item.item_id)||(!binary&&!options.length?"answer":null);
  label.hidden=initial!=="answer";
  for(const [value,title] of entries){const choice=el("label",null,"decision-option"),radio=el("input");radio.type="radio";radio.name=`decision-${binding}-${formId}`;radio.value=value;radio.checked=initial===value;radio.addEventListener("change",()=>{decisionChoices.set(item.item_id,value);label.hidden=value!=="answer";});choice.append(radio,el("span",title));choices.append(choice);}
  const submit=el("button","Submit decision"),feedback=el("p",null,"legend");feedback.setAttribute("role","status");
  submit.addEventListener("click",()=>{const choice=decisionChoices.get(item.item_id)||initial;if(!choice){feedback.textContent="Choose your decision first.";return;}if(choice==="answer"&&!answer.value.trim()){feedback.textContent="Enter your answer first.";answer.focus();return;}submitDecision(item,binding,["allow","cancel"].includes(choice)?choice:"answer",choice==="answer"?answer.value:["allow","cancel"].includes(choice)?null:choice);});
  card.append(choices,label,submit,feedback);

}
function renderActions() {
  for(const result of snapshot.decisions?.jobs||[]){if(!decisionJobs.has(result.item_id))decisionJobs.set(result.item_id,result);if(result.status==="submitted"&&!decisionPolls.has(result.job))pollDecision(result.item_id,result.job);}
  const enabled=snapshot.decisions?.enabled;
  $(".readonly").textContent=enabled?"Local · Decisions enabled":"Read only · Local";
  $("footer span:last-child").textContent=enabled?"Decisions through harness":"Read only";
}

const coverageMessages={
  missing_effect_ledger:"A configured workflow log is unavailable, so its results cannot be checked.",
  unattributed_effect_ledger:"A workflow record cannot be matched to this repository; it is excluded from item conclusions.",
  unsafe_effect_ledger:"A workflow record failed the location safety check and was not read. Check the configured evidence location.",
  unreadable_effect_ledger:"A workflow record could not be read. Check that the configured record is accessible and intact.",
  invalid_effect_record:"A workflow entry has invalid data and was excluded. Inspect its source record before relying on the outcome.",
  invalid_operational_observation:"An activity declaration is invalid and was ignored. The coordinator must provide a valid declaration.",
  conflicting_operational_observation:"Activity declarations conflict. The coordinator must reconcile them before the current activity can be confirmed.",
  invalid_or_stale_operational_observation:"An activity declaration no longer matches the work item. The coordinator must check and update it.",
  operational_observation_revalidation_required:"Work-item evidence changed after the activity declaration. The coordinator must confirm that the declared activity still applies.",
  missing_item_execution:"No execution record could be matched to this item. Its tests, review and delivery cannot be established from execution evidence.",
  unbound_current_run:"The current execution cannot be matched to this work-item record. Check the execution and item identities.",
  unverified_delivery:"Delivery evidence does not establish matching candidate, review and test results. Inspect the linked delivery record.",
  ordinal_turn_identity:"Turn usage is matched by sequence because a stable turn identifier was not recorded. Inspect the execution before comparing individual turns.",
  unattributed_execution:"This execution cannot be assigned to a work item. Its usage is included only in the all-evidence totals.",
  missing_ledger:"An execution log is unavailable, so its workflow results cannot be checked.",
  missing_session:"The session identifier is missing. Session-level usage cannot be reconciled for this execution.",
  ambiguous_resumed_turn_identity:"A resumed turn cannot be uniquely matched to its usage. Turn-level accounting is uncertain.",
  no_measured_turns:"No turn usage measurements were recorded. Token usage is unknown, not zero.",
  partial_usage:"Only some usage measurements are available. Displayed sums are partial.",
  provider_archive_debt:"Some work-item archive evidence is incomplete. Check the affected item's history before treating its recorded status as verified delivery.",
  historical_archive_debt:"Some archived historical evidence is incomplete. Earlier outcomes may not be verifiable from this snapshot.",
  history_truncated:"Older history was omitted from this snapshot. Events and charts cover only the retained evidence window."
};
function coverageGroups() {
  const groups=new Map(),add=(issue,context,count=true)=>{const code=typeof issue==="string"?issue:issue.code, message=typeof issue==="string"?(coverageMessages[issue]||words(issue)):issue.message||coverageMessages[code]||issue.detail||text(issue),key=code||message;let group=groups.get(key);if(!group){group={message,count:0,items:new Set(),refs:new Map()};groups.set(key,group);}if(count)group.count++;const id=issue.item_id||context?.item_id;if(id)group.items.add(id);for(const affected of issue.affected_items||[])group.items.add(typeof affected==="string"?affected:affected.item_id);if(issue.action)group.action=issue.action;for(const ref of issue.evidence_refs||context?.evidence_refs||[])group.refs.set(`${id||""}:${ref}`,{ref,id});};
  for(const issue of [...(snapshot.coverage?.issues||[]),...(snapshot.transparency?.freshness?.coverage_issues||[]),...(snapshot.dashboard_notices||[])])add(issue);
  for(const item of transparentItems())for(const issue of item.coverage_issues||[])add(issue,item);
  for(const execution of snapshot.executions||[])for(const issue of execution.coverage_issues||[])add(issue,{item_id:execution.item_id,evidence_refs:execution.evidence_refs||(execution.evidence_ref?[execution.evidence_ref]:[])},false);
  return [...groups.values()];
}
let usageGrouping="item";
function usageTable(headings, rows) {const wrap=el("div",null,"table-scroll"),table=el("table"),head=el("thead"),heading=el("tr");for(const label of headings)heading.append(el("th",label));head.append(heading);table.append(head);const body=el("tbody");for(const values of rows){const row=el("tr");for(const value of values){const cell=el("td");cell.append(value instanceof Node?value:document.createTextNode(text(value)));row.append(cell);}body.append(row);}table.append(body);wrap.append(table);return wrap;}
function usageMetric(label,value,note){const card=el("article");card.append(el("p",label),el("strong",value),el("small",note));return card;}
function usageRecordsDetail(group,records){
  const details=el("details",null,"usage-drilldown"),selected=records.filter(row=>(group.record_ids||[]).includes(row.record_id));details.dataset.preserveKey=`usage:${usageGrouping}:${group.key}`;details.append(el("summary",group.key));
  const optional=[
    ["Model",selected.some(row=>row.model),row=>row.model],
    ["Completed",selected.some(row=>known(row.completed_unix)),row=>date(row.completed_unix)],
    ["Model execution",selected.some(row=>row.execution_outcome&&!['unknown','pending'].includes(row.execution_outcome)),row=>words(row.execution_outcome)],
    ["Recorded stage result",selected.some(row=>row.attempt_outcome&&row.attempt_outcome!=="unknown"),row=>words(row.attempt_outcome)],
    ["Delivery",selected.some(row=>row.delivery&&row.delivery!=="unknown"),row=>words(row.delivery)],
  ];
  const available=optional.filter(column=>column[1]),headings=["Contribution",...available.map(column=>column[0]),"Input","Output"];
  const rows=selected.map(row=>{const identity=el("div"),parts=[words(row.stage),words(row.measurement_status)];if(row.attempt!=null)parts.unshift(`Attempt ${row.attempt}`);if(row.item_id)identity.append(itemLink(row.item_id));identity.append(el("p",parts.join(" · "),"detail-id"));if(row.evidence_ref)identity.append(evidenceDetails([row.evidence_ref],row.item_id||null));return [identity,...available.map(column=>column[2](row)),number(row.usage?.input_tokens),number(row.usage?.output_tokens)];});
  details.append(usageTable(headings,rows));const unavailable=optional.filter(column=>!column[1]).map(column=>column[0]);if(unavailable.length)details.append(el("p",`${unavailable.join(", ")} ${unavailable.length===1?"is":"are"} not recorded for these records.`,"legend"));return details;
}
function attemptRecordsDetail(group){const details=el("details",null,"usage-drilldown");details.dataset.preserveKey=`attempts:${group.label}`;details.append(el("summary",`Inspect ${group.records.length} contributing ${group.records.length===1?"turn":"turns"}`));details.append(usageTable(["Work item","Stage","Input","Output","Evidence"],group.records.map(row=>[row.item_id?itemLink(row.item_id):words(row.stage),words(row.stage),number(row.usage?.input_tokens),number(row.usage?.output_tokens),evidenceDetails([row.evidence_ref,...(row.delivery_evidence_refs||[])].filter(Boolean),row.item_id||null)])));return details;}
function renderUsage() {
  const usage=snapshot.usage,panel=$("#usage-details"),summary=$("#usage-summary");panel.replaceChildren();summary.replaceChildren();if(!usage){panel.append(empty("Usage data could not be loaded."));return;}
  $("#usage-repository").options[0].textContent=usage.repository||"Current repository";const key=$("#usage-period").value,window=usage.windows?.[key];if(!window){panel.append(empty("The selected usage period is unavailable."));return;}
  const period=window.period,coverage=window.coverage,percentage=known(coverage.percentage)?`${Math.round(coverage.percentage*100)}%`:"Unknown";
  $("#usage-period-note").textContent=`Completed turns from ${period.start?new Date(period.start).toISOString():"the earliest retained event"} through ${new Date(period.end).toISOString()} · UTC · includes both endpoints · ${number(window.records.length)} selected records`;
  summary.append(usageMetric("Measured input",number(window.totals.input_tokens),"Cached input is included"),usageMetric("Generated output",number(window.totals.output_tokens),"Reasoning output is included"),usageMetric("Known total",number(window.totals.total_tokens),"Recorded input and output tokens"),usageMetric("Executions with usage recorded",percentage,`${number(coverage.measured+coverage.recorded_zero)} with token counts / ${number(coverage.eligible)} model executions`));
  if(!coverage.complete_population)panel.append(el("p","We cannot calculate the percentage measured because some execution records are unavailable or unverified. See Data health for source problems.","notice"));
  if(window.unallocated_turns)panel.append(el("p",`${number(window.unallocated_turns)} turns have no precise completion time. To see them, select All retained history.`,"notice"));
  const retention=usage.retention||{};if(!retention.coverage_known)panel.append(el("p",`${retention.earliest_available?`Earliest retained model-usage event: ${date(retention.earliest_available)}. `:""}${retention.impact||"The retained-history start is unknown."}`,"notice"));
  const coverageSection=el("section",null,"panel report"),coverageMetrics=el("div",null,"mini-metrics");coverageSection.append(el("h3","Usage recording status"),el("p","Each model execution is counted once below. Tasks that did not call a model are excluded from the usage percentage.","legend"));for(const [key,label] of [["measured","Measured"],["recorded_zero","Recorded zero"],["partial","Partial"],["missing","Missing"],["ambiguous","Ambiguous"],["not_applicable","No model call"]])coverageMetrics.append(metric(label,coverage[key]));coverageSection.append(coverageMetrics);const coverageDetails=el("details",null,"coverage-issue");coverageDetails.append(el("summary",`Inspect ${number((coverage.details||[]).length)} execution records`),usageTable(["Item","Execution or task","State","Evidence"],(coverage.details||[]).map(row=>[row.item_id||"Not recorded",row.execution_id||row.stage||"Task without a model call",words(row.status),evidenceDetails(row.evidence_refs||[],row.item_id||null)])));coverageSection.append(coverageDetails);panel.append(coverageSection);
  const subsets=el("section",null,"panel report"),cached=window.subset_coverage?.cached_input||{},reasoning=window.subset_coverage?.reasoning_output||{};subsets.append(el("h3","Cached input and reasoning output"),el("p","Cached input and reasoning tokens are already included in the totals. Each percentage states whether it uses all relevant records or only those with measurements.","legend"));const subsetMetrics=el("div",null,"mini-metrics");subsetMetrics.append(metric("Cached input tokens",cached.amount),metric("Cached / measured input",known(cached.ratio)?`${(cached.ratio*100).toFixed(1)}% · ${words(cached.ratio_scope)}`:"Unknown"),metric("Records with cached-token counts",`${number(cached.measured_records)} / ${number(cached.eligible_records)} records`),metric("Reasoning tokens",reasoning.amount),metric("Reasoning / measured output",known(reasoning.ratio)?`${(reasoning.ratio*100).toFixed(1)}% · ${words(reasoning.ratio_scope)}`:"Unknown"),metric("Records with reasoning-token counts",`${number(reasoning.measured_records)} / ${number(reasoning.eligible_records)} records`));subsets.append(subsetMetrics);panel.append(subsets);
  const ranking=el("section",null,"panel report"),heading=el("div",null,"usage-section-heading"),control=el("label","Rank by "),select=el("select");for(const [value,label] of [["item","Work item"],["stage","Stage"],["model","Model"]])select.append(new Option(label,value));select.value=usageGrouping;select.addEventListener("change",()=>{usageGrouping=select.value;renderUsage();});control.append(select);heading.append(el("h3","Largest consumers"),control);ranking.append(heading,el("p","Percentages use the recorded token total above. Incomplete records contribute only their known token counts; missing measurements are listed separately.","legend"));const groups=window.breakdowns?.[usageGrouping]||[];ranking.append(usageTable([usageGrouping==="item"?"Work item":usageGrouping==="stage"?"Stage":"Model","Known total","Share","Input","Output","Executions","Missing"],groups.map(group=>[usageRecordsDetail(group,window.records),number(group.total_tokens),known(group.share)?`${(group.share*100).toFixed(1)}%`:"Unknown",number(group.input_tokens),number(group.output_tokens),number(group.execution_count),number(group.missing_measurement_count)])));panel.append(ranking);
  const attempts=new Map();for(const row of window.records){const key=[row.retry===true?"Retry":row.retry===false?"First attempt":"Attempt unknown",row.stage||"Unknown stage",row.attempt_outcome||"Unknown outcome",row.delivery||"unknown"].join("|");const group=attempts.get(key)||{label:key,records:[]};group.records.push(row);attempts.set(key,group);}const attemptGroups=[...attempts.values()],hasAttempt=window.records.some(row=>typeof row.retry==="boolean"),hasOutcome=window.records.some(row=>row.attempt_outcome&&row.attempt_outcome!=="unknown"),hasDelivery=window.records.some(row=>row.delivery&&row.delivery!=="unknown");const attemptHeadings=["Contributions",...(hasAttempt?["Attempt"]:[]),"Stage",...(hasOutcome?["Recorded stage result"]:[]),...(hasDelivery?["Delivery"]:[]),"Input","Output","Executions"],attemptRows=attemptGroups.map(group=>{const totals={input:sum(group.records,"input_tokens"),output:sum(group.records,"output_tokens")},[attempt,stage,outcome,delivery]=group.label.split("|");return [attemptRecordsDetail(group),...(hasAttempt?[attempt]:[]),stage,...(hasOutcome?[outcome]:[]),...(hasDelivery?[delivery]:[]),number(totals.input),number(totals.output),number(new Set(group.records.map(row=>row.execution_id)).size)];});const outcomes=el("section",null,"panel report");outcomes.append(el("h3","Attempts, outcomes, and delivery"),el("p","Recorded stage results belong to the matching item, run and attempt. An accepted review does not establish a successful attempt or delivery; pending stages stay pending.","legend"),usageTable(attemptHeadings,attemptRows));const unavailable=[!hasAttempt&&"first-attempt or retry identity",!hasOutcome&&"recorded stage result",!hasDelivery&&"verified delivery"].filter(Boolean);if(unavailable.length){const missing=el("details",null,"coverage-issue");missing.append(el("summary",`${unavailable.length} attempt details are missing for these records`),el("p",`${unavailable.join(", ")} could not be determined from these records. You can inspect the individual turns above.`,"legend"));outcomes.append(missing);}panel.append(outcomes);
  const durationData=window.durations?.items||[],hasAccumulated=durationData.some(row=>known(row.accumulated_execution_seconds)),hasElapsed=durationData.some(row=>known(row.recorded_stage_span_seconds)),hasWaits=durationData.some(row=>(row.recorded_waits||[]).length);const durationHeadings=["Work item",...(hasAccumulated?["Total model time"]:[]),...(hasElapsed?["Stage elapsed time"]:[]),...(hasWaits?["Recorded waits"]:[]),"Start and finish records"],durationRows=durationData.map(row=>{const boundary=el("details",null,"coverage-issue");boundary.append(el("summary",row.missing_boundaries?.length?`${row.missing_boundaries.length} missing start or finish times`:`${number(row.lifecycle_event_count)} status events with start or finish times`));if(row.missing_boundaries?.length)boundary.append(el("p",row.missing_boundaries.join(", "),"legend"));return [row.item_id||"No work item recorded",...(hasAccumulated?[duration(row.accumulated_execution_seconds)]:[]),...(hasElapsed?[duration(row.recorded_stage_span_seconds)]:[]),...(hasWaits?[(row.recorded_waits||[]).length?(row.recorded_waits||[]).map(wait=>`${words(wait.from_stage)} to ${words(wait.to_stage)}: ${duration(wait.seconds)}`).join("; "):"No recorded interval"]:[]),boundary];});const timing=el("section",null,"panel report");timing.append(el("h3","Where recorded time went"),el("p","Total model time adds execution durations, including work done in parallel. Stage elapsed time runs from the first recorded start to the last recorded finish and may not cover the whole item. Wait times exclude overlapping work and end at the next unfinished stage.","legend"),usageTable(durationHeadings,durationRows));const unavailableTiming=[!hasAccumulated&&"accumulated model execution",!hasElapsed&&"recorded stage span",!hasWaits&&"waiting intervals"].filter(Boolean);if(unavailableTiming.length){const missing=el("details",null,"coverage-issue");missing.append(el("summary",`${unavailableTiming.length} time measurements are unavailable`),el("p",`${unavailableTiming.join(", ")} cannot be calculated because start or finish times are missing.`,"legend"));timing.append(missing);}const deterministic=window.durations?.non_model_testing?.executions;timing.append(el("p",`${number(deterministic)} test tasks did not call a model and are excluded from model usage.`,"legend"));panel.append(timing);
  const selectedGaps=window.gaps||[],gapGroups=new Map();for(const gap of selectedGaps){const group=gapGroups.get(gap.cause)||[];group.push(gap);gapGroups.set(gap.cause,group);}const gaps=el("section",null,"panel report");gaps.append(el("h3",`Selected-period gaps (${number(selectedGaps.length)})`),el("p","These counts cover the selected period.","legend"));if(!gapGroups.size)gaps.append(empty("No missing measurements were reported for this period."));for(const [cause,rows] of gapGroups){const detail=el("details",null,"coverage-issue");detail.append(el("summary",`${words(cause)} (${rows.length})`));detail.append(usageTable(["Work item","Execution","Turn","Affected metric","Evidence"],rows.map(row=>[row.item_id||"Not recorded",row.execution_id||"Not recorded",row.turn_id||"Not recorded",row.affected_metric||"Usage",row.evidence_ref?evidenceDetails([row.evidence_ref],row.item_id||null):"No source link available"])));gaps.append(detail);}panel.append(gaps);
  const unallocated=window.unallocated_records||[];if(unallocated.length){const section=el("section",null,"panel report"),detail=el("details",null,"coverage-issue");section.append(el("h3",`Records with no completion date (${unallocated.length})`),el("p","These records have no precise completion time. They appear under All retained history but cannot be included in a date range.","legend"));detail.append(el("summary","Inspect undated records"),usageTable(["Work item","Execution","Turn","Affected metric","Evidence"],unallocated.map(row=>[row.item_id||"Not recorded",row.execution_id||"Not recorded",row.turn_id||"Not recorded",row.affected_metric||"Completion date",row.evidence_ref?evidenceDetails([row.evidence_ref],row.item_id||null):"No source link available"])));section.append(detail);panel.append(section);}
}
function renderHealth() {
  const panel=$("#health-details"),usage=snapshot.usage||{},sources=usage.sources||[],attention=sources.filter(source=>source.result!=="success"),healthy=sources.filter(source=>source.result==="success");panel.replaceChildren();$("#health-tab").textContent=attention.length?`Data health (${attention.length})`:"Data health";
  if(snapshot.collection_result==="failed_retained")panel.append(el("p",`The latest dashboard collection failed at ${date(snapshot.collection_attempted_at)}. Displayed values retain their prior success timestamps.`,"notice"));
  const attentionGroups=new Map();for(const source of attention){const group=attentionGroups.get(source.result)||[];group.push(source);attentionGroups.set(source.result,group);}for(const [result,group] of attentionGroups){const detail=el("details",null,"panel report source-attention");detail.dataset.preserveKey=`health:${result}`;if(group.length<=5)detail.open=true;detail.append(el("summary",`${words(result)} sources (${group.length})`),el("p",result==="partial"?"Some records are still loading or have missing information.":result==="failed_retained"?"The latest attempt failed; values remain from the source's recorded prior success.":"These sources could not be read, so usage figures are incomplete.","legend"),usageTable(["Data source","Last attempted","Last successful","Latest event","Affected answers","Issue and action"],group.map(source=>[`${source.label||"Evidence source"} · ${source.source_id||"identity unknown"}`,date(source.last_attempt),date(source.last_success),date(source.latest_source_event),(source.affected_sections||[]).join(", ")||"Not recorded",[source.failure,source.diagnostic_action].filter(Boolean).join(" Action: ")||"No operator action required."])));panel.append(detail);}
  const healthyDetail=el("details",null,"panel report source-list");healthyDetail.dataset.preserveKey="healthy-sources";healthyDetail.append(el("summary",`Successfully read sources (${healthy.length})`));healthyDetail.append(el("p","A successful read of an idle source does not mean a model is running.","legend"),usageTable(["Data source","Last attempted","Last successful","Latest event","Records"],healthy.map(source=>[`${source.label||"Evidence source"} · ${source.source_id||"identity unknown"}`,date(source.last_attempt),date(source.last_success),date(source.latest_source_event),number(source.record_count??source.retained_logs)])));panel.append(healthyDetail);
  const retention=usage.retention||{},provider=usage.provider_event_history||{},retained=el("section",null,"panel report");retained.append(el("h3","History coverage"),fields([["Earliest retained model event",date(retention.earliest_available)],["Exact model-history start",retention.coverage_known?date(retention.exact_start):"Unknown"],["Usage impact",retention.impact||"Unknown"],["Work-item event-list limit",provider.limit??"Unknown"],["Work-item event list truncated",provider.truncated?"Yes":"No"],["Event-list impact",provider.impact||"Unknown"]]));panel.append(retained);
}
let selectionRefreshPending=false;
function hasSelectedText(){const selection=window.getSelection();return selection&&!selection.isCollapsed&&String(selection).length>0;}
document.addEventListener("selectionchange",()=>{if(selectionRefreshPending&&!hasSelectedText()){selectionRefreshPending=false;if(snapshot)render();}});
function compactText(value,className,label) {
  const textValue=text(value);if(textValue.length<=240)return el("p",textValue,className);
  const group=el("div",null,className),preview=textValue.slice(0,220).replace(/\s+\S*$/,"");
  const full=el("details",null,"now-full-text");full.append(el("summary",label),el("p",textValue));group.append(el("p",`${preview}…`),full);return group;
}
function renderNow() {
  const panel=$("#now-content"), data=snapshot.now;panel.replaceChildren();
  if(!data){panel.append(empty("Current activity could not be loaded."));return;}
  const rules=el("details",null,"evidence-details");rules.dataset.preserveKey="now-rules";
  rules.append(el("summary","Evidence and freshness rules"),el("p","Live status requires an activity update from the assigned execution within the last 5 minutes. Work updates older than 1 hour are marked out of date. Progress is shown only when supported by recorded checks. Refreshing the page does not make an old update current, and silence does not prove an agent has stopped.","legend"),el("p","Activities are grouped by the category recorded in each work item. The latest dated update is shown first. Conflicting activity reports and future dates are flagged. Recent history covers 24 hours; expected benefits are kept separate from verified results.","legend"));panel.append(rules);
  for(const note of data.notices||[])panel.append(el("p",note,"notice"));
  const grid=el("div",null,"now-groups");
  const labels={"project delivery":"Project delivery","harness/dashboard improvement":"Harness & dashboard","operational maintenance":"Operational maintenance",unclassified:"Unclassified"};
  function card(entry) {
    const node=el("article",null,"now-card"), heading=el("h4");heading.append(entry.item_id?itemLink(entry.item_id):el("span",entry.title));node.append(heading);
    const signals=el("div",null,"now-signals");
    if(entry.recorded_state)signals.append(badge(`${entry.recorded_state} recorded`));
    signals.append(el("span",`Live execution: ${{live:"running when checked",not_live:"not running when checked",stale:"last check is out of date",unknown:"unknown",conflicting:"conflicting observations"}[entry.live.state]||"unknown"}`,"legend"));node.append(signals);
    node.append(el("p",`Phase: ${entry.phase||"unknown"}${entry.progress?"":" · Verified progress: unknown"}`,"legend"));
    if(entry.progress)node.append(el("p",`Verified progress: ${entry.progress.verified_outcome||entry.progress.label} · ${duration(entry.progress.age_seconds)} ago · ${date(entry.progress.at)}`,"now-progress"));
    const latest=entry.latest;
    node.append(el("p",latest?.summary||latest?.label||"No meaningful update recorded.","now-summary"));
    if(latest)node.append(el("p",`${duration(latest.age_seconds)} ago${entry.update_stale?" · Stale update":""} · ${date(latest.at)}`,entry.update_stale?"now-stale":"legend"));
    const decision=(entry.actions||[]).find(action=>action.kind==="Decision needed");
    const next=decision&&entry.next_step===decision.text?"Answer the decision below":entry.next_step||"not recorded";
    node.append(compactText(`Next: ${next}`,"now-next","Full next step"));
    for(const action of entry.actions||[]){const callout=el("div",null,"now-action");callout.append(el("strong",`${action.kind} · ${action.actor}`),compactText(action.text,null,`Full ${action.kind.toLowerCase()}`),evidenceDetails(action.evidence_refs,entry.item_id||null));node.append(callout);}
    if(entry.dependencies?.length){const deps=el("div",null,"now-dependencies");deps.append(el("strong","Dependencies"));for(const dependency of entry.dependencies){const row=el("p");row.append(itemLink(dependency.item_id),el("span",` — ${dependency.state}`));deps.append(row);}node.append(deps);}
    for(const issue of entry.issues||[])node.append(el("p",issue,"notice"));
    const detail=el("details",null,"now-details");detail.dataset.preserveKey=`now:${entry.activity_id}`;detail.append(el("summary","Updates, progress & sources"));
    if(latest?.evidence?.length===0)detail.append(el("p","No supporting evidence was recorded for this update.","notice"));
    if(latest?.rationale)detail.append(el("p",`Reason: ${latest.rationale}`));
    if(latest?.disposition)detail.append(el("p",`Update type: ${words(latest.disposition)}`));
    if(latest?.expected_benefit)detail.append(el("p",`Expected benefit: ${latest.expected_benefit}`));
    detail.append(el("p",entry.progress?`Verified progress: ${entry.progress.verified_outcome||entry.progress.label} · ${date(entry.progress.at)} (${duration(entry.progress.age_seconds)} ago)` : "Verified progress: unknown"));
    if(entry.progress)detail.append(evidenceDetails(entry.progress.evidence_refs||entry.progress.evidence,entry.item_id||null));
    if(entry.provider_observed_at)detail.append(el("p",`Provider read: ${date(entry.provider_observed_at)} (snapshot observation, not progress)`));
    const observation=entry.live.observation;if(observation){detail.append(el("p",`Runtime observed by ${observation.actor}: ${date(observation.at)} · ${observation.execution_id}`),evidenceDetails(observation.evidence_refs,entry.item_id||null));}
    detail.append(evidenceDetails([...(entry.evidence_refs||[]),...(latest?.evidence_refs||[])],entry.item_id||null));node.append(detail);return node;
  }
  for(const [category,entries] of Object.entries(data.groups||{})){
    if(category==="unclassified"&&!entries.length)continue;
    const group=el("section",null,"now-group");group.append(el("h3",`${labels[category]||category} (${entries.length})`));
    if(!entries.length)group.append(el("p","No current activity recorded.","legend"));
    entries.slice(0,3).forEach(entry=>group.append(card(entry)));
    if(entries.length>3){const more=el("details",null,"now-more");more.dataset.preserveKey=`now-group:${category}`;more.append(el("summary",`Show ${entries.length-3} more activities`));entries.slice(3).forEach(entry=>more.append(card(entry)));group.append(more);}grid.append(group);
  }
  panel.append(grid);
  const history=el("details",null,"now-history");history.dataset.preserveKey="now-history";history.append(el("summary",`Recent history · last 24 hours · ${data.recent.length} recorded updates`));
  if(!data.recent.length)history.append(el("p","No recent outcomes or decisions recorded in the available evidence.","legend"));
  for(const event of data.recent){const row=el("article",null,"now-history-row");row.append(el("p",`${date(event.at)} · ${event.title||event.activity_id||"Activity"}`),el("p",`${words(event.disposition||event.status||event.kind)}: ${event.summary||event.label||"Recorded event"}`));if(event.rationale)row.append(el("p",`Reason: ${event.rationale}`,"legend"));if(event.next_step)row.append(el("p",`Next: ${event.next_step}`,"legend"));if(event.expected_benefit)row.append(el("p",`Expected benefit: ${event.expected_benefit}`,"legend"));if(event.verified_outcome)row.append(el("p",`Verified outcome: ${event.verified_outcome}`,"legend"));if(event.item_id)row.append(itemLink(event.item_id));row.append(evidenceDetails(event.evidence_refs||event.evidence,event.item_id||null));history.append(row);}panel.append(history);
}
function disclosureKey(node) {
  const context=[];
  for(let current=node;current;current=current.parentElement){
    if(current.id)context.push(["id",current.id]);
    if(current.matches("details[data-preserve-key]"))context.push(["disclosure",current.dataset.preserveKey]);
  }
  return JSON.stringify(context);
}
function render() {
  if(hasSelectedText()){selectionRefreshPending=true;return;}
  const disclosures=new Map([...document.querySelectorAll("details[data-preserve-key]")].map(node=>[disclosureKey(node),node.open]));
  $("#updated").textContent=`Backlog refreshed ${date(snapshot.generated_at)} · every 30s; execution updates live`;
  if(!(snapshot.items||[]).some(item=>item.item_id===selected))selected=null;
  renderActions();renderNow();renderFlow();renderItems();renderDetail();renderQueue();renderUsage();renderHealth();
  const events=transparentItems().flatMap(item=>(item.timeline||[]).map(event=>({...event,item_id:item.item_id})));$("#history").replaceChildren(timeline(events,"global"));if(snapshot.history?.truncated||snapshot.transparency?.freshness?.history_truncated)$("#history").prepend(el("p","History is limited to the configured evidence window.","notice"));
  for(const node of document.querySelectorAll("details[data-preserve-key]"))if(disclosures.has(disclosureKey(node)))node.open=disclosures.get(disclosureKey(node));
}
async function refresh() {
  if(refreshing)return;refreshing=true;$("#refresh").disabled=true;
  try{const response=await fetch("/api/snapshot",{cache:"no-store",credentials:"omit"});if(!response.ok)throw new Error("Snapshot unavailable");const next=await response.json();const listScroll=$("#items").scrollTop;snapshot=next;if(!runtime)runtime=next.runtime;render();$("#items").scrollTop=listScroll;$("#error").hidden=true;}
  catch(error){$("#error").textContent="The backlog could not be refreshed. Displayed values may be out of date. Check the local dashboard server and try again.";$("#error").hidden=false;}
  finally{refreshing=false;$("#refresh").disabled=false;if($("#queue-refresh"))$("#queue-refresh").disabled=false;}
}
$("#queue-detail-close").addEventListener("click",()=>{queueView.selected=null;$("#queue-detail-shell").hidden=true;});
$("#evidence-close").addEventListener("click",()=>{$("#evidence-dialog").close();evidenceRequest++;});
$("#sort").addEventListener("change",()=>{renderItems();renderDetail();});$("#clear-filters").addEventListener("click",()=>{$("#search").value="";selectedStatus="";selected=null;renderItems();renderDetail();});
$("#refresh").addEventListener("click",refresh);$("#search").addEventListener("input",()=>{renderItems();renderDetail();});$("#window").addEventListener("change",()=>{if(snapshot)renderFlow();});$("#completed-mode").addEventListener("change",()=>{if(snapshot)renderFlow();});
$("#usage-period").addEventListener("change",()=>{if(snapshot)renderUsage();});
refresh();setInterval(()=>{if(!document.hidden)refresh();},30000);

let runtimeSignature = "";
function updateRuntimeViews() {
  if(!snapshot)return;
  const key=JSON.stringify([runtime?.run,runtime?.status,runtime?.agents,runtime?.outcomes,Math.floor((runtime?.heartbeat||0)/60),runtimeHealthy(),runtimeConnected]);
  if(key===runtimeSignature)return;runtimeSignature=key;
  render();
}
window.addEventListener("harness-activity",event=>{runtime=event.detail;runtimeConnected=true;updateRuntimeViews();});
window.addEventListener("harness-disconnected",()=>{runtimeConnected=false;updateRuntimeViews();});
setInterval(updateRuntimeViews,1000);
