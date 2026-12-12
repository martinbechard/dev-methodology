"""Shared, explicitly authored dispatch plans; observation never invents rank."""

from .notifications import report_failure
import hashlib
import json
import os
import time
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def inputs(repository, items, scheduling):
    """Exclude observation timestamps while binding every admission-relevant value."""
    fields = ("item_id", "revision", "stored_state", "effective_state", "eligible", "dependencies",
              "delivery_satisfied", "causal_items",
              "dependency_reason", "dependency_next_action", "dependency_blocker", "priority", "priority_rank",
              "created_at", "canonical_task_ids", "canonical_execution_id", "provider_blocker", "user_action",
              "current_execution_cause", "execution_next_action")
    return {"repository": str(Path(repository).resolve()),
            "items": sorted([{k: r.get(k) for k in fields} for r in items], key=lambda r: r["item_id"]),
            "paused": scheduling.get("paused"), "mode": scheduling.get("mode"), "epoch": scheduling.get("epoch"),
            "capacity": scheduling.get("concurrency"), "invocation_limit": scheduling.get("invocation_limit"),
            "reservation_status": scheduling.get("resource_status"),
            "reservations": sorted([{k: (r.get("incarnation_id", r.get("incarnation")) if k == "incarnation" else r.get(k)) for k in ("claim_id", "incarnation", "work_item_id", "activity", "resources", "files", "trees", "all_files", "project_files", "backlog")}
                                    for r in scheduling.get("reservations", [])], key=lambda r: r["claim_id"] or ""),
            "authority": scheduling.get("authority", [])}


def _overlap(a, b):
    return any(x == y or x.startswith(y.rstrip("/") + "/") or y.startswith(x.rstrip("/") + "/") for x in a for y in b)


def _valid_paths(paths):
    return isinstance(paths, list) and bool(paths) and all(isinstance(p, str) and p and not p.startswith("/") and ".." not in p.split("/") and "." not in p.split("/") and "//" not in p for p in paths)


def _conflicts(authority, reservation):
    if reservation.get("all_files") or reservation.get("project_files") or reservation.get("backlog"):
        return True
    return (_overlap(authority.get("allowed_paths") or [], (reservation.get("files") or []) + (reservation.get("trees") or []))
            or bool(set(authority.get("resources") or []) & set(reservation.get("resources") or [])))


def assess(bound):
    records = {r["item_id"]: r for r in bound["items"]}
    entries = bound.get("authority")
    valid = isinstance(entries, list) and all(isinstance(r, dict) and isinstance(r.get("item_id"), str) for r in entries)
    valid = valid and len({r["item_id"] for r in entries}) == len(entries)
    authorities = {r["item_id"]: r for r in entries} if valid else {}
    reservations = bound["reservations"]
    occupied_ids = {r["item_id"] for r in records.values() if r["stored_state"] in {"Starting", "Running"}}
    occupied_ids.update(r["work_item_id"] for r in reservations if r.get("work_item_id") and r.get("activity") == "work")
    serial_recovery = (bound["mode"] == "SOLO" and isinstance(bound["epoch"], str) and bool(bound["epoch"].strip()))
    occupancy_known = bound["reservation_status"] == "observed" or (serial_recovery and bound["reservation_status"] == "not_applicable" and not reservations)
    occupied = len(occupied_ids) if occupancy_known else None
    limit = 1 if bound["mode"] == "SOLO" else bound["capacity"] if bound["mode"] == "MULTITASK" else None
    available = max(0, limit - occupied) if type(limit) is int and limit > 0 and occupied is not None else None
    reasons = {}
    for key, record in records.items():
        why = []
        authority = authorities.get(key, {})
        if record["stored_state"] != "Ready" or record["eligible"] is not True:
            blockers = record.get("provider_blocker") or {}
            question = record.get("user_action") or {}
            unmet = record.get("causal_items")
            if unmet is None:
                # Older snapshots contain ordinary delivery prerequisites only.
                unmet = [dep for dep in record.get("dependencies") or []
                         if not records.get(dep, {}).get("delivery_satisfied",
                             records.get(dep, {}).get("stored_state") in {"Awaiting acceptance", "Completed", "Accepted"})]
            why.append(record.get("dependency_reason") or question.get("question") or blockers.get("reason") or (record.get("current_execution_cause") or "").split("\n\n")[0] or ("Unmet dependencies: " + ", ".join(unmet) if unmet else "Provider state: " + str(record["stored_state"])))
        identities = list(record.get("canonical_task_ids") or [])
        if record.get("canonical_execution_id"):
            identities.append(record["canonical_execution_id"])
        resumption = authority.get("action") == "resume"
        assessment = authority.get("action") == "assess"
        if not resumption and not assessment and authority.get("allow_new_attempt") is False:
            why.append("Coordinator prohibits a new attempt")
        if assessment and (not authority.get("remaining_gate") or authority.get("allow_new_attempt") is not False):
            why.append("Read-only assessment scope does not prohibit a new attempt")
        if resumption:
            if authority.get("execution_id") not in identities or not authority.get("remaining_gate") or authority.get("allow_new_attempt") is not False:
                why.append("Preserved execution and remaining-gate authority do not match")
        elif identities and not assessment:
            why.append("Existing execution requires resumption")
        if not authority or authority.get("provider_revision") != record["revision"]:
            why.append("The coordinator has not approved scheduling this version of the item")
        if not _valid_paths(authority.get("allowed_paths")):
            why.append("Resource scope is unknown")
        used, maximum = authority.get("attempts_used"), authority.get("max_attempts")
        if not resumption and not assessment and (type(used) is not int or type(maximum) is not int or used < 0 or maximum < 1):
            why.append("Attempt allowance is unknown")
        elif not resumption and not assessment and used >= maximum:
            why.append("Attempt allowance exhausted")
        for reservation in reservations:
            if _valid_paths(authority.get("allowed_paths")) and _conflicts(authority, reservation):
                scope = (reservation.get("files") or []) + (reservation.get("trees") or []) + (reservation.get("resources") or [])
                why.append("Reservation " + str(reservation.get("claim_id")) + ": " + (", ".join(scope) or "repository-wide scope"))
        if key in occupied_ids:
            why.append("Item already reserved")
        if bound["mode"] not in {"MULTITASK", "SOLO"}:
            why.append("Execution mode is unknown")
        elif bound["epoch"] and not serial_recovery:
            why.append("Recovery requires serial execution")
        elif serial_recovery and authority.get("crisis_epoch") != bound["epoch"]:
            why.append("Coordinator decision does not match the current recovery epoch")
        reasons[key] = why
    return reasons, authorities, {"limit": limit, "occupied": occupied, "available": available}, occupied_ids


