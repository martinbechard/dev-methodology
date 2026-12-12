"""Current activity from durable observations; never a second lifecycle authority."""

from .notifications import report_failure
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

CATEGORIES = ("project delivery", "harness/dashboard improvement", "operational maintenance")
DISPOSITIONS = {"implementation", "deferral", "rejection", "reconsideration", "abandonment",
                "no_change", "decision", "failed", "completed", "verification", "approval_requested"}
FIELDS = {"event_id", "activity_id", "item_id", "category", "kind", "occurred_at", "actor",
          "disposition", "summary", "rationale", "phase", "next_step", "evidence",
          "expected_benefit", "verified_outcome", "execution_id"}
LIVE_SECONDS, UPDATE_SECONDS, HISTORY_SECONDS = 300, 3600, 86400


def epoch(value):
    if value is None:
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return when.timestamp() if when.tzinfo else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        report_failure('activity.epoch', 'Activity evidence could not be read', 'Inspect the affected work item and its recorded activity.')
        return None


def validate_event(event):
    if not isinstance(event, dict) or set(event) != FIELDS:
        raise ValueError("Activity record must contain exactly the documented fields")
    nullable = {"item_id", "expected_benefit", "verified_outcome", "execution_id"}
    for key in FIELDS - {"evidence"}:
        value = event[key]
        if key in nullable and value is None:
            continue
        if not isinstance(value, str) or not value.strip() or len(value) > 4000:
            raise ValueError(f"Invalid activity field: {key}")
    if epoch(event["occurred_at"]) is None:
        raise ValueError("Activity time requires an explicit timezone")
    if event["category"] not in (*CATEGORIES, "unclassified"):
        raise ValueError("Unsupported activity category; use unclassified when unknown")
    if event["kind"] not in {"update", "live_observation"}:
        raise ValueError("Unknown activity kind")
    allowed = DISPOSITIONS if event["kind"] == "update" else {"live", "not_live", "unknown"}
    if event["disposition"] not in allowed:
        raise ValueError("Invalid activity disposition")
    refs = event["evidence"]
    if not isinstance(refs, list) or any(not isinstance(r, str) or not r.strip() or len(r) > 2000 for r in refs):
        raise ValueError("Evidence must be a list of references; an empty list means missing evidence")
    if (event["verified_outcome"] or event["kind"] == "live_observation") and not refs:
        raise ValueError("Verified outcomes and live observations require evidence")
    if event["kind"] == "live_observation" and (not event["execution_id"] or event["verified_outcome"]):
        raise ValueError("Live observations need an execution identity and cannot assert progress")
    return event


def provider_updates(text, item_id):
    """Compatibility facade for the file-provider parser."""
    from .file_provider_activity import provider_updates as parse
    return parse(text, item_id)


