"""Apply a recovery recommendation to one revision of the project's file tracker."""
import fcntl
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

from . import followup_handoff, lifecycle_snapshot, recovery_transaction
from .assignment_answer import (
    question_body,
    question_scope,
    recorded_submission,
    readiness_record,
    readiness_text,
    restored_answer_note,
    saved_assignment_answer,
    verified_answer,
)
from .file_work_item_provider import material_revision
from .provider import FOLLOWUP_TITLES, _provider_context, _section_fields, _sections, inventory, revision

STATES = {"Ready", "Queued", "Awaiting Review", "User Action Required"}
QUEUES = {kind: kind.lower() + "-backlog" for kind in ("Feature", "Defect", "Analysis", "Investigation")}
RETRY_OR_PAUSE = ["Try another recovery approach.", "Pause this item until I choose to resume it."]


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=check)


def worker_answer_copy(repo, item, original, answer):
    """Rebuild one authorized copy from immutable question and decision records."""
    binding = saved_assignment_answer(repo, item, original.decode(), verify_checkout=False)
    if not binding or binding != answer or item.get("series"):
        raise ValueError("The answer or saved assignment changed before copying")
    ref = "refs/heads/" + answer["branch"]
    rows = recovery_transaction.git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    matches = [Path(row.split(b"\0", 1)[0].removeprefix(b"worktree ").decode())
               for row in rows if b"branch " + ref.encode() in row.split(b"\0")]
    if len(matches) != 1 or matches[0].resolve() == repo.resolve():
        raise ValueError("Expected one separate assigned worktree")
    workspace = matches[0]
    if git(workspace, "merge-base", "--is-ancestor", answer["checkpoint"], "HEAD", check=False).returncode:
        raise ValueError("Assigned branch no longer contains the question checkpoint")
    pending = "backlog/user-action-required/" + item["item_id"] + ".md"
    destination = item["path"]
    if pending == destination:
        raise ValueError("Expected a Ready destination")
    before = recovery_transaction.git_content(workspace, answer["checkpoint"], [pending, destination],
                                              recovery_transaction.git)
    if not before[pending] or before[destination] is not None:
        raise ValueError("The saved assignment does not have one pending question")
    text = before[pending].decode()
    question = _provider_context(text, "User Action Required")[1]
    body = question_body(text, question)
    if body != answer["original_request"]:
        raise ValueError("The assigned question changed")
    choice = answer.get("decision", {"kind": "answer", "answer": answer.get("answer")})
    label = "Approved." if choice["kind"] == "allow" else "Answered."
    updated, count = re.subn(r"(?m)^(### Resolution[ \t]*\n\s*)Pending\.?[ \t]*(?=\n|$)",
                             lambda match: match[1] + label, body, count=1)
    if count != 1 or text.count(body) != 1:
        raise ValueError("Expected one pending resolution")
    text = text.replace(body, updated)
    header, mark, rest = text.partition("\n## ")
    header, count = re.subn(r"(?m)^Status: User Action Required$", "Status: Ready", header)
    if count != 1:
        raise ValueError("Expected one pending status")
    text = (header + mark + rest).rstrip() + "\n"
    # Keep arbitrary answer Markdown inside its structured record. Injecting it
    # into Resolution could create new authoritative sections or instructions.
    if "decision" in answer:
        from .human_submission import OUTCOME, RECEIPT, _records, _section

        for title in (RECEIPT, OUTCOME, "Human Submission Readiness"):
            records = [record for record in _records(original.decode(), title)
                       if record.get("decision_id", record.get("request", {}).get("decision_id")) == answer["decision_id"]]
            if (title in (RECEIPT, OUTCOME) and len(records) != 1) or len(records) > 1:
                raise ValueError("Ambiguous decision evidence")
            for record in records:
                text += _section(title, record)
    else:
        records = [(title, body) for title, body in _sections(original.decode(), retain_examples=True)
                   if (title == "Recorded Human Decision" or title.startswith("Recorded Human Decision — "))
                   and "Decision ID: " + answer["decision_id"] in body.splitlines()]
        if len(records) != 1:
            raise ValueError("Ambiguous recorded human decision")
        title, record = records[0]
        text += "\n## " + title + "\n" + record.rstrip() + "\n"
    resolved = _provider_context(text, "User Action Required")[1]
    if (not resolved or not resolved["resolved"] or
            question_scope(question_body(text, resolved), resolved.get("resolution")) !=
            question_scope(body, question.get("resolution"))):
        raise ValueError("The copied resolution changed the question scope")
    return workspace, {pending: [before[pending].decode(), None], destination: [None, text]}


def worker_answer_confirmed(repo, item, original, answer):
    """Confirm the actual committed, clean copy before permitting startup."""
    try:
        workspace, changes = worker_answer_copy(repo, item, original, answer)
        expected = {path: new.encode() if new is not None else None for path, (_, new) in changes.items()}
        return (not recovery_transaction.marker(workspace, item["item_id"]).exists()
                and not git(workspace, "status", "--porcelain", "--",
                            f":(glob)backlog/**/{item['item_id']}.md").stdout
                and recovery_transaction.git_content(workspace, "HEAD", list(changes), recovery_transaction.git) == expected)
    except (ValueError, KeyError, subprocess.CalledProcessError):
        return False


def pending_answer_copy(workspace, item, answer, changes):
    """Recognize only the journal for this exact decision and assigned checkpoint."""
    journal = recovery_transaction.marker(workspace, item["item_id"])
    if not journal.exists():
        return False
    transaction = json.loads(journal.read_bytes())
    pending = "backlog/user-action-required/" + item["item_id"] + ".md"
    expected = dict(item=item["item_id"], branch=answer["branch"], source=pending,
                    series=None, state="Ready", changes=changes)
    if (not isinstance(transaction, dict)
            or not isinstance(transaction.get("id"), str)
            or not re.fullmatch(r"[0-9a-f]{32}", transaction["id"])
            or {key: value for key, value in transaction.items() if key != "id"} != expected):
        raise ValueError("Pending answer copy belongs to another decision")
    copied = {path: new.encode() if new is not None else None for path, (_, new) in changes.items()}
    if (git(workspace, "rev-parse", "HEAD").stdout.strip() != answer["checkpoint"]
            and recovery_transaction.git_content(workspace, "HEAD", list(changes), recovery_transaction.git) != copied):
        raise ValueError("The saved assignment advanced before the interrupted copy")
    return True


