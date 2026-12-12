"""Read the human answer bound to a developer's saved question."""

import hashlib
import json
import os
import re
import subprocess

from .provider import _provider_context, _sections, material_revision, revision
from .recovery_transaction import git, git_content


def question_body(text, question):
    """Keep all terms, including examples in code fences, from the selected question."""
    heading = "## " + question["source_section"] + "\n"
    matches = [body.strip() for title, body in _sections(text, retain_examples=True)
               if title == question["source_section"] and
               _provider_context(heading + body, "User Action Required")[1] == question]
    if len(matches) != 1:
        raise ValueError("Cannot identify a unique committed question")
    return matches[0]


def question_scope(body, resolution):
    # Remove only the known resolution paragraph. Retain restrictions and examples
    # following it. A second copy (even in an example) makes the binding ambiguous.
    matches = list(re.finditer(r"^### Resolution[ \t]*\n\s*" + re.escape(resolution or "")
                               + r"(?=\s*(?:^### |\Z))", body, re.MULTILINE))
    if len(matches) != 1:
        return None
    match = matches[0]
    return (body[:match.start()].rstrip(), body[match.end():].strip())


def recorded_submission(text):
    records = [body for title, body in _sections(text, retain_examples=True)
               if title == "Recorded Human Decision" or title.startswith("Recorded Human Decision — ")]
    if not records:
        return None
    record = records[-1]
    submitted = re.search(r"^Complete Submission:\s*\n```json\n(.+?)\n```$", record, re.MULTILINE | re.DOTALL)
    result = re.search(r"^Recorded Result:\s*\n```json\n(.+?)\n```$", record, re.MULTILINE | re.DOTALL)
    if not submitted or not result:
        return None
    request, outcome = json.loads(submitted[1]), json.loads(result[1])
    if not isinstance(request, dict) or not isinstance(outcome, dict):
        return None
    payload = request.copy()
    identity = payload.pop("decision_id", None)
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    choice = payload.get("decision")
    if (hashlib.sha256(encoded).hexdigest() != identity or outcome.get("decision_id") != identity
            or outcome.get("item_id") != request.get("item_id") or outcome.get("persisted") is not True
            or outcome.get("status") not in ("applied", "already_applied") or outcome.get("state") != "Ready"
            or outcome.get("resolution") != "answered" or not isinstance(choice, dict)
            or choice.get("kind") != "answer" or not isinstance(choice.get("answer"), str)
            or not choice["answer"].strip() or not isinstance(request.get("observed"), dict)):
        return None
    return request


def linked_source(text, pending_body):
    """A rewrite retains the complete old question next to the version the user saw."""
    sections = _sections(text, retain_examples=True)
    for index in range(len(sections) - 1):
        title, fields = sections[index]
        if title != "Developer question source":
            continue
        source = re.fullmatch(r"Branch: (\S+)\nCommit: ([0-9a-f]{40})\nQuestion SHA256: ([0-9a-f]{64})",
                              fields.strip())
        if not source:
            continue
        title, body = sections[index + 1]
        if hashlib.sha256(body.strip().encode()).hexdigest() != source[3]:
            continue
        if title == "Previous wording of the scope decision" and index + 2 < len(sections):
            title, body = sections[index + 2]
        if title in {"User Action Required", "Current User Action Required"} and body.strip() == pending_body:
            yield source[1], source[2], source[3]


def restored_answer_note(decision_id):
    return (f"\n## Restored Recorded Answer\n\nRestored Decision: {decision_id}\n"
            "The prior technical timeout and recovery prompt remain in Git history.\n")


