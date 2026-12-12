"""Small allowlisted diagnostic records; never serialize exception text or input rows."""
from __future__ import annotations

import math
import re

REASONS = {
    "unspecified", "provider_revision_changed", "source_missing", "source_unsafe",
    "source_unavailable", "malformed_data", "malformed_stream", "connection_lost",
    "lifecycle_threshold_elapsed", "stream_history_unavailable",
}
ENUMS = {
    "phase": {"Starting", "Applying your answer", "Execution unconfirmed", "Awaiting status update",
              "Awaiting resumption", "Stalled", "Awaiting integration", "Awaiting Review"},
    "timer_origin": {"first_observation", "developer_finish"},
    "liveness": {"fresh", "stale", "unavailable"},
    "assignment": {"observed", "not_observed", "unavailable"},
    "result": {"success", "failed", "checkpoint", "user_action_required", "waiting", "blocked", "unavailable"},
    "publication": {"pending", "published_blocked", "deferred", "failed", "recovered_commit"},
}
IDENTITIES = {"item_id", "invocation_id", "thread_id", "turn_id", "stream_record_id"}
REVISIONS = {"provider_revision", "observed_revision", "repository_revision", "observed_repository_revision"}


def safe_context(context):
    """Accept only bounded identifiers, finite timer values and declared observations.

    Callers must supply identities from their authoritative input, never infer them
    from an error or parse them out of arbitrary diagnostic text.
    """
    result = {}
    for key, value in (context.items() if isinstance(context, dict) else ()):
        if key in ENUMS and isinstance(value, str) and value in ENUMS[key]:
            result[key] = value
        elif key in IDENTITIES and isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,200}", value):
            result[key] = value
        elif key in REVISIONS and isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", value):
            result[key] = value
        elif (key in {"threshold_seconds", "timer_started", "observed_at"}
              and type(value) in {int, float} and 0 <= value <= 253402300799 and math.isfinite(value)):
            result[key] = value
    return result


def safe_reason(reason):
    return reason if isinstance(reason, str) and reason in REASONS else "unspecified"
