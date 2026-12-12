"""Durable operational token accounting from repository-bound harness journals.

Only usage and identity fields enter the public projection. Journal offsets,
pending line fragments and measurements commit together for replay safety.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from stat import S_ISREG
from zoneinfo import ZoneInfo

from .usage import AppServerUsageCollector, _number, _stamp, registered_standalone_sources
from .operational_rollouts import OperationalRollouts

FIELDS = {"input_tokens": "inputTokens", "cached_input_tokens": "cachedInputTokens",
          "output_tokens": "outputTokens", "reasoning_output_tokens": "reasoningOutputTokens",
          "total_tokens": "totalTokens"}
PURPOSES = {"ready": "Find ready work", "reconcile": "Reconcile lifecycle",
            "assess_recovery": "Assess next step", "assess_reconciliation": "Assess lifecycle",
            "observe_recovery": "Read recovery status", "apply_recovery": "Publish recovery decision",
            "unblock": "Reassess blocker", "status": "Check status", "failure": "Record failure",
            "hold": "Hold item", "escalate": "Request user action", "decision": "Process decision",
            "blocked_items": "List blocked work", "blocked_count": "Count blocked work",
            "epic_complete": "Check epic completion", "context_reader": "Explain a decision",
            "efficiency_analyst": "Analyze harness efficiency", "estimator": "Estimate work",
            "coordinator": "Coordinate work", "merge": "Coordinate integration"}


def _key(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _sum(rows):
    return {key: sum(row[key] for row in rows if row.get(key) is not None)
            if any(row.get(key) is not None for row in rows) else None for key in FIELDS}


def retain_failed_projection(previous, current):
    """Keep saved history without labelling yesterday's usage as today's total."""
    if current.get("coverage") != "unavailable" or not (previous or {}).get("events"):
        return current
    days = [{**day, "coverage": "partial"} for day in previous["days"]]
    today = current.get("today")
    if today and not any(day["day"] == today for day in days):
        days.insert(0, {"day": today, **dict.fromkeys(FIELDS), "coverage": "partial", "event_count": 0, "unknown_events": 0})
    return {**previous, "today": today, "days": days, "coverage": "partial", "source_failed": True}


class _MissingJournal(FileNotFoundError):
    """Initial path inspection found no activity journal."""


class OperationalUsageCollector:
    """Persist metadata, cumulative high-water marks and bounded journal cursors."""

    def __init__(self, project, directory, reporting_timezone="UTC", byte_budget=16_000_000, codex_home=None):
        self.project = Path(project).resolve()
        self.directory = Path(directory)
        self.zone = ZoneInfo(reporting_timezone)
        self.byte_budget = byte_budget
        self.bytes_read = 0
        self.discovery = AppServerUsageCollector(self.project)
        self.rollouts = OperationalRollouts(codex_home, byte_budget)

    def _connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.directory / "operational-usage.sqlite", timeout=5)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
          CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS cursors(path TEXT PRIMARY KEY, inode INTEGER, offset INTEGER);
          CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS counters(thread TEXT PRIMARY KEY, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS samples(id TEXT PRIMARY KEY, call_id TEXT, at TEXT, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS gaps(id TEXT PRIMARY KEY, reason TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS legacy(id TEXT PRIMARY KEY, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS legacy_revisions(id TEXT, revision TEXT, data TEXT NOT NULL,
            PRIMARY KEY(id, revision));
        """)
        self.rollouts.prepare(db)
        binding = str(self.project)
        prior = db.execute("SELECT value FROM metadata WHERE key='project'").fetchone()
        if prior and prior[0] != binding:
            db.close()
            raise ValueError("Operational usage storage belongs to another repository")
        db.execute("INSERT OR IGNORE INTO metadata VALUES('project',?)", (binding,))
        return db

    @staticmethod
    def _get(db, table, key):
        row = db.execute(f"SELECT data FROM {table} WHERE {'thread' if table == 'counters' else 'id'}=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _save(db, table, key, value):
        db.execute(f"INSERT OR REPLACE INTO {table} VALUES(?,?)", (key, json.dumps(value)))

    @staticmethod
    def _gap(db, key, reason):
        db.execute("INSERT OR REPLACE INTO gaps VALUES(?,?)", (key, reason))

    def _call(self, db, run, invocation, event):
        key = _key(str(run), invocation)
        call = self._get(db, "calls", key)
        if call is None:
            request = self.discovery._request(run / invocation)
            role = request.get("role") or event.get("role")
            item = (request.get("item") or {}).get("id") or event.get("item")
            call = {"invocation_id": invocation, "purpose": PURPOSES.get(request.get("action"),
                    PURPOSES.get(role, str(role or "Unidentified call").replace("_", " "))),
                    "item_id": item, "attribution": "item" if item else "operational" if request.get("role") else "unknown",
                    "started_at": None, "outcome": "unknown", "fragment": "", "threads": [], "turns": [], "gaps": []}
        # A later authoritative item association always removes usage from operational totals.
        if event.get("item"):
            call.update(item_id=event["item"], attribution="item")
        elif call["attribution"] == "unknown":
            request = self.discovery._request(run / invocation)
            if request.get("role"):
                item = (request.get("item") or {}).get("id")
                call.update(item_id=item, attribution="item" if item else "operational")
                call["purpose"] = PURPOSES.get(request.get("action"), PURPOSES.get(request["role"], request["role"].replace("_", " ")))
        return key, call

    def _consume(self, db, call_id, call, event, stamp):
        if event.get("event") == "thread_started" and isinstance(event.get("thread"), str):
            thread = event["thread"]
            if thread not in call["threads"]:
                call["threads"].append(thread)
            if self._get(db, "counters", thread) is None:
                self._save(db, "counters", thread, {key: 0 for key in FIELDS})
            return
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return
        if event.get("method") == "turn/completed":
            call["outcome"] = (payload.get("turn") or {}).get("status", "unknown")
        if event.get("method") != "thread/tokenUsage/updated":
            return
        thread, turn = payload.get("threadId"), payload.get("turnId")
        if not isinstance(thread, str) or not isinstance(turn, str):
            call["gaps"] = sorted(set(call["gaps"]) | {"Unidentified token measurement"})
            return
        identity = [thread, turn]
        if identity not in call["turns"]:
            call["turns"].append(identity)
        raw = (payload.get("tokenUsage") or {}).get("total") or {}
        current = {key: _number(raw.get(native)) for key, native in FIELDS.items()}
        prior = self._get(db, "counters", thread)
        sample_id = _key(thread, turn, current)
        if db.execute("SELECT 1 FROM samples WHERE id=?", (sample_id,)).fetchone():
            return
        if prior is None:
            call["gaps"] = sorted(set(call["gaps"]) | {"Missing thread baseline"})
            self._save(db, "counters", thread, {**current, "baseline_unknown": True})
            return
        if prior.get("baseline_unknown") and all(current[k] == prior.get(k) for k in FIELDS):
            return  # Repeating an unknown baseline cannot prove a measured zero.
        # Late cumulative duplicates never move the high-water mark backwards.
        if any(current[k] is not None and prior.get(k) is not None and current[k] < prior[k] for k in FIELDS):
            call["gaps"] = sorted(set(call["gaps"]) | {"Out-of-order counter; lower sample excluded"})
            return
        delta = {k: current[k] - prior[k] if current[k] is not None and prior.get(k) is not None else None for k in FIELDS}
        # Missing metrics stay unknown; do not silently rebase them to zero.
        self._save(db, "counters", thread, current)
        if any(delta[k] is None for k in FIELDS):
            call["gaps"] = sorted(set(call["gaps"]) | {"Incomplete token measurement"})
        for subset, parent in (("cached_input_tokens", "input_tokens"), ("reasoning_output_tokens", "output_tokens")):
            if delta[subset] is not None and delta[parent] is not None and delta[subset] > delta[parent]:
                delta[subset] = None
                call["gaps"] = sorted(set(call["gaps"]) | {"Invalid token subset"})
        if delta["total_tokens"] is None and delta["input_tokens"] is not None and delta["output_tokens"] is not None:
            delta["total_tokens"] = delta["input_tokens"] + delta["output_tokens"]
        db.execute("INSERT INTO samples VALUES(?,?,?,?)", (sample_id, call_id, stamp,
            json.dumps({**delta, "thread_id": thread, "turn_id": turn})))

    def _event(self, db, run, event):
        invocation = event.get("invocation")
        if not isinstance(invocation, str) or len(invocation) != 32 or any(c not in "0123456789abcdef" for c in invocation):
            return
        try:
            stamp = datetime.fromtimestamp(int(event["timeUnixNano"]) / 1e9, timezone.utc).isoformat()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            stamp = None
        key, call = self._call(db, run, invocation, event)
        if event.get("event") == "agent_started":
            call["started_at"] = call["started_at"] or stamp
        elif event.get("event") == "agent_exited":
            call["outcome"] = "completed" if event.get("exit_code") == 0 else "failed"
            call["finished_at"] = stamp
        elif event.get("event") == "agent_output" and isinstance(event.get("text"), str):
            lines = (call["fragment"] + event["text"]).split("\n")
            call["fragment"] = lines.pop()
            if len(call["fragment"]) > 8_000_000:
                call["fragment"] = ""
                call["gaps"] = sorted(set(call["gaps"]) | {"Oversized output record"})
            for line in lines:
                if not line.lstrip().startswith("{"):
                    continue
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        self._consume(db, key, call, value, stamp)
                except (ValueError, TypeError):
                    call["gaps"] = sorted(set(call["gaps"]) | {"Unreadable output record"})
        self._save(db, "calls", key, call)

    def _read(self, db, log, remaining):
        if not self.discovery._safe(log.parent) or not self.discovery._safe(log):
            raise ValueError("Unsafe activity journal")
        try:
            stat = log.stat()
        except FileNotFoundError as error:
            raise _MissingJournal from error
        if not S_ISREG(stat.st_mode):
            raise ValueError("Activity journal is not a regular file")
        prior = db.execute("SELECT inode, offset FROM cursors WHERE path=?", (str(log),)).fetchone()
        offset = prior[1] if prior and prior[0] == stat.st_ino and prior[1] <= stat.st_size else 0
        if prior and offset == 0 and prior[1]:
            self._gap(db, str(log), "Journal rotated; previously measured usage retained")
        with log.open("rb") as stream:
            stream.seek(offset)
            while remaining > 0:
                line = stream.readline(min(8_000_001, remaining + 1))
                if not line:
                    break
                self.bytes_read += len(line)
                remaining -= len(line)
                if not line.endswith(b"\n"):
                    break
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        self._event(db, log.parent, value)
                except (ValueError, UnicodeError, TypeError):
                    self._gap(db, str(log) + ":" + str(offset), "Unreadable activity record")
                offset = stream.tell()
        db.execute("INSERT OR REPLACE INTO cursors VALUES(?,?,?)", (str(log), stat.st_ino, offset))
        return remaining, offset < stat.st_size

    def _is_standalone_probe(self, run, metadata):
        if run.name != "run-probe" or metadata.get("controller_started") is not False:
            return False
        try:
            logs, incomplete = self.discovery._invocation_logs(run, standalone=True)
        except OSError:
            return False
        return bool(logs) and not incomplete

    def collect(self, now=None, usage=None):
        projection, _, _ = self._observe(now, usage, include_items=False)
        return projection

    def observe(self, *, usage):
        """Return one transaction's projection, item turns and bound-source failure state."""
        return self._observe(None, usage, include_items=True)

    def _observe(self, now, usage, *, include_items):
        self.bytes_read = 0
        now = now or datetime.now(timezone.utc)
        deployments, diagnostics = self.discovery._deployments()
        standalone, registration_failures = registered_standalone_sources(self.project)
        journal_failed = False
        journal_gaps = [f"{name}: {action}" for name, action in registration_failures]
        pending, remaining = False, self.byte_budget
        with closing(self._connect()) as db, db:
            journals = dict.fromkeys((state / "activities.jsonl" for state in standalone))
            for deployment, metadata in sorted(deployments, key=lambda pair: str(pair[0])):
                for run in sorted(deployment.glob("run*")):
                    if run.is_dir():
                        journals[run / "activities.jsonl"] = metadata
            for log, metadata in journals.items():
                try:
                    remaining, catching_up = self._read(db, log, remaining)
                    pending = pending or catching_up
                except _MissingJournal:
                    prior_journal = db.execute("SELECT 1 FROM cursors WHERE path=?", (str(log),)).fetchone()
                    if prior_journal is not None:
                        journal_failed = True
                    elif log.parent in standalone:
                        # Registration alone supplies no evidence of controller activity.
                        continue
                    elif self._is_standalone_probe(log.parent, metadata):
                        journal_gaps.append(f"{log.parent.parent.name}/run-probe: Standalone probe has no activity journal")
                    else:
                        journal_failed = True
                except (OSError, ValueError):
                    journal_failed = True
            # Existing repository-bound CLI/App Server evidence supplies retained
            # history outside the current journal. Thread/turn identity wins over
            # source filenames; assigned evidence is retained to exclude overlaps.
            retained = [json.loads(data) for data, in db.execute("SELECT data FROM legacy")]
            identified_operations = {r.get("operation_id") for r in [*retained, *(usage or {}).get("records", [])]
                                     if r.get("operation_id") and r.get("thread_id") and r.get("turn_id")}
            for key, data in db.execute("SELECT id,data FROM legacy").fetchall():
                saved = json.loads(data)
                if (saved.get("operation_id") in identified_operations and not saved.get("thread_id")
                        and not saved.get("item_id") and not saved.get("has_item_attribution")):
                    db.execute("DELETE FROM legacy WHERE id=?", (key,))
            for row in (usage or {}).get("records", []):
                if row.get("thread_id") or row.get("operation_id"):
                    if (row.get("operation_id") in identified_operations and not row.get("thread_id")
                            and not row.get("item_id") and not row.get("has_item_attribution")):
                        continue
                    explicit = bool(row.get("thread_id") and row.get("turn_id") and row.get("identity_kind") == "explicit")
                    ordinal = bool(row.get("thread_id") and row.get("turn_id") and row.get("operation_id")
                                   and row.get("identity_kind") in ("ordinal", "operation_ordinal"))
                    old_key = _key("unknown", row.get("operation_id"), row.get("execution_id"))
                    key = (_key(row["thread_id"], row["turn_id"]) if explicit else
                           _key("ordinal", row["thread_id"], row["operation_id"], row["turn_id"]) if ordinal else old_key)
                    if ordinal:
                        # Replace the old unknown placeholder, retaining its audit revisions.
                        old = self._get(db, "legacy", old_key)
                        if not old or not (old.get("item_id") or old.get("has_item_attribution")):
                            db.execute("DELETE FROM legacy WHERE id=?", (old_key,))
                    prior = db.execute("SELECT data FROM legacy WHERE id=?", (key,)).fetchone()
                    if prior and (json.loads(prior[0]).get("item_id") or json.loads(prior[0]).get("has_item_attribution")):
                        continue
                    value = {k: row.get(k) for k in ("thread_id", "turn_id", "identity_kind", "invocation_id", "operation_id", "item_id", "has_item_attribution", "scope", "purpose", "agent", "started_unix", "completed_unix", "usage", "measurement_status", "execution_outcome")}
                    if not explicit and row.get("identity_kind") != "operation_ordinal":
                        value.update(usage={}, measurement_status="unknown")
                    encoded = json.dumps(value)
                    if prior and prior[0] == encoded:
                        continue
                    db.execute("INSERT OR IGNORE INTO legacy_revisions VALUES(?,?,?)", (key, _key(value), encoded))
                    if (prior and not value.get("item_id") and not value.get("has_item_attribution")
                            and not (ordinal and value["measurement_status"] == "unknown")):
                        previous = json.loads(prior[0])
                        if any(_number((previous.get("usage") or {}).get(k)) is not None and
                               (_number((value.get("usage") or {}).get(k)) is None or value["usage"][k] < previous["usage"][k]) for k in FIELDS):
                            self._gap(db, "legacy:" + key, "A later source read omitted or lowered previously measured fields; saved evidence retained")
                            continue
                    db.execute("INSERT OR REPLACE INTO legacy VALUES(?,?)", (key, json.dumps(value)))
            input_sources = (usage or {}).get("sources", [])
            input_failed = any(source.get("result") in {"failed", "failed_retained"}
                               and not source.get("eligibility_unknown") for source in input_sources)
            if any(source.get("result") != "success" for source in input_sources):
                diagnostics.append({"result": "partial"})
            calls = [json.loads(data) for data, in db.execute("SELECT data FROM calls")]
            legacy = [json.loads(data) for data, in db.execute("SELECT data FROM legacy")]
            discovery_failed, discovery_pending = self.rollouts.discover(
                db, self.discovery, deployments, standalone=standalone)
            threads = {thread for call in calls if call["attribution"] == "operational"
                       for thread in call["threads"]}
            threads.update(row["thread_id"] for row in legacy if row.get("thread_id") and
                           row.get("scope") == "harness" and not row.get("item_id") and not row.get("has_item_attribution"))
            threads.update(thread for thread, data in db.execute("SELECT thread,data FROM rollout_bindings")
                           if not json.loads(data).get("item_id") and not json.loads(data).get("excluded"))
            assigned = {thread for call in calls if call["attribution"] == "item" for thread in call["threads"]}
            assigned.update(row.get("thread_id") for row in legacy if row.get("item_id") or row.get("has_item_attribution"))
            threads.difference_update(assigned)
            rollout_failed, rollout_uncertain, rollout_pending = self.rollouts.observe(db, threads)
            # Coverage also describes historical gaps and deployments with unresolved
            # eligibility. A failed refresh means a read of a bound source failed.
            refresh_failed = input_failed or journal_failed or rollout_failed or discovery_failed
            pending = pending or rollout_pending or discovery_pending
            projection = self._projection(db, now, refresh_failed or rollout_uncertain or bool(diagnostics)
                                          or bool(registration_failures),
                                          pending, bool(deployments or standalone), journal_gaps)
            return projection, self._item_records(db) if include_items else [], refresh_failed

    def item_records(self):
        """Read retained item-attributed metadata without adding it to operational totals.

        The shared journal outlives disposable invocation output.log files. Its
        persisted identities also let item accounting recover linked native calls.
        """
        with closing(self._connect()) as db, db:
            return self._item_records(db)

    def _item_records(self, db):
        retained = {}
        for (encoded,) in db.execute("SELECT data FROM legacy"):
            row = json.loads(encoded)
            if not row.get("item_id"):
                continue
            identity = (row.get("thread_id"), row.get("turn_id"))
            if not all(identity):
                continue
            retained[identity] = {**row, "execution_id": row.get("invocation_id") or row.get("thread_id"),
                "identity_kind": "explicit" if row.get("measurement_status") != "unknown" else "unknown"}
        samples = {}
        for call_id, encoded in db.execute("SELECT call_id,data FROM samples"):
            sample = json.loads(encoded)
            samples.setdefault((call_id, sample.get("thread_id"), sample.get("turn_id")), []).append(sample)
        for call_id, encoded in db.execute("SELECT id,data FROM calls"):
            call = json.loads(encoded)
            if call.get("attribution") != "item" or not call.get("item_id"):
                continue
            start, finish = _stamp(call.get("started_at")), _stamp(call.get("finished_at"))
            for thread, turn in call.get("turns", []):
                measured = samples.get((call_id, thread, turn), [])
                counts = _sum(measured)
                complete = bool(measured) and not call.get("gaps") and all(counts.get(k) is not None for k in ("input_tokens", "output_tokens"))
                row = {"thread_id": thread, "turn_id": turn, "identity_kind": "explicit",
                    "execution_id": call["invocation_id"], "invocation_id": call["invocation_id"],
                    "item_id": call["item_id"], "usage": counts,
                    "started_unix": start.timestamp() if start else None,
                    "completed_unix": finish.timestamp() if finish else None,
                    "measurement_status": "measured" if complete else "partial" if measured else "missing",
                    "execution_outcome": call.get("outcome"), "source_kind": "journal"}
                # A journal with no baseline must not erase a retained measured turn.
                if measured or (thread, turn) not in retained:
                    retained[(thread, turn)] = row
        return list(retained.values())

    def _projection(self, db, now, failed, pending, available, journal_gaps):
        calls = {key: json.loads(data) for key, data in db.execute("SELECT id,data FROM calls")}
        legacy = [json.loads(row[0]) for row in db.execute("SELECT data FROM legacy")]
        assigned_operations = {r["operation_id"] for r in legacy if r.get("operation_id")
                               and (r.get("item_id") or r.get("has_item_attribution"))}
        thread_operations = {}
        explicit_threads = {turn[0] for call in calls.values() for turn in call["turns"]}
        assigned_threads = {turn[0] for call in calls.values() if call["attribution"] == "item" for turn in call["turns"]}
        assigned_threads.update(thread for call in calls.values() if call["attribution"] == "item" for thread in call["threads"])
        for row in legacy:
            thread = row.get("thread_id")
            thread_operations.setdefault(thread, set()).add(row.get("operation_id"))
            if row.get("identity_kind") not in ("ordinal", "operation_ordinal") and row.get("turn_id"):
                explicit_threads.add(thread)
            if row.get("item_id") or row.get("has_item_attribution"):
                assigned_threads.add(thread)
        assigned_turns = {tuple(turn) for call in calls.values() if call["attribution"] == "item" for turn in call["turns"]}
        assigned_turns.update((r["thread_id"], r["turn_id"]) for r in legacy if r.get("item_id") or r.get("has_item_attribution"))
        for call in calls.values():
            if any(tuple(turn) in assigned_turns for turn in call["turns"]):
                call["attribution"] = "item"
        recovered = self.rollouts.samples(db)
        recovered_by_thread = {}
        for sample in recovered:
            recovered_by_thread.setdefault(sample["thread_id"], []).append(sample)
        journal = [(call_id, at, json.loads(data)) for _, call_id, at, data in db.execute("SELECT * FROM samples")]
        historical = {thread: json.loads(data) for thread, data in db.execute("SELECT thread,data FROM rollout_bindings")}
        states = {thread: json.loads(data) for thread, data in db.execute("SELECT thread,data FROM rollout_states")}
        owners_by_thread, legacy_by_thread, journal_by_thread = {}, {}, {}
        for key, call in calls.items():
            if call["attribution"] == "operational":
                for thread in call["threads"]:
                    owners_by_thread.setdefault(thread, []).append((key, call))
        for row in legacy:
            if row.get("scope") == "harness" and row.get("operation_id") not in assigned_operations:
                legacy_by_thread.setdefault(row.get("thread_id"), []).append(row)
        for _, _, sample in journal:
            journal_by_thread.setdefault(sample.get("thread_id"), []).append(sample)
        replacements = {}
        unattributed_turns = 0
        for thread, samples in recovered_by_thread.items():
            if thread in assigned_threads:
                continue
            owners = owners_by_thread.get(thread, [])
            rows = legacy_by_thread.get(thread, [])
            binding = historical.get(thread)
            if len(owners) > 1 or len(thread_operations.get(thread, set())) > 1 or (not owners and not rows and not binding):
                continue
            if binding and (binding.get("item_id") or binding.get("excluded")):
                continue
            if binding and not owners and not rows:
                # The initial request proves only its first turn, not any later
                # human or item-assigned continuation on this session.
                first_turn = states.get(thread, {}).get("first_turn")
                unattributed_turns += len({sample["turn_id"] for sample in samples if sample["turn_id"] != first_turn})
                samples = [sample for sample in samples if sample["turn_id"] == first_turn]
                if not samples:
                    continue
            # Only replace older sources when the rollout covers all their saved
            # metrics. This migrates date allocation without losing saved usage.
            totals = _sum(samples)
            prior = [_sum(journal_by_thread.get(thread, []))]
            prior.append(_sum([row.get("usage") or {} for row in rows]))
            if any(_number(row.get(k)) is not None and (totals[k] is None or totals[k] < row[k]) for row in prior for k in FIELDS):
                continue
            saved_turns = {}
            for sample in journal_by_thread.get(thread, []):
                saved_turns.setdefault(sample["turn_id"], []).append(sample)
            turn_totals = {turn: _sum(values) for turn, values in saved_turns.items()}
            for row in rows:
                if row.get("identity_kind") == "explicit":
                    prior_turn = turn_totals.setdefault(row["turn_id"], {})
                    for metric, value in (row.get("usage") or {}).items():
                        if metric in FIELDS and _number(value) is not None:
                            prior_turn[metric] = max(prior_turn.get(metric) or 0, value)
            if any(any(_number(saved.get(k)) is not None and
                       (measured[k] is None or measured[k] < saved[k]) for k in FIELDS)
                   for turn, saved in turn_totals.items()
                   for measured in [_sum([sample for sample in samples if sample["turn_id"] == turn])]):
                continue
            # Explicit turn bindings do not authorize unrelated resumed turns.
            bound = {turn[1] for _, call in owners for turn in call["turns"] if turn[0] == thread}
            bound.update(row["turn_id"] for row in rows if row.get("identity_kind") == "explicit")
            ordinal = any(row.get("identity_kind") == "operation_ordinal" for row in rows)
            if not ordinal and not (binding and not owners and not rows) and any(sample["turn_id"] not in bound for sample in samples):
                continue
            if ordinal:
                state = states.get(thread, {})
                if not state.get("verified_complete") or state.get("inherited") or state.get("gaps"):
                    continue
                if len({sample["turn_id"] for sample in samples}) != len(rows):
                    explicit_threads.add(thread)
                    continue
            if owners:
                owner_id, call = owners[0]
            elif rows:
                row = rows[0]
                owner_id = "rollout:" + thread
                call = {"invocation_id": row.get("invocation_id") or (str(row.get("operation_id") or "call") + ":" + _key(thread)[:16]),
                        "purpose": PURPOSES.get(row.get("purpose"), PURPOSES.get(row.get("agent"), "Operational call")),
                        "outcome": row.get("execution_outcome"), "gaps": [], "attribution": "operational"}
            else:
                owner_id = "rollout:" + thread
                call = {"invocation_id": owner_id, "purpose": PURPOSES.get(binding.get("action"), PURPOSES.get(binding["role"], "Operational call")),
                        "outcome": states.get(thread, {}).get("first_turn_outcome", "unknown"), "gaps": [], "attribution": "operational"}
            replacements[thread] = (owner_id, call, samples)
        groups, turn_samples = {}, {}
        effective_samples = [(call_id, at, sample) for call_id, at, sample in journal if sample.get("thread_id") not in replacements]
        for thread, (call_id, call, samples) in replacements.items():
            calls[call_id] = call
            effective_samples.extend((call_id, sample["at"], sample) for sample in samples)
        for call_id, at, sample in effective_samples:
            call = calls[call_id]
            if call["attribution"] != "operational":
                continue
            identity = (sample.get("thread_id"), sample.get("turn_id"))
            turn_samples.setdefault(identity, []).append(sample)
            stamp = _stamp(at)
            day = stamp.astimezone(self.zone).date().isoformat() if stamp else "unallocated"
            key = (call_id, day)
            row = groups.setdefault(key, {"event_id": call["invocation_id"], "purpose": call["purpose"],
                "day": day, "timestamp": at, "outcome": call["outcome"], "gaps": call["gaps"], "measurements": []})
            row["measurements"].append({**sample, "timestamp": at})
        observed = {key[0] for key in groups}
        for call_id, call in calls.items():
            if call["attribution"] != "item" and call_id not in observed:
                stamp = _stamp(call["started_at"])
                day = stamp.astimezone(self.zone).date().isoformat() if stamp else "unallocated"
                groups[(call_id, day)] = {"event_id": call["invocation_id"], "purpose": call["purpose"], "day": day,
                    "timestamp": call["started_at"], "outcome": call["outcome"], "gaps": call["gaps"], "measurements": []}
        events = []
        for row in groups.values():
            measurements = row.pop("measurements")
            row["allocations"] = [{"timestamp": sample["timestamp"], **{k: sample.get(k) for k in FIELDS},
                "model": sample.get("model"), "context_input": sample.get("context_input"),
                "coverage": "partial" if row["gaps"] or any(sample.get(k) is None for k in FIELDS) else "measured"}
                for sample in measurements]
            row.update(_sum(measurements))
            row["coverage"] = "unknown" if not measurements else "partial" if row["gaps"] or any(v.get(k) is None for v in measurements for k in FIELDS) else "measured"
            events.append(row)
        for row in legacy:
            identity = (row["thread_id"], row["turn_id"])
            if row["thread_id"] in replacements:
                continue
            if (identity in assigned_turns or row.get("item_id") or row.get("has_item_attribution")
                    or row.get("operation_id") in assigned_operations or row.get("scope") != "harness"):
                continue
            stamp = _stamp(row.get("completed_unix")) or _stamp(row.get("started_unix"))
            usage = {k: _number((row.get("usage") or {}).get(k)) for k in FIELDS}
            ordinal = row.get("identity_kind") in ("ordinal", "operation_ordinal")
            if ordinal and (row["thread_id"] in explicit_threads or row["thread_id"] in assigned_threads
                            or len(thread_operations[row["thread_id"]]) != 1):
                usage = dict.fromkeys(FIELDS)
            if usage["total_tokens"] is None and usage["input_tokens"] is not None and usage["output_tokens"] is not None:
                usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
            measured = _sum(turn_samples.get(identity, []))
            if identity in turn_samples:
                usage = {k: max(0, usage[k] - (measured[k] or 0)) if usage[k] is not None else None for k in FIELDS}
                if not any(v for v in usage.values() if v is not None):
                    continue
            events.append({"event_id": row.get("invocation_id") or (str(row.get("operation_id") or "call") + ":" + _key(*identity)[:16]),
                "purpose": PURPOSES.get(row.get("purpose"), PURPOSES.get(row.get("agent"), row.get("agent") or "Operational call")),
                "day": stamp.astimezone(self.zone).date().isoformat() if stamp else "unallocated",
                "timestamp": stamp.isoformat() if stamp else None, "outcome": row.get("execution_outcome"),
                "coverage": "measured" if identity not in turn_samples and row.get("measurement_status") in ("measured", "recorded_zero") and all(usage[k] is not None for k in FIELDS) else "partial" if usage["total_tokens"] is not None else "unknown",
                "gaps": ["CLI completion identified within one operation; overlapping or resumed streams remain unknown" if ordinal else
                         "Retained turn evidence; journal measurements subtracted; remainder allocated at recorded completion or start"], **usage})
        # Multiple non-overlapping source pieces for one call/day are one event.
        merged = {}
        for row in events:
            if not row.get("allocations"):
                row["allocations"] = [{"timestamp": row["timestamp"], **{k: row.get(k) for k in FIELDS},
                                       "coverage": row["coverage"]}]
            key = (row["event_id"], row["day"])
            if key in merged:
                prior = merged[key]
                totals = _sum([prior, row])
                prior.update(totals)
                prior["allocations"].extend(row["allocations"])
                prior["coverage"] = "partial" if prior["coverage"] != "measured" or row["coverage"] != "measured" else "measured"
                prior["gaps"] = sorted(set(prior["gaps"]) | set(row["gaps"]))
            else:
                merged[key] = row
        events = list(merged.values())
        gaps = [row[0] for row in db.execute("SELECT DISTINCT reason FROM gaps")]
        gaps.extend(journal_gaps)
        eligible_history = {thread for thread, binding in historical.items() if not binding.get("item_id") and not binding.get("excluded")}
        active_threads = (set(owners_by_thread) | set(legacy_by_thread) | eligible_history) - assigned_threads - {None}
        active_states = [states.get(thread, {}) for thread in active_threads]
        missing_rollouts = sum(bool(state.get("error")) for state in active_states)
        incomplete_rollouts = sum(not state.get("complete") and not state.get("error") for state in active_states)
        uncertain_rollouts = sum(bool(state.get("gaps") or state.get("inherited")) for state in active_states)
        if missing_rollouts:
            gaps.append(f"Rollout recovery: {missing_rollouts} bound sessions are unavailable; saved measurements are retained")
        if incomplete_rollouts:
            gaps.append(f"Rollout recovery: {incomplete_rollouts} bound sessions are still being read")
        if uncertain_rollouts:
            gaps.append(f"Rollout recovery: {uncertain_rollouts} sessions have incomplete counters or an unproven inherited-history boundary")
        if unattributed_turns:
            gaps.append(f"Rollout recovery: {unattributed_turns} later session turns are excluded because their operational scope is unproven")
        today = now.astimezone(self.zone).date().isoformat()
        days = sorted({row["day"] for row in events} | {today}, reverse=True)
        daily = []
        for day in days:
            rows = [row for row in events if row["day"] == day]
            totals = _sum(rows)
            daily.append({"day": day, **totals, "event_count": len(rows),
                          "unknown_events": sum(row["coverage"] == "unknown" for row in rows),
                          "coverage": "partial" if failed or pending or gaps or not rows or any(row["coverage"] != "measured" for row in rows) else "retained"})
        return {"timezone": str(self.zone), "today": today, "days": daily, "events": events,
                "coverage": "partial" if failed or pending or gaps or any(row["coverage"] != "measured" for row in events) else "retained" if events else "unavailable",
                "catching_up": pending, "source_failed": failed,
                "rollout_recovery": {"bound_threads": len(active_threads), "discovered_threads": len(eligible_history - assigned_threads),
                                     "excluded_threads": len(set(historical) - (eligible_history - assigned_threads)), "reconciled_threads": len(replacements),
                                     "unavailable_threads": missing_rollouts, "incomplete_threads": incomplete_rollouts,
                                     "uncertain_threads": uncertain_rollouts, "unattributed_turns": unattributed_turns},
                "gaps": gaps,
                "generated_at": now.isoformat()}
