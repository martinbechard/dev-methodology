"""Exercise conditional recovery publication and the ordinary dispatch reader together."""
import json
import subprocess
from pathlib import Path

import pytest

from codex_backlog import lifecycle_snapshot, recovery_transaction
from codex_backlog.file_work_item_provider import count_eligible
from codex_backlog.provider import ACTIVE, inventory
from codex_backlog.recovery_update import run


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def item(repo, key, state, folder, extra=""):
    path = repo / "backlog" / folder / (key + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {key}\n\nStatus: {state}\nType: Defect\nProvider: file\nWork Item ID: {key}\n{extra}")
    return path


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    item(tmp_path, "waiting-parent", "Blocked", "blocked")
    item(tmp_path, "child-item", "Blocked", "blocked", "\n## Dependencies\nwaiting-parent.\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Initial queue")
    return tmp_path


def observe(repo, key):
    return run(repo, {"action": "observe_recovery", "item_id": key})["revision"]


def apply(repo, key, rev, state, **parts):
    plan = {"next_status": state, "work_item_update": parts or None}
    return run(repo, {"action": "apply_recovery", "item_id": key, "revision": rev, "proposal": plan})


@pytest.mark.parametrize("change", [
    "replay", "tracker", "assignment", "temporary-edit", "superseded", "lost-response",
    "tracker-after-publication",
])
def test_ordinary_failure_records_only_the_observed_assignment(repo, tmp_path, monkeypatch, change):
    key = "ordinary-failure"
    branch = f"work-item/{key}"
    relative = f"backlog/defect-backlog/{key}.md"
    source = item(repo, key, "Running", "defect-backlog",
                  f"Checkpoint Branch: {branch}\nCheckpoint Path: {relative}\n")
    git(repo, "add", relative)
    git(repo, "commit", "-m", "Register failed assignment")
    workspace = tmp_path / "worker"
    git(repo, "worktree", "add", "-b", branch, str(workspace))
    original = source.read_bytes()
    candidate = git(workspace, "rev-parse", "HEAD")
    request = {
        "action": "record_assignment_failure", "item_id": key, "revision": observe(repo, key),
        "branch": branch, "candidate": candidate, "worktree": str(workspace),
        "reason": "The worker stopped.\nThe build service timed out.", "transient": True,
    }
    if change == "tracker":
        source.write_bytes(original + b"\n## Keep the accepted scope\n")
        git(repo, "commit", "-am", "Record updated scope")
    if change == "assignment":
        git(workspace, "commit", "--allow-empty", "-m", "Advance the candidate")
    if change == "temporary-edit":
        source.write_bytes(original + b"\nTemporary edit\n")
        before = git(repo, "rev-parse", "HEAD")
        with pytest.raises(ValueError, match="unpublished changes"):
            run(repo, request)
        assert git(repo, "rev-parse", "HEAD") == before
        assert source.read_bytes().endswith(b"Temporary edit\n")
        source.write_bytes(original)
    if change in {"tracker", "assignment"}:
        before = git(repo, "rev-parse", "HEAD")
        assert run(repo, request)["stale"] is True
        assert git(repo, "rev-parse", "HEAD") == before
        assert b"Assignment failure" not in source.read_bytes()
        return
    if change == "lost-response":
        publish = recovery_transaction.publish

        def lose_response(*args, **kwargs):
            assert publish(*args, **kwargs) is not None
            raise OSError("Response lost after publication")

        with monkeypatch.context() as patch:
            patch.setattr(recovery_transaction, "publish", lose_response)
            with pytest.raises(OSError, match="Response lost"):
                run(repo, request)
    else:
        assert run(repo, request)["transient"] is True
    saved = source.read_bytes()
    assert saved.startswith(original)
    assert b"> The worker stopped.\n> The build service timed out." in saved
    assert git(workspace, "rev-parse", "HEAD") == candidate
    if change == "superseded":
        git(workspace, "commit", "--allow-empty", "-m", "Continue the assignment")
    if change == "tracker-after-publication":
        source.write_bytes(original + b"\nNew human direction\n" + saved[len(original):])
        git(repo, "commit", "-am", "Record new human direction")
        saved = source.read_bytes()
    head = git(repo, "rev-parse", "HEAD")
    result = run(repo, request)
    if change in {"superseded", "tracker-after-publication"}:
        assert result["stale"] is True
    else:
        assert result["state"] == "Running"
        assert result["transient"] is True
    assert git(repo, "rev-parse", "HEAD") == head
    assert source.read_bytes() == saved


@pytest.mark.parametrize("change", ["none", "tracker", "candidate", "dirty"])
def test_retry_admission_requires_the_published_failure_revision(repo, tmp_path, change):
    key = "assignment-retry"
    branch = f"work-item/{key}"
    relative = f"backlog/defect-backlog/{key}.md"
    source = item(repo, key, "Running", "defect-backlog",
                  f"Checkpoint Branch: {branch}\nCheckpoint Path: {relative}\n")
    git(repo, "add", relative)
    git(repo, "commit", "-m", "Register retry assignment")
    workspace = tmp_path / "worker"
    git(repo, "worktree", "add", "-b", branch, str(workspace))
    candidate = git(workspace, "rev-parse", "HEAD")
    binding = {
        "item_id": key, "revision": observe(repo, key),
        "branch": branch, "candidate": candidate, "worktree": str(workspace),
    }
    published = run(repo, dict(binding, action="record_assignment_failure",
                               reason="Build service unavailable.", transient=True))
    assert published["revision"] == observe(repo, key) != binding["revision"]
    assert run(repo, dict(binding, action="check_assignment_retry"))["stale"] is True
    binding["revision"] = published["revision"]
    if change == "tracker":
        source.write_bytes(source.read_bytes() + b"\nA new human direction.\n")
        git(repo, "commit", "-am", "Update the tracker")
    elif change == "candidate":
        git(workspace, "commit", "--allow-empty", "-m", "Advance the assignment")
    elif change == "dirty":
        worker_item = workspace / relative
        worker_item.write_bytes(worker_item.read_bytes() + b"\nDraft worker notes.\n")
    head = git(repo, "rev-parse", "HEAD")
    before = source.read_bytes()
    if change == "dirty":
        with pytest.raises(ValueError, match="unpublished"):
            run(repo, dict(binding, action="check_assignment_retry"))
    else:
        result = run(repo, dict(binding, action="check_assignment_retry"))
        if change == "none":
            assert result["revision"] == binding["revision"]
            assert result["state"] == "Running"
        else:
            assert result["stale"] is True
    assert git(repo, "rev-parse", "HEAD") == head
    assert source.read_bytes() == before


@pytest.mark.parametrize("change", [
    "none", "primary", "primary-edit", "worker", "other-branch", "removed",
    "interrupted", "worker-edit", "after-validation", "after-publication",
])
def test_failure_question_is_bound_to_the_observed_assignment(repo, tmp_path_factory, monkeypatch, change):
    key = "failed-assignment"
    relative = f"backlog/defect-backlog/{key}.md"
    branch = f"work-item/{key}"
    source = item(repo, key, "Running", "defect-backlog",
                  f"Checkpoint Branch: {branch}\nCheckpoint Path: {relative}\n")
    git(repo, "add", relative)
    git(repo, "commit", "-m", "Register assignment")
    workspace = tmp_path_factory.mktemp("failure") / "work"
    git(repo, "worktree", "add", "-b", branch, str(workspace))
    old_revision = observe(repo, key)
    candidate = git(workspace, "rev-parse", "HEAD")
    if change == "primary":
        source.write_text(source.read_text() + "\n## Scope decision\n\nKeep the current assignment.\n")
        git(repo, "commit", "-am", "Record newer decision")
    elif change == "worker":
        git(workspace, "commit", "--allow-empty", "-m", "Continue assignment")
    elif change == "other-branch":
        branch = "work-item/foreign"
        git(repo, "branch", branch, candidate)
    elif change == "removed":
        git(repo, "worktree", "remove", str(workspace))
    request = {
        "action": "publish_failure_question", "item_id": key, "branch": branch,
        "candidate": candidate, "worktree": str(workspace.resolve()), "revision": old_revision,
        "reason": "The attempt ended during verification.\nThe candidate is saved.",
        "proposal": {
            "next_status": "User Action Required",
            "work_item_update": {
                "question": "Which verification input should the next attempt use?",
                "context": "The previous input was unavailable during verification.",
                "options": ["Use the archived input.", "Wait for the original input."],
            },
        },
    }
    target = f"backlog/user-action-required/{key}.md"
    before = git(repo, "rev-parse", "HEAD")
    journal = recovery_transaction.marker(repo, key)
    unrelated = repo / "unrelated"
    unrelated.write_text("Keep this staged change outside the tracker commit.\n")
    git(repo, "add", unrelated.name)
    if change in {"interrupted", "worker-edit"}:
        original_finish = recovery_transaction.finish

        def interrupt(repository, item_id):
            if journal.exists():
                transaction = json.loads(journal.read_bytes())
                assert transaction["assignment"]["tip"] == candidate
                source.unlink()
                (repo / target).parent.mkdir(parents=True, exist_ok=True)
                (repo / target).write_text(transaction["changes"][target][1])
                git(repo, "add", "-A", "--", relative, target)
                raise InterruptedError("Before committing tracker update")
            return original_finish(repository, item_id)

        with monkeypatch.context() as patch:
            patch.setattr(recovery_transaction, "finish", interrupt)
            with pytest.raises(InterruptedError):
                run(repo, request)
        if change == "interrupted":
            git(workspace, "commit", "--allow-empty", "-m", "Continue interrupted assignment")
        else:
            worker_path = workspace / relative
            saved = worker_path.read_bytes()
            edited = saved + b"\nTemporary assignment edit.\n"
            worker_path.write_bytes(edited)
            with pytest.raises(ValueError, match="assigned item has unpublished changes"):
                run(repo, request)
            assert journal.exists() and worker_path.read_bytes() == edited
            assert git(repo, "rev-parse", "HEAD") == before
            worker_path.write_bytes(saved)
    elif change == "primary-edit":
        saved = source.read_bytes()
        edited = saved + b"\nTemporary tracker edit.\n"
        source.write_bytes(edited)
        with pytest.raises(ValueError, match="tracker item has unpublished changes"):
            run(repo, request)
        assert source.read_bytes() == edited
        assert git(repo, "rev-parse", "HEAD") == before
        source.write_bytes(saved)
    elif change == "after-validation":
        original_git = recovery_transaction.git
        advanced = False

        def advance_before_publication(repository, *args, **kwargs):
            nonlocal advanced
            if args[0] in {"commit", "update-ref"}:
                git(workspace, "commit", "--allow-empty", "-m", "Advance after assignment validation")
                advanced = True
            return original_git(repository, *args, **kwargs)

        monkeypatch.setattr(recovery_transaction, "git", advance_before_publication)
    elif change == "after-publication":
        original_git = recovery_transaction.git

        def interrupt_after_publication(repository, *args, **kwargs):
            result = original_git(repository, *args, **kwargs)
            if args[0] in {"commit", "update-ref"}:
                raise InterruptedError("After committing tracker update")
            return result

        with monkeypatch.context() as patch:
            patch.setattr(recovery_transaction, "git", interrupt_after_publication)
            with pytest.raises(InterruptedError):
                run(repo, request)
        published = git(repo, "rev-parse", "HEAD")
        assert published != before and journal.exists()
        git(workspace, "commit", "--allow-empty", "-m", "Advance after question publication")
    result = run(repo, request)
    assert not journal.exists()
    assert git(repo, "status", "--porcelain") == "A  unrelated"
    if change == "after-validation":
        assert advanced and git(workspace, "rev-parse", "HEAD") != candidate
    if change not in {"none", "worker-edit", "primary-edit", "after-publication"}:
        assert result["stale"] is True
        assert git(repo, "rev-parse", "HEAD") == before
        assert source.is_file() and not (repo / target).exists()
        return
    assert result == {"state": "User Action Required", "detail": request["proposal"]["work_item_update"]["question"]}
    assert not source.exists()
    saved = git(repo, "show", f"HEAD:{target}")
    assert candidate in saved and "> The candidate is saved." in saved
    if change == "after-publication":
        assert git(repo, "rev-parse", "HEAD") == published
    published = git(repo, "rev-parse", "HEAD")
    assert run(repo, {**request, "proposal": None}) == result
    assert git(repo, "rev-parse", "HEAD") == published


def events(repo):
    return count_eligible(repo, {"epic": None, "outside": False, "excluded": [],
                          "paths": [str(p.relative_to(repo)) for p in (repo / "backlog").iterdir()], "layout": "status-field"}, dispatch=True)
def events(repo, **options):
    paths = [f"backlog/{name}" for name in ACTIVE if (repo / "backlog" / name).is_dir()]
    return count_eligible(repo, {**options, "epic": None, "outside": False, "excluded": [],
                                 "paths": paths, "layout": "status-field"}, dispatch=True)


def test_status_only_queue_and_stale_replay(repo):
    before = (repo / "backlog/blocked/child-item.md").read_text()
    rev = observe(repo, "child-item")
    with pytest.raises(ValueError, match="Prerequisites"):
        apply(repo, "child-item", rev, "Ready")
    assert apply(repo, "child-item", rev, "Queued")["state"] == "Waiting"
    head = git(repo, "rev-parse", "HEAD")
    apply(repo, "child-item", rev, "Ready")
    assert git(repo, "rev-parse", "HEAD") == head
    text = (repo / "backlog/defect-backlog/child-item.md").read_text()
    assert text == before.replace("Status: Blocked","Status: Waiting")
    assert not any(row[1] == "child-item" for row in events(repo))


def test_review_handoff_is_visible_after_restart_without_new_development(repo):
    key = "waiting-parent"
    rev = observe(repo, key)
    head = git(repo, "rev-parse", "HEAD")
    branch = "work-item/" + key
    git(repo, "branch", branch, head)
    assert apply(repo, key, rev, "Awaiting Review", candidate=head, branch=branch, instructions=None)["state"] == "Awaiting Review"
    current = (repo / f"backlog/defect-backlog/{key}.md").read_text()
    evidence = f"refs/heads/{branch} {head}"
    assert "Checkpoint Branch:" not in current and "Checkpoint Path:" not in current
    assert [row for row in events(repo) if row[1] == key] == [["merge", key, evidence]]


def test_status_only_review_reuses_unambiguous_existing_handoff(repo):
    key = "waiting-parent"
    path = repo / "backlog/blocked/waiting-parent.md"
    commit = git(repo, "rev-parse", "HEAD")
    branch = "codex/" + key
    git(repo, "branch", branch, commit)
    with path.open("a") as record:
        record.write(f"\n## Handoff\nBranch `{branch}`. Review candidate `{commit}`.\n")
    git(repo, "commit", "-am", "Record the existing handoff")
    apply(repo, key, observe(repo, key), "Awaiting Review")
    assert ["merge", key] in [row[:2] for row in events(repo)]
    assert "## Recovery Plan" not in git(repo, "show", f"HEAD:backlog/defect-backlog/{key}.md")


def test_status_only_review_rejects_ambiguous_existing_handoff(repo):
    key = "waiting-parent"
    path = repo / "backlog/blocked/waiting-parent.md"
    commit = git(repo, "rev-parse", "HEAD")
    with path.open("a") as record:
        record.write(f"\n## Handoff\nBranch `codex/{key}`. Candidate `{commit}`. Candidate `{'0' * 40}`.\n")
    git(repo, "commit", "-am", "Record competing candidates")
    with pytest.raises(ValueError, match="named branch"):
        apply(repo, key, observe(repo, key), "Awaiting Review")


def test_ready_instructions_and_unrelated_staged_work(repo):
    key = "waiting-parent"
    (repo / "draft").write_text("unrelated")
    git(repo, "add", "draft")
    apply(repo, key, observe(repo, key), "Ready", instructions="Run the saved acceptance check. Compare the result with the saved expectation.")
    assert ["ready", key] in [row[:2] for row in events(repo)]
    assert git(repo, "diff", "--cached", "--name-only") == "draft"
    assert "Run the saved acceptance check." in git(repo, "show", "HEAD:backlog/defect-backlog/waiting-parent.md")


def test_human_question_is_visible_and_no_worker_starts(repo):
    key = "waiting-parent"
    apply(repo, key, observe(repo, key), "User Action Required", question="Which version should we verify?",
          context="The release changed after testing began.", options=["The previous release", "The new release"])
    row = next(x for x in inventory(repo)["items"] if x["item_id"] == key)
    assert row["user_action"]["question"] == "Which version should we verify?"
    assert not any(r[1] == key for r in events(repo))

def test_recovery_cannot_confirm_blocked_as_an_outcome(repo):
    key = "waiting-parent"
    head = git(repo, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="Unsupported recovery status"):
        apply(repo, key, observe(repo, key), "Blocked")
    assert git(repo, "rev-parse", "HEAD") == head


def test_rejects_unsolicited_fields_without_writing(repo):
    key = "waiting-parent"
    head = git(repo, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="Unexpected"):
        apply(repo, key, observe(repo, key), "Ready", instructions="Run tests", report="I fixed it.")
    assert git(repo, "rev-parse", "HEAD") == head


def test_status_confirmation_requires_published_item(repo):
    key = "waiting-parent"
    apply(repo, key, observe(repo, key), "Ready")
    assert run(repo, {"action": "observe_recovery", "item_id": key,
                      "expected_proposal": {"next_status": "Ready", "work_item_update": None}})["handoff_confirmed"]
    with (repo / "backlog/defect-backlog/waiting-parent.md").open("a") as record:
        record.write("\nPending edit\n")
    with pytest.raises(ValueError, match="unpublished edits"):
        apply(repo, key, observe(repo, key), "Ready")


def test_new_recovery_plan_replaces_superseded_instructions(repo):
    key = "waiting-parent"
    path = repo / "backlog/blocked/waiting-parent.md"
    with path.open("a") as record:
        record.write("\n## Recovery Plan\n\nOld instructions.\n\n## Verification\n\nKeep this check.\n")
    git(repo, "commit", "-am", "Original recovery plan")
    apply(repo, key, observe(repo, key), "Ready", instructions="Repair the saved workspace.")
    text = git(repo, "show", "HEAD:backlog/defect-backlog/waiting-parent.md")
    assert text.count("## Recovery Plan") == 1 and "Old instructions." not in text
    assert "Keep this check." in text and "Repair the saved workspace." in text
    head = git(repo, "rev-parse", "HEAD")
    apply(repo, key, observe(repo, key), "Ready", instructions="Repair the saved workspace.")
    assert git(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("point", ["journal", "move", "stage", "commit", "damaged-move"])
def test_killed_writer_finishes_exact_transition_on_next_observation(repo, point):
    import json
    import sys
    from pathlib import Path
    from codex_backlog.recovery_transaction import marker
    from codex_backlog.file_work_item_provider import FileWorkItemProvider

    key = "waiting-parent"
    series = repo / "backlog/defect-backlog/series/index.md"
    series.parent.mkdir(parents=True)
    series.write_text("# Series\n\n[Item](../../blocked/waiting-parent.md)\n")
    old_path = repo / "backlog/blocked/waiting-parent.md"
    old_path.write_text(old_path.read_text().replace("Type: Defect", "Series: backlog/defect-backlog/series/index.md\nType: Defect"))
    if point == "damaged-move":
        with old_path.open("ab") as content:
            content.write(b"\n## Instructions\nOriginal text \xff.\n")
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Attach item to a series")
    original_head = git(repo, "rev-parse", "HEAD")
    (repo / "unrelated").write_text("preserve staged bytes")
    git(repo, "add", "unrelated")
    request = {"action": "apply_recovery", "item_id": key, "revision": observe(repo, key),
               "proposal": {"next_status": "Ready", "work_item_update": {"instructions": "Verify the saved change."}}}
    script = """
import json, os, signal, sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from codex_backlog import recovery_update as writer, recovery_transaction as tx
point=sys.argv[2]
def die():
    os.kill(os.getpid(), signal.SIGKILL)
replace=tx.durable_replace
def crash_replace(path,data,temp):
    replace(path,data,temp)
    if (point=='journal' and path.suffix=='.json') or (point in ('move','damaged-move') and path.suffix=='.md'):
        die()
tx.durable_replace=crash_replace
git=tx.git
def crash_git(repo,*args):
    result=git(repo,*args)
    if (point=='stage' and args[0]=='add') or (point=='commit' and args[0]=='commit'):
        die()
    return result
tx.git=crash_git
writer.main()
"""
    result = subprocess.run([sys.executable, "-c", script, str(Path(__file__).resolve().parents[1]), point],
                            cwd=repo, input=json.dumps(request), text=True)
    assert result.returncode == -9
    assert marker(repo, key).exists()
    reader = FileWorkItemProvider(repo)
    rows = reader.dispatch_events({"epic": None, "excluded": [], "outside": False,
        "paths": ["backlog/blocked", "backlog/defect-backlog"], "layout": "status-field"})
    assert [(r[0], r[1]) for r in rows if r[1] == key] == [("unblock", key)]
    assert observe(repo, key)
    assert not marker(repo, key).exists()
    assert git(repo, "log", "--format=%s").count("Recover waiting-parent to Ready") == 1
    assert git(repo, "diff", "--cached", "--name-only") == "unrelated"
    assert git(repo, "diff", "--name-only") == ""
    assert not old_path.exists()
    assert "(waiting-parent.md)" in series.read_text()
    assert (series.parent / "waiting-parent.md").read_text().count("Verify the saved change.") == 1
    if point == "damaged-move":
        assert original_head in (series.parent / "waiting-parent.md").read_text()
        assert b"Original text \xff." in subprocess.check_output(["git", "-C", str(repo), "show",
                                                                original_head + ":backlog/blocked/waiting-parent.md"])



@pytest.mark.parametrize("newer_commit", [True, False])
def test_intervening_author_keeps_their_changes(repo, monkeypatch, newer_commit):
    from codex_backlog import recovery_transaction as tx

    key = "waiting-parent"
    original = repo / "backlog/blocked/waiting-parent.md"
    real_finish = tx.finish

    def stop_before_write(repository, target):
        if tx.marker(repository, target).exists():
            raise RuntimeError("Stopped after recording intended change")
        return real_finish(repository, target)

    with monkeypatch.context() as patch:
        patch.setattr(tx, "finish", stop_before_write)
        with pytest.raises(RuntimeError, match="Stopped"):
            apply(repo, key, observe(repo, key), "Ready")
    data = original.read_text() + "\nNew instructions from another writer.\n"
    original.write_text(data)
    if newer_commit:
        git(repo, "commit", "-am", "New authorized instructions")
        assert observe(repo, key) and not tx.marker(repo, key).exists()
    else:
        with pytest.raises(ValueError, match="conflicts with an edit"):
            observe(repo, key)
        assert tx.marker(repo, key).exists()
    assert original.read_text() == data
    assert not (repo / "backlog/defect-backlog/waiting-parent.md").exists()


def test_malformed_checkpoint_on_blocked_item_preserves_other_dispatches(repo):
    key = "waiting-parent"
    path = repo / "backlog/blocked/waiting-parent.md"
    with path.open("a") as record:
        record.write("Checkpoint Branch: orphaned-reference\n")
    item(repo, "other-task", "Ready", "defect-backlog")
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Record unrelated ready task")
    rows = [r[:2] for r in events(repo)]
    assert ["ready", "other-task"] in rows
    assert ["unblock", key] in rows


def test_observe_recovery_returns_primary_and_verified_assignment_locators(repo, tmp_path, monkeypatch):
    key = "waiting-parent"
    relative = "backlog/blocked/waiting-parent.md"
    path = repo / relative
    branch = "work/checkpoint"
    with path.open("a") as record:
        record.write(f"Checkpoint Branch: {branch}\nCheckpoint Path: {relative}\n")
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Record checkpoint locator")
    workspace = tmp_path / "assigned"
    git(repo, "worktree", "add", "-b", branch, str(workspace), "HEAD")
    tip = git(workspace, "rev-parse", "HEAD")

    observed = run(repo, {"action": "observe_recovery", "item_id": key})

    assert observed["path"] == relative
    assert observed["primary_locator"] == {"path": relative, "revision": observed["revision"]}
    assert observed["verified_assignment"] == {
        "branch": branch, "path": relative, "commit": tip,
        "worktree": str(workspace.resolve()), "unpublished": False,
    }
    with (workspace / relative).open("a") as record:
        record.write("\nUnpublished assignment note.\n")
    assert run(repo, {"action": "observe_recovery", "item_id": key})["verified_assignment"][
        "unpublished"
    ] is True
    original_git = lifecycle_snapshot.git

    def duplicate_registration(repository, *args, **kwargs):
        result = original_git(repository, *args, **kwargs)
        if args == ("worktree", "list", "--porcelain", "-z"):
            return subprocess.CompletedProcess(result.args, result.returncode,
                                               result.stdout + result.stdout, result.stderr)
        return result

    monkeypatch.setattr(lifecycle_snapshot, "git", duplicate_registration)
    assert "verified_assignment" not in run(
        repo, {"action": "observe_recovery", "item_id": key}
    )


def test_observe_recovery_omits_invalid_or_absent_verified_assignment(repo):
    key = "waiting-parent"
    observed = run(repo, {"action": "observe_recovery", "item_id": key})
    assert observed["primary_locator"] == {"path": observed["path"], "revision": observed["revision"]}
    assert "verified_assignment" not in observed
    path = repo / observed["path"]
    with path.open("a") as record:
        record.write("Checkpoint Branch: work/one\nCheckpoint Branch: work/two\n"
                     f"Checkpoint Path: {observed['path']}\n")
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Record ambiguous checkpoint")

    ambiguous = run(repo, {"action": "observe_recovery", "item_id": key})

    assert "verified_assignment" not in ambiguous


def test_recovery_checks_current_epic_membership_before_reading_and_writing(repo):
    key = "waiting-parent"
    outside = "backlog/defect-backlog/new-epic"
    (repo / outside).mkdir(parents=True)
    query = {"action": "observe_recovery", "item_id": key, "epic": outside}
    observed = run(repo, query)
    assert observed["in_scope"] is False
    head = git(repo, "rev-parse", "HEAD")
    result = run(repo, {**query, "action": "apply_recovery", "revision": observed["revision"],
                        "proposal": {"next_status": "Ready", "work_item_update": None}})
    assert result["stale"] and git(repo, "rev-parse", "HEAD") == head
    assert run(repo, {**query, "epic": "backlog/blocked"})["in_scope"] is True


def test_count_runner_preserves_a_newer_ready_plan_after_publication(repo, tmp_path):
    """A concurrent committed edit keeps the Ready label but supersedes this recovery plan."""
    import asyncio
    from pathlib import Path
    import sys

    pytest.importorskip("backlog_harness")
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.process import Agents

    adapter = Path(__file__).resolve().parents[1]
    script = tmp_path / "edit_after_recovery.py"
    script.write_text(
        "import json, subprocess, sys\nfrom pathlib import Path\n"
        "sys.path.insert(0,sys.argv[1])\nfrom codex_backlog.recovery_update import run\n"
        "r=json.load(sys.stdin); result=run(Path.cwd(),r)\n"
        "if r['action']=='apply_recovery':\n"
        "    p=Path('backlog/defect-backlog/waiting-parent.md')\n"
        "    assert 'Test the original workspace.' in p.read_text()\n"
        "    p.write_text(p.read_text().replace('Test the original workspace.', 'Use the new workspace.'))\n"
        "    subprocess.run(['git','commit','--quiet','--only','-m','Change recovery plan','--',str(p)],check=True)\n"
        "print(json.dumps({r['action']:result}))\n"
    )
    state = tmp_path / "state"
    state.mkdir()
    agents = Agents({"state": str(state), "project": str(repo), "work_item_provider": {
        "type": "file", "layout": "status-field", "paths": ["backlog/blocked", "backlog/defect-backlog"],
        "command": [sys.executable, str(adapter / "ready-count.py")],
        "recovery_command": [sys.executable, str(script), str(adapter)],
    }}, lambda *_args, **_fields: None)
    async def assess(action, **fields):
        assert action == "assess_recovery"
        return {"next_status": "Ready", "work_item_update": {"instructions": "Test the original workspace."}}
    agents.ask = assess
    store = DispatchReceipts(state)
    result = asyncio.run(agents.unblock(epic=None, excluded=[], target="waiting-parent",
                                        evidence="original blocker", recovery_store=store))
    assert result["status"] == "superseded"
    assert store.ready_handoffs() == [] and store.pending_writes() == []
    assert git(repo, "log", "-1", "--format=%s") == "Change recovery plan"
    assert "Use the new workspace." in (repo / "backlog/defect-backlog/waiting-parent.md").read_text()


@pytest.mark.parametrize("entry", ["{bad\n```", '{"recorded_at": []}\n```', '{"delivery": true}\n```', '{"status":'])
def test_damaged_history_keeps_its_identity_and_does_not_starve_independent_blockers(repo, entry):
    damaged = item(repo, "damaged", "Blocked", "blocked", f"\n## LangGraph Execution Evidence\n\n```json\n{entry}\n")
    item(repo, "behind", "Ready", "defect-backlog", "\n## Dependencies\ndamaged.\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Save one damaged history entry")
    source = inventory(repo, scheduling_only=True)
    rows = {i["item_id"]: i for i in source["items"]}
    assert not source["global_errors"] and rows["behind"]["effective_state"] == "Waiting"
    repair = run(repo, {"action": "observe_recovery", "item_id": "damaged"})
    assert "execution history for damaged at line 8" in repair["scheduling_issue"]
    assert ("unblock", "waiting-parent") in {tuple(e[:2]) for e in events(repo)}
    assert apply(repo, "waiting-parent", observe(repo, "waiting-parent"), "Ready")["state"] == "Ready"
    with pytest.raises(ValueError, match="execution history for damaged at line 8"):
        apply(repo, "damaged", repair["revision"], "Ready")
    assert apply(repo, "damaged", repair["revision"], "User Action Required",
                 question="Which copy contains the original execution result?",
                 context="The saved result on line 8 is unreadable. Two copies are available.",
                 options=["Use the archived run.", "Use the signed report."])["state"] == "User Action Required"
    assert not damaged.exists()
    assert entry in (repo / "backlog/user-action-required/damaged.md").read_text()
    assert "damaged" not in {e[1] for e in events(repo)}


def test_replaying_developer_question_preserves_newer_scope_and_responses(repo, tmp_path_factory):
    key = "waiting-parent"
    apply(repo, key, observe(repo, key), "Ready")
    base = git(repo, "rev-parse", "HEAD")
    branch = "work/decision"
    checkout = tmp_path_factory.mktemp("assigned") / "work"
    git(repo, "worktree", "add", "-b", branch, str(checkout), base)
    (checkout / "backlog/defect-backlog" / (key + ".md")).unlink()
    item(checkout, key, "User Action Required", "user-action-required",
         "\n## User Action Required\n\n### Question for User\nMay the pilot use the replacement?\n"
         "\nThe original is unavailable.\n\n- Yes\n- No\n\n### Resolution\nPending.\n")
    git(checkout, "add", ".")
    git(checkout, "commit", "-m", "Request a decision")
    candidate = git(checkout, "rev-parse", "HEAD")
    request = dict(action="publish_worker_question", item_id=key, branch=branch, main_base=base,
                   worker_base=base, candidate=candidate)
    assert run(repo, {**request, "candidate": base})["unverified"]
    assert run(repo, {**request, "worker_base": candidate})["unverified"]
    answer = "Keep the original requirement."
    source = repo / "backlog/defect-backlog" / (key + ".md")
    with source.open("a") as handle:
        handle.write("\n## Scope decision\n" + answer + "\n")
    git(repo, "commit", "-am", "New scope decision")
    assert run(repo, request)["state"] == "Ready"
    assert answer in source.read_text()
    apply(repo, key, observe(repo, key), "User Action Required",
          question="Which scope takes precedence?", context="There are two requests.", options=["First", "Second"])
    head = git(repo, "rev-parse", "HEAD")
    assert run(repo, request)["state"] == "User Action Required"
    assert git(repo, "rev-parse", "HEAD") == head
    assert inventory(repo)["items"] and "Which scope takes precedence?" in git(repo, "show", f"HEAD:backlog/user-action-required/{key}.md")


@pytest.mark.parametrize("defect", ["missing", "unreadable", "broken-link", "edited-index"])
def test_damaged_series_allows_user_question_at_current_path(repo, defect):
    from codex_backlog.file_work_item_provider import FileWorkItemProvider

    key = "waiting-parent"
    path = repo / "backlog/blocked" / (key + ".md")
    index = repo / "backlog/defect-backlog/series/index.md"
    index.parent.mkdir(parents=True)
    extra = "Series: backlog/defect-backlog/series/index.md"
    path.write_text(path.read_text().replace("Type: Defect", extra + "\nType: Defect"))
    if defect == "unreadable":
        index.write_bytes(b"\xff")
    elif defect == "broken-link":
        index.write_text("# Index\n[Unrelated](other.md)\n")
    elif defect == "edited-index":
        index.write_text("[Item](../../blocked/waiting-parent.md)\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Record series membership")
    if defect == "edited-index":
        with index.open("a") as f:
            f.write("Unpublished author's edit\n")
    before = index.read_bytes() if index.exists() else None
    version = observe(repo, key)
    question = "Which source should the harness use to restore the required order?"
    context = "The series index is damaged. The original work depends on its order."
    result = apply(repo, key, version, "User Action Required", question=question,
                   context=context, options=["Use the release plan", "Use the archived index"])
    assert result["state"] == "User Action Required"
    row = next(row for row in inventory(repo)["items"] if row["item_id"] == key)
    assert FileWorkItemProvider(repo).decision_target(row)["observed"]["locator"] == str(path.relative_to(repo))
    assert row["user_action"]["question"] == question and row["user_action"]["answer_guidance"] == context
    assert (index.read_bytes() if index.exists() else None) == before
    assert git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD") == str(path.relative_to(repo))
    head = git(repo, "rev-parse", "HEAD")
    apply(repo, key, version, "User Action Required", question=question, context=context, options=[])
    assert git(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("next_state", ["Ready", "User Action Required"])
def test_corrupt_body_recovery_preserves_original_bytes_and_scope(repo, next_state):
    key = "waiting-parent"
    source = "backlog/blocked/" + key + ".md"
    broken = (repo / source).read_bytes() + b"\n## Instructions\nUse \xff and keep the release frozen.\n"
    (repo / source).write_bytes(broken)
    git(repo, "commit", "-am", "Save original release instructions")
    item(repo, "independent", "Blocked", "blocked")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Independent work")
    snap = inventory(repo, scheduling_only=True)
    assert not snap["global_errors"]
    assert "UTF-8" in snap["scheduling_issues"][key] and key in snap["scheduling_issues"]
    assert {r[1] for r in events(repo) if r[0] == "unblock"} >= {key, "independent"}
    rev = observe(repo, key)
    with pytest.raises(ValueError, match="restor"):
        apply(repo, key, rev, "Ready")
    with pytest.raises(ValueError):
        apply(repo, key, rev, "Queued")
    apply(repo, "independent", observe(repo, "independent"), "Ready", instructions="Run the independent checks.")
    update = ({"instructions": "Restore the instructions from the original release plan and verify the recovered text."}
              if next_state == "Ready" else {"question": "Which release plan has the original instructions?",
                  "context": "The saved work item contains unreadable text.", "options": ["June plan", "July plan"]})
    original_head = git(repo, "rev-parse", "HEAD")
    assert apply(repo, key, rev, next_state, **update)["state"] == next_state
    row = next(r for r in inventory(repo)["items"] if r["item_id"] == key)
    current = (repo / row["path"]).read_text()
    assert f"{original_head}:{source}" in current and "before resuming" in current
    assert subprocess.check_output(["git", "-C", str(repo), "show", f"{original_head}:{source}"]) == broken
    if next_state == "User Action Required":
        assert row["user_action"]["question"] == update["question"]
    else:
        assert row["eligible"] and update["instructions"] in current
    assert git(repo, "status", "--porcelain") == ""


def test_repaired_or_unpublished_bytes_cannot_be_replaced_by_stale_recovery(repo):
    key = "waiting-parent"
    path = repo / "backlog/blocked/waiting-parent.md"
    healthy = path.read_bytes()
    dirty = healthy + b"\n## Notes\n\xff"
    path.write_bytes(dirty)
    rev = observe(repo, key)
    head = git(repo, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="unpublished"):
        apply(repo, key, rev, "Ready", instructions="Restore instructions from the release plan.")
    assert path.read_bytes() == dirty and git(repo, "rev-parse", "HEAD") == head
    path.write_bytes(healthy)
    assert apply(repo, key, rev, "Ready", instructions="Restore instructions from the release plan.")["stale"]
    assert path.read_bytes() == healthy and git(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize(("old", "new"), [
    ("Only the discount test.", "Only the discount test."),
    ("Only the discount test.", "Also change the pricing contract."),
    ("Run after independent review.", "Run immediately."),
    ("fixture: percentage", "fixture: fixed-amount"),
])
def test_worker_handoff_compares_the_whole_question(repo, tmp_path_factory, old, new):
    key = "waiting-parent"
    apply(repo, key, observe(repo, key), "Ready")
    section = ("\n## Current User Action Required\n\n### Question for User\n\n"
               "May this test change?\n\n- Approve\n- Keep the original\n\n"
               "### Resolution\n\n{resolution}\n\n### Conditions\n\n"
               "```text\n## Example fixture\n{terms}\n```\n")
    ready = repo / f"backlog/defect-backlog/{key}.md"
    ready.write_text(ready.read_text() + section.format(resolution="Answered. Approve.", terms=old))
    git(repo, "commit", "-am", "Record the answer and its limits")
    base = git(repo, "rev-parse", "HEAD")
    branch = "work/decision"
    checkout = tmp_path_factory.mktemp("assigned") / "work"
    git(repo, "worktree", "add", "-b", branch, str(checkout), base)
    (checkout / ready.relative_to(repo)).unlink()
    question = item(checkout, key, "User Action Required", "user-action-required",
                    section.format(resolution="Pending.", terms=new))
    git(checkout, "add", ".")
    git(checkout, "commit", "-m", "Request a scoped decision")
    candidate = git(checkout, "rev-parse", "HEAD")
    request = dict(action="publish_worker_question", item_id=key, branch=branch,
                   main_base=base, worker_base=base, candidate=candidate)
    response = run(repo, request)
    if old == new:
        assert response["state"] == "Ready"
        assert git(repo, "rev-parse", "HEAD") == base
    else:
        assert response["state"] == "User Action Required"
        current = (repo / question.relative_to(checkout)).read_text()
        assert f"Commit: {candidate}" in current and f"Branch: {branch}" in current
        assert current.rstrip().endswith(section.format(resolution="Pending.", terms=new).strip())
        assert "Answered. Approve." in current
    head = git(repo, "rev-parse", "HEAD")
    assert run(repo, request)["state"] == response["state"]
    assert git(repo, "rev-parse", "HEAD") == head


def answered_assignment(repo, tmp_path_factory, change, *, durable=False, kind="answer", delayed=False, answer=None,
                        native=False):
    """Use the actual publication, rewrite, Git answer and recovery commands."""
    import hashlib
    import json

    from codex_backlog.provider import revision

    key = "waiting-parent"
    apply(repo, key, observe(repo, key), "Ready")
    ready = f"backlog/defect-backlog/{key}.md"
    pending = f"backlog/user-action-required/{key}.md"
    if delayed:
        item(repo, "prerequisite", "Running", "defect-backlog")
        git(repo, "add", "backlog")
        git(repo, "commit", "-m", "Add unfinished prerequisite")
    if native:
        assert prepare_ready(repo, key) == {"status": "stale"}
        prepared = prepare_ready(repo, key)["item"]
        branch, checkout = prepared["branch"], Path(prepared["worktree"])
        header = (checkout / ready).read_text().partition("\n## ")[0]
        registration = "".join(line + "\n" for line in header.splitlines()
                               if line.startswith(("Preparation Base:", "Checkpoint Branch:", "Checkpoint Path:")))
    else:
        branch = "work/decision"
        checkout = tmp_path_factory.mktemp("assigned") / "work"
        git(repo, "worktree", "add", "-b", branch, str(checkout))
        registration = ""
    base = git(repo, "rev-parse", "HEAD")
    (checkout / ready).unlink()
    item(checkout, key, "User Action Required", "user-action-required",
         registration + ("\n## Dependencies\nprerequisite.\n" if delayed else "") +
         "\n## Current User Action Required\n\n### Question for User\n\nChange the expected evaluation result?\n\n"
         "- Update the test.\n- Keep the original.\n\n### Resolution\n\nPending.\n")
    git(checkout, "add", ".")
    git(checkout, "commit", "-m", "Request permission to update the evaluation")
    checkpoint = git(checkout, "rev-parse", "HEAD")
    run(repo, dict(action="publish_worker_question", item_id=key, branch=branch, main_base=base,
                   worker_base=base, candidate=checkpoint))
    question = "Should the test pass when the developer refuses to change the discount rule?"
    choice = "Update only the test. Keep the pricing rule. Wait for the results fix before rerunning."
    rewritten = (repo / pending).read_text().replace("## Current User Action Required",
                                                    "## Previous wording of the scope decision")
    if change == "new question":
        rewritten += "\n## Separate decision\nThis is a request for a different fixture.\n"
    if change == "invalid branch":
        rewritten = rewritten.replace("Branch: work/decision", "Branch: work..decision")
    if change in {"missing source question", "wrong assignment identity"}:
        other = tmp_path_factory.mktemp("other") / "checkout"
        git(repo, "worktree", "add", "-b", "work/other", str(other), checkpoint)
        if change == "missing source question":
            (other / pending).unlink()
        else:
            path = other / pending
            path.write_text(path.read_text().replace(f"Work Item ID: {key}", "Work Item ID: another-item"))
        git(other, "commit", "-am", "Save a different assignment")
        rewritten = rewritten.replace("Branch: work/decision", "Branch: work/other").replace(checkpoint, git(other, "rev-parse", "HEAD"))
    if change == "altered original":
        import re
        old_body = rewritten.partition("## Previous wording of the scope decision\n")[2].strip()
        new_body = old_body.replace("Change the expected evaluation result?", "Change the pricing contract?")
        rewritten = re.sub(r"Question SHA256: \w+", "Question SHA256: " + hashlib.sha256(new_body.encode()).hexdigest(),
                           rewritten.replace(old_body, new_body))
    rewritten += f"\n## User Action Required\n\n### Question for User\n\n{question}\n\n- {choice}\n\n### Resolution\nPending.\n"
    if change == "malformed resolution":
        rewritten = rewritten.replace("### Resolution\nPending.",
                                      "### Constraint example\n```text\nKeep the original pricing rule.\n```\n\n### Resolution\nPending.")
    (repo / pending).write_text(rewritten)
    git(repo, "commit", "-am", "Explain what this test checks")
    if delayed:
        # Published question retains the primary item's original dependency scope.
        rewritten += "\n## Dependencies\nprerequisite.\n"
        (repo / pending).write_text(rewritten)
        git(repo, "commit", "-am", "Bind the required predecessor")
    if change == "prior readiness":
        from codex_backlog.human_submission import PROTOCOL, _section
        rewritten += _section("Human Submission Readiness", {
            "protocol": PROTOCOL, "schema_version": 1, "decision_id": "f" * 64,
            "prior_locator": ready, "prior_revision": "a" * 64, "outcome_sha256": "b" * 64,
        })
        (repo / pending).write_text(rewritten)
        git(repo, "commit", "-am", "Preserve an older decision's readiness evidence")
    choice = choice if answer is None else answer
    request = dict(project=str(repo), workspace=str(repo), item_id=key,
                   decision=dict(kind=kind, answer=choice if kind == "answer" else None),
                   observed=dict(locator=pending, candidate=None, question=question,
                                 revision=revision(pending, rewritten.encode()) if change != "wrong revision" else "stale"))
    identity = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    request["decision_id"] = identity
    if durable:
        from codex_backlog import human_submission
        human_submission.save(repo, request)
        # Publication must bind the assessment, while assignment recovery must
        # still find the original source before saving appended its receipt.
        git(repo, "commit", "--allow-empty", "-m", "Unrelated intervening commit")
        evidence = human_submission.assessment(repo, request)
        result = human_submission.publish(repo, request, {
            "decision_id": identity, "revision": evidence["revision"], "action": "resume",
            "reason": "The answer selects the test change and preserves the pricing rule.",
            "next_action": "Apply only the saved answer and wait for the results fix before rerunning.",
        })
        assert result["state"] == ("Waiting" if delayed else "Ready")
        answered = (repo / ready).read_text()
        return key, checkout, ready, answered, branch, checkpoint, question, choice, identity
    outcome = dict(item_id=key, decision_id=identity, status="applied", persisted=True, resolution="answered", state="Ready")
    record = (f"\n## Recorded Human Decision\n\nDecision ID: {identity}\n\nComplete Submission:\n\n```json\n"
              + json.dumps(request) + "\n```\n\nRecorded Result:\n\n```json\n" + json.dumps(outcome) + "\n```\n")
    answered = rewritten.replace("Status: User Action Required", "Status: Ready").removesuffix("Pending.\n") + "Answered.\n" + record
    if change == "malformed resolution":
        answered = answered.replace("### Resolution\nAnswered.", "### Resolution\nPending.Answered.")
    (repo / pending).unlink()
    (repo / ready).write_text(answered)
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Apply the human answer to the observed revision")
    if change == "branch moved":
        git(checkout, "commit", "--allow-empty", "-m", "Newer assignment checkpoint")
    elif change == "unpublished question":
        with (checkout / pending).open("a") as record:
            record.write("\n## New request\nReplace another fixture.\n")
    elif change == "new main instruction":
        (repo / ready).write_text(answered + "\n## Later user instruction\nKeep the old test after all.\n")
        git(repo, "commit", "-am", "Change scope after the original answer")
    return key, checkout, ready, answered, branch, checkpoint, question, choice, identity


def repaired_assignment(repo, tmp_path_factory):
    from codex_backlog.assignment_repair import replace_resolution
    from codex_backlog.provider import revision

    key, checkout, path, answered, _, _, _, choice, _ = answered_assignment(
        repo, tmp_path_factory, "malformed resolution")
    answer_commit = git(repo, "rev-parse", "HEAD")
    plan = "\n## Recovery Plan\n\nKeep the saved answer and all original restrictions.\n"
    (repo / path).write_text(answered + plan)
    git(repo, "commit", "-am", "Preserve a recovery constraint")
    corrected = replace_resolution(answered + plan, "Pending.Answered.", "Answered.")
    (repo / path).write_text(corrected)
    git(repo, "commit", "-am", "Correct only the malformed resolution label")
    correction = git(repo, "rev-parse", "HEAD")
    timeout = "\n## Blocked Evidence\n\nConcrete Blocker: Historical preparation timeout.\nBlocker Owner: Harness\n"
    primary = corrected + timeout
    (repo / path).write_text(primary)
    git(repo, "commit", "-am", "Retain timeout evidence after label correction")
    pending = f"backlog/user-action-required/{key}.md"
    old = (checkout / pending).read_text()
    copy_appendix = "\n\n## Recorded Human Decision" + answered.split("\n## Recorded Human Decision", 1)[1] + plan + timeout
    copied = replace_resolution(old, "Pending.", "Answered.\n\n" + choice).replace(
        "Status: User Action Required", "Status: Ready", 1).rstrip() + copy_appendix
    (checkout / pending).unlink()
    (checkout / path).write_text(copied)
    git(checkout, "add", "backlog")
    git(checkout, "commit", "-m", "Copy the exact saved answer")
    copy_commit = git(checkout, "rev-parse", "HEAD")
    appendix = "\n## Recovery Execution\n\nRecovery only; product work has not resumed.\n"
    worker = copied.replace("Status: Ready", "Status: Running", 1) + appendix
    (checkout / path).write_text(worker)
    git(checkout, "commit", "-am", "Start bounded recovery")
    return checkout, path, {"action": "observe_assignment_repair", "item_id": key, "manifest": {
        "schema_version": 1, "primary_revision": revision(path, primary.encode()),
        "answer_commit": answer_commit, "correction_commit": correction, "primary_appendix": plan + timeout,
        "copy_commit": copy_commit, "copy_appendix": copy_appendix, "worker_appendix": appendix,
        "worker_head": git(checkout, "rev-parse", "HEAD"), "worker_revision": revision(path, worker.encode()),
    }}


def test_explicit_assignment_repair_verifies_history_without_mutation(repo, tmp_path_factory, monkeypatch):
    from codex_backlog import recovery_transaction

    checkout, _path, request = repaired_assignment(repo, tmp_path_factory)
    main_head, worker_head = git(repo, "rev-parse", "HEAD"), git(checkout, "rev-parse", "HEAD")
    assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": request["item_id"]})
    monkeypatch.setattr(recovery_transaction, "finish", lambda *args: pytest.fail("Read-only proof tried publication"))
    proof = run(repo, request)
    assert proof["historical_ready_verified"] and proof["handoff_confirmed"] and proof["observed_after_start"]
    assert proof["automatic_dispatch"] is False
    assert proof["answered_assignment"]["answer"].startswith("Update only the test.")
    assert run(repo, request) == proof
    assert git(repo, "rev-parse", "HEAD") == main_head and git(checkout, "rev-parse", "HEAD") == worker_head
    assert not git(repo, "status", "--porcelain") and not git(checkout, "status", "--porcelain")


@pytest.mark.parametrize("change", ["primary dirty", "worker dirty", "stale revision", "advanced worker",
                                 "changed answer", "changed question", "new constraint", "copy changed",
                                 "duplicate item", "primary journal", "worker journal", "wrong correction",
                                 "worker constraint removed", "fenced terms", "candidate changed", "worker revision"])
def test_explicit_assignment_repair_rejects_unreviewed_or_uncertain_state(repo, tmp_path_factory, change):
    import hashlib
    from pathlib import Path

    from codex_backlog.provider import revision

    checkout, path, request = repaired_assignment(repo, tmp_path_factory)
    manifest = request["manifest"]
    if change == "primary dirty":
        (repo / path).write_text((repo / path).read_text() + "\nDirty\n")
    elif change == "worker dirty":
        (checkout / path).write_text((checkout / path).read_text() + "\nDirty\n")
    elif change == "stale revision":
        manifest["primary_revision"] = "0" * 64
    elif change == "worker revision":
        manifest["worker_revision"] = "0" * 64
    elif change == "advanced worker":
        git(checkout, "commit", "--allow-empty", "-m", "A newer assignment")
    elif change in {"changed answer", "changed question", "new constraint", "fenced terms", "candidate changed"}:
        text = (repo / path).read_text()
        if change == "changed answer":
            text = text.replace("Update only the test.", "Change the pricing rule.")
        elif change == "changed question":
            text = text.replace("Should the test pass", "Should the test fail")
        elif change == "fenced terms":
            text = text.replace("```text\nKeep the original pricing rule.", "```text\nReplace the pricing rule.")
        elif change == "candidate changed":
            text = text.replace('"candidate": null', '"candidate": "' + "a" * 40 + '"')
        else:
            text += "\n## New restriction\nDo not resume.\n"
        (repo / path).write_text(text)
        git(repo, "commit", "-am", "New primary scope")
        manifest["primary_revision"] = revision(path, text.encode())
    elif change == "copy changed":
        manifest["copy_commit"] = manifest["worker_head"]
    elif change == "duplicate item":
        (checkout / "backlog/defect-backlog/duplicate.md").write_bytes((checkout / path).read_bytes())
        git(checkout, "add", "backlog")
        git(checkout, "commit", "-m", "Duplicate work item identity")
        manifest["worker_head"] = git(checkout, "rev-parse", "HEAD")
    elif change.endswith("journal"):
        target = repo if change == "primary journal" else checkout
        pending = target / Path(git(target, "rev-parse", "--git-path", "backlog-harness-recovery")) / (
            hashlib.sha256(request["item_id"].encode()).hexdigest() + ".json")
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text("{}")
    elif change == "wrong correction":
        manifest["correction_commit"] = manifest["answer_commit"]
    else:
        text = (checkout / path).read_text().replace("Keep the saved answer and all original restrictions.", "Discard restrictions.")
        (checkout / path).write_text(text)
        git(checkout, "commit", "-am", "Change retained constraint")
        manifest["worker_head"] = git(checkout, "rev-parse", "HEAD")
        manifest["worker_revision"] = revision(path, text.encode())
    heads = (git(repo, "rev-parse", "HEAD"), git(checkout, "rev-parse", "HEAD"))
    with pytest.raises(ValueError):
        run(repo, request)
    assert heads == (git(repo, "rev-parse", "HEAD"), git(checkout, "rev-parse", "HEAD"))


@pytest.mark.parametrize("kind", ["answer", "allow"])
def test_durable_submission_recovers_exact_assignment(repo, tmp_path_factory, kind):
    key, _, ready, answered, branch, checkpoint, question, choice, identity = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=True, kind=kind)
    current = run(repo, {"action": "observe_recovery", "item_id": key})
    binding = current["answered_assignment"]
    assert binding == {"branch": branch, "checkpoint": checkpoint, "decision_id": identity,
                       "original_request": binding["original_request"],
                       "answered_request": binding["answered_request"],
                       "decision": {"kind": kind, "answer": choice if kind == "answer" else None}}
    assert "Change the expected evaluation result?" in binding["original_request"]
    assert question in binding["answered_request"]
    assert "Recorded Human Decision" not in answered
    head = git(repo, "rev-parse", "HEAD")
    assert run(repo, {"action": "observe_recovery", "item_id": key})["answered_assignment"] == binding
    assert git(repo, "rev-parse", "HEAD") == head and (repo / ready).read_text() == answered


def promote_answer(repo, key):
    prerequisite = repo / "backlog/defect-backlog/prerequisite.md"
    delivered = repo / "backlog/completed-backlog/defects/prerequisite.md"
    delivered.parent.mkdir(parents=True, exist_ok=True)
    delivered.write_text(prerequisite.read_text().replace("Status: Running", "Status: Completed"))
    prerequisite.unlink()
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Deliver the prerequisite")
    query = {"action": "observe_recovery", "item_id": key, "reconciliation": {"evidence": "dependency delivered"}}
    observation = run(repo, query)
    return run(repo, {**query, "action": "apply_recovery", "revision": observation["revision"],
                      "reconciliation": {"evidence": "dependency delivered",
                                         "fingerprint": observation["reconciliation"]["fingerprint"]},
                      "proposal": {"next_status": "Ready", "work_item_update": None}})


def answer_copy_request(repo, key):
    query = {"action": "observe_recovery", "item_id": key,
             "reconciliation": {"evidence": "saved assignment requires the recorded answer"}}
    observed = run(repo, query)
    return {**query, "action": "apply_recovery", "revision": observed["revision"],
            "reconciliation": {**query["reconciliation"], "fingerprint": observed["reconciliation"]["fingerprint"]},
            "answered_assignment": observed["answered_assignment"], "restore_worker_answer": True,
            "proposal": {"next_status": "Ready", "work_item_update": None}}


def prepare_ready(repo, key):
    observed = run(repo, {"action": "observe_recovery", "item_id": key})
    return run(repo, {"action": "prepare_ready_assignment", "item_id": key,
                      "dispatch_revision": observed["dispatch_revision"]})


@pytest.mark.parametrize("native", [False, True])
def test_ready_preparation_copies_answer_into_bound_assignment(repo, tmp_path_factory, native):
    key, checkout, ready, answered, branch, _, _, _, decision_id = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=True, native=native)
    request = answer_copy_request(repo, key)
    assert request["answered_assignment"]["decision_id"] == decision_id
    assert request["answered_assignment"]["branch"] == branch
    primary = git(repo, "rev-parse", "HEAD")
    prepared = prepare_ready(repo, key)
    assert prepared["item"] == {"id": key, "worktree": str(checkout), "branch": branch}
    assert confirm_answer_copy(repo, request)
    tip = git(checkout, "rev-parse", "HEAD")
    assert prepared == {"status": "prepared", "commit": tip, "path": ready, "item": prepared["item"]}
    assert prepare_ready(repo, key) == prepared
    assert git(checkout, "rev-parse", "HEAD") == tip
    assert git(repo, "rev-parse", "HEAD") == primary
    assert (repo / ready).read_text() == answered
    assert git(checkout, "branch", "--show-current") == branch


def test_ready_preparation_reuses_exact_legacy_checkpoint(repo, tmp_path_factory):
    key = "legacy-ready"
    branch = "work/legacy-ready"
    checkout = tmp_path_factory.mktemp("assigned") / "work"
    relative = f"backlog/defect-backlog/{key}.md"
    source = item(repo, key, "Ready", "defect-backlog",
                  f"Checkpoint Branch: {branch}\nCheckpoint Path: {relative}\n")
    git(repo, "add", str(source))
    git(repo, "commit", "-m", "Record legacy assignment")
    git(repo, "worktree", "add", "-b", branch, str(checkout))
    assert prepare_ready(repo, key) == {"status": "prepared", "commit": git(checkout, "rev-parse", "HEAD"),
                                       "path": relative, "item": {
        "id": key, "worktree": str(checkout), "branch": branch,
    }}
    journal = recovery_transaction.marker(checkout, key)
    journal.parent.mkdir(parents=True)
    journal.write_text("{}")
    with pytest.raises(ValueError, match="unfinished provider transaction"):
        prepare_ready(repo, key)
    assert journal.read_text() == "{}"
    journal.unlink()
    (checkout / relative).write_text("Unpublished assignment changes\n")
    assert prepare_ready(repo, key) == {"status": "preserved"}
    assert (checkout / relative).read_text() == "Unpublished assignment changes\n"


@pytest.mark.parametrize("change", [None, "worker-dirty", "worker-tip", "primary-locator"])
def test_legacy_controller_selects_and_prepares_exact_file_offer(repo, tmp_path, change):
    import asyncio
    import sys

    from backlog_harness.engine import Harness, Item
    from backlog_harness.work_item_provider import FileWorkItemProvider

    key = "legacy-controller-ready"
    path = item(repo, key, "Ready", "defect-backlog")
    git(repo, "add", str(path))
    git(repo, "commit", "-m", "Offer Ready work to the legacy scheduler")
    state = tmp_path / "controller-state"
    state.mkdir()
    adapter = Path(__file__).resolve().parents[1]
    provider = FileWorkItemProvider(
        str(repo), ["backlog/defect-backlog"], "status-field",
        [sys.executable, str(adapter / "ready-count.py")], state=str(state),
        recovery_command=[sys.executable, str(adapter / "recover-item.py")],
    )

    class Access:
        async def ready(self, *args, **kwargs):
            pytest.fail("The configured file provider owns selection and fresh preparation")

    launched = []
    engine = Harness(Access(), None, None, lambda *args, **kwargs: None, capacity=1,
                     work_item_provider=provider)
    engine.dispatch = launched.append
    workspace = repo / ".worktrees" / key
    relative = path.relative_to(repo)

    async def exercise():
        assert not await engine.fill()
        assert not launched and not workspace.exists()
        assert "Preparation Base:" in path.read_text()
        if change is None:
            assert await engine.fill()
            return
        event, = [offer for offer in await provider.dispatch_events(epic=None, outside=False, excluded=[])
                  if offer[:2] == ["ready", key]]
        prepare = provider.prepare_ready_assignment

        async def pause_after_preparation(*args, **kwargs):
            result = await prepare(*args, **kwargs)
            if not kwargs:
                engine.paused = True
            return result

        provider.prepare_ready_assignment = pause_after_preparation
        assert await engine.fill(event=event)
        assert not launched and engine.pending
        provider.prepare_ready_assignment = prepare
        if change == "worker-dirty":
            (workspace / relative).write_text("Unpublished edit\n")
        elif change == "worker-tip":
            git(workspace, "commit", "--allow-empty", "-m", "Advance worker tip while paused")
        else:
            moved = repo / "backlog/defect-backlog/subdir" / path.name
            moved.parent.mkdir()
            git(repo, "mv", str(path), str(moved))
            git(repo, "commit", "-m", "Move unchanged item within provider scope")
            offers = await provider.dispatch_events(epic=None, outside=False, excluded=[])
            assert event in offers
        engine.paused = False
        await engine.cycle()
        assert not launched and not engine.pending

    asyncio.run(exercise())
    if change is None:
        assert launched == [Item(key, str(workspace), f"work-item/{key}")]
        assert (workspace / relative).read_bytes() == path.read_bytes()


def test_manual_recovery_preserves_unverified_ready_and_launches_independent_item(repo, tmp_path):
    import asyncio
    import sys

    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.engine import Harness, Item
    from backlog_harness.work_item_provider import FileWorkItemProvider

    blocked, healthy = "a-preserved", "b-healthy"
    state = tmp_path / "controller-state"
    state.mkdir()
    checkout = tmp_path / "preserved-checkout"
    branch = f"work-item/{blocked}"
    relative = f"backlog/defect-backlog/{blocked}.md"
    source = item(repo, blocked, "Ready", "defect-backlog",
                  f"Checkpoint Branch: {branch}\nCheckpoint Path: {relative}\n")
    independent = item(repo, healthy, "Ready", "defect-backlog")
    git(repo, "add", str(source), str(independent))
    git(repo, "commit", "-m", "Offer preserved and independent Ready items")
    git(repo, "worktree", "add", "-b", branch, str(checkout))
    worker_tip = git(checkout, "rev-parse", "HEAD")
    original = source.read_bytes()
    preserved = original + b"\nSaved answer with spaces.  \n"
    (checkout / relative).write_bytes(preserved)
    adapter = Path(__file__).resolve().parents[1]
    provider = FileWorkItemProvider(
        str(repo), ["backlog/defect-backlog"], "status-field",
        [sys.executable, str(adapter / "ready-count.py")], state=str(state),
        recovery_command=[sys.executable, str(adapter / "recover-item.py")],
    )

    class Access:
        async def ready(self, *args, **kwargs):
            pytest.fail("Manual recovery must stop before calling Access.ready")

    receipts = DispatchReceipts(state)
    emitted, launched = [], []
    engine = Harness(
        Access(), None, None, lambda event, **fields: emitted.append((event, fields)),
        capacity=1, work_item_provider=provider, receipts=receipts, manual_recovery=True,
    )
    engine.dispatch = launched.append

    async def exercise():
        offers = await provider.dispatch_events(epic=None, outside=False, excluded=[])
        blocked_offer, = [tuple(offer) for offer in offers if offer[:2] == ["ready", blocked]]
        for _ in range(5):
            await engine.evidence_cycle()
            await asyncio.gather(*list(engine.preparing.values()))
            if launched:
                break
        intervention, = receipts.manual_interventions()
        assert intervention[:3] == blocked_offer
        assert "could not verify a conditional Ready assignment" in intervention[3]
        healthy_assignment = Item(healthy, str(repo / ".worktrees" / healthy), f"work-item/{healthy}")
        assert launched == [healthy_assignment]
        assert source.read_bytes() == original
        assert (checkout / relative).read_bytes() == preserved
        assert git(checkout, "rev-parse", "HEAD") == worker_tip

        await engine.evidence_cycle()
        await asyncio.gather(*list(engine.preparing.values()))
        assert launched == [healthy_assignment]
        assert receipts.manual_interventions() == [intervention]

        repaired = preserved + b"\nRoot reviewed and published the Ready checkpoint.\n"
        for workspace in (checkout, repo):
            (workspace / relative).write_bytes(repaired)
            git(workspace, "add", relative)
            git(workspace, "commit", "-m", "Publish root-reviewed Ready checkpoint")
        offers = await provider.dispatch_events(epic=None, outside=False, excluded=[])
        revised_offer, = [tuple(offer) for offer in offers if offer[:2] == ["ready", blocked]]
        assert revised_offer != blocked_offer
        await engine.evidence_cycle()
        await asyncio.gather(*list(engine.preparing.values()))
        assert launched == [healthy_assignment, Item(blocked, str(checkout), branch)]
        assert receipts.finished(blocked_offer) == "superseded"

        held_merge = ("merge", healthy, "held-delivery")
        merge = ("merge", blocked, "verified-delivery")
        receipts.manual_intervention(held_merge, "Integration needs root inspection")
        async def merge_offers(**kwargs):
            return [held_merge, merge]
        integrated = []
        async def integrate(event):
            integrated.append(event)
        provider.dispatch_events = merge_offers
        engine.integrate_evidence = integrate
        await engine.evidence_cycle()
        await engine.merge_job
        assert integrated == [merge]
        assert receipts.manual_interventions() == [(*held_merge, "Integration needs root inspection")]

    asyncio.run(exercise())
    assert [fields["item"] for event, fields in emitted if event == "recovery_required"] == [blocked]


def confirm_answer_copy(repo, request):
    return run(repo, {"action": "observe_recovery", "item_id": request["item_id"],
                      "expected_proposal": request["proposal"],
                      "expected_answer": request["answered_assignment"]})["handoff_confirmed"]


@pytest.mark.parametrize("flow", ["legacy", "answer", "allow", "delayed-answer", "delayed-allow"])
def test_native_answer_copy_and_confirmation(repo, tmp_path_factory, flow):
    from codex_backlog.assignment_answer import question_body, question_scope, recorded_submission
    from codex_backlog.human_submission import RECEIPT, _records
    from codex_backlog.provider import _provider_context

    kind = "allow" if flow.endswith("allow") else "answer"
    key, checkout, ready, _, _, _, _, choice, identity = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=flow != "legacy", kind=kind,
        delayed=flow.startswith("delayed"))
    if flow.startswith("delayed"):
        assert promote_answer(repo, key)["state"] == "Ready"
    request = answer_copy_request(repo, key)
    primary = git(repo, "rev-parse", "HEAD")
    native_readback = {"action": "observe_recovery", "item_id": key, "expected_proposal": request["proposal"],
                       "expected_answer": request["answered_assignment"]}
    assert not run(repo, native_readback)["handoff_confirmed"]
    assert not confirm_answer_copy(repo, request)
    assert run(repo, request)["state"] == "Ready"
    assert confirm_answer_copy(repo, request)
    assert run(repo, native_readback)["handoff_confirmed"]
    text = (checkout / ready).read_text()
    question = _provider_context(text, "User Action Required")[1]
    assert question["resolved"] and question["resolution"] == ("Approved." if kind == "allow" else "Answered.")
    assert question_scope(question_body(text, question), question["resolution"]) == question_scope(
        request["answered_assignment"]["original_request"], "Pending.")
    decision = (recorded_submission(text) if flow == "legacy" else list(_records(text, RECEIPT))[-1]["request"])
    assert decision["decision_id"] == identity
    assert decision["decision"] == {"kind": kind, "answer": choice if kind == "answer" else None}
    assert not (checkout / f"backlog/user-action-required/{key}.md").exists()
    head = git(checkout, "rev-parse", "HEAD")
    assert run(repo, request)["state"] == "Ready"  # Retry does not duplicate the decision or commit.
    assert git(checkout, "rev-parse", "HEAD") == head
    assert git(repo, "rev-parse", "HEAD") == primary
    assert git(checkout, "status", "--porcelain") == ""
    # Default selection still rejects a moved checkpoint. Only exact-copy
    # confirmation may accept the newly committed assignment.
    assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": key})


@pytest.mark.parametrize("durable", [False, True])
def test_native_answer_copy_keeps_answer_markdown_inside_the_record(repo, tmp_path_factory, durable):
    from codex_backlog.assignment_answer import recorded_submission
    from codex_backlog.human_submission import RECEIPT, _records
    from codex_backlog.provider import _provider_context

    answer = "Keep every restriction.\n\n## Recovery Plan\nDo not treat this quoted heading as a new plan.\n```json\n{}\n```"
    key, checkout, ready, *_ = answered_assignment(repo, tmp_path_factory, "same scope", durable=durable, answer=answer)
    request = answer_copy_request(repo, key)
    run(repo, request)
    text = (checkout / ready).read_text()
    record = list(_records(text, RECEIPT))[-1]["request"] if durable else recorded_submission(text)
    assert record["decision"]["answer"] == answer
    assert _provider_context(text, "User Action Required")[1]["resolution"] == "Answered."
    assert "\n## Recovery Plan\n" not in text
    assert confirm_answer_copy(repo, request)


@pytest.mark.parametrize("change", ["dirty", "branch moved", "occupied destination", "answer", "decision",
                                    "checkpoint", "question", "primary revision", "proposal"])
def test_native_answer_copy_rejects_changed_inputs(repo, tmp_path_factory, change):
    key, checkout, ready, _, _, _, _, _, _ = answered_assignment(repo, tmp_path_factory, "same scope")
    request = answer_copy_request(repo, key)
    pending = checkout / f"backlog/user-action-required/{key}.md"
    if change == "dirty":
        pending.write_text(pending.read_text() + "\n## Constraint\nKeep this edit.\n")
    elif change == "branch moved":
        git(checkout, "commit", "--allow-empty", "-m", "New assignment")
    elif change == "occupied destination":
        (checkout / ready).write_text("Keep this file.\n")
    elif change == "primary revision":
        request["revision"] = "stale"
    elif change == "proposal":
        request["proposal"]["work_item_update"] = {"instructions": "A different instruction."}
    else:
        field = {"decision": "decision_id", "question": "original_request"}.get(change, change)
        request["answered_assignment"][field] = "changed"
    heads = git(repo, "rev-parse", "HEAD"), git(checkout, "rev-parse", "HEAD")
    try:
        result = run(repo, request)
        assert result.get("stale") is True
    except ValueError:
        pass
    assert heads == (git(repo, "rev-parse", "HEAD"), git(checkout, "rev-parse", "HEAD"))
    assert pending.exists()
    assert not confirm_answer_copy(repo, request)


@pytest.mark.parametrize("durable", [False, True])
@pytest.mark.parametrize("change", ["new instruction", "decision removed", "source removed", "all markers removed"])
def test_native_answer_confirmation_rejects_changed_primary_authority(repo, tmp_path_factory, durable, change):
    key, _, ready, _, _, _, _, _, _ = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=durable)
    request = answer_copy_request(repo, key)
    run(repo, request)
    query = {"action": "observe_recovery", "item_id": key, "expected_proposal": request["proposal"],
                       "expected_answer": request["answered_assignment"]}
    assert run(repo, query)["handoff_confirmed"]
    path = repo / ready
    text = path.read_text()
    if change == "new instruction":
        text += "\n## Later user instruction\nKeep the old test after all.\n"
    elif change == "decision removed":
        text = text.split("\n## Human Submission Receipt" if durable else "\n## Recorded Human Decision")[0]
    elif change == "source removed":
        text = text.replace("## Developer question source", "## Previous source")
    else:
        for title in ("Developer question source", "Recorded Human Decision", "Human Submission Receipt",
                      "Human Submission Outcome"):
            text = text.replace("## " + title, "## Previous " + title)
        text += "\n## Later user instruction\nKeep the old test after all.\n"
    path.write_text(text)
    git(repo, "commit", "-am", "Change current decision authority")
    assert not run(repo, query)["handoff_confirmed"]
    assert not confirm_answer_copy(repo, request)


