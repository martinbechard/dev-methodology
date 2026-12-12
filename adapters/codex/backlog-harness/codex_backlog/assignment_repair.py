"""Explicit read-only proof of an already copied, independently reviewed answer repair.

The manifest is review input, not dispatch authority. Commit it and its independent
review with the item before continuing work. Ordinary automatic recovery stays strict.
"""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from .assignment_answer import (
    linked_source,
    question_body,
    question_scope,
    recorded_submission,
)
from .provider import _provider_context, _sections, inventory, revision
from .recovery_transaction import git, git_content


def require(condition, message):
    if not condition:
        raise ValueError(message)


def content(repo, commit, path):
    data = git_content(repo, commit, [path], git)[path]
    require(data is not None, "Missing committed repair evidence")
    return data.decode()


def ancestor(repo, before, after):
    require(not subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", before, after],
        capture_output=True, check=False,
    ).returncode, "Repair evidence is not in the retained history")


def pending_journal(repo, key):
    directory = Path(os.fsdecode(git(repo, "rev-parse", "--git-path", "backlog-harness-recovery").strip()))
    return (repo / directory / (hashlib.sha256(key.encode()).hexdigest() + ".json")).exists()


def replace_resolution(text, expected, replacement):
    question = _provider_context(text, "User Action Required")[1]
    require(question and question["resolution"] == expected, "Unexpected repair resolution")
    body = question_body(text, question)
    scope = question_scope(body, expected)
    require(scope is not None and text.count(body) == 1, "Ambiguous repair question")
    updated = body.replace("### Resolution\n" + expected,
                           "### Resolution\n" + replacement)
    # Preserve the source's blank lines without allowing an unrelated occurrence.
    if updated == body:
        updated, count = re.subn(r"(?m)^(### Resolution[ \t]*\n\s*)" + re.escape(expected)
                                 + r"(?=\s*(?:^### |\Z))",
                                 lambda match: match[1] + replacement, body)
        require(count == 1, "Ambiguous repair resolution")
    return text.replace(body, updated)


