import sqlite3
import subprocess

import pytest

from codex_backlog import status_watchdog as watch
from codex_backlog.notifications import NotificationStore
from codex_backlog.provider import revision


@pytest.mark.parametrize("phase", list(watch.DEADLINES))
def test_temporary_states_have_deadlines(phase):
    item = dict(item_id="example", revision="r", effective_state=phase, modified=10)
    runtime = {}
    if phase == "Applying your answer":
        item.update(effective_state="User Action Required")
    if phase == "Awaiting integration":
        runtime["outcomes"] = {"example": {"status": "success", "time": 20}}
    if phase == "Awaiting resumption":
        item.update(effective_state="Ready", resumption={"next_action": "resume"})
    assert watch.temporary(item, runtime, {("example", "r")}, 30) == phase


@pytest.mark.parametrize(("action", "item_id", "age", "expected"), [
    ("ready", "example", 4, None),
    ("ready", "example", 31, "Starting"),
    ("ready", "other", 4, "Starting"),
    ("decision", "example", 4, "Starting"),
])
def test_starting_deadline_leaves_live_named_preparation_with_the_controller(action, item_id, age, expected):
    item = dict(item_id="example", revision="r", effective_state="Starting")
    runtime = dict(status="Processing work", heartbeat=100 - age, heartbeat_interval=10,
                   agents=[dict(role="access", ready_target=item_id if action == "ready" else None, item=item_id)])
    assert watch.temporary(item, runtime, {}, 100) == expected


def test_exact_preparation_refusal_belongs_to_scheduler_recovery(tmp_path):
    with sqlite3.connect(tmp_path / "dispatch-receipts.sqlite3") as db:
        db.execute("CREATE TABLE receipts(action, item, evidence, state, detail)")
        db.execute("INSERT INTO receipts VALUES ('ready', 'example', 'declined', 'finished', 'preparation_refused')")
    declined = dict(item_id="example", eligible=True, effective_state="Ready", dispatch_revision="declined")
    revised = {**declined, "dispatch_revision": "next"}
    watch._apply_dispatch_status(tmp_path, tmp_path, [declined, revised])
    assert declined["effective_state"] == "Blocked"
    assert not declined["eligible"]
    assert watch.temporary(declined, {}, {}, 100) is None
    assert revised["effective_state"] == "Ready" and revised["eligible"]


