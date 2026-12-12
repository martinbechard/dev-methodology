"""Read-only dashboard facts. Lifecycle labels never attest process liveness.

Only allowlisted fields leave the evidence boundary. Effect intents may contain
credentials and prompts: never return them or arbitrary receipt contents.
"""

from .notifications import report_failure
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from urllib.parse import unquote


STAGES = {"code": "implementation", "review": "review", "test": "testing",
          "integration-test": "testing", "approval": "approval",
          "integrate": "delivery", "delivery": "delivery", "snapshot": "snapshot"}


def _text(value, limit=500):
    if not isinstance(value, str):
        return None
    value = re.sub(r"(?:/Users/|/home/|[A-Za-z]:\\)[^\s;,]+", "[local path]", value)
    value = re.sub(r"(?i)(?:bearer\s+\S+|(?:token|password|secret|api[_-]?key)\s*[:=]\s*\S+)", "[redacted]", value)
    return value[:limit]


def _provider_text(value, limit=4000):
    """Keep the referenced project's leaf name in prose, without local ancestry."""
    if not isinstance(value, str):
        return None
    def project_leaf(match):
        path = match.group(0)
        trimmed = path.rstrip(".:")
        punctuation = path[len(trimmed):]
        leaf = re.split(r"[/\\]", trimmed.rstrip("/\\"))[-1]
        safe = leaf if re.fullmatch(r"[A-Za-z0-9_.-]+", leaf or "") else "project"
        return "[local project: " + safe + "]" + punctuation
    value = re.sub(r"(?:/Users/|/home/|[A-Za-z]:\\)[^\s`\"'<>()[\]{},;!?]+", project_leaf, value)
    return _text(value, limit)


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def _stamp(value):
    if _num(value) is not None:
        try:
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return stamp.astimezone(timezone.utc).isoformat() if stamp.tzinfo else None
        except ValueError:
            pass
    return None


def _seconds(start, end):
    start, end = _stamp(start), _stamp(end)
    if start is None or end is None:
        return None
    result = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return result if result >= 0 else None


def _obj(value):
    result = json.loads(value) if value else {}
    if not isinstance(result, dict):
        raise ValueError("Object required")
    return result


def _operational_observations(raw, source_repo, items, issues):
    """Accept revision-bound Coordinator declarations, never liveness claims."""
    scheduling = raw.get("scheduling")
    values = scheduling.get("item_observations", []) if isinstance(scheduling, dict) else []
    if not isinstance(values, list):
        issues.append("invalid_operational_observation")
        return {}
    accepted, seen = {}, set()
    collected = _stamp(raw.get("generated_at"))
    for value in values:
        if not isinstance(value, dict):
            issues.append("invalid_operational_observation")
            continue
        item_id = value.get("item_id")
        item = items.get(item_id) if isinstance(item_id, str) else None
        repository = value.get("source_repository")
        stamp = _stamp(value.get("observed_at")) if isinstance(value.get("observed_at"), str) else None
        evidence = value.get("evidence")
        try:
            repository_matches = isinstance(repository, str) and Path(repository).is_absolute() and Path(repository).resolve() == Path(source_repo).resolve()
        except (ValueError, OSError):
            report_failure('transparency._operational_observations', 'Some dashboard evidence could not be read', 'Inspect Data health and the affected work item.')
            repository_matches = False
        valid = (item is not None and isinstance(value.get("provider_revision"), str)
                 and bool(value["provider_revision"])
                 and value["provider_revision"] == item.get("revision")
                 and repository_matches
                 and isinstance(value.get("state"), str) and value.get("state") in {"canceled", "deferred", "awaiting_coordinator"}
                 and stamp is not None and collected is not None
                 and datetime.fromisoformat(stamp) <= datetime.fromisoformat(collected)
                 and all(isinstance(value.get(k), str) and value[k].strip() for k in ("reason", "next_action"))
                 and isinstance(evidence, list) and bool(evidence)
                 and all(isinstance(ref, str) and ref.strip() for ref in evidence))
        if isinstance(item_id, str) and item_id in seen:
            accepted.pop(item_id, None)
            issues.append("conflicting_operational_observation")
            continue
        if isinstance(item_id, str):
            seen.add(item_id)
        if not valid:
            issues.append("invalid_or_stale_operational_observation")
            continue
        accepted[item_id] = {"state": value["state"], "observed_at": stamp,
                             "reason": _text(value["reason"]), "next_action": _text(value["next_action"]),
                             "evidence": [_text(ref) for ref in evidence], "source": "coordinator_declaration",
                             "provider_revision": value["provider_revision"]}
    return accepted


