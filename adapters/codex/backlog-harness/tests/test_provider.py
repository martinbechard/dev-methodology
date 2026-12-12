"""Provider observations preserve source state and derive ordered eligibility."""
import json
from pathlib import Path
import pytest

from codex_backlog.provider import inventory, revision


def record(root: Path, name: str, status="Ready", extra="", folder="feature-backlog"):
    path = root / "backlog" / folder / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {name}\n\nStatus: {status}\nType: Feature\nProvider: file\nWork Item ID: {name}\nCompletion: main-branch\n{extra}\n## Summary\nDo work.\n")
    return path


def test_required_order_is_derived_not_written(tmp_path):
    first = record(tmp_path, "first-item", extra="Series: backlog/feature-backlog/index.md")
    second = record(tmp_path, "second-item", extra="Series: backlog/feature-backlog/index.md")
    index = first.parent / "index.md"
    index.write_text("# Series\n## Required Order\n1. [First](first-item.md)\n2. [Second](second-item.md)\n")
    before = second.read_bytes()
    result = inventory(tmp_path)
    assert result["eligible"] == ["first-item"]
    observed = next(x for x in result["items"] if x["item_id"] == "second-item")
    assert observed["stored_state"] == "Ready" and observed["effective_state"] == "Waiting"
    assert second.read_bytes() == before
    first.write_text(first.read_text().replace("Status: Ready", "Status: Blocked"))
    result = inventory(tmp_path)
    assert next(x for x in result["items"] if x["item_id"] == "second-item")["effective_state"] == "Waiting"


def test_status_folder_blocker_is_included_in_inspect_dependency_graph(tmp_path):
    series = "backlog/feature-backlog/inspect-ai-evaluation-adoption/index.md"
    record(tmp_path, "map-evaluation-contracts-to-inspect-ai", "Completed",
           folder="completed-backlog/analyses")
    record(tmp_path, "add-inspect-codex-subscription-provider", "Completed",
           folder="completed-backlog/features")
    record(tmp_path, "prove-read-only-inspect-ai-execution", "Blocked",
           extra=f"Series: {series}", folder="blocked")
    successors = [
        "prove-inspect-ai-multi-agent-identity",
        "prove-inspect-ai-mutation-lifecycle-parity",
        "prove-inspect-ai-exceptional-runtime-parity",
        "integrate-inspect-ai-reporting-evidence",
        "generate-inspect-ai-evaluation-catalog",
        "migrate-evaluation-suites-to-inspect-ai",
    ]
    for item_id in successors:
        record(tmp_path, item_id, extra=f"Series: {series}",
               folder="feature-backlog/inspect-ai-evaluation-adoption")
    index = tmp_path / series
    index.parent.mkdir(parents=True, exist_ok=True)
    order = ["map-evaluation-contracts-to-inspect-ai",
             "prove-read-only-inspect-ai-execution", *successors]
    index.write_text("# Inspect AI adoption\n## Required Order\n" + "".join(
        f"{number}. [{item_id}]({item_id}.md)\n"
        for number, item_id in enumerate(order, 1)))

    result = inventory(tmp_path)

    assert len(result["items"]) == 9
    assert result["errors"] == []
    assert result["counts"] == {"Blocked": 1, "Ready": 6}
    items = {item["item_id"]: item for item in result["items"]}
    assert items["prove-read-only-inspect-ai-execution"]["path"] == \
        "backlog/blocked/prove-read-only-inspect-ai-execution.md"
    assert items["prove-read-only-inspect-ai-execution"]["effective_state"] == "Blocked"
    assert {items[item_id]["stored_state"] for item_id in successors} == {"Ready"}
    assert {items[item_id]["effective_state"] for item_id in successors} == {"Waiting"}
    assert result["eligible"] == []


@pytest.mark.parametrize(("folder", "status"), [
    ("ready", "Ready"),
    ("starting", "Starting"),
    ("running", "Running"),
    ("waiting", "Waiting"),
    ("blocked", "Blocked"),
])
def test_active_lifecycle_folder_item_is_discovered(tmp_path, folder, status):
    path = record(tmp_path, f"{folder}-item", status, folder=folder)

    result = inventory(tmp_path)

    assert result["errors"] == []
    assert len(result["items"]) == 1
    assert result["items"][0]["path"] == path.relative_to(tmp_path).as_posix()
    assert result["items"][0]["stored_state"] == status


def test_duplicate_id_across_status_and_legacy_folders_fails_closed(tmp_path):
    record(tmp_path, "same-item", folder="ready")
    record(tmp_path, "same-item", folder="feature-backlog")

    result = inventory(tmp_path)

    assert result["eligible"] == []
    assert len(result["errors"]) == 1
    assert "Duplicate Work Item ID" in result["errors"][0]
    assert "same-item.md" in result["errors"][0]


def test_unknown_dependency_blocks_only_affected_item(tmp_path):
    path = record(tmp_path, "first-item")
    path.write_text(path.read_text() + "\n## Dependencies\nmissing-item. Must finish first.\n")
    result = inventory(tmp_path)
    assert result["errors"] == [] and result["eligible"] == []
    assert result["items"][0]["effective_state"] == "Blocked"
    assert result["diagnostics"][0]["kind"] == "missing_dependency"
    assert revision("a.md", b"x") != revision("b.md", b"x")