def record_activity(repository: Path, directory: Path, event: dict, *, work_item_provider=None):
    """Append under caller-owned provider/resource authority; retries are idempotent."""
    validate_event(event)
    if epoch(event["occurred_at"]) > datetime.now(timezone.utc).timestamp():
        raise ValueError("Cannot record a future observation")
    if event["item_id"] is not None:
        from .work_item_provider import configured_provider
        provider = work_item_provider or configured_provider(repository)
        if "record_activity" not in provider.capabilities:
            raise ValueError("Activity writes are not supported by this provider")
        return provider.record_activity(event)
    else:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "activity.sqlite"
        if path.is_symlink():
            raise ValueError("Activity journal cannot be a symbolic link")
        with sqlite3.connect(path, timeout=10) as db:
            db.execute("CREATE TABLE IF NOT EXISTS updates(event_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("BEGIN IMMEDIATE")
            encoded = json.dumps(event, sort_keys=True)
            prior = db.execute("SELECT payload FROM updates WHERE event_id=?", (event["event_id"],)).fetchone()
            if prior:
                if prior[0] != encoded:
                    raise ValueError("Conflicting activity identity; original evidence preserved")
                return {"status": "unchanged", "event_id": event["event_id"]}
            db.execute("INSERT INTO updates VALUES (?,?)", (event["event_id"], encoded))
    return {"status": "recorded", "event_id": event["event_id"]}


def maintenance_updates(directory):
    path = Path(directory) / "activity.sqlite"
    if not path.exists() and not path.is_symlink():
        return [], []
    try:
        if path.is_symlink():
            raise ValueError("Unsafe activity journal")
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            events = [validate_event(json.loads(r[0])) for r in db.execute("SELECT payload FROM updates")]
        if any(e["item_id"] is not None for e in events):
            raise ValueError("Provider-owned events do not belong in maintenance journal")
        return events, []
    except (OSError, sqlite3.Error, ValueError):
        report_failure('activity.maintenance_updates', 'Activity evidence could not be read', 'Inspect the affected work item and its recorded activity.')
        return [], ["Maintenance history could not be read. Maintenance work may still have occurred."]


def current_activity(raw, transparency, journal, maintenance, errors=()):
    """Separate recorded status, live observation, and verified progress by source."""
    now = epoch(raw.get("generated_at"))
    by_id = {r["item_id"]: r for r in raw.get("items", [])}
    details = {r["item_id"]: r for r in transparency.get("items", [])}
    groups = {category: [] for category in (*CATEGORIES, "unclassified")}
    recent, records, notices = [], [], list(errors)
    recent_ids = set()
    terminal = {"Awaiting acceptance", "Completed", "Accepted", "Failed", "Abandoned", "Superseded"}

    def age(at):
        value = epoch(at)
        return now - value if now is not None and value is not None and value <= now else None

    def enrich(event, owner):
        at = event.get("occurred_at") or event.get("at")
        return {**event, "item_id": owner, "at": at, "age_seconds": age(at)}

    activities = [(item_id, item.get("title") or item_id, item, item.get("activity_updates", [])) for item_id, item in by_id.items()]
    for activity_id in sorted({r["activity_id"] for r in maintenance}):
        activities.append((activity_id, activity_id, {}, [r for r in maintenance if r["activity_id"] == activity_id]))
    for identity, title, item, events in activities:
        owner = item.get("item_id")
        detail = details.get(owner, {})
        category = item.get("work_category") if item else (events[-1]["category"] if events else None)
        category = category if category in CATEGORIES else "unclassified"
        issues = list(item.get("activity_errors", []))
        notices.extend(f"{identity}: {error}" for error in issues)
        valid = []
        for event in events:
            record = enrich(event, owner)
            record["evidence_refs"] = ["activity:" + event["event_id"]]
            records.append(record)
            if record["age_seconds"] is None:
                issues.append("An update has an invalid or future time; it is excluded from current evidence.")
            else:
                valid.append(record)
        valid.sort(key=lambda e: (epoch(e["at"]), e["event_id"]))
        updates = [e for e in valid if e["kind"] == "update"]
        observations = [e for e in valid if e["kind"] == "live_observation" and
                        (not item or e["execution_id"] in [*item.get("canonical_task_ids", []), item.get("canonical_execution_id")])]
        if any(e["kind"] == "live_observation" and e not in observations for e in valid):
            issues.append("The activity update refers to a different execution than the one assigned to this item.")
        timeline = [enrich(e, owner) for e in detail.get("timeline", []) if age(e.get("at")) is not None]
        # Starts, polling, provider status and decisions are not verified progress.
        progress = [e for e in timeline if e.get("stage") in {"verification", "testing", "test", "review", "delivery"}
                    and e.get("status") in {"passed", "accepted", "delivered"}]
        progress += [e for e in updates if e.get("verified_outcome")]
        progress.sort(key=lambda e: epoch(e["at"]))
        meaningful = updates + [e for e in timeline if e.get("stage") != "provider" and e.get("status") not in {"pending", "running", "unknown"}]
        meaningful.sort(key=lambda e: epoch(e["at"]))
        latest = meaningful[-1] if meaningful else None
        observation = observations[-1] if observations else None
        live_state = "unknown" if not observation else "stale" if observation["age_seconds"] > LIVE_SECONDS else observation["disposition"]
        if observation and any(e["at"] == observation["at"] and e["disposition"] != observation["disposition"] for e in observations):
            live_state = "conflicting"
            issues.append("Activity updates disagree about whether the agent is running. Its current status is unknown.")
        if live_state == "live" and item.get("stored_state") in terminal:
            issues.append("Activity was reported for an item marked finished. Check both records to determine its current status.")
        lifecycle = detail.get("lifecycle_context") or {}
        blocker = detail.get("blocker") or {}
        user_action = detail.get("user_action") or {}
        approval = detail.get("approval") or {}
        next_step = (updates[-1]["next_step"] if updates else None) or lifecycle.get("next_action") or blocker.get("next_action") or item.get("execution_next_action") or (user_action.get("question") if user_action.get("resolved") is not True else None)
        actions = []
        if item.get("stored_state") == "User Action Required" and user_action.get("resolved") is not True:
            actions.append({"kind": "Decision needed", "actor": "User", "text": user_action.get("question") or next_step or "Question not recorded", "evidence_refs": ["provider:" + owner]})
        if approval.get("status") == "pending" and approval.get("scope") != "historical":
            actions.append({"kind": "Delivery approval", "actor": approval.get("approver") or "User", "text": approval.get("action") or "Review the exact candidate before delivery", "evidence_refs": approval.get("evidence_refs", [])})
        if blocker.get("reason") and item.get("stored_state") not in terminal and not any(action["text"] == blocker["reason"] for action in actions):
            actions.append({"kind": "Waiting", "actor": blocker.get("owner") or "Owner unknown", "text": blocker["reason"], "evidence_refs": blocker.get("evidence_refs", [])})
        dependencies = [{"item_id": dependency, "state": by_id.get(dependency, {}).get("stored_state", "Unknown")}
                        for dependency in item.get("dependencies", [])]
        for incident in journal.get("incidents", []):
            if incident.get("item_id") == owner and owner and incident.get("state") != "resolved":
                actions.append({"kind": "Open incident", "actor": (incident.get("events") or [{}])[-1].get("actor", "Owner unknown"), "text": incident.get("cause"), "evidence_refs": ["journal:" + e["event_id"] for e in incident.get("events", [])]})
        outcomes = [e for e in timeline if e.get("stage") == "provider" and e.get("status") in terminal]
        for event in updates + progress + outcomes:
            event_key = (owner or identity, event.get("event_id"), event.get("evidence"), event.get("stage"), event.get("at")) if not isinstance(event.get("evidence"), list) else (owner or identity, event.get("event_id"))
            if event["age_seconds"] <= HISTORY_SECONDS and event_key not in recent_ids:
                recent_ids.add(event_key)
                recent.append({**event, "title": title})
        current = item.get("stored_state") in {"Starting", "Running", "Waiting", "Stalled", "Blocked", "User Action Required", "Awaiting Review"}
        if not item:
            current = bool(updates and updates[-1]["disposition"] not in {"completed", "failed", "abandonment", "rejection"})
        if item.get("stored_state") in {"Ready", "Waiting", "Holding"} and updates and updates[-1]["age_seconds"] <= HISTORY_SECONDS:
            current = True
        if not current and live_state != "live":
            continue
        groups[category].append({"activity_id": identity, "item_id": owner, "title": title,
            "recorded_state": item.get("stored_state"), "provider_observed_at": raw.get("generated_at") if item else None,
            "phase": updates[-1]["phase"] if updates else detail.get("activity", {}).get("step"),
            "latest": latest, "update_stale": latest is not None and latest["age_seconds"] > UPDATE_SECONDS,
            "live": {"state": live_state, "observation": observation}, "progress": progress[-1] if progress else None,
            "next_step": next_step, "actions": actions, "dependencies": dependencies, "issues": issues,
            "evidence_refs": ["provider:" + owner] if owner else []})
    for incident in journal.get("incidents", []):
        for event in incident.get("events", []):
            if event.get("kind") not in {"resolved", "decision", "action_result"}:
                continue
            row = enrich(event, incident.get("item_id"))
            if row["age_seconds"] is not None and row["age_seconds"] <= HISTORY_SECONDS:
                recent.append({**row, "title": incident.get("incident_id"), "evidence_refs": ["journal:" + event["event_id"]]})
    for entries in groups.values():
        entries.sort(key=lambda e: (not bool(e["actions"]), e["latest"]["age_seconds"] if e["latest"] else float("inf"), e["activity_id"]))
    recent.sort(key=lambda e: (e["age_seconds"], str(e.get("event_id", e.get("evidence", "")))))
    notices.extend(journal.get("errors", []))
    if raw.get("history", {}).get("truncated"):
        notices.append("Source history is truncated; recent history may be incomplete.")
    return {"groups": groups, "recent": recent, "records": records, "notices": notices,
            "live_seconds": LIVE_SECONDS, "update_seconds": UPDATE_SECONDS, "history_seconds": HISTORY_SECONDS}
