"""Pure status-stock and recorded-transition projections from committed evidence.

Working-tree cards are deliberately separate from history anchored to one Git HEAD.
A recorded Completed transition is not a verified delivery or a first-ever completion.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import math

STATUSES = ("Running", "Ready", "Waiting", "Blocked", "Awaiting acceptance", "Completed")
WINDOWS = {"1h": (3600, 300), "6h": (21600, 1800), "24h": (86400, 7200)}
_UNKNOWN = object()


def _stamp(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp() if parsed.tzinfo else None
        except ValueError:
            return None
    return None


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def _state(row, current=False):
    value = row.get("stored_state") if current else row.get("status", row.get("stored_state"))
    if not current and value == "Accepted":
        value = "Completed"
    return value if isinstance(value, str) and value else _UNKNOWN


def _inventory(rows, current=False):
    result = {}
    invalid = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("item_id"), str) or not row["item_id"]:
            invalid += 1
            continue
        key, state = row["item_id"], _state(row, current)
        if key in result and result[key] != state:
            result[key] = _UNKNOWN
        else:
            result[key] = state
    return result, invalid


def _counts(states, extra_unknown=0):
    known = {status: sum(value == status for value in states) for status in dict.fromkeys([*STATUSES, *(v for v in states if isinstance(v, str))])}
    unknown = sum(value is _UNKNOWN for value in states) + extra_unknown
    return known, unknown


def flow_snapshot(raw: dict, now=None) -> dict:
    """Return all UTC windows; absent or ambiguous history stays explicitly unknown.

    ``history.anchor.items`` is committed inventory at ``history.head``;
    ``history.atomic`` asserts the collector read history and anchor at that HEAD.
    Truncated history needs ``coverage_start_unix`` (earliest complete timestamp).
    Each provider row supplies item_id, status, commit, change and committed_unix.
    Optional previous_known/previous_status come from the exact commit parent;
    they establish the state before the earliest retained edit without guessing.
    Equal-time conflicting observations never acquire an invented ordering.
    """
    end = _stamp(now if now is not None else raw.get("generated_at"))
    if end is None:
        end = datetime.now(timezone.utc).timestamp()
    items, invalid_items = _inventory(raw.get("items", []), current=True)
    current_counts, current_unknown = _counts(list(items.values()), invalid_items)
    current_complete = "items" in raw and not current_unknown and not any(
        issue.get("code") == "provider_error" for issue in (raw.get("coverage") or {}).get("issues", [])
    )
    history = raw.get("history") or {}
    anchor = history.get("anchor") or {}
    if isinstance(anchor, list):
        anchor = {"items": anchor, "head": history.get("head")}
    anchor_items, invalid_anchor = _inventory(anchor.get("items", []))
    reasons = []
    if not history.get("atomic") or not history.get("head") or anchor.get("head") != history.get("head"):
        reasons.append("missing_or_nonatomic_committed_anchor")
    if "items" not in anchor or invalid_anchor or anchor.get("complete") is False:
        reasons.append("invalid_committed_inventory")
    if history.get("complete") is False and not history.get("truncated"):
        reasons.append("incomplete_committed_history")
    coverage_start = _stamp(history.get("coverage_start_unix"))
    if history.get("truncated") and coverage_start is None:
        reasons.append("history_truncated_without_boundary")
    # First collect the entire timeline: later-arriving conflicting evidence cannot
    # leave an already-emitted count behind. A same-commit archive move is atomic.
    groups = defaultdict(lambda: defaultdict(list))
    for row in history.get("provider", []):
        if not isinstance(row, dict):
            reasons.append("invalid_history_row")
            continue
        stamp = _stamp(row.get("committed_unix"))
        item_id = row.get("item_id")
        if stamp is None or not isinstance(item_id, str) or not item_id or not row.get("commit"):
            reasons.append("undated_or_unidentified_history")
            continue
        if stamp > end:
            reasons.append("future_history_timestamp")
            continue
        groups[item_id][stamp].append(row)
    timelines = {}
    for item_id, dated in groups.items():
        events = []
        for stamp, rows in sorted(dated.items()):
            by_commit = defaultdict(list)
            for row in rows:
                by_commit[row["commit"]].append(row)
            observations = []
            additions = []
            predecessors = []
            for commit_rows in by_commit.values():
                retained = [row for row in commit_rows if row.get("change") != "D"]
                states = {_state(row) for row in retained}
                state = next(iter(states)) if len(states) == 1 else (None if not retained else _UNKNOWN)
                observations.append(state)
                additions.append(bool(retained) and all(row.get("change") == "A" for row in commit_rows))
                # An archive move has an added destination and deleted source;
                # only existing source paths describe its prior item state.
                prior_rows = [row for row in commit_rows if row.get("change") != "A"]
                if not prior_rows:
                    predecessors.append(None if additions[-1] else _UNKNOWN)
                elif all(row.get("previous_known") is True for row in prior_rows):
                    prior_states = {_state({"status": row.get("previous_status")}) for row in prior_rows}
                    prior_state = next(iter(prior_states)) if len(prior_states) == 1 else _UNKNOWN
                    predecessors.append(prior_state if isinstance(prior_state, str) and prior_state else _UNKNOWN)
                else:
                    predecessors.append(_UNKNOWN)
            consensus = observations[0] if all(value == observations[0] for value in observations) else _UNKNOWN
            # With multiple commits at one timestamp there is no defensible
            # temporal ordering, even when one supplies a parent snapshot.
            predecessor = predecessors[0] if len(by_commit) == 1 else _UNKNOWN
            events.append((stamp, consensus, all(additions) and len(by_commit) == 1, predecessor))
        timelines[item_id] = events
    identities = set(anchor_items) | set(timelines)

    def state_at(item_id, stamp):
        events = timelines.get(item_id, [])
        if not events:
            return anchor_items.get(item_id)
        prior = [event for event in events if event[0] <= stamp]
        if not prior:
            return events[0][3]
        value = prior[-1][1]
        # A mismatch at HEAD means an omitted change, not a license to project
        # the working tree backward. At the anchor itself its stock remains known.
        if prior[-1] == events[-1] and value != anchor_items.get(item_id):
            return anchor_items.get(item_id) if stamp == end else _UNKNOWN
        return value

    status_changes = []
    transitions = []
    uncertain = []
    for item_id, events in timelines.items():
        previous = events[0][3]
        previous_stamp = coverage_start
        for stamp, state, _added, _predecessor in events:
            before = _predecessor if _predecessor is not _UNKNOWN else previous
            if isinstance(before, str) and isinstance(state, str) and before != state:
                change = {"time": stamp, "item": item_id, "before": before, "after": state}
                matching = [row for row in groups[item_id][stamp]
                            if row.get("change") != "D" and _state(row) == state]
                if len(matching) == 1:
                    change.update(commit=matching[0]["commit"], reason=matching[0].get("reason"))
                status_changes.append(change)
            if previous is _UNKNOWN or state is _UNKNOWN:
                uncertain.append((previous_stamp, stamp, item_id))
            elif state == "Completed" and previous != "Completed":
                if previous is None:
                    # Imported completed inventory has no observed lifecycle transition.
                    uncertain.append((previous_stamp, stamp, item_id))
                else:
                    transitions.append((stamp, "completed", item_id))
            elif previous == "Completed" and state is not None and state != "Completed":
                transitions.append((stamp, "reopened", item_id))
            previous, previous_stamp = state, stamp
        if previous is _UNKNOWN or previous != anchor_items.get(item_id):
            uncertain.append((previous_stamp, end, item_id))

    def overlap(interval, start, stop):
        lower, upper, _ = interval
        return upper > start and (lower is None or lower < stop)

    def period(start, stop, unavailable):
        selected = [event for event in transitions if start < event[0] <= stop]
        completed = sorted({key for _, kind, key in selected if kind == "completed"})
        reopened = [key for _, kind, key in selected if kind == "reopened"]
        gaps = unavailable or any(overlap(interval, start, stop) for interval in uncertain)
        return {"completed_unique": None if gaps else len(completed),
                "known_completed_unique": len(completed), "completed_item_ids": completed,
                "reopenings": None if gaps else len(reopened), "known_reopenings": len(reopened)}

    windows = {}
    for name, (duration, step) in WINDOWS.items():
        start = end - duration
        window_reasons = list(dict.fromkeys(reasons))
        if history.get("truncated") and coverage_start is not None and start < coverage_start:
            window_reasons.append("window_precedes_retained_history")
        bins = []
        for index in range(duration // step):
            left, right = start + index * step, start + (index + 1) * step
            unavailable = bool(reasons) or bool(history.get("truncated") and (coverage_start is None or left < coverage_start))
            counts, unknown = _counts([state_at(key, right) for key in identities])
            bins.append({"start": _iso(left), "end": _iso(right),
                         "counts": {key: None if unavailable or unknown else value for key, value in counts.items()},
                         "known_counts": counts, "unknown_count": unknown,
                         **period(left, right, unavailable)})
        if any(bin_["completed_unique"] is None or any(value is None for value in bin_["counts"].values()) for bin_ in bins):
            window_reasons.append("incomplete_or_ambiguous_history")
        windows[name] = {"start": _iso(start), "end": _iso(end), "bin_minutes": step // 60,
                         "bins": bins, **period(start, end, bool(window_reasons)),
                         "coverage": {"complete": not window_reasons, "reasons": list(dict.fromkeys(window_reasons))}}
    return {"schema_version": 1, "generated_at": _iso(end), "default_window": "6h",
            "statuses": list(STATUSES),
            "status_changes": sorted(status_changes, key=lambda change: change["time"], reverse=True)[:60],
            "current": {"counts": {key: value if current_complete else None for key, value in current_counts.items()},
                        "known_counts": current_counts, "complete": current_complete, "unknown_count": current_unknown,
                        "total": len(items) + invalid_items if current_complete else None,
                        "completed_total": current_counts["Completed"]
                        if current_complete else None,
                        "basis": "current_persisted_state"},
            "windows": windows, "coverage": {"head": history.get("head"), "atomic": history.get("atomic") is True,
                                                "reasons": list(dict.fromkeys(reasons))},
            "semantics": {"stock": "committed_status_at_bin_end", "interval": "UTC (start,end]",
                          "completed_unique": "unique_items_with_recorded_completed_transition_in_period",
                          "reopenings": "recorded_transitions_out_of_completed",
                          "delivery_verified": False}}