@pytest.mark.parametrize("change", ["unresolved", "terms", "decision", "dirty", "pending path"])
def test_native_answer_confirmation_rejects_incomplete_copy(repo, tmp_path_factory, change):
    key, checkout, ready, _, _, _, _, choice, _ = answered_assignment(repo, tmp_path_factory, "same scope")
    request = answer_copy_request(repo, key)
    run(repo, request)
    path = checkout / ready
    text = path.read_text()
    if change == "unresolved":
        text = text.replace("Answered.", "Pending.")
    elif change == "terms":
        text = text.replace("Keep the original.", "Change the pricing rule.")
    elif change == "decision":
        text = text.replace(choice, "Replace everything.")
    elif change == "dirty":
        text += "\n## New constraint\nDo not start.\n"
    else:
        pending = checkout / f"backlog/user-action-required/{key}.md"
        pending.parent.mkdir(exist_ok=True)
        pending.write_text("Status: User Action Required\n")
    path.write_text(text)
    if change != "dirty":
        git(checkout, "add", "backlog")
        git(checkout, "commit", "-m", "Alter the copied decision")
    assert not confirm_answer_copy(repo, request)
    assert not run(repo, {"action": "observe_recovery", "item_id": key,
                          "expected_proposal": request["proposal"],
                       "expected_answer": request["answered_assignment"]})["handoff_confirmed"]


