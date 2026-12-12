"""Project the latest item-specific unblock result into both dashboard views."""
from contextlib import closing
from datetime import datetime, timezone
import math
import re
import sqlite3

from .transparency import _text


def summary(item, finished, detail, retry_at=None, failed=False):
    if not (isinstance(item, str) and item and isinstance(detail, str) and detail.strip()
            and isinstance(finished, (int, float)) and math.isfinite(finished) and finished > 0):
        return None
    message = _text(" ".join(detail.split()), 650)
    published = re.fullmatch(r"(?:Published|Finished publishing) (Ready|Waiting|Awaiting Review|User Action Required) for " + re.escape(item) + r"\.", message)
    if published:
        state = {"Waiting": "Queued"}.get(published[1], published[1])
        message = f"Moved to {state}."
    elif failed:
        message = "Recovery attempt failed. " + message
    if retry_at is not None:
        try:
            stamp = datetime.fromtimestamp(retry_at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        except (ValueError, TypeError, OverflowError, OSError):
            stamp = None
        if stamp:
            if not message.endswith((".", "!", "?")):
                message += "."
            message += f" Next check scheduled for {stamp}."
    return {"item": item, "time": finished, "text": message, "role": "Recovery"}


def recovery_records(state, history, failures):
    """Read both scheduling modes; older deployments supply only retained history."""
    saved = {}
    earlier = dict(failures)
    for database in (state / "dispatch-receipts.sqlite3", state / "blocked-recovery/dispatch-receipts.sqlite3"):
        if database.is_symlink() or not database.is_file() or not database.resolve().is_relative_to(state.resolve()):
            continue
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='latest_unblock'").fetchone():
                continue
            for item, finished, detail, retry, failed in db.execute("SELECT item,finished,detail,retry_at,failed FROM latest_unblock"):
                entry = summary(item, finished, detail, retry, failed)
                if entry and (item not in saved or finished > saved[item]["time"]):
                    saved[item] = entry
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='unblock_failures'").fetchone():
                for item, finished, detail in db.execute("SELECT item,finished,detail FROM unblock_failures"):
                    entry = summary(item, finished, detail, failed=True)
                    if entry and (item not in earlier or finished > earlier[item]["time"]):
                        earlier[item] = entry
    # The durable result is committed before the controller emits its log message.
    # Old controllers only have a log message; retain it for items without a saved result.
    return {**history, **saved}, earlier