def test_future_ideas_excluded_and_legacy_archive_reported(tmp_path):
    record(tmp_path, "first-item")
    future = tmp_path / "backlog/future-ideas"
    future.mkdir()
    (future / "bad.md").write_bytes(b"\xff")
    old = tmp_path / "backlog/completed-backlog"
    old.mkdir()
    (old / "old.md").write_text("# Old\nStatus: Completed\n")
    result = inventory(tmp_path)
    assert result["eligible"] == ["first-item"]
    assert not result["errors"]
    assert result["archive_debt"] == []
    legacy = next(row for row in result["items"] if row["item_id"] == "old")
    assert legacy["identity_provenance"] == "historical_filename"
    assert legacy["historical_delivery"] is True


def test_legacy_abandoned_archive_uses_filename_and_stays_ineligible(tmp_path):
    record(tmp_path, "ready-item")
    source = record(tmp_path, "old-abandoned", "Abandoned", folder="failed-backlog/defects")
    source.write_text(source.read_text().replace("Work Item ID: old-abandoned\n", ""))
    before = source.read_bytes()
    for scheduling_only in (False, True):
        result = inventory(tmp_path, scheduling_only=scheduling_only)
        assert not result["errors"]
        assert not result["archive_debt"]
        assert result["eligible"] == ["ready-item"]
        legacy = next(row for row in result["items"] if row["item_id"] == "old-abandoned")
        assert legacy["identity_provenance"] == "historical_filename"
        assert legacy["stored_state"] == legacy["effective_state"] == "Abandoned"
        assert not legacy["active"] and not legacy["eligible"] and not legacy["delivery_satisfied"]
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    ("status", "folder", "name", "provider", "explicit_id", "diagnostic"),
    [
        ("Failed", "failed-backlog", "old-item", "file", "", "Historical archive has no explicit"),
        ("Abandoned", "defect-backlog", "old-item", "file", "", "Missing, malformed or mismatched"),
        ("Abandoned", "failed-backlog", "Old Item", "file", "", "Missing, malformed or mismatched"),
        ("Abandoned", "failed-backlog", "old-item", "github", "", "Invalid lifecycle/provider"),
        ("Abandoned", "failed-backlog", "old-item", "file", "other-item", "Missing, malformed or mismatched"),
    ],
)
def test_legacy_abandoned_identity_preserves_archive_validation(
    tmp_path, status, folder, name, provider, explicit_id, diagnostic
):
    source = record(tmp_path, name, status, folder=folder)
    id_line = f"Work Item ID: {explicit_id}\n" if explicit_id else ""
    source.write_text(source.read_text().replace(f"Work Item ID: {name}\n", id_line)
                      .replace("Provider: file", f"Provider: {provider}"))
    result = inventory(tmp_path)
    assert not result["items"]
    diagnostics = result["errors"] + [row["reason"] for row in result["archive_debt"]]
    assert any(diagnostic in message for message in diagnostics)


def test_legacy_abandoned_identity_collides_with_explicit_identity(tmp_path):
    active = record(tmp_path, "same-name")
    archived = record(tmp_path, "same-name", "Abandoned", folder="failed-backlog/defects")
    archived.write_text(archived.read_text().replace("Work Item ID: same-name\n", ""))
    result = inventory(tmp_path)
    assert not result["items"] and not result["eligible"]
    assert result["errors"] == [
        "Duplicate Work Item ID same-name: "
        + ", ".join(sorted(str(path.relative_to(tmp_path)) for path in (active, archived)))
    ]


def test_publication_blocker_exposes_exact_owner_recovery_and_trigger(tmp_path):
    path = record(tmp_path, "replace-evaluation-oracle-terminology-with-judge", "Blocked")
    path.write_text(path.read_text() + """
## Publication Blocker

- Blocked At: 2026-08-13T13:53:16Z.
- Concrete Blocker: Configured refresh succeeds but matching reference_load omits terminology.md.
- Recovery Owner: Project Configurator.
- Recovery Work Item: `reconcile-project-terminology-reference-discovery`.
- Unblock Trigger: Refreshed snapshot and matching revision load contain the candidate digest.
""")
    before = path.read_bytes()
    row = inventory(tmp_path)["items"][0]
    assert row["preventing_cause"] == "Configured refresh succeeds but matching reference_load omits terminology.md."
    assert row["recovery_owner"] == "Project Configurator."
    assert row["recovery_item_id"] == "reconcile-project-terminology-reference-discovery"
    assert row["unblock_trigger"] == "Refreshed snapshot and matching revision load contain the candidate digest."
    assert row["blocked_at"] == "2026-08-13T13:53:16Z"
    assert row["provider_blocker"]["source_section"] == "Publication Blocker"
    assert path.read_bytes() == before


def test_unrelated_context_example_does_not_become_own_blocker(tmp_path):
    path = record(tmp_path, "explain-dashboard-blockers", "Blocked")
    path.write_text(path.read_text() + """
## Context
The example item has these recorded fields:
- Blocker: Another item's cause.
- Recovery Work Item: another-item.
- Unblock Trigger: Another item's trigger.
## Verification
```markdown
## Publication Blocker
- Concrete Blocker: Fenced sample only.
```
""")
    row = inventory(tmp_path)["items"][0]
    assert row["provider_blocker"] is None
    assert row["preventing_cause"] is None
    assert row["recovery_item_id"] is None


