// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents current activity, live updates, metrics, and lifecycle charts.

import { ExecutionUsage } from "./ExecutionUsage";
import { useEffect, useState, type ReactNode } from "react";
import type { DashboardSnapshot, JsonObject, LiveActivity } from "../model";
import { displayWords, displayDate, displayDuration, displayNumber, numeric, object, records, strings } from "../model";
import { runtimeHealthy, statusCounts, timestamp, primaryStates, visibleStatusTiles } from "../dashboard-model";
import { SchedulingControlPanel } from "./SchedulingControl";
import { Badge, Empty, EvidenceReferences } from "./Common";

interface RuntimeProps {
  snapshot: DashboardSnapshot;
  runtime: LiveActivity | null;
  connected: boolean;
}

function fieldText(value: unknown, fallback = "Unknown"): string {
  if (typeof value === "string" && value) return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return fallback;
}

function words(value: unknown, fallback = "Unknown"): string {
  return fieldText(value, fallback).replaceAll("_", " ");
}

function evidenceValues(value: unknown): string[] {
  if (typeof value === "string" && value) return [value];
  return strings(value);
}

/** Render current status totals from provider and runtime evidence. */
export function StatusMetrics({ snapshot, runtime, connected, selected, onSelect }: RuntimeProps & { selected: string; onSelect: (state: string) => void }) {
  const counts = statusCounts(snapshot, runtime, connected);
  const heartbeatOverdue = runtime?.available && !["Stopped", "Stopping"].includes(fieldText(runtime.status, "")) && !runtimeHealthy(runtime, connected);

  return <><section id="status-cards" className="metrics status-metrics" aria-label="Backlog summary">
    {visibleStatusTiles(counts).map(state => state === "Running" ? <SchedulingControlPanel key={state} initial={snapshot.scheduling_control} running={counts.get(state) ?? 0} selected={selected === state} onSelect={() => onSelect(state)} /> : <article key={state} className={`status-card ${state.toLowerCase().replaceAll(" ", "")}`}>
      <button type="button" className="status-card-select" aria-label={`Filter work items: ${state === "User Action Required" ? "Needs action" : displayWords(state)}`} aria-pressed={selected === state} onClick={() => onSelect(state)} />
      <p title={state === "User Action Required" ? state : undefined}>{state === "User Action Required" ? "Needs action" : displayWords(state)}</p>
      <strong>{displayNumber(counts.get(state) ?? 0)}</strong>
    </article>)}
  </section>
    {heartbeatOverdue && <p id="heartbeat-warning" className="notice" role="alert">Harness heartbeat overdue. Last heartbeat: {displayDate(runtime.heartbeat)}. Status counts reflect saved work-item records. Check Activity for connection details.</p>}
  </>;
}

type WindowKey = "1h" | "6h" | "24h";
type CompletedMode = "total" | "period";

interface ChartPoint extends JsonObject {
  end: string;
  counts: JsonObject;
}

function chartValue(bin: JsonObject, state: string, period: boolean): number | null {
  return numeric(period ? bin.completed_unique : object(bin.counts)[state]);
}