@pytest.mark.parametrize("boundary", ["journal", "written", "committed"])
def test_native_answer_copy_resumes_exact_interrupted_transaction(repo, tmp_path_factory, monkeypatch, boundary):
    from codex_backlog import recovery_transaction as transaction

    key, checkout, ready, *_ = answered_assignment(repo, tmp_path_factory, "same scope", durable=True)
    request = answer_copy_request(repo, key)
    finish, replace, git_bytes = transaction.finish, transaction.durable_replace, transaction.git
    if boundary == "journal":
        def interrupted_finish(workspace, item_id):
            if workspace == checkout:
                raise RuntimeError("interrupted after journal")
            return finish(workspace, item_id)
        monkeypatch.setattr(transaction, "finish", interrupted_finish)
    elif boundary == "written":
        def interrupted_replace(path, data, temporary):
            replace(path, data, temporary)
            if path == checkout / ready:
                raise RuntimeError("interrupted after write")
        monkeypatch.setattr(transaction, "durable_replace", interrupted_replace)
    else:
        def interrupted_git(workspace, *args, **kwargs):
            result = git_bytes(workspace, *args, **kwargs)
            if workspace == checkout and args[0] == "commit":
                raise RuntimeError("interrupted after commit")
            return result
        monkeypatch.setattr(transaction, "git", interrupted_git)
    with pytest.raises(RuntimeError, match="interrupted"):
        run(repo, request)
    monkeypatch.undo()
    journal = transaction.marker(checkout, key)
    assert journal.exists() and journal.is_relative_to(Path(git(checkout, "rev-parse", "--absolute-git-dir")))
    assert not confirm_answer_copy(repo, request)
    observed = run(repo, {"action": "observe_recovery", "item_id": key})
    assert observed["interrupted_answer_copy"] is True
    assert observed["answered_assignment"] == request["answered_assignment"]
    assert observed["revision"] == request["revision"]
    resume = {"action": "apply_recovery", "item_id": key, "revision": observed["revision"],
              "resume_worker_answer": observed["answered_assignment"]}
    assert run(repo, resume)["state"] == "Ready"
    assert not journal.exists() and confirm_answer_copy(repo, request)


