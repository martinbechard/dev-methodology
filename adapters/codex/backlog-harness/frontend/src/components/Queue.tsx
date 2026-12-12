// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents harness and scheduler queue evidence and controls.

import { ExecutionUsage } from "./ExecutionUsage";
import { useMemo, useState, type ReactNode } from "react";
import { decisionFor, displayStatus, itemEvidence, itemTitle, runtimeHealthy, timestamp } from "../dashboard-model";
import type { DashboardSnapshot, JsonObject, LiveActivity, WorkItem } from "../model";
import { displayDate, displayNumber, displayWords, numeric, object, path, records, strings, text } from "../model";
import { Badge, Empty, Facts } from "./Common";
import { ItemDetail } from "./ItemDetail";

function findItem(snapshot: DashboardSnapshot, itemId: unknown): WorkItem | undefined {
  return typeof itemId === "string" ? snapshot.items.find(item => item.item_id === itemId) : undefined;
}

function ItemButton({ snapshot, itemId, onSelect }: { snapshot: DashboardSnapshot; itemId: string; onSelect: (id: string) => void }) {
  const item = findItem(snapshot, itemId);
  return <button type="button" className="queue-link" onClick={() => onSelect(itemId)}>{item ? itemTitle(item) : itemId}</button>;
}

function HarnessQueue({ snapshot, runtime, connected, onSelect }: { snapshot: DashboardSnapshot; runtime: LiveActivity | null; connected: boolean; onSelect: (id: string) => void }) {
  const healthy = runtimeHealthy(runtime, connected);
  const ready = snapshot.items.filter(item => displayStatus(snapshot, runtime, connected, item) === "Ready");
  const resumptions = snapshot.items.filter(item => displayStatus(snapshot, runtime, connected, item) === "Awaiting resumption");
  const waitingStates = new Set(["Waiting", "Blocked", "Holding", "User Action Required", "Awaiting integration", "Execution failed"]);
  return <div id="queue">
    <section className="panel report"><h3>Current execution</h3><p>{!connected ? "Live connection lost; execution status is unconfirmed." : runtime?.status === "Stopped" ? "Harness stopped." : runtime?.status === "Paused" ? "New assignments paused; existing agents may finish." : healthy ? "Harness is monitoring work." : "Execution status is unconfirmed until a current heartbeat arrives."}</p>{records(runtime?.agents).map((agent, index) => <div className="queue-row" key={`${text(agent.role)}-${text(agent.item)}-${index}`}><strong>{text(agent.role)} · {healthy ? "active" : "last observed"}</strong>{typeof agent.item === "string" && <ItemButton snapshot={snapshot} itemId={agent.item} onSelect={onSelect} />}{typeof agent.item === "string" && <ExecutionUsage snapshot={snapshot} runtime={runtime} connected={connected} itemId={agent.item} executionId={text(agent.id)} />}{agent.next_action != null && <p>Next action: {text(agent.next_action)}</p>}</div>)}{records(runtime?.agents).length === 0 && healthy && <p>No agents were running at the last status update.</p>}</section>
    <section className="panel report"><h3>Ready for selection</h3>{ready.length ? ready.map(item => <div key={item.item_id}><ItemButton snapshot={snapshot} itemId={item.item_id} onSelect={onSelect} /></div>) : <p>No backlog items currently recorded Ready.</p>}</section>
    {resumptions.length > 0 && <section className="panel report"><h3>Awaiting resumption ({resumptions.length})</h3>{resumptions.map(item => <article className="queue-row" key={item.item_id}><ItemButton snapshot={snapshot} itemId={item.item_id} onSelect={onSelect} /><p>{text(path(item, "resumption", "next_action"), "No next action recorded")}</p></article>)}</section>}
    <section className="panel report"><h3>Items on hold or queued</h3>{snapshot.items.filter(item => waitingStates.has(displayStatus(snapshot, runtime, connected, item))).map(item => {
      const state = displayStatus(snapshot, runtime, connected, item), evidence = itemEvidence(snapshot, item.item_id);
      const decision = decisionFor(snapshot, runtime, item);
      const reason = state === "Awaiting integration" ? "Development succeeded; integration has not yet been published." : state === "Execution failed" ? "The last development attempt failed. Read its result before retrying." : decision?.question ?? path(evidence, "dependency_context", "reason") ?? path(evidence, "blocker", "reason");
      const nextAction = path(evidence, "dependency_context", "next_action") ?? path(evidence, "blocker", "next_action");
      return <div className="queue-row" key={item.item_id}><ItemButton snapshot={snapshot} itemId={item.item_id} onSelect={onSelect} /><Badge>{state}</Badge>{Boolean(reason) ? <details><summary>Reason and next action</summary><p>{text(reason)}</p>{Boolean(nextAction) && <p>{text(nextAction)}</p>}</details> : null}</div>;
    })}</section>
  </div>;
}