function StockChart({ state, bins, window, period = false, harness = false }: {
  state: string;
  bins: JsonObject[];
  window: JsonObject;
  period?: boolean;
  harness?: boolean;
}) {
  const values = bins.map(bin => chartValue(bin, state, period));
  const valid = values.filter((value): value is number => value !== null);
  const className = state.toLowerCase();
  const heading = period
    ? "Completed during each interval"
    : state === "Ready"
      ? "Ready recorded in backlog"
      : state === "Running"
        ? harness ? "Running (harness activity)" : "Running (published backlog)"
        : displayWords(state);

  if (!valid.length) return <article className={`stock-chart ${className}`}><h3>{heading}</h3><Empty>History unavailable</Empty></article>;

  const maximum = Math.max(1, ...valid);
  const start = timestamp(window.start);
  const end = timestamp(window.end);
  const x = (index: number) => {
    const at = timestamp(bins[index]?.end);
    if (start !== null && end !== null && end > start && at !== null) {
      return 8 + Math.max(0, Math.min(1, (at - start) / (end - start))) * 284;
    }
    return 8 + (bins.length < 2 ? 140 : index / (bins.length - 1) * 284);
  };
  const y = (value: number) => 92 - value / maximum * 76;
  const segments: string[] = [];
  values.forEach((value, index) => {
    if (value === null) return;
    segments.push(`${index > 0 && values[index - 1] !== null ? "L" : "M"}${x(index)},${y(value)}`);
  });

  const axis = (value: unknown) => {
    const parsed = timestamp(value);
    return parsed === null ? "Unknown" : new Date(parsed).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  };

  return <article className={`stock-chart ${className}`}>
    <h3>{heading}</h3>
    <svg viewBox="0 0 300 104" role="img" aria-label={`${displayWords(state)} items over time. ${valid.length} of ${bins.length} points available. Expand values for exact counts.`}>
      <path d="M8 92H292" className="chart-baseline" />
      <path d={segments.join(" ")} className="chart-line" />
      {values.map((value, index) => value === null ? null : <circle key={`${fieldText(bins[index]?.end)}-${index}`} cx={x(index)} cy={y(value)} r="2.5">
        <title>{`${fieldText(bins[index]?.end)}: ${displayNumber(value)}`}</title>
      </circle>)}
    </svg>
    <div className="chart-axis"><span>{axis(window.start)}</span><span>{axis(window.end)}</span></div>
    <p className="legend">0–{displayNumber(maximum)} items · {bins.length - valid.length} missing points</p>
    <details data-preserve-key={`chart:${state}:${period ? "period" : "total"}`}>
      <summary>Exact values (UTC)</summary>
      <ol className="chart-values">{bins.map((bin, index) => <li key={`${fieldText(bin.end)}-${index}`}>{fieldText(bin.end)}: {displayNumber(chartValue(bin, state, period))}</li>)}</ol>
    </details>
  </article>;
}

function PeriodMetric({ label, value }: { label: string; value: unknown }) {
  return <div><small>{label}</small><strong>{displayNumber(value)}</strong></div>;
}

/** Render lazy, filterable lifecycle history charts. */
export function LifecycleHistory({ snapshot, runtime, connected }: RuntimeProps) {
  const [windowKey, setWindowKey] = useState<WindowKey>("6h");
  const [completedMode, setCompletedMode] = useState<CompletedMode>("total");
  const [open, setOpen] = useState(false);
  const flow = object(snapshot.flow);
  const selectedWindow = object(object(flow.windows)[windowKey]);
  const historyBins = records(selectedWindow.bins);
  const reasons = strings(object(selectedWindow.coverage).reasons);
  const reasonLabels: Record<string, string> = {
    incomplete_or_ambiguous_history: "Some earlier statuses are missing or conflicting",
    missing_provider_history: "No status history is available",
    history_truncated: "Earlier history was omitted",
  };
  const windowLabels: Record<WindowKey, string> = { "1h": "1 hour", "6h": "6 hours", "24h": "24 hours" };
  const current = object(flow.current);

  return <details className="panel history-overview" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Status history</summary>
    {open && <>
    <div className="chart-heading">
      <div><h2>Status history</h2><p className="legend">Gaps indicate missing history.</p></div>
      <div className="chart-controls">
        <label>Window<select id="window" value={windowKey} onChange={event => setWindowKey(event.target.value as WindowKey)}>
          <option value="1h">1 hour</option><option value="6h">6 hours</option><option value="24h">24 hours</option>
        </select></label>
        <label>Completed<select value={completedMode} onChange={event => setCompletedMode(event.target.value as CompletedMode)}>
          <option value="total">Total</option><option value="period">During each interval</option>
        </select></label>
      </div>
    </div>
    <p id="flow-note" className="legend">{Object.keys(selectedWindow).length
      ? `Last ${windowLabels[windowKey]} · ${displayNumber(selectedWindow.bin_minutes)}-minute intervals · ${displayDate(selectedWindow.start)} – ${displayDate(selectedWindow.end)}${reasons.length ? ` · ${reasons.map(reason => reasonLabels[reason] ?? words(reason)).join("; ")}` : ""}`
      : "Status history unavailable."}</p>
    <div id="charts" className="charts">
      <StockChart state="Running" bins={historyBins} window={selectedWindow} />
      <StockChart state="Ready" bins={historyBins} window={selectedWindow} />
      <StockChart state="Waiting" bins={historyBins} window={selectedWindow} />
      <StockChart state="Blocked" bins={historyBins} window={selectedWindow} />
      <StockChart state="Completed" bins={historyBins} window={selectedWindow} period={completedMode === "period"} />
    </div>
    <div id="period-flows" className="period-flows">
      <PeriodMetric label="Items recorded Completed in period" value={selectedWindow.completed_unique} />
      <PeriodMetric label="Reopenings in this period" value={selectedWindow.reopenings} />
      {(numeric(current.unknown_count) ?? 0) > 0 && <p className="notice">{displayNumber(current.unknown_count)} items have an unknown status.</p>}
      <p className="legend">An item completed twice counts once in the period total.</p>
    </div></>}
  </details>;
}