def author_result(bound, order, *, producer, now=None, ttl=300):
    now = time.time() if now is None else now
    if not 0 < ttl <= 600 or not isinstance(producer, str) or not producer.strip():
        raise ValueError("Plan requires an identified coordinator and bounded lifetime")
    reasons, scopes, slots, _ = assess(bound)
    if slots["available"] is None:
        raise ValueError("Reservation or capacity observations unavailable")
    limit = bound["invocation_limit"]
    if type(limit) is not int or limit < 1:
        raise ValueError("Explicit invocation limit required")
    if not isinstance(order, list) or len({r.get("item_id") for r in order}) != len(order):
        raise ValueError("Coordinator order must contain unique items")
    records = {r["item_id"]: r for r in bound["items"]}
    batch, selected_paths, ranked = [], [], []
    used_slots = 0
    for position, choice in enumerate(order, 1):
        key = choice.get("item_id")
        if key not in reasons or reasons[key] or not isinstance(choice.get("why"), str) or not choice["why"].strip():
            raise ValueError("Ranked item is unapproved, ineligible, or lacks coordinator rationale")
        paths = scopes[key]["allowed_paths"]
        conflicts = []
        for reservation in bound["reservations"]:
            reserved = (reservation.get("files") or []) + (reservation.get("trees") or [])
            if _overlap(paths, reserved):
                conflicts.append("Reserved paths: " + str(reservation["claim_id"]))
        for chosen in batch:
            both_read_only = scopes[key].get("action") == scopes[chosen].get("action") == "assess"
            overlap = [] if both_read_only else [path for path in paths if _overlap([path], scopes[chosen]["allowed_paths"])]
            overlap += sorted(set(scopes[key].get("resources") or []) & set(scopes[chosen].get("resources") or []))
            if overlap:
                conflicts.append("Conflicts with " + chosen + ": " + ", ".join(overlap))
        execution_slots = 0 if scopes[key].get("action") == "assess" else 1
        selected = not conflicts and len(batch) < limit and used_slots + execution_slots <= slots["available"]
        if selected:
            batch.append(key)
            used_slots += execution_slots
            selected_paths.extend(paths)
        ranked.append({"item_id": key, "position": position, "why": choice["why"], "next_batch": selected,
                       "priority": records[key].get("priority"), "priority_rank": records[key].get("priority_rank"),
                       "batch_reason": "Selected next operation" if selected else "; ".join(conflicts) if conflicts else "Invocation limit reached" if len(batch) >= limit else "Execution capacity is occupied",
                       "resource_conflicts": conflicts, "execution_slots": execution_slots, "action": scopes[key].get("action", "new"),
                       "allow_new_attempt": scopes[key].get("allow_new_attempt", True), "execution_id": scopes[key].get("execution_id"), "remaining_gate": scopes[key].get("remaining_gate")})
    result = {"schema_version": 1, "policy": "coordinator_selected", "producer": producer,
              "calculated_at": now, "expires_at": now + ttl, "input_digest": digest(bound),
              "order": order, "dispatch_order": ranked, "next_batch": batch, "slots": slots}
    result["result_id"] = digest(result)
    return result


