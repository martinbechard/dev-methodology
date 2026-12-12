"""Loopback-only, read-only presentation of normalized execution evidence."""
from __future__ import annotations

import json
import hashlib
import re
import socket
import sqlite3
from concurrent.futures import Future
from contextlib import closing
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from .notifications import NotificationStore, notification_scope, report_failure, resolve_failure

ASSETS = {"/": ("react.html", "text/html; charset=utf-8"),
          "/react": ("react.html", "text/html; charset=utf-8"),
          "/react.html": ("react.html", "text/html; charset=utf-8"),
          "/legacy": ("index.html", "text/html; charset=utf-8"),
          "/legacy.html": ("index.html", "text/html; charset=utf-8"),
          "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
          "/dashboard.js": ("dashboard.js", "text/javascript; charset=utf-8"),
          "/react-dashboard.js": ("react-dashboard.js", "text/javascript; charset=utf-8"),
          "/react-dashboard.css": ("react-dashboard.css", "text/css; charset=utf-8")}
ASSETS.update({"/live-monitor.js": ("live-monitor.js", "text/javascript; charset=utf-8"),
               "/live-monitor.css": ("live-monitor.css", "text/css; charset=utf-8")})
REPORT_FIELDS = {"report_id", "created_at", "data_fingerprint", "summary", "findings", "improvements"}
ESTIMATE_FIELDS = {"item_id", "provider_revision", "created_at", "baseline_kind", "complexity",
                   "generated_tokens", "autonomous_turns", "confidence", "assumptions"}
# These fields are never part of the dashboard's disclosure contract, at any depth.
PRIVATE_FIELDS = {"path", "source_repo", "state_dir", "state_dirs", "analytics_dir", "prompt",
                  "prompts", "source", "stdout", "stderr", "raw", "auth", "authorization", "api_key",
                  "access_token", "refresh_token", "environment", "env", "log", "logs"}
_APP_USAGE_COLLECTORS = {}
_EXECUTION_USAGE_COLLECTORS = {}
_ITEM_USAGE_COLLECTORS = {}


