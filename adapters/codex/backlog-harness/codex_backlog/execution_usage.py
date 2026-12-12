"""Incremental current-execution accounting from explicitly linked Codex threads.

Only usage metadata is retained. The thread index is opened read-only; no transcript,
thread title, or local path is included in the public projection.
"""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from .usage import METRICS, _number, _stamp, _status, _validated_usage
from .notifications import report_failure, resolve_failure

# USD per million tokens, Standard API, checked 2026-12-03.
# These are current-rate valuations, not historical billed charges.
# https://developers.openai.com/api/docs/pricing
# Per-model pages supply long-context rules and GPT-5.6 rates:
# https://developers.openai.com/api/docs/models/<model>.md
RATES = {"gpt-6.3-astra": (8, .4, 40), "gpt-6.2-astra": (8, .4, 40), "gpt-6.2-sol": (2, .1, 10),
         "gpt-6-astra": (10, 1, 50), "gpt-6.1-sol": (2, .1, 10),
         "gpt-6.1-terra": (1, .05, 5), "gpt-6-luna": (.1, .01, .5),
         "gpt-5.6-sol": (5, .5, 30), "gpt-5.6-terra": (2, .2, 12),
         "gpt-6-sol": (2, .2, 10), "gpt-5.6-luna": (.2, .02, 1.2)}
RATE_SOURCE = "https://developers.openai.com/api/docs/pricing"
RATES_CHECKED_AT = "2026-12-12"


def estimate(model, usage, context_input):
    """Return an API-equivalent estimate, never a subscription or billing charge."""
    rates = RATES.get(model)
    if rates is None:
        return None, "missing_model_rate"
    values = [usage.get(key) for key in ("input_tokens", "cached_input_tokens", "output_tokens")]
    if any(_number(value) is None for value in values) or context_input is None:
        return None, "incomplete_pricing_telemetry"
    incoming, cached, outgoing = values
    if cached > incoming or usage.get("cache_write_input_tokens") not in (None, 0):
        # Cache-write lifetime is not in Codex token_count. Do not assume its rate.
        return None, "incomplete_pricing_telemetry"
    input_rate, cache_rate, output_rate = rates
    if context_input > 272_000:
        input_rate *= 2
        cache_rate *= 2
        output_rate *= 1.5
    return ((incoming - cached) * input_rate + cached * cache_rate + outgoing * output_rate) / 1_000_000, None


def seconds(value):
    stamp = _stamp(value)
    return stamp.timestamp() if stamp else None


class LinkedThreadNotIndexed(ValueError):
    """An explicit binding is absent; this does not establish persistence intent."""


