"""Read-only, evidence-backed usage and backlog history projections.

Token sums contain measured values only. Cached input is a subset of input and
reasoning output a subset of output; neither is added to total_tokens. Missing
measurements stay null, and coverage describes every lossy or ambiguous input.
"""

from .notifications import report_failure
import hashlib
import json
import math
import re
import sqlite3
from stat import S_ISREG
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from .work_item_provider import configured_provider

METRICS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
           "output_tokens", "reasoning_output_tokens")


def _issue(issues, code, source, detail):
    issue = {"code": code, "source": str(source), "detail": detail}
    if issue not in issues:
        issues.append(issue)


def _source_label(root, index):
    """Expose a recognizable basename without disclosing local path ancestry."""
    leaf = re.sub(r"[^A-Za-z0-9_.-]+", "-", root.name).strip("-")[:80]
    if leaf in {"", "runtime", "state"}:
        parent = re.sub(r"[^A-Za-z0-9_.-]+", "-", root.parent.name).strip("-")[:60]
        leaf = "/".join(part for part in (parent, leaf) if part)
    return f"Historical · {leaf or f'source-{index}'}"


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _usage(raw, issues, source):
    raw = raw if isinstance(raw, dict) else {}
    result = {}
    for key in METRICS:
        value = raw.get(key)
        result[key] = value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
        if value is not None and result[key] is None:
            _issue(issues, "invalid_usage", source, key)
    return result


def _sum_usage(values):
    values = list(values)
    sums = {key: sum(v[key] for v in values if v.get(key) is not None)
            if any(v.get(key) is not None for v in values) else None for key in METRICS}
    sums["total_tokens"] = (sums["input_tokens"] + sums["output_tokens"]
                            if sums["input_tokens"] is not None and sums["output_tokens"] is not None else None)
    return sums


def _attribution(op_id, role):
    parts = op_id.split("/")
    if role == "context_reader" and len(parts) == 3 and parts[0] == "context" and parts[2].isdigit():
        return None, "harness"
    if role in ("efficiency_analyst", "estimator") and len(parts) == 3 and parts[0] == "efficiency":
        return None, "harness"
    if parts and unquote(parts[0]).startswith("efficiency-improvement"):
        return None, "harness"
    if len(parts) == 4 and parts[2].isdigit():
        if role == "coordinator" and parts[1] == "coordinator" and parts[3] == "decision":
            return None, "harness"
        if role in ("code", "review") and parts[3] == role:
            item = unquote(parts[1])
            if item:
                return item, "item"
    if len(parts) == 6 and parts[2].isdigit() and parts[3] == 'code' and parts[4] == 'resume' and role == 'code':
        return unquote(parts[1]), 'item'
    return None, "unattributed"


def _object(raw):
    value = json.loads(raw) if raw else {}
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    return value


