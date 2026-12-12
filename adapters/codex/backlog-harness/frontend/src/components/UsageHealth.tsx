// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents model usage attribution and evidence-source health.

import { useState, type ReactNode } from "react";
import type { DashboardSnapshot, JsonObject } from "../model";
import { displayDate, displayDuration, displayNumber, displayWords, numeric, object, path, records, strings, text } from "../model";
import { Empty, EvidenceReferences, Facts } from "./Common";

type UsageGrouping = "item" | "stage" | "model";

const periods = [
  ["1h", "Last 1 hour"],
  ["6h", "Last 6 hours"],
  ["24h", "Last 24 hours"],
  ["7d", "Last 7 days"],
  ["all", "All retained history"],
] as const;

function scalar(value: unknown, fallback = "Unknown"): string {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? text(value, fallback)
    : fallback;
}

function itemId(row: JsonObject): string | undefined {
  return typeof row.item_id === "string" && row.item_id ? row.item_id : undefined;
}

function UsageItem({ value, onSelectItem, knownItemIds, fallback = "Not recorded" }: { value: unknown; onSelectItem?: (itemId: string) => void; knownItemIds: ReadonlySet<string>; fallback?: string }) {
  const id = typeof value === "string" && value ? value : null;
  if (!id) return <>{fallback}</>;
  if (!knownItemIds.has(id)) return <>{id} <small>(not in current item list)</small></>;
  return onSelectItem ? <button type="button" className="queue-link" onClick={() => onSelectItem(id)}>{id}</button> : <>{id}</>;
}

function isoDate(value: unknown, fallback: string): string {
  const date = new Date(typeof value === "number" ? value * 1000 : String(value ?? ""));
  return Number.isNaN(date.getTime()) ? fallback : date.toISOString();
}

function percentage(value: unknown, digits = 1): string {
  const amount = numeric(value);
  return amount === null ? "Unknown" : `${(amount * 100).toFixed(digits)}%`;
}

function sumUsage(rows: JsonObject[], metric: string): number | null {
  const values = rows.map(row => numeric(path(row, "usage", metric))).filter((value): value is number => value !== null);
  return values.length ? values.reduce((total, value) => total + value, 0) : null;
}

function Table({ label, headings, rows: tableRows }: { label: string; headings: string[]; rows: ReactNode[][] }) {
  return <div className="table-scroll"><table aria-label={label}><thead><tr>{headings.map(heading => <th key={heading} scope="col">{heading}</th>)}</tr></thead><tbody>
    {tableRows.map((row, rowIndex) => <tr key={rowIndex}>{row.map((value, columnIndex) => <td key={`${rowIndex}-${headings[columnIndex] ?? columnIndex}`}>{value}</td>)}</tr>)}
  </tbody></table></div>;
}

