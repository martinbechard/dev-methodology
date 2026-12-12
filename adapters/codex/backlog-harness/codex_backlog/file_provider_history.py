"""File-provider Git lifecycle history acquisition and parsing."""

from .notifications import report_failure, resolve_failure
import copy
import os
import re
import subprocess
import tempfile
from collections import OrderedDict
from pathlib import Path
from .provider import ACTIVE, ARCHIVES, STATES, _provider_context

HISTORY_LIMIT = 100
HISTORY_FILE_LIMIT = 2000
_HISTORY_CACHE = OrderedDict()

def _issue(issues, code, source, detail):
    issue = {"code": code, "source": str(source), "detail": detail}
    if issue not in issues:
        issues.append(issue)


def _history(repository, issues):
    """Read history and its stock anchor from one immutable commit.

    Atomic describes the observation, not timestamp ordering: equal commit
    timestamps remain visible for consumers to resolve conservatively.
    """
    result = {"provider": [], "executions": [], "head": None, "limit": HISTORY_LIMIT,
              "truncated": False, "complete": False, "atomic": False,
              "coverage_start_unix": None, "anchor": {"head": None, "items": [], "complete": False}}
    local_issues = []
    environment = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}

    def git(*args):
        return subprocess.run(["git", "-C", str(repository), *args], capture_output=True, check=True, timeout=4, env=environment).stdout

    def provider_path(path):
        parts = Path(path).parts
        return len(parts) >= 3 and parts[0] == "backlog" and parts[1] in (*ACTIVE, *ARCHIVES) and path.endswith(".md")

    def observe_atomic(value):
        value["atomic"] = git("rev-parse", "HEAD").decode().strip() == value["head"]
        resolve_failure("file_provider_history._history")
        if not value["atomic"]:
            value["complete"] = False
            _issue(local_issues, "history_head_changed", repository, "HEAD changed during history observation")

    try:
        result["head"] = git("rev-parse", "HEAD").decode().strip()
        cache_key = (str(repository.resolve()), result["head"], HISTORY_LIMIT, HISTORY_FILE_LIMIT)
        cached_value = _HISTORY_CACHE.get(cache_key)
        if cached_value is not None:
            result, local_issues = copy.deepcopy(cached_value)
            observe_atomic(result)  # Never cache a prior observation's freshness.
            issues.extend(local_issues)
            return result
        result["anchor"]["head"] = result["head"]
        result["anchor"]["committed_unix"] = int(git("show", "-s", "--format=%ct", result["head"]).strip())
        tree = git("ls-tree", "-r", "-z", result["head"], "--", "backlog")
        queries, targets = [], []
        for entry in tree.split(b"\0"):
            if not entry:
                continue
            metadata, raw_path = entry.split(b"\t", 1)
            path = raw_path.decode("utf-8")
            if not provider_path(path):
                continue
            mode, kind, oid = metadata.split()
            if mode not in (b"100644", b"100755") or kind != b"blob":
                _issue(local_issues, "invalid_history_anchor", path, "Provider entry is not a regular file")
                continue
            queries.append(oid.decode())
            targets.append(("anchor", {"path": path}))
        # Collect complete commits only: file limits cannot split atomic changes.
        commits = git("log", f"-{HISTORY_LIMIT + 1}", "--format=%x1e%H %ct %s", "--name-status",
                      "--no-renames", "-z", result["head"], "--", "backlog").decode().split("\x1e")[1:]
        result["truncated"] = len(commits) > HISTORY_LIMIT
        change_count, included_times = 0, []
        for block in commits[:HISTORY_LIMIT]:
            header, _, paths = block.partition("\0")
            commit, stamp, *subject = header.split(maxsplit=2)
            fields = paths.lstrip("\n").split("\0")
            changes = [{"commit": commit, "committed_unix": int(stamp), "path": path, "change": change, "reason": subject[0] if subject else ""}
                       for change, path in zip(fields[::2], fields[1::2]) if provider_path(path)]
            if change_count + len(changes) > HISTORY_FILE_LIMIT:
                result["truncated"] = True
                break
            included_times.append(int(stamp))
            for change in changes:
                revision = f"{commit}^:{change['path']}" if change["change"] == "D" else f"{commit}:{change['path']}"
                change.update(previous_known=False, previous_status=None)
                queries.append(revision)
                targets.append(("provider", change))
                if change["change"] not in {"A", "D"}:
                    queries.append(f"{commit}^:{change['path']}")
                    targets.append(("previous", change))
            change_count += len(changes)
        if queries:
            # Avoid macOS pipe-write deadlock while Git fills stdout.
            with tempfile.TemporaryFile() as requests:
                requests.write(("\n".join(queries) + "\n").encode())
                requests.seek(0)
                batch = subprocess.run(["git", "-C", str(repository), "cat-file", "--batch"],
                                       stdin=requests, capture_output=True, check=True, timeout=4, env=environment).stdout
            position = 0
            seen_anchor = set()
            for destination, change in targets:
                end = batch.index(b"\n", position)
                header = batch[position:end].split()
                position = end + 1
                if header[-1] == b"missing":
                    _issue(local_issues, "history_predecessor_unknown" if destination == "previous" else "missing_history_blob",
                           change["path"], change.get("commit", result["head"]))
                    continue
                size = int(header[-1])
                blob = batch[position:position + size]
                position += size + 1
                try:
                    content = blob.decode("utf-8")
                except UnicodeDecodeError:
                    issue = {"anchor": "invalid_history_anchor", "previous": "history_predecessor_unknown",
                             "provider": "invalid_history_row"}[destination]
                    _issue(local_issues, issue, change["path"], f"Unreadable text in Git blob {header[0].decode()}")
                    continue
                header_text = re.split(r"^## ", content, maxsplit=1, flags=re.M)[0]
                fields = dict(re.findall(r"^([A-Za-z][A-Za-z ]+):\s*(.*?)\s*$", header_text, re.M))
                if Path(change["path"]).name in {"index.md", "README.md"} and not fields.get("Work Item ID"):
                    continue
                item_id, status = fields.get("Work Item ID"), fields.get("Status")
                if destination == "previous":
                    # Parent content supplies a known predecessor at the retained
                    # history boundary; it does not invent an earlier timestamp.
                    known = bool(item_id) and item_id == change.get("item_id") and status in STATES and fields.get("Provider") == "file"
                    change.update(previous_known=known, previous_status=status if known else None)
                    if not known and change.get("item_id"):
                        _issue(local_issues, "history_predecessor_unknown", change["path"], change["commit"])
                    continue
                if not item_id and Path(change["path"]).parts[1] in ARCHIVES:
                    # Match inventory's explicit identity domain: legacy archive
                    # documents are debt, not identifiable provider work items.
                    _issue(local_issues, "historical_archive_debt", change["path"],
                           "Historical archive has no explicit Work Item ID; excluded from provider identity domain")
                    continue
                valid = bool(item_id) and item_id == Path(change["path"]).stem and status in STATES and fields.get("Provider") == "file"
                if destination == "anchor" and item_id in seen_anchor:
                    valid = False
                if not valid:
                    _issue(local_issues, "invalid_history_anchor" if destination == "anchor" else "invalid_history_row",
                           change["path"], "Missing, duplicate or invalid provider identity/status")
                if destination == "anchor":
                    seen_anchor.add(item_id)
                    result["anchor"]["items"].append({"item_id": item_id, "status": status if valid else None})
                else:
                    change.update(item_id=item_id, status=status if valid else None)
                    if valid and status == "Blocked" and change["change"] != "D":
                        blocker, _ = _provider_context(content, status)
                        if blocker:
                            change["reason"] = blocker["reason"]
                    if change["change"] in {"A", "D"}:
                        change.update(previous_known=valid,
                                      previous_status=status if valid and change["change"] == "D" else None)
                    result["provider"].append(change)
        result["anchor"]["complete"] = not any(issue["code"] in {"invalid_history_anchor", "missing_history_blob"} for issue in local_issues)
        history_errors = [issue for issue in local_issues if issue["code"] not in {"historical_archive_debt", "history_predecessor_unknown"}]
        result["complete"] = not result["truncated"] and not history_errors
        if not history_errors and included_times:
            result["coverage_start_unix"] = min(included_times)
        if result["truncated"]:
            _issue(local_issues, "history_truncated", repository, f"Latest {HISTORY_LIMIT} backlog commits / {HISTORY_FILE_LIMIT} file revisions; complete commits only")
        # Cached content is immutable; current atomicity is checked after all reads.
        _HISTORY_CACHE[cache_key] = copy.deepcopy((result, local_issues))
        while len(_HISTORY_CACHE) > 8:
            _HISTORY_CACHE.popitem(last=False)
        observe_atomic(result)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        report_failure('file_provider_history._history', 'Work item history could not be read', 'Open the work item to check its status history.')
        result["atomic"] = result["complete"] = False
        result["coverage_start_unix"] = None
        _issue(local_issues, "unavailable_history", repository, str(error))
    issues.extend(local_issues)
    return result