def test_latest_explicit_blocker_is_kept_as_whole_record(tmp_path):
    path = record(tmp_path, "blocked-item", "Blocked")
    path.write_text(path.read_text() + """
## Plan Workspace Blocker
- Exact Blocker: Old folder rejection.
- Recovery Owner: Old owner.
- Recovery Work Item: old-recovery.
## Plan Workspace Recovery
- Resolved Blocker: Folder fixed.
## Generated Projection Blocker
- Exact Blocker: New projection conflict.
- Blocker Owner: Coordinator.
- Unblock Condition: Predecessor completes.
""")
    row = inventory(tmp_path)["items"][0]
    assert row["preventing_cause"] == "New projection conflict."
    assert row["recovery_owner"] == "Coordinator."
    assert row["recovery_item_id"] is None
    assert row["unblock_trigger"] == "Predecessor completes."


def test_resolved_or_nonblocked_item_does_not_revive_historical_blocker(tmp_path):
    path = record(tmp_path, "ready-item", "Ready")
    path.write_text(path.read_text() + "\n## Publication Blocker\n- Concrete Blocker: Historical blocker.\n")
    assert inventory(tmp_path)["items"][0]["provider_blocker"] is None
    path.write_text(path.read_text().replace("Status: Ready", "Status: Blocked") + "\n## Publication Recovery\n- Resolved Blocker: Historical blocker fixed.\n")
    assert inventory(tmp_path)["items"][0]["provider_blocker"] is None


def test_plain_labeled_blocker_and_wrapped_bullet_values(tmp_path):
    path = record(tmp_path, "blocked-item", "Blocked")
    path.write_text(path.read_text() + """
## Blocked Evidence
Known Blocker: Runtime cannot restrict inherited tools.
Blocker Owner: Coordinator
Unblock Condition: Supported runtime rejects mutations.

## Ignored Notes
- Blocker: Not a lifecycle section.
""")
    row = inventory(tmp_path)["items"][0]
    assert row["recovery_owner"] == "Coordinator"
    assert row["unblock_trigger"] == "Supported runtime rejects mutations."


def test_user_action_question_is_explicit_and_not_old_blocker(tmp_path):
    path = record(tmp_path, "reconcile-project-terminology-reference-discovery", "User Action Required")
    path.write_text(path.read_text() + """
## Publication Blocker
- Concrete Blocker: Old technical blocker.
## User Action Required
### Question for the User
Which Persistence and Commit workflows should govern the source work?

- **A — GitHub + feature branch:** Reviewed pull request.
- **B — File + main branch:** File backlog and direct delivery.
- **C — None + main branch:** Task-local evidence.

### Resolution
Pending the user's selection of A, B, or C.
## User-Decision Handoff
- Transition: Running -> User Action Required.
""")
    row = inventory(tmp_path)["items"][0]
    assert row["provider_blocker"] is None
    assert row["user_action"]["question"] == "Which Persistence and Commit workflows should govern the source work?"
    assert len(row["user_action"]["options"]) == 3
    assert row["user_action"]["resolution"] == "Pending the user's selection of A, B, or C."


def test_user_action_not_inferred_from_context_or_resolved_state(tmp_path):
    path = record(tmp_path, "question-item", "Ready")
    path.write_text(path.read_text() + "\n## User Action Required\n### Question for the User\nOld question?\n")
    assert inventory(tmp_path)["items"][0]["user_action"] is None
    path.write_text(path.read_text().replace("Status: Ready", "Status: User Action Required").replace("## User Action Required", "## Context"))
    assert inventory(tmp_path)["items"][0]["user_action"] is None


def test_nested_short_or_annotated_fences_do_not_expose_example_blocker(tmp_path):
    path = record(tmp_path, "blocked-item", "Blocked")
    original = path.read_text()
    for opener, interior, closer in (("````markdown", "```", "````"),
                                     ("````markdown", "````still content", "````"),
                                     ("~~~~markdown", "~~~", "~~~~"),
                                     ("````markdown", "~~~~", "`````")):
        path.write_text(original + f"\n## Notes\n{opener}\n{interior}\n## Example Blocker\n- Concrete Blocker: illustrative only\n{closer}\n")
        row = inventory(tmp_path)["items"][0]
        assert row["provider_blocker"] is None
        assert row["preventing_cause"] is None
        path.write_text(path.read_text() + "\n## Publication Blocker\n- Concrete Blocker: Actual cause after closed fence.\n")
        assert inventory(tmp_path)["items"][0]["preventing_cause"] == "Actual cause after closed fence."


def test_lifecycle_disposition_matches_current_state_and_latest_section(tmp_path):
    from codex_backlog.provider import _lifecycle_context
    path = record(tmp_path, "first-item", status="Ready")
    disposition = "\n## Lifecycle Disposition\n- State: Ready\n- Reason: Existing candidate validation remains queued.\n- Decision Owner: Northstar\n- Recorded At: 2026-09-28T23:00:00Z\n- Next Action: Resume validation on the preserved candidate; no new coding.\n- Resume Condition: Coordinator admits the existing execution.\n- Evidence: candidate:unchanged\n"
    path.write_text(path.read_text() + disposition)
    row = inventory(tmp_path)["items"][0]
    assert row["lifecycle_context"]["state"] == "Ready"
    assert row["lifecycle_context"]["next_action"] == "Resume validation on the preserved candidate; no new coding."
    assert row["eligible"] is True
    assert _lifecycle_context(path.read_text(), "Running") is None
    assert _lifecycle_context(path.read_text() + disposition.replace("State: Ready", "State: Abandoned"), "Ready") is None
    assert _lifecycle_context(path.read_text() + "\n```md\n" + disposition.replace("State: Ready", "State: Abandoned") + "\n```", "Ready")["state"] == "Ready"



