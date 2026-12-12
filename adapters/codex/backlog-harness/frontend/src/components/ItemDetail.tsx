// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents complete work-item evidence and decision detail.

import { ItemUsage } from "./ExecutionUsage";
import type { ReactNode } from "react";
import { executionNotice, deliveryRecordCase, displayStatus, itemEvidence, itemExecutions, itemTitle, runtimeAgent, runtimeHealthy, timestamp } from "../dashboard-model";
import type { DashboardSnapshot, JsonObject, LiveActivity, WorkItem } from "../model";
import { displayDate, displayDuration, displayNumber, displayWords, numeric, object, path, records, text } from "../model";
import { Badge, DetailSection, Empty, EvidenceReferences, Facts, ScreenshotControl, useEvidenceDialog } from "./Common";
import { BlockedRetry, DecisionRecord, DeliveryActionPanel } from "./Decisions";
import { Timeline } from "./Timeline";
import { AcceptanceContext } from "./AcceptanceContext";

const activityLabels: Record<string, string> = {
  canceled: "Canceled",
  cancelled: "Canceled",
  deferred: "Deferred",
  awaiting_coordinator: "Waiting for the coordinator",
  waiting_approval: "Waiting for approval",
  waiting_review: "Waiting for review",
  review_complete: "Review complete; next step unconfirmed",
  blocked: "Blocked",
  completed: "Completed",
  ready: "Ready",
  stopped: "Stopped",
  holding: "Holding",
  waiting: "Waiting for dependencies",
  abandoned: "Abandoned",
  stalled: "Stalled",
  user_action_required: "Decision needed",
  starting: "Starting",
  active: "Executing",
  executing: "Executing",
  running: "Activity unconfirmed",
  unknown: "Activity unconfirmed"
};

function known(value: unknown): value is number {
  return numeric(value) !== null;
}

function cleanSourceValue(value: unknown): string {
  return text(value, "")
    .replaceAll("`", "")
    .replaceAll("**", "")
    .replace(/\[([^\]]+)\]\(\[local path\]\)?/g, "$1 (local record unavailable in this dashboard)");
}

function verificationSummary(value: unknown): string {
  const source = cleanSourceValue(value);
  const sentences = Array.from(new Intl.Segmenter("en", { granularity: "sentence" }).segment(source), part => part.segment.trim());
  // Only move recognizable supporting checks out of the lead. Unknown wording and
  // qualified outcomes stay intact; the disclosure always retains the full source.
  const qualification = /\b(fail\w*|unavailable|skip\w*|incomplete|warn\w*|unsupported|except\w*|but|however|(?<!read-)only|not|no|never|limitation\w*|conflict\w*|pending|remain\w*|unverified|without|exclude\w*|unable|couldn['’]t|didn['’]t|with|despite|although|though|error\w*|partial\w*|flaky|degraded|unstable|intermittent)\b/i;
  const fixtureCategory = "(?:shared prerequisites|independent items|missing records|cycles|states|empty queue|\\d+ edges)";
  const supporting = [
    /^(?:Typecheck|Type check|Lint|Build|Unit tests?)(?:,? (?:and )?(?:hooks lint|deterministic Vite build|whitespace checks|lint|build|unit tests?))* passed[.!]?$/i,
    new RegExp(`^Fixtures covered ${fixtureCategory}(?:(?:, |,? and )${fixtureCategory})*[.!]$`, "i"),
    /^All (?:[1-9]\d*|one|two|three|four|five|six|seven|eight|nine|ten) status-card comparisons passed at \d+x\d+(?: and \d+x\d+)?[.!]?$/i,
    /^(?:Rendered )?(?:real )?(?:desktop and narrow )?(?:representative )?screenshots were inspected[.!]?$/i,
    /^Read-only previews stopped successfully[.!]?$/i
  ];
  const summary = sentences.filter(sentence => qualification.test(sentence) || !supporting.some(pattern => pattern.test(sentence)));
  return summary.length ? summary.join(" ") : source;
}

