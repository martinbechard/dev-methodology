"""Notification persistence, recurrence, privacy and independent HTTP recovery."""
import http.client
import json

from codex_backlog.notifications import NotificationStore, notification_scope, report_failure
from test_dashboard import running, request, evidence


def test_repeat_read_recovery_recurrence_and_restart(tmp_path):
    store = NotificationStore(tmp_path)
    with notification_scope(store):
        report_failure("snapshot", "Refresh failed", error=ValueError("token=SECRET /private/user"))
        report_failure("snapshot", "Refresh failed", error=ValueError("changed private message"))
    first = store.snapshot()
    assert first["unread_count"] == 1
    assert first["items"][0]["occurrences"] == 1
    assert "SECRET" not in json.dumps(first) and "/private/" not in json.dumps(first)
    identifier = first["items"][0]["id"]
    store.read([identifier])
    store.report("snapshot", "Refresh failed", "Retry", ValueError())
    assert store.snapshot()["unread_count"] == 0
    reopened = NotificationStore(tmp_path)
    assert reopened.snapshot()["unread_count"] == 0
    assert reopened.snapshot()["items"][0]["occurrences"] == 1
    reopened.resolve("snapshot")
    assert reopened.snapshot()["unread_count"] == 1
    reopened.read([identifier])
    reopened.report("snapshot", "Refresh failed", "Retry", ValueError())
    assert len(reopened.snapshot()["items"]) == 1
    assert reopened.snapshot()["items"][0]["id"] == identifier
    assert reopened.snapshot()["items"][0]["occurrences"] == 2
    assert reopened.snapshot()["unread_count"] == 1


def test_error_details_change_without_creating_duplicates_or_resetting_read(tmp_path):
    store = NotificationStore(tmp_path)
    store.report("usage", "Usage source failed", "Check usage", FileNotFoundError())
    identifier = store.snapshot()["items"][0]["id"]
    store.read([identifier])
    store.report("usage", "Usage source failed", "Check usage", ValueError())
    assert len(store.snapshot()["items"]) == 1
    assert store.snapshot()["unread_count"] == 0


def test_two_connections_deduplicate_the_same_condition(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    first, second = NotificationStore(tmp_path), NotificationStore(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda store: store.report("snapshot", "Refresh failed", "Retry"), [first, second]))
    assert len(first.snapshot()["items"]) == 1
    assert first.snapshot()["items"][0]["occurrences"] == 1


def test_notification_storage_failure_remains_visible(tmp_path):
    path = tmp_path / "not-a-directory"
    path.write_text("occupied")
    store = NotificationStore(path)
    assert store.snapshot()["items"][0]["source"] == "notifications.storage"
    store.report("snapshot", "Refresh failed", "Retry", OSError())
    assert store.snapshot()["unread_count"] == 2