def evaluate_decisions(repository, items, scheduling):
    """Re-evaluate durable Coordinator choices without creating new authority or rank."""
    document = scheduling.get("decisions")
    if not isinstance(document, dict) or document.get("schema_version") != 1 or not isinstance(document.get("producer"), str):
        raise ValueError("No durable Coordinator decisions")
    choices = document.get("decisions")
    if not isinstance(choices, list) or not all(isinstance(r, dict) and isinstance(r.get("item_id"), str) and r.get("action") in {"new", "resume", "assess"} and isinstance(r.get("why"), str) and r["why"].strip() for r in choices):
        raise ValueError("Malformed durable Coordinator decisions")
    if len({r['item_id'] for r in choices}) != len(choices):
        raise ValueError("Duplicate durable Coordinator decisions")
    bound = inputs(repository, items, {**scheduling, "authority": choices})
    bound["durable_document"] = document
    return _durable_result(bound, document), bound


def _durable_result(bound, document):
    choices = document["decisions"]
    reasons, _, slots, occupied = assess(bound)
    eligible = [r for r in choices if r['item_id'] in reasons and not reasons[r['item_id']]]
    # Existing author_result supplies the same compatibility checks. The timestamp is
    # deliberately fixed; refreshed decision identity is a function of current facts.
    result = author_result(bound, [{'item_id': r['item_id'], 'why': r['why']} for r in eligible], producer=document['producer'], now=0)
    result.update(schema_version=2, calculated_at=document.get('decided_at'), decisions_digest=digest(document))
    result.pop('expires_at', None)
    result.pop('result_id', None)
    result['result_id'] = digest(result)
    return result


def validate_result(result, bound, *, now=None):
    now = time.time() if now is None else now
    if isinstance(result, dict) and result.get('schema_version') == 2:
        if result.get('input_digest') != digest(bound):
            raise ValueError('Scheduling inputs changed')
        if result != _durable_result(bound, bound.get('durable_document', {})):
            raise ValueError('Scheduling result failed identity validation')
        return result
    if not isinstance(result, dict) or not isinstance(result.get("calculated_at"), (int, float)) or not isinstance(result.get("expires_at"), (int, float)):
        raise ValueError("No published scheduling result")
    if not result["calculated_at"] <= now < result["expires_at"] or result.get("input_digest") != digest(bound):
        raise ValueError("Scheduling result expired or inputs changed")
    expected = author_result(bound, result.get("order"), producer=result.get("producer"), now=result["calculated_at"], ttl=result["expires_at"] - result["calculated_at"])
    if result != expected:
        raise ValueError("Scheduling result failed exact validation")
    return result


def publish(result, path):
    """Retain immutable authored evidence and atomically advance the current pointer."""
    from .workspace import exclusive_lock
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(path.with_suffix('.publish.lock'), blocking=False):
        archive = path.with_name(result['result_id'] + '.json')
        encoded = json.dumps(result, sort_keys=True, indent=2)
        if archive.exists():
            if archive.read_text() != encoded:
                raise ValueError('Immutable scheduling result differs')
        else:
            with archive.open('x') as stream:
                stream.write(encoded)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(encoded)
        temporary.replace(path)


def consume(result, bound, path, *, paused, now=None):
    from .workspace import exclusive_lock
    path = Path(path)
    with exclusive_lock(path.with_suffix('.publish.lock'), blocking=False):
        validate_result(result, bound, now=now)
        if paused is not False or bound.get("paused") is not False:
            raise ValueError("Dispatcher is paused or its state is unknown")
        if json.loads(path.read_text()) != result:
            raise ValueError("Scheduling result was superseded before consumption")
        receipt = {"result_id": result["result_id"], "next_batch": result["next_batch"], "operations": [{k: row.get(k) for k in ("item_id", "action", "execution_id", "remaining_gate", "execution_slots", "allow_new_attempt")} for row in result["dispatch_order"] if row["next_batch"]], "status": "consumed_not_launched"}
        target = path.with_name(result["result_id"] + ".consumed.json")
        # Exclusive creation is the one-use boundary. An uncertain write is never replayed.
        with target.open("x") as stream:
            json.dump(receipt, stream)
            stream.flush()
            os.fsync(stream.fileno())
        return receipt


