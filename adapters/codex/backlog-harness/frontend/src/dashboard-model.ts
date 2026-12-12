// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Derives display state from provider and runtime evidence.

import type { DashboardSnapshot, DeliveryActionBinding, DeliveryActionKind, JsonObject, LiveActivity, WorkItem } from "./model";
import { numeric, object, path, records, text } from "./model";

// Shared ordering keeps metric cards, list filters and dependency columns aligned.
export const primaryStates = ["Running", "Starting", "Ready", "Waiting", "User Action Required", "Blocked", "Awaiting acceptance", "Completed"];

export const coreStatusTiles = ["Ready", "Running", "Waiting", "Completed"];

/** Keep core tiles selectable at zero, with Completed after every populated status. */
export function visibleStatusTiles(counts: Map<string, number>): string[] {
  const states = [...new Set([...coreStatusTiles, ...primaryStates, ...counts.keys()])]
    .filter(state => state !== "Completed" && (coreStatusTiles.includes(state) || (counts.get(state) ?? 0) > 0));
  return [...states, "Completed"];
}

export function itemTitle(item: WorkItem | JsonObject): string {
  const title = item.title;
  if (typeof title === "string" && title) return title;
  return typeof item.item_id === "string" ? item.item_id.replaceAll("-", " ") : "Unidentified item";
}

export type DeliveryRecordCase = "active_pending" | "accepted_archive" | "historical_archive" | "active_legacy" | "none";

const deliveryActionKinds = new Set<DeliveryActionKind>(["accept_delivery", "request_changes", "create_followup"]);

/** Return a binding only when it belongs to the item revision and uses known action kinds. */
export function deliveryActionBinding(snapshot: DashboardSnapshot, item: WorkItem): DeliveryActionBinding | null {
  const value = object(object(path(snapshot, "delivery_actions", "bindings"))[item.item_id]);
  const acceptance = object(item.acceptance);
  const expectedDelivery = acceptance.schema_version === 1 && typeof acceptance.delivery_id === "string" ? acceptance.delivery_id : null;
  if (typeof value.token !== "string" || !value.token || value.revision !== item.revision || value.state !== item.stored_state
      || !Array.isArray(value.actions) || !value.actions.every(action => deliveryActionKinds.has(action as DeliveryActionKind))
      || value.delivery_id !== expectedDelivery) return null;
  return value as unknown as DeliveryActionBinding;
}

/** Classify the four supported delivered-record forms without inventing acceptance for legacy data. */
export function deliveryRecordCase(item: WorkItem): DeliveryRecordCase {
  const acceptance = object(item.acceptance);
  if ((item.stored_state === "Completed" && acceptance.state === "accepted") || item.stored_state === "Accepted" || item.effective_state === "Accepted") return "accepted_archive";
  if (item.historical_delivery === true && item.stored_state === "Completed") return "historical_archive";
  if (item.stored_state !== "Awaiting acceptance" && item.stored_state !== "Completed" && item.effective_state !== "Completed") return "none";
  if (acceptance.schema_version === 1 && typeof acceptance.delivery_id === "string" && acceptance.state === "pending") return "active_pending";
  return "active_legacy";
}

export function runtimeHealthy(runtime: LiveActivity | null, connected: boolean): boolean {
  if (connected && typeof runtime?.heartbeat_current === "boolean") return runtime.heartbeat_current;
  const heartbeat = numeric(runtime?.heartbeat);
  const interval = numeric(runtime?.heartbeat_interval);
  return Boolean(runtime?.available === true && heartbeat !== null && interval !== null && interval > 0 && Date.now() / 1000 - heartbeat <= 3 * interval && !["Stopped", "Stopping"].includes(text(runtime?.status, "")));
}

export function runtimeAgent(runtime: LiveActivity | null, itemId: string): JsonObject | undefined {
  return records(runtime?.agents).find(agent => agent.role === "development" && agent.item === itemId);
}

export function transparentItems(snapshot: DashboardSnapshot): JsonObject[] {
  return records(path(snapshot, "transparency", "items"));
}

