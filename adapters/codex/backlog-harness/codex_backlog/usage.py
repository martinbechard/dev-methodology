"""Canonical, read-only model-usage projection for dashboard questions."""

from __future__ import annotations

from .notifications import report_failure, resolve_failure

import hashlib
import json
import math
import re
import threading
import contextvars
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import yaml


METRICS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
           "output_tokens", "reasoning_output_tokens")
WINDOWS = {"1h": timedelta(hours=1), "6h": timedelta(hours=6),
           "24h": timedelta(hours=24), "7d": timedelta(days=7), "all": None}
STAGES = {"code": "Implementation", "development": "Implementation",
          "review": "Review", "test": "Testing", "integration-test": "Testing",
          "approval": "Approval", "merge": "Merge coordination", "integrate": "Delivery",
          "delivery": "Delivery", "access": "Shared coordination",
          "coordinator": "Shared coordination", "efficiency_analyst": "Shared coordination",
          "estimator": "Shared coordination"}
FAILED_SOURCE_CODES = {"unreadable_ledger", "unsafe_ledger_path", "unreadable_events",
                       "unsafe_events_path", "unavailable_history", "history_head_changed"}
USAGE_SOURCE_REGISTRY = "standalone-usage-sources"
USAGE_REGISTRATION_LIMIT = 16_384
ITEM_BUDGET_LEDGER = "item-budget-current.json"


def _usage_json(path, limit=1_000_000):
    if not path.is_absolute() or path.resolve() != path or not path.is_file():
        raise ValueError("Use an existing regular JSON file at a canonical absolute path.")
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError(f"Usage source metadata exceeds {limit:,} bytes.")
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        raise ValueError("Usage source metadata must be valid JSON.") from None
    if not isinstance(data, dict):
        raise ValueError("Usage source metadata must be a JSON object.")
    return data


def standalone_source_paths(project, state, ledger):
    root = project / ".agent-ops"
    if root.is_symlink() or root.resolve() != root:
        raise ValueError("Use a project-local .agent-ops directory without symlinks.")
    if (root not in state.parents or state.resolve() != state or not state.is_dir()):
        raise ValueError("Use an existing harness state directory inside this project's .agent-ops.")
    if (root not in ledger.parents or ledger.name != ITEM_BUDGET_LEDGER
            or ledger.resolve() != ledger or not ledger.parent.is_dir()
            or (ledger.exists() and not ledger.is_file())):
        raise ValueError("Use the monitor's item-budget-current.json ledger inside this project's .agent-ops.")


def registered_standalone_sources(project):
    """Read project-local state and ledger bindings without opening retained logs."""
    directory = project / ".agent-ops" / USAGE_SOURCE_REGISTRY
    sources, failures = {}, []
    try:
        safe = not directory.is_symlink() and directory.resolve() == directory
    except (OSError, RuntimeError):
        safe = False
    if not safe or (directory.exists() and not directory.is_dir()):
        return sources, [(directory.name, "Restore the usage source registry as a local directory without symlinks.")]
    try:
        paths = sorted(path for path in directory.iterdir() if path.suffix == ".json")
    except FileNotFoundError:
        return sources, failures
    except OSError:
        return sources, [(directory.name, "Check permissions on the usage source registry.")]
    for path in paths:
        try:
            row = _usage_json(path, USAGE_REGISTRATION_LIMIT)
            if type(row.get("version")) is not int or row["version"] != 1:
                raise ValueError("Restart the monitor to publish a version 1 usage source.")
            if row.get("repository") != str(project):
                raise ValueError("The registration must identify this project.")
            state, ledger = Path(row["state"]), Path(row["item_budget_ledger"])
            standalone_source_paths(project, state, ledger)
            if not ledger.is_file():
                raise ValueError("Restore the registered item-budget-current.json ledger or restart its monitor.")
            sources.setdefault(state, set()).add(ledger)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
            diagnosis = str(error) if isinstance(error, ValueError) else "Check the registration's state and ledger paths and restart the monitor."
            failures.append((path.name, diagnosis))
    return sources, failures


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def _stamp(value):
    if _number(value) is not None:
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return result.astimezone(timezone.utc) if result.tzinfo else None
        except ValueError:
            return None
    return None


def _iso(value):
    stamp = _stamp(value)
    return stamp.isoformat() if stamp else None