function SourceFacts({ facts, showLabels = false }: { facts: unknown; showLabels?: boolean }) {
  return <div>{records(facts).map((fact, index) => <div key={`${text(fact.section, "source")}-${text(fact.line, "line")}-${index}`}>
    {showLabels && fact.label ? <strong>{text(fact.label)}</strong> : null}
    <p>{fact.display_time ? <time dateTime={text(fact.display_time)} title={cleanSourceValue(fact.value)}>{displayDate(fact.display_time)}</time> : cleanSourceValue(fact.value)}</p>
    <p className="legend">{text(fact.section)} · line {text(fact.line)}</p>
  </div>)}</div>;
}

function SourceGroups({ groups }: { groups: unknown }) {
  return <dl className="source-facts">{Object.entries(object(groups)).flatMap(([label, value]) => {
    const facts = records(value);
    if (!facts.length) return [];
    return [<div key={label}><dt>{label === "Integrated commit" ? "Integration revision" : label}</dt><dd><SourceFacts facts={facts} /></dd></div>];
  })}</dl>;
}

function hasSourceFacts(groups: JsonObject): boolean {
  return Object.values(groups).some(value => records(value).length > 0);
}

function SourceRecordLink({ itemId }: { itemId: string }) {
  const { openEvidence } = useEvidenceDialog();
  return <button type="button" className="evidence-link" onClick={() => openEvidence(`provider:${itemId}`, itemId)}>Read work-item record</button>;
}

function ItemLink({ snapshot, itemId, onSelectItem }: { snapshot: DashboardSnapshot; itemId: string; onSelectItem: (itemId: string) => void }) {
  const item = snapshot.items.find(candidate => candidate.item_id === itemId);
  if (!item) return <span className="detail-id">{itemId || "Unidentified item"} (not in current item list)</span>;
  return <button type="button" className="queue-link" onClick={() => onSelectItem(itemId)}>{itemTitle(item)}</button>;
}