def _read_ledger(path, issues):
    """Do not instantiate EffectLedger: its constructor creates/writes tables."""
    rows, configurations = [], {}
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            connection.execute("PRAGMA query_only=ON")
            # A single read transaction gives coherent intent/receipt observations.
            connection.execute("BEGIN")
            effects = connection.execute("SELECT op_id,intent,receipt FROM effects").fetchall()
            observations = connection.execute("SELECT op_id,kind,recorded FROM observations ORDER BY sequence").fetchall()
        finally:
            connection.close()
        starts = {op: stamp for op, kind, stamp in observations if kind == "intent"}
        for op, raw_intent, raw_receipt in effects:
            try:
                intent, receipt = _object(raw_intent), _object(raw_receipt)
                if op.endswith("/initialize"):
                    config = receipt.get("config", intent.get("config", {}))
                    if isinstance(config, dict):
                        configurations[op.split("/")[0]] = {key: config.get(key) for key in ("mode", "source_repo")}
                if intent.get("kind") == "codex-exec" or (intent.get("role") and receipt.get("events_path") == "fixture"):
                    rows.append((op, intent, receipt, starts.get(op)))
            except (ValueError, TypeError) as error:
                report_failure('analytics._read_ledger', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
                _issue(issues, "invalid_ledger_record", path, f"{op}: {error}")
    except (sqlite3.Error, OSError) as error:
        report_failure('analytics._read_ledger', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
        _issue(issues, "unreadable_ledger", path, str(error))
    return [(op, intent, receipt, start, configurations.get(op.split("/")[0], {}))
            for op, intent, receipt, start in rows]


def _reconciliation_history(path, issues):
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            decisions = db.execute("SELECT e.op_id,e.intent,e.receipt,o.recorded FROM effects e LEFT JOIN observations o ON o.op_id=e.op_id AND o.kind='intent' WHERE e.op_id LIKE '%/recovery/%' OR e.op_id LIKE '%/amendment/%' OR e.op_id LIKE '%/integration_recovery/%' OR e.op_id LIKE '%/temporary-release/%' OR e.op_id LIKE '%/temporary-decision/%' OR e.op_id LIKE '%/temporary-binding/%' OR e.op_id LIKE '%/claim/temporary-%' OR e.op_id LIKE '%/claim/resume-work-%' OR e.op_id LIKE '%/claim/integration-paths%' OR e.op_id LIKE '%/provider/blocked%' OR e.op_id LIKE '%/provider/resume-%' OR e.op_id LIKE '%/release/%'").fetchall()
            # Older ledgers predate resolutions; absence is a supported schema.
            has_resolutions = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resolutions'").fetchone()
            resolutions = db.execute("SELECT r.op_id,r.binding,o.recorded FROM resolutions r LEFT JOIN observations o ON o.op_id=r.op_id AND o.kind='terminal_resolution'").fetchall() if has_resolutions else []
        history = []
        for op_id, intent, receipt, recorded in decisions:
            decision = json.loads(intent)
            if 'action' not in decision:
                if '/claim/temporary-' in op_id:
                    decision['action'] = 'acquire_temporary_scope'
                elif '/temporary-decision/' in op_id:
                    decision['action'] = 'decide_temporary_scope'
                elif '/claim/resume-work-' in op_id:
                    decision['action'] = 'acquire_recovery_work_claim'
                elif '/provider/blocked' in op_id:
                    decision['action'] = 'stop_provider_item'
                elif '/provider/resume-' in op_id:
                    decision['action'] = 'resume_provider_item'
                elif '/claim/integration-paths/retry/' in op_id:
                    decision['action'] = 'retry_integration_claim'
                elif '/claim/integration-paths' in op_id:
                    decision['action'] = 'acquire_integration_claim'
                elif '/temporary-binding/' in op_id:
                    decision['action'] = 'bind_temporary_scope'
                elif '/release/' in op_id:
                    decision['action'] = 'release_claim'
            history.append({'op_id': op_id, 'decision': decision,
                            'outcome': json.loads(receipt) if receipt else None,
                            'status': 'completed' if receipt else 'unresolved', 'recorded_unix': recorded})
        for op_id, binding, recorded in resolutions:
            history.append({'op_id': op_id, 'decision': 'terminal_resolution',
                            'outcome': json.loads(binding), 'status': 'resolved', 'recorded_unix': recorded})
        return history
    except (sqlite3.Error, OSError, ValueError) as error:
        report_failure('analytics._reconciliation_history', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
        _issue(issues, 'unreadable_reconciliation_history', path, str(error))
        return []


def _read_events(path, expected_session, issues, *, ledger_operation=None):
    turns, sessions, status = [], set(), "incomplete"
    ordinal = 0
    found = False
    try:
        mode = path.stat().st_mode
        found = True
        if not S_ISREG(mode):
            raise OSError("Execution events are not a regular file")
        with path.open(encoding="utf-8") as stream:
            for line_no, line in enumerate(stream, 1):
                try:
                    event = _object(line)
                except (ValueError, TypeError):
                    report_failure('analytics._read_events', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
                    _issue(issues, "invalid_event", path, f"Line {line_no}")
                    continue
                if event.get("type") == "thread.started":
                    session = event.get("thread_id")
                    if isinstance(session, str) and session:
                        sessions.add(session)
                if event.get("type") in ("turn.failed", "error"):
                    status = "failed"
                if event.get("type") == "turn.completed":
                    ordinal += 1
                    turn_id = event.get("turn_id") or event.get("id")
                    identity_kind = "explicit"
                    if not isinstance(turn_id, str) or not turn_id:
                        turn_id, identity_kind = f"ordinal:{ordinal}", "ordinal"
                        _issue(issues, "ordinal_turn_identity", path, "CLI supplies no turn ID; deduplication uses session and completion ordinal")
                    completed = None
                    for field in ("completed_at", "timestamp", "time", "created_at"):
                        value = event.get(field)
                        if _number(value):
                            completed = value
                            break
                        if isinstance(value, str):
                            try:
                                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                                if parsed.tzinfo:
                                    completed = parsed.timestamp()
                                    break
                            except ValueError:
                                report_failure('analytics._read_events', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
                                pass
                    turns.append({"turn_id": turn_id, "identity_kind": identity_kind,
                                  "completed_unix": completed,
                                  "usage": _usage(event.get("usage"), issues, path)})
                    if status != "failed":
                        status = "completed"
    except (OSError, UnicodeError) as error:
        if ledger_operation is not None and not found and isinstance(error, FileNotFoundError):
            _issue(issues, "missing_execution_events", path, f"{ledger_operation}: No retained execution events")
        else:
            report_failure('analytics._read_events', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
            _issue(issues, "unreadable_events", path, str(error))
    if expected_session:
        sessions.add(expected_session)
    if len(sessions) > 1:
        _issue(issues, "conflicting_session", path, "Ledger and/or stream identities disagree")
        return None, [], "conflict"
    session = next(iter(sessions), None)
    if session is None:
        _issue(issues, "missing_session", path, "No session identity; cross-file deduplication unavailable")
    return session, turns, status


def _history(repository, issues):
    """Compatibility entrypoint; history acquisition is provider-owned."""
    from .work_item_provider import configured_provider
    return configured_provider(repository).history(issues)


def parse_usage(events_path: Path) -> dict:
    """Return measured turn usage plus diagnostics without changing execution success."""
    issues = []
    session, turns, status = _read_events(events_path, None, issues)
    if not turns:
        _issue(issues, "no_measured_turns", events_path, "No completed turns")
    if any(turn["usage"][key] is None for turn in turns for key in METRICS):
        _issue(issues, "partial_usage", events_path, "One or more token fields missing")
    unique = {}
    for turn in turns:
        key = (turn["identity_kind"], turn["turn_id"])
        if key in unique:
            previous = unique[key]
            for metric in METRICS:
                if previous["usage"][metric] != turn["usage"][metric]:
                    previous["usage"][metric] = None
                    _issue(issues, "conflicting_turn_usage", events_path, f"{turn['turn_id']}: {metric}")
        else:
            unique[key] = turn
    turns = list(unique.values())
    return {"session_id": session, "status": status, "usage": _sum_usage(turn["usage"] for turn in turns),
            "turns": turns, "coverage": {"complete": not issues, "issues": issues}}


def collect_snapshot(source_repo: Path, state_dirs: list[Path], *, work_item_provider=None) -> dict:
    """Project provider inventory, committed history and native execution usage.

    All reads are observational. No claims, provider writes, ledger migrations,
    checkpoints, authentication files or model calls are involved. Supplied state
    directories are explicit evidence roots; filesystem timestamps never stand in
    for execution timestamps. Unknown fixture provenance remains null.
    """
    work_item_provider = work_item_provider or configured_provider(source_repo)
    collected_at = datetime.now(timezone.utc).isoformat()
    issues, executions, consumed_events, collection_sources = [], {}, set(), []
    reconciliation_history = []
    try:
        provider = work_item_provider.inventory()
    except (OSError, UnicodeError, ValueError) as error:
        report_failure('analytics.collect_snapshot', 'Some execution evidence could not be read', 'Inspect Data health before relying on totals.')
        provider = {"items": [], "errors": [str(error)], "global_errors": [str(error)], "archive_debt": []}
    for error in provider["errors"]:
        _issue(issues, "provider_error", source_repo, error)
    for diagnostic in provider.get("diagnostics", []):
        _issue(issues, "provider_dependency_" + str(diagnostic.get("kind", "diagnostic")),
               diagnostic.get("source", source_repo), diagnostic.get("message", "Dependency diagnostic"))
    for debt in provider["archive_debt"]:
        _issue(issues, "provider_archive_debt", debt["path"], debt["reason"])

    def ingest(op, intent, receipt, start, ledger, event_path, configuration, source_id):
        local = []
        session, turns, event_status = _read_events(event_path, receipt.get("session_id"), local,
                                                   ledger_operation=op if ledger is not None else None)
        role = intent.get("role")
        item_id, scope = _attribution(op, role) if op else (None, "unattributed")
        fixture = intent.get("fixture", receipt.get("fixture"))
        fixture = fixture if isinstance(fixture, bool) else None
        if receipt.get("events_path") == "fixture" or configuration.get("mode") == "fixture":
            fixture = True
        elif fixture is None and configuration.get("mode") in ("live", "observe"):
            fixture = False
        evidence_kind = "fixture" if fixture is True else "live" if configuration.get("mode") in ("live", "observe") else "unknown"
        source_repository = configuration.get("source_repo")
        repository_match = (Path(source_repository).resolve() == source_repo.resolve()
                            if isinstance(source_repository, str) and source_repository else None)
        source = [str(path) for path in (ledger, event_path) if path is not None]
        key = (op, session) if op else (None, session or str(event_path))
        row = {"op_id": op, "session_id": session, "role": role, "item_id": item_id,
               "source_id": source_id,
               "scope": scope, "model": intent.get("model"), "effort": intent.get("effort"),
               "started_unix": receipt.get("started_unix", start), "finished_unix": receipt.get("finished_unix"),
               "status": "completed" if receipt and event_status == "completed" else event_status,
               "fixture": fixture, "evidence_kind": evidence_kind, "source_repo": source_repository,
               "source_repository_match": repository_match,
               "activity": "improvement" if op and unquote(op.split("/")[0]).startswith("efficiency-improvement") else "execution",
               "source": source, "turns": [], "coverage_issues": []}
        for field in ("started_unix", "finished_unix"):
            if not _number(row[field]):
                row[field] = None
        if ledger and not receipt and event_status == "completed":
            row["status"] = "unresolved"
            _issue(local, "missing_receipt", ledger, op)
        if scope == "unattributed":
            _issue(local, "unattributed_execution", event_path, op or "No ledger operation")
        existing = executions.setdefault(key, row)
        if existing is not row:
            existing["source"] = sorted(set(existing["source"] + source))
            for field in ("role", "model", "effort", "item_id", "started_unix", "finished_unix", "fixture"):
                if existing[field] != row[field]:
                    if existing[field] is None:
                        existing[field] = row[field]
                    elif row[field] is not None:
                        _issue(local, "conflicting_execution", event_path, f"{op}: {field}")
            if existing["scope"] != scope:
                existing["item_id"], existing["scope"] = None, "unattributed"
        existing["turns"].extend(turns)
        existing["coverage_issues"].extend(local)
        for issue in local:
            _issue(issues, **issue)

    roots = sorted({Path(path).resolve() for path in state_dirs})
    for source_index, root in enumerate(roots, 1):
        source_id = "historical:" + hashlib.sha256(str(root).encode()).hexdigest()[:16]
        issue_start = len(issues)
        ledger = root / "effects.sqlite"
        if ledger.is_symlink() or not ledger.resolve().is_relative_to(root):
            _issue(issues, "unsafe_ledger_path", ledger, "Ledger escapes its configured evidence root")
        elif not ledger.is_file():
            _issue(issues, "missing_ledger", ledger, "No effect ledger at configured state root")
        else:
            reconciliation_history.extend(_reconciliation_history(ledger, issues))
            for op, intent, receipt, start, configuration in _read_ledger(ledger, issues):
                local_path = root / "executions" / hashlib.sha256(op.encode()).hexdigest() / "events.jsonl"
                # The worker owns this exact location. Never follow an arbitrary
                # receipt path outside supplied evidence roots (including secrets).
                event_path = local_path
                if any(path.is_symlink() for path in (event_path, event_path.parent, event_path.parent.parent)):
                    _issue(issues, "unsafe_events_path", event_path, "Events escape their configured evidence root")
                    continue
                consumed_events.add(event_path.resolve())
                ingest(op, intent, receipt, start, ledger, event_path, configuration, source_id)
        for path in sorted((root / "executions").glob("*/events.jsonl")):
            if any(part.is_symlink() for part in (path, path.parent, path.parent.parent)):
                _issue(issues, "unsafe_events_path", path, "Events escape their configured evidence root")
                continue
            if path.resolve() not in consumed_events:
                consumed_events.add(path.resolve())
                ingest(None, {}, {}, None, None, path, {}, source_id)
        local_codes = {issue["code"] for issue in issues[issue_start:]}
        failed = bool(local_codes & {"unreadable_ledger", "unsafe_ledger_path", "unreadable_events", "unsafe_events_path"})
        missing_events = "missing_execution_events" in local_codes
        result = "failed" if failed else "partial" if missing_events or "missing_ledger" in local_codes else "success"
        local_rows = [row for row in executions.values() if row.get("source_id") == source_id]
        latest = max((turn.get("completed_unix") for row in local_rows for turn in row.get("turns", [])
                      if _number(turn.get("completed_unix"))), default=None)
        if latest is None:
            latest = max((row.get("finished_unix") for row in local_rows
                          if _number(row.get("finished_unix"))), default=None)
        collection_sources.append({"source_id": source_id, "label": _source_label(root, source_index),
                                   "result": result, "last_attempt": collected_at,
                                   "last_success": None if failed else collected_at,
                                   "latest_source_event": datetime.fromtimestamp(latest, timezone.utc).isoformat() if latest is not None else None,
                                   "affected_sections": ["Usage", "Attempt outcomes", "Durations"],
                                   "failure": ("This configured source could not be read." if failed else
                                               "Some executions have no retained event log. Their usage is unknown." if missing_events else
                                               "The execution log is missing. Individual event records provide only part of the history."
                                               if result == "partial" else None),
                                   "diagnostic_action": ("Check that the configured source folder exists and its record files can be read."
                                                         if failed else "Restore the missing event logs to recover measured usage."
                                                         if missing_events else "Restore the execution log to show workflow results and attempt history."
                                                         if result == "partial" else None),
                                   "record_count": len(local_rows)})

    # Turn identity, not ledger filename, is the accounting key. Contradictory
    # duplicate measurements become unknown instead of silently choosing a winner.
    measured = {}
    duplicate_count = 0
    for row in executions.values():
        unique = []
        for turn in row["turns"]:
            key = (row["session_id"] or tuple(row["source"]), turn["identity_kind"], turn["turn_id"],
                   row['op_id'] if turn['identity_kind'] == 'ordinal' else None)
            if key in measured:
                duplicate_count += 1
                owner, previous = measured[key]
                for metric in METRICS:
                    if previous["usage"][metric] != turn["usage"][metric]:
                        _issue(issues, "conflicting_turn_usage", row["source"][0], f"{row['session_id']}/{turn['turn_id']}: {metric}")
                        previous["usage"][metric] = None
                if owner is not row and owner["op_id"] != row["op_id"]:
                    owner["scope"], owner["item_id"] = "unattributed", None
                    _issue(issues, "conflicting_turn_attribution", row["source"][0], f"{row['session_id']}/{turn['turn_id']}")
                continue
            measured[key] = row, turn
            unique.append(turn)
        row["turns"] = unique
    rows = list(executions.values())
    session_ops = {}
    for row in rows:
        if row['session_id']:
            session_ops.setdefault(row['session_id'], set()).add(row['op_id'])
    for row in rows:
        if row['session_id'] and len(session_ops[row['session_id']]) > 1:
            for turn in row['turns']:
                if turn['identity_kind'] == 'ordinal':
                    turn['usage'] = {metric: None for metric in METRICS}
                    _issue(issues, 'ambiguous_resumed_turn_identity', row['source'][0],
                           f"{row['session_id']}: multiple streams without stable turn IDs")
    for row in rows:
        row["usage"] = {k: v for k, v in _sum_usage(t["usage"] for t in row["turns"]).items() if k in METRICS}
        if not row["turns"]:
            _issue(issues, "no_measured_turns", row["source"][0], row["op_id"] or "Unattributed stream")
        if any(t["usage"][k] is None for t in row["turns"] for k in METRICS):
            _issue(issues, "partial_usage", row["source"][0], row["op_id"] or "Unattributed stream")
    rows.sort(key=lambda row: (row["started_unix"] is None, row["started_unix"] or 0, row["op_id"] or ""))
    totals = _sum_usage(row["usage"] for row in rows)
    totals["by_scope"] = {scope: _sum_usage(row["usage"] for row in rows if row["scope"] == scope)
                          for scope in ("item", "harness", "unattributed")}
    totals["by_evidence_kind"] = {kind: _sum_usage(row["usage"] for row in rows if row["evidence_kind"] == kind)
                                  for kind in ("live", "fixture", "unknown")}
    totals["by_repository_relation"] = {name: _sum_usage(row["usage"] for row in rows if row["source_repository_match"] is match)
                                         for name, match in (("current", True), ("other", False), ("unknown", None))}
    if "history" in work_item_provider.capabilities:
        history = work_item_provider.history(issues)
    else:
        _issue(issues, "provider_history_unsupported", source_repo, "Provider does not support lifecycle history")
        history = {"provider": [], "executions": [], "head": None, "limit": None, "truncated": False, "complete": False, "atomic": False, "anchor": {"items": [], "complete": False}}
    history["executions"] = [{key: row[key] for key in ("op_id", "session_id", "item_id", "role", "scope", "started_unix", "finished_unix", "status")} for row in rows]
    history['reconciliation'] = reconciliation_history
    for event in reconciliation_history:
        parts = event['op_id'].split('/')
        decision = event['decision']
        action = decision.get('action') if isinstance(decision, dict) else decision
        outcome = event['outcome']
        outcome_label = outcome.get('verdict') or outcome.get('outcome') or outcome.get('state') or event['status'] if isinstance(outcome, dict) else event['status']
        history['executions'].append({'op_id': event['op_id'], 'item_id': unquote(parts[1]) if len(parts) > 1 else None,
                                      'role': 'Coordinator ' + str(action), 'status': str(outcome_label),
                                      'started_unix': event['recorded_unix'], 'finished_unix': event['recorded_unix']})
    if not rows:
        _issue(issues, "no_execution_evidence", source_repo, "No execution records were found in the configured source folders")
    coverage = {"complete": not issues, "issues": issues, "executions": len(rows),
                "measured_executions": sum(any(v is not None for v in row["usage"].values()) for row in rows),
                "turns": len(measured), "duplicate_turns": duplicate_count,
                "metric_measured_turns": {key: sum(turn["usage"][key] is not None for _, turn in measured.values()) for key in METRICS}}
    return {"schema_version": 1, "generated_at": collected_at,
            "inventory_unavailable": bool(provider.get("global_errors")),
            "items": provider["items"], "executions": rows, "totals": totals,
            "coverage": coverage, "history": history, "collection_sources": collection_sources}
