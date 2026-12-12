"""Dashboard scheduling requests remain bound, atomic, retryable, and observational."""
import json
import http.client
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from codex_backlog.scheduling_control import SchedulingControlBridge, SchedulingControlError
from codex_backlog.dashboard import create_dashboard_server


RUN = "a" * 32
REQUEST_ID = "12345678-1234-4123-8123-123456789abc"


def live(**changes):
    value = {"available": True, "status": "Waiting for ready work", "heartbeat": 1000,
             "heartbeat_interval": 10, "run": RUN, "scheduling_revision": 0,
             "scheduling_request_id": None, "scheduling_mode": "solo", "selected_capacity": 1,
             "effective_capacity": 1, "active_item_count": 0, "scheduling_transition": "applied"}
    value.update(changes)
    return value


def request(**changes):
    value = {"schema_version": 1, "request_id": REQUEST_ID, "expected_run": RUN,
             "expected_revision": 0, "capacity": 2}
    value.update(changes)
    return value


def result(value, **changes):
    receipt = {"schema_version": 1, "request_id": value["request_id"],
               "expected_run": value["expected_run"], "expected_revision": value["expected_revision"],
               "request": value, "status": "applied", "capacity": value["capacity"],
               "mode": "solo" if value["capacity"] == 1 else "parallel", "revision": 1,
               "reason": None, "completed_at": "1002000000000"}
    receipt.update(changes)
    return receipt


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    (tmp_path / "control").mkdir()
    monkeypatch.setattr("codex_backlog.scheduling_control.time.time", lambda: 1001)
    return SchedulingControlBridge(tmp_path)


def test_submit_is_atomic_exclusive_and_identical_retry_is_safe(bridge):
    first = bridge.submit(request(), live())
    assert first == {"status": "submitted", "request": request()}
    assert json.loads((bridge.control_dir / "request.json").read_text()) == request()
    assert not list(bridge.control_dir.glob(".*.tmp"))
    assert bridge.submit(request(), live()) == first
    with pytest.raises(SchedulingControlError) as conflict:
        bridge.submit(request(request_id="abcdefab-cdef-4abc-8def-abcdefabcdef", capacity=3), live())
    assert conflict.value.status == 409


def test_abandoned_temporary_file_does_not_block_a_saved_retry(bridge):
    value = request()
    abandoned = bridge.control_dir / ("." + value["request_id"] + ".tmp")
    abandoned.write_text(json.dumps(value))
    assert bridge.submit(value, live()) == {"status": "submitted", "request": value}
    assert json.loads((bridge.control_dir / "request.json").read_text()) == value
    assert abandoned.exists()  # An unrelated prior process's file is never rewritten or removed.


def test_consumer_accepts_any_canonical_uuid_accepted_by_the_harness(bridge):
    value = request(request_id="01890f47-3a6c-7cc2-98c2-bedf7d6f8a17")
    assert bridge.submit(value, live()) == {"status": "submitted", "request": value}


def test_concurrent_different_requests_never_replace_the_winner(bridge):
    values = [request(), request(request_id="abcdefab-cdef-4abc-8def-abcdefabcdef", capacity=3)]

    def submit(value):
        try:
            return bridge.submit(value, live())["request"]
        except SchedulingControlError as error:
            return error.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(submit, values))
    assert outcomes.count(409) == 1
    winner = next(value for value in outcomes if isinstance(value, dict))
    assert json.loads((bridge.control_dir / "request.json").read_text()) == winner


def test_durable_result_and_accepted_state_recover_before_stale_revision_check(bridge):
    value = request()
    (bridge.control_dir / "result.json").write_text(json.dumps(result(value)))
    recovered = bridge.submit(value, live(scheduling_revision=1))
    assert recovered["status"] == "applied" and recovered["revision"] == 1
    (bridge.control_dir / "result.json").unlink()
    scheduling = {"schema_version": 1, "revision": 1, "capacity": 2, "mode": "parallel",
                  "request": value, "updated_at": "1002000000000"}
    (bridge.control_dir / "scheduling.json").write_text(json.dumps(scheduling))
    assert bridge.submit(value, live(scheduling_revision=1))["status"] == "submitted"


def test_result_identity_must_match_the_retained_harness_request(bridge):
    value = request()
    mismatched = result(value, expected_revision=4)
    (bridge.control_dir / "result.json").write_text(json.dumps(mismatched))
    assert bridge.observe(live())["error"] == "control_records_unavailable"
    with pytest.raises(SchedulingControlError) as unavailable:
        bridge.submit(value, live())
    assert unavailable.value.status == 503


