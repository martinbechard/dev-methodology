// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents the stable work-item list and selected-item workspace.

import { ItemUsage } from "./ExecutionUsage";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { executionNotice, displayStatus, itemEvidence, itemTitle, sortItems, statusCounts, visibleStatusTiles } from "../dashboard-model";
import type { DashboardSnapshot, LiveActivity } from "../model";
import { displayDate, numeric, path, text } from "../model";
import { Badge, Empty } from "./Common";
import { ItemDetail } from "./ItemDetail";
import { DependencyGraph, unfinishedItems } from "./DependencyGraph";

/** Keep the map in a native floating dialog with keyboard focus and Escape dismissal. */
function DependencyWindow({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!;
    const previous = document.activeElement;
    element.showModal();
    return () => {
      element.close();
      if (previous instanceof HTMLElement) previous.focus({ preventScroll: true });
    };
  }, []);
  return <dialog id="dependency-window" ref={dialog} className="dependency-window" aria-labelledby="dependency-window-title"
    onCancel={event => { event.preventDefault(); onClose(); }}>
    <div className="dependency-window-heading"><h2 id="dependency-window-title">Work-item map</h2>
      <button type="button" autoFocus aria-label="Close dependency map" title="Close dependency map" onClick={onClose}>×</button></div>
    {children}
  </dialog>;
}