interface NavigationProps {
  onNavigateToItem?: (itemId: string) => void;
}

function ItemLink({ itemId, children, onNavigateToItem, knownItemIds }: { itemId: string; children?: ReactNode; onNavigateToItem?: (itemId: string) => void; knownItemIds?: ReadonlySet<string> }) {
  const label = children ?? words(itemId);
  if (knownItemIds && !knownItemIds.has(itemId)) return <span>{label} <small>(not in current item list)</small></span>;
  if (!onNavigateToItem) return <span>{label}</span>;
  return <button type="button" className="queue-link" onClick={() => onNavigateToItem(itemId)}>{label}</button>;
}

function CompactText({ value, className, disclosureLabel }: { value: unknown; className?: string; disclosureLabel: string }) {
  const content = fieldText(value);
  if (content.length <= 240) return <p className={className}>{content}</p>;
  const preview = content.slice(0, 220).replace(/\s+\S*$/, "");
  return <div className={className}><p>{preview}…</p><details className="now-full-text"><summary>{disclosureLabel}</summary><p>{content}</p></details></div>;
}

function ActivityCard({ entry, onNavigateToItem, knownItemIds }: { entry: JsonObject; onNavigateToItem?: (itemId: string) => void; knownItemIds: ReadonlySet<string> }) {
  const itemId = typeof entry.item_id === "string" && entry.item_id ? entry.item_id : null;
  const live = object(entry.live);
  const progress = object(entry.progress);
  const latest = object(entry.latest);
  const observation = object(live.observation);
  const liveLabels: Record<string, string> = {
    live: "running when checked",
    not_live: "not running when checked",
    stale: "last check is out of date",
    unknown: "unknown",
    conflicting: "conflicting observations",
  };
  const actions = records(entry.actions);
  const decision = actions.find(action => action.kind === "Decision needed");
  const nextStep = decision && entry.next_step === decision.text ? "Answer the decision below" : fieldText(entry.next_step, "not recorded");
  const combinedReferences = [...strings(entry.evidence_refs), ...strings(latest.evidence_refs)];

  return <article className="now-card">
    <h4>{itemId
      ? <ItemLink itemId={itemId} onNavigateToItem={onNavigateToItem} knownItemIds={knownItemIds}>{fieldText(entry.title, words(itemId))}</ItemLink>
      : fieldText(entry.title, fieldText(entry.activity_id, "Activity"))}</h4>
    <div className="now-signals">
      {entry.recorded_state != null && <Badge>{`${fieldText(entry.recorded_state)} recorded`}</Badge>}
      <span className="legend">Live execution: {liveLabels[fieldText(live.state, "unknown")] ?? "unknown"}</span>
    </div>
    <p className="legend">Phase: {fieldText(entry.phase, "unknown")}{Object.keys(progress).length ? "" : " · Verified progress: unknown"}</p>
    {Object.keys(progress).length > 0 && <p className="now-progress">Verified progress: {fieldText(progress.verified_outcome ?? progress.label)} · {displayDuration(progress.age_seconds)} ago · {displayDate(progress.at)}</p>}
    <p className="now-summary">{fieldText(latest.summary ?? latest.label, "No meaningful update recorded.")}</p>
    {Object.keys(latest).length > 0 && <p className={entry.update_stale ? "now-stale" : "legend"}>{displayDuration(latest.age_seconds)} ago{entry.update_stale ? " · Stale update" : ""} · {displayDate(latest.at)}</p>}
    <CompactText value={`Next: ${nextStep}`} className="now-next" disclosureLabel="Full next step" />
    {actions.map((action, index) => <div key={`${fieldText(action.kind)}-${index}`} className="now-action">
      <strong>{fieldText(action.kind)} · {fieldText(action.actor)}</strong>
      <CompactText value={action.text} disclosureLabel={`Full ${fieldText(action.kind).toLowerCase()}`} />
      <EvidenceReferences references={evidenceValues(action.evidence_refs)} itemId={itemId ?? undefined} />
    </div>)}
    {records(entry.dependencies).length > 0 && <div className="now-dependencies"><strong>Dependencies</strong>{records(entry.dependencies).map((dependency, index) => {
      const dependencyId = fieldText(dependency.item_id);
      return <p key={`${dependencyId}-${index}`}><ItemLink itemId={dependencyId} onNavigateToItem={onNavigateToItem} knownItemIds={knownItemIds} /> — {fieldText(dependency.state)}</p>;
    })}</div>}
    {strings(entry.issues).map((issue, index) => <p key={`${issue}-${index}`} className="notice">{issue}</p>)}
    <details className="now-details" data-preserve-key={`now:${fieldText(entry.activity_id)}`}>
      <summary>Updates, progress &amp; sources</summary>
      {Array.isArray(latest.evidence) && latest.evidence.length === 0 && <p className="notice">No supporting evidence was recorded for this update.</p>}
      {latest.rationale != null && <p>Reason: {fieldText(latest.rationale)}</p>}
      {latest.disposition != null && <p>Update type: {words(latest.disposition)}</p>}
      {latest.expected_benefit != null && <p>Expected benefit: {fieldText(latest.expected_benefit)}</p>}
      <p>{Object.keys(progress).length
        ? `Verified progress: ${fieldText(progress.verified_outcome ?? progress.label)} · ${displayDate(progress.at)} (${displayDuration(progress.age_seconds)} ago)`
        : "Verified progress: unknown"}</p>
      {Object.keys(progress).length > 0 && <EvidenceReferences references={evidenceValues(progress.evidence_refs ?? progress.evidence)} itemId={itemId ?? undefined} />}
      {entry.provider_observed_at != null && <p>Backlog last checked {displayDate(entry.provider_observed_at)}</p>}
      {Object.keys(observation).length > 0 && <><p>Runtime observed by {fieldText(observation.actor)}: {displayDate(observation.at)} · {fieldText(observation.execution_id)}</p><EvidenceReferences references={evidenceValues(observation.evidence_refs)} itemId={itemId ?? undefined} /></>}
      <EvidenceReferences references={combinedReferences} itemId={itemId ?? undefined} />
    </details>
  </article>;
}

