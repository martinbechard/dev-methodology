"""Bind a lifecycle decision to the published record and its actual assignment."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from .provider import _provider_context, _sections


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          check=check, timeout=10)


def _item_at_tip(repo, tip, item_id, path=None):
    """Resolve one branch-tip file whose header owns the requested item identity."""
    if path is not None:
        candidates = [Path(path)]
    else:
        tree = git(repo, "ls-tree", "-r", "--name-only", "-z", tip, "--", "backlog")
        candidates = [Path(os.fsdecode(value)) for value in tree.stdout.split(b"\0") if value
                      and Path(os.fsdecode(value)).name == item_id + ".md"]
    matches = []
    for candidate in candidates:
        if (not candidate.parts or candidate.parts[0] != "backlog" or ".." in candidate.parts
                or candidate.name != item_id + ".md"):
            continue
        record = git(repo, "show", f"{tip}:{candidate}", check=False)
        if (record.returncode == 0 and f"Work Item ID: {item_id}".encode()
                in record.stdout.partition(b"\n## ")[0].splitlines()):
            matches.append((candidate, record.stdout))
    if len(matches) != 1:
        raise ValueError("Checkpoint branch must contain one matching work-item file")
    return matches[0]


def _moved_checkpoint(repo, tip, item_id, old_path):
    """Bind a recovery checkpoint only across a proved move on the assigned branch."""
    old = Path(old_path)
    if (old.parts[:1] != ("backlog",) or ".." in old.parts
            or old.name != item_id + ".md"
            or git(repo, "cat-file", "-e", f"{tip}:{old}", check=False).returncode == 0):
        raise ValueError("Invalid checkpoint path")
    new, record = _item_at_tip(repo, tip, item_id)
    added = git(repo, "--literal-pathspecs", "log", "-1", "--format=%H", "--no-renames",
                "--diff-filter=A", tip, "--", str(new)).stdout.decode().strip()
    if added:
        changes = git(repo, "--literal-pathspecs", "diff-tree", "-r", "-M", "--no-commit-id",
                      "--name-status", "-z", added, "--", str(old), str(new)).stdout
        fields = changes.split(b"\0")
        if (len(fields) == 4 and re.fullmatch(rb"R\d+", fields[0])
                and fields[1:] == [os.fsencode(old), os.fsencode(new), b""]):
            _item_at_tip(repo, added + "^", item_id, old)
            _item_at_tip(repo, added, item_id, new)
            return new, record
    raise ValueError("Checkpoint relocation is unverified")


def assignment(repo, item):
    fields = item["dispatch_header"].splitlines()

    def field(name):
        matches = [line for line in fields if line.startswith(name + ":")]
        if len(matches) > 1:
            raise ValueError("Ambiguous assignment field: " + name)
        if not matches:
            return ""
        prefix = name + ": "
        value = matches[0][len(prefix):] if matches[0].startswith(prefix) else ""
        if not value or value != value.strip():
            raise ValueError("Invalid assignment field: " + name)
        return value

    branch, path = field("Checkpoint Branch"), field("Checkpoint Path")
    if bool(branch) != bool(path):
        raise ValueError("Incomplete checkpoint locator")
    signal = field("Integration Evidence")
    canonical = re.fullmatch(r"refs/heads/(\S+) ([0-9a-f]{40})", signal)
    bare = re.fullmatch(r"[0-9a-f]{40}", signal)
    if signal and not (canonical or bare):
        raise ValueError("Invalid integration evidence")
    if not branch and not canonical:
        if signal:
            raise ValueError("Integration evidence needs a checkpoint locator")
        return {}
    if canonical and branch and canonical[1] != branch:
        raise ValueError("Conflicting assignment branches")
    explicit_checkpoint = bool(branch)
    branch = branch or canonical[1]
    ref = "refs/heads/" + branch
    if git(repo, "check-ref-format", ref, check=False).returncode:
        raise ValueError("Invalid checkpoint locator")
    tip = git(repo, "rev-parse", "--verify", ref, check=False)
    if tip.returncode:
        return {"ref": ref, "path": str(Path(path or item["path"])), "evidence": signal,
                "explicit_checkpoint": explicit_checkpoint, "missing": True}
    tip = tip.stdout.decode().strip()
    try:
        path, record = _item_at_tip(repo, tip, item["item_id"], path or None)
    except ValueError:
        if not path or signal:
            raise
        path, record = _moved_checkpoint(repo, tip, item["item_id"], path)
    bound = True
    facts = {"ref": ref, "tip": tip, "path": str(path), "bound": bound,
             "evidence": signal, "explicit_checkpoint": explicit_checkpoint,
             "canonical_evidence": canonical is not None}
    if bound:
        checkpoint_text = record.decode()
        status = re.search(r"^Status: (.+)$", checkpoint_text.partition("\n## ")[0], re.M)
        if status:
            facts["state"] = status[1]
            _, decision = _provider_context(checkpoint_text, status[1])
            if decision:
                facts["question"] = decision["question"]
    candidate = bare[0] if bare else canonical[2] if canonical else None
    if candidate:
        facts["candidate"] = candidate
        for key, dest in (("on_branch", tip), ("integrated", "HEAD")):
            rc = git(repo, "merge-base", "--is-ancestor", candidate, dest, check=False).returncode
            facts[key] = (rc == 0) if rc in (0, 1) else None
    workspaces = []
    for row in git(repo, "worktree", "list", "--porcelain", "-z").stdout.split(b"\0\0"):
        lines = row.split(b"\0")
        if b"branch " + ref.encode() in lines:
            workspace = Path(os.fsdecode(lines[0].removeprefix(b"worktree ")))
            workspaces.append(workspace)
    facts["workspace_count"] = len(workspaces)
    if len(workspaces) == 1:
        workspace = workspaces[0]
        facts["workspace"] = str(workspace.resolve())
        if not workspace.is_dir():
            facts["workspace_count"] = 0
            return facts
        # Include staged and working copies separately, including deletion and conflicts.
        index = git(workspace, "ls-files", "--stage", "--", str(path)).stdout
        facts["index"] = hashlib.sha256(index).hexdigest()
        working = workspace / path
        if working.is_symlink() or not working.resolve().is_relative_to(workspace.resolve()):
            raise ValueError("Unsafe assignment record")
        current = working.read_bytes() if working.is_file() else None
        facts["working"] = hashlib.sha256(current).hexdigest() if current is not None else None
        facts["unpublished"] = bool(git(workspace, "status", "--porcelain", "--", str(path)).stdout)
    return facts


def verified_assignment(repo, item):
    """Return one explicit registered checkpoint, or omit an unsafe or ambiguous locator."""
    try:
        facts = assignment(repo, item)
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
        return None
    if (not facts.get("explicit_checkpoint") or not facts.get("bound")
            or not re.fullmatch(r"[0-9a-f]{40}", facts.get("tip", ""))
            or facts.get("workspace_count") != 1 or not facts.get("workspace")):
        return None
    return {"branch": facts["ref"].removeprefix("refs/heads/"), "path": facts["path"],
            "commit": facts["tip"], "worktree": facts["workspace"],
            "unpublished": bool(facts.get("unpublished"))}


def merge_authority(repo, item):
    """Validate one clean committed handoff without treating working bytes as authority."""
    if git(repo, "status", "--porcelain", "--", item["path"]).stdout:
        return None
    source = git(repo, "show", "HEAD:" + item["path"], check=False)
    if source.returncode:
        return None
    text = source.stdout.decode()
    header = text.partition("\n## ")[0]
    if f"Work Item ID: {item['item_id']}" not in header.splitlines():
        return None
    committed = {**item, "dispatch_header": header}
    facts = assignment(repo, committed)
    if (not (facts.get("explicit_checkpoint") or facts.get("canonical_evidence"))
            or not facts.get("evidence")
            or not facts.get("candidate") or not facts.get("bound")
            or facts.get("on_branch") is not True or facts.get("unpublished") is True):
        return None
    return facts["evidence"]


def answered_checkpoint(repo, item, facts):
    """Recognize a primary decision for the same question and exact branch candidate."""
    if not facts.get("question") or not facts.get("on_branch"):
        return False
    for title, body in _sections((repo / item["path"]).read_text(), retain_examples=True):
        if title != "Human Decision Record":
            continue
        match = re.fullmatch(r"```json\n(.*?)\n```", body.strip(), re.S)
        if not match:
            continue
        entry = json.loads(match[1])
        submission = entry.get("submission", {})
        observed = submission.get("observed", {})
        result = entry.get("result", {})
        if (submission.get("item_id") == item["item_id"] and result.get("persisted") is True
                and result.get("status") in {"applied", "already_applied"}
                and submission.get("decision_id") == entry.get("decision_id")
                and observed.get("candidate") == facts["candidate"]
                and observed.get("question") == facts["question"]):
            return True
    return False


def observe(repo, item, issue, evidence):
    try:
        facts = assignment(repo, item)
        assignment_error = None
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as exc:
        facts = {"invalid": str(exc)}
        assignment_error = str(exc)
    published_status = git(repo, "status", "--porcelain", "--", item["path"]).stdout
    clean = not published_status
    state = item["stored_state"]
    question = item["user_action"]
    snapshot = {"revision": item["dispatch_revision"], "trigger": evidence, "state": state, "assignment": facts,
                "owner": item["owner"], "issue": issue, "clean": clean,
                "dependencies": item["dependencies"], "unfinished": item["causal_items"],
                "diagnostics": item["dependency_diagnostics"], "question": question}
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    detail = None
    if item.get("text_error"):
        detail = "Restore the damaged work item before reconciliation."
    elif not clean:
        detail = "The published item has local edits. Its owner must publish or resolve them first."
    elif facts.get("unpublished"):
        detail = (f"Preserve the assigned workspace {facts['workspace']} at {facts['tip']}. "
                  "Its item handoff has unpublished changes. The assignment owner must verify "
                  "and commit the handoff before review or integration.")
    elif assignment_error or (facts and (not facts.get("bound")
                                         or ("candidate" in facts and facts["on_branch"] is not True))):
        detail = "The recorded assignment does not verify. Restore its item and candidate binding."
    elif state == "User Action Required" and question and not question["resolved"] and (
            not facts or (facts.get("candidate") and facts.get("on_branch") is True
                          and answered_checkpoint(repo, item, facts))):
        detail = "Await the current decision: " + question["question"]
    elif state == "Waiting" and item["causal_items"] and not issue:
        detail = "Waiting for " + ", ".join(item["causal_items"])
    return {"fingerprint": digest, "facts": snapshot, "detail": detail}
