# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Modified with AI assistance.
# Responsibility: Validates delivery-acceptance protocol records and projects their current cycle.
# Governing design: design/work-item-provider-and-completion-contracts.md

"""Pure delivery-acceptance protocol validation and Markdown projection.

The file provider and repository-local reporting tools share this module so a
receipt cannot become authoritative under a weaker secondary parser.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import PurePosixPath
import re


DELIVERY_ACTION_PROTOCOL = "delivery-actions-v1"
ACCEPTANCE_FIELDS = {
    "schema_version", "delivery_id", "source_commit", "main_commit",
    "delivered_at", "state", "decision",
}
ACTION_RESOLUTIONS = {
    "accept_delivery": "accepted",
    "request_changes": "changes_requested",
    "create_followup": "followup_created",
}
ACTION_STATES = {
    "accept_delivery": "Completed",
    "request_changes": "Ready",
}
ACCEPTANCE_STATES = {
    "accepted": "accepted",
    "changes_requested": "changes_requested",
}
FOLLOWUP_TYPES = {"Feature", "Defect", "Analysis", "Investigation"}
ITEM_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
CHANGES_REQUESTED_ACTIVE_STATES = frozenset({
    "Ready", "Starting", "Running", "Stalled", "Waiting", "Blocked", "Holding",
    "User Action Required", "Awaiting Review",
})


def canonical_json_bytes(value: object) -> bytes:
    """Return the protocol's Unicode-preserving canonical JSON bytes."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode()


def canonical_decision_id(request: dict) -> str:
    """Hash the complete immutable request, excluding its derived digest field."""
    identity = {key: value for key, value in request.items() if key != "decision_id"}
    return hashlib.sha256(canonical_json_bytes(identity)).hexdigest()


def _valid_locator(value: object) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and str(path) == value and ".." not in path.parts


def _valid_revision(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"(?:[a-f0-9]{64}|action:[a-f0-9]{64})", value) is not None


def _markdown_sections(text: str) -> list[tuple[str, str]]:
    sections, title, body, fence = [], None, [], None
    for line in text.splitlines():
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            if title is not None:
                body.append(line)
            token = marker[1]
            if fence is None:
                fence = token
            elif (token[0] == fence[0] and len(token) >= len(fence)
                  and not line[marker.end():].strip()):
                fence = None
            continue
        if fence is not None:
            if title is not None:
                body.append(line)
            continue
        heading = re.match(r"^## ([^#].*?)\s*$", line)
        if heading:
            if title is not None:
                sections.append((title, "\n".join(body)))
            title, body = heading[1], []
        elif title is not None:
            body.append(line)
    if title is not None:
        sections.append((title, "\n".join(body)))
    return sections


def _json_sections(text: str, heading: str) -> list[dict]:
    values = []
    for title, body in _markdown_sections(text):
        if title != heading:
            continue
        match = re.fullmatch(r"\s*```json\n(.*?)\n```\s*", body, re.S)
        if match is None:
            raise ValueError(f"{heading} must contain one fenced JSON object")
        value = json.loads(match[1])
        if not isinstance(value, dict):
            raise ValueError(f"{heading} must contain one fenced JSON object")
        values.append(value)
    return values