/** Render grouped current-work evidence. */
export function CurrentActivity({ snapshot, onNavigateToItem, embedded = false }: { snapshot: DashboardSnapshot; embedded?: boolean } & NavigationProps) {
  const className = embedded ? "activity-current now-panel" : "panel now-panel";
  if (snapshot.now == null) return <section id="happening-now" className={className} aria-labelledby="now-title"><h2 id="now-title">Current work</h2><Empty>Current activity could not be loaded.</Empty></section>;

  const data = object(snapshot.now);
  const knownItemIds = new Set(snapshot.items.map(item => item.item_id));
  const groups = object(data.groups);
  const labels: Record<string, string> = {
    "project delivery": "Project delivery",
    "harness/dashboard improvement": "Harness & dashboard",
    "operational maintenance": "Operational maintenance",
    unclassified: "Unclassified",
  };

  return <section id="happening-now" className={className} aria-labelledby="now-title">
    <h2 id="now-title">Current work</h2>
    <details className="evidence-details" data-preserve-key="now-rules">
      <summary>When an update is stale</summary>
      <p className="legend">Live: updated within 5 minutes. Out of date: last updated over an hour ago.</p>

    </details>
    {strings(data.notices).map((notice, index) => <p key={`${notice}-${index}`} className="notice">{notice}</p>)}
    {!Object.values(groups).some(value => records(value).length > 0) && <Empty>No current work.</Empty>}
    <div className="now-groups">{Object.entries(groups).map(([category, value]) => {
      const entries = records(value);
      if (!entries.length) return null;
      return <section key={category} className="now-group">
        <h3>{labels[category] ?? category} ({entries.length})</h3>
        {entries.slice(0, 3).map((entry, index) => <ActivityCard key={`${fieldText(entry.activity_id)}-${index}`} entry={entry} onNavigateToItem={onNavigateToItem} knownItemIds={knownItemIds} />)}
        {entries.length > 3 && <details className="now-more" data-preserve-key={`now-group:${category}`}>
          <summary>Show {entries.length - 3} more activities</summary>
          {entries.slice(3).map((entry, index) => <ActivityCard key={`${fieldText(entry.activity_id)}-${index + 3}`} entry={entry} onNavigateToItem={onNavigateToItem} knownItemIds={knownItemIds} />)}
        </details>}
      </section>;
    })}</div>
    <details className="now-history" data-preserve-key="now-history">
      <summary>Recent history · last 24 hours · {records(data.recent).length} recorded updates</summary>
      {!records(data.recent).length && <p className="legend">No recent outcomes or decisions recorded in the available evidence.</p>}
      {records(data.recent).map((event, index) => {
        const itemId = typeof event.item_id === "string" && event.item_id ? event.item_id : null;
        return <article key={`${fieldText(event.event_id, fieldText(event.at))}-${index}`} className="now-history-row">
          <p>{displayDate(event.at)} · {fieldText(event.title ?? event.activity_id, "Activity")}</p>
          <p>{words(event.disposition ?? event.status ?? event.kind)}: {fieldText(event.summary ?? event.label, "Recorded event")}</p>
          {event.rationale != null && <p className="legend">Reason: {fieldText(event.rationale)}</p>}
          {event.next_step != null && <p className="legend">Next: {fieldText(event.next_step)}</p>}
          {event.expected_benefit != null && <p className="legend">Expected benefit: {fieldText(event.expected_benefit)}</p>}
          {event.verified_outcome != null && <p className="legend">Verified outcome: {fieldText(event.verified_outcome)}</p>}
          {itemId && <ItemLink itemId={itemId} onNavigateToItem={onNavigateToItem} knownItemIds={knownItemIds} />}
          <EvidenceReferences references={evidenceValues(event.evidence_refs ?? event.evidence)} itemId={itemId ?? undefined} />
        </article>;
      })}
    </details>
  </section>;
}

