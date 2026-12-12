// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// Browser failures stay visible even when the server cannot serve notifications.
import { useSyncExternalStore } from "react";
import { ApiError } from "./api";

export interface SystemNotification {
  id: number | string;
  source: string;
  title: string;
  action: string;
  error_type: string | null;
  first_at: string;
  last_at: string;
  occurrences: number;
  unread: boolean;
  resolved_at: string | null;
  evidence?: NotificationEvent[];
  history?: { legacy_unavailable: boolean; expired_events: number };
}

export interface NotificationEvent {
  id: string;
  occurrence_id: string;
  kind: "incident" | "recovery" | "publication";
  at: string;
  reason_code: string;
  error_type: string | null;
  context: Record<string, string | number>;
}

let notices: SystemNotification[] = [];
const listeners = new Set<() => void>();
const storageKey = "backlog-system-notifications-v1";
let storageAvailable = true;
const emit = () => {
  if (storageAvailable) {
    try { localStorage.setItem(storageKey, JSON.stringify(notices)); }
    catch (reason) {
      storageAvailable = false;
      notifyFailure("notifications.browser-storage", "Browser notification history cannot be saved", reason,
        "Enable browser storage to retain browser failures and read state after reload.");
    }
  }
  for (const listener of listeners) listener();
};

export function notifyFailure(source: string, title: string, reason?: unknown, action = "Retry the action. If it persists, check the dashboard service.") {
  if (reason instanceof DOMException && reason.name === "AbortError") return;
  // A server-reported condition and its browser fallback share one identity.
  if (reason instanceof ApiError && reason.notificationSource) source = reason.notificationSource;
  const now = new Date().toISOString();
  const previous = notices.find(item => item.source === source);
  if (previous && !previous.resolved_at && previous.title === title && previous.action === action
      && previous.error_type === (reason instanceof Error ? reason.name : null)) return;
  notices = previous ? notices.map(item => item === previous ? { ...item, title, action, last_at: now, occurrences: item.occurrences + Number(Boolean(item.resolved_at)), unread: item.unread || Boolean(item.resolved_at), resolved_at: null, error_type: reason instanceof Error ? reason.name : null } : item)
    : [{ id: `browser:${source}:${now}`, source, title, action,
        error_type: reason instanceof Error ? reason.name : null,
        first_at: now, last_at: now, occurrences: 1, unread: true, resolved_at: null }, ...notices].slice(0, 50);
  emit();
}

export function resolveNotification(source: string) {
  if (!notices.some(item => item.source === source && !item.resolved_at)) return;
  notices = notices.map(item => item.source === source && !item.resolved_at
    ? { ...item, resolved_at: new Date().toISOString(), unread: true } : item);
  emit();
}

export function readBrowserNotifications(ids: Array<number | string>) {
  notices = notices.map(item => ids.includes(item.id) ? { ...item, unread: false } : item);
  emit();
}

export function useBrowserNotifications() {
  return useSyncExternalStore(listener => { listeners.add(listener); return () => { listeners.delete(listener); }; }, () => notices);
}

// Restore only our bounded display records. Malformed browser state is a visible failure.
try {
  const saved: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
  if (!Array.isArray(saved) || !saved.every(item => item && typeof item.id === "string"
    && typeof item.source === "string" && typeof item.title === "string" && typeof item.action === "string"
    && typeof item.first_at === "string" && typeof item.last_at === "string" && typeof item.unread === "boolean"
    && Number.isInteger(item.occurrences) && (item.resolved_at === null || typeof item.resolved_at === "string"))) {
    throw new Error("Invalid saved notifications");
  }
  notices = saved.slice(0, 50) as SystemNotification[];
} catch (reason) {
  notifyFailure("notifications.restore", "Browser notification history could not be restored", reason,
    "New notifications remain available. Earlier browser notification history may be missing.");
}