def stream_measurement(agent, binding, records, *, ephemeral_absence=False):
    """Project validated root turns without inferring native family or price coverage.

    AppServerUsageCollector has already converted cumulative observations to turn
    deltas. Repeated copies must agree; summing observations again would overcount.
    Native corruption never enters this fallback.
    """
    expected = {tuple(pair) for pair in binding.get("turns", [])}
    selected = {}
    source_complete = True
    gaps = {"unobserved_descendant_usage", "incomplete_pricing_telemetry"}
    if not ephemeral_absence:
        gaps.add("linked_thread_not_indexed")
        modes = binding.get("thread_persistence", {})
        if any(modes.get(thread) not in {"ephemeral", "persistent"} for thread in binding.get("threads", [])):
            gaps.add("unverified_persistence_mode")
    for row in records:
        key = (row.get("thread_id"), row.get("turn_id"))
        if row.get("source_kind") != "app_server" or key not in expected:
            continue
        if (row.get("invocation_id") != agent.get("id") or row.get("item_id") != agent["item"]
                or row.get("identity_kind") != "explicit" or row.get("measurement_status") == "ambiguous"):
            return None
        raw = row.get("usage")
        if not isinstance(raw, dict) or any(raw.get(key) is not None and _number(raw[key]) is None for key in METRICS):
            return None
        # Missing optional counters also produce an incomplete delta; actual
        # regressions are quarantined by the normalizer as invalid baselines.
        if set(row.get("gap_codes", [])) & {"malformed_usage_record",
                                             "invalid_subset_measurement", "invalid_thread_baseline"}:
            return None
        values, invalid = _validated_usage(raw)
        if invalid:
            return None
        if key in selected and selected[key] != values:
            return None
        selected[key] = values
        source_complete = source_complete and row.get("measurement_status") in {"measured", "recorded_zero"}
        gaps.update(row.get("gap_codes", []))
    combined = {}
    for metric in METRICS:
        known = [values[metric] for values in selected.values() if values[metric] is not None]
        combined[metric] = sum(known) if known else None
        if len(known) != len(expected):
            gaps.add("incomplete_root_usage")
    counts = [combined[key] for key in ("input_tokens", "output_tokens") if combined[key] is not None]
    if not counts:
        if ephemeral_absence:
            gaps.add("no_usage_events")
            return {"tokens": None, "usage": combined, "measurement_status": "missing",
                    "root_measurement_status": "missing", "measurement_source": "app_server",
                    "thread_count": len({key[0] for key in selected}), "gaps": sorted(gaps)}
        return None
    root_complete = source_complete and len(selected) == len(expected) and all(
        values[key] is not None for values in selected.values() for key in ("input_tokens", "output_tokens"))
    return {"tokens": sum(counts), "usage": combined, "measurement_status": "partial",
            "root_measurement_status": _status(combined) if root_complete else "partial", "measurement_source": "app_server",
            "thread_count": len({key[0] for key in selected}), "gaps": sorted(gaps)}


