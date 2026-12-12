"""Telemetry adversarial cases: missing evidence must never become free work."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest
from codex_backlog import analytics, file_provider_history

from codex_backlog.analytics import METRICS, collect_snapshot
from codex_backlog.effects import EffectLedger


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repository"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Telemetry test")
    git(repo, "config", "user.email", "telemetry@example.test")
    path = repo / "backlog/feature-backlog/item-one.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Item one\nWork Item ID: item-one\nProvider: file\nStatus: Ready\nType: Feature\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Ready")
    return repo


def execution(state, op="run/item-one/1/code", session="session-1", usages=None, role="code", receipt=True, config=None):
    ledger = EffectLedger(state / "effects.sqlite")
    if config is not None:
        ledger.perform(op.split("/")[0] + "/initialize", {"config": config}, lambda: {"config": config})
    ledger.begin(op, {"kind": "codex-exec", "role": role, "model": "test-model", "effort": "medium"})
    events = state / "executions" / hashlib.sha256(op.encode()).hexdigest() / "events.jsonl"
    events.parent.mkdir(parents=True)
    content = [{"type": "thread.started", "thread_id": session}]
    content += [{"type": "turn.completed", "turn_id": str(i), "usage": usage} for i, usage in enumerate(usages or [{}])]
    events.write_text("\n".join(json.dumps(event) for event in content))
    if receipt:
        ledger.complete(op, {"session_id": session, "started_unix": 100, "finished_unix": 200, "events_path": str(events)})
    return events


def codes(snapshot):
    return {issue["code"] for issue in snapshot["coverage"]["issues"]}


def test_reconciliation_decision_is_visible_in_dashboard_history(repo, tmp_path):
    state = tmp_path / 'state'
    ledger = EffectLedger(state / 'effects.sqlite')
    ledger.perform('run/item-one/recovery/continue-1',
                   {'action': 'resume_worker', 'decision_owner': 'Dev Backlog Coordinator'},
                   lambda: {'session_id': 'original', 'outcome': 'continued'})
    snapshot = collect_snapshot(repo, [state])
    assert snapshot['history']['reconciliation'][0]['decision']['action'] == 'resume_worker'
    assert snapshot['history']['reconciliation'][0]['outcome']['session_id'] == 'original'
    assert any(row['role'] == 'Coordinator resume_worker' and row['item_id'] == 'item-one'
               for row in snapshot['history']['executions'])


def test_dashboard_reports_temporary_claim_and_denied_retry_effects(repo, tmp_path):
    state = tmp_path / 'state'
    ledger = EffectLedger(state / 'effects.sqlite')
    prefix = 'run/item-one/'
    effects = (
        ('temporary-decision/correction', {'candidate_sha': 'candidate', 'claim_id': 'temporary'}, {'candidate_sha': 'candidate', 'claim_id': 'temporary'}),
        ('temporary-binding/correction', {'candidate_sha': 'candidate', 'claim_id': 'temporary'}, {'candidate_sha': 'candidate', 'claim_id': 'temporary'}),
        ('claim/temporary-correction', {'claim_id': 'temporary', 'files': ['a.py']}, {'outcome': 'SHARED_CHECKOUT_ACQUIRED', 'claim': {'claim_id': 'temporary'}}),
        ('temporary-decision/denied', {'candidate_sha': 'candidate', 'claim_id': 'denied'}, {'candidate_sha': 'candidate', 'claim_id': 'denied'}),
        ('claim/temporary-denied', {'claim_id': 'denied', 'files': ['a.py']}, {'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED', 'journal': {'event_id': 'temporary-wait'}}),
        ('claim/integration-paths', {'claim_id': 'integration'}, {'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED', 'journal': {'event_id': 'wait'}}),
        ('release/temporary', {'claim_id': 'temporary', 'disposition': 'done'}, {'outcome': 'RELEASED'}),
        ('claim/integration-paths/retry/decision', {'claim_id': 'integration', 'denied_event_id': 'wait'}, {'outcome': 'SHARED_CHECKOUT_ACQUIRED', 'claim': {'claim_id': 'integration'}}),
        ('release/integration', {'claim_id': 'integration'}, {'outcome': 'RELEASED'}),
    )
    for suffix, intent, receipt in effects:
        ledger.perform(prefix + suffix, intent, lambda receipt=receipt: receipt)
    snapshot = collect_snapshot(repo, [state])
    history = {row['op_id'].removeprefix(prefix): row for row in snapshot['history']['reconciliation']}
    assert set(history) == {suffix for suffix, _, _ in effects}
    assert history['temporary-decision/correction']['decision']['action'] == 'decide_temporary_scope'
    assert history['temporary-binding/correction']['decision']['action'] == 'bind_temporary_scope'
    assert history['claim/temporary-correction']['decision']['action'] == 'acquire_temporary_scope'
    assert history['temporary-decision/denied']['decision']['action'] == 'decide_temporary_scope'
    assert history['claim/temporary-denied']['outcome']['outcome'] == 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED'
    assert history['claim/integration-paths']['outcome']['outcome'] == 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED'
    assert history['claim/integration-paths/retry/decision']['decision']['action'] == 'retry_integration_claim'
    assert history['claim/integration-paths/retry/decision']['outcome']['outcome'] == 'SHARED_CHECKOUT_ACQUIRED'
    assert history['release/temporary']['outcome']['outcome'] == 'RELEASED'
    assert history['release/integration']['outcome']['outcome'] == 'RELEASED'
    assert all(row['status'] == 'completed' for row in history.values())


def test_resumed_session_without_turn_ids_keeps_usage_unknown(repo, tmp_path):
    state = tmp_path / 'state'
    for op in ('run/item-one/1/code', 'run/item-one/2/code/resume/one'):
        path = execution(state, op=op, usages=[{'input_tokens': 10, 'output_tokens': 5}])
        events = [json.loads(line) for line in path.read_text().splitlines()]
        events[1].pop('turn_id')
        path.write_text('\n'.join(json.dumps(event) for event in events))
    snapshot = collect_snapshot(repo, [state])
    assert snapshot['totals']['total_tokens'] is None
    assert 'ambiguous_resumed_turn_identity' in codes(snapshot)


def test_dashboard_projects_repeated_provider_stops_and_recovered_work_outcomes(repo, tmp_path):
    state = tmp_path / 'state'
    execution(state, usages=[{'input_tokens': 10, 'output_tokens': 5}])
    before = collect_snapshot(repo, [state])
    ledger = EffectLedger(state / 'effects.sqlite')
    prefix = 'run/item-one/'
    effects = (
        ('provider/blocked', 'stop_provider_item',
         {'old_revision': 'running-0', 'evidence': {'preventing_cause': 'Worker BLOCKED'}},
         {'state': 'Blocked', 'provider_revision': 'blocked-0'}),
        ('provider/resume-worker', 'resume_provider_item',
         {'old_revision': 'blocked-0', 'evidence': {'resumption_request': 'worker'}},
         {'state': 'Running', 'provider_revision': 'running-1'}),
        ('claim/resume-work-worker', 'acquire_recovery_work_claim',
         {'claim_id': 'work-1', 'work_item_id': 'item-one', 'activity': 'work'},
         {'outcome': 'SHARED_CHECKOUT_ACQUIRED', 'claim': {'claim_id': 'work-1'}}),
        ('claim/integration-paths', 'acquire_integration_claim', {'claim_id': 'integration'},
         {'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED', 'journal': {'event_id': 'wait-1'}}),
        ('provider/blocked-retry-integration-initial', 'stop_provider_item',
         {'old_revision': 'running-1', 'evidence': {'preventing_cause': 'Exact integration claim WAIT'}},
         {'state': 'Blocked', 'provider_revision': 'blocked-1'}),
        ('provider/resume-retry-1', 'resume_provider_item', {'old_revision': 'blocked-1'},
         {'state': 'Running', 'provider_revision': 'running-2'}),
        ('claim/resume-work-retry-1', 'acquire_recovery_work_claim', {'claim_id': 'work-2'},
         {'outcome': 'SHARED_CHECKOUT_ACQUIRED', 'claim': {'claim_id': 'work-2'}}),
        ('claim/integration-paths/retry/retry-1', 'retry_integration_claim',
         {'claim_id': 'integration', 'denied_event_id': 'wait-1'},
         {'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED', 'journal': {'event_id': 'wait-2'}}),
        ('provider/blocked-retry-retry-1', 'stop_provider_item', {'old_revision': 'running-2'},
         {'state': 'Blocked', 'provider_revision': 'blocked-2'}),
        ('claim/resume-work-denied', 'acquire_recovery_work_claim', {'claim_id': 'work-denied'},
         {'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED', 'journal': {'event_id': 'work-wait'}}),
        ('provider/resume-uncertain', 'resume_provider_item', {'old_revision': 'blocked-2'}, None),
        ('claim/resume-work-uncertain', 'acquire_recovery_work_claim', {'claim_id': 'work-unknown'}, None),
    )
    for suffix, _, intent, receipt in effects:
        ledger.begin(prefix + suffix, intent)
        if receipt is not None:
            ledger.complete(prefix + suffix, receipt)
    snapshot = collect_snapshot(repo, [state])
    history = {row['op_id']: row for row in snapshot['history']['reconciliation']}
    display = {row['op_id']: row for row in snapshot['history']['executions']}
    assert set(history) == {prefix + suffix for suffix, *_ in effects}
    for suffix, action, intent, receipt in effects:
        op = prefix + suffix
        row = history[op]
        assert row['decision'] == {**intent, 'action': action}
        assert row['outcome'] == receipt
        assert row['status'] == ('completed' if receipt is not None else 'unresolved')
        assert display[op]['status'] == (receipt.get('state') or receipt['outcome'] if receipt else 'unresolved')
        assert ledger.effect(op)['intent'] == intent
    assert snapshot['totals'] == before['totals']
    assert snapshot['coverage']['executions'] == before['coverage']['executions'] == 1
    assert snapshot['totals']['reasoning_output_tokens'] is None


def test_sums_every_turn_without_double_counting_subsets(repo, tmp_path):
    state = tmp_path / "state"
    execution(state, usages=[dict(zip(METRICS, [100, 80, 0, 40, 30])), dict(zip(METRICS, [50, 20, 10, 10, 5]))])
    snapshot = collect_snapshot(repo, [state])
    assert snapshot["totals"]["total_tokens"] == 200
    assert snapshot["totals"]["cached_input_tokens"] == 100
    assert snapshot["totals"]["reasoning_output_tokens"] == 35
    assert snapshot["executions"][0]["usage"]["input_tokens"] == 150
    assert snapshot["coverage"]["turns"] == 2
    assert snapshot["items"][0]["stored_state"] == "Ready"


def test_missing_and_partial_values_remain_unknown(repo, tmp_path):
    state = tmp_path / "state"
    events = execution(state, usages=[{"input_tokens": 10, "output_tokens": 0}, {"input_tokens": -9, "output_tokens": True}])
    snapshot = collect_snapshot(repo, [state])
    assert snapshot["totals"]["input_tokens"] == 10
    assert snapshot["totals"]["output_tokens"] == 0
    assert snapshot["totals"]["cached_input_tokens"] is None
    assert snapshot["coverage"]["metric_measured_turns"]["input_tokens"] == 1
    assert {"partial_usage", "invalid_usage"} <= codes(snapshot)
    events.unlink()
    snapshot = collect_snapshot(repo, [state])
    assert snapshot["totals"]["total_tokens"] is None
    assert snapshot["executions"][0]["started_unix"] == 100
    assert "missing_execution_events" in codes(snapshot)


def test_copied_ledgers_and_streams_count_once_and_are_not_written(repo, tmp_path):
    original, copied = tmp_path / "original", tmp_path / "copied"
    execution(original, usages=[dict.fromkeys(METRICS, 7)])
    shutil.copytree(original, copied)
    before = {p: p.read_bytes() for root in (original, copied) for p in root.rglob("*") if p.is_file()}
    snapshot = collect_snapshot(repo, [original, copied, original])
    assert len(snapshot["executions"]) == 1
    assert snapshot["totals"]["input_tokens"] == 7
    assert snapshot["coverage"]["duplicate_turns"] == 1
    assert all(p.read_bytes() == content for p, content in before.items())


def test_conflicting_duplicate_turn_never_selects_an_arbitrary_value(repo, tmp_path):
    original, copied = tmp_path / "original", tmp_path / "copied"
    execution(original, usages=[dict.fromkeys(METRICS, 7)])
    shutil.copytree(original, copied)
    path = next(copied.glob("executions/*/events.jsonl"))
    path.write_text(path.read_text().replace('"input_tokens": 7', '"input_tokens": 70'))
    snapshot = collect_snapshot(repo, [original, copied])
    assert snapshot["totals"]["input_tokens"] is None
    assert snapshot["totals"]["output_tokens"] == 7
    assert "conflicting_turn_usage" in codes(snapshot)


def test_duplicate_usage_with_disagreeing_attribution_is_overhead_unknown(repo, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    execution(a, usages=[dict.fromkeys(METRICS, 5)])
    execution(b, op="run/other-item/1/code", usages=[dict.fromkeys(METRICS, 5)])
    snapshot = collect_snapshot(repo, [a, b])
    assert snapshot["totals"]["input_tokens"] == 5
    assert snapshot["totals"]["by_scope"]["unattributed"]["input_tokens"] == 5
    assert "conflicting_turn_attribution" in codes(snapshot)


def test_escaped_ids_and_coordinator_are_distinct(repo, tmp_path):
    item_id = "coordinator/slash % value"
    execution(tmp_path / "a", op=f"{quote('run/1', safe='')}/{quote(item_id, safe='')}/2/code", usages=[{"input_tokens": 12}])
    execution(tmp_path / "b", op="run/coordinator/3/decision", role="coordinator", session="session-2", usages=[{"input_tokens": 3}])
    snapshot = collect_snapshot(repo, [tmp_path / "a", tmp_path / "b"])
    assert {row["item_id"] for row in snapshot["executions"]} == {item_id, None}
    assert snapshot["totals"]["by_scope"]["item"]["input_tokens"] == 12
    assert snapshot["totals"]["by_scope"]["harness"]["input_tokens"] == 3


def test_unresolved_and_malformed_logs_are_visible(repo, tmp_path):
    state = tmp_path / "state"
    events = execution(state, receipt=False, usages=[{"input_tokens": 12}])
    with events.open("a") as stream:
        stream.write('\n{broken\n{"type":"turn.failed"}')
    snapshot = collect_snapshot(repo, [state])
    assert snapshot["executions"][0]["status"] == "failed"
    assert "invalid_event" in codes(snapshot)
    assert snapshot["totals"]["input_tokens"] == 12


def test_collection_health_distinguishes_readable_and_unreadable_roots(repo, tmp_path):
    readable, unreadable = tmp_path / "readable", tmp_path / "unreadable"
    execution(readable, session="readable-session", usages=[{"input_tokens": 12, "output_tokens": 3}])
    unreadable.mkdir()
    (unreadable / "effects.sqlite").write_text("not a database")
    snapshot = collect_snapshot(repo, [readable, unreadable])
    sources = {source["result"]: source for source in snapshot["collection_sources"]}
    assert sources["success"]["record_count"] == 1
    assert sources["success"]["last_success"] == snapshot["generated_at"]
    assert sources["failed"]["record_count"] == 0
    assert sources["failed"]["last_success"] is None
    assert sources["failed"]["diagnostic_action"]
    assert snapshot["executions"][0]["source_id"] == sources["success"]["source_id"]
    assert sources["success"]["label"].endswith("readable")
    assert sources["failed"]["label"].endswith("unreadable")


def test_provider_dependency_diagnostics_remain_visible_without_hiding_other_items(repo, tmp_path):
    path = repo / "backlog/feature-backlog/item-one.md"
    path.write_text(path.read_text() + "\n## Dependencies\n\nunresolved prose\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Malformed dependency fixture")

    snapshot = collect_snapshot(repo, [tmp_path / "state"])

    assert [row["item_id"] for row in snapshot["items"]] == ["item-one"]
    issue = next(row for row in snapshot["coverage"]["issues"]
                 if row["code"] == "provider_dependency_malformed_dependency")
    assert issue["source"].endswith("backlog/feature-backlog/item-one.md")
    assert "malformed dependency" in issue["detail"].lower()


def test_missing_session_and_ordinal_identity_are_reported(repo, tmp_path):
    state = tmp_path / "state"
    path = state / "executions/orphan/events.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text('{"type":"turn.completed","usage":{"input_tokens":4}}')
    snapshot = collect_snapshot(repo, [state])
    assert {"missing_session", "ordinal_turn_identity", "missing_ledger", "unattributed_execution"} <= codes(snapshot)
    assert snapshot["executions"][0]["session_id"] is None
    assert snapshot["totals"]["by_scope"]["unattributed"]["input_tokens"] == 4


def test_history_keeps_committed_status_and_current_provider_authority(repo):
    path = repo / "backlog/feature-backlog/item-one.md"
    path.write_text(path.read_text().replace("Ready", "Waiting"))
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Waiting")
    path.write_text(path.read_text().replace("Waiting", "Blocked"))
    snapshot = collect_snapshot(repo, [])
    assert snapshot["items"][0]["stored_state"] == "Blocked"
    assert [e["status"] for e in snapshot["history"]["provider"]] == ["Waiting", "Ready"]
    assert snapshot["history"]["head"] == git(repo, "rev-parse", "HEAD")
    assert snapshot["history"]["truncated"] is False


def test_history_reason_uses_committed_blocker_not_dirty_worktree(repo):
    path = repo / "backlog/feature-backlog/item-one.md"
    path.write_text(path.read_text().replace("Ready", "Blocked") +
                    "\n## Blocked Evidence\nConcrete Blocker: Review failed\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Record verification failure")
    commit = git(repo, "rev-parse", "HEAD")
    path.write_text(path.read_text().replace("Review failed", "Uncommitted cause"))
    history = collect_snapshot(repo, [])["history"]["provider"]
    assert history[0]["commit"] == commit
    assert history[0]["reason"] == "Review failed"
    assert history[1]["reason"] == "Ready"


def test_history_bounds_are_explicit(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    path = repo / "backlog/feature-backlog/item-one.md"
    path.write_text(path.read_text().replace("Ready", "Running"))
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Running")
    monkeypatch.setattr(file_provider_history, "HISTORY_LIMIT", 1)
    snapshot = collect_snapshot(repo, [])
    assert snapshot["history"]["truncated"] is True
    assert len(snapshot["history"]["provider"]) == 1
    assert "history_truncated" in codes(snapshot)


def test_actual_cli_fixture_usage_is_separate_from_current_repository(repo, tmp_path):
    execution(tmp_path / "fixture", config={"mode": "fixture", "source_repo": str(tmp_path / "synthetic")}, usages=[{"input_tokens": 8}])
    execution(tmp_path / "live", session="session-2", config={"mode": "live", "source_repo": str(repo)}, usages=[{"input_tokens": 2}])
    snapshot = collect_snapshot(repo, [tmp_path / "fixture", tmp_path / "live"])
    assert snapshot["totals"]["by_evidence_kind"]["fixture"]["input_tokens"] == 8
    assert snapshot["totals"]["by_repository_relation"]["current"]["input_tokens"] == 2
    assert snapshot["totals"]["by_repository_relation"]["other"]["input_tokens"] == 8


def test_efficiency_and_improvement_work_are_harness_overhead(repo, tmp_path):
    execution(tmp_path / "analyst", op="efficiency/abc/analysis", role="efficiency_analyst", usages=[{"input_tokens": 4}])
    execution(tmp_path / "draft", op="efficiency-improvement-abc/improvement-abc/1/code", session="s2", usages=[{"input_tokens": 6}])
    snapshot = collect_snapshot(repo, [tmp_path / "analyst", tmp_path / "draft"])
    assert snapshot["totals"]["by_scope"]["harness"]["input_tokens"] == 10
    assert all(row["item_id"] is None for row in snapshot["executions"])


def test_parse_usage_helper_is_diagnostic_and_deduplicates_explicit_ids(tmp_path):
    from codex_backlog.analytics import parse_usage
    path = tmp_path / "events.jsonl"
    assert parse_usage(path)["usage"]["input_tokens"] is None
    event = {"type": "turn.completed", "turn_id": "one", "usage": dict.fromkeys(METRICS, 3)}
    path.write_text('\n'.join(json.dumps(e) for e in [{"type": "thread.started", "thread_id": "s"}, event, event]))
    result = parse_usage(path)
    assert result["usage"]["input_tokens"] == 3
    assert result["usage"]["total_tokens"] == 6
    assert len(result["turns"]) == 1


def test_history_cache_avoids_blob_reread_but_provider_is_fresh(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    file_provider_history._HISTORY_CACHE.clear()
    calls, original = [], file_provider_history.subprocess.run
    def observe(argv, **kwargs):
        calls.append(argv)
        if "cat-file" in argv:
            assert "input" not in kwargs  # Prevent the macOS pipe-write deadlock.
            assert kwargs["stdin"].readable()
            assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        return original(argv, **kwargs)
    monkeypatch.setattr(file_provider_history.subprocess, "run", observe)
    first = collect_snapshot(repo, [])
    path = repo / "backlog/feature-backlog/item-one.md"
    path.write_text(path.read_text().replace("Ready", "Blocked"))
    second = collect_snapshot(repo, [])
    assert sum("cat-file" in argv for argv in calls) == 1
    assert first["history"] == second["history"]
    assert second["items"][0]["stored_state"] == "Blocked"


def test_receipt_cannot_redirect_analytics_to_unrelated_files(repo, tmp_path):
    state = tmp_path / "state"
    events = execution(state, usages=[{"input_tokens": 8}])
    outside = tmp_path / "outside.jsonl"
    outside.write_text(events.read_text())
    events.unlink()
    events.symlink_to(outside)
    snapshot = collect_snapshot(repo, [state])
    assert snapshot["totals"]["input_tokens"] is None
    assert "unsafe_events_path" in codes(snapshot)
    assert snapshot["collection_sources"][0]["result"] == "failed"


def test_missing_ledger_backed_event_keeps_individual_partial_history(repo, tmp_path, monkeypatch):
    state = tmp_path / "state"
    missing_op = "run/item-one/1/code"
    missing = execution(state, op=missing_op, usages=[{"input_tokens": 8}])
    execution(state, op="run/item-one/2/code", session="session-2", usages=[{"input_tokens": 16}])
    notices = []
    monkeypatch.setattr(analytics, "report_failure", lambda *args: notices.append(args))
    assert collect_snapshot(repo, [state])["collection_sources"][0]["result"] == "success"

    missing.unlink()
    snapshot = collect_snapshot(repo, [state])
    source = snapshot["collection_sources"][0]
    assert source["result"] == "partial" and source["last_success"] == source["last_attempt"]
    assert snapshot["totals"]["input_tokens"] == 16
    absent = next(row for row in snapshot["executions"] if row["op_id"] == missing_op)
    assert absent["turns"] == [] and absent["usage"]["input_tokens"] is None
    assert any(issue["code"] == "missing_execution_events" and issue["source"] == str(missing)
               for issue in absent["coverage_issues"])
    assert not notices


@pytest.mark.parametrize("fault", ["permission", "symlink-parent", "nonregular", "disappears-before-open"])
def test_unreadable_ledger_backed_event_fails_source(repo, tmp_path, monkeypatch, fault):
    state = tmp_path / "state"
    events = execution(state, usages=[{"input_tokens": 8}])
    if fault in {"permission", "disappears-before-open"}:
        real_open = Path.open
        error = PermissionError if fault == "permission" else FileNotFoundError

        def deny(path, *args, **kwargs):
            if path == events:
                raise error("Event log could not be opened")
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", deny)
    elif fault == "symlink-parent":
        events.unlink()
        events.parent.rmdir()
        events.parent.symlink_to(state / "missing-target", target_is_directory=True)
    else:
        events.unlink()
        events.mkdir()

    snapshot = collect_snapshot(repo, [state])
    assert snapshot["collection_sources"][0]["result"] == "failed"
    assert "missing_execution_events" not in codes(snapshot)
    assert snapshot["totals"]["input_tokens"] is None


def test_history_anchor_uses_committed_rows_even_with_dirty_additions(repo):
    from codex_backlog.analytics import _history
    path = repo / 'backlog/feature-backlog/item-one.md'
    path.write_text(path.read_text().replace('Ready', 'Completed'))
    (path.parent / 'item-two.md').write_text(path.read_text().replace('item-one', 'item-two'))
    history = _history(repo, [])
    assert history['anchor']['items'] == [{'item_id': 'item-one', 'status': 'Ready'}]
    assert history['anchor']['head'] == history['head']
    assert history['atomic'] is True
    assert history['complete'] is True


def test_history_file_limit_never_splits_same_commit(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    path = repo / 'backlog/feature-backlog/item-one.md'
    path.write_text(path.read_text().replace('Ready', 'Running'))
    (path.parent / 'item-two.md').write_text(path.read_text().replace('item-one', 'item-two'))
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Two atomic rows')
    monkeypatch.setattr(file_provider_history, 'HISTORY_FILE_LIMIT', 1)
    history = analytics._history(repo, [])
    assert history['provider'] == []
    assert history['truncated'] is True
    assert history['complete'] is False
    assert history['coverage_start_unix'] is None
    assert len(history['anchor']['items']) == 2


def test_history_bad_anchor_retains_unknown_and_marks_incomplete(repo):
    from codex_backlog.analytics import _history
    path = repo / 'backlog/feature-backlog/item-one.md'
    path.write_text(path.read_text().replace('Status: Ready', 'Status: Nonsense'))
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Malformed lifecycle')
    issues = []
    history = _history(repo, issues)
    assert history['anchor']['items'] == [{'item_id': 'item-one', 'status': None}]
    assert history['anchor']['complete'] is False
    assert history['complete'] is False
    assert history['coverage_start_unix'] is None
    assert 'invalid_history_anchor' in {row['code'] for row in issues}


def test_history_cache_checks_head_again_after_cached_read(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    analytics._history(repo, [])
    original = file_provider_history.subprocess.run
    reads = 0

    def change_after_first_head(argv, **kwargs):
        nonlocal reads
        result = original(argv, **kwargs)
        if argv[-2:] == ['rev-parse', 'HEAD']:
            reads += 1
            if reads == 2:
                result.stdout = b'f' * 40 + b'\n'
        return result

    monkeypatch.setattr(file_provider_history.subprocess, 'run', change_after_first_head)
    issues = []
    history = analytics._history(repo, issues)
    assert history['atomic'] is False
    assert history['complete'] is False
    assert 'history_head_changed' in {row['code'] for row in issues}


def test_history_missing_blob_never_claims_complete(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    file_provider_history._HISTORY_CACHE.clear()
    original = file_provider_history.subprocess.run

    def missing_anchor(argv, **kwargs):
        if 'cat-file' in argv:
            queries = kwargs['stdin'].read().splitlines()
            kwargs['stdin'].seek(0)
            result = original(argv, **kwargs)
            result.stdout = b''.join(query + b' missing\n' for query in queries)
            return result
        return original(argv, **kwargs)

    monkeypatch.setattr(file_provider_history.subprocess, 'run', missing_anchor)
    issues = []
    history = analytics._history(repo, issues)
    assert history['complete'] is False
    assert history['anchor']['complete'] is False
    assert history['coverage_start_unix'] is None
    assert 'missing_history_blob' in {row['code'] for row in issues}


def test_history_legacy_archive_debt_matches_provider_identity_domain(repo):
    from codex_backlog.analytics import _history
    for folder in ('completed-backlog', 'failed-backlog'):
        path = repo / 'backlog' / folder / 'legacy-note.md'
        path.parent.mkdir(parents=True)
        path.write_text('# Legacy record\nStatus: Completed\n')
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Legacy archive debt')
    issues = []
    history = _history(repo, issues)
    assert history['anchor']['complete'] is True
    assert history['complete'] is True
    assert history['anchor']['items'] == [{'item_id': 'item-one', 'status': 'Ready'}]
    assert {row['item_id'] for row in history['provider']} == {'item-one'}
    assert 'historical_archive_debt' in {row['code'] for row in issues}


def test_history_identified_archive_with_bad_status_still_unknown(repo):
    from codex_backlog.analytics import _history
    source = repo / 'backlog/feature-backlog/item-one.md'
    destination = repo / 'backlog/completed-backlog/item-one.md'
    destination.parent.mkdir(parents=True)
    destination.write_text(source.read_text().replace('Status: Ready', 'Status: Invalid'))
    source.unlink()
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Malformed identified archive')
    history = _history(repo, [])
    assert history['anchor']['complete'] is False
    assert history['anchor']['items'] == [{'item_id': 'item-one', 'status': None}]


def test_history_truncated_modification_includes_committed_predecessor(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    path = repo / 'backlog/feature-backlog/item-one.md'
    path.write_text(path.read_text().replace('Ready', 'Running'))
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Running')
    monkeypatch.setattr(file_provider_history, 'HISTORY_LIMIT', 1)
    history = analytics._history(repo, [])
    assert history['truncated'] is True
    assert len(history['provider']) == 1
    row = history['provider'][0]
    assert row['status'] == 'Running'
    assert row['previous_known'] is True
    assert row['previous_status'] == 'Ready'


def test_history_archive_move_preserves_parent_status_on_deletion(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    path = repo / 'backlog/feature-backlog/item-one.md'
    destination = repo / 'backlog/completed-backlog/item-one.md'
    destination.parent.mkdir()
    destination.write_text(path.read_text().replace('Ready', 'Completed'))
    path.unlink()
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Archive completed item')
    monkeypatch.setattr(file_provider_history, 'HISTORY_LIMIT', 1)
    rows = analytics._history(repo, [])['provider']
    assert len(rows) == 2
    assert {row['commit'] for row in rows} == {git(repo, 'rev-parse', 'HEAD')}
    deletion = next(row for row in rows if row['change'] == 'D')
    addition = next(row for row in rows if row['change'] == 'A')
    assert deletion['previous_known'] is True
    assert deletion['previous_status'] == 'Ready'
    assert addition['previous_known'] is True
    assert addition['previous_status'] is None


def test_history_missing_parent_blob_is_local_unknown(repo, monkeypatch):
    import codex_backlog.analytics as analytics
    path = repo / 'backlog/feature-backlog/item-one.md'
    path.write_text(path.read_text().replace('Ready', 'Running'))
    git(repo, 'add', '.')
    git(repo, 'commit', '-m', 'Running')
    original = file_provider_history.subprocess.run

    def missing_parent(argv, **kwargs):
        if 'cat-file' in argv:
            requests = kwargs['stdin']
            queries = requests.read().decode().splitlines()
            requests.seek(0)
            requests.truncate()
            requests.write(('\n'.join('f' * 40 + ':absent' if '^:' in query else query for query in queries) + '\n').encode())
            requests.seek(0)
        return original(argv, **kwargs)

    monkeypatch.setattr(file_provider_history.subprocess, 'run', missing_parent)
    issues = []
    history = analytics._history(repo, issues)
    modified = next(row for row in history['provider'] if row['change'] == 'M')
    assert modified['previous_known'] is False
    assert modified['previous_status'] is None
    assert history['anchor']['complete'] is True
    assert 'history_predecessor_unknown' in {row['code'] for row in issues}
