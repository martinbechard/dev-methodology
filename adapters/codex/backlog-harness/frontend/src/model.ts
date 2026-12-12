// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Defines and validates the dashboard's public data model.

export type JsonObject = Record<string, unknown>;

export interface WorkItem extends JsonObject {
  item_id: string;
  title?: string;
  revision?: string;
  effective_state?: string;
  stored_state?: string;
  type?: string;
  created_at?: string | number;
  updated_at?: string | number;
  acceptance?: DeliveryAcceptance | null;
  delivery_satisfied?: boolean;
  historical_delivery?: boolean;
  originating_work_item?: { item_id: string } | null;
}

export interface UsageRefresh {
  status: "pending" | "ready" | "failed";
  refreshing: boolean;
  last_success_at: string | null;
}

export interface DashboardSnapshot extends JsonObject {
  generated_at?: string | number;
  items: WorkItem[];
  runtime?: LiveActivity;
  scheduling_control?: SchedulingControl;
  usage_refresh?: UsageRefresh;
  delivery_actions?: DeliveryActionControl;
}

/** The additive delivery choices supported by the local decision runner. */
export type DeliveryActionKind = "accept_delivery" | "request_changes" | "create_followup";

/** The exact action-specific payloads accepted by the delivery-action bridge. */
export type DeliveryActionPayload = Record<string, never>
  | { requested_changes: string }
  | { title: string; type: "Feature" | "Defect" | "Analysis" | "Investigation"; requested_work: string };

/** Versioned delivery evidence that distinguishes pending acceptance from historical completion. */
export interface DeliveryAcceptance extends JsonObject {
  schema_version: 1;
  delivery_id: string;
  source_commit: string;
  main_commit: string;
  delivered_at: string;
  state: string;
  decision: unknown;
}

/** A server-issued observation binding and its currently eligible action set. */
export interface DeliveryActionBinding extends JsonObject {
  token: string;
  revision: string;
  delivery_id: string | null;
  state: string;
  actions: DeliveryActionKind[];
}

/** Stable navigation data for a created context-only follow-up. */
export interface DeliveryActionCreatedItem extends JsonObject {
  item_id: string;
  revision: string;
  locator: string;
}

/** Durable job state returned by submission, polling, or exact retry. */
export interface DeliveryActionResult extends JsonObject {
  job?: string;
  item_id?: string;
  decision_id?: string;
  status: string;
  persisted: boolean | null;
  resolution: "accepted" | "changes_requested" | "followup_created" | "none";
  state?: string;
  revision?: string | null;
  workspace?: string;
  locator?: string;
  detail?: string;
  protocol?: string;
  operation_id?: string;
  created_item?: DeliveryActionCreatedItem | null;
}

/** Snapshot projection for delivery-action capability, bindings, and saved jobs. */
export interface DeliveryActionControl extends JsonObject {
  enabled: boolean;
  reason?: string | null;
  csrf?: string | null;
  bindings: Record<string, DeliveryActionBinding>;
  jobs: DeliveryActionResult[];
}

export interface SchedulingRequest extends JsonObject {
  schema_version: 1;
  request_id: string;
  expected_run: string;
  expected_revision: number;
  capacity: number;
}

export interface SchedulingHeartbeat extends JsonObject {
  run: string;
  revision: number;
  request_id: string | null;
  mode: "solo" | "parallel";
  selected_capacity: number;
  effective_capacity: number;
  active_item_count: number;
  transition: "applied" | "draining";
  heartbeat: number;
}

export interface SchedulingResult extends JsonObject {
  schema_version: 1;
  request_id: string;
  expected_run: string;
  expected_revision: number;
  request: SchedulingRequest;
  status: "applied" | "rejected";
  capacity: number | null;
  mode: "solo" | "parallel" | null;
  revision: number;
  reason: string | null;
  completed_at: string;
}

export interface SavedScheduling extends JsonObject {
  revision: number;
  capacity: number;
  mode: "solo" | "parallel";
  request: SchedulingRequest;
}

export interface SchedulingControl extends JsonObject {
  saved?: SavedScheduling | null;
  enabled: boolean;
  csrf: string | null;
  online: boolean;
  confirmed: SchedulingHeartbeat | null;
  last_observed: SchedulingHeartbeat | null;
  pending: SchedulingRequest | null;
  result: SchedulingResult | null;
  error: string | null;
}

export interface SchedulingSubmission extends JsonObject {
  status: "submitted" | "applied" | "rejected";
  request: SchedulingRequest;
  capacity?: number | null;
  mode?: "solo" | "parallel" | null;
  revision?: number;
  reason?: string | null;
}

export interface LiveActivity extends JsonObject {
  available?: boolean;
  catching_up?: boolean;
  run?: string | null;
  status?: string;
  heartbeat?: number | null;
  heartbeat_interval?: number | null;
  last_activity?: number | null;
  agents?: JsonObject[];
  events?: JsonObject[];
  outcomes?: JsonObject;
  running_history?: JsonObject[];
  scheduling_revision?: number;
  scheduling_request_id?: string | null;
  scheduling_mode?: "solo" | "parallel";
  selected_capacity?: number;
  effective_capacity?: number;
  active_item_count?: number;
  scheduling_transition?: "applied" | "draining";
}

export interface EvidenceResult extends JsonObject {
  reference?: string;
  title?: string;
  kind?: string;
  item_id?: string;
  coverage?: string;
  content?: unknown;
  error?: string;
}

export interface DecisionResult extends JsonObject {
  processing?: string;
  item_id?: string;
  job?: string;
  status?: string;
  persisted?: boolean | null;
  state?: string;
  revision?: string;
  detail?: string;
  request_identity?: {
    binding: string;
    revision: string;
    question: string;
  };
}