def observed_worker_answer(repo, item, original):
    answer = saved_assignment_answer(repo, item, original.decode(), verify_checkout=False)
    if answer:
        try:
            workspace, changes = worker_answer_copy(repo, item, original, answer)
        except (ValueError, KeyError, subprocess.CalledProcessError):
            pass
        else:
            try:
                interrupted = pending_answer_copy(workspace, item, answer, changes)
            except (ValueError, KeyError, OSError, subprocess.CalledProcessError):
                return {"answer_copy_conflict": True}
            if interrupted:
                return {"answered_assignment": answer, "interrupted_answer_copy": True}
    current = saved_assignment_answer(repo, item, original.decode())
    return {"answered_assignment": current} if current else {}


def apply_worker_answer(repo, item, original, answer):
    workspace, changes = worker_answer_copy(repo, item, original, answer)
    pending = "backlog/user-action-required/" + item["item_id"] + ".md"
    if pending_answer_copy(workspace, item, answer, changes):
        recovery_transaction.finish(workspace, item["item_id"])
    elif not worker_answer_confirmed(repo, item, original, answer):
        if (git(workspace, "rev-parse", "HEAD").stdout.strip() != answer["checkpoint"]
                or git(workspace, "status", "--porcelain", "--", f":(glob)backlog/**/{item['item_id']}.md").stdout):
            raise ValueError("The saved assignment changed before copying")
        assigned = {**item, "path": pending}
        checked = recovery_transaction.item_changes(workspace, assigned, workspace / item["path"],
                                                    changes[pending][0].encode(), changes[item["path"]][1])
        if checked != changes:
            raise ValueError("Unexpected answer copy paths")
        recovery_transaction.publish(workspace, assigned, answer["branch"], "Ready", changes)
    if not worker_answer_confirmed(repo, item, original, answer):
        raise ValueError("The committed answer copy could not be confirmed")
    return workspace


