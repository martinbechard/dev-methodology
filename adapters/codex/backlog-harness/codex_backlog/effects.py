"""Durable effect intent and receipt storage; uncertain effects never auto-retry."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable


class UncertainEffect(RuntimeError):
    """An effect needs explicit reconciliation before further work."""


def canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class EffectLedger:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._active: set[str] = set()
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS effects (
                    op_id TEXT PRIMARY KEY, intent TEXT NOT NULL,
                    identity TEXT, receipt TEXT);
                CREATE TABLE IF NOT EXISTS observations (
                    sequence INTEGER PRIMARY KEY, op_id TEXT,
                    kind TEXT NOT NULL, payload TEXT NOT NULL, recorded REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS halt (reason TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS resolutions (
                    op_id TEXT PRIMARY KEY, binding TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS resolved_halts (
                    halt_rowid INTEGER PRIMARY KEY, op_id TEXT NOT NULL);
            """)

    @contextmanager
    def _db(self):
        with self._lock:
            db = sqlite3.connect(self.path, timeout=30)
            db.execute("PRAGMA synchronous=FULL")
            try:
                with db:
                    yield db
            finally:
                db.close()

    @staticmethod
    def _observe(db, op_id, kind, payload):
        db.execute("INSERT INTO observations(op_id,kind,payload,recorded) VALUES(?,?,?,?)",
                   (op_id, kind, canonical(payload), time.time()))

    def halt(self, reason: str) -> None:
        with self._db() as db:
            db.execute("INSERT INTO halt VALUES(?)", (reason,))
            self._observe(db, None, "halt", {"reason": reason})

    def check_halt(self) -> None:
        reason = None
        with self._db() as db:
            rows = db.execute("SELECT op_id FROM effects WHERE receipt IS NULL AND op_id NOT IN (SELECT op_id FROM resolutions)").fetchall()
            unresolved = [row[0] for row in rows if row[0] not in self._active]
            existing = db.execute("SELECT reason FROM halt WHERE rowid NOT IN (SELECT halt_rowid FROM resolved_halts) LIMIT 1").fetchone()
            if existing:
                reason = existing[0]
            elif unresolved:
                reason = f"Unresolved effects: {unresolved}"
                db.execute("INSERT INTO halt VALUES(?)", (reason,))
        if reason:
            raise UncertainEffect(reason)

    def begin(self, op_id: str, intent: dict) -> dict | None:
        encoded = canonical(intent)
        with self._lock:
            self.check_halt()
            problem = None
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT intent,receipt FROM effects WHERE op_id=?", (op_id,)).fetchone()
                if row:
                    if row[0] != encoded:
                        problem = f"Conflicting intent: {op_id}"
                    elif row[1] is not None:
                        return json.loads(row[1])
                    else:
                        problem = f"Unresolved effect cannot replay: {op_id}"
                    db.execute("INSERT INTO halt VALUES(?)", (problem,))
                else:
                    db.execute("INSERT INTO effects(op_id,intent) VALUES(?,?)", (op_id, encoded))
                    self._observe(db, op_id, "intent", intent)
            if problem:
                raise UncertainEffect(problem)
            self._active.add(op_id)
        return None

    def acknowledge(self, op_id: str, identity: dict) -> None:
        self._record(op_id, "identity", identity)

    def complete(self, op_id: str, receipt: dict) -> None:
        self._record(op_id, "receipt", receipt)
        with self._lock:
            self._active.discard(op_id)

    def _record(self, op_id: str, column: str, value: dict) -> None:
        encoded = canonical(value)
        problem = None
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT {column} FROM effects WHERE op_id=?", (op_id,)).fetchone()
            if row is None or (row[0] is not None and row[0] != encoded):
                problem = f"Missing or conflicting {column}: {op_id}"
                db.execute("INSERT INTO halt VALUES(?)", (problem,))
            elif row[0] is None:
                db.execute(f"UPDATE effects SET {column}=? WHERE op_id=?", (encoded, op_id))
                self._observe(db, op_id, column, value)
        if problem:
            raise UncertainEffect(problem)

    def lookup(self, op_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT receipt FROM effects WHERE op_id=?", (op_id,)).fetchone()
        return json.loads(row[0]) if row and row[0] is not None else None

    def effect(self, op_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT intent,identity,receipt FROM effects WHERE op_id=?", (op_id,)).fetchone()
        return dict(zip(("intent", "identity", "receipt"),
                        (json.loads(value) if value is not None else None for value in row))) if row else None

    def resolution(self, op_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT binding FROM resolutions WHERE op_id=?", (op_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def receipts(self, prefix: str) -> dict[str, dict]:
        with self._db() as db:
            rows = db.execute("SELECT op_id,receipt FROM effects WHERE receipt IS NOT NULL ORDER BY rowid").fetchall()
        return {op: json.loads(receipt) for op, receipt in rows if op.startswith(prefix)}

    def resolve_terminal(self, op_id: str, binding: dict) -> dict:
        """Append a checked resolution; original intent, failure and halts remain immutable."""
        encoded = canonical(binding)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT intent,identity,receipt FROM effects WHERE op_id=?", (op_id,)).fetchone()
            if not row or row[2] is not None or row[1] is None:
                raise ValueError("Only an identified unresolved worker can be resolved")
            previous = db.execute("SELECT binding FROM resolutions WHERE op_id=?", (op_id,)).fetchone()
            if previous:
                if previous[0] != encoded:
                    raise ValueError("Conflicting terminal resolution")
                return json.loads(previous[0])
            if binding.get("original_intent") != json.loads(row[0]) or binding.get("identity") != json.loads(row[1]):
                raise ValueError("Resolution does not bind original worker")
            halts = db.execute("SELECT rowid,reason FROM halt WHERE rowid NOT IN (SELECT halt_rowid FROM resolved_halts)").fetchall()
            if any(op_id not in reason for _, reason in halts):
                raise UncertainEffect("An unrelated halt still requires reconciliation")
            unresolved = db.execute("SELECT op_id FROM effects WHERE receipt IS NULL AND op_id NOT IN (SELECT op_id FROM resolutions)").fetchall()
            if any(other != op_id for (other,) in unresolved):
                raise UncertainEffect("Another unresolved effect still requires reconciliation")
            db.execute("INSERT INTO resolutions VALUES(?,?)", (op_id, encoded))
            for rowid, _ in halts:
                db.execute("INSERT INTO resolved_halts VALUES(?,?)", (rowid, op_id))
            self._observe(db, op_id, "terminal_resolution", binding)
        return binding

    def perform(self, op_id: str, intent: dict, action: Callable[[], dict]) -> dict:
        previous = self.begin(op_id, intent)
        if previous is not None:
            return previous
        try:
            receipt = action()
            self.complete(op_id, receipt)
            return receipt
        except BaseException:
            self.halt(f"Effect interrupted: {op_id}")
            raise
