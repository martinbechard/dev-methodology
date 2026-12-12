"""Real append, replacement, HTTP disclosure, and native watcher boundaries."""
import json
import threading
import time

from codex_backlog.live_monitor import LiveMonitor, ActivityChanges
from test_dashboard import running, request


def log(tmp_path):
    root = tmp_path / '.agent-ops/agentic-harness-test'
    run = root / 'run'
    run.mkdir(parents=True)
    (root / 'deployment.json').write_text('{}')
    path = run / 'activities.jsonl'
    path.touch()
    return path


def append(path, event, **fields):
    with path.open('a') as stream:
        stream.write(json.dumps({'run': 'one', 'timeUnixNano': str(time.time_ns()), 'event': event, **fields}) + '\n')


def test_current_access_invocation_identifies_ready_preparation(tmp_path):
    from codex_backlog.status_watchdog import temporary

    path = log(tmp_path)
    invocation = "a" * 32
    folder = path.parent / invocation
    folder.mkdir()
    (folder / "request.json").write_text(json.dumps(dict(role="access", action="ready", target_item="example")))
    append(path, "heartbeat", interval_seconds=10,
           active_invocations=[dict(invocation=invocation, role="access", item="example")])
    monitor = LiveMonitor(tmp_path, state_dir=path.parent, current_only=True)
    item = dict(item_id="example", revision="r", effective_state="Starting")
    assert temporary(item, monitor.snapshot(), {}, time.time()) is None
    append(path, "heartbeat", interval_seconds=10, active_invocations=[])
    assert temporary(item, monitor.snapshot(), {}, time.time()) == "Starting"


def test_partial_append_no_duplicates_and_fragmented_sdk_message(tmp_path):
    path = log(tmp_path)
    invocation = 'a' * 32
    folder = path.parent / invocation
    folder.mkdir()
    (folder / 'request.json').write_text(json.dumps({'role': 'development', 'item': {'id': 'TASK-1'}}))
    append(path, 'started')
    append(path, 'agent_started', invocation=invocation, role='development')
    monitor = LiveMonitor(tmp_path)
    first = monitor.snapshot()
    assert first['agents'][0]['item'] == 'TASK-1'
    message = json.dumps({'method': 'item/completed', 'payload': {'item': {'type': 'agentMessage', 'text': 'Checking delivery'}}}) + '\n'
    append(path, 'agent_output', invocation=invocation, text=message[:30])
    assert len(monitor.snapshot()['events']) == 1
    append(path, 'agent_output', invocation=invocation, text=message[30:])
    assert monitor.snapshot()['events'][0]['text'] == 'Checking delivery'
    count = len(monitor.snapshot()['events'])
    with path.open('a') as stream:
        stream.write('{"run":"one","event":"exiting"')
    assert len(monitor.snapshot()['events']) == count
    with path.open('a') as stream:
        stream.write('}\n')
    result = monitor.snapshot()
    assert result['status'] == 'Stopped'
    assert result['agents'] == []
    assert len(result['events']) == count + 1
    assert monitor.snapshot() == result


def test_replacement_and_malformed_records(tmp_path):
    path = log(tmp_path)
    append(path, 'started')
    monitor = LiveMonitor(tmp_path)
    monitor.snapshot()
    replacement = path.with_suffix('.new')
    replacement.write_text('broken\n' + json.dumps({'run': 'two', 'event': 'paused'}) + '\n')
    replacement.replace(path)
    value = monitor.snapshot()
    assert value['run'] == 'two'
    assert value['status'] == 'Paused'
    assert value['skipped'] == 1
    assert value['stale']


def test_same_file_new_run_does_not_keep_old_agents(tmp_path):
    path = log(tmp_path)
    append(path, 'agent_started', invocation='b'*32, role='development')
    monitor = LiveMonitor(tmp_path)
    monitor.snapshot()
    append(path, 'started', run='two')
    assert monitor.snapshot()['agents'] == []
    assert len(monitor.snapshot()['events']) == 1