function SourceEvidence({ snapshot, item, onSelectItem }: { snapshot: DashboardSnapshot; item: WorkItem; onSelectItem: (itemId: string) => void }) {
  const { openEvidence } = useEvidenceDialog();
  const source = object(item.source_evidence);
  if (!Object.keys(source).length) return null;
  const delivered = deliveryRecordCase(item) !== "none";
  const blocked = item.stored_state === "Blocked";
  const delivery = object(source.delivery);
  const candidateDelivery = object(source.candidate_delivery);
  const deliveredScope = records(delivery["Delivered scope"]).filter(fact => text(fact.value, "").trim());
  const deliveredOutcomes = records(source.delivery_outcomes);
  const outcomeFacts = deliveredOutcomes.length ? deliveredOutcomes : deliveredScope;
  const finalVerification = records(delivery["Verification"]);
  const deliveryLead: JsonObject = {};
  const deliveryMore: JsonObject = {};
  for (const [key, value] of Object.entries(delivery)) {
    if (key === "Delivery result" && records(value).every(fact => outcomeFacts.some(outcome => outcome.value === fact.value))) continue;
    if (["Completed at", "Delivery destination", "Delivery result", "Delivery approval", "Open gates", "Follow-on work and limitations"].includes(key) && records(value).length) deliveryLead[key] = value;
    else if (key !== "Delivered scope") deliveryMore[key] = value;
  }
  const candidateLead: JsonObject = {};
  const candidateMore: JsonObject = {};
  for (const [key, value] of Object.entries(candidateDelivery)) {
    if (["Delivered scope", "Delivery approval", "Open gates", "Follow-on work and limitations"].includes(key) && records(value).length) candidateLead[key] = value;
    else candidateMore[key] = value;
  }
  const links = records(source.links);
  const audits = records(source.audits);
  const sourceIssues = Array.isArray(source.issues)
    ? source.issues
    : (Array.isArray(source.gaps) ? source.gaps : []);
  const sourceCoverage = Array.isArray(source.coverage_gaps) ? source.coverage_gaps : [];

  return <>
    {delivered && <DetailSection title="Recorded delivery">
      {outcomeFacts.length ? <div className="delivery-outcome"><SourceFacts facts={outcomeFacts} /></div> : <p className="legend">No delivered behavior is recorded in the available outcome evidence.</p>}
      {links.filter(link => link.preview_available === true).map(link => <button type="button" key={text(link.reference)} className="evidence-link" onClick={() => openEvidence(text(link.reference), item.item_id)}>Read {text(link.artifact)}</button>)}
      <SourceRecordLink itemId={item.item_id} />
      {finalVerification.length > 0 && <div className="final-verification">
        <h4>Final verification</h4>
        {finalVerification.map((fact, index) => <p key={index}>{verificationSummary(fact.value)}</p>)}
      </div>}
      {!finalVerification.length && (records(candidateDelivery["Verification"]).length > 0 || records(candidateDelivery["Independent review"]).length > 0) && <p className="notice">Only historical candidate checks are recorded here. Final delivery verification is not recorded.</p>}
      <SourceGroups groups={deliveryLead} />
      {(hasSourceFacts(deliveryMore) || links.length > 0) && <details className="evidence-details" data-preserve-key={`delivery:${item.item_id}`}>
        <summary>Commit, artifacts, review and verification</summary>
        <SourceGroups groups={deliveryMore} />
        {links.filter(link => link.preview_available !== true).map((link, index) => <p key={`${text(link.reference)}-${index}`} className="legend">{text(link.artifact, "Recorded artifact")} — {link.exists === true ? "preview not supported" : "unavailable"}</p>)}
      </details>}
      {(hasSourceFacts(candidateLead) || hasSourceFacts(candidateMore)) && <details className="evidence-details" data-preserve-key={`candidate-delivery:${item.item_id}`}>
        <summary>Proposed changes and handoff</summary>
        <p className="legend">Historical candidate evidence. These checks describe the proposed change, not final delivery verification.</p>
        <SourceGroups groups={candidateLead} />
        <SourceGroups groups={candidateMore} />
      </details>}
    </DetailSection>}

    {blocked && <DetailSection title="Recorded blocker">
      <SourceGroups groups={source.blocker} />
      {source.last_verified_at ? <Facts entries={[["Blocker verified", displayDate(source.last_verified_at)]]} /> : null}
      {records(source.blocker_verifications).map((verification, index) => <div key={`${text(verification.section, "verification")}-${index}`}>
        <SourceGroups groups={verification.facts} />
        <p className="legend">{verification.qualifying === true ? "This check covered the recorded blocker." : "This check did not confirm the current blocker."}</p>
      </div>)}
      {records(source.recovery_links).map((link, index) => <div key={`${text(link.value, "recovery")}-${index}`}>{typeof link.item_id === "string" && link.item_id ? <ItemLink snapshot={snapshot} itemId={link.item_id} onSelectItem={onSelectItem} /> : <p className="notice">{text(link.value)} — {text(link.resolution)}</p>}</div>)}
      <SourceRecordLink itemId={item.item_id} />
    </DetailSection>}

    {audits.length ? <DetailSection title="Recorded completion audit">
      {audits.map((audit, auditIndex) => {
        const lead: JsonObject = {};
        const more: JsonObject = {};
        for (const field of records(audit.fields)) {
          const target = ["disposition", "verified at", "owner", "next check", "next action", "revisit condition"].includes(text(field.label, "").toLowerCase()) ? lead : more;
          const label = text(field.label);
          const values = records(target[label]);
          target[label] = [...values, { ...field, section: audit.section }];
        }
        return <div key={`${text(audit.section, "audit")}-${auditIndex}`}>
          <SourceGroups groups={lead} />
          <details className="evidence-details"><summary>Audit evidence and limitations</summary><SourceGroups groups={more} /></details>
        </div>;
      })}
    </DetailSection> : null}

    {sourceIssues.length > 0 && <details className="evidence-details" data-preserve-key={`source-issues:${item.item_id}`}>
      <summary>Recorded delivery issues or conflicts ({sourceIssues.length})</summary>
      {sourceIssues.map((issue, index) => <p className="notice" key={`${text(issue)}-${index}`}>{text(issue)}</p>)}
    </details>}

    {sourceCoverage.length > 0 && <details className="evidence-details" data-preserve-key={`source-coverage:${item.item_id}`}>
      <summary>Fields not available in this view ({sourceCoverage.length})</summary>
      {sourceCoverage.map((gap, index) => <p key={`${text(gap)}-${index}`}>{text(gap)}</p>)}
    </details>}

    {!delivered && <LatestSourceUpdate item={item} />}
  </>;
}

