"""Actual stream replacement, restart, pruning and concurrent-reader boundaries."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from backlog_harness.log_storage import append_bounded
from codex_backlog.live_monitor import LiveMonitor
from codex_backlog.notifications import NotificationStore, notification_scope
from codex_backlog import notification_stream
from test_live_monitor import append, log


def observe(root, store=None, monitor=None):
    store = store or NotificationStore(root)
    with notification_scope(store):
        (monitor or LiveMonitor(root)).snapshot()
    return store


def count(store):
    return sum(row['occurrences'] for row in store.snapshot()['items']
               if row['source'] != 'live_monitor.continuity')


def gaps(store):
    return [row for row in store.snapshot()['items'] if row['source'] == 'live_monitor.continuity']


def test_observed_empty_truncation_survives_restart(tmp_path):
    path = log(tmp_path)
    path.write_bytes(b'bad\n')
    store = observe(tmp_path)
    first = store.snapshot()['items'][0]['evidence'][0]['context']['stream_record_id']
    inode = path.stat().st_ino
    path.write_bytes(b'')
    observe(tmp_path)
    path.write_bytes(b'bad\n')
    observe(tmp_path)
    assert path.stat().st_ino == inode
    assert count(store) == 2
    assert store.snapshot()['items'][0]['evidence'][0]['context']['stream_record_id'] != first


def test_truncate_rewrite_detected_by_record_checkpoint(tmp_path):
    path = log(tmp_path)
    path.write_bytes(b'bad\n')
    monitor = LiveMonitor(tmp_path)
    store = observe(tmp_path, monitor=monitor)
    path.write_bytes(b'new-bad\n')
    observe(tmp_path, store, monitor)
    assert count(store) == 2


def test_persistent_readers_reset_when_another_reader_observes_truncation(tmp_path):
    path = log(tmp_path)
    path.write_bytes(b'bad\n')
    readers = [LiveMonitor(tmp_path), LiveMonitor(tmp_path)]
    stores = [NotificationStore(tmp_path), NotificationStore(tmp_path)]
    observe(tmp_path, stores[0], readers[0])
    observe(tmp_path, stores[1], readers[1])
    path.write_bytes(b'')
    observe(tmp_path, stores[1], readers[1])
    path.write_bytes(b'bad\nbad\n')
    observe(tmp_path, stores[0], readers[0])
    observe(tmp_path, stores[1], readers[1])
    assert count(stores[0]) == 3
    assert not gaps(stores[0])
    observe(tmp_path, stores[0], readers[0])
    assert count(stores[0]) == 3


def test_controller_restart_preserves_stream_cursor_across_refresh_limit(tmp_path):
    path = log(tmp_path)
    append(path, 'started', run='one')
    append(path, 'started', run='two')
    with path.open('ab') as stream:
        stream.write((b'{"padding":"' + b'x' * 999_980 + b'"}\n') * 9)
        stream.write(b'bad\n')
    monitor = LiveMonitor(tmp_path)
    store = observe(tmp_path, monitor=monitor)
    assert monitor.offset < path.stat().st_size
    observe(tmp_path, store, monitor)
    assert monitor.offset == path.stat().st_size
    assert count(store) == 1
    assert not gaps(store)


def test_retention_and_concurrent_restart_do_not_recount(tmp_path):
    path = log(tmp_path)
    path.write_bytes(b'bad\n' * 2001)
    store = observe(tmp_path)
    store.read([store.snapshot()['items'][0]['id']])
    stores = [NotificationStore(tmp_path), NotificationStore(tmp_path)]
    with ThreadPoolExecutor(2) as executor:
        list(executor.map(lambda other: observe(tmp_path, other), stores))
    assert count(store) == 2001
    assert not store.snapshot()['items'][0]['unread']
    with path.open('ab') as stream:
        stream.write(b'bad\n')
    with ThreadPoolExecutor(2) as executor:
        list(executor.map(lambda other: observe(tmp_path, other), stores))
    assert count(store) == 2002
    state = json.loads(store.db.execute('SELECT state FROM notification_streams').fetchone()[0])
    assert len(state['tail']) == notification_stream.TAIL_RECORDS
    assert 'bad' not in json.dumps(state)


def test_real_producer_retained_tail_rotations(tmp_path):
    path = log(tmp_path)
    path.write_bytes(b'{}\n' * 50 + b'bad\n')
    store = observe(tmp_path)
    for index in range(3):
        append_bounded(path, b'{}\n' * 20 + f'bad-{index}\n'.encode(), 200, records=True)
        observe(tmp_path)
        assert count(store) == index + 2
    assert not gaps(store)


@pytest.mark.parametrize('replacement', [b'bad\nbad\n', b'unrelated\n'])
def test_ambiguous_or_absent_overlap_is_explicit_then_appends_count(tmp_path, replacement):
    path = log(tmp_path)
    path.write_bytes(b'bad\n')
    store = observe(tmp_path)
    other = path.with_suffix('.new')
    other.write_bytes(replacement)
    other.replace(path)
    observe(tmp_path)
    observe(tmp_path)
    assert count(store) == 1
    assert gaps(store)[0]['occurrences'] == 1
    assert gaps(store)[0]['evidence'][0]['reason_code'] == 'stream_history_unavailable'
    with path.open('ab') as stream:
        stream.write(b'new-bad\n')
    observe(tmp_path)
    assert count(store) == 2


def test_missing_open_preserves_progress(tmp_path, monkeypatch):
    path = log(tmp_path)
    path.write_bytes(b'bad\n')
    store = observe(tmp_path)
    monitor = LiveMonitor(tmp_path)
    monkeypatch.setattr(monitor, '_source', lambda: path)
    old = path.with_suffix('.saved')
    path.rename(old)
    observe(tmp_path, store, monitor)
    old.rename(path)
    observe(tmp_path, store, monitor)
    assert count(store) == 1
    assert not gaps(store)


@pytest.mark.parametrize('failure_point', ['incident', 'progress'])
def test_failed_transaction_replays_without_changing_store(tmp_path, monkeypatch, failure_point):
    path = log(tmp_path)
    path.write_bytes(b'bad\n')
    store = NotificationStore(tmp_path)
    monitor = LiveMonitor(tmp_path)
    connection = store.db
    owner, name = (store, '_append') if failure_point == 'incident' else (notification_stream.StreamProgress, 'save')
    original = getattr(owner, name)
    def fail(*args, **kwargs):
        raise sqlite3.OperationalError('SECRET')
    monkeypatch.setattr(owner, name, fail)
    with pytest.raises(sqlite3.OperationalError):
        observe(tmp_path, store, monitor)
    assert store.db is connection
    assert count(store) == 0
    assert store.db.execute('SELECT count(*) FROM notification_streams').fetchone()[0] == 0
    monkeypatch.setattr(owner, name, original)
    observe(tmp_path, store, monitor)
    assert count(store) == 1


def test_registry_eviction_discloses_returning_source(tmp_path, monkeypatch):
    monkeypatch.setattr(notification_stream, 'MAX_STREAMS', 2)
    store = NotificationStore(tmp_path)
    roots = [tmp_path / str(index) for index in range(3)]
    for root in roots:
        log(root).write_bytes(b'bad\n')
        observe(root, store)
    assert count(store) == 3
    observe(roots[0], store)
    assert count(store) == 3
    assert gaps(store)
    assert store.db.execute('SELECT count(*) FROM notification_streams').fetchone()[0] == 2


def test_control_tail_skip_does_not_consume_full_reader_history(tmp_path):
    path = log(tmp_path)
    path.write_bytes(b'bad\n' + b' ' * 8_000_001 + b'\n{}\n')
    store = observe(tmp_path, monitor=LiveMonitor(tmp_path, current_only=True))
    assert count(store) == 0
    assert not gaps(store)
    assert store.db.execute('SELECT count(*) FROM notification_streams').fetchone()[0] == 0
    monitor = LiveMonitor(tmp_path)
    observe(tmp_path, store, monitor)
    observe(tmp_path, store, monitor)
    assert count(store) == 1
    assert gaps(store)


@pytest.mark.parametrize('control_first', [True, False])
def test_full_reader_owns_syntax_and_semantic_diagnostics(tmp_path, control_first):
    path = log(tmp_path)
    invocation = 'a' * 32
    folder = path.parent / invocation
    folder.mkdir()
    (folder / 'request.json').write_text('{}')
    rows = [dict(event='heartbeat', timeUnixNano='invalid'),
            dict(event='agent_output', invocation=invocation, text='{broken\n')]
    path.write_text('bad\n[]\n' + ''.join(json.dumps(row) + '\n' for row in rows))
    store = NotificationStore(tmp_path)
    for control in ([True, False] if control_first else [False, True]):
        observe(tmp_path, store, LiveMonitor(tmp_path, current_only=control))
        assert count(store) == (0 if control and control_first else 4)
    observe(tmp_path, store)
    assert count(store) == 4
