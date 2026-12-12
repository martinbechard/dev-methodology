// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// Responsibility: Reconcile retained measurements into the viewer's local calendar days.
import { numeric, object, records, text, type JsonObject } from "./model";

const metrics = ["input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens"] as const;

export function localDay(value: unknown): string {
  const date = typeof value === "string" ? new Date(value) : null;
  if (!date || !Number.isFinite(date.getTime())) return "unallocated";
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function sum(rows: JsonObject[]): JsonObject {
  return Object.fromEntries(metrics.map(key => {
    const values = rows.map(row => numeric(row[key])).filter((value): value is number => value !== null);
    return [key, values.length ? values.reduce((a, b) => a + b, 0) : null];
  }));
}

interface LocalUsage extends JsonObject { today: string; events: JsonObject[]; days: JsonObject[]; limited: boolean }

export function localOperationalUsage(value: unknown, now = new Date()): LocalUsage {
  const data = object(value);
  const grouped = new Map<string, JsonObject[]>();
  for (const event of records(data.events)) {
    // Retain each observation instant: one server day can span two viewer days.
    const allocations = records(event.allocations);
    for (const sample of allocations.length ? allocations : [event]) {
      const day = localDay(sample.timestamp);
      const row = { ...event, ...sample, day };
      const key = JSON.stringify([event.event_id, day]);
      const group = grouped.get(key) ?? [];
      group.push(row);
      grouped.set(key, group);
    }
  }
  const events: JsonObject[] = [...grouped.values()].map(rows => ({
    ...rows[0], ...sum(rows),
    timestamp: rows.map(row => text(row.timestamp, "")).sort((a, b) => Date.parse(a) - Date.parse(b)).at(-1) || null,
    coverage: rows.every(row => row.coverage === "unknown") ? "unknown"
      : rows.every(row => row.coverage === "measured") ? "measured" : "partial",
    gaps: [...new Set(rows.flatMap(row => Array.isArray(row.gaps) ? row.gaps.filter((gap): gap is string => typeof gap === "string") : []))],
  }));
  const today = localDay(now.toISOString());
  const limited = Boolean(data.source_failed || data.catching_up || (Array.isArray(data.gaps) && data.gaps.length));
  const days = [...new Set([today, ...events.map(row => text(row.day))])].sort().reverse().map(day => {
    const rows = events.filter(row => row.day === day);
    return { day, ...sum(rows), event_count: rows.length,
      coverage: limited || !rows.length || rows.some(row => row.coverage !== "measured") ? "partial" : "retained" };
  });
  return { ...data, today, events, days, limited };
}