function LatestSourceUpdate({ item }: { item: WorkItem }) {
  const source = object(item.source_evidence);
  const latestEvents = records(source.latest_events);
  const latest = latestEvents[0];
  const observedAt = timestamp(source.observed_at);
  const latestAt = timestamp(latest?.at);
  const ageSeconds = observedAt !== null && latestAt !== null ? (observedAt - latestAt) / 1_000 : null;
  return <>
    {latest && <DetailSection title="Latest dated update">
      <p>{latestEvents.map(event => text(event.section)).join("; ")} · {displayDate(latest.at)}{ageSeconds !== null && ageSeconds >= 0 ? ` · ${ageSeconds >= 86_400 ? `${Math.floor(ageSeconds / 86_400)} days` : displayDuration(ageSeconds)} before observation` : ""}</p>
      <SourceFacts facts={latestEvents.flatMap(event => records(event.fields).filter(field => ["outcome", "disposition", "decision", "transition"].includes(text(field.label, "").toLowerCase())).map(field => ({ ...field, section: event.section })))} />
    </DetailSection>}
  </>;
}

function SourceHistory({ snapshot, item }: { snapshot: DashboardSnapshot; item: WorkItem }) {
  const source = object(item.source_evidence);
  if (!Object.keys(source).length) return null;
  const sourceEstimates = records(source.estimates);
  const estimates = records(snapshot.estimates).filter(estimate => estimate.item_id === item.item_id);
  const reports = records(snapshot.reports).filter(report => JSON.stringify([report.findings, report.improvements]).includes(item.item_id));
  const events = records(source.events);

  return <>
    {sourceEstimates.length > 0 && <DetailSection title="Planning estimates">
      <SourceFacts facts={sourceEstimates} />
      {sourceEstimates.map((estimate, index) => <p className="legend" key={`${text(estimate.estimated_at, "unknown")}-${index}`}>Estimate recorded: {estimate.estimated_at ? displayDate(estimate.estimated_at) : "exact time unknown"}</p>)}
    </DetailSection>}
    {estimates.length > 0 && <details className="evidence-details"><summary>Analyst estimates</summary>{estimates.map((estimate, index) => <pre className="evidence-json" key={`${text(estimate.estimate_id, "estimate")}-${index}`}>{JSON.stringify(estimate, null, 2)}</pre>)}</details>}
    {reports.length > 0 && <details className="evidence-details"><summary>Analyst suggestions</summary>{reports.map((report, index) => <div key={`${text(report.report_id, "report")}-${index}`}><p className="legend">Report {text(report.report_id)} · {displayDate(report.created_at)}</p><pre className="evidence-json">{JSON.stringify({ findings: report.findings, improvements: report.improvements }, null, 2)}</pre></div>)}</details>}
    <details className="evidence-details" data-preserve-key={`source-history:${item.item_id}`}>
      <summary>Work item history ({events.length} {events.length === 1 ? "update" : "updates"})</summary>
      <p className="legend">Source: {text(source.record_location, "Unavailable")} · revision {text(source.provider_revision)}.</p>
      {events.map((event, index) => <details className="source-event" key={`${text(event.section, "event")}-${text(event.at, "unknown")}-${index}`}>
        <summary>{displayDate(event.at)} · {text(event.section)}</summary>
        {Boolean(event.time_uncertainty) && <p className="notice">{text(event.time_uncertainty)}</p>}
        <SourceFacts facts={records(event.fields).map(field => ({ ...field, section: event.section }))} showLabels />
      </details>)}
      {records(source.identities).length > 0 && <DetailSection title="Recorded execution IDs"><SourceFacts facts={source.identities} /></DetailSection>}
      <details><summary>Other recorded details</summary>{records(source.sections).map((section, index) => <div key={`${text(section.section, "section")}-${index}`}><h4>{text(section.section)}</h4><SourceFacts facts={records(section.fields).map(field => ({ ...field, section: section.section }))} showLabels /></div>)}</details>
      <SourceRecordLink itemId={item.item_id} />
    </details>
  </>;
}

