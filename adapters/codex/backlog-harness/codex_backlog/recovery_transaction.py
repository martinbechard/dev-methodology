# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Modified with AI assistance.
# Responsibility: Finishes revision-checked Git backlog changes across process interruptions.
# Governing design: design/work-item-provider-and-completion-contracts.md

"""Finish one revision-checked Git backlog change across process interruptions."""
import base64
from functools import partial
import hashlib
import json
import os
import re
import subprocess
from tempfile import TemporaryDirectory
import uuid
from pathlib import Path


class DeliveryActionOutcomeUnknown(RuntimeError):
    """The provider cannot prove either publication or an exact rollback."""


def delivery_action_checkpoint(boundary):
    """Expose publication boundaries to focused process-death tests."""


def delivery_action_directory(repo):
    return directory(repo) / "delivery-actions"


def delivery_action_marker(repo, operation_id):
    name = hashlib.sha256(operation_id.encode()).hexdigest()
    return delivery_action_directory(repo) / (name + ".json")


def _encoded(data):
    return None if data is None else base64.b64encode(data).decode("ascii")


def _decoded(data):
    return None if data is None else base64.b64decode(data, validate=True)


def directory(repo):
    # Linked worktrees have a .git file; non-Git provider fixtures have no .git.
    git_dir = repo / ".git"
    if git_dir.is_file():
        git_dir = Path(git(repo, "rev-parse", "--absolute-git-dir").decode().strip())
    return git_dir / "backlog-harness-recovery"


def marker(repo, item_id):
    name = hashlib.sha256(item_id.encode()).hexdigest()
    return directory(repo) / (name + ".json")


def durable_replace(path, data, temporary):
    with temporary.open("xb") as stream:
        stream.write(data)
        stream.flush()
        if path.is_file():
            os.fchmod(stream.fileno(), path.stat().st_mode & 0o777)
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def series_link_change(repo, series, source, target, run):
    if (not series.resolve().is_relative_to((repo / "backlog").resolve()) or series.is_symlink()
            or not series.is_file() or series.name != "index.md"):
        raise ValueError("Unsafe or missing series index")
    original = series.read_bytes().decode()
    old_link = "(" + os.path.relpath(source, series.parent) + ")"
    new_link = "(" + os.path.relpath(target, series.parent) + ")"
    if old_link not in original and new_link not in original:
        raise ValueError("Cannot confirm the item's series link")
    updated = original.replace(old_link, new_link)
    path = str(series.relative_to(repo))
    if run(repo, "status", "--porcelain", "--", path):
        raise ValueError("Series index has unpublished edits")
    return {path: [original, updated]} if updated != original else {}


def publication_text(repo, item, original, *, timeout=None):
    """Keep damaged instructions at an immutable Git location before publishing a readable handoff."""
    if not item.get("text_error"):
        return original.decode()
    run = partial(git, timeout=timeout) if timeout is not None else git
    head = run(repo, "rev-parse", "HEAD").decode().strip()
    path = item["path"]
    if git_content(repo, head, [path], run)[path] != original:
        raise ValueError("Cannot preserve unpublished changes to the damaged instructions")
    header = re.split(rb"^## ", original, maxsplit=1, flags=re.M)[0].decode()
    return (header.rstrip() + "\n\n## Restore original instructions\n\n" + item["text_error"]
            + f" The complete original is saved at Git revision {head}:{path}. "
            "Restore its requirements, dependencies, decisions and restrictions before resuming the original task.\n")


