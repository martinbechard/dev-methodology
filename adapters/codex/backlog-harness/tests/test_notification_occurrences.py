"""Occurrence identities and safe boundary evidence survive grouping and restart."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from codex_backlog.notifications import NotificationStore, notification_scope
from codex_backlog.file_provider_evidence import project_source
from codex_backlog.provider import revision


def test_distinct_conditions_recovery_and_restart(tmp_path):
    store = NotificationStore(tmp_path)
    for item in ['one', 'two', 'one']:
        store.report('source', 'Cannot read', 'Refresh', ValueError('SECRET'),
                     reason_code='source_missing', context={'item_id': item, 'provider_revision': 'a' * 64})
    row = store.snapshot()['items'][0]
    assert row['occurrences'] == 2
    original = row['evidence']
    assert len({event['occurrence_id'] for event in original}) == 2
    store.read([row['id']])
    store.resolve('source')
    store.resolve('source')
    reopened = NotificationStore(tmp_path)
    reopened.report('source', 'Cannot read', 'Refresh', ValueError('different SECRET'),
                    reason_code='source_missing', context={'item_id': 'one', 'provider_revision': 'a' * 64})
    current = reopened.snapshot()['items'][0]
    assert current['id'] == row['id'] and current['occurrences'] == 3 and current['unread']
    assert len(current['evidence']) == 5
    assert current['evidence'][-2:] == original
    assert {event['occurrence_id'] for event in current['evidence'] if event['kind'] == 'recovery'} == {
        event['occurrence_id'] for event in original}
    assert 'SECRET' not in json.dumps(current)


def test_usage_recovery_preserves_read_state_and_other_active_conditions(tmp_path):
    store = NotificationStore(tmp_path)
    for item in ('one', 'two'):
        store.report('usage', 'Incomplete usage', 'Inspect', ValueError(), context={'item_id': item})
    original = store.snapshot()['items'][0]
    store.read([original['id']])
    store.resolve('usage', item_id='one', preserve_read=True)
    partial = store.snapshot()['items'][0]
    assert partial['resolved_at'] is None and not partial['unread']
    assert sum(event['kind'] == 'recovery' for event in partial['evidence']) == 1
    store.resolve('usage', item_id='two', preserve_read=True)
    final = NotificationStore(tmp_path).snapshot()['items'][0]
    assert final['id'] == original['id'] and final['resolved_at'] and not final['unread']
    assert final['occurrences'] == 2
    assert sum(event['kind'] == 'recovery' for event in final['evidence']) == 2
    store.resolve('usage', preserve_read=True)
    assert store.snapshot()['items'][0]['evidence'] == final['evidence']


def test_migration_preserves_identity_read_and_unknown_history(tmp_path):
    with sqlite3.connect(tmp_path / 'notifications.sqlite') as db:
        db.execute('''CREATE TABLE notifications (id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT UNIQUE, title TEXT, action TEXT, error_type TEXT, first_at TEXT,
            last_at TEXT, occurrences INTEGER, unread INTEGER, resolved_at TEXT)''')
        db.execute("INSERT INTO notifications VALUES(47,'old','Old','Refresh','ValueError','2026-01-01','2026-01-01',9,0,NULL)")
    store = NotificationStore(tmp_path)
    row = store.snapshot()['items'][0]
    assert (row['id'], row['occurrences'], row['unread'], row['evidence']) == (47, 9, False, [])
    assert row['history'] == {'legacy_unavailable': True, 'expired_events': 0}
    store.report('old', 'Old', 'Refresh', ValueError(), reason_code='source_missing')
    row = NotificationStore(tmp_path).snapshot()['items'][0]
    assert row['id'] == 47 and row['occurrences'] == 10 and not row['unread']
    assert len(row['evidence']) == 1 and row['history']['legacy_unavailable']


def test_retention_is_bounded_and_missing_history_is_explicit(tmp_path):
    store = NotificationStore(tmp_path)
    for index in range(45):
        store.report('source', 'Source', 'Refresh', context={'item_id': str(index)})
    row = store.snapshot()['items'][0]
    assert len(row['evidence']) == 40 and row['history']['expired_events'] == 5
    with store.db:
        store.db.execute("UPDATE notification_evidence SET at='2000-01-01T00:00:00+00:00'")
    row = NotificationStore(tmp_path).snapshot()['items'][0]
    assert row['evidence'] == [] and row['history']['expired_events'] == 45
    store.report('source', 'Source', 'Refresh', context={'item_id': '44'})
    assert store.snapshot()['items'][0]['occurrences'] == 45
    for index in range(205):
        store.report(f'group.{index}', 'Source', 'Refresh')
    assert len(store.snapshot()['items']) == 200
    assert store.db.execute('SELECT count(*) FROM notification_evidence').fetchone()[0] <= 2000


def test_timeout_once_and_publication_are_atomic_and_immutable(tmp_path):
    stores = [NotificationStore(tmp_path), NotificationStore(tmp_path)]
    def report(index):
        stores[index].report_once('deadline.one', 'Threshold elapsed', 'Check status',
            reason_code='lifecycle_threshold_elapsed', context={'observed_at': index, 'phase': 'Starting'})
    with ThreadPoolExecutor(2) as executor:
        list(executor.map(report, range(2)))
    original = stores[0].snapshot()['items'][0]['evidence'][0]
    for outcome in ['failed', 'failed', 'published_blocked']:
        stores[0].publication('deadline.one', outcome)
    row = NotificationStore(tmp_path).snapshot()['items'][0]
    assert row['occurrences'] == 1 and len(row['evidence']) == 3
    assert row['evidence'][-1] == original
    assert {event['occurrence_id'] for event in row['evidence']} == {original['id']}


def test_only_allowlisted_context_reaches_storage_and_feed(tmp_path):
    store = NotificationStore(tmp_path)
    store.report('source', 'Source', 'Refresh', RuntimeError('SECRET_EXCEPTION'), reason_code='SECRET_REASON', context={
        'item_id': 'item-one', 'invocation_id': 'a' * 32, 'thread_id': 'thread-1', 'turn_id': 'turn-2',
        'provider_revision': 'a' * 64, 'observed_revision': 'SECRET_REVISION',
        'result': 'success', 'phase': 'SECRET_PHASE', 'observed_at': float('nan'),
        'threshold_seconds': 60, 'timer_started': True, 'prompt': 'SECRET_PROMPT',
        'stderr': 'SECRET_STDERR', 'path': '/private/SECRET_PATH', 'payload': {'nested': 'SECRET_NESTED'}})
    event = store.snapshot()['items'][0]['evidence'][0]
    assert event['reason_code'] == 'unspecified'
    assert event['context'] == {'item_id': 'item-one', 'invocation_id': 'a' * 32,
        'thread_id': 'thread-1', 'turn_id': 'turn-2', 'provider_revision': 'a' * 64,
        'result': 'success', 'threshold_seconds': 60}
    assert 'SECRET' not in json.dumps(store.snapshot())
    assert 'SECRET' not in '\n'.join(store.db.iterdump())
    from codex_backlog.notification_evidence import safe_context
    assert safe_context({'timer_started': 10 ** 1000, 'observed_at': float('inf')}) == {}


@pytest.mark.parametrize('case,reason', [('changed', 'provider_revision_changed'), ('missing', 'source_missing'),
    ('unsafe', 'source_unsafe'), ('malformed', 'malformed_data')])
def test_source_boundary_binds_reason_and_exact_provider_revision(tmp_path, case, reason):
    path = tmp_path / 'item.md'
    path.write_bytes(b'\xff' if case == 'malformed' else b'# Original\n')
    item = {'item_id': 'one', 'path': 'item.md', 'revision': revision('item.md', path.read_bytes())}
    if case == 'changed':
        path.write_text('# Changed SECRET\n')
    elif case == 'missing':
        path.unlink()
    elif case == 'unsafe':
        item['path'] = '../private/SECRET'
    store = NotificationStore(tmp_path)
    with notification_scope(store):
        result = project_source(tmp_path, item, [item], '2026-12-02')
    assert result['coverage_gaps']
    event = store.snapshot()['items'][0]['evidence'][0]
    assert event['reason_code'] == reason
    assert event['context']['item_id'] == 'one' and event['context']['provider_revision'] == item['revision']
    assert 'invocation_id' not in event['context'] and 'SECRET' not in json.dumps(event)
    if case == 'changed':
        assert event['context']['observed_revision'] == revision('item.md', path.read_bytes())


def test_malformed_stream_has_boundary_reason_without_raw_input(tmp_path):
    from codex_backlog.live_monitor import LiveMonitor
    from test_live_monitor import log
    path = log(tmp_path)
    path.write_text('SECRET invalid JSON\n')
    store = NotificationStore(tmp_path)
    monitor = LiveMonitor(tmp_path)
    with notification_scope(store):
        monitor.snapshot()
        monitor.snapshot()
    row = store.snapshot()['items'][0]
    assert row['occurrences'] == 1 and row['evidence'][0]['reason_code'] == 'malformed_stream'
    assert 'SECRET' not in json.dumps(row)


def test_malformed_timestamp_keeps_only_supplied_invocation(tmp_path):
    from codex_backlog.live_monitor import LiveMonitor
    store = NotificationStore(tmp_path)
    monitor = LiveMonitor(tmp_path)
    with notification_scope(store):
        for _ in range(2):
            monitor._consume({'timeUnixNano': 10 ** 1000, 'invocation': 'runtime-1',
                              'text': 'SECRET', 'event': 'unknown'}, tmp_path)
    row = store.snapshot()['items'][0]
    assert row['occurrences'] == 1
    assert row['evidence'][0]['context'] == {'invocation_id': 'runtime-1'}
    assert row['evidence'][0]['reason_code'] == 'malformed_stream'
    assert 'SECRET' not in json.dumps(row)


@pytest.mark.parametrize('record', ['SECRET invalid JSON', '[]', '{"timeUnixNano":"SECRET"}'])
def test_new_malformed_records_have_distinct_restart_stable_identity(tmp_path, record):
    from codex_backlog.live_monitor import LiveMonitor
    from test_live_monitor import log
    path = log(tmp_path)
    path.write_text(record + '\n')
    store = NotificationStore(tmp_path)
    monitor = LiveMonitor(tmp_path)
    with notification_scope(store):
        monitor.snapshot()
        first = store.snapshot()['items'][0]['evidence'][0]
        with path.open('a') as stream:
            stream.write('{}\n' + record + '\n')
        monitor.snapshot()
        monitor.snapshot()
        LiveMonitor(tmp_path).snapshot()
    row = store.snapshot()['items'][0]
    assert row['occurrences'] == 2
    assert len(row['evidence']) == 2 and row['evidence'][-1] == first
    assert len({event['context']['stream_record_id'] for event in row['evidence']}) == 2
    assert 'SECRET' not in json.dumps(row)


@pytest.mark.parametrize('finished_at,expected', [(10, 'unavailable'), (90, 'failed'), (95, 'failed')])
def test_timeout_result_must_belong_to_current_item_observation(tmp_path, monkeypatch, finished_at, expected):
    from types import SimpleNamespace
    from codex_backlog import status_watchdog as watch
    item = {'item_id': 'one', 'revision': 'a' * 64, 'active': True, 'modified': 90}
    monkeypatch.setattr(watch, 'inventory', lambda *a, **kw: {'errors': [], 'items': [item.copy()]})
    monkeypatch.setattr(watch, '_apply_dispatch_status', lambda *a: None)
    monkeypatch.setattr(watch, 'development_results', lambda *a: {'one': {'status': 'failed', 'time': finished_at}})
    monkeypatch.setattr(watch, 'pending_decisions', lambda *a: {})
    monkeypatch.setattr(watch, 'temporary', lambda *a: 'Awaiting status update')
    monitor = SimpleNamespace(snapshot=lambda: {})
    observation = watch.observe(tmp_path, tmp_path, monitor, NotificationStore(tmp_path))['one'][1]
    assert observation['timeout_evidence']['result'] == expected
    assert ('deadline_context' in observation) == (expected == 'failed')


def test_source_recovery_only_closes_the_observed_item(tmp_path):
    store = NotificationStore(tmp_path)
    items = [{'item_id': key, 'path': f'{key}.md', 'revision': revision(f'{key}.md', b'# Example\n')}
             for key in ('one', 'two')]
    with notification_scope(store):
        for item in items:
            project_source(tmp_path, item, items, '2026-12-02')
        (tmp_path / 'one.md').write_bytes(b'# Example\n')
        project_source(tmp_path, items[0], items, '2026-12-02')
        project_source(tmp_path, items[0], items, '2026-12-02')
        row = store.snapshot()['items'][0]
        assert row['resolved_at'] is None
        assert [event['kind'] for event in row['evidence']] == ['recovery', 'incident', 'incident']
        assert row['evidence'][0]['occurrence_id'] == row['evidence'][-1]['occurrence_id']
        (tmp_path / 'two.md').write_bytes(b'# Example\n')
        project_source(tmp_path, items[1], items, '2026-12-02')
        assert store.snapshot()['items'][0]['resolved_at']
        (tmp_path / 'one.md').unlink()
        project_source(tmp_path, items[0], items, '2026-12-02')
    row = store.snapshot()['items'][0]
    assert row['resolved_at'] is None and row['occurrences'] == 3
    assert len({event['occurrence_id'] for event in row['evidence'] if event['kind'] == 'incident'}) == 3


def test_provider_history_race_and_success_recovery(tmp_path, monkeypatch):
    from codex_backlog import provider
    store = NotificationStore(tmp_path)
    heads = iter(['a' * 40, 'b' * 40, 'b' * 40, 'b' * 40])
    monkeypatch.setattr(provider, '_date_git', lambda repo, *args: next(heads).encode() if args[0] == 'rev-parse' else b'')
    monkeypatch.setattr(provider, '_committed_item_dates', lambda *args: {})
    with notification_scope(store):
        provider._attach_item_dates(tmp_path, {})
        incident = store.snapshot()['items'][0]['evidence'][0]
        assert incident['reason_code'] == 'provider_revision_changed'
        assert incident['context'] == {'repository_revision': 'a' * 40, 'observed_repository_revision': 'b' * 40}
        provider._attach_item_dates(tmp_path, {})
    row = store.snapshot()['items'][0]
    assert row['resolved_at'] and row['evidence'][-1] == incident


@pytest.mark.parametrize('runtime,liveness,assignment', [
    ({}, 'unavailable', 'unavailable'),
    ({'heartbeat': 99, 'assigned_items': ['one']}, 'fresh', 'observed'),
    ({'heartbeat': 1, 'agents': []}, 'stale', 'not_observed'),
])
def test_timeout_observations_and_failed_publication_preserve_first_incident(
        tmp_path, monkeypatch, runtime, liveness, assignment):
    from types import SimpleNamespace
    from codex_backlog import status_watchdog as watch

    item = {'item_id': 'one', 'revision': 'a' * 64, 'title': 'One', 'active': True,
            'effective_state': 'Awaiting status update', 'modified': 0}
    monkeypatch.setattr(watch, 'inventory', lambda *a, **kw: {'errors': [], 'items': [item.copy()]})
    monkeypatch.setattr(watch, '_apply_dispatch_status', lambda *a: None)
    monkeypatch.setattr(watch, 'development_results', lambda *a: {})
    monkeypatch.setattr(watch, 'pending_decisions', lambda *a: {})
    monkeypatch.setattr(watch, 'temporary', lambda *a: 'Awaiting status update')
    monkeypatch.setattr(watch.time, 'time', lambda: 100)
    monitor = SimpleNamespace(snapshot=lambda: runtime)
    notices = NotificationStore(tmp_path)
    observed = watch.observe(tmp_path, tmp_path, monitor, notices)
    context = observed['one'][1]['timeout_evidence']
    assert context == {'item_id': 'one', 'provider_revision': 'a' * 64,
                       'liveness': liveness, 'assignment': assignment, 'result': 'unavailable',
                       'timer_origin': 'first_observation'}
    monkeypatch.setattr(watch, 'observe', lambda *a: observed)
    monkeypatch.setattr(watch, 'git', lambda *a: 'main')
    monkeypatch.setattr(watch.recovery_transaction, 'marker', lambda *a: tmp_path / 'absent')
    attempts = iter([ValueError('SECRET_PUBLICATION'), None])
    def expire(*args):
        failure = next(attempts)
        if failure:
            raise failure
    monkeypatch.setattr(watch, 'expire', expire)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL, generation TEXT)')
        db.execute("INSERT INTO timers VALUES('one', 'Awaiting status update', 1, ?)",
                   (observed['one'][1]['deadline_generation'],))
        watch.check(tmp_path, tmp_path, monitor, db, notices, 'main')
        incident = notices.snapshot()['items'][0]['evidence'][-1]
        assert incident['context'] == {**context, 'phase': 'Awaiting status update',
            'timer_started': 1, 'threshold_seconds': 60, 'observed_at': 100, 'publication': 'pending'}
        watch.check(tmp_path, tmp_path, monitor, db, notices, 'main')
        row = notices.snapshot()['items'][0]
        assert row['occurrences'] == 1 and row['evidence'][-1] == incident
        assert [event['context']['publication'] for event in row['evidence']] == ['published_blocked', 'failed', 'pending']
        assert db.execute('SELECT count(*) FROM timers').fetchone()[0] == 0
        assert 'SECRET' not in json.dumps(row)
