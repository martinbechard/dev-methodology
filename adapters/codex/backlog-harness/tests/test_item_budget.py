"""Item approval, lifetime admission, and deterministic reference reporting."""

from datetime import datetime, timezone

import pytest

from codex_backlog.item_budget import build_report, evaluate
from codex_backlog.provider import item_budget_scope_revision, project_item_budget


def record(approval=True, economics=True, state="Running"):
    base = """# Item

## Requirements

- Keep every attempt.

## Acceptance Criteria

- Report lifetime spend.
"""
    scope = item_budget_scope_revision(base)
    if approval:
        base += f"""

## Item Budget Approval

```json
{{"version":1,"approval_id":"approval-1","requestor":"User","approval_reference":"recorded answer","approved_at":"2026-12-03","scope":"all phases and attempts","scope_revision":"{scope}","cap_usd":10}}
```
"""
    if economics:
        base += """

## Item Budget Economic Summary

```json
{"version":1,"approval_id":"approval-1","phase":"Implementation","forecast_at":"2026-12-03T12:00:00-05:00","estimated_cost_to_finish_usd":2,"trigger":"initial","rationale":"bounded forecast"}
```
"""
    return {"item_id": "item", "stored_state": state,
            "item_budget": project_item_budget(base, state), "execution_events": [],
            "type": "Feature", "prework_estimate": {"complexity": "Medium",
                "components": "collector, gate", "integration_burden": "Low",
                "verification_burden": "Medium", "estimated_cost_usd": 8}}


def usage(cost=3, coverage="complete"):
    return {"item_id": "item", "cost_usd": cost,
            "cost_status": "estimated" if coverage == "complete" else "partial",
            "measurement_status": "measured", "history_coverage": coverage}


def test_approval_is_scope_bound_and_terminal_history_is_exempt():
    item = record()
    assert item["item_budget"]["status"] == "approved"
    changed = record()
    changed["item_budget"] = project_item_budget("""# Item
## Requirements
- Changed.
## Acceptance Criteria
- Report lifetime spend.
""" + "\n## Item Budget Approval\n\n```json\n" + __import__("json").dumps(item["item_budget"]["approval"]) + "\n```\n", "Running")
    assert changed["item_budget"]["status"] == "invalid"
    assert project_item_budget("# Old\n", "Completed")["terminal_exempt"]


def test_missing_unknown_resumption_and_forecast_hold_without_zero_assumption():
    assert evaluate(record(False, False), usage())["reason"] == "missing_or_invalid_item_approval"
    assert evaluate(record(), usage(coverage="partial"))["remaining_usd"] is None
    forecast = record()
    forecast["item_budget"]["economics"]["estimated_cost_to_finish_usd"] = 8
    result = evaluate(forecast, usage(3))
    assert result["reason"] == "forecast_exceeds_remaining"
    assert result["spent_usd"] == 3 and result["remaining_usd"] == 7
    assert result["cost_to_finish_usd"] == 8
    exhausted = evaluate(record(), usage(10, coverage="partial"))
    assert exhausted["reason"] == "cap_exhausted"
    assert exhausted["remaining_usd"] is None