def item_changes(repo, item, target, original, text, *, timeout=None, allow_in_place=False):
    source = repo / item["path"]
    run = partial(git, timeout=timeout) if timeout is not None else git
    links = {}
    if item.get("series") and target != source:
        try:
            links = series_link_change(repo, repo / item["series"], source, target, run)
        except (OSError, ValueError):
            if not allow_in_place:
                raise
            # The unchanged location keeps the existing index valid when it is repaired.
            target = source
    paths = list(dict.fromkeys([item["path"], str(target.relative_to(repo)), *links]))
    if run(repo, "status", "--porcelain", "--", *paths):
        raise ValueError("Work item has unpublished edits")
    from .ui_evidence import rebase_links
    text = rebase_links(text, item["path"], str(target.relative_to(repo)), item["item_id"])
    before = original.decode(errors="surrogateescape")
    changes = {item["path"]: [before, None]}
    destination = str(target.relative_to(repo))
    changes[destination] = [before if source == target else None, text]
    return {**changes, **links}


def publish(repo, item, branch, state, changes, *, deadline=None, assignment=None):
    journal = marker(repo, item["item_id"])
    journal.parent.mkdir(exist_ok=True)
    if journal.exists():
        raise ValueError("An earlier recovery update is still pending")
    transaction = {
        "id": uuid.uuid4().hex, "item": item["item_id"], "branch": branch,
        "source": item["path"], "series": item.get("series"), "state": state,
        "changes": changes,
    }
    if deadline is not None:
        transaction["deadline"] = deadline
    if assignment is not None:
        transaction["assignment"] = assignment
    # Only a fully written journal becomes discoverable. All worktree writes follow it.
    temporary = journal.with_suffix("." + transaction["id"] + ".tmp")
    durable_replace(journal, json.dumps(transaction).encode(), temporary)
    return finish(repo, item["item_id"])


def read_path(path):
    if path.is_symlink():
        raise ValueError(f"Recovery path is a symlink: {path.name}")
    return path.read_bytes() if path.exists() else None


def git(repo, *args, timeout=None, env=None, input=None):
    return subprocess.check_output(["git", "-C", str(repo), *args], timeout=timeout, env=env, input=input)


def git_content(repo, ref, paths, run):
    records = (run(repo, "ls-tree", "-z", ref, "--", *paths) if ref else
               run(repo, "ls-files", "--stage", "-z", "--", *paths))
    contents = dict.fromkeys(paths)
    for entry in records.split(b"\0"):
        if not entry:
            continue
        metadata, path = entry.split(b"\t", 1)
        mode, middle, last = metadata.split()
        if mode not in {b"100644", b"100755"} or (not ref and last != b"0"):
            raise ValueError("Recovery paths must be regular files without merge conflicts")
        contents[path.decode()] = run(repo, "cat-file", "blob", last if ref else middle)
    return contents


def _delivery_action_transaction(repo, request):
    journal = delivery_action_marker(repo, request["operation_id"])
    if not journal.exists():
        return journal, None
    try:
        transaction = json.loads(journal.read_bytes())
    except (OSError, ValueError, TypeError) as error:
        raise DeliveryActionOutcomeUnknown(
            "Pending delivery action marker is unreadable"
        ) from error
    if (not isinstance(transaction, dict)
            or transaction.get("schema_version") != 1
            or transaction.get("kind") != "delivery_action"
            or transaction.get("operation_id") != request["operation_id"]):
        raise DeliveryActionOutcomeUnknown(
            "Pending delivery action marker is invalid"
        )
    if transaction.get("request") != request:
        raise ValueError("Pending delivery action differs from the immutable request")
    return journal, transaction


def _delivery_action_changes(repo, transaction):
    changes = transaction.get("changes")
    if not isinstance(changes, list) or not changes:
        raise DeliveryActionOutcomeUnknown("Pending delivery action changes are unavailable")
    decoded = []
    for entry in changes:
        if not isinstance(entry, list) or len(entry) != 3 or not isinstance(entry[0], str):
            raise DeliveryActionOutcomeUnknown("Pending delivery action changes are invalid")
        name, old, new = entry
        path = repo / name
        if (Path(name).is_absolute() or ".." in Path(name).parts
                or not path.resolve().is_relative_to((repo / "backlog").resolve())
                or path.is_symlink()):
            raise DeliveryActionOutcomeUnknown("Pending delivery action path is unsafe")
        try:
            decoded.append((name, _decoded(old), _decoded(new)))
        except (TypeError, ValueError) as error:
            raise DeliveryActionOutcomeUnknown(
                "Pending delivery action bytes are invalid"
            ) from error
    if len({name for name, _, _ in decoded}) != len(decoded):
        raise DeliveryActionOutcomeUnknown("Pending delivery action paths are duplicated")
    return decoded