def test_live_http_does_not_publish_raw_tools_or_secrets(tmp_path):
    path = log(tmp_path)
    invocation = 'c' * 32
    append(path, 'agent_started', invocation=invocation, role='development')
    for kind, text in [('agentMessage', 'Reviewing /Users/private/file token=SECRET'), ('commandExecution', 'PRIVATE TOOL OUTPUT')]:
        append(path, 'agent_output', invocation=invocation, text=json.dumps({'method':'item/completed', 'payload':{'item':{'type':kind,'text':text}}})+'\n')
    with running(tmp_path) as port:
        code, _, body = request(port, '/api/live')
        assert code == 200
        assert b'Reviewing' in body
        assert b'SECRET' not in body and b'/Users/private' not in body
        assert b'PRIVATE TOOL OUTPUT' not in body
        assert request(port, '/api/live', method='POST')[0] == 405
        assert request(port, '/api/live?path=/etc/passwd')[0] == 404
        assert request(port, '/live-monitor.js')[0] == 200
        assert request(port, '/api/live', headers={'Host':'evil.example'})[0] == 403


def test_native_notification_wakes_after_real_append(tmp_path):
    path = log(tmp_path)
    changes = ActivityChanges(tmp_path)
    changes.start()
    try:
        deadline = time.monotonic() + 5
        # Append until native watcher is established; no file polling in production.
        while changes.revision == 0 and time.monotonic() < deadline:
            append(path, 'started')
            with changes.condition:
                changes.condition.wait(timeout=.1)
        assert changes.revision > 0
        old = changes.revision
        time.sleep(.2)
        old = changes.revision
        append(path, 'paused')
        with changes.condition:
            changes.condition.wait_for(lambda: changes.revision > old, timeout=3)
        assert changes.revision > old
        assert not changes.error
    finally:
        changes.close()
    assert not changes.thread.is_alive()


def test_missing_and_symlinked_log(tmp_path):
    assert not LiveMonitor(tmp_path).snapshot()['available']
    path = log(tmp_path)
    path.unlink()
    path.symlink_to('/etc/passwd')
    assert not LiveMonitor(tmp_path).snapshot()['available']


def test_heartbeat_timeout_exit_and_shutdown(tmp_path):
    path = log(tmp_path)
    invocation = 'd' * 32
    append(path, 'heartbeat', monitoring_status='active', interval_seconds=10,
           active_invocations=[{'invocation':invocation,'role':'development','item':'TASK-2'}])
    monitor = LiveMonitor(tmp_path)
    value = monitor.snapshot()
    assert value['heartbeat'] and value['heartbeat_interval'] == 10
    assert value['agents'][0]['item'] == 'TASK-2'
    append(path, 'development_timeout', invocation=invocation, role='development', item='TASK-2')
    append(path, 'agent_exited', invocation=invocation, exit_code=-9, stop_requested=True)
    append(path, 'agent_result', invocation=invocation, result_state='missing')
    value = monitor.snapshot()
    assert not value['agents']
    assert any('timed out' in e['text'] for e in value['events'])
    assert not any('exited with code' in e['text'] for e in value['events'])
    append(path, 'shutdown_completed', reason='cancelled')
    assert monitor.snapshot()['status'] == 'Stopped'