def observe(repo, request):
    """Check exact reviewed deltas without finishing transactions or publishing anything."""
    manifest = request["manifest"]
    require(isinstance(manifest, dict) and set(manifest) == {
        "schema_version", "primary_revision", "answer_commit", "correction_commit",
        "primary_appendix", "copy_commit", "copy_appendix", "worker_head",
        "worker_revision", "worker_appendix",
    } and manifest["schema_version"] == 1, "Invalid repair manifest")
    for name in ("answer_commit", "correction_commit", "copy_commit", "worker_head"):
        require(isinstance(manifest[name], str) and re.fullmatch(r"[a-f0-9]{40}", manifest[name]),
                "Expected full repair commit identities")
    for name in ("primary_appendix", "copy_appendix", "worker_appendix"):
        require(isinstance(manifest[name], str), "Expected literal reviewed additions")
    key = request["item_id"]
    require(not pending_journal(repo, key), "Pending primary publication prevents read-only proof")
    snapshot = inventory(repo, scheduling_only=True)
    rows = [row for row in snapshot["items"] if row["item_id"] == key]
    require(len(rows) == 1 and not snapshot.get("global_errors"), "Ambiguous primary item")
    item = rows[0]
    require(item["stored_state"] == "Ready" and not item["causal_items"]
            and not item["dependency_diagnostics"], "Primary assignment is not ready for recovery")
    path = item["path"]
    pending = f"backlog/user-action-required/{key}.md"
    current = content(repo, "HEAD", path)
    require(revision(path, current.encode()) == manifest["primary_revision"]
            and not git(repo, "status", "--porcelain", "--", path, pending), "Stale or dirty primary item")
    answer_commit, correction = manifest["answer_commit"], manifest["correction_commit"]
    ancestor(repo, answer_commit, correction)
    ancestor(repo, correction, "HEAD")
    answered = content(repo, answer_commit, path)
    corrected = replace_resolution(answered, "Pending.Answered.", "Answered.")
    # The correction must be a real, isolated label fix; additional constraints
    # are reviewed literally, never ignored by material_revision or a title list.
    before = content(repo, correction + "^", path)
    require(content(repo, correction, path) == replace_resolution(before, "Pending.Answered.", "Answered."),
            "Correction changed more than the malformed resolution")
    require(current == corrected + manifest["primary_appendix"], "Unreviewed primary scope change")
    submission = recorded_submission(answered)
    require(submission and recorded_submission(current) == submission
            and submission["item_id"] == key and submission["project"] == str(repo)
            and submission["workspace"] == str(repo), "Changed or invalid saved answer")
    source = content(repo, answer_commit + "^", pending)
    observed = submission["observed"]
    require(observed.get("locator") == pending and observed.get("candidate") is None
            and observed.get("revision") == revision(pending, source.encode()), "Changed observed answer scope")
    original_question = _provider_context(source, "User Action Required")[1]
    resolved_question = _provider_context(current, "User Action Required")[1]
    require(original_question and not original_question["resolved"] and resolved_question
            and resolved_question["resolved"]
            and original_question["question"] == resolved_question["question"] == observed.get("question"),
            "Changed answer question")
    terms = question_scope(question_body(source, original_question), original_question["resolution"])
    require(terms is not None and terms == question_scope(question_body(current, resolved_question),
                                                        resolved_question["resolution"]), "Changed full question terms")
    source_header = source.partition("\n## ")[0].replace("Status: User Action Required", "Status: Ready", 1)
    require(source_header.split() == answered.partition("\n## ")[0].split(), "Changed source identity or ownership")
    answered_sections = _sections(corrected, retain_examples=True)
    for title, body in _sections(source, retain_examples=True):
        if title != original_question["source_section"]:
            require((title, body) in answered_sections, "Answer changed original scope: " + title)
    bindings = list(linked_source(source, question_body(source, original_question)))
    require(len(bindings) == 1, "Ambiguous original assignment")
    branch, checkpoint, digest = bindings[0]
    ref = "refs/heads/" + branch
    require(not subprocess.run(["git", "check-ref-format", ref], capture_output=True, check=False).returncode,
            "Invalid assigned branch")
    records = git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    matches = [Path(os.fsdecode(row.split(b"\0", 1)[0].removeprefix(b"worktree ")))
               for row in records if b"branch " + ref.encode() in row.split(b"\0")]
    require(len(matches) == 1 and matches[0].resolve() != repo.resolve(), "Ambiguous assigned checkout")
    workspace = matches[0]
    head = manifest["worker_head"]
    require(git(workspace, "rev-parse", "HEAD").decode().strip() == head,
            "Assigned branch advanced after review")
    require(not pending_journal(workspace, key), "Pending worker publication prevents read-only proof")
    require(not git(workspace, "status", "--porcelain", "--", f":(glob)backlog/**/{key}.md"),
            "Assigned answer has unpublished edits")
    worker_snapshot = inventory(workspace, scheduling_only=True)
    worker_rows = [row for row in worker_snapshot["items"] if row["item_id"] == key]
    require(len(worker_rows) == 1 and not worker_snapshot.get("global_errors")
            and worker_rows[0]["path"] == path, "Ambiguous assigned item")
    copy = manifest["copy_commit"]
    require(git(repo, "rev-parse", copy + "^").decode().strip() == checkpoint,
            "Ready copy does not follow the bound checkpoint")
    ancestor(repo, copy, head)
    old = content(repo, checkpoint, pending)
    question = _provider_context(old, "User Action Required")[1]
    require(question and not question["resolved"] and hashlib.sha256(question_body(old, question).encode()).hexdigest() == digest,
            "Changed original assigned question")
    require(f"Work Item ID: {key}" in old.partition("\n## ")[0].splitlines()
            and "Status: User Action Required" in old.partition("\n## ")[0].splitlines(), "Changed assignment identity")
    expected = replace_resolution(old, "Pending.", "Answered.\n\n" + submission["decision"]["answer"])
    expected = expected.replace("Status: User Action Required", "Status: Ready", 1)
    expected = expected.replace("\n## User Action Required Evidence\n", "\n## Historical User Action Required Evidence\n")
    copied = content(repo, copy, path)
    require(copied == expected.rstrip() + manifest["copy_appendix"], "Unreviewed Ready copy change")
    require(recorded_submission(copied) == submission, "Ready copy lost the saved answer")
    worker = content(repo, head, path)
    require(worker == copied.replace("Status: Ready", "Status: Running", 1) + manifest["worker_appendix"]
            and revision(path, worker.encode()) == manifest["worker_revision"], "Unreviewed worker scope change")
    require(git_content(repo, head, [pending], git)[pending] is None
            and git_content(repo, copy, [pending], git)[pending] is None, "Pending assignment copy still exists")
    require(recorded_submission(worker) == submission and _provider_context(worker, "User Action Required")[1]["resolved"],
            "Worker answer is not resolved")
    original_terms = question_scope(question_body(old, question), question["resolution"])
    for text in (copied, worker):
        resolved = _provider_context(text, "User Action Required")[1]
        require(resolved and resolved["resolved"] and original_terms is not None
                and question_scope(question_body(text, resolved), resolved["resolution"]) == original_terms,
                "Changed copied question terms")
    # Every additional primary constraint stays available verbatim on the worker.
    require(not manifest["primary_appendix"].strip() or manifest["primary_appendix"].lstrip().startswith("## "),
            "Unstructured primary additions")
    for title, body in _sections(manifest["primary_appendix"], retain_examples=True):
        require(body.strip() in worker, "Worker lost a reviewed primary constraint: " + title)
    require(content(repo, "HEAD", path) == current and not git(repo, "status", "--porcelain", "--", path, pending)
            and git(workspace, "rev-parse", "HEAD").decode().strip() == head
            and not git(workspace, "status", "--porcelain", "--", f":(glob)backlog/**/{key}.md")
            and not pending_journal(repo, key) and not pending_journal(workspace, key), "Repair observation changed")
    return {"automatic_dispatch": False, "historical_ready_verified": True, "handoff_confirmed": True,
            "observed_after_start": True, "primary_revision": manifest["primary_revision"],
            "worker_head": head, "copy_commit": copy,
            "manifest_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            "answered_assignment": {"branch": branch, "checkpoint": checkpoint,
                                    "decision_id": submission["decision_id"], "answer": submission["decision"]["answer"]}}
