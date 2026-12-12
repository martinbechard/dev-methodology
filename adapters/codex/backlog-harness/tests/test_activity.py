"""Activity recording and evidence projection through the real dashboard boundary."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from codex_backlog.activity import current_activity, maintenance_updates, provider_updates, record_activity
from codex_backlog.dashboard import dashboard_snapshot, evidence_detail
from codex_backlog.provider import inventory

NOW = "2026-10-02T12:00:00+00:00"
TASK = "11111111-1111-1111-1111-111111111111"


def update(**changes):
    return {"event_id": "update-1", "activity_id": "example-item", "item_id": "example-item",
            "category": "project delivery", "kind": "update", "occurred_at": "2026-10-02T11:50:00+00:00",
            "actor": "Northstar", "disposition": "implementation", "summary": "Implemented the panel",
            "rationale": "Readers need current activity", "phase": "verification", "next_step": "Run focused checks",
            "evidence": ["commit:abc"], "expected_benefit": "Faster decisions", "verified_outcome": None,
            "execution_id": None, **changes}


def item(repo, state="Running"):
    path = repo / "backlog/feature-backlog/example-item.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Example\n\nStatus: {state}\nProvider: file\nWork Item ID: example-item\nCompletion: main-branch\nWork Category: project delivery\nCanonical Task: {TASK}\n")
    return path


def project(events=None, state="Running", **changes):
    return {"generated_at": NOW, "items": [{"item_id": "example-item", "stored_state": state,
            "work_category": "project delivery", "canonical_task_ids": [TASK], "activity_updates": events or []}], **changes}


def entry(result):
    return result["groups"]["project delivery"][0]


def test_recording_preserves_provider_state_and_prior_updates_and_retries(tmp_path):
    path = item(tmp_path)
    for index, disposition in enumerate(("deferral", "rejection", "reconsideration", "abandonment", "no_change")):
        event = update(event_id=f"event-{index}", disposition=disposition)
        assert record_activity(tmp_path, tmp_path / "analytics", event)["status"] == "recorded"
        assert record_activity(tmp_path, tmp_path / "analytics", event)["status"] == "unchanged"
    rows = inventory(tmp_path)["items"]
    assert rows[0]["stored_state"] == "Running"
    assert len(rows[0]["activity_updates"]) == 5
    assert rows[0]["activity_updates"][-1]["disposition"] == "no_change"
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Conflicting"):
        record_activity(tmp_path, tmp_path / "analytics", update(event_id="event-4", disposition="no_change", summary="Overwritten"))
    assert path.read_bytes() == before


def test_recording_rejects_false_identity_and_unverified_progress(tmp_path):
    item(tmp_path)
    for event in (update(item_id="missing"), update(category="operational maintenance"),
                  update(verified_outcome="Passed", evidence=[]), update(occurred_at="2026-10-02"),
                  update(kind="live_observation", disposition="live", execution_id="wrong")):
        with pytest.raises(ValueError):
            record_activity(tmp_path, tmp_path / "analytics", event)


def test_refresh_is_not_progress_and_three_signals_remain_independent():
    events = [update(), update(event_id="live", kind="live_observation", disposition="live",
                               execution_id=TASK, occurred_at="2026-10-02T11:59:00Z")]
    raw = project(events)
    a = entry(current_activity(raw, {}, {}, []))
    assert a["recorded_state"] == "Running" and a["live"]["state"] == "live"
    assert a["progress"] is None and a["latest"]["at"] == events[0]["occurred_at"]
    later = {**raw, "generated_at": "2026-10-02T14:00:00Z"}
    b = entry(current_activity(later, {}, {}, []))
    assert b["live"]["state"] == "stale" and b["update_stale"]
    assert b["recorded_state"] == "Running" and b["progress"] is None
    assert b["latest"]["at"] == a["latest"]["at"] and b["latest"]["age_seconds"] == a["latest"]["age_seconds"] + 7200


def test_unknown_unclassified_conflicting_future_and_missing_evidence():
    raw = project([update(occurred_at="2026-10-03T11:00:00Z")])
    raw["items"][0]["work_category"] = "guess"
    result = current_activity(raw, {}, {}, [])
    row = result["groups"]["unclassified"][0]
    assert row["live"]["state"] == "unknown" and row["latest"] is None and row["issues"]
    events = [update(event_id="a", kind="live_observation", disposition="live", execution_id=TASK, occurred_at=NOW),
              update(event_id="b", kind="live_observation", disposition="not_live", execution_id=TASK, occurred_at=NOW)]
    row = entry(current_activity(project(events), {}, {}, []))
    assert row["live"]["state"] == "conflicting"
    row = entry(current_activity(project([update(evidence=[])]), {}, {}, []))
    assert row["latest"]["evidence"] == [] and row["progress"] is None


def test_waits_dependencies_approvals_and_terminal_outcomes():
    raw = project([update()], state="User Action Required")
    raw["items"][0]["dependencies"] = ["predecessor", "missing"]
    raw["items"].append({"item_id": "predecessor", "stored_state": "Completed"})
    details = {"items": [{"item_id": "example-item", "user_action": {"question": "Approve exact candidate?"},
                          "approval": {"status": "pending", "candidate_sha": "abc", "action": "Review abc"},
                          "blocker": {"reason": "Waiting for input", "owner": "Martin"}}]}
    row = entry(current_activity(raw, details, {}, []))
    assert {a["kind"] for a in row["actions"]} == {"Decision needed", "Delivery approval", "Waiting"}
    assert [d["state"] for d in row["dependencies"]] == ["Completed", "Unknown"]
    timeline = [{"at": "2026-10-02T11:58:00Z", "stage": "test", "status": "passed", "label": "Focused tests", "evidence": "effect:test"},
                {"at": "2026-10-02T11:59:00Z", "stage": "provider", "status": "Failed", "label": "Recorded work item status", "evidence": "commit:bad"}]
    result = current_activity(project(state="Failed"), {"items": [{"item_id": "example-item", "timeline": timeline}]}, {}, [])
    assert not result["groups"]["project delivery"]
    assert result["recent"][0]["status"] == "Failed"
    assert result["recent"][1]["label"] == "Focused tests"  # Phase success is not item completion.

    accepted = [{"at": "2026-10-02T11:59:00Z", "stage": "provider", "status": "Accepted",
                 "label": "Accepted delivery", "evidence": "provider:accepted"}]
    result = current_activity(
        project(state="Accepted"),
        {"items": [{"item_id": "example-item", "timeline": accepted}]}, {}, [],
    )
    assert not result["groups"]["project delivery"]
    assert result["recent"][0]["status"] == "Accepted"


def test_resolved_incident_history_and_evidence_backed_recurrence():
    resolved = {"incident_id": "old", "item_id": "example-item", "state": "resolved", "cause": "Old failure",
                "events": [{"event_id": "resolved", "kind": "resolved", "occurred_at": "2026-10-02T11:00:00Z", "outcome": "verified"}]}
    recurrence = {"incident_id": "new", "item_id": "example-item", "state": "open", "cause": "New observed failure",
                  "events": [{"event_id": "new", "actor": "Observer", "kind": "detected", "occurred_at": NOW}]}
    result = current_activity(project(), {}, {"incidents": [resolved, recurrence]}, [])
    assert [a["text"] for a in entry(result)["actions"]] == ["New observed failure"]
    assert result["recent"][0]["evidence_refs"] == ["journal:resolved"]


def test_maintenance_has_real_identity_and_no_fabricated_item(tmp_path):
    event = update(item_id=None, activity_id="dashboard-source-refresh", category="operational maintenance")
    record_activity(tmp_path, tmp_path / "analytics", event)
    events, errors = maintenance_updates(tmp_path / "analytics")
    result = current_activity(project(), {}, {}, events, errors)
    row = result["groups"]["operational maintenance"][0]
    assert row["activity_id"] == "dashboard-source-refresh" and row["item_id"] is None
    assert row["recorded_state"] is None and row["evidence_refs"] == []
    assert record_activity(tmp_path, tmp_path / "analytics", event)["status"] == "unchanged"
    (tmp_path / "analytics/activity.sqlite").write_text("corrupt")
    assert maintenance_updates(tmp_path / "analytics")[1]


def test_real_provider_to_dashboard_and_evidence_links(tmp_path):
    item(tmp_path)
    record_activity(tmp_path, tmp_path / "analytics", update())
    def collect(repo, states):
        return {"generated_at": NOW, **inventory(repo)}
    snapshot = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=collect)
    row = entry(snapshot["now"])
    assert row["latest"]["summary"] == "Implemented the panel"
    assert row["next_step"] == "Run focused checks"
    detail = evidence_detail(snapshot, "activity:update-1", "example-item", tmp_path, [])
    assert detail["content"]["records"][0]["rationale"] == "Readers need current activity"
    assert evidence_detail(snapshot, "activity:missing", "example-item", tmp_path, []) is None
    assert evidence_detail(snapshot, "provider:example-item", "example-item", tmp_path, [])


def test_history_window_order_and_incomplete_provider_update():
    events = [update(event_id="old", occurred_at="2026-09-30T12:00:00Z"), update(event_id="latest", disposition="no_change")]
    result = current_activity(project(events), {}, {}, [])
    assert [e["event_id"] for e in result["recent"]] == ["latest"]
    assert entry(result)["latest"]["disposition"] == "no_change"
    assert provider_updates('## Activity Update\n\n```json\n{', "example-item")[1]


def test_verified_update_appears_once_in_recent_history():
    event = update(verified_outcome="All focused checks passed")
    result = current_activity(project([event]), {}, {}, [])
    assert len(result["recent"]) == 1
    assert entry(result)["progress"]["event_id"] == event["event_id"]


@pytest.mark.parametrize("section", [
    "## Pending User Question\n\nAuthorize browser verification?\n\nResolution: Pending.\n",
    "## Authorized User Action Required — 2026-10-01\n\nAuthorize browser verification?\n\n{\"transition\":\"Running -> User Action Required\"}\n",
])
def test_provider_exposes_actual_harness_question_formats(tmp_path, section):
    path = item(tmp_path, state="User Action Required")
    path.write_text(path.read_text() + "\n## User Action Required\n\n### Resolved Decision\n\nOld question.\n\n### Resolution\n\nApproved.\n\n" + section)
    row = inventory(tmp_path)["items"][0]
    assert row["user_action"]["question"] == "Authorize browser verification?"
    assert row["user_action"]["resolved"] is False
    path.write_text(path.read_text().replace("Status: User Action Required", "Status: Completed"))
    assert inventory(tmp_path)["items"][0]["user_action"] is None


def test_same_question_is_not_repeated_as_a_generic_blocker():
    detail = {"items": [{"item_id": "example-item", "user_action": {"question": "Approve candidate?", "resolved": False},
                         "blocker": {"reason": "Approve candidate?", "owner": "Unknown"}}]}
    row = entry(current_activity(project(state="User Action Required"), detail, {}, []))
    assert len(row["actions"]) == 1
    assert row["actions"][0]["actor"] == "User"
    assert row["next_step"] == "Approve candidate?"


def test_activity_supporting_references_are_openable_when_available(tmp_path):
    item(tmp_path)
    event = update(evidence=["provider:example-item", "https://example.test/evidence", "unavailable-record"])
    record_activity(tmp_path, tmp_path / "analytics", event)
    snapshot = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=lambda repo, states: {"generated_at": NOW, **inventory(repo)})
    detail = evidence_detail(snapshot, "activity:update-1", "example-item", tmp_path, [])
    refs = {row["reference"]: row for row in detail["content"]["supporting_references"]}
    assert refs["provider:example-item"]["available"]
    assert refs["https://example.test/evidence"]["url"] == "https://example.test/evidence"
    assert not refs["unavailable-record"]["available"] and refs["unavailable-record"]["url"] is None


def test_activity_record_cli_works_without_legacy_execution_configuration(tmp_path):
    import os
    import subprocess
    import sys
    item(tmp_path)
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(update()))
    package = str(Path(__file__).resolve().parents[1])
    result = subprocess.run([sys.executable, "-m", "codex_backlog.cli", "activity-record", "--repository", str(tmp_path),
                             "--event", str(event_path)], env={**os.environ, "PYTHONPATH": package}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "recorded"
    assert len(inventory(tmp_path)["items"][0]["activity_updates"]) == 1


def test_cross_item_supporting_link_uses_its_actual_owner(tmp_path):
    path = item(tmp_path)
    other = path.with_name("other-item.md")
    other.write_text(path.read_text().replace("example-item", "other-item"))
    record_activity(tmp_path, tmp_path / "analytics", update(evidence=["provider:other-item"]))
    snapshot = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=lambda repo, states: {"generated_at": NOW, **inventory(repo)})
    result = evidence_detail(snapshot, "activity:update-1", "example-item", tmp_path, [])
    ref = result["content"]["supporting_references"][0]
    assert ref["available"] and ref["item_id"] == "other-item"
    assert evidence_detail(snapshot, ref["reference"], ref["item_id"], tmp_path, [])


def test_fenced_activity_examples_are_not_provider_facts():
    block = "## Activity Update\n\n```json\n" + json.dumps(update(verified_outcome="Invented success")) + "\n```\n"
    assert provider_updates("````markdown\n" + block + "````\n", "example-item") == ([], [])
    events, errors = provider_updates(block, "example-item")
    assert len(events) == 1 and not errors


def test_unchanged_merge_poll_does_not_append_to_item(tmp_path):
    path = item(tmp_path)
    before = path.read_bytes()
    for identity in ["poll-one", "poll-two"]:
        event = update(event_id=identity, disposition="no_change", phase="Merge eligibility")
        assert record_activity(tmp_path, tmp_path, event)["status"] == "unchanged"
    assert path.read_bytes() == before