def test_heartbeat_projects_one_consistent_work_item_mode(tmp_path):
    path = log(tmp_path)
    invocation = 'e' * 32
    request_id = '12345678-1234-4123-8123-123456789abc'
    append(path, 'heartbeat', monitoring_status='active', interval_seconds=10,
           active_invocations=[{'invocation': invocation, 'role': 'development', 'item': 'TASK-2'}],
           scheduling_revision=3, scheduling_request_id=request_id, scheduling_mode='solo',
           selected_capacity=1, effective_capacity=1, active_item_count=1,
           scheduling_transition='applied')
    value = LiveMonitor(tmp_path).snapshot()
    assert {key: value[key] for key in ('scheduling_revision', 'scheduling_request_id', 'scheduling_mode',
            'selected_capacity', 'effective_capacity', 'active_item_count', 'scheduling_transition')} == {
        'scheduling_revision': 3, 'scheduling_request_id': request_id, 'scheduling_mode': 'solo',
        'selected_capacity': 1, 'effective_capacity': 1, 'active_item_count': 1,
        'scheduling_transition': 'applied'}
    append(path, 'heartbeat', monitoring_status='active', interval_seconds=10,
           active_invocations=[], scheduling_revision=4, scheduling_request_id=request_id,
           scheduling_mode='parallel', selected_capacity=2, effective_capacity=2,
           active_item_count=1, scheduling_transition='draining')
    value = LiveMonitor(tmp_path).snapshot()
    assert 'scheduling_mode' not in value  # inconsistent active count/transition is never projected


def test_explicit_state_directory_does_not_follow_a_newer_unrelated_harness(tmp_path):
    selected = log(tmp_path)
    append(selected, 'heartbeat', monitoring_status='idle', interval_seconds=10,
           active_invocations=[], scheduling_revision=0, scheduling_request_id=None,
           scheduling_mode='solo', selected_capacity=1, effective_capacity=1,
           active_item_count=0, scheduling_transition='applied')
    other_root = tmp_path / '.agent-ops/agentic-harness-other'
    other = other_root / 'run/activities.jsonl'
    other.parent.mkdir(parents=True)
    (other_root / 'deployment.json').write_text('{}')
    append(other, 'heartbeat', run='other', monitoring_status='idle', interval_seconds=10,
           active_invocations=[], scheduling_revision=5, scheduling_request_id=None,
           scheduling_mode='parallel', selected_capacity=4, effective_capacity=4,
           active_item_count=0, scheduling_transition='applied')
    value = LiveMonitor(tmp_path, selected.parent).snapshot()
    assert value['run'] == 'one'
    assert value['scheduling_revision'] == 0
    assert value['selected_capacity'] == 1


def test_sse_pushes_append_and_reconnects_with_latest_state(tmp_path):
    import http.client
    path = log(tmp_path)
    append(path, 'started')
    with running(tmp_path) as port:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        connection.request('GET', '/api/live/events')
        response = connection.getresponse()
        assert response.status == 200
        def receive():
            while True:
                line = response.readline()
                assert line
                if line.startswith(b'data: '):
                    return json.loads(line[6:])
        assert receive()['status'] == 'Started'
        append(path, 'paused')
        assert receive()['status'] == 'Paused'
        connection.close()
        # Reconnect snapshot is current without a new log write.
        second = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        second.request('GET', '/api/live/events')
        replay = second.getresponse()
        assert json.loads(replay.readline()[6:])['status'] == 'Paused'
        second.close()


def test_active_harness_does_not_call_retired_scheduler(tmp_path):
    from codex_backlog.dashboard import create_dashboard_server
    from test_dashboard import evidence
    path = log(tmp_path)
    append(path, 'heartbeat', interval_seconds=10, monitoring_status='paused', active_invocations=[])
    def retired():
        raise AssertionError('Retired scheduler must not run for standalone harness')
    server = create_dashboard_server(tmp_path, [], tmp_path/'analytics', port=0,
                                     collector=evidence, scheduling=retired)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        code, headers, body = request(server.server_address[1], '/api/snapshot')
        assert code == 200
        value = json.loads(body)
        assert value['runtime']['status'] == 'Paused'
        assert value['transparency']['queue'] == {'producer': 'agentic-harness'}
        assert 'Coordinator decision does not match' not in body.decode()
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def test_partial_last_event_does_not_spin_snapshot_collection(tmp_path):
    path = log(tmp_path)
    append(path, 'started')
    with path.open('a') as stream:
        stream.write('{"event":')
    assert LiveMonitor(tmp_path).snapshot()['catching_up'] is False
    with running(tmp_path) as port:
        assert request(port)[0] == 200