def test_feed_works_without_any_successful_snapshot_and_ack_requires_origin(tmp_path):
    def fail(repo, states):
        raise RuntimeError("private diagnostic")

    with running(tmp_path, fail) as port:
        code, headers, _ = request(port)
        assert code == 503
        assert headers["X-Notification-Source"] == "snapshot.collection"
        assert request(port)[0] == 503
        code, _, body = request(port, "/api/notifications")
        feed = json.loads(body)
        assert code == 200 and feed["unread_count"] == 1
        assert feed["items"][0]["occurrences"] == 1
        assert b"private diagnostic" not in body
        assert request(port, "/api/notifications/read", "POST")[0] == 403
        conn = http.client.HTTPConnection("127.0.0.1", port)
        conn.request("POST", "/api/notifications/read", json.dumps({"ids": [feed["items"][0]["id"]]}),
                     {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json", "X-Notification-Token": feed["csrf"]})
        response = conn.getresponse()
        assert response.status == 200
        assert json.loads(response.read())["unread_count"] == 0
        conn.close()


def test_snapshot_failure_notifies_and_success_records_recovery(tmp_path, monkeypatch):
    import codex_backlog.dashboard as dashboard
    clock = [100.0]
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    fail = [False]

    def collect(repo, states):
        if fail[0]:
            raise OSError("unavailable")
        return evidence(repo, states)

    with running(tmp_path, collect) as port:
        assert request(port)[0] == 200
        clock[0] += 16
        fail[0] = True
        retained = json.loads(request(port)[2])
        assert retained["collection_result"] == "failed_retained"
        assert any(row["source"] == "snapshot.collection" and row["unread"] for row in json.loads(request(port, "/api/notifications")[2])["items"])
        fail[0] = False
        current = json.loads(request(port)[2])
        assert "collection_result" not in current
        assert next(row for row in json.loads(request(port, "/api/notifications")[2])["items"] if row["source"] == "snapshot.collection")["resolved_at"]


def test_usage_failure_does_not_freeze_provider_snapshot(tmp_path, monkeypatch):
    from codex_backlog.usage import AppServerUsageCollector
    from codex_backlog.dashboard import dashboard_snapshot
    monkeypatch.setattr(AppServerUsageCollector, "collect", lambda self: (_ for _ in ()).throw(OSError("offline")))
    store = NotificationStore(tmp_path / "notifications")
    with notification_scope(store):
        snapshot = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=evidence)
    assert snapshot["items"][0]["stored_state"] == "Ready"
    assert snapshot["generated_at"] == "2026-09-26T12:00:00Z"
    assert any(source["result"] == "failed" for source in snapshot["usage"]["sources"])
    assert any(item["source"] == "usage.collection" for item in store.snapshot()["items"])


def test_snapshot_does_not_drain_live_log_history(tmp_path, monkeypatch):
    from codex_backlog.live_monitor import LiveMonitor
    calls = []

    def catching_up(self):
        calls.append(True)
        assert len(calls) <= 2, "Snapshot must yield while live history catches up"
        return {"available": False, "catching_up": True}

    monkeypatch.setattr(LiveMonitor, "snapshot", catching_up)
    with running(tmp_path, evidence) as port:
        assert request(port)[0] == 200
    assert len(calls) <= 2


def test_suppressed_dispatcher_observation_is_not_silent(tmp_path):
    from types import SimpleNamespace
    from codex_backlog.cli import build_dashboard_scheduling
    store = NotificationStore(tmp_path / "notifications")
    observe = build_dashboard_scheduling(SimpleNamespace(concurrency=3), {
        "efficiency": {"dashboard_dispatcher_status_file": str(tmp_path / "unavailable.toml")}})
    with notification_scope(store):
        assert observe()["paused"] is None
        assert observe()["paused"] is None
    assert store.snapshot()["unread_count"] == 1
    assert store.snapshot()["items"][0]["source"] == "scheduling.status"
    assert store.snapshot()["items"][0]["occurrences"] == 1


def test_background_decision_failure_reaches_notification_feed(tmp_path):
    from codex_backlog.decisions import DecisionBridge
    from test_decision_bridge import item, finish
    store = NotificationStore(tmp_path / "notifications")
    bridge = DecisionBridge(tmp_path, [str(tmp_path / "missing-command")])
    token = bridge.observe([item()])["bindings"]["fixture"]["token"]
    with notification_scope(store):
        submitted = bridge.submit(token, "allow", None)
    assert finish(bridge, submitted["job"])["status"] == "unknown"
    assert any(row["source"] == "decisions._run" for row in store.snapshot()["items"])


def test_rejected_evidence_request_identifies_its_server_notification(tmp_path):
    with running(tmp_path, evidence) as port:
        code, headers, _ = request(port, "/api/evidence?invalid=1")
        assert code == 400
        data = json.loads(request(port, "/api/notifications")[2])
        assert headers["X-Notification-Source"] == data["items"][0]["source"] == "evidence.request"



def test_manual_recovery_notice_survives_missing_event_and_restart(tmp_path):
    import sqlite3

    from codex_backlog.notifications import report_manual_interventions

    state=tmp_path/'state';state.mkdir()
    database=state/'dispatch-receipts.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE receipts(action,item,evidence,state,skip_reason)')
        db.execute("INSERT INTO receipts VALUES('ready','item','revision','manual_review','Preparation timed out token=SECRET')")
    directory=tmp_path/'notices'
    store=NotificationStore(directory)
    for _ in range(2):
        with notification_scope(store):report_manual_interventions(tmp_path,state)
    rows=store.snapshot()['items'];assert len(rows)==1 and rows[0]['occurrences']==1
    assert 'Automatic recovery is disabled' in rows[0]['action']
    assert 'Preparation timed out' in rows[0]['action'] and 'SECRET' not in rows[0]['action']
    store.read([rows[0]['id']])
    reopened=NotificationStore(directory)
    with notification_scope(reopened):report_manual_interventions(tmp_path,state)
    assert reopened.snapshot()['unread_count']==0
    with sqlite3.connect(database) as db:db.execute("UPDATE receipts SET state='finished'")
    with notification_scope(reopened):report_manual_interventions(tmp_path,state)
    assert reopened.snapshot()['items'][0]['resolved_at'] is not None
