// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Shows every unfinished item and its recorded dependency relationships.

import { useId, useRef, useState } from "react";
import { displayStatus, itemTitle, primaryStates } from "../dashboard-model";
import { displayWords, strings } from "../model";
import type { DashboardSnapshot, LiveActivity, WorkItem } from "../model";
import { Empty } from "./Common";

function stateColor(state: string): string {
  if (state === "Running") return "running";
  if (["Blocked", "Stalled", "Failed", "Execution failed", "Abandoned"].includes(state)) return "stopped";
  if (state === "Holding") return "holding";
  if (state === "User Action Required") return "action";
  if (state === "Waiting") return "queued";
  if (state === "Awaiting acceptance") return "acceptance";
  if (state === "Ready") return "ready";
  if (state === "Starting") return "starting";
  if (state === "Awaiting resumption") return "resumption";
  if (state === "Awaiting Review") return "review";
  if (state === "Awaiting integration") return "integration";
  if (state === "Execution unconfirmed") return "unconfirmed";
  if (state === "Record missing") return "missing";
  if (state === "Superseded") return "superseded";
  return "unknown";
}

/** Keep unfinished records across all active queues, regardless of list filters. */
export function unfinishedItems(allItems: WorkItem[]) {
  return allItems.filter(item => item.active === true &&
    ![item.stored_state, item.effective_state].some(state => state === "Completed" || state === "Accepted"));
}

const CARD_WIDTH = 176;
const CARD_HEIGHT = 60;
const COLUMN_WIDTH = 252;
const LANE_GAP = 10;