def test_finished_invocation_keeps_outcome_until_provider_publication(tmp_path):
    path = log(tmp_path)
    append(path, 'outcome', item='TASK-1', status='user_action_required')
    value = LiveMonitor(tmp_path).snapshot()
    assert value['outcomes']['TASK-1']['status'] == 'user_action_required'
    assert value['outcomes']['TASK-1']['time'] > 0


def test_pending_worker_question_is_bound_to_local_assignment(tmp_path):
    path = log(tmp_path)
    invocation = 'b'*32
    folder = path.parent/invocation
    folder.mkdir()
    worktree = tmp_path/'.worktrees/assigned'
    record = worktree/'backlog/user-action-required/example.md'
    record.parent.mkdir(parents=True)
    record.write_text('Status: User Action Required\nWork Item ID: example\n\n## Pending User Question\n\nWhich option should govern?\n')
    request_path = folder/'request.json'
    request_path.write_text(json.dumps({'item':{'id':'example','worktree':str(worktree)}}))
    monitor = LiveMonitor(tmp_path)
    assert monitor._worker_question(path.parent, invocation, 'example')['question'] == 'Which option should govern?'
    assert monitor._worker_question(path.parent, invocation, 'other') is None
    request_path.write_text(json.dumps({'item':{'id':'example','worktree':str(tmp_path.parent)}}))
    assert monitor._worker_question(path.parent, invocation, 'example') is None


def test_running_history_uses_heartbeats_and_breaks_across_gaps(tmp_path):
    path = log(tmp_path)
    invocation = 'c'*32
    rows = [
        {'event':'heartbeat','timeUnixNano':str(1000*10**9),'interval_seconds':10,'active_invocations':[]},
        {'event':'heartbeat','timeUnixNano':str(1010*10**9),'interval_seconds':10,'active_invocations':[{'invocation':invocation,'role':'development','item':'example'}]},
        {'event':'heartbeat','timeUnixNano':str(1100*10**9),'interval_seconds':10,'active_invocations':[{'invocation':invocation,'role':'development','item':'example'}]},
        {'event':'shutdown_completed','timeUnixNano':str(1110*10**9),'reason':'completed'},
    ]
    path.write_text(''.join(json.dumps({'run':'one',**row})+'\n' for row in rows))
    assert [point['count'] for point in LiveMonitor(tmp_path).snapshot()['running_history']] == [0,1,None,1,0]


def test_decision_command_does_not_replace_dispatcher_health(tmp_path):
    path = log(tmp_path)
    append(path, 'started')
    append(path, 'heartbeat', interval_seconds=10, active_invocations=[{'invocation':'a'*32,'role':'development','item':'task'}])
    monitor = LiveMonitor(tmp_path)
    before = monitor.snapshot()
    append(path, 'agent_started', run='decision', invocation='d'*32, role='access')
    append(path, 'decision_result', run='decision', status='applied')
    after = monitor.snapshot()
    assert after['run'] == before['run']
    assert after['heartbeat'] == before['heartbeat']
    assert after['agents'] == before['agents']
    assert after['running_history'] == before['running_history']


def control_heartbeat(path, **changes):
    fields = dict(interval_seconds=10, active_invocations=[], scheduling_revision=0,
                  scheduling_request_id=None, scheduling_mode='solo', selected_capacity=1,
                  effective_capacity=1, active_item_count=0, scheduling_transition='applied')
    fields.update(changes)
    append(path, 'heartbeat', **fields)


def test_control_bootstrap_reads_recent_heartbeat_without_history_replay(tmp_path):
    path = log(tmp_path)
    append(path, 'started', run='old')
    append(path, 'agent_output', run='old', text='x' * 9_000_000)
    # Foreign decision commands can precede the first complete heartbeat in the suffix.
    append(path, 'agent_started', run='decision', invocation='d' * 32)
    control_heartbeat(path)
    monitor = LiveMonitor(tmp_path, path.parent, current_only=True)
    value = monitor.snapshot()
    assert value['run'] == 'one'
    assert value['selected_capacity'] == 1
    assert value['heartbeat'] is not None
    assert not value['catching_up']
    assert monitor.offset == path.stat().st_size
    assert value['skipped'] == 0


