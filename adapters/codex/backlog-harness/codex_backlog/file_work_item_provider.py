"""Shared file Work Item Provider; all source acquisition stays behind this boundary."""

from . import followup_handoff, lifecycle_snapshot
from .development_results import development_results, integration_finished
from .notifications import report_failure
from .recovery_transaction import pending_events
import hashlib
import json
import subprocess
import os
import re
from pathlib import Path
from .provider import ACTIVE, ARCHIVES, inventory, material_revision, _provider_context

def scan_error(error: OSError) -> None:
    """Do not let glob's suppressed traversal errors masquerade as an empty queue."""
    raise error


def assigned_checkpoint(repository, item_id, header):
    """Observe only the explicitly retained assignment and its committed work-item file."""
    branch = re.search(r"^Checkpoint Branch: (.+)$", header, re.M)
    path = re.search(r"^Checkpoint Path: (.+)$", header, re.M)
    if not branch and not path:
        return None
    if not branch or not path:
        raise ValueError(f"Incomplete checkpoint locator for {item_id}")
    relative = Path(path[1])
    if (not relative.parts or relative.parts[0] != "backlog" or ".." in relative.parts
            or relative.name != f"{item_id}.md"):
        raise ValueError(f"Invalid checkpoint path for {item_id}")
    ref = "refs/heads/" + branch[1]
    if subprocess.run(["git", "check-ref-format", ref], cwd=repository).returncode:
        raise ValueError(f"Invalid checkpoint branch for {item_id}")
    result = subprocess.run(["git", "show", f"{ref}:{relative}"], cwd=repository,
                            capture_output=True, text=True, timeout=10)
    if result.returncode:
        return None  # A moved or removed assignment is never evidence for a model write.
    source = result.stdout
    if f"Work Item ID: {item_id}" not in source.split("\n## ", 1)[0].splitlines():
        raise ValueError(f"Checkpoint identity differs for {item_id}")
    digest = material_revision(source)
    return f"{ref}:{relative} {digest}"


def blocker_event(item, states):
    signal = re.search(r"^Recovery Evidence:[ \t]*(\S[^\n]*)$", item["dispatch_header"], re.M)
    if signal:
        evidence = signal[1].strip()
    else:
        blocker = item.get("provider_blocker") or {}
        facts = [blocker.get(name) for name in ("reason", "owner", "unblock_trigger", "recovery_item_id")]
        facts.append(states.get(blocker.get("recovery_item_id")))
        evidence = hashlib.sha256(json.dumps(facts).encode()).hexdigest()
    return ["unblock", item["item_id"], evidence]


