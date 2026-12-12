// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents and reconciles run-bound standalone harness scheduling controls.

import { notifyFailure, resolveNotification } from "../notifications";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, loadSchedulingControl, submitSchedulingControl } from "../api";
import type { SchedulingControl, SchedulingHeartbeat, SchedulingRequest } from "../model";

type RequestPhase = "idle" | "pending" | "uncertain" | "rejected";

function requestMatches(left: SchedulingRequest | null, right: SchedulingRequest | null): boolean {
  return Boolean(left && right && left.request_id === right.request_id
    && left.expected_run === right.expected_run && left.expected_revision === right.expected_revision
    && left.capacity === right.capacity);
}

function requestLabel(request: SchedulingRequest): string {
  return request.capacity === 1 ? "Single item" : `Parallel, up to ${request.capacity} work items`;
}

function currentLabel(heartbeat: SchedulingHeartbeat | null): string {
  if (!heartbeat) return "Current work item mode is unconfirmed";
  if (heartbeat.transition === "draining") {
    const selected = heartbeat.mode === "solo" ? "Single item · limit 1" : `Parallel · limit ${heartbeat.effective_capacity}`;
    return `${selected} · ${heartbeat.active_item_count} work items finishing`;
  }
  return heartbeat.mode === "solo"
    ? "Single item · 1 work item at a time"
    : `Parallel · up to ${heartbeat.effective_capacity} work items at a time`;
}

function reasonLabel(reason: string | null | undefined): string {
  if (!reason) return "The harness did not accept this change. Review the current mode and try again.";
  const explanations: Record<string, string> = {
    stale_run: "The harness restarted after this page loaded. Refresh, then apply your choice again.",
    stale_revision: "The scheduling limit changed after this page loaded. Review the current limit before trying again.",
    invalid_request: "The harness could not read this mode change. Refresh, then submit it again.",
    request_id_conflict: "A different mode change uses the same request ID. Refresh before submitting a new change.",
  };
  if (explanations[reason]) return explanations[reason];
  return reason.replaceAll("_", " ").replace(/^./, value => value.toUpperCase()) + ".";
}

