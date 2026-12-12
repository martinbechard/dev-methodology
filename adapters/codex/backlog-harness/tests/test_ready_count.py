"""Count command shares dashboard eligibility and never repairs provider records."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

from codex_backlog.provider import inventory
from codex_backlog import file_work_item_provider, lifecycle_snapshot

SCRIPT = Path(__file__).resolve().parents[1] / "ready-count.py"
SPEC = importlib.util.spec_from_file_location("ready_count_command", SCRIPT)
COMMAND = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMMAND)


def record(root, name, status="Ready", folder="feature-backlog", extra=""):
    path = root / "backlog" / folder / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {name}\nStatus: {status}\nProvider: file\nWork Item ID: {name}\n{extra}\n## Summary\nWork.\n")
    return path


def request(**changes):
    return {"epic": None, "outside": False, "excluded": [], "layout": "status-field",
            "paths": ["backlog/feature-backlog"], **changes}


def run(root, payload):
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=root, input=json.dumps(payload),
                          text=True, capture_output=True, check=False)


def test_dependency_and_series_waits_match_dashboard_without_writes(tmp_path):
    record(tmp_path, "held-parent", "Holding")
    record(tmp_path, "child-item", extra="\n## Dependencies\nheld-parent. Must complete first.\n")
    record(tmp_path, "first-item", "User Action Required", extra="Series: backlog/feature-backlog/index.md")
    record(tmp_path, "second-item", extra="Series: backlog/feature-backlog/index.md")
    (tmp_path / "backlog/feature-backlog/index.md").write_text(
        "# Series\n## Required Order\n1. [First](first-item.md)\n2. [Second](second-item.md)\n")
    before = {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert inventory(tmp_path)["eligible"] == []
    result = run(tmp_path, request())
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"ready_count": 0}
    assert not result.stderr
    assert before == {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_scope_exclusion_overlap_and_dependency_outside_requested_paths(tmp_path):
    record(tmp_path, "done-parent", "Completed", folder="completed-backlog")
    record(tmp_path, "inside-item", folder="feature-backlog/epic", extra="\n## Dependencies\ndone-parent.\n")
    record(tmp_path, "outside-item")
    record(tmp_path, "other-queue", folder="defect-backlog")
    record(tmp_path, "active-item", "Running")
    assert COMMAND.ready_count(tmp_path, request()) == 2
    assert COMMAND.ready_count(tmp_path, request(paths=["backlog/feature-backlog", str(tmp_path / "backlog/feature-backlog/epic")])) == 2
    assert COMMAND.ready_count(tmp_path, request(epic="backlog/feature-backlog/epic")) == 1
    assert COMMAND.ready_count(tmp_path, request(epic="backlog/feature-backlog/epic", outside=True)) == 1
    absolute_epic = str(tmp_path / "backlog/feature-backlog/epic")
    assert COMMAND.ready_count(tmp_path, request(epic=absolute_epic)) == 1
    assert COMMAND.ready_count(tmp_path, request(epic=absolute_epic, outside=True)) == 1
    with pytest.raises(ValueError, match="within the project"):
        COMMAND.ready_count(tmp_path, request(epic=str(tmp_path.parent)))
    assert COMMAND.ready_count(tmp_path, request(excluded=["outside-item", "inside-item"])) == 0
    assert COMMAND.ready_count(tmp_path, request(paths=["backlog/defect-backlog"])) == 1


def test_item_scoped_dependency_error_preserves_unrelated_count(tmp_path):
    record(tmp_path, "eligible-item")
    record(tmp_path, "bad-item", extra="\n## Dependencies\nmissing-item.\n")
    result = run(tmp_path, request())
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"ready_count": 1}


@pytest.mark.parametrize("problem", ["missing", "unreadable", "wrong-order", "unreadable-queue-index"])
def test_broken_series_only_stops_its_members(tmp_path, problem):
    relative = "backlog/feature-backlog/index.md" if problem == "unreadable-queue-index" else "delivery-order.md"
    index = tmp_path / relative
    index.parent.mkdir(parents=True, exist_ok=True)
    if problem.startswith("unreadable"):
        index.write_bytes(b"\xff")
    elif problem == "wrong-order":
        index.write_text("# Series\n## Required Order\n1. [Other](other.md)\n")
    record(tmp_path, "bad-item", extra=f"Series: {relative}")
    record(tmp_path, "dependent-item", extra="\n## Dependencies\nbad-item.\n")
    record(tmp_path, "healthy-ready")
    record(tmp_path, "healthy-blocked", status="Blocked")
    snapshot = inventory(tmp_path)
    assert snapshot["global_errors"] == []
    states = {item["item_id"]: item["effective_state"] for item in snapshot["items"]}
    assert states == {"bad-item":"Blocked", "dependent-item":"Waiting",
                      "healthy-ready":"Ready", "healthy-blocked":"Blocked"}
    assert "series" in snapshot["scheduling_issues"]["bad-item"]
    assert json.loads(run(tmp_path, request()).stdout) == {"ready_count": 1}
    assert json.loads(run(tmp_path, request(action="blocked_count")).stdout) == {"blocked_count": 2}
    assert json.loads(run(tmp_path, {"action":"item_status", "item_id":"healthy-blocked"}).stdout) == {"item_status":"Blocked"}
    events = json.loads(run(tmp_path, request(action="dispatch_events")).stdout)["dispatch_events"]
    assert {(action, key) for action, key, _ in events} == {
        ("ready", "healthy-ready"), ("unblock", "healthy-blocked"), ("unblock", "bad-item")}

    count, rows = file_work_item_provider.count_eligible(tmp_path, request(), blocked=True, state_dir=tmp_path)
    assert count == 2
    version = next(version for action, key, version in events if key == "bad-item")
    assert next(row["revision"] for row in rows if row["id"] == "bad-item") == version


@pytest.mark.parametrize("payload", [None, {}, request(outside=1), request(excluded="one"),
    request(excluded=[None]), request(paths=[]), request(paths=["missing"]),
    request(paths=["."]), request(epic="missing"), request(epic="/"),
    request(epic=2), request(unknown=True), request(action="waiting_count"),
    request(layout="status-folders"), request(layout=None)])
def test_invalid_input_fails_without_inventing_zero(tmp_path, payload):
    record(tmp_path, "valid-item")
    result = run(tmp_path, payload)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "Ready count failed" in result.stderr


def test_empty_existing_queue_and_unreadable_observation(tmp_path, monkeypatch):
    (tmp_path / "backlog/feature-backlog").mkdir(parents=True)
    assert COMMAND.ready_count(tmp_path, request()) == 0

    def fail(_, **kwargs):
        raise PermissionError("cannot read provider")

    monkeypatch.setattr(file_work_item_provider, "inventory", fail)
    with pytest.raises(PermissionError, match="cannot read provider"):
        COMMAND.ready_count(tmp_path, request())


def test_invalid_utf8_and_json_are_errors(tmp_path):
    path = record(tmp_path, "bad-item")
    path.write_bytes(b"\xff")
    result = run(tmp_path, request())
    assert result.returncode != 0 and result.stdout == ""
    result = subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path, input="{",
                            text=True, capture_output=True, check=False)
    assert result.returncode != 0 and result.stdout == ""


def test_directory_scan_failure_is_not_an_empty_count(tmp_path, monkeypatch):
    record(tmp_path, "valid-item")

    def fail_walk(root, *, onerror):
        onerror(PermissionError("directory scan denied"))

    monkeypatch.setattr(file_work_item_provider.os, "walk", fail_walk)
    with pytest.raises(PermissionError, match="directory scan denied"):
        COMMAND.ready_count(tmp_path, request())


def test_count_entrypoint_delegates_scope_to_shared_factory(tmp_path, monkeypatch):
    payload = request()

    class Provider:
        def ready_count(self, observed):
            assert observed is payload
            return 3

    def factory(repository, settings):
        assert repository == tmp_path and settings == {"type": "file"}
        return Provider()

    monkeypatch.setattr(COMMAND, "configured_provider", factory)
    assert COMMAND.ready_count(tmp_path, payload) == 3


def test_blocked_count_uses_stored_lifecycle_and_is_read_only(tmp_path):
    record(tmp_path, "blocked-parent", "Blocked")
    record(tmp_path, "dependent-item", extra="\n## Dependencies\nblocked-parent.\n")
    for state in ("Ready", "Running", "Holding", "User Action Required", "Completed", "Failed", "Abandoned"):
        record(tmp_path, state.lower().replace(" ", "-"), state)
    before = {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = run(tmp_path, request(action="blocked_count"))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"blocked_count": 1}
    assert not result.stderr
    assert COMMAND.ready_count(tmp_path, request()) == 1
    assert before == {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_blocked_count_scope_and_exclusions(tmp_path):
    record(tmp_path, "inside-item", "Blocked", folder="feature-backlog/epic")
    record(tmp_path, "outside-item", "Blocked")
    record(tmp_path, "other-item", "Blocked", folder="defect-backlog")
    assert COMMAND.blocked_count(tmp_path, request()) == 2
    assert COMMAND.blocked_count(tmp_path, request(epic="backlog/feature-backlog/epic")) == 1
    assert COMMAND.blocked_count(tmp_path, request(epic="backlog/feature-backlog/epic", outside=True)) == 1
    assert COMMAND.blocked_count(tmp_path, request(excluded=["inside-item", "outside-item"])) == 0
    assert COMMAND.blocked_count(tmp_path, request(paths=["backlog/feature-backlog", "backlog/feature-backlog/epic"])) == 2
    assert COMMAND.blocked_count(tmp_path, request(paths=[str(tmp_path / "backlog/defect-backlog")])) == 1
    (tmp_path / "backlog/analysis-backlog").mkdir()
    assert COMMAND.blocked_count(tmp_path, request(paths=["backlog/analysis-backlog"])) == 0


@pytest.mark.parametrize("changes", [dict(action="unknown"), dict(action=None),
    dict(action="blocked_count", outside=1), dict(action="blocked_count", paths=[]),
    dict(action="blocked_count", excluded="one"), dict(action="blocked_count", layout="status-folders"),
    dict(action="blocked_count", extra=True)])
def test_invalid_blocked_requests_fail_without_count(tmp_path, changes):
    record(tmp_path, "blocked-item", "Blocked")
    result = run(tmp_path, request(**changes))
    assert result.returncode != 0
    assert result.stdout == ""


def test_blocked_count_keeps_item_scoped_dependency_error_and_read_failure_is_not_zero(tmp_path, monkeypatch):
    record(tmp_path, "bad-item", "Blocked", extra="\n## Dependencies\nmissing-item.\n")
    result = run(tmp_path, request(action="blocked_count"))
    assert result.returncode == 0 and json.loads(result.stdout) == {"blocked_count": 1}

    def fail(_, **kwargs):
        raise PermissionError("cannot read provider")

    monkeypatch.setattr(file_work_item_provider, "inventory", fail)
    with pytest.raises(PermissionError, match="cannot read provider"):
        COMMAND.blocked_count(tmp_path, request())


def test_waiting_records_do_not_poison_shared_inventory_or_counts(tmp_path):
    waiting = record(tmp_path, "waiting-child", "Waiting", extra="\n## Dependencies\nready-parent.\n")
    record(tmp_path, "ready-parent")
    record(tmp_path, "independent-ready")
    record(tmp_path, "actual-blocker", "Blocked")
    snapshot = inventory(tmp_path)
    assert snapshot["errors"] == []
    child = next(row for row in snapshot["items"] if row["item_id"] == "waiting-child")
    assert child["stored_state"] == child["effective_state"] == "Waiting"
    assert child["eligible"] is False
    before = waiting.read_bytes()
    assert COMMAND.ready_count(tmp_path, request()) == 2
    assert COMMAND.blocked_count(tmp_path, request()) == 1
    assert waiting.read_bytes() == before
    record(tmp_path, "ready-parent", "Completed")
    assert COMMAND.ready_count(tmp_path, request()) == 1
    assert inventory(tmp_path)["errors"] == []
    assert waiting.read_bytes() == before  # Promotion belongs to the provider agent.


def test_dispatch_events_follow_accepted_dependency_and_ignore_activity(tmp_path):
    def observe():
        result = run(tmp_path, request(action="dispatch_events"))
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["dispatch_events"]

    record(tmp_path, "pilot-item", "Blocked")
    first = record(tmp_path, "first-child", extra="\n## Dependencies\npilot-item.\n")
    record(tmp_path, "second-child", extra="\n## Dependencies\nfirst-child.\n")
    initial, = observe()
    assert initial[:2] == ["unblock", "pilot-item"]
    assert observe() == [initial]
    record(tmp_path, "pilot-item", "Blocked", extra="Recovery Evidence: bridge-revision-1")
    assert observe() == [["unblock", "pilot-item", "bridge-revision-1"]]
    completed = record(tmp_path, "pilot-item", "Completed")
    archive = tmp_path / "backlog/completed-backlog/features"
    archive.mkdir(parents=True)
    completed.rename(archive / completed.name)
    event, = observe()
    assert event[:2] == ["ready", "first-child"]
    with first.open("a") as stream:
        stream.write('\n## Activity Update\n\n```json\n{"event_id":"poll"}\n```\n')
    assert observe() == [event]


def test_dispatch_keeps_independent_ready_item_when_another_dependency_is_missing(tmp_path):
    record(tmp_path, "broken-item", extra="\n## Dependencies\nmissing-work.\n")
    record(tmp_path, "downstream-item", extra="\n## Dependencies\nbroken-item.\n")
    record(tmp_path, "independent-item")
    result = run(tmp_path, request(action="dispatch_events"))
    assert result.returncode == 0, result.stderr
    rows = json.loads(result.stdout)["dispatch_events"]
    assert [row[:2] for row in rows] == [["ready", "independent-item"], ["unblock", "broken-item"]]


def test_blocked_series_member_in_another_queue(tmp_path):
    epic = "backlog/feature-backlog/epic"
    index = tmp_path / epic / "index.md"
    index.parent.mkdir(parents=True)
    index.write_text("# Series\n")
    record(tmp_path, "moved-item", "Blocked", "blocked",
           f"Series: {epic}/index.md\nRecovery Evidence: retry")
    record(tmp_path, "other-item", "Blocked", "blocked", "Recovery Evidence: retry")
    for outside, expected in ((False, "moved-item"), (True, "other-item")):
        query = request(epic=epic, outside=outside, paths=["backlog/blocked"])
        assert COMMAND.blocked_count(tmp_path, query) == 1
        assert file_work_item_provider.count_eligible(tmp_path, query, dispatch=True) == [
            ["unblock", expected, "retry"]]


def test_waiting_is_excluded_from_both_counts_after_dependencies_complete(tmp_path):
    record(tmp_path, "completed-parent", "Completed", folder="completed-backlog/features")
    record(tmp_path, "waiting-item", "Waiting", folder="waiting",
           extra="\n## Dependencies\ncompleted-parent.\n")
    (tmp_path / "backlog/feature-backlog").mkdir(parents=True)

    assert COMMAND.ready_count(tmp_path, request()) == 0
    assert COMMAND.blocked_count(tmp_path, request(paths=["backlog/waiting"])) == 0


def test_selected_zero_ready_scope_does_not_count_waiting_or_other_queues(tmp_path):
    record(tmp_path, "completed-parent", "Completed", folder="completed-backlog/features")
    record(tmp_path, "waiting-item", "Waiting", folder="waiting",
           extra="\n## Dependencies\ncompleted-parent.\n")
    record(tmp_path, "ready-elsewhere", folder="defect-backlog")

    assert COMMAND.ready_count(tmp_path, request(paths=["backlog/waiting"])) == 0
    assert COMMAND.ready_count(tmp_path, request(paths=["backlog/defect-backlog"])) == 1
    with pytest.raises(FileNotFoundError):
        COMMAND.ready_count(tmp_path, request(paths=["backlog/not-configured-here"]))


@pytest.mark.parametrize("action,expected", [(None, {"ready_count": 0}), ("blocked_count", {"blocked_count": 0}), ("dispatch_events", {"dispatch_events": []})])
def test_fatal_duplicate_fails_count_without_partial_value(tmp_path, action, expected):
    record(tmp_path, "duplicate-item", folder="feature-backlog")
    record(tmp_path, "duplicate-item", folder="ready")
    payload = request(**({"action": action} if action else {}))

    result = run(tmp_path, payload)

    assert result.returncode != 0
    assert result.stdout == ""
    assert json.dumps(expected) not in result.stdout
    assert "Duplicate Work Item ID" in result.stderr


@pytest.mark.parametrize("action", [None, "blocked_count", "dispatch_events"])
@pytest.mark.parametrize("defect", ["provider", "lifecycle", "unsafe", "unreadable"])
def test_each_fatal_provider_defect_fails_both_counts_without_partial_value(tmp_path, action, defect):
    broken = record(tmp_path, "broken-item")
    if defect == "provider":
        broken.write_text(broken.read_text().replace("Provider: file", "Provider: github"))
    elif defect == "lifecycle":
        broken.write_text(broken.read_text().replace("Status: Ready", "Status: Unknown"))
    elif defect == "unreadable":
        broken.write_bytes(b"\xff")
    else:
        target = tmp_path / "outside-item.md"
        target.write_text(broken.read_text())
        broken.unlink()
        broken.symlink_to(target)
    payload = request(**({"action": action} if action else {}))

    result = run(tmp_path, payload)

    assert result.returncode != 0
    assert result.stdout == ""
    assert "Provider observation failed" in result.stderr


def test_active_dependency_outside_selected_epic_is_resolved_read_only(tmp_path):
    outside = record(tmp_path, "outside-parent", "Running", folder="defect-backlog")
    inside = record(tmp_path, "inside-child", folder="feature-backlog/epic",
                    extra="\n## Dependencies\noutside-parent.\n")
    before = {path: path.read_bytes() for path in (outside, inside)}

    assert COMMAND.ready_count(tmp_path, request(epic="backlog/feature-backlog/epic")) == 0
    snapshot = inventory(tmp_path)
    child = {row["item_id"]: row for row in snapshot["items"]}["inside-child"]
    assert child["effective_state"] == "Waiting"
    assert before == {path: path.read_bytes() for path in (outside, inside)}


@pytest.mark.parametrize("action", ["dispatch_events", "blocked_count", "ready_count"])
def test_item_move_after_inventory_does_not_hide_independent_work(tmp_path, monkeypatch, action):
    from codex_backlog.file_work_item_provider import count_eligible

    selected = record(tmp_path, "moving", "Ready" if action == "ready_count" else "Blocked")
    record(tmp_path, "independent", "Blocked")
    read = file_work_item_provider.inventory
    def move_after_read(*args, **kwargs):
        result = read(*args, **kwargs)
        moved = tmp_path / "backlog/user-action-required" / selected.name
        moved.parent.mkdir()
        selected.rename(moved)
        return result
    monkeypatch.setattr(file_work_item_provider, "inventory", move_after_read)
    if action == "dispatch_events":
        assert {row[1] for row in count_eligible(tmp_path, request(), dispatch=True)} == {"moving", "independent"}
    elif action == "blocked_count":
        count, rows = count_eligible(tmp_path, request(), blocked=True, state_dir=tmp_path)
        assert count == 2 and {r["id"] for r in rows} == {"moving", "independent"}
    else:
        finished = selected.stat().st_mtime + 1
        monkeypatch.setattr(file_work_item_provider, "development_results",
                            lambda *_: {"moving": {"status":"success", "time":finished}})
        assert count_eligible(tmp_path, request(), state_dir=tmp_path) == (0, ["moving"])


@pytest.mark.parametrize("queue", ["", "blocked-recovery"])
def test_developer_handoff_tracks_instructions_across_scans(tmp_path, queue):
    import os
    import sqlite3

    path = record(tmp_path, "pilot")
    original = path.read_text()
    state = tmp_path / "state"
    invocation = "a" * 32
    folder = state / invocation
    folder.mkdir(parents=True)
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()
    git("init", "-q")
    git("add", "backlog")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "commit", "-qm", "Assignment")
    (folder / "request.json").write_text(json.dumps({"role": "development", "item": {"id": "pilot"},
                                                    "question_binding": {"main_base": git("rev-parse", "HEAD")}}))
    exit_file = folder / "worker-exit"
    exit_file.write_text("0")
    finished = exit_file.stat().st_mtime
    (state / queue).mkdir(exist_ok=True)
    with sqlite3.connect(state / queue / "dispatch-receipts.sqlite3") as db:
        db.execute("CREATE TABLE receipts(action,item,evidence,state,detail)")
        db.execute("INSERT INTO receipts VALUES ('merge','pilot',?,'pending',NULL)", (invocation,))
    with sqlite3.connect(state / "worker-owners.sqlite3") as db:
        db.execute("CREATE TABLE development_results(item,status,finished)")
        db.execute("INSERT INTO development_results VALUES ('pilot','success',?)", (finished,))
    def eligible():
        return file_work_item_provider.count_eligible(tmp_path, request(), state_dir=state)
    path.write_text(original + '\n## Activity Update\n```json\n{"status":"finished"}\n```\n')
    for stamp in [finished + 30, finished - 30]:
        os.utime(path, (stamp, stamp))
        assert eligible() == (0, ["pilot"])
    path.write_text(original + "\n## Follow-up\nRun the extended pilot.\n")
    os.utime(path, (finished, finished))
    assert eligible() == (1, [])
    # Older releases can lack the admission record. The outstanding integration
    # must be checked once, then a recovery disposition can release this item.
    path.write_text(original.replace("Work Item ID: pilot", "Work Item ID: other"))
    git("add", str(path))
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "commit", "-qm", "Other identity")
    wrong_identity = git("rev-parse", "HEAD")
    git("rm", "-q", str(path))
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "commit", "-qm", "Missing file")
    missing_file = git("rev-parse", "HEAD")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(original + "\n## Follow-up\nRun the extended pilot.\n")
    saved_request = json.loads((folder / "request.json").read_bytes())
    for incompatible in (
        {**saved_request, "item": {"id": "other"}},
        {**saved_request, "question_binding": {"main_base": "HEAD"}},
        {**saved_request, "question_binding": {"main_base": wrong_identity}},
        {**saved_request, "question_binding": {"main_base": missing_file}},
        {**saved_request, "question_binding": {"main_base": "0" * 40}},
    ):
        (folder / "request.json").write_text(json.dumps(incompatible))
        assert eligible() == (0, ["pilot"])
    (folder / "request.json").unlink()
    assert eligible() == (0, ["pilot"])
    path.write_text(path.read_text() + f"\n## Blocked Evidence\nConcrete Blocker: Awaiting integration exceeded its 3600-second deadline.\nDeveloper finish time: {finished}\n")
    assert eligible() == (1, [])
    with sqlite3.connect(state / "worker-owners.sqlite3") as db:
        db.execute("UPDATE development_results SET finished=?", (finished + 1,))
    assert eligible() == (0, ["pilot"])


def test_worker_store_initialization_and_non_success_results(tmp_path):
    import sqlite3
    from codex_backlog.development_results import development_results

    item = {"item_id": "item", "effective_state": "Ready", "path": "backlog/ready/item.md"}
    with sqlite3.connect(tmp_path / "worker-owners.sqlite3") as db:
        assert development_results(tmp_path, None, tmp_path, [item]) == {}
        db.execute("CREATE TABLE development_results(item,status,finished)")
        db.executemany("INSERT INTO development_results VALUES (?,?,1)", [("item", "success"), ("other", "failed")])
    with sqlite3.connect(tmp_path / "dispatch-receipts.sqlite3"):
        results = development_results(tmp_path, None, tmp_path, [item])
    assert results["item"]["accepted_revision"] is None
    assert results["other"]["status"] == "failed"


def _git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def _merge_repository(root):
    _git(root, "init", "-qb", "main")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "user.name", "Provider fixture")


def _merge_handoff(root, key, *, evidence_form="bare", folder="feature-backlog"):
    path = record(root, key, "Running", folder=folder)
    _git(root, "add", "backlog")
    _git(root, "commit", "-qm", f"Create {key}")
    branch = f"work/{key}"
    workspace = root.parent / f"{root.name}-{key}-worktree"
    _git(root, "worktree", "add", "-qb", branch, str(workspace), "HEAD")
    assigned = workspace / path.relative_to(root)
    assigned.write_text(assigned.read_text() + "\n## Candidate\nVerified on the assigned branch.\n")
    _git(workspace, "add", "backlog")
    _git(workspace, "commit", "-qm", f"Prepare {key}")
    candidate = _git(workspace, "rev-parse", "HEAD")
    evidence = candidate if evidence_form == "bare" else f"refs/heads/{branch} {candidate}"
    header = (f"Checkpoint Branch: {branch}\nCheckpoint Path: {path.relative_to(root)}\n"
              f"Integration Evidence: {evidence}\n")
    path.write_text(path.read_text().replace("\n## Summary", "\n" + header + "\n## Summary"))
    _git(root, "add", "backlog")
    _git(root, "commit", "-qm", f"Publish {key} handoff")
    return path, branch, candidate, evidence, workspace


def _dispatch(root, **changes):
    return file_work_item_provider.count_eligible(
        root, request(**changes), dispatch=True
    )


@pytest.mark.parametrize("change", ["rename", "duplicate", "recreated", "wrong-id"])
def test_recovery_checkpoint_follows_only_verified_item_move(tmp_path, change):
    _merge_repository(tmp_path)
    path, _, _, evidence, workspace = _merge_handoff(tmp_path, "pilot")
    path.write_text(path.read_text().replace("Status: Running", "Status: Ready").replace(
        f"Integration Evidence: {evidence}\n", ""))
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Resume saved assignment")
    old = workspace / path.relative_to(tmp_path)
    new = workspace / "backlog/user-action-required/pilot.md"
    new.parent.mkdir()
    old.rename(new)
    if change == "wrong-id":
        new.write_text(new.read_text().replace("Work Item ID: pilot", "Work Item ID: other"))
    if change == "recreated":
        _git(workspace, "add", "-u")
        _git(workspace, "commit", "-qm", "Remove former assignment")
    if change == "duplicate":
        copy = workspace / "backlog/blocked/pilot.md"
        copy.parent.mkdir()
        copy.write_text(new.read_text())
    _git(workspace, "add", "backlog")
    _git(workspace, "commit", "-qm", "Move assignment record")
    item = next(row for row in inventory(tmp_path, scheduling_only=True)["items"]
                if row["item_id"] == "pilot")
    assignment = lifecycle_snapshot.verified_assignment(tmp_path, item)
    if change == "rename":
        assert assignment["path"] == str(new.relative_to(workspace))
        assert assignment["worktree"] == str(workspace.resolve())
        assert lifecycle_snapshot.observe(tmp_path, item, None, "recheck")["detail"] is None
    else:
        assert assignment is None


@pytest.mark.parametrize("evidence_form", ["bare", "canonical"])
def test_merge_dispatch_preserves_each_validated_raw_evidence_form(tmp_path, evidence_form):
    _merge_repository(tmp_path)
    _, _, candidate, evidence, _ = _merge_handoff(tmp_path, "pilot", evidence_form=evidence_form)

    rows = _dispatch(tmp_path)

    assert rows == [["merge", "pilot", evidence]]
    assert rows[0][2] == (candidate if evidence_form == "bare" else evidence)


def test_unchanged_hold_releases_only_its_verified_merge(tmp_path):
    _merge_repository(tmp_path)
    _, _, _, evidence, _ = _merge_handoff(tmp_path, "pilot")
    current = next(row for row in inventory(tmp_path, scheduling_only=True)["items"]
                   if row["item_id"] == "pilot")
    observation = lifecycle_snapshot.observe(tmp_path, current, None, "prior-reconciliation")
    watch = {"fingerprint": observation["fingerprint"], "evidence": "prior-reconciliation",
             "generation": "one", "hold": True}

    assert _dispatch(tmp_path, reconciliation_watches={"pilot": watch}) == [
        ["merge", "pilot", evidence]
    ]


def test_changed_hold_emits_only_reconciliation(tmp_path):
    _merge_repository(tmp_path)
    _merge_handoff(tmp_path, "pilot")
    watch = {"fingerprint": "older", "evidence": "prior-reconciliation",
             "generation": "one", "hold": True}

    rows = _dispatch(tmp_path, reconciliation_watches={"pilot": watch})

    assert len(rows) == 1 and rows[0][:2] == ["reconcile", "pilot"]
    assert rows[0][2].startswith("snapshot:one:")


def test_pending_answer_copy_reconciles_even_at_the_same_snapshot(tmp_path):
    _merge_repository(tmp_path)
    record(tmp_path, "pilot", "Ready")
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Record ready pilot")
    item = next(row for row in inventory(tmp_path, scheduling_only=True)["items"]
                if row["item_id"] == "pilot")
    evidence = "prior-reconciliation"
    fingerprint = lifecycle_snapshot.observe(tmp_path, item, None, evidence)["fingerprint"]
    watch = {
        "fingerprint": fingerprint, "evidence": evidence, "generation": "one", "hold": True,
        "proposal": {"next_status": "Ready", "work_item_update": None},
        "confirmation": {"expected_answer": {"decision_id": "original"}},
    }

    assert _dispatch(tmp_path, reconciliation_watches={"pilot": watch}) == [
        ["reconcile", "pilot", "snapshot:one:" + fingerprint],
    ]
    watch["outcome"] = {"status": "success", "detail": "Held after journal conflict"}
    assert _dispatch(tmp_path, reconciliation_watches={"pilot": watch}) == []
@pytest.mark.parametrize("guard", [None, "dirty-primary", "dependency", "unbound", "excluded", "changed",
                                 "pending-question"])
def test_held_ready_assignment_can_dispatch_its_unpublished_repair(tmp_path, guard):
    _merge_repository(tmp_path)
    path, _, _, evidence, workspace = _merge_handoff(tmp_path, "pilot")
    text = path.read_text().replace("Status: Running", "Status: Ready").replace(
        f"Integration Evidence: {evidence}\n", "")
    if guard == "dependency":
        record(tmp_path, "predecessor", "Holding")
        text += "\n## Dependencies\npredecessor. Must complete first.\n"
    if guard == "unbound":
        text = text.replace("Checkpoint Branch: work/pilot", "Checkpoint Branch: work/missing")
    if guard == "pending-question":
        text = text.replace("Status: Ready", "Status: User Action Required")
        text += ("\n## Current User Action Required\n\n### Question for User\n\n"
                 "May the pilot use the alternate fixture?\n\n### Resolution\n\nPending.\n")
    path.write_text(text)
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Authorize preserved assignment repair")
    assigned = workspace / path.relative_to(tmp_path)
    assigned.write_text(assigned.read_text() + "\nUnpublished answer handoff.\n")
    if guard == "dirty-primary":
        path.write_text(path.read_text() + "\nUnpublished main change.\n")
    item = next(row for row in inventory(tmp_path, scheduling_only=True)["items"]
                if row["item_id"] == "pilot")
    observation = lifecycle_snapshot.observe(tmp_path, item, None, "interrupted-preparation")
    watch = {"fingerprint": observation["fingerprint"], "evidence": "interrupted-preparation",
             "generation": "one", "hold": True}
    if guard == "changed":
        watch["fingerprint"] = "older"
    before = assigned.read_bytes()
    rows = _dispatch(tmp_path, reconciliation_watches={"pilot": watch},
                     excluded=["pilot"] if guard == "excluded" else [])
    if guard is None:
        assert rows == [["ready", "pilot", item["dispatch_revision"]]]
    elif guard == "changed":
        assert len(rows) == 1 and rows[0][:2] == ["reconcile", "pilot"]
    else:
        assert rows == []
    assert assigned.read_bytes() == before


@pytest.mark.parametrize("extra", ["", "Recovery Evidence: changed-blocker"])
def test_held_blocked_item_keeps_reporting_its_recovery_event(tmp_path, extra):
    _merge_repository(tmp_path)
    record(tmp_path, "pilot", "Blocked", extra=extra)
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Record blocked pilot")
    item = next(row for row in inventory(tmp_path, scheduling_only=True)["items"]
                if row["item_id"] == "pilot")
    observation = lifecycle_snapshot.observe(tmp_path, item, None, "prior-reconciliation")
    watch = {"fingerprint": observation["fingerprint"], "evidence": "prior-reconciliation",
             "generation": "one", "hold": True}
    expected = _dispatch(tmp_path)
    assert len(expected) == 1 and expected[0][:2] == ["unblock", "pilot"]
    assert _dispatch(tmp_path, reconciliation_watches={"pilot": watch}) == expected


def test_scheduling_issue_precedes_verified_merge_and_hold(tmp_path):
    _merge_repository(tmp_path)
    path, _, _, _, _ = _merge_handoff(tmp_path, "pilot")
    path.write_text(path.read_text() + "\n## Dependencies\nmissing-item.\n")
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Record missing prerequisite")
    snapshot = inventory(tmp_path, scheduling_only=True)
    current = next(row for row in snapshot["items"] if row["item_id"] == "pilot")
    issue = snapshot["scheduling_issues"]["pilot"]
    observation = lifecycle_snapshot.observe(tmp_path, current, issue, "prior-reconciliation")
    watch = {"fingerprint": observation["fingerprint"], "evidence": "prior-reconciliation",
             "generation": "one", "hold": True}

    rows = _dispatch(tmp_path, reconciliation_watches={"pilot": watch})

    assert len(rows) == 1 and rows[0][:2] == ["reconcile", "pilot"]
    assert "missing-item" in rows[0][2]


@pytest.mark.parametrize("gate", ["excluded", "outside-scope", "inactive"])
def test_merge_dispatch_preserves_selection_and_activity_gates(tmp_path, gate):
    _merge_repository(tmp_path)
    path, _, _, _, _ = _merge_handoff(tmp_path, "pilot")
    changes = {}
    if gate == "excluded":
        changes["excluded"] = ["pilot"]
    elif gate == "outside-scope":
        record(tmp_path, "scope-marker", folder="feature-backlog/selected")
        _git(tmp_path, "add", "backlog")
        _git(tmp_path, "commit", "-qm", "Create selected scope")
        changes["epic"] = "backlog/feature-backlog/selected"
    else:
        path.write_text(path.read_text().replace("Status: Running", "Status: Completed"))
        _git(tmp_path, "add", "backlog")
        _git(tmp_path, "commit", "-qm", "Complete pilot")

    assert not any(row[:2] == ["merge", "pilot"] for row in _dispatch(tmp_path, **changes))


@pytest.mark.parametrize("defect", [
    "malformed", "duplicate", "partial", "conflicting", "off-branch", "wrong-tip-item",
])
def test_invalid_item_evidence_does_not_hide_a_second_valid_merge(tmp_path, defect):
    _merge_repository(tmp_path)
    bad, branch, candidate, evidence, bad_workspace = _merge_handoff(tmp_path, "bad")
    _, _, valid_candidate, valid_evidence, _ = _merge_handoff(tmp_path, "valid")
    text = bad.read_text()
    if defect == "malformed":
        text = text.replace(f"Integration Evidence: {evidence}", "Integration Evidence: not-a-commit")
    elif defect == "duplicate":
        text = text.replace(f"Integration Evidence: {evidence}",
                            f"Integration Evidence: {evidence}\nIntegration Evidence: {evidence}")
    elif defect == "partial":
        text = text.replace(f"Checkpoint Path: {bad.relative_to(tmp_path)}\n", "")
    elif defect == "conflicting":
        text = text.replace(f"Integration Evidence: {evidence}",
                            f"Integration Evidence: refs/heads/other/{branch} {candidate}")
    elif defect == "off-branch":
        text = text.replace(f"Integration Evidence: {evidence}",
                            f"Integration Evidence: {valid_candidate}")
    else:
        assigned = bad_workspace / bad.relative_to(tmp_path)
        assigned.write_text(assigned.read_text().replace("Work Item ID: bad", "Work Item ID: other"))
        _git(bad_workspace, "add", "backlog")
        _git(bad_workspace, "commit", "-qm", "Replace branch-tip identity")
    if defect != "wrong-tip-item":
        bad.write_text(text)
        _git(tmp_path, "add", "backlog")
        _git(tmp_path, "commit", "-qm", "Damage one handoff")

    rows = _dispatch(tmp_path)

    assert ["merge", "valid", valid_evidence] in rows
    assert not any(row[:2] == ["merge", "bad"] for row in rows)


@pytest.mark.parametrize("field_name", [
    "Checkpoint Branch", "Checkpoint Path", "Integration Evidence",
])
@pytest.mark.parametrize("malformed_separator", ["x", ":"], ids=["no-space", "extra-colon"])
def test_malformed_assignment_field_does_not_hide_a_second_valid_merge(
        tmp_path, field_name, malformed_separator):
    _merge_repository(tmp_path)
    bad, branch, _, evidence, _ = _merge_handoff(tmp_path, "bad")
    _, _, _, valid_evidence, _ = _merge_handoff(tmp_path, "valid")
    values = {
        "Checkpoint Branch": branch,
        "Checkpoint Path": str(bad.relative_to(tmp_path)),
        "Integration Evidence": evidence,
    }
    text = bad.read_text().replace(
        f"{field_name}: {values[field_name]}",
        f"{field_name}:{malformed_separator}{values[field_name]}",
    )
    bad.write_text(text)
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Malform one assignment field")

    rows = _dispatch(tmp_path)

    assert ["merge", "valid", valid_evidence] in rows
    assert not any(row[:2] == ["merge", "bad"] for row in rows)


def test_dirty_item_bytes_cannot_authorize_hold_release(tmp_path):
    _merge_repository(tmp_path)
    path, _, _, _, _ = _merge_handoff(tmp_path, "pilot")
    path.write_text(path.read_text() + "\nUnpublished local note.\n")
    current = next(row for row in inventory(tmp_path, scheduling_only=True)["items"]
                   if row["item_id"] == "pilot")
    observation = lifecycle_snapshot.observe(tmp_path, current, None, "prior-reconciliation")
    watch = {"fingerprint": observation["fingerprint"], "evidence": "prior-reconciliation",
             "generation": "one", "hold": True}

    assert _dispatch(tmp_path, reconciliation_watches={"pilot": watch}) == []
    assert observation["facts"]["clean"] is False


@pytest.mark.parametrize("evidence_form", ["bare", "canonical"])
def test_actual_dispatch_receipt_keeps_raw_merge_identity_when_available(tmp_path, evidence_form):
    receipts_module = pytest.importorskip("backlog_harness.dispatch_receipts")
    _merge_repository(tmp_path)
    _, _, _, evidence, _ = _merge_handoff(tmp_path, "pilot", evidence_form=evidence_form)
    event, = _dispatch(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    receipts = receipts_module.DispatchReceipts(state)

    assert event == ["merge", "pilot", evidence]
    assert receipts.start(event)
    receipts.finish_integration(event, "success")
    assert receipts.finished(event) == "success"



def test_handoff_binding_preserves_bookkeeping_and_candidate_but_not_changed_authority(tmp_path):
    import sqlite3
    from codex_backlog.development_results import development_results, integration_finished, uncertain_handoff

    _merge_repository(tmp_path)
    path = record(tmp_path, "pilot", extra="Owner: original")
    admitted = path.read_text()
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Admit work")
    main_base = _git(tmp_path, "rev-parse", "HEAD")
    candidate_text = admitted.replace("Status: Ready", "Status: Running") + "\n## Verification\nCandidate passed.\n"
    path.write_text(candidate_text)
    _git(tmp_path, "add", "backlog")
    _git(tmp_path, "commit", "-qm", "Verified candidate")
    candidate = _git(tmp_path, "rev-parse", "HEAD")
    state = tmp_path / "state"
    invocation = "a" * 32
    folder = state / invocation
    folder.mkdir(parents=True)
    (folder / "worker-exit").write_text("0")
    finished = (folder / "worker-exit").stat().st_mtime
    (folder / "request.json").write_text(json.dumps({"role": "development", "item": {"id": "pilot"},
                                                    "question_binding": {"main_base": main_base}}))
    (folder / "result.json").write_text(json.dumps({"status": "success", "detail": candidate + " Verified candidate."}))
    with sqlite3.connect(state / "dispatch-receipts.sqlite3") as db:
        db.execute("CREATE TABLE receipts(action,item,evidence)")
        db.execute("INSERT INTO receipts VALUES('merge','pilot',?)", (invocation,))
    with sqlite3.connect(state / "worker-owners.sqlite3") as db:
        db.execute("CREATE TABLE development_results(item,status,finished)")
        db.execute("INSERT INTO development_results VALUES('pilot','success',?)", (finished,))

    def observe(text):
        path.write_text(text)
        row = next(i for i in inventory(tmp_path, scheduling_only=True)["items"] if i["item_id"] == "pilot")
        outcome = development_results(state, {}, tmp_path, [row])["pilot"]
        return row, outcome

    for source in (admitted, candidate_text):
        row, outcome = observe(source.replace("Status: Ready", "Status: Running").replace("Owner: original", "Owner: delivery"))
        assert outcome["invocation"] == invocation and outcome["main_base"] == main_base
        assert outcome["candidate"] == candidate
        assert not uncertain_handoff(outcome, row)
        assert integration_finished(outcome, row) == finished
    row, outcome = observe(candidate_text + "\n## New activation\nThe root accepts a separate activation assignment.\n")
    assert uncertain_handoff(outcome, row)
    assert integration_finished(outcome, row) is None
    assert outcome["candidate"] == candidate  # recovery retains the previous candidate
    for invalid in ([], {"status": "success", "detail": None},
                    {"status": "success", "detail": "Reference " + candidate},
                    {"status": "success", "detail": "0" * 40}):
        (folder / "result.json").write_text(json.dumps(invalid))
        outcome = development_results(state, {}, tmp_path, [row])["pilot"]
        assert outcome["main_base"] == main_base
        assert "candidate" not in outcome
        assert uncertain_handoff(outcome, row)
    # Unknown legacy admission stays recoverable instead of silently disappearing.
    (folder / "request.json").unlink()
    outcome = development_results(state, {}, tmp_path, [row])["pilot"]
    assert outcome["accepted_revision"] is None
    assert integration_finished(outcome, row) == finished