def paragraph(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 8000:
        raise ValueError("Expected a short text field")
    return " ".join(value.split())


def technical_question(title, question, options):
    return (question == f"Should the harness try another recovery approach for {title}, or pause this work?"
            and options == RETRY_OR_PAUSE)


def restore_answered_assignment(repo, item, original, request, primary):
    """Restore the exact Ready record superseded only by a legacy technical prompt."""
    text = original.decode()
    decision = item.get("user_action")
    if (item["stored_state"] != "User Action Required" or not decision or decision["resolved"]
            or (decision["resolution"] or "").lower().rstrip(".") != "pending"
            or not technical_question(item["title"], decision["question"], decision["options"])
            or revision(item["path"], original) != request["revision"]):
        raise ValueError("The observed legacy recovery prompt is no longer pending")
    if item["causal_items"] or item["dependency_diagnostics"] or item.get("series"):
        raise ValueError("The saved Ready record needs a separate prerequisite or series check")
    commit = request["answer_commit"]
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected the full commit that recorded the answer")
    target = repo / "backlog" / QUEUES[item["type"]] / Path(item["path"]).name
    path = str(target.relative_to(repo))
    ready = recovery_transaction.git_content(repo, commit, [path], recovery_transaction.git)[path]
    if not ready:
        raise ValueError("The commit does not contain the answered Ready record")
    ready_text = ready.decode()
    prefix, replaced = re.subn(r"^Status: Ready$", "Status: User Action Required", ready_text, count=1, flags=re.M)
    if replaced != 1 or not text.startswith(prefix):
        raise ValueError("The work item changed after the answer was recorded")
    tail = _sections(text[len(prefix):])
    if (len(tail) != 2 or tail[0][0] != "Blocked Evidence"
            or _section_fields(tail[0][1]).get("blocker owner") != "Harness"
            or tail[1][0] != decision["source_section"]):
        raise ValueError("The answer was superseded by more than a technical timeout and prompt")
    answer = verified_answer(repo, {**item, "path": path, "stored_state": "Ready"}, ready_text,
                             recorded_submission(ready_text), commit, observed_commit=commit)
    if not answer:
        raise ValueError("The Ready answer does not match the current saved assignment")
    if target.exists() or target.is_symlink() or target.parent.is_symlink():
        raise ValueError("The Ready destination is already occupied or unsafe")
    restored = ready_text.rstrip() + "\n" + restored_answer_note(answer["decision_id"])
    changes = recovery_transaction.item_changes(repo, item, target, original, restored)
    recovery_transaction.publish(repo, item, primary, "Ready", changes)
    return {"state": "Ready", "decision_id": answer["decision_id"], "branch": answer["branch"],
            "checkpoint": answer["checkpoint"],
            "detail": "Restored the committed answer for preparation. The timeout and prompt remain in Git history."}


def recorded_review_target(original, item_id):
    header = original.partition("\n## ")[0]
    match = re.search(r"^Integration Evidence: refs/heads/(\S+) ([0-9a-f]{40})$", header, re.M)
    if match:
        return match.groups()
    # Older items named the assignment and candidate in their handoff text.
    # Require a single explicit pair. The caller also verifies ancestry in Git.
    branches = set(re.findall(r"\bbranch\s+`([^`\s]+)`", original, re.I))
    candidates = set(re.findall(r"\bcandidate(?: commit)?\s+`([0-9a-f]{40})`", original, re.I))
    if len(branches) == len(candidates) == 1:
        branch = branches.pop()
        if branch.endswith("/" + item_id):
            return branch, candidates.pop()
    raise ValueError("Review needs a named branch and full candidate commit")


def recovery_change(proposal, item, repo, original):
    if not isinstance(proposal, dict) or set(proposal) != {"next_status", "work_item_update"}:
        raise ValueError("Expected only next_status and work_item_update")
    state = proposal["next_status"]
    if state not in STATES:
        raise ValueError("Unsupported recovery status")
    issues = item["dependency_diagnostics"]
    if item.get("text_error"):
        update = proposal["work_item_update"]
        if not isinstance(update, dict) or not (
                (state == "Ready" and update.get("instructions")) or
                (state == "User Action Required" and update.get("question"))):
            raise ValueError("A damaged record needs restoration instructions or a specific question")
        issues = [issue for issue in issues if issue["kind"] != "invalid_item_text"]
    if state in {"Ready", "Awaiting Review"} and (item["causal_items"] or issues):
        for problem in item["dependency_diagnostics"]:
            if problem["kind"] == "invalid_item_history":
                raise ValueError(problem["message"])
        raise ValueError("Prerequisites prevent this handoff")
    if state == "Queued":
        if not item["causal_items"] or item["dependency_diagnostics"]:
            raise ValueError("Queued requires a valid unfinished prerequisite")
        state = "Waiting"
    update = proposal["work_item_update"]
    if update is not None and (not isinstance(update, dict) or not update):
        raise ValueError("Use null when no information needs adding")
    fields = set(update or {})
    note = signal = None
    if state == "Awaiting Review":
        if fields in (set(), {"instructions"}):
            branch, commit = recorded_review_target(original, item["item_id"])
        elif fields == {"branch", "candidate", "instructions"}:
            branch, commit = paragraph(update["branch"]), paragraph(update["candidate"])
        else:
            raise ValueError("Unexpected review fields")
        ref = "refs/heads/" + branch
        if not re.fullmatch(r"[0-9a-f]{40}", commit) or git(repo, "check-ref-format", ref, check=False).returncode:
            raise ValueError("Invalid review handoff")
        if git(repo, "merge-base", "--is-ancestor", commit, ref, check=False).returncode:
            raise ValueError("Candidate is absent from the named branch")
        if branch not in original and not branch.endswith("/" + item["item_id"]):
            raise ValueError("Branch is not identified by this assignment")
        signal = f"{ref} {commit}"
    elif state == "User Action Required":
        if not fields:
            _, decision = _provider_context(original, state)
            if not decision or decision["resolved"]:
                raise ValueError("No unanswered question is recorded")
        elif fields == {"question", "context", "options"}:
            options = update["options"]
            if not isinstance(options, list) or len(options) > 12:
                raise ValueError("Invalid decision choices")
            lines = ["## Current User Action Required", "", "### Question for User", "", paragraph(update["question"]), ""]
            lines.extend("- " + paragraph(option) for option in options)
            lines.extend(["", "### How to answer", "", paragraph(update["context"]), "", "### Resolution", "", "Pending."])
            note = "\n".join(lines)
        else:
            raise ValueError("Unexpected decision fields")
    elif fields and fields != {"instructions"}:
        raise ValueError("Unexpected work item update fields")
    if "instructions" in fields and (fields == {"instructions"} or update["instructions"] is not None):
        note = "## Recovery Plan\n\n" + paragraph(update["instructions"])
    return state, note, signal


def committed_worker_question(repo, item, request):
    """Read only a new open decision at the exact commit on the assigned branch."""
    key = item["item_id"]
    branch, base, candidate = (request[name] for name in ("branch", "worker_base", "candidate"))
    if (not all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{40}", v) for v in (base, candidate))
            or not isinstance(branch, str) or not branch
            or git(repo, "check-ref-format", "refs/heads/" + branch, check=False).returncode
            or git(repo, "rev-parse", "--verify", "refs/heads/" + branch).stdout.strip() != candidate
            or git(repo, "merge-base", "--is-ancestor", base, candidate, check=False).returncode):
        raise ValueError("The saved candidate does not match its assignment")
    name = f"backlog/user-action-required/{key}.md"
    def read_decision(commit):
        data = recovery_transaction.git_content(repo, commit, [name], recovery_transaction.git)[name]
        if not data:
            return "", None
        text = data.decode()
        header = text.partition("\n## ")[0].splitlines()
        if f"Work Item ID: {key}" not in header or "Status: User Action Required" not in header:
            return text, None
        return text, _provider_context(text, "User Action Required")[1]
    text, question = read_decision(candidate)
    previous_text, previous = read_decision(base)
    if (not question or question["resolved"] or not (question.get("resolution") or "").lower().startswith("pending")
            or (previous == question and question_body(previous_text, previous) == question_body(text, question))):
        raise ValueError("The candidate has no new unanswered decision for this item")
    return question_body(text, question), question


def publish_worker_question(repo, item, original, request, primary):
    target = repo / "backlog/user-action-required" / (item["item_id"] + ".md")
    state = item["stored_state"]
    def result(detail):
        return {"state": state, "detail": detail}
    if item.get("text_error"):
        return {"unverified": True, **result(item["text_error"])}
    if state == "User Action Required":
        return result("The main backlog already has a user decision.")
    if state not in {"Ready", "Starting", "Running"}:
        return result("The main backlog has a newer disposition.")
    if request["branch"] == primary:
        raise ValueError("The worker question must come from its delivery branch")
    try:
        body, question = committed_worker_question(repo, item, request)
    except ValueError as exc:
        return {"unverified": True, **result(str(exc))}
    base = request["main_base"]
    if (not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40}", base)
            or git(repo, "merge-base", "--is-ancestor", base, "HEAD", check=False).returncode):
        raise ValueError("Missing assignment version")
    initial = recovery_transaction.git_content(repo, base, [item["path"]], recovery_transaction.git)[item["path"]]
    if not initial or material_revision(initial.decode()) != material_revision(original.decode()):
        return result("The main backlog item changed after the worker started.")
    _, recorded = _provider_context(original.decode(), "User Action Required")
    if (recorded and recorded["resolved"] and recorded["question"] == question["question"]
            and question["resolution"].lower().rstrip(".") == "pending"):
        try:
            prior = question_scope(question_body(original.decode(), recorded), recorded["resolution"])
        except ValueError:
            prior = None
        if prior is not None and prior == question_scope(body, question["resolution"]):
            return result("The main backlog already records an answer to this question.")
    if target.exists() or target.is_symlink() or target.parent.is_symlink():
        raise ValueError("The decision destination is already occupied")
    text, changed = re.subn(r"^Status: " + state + "$", "Status: User Action Required", original.decode(), count=1, flags=re.M)
    text = text.replace("\n## Lifecycle Disposition\n", "\n## Previous lifecycle disposition\n")
    digest = hashlib.sha256(body.encode()).hexdigest()
    note = (f"## Developer question source\n\nBranch: {request['branch']}\n"
            f"Commit: {request['candidate']}\nQuestion SHA256: {digest}\n\n"
            f"## Current User Action Required\n\n{body}")
    text = text.rstrip() + "\n\n" + note + "\n"
    published = _provider_context(text, "User Action Required")[1]
    if changed != 1 or not published or published["resolved"] or published["question"] != question["question"]:
        raise ValueError("The new question conflicts with the current decision history")
    changes = recovery_transaction.item_changes(repo, item, target, original, text, allow_in_place=True)
    recovery_transaction.publish(repo, item, primary, "User Action Required", changes)
    return {"state": "User Action Required", "detail": "Published the developer’s committed question and choices."}