@pytest.mark.parametrize(("owner", "reason", "evidence"), [
    ("Harness automatic recovery", "Nontransient failure: validation failed.", "failure-receipt.json"),
    ("Human user", "User answered: defer this work until Friday.", "recorded-human-answer"),
    (None, "Legacy hold with no recorded authority.", "legacy-hold-receipt.json"),
])
def test_hold_attribution_round_trips_to_dashboard_without_inventing_user_action(
        tmp_path, owner, reason, evidence):
    from codex_backlog.transparency import transparency_snapshot

    preserved = "Owner: original-worker\nAccepted Candidate Commit: " + "a" * 40
    path = record(tmp_path, "held-item", "Holding", extra=preserved, folder="holding")
    path.write_text(path.read_text() + (
        "\n## Failure Evidence\nThe preceding failure and candidate remain preserved.\n"
        "\n## Lifecycle Disposition\nState: Holding\n"
        f"Reason: {reason}\n" + (f"Decision Owner: {owner}\n" if owner else "") +
        "Recorded At: 2026-10-07T12:00:00+00:00\n"
        "Next Action: Coordinator reconciles the recorded cause.\n"
        "Resume Condition: Authorized recovery resolves the cause.\n"
        f"Evidence: {evidence}\n"))
    before = path.read_bytes()
    snapshot = inventory(tmp_path)
    row = snapshot["items"][0]
    raw = {**snapshot, "generated_at": "2026-10-07T12:00:00+00:00",
           "executions": [], "history": {"provider": []},
           "blockages": {"incidents": [], "errors": []}}
    dashboard = transparency_snapshot(tmp_path, [], tmp_path, raw)["items"][0]
    assert snapshot["errors"] == []
    assert snapshot["eligible"] == []  # A genuine current hold remains excluded.
    assert row["lifecycle_context"]["decision_owner"] == owner
    assert row["user_action"] is None
    assert dashboard["user_action"] is None
    for key in ("state", "reason", "decision_owner", "next_action", "resume_condition", "evidence"):
        assert dashboard["lifecycle_context"][key] == row["lifecycle_context"][key]
    assert dashboard["blocker"]["reason"] == reason
    assert path.read_bytes() == before

    # A historical hold must not exclude a subsequently authorized Ready item.
    ready = tmp_path / "backlog/feature-backlog/held-item.md"
    ready.parent.mkdir(parents=True, exist_ok=True)
    path.rename(ready)
    ready.write_text(ready.read_text().replace("Status: Holding", "Status: Ready", 1))
    resumed = inventory(tmp_path)
    assert resumed["eligible"] == ["held-item"]
    assert resumed["items"][0]["lifecycle_context"] is None
    assert preserved in ready.read_text()


def _git_date_fixture(root, *args, stamp=None):
    import os
    import subprocess
    environment = {**os.environ, "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.test",
                   "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.test"}
    if stamp:
        environment.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=environment).stdout.strip()


def test_item_dates_follow_archive_move_update_and_dirty_content(tmp_path):
    _git_date_fixture(tmp_path, "init", "-q")
    path = record(tmp_path, "dated-item")
    _git_date_fixture(tmp_path, "add", ".")
    _git_date_fixture(tmp_path, "commit", "-qm", "Create", stamp="2026-09-01T10:00:00Z")
    creation = _git_date_fixture(tmp_path, "rev-parse", "HEAD")
    moved = tmp_path / "backlog/completed-backlog/features/dated-item.md"
    moved.parent.mkdir(parents=True)
    _git_date_fixture(tmp_path, "mv", str(path), str(moved))
    _git_date_fixture(tmp_path, "commit", "-qm", "Move only", stamp="2026-09-02T10:00:00Z")
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] == row["updated_at"] == "2026-09-01T10:00:00+00:00"
    assert row["date_provenance"]["created_at"]["commit"] == creation
    moved.write_text(moved.read_text().replace("Status: Ready", "Status: Completed"))
    _git_date_fixture(tmp_path, "add", ".")
    _git_date_fixture(tmp_path, "commit", "-qm", "Update", stamp="2026-09-03T10:00:00Z")
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] == "2026-09-01T10:00:00+00:00"
    assert row["updated_at"] == "2026-09-03T10:00:00+00:00"
    moved.write_text(moved.read_text() + "\nUncommitted change\n")
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] == "2026-09-01T10:00:00+00:00"
    assert row["updated_at"] is None and row["date_provenance"]["history_status"] == "modified"


def test_item_dates_include_merged_creation_and_cache_history(tmp_path, monkeypatch):
    import codex_backlog.provider as provider
    _git_date_fixture(tmp_path, "init", "-q")
    _git_date_fixture(tmp_path, "commit", "--allow-empty", "-qm", "Base", stamp="2026-09-01T10:00:00Z")
    original = _git_date_fixture(tmp_path, "branch", "--show-current")
    _git_date_fixture(tmp_path, "checkout", "-qb", "creation")
    record(tmp_path, "merged-item")
    _git_date_fixture(tmp_path, "add", ".")
    _git_date_fixture(tmp_path, "commit", "-qm", "Create on branch", stamp="2026-09-02T10:00:00Z")
    _git_date_fixture(tmp_path, "checkout", "-q", original)
    _git_date_fixture(tmp_path, "merge", "--no-ff", "-qm", "Merge", "creation", stamp="2026-09-03T10:00:00Z")
    calls = []
    original_git = provider._date_git
    def counted(repository, *args):
        calls.append(args[0])
        return original_git(repository, *args)
    monkeypatch.setattr(provider, "_date_git", counted)
    for _ in range(2):
        row = inventory(tmp_path)["items"][0]
        assert row["created_at"] == row["updated_at"] == "2026-09-02T10:00:00+00:00"
    assert calls.count("log") == 1 and calls.count("ls-tree") == 1


