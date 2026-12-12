"""Durable, bounded system notices independent of snapshot collection."""
from __future__ import annotations

import contextlib
import contextvars
import logging
import hashlib
import json
import secrets
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone

from .notification_evidence import safe_context, safe_reason
from pathlib import Path

_current = contextvars.ContextVar("dashboard_notifications", default=None)
_stream_replay = contextvars.ContextVar("notification_stream_replay", default=False)
_stream_transaction = contextvars.ContextVar("notification_stream_transaction", default=False)


class NotificationStore:
    """Group repeated failures without making each poll unread again."""

    def __init__(self, directory: Path):
        self.lock = threading.RLock()
        self.csrf = secrets.token_urlsafe(32)
        self.storage_error = None
        try:
            directory.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(directory / "notifications.sqlite", check_same_thread=False)
            self._schema()
        except (OSError, sqlite3.Error) as error:
            # The notification channel must remain available when its disk fails.
            self.storage_error = type(error).__name__
            self.db = sqlite3.connect(":memory:", check_same_thread=False)
            self._schema()
            self.report("notifications.storage", "Notification history cannot be saved",
                        "Check dashboard storage permissions. Read state will last only until restart.", error)

    def _schema(self):
        self.db.execute("""CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL UNIQUE, title TEXT, action TEXT,
            error_type TEXT, first_at TEXT, last_at TEXT, occurrences INTEGER,
            unread INTEGER, resolved_at TEXT)""")
        # Existing group identities and acknowledgements survive migration. Legacy
        # counts are not occurrence evidence and must never acquire invented IDs.
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(notifications)")}
        for name, declaration in {
            "current_occurrence": "TEXT", "fingerprint": "TEXT",
            "evidence_total": "INTEGER NOT NULL DEFAULT 0",
            "legacy_history": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if name not in columns:
                self.db.execute(f"ALTER TABLE notifications ADD COLUMN {name} {declaration}")
                if name == "legacy_history":
                    self.db.execute("UPDATE notifications SET legacy_history=1")
        self.db.execute("""CREATE TABLE IF NOT EXISTS notification_evidence (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
            notification_id INTEGER NOT NULL, occurrence_id TEXT NOT NULL,
            kind TEXT NOT NULL, at TEXT NOT NULL, reason_code TEXT NOT NULL,
            error_type TEXT, context TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS notification_conditions (
            notification_id INTEGER NOT NULL, fingerprint TEXT NOT NULL, occurrence_id TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY(notification_id,fingerprint))""")
        if "context" not in {row[1] for row in self.db.execute("PRAGMA table_info(notification_conditions)")}:
            self.db.execute("ALTER TABLE notification_conditions ADD COLUMN context TEXT NOT NULL DEFAULT '{}'")
        self.db.execute("CREATE INDEX IF NOT EXISTS notification_evidence_group ON notification_evidence(notification_id, sequence)")
        self.db.execute("CREATE TABLE IF NOT EXISTS notification_streams (source TEXT PRIMARY KEY, state TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS notification_stream_limits (pruned INTEGER NOT NULL)")
        self.db.commit()

    @contextlib.contextmanager
    def transaction(self):
        """Join stream observation so progress and its incidents commit together."""
        with self.lock:
            if self.db.in_transaction:
                yield
            else:
                with self.db:
                    self.db.execute("BEGIN IMMEDIATE")
                    yield

    def _append(self, group, occurrence, kind, now, reason, error_type, context):
        identity = secrets.token_hex(16)
        self.db.execute("INSERT INTO notification_evidence(id,notification_id,occurrence_id,kind,at,reason_code,error_type,context) VALUES(?,?,?,?,?,?,?,?)",
                        (identity, group, occurrence or identity, kind, now, reason, error_type, context))
        self.db.execute("UPDATE notifications SET evidence_total=evidence_total+1 WHERE id=?", (group,))
        return identity

    def _prune(self):
        # At most 200 groups, 40 events per group, 2000 events overall, 30 days.
        # Totals survive pruning to make missing retained evidence explicit.
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        self.db.execute("DELETE FROM notifications WHERE id NOT IN (SELECT id FROM notifications ORDER BY last_at DESC, id DESC LIMIT 200)")
        self.db.execute("DELETE FROM notification_conditions WHERE notification_id NOT IN (SELECT id FROM notifications)")
        self.db.execute("DELETE FROM notification_conditions WHERE rowid NOT IN (SELECT rowid FROM notification_conditions ORDER BY rowid DESC LIMIT 2000)")
        self.db.execute("DELETE FROM notification_evidence WHERE notification_id NOT IN (SELECT id FROM notifications) OR at < ?", (cutoff,))
        self.db.execute("""DELETE FROM notification_evidence WHERE sequence IN (
            SELECT sequence FROM (SELECT sequence, ROW_NUMBER() OVER
            (PARTITION BY notification_id ORDER BY sequence DESC) AS position FROM notification_evidence)
            WHERE position > 40)""")
        self.db.execute("DELETE FROM notification_evidence WHERE sequence NOT IN (SELECT sequence FROM notification_evidence ORDER BY sequence DESC LIMIT 2000)")

    def report(self, source, title, action, error=None, *, reason_code="unspecified", context=None):
        self._report(source, title, action, error, reason_code=reason_code, context=context)

    def _report(self, source, title, action, error=None, *, reason_code, context, once=False):
        error_type = type(error).__name__ if error is not None else None
        reason = safe_reason(reason_code)
        diagnostic = json.dumps(safe_context(context), sort_keys=True)
        fingerprint = hashlib.sha256(json.dumps([reason, error_type, diagnostic]).encode()).hexdigest()
        now = datetime.now(timezone.utc).isoformat()
        with self.transaction():
            previous = self.db.execute("SELECT id,resolved_at,fingerprint,current_occurrence FROM notifications WHERE source=?", (source,)).fetchone()
            if once and previous:
                return
            condition = self.db.execute("SELECT occurrence_id FROM notification_conditions WHERE notification_id=? AND fingerprint=?",
                                        (previous[0], fingerprint)).fetchone() if previous else None
            fresh = condition is None
            if previous is None:
                cursor = self.db.execute("""INSERT INTO notifications(source,title,action,error_type,first_at,last_at,occurrences,unread)
                    VALUES(?,?,?,?,?,?,0,1)""", (source, title, action, error_type, now, now))
                group = cursor.lastrowid
            else:
                group = previous[0]
            occurrence = self._append(group, None, "incident", now, reason, error_type, diagnostic) if fresh else condition[0]
            if fresh:
                self.db.execute("INSERT INTO notification_conditions VALUES(?,?,?,?)", (group, fingerprint, occurrence, diagnostic))
            self.db.execute("""UPDATE notifications SET title=?,action=?,error_type=?,
                last_at=CASE WHEN ? THEN ? ELSE last_at END, occurrences=occurrences+?,
                unread=CASE WHEN resolved_at IS NOT NULL THEN 1 ELSE unread END,
                resolved_at=NULL,current_occurrence=?,fingerprint=? WHERE id=?""",
                (title, action, error_type, fresh, now, int(fresh), occurrence, fingerprint, group))
            self._prune()
        if not previous:
            logging.getLogger(__name__).error("%s: %s (%s)", source, title, error_type or "failure")

    def report_once(self, source, title, action, *, reason_code="unspecified", context=None):
        """Preserve the first timeout even if the watchdog stops just after the Git commit."""
        self._report(source, title, action, reason_code=reason_code, context=context, once=True)

    def publication(self, source, outcome, *, action=None):
        """Append a changed publication observation to the same immutable incident."""
        diagnostic = json.dumps(safe_context({"publication": outcome}), sort_keys=True)
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT id,current_occurrence FROM notifications WHERE source=?", (source,)).fetchone()
            if not row or not row[1] or diagnostic == "{}":
                return
            if action is not None:
                self.db.execute("UPDATE notifications SET action=? WHERE id=?", (action, row[0]))
            last = self.db.execute("SELECT context FROM notification_evidence WHERE occurrence_id=? AND kind='publication' ORDER BY sequence DESC LIMIT 1", (row[1],)).fetchone()
            if not last or last[0] != diagnostic:
                self._append(row[0], row[1], "publication", datetime.now(timezone.utc).isoformat(), "lifecycle_threshold_elapsed", None, diagnostic)
            self._prune()

    def resolve(self, source, *, item_id=None, preserve_read=False):
        now = datetime.now(timezone.utc).isoformat()
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT id,current_occurrence FROM notifications WHERE source=? AND resolved_at IS NULL", (source,)).fetchone()
            if row:
                # Recover each retained active identity without inventing legacy incidents.
                for condition in self.db.execute("SELECT occurrence_id,context FROM notification_conditions WHERE notification_id=?", (row[0],)).fetchall():
                    if item_id is not None and json.loads(condition[1]).get("item_id") != item_id:
                        continue
                    self._append(row[0], condition[0], "recovery", now, "unspecified", None, "{}")
                    self.db.execute("DELETE FROM notification_conditions WHERE notification_id=? AND occurrence_id=?", (row[0], condition[0]))
                if not self.db.execute("SELECT 1 FROM notification_conditions WHERE notification_id=?", (row[0],)).fetchone():
                    self.db.execute("UPDATE notifications SET resolved_at=?, unread=CASE WHEN ? THEN unread ELSE 1 END WHERE id=?", (now, preserve_read, row[0]))
            self._prune()

    def snapshot(self):
        with self.lock, self.db:
            self._prune()
            cursor = self.db.execute("SELECT * FROM notifications ORDER BY last_at DESC, id DESC")
            names = [column[0] for column in cursor.description]
            items = [dict(zip(names, row)) for row in cursor]
            for item in items:
                item["unread"] = bool(item["unread"])
                item.pop("fingerprint")
                cursor = self.db.execute("SELECT id,occurrence_id,kind,at,reason_code,error_type,context FROM notification_evidence WHERE notification_id=? ORDER BY sequence DESC", (item["id"],))
                keys = [column[0] for column in cursor.description]
                item["evidence"] = [dict(zip(keys, row)) for row in cursor]
                for event in item["evidence"]:
                    event["context"] = json.loads(event["context"])
                item["history"] = {"legacy_unavailable": bool(item.pop("legacy_history")),
                                   "expired_events": item.pop("evidence_total") - len(item["evidence"])}
            return {"items": items, "unread_count": sum(item["unread"] for item in items), "csrf": self.csrf,
                    "retention": {"days": 30, "groups": 200, "events_per_group": 40, "events": 2000}}

    def read(self, ids):
        if not isinstance(ids, list) or len(ids) > 200 or any(type(i) is not int or i < 1 for i in ids):
            raise ValueError("Select valid notification identities")
        with self.lock:
            self.db.executemany("UPDATE notifications SET unread=0 WHERE id=?", [(i,) for i in ids])
            self.db.commit()


@contextlib.contextmanager
def notification_scope(store):
    token = _current.set(store)
    try:
        yield
    finally:
        _current.reset(token)


def report_failure(source, title, action="Check the affected source and retry.", error=None, *, reason_code="unspecified", context=None):
    """Report a handled failure at its recovery boundary, without exposing raw data."""
    if reason_code == "malformed_stream" and _stream_replay.get():
        return
    store = _current.get()
    if store is not None:
        try:
            store.report(source, title, action, error if error is not None else sys.exception(), reason_code=reason_code, context=context)
        except sqlite3.Error as failure:
            if _stream_transaction.get():
                # The caller must roll back progress and replay on the same connection.
                raise
            # A failed store must not break recovery; switch to a visible in-memory feed.
            with store.lock:
                store.db.close()
                store.db = sqlite3.connect(":memory:", check_same_thread=False)
                store._schema()
                store.report("notifications.storage", "Notification history cannot be saved",
                             "Check dashboard storage. Earlier history remains on disk.", failure)
                store.report(source, title, action, error, reason_code=reason_code, context=context)


def resolve_failure(source, *, item_id=None, preserve_read=False):
    store = _current.get()
    if store is not None:
        store.resolve(source, item_id=item_id, preserve_read=preserve_read)



def report_manual_interventions(repository, state_dir):
    """Rebuild intervention notices from receipts, including after a missed stream event."""
    from .transparency import _text

    store = _current.get()
    database = Path(state_dir) / 'dispatch-receipts.sqlite3'
    if store is None or not database.is_file():
        return
    scope = hashlib.sha256(str(Path(repository).resolve()).encode()).hexdigest()
    prefix = 'manual_recovery.' + scope + '.'
    try:
        with contextlib.closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'").fetchone():
                return
            rows = db.execute("SELECT action,item,evidence,skip_reason FROM receipts WHERE state='manual_review'").fetchall()
        current = set()
        for action, item, evidence, reason in rows:
            identity = hashlib.sha256(json.dumps([action,item,evidence],separators=(',',':')).encode()).hexdigest()
            source = prefix + identity
            current.add(source)
            operation = {'ready':'preparation','merge':'integration','reconcile':'assignment check','unblock':'blocked work'}.get(action,'work')
            store.report_once(source, f'{item}: root intervention needed',
                f'{_text(reason, limit=300) or "Review required"}. Inspect the saved {operation} receipt, result and workspace. Automatic recovery is disabled.',
                context={'item_id':item,'stream_record_id':identity})
        with store.lock:
            previous = [row[0] for row in store.db.execute(
                'SELECT source FROM notifications WHERE source LIKE ? AND resolved_at IS NULL',(prefix+'%',))]
        for source in set(previous) - current:
            store.resolve(source,preserve_read=True)
    except (OSError,sqlite3.Error) as error:
        report_failure('manual_recovery.observation','Recovery notifications could not be refreshed',
                       'Inspect the harness receipts before restarting paid work.',error)