def _next_action(record, reasons):
    if record.get("dependency_next_action"):
        return record["dependency_next_action"]
    if (record.get("user_action") or {}).get("question"):
        return "Answer the recorded question in this item's details: " + record["user_action"]["question"]
    if (record.get("provider_blocker") or {}).get("unblock_trigger"):
        return record["provider_blocker"]["unblock_trigger"]
    if record.get("execution_next_action"):
        return record["execution_next_action"]
    actions = []
    for reason in reasons:
        if reason.startswith("Unmet dependencies:"):
            actions.append("Complete or resolve " + reason.removeprefix("Unmet dependencies: "))
        elif reason.startswith("Reservation "):
            actions.append("Wait for release of " + reason)
        elif reason == "The coordinator has not approved scheduling this version of the item" or "authority" in reason or "scope" in reason or "allowance" in reason:
            actions.append("The coordinator must confirm the current item version, required resources, and allowed attempts")
        elif "mode" in reason:
            actions.append("The coordinator must confirm the scheduling mode and decide whether recovery is still needed")
        elif "resumption" in reason:
            actions.append("Resume the execution already assigned to this item")
        else:
            actions.append("Resolve provider disposition: " + reason)
    return "; ".join(dict.fromkeys(actions))


def queue_projection(repository, items, scheduling):
    document = scheduling.get('decisions')
    choices = document.get('decisions', []) if isinstance(document, dict) else []
    choices = choices if isinstance(choices, list) else []
    bound = inputs(repository, items, {**scheduling, 'authority': choices} if isinstance(choices, list) else scheduling)
    reasons, _, slots, occupied = assess(bound)
    try:
        result, bound = evaluate_decisions(repository, items, scheduling)
        if scheduling.get('consumed_result_id') == result['result_id']:
            raise ValueError('Evaluated result already consumed')

        unavailable = None
    except (ValueError, TypeError, KeyError):
        # Standalone harness views have no legacy Coordinator scheduling input.
        if scheduling:
            report_failure('scheduling.queue_projection', 'Scheduling evidence could not be read', 'Check the scheduling decision source.')
        result, unavailable = None, "Dispatch order unavailable: the coordinator has not recorded a valid plan for the current backlog."
    decided_ids = {r.get('item_id') for r in choices if isinstance(r, dict)}
    environmental = []
    if scheduling.get('mode') not in {'SOLO', 'MULTITASK'}:
        environmental.append('The scheduling mode is unknown. The coordinator must record the current mode.')
    if slots['occupied'] is None:
        environmental.append('Current work reservations could not be read.')
    for key in reasons:
        if key not in decided_ids:
            reasons[key] = [reason for reason in reasons[key] if reason not in {
                'The coordinator has not approved scheduling this version of the item', 'Resource scope is unknown',
                'Attempt allowance is unknown'}]
    pause_reason = scheduling.get("pause_reason")
    current = {r["item_id"]: r for r in bound["items"]}
    running = []
    for key in sorted(occupied):
        record = current.get(key, {})
        provider_state = record.get("stored_state")
        reservation = any(r.get("work_item_id") == key and r.get("activity") == "work" for r in bound["reservations"])
        evidence = []
        if provider_state in {"Starting", "Running"}:
            evidence.append("Provider: " + provider_state)
        if reservation:
            evidence.append("Work reservation recorded")
        running.append({"item_id": key, "reason": "; ".join(evidence),
                        "current_work": record.get("current_execution_cause") or None,
                        "next_action": record.get("execution_next_action") or None,
                        "worker_liveness": None})
    return {"pause_reason": pause_reason.strip() if scheduling.get("paused") is True and isinstance(pause_reason, str) and pause_reason.strip() else None,
            "current_work_complete": slots["occupied"] is not None,
            "invocation_limit": bound.get("invocation_limit"), "planning_issues": environmental, "order_available": result is not None, "dispatch_order": result["dispatch_order"] if result else [],
            "calculated_at": time.time() if result else None, "decided_at": result["calculated_at"] if result else None, "slots": slots,
            "order_unavailable_reason": unavailable, "result_id": result["result_id"] if result else None, "producer": result["producer"] if result else None,
            "eligible_unranked": [key for key in reasons if key not in {r.get('item_id') for r in choices if isinstance(r, dict)} and key not in occupied and next(r for r in bound['items'] if r['item_id'] == key)['eligible'] is True],
            "waiting": [{"item_id": key, "reason": "; ".join(why), "next_action": _next_action(next(r for r in bound["items"] if r["item_id"] == key), why)} for key, why in reasons.items() if why and (key in {r.get("item_id") for r in choices if isinstance(r, dict)} or next(r for r in bound["items"] if r["item_id"] == key)["eligible"] is not True) and key not in occupied and next(r for r in bound["items"] if r["item_id"] == key)["stored_state"] not in {"Awaiting acceptance", "Completed", "Accepted", "Abandoned", "Superseded"}],
            "running": running}