def _usage(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {key: _number(raw.get(key)) for key in METRICS}


def _validated_usage(raw):
    usage, gaps = _usage(raw), []
    for subset, parent in (("cached_input_tokens", "input_tokens"),
                           ("reasoning_output_tokens", "output_tokens")):
        if usage[subset] is not None and usage[parent] is not None and usage[subset] > usage[parent]:
            usage[subset] = None
            gaps.append("invalid_subset_measurement")
    return usage, gaps


def _status(usage, ambiguous=False, applicable=True):
    if not applicable:
        return "not_applicable"
    if ambiguous:
        return "ambiguous"
    input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
    if input_tokens is not None and output_tokens is not None:
        return "recorded_zero" if input_tokens == output_tokens == 0 else "measured"
    if input_tokens is not None or output_tokens is not None:
        return "partial"
    return "missing"


def _stage(role, scope=None, item_id=None):
    if scope == "harness" or (item_id is None and role in {"access", "coordinator", "merge", "efficiency_analyst", "estimator"}):
        return "Merge coordination" if role == "merge" else "Shared coordination"
    return STAGES.get(role, "Unknown stage")


def _attempt(op_id):
    parts = op_id.split("/") if isinstance(op_id, str) else []
    return int(parts[2]) if len(parts) >= 4 and parts[2].isdigit() else None


def _source_id(row):
    if isinstance(row.get("source_id"), str):
        return row["source_id"]
    sources = row.get("source") if isinstance(row.get("source"), list) else []
    anchor = sources[0] if sources else row.get("op_id") or row.get("session_id") or "unknown"
    return "historical:" + hashlib.sha256(str(anchor).encode()).hexdigest()[:16]


def _attempt_result(events):
    """Summarize recorded stage evidence without claiming whole-attempt success."""
    statuses = {event.get("status") for event in events}
    for status in ("pending", "correction_required", "failed", "not_approved", "blocked"):
        if status in statuses:
            return status
    for stage, status, label in (("approval", "approved", "approval_approved"),
                                 ("review", "accepted", "review_accepted")):
        if any(event.get("stage") == stage and event.get("status") == status for event in events):
            return label
    return "unknown"


def _lifecycle_events(events):
    result = []
    for event in events:
        boundary = event.get("boundary") if isinstance(event.get("boundary"), dict) else {}
        result.append({"operation_id": event.get("operation_id"), "stage": event.get("stage") or "unknown",
                       "status": event.get("status") or "unknown", "started_at": boundary.get("started_at"),
                       "finished_at": boundary.get("finished_at"), "at": event.get("at"),
                       "has_model_execution": isinstance(event.get("execution"), dict),
                       "evidence_refs": [ref for ref in event.get("evidence_refs", []) if isinstance(ref, str)]})
    return result


def _historical_records(raw, transparency):
    timeline = {}
    attempts = defaultdict(list)
    for item in transparency.get("items", []):
        for event in item.get("timeline", []):
            if event.get("operation_id"):
                timeline[event["operation_id"]] = event
            bound_attempt = event.get("delivery_attempt") if event.get("stage") == "delivery" else event.get("attempt")
            if event.get("run_id") is not None and bound_attempt is not None:
                attempts[(item.get("item_id"), event.get("run_id"), bound_attempt)].append(event)
    records = []
    for execution in raw.get("executions", []):
        turns = execution.get("turns") if isinstance(execution.get("turns"), list) else []
        op_id = execution.get("op_id")
        parts = op_id.split("/") if isinstance(op_id, str) else []
        run_id = unquote(parts[0]) if parts else None
        attempt = _attempt(op_id)
        attempt_events = attempts.get((execution.get("item_id"), run_id, attempt), [])
        delivery_events = [entry for entry in attempt_events
                           if entry.get("stage") == "delivery" and entry.get("status") == "delivered"]
        lifecycle_events = _lifecycle_events(attempt_events)
        attempt_outcome = _attempt_result(attempt_events)
        if not turns:
            records.append({"source_id": _source_id(execution), "source_kind": "historical",
                "repository_match": execution.get("source_repository_match"), "fixture": execution.get("fixture"),
                "evidence_kind": execution.get("evidence_kind"), "execution_id": execution.get("session_id") or op_id,
                "thread_id": execution.get("session_id"), "turn_id": None, "identity_kind": "execution_placeholder",
                "operation_id": op_id, "item_id": execution.get("item_id"), "scope": execution.get("scope"), "attempt": attempt,
                "stage": _stage(execution.get("role"), execution.get("scope"), execution.get("item_id")), "agent": execution.get("role"),
                "model": execution.get("model"), "started_unix": _number(execution.get("started_unix")),
                "completed_unix": None, "duration_seconds": None, "usage": dict.fromkeys(METRICS),
                "measurement_status": "missing", "gap_codes": ["no_measured_turns"],
                "execution_outcome": execution.get("status") or "unknown", "attempt_outcome": attempt_outcome,
                "delivery": "delivered" if delivery_events else "unknown",
                "delivery_evidence_refs": sorted({ref for entry in delivery_events
                    for ref in entry.get("evidence_refs", []) if isinstance(ref, str)}),
                "lifecycle_events": lifecycle_events, "retry": None if attempt is None else attempt > 1,
                "evidence_ref": "execution:" + hashlib.sha256(str(op_id).encode()).hexdigest() if op_id else None})
        for turn in turns:
            usage, subset_gaps = _validated_usage(turn.get("usage"))
            issues = execution.get("coverage_issues", [])
            codes = {issue.get("code") for issue in issues if isinstance(issue, dict)}
            ambiguous = bool(codes & {"ambiguous_resumed_turn_identity", "conflicting_turn_usage", "conflicting_turn_attribution"})
            identity_kind = turn.get("identity_kind")
            turn_id = turn.get("turn_id")
            execution_id = execution.get("session_id") or execution.get("op_id")
            event = timeline.get(op_id, {})
            completed = turn.get("completed_unix") or turn.get("completed_at")
            duration = None
            if len(turns) == 1:
                start, finish = _number(execution.get("started_unix")), _number(execution.get("finished_unix"))
                duration = finish - start if start is not None and finish is not None and finish >= start else None
            records.append({
                "source_id": _source_id(execution), "source_kind": "historical",
                "repository_match": execution.get("source_repository_match"),
                "fixture": execution.get("fixture"), "evidence_kind": execution.get("evidence_kind"),
                "execution_id": execution_id, "thread_id": execution.get("session_id"),
                "turn_id": turn_id, "identity_kind": identity_kind,
                "operation_id": op_id, "item_id": execution.get("item_id"), "scope": execution.get("scope"),
                "attempt": attempt, "stage": _stage(execution.get("role"), execution.get("scope"), execution.get("item_id")),
                "agent": execution.get("role"), "model": execution.get("model"),
                "started_unix": _number(turn.get("started_unix")) or (_number(execution.get("started_unix")) if len(turns) == 1 else None),
                "completed_unix": _number(completed), "duration_seconds": duration,
                "usage": usage, "measurement_status": _status(usage, ambiguous),
                "gap_codes": sorted({code for code in codes if code} | set(subset_gaps)),
                "execution_outcome": execution.get("status") or "unknown",
                "attempt_outcome": attempt_outcome,
                "delivery": "delivered" if delivery_events else "unknown",
                "delivery_evidence_refs": sorted({ref for entry in delivery_events
                    for ref in entry.get("evidence_refs", []) if isinstance(ref, str)}),
                "lifecycle_events": lifecycle_events,
                "retry": None if attempt is None else attempt > 1,
                "evidence_ref": "execution:" + hashlib.sha256(str(op_id).encode()).hexdigest() if op_id else None,
            })
    return records


def _canonicalize(records, repository):
    grouped, anonymous = defaultdict(list), []
    thread_operations, explicit_threads = defaultdict(set), set()
    for row in records:
        if row.get("thread_id"):
            thread_operations[row["thread_id"]].add(row.get("operation_id"))
            if row.get("identity_kind", "explicit") == "explicit":
                explicit_threads.add(row["thread_id"])
    for row in records:
        thread, turn = row.get("thread_id"), row.get("turn_id")
        if thread and turn and row.get("identity_kind", "explicit") == "explicit":
            grouped[(str(repository), thread, turn)].append(row)
        elif (thread and turn and row.get("identity_kind") == "ordinal"
              and row.get("operation_id") and len(thread_operations[thread]) == 1
              and thread not in explicit_threads and row.get("measurement_status") != "ambiguous"):
            # A single CLI operation owns this stream. Its completion ordinals
            # are stable within that operation, never across resumed streams.
            row = dict(row, identity_kind="operation_ordinal")
            row["gap_codes"] = sorted(set(row.get("gap_codes", [])) | {"operation_scoped_turn_identity"})
            grouped[(str(repository), thread, row["operation_id"], turn)].append(row)
        else:
            # Ordinal identities cannot prove uniqueness across resumed/source streams.
            # Preserve the evidence as a gap without adding speculative measurements.
            row = dict(row)
            if row.get("identity_kind") != "execution_placeholder":
                row["usage"] = dict.fromkeys(METRICS)
                row["measurement_status"] = "ambiguous"
                row["gap_codes"] = sorted(set(row.get("gap_codes", [])) | {"unproven_turn_identity"})
            anonymous.append(row)
    result, gaps = [], []
    for key, values in grouped.items():
        repository_relations = {row.get("repository_match") for row in values}
        item_relations = {row.get("item_id") for row in values}
        signatures = {tuple((row.get("usage") or {}).get(metric) for metric in METRICS) for row in values}
        conflicts = len(repository_relations) > 1 or len(signatures) > 1 or len(item_relations) > 1
        if conflicts:
            first = dict(values[0])
            first["usage"] = dict.fromkeys(METRICS)
            first["measurement_status"] = "ambiguous"
            first["gap_codes"] = sorted(set(first.get("gap_codes", [])) | {"conflicting_turn_evidence"})
            first["has_item_attribution"] = any(item_relations)
            result.append(first)
            gaps.append({"cause": "conflicting_turn_evidence", "affected_metric": "Usage totals",
                         "item_id": first.get("item_id"), "execution_id": first.get("execution_id"),
                         "turn_id": first.get("turn_id"), "evidence_ref": first.get("evidence_ref")})
            continue
        preferred = max(values, key=lambda row: (row.get("completed_unix") is not None,
                                                  row.get("source_kind") == "app_server"))
        merged = dict(preferred)
        merged["source_ids"] = sorted({row.get("source_id") for row in values if row.get("source_id")})
        merged["gap_codes"] = sorted({code for row in values for code in row.get("gap_codes", [])})
        result.append(merged)
    result.extend(anonymous)
    return result, gaps


def _totals(records):
    result = {}
    for metric in ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens"):
        values = [_number(row.get("usage", {}).get(metric)) for row in records]
        result[metric] = sum(value for value in values if value is not None) if any(value is not None for value in values) else None
    components = [value for row in records for value in
                  (_number(row.get("usage", {}).get("input_tokens")),
                   _number(row.get("usage", {}).get("output_tokens"))) if value is not None]
    result["total_tokens"] = sum(components) if components else None
    return result


def _breakdown(records, field, population_total):
    groups = defaultdict(list)
    labels = {"item_id": "No work item recorded", "stage": "Unknown stage", "model": "Unknown model"}
    for row in records:
        key = row.get(field)
        if field == "item_id" and not key and row.get("stage") in {"Shared coordination", "Merge coordination"}:
            key = row["stage"]
        groups[key or labels[field]].append(row)
    output = []
    for key, values in groups.items():
        totals = _totals(values)
        executions = {row.get("execution_id") for row in values if row.get("execution_id")}
        missing = sum(row.get("measurement_status") in {"partial", "missing", "ambiguous"} for row in values)
        share = totals["total_tokens"] / population_total if totals["total_tokens"] is not None and population_total else None
        output.append({"key": key, **totals, "share": share, "execution_count": len(executions),
                       "missing_measurement_count": missing,
                       "record_ids": [row.get("record_id") for row in values]})
    return sorted(output, key=lambda row: (row["total_tokens"] is None, -(row["total_tokens"] or 0), str(row["key"])))


def _coverage(records, complete_population):
    executions = defaultdict(list)
    for row in records:
        if row.get("execution_id"):
            executions[row["execution_id"]].append(row)
    counts = dict.fromkeys(("measured", "partial", "missing", "recorded_zero", "not_applicable", "ambiguous"), 0)
    details = []
    for execution_id, values in executions.items():
        states = {row.get("measurement_status", "missing") for row in values}
        if "ambiguous" in states:
            state = "ambiguous"
        elif states == {"not_applicable"}:
            state = "not_applicable"
        elif states == {"recorded_zero"}:
            state = "recorded_zero"
        elif states <= {"measured", "recorded_zero"}:
            state = "measured"
        elif states & {"measured", "recorded_zero", "partial"}:
            state = "partial"
        else:
            state = "missing"
        counts[state] += 1
        details.append({"execution_id": execution_id, "item_id": next((row.get("item_id") for row in values if row.get("item_id")), None),
                        "status": state, "record_ids": [row.get("record_id") for row in values],
                        "evidence_refs": sorted({row.get("evidence_ref") for row in values if row.get("evidence_ref")})})
    eligible = sum(counts[value] for value in counts if value != "not_applicable")
    numerator = counts["measured"] + counts["recorded_zero"]
    return {**counts, "eligible": eligible, "complete_population": complete_population, "details": details,
            "percentage": numerator / eligible if complete_population and eligible else None}


def _subset_coverage(records, subset, denominator):
    eligible = [row for row in records if _number(row.get("usage", {}).get(denominator)) is not None]
    measured = [row for row in eligible if _number(row.get("usage", {}).get(subset)) is not None]
    numerator = sum(row["usage"][subset] for row in measured)
    denominator_value = sum(row["usage"][denominator] for row in measured)
    return {"eligible_records": len(eligible), "measured_records": len(measured),
            "complete": len(eligible) == len(measured), "amount": numerator if measured else None,
            "ratio": numerator / denominator_value if measured and denominator_value else None,
            "ratio_scope": "full_population" if eligible and len(eligible) == len(measured) else "measured_records" if measured else "unknown"}


def _duration_summary(records):
    result, deterministic_testing, non_model_records = [], 0, []
    for item_id in sorted({row.get("item_id") for row in records}, key=lambda value: str(value)):
        local = [row for row in records if row.get("item_id") == item_id]
        durations = [_number(row.get("duration_seconds")) for row in local]
        accumulated = sum(value for value in durations if value is not None) if any(value is not None for value in durations) else None
        by_operation = {}
        for row in local:
            for event in row.get("lifecycle_events", []):
                key = event.get("operation_id") or json.dumps(event, sort_keys=True)
                by_operation[key] = event
        lifecycle = [event for event in by_operation.values()
                     if event.get("stage") in {"implementation", "testing", "review", "approval", "delivery",
                                                "Implementation", "Testing", "Review", "Approval", "Delivery"}]
        for event in lifecycle:
            if event.get("stage") == "testing" and not event.get("has_model_execution"):
                deterministic_testing += 1
                non_model_records.append({"item_id": item_id, "stage": "Testing", "status": "not_applicable",
                                          "evidence_refs": event.get("evidence_refs", [])})
        events = [(_stamp(event.get("started_at")), _stamp(event.get("finished_at")),
                   event.get("stage") or "unknown", event) for event in lifecycle]
        starts = [value for value, _, _, _ in events if value]
        finishes = [value for _, value, _, _ in events if value]
        elapsed = (max(finishes) - min(starts)).total_seconds() if starts and finishes and max(finishes) >= min(starts) else None
        waits = []
        ordered = sorted(events, key=lambda event: event[0] or event[1] or datetime.max.replace(tzinfo=timezone.utc))
        active_finish, active_stage = None, None
        for start, finish, stage, _ in ordered:
            if start and active_finish and start > active_finish:
                waits.append({"from_stage": active_stage, "to_stage": stage,
                              "seconds": (start - active_finish).total_seconds()})
            if not start or not finish or finish < start:
                # A missing boundary leaves work potentially active through later events.
                break
            if finish and (active_finish is None or finish > active_finish):
                active_finish, active_stage = finish, stage
        missing = []
        if accumulated is None:
            missing.append("execution start or end")
        if not lifecycle:
            missing.append("recorded stage start and finish")
        else:
            for _, _, stage, event in events:
                if _stamp(event.get("started_at")) is None:
                    missing.append(f"{stage} start")
                if _stamp(event.get("finished_at")) is None:
                    missing.append(f"{stage} finish")
        result.append({"item_id": item_id, "accumulated_execution_seconds": accumulated,
                       "recorded_stage_span_seconds": elapsed, "recorded_waits": waits,
                       "duration_measured_executions": sum(value is not None for value in durations),
                       "execution_count": len(local), "lifecycle_event_count": len(lifecycle),
                       "missing_boundaries": sorted(set(missing))})
    return {"items": result, "non_model_testing": {"executions": deterministic_testing,
                                                      "coverage_status": "not_applicable",
                                                      "records": non_model_records}}


def _window(records, key, now, complete_population, transparency=None):
    delta = WINDOWS[key]
    start = now - delta if delta else None
    allocated = []
    unallocated = 0
    for row in records:
        completed = _stamp(row.get("completed_unix"))
        if completed is None:
            unallocated += 1
            if delta is None:
                allocated.append(row)
        elif (start is None or completed >= start) and completed <= now:
            allocated.append(row)
    totals = _totals(allocated)
    for index, row in enumerate(allocated):
        row.setdefault("record_id", hashlib.sha256(f"{row.get('thread_id')}:{row.get('turn_id')}:{index}".encode()).hexdigest()[:16])
    gaps = [{"cause": code, "affected_metric": "Token counts or work item matching", "item_id": row.get("item_id"),
             "execution_id": row.get("execution_id"), "turn_id": row.get("turn_id"),
             "evidence_ref": row.get("evidence_ref")} for row in allocated for code in row.get("gap_codes", [])]
    unallocated_records = [{"item_id": row.get("item_id"), "execution_id": row.get("execution_id"),
                            "turn_id": row.get("turn_id"), "affected_metric": "Completion date",
                            "evidence_ref": row.get("evidence_ref")} for row in records if row.get("completed_unix") is None]
    durations = _duration_summary(allocated)
    coverage = _coverage(allocated, complete_population and (delta is None or unallocated == 0))
    coverage["not_applicable"] += durations["non_model_testing"]["executions"]
    coverage["details"].extend(durations["non_model_testing"]["records"])
    return {"period": {"key": key, "start": start.isoformat() if start else None, "end": now.isoformat(),
                       "start_inclusive": True, "end_inclusive": True, "timezone": "UTC"},
            "totals": totals, "coverage": coverage,
            "unallocated_turns": unallocated,
            "breakdowns": {field.removesuffix("_id"): _breakdown(allocated, field, totals["total_tokens"])
                           for field in ("item_id", "stage", "model")},
            "subset_coverage": {"cached_input": _subset_coverage(allocated, "cached_input_tokens", "input_tokens"),
                                "reasoning_output": _subset_coverage(allocated, "reasoning_output_tokens", "output_tokens")},
            "durations": durations,
            "gaps": gaps, "unallocated_records": unallocated_records,
            "records": allocated}


def build_usage_projection(source_repo: Path, raw: dict, transparency: dict, app_records) -> dict:
    """Build every Usage answer from one normalized turn population."""
    app_result = app_records if isinstance(app_records, dict) else {"records": app_records, "sources": []}
    all_records = [*_historical_records(raw, transparency), *app_result.get("records", [])]
    excluded = {"fixture": 0, "foreign_repository": 0, "unknown_repository": 0,
                "unverified_evidence": 0}
    candidates = []
    for row in all_records:
        if row.get("fixture") is True:
            excluded["fixture"] += 1
        elif row.get("fixture") is not False or row.get("evidence_kind") != "live":
            excluded["unverified_evidence"] += 1
        else:
            candidates.append(row)
    canonical, gaps = _canonicalize(candidates, Path(source_repo).resolve())
    selected = []
    for row in canonical:
        if row.get("repository_match") is False:
            excluded["foreign_repository"] += 1
        elif row.get("repository_match") is not True:
            excluded["unknown_repository"] += 1
        else:
            selected.append(row)
    issue_codes = {issue.get("code") for issue in raw.get("coverage", {}).get("issues", []) if isinstance(issue, dict)}
    historical_sources = [dict(source) for source in raw.get("collection_sources", []) if isinstance(source, dict)]
    if not historical_sources:
        by_source = defaultdict(list)
        for row in all_records:
            if row.get("source_kind") == "historical":
                by_source[row.get("source_id")].append(row)
        failed = bool(issue_codes & FAILED_SOURCE_CODES)
        historical_sources = [{"source_id": source_id, "label": "Historical execution evidence",
            "result": "failed" if failed else "success", "last_attempt": raw.get("generated_at"),
            "last_success": None if failed else raw.get("generated_at"),
            "latest_source_event": max((_iso(row.get("completed_unix")) for row in rows if _iso(row.get("completed_unix"))), default=None),
            "affected_sections": ["Usage", "Attempt outcomes", "Durations"],
            "failure": "This configured source could not be read." if failed else None,
            "diagnostic_action": "Check that the configured source folder exists and its record files can be read." if failed else None,
            "record_count": len(rows)} for source_id, rows in by_source.items()]
    sources = [*historical_sources, *[dict(source) for source in app_result.get("sources", [])]]
    complete_population = (excluded["unknown_repository"] == 0 and excluded["unverified_evidence"] == 0
                           and all(source.get("result") == "success" for source in sources))
    now = _stamp(raw.get("generated_at")) or datetime.now(timezone.utc)
    for row in selected:
        for code in row.get("gap_codes", []):
            gaps.append({"cause": code, "affected_metric": "Token counts or work item matching",
                         "item_id": row.get("item_id"), "execution_id": row.get("execution_id"),
                         "turn_id": row.get("turn_id"), "evidence_ref": row.get("evidence_ref")})
        if row.get("completed_unix") is None:
            gaps.append({"cause": "missing_turn_timestamp", "affected_metric": "Completion date",
                         "item_id": row.get("item_id"), "execution_id": row.get("execution_id"),
                         "turn_id": row.get("turn_id"), "evidence_ref": row.get("evidence_ref")})
    earliest = min((_iso(row.get("completed_unix")) for row in selected if row.get("completed_unix") is not None), default=None)
    return {"schema_version": 1, "generated_at": now.isoformat(), "repository": Path(source_repo).name,
            "records": selected, "windows": {key: _window(selected, key, now, complete_population, transparency) for key in WINDOWS},
            "excluded": excluded, "gaps": gaps, "sources": sources,
            "retention": {"earliest_available": earliest, "exact_start": None,
                          "coverage_known": False,
                          "impact": "We do not know how far back the saved usage records go or whether older records were deleted."},
            "provider_event_history": {"limit": raw.get("history", {}).get("limit"),
                                       "truncated": bool(raw.get("history", {}).get("truncated")),
                                       "impact": "This limit applies to work item history. Usage totals are calculated from separate execution records."}}


def retain_failed_sources(previous: dict | None, current: dict) -> dict:
    """Retain source rows after a failed attempt without changing success time."""
    if not previous:
        return current
    old_sources = {row.get("source_id"): row for row in previous.get("sources", [])}
    old_records = defaultdict(list)
    for row in previous.get("records", []):
        for source_id in row.get("source_ids", [row.get("source_id")]):
            old_records[source_id].append(row)
    failed_source_ids = {source.get("source_id") for source in current.get("sources", [])
                         if source.get("result") == "failed" and old_sources.get(source.get("source_id"), {}).get("last_success")}
    records = [row for row in current.get("records", [])
               if not failed_source_ids.intersection(row.get("source_ids", [row.get("source_id")]))]
    sources = []
    for source in current.get("sources", []):
        old = old_sources.get(source.get("source_id"))
        if source.get("result") == "failed" and old and old.get("last_success"):
            source = {**source, "result": "failed_retained", "last_success": old["last_success"]}
            present = {row.get("record_id") for row in records}
            records.extend(row for row in old_records[source["source_id"]] if row.get("record_id") not in present)
        sources.append(source)
    result = {**current, "records": records, "sources": sources}
    if current.get("windows"):
        now = _stamp(current.get("generated_at")) or datetime.now(timezone.utc)
        complete = (current.get("excluded", {}).get("unknown_repository", 0) == 0
                    and current.get("excluded", {}).get("unverified_evidence", 0) == 0
                    and all(source.get("result") == "success" for source in sources))
        result["windows"] = {key: _window(records, key, now, complete) for key in WINDOWS}
    return result


def mark_collection_failure(previous: dict, attempted_at: str) -> dict:
    """Return retained dashboard data with a truthful failed collection attempt."""
    result = dict(previous)
    usage = dict(previous.get("usage", {}))
    sources = list(usage.get("sources", []))
    sources.append({"source_id": "dashboard-collection", "label": "Dashboard collection",
                    "result": "failed_retained", "last_attempt": attempted_at,
                    "last_success": previous.get("generated_at"),
                    "latest_source_event": None, "affected_sections": ["All dashboard views"],
                    "failure": "The latest collection attempt failed; displayed values are retained from the prior success."})
    usage["sources"] = sources
    result["usage"] = usage
    result["collection_attempted_at"] = attempted_at
    result["collection_result"] = "failed_retained"
    return result


class AppServerUsageCollector:
    """Incrementally read allowlisted usage metadata from project-local App Server logs."""

    def __init__(self, project: Path, byte_budget: int = 16_000_000, *, harness_configs=()):
        self.project = Path(project).resolve()
        self.root = self.project / ".agent-ops"
        self.byte_budget = byte_budget
        self.harness_configs = tuple(dict.fromkeys(Path(path).absolute() for path in harness_configs))
        self.states = {}
        self.lock = threading.RLock()
        self.worker = None
        self.requests = {}

    def _safe(self, path):
        try:
            return not path.is_symlink() and path.resolve().is_relative_to(self.root.resolve())
        except (OSError, RuntimeError, ValueError):
            report_failure('usage._safe', 'A usage source path could not be checked', 'Inspect Usage data health before relying on usage totals.')
            return False

    def _deployments(self):
        result, diagnostics = [], []
        if not self.root.is_dir():
            return result, diagnostics
        for folder in self.root.glob("agentic-harness-*"):
            metadata = folder / "deployment.json"
            source_id = "app:" + hashlib.sha256(str(folder.resolve()).encode()).hexdigest()[:16]
            if not any(run.is_dir() for run in folder.glob("run*")) and not (folder / "controller-start.log").exists():
                continue
            try:
                if not self._safe(folder):
                    raise ValueError("Deployment directory is unsafe")
                if metadata.exists():
                    if not self._safe(metadata) or metadata.stat().st_size > 1_000_000:
                        raise ValueError("Deployment metadata is unavailable or unsafe")
                    deployment = json.loads(metadata.read_text())
                    if not isinstance(deployment, dict):
                        raise ValueError("Deployment metadata must be an object")
                    binding = deployment.get("config")
                    configs = [Path(binding) if binding else folder / "config.yaml"]
                else:
                    # Older standalone releases retained a controller journal and
                    # explicit configs, but no deployment.json or invocation logs.
                    deployment = {}
                    configs = list(folder.glob("config-*.json"))
                if not configs:
                    raise ValueError("Deployment project binding is unavailable")
                for config_path in configs:
                    if not self._safe(config_path) or config_path.stat().st_size > 1_000_000:
                        raise ValueError("Deployment project binding is unavailable or unsafe")
                    config = yaml.safe_load(config_path.read_text())
                    project = config.get("project") if isinstance(config, dict) else None
                    if not isinstance(project, str) or not project or Path(project).resolve() != self.project:
                        raise ValueError("Deployment repository binding does not match")
                result.append((folder, deployment))
            except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
                report_failure('usage._deployments', 'Usage deployment details could not be read', 'Inspect Usage data health before relying on usage totals.')
                diagnostics.append({"source_id": source_id, "label": f"App Server · {folder.name[:80]}",
                    "result": "failed", "last_attempt": datetime.now(timezone.utc).isoformat(),
                    "last_success": None, "latest_source_event": None,
                    "affected_sections": ["Usage", "Executions with usage recorded"],
                    "failure": str(error), "eligibility_unknown": True,
                    "diagnostic_action": "Check the deployment metadata or retained configuration binds this repository and is readable."})
        if not diagnostics:
            resolve_failure("usage._deployments")
        return result, diagnostics

    def _standalone_states(self, attempted):
        states, diagnostics = {}, []
        for path in self.harness_configs:
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Use a readable regular harness configuration file.")
                with path.open("rb") as stream:
                    content = stream.read(1_000_001)
                if len(content) > 1_000_000:
                    raise ValueError("Use a harness configuration no larger than 1 MB.")
                try:
                    config = yaml.safe_load(content)
                except yaml.YAMLError:
                    raise ValueError("Use a valid standalone harness configuration.") from None
                project = config.get("project") if isinstance(config, dict) else None
                if not isinstance(project, str) or not Path(project).is_absolute() or Path(project).resolve() != self.project:
                    raise ValueError("The harness configuration must identify this project.")
                location = config.get("state")
                if not isinstance(location, str) or not Path(location).is_absolute():
                    raise ValueError("Set an absolute local harness state directory.")
                state = Path(location)
                resolved = state.resolve()
                if (self.root.is_symlink() or self.root not in resolved.parents
                        or not self._safe(state) or not state.is_dir()):
                    raise ValueError("Use an existing harness state directory inside this project's .agent-ops.")
                states.setdefault(resolved, path.name)
            except (OSError, RuntimeError, ValueError) as error:
                diagnosis = str(error) if isinstance(error, ValueError) else "Check the harness configuration and state paths."
                diagnostics.append({
                    "source_id": "app-config:" + hashlib.sha256(str(path).encode()).hexdigest()[:16],
                    "label": f"Standalone harness · {path.name[:80]}", "standalone_config": True,
                    "result": "failed", "last_attempt": attempted, "last_success": None,
                    "latest_source_event": None, "eligibility_unknown": True,
                    "affected_sections": ["Usage"], "diagnostic_action": diagnosis})
        registered, failures = registered_standalone_sources(self.project)
        for state in registered:
            states.setdefault(state, state.parent.name if state.name == "run" else state.name)
        for name, diagnosis in failures:
            diagnostics.append({
                "source_id": "app-registration:" + name, "label": "Standalone usage registration",
                "standalone_config": True, "result": "failed", "last_attempt": attempted,
                "last_success": None, "latest_source_event": None, "eligibility_unknown": True,
                "affected_sections": ["Usage"], "diagnostic_action": f"{name}: {diagnosis}"})
        return list(states.items()), registered, diagnostics

    def _request(self, invocation):
        try:
            path = invocation / "request.json"
            if not self._safe(path) or not path.is_file():
                return {}
            stat = path.stat()
            if stat.st_size > 65536:
                return {}
            signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            cached = self.requests.get(path)
            if cached and cached[0] == signature:
                return cached[1]
            with path.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                return {}
            value = json.loads(raw)
            item = value.get("item") if isinstance(value, dict) else None
            # The harness binds merge/access work with target_item, development with item.id.
            target = value.get("target_item") if isinstance(value, dict) else None
            item_id = target if isinstance(target, str) and target else item.get("id") if isinstance(item, dict) else None
            submission = value.get("submission") if isinstance(value, dict) else None
            if not item_id and isinstance(submission, dict):
                item_id = submission.get("item_id")
            identifiers = {"role": value.get("role"), "item": {"id": item_id}} if isinstance(value, dict) else {}
            if isinstance(value, dict) and isinstance(value.get("action"), str):
                identifiers["action"] = value["action"]
            self.requests[path] = (signature, identifiers)
            return identifiers
        except (OSError, ValueError):
            report_failure('usage._request', 'Usage request details could not be read', 'Inspect Usage data health before relying on usage totals.')
            return {}

    def _consume(self, state, event):
        if event.get("event") == "thread_started":
            if not isinstance(event.get("thread"), str) or not event["thread"]:
                raise ValueError("Invalid thread identity")
            state["fresh_threads"].add(event["thread"])
            if "ephemeral" in event:
                if type(event["ephemeral"]) is not bool:
                    state["identity_conflict"] = True
                    raise ValueError("Invalid thread persistence metadata")
                mode = "ephemeral" if event["ephemeral"] else "persistent"
                prior = state["thread_persistence"].get(event["thread"])
                if prior is not None and prior != mode:
                    state["identity_conflict"] = True
                    raise ValueError("Conflicting thread persistence metadata")
                state["thread_persistence"][event["thread"]] = mode
            return
        method, payload = event.get("method"), event.get("payload")
        if method not in {"turn/started", "thread/tokenUsage/updated", "turn/completed"}:
            return
        if not isinstance(payload, dict):
            raise ValueError("Invalid telemetry payload")
        thread_id = payload.get("threadId")
        if method == "turn/started":
            turn = payload.get("turn") if isinstance(payload.get("turn"), dict) else {}
            turn_id = turn.get("id")
            if not isinstance(thread_id, str) or not thread_id or not isinstance(turn_id, str) or not turn_id:
                raise ValueError("Invalid turn identity")
            state["turns"].setdefault((thread_id, turn_id), {})["started_unix"] = _number(turn.get("startedAt"))
        elif method == "thread/tokenUsage/updated":
            turn_id = payload.get("turnId")
            usage = payload.get("tokenUsage") if isinstance(payload.get("tokenUsage"), dict) else {}
            total = usage.get("total") if isinstance(usage.get("total"), dict) else {}
            if not isinstance(thread_id, str) or not thread_id or not isinstance(turn_id, str) or not turn_id:
                raise ValueError("Invalid usage identity")
            row = state["turns"].setdefault((thread_id, turn_id), {})
            current = {"input_tokens": _number(total.get("inputTokens")),
                "cached_input_tokens": _number(total.get("cachedInputTokens")),
                "cache_write_input_tokens": _number(total.get("cacheWriteInputTokens")),
                "output_tokens": _number(total.get("outputTokens")),
                "reasoning_output_tokens": _number(total.get("reasoningOutputTokens"))}
            if any(value is not None and _number(value) is None for value in total.values()):
                row.setdefault("gaps", set()).add("malformed_usage_record")
            previous = row.get("cumulative", {})
            if any(current[k] is not None and previous.get(k) is not None and current[k] < previous[k] for k in METRICS):
                row.setdefault("gaps", set()).add("invalid_cumulative_usage_delta")
            row["cumulative"] = current
        elif method == "turn/completed":
            turn = payload.get("turn") if isinstance(payload.get("turn"), dict) else {}
            turn_id = turn.get("id")
            if not isinstance(thread_id, str) or not thread_id or not isinstance(turn_id, str) or not turn_id:
                raise ValueError("Invalid turn identity")
            row = state["turns"].setdefault((thread_id, turn_id), {})
            row.update(started_unix=_number(turn.get("startedAt")) or row.get("started_unix"),
                       completed_unix=_number(turn.get("completedAt")),
                       duration_seconds=_number(turn.get("durationMs")) / 1000 if _number(turn.get("durationMs")) is not None else None,
                       outcome=turn.get("status"))

    @staticmethod
    def _new_state():
        return {"offset": 0, "turns": {}, "fresh_threads": set(), "thread_persistence": {}, "errors": 0,
            "complete": False, "failed": False, "invocations": {}}

    def _consume_journal(self, state, event):
        kind = event.get("event")
        if kind not in {"agent_started", "agent_output"}:
            return
        invocation, run = event.get("invocation"), event.get("run")
        if not isinstance(invocation, str) or not re.fullmatch(r"[a-f0-9]{32}", invocation) or not isinstance(run, str) or not run:
            raise ValueError("Missing journal invocation binding")
        entry = state["invocations"].get(invocation)
        if kind == "agent_started":
            item, role = event.get("item"), event.get("role")
            if (item is not None and (not isinstance(item, str) or not item)) or not isinstance(role, str) or not role:
                raise ValueError("Invalid journal item binding")
            request = {"role": role, "item": {"id": item}}
            if entry is None:
                state["invocations"][invocation] = {"run": run, "request": request, "state": {**self._new_state(), "run_ids": {run}}}
            elif entry["run"] != run or entry["request"] != request:
                entry["state"]["identity_conflict"] = True
                raise ValueError("Conflicting journal invocation binding")
            return
        if entry is None:
            raise ValueError("Journal output has no explicit invocation binding")
        if entry["run"] != run:
            entry["state"]["identity_conflict"] = True
            raise ValueError("Journal output run does not match invocation")
        content = event.get("text")
        if not isinstance(content, str):
            raise ValueError("Malformed journal output")
        # Decode allowlisted telemetry only; never retain stdout or agent prose.
        for line in content.splitlines():
            if line.lstrip().startswith("{"):
                inner = json.loads(line)
                if isinstance(inner, dict):
                    self._consume(entry["state"], inner)

    def _invocation_logs(self, directory, *, standalone=False):
        logs, incomplete = [], False
        for invocation in directory.iterdir():
            if not re.fullmatch(r"[a-f0-9]{32}", invocation.name):
                continue
            log = invocation / "output.log"
            if self._safe(log) and log.is_file() and (not standalone or self._safe(invocation)):
                logs.append((log, invocation))
            elif standalone:
                incomplete = True
        return logs, incomplete

    def _missing_standalone_output(self, state, ledgers, logs):
        available = {invocation.name for _, invocation in logs}
        if any(log.parent.parent == state and log.parent.name not in available for log in self.states):
            return True
        for ledger in ledgers:
            admissions = ledger.parent / "spending-admissions"
            if not self._safe(admissions) or not admissions.is_dir():
                continue
            for receipt in admissions.glob("*.json"):
                if receipt.stem in available or not re.fullmatch(r"[a-f0-9]{32}", receipt.stem):
                    continue
                try:
                    row = _usage_json(receipt, 65_536)
                except (OSError, RuntimeError, ValueError):
                    continue
                if (row.get("repository") == str(self.project)
                        and row.get("invocation_id") == receipt.stem
                        and row.get("folder") == str(state / receipt.stem)):
                    return True
        return False

    def _logs(self, deployment):
        logs = []
        journal = deployment / "controller-start.log"
        if journal.exists():
            if not self._safe(journal) or not journal.is_file():
                raise ValueError("Controller journal is unavailable or unsafe")
            logs.append((journal, None))
        for run in deployment.glob("run*"):
            if not self._safe(run) or not run.is_dir():
                continue
            logs.extend(self._invocation_logs(run)[0])
        return sorted(logs, key=lambda pair: pair[0].stat().st_mtime_ns, reverse=True)

    def _read(self, log, budget):
        if not self._safe(log) or not log.is_file():
            raise OSError("Usage log is unavailable or unsafe")
        stat = log.stat()
        state = self.states.get(log)
        if state is None or state["inode"] != stat.st_ino or stat.st_size < state["offset"]:
            state = {**self._new_state(), "inode": stat.st_ino}
            self.states[log] = state
        if state["offset"] == stat.st_size and state["complete"] and not state["failed"]:
            return 0
        consumed = 0
        try:
            with log.open("rb") as stream:
                stream.seek(state["offset"])
                while consumed < budget:
                    position = stream.tell()
                    line = stream.readline(min(8_000_001, budget - consumed + 1))
                    if not line:
                        state["complete"] = True
                        break
                    if not line.endswith(b"\n"):
                        stream.seek(position)
                        break
                    consumed += len(line)
                    try:
                        # Agent stdout can include ordinary command output. Only
                        # structured telemetry can supply a usage measurement.
                        if line.lstrip().startswith(b"{"):
                            event = json.loads(line)
                            if isinstance(event, dict):
                                if log.name == "controller-start.log":
                                    self._consume_journal(state, event)
                                else:
                                    self._consume(state, event)
                    except (ValueError, UnicodeError, TypeError):
                        state["errors"] += 1
                    state["offset"] = stream.tell()
                state["complete"] = state["offset"] >= stat.st_size
                state["failed"] = False
        except OSError:
            report_failure('usage._read', 'Usage log records could not be read', 'Inspect Usage data health before relying on usage totals.')
            state["failed"] = True
        return consumed

    def collect(self):
        with self.lock:
            result, pending = self._collect()
            if not self.harness_configs and pending and (self.worker is None or not self.worker.is_alive()):
                self.worker = threading.Thread(target=contextvars.copy_context().run,
                                               args=(self._catch_up, pending), daemon=True)
                self.worker.start()
            return result

    def _collect(self):
        attempted = datetime.now(timezone.utc).isoformat()
        sources, invocation_states, pending = [], [], []
        remaining = self.byte_budget
        deployments, diagnostics = self._deployments()
        sources.extend(diagnostics)
        standalone, registered, diagnostics = self._standalone_states(attempted)
        sources.extend(diagnostics)
        seen_logs = {}
        standalone_logs = set()
        retained_requests = set()
        deployments.sort(key=lambda row: row[0].stat().st_mtime_ns, reverse=True)
        # Explicit report inputs get the first share of the same bounded read.
        inputs = [(state, {}, name) for state, name in standalone]
        inputs.extend((folder, metadata, None) for folder, metadata in deployments)
        for deployment, metadata, config_name in inputs:
            namespace = "app-standalone:" if config_name else "app:"
            source_id = namespace + hashlib.sha256(str(deployment.resolve()).encode()).hexdigest()[:16]
            failed = False
            incomplete = False
            missing_output = False
            try:
                if config_name:
                    logs, incomplete = self._invocation_logs(deployment, standalone=True)
                    logs.sort(key=lambda pair: pair[0].stat().st_mtime_ns, reverse=True)
                    standalone_logs.update(log for log, _ in logs)
                    incomplete |= not logs and deployment not in registered
                    if deployment in registered:
                        missing_output = self._missing_standalone_output(deployment, registered[deployment], logs)
                    failed = missing_output and not logs
                    incomplete |= missing_output
                else:
                    logs = self._logs(deployment)
                    # A deployment can also own journals and older runs. Only its
                    # identical log paths already have a source health entry.
                    if logs and standalone_logs:
                        logs = [pair for pair in logs if pair[0] not in standalone_logs]
                        if not logs:
                            continue
            except (OSError, ValueError):
                logs, failed = [], True
            malformed = 0
            covered_logs = []
            for log, invocation in logs:
                read_log = log
                first_observation = True
                if standalone and invocation is not None:
                    try:
                        info = log.stat()
                    except OSError:
                        failed = True
                        continue
                    identity = (info.st_dev, info.st_ino)
                    first_observation = identity not in seen_logs
                    read_log = seen_logs.setdefault(identity, log)
                covered_logs.append(read_log)
                if first_observation and remaining > 0:
                    try:
                        remaining -= self._read(read_log, remaining)
                    except OSError:
                        failed = True
                        continue
                state = self.states.get(read_log)
                if state:
                    failed = failed or state["failed"]
                    malformed += state["errors"]
                    if invocation is None:
                        invocation_states.extend((source_id, identity, entry["request"], entry["state"])
                                                 for identity, entry in state["invocations"].items())
                    else:
                        retained_requests.add(invocation / "request.json")
                        invocation_states.append((source_id, invocation.name, self._request(invocation), state))
            catching_up = any(not self.states.get(log, {}).get("complete") for log in covered_logs)
            pending.extend(log for log in covered_logs if not self.states.get(log, {}).get("complete"))
            label = f"Standalone harness · {config_name[:80]}" if config_name else f"Current App Server · {deployment.name[:80]}"
            sources.append({"source_id": source_id, "label": label,
                            "result": "failed" if failed else "partial" if catching_up or malformed or incomplete else "success",
                            "last_attempt": attempted, "last_success": None if failed else attempted,
                            "latest_source_event": None, "affected_sections": ["Usage", "Current executions"],
                            "failure": ("Retained standalone invocation output is unavailable." if missing_output and failed
                                        else "One or more usage logs could not be read safely." if failed else None),
                            "diagnostic_action": ("Restore output.log in the registered state directory and check retention and permissions."
                                                  if missing_output else "Inspect the controller journal and invocation log paths, permissions and availability."
                                                  if failed else "Some invocation logs are missing or unsafe."
                                                  if incomplete else "This report reached the read limit or a log ended mid-record."
                                                  if catching_up and config_name else "No action is required while the bounded index catches up."
                                                  if catching_up else f"{malformed} retained log records were malformed. Usage may be incomplete." if malformed else None),
                            "catching_up": catching_up, "retained_logs": len(logs),
                            "unreadable_records": malformed, "deployment_status": metadata.get("status")})
            if config_name:
                sources[-1]["standalone_config"] = True
        self.requests = {path: value for path, value in self.requests.items() if path in retained_requests}
        observations = invocation_states
        invocation_states = self._merge_invocations(observations)
        conflicting_invocations = {invocation for _, invocation, _, state in invocation_states
                                   if state.get("identity_conflict")}
        conflict_sources = {source_id for source_id, invocation, _, _ in
                            (observations if standalone else invocation_states)
                            if invocation in conflicting_invocations}
        for source in sources:
            if source.get("result") != "failed" and source["source_id"] in conflict_sources:
                source.update(result="partial", diagnostic_action="Conflicting invocation bindings were excluded. Inspect the retained request and controller records.")
        unreadable = sum(source.get("unreadable_records", 0) for source in sources)
        if unreadable and not pending:
            report_failure("usage._read", "Some retained usage records are incomplete",
                           f"{unreadable} records could not be decoded. Usage totals cover readable records only.")
        if not any(source.get("unreadable_records") or source.get("result") == "failed" for source in sources) and not pending:
            resolve_failure("usage._read")
        records = self._records(invocation_states)
        for source in sources:
            dates = [_iso(row.get("completed_unix")) for row in records if row.get("source_id") == source["source_id"] and row.get("completed_unix")]
            source["latest_source_event"] = max(dates, default=None)
        bindings = [{"invocation_id": invocation, "item_id": (request["item"].get("id") if isinstance(request.get("item"), dict) else None),
                     "threads": [] if state.get("identity_conflict") else sorted(state["fresh_threads"] | {key[0] for key in state["turns"]}),
                     "fresh_threads": sorted(state["fresh_threads"]),
                     "thread_persistence": {} if state.get("identity_conflict") else dict(state["thread_persistence"]),
                     "turns": [list(key) for key in state["turns"]]}
                    for _, invocation, request, state in invocation_states]
        return {"records": records, "sources": sources, "invocations": bindings, "generated_at": attempted}, list(dict.fromkeys(pending))

    def _catch_up(self, pending=None):
        try:
            self._catch_up_logs(pending)
        except Exception as error:
            report_failure("usage.background", "Usage background collection stopped",
                           "The next snapshot will retry collection. Check usage data health.", error)

    def _catch_up_logs(self, pending=None):
        if pending is None:
            with self.lock:
                _, pending = self._collect()
        for log in pending:
            while True:
                with self.lock:
                    before = self.states.get(log, {}).get("offset", 0)
                    self._read(log, 64_000_000)
                    state = self.states[log]
                    if state["complete"] or state["offset"] == before:
                        # An incomplete final line will be retried on the next snapshot.
                        break
                time.sleep(0.02)

    def _merge_invocations(self, invocation_states):
        """Union journal and output-log observations without summing their counters."""
        merged = {}
        for source, invocation, request, state in invocation_states:
            if invocation not in merged:
                merged[invocation] = (source, invocation, request, self._new_state())
            _, _, prior_request, target = merged[invocation]
            if prior_request.get("item") != request.get("item") or prior_request.get("role") != request.get("role") or state.get("identity_conflict"):
                target["identity_conflict"] = True
            target.setdefault("run_ids", set()).update(state.get("run_ids", set()))
            if len(target["run_ids"]) > 1:
                target["identity_conflict"] = True
            target["fresh_threads"].update(state["fresh_threads"])
            for thread, mode in state["thread_persistence"].items():
                prior_mode = target["thread_persistence"].get(thread)
                if prior_mode is not None and prior_mode != mode:
                    target["identity_conflict"] = True
                target["thread_persistence"][thread] = mode
            for key, row in state["turns"].items():
                prior = target["turns"].get(key)
                if prior is None:
                    target["turns"][key] = {**row, "gaps": set(row.get("gaps", []))}
                    continue
                current, previous = row.get("cumulative"), prior.get("cumulative")
                if current and previous:
                    comparisons = [current[k] - previous[k] for k in METRICS if current.get(k) is not None and previous.get(k) is not None]
                    if any(n < 0 for n in comparisons) and any(n > 0 for n in comparisons):
                        target["identity_conflict"] = True
                    elif any(n < 0 for n in comparisons):
                        current = previous
                    elif not any(n > 0 for n in comparisons):
                        # With equal shared counters there is no evidence which
                        # snapshot is later. Do not fill unknowns from another one.
                        current = {k: current.get(k) if current.get(k) == previous.get(k) else None for k in METRICS}
                prior["gaps"].update(row.get("gaps", []))
                prior.update({k: v for k, v in row.items() if v is not None and k not in {"cumulative", "gaps"}})
                if current:
                    prior["cumulative"] = current
        owners = defaultdict(set)
        for _, invocation, _, state in merged.values():
            for key in state["turns"]:
                owners[key].add(invocation)
        for identities in owners.values():
            if len(identities) > 1:
                for identity in identities:
                    merged[identity][3]["identity_conflict"] = True
        return list(merged.values())

    def _records(self, invocation_states):
        threads = defaultdict(list)
        metadata = {}
        fresh = set()
        conflicts = {invocation for _, invocation, _, state in invocation_states if state.get("identity_conflict")}
        for source_id, invocation, request, state in invocation_states:
            item = request.get("item") if isinstance(request.get("item"), dict) else {}
            for key, value in state["turns"].items():
                threads[key[0]].append((key[1], value, source_id, invocation))
                metadata[(key[0], key[1], invocation)] = (request, item)
            fresh.update(state["fresh_threads"])
        output = []
        for thread_id, turns in threads.items():
            turns.sort(key=lambda row: (row[1].get("completed_unix") is None, row[1].get("completed_unix") or row[1].get("started_unix") or 0, row[0]))
            baseline = dict.fromkeys(METRICS, 0) if thread_id in fresh else None
            invalid_baseline = False
            for turn_id, value, source_id, invocation in turns:
                cumulative = value.get("cumulative")
                gap_codes = sorted(value.get("gaps", []))
                usage = dict.fromkeys(METRICS)
                if cumulative and baseline is not None:
                    valid = True
                    for metric in METRICS:
                        current, prior = cumulative.get(metric), baseline.get(metric)
                        if current is None or prior is None or current < prior:
                            valid = False
                            usage[metric] = None
                            if current is not None and prior is not None and current < prior:
                                invalid_baseline = True
                        else:
                            usage[metric] = current - prior
                    if not valid:
                        gap_codes.append("invalid_cumulative_usage_delta")
                elif cumulative:
                    gap_codes.append("missing_thread_baseline")
                else:
                    gap_codes.append("missing_cumulative_usage")
                if cumulative:
                    baseline = cumulative
                usage, subset_gaps = _validated_usage(usage)
                gap_codes.extend(subset_gaps)
                # A regressed counter cannot seed another turn's baseline.
                if "invalid_cumulative_usage_delta" in value.get("gaps", []) or invocation in conflicts:
                    invalid_baseline = True
                if invalid_baseline:
                    usage = dict.fromkeys(METRICS)
                    gap_codes.append("invalid_thread_baseline")
                if invocation in conflicts:
                    usage = dict.fromkeys(METRICS)
                    gap_codes.append("conflicting_invocation_binding")
                request, item = metadata[(thread_id, turn_id, invocation)]
                role = request.get("role")
                output.append({"source_id": source_id, "source_kind": "app_server",
                    "repository_match": True, "fixture": False, "evidence_kind": "live",
                    "execution_id": thread_id, "invocation_id": invocation, "thread_id": thread_id, "turn_id": turn_id,
                    "identity_kind": "explicit", "operation_id": None,
                    "item_id": item.get("id") if isinstance(item.get("id"), str) else None,
                    "attempt": None, "stage": _stage(role, item_id=item.get("id") if isinstance(item.get("id"), str) else None),
                    "agent": role, "model": request.get("model"), "purpose": request.get("action"),
                    "scope": "item" if item.get("id") else "harness" if role else "unattributed",
                    "started_unix": value.get("started_unix"),
                    "completed_unix": value.get("completed_unix"), "duration_seconds": value.get("duration_seconds"),
                    "usage": usage, "measurement_status": "ambiguous" if invocation in conflicts else "partial" if value.get("completed_unix") is None or "missing_thread_baseline" in gap_codes else _status(usage),
                    "gap_codes": gap_codes,
                    "execution_outcome": value.get("outcome") or "pending",
                    "attempt_outcome": "unknown", "delivery": "unknown", "retry": None,
                    "evidence_ref": "app-turn:" + hashlib.sha256(f"{thread_id}:{turn_id}".encode()).hexdigest()})
                if value.get("completed_unix") is None:
                    output[-1]["gap_codes"].append("live_partial_measurement")
        return output