def _delivery_action_commit_matches(repo, transaction, changes, run):
    paths = [name for name, _, _ in changes]
    after = {name: new for name, _, new in changes}
    if git_content(repo, "HEAD", paths, run) != after:
        return False
    head = run(repo, "rev-parse", "HEAD").decode().strip()
    parent = run(repo, "rev-parse", f"{head}^").decode().strip()
    changed = set(run(repo, "diff", "--no-renames", "--name-only", parent, head)
                  .decode().splitlines())
    if parent != transaction.get("head") or changed != set(paths):
        return False
    observations = _action_observations(repo, transaction)
    return not observations or git_content(repo, parent, list(observations), run) == observations


def _action_observations(repo, transaction):
    """Decode the journal's exact read evidence, including written source records."""
    observations = transaction.get('observations', [])
    if not isinstance(observations, list):
        raise DeliveryActionOutcomeUnknown('Pending delivery action observations are invalid')
    decoded = {}
    for entry in observations:
        if (not isinstance(entry, list) or len(entry) != 2
                or not isinstance(entry[0], str) or not isinstance(entry[1], str)):
            raise DeliveryActionOutcomeUnknown('Pending delivery action observation is invalid')
        name, encoded = entry
        if name in decoded:
            raise DeliveryActionOutcomeUnknown('Pending delivery action observations are duplicated')
        path = repo / name
        if (Path(name).is_absolute() or '..' in Path(name).parts
                or not path.resolve().is_relative_to(repo / 'backlog') or path.is_symlink()):
            raise DeliveryActionOutcomeUnknown('Pending delivery action observation is unsafe')
        try:
            decoded[name] = _decoded(encoded)
        except ValueError as error:
            raise DeliveryActionOutcomeUnknown('Pending delivery action observation bytes are invalid') from error
    return decoded


def _check_action_observations(repo, transaction, changes):
    """Keep read-only series/source evidence valid through publication and recovery."""
    written = {name for name, _, _ in changes}
    for name, observed in _action_observations(repo, transaction).items():
        if name not in written and read_path(repo / name) != observed:
            # Rejection requires a verified rollback of every owned path. After
            # commit the original parent differs, so recovery retains unknown.
            raise ValueError('Observed delivery action record changed: ' + name)


def finish_delivery_action(repo, request):
    """Finish one exact operation marker without accepting foreign bytes."""
    journal, transaction = _delivery_action_transaction(repo, request)
    if transaction is None:
        return "none"
    run = git
    branch = run(repo, "branch", "--show-current").decode().strip()
    if branch != transaction.get("branch"):
        raise DeliveryActionOutcomeUnknown(
            "Pending delivery action belongs to a different branch"
        )
    changes = _delivery_action_changes(repo, transaction)
    paths = [name for name, _, _ in changes]
    before = {name: old for name, old, _ in changes}
    after = {name: new for name, _, new in changes}
    if _delivery_action_commit_matches(repo, transaction, changes, run):
        _check_action_observations(repo, transaction, changes)
        journal.unlink()
        return "committed"
    if run(repo, "rev-parse", "HEAD").decode().strip() != transaction.get("head"):
        raise DeliveryActionOutcomeUnknown(
            "Repository HEAD changed during delivery action recovery"
        )
    _check_action_observations(repo, transaction, changes)
    current = {name: read_path(repo / name) for name in paths}
    staged = git_content(repo, None, paths, run)
    for name in paths:
        if current[name] not in (before[name], after[name]) or staged[name] not in (
                before[name], after[name]):
            raise DeliveryActionOutcomeUnknown(
                f"Pending delivery action conflicts with an edit to {name}"
            )
    for name, _, new in changes:
        if current[name] == new:
            continue
        path = repo / name
        if new is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name("." + path.name + "." + transaction["id"] + ".tmp")
            temporary.unlink(missing_ok=True)
            durable_replace(path, new, temporary)
        delivery_action_checkpoint("replace:" + name)
    if staged != after:
        run(repo, "add", "--all", "--", *paths)
    delivery_action_checkpoint("index")
    if (git_content(repo, None, paths, run) != after
            or any(read_path(repo / name) != after[name] for name in paths)):
        raise DeliveryActionOutcomeUnknown(
            "Delivery action paths changed before commit"
        )
    _check_action_observations(repo, transaction, changes)
    run(repo, "commit", "--only", "-m", transaction["message"], "--", *paths)
    delivery_action_checkpoint("commit")
    if not _delivery_action_commit_matches(repo, transaction, changes, run):
        raise DeliveryActionOutcomeUnknown(
            "Committed delivery action could not be confirmed"
        )
    _check_action_observations(repo, transaction, changes)
    journal.unlink()
    return "committed"


