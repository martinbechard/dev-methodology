"""Build the audit worksheet and check evidence coverage and incident follow-through."""

import argparse
import fcntl
import json
import re
import subprocess
import sys
from pathlib import Path

from codex_backlog.provider import inventory

INCIDENT_LOG = Path(".agent-ops/harness-verification/incidents.jsonl")


def discover_processes(listing):
    """Filter complete ps output before the command result can be truncated."""
    pattern = re.compile(
        r"^\s*(\d+)\s+\S*python[\d.]*\s+(?:-\w+\s+)*-m\s+"
        r"(backlog_harness|codex_backlog\.status_watchdog)\s+(.+)$"
    )
    processes = []
    for line in listing.splitlines():
        match = pattern.match(line)
        if match:
            processes.append({"pid": int(match[1]), "module": match[2], "arguments": match[3]})
    return processes


def discover():
    result = subprocess.run(["ps", "-axo", "pid,command"], text=True, capture_output=True)
    if result.returncode:
        print(f"Process inspection failed: {result.stderr.strip()}", file=sys.stderr)
        return result.returncode
    processes = discover_processes(result.stdout)
    print(json.dumps({"processes": processes}, indent=2))
    modules = {row["module"] for row in processes}
    if modules != {"backlog_harness", "codex_backlog.status_watchdog"}:
        print("Controller or watchdog missing from full process listing. Continue independent inventory checks.",
              file=sys.stderr)
        return 1
    return 0


def worksheet(repository):
    snapshot = inventory(repository, scheduling_only=True)
    if snapshot["errors"]:
        raise ValueError(f"Invalid published inventory: {snapshot['errors']}")
    items = {}
    for item in snapshot["items"]:
        if item["effective_state"] in {"Accepted", "Completed", "Superseded", "Abandoned"}:
            continue
        items[item["item_id"]] = {
            key: item[key] for key in ("path", "revision", "stored_state", "effective_state", "dependencies")
        }
    rows = {f"H{i}": {} for i in range(1, 5)}
    for i in range(1, 11):
        rows[f"W{i}"] = {item_id: {} for item_id in items}
    return {"items": items, "rows": rows, "handoffs": {}}


def row_results(expected, recorded):
    rows = recorded.get("rows", {})
    for rule, subjects in expected["rows"].items():
        for subject in subjects if rule.startswith("W") else [None]:
            key = f"{rule}/{subject}" if subject else rule
            result = rows.get(rule, {})
            if subject:
                result = result.get(subject, {})
            yield key, result


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def gaps(expected, recorded):
    if recorded.get("items") != expected["items"]:
        yield "Published inventory changed. Refresh the worksheet and reconcile changed items."
    for key, result in row_results(expected, recorded):
        if (result.get("outcome") not in {"checked", "finding", "inapplicable", "blocked"}
                or not has_text(result.get("evidence"))):
            yield key


def latest_incidents(repository):
    try:
        log = (repository / INCIDENT_LOG).open(encoding="utf-8")
    except FileNotFoundError:
        return {}
    with log:
        fcntl.flock(log, fcntl.LOCK_SH)
        records = (json.loads(line) for line in log if line.strip())
        return {record["incident_id"]: record["event"] for record in records}


def check_handoffs(rows, handoffs, incidents):
    outstanding = []
    blocked = []
    for key, result in rows:
        if result["outcome"] != "finding":
            continue
        incident_id = result.get("incident_id")
        if not has_text(incident_id) or incident_id not in incidents:
            outstanding.append(f"{key}: link the finding to its recorded incident")
    for incident_id, event in incidents.items():
        if event == "resolved":
            continue
        result = handoffs.get(incident_id, {})
        outcome = result.get("outcome")
        if not has_text(result.get("target")) or not has_text(result.get("evidence")):
            outstanding.append(f"{incident_id}: record the observed owner handoff or exact blocker")
        elif outcome in {"active", "accepted"}:
            continue
        elif outcome == "blocked" and has_text(result.get("action")) and has_text(result.get("blocker")):
            blocked.append(f"{incident_id}: {result['target']} must {result['action']}. {result['blocker']}")
        else:
            outstanding.append(f"{incident_id}: record an active or accepted owner, or the blocked action and reason")
    return outstanding, blocked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="report outstanding evidence and incident handoffs")
    parser.add_argument("--discover", action="store_true", help="inspect live processes before output truncation")
    args = parser.parse_args()
    if args.discover:
        return discover()
    repository = Path.cwd()
    expected = worksheet(repository)
    if args.check is None:
        print(json.dumps(expected, indent=2))
        return 0
    recorded = json.loads(args.check.read_text())
    outstanding = list(gaps(expected, recorded))
    if outstanding:
        print("\n".join(outstanding), file=sys.stderr)
        print("Audit unfinished: read the required evidence for these rows, save their outcomes, "
              "and rerun --check in this run. Unattempted reads are not blocked sources.", file=sys.stderr)
        return 1
    rows = list(row_results(expected, recorded))
    blocked = [key for key, result in rows if result["outcome"] == "blocked"]
    if blocked:
        print("Audit blocked by recorded evidence-source failures: " + ", ".join(blocked), file=sys.stderr)
    try:
        incidents = latest_incidents(repository)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Audit blocked reading {INCIDENT_LOG}: {exc}", file=sys.stderr)
        return 2
    print("Every current row has a recorded disposition and evidence.")
    outstanding, blocked_handoffs = check_handoffs(rows, recorded.get("handoffs", {}), incidents)
    if outstanding:
        print("Audit handoffs unfinished:\n" + "\n".join(outstanding), file=sys.stderr)
    if blocked_handoffs:
        print("Audit handoffs blocked:\n" + "\n".join(blocked_handoffs), file=sys.stderr)
    if outstanding:
        return 1
    if blocked or blocked_handoffs:
        return 2
    print("Current findings and open incidents have recorded follow-through.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
