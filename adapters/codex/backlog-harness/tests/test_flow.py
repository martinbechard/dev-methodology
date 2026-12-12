"""UTC stock/transition boundaries and uncertainty never become invented progress."""
import copy
from codex_backlog.flow import flow_snapshot

NOW = 100000


def row(stamp, status, change="M", item="one", commit=None):
    return {"committed_unix": stamp, "status": status, "change": change,
            "item_id": item, "commit": commit or str(stamp)}


def snapshot(rows, status="Completed", **history):
    return {"generated_at": NOW, "items": [{"item_id": "one", "effective_state": status, "stored_state": status}],
            "history": {"head": "head", "atomic": True, "complete": True, "truncated": False,
                        "anchor": {"head": "head", "complete": True, "items": [{"item_id": "one", "status": status}]},
                        "provider": rows, **history}}


def test_current_stock_is_not_period_completion():
    raw = snapshot([row(NOW - 90000, "Ready", "A"), row(NOW - 80000, "Completed")])
    result = flow_snapshot(raw)
    assert result["current"]["completed_total"] == 1
    assert result["windows"]["1h"]["completed_unique"] == 0
    assert result["windows"]["24h"]["completed_unique"] == 1
    assert result["semantics"]["delivery_verified"] is False


def test_transition_correlates_reason_and_commit_without_guessing_ties():
    blocked = {**row(NOW - 100, "Blocked"), "reason": "Review failed"}
    rows = [row(NOW - 200, "Ready", "A"), blocked]
    change = flow_snapshot(snapshot(rows, status="Blocked"))["status_changes"][0]
    assert change == {"time": NOW - 100, "item": "one", "before": "Ready",
                      "after": "Blocked", "commit": blocked["commit"], "reason": "Review failed"}
    rows.append({**blocked, "commit": "another", "reason": "Different evidence"})
    change = flow_snapshot(snapshot(rows, status="Blocked"))["status_changes"][0]
    assert "commit" not in change and "reason" not in change


def test_waiting_is_a_distinct_current_and_historical_stock():
    raw = snapshot([row(NOW - 900, "Waiting")], status="Waiting")

    result = flow_snapshot(raw)

    assert result["current"]["counts"]["Waiting"] == 1
    assert result["current"]["counts"]["Ready"] == 0
    assert result["windows"]["1h"]["bins"][-1]["counts"]["Waiting"] == 1


def test_exact_start_excluded_end_included_and_bins_consistent():
    raw = snapshot([row(NOW - 90000, "Ready", "A"), row(NOW - 3600, "Completed"),
                    row(NOW - 300, "Ready"), row(NOW, "Completed")])
    result = flow_snapshot(raw)["windows"]["1h"]
    assert result["completed_unique"] == 1
    assert result["reopenings"] == 1
    assert result["bins"][-1]["completed_unique"] == 1
    assert result["bins"][-2]["reopenings"] == 1
    assert result["bins"][-1]["counts"]["Completed"] == 1


def test_recompletion_deduplicates_period_item_but_reopenings_are_events():
    raw = snapshot([row(NOW - 4000, "Ready", "A"), row(NOW - 2000, "Completed"),
                    row(NOW - 1500, "Ready"), row(NOW - 1000, "Completed"),
                    row(NOW - 500, "Running"), row(NOW - 100, "Completed")])
    window = flow_snapshot(raw)["windows"]["1h"]
    assert window["completed_unique"] == 1
    assert window["reopenings"] == 2
    assert sum(bin_["completed_unique"] for bin_ in window["bins"]) == 3


def test_working_tree_inventory_does_not_rewrite_history():
    raw = snapshot([row(NOW - 90000, "Ready", "A")], status="Ready")
    raw["items"][0]["stored_state"] = "Running"
    result = flow_snapshot(raw)
    assert result["current"]["counts"]["Running"] == 1
    assert result["windows"]["1h"]["bins"][-1]["counts"]["Ready"] == 1


def test_missing_anchor_and_nonatomic_reads_fail_closed():
    for updates in ({"anchor": {}}, {"atomic": False}, {"anchor": {"head": "other", "items": []}}):
        result = flow_snapshot(snapshot([], **updates))
        assert result["windows"]["1h"]["completed_unique"] is None
        assert result["windows"]["1h"]["bins"][0]["counts"]["Completed"] is None