def rollback_delivery_action(repo, request):
    """Restore exact pre-operation bytes only when every owned byte is known."""
    journal, transaction = _delivery_action_transaction(repo, request)
    if transaction is None:
        return True
    changes = _delivery_action_changes(repo, transaction)
    paths = [name for name, _, _ in changes]
    before = {name: old for name, old, _ in changes}
    after = {name: new for name, _, new in changes}
    if git(repo, "rev-parse", "HEAD").decode().strip() != transaction.get("head"):
        return False
    current = {name: read_path(repo / name) for name in paths}
    staged = git_content(repo, None, paths, git)
    if any(current[name] not in (before[name], after[name])
           or staged[name] not in (before[name], after[name]) for name in paths):
        return False
    git(repo, "reset", "--", *paths)
    for name, old, _ in changes:
        path = repo / name
        if old is None:
            if path.exists():
                path.unlink()
        elif read_path(path) != old:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name("." + path.name + "." + transaction["id"] + ".rollback.tmp")
            temporary.unlink(missing_ok=True)
            durable_replace(path, old, temporary)
    if (git_content(repo, "HEAD", paths, git) != before
            or git_content(repo, None, paths, git) != before
            or any(read_path(repo / name) != before[name] for name in paths)):
        return False
    journal.unlink()
    return True


def publish_delivery_action(repo, request, writes, message, *, observed_head=None, observations=None):
    """Journal and publish one exact multi-path delivery action."""
    journal, transaction = _delivery_action_transaction(repo, request)
    if transaction is None:
        pending = list(delivery_action_directory(repo).glob("*.json"))
        if pending:
            raise DeliveryActionOutcomeUnknown(
                "Another delivery action has an unresolved publication marker"
            )
        paths = list(writes)
        if not paths:
            raise ValueError("Delivery action requires at least one owned path")
        branch = git(repo, "branch", "--show-current").decode().strip()
        head = git(repo, "rev-parse", "HEAD").decode().strip()
        if observed_head is not None and head != observed_head:
            raise ValueError('Provider revision changed before submission publication')
        observations = observations or {}
        if observations and (git_content(repo, head, list(observations), git) != observations
                or any(read_path(repo / name) != data for name, data in observations.items())):
            raise ValueError('Observed submission records changed before publication')
        before = git_content(repo, head, paths, git)
        staged = git_content(repo, None, paths, git)
        current = {name: read_path(repo / name) for name in paths}
        if staged != before or current != before:
            raise ValueError("Delivery action path contains uncommitted work")
        transaction = {
            "schema_version": 1,
            "kind": "delivery_action",
            "id": uuid.uuid4().hex,
            "operation_id": request["operation_id"],
            "request": request,
            "branch": branch,
            "head": head,
            "message": message,
            "observations": [[name, _encoded(data)] for name, data in observations.items()],
            "changes": [
                [name, _encoded(before[name]), _encoded(writes[name])]
                for name in paths
            ],
        }
        journal.parent.mkdir(parents=True, exist_ok=True)
        temporary = journal.with_suffix("." + transaction["id"] + ".tmp")
        durable_replace(journal, json.dumps(transaction, ensure_ascii=False).encode(), temporary)
    return finish_delivery_action(repo, request)


