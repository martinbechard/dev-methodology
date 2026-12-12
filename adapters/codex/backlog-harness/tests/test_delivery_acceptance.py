# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Modified with AI assistance.
# Responsibility: Verifies durable delivery-acceptance records, actions, and recovery behavior.
# Governing design: design/work-item-provider-and-completion-contracts.md

"""Delivery acceptance uses durable file-provider records and exact action receipts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from codex_backlog import project as project_module
from codex_backlog.delivery_acceptance import (
    canonical_decision_id,
    project_delivery_acceptance,
    validate_delivery_action_receipt,
    validate_delivery_lifecycle,
)
from codex_backlog.project import apply_delivery_action
from codex_backlog.provider import inventory, observe_submission_scope, revision
from codex_backlog.file_work_item_provider import count_eligible
from codex_backlog.workspace import git

READY_COUNT = Path(__file__).resolve().parents[1] / "ready-count.py"


def acceptance(delivery_id="d" * 64):
    return {
        "schema_version": 1,
        "delivery_id": delivery_id,
        "source_commit": "a" * 40,
        "main_commit": "b" * 40,
        "delivered_at": "2026-11-14T18:30:00+00:00",
        "state": "pending",
        "decision": None,
    }


def record(root: Path, item_id: str, *, status="Ready", folder="feature-backlog",
           acceptance_record=None, extra="") -> Path:
    path = root / "backlog" / folder / f"{item_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        f"# {item_id}\n\nStatus: {status}\nType: Feature\nProvider: file\n"
        f"Work Item ID: {item_id}\nCompletion: main-branch\n{extra}\n"
        "## Summary\n\nDo work.\n"
    )
    if acceptance_record is not None:
        text += "\n## Delivery Acceptance\n\n```json\n" + json.dumps(
            acceptance_record, sort_keys=True, ensure_ascii=False
        ) + "\n```\n"
    path.write_text(text)
    return path


def initialize(root: Path) -> None:
    git(root, "init", "-b", "main")
    (root / "PROJECT.yaml").write_text(
        "workflow_selection:\n"
        "  canonical_primary_branch: main\n"
        "  persistence:\n    default: file\n"
        "  commit:\n    default: main-branch\n"
    )


def commit_all(root: Path, message="fixture") -> None:
    git(root, "add", ".")
    git(root, "commit", "-m", message)


def submission(root: Path, item: dict, kind: str, payload: dict, operation="1" * 32):
    request = {
        "protocol": "delivery-actions-v1",
        "operation_id": operation,
        "project": str(root.resolve()),
        "item_id": item["item_id"],
        "workspace": str(root.resolve()),
        "observed": {
            "locator": item["path"],
            "revision": item["revision"],
            "delivery_id": (item.get("acceptance") or {}).get("delivery_id"),
        },
        "decision": {"kind": kind, "payload": payload},
    }
    encoded = json.dumps(
        request, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    return {**request, "decision_id": hashlib.sha256(encoded).hexdigest()}


def item(root: Path, item_id: str) -> dict:
    return next(row for row in inventory(root)["items"] if row["item_id"] == item_id)


@pytest.mark.parametrize("decision", ["accept_delivery", "request_changes"])
def test_declared_prerequisite_controls_readiness_and_promotion(tmp_path, decision):
    initialize(tmp_path)
    record(tmp_path, "producer", status="Awaiting acceptance", acceptance_record=acceptance())
    ordinary = "\n## Dependencies\n\nproducer.\n"
    gated = ordinary + "- Human acceptance: producer\n"
    record(tmp_path, "consumer", extra=ordinary)
    record(tmp_path, "requires-signoff", extra=gated)
    record(tmp_path, "waiting-signoff", status="Waiting", extra=gated)
    record(tmp_path, "both-gates", extra=gated + "- missing-id\n")
    commit_all(tmp_path)
    query = {"paths": ["backlog/feature-backlog"], "layout": "status-field",
             "epic": None, "outside": False, "excluded": []}

    def assert_gates(accepted):
        assert item(tmp_path, "consumer")["eligible"]
        child = item(tmp_path, "requires-signoff")
        assert child["eligible"] is accepted
        assert child["causal_items"] == ([] if accepted else ["producer"])
        assert item(tmp_path, "both-gates")["effective_state"] == "Blocked"
        assert item(tmp_path, "waiting-signoff")["stored_state"] == "Waiting"
        events = count_eligible(tmp_path, query, dispatch=True)
        assert any(e[:2] == ["reconcile", "waiting-signoff"] for e in events) is accepted

    assert_gates(False)
    payload = {"requested_changes": "Revise the result."} if decision == "request_changes" else {}
    request = submission(tmp_path, item(tmp_path, "producer"), decision, payload)
    assert apply_delivery_action(tmp_path, request)["status"] == "applied"
    assert_gates(decision == "accept_delivery")


def test_signoff_cycle_in_rework_does_not_block_ordinary_dependents(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "producer", status="Awaiting acceptance", acceptance_record=acceptance(),
           extra="\n## Dependencies\nreviewer.\n")
    record(tmp_path, "reviewer", extra="\n## Dependencies\nHuman acceptance: producer\n")
    record(tmp_path, "ordinary", extra="\n## Dependencies\nproducer.\n")
    record(tmp_path, "malformed", extra="\n## Dependencies\nHuman acceptance: producer or reviewer\n")
    commit_all(tmp_path)
    assert item(tmp_path, "reviewer")["effective_state"] == "Waiting"
    assert item(tmp_path, "malformed")["dependency_blocker"]["kind"] == "malformed_dependency"
    change = submission(tmp_path, item(tmp_path, "producer"), "request_changes",
                        {"requested_changes": "Review the new work."})
    assert apply_delivery_action(tmp_path, change)["status"] == "applied"
    assert item(tmp_path, "reviewer")["dependency_blocker"]["kind"] == "dependency_cycle"
    assert item(tmp_path, "ordinary")["eligible"]


def test_historical_completion_is_delivery_evidence_only(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "legacy", status="Completed", folder="completed-backlog/features")
    record(tmp_path, "ordinary", extra="\n## Dependencies\n\nlegacy.\n")
    record(tmp_path, "gated", extra="\n## Dependencies\n\nHuman acceptance: legacy\n")
    commit_all(tmp_path)
    assert item(tmp_path, "ordinary")["eligible"]
    assert item(tmp_path, "gated")["dependency_blocker"]["kind"] == "closed_dependency"


def test_pending_completed_and_ready_rework_keep_dependencies_satisfied(tmp_path):
    initialize(tmp_path)
    delivered = record(tmp_path, "delivered-item", status="Awaiting acceptance",
                       acceptance_record=acceptance())
    record(tmp_path, "dependent-item", extra="\n## Dependencies\n\ndelivered-item.\n")
    commit_all(tmp_path)

    snapshot = inventory(tmp_path)
    rows = {row["item_id"]: row for row in snapshot["items"]}
    assert rows["delivered-item"]["acceptance"]["state"] == "pending"
    assert rows["delivered-item"]["delivery_satisfied"] is True
    assert rows["dependent-item"]["eligible"] is True

    result = apply_delivery_action(
        tmp_path,
        submission(tmp_path, rows["delivered-item"], "request_changes",
                   {"requested_changes": "Refine this delivery."}),
    )
    assert result["status"] == "applied"
    snapshot = inventory(tmp_path)
    rows = {row["item_id"]: row for row in snapshot["items"]}
    assert rows["delivered-item"]["stored_state"] == "Ready"
    assert rows["delivered-item"]["delivery_satisfied"] is True
    assert rows["dependent-item"]["eligible"] is True


@pytest.mark.parametrize("state", [
    "Ready", "Starting", "Running", "Stalled", "Waiting", "Blocked", "Holding",
    "User Action Required", "Awaiting Review",
])
def test_requested_changes_remain_valid_through_active_rework_lifecycle(state):
    projected = {
        **acceptance(),
        "state": "changes_requested",
        "decision": {"kind": "request_changes"},
    }

    validate_delivery_lifecycle(projected, state, active=True)


def test_requested_changes_do_not_validate_a_closed_or_archived_lifecycle():
    projected = {
        **acceptance(),
        "state": "changes_requested",
        "decision": {"kind": "request_changes"},
    }

    with pytest.raises(ValueError, match="Invalid delivery lifecycle"):
        validate_delivery_lifecycle(projected, "Completed", active=True)
    with pytest.raises(ValueError, match="Invalid delivery lifecycle"):
        validate_delivery_lifecycle(projected, "Ready", active=False)


def test_historical_archive_without_headers_is_projected_without_rewrite(tmp_path):
    path = tmp_path / "backlog/completed-backlog/features/legacy-item.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Legacy delivery\n\n## Summary\n\nPreserve me.\n")
    before = path.read_bytes()

    snapshot = inventory(tmp_path)

    assert snapshot["errors"] == []
    assert snapshot["archive_debt"] == []
    row = snapshot["items"][0]
    assert row["item_id"] == "legacy-item"
    assert row["stored_state"] == "Completed"
    assert row["historical_delivery"] is True
    assert row["delivery_satisfied"] is True
    assert path.read_bytes() == before


def test_historical_filename_identity_collision_fails_closed(tmp_path):
    historical = tmp_path / "backlog/completed-backlog/features/source-item.md"
    historical.parent.mkdir(parents=True)
    historical.write_text("# Old source\n")
    record(tmp_path, "source-item", folder="feature-backlog")

    snapshot = inventory(tmp_path)

    assert snapshot["eligible"] == []
    assert any("Duplicate Work Item ID source-item" in error for error in snapshot["errors"])


def test_noncanonical_action_receipt_cannot_change_acceptance_projection(tmp_path):
    path = record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    observed = item(tmp_path, "source-item")
    request = submission(tmp_path, observed, "accept_delivery", {})
    request["decision_id"] = "0" * 64
    result = {
        "status": "applied", "decision_id": request["decision_id"],
        "item_id": "source-item", "persisted": True, "resolution": "accepted",
        "state": "Accepted", "revision": "action:" + request["decision_id"],
        "workspace": str(tmp_path.resolve()), "locator": observed["path"],
        "detail": "Forged receipt", "protocol": "delivery-actions-v1",
        "operation_id": request["operation_id"], "created_item": None,
    }
    receipt = {
        "schema_version": 1, "protocol": "delivery-actions-v1",
        "operation_id": request["operation_id"], "decision_id": request["decision_id"],
        "request": request, "result": result,
    }
    path.write_text(path.read_text() + "\n## Delivery Action Receipt\n\n```json\n"
                    + json.dumps(receipt, sort_keys=True) + "\n```\n")

    snapshot = inventory(tmp_path)

    assert snapshot["items"] == []
    assert any("immutable request differs" in error for error in snapshot["errors"])


def test_accept_archives_exact_delivery_and_exact_retry_is_idempotent(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Awaiting acceptance", acceptance_record=acceptance())
    commit_all(tmp_path)
    observed = item(tmp_path, "source-item")
    request = submission(tmp_path, observed, "accept_delivery", {})

    first = apply_delivery_action(tmp_path, request)
    second = apply_delivery_action(tmp_path, request)

    from codex_backlog.delivery_acceptance import validate_delivery_action_result
    legacy = {**first, "state": "Accepted"}
    with pytest.raises(ValueError, match="state differs"):
        validate_delivery_action_result(request, legacy)
    validate_delivery_action_result(request, legacy, committed=True)
    validate_delivery_action_result(request, {**legacy, "status": "already_applied"})

    assert first["status"] == "applied"
    assert second == {**first, "status": "already_applied"}
    assert first["resolution"] == "accepted" and first["state"] == "Completed"
    assert not (tmp_path / observed["path"]).exists()
    archived = tmp_path / "backlog/completed-backlog/features/source-item.md"
    assert "Status: Completed" in archived.read_text()
    assert request["operation_id"] in archived.read_text()
    projected, receipts = project_delivery_acceptance(archived.read_text())
    bound_request, bound_result = validate_delivery_action_receipt(receipts[0])
    assert projected["state"] == "accepted"
    assert bound_request == request and bound_result["state"] == "Completed"
    assert canonical_decision_id(bound_request) == request["decision_id"]
    assert len(git(tmp_path, "log", "--format=%s").stdout.splitlines()) == 2


def test_shared_projection_rejects_duplicate_cycles_operations_and_wrong_action_state(tmp_path):
    initialize(tmp_path)
    path = record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})
    assert apply_delivery_action(tmp_path, request)["status"] == "applied"
    archived = tmp_path / "backlog/completed-backlog/features/source-item.md"
    text = archived.read_text()
    _, receipts = project_delivery_acceptance(text)
    receipt_section = "\n\n## Delivery Action Receipt\n\n```json\n" + json.dumps(
        receipts[0], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ) + "\n```\n"
    acceptance_section = "\n\n## Delivery Acceptance\n\n```json\n" + json.dumps(
        acceptance(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ) + "\n```\n"

    with pytest.raises(ValueError, match="operation is duplicated"):
        project_delivery_acceptance(text + receipt_section)
    with pytest.raises(ValueError, match="ID is reused"):
        project_delivery_acceptance(text + acceptance_section)
    wrong_state = json.loads(json.dumps(receipts[0]))
    wrong_state["result"]["state"] = "Ready"
    with pytest.raises(ValueError, match="result state differs"):
        validate_delivery_action_receipt(wrong_state)


@pytest.mark.parametrize("heading", ["Required Order", "Recommended order by UX impact"])
def test_series_index_stays_active_while_a_delivered_child_awaits_acceptance(tmp_path, heading):
    initialize(tmp_path)
    series = "backlog/feature-backlog/acceptance-series/index.md"
    record(
        tmp_path, "first-child", status="Completed", folder="feature-backlog/acceptance-series",
        acceptance_record=acceptance("a" * 64), extra=f"Series: {series}\n",
    )
    record(
        tmp_path, "second-child", status="Completed", folder="feature-backlog/acceptance-series",
        acceptance_record=acceptance("b" * 64), extra=f"Series: {series}\n",
    )
    index = tmp_path / series
    index.write_text(
        f"# Acceptance series\n\n## {heading}\n"
        "1. [First](first-child.md)\n2. [Second](second-child.md)\n"
    )
    commit_all(tmp_path)

    accepted = apply_delivery_action(
        tmp_path,
        submission(tmp_path, item(tmp_path, "second-child"), "accept_delivery", {}),
    )
    snapshot = inventory(tmp_path)
    rows = {row["item_id"]: row for row in snapshot["items"]}

    assert rows["second-child"]["dependencies"] == (["first-child"] if heading == "Required Order" else [])
    assert accepted["status"] == "applied"
    assert rows["first-child"]["acceptance"]["state"] == "pending"
    assert rows["second-child"]["stored_state"] == "Completed"
    assert rows["second-child"]["acceptance"]["state"] == "accepted"
    assert index.is_file()
    assert not (tmp_path / "backlog/completed-backlog/features/acceptance-series/index.md").exists()
    accepted_path = tmp_path / rows["second-child"]["path"]
    assert rows["second-child"]["series"] == series
    assert "../../completed-backlog/features/second-child.md" in index.read_text()
    assert (index.parent / "../../completed-backlog/features/second-child.md").resolve() == accepted_path


@pytest.mark.parametrize("heading", ["Required Order", "Recommended order by UX impact"])
def test_accepting_final_required_series_member_archives_index_and_updates_backlinks(tmp_path, heading):
    initialize(tmp_path)
    series = "backlog/feature-backlog/acceptance-series/index.md"
    for item_id, delivery_id in (("first-child", "a" * 64), ("second-child", "b" * 64)):
        record(
            tmp_path, item_id, status="Completed", folder="feature-backlog/acceptance-series",
            acceptance_record=acceptance(delivery_id), extra=f"Series: {series}\n",
        )
    legacy = record(tmp_path, "legacy", status="Completed", folder="completed-backlog/features",
                    extra=f"Series: {series}\n")
    legacy_bytes = legacy.read_bytes()
    index = tmp_path / series
    index.write_text(
        f"# Acceptance series\n\n## {heading}\n"
        "1. [First](first-child.md)\n2. [Second](second-child.md)\n"
        "3. [Legacy](../../completed-backlog/features/legacy.md)\n"
    )
    commit_all(tmp_path)

    first = apply_delivery_action(
        tmp_path, submission(tmp_path, item(tmp_path, "first-child"), "accept_delivery", {}),
    )
    request = submission(tmp_path, item(tmp_path, "second-child"), "accept_delivery", {}, operation="2" * 32)
    second = apply_delivery_action(tmp_path, request)
    assert apply_delivery_action(tmp_path, request)["status"] == "already_applied"

    assert first["status"] == second["status"] == "applied"
    archived_index = tmp_path / "backlog/completed-backlog/features/acceptance-series/index.md"
    assert archived_index.is_file()
    assert not index.exists()
    snapshot = inventory(tmp_path)
    assert snapshot["errors"] == []
    rows = {row["item_id"]: row for row in snapshot["items"]}
    assert legacy.read_bytes() == legacy_bytes
    for item_id in ("first-child", "second-child", "legacy"):
        row = rows[item_id]
        assert row["stored_state"] == "Completed"
        assert row["series"] == "backlog/completed-backlog/features/acceptance-series/index.md"
        assert f"../{item_id}.md" in archived_index.read_text()
        assert (archived_index.parent / f"../{item_id}.md").resolve() == tmp_path / row["path"]


@pytest.mark.parametrize("links", [
    "1. [First](first.md)",  # The index omits a child with a backlink.
    "1. [First](first.md)\n2. [Second](second.md)\n3. [Again](second.md)",
    "1. [First](first.md)\n2. [Second](wrong/second.md)",
])
def test_inconsistent_series_rejects_before_publication(tmp_path, links):
    initialize(tmp_path)
    series = "backlog/feature-backlog/example/index.md"
    for name in ("first", "second"):
        record(tmp_path, name, status="Awaiting acceptance", folder="feature-backlog/example",
               acceptance_record=acceptance(), extra=f"Series: {series}\n")
    (tmp_path / series).write_text("## Recommended order by UX impact\n" + links + "\n")
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "second"), "accept_delivery", {})
    before = git(tmp_path, "rev-parse", "HEAD").stdout
    result = apply_delivery_action(tmp_path, request)
    assert result["status"] == "rejected" and result["persisted"] is False
    assert git(tmp_path, "rev-parse", "HEAD").stdout == before
    assert item(tmp_path, "second")["acceptance"]["state"] == "pending"


def test_unavailable_readback_after_commit_keeps_exact_retry_available(tmp_path, monkeypatch):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Awaiting acceptance", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})

    def unavailable(*args, **kwargs):
        raise ValueError("inventory unavailable after publication")

    with monkeypatch.context() as patch:
        patch.setattr(project_module, "_actual_action_result", unavailable)
        result = apply_delivery_action(tmp_path, request)
        assert result["status"] == "unknown" and result["persisted"] is None
    assert apply_delivery_action(tmp_path, request)["status"] == "already_applied"


def test_request_changes_keeps_delivery_satisfied_for_later_dependency(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    record(tmp_path, "queued-dependent", extra="\n## Dependencies\n\nsource-item.\n")
    record(tmp_path, "running-dependent", status="Running",
           extra="\n## Dependencies\n\nsource-item.\n")
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "request_changes",
                         {"requested_changes": "Clarify café behavior."})

    result = apply_delivery_action(tmp_path, request)
    record(tmp_path, "later-dependent", extra="\n## Dependencies\n\nsource-item.\n")
    snapshot = inventory(tmp_path)
    rows = {row["item_id"]: row for row in snapshot["items"]}

    assert result["status"] == "applied" and result["state"] == "Ready"
    assert rows["source-item"]["delivery_satisfied"] is True
    assert rows["source-item"]["eligible"] is True
    assert rows["source-item"]["acceptance"]["state"] == "changes_requested"
    assert rows["queued-dependent"]["eligible"] is True
    assert rows["running-dependent"]["effective_state"] == "Running"
    assert rows["later-dependent"]["eligible"] is True
    assert "Clarify café behavior." in (tmp_path / rows["source-item"]["path"]).read_text()


@pytest.mark.parametrize('prerequisite,expected', [
    ('Ready', 'Waiting'), ('Running', 'Waiting'), ('Blocked', 'Waiting'),
    ('Completed', 'Ready'), ('missing', 'Blocked'), ('historical-back-edge', 'Waiting'),
])
def test_feedback_records_dependency_aware_state_and_preserves_delivery(tmp_path, prerequisite, expected):
    initialize(tmp_path)
    source = record(tmp_path, 'source-item', status='Awaiting acceptance',
                    acceptance_record=acceptance(), extra='\n## Dependencies\n\nprerequisite-item.\n')
    if prerequisite != 'missing':
        record(tmp_path, 'prerequisite-item', status='Ready' if prerequisite == 'historical-back-edge' else prerequisite,
               folder='completed-backlog/features' if prerequisite == 'Completed' else 'feature-backlog',
               extra='\n## Dependencies\n\nsource-item.\n' if prerequisite == 'historical-back-edge' else '')
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'request_changes',
                         {'requested_changes': '  Exact café feedback\n\n '})
    first = apply_delivery_action(tmp_path, request)
    assert first['status'] == 'applied', first
    assert first['state'] == expected
    from codex_backlog.delivery_acceptance import _json_sections, validate_delivery_action_result
    validate_delivery_action_result(request, first)
    saved = _json_sections(source.read_text(), 'Requested Changes')[0]
    assert saved['instruction'] == 'Apply the following feedback:   Exact café feedback\n\n '
    assert saved['next_work']['state'] == expected
    assert saved['next_work']['dependencies'] == ['prerequisite-item']
    assert saved['next_work']['reason'] and saved['next_work']['next_action']
    assert '/submission' not in saved['next_work']['reason']
    observed = item(tmp_path, 'source-item')
    assert observed['delivery_satisfied'] is True
    if expected != 'Ready':
        assert observed['lifecycle_context']['reason'] == saved['next_work']['reason']
    if expected == 'Blocked':
        assert observed['provider_blocker']['owner'] == 'Dev Backlog Coordinator'
    before = git(tmp_path, 'rev-parse', 'HEAD').stdout
    assert apply_delivery_action(tmp_path, request)['status'] == 'already_applied'
    assert git(tmp_path, 'rev-parse', 'HEAD').stdout == before


def test_feedback_observes_required_order_and_stops_at_delivered_prerequisite(tmp_path):
    initialize(tmp_path)
    series = 'backlog/feature-backlog/series/index.md'
    first = record(tmp_path, 'first-child', status='Awaiting acceptance', acceptance_record=acceptance('a' * 64),
                   folder='feature-backlog/series', extra=f'Series: {series}\n\n## Dependencies\n\nmissing-history.\n')
    record(tmp_path, 'second-child', status='Awaiting acceptance', acceptance_record=acceptance('b' * 64),
           folder='feature-backlog/series', extra=f'Series: {series}\n')
    (tmp_path / series).write_text('# Series\n\n## Required Order\n1. [First](first-child.md)\n2. [Second](second-child.md)\n')
    commit_all(tmp_path)
    scope = observe_submission_scope(tmp_path, ['second-child'], include_dependencies=True)
    assert {row['item_id'] for row in scope['items']} == {'first-child', 'second-child'}
    assert first.relative_to(tmp_path).as_posix() in scope['observations']
    assert series in scope['observations']
    result = apply_delivery_action(tmp_path, submission(tmp_path, item(tmp_path, 'second-child'),
        'request_changes', {'requested_changes': 'Refine the second child.'}))
    assert result['status'] == 'applied' and result['state'] == 'Ready'


def test_feedback_revalidates_prerequisite_at_publication(tmp_path, monkeypatch):
    initialize(tmp_path)
    record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
           extra='\n## Dependencies\n\nprerequisite-item.\n')
    prerequisite = record(tmp_path, 'prerequisite-item')
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'request_changes', {'requested_changes': 'Feedback'})
    original = project_module._commit_action

    def change_then_commit(repository, request, writes, scope):
        prerequisite.write_text(prerequisite.read_text() + '\nChanged prerequisite.\n')
        return original(repository, request, writes, scope)

    monkeypatch.setattr(project_module, '_commit_action', change_then_commit)
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'rejected' and result['persisted'] is False
    assert item(tmp_path, 'source-item')['stored_state'] == 'Awaiting acceptance'


def test_submission_readiness_preserves_real_undelivered_cycle(tmp_path):
    from codex_backlog.provider import submission_readiness
    initialize(tmp_path)
    record(tmp_path, 'first-item', extra='\n## Dependencies\n\nsecond-item.\n')
    record(tmp_path, 'second-item', extra='\n## Dependencies\n\nfirst-item.\n')
    commit_all(tmp_path)
    scope = observe_submission_scope(tmp_path, ['first-item'], include_dependencies=True)
    result = submission_readiness(scope, 'first-item')
    assert result['state'] == 'Blocked'
    assert 'cycle' in result['reason']


@pytest.mark.parametrize('dependency,expected', [('source-item', 'Blocked'), ('not valid!', 'Blocked')])
def test_feedback_rejects_self_and_malformed_dependencies_as_blocked(tmp_path, dependency, expected):
    initialize(tmp_path)
    record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
           extra='\n## Dependencies\n\n' + dependency + '\n')
    commit_all(tmp_path)
    result = apply_delivery_action(tmp_path, submission(tmp_path, item(tmp_path, 'source-item'),
        'request_changes', {'requested_changes': 'Saved despite the invalid prerequisite.'}))
    assert result['status'] == 'applied' and result['state'] == expected


def test_submission_and_inventory_share_historical_series_projection(tmp_path):
    from codex_backlog.provider import _apply_series_dependencies
    initialize(tmp_path)
    old = 'backlog/feature-backlog/series/index.md'
    archive = 'backlog/completed-backlog/features/series/index.md'
    record(tmp_path, 'first-item', status='Completed', folder='completed-backlog/features', extra=f'Series: {old}\n')
    index = tmp_path / archive
    index.parent.mkdir(parents=True)
    index.write_text('# Series\n\n## Required Order\n1. [First](../first-item.md)\n')
    commit_all(tmp_path)
    scope = observe_submission_scope(tmp_path, ['first-item'])
    row = scope['items'][0]
    reads = []

    def read_index(path):
        reads.append(path.relative_to(tmp_path).as_posix())
        return path.read_bytes()

    _apply_series_dependencies(tmp_path, row, read_index)
    assert row['series'] == item(tmp_path, 'first-item')['series'] == archive
    assert reads and set(reads) == {archive}


def test_feedback_does_not_accept_unpublished_series_index_deletion(tmp_path):
    initialize(tmp_path)
    series = 'backlog/feature-backlog/series/index.md'
    record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
           folder='feature-backlog/series', extra=f'Series: {series}\n')
    index = tmp_path / series
    index.write_text('# Series\n\n## Required Order\n1. [Source](source-item.md)\n')
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'request_changes', {'requested_changes': 'Feedback'})
    index.unlink()
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'rejected' and result['persisted'] is False


def test_ready_rework_still_satisfies_epic_delivery_completion(tmp_path):
    initialize(tmp_path)
    record(
        tmp_path, "epic-child", status="Completed", folder="feature-backlog/example-epic",
        acceptance_record=acceptance(),
    )
    commit_all(tmp_path)
    request_changes = submission(
        tmp_path, item(tmp_path, "epic-child"), "request_changes",
        {"requested_changes": "Refine the delivered behavior."},
    )
    assert apply_delivery_action(tmp_path, request_changes)["status"] == "applied"
    query = {
        "epic": "backlog/feature-backlog/example-epic", "outside": False,
        "excluded": [], "paths": ["backlog/feature-backlog"], "layout": "status-field",
    }

    events = count_eligible(tmp_path, query, dispatch=True)

    assert any(event[0] == "epic_check" for event in events)


def test_followup_preserves_historical_source_and_is_context_not_dependency(tmp_path):
    initialize(tmp_path)
    source = tmp_path / "backlog/completed-backlog/features/legacy-item.md"
    source.parent.mkdir(parents=True)
    source.write_text("# Preserved legacy\n\n## Summary\n\nOld bytes.\n")
    commit_all(tmp_path)
    before = source.read_bytes()
    request = submission(tmp_path, item(tmp_path, "legacy-item"), "create_followup", {
        "title": "Follow café behavior", "type": "Feature", "requested_work": "Add one new case."
    })

    first = apply_delivery_action(tmp_path, request)
    second = apply_delivery_action(tmp_path, request)

    assert first["status"] == "applied"
    assert second == {**first, "status": "already_applied"}
    child = item(tmp_path, first["created_item"]["item_id"])
    assert child["stored_state"] == "Ready" and child["eligible"] is True
    assert child["originating_work_item"] == {"item_id": "legacy-item"}
    assert child["dependencies"] == []
    assert source.read_bytes() == before


def test_exact_followup_retry_reports_current_child_locator_after_normal_lifecycle_move(tmp_path):
    initialize(tmp_path)
    source = tmp_path / "backlog/completed-backlog/features/legacy-item.md"
    source.parent.mkdir(parents=True)
    source.write_text("# Preserved legacy\n\n## Summary\n\nOld bytes.\n")
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "legacy-item"), "create_followup", {
        "title": "Follow-up", "type": "Feature", "requested_work": "Investigate the result."
    })
    first = apply_delivery_action(tmp_path, request)
    child = first["created_item"]
    old_path = tmp_path / child["locator"]
    moved = tmp_path / "backlog/blocked" / old_path.name
    moved.parent.mkdir(parents=True)
    moved.write_text(old_path.read_text().replace("Status: Ready", "Status: Blocked"))
    old_path.unlink()
    git(tmp_path, "add", "--", child["locator"], moved.relative_to(tmp_path).as_posix())
    git(tmp_path, "commit", "-m", "Move follow-up through normal lifecycle")

    replayed = apply_delivery_action(tmp_path, request)
    current = item(tmp_path, child["item_id"])

    assert replayed["status"] == "already_applied"
    assert replayed["created_item"] == {
        "item_id": child["item_id"], "revision": current["revision"], "locator": current["path"],
    }


def test_reused_operation_with_changed_unicode_payload_is_rejected(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    observed = item(tmp_path, "source-item")
    request = submission(tmp_path, observed, "create_followup", {
        "title": "Résumé", "type": "Feature", "requested_work": "Café parity."
    })
    # The file provider also runs under the standalone coordinator's minimal environment.
    provider_only = (
        "import pathlib, runpy, sys; "
        "sys.modules['jsonschema'] = None; "
        "sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent)); "
        "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    process = subprocess.run(
        [sys.executable, "-c", provider_only, str(READY_COUNT)], cwd=tmp_path,
        input=json.dumps({"action": "delivery_action", "submission": request}, ensure_ascii=False),
        text=True, capture_output=True, check=False,
    )
    assert process.returncode == 0, process.stderr
    applied = json.loads(process.stdout)["delivery_action"]
    assert applied["status"] == "applied" and applied["decision_id"] == request["decision_id"]
    changed = submission(tmp_path, observed, "create_followup", {
        "title": "Résumé", "type": "Feature", "requested_work": "Different work."
    })

    result = apply_delivery_action(tmp_path, changed)

    assert result["status"] == "rejected" and result["persisted"] is False
    assert "operation_id" in result["detail"]
    assert len([row for row in inventory(tmp_path)["items"] if row.get("originating_work_item")]) == 1


def test_untracked_followup_collision_is_not_adopted_as_a_receipt(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "create_followup", {
        "title": "Follow-up", "type": "Feature", "requested_work": "New work."
    })
    collision = tmp_path / "backlog/feature-backlog" / f"follow-up-{request['operation_id']}.md"
    collision.write_text("untrusted working-tree bytes\n")
    before = collision.read_bytes()

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "rejected" and result["persisted"] is False
    assert "unavailable" in result["detail"] or "destination already exists" in result["detail"]
    assert collision.read_bytes() == before
    assert git(tmp_path, "status", "--porcelain", "--", collision.relative_to(tmp_path).as_posix()).stdout


def test_committed_receipt_reconciles_a_crash_after_publication(tmp_path, monkeypatch):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})
    commit_action = project_module._commit_action

    def crash_after_commit(*args, **kwargs):
        commit_action(*args, **kwargs)
        raise OSError("lost response after commit")

    monkeypatch.setattr(project_module, "_commit_action", crash_after_commit)

    reconciled = apply_delivery_action(tmp_path, request)
    replayed = apply_delivery_action(tmp_path, request)

    assert reconciled["status"] == "already_applied" and reconciled["persisted"] is True
    assert replayed == reconciled
    assert len(git(tmp_path, "log", "--format=%s").stdout.splitlines()) == 2


@pytest.mark.parametrize("boundary", [
    "replace:backlog/feature-backlog/source-item.md",
    "replace:backlog/completed-backlog/features/source-item.md",
    "index",
    "commit",
])
def test_exact_retry_recovers_process_death_at_each_publication_boundary(
        tmp_path, monkeypatch, boundary):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})
    raised = False

    def kill_at_boundary(observed):
        nonlocal raised
        if observed == boundary and not raised:
            raised = True
            raise SystemExit("simulated process death")

    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", kill_at_boundary)
    with pytest.raises(SystemExit, match="simulated process death"):
        apply_delivery_action(tmp_path, request)

    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", lambda _boundary: None)
    replayed = apply_delivery_action(tmp_path, request)

    assert replayed["status"] == "already_applied"
    assert replayed["persisted"] is True
    assert len(git(tmp_path, "log", "--format=%s").stdout.splitlines()) == 2
    assert git(tmp_path, "status", "--porcelain", "--", "backlog").stdout == ""


def test_hard_death_mixed_commit_keeps_recovery_outcome_unknown(tmp_path, monkeypatch):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})

    def kill_after_commit(boundary):
        if boundary == "commit":
            raise SystemExit("simulated process death")

    monkeypatch.setattr(
        project_module.recovery_transaction, "delivery_action_checkpoint", kill_after_commit,
    )
    with pytest.raises(SystemExit, match="simulated process death"):
        apply_delivery_action(tmp_path, request)

    unrelated = tmp_path / "unrelated.txt"
    unrelated.write_text("foreign commit content\n")
    git(tmp_path, "add", "unrelated.txt")
    git(tmp_path, "commit", "--amend", "--no-edit")
    marker = project_module.recovery_transaction.delivery_action_marker(
        tmp_path, request["operation_id"],
    )
    monkeypatch.setattr(
        project_module.recovery_transaction, "delivery_action_checkpoint", lambda _boundary: None,
    )

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "unknown" and result["persisted"] is None
    assert marker.is_file()
    assert unrelated.read_text() == "foreign commit content\n"
    assert len(git(tmp_path, "log", "--format=%s").stdout.splitlines()) == 2


def test_recovery_never_adopts_foreign_bytes_after_interrupted_replace(tmp_path, monkeypatch):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})

    def kill_after_source(observed):
        if observed == "replace:backlog/feature-backlog/source-item.md":
            raise SystemExit("simulated process death")

    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", kill_after_source)
    with pytest.raises(SystemExit):
        apply_delivery_action(tmp_path, request)
    source = tmp_path / request["observed"]["locator"]
    source.write_text("unrelated user bytes\n")
    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", lambda _boundary: None)

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "unknown" and result["persisted"] is None
    assert source.read_text() == "unrelated user bytes\n"
    assert len(git(tmp_path, "log", "--format=%s").stdout.splitlines()) == 1


def test_uncertain_rollback_is_unknown_until_exact_retry_reconciles(tmp_path, monkeypatch):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})
    original_rollback = project_module.recovery_transaction.rollback_delivery_action

    def fail_at_index(boundary):
        if boundary == "index":
            raise OSError("index response was interrupted")

    def uncertain_rollback(*_args, **_kwargs):
        raise OSError("rollback response was interrupted")

    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", fail_at_index)
    monkeypatch.setattr(project_module.recovery_transaction, "rollback_delivery_action", uncertain_rollback)

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "unknown" and result["persisted"] is None
    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", lambda _boundary: None)
    monkeypatch.setattr(project_module.recovery_transaction, "rollback_delivery_action", original_rollback)
    replayed = apply_delivery_action(tmp_path, request)
    assert replayed["status"] == "already_applied" and replayed["persisted"] is True


@pytest.mark.parametrize("boundary", [
    "replace:backlog/feature-backlog/acceptance-series/second-child.md",
    "replace:backlog/completed-backlog/features/second-child.md",
    "replace:backlog/completed-backlog/features/first-child.md",
    "replace:backlog/feature-backlog/acceptance-series/index.md",
    "replace:backlog/completed-backlog/features/acceptance-series/index.md",
    "index",
    "commit",
])
def test_final_series_acceptance_recovers_every_multi_path_publication_boundary(
        tmp_path, monkeypatch, boundary):
    initialize(tmp_path)
    series = "backlog/feature-backlog/acceptance-series/index.md"
    for item_id, delivery_id in (("first-child", "a" * 64), ("second-child", "b" * 64)):
        record(
            tmp_path, item_id, status="Completed", folder="feature-backlog/acceptance-series",
            acceptance_record=acceptance(delivery_id), extra=f"Series: {series}\n",
        )
    (tmp_path / series).write_text(
        "# Acceptance series\n\n## Required Order\n"
        "1. [First](first-child.md)\n2. [Second](second-child.md)\n"
    )
    commit_all(tmp_path)
    assert apply_delivery_action(
        tmp_path, submission(tmp_path, item(tmp_path, "first-child"), "accept_delivery", {}),
    )["status"] == "applied"
    request = submission(
        tmp_path, item(tmp_path, "second-child"), "accept_delivery", {}, operation="2" * 32,
    )
    raised = False

    def kill_at_boundary(observed):
        nonlocal raised
        if observed == boundary and not raised:
            raised = True
            raise SystemExit("simulated process death")

    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", kill_at_boundary)
    with pytest.raises(SystemExit):
        apply_delivery_action(tmp_path, request)
    monkeypatch.setattr(project_module.recovery_transaction, "delivery_action_checkpoint", lambda _boundary: None)

    replayed = apply_delivery_action(tmp_path, request)
    snapshot = inventory(tmp_path)

    assert replayed["status"] == "already_applied"
    assert snapshot["errors"] == []
    assert not (tmp_path / series).exists()
    assert (tmp_path / "backlog/completed-backlog/features/acceptance-series/index.md").is_file()


def test_delivery_action_requires_configured_primary_attached_branch(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "accept_delivery", {})
    git(tmp_path, "switch", "-c", "feature")

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "rejected" and result["persisted"] is False
    assert "canonical primary" in result["detail"]
    assert (tmp_path / request["observed"]["locator"]).exists()


def test_exact_retry_uses_historical_receipt_and_reports_current_redelivery(tmp_path):
    initialize(tmp_path)
    path = record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "request_changes",
                         {"requested_changes": "First correction."})
    first = apply_delivery_action(tmp_path, request)
    assert first["state"] == "Ready"
    path.write_text(path.read_text().replace("Status: Ready", "Status: Awaiting acceptance")
                    + "\n## Delivery Acceptance\n\n```json\n"
                    + json.dumps(acceptance("e" * 64), sort_keys=True) + "\n```\n")
    commit_all(tmp_path, "redelivery")

    retry = apply_delivery_action(tmp_path, request)

    current = item(tmp_path, "source-item")
    assert retry["status"] == "already_applied"
    assert retry["state"] == "Awaiting acceptance" and retry["revision"] == current["revision"]
    assert retry["resolution"] == "changes_requested"
    assert "committed operation receipt" in retry["detail"].lower()
    assert current["acceptance"]["delivery_id"] == "e" * 64
    assert current["acceptance"]["state"] == "pending"
    assert current["acceptance"]["decision"] is None
    assert len(current["delivery_action_receipts"]) == 1
    historical_request, _ = validate_delivery_action_receipt(
        current["delivery_action_receipts"][0],
    )
    assert historical_request["observed"]["delivery_id"] == "d" * 64


def test_dirty_source_is_rejected_without_overwrite(tmp_path):
    initialize(tmp_path)
    path = record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    observed = item(tmp_path, "source-item")
    request = submission(tmp_path, observed, "accept_delivery", {})
    path.write_text(path.read_text() + "\nlocal user note\n")
    before = path.read_bytes()

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "rejected" and result["persisted"] is False
    assert any(word in result["detail"] for word in ("stale", "published", "unavailable"))
    assert path.read_bytes() == before


def test_delivery_action_preserves_unrelated_staged_unstaged_and_untracked_changes(tmp_path):
    initialize(tmp_path)
    record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    staged = tmp_path / "staged.txt"
    unstaged = tmp_path / "unstaged.txt"
    staged.write_text("base staged\n")
    unstaged.write_text("base unstaged\n")
    commit_all(tmp_path)
    staged.write_text("user staged\n")
    git(tmp_path, "add", "staged.txt")
    unstaged.write_text("user unstaged\n")
    untracked = tmp_path / "untracked.txt"
    untracked.write_text("user untracked\n")
    before = git(tmp_path, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    request = submission(tmp_path, item(tmp_path, "source-item"), "create_followup", {
        "title": "Separate follow-up", "type": "Feature", "requested_work": "New work."
    })

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "applied"
    assert git(tmp_path, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout == before
    assert staged.read_text() == "user staged\n"
    assert unstaged.read_text() == "user unstaged\n"
    assert untracked.read_text() == "user untracked\n"
    changed = git(tmp_path, "diff", "--name-only", "HEAD^", "HEAD").stdout.splitlines()
    assert changed == [result["created_item"]["locator"]]


@pytest.mark.parametrize("kind,payload", [
    ("request_changes", {"requested_changes": ""}),
    ("create_followup", {"title": "x", "type": "Task", "requested_work": "y"}),
])
def test_invalid_action_payload_never_mutates(tmp_path, kind, payload):
    initialize(tmp_path)
    path = record(tmp_path, "source-item", status="Completed", acceptance_record=acceptance())
    commit_all(tmp_path)
    before = path.read_bytes()
    request = submission(tmp_path, item(tmp_path, "source-item"), kind, payload)

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "rejected" and result["persisted"] is False
    assert path.read_bytes() == before
    assert len(git(tmp_path, "log", "--format=%s").stdout.splitlines()) == 1

def test_historical_failed_item_without_id_preserves_inventory(tmp_path):
    path = tmp_path / "backlog/failed-backlog/defects/old-defect.md"
    path.parent.mkdir(parents=True)
    path.write_text("# An earlier defect\n\nStatus: Failed\nProvider: file\n")
    record(tmp_path, "current-item")
    snapshot = inventory(tmp_path)
    assert not snapshot["errors"]
    assert [row["item_id"] for row in snapshot["items"]] == ["current-item"]
    assert any(row["path"].endswith("old-defect.md") for row in snapshot["archive_debt"])


def test_feedback_instruction_preserves_exact_input_and_replays_once(tmp_path):
    initialize(tmp_path)
    path = record(tmp_path, "source-item", status="Awaiting acceptance",
                  acceptance_record=acceptance())
    commit_all(tmp_path)
    feedback = "  Clarify café behavior.\n\nKeep this line\tand trailing spaces.  \n"
    request = submission(tmp_path, item(tmp_path, "source-item"), "request_changes",
                         {"requested_changes": feedback})

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "applied" and result["state"] == "Ready"
    committed = git(tmp_path, "show", f"HEAD:{path.relative_to(tmp_path)}").stdout
    section = committed.split("## Requested Changes\n\n```json\n", 1)[1].split("\n```", 1)[0]
    saved = json.loads(section)
    assert saved["requested_changes"] == feedback
    assert saved["instruction"] == "Apply the following feedback: " + feedback
    assert saved["next_work"]["state"] == "Ready"
    head = git(tmp_path, "rev-parse", "HEAD").stdout
    replay = apply_delivery_action(tmp_path, request)
    assert replay["status"] == "already_applied"
    assert git(tmp_path, "rev-parse", "HEAD").stdout == head
    assert path.read_bytes() == committed.encode()


def test_receipt_lookup_reads_only_matching_committed_blobs(tmp_path, monkeypatch):
    initialize(tmp_path)
    source = record(tmp_path, "source-item", status="Awaiting acceptance",
                    acceptance_record=acceptance())
    for index in range(100):
        record(tmp_path, f"unrelated-{index}")
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "request_changes",
                         {"requested_changes": "Refine this delivery."})
    assert apply_delivery_action(tmp_path, request)["status"] == "applied"
    # A committed archive path may contain spaces, Unicode and newlines. The
    # lookup must retain exact paths without Git's display quoting or line splitting.
    archived = tmp_path / "backlog/completed-backlog/features/archived café\nsource.md"
    archived.parent.mkdir(parents=True)
    source.rename(archived)
    commit_all(tmp_path, "move receipt")
    committed_bytes = archived.read_bytes()
    archived.write_text("unpublished replacement")
    (source.parent / "untracked.md").write_bytes(committed_bytes)
    calls = []
    original_git = project_module.git

    def counted_git(repository, *args, **kwargs):
        calls.append(args)
        return original_git(repository, *args, **kwargs)

    monkeypatch.setattr(project_module, "git", counted_git)
    found = project_module._find_action_receipt(tmp_path, request["operation_id"])

    assert len(found) == 1
    assert found[0][0] == archived.relative_to(tmp_path)
    assert found[0][1]["request"] == request
    assert len(calls) == 3  # Resolve HEAD, search its tree, read the one match.
    assert calls[1][0] == "grep" and calls[2][0] == "show"
    calls.clear()
    assert project_module._find_action_receipt(tmp_path, "0" * 32) == []
    assert len(calls) == 2 and not any(call[0] == "show" for call in calls)


def test_duplicate_committed_operation_is_still_rejected(tmp_path):
    initialize(tmp_path)
    source = record(tmp_path, "source-item", status="Awaiting acceptance",
                    acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "source-item"), "request_changes",
                         {"requested_changes": "Refine this delivery."})
    assert apply_delivery_action(tmp_path, request)["status"] == "applied"
    duplicate = tmp_path / "backlog/completed-backlog/features/duplicate.md"
    duplicate.parent.mkdir(parents=True)
    duplicate.write_bytes(source.read_bytes())
    commit_all(tmp_path, "duplicate receipt")
    head = git(tmp_path, "rev-parse", "HEAD").stdout

    result = apply_delivery_action(tmp_path, request)

    assert result["status"] == "rejected" and result["persisted"] is False
    assert "ambiguous" in result["detail"]
    assert git(tmp_path, "rev-parse", "HEAD").stdout == head


@pytest.mark.parametrize("failed_command", ["rev-parse", "grep", "show"])
def test_receipt_search_failure_is_not_treated_as_no_match(tmp_path, monkeypatch, failed_command):
    initialize(tmp_path)
    record(tmp_path, "source-item", extra="\n## Evidence\n\n" + "1" * 32)
    commit_all(tmp_path)
    original_git = project_module.git

    def failed_search(repository, *args, **kwargs):
        if args[0] == failed_command:
            return subprocess.CompletedProcess(args, 2, "", "search failed")
        return original_git(repository, *args, **kwargs)

    monkeypatch.setattr(project_module, "git", failed_search)
    with pytest.raises(project_module.recovery_transaction.DeliveryActionOutcomeUnknown):
        project_module._find_action_receipt(tmp_path, "1" * 32)


@pytest.mark.parametrize('kind,payload', [
    ('accept_delivery', {}),
    ('request_changes', {'requested_changes': 'Keep exact feedback.\n'}),
    ('create_followup', {'title': 'Follow up', 'type': 'Feature', 'requested_work': 'Later work.'}),
])
def test_delivery_submission_and_readback_do_not_inventory_unrelated_bodies(tmp_path, monkeypatch, kind, payload):
    initialize(tmp_path)
    record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), kind, payload)
    unrelated = record(tmp_path, 'unrelated-item')
    unrelated.write_text(unrelated.read_text() + '\n## Delivery Acceptance\n\ninvalid unrelated body\n')
    commit_all(tmp_path)

    def no_inventory(*args, **kwargs):
        pytest.fail('A submission must not compute the dashboard inventory')

    monkeypatch.setattr(project_module, 'inventory', no_inventory)
    first = apply_delivery_action(tmp_path, request)
    replay = apply_delivery_action(tmp_path, request)
    assert first['status'] == 'applied', first
    assert replay['status'] == 'already_applied', replay
    assert replay['revision'] == first['revision']
    assert unrelated.read_text().endswith('invalid unrelated body\n')


@pytest.mark.parametrize('alias', [False, True])
def test_submission_rejects_global_duplicate_identity_in_header(tmp_path, alias):
    initialize(tmp_path)
    source = record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'accept_delivery', {})
    duplicate = record(tmp_path, 'different-name' if alias else 'source-item', folder='defect-backlog')
    if alias:
        duplicate.write_text(duplicate.read_text().replace('Work Item ID: different-name', 'Work Item ID: source-item'))
    commit_all(tmp_path)
    before = source.read_bytes()
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'rejected', result
    assert 'Duplicate Work Item ID' in result['detail']
    assert source.read_bytes() == before


def test_submission_scope_reuses_canonical_record_projection(tmp_path):
    initialize(tmp_path)
    record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
           extra='Priority: 2\nWork Category: project delivery\nOwner: Preserved owner\n')
    commit_all(tmp_path)
    ordinary = item(tmp_path, 'source-item')
    focused = observe_submission_scope(tmp_path, ['source-item'])['items'][0]
    for key in ('item_id', 'path', 'revision', 'dispatch_revision', 'stored_state', 'acceptance',
                'delivery_satisfied', 'historical_delivery', 'owner', 'priority_rank', 'work_category',
                'dependencies', 'user_action', 'provider_blocker', 'execution_events'):
        assert focused[key] == ordinary[key], key
    assert 'eligible' not in focused  # A bounded action observation is not dispatch authority.


@pytest.mark.parametrize('change', ['head', 'source', 'series-member'])
def test_submission_revalidates_observations_before_journaling(tmp_path, monkeypatch, change):
    initialize(tmp_path)
    series = 'backlog/feature-backlog/example/index.md'
    source = record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
                    folder='feature-backlog/example', extra=f'Series: {series}\n')
    sibling = record(tmp_path, 'sibling-item', folder='feature-backlog/example', extra=f'Series: {series}\n')
    (tmp_path / series).write_text('# Series\n\n## Required Order\n1. [Source](source-item.md)\n2. [Sibling](sibling-item.md)\n')
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'accept_delivery', {})
    commit_action = project_module._commit_action
    original = source.read_bytes()

    def change_after_observation(*args, **kwargs):
        if change == 'head':
            (tmp_path / 'unrelated.txt').write_text('new commit')
            commit_all(tmp_path, 'concurrent change')
        else:
            selected = source if change == 'source' else sibling
            selected.write_bytes(selected.read_bytes() + b'\nConcurrent note\n')
        return commit_action(*args, **kwargs)

    monkeypatch.setattr(project_module, '_commit_action', change_after_observation)
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'rejected', result
    assert not list(project_module.recovery_transaction.delivery_action_directory(tmp_path).glob('*.json'))
    assert source.read_bytes() == original + (b'\nConcurrent note\n' if change == 'source' else b'')
    assert not (tmp_path / 'backlog/completed-backlog/features/source-item.md').exists()


def test_submission_rechecks_read_only_series_member_at_commit(tmp_path, monkeypatch):
    initialize(tmp_path)
    series = 'backlog/feature-backlog/example/index.md'
    source = record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
                    folder='feature-backlog/example', extra=f'Series: {series}\n')
    sibling = record(tmp_path, 'sibling-item', folder='feature-backlog/example', extra=f'Series: {series}\n')
    (tmp_path / series).write_text('# Series\n\n## Required Order\n1. [Source](source-item.md)\n2. [Sibling](sibling-item.md)\n')
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'accept_delivery', {})
    before = source.read_bytes()
    sibling_before = sibling.read_bytes()

    def edit_at_boundary(boundary):
        if boundary == 'index':
            sibling.write_bytes(sibling_before + b'\nConcurrent sibling edit\n')

    monkeypatch.setattr(project_module.recovery_transaction, 'delivery_action_checkpoint', edit_at_boundary)
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'rejected', result
    assert source.read_bytes() == before
    assert sibling.read_bytes() == sibling_before + b'\nConcurrent sibling edit\n'
    assert 'Delivery Action Receipt' not in source.read_text()


def test_submission_readback_refuses_unpublished_source_after_commit(tmp_path, monkeypatch):
    initialize(tmp_path)
    source = record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'request_changes', {'requested_changes': 'Refine.'})
    commit_action = project_module._commit_action

    def edit_after_commit(*args, **kwargs):
        commit_action(*args, **kwargs)
        source.write_text(source.read_text() + '\n## Later note\n\nUnpublished edit.\n')

    monkeypatch.setattr(project_module, '_commit_action', edit_after_commit)
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'unknown', result
    assert result['persisted'] is None
    assert 'Delivery Action Receipt' in git(tmp_path, 'show', f'HEAD:{source.relative_to(tmp_path)}').stdout


@pytest.mark.parametrize('alter_journal', [False, True])
def test_submission_commit_window_keeps_observation_evidence_until_verified(tmp_path, monkeypatch, alter_journal):
    import base64

    initialize(tmp_path)
    series = 'backlog/feature-backlog/example/index.md'
    source = record(tmp_path, 'source-item', status='Awaiting acceptance', acceptance_record=acceptance(),
                    folder='feature-backlog/example', extra=f'Series: {series}\n')
    sibling = record(tmp_path, 'sibling-item', folder='feature-backlog/example', extra=f'Series: {series}\n')
    (tmp_path / series).write_text('# Series\n\n## Required Order\n1. [Source](source-item.md)\n2. [Sibling](sibling-item.md)\n')
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, 'source-item'), 'accept_delivery', {})
    tx = project_module.recovery_transaction
    run = tx.git
    sibling_before = sibling.read_bytes()
    later = sibling_before + b'\nConcurrent sibling edit\n'

    def edit_inside_commit(repo, *args, **kwargs):
        result = run(repo, *args, **kwargs)
        if args[0] == 'commit':
            sibling.write_bytes(later)
        return result

    monkeypatch.setattr(tx, 'git', edit_inside_commit)
    result = apply_delivery_action(tmp_path, request)
    assert result['status'] == 'unknown', result
    assert result['persisted'] is None
    assert not source.exists()  # Publication happened; do not roll it back or claim rejection.
    marker = tx.delivery_action_marker(tmp_path, request['operation_id'])
    assert marker.exists()
    transaction = json.loads(marker.read_text())
    if alter_journal:
        # Matching current bytes alone cannot validate evidence from the committed parent.
        for observation in transaction['observations']:
            if observation[0] == sibling.relative_to(tmp_path).as_posix():
                observation[1] = base64.b64encode(later).decode('ascii')
        marker.write_text(json.dumps(transaction))
    replay = apply_delivery_action(tmp_path, request)
    assert replay['status'] == 'unknown', replay
    assert marker.exists()
    assert sibling.read_bytes() == later
    assert len(git(tmp_path, 'log', '--format=%s').stdout.splitlines()) == 2
    if not alter_journal:
        sibling.write_bytes(sibling_before)
        recovered = apply_delivery_action(tmp_path, request)
        assert recovered['status'] == 'already_applied', recovered
        assert not marker.exists()
        assert len(git(tmp_path, 'log', '--format=%s').stdout.splitlines()) == 2
@pytest.mark.parametrize("initial_status", ["rejected", "unknown"])
def test_saved_failure_converges_from_committed_receipt_without_replay(tmp_path, monkeypatch, initial_status):
    from codex_backlog.decisions import DeliveryActionBridge
    initialize(tmp_path)
    source = record(tmp_path, "delivered-item", status="Awaiting acceptance",
                    acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "delivered-item"), "request_changes",
                         {"requested_changes": "Clean up the selected accent."})
    bridge = DeliveryActionBridge(tmp_path, ["must-not-run"])
    job = request["decision_id"]
    folder = bridge.directory / job
    folder.mkdir(parents=True)
    saved_request = {key: value for key, value in request.items() if key != "decision_id"}
    request_bytes = json.dumps(saved_request).encode()
    (folder / "request.json").write_bytes(request_bytes)
    failed = {"job": job, **project_module._delivery_result(
        request, status=initial_status, persisted=False if initial_status == "rejected" else None,
        detail="Git commit exited 128.")}
    (folder / "result.json").write_text(json.dumps(failed))
    (folder / "output.jsonl").write_text("original failure evidence\n")
    assert bridge.result(job) == failed  # no receipt: no invented success
    applied = apply_delivery_action(tmp_path, request)
    assert applied["persisted"] is True
    source.write_text(source.read_text().replace("Status: Ready", "Status: Running", 1))
    git(tmp_path, "add", str(source.relative_to(tmp_path)))
    git(tmp_path, "commit", "-m", "resume assigned rework")
    head = git(tmp_path, "rev-parse", "HEAD").stdout
    source_bytes = source.read_bytes()
    def forbidden(*args, **kwargs):
        raise AssertionError("Readback must not publish or launch a runner")
    monkeypatch.setattr(project_module, "apply_delivery_action", forbidden)
    monkeypatch.setattr(project_module.recovery_transaction, "reconcile_delivery_action", forbidden)
    monkeypatch.setattr(bridge, "_run", forbidden)
    bridge.active.add(job)
    assert bridge.result(job) == failed
    bridge.active.remove(job)
    def interrupted_write(*args):
        raise OSError("interrupted write")
    with monkeypatch.context() as interruption:
        interruption.setattr(Path, "replace", interrupted_write)
        assert bridge.result(job) == failed
        assert json.loads((folder / "result.json").read_text()) == failed
    recovered = bridge.result(job)
    assert recovered["status"] == "already_applied"
    assert recovered["persisted"] is True and recovered["state"] == "Running"
    assert recovered["resolution"] == "changes_requested"
    assert recovered["operation_id"] == request["operation_id"]
    assert json.loads((folder / "result.json").read_text()) == recovered
    assert (folder / "request.json").read_bytes() == request_bytes
    assert (folder / "output.jsonl").read_text() == "original failure evidence\n"
    assert source.read_bytes() == source_bytes
    assert git(tmp_path, "rev-parse", "HEAD").stdout == head
    assert DeliveryActionBridge(tmp_path, ["must-not-run"]).result(job) == recovered


def test_delivery_readback_refuses_conflict_uncommitted_and_busy_lock(tmp_path):
    from codex_backlog.workspace import exclusive_lock
    initialize(tmp_path)
    source = record(tmp_path, "delivered-item", status="Awaiting acceptance",
                    acceptance_record=acceptance())
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "delivered-item"), "request_changes",
                         {"requested_changes": "Fix selected accent."})
    assert project_module.read_delivery_action(tmp_path, request) is None
    result = project_module._delivery_result(request, status="applied", persisted=True,
        resolution="changes_requested", state="Ready", revision_value="action:" + request["decision_id"],
        detail="Committed")
    source.write_text(source.read_text() + project_module._receipt_text(request, result))
    assert project_module.read_delivery_action(tmp_path, request) is None
    git(tmp_path, "checkout", "--", str(source.relative_to(tmp_path)))
    assert apply_delivery_action(tmp_path, request)["persisted"] is True
    conflicting = {**request, "decision": {"kind": "request_changes",
                   "payload": {"requested_changes": "Different content"}}}
    conflicting["decision_id"] = canonical_decision_id(conflicting)
    assert project_module.read_delivery_action(tmp_path, conflicting) is None
    with exclusive_lock(tmp_path / ".git" / "backlog-harness-provider.lock"):
        assert project_module.read_delivery_action(tmp_path, request) is None
    assert project_module.read_delivery_action(tmp_path, request)["persisted"] is True


def test_readback_lookup_pins_and_prefilters_committed_markdown(tmp_path, monkeypatch):
    initialize(tmp_path)
    source = record(tmp_path, "delivered-item", status="Awaiting acceptance",
                    acceptance_record=acceptance())
    record(tmp_path, "unrelated-item")
    commit_all(tmp_path)
    request = submission(tmp_path, item(tmp_path, "delivered-item"), "request_changes",
                         {"requested_changes": "Fix selected accent."})
    assert apply_delivery_action(tmp_path, request)["persisted"] is True
    pinned = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    source.write_text("uncommitted replacement")
    calls = []
    original_git = project_module.git
    def traced_git(repository, *args, **kwargs):
        calls.append(args)
        return original_git(repository, *args, **kwargs)
    monkeypatch.setattr(project_module, "git", traced_git)
    found = project_module._readback_action_receipts(tmp_path, request["operation_id"], pinned)
    assert len(found) == 1 and found[0][1]["request"] == request
    assert calls == [
        ("grep", "-z", "-l", "-F", "-e", request["operation_id"], pinned, "--", "backlog"),
        ("show", pinned + ":backlog/feature-backlog/delivered-item.md"),
    ]
    assert project_module._readback_action_receipts(tmp_path, "f" * 32, pinned) == []
    with pytest.raises(project_module.recovery_transaction.DeliveryActionOutcomeUnknown):
        project_module._readback_action_receipts(tmp_path, request["operation_id"], "missing-revision")
    source.write_text(original_git(tmp_path, "show", pinned + ":" + str(source.relative_to(tmp_path))).stdout)
    duplicate = source.with_name("duplicate.md")
    duplicate.write_bytes(source.read_bytes())
    commit_all(tmp_path, "duplicate receipt")
    duplicate_head = original_git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    assert len(project_module._readback_action_receipts(tmp_path, request["operation_id"], duplicate_head)) == 2
    assert project_module.read_delivery_action(tmp_path, request) is None


@pytest.mark.parametrize("kind", ["accept_delivery", "request_changes"])
def test_superseded_pending_cycle_stays_superseded_after_disposition(tmp_path, kind):
    initialize(tmp_path)
    earlier = acceptance("e" * 64)
    latest = {**acceptance(), "delivered_at": "2026-11-15T18:30:00+00:00"}
    record(tmp_path, "source-item", status="Awaiting acceptance", acceptance_record=latest,
           extra="\n## Delivery Acceptance\n\n```json\n" + json.dumps(earlier) + "\n```\n")
    commit_all(tmp_path)
    observed = item(tmp_path, "source-item")
    assert observed["acceptance"]["delivery_id"] == latest["delivery_id"]
    payload = {} if kind == "accept_delivery" else {"requested_changes": "Correct the total"}
    request = submission(tmp_path, observed, kind, payload)
    result = apply_delivery_action(tmp_path, request)
    assert result["status"] == "applied"
    saved = item(tmp_path, "source-item")
    assert saved["acceptance"]["delivery_id"] == latest["delivery_id"]
    assert saved["acceptance"]["decision"]["kind"] == kind
    assert earlier["delivery_id"] in (tmp_path / saved["path"]).read_text()
    assert apply_delivery_action(tmp_path, request)["status"] == "already_applied"
