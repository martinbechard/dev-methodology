"""All-status item totals from canonical turns and explicitly linked execution families.

Retained invocation logs and historical receipts are the durable source. Rebuilding
this bounded, incremental projection does not depend on an item's current status.
"""
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .execution_usage import ExecutionUsageCollector, RATES_CHECKED_AT, seconds
from .item_usage_evidence import proven_item_window, registered_evidence, verified_handoff_at
from .usage import METRICS, _number


def interval_seconds(intervals):
    """Count overlapping execution intervals once; leave queue and retry waits out."""
    total, end = 0, None
    for start, finish in sorted(intervals):
        total += max(0, finish - max(start, end if end is not None else start))
        end = max(end if end is not None else finish, finish)
    return total


class ItemUsageCollector:
    def __init__(self, codex_home=None, byte_budget=64_000_000, *, repository=None, directory=None,
                 verify_admissions=False):
        self.execution = ExecutionUsageCollector(codex_home, byte_budget)
        self.repository = str(Path(repository).resolve()) if repository else None
        self.directory = Path(directory) if directory else None
        self.verify_admissions = verify_admissions
        self.saved_turns = {}

    def _connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.directory / "item-usage.sqlite", timeout=5)
        db.executescript("CREATE TABLE IF NOT EXISTS metadata(project TEXT PRIMARY KEY);"
                         "CREATE TABLE IF NOT EXISTS turns(identity TEXT PRIMARY KEY, data TEXT NOT NULL);")
        prior = db.execute("SELECT project FROM metadata").fetchone()
        if not self.repository or (prior and prior[0] != self.repository):
            db.close()
            raise ValueError("Item usage storage requires its bound repository")
        db.execute("INSERT OR IGNORE INTO metadata VALUES(?)", (self.repository,))
        return db

    def turn_records(self):
        """Return the retained deduplicated turn ledger for deterministic reports."""
        if not self.directory:
            return []
        with closing(self._connect()) as db:
            saved = db.execute("SELECT identity, data FROM turns").fetchall()
        output = []
        for identity, value in saved:
            thread_id, turn_id = json.loads(identity)
            row = json.loads(value)
            measurement = row.get("measurement")
            compaction = row.get("compaction", {})
            output.append({"item_id": row.get("item_id"),
                           "execution_id": row.get("execution_id"),
                           "thread_id": thread_id, "turn_id": turn_id,
                           "compaction_only": measurement is None,
                           **(measurement or {}),
                           **compaction})
        return output

    def collect(self, items, usage, app_usage, runtime, retained_records=(), *, verified_handoffs=None):
        if self.directory:
            with closing(self._connect()) as db, db:
                self.saved_turns = {tuple(json.loads(key)): json.loads(value) for key, value in db.execute("SELECT identity,data FROM turns")}
        retained = {(r.get("thread_id"), r.get("turn_id")): r for r in retained_records}
        # Current canonical attribution and conflicts override retained source facts.
        for index, row in enumerate(usage.get("records", [])):
            identity = (row.get("thread_id"), row.get("turn_id")) if row.get("thread_id") and row.get("turn_id") else ("unknown", index)
            retained[identity] = row
        records = list(retained.values())
        grouped = defaultdict(list)
        for row in records:
            if row.get("item_id"):
                grouped[row["item_id"]].append(row)
        active = {a["id"]: a for a in (runtime or {}).get("agents", []) if a.get("item") and a.get("id")}
        bindings = {b["invocation_id"]: b for b in app_usage.get("invocations", []) if b.get("item_id")}
        executions = defaultdict(list)
        for row in records:
            if row.get("item_id"):
                executions[row.get("invocation_id") or row.get("execution_id")].append(row)
        agents, admitted = [], []
        for identity, rows in executions.items():
            item_ids = {row["item_id"] for row in rows}
            if not identity or len(item_ids) != 1:
                continue
            item_id = next(iter(item_ids))
            turns = sorted({(r["thread_id"], r["turn_id"]) for r in rows
                            if r.get("thread_id") and r.get("turn_id") and r.get("identity_kind") == "explicit"
                            and r.get("measurement_status") != "ambiguous"})
            if not turns:
                continue
            binding = bindings.get(identity, {"invocation_id": identity, "item_id": item_id,
                "threads": sorted({t[0] for t in turns}), "turns": turns, "fresh_threads": []})
            if binding["item_id"] != item_id:
                continue
            starts = [r["started_unix"] for r in rows if _number(r.get("started_unix")) is not None]
            ends = [r["completed_unix"] for r in rows if _number(r.get("completed_unix")) is not None]
            agent = {"id": identity, "item": item_id, "started_at": min(starts, default=None),
                     "finished_at": max(ends, default=None), "active": identity in active}
            if identity in active:
                agent.update(active[identity])
                agent["finished_at"] = None
            agents.append(agent)
            admitted.append(binding)
        # Active executions without a first usage record still have an honest pending state.
        present = {a["id"] for a in agents}
        for identity, agent in active.items():
            if identity not in present:
                agents.append(agent)
                if identity in bindings:
                    admitted.append(bindings[identity])
        agents.sort(key=lambda a: a["id"] not in active)
        measured = self.execution.collect({"agents": agents}, {"invocations": admitted, "records": records}, include_turns=True)
        details = defaultdict(list)
        for row in measured:
            details[row["item_id"]].append(row)
        observed_at = seconds((runtime or {}).get("heartbeat")) or seconds(usage.get("generated_at"))
        sources = usage.get("sources", [])
        source_incomplete = any(s.get("result") != "success" for s in sources)
        history_coverage = "complete" if sources and not source_incomplete else "partial" if sources else "unavailable"
        evidence = (registered_evidence(self.repository)
                    if self.verify_admissions and (source_incomplete or verified_handoffs is not None) else [])
        ownership = {(r.get("thread_id"), r.get("turn_id")): r.get("item_id") for r in records
                     if r.get("thread_id") and r.get("turn_id")}
        execution_owners = {r.get("invocation_id") or r.get("execution_id"): r.get("item_id") for r in records}
        output = []
        for item in items:
            item_id = item["item_id"]
            local = grouped[item_id]
            linked = details[item_id]
            turns, gaps = {}, set()
            turn_executions = defaultdict(set)
            saved_execution_ids = set()
            for index, row in enumerate(local):
                key = (row.get("thread_id"), row.get("turn_id")) if row.get("thread_id") and row.get("turn_id") else ("unknown", index)
                turns[key] = {"usage": row.get("usage", {}), "cost_usd": None, "cost_complete": False,
                              "partial": row.get("measurement_status") not in {"measured", "recorded_zero"}}
                if row.get("measurement_status") == "ambiguous":
                    turns[key]["conflict"] = True
                turn_executions[key].add(row.get("invocation_id") or row.get("execution_id"))
                if not self.directory or key[0] == "unknown":
                    continue
                saved = self.saved_turns.get(key, {})
                completed = row.get("completed_unix")
                if turns[key].get("conflict") and completed is None:
                    completed = saved.get("compaction", {}).get("compaction_completed_unix")
                if completed is None:
                    continue
                if saved.get("item_id") != item_id:
                    saved = {"item_id": item_id, "execution_id": row.get("invocation_id") or row.get("execution_id")}
                if turns[key].get("conflict") or "compaction" not in saved:
                    saved["compaction"] = {
                        "compaction_completed_unix": completed,
                        "native_compaction_markers": None,
                    }
                self.saved_turns[key] = saved
            for key, saved in self.saved_turns.items():
                if saved["item_id"] != item_id or (key in ownership and ownership[key] != item_id):
                    continue
                binding = bindings.get(saved["execution_id"])
                if binding and binding["item_id"] != item_id:
                    continue
                if execution_owners.get(saved["execution_id"], item_id) != item_id or turns.get(key, {}).get("conflict"):
                    continue
                saved_execution_ids.add(saved["execution_id"])
                turn_executions[key].add(saved["execution_id"])
                measurement = saved.get("measurement")
                if measurement is None:
                    continue
                if measurement.get("pricing_version") != RATES_CHECKED_AT:
                    # Keep measured tokens during replay, but never mix old prices
                    # into a total presented as a current-rate valuation.
                    measurement = {**measurement, "cost_usd": None, "cost_complete": False}
                turns[key] = measurement
            for execution in linked:
                gaps.update(execution.get("gaps", []))
                for turn in execution.get("turns", []):
                    key = (turn["thread_id"], turn["turn_id"])
                    if key in ownership and ownership[key] != item_id:
                        continue
                    if turns.get(key, {}).get("conflict"):
                        continue
                    turn_executions[key].add(execution["execution_id"])
                    saved = self.saved_turns.get(key, {})
                    if saved.get("item_id") != item_id:
                        saved = {"item_id": item_id, "execution_id": execution["execution_id"]}
                    count = turn["native_compaction_markers"]
                    completed = turn["completed_unix"]
                    if completed is not None and (count is not None or "compaction" not in saved):
                        saved["compaction"] = {
                            "compaction_completed_unix": completed,
                            "native_compaction_markers": count,
                        }
                        self.saved_turns[key] = saved
                    if not turn["samples"]:
                        continue
                    # Each thread/turn contributes once even when parent and child
                    # have overlapping invocation bindings or a source is replayed.
                    token_gaps = set(turn["gaps"]) - {"missing_model_rate", "missing_long_context_rate", "incomplete_pricing_telemetry"}
                    prior = turns.get(key)
                    values = turn["usage"]
                    if not turn["complete"] and prior is not None:
                        values = {metric: prior["usage"].get(metric) if _number(prior["usage"].get(metric)) is not None
                                  else values.get(metric) for metric in METRICS}
                        if prior.get("complete"):
                            continue  # Retain the completed native measurement during bounded replay.
                    source = retained.get(key, {})
                    turns[key] = {**{field: value for field, value in turn.items() if field != "native_compaction_markers"},
                        "usage": values,
                        "models": turn.get("models", execution.get("models", [])),
                        **{field: source.get(field) for field in (
                            "stage", "agent", "attempt", "retry", "execution_outcome",
                            "attempt_outcome", "delivery")},
                        "partial": bool(token_gaps) or not turn["complete"]}
                    self.saved_turns[key] = {**saved, "execution_id": execution["execution_id"], "measurement": turns[key]}
            components = [value for row in turns.values() for k in ("input_tokens", "output_tokens")
                          if (value := _number(row["usage"].get(k))) is not None]
            tokens = sum(components) if components else None
            costs = [r["cost_usd"] for r in turns.values() if r.get("cost_usd") is not None]
            if any(r.get("pricing_version") != RATES_CHECKED_AT for r in turns.values()
                   if r.get("complete")):
                gaps.add("stale_pricing")
            locally_partial = any(r["partial"] for r in turns.values()) or any(
                r.get("measurement_status") not in {"measured", "recorded_zero"} for r in linked)
            intervals, missing_duration = [], False
            live_ids = []
            for identity, rows in executions.items():
                if not rows or rows[0].get("item_id") != item_id:
                    continue
                for row in rows:
                    start, end = _number(row.get("started_unix")), _number(row.get("completed_unix"))
                    if identity in active:
                        start = seconds(active[identity].get("started_at")) or start
                        end = observed_at
                        live_ids.append(identity)
                    native = next((t for execution in linked for t in execution.get("turns", [])
                                   if (t["thread_id"], t["turn_id"]) == (row.get("thread_id"), row.get("turn_id"))), {})
                    saved = turns.get((row.get("thread_id"), row.get("turn_id")), {})
                    native = {**saved, **{key: value for key, value in native.items() if value is not None}}
                    start = start if start is not None else native.get("started_unix")
                    end = end if end is not None else native.get("completed_unix")
                    if end is None and start is not None and _number(row.get("duration_seconds")) is not None:
                        end = start + row["duration_seconds"]
                    if start is not None and end is not None and end >= start:
                        intervals.append((start, end))
                    else:
                        missing_duration = True
            for identity, agent in active.items():
                if agent["item"] == item_id and identity not in live_ids:
                    start = seconds(agent.get("started_at"))
                    if start is not None and observed_at is not None and observed_at >= start:
                        intervals.append((start, observed_at))
                    else:
                        missing_duration = True
                    live_ids.append(identity)
            if missing_duration:
                gaps.add("missing_execution_boundary")
            attributed_ids = {identity for identity, binding in bindings.items() if binding["item_id"] == item_id}
            execution_ids = ({r.get("invocation_id") or r.get("execution_id") for r in local}
                             | set(live_ids) | attributed_ids)
            item_history_incomplete = source_incomplete
            if evidence and not (locally_partial or gaps or live_ids):
                proof = proven_item_window(
                    evidence, item, turns, turn_executions,
                    execution_ids | saved_execution_ids | {r["execution_id"] for r in linked},
                )
                if proof:
                    item_history_incomplete = False
                    if verified_handoffs is not None and (stamp := verified_handoff_at(proof, item, turns)):
                        verified_handoffs[item_id] = stamp
            if item_history_incomplete:
                gaps.add("incomplete_history_sources")
            partial = item_history_incomplete or locally_partial
            # Lifecycle alone cannot establish that work ever ran. Explicit
            # attribution still establishes history when its measurements are gone.
            has_execution = bool(local or linked or live_ids or turns or attributed_ids)
            output.append({"item_id": item_id, "tokens": tokens, "cost_usd": sum(costs) if costs else None,
                "measurement_status": ("partial" if partial else "recorded_zero" if tokens == 0 else "measured")
                    if tokens is not None else "missing" if has_execution or item_history_incomplete else "no_execution_recorded",
                "cost_status": "estimated" if costs and not partial and all(r["cost_complete"] for r in turns.values()) else "partial" if costs else "unavailable",
                "duration_seconds": interval_seconds(intervals) if intervals else None,
                "duration_status": "partial" if missing_duration or item_history_incomplete else "measured" if intervals else "missing",
                "observed_at": observed_at, "active_execution_ids": sorted(set(live_ids)),
                "history_coverage": "complete" if source_incomplete and not item_history_incomplete else history_coverage,
                "execution_count": len(execution_ids),
                "turn_count": len(turns), "gaps": sorted(gaps), "currency": "USD",
                "rates_checked_at": RATES_CHECKED_AT,
                "rate_basis": "Standard API-equivalent cost at current published rates; cache discounts included; not historical billed charges",
                "scope": "All recorded item executions; unique thread turns, including child threads. Overlapping execution intervals count once; queue waits are excluded."})
        if self.directory:
            with closing(self._connect()) as db, db:
                db.executemany("INSERT OR REPLACE INTO turns VALUES(?,?)",
                    [(json.dumps(key), json.dumps(value)) for key, value in self.saved_turns.items()])
        return output