function liveState(runtime: LiveActivity | null, connected: boolean): string {
  if (!runtime) return "Connecting to harness activity…";
  if (!runtime.available) return "No harness activity recorded for this project.";
  if (runtime.catching_up) return "Loading recorded activity…";
  const status = fieldText(runtime.status);
  if (["Stopped", "Stopping"].includes(status)) return status;
  if (!connected) return runtimeHealthy(runtime, connected)
    ? "Live connection reconnecting; last heartbeat remains current"
    : "Live connection unavailable; last heartbeat is stale";
  if (status === "Paused") return "Dispatch paused; current agents may finish";
  if (!runtimeHealthy(runtime, connected)) return "Live activity is stale; waiting for a current heartbeat";
  if (status === "Waiting for ready work") {
    const workingRoles = new Set(records(runtime.agents)
      .filter(agent => agent.status === "Working" && typeof agent.role === "string")
      .map(agent => agent.role));
    if (workingRoles.has("access")) return "The scheduling agent is checking ready items for the next assignment";
    if (workingRoles.has("merge")) return "The merge agent is checking completed work for delivery";
    return "No eligible work selected; waiting for the next check";
  }
  return status;
}

function liveFreshness(runtime: LiveActivity | null, connected: boolean, paused: boolean, now: number): string {
  if (paused) return "Display updates paused. Harness execution continues.";
  if (!runtime) return "Waiting for the first activity update.";
  if (!runtime.available) return "Activity will appear when a project-local harness starts.";
  if (runtime.status === "Stopped") return "Harness shutdown recorded. Waiting for another run.";
  const heartbeat = numeric(runtime.heartbeat);
  const interval = numeric(runtime.heartbeat_interval);
  if (heartbeat !== null) {
    const received = new Date(heartbeat * 1000).toLocaleTimeString();
    if (connected && runtime.heartbeat_current === true) return "Harness connected.";
    if (interval !== null && Math.max(0, now / 1000 - heartbeat) > 3 * interval) return `Heartbeat overdue · last received ${received}. Execution is unconfirmed.`;
    if (!connected) return `Reconnecting automatically · last current heartbeat received ${received}.`;
    return `Harness heartbeat current · received ${received}.`;
  }
  const lastActivity = numeric(runtime.last_activity);
  return `Last activity ${lastActivity === null ? "not recorded" : new Date(lastActivity * 1000).toLocaleTimeString()} · This run has no heartbeat; process health is not confirmed.`;
}

