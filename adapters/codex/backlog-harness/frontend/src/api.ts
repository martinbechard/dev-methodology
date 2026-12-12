// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Validates and calls the dashboard's same-origin HTTP APIs.

import type { DashboardSnapshot, DecisionResult, DeliveryActionKind, DeliveryActionPayload, DeliveryActionResult, EvidenceResult, SchedulingControl, SchedulingRequest, SchedulingSubmission } from "./model";
import { isSnapshot, object } from "./model";

/** Preserve HTTP status so forms can distinguish a rejected request from an unknown outcome. */
export class ApiError extends Error {
  readonly status: number;
  readonly notificationSource: string | null;

  constructor(status: number, message: string, notificationSource: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.notificationSource = notificationSource;
  }
}

async function jsonResponse(response: Response): Promise<unknown> {
  const value: unknown = await response.json();
  if (!response.ok) throw new ApiError(response.status, typeof object(value).error === "string" ? object(value).error as string : `Request failed (${response.status})`, response.headers.get("X-Notification-Source"));
  return value;
}

export async function loadSnapshot(signal?: AbortSignal): Promise<DashboardSnapshot> {
  const value = await jsonResponse(await fetch("/api/snapshot?view=interactive", { cache: "no-store", credentials: "omit", signal }));
  if (!isSnapshot(value)) throw new Error("The server returned incomplete or invalid backlog data. Refresh to try again.");
  if (value.scheduling_control !== undefined) schedulingControl(value.scheduling_control);
  return value;
}

export async function loadEvidence(reference: string, itemId?: string, signal?: AbortSignal): Promise<EvidenceResult> {
  const params = new URLSearchParams({ ref: reference });
  if (itemId) params.set("item_id", itemId);
  const value = object(await jsonResponse(await fetch(`/api/evidence?${params}`, { cache: "no-store", credentials: "omit", signal })));
  if (typeof value.reference !== "string" || typeof value.kind !== "string") throw new Error("The server returned incomplete or invalid source details. Try opening the record again.");
  return value as EvidenceResult;
}

export function parseDecisionResult(value: unknown): DecisionResult {
  const result = object(value);
  const identity = result.request_identity === undefined ? null : object(result.request_identity);
  if (typeof result.status !== "string"
      || (result.item_id !== undefined && typeof result.item_id !== "string")
      || (result.job !== undefined && typeof result.job !== "string")
      || (result.persisted !== undefined && result.persisted !== null && typeof result.persisted !== "boolean")
      || (identity !== null && (typeof identity.binding !== "string" || typeof identity.revision !== "string" || typeof identity.question !== "string"))) {
    throw new Error("The server returned an unreadable decision result. Check the work item before retrying.");
  }
  return result as DecisionResult;
}

// Keep admitted item actions alive through page unload without silently exhausting
// Fetch's shared 64 KiB keepalive budget. A local refusal has definitely not been sent.
let pendingActionBytes = 0;
async function postItemAction(endpoint: string, header: string, csrf: string, payload: object,
                              submissionId?: string, operationId?: string): Promise<Response> {
  const body = JSON.stringify(payload);
  const bytes = new TextEncoder().encode(body).length;
  const maximum = endpoint === "/api/decisions" ? 16_000 : 32_000;
  if (bytes > maximum) throw new ApiError(400, "The request exceeds the server's byte limit. Shorten the text and retry");
  if (pendingActionBytes + bytes > 65_536) {
    throw new ApiError(429, "This action was not sent because other submissions are still sending. Wait for them to finish, then retry");
  }
  pendingActionBytes += bytes;
  try {
    return await fetch(endpoint, {
      method: "POST", keepalive: true,
      headers: { "Content-Type": "application/json", [header]: csrf,
        ...(submissionId ? { "X-Item-Submission": submissionId } : {}),
        ...(operationId ? { "X-Submission-Operation": operationId } : {}) }, body
    });
  } finally { pendingActionBytes -= bytes; }
}

/** Replay a disconnected submit with the same browser operation and item receipt identity. */
async function postSubmission(url: string, tokenHeader: string, token: string, payload: object,
                              operationId = crypto.randomUUID().replaceAll("-", ""), submissionId?: string): Promise<unknown> {
  const post = async (csrf: string) => jsonResponse(await postItemAction(
    url, tokenHeader, csrf, payload, submissionId, operationId));
  const replayIfDisconnected = async () => {
    try {
      return await post(token);
    } catch (reason) {
      if (reason instanceof ApiError) throw reason;
      return post(token);
    }
  };
  try {
    return await replayIfDisconnected();
  } catch (reason) {
    if (!(reason instanceof ApiError) || reason.status !== 403) throw reason;
    const snapshot = await loadSnapshot();
    const control = url === "/api/decisions" ? "decisions" : "delivery_actions";
    const freshToken = object(object(snapshot)[control]).csrf;
    if (typeof freshToken !== "string" || freshToken === token) throw reason;
    return post(freshToken);
  }
}