def validate_delivery_acceptance(value: dict) -> dict:
    """Validate and copy one immutable schema-version-1 delivery cycle."""
    if (not isinstance(value, dict) or set(value) != ACCEPTANCE_FIELDS
            or value.get("schema_version") != 1
            or re.fullmatch(r"[a-f0-9]{64}", str(value.get("delivery_id", ""))) is None
            or any(re.fullmatch(r"[a-f0-9]{40}", str(value.get(field, ""))) is None
                   for field in ("source_commit", "main_commit"))
            or not isinstance(value.get("delivered_at"), str)
            or value.get("state") != "pending" or value.get("decision") is not None):
        raise ValueError("Delivery Acceptance schema differs")
    try:
        delivered = datetime.fromisoformat(value["delivered_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Delivery Acceptance timestamp differs") from exc
    if delivered.tzinfo is None:
        raise ValueError("Delivery Acceptance timestamp requires a timezone")
    return dict(value)


def validate_delivery_action_request(request: dict) -> dict:
    """Validate the full immutable provider submission and its canonical digest."""
    fields = {"protocol", "operation_id", "decision_id", "project", "item_id",
              "workspace", "observed", "decision"}
    if (not isinstance(request, dict) or set(request) != fields
            or request.get("protocol") != DELIVERY_ACTION_PROTOCOL
            or re.fullmatch(r"[a-f0-9]{32}", str(request.get("operation_id", ""))) is None
            or re.fullmatch(r"[a-f0-9]{64}", str(request.get("decision_id", ""))) is None
            or not isinstance(request.get("project"), str) or not request["project"]
            or request.get("workspace") != request["project"]
            or ITEM_ID.fullmatch(str(request.get("item_id", ""))) is None
            or request.get("decision_id") != canonical_decision_id(request)):
        raise ValueError("Delivery action immutable request differs")
    observed, decision = request.get("observed"), request.get("decision")
    if (not isinstance(observed, dict) or set(observed) != {"locator", "revision", "delivery_id"}
            or not _valid_locator(observed.get("locator"))
            or re.fullmatch(r"[a-f0-9]{64}", str(observed.get("revision", ""))) is None
            or not isinstance(decision, dict) or set(decision) != {"kind", "payload"}
            or decision.get("kind") not in ACTION_RESOLUTIONS
            or not isinstance(decision.get("payload"), dict)):
        raise ValueError("Delivery action observation or decision differs")
    kind, payload = decision["kind"], decision["payload"]
    expected_payload = {
        "accept_delivery": set(),
        "request_changes": {"requested_changes"},
        "create_followup": {"title", "type", "requested_work"},
    }[kind]
    if (set(payload) != expected_payload
            or any(not isinstance(value, str) or not value.strip() or len(value) > 8000
                   for value in payload.values())
            or (kind == "create_followup" and payload["type"] not in FOLLOWUP_TYPES)
            or (kind != "create_followup"
                and re.fullmatch(r"[a-f0-9]{64}", str(observed.get("delivery_id", ""))) is None)
            or (kind == "create_followup" and observed.get("delivery_id") is not None
                and re.fullmatch(r"[a-f0-9]{64}", str(observed["delivery_id"])) is None)):
        raise ValueError("Delivery action payload or delivery binding differs")
    return request


def validate_delivery_action_result(request: dict, result: dict, *, committed=False) -> dict:
    """Validate one result against its complete immutable request."""
    validate_delivery_action_request(request)
    fields = {"status", "decision_id", "item_id", "persisted", "resolution",
              "state", "revision", "workspace", "locator", "detail", "protocol",
              "operation_id", "created_item"}
    if (not isinstance(result, dict) or set(result) != fields
            or any(result.get(key) != request.get(key) for key in
                   ("decision_id", "item_id", "workspace", "protocol", "operation_id"))
            or result.get("status") not in {"applied", "already_applied", "rejected", "unknown"}
            or not isinstance(result.get("state"), str)
            or not isinstance(result.get("revision"), str)
            or not _valid_locator(result.get("locator"))
            or not isinstance(result.get("detail"), str) or not result["detail"]):
        raise ValueError("Delivery action result schema or identity differs")
    applied = result["status"] in {"applied", "already_applied"}
    expected_persisted = None if result["status"] == "unknown" else applied
    expected_resolution = ACTION_RESOLUTIONS[request["decision"]["kind"]] if applied else "none"
    if (result["persisted"] is not expected_persisted
            or result["resolution"] != expected_resolution
            or (committed and result["status"] != "applied")):
        raise ValueError("Delivery action result persistence differs")
    if applied:
        if not result["state"] or not _valid_revision(result["revision"]):
            raise ValueError("Delivery action result lacks source readback")
        expected_state = ACTION_STATES.get(request["decision"]["kind"])
        legacy_receipt = (result["state"] == "Accepted" and request["decision"]["kind"] == "accept_delivery"
                          and (committed or result["status"] == "already_applied"))
        dependency_state = (request['decision']['kind'] == 'request_changes'
                            and result['state'] in {'Waiting', 'Blocked'})
        if (expected_state is not None and result["state"] != expected_state
                and not legacy_receipt and not dependency_state
                and (result["status"] == "applied" or request["decision"]["kind"] == "accept_delivery")):
            raise ValueError("Delivery action result state differs")
    child = result.get("created_item")
    if applied and request["decision"]["kind"] == "create_followup":
        expected_child = "follow-up-" + request["operation_id"]
        if (not isinstance(child, dict) or set(child) != {"item_id", "revision", "locator"}
                or child.get("item_id") != expected_child
                or child["item_id"] == request["item_id"]
                or not _valid_revision(child.get("revision"))
                or not _valid_locator(child.get("locator"))
                or PurePosixPath(child["locator"]).name != expected_child + ".md"):
            raise ValueError("Delivery action result follow-up differs")
    elif child is not None:
        raise ValueError("Delivery action result has an unexpected follow-up")
    return result


def validate_delivery_action_receipt(receipt: dict) -> tuple[dict, dict]:
    """Validate one committed receipt and return its bound request and result."""
    if (not isinstance(receipt, dict)
            or set(receipt) != {"schema_version", "protocol", "operation_id", "decision_id", "request", "result"}
            or receipt.get("schema_version") != 1
            or receipt.get("protocol") != DELIVERY_ACTION_PROTOCOL
            or not isinstance(receipt.get("request"), dict)
            or not isinstance(receipt.get("result"), dict)):
        raise ValueError("Delivery Action Receipt schema differs")
    request = validate_delivery_action_request(receipt["request"])
    if (receipt.get("operation_id") != request["operation_id"]
            or receipt.get("decision_id") != request["decision_id"]):
        raise ValueError("Delivery Action Receipt identity differs")
    result = validate_delivery_action_result(request, receipt["result"], committed=True)
    return request, result


def acceptance_dependency_id(declaration: str) -> str | None:
    """Return the local predecessor named by an explicit acceptance requirement."""
    match = re.fullmatch(r"Human acceptance:\s*([a-z0-9]+(?:-[a-z0-9]+)*)\.?", declaration)
    return match[1] if match else None


def project_delivery_acceptance(text: str) -> tuple[dict | None, list[dict]]:
    """Validate all cycles and receipts and project the latest cycle decision."""
    acceptances = _json_sections(text, "Delivery Acceptance")
    receipts = _json_sections(text, "Delivery Action Receipt")
    delivery_ids, last_delivered = set(), None
    validated_acceptances = []
    for raw in acceptances:
        value = validate_delivery_acceptance(raw)
        delivered = datetime.fromisoformat(value["delivered_at"].replace("Z", "+00:00"))
        if value["delivery_id"] in delivery_ids:
            raise ValueError("Delivery Acceptance ID is reused")
        if last_delivered is not None and delivered < last_delivered:
            raise ValueError("Delivery Acceptance cycles are out of order")
        delivery_ids.add(value["delivery_id"])
        last_delivered = delivered
        validated_acceptances.append(value)
    operations, decisions_by_delivery, validated_receipts = set(), {}, []
    for raw in receipts:
        request, result = validate_delivery_action_receipt(raw)
        if request["operation_id"] in operations:
            raise ValueError("Delivery Action Receipt operation is duplicated")
        operations.add(request["operation_id"])
        delivery_id = request["observed"]["delivery_id"]
        if request["decision"]["kind"] != "create_followup":
            if delivery_id not in delivery_ids:
                raise ValueError("Delivery Action Receipt names an unknown delivery cycle")
            decisions_by_delivery.setdefault(delivery_id, []).append((request, result))
            if len(decisions_by_delivery[delivery_id]) > 1:
                raise ValueError("Delivery Acceptance cycle has multiple decisions")
        validated_receipts.append(raw)
    # A correction supersedes the earlier cycle even if it was never decided.
    current = dict(validated_acceptances[-1]) if validated_acceptances else None
    if current and decisions_by_delivery.get(current["delivery_id"]):
        request, result = decisions_by_delivery[current["delivery_id"]][0]
        current["state"] = ACCEPTANCE_STATES[result["resolution"]]
        current["decision"] = {
            "operation_id": request["operation_id"],
            "decision_id": request["decision_id"],
            "kind": request["decision"]["kind"],
        }
        if current["state"] == "changes_requested":
            current["decision"]["requested_changes"] = request["decision"]["payload"]["requested_changes"]
    return current, validated_receipts


def validate_delivery_lifecycle(acceptance: dict | None, stored_state: str,
                                active: bool) -> None:
    """Require delivery state to agree with its closed or active lifecycle phase.

    Requested changes remain historical authority while the same active item
    advances through rework. A later delivery creates a new pending cycle.
    """
    acceptance_state = (acceptance or {}).get("state")
    expected = {
        "pending": ("Awaiting acceptance", True),
        "accepted": ("Completed", False),
    }.get(acceptance_state)
    valid_rework = (acceptance_state == "changes_requested" and active
                    and stored_state in CHANGES_REQUESTED_ACTIVE_STATES)
    if ((acceptance is not None and not valid_rework
         and expected != (stored_state, active)
         and not (active and stored_state == "Completed" and acceptance_state == "pending")
         and not (not active and stored_state == "Accepted" and acceptance_state == "accepted"))
            or (stored_state in {"Accepted", "Awaiting acceptance"} and acceptance is None)):
        raise ValueError("Invalid delivery lifecycle/location")


__all__ = [
    "ACCEPTANCE_FIELDS", "ACTION_RESOLUTIONS", "DELIVERY_ACTION_PROTOCOL",
    "canonical_decision_id", "canonical_json_bytes", "project_delivery_acceptance",
    "validate_delivery_acceptance", "validate_delivery_action_receipt",
    "validate_delivery_action_request", "validate_delivery_action_result",
    "validate_delivery_lifecycle",
]