def _ledger(root, issues):
    path = root / "effects.sqlite"
    if not path.exists():
        issues.append("missing_effect_ledger")
        return [], {}
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        issues.append("unsafe_effect_ledger")
        return [], {}
    rows, runs = [], {}
    try:
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            effects = db.execute("SELECT op_id,intent,receipt FROM effects").fetchall()
            observations = db.execute("SELECT op_id,kind,recorded FROM observations ORDER BY sequence").fetchall()
        times = {}
        for op, kind, recorded in observations:
            times.setdefault(op, {})[kind] = recorded
        for op, intent_raw, receipt_raw in effects:
            try:
                intent, receipt = _obj(intent_raw), _obj(receipt_raw)
            except (ValueError, TypeError):
                report_failure('transparency._ledger', 'Some dashboard evidence could not be read', 'Inspect Data health and the affected work item.')
                issues.append("invalid_effect_record")
                continue
            parts = op.split("/")
            if len(parts) == 2 and parts[-1] == "initialize":
                config = receipt.get("config", intent.get("config", {}))
                runs[parts[0]] = {"config": config if isinstance(config, dict) else {},
                                  "items": intent.get("items", []), "started_unix": times.get(op, {}).get("intent")}
            if len(parts) >= 4 and parts[2].isdigit():
                attempt, name = int(parts[2]), "/".join(parts[3:])
            elif len(parts) >= 3 and parts[2] in {"delivery", "delivery-binding"}:
                attempt, name = None, "/".join(parts[2:])
            else:
                continue
            rows.append({"run": parts[0], "item_id": unquote(parts[1]), "attempt": attempt,
                         "name": name, "op_id": op, "intent": intent, "receipt": receipt,
                         "pending": receipt_raw is None,
                         "started_unix": times.get(op, {}).get("intent"),
                         "finished_unix": times.get(op, {}).get("receipt") if receipt_raw is not None else None,
                         "at": _stamp(times.get(op, {}).get("receipt") or times.get(op, {}).get("intent")),
                         "evidence": "effect:" + hashlib.sha256(op.encode()).hexdigest()})
    except (sqlite3.Error, OSError):
        report_failure('transparency._ledger', 'Some dashboard evidence could not be read', 'Inspect Data health and the affected work item.')
        issues.append("unreadable_effect_ledger")
    return rows, runs