function Metric({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return <article><p>{label}</p><strong>{value}</strong>{note !== undefined && <small>{note}</small>}</article>;
}

function Evidence({ row, includeDelivery = false }: { row: JsonObject; includeDelivery?: boolean }) {
  const references = [row.evidence_ref, ...(includeDelivery ? strings(row.delivery_evidence_refs) : [])].filter(value => typeof value === "string");
  return references.length ? <EvidenceReferences references={references} itemId={itemId(row)} /> : <>No source link available</>;
}

function ContributionDetail({ group, usageRecords, grouping, onSelectItem, knownItemIds }: { group: JsonObject; usageRecords: JsonObject[]; grouping: UsageGrouping; onSelectItem?: (itemId: string) => void; knownItemIds: ReadonlySet<string> }) {
  const ids = new Set(strings(group.record_ids));
  const selected = usageRecords.filter(row => typeof row.record_id === "string" && ids.has(row.record_id));
  const optional = [
    { label: "Model", available: selected.some(row => typeof row.model === "string" && row.model), render: (row: JsonObject) => scalar(row.model) },
    { label: "Completed", available: selected.some(row => numeric(row.completed_unix) !== null), render: (row: JsonObject) => displayDate(row.completed_unix) },
    { label: "Model execution", available: selected.some(row => typeof row.execution_outcome === "string" && !["unknown", "pending"].includes(row.execution_outcome)), render: (row: JsonObject) => displayWords(row.execution_outcome) },
    { label: "Recorded stage result", available: selected.some(row => typeof row.attempt_outcome === "string" && row.attempt_outcome !== "unknown"), render: (row: JsonObject) => displayWords(row.attempt_outcome) },
    { label: "Delivery", available: selected.some(row => typeof row.delivery === "string" && row.delivery !== "unknown"), render: (row: JsonObject) => displayWords(row.delivery) },
  ];
  const available = optional.filter(column => column.available);
  const unavailable = optional.filter(column => !column.available).map(column => column.label);
  const key = scalar(group.key, "Unidentified contribution");
  return <details className="usage-drilldown" data-preserve-key={`usage:${grouping}:${key}`}>
    <summary>{key}</summary>
    <Table label={`${key} usage contributions`} headings={["Contribution", ...available.map(column => column.label), "Input", "Output"]} rows={selected.map(row => {
      const parts = [displayWords(row.stage), displayWords(row.measurement_status)];
      if (row.attempt !== null && row.attempt !== undefined) parts.unshift(`Attempt ${scalar(row.attempt)}`);
      return [<div>{itemId(row) && <strong><UsageItem value={itemId(row)} onSelectItem={onSelectItem} knownItemIds={knownItemIds} /></strong>}<p className="detail-id">{parts.join(" · ")}</p><Evidence row={row} /></div>, ...available.map(column => column.render(row)), displayNumber(path(row, "usage", "input_tokens")), displayNumber(path(row, "usage", "output_tokens"))];
    })} />
    {unavailable.length > 0 && <p className="legend">{unavailable.join(", ")} {unavailable.length === 1 ? "is" : "are"} not recorded for these records.</p>}
  </details>;
}

interface AttemptGroup {
  key: string;
  attempt: string;
  stage: string;
  outcome: string;
  delivery: string;
  rows: JsonObject[];
}

function attemptGroups(usageRecords: JsonObject[]): AttemptGroup[] {
  const grouped = new Map<string, AttemptGroup>();
  for (const row of usageRecords) {
    const attempt = row.retry === true ? "Retry" : row.retry === false ? "First attempt" : "Attempt unknown";
    const stage = scalar(row.stage, "Unknown stage");
    const outcome = scalar(row.attempt_outcome, "Unknown outcome");
    const delivery = scalar(row.delivery, "unknown");
    const key = JSON.stringify([attempt, stage, outcome, delivery]);
    const group = grouped.get(key) ?? { key, attempt, stage, outcome, delivery, rows: [] };
    group.rows.push(row);
    grouped.set(key, group);
  }
  return [...grouped.values()];
}

function AttemptDetail({ group, onSelectItem, knownItemIds }: { group: AttemptGroup; onSelectItem?: (itemId: string) => void; knownItemIds: ReadonlySet<string> }) {
  return <details className="usage-drilldown" data-preserve-key={`attempts:${group.key}`}>
    <summary>Inspect {group.rows.length} contributing {group.rows.length === 1 ? "turn" : "turns"}</summary>
    <Table label={`${group.stage} contributing turns`} headings={["Work item", "Stage", "Input", "Output", "Evidence"]} rows={group.rows.map(row => [itemId(row) ? <UsageItem value={itemId(row)} onSelectItem={onSelectItem} knownItemIds={knownItemIds} /> : displayWords(row.stage), displayWords(row.stage), displayNumber(path(row, "usage", "input_tokens")), displayNumber(path(row, "usage", "output_tokens")), <Evidence row={row} includeDelivery />])} />
  </details>;
}

function GapTable({ rows: gapRows, label, onSelectItem, knownItemIds }: { rows: JsonObject[]; label: string; onSelectItem?: (itemId: string) => void; knownItemIds: ReadonlySet<string> }) {
  return <Table label={label} headings={["Work item", "Execution", "Turn", "Affected metric", "Evidence"]} rows={gapRows.map(row => [
    <UsageItem value={row.item_id} onSelectItem={onSelectItem} knownItemIds={knownItemIds} />, scalar(row.execution_id, "Not recorded"), scalar(row.turn_id, "Not recorded"), scalar(row.affected_metric, "Usage"), <Evidence row={row} />,
  ])} />;
}

function UsageWindow({ usage, window: selectedWindow, grouping, setGrouping, onSelectItem, knownItemIds }: { usage: JsonObject; window: JsonObject; grouping: UsageGrouping; setGrouping: (value: UsageGrouping) => void; onSelectItem?: (itemId: string) => void; knownItemIds: ReadonlySet<string> }) {
  const usageRecords = records(selectedWindow.records);
  const coverage = object(selectedWindow.coverage);
  const totals = object(selectedWindow.totals);
  const retention = object(usage.retention);
  const measured = numeric(coverage.measured);
  const recordedZero = numeric(coverage.recorded_zero);
  const coverageNumerator = measured === null && recordedZero === null ? null : (measured ?? 0) + (recordedZero ?? 0);
  const cached = object(path(selectedWindow, "subset_coverage", "cached_input"));
  const reasoning = object(path(selectedWindow, "subset_coverage", "reasoning_output"));
  const consumerGroups = records(path(selectedWindow, "breakdowns", grouping));
  const attempts = attemptGroups(usageRecords);
  const hasAttempt = usageRecords.some(row => typeof row.retry === "boolean");
  const hasOutcome = usageRecords.some(row => typeof row.attempt_outcome === "string" && row.attempt_outcome !== "unknown");
  const hasDelivery = usageRecords.some(row => typeof row.delivery === "string" && row.delivery !== "unknown");
  const unavailableAttribution = [!hasAttempt && "first-attempt or retry identity", !hasOutcome && "recorded stage result", !hasDelivery && "verified delivery"].filter((value): value is string => Boolean(value));
  const durationRows = records(path(selectedWindow, "durations", "items"));
  const hasAccumulated = durationRows.some(row => numeric(row.accumulated_execution_seconds) !== null);
  const hasElapsed = durationRows.some(row => numeric(row.recorded_stage_span_seconds) !== null);
  const hasWaits = durationRows.some(row => records(row.recorded_waits).length > 0);
  const unavailableTiming = [!hasAccumulated && "accumulated model execution", !hasElapsed && "recorded stage span", !hasWaits && "waiting intervals"].filter((value): value is string => Boolean(value));
  const gaps = records(selectedWindow.gaps);
  const gapGroups = new Map<string, JsonObject[]>();
  for (const gap of gaps) {
    const cause = scalar(gap.cause, "Unknown cause");
    gapGroups.set(cause, [...(gapGroups.get(cause) ?? []), gap]);
  }
  const unallocated = records(selectedWindow.unallocated_records);

  return <>
    <section className="metrics usage-metrics" aria-label="Selected model usage">
      <Metric label="Measured input" value={displayNumber(totals.input_tokens)} note="Cached input is included" />
      <Metric label="Generated output" value={displayNumber(totals.output_tokens)} note="Reasoning output is included" />
      <Metric label="Known total" value={displayNumber(totals.total_tokens)} note="Recorded input and output tokens" />
      <Metric label="Executions with usage recorded" value={numeric(coverage.percentage) === null ? "Unknown" : percentage(coverage.percentage, 0)} note={`${displayNumber(coverageNumerator)} with token counts / ${displayNumber(coverage.eligible)} model executions`} />
    </section>
    {coverage.complete_population !== true && <p className="notice">We cannot calculate the percentage measured because some execution records are unavailable or unverified. See Data health for source problems.</p>}
    {(numeric(selectedWindow.unallocated_turns) ?? 0) > 0 && <p className="notice">{displayNumber(selectedWindow.unallocated_turns)} turns have no precise completion time. To see them, select All retained history.</p>}
    {retention.coverage_known !== true && <p className="notice">{retention.earliest_available ? `Earliest retained model-usage event: ${displayDate(retention.earliest_available)}. ` : ""}{scalar(retention.impact, "The retained-history start is unknown.")}</p>}

    <section className="panel report"><h3>Usage recording status</h3><p className="legend">Coverage counts executions that called a model.</p>
      <div className="mini-metrics">{(["measured", "recorded_zero", "partial", "missing", "ambiguous", "not_applicable"] as const).map(key => <Metric key={key} label={key === "not_applicable" ? "No model call" : displayWords(key)} value={displayNumber(coverage[key])} />)}</div>
      <details className="coverage-issue"><summary>Inspect {displayNumber(records(coverage.details).length)} execution records</summary>
        <Table label="Execution records" headings={["Item", "Execution or task", "State", "Evidence"]} rows={records(coverage.details).map(row => [<UsageItem value={row.item_id} onSelectItem={onSelectItem} knownItemIds={knownItemIds} />, scalar(row.execution_id ?? row.stage, "Task without a model call"), displayWords(row.status), <EvidenceReferences references={row.evidence_refs} itemId={itemId(row)} />])} />
      </details>
    </section>

    <section className="panel report"><h3>Cached input and reasoning output</h3><p className="legend">Totals include cached input and reasoning tokens.</p>
      <div className="mini-metrics">
        <Metric label="Cached input tokens" value={displayNumber(cached.amount)} />
        <Metric label="Cached / measured input" value={numeric(cached.ratio) === null ? "Unknown" : `${percentage(cached.ratio)} · ${displayWords(cached.ratio_scope)}`} />
        <Metric label="Records with cached-token counts" value={`${displayNumber(cached.measured_records)} / ${displayNumber(cached.eligible_records)} records`} />
        <Metric label="Reasoning tokens" value={displayNumber(reasoning.amount)} />
        <Metric label="Reasoning / measured output" value={numeric(reasoning.ratio) === null ? "Unknown" : `${percentage(reasoning.ratio)} · ${displayWords(reasoning.ratio_scope)}`} />
        <Metric label="Records with reasoning-token counts" value={`${displayNumber(reasoning.measured_records)} / ${displayNumber(reasoning.eligible_records)} records`} />
      </div>
    </section>

    <section className="panel report"><div className="usage-section-heading"><h3>Largest consumers</h3><label>Rank by <select aria-label="Rank largest consumers by" value={grouping} onChange={event => setGrouping(event.target.value as UsageGrouping)}><option value="item">Work item</option><option value="stage">Stage</option><option value="model">Model</option></select></label></div>
      <p className="legend">Percentages use measured tokens.</p>
      <Table label={`Largest consumers by ${grouping}`} headings={[grouping === "item" ? "Work item" : grouping === "stage" ? "Stage" : "Model", "Known total", "Share", "Input", "Output", "Executions", "Missing"]} rows={consumerGroups.map(group => [<ContributionDetail group={group} usageRecords={usageRecords} grouping={grouping} onSelectItem={onSelectItem} knownItemIds={knownItemIds} />, displayNumber(group.total_tokens), percentage(group.share), displayNumber(group.input_tokens), displayNumber(group.output_tokens), displayNumber(group.execution_count), displayNumber(group.missing_measurement_count)])} />
    </section>

    <section className="panel report"><h3>Attempts, outcomes, and delivery</h3>
      <Table label="Attempts, outcomes, and delivery" headings={["Contributions", ...(hasAttempt ? ["Attempt"] : []), "Stage", ...(hasOutcome ? ["Recorded stage result"] : []), ...(hasDelivery ? ["Delivery"] : []), "Input", "Output", "Executions"]} rows={attempts.map(group => [<AttemptDetail group={group} onSelectItem={onSelectItem} knownItemIds={knownItemIds} />, ...(hasAttempt ? [group.attempt] : []), group.stage, ...(hasOutcome ? [displayWords(group.outcome)] : []), ...(hasDelivery ? [displayWords(group.delivery)] : []), displayNumber(sumUsage(group.rows, "input_tokens")), displayNumber(sumUsage(group.rows, "output_tokens")), displayNumber(new Set(group.rows.flatMap(row => typeof row.execution_id === "string" ? [row.execution_id] : [])).size)])} />
      {unavailableAttribution.length > 0 && <details className="coverage-issue"><summary>{unavailableAttribution.length} attempt details are missing for these records</summary><p className="legend">{unavailableAttribution.join(", ")} could not be determined from these records. You can inspect the individual turns above.</p></details>}
    </section>

    <section className="panel report"><h3>Where recorded time went</h3><p className="legend">Model time adds parallel runs. Elapsed time measures wall-clock time.</p>
      <Table label="Recorded execution, stage, and wait durations" headings={["Work item", ...(hasAccumulated ? ["Total model time"] : []), ...(hasElapsed ? ["Stage elapsed time"] : []), ...(hasWaits ? ["Recorded waits"] : []), "Start and finish records"]} rows={durationRows.map(row => {
        const waits = records(row.recorded_waits);
        const missingBoundaries = strings(row.missing_boundaries);
        return [<UsageItem value={row.item_id} onSelectItem={onSelectItem} knownItemIds={knownItemIds} fallback="No work item recorded" />, ...(hasAccumulated ? [displayDuration(row.accumulated_execution_seconds)] : []), ...(hasElapsed ? [displayDuration(row.recorded_stage_span_seconds)] : []), ...(hasWaits ? [waits.length ? waits.map(wait => `${displayWords(wait.from_stage)} to ${displayWords(wait.to_stage)}: ${displayDuration(wait.seconds)}`).join("; ") : "No recorded interval"] : []), <details className="coverage-issue"><summary>{missingBoundaries.length ? `${missingBoundaries.length} missing start or finish times` : `${displayNumber(row.lifecycle_event_count)} status events with start or finish times`}</summary>{missingBoundaries.length > 0 && <p className="legend">{missingBoundaries.join(", ")}</p>}</details>];
      })} />
      {unavailableTiming.length > 0 && <details className="coverage-issue"><summary>{unavailableTiming.length} time measurements are unavailable</summary><p className="legend">{unavailableTiming.join(", ")} cannot be calculated because start or finish times are missing.</p></details>}
      <p className="legend">{displayNumber(path(selectedWindow, "durations", "non_model_testing", "executions"))} test tasks did not call a model and are excluded from model usage.</p>
    </section>

    <section className="panel report"><h3>Selected-period gaps ({displayNumber(gaps.length)})</h3>
      {gapGroups.size === 0 && <Empty>No missing measurements were reported for this period.</Empty>}
      {[...gapGroups].map(([cause, rowsForCause]) => <details key={cause} className="coverage-issue"><summary>{displayWords(cause)} ({rowsForCause.length})</summary><GapTable rows={rowsForCause} label={`${displayWords(cause)} measurement gaps`} onSelectItem={onSelectItem} knownItemIds={knownItemIds} /></details>)}
    </section>

    {unallocated.length > 0 && <section className="panel report"><h3>Records with no completion date ({unallocated.length})</h3><p className="legend">These records have no precise completion time. They appear under All retained history but cannot be included in a date range.</p><details className="coverage-issue"><summary>Inspect undated records</summary><GapTable rows={unallocated} label="Undated records" onSelectItem={onSelectItem} knownItemIds={knownItemIds} /></details></section>}
  </>;
}

/** Render attributable usage, timing, and coverage details. */
export function UsageSection({ snapshot, onSelectItem }: { snapshot: DashboardSnapshot; onSelectItem?: (itemId: string) => void }) {
  const [period, setPeriod] = useState("24h");
  const [grouping, setGrouping] = useState<UsageGrouping>("item");
  const usageValue = snapshot.usage;
  if (!usageValue || Object.keys(object(usageValue)).length === 0) return <section><h2>Usage</h2><Empty>Usage data could not be loaded.</Empty></section>;
  const usage = object(usageValue);
  const selectedWindow = object(path(usage, "windows", period));
  const periodData = object(selectedWindow.period);
  const knownItemIds = new Set(snapshot.items.map(item => item.item_id));

  return <section aria-labelledby="usage-title"><div className="section-intro usage-heading"><div><h2 id="usage-title">Usage</h2></div><div className="usage-controls">
    <label>Repository <select aria-label="Usage repository" disabled value="repository"><option value="repository">{scalar(usage.repository, "Current repository")}</option></select></label>
    <label>Period <select id="usage-period" aria-label="Usage period" value={period} onChange={event => setPeriod(event.target.value)}>{periods.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
  </div></div>
    {Object.keys(selectedWindow).length === 0 ? <Empty>The selected usage period is unavailable.</Empty> : <><p className="evidence-note">Completed turns from {periodData.start ? isoDate(periodData.start, "an unknown start") : "the earliest retained event"} through {isoDate(periodData.end, "an unknown end")} · UTC · includes both endpoints · {displayNumber(records(selectedWindow.records).length)} selected records</p><UsageWindow usage={usage} window={selectedWindow} grouping={grouping} setGrouping={setGrouping} onSelectItem={onSelectItem} knownItemIds={knownItemIds} /></>}
  </section>;
}

function SourceTable({ sourceRows, label, healthy }: { sourceRows: JsonObject[]; label: string; healthy: boolean }) {
  const headings = healthy
    ? ["Data source", "Last attempted", "Last successful", "Latest event", "Records"]
    : ["Data source", "Last attempted", "Last successful", "Latest event", "Affected answers", "Issue and action"];
  return <Table label={label} headings={headings} rows={sourceRows.map(source => {
    const identity = `${scalar(source.label, "Evidence source")} · ${scalar(source.source_id, "identity unknown")}`;
    if (healthy) return [identity, displayDate(source.last_attempt), displayDate(source.last_success), displayDate(source.latest_source_event), displayNumber(source.record_count ?? source.retained_logs)];
    const issue = [typeof source.failure === "string" ? source.failure : "", typeof source.diagnostic_action === "string" ? source.diagnostic_action : ""].filter(Boolean);
    return [identity, displayDate(source.last_attempt), displayDate(source.last_success), displayDate(source.latest_source_event), strings(source.affected_sections).join(", ") || "Not recorded", issue.length ? `${issue[0]}${issue[1] ? ` Action: ${issue[1]}` : ""}` : "No operator action required."];
  })} />;
}

function AttentionSources({ result, group }: { result: string; group: JsonObject[] }) {
  const [open, setOpen] = useState(group.length <= 5);
  const explanation = result === "partial"
    ? "Some records are still loading or have missing information."
    : result === "failed_retained"
      ? "The latest attempt failed; values remain from the source's recorded prior success."
      : "These sources could not be read, so usage figures are incomplete.";
  return <details className="panel report source-attention" data-preserve-key={`health:${result}`} open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{displayWords(result)} sources ({group.length})</summary>
    <p className="legend">{explanation}</p>
    <SourceTable sourceRows={group} label={`${displayWords(result)} evidence sources`} healthy={false} />
  </details>;
}

/** Render evidence-source freshness and collection failures. */
export function DataHealthSection({ snapshot }: { snapshot: DashboardSnapshot }) {
  const usage = object(snapshot.usage);
  const sources = records(usage.sources);
  const attention = sources.filter(source => source.result !== "success");
  const healthy = sources.filter(source => source.result === "success");
  const attentionGroups = new Map<string, JsonObject[]>();
  for (const source of attention) {
    const result = scalar(source.result, "unknown");
    attentionGroups.set(result, [...(attentionGroups.get(result) ?? []), source]);
  }
  const retention = object(usage.retention);
  const provider = object(usage.provider_event_history);

  return <section aria-labelledby="data-health-title"><div className="section-intro"><h2 id="data-health-title">Data health{attention.length ? ` (${attention.length})` : ""}</h2></div>
    {snapshot.collection_result === "failed_retained" && <p className="notice">The latest dashboard collection failed at {displayDate(snapshot.collection_attempted_at)}. Displayed values retain their prior success timestamps.</p>}
    {[...attentionGroups].map(([result, group]) => <AttentionSources key={result} result={result} group={group} />)}
    <details className="panel report source-list" data-preserve-key="healthy-sources"><summary>Successfully read sources ({healthy.length})</summary><SourceTable sourceRows={healthy} label="Successfully read evidence sources" healthy /></details>
    <section className="panel report"><h3>History coverage</h3><Facts entries={[
      ["Earliest retained model event", displayDate(retention.earliest_available)],
      ["Exact model-history start", retention.coverage_known === true ? displayDate(retention.exact_start) : "Unknown"],
      ["Usage impact", scalar(retention.impact)],
      ["Work-item event-list limit", scalar(provider.limit)],
      ["Work-item event list truncated", provider.truncated ? "Yes" : "No"],
      ["Event-list impact", scalar(provider.impact)],
    ]} /></section>
  </section>;
}