@pytest.mark.parametrize("changes", [
    {"capacity": True}, {"capacity": 0}, {"capacity": 9}, {"expected_revision": -1},
    {"expected_run": "wrong"}, {"request_id": "not-a-uuid"},
])
def test_invalid_or_stale_request_is_rejected_without_a_file(bridge, changes):
    with pytest.raises(SchedulingControlError) as rejected:
        bridge.submit(request(**changes), live())
    assert rejected.value.status in {400, 409}
    assert not (bridge.control_dir / "request.json").exists()


def test_offline_or_unreadable_control_is_not_reported_as_confirmed(bridge):
    stale = live(heartbeat=900)
    observation = bridge.observe(stale)
    assert observation["online"] is False and observation["confirmed"] is None
    with pytest.raises(SchedulingControlError) as unavailable:
        bridge.submit(request(), stale)
    assert unavailable.value.status == 409
    (bridge.control_dir / "result.json").write_text("{")
    assert bridge.observe(live())["error"] == "control_records_unavailable"


def test_http_control_requires_current_same_origin_form(tmp_path, monkeypatch):
    state = tmp_path / "harness-state"
    (state / "control").mkdir(parents=True)
    monkeypatch.setattr("codex_backlog.scheduling_control.time.time", lambda: 1001)
    monkeypatch.setattr("codex_backlog.live_monitor.LiveMonitor.snapshot", lambda self: live())
    collector = lambda *_: {"schema_version": 1, "generated_at": "2026-10-03T12:00:00Z",
                            "items": [], "executions": [], "history": {}, "coverage": {}}
    server = create_dashboard_server(tmp_path, [], tmp_path / "analytics", port=0,
                                     collector=collector, scheduling_control_state_dir=state)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def call(method, path, body=None, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        client.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
        response = client.getresponse()
        value = response.status, json.loads(response.read())
        client.close()
        return value

    try:
        status, snapshot = call("GET", "/api/snapshot")
        assert status == 200 and snapshot["scheduling_control"]["confirmed"]["mode"] == "solo"
        token = snapshot["scheduling_control"]["csrf"]
        headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
                   "X-Scheduling-Token": token}
        assert call("POST", "/api/harness/scheduling", request())[0] == 403
        assert call("POST", "/api/harness/scheduling", request(), {**headers, "Origin": "https://foreign.invalid"})[0] == 403
        status, submitted = call("POST", "/api/harness/scheduling", request(), headers)
        assert status == 202 and submitted == {"status": "submitted", "request": request()}
        assert call("GET", "/api/harness/scheduling")[1]["pending"] == request()
        assert call("POST", "/api/harness/scheduling", request(capacity=3), headers)[0] == 409
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def test_offline_settings_save_retry_edit_and_restart(bridge):
    value = request(expected_run="next", capacity=3)
    assert bridge.submit(value, {})["status"] == "applied"
    observation = bridge.observe({})
    assert observation["confirmed"] is None and observation["online"] is False
    assert observation["saved"]["capacity"] == 3
    (bridge.control_dir / "result.json").unlink()
    assert bridge.submit(value, {})["revision"] == 1
    restarted = SchedulingControlBridge(bridge.state_dir)
    changed = request(expected_run="next", expected_revision=1, capacity=1,
                      request_id="abcdefab-cdef-4abc-8def-abcdefabcdef")
    assert restarted.submit(changed, {})["revision"] == 2
    assert restarted.observe({})["saved"]["capacity"] == 1
    with pytest.raises(SchedulingControlError) as stale:
        bridge.submit(value, {})
    assert stale.value.status == 409


def test_offline_save_before_first_heartbeat_and_control_directory(tmp_path):
    bridge = SchedulingControlBridge(tmp_path)
    assert bridge.observe({})["error"] is None
    assert bridge.submit(request(expected_run="next"), {})["status"] == "applied"


def test_offline_save_cannot_race_scheduler_or_pending_request(bridge):
    import fcntl
    with (bridge.state_dir / "provider-coordination.lock").open("a+") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        with pytest.raises(SchedulingControlError) as active:
            bridge.submit(request(expected_run="next"), {})
        assert active.value.status == 409
    bridge._publish(request())
    value = request(expected_run="next", request_id="abcdefab-cdef-4abc-8def-abcdefabcdef")
    assert bridge.submit(value, {})["status"] == "applied"
    assert not (bridge.control_dir / "request.json").exists()
    old = bridge.submit(request(), {})
    assert old["status"] == "rejected" and old["reason"] == "stopped_run"


def test_offline_save_recovers_crash_after_durable_state(bridge, monkeypatch):
    original = bridge._replace
    def crash(name, value):
        if name == "result.json":
            raise OSError("receipt unavailable")
        original(name, value)
    monkeypatch.setattr(bridge, "_replace", crash)
    value = request(expected_run="next")
    with pytest.raises(SchedulingControlError):
        bridge.submit(value, {})
    assert bridge.submit(value, {})["status"] == "applied"
    assert bridge.observe({})["saved"]["revision"] == 1