function StageTable({ stages }: { stages: JsonObject[] }) {
  if (!stages.length) return <Empty>No measured stage usage is available.</Empty>;
  const hasTime = stages.some(stage => known(stage.elapsed_seconds));
  return <div className="table-scroll"><table><thead><tr><th>Stage</th><th>Input</th><th>Output</th><th>Total tokens</th>{hasTime && <th>Recorded time</th>}<th>Measured / executions</th></tr></thead><tbody>{stages.map((stage, index) => <tr key={`${text(stage.stage, "stage")}-${index}`}><td>{displayWords(stage.stage)}</td><td>{displayNumber(stage.input_tokens)}</td><td>{displayNumber(stage.output_tokens)}</td><td>{displayNumber(stage.total_tokens)}</td>{hasTime && <td>{displayDuration(stage.elapsed_seconds)}</td>}<td>{displayNumber(stage.measured_executions)} / {displayNumber(stage.executions)}</td></tr>)}</tbody></table></div>;
}

function MeasurementCoverage({ item, receiptCount }: { item: WorkItem; receiptCount: number }) {
  const coverage = object(item.measurement_coverage);
  if (!Object.keys(coverage).length) return null;
  return <DetailSection title="Workflow execution records">
    <p>{receiptCount ? `${receiptCount} matching workflow execution ${receiptCount === 1 ? "record" : "records"} in the configured sources.` : "No matching execution records."}</p>
    <details className="evidence-details"><summary>Which records are included?</summary><p>{text(coverage.scope)}</p><p>{text(coverage.window)}</p>{coverage.configured_window ? <p>Source time range: {text(coverage.configured_window)}</p> : null}{coverage.history_limit !== null && coverage.history_limit !== undefined ? <p>Work item history limit: {text(coverage.history_limit)}</p> : null}{Array.isArray(coverage.notes) && coverage.notes.map((note, index) => <p key={`${text(note)}-${index}`}>{text(note)}</p>)}</details>
  </DetailSection>;
}

function dateSource(item: WorkItem, key: "created_at" | "updated_at"): string | null {
  const provenance = object(object(item.date_provenance)[key]);
  if (provenance.kind === "git") return `${key === "created_at" ? "First recorded" : "Latest content"} commit${provenance.commit ? ` ${text(provenance.commit).slice(0, 8)}` : ""}`;
  if (provenance.kind === "explicit") return `Recorded ${text(provenance.field, "date")}`;
  return null;
}