@pytest.mark.parametrize("conflict", ["advanced", "missing journal id"])
def test_native_answer_resume_refuses_conflict(repo, tmp_path_factory, monkeypatch, conflict):
    from codex_backlog import recovery_transaction as transaction

    key, checkout, *_ = answered_assignment(repo, tmp_path_factory, "same scope", durable=True)
    request = answer_copy_request(repo, key)
    resume = {"action": "apply_recovery", "item_id": key, "revision": request["revision"],
              "resume_worker_answer": request["answered_assignment"]}
    with pytest.raises(ValueError, match="No interrupted"):
        run(repo, resume)
    finish = transaction.finish
    def interrupted(workspace, item_id):
        if workspace == checkout:
            raise RuntimeError("interrupted")
        return finish(workspace, item_id)
    monkeypatch.setattr(transaction, "finish", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        run(repo, request)
    monkeypatch.undo()
    journal = transaction.marker(checkout, key)
    if conflict == "advanced":
        git(checkout, "commit", "--allow-empty", "-m", "Advanced assignment")
        error = "advanced"
    else:
        saved = json.loads(journal.read_bytes())
        del saved["id"]
        journal.write_text(json.dumps(saved))
        error = "Pending answer copy"
    head = git(checkout, "rev-parse", "HEAD")
    observed = run(repo, {"action": "observe_recovery", "item_id": key})
    assert observed["state"] == "Ready" and observed["answer_copy_conflict"] is True
    assert "answered_assignment" not in observed and "interrupted_answer_copy" not in observed
    for packet in (request, resume):
        with pytest.raises(ValueError, match=error):
            run(repo, packet)
    assert git(checkout, "rev-parse", "HEAD") == head
    assert not git(checkout, "status", "--porcelain")
    assert journal.exists()


@pytest.mark.parametrize("kind", ["answer", "allow"])
def test_delayed_submission_recovers_only_after_verified_ready_promotion(repo, tmp_path_factory, kind):
    key, _, ready, _, branch, checkpoint, question, choice, identity = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=True, kind=kind, delayed=True)
    assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": key})
    assert promote_answer(repo, key)["state"] == "Ready"
    observed = run(repo, {"action": "observe_recovery", "item_id": key})
    binding = observed["answered_assignment"]
    assert binding["branch"] == branch and binding["checkpoint"] == checkpoint
    assert binding["decision_id"] == identity and question in binding["answered_request"]
    assert binding["decision"] == {"kind": kind, "answer": choice if kind == "answer" else None}
    assert "## Human Submission Readiness" in (repo / ready).read_text()
    head = git(repo, "rev-parse", "HEAD")
    assert apply(repo, key, observed["revision"], "Ready")["state"] == "Ready"
    assert git(repo, "rev-parse", "HEAD") == head


