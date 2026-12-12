// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Owns snapshot refresh and visible-page live activity subscriptions.

import { useCallback, useEffect, useRef, useState } from "react";
import { notifyFailure, resolveNotification } from "./notifications";
import { ApiError, loadSnapshot } from "./api";
import { timestamp } from "./dashboard-model";
import type { DashboardSnapshot, LiveActivity } from "./model";
import { isLiveActivity } from "./model";

export interface SnapshotState {
  snapshot: DashboardSnapshot | null;
  loading: boolean;
  refreshing: boolean;
  error: string | null;
  refresh: SnapshotRefresh;
}

/** Configure one explicit refresh that may replace, bound, or expose a snapshot request. */
export interface SnapshotRefreshOptions {
  cancelInFlight?: boolean;
  propagateError?: boolean;
  timeoutMs?: number;
}

/** Refresh the durable snapshot, optionally applying explicit request controls. */
export type SnapshotRefresh = (options?: SnapshotRefreshOptions) => Promise<void>;

interface RuntimeObservation {
  runtime: LiveActivity | null;
  observedAt: number | null;
  evidenceAt: number | null;
  run: string | null;
}

function runtimeEvidenceAt(runtime: LiveActivity | null): number | null {
  const times = [runtime?.heartbeat, runtime?.last_activity]
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value))
    .map(value => value * 1000);
  return times.length ? Math.max(...times) : null;
}

function observeRuntime(runtime: LiveActivity | null, observedAt: unknown): RuntimeObservation {
  return {
    runtime,
    observedAt: timestamp(observedAt),
    evidenceAt: runtimeEvidenceAt(runtime),
    run: typeof runtime?.run === "string" && runtime.run ? runtime.run : null,
  };
}

function supersedesRuntime(current: RuntimeObservation, next: RuntimeObservation): boolean {
  if (next.observedAt === null) return current.runtime === null;
  if (current.observedAt !== null && next.observedAt < current.observedAt) return false;
  if (next.runtime === null || next.runtime.available === false) return true;
  if (["Stopped", "Stopping"].includes(next.runtime.status ?? "")) return true;
  if (current.runtime === null || current.runtime.available === false) return true;
  if (current.run !== null && next.run !== null && current.run !== next.run) {
    return next.evidenceAt !== null && (current.evidenceAt === null || next.evidenceAt >= current.evidenceAt);
  }
  return next.evidenceAt !== null && (current.evidenceAt === null || next.evidenceAt >= current.evidenceAt);
}

/** Load and periodically refresh the durable dashboard snapshot. */
export function useDashboardSnapshot(refreshFrequently = false): SnapshotState {
  const [snapshot, setSnapshot] = useState<DashboardSnapshot | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);

  const refresh = useCallback(async (options: SnapshotRefreshOptions = {}) => {
    const active = request.current;
    if (active) {
      if (!options.cancelInFlight) return;
      active.abort(new DOMException("Snapshot refresh replaced by a newer request", "AbortError"));
    }
    const controller = new AbortController();
    request.current = controller;
    setRefreshing(true);
    const timeout = typeof options.timeoutMs === "number" && Number.isFinite(options.timeoutMs) && options.timeoutMs > 0
      ? window.setTimeout(() => controller.abort(new Error("Backlog refresh timed out. Retry the refresh.")), options.timeoutMs)
      : null;
    try {
      const next = await loadSnapshot(controller.signal);
      if (request.current !== controller) return;
      setSnapshot(next);
      setError(null);
      resolveNotification("snapshot.request");
      if (next.collection_result !== "failed_retained") resolveNotification("snapshot.collection");
    } catch (reason) {
      const failure = controller.signal.aborted && controller.signal.reason instanceof Error
        ? controller.signal.reason
        : reason instanceof Error ? reason : new Error("Snapshot unavailable");
      if (request.current === controller) {
        setError(failure.message);
        notifyFailure(failure instanceof ApiError && failure.status === 503 ? "snapshot.collection" : "snapshot.request", "Backlog request failed", failure);
      }
      if (options.propagateError) throw failure;
    } finally {
      if (timeout !== null) window.clearTimeout(timeout);
      if (request.current === controller) {
        request.current = null;
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void refresh();
    return () => {
      const active = request.current;
      request.current = null;
      active?.abort();
    };
  }, [refresh]);

  const activeWork = snapshot?.items.some(item =>
    ["Running", "Starting", "Ready"].includes(item.effective_state ?? ""));
  const refreshSeconds = snapshot?.usage_refresh?.status === "pending" ? 2
    : refreshFrequently || activeWork ? 5 : 30;

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, refreshSeconds * 1000);
    return () => window.clearInterval(timer);
  }, [refresh, refreshSeconds]);

  return { snapshot, loading: snapshot === null && refreshing, refreshing, error, refresh };
}