export function dependencyGraph(allItems: WorkItem[], status: (item: WorkItem) => string) {
  const nodes = new Map(unfinishedItems(allItems).map(item => [item.item_id, item]));
  const recordedEdges = [...nodes.values()].flatMap(item => [...new Set(strings(item.dependencies))]
    .map(id => ({ from: id, to: item.item_id })));
  const drawableEdges = recordedEdges.filter(edge => nodes.has(edge.from));
  const successors = new Map([...nodes.keys()].map(id => [id, new Set<string>()]));
  for (const edge of drawableEdges) successors.get(edge.from)!.add(edge.to);
  const reachable = new Map([...nodes.keys()].map(id => {
    const seen = new Set<string>();
    const pending = [...successors.get(id)!];
    while (pending.length) {
      const next = pending.pop()!;
      if (seen.has(next)) continue;
      seen.add(next);
      pending.push(...successors.get(next)!);
    }
    return [id, seen] as const;
  }));
  // Preserve cycle evidence. Elsewhere omit a shortcut only when another route exists.
  const edges = drawableEdges.filter(({ from, to }) =>
    reachable.get(from)!.has(from) || reachable.get(to)!.has(to) ||
    ![...successors.get(from)!].some(via => via !== to && reachable.get(via)!.has(to)));
  const compare = (a: WorkItem, b: WorkItem) =>
    itemTitle(a).localeCompare(itemTitle(b)) || a.item_id.localeCompare(b.item_id);
  const ordered: WorkItem[] = [];
  const visited = new Set<string>();
  const visit = (item: WorkItem) => {
    if (visited.has(item.item_id)) return;
    visited.add(item.item_id);
    strings(item.dependencies).map(id => nodes.get(id)).filter((value): value is WorkItem => !!value)
      .sort(compare).forEach(visit);
    ordered.push(item);
  };
  [...nodes.values()].sort(compare).forEach(visit);
  const states = new Set([...nodes.values()].map(status));
  const orderedStates = [...primaryStates.filter(state => states.has(state)),
    ...[...states].filter(state => !primaryStates.includes(state)).sort()];
  // Allocate separate gutters and ports so incoming and outgoing routes never share a stem.
  const crossEdges = edges.filter(edge => status(nodes.get(edge.from)!) !== status(nodes.get(edge.to)!));
  const cardTop = Math.max(80, 76 + crossEdges.length * LANE_GAP);
  const incoming = (id: string) => edges.filter(edge => edge.to === id);
  const outgoing = (id: string) => edges.filter(edge => edge.from === id);
  const rowHeight = Math.max(80, CARD_HEIGHT + 24 + Math.max(0, ...[...nodes.keys()].map(id => incoming(id).length)) * LANE_GAP);
  let nextX = 0;
  const columns = orderedStates.map(state => {
    const entering = edges.filter(edge => status(nodes.get(edge.to)!) === state);
    const leaving = edges.filter(edge => status(nodes.get(edge.from)!) === state);
    const x = nextX + 24 + entering.length * LANE_GAP;
    nextX = x + CARD_WIDTH + 24 + leaving.length * LANE_GAP;
    return { state, x, items: ordered.filter(item => status(item) === state), entering, leaving };
  });
  const positioned = columns.flatMap(column => column.items.map((item, row) => ({
    item, state: column.state, x: column.x, y: cardTop + row * rowHeight
  })));
  const byId = new Map(positioned.map(node => [node.item.item_id, node]));
  const routes = edges.map(edge => {
    const from = byId.get(edge.from)!; const to = byId.get(edge.to)!;
    const sourceColumn = columns.find(column => column.state === from.state)!;
    const targetColumn = columns.find(column => column.state === to.state)!;
    const outputs = outgoing(edge.from); const inputs = incoming(edge.to);
    const x = from.x + CARD_WIDTH;
    const y = from.y + 12 + 36 * (outputs.indexOf(edge) + 1) / (outputs.length + 1);
    const endY = to.y + 12 + 36 * (inputs.indexOf(edge) + 1) / (inputs.length + 1);
    const exitX = x + 16 + sourceColumn.leaving.indexOf(edge) * LANE_GAP;
    const entryX = to.x - 16 - targetColumn.entering.indexOf(edge) * LANE_GAP;
    const lane = from.state === to.state ? to.y - 12 - inputs.indexOf(edge) * LANE_GAP
      : 54 + crossEdges.indexOf(edge) * LANE_GAP;
    // Reverse only the drawing: retain prerequisite-first layout and its separated ports.
    return { from: edge.to, to: edge.from, d: `M ${to.x} ${endY} H ${entryX} V ${lane} H ${exitX} V ${y} H ${x}` };
  });
  return { nodes: positioned, edges: routes, recordedEdges, columns,
    width: Math.max(280, nextX, columns.length * COLUMN_WIDTH),
    height: Math.max(180, ...positioned.map(node => node.y + CARD_HEIGHT + 24)) };
}

