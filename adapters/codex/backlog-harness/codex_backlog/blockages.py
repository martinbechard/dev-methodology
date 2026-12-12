"""Append-only recovery observations; the provider remains lifecycle authority.

The host Codex coordinator records decisions and dispatch receipts separately.
Neither dashboard reads nor runtime observations dispatch or authorize work.
"""

from .notifications import report_failure
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

from .effects import canonical

KINDS = {"detected", "decision", "action_requested", "action_accepted", "action_result", "rule_change", "resolved"}
FIELDS = {"event_id", "incident_id", "item_id", "thread_id", "kind", "occurred_at", "actor", "summary", "outcome", "evidence", "action_id"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def record_event(directory: Path, event: dict) -> dict:
    """Record an immutable fact once; an ambiguous dispatch is never retried here."""
    if set(event) != FIELDS or event.get("kind") not in KINDS:
        raise ValueError("Recovery event fields or kind are invalid")
    for key in FIELDS - {"evidence"}:
        if not isinstance(event[key], str) or not event[key].strip() or len(event[key]) > 6000:
            raise ValueError(f"Invalid recovery field: {key}")
    stamp = datetime.fromisoformat(event["occurred_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Recovery timestamps must include a timezone")
    if not isinstance(event["evidence"], list) or not event["evidence"] or any(not isinstance(x, str) or not x.strip() or len(x) > 6000 for x in event["evidence"]):
        raise ValueError("Every event requires concrete evidence references")
    if event["kind"] == "resolved" and event["outcome"] != "verified":
        raise ValueError("Resolution requires a verified observed outcome")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "blockages.sqlite"
    if path.is_symlink():
        raise ValueError("Recovery journal cannot be a symbolic link")
    with sqlite3.connect(path, timeout=10) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS events(sequence INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, incident_id TEXT NOT NULL, recorded_at TEXT NOT NULL, payload TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT payload FROM events WHERE event_id=?", (event["event_id"],)).fetchone()
        encoded = canonical(event)
        if prior:
            if prior[0] != encoded:
                raise ValueError("Conflicting recovery event identity; preserve original evidence")
            return {"status": "unchanged", "event_id": event["event_id"]}
        previous = [json.loads(r[0]) for r in db.execute("SELECT payload FROM events WHERE incident_id=? ORDER BY sequence", (event["incident_id"],))]
        if event["kind"] == "action_requested":
            history = [json.loads(r[0]) for r in db.execute("SELECT payload FROM events ORDER BY sequence")]
            requests = [row for row in history if row["kind"] == "action_requested"]
            if any(row["action_id"] == event["action_id"] for row in requests):
                raise ValueError("Action already requested anywhere in this journal; preserve its original identity")
            for request in requests:
                if (request["item_id"], request["thread_id"]) != (event["item_id"], event["thread_id"]):
                    continue
                receipts = [row for row in history if row["action_id"] == request["action_id"] and row["kind"] in {"action_accepted", "action_result"}]
                if not receipts or receipts[-1]["outcome"] in {"uncertain", "dispatch_pending"}:
                    raise ValueError("Reconcile the existing uncertain action before requesting another action")
        if not previous and event["kind"] != "detected":
            raise ValueError("Record the detected blockage before its recovery actions")
        if previous:
            if any(previous[0][key] != event[key] for key in ("item_id", "thread_id")):
                raise ValueError("An incident cannot change item or canonical execution")
            if previous[-1]["kind"] == "resolved":
                raise ValueError("A resolved incident is immutable; record a new observed recurrence")
            matching = [row for row in previous if row["action_id"] == event["action_id"]]
            if event["kind"] == "action_requested" and not any(row["kind"] == "decision" for row in matching):
                raise ValueError("Record the agent decision before its action request")
            if event["kind"] == "action_requested" and any(row["kind"] == "action_requested" for row in matching):
                raise ValueError("Action already requested; reconcile its outcome before any new decision")
            if event["kind"] in {"action_accepted", "action_result"} and not any(row["kind"] == "action_requested" for row in matching):
                raise ValueError("An action receipt requires its original request")
        db.execute("INSERT INTO events(event_id,incident_id,recorded_at,payload) VALUES(?,?,?,?)", (event["event_id"], event["incident_id"], now(), encoded))
    return {"status": "recorded", "event_id": event["event_id"]}


def read_history(directory: Path) -> dict:
    path = directory / "blockages.sqlite"
    if not path.exists():
        return {"incidents": [], "errors": []}
    try:
        if path.is_symlink():
            raise ValueError("Unsafe journal")
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            records = db.execute("SELECT sequence,recorded_at,payload FROM events ORDER BY sequence").fetchall()
        incidents = {}
        for sequence, recorded, payload in records:
            event = json.loads(payload)
            incident = incidents.setdefault(event["incident_id"], {
                "incident_id": event["incident_id"], "item_id": event["item_id"], "thread_id": event["thread_id"],
                "started_at": event["occurred_at"], "cause": event["summary"], "state": "open", "events": []})
            incident["events"].append({**event, "sequence": sequence, "recorded_at": recorded})
            incident["updated_at"] = recorded
            incident["last_outcome"] = event["outcome"]
            if event["kind"] == "resolved":
                incident["state"] = "resolved"
                incident["resolved_at"] = event["occurred_at"]
            elif event["kind"] in {"decision", "action_requested", "action_accepted"}:
                incident["state"] = "recovering"
            elif event["kind"] == "action_result" and event["outcome"] in {"failed", "blocked", "uncertain"}:
                incident["state"] = "needs_decision"
        return {"incidents": sorted(incidents.values(), key=lambda x: x["updated_at"], reverse=True), "errors": []}
    except (OSError, sqlite3.Error, ValueError, KeyError):
        report_failure('blockages.read_history', 'Blockage history could not be read', 'Check the blockage evidence before relying on it.')
        return {"incidents": [], "errors": ["Blockage history is unavailable; do not infer that the queue is clear."]}


def observe_runtime(directory: Path, observation: dict, provider_items: list[dict]) -> dict:
    """Project a verified host snapshot without guessing that notLoaded means stopped."""
    item = next((x for x in provider_items if x["item_id"] == observation["item_id"]), None)
    if not item or observation["thread_id"] not in item.get("canonical_task_ids", []):
        raise ValueError("Runtime observation does not match the provider's canonical task")
    if observation.get("turn_status") not in {"completed", "failed", "interrupted"} or observation.get("root_status") not in {"idle", "notLoaded", "error"}:
        return {"status": "no_stopped_execution"}
    if observation.get("live_delegated_work") is not False:
        return {"status": "delegated_work_unreconciled"}
    if item["stored_state"] not in {"Starting", "Running", "Stalled", "Blocked"}:
        return {"status": "provider_not_active"}
    key = hashlib.sha256(canonical({k: observation[k] for k in ("item_id", "thread_id", "turn_id")}).encode()).hexdigest()[:24]
    event = {"event_id": f"{key}:detected", "incident_id": key, "item_id": item["item_id"],
             "thread_id": observation["thread_id"], "kind": "detected", "occurred_at": observation["stopped_at"],
             "actor": "host-runtime-observer", "summary": observation["summary"], "outcome": "coordinator_decision_required",
             "evidence": [f"codex-task:{observation['thread_id']}/turn:{observation['turn_id']}", f"provider-revision:{item['revision']}"], "action_id": "detection"}
    # Provider revisions change during recovery; a repeated observation of the
    # same stopped turn is the same incident, not a conflicting new detection.
    if any(x["incident_id"] == key for x in read_history(directory)["incidents"]):
        return {"status": "unchanged", "incident_id": key}
    return {**record_event(directory, event), "incident_id": key}