/** Subscribe to harness activity while enabled and the page is visible. */
export function useLiveActivity(initial: LiveActivity | undefined, enabled: boolean, snapshotGeneratedAt?: string | number): { runtime: LiveActivity | null; connected: boolean } {
  const [runtime, setRuntime] = useState<LiveActivity | null>(initial ?? null);
  const [streamConnected, setStreamConnected] = useState(false);
  const [, refreshFreshness] = useState(0);
  const observation = useRef(observeRuntime(initial ?? null, snapshotGeneratedAt));

  const acceptRuntime = useCallback((next: LiveActivity | null, observedAt: unknown) => {
    const candidate = observeRuntime(next, observedAt);
    if (!supersedesRuntime(observation.current, candidate)) return;
    observation.current = candidate;
    setRuntime(next);
  }, []);

  useEffect(() => {
    if (!enabled) {
      setStreamConnected(false);
      return;
    }
    let stream: EventSource | null = null;
    let monitorFailed = false;
    const disconnect = () => {
      if (stream) {
        stream.onmessage = null;
        stream.onerror = null;
        stream.close();
      }
      stream = null;
      setStreamConnected(false);
    };
    const connect = () => {
      disconnect();
      if (document.hidden) return;
      stream = new EventSource("/api/live/events");
      stream.onmessage = event => {
        try {
          const value: unknown = JSON.parse(event.data);
          if (isLiveActivity(value)) {
            monitorFailed = false;
            acceptRuntime(value, Date.now() / 1000);
            setStreamConnected(true);
            resolveNotification("live.stream");
            resolveNotification("live.message");
            resolveNotification("live_monitor.watch");
          }
        } catch (reason) {
          notifyFailure("live.message", "A live activity update could not be read", reason);
          setStreamConnected(false);
        }
      };
      stream.onerror = () => {
        setStreamConnected(false);
        if (!monitorFailed) notifyFailure("live.stream", "Live activity connection interrupted", undefined, "The dashboard will reconnect automatically. Backlog snapshots continue separately.");
      };
      stream.addEventListener("monitor-error", () => { monitorFailed = true; setStreamConnected(false); notifyFailure("live_monitor.watch", "Live activity watcher failed"); });
    };
    connect();
    document.addEventListener("visibilitychange", connect);
    window.addEventListener("beforeunload", disconnect);
    window.addEventListener("pagehide", disconnect);
    window.addEventListener("pageshow", connect);
    return () => {
      document.removeEventListener("visibilitychange", connect);
      window.removeEventListener("beforeunload", disconnect);
      window.removeEventListener("pagehide", disconnect);
      window.removeEventListener("pageshow", connect);
      disconnect();
    };
  }, [acceptRuntime, enabled]);

  useEffect(() => {
    const next = initial ?? null;
    const candidate = observeRuntime(next, snapshotGeneratedAt);
    if (!enabled) {
      observation.current = candidate;
      setRuntime(next);
      return;
    }
    if (!streamConnected) acceptRuntime(next, snapshotGeneratedAt);
  }, [acceptRuntime, enabled, initial, snapshotGeneratedAt, streamConnected]);

  const heartbeat = runtime?.heartbeat;
  const heartbeatInterval = runtime?.heartbeat_interval;
  useEffect(() => {
    if (!enabled || typeof heartbeat !== "number" || typeof heartbeatInterval !== "number" || heartbeatInterval <= 0) return;
    const delay = (heartbeat + 3 * heartbeatInterval) * 1000 - Date.now();
    if (delay <= 0) return;
    const timer = window.setTimeout(() => refreshFreshness(value => value + 1), delay + 1);
    return () => window.clearTimeout(timer);
  }, [enabled, heartbeat, heartbeatInterval]);

  return { runtime, connected: enabled ? streamConnected : Boolean(initial) };
}