def test_dates_unknown_without_git_or_for_untracked_items_and_explicit_precedence(tmp_path, monkeypatch):
    import codex_backlog.provider as provider
    path = record(tmp_path, "untracked-item")
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] is None and row["updated_at"] is None
    assert row["date_provenance"]["history_status"] == "unavailable"
    _git_date_fixture(tmp_path, "init", "-q")
    _git_date_fixture(tmp_path, "commit", "--allow-empty", "-qm", "Base")
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] is None and row["date_provenance"]["history_status"] == "untracked"
    path.write_text(path.read_text().replace("## Summary", "Created At: 2026-08-01\nLast Updated: 2026-09-02T09:00:00-04:00\n\n## Summary"))
    def missing(*args):
        raise FileNotFoundError("Git unavailable")
    monkeypatch.setattr(provider, "_date_git", missing)
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] == "2026-08-01" and row["updated_at"] == "2026-09-02T13:00:00+00:00"
    assert row["date_provenance"]["created_at"] == {"kind": "explicit", "field": "Created At", "precision": "day"}
    path.write_text(path.read_text().replace("2026-08-01", "yesterday").replace("2026-09-02T09:00:00-04:00", "2026-09-02T09:00:00"))
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] is None and row["updated_at"] is None


def test_merge_resolution_content_has_its_own_update_date(tmp_path):
    import subprocess
    _git_date_fixture(tmp_path, "init", "-q")
    path = record(tmp_path, "conflicted-item")
    _git_date_fixture(tmp_path, "add", ".")
    _git_date_fixture(tmp_path, "commit", "-qm", "Create", stamp="2026-09-01T10:00:00Z")
    original = _git_date_fixture(tmp_path, "branch", "--show-current")
    _git_date_fixture(tmp_path, "checkout", "-qb", "change")
    path.write_text(path.read_text().replace("Do work.", "Branch work."))
    _git_date_fixture(tmp_path, "commit", "-qam", "Branch edit", stamp="2026-09-02T10:00:00Z")
    _git_date_fixture(tmp_path, "checkout", "-q", original)
    path.write_text(path.read_text().replace("Do work.", "Main work."))
    _git_date_fixture(tmp_path, "commit", "-qam", "Main edit", stamp="2026-09-03T10:00:00Z")
    try:
        _git_date_fixture(tmp_path, "merge", "--no-ff", "--no-commit", "change")
    except subprocess.CalledProcessError:
        pass
    assert (tmp_path / ".git/MERGE_HEAD").exists()
    path.write_text(path.read_text().split("<<<<<<<")[0] + "Resolved final work.\n")
    _git_date_fixture(tmp_path, "add", ".")
    _git_date_fixture(tmp_path, "commit", "-qm", "Resolve merge", stamp="2026-09-04T10:00:00Z")
    merged = _git_date_fixture(tmp_path, "rev-parse", "HEAD")
    row = inventory(tmp_path)["items"][0]
    assert row["created_at"] == "2026-09-01T10:00:00+00:00"
    assert row["updated_at"] == "2026-09-04T10:00:00+00:00"
    assert row["date_provenance"]["updated_at"]["commit"] == merged

def test_current_question_after_an_answered_request():
    from codex_backlog.provider import _provider_context

    record = """## Resolved request
### Original question
Correct recovery?
### Resolution
Approved.
## Current User Action Required
### Question for User
Correct creation?
- Authorize
- Keep paused
### Resolution
Pending.
"""
    _, action = _provider_context(record, "User Action Required")
    assert action["question"] == "Correct creation?"
    assert action["options"] == ["Authorize", "Keep paused"]
    assert not action["resolved"]



@pytest.mark.parametrize("prerequisite_state", ["Ready", "Starting", "Running", "Waiting", "Awaiting Review"])
def test_valid_unfinished_prerequisite_derives_waiting(tmp_path, prerequisite_state):
    record(tmp_path, "required-item", prerequisite_state)
    record(tmp_path, "dependent-item", extra="\n## Dependencies\nrequired-item. Complete first.\n")

    result = inventory(tmp_path)
    items = {item["item_id"]: item for item in result["items"]}

    assert result["errors"] == []
    assert items["dependent-item"]["stored_state"] == "Ready"
    assert items["dependent-item"]["effective_state"] == "Waiting"
    assert items["dependent-item"]["eligible"] is False
    assert items["dependent-item"]["dependency_blockers"] == []


