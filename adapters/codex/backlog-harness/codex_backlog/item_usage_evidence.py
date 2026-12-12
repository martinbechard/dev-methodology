"""Read-only proof of item coverage from registered spending-monitor evidence.

Copyright (c) 2026 Martin.Bechard@DevConsult.ca
AI attribution: Generated with AI assistance.
"""

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re

from .usage import ITEM_BUDGET_LEDGER, _number, _stamp, registered_standalone_sources


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate evidence key")
    return result


def _safe_path(root, path):
    return (path.is_absolute() and path.is_relative_to(root)
            and path.resolve() == path)


def _read_object(root, path, limit):
    if not _safe_path(root, path) or not path.is_file():
        raise ValueError("Unsafe evidence file")
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Oversized evidence file")
    result = json.loads(content, object_pairs_hook=_unique_object)
    if not isinstance(result, dict):
        raise ValueError("Evidence must be an object")
    return result


def _invocation_id(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) is not None


def _receipt_ids(values):
    if not isinstance(values, list) or not all(map(_invocation_id, values)):
        raise ValueError("Invalid receipt identities")
    if len(set(values)) != len(values):
        raise ValueError("Duplicate receipt identities")
    return set(values)


def _read_receipts(root, ledger):
    directory = ledger.parent / "spending-admissions"
    if not _safe_path(root, directory) or not directory.is_dir():
        raise ValueError("Unsafe admissions directory")
    receipts = {}
    for path in directory.glob("*.json"):
        receipt = _read_object(root, path, 65536)
        identity = receipt.get("invocation_id")
        if not _invocation_id(identity) or path.stem != identity:
            raise ValueError("Invalid admission identity")
        if not isinstance(receipt.get("item_id"), str) or not receipt["item_id"]:
            raise ValueError("Admission has no item binding")
        receipts[identity] = receipt
    return receipts


def registered_evidence(repository):
    """Return validated ledger and receipt bindings for the absolute repository.

    Unreadable deployments supply no proof. A readable ledger with unreadable
    receipts keeps its item binding so competing evidence still fails closed.
    """
    if not repository:
        return []
    root = Path(repository) / ".agent-ops"
    if root.is_symlink():
        return []
    standalone, _ = registered_standalone_sources(root.parent)
    bindings = {(path, state) for state, paths in standalone.items() for path in paths}
    for folder in root.glob("agentic-harness-*"):
        try:
            deployment = _read_object(root, folder / "deployment.json", 1_000_000)
            path = Path(deployment["item_budget_ledger"])
            state = Path(deployment.get("source_state", folder / "run"))
            if path.name == ITEM_BUDGET_LEDGER and _safe_path(root, state):
                bindings.add((path, state))
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            continue
    evidence = []
    for path, state in sorted(bindings):
        try:
            ledger = _read_object(root, path, 16_000_000)
            if (ledger.get("repository") != repository or ledger.get("error") is not None
                or not isinstance(ledger.get("items"), dict)
                or not isinstance(ledger.get("windows"), dict)):
                continue
            try:
                receipts = _read_receipts(root, path)
            except (OSError, ValueError, RuntimeError):
                receipts = None
            evidence.append((root, state, ledger, receipts))
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            continue
    return evidence


def _same_cost(left, right):
    return (_number(left) is not None and _number(right) is not None
            and math.isclose(left, right, rel_tol=1e-12, abs_tol=0))


def _has_matching_receipts(root, state, receipts, item_id, window_id, approval_id, approved_at, observed_at, ids):
    if receipts is None:
        return False
    local = {identity: row for identity, row in receipts.items() if row["item_id"] == item_id}
    if local.keys() != ids:
        return False
    for identity, row in local.items():
        folder = Path(row["folder"])
        admitted_at, deadline = _number(row.get("admitted_at")), _number(row.get("bootstrap_deadline"))
        if (type(row.get("version")) is not int or row["version"] != 2
            or row.get("repository") != str(root.parent) or row.get("window_id") != window_id
            or row.get("approval_id") != approval_id or folder != state / identity
            or not _safe_path(root, folder)
            or admitted_at is None or deadline is None
            or not approved_at <= admitted_at <= observed_at or not 0 < deadline - admitted_at <= 25):
            return False
    return True


def _priced_turns_match(window, turns, turn_executions, execution_ids):
    priced = window.get("priced_turns")
    if not isinstance(priced, dict) or not priced or turn_executions.keys() != turns.keys():
        return False
    seen, executions = set(), set()
    for key, price in priced.items():
        identity = json.loads(key)
        if (not isinstance(identity, list) or len(identity) != 3
            or not all(isinstance(part, str) and part for part in identity)):
            return False
        invocation, thread, turn_id = identity
        turn_key = (thread, turn_id)
        turn = turns.get(turn_key)
        samples = price.get("samples")
        if (turn_key in seen or turn is None or turn_executions.get(turn_key) != {invocation}
            or not turn.get("complete") or not turn["cost_complete"] or turn.get("gaps")
            or type(samples) is not int or samples <= 0 or samples != turn.get("samples")
            or not _same_cost(price.get("cost_usd"), turn["cost_usd"])):
            return False
        seen.add(turn_key)
        executions.add(invocation)
    return (seen == turns.keys() and executions == execution_ids
            and _same_cost(window.get("cost_usd"), sum(turn["cost_usd"] for turn in turns.values())))