def test_control_bootstrap_retains_partial_trailing_row_and_new_run_boundary(tmp_path):
    path = log(tmp_path)
    append(path, 'agent_output', text='x' * 9_000_000)
    control_heartbeat(path)
    partial = json.dumps({'run': 'two', 'event': 'started', 'timeUnixNano': str(time.time_ns())})
    with path.open('a') as stream:
        stream.write(partial)
    monitor = LiveMonitor(tmp_path, path.parent, current_only=True)
    assert monitor.snapshot()['heartbeat'] is not None
    assert monitor.offset == path.stat().st_size - len(partial)
    with path.open('a') as stream:
        stream.write('\n')
    value = monitor.snapshot()
    assert value['run'] == 'two'
    assert value['heartbeat'] is None
    assert 'selected_capacity' not in value
    control_heartbeat(path, run='two')
    assert monitor.snapshot()['selected_capacity'] == 1
    append(path, 'shutdown_completed', run='two')
    assert monitor.snapshot()['status'] == 'Stopped'


def test_control_bootstrap_without_heartbeat_never_invents_authority(tmp_path):
    path = log(tmp_path)
    append(path, 'agent_output', text='x' * 9_000_000)
    append(path, 'decision_result', run='decision', status='applied')
    monitor = LiveMonitor(tmp_path, path.parent, current_only=True)
    value = monitor.snapshot()
    assert value['run'] is None
    assert value['heartbeat'] is None
    assert 'selected_capacity' not in value
    control_heartbeat(path)
    assert monitor.snapshot()['selected_capacity'] == 1
    # A later burst exceeding the read window must not retain skipped old authority.
    append(path, 'agent_output', text='x' * 9_000_000)
    assert monitor.snapshot()['heartbeat'] is None
    control_heartbeat(path)
    assert monitor.snapshot()['selected_capacity'] == 1
    path.write_text('')
    assert monitor.snapshot()['heartbeat'] is None
    control_heartbeat(path, run='replacement')
    assert monitor.snapshot()['run'] == 'replacement'


def test_control_bootstrap_preserves_complete_line_at_exact_tail_boundary(tmp_path):
    path = log(tmp_path)
    control_heartbeat(path)
    heartbeat = path.read_bytes()
    # The first byte of the retained window is the start of a complete heartbeat.
    path.write_bytes(b'old\n' + heartbeat + b' ' * (8_000_000 - len(heartbeat)))
    monitor = LiveMonitor(tmp_path, path.parent, current_only=True)
    assert monitor.snapshot()['selected_capacity'] == 1
    assert monitor.offset == len(b'old\n') + len(heartbeat)

def test_latest_heartbeat_replaces_liveness_without_activity_replay(tmp_path):
    path = log(tmp_path)
    append(path, 'started')
    monitor = LiveMonitor(tmp_path)
    status = path.with_name('heartbeat.json')
    for mode in ('idle', 'active'):
        status.write_text(json.dumps(dict(event='heartbeat', run='one', monitoring_status=mode,
                                          timeUnixNano=str(time.time_ns()), interval_seconds=10)))
        snapshot = monitor.snapshot()
        assert snapshot['status'] == ('Waiting for ready work' if mode == 'idle' else 'Processing work')
        assert monitor.snapshot() == snapshot
    append(path, 'shutdown_completed')
    assert monitor.snapshot()['status'] == 'Stopped'
    assert 'heartbeat' not in path.read_text()