def verified_answer(repo, item, text, latest, answer_commit, *, source_commit=None,
                    typed=False, expected_state="Ready", verify_checkout=True,
                    observed_commit="HEAD"):
    """Verify primary and assigned Git records before returning the exact answer and scope."""
    if item["stored_state"] != expected_state or not re.fullmatch(r"[0-9a-f]{40}", answer_commit):
        return None
    if (not latest or latest.get("item_id") != item["item_id"] or latest.get("project") != str(repo)
            or latest.get("workspace") != str(repo)):
        return None
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", answer_commit, "HEAD"],
                      capture_output=True, check=False).returncode:
        return None
    path = item["path"]
    answered = git_content(repo, answer_commit, [path], git)[path]
    observed_content = git_content(repo, observed_commit, [path], git)[path]
    restored = text.removesuffix(restored_answer_note(latest["decision_id"]))
    if (not answered or observed_content != text.encode() or
            material_revision(answered.decode()) != material_revision(restored)):
        return None
    locator = latest["observed"].get("locator")
    if locator != f"backlog/user-action-required/{item['item_id']}.md":
        return None
    source = git_content(repo, source_commit or answer_commit + "^", [locator], git)[locator]
    if not source or revision(locator, source) != latest["observed"].get("revision"):
        return None
    observed = _provider_context(source.decode(), "User Action Required")[1]
    resolved = _provider_context(text, "User Action Required")[1]
    if (not observed or observed["resolved"] or not resolved or not resolved["resolved"]
            or resolved["question"] != observed["question"] or latest["observed"].get("question") != observed["question"]):
        return None
    terms = question_scope(question_body(source.decode(), observed), observed.get("resolution"))
    if terms is None or terms != question_scope(question_body(text, resolved), resolved.get("resolution")):
        return None
    bindings = list(linked_source(source.decode(), question_body(source.decode(), observed)))
    if len(bindings) != 1:
        return None
    branch, checkpoint, digest = bindings[0]
    ref = "refs/heads/" + branch
    if subprocess.run(["git", "-C", str(repo), "check-ref-format", ref], capture_output=True, check=False).returncode:
        return None
    worktrees = git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    checkouts = [os.fsdecode(row.split(b"\0", 1)[0].removeprefix(b"worktree ")) for row in worktrees
                 if b"branch " + ref.encode() in row.split(b"\0") and b"HEAD " + checkpoint.encode() in row.split(b"\0")]
    if verify_checkout and (len(checkouts) != 1 or git(checkouts[0], "status", "--porcelain", "--",
                                                     f":(glob)backlog/**/{item['item_id']}.md")):
        return None
    worker = git_content(repo, checkpoint, [locator], git)[locator]
    if not worker:
        return None
    worker_text = worker.decode()
    header = worker_text.partition("\n## ")[0].splitlines()
    question = _provider_context(worker_text, "User Action Required")[1]
    if (f"Work Item ID: {item['item_id']}" not in header or "Status: User Action Required" not in header
            or not question or question["resolved"]):
        return None
    body = question_body(worker_text, question)
    if hashlib.sha256(body.encode()).hexdigest() != digest:
        return None
    return {"branch": branch, "checkpoint": checkpoint, "decision_id": latest["decision_id"],
            "original_request": body, "answered_request": question_body(source.decode(), observed),
            **({"decision": latest["decision"]} if typed else {"answer": latest["decision"]["answer"]})}


READINESS = "Human Submission Readiness"


def readiness_text(text, record):
    """The only permitted delta for an already answered dependency wait."""
    from .human_submission import _section, _supersede_section

    header, mark, body = text.partition("\n## ")
    header, count = re.subn(r"^Status: Waiting$", "Status: Ready", header, flags=re.MULTILINE)
    if count != 1:
        raise ValueError("Readiness handoff requires Waiting")
    return _supersede_section(header + mark + body, "Lifecycle Disposition") + _section(READINESS, record)


def readiness_record(repo, item, text):
    """Bind a status-only provider promotion to its verified saved human choice."""
    from .delivery_acceptance import canonical_json_bytes
    from .human_submission import OUTCOME, PROTOCOL, _records
    from .provider import observe_submission_scope, submission_readiness

    binding = submission_assignment_answer(repo, item, text, waiting=True)
    if not binding:
        return None
    scope = observe_submission_scope(repo, [item["item_id"]], include_dependencies=True)
    if submission_readiness(scope, item["item_id"])["state"] != "Ready":
        raise ValueError("Prerequisites prevent this handoff")
    outcome = list(_records(text, OUTCOME))[-1]
    return {"protocol": PROTOCOL, "schema_version": 1, "decision_id": binding["decision_id"],
            "prior_locator": item["path"], "prior_revision": revision(item["path"], text.encode()),
            "outcome_sha256": hashlib.sha256(canonical_json_bytes(outcome)).hexdigest()}