def publish_failure_question(repo, item, original, observed, request, primary):
    """Publish an assessed handoff only while the failed assignment is current."""
    branch = request["branch"]
    ref = "refs/heads/" + branch
    if branch == primary or git(repo, "check-ref-format", ref, check=False).returncode:
        raise ValueError("Expected an assigned delivery branch")
    candidate = request["candidate"]
    if candidate is not None and (not isinstance(candidate, str) or not re.fullmatch(r"[a-f0-9]{40}", candidate)):
        raise ValueError("Expected an exact failed assignment revision")
    reason = request["reason"]
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Expected the recorded assignment failure")
    fingerprint = hashlib.sha256(json.dumps([branch, candidate, request["worktree"], request["revision"], reason]).encode()).hexdigest()
    identity = f"Failure handoff SHA256: {fingerprint}"
    state = observed["state"]
    path = item["path"]
    active_states = {"Ready", "Starting", "Running"}
    committed = None
    if observed["revision"] != request["revision"] or state == "User Action Required":
        committed = recovery_transaction.git_content(repo, "HEAD", [path], recovery_transaction.git)[path]
    if observed["revision"] != request["revision"]:
        if committed is not None and revision(path, committed) == request["revision"]:
            raise ValueError("The tracker item has unpublished changes")
        if state in active_states:
            return {"stale": True, "state": state, "detail": "The tracker records a newer disposition or decision."}
    if state == "User Action Required":
        if committed != original:
            raise ValueError("The tracker item has unpublished changes")
        source_text = recovery_transaction.publication_text(repo, item, original)
        _, decision = _provider_context(source_text, state)
        # Confirm a question committed before an interrupted caller could record the outcome.
        last_handoff = source_text.rpartition("\n## Assignment failure handoff\n")[2]
        if decision and not decision["resolved"] and last_handoff.startswith(f"\n{identity}\n") \
                and last_handoff.count("\n## ") == 1:
            return {"state": state, "detail": decision["question"]}
    if state not in active_states:
        return {"stale": True, "state": state, "detail": "The tracker records a newer disposition or decision."}
    facts = lifecycle_snapshot.assignment(repo, item)
    if not facts:
        raise ValueError("The tracker has no verified assignment locator for the recorded failure")
    if candidate is None and facts.get("ref") == ref and facts.get("workspace_count") == 1:
        raise ValueError("The failed revision could not be captured for the registered assignment")
    if (facts.get("ref") != ref or facts.get("tip") != candidate
            or facts.get("workspace_count") != 1
            or facts.get("workspace") != request["worktree"]):
        return {"stale": True, "state": state, "detail": "The assigned branch changed after the failure."}

    if facts.get("unpublished"):
        raise ValueError("The assigned item has unpublished changes")
    if facts.get("state") not in active_states:
        return {"stale": True, "state": state, "detail": "The assignment records a newer disposition."}

    source_text = recovery_transaction.publication_text(repo, item, original)
    state, note, _ = recovery_change(request["proposal"], item, repo, source_text)
    if state != "User Action Required" or not note:
        raise ValueError("Expected one new question for the failed assignment")
    header, mark, body = source_text.partition("\n## ")
    header, count = re.subn(r"^Status: [^\r\n]+$", "Status: " + state, header, flags=re.M)
    if count != 1:
        raise ValueError("Expected one stored status")
    text = (header + mark + body).replace("\n## Lifecycle Disposition\n", "\n## Previous lifecycle disposition\n")
    failure = "\n".join("> " + line for line in reason.splitlines())
    text = (f"{text.rstrip()}\n\n## Assignment failure handoff\n\n{identity}\n"
            f"Branch: {branch}\nCommit: {candidate}\n\n{failure}\n\n{note}\n")
    target = repo / "backlog/user-action-required" / (item["item_id"] + ".md")
    if target.exists() or target.is_symlink() or target.parent.is_symlink():
        raise ValueError("The failure question destination is occupied")
    changes = recovery_transaction.item_changes(repo, item, target, original, text)
    condition = {key: facts[key] for key in ("ref", "tip", "workspace", "workspace_count", "unpublished")}
    if recovery_transaction.publish(repo, item, primary, state, changes, assignment=condition) is None:
        return {"stale": True, "state": observed["state"], "detail": "The assignment changed during publication."}
    saved = recovery_transaction.git_content(repo, "HEAD", [str(target.relative_to(repo))],
                                             recovery_transaction.git)
    committed = saved[str(target.relative_to(repo))]
    if committed != text.encode():
        raise ValueError("The failure question could not be confirmed in the committed tracker")
    _, decision = _provider_context(committed.decode(), state)
    if not decision or decision["resolved"]:
        raise ValueError("The committed failure handoff has no open question")
    return {"state": state, "detail": decision["question"]}