def count_eligible(repository: Path, request: object, *, blocked: bool = False, dispatch: bool = False, state_dir=None):
    """Count the requested lifecycle scope using the shared provider inventory."""
    watches = {}
    if dispatch and isinstance(request, dict) and "reconciliation_watches" in request:
        request = request.copy()
        watches = request.pop("reconciliation_watches")
    if not isinstance(request, dict) or set(request) != {"epic", "outside", "excluded", "paths", "layout"}:
        raise ValueError("Request must contain exactly epic, outside, excluded, paths and layout")
    if request["layout"] != "status-field":
        raise ValueError("The dashboard file provider supports only the status-field layout")
    if type(request["outside"]) is not bool:
        raise ValueError("outside must be a boolean")
    for key in ("excluded", "paths"):
        value = request[key]
        if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
            raise ValueError(f"{key} must be a list of nonempty strings")
    if not request["paths"]:
        raise ValueError("paths must contain at least one active queue directory")
    repository = repository.resolve(strict=True)
    active_roots = [repository / "backlog" / name for name in ACTIVE]
    paths = []
    for value in request["paths"]:
        path = (repository / value).resolve(strict=True)
        if not path.is_dir() or not any(path.is_relative_to(root) for root in active_roots):
            raise ValueError(f"Not a supported active queue directory: {value}")
        paths.append(path)
    epic = request["epic"]
    if epic is not None:
        if not isinstance(epic, str) or not epic.strip():
            raise ValueError("epic must be a project-relative or absolute directory, or null")
        epic = (repository / epic).resolve(strict=True)
        if not epic.is_dir() or not epic.is_relative_to(repository):
            raise ValueError("epic must be a directory within the project")
    # Inventory resolves dependencies across all queues, including archives.
    # Validate their readability without interpreting any work-item contents.
    for folder in (*ACTIVE, *ARCHIVES):
        root = repository / "backlog" / folder
        if root.exists():
            for _ in os.walk(root, onerror=scan_error):
                pass
    excluded = set(request["excluded"])
    pending, affected = (pending_events(repository, paths, epic, request["outside"], excluded)
                         if dispatch else ([], set()))
    snapshot = inventory(repository, scheduling_only=True)
    errors = snapshot["global_errors"] if dispatch else snapshot["errors"]
    if errors:
        if pending:
            return pending  # A partially moved item can make the full inventory unreadable.
        raise ValueError("Provider observation failed: " + "; ".join(errors))
    if affected:
        # During a move the source can be absent or the destination visible before
        # commit. Neither observation changes the eligibility of dependent items.
        while True:
            dependents = {item["item_id"] for item in snapshot["items"]
                          if affected.intersection(item["dependencies"])} - affected
            if not dependents:
                break
            affected.update(dependents)
        excluded.update(affected)
    events = list(pending)
    count = 0
    selection_items = []
    results = development_results(state_dir, None, repository, snapshot["items"]) if state_dir and not blocked else {}
    states = {item["item_id"]: item["stored_state"] for item in snapshot["items"]}
    if epic is not None:
        members = [item for item in snapshot["items"]
                   if (repository / item["path"]).is_relative_to(epic)
                   or (item.get("series") and (repository / item["series"]).is_relative_to(epic))]
        member_ids = {item["item_id"] for item in members}
    if dispatch and epic and not request["outside"]:
        if not pending and not affected.intersection(member_ids) and all(item["delivery_satisfied"] for item in members):
            evidence = hashlib.sha256(repr(sorted(item["item_id"] for item in members)).encode()).hexdigest()
            events.append(["epic_check", str(epic), evidence])
    for item in snapshot["items"]:
        path = repository / item["path"]
        matches = item["effective_state"] == "Blocked" if blocked else item["eligible"]
        if (not dispatch and not matches) or item["item_id"] in excluded:
            continue
        if not any(path.is_relative_to(root) for root in paths):
            continue
        if epic is not None and (item["item_id"] in member_ids) == request["outside"]:
            continue
        key = item["item_id"]
        issue = snapshot["scheduling_issues"].get(key)
        if dispatch:
            if not item["active"]:
                continue
            if issue:
                # The prerequisite owns a propagated validation error. Its dependents
                # become eligible for their own next step when the observer rereads them.
                if (item["stored_state"] == "Blocked" or
                        (item["item_id"] not in snapshot.get("inherited_scheduling_issues", ())
                         and item["stored_state"] not in {"Holding", "User Action Required"})):
                    action = "unblock" if item["stored_state"] in {"Blocked", "Ready", "Waiting"} else "reconcile"
                    events.append([action, item["item_id"], issue + " (item version " + item["dispatch_revision"] + ")"])
                continue
        merge_evidence = None
        if dispatch and item["stored_state"] in {"Running", "Awaiting Review"}:
            try:
                merge_evidence = lifecycle_snapshot.merge_authority(repository, item)
            except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
                # Integration evidence is item-local. Another valid item remains dispatchable.
                merge_evidence = None
        if dispatch and item.get("followup_publication") and item["stored_state"] in {"Blocked", "Waiting"}:
            gate = followup_handoff.observe(repository, item, snapshot["items"])
            evidence = hashlib.sha256(json.dumps([item["revision"], gate], sort_keys=True).encode()).hexdigest()
            events.append(["reconcile", key, "followup-publication:" + evidence])
            continue
        watch = watches.get(key)
        if (watch and watch.get("evidence", "").startswith("followup-publication:")
                and watch.get("outcome") and not watch["hold"] and not item.get("followup_publication")):
            watch = None  # Publication is complete. Ordinary scheduling handles later changes.
        if watch and item["active"]:
            observation = lifecycle_snapshot.observe(repository, item, issue, watch["evidence"])
            pending_answer = watch.get("confirmation") and watch.get("proposal") and not watch.get("outcome")
            if pending_answer or watch["fingerprint"] != observation["fingerprint"]:
                events.append(["reconcile", key, "snapshot:" + watch["generation"] + ":" + observation["fingerprint"]])
                continue
            if watch.get("hold"):
                if dispatch and item["stored_state"] == "Blocked":
                    events.append(blocker_event(item, states))
                elif dispatch and item["eligible"] and observation["facts"]["clean"]:
                    assignment = observation["facts"]["assignment"]
                    question = item["user_action"]
                    # The hold protects integration, not the developer's first-step repair.
                    # Offer normal admission so the harness still checks ownership and decisions.
                    if (assignment.get("explicit_checkpoint") and assignment.get("bound")
                            and assignment.get("workspace_count") == 1
                            and assignment.get("unpublished")
                            and ("candidate" not in assignment or assignment.get("on_branch") is True)
                            and (not question or question["resolved"])):
                        events.append(["ready", key, item["dispatch_revision"]])
                elif merge_evidence and not observation["detail"]:
                    events.append(["merge", key, merge_evidence])
                continue
        if item["eligible"] and key in results and integration_finished(results[key], item) is not None:
            selection_items.append(key)
            continue
        if dispatch:
            header = item["dispatch_header"]
            if item["eligible"]:
                events.append(["ready", item["item_id"], item["dispatch_revision"]])
            if (item["stored_state"] in {"Blocked", "User Action Required", "Running", "Stalled"}
                    and not merge_evidence):
                try:
                    checkpoint = assigned_checkpoint(repository, item["item_id"], header)
                except ValueError as exc:
                    # A directly blocked item has its own recovery below. Other assigned
                    # items need reconciliation of the named checkpoint before resumption.
                    checkpoint = (None if item["stored_state"] == "Blocked" else
                                  f"{exc} (item version {item['dispatch_revision']})")
                if checkpoint:
                    events.append(["reconcile", item["item_id"], checkpoint])
            dependencies = item["dependencies"]
            if (item["stored_state"] == "Waiting" and dependencies
                    and not item["causal_items"] and not item["dependency_blockers"]):
                events.append(["reconcile", item["item_id"], "delivered:" + ",".join(sorted(dependencies))])
            if item["stored_state"] == "Blocked":
                events.append(blocker_event(item, states))
            if merge_evidence:
                events.append(["merge", item["item_id"], merge_evidence])
        else:
            count += 1
            if blocked and state_dir:
                version = item["dispatch_revision"]
                selection_items.append({"id": key, "title": item["title"],
                                        "revision": f"{issue} (item version {version})" if issue else version})
    if dispatch:
        priority = {"ready": 0, "reconcile": 1, "merge": 2, "unblock": 3, "epic_check": 4}
        return sorted(events, key=lambda row: priority[row[0]])
    return (count, selection_items) if state_dir else count



