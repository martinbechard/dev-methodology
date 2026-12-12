// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// Responsibility: Reconcile daily and per-event operational usage in one accessible popup.
import { useRef, useState } from "react";
import { displayNumber, numeric, object, text, type JsonObject, type UsageRefresh } from "../model";
import { localOperationalUsage } from "../operationalUsage";

function tokens(value: unknown) { return numeric(value) === null ? "Unknown" : displayNumber(value); }
function dayLabel(value: unknown) { return value === "unallocated" ? "Date unknown" : text(value); }
function eventTime(value: unknown) {
  if (typeof value !== "string" || !Number.isFinite(Date.parse(value))) return "Time unknown";
  try { return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value)); }
  catch { return "Time unavailable"; }
}

function Bars({ rows, label }: { rows: { name: string; value: unknown }[]; label: string }) {
  const maximum = Math.max(1, ...rows.map(row => numeric(row.value) ?? 0));
  return <ol className="operational-bars" aria-label={label}>{rows.map((row, index) => <li key={index}>
    <span>{row.name}</span><strong>{tokens(row.value)} tokens</strong>
    <span className="operational-bar-track" aria-hidden="true"><span style={{ width: `${100 * (numeric(row.value) ?? 0) / maximum}%` }} /></span>
  </li>)}</ol>;
}

function retainedAge(lastSuccess: string) {
  const minutes = Math.max(0, Math.floor((Date.now() - Date.parse(lastSuccess)) / 60_000));
  if (minutes === 0) return "less than a minute ago";
  const formatter = new Intl.RelativeTimeFormat(undefined, { numeric: "always" });
  if (minutes < 60) return formatter.format(-minutes, "minute");
  if (minutes < 1440) return formatter.format(-Math.floor(minutes / 60), "hour");
  return formatter.format(-Math.floor(minutes / 1440), "day");
}