/** Keep scheduling request recovery active while settings are closed. */
export function SchedulingControlPanel({ initial, running, selected, onSelect }: { initial?: SchedulingControl; running: number; selected: boolean; onSelect: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [control, setControl] = useState<SchedulingControl | null>(initial ?? null);
  const [mode, setMode] = useState<"solo" | "parallel">(initial?.confirmed?.mode ?? initial?.saved?.mode ?? initial?.last_observed?.mode ?? "solo");
  const [parallelCapacity, setParallelCapacity] = useState<number | "">(initial?.confirmed?.mode === "parallel" ? initial.confirmed.selected_capacity : 2);
  const [request, setRequest] = useState<SchedulingRequest | null>(initial?.pending ?? null);
  const requestRef = useRef<SchedulingRequest | null>(initial?.pending ?? null);
  const [phase, setPhase] = useState<RequestPhase>(initial?.pending ? "pending" : "idle");
  const [detail, setDetail] = useState("");
  const lastSynced = useRef("");

  const keepRequest = useCallback((next: SchedulingRequest | null) => {
    requestRef.current = next;
    setRequest(next);
  }, []);

  const reconcile = useCallback((next: SchedulingControl) => {
    setControl(next);
    const active = requestRef.current ?? next.pending;
    if (!active) return;
    if (next.saved?.request && requestMatches(next.saved.request, active)) {
      resolveNotification("schedulingcontrol.submit");
      setPhase("idle");
      setDetail("");
      keepRequest(null);
      return;
    }
    const confirmed = next.confirmed;
    if (confirmed?.request_id === active.request_id && confirmed.revision > active.expected_revision) {
      resolveNotification("schedulingcontrol.submit");
      setPhase("idle");
      setDetail("");
      keepRequest(null);
      return;
    }
    keepRequest(active);
    if (requestMatches(next.result?.request ?? null, active)) {
      if (next.result?.status === "rejected") {
        setPhase("rejected");
        setDetail(reasonLabel(next.result.reason));
      } else {
        setPhase("pending");
        setDetail("Waiting for a fresh harness heartbeat to confirm the applied limit.");
      }
      return;
    }
    if (requestMatches(next.pending, active)) {
      setPhase(next.online ? "pending" : "uncertain");
      setDetail(next.online ? "" : "The previous request is unconfirmed. Save your choice for the next run.");
    }
  }, [keepRequest]);

  useEffect(() => {
    if (initial) reconcile(initial);
  }, [initial, reconcile]);

  useEffect(() => {
    let cancelled = false;
    let timer = 0;
    let controller: AbortController | null = null;
    const poll = async () => {
      controller = new AbortController();
      try {
        const next = await loadSchedulingControl(controller.signal);
        if (!cancelled) {
          resolveNotification("schedulingcontrol.read");
          // Earlier dashboards also used this key for background reads.
          if (next.confirmed && !requestRef.current) resolveNotification("schedulingcontrol.request");
          reconcile(next);
        }
      } catch (reason) {
        if (!cancelled && !(reason instanceof DOMException && reason.name === "AbortError")) {
          notifyFailure("schedulingcontrol.read", "Scheduling status could not be refreshed", reason, "The dashboard will check again automatically.");
          setControl(previous => previous ? { ...previous, online: false, confirmed: null } : previous);
          setDetail(current => current || (reason instanceof Error ? reason.message : "Scheduling status could not be refreshed."));
        }
      } finally {
        if (!cancelled) timer = window.setTimeout(() => void poll(), 2_000);
      }
    };
    timer = window.setTimeout(() => void poll(), 2_000);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller?.abort();
    };
  }, [reconcile]);

  const observed = control?.confirmed ?? null;
  const saved = control?.saved;
  const selectedCapacity = observed?.selected_capacity ?? saved?.capacity;
  const selectedMode = observed?.mode ?? saved?.mode;
  const revision = observed?.revision ?? saved?.revision ?? 0;
  useEffect(() => {
    if (!selectedMode || selectedCapacity == null) return;
    const key = `${revision}:${selectedMode}:${selectedCapacity}`;
    if (lastSynced.current === key) return;
    lastSynced.current = key;
    setMode(selectedMode);
    if (selectedMode === "parallel") setParallelCapacity(selectedCapacity);
  }, [revision, selectedMode, selectedCapacity]);

  const capacity = mode === "solo" ? 1 : parallelCapacity;
  const capacityValid = typeof capacity === "number" && Number.isInteger(capacity) && capacity >= 1 && capacity <= 8 && (mode === "solo" || capacity >= 2);
  const available = Boolean(control?.enabled && control.csrf && !control.error);
  const busy = phase === "pending" && control?.online === true;
  const unchanged = selectedCapacity === capacity;

  const publish = async (saved?: SchedulingRequest) => {
    if (!control?.csrf || !available || !capacityValid || typeof capacity !== "number") return;
    const next = saved ?? {
      schema_version: 1,
      request_id: crypto.randomUUID(),
      expected_run: control.confirmed?.run ?? "next",
      expected_revision: revision,
      capacity,
    } satisfies SchedulingRequest;
    keepRequest(next);
    setPhase("pending");
    setDetail("");
    try {
      const result = await submitSchedulingControl(control.csrf, next);
      if (result.status === "rejected") {
        setPhase("rejected");
        setDetail(reasonLabel(result.reason));
      } else {
        setPhase("pending");
        reconcile(await loadSchedulingControl());
      }
    } catch (reason) {
      notifyFailure("schedulingcontrol.submit", "Scheduling settings could not be updated", reason);
      if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500 && reason.status !== 408) {
        setPhase("rejected");
        setDetail(reason.message);
      } else {
        setPhase("uncertain");
        setDetail(reason instanceof Error ? reason.message : "The saved request could not be confirmed.");
      }
      try {
        reconcile(await loadSchedulingControl());
      } catch (reason) {
        notifyFailure("scheduling.reconcile", "Scheduling result could not be confirmed", reason);
        // The exact request remains available for an explicit idempotent retry.
      }
    }
  };

  const status = observed ? currentLabel(observed) : saved
    ? `Saved for the next run: ${saved.mode === "solo" ? "Single item" : `Parallel, up to ${saved.capacity} work items`}`
    : "Choose the work item mode for the next run.";
  return <>
    <article className="status-card running capacity-card">
      <button type="button" className="status-card-select" aria-label="Filter work items: Running" aria-pressed={selected} onClick={onSelect} />
      <div className="capacity-heading"><p>Running</p>
        <button type="button" className="settings-cog" aria-label="Scheduling settings" title="Change scheduling mode and maximum" onClick={() => dialog.current?.showModal()}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="m9 3-.6 2.4-2 .9L4.2 6l-2 3.5L4 11v2l-1.8 1.5 2 3.5 2.2-.3 2 .9L9 21h6l.6-2.4 2-.9 2.2.3 2-3.5L20 13v-2l1.8-1.5-2-3.5-2.2.3-2-.9L15 3Z"/><circle cx="12" cy="12" r="3"/></svg>
        </button>
      </div>
      <strong aria-live="polite">{running.toLocaleString()}<span className="capacity-limit"> / {control?.confirmed?.effective_capacity ?? "—"}</span></strong>
      {(!control?.online || phase !== "idle") && <p className="legend">{!control?.online ? "Harness offline" : phase === "pending" ? "Change pending" : phase === "rejected" ? "Change not applied" : "Result unconfirmed"}</p>}
    </article>
    <dialog ref={dialog} className="scheduling-dialog" aria-labelledby="work-item-mode-title">
    <button type="button" className="dialog-close" aria-label="Close scheduling settings" title="Close settings" onClick={() => dialog.current?.close()}>×</button>
    <section id="work-item-mode" className="panel work-item-mode" aria-labelledby="work-item-mode-title">
    <div className="work-item-mode-copy">
      <h2 id="work-item-mode-title">Work item mode</h2>
      <p className="work-item-mode-status" aria-live="polite">
        {!control?.online && <strong>Harness offline · </strong>}{status}
      </p>

      {observed?.transition === "draining" && <p className="work-item-mode-note">New assignments resume when a slot opens.</p>}
      {phase === "pending" && request && <p className="work-item-mode-feedback pending" role="status">Change pending · {requestLabel(request)}{detail && ` · ${detail}`}</p>}
      {phase === "uncertain" && request && <p className="work-item-mode-feedback" role="alert">Result unconfirmed · {detail || "Check the current harness state, then retry the identical saved request."}</p>}
      {phase === "rejected" && <p className="work-item-mode-feedback" role="alert">Change not applied · {detail}</p>}
      {control?.error && <p className="work-item-mode-feedback" role="alert">Scheduling settings could not be read. Refresh to read the saved settings.</p>}
    </div>
    <form className="work-item-mode-form" onSubmit={event => { event.preventDefault(); void publish(); }}>
      <fieldset disabled={!available || busy}>
        <legend>Work item scheduling mode</legend>
        <label><input type="radio" name="work-item-scheduling-mode" value="solo" checked={mode === "solo"} onChange={() => setMode("solo")} /> Single item</label>
        <label><input type="radio" name="work-item-scheduling-mode" value="parallel" checked={mode === "parallel"} onChange={() => setMode("parallel")} /> Parallel</label>
      </fieldset>
      {mode === "parallel" && <label className="work-item-capacity">Maximum concurrent work items<input type="number" min="2" max="8" step="1" value={parallelCapacity} disabled={!available || busy} onChange={event => setParallelCapacity(event.target.value === "" ? "" : event.target.valueAsNumber)} /></label>}
      <div className="work-item-mode-actions">
        <button type="submit" disabled={!available || busy || unchanged || !capacityValid}>Apply work item mode</button>
        {phase === "uncertain" && request && (control?.online || request.expected_run === "next") && <button type="button" disabled={!available} onClick={() => void publish(request)}>Retry saved mode change</button>}
      </div>
    </form>
  </section>
    </dialog>
  </>;
}
