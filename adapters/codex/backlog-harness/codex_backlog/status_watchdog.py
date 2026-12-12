"""Expire temporary file-backlog states independently of browser and worker lifetimes."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from . import recovery_transaction
from .dashboard import _apply_dispatch_status
from .development_results import development_results, integration_finished, uncertain_handoff
from .live_monitor import LiveMonitor
from .notifications import NotificationStore
from .provider import inventory, revision
from .transparency import _provider_text

# Seconds from the first observation of one uninterrupted temporary state.
DEADLINES = {
    "Starting": 300, "Applying your answer": 300, "Execution unconfirmed": 120,
    "Awaiting status update": 60, "Awaiting resumption": 300, "Stalled": 300,
    "Awaiting integration": 3600, "Awaiting Review": 3600,
}


def temporary(item, runtime, decisions, now):
    state = item["effective_state"]
    key = item["item_id"]
    if state in {"Blocked", "Awaiting acceptance", "Completed", "Accepted", "Abandoned", "Superseded", "Holding", "Waiting", "Failed"}:
        return None
    if state == "User Action Required":
        return "Applying your answer" if (key, item["revision"]) in decisions else None
    healthy = (runtime.get("status") not in {"Stopped", "Stopping"} and (runtime.get("heartbeat") or 0) > 0
               and now - (runtime.get("heartbeat") or 0) <= 3 * (runtime.get("heartbeat_interval") or 10))
    merging = any(a.get("role") == "merge" and a.get("item") == key and a.get("status") == "Working"
                  for a in runtime.get("agents", []))
    if healthy and merging and state in {"Awaiting Review", "Awaiting status update"}:
        return None
    if state == "Starting" and healthy and any(
            a.get("role") == "access" and a.get("ready_target") == a.get("item") == key
            for a in runtime.get("agents", [])):
        return None  # The controller owns the live preparation deadline.
    if state == "Awaiting Review":
        return state
    assigned = key in runtime.get("assigned_items", []) or any(
        a.get("role") == "development" and a.get("item") == key for a in runtime.get("agents", [])
    )
    if assigned and healthy:
        return None
    outcome = runtime.get("outcomes", {}).get(key, {})
    if uncertain_handoff(outcome, item):
        return "Execution unconfirmed"
    if outcome and integration_finished(outcome, item) is not None:
        return None if healthy and merging else "Awaiting integration"
    if state == "Running":
        return None  # Heartbeat loss cannot change the persisted lifecycle.
    if state == "Ready" and item.get("resumption"):
        return "Awaiting resumption"
    return state if state in DEADLINES else None


def pending_decisions(repo, notices):
    pending = {}
    incomplete = []
    directory = repo / ".agent-ops/dashboard-decisions"
    jobs = {p.parent for name in ("request.json", "result.json") for p in directory.glob("*/" + name)}
    for folder in sorted(jobs):
        try:
            result = json.loads((folder / "result.json").read_bytes())
            status = result["status"]
        except (OSError, ValueError, TypeError, KeyError):
            status = None
        if status in ("applied", "already_applied", "already_resolved", "rejected"):
            continue
        try:
            request = json.loads((folder / "request.json").read_bytes())
            if request["project"] != str(repo):
                continue
            item, revision = request["item_id"], request["observed"]["revision"]
            if not all(isinstance(field, str) and field for field in (item, revision, request["decision"]["kind"])):
                raise ValueError("Invalid decision binding")
            pending.setdefault((item, revision), []).append(str((folder / "request.json").relative_to(repo)))
        except (OSError, ValueError, TypeError, KeyError):
            incomplete.append(folder.name)
    if incomplete:
        notices.report("watchdog.decisions", "A saved decision could not be identified",
                       f"Check {directory.name}/{incomplete[0]}/request.json.")
    else:
        notices.resolve("watchdog.decisions")
    return pending


def observe(repo, state, monitor, notices):
    rows = inventory(repo, scheduling_only=True)
    if rows["errors"]:
        raise ValueError("Invalid work-item inventory")
    items = [i for i in rows["items"] if i["active"]]
    _apply_dispatch_status(repo, state, items)
    runtime = monitor.snapshot()
    if runtime.get("catching_up"):
        raise ValueError("Reading current runner state")
    runtime = {**runtime, "outcomes": development_results(state, runtime, repo, items)}
    pending = pending_decisions(repo, notices)
    result = {}
    for item in items:
        phase = temporary(item, runtime, pending, time.time())
        if phase:
            if phase == "Applying your answer":
                requests = ", ".join(pending[item["item_id"], item["revision"]])
                item["deadline_context"] = f"Check whether the saved answer was applied before retrying. Saved request: {requests}."
            outcome = runtime.get("outcomes", {}).get(item["item_id"], {})
            # Heartbeats refresh liveness, not timer ownership. Bind the timer to
            # stable instructions, exact invocations and saved decision identities.
            item["deadline_generation"] = hashlib.sha256(json.dumps({
                "phase": phase, "instructions": item.get("dispatch_revision", item["revision"]),
                "run": runtime.get("run"),
                "handoff": outcome,
                "agents": sorted((a.get("role", ""), a.get("id", "")) for a in runtime.get("agents", [])
                                 if a.get("item") == item["item_id"]),
                "assigned": item["item_id"] in runtime.get("assigned_items", []),
                "decisions": pending.get((item["item_id"], item["revision"]), []),
            }, sort_keys=True).encode()).hexdigest()
            finished = integration_finished(outcome, item)
            if phase == "Awaiting integration" and finished is not None:
                item["phase_started"] = finished
            current_result = not uncertain_handoff(outcome, item) and outcome.get("status") in {"success", "failed", "checkpoint", "user_action_required"} and (
                finished is not None or isinstance(outcome.get("time"), (int, float)) and outcome["time"] >= item["modified"])
            if phase != "Applying your answer" and current_result:
                item["deadline_context"] = f"The developer reported {outcome['status'].replace('_', ' ')}."
            heartbeat = runtime.get("heartbeat")
            healthy = (runtime.get("status") not in {"Stopped", "Stopping"}
                       and isinstance(heartbeat, (int, float))
                       and time.time() - heartbeat <= 3 * (runtime.get("heartbeat_interval") or 10))
            item["timeout_evidence"] = {
                "item_id": item["item_id"], "provider_revision": item["revision"],
                "liveness": "fresh" if healthy else "stale" if heartbeat else "unavailable",
                "assignment": ("observed" if key_assigned(item["item_id"], runtime)
                               else "not_observed" if "assigned_items" in runtime or "agents" in runtime else "unavailable"),
                "result": outcome["status"] if current_result else "unavailable",
                "timer_origin": "developer_finish" if item.get("phase_started") is not None else "first_observation",
            }
            if uncertain_handoff(outcome, item):
                item["deadline_context"] = ("A prior developer success is saved, but its handoff does not establish authority "
                                            "over the current instructions. The current execution cannot be confirmed. "
                                            "Check the current assignment and preserve the prior candidate before recovery.")
            result[item["item_id"]] = (phase, item)
    return result


def key_assigned(key, runtime):
    return key in runtime.get("assigned_items", []) or any(
        agent.get("item") == key and agent.get("role") == "development" for agent in runtime.get("agents", []))


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, timeout=15).strip()


def preparation_context(state, item):
    """Use only the failed attempt tied to the version whose deadline expired."""
    version = item.get("dispatch_revision")
    database = state / "dispatch-receipts.sqlite3"
    if not version or not database.is_file():
        return None
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
        if "skip_reason" not in {row[1] for row in db.execute("PRAGMA table_info(receipts)")}:
            return None
        row = db.execute("SELECT skip_reason FROM receipts WHERE action='ready' AND item=? AND evidence=?",
                         (item["item_id"], version)).fetchone()
        if not row or not isinstance(row[0], str) or not row[0].strip():
            return None
        reason = row[0]
        check = db.execute("SELECT detail FROM receipts WHERE action='reconcile' AND item=? AND evidence=? "
                           "AND state='finished'", (item["item_id"], reason)).fetchone()
    if reason.startswith(f"Interrupted ready {version} "):
        details = "Preparation stopped before the assignment was confirmed."
    else:
        cause = " ".join(reason.removeprefix(f"Interrupted preparation {version}: ").split())
        details = "The scheduler recorded: " + _provider_text(cause, 800)
    if check and isinstance(check[0], str) and check[0].strip():
        details += " Workspace check: " + _provider_text(" ".join(check[0].split()), 800)
    return details


def publish(repo, item, phase, started, branch):
    path = repo / item["path"]
    original = path.read_bytes()
    if revision(item["path"], original) != item["revision"] or git(repo, "status", "--porcelain", "--", item["path"]):
        return False
    content, changed = re.subn(r"^Status: " + re.escape(item["stored_state"]) + r"$",
                               "Status: Blocked", recovery_transaction.publication_text(repo, item, original, timeout=15),
                               count=1, flags=re.M)
    if not changed:
        raise ValueError("Work item status changed")
    content = re.sub(r"^Owner: .*?$", "Owner: Unowned", content, count=1, flags=re.M)
    stamp = datetime.fromtimestamp(started + DEADLINES[phase], timezone.utc).isoformat()
    context = item.get("deadline_context")
    reason = f"{phase} exceeded its {DEADLINES[phase]}-second deadline."
    content += (f"\n## Blocked Evidence\n\nConcrete Blocker: {reason}{' ' + context if context else ''}\n"
                f"Blocked At: {stamp}\nBlocker Owner: Harness\n"
                "Unblock Condition: The harness checks the last assignment or decision and selects the next work-item status.\n")
    if phase == "Awaiting integration":
        content += f"Developer finish time: {float(started)}\n"
    destination = path
    if path.parent.name in {"running", "starting", "user-action-required", "holding"}:
        destination = repo / "backlog/blocked" / path.name
        if destination.exists() or destination.is_symlink():
            return False
    changes = recovery_transaction.item_changes(repo, item, destination, original, content, timeout=15, allow_in_place=True)
    recovery_transaction.publish(repo, item, branch, "Blocked", changes, deadline=phase)
    return True


@contextmanager
def item_writer(repo, state, key):
    locks = state / "item-locks"
    locks.mkdir(exist_ok=True)
    lock_path = locks / hashlib.sha256(key.encode()).hexdigest()
    with (lock_path.open("a") as item_lock, (state / "provider.lock").open("a") as gate,
          (repo / ".git/backlog-harness-provider.lock").open("a") as writer):
        try:
            fcntl.flock(item_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(gate, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def expire(repo, state, monitor, notices, key, phase, item, started, branch):
    """Recheck the item under its write lock; another item never waits for this lock."""
    with item_writer(repo, state, key) as acquired:
        if not acquired:
            return "A writer holds the lock. The harness will retry."
        current = observe(repo, state, monitor, notices).get(key)
        if (not current or current[0] != phase or current[1]["revision"] != item["revision"] or
                current[1].get("deadline_generation") != item.get("deadline_generation") or
                current[1].get("phase_started") != item.get("phase_started")):
            return "The item changed. The harness will check its current status."
        if phase in {"Starting", "Awaiting status update", "Awaiting resumption"}:
            try:
                reason = preparation_context(state, current[1])
            except (OSError, sqlite3.Error):
                reason = "The scheduler's saved failure could not be read."
            if reason:
                current[1]["deadline_context"] = " ".join(filter(None, [current[1].get("deadline_context"), reason]))
        if not publish(repo, current[1], phase, started, branch):
            return "The work item could not be updated at the observed revision. The harness will retry."
        return None


def check(repo, state, monitor, db, notices, branch):
    if git(repo, "branch", "--show-current") != branch:
        raise ValueError("Primary backlog branch is not checked out")
    if "generation" not in {row[1] for row in db.execute("PRAGMA table_info(timers)")}:
        db.execute("ALTER TABLE timers ADD COLUMN generation TEXT")
    # An interrupted folder move can hide the old item from inventory. Finish its
    # saved write before deciding whether the timer has ended.
    unfinished = set()
    for key, phase, started in db.execute("SELECT item, phase, started FROM timers").fetchall():
        marker = recovery_transaction.marker(repo, key)
        if not marker.exists():
            continue
        try:
            with item_writer(repo, state, key) as acquired:
                if not acquired:
                    unfinished.add(key)
                elif marker.exists() and json.loads(marker.read_bytes()).get("deadline") == phase:
                    recovery_transaction.finish(repo, key)
                    notices.publication(f"deadline.{key}.{int(started)}", "recovered_commit")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            unfinished.add(key)
            source = f"deadline.{key}.{int(started)}"
            notices.report_once(source, f"{key} timed out", "The saved status update could not finish. The harness will retry.",
                                reason_code="lifecycle_threshold_elapsed",
                                context={"item_id": key, "phase": phase, "timer_started": started,
                                         "threshold_seconds": DEADLINES[phase]})
            notices.publication(source, "failed")
    observed = observe(repo, state, monitor, notices)
    now = time.time()
    # Persist the complete observation before a failed or interrupted publication.
    with db:
        for key, phase, started, generation in db.execute("SELECT item, phase, started, generation FROM timers").fetchall():
            if key in unfinished:
                continue
            if (key not in observed or observed[key][0] != phase or
                    observed[key][1].get("deadline_generation") != generation or
                    observed[key][1].get("phase_started", started) != started):
                if now >= started + DEADLINES[phase]:
                    notices.resolve(f"deadline.{key}.{int(started)}")
                db.execute("DELETE FROM timers WHERE item=?", (key,))
        db.executemany("""INSERT INTO timers(item,phase,started,generation) VALUES (?,?,?,?) ON CONFLICT(item) DO UPDATE SET
                          phase=excluded.phase, started=excluded.started, generation=excluded.generation
                          WHERE phase<>excluded.phase""",
                       [(key, phase, item.get("phase_started") or now, item.get("deadline_generation"))
                        for key, (phase, item) in observed.items() if key not in unfinished])
    for key, phase, started in db.execute("SELECT item, phase, started FROM timers ORDER BY started, item").fetchall():
        if key in unfinished or now < started + DEADLINES[phase]:
            continue
        item = observed[key][1]
        source = f"deadline.{key}.{int(started)}"
        title = f"{item['title']} timed out"
        reason = f"{phase} exceeded {DEADLINES[phase]} seconds."
        context = {**item.get("timeout_evidence", {}), "item_id": key, "provider_revision": item["revision"],
                   "phase": phase, "timer_started": started, "threshold_seconds": DEADLINES[phase],
                   "observed_at": now, "publication": "pending"}
        notices.report_once(source, title, reason, reason_code="lifecycle_threshold_elapsed", context=context)

        try:
            deferred = expire(repo, state, monitor, notices, key, phase, item, started, branch)
        except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as error:
            notices.publication(source, "failed", action=f"{reason} Could not publish Blocked. The harness will retry.")
            continue
        if deferred:
            notices.publication(source, "deferred", action=f"{reason} {deferred}")
            continue
        notices.publication(source, "published_blocked", action=f"{reason} The harness moved this item to Blocked.")
        with db:
            db.execute("DELETE FROM timers WHERE item=?", (key,))


def main():
    parser = argparse.ArgumentParser()
    for name in ("repo", "state", "analytics"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--branch", required=True)
    args = parser.parse_args()
    notices = NotificationStore(args.analytics)
    monitor = LiveMonitor(args.repo, args.state, current_only=True)
    with closing(sqlite3.connect(args.state / "status-deadlines.sqlite")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS timers(item TEXT PRIMARY KEY, phase TEXT NOT NULL, started REAL NOT NULL)")
        while True:
            try:
                check(args.repo, args.state, monitor, db, notices, args.branch)
                notices.resolve("watchdog.check")
            except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as error:
                db.rollback()
                notices.report("watchdog.check", "Status watchdog check failed", "Inspect the watchdog and work-item records.", error)
            time.sleep(15)


if __name__ == "__main__":
    main()