def test_delayed_submission_keeps_earlier_decision_readiness_history(repo, tmp_path_factory):
    from codex_backlog.human_submission import _records

    key, _, ready, _, *_, identity = answered_assignment(
        repo, tmp_path_factory, "prior readiness", durable=True, delayed=True)
    assert promote_answer(repo, key)["state"] == "Ready"
    binding = run(repo, {"action": "observe_recovery", "item_id": key})["answered_assignment"]
    assert binding["decision_id"] == identity
    records = list(_records((repo / ready).read_text(), "Human Submission Readiness"))
    assert [record["decision_id"] for record in records] == ["f" * 64, identity]


@pytest.mark.parametrize("change", ["plain status", "missing marker", "changed marker", "duplicate marker",
                                    "question terms", "outcome", "new instructions", "branch moved",
                                    "dirty assignment", "dependency regressed", "dependency missing"])
def test_delayed_assignment_rejects_changed_authority(repo, tmp_path_factory, change):
    from codex_backlog.assignment_answer import READINESS
    from codex_backlog.human_submission import OUTCOME, _records, _section

    key, checkout, ready, waiting, *_ = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=True, kind="allow", delayed=True)
    assert promote_answer(repo, key)["state"] == "Ready"
    path = repo / ready
    text = path.read_text()
    record = next(_records(text, READINESS))
    if change == "plain status":
        text = waiting.replace("Status: Waiting", "Status: Ready")
    elif change == "missing marker":
        text = text.replace(_section(READINESS, record), "")
    elif change == "changed marker":
        text = text.replace(_section(READINESS, record), _section(READINESS, {**record, "prior_revision": "0" * 64}))
    elif change == "duplicate marker":
        text += _section(READINESS, record)
    elif change == "question terms":
        text = text.replace("- Update only the test.", "- Also change the pricing rule.")
    elif change == "outcome":
        outcome = next(_records(text, OUTCOME))
        text = text.replace(_section(OUTCOME, outcome), _section(OUTCOME, {**outcome, "resolution": "answered"}))
    elif change == "new instructions":
        text += "\n## Later instruction\nChange a different fixture.\n"
    elif change == "branch moved":
        git(checkout, "commit", "--allow-empty", "-m", "Assignment advanced")
    elif change == "dirty assignment":
        with (checkout / f"backlog/user-action-required/{key}.md").open("a") as stream:
            stream.write("\nA different question.\n")
    else:
        delivered = repo / "backlog/completed-backlog/defects/prerequisite.md"
        if change == "dependency regressed":
            active = repo / "backlog/defect-backlog/prerequisite.md"
            active.write_text(delivered.read_text().replace("Status: Completed", "Status: Running"))
        else:
            assert change == "dependency missing"
        delivered.unlink()
    path.write_text(text)
    git(repo, "add", "backlog")
    git(repo, "commit", "--allow-empty", "-m", "Change the handoff authority")
    assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": key})