def assignment_failure(repo, item, original, observed, request, primary):
    """Record a bound failure or confirm the same assignment for retry admission."""
    admission = request["action"] == "check_assignment_retry"
    branch = request["branch"]
    candidate = request["candidate"]
    reason = request.get("reason")
    transient = request.get("transient")
    if (not isinstance(branch, str) or branch == primary
            or git(repo, "check-ref-format", "refs/heads/" + branch, check=False).returncode
            or not isinstance(candidate, str) or not re.fullmatch(r"[a-f0-9]{40}", candidate)
            or not admission and (not isinstance(reason, str) or not reason.strip()
                                  or type(transient) is not bool)):
        raise ValueError("Expected a bound assignment failure and its retry assessment")

    path = item["path"]
    committed = recovery_transaction.git_content(repo, "HEAD", [path], recovery_transaction.git)[path]
    if committed != original:
        raise ValueError("The tracker item has unpublished changes")
    already_recorded = False
    if not admission:
        fingerprint = hashlib.sha256(json.dumps(
            [branch, candidate, request["worktree"], request["revision"], reason, transient]
        ).encode()).hexdigest()
        quoted_reason = "\n".join("> " + line for line in reason.splitlines())
        classification = "Transient" if transient else "Nontransient"
        note = (f"\n\n## Assignment failure\n\nFailure SHA256: {fingerprint}\n"
                f"Branch: {branch}\nCommit: {candidate}\nClassification: {classification}\n\n{quoted_reason}\n")
        encoded_note = note.encode()
        already_recorded = (
            committed.endswith(encoded_note)
            and revision(path, committed[:-len(encoded_note)]) == request["revision"]
        )
    stale = {"stale": True, "state": observed["state"],
             "detail": "The tracker or assignment changed during failure assessment."}
    if (observed["state"] not in {"Ready", "Starting", "Running"}
            or not already_recorded and observed["revision"] != request["revision"]):
        return stale
    facts = lifecycle_snapshot.assignment(repo, item)
    if not facts.get("explicit_checkpoint") and not admission:
        raise ValueError("The tracker has no registered assignment for the recorded failure")
    if (not facts.get("explicit_checkpoint") or facts.get("ref") != "refs/heads/" + branch
            or facts.get("tip") != candidate
            or facts.get("workspace_count") != 1 or facts.get("workspace") != request["worktree"]
            or facts.get("state") not in {"Ready", "Starting", "Running"}):
        return stale
    if facts.get("unpublished"):
        raise ValueError("The assigned item has unpublished changes")
    if item.get("text_error"):
        raise ValueError("The tracker instructions need repair before recording this failure")
    if admission:
        return {**observed, "detail": "Confirmed assignment for retry."}
    if already_recorded:
        return {**observed, "detail": "Confirmed recorded assignment failure.",
                "transient": transient}

    text = original.decode() + note
    changes = recovery_transaction.item_changes(repo, item, repo / path, original, text)
    condition = {key: facts[key] for key in ("ref", "tip", "workspace", "workspace_count", "unpublished")}
    if recovery_transaction.publish(repo, item, primary, observed["state"], changes, assignment=condition) is None:
        return stale
    saved = recovery_transaction.git_content(repo, "HEAD", [path], recovery_transaction.git)[path]
    if saved != text.encode():
        raise ValueError("Cannot confirm the committed assignment failure")
    return {**observed, "revision": revision(path, saved),
            "detail": "Recorded assignment failure.", "transient": transient}