@pytest.mark.parametrize("dependent_state", ["Ready", "Waiting"])
@pytest.mark.parametrize("prerequisite_state", [
    "Blocked", "Stalled", "Holding", "User Action Required", "Failed", "Abandoned", "Superseded",
])
def test_dependency_state_identifies_who_can_take_the_next_step(tmp_path, prerequisite_state, dependent_state):
    source = record(tmp_path, "required-item", prerequisite_state)
    folder = "waiting" if dependent_state == "Waiting" else "feature-backlog"
    record(tmp_path, "dependent-item", dependent_state, folder=folder,
           extra="\n## Dependencies\nrequired-item. Complete first.\n")

    item = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["dependent-item"]

    if prerequisite_state in {"Abandoned", "Superseded"}:
        assert item["effective_state"] == "Blocked"
        assert item["dependency_blocker"]["kind"] == "closed_dependency"
        assert item["dependency_blocker"]["ancestor_state"] == prerequisite_state
        assert not item["eligible"]
        return
    assert item["effective_state"] == "Waiting"
    assert item["eligible"] is False
    assert item["dependency_blocker"] == {
        "kind": "intervention_required",
        "ancestor_item_id": "required-item",
        "ancestor_state": prerequisite_state,
        "ancestor_source": source.relative_to(tmp_path).as_posix(),
        "dependency_path": ["dependent-item", "required-item"],
        "message": f"Dependency required-item requires intervention in {prerequisite_state}",
    }


def test_multiple_dependencies_move_from_partial_wait_to_final_ready_without_child_write(tmp_path):
    record(tmp_path, "first-parent", "Completed", folder="completed-backlog/features")
    second = record(tmp_path, "second-parent", "Running")
    child = record(tmp_path, "dependent-item",
                   extra="\n## Dependencies\nfirst-parent.\nsecond-parent.\n")
    child_bytes = child.read_bytes()

    partial = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["dependent-item"]
    assert partial["effective_state"] == "Waiting"
    assert partial["causal_items"] == ["second-parent"]

    second.write_text(second.read_text().replace("Status: Running", "Status: Completed"))
    # An active status edit alone supplies no delivery evidence.
    assert not next(row for row in inventory(tmp_path)["items"]
                    if row["item_id"] == "dependent-item")["eligible"]
    second.rename(tmp_path / "backlog/completed-backlog/features" / second.name)
    final = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["dependent-item"]
    assert final["effective_state"] == "Ready"
    assert final["causal_items"] == []
    assert final["eligible"] is True
    assert child.read_bytes() == child_bytes


def test_execution_success_cancellation_and_pending_merge_do_not_satisfy_dependencies(tmp_path):
    evidence = {
        "worker-success": ("Running", {"result": "COMPLETE", "focused_verification": {"returncode": 0}}),
        "cancelled-work": ("Ready", {"result": "cancelled", "delivery": {"verdict": "complete"}}),
        "pending-merge": ("Awaiting Review", {"review": "approved", "integration": "pending"}),
    }
    for item_id, (state, event) in evidence.items():
        record(tmp_path, item_id, state,
               extra="\n## LangGraph Execution Evidence\n\n```json\n"
                     + json.dumps(event) + "\n```\n")
    record(tmp_path, "dependent-item", extra=(
        "\n## Dependencies\nworker-success.\ncancelled-work.\npending-merge.\n"
    ))

    item = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["dependent-item"]

    assert item["effective_state"] == "Waiting"
    assert item["eligible"] is False
    assert item["causal_items"] == ["cancelled-work", "pending-merge", "worker-success"]


def test_transitive_dependency_names_actual_intervention_ancestor(tmp_path):
    blocker = record(tmp_path, "actual-cause", "Blocked")
    record(tmp_path, "middle-item", extra="\n## Dependencies\nactual-cause.\n")
    record(tmp_path, "downstream-item", extra="\n## Dependencies\nmiddle-item.\n")

    item = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["downstream-item"]

    assert item["effective_state"] == "Waiting"
    assert item["dependency_blocker"]["ancestor_item_id"] == "actual-cause"
    assert item["dependency_blocker"]["ancestor_state"] == "Blocked"
    assert item["dependency_blocker"]["ancestor_source"] == blocker.relative_to(tmp_path).as_posix()
    assert item["dependency_blocker"]["dependency_path"] == ["downstream-item", "middle-item", "actual-cause"]
    assert item["provider_blocker"] is None


@pytest.mark.parametrize("state", ["Ready", "Waiting"])
@pytest.mark.parametrize("creation_order", [("z-primary", "a-secondary"), ("a-secondary", "z-primary")])
def test_primary_dependency_cause_uses_declared_priority(tmp_path, state, creation_order):
    for item_id in creation_order:
        record(tmp_path, item_id, "Blocked")
    child = record(tmp_path, "dependent-item", state,
                   extra="\n## Dependencies\nz-primary.\na-secondary.\n")
    before = child.read_bytes()

    item = next(row for row in inventory(tmp_path)["items"] if row["item_id"] == "dependent-item")

    assert item["stored_state"] == state
    assert item["effective_state"] == "Waiting" and item["eligible"] is False
    assert item["dependency_blocker"]["ancestor_item_id"] == "z-primary"
    assert item["dependency_reason"] == "Queued behind blocked prerequisite z-primary."
    assert [cause["dependency_path"] for cause in item["dependency_blockers"]] == [
        ["dependent-item", "z-primary"], ["dependent-item", "a-secondary"],
    ]
    assert child.read_bytes() == before