def test_report_uses_local_days_all_states_and_source_completion_time():
    now = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
    active = record()
    active["execution_events"] = [{"recorded_at": "2026-12-02T19:00:00+00:00",
                                    "transition": "Review -> Completed"}]
    abandoned = {**record(state="Abandoned"), "item_id": "abandoned"}
    completed = {**record(state="Accepted"), "item_id": "completed",
        "execution_events": [{"recorded_at": "2026-12-02T20:00:00+00:00",
                              "transition": "Awaiting acceptance -> Completed"}]}
    rows = [usage(1), {**usage(2), "item_id": "abandoned"},
            {**usage(4), "item_id": "completed"}]
    turns = [
        {"item_id": "item", "cost_usd": 1, "completed_unix": 1796216400,
         "native_compaction_markers": 2,
         "models": ["gpt-5.6-sol"], "stage": "Implementation", "usage": {"cached_input_tokens": 10}},
        {"item_id": "abandoned", "cost_usd": 2, "completed_unix": 1796220000,
         "models": [], "stage": "Review", "usage": {"cached_input_tokens": 0}},
        {"item_id": "completed", "cost_usd": 4, "completed_unix": 1796223600,
         "native_compaction_markers": 0,
         "models": ["gpt-6.2-sol"], "stage": "Testing", "usage": {"cached_input_tokens": 3}},
        {"item_id": "item", "compaction_only": True, "compaction_completed_unix": 1796187599,
         "native_compaction_markers": 1},
    ]
    report = build_report([active, abandoned, completed], rows, turns,
                          timezone_name="America/Toronto", now=now)
    assert report["prior_7_local_days"]["spend_usd"] == 7
    days = report["prior_7_local_days"]
    assert days["native_compaction"] == {"markers": 3, "verified_turns_with_markers": 2,
        "verified_turns": 3, "unknown_turns": 1, "turn_rate": 2 / 3}
    assert days["days"][-2]["native_compaction"]["markers"] == 1
    assert days["days"][-1]["native_compaction"]["markers"] == 2
    assert days["days"][0]["native_compaction"]["turn_rate"] is None
    assert {row["item_id"] for row in report["items"]} == {"item", "abandoned", "completed"}
    assert [row["item_id"] for row in report["completed_full_lifecycle_last_7_local_days"]] == ["completed"]
    cohort = report["prework_cohorts"][0]
    assert cohort["confidence"] == "provisional_tiny_sample"
    assert cohort["mean_usd"] == 4
    assert cohort["sample_standard_deviation_usd"] is None
    second = {**completed, "item_id": "sample-two"}
    sample = build_report([completed, second], rows + [{**usage(8), "item_id": "sample-two"}], turns,
                          timezone_name="America/Toronto", now=now)["prework_cohorts"][0]
    assert sample["n"] == 2 and sample["mean_usd"] == 6
    assert sample["sample_standard_deviation_usd"] == pytest.approx(8 ** .5)


def test_partial_lifecycle_cost_is_not_a_reference_sample():
    item = record(state="Completed")
    item["execution_events"] = [{"recorded_at": "2026-12-02T20:00:00+00:00",
                                 "transition": "Review -> Completed"}]
    report = build_report([item], [usage(4, coverage="partial")], [],
                          timezone_name="America/Toronto",
                          now=datetime(2026, 12, 3, 18, tzinfo=timezone.utc))
    assert report["completed_full_lifecycle_last_7_local_days"][0]["actual_usd"] == 4
    assert report["prework_cohorts"] == []


def test_size_ranges_and_item_timestamps_use_verified_current_lifecycle():
    def item(key, size, state="Completed", date="2026-12-02T20:00:00+00:00"):
        return {**record(state=state), "item_id": key, "completed_at": date,
                "prework_estimate": {"size": size}, "acceptance": {"state": "accepted"}}

    items = [item("small-a", "S"), item("small-b", "Small"), item("medium", "M"),
             item("unclassified", None), item("partial", "S"),
             {**item("unverified-acceptance", "S"), "acceptance": None},
             item("older", "S", date="2026-11-02T20:00:00+00:00"),
             {**item("delivered", "S", "Awaiting acceptance"),
              "acceptance": {"delivered_at": "2026-12-02T21:00:00+00:00"}}]
    rows = [{**usage(cost, coverage="partial" if row["item_id"] == "partial" else "complete"),
             "item_id": row["item_id"]} for row, cost in zip(items, [5, 10, 12, 7, 1, 100, 100, 100])]
    report = build_report(items, rows, [], timezone_name="America/Toronto",
                          now=datetime(2026, 12, 3, 18, tzinfo=timezone.utc))
    sizes = report["tshirt_costs"]
    small, medium = sizes["ranges"]
    assert (small["size"], small["n"], small["mean_usd"]) == ("S", 2, 7.5)
    assert small["low_usd"] == pytest.approx(7.5 - (12.5 ** .5))
    assert small["high_usd"] == pytest.approx(7.5 + (12.5 ** .5))
    assert sizes["unclassified_samples"] == 1
    assert medium["n"] == 1 and medium["low_usd"] is None
    by_id = {row["item_id"]: row for row in report["items"]}
    assert by_id["older"]["completed_at"] == "2026-11-02T20:00:00+00:00"
    assert by_id["delivered"]["completed_at"] is None
    assert by_id["delivered"]["delivered_at"] == "2026-12-02T21:00:00+00:00"