def reconcile_delivery_action(repo, request):
    """Return a conclusive exact-marker outcome or preserve it as unknown."""
    journal, transaction = _delivery_action_transaction(repo, request)
    if transaction is None:
        if list(delivery_action_directory(repo).glob("*.json")):
            return "unknown"
        return "none"
    try:
        return finish_delivery_action(repo, request)
    except DeliveryActionOutcomeUnknown:
        return "unknown"
    except (OSError, ValueError, subprocess.SubprocessError):
        try:
            rolled_back = rollback_delivery_action(repo, request)
        except (OSError, ValueError, subprocess.SubprocessError):
            rolled_back = False
        return "rolled_back" if rolled_back else "unknown"


def _commit_assignment_recovery(repo, journal, branch, head, assignment, after, message, run):
    paths = list(after)
    # Build the commit from the observed tracker tip, without including other staged work.
    with TemporaryDirectory(dir=journal.parent) as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        run(repo, "read-tree", head, env=env)
        run(repo, "add", "--", *paths, env=env)
        tree = run(repo, "write-tree", env=env).strip()
    if git_content(repo, tree, paths, run) != after:
        raise ValueError("Recovery paths changed while building the commit")
    commit = run(repo, "commit-tree", tree, "-p", head, "-m", message).decode().strip()
    commands = (f"verify {assignment['ref']} {assignment['tip']}\n"
                f"update refs/heads/{branch} {commit} {head}\n")
    try:
        run(repo, "update-ref", "-m", message, "--stdin", input=commands.encode())
    except subprocess.CalledProcessError:
        # A branch may advance after we inspect its workspace or while we build the commit.
        try:
            tip = run(repo, "rev-parse", "--verify", "--quiet", assignment["ref"]).decode().strip()
        except subprocess.CalledProcessError as error:
            if error.returncode != 1:
                raise
            tip = None
        if tip == assignment["tip"]:
            raise
        return False
    return True


def _discard_assignment_recovery(repo, journal, transaction, before, after, run):
    paths = list(before)
    if git_content(repo, "HEAD", paths, run) != before:
        raise ValueError("Tracker changed while discarding a stale assignment recovery")
    staged = git_content(repo, None, paths, run)
    staged_edits = [name for name in paths if staged[name] == after[name] != before[name]]
    if staged_edits:
        run(repo, "restore", "--source=HEAD", "--staged", "--", *staged_edits)
    for name in paths:
        path = repo / name
        if read_path(path) != after[name] or after[name] == before[name]:
            continue
        if before[name] is None:
            path.unlink()
        else:
            temporary = path.with_name("." + path.name + "." + transaction["id"] + ".tmp")
            temporary.unlink(missing_ok=True)
            durable_replace(path, before[name], temporary)
    journal.unlink()