/** Render complete provider, source, verification, and timeline evidence for one item. */
export function ItemDetail({ snapshot, runtime, connected, itemId, onSelectItem, onRefresh, panelId = "detail" }: {
  snapshot: DashboardSnapshot;
  runtime: LiveActivity | null;
  connected: boolean;
  itemId: string | null;
  onSelectItem: (itemId: string) => void;
  onRefresh: () => Promise<void>;
  panelId?: string;
}) {
  const item = snapshot.items.find(candidate => candidate.item_id === itemId);
  if (!item) return <div id={panelId} className="panel detail"><Empty>Select a work item to inspect its evidence.</Empty></div>;

  const delivered = deliveryRecordCase(item) !== "none";
  const evidence = itemEvidence(snapshot, item.item_id);
  const rows = itemExecutions(snapshot, item.item_id);
  const activity = object(evidence?.activity);
  const attempts = object(evidence?.attempts);
  const status = displayStatus(snapshot, runtime, connected, item);
  const activeAgent = runtimeAgent(runtime, item.item_id);
  const executionStatus = executionNotice(runtime, connected, item);
  const recovery = object(object(runtime?.recovery_checks ?? object(snapshot.runtime).recovery_checks)[item.item_id]);
  const queue = object(path(snapshot, "transparency", "queue"));
  const scheduled = queue.order_available === true ? records(queue.dispatch_order).find(row => row.item_id === item.item_id) : undefined;
  const actionLabels: Record<string, string> = { assess: "Read-only assessment", resume: "Resume existing work", new: "New implementation" };
  const context = object(evidence?.lifecycle_context);
  const last = object(evidence?.last_execution);
  const blocker = object(evidence?.blocker);
  const verification = object(evidence?.verification);
  const approval = object(evidence?.approval);
  const resumption = object(item.resumption);
  const origin = object(item.originating_work_item);
  const createdSource = dateSource(item, "created_at");
  const updatedSource = dateSource(item, "updated_at");
  const measuredStages = records(path(evidence, "usage", "stages")).filter(stage => [stage.input_tokens, stage.output_tokens, stage.total_tokens, stage.elapsed_seconds].some(known));
  const currentFields: Array<[string, ReactNode]> = [
    ["Last recorded activity", activityLabels[text(activity.state, "unknown")] ?? displayWords(activity.state)],
    ["Last recorded event", displayDate(activity.last_event_at)]
  ];
  if (activity.observation_at) currentFields.push(["Activity observed", displayDate(activity.observation_at)]);
  if (evidence?.assigned_owner !== null && evidence?.assigned_owner !== undefined) currentFields.push(["Assigned owner", text(evidence.assigned_owner)]);
  if (activity.agent !== null && activity.agent !== undefined) currentFields.push(["Current agent", text(activity.agent)]);
  if (activity.started_at !== null && activity.started_at !== undefined) currentFields.push(["Current activity started", displayDate(activity.started_at)]);
  if (activity.elapsed_seconds !== null && activity.elapsed_seconds !== undefined) currentFields.push(["Current activity elapsed", displayDuration(activity.elapsed_seconds)]);
  const showRecordedActivity = !activeAgent && Boolean(activity.last_event_at || activity.agent || activity.started_at || (evidence?.assigned_owner && evidence.assigned_owner !== "Unowned"));
  const retryEntries: Array<[string, ReactNode]> = [
    ["Current attempt", displayNumber(attempts.current)],
    ["Recorded initial attempt limit", displayNumber(attempts.maximum)],
    ["Initial limit reached", attempts.exhausted == null ? "Unknown" : attempts.exhausted ? "Yes" : "No"],
    [text(attempts.external_events_label, "Coordinator action requests"), displayNumber(attempts.out_of_workflow_events)]
  ];
  const showAttempts = item.stored_state !== "Waiting" && (known(attempts.current) || known(attempts.maximum) || (numeric(attempts.out_of_workflow_events) ?? 0) > 0);
  const showBlocker = !activeAgent && !delivered && item.stored_state !== "Blocked" && Boolean(blocker.reason || blocker.next_action) && !Boolean(path(evidence, "dependency_context", "reason")) && !(Object.keys(context).length && ["Ready", "Abandoned"].includes(status));
  const approvalEntries: Array<[string, ReactNode]> = [["Status", displayWords(approval.status)]];
  if (approval.candidate_sha) approvalEntries.push(["Exact candidate", text(approval.candidate_sha)]);
  approvalEntries.push(["Approver", text(approval.approver, "Not recorded")]);
  if (approval.action) approvalEntries.push(["Required action", text(approval.action)]);
  for (const [key, label] of [["requested_at", "Requested"], ["recorded_at", "Recorded"], ["checkpoint_at", "Checkpoint observed"]] as const) if (approval[key]) approvalEntries.push([label, displayDate(approval[key])]);
  if (approval.disposition) approvalEntries.push(["Recorded decision", displayWords(approval.disposition)]);
  const hasApprovalReferences = Array.isArray(approval.evidence_refs) ? approval.evidence_refs.length > 0 : Boolean(approval.evidence_refs);
  const showApproval = Object.keys(approval).length > 0 && Boolean(approval.candidate_sha || approval.action || approval.recorded_at || approval.checkpoint_at || hasApprovalReferences);
  const timeline = records(evidence?.timeline).map(event => ({ ...event, item_id: item.item_id }));

  const recordedActivity = <>
    {showRecordedActivity && <DetailSection title="Recorded activity"><Facts entries={currentFields} /><EvidenceReferences references={activity.evidence} itemId={item.item_id} /></DetailSection>}
    {Object.keys(last).length > 0 && <DetailSection title="Last execution"><Facts entries={[["Agent / role", text(last.agent ?? last.role)], ["Step", displayWords(last.step ?? last.stage)], ["Started", displayDate(last.started_at ?? last.started_unix)], ["Finished", displayDate(last.finished_at ?? last.finished_unix)], ["Duration", displayDuration(last.elapsed_seconds ?? last.duration_seconds)]]} /><EvidenceReferences references={last.evidence_refs ?? last.evidence} itemId={item.item_id} /></DetailSection>}
  </>;

  return <div id={panelId} className="panel detail">
    <div className="detail-tags"><Badge>{status}</Badge><Badge>{text(item.type, "Work item")}</Badge></div>
    <h2>{itemTitle(item)}</h2><ItemUsage snapshot={snapshot} runtime={runtime} connected={connected} itemId={item.item_id} detailed />
    <dl className="item-identity"><dt>Item ID</dt><dd className="detail-id">{item.item_id}</dd></dl>
    <ScreenshotControl evidence={object(item.source_evidence).screenshots} itemId={item.item_id} />

    {scheduled ? <DetailSection title="Next scheduled work"><Facts entries={[[queue.paused === true ? "Planned position" : "Dispatch position", displayNumber(scheduled.position)], ["Operation", actionLabels[text(scheduled.action, "")] ?? "Not recorded"], ...(scheduled.remaining_gate ? [["Next step", text(scheduled.remaining_gate)] as [string, ReactNode]] : [])]} /></DetailSection> : Array.isArray(queue.eligible_unranked) && queue.eligible_unranked.includes(item.item_id) ? <p className="legend">Awaiting scheduling.</p> : null}
    {(activeAgent || executionStatus) && <DetailSection title="Current execution"><p>{executionStatus ?? (runtimeHealthy(runtime, connected) ? "Development agent is running; confirmed by the current harness heartbeat." : "The last development execution is unconfirmed; no current heartbeat is available.")}</p></DetailSection>}
    {typeof recovery.text === "string" && <DetailSection title="Latest recovery attempt">
      <p>{recovery.text}</p><p className="legend">{displayDate(recovery.time)}</p>
    </DetailSection>}
    <DecisionRecord snapshot={snapshot} runtime={runtime} connected={connected} item={item} onPersisted={onRefresh} />
    {delivered && <AcceptanceContext key={`acceptance-context:${item.item_id}`} item={item} />}
    <DeliveryActionPanel snapshot={snapshot} item={item} onPersisted={onRefresh} onSelectItem={onSelectItem} />
    {typeof origin.item_id === "string" && origin.item_id && <DetailSection title="Originating work item"><p>This follow-up keeps the delivered item as context; it is not a dependency.</p><ItemLink snapshot={snapshot} itemId={origin.item_id} onSelectItem={onSelectItem} /></DetailSection>}
    {item.stored_state === "Blocked" && status === "Blocked" && <BlockedRetry snapshot={snapshot} item={item} onPersisted={onRefresh} />}
    {delivered ? <details className="evidence-details" key={`delivery-records:${item.item_id}`}>
      <summary>Delivery records and technical detail</summary>
      <SourceEvidence snapshot={snapshot} item={item} onSelectItem={onSelectItem} />
    </details> : <SourceEvidence snapshot={snapshot} item={item} onSelectItem={onSelectItem} />}

    <Facts entries={[["Created", displayDate(item.created_at)], ["Last updated", displayDate(item.updated_at)]]} />
    {(createdSource || updatedSource) && <p className="legend">{[["Created", createdSource], ["Updated", updatedSource]].filter((entry): entry is [string, string] => entry[1] !== null).map(([label, value]) => `${label}: ${value}`).join(" · ")}</p>}
    {!evidence && <p className="notice">Activity evidence is unavailable for this item.</p>}
    {Object.keys(context).length > 0 && !activeAgent && Boolean(context.reason || context.next_action) && <DetailSection title="Recorded plan"><Facts entries={[["Reason", text(context.reason)], ["Next action", text(context.next_action)], ["Decision owner", text(context.decision_owner)], ["Recorded", displayDate(context.recorded_at)]]} />{Boolean(context.resume_condition) && <Facts entries={[["Resume condition", text(context.resume_condition)]]} />}<EvidenceReferences references={context.evidence_refs} itemId={item.item_id} /></DetailSection>}
    {Object.keys(resumption).length > 0 && status === "Awaiting resumption" && <DetailSection title="Resumption required"><p>{text(resumption.next_action)}</p></DetailSection>}
    {item.stored_state && item.stored_state !== status && <Facts entries={[["Published backlog status", displayWords(item.stored_state)], ["Current dashboard status", status]]} />}
    {!delivered && recordedActivity}
    {showAttempts && <DetailSection title="Attempts and limits"><div className={attempts.exhausted === true && ["Blocked", "Failed"].includes(status) ? "facts attention" : ""}><Facts entries={retryEntries} /></div></DetailSection>}
    {showBlocker && <DetailSection title="Blocker & next action"><Facts entries={[["Reason", text(blocker.reason, "No blocker reason recorded")], ["Owner", text(blocker.owner)], ["Next action", text(blocker.next_action)], ["Waiting since", displayDate(blocker.since)]]} />{typeof blocker.recovery_item_id === "string" && blocker.recovery_item_id && <><p className="legend">Recovery work item</p><ItemLink snapshot={snapshot} itemId={blocker.recovery_item_id} onSelectItem={onSelectItem} /></>}<EvidenceReferences references={blocker.evidence_refs} itemId={item.item_id} /></DetailSection>}

    {Object.keys(object(evidence?.dependency_context)).length > 0 && Boolean(path(evidence, "dependency_context", "reason")) && <DetailSection title="Dependency status">
      <Facts entries={[["Reason", text(path(evidence, "dependency_context", "reason"))], ["Next action", text(path(evidence, "dependency_context", "next_action"))]]} />
      {records(path(evidence, "dependency_context", "blockers")).map((dependencyBlocker, index) => <div key={`${text(dependencyBlocker.ancestor_item_id)}-${index}`} className="dependency-cause">
        <Facts entries={[["Actual cause", text(dependencyBlocker.ancestor_item_id)], ["Cause state", displayWords(dependencyBlocker.ancestor_state)], ["Authoritative source", text(dependencyBlocker.ancestor_source)], ["Dependency path", (Array.isArray(dependencyBlocker.dependency_path) ? dependencyBlocker.dependency_path.map(value => text(value)).join(" → ") : "Unknown")]]} />
      </div>)}
      <EvidenceReferences references={path(evidence, "dependency_context", "evidence_refs")} itemId={item.item_id} />
    </DetailSection>}

    {Object.entries({ tests: "Tests", review: "Review", approval: "Approval", delivery: "Delivered", installation: "Installed" }).some(([key]) => verification[key] && verification[key] !== "unknown") && <><DetailSection title="Recorded verification & delivery"><div className="verification-grid">{Object.entries({ tests: "Tests", review: "Review", approval: "Approval", delivery: "Delivered", installation: "Installed" }).map(([key, label]) => verification[key] && verification[key] !== "unknown" ? <div key={key}><small>{label}</small><Badge>{text(verification[key])}</Badge></div> : null)}</div></DetailSection></>}
    {showApproval && <DetailSection title={approval.scope === "historical" ? "Historical approval record" : "Approval record"}><Facts entries={approvalEntries} /><EvidenceReferences references={approval.evidence_refs} itemId={item.item_id} /></DetailSection>}

    {measuredStages.length > 0 && <details className="evidence-details"><summary>Workflow receipt measurements by stage</summary><p>These receipts cover only the recorded workflow stages. Item totals above also include linked execution logs and child threads.</p><StageTable stages={measuredStages} /></details>}
    {(!delivered || rows.length > 0) && <MeasurementCoverage item={item} receiptCount={rows.length} />}
    {!delivered && <SourceHistory snapshot={snapshot} item={item} />}
    {records(evidence?.dependencies).length > 0 && <DetailSection title="Dependencies">{records(evidence?.dependencies).map((dependency, index) => {
      const dependencyId = text(dependency.item_id, "");
      const target = snapshot.items.find(candidate => candidate.item_id === dependencyId);
      return <p key={`${dependencyId}-${index}`}><ItemLink snapshot={snapshot} itemId={dependencyId} onSelectItem={onSelectItem} /><span className="muted"> · {target ? displayStatus(snapshot, runtime, connected, target) : `${displayWords(dependency.state)} (last recorded)`}</span></p>;
    })}</DetailSection>}
    {delivered ? <details key={item.item_id} className="evidence-details item-history">
      <summary>History</summary>
      <LatestSourceUpdate item={item} />
      {recordedActivity}
      <SourceHistory snapshot={snapshot} item={item} />
      {timeline.length > 0 && <DetailSection title="Execution and status history"><Timeline key={item.item_id} events={timeline} scope={`item:${item.item_id}`} onSelectItem={onSelectItem} /></DetailSection>}
    </details> : <DetailSection title="Execution and status history"><Timeline key={item.item_id} events={timeline} scope={`item:${item.item_id}`} onSelectItem={onSelectItem} /></DetailSection>}
  </div>;
}