def test_report_separates_shared_unpriced_unallocated_and_undated_evidence():
    now = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
    turns = [
        {"item_id": "item", "cost_usd": None, "completed_unix": "2026-11-26T04:59:59+00:00"},
        {"item_id": "item", "cost_usd": 2, "completed_unix": "2026-11-26T05:00:00+00:00"},
        {"item_id": "item", "cost_usd": None, "completed_unix": "2026-12-03T04:59:59+00:00"},
        {"item_id": None, "cost_usd": 3, "completed_unix": "2026-12-03T04:59:59+00:00"},
        {"item_id": "item", "cost_usd": None, "completed_unix": "2026-12-03T05:00:00+00:00"},
        {"item_id": "item", "cost_usd": 4, "completed_unix": None},
    ]
    allocation = {"model": "gpt-6.2-sol", "context_input": 100,
                  "input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 10,
                  "coverage": "measured"}
    operational = {"coverage": "retained", "events": [{"allocations": [
        {**allocation, "timestamp": "2026-11-26T05:00:00+00:00"},
        {**allocation, "model": None, "timestamp": "2026-12-03T04:59:59+00:00"},
        {**allocation, "timestamp": "2026-12-03T05:00:00+00:00"},
        {**allocation, "timestamp": None},
    ]}]}
    report = build_report([record()], [usage(2)], turns, timezone_name="America/Toronto",
                          now=now, operational=operational)
    weekly = report["prior_7_local_days"]
    assert weekly["spend_usd"] == 2
    assert weekly["unknown_or_unallocated_turns"] == 2
    assert weekly["unallocated_priced_usd"] == 3
    assert weekly["shared_operations"]["priced_usd"] == pytest.approx(0.000224)
    assert weekly["shared_operations"]["unpriced_measurements"] == 1
    assert weekly["days"][0]["shared_operations"]["measurements"] == 1
    assert weekly["days"][-1]["unpriced_item_turns"] == 1
    assert report["undated_evidence"] == {
        "item_turns": 1, "unallocated_item_turns": 0, "item_priced_usd": 4,
        "shared_measurements": 1,
    }


def test_missing_lifecycle_and_weekly_history_stays_unknown():
    item = record(state="Completed")
    item["execution_events"] = [{"recorded_at": "2026-12-02T19:00:00+00:00",
                                 "transition": "Awaiting acceptance -> Completed"}]
    item["acceptance"] = {"state": "changes_requested"}
    now = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
    report = build_report([item], [], [], timezone_name="America/Toronto", now=now)
    week = report["prior_7_local_days"]
    assert week["item_attribution_and_pricing_coverage"] == "unknown"
    assert week["spend_usd"] is None and "subtotal" in week["spend_basis"]
    lifecycle = report["completed_full_lifecycle_last_7_local_days"][0]
    assert all(lifecycle[field] is None for field in (
        "cached_input_tokens", "attempt_count", "correction_or_retry", "first_accepted"))
    item["acceptance"]["state"] = "accepted"
    report = build_report([item], [], [], timezone_name="America/Toronto", now=now)
    lifecycle = report["completed_full_lifecycle_last_7_local_days"][0]
    assert lifecycle["first_accepted"] is True
    assert lifecycle["first_accepted_at"] == "2026-12-02T19:00:00+00:00"