type QueueSort = "dispatch" | "priority" | "created-desc" | "created-asc" | "updated-desc" | "updated-asc";

function known(value: unknown): boolean {
  return value !== null && value !== undefined && value !== "";
}

function rowItemId(row: JsonObject): string {
  return typeof row.item_id === "string" ? row.item_id : "";
}

function sortableValue(snapshot: DashboardSnapshot, row: JsonObject, key: "created_at" | "updated_at" | "priority_rank"): number | null {
  const item = findItem(snapshot, row.item_id);
  if (key === "priority_rank") return numeric(row.priority_rank ?? item?.priority_rank);
  return timestamp(row[key] ?? item?.[key]);
}

function orderedQueueRows(snapshot: DashboardSnapshot, rows: JsonObject[], sort: QueueSort): JsonObject[] {
  return [...rows].sort((first, second) => {
    const firstId = rowItemId(first), secondId = rowItemId(second);
    if (sort === "dispatch") return (numeric(first.position) ?? Number.MAX_SAFE_INTEGER) - (numeric(second.position) ?? Number.MAX_SAFE_INTEGER) || firstId.localeCompare(secondId);
    const key = sort === "priority" ? "priority_rank" : sort.startsWith("created") ? "created_at" : "updated_at";
    const firstValue = sortableValue(snapshot, first, key);
    const secondValue = sortableValue(snapshot, second, key);
    if (firstValue === null || secondValue === null) return firstValue === null ? (secondValue === null ? firstId.localeCompare(secondId) : 1) : -1;
    const ascending = sort === "priority" || sort.endsWith("asc");
    return (ascending ? firstValue - secondValue : secondValue - firstValue) || firstId.localeCompare(secondId);
  });
}

function matchesQueueSearch(snapshot: DashboardSnapshot, row: JsonObject, search: string): boolean {
  const id = rowItemId(row);
  const item = findItem(snapshot, id) ?? row;
  return `${itemTitle(item)} ${id}`.toLowerCase().includes(search.trim().toLowerCase());
}

const genericWaitingReasons = new Set([
  "The coordinator has not approved scheduling this version of the item",
  "Resource scope is unknown",
  "Attempt allowance is unknown",
  "Ordinary dispatch mode is unavailable",
]);
const genericWaitingActions = new Set([
  "The coordinator must confirm the current item version, required resources, and allowed attempts",
  "The coordinator must confirm the scheduling mode and decide whether recovery is still needed",
]);

function waitingSummary(row: JsonObject): { reason: string; nextAction: string } {
  const reason = text(row.reason, "No waiting reason recorded");
  const nextAction = text(row.next_action, "No next action recorded");
  return {
    reason: genericWaitingReasons.has(reason) ? "Scheduling prerequisites are incomplete." : reason,
    nextAction: genericWaitingActions.has(nextAction) ? "Complete the scheduling checks shown below." : nextAction,
  };
}