def test_delayed_assignment_does_not_rebind_new_instructions(repo, tmp_path_factory):
    key, _, ready, _, *_ = answered_assignment(repo, tmp_path_factory, "same scope", durable=True, delayed=True)
    path = repo / ready
    path.write_text(path.read_text() + "\n## Later instruction\nKeep the original test after all.\n")
    git(repo, "commit", "-am", "Record newer instruction")
    assert promote_answer(repo, key)["state"] == "Ready"
    assert "## Human Submission Readiness" not in path.read_text()
    assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": key})


def test_delayed_assignment_cannot_promote_unfinished_prerequisites(repo, tmp_path_factory):
    key, _, ready, before, *_ = answered_assignment(repo, tmp_path_factory, "same scope", durable=True, delayed=True)
    query = {"action": "observe_recovery", "item_id": key, "reconciliation": {"evidence": "recheck"}}
    current = run(repo, query)
    result = run(repo, {**query, "action": "apply_recovery", "revision": current["revision"],
                       "reconciliation": {"evidence": "recheck", "fingerprint": current["reconciliation"]["fingerprint"]},
                       "proposal": {"next_status": "Ready", "work_item_update": None}})
    assert result["stale"] and (repo / ready).read_text() == before


def test_readiness_preserves_literal_lifecycle_heading_in_question():
    from codex_backlog.assignment_answer import readiness_text

    example = "```markdown\n## Lifecycle Disposition\nKeep this literal example.\n```"
    before = ("# Item\n\nStatus: Waiting\n\n## User Action Required\n\n" + example
              + "\n\n## Lifecycle Disposition\n\nState: Waiting\n")
    after = readiness_text(before, {})
    assert example in after
    assert "\n## Previous Lifecycle Disposition\n\nState: Waiting\n" in after


@pytest.mark.parametrize("change", ["receipt only", "proposal changed", "duplicate receipt", "new answer",
                                    "changed source digest", "changed source length", "branch moved",
                                    "dirty assignment", "new main instruction", "wrong source revision"])
def test_durable_assignment_rejects_incomplete_or_changed_authority(repo, tmp_path_factory, change):
    import json
    from codex_backlog import human_submission as submissions
    key, checkout, ready, answered, *_ = answered_assignment(repo, tmp_path_factory, "same scope", durable=True)
    receipt = list(submissions._records(answered, submissions.RECEIPT))[-1]
    outcome = list(submissions._records(answered, submissions.OUTCOME))[-1]
    if change == "receipt only":
        answered = answered[:answered.index("\n\n## Human Submission Outcome")]
    elif change == "proposal changed":
        altered = json.loads(json.dumps(outcome))
        altered["proposal"]["action"] = "needs_answer"
        answered = answered.replace(submissions._section(submissions.OUTCOME, outcome),
                                    submissions._section(submissions.OUTCOME, altered))
    elif change == "duplicate receipt":
        answered += submissions._section(submissions.RECEIPT, receipt)
    elif change == "new answer":
        newer = json.loads(json.dumps(receipt))
        newer["request"]["decision"]["answer"] = "Wait instead."
        answered += submissions._section(submissions.RECEIPT, newer)
    elif change in {"changed source digest", "changed source length", "wrong source revision"}:
        altered = json.loads(json.dumps(receipt))
        if change == "changed source digest":
            altered["source_sha256"] = "0" * 64
        elif change == "changed source length":
            altered["source_length"] += 1
        else:
            altered["request"]["observed"]["revision"] = "stale"
        answered = answered.replace(submissions._section(submissions.RECEIPT, receipt),
                                    submissions._section(submissions.RECEIPT, altered))
    elif change == "branch moved":
        git(checkout, "commit", "--allow-empty", "-m", "Assignment moved")
    elif change == "dirty assignment":
        pending = checkout / f"backlog/user-action-required/{key}.md"
        pending.write_text(pending.read_text() + "\nNew question.\n")
    else:
        answered += "\n## Later user instruction\nKeep the original test.\n"
    (repo / ready).write_text(answered)
    git(repo, "add", "backlog")
    git(repo, "commit", "--allow-empty", "-m", "Changed authority")
    assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": key})


@pytest.mark.parametrize("change", ["same scope", "new question", "branch moved", "unpublished question",
                                    "branch moved before write", "new main instruction", "wrong revision",
                                    "invalid branch", "missing source question", "wrong assignment identity", "altered original"])
def test_preparation_reads_the_answer_bound_to_the_saved_assignment(repo, tmp_path_factory, change):
    key, checkout, ready, answered, branch, checkpoint, question, choice, identity = answered_assignment(
        repo, tmp_path_factory, change)
    current = run(repo, {"action": "observe_recovery", "item_id": key})
    if change in {"same scope", "branch moved before write"}:
        binding = current["answered_assignment"]
        assert binding["decision_id"] == identity and binding["answer"] == choice
        assert binding["branch"] == branch and binding["checkpoint"] == checkpoint
        assert question in binding["answered_request"] and "Change the expected evaluation result?" in binding["original_request"]
        if change == "branch moved before write":
            git(checkout, "commit", "--allow-empty", "-m", "Supersede the saved assignment")
            head = git(checkout, "rev-parse", "HEAD")
            with pytest.raises(ValueError, match="saved assignment changed"):
                run(repo, {"action": "apply_recovery", "item_id": key, "revision": current["revision"],
                           "answered_assignment": binding, "proposal": {"next_status": "Ready",
                           "work_item_update": None}})
            assert git(checkout, "rev-parse", "HEAD") == head and (repo / ready).read_text() == answered
            return
        import asyncio
        import sys
        from pathlib import Path

        pytest.importorskip("backlog_harness")
        from backlog_harness.process import Agents

        adapter = Path(__file__).resolve().parents[1]
        state = tmp_path_factory.mktemp("runner")
        config = {"project": str(repo), "state": str(state), "work_item_provider": {
            "type": "file", "layout": "status-field", "paths": ["backlog/defect-backlog"],
            "command": [sys.executable, str(adapter / "ready-count.py")],
            "recovery_command": [sys.executable, str(adapter / "recover-item.py")]}}
        # The saved decision itself supplies the instructions for another preparation.
        # The handoff must not change the revision that proves the answer.
        refusal = f"Preparation declined for Ready revision {current['dispatch_revision']}: pending older question."
        head = git(repo, "rev-parse", "HEAD")
        result = asyncio.run(Agents(config, lambda *args, **kwargs: None).unblock(
            epic=None, excluded=[], target=key, evidence=refusal, decision_due=lambda target: False))
        assert result["retry_ready_revision"] == current["dispatch_revision"]
        assert (repo / ready).read_text() == answered and git(repo, "rev-parse", "HEAD") == head
        assert "answered_assignment" not in run(repo, {"action": "observe_recovery", "item_id": key})
        assert run(repo, {"action": "observe_recovery", "item_id": key,
                          "expected_proposal": {"next_status": "Ready", "work_item_update": None},
                          "expected_answer": binding})["handoff_confirmed"]
    else:
        assert "answered_assignment" not in current


