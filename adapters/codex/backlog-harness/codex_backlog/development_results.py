"""Read the latest developer handoff shared by the scheduler, watchdog and dashboard."""
from contextlib import closing
from functools import lru_cache, partial
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from .provider import handoff_revision, material_revision
from .recovery_transaction import git, git_content


@lru_cache(maxsize=256)
def _committed_revision(repo, commit, path, key, *, handoff=False):
    """Only cache verified immutable Git content."""
    data = git_content(repo, commit, [path], partial(git, timeout=3))[path]
    if data is None:
        raise ValueError("Missing assignment file")
    text = data.decode()
    header = re.split(r"^## ", text, maxsplit=1, flags=re.M)[0].splitlines()
    if f"Work Item ID: {key}" not in header or "Provider: file" not in header:
        raise ValueError("Assignment file belongs to another item or tracker")
    return handoff_revision(text) if handoff else material_revision(text)


def _accepted_binding(state, repo, item, finished):
    key = item["item_id"]
    for database in (state / "dispatch-receipts.sqlite3", state / "blocked-recovery/dispatch-receipts.sqlite3"):
        if not database.is_file():
            continue
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='receipts'").fetchone():
                continue
            rows = db.execute("SELECT evidence FROM receipts WHERE action='merge' AND item=? "
                              "AND length(evidence)=32 AND evidence NOT GLOB '*[^a-f0-9]*' ORDER BY rowid DESC", (key,))
            for (invocation,) in rows:
                folder = state / invocation
                try:
                    exit_file = folder / "worker-exit"
                    if exit_file.stat().st_mtime != finished or int(exit_file.read_text()) != 0:
                        continue
                    request = json.loads((folder / "request.json").read_bytes())
                    if request["role"] != "development" or request["item"]["id"] != key:
                        continue
                    commit = request["question_binding"]["main_base"]
                    if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit):
                        binding = {"invocation": invocation, "main_base": commit,
                                   "accepted_revision": _committed_revision(repo, commit, item["path"], key),
                                   "accepted_handoff_revision": _committed_revision(repo, commit, item["path"], key, handoff=True)}
                        # Success details may start with the immutable candidate. A branch
                        # tip or an unbound SHA elsewhere in the prose is not that evidence.
                        try:
                            result = json.loads((folder / "result.json").read_bytes())
                            if not isinstance(result, dict):
                                raise ValueError("Invalid developer result")
                            candidate = re.match(r"^([0-9a-f]{40})(?:\s|$)", result.get("detail", ""))
                            if result.get("status") == "success" and candidate:
                                candidate = candidate[1]
                                git(repo, "merge-base", "--is-ancestor", commit, candidate, timeout=3)
                                binding["candidate_handoff_revision"] = _committed_revision(
                                    repo, candidate, item["path"], key, handoff=True)
                                binding["candidate"] = candidate
                        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
                            pass
                        return binding
                except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
                    continue
    return {"accepted_revision": None}


def development_results(state_dir, runtime, repo, items):
    """Prefer the last released worker over diagnostic history that can rotate."""
    outcomes = dict((runtime or {}).get("outcomes", {}))
    database = Path(state_dir) / "worker-owners.sqlite3" if state_dir else None
    if database and database.is_file():
        candidates = {i["item_id"]: i for i in items if i.get("path") and i.get("effective_state") in
                      {"Ready", "Running", "Starting", "Awaiting resumption", "Execution unconfirmed", "Awaiting status update"}}
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='development_results'").fetchone():
                for key, status, finished in db.execute("SELECT item,status,finished FROM development_results"):
                    result = {"status": status, "time": finished, "durable": True}
                    if status == "success" and key in candidates:
                        result.update(_accepted_binding(database.parent, repo, candidates[key], finished))
                    outcomes[key] = result
    return outcomes


def uncertain_handoff(outcome, item):
    """Changed active instructions need recovery, not an inferred old integration deadline."""
    if (not outcome.get("durable") or outcome.get("status") != "success"
            or item.get("stored_state") not in {"Starting", "Running"}):
        return False
    current = item.get("handoff_revision")
    accepted = outcome.get("accepted_handoff_revision")
    if current and accepted:
        return current not in {accepted, outcome.get("candidate_handoff_revision")}
    # Older bindings cannot distinguish bookkeeping from changed instructions.
    # Keep that uncertainty explicit; it proves neither supersession nor liveness.
    return bool(outcome.get("accepted_revision") and item.get("dispatch_revision")
                and outcome["accepted_revision"] != item["dispatch_revision"])


def integration_finished(outcome, item):
    finished = outcome.get("time")
    if outcome.get("status") != "success" or not isinstance(finished, (float, int)):
        return None
    if item.get("expired_integration") == str(float(finished)):
        return None
    if uncertain_handoff(outcome, item):
        return None
    if outcome.get("durable"):
        accepted = outcome.get("accepted_revision")
        if (item.get("stored_state") == "Ready" and accepted and item.get("dispatch_revision")
                and accepted != item["dispatch_revision"]):
            return None
        return finished
    return finished if finished >= item["modified"] else None