function QueueTable({ headings, children, className = "" }: { headings: string[]; children: ReactNode; className?: string }) {
  return <div className={`table-scroll queue-table-scroll ${className}`.trim()}><table className="queue-table"><thead><tr>{headings.map(heading => <th key={heading} scope="col">{heading}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}

function PriorityBadge({ row, item }: { row: JsonObject; item?: WorkItem }) {
  const value = row.priority ?? item?.priority;
  return known(value) && text(value).toLowerCase() !== "unknown" ? <Badge>Priority: {text(value)}</Badge> : null;
}

function SchedulerQueue({ snapshot, onSelect, onRefresh }: { snapshot: DashboardSnapshot; onSelect: (id: string) => void; onRefresh: () => Promise<void> }) {
  const queue = object(path(snapshot, "transparency", "queue"));
  const [search, setSearch] = useState("");
  const prioritySortable = snapshot.items.some(item => numeric(item.priority_rank) !== null) || records(queue.dispatch_order).some(row => numeric(row.priority_rank) !== null);
  const [requestedSort, setSort] = useState<QueueSort>("dispatch");
  const sort = requestedSort === "priority" && !prioritySortable ? "dispatch" : requestedSort;
  const dispatchRows = useMemo(() => orderedQueueRows(snapshot, records(queue.dispatch_order).filter(row => matchesQueueSearch(snapshot, row, search)), sort), [queue.dispatch_order, search, snapshot, sort]);
  const waitingRows = useMemo(() => orderedQueueRows(snapshot, records(queue.waiting).filter(row => matchesQueueSearch(snapshot, row, search)), sort), [queue.waiting, search, snapshot, sort]);
  const runningRows = useMemo(() => orderedQueueRows(snapshot, records(queue.running).filter(row => matchesQueueSearch(snapshot, row, search)), sort), [queue.running, search, snapshot, sort]);
  const slots = object(queue.slots);
  const paused = queue.paused;
  const available = queue.order_available === true && Array.isArray(queue.dispatch_order);
  const title = paused === true ? "Planned order" : "Dispatch order";
  const executionMode = queue.scheduling_mode === "SOLO" ? "Serial" : queue.scheduling_mode === "MULTITASK" ? "Parallel" : "Unknown";
  const planningIssues = [...new Set(strings(queue.planning_issues))];
  const unranked = records(queue.eligible_unranked).length
    ? records(queue.eligible_unranked)
    : strings(queue.eligible_unranked).map(item_id => ({ item_id }));
  const filteredUnranked = orderedQueueRows(snapshot, unranked.filter(row => matchesQueueSearch(snapshot, row, search)), sort);

  return <div id="queue">
    <section className="panel report queue-summary">
      <Facts entries={[
        ["Execution mode", executionMode],
        ["Dispatching", paused === true ? "Paused" : paused === false ? "Active" : "Unknown"],
        ["Execution slots", `${displayNumber(slots.occupied)} of ${displayNumber(slots.limit)} occupied`],
        ...(queue.calculated_at ? [["Calculated", displayDate(queue.calculated_at)] as [string, string]] : []),
        ...(paused === true && Boolean(queue.pause_reason) ? [["Pause reason", text(queue.pause_reason)] as [string, string]] : []),
      ]} />
      <button id="queue-refresh" type="button" onClick={() => void onRefresh()}>Refresh queue</button>
      {Number.isInteger(queue.invocation_limit) && numeric(queue.invocation_limit)! > 0 && <p className="legend">{queue.invocation_limit === 1 ? "One operation per dispatcher invocation" : `Up to ${displayNumber(queue.invocation_limit)} operations per dispatcher invocation`}</p>}
      {records(queue.dispatch_order).some(row => row.action === "assess") && <p className="legend">Read-only assessments are Coordinator checks, not implementation attempts, and need no execution slot.</p>}
      {planningIssues.map(issue => <p key={issue} className="notice">{issue}</p>)}
    </section>

    <section className="panel report"><h3>{title}</h3>
      {available && Boolean(queue.result_id || queue.producer) && <details className="evidence-details"><summary>Scheduling source</summary><Facts entries={[["Producer", text(queue.producer)], ["Result", text(queue.result_id)], ["Calculated", displayDate(queue.calculated_at)]]} /></details>}
      <div className="queue-controls"><label>Find item<input type="search" placeholder="Title or item ID" value={search} onChange={event => setSearch(event.target.value)} /></label><label>Order<select value={sort} onChange={event => setSort(event.target.value as QueueSort)}><option value="dispatch">{title}</option>{prioritySortable && <option value="priority">Priority</option>}<option value="created-desc">Newest created</option><option value="created-asc">Oldest created</option><option value="updated-desc">Recently updated</option><option value="updated-asc">Least recently updated</option></select></label></div>
      {!available ? <><Empty>Dispatch order unavailable</Empty>{queue.order_unavailable_reason && <p className="notice">{text(queue.order_unavailable_reason).replace(/^Dispatch order unavailable:?\s*/i, "")}</p>}</> : dispatchRows.length === 0 ? <Empty>{records(queue.dispatch_order).length ? "No queued items match this filter." : "No ranked items."}</Empty> :
        <QueueTable headings={["Position", "Item", "Next operation", "Why / next batch", "Created", "Updated"]} className="queue-order-scroll">{dispatchRows.map(row => {
          const item = findItem(snapshot, row.item_id), id = rowItemId(row);
          return <tr key={id} className={row.next_batch === true ? "next-batch" : ""}><td>{row.next_batch === true ? "Next batch · " : ""}{numeric(row.position) === null ? "Unknown" : displayNumber(row.position)}</td><td><ItemButton snapshot={snapshot} itemId={id} onSelect={onSelect} /><PriorityBadge row={row} item={item} /></td><td><strong>{{ assess: "Read-only assessment", resume: "Resume existing work", new: "New implementation" }[text(row.action, "")] ?? "Not recorded"}</strong>{Boolean(row.remaining_gate) && <p>Next step: {text(row.remaining_gate)}</p>}{row.execution_id != null && <details className="evidence-details"><summary>Execution identity</summary><p>{text(row.execution_id)}</p></details>}</td><td><p>{text(row.why, "No scheduling explanation recorded")}</p>{row.next_batch !== true && Boolean(row.batch_reason) && row.batch_reason !== "Invocation limit reached" && !strings(row.resource_conflicts).includes(text(row.batch_reason)) && <p className="muted">{text(row.batch_reason)}</p>}{strings(row.resource_conflicts).map(conflict => <p className="queue-conflict" key={conflict}>Resource conflict: {conflict}</p>)}</td><td>{displayDate(row.created_at ?? item?.created_at)}</td><td>{displayDate(row.updated_at ?? item?.updated_at)}</td></tr>;
        })}</QueueTable>}
      {unranked.length > 0 && <><h4>Awaiting scheduling</h4>{filteredUnranked.length > 0 ? <QueueTable headings={["Item", "Created", "Updated"]}>{filteredUnranked.map(row => {
        const id = rowItemId(row), item = findItem(snapshot, id);
        return <tr key={id}><td><ItemButton snapshot={snapshot} itemId={id} onSelect={onSelect} /><PriorityBadge row={row} item={item} /></td><td>{displayDate(item?.created_at)}</td><td>{displayDate(item?.updated_at)}</td></tr>;
      })}</QueueTable> : <Empty>No unranked items match this filter.</Empty>}</>}
    </section>

    <section className="panel report"><h3>Items on hold or queued</h3>{!Array.isArray(queue.waiting) ? <Empty>Waiting details unavailable.</Empty> : waitingRows.length === 0 ? <Empty>{records(queue.waiting).length ? "No waiting items match this filter." : "No waiting items."}</Empty> : <QueueTable headings={["Item", "Reason", "Next action"]}>{waitingRows.map(row => {
      const id = rowItemId(row), summary = waitingSummary(row);
      return <tr key={id}><td><ItemButton snapshot={snapshot} itemId={id} onSelect={onSelect} /></td><td><p>{summary.reason}</p><details className="evidence-details"><summary>Scheduling checks</summary><Facts entries={[["Full reason", text(row.reason, "Not recorded")], ["Full next action", text(row.next_action, "Not recorded")]]} /></details></td><td>{summary.nextAction}</td></tr>;
    })}</QueueTable>}</section>

    <section className="panel report"><h3>Current work</h3>{!Array.isArray(queue.running) ? <Empty>Running item evidence unavailable.</Empty> : runningRows.length === 0 ? <Empty>{records(queue.running).length ? "No running items match this filter." : queue.current_work_complete === true ? "No items marked Starting or Running and no work reservations recorded." : "No items marked Starting or Running. Work reservations: Unknown."}</Empty> : runningRows.map(row => <div className="queue-row" key={rowItemId(row)}><ItemButton snapshot={snapshot} itemId={rowItemId(row)} onSelect={onSelect} /><p className="muted">{text(row.reason, "Work status unavailable")}</p>{row.current_work != null && <p>{text(row.current_work)}</p>}{row.next_action != null && <p>Next action: {text(row.next_action)}</p>}</div>)}
      <details className="evidence-details"><summary>Resource reservations{Array.isArray(queue.resources) ? ` (${records(queue.resources).length})` : ""}</summary><p className="muted">Checked {displayDate(queue.resource_observed_at)}</p>{queue.resource_status === "not_applicable" ? <p>Resource reservations are not used during serial recovery.</p> : queue.resource_status !== "available" ? <Empty>Resource reservations unavailable.</Empty> : records(queue.resources).length === 0 ? <Empty>No resource reservations recorded.</Empty> : records(queue.resources).map((reservation, index) => <Facts key={`${text(reservation.agent)}-${index}`} entries={[["Resource", strings(reservation.resources).join(", ") || "Unknown"], ["Owner", text(reservation.agent)], ["Task", text(reservation.task)]]} />)}<p className="legend">Reservations show ownership. They do not establish running workers or occupied execution slots.</p></details>
    </section>
  </div>;
}

/** Render harness or scheduler queue evidence without losing closed-section state. */
export function QueueSection({ snapshot, runtime, connected, onRefresh }: { snapshot: DashboardSnapshot; runtime: LiveActivity | null; connected: boolean; onRefresh: () => Promise<void> }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [visited, setVisited] = useState(false);
  const harness = runtime?.available || path(snapshot, "transparency", "queue", "producer") === "agentic-harness";
  return <details id="view-queue" className="supplementary" open={open} onToggle={event => { const next = event.currentTarget.open; setOpen(next); if (next) setVisited(true); }}><summary>Scheduling details</summary>{visited && <><div className="section-intro"><h2>Queue & execution</h2></div><div className="queue-layout"><div>{harness ? <HarnessQueue snapshot={snapshot} runtime={runtime} connected={connected} onSelect={setSelected} /> : <SchedulerQueue snapshot={snapshot} onSelect={setSelected} onRefresh={onRefresh} />}</div>{selected && <aside id="queue-detail-shell" className="panel queue-detail-shell"><div className="queue-detail-heading"><h2>Item details</h2><button type="button" onClick={() => setSelected(null)}>Close details</button></div><ItemDetail snapshot={snapshot} runtime={runtime} connected={connected} itemId={selected} onSelectItem={setSelected} onRefresh={onRefresh} panelId="queue-detail" /></aside>}</div></>}</details>;
}