def test_truncation_only_invalidates_windows_before_coverage():
    raw = snapshot([row(NOW - 7200, "Ready"), row(NOW - 100, "Completed")],
                   complete=False, truncated=True, coverage_start_unix=NOW - 7200)
    result = flow_snapshot(raw)
    assert result["windows"]["1h"]["completed_unique"] == 1
    assert result["windows"]["6h"]["completed_unique"] is None
    assert result["windows"]["6h"]["known_completed_unique"] == 1


def test_equal_time_conflict_is_order_independent_and_unknown():
    rows = [row(NOW - 90000, "Ready", "A"), row(NOW - 600, "Ready", commit="a"),
            row(NOW - 600, "Completed", commit="b"), row(NOW - 100, "Completed")]
    first = flow_snapshot(snapshot(rows))
    second = flow_snapshot(snapshot(list(reversed(rows))))
    assert first == second
    assert first["windows"]["1h"]["completed_unique"] is None
    assert first["windows"]["1h"]["known_completed_unique"] == 0
    assert first["windows"]["1h"]["bins"][-2]["counts"]["Ready"] is None


def test_undated_uncertainty_blocks_all_completion_windows():
    raw = snapshot([row(NOW - 4000, "Ready", "A"), row(NOW - 300, "Completed"), row(None, "Completed")])
    result = flow_snapshot(raw)
    assert all(window["completed_unique"] is None for window in result["windows"].values())
    assert result["current"]["completed_total"] == 1


def test_overlapping_unknown_interval_cannot_leave_known_completion():
    raw = snapshot([row(NOW - 4000, "Ready", "A"), row(NOW - 600, None), row(NOW - 300, "Completed")])
    result = flow_snapshot(raw)["windows"]["1h"]
    assert result["completed_unique"] is None
    assert result["known_completed_unique"] == 0


def test_later_uncertainty_keeps_earlier_known_event_separate():
    raw = snapshot([row(NOW - 4000, "Ready", "A"), row(NOW - 900, "Completed"),
                    row(NOW - 600, "Ready"), row(NOW - 100, None)])
    result = flow_snapshot(raw)["windows"]["1h"]
    assert result["completed_unique"] is None
    assert result["known_completed_unique"] == 1


def test_atomic_archive_move_is_not_reopening_or_new_completion():
    raw = snapshot([row(NOW - 90000, "Ready", "A"), row(NOW - 4000, "Completed"),
                    row(NOW - 300, "Completed", "D"), row(NOW - 300, "Completed", "A")])
    result = flow_snapshot(raw)["windows"]["1h"]
    assert result["completed_unique"] == 0
    assert result["reopenings"] == 0
    assert result["bins"][-1]["counts"]["Completed"] == 1


def test_completed_to_accepted_is_neither_delivery_nor_reopening():
    raw = snapshot([
        row(NOW - 90000, "Ready", "A"),
        row(NOW - 4000, "Completed"),
        row(NOW - 300, "Accepted"),
    ], status="Accepted")

    result = flow_snapshot(raw)

    window = result["windows"]["1h"]
    assert window["completed_unique"] == 0
    assert window["reopenings"] == 0
    assert window["bins"][-1]["counts"]["Completed"] == 1
    assert result["current"]["completed_total"] == 0
    assert result["current"]["counts"]["Accepted"] == 1


def test_imported_completed_inventory_is_not_verified_transition():
    result = flow_snapshot(snapshot([row(NOW - 100, "Completed", "A")]))
    assert result["windows"]["1h"]["completed_unique"] is None
    assert result["windows"]["1h"]["known_completed_unique"] == 0


def test_defaults_utc_windows_and_no_input_mutation():
    raw = snapshot([row(NOW - 90000, "Ready", "A"), row(NOW - 100, "Completed")])
    original = copy.deepcopy(raw)
    result = flow_snapshot(raw)
    assert raw == original
    assert result["default_window"] == "6h"
    assert [window["bin_minutes"] for window in result["windows"].values()] == [5, 30, 120]
    assert all(len(window["bins"]) == 12 for window in result["windows"].values())
    assert result["generated_at"].endswith("Z")