/** Render the stable work-item list and selected detail. */
export function WorkItemWorkspace({ snapshot, runtime, connected, onRefresh, requestedItemId, navigationRequest, onRequestedHandled, status, setStatus, showDependencies, setShowDependencies, refreshFailed }: {
  refreshFailed: boolean;
  showDependencies: boolean;
  setShowDependencies: (open: boolean) => void;
  status: string;
  setStatus: (status: string) => void;
  snapshot: DashboardSnapshot;
  runtime: LiveActivity | null;
  connected: boolean;
  onRefresh: () => Promise<void>;
  requestedItemId?: string | null;
  navigationRequest?: number;
  onRequestedHandled?: () => void;
}) {
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("created-desc");
  const [selected, setSelected] = useState<string | null>(null);
  const [mapSelected, setMapSelected] = useState<string | null>(null);
  const workspace = useRef<HTMLElement>(null);
  const visibleStates = visibleStatusTiles(statusCounts(snapshot, runtime, connected));
  const selectedItem = snapshot.items.find(item => item.item_id === selected);
  // Keep a status-changing decision visible when its former tile disappears.
  const effectiveStatus = visibleStates.includes(status) ? status
    : selectedItem ? displayStatus(snapshot, runtime, connected, selectedItem) : "Ready";
  const items = useMemo(() => sortItems(snapshot.items.filter(item => displayStatus(snapshot, runtime, connected, item) === effectiveStatus && `${itemTitle(item)} ${item.item_id}`.toLowerCase().includes(search.toLowerCase())), sort), [connected, effectiveStatus, runtime, search, snapshot, sort]);
  useEffect(() => {
    if (effectiveStatus !== status) setStatus(effectiveStatus);
  }, [effectiveStatus, setStatus, status]);
  const mapItems = useMemo(() => unfinishedItems(snapshot.items), [snapshot.items]);
  useEffect(() => {
    if (!items.some(item => item.item_id === selected)) setSelected(items[0]?.item_id ?? null);
  }, [items, selected]);
  useEffect(() => {
    if (!mapItems.some(item => item.item_id === mapSelected)) setMapSelected(mapItems[0]?.item_id ?? null);
  }, [mapItems, mapSelected]);
  useEffect(() => {
    if (!requestedItemId || !snapshot.items.some(item => item.item_id === requestedItemId)) return;
    setSearch("");
    setStatus(displayStatus(snapshot, runtime, connected, snapshot.items.find(item => item.item_id === requestedItemId)!));
    setShowDependencies(false);
    setSelected(requestedItemId);
    onRequestedHandled?.();
    window.requestAnimationFrame(() => {
      workspace.current?.scrollIntoView({ block: "start", behavior: "smooth" });
      workspace.current?.focus({ preventScroll: true });
    });
  }, [connected, navigationRequest, onRequestedHandled, requestedItemId, runtime, setStatus, setShowDependencies, snapshot]);
  const choose = useCallback((itemId: string) => {
    // Linked items must remain visible to the selection reconciliation effect.
    if (!items.some(item => item.item_id === itemId)) {
      setSearch("");
      const target = snapshot.items.find(item => item.item_id === itemId);
      if (target) setStatus(displayStatus(snapshot, runtime, connected, target));
      setShowDependencies(false);
    }
    setSelected(itemId);
  }, [connected, items, runtime, setStatus, setShowDependencies, snapshot]);
  const navigate = useCallback((itemId: string) => {
    choose(itemId);
    workspace.current?.scrollIntoView({ block: "start", behavior: "smooth" });
    workspace.current?.focus({ preventScroll: true });
  }, [choose]);
  return <section id="view-work" ref={workspace} tabIndex={-1}>
    <div className="work-layout">
      <div className="panel item-panel">
        <div className="panel-heading work-list-heading"><h2>Work items <span id="item-count" className="count">{items.length === snapshot.items.length ? items.length : `${items.length} / ${snapshot.items.length}`}</span></h2>
          <div className="list-order"><label htmlFor="sort">Sort</label><select id="sort" value={sort} onChange={event => setSort(event.target.value)}><option value="created-desc">Newest created</option><option value="created-asc">Oldest created</option><option value="updated-desc">Recently updated</option><option value="updated-asc">Least recently updated</option><option value="title">Title</option></select></div>
        </div>
        <div className="filters work-list-search"><label className="search"><span className="sr-only">Search work items</span><input id="search" type="search" placeholder="Search title or item ID…" value={search} onChange={event => setSearch(event.target.value)} /></label><button id="clear-search" type="button" disabled={!search} onClick={() => setSearch("")}>clear</button></div>
        <div id="items" className="item-list">{items.length === 0 ? <Empty>No work items match these filters.</Empty> : items.map(item => {
          const evidence = itemEvidence(snapshot, item.item_id);
          const reason = path(evidence, "dependency_context", "reason") ?? path(evidence, "lifecycle_context", "reason") ?? path(evidence, "blocker", "reason");
          const attempts = item.stored_state === "Waiting" ? null : numeric(path(evidence, "attempts", "current"));
          return <button type="button" key={item.item_id} data-item-id={item.item_id} className={`item-row${selected === item.item_id ? " selected" : ""}`} aria-pressed={selected === item.item_id} onClick={() => choose(item.item_id)}><p className="item-title">{itemTitle(item)}</p><div className="item-meta"><Badge>{displayStatus(snapshot, runtime, connected, item)}</Badge>{attempts !== null && <span>{attempts.toLocaleString()} recorded {attempts === 1 ? "attempt" : "attempts"}</span>}</div>{executionNotice(runtime, connected, item) && <p className="item-reason">{executionNotice(runtime, connected, item)}</p>}<ItemUsage snapshot={snapshot} runtime={runtime} connected={connected} itemId={item.item_id} /><div className="item-dates"><span title={text(path(item, "date_provenance", "created_at", "kind"), "")}>Created {displayDate(item.created_at)}</span><span title={text(path(item, "date_provenance", "updated_at", "kind"), "")}>Updated {displayDate(item.updated_at)}</span></div>{item.effective_state !== "Completed" && Boolean(reason) && <p className="item-reason">{text(reason)}</p>}</button>;
        })}</div>
      </div>
      {!showDependencies && <ItemDetail snapshot={snapshot} runtime={runtime} connected={connected} itemId={selected} onSelectItem={navigate} onRefresh={onRefresh} />}
    </div>
    {showDependencies && <DependencyWindow onClose={() => setShowDependencies(false)}>
      <p className="dependency-freshness" role={refreshFailed ? "alert" : undefined}>{refreshFailed
        ? `Refresh failed. Statuses are from ${displayDate(snapshot.generated_at)}; automatic retries continue.`
        : `Updates automatically · Data as of ${displayDate(snapshot.generated_at)}`}</p>
      <div className="work-layout dependency-layout">
        <div className="panel item-panel"><div className="panel-heading"><span id="map-item-count" className="count">{mapItems.length}</span> unfinished items</div>
          <DependencyGraph snapshot={snapshot} runtime={runtime} connected={connected} selected={mapSelected} onSelect={setMapSelected} />
        </div>
        <ItemDetail snapshot={snapshot} runtime={runtime} connected={connected} itemId={mapSelected} onSelectItem={itemId => {
          if (mapItems.some(item => item.item_id === itemId)) setMapSelected(itemId);
          else { setShowDependencies(false); navigate(itemId); }
        }} onRefresh={onRefresh} />
      </div>
    </DependencyWindow>}
  </section>;
}
