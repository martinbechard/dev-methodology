"""Recover token metadata for explicitly bound operational threads.

The Codex index and rollouts are read-only. Only identities, counters, timestamps
and cursors enter the accounting database; prompts and responses never do.
"""
from contextlib import ExitStack, closing
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import zstandard

from .usage import _number, _stamp

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens",
          "reasoning_output_tokens", "total_tokens")

# A compressed stream cannot serialize its decoder state. Retain only a bounded
# number of live readers between refreshes. After process restart, replay is also
# charged to the byte budget and advances over successive refreshes.
_READERS = OrderedDict()
_READER_LOCK = threading.RLock()


def _close_reader(key):
    reader = _READERS.pop(key, None)
    if reader:
        reader["stack"].close()


def _reader(key, path, signature, offset):
    reader = _READERS.get(key)
    if reader and (reader["signature"] != signature or reader["position"] > offset):
        _close_reader(key)
        reader = None
    if reader is None:
        stack = ExitStack()
        try:
            raw = stack.enter_context(path.open("rb"))
            if path.suffix == ".zst":
                import io
                decoded = stack.enter_context(zstandard.ZstdDecompressor().stream_reader(raw))
                stream = stack.enter_context(io.BufferedReader(decoded))
                position = 0
            else:
                raw.seek(offset)
                stream, position = raw, offset
            reader = {"stack": stack, "stream": stream, "position": position, "signature": signature}
            _READERS[key] = reader
        except BaseException:
            stack.close()
            raise
    _READERS.move_to_end(key)
    while len(_READERS) > 4:
        _close_reader(next(iter(_READERS)))
    return reader