def test_duplicate_current_conflicting_state_is_not_double_counted():
    raw = snapshot([])
    raw["items"].append({"item_id": "one", "effective_state": "Ready"})
    current = flow_snapshot(raw)["current"]
    assert current["unknown_count"] == 1
    assert current["total"] is None
    assert current["counts"]["Completed"] is None


def test_incomplete_blob_history_fails_closed():
    result = flow_snapshot(snapshot([], complete=False))
    assert result["windows"]["1h"]["completed_unique"] is None


def test_missing_current_inventory_is_unknown_not_zero():
    result = flow_snapshot({})
    assert result["current"]["completed_total"] is None
    assert result["current"]["total"] is None


def test_committed_parent_state_fills_retained_history_boundary():
    oldest = {**row(NOW - 300, "Completed"), "previous_known": True, "previous_status": "Running"}
    result = flow_snapshot(snapshot([oldest], complete=False, truncated=True, coverage_start_unix=NOW - 90000))
    window = result["windows"]["24h"]
    assert window["completed_unique"] == 1
    assert window["coverage"]["complete"] is True
    assert window["bins"][0]["counts"]["Running"] == 1
    assert window["bins"][-1]["counts"]["Completed"] == 1


def test_parent_state_allows_same_status_edit_without_false_completion():
    oldest = {**row(NOW - 300, "Completed"), "previous_known": True, "previous_status": "Completed"}
    result = flow_snapshot(snapshot([oldest]))["windows"]["6h"]
    assert result["completed_unique"] == 0
    assert all(bin_["counts"]["Completed"] == 1 for bin_ in result["bins"])


def test_parent_state_missing_or_invalid_remains_unknown():
    for fields in ({"previous_known": False, "previous_status": "Ready"},
                   {"previous_known": True, "previous_status": None}, {}):
        result = flow_snapshot(snapshot([{**row(NOW - 300, "Completed"), **fields}]))
        assert result["windows"]["1h"]["completed_unique"] is None
        assert result["windows"]["1h"]["bins"][0]["counts"]["Ready"] is None


def test_archive_move_parent_backfills_without_inventing_creation():
    rows = [{**row(NOW - 300, "Completed", "D"), "previous_known": True, "previous_status": "Completed"},
            {**row(NOW - 300, "Completed", "A"), "previous_known": True, "previous_status": None}]
    window = flow_snapshot(snapshot(rows))["windows"]["1h"]
    assert window["completed_unique"] == 0
    assert window["reopenings"] == 0
    assert all(bin_["counts"]["Completed"] == 1 for bin_ in window["bins"])


def test_multiple_same_time_commits_do_not_order_parent_states():
    rows = [{**row(NOW - 300, "Completed", commit="a"), "previous_known": True, "previous_status": "Running"},
            {**row(NOW - 300, "Ready", commit="b"), "previous_known": True, "previous_status": "Completed"}]
    first = flow_snapshot(snapshot(rows, status="Ready"))
    second = flow_snapshot(snapshot(rows[::-1], status="Ready"))
    assert first == second
    assert first["windows"]["1h"]["completed_unique"] is None


def test_delivery_counts_as_completed_only_after_acceptance():
    raw = snapshot([
        row(NOW - 90000, "Running", "A"),
        row(NOW - 4000, "Awaiting acceptance"),
        row(NOW - 300, "Completed"),
    ])
    window = flow_snapshot(raw)["windows"]["1h"]
    assert window["completed_unique"] == 1
    assert window["reopenings"] == 0
    assert window["bins"][0]["counts"]["Awaiting acceptance"] == 1
    assert window["bins"][-1]["counts"]["Completed"] == 1


def test_runtime_effective_state_never_overrides_persisted_stock():
    raw = snapshot([row(NOW - 90000, "Ready", "A")], status="Ready")
    raw["items"][0]["effective_state"] = "Execution unconfirmed"
    assert flow_snapshot(raw)["current"]["counts"]["Ready"] == 1
