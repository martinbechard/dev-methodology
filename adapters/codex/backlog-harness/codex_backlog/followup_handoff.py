"""Observe and publish only the child records named by a committed parent handoff."""
import hashlib
import json
import re
import subprocess
from functools import partial
from pathlib import Path

from .lifecycle_snapshot import _item_at_tip
from .provider import FOLLOWUP_TITLES, _provider_context, _sections
from .recovery_transaction import git, git_content

CHILD = re.compile(r"backlog/(defect|feature|analysis|investigation)-backlog/([a-z0-9][a-z0-9-]*)\.md")
SHA = re.compile(r"[a-f0-9]{40}")


def payload(text):
    matches = [body.strip() for heading, body in _sections(text, retain_examples=True) if heading in FOLLOWUP_TITLES]
    if not matches:
        return None
    match = re.fullmatch(r"```json\n(.+?)\n```", matches[0], re.S)
    if len(matches) != 1 or not match:
        raise ValueError("Ambiguous or malformed follow-up publication")
    value = json.loads(match[1])
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("Unsupported follow-up publication")
    return value


def observe(repo, item, items):
    """Read only committed records. An unsafe gate stays visible on its own parent."""
    run = partial(git, timeout=10)
    paths = {}
    try:
        original = git_content(repo, "HEAD", [item["path"]], run)[item["path"]]
        if not original or original != (repo / item["path"]).read_bytes() or run(repo, "status", "--porcelain", "--", item["path"]):
            raise ValueError("Parent handoff has unpublished changes")
        text = original.decode()
        gate = payload(text)
        _, question = _provider_context(text, "User Action Required")
        if question and not question["resolved"]:
            raise ValueError("Follow-up publication cannot clear a pending human decision")
        sections = [title for title, _ in _sections(text)]
        manifest = next((i for i, title in enumerate(sections) if title in FOLLOWUP_TITLES), None)
        if manifest is not None and any(title.lower().endswith("blocker") or title.lower() == "blocked evidence"
                                        for title in sections[manifest + 1:]):
            raise ValueError("A newer blocker supersedes the follow-up publication")
        if gate and set(gate) == {"version", "in_parent"}:
            plan = gate["in_parent"]
            if (not isinstance(plan, dict) or set(plan) != {"owner", "decision_id", "evidence"}
                    or not all(isinstance(v, str) and v.strip() for v in plan.values())
                    or plan["owner"].casefold() == "unowned"
                    or not re.fullmatch(r"[a-f0-9]{64}", plan["decision_id"])):
                raise ValueError("Invalid coordinated in-parent plan")
            decisions = [body for title, body in _sections(original.decode(), retain_examples=True)
                         if title.startswith("Recorded Human Decision") and
                         "Decision ID: " + plan["decision_id"] in body.splitlines()]
            location = Path(plan["evidence"])
            if (len(decisions) != 1 or location.is_absolute() or ".." in location.parts
                    or not git_content(repo, "HEAD", [str(location)], run)[str(location)]):
                raise ValueError("Coordinated alternative needs its recorded decision and plan evidence")
            # A person or agent must still verify the plan is within that decision's scope.
            return {"in_parent": plan}
        if not gate or set(gate) != {"version", "branch", "commit", "publish"}:
            raise ValueError("Invalid follow-up publication authority")
        branch, tip, entries = gate["branch"], gate["commit"], gate["publish"]
        if not isinstance(branch, str) or not isinstance(tip, str) or not SHA.fullmatch(tip):
            raise ValueError("Invalid handoff branch or commit")
        ref = "refs/heads/" + branch
        run(repo, "check-ref-format", ref)
        run(repo, "merge-base", "--is-ancestor", tip, ref)
        _item_at_tip(repo, tip, item["item_id"])
        if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
            raise ValueError("Expected named follow-up records")
        table = {r["item_id"]: r for r in items}
        seen_ids = set()
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", "path"}:
                raise ValueError("Invalid follow-up binding")
            key, path = entry["id"], entry["path"]
            match = CHILD.fullmatch(path) if isinstance(path, str) else None
            if not match or key != match[2] or key == item["item_id"] or key in seen_ids:
                raise ValueError("Follow-up ID and queue path must agree")
            seen_ids.add(key)
            source = git_content(repo, tip, [path], run)[path]
            header = source.decode().partition("\n## ")[0].splitlines() if source else []
            if not all(header.count(f) == 1 for f in ("Work Item ID: " + key, "Provider: file",
                         "Type: " + match[1].capitalize(), "Status: Ready", "Owner: Unowned")):
                raise ValueError("Source must be the named Ready and unowned file-provider record")
            digest = hashlib.sha256(source).hexdigest()
            state = {"id": key, "path": path, "source_sha256": digest, "status": "absent"}
            paths[path] = state
            child = table.get(key)
            if child is None:
                target = repo / path
                if target != target.resolve() or target.exists() or git_content(repo, "HEAD", [path], run)[path] is not None:
                    raise ValueError("Follow-up destination is occupied or unsafe")
                continue
            current = child["path"]
            data = git_content(repo, "HEAD", [current], run)[current]
            if not data or run(repo, "status", "--porcelain", "--", current):
                raise ValueError("Published follow-up has unconfirmed edits")
            # Git follows renames. The original publication must have introduced the exact source blob.
            if data != source:
                birth = run(repo, "log", "-1", "--follow", "--diff-filter=A", "--format=%H",
                            "HEAD", "--", current).decode().strip()
                if not SHA.fullmatch(birth) or git_content(repo, birth, [path], run)[path] != source:
                    raise ValueError("Existing follow-up has a conflicting origin: " + key)
            state["status"] = "published"
        return {"source": tip, "children": list(paths.values())}
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
        return {"conflict": str(exc)[:400]}


def publication_changes(repo, gate):
    changes = {}
    for child in gate["children"]:
        if child["status"] != "absent":
            continue
        path = child["path"]
        data = git_content(repo, gate["source"], [path], git)[path]
        if not data or hashlib.sha256(data).hexdigest() != child["source_sha256"]:
            raise ValueError("Source changed before follow-up publication")
        changes[path] = [None, data.decode()]
    return changes