@pytest.mark.parametrize("flow", ["legacy", "allow", "delayed-answer", "delayed-allow", "restart", "restart-pre-journal"])
def test_runner_dispatches_the_answered_assignment_after_an_initial_refusal(repo, tmp_path_factory, flow):
    import json
    import sys
    import time
    from pathlib import Path
    pytest.importorskip("backlog_harness")
    kind = "allow" if flow.endswith("allow") else "answer"
    key, checkout, ready, _, branch, _, _, choice, identity = answered_assignment(
        repo, tmp_path_factory, "same scope", durable=flow != "legacy", kind=kind, delayed=flow.startswith("delayed"))
    if flow.startswith("delayed"):
        assert promote_answer(repo, key)["state"] == "Ready"
    ops = tmp_path_factory.mktemp("controller")
    adapter = Path(__file__).resolve().parents[1]
    calls = ops / "calls"
    binding = run(repo, {"action": "observe_recovery", "item_id": key})["answered_assignment"]
    (ops / "binding").write_text(json.dumps(binding))
    recovery_command = [sys.executable, str(adapter / "recover-item.py")]
    if flow.startswith("restart"):
        wrapper = ops / "interrupt.py"
        wrapper.write_text("""
import json, os, sys, time
from pathlib import Path
from codex_backlog import recovery_transaction
from codex_backlog.recovery_update import run

ops, worker = map(Path, sys.argv[1:3])
before_journal = sys.argv[3] == "restart-pre-journal"
request = json.load(sys.stdin)
preparing = request.get("action") == "prepare_ready_assignment"
initial_prepare = preparing and "prepared_commit" not in request

def wait_for_controller_stop():
    controller = os.getppid()
    (ops / "interrupted").touch()
    # Keep the provider in flight so the controller cannot record a handled error.
    while os.getppid() == controller:
        time.sleep(.01)
    os._exit(0)

if initial_prepare and not (ops / "restarted").exists():
    (ops / "first-prepare").write_text(json.dumps(request))
    if before_journal:
        wait_for_controller_stop()
    finish = recovery_transaction.finish

    def interrupt(workspace, item):
        if workspace == worker:
            assert recovery_transaction.marker(workspace, item).exists()
            wait_for_controller_stop()
        return finish(workspace, item)

    recovery_transaction.finish = interrupt
if initial_prepare and (ops / "restarted").exists():
    with (ops / "replay").open("a") as stream:
        print(json.dumps(request), file=stream)
result = run(Path.cwd(), request)
if (preparing and "prepared_commit" in request and result.get("status") == "prepared"
        and (ops / "replay").exists()):
    (ops / "controller-readback").write_text(json.dumps(request))
print(json.dumps({request["action"]: result}))
""")
        recovery_command = [sys.executable, str(wrapper), str(ops), str(checkout), flow]
    role = ops / "role.py"
    # Substitute only the development model. Ready preparation is provider-verified and
    # must not wait for a separate access-agent readback.
    role.write_text("""
import json, os, subprocess, sys
from pathlib import Path
request = json.loads(Path(os.environ["HARNESS_REQUEST"]).read_text())
ops, project, checkout = map(Path, sys.argv[1:4])
key, ready, branch, identity, choice, flow, kind = sys.argv[4:]
action = request.get("action",request["role"])
with (ops / "calls").open("a") as stream:
    print(action, file=stream)
if action == "ready":
    current = (project / ready).read_text()
    if (ops / "calls").read_text().splitlines().count("ready") == 1:
        result = {"items": [], "detail": "The saved assignment still shows an earlier question."}
    else:
        assert identity in current and choice in current
        from codex_backlog.recovery_update import run
        binding = json.loads((ops / "binding").read_text())
        if flow == "legacy":
            assert binding["answer"] == choice
        else:
            assert binding["decision"] == {"kind":kind, "answer":choice if kind == "answer" else None}
            assert "answer" not in binding
            assert "decision.kind allow" in request["instruction"]
        confirmed = run(project, {"action":"observe_recovery", "item_id":key,
            "reconciliation":{"evidence":"verify before startup"},
            "expected_proposal":{"next_status":"Ready", "work_item_update":None},
            "expected_answer":binding})
        assert confirmed["handoff_confirmed"]
        (ops / "confirmed").write_text(identity)
        result = {"items":[dict(id=key,worktree=str(checkout),branch=branch)], "detail":"Confirmed the saved answer."}
elif action == "development":
    actual = subprocess.check_output(["git","show","HEAD:"+ready],text=True)
    assert identity in actual and choice in actual and Path.cwd() == checkout
    if flow.startswith("restart"):
        assert (ops / "controller-readback").exists()
    from codex_backlog.provider import _provider_context
    assert _provider_context(actual, "User Action Required")[1]["resolved"]
    (ops / "started").write_text(identity)
    result = {"status":"success","detail":"Verified the answer and its rerun condition."}
elif action == "merge":
    result = {"status":"success","detail":"No integration requested."}
else:
    raise ValueError(action)
Path(os.environ["HARNESS_RESULT"]).write_text(json.dumps(result))
""")
    command = [sys.executable, str(role), str(ops), str(repo), str(checkout), key, ready, branch, identity, choice, flow, kind]
    config = ops / "config.json"
    config.write_text(json.dumps({"project": str(repo), "state": str(ops / "state"), "access": command,
        "development": command, "merge": command, "evidence_dispatch": True, "access_timeout": 5,
        "scheduling": {"timeout": 30, "poll_interval": 0.15, "unblock_timeout": 8},
        "thread_cleanup": {"enabled": False}, "work_item_provider": {
            "type": "file", "layout": "status-field", "paths": ["backlog/defect-backlog"],
            "command": [sys.executable, str(adapter / "ready-count.py")],
            "recovery_command": recovery_command}}))

    def run_until(marker):
        with (ops / "output").open("a") as log:
            runner = subprocess.Popen([sys.executable, "-m", "backlog_harness", "--config", str(config)],
                                      stdout=log, stderr=subprocess.STDOUT)
            try:
                until = time.monotonic() + 25
                while not (ops / marker).exists():
                    assert runner.poll() is None and time.monotonic() < until, (ops / "output").read_text()[-2500:]
                    time.sleep(.05)
            finally:
                runner.terminate()
                runner.wait(timeout=10)

    if flow.startswith("restart"):
        original = answer_copy_request(repo, key)
        run_until("interrupted")
        assert not calls.exists() or "development" not in calls.read_text().splitlines()
        assert not confirm_answer_copy(repo, original)
        assert recovery_transaction.marker(checkout, key).exists() == (flow == "restart")
        (ops / "restarted").touch()
    run_until("started")
    if flow.startswith("restart"):
        replay = [json.loads(line) for line in (ops / "replay").read_text().splitlines()]
        first = json.loads((ops / "first-prepare").read_text())
        readback = json.loads((ops / "controller-readback").read_text())
        assert set(first) == {"action", "item_id", "dispatch_revision"}
        assert first["action"] == "prepare_ready_assignment" and first["item_id"] == key
        assert replay == [first]
        assert readback == {**first, "prepared_commit": git(checkout, "rev-parse", "HEAD"),
                            "prepared_path": ready}
        assert confirm_answer_copy(repo, original)
    assert git(repo, "show", "HEAD:" + ready) == (repo / ready).read_text().strip()
    assert "## Recovery Plan" not in (repo / ready).read_text().split("## Recorded Human Decision")[-1]
    assert (ops / "started").read_text() == identity
    actions = calls.read_text().splitlines()
    assert actions.count("development") == 1 and "ready" not in actions and "assess_recovery" not in actions


def test_incomplete_or_ambiguous_question_sources_never_resolve_an_assignment(repo):
    import hashlib
    from codex_backlog.assignment_answer import linked_source, question_body, question_scope, saved_assignment_answer
    from codex_backlog.provider import _provider_context

    body = "### Question for User\nChange only the test?\n\n### Resolution\nPending."
    digest = hashlib.sha256(body.encode()).hexdigest()
    previous = ("## Developer question source\nBranch: work/one\nCommit: " + "a" * 40 +
                "\nQuestion SHA256: " + digest + "\n")
    active = "## User Action Required\n" + body + "\n"
    assert list(linked_source(previous + active, body)) == [("work/one", "a" * 40, digest)]
    assert not list(linked_source(previous.replace("Branch: ", "Source: ") + active, body))
    assert not list(linked_source(previous + active.replace("test?", "product?"), body))
    with pytest.raises(ValueError, match="unique"):
        question_body(active + active, _provider_context(active, "User Action Required")[1])
    assert question_scope(body, "Answered.") is None
    item = {"item_id": "one", "stored_state": "Ready", "path": "backlog/defect-backlog/one.md"}
    prefix = "## Recorded Human Decision\n"
    for text in (active, prefix, prefix + "Complete Submission:\n```json\n[]\n```\nRecorded Result:\n```json\n{}\n```",
                 prefix + "Complete Submission:\n```json\n{broken}\n```\nRecorded Result:\n```json\n{}\n```",
                 prefix + "Complete Submission:\n```json\n{}\n```\nRecorded Result:\n```json\n{}\n```"):
        assert saved_assignment_answer(repo, item, text) is None


def test_answer_must_belong_to_this_project_item_revision_and_question(repo, tmp_path_factory):
    from codex_backlog.assignment_answer import recorded_submission, verified_answer
    key, checkout, ready, text, *_ = answered_assignment(repo, tmp_path_factory, "same scope")
    submission = recorded_submission(text)
    item = {"item_id": key, "stored_state": "Ready", "path": ready}
    head = git(repo, "rev-parse", "HEAD")
    assert verified_answer(repo, {**item, "stored_state": "Holding"}, text, submission, head) is None
    assert verified_answer(repo, {**item, "item_id": "other"}, text, submission, head) is None
    assert verified_answer(repo, item, text, submission, git(checkout,"rev-parse","HEAD")) is None
    for field, other in [("locator", "../../other"), ("question", "Broaden the pricing rule?")]:
        wrong = {**submission, "observed": {**submission["observed"], field: other}}
        assert verified_answer(repo, item, text, wrong, head) is None


@pytest.mark.parametrize("state", ["Ready", "Blocked"])
def test_old_runner_cannot_turn_a_retry_limit_into_a_user_question(repo, state):
    key = "waiting-parent"
    if state == "Ready":
        apply(repo, key, observe(repo, key), "Ready")
    head = git(repo, "rev-parse", "HEAD")
    rev = observe(repo, key)
    with pytest.raises(ValueError, match="Technical recovery needs repair"):
        apply(repo, key, rev, "User Action Required",
              question=f"Should the harness try another recovery approach for {key}, or pause this work?",
              options=["Try another recovery approach.", "Pause this item until I choose to resume it."],
              context="Two recovery attempts failed.")
    assert git(repo, "rev-parse", "HEAD") == head
    assert observe(repo, key) == rev


@pytest.mark.parametrize("changed", [None, "new question", "new instructions", "moved checkpoint", "stale revision"])
def test_restore_legacy_technical_prompt_keeps_the_exact_committed_answer(repo, tmp_path_factory, changed):
    key, checkout, ready, answered, branch, checkpoint, _, choice, identity = answered_assignment(
        repo, tmp_path_factory, "same scope")
    ready_observation = run(repo, {"action": "observe_recovery", "item_id": key})
    answer_commit = git(repo, "rev-parse", "HEAD")
    question = f"Should the harness try another recovery approach for {key}, or pause this work?"
    if changed == "new question":
        question = "May the developer also change the pricing rule?"
    legacy = answered.replace("Status: Ready", "Status: User Action Required", 1)
    if changed == "new instructions":
        legacy += "\n## Current Instructions\n\nChange the pricing rule.\n"
    legacy += ("\n## Blocked Evidence\n\nConcrete Blocker: Awaiting status update timed out.\n"
               "Blocker Owner: Harness\n\n## Current User Action Required\n\n"
               f"### Question for User\n\n{question}\n\n- Try another recovery approach.\n"
               "- Pause this item until I choose to resume it.\n\n### Resolution\n\nPending.\n")
    pending = repo / "backlog" / "user-action-required" / f"{key}.md"
    (repo / ready).unlink()
    pending.write_text(legacy)
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Legacy timeout and technical prompt")
    before = git(repo, "rev-parse", "HEAD")
    if changed == "moved checkpoint":
        git(checkout, "commit", "--allow-empty", "-m", "Newer worker checkpoint")
    request = {"action": "restore_answered_assignment", "item_id": key, "answer_commit": answer_commit,
               "revision": "stale" if changed == "stale revision" else observe(repo, key)}
    if changed:
        with pytest.raises(ValueError):
            run(repo, request)
        assert git(repo, "rev-parse", "HEAD") == before
        assert pending.read_text() == legacy
        return
    result = run(repo, request)
    restored = run(repo, {"action": "observe_recovery", "item_id": key})
    assert (result["decision_id"], result["checkpoint"], result["branch"]) == (identity, checkpoint, branch)
    assert restored["state"] == "Ready" and not pending.exists()
    assert restored["dispatch_revision"] != ready_observation["dispatch_revision"]
    assert restored["answered_assignment"] == ready_observation["answered_assignment"]
    assert restored["answered_assignment"]["answer"] == choice
    assert git(checkout, "rev-parse", "HEAD") == checkpoint
    assert git(repo, "show", f"{before}:{pending.relative_to(repo)}") == legacy.strip()
    paths = ["backlog/defect-backlog", "backlog/user-action-required"]
    assert ["ready", key, restored["dispatch_revision"]] in count_eligible(
        repo, {"epic": None, "outside": False, "excluded": [], "paths": paths, "layout": "status-field"}, dispatch=True)


def archive_completed_defect(repo, source):
    target = repo / "backlog/completed-backlog/defects" / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    target.write_text(target.read_text().replace("Status: Blocked", "Status: Completed"))
    return target


def test_reconciliation_revalidates_dependencies_and_confirms_publication(repo):
    key = "child-item"
    query = {"action": "observe_recovery", "item_id": key, "reconciliation": {"evidence": "checkpoint"}}
    first = run(repo, query)
    fingerprint = first["reconciliation"]["fingerprint"]
    proposal = {"next_status": "Queued", "work_item_update": None}
    write = {**query, "action": "apply_recovery", "revision": first["revision"], "proposal": proposal,
             "reconciliation": {"evidence": "checkpoint", "fingerprint": fingerprint}}
    parent = repo / "backlog/blocked/waiting-parent.md"
    original = parent.read_text()
    archived = archive_completed_defect(repo, parent)
    assert run(repo, write)["stale"]
    archived.rename(parent)
    parent.write_text(original)
    assert run(repo, write)["state"] == "Waiting"
    assert run(repo, {**query, "expected_proposal": proposal})["handoff_confirmed"]
    assert run(repo, write)["stale"]


@pytest.mark.parametrize("binding", [None, {}, [], "invalid", {"checkpoint": "wrong"}])
def test_explicit_invalid_answer_binding_never_confirms_ordinary_ready(repo, binding):
    apply(repo, "waiting-parent", observe(repo, "waiting-parent"), "Ready")
    query = {"action": "observe_recovery", "item_id": "waiting-parent",
             "expected_proposal": {"next_status": "Ready", "work_item_update": None}}
    assert run(repo, query)["handoff_confirmed"]
    assert not run(repo, {**query, "expected_answer": binding})["handoff_confirmed"]