export function object(value: unknown): JsonObject {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as JsonObject : {};
}

export function records(value: unknown): JsonObject[] {
  return Array.isArray(value) ? value.filter(row => row !== null && typeof row === "object" && !Array.isArray(row)) as JsonObject[] : [];
}

export function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter(item => typeof item === "string") : [];
}

export function path(value: unknown, ...keys: string[]): unknown {
  let current = value;
  for (const key of keys) current = object(current)[key];
  return current;
}

export function text(value: unknown, fallback = "Unknown"): string {
  if (value === null || value === undefined || value === "") return fallback;
  return typeof value === "string" ? value : typeof value === "number" || typeof value === "boolean" ? String(value) : JSON.stringify(value);
}

export function numeric(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function isWorkItem(value: unknown): value is WorkItem {
  return typeof object(value).item_id === "string";
}

export function isSnapshot(value: unknown): value is DashboardSnapshot {
  const candidate = object(value);
  return Array.isArray(candidate.items) && candidate.items.every(isWorkItem)
    && (candidate.generated_at === undefined || typeof candidate.generated_at === "string" || typeof candidate.generated_at === "number")
    && (candidate.runtime === undefined || isLiveActivity(candidate.runtime))
    && (candidate.delivery_actions === undefined || isDeliveryActionControl(candidate.delivery_actions));
}

function isDeliveryActionControl(value: unknown): value is DeliveryActionControl {
  const control = object(value);
  const bindings = object(control.bindings);
  const kinds = new Set<DeliveryActionKind>(["accept_delivery", "request_changes", "create_followup"]);
  return typeof control.enabled === "boolean"
    && (control.reason === undefined || control.reason === null || typeof control.reason === "string")
    && (control.csrf === undefined || control.csrf === null || typeof control.csrf === "string")
    && control.bindings !== null && typeof control.bindings === "object" && !Array.isArray(control.bindings)
    && Object.values(bindings).every(value => {
      const binding = object(value);
      return typeof binding.token === "string" && typeof binding.revision === "string" && typeof binding.state === "string"
        && (binding.delivery_id === null || typeof binding.delivery_id === "string")
        && Array.isArray(binding.actions) && binding.actions.every(action => kinds.has(action as DeliveryActionKind));
    })
    && Array.isArray(control.jobs);
}

export function isLiveActivity(value: unknown): value is LiveActivity {
  const candidate = object(value);
  const optionalBoolean = (field: string) => candidate[field] === undefined || typeof candidate[field] === "boolean";
  const optionalNumber = (field: string) => candidate[field] === undefined || candidate[field] === null || typeof candidate[field] === "number";
  const optionalString = (field: string) => candidate[field] === undefined || typeof candidate[field] === "string";
  return value !== null && typeof value === "object" && !Array.isArray(value)
    && optionalBoolean("available") && optionalBoolean("catching_up")
    && optionalNumber("heartbeat") && optionalNumber("heartbeat_interval") && optionalNumber("last_activity")
    && (candidate.run === null || optionalString("run")) && optionalString("status")
    && (candidate.agents === undefined || Array.isArray(candidate.agents))
    && (candidate.events === undefined || Array.isArray(candidate.events))
    && (candidate.outcomes === undefined || (candidate.outcomes !== null && typeof candidate.outcomes === "object" && !Array.isArray(candidate.outcomes)))
    && (candidate.running_history === undefined || Array.isArray(candidate.running_history));
}

export function displayDate(value: unknown): string {
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day).toLocaleDateString();
  }
  const date = new Date(typeof value === "number" ? value * 1000 : String(value ?? ""));
  return Number.isNaN(date.getTime()) ? "Unknown time" : date.toLocaleString();
}

export function displayNumber(value: unknown): string {
  const number = numeric(value);
  return number === null ? "Unknown" : number.toLocaleString();
}

const displayLabels: Record<string, string> = {
  provider: "Work item status",
  measured: "Measured",
  partial: "Partly recorded",
  missing: "Not recorded",
  ambiguous: "Conflicting records",
  "full_population": "All relevant records",
  "measured_records": "Records with measurements",
  "failed_retained": "Refresh failed; showing saved data",
  "recorded_zero": "Zero tokens recorded",
  "no_measured_turns": "No token counts recorded",
  "partial_usage": "Some token counts are missing",
  "ordinal_turn_identity": "Turns matched by their order",
  "unproven_turn_identity": "Turn could not be identified",
  "conflicting_turn_evidence": "Turn records disagree",
  "conflicting_turn_usage": "Token counts disagree",
  "conflicting_turn_attribution": "Records disagree about which work the turn belongs to",
  "ambiguous_resumed_turn_identity": "Resumed turn could not be matched",
  "missing_turn_timestamp": "Completion time is missing",
  "missing_thread_baseline": "Initial token count is missing",
  "missing_cumulative_usage": "Running token total is missing",
  "invalid_cumulative_usage_delta": "Running token totals are inconsistent",
  "live_partial_measurement": "Usage is still being recorded"
};

export function displayWords(value: unknown): string {
  const label = text(value);
  if (label === "Waiting" || label === "waiting") return "Queued";
  return displayLabels[label] ?? label.replaceAll("_", " ");
}

export function displayDuration(value: unknown): string {
  const seconds = numeric(value);
  if (seconds === null) return "Unknown";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  return `${(seconds / 3600).toFixed(1)}h`;
}

/** An explanation never carries a decision resolution or lifecycle transition. */
export interface ContextResult {
  job?: string;
  binding?: string;
  revision?: string;
  status: "submitted" | "complete" | "failed" | "stale";
  detail?: string;
  context?: string;
  effects?: Array<{ option: string; effect: string; evidence: string }>;
}
