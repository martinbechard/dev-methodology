// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents filterable, paginated lifecycle timelines.

import { useMemo, useState } from "react";
import type { JsonObject } from "../model";
import { displayDate, displayDuration, displayWords, object, text } from "../model";
import { timestamp } from "../dashboard-model";
import { Empty, EvidenceReferences } from "./Common";

function eventTime(event: JsonObject): unknown {
  return event.at ?? event.occurred_at ?? event.committed_unix ?? event.finished_unix ?? event.started_unix ?? event.created_at;
}

function meaningfulEvent(event: JsonObject): boolean {
  if (event.stage !== "coordination") return true;
  return /decision|result|fail|block|correct|approv|resolv|verified|defer|cancel|priority_change/i.test(`${text(event.status, "")} ${text(event.kind, "")} ${typeof event.result === "string" ? event.result : ""}`);
}

function uniqueValues(events: JsonObject[], key: string): string[] {
  return [...new Set(events.map(event => text(event[key], "")).filter(Boolean))].sort();
}

/** Render filterable and paginated lifecycle events. */
export function Timeline({ events, scope = "detail", onSelectItem }: { events: JsonObject[]; scope?: string; onSelectItem?: (itemId: string) => void }) {
  const [mode, setMode] = useState("outcomes");
  const [item, setItem] = useState("");
  const [run, setRun] = useState("");
  const [attempt, setAttempt] = useState("");
  const [stage, setStage] = useState("");
  const [from, setFrom] = useState("");
  const [through, setThrough] = useState("");
  const [page, setPage] = useState(0);
  const unique = useMemo(() => {
    const seen = new Set<string>();
    return events.filter(event => { const signature = JSON.stringify(event); if (seen.has(signature)) return false; seen.add(signature); return true; });
  }, [events]);
  const ordered = useMemo(() => unique.map((event, index) => ({ event, index })).sort((a, b) => {
    const first = timestamp(eventTime(a.event)), second = timestamp(eventTime(b.event));
    return first === null ? (second === null ? a.index - b.index : 1) : second === null ? -1 : second - first || a.index - b.index;
  }), [unique]);
  const filtered = ordered.filter(({ event }) => {
    const when = timestamp(eventTime(event));
    const start = from ? new Date(`${from}T00:00:00`).getTime() : null;
    const endDate = through ? new Date(`${through}T00:00:00`) : null;
    if (endDate) endDate.setDate(endDate.getDate() + 1);
    return (scope !== "global" || mode === "all" || meaningfulEvent(event))
      && (!item || event.item_id === item) && (!run || text(event.run_id, "") === run)
      && (!attempt || text(event.attempt, "") === attempt) && (!stage || text(event.stage ?? event.kind ?? event.role, "") === stage)
      && (start === null || (when !== null && when >= start)) && (!endDate || (when !== null && when < endDate.getTime()));
  });
  const size = 50, pages = Math.max(1, Math.ceil(filtered.length / size)), currentPage = Math.min(page, pages - 1);
  const clear = () => { setMode("outcomes"); setItem(""); setRun(""); setAttempt(""); setStage(""); setFrom(""); setThrough(""); setPage(0); };
  const select = (setter: (value: string) => void, value: string) => { setter(value); setPage(0); };
  if (!events.length) return <Empty>No execution or status-change events were collected.</Empty>;
  return <div className="panel timeline">
    <div className="timeline-filters">
      {scope === "global" && <label>Show<select value={mode} onChange={event => select(setMode, event.target.value)}><option value="outcomes">Work outcomes & decisions</option><option value="all">All events</option></select></label>}
      {scope === "global" && uniqueValues(events, "item_id").length > 0 && <label>Items<select value={item} onChange={event => select(setItem, event.target.value)}><option value="">All items</option>{uniqueValues(events, "item_id").map(value => <option key={value}>{value}</option>)}</select></label>}
      {uniqueValues(events, "run_id").length > 0 && <label>Runs<select value={run} onChange={event => select(setRun, event.target.value)}><option value="">All runs</option>{uniqueValues(events, "run_id").map(value => <option key={value}>{value}</option>)}</select></label>}
      {uniqueValues(events, "attempt").length > 0 && <label>Attempts<select value={attempt} onChange={event => select(setAttempt, event.target.value)}><option value="">All attempts</option>{uniqueValues(events, "attempt").map(value => <option key={value}>{value}</option>)}</select></label>}
      {[...new Set(events.map(event => text(event.stage ?? event.kind ?? event.role, "")).filter(Boolean))].length > 0 && <label>Stages<select value={stage} onChange={event => select(setStage, event.target.value)}><option value="">All stages</option>{[...new Set(events.map(event => text(event.stage ?? event.kind ?? event.role, "")).filter(Boolean))].sort().map(value => <option key={value}>{value}</option>)}</select></label>}
      <label>From date<input type="date" value={from} onChange={event => select(setFrom, event.target.value)} /></label>
      <label>Through date<input type="date" value={through} onChange={event => select(setThrough, event.target.value)} /></label>
      <button type="button" onClick={clear}>Clear filters</button>
    </div>

    <div>{filtered.length === 0 ? <Empty>No events match these filters.</Empty> : filtered.slice(currentPage * size, (currentPage + 1) * size).map(({ event }, index) => {
      const execution = object(event.execution);
      const itemId = text(event.item_id, "");
      return <div className="event" key={`${JSON.stringify(event)}-${index}`}><time>{displayDate(eventTime(event))}</time><div><p>{text(event.label ?? event.summary, "Recorded event")}</p>{event.stage === "provider" ? (Boolean(event.reason) && <p className="muted">{text(event.reason)}</p>) : <p className="muted">{displayWords(event.stage ?? event.role ?? event.kind ?? "status")} · {event.status === "Running" ? "In progress" : displayWords(event.status ?? event.outcome ?? event.change ?? "recorded")}</p>}{scope === "global" && itemId && onSelectItem && <button className="queue-link" onClick={() => onSelectItem(itemId)}>{itemId.replaceAll("-", " ")}</button>}{Boolean(event.run_id ?? event.attempt ?? event.operation_id) && <details className="evidence-details"><summary>Execution details</summary><p className="detail-id">Run: {text(event.run_id, "Not recorded")} · Attempt: {text(event.attempt, "Not recorded")}</p>{Boolean(event.operation_id) && <p className="detail-id">Operation: {text(event.operation_id)}</p>}</details>}{Object.keys(execution).length > 0 && <p className="legend">Execution: {displayWords(execution.status)} · Started {displayDate(execution.started_at)} · Finished {displayDate(execution.finished_at)} · {displayDuration(execution.elapsed_seconds)}</p>}<EvidenceReferences references={event.evidence_refs ?? event.evidence ?? (event.commit ? [`commit:${event.commit}`] : [])} itemId={itemId || undefined} /></div></div>;
    })}</div>
    <div className="timeline-navigation"><button disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Previous</button><span className="legend" aria-live="polite">{filtered.length ? currentPage * size + 1 : 0}–{Math.min((currentPage + 1) * size, filtered.length)} of {filtered.length} events · Page {currentPage + 1} of {pages}</span><button disabled={currentPage === pages - 1} onClick={() => setPage(currentPage + 1)}>Next</button>{events.length !== unique.length && <p className="legend">{events.length - unique.length} identical duplicate records hidden. Different stages and outcomes remain separate.</p>}</div>
  </div>;
}
