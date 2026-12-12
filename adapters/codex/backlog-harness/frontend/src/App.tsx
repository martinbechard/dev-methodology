// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Composes the React backlog dashboard and coordinates cross-view navigation.

import { useCallback, useState, type ReactNode } from "react";
import { timestamp } from "./dashboard-model";
import { useLiveActivity, useDashboardSnapshot } from "./hooks";
import { displayDate, object, path, records, type DashboardSnapshot } from "./model";
import { CurrentActivity, LifecycleHistory, LiveActivityPanel, StatusMetrics } from "./components/ActivityCharts";
import { EvidenceProvider } from "./components/Common";
import { DecisionProvider } from "./components/Decisions";
import { ExecutionClock } from "./components/ExecutionUsage";
import { QueueSection } from "./components/Queue";
import { Timeline } from "./components/Timeline";
import { DataHealthSection, UsageSection } from "./components/UsageHealth";
import { Notifications } from "./components/Notifications";
import { OperationalUsage } from "./components/OperationalUsage";
import { HarnessSettings } from "./components/HarnessSettings";
import { WorkItemWorkspace } from "./components/WorkItems";

function LazySection({ id, summary, children }: { id: string; summary: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [visited, setVisited] = useState(false);
  return <details id={id} className="supplementary" open={open} onToggle={event => { const next = event.currentTarget.open; setOpen(next); if (next) setVisited(true); }}>
    <summary>{summary}</summary>
    {visited && children}
  </details>;
}

function GlobalTimeline({ snapshot, onSelectItem }: { snapshot: DashboardSnapshot; onSelectItem: (itemId: string) => void }) {
  const events = records(path(snapshot, "transparency", "items")).flatMap(item => records(item.timeline).map(event => ({ ...event, item_id: item.item_id })));
  const truncated = object(snapshot.history).truncated || object(path(snapshot, "transparency", "freshness")).history_truncated;
  return <>
    <div className="section-intro"><h2>Work timeline</h2></div>
    {Boolean(truncated) && <p className="notice">History is limited to the configured evidence window.</p>}
    <Timeline events={events} scope="global" onSelectItem={onSelectItem} />
  </>;
}

/** Render the complete React backlog dashboard. */
export function App() {
  const [dependenciesOpen, setDependenciesOpen] = useState(false);
  const state = useDashboardSnapshot(dependenciesOpen);
  const [activityOpen, setActivityOpen] = useState(false);
  const [status, setStatus] = useState("Ready");
  const selectStatus = (value: string) => { setStatus(value); setDependenciesOpen(false); };
  const live = useLiveActivity(state.snapshot?.runtime, true, state.snapshot?.generated_at);
  const [requestedItem, setRequestedItem] = useState<{ id: string; request: number } | null>(null);
  const clearRequestedItem = useCallback(() => setRequestedItem(null), []);
  const navigateToItem = useCallback((itemId: string) => {
    if (!state.snapshot?.items.some(item => item.item_id === itemId)) return;
    setActivityOpen(false);
    setDependenciesOpen(false);
    setRequestedItem(previous => ({ id: itemId, request: (previous?.request ?? 0) + 1 }));
  }, [state.snapshot]);
  const decisionsEnabled = state.snapshot && object(state.snapshot.decisions).enabled === true;
  const modeControlEnabled = state.snapshot?.scheduling_control?.enabled === true;

  const updated = timestamp(state.snapshot?.generated_at);

  return <EvidenceProvider><ExecutionClock>
    <header><a className="brand" href="/" aria-label="Backlog dashboard home"><span className="brand-mark">B</span> Backlog</a><div className="header-right"><OperationalUsage value={state.snapshot?.operational_usage} refresh={state.snapshot?.usage_refresh} /><HarnessSettings /><Notifications items={state.snapshot?.items} onSelectItem={navigateToItem} />{state.snapshot && !decisionsEnabled && !modeControlEnabled && <span className="readonly">Read only</span>}<button id="dependencies-toggle" type="button" disabled={!state.snapshot} aria-pressed={dependenciesOpen} aria-haspopup="dialog" aria-controls="dependency-window" onClick={() => { setDependenciesOpen(true); setActivityOpen(false); }}>Dependencies</button><button id="activity-toggle" type="button" aria-expanded={activityOpen} aria-controls="activity-drawer" onClick={() => setActivityOpen(open => !open)}>Activity</button><div className="snapshot-refresh"><button id="refresh" type="button" disabled={state.loading} onClick={() => void state.refresh()}>Refresh</button><span id="updated" className="muted" title={updated !== null ? displayDate(state.snapshot?.generated_at) : undefined}>{updated !== null ? `Data as of ${new Date(updated).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : state.loading ? "Loading backlog…" : "Snapshot time unavailable"}</span></div></div></header>
    <main className="dashboard-main">
      <h1 className="sr-only">Backlog</h1>
      {(state.error || state.snapshot?.collection_result === "failed_retained") && <div id="error" className="notice" role="alert">Backlog refresh failed. Displayed statuses are from {displayDate(state.snapshot?.generated_at)} and may be out of date. Open system notifications for details.</div>}
      {state.snapshot && <DecisionProvider snapshot={state.snapshot} onPersisted={state.refresh}>
        {snapshot => <>
          <StatusMetrics snapshot={snapshot} runtime={live.runtime} connected={live.connected} selected={status} onSelect={selectStatus} />
        {activityOpen && <aside id="activity-drawer" className="activity-drawer" aria-labelledby="activity-title">
          <div className="activity-drawer-heading"><div><h1 id="activity-title">Activity</h1></div><button type="button" onClick={() => setActivityOpen(false)}>Close activity</button></div>
          <LiveActivityPanel onSelectItem={navigateToItem} snapshot={snapshot} runtime={live.runtime} connected={live.connected} embedded />
          <details className="activity-work-summary">
            <summary>Work summary</summary>
            <CurrentActivity snapshot={snapshot} onNavigateToItem={navigateToItem} embedded />
          </details>
        </aside>}
        <WorkItemWorkspace refreshFailed={Boolean(state.error || snapshot.collection_result === "failed_retained")} showDependencies={dependenciesOpen} setShowDependencies={setDependenciesOpen} status={status} setStatus={setStatus} snapshot={snapshot} runtime={live.runtime} connected={live.connected} onRefresh={state.refresh} requestedItemId={requestedItem?.id} navigationRequest={requestedItem?.request} onRequestedHandled={clearRequestedItem} />
        <LifecycleHistory snapshot={snapshot} runtime={live.runtime} connected={live.connected} />
        <QueueSection snapshot={snapshot} runtime={live.runtime} connected={live.connected} onRefresh={state.refresh} />
        <LazySection id="view-history" summary="All-item timeline"><GlobalTimeline snapshot={snapshot} onSelectItem={navigateToItem} /></LazySection>
        <LazySection id="view-usage" summary="Usage"><UsageSection snapshot={snapshot} onSelectItem={navigateToItem} /></LazySection>
        <LazySection id="view-health" summary="Data health"><DataHealthSection snapshot={snapshot} /></LazySection>
        </>}
      </DecisionProvider>}
    </main>
  </ExecutionClock></EvidenceProvider>;
}