def _checkpoint_approval(root, run, item_id, attempt, local):
    """Read a current interrupt as data; never instantiate serialized objects."""
    path = root / "checkpoints.sqlite"
    if not path.exists() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        return None
    try:
        import ormsgpack
        def interrupt_only(code, payload):
            value = ormsgpack.unpackb(payload)
            if code != 2 or not isinstance(value, list) or len(value) != 3 or value[:2] != ["langgraph.types", "Interrupt"] or not isinstance(value[2], dict):
                raise ValueError("Unsupported checkpoint extension")
            return value[2]
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            # The writer uses json.dumps([run_id, item_id]) for its thread ID.
            thread = json.dumps([unquote(run), item_id], separators=(",", ":"))
            saved = db.execute("SELECT checkpoint_id,type,checkpoint FROM checkpoints WHERE thread_id=? AND checkpoint_ns='' ORDER BY checkpoint_id DESC LIMIT 1", (thread,)).fetchone()
            if not saved or saved[1] != "msgpack":
                return None
            checkpoint = ormsgpack.unpackb(saved[2])
            writes = db.execute("SELECT channel,type,value FROM writes WHERE thread_id=? AND checkpoint_ns='' AND checkpoint_id=?", (thread, saved[0])).fetchall()
        state = checkpoint.get("channel_values", {})
        if (state.get("run_id") != unquote(run) or state.get("item", {}).get("item_id") != item_id
                or state.get("attempt") != attempt or not state.get("candidate_sha")
                or any(channel == "__resume__" for channel, _, _ in writes)):
            return None
        same = [row for row in local if row["run"] == run and row["attempt"] == attempt and not row["pending"]]
        candidate = state["candidate_sha"]
        snapshots = [row["receipt"].get("candidate_sha") for row in same if row["name"] == "snapshot"]
        if (snapshots != [candidate]
                or not any(row["name"] == "test" and row["intent"].get("candidate_sha") == candidate and _passed(row["receipt"]) for row in same)
                or not any(row["name"] == "review" and row["receipt"].get("result") == state.get("review_result")
                           and any(clone["name"] == "review-clone" and clone["intent"].get("candidate_sha") == candidate
                                   and clone["receipt"].get("review_workspace")
                                   and clone["receipt"]["review_workspace"] == row["intent"].get("workspace") for clone in same) for row in same)):
            return None
        requests = []
        for channel, kind, payload in writes:
            if channel != "__interrupt__" or kind != "msgpack":
                continue
            for interrupt in ormsgpack.unpackb(payload, ext_hook=interrupt_only):
                request = interrupt.get("value", {})
                if (request.get("kind") == "approval" and request.get("item_id") == item_id
                        and request.get("candidate_sha") == state["candidate_sha"]
                        and request.get("review_result") == state.get("review_result")
                        and isinstance(request.get("review_result"), dict)
                        and request["review_result"].get("verdict") == "ACCEPT"):
                    requests.append(request)
        if len(requests) != 1:
            return None
        return {"status": "pending", "candidate_sha": _text(state["candidate_sha"]), "approver": None,
                "action": "Approve or reject this exact candidate", "requested_at": None,
                "recorded_at": None, "checkpoint_at": _stamp(checkpoint.get("ts")),
                "evidence_refs": ["checkpoint:" + hashlib.sha256((thread + ":" + saved[0]).encode()).hexdigest()]}
    except (ImportError, sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
        report_failure('transparency._checkpoint_approval', 'Some dashboard evidence could not be read', 'Inspect Data health and the affected work item.')
        return None


def _passed(check):
    return isinstance(check, dict) and type(check.get("returncode")) is int and check["returncode"] == 0


def _inline_delivery_attempt(row, local):
    """Return the one reviewed attempt proven by historical delivery gates."""
    receipt, intent = row["receipt"], row["intent"]
    candidate, integration = receipt.get("candidate_sha"), receipt.get("integration_sha")
    mapping = receipt.get("mapping")
    review, source, tests = receipt.get("review"), receipt.get("source_checks"), receipt.get("tests")
    if not (isinstance(candidate, str) and candidate and isinstance(integration, str) and integration
            and intent.get("candidate_sha") == candidate and isinstance(mapping, dict)
            and mapping.get("source") == candidate and mapping.get("target") == integration
            and isinstance(review, dict) and isinstance(review.get("result"), dict)
            and review["result"].get("verdict") == "ACCEPT" and _passed(source)
            and isinstance(tests, list) and tests and all(_passed(test) for test in tests)
            and any(test.get("item_id") == row["item_id"] for test in tests)):
        return None
    reviews = [other for other in local if other["run"] == row["run"] and other["name"] == "review"
               and not other["pending"] and other["receipt"] == review]
    matches = set()
    for reviewed in reviews:
        attempt = reviewed["attempt"]
        same = [other for other in local if other["run"] == row["run"] and other["attempt"] == attempt and not other["pending"]]
        snapshot = any(other["name"] == "snapshot" and other["receipt"].get("candidate_sha") == candidate
                       and other["intent"].get("base_sha") == intent.get("base_sha") and intent.get("base_sha") for other in same)
        tested = any(other["name"] == "test" and other["intent"].get("candidate_sha") == candidate
                     and other["receipt"] == source for other in same)
        review_bound = any(other["name"] == "review-clone" and other["intent"].get("candidate_sha") == candidate
                           and other["receipt"].get("review_workspace")
                           and other["receipt"]["review_workspace"] == reviewed["intent"].get("workspace") for other in same)
        if snapshot and tested and review_bound:
            matches.add(attempt)
    return next(iter(matches)) if len(matches) == 1 else None


def _execution_identity(row):
    op = row.get("op_id")
    parts = op.split("/") if isinstance(op, str) else []
    return {"operation_id": _text(op), "run_id": _text(unquote(parts[0])) if len(parts) >= 4 else None,
            "attempt": int(parts[2]) if len(parts) >= 4 and parts[2].isdigit() else None}


def _usage(rows):
    groups = {}
    for row in rows:
        stage = STAGES.get(row.get("role"), "coordination" if row.get("scope") == "harness" else "unattributed")
        groups.setdefault(stage, []).append(row)
    stages = []
    for stage, executions in sorted(groups.items()):
        result = {"stage": stage, "executions": len(executions)}
        for key in ("input_tokens", "output_tokens"):
            values = [_num((row.get("usage") or {}).get(key)) for row in executions]
            result[key] = sum(v for v in values if v is not None) if any(v is not None for v in values) else None
        result["total_tokens"] = (result["input_tokens"] + result["output_tokens"]
                                  if result["input_tokens"] is not None and result["output_tokens"] is not None else None)
        durations = [_seconds(row.get("started_unix"), row.get("finished_unix")) for row in executions]
        result["elapsed_seconds"] = sum(v for v in durations if v is not None) if any(v is not None for v in durations) else None
        result["measured_executions"] = sum(all(_num((row.get("usage") or {}).get(k)) is not None for k in ("input_tokens", "output_tokens")) for row in executions)
        result["duration_measured_executions"] = sum(v is not None for v in durations)
        stages.append(result)
    return {"stages": stages, "coverage": "partial" if not rows or any(x["measured_executions"] != x["executions"] for x in stages) else "measured", "elapsed_basis": "Adds recorded execution durations. Parallel work is counted separately, so this may exceed elapsed time."}


def _status_events(rows):
    """A file move has two path records but at most one item transition."""
    commits = {}
    for row in rows:
        key = (row.get("item_id"), row.get("commit"))
        commits.setdefault(key, []).append(row)
    by_item = {}
    for (item_id, commit), changes in commits.items():
        retained = [row for row in changes if row.get("change") != "D"]
        states = {row.get("status") for row in retained}
        if len(states) != 1 or not all(states):
            continue
        state = states.pop()
        prior = [row for row in changes if row.get("change") != "A"]
        before = {row.get("previous_status") for row in prior if row.get("previous_known")}
        if prior and all(row.get("previous_known") for row in prior) and len(before) == 1:
            previous = before.pop()
            if previous == state:
                continue
            label = f"{previous} → {state}"
        elif not prior:
            label = f"Created as {state}"
        else:
            label = f"Status recorded as {state}"
        row = retained[0]
        by_item.setdefault(item_id, []).append({
            "at": _stamp(row.get("committed_unix")), "stage": "provider", "status": _text(state),
            "label": _text(label), "reason": _text(row.get("reason")), "evidence": f"commit:{commit}",
        })
    return by_item


def transparency_snapshot(source_repo: Path, state_dirs: list[Path], analytics_dir: Path, raw: dict) -> dict:
    """Enrich existing snapshot without model calls, claim queries or ledger writes."""
    status_events = _status_events(raw.get("history", {}).get("provider", []))
    issues, effects, runs = [], [], {}
    run_roots = {}
    roots = set()
    for supplied in state_dirs:
        supplied = Path(supplied).resolve()
        candidates = [supplied / "effects.sqlite"] if (supplied / "effects.sqlite").exists() else supplied.rglob("effects.sqlite")
        found = False
        for candidate in candidates:
            if not candidate.is_symlink() and candidate.resolve().is_relative_to(supplied):
                roots.add(candidate.parent)
                found = True
        if not found:
            issues.append("missing_effect_ledger")
    for root in sorted(roots):
        rows, configs = _ledger(root, issues)
        applicable = {}
        for run, value in configs.items():
            config = value["config"]
            repository = config.get("source_repo")
            if config.get("mode") == "fixture":
                continue
            if not isinstance(repository, str) or not repository:
                issues.append("unattributed_effect_ledger")
                continue
            if Path(repository).resolve() == Path(source_repo).resolve():
                applicable[run] = value
        effects.extend(row for row in rows if row["run"] in applicable)
        runs.update(applicable)
        for run in applicable:
            run_roots.setdefault(run, []).append(root)
    from .blockages import read_history
    journal = raw.get("blockages") if isinstance(raw.get("blockages"), dict) else read_history(Path(analytics_dir))
    issues.extend("unreadable_blockage_history" for _ in journal.get("errors", []))
    items = raw.get("items", [])
    by_id = {item["item_id"]: item for item in items}
    observations = _operational_observations(raw, source_repo, by_id, issues)
    result = []
    all_dates = []
    for item in items:
        item_id = item["item_id"]
        executions = [r for r in raw.get("executions", []) if r.get("item_id") == item_id and r.get("source_repository_match") is True and r.get("fixture") is False and r.get("evidence_kind") == "live"]
        local = [r for r in effects if r["item_id"] == item_id]
        local.sort(key=lambda r: (r["at"] or "", r["attempt"] or 0, r["name"]))
        candidates = {r["run"] for r in local}
        canonical = item.get("canonical_execution_id")
        if canonical:
            matching = [run for run in candidates if canonical == run + "/" + item_id]
            latest_run = matching[0] if len(matching) == 1 else None
        elif len(candidates) == 1:
            latest_run = next(iter(candidates))
        else:
            starts = {}
            for run in candidates:
                observed = [_num(r["started_unix"]) for r in local if r["run"] == run]
                initialized = _num(runs.get(run, {}).get("started_unix"))
                starts[run] = initialized if initialized is not None else min((x for x in observed if x is not None), default=None)
            known = [run for run in starts if starts[run] is not None]
            latest_run = max(known, key=lambda run: starts[run]) if len(known) == len(candidates) and known else None
            if latest_run and sum(value == starts[latest_run] for value in starts.values()) != 1:
                latest_run = None
        current_attempt = max((r["attempt"] for r in local if r["run"] == latest_run and r["attempt"] is not None), default=None)
        current_rows = [r for r in local if r["run"] == latest_run and r["attempt"] in {None, current_attempt}]
        timeline = []
        item_issues = []
        approval = {"status": "unknown", "candidate_sha": None, "approver": None, "action": None, "requested_at": None, "recorded_at": None, "evidence_refs": []}
        verification = dict.fromkeys(("tests", "review", "approval", "delivery", "installation"), "unknown")
        for row in local:
            name, receipt = row["name"], row["receipt"]
            delivery_attempt = None
            current_evidence = row["run"] == latest_run and row["attempt"] == current_attempt
            stage = "delivery" if name.startswith("delivery") else STAGES.get(name, "coordination")
            status = "pending" if row["pending"] else "recorded"
            if name in {"test", "integration-test"} and not row["pending"]:
                status = "passed" if receipt.get("returncode") == 0 else "failed" if isinstance(receipt.get("returncode"), int) else "unknown"
                if current_evidence:
                    verification["tests"] = status
            elif name == "review" and not row["pending"]:
                verdict = (receipt.get("result") or {}).get("verdict")
                status = "accepted" if verdict == "ACCEPT" else "correction_required" if verdict == "CORRECT" else "unknown"
                if current_evidence:
                    verification["review"] = status
            elif name == "approval":
                candidate = row["intent"].get("candidate_sha")
                same_attempt = [other for other in local if other["run"] == row["run"] and other["attempt"] == row["attempt"] and not other["pending"]]
                bound = (isinstance(candidate, str) and bool(candidate) and receipt.get("candidate_sha") == candidate
                         and any(other["name"] == "snapshot" and other["receipt"].get("candidate_sha") == candidate for other in same_attempt)
                         and any(other["name"] == "test" and other["intent"].get("candidate_sha") == candidate and _passed(other["receipt"]) and other["receipt"] == row["intent"].get("test") for other in same_attempt)
                         and any(other["name"] == "review" and other["receipt"].get("result", {}).get("verdict") == "ACCEPT" and other["receipt"]["result"] == row["intent"].get("review") for other in same_attempt))
                status = "recording_pending" if row["pending"] else "approved" if bound and receipt.get("approved") is True else "not_approved" if bound and receipt.get("approved") is False else "unknown"
                if current_evidence:
                    verification["approval"] = status
                    approval = {"status": status, "candidate_sha": _text(candidate), "approver": None,
                                "action": None,
                                "requested_at": None, "recorded_at": _stamp(row["finished_unix"]),
                                "evidence_refs": [row["evidence"]]}
            elif (name == "delivery" or name.startswith("delivery/retry/")) and not row["pending"]:
                binding_name = "delivery-binding/" + ("retry/" + name.removeprefix("delivery/retry/") if name.startswith("delivery/retry/") else "original")
                bindings = [r["receipt"] for r in local if r["run"] == row["run"] and r["name"] == binding_name and not r["pending"]]
                delivery_attempt = _inline_delivery_attempt(row, local)
                bound = delivery_attempt is not None
                if bindings:
                    bound = bound and any(b.get("candidate_sha") == receipt.get("candidate_sha")
                                          and b.get("base_sha") == row["intent"].get("base_sha")
                                          and b.get("review") == receipt.get("review")
                                          and b.get("test") == receipt.get("source_checks") for b in bindings)
                status = "blocked" if receipt.get("verdict") == "blocked" else "delivered" if receipt.get("verdict") == "complete" and bound else "unknown"
                if status == "unknown":
                    item_issues.append({"code": "unverified_delivery", "message": "The delivery record could not be matched to the same code version, review, and test results.", "item_id": item_id, "evidence_refs": [row["evidence"]]})
                if row["run"] == latest_run:
                    verification["delivery"] = status
            timeline.append({"at": row["at"], "stage": stage, "status": status,
                             "label": _text(name), "evidence": row["evidence"], "evidence_refs": [row["evidence"]],
                             "operation_id": _text(row["op_id"]), "run_id": _text(unquote(row["run"])),
                             "attempt": row["attempt"], "delivery_attempt": delivery_attempt,
                             "boundary": {"started_at": _stamp(row["started_unix"]),
                                          "finished_at": _stamp(row["finished_unix"])}})
        native_events = {entry["operation_id"]: entry for entry in timeline}
        seen_executions = set()
        if latest_run and approval["status"] == "unknown" and len(run_roots.get(latest_run, [])) == 1:
            request = _checkpoint_approval(run_roots[latest_run][0], latest_run, item_id, current_attempt, local)
            if request:
                approval = request
                verification["approval"] = "pending"
        for row in executions:
            op = row.get("op_id")
            if isinstance(op, str) and op in seen_executions:
                continue
            if isinstance(op, str):
                seen_executions.add(op)
            at = _stamp(row.get("finished_unix") or row.get("started_unix"))
            ref = "execution:" + hashlib.sha256(str(op).encode()).hexdigest()
            detail = {"status": _text(row.get("status")) or "unknown", "started_at": _stamp(row.get("started_unix")),
                      "finished_at": _stamp(row.get("finished_unix")), "elapsed_seconds": _seconds(row.get("started_unix"), row.get("finished_unix"))}
            if op in native_events:
                native_events[op]["execution"] = detail
                native_events[op]["evidence_refs"].append(ref)
            else:
                timeline.append({"at": at, "stage": STAGES.get(row.get("role"), "coordination"),
                                 "status": detail["status"], "label": _text(row.get("role")) or "Execution",
                                 "evidence": ref, "evidence_refs": [ref], "execution": detail, **_execution_identity(row)})
        timeline.extend(status_events.get(item_id, []))
        incidents = [r for r in journal.get("incidents", []) if r.get("item_id") == item_id]
        external = 0
        for incident in incidents:
            for event in incident.get("events", []):
                # Journal actions are disclosed separately, not counted as native attempts.
                external += event.get("kind") == "action_requested"
                timeline.append({"at": _stamp(event.get("occurred_at")), "stage": "coordination",
                                 "status": _text(event.get("outcome")) or "unknown", "label": _text(event.get("summary")),
                                 "evidence": "journal:" + str(event.get("event_id", "unknown"))})
        for event in timeline:
            event["item_id"] = item_id
            event.setdefault("run_id", None)
            event.setdefault("attempt", None)
            event.setdefault("operation_id", None)
            event.setdefault("evidence_refs", [event["evidence"]])
        if local and latest_run is None:
            item_issues.append({"code": "unbound_current_run", "message": "The current execution could not be matched to this work item record.", "item_id": item_id, "evidence_refs": [row["evidence"] for row in local]})
        if not local:
            item_issues.append({"code": "missing_item_execution", "message": "No execution records could be matched to this work item.", "item_id": item_id, "evidence_refs": []})
        timeline.sort(key=lambda r: (r["at"] is None, r["at"] or "", r["evidence"]))
        dates = [r["at"] for r in timeline if r["at"]]
        all_dates.extend(dates)
        current = None
        maximum = None
        config = runs.get(latest_run, {}).get("config", {})
        current = current_attempt
        for request in runs.get(latest_run, {}).get("items", []):
            if isinstance(request, dict) and request.get("item_id") == item_id:
                maximum = _num(request.get("max_attempts"))
        state = item.get("effective_state", item.get("stored_state"))
        lifecycle = item.get("lifecycle_context") if isinstance(item.get("lifecycle_context"), dict) else {}
        if lifecycle.get("state") != state:
            lifecycle = {}
        activity = {"Awaiting acceptance": "awaiting acceptance", "Completed": "completed", "Accepted": "completed", "Failed": "failed", "Abandoned": "abandoned", "Superseded": "superseded",
                    "Blocked": "blocked", "Stalled": "stalled", "User Action Required": "user_action_required",
                    "Holding": "holding", "Waiting": "waiting", "Ready": "ready", "Starting": "starting",
                    "Awaiting Review": "waiting_review"}.get(state, "unknown")
        if state == "Running":
            if verification["delivery"] == "delivered":
                activity = "delivered"
            elif verification["delivery"] == "blocked":
                activity = "blocked"
            elif approval["status"] == "pending":
                activity = "waiting_approval"
            elif verification["review"] == "accepted" and verification["approval"] == "unknown" and config.get("require_approval") is True:
                activity = "review_complete"
        elif approval["status"] != "unknown":
            approval = {**approval, "action": None, "scope": "historical", "disposition": state}
        provider_blocker = item.get("provider_blocker") if isinstance(item.get("provider_blocker"), dict) else {}
        user_action = item.get("user_action") if isinstance(item.get("user_action"), dict) else {}
        open_incidents = [i for i in incidents if i.get("state") != "resolved"]
        open_incident = max(open_incidents, key=lambda x: x.get("updated_at", ""), default={})
        reason = None
        if activity in {"blocked", "stalled", "holding", "waiting", "user_action_required"}:
            reason = (item.get("dependency_reason") or user_action.get("question") or provider_blocker.get("reason")
                      or item.get("preventing_cause") or open_incident.get("cause"))
            if not reason and item.get("causal_items"):
                reason = "Waiting for dependencies"
        elif activity == "review_complete":
            reason = "Review complete; next step unconfirmed"
        next_action = approval["action"] if activity == "waiting_approval" else (
            item.get("dependency_next_action") or provider_blocker.get("unblock_trigger")
            or user_action.get("question") or "Resolve the recorded blocker"
        ) if activity in {"blocked", "waiting"} else None
        if lifecycle:
            reason, next_action = lifecycle.get("reason"), lifecycle.get("next_action")
        observation = observations.get(item_id) if state == "Running" else None
        if observation and observation["state"] in {"deferred", "awaiting_coordinator"}:
            observed_at = datetime.fromisoformat(observation["observed_at"])
            if any(datetime.fromisoformat(at) > observed_at for at in dates):
                observation = None
                issues.append("operational_observation_revalidation_required")
        if observation:
            activity = observation["state"]
            if approval["status"] == "pending":
                approval = {**approval, "action": None, "disposition": observation["state"]}
            reason, next_action = observation["reason"], observation["next_action"]
        last_execution = max([r for r in executions if isinstance(r.get("op_id"), str) and len(r["op_id"].split("/")) >= 4 and r["op_id"].split("/")[0] == latest_run and r["op_id"].split("/")[2] == str(current_attempt)], key=lambda x: _num(x.get("started_unix")) or 0, default={})
        usage_rows = list(executions)
        for row in local:
            if row["name"] in {"test", "integration-test"}:
                usage_rows.append({"role": row["name"], "usage": {}, "started_unix": row["started_unix"], "finished_unix": row["finished_unix"]})
        result.append({"item_id": item_id, "provider_state": state,
                       "lifecycle_context": {**{key: _provider_text(lifecycle.get(key), 4000) for key in ("state", "reason", "decision_owner", "next_action", "resume_condition", "evidence", "source_section")},
                                             "recorded_at": _stamp(lifecycle.get("recorded_at")), "evidence_refs": ["provider:" + item_id]} if lifecycle else None,
                       "user_action": {"question": _provider_text(user_action.get("question"), 4000),
                                       "options": [_provider_text(option, 1000) for option in user_action.get("options", []) if isinstance(option, str)],
                                       "affected_items": [_provider_text(entry) for entry in user_action.get("affected_items", []) if isinstance(entry, str)],
                                       "answer_guidance": _provider_text(user_action.get("answer_guidance")),
                                       "resolution": _provider_text(user_action.get("resolution"), 4000),
                                       "resolved": user_action.get("resolved") is True,
                                       "source_section": _text(user_action.get("source_section")),
                                       "evidence_refs": ["provider:" + item_id]} if user_action else None,
                       "operational_observation": observation, "assigned_owner": _text(item.get("owner")),
                       "last_execution": {"agent": _text(last_execution.get("role")),
                                          "step": _text(last_execution.get("op_id", "").split("/")[-1]),
                                          "started_at": _stamp(last_execution.get("started_unix")),
                                          "finished_at": _stamp(last_execution.get("finished_unix")),
                                          "elapsed_seconds": _seconds(last_execution.get("started_unix"), last_execution.get("finished_unix")),
                                          "evidence": _text(last_execution.get("op_id"))} if last_execution else None,
                       "activity": {"state": activity, "agent": None,
                                    "step": _text(current_rows[-1]["name"]) if current_rows else None,
                                    "started_at": None,
                                    "last_event_at": max(dates) if dates else None,
                                    "elapsed_seconds": None,
                                    "evidence": current_rows[-1]["evidence"] if current_rows else None,
                                    "live_execution": None},
                       "blocker": {"reason": _provider_text(reason, 4000) if provider_blocker or user_action or lifecycle else _text(reason, 4000), "owner": _text(lifecycle.get("decision_owner") or provider_blocker.get("owner") or item.get("owner")), "next_action": _provider_text(next_action, 4000) if provider_blocker or user_action or lifecycle else _text(next_action, 4000),
                                   "recovery_item_id": _text(provider_blocker.get("recovery_item_id")), "source_section": _text(provider_blocker.get("source_section")),
                                   "evidence_refs": ["provider:" + item_id] if provider_blocker or user_action or lifecycle or item.get("dependency_reason") else [],
                                   "since": observation["observed_at"] if observation else _stamp(provider_blocker.get("recorded_at") or open_incident.get("started_at")) if activity == "blocked" else None},
                       "dependency_context": {"reason": _provider_text(item.get("dependency_reason"), 4000),
                                              "next_action": _provider_text(item.get("dependency_next_action"), 4000),
                                              "causal_items": list(item.get("causal_items") or []),
                                              "blocker": item.get("dependency_blocker"),
                                              "blockers": list(item.get("dependency_blockers") or []),
                                              "diagnostics": list(item.get("dependency_diagnostics") or []),
                                              "evidence_refs": ["provider:" + item_id]},
                       "attempts": {"current": current, "maximum": maximum,
                                    "exhausted": current >= maximum if current is not None and maximum is not None else None,
                                    "out_of_workflow_events": external,
                                    "external_events_label": "Coordinator requests, excluding development attempts"},
                       "timeline": timeline, "verification": verification, "approval": approval, "coverage_issues": item_issues, "usage": _usage(usage_rows),
                       "dependencies": [{"item_id": dep, "state": by_id.get(dep, {}).get("stored_state", "unknown")} for dep in item.get("dependencies", [])],
                       "eligible": item.get("eligible") if isinstance(item.get("eligible"), bool) else None})
    scheduling = raw.get("scheduling") if isinstance(raw.get("scheduling"), dict) else {}
    global_usage = [row if row.get("source_repository_match") is True and row.get("fixture") is False and row.get("evidence_kind") == "live"
                    else {**row, "role": None, "scope": "unattributed"}
                    for row in raw.get("executions", []) if row.get("fixture") is not True]
    global_usage.extend({"role": row["name"], "usage": {}, "started_unix": row["started_unix"], "finished_unix": row["finished_unix"]}
                        for row in effects if row["name"] in {"test", "integration-test"})
    from .scheduling import queue_projection
    queue = queue_projection(source_repo, raw.get("items", []), scheduling)
    return {"schema_version": 1, "generated_at": raw.get("generated_at"), "items": result,
            "usage": _usage(global_usage),
            "queue": {**queue, "eligible_items": [r["item_id"] for r in result if r["eligible"] is True],
                      "waiting_items": [r["item_id"] for r in result if r["activity"]["state"] in {"blocked", "stalled", "holding", "waiting", "user_action_required", "waiting_approval", "waiting_review", "deferred", "awaiting_coordinator"}],
                      "scheduling_mode": _text(scheduling.get("mode")), "concurrency_limit": _num(scheduling.get("concurrency")), "paused": scheduling.get("paused") if isinstance(scheduling.get("paused"), bool) else None, "resource_status": "available" if scheduling.get("resource_status") == "observed" else _text(scheduling.get("resource_status")) or "unknown",
                      "resource_observed_at": _num(scheduling.get("resources_observed_at")),
                      "resources": [{"claim_id": _text(r.get("claim_id")), "agent": _text(r.get("agent")),
                                     "task": _text(r.get("task")), "resources": [_text(v) for v in r.get("resources", []) if isinstance(v, str)]}
                                    for r in (scheduling.get("resources") or []) if isinstance(r, dict)],
                      "note": "Items are eligible when their dependencies are satisfied. A resource reservation names its owner but does not prove the agent is running."},
            "freshness": {"collected_at": raw.get("generated_at"), "last_source_event_at": max(all_dates) if all_dates else None,
                          "coverage_issues": sorted(set(issues + [str(x.get("code", "unknown")) for x in raw.get("coverage", {}).get("issues", [])])),
                          "history_truncated": raw.get("history", {}).get("truncated", False)}}