def test_transitive_causal_priority_preserves_every_diamond_path(tmp_path):
    for item_id in ("a-cause", "z-cause"):
        record(tmp_path, item_id, "Blocked")
    for item_id in ("a-route", "z-route"):
        record(tmp_path, item_id, extra="\n## Dependencies\nz-cause.\na-cause.\n")
    record(tmp_path, "dependent-item", extra="\n## Dependencies\nz-route.\na-route.\n")

    item = next(row for row in inventory(tmp_path)["items"] if row["item_id"] == "dependent-item")

    assert item["dependency_blocker"]["ancestor_item_id"] == "z-cause"
    assert [cause["dependency_path"] for cause in item["dependency_blockers"]] == [
        ["dependent-item", "z-route", "z-cause"],
        ["dependent-item", "z-route", "a-cause"],
        ["dependent-item", "a-route", "z-cause"],
        ["dependent-item", "a-route", "a-cause"],
    ]


def test_blocked_predecessor_does_not_hide_an_invalid_dependency(tmp_path):
    record(tmp_path, "first-parent", "Blocked")
    record(tmp_path, "invalid-parent", extra="\n## Dependencies\nmissing-parent.\n")
    record(tmp_path, "dependent-item", extra="\n## Dependencies\nfirst-parent.\ninvalid-parent.\n")

    row = next(item for item in inventory(tmp_path)["items"] if item["item_id"] == "dependent-item")

    assert row["effective_state"] == "Waiting"
    assert row["dependency_blocker"]["ancestor_item_id"] == "missing-parent"
    assert not row["eligible"]


def test_missing_dependencies_keep_declared_causal_priority(tmp_path):
    record(tmp_path, "dependent-item", extra="\n## Dependencies\nz-missing.\na-missing.\n")

    item = inventory(tmp_path)["items"][0]

    assert item["effective_state"] == "Blocked"
    assert item["dependency_blocker"]["ancestor_item_id"] == "z-missing"
    assert [cause["ancestor_item_id"] for cause in item["dependency_blockers"]] == ["z-missing", "a-missing"]


def test_stored_waiting_requires_authoritative_ready_promotion_after_completion(tmp_path):
    record(tmp_path, "required-item", "Completed", folder="completed-backlog/features")
    record(tmp_path, "dependent-item", "Waiting", folder="waiting",
           extra="\n## Dependencies\nrequired-item.\n")

    item = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["dependent-item"]

    assert item["stored_state"] == item["effective_state"] == "Waiting"
    assert item["causal_items"] == []
    assert item["eligible"] is False
    assert "authoritative Ready promotion" in item["dependency_reason"]


@pytest.mark.parametrize("state", [
    "Starting", "Running", "Stalled", "Blocked", "Holding", "User Action Required",
    "Awaiting Review", "Completed", "Failed", "Abandoned", "Superseded",
])
def test_protected_lifecycle_is_not_overwritten_by_dependency_derivation(tmp_path, state):
    record(tmp_path, "blocked-parent", "Blocked")
    folder = "completed-backlog/features" if state == "Completed" else "feature-backlog"
    record(tmp_path, "protected-item", state, folder=folder,
           extra="\n## Dependencies\nblocked-parent.\n")

    item = {row["item_id"]: row for row in inventory(tmp_path)["items"]}["protected-item"]

    assert item["stored_state"] == item["effective_state"] == state
    assert item["eligible"] is False


def test_completed_prerequisite_terminates_historical_bad_edges(tmp_path):
    record(tmp_path, "completed-parent", "Completed", folder="completed-backlog/features",
           extra="\n## Dependencies\nmissing-history.\nthis is malformed\ncompleted-parent.\n")
    record(tmp_path, "dependent-item", extra="\n## Dependencies\ncompleted-parent.\n")

    result = inventory(tmp_path)
    items = {row["item_id"]: row for row in result["items"]}

    assert result["errors"] == []
    assert items["completed-parent"]["dependency_diagnostics"] == []
    assert "_dependency_diagnostics" not in items["completed-parent"]
    assert items["dependent-item"]["effective_state"] == "Ready"
    assert items["dependent-item"]["eligible"] is True


@pytest.mark.parametrize("declaration,kind", [
    ("missing-item. Complete first.", "missing_dependency"),
    ("This prose does not identify a dependency.", "malformed_dependency"),
])
def test_dependency_defect_is_item_scoped_and_unrelated_item_remains_eligible(tmp_path, declaration, kind):
    record(tmp_path, "unrelated-item")
    bad = record(tmp_path, "bad-dependent", extra=f"\n## Dependencies\n{declaration}\n")

    result = inventory(tmp_path)
    items = {row["item_id"]: row for row in result["items"]}

    assert result["errors"] == []
    assert result["eligible"] == ["unrelated-item"]
    assert items["bad-dependent"]["effective_state"] == "Blocked"
    assert {entry["kind"] for entry in items["bad-dependent"]["dependency_diagnostics"]} == {kind}
    assert {entry["affected_item_id"] for entry in result["diagnostics"]} == {"bad-dependent"}
    if kind == "malformed_dependency":
        expected_line = next(index for index, line in enumerate(bad.read_text().splitlines(), 1)
                             if line == declaration)
        assert result["diagnostics"][0]["line"] == expected_line