def test_compact_legacy_worker_outcomes_never_establish_controller_health(tmp_path):
    path = log(tmp_path)
    monitor = LiveMonitor(tmp_path, path.parent, current_only=True)
    append(path, "outcome", run="other", item="work", status="success")
    assert monitor.snapshot()["run"] is None
    control_heartbeat(path)
    before = monitor.snapshot()
    append(path, "outcome", item="work", status="success", timeUnixNano="broken")
    append(path, "outcome", run="other", item="work", status="success")
    assert monitor.snapshot() == before
    append(path, "outcome", item="work", status="success")
    after = monitor.snapshot()
    assert after["outcomes"]["work"]["status"] == "success"
    assert after["heartbeat"] == before["heartbeat"] and after["last_activity"] == before["last_activity"]
    assert after["events"] == before["events"] and after["agents"] == before["agents"]
    append(path, "dispatched", item="work")
    assert monitor.snapshot()["outcomes"] == {}


def test_recovery_results_survive_restarts_without_confusing_polls_with_attempts(tmp_path):
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from codex_backlog.recovery_progress import summary

    path = log(tmp_path)
    monitor = LiveMonitor(tmp_path)
    append(path, "started")
    append(path, "dispatch_result", action="unblock", item="pilot", detail="Published Ready for pilot.")
    append(path, "dispatch_error", action="unblock", item="review", detail="Permission denied. token=private")
    append(path, "dispatch_result", action="unblock", item="pilot", detail="out of order", timeUnixNano="1")
    append(path, "unblock_finished", detail="Checked all items")
    append(path, "started", run="two")
    view = monitor.snapshot()
    assert view["recovery_checks"]["pilot"]["text"] == "Moved to Ready."
    assert view["recovery_checks"]["review"]["text"] == "Recovery attempt failed. Permission denied. [redacted]"
    assert len([r for r in view["events"] if r["role"] == "Recovery"]) == 2
    for parent in (path.parent, path.parent / "blocked-recovery"):
        parent.mkdir(exist_ok=True)
        store = DispatchReceipts(parent)
        event = ("unblock", "pilot", "source-version")
        assert store.start(event)
        store.finish(event, "First prerequisite missing", recheck_in=15, failed=True)
        last = monitor.snapshot()["recovery_checks"]["pilot"]
        assert last["text"].startswith("Recovery attempt failed. First prerequisite missing. Next check scheduled for ")
    # The most recent scheduling mode wins and a failed check survives log rotation.
    path.unlink()
    path.touch()
    monitor = LiveMonitor(tmp_path)
    view = monitor.snapshot()
    assert view["events"] == [last] and view["recovery_checks"]["pilot"] == last
    assert store.start(("unblock", "pilot", "new-version"))
    store.finish(("unblock", "pilot", "new-version"), "Published Waiting for pilot.")
    view = monitor.snapshot()
    assert view["recovery_checks"]["pilot"]["text"] == "Moved to Queued."
    assert [row["text"] for row in view["events"]] == ["Moved to Queued.", "Recovery attempt failed. First prerequisite missing"]
    assert store.start(("unblock", "pilot", "different-blocker"))
    store.finish(("unblock", "pilot", "different-blocker"), "External check failed.", failed=True)
    assert store.start(("unblock", "pilot", "second-attempt"))
    store.finish(("unblock", "pilot", "second-attempt"), "Timed out.", failed=True)
    assert [row["text"] for row in monitor.snapshot()["events"]] == ["Recovery attempt failed. Timed out.", "Recovery attempt failed. External check failed."]
    assert summary("", 10, "result") is None
    assert summary("pilot", float("inf"), "result") is None
    assert summary("pilot", 10, "result", float("inf"))["text"] == "result"