export function OperationalUsage({ value, refresh }: { value: unknown; refresh?: UsageRefresh }) {
  const data = localOperationalUsage(value);
  const { days, events } = data;
  const today = text(data.today, "");
  const [selected, setSelected] = useState("today");
  const [view, setView] = useState("table");
  const [sort, setSort] = useState("tokens");
  const dialog = useRef<HTMLDialogElement>(null);
  const current = days.find(day => day.day === today);
  const pending = refresh?.status === "pending";
  const failed = refresh?.status === "failed";
  const lastSuccess = refresh?.last_success_at;
  const available = Array.isArray(object(value).events) && (!failed || Boolean(lastSuccess) || events.length > 0);
  const emptyToday = available && current?.event_count === 0;
  const scope = selected === "today" ? today : selected;
  const visibleDays = days.filter(day => day.event_count !== 0 && (scope === "all" || day.day === scope));
  const visibleEvents = events.filter(event => scope === "all" || event.day === scope).sort((a, b) => sort === "tokens"
    ? (numeric(b.total_tokens) ?? -1) - (numeric(a.total_tokens) ?? -1)
    : text(b.timestamp, "").localeCompare(text(a.timestamp, "")));
  const emptyScope = available && visibleEvents.length === 0;
  const known = visibleEvents.map(row => numeric(row.total_tokens)).filter((v): v is number => v !== null);
  const total = known.length ? known.reduce((a, b) => a + b, 0) : visibleDays.length === 1 ? numeric(visibleDays[0].total_tokens) : null;
  const eventLabel = (row: JsonObject) => `${text(row.purpose)} · ${text(row.event_id).slice(0, 8)} · ${dayLabel(row.day)}`;
  return <>
    <div className="operational-topline">
      <span title="Operational Codex usage today, excluding Work-item calls">Operations today <strong data-testid="operational-total">{pending ? "Loading usage…" : emptyToday ? "No calls recorded" : available && current ? tokens(current.total_tokens) : "Unavailable"}</strong>{available && current && !emptyToday && <span className="muted"> tokens</span>}</span>
      {failed && <span role="status" className="muted" title={lastSuccess ? eventTime(lastSuccess) : undefined}>
        Refresh failed{lastSuccess && ` · updated ${retainedAge(lastSuccess)}`}
      </span>}
      <button type="button" aria-label="Open operational token usage" title="Operational token usage history" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19V5m0 14h16M8 16v-5m5 5V7m5 9v-8" fill="none" stroke="currentColor" strokeWidth="2" /></svg>
      </button>
    </div>
    <dialog ref={dialog} className="operational-dialog" aria-labelledby="operational-title">
      <div className="operational-heading"><h2 id="operational-title">Operational token usage</h2><button type="button" autoFocus onClick={() => dialog.current?.close()} aria-label="Close operational token usage" title="Close usage history">×</button></div>
      <p>Harness calls without a Work Item assignment. Cached input and reasoning output are included once in the total.</p>
      <div className="operational-controls">
        <label>Date scope <select value={selected} onChange={e => setSelected(e.target.value)}><option value="today">Today</option><option value="all">All retained history</option>{days.filter(day => day.day !== today).map(day => <option key={text(day.day)} value={text(day.day)}>{dayLabel(day.day)}</option>)}</select></label>
        <div role="group" aria-label="Usage view"><button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}>Table</button><button type="button" aria-pressed={view === "chart"} onClick={() => setView("chart")}>Chart</button></div>
        <label>Event order <select value={sort} onChange={e => setSort(e.target.value)}><option value="tokens">Highest tokens first</option><option value="recent">Newest first</option></select></label>
      </div>
      <p className="operational-summary" role="status">{emptyScope
        ? `No unassigned harness calls recorded ${scope === "all" ? "in retained history" : "for this date"}.`
        : pending ? "Loading operational usage, item totals, and budget estimates." : !available ? "Operational usage is unavailable." : <><strong>{tokens(total)} tokens</strong> · {visibleEvents.length} events</>}</p>
      {Boolean(data.catching_up) && <p role="status">Reading retained journals. Totals update as records arrive.</p>}
      {((failed && available) || (!refresh && Boolean(data.source_failed))) && <p role="alert">{lastSuccess
        ? `Usage refresh failed. Showing measurements from ${eventTime(lastSuccess)}.`
        : "A usage source could not be read. Showing retained measurements."}</p>}
      {available && !emptyScope && <><h3>Daily totals</h3>
      {view === "chart" ? <Bars label="Daily token trend" rows={visibleDays.map(row => ({ name: dayLabel(row.day), value: row.total_tokens }))} /> : <div className="operational-table-wrap"><table><thead><tr><th>Day</th><th>Tokens</th><th>Events</th></tr></thead><tbody>{visibleDays.map(row => <tr key={text(row.day)}><td>{dayLabel(row.day)}</td><td>{tokens(row.total_tokens)}</td><td>{text(row.event_count)}</td></tr>)}</tbody></table></div>}
      <h3>Events</h3>
      {visibleEvents.length > 0 && (view === "chart" ? <Bars label="Operational events by token use" rows={visibleEvents.map(row => ({ name: eventLabel(row), value: row.total_tokens }))} /> : <div className="operational-table-wrap"><table><thead><tr><th>Event</th><th>When</th><th>Tokens</th></tr></thead><tbody>{visibleEvents.map((row, index) => <tr key={`${row.event_id}:${row.day}:${index}`}><td><details><summary>{text(row.purpose)}</summary><p className="operational-identity">Event: {text(row.event_id)}</p><p>Outcome: {text(row.outcome)}</p><dl>{["input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"].filter(key => row[key] != null).map(key => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{tokens(row[key])}</dd></div>)}</dl>{Array.isArray(row.gaps) && row.gaps.length > 0 && <p>{row.gaps.join(". ")}</p>}</details></td><td>{eventTime(row.timestamp)}</td><td>{tokens(row.total_tokens)}</td></tr>)}</tbody></table></div>)}
      </>}
      {Array.isArray(data.gaps) && data.gaps.length > 0 && <details><summary>History coverage</summary><ul>{data.gaps.map((gap, i) => <li key={i}>{text(gap)}</li>)}</ul></details>}
    </dialog>
  </>;
}