export async function submitDecision(csrf: string, binding: string, kind: string, answer: string | null, submissionId?: string): Promise<DecisionResult> {
  return parseDecisionResult(await postSubmission(
    "/api/decisions", "X-Decision-Token", csrf, { binding, kind, answer }, undefined, submissionId));
}

export async function retryDecision(csrf: string, job: string, submissionId?: string): Promise<DecisionResult> {
  return parseDecisionResult(await jsonResponse(await postItemAction("/api/decisions", "X-Decision-Token", csrf, { retry_job: job }, submissionId)));
}

/** Reconcile a departed page's exact submission, including a definite HTTP rejection. */
export async function loadItemSubmission(id: string): Promise<{ http_status: number; result: unknown } | null> {
  const response = await fetch(`/api/item-submissions/${encodeURIComponent(id)}`, { cache: "no-store" });
  if (response.status === 404) return null;
  const receipt = object(await jsonResponse(response));
  if (typeof receipt.http_status !== "number" || !receipt.result) throw new Error("Unreadable submission receipt");
  return { http_status: receipt.http_status, result: receipt.result };
}

export async function loadDecision(job: string): Promise<DecisionResult> {
  return parseDecisionResult(await jsonResponse(await fetch(`/api/decisions/${job}`, { cache: "no-store" })));
}

export function parseDeliveryActionResult(value: unknown): DeliveryActionResult {
  const result = object(value);
  const created = result.created_item === null || result.created_item === undefined ? null : object(result.created_item);
  const resolution = result.resolution;
  const persisted = result.persisted;
  const pending = ["submitted", "unknown"].includes(String(result.status)) && persisted === null && resolution === "none";
  const rejected = result.status === "rejected" && persisted === false && resolution === "none";
  const applied = ["applied", "already_applied"].includes(String(result.status)) && persisted === true
    && ["accepted", "changes_requested", "followup_created"].includes(String(resolution));
  const createdFields = ["item_id", "locator", "revision"];
  const validCreatedItem = created !== null
    && Object.keys(created).sort().join("\0") === createdFields.sort().join("\0")
    && createdFields.every(field => typeof created[field] === "string" && (created[field] as string).trim());
  const followUpCreated = applied && resolution === "followup_created";
  const validCreatedItemContract = followUpCreated
    ? Object.hasOwn(result, "created_item") && validCreatedItem
    : Object.hasOwn(result, "created_item") && result.created_item === null;
  if (!(pending || rejected || applied)
      || ![true, false, null].includes(persisted as boolean | null)
      || !["accepted", "changes_requested", "followup_created", "none"].includes(String(resolution))
      || (result.job !== undefined && typeof result.job !== "string")
      || (result.item_id !== undefined && typeof result.item_id !== "string")
      || (result.operation_id !== undefined && typeof result.operation_id !== "string")
      || !validCreatedItemContract) {
    throw new Error("The server returned an unreadable delivery-action result. Refresh the work item before retrying.");
  }
  return result as unknown as DeliveryActionResult;
}

/** Submit one binding-scoped delivery action with a browser operation ID. */
export async function submitDeliveryAction(csrf: string, binding: string, kind: DeliveryActionKind,
                                           payload: DeliveryActionPayload, operationId: string,
                                           submissionId?: string): Promise<DeliveryActionResult> {
  return parseDeliveryActionResult(await postSubmission(
    "/api/delivery-actions", "X-Delivery-Action-Token", csrf,
    { binding, kind, payload }, operationId, submissionId));
}

/** Retry one exact saved action without reconstructing its payload or operation identity. */
export async function retryDeliveryAction(csrf: string, job: string, submissionId?: string): Promise<DeliveryActionResult> {
  return parseDeliveryActionResult(await jsonResponse(await postItemAction("/api/delivery-actions", "X-Delivery-Action-Token", csrf, { retry_job: job }, submissionId)));
}

/** Load the latest receipt for one exact saved delivery-action job. */
export async function loadDeliveryAction(job: string): Promise<DeliveryActionResult> {
  return parseDeliveryActionResult(await jsonResponse(await fetch(`/api/delivery-actions/${job}`, { cache: "no-store" })));
}

function schedulingRequest(value: unknown): value is SchedulingRequest {
  const request = object(value);
  return request.schema_version === 1 && typeof request.request_id === "string"
    && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(request.request_id)
    && typeof request.expected_run === "string" && (request.expected_run === "next" || /^[0-9a-f]{32}$/.test(request.expected_run))
    && Number.isInteger(request.expected_revision) && (request.expected_revision as number) >= 0
    && Number.isInteger(request.capacity) && (request.capacity as number) >= 1 && (request.capacity as number) <= 8;
}

function schedulingHeartbeat(candidate: unknown): boolean {
  if (candidate === null) return true;
  const record = object(candidate);
  return typeof record.run === "string" && /^[0-9a-f]{32}$/.test(record.run)
    && Number.isInteger(record.revision) && (record.revision as number) >= 0
    && (record.request_id === null || (typeof record.request_id === "string"
      && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(record.request_id)))
    && ["solo", "parallel"].includes(String(record.mode))
    && Number.isInteger(record.selected_capacity) && (record.selected_capacity as number) >= 1 && (record.selected_capacity as number) <= 8
    && Number.isInteger(record.effective_capacity) && record.effective_capacity === record.selected_capacity
    && Number.isInteger(record.active_item_count) && (record.active_item_count as number) >= 0
    && ["applied", "draining"].includes(String(record.transition))
    && (record.mode === "solo") === (record.selected_capacity === 1)
    && (record.transition === "draining") === ((record.active_item_count as number) > (record.effective_capacity as number))
    && typeof record.heartbeat === "number" && Number.isFinite(record.heartbeat);
}

