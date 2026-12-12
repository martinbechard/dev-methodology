"""Keep publication progress independent of bounded notification history.

Only hashes of complete records are retained. A bounded overlap can establish
continuity after the producer replaces a file with its tail; ambiguous history
is reported as unavailable, never asserted to contain new incidents.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import secrets
from collections import deque

from . import notifications as notices

TAIL_RECORDS = 512
MAX_STREAMS = 128
MAX_SCAN = 8 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def overlap(stream, tail, size):
    """Return the end of the unique longest retained suffix, in linear time."""
    if not tail or size > MAX_SCAN:
        return None
    stream.seek(0)
    parts = stream.read(size).split(b'\n')[:-1]
    pattern = [entry[0] for entry in reversed(tail)]
    prefix = [0] * len(pattern)
    matched = 0
    for index in range(1, len(pattern)):
        while matched and pattern[index] != pattern[matched]:
            matched = prefix[matched - 1]
        if pattern[index] == pattern[matched]:
            matched += 1
        prefix[index] = matched
    ends, offset = [], 0
    for part in parts:
        offset += len(part) + 1
        ends.append(offset)
    matched = best = count = 0
    endpoint = None
    for index in range(len(parts) - 1, -1, -1):
        value = digest(parts[index] + b'\n')
        while matched and (matched == len(pattern) or value != pattern[matched]):
            matched = prefix[matched - 1]
        if value == pattern[matched]:
            matched += 1
        if matched > best:
            best, count, endpoint = matched, 1, ends[index + matched - 1]
        elif matched and matched == best:
            count += 1
    return endpoint if best and count == 1 else None


class StreamProgress:
    def __init__(self, store, path, stream):
        self.store = store
        self.key = digest(str(path).encode())
        stat = os.fstat(stream.fileno())
        identity = [stat.st_dev, stat.st_ino]
        saved = store.db.execute("SELECT state FROM notification_streams WHERE source=?", (self.key,)).fetchone()
        state = json.loads(saved[0]) if saved else None
        self.generation = state['generation'] if state else secrets.token_hex(16)
        self.offset = state['offset'] if state else 0
        self.tail = deque(state['tail'] if state else [], maxlen=TAIL_RECORDS)
        self.replay_tail = deque(maxlen=TAIL_RECORDS)
        if state and identity != state['identity']:
            endpoint = overlap(stream, self.tail, stat.st_size)
            self.generation = secrets.token_hex(16)
            self.offset = endpoint if endpoint is not None else stat.st_size
            self.tail.clear()
            if endpoint is None:
                self.unavailable()
        elif state:
            # Also detect truncate-and-rewrite between polls when size grew again.
            changed = stat.st_size < self.offset
            if not changed and self.tail:
                stream.seek(self.offset - self.tail[-1][1])
                changed = digest(stream.read(self.tail[-1][1])) != self.tail[-1][0]
            if changed:
                self.generation = secrets.token_hex(16)
                self.offset = 0
                self.tail.clear()
        elif store.db.execute("SELECT 1 FROM notification_stream_limits").fetchone():
            # Once the registry has evicted history, an unknown source may be a
            # returning stream. Baseline conservatively and disclose the gap.
            self.offset = stat.st_size
            self.unavailable()
        self.identity = identity
        stream.seek(0)

    def unavailable(self):
        notices.report_failure('live_monitor.continuity', 'Some activity history could not be compared',
            'Counts exclude activity whose identity could not be verified. Check the retained harness logs for that interval.',
            reason_code='stream_history_unavailable', context={'stream_record_id': self.generation})

    def skip_to(self, offset):
        if offset > self.offset:
            self.unavailable()
            self.offset = offset
            self.tail.clear()

    @contextlib.contextmanager
    def record(self, position, line):
        fresh = position >= self.offset
        token = notices._stream_replay.set(not fresh)
        try:
            yield digest(f'{self.key}:{self.generation}:{position}'.encode())
            if position + len(line) > self.offset:
                self.offset = position + len(line)
                self.tail.append([digest(line), len(line)])
            else:
                self.replay_tail.append([digest(line), len(line)])
                if position + len(line) == self.offset:
                    self.tail = self.replay_tail.copy()
        finally:
            notices._stream_replay.reset(token)

    def save(self):
        state = json.dumps(dict(identity=self.identity, generation=self.generation,
                               offset=self.offset, tail=list(self.tail)))
        self.store.db.execute("INSERT OR REPLACE INTO notification_streams VALUES(?,?)", (self.key, state))
        if self.store.db.execute("SELECT count(*) FROM notification_streams").fetchone()[0] > MAX_STREAMS:
            self.store.db.execute("DELETE FROM notification_streams WHERE rowid NOT IN (SELECT rowid FROM notification_streams ORDER BY rowid DESC LIMIT ?)", (MAX_STREAMS,))
            if not self.store.db.execute("SELECT 1 FROM notification_stream_limits").fetchone():
                self.store.db.execute("INSERT INTO notification_stream_limits VALUES(1)")


@contextlib.contextmanager
def observe_stream(path, *, publish=True):
    """Open after serialization; commit progress with every published incident."""
    store = notices._current.get() if publish else None
    with store.transaction() if store else contextlib.nullcontext():
        token = notices._stream_transaction.set(store is not None)
        try:
            try:
                opened = path.open('rb')
            except FileNotFoundError:
                opened = None
            with opened if opened is not None else io.BytesIO() as stream:
                progress = StreamProgress(store, path, stream) if store and opened else None
                yield stream, progress, opened is not None
                if progress:
                    progress.save()
        finally:
            notices._stream_transaction.reset(token)


@contextlib.contextmanager
def record_scope(progress, position, line, *, publish=True):
    if progress:
        with progress.record(position, line) as identity:
            yield identity
    else:
        # Control projections skip diagnostic validation. Only the full reader
        # may publish incidents or advance the durable diagnostic cursor.
        token = notices._stream_replay.set(not publish)
        try:
            yield None
        finally:
            notices._stream_replay.reset(token)