def prepare_ready_assignment(repo, item, original, request, primary):
    """Prepare an exact Ready offer using the provider's registered or saved assignment."""
    key = item["item_id"]
    verify = "prepared_commit" in request
    fields = {"action", "item_id", "dispatch_revision"}
    if verify:
        fields.update({"prepared_commit", "prepared_path"})
    if set(request) != fields:
        raise ValueError("Preparation requires one exact Ready offer")
    if not item["eligible"] or request["dispatch_revision"] != item["dispatch_revision"]:
        return {"status": "stale"}
    if verify and request["prepared_path"] != item["path"]:
        return {"status": "stale"}
    if git(repo, "status", "--porcelain", "--", item["path"]).stdout:
        raise ValueError("The Ready offer has unpublished changes")

    def prepared(workspace, branch, commit):
        if verify and commit != request["prepared_commit"]:
            return {"status": "stale"}
        return {"status": "prepared", "commit": commit, "path": item["path"],
                "item": {"id": key, "worktree": str(workspace), "branch": branch}}

    source = original.decode()
    header, separator, body = source.partition("\n## ")
    sections = {title for title, _ in _sections(source)}
    has_answer = (bool(sections & {"Recorded Human Decision", "Human Submission Outcome"})
                  or any(title.startswith("Recorded Human Decision — ") for title in sections))
    has_plan = "Recovery Plan" in sections
    if has_answer and not has_plan and "Developer question source" in sections:
        answer = saved_assignment_answer(repo, item, source, verify_checkout=False)
        if answer:
            if verify:
                workspace, _ = worker_answer_copy(repo, item, original, answer)
                if not worker_answer_confirmed(repo, item, original, answer):
                    return {"status": "stale"}
            else:
                workspace = apply_worker_answer(repo, item, original, answer)
            return prepared(workspace, answer["branch"], git(workspace, "rev-parse", "HEAD").stdout.strip())

    branch = f"work-item/{key}"
    relative = item["path"]
    workspace_root = repo / ".worktrees"
    workspace = workspace_root / key
    if workspace_root.resolve() != workspace_root or workspace.resolve() != workspace:
        raise ValueError("The assignment workspace has a redirected path")
    ref = f"refs/heads/{branch}"
    tip = git(repo, "rev-parse", "--verify", ref, check=False)
    native = re.findall(r"^Preparation Base: ([0-9a-f]{40})$", header, re.M)
    checkpoint = lifecycle_snapshot.verified_assignment(repo, item)
    if checkpoint and recovery_transaction.marker(Path(checkpoint["worktree"]), key).exists():
        raise ValueError("The linked Ready assignment has an unfinished provider transaction")
    if not native:
        if "Preparation Base:" not in header and not has_answer:
            if (checkpoint and checkpoint["branch"] != primary and checkpoint["path"] == relative
                    and not checkpoint["unpublished"] and not git(
                        checkpoint["worktree"], "status", "--porcelain", "--",
                        f":(glob)backlog/**/{key}.md").stdout):
                assigned = recovery_transaction.git_content(
                    repo, checkpoint["commit"], [relative], recovery_transaction.git)[relative]
                if assigned == original:
                    return prepared(checkpoint["worktree"], checkpoint["branch"], checkpoint["commit"])
        if verify:
            return {"status": "stale"}
        # Established assignments still need their existing answer and recovery procedures.
        if ("Checkpoint Branch:" in header or "Checkpoint Path:" in header
                or "Integration Evidence:" in header or "Preparation Base:" in header
                or tip.returncode == 0 or workspace.exists()):
            return {"status": "preserved"}
        if has_plan or has_answer:
            return {"status": "preserved"}
        base = git(repo, "rev-parse", "HEAD").stdout.strip()
        text = (header.rstrip() + f"\nCheckpoint Branch: {branch}\nCheckpoint Path: {relative}\n"
                + f"Preparation Base: {base}\n" + separator + body)
        changes = recovery_transaction.item_changes(repo, item, repo / relative, original, text)
        recovery_transaction.publish(repo, item, primary, "Ready", changes)
        if recovery_transaction.git_content(repo, "HEAD", [relative], recovery_transaction.git)[relative] != text.encode():
            raise ValueError("Cannot read back the assignment registration")
        # Registration changes dispatch authority. Only the new offer can create the checkout.
        return {"status": "stale"}

    if (checkpoint and checkpoint["branch"] == branch and checkpoint["worktree"] == str(workspace)
            and (has_plan or (has_answer and observed_worker_answer(repo, item, original)))):
        return {"status": "preserved"}

    if (len(native) != 1 or header.splitlines().count(f"Checkpoint Branch: {branch}") != 1
            or header.splitlines().count(f"Checkpoint Path: {relative}") != 1):
        raise ValueError("The registered assignment locator changed")
    base = git(repo, "log", "-1", "--format=%H", f"{native[0]}..HEAD", "--", relative).stdout.strip()
    if not base or recovery_transaction.git_content(repo, base, [relative], recovery_transaction.git)[relative] != original:
        raise ValueError("The assignment locator is absent from its committed checkpoint")
    if verify and (tip.returncode or not workspace.exists()):
        return {"status": "stale"}
    if tip.returncode:
        git(repo, "worktree", "add", "-b", branch, str(workspace), base)
    elif not workspace.exists():
        if tip.stdout.strip() != base:
            raise ValueError("The registered branch advanced without its checkout")
        git(repo, "worktree", "add", str(workspace), branch)
    checkpoint = lifecycle_snapshot.verified_assignment(repo, item)
    if (not checkpoint or checkpoint["worktree"] != str(workspace) or checkpoint["branch"] != branch
            or checkpoint["path"] != relative or checkpoint["commit"] != base
            or recovery_transaction.marker(workspace, key).exists() or git(
                workspace, "status", "--porcelain", "--", f":(glob)backlog/**/{key}.md").stdout):
        raise ValueError("The provider could not verify the registered Ready assignment")
    return prepared(workspace, branch, checkpoint["commit"])


