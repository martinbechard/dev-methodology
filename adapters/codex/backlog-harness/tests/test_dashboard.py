"""Real loopback HTTP boundaries with injected normalized analytics evidence."""
import http.client
import json
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

from codex_backlog.dashboard import create_dashboard_server, dashboard_snapshot


def evidence(repo, state_dirs):
    return {
        "schema_version": 1, "generated_at": "2026-09-26T12:00:00Z",
        "items": [{"item_id": "example", "title": "<script>alert(1)</script>",
                   "stored_state": "Ready", "path": "/private/item.md",
                   "execution_events": [{"prompt": "DO NOT DISCLOSE"}]}],
        "executions": [{"item_id": "example", "role": "code", "fixture": None, "source_repository_match": False,
                        "usage": {"input_tokens": None, "output_tokens": 42},
                        "source": ["/private/events.jsonl"], "stdout": "SECRET LOG"}],
        "totals": {"input_tokens": None, "output_tokens": 42},
        "coverage": {"complete": False, "issues": [{"code": "missing_usage", "source": "/private/log", "detail": "Missing usage at /private/token"}]},
        "history": {"provider": [{"item_id": "example", "status": "Ready", "path": "/private/item.md"}]},
    }


@contextmanager
def running(tmp_path, collector=evidence):
    server = create_dashboard_server(tmp_path, [], tmp_path / "analytics", port=0, collector=collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def request(port, path="/api/snapshot", method="GET", headers=None):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    client.request(method, path, headers=headers or {})
    response = client.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    client.close()
    return result


def test_concurrent_snapshots_share_collection_and_preserve_timestamp(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow(repo, states):
        calls.append(True)
        entered.set()
        assert release.wait(2)
        return evidence(repo, states)

    with running(tmp_path, slow) as port, ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(request, port)
        assert entered.wait(1)
        second = pool.submit(request, port)
        assert request(port, "/api/health")[0] == 200
        release.set()
        a, b = first.result(), second.result()
        assert a[0] == b[0] == 200 and a[2] == b[2]
        assert len(calls) == 1
        assert json.loads(a[2])["generated_at"] == "2026-09-26T12:00:00Z"


def test_expired_snapshot_failure_is_not_reported_as_fresh_success(tmp_path, monkeypatch):
    import codex_backlog.dashboard as dashboard
    clock = [100.0]
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    calls = []

    def collect(repo, states):
        calls.append(True)
        if len(calls) == 2:
            raise OSError("unavailable")
        return evidence(repo, states)

    with running(tmp_path, collect) as port:
        assert request(port)[0] == 200
        clock[0] += 14
        assert request(port)[0] == 200 and len(calls) == 1
        clock[0] += 1
        code, _, retained = request(port)
        assert code == 200
        retained = json.loads(retained)
        assert retained["generated_at"] == "2026-09-26T12:00:00Z"
        assert retained["collection_result"] == "failed_retained"
        assert retained["usage"]["sources"][-1]["result"] == "failed_retained"
        assert request(port)[0] == 200 and len(calls) == 3


def test_interactive_backlog_shares_usage_and_retains_last_success(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from codex_backlog import dashboard

    path = "/api/snapshot?view=interactive"
    entered, release = threading.Event(), threading.Event()
    clock = [100.0]
    calls = []
    projection = {
        "coverage": "complete", "today": "2026-09-26",
        "events": [{"event_id": "observation", "total_tokens": 42}],
        "days": [{"day": "2026-09-26", "total_tokens": 42}],
    }
    item_usage = [{"item_id": "example", "total_tokens": 42}]
    economics = {"spend_usd": 1}

    def observe(repo, analytics, zone, snapshot, app_usage, live):
        calls.append(clock[0])
        if len(calls) > 1:
            return {"projection": {"today": projection["today"], "coverage": "unavailable"},
                    "item_usage": [], "budgets": {}, "failed": True, "observed_at": "second"}
        entered.set()
        assert release.wait(3)
        key = dashboard._budget_inputs(snapshot["items"][0])
        return {"projection": projection, "item_usage": item_usage, "failed": False,
                "budgets": {"example": (key, economics)}, "observed_at": "2026-09-26T12:00:00Z"}

    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(dashboard, "_dependent_usage", observe)
    with running(tmp_path) as port, ThreadPoolExecutor(max_workers=1) as pool:
        try:
            first = json.loads(request(port, path)[2])
            assert entered.wait(1)
            full_response = pool.submit(request, port)
            second = json.loads(request(port, path)[2])
            for pending in (first, second):
                assert pending["items"][0]["stored_state"] == "Ready"
                assert pending["usage_refresh"] == {
                    "status": "pending", "refreshing": True, "last_success_at": None,
                }
                assert "item_usage" not in pending and "operational_usage" not in pending
                assert "budget_economics" not in pending["items"][0]
            assert not full_response.done() and calls == [100.0]
        finally:
            release.set()
        full = json.loads(full_response.result()[2])
        ready = json.loads(request(port, path)[2])
        assert "usage_refresh" not in full
        assert ready["usage_refresh"]["status"] == "ready"
        assert full == {key: value for key, value in ready.items() if key != "usage_refresh"}
        assert ready["item_usage"] == item_usage
        assert ready["items"][0]["budget_economics"] == economics

        clock[0] += 15
        request(port)
        failed = json.loads(request(port, path)[2])
        assert failed["usage_refresh"] == {
            "status": "failed", "refreshing": False, "last_success_at": "2026-09-26T12:00:00Z",
        }
        assert failed["operational_usage"]["source_failed"]
        assert failed["operational_usage"]["events"] == projection["events"]
        assert failed["item_usage"] == item_usage
        assert failed["items"][0]["budget_economics"] == economics
        assert calls == [100.0, 115.0]


def test_interactive_retry_preserves_partial_measurements_before_first_success(tmp_path, monkeypatch):
    from codex_backlog import dashboard

    clock = [100.0]
    projection = {"coverage": "partial", "source_failed": True,
                  "events": [{"event_id": "retained", "total_tokens": 42}]}
    rows = [{"item_id": "example", "total_tokens": 25}]

    def observe(*args):
        return {"projection": projection, "item_usage": rows, "budgets": {},
                "failed": True, "observed_at": "2026-09-26T12:00:00Z"}

    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(dashboard, "_dependent_usage", observe)
    with running(tmp_path) as port:
        assert json.loads(request(port)[2])["item_usage"] == rows
        clock[0] += 16
        retry = json.loads(request(port, "/api/snapshot?view=interactive")[2])
        assert retry["usage_refresh"] == {
            "status": "failed", "refreshing": True, "last_success_at": None,
        }
        assert retry["operational_usage"] == projection
        assert retry["item_usage"] == rows


def test_full_snapshot_waits_for_first_usage_when_backlog_read_fails(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from codex_backlog import dashboard

    collecting, release, backlog_failed = threading.Event(), threading.Event(), threading.Event()
    clock = [100.0]

    def read_backlog(*args):
        if clock[0] > 100:
            backlog_failed.set()
            raise OSError("backlog unavailable")
        return evidence(*args)

    def observe(*args):
        collecting.set()
        assert release.wait(3)
        return {"projection": {"events": [{"total_tokens": 42}]}, "item_usage": [],
                "budgets": {}, "failed": False, "observed_at": "2026-09-26T12:00:00Z"}

    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(dashboard, "_dependent_usage", observe)
    with running(tmp_path, read_backlog) as port, ThreadPoolExecutor(max_workers=1) as pool:
        try:
            pending = json.loads(request(port, "/api/snapshot?view=interactive")[2])
            assert collecting.wait(1) and pending["usage_refresh"]["status"] == "pending"
            clock[0] += 16
            full_response = pool.submit(request, port)
            assert backlog_failed.wait(1)
            retained = json.loads(request(port, "/api/snapshot?view=interactive")[2])
            assert retained["collection_result"] == "failed_retained"
            assert retained["usage_refresh"]["status"] == "pending"
            assert not full_response.done()
        finally:
            release.set()
        full = json.loads(full_response.result()[2])
        assert full["collection_result"] == "failed_retained"
        assert full["items"] == pending["items"]
        assert full["operational_usage"]["events"] == [{"total_tokens": 42}]


def test_resumption_does_not_reuse_previous_budget_during_refresh():
    from codex_backlog import dashboard

    item = {"item_id": "example", "resumption": {"recorded_at": "2026-09-26T12:00:00Z"}}
    observation = {"projection": {}, "item_usage": [],
                   "budgets": {"example": (dashboard._budget_inputs(item), {"status": "approved"})}}
    assert dashboard._attach_dependent_usage({"items": [item]}, observation)["items"][0]["budget_economics"]
    resumed = {**item, "resumption": {"recorded_at": "2026-09-26T12:01:00Z"}}
    assert dashboard._attach_dependent_usage({"items": [resumed]}, observation)["items"] == [resumed]


def test_server_serves_packaged_assets_and_private_projection(tmp_path):
    with running(tmp_path) as port:
        code, headers, body = request(port)
        assert code == 200
        snapshot = json.loads(body)
        assert snapshot["totals"]["input_tokens"] is None
        assert snapshot["executions"][0]["fixture"] is None
        assert snapshot["executions"][0]["source_repository_match"] is False
        assert b"/private/" not in body and b"SECRET" not in body and b"DO NOT DISCLOSE" not in body
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert headers["Cache-Control"] == "no-store"
        for path in ("/", "/react", "/react.html", "/legacy", "/legacy.html", "/dashboard.js", "/react-dashboard.js", "/react-dashboard.css", "/dashboard.css", "/api/health"):
            assert request(port,path)[0] == 200
        assert b"/react-dashboard.js" in request(port,"/")[2]
        assert b"/dashboard.js" in request(port,"/legacy")[2]
        javascript = request(port,"/dashboard.js")[2]
        assert b"textContent" in javascript and b"innerHTML" not in javascript
        assert request(port,"/api/snapshot",method="HEAD")[2] == b""


@pytest.mark.parametrize("headers", [
    {"Host":"attacker.example"}, {"Origin":"https://attacker.example"},
    {"Origin":"null"}, {"Sec-Fetch-Site":"cross-site"}, {"Host":"localhost.evil:8767"},
])
def test_dns_rebinding_and_cross_origin_requests_are_denied(tmp_path, headers):
    with running(tmp_path) as port:
        assert request(port,headers=headers)[0] == 403


def test_same_origin_and_mutation_rejection(tmp_path):
    with running(tmp_path) as port:
        assert request(port,headers={"Origin":f"http://127.0.0.1:{port}"})[0] == 200
        for method in ("POST","PUT","PATCH","DELETE","OPTIONS"):
            assert request(port,method=method)[0] == 405
        for path in ("/../../PROJECT.yaml","/%2e%2e/PROJECT.yaml","/api/snapshot?path=/private", "/favicon.ico"):
            assert request(port,path)[0] == 404


def test_rejects_duplicate_host_and_origin(tmp_path):
    with running(tmp_path) as port:
        for name, value in (("Host",f"127.0.0.1:{port}"),("Origin",f"http://127.0.0.1:{port}")):
            client = http.client.HTTPConnection("127.0.0.1",port,timeout=3)
            client.putrequest("GET","/api/snapshot")
            client.putheader(name,value)
            if name == "Origin":
                client.putheader(name,value)
            client.endheaders()
            assert client.getresponse().status == 403
            client.close()


def test_no_arbitrary_bind_or_exception_disclosure(tmp_path):
    for host in ("0.0.0.0","192.168.0.1","example.com"):
        with pytest.raises(ValueError, match="loopback|127.0.0.1"):
            create_dashboard_server(tmp_path,[],tmp_path,host=host)
    def broken(*args):
        raise RuntimeError("/private/token SECRET")
    with running(tmp_path,broken) as port:
        code, _, body = request(port)
        assert code == 503
        assert b"SECRET" not in body and b"/private" not in body


def test_report_reader_skips_invalid_and_symlinked_documents(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "valid.json").write_text(json.dumps({"report_id":"report-one","summary":"<img src=x onerror=alert(1)>","prompt":"SECRET"}))
    (reports / "broken.json").write_text("{")
    (reports / "array.json").write_text("[]")
    secret = tmp_path / "secret.json"
    secret.write_text('{"summary":"SECRET"}')
    (reports / "link.json").symlink_to(secret)
    before = {p.name:p.read_bytes() for p in reports.iterdir()}
    result = dashboard_snapshot(tmp_path,[],tmp_path,evidence)
    assert len(result["reports"]) == 1
    assert result["reports"][0]["report_id"] == "report-one"
    assert "prompt" not in result["reports"][0]
    assert result["dashboard_notices"] == ["3 unreadable reports record(s) omitted."]
    assert {p.name:p.read_bytes() for p in reports.iterdir()} == before


def test_report_symlink_directory_does_not_expose_external_reports(tmp_path):
    analytics = tmp_path / "analytics"
    analytics.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    (external / "private.json").write_text('{"summary":"SECRET"}')
    (analytics / "reports").symlink_to(external, target_is_directory=True)
    result = dashboard_snapshot(tmp_path, [], analytics, evidence)
    assert result["reports"] == []
    assert "SECRET" not in json.dumps(result)


def test_transparency_flow_and_scheduler_are_exposed_together(tmp_path):
    def collected(repo, roots):
        raw = evidence(repo, roots)
        raw['items'][0].update(effective_state='Ready', eligible=True, dependencies=[])
        raw['history'].update(atomic=True, complete=True, truncated=False,
                              anchor={'items': [{'item_id': 'example', 'status': 'Ready'}], 'complete': True})
        return raw
    snapshot = dashboard_snapshot(tmp_path, [], tmp_path, collected,
                                  scheduling=lambda: {'mode': 'MULTITASK', 'concurrency': 2, 'paused': True})
    assert set(snapshot['flow']['windows']) == {'1h', '6h', '24h'}
    assert snapshot['transparency']['queue']['paused'] is True
    assert snapshot['transparency']['queue']['concurrency_limit'] == 2
    assert snapshot['transparency']['items'][0]['activity']['state'] == 'ready'
    assert snapshot['transparency']['items'][0]['verification']['installation'] == 'unknown'


def test_public_blockage_text_redacts_paths_and_credentials(tmp_path, monkeypatch):
    from codex_backlog import blockages
    monkeypatch.setattr(blockages, "read_history", lambda _: {
        "incidents": [{"cause": "Failure at /Users/exampleuser/private token=secret",
                       "events": [{"summary": "Inspect /private/report.txt password=hidden"}]}]})
    result = dashboard_snapshot(tmp_path, [], tmp_path, evidence)
    public = json.dumps(result)
    assert '/Users/' not in public and '/private/' not in public
    assert 'token=secret' not in public and 'password=hidden' not in public
    assert '[redacted]' in public


def test_resource_observation_contract_handles_success_and_unavailable(tmp_path):
    unavailable = dashboard_snapshot(tmp_path, [], tmp_path, evidence,
        scheduling=lambda: {'resources': None, 'resource_status': 'unavailable', 'resources_observed_at': None})
    assert unavailable['transparency']['queue']['resource_status'] == 'unavailable'
    assert unavailable['transparency']['queue']['resources'] == []
    observed = dashboard_snapshot(tmp_path, [], tmp_path, evidence,
        scheduling=lambda: {'resources': [{'claim_id': 'claim', 'agent': 'Northstar', 'task': 'dashboard', 'resources': ['port:8767']}],
                            'resource_status': 'observed', 'resources_observed_at': 100})
    queue = observed['transparency']['queue']
    assert queue['resource_status'] == 'available'
    assert queue['resource_observed_at'] == 100
    assert queue['resources'][0]['resources'] == ['port:8767']


def test_evidence_detail_is_item_scoped_and_never_resolves_paths(tmp_path):
    from codex_backlog.dashboard import evidence_detail
    snapshot = {"transparency": {"items": [
        {"item_id": "one", "timeline": [{"evidence": "commit:abc", "stage": "provider", "status": "Ready"}]},
        {"item_id": "two", "timeline": []}]},
        "history": {"provider": [{"commit": "abc", "item_id": "one", "status": "Ready"}]}}
    result = evidence_detail(snapshot, "commit:abc", "one", tmp_path, [])
    assert result["content"]["changes"][0]["status"] == "Ready"
    assert evidence_detail(snapshot, "commit:abc", "two", tmp_path, []) is None
    assert evidence_detail(snapshot, "file:/etc/passwd", "one", tmp_path, []) is None
    assert evidence_detail(snapshot, "../../secret", "one", tmp_path, []) is None


def test_evidence_http_validation_and_known_commit(tmp_path):
    def collected(repo, states):
        raw = evidence(repo, states)
        raw['history']['provider'][0]['commit'] = 'a' * 40
        return raw
    with running(tmp_path, collected) as port:
        ref = 'commit:' + 'a' * 40
        code, _, body = request(port, '/api/evidence?ref=' + ref + '&item_id=example')
        assert code == 200 and json.loads(body)['kind'] == 'commit'
        assert request(port, '/api/evidence?ref=' + ref + '&item_id=another')[0] == 404
        assert request(port, '/api/evidence?ref=file%3A%2Fetc%2Fpasswd')[0] == 404
        assert request(port, '/api/evidence?ref=a&ref=b')[0] == 400
        assert request(port, '/api/evidence?ref=a&path=secret')[0] == 400
        assert request(port, '/api/evidence?ref=' + ref, headers={'Origin': 'https://evil.example'})[0] == 403


def test_effect_evidence_discloses_allowlisted_receipt_facts_only(tmp_path):
    import hashlib
    import sqlite3
    from codex_backlog.dashboard import evidence_detail
    state = tmp_path / 'state'
    state.mkdir()
    op = 'run/one/2/test'
    ref = 'effect:' + hashlib.sha256(op.encode()).hexdigest()
    with sqlite3.connect(state / 'effects.sqlite') as db:
        db.executescript('CREATE TABLE effects(op_id TEXT,intent TEXT,receipt TEXT); CREATE TABLE observations(sequence INTEGER PRIMARY KEY,op_id TEXT,kind TEXT,recorded REAL);')
        db.execute('INSERT INTO effects VALUES(?,?,?)', ('run/initialize', '{}', json.dumps({'config': {'mode': 'live', 'source_repo': str(tmp_path)}})))
        db.execute('INSERT INTO effects VALUES(?,?,?)', (op, json.dumps({'prompt': 'PRIVATE PROMPT'}), json.dumps({'returncode': 0, 'stdout': 'PRIVATE OUTPUT', 'result': {'verdict': 'ACCEPT', 'api_key': 'PRIVATE KEY'}})))
    snap = {'transparency': {'items': [{'item_id': 'one', 'timeline': [{'evidence': ref, 'status': 'passed'}]}]}}
    before = (state / 'effects.sqlite').read_bytes()
    detail = evidence_detail(snap, ref, 'one', tmp_path, [state])
    assert detail['content']['receipts'][0]['facts'] == {'returncode': 0, 'result': {'verdict': 'ACCEPT'}}
    assert 'PRIVATE' not in json.dumps(detail)
    assert (state / 'effects.sqlite').read_bytes() == before
    assert not evidence_detail(snap, ref, 'one', tmp_path / 'foreign', [state])['content']['receipts']


def test_evidence_execution_does_not_join_foreign_or_fixture_operation(tmp_path):
    import hashlib
    from codex_backlog.dashboard import evidence_detail
    op = "run/one/1/code"
    ref = "execution:" + hashlib.sha256(op.encode()).hexdigest()
    real = {"op_id": op, "item_id": "one", "source_repository_match": True, "fixture": False, "evidence_kind": "live", "session_id": "real"}
    snapshot = {"transparency": {"items": [{"item_id": "one", "timeline": [{"evidence": ref}]}]},
                "executions": [real, {**real, "source_repository_match": False, "session_id": "foreign"},
                               {**real, "fixture": True, "session_id": "fixture"},
                               {**real, "evidence_kind": None, "session_id": "unknown"}]}
    detail = evidence_detail(snapshot, ref, "one", tmp_path, [])
    assert detail["content"]["executions"] == [real]


def test_provider_evidence_resolves_known_archived_item_with_coverage(tmp_path):
    from codex_backlog.dashboard import evidence_detail
    item = {"item_id": "archived", "revision": "frozen", "stored_state": "Completed"}
    issue = {"code": "archive_issue", "affected_items": ["archived"], "evidence_refs": ["provider:archived"]}
    snap = {"items": [item], "coverage": {"issues": [issue]}, "transparency": {"items": [{"item_id": "archived", "provider_state": "Completed", "timeline": []}]}}
    result = evidence_detail(snap, "provider:archived", "archived", tmp_path, [])
    record = result['content']['records'][0]
    assert record['record']['revision'] == 'frozen'
    assert record['coverage'] == [issue]
    assert evidence_detail(snap, 'provider:forged', '', tmp_path, []) is None


def test_public_items_include_dates_and_provenance(tmp_path):
    def dated(repo, states):
        result = evidence(repo, states)
        result["items"][0].update(created_at="2026-09-01T10:00:00+00:00", updated_at=None,
                                  date_provenance={"created_at": {"kind": "git", "commit": "abc", "precision": "second", "basis": "first committed record"},
                                                   "updated_at": None, "history_status": "modified"})
        return result
    row = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=dated)["items"][0]
    assert row["created_at"] == "2026-09-01T10:00:00+00:00" and row["updated_at"] is None
    assert row["date_provenance"]["created_at"]["kind"] == "git"
    assert row["date_provenance"]["history_status"] == "modified"


def test_waiting_provider_record_survives_http_projection(tmp_path):
    from codex_backlog.provider import inventory
    folder = tmp_path / "backlog" / "feature-backlog"
    folder.mkdir(parents=True)
    (folder / "waiting-item.md").write_text(
        "# Waiting item\nWork Item ID: waiting-item\nProvider: file\nStatus: Waiting\n"
        "\n## Summary\nWaiting for its provider-owned promotion.\n")

    def collect(repo, states):
        source = inventory(repo)
        assert source["errors"] == []
        return {**evidence(repo, states), "items": source["items"]}

    with running(tmp_path, collect) as port:
        status, _, body = request(port)
        assert status == 200
        row = json.loads(body)["items"][0]
        assert row["item_id"] == "waiting-item"
        assert row["stored_state"] == row["effective_state"] == "Waiting"
        assert row["eligible"] is False


@pytest.mark.parametrize(("stored", "age", "owner", "expected"), [
    ("Ready", 0, "slot", "Ready"),
    ("Ready", 0, "development", "Ready"),
    ("Ready", 31, "slot", "Ready"),
    ("Ready", 0, "access", "Ready"),
    ("Running", 0, "none", "Running"),
    ("Blocked", 0, "slot", "Blocked"),
    ("Waiting", 0, "slot", "Waiting"),
    ("User Action Required", 0, "slot", "User Action Required"),
])
def test_persisted_status_controls_current_item_and_count(tmp_path, monkeypatch, stored, age, owner, expected):
    import sqlite3
    import time

    from codex_backlog.file_work_item_provider import material_revision
    from codex_backlog.live_monitor import LiveMonitor

    path = tmp_path / "pilot.md"
    path.write_text("Pilot handoff")
    with sqlite3.connect(tmp_path / "dispatch-receipts.sqlite3") as db:
        db.execute("CREATE TABLE receipts(action, item, evidence, state, detail)")
        db.execute("INSERT INTO receipts VALUES ('ready', 'example', ?, 'finished', 'assigned')",
                   (material_revision(path.read_text()),))
    def collect(repo, states):
        raw = evidence(repo, states)
        raw["items"][0].update(path="pilot.md", stored_state=stored, effective_state=stored, eligible=stored == "Ready")
        return raw
    def runtime(self):
        return dict(available=True, status="Processing work", heartbeat=time.time()-age,
                    heartbeat_interval=10, assigned_items=["example"] if owner == "slot" else [],
                    agents=[{"role": owner, "item": "example"}])
    monkeypatch.setattr(LiveMonitor, "snapshot", runtime)
    server = create_dashboard_server(tmp_path, [], tmp_path / "analytics", port=0, collector=collect,
                                     scheduling_control_state_dir=tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = request(server.server_address[1])
        assert status == 200
        snapshot = json.loads(body)
        item = snapshot["items"][0]
        assert (item["stored_state"], item["effective_state"], item["eligible"]) == (stored, expected, stored == "Ready")
        counts = snapshot["flow"]["current"]["counts"]
        assert counts["Running"] == int(expected == "Running")
        assert counts["Blocked"] == int(expected == "Blocked")
        assert snapshot["history"]["provider"][0]["status"] == "Ready"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_ready_count_excludes_only_the_declined_version(tmp_path):
    from codex_backlog.dashboard import _apply_dispatch_status
    from codex_backlog.file_work_item_provider import material_revision
    import sqlite3

    item_path = tmp_path / "one.md"
    item_path.write_text("First handoff")
    with sqlite3.connect(tmp_path / "dispatch-receipts.sqlite3") as db:
        db.execute("CREATE TABLE receipts(action, item, evidence, state, detail)")
        db.execute("INSERT INTO receipts VALUES ('ready', 'one', ?, 'finished', 'excluded')",
                   (material_revision(item_path.read_text()),))
    item = dict(item_id="one", path="one.md", effective_state="Ready", eligible=True)
    declined = item.copy()
    _apply_dispatch_status(tmp_path, tmp_path, [declined])
    assert (declined["effective_state"], declined["eligible"]) == ("Blocked", False)
    item_path.write_text("Revised actionable handoff")
    _apply_dispatch_status(tmp_path, tmp_path, [item])
    assert (item["effective_state"], item["eligible"]) == ("Ready", True)


def test_public_item_preserves_waiting_dependency_evidence(tmp_path):
    cause = {"kind": "intervention_required", "ancestor_item_id": "actual-cause",
             "ancestor_state": "Blocked", "ancestor_source": "backlog/blocked/actual-cause.md",
             "dependency_path": ["example", "middle-item", "actual-cause"],
             "message": "Dependency actual-cause requires intervention in Blocked"}

    def waiting(repo, states):
        result = evidence(repo, states)
        result["items"][0].update(stored_state="Ready", effective_state="Blocked", eligible=False,
                                  dependencies=["middle-item"], causal_items=["middle-item"],
                                  dependency_reason=cause["message"],
                                  dependency_next_action="Resolve the identified dependency cause.",
                                  dependency_blocker=cause, dependency_blockers=[cause],
                                  dependency_diagnostics=[])
        return result

    row = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=waiting)["items"][0]

    assert row["dependency_blocker"]["ancestor_item_id"] == "actual-cause"
    assert row["dependency_blocker"]["ancestor_source"] == "backlog/blocked/actual-cause.md"
    assert row["dependency_blocker"]["dependency_path"] == ["example", "middle-item", "actual-cause"]


def test_provider_causal_priority_reaches_public_dashboard(tmp_path):
    from codex_backlog.provider import inventory

    queue = tmp_path / "backlog" / "feature-backlog"
    queue.mkdir(parents=True)
    for item_id, state, dependencies in [
        ("a-secondary", "Blocked", "None."),
        ("z-primary", "Blocked", "None."),
        ("example", "Ready", "z-primary.\na-secondary."),
    ]:
        (queue / f"{item_id}.md").write_text(
            f"# {item_id}\n\nStatus: {state}\nType: Feature\nProvider: file\n"
            f"Work Item ID: {item_id}\nCompletion: main-branch\n\n## Dependencies\n{dependencies}\n"
        )

    def provider_evidence(repo, states):
        result = evidence(repo, states)
        observed = inventory(repo)
        assert observed["errors"] == []
        result["items"] = observed["items"]
        return result

    snapshot = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", collector=provider_evidence)
    row = next(item for item in snapshot["items"] if item["item_id"] == "example")

    assert row["effective_state"] == "Ready"
    assert row["dependency_reason"] == "Queued behind blocked prerequisite z-primary."
    assert row["dependency_blocker"]["ancestor_item_id"] == "z-primary"
    assert [cause["dependency_path"] for cause in row["dependency_blockers"]] == [
        ["example", "z-primary"], ["example", "a-secondary"],
    ]
    assert row["stored_state"] == "Ready"


def test_whole_backlog_outage_retains_items_until_first_successful_read(tmp_path, monkeypatch):
    import subprocess
    from codex_backlog import dashboard
    from codex_backlog.file_work_item_provider import count_eligible

    subprocess.run(["git", "init", "-qb", "main", str(tmp_path)], check=True)
    clock = [dashboard.time.monotonic()]
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    payload = {"layout": "status-field", "paths": ["backlog/defect-backlog"], "epic": None, "outside": False, "excluded": []}
    backlog = tmp_path / "backlog"
    with running(tmp_path, None) as port:
        code, _, response = request(port)
        assert code == 503 and "backlog" in json.loads(response)["error"]
        queue = backlog / "defect-backlog"
        queue.mkdir(parents=True)
        assert json.loads(request(port)[2])["items"] == []
        path = queue / "pilot.md"
        path.write_text("# Pilot\nWork Item ID: pilot\nStatus: Blocked\nType: Defect\nProvider: file\n")
        clock[0] += 16
        first = json.loads(request(port)[2])
        assert [(r["item_id"], r["effective_state"]) for r in first["items"]] == [("pilot", "Blocked")]
        assert count_eligible(tmp_path, payload, blocked=True) == 1
        offline = tmp_path / "disconnected"
        backlog.rename(offline)
        with pytest.raises(FileNotFoundError):
            count_eligible(tmp_path, payload, blocked=True)
        clock[0] += 16
        for _ in range(2):
            code, _, response = request(port)
            old = json.loads(response)
            assert code == 200 and old["collection_result"] == "failed_retained"
            assert old["items"] == first["items"] and old["generated_at"] == first["generated_at"]
        notices = json.loads(request(port, "/api/notifications")[2])["items"]
        incident = next(n for n in notices if n["source"] == "snapshot.collection")
        # The cold outage and this outage are two incidents; repeat polls add none.
        assert incident["occurrences"] == 2 and not incident["resolved_at"]
        offline.rename(backlog)
        path.write_text(path.read_text().replace("Status: Blocked", "Status: Ready"))
        current = json.loads(request(port)[2])
        assert "collection_result" not in current and current["items"][0]["effective_state"] == "Ready"
        assert count_eligible(tmp_path, payload) == 1
        rows = json.loads(request(port, "/api/notifications")[2])["items"]
        assert next(n for n in rows if n["id"] == incident["id"])["resolved_at"]


def test_operational_usage_http_timezone_and_unknown_without_measurements(tmp_path):
    server=create_dashboard_server(tmp_path,[],tmp_path/'analytics',port=0,collector=evidence,
                                   operational_timezone='America/Toronto')
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        status,_,body=request(server.server_port)
        assert status==200
        value=json.loads(body)['operational_usage']
        assert value['timezone']=='America/Toronto'
        assert value['days'][0]['total_tokens'] is None
        assert value['events']==[]
    finally:
        server.shutdown();thread.join(timeout=3);server.server_close()