class ExecutionUsageCollector:
    """Cache small per-turn aggregates and byte offsets for active thread families."""

    def __init__(self, codex_home=None, byte_budget=16_000_000):
        self.home = Path(codex_home or os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
        self.byte_budget = byte_budget
        self.states = {}
        self.bytes_read = 0
        self.events_processed = 0
        self.next_execution = None

    def _family(self, db, roots, start=None):
        found, pending = {}, list(roots)
        while pending:
            thread = pending.pop()
            if thread in found:
                continue
            row = db.execute("SELECT id, rollout_path, created_at FROM threads WHERE id=?", (thread,)).fetchone()
            if row is None:
                raise LinkedThreadNotIndexed("Linked thread is absent from the Codex index")
            found[thread] = row
            if start is not None:
                # Old child threads may run independently after their parent is reused.
                # Only explicit invocation bindings may re-admit those older threads.
                pending.extend(r[0] for r in db.execute(
                    "SELECT t.id FROM thread_spawn_edges e JOIN threads t ON t.id=e.child_thread_id "
                    "WHERE e.parent_thread_id=? AND t.created_at>=?", (thread, int(start))))
        return found

    def _consume(self, state, event, thread):
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return
        kind = event.get("type")
        event_type = payload.get("type")
        if kind == "session_meta":
            if state["identified"]:
                # Forked sessions embed ancestor metadata/history before their own turn.
                if state.get("inherited") or payload.get("id") == thread:
                    return
                raise ValueError("Thread record identity mismatch")
            if payload.get("id") != thread:
                raise ValueError("Thread record identity mismatch")
            state["identified"] = True
            state["baseline"] = dict.fromkeys(METRICS, 0)
            state["inherited"] = bool(payload.get("forked_from_id"))
            state["created_at"] = seconds(payload.get("timestamp")) or seconds(event.get("timestamp"))
            return
        if not state["identified"]:
            raise ValueError("Missing thread record identity")
        if state.get("inherited"):
            # Native fork records identify the end of copied history explicitly.
            # Timestamps alone are insufficient when parent and child start together.
            if event_type != "thread_settings_applied" or payload.get("thread_id") != thread:
                return
            state["inherited"] = False
            return
        if kind == "turn_context" or event_type == "task_started":
            turn = payload.get("turn_id")
            if isinstance(turn, str):
                if turn != state["turn"]:
                    state.pop("response", None)
                    state.pop("compaction_response", None)
                state["turn"] = turn
                row = state["turns"].setdefault(turn, {"started_at": None, "usage": dict.fromkeys(METRICS, 0),
                    "samples": 0, "exact_requests": 0, "cost": 0., "priced_samples": 0, "models": set(), "gaps": set(), "latest_at": None})
                if event_type == "task_started":
                    state["model"] = None
                    row["started_at"] = seconds(payload.get("started_at")) or seconds(event.get("timestamp"))
                    row["native_started"] = True
                if kind == "turn_context":
                    state["model"] = payload.get("model")
                    # Older logs omit task_started but record the turn context timestamp.
                    row["started_at"] = row["started_at"] or seconds(event.get("timestamp"))
        if event_type in {"task_complete", "task_completed", "turn_aborted"}:
            row = state["turns"].get(payload.get("turn_id") or state["turn"])
            if row is not None:
                row["finished_at"] = seconds(event.get("timestamp"))
                if payload.get("turn_id") == state["turn"] and row.get("native_started"):
                    row["native_closed"] = row["finished_at"] is not None
        if kind == "token_usage_record":
            identity = payload.get("response_id")
            usage = payload.get("usage")
            total = payload.get("thread_token_usage")
            if (state["turn"] is not None and payload.get("turn_id") == state["turn"]
                    and payload.get("thread_id") == thread and payload.get("session_id") == thread
                    and isinstance(identity, str) and identity and isinstance(usage, dict)
                    and isinstance(total, dict) and identity not in state.get("compaction_responses", ())):
                state["response"] = (identity, usage, total)
            return
        if kind == "compacted":
            state["compaction_response"] = state.get("response")
            row = state["turns"].get(state["turn"])
            if row is not None and row.get("native_started") and "finished_at" not in row:
                row["native_compaction_markers"] = row.get("native_compaction_markers", 0) + 1
            return
        if event_type != "token_count" or not isinstance(payload.get("info"), dict):
            return
        info = payload["info"]
        total = info.get("total_token_usage")
        if not isinstance(total, dict):
            return
        current = {key: _number(total.get(key)) for key in METRICS}
        prior = state["baseline"]
        row = state["turns"].get(state["turn"])
        if row is None:
            state["baseline"] = current
            return
        if any(current[k] is not None and prior.get(k) is not None and current[k] < prior[k] for k in METRICS):
            row["gaps"].add("counter_reset_or_out_of_order")
            return
        delta = {key: current[key] - prior[key] if current[key] is not None and prior.get(key) is not None else None for key in METRICS}
        last = info.get("last_token_usage") or {}
        compacted = "compaction_response" in state
        compaction_response = state.pop("compaction_response", None)
        response = state.pop("response", None)
        if compacted and response != compaction_response:
            row["gaps"].add("ambiguous_compaction_usage_overlap")
            compacted = False
        delta, last = self._compaction_delta(state, row, delta, last, current, response, compacted)
        if delta is None or (current == prior and row["samples"] and not any(delta.values())):
            return  # Repeated token_count after tool output is the same observation.
        state["baseline"] = current
        row["samples"] += 1
        row["latest_at"] = seconds(event.get("timestamp"))
        for key in METRICS:
            if delta[key] is None:
                if key in {"input_tokens", "output_tokens", "cached_input_tokens"}:
                    row["gaps"].add("incomplete_token_telemetry")
            else:
                row["usage"][key] += delta[key]
        exact_call = all(delta.get(k) == _number(last.get(k)) for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
        row["exact_requests"] += int(exact_call)
        cost, gap = estimate(state["model"], delta, _number(last.get("input_tokens")) if exact_call else None)
        if state["model"]:
            row["models"].add(state["model"])
        if gap:
            row["gaps"].add(gap)
        else:
            row["cost"] += cost
            row["priced_samples"] += 1

    @staticmethod
    def _compaction_delta(state, row, delta, last, current, response, compacted):
        """Reconcile a response omitted by compaction against exact native totals."""
        omitted = state.get("compaction_omitted", dict.fromkeys(METRICS, 0))
        has_omitted = any(omitted.values())
        if not has_omitted and not (compacted and response):
            return delta, last
        if all(value == 0 for value in delta.values()) and not (compacted and response):
            return delta, last
        if response:
            identity, usage, total = response
            usage = {key: _number(usage.get(key)) for key in METRICS}
            total = {key: _number(total.get(key)) for key in METRICS}
            if all(value is not None for values in (usage, total, current, delta) for value in values.values()):
                adjusted = {key: current[key] + omitted[key] for key in METRICS}
                if (compacted and all(value == 0 for value in delta.values())
                        and all(_number(last.get(key)) == 0 for key in METRICS)
                        and all(total[key] == adjusted[key] + usage[key] for key in METRICS)):
                    state.setdefault("compaction_responses", set()).add(identity)
                    state["compaction_omitted"] = {key: omitted[key] + usage[key] for key in METRICS}
                    return usage, usage
                if all(_number(last.get(key)) == usage[key] for key in METRICS):
                    if current == total and all(delta[key] == usage[key] + omitted[key] for key in METRICS):
                        state.pop("compaction_omitted", None)
                        return usage, usage
                    if adjusted == total and delta == usage:
                        return delta, last
        row["gaps"].add("ambiguous_compaction_usage_overlap")
        return None, last

    def _read(self, thread, filename, remaining):
        path = Path(filename)
        if path.is_symlink() or not any(path.resolve().is_relative_to(self.home / folder) for folder in ("sessions", "archived_sessions")):
            raise ValueError("Linked thread record is outside the Codex session directories")
        stat = path.stat()
        state = self.states.get(thread)
        if state is None or state["inode"] != stat.st_ino or state["offset"] > stat.st_size or state["path"] != path:
            state = {"inode": stat.st_ino, "path": path, "offset": 0, "identified": False,
                     "turn": None, "model": None, "baseline": {}, "turns": {}, "gaps": set()}
            self.states[thread] = state
        with path.open("rb") as stream:
            stream.seek(state["offset"])
            while remaining > 0:
                line = stream.readline(min(8_000_001, remaining + 1))
                if not line:
                    break
                self.bytes_read += len(line)
                remaining -= len(line)
                if not line.endswith(b"\n"):
                    break
                try:
                    event = json.loads(line)
                    if isinstance(event, dict):
                        self._consume(state, event, thread)
                        self.events_processed += 1
                except (json.JSONDecodeError, UnicodeError):
                    state["gaps"].add("malformed_usage_record")
                state["offset"] = stream.tell()
        state["complete"] = state["offset"] >= stat.st_size
        return state, remaining

    def collect(self, runtime, app_usage, *, include_turns=False):
        self.bytes_read = self.events_processed = 0
        bindings = {r["invocation_id"]: r for r in app_usage.get("invocations", [])}
        agents = [a for a in (runtime or {}).get("agents", []) if a.get("item")]
        if include_turns:
            # Historical backfill must progress beyond a large or growing live log.
            offset = next((i for i, agent in enumerate(agents) if agent.get("id") == self.next_execution), 0)
            agents = agents[offset:] + agents[:offset]
            self.next_execution = None
        results, retained = [], set()
        recovered, failures, expected_absence_items = set(), {}, set()
        remaining = self.byte_budget
        for agent in agents:
            if include_turns and remaining <= 0 and self.next_execution is None:
                self.next_execution = agent.get("id")
            binding = bindings.get(agent.get("id"), {})
            roots = binding.get("threads", []) if binding.get("item_id") == agent["item"] else []
            result = {"execution_id": agent.get("id"), "item_id": agent["item"], "started_at": agent.get("started_at"),
                      "tokens": None, "usage": {}, "cost_usd": None, "cost_status": "missing_telemetry",
                      "measurement_status": "missing", "thread_count": 0, "models": [], "gaps": [], "latest_at": None,
                      "rate_source": RATE_SOURCE, "rates_checked_at": RATES_CHECKED_AT, "rate_basis": "Standard API-equivalent cost at current published rates; not historical billed charges", "currency": "USD"}
            results.append(result)
            if not roots:
                result["gaps"] = ["missing_execution_thread_binding"]
                continue
            ephemeral_absence = False
            try:
                states = {}
                root_turns = {(thread, turn) for thread, turn in binding.get("turns", [])}
                finish = seconds(agent.get("finished_at"))
                bounded = True
                with closing(sqlite3.connect((self.home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
                    # An explicit marker explains absent roots, not unreadable or
                    # corrupt native data. Mixed indexed/absent roots stay failures.
                    modes = binding.get("thread_persistence", {})
                    roots_absent = all(db.execute("SELECT id FROM threads WHERE id=?", (thread,)).fetchone()
                                       is None for thread in roots)
                    ephemeral_absence = all(modes.get(thread) == "ephemeral" for thread in roots) and roots_absent
                    pending_registration = roots_absent and all(modes.get(thread) == "persistent" for thread in roots)
                    family = self._family(db, roots)
                    for thread, (_, filename, created) in family.items():
                        retained.add(thread)
                        try:
                            states[thread], remaining = self._read(thread, filename, remaining)
                        except FileNotFoundError:
                            # Native registration can precede creation of a new
                            # persistent root's first rollout. Never excuse loss
                            # of an already observed record or a descendant.
                            start_bound = seconds(agent.get('started_at'))
                            if (len(roots) == 1 and thread in roots and thread in binding.get('fresh_threads', [])
                                    and modes.get(thread) == 'persistent' and thread not in self.states
                                    and start_bound is not None and created >= int(start_bound)):
                                result['gaps'] = ['native_root_pending_log']
                                break
                            raise
                    if result['gaps'] == ['native_root_pending_log']:
                        continue
                    starts = [row["started_at"] for thread in roots for turn, row in states[thread]["turns"].items()
                              if (thread, turn) in root_turns and row["started_at"] is not None]
                    start = seconds(result["started_at"])
                    if start is None:
                        # A fresh thread's creation precedes its first token measurement.
                        fresh_starts = [family[thread][2] for thread in roots if thread in binding.get("fresh_threads", [])]
                        start = min(fresh_starts or starts, default=None)
                    if include_turns and not agent.get("active", True) and finish is None:
                        ends = [states.get(thread, {}).get("turns", {}).get(turn, {}).get("finished_at") for thread, turn in root_turns]
                        if ends and all(end is not None for end in ends):
                            finish = max(ends)
                        else:
                            bounded = False
                    if start is not None and bounded:
                        family = self._family(db, roots, start)
                        for thread, (_, filename, _) in family.items():
                            if thread not in states:
                                retained.add(thread)
                                states[thread], remaining = self._read(thread, filename, remaining)
                if any("malformed_usage_record" in state["gaps"] for state in states.values()):
                    raise ValueError("Linked thread usage contains malformed records")
                result["started_at"] = start
                if start is None:
                    result["gaps"] = ["missing_execution_start"]
                    continue
                selected = [(thread, turn, row) for thread, state in states.items() for turn, row in state["turns"].items()
                            if ((thread, turn) in root_turns or (thread not in roots and row["started_at"] is not None
                                and row["started_at"] >= start and (finish is None or row["started_at"] < finish)))]
                rows = [row for _, _, row in selected]
                gaps = {gap for state in states.values() for gap in state["gaps"]}
                if not bounded:
                    gaps.add("missing_execution_boundary")
                if any(not state["complete"] for state in states.values()):
                    gaps.add("catching_up")
                gaps.update(gap for row in rows for gap in row["gaps"])
                if any(state.get("inherited") for state in states.values()):
                    gaps.add("inherited_thread_boundary_unavailable")
                if any(not row["samples"] for row in rows):
                    gaps.add("incomplete_thread_telemetry")
                result["thread_count"] = len(states)
                result["models"] = sorted({model for row in rows for model in row["models"]})
                samples = sum(row["samples"] for row in rows)
                if samples:
                    usage = {key: sum(row["usage"][key] for row in rows) for key in METRICS}
                    result.update(usage=usage, tokens=usage["input_tokens"] + usage["output_tokens"],
                                  latest_at=max((r["latest_at"] for r in rows if r["latest_at"] is not None), default=None))
                    partial = bool(gaps - {"missing_model_rate", "missing_long_context_rate", "incomplete_pricing_telemetry"})
                    result["measurement_status"] = "partial" if partial else "recorded_zero" if result["tokens"] == 0 else "measured"
                    priced = sum(row["priced_samples"] for row in rows)
                    if priced:
                        result["cost_usd"] = sum(row["cost"] for row in rows)
                    result["cost_status"] = "estimated" if priced == samples and not partial else "partial" if priced else "missing_rates" if "missing_model_rate" in gaps or "missing_long_context_rate" in gaps else "missing_telemetry"
                else:
                    gaps.add("no_usage_events")
                result["gaps"] = sorted(gaps)
                if include_turns:
                    result["turns"] = [{"thread_id": thread, "turn_id": turn, "usage": row["usage"],
                        "samples": row["samples"], "exact_requests": row["exact_requests"],
                        "models": sorted(row["models"]),
                        "root": thread in roots, "family_gaps": sorted(gaps), "cost_usd": row["cost"] if row["priced_samples"] else None,
                        "cost_complete": row["priced_samples"] == row["samples"] and row["samples"] > 0,
                        "pricing_version": RATES_CHECKED_AT,
                        "started_unix": row["started_at"], "completed_unix": row.get("finished_at"),
                        "native_compaction_markers": row.get("native_compaction_markers", 0)
                        if row.get("native_closed") and states[thread]["complete"] else None,
                        "gaps": sorted(row["gaps"]), "complete": states[thread]["complete"]}
                        for thread, turn, row in selected]
                recovered.add(agent.get("id"))
            except LinkedThreadNotIndexed as error:
                measurement = stream_measurement(agent, binding, app_usage.get("records", []),
                                                 ephemeral_absence=ephemeral_absence)
                result.update(measurement or {"gaps": ["native_root_not_indexed" if pending_registration
                                                       else "linked_usage_unavailable"]})
                if ephemeral_absence and measurement is not None:
                    recovered.add(agent.get("id"))
                    expected_absence_items.add(agent["item"])
                else:
                    # Preserve notification identity and read state across upgrades.
                    failures.setdefault(agent["item"], ValueError(str(error)))
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
                failures.setdefault(agent["item"], error)
                result["gaps"] = ["linked_usage_unavailable"]
        if not include_turns:
            # One notice covers an item. Resolve it only after every current
            # execution recovers; historical enrichment is not a live observation.
            for item in {agent["item"] for agent in agents}:
                if item in failures:
                    report_failure("execution_usage." + item, "Current execution usage is incomplete",
                                   "Check the linked local Codex usage records. Backlog status is unaffected.", failures[item])
                elif all(agent.get("id") in recovered for agent in agents if agent["item"] == item):
                    resolve_failure("execution_usage." + item, preserve_read=item in expected_absence_items)
        # Finished invocations do not retain full transcript indexes in a live collector.
        self.states = {thread: state for thread, state in self.states.items() if thread in retained}
        return results