def run(repo, request):
    action = request["action"]
    if action not in {"observe_recovery", "apply_recovery", "publish_worker_question",
                      "observe_assignment_repair", "publish_failure_question",
                      "record_assignment_failure", "check_assignment_retry", "prepare_ready_assignment",
                      "restore_answered_assignment"}:
        raise ValueError("Unsupported recovery operation")
    primary = yaml.safe_load((repo / "PROJECT.yaml").read_text())["workflow_selection"]["canonical_primary_branch"]
    if not primary or not (repo / ".git").is_dir():
        raise ValueError("Expected the primary project checkout")
    with (repo / ".git/backlog-harness-provider.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if git(repo, "branch", "--show-current").stdout.strip() != primary:
            raise ValueError("Recovery requires the configured primary branch")
        if action == "observe_assignment_repair":
            from .assignment_repair import observe

            return observe(repo, request)
        verify_preparation = action == "prepare_ready_assignment" and "prepared_commit" in request
        if verify_preparation and recovery_transaction.marker(repo, request["item_id"]).exists():
            return {"status": "stale"}
        resumed = (None if action == "check_assignment_retry" or verify_preparation
                   else recovery_transaction.finish(repo, request["item_id"]))
        snapshot = inventory(repo, scheduling_only=True)
        item = next((row for row in snapshot["items"] if row["item_id"] == request["item_id"]), None)
        if not item or snapshot.get("global_errors"):
            raise ValueError("Cannot confirm the work item")
        source = repo / item["path"]
        original = source.read_bytes()
        current_revision = revision(item["path"], original)
        if current_revision != item["revision"]:
            raise ValueError("The work item changed during the recovery read")
        if verify_preparation:
            try:
                return prepare_ready_assignment(repo, item, original, request, primary)
            except (ValueError, subprocess.CalledProcessError):
                return {"status": "stale"}
        if action == "prepare_ready_assignment":
            return prepare_ready_assignment(repo, item, original, request, primary)
        if action == "restore_answered_assignment":
            if resumed == "Ready" and item["stored_state"] == "Ready":
                return {"state": "Ready", "detail": "Finished publishing the saved Ready record."}
            return restore_answered_assignment(repo, item, original, request, primary)
        if action == "publish_worker_question":
            return publish_worker_question(repo, item, original, request, primary)
        observed = {"state": item["stored_state"], "revision": current_revision, "path": item["path"]}
        if action == "publish_failure_question":
            return publish_failure_question(repo, item, original, observed, request, primary)
        if action in {"record_assignment_failure", "check_assignment_retry"}:
            return assignment_failure(repo, item, original, observed, request, primary)
        if request.get("epic") is not None:
            epic = (repo / request["epic"]).resolve(strict=True)
            if not epic.is_relative_to(repo.resolve()) or not epic.is_dir():
                raise ValueError("Expected a project epic directory")
            observed["in_scope"] = source.is_relative_to(epic) or bool(
                item.get("series") and (repo / item["series"]).is_relative_to(epic))
            if not observed["in_scope"] and action == "apply_recovery":
                return {"stale": True, "state": observed["state"], "detail": "Item moved outside the selected epic."}
        reconciliation_request = request.get("reconciliation")
        if reconciliation_request is not None:
            observation = lifecycle_snapshot.observe(repo, item, snapshot["scheduling_issues"].get(item["item_id"]),
                                                 reconciliation_request["evidence"])
            if item.get("followup_publication") and item["stored_state"] in {"Blocked", "Waiting"}:
                gate = followup_handoff.observe(repo, item, snapshot["items"])
                observation["facts"]["followups"] = gate
                observation["fingerprint"] = hashlib.sha256(json.dumps(
                    [observation["fingerprint"], gate], sort_keys=True).encode()).hexdigest()
            if action == "observe_recovery":
                observed["reconciliation"] = observation
            elif (observation["fingerprint"] != reconciliation_request["fingerprint"]
                    or observation["detail"]):
                return {"stale": True, **observed, "detail": "Reconciliation evidence changed; observe again."}
        if action == "observe_recovery":
            verified = {"primary_locator": {"path": item["path"], "revision": current_revision}}
            checkpoint = lifecycle_snapshot.verified_assignment(repo, item)
            if checkpoint:
                verified["verified_assignment"] = checkpoint
            if (observed["state"] == "Ready" and b"## Developer question source" in original
                    and (b"## Recorded Human Decision" in original or b"## Human Submission Outcome" in original)
                    and "expected_proposal" not in request):
                verified.update(observed_worker_answer(repo, item, original))
            if "expected_proposal" in request:
                # The expected handoff may already have been superseded or answered.
                try:
                    state, note, signal = recovery_change(request["expected_proposal"], item, repo, original.decode())
                    header = original.decode().partition("\n## ")[0].splitlines()
                    confirmed = (state == observed["state"] and (not note or original.decode().rstrip().endswith(note))
                                 and (not signal or f"Integration Evidence: {signal}" in header)
                                 and not git(repo, "status", "--porcelain", "--", item["path"]).stdout)
                    if "expected_answer" in request:
                        # The caller retains the original binding across publication and restart.
                        # Current headings cannot establish whether this was an answer copy.
                        confirmed = confirmed and worker_answer_confirmed(
                            repo, item, original, request["expected_answer"])
                except ValueError:
                    confirmed = False
                if confirmed and request.get("expected_answer"):
                    confirmed = worker_answer_confirmed(repo, item, original, request["expected_answer"])
                verified["handoff_confirmed"] = bool(confirmed)
            return {**observed, **verified, "resumed": resumed == observed["state"], "dispatch_revision": item["dispatch_revision"],
                    "blocker_reason": (item.get("provider_blocker") or {}).get("reason"),
                    "item_budget_status": item["item_budget"]["status"],
                    "title": item["title"], "scheduling_issue": snapshot["scheduling_issues"].get(item["item_id"]),
                    "unfinished_prerequisites": item["causal_items"]
                    if not item["dependency_diagnostics"] else []}
        if "resume_worker_answer" in request:
            answer = request["resume_worker_answer"]
            if (observed["revision"] != request["revision"] or observed["state"] != "Ready"
                    or item.get("series") or item["causal_items"] or item["dependency_diagnostics"]
                    or snapshot["scheduling_issues"].get(item["item_id"])
                    or git(repo, "status", "--porcelain", "--", item["path"]).stdout):
                raise ValueError("The interrupted answer copy is no longer eligible")
            workspace, _ = worker_answer_copy(repo, item, original, answer)
            if (not recovery_transaction.marker(workspace, item["item_id"]).exists()
                    and not worker_answer_confirmed(repo, item, original, answer)):
                raise ValueError("No interrupted or completed answer copy to resume")
            apply_worker_answer(repo, item, original, answer)
            return {"state": "Ready", "detail": "Confirmed the resumed assignment answer copy."}
        can_recover = observed["state"] in {"Ready", "Blocked"} or (
            observed["state"] == "Waiting" and item["item_id"] in snapshot["scheduling_issues"])
        if reconciliation_request and observed["state"] == "Waiting" and request.get("proposal", {}).get("next_status") == "Ready":
            can_recover = not item["causal_items"] and not item["dependency_diagnostics"]
        if reconciliation_request and observed["state"] == "User Action Required":
            decision = item.get("user_action")
            # An assessment cannot manufacture an answer to a pending human decision.
            can_recover = bool(decision and decision["resolved"] and request["proposal"]["next_status"] == "Ready")
        if observed["revision"] != request["revision"] or not can_recover:
            return {"stale": True, "state": observed["state"], "detail": "Item changed during assessment; reread the current state."}
        if request.get("require_missing_budget") is True and (
            observed["state"] != "Ready" or snapshot["scheduling_issues"].get(item["item_id"])
            or item["item_budget"]["status"] not in {"missing", "invalid"}
            or item["item_budget"]["terminal_exempt"]
            or request.get("proposal", {}).get("next_status") != "User Action Required"
        ):
            return {"stale": True, **observed, "detail": "The item no longer needs a budget decision."}
        child_changes = {}
        publication = item.get("followup_publication") and observed["state"] in {"Blocked", "Waiting"}
        proposal = request.get("proposal") or {}
        if publication and (request.get("publish_followups") or proposal.get("next_status") == "Ready"):
            facts = observation["facts"] if reconciliation_request else {}
            gate = facts.get("followups") or {}
            if "in_parent" not in gate:
                if (not gate.get("children") or facts["issue"] or facts["unfinished"] or facts["diagnostics"]
                        or (facts["question"] and not facts["question"]["resolved"])):
                    raise ValueError("Cannot clear the follow-up publication blocker with unresolved gates")
                child_changes = followup_handoff.publication_changes(repo, gate)
                if request.get("publish_followups") and not proposal:
                    # Earlier controllers publish the children in a separate operation.
                    if child_changes:
                        recovery_transaction.publish(repo, item, primary, observed["state"], child_changes)
                    return {**observed, "detail": "Published the named follow-ups to the team backlog."}
        proposal = request["proposal"]
        # Older controllers can still be serving active assignments during an upgrade.
        # Their retry limit supplies no new human decision, including after a watchdog move.
        update = proposal.get("work_item_update") if isinstance(proposal, dict) else None
        if (isinstance(update, dict) and proposal["next_status"] == "User Action Required"
                and technical_question(item["title"], update.get("question"), update.get("options"))):
            raise ValueError("Technical recovery needs repair. Preserve the item and its decisions.")
        if "answered_assignment" in request:
            answer = saved_assignment_answer(repo, item, original.decode(),
                                             verify_checkout=False)
            if not answer or answer != request["answered_assignment"]:
                return {"stale": True, "state": observed["state"],
                        "detail": "The answer or saved assignment changed before reconciliation."}
            if request.get("restore_worker_answer") is True:
                if (not reconciliation_request or observed["state"] != "Ready" or item.get("series") or item["causal_items"]
                        or item["dependency_diagnostics"] or snapshot["scheduling_issues"].get(item["item_id"])):
                    raise ValueError("Cannot apply the saved answer with unresolved gates")
        source_text = recovery_transaction.publication_text(repo, item, original)
        state, note, signal = recovery_change(proposal, item, repo, source_text)
        if (state in {"Ready", "Awaiting Review"} and item["item_id"] in snapshot["scheduling_issues"]
                and not item.get("text_error")):
            raise ValueError("The tracker reports an unresolved scheduling problem")
        folder = {"Blocked": "blocked", "User Action Required": "user-action-required"}.get(state)
        if not folder and source.parent.name in {"blocked", "user-action-required"}:
            folder = QUEUES[item["type"]]
        target = repo / "backlog" / folder / source.name if folder else source
        series = repo / item["series"] if item.get("series") else None
        if series and folder in QUEUES.values() and (not series.resolve().is_relative_to((repo / "backlog").resolve()) or series.is_symlink()
                       or not series.is_file() or series.name != "index.md"):
            raise ValueError("Unsafe or missing series index")
        if series and folder in QUEUES.values():
            target = series.parent / source.name
        if target != source and (target.exists() or target.is_symlink() or target.parent.is_symlink()):
            raise ValueError("Recovery destination already exists or is unsafe")
        header, mark, body = source_text.partition("\n## ")
        header, n = re.subn(r"^Status: [^\r\n]+$", "Status: " + state, header, flags=re.M)
        if n != 1:
            raise ValueError("Expected one stored status")
        if signal and f"Integration Evidence: {signal}" not in header.splitlines():
            header = re.sub(r"^Integration Evidence: [^\n]*\n?", "", header, flags=re.M).rstrip()
            header += "\nIntegration Evidence: " + signal + "\n"
        text = header + mark + body
        if publication and state == "Ready":
            archived_title = "Coordinated in-parent plan" if "in_parent" in gate else "Published follow-ups"
            for title in FOLLOWUP_TITLES:
                text = text.replace(f"\n## {title}\n", f"\n## {archived_title}\n")
        if state != observed["state"]:
            # Old dispositions remain history. The status header owns the current state.
            text = text.replace("\n## Lifecycle Disposition\n", "\n## Previous lifecycle disposition\n")
        if note and note.startswith("## Recovery Plan\n"):
            text = re.sub(r"^## Recovery Plan\n.*?(?=^## |\Z)", "", text, flags=re.M | re.S)
        if note and not text.rstrip().endswith(note):
            text = text.rstrip() + "\n\n" + note + "\n"
        if observed["state"] == "Waiting" and state == "Ready" and proposal["work_item_update"] is None:
            handoff = readiness_record(repo, item, source_text)
            if handoff:
                text = readiness_text(source_text, handoff)
        if original == text.encode() and source == target:
            if git(repo, "status", "--porcelain", "--", item["path"]).stdout:
                raise ValueError("Work item has unpublished edits")
            if request.get("restore_worker_answer") is True or request.get("answered_assignment"):
                if (state != "Ready" or not request.get("answered_assignment")
                        or item.get("series") or item["causal_items"] or item["dependency_diagnostics"]
                        or snapshot["scheduling_issues"].get(item["item_id"])):
                    raise ValueError("Answer copying requires an eligible bound Ready item")
                # Copy only after the proposal also proves the primary record is unchanged.
                apply_worker_answer(repo, item, original, request["answered_assignment"])
            return {"state": state, "detail": "Confirmed existing " + state + " status.",
                    "confirmed_revision": observed["revision"]}
        if request.get("restore_worker_answer") is True or request.get("answered_assignment"):
            raise ValueError("Answer copying requires an unchanged primary decision record")
        changes = recovery_transaction.item_changes(repo, item, target, original, text,
                                                    allow_in_place=state == "User Action Required")
        recovery_transaction.publish(repo, item, primary, state, {**changes, **child_changes})
        return {"state": state, "detail": f"Published {state} for {item['item_id']}."}


def main():
    request = json.load(sys.stdin)
    print(json.dumps({request["action"]: run(Path.cwd(), request)}))
