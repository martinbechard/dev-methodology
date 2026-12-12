"""Recovery observations preserve identities; recording never dispatches work."""
from copy import deepcopy
import json

import pytest

from codex_backlog.blockages import observe_runtime, read_history, record_event
from codex_backlog.dashboard import dashboard_snapshot


def event(kind="detected", **values):
    return dict(event_id=kind, incident_id="incident", item_id="item", thread_id="task", kind=kind,
                occurred_at="2026-09-26T03:14:31Z", actor="Codex coordinator", summary="Evidence correction budget exhausted",
                outcome="pending", evidence=["task:task/turn:turn"], action_id="recovery-1", **values)


def test_history_is_read_only_and_exact_events_idempotent(tmp_path):
    directory = tmp_path / "missing"
    assert read_history(directory) == {"incidents": [], "errors": []}
    assert not directory.exists()
    original = event()
    assert record_event(directory, original)["status"] == "recorded"
    assert record_event(directory, original)["status"] == "unchanged"
    with pytest.raises(ValueError, match="Conflicting"):
        record_event(directory, {**original, "summary": "rewrite history"})
    assert len(read_history(directory)["incidents"][0]["events"]) == 1


def test_action_requires_decision_and_receipts_preserve_uncertainty(tmp_path):
    record_event(tmp_path, event())
    for kind in ("action_requested", "action_accepted", "action_result"):
        with pytest.raises(ValueError):
            record_event(tmp_path, event(kind))
    record_event(tmp_path, event("decision"))
    record_event(tmp_path, event("action_requested"))
    with pytest.raises(ValueError, match="already requested"):
        record_event(tmp_path, {**event("action_requested"), "event_id": "new-id-same-action"})
    record_event(tmp_path, event("action_accepted"))
    assert read_history(tmp_path)["incidents"][0]["state"] == "recovering"
    record_event(tmp_path, {**event("action_result"), "outcome": "uncertain"})
    assert read_history(tmp_path)["incidents"][0]["state"] == "needs_decision"
    with pytest.raises(ValueError, match="verified"):
        record_event(tmp_path, event("resolved"))
    record_event(tmp_path, {**event("resolved"), "outcome": "verified", "evidence": ["provider:Completed; independent-review:accepted"]})
    assert read_history(tmp_path)["incidents"][0]["state"] == "resolved"
    with pytest.raises(ValueError, match="resolved incident"):
        record_event(tmp_path, event("rule_change"))


def test_unknown_children_or_active_root_never_infer_stopped(tmp_path):
    items = [{"item_id": "item", "canonical_task_ids": ["task"], "stored_state": "Running", "revision": "rev"}]
    observation = dict(item_id="item", thread_id="task", turn_id="turn", root_status="notLoaded", turn_status="completed",
                       stopped_at="2026-09-26T03:14:31Z", summary="Stopped requesting coordinator decision")
    assert observe_runtime(tmp_path, observation, items)["status"] == "delegated_work_unreconciled"
    assert observe_runtime(tmp_path, {**observation, "live_delegated_work": True}, items)["status"] == "delegated_work_unreconciled"
    assert observe_runtime(tmp_path, {**observation, "root_status": "active", "live_delegated_work": False}, items)["status"] == "no_stopped_execution"
    assert not (tmp_path / "blockages.sqlite").exists()
    stopped = {**observation, "live_delegated_work": False}
    assert observe_runtime(tmp_path, stopped, items)["status"] == "recorded"
    items[0]["revision"] = "new-provider-revision"
    assert observe_runtime(tmp_path, stopped, items)["status"] == "unchanged"
    with pytest.raises(ValueError, match="canonical"):
        observe_runtime(tmp_path, {**stopped, "thread_id": "replacement-task"}, items)


def test_evidence_and_canonical_identity_required(tmp_path):
    for invalid in ({"evidence": []}, {"occurred_at": "2026-09-26T00:00:00"}):
        with pytest.raises(ValueError):
            record_event(tmp_path, {**event(), **invalid})
    record_event(tmp_path, event())
    with pytest.raises(ValueError, match="canonical execution"):
        record_event(tmp_path, {**event("decision"), "thread_id": "different"})


def test_dashboard_displays_journal_without_changing_it(tmp_path):
    record_event(tmp_path, {**event(), "summary": "<script>untrusted</script>"})
    before = (tmp_path / "blockages.sqlite").read_bytes()
    snapshot = dashboard_snapshot(tmp_path, [], tmp_path, collector=lambda *args: {"items": [], "executions": []})
    assert snapshot["blockages"]["incidents"][0]["state"] == "open"
    assert (tmp_path / "blockages.sqlite").read_bytes() == before
    assert read_history(tmp_path / "missing")["incidents"] == []


def test_corrupt_or_symlinked_journal_is_unknown(tmp_path):
    path = tmp_path / "blockages.sqlite"
    path.write_bytes(b"not sqlite")
    assert read_history(tmp_path)["errors"]
    path.unlink()
    target = tmp_path / "target"
    target.write_text("secret")
    path.symlink_to(target)
    assert read_history(tmp_path)["errors"]
    with pytest.raises(ValueError, match="symbolic"):
        record_event(tmp_path, event())


def test_cross_incident_request_identity_and_uncertainty_cannot_be_reset(tmp_path):
    for kind in ("detected", "decision", "action_requested"):
        record_event(tmp_path, event(kind))
    # A new incident must not make a missing dispatch receipt safe to retry.
    for kind in ("detected", "decision"):
        record_event(tmp_path, {**event(kind), "event_id": "other:" + kind, "incident_id": "other"})
    with pytest.raises(ValueError, match="already requested anywhere"):
        record_event(tmp_path, {**event("action_requested"), "event_id": "other:request", "incident_id": "other"})
    record_event(tmp_path, {**event("decision"), "event_id": "other:new-decision", "incident_id": "other", "action_id": "different-action"})
    request = {**event("action_requested"), "event_id": "other:new-request", "incident_id": "other", "action_id": "different-action"}
    with pytest.raises(ValueError, match="uncertain"):
        record_event(tmp_path, request)
    record_event(tmp_path, {**event("action_result"), "outcome": "uncertain"})
    with pytest.raises(ValueError, match="uncertain"):
        record_event(tmp_path, request)
    record_event(tmp_path, {**event("action_result"), "event_id": "reconciled", "outcome": "confirmed_not_launched", "evidence": ["host:conclusive-reconciliation"]})
    assert record_event(tmp_path, request)["status"] == "recorded"