def test_cycles_and_downstream_evidence_are_deterministic_across_creation_order(tmp_path):
    def create(root, order):
        declarations = {"cycle-one": "cycle-two", "cycle-two": "cycle-one", "downstream-item": "cycle-one"}
        for item_id in order:
            record(root, item_id, extra=f"\n## Dependencies\n{declarations[item_id]}.\n")
        snapshot = inventory(root)
        return {row["item_id"]: (row["effective_state"], row["dependency_blockers"], row["dependency_diagnostics"])
                for row in snapshot["items"]}

    first = tmp_path / "first"
    second = tmp_path / "second"
    observed_first = create(first, ["cycle-one", "cycle-two", "downstream-item"])
    observed_second = create(second, ["downstream-item", "cycle-two", "cycle-one"])

    assert observed_first == observed_second
    assert {key: row[0] for key, row in observed_first.items()} == {
        "cycle-one": "Blocked", "cycle-two": "Blocked", "downstream-item": "Waiting",
    }
    assert observed_first["downstream-item"][1][0]["dependency_path"] == ["downstream-item", "cycle-one", "cycle-two", "cycle-one"]


def test_self_reference_is_item_scoped_and_propagates_to_its_downstream_child(tmp_path):
    record(tmp_path, "self-cycle", extra="\n## Dependencies\nself-cycle.\n")
    record(tmp_path, "downstream-item", extra="\n## Dependencies\nself-cycle.\n")
    record(tmp_path, "unrelated-item")

    result = inventory(tmp_path)
    items = {row["item_id"]: row for row in result["items"]}

    assert result["errors"] == []
    assert result["eligible"] == ["unrelated-item"]
    assert items["self-cycle"]["dependency_diagnostics"][0]["kind"] == "dependency_cycle"
    assert items["self-cycle"]["dependency_blocker"]["dependency_path"] == ["self-cycle", "self-cycle"]
    assert items["downstream-item"]["dependency_blocker"]["dependency_path"] == [
        "downstream-item", "self-cycle", "self-cycle",
    ]


def test_duplicate_ids_report_every_source_and_publish_no_partial_inventory(tmp_path):
    first = record(tmp_path, "duplicate-item", folder="ready")
    second = record(tmp_path, "duplicate-item", folder="feature-backlog/epic")
    record(tmp_path, "unrelated-item")

    result = inventory(tmp_path)

    assert result["items"] == [] and result["eligible"] == [] and result["counts"] == {}
    assert len(result["errors"]) == 1
    assert first.relative_to(tmp_path).as_posix() in result["errors"][0]
    assert second.relative_to(tmp_path).as_posix() in result["errors"][0]


@pytest.mark.parametrize("defect", ["provider", "lifecycle", "unreadable", "unsafe"])
def test_fatal_provider_record_defects_publish_no_partial_observation(tmp_path, defect):
    record(tmp_path, "unrelated-item")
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

    result = inventory(tmp_path)

    assert result["items"] == [] and result["eligible"] == [] and result["counts"] == {}
    assert result["errors"]


def test_existing_active_dependency_outside_epic_resolves_without_reordering_series(tmp_path):
    record(tmp_path, "outside-parent", "Running", folder="defect-backlog")
    first = record(tmp_path, "first-item", extra="Series: backlog/feature-backlog/epic/index.md",
                   folder="feature-backlog/epic")
    record(tmp_path, "second-item", extra="Series: backlog/feature-backlog/epic/index.md\n\n## Dependencies\noutside-parent.\n",
           folder="feature-backlog/epic")
    (first.parent / "index.md").write_text(
        "# Series\n## Required Order\n1. [First](first-item.md)\n2. [Second](second-item.md)\n")

    result = inventory(tmp_path)
    second = {row["item_id"]: row for row in result["items"]}["second-item"]

    assert result["errors"] == []
    assert second["dependencies"] == ["outside-parent", "first-item"]
    assert second["effective_state"] == "Waiting"


def test_group_decision_lists_context_separately_from_selectable_answers():
    from codex_backlog.provider import _provider_context

    record = """## Current User Action Required
### Question for User
Where should we look?

- End the search.

### Affected items
- First item is missing a test.
- Second item is missing a review.

### How to answer
Provide a case name and file location.
"""
    _, action = _provider_context(record, "User Action Required")
    assert action["options"] == ["End the search."]
    assert action["affected_items"] == ["First item is missing a test.", "Second item is missing a review."]
    assert action["answer_guidance"] == "Provide a case name and file location."
    _, later = _provider_context(record + "\n## Current User Action Required\n### Question for User\nWhich route?", "User Action Required")
    assert later["question"] == "Which route?"
    assert "affected_items" not in later and "answer_guidance" not in later


@pytest.mark.parametrize("repeat", [False, True])
def test_item_move_during_discovery_rescans_once(tmp_path, monkeypatch, repeat):
    import errno
    from pathlib import Path

    source = record(tmp_path, "moving-item", folder="feature-backlog")
    # Destination queue is visited before the source queue.
    target = tmp_path / "backlog/defect-backlog/moving-item.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    record(tmp_path, "independent-item", folder="feature-backlog")
    original = Path.open
    lost = []
    def racing_open(path, *args, **kwargs):
        if args and args[0] == "rb" and (path == source or (repeat and path == target)):
            lost.append(path)
            path.rename(target if path == source else source)
            raise FileNotFoundError(errno.ENOENT, "Record moved", str(path))
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", racing_open)
    rows = inventory(tmp_path, scheduling_only=True)
    if repeat:
        assert len(lost) == 2 and rows["global_errors"] and not rows["eligible"]
    else:
        assert lost == [source] and not rows["global_errors"]
        assert {r["path"] for r in rows["items"]} == {str(target.relative_to(tmp_path)), "backlog/feature-backlog/independent-item.md"}
