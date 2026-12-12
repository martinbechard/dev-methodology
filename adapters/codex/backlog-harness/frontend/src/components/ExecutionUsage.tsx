// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// Responsibility: Shows current-execution usage with one local clock for the dashboard.
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { runtimeHealthy } from "../dashboard-model";
import { displayDate, displayNumber, numeric, object, records, text, type DashboardSnapshot, type JsonObject, type LiveActivity } from "../model";

const Clock = createContext(0);

/** One page clock updates elapsed labels without network requests or per-row timers. */
export function ExecutionClock({ children }: { children: ReactNode }) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) setNow(Date.now() / 1000); }, 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <Clock.Provider value={now}>{children}</Clock.Provider>;
}

function elapsed(seconds: number): string {
  const value = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(value / 3600), minutes = Math.floor(value % 3600 / 60);
  return `${hours ? `${hours}h ` : ""}${minutes}m ${value % 60}s`;
}

const gapLabels: Record<string, string> = {
  stale_pricing: "Saved cost estimates need to be recalculated. Measured token totals remain available.",
  missing_model_rate: "The model has no verified price in the rate table.",
  missing_long_context_rate: "The model's long-context price is not in the rate table.",
  incomplete_pricing_telemetry: "Some calls lack the usage detail needed for pricing.",
  unobserved_descendant_usage: "Child-thread usage has not been verified; totals cover the observed root-thread turns.",
  incomplete_thread_telemetry: "A participating thread has not yet reported usage.",
  incomplete_token_telemetry: "Some token measurements are incomplete.",
  counter_reset_or_out_of_order: "A usage counter changed unexpectedly; totals may be incomplete.",
  catching_up: "Usage records are still being read.",
  malformed_usage_record: "A usage record could not be read.",
  linked_usage_unavailable: "The local usage records for this execution could not be read.",
  missing_execution_thread_binding: "This execution has not yet reported its thread identity.",
  missing_execution_start: "This execution has no recorded start time.",
  inherited_thread_boundary_unavailable: "A child thread has not reported where its own execution begins.",
  no_usage_events: "No token measurement has arrived for this execution yet.",
  missing_execution_boundary: "Some execution start or finish times are missing.",
  incomplete_history_sources: "Some retained history is still loading or unavailable.",
};

type UsageProps = {
  snapshot: DashboardSnapshot; runtime: LiveActivity | null; connected: boolean; itemId: string;
  detailed?: boolean; executionId?: string;
};

/** One item total is shared by the list and detail, independently of lifecycle. */
export function ItemUsage({ snapshot, runtime, connected, itemId, detailed = false }: UsageProps) {
  const now = useContext(Clock);
  const row = records(snapshot.item_usage).find(value => value.item_id === itemId);
  if (!row && snapshot.usage_refresh?.status === "pending") {
    return detailed ? <p className="legend">Loading item usage and budget estimates…</p> : null;
  }
  if (!row) return <p className="legend">Usage history unavailable</p>;
  if (row.measurement_status === "no_execution_recorded") return <p className="legend">No execution recorded</p>;
  const activeIds = Array.isArray(row.active_execution_ids) ? row.active_execution_ids : [];
  const live = runtimeHealthy(runtime, connected) && records(runtime?.agents).some(agent => agent.item === itemId && activeIds.includes(agent.id));
  const duration = numeric(row.duration_seconds), observed = numeric(row.observed_at);
  const value = duration === null ? null : duration + (live && observed !== null ? Math.max(0, now - observed) : 0);
  const tokens = numeric(row.tokens), cost = numeric(row.cost_usd);
  const gaps = Array.isArray(row.gaps) ? row.gaps.filter((gap): gap is string => typeof gap === "string") : [];
  const explanation = [...new Set(gaps.map(gap => gapLabels[gap] ?? "Usage coverage is incomplete."))].join(" ");
  const noMeasurements = tokens === null && cost === null && duration === null;
  return <div className="execution-usage item-usage" data-usage-item={itemId}>
    {noMeasurements ? <span>Usage history unavailable</span> : <div className="execution-usage-values" title={text(row.scope)}>
      <span className="execution-elapsed">{value === null ? "Duration unavailable" : `${elapsed(value)} execution`}{live && " · live"}</span>
      <span className="execution-tokens">{tokens === null ? "Tokens unavailable" : `${displayNumber(tokens)} tokens`}</span>
      <span className="execution-cost" title="Standard API-equivalent estimate in USD, not an actual billed charge. Tool fees excluded.">{cost === null ? "Cost unavailable" : `≈ ${new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 4, maximumFractionDigits: 4 }).format(cost)} USD · API-equivalent`}</span>
    </div>}
    {detailed && <details className="evidence-details"><summary>Usage calculation</summary>
      <p>{text(row.scope)}</p>
      <p>{displayNumber(row.execution_count)} recorded {row.execution_count === 1 ? "execution" : "executions"}. Cached input is part of input tokens; reasoning is part of output tokens. Each is counted once.</p>
      {explanation && <p>{explanation}</p>}
      <p>Totals cover retained attributable records. Older deleted or unlinked history cannot be recovered from an item's status. Missing values are not zero.</p>
      <p>Cost uses the established Standard API rate table. It is an API-equivalent estimate, not a billed charge. Tool fees are excluded. Estimates include only calls with known rates and complete pricing telemetry.</p>
    </details>}
  </div>;
}

