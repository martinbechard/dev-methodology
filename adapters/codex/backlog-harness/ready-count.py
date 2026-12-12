"""Shell-free shared Work Item Provider count command: request stdin, count stdout."""
import json
import os
import sqlite3
from pathlib import Path
import sys

sys.dont_write_bytecode = True

from codex_backlog.work_item_provider import configured_provider


def ready_count(repository: Path, request: object) -> int:
    return configured_provider(repository, {"type": "file"}).ready_count(request)


def blocked_count(repository: Path, request: object) -> int:
    return configured_provider(repository, {"type": "file"}).blocked_count(request)


def main() -> int:
    try:
        request = json.load(sys.stdin)
        state = os.environ.get("BACKLOG_HARNESS_STATE_DIR")
        extra = {}
        if isinstance(request, dict) and "action" in request:
            action = request.pop("action")
            if action == "human_submission":
                from codex_backlog import human_submission
                phase = request.get("phase")
                required = {"phase", "submission"} | ({"proposal"} if phase in {"publish", "reconcile"} else set())
                if (phase not in {"save", "recover_save", "assessment", "publish", "reconcile"}
                        or set(request) != required
                        or not isinstance(request["submission"], dict)):
                    raise ValueError("Human submission requires one exact request and phase")
                operation = getattr(human_submission, phase)
                try:
                    result = operation(Path.cwd(), request["submission"], **(
                        {"proposal": request["proposal"]} if phase in {"publish", "reconcile"} else {}))
                except human_submission.SubmissionRejected as error:
                    result = {"protocol": human_submission.PROTOCOL, "rejection": str(error)}
                print(json.dumps({"human_submission": result}, ensure_ascii=False))
                return 0
            if action == "delivery_action":
                if set(request) != {"submission"} or not isinstance(request["submission"], dict):
                    raise ValueError("Delivery action requires one immutable submission")
                result = configured_provider(Path.cwd(), {"type": "file"}).delivery_action(
                    request["submission"]
                )
                print(json.dumps({"delivery_action": result}, ensure_ascii=False))
                return 0
            if action == "item_status":
                from codex_backlog.provider import inventory
                snapshot = inventory(Path.cwd(), scheduling_only=True)
                if snapshot["errors"]:
                    raise ValueError("Cannot confirm status from an invalid inventory")
                state = next((row["stored_state"] for row in snapshot["items"]
                              if row["item_id"] == request["item_id"]), None)
                print(json.dumps({action: state}))
                return 0
            if action == "dispatch_events":
                from codex_backlog.file_work_item_provider import count_eligible
                print(json.dumps({action: count_eligible(Path.cwd(), request, dispatch=True, state_dir=state)}))
                return 0
            if action != "blocked_count":
                raise ValueError("Unsupported count action")
            key = "blocked_count"
            if state:
                from codex_backlog.file_work_item_provider import count_eligible
                result, extra["blocked_items"] = count_eligible(Path.cwd(), request, blocked=True, state_dir=state)
            else:
                result = blocked_count(Path.cwd(), request)
        else:
            key = "ready_count"
            if state:
                from codex_backlog.file_work_item_provider import count_eligible
                result, awaiting = count_eligible(Path.cwd(), request, state_dir=state)
                if awaiting:
                    extra["awaiting_integration"] = awaiting
            else:
                result = ready_count(Path.cwd(), request)
    except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
        print(f"Ready count failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({key: result, **extra}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