def finish(repo, item_id):
    """Caller holds the repository's recovery write lock. Never replace foreign edits."""
    journal = marker(repo, item_id)
    if not journal.exists():
        return None
    transaction = json.loads(journal.read_bytes())
    phase = transaction.get("deadline")
    run = partial(git, timeout=15) if phase else git
    if transaction["item"] != item_id or run(repo, "branch", "--show-current").decode().strip() != transaction["branch"]:
        raise ValueError("Pending recovery belongs to a different item or branch")
    changes = transaction["changes"]
    paths = list(changes)
    before, after, current = {}, {}, {}
    for name, (old, new) in changes.items():
        path = repo / name
        if Path(name).is_absolute() or not path.resolve().is_relative_to((repo / "backlog").resolve()) or path != path.resolve():
            raise ValueError("Unsafe pending recovery path")
        before[name] = old.encode(errors="surrogateescape") if old is not None else None
        after[name] = new.encode() if new is not None else None
        current[name] = read_path(path)
    head = run(repo, "rev-parse", "HEAD").decode().strip()
    committed = git_content(repo, head, paths, run)
    if committed == after:
        # The commit already landed. Later worktree edits belong to their author.
        journal.unlink()
        return transaction["state"]
    staged = git_content(repo, None, paths, run)
    if committed != before:
        if committed == current == staged:
            journal.unlink()  # A newer, fully published disposition wins.
            return None
        raise ValueError("Committed recovery paths changed and have unresolved local edits")
    for name in paths:
        if current[name] not in (before[name], after[name]) or staged[name] not in (before[name], after[name]):
            raise ValueError(f"Pending recovery conflicts with an edit to {name}")
    assignment = transaction.get("assignment")
    if assignment:
        from .lifecycle_snapshot import assignment as read_assignment

        source = transaction["source"]
        header = before[source].decode().partition("\n## ")[0]
        facts = read_assignment(repo, {"path": source, "item_id": item_id, "dispatch_header": header})
        if any(facts.get(key) != assignment[key] for key in ("ref", "tip", "workspace", "workspace_count")):
            _discard_assignment_recovery(repo, journal, transaction, before, after, run)
            return None
        if facts.get("unpublished"):
            raise ValueError("The assigned item has unpublished changes")
    for name in paths:
        if current[name] == after[name]:
            continue
        path = repo / name
        if after[name] is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name("." + path.name + "." + transaction["id"] + ".tmp")
            temporary.unlink(missing_ok=True)
            durable_replace(path, after[name], temporary)
    unstaged = [name for name in paths if staged[name] != after[name]]
    if unstaged:
        run(repo, "add", "--", *unstaged)
    if git_content(repo, None, paths, run) != after or any(read_path(repo / name) != after[name] for name in paths):
        raise ValueError("Recovery paths changed before commit")
    message = f"Block {item_id} after {phase} timed out" if phase else f"Recover {item_id} to {transaction['state']}"
    try:
        if assignment:
            if not _commit_assignment_recovery(repo, journal, transaction["branch"], head, assignment, after, message, run):
                _discard_assignment_recovery(repo, journal, transaction, before, after, run)
                return None
        else:
            run(repo, "commit", "--only", "-m", message, "--", *paths)
    except subprocess.CalledProcessError:
        # On a definite rejection the watchdog keeps its timer. Remove only the
        # exact unpublished edits it made so an author can still finish the item.
        if (phase and git_content(repo, "HEAD", paths, run) == before and git_content(repo, None, paths, run) == after
                and all(read_path(repo / name) == after[name] for name in paths)):
            run(repo, "restore", "--source=HEAD", "--staged", "--worktree", "--", *paths)
            journal.unlink()
        raise
    if git_content(repo, "HEAD", paths, run) != after:
        raise ValueError("Committed recovery update could not be confirmed")
    journal.unlink()
    return transaction["state"]


def pending_events(repo, roots, epic, outside, excluded):
    events, affected = [], set()
    for journal in directory(repo).glob("*.json"):
        try:
            transaction = json.loads(journal.read_bytes())
        except FileNotFoundError:
            continue  # The writer completed between discovery and read.
        affected.add(transaction["item"])
        source = repo / transaction["source"]
        series = repo / transaction["series"] if transaction["series"] else source
        if not any(source.is_relative_to(root) for root in roots):
            continue
        if epic and (source.is_relative_to(epic) or series.is_relative_to(epic)) == outside:
            continue
        item = transaction["item"]
        if item not in excluded:
            events.append(["unblock", item, "Finish recovery transaction " + transaction["id"]])
    return events, affected