function schedulingResult(candidate: unknown): boolean {
  if (candidate === null) return true;
  const result = object(candidate);
  const status = result.status;
  const capacity = result.capacity;
  const applied = status === "applied" && Number.isInteger(capacity) && (capacity as number) >= 1 && (capacity as number) <= 8
    && result.mode === (capacity === 1 ? "solo" : "parallel");
  const rejected = status === "rejected" && capacity === null && result.mode === null;
  const request = object(result.request);
  const exactFields = ["capacity", "completed_at", "expected_revision", "expected_run", "mode", "reason",
    "request", "request_id", "revision", "schema_version", "status"];
  return Object.keys(result).sort().join("\0") === exactFields.sort().join("\0")
    && result.schema_version === 1 && schedulingRequest(request)
    && result.request_id === request.request_id && result.expected_run === request.expected_run
    && result.expected_revision === request.expected_revision && (applied || rejected)
    && Number.isInteger(result.revision) && (result.revision as number) >= 0
    && (result.reason === null || typeof result.reason === "string")
    && typeof result.completed_at === "string" && /^\d+$/.test(result.completed_at);
}

function schedulingControl(value: unknown): SchedulingControl {
  const control = object(value);
  if (typeof control.enabled !== "boolean" || (control.csrf !== null && typeof control.csrf !== "string")
      || typeof control.online !== "boolean" || !schedulingHeartbeat(control.confirmed) || !schedulingHeartbeat(control.last_observed)
      || (control.pending !== null && !schedulingRequest(control.pending)) || !schedulingResult(control.result)
      || (control.error !== null && typeof control.error !== "string")) {
    throw new Error("The server returned incomplete scheduling settings. Refresh to try again.");
  }
  if (control.saved != null) {
    const saved = object(control.saved);
    const request = object(saved.request);
    if (!schedulingRequest(request) || saved.capacity !== request.capacity
        || saved.mode !== (saved.capacity === 1 ? "solo" : "parallel")
        || saved.revision !== Number(request.expected_revision) + 1) {
      throw new Error("The server returned invalid saved scheduling settings.");
    }
  }
  return control as SchedulingControl;
}

/** Load the small scheduling-control projection without refreshing the backlog. */
export async function loadSchedulingControl(signal?: AbortSignal): Promise<SchedulingControl> {
  return schedulingControl(await jsonResponse(await fetch("/api/harness/scheduling", { cache: "no-store", credentials: "omit", signal })));
}

/** Submit or retry one exact run- and revision-bound work-item mode request. */
export async function submitSchedulingControl(csrf: string, request: SchedulingRequest): Promise<SchedulingSubmission> {
  const value = object(await jsonResponse(await fetch("/api/harness/scheduling", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Scheduling-Token": csrf },
    body: JSON.stringify(request)
  })));
  const applied = value.status === "applied" && Number.isInteger(value.capacity)
    && (value.capacity as number) >= 1 && (value.capacity as number) <= 8
    && value.mode === (value.capacity === 1 ? "solo" : "parallel")
    && Number.isInteger(value.revision) && (value.revision as number) >= 0;
  const rejected = value.status === "rejected" && value.capacity === null && value.mode === null
    && Number.isInteger(value.revision) && (value.revision as number) >= 0
    && (value.reason === null || typeof value.reason === "string");
  if (!(value.status === "submitted" || applied || rejected) || !schedulingRequest(value.request)) {
    throw new Error("The server returned an unreadable mode-change result. Check the current limit before retrying.");
  }
  return value as SchedulingSubmission;
}

function contextResult(value: unknown): import("./model").ContextResult {
  const result = object(value);
  if (!["submitted", "complete", "failed", "stale"].includes(String(result.status))
      || (result.job !== undefined && typeof result.job !== "string")
      || (result.status === "complete" && (typeof result.context !== "string" || !Array.isArray(result.effects)
        || !result.effects.every(effect => ["option", "effect", "evidence"].every(field => typeof object(effect)[field] === "string"))))) {
    throw new Error("The context response could not be read. Retry your request.");
  }
  return result as unknown as import("./model").ContextResult;
}

export async function requestDecisionContext(csrf: string, binding: string, request: string, retryJob?: string) {
  return contextResult(await jsonResponse(await fetch("/api/decision-context", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Decision-Token": csrf },
    body: JSON.stringify(retryJob ? { retry_job: retryJob } : { binding, request })
  })));
}

export async function loadDecisionContext(job: string) {
  return contextResult(await jsonResponse(await fetch(`/api/decision-context/${encodeURIComponent(job)}`, { cache: "no-store" })));
}