export function DependencyGraph({ snapshot, runtime, connected, selected, onSelect }: {
  snapshot: DashboardSnapshot; runtime: LiveActivity | null; connected: boolean;
  selected: string | null; onSelect: (id: string) => void;
}) {
  const marker = useId();
  const [zoom, setZoom] = useState(1);
  const scroll = useRef<HTMLDivElement>(null);
  const graph = dependencyGraph(snapshot.items, item => displayStatus(snapshot, runtime, connected, item));
  const changeZoom = (value: number) => {
    setZoom(Math.max(.01, Math.min(2, Math.round(value * 100) / 100)));
    scroll.current?.scrollTo(0, 0);
  };
  const byId = new Map(graph.nodes.map(node => [node.item.item_id, node]));
  const allById = new Map(snapshot.items.map(item => [item.item_id, item]));
  const states = graph.columns.map(column => column.state);
  if (!graph.nodes.length) return <Empty>No unfinished work items.</Empty>;
  return <div className="dependency-view">
    <p id="dependency-direction">Items share a status column, with prerequisites above their dependents where possible. Arrows point from an item to the prerequisite it waits for, leaving the item's left side and entering the prerequisite's right side; redundant shortcuts are hidden. Select an item to highlight its connections and open details below.</p>
    <ul className="dependency-legend" aria-label="Dependency state colors">{states.map(state => <li key={state}><span className={`dependency-swatch dependency-${stateColor(state)}`} />{displayWords(state)}</li>)}</ul>
    <div className="dependency-zoom" role="group" aria-label="Diagram zoom">
      <button type="button" aria-label="Zoom out" title="Zoom out" disabled={zoom <= .25} onClick={() => changeZoom(Math.max(.25, zoom - .25))}>−</button>
      <output aria-live="polite" aria-label="Zoom level">{Math.round(zoom * 100)}%</output>
      <button type="button" aria-label="Zoom in" title="Zoom in" disabled={zoom >= 2} onClick={() => changeZoom(zoom + .25)}>+</button>
      <button type="button" onClick={() => changeZoom(1)} title="Reset zoom to 100%">100%</button>
      <button type="button" onClick={() => changeZoom(Math.min(1, Math.floor((scroll.current?.clientWidth ?? graph.width) / graph.width * 100) / 100))}>Fit width</button>
    </div>
    <div ref={scroll} className="dependency-scroll" role="region" tabIndex={0} aria-label="Work-item map" aria-describedby="dependency-direction">
      <div className="dependency-extent" style={{ width: graph.width * zoom, height: graph.height * zoom }}>
      <div className="dependency-canvas" style={{ width: graph.width, height: graph.height, transform: `scale(${zoom})` }}>
        {graph.columns.map(column => <div key={column.state} data-column-state={column.state}
          className={`dependency-column dependency-${stateColor(column.state)}`} style={{ left: column.x - 8, width: CARD_WIDTH + 16, height: graph.height }}>
          <h3><span className="dependency-swatch" />{displayWords(column.state)} <span className="count">{column.items.length}</span></h3>
        </div>)}
        <svg width={graph.width} height={graph.height} aria-hidden="true">
          <defs><marker id={marker} markerWidth="10" markerHeight="10" refX="8" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M0,0 L8,4 L0,8 Z" fill="currentColor" /></marker></defs>
          {graph.edges.map(edge => {
            const highlighted = edge.from === selected || edge.to === selected;
            return <path key={`${edge.from}:${edge.to}`} data-from={edge.from} data-to={edge.to} data-highlighted={highlighted} d={edge.d} fill="none" stroke="currentColor" strokeWidth={highlighted ? 3 : 1.5} opacity={highlighted ? 1 : .8} markerEnd={`url(#${marker})`} />;
          })}
        </svg>
        {graph.nodes.map(({ item, state, x, y }) => {
          return <button key={item.item_id} type="button" data-item-id={item.item_id} data-state={state}
            className={`dependency-node dependency-${stateColor(state)}`}
            style={{ left: x, top: y, width: CARD_WIDTH, height: CARD_HEIGHT }} aria-pressed={selected === item.item_id}
            title={`${itemTitle(item)} (${item.item_id})`} onClick={() => onSelect(item.item_id)}>
            <span className="dependency-title">{itemTitle(item)}</span><span className="dependency-state">{displayWords(state)}</span>
          </button>;
        })}
      </div>
      </div>
    </div>
    <details className="dependency-relationships"><summary>Recorded relationships ({graph.recordedEdges.length})</summary>
      {graph.recordedEdges.length ? <ul>{graph.recordedEdges.map(edge => {
        const prerequisite = allById.get(edge.from);
        return <li key={`${edge.from}:${edge.to}`}>{itemTitle(byId.get(edge.to)!.item)} depends on {prerequisite
          ? <>{itemTitle(prerequisite)}{!byId.has(edge.from) && ` (${displayWords(displayStatus(snapshot, runtime, connected, prerequisite))}; outside the unfinished map)`}</>
          : <>Missing record: {edge.from}</>}.</li>;
      })}</ul> : <p>No prerequisites are recorded for these items.</p>}
    </details>
  </div>;
}