def submission_assignment_answer(repo, item, text, *, waiting=False, verify_checkout=True):
    """Join the committed save and outcome without treating a receipt as consent."""
    # Imported here because the submission writer uses question_body above.
    from .delivery_acceptance import canonical_json_bytes
    from .human_submission import (
        OUTCOME,
        RECEIPT,
        _records,
        validate_proposal,
        validate_request,
    )

    receipts = list(_records(text, RECEIPT))
    outcomes = list(_records(text, OUTCOME))
    if not receipts or not outcomes:
        return None
    receipt, outcome = receipts[-1], outcomes[-1]
    request = receipt.get("request")
    validate_request(repo, request)
    if (outcome.get("request") != request or receipt.get("schema_version") != 1
            or outcome.get("schema_version") != 1
            or sum(entry.get("request") == request for entry in receipts) != 1
            or sum(entry.get("request") == request for entry in outcomes) != 1
            or request["decision"]["kind"] not in {"answer", "allow"}
            or outcome.get("resolution") != {"answer": "answered", "allow": "approved"}[request["decision"]["kind"]]
            or outcome.get("state") not in {"Ready", "Waiting"}):
        return None
    proposal = outcome.get("proposal")
    validate_proposal(request, proposal)
    if proposal["action"] != "resume":
        return None
    # Search the exact immutable JSON record, not the decision ID, which occurs
    # in both commits. This retains the original pre-save question revision.
    def introduced(record):
        return git(repo, "log", "-1", "--first-parent", "--format=%H",
                   "-S" + canonical_json_bytes(record).decode(), "--",
                   f":(glob)backlog/**/{item['item_id']}.md").decode().strip()

    saved, applied = introduced(receipt), introduced(outcome)
    if (not re.fullmatch(r"[0-9a-f]{40}", saved)
            or not re.fullmatch(r"[0-9a-f]{40}", applied)
            or subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", saved, applied],
                              capture_output=True, check=False).returncode):
        return None
    locator = request["observed"]["locator"]
    source = git_content(repo, saved + "^", [locator], git)[locator]
    saved_text = git_content(repo, saved, [locator], git)[locator]
    assessed_text = git_content(repo, applied + "^", [locator], git)[locator]
    if (not source or not saved_text or not assessed_text
            or receipt.get("source_length") != len(source)
            or receipt.get("source_sha256") != hashlib.sha256(source).hexdigest()
            or list(_records(saved_text.decode(), RECEIPT)).count(receipt) != 1
            or revision(locator, assessed_text) != proposal["revision"]):
        return None
    expected_state = "Waiting" if waiting else "Ready"
    if waiting and outcome["state"] != "Waiting":
        return None
    if not waiting and (item.get("causal_items") or item.get("dependency_diagnostics")):
        return None
    if outcome["state"] == "Waiting" and not waiting:
        records = [record for record in _records(text, READINESS)
                   if record.get("decision_id") == request["decision_id"]]
        if len(records) != 1:
            return None
        record = records[0]
        promoted = introduced(record)
        path = item["path"]
        if not re.fullmatch(r"[0-9a-f]{40}", promoted) or subprocess.run(
                ["git", "-C", str(repo), "merge-base", "--is-ancestor", applied, promoted + "^"],
                capture_output=True, check=False).returncode:
            return None
        before = git_content(repo, promoted + "^", [path], git)[path]
        after = git_content(repo, promoted, [path], git)[path]
        published = git_content(repo, applied, [path], git)[path]
        if (not before or not after or not published
                or material_revision(before.decode()) != material_revision(published.decode())
                or record != {"protocol": receipt["protocol"], "schema_version": 1,
                              "decision_id": request["decision_id"], "prior_locator": path,
                              "prior_revision": revision(path, before),
                              "outcome_sha256": hashlib.sha256(canonical_json_bytes(outcome)).hexdigest()}
                or readiness_text(before.decode(), record).encode() != after):
            return None
        applied = promoted
    return verified_answer(repo, item, text, request, applied, source_commit=saved + "^",
                           typed=True, expected_state=expected_state, verify_checkout=verify_checkout)


def saved_assignment_answer(repo, item, text, *, verify_checkout=True):
    """Only search history when a previously answered assignment needs reconciliation."""
    # The copy transaction checks its exact before/after records itself: after a
    # successful copy the assigned branch can no longer be at the old checkpoint.
    # Ordinary assignment selection must retain the default checkpoint check.
    try:
        if any(title in {"Human Submission Receipt", "Human Submission Outcome"}
               for title, _ in _sections(text, retain_examples=True)):
            return submission_assignment_answer(repo, item, text, verify_checkout=verify_checkout)
        latest = recorded_submission(text)
        if not latest:
            return None
        commit = git(repo, "log", "-1", "--first-parent", "--format=%H", "--find-renames",
                     "-SDecision ID: " + latest["decision_id"], "--",
                     f":(glob)backlog/**/{item['item_id']}.md").decode().strip()
        return verified_answer(repo, item, text, latest, commit, verify_checkout=verify_checkout)
    except (ValueError, subprocess.CalledProcessError):
        # Missing or conflicting historical evidence does not erase the live observation.
        return None
