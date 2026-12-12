"""Deterministic lifetime item-budget evaluation and local-day reference reporting."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import math
from statistics import mean, median, stdev
from zoneinfo import ZoneInfo

from .execution_usage import RATE_SOURCE, RATES_CHECKED_AT, estimate
from .usage import _number, _stamp


RATE_BASIS = (
    "Standard API-equivalent cost at current published rates; cache discounts "
    "included; not historical billed charges"
)


def evaluate(item: dict, usage: dict | None, turns: list[dict] = ()) -> dict:
    """Fail closed unless explicit approval and complete lifetime telemetry agree."""
    budget = item.get("item_budget") or {}
    if budget.get("terminal_exempt"):
        return {"status": "terminal_exempt", "admission_allowed": True,
                "reason": None, "spent_usd": (usage or {}).get("cost_usd"),
                "remaining_usd": None, "cost_to_finish_usd": None,
                "overshoot_usd": None, "reforecast_required": False}
    approval = budget.get("approval") if budget.get("status") == "approved" else None
    if approval is None:
        return {"status": "held", "admission_allowed": False,
                "reason": "missing_or_invalid_item_approval", "spent_usd": None,
                "remaining_usd": None, "cost_to_finish_usd": None,
                "overshoot_usd": None, "reforecast_required": True}
    complete = bool(usage) and (
        usage.get("cost_status") == "estimated"
        or (usage.get("measurement_status") == "no_execution_recorded"
            and usage.get("history_coverage") == "complete")
    )
    spent = usage.get("cost_usd") if usage else None
    if spent is None and complete:
        spent = 0
    cap = approval["cap_usd"]
    remaining = max(0, cap - spent) if complete and _number(spent) is not None else None
    overshoot = max(0, spent - cap) if complete and _number(spent) is not None else None
    economics = budget.get("economics")
    cost_to_finish = economics.get("estimated_cost_to_finish_usd") if economics else None
    triggers = []
    if _number(spent) is not None and spent >= cap:
        triggers.append("cap_exhausted")
    if not complete:
        triggers.append("unknown_lifetime_telemetry")
    if economics is None or budget.get("economic_status") == "invalid":
        triggers.append("missing_or_invalid_economic_summary")
    if remaining is not None and cost_to_finish is not None and cost_to_finish > remaining:
        triggers.append("forecast_exceeds_remaining")
    if economics:
        forecast = _stamp(economics["forecast_at"])
        threshold = min(cap * .1, 5)
        later = [turn for turn in turns if turn.get("item_id") == item.get("item_id")
                 and _number(turn.get("cost_usd")) is not None
                 and _stamp(turn.get("completed_unix")) is not None
                 and forecast is not None and _stamp(turn["completed_unix"]) > forecast]
        if sum(turn["cost_usd"] for turn in later) >= threshold:
            triggers.append("spend_threshold")
        current_phase = item.get("budget_phase")
        if current_phase and economics.get("phase") != current_phase:
            triggers.append("phase_changed")
        resumed = (item.get("resumption") or {}).get("recorded_at")
        if resumed and forecast and _stamp(resumed) and _stamp(resumed) > forecast:
            triggers.append("resumed")
    reason = triggers[0] if triggers else None
    return {"status": "held" if triggers else "approved",
            "admission_allowed": not triggers, "reason": reason,
            "approval_id": approval["approval_id"], "cap_usd": cap,
            "spent_usd": spent, "remaining_usd": remaining,
            "cost_to_finish_usd": cost_to_finish, "overshoot_usd": overshoot,
            "reforecast_required": bool(triggers), "reforecast_triggers": triggers,
            "reforecast_threshold_usd": min(cap * .1, 5),
            "telemetry_coverage": "complete" if complete else "unknown"}


def evaluate_projection(item, usage, turns, handoff_at=None):
    """Use receipt-backed handoff economics for display while preserving admission."""
    baseline = evaluate(item, usage, turns)
    if not handoff_at or not usage or usage.get("history_coverage") != "complete":
        return baseline
    budget = item["item_budget"]
    economics = {**budget["economics"], "phase": "handoff", "forecast_at": handoff_at,
                 "estimated_cost_to_finish_usd": 0}
    projection = evaluate({**item, "item_budget": {**budget, "economics": economics}}, usage, turns)
    return {**projection, "admission_allowed": baseline["admission_allowed"]}


def _completion_at(item: dict):
    values = []
    for event in item.get("execution_events", []):
        transition = event.get("transition", "")
        if transition.endswith((" -> Completed", " -> Accepted")):
            stamp = _stamp(event.get("recorded_at"))
            if stamp:
                values.append(stamp)
    if values:
        return max(values)
    return _stamp(item.get("completed_at")) or max(
        (stamp for event in item.get("execution_events", [])
         if (event.get("delivery") or {}).get("verdict") == "complete"
         and (stamp := _stamp(event.get("recorded_at"))) is not None),
        default=None,
    )


SIZES = ("XS", "S", "M", "L", "XL", "XXL")
SIZE_NAMES = ("Extra small", "Small", "Medium", "Large", "Extra large", "Extra extra large")


def _tshirt_size(estimate):
    value = str(estimate.get("size") or "").strip().casefold()
    for size, label in zip(SIZES, SIZE_NAMES):
        if value in {size.casefold(), label.casefold()}:
            return size
    return None


def _size_costs(completed):
    samples = defaultdict(list)
    unclassified = 0
    for row in completed:
        actual = row["actual_usd"]
        if (not row["accepted_delivery"] or row["telemetry_coverage"] != "complete"
                or _number(actual) is None or actual < 0):
            continue
        if (size := _tshirt_size(row["prework"])) is None:
            unclassified += 1
        else:
            samples[size].append(actual)
    ranges = []
    for size, label in zip(SIZES, SIZE_NAMES):
        values = samples[size]
        if not values:
            continue
        average = mean(values)
        deviation = stdev(values) if len(values) > 1 else None
        ranges.append({"size": size, "label": label, "n": len(values), "mean_usd": average,
                       "sample_standard_deviation_usd": deviation,
                       "low_usd": max(0, average - deviation) if deviation is not None else None,
                       "high_usd": average + deviation if deviation is not None else None})
    return {"ranges": ranges, "unclassified_samples": unclassified}


def _percentile(values, percentile):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def _confidence(count):
    return "provisional_tiny_sample" if count < 3 else "limited" if count < 5 else "reference"


def _compaction_summary(turns):
    """Summarize native markers using only verified turns for the rate."""
    counts = [turn.get("native_compaction_markers") for turn in turns]
    verified = [count for count in counts if type(count) is int and count >= 0]
    with_markers = sum(count > 0 for count in verified)
    return {
        "markers": sum(verified),
        "verified_turns_with_markers": with_markers,
        "verified_turns": len(verified),
        "unknown_turns": len(counts) - len(verified),
        "turn_rate": with_markers / len(verified) if verified else None,
    }


def build_report(items: list[dict], usage_rows: list[dict], turns: list[dict], *,
                 timezone_name: str, now: datetime | None = None,
                 operational: dict | None = None, verified_handoffs: dict | None = None) -> dict:
    """Build stable prior-seven-local-days and completed-lifecycle reference data."""
    zone = ZoneInfo(timezone_name)
    now = now or datetime.now(timezone.utc)
    local_today = now.astimezone(zone).date()
    start_day = local_today - timedelta(days=7)
    end_day = local_today - timedelta(days=1)
    usage = {row["item_id"]: row for row in usage_rows}
    known_items = {item["item_id"] for item in items}
    by_item = defaultdict(list)
    compaction_by_item = defaultdict(list)
    compaction_days = defaultdict(list)
    verified_handoffs = verified_handoffs or {}
    for turn in turns:
        item_id = turn.get("item_id")
        if item_id in known_items:
            compaction_by_item[item_id].append(turn)
            stamp = _stamp(turn.get("compaction_completed_unix", turn.get("completed_unix")))
            if stamp is not None:
                day = stamp.astimezone(zone).date()
                if start_day <= day <= end_day:
                    compaction_days[day].append(turn)
        if item_id and not turn.get("compaction_only"):
            by_item[item_id].append(turn)
    evaluations = []
    for item in sorted(items, key=lambda row: row["item_id"]):
        row = usage.get(item["item_id"])
        evaluation = evaluate_projection(item, row, by_item[item["item_id"]],
                                         verified_handoffs.get(item["item_id"]))
        state = item.get("stored_state")
        completed_at = _completion_at(item) if state in {"Completed", "Accepted"} else None
        delivered_at = _stamp((item.get("acceptance") or {}).get("delivered_at"))
        evaluations.append({"item_id": item["item_id"], "state": state,
                            "history_coverage": (row or {}).get("history_coverage", "unavailable"),
                            "completed_at": completed_at.isoformat() if completed_at else None,
                            "delivered_at": delivered_at.isoformat() if delivered_at else None,
                            "size": _tshirt_size(item.get("prework_estimate") or {}),
                            **evaluation})

    operational = operational or {}
    item_days = defaultdict(list)
    undated_items = []
    for turn in turns:
        if turn.get("compaction_only"):
            continue
        stamp = _stamp(turn.get("completed_unix"))
        if stamp is None:
            undated_items.append(turn)
            continue
        day = stamp.astimezone(zone).date()
        if start_day <= day <= end_day:
            item_days[day].append(turn)

    operational_days = defaultdict(list)
    undated_operations = []
    for event in operational.get("events", []):
        for allocation in event.get("allocations") or [event]:
            stamp = _stamp(allocation.get("timestamp"))
            if stamp is None:
                undated_operations.append(allocation)
                continue
            day = stamp.astimezone(zone).date()
            if start_day <= day <= end_day:
                operational_days[day].append(allocation)

    daily = []
    for offset in range(7):
        day = start_day + timedelta(days=offset)
        selected = item_days[day]
        attributed = [t for t in selected if t.get("item_id") in known_items]
        unallocated = [t for t in selected if t.get("item_id") not in known_items]
        shared = operational_days[day]
        shared_prices = [estimate(a.get("model"), a, a.get("context_input"))[0] for a in shared]
        daily.append({
            "day": day.isoformat(),
            "spend_usd": sum(t["cost_usd"] for t in attributed if _number(t.get("cost_usd")) is not None),
            "turn_count": len(selected),
            "item_count": len({t["item_id"] for t in attributed}),
            "unpriced_item_turns": sum(_number(t.get("cost_usd")) is None for t in attributed),
            "unallocated_turns": len(unallocated),
            "unallocated_priced_usd": sum(t["cost_usd"] for t in unallocated if _number(t.get("cost_usd")) is not None),
            "native_compaction": _compaction_summary(compaction_days[day]),
            "shared_operations": {
                "priced_usd": sum(cost for cost in shared_prices if cost is not None) if any(
                    cost is not None for cost in shared_prices) else None,
                "measurements": len(shared),
                "unpriced_measurements": sum(cost is None for cost in shared_prices),
                "partial_measurements": sum(a.get("coverage") != "measured" for a in shared),
            },
        })
    unknown_week = sum(day["unpriced_item_turns"] + day["unallocated_turns"] for day in daily)
    shared_prices = [day["shared_operations"]["priced_usd"] for day in daily
                     if day["shared_operations"]["priced_usd"] is not None]

    weekly_complete = bool(items) and not unknown_week and not undated_items and all(
        usage.get(key, {}).get("history_coverage") == "complete"
        and (usage[key].get("cost_status") == "estimated"
             or usage[key].get("measurement_status") == "no_execution_recorded")
        for key in known_items
    )
    priced_item_spend = any(
        turn.get("item_id") in known_items and _number(turn.get("cost_usd")) is not None
        for selected in item_days.values() for turn in selected
    )
    completed = []
    for item in items:
        if item.get("stored_state") not in {"Completed", "Accepted"}:
            continue
        stamp = _completion_at(item)
        if stamp is None or not start_day <= stamp.astimezone(zone).date() <= end_day:
            continue
        local_turns = by_item[item["item_id"]]
        row = usage.get(item["item_id"], {})
        models = sorted({model for turn in local_turns for model in turn.get("models", [])})
        stages = sorted({turn.get("stage") for turn in local_turns if turn.get("stage")})
        complete_history = row.get("history_coverage") == "complete" and row.get("cost_status") == "estimated"
        cached = [_number((turn.get("usage") or {}).get("cached_input_tokens")) for turn in local_turns]
        attempts = [turn.get("attempt") for turn in local_turns]
        retries = [turn.get("retry") for turn in local_turns]
        acceptance = item.get("acceptance") or {}
        accepted_at = min((event["recorded_at"] for event in item.get("execution_events", [])
                           if event.get("transition") in {"Awaiting acceptance -> Completed",
                                                           "Awaiting acceptance -> Accepted"}
                           and _stamp(event.get("recorded_at")) is not None),
                          key=_stamp, default=None)
        first_accepted = acceptance.get("state") == "accepted" and accepted_at is not None
        completed.append({"item_id": item["item_id"], "completed_at": stamp.isoformat(),
            "accepted_delivery": item["stored_state"] == "Accepted" or acceptance.get("state") == "accepted",
            "type": item.get("type"), "prework": item.get("prework_estimate", {}),
            "actual_usd": row.get("cost_usd"),
            "estimate_actual": {"estimated_usd": item.get("prework_estimate", {}).get("estimated_cost_usd"),
                                "actual_usd": row.get("cost_usd")},
            "phase": stages or None, "models": models or None,
            "cached_input_tokens": sum(cached) if complete_history and cached and None not in cached else None,
            "correction_or_retry": True if True in retries else (
                False if complete_history and retries and all(value is False for value in retries) else None),
            "attempt_count": len(set(attempts)) if complete_history and attempts and None not in attempts else None,
            "compaction": _compaction_summary(compaction_by_item[item["item_id"]]),
            "integration_rework": "unknown",
            "first_accepted": True if first_accepted else None,
            "first_accepted_at": accepted_at if first_accepted else None,
            "outcome": item.get("stored_state"),
            "telemetry_coverage": "complete" if complete_history else "unknown"})

    cohorts = defaultdict(list)
    for row in completed:
        prework = row["prework"]
        key = (row["type"], prework.get("complexity"), prework.get("components"),
               prework.get("integration_burden"), prework.get("verification_burden"))
        if (row["telemetry_coverage"] == "complete"
                and all(value is not None for value in key)
                and _number(row.get("actual_usd")) is not None):
            cohorts[key].append(row["actual_usd"])
    cohort_rows = []
    for key, values in sorted(cohorts.items(), key=lambda pair: tuple(str(v or "") for v in pair[0])):
        cohort_rows.append({"type": key[0], "complexity": key[1], "components": key[2],
            "integration_burden": key[3], "verification_burden": key[4],
            "mean_usd": mean(values), "median_usd": median(values), "p75_usd": _percentile(values, .75),
            "sample_standard_deviation_usd": stdev(values) if len(values) > 1 else None,
            "n": len(values), "confidence": _confidence(len(values))})
    return {"version": 1, "generated_at": now.isoformat(), "timezone": timezone_name,
        "rate_basis": RATE_BASIS, "rate_source": RATE_SOURCE,
        "rates_checked_at": RATES_CHECKED_AT,
        "prior_7_local_days": {"from": start_day.isoformat(), "through": end_day.isoformat(),
            "spend_usd": sum(day["spend_usd"] for day in daily) if weekly_complete or priced_item_spend else None,
            "item_attribution_and_pricing_coverage": "complete" if weekly_complete else "unknown",
            "spend_basis": "Known priced item subtotal. Unavailable evidence is excluded.",
            "unknown_or_unallocated_turns": unknown_week,
            "native_compaction": _compaction_summary([
                turn for daily_turns in compaction_days.values() for turn in daily_turns]),
            "unallocated_priced_usd": sum(day["unallocated_priced_usd"] for day in daily),
            "shared_operations": {
                "priced_usd": sum(shared_prices) if shared_prices else None,
                "unpriced_measurements": sum(day["shared_operations"]["unpriced_measurements"] for day in daily),
                "partial_measurements": sum(day["shared_operations"]["partial_measurements"] for day in daily),
                "source_coverage": operational.get("coverage", "unavailable"),
            },
            "days": daily},
        "undated_evidence": {
            "item_turns": len(undated_items),
            "unallocated_item_turns": sum(t.get("item_id") not in known_items for t in undated_items),
            "item_priced_usd": sum(t["cost_usd"] for t in undated_items if _number(t.get("cost_usd")) is not None),
            "shared_measurements": len(undated_operations),
        },
        "completed_full_lifecycle_last_7_local_days": completed,
        "prework_cohorts": cohort_rows, "tshirt_costs": _size_costs(completed), "items": evaluations}


def collect_report(repository, analytics_dir, state_dirs=(), *, timezone_name, now=None,
                   codex_home=None, harness_configs=()):
    """Refresh the existing collectors and build a report without a model call."""
    from .analytics import collect_snapshot
    from .item_usage import ItemUsageCollector
    from .operational_usage import OperationalUsageCollector
    from .transparency import transparency_snapshot
    from .usage import AppServerUsageCollector, build_usage_projection
    from .work_item_provider import configured_provider

    provider = configured_provider(repository)
    raw = collect_snapshot(repository, list(state_dirs), work_item_provider=provider)
    transparency = transparency_snapshot(repository, list(state_dirs), analytics_dir, raw)
    app = AppServerUsageCollector(repository, harness_configs=harness_configs).collect()
    usage = build_usage_projection(repository, raw, transparency, app)
    operational = OperationalUsageCollector(repository, analytics_dir, timezone_name,
                                             codex_home=codex_home)
    shared = operational.collect(now=now, usage=usage)
    retained = operational.item_records()
    collector = ItemUsageCollector(codex_home, repository=repository, directory=analytics_dir,
                                   verify_admissions=True)
    verified_handoffs = {}
    rows = collector.collect(raw["items"], usage, app, None, retained,
                             verified_handoffs=verified_handoffs)
    report = build_report(raw["items"], rows, collector.turn_records(),
                          timezone_name=timezone_name, now=now, operational=shared,
                          verified_handoffs=verified_handoffs)
    standalone = [
        {key: source[key] for key in ("label", "result", "retained_logs", "diagnostic_action")
         if key in source}
        for source in app["sources"] if source.get("standalone_config")
    ]
    if standalone or harness_configs:
        report["standalone_harness_sources"] = standalone
    return report