def proven_item_window(evidence, item, turns, turn_executions, execution_ids):
    """Return the proven registered window and its latest admission time.

    The measured turns and their execution identities must match the window
    and actual receipts exactly. Missing or contradictory evidence fails closed.
    """
    item_id = item["item_id"]
    approval = item.get("item_budget") or {}
    if (item.get("stored_state") not in {"Awaiting acceptance", "Completed", "Accepted"}
        or not item.get("delivery_satisfied") or approval.get("status") != "approved"):
        return None
    matching = [(root, state, ledger, receipts) for root, state, ledger, receipts in evidence
                if item_id in ledger["items"]]
    if len(matching) != 1:
        return None
    root, state, ledger, receipts = matching[0]
    try:
        approval = approval["approval"]
        approval_id = approval["approval_id"]
        identity = ledger["items"][item_id]
        window = ledger["windows"][identity]
        window_id = window["window_id"]
        if not isinstance(window_id, str) or not window_id:
            return None
        if any(key != identity and row.get("item_id") == item_id
               for key, row in ledger["windows"].items()):
            return None
        expected = hashlib.sha256(json.dumps([item_id, approval_id, window_id]).encode()).hexdigest()
        if (identity != expected or window["item_id"] != item_id or window["approval_id"] != approval_id
            or window["review_id"] != approval_id or window["canonical_path"] != item["path"]
            or window["canonical_revision"] != item["revision"]
            or window.get("legacy_reconciliation_required") or window["pending_children"] is not None
            or window.get("hold") not in {None, "checkpoint_reached"}):
            return None
        approved_at = datetime.fromisoformat(approval["approved_at"].replace("Z", "+00:00"))
        approved_at = (approved_at if approved_at.tzinfo else approved_at.replace(tzinfo=timezone.utc)).timestamp()
        terms, budget = window["terms"], window["budget"]
        terminal = (item["item_budget"].get("terminal_exempt")
                    and budget.get("status") == "terminal_exempt")
        if (terms["approved_at"] != approved_at or not _same_cost(terms["limit_usd"], approval["cap_usd"])
            or terms["prior_history"]["scope_revision"] != approval["scope_revision"]
            or not _same_cost(budget["spent_usd"], window["cost_usd"])):
            return None
        if not terminal and (budget["approval_id"] != approval_id or budget["telemetry_coverage"] != "complete"
                             or not _same_cost(budget["cap_usd"], approval["cap_usd"])):
            return None
        ids = _receipt_ids(window["covered_receipts"])
        if not ids or ids != execution_ids or any(
            _receipt_ids(window[field]) != ids
            for field in ("retained_receipts", "admitted", "covered", "ever_covered")
        ):
            return None
        observed_at = _number(window.get("observed_at"))
        if (observed_at is not None
                and _has_matching_receipts(root, state, receipts, item_id, window_id, approval_id, approved_at, observed_at, ids)
                and _priced_turns_match(window, turns, turn_executions, ids)):
            return window, max(receipts[identity]["admitted_at"] for identity in ids)
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError, RuntimeError):
        return None
    return None


def verified_handoff_at(proof, item, turns):
    """Verify a zero forecast against a proven window without altering usage coverage."""
    window, last_admission = proof
    if (item["stored_state"] != "Awaiting acceptance"
            or "economic_review_since" not in window or window["economic_review_since"] is not None):
        return None
    forecast = window.get("phase_forecast")
    saved = item["item_budget"].get("economics")
    if not isinstance(forecast, dict) or not saved:
        return None
    history = window.get("phase_history")
    if not isinstance(history, list) or history[-1:] != [forecast]:
        return None
    try:
        value = forecast["forecast_at"]
        stamp = _stamp(value) if isinstance(value, str) else None
        earliest = [_stamp(last_admission), _stamp(saved["forecast_at"]),
                    _stamp((item.get("acceptance") or {}).get("delivered_at")),
                    *(_stamp(turn.get("completed_unix")) for turn in turns.values())]
        resumed = (item.get("resumption") or {}).get("recorded_at")
        if resumed is not None:
            earliest.append(_stamp(resumed))
        budget = window["budget"]
        covered = set(window["covered_receipts"])
        if (forecast["phase"] == "handoff" and _number(forecast["estimated_cost_to_finish_usd"]) == 0
                and forecast["approval_id"] == window["approval_id"]
                and _same_cost(forecast["spent_usd"], window["cost_usd"])
                and _number(budget.get("cost_to_finish_usd")) == 0
                and budget.get("status") == "approved" and budget.get("admission_allowed") is True
                and "reason" in budget and budget["reason"] is None
                and budget.get("reforecast_required") is False and budget.get("reforecast_triggers") == []
                and len(covered) == 2 and _receipt_ids(forecast["receipts"]) == covered
                and stamp is not None and stamp <= _stamp(window["observed_at"])
                and all(bound is not None and bound <= stamp for bound in earliest)):
            return value
    except (KeyError, OverflowError, TypeError, ValueError, OSError):
        return None
    return None