class FileWorkItemProvider:
    kind = "file"
    capabilities = frozenset({"inventory", "ready_count", "blocked_count", "history", "source_evidence", "screenshots",
                              "artifacts", "decisions", "delivery_actions", "worker_questions", "record_activity"})

    def __init__(self, repository):
        self.repository = Path(repository).resolve()

    def inventory(self):
        return inventory(self.repository)

    def ready_count(self, request):
        return count_eligible(self.repository, request)

    def blocked_count(self, request):
        return count_eligible(self.repository, request, blocked=True)

    def dispatch_events(self, request):
        return count_eligible(self.repository, request, dispatch=True)

    def history(self, issues):
        from .file_provider_history import _history
        return _history(self.repository, issues)

    def source_evidence(self, item, items, observed_at):
        from .file_provider_evidence import project_source
        result = project_source(self.repository, item, items, observed_at)
        from .ui_evidence import gallery
        bundle = gallery(self.repository, item)
        if bundle['state'] != 'not_required':
            result['screenshots'] = {key: bundle[key] for key in ('state', 'reason') if key in bundle}
            result['screenshots']['count'] = len(bundle['images'])
        return result

    def screenshot_gallery(self, item_id):
        from .ui_evidence import gallery
        item = next((row for row in self.inventory()['items'] if row['item_id'] == item_id), None)
        return gallery(self.repository, item) if item else None

    def screenshot_image(self, item_id, index):
        from .ui_evidence import MAX_IMAGE, digest, read_file
        bundle = self.screenshot_gallery(item_id)
        if not bundle or bundle['state'] != 'available' or not 0 <= index < len(bundle['images']):
            return None
        image = bundle['images'][index]
        data = read_file(self.repository, image['repository_path'], MAX_IMAGE)
        if digest(data) != image['sha256']:
            raise ValueError('Screenshot changed during the request')
        return data

    def artifact_detail(self, snapshot, reference, item_id, public):
        from .file_provider_evidence import artifact_detail
        return artifact_detail(snapshot, reference, item_id, self.repository, public)

    def issue_sources(self, item):
        path = item.get("path")
        return {path, str(self.repository / path)} if path else set()

    def decision_target(self, item):
        question = (item.get("user_action") or {}).get("question")
        if item.get("stored_state") == "Blocked":
            question = (item.get("provider_blocker") or {}).get("reason") or item.get("preventing_cause") or "No blocker reason recorded"
        elif item.get("stored_state") != "User Action Required" or not question:
            return None
        locator = item.get("path")
        if not isinstance(locator, str) or Path(locator).is_absolute() or ".." in Path(locator).parts:
            return None
        candidate = re.search(r"\bcandidate\s+`?([a-f0-9]{40})\b", question, re.I)
        return {"project": str(self.repository), "item_id": item["item_id"],
                "workspace": str(self.repository), "observed": {
                    "locator": locator, "revision": item["revision"], "question": question,
                    "candidate": candidate[1] if candidate else None}}

    def decision_context_item(self, target):
        """Read only the bound question; unrelated backlog inventory is not admission."""
        from .provider import ACTIVE, _parse_record, _read_record_text
        relative = target['observed']['locator']
        parts = Path(relative).parts
        path = self.repository / relative
        if (len(parts) < 3 or parts[0] != 'backlog' or parts[1] not in ACTIVE
                or Path(relative).is_absolute() or '..' in parts or path.is_symlink()
                or not path.resolve().is_relative_to(self.repository)
                or path.stat().st_size > 1_000_000):
            raise ValueError('Unsafe or oversized context source')
        content = path.read_bytes()
        text, text_error = _read_record_text(content, relative)
        errors = []
        item = _parse_record(self.repository, path, parts[1], content, path.stat().st_mtime,
                             text, text_error, False, errors, [])
        if errors or item is None or item['item_id'] != target['item_id']:
            raise ValueError('Invalid context source')
        return item

    def decision_context(self, item):
        """Read bounded source for an explanation at the exact observed revision."""
        from .provider import revision
        relative = item['path']
        path = self.repository / relative
        if (Path(relative).is_absolute() or path.is_symlink()
                or not path.resolve().is_relative_to(self.repository)
                or path.stat().st_size > 1_000_000):
            raise ValueError('Unsafe or oversized context source')
        content = path.read_bytes()
        if revision(relative, content) != item['revision']:
            raise ValueError('Context source changed; refresh the question')
        source = content.decode('utf-8')
        if len(source) > 48000:
            source = source[:24000] + '\n[Middle of record omitted.]\n' + source[-24000:]
        return source

    def delivery_action_target(self, item):
        """Return an immutable action observation; never mutate during observation."""
        locator = item.get("path")
        if (not isinstance(locator, str) or Path(locator).is_absolute()
                or ".." in Path(locator).parts):
            return None
        acceptance = item.get("acceptance")
        if (item.get("active") and item.get("stored_state") in {"Awaiting acceptance", "Completed"}
                and acceptance and acceptance.get("state") == "pending"):
            actions = ["accept_delivery", "request_changes", "create_followup"]
        elif ((not item.get("active") and item.get("stored_state") in {"Completed", "Accepted"})
              or (item.get("active") and item.get("stored_state") == "Completed" and not acceptance)):
            actions = ["create_followup"]
        else:
            return None
        return {
            "project": str(self.repository), "item_id": item["item_id"],
            "workspace": str(self.repository),
            "observed": {"locator": locator, "revision": item["revision"],
                         "delivery_id": acceptance.get("delivery_id") if acceptance else None},
            "actions": actions,
        }

    def delivery_action_readback(self, submission):
        from .project import read_delivery_action
        return read_delivery_action(self.repository, submission)

    def delivery_action(self, submission):
        from .project import apply_delivery_action
        return apply_delivery_action(self.repository, submission)

    def worker_question(self, assignment, item):
        if not isinstance(item, str) or not re.fullmatch('[a-z0-9]+(?:-[a-z0-9]+)*', item):
            return None
        try:
            if assignment.get('id') != item:
                return None
            worktree = Path(assignment['worktree']).resolve()
            if not worktree.is_relative_to(self.repository / '.worktrees'):
                return None
            path = worktree / 'backlog' / 'user-action-required' / (item + '.md')
            if path.is_symlink() or not path.resolve().is_relative_to(self.repository) or path.stat().st_size > 1_000_000:
                return None
            content = path.read_text()
            if not re.search(r'^Work Item ID: ' + re.escape(item) + r'\s*$', content, re.M):
                return None
            if not re.search(r'^Status: User Action Required\s*$', content, re.M):
                return None
            return _provider_context(content, 'User Action Required')[1]
        except FileNotFoundError:
            # No exported question is normal for items that are not awaiting input.
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            report_failure('file_work_item_provider.worker_question', 'Work item data could not be read', 'Check the configured work item provider.')
            return None

    def record_activity(self, event):
        from .file_provider_activity import record_activity
        return record_activity(self.repository, event)