export function itemEvidence(snapshot: DashboardSnapshot, itemId: string): JsonObject | undefined {
  return transparentItems(snapshot).find(row => row.item_id === itemId);
}

export function liveExecutions(snapshot: DashboardSnapshot): JsonObject[] {
  return records(snapshot.executions).filter(row => row.source_repository_match === true && row.fixture === false && row.evidence_kind === "live");
}

export function itemExecutions(snapshot: DashboardSnapshot, itemId: string): JsonObject[] {
  return liveExecutions(snapshot).filter(row => row.item_id === itemId);
}

export function recordedDecision(snapshot: DashboardSnapshot, item: WorkItem): JsonObject | undefined {
  return [...records(path(snapshot, "decisions", "jobs"))].reverse().find(result =>
    result.item_id === item.item_id && result.persisted === true && result.revision === item.revision && result.state === item.effective_state
  );
}

export function displayStatus(snapshot: DashboardSnapshot, runtime: LiveActivity | null, connected: boolean, item: WorkItem): string {
  if (typeof item.decisionDisplay === "string") return item.decisionDisplay;
  // Lifecycle belongs to the persisted provider record. Runtime observations are
  // shown separately and never move a work item between lifecycle filters.
  return text(item.stored_state, "Unknown");
}

/** Explain execution inactivity without changing the saved lifecycle. */
export function executionNotice(runtime: LiveActivity | null, connected: boolean, item: WorkItem): string | null {
  if (item.stored_state !== "Running") return null;
  if (runtime?.status === "Stopping") return "Harness stopping · execution activity unconfirmed";
  if (runtime?.status === "Stopped") return "Inactive · harness offline";
  if (!runtimeHealthy(runtime, connected)) return "Execution activity unconfirmed";
  return runtimeAgent(runtime, item.item_id) ? null : "Inactive · no active execution";
}

export function decisionFor(snapshot: DashboardSnapshot, runtime: LiveActivity | null, item: WorkItem): JsonObject | null {
  const outcome = object(object(runtime?.outcomes)[item.item_id]);
  const evidence = itemEvidence(snapshot, item.item_id);
  const sourceUpdated = item.updated_at ?? path(evidence, "activity", "last_event_at");
  const updated = typeof sourceUpdated === "number" ? sourceUpdated : Date.parse(String(sourceUpdated ?? "")) / 1000;
  const outcomeTime = numeric(outcome.time);
  if (Object.keys(object(outcome.user_action)).length && !recordedDecision(snapshot, item) && !(Number.isFinite(updated) && outcomeTime !== null && updated > outcomeTime)) return object(outcome.user_action);
  const value = path(evidence, "user_action");
  return Object.keys(object(value)).length ? object(value) : null;
}

export function statusCounts(snapshot: DashboardSnapshot, runtime: LiveActivity | null, connected: boolean): Map<string, number> {
  const result = new Map<string, number>();
  for (const item of snapshot.items) {
    const state = displayStatus(snapshot, runtime, connected, item);
    result.set(state, (result.get(state) ?? 0) + 1);
  }
  return result;
}

export function timestamp(value: unknown): number | null {
  const parsed = typeof value === "number" ? value * 1000 : Date.parse(String(value ?? ""));
  return Number.isFinite(parsed) ? parsed : null;
}

export function sortItems(items: WorkItem[], mode: string): WorkItem[] {
  const tie = (a: WorkItem, b: WorkItem) => a.item_id.localeCompare(b.item_id, "en");
  return [...items].sort((a, b) => {
    if (mode === "title") return itemTitle(a).localeCompare(itemTitle(b), "en", { sensitivity: "base" }) || tie(a, b);
    const key: "created_at" | "updated_at" = mode.startsWith("updated") ? "updated_at" : "created_at";
    const first = timestamp(a[key]);
    const second = timestamp(b[key]);
    if (first === null || second === null) return first === null ? (second === null ? tie(a, b) : 1) : -1;
    return (mode.endsWith("asc") ? first - second : second - first) || tie(a, b);
  });
}

export function cleanActionText(value: unknown): string {
  return text(value, "").replace(/\*\*(.*?)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1");
}