def test_restart_timeout_commits_and_reports_once(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-qb", "main", str(repo)], check=True)
    watch.git(repo, "config", "user.email", "test@example.com")
    watch.git(repo, "config", "user.name", "Test")
    path = repo / "backlog/defect-backlog/example.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Example\n\nStatus: Ready\nOwner: Unowned\n")
    watch.git(repo, "add", ".")
    watch.git(repo, "commit", "-qm", "fixture")
    rel = str(path.relative_to(repo))
    item = dict(item_id="example", path=rel, stored_state="Ready", title="Example",
                revision=revision(rel, path.read_bytes()))
    def observe(*args):
        return {"example": ("Awaiting status update", item)} if "Status: Ready" in path.read_text() else {}
    monkeypatch.setattr(watch, "observe", observe)
    notices = NotificationStore(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    for now in [100, 159, 160, 180]:
        monkeypatch.setattr(watch.time, "time", lambda: now)
        db = sqlite3.connect(state / "timers.db")
        db.execute("CREATE TABLE IF NOT EXISTS timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
        watch.check(repo, state, None, db, notices, "main")
        db.close()
        assert ("Status: Blocked" in path.read_text()) == (now >= 160)
    assert watch.git(repo, "rev-list", "--count", "HEAD") == "2"
    assert [n["occurrences"] for n in notices.snapshot()["items"]] == [1]


@pytest.mark.parametrize(("state", "modified", "result", "assigned", "expected"), [
    ("Running", 10, {"status": "success", "time": 20}, True, None),
    ("Accepted", 10, {"status": "success", "time": 20}, False, None),
    ("Ready", 21, {"status": "success", "time": 20}, False, None),
    ("Awaiting Review", 10, {"status": "success", "time": 20}, False, "Awaiting Review"),
    ("Waiting", 10, {"status": "success", "time": 20}, False, None),
    ("Ready", 10, {"status": "success", "time": None}, False, None),
    ("Ready", 10, {"status": "success", "time": 20}, False, "Awaiting integration"),
])
def test_integration_timer_requires_a_current_unassigned_handoff(state, modified, result, assigned, expected):
    item = dict(item_id="a", effective_state=state, modified=modified)
    runtime = {"outcomes": {"a": result}, "assigned_items": ["a"] if assigned else [], "heartbeat": 30}
    assert watch.temporary(item, runtime, {}, 30) == expected


@pytest.mark.parametrize(("runtime_changes", "expected"), [
    ({"agents": [{"role": "merge", "item": "review", "status": "Working"}]}, None),
    ({"agents": [{"role": "merge", "item": "other", "status": "Working"}]}, "Awaiting Review"),
    ({"agents": [{"role": "development", "item": "review", "status": "Working"}],
      "assigned_items": ["review"]}, "Awaiting Review"),
    ({"agents": [{"role": "merge", "item": "review", "status": "Working"}],
      "heartbeat": -1}, "Awaiting Review"),
    ({"agents": [{"role": "merge", "item": "review", "status": "Working"}],
      "status": "Stopped"}, "Awaiting Review"),
    ({"agents": []}, "Awaiting Review"),
])
def test_review_timer_belongs_only_to_a_healthy_exact_item_merge(runtime_changes, expected):
    item = {"item_id": "review", "effective_state": "Awaiting Review", "modified": 10}
    runtime = {"status": "Processing work", "heartbeat": 30, "heartbeat_interval": 10,
               **runtime_changes}

    assert watch.temporary(item, runtime, {}, 30) == expected


@pytest.mark.parametrize("phase", ["Awaiting integration", "Awaiting status update", "Awaiting Review"])
@pytest.mark.parametrize("condition", ["live", "unrelated", "stale", "stopped", "stopping", "missing", "finished", "no-heartbeat"])
def test_delivery_deadline_requires_absence_of_a_current_merge(phase, condition):
    item = {"item_id": "example", "effective_state": phase, "stored_state": "Running", "modified": 10}
    worker = {"role": "merge", "item": "example", "status": "Working", "id": "a" * 32}
    runtime = {"status": "Processing work", "heartbeat": 100, "heartbeat_interval": 10,
               "agents": [worker]}
    if phase == "Awaiting integration":
        item["effective_state"] = "Running"
        runtime["outcomes"] = {"example": {"status": "success", "time": 20}}
    if condition == "unrelated":
        worker["item"] = "other"
    elif condition == "stale":
        runtime["heartbeat"] = 60
    elif condition in {"stopped", "stopping"}:
        runtime["status"] = condition.title()
    elif condition == "missing":
        runtime["agents"] = []
    elif condition == "finished":
        worker["status"] = "Finished"
    elif condition == "no-heartbeat":
        runtime.pop("heartbeat")
    assert watch.temporary(item, runtime, {}, 100) == (None if condition == "live" else phase)


@pytest.mark.parametrize(("state", "phase"), [
    ("Starting", "Starting"), ("Running", None),
    ("Execution unconfirmed", "Execution unconfirmed"), ("Stalled", "Stalled"),
    ("Ready", "Awaiting resumption"),
])
def test_merge_does_not_suppress_startup_or_execution_recovery(state, phase):
    item = {"item_id": "example", "effective_state": state, "modified": 10,
            "resumption": {"next_action": "resume"}}
    runtime = {"status": "Processing work", "heartbeat": 100,
               "agents": [{"role": "merge", "item": "example", "status": "Working"}]}
    assert watch.temporary(item, runtime, {}, 100) == phase


def test_review_timer_clears_for_live_merge_and_restarts_when_it_disappears(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-qb", "main", str(repo)], check=True)
    state = tmp_path / "state"
    state.mkdir()
    notices = NotificationStore(tmp_path / "analytics")
    item = {"item_id": "review", "title": "Review", "revision": "current"}
    observations = iter(({}, {"review": ("Awaiting Review", item)}))
    monkeypatch.setattr(watch, "observe", lambda *args: next(observations))
    times = iter((50, 100))
    monkeypatch.setattr(watch.time, "time", lambda: next(times))

    with sqlite3.connect(state / "timers.db") as db:
        db.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
        db.execute("INSERT INTO timers VALUES('review','Awaiting Review',10)")
        watch.check(repo, state, None, db, notices, "main")
        assert db.execute("SELECT * FROM timers").fetchall() == []
        watch.check(repo, state, None, db, notices, "main")
        assert db.execute("SELECT item, phase, started FROM timers").fetchall() == [
            ("review", "Awaiting Review", 100.0)
        ]


def test_deadline_can_publish_blocked_in_place_with_a_missing_series(tmp_path):
    subprocess.run(["git", "init", "-qb", "main", str(tmp_path)], check=True)
    watch.git(tmp_path, "config", "user.email", "fixture@example.invalid")
    watch.git(tmp_path, "config", "user.name", "Watchdog fixture")
    source = "backlog/running/assigned.md"
    path = tmp_path / source
    path.parent.mkdir(parents=True)
    series = "backlog/defect-backlog/series/index.md"
    path.write_text("# Assigned\nStatus: Running\nType: Defect\nProvider: file\n"
                    f"Work Item ID: assigned\nSeries: {series}\n")
    watch.git(tmp_path, "add", ".")
    watch.git(tmp_path, "commit", "-qm", "Running assignment")
    item = {"path": source, "item_id": "assigned", "stored_state": "Running",
            "series": series, "revision": revision(source, path.read_bytes())}
    assert watch.publish(tmp_path, item, "Execution unconfirmed", 10, "main")
    assert "Status: Blocked" in path.read_text()
    assert not watch.publish(tmp_path, item, "Execution unconfirmed", 10, "main")
    assert watch.git(tmp_path, "rev-list", "--count", "HEAD") == "2"


def test_deadline_records_the_matching_preparation_and_workspace_check_once(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from codex_backlog.provider import material_revision

    subprocess.run(["git", "init", "-qb", "main", str(tmp_path)], check=True)
    watch.git(tmp_path, "config", "user.email", "test@example.invalid")
    watch.git(tmp_path, "config", "user.name", "Watchdog test")
    item = tmp_path / "backlog/defect-backlog/example.md"
    item.parent.mkdir(parents=True)
    item.write_text("# Pilot\nStatus: Ready\nType: Defect\nProvider: file\nWork Item ID: example\n")
    watch.git(tmp_path, "add", "backlog")
    watch.git(tmp_path, "commit", "-qm", "Save the current pilot")
    state = tmp_path / "state"
    state.mkdir()
    version = material_revision(item.read_text())
    reason = f"Interrupted preparation {version}: the assigned branch was renamed. token=private-test-value"
    with sqlite3.connect(state / "dispatch-receipts.sqlite3") as scheduler:
        scheduler.execute("CREATE TABLE receipts(action,item,evidence,state,detail,skip_reason)")
        scheduler.executemany("INSERT INTO receipts VALUES (?,?,?,?,?,?)", [
            ("ready", "example", version, "checking", None, reason),
            ("reconcile", "example", reason, "finished", "The old branch no longer exists.", None),
            ("ready", "example", "older-version", "checking", None, "Unrelated old incident."),
            ("reconcile", "other", reason, "finished", "Another item's private result.", None),
        ])
    monitor = SimpleNamespace(snapshot=lambda: {})
    notices = NotificationStore(tmp_path / "analytics")
    with sqlite3.connect(state / "timers.db") as timers:
        timers.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
        for now in (100, 160, 280):
            monkeypatch.setattr(watch.time, "time", lambda: now)
            watch.check(tmp_path, state, monitor, timers, notices, "main")
    saved = watch.git(tmp_path, "show", "HEAD:backlog/defect-backlog/example.md")
    assert "Status: Blocked" in saved and "exceeded its 60-second deadline" in saved
    assert "the assigned branch was renamed." in saved and "The old branch no longer exists." in saved
    assert "private-test-value" not in saved and "[redacted]" in saved
    assert version not in saved and "old incident" not in saved and "private result" not in saved
    assert watch.git(tmp_path, "rev-list", "--count", "HEAD") == "2"
    assert [notice["occurrences"] for notice in notices.snapshot()["items"]] == [1]


def test_watchdog_restart_with_busy_item_preserves_new_state_and_expires_other_item(tmp_path):
    import fcntl
    import hashlib
    import sys
    import time
    from contextlib import closing
    from types import SimpleNamespace

    repo = tmp_path / "project"
    subprocess.run(["git", "init", "-qb", "main", str(repo)], check=True)
    watch.git(repo, "config", "user.name", "Fixture")
    watch.git(repo, "config", "user.email", "fixture@example.invalid")
    queue = repo / "backlog/defect-backlog"
    queue.mkdir(parents=True)
    state = tmp_path / "run"
    (state / "item-locks").mkdir(parents=True)
    notices = NotificationStore(tmp_path / "analytics")
    for key in ("busy", "independent"):
        (queue / f"{key}.md").write_text(f"# {key}\nStatus: Starting\nType: Defect\nProvider: file\nWork Item ID: {key}\n")
    watch.git(repo, "add", "backlog")
    watch.git(repo, "commit", "-qm", "Admit two independent items")
    observations = watch.observe(repo, state, SimpleNamespace(snapshot=lambda: {}), notices)
    with closing(sqlite3.connect(state / "status-deadlines.sqlite")) as db, db:
        db.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL, generation TEXT)")
        db.executemany("INSERT INTO timers VALUES (?,'Starting',?,?)",
                       [(key, time.time() - 301, observations[key][1]["deadline_generation"])
                        for key in ("busy", "independent")])

    first_pass = tmp_path / "watchdog-checked"
    def launch():
        first_pass.unlink(missing_ok=True)
        # Observe a real pass without using notification timestamps as a heartbeat.
        script = ("from codex_backlog import status_watchdog as w\n"
                  "from pathlib import Path\n"
                  "check=w.check\n"
                  "def record(*args):\n"
                  "    check(*args)\n"
                  f"    Path({str(first_pass)!r}).touch()\n"
                  "w.check=record\nw.main()")
        return subprocess.Popen([sys.executable, "-c", script, "--repo", str(repo),
                                 "--state", str(state), "--branch", "main", "--analytics", str(tmp_path / "analytics")])
    def until(proc, check):
        end = time.monotonic() + 25
        while not check():
            assert proc.poll() is None and time.monotonic() < end, notices.snapshot()
            time.sleep(.03)
    def stop(proc):
        proc.terminate()
        proc.wait(timeout=5)

    busy = queue / "busy.md"
    with (state / "item-locks" / hashlib.sha256(b"busy").hexdigest()).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        proc = launch()
        try:
            until(proc, lambda: "Status: Blocked" in (queue / "independent.md").read_text())
        finally:
            stop(proc)
        assert "Status: Starting" in busy.read_text()
        original = {n["source"]: n["id"] for n in notices.snapshot()["items"]}
        assert len(original) == 2
        proc = launch()
        try:
            until(proc, first_pass.is_file)
            busy.write_text(busy.read_text().replace("Status: Starting", "Status: Completed"))
            watch.git(repo, "add", str(busy))
            watch.git(repo, "commit", "-qm", "Publish newer completion while timeout waits")
            fcntl.flock(lock, fcntl.LOCK_UN)
            until(proc, lambda: any(n["resolved_at"] for n in notices.snapshot()["items"] if ".busy." in n["source"]))
        finally:
            stop(proc)
    assert "Status: Completed" in watch.git(repo, "show", "HEAD:backlog/defect-backlog/busy.md")
    assert "Block busy" not in watch.git(repo, "log", "--format=%s")
    rows = notices.snapshot()["items"]
    assert {n["source"]: n["id"] for n in rows} == original and all(n["occurrences"] == 1 for n in rows)


@pytest.mark.parametrize("change", ["invocation", "instructions", "run", "handoff"])
def test_timer_generation_restarts_across_restart_and_rejects_stale_publication(tmp_path, monkeypatch, change):
    from types import SimpleNamespace

    subprocess.run(["git", "init", "-qb", "main", str(tmp_path)], check=True)
    state = tmp_path / "state"
    state.mkdir()
    notices = NotificationStore(tmp_path / "analytics")
    row = {"item_id": "example", "title": "Example", "active": True, "stored_state": "Starting",
           "effective_state": "Starting", "revision": "unchanged", "dispatch_revision": "instructions-1",
           "modified": 0}
    runtime = {"run": "run-1", "status": "Stopped", "heartbeat": 100,
               "outcomes": {"example": {"status": "failed", "time": 1, "invocation": "old"}},
               "agents": [{"item": "example", "role": "development", "id": "a" * 32}]}
    monitor = SimpleNamespace(snapshot=lambda: runtime)
    monkeypatch.setattr(watch, "inventory", lambda *args, **kwargs: {"errors": [], "items": [dict(row)]})
    monkeypatch.setattr(watch, "_apply_dispatch_status", lambda *args: None)
    monkeypatch.setattr(watch, "development_results", lambda *args: runtime["outcomes"])
    monkeypatch.setattr(watch, "pending_decisions", lambda *args: {})
    now = 100
    monkeypatch.setattr(watch.time, "time", lambda: now)
    old = watch.observe(tmp_path, state, monitor, notices)["example"][1]
    with sqlite3.connect(state / "timers.db") as db:
        # A legacy row must not donate its already-expired age to a new binding.
        db.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
        db.execute("INSERT INTO timers VALUES('example','Starting',1)")
        watch.check(tmp_path, state, monitor, db, notices, "main")
        assert db.execute("SELECT started FROM timers").fetchone() == (100,)
    now = 200
    if change == "invocation":
        runtime["agents"][0]["id"] = "b" * 32
    elif change == "instructions":
        row["dispatch_revision"] = "instructions-2"
    elif change == "handoff":
        runtime["outcomes"]["example"]["invocation"] = "new"
    else:
        runtime["run"] = "run-2"
    # Same provider revision and phase; changed authority still rejects a stale write.
    assert watch.expire(tmp_path, state, monitor, notices, "example", "Starting", old, 1, "main") == (
        "The item changed. The harness will check its current status.")
    with sqlite3.connect(state / "timers.db") as db:
        watch.check(tmp_path, state, monitor, db, notices, "main")
        assert db.execute("SELECT started FROM timers").fetchone() == (200,)
        now = 300
        runtime["heartbeat"] = 300
        watch.check(tmp_path, state, monitor, db, notices, "main")
        assert db.execute("SELECT started FROM timers").fetchone() == (200,)
    assert notices.snapshot()["items"] == []


def test_merge_appearing_under_write_lock_prevents_publication(tmp_path, monkeypatch):
    from types import SimpleNamespace
    subprocess.run(["git", "init", "-qb", "main", str(tmp_path)], check=True)
    state = tmp_path / "state"
    state.mkdir()
    notices = NotificationStore(tmp_path / "analytics")
    row = {"item_id": "example", "title": "Example", "active": True, "stored_state": "Ready",
           "effective_state": "Awaiting status update", "revision": "unchanged", "modified": 0}
    runtime = {"status": "Processing work", "heartbeat": 100, "agents": []}
    monitor = SimpleNamespace(snapshot=lambda: runtime)
    monkeypatch.setattr(watch, "inventory", lambda *args, **kwargs: {"errors": [], "items": [dict(row)]})
    monkeypatch.setattr(watch, "_apply_dispatch_status", lambda *args: None)
    monkeypatch.setattr(watch, "development_results", lambda *args: {})
    monkeypatch.setattr(watch, "pending_decisions", lambda *args: {})
    monkeypatch.setattr(watch.time, "time", lambda: 100)
    old = watch.observe(tmp_path, state, monitor, notices)["example"][1]
    runtime["agents"] = [{"role": "merge", "item": "example", "status": "Working", "id": "a" * 32}]
    assert watch.expire(tmp_path, state, monitor, notices, "example", "Awaiting status update", old, 1, "main")
    assert watch.observe(tmp_path, state, monitor, notices) == {}


def test_changed_handoff_gets_fresh_execution_recovery_context(tmp_path, monkeypatch):
    from types import SimpleNamespace
    row = {"item_id": "example", "active": True, "stored_state": "Running", "effective_state": "Running",
           "revision": "new", "dispatch_revision": "new", "modified": 0}
    outcome = {"status": "success", "time": 1, "durable": True, "accepted_revision": "old"}
    monkeypatch.setattr(watch, "inventory", lambda *args, **kwargs: {"errors": [], "items": [dict(row)]})
    monkeypatch.setattr(watch, "_apply_dispatch_status", lambda *args: None)
    monkeypatch.setattr(watch, "development_results", lambda *args: {"example": outcome})
    monkeypatch.setattr(watch, "pending_decisions", lambda *args: {})
    result = watch.observe(tmp_path, tmp_path, SimpleNamespace(snapshot=lambda: {}), None)["example"]
    assert result[0] == "Execution unconfirmed"
    assert "phase_started" not in result[1]
    assert "authority over the current instructions" in result[1]["deadline_context"]
    assert result[1]["timeout_evidence"]["result"] == "unavailable"
    # A newly accepted live worker owns its execution even while an old success is retained.
    assert watch.temporary(row, {"heartbeat": 100, "assigned_items": ["example"],
                                "outcomes": {"example": outcome}}, {}, 100) is None


@pytest.mark.parametrize("state", ["Ready", "Running"])
@pytest.mark.parametrize("status", ["Stopped", "Processing work"])
def test_stale_harness_assignment_never_expires_persisted_lifecycle(state, status):
    item = dict(item_id="example", revision="r", effective_state=state, stored_state=state)
    runtime = dict(status=status, heartbeat=10, heartbeat_interval=10, assigned_items=["example"],
                   agents=[dict(role="development", item="example")])
    assert watch.temporary(item, runtime, {}, 10000) is None
