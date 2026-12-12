// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// The notification feed is independent of the expensive backlog snapshot.
import { useCallback, useEffect, useRef, useState } from "react";
import { object, displayDate, type WorkItem } from "../model";
import { ApiError } from "../api";
import { NotificationEvidence, validEvidence } from "./NotificationEvidence";
import { notifyFailure, readBrowserNotifications, resolveNotification, useBrowserNotifications, type SystemNotification } from "../notifications";

function parseFeed(value: unknown): { items: SystemNotification[]; csrf: string } {
  const feed = object(value);
  if (typeof feed.csrf !== "string" || !Array.isArray(feed.items) || !feed.items.every(value => {
    const row = object(value);
    return Number.isInteger(row.id) && typeof row.source === "string" && typeof row.title === "string"
      && typeof row.action === "string" && typeof row.unread === "boolean" && typeof row.first_at === "string"
      && typeof row.last_at === "string" && Number.isInteger(row.occurrences)
      && (row.error_type === null || typeof row.error_type === "string")
      && (row.resolved_at === null || typeof row.resolved_at === "string")
      && (row.evidence === undefined || validEvidence(row.evidence))
      && (row.history === undefined || (typeof object(row.history).legacy_unavailable === "boolean"
        && Number.isInteger(object(row.history).expired_events) && Number(object(row.history).expired_events) >= 0));
  })) throw new Error("Invalid notification feed");
  return feed as { items: SystemNotification[]; csrf: string };
}

function relatedItem(source: string, items: WorkItem[]): WorkItem | undefined {
  // Match the producer's complete source format against known opaque identities.
  const matches = items.filter(item => source === `execution_usage.${item.item_id}`
    || (source.startsWith(`deadline.${item.item_id}.`)
      && /^\d+$/.test(source.slice(`deadline.${item.item_id}.`.length))));
  return matches.length === 1 ? matches[0] : undefined;
}

export function Notifications({ items: workItems = [], onSelectItem }: {
  items?: WorkItem[]; onSelectItem?: (itemId: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [feed, setFeed] = useState<{ items: SystemNotification[]; csrf: string }>({ items: [], csrf: "" });
  const [showRecovered, setShowRecovered] = useState(false);
  const [saving, setSaving] = useState(false);
  const local = useBrowserNotifications();
  const requestVersion = useRef(0);
  const items = [...local.filter(item => !feed.items.some(server => server.source === item.source)), ...feed.items].sort((a, b) => b.last_at.localeCompare(a.last_at));
  const active = items.filter(item => !item.resolved_at);
  const recovered = items.length - active.length;
  const visible = showRecovered ? items : active;
  const unread = active.filter(item => item.unread).length;
  const refresh = useCallback(async (signal?: AbortSignal) => {
    const version = ++requestVersion.current;
    try {
      const response = await fetch("/api/notifications", { cache: "no-store", signal });
      if (!response.ok) throw new ApiError(response.status, "Notification feed unavailable", response.headers.get("X-Notification-Source"));
      const next = parseFeed(await response.json());
      if (version === requestVersion.current) setFeed(next);
      resolveNotification("notifications.feed");
    } catch (reason) {
      notifyFailure("notifications.feed", "System notifications could not be refreshed", reason,
        "The server may be unavailable. Browser failures remain visible here; the feed will retry automatically.");
    }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(controller.signal); }, 5000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [refresh]);
  const markRead = async (selected: SystemNotification[]) => {
    const ids = selected.filter(item => typeof item.id === "number").map(item => item.id);
    setSaving(true);
    ++requestVersion.current;
    try {
      if (ids.length) {
        const response = await fetch("/api/notifications/read", { method: "POST",
          headers: { "Content-Type": "application/json", "X-Notification-Token": feed.csrf }, body: JSON.stringify({ ids }) });
        if (!response.ok) throw new ApiError(response.status, "Read state could not be saved", response.headers.get("X-Notification-Source"));
        const next = parseFeed(await response.json());
        ++requestVersion.current;
        setFeed(next);
      }
      readBrowserNotifications([...selected.map(item => item.id), ...local.filter(item => selected.some(row => row.source === item.source)).map(item => item.id)]);
      resolveNotification("notifications.read");
    } catch (reason) {
      notifyFailure("notifications.read", "Notifications could not be marked read", reason);
    } finally { setSaving(false); }
  };
  return <>
    <button className="notification-bell" type="button" title="System notifications" aria-label={`System notifications, ${unread} unread`}
      onClick={() => dialog.current?.showModal()}>
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" /></svg>
      {unread > 0 && <span className="notification-count" aria-hidden="true">{unread > 99 ? "99+" : unread}</span>}
    </button>
    <span className="sr-only" role="status">{unread} unread system notifications</span>
    <dialog ref={dialog} className="notifications-dialog" aria-labelledby="notifications-title">
      <div className="notifications-heading"><h2 id="notifications-title">System notifications</h2><button type="button" onClick={() => dialog.current?.close()} aria-label="Close system notifications" title="Close notifications">×</button></div>
      <div className="notifications-toolbar"><span>{unread} unread</span><button type="button" disabled={!unread || saving} onClick={() => void markRead(active.filter(item => item.unread))}>Mark all read</button></div>
      {recovered > 0 && <button type="button" aria-expanded={showRecovered} onClick={() => setShowRecovered(!showRecovered)}>{showRecovered ? "Hide recovered" : "Show recovered"} ({recovered})</button>}
      {!visible.length && <p className="empty">No active system notifications.</p>}
      <ul className="notifications-list">{visible.map(item => {
        const target = relatedItem(item.source, workItems);
        const usageNotice = item.source.startsWith("execution_usage.");
        return <li key={item.id} className={item.unread ? "unread" : ""}>
        <div className="notification-heading"><strong>{item.title}</strong><span className="badge">{item.resolved_at ? "Recovered" : "Reported"}</span></div>
        <p>{item.resolved_at ? "The latest check succeeded. This notification is retained as history." : usageNotice
          ? "Usage could not be fully measured for this work item. Backlog status is unaffected." : item.action}</p><p className="legend">{displayDate(item.last_at)}{item.unread ? " · Unread" : ""}</p>
        {item.resolved_at && <p className="legend">Recovered {displayDate(item.resolved_at)}</p>}
        {target && onSelectItem && <button type="button" aria-label={`Open current work item: ${target.title || target.item_id}`} onClick={() => {
          dialog.current?.close();
          onSelectItem(target.item_id);
        }}>Open current work item</button>}
        {!target && (usageNotice || item.source.startsWith("deadline.")) && <p>The related work item is not in the loaded backlog. Refresh the backlog, then ask the harness maintainer to inspect this component and report time if it is still missing.</p>}
        <NotificationEvidence item={item} />
        {item.unread && <button type="button" disabled={saving} onClick={() => void markRead([item])}>Mark read</button>}
      </li>; })}</ul>
    </dialog>
  </>;
}