def _public(value):
    if isinstance(value, dict):
        if "code" in value and "detail" in value:
            # Source diagnostics can contain arbitrary OS paths. Publish the issue
            # class; raw diagnostics remain in the local analytics evidence.
            code = str(value["code"])
            return {"code": code, "detail": code.replace("_", " ").capitalize(),
                    **{key: _public(value[key]) for key in ("item_id", "affected_items", "evidence_refs", "message", "action") if key in value}}
        return {k: _public(v) for k, v in value.items() if k not in PRIVATE_FIELDS}
    if isinstance(value, list):
        return [_public(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r"(?:/Users/|/home/|/private/|/tmp/|[A-Za-z]:\\)[^\s;,]+", "[local path]", value)
        return re.sub(r"(?i)(?:bearer\s+\S+|(?:token|password|secret|api[_-]?key)\s*[:=]\s*\S+)", "[redacted]", value)
    return value


def _records(directory: Path, fields: set[str]) -> tuple[list[dict], int]:
    records, skipped = [], 0
    if directory.is_symlink():
        return records, 1
    for path in sorted(directory.glob("*.json"))[-200:]:
        try:
            if path.is_symlink() or path.stat().st_size > 2_000_000:
                raise ValueError("Unsafe report")
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("Expected report object")
            records.append(_public({key: value[key] for key in fields if key in value}))
        except (OSError, ValueError, UnicodeError):
            report_failure('reports.read', 'Some saved reports could not be read', 'Check report files in the dashboard analytics storage.')
            skipped += 1
    return sorted(records, key=lambda record: str(record.get("created_at", "")), reverse=True), skipped


def _apply_dispatch_status(repository, state_dir, items):
    """Apply the runner's decision only to the exact Ready version it examined."""
    from .file_work_item_provider import material_revision

    if state_dir is None:
        return
    database = Path(state_dir) / "dispatch-receipts.sqlite3"
    if not database.is_file():
        return
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for item in items:
            if item["effective_state"] != "Ready" or not item["eligible"]:
                continue
            revision = item.get("dispatch_revision")
            if revision is None:
                try:
                    revision = material_revision((repository / item["path"]).read_text())
                except FileNotFoundError:
                    continue
            row = db.execute("SELECT state, detail FROM receipts WHERE action='ready' AND item=? AND evidence=?",
                             (item["item_id"], revision)).fetchone()
            if not row or row[0] in {"pending", "stopped"}:
                continue
            if row[0] == "finished" and row[1] in {"excluded", "preparation_refused"}:
                status = "Blocked"
            elif row[0] == "started":
                interrupted = db.execute(
                    "SELECT 1 FROM receipts WHERE action='reconcile' AND item=? AND evidence=?",
                    (item["item_id"], f"Interrupted ready {revision} {row[1] or ''}"),
                ).fetchone()
                status = "Awaiting status update" if interrupted else "Starting"
            else:
                status = "Awaiting status update"
            item.update(effective_state=status, eligible=False)


class BacklogUnavailable(ValueError):
    """The tracker could not return an authoritative inventory."""


def dashboard_snapshot(source_repo: Path, state_dirs: list[Path], analytics_dir: Path,
                       collector: Callable | None = None, *, scheduling: Callable | None = None,
                       decisions=None, delivery_actions=None, work_item_provider=None,
                       dispatch_state_dir=None, runtime=None, operational_timezone="UTC", previous_usage=None,
                       defer_usage: Callable[[dict, dict], None] | None = None) -> dict:
    """Project recorded workflow evidence into a read-only browser contract."""
    from .work_item_provider import configured_provider
    work_item_provider = work_item_provider or configured_provider(source_repo)
    if collector is None:
        from .analytics import collect_snapshot
        collector = lambda repo, states: collect_snapshot(repo, states, work_item_provider=work_item_provider)
    draft_states = [path.parent for path in (analytics_dir / "drafts").glob("*/effects.sqlite")]
    context_states = [path.parent for root in state_dirs for path in Path(root).glob("decision-context/*/runtime/effects.sqlite")]
    raw = collector(source_repo, list(dict.fromkeys([*state_dirs, *draft_states, *context_states])))
    if raw.get("inventory_unavailable"):
        raise BacklogUnavailable("The work-item tracker could not read the backlog.")
    # The status dashboard reports the provider's persisted lifecycle. Dependency
    # eligibility and execution observations remain separate facts.
    for item in raw.get("items", []):
        item["effective_state"] = item.get("stored_state", "Unknown")
    if scheduling is not None:
        raw = {**raw, "scheduling": scheduling()}
    item_fields = {"item_id", "title", "revision", "stored_state", "effective_state", "type",
                   "resumption", "completion", "active", "eligible", "dependencies", "causal_items",
                   "dependency_reason", "dependency_next_action", "dependency_blocker",
                   "dependency_blockers", "dependency_diagnostics", "created_at", "updated_at",
                   "date_provenance", "priority", "priority_rank", "acceptance",
                   "delivery_satisfied", "historical_delivery", "originating_work_item",
                   "item_budget", "prework_estimate", "budget_phase"}
    execution_fields = {"op_id", "session_id", "role", "item_id", "scope", "model", "effort", "evidence_kind", "activity",
                        "started_unix", "finished_unix", "status", "fixture", "evidence_kind", "activity", "source_repository_match", "usage", "turns",
                        "coverage_issues"}
    history = raw.get("history", {})
    coverage = dict(raw.get("coverage", {}))
    attributed = []
    for issue in coverage.get("issues", []):
        origin = issue.get("source")
        affected, refs = set(), set()
        for item in raw.get("items", []):
            if origin and origin in work_item_provider.issue_sources(item):
                affected.add(item["item_id"])
                refs.add("provider:" + item["item_id"])
        exact_ops = [row for row in raw.get("executions", []) if row.get("op_id") == issue.get("detail")]
        for execution in exact_ops or raw.get("executions", []):
            if origin and origin in execution.get("source", []) and execution.get("source_repository_match") is True and execution.get("fixture") is False and execution.get("evidence_kind") == "live":
                if execution.get("item_id"):
                    affected.add(execution["item_id"])
                if isinstance(execution.get("op_id"), str):
                    refs.add("execution:" + hashlib.sha256(execution["op_id"].encode()).hexdigest())
        attributed.append({**issue, "affected_items": sorted(affected), "evidence_refs": sorted(refs)})
    raw = {**raw, "coverage": {**coverage, "issues": attributed}}
    snapshot = _public({
        key: raw[key] for key in ("schema_version", "generated_at", "totals", "coverage") if key in raw
    })
    snapshot["work_item_provider"] = {"type": work_item_provider.kind, "capabilities": sorted(work_item_provider.capabilities)}
    if decisions is not None:
        snapshot["decisions"] = _public(decisions.observe(raw.get("items", [])))
    if delivery_actions is not None:
        snapshot["delivery_actions"] = _public(delivery_actions.observe(raw.get("items", [])))
    from .source_evidence import measurement_coverage
    snapshot["items"] = []
    for row in raw.get("items", []):
        snapshot["items"].append(_public({
            **{key: row[key] for key in item_fields if key in row},
            "source_evidence": work_item_provider.source_evidence(row, raw.get("items", []), raw.get("generated_at"))
                if "source_evidence" in work_item_provider.capabilities else {"coverage_gaps": ["Source evidence is not supported by this provider."]},
            "measurement_coverage": measurement_coverage(raw, row["item_id"], state_dirs),
        }))
    from .blockages import read_history
    snapshot["blockages"] = _public(read_history(analytics_dir))
    snapshot["executions"] = [_public({key: row[key] for key in execution_fields if key in row})
                              for row in raw.get("executions", [])]
    for row in snapshot["executions"]:
        if row.get("source_repository_match") is True and row.get("fixture") is False and row.get("evidence_kind") == "live" and isinstance(row.get("op_id"), str):
            row["evidence_ref"] = "execution:" + hashlib.sha256(row["op_id"].encode()).hexdigest()
    snapshot["history"] = {
        "provider": [{key: row[key] for key in ("commit", "committed_unix", "item_id", "status", "change")
                      if key in row} for row in history.get("provider", [])],
        "executions": [_public({key: row[key] for key in execution_fields if key in row})
                       for row in history.get("executions", [])],
        **{key: history[key] for key in ("head", "limit", "truncated") if key in history},
    }
    from .flow import flow_snapshot
    from .transparency import transparency_snapshot
    snapshot["flow"] = _public(flow_snapshot(raw))
    snapshot["transparency"] = _public(transparency_snapshot(
        source_repo, state_dirs, analytics_dir, raw))
    from .activity import current_activity, maintenance_updates
    maintenance, activity_errors = maintenance_updates(analytics_dir)
    snapshot["now"] = _public(current_activity(raw, snapshot["transparency"], snapshot["blockages"], maintenance, activity_errors))
    from .usage import AppServerUsageCollector, build_usage_projection
    key = str(Path(source_repo).resolve())
    usage_collector = _APP_USAGE_COLLECTORS.setdefault(key, AppServerUsageCollector(source_repo))
    try:
        app_usage = usage_collector.collect()
        resolve_failure("usage.collection")
    except Exception as error:
        report_failure("usage.collection", "Usage refresh failed",
                       "Backlog data remains current. Check the usage collector before relying on usage totals.", error)
        app_usage = {"records": [], "sources": [{"source_id": "app:collection", "result": "failed",
            "last_attempt": raw.get("generated_at"), "last_success": None,
            "failure": "Usage collection failed; backlog collection continued.", "eligibility_unknown": True}]}
    snapshot["usage"] = _public(build_usage_projection(
        source_repo, raw, snapshot["transparency"], app_usage))
    if previous_usage:
        from .usage import retain_failed_sources
        snapshot["usage"] = retain_failed_sources(previous_usage, snapshot["usage"])
    from .execution_usage import ExecutionUsageCollector
    execution_collector = _EXECUTION_USAGE_COLLECTORS.setdefault(key, ExecutionUsageCollector())
    snapshot["live_usage"] = _public(execution_collector.collect(runtime, app_usage))
    for name, fields in (("reports", REPORT_FIELDS), ("estimates", ESTIMATE_FIELDS),
                         ("improvements", {"item_id", "title", "status", "created_at", "proposal", "test_plan", "report_id",
                                           "candidate_sha", "test_result", "review_result", "diff"})):
        records, skipped = _records(analytics_dir / name, fields)
        snapshot[name] = records
        if skipped:
            snapshot.setdefault("dashboard_notices", []).append(f"{skipped} unreadable {name} record(s) omitted.")
    schedule_path = analytics_dir / "schedule.json"
    if schedule_path.is_file() and not schedule_path.is_symlink() and schedule_path.stat().st_size < 4000:
        try:
            schedule = json.loads(schedule_path.read_text())
            snapshot["schedule"] = {key: schedule[key] for key in ("name", "cadence_hours", "on_unchanged", "draft_policy") if key in schedule}
        except (ValueError, OSError):
            report_failure('schedule.metadata', 'Schedule details could not be read', 'Check the dashboard schedule metadata.')
            snapshot.setdefault("dashboard_notices", []).append("Schedule metadata is unavailable.")
    usage_inputs = {"usage": snapshot["usage"], "items": raw.get("items", [])}
    if defer_usage is not None:
        defer_usage(usage_inputs, app_usage)
        return snapshot
    observation = _dependent_usage(source_repo, analytics_dir, operational_timezone, usage_inputs, app_usage, runtime)
    return _attach_dependent_usage(snapshot, observation)


def _dependent_usage(source_repo, analytics_dir, operational_timezone, snapshot, app_usage, runtime):
    """Collect the operational projection and its dependent item measurements together."""
    from .operational_usage import OperationalUsageCollector
    operational_collector = None
    retained_item_records = []
    failed = False
    try:
        operational_collector = OperationalUsageCollector(source_repo, analytics_dir, operational_timezone)
        projection, retained_item_records, failed = operational_collector.observe(usage=snapshot["usage"])
        projection = _public(projection)
        if not failed:
            resolve_failure("operational_usage.collection")
    except Exception as error:
        report_failure("operational_usage.collection", "Operational usage refresh failed",
                       "Check operational usage storage and the reporting timezone.", error)
        failed = True
        projection = {"coverage": "unavailable", "source_failed": True,
            "today": datetime.now(timezone.utc).astimezone(operational_collector.zone).date().isoformat() if operational_collector else None,
            "events": [], "days": [], "timezone": operational_timezone}
    from .item_usage import ItemUsageCollector
    item_key = (str(source_repo.resolve()), str(analytics_dir.resolve()))
    item_collector = _ITEM_USAGE_COLLECTORS.setdefault(item_key, ItemUsageCollector(
        repository=source_repo, directory=analytics_dir, verify_admissions=True))
    try:
        verified_handoffs = {}
        item_usage = _public(item_collector.collect(
            snapshot["items"], snapshot["usage"], app_usage, runtime, retained_item_records,
            verified_handoffs=verified_handoffs,
        ))
        from .item_budget import evaluate_projection
        usage_by_item = {row["item_id"]: row for row in item_usage}
        turns = item_collector.turn_records()
        budgets = {
            item["item_id"]: (_budget_inputs(item), _public(evaluate_projection(
                item, usage_by_item.get(item["item_id"]), turns, verified_handoffs.get(item["item_id"]),
            )))
            for item in snapshot["items"]
        }
        resolve_failure("item_usage.collection")
    except (OSError, sqlite3.Error, ValueError) as error:
        report_failure("item_usage.collection", "Item usage history could not be read",
                       "Check the dashboard usage storage. Backlog status is unaffected.", error)
        failed = True
        item_usage, budgets = [], {}
    return {
        "projection": projection, "item_usage": item_usage, "budgets": budgets,
        "item_revisions": {item["item_id"]: item.get("revision") for item in snapshot["items"]},
        "failed": failed, "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def _budget_inputs(item):
    return (_public(item.get("item_budget")), _public(item.get("budget_phase")),
            (item.get("resumption") or {}).get("recorded_at"))


def _attach_dependent_usage(snapshot, observation):
    budgets = observation["budgets"]
    item_revisions = {item["item_id"]: item.get("revision") for item in snapshot["items"]}
    observed_revisions = observation.get("item_revisions", item_revisions)
    return {
        **snapshot,
        "operational_usage": observation["projection"],
        "item_usage": [row for row in observation["item_usage"]
                       if row["item_id"] in item_revisions
                       and (row.get("history_coverage") != "complete"
                            or observed_revisions.get(row["item_id"]) == item_revisions[row["item_id"]])],
        "items": [
            {**item, "budget_economics": budgets[item["item_id"]][1]}
            if item["item_id"] in budgets and budgets[item["item_id"]][0] == _budget_inputs(item)
            and observed_revisions.get(item["item_id"]) == item_revisions[item["item_id"]] else item
            for item in snapshot["items"]
        ],
    }


# Receipt disclosure is deliberately narrower than the ledger. Prompts, command
# output and runtime configuration are not needed to explain a recorded gate.
RECEIPT_FACTS = {"verdict", "status", "candidate_sha", "base_sha", "integrated_sha", "integration_sha", "strategy", "target",
                 "approved", "returncode", "passed", "reason", "summary", "session_id",
                 "review_session_id", "item_id", "attempt", "approver", "approved_by",
                 "approved_at", "reviewed_sha", "commit", "head", "tests_passed"}
RECEIPT_GROUPS = {"result", "review", "test", "tests", "source_checks", "integration",
                  "integration_checks", "integration_test", "mapping", "delivery", "gates", "checks"}


def _receipt_facts(value, depth=0):
    if not isinstance(value, dict) or depth > 5:
        return {}
    result = {}
    for key, entry in value.items():
        if key in RECEIPT_FACTS and isinstance(entry, (str, int, float, bool, type(None))):
            result[key] = _public(entry[:2000] if isinstance(entry, str) else entry)
        elif key in RECEIPT_GROUPS and isinstance(entry, dict):
            result[key] = _receipt_facts(entry, depth + 1)
            if key == "mapping" and isinstance(entry.get("source"), str) and re.fullmatch(r"[0-9a-f]{40}", entry["source"]):
                result[key]["source_commit"] = entry["source"]
        elif key in RECEIPT_GROUPS and isinstance(entry, list):
            result[key] = [_receipt_facts(row, depth + 1) for row in entry[:100] if isinstance(row, dict)]
    return result


def evidence_detail(snapshot, reference, item_id, source_repo, state_dirs, *, work_item_provider=None):
    """Resolve a displayed reference, never a client-supplied file location."""
    items = snapshot.get("transparency", {}).get("items", [])
    if item_id and not any(row.get("item_id") == item_id for row in items):
        return None
    from .work_item_provider import configured_provider
    work_item_provider = work_item_provider or configured_provider(source_repo)
    if "artifacts" in work_item_provider.capabilities:
        detail = work_item_provider.artifact_detail(snapshot, reference, item_id, _public)
        if detail is not None:
            return detail
    if reference == 'screenshots' and item_id and 'screenshots' in work_item_provider.capabilities:
        bundle = work_item_provider.screenshot_gallery(item_id)
        if bundle is None:
            return None
        from urllib.parse import urlencode
        return {'reference': reference, 'item_id': item_id, 'kind': 'screenshots',
                'title': 'Screenshots for ' + item_id,
                'content': {'state': bundle['state'], 'reason': _public(bundle.get('reason', '')),
                            'images': [{'caption': entry['scenario'], 'viewport': entry['viewport'],
                                        'viewport_name': entry['viewport_name'],
                                        'url': '/api/screenshot?' + urlencode({'item_id': item_id, 'index': i})}
                                       for i, entry in enumerate(bundle['images'])]}}
    matches = []

    def add(record, owner):
        if item_id and owner != item_id:
            return
        refs = record.get("evidence", [])
        refs = [refs] if isinstance(refs, str) else list(refs) if isinstance(refs, list) else []
        refs += record.get("evidence_refs", []) if isinstance(record.get("evidence_refs"), list) else []
        if reference in refs:
            matches.append({"item_id": owner, **record})

    for item in items:
        for key in ("activity", "last_execution", "operational_observation", "blocker", "approval", "user_action"):
            if isinstance(item.get(key), dict):
                add(item[key], item["item_id"])
        for issue in item.get("coverage_issues", []):
            add(issue, item["item_id"])
        if reference == "provider:" + item["item_id"]:
            add({"evidence": reference, "provider_state": item.get("provider_state"),
                 "blocker": item.get("blocker"), "user_action": item.get("user_action"),
                 "record": next((row for row in snapshot.get("items", []) if row.get("item_id") == item["item_id"]), {}),
                 "coverage": [issue for issue in snapshot.get("coverage", {}).get("issues", []) if item["item_id"] in issue.get("affected_items", [])]}, item["item_id"])
        for event in item.get("timeline", []):
            add(event, item["item_id"])
    for record in snapshot.get("now", {}).get("records", []):
        add(record, record.get("item_id"))
    for row in snapshot.get("executions", []):
        if row.get("evidence_ref") == reference and row.get("source_repository_match") is True and row.get("fixture") is False and row.get("evidence_kind") == "live":
            add({**row, "evidence": reference}, row.get("item_id"))
    for row in snapshot.get("usage", {}).get("records", []):
        if row.get("evidence_ref") == reference:
            add({**row, "evidence": reference}, row.get("item_id"))
    for incident in snapshot.get("blockages", {}).get("incidents", []):
        for event in incident.get("events", []):
            if reference == "journal:" + str(event.get("event_id")):
                add({**event, "evidence": reference}, incident.get("item_id"))
            add(event, incident.get("item_id"))
    # An unknown reference never triggers a ledger, Git or filesystem lookup.
    if not matches:
        return None
    content = {"records": _public(matches)}
    known_refs = {}
    def remember(ref, owner):
        known_refs.setdefault(ref, set()).add(owner)
    for row in items:
        remember("provider:" + row["item_id"], row["item_id"])
    for row in items:
        for event in row.get("timeline", []):
            for ref in event.get("evidence_refs", []):
                remember(ref, row["item_id"])
            if isinstance(event.get("evidence"), str):
                remember(event["evidence"], row["item_id"])
    for event in snapshot.get("now", {}).get("records", []):
        remember("activity:" + event["event_id"], event.get("item_id"))
    for row in snapshot.get("executions", []):
        if row.get("evidence_ref"):
            remember(row["evidence_ref"], row.get("item_id"))
    for incident in snapshot.get("blockages", {}).get("incidents", []):
        for event in incident.get("events", []):
            remember("journal:" + event["event_id"], incident.get("item_id"))
    supporting = sorted({ref for record in matches for ref in (record.get("evidence", []) if isinstance(record.get("evidence"), list) else []) if isinstance(ref, str) and ref != reference})
    content["supporting_references"] = [{"reference": ref, "available": ref in known_refs,
                                          "item_id": item_id if item_id in known_refs.get(ref, set()) else next(iter(known_refs[ref])) if len(known_refs.get(ref, set())) == 1 else None,
                                          "url": ref if re.match(r"^https?://[^\s]+$", ref) else None}
                                         for ref in supporting]
    kind = reference.split(":", 1)[0]
    if kind == "effect":
        from .transparency import _ledger
        receipts = []
        for supplied in state_dirs:
            supplied = Path(supplied).resolve()
            candidates = [supplied / "effects.sqlite"] if (supplied / "effects.sqlite").exists() else supplied.rglob("effects.sqlite")
            for path in candidates:
                if path.is_symlink() or not path.resolve().is_relative_to(supplied):
                    continue
                rows, runs = _ledger(path.parent, [])
                for row in rows:
                    if row["evidence"] != reference or (item_id and row["item_id"] != item_id):
                        continue
                    config = runs.get(row["run"], {}).get("config", {})
                    repo = config.get("source_repo")
                    if config.get("mode") == "fixture" or not isinstance(repo, str) or Path(repo).resolve() != Path(source_repo).resolve():
                        continue
                    receipts.append({"run_id": row["run"], "item_id": row["item_id"], "attempt": row["attempt"],
                                     "stage": row["name"], "pending": row["pending"],
                                     "started_unix": row["started_unix"], "finished_unix": row["finished_unix"],
                                     "facts": _receipt_facts(row["receipt"])})
        content["receipts"] = receipts
    elif kind == "execution":
        content["executions"] = [row for row in snapshot.get("executions", [])
                                 if "execution:" + hashlib.sha256(str(row.get("op_id")).encode()).hexdigest() == reference
                                 and (not item_id or row.get("item_id") == item_id)
                                 and row.get("source_repository_match") is True
                                 and row.get("fixture") is False and row.get("evidence_kind") == "live"]
    elif kind == "app-turn":
        content["turns"] = [row for row in snapshot.get("usage", {}).get("records", [])
                            if row.get("evidence_ref") == reference
                            and (not item_id or row.get("item_id") == item_id)]
    elif kind == "commit":
        content["changes"] = [row for row in snapshot.get("history", {}).get("provider", [])
                              if "commit:" + str(row.get("commit")) == reference
                              and (not item_id or row.get("item_id") == item_id)]
    return {"reference": reference, "item_id": item_id or None, "kind": kind,
            "title": {"effect": "Recorded workflow result", "journal": "Coordinator record",
                      "execution": "Recorded execution", "app-turn": "Recorded App Server turn",
                      "commit": "Backlog state change"}.get(kind, "Recorded evidence"),
            "content": content, "coverage": "Recorded facts; private prompts, credentials and command output are excluded."}


def create_dashboard_server(source_repo: Path, state_dirs: list[Path], analytics_dir: Path,
                            host: str = "127.0.0.1", port: int = 8767,
                            *, collector: Callable | None = None, scheduling: Callable | None = None,
                            decision_command=None, context_config=None, context_worker_factory=None, scheduling_control_state_dir: Path | None = None,
                            work_item_provider=None, provider_settings=None, operational_timezone="UTC") -> ThreadingHTTPServer:
    """Create a server for foreground serving or controlled embedding in tests."""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Dashboard must bind to 127.0.0.1, localhost, or ::1")
    assets = Path(__file__).parent / "static"
    from .live_monitor import LiveMonitor, ActivityChanges
    from .decisions import DecisionBridge, DeliveryActionBridge
    from .scheduling_control import SchedulingControlBridge, SchedulingControlError
    from .work_item_provider import configured_provider
    work_item_provider = work_item_provider or configured_provider(source_repo, provider_settings)
    decisions = DecisionBridge(source_repo, decision_command, work_item_provider=work_item_provider) if decision_command else None
    delivery_actions = DeliveryActionBridge(source_repo, decision_command, work_item_provider=work_item_provider) if decision_command else None
    from .decision_context import ContextBridge
    context = ContextBridge(decisions, context_config, deliveries=delivery_actions,
                            **({"worker_factory": context_worker_factory} if context_worker_factory else {})) if decisions and context_config else None
    scheduling_control = SchedulingControlBridge(scheduling_control_state_dir)
    live_monitor = LiveMonitor(source_repo, scheduling_control_state_dir, work_item_provider=work_item_provider)
    control_live_monitor = LiveMonitor(source_repo, scheduling_control_state_dir, current_only=True, work_item_provider=work_item_provider) if scheduling_control_state_dir else live_monitor
    activity_changes = ActivityChanges(source_repo)
    notifications = NotificationStore(analytics_dir)
    history_path = source_repo / ".agent-ops" / "backlog-chat-history.json"
    submission_directory = source_repo / ".agent-ops" / "dashboard-submissions"
    snapshot_lock = threading.Lock()
    cached_snapshot = None
    cached_usage_inputs = None
    cached_live = None
    collected_at = float("-inf")
    usage_future: Future | None = None
    last_usage = None
    last_success = None
    usage_completed_at = float("-inf")
    bodies = {}

    def remember_usage_inputs(usage_inputs, app_usage):
        nonlocal cached_usage_inputs
        cached_usage_inputs = usage_inputs, app_usage

    def snapshot_value(*, interactive=False):
        nonlocal cached_snapshot, cached_live, collected_at, usage_future, last_usage, last_success, usage_completed_at
        with snapshot_lock:
            if usage_future is not None and usage_future.done():
                last_usage, usage_completed_at = usage_future.result()
                if not last_usage["failed"]:
                    last_success = last_usage
                usage_future = None
                bodies.clear()
            refresh_backlog = cached_snapshot is None or time.monotonic() - collected_at >= 15
            if refresh_backlog:
                live = live_monitor.snapshot()
                value = dashboard_snapshot(source_repo, state_dirs, analytics_dir, collector,
                                           scheduling=None if live.get("available") else scheduling,
                                           decisions=decisions, delivery_actions=delivery_actions,
                                           work_item_provider=work_item_provider,
                                           dispatch_state_dir=scheduling_control_state_dir, runtime=live,
                                           operational_timezone=operational_timezone,
                                           previous_usage=cached_snapshot.get("usage") if cached_snapshot else None,
                                           defer_usage=remember_usage_inputs)
                if decisions is not None:
                    value["decisions"]["context_enabled"] = context is not None
                if live.get("available"):
                    value["transparency"]["queue"] = {"producer": "agentic-harness"}
                value["runtime"] = _public(live)
                value["scheduling_control"] = _public(scheduling_control.observe(control_live_monitor.snapshot()))
                cached_snapshot, cached_live, collected_at = value, live, time.monotonic()
                bodies.clear()
            value = cached_snapshot
            if usage_future is None and (refresh_backlog or time.monotonic() - usage_completed_at >= 15):
                usage_future = Future()
                threading.Thread(
                    target=observe_usage, args=(usage_future, *cached_usage_inputs, cached_live),
                    name="dashboard-operational-usage", daemon=True,
                ).start()
            observation_state = usage_future, last_usage, last_success
        return value, *usage_state(*observation_state, interactive=interactive)

    def usage_state(future, latest, successful, *, interactive):
        if future is not None and not interactive:
            latest, _completed_at = future.result()
            if not latest["failed"]:
                successful = latest
            future = None
        return future is not None, latest, successful

    def observe_usage(future, value, app_usage, live):
        with notification_scope(notifications):
            try:
                observation = _dependent_usage(
                    source_repo, analytics_dir, operational_timezone, value, app_usage, live)
            except Exception as error:
                report_failure("operational_usage.collection", "Operational usage refresh failed",
                               "Check operational usage storage and the reporting timezone.", error)
                observation = {
                    "projection": {"coverage": "unavailable", "source_failed": True,
                                   "today": None, "events": [], "days": [], "timezone": operational_timezone},
                    "item_usage": [], "budgets": {}, "failed": True,
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                }
            future.set_result((observation, time.monotonic()))

    def render_snapshot(value, pending, latest, successful, interactive):
        # A failed first refresh can still contain measured rows from healthy sources.
        observation = successful or latest
        if observation is not None:
            value = _attach_dependent_usage(value, observation)
            if successful and latest and latest["failed"]:
                from .operational_usage import retain_failed_projection
                failure = {**latest["projection"], "coverage": "unavailable", "source_failed": True}
                previous = successful["projection"]
                value["operational_usage"] = (
                    retain_failed_projection(previous, failure) if previous["events"]
                    else {**previous, "today": failure["today"], "coverage": "partial", "source_failed": True}
                )
        elif not interactive:
            value = {**value, "operational_usage": {
                "coverage": "unavailable", "today": None, "events": [], "days": [],
                "timezone": operational_timezone,
            }, "item_usage": []}
        if interactive:
            status = "failed" if latest and latest["failed"] else "ready" if successful else "pending"
            value = {**value, "usage_refresh": {
                "status": status,
                "refreshing": pending,
                "last_success_at": successful["observed_at"] if successful else None,
            }}
        return value

    def snapshot_body(*, interactive=False):
        value, pending, latest, successful = snapshot_value(interactive=interactive)
        key = (interactive, pending, latest["observed_at"] if latest else None)
        with snapshot_lock:
            body = bodies.get(key) if value is cached_snapshot else None
        if body is None:
            body = json.dumps(render_snapshot(value, pending, latest, successful, interactive),
                              allow_nan=False).encode("utf-8")
            with snapshot_lock:
                if value is cached_snapshot:
                    bodies[key] = body
        resolve_failure("snapshot.collection")
        return body

    class Handler(BaseHTTPRequestHandler):
        def handle(self):
            with notification_scope(notifications):
                try:
                    super().handle()
                except (BrokenPipeError, ConnectionResetError):
                    # A closed browser connection is normal cancellation, not a service failure.
                    pass
                except Exception as error:
                    report_failure("http.request", "Dashboard request could not be completed",
                                   "Retry the action and inspect the dashboard service.", error)
                    raise

        def log_message(self, format, *args):
            # No request URLs, local paths, or untrusted header values in terminal logs.
            pass

        def _reply(self, code, body, content_type="application/json; charset=utf-8", *, notification_source=None):
            # Keep acknowledgement and definite rejection available after the submitting
            # document disappears. This does not replay or infer a provider mutation.
            submission = self.headers.get("X-Item-Submission", "")
            if (self.command == "POST" and self.path in {"/api/decisions", "/api/delivery-actions"}
                    and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", submission)
                    and self._trusted() and self.headers.get("Origin")):
                try:
                    submission_directory.mkdir(parents=True, exist_ok=True)
                    receipt = {"http_status": code, "result": json.loads(body)}
                    with tempfile.NamedTemporaryFile(mode="w", dir=submission_directory, delete=False) as stream:
                        json.dump(receipt, stream)
                        temporary = Path(stream.name)
                    temporary.replace(submission_directory / (submission + ".json"))
                except (OSError, ValueError):
                    # The bridge retains the exact submission-to-job mapping. Do not
                    # replace a known acknowledgement with an uncertain failure.
                    pass
            self.send_response(code)
            if notification_source:
                self.send_header("X-Notification-Source", notification_source)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _trusted(self):
            hosts = self.headers.get_all("Host", [])
            origins = self.headers.get_all("Origin", [])
            actual_port = self.server.server_address[1]
            allowed = {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}", f"[::1]:{actual_port}"}
            if len(hosts) != 1 or hosts[0] not in allowed:
                return False
            if origins and (len(origins) != 1 or origins[0] != f"http://{hosts[0]}"):
                return False
            return self.headers.get("Sec-Fetch-Site", "none") in {"none", "same-origin"}

        def do_GET(self):
            nonlocal collected_at
            if not self._trusted():
                self._reply(403, b'{"error":"Local same-origin requests only"}')
                return
            target = urlsplit(self.path)
            interactive = target.path == "/api/snapshot" and target.query == "view=interactive"
            if target.scheme or target.netloc or target.fragment or (
                target.query and not interactive and target.path not in {"/api/evidence", "/api/screenshot"}
            ):
                self._reply(404, b'{"error":"Not found"}')
                return
            if target.path in {"/api/health", "/health"}:
                self._reply(200, json.dumps({"status":"ok",
                    "read_only":decisions is None and delivery_actions is None and scheduling_control.control_dir is None,
                    "scheduling_control":scheduling_control.control_dir is not None}).encode())
            elif target.path == "/api/harness/chat-history":
                try:
                    try:
                        visible = json.loads(history_path.read_text())
                    except FileNotFoundError:
                        visible = False
                    if type(visible) is not bool:
                        raise ValueError("Invalid chat history setting")
                    self._reply(200, json.dumps({"visible": visible, "editable": scheduling_control.control_dir is not None}).encode())
                except (ValueError, OSError):
                    self._reply(503, b'{"error":"Chat history setting could not be read"}')
            elif target.path == "/api/notifications":
                try:
                    feed = notifications.snapshot()
                except sqlite3.Error as error:
                    report_failure("notifications.storage", "Notification history could not be read",
                                   "Check dashboard storage permissions.", error)
                    feed = notifications.snapshot()
                self._reply(200, json.dumps(feed).encode())
            elif target.path == "/api/screenshot":
                try:
                    query = parse_qs(target.query, strict_parsing=True, max_num_fields=2)
                    if (set(query) != {'item_id', 'index'} or any(len(v) != 1 for v in query.values())
                            or not re.fullmatch(r'[0-9]{1,3}', query['index'][0])
                            or len(query['item_id'][0]) > 200
                            or 'screenshots' not in work_item_provider.capabilities):
                        raise ValueError('Invalid screenshot request')
                    data = work_item_provider.screenshot_image(query['item_id'][0], int(query['index'][0]))
                    if data is None:
                        self._reply(404, b'{"error":"Screenshot is unavailable"}')
                    else:
                        self._reply(200, data, 'image/png')
                except (OSError, ValueError):
                    self._reply(404, b'{"error":"Screenshot is unavailable; refresh the item"}')
            elif target.path == "/api/evidence":
                try:
                    query = parse_qs(target.query, strict_parsing=True, max_num_fields=2)
                    if set(query) - {"ref", "item_id"} or len(query.get("ref", [])) != 1 or any(len(v) != 1 for v in query.values()):
                        raise ValueError("Invalid reference request")
                    reference, item_id = query["ref"][0], query.get("item_id", [""])[0]
                    if len(reference) > 6000 or len(item_id) > 200:
                        raise ValueError("Invalid reference request")
                except ValueError:
                    report_failure('evidence.request', 'Evidence request was rejected', 'Select a current evidence reference and retry.')
                    self._reply(400, b'{"error":"Select one evidence reference and item"}', notification_source="evidence.request")
                    return
                try:
                    detail = evidence_detail(render_snapshot(*snapshot_value(interactive=True), True), reference, item_id,
                                             source_repo, state_dirs, work_item_provider=work_item_provider)
                    if detail is None:
                        self._reply(404, b'{"error":"Evidence is not present for this item in the current snapshot"}')
                    else:
                        self._reply(200, json.dumps(detail, allow_nan=False).encode("utf-8"))
                except Exception:
                    report_failure('evidence.load', 'Source details could not be loaded', 'Retry opening the source details.')
                    self._reply(503, b'{"error":"Evidence is temporarily unavailable"}', notification_source="evidence.load")
            elif target.path == "/api/live/events":
                self._live_events()
            elif target.path == "/api/live":
                try:
                    self._reply(200, json.dumps(_public(live_monitor.snapshot()), allow_nan=False).encode("utf-8"))
                except (OSError, ValueError):
                    report_failure('live.snapshot', 'Live activity could not be refreshed', 'Check the harness activity source.')
                    self._reply(503, b'{"error":"Live activity is temporarily unavailable"}', notification_source="live.snapshot")
            elif target.path == "/api/harness/scheduling":
                try:
                    value = scheduling_control.observe(control_live_monitor.snapshot())
                    self._reply(200, json.dumps(_public(value), allow_nan=False).encode("utf-8"))
                except (OSError, ValueError):
                    report_failure('scheduling.observe', 'Scheduling status could not be refreshed', 'Check the current harness before changing scheduling.')
                    self._reply(503, b'{"error":"Harness scheduling control is temporarily unavailable"}', notification_source="scheduling.observe")
            elif target.path.startswith("/api/item-submissions/"):
                submission = target.path.removeprefix("/api/item-submissions/")
                if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", submission):
                    self._reply(400, b'{"error":"Invalid submission identity"}')
                    return
                try:
                    receipt = (submission_directory / (submission + ".json")).read_bytes()
                    self._reply(200, receipt)
                except OSError as error:
                    for bridge in (decisions, delivery_actions):
                        if bridge is None:
                            continue
                        try:
                            job = (bridge.directory / ("submission-" + submission + ".json")).read_text()
                            result = bridge.result(job)
                        except (OSError, ValueError):
                            continue
                        if result:
                            self._reply(200, json.dumps({"http_status": 202, "result": _public(result)}).encode())
                            return
                    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
                        self._reply(404, b'{"error":"Submission has not been acknowledged"}')
                    else:
                        self._reply(503, b'{"error":"Submission receipt is unavailable"}')
            elif target.path.startswith("/api/decision-context/") and context is not None:
                try:
                    result = context.result(target.path.removeprefix("/api/decision-context/"))
                    self._reply(200 if result else 404, json.dumps(_public(result) if result else {"error": "Context request not found"}).encode())
                except (ValueError, OSError):
                    self._reply(400, b'{"error":"Context could not be read. Refresh and retry."}')
            elif target.path.startswith("/api/decisions/") and decisions is not None:
                job = target.path.removeprefix("/api/decisions/")
                result = decisions.result(job) if re.fullmatch('[a-f0-9]{64}', job) else None
                if result is None:
                    self._reply(404, b'{"error":"Decision not found"}')
                else:
                    if result.get("status") != "submitted":
                        with snapshot_lock:
                            collected_at = float("-inf")
                    self._reply(200, json.dumps(_public(result)).encode())
            elif target.path.startswith("/api/delivery-actions/") and delivery_actions is not None:
                job = target.path.removeprefix("/api/delivery-actions/")
                result = delivery_actions.result(job) if re.fullmatch('[a-f0-9]{64}', job) else None
                if result is None:
                    self._reply(404, b'{"error":"Delivery action not found"}')
                else:
                    if result.get("status") != "submitted":
                        with snapshot_lock:
                            collected_at = float("-inf")
                    self._reply(200, json.dumps(_public(result), ensure_ascii=False).encode("utf-8"))
            elif target.path == "/api/snapshot":
                try:
                    body = snapshot_body(interactive=interactive)
                except Exception as error:
                    report_failure("snapshot.collection", "Backlog refresh failed",
                                   "Displayed backlog data is stale. Check the dashboard collector and refresh again.", error)
                    with snapshot_lock:
                        cached = cached_snapshot
                        observation_state = usage_future, last_usage, last_success
                    if cached is None:
                        message = "The backlog is temporarily unavailable" if isinstance(error, BacklogUnavailable) else "Analytics are temporarily unavailable"
                        self._reply(503, json.dumps({"error": message}).encode(), notification_source="snapshot.collection")
                        return
                    from .usage import mark_collection_failure
                    state = usage_state(*observation_state, interactive=interactive)
                    retained = mark_collection_failure(render_snapshot(cached, *state, interactive),
                                                       datetime.now(timezone.utc).isoformat())
                    body = json.dumps(retained, allow_nan=False).encode("utf-8")
                self._reply(200, body)
            elif target.path in ASSETS:
                filename, content_type = ASSETS[target.path]
                self._reply(200, (assets / filename).read_bytes(), content_type)
            else:
                self._reply(404, b'{"error":"Not found"}')

        def _live_events(self):
            if self.command == "HEAD":
                self._reply(200, b"", "text/event-stream")
                return
            activity_changes.start()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            revision = -1
            previous_state = None
            try:
                while not activity_changes.stopped.is_set():
                    with activity_changes.condition:
                        if revision == activity_changes.revision and not activity_changes.error:
                            activity_changes.condition.wait(timeout=15)
                        changed = revision != activity_changes.revision
                        revision = activity_changes.revision
                    if activity_changes.error:
                        self.wfile.write(b'event: monitor-error\ndata: {}\n\n')
                        self.wfile.flush()
                        break
                    while True:
                        value = _public(live_monitor.snapshot())
                        heartbeat = value.get("heartbeat")
                        value["heartbeat_current"] = bool(heartbeat and time.time() - heartbeat <=
                            3 * (value.get("heartbeat_interval") or 10)
                            and value.get("status") not in {"Stopped", "Stopping"})
                        # Browsers need transitions and actual work, not repeated timestamps.
                        state = {k: v for k, v in value.items()
                                 if k not in {"heartbeat", "last_activity", "running_history"}}
                        if state != previous_state:
                            self.wfile.write(b"data: " + json.dumps(value).encode("utf-8") + b"\n\n")
                            previous_state = state
                        elif not changed:
                            self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        if not value.get("catching_up"):
                            break
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        do_HEAD = do_GET

        def _no_mutation(self):
            self._reply(405, b'{"error":"Read-only dashboard"}')

        def do_POST(self):
            nonlocal collected_at
            if self.path == "/api/harness/chat-history":
                if scheduling_control.control_dir is None:
                    self._no_mutation()
                    return
                if not self._trusted() or not self.headers.get("Origin"):
                    self._reply(403, b'{"error":"A same-origin settings panel is required"}')
                    return
                try:
                    lengths = self.headers.get_all("Content-Length", [])
                    if (len(lengths) != 1 or not 0 < int(lengths[0]) <= 32 or self.headers.get("Transfer-Encoding")
                            or self.headers.get_all("Content-Type", []) != ["application/json"]):
                        raise ValueError()
                    visible = json.loads(self.rfile.read(int(lengths[0])))
                    if type(visible) is not bool:
                        raise ValueError()
                    history_path.parent.mkdir(exist_ok=True)
                    with tempfile.NamedTemporaryFile(dir=history_path.parent, delete=False, mode="w") as temporary:
                        temporary.write(json.dumps(visible))
                    Path(temporary.name).replace(history_path)
                    self._reply(200, json.dumps({"visible": visible, "editable": True}).encode())
                except ValueError:
                    self._reply(400, b'{"error":"Expected a boolean chat history setting"}')
                except OSError:
                    self._reply(503, b'{"error":"Chat history setting could not be saved"}')
                return
            if self.path == "/api/notifications/read":
                if (not self._trusted() or not self.headers.get("Origin")
                        or self.headers.get_all("X-Notification-Token", []) != [notifications.csrf]):
                    self._reply(403, b'{"error":"A current same-origin notification panel is required"}')
                    return
                try:
                    lengths = self.headers.get_all("Content-Length", [])
                    if (len(lengths) != 1 or self.headers.get("Transfer-Encoding")
                            or self.headers.get("Content-Type") != "application/json"):
                        raise ValueError("Invalid notification request")
                    length = int(lengths[0])
                    if not 0 < length <= 4096:
                        raise ValueError("Invalid notification request size")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict) or set(payload) != {"ids"}:
                        raise ValueError("Invalid notification selection")
                    notifications.read(payload["ids"])
                    self._reply(200, json.dumps(notifications.snapshot()).encode())
                except (ValueError, TypeError):
                    report_failure("notifications.read", "Notifications could not be marked read")
                    self._reply(400, b'{"error":"Invalid notification selection"}', notification_source="notifications.read")
                except sqlite3.Error as error:
                    report_failure("notifications.storage", "Notification read state could not be saved",
                                   "Check dashboard storage and retry marking notifications read.", error)
                    self._reply(503, b'{"error":"Notification read state could not be saved"}', notification_source="notifications.storage")
                return
            if self.path == "/api/harness/scheduling":
                tokens = self.headers.get_all("X-Scheduling-Token", [])
                content_types = self.headers.get_all("Content-Type", [])
                if (not self._trusted() or not self.headers.get("Origin") or len(tokens) != 1
                        or tokens[0] != scheduling_control.csrf):
                    self._reply(403, b'{"error":"A current same-origin scheduling control is required"}')
                    return
                try:
                    lengths = self.headers.get_all("Content-Length", [])
                    if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                        raise ValueError("One content length is required")
                    length = int(lengths[0])
                    if not 0 < length <= 4096 or content_types != ["application/json"]:
                        raise ValueError("A bounded JSON scheduling request is required")
                    payload = json.loads(self.rfile.read(length))
                    result = scheduling_control.submit(payload, control_live_monitor.snapshot())
                    with snapshot_lock:
                        collected_at = float("-inf")
                    self._reply(202, json.dumps(_public(result), allow_nan=False).encode("utf-8"))
                except SchedulingControlError as error:
                    report_failure('scheduling.submit', 'Scheduling change was rejected', 'Refresh scheduling settings and check the requested change.')
                    self._reply(error.status, json.dumps({"error": str(error)}).encode("utf-8"), notification_source="scheduling.submit")
                except (ValueError, TypeError):
                    report_failure('scheduling.submit', 'Scheduling change was rejected', 'Refresh scheduling settings and check the requested change.')
                    self._reply(400, b'{"error":"Invalid work-item mode request"}', notification_source="scheduling.submit")
                except OSError:
                    report_failure('scheduling.storage', 'Scheduling change could not be saved', 'Check dashboard storage and the current harness state before retrying.')
                    self._reply(503, b'{"error":"Harness scheduling control storage is unavailable"}', notification_source="scheduling.storage")
                return
            if self.path == "/api/delivery-actions":
                if delivery_actions is None:
                    self._no_mutation()
                    return
                if (not self._trusted() or not self.headers.get("Origin")
                        or self.headers.get("X-Delivery-Action-Token") != delivery_actions.csrf):
                    self._reply(403, b'{"error":"A current same-origin delivery action form is required"}')
                    return
                try:
                    lengths = self.headers.get_all("Content-Length", [])
                    if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                        raise ValueError("One content length is required")
                    length = int(lengths[0])
                    if not 0 < length <= 32000 or self.headers.get("Content-Type") != "application/json":
                        raise ValueError("A bounded JSON delivery action is required")
                    payload = json.loads(self.rfile.read(length))
                    if isinstance(payload, dict) and set(payload) == {"retry_job"}:
                        result = delivery_actions.retry(payload["retry_job"], submission_id=self.headers.get("X-Item-Submission"))
                    else:
                        if not isinstance(payload, dict) or set(payload) != {"binding", "kind", "payload"}:
                            raise ValueError("Select one displayed delivery action")
                        result = delivery_actions.submit(
                            payload["binding"], payload["kind"], payload["payload"],
                            self.headers.get("X-Submission-Operation"),
                            submission_id=self.headers.get("X-Item-Submission"),
                        )
                    with snapshot_lock:
                        collected_at = float("-inf")
                    self._reply(202, json.dumps(_public(result), ensure_ascii=False).encode("utf-8"))
                except (ValueError, TypeError):
                    report_failure('delivery_actions.submit', 'Delivery action was rejected',
                                   'Refresh the item and check the saved request before retrying.')
                    self._reply(400, b'{"error":"Invalid or stale delivery action; refresh and retry"}',
                                notification_source="delivery_actions.submit")
                except OSError:
                    report_failure('delivery_actions.storage', 'Delivery action could not be saved',
                                   'Check dashboard storage before retrying.')
                    self._reply(503, b'{"error":"Delivery action storage is unavailable; draft was not confirmed"}',
                                notification_source="delivery_actions.storage")
                return
            if self.path == "/api/decision-context":
                if context is None:
                    self._reply(503, b'{"error":"The dashboard operator must enable the context responder."}')
                    return
                if (not self._trusted() or not self.headers.get("Origin")
                        or self.headers.get("X-Decision-Token") != decisions.csrf):
                    self._reply(403, b'{"error":"A current same-origin context form is required"}')
                    return
                try:
                    lengths = self.headers.get_all("Content-Length", [])
                    if len(lengths) != 1 or not 0 < int(lengths[0]) <= 40000 or self.headers.get("Content-Type") != "application/json":
                        raise ValueError("A bounded context request is required")
                    payload = json.loads(self.rfile.read(int(lengths[0])))
                    if isinstance(payload, dict) and set(payload) == {"retry_job"}:
                        result = context.retry(payload["retry_job"])
                    elif isinstance(payload, dict) and set(payload) == {"binding", "request"} and isinstance(payload["binding"], str):
                        result = context.submit(payload["binding"], payload["request"])
                    else:
                        raise ValueError("Invalid context request")
                    self._reply(202, json.dumps(_public(result)).encode())
                except (ValueError, TypeError):
                    self._reply(400, b'{"error":"The question changed or the request is invalid. Refresh and retry."}')
                except OSError:
                    self._reply(503, b'{"error":"Context could not be saved. Your decision is unchanged. Retry your request."}')
                return
            if decisions is None:
                self._no_mutation()
                return
            if (not self._trusted() or not self.headers.get("Origin")
                    or self.headers.get("X-Decision-Token") != decisions.csrf):
                self._reply(403, b'{"error":"A current same-origin decision form is required"}')
                return
            if self.path != "/api/decisions":
                self._reply(404, b'{"error":"Not found"}')
                return
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                    raise ValueError("One content length is required")
                length = int(lengths[0])
                if not 0 < length <= 16000 or self.headers.get("Content-Type") != "application/json":
                    raise ValueError("A bounded JSON decision is required")
                payload = json.loads(self.rfile.read(length))
                if isinstance(payload, dict) and set(payload) == {"retry_job"}:
                    result = decisions.retry(payload["retry_job"], submission_id=self.headers.get("X-Item-Submission"))
                else:
                    if not isinstance(payload, dict) or set(payload) != {"binding", "kind", "answer"}:
                        raise ValueError("Select one displayed request and decision")
                    if not isinstance(payload["binding"], str):
                        raise ValueError("Invalid request binding")
                    result = decisions.submit(
                        payload["binding"], payload["kind"], payload["answer"],
                        self.headers.get("X-Submission-Operation"),
                        submission_id=self.headers.get("X-Item-Submission"),
                    )
                with snapshot_lock:
                    collected_at = float("-inf")
                self._reply(202, json.dumps(_public(result)).encode())
            except (ValueError, TypeError):
                report_failure('decisions.submit', 'Work item decision was rejected', 'Refresh and check the displayed decision before retrying.')
                self._reply(400, b'{"error":"Invalid or stale decision; refresh and check the displayed request"}', notification_source="decisions.submit")
            except OSError:
                report_failure('decisions.storage', 'Work item decision could not be saved', 'Check the work item and dashboard storage before retrying.')
                self._reply(503, b'{"error":"Decision storage is unavailable; no confirmed update"}', notification_source="decisions.storage")

        do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _no_mutation

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def server_close(self):
            activity_changes.close()
            super().server_close()
        address_family = socket.AF_INET6 if host == "::1" else socket.AF_INET

    return Server(("127.0.0.1" if host == "localhost" else host, port), Handler)


def serve_dashboard(source_repo: Path, state_dirs: list[Path], analytics_dir: Path,
                    host: str = "127.0.0.1", port: int = 8767, *, scheduling: Callable | None = None,
                    decision_command=None, context_config=None, context_worker_factory=None, scheduling_control_state_dir: Path | None = None,
                            work_item_provider=None, provider_settings=None, operational_timezone="UTC") -> None:
    """Serve observations and optional explicit human decisions until interrupted."""
    with create_dashboard_server(source_repo, state_dirs, analytics_dir, host, port, scheduling=scheduling,
                                 decision_command=decision_command, context_config=context_config,
                                 context_worker_factory=context_worker_factory,
                                 scheduling_control_state_dir=scheduling_control_state_dir,
                                 work_item_provider=work_item_provider, provider_settings=provider_settings,
                                 operational_timezone=operational_timezone) as server:
        display_host = "[::1]" if host == "::1" else host
        print(f"Local backlog dashboard: http://{display_host}:{server.server_address[1]}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