def test_recovery_summary_uses_latest_valid_store_and_reads_legacy_schema(tmp_path):
    import sqlite3
    from contextlib import closing
    from codex_backlog.recovery_progress import recovery_records

    first = tmp_path / "dispatch-receipts.sqlite3"
    with closing(sqlite3.connect(first)) as db, db:
        db.execute("CREATE TABLE receipts(action)")
    assert recovery_records(tmp_path, {}, {}) == ({}, {})
    with closing(sqlite3.connect(first)) as db, db:
        db.execute("CREATE TABLE latest_unblock(item,finished,detail,retry_at,failed)")
        db.execute("INSERT INTO latest_unblock VALUES('pilot',20,'Still awaiting a decision.',21,0)")
    modes = tmp_path / "blocked-recovery"
    modes.mkdir()
    with closing(sqlite3.connect(modes / first.name)) as db, db:
        db.execute("CREATE TABLE latest_unblock(item,finished,detail,retry_at,failed)")
        db.execute("INSERT INTO latest_unblock VALUES('pilot',10,'Older result',NULL,0)")
        db.execute("CREATE TABLE unblock_failures(item,finished,detail)")
        db.execute("INSERT INTO unblock_failures VALUES('pilot',NULL,'Invalid time')")
    checks, failures = recovery_records(tmp_path, {}, {})
    assert checks["pilot"]["time"] == 20 and "decision. Next check" in checks["pilot"]["text"]
    assert failures == {}


def test_live_worker_and_saved_unblock_result_survive_absent_activity_log(tmp_path):
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from codex_backlog.status_watchdog import temporary

    path = log(tmp_path)
    folder = path.parent
    path.unlink()
    store = DispatchReceipts(folder)
    event = ("unblock", "other", "old-blocker")
    assert store.start(event)
    store.finish(event, "Published Ready for other.")
    monitor = LiveMonitor(tmp_path)
    history = monitor.snapshot()
    assert not history["available"] and history["recovery_checks"]["other"]["text"] == "Moved to Ready."

    stamp = time.time_ns()
    current = {"run": "current", "event": "heartbeat", "timeUnixNano": str(stamp),
               "monitoring_status": "active", "interval_seconds": 10,
               "active_invocations": [{"invocation": "a" * 32, "role": "development", "item": "running"}],
               "active_items": [{"item": "running"}], "scheduling_revision": 1, "scheduling_mode": "solo",
               "selected_capacity": 1, "effective_capacity": 1, "active_item_count": 1,
               "scheduling_transition": "applied"}
    (folder / "heartbeat.json").write_text(json.dumps(current))
    for observer in [monitor, LiveMonitor(tmp_path, folder, current_only=True)]:
        value = observer.snapshot()
        assert value["available"] and value["run"] == "current" and value["assigned_items"] == ["running"]
        assert temporary({"item_id": "running", "effective_state": "Running", "modified": 1}, value, {}, stamp / 1e9) is None
    path.touch()
    assert monitor.snapshot()["recovery_checks"] == history["recovery_checks"]


def test_error_only_controller_restart_replaces_previous_stopped_run(tmp_path):
    from backlog_harness.cli import Events

    path = log(tmp_path)
    folder = path.parent
    previous = Events(folder)
    previous("started")
    previous("shutdown_completed")
    observer = LiveMonitor(tmp_path, folder, current_only=True)
    assert observer.snapshot()["status"] == "Stopped"
    replacement = Events(folder, level="ERROR")
    replacement("started")
    size = path.stat().st_size
    replacement("heartbeat", monitoring_status="active", active_invocations=[],
                active_items=[{"item": "pilot"}], scheduling_revision=1, scheduling_mode="solo",
                selected_capacity=1, effective_capacity=1, active_item_count=1,
                scheduling_transition="applied")
    heartbeat = folder / "heartbeat.json"
    valid = json.loads(heartbeat.read_bytes())
    for invalid in [dict(valid, timeUnixNano="1"), dict(valid, active_item_count=0)]:
        heartbeat.write_text(json.dumps(invalid))
        assert observer.snapshot()["status"] == "Stopped"
    heartbeat.write_text(json.dumps(valid))
    state = observer.snapshot()
    assert state["run"] == replacement.run and state["assigned_items"] == ["pilot"]
    assert observer.offset == size and observer.snapshot() == state