class OperationalRollouts:
    def __init__(self, home=None, byte_budget=16_000_000):
        self.home = Path(home or os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
        self.byte_budget = byte_budget
        self.bytes_read = 0

    @staticmethod
    def prepare(db):
        db.executescript("""
          CREATE TABLE IF NOT EXISTS rollout_states(thread TEXT PRIMARY KEY, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS rollout_samples(id TEXT PRIMARY KEY, thread TEXT, turn TEXT,
            at TEXT, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS rollout_requests(path TEXT PRIMARY KEY, signature TEXT, digest TEXT, data TEXT);
          CREATE TABLE IF NOT EXISTS rollout_bindings(thread TEXT PRIMARY KEY, data TEXT NOT NULL);
        """)

    def discover(self, db, discovery, deployments, limit=200, *, standalone=()):
        """Admit session identities, never guessed request-to-invocation pairs.

        A retained request from a repository-bound deployment, exact canonical
        request equality in the index, and the indexed project cwd must agree.
        Repeated templates identify eligibility, not an invocation or its count.
        """
        pending = failed = False
        remaining = self.byte_budget
        cursor = db.execute("SELECT value FROM metadata WHERE key='rollout_request_cursor'").fetchone()
        after_path = cursor[0] if cursor else ""
        paths = {p for deployment, _ in deployments for p in deployment.glob("run*/*/request.json")}
        paths.update(p for state in standalone for p in state.glob("*/request.json"))
        paths = sorted(paths, key=str)
        candidates = [p for p in paths if str(p) > after_path]
        last_path = after_path
        self.requests_checked = 0
        for path in candidates[:limit]:
            if remaining <= 0:
                break
            last_path = str(path)
            self.requests_checked += 1
            try:
                if not discovery._safe(path) or not path.is_file() or path.stat().st_size > 65536:
                    continue
                stat = path.stat()
                signature = json.dumps([stat.st_ino, stat.st_size, stat.st_mtime_ns])
                prior = db.execute("SELECT signature FROM rollout_requests WHERE path=?", (str(path),)).fetchone()
                if prior and prior[0] == signature:
                    continue
                with path.open("rb") as stream:
                    raw = stream.read(65537)
                remaining -= len(raw)
                if len(raw) != stat.st_size:
                    pending = True
                    continue
                request = json.loads(raw)
                identity = discovery._request(path.parent)
                if not isinstance(request, dict) or not identity.get("role"):
                    continue
                fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
                db.execute("INSERT OR REPLACE INTO rollout_requests VALUES(?,?,?,?)",
                           (str(path), signature, fingerprint, json.dumps(identity)))
            except (OSError, ValueError):
                failed = True
        more_requests = bool(paths and str(paths[-1]) > last_path)
        db.execute("INSERT OR REPLACE INTO metadata VALUES('rollout_request_cursor',?)",
                   (last_path if more_requests else "",))
        if not more_requests:
            db.execute("INSERT OR REPLACE INTO metadata VALUES('rollout_requests_scanned','true')")
        pending_requests = not db.execute("SELECT 1 FROM metadata WHERE key='rollout_requests_scanned'").fetchone()
        templates = {digest: json.loads(data) for digest, data in db.execute("SELECT digest,data FROM rollout_requests")
                     if not (json.loads(data).get("item") or {}).get("id") and json.loads(data).get("role") in ("access", "merge")}
        if not templates:
            return failed, pending_requests
        cursor = db.execute("SELECT value FROM metadata WHERE key='rollout_discovery_cursor'").fetchone()
        after = json.loads(cursor[0]) if cursor else [0, ""]
        catalog = hashlib.sha256(json.dumps(sorted(templates)).encode()).hexdigest()
        old_catalog = db.execute("SELECT value FROM metadata WHERE key='rollout_request_catalog'").fetchone()
        if not old_catalog or old_catalog[0] != catalog:
            after = [0, ""]
            db.execute("INSERT OR REPLACE INTO metadata VALUES('rollout_request_catalog',?)", (catalog,))
        try:
            with closing(sqlite3.connect((self.home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True, timeout=.2)) as index:
                rows = index.execute("SELECT id,first_user_message,updated_at,source,originator,attached_thread_parent_id,thread_source "
                                     "FROM threads WHERE cwd=? AND (updated_at>? OR (updated_at=? AND id>?)) "
                                     "ORDER BY updated_at,id LIMIT ?",
                                     (str(discovery.project), after[0], after[0], after[1], limit)).fetchall()
                for thread, message, updated, source, originator, parent, thread_source in rows:
                    existing = db.execute("SELECT data FROM rollout_bindings WHERE thread=?", (thread,)).fetchone()
                    if existing:
                        saved = json.loads(existing[0])
                        saved["excluded"] = True
                        db.execute("UPDATE rollout_bindings SET data=? WHERE thread=?", (json.dumps(saved), thread))
                    if (source != "vscode" or originator != "codex_python_sdk" or parent or thread_source is not None or
                            index.execute("SELECT 1 FROM thread_spawn_edges WHERE child_thread_id=?", (thread,)).fetchone()):
                        continue
                    try:
                        request = json.loads(message)
                    except ValueError:
                        continue
                    fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
                    if fingerprint not in templates:
                        continue
                    identity = templates[fingerprint]
                    value = {"request_sha256": fingerprint, "role": identity["role"], "action": identity.get("action"),
                             "item_id": (identity.get("item") or {}).get("id"), "cwd": str(discovery.project),
                             "source": source, "originator": originator}
                    db.execute("INSERT OR REPLACE INTO rollout_bindings VALUES(?,?)", (thread, json.dumps(value)))
                pending = len(rows) == limit
                # Revisit the final timestamp on the next completed pass. Index
                # timestamps have one-second granularity; late peers can sort earlier.
                next_cursor = [rows[-1][2], rows[-1][0] if pending else ""] if rows else [after[0], ""]
                db.execute("INSERT OR REPLACE INTO metadata VALUES('rollout_discovery_cursor',?)",
                           (json.dumps(next_cursor),))
        except sqlite3.Error:
            failed = True
        return failed, pending or pending_requests

    def _path(self, filename):
        path = Path(filename)
        if not path.exists():
            # Codex archival can retain the original index path after compression.
            choices = [Path(str(path) + ".zst"), self.home / "archived_sessions" / path.name,
                       self.home / "archived_sessions" / (path.name + ".zst")]
            existing = list({p for p in choices if p.is_file()})
            if len(existing) == 1:
                path = existing[0]
        if path.is_symlink():
            raise ValueError("Rollout path is outside session storage")
        resolved = path.resolve()
        if not any(resolved.is_relative_to(self.home / directory)
                   for directory in ("sessions", "archived_sessions")):
            raise ValueError("Rollout path is outside session storage")
        return path

    def _consume(self, db, thread, state, event):
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return
        kind, action = event.get("type"), payload.get("type")
        if kind == "session_meta":
            if not state["identified"]:
                if payload.get("id") != thread:
                    raise ValueError("Rollout identity mismatch")
                if state.get("expected_cwd") and (not payload.get("cwd") or Path(payload["cwd"]).resolve() != Path(state["expected_cwd"])):
                    raise ValueError("Rollout project binding mismatch")
                if state.get("historical") and (payload.get("source") != "vscode" or
                        payload.get("originator") != "codex_python_sdk" or payload.get("thread_source") is not None or
                        payload.get("parent_thread_id") or payload.get("forked_from_id")):
                    raise ValueError("Historical rollout lacks independent harness provenance")
                state["identified"] = True
                state["inherited"] = bool(payload.get("forked_from_id") or payload.get("parent_thread_id"))
            elif not state["inherited"] and payload.get("id") != thread:
                raise ValueError("Unexpected embedded thread")
            return
        if not state["identified"]:
            raise ValueError("Missing rollout identity")
        if state["inherited"]:
            # Require the native identity-bearing boundary, never a timestamp or
            # a UUID prefix guess, before admitting child measurements.
            if action == "thread_settings_applied" and payload.get("thread_id") == thread:
                state["inherited"] = False
            elif action == "token_count":
                total = (payload.get("info") or {}).get("total_token_usage")
                if isinstance(total, dict):
                    state["baseline"] = {key: _number(total.get(key)) for key in FIELDS}
            return
        if kind == "turn_context" or action == "task_started":
            if isinstance(payload.get("turn_id"), str):
                if state["turn"] != payload["turn_id"]:
                    state["model"] = None
                state["turn"] = payload["turn_id"]
                state["first_turn"] = state.get("first_turn") or state["turn"]
            if kind == "turn_context":
                state["model"] = payload.get("model") if isinstance(payload.get("model"), str) else None
        if action == "task_complete":
            state["outcome"] = "completed"
        elif action in ("task_aborted", "turn_aborted"):
            state["outcome"] = "failed"
        if action in ("task_complete", "task_aborted", "turn_aborted") and (payload.get("turn_id") or state["turn"]) == state.get("first_turn"):
            state["first_turn_outcome"] = state["outcome"]
        if kind != "event_msg" or action != "token_count":
            return
        info = payload.get("info") or {}
        total = info.get("total_token_usage")
        if not isinstance(total, dict):
            return
        current = {key: _number(total.get(key)) for key in FIELDS}
        prior = state["baseline"]
        if current == prior:
            return
        if any(current[k] is not None and prior[k] is not None and current[k] < prior[k] for k in FIELDS):
            state["gaps"] = sorted(set(state["gaps"]) | {"Rollout counter decreased"})
            return
        # Repacking or replacing a file may expose intermediate counters that
        # the prior source omitted. Never count their overlapping intervals again.
        retained = state.get("retained_baseline", {})
        baseline = {k: max(prior[k], retained.get(k) or 0) if prior[k] is not None else None for k in FIELDS}
        delta = {k: max(0, current[k] - baseline[k]) if current[k] is not None and baseline[k] is not None else None for k in FIELDS}
        state["baseline"] = current
        if retained and all(current[k] is None or (retained.get(k) is not None and current[k] <= retained[k]) for k in FIELDS):
            return
        stamp = _stamp(event.get("timestamp"))
        if not state["turn"] or stamp is None:
            state["gaps"] = sorted(set(state["gaps"]) | {"Unidentified rollout measurement"})
            return
        for subset, parent in (("cached_input_tokens", "input_tokens"), ("reasoning_output_tokens", "output_tokens")):
            if delta[subset] is not None and delta[parent] is not None and delta[subset] > delta[parent]:
                delta[subset] = None
        if delta["total_tokens"] is None and delta["input_tokens"] is not None and delta["output_tokens"] is not None:
            delta["total_tokens"] = delta["input_tokens"] + delta["output_tokens"]
        identity = hashlib.sha256(json.dumps([thread, state["turn"], current]).encode()).hexdigest()
        last = info.get("last_token_usage") or {}
        exact_call = isinstance(last, dict) and all(
            delta[k] is not None and delta[k] == _number(last.get(k))
            for k in ("input_tokens", "cached_input_tokens", "output_tokens")
        )
        sample = {**delta, "model": state.get("model"),
                  "context_input": delta["input_tokens"] if exact_call else None}
        db.execute("INSERT OR IGNORE INTO rollout_samples VALUES(?,?,?,?,?)",
                   (identity, thread, state["turn"], stamp.isoformat(), json.dumps(sample)))
        state["retained_baseline"] = {k: max(current[k], retained.get(k) or 0) if current[k] is not None else retained.get(k) for k in FIELDS}

    def collect(self, db, threads):
        failed, uncertain, pending = self.observe(db, threads)
        return failed or uncertain, pending

    def observe(self, db, threads):
        """Read the budget plus at most one 8 MB record per refresh.

        Compressed replay consumes the same budget as new bytes. No decompressed
        transcript is written to disk; unchanged sources need no transcript read.
        """
        with _READER_LOCK:
            return self._collect(db, threads)

    def _collect(self, db, threads):
        self.bytes_read = 0
        failed = uncertain = pending = False
        if not threads:
            return failed, uncertain, pending
        try:
            database_path = db.execute("PRAGMA database_list").fetchone()[2]
            with closing(sqlite3.connect((self.home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True, timeout=.2)) as index:
                for thread in sorted(threads):
                    if self.bytes_read >= self.byte_budget:
                        pending = True
                        break
                    saved = db.execute("SELECT data FROM rollout_states WHERE thread=?", (thread,)).fetchone()
                    state = json.loads(saved[0]) if saved else {}
                    cache_key = (database_path, thread)
                    binding = db.execute("SELECT data FROM rollout_bindings WHERE thread=?", (thread,)).fetchone()
                    expected_cwd = json.loads(binding[0])["cwd"] if binding else None
                    try:
                        row = index.execute("SELECT rollout_path FROM threads WHERE id=?", (thread,)).fetchone()
                        if not row:
                            raise ValueError("Bound thread is absent from index")
                        path = self._path(row[0])
                        stat = path.stat()
                        signature = [str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns]
                        if state.get("signature") == signature and state.get("complete"):
                            continue
                        if not state or state.get("signature", [])[:2] != signature[:2] or stat.st_size < state["signature"][2]:
                            state = {"retained_baseline": state.get("retained_baseline", {}),
                                     "verified_complete": state.get("verified_complete", False),
                                     "first_turn": state.get("first_turn"),
                                     "first_turn_outcome": state.get("first_turn_outcome", "unknown"),
                                     "expected_cwd": expected_cwd,
                                     "historical": bool(binding),
                                     "signature": signature, "offset": 0, "identified": False, "inherited": False,
                                     "turn": None, "baseline": dict.fromkeys(FIELDS, 0), "gaps": []}
                        state["signature"] = signature
                        reader = _reader(cache_key, path, signature, state["offset"])
                        stream = reader["stream"]
                        state["complete"] = False
                        while reader["position"] < state["offset"] and self.bytes_read < self.byte_budget:
                            skipped = stream.read(min(state["offset"] - reader["position"], self.byte_budget - self.bytes_read))
                            if not skipped:
                                raise ValueError("Rollout truncated before saved cursor")
                            reader["position"] += len(skipped)
                            self.bytes_read += len(skipped)
                        if reader["position"] == state["offset"]:
                            while self.bytes_read < self.byte_budget:
                                line = stream.readline(8_000_001)
                                self.bytes_read += len(line)
                                reader["position"] += len(line)
                                if not line:
                                    state["complete"] = True
                                    break
                                if not line.endswith(b"\n"):
                                    if len(line) > 8_000_000:
                                        raise ValueError("Oversized rollout record")
                                    break
                                event = json.loads(line)
                                if isinstance(event, dict):
                                    self._consume(db, thread, state, event)
                                state["offset"] += len(line)
                        state.pop("error", None)
                        pending = pending or not state["complete"]
                        if state["complete"]:
                            state["verified_complete"] = True
                            _close_reader(cache_key)
                        uncertain = uncertain or bool(state["gaps"]) or state["inherited"]
                    except (OSError, ValueError, zstandard.ZstdError) as error:
                        # Keep all previously measured samples. The next refresh
                        # retries from the durable cursor when the source returns.
                        state["error"] = type(error).__name__
                        _close_reader(cache_key)
                        failed = True
                    db.execute("INSERT OR REPLACE INTO rollout_states VALUES(?,?)", (thread, json.dumps(state)))
        except sqlite3.Error:
            failed = True
        return failed, uncertain, pending

    @staticmethod
    def samples(db):
        return [{"thread_id": thread, "turn_id": turn, "at": at, **json.loads(data)}
                for thread, turn, at, data in db.execute("SELECT thread,turn,at,data FROM rollout_samples")]
