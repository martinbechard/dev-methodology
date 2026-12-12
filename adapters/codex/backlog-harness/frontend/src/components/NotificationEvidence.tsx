// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// Keep diagnostic history on demand, including the limits of older records.
import { Fragment } from "react";
import { displayDate, object } from "../model";
import type { NotificationEvent, SystemNotification } from "../notifications";

const reasons: Record<string, string> = {
  provider_revision_changed: "The source changed while it was being read. Refresh to read the current revision.",
  source_missing: "The source was missing when checked. Check whether it was moved or removed.",
  source_unsafe: "The source did not meet the safe file requirements. Check its location, type and size.",
  source_unavailable: "The source could not be read. Check access and retry.",
  malformed_data: "The source could not be decoded or parsed. Check its format.",
  malformed_stream: "A runtime event could not be parsed. Check the event producer.",
  stream_history_unavailable: "Some activity could not be matched to previously observed records. Counts exclude that interval. Check the retained harness logs.",
  connection_lost: "The runtime connection was lost. Check the connection and retry.",
  lifecycle_threshold_elapsed: "The phase exceeded its time limit. This observation alone does not establish that the worker failed.",
  unspecified: "No specific cause was recorded for this occurrence.",
};
const fields: Record<string, string> = {
  item_id: "Work item", phase: "Phase", threshold_seconds: "Time limit (seconds)",
  timer_started: "Timer started", observed_at: "Observed", timer_origin: "Timer origin",
  liveness: "Harness heartbeat", assignment: "Worker assignment", result: "Worker result",
  publication: "Lifecycle publication", provider_revision: "Provider revision",
  observed_revision: "Revision read", repository_revision: "Repository revision",
  observed_repository_revision: "Repository revision after read", invocation_id: "Invocation",
  thread_id: "Thread", turn_id: "Turn", stream_record_id: "Activity record",
};
const observations: Record<string, string> = {
  first_observation: "First observation of this phase", developer_finish: "Developer finish",
  fresh: "Recent", stale: "Stale", unavailable: "Not observed", observed: "Observed",
  not_observed: "Not observed", pending: "Pending", published_blocked: "Blocked status published",
  deferred: "Deferred", failed: "Failed", recovered_commit: "Existing publication recovered",
  success: "Success", checkpoint: "Checkpoint", user_action_required: "User action required",
  waiting: "Waiting", blocked: "Blocked",
};

export function validEvidence(value: unknown): value is NotificationEvent[] {
  return Array.isArray(value) && value.length <= 40 && value.every(value => {
    const row = object(value);
    return typeof row.id === "string" && typeof row.occurrence_id === "string"
      && ["incident", "recovery", "publication"].includes(String(row.kind))
      && typeof row.at === "string" && typeof row.reason_code === "string"
      && (row.error_type === null || typeof row.error_type === "string")
      && row.context !== null && typeof row.context === "object" && !Array.isArray(row.context)
      && Object.entries(row.context).every(([key, value]) => key in fields
        && (typeof value === "string" || (typeof value === "number" && Number.isFinite(value))));
  });
}

function contextValue(key: string, value: string | number) {
  if ((key === "timer_started" || key === "observed_at") && typeof value === "number") {
    const date = new Date(value * 1000);
    return Number.isNaN(date.getTime()) ? "Invalid recorded time" : displayDate(date.toISOString());
  }
  if (["timer_origin", "liveness", "assignment", "result", "publication"].includes(key)) return observations[value] ?? value;
  return value;
}

export function NotificationEvidence({ item }: { item: SystemNotification }) {
  const events = item.evidence ?? [];
  return <details><summary>Details and occurrence history</summary>
    <dl><dt>Component</dt><dd>{item.source}</dd><dt>Recorded reports</dt><dd>{item.occurrences}</dd>
      <dt>First reported</dt><dd>{displayDate(item.first_at)}</dd></dl>
    {item.history?.legacy_unavailable && <p>Earlier reports predate occurrence history. Their causes and execution identities were not recorded.</p>}
    {!!item.history?.expired_events && <p>{item.history.expired_events} earlier history events are no longer retained. History is limited to 30 days, 40 events per notification and 2,000 events overall.</p>}
    {!events.length && !item.history?.legacy_unavailable && !item.history?.expired_events && <p>No occurrence details were recorded for this notice.</p>}
    {events.map(event => <section className="notification-event" key={event.id}>
      <strong>{event.kind === "incident" ? "Occurrence" : event.kind === "recovery" ? "Recovery observed" : "Publication update"}</strong>
      <p className="legend">{displayDate(event.at)}</p>
      {event.kind === "incident" && <p>{reasons[event.reason_code] ?? reasons.unspecified}</p>}
      <details><summary>Evidence for this {event.kind === "incident" ? "occurrence" : "update"}</summary><dl>
        <dt>Occurrence ID</dt><dd>{event.occurrence_id}</dd>
        {event.error_type && <><dt>Error type</dt><dd>{event.error_type}</dd></>}
        {Object.entries(event.context).map(([key, value]) => <Fragment key={key}><dt>{fields[key]}</dt><dd>{contextValue(key, value)}</dd></Fragment>)}
      </dl></details>
    </section>)}
  </details>;
}