@pytest.mark.parametrize(("change_at", "hold"), [
    ("before_preparation", True), ("during_preparation", True),
    ("during_preparation", False), (None, False),
    ("while_paused", True), ("while_capacity_full", False), ("pause_only", False),
])
def test_controller_rechecks_exact_ready_offer(repo, tmp_path, change_at, hold):
    import asyncio
    import sys
    from types import SimpleNamespace

    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.engine import Harness, Item
    from backlog_harness.work_item_provider import FileWorkItemProvider

    key = "ready-offer"
    source = item(repo, key, "Ready", "defect-backlog")
    git(repo, "add", str(source))
    git(repo, "commit", "-m", "Offer Ready work")
    workspace = tmp_path / "worker"
    branch = f"work-item/{key}"
    git(repo, "worktree", "add", "-b", branch, str(workspace))

    state = tmp_path / "state"
    state.mkdir()
    receipts = DispatchReceipts(state)
    provider = FileWorkItemProvider(
        str(repo), ["backlog/defect-backlog"], "status-field",
        [sys.executable, str(Path(__file__).resolve().parents[1] / "ready-count.py")],
        state=str(state),
    )
    prepared = []
    launched = []
    emitted = []

    def supersede_offer():
        original = source.read_text()
        revised = (original.replace("Status: Ready", "Status: Holding") if hold else
                   original + "\n## Requirements\nUpdated scope.\n")
        source.write_text(revised)
        git(repo, "commit", "-am", "Supersede the Ready offer")

    class Access:
        async def ready(self, limit, epic, outside, excluded, *, scheduling, target):
            prepared.append(target)
            if change_at == "during_preparation":
                supersede_offer()
            if change_at in {"while_paused", "pause_only"}:
                harness.paused = True
            if change_at == "while_capacity_full":
                other = Item("other", str(tmp_path / "other"), "other")
                harness.active["other"] = SimpleNamespace(item=other)
            return [Item(key, str(workspace), branch)]

    def emit(event, **fields):
        emitted.append((event, fields))

    harness = Harness(
        Access(), None, None, emit, capacity=1, work_item_provider=provider, receipts=receipts,
    )

    async def exercise():
        harness.dispatch = lambda item, interrupted=False: launched.append(item)
        harness.reap = lambda: None

        async def skip_inventory():
            pass

        harness.evidence_cycle = skip_inventory
        rows = await provider.dispatch_events(epic=None, outside=False, excluded=[])
        offer = next(tuple(row) for row in rows if row[:2] == ["ready", key])
        assert receipts.start(offer)
        if change_at == "before_preparation":
            supersede_offer()
        await harness.prepare_item(offer, False)
        if change_at in {"while_paused", "while_capacity_full", "pause_only"}:
            assert harness.pending and not launched
            if change_at != "pause_only":
                supersede_offer()
            harness.active.clear()
            harness.paused = False
            await harness.cycle()
            assert not harness.pending
        return harness.assigned_revisions, offer[2]

    revisions, offered_revision = asyncio.run(exercise())
    assert prepared == ([] if change_at == "before_preparation" else [key])
    if change_at in {None, "pause_only"}:
        assert launched == [Item(key, str(workspace), branch)]
        assert revisions == {key: offered_revision}
    else:
        assert launched == []
        assert revisions == {}
        assert any(event == "dispatch_result" and fields["detail"] == "stale"
                   for event, fields in emitted)


@pytest.mark.parametrize("interruption", ["after-registration", "after-checkout", "superseded", "dirty-checkout"])
def test_native_ready_preparation_registers_before_launch(repo, tmp_path, interruption):
    import asyncio
    import sys

    from backlog_harness.engine import Harness, Item
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.work_item_provider import FileWorkItemProvider

    key = "new-assignment"
    superseded = interruption == "superseded"
    dirty = interruption == "dirty-checkout"
    source = item(repo, key, "Ready", "defect-backlog")
    git(repo, "add", str(source))
    git(repo, "commit", "-m", "Offer unassigned Ready work")
    branch = f"work-item/{key}"
    workspace = repo / ".worktrees" / key
    state = tmp_path / "restart-state"
    state.mkdir()
    adapter = Path(__file__).resolve().parents[1]
    provider = FileWorkItemProvider(
        str(repo), ["backlog/defect-backlog"], "status-field",
        [sys.executable, str(adapter / "ready-count.py")], state=str(state),
        recovery_command=[sys.executable, str(adapter / "recover-item.py")],
    )

    class Access:
        async def ready(self, *args, **kwargs):
            pytest.fail("A fresh file assignment must be prepared by the provider")

    launched = []

    def controller():
        harness = Harness(Access(), None, None, lambda *args, **kwargs: None, capacity=1,
                          work_item_provider=provider, receipts=DispatchReceipts(state))

        def launch(assignment):
            registered = git(repo, "show", f"HEAD:{source.relative_to(repo)}")
            assert f"Checkpoint Branch: {assignment.branch}" in registered
            assert f"Checkpoint Path: {source.relative_to(repo)}" in registered
            assert git(workspace, "rev-parse", "HEAD") == git(repo, "rev-parse", "HEAD")
            assert (workspace / source.relative_to(repo)).read_text().strip() == registered
            launched.append(assignment)

        harness.dispatch = launch
        return harness

    async def offered():
        return [tuple(row) for row in await provider.dispatch_events(epic=None, outside=False, excluded=[])
                if row[:2] == ["ready", key]]

    async def exercise():
        first = controller()
        original, = await offered()
        assert first.receipts.start(original)
        if interruption == "after-registration":
            first.receipts.mark_ready_preparation(original, native=True)
            assert (await provider.prepare_ready_assignment(key, original[2]))["status"] == "stale"
        else:
            await first.prepare_item(original, False)
        assert not launched and not workspace.exists()
        registered, = await offered()
        assert original != registered
        if interruption in {"after-checkout", "dirty-checkout"}:
            assert first.receipts.start(registered)
            first.receipts.mark_ready_preparation(registered, native=True)
            assert (await provider.prepare_ready_assignment(key, registered[2]))["status"] == "prepared"
            assert workspace.exists() and not launched
        if dirty:
            (workspace / source.relative_to(repo)).write_text("An unpublished assignment edit\n")
        if superseded:
            source.write_text(source.read_text().replace("Status: Ready", "Status: Holding"))
            git(repo, "commit", "-am", "Record the superseding Hold")
        restarted = controller()
        restarted.receipts.recover()
        await restarted.evidence_cycle()
        await asyncio.gather(*restarted.preparing.values())
        if dirty:
            assert key in restarted.receipts.stopped_assignment_checks()
            assert (workspace / source.relative_to(repo)).read_text() == "An unpublished assignment edit\n"
        elif not superseded:
            assert await provider.prepare_ready_assignment(key, registered[2]) == {
                "status": "prepared", "item": launched[0].__dict__,
                "commit": git(workspace, "rev-parse", "HEAD"), "path": str(source.relative_to(repo)),
            }

    asyncio.run(exercise())
    assert launched == ([] if superseded or dirty else [Item(key, str(workspace), branch)])
    assert workspace.exists() is not superseded
def test_reconcile_applies_exact_answer_without_model(repo, tmp_path_factory):
    import asyncio
    import sys
    from pathlib import Path
    from backlog_harness.process import Agents

    key, checkout, ready, _, _, _, _, choice, decision = answered_assignment(repo, tmp_path_factory, "same scope")
    folder = Path(__file__).resolve().parents[1]
    config = {"project": str(repo), "state": str(tmp_path_factory.mktemp("runner")),
              "work_item_provider": {"type": "file", "layout": "status-field", "paths": ["backlog/defect-backlog"],
                "command": [sys.executable, str(folder / "ready-count.py")],
                "recovery_command": [sys.executable, str(folder / "recover-item.py")]}}
    runner = Agents(config, lambda *args, **kw: None)
    untouched = checkout / "unrelated"
    untouched.write_text("keep")
    for unused in range(2):
        result = asyncio.run(runner.reconcile_file(key, "bound-question", config["work_item_provider"]["recovery_command"]))
        assert result["status"] == "success"
        assert choice in git(checkout, "show", "HEAD:" + ready)
        assert decision in git(checkout, "show", "HEAD:" + ready)
        assert untouched.read_text() == "keep"


@pytest.mark.parametrize("scenario", ["new", "published", "conflict", "prerequisite", "pending_question"])
def test_independent_followups_enter_the_team_backlog(repo, tmp_path_factory, scenario):
    import asyncio
    import json
    from pathlib import Path
    import sys
    from backlog_harness.process import Agents

    parent = "waiting-parent"
    parent_path = repo / "backlog/blocked/waiting-parent.md"
    checkout = tmp_path_factory.mktemp("children")
    branch = "work/parent"
    git(repo, "worktree", "add", "-b", branch, str(checkout), "HEAD")
    children = [item(checkout, key, "Ready", "defect-backlog", "Owner: Unowned\n\n## Requirements\nKeep evidence.")
                for key in ("trace-usage", "retain-history")]
    git(checkout, "add", "backlog")
    git(checkout, "commit", "-m", "Record independent findings")
    paths = [path.relative_to(checkout) for path in children]
    gate = {"version": 1, "branch": branch, "commit": git(checkout, "rev-parse", "HEAD"),
            "publish": [{"id": path.stem, "path": str(path)} for path in paths]}
    title = "Follow-up ownership handoff" if scenario == "published" else "Follow-up publication"
    with parent_path.open("a") as out:
        out.write(f"\n## {title}\n\n```json\n" + json.dumps(gate) + "\n```\n")
        if scenario == "prerequisite":
            item(repo, "actual-prerequisite", "Blocked", "blocked")
            out.write("\n## Dependencies\nactual-prerequisite.\n")
        if scenario == "pending_question":
            out.write("\n## User Action Required\n\n### Question for User\n\nWhat scope?\n"
                      "\n### Resolution\n\nPending.\n")
    if scenario in {"published", "conflict"}:
        record = repo / paths[0]
        record.parent.mkdir(parents=True)
        record.write_bytes(children[0].read_bytes() if scenario == "published" else children[0].read_bytes().replace(b"Keep evidence", b"Unrelated record"))
    git(repo, "add", "backlog")
    git(repo, "commit", "-m", "Record current handoff")
    ops = tmp_path_factory.mktemp("runner")
    folder = Path(__file__).resolve().parents[1]
    command = [sys.executable, str(folder / "recover-item.py")]
    config = {"state": str(ops), "project": str(repo), "work_item_provider": {
        "type": "file", "layout": "status-field", "paths": ["backlog/blocked"],
        "command": [sys.executable, str(folder / "ready-count.py")], "recovery_command": command}}
    request = {"action": "observe_recovery", "item_id": parent, "reconciliation": {"evidence": "test"}}
    observed = run(repo, request)
    if scenario in {"prerequisite", "pending_question"}:
        with pytest.raises(ValueError, match="unresolved gates"):
            run(repo, {"action": "apply_recovery", "item_id": parent, "revision": observed["revision"],
                       "reconciliation": {"evidence": "test", "fingerprint": observed["reconciliation"]["fingerprint"]},
                       "proposal": {"next_status": "Ready", "work_item_update": None}})
        assert not (repo / paths[1]).exists()
        if scenario == "pending_question":
            return
        assert apply(repo, parent, observe(repo, parent), "Queued")["state"] == "Waiting"
        prerequisite = repo / "backlog/blocked/actual-prerequisite.md"
        archive_completed_defect(repo, prerequisite)
        git(repo, "add", "backlog")
        git(repo, "commit", "-m", "Deliver the actual prerequisite")
    trigger = next(row[-1] for row in events(repo) if row[:2] == ["reconcile", parent])
    runner = Agents(config, lambda *args, **kwargs: None)
    async def unexpected_assessment(*args, **kwargs):
        pytest.fail("Follow-up publication invoked a model")
    runner.ask = unexpected_assessment
    result = asyncio.run(runner.reconcile_file(parent, trigger, command))
    if scenario == "conflict":
        assert "conflicting origin" in result["detail"]
        assert parent_path.exists() and not (repo / paths[1]).exists()
        return
    assert result["status"] == "success"
    ready_path = repo / "backlog/defect-backlog/waiting-parent.md"
    assert "## Published follow-ups" in ready_path.read_text()
    for path, source in zip(paths, children):
        assert (repo / path).read_bytes() == source.read_bytes()
    from backlog_harness.dispatch_receipts import DispatchReceipts
    watches = DispatchReceipts(ops).reconciliation_watches()
    def ready_ids():
        return {row[1] for row in events(repo, reconciliation_watches=watches) if row[0] == "ready"}
    assert {parent, paths[0].stem, paths[1].stem} <= ready_ids()
    # Independent assignments and scope edits do not wake the investigation on restart.
    record = repo / paths[0]
    record.write_text(record.read_text().replace("Owner: Unowned", "Owner: Robin").replace("Keep evidence.", "New scope."))
    git(repo, "commit", "-am", "Refine and assign a team backlog item")
    ready_path.write_text(ready_path.read_text() + "\n## Review\nReviewed the investigation findings.\n")
    git(repo, "commit", "-am", "Review the original investigation independently")
    assert parent in ready_ids()
    assert all(row[:2] != ["reconcile", parent] for row in events(repo))
    ready_path.write_text(ready_path.read_text().replace("Status: Ready", "Status: Blocked"))
    git(repo, "commit", "-am", "A later independent blocker")
    assert "followups" not in run(repo, request)["reconciliation"]["facts"]


def test_missing_budget_publishes_action_and_preserves_other_ready_items(repo, monkeypatch):
    process = pytest.importorskip("backlog_harness.process")
    import asyncio

    item(repo, "unapproved", "Ready", "defect-backlog")
    item(repo, "independent", "Ready", "defect-backlog")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Add independent ready items")

    class Provider:
        async def count(self, request, field, *, command):
            assert command == ["provider"]
            return run(repo, request)

    monkeypatch.setattr(process, "configured_provider", lambda config: Provider())
    agents = process.Agents({"work_item_provider": {"type": "file",
                            "recovery_command": ["provider"]}}, lambda *args, **kwargs: None)
    observed = run(repo, {"action": "observe_recovery", "item_id": "unapproved"})
    assert observed["item_budget_status"] == "missing"
    assert asyncio.run(agents.request_item_budget("unapproved", "obsolete")) is None
    result = asyncio.run(agents.request_item_budget("unapproved", observed["dispatch_revision"]))
    assert result["state"] == "User Action Required"

    rows = {row["item_id"]: row for row in inventory(repo)["items"]}
    action = rows["unapproved"]["user_action"]
    assert action["question"] == "What lifetime budget do you approve for this work item?"
    assert not action["resolved"]
    assert rows["independent"]["stored_state"] == "Ready"
    assert any(event[:2] == ["ready", "independent"] for event in events(repo))
    assert asyncio.run(agents.request_item_budget("unapproved", observed["dispatch_revision"])) is None