export function ExecutionUsage(props: UsageProps) {
  const agents = records(props.runtime?.agents).filter(agent => agent.item === props.itemId &&
    (props.executionId === undefined || agent.id === props.executionId));
  return <>{agents.map(agent => <ExecutionUsageRow key={text(agent.id)} {...props} agent={agent} showRole={agents.length > 1} />)}</>;
}

function ExecutionUsageRow({ snapshot, runtime, connected, itemId, detailed = false, agent, showRole }: UsageProps & { agent: JsonObject; showRole: boolean }) {
  const now = useContext(Clock);
  const row = records(snapshot.live_usage).find(value => value.execution_id === agent.id && value.item_id === itemId);
  const start = numeric(row?.started_at) ?? numeric(agent.started_at);
  const healthy = runtimeHealthy(runtime, connected);
  const end = healthy ? now : numeric(runtime?.heartbeat);
  const tokens = numeric(row?.tokens), cost = numeric(row?.cost_usd);
  const gaps = Array.isArray(row?.gaps) ? row.gaps.filter((value): value is string => typeof value === "string") : ["missing_execution_thread_binding"];
  const explanation = gaps.map(gap => gapLabels[gap] ?? "Usage coverage is incomplete.").join(" ");
  const costLabel = cost === null ? row?.cost_status === "missing_rates" ? "Rate unavailable" : "Cost pending"
    : `≈ ${new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 4, maximumFractionDigits: 4 }).format(cost)} USD`;
  const usage = object(row?.usage);
  return <div className="execution-usage" data-execution={text(agent.id, "")}>
    {showRole && <span>{text(agent.role)} execution</span>}
    <div className="execution-usage-values" title="Current execution only. Cached input and reasoning output are included in token totals.">
      <span className="execution-elapsed">{start !== null && end !== null ? `${elapsed(end - start)} elapsed` : "Start pending"}{!healthy && " · last observed"}</span>
      <span className="execution-tokens" title={explanation || "Input plus output, including cached input and reasoning output once."}>{tokens === null ? "Tokens pending" : `${displayNumber(tokens)} tokens`}</span>
      <span className="execution-cost" title={`${explanation} Standard API-equivalent cost; not an actual billed charge. Tool fees are excluded.`}>{costLabel}{cost !== null && " · API-equivalent cost"}</span>
    </div>
    {detailed && <details className="evidence-details"><summary>Usage calculation</summary>
      <p>Current execution started {displayDate(start)}. All participating threads share this wall-clock interval.</p>
      {tokens !== null && <p>{displayNumber(usage.input_tokens)} input ({displayNumber(usage.cached_input_tokens)} cached) + {displayNumber(usage.output_tokens)} output ({displayNumber(usage.reasoning_output_tokens)} reasoning). Cached input and reasoning are already included.</p>}
      {explanation && <p>{explanation}</p>}
      {row?.latest_at != null && <p>Latest token measurement: {displayDate(row.latest_at)}.</p>}
      {row?.models != null && <p>Models: {Array.isArray(row.models) ? row.models.join(", ") || "Not recorded" : "Not recorded"}.</p>}
      <p>Estimated at Standard API rates in USD. Subscription usage is shown as API-equivalent cost, not a billed charge. Tool fees are excluded. {row?.cost_status === "partial" && "The estimate covers only calls with known prices and complete measurements."}</p>
      <p><a href="https://developers.openai.com/api/docs/pricing" target="_blank" rel="noreferrer">OpenAI rates</a>. Input, cached input and output use separate rates for each model and call.</p>
    </details>}
  </div>;
}
