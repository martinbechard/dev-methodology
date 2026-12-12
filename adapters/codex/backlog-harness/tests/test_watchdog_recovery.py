"""Exercise deadline publication and restart using the actual file tracker and Git."""
from contextlib import closing
import fcntl
from hashlib import sha256
import sqlite3

import pytest

from codex_backlog import status_watchdog as watchdog
from codex_backlog.notifications import NotificationStore


class IdleRunner:
    def snapshot(self):
        return {"agents": []}


@pytest.mark.parametrize("obstacle", ["item lock", "commit rejected"])
@pytest.mark.parametrize("completed_while_waiting", [True, False])
def test_overdue_neighbor_progresses_across_restart(tmp_path, monkeypatch, obstacle, completed_while_waiting):
    repo = tmp_path / "repo"
    repo.mkdir()
    watchdog.git(repo, "init", "-qb", "main")
    watchdog.git(repo, "config", "user.email", "fixture@example.invalid")
    watchdog.git(repo, "config", "user.name", "Deadline test")
    folder = repo / "backlog/defect-backlog"
    folder.mkdir(parents=True)
    for key in ("a", "b"):
        (folder / f"{key}.md").write_text(
            f"# {key}\n\nStatus: Starting\nType: Defect\nProvider: file\nWork Item ID: {key}\n"
        )
    watchdog.git(repo, "add", ".")
    watchdog.git(repo, "commit", "-qm", "Start two items")
    state = tmp_path / "state"
    state.mkdir()
    notices = NotificationStore(tmp_path / "analytics")

    def check(now):
        monkeypatch.setattr(watchdog.time, "time", lambda: now)
        with closing(sqlite3.connect(state / "timers.db")) as db:
            db.execute("CREATE TABLE IF NOT EXISTS timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
            watchdog.check(repo, state, IdleRunner(), db, notices, "main")
            return dict(db.execute("SELECT item, started FROM timers"))

    assert check(100) == {"a": 100, "b": 100}
    locks = state / "item-locks"
    locks.mkdir(exist_ok=True)
    hook = repo / ".git/hooks/pre-commit"
    with (locks / sha256(b"a").hexdigest()).open("a") as held:
        if obstacle == "item lock":
            fcntl.flock(held, fcntl.LOCK_EX)
        else:
            hook.write_text("#!/bin/sh\n! git diff --cached --name-only | grep -qx backlog/defect-backlog/a.md\n")
            hook.chmod(0o755)
        publish = watchdog.publish

        def stop_after_commit(repo, item, phase, started, branch):
            committed = publish(repo, item, phase, started, branch)
            if committed and item["item_id"] == "b":
                raise SystemExit("Stopped after the Git commit")
            return committed

        with monkeypatch.context() as patch:
            patch.setattr(watchdog, "publish", stop_after_commit)
            with pytest.raises(SystemExit):
                check(401)
        assert len(notices.snapshot()["items"]) == 2
        for now in (430, 460):
            assert check(now) == {"a": 100}
            assert "Status: Blocked" in watchdog.git(repo, "show", "HEAD:backlog/defect-backlog/b.md")
            assert "Status: Starting" in watchdog.git(repo, "show", "HEAD:backlog/defect-backlog/a.md")
        hook.unlink(missing_ok=True)
        path = folder / "a.md"
        if completed_while_waiting:
            path.write_text(path.read_text().replace("Status: Starting", "Status: Completed"))
            watchdog.git(repo, "commit", "-qm", "Developer completed a", "--", str(path))
    assert check(500) == {}
    final_state = "Completed" if completed_while_waiting else "Blocked"
    assert f"Status: {final_state}" in watchdog.git(repo, "show", "HEAD:backlog/defect-backlog/a.md")
    assert watchdog.git(repo, "rev-list", "--count", "HEAD") == "3"
    entries = notices.snapshot()["items"]
    assert {entry["source"]: entry["occurrences"] for entry in entries} == {
        "deadline.a.100": 1, "deadline.b.100": 1,
    }
    if completed_while_waiting:
        assert next(entry for entry in entries if entry["source"] == "deadline.a.100")["resolved_at"]


@pytest.mark.parametrize("result", [None, "{", '{"status":"unknown"}'])
def test_interrupted_answer_only_affects_its_bound_revision(tmp_path, result):
    import json

    folder = tmp_path / ".agent-ops/dashboard-decisions"
    saved = folder / "saved"
    saved.mkdir(parents=True)
    request = {"project": str(tmp_path), "item_id": "choose", "observed": {"revision": "r1"},
               "decision": {"kind": "answer", "answer": "Use the older release."}}
    (saved / "request.json").write_text(json.dumps(request))
    if result is not None:
        (saved / "result.json").write_text(result)
    damaged = folder / "unrelated"
    damaged.mkdir()
    (damaged / "result.json").write_text("{")
    notices = NotificationStore(tmp_path / "analytics")
    for _ in range(2):
        pending = watchdog.pending_decisions(tmp_path, notices)
        assert ("choose", "r1") in pending and ("choose", "r2") not in pending
        assert watchdog.temporary({"effective_state": "Starting", "item_id": "other"}, {}, pending, 100) == "Starting"
    warnings = notices.snapshot()["items"]
    assert len(warnings) == warnings[0]["occurrences"] == 1
    (saved / "result.json").write_text('{"status":"applied"}')
    (damaged / "result.json").unlink()
    assert not watchdog.pending_decisions(tmp_path, notices)
    assert notices.snapshot()["items"][0]["resolved_at"]


@pytest.mark.parametrize("queue", ["defect-backlog", "user-action-required"])
@pytest.mark.parametrize("newer_completion", [False, True])
def test_process_death_before_timeout_commit_recovers_once(tmp_path, queue, newer_completion):
    import json
    import os
    from pathlib import Path
    import signal
    import subprocess
    import sys
    import time

    from codex_backlog.provider import revision

    repo = tmp_path / "project"
    repo.mkdir()
    watchdog.git(repo, "init", "-qb", "main")
    watchdog.git(repo, "config", "user.email", "fixture@example.invalid")
    watchdog.git(repo, "config", "user.name", "Deadline test")
    rel = f"backlog/{queue}/repair.md"
    path = repo / rel
    path.parent.mkdir(parents=True)
    moves = queue == "user-action-required"
    status = "User Action Required" if moves else "Starting"
    phase = "Applying your answer" if moves else "Starting"
    path.write_text(f"# Repair\n\nStatus: {status}\nType: Defect\nProvider: file\nWork Item ID: repair\n")
    if moves:
        index = repo / "backlog/defect-backlog/index.md"
        index.parent.mkdir()
        index.write_text("# Series\n\n[Repair](../user-action-required/repair.md)\n")
        path.write_text(path.read_text() + "Series: backlog/defect-backlog/index.md\n")
    (repo / ".gitignore").write_text(".agent-ops/\n")
    watchdog.git(repo, "add", ".")
    watchdog.git(repo, "commit", "-qm", "Fixture")
    unrelated = repo / "other.txt"
    unrelated.write_text("Independent staged edit\n")
    watchdog.git(repo, "add", "other.txt")
    if moves:
        job = repo / ".agent-ops/dashboard-decisions/saved"
        job.mkdir(parents=True)
        (job / "request.json").write_text(json.dumps({
            "project": str(repo), "observed": {"revision": revision(rel, path.read_bytes())},
            "item_id": "repair", "decision": {"kind": "answer", "answer": "Proceed"},
        }))
    state = tmp_path / "runner"
    state.mkdir()
    with closing(sqlite3.connect(state / "timers.db")) as db, db:
        db.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
        watchdog.check(repo, state, watchdog.LiveMonitor(repo, state), db,
                       watchdog.NotificationStore(tmp_path / "analytics"), "main")
        db.execute("UPDATE timers SET started=? WHERE item='repair' AND phase=?",
                   (time.time() - 301, phase))
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text('#!/bin/sh\nkill -KILL "$WATCHDOG_TEST_PID"\nexit 1\n')
    hook.chmod(0o755)
    run_pass = """
import os, sys, sqlite3
from pathlib import Path
from codex_backlog import status_watchdog as w
repo,state,analytics=map(Path,sys.argv[1:])
os.environ['WATCHDOG_TEST_PID']=str(os.getpid())
with sqlite3.connect(state/'timers.db') as db:
    w.check(repo,state,w.LiveMonitor(repo,state),db,w.NotificationStore(analytics),'main')
"""
    adapter = str(Path(watchdog.__file__).resolve().parents[1])
    environment = {**os.environ, "PYTHONPATH": adapter}
    command = [sys.executable, "-c", run_pass, str(repo), str(state), str(tmp_path/"analytics")]
    assert subprocess.run(command, env=environment, timeout=10).returncode == -signal.SIGKILL
    assert watchdog.git(repo, "rev-list", "--count", "HEAD") == "1"
    hook.unlink()
    target = "backlog/blocked/repair.md" if moves else rel
    if newer_completion:
        # Publish a later result while the interrupted update is still pending.
        latest = repo / target
        latest.write_text(latest.read_text().replace("Status: Blocked", "Status: Completed"))
        paths = [target, rel, str(index.relative_to(repo))] if moves else [target]
        watchdog.git(repo, "add", "-u", "--", target)
        watchdog.git(repo, "commit", "--only", "-qm", "Developer completed repair", "--", *paths)
    for _ in range(2):
        subprocess.run(command, env=environment, timeout=10, check=True)
    expected = "Completed" if newer_completion else "Blocked"
    assert f"Status: {expected}" in watchdog.git(repo, "show", "HEAD:" + target)
    if moves:
        assert "../blocked/repair.md" in watchdog.git(repo, "show", "HEAD:" + str(index.relative_to(repo)))
    assert watchdog.git(repo, "rev-list", "--count", "HEAD") == "2"
    assert watchdog.git(repo, "status", "--porcelain") == "A  other.txt"
    assert [r["occurrences"] for r in NotificationStore(tmp_path/"analytics").snapshot()["items"]] == [1]