/** Render live harness status and recent progress. */
export function LiveActivityPanel({ snapshot, runtime, connected, onSelectItem, embedded = false }: { onSelectItem: (id: string) => void; snapshot: DashboardSnapshot; runtime: LiveActivity | null; connected: boolean; embedded?: boolean }) {
  const [paused, setPaused] = useState(false);
  const [displayed, setDisplayed] = useState<LiveActivity | null>(runtime);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!paused) setDisplayed(runtime);
  }, [paused, runtime]);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, []);

  const current = paused ? displayed : runtime;
  const agents = records(current?.agents);
  const [frozenChanges, setFrozenChanges] = useState<JsonObject[]>([]);
  const changes = records(object(snapshot.flow).status_changes);
  const events = [...records(current?.events), ...(paused ? frozenChanges : changes)]
    .sort((a, b) => (numeric(b.time) ?? 0) - (numeric(a.time) ?? 0));
  const content = <>
    <div className="activity-section-heading"><h2 id="live-title">Live updates</h2>
    <div className="live-heading"><button type="button" onClick={() => {
      if (!paused) { setDisplayed(runtime); setFrozenChanges(changes); }
      setPaused(!paused);
    }}>{paused ? "Resume updates" : "Pause updates"}</button></div></div>
    <p id="live-state" role="status">{liveState(current, connected)}</p>
    <p id="live-freshness" className="legend">{liveFreshness(current, connected, paused, now)}</p>
    <div id="live-agents" className="live-agents">{agents.map((agent, index) => <div key={`${fieldText(agent.invocation, fieldText(agent.item))}-${index}`} className="live-agent">
      <strong>{fieldText(agent.role)}: {numeric(current?.heartbeat) !== null ? "active at last heartbeat" : "last recorded as working"}</strong>
      {agent.item != null && <span>{words(agent.item)}</span>}{typeof agent.item === "string" && <ExecutionUsage snapshot={snapshot} runtime={current} connected={connected} itemId={agent.item} executionId={fieldText(agent.id)} />}
    </div>)}</div>
    <details id="live-history" className="live-history" open><summary>Recent progress</summary><ol id="live-events" className="live-events">
      {events.map(event => {
        const item = snapshot.items.find(row => row.item_id === event.item);
        const transition = typeof event.after === "string";
        return <li key={JSON.stringify([event.time, event.item, event.commit, event.text, event.after])} className="live-event">
          <span className="live-event-meta">{displayDate(event.time)}{event.role ? ` · ${fieldText(event.role)}` : ""}</span>
          {item ? <button type="button" className="item-link" onClick={() => onSelectItem(item.item_id)}>{item.title ?? item.item_id}</button>
            : event.item != null && <strong>{words(event.item)}</strong>}
          {transition && <strong>{displayWords(event.before)} → {displayWords(event.after)}</strong>}
          <p>{transition ? fieldText(event.reason, "Reason not recorded.") : fieldText(event.text, "Progress update recorded.")}</p>
        </li>;
      })}
      {!events.length && <li>No progress messages yet.</li>}
    </ol></details>
  </>;
  return embedded
    ? <section id="live-monitor" className="activity-live live-monitor" aria-labelledby="live-title">{content}</section>
    : <section id="live-monitor" className="panel live-monitor" aria-labelledby="live-title">{content}</section>;
}
