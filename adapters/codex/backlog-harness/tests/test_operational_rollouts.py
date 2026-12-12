"""Persistent rollout recovery and migration of already-saved CLI totals."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from codex_backlog.operational_usage import OperationalUsageCollector

FIELDS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens', 'total_tokens')
NOW = datetime(2026, 11, 18, 2, tzinfo=timezone.utc)


def metrics(n):
    return dict(zip(FIELDS, (n, n//2, n//10, n//20, n+n//10)))


class Source:
    def __init__(self, root):
        self.project = root/'project'; self.project.mkdir()
        self.home = root/'codex'; (self.home/'sessions').mkdir(parents=True)
        self.storage = root/'analytics'
        self.path = self.home/'sessions/rollout.jsonl'
        self.thread = 'thread'
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.execute('CREATE TABLE threads(id TEXT,rollout_path TEXT)')
            db.execute('INSERT INTO threads VALUES(?,?)',(self.thread,str(self.path)))
        self.records = [dict(type='session_meta', payload={'id':self.thread}),
                        dict(type='turn_context',payload={'turn_id':'turn'})]
        self.legacy = dict(thread_id=self.thread,turn_id='ordinal:1',identity_kind='operation_ordinal',
            operation_id='context/one',scope='harness',purpose='context_reader',
            started_unix=datetime(2026,11,17,23,59,tzinfo=timezone.utc).timestamp(),
            measurement_status='measured',usage=metrics(100),execution_outcome='failed')

    def sample(self, n, at='2026-11-18T00:00:02Z'):
        self.records.append(dict(type='event_msg',timestamp=at,payload={'type':'token_count',
                                'info':{'total_token_usage':metrics(n)}}))

    def write(self):
        self.path.write_text(''.join(json.dumps(r)+'\n' for r in self.records))

    def collector(self, **kwargs):
        return OperationalUsageCollector(self.project,self.storage,codex_home=self.home,**kwargs)

    def collect(self, **kwargs):
        return self.collector(**kwargs).collect(NOW, {'records':[self.legacy]})


def daily(result):
    return {row['day']:row['total_tokens'] for row in result['days']}


def test_midnight_migrates_saved_cli_without_double_counting_and_keeps_failure(tmp_path):
    s=Source(tmp_path)
    before=s.collect()
    assert daily(before)['2026-11-17']==110
    s.sample(100);s.write()
    result=s.collect()
    assert daily(result)=={'2026-11-18':110}
    assert result['events'][0]['outcome']=='failed'
    assert result['events'][0]['cached_input_tokens']==50
    assert result['events'][0]['reasoning_output_tokens']==5
    assert s.collect()['events']==result['events']
    s.path.unlink()
    retained=s.collect()
    # A temporarily missing source must not undo a verified date correction.
    assert daily(retained)=={'2026-11-18':110}
    assert retained['source_failed']


def test_multiple_days_repeated_counters_and_appended_bytes(tmp_path):
    s=Source(tmp_path);s.sample(100,'2026-11-17T23:59:59Z');s.sample(100);s.sample(200);s.write()
    s.legacy['usage']=metrics(200)
    c=s.collector();result=c.collect(NOW,{'records':[s.legacy]})
    assert daily(result)=={'2026-11-18':110,'2026-11-17':110}
    assert daily(c.collect(NOW))==daily(result)
    assert c.rollouts.bytes_read==0
    with s.path.open('a') as f:
        f.write(json.dumps(dict(type='event_msg',timestamp='2026-11-18T00:01:00Z',payload={
            'type':'token_count','info':{'total_token_usage':metrics(300)}}))+'\n')
    assert daily(c.collect(NOW))=={'2026-11-18':220,'2026-11-17':110}


def test_partial_rollout_does_not_replace_larger_saved_cli(tmp_path):
    s=Source(tmp_path);s.sample(50);s.write()
    assert daily(s.collect())=={'2026-11-18':None,'2026-11-17':110}
    s.sample(100);s.write()
    assert daily(s.collect())=={'2026-11-18':110}


def test_late_item_assignment_excludes_retained_recovery(tmp_path):
    s=Source(tmp_path);s.sample(100);s.write();s.collect()
    s.legacy['item_id']='assigned'
    assert daily(s.collect())=={'2026-11-18':None}


def test_unrelated_and_ambiguous_streams_are_not_imported(tmp_path):
    s=Source(tmp_path);s.sample(900);s.write()
    assert not s.collector().collect(NOW)['events']
    other={**s.legacy,'operation_id':'context/two'}
    result=s.collector().collect(NOW,{'records':[s.legacy,other]})
    assert all(e['total_tokens'] is None for e in result['events'])


def test_explicit_turn_does_not_import_resumed_turn(tmp_path):
    s=Source(tmp_path);s.legacy.update(identity_kind='explicit',turn_id='turn')
    s.sample(100);s.records.append(dict(type='turn_context',payload={'turn_id':'unrelated'}));s.sample(200);s.write()
    assert daily(s.collect())=={'2026-11-18':None,'2026-11-17':110}


def test_compressed_archive_fallback_and_restart(tmp_path):
    import zstandard
    s=Source(tmp_path);s.sample(100);s.write()
    archived=s.home/'archived_sessions';archived.mkdir()
    (archived/(s.path.name+'.zst')).write_bytes(zstandard.ZstdCompressor().compress(s.path.read_bytes()))
    s.path.unlink()
    assert daily(s.collect())=={'2026-11-18':110}
    c=s.collector();c.collect(NOW,{'records':[s.legacy]})
    assert c.rollouts.bytes_read==0


def test_fork_uses_native_boundary_and_subtracts_inherited_baseline(tmp_path):
    s=Source(tmp_path);s.records[0]['payload']['forked_from_id']='parent'
    s.sample(1000)
    s.records.append(dict(type='event_msg',payload={'type':'thread_settings_applied','thread_id':s.thread}))
    s.records.append(dict(type='turn_context',payload={'turn_id':'turn'}))
    s.sample(1100);s.write()
    assert daily(s.collect())=={'2026-11-18':110}


def test_child_without_proven_boundary_keeps_original_only(tmp_path):
    s=Source(tmp_path);s.records[0]['payload']['parent_thread_id']='parent';s.sample(1000);s.write()
    assert daily(s.collect())=={'2026-11-18':None,'2026-11-17':110}


def test_bounded_resume_and_path_rejection(tmp_path):
    s=Source(tmp_path);s.sample(100);s.write()
    c=s.collector(byte_budget=200)
    for _ in range(5):
        result=c.collect(NOW,{'records':[s.legacy]})
        assert c.rollouts.bytes_read<=200+8_000_001
    assert not result['catching_up']
    assert daily(s.collect())=={'2026-11-18':110}
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('UPDATE threads SET rollout_path=?',(str(tmp_path/'outside.jsonl'),))
    (tmp_path/'outside.jsonl').write_text(s.path.read_text())
    result=s.collect()
    assert result['source_failed'] and daily(result)=={'2026-11-18':110}


def test_selected_archive_path_is_resolved_once_and_returned_unchanged(tmp_path, monkeypatch):
    source = Source(tmp_path)
    archive = source.home / 'archived_sessions'
    archive.mkdir()
    selected = archive / source.path.name
    selected.touch()
    rollouts = source.collector().rollouts
    original_resolve = Path.resolve
    calls = []

    def record_resolve(path, *args, **kwargs):
        calls.append(path)
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'resolve', record_resolve)
    assert rollouts._path(source.path) == selected
    assert calls == [selected]

    calls.clear()
    alias = archive / '..' / archive.name / selected.name
    assert rollouts._path(alias) == alias
    assert calls == [alias]


@pytest.mark.parametrize('case', ['missing', 'ambiguous', 'symlink', 'parent_escape'])
def test_unavailable_rollout_preserves_saved_usage(tmp_path, case):
    source = Source(tmp_path)
    source.sample(100)
    source.write()
    prior = source.collect()
    archive = source.home / 'archived_sessions'
    archive.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    target = outside / source.path.name
    source.path.rename(target)
    if case == 'ambiguous':
        (archive / source.path.name).write_bytes(target.read_bytes())
        source.path.with_suffix('.jsonl.zst').touch()
    elif case == 'symlink':
        archived = archive / source.path.name
        target.rename(archived)
        source.path.symlink_to(archived)
    elif case == 'parent_escape':
        parent = source.path.parent / 'escaped'
        parent.symlink_to(outside, target_is_directory=True)
        with sqlite3.connect(source.home / 'state_5.sqlite') as db:
            db.execute('UPDATE threads SET rollout_path=?', (str(parent / source.path.name),))

    result = source.collect()
    assert daily(result) == daily(prior)
    assert result['source_failed'] and result['coverage'] == 'partial'
    assert not result['catching_up']


def test_database_identity_is_read_once_per_nonempty_collection(tmp_path):
    source = Source(tmp_path)
    collector = source.collector()
    queries = []
    with collector._connect() as db:
        db.set_trace_callback(queries.append)
        assert collector.rollouts.collect(db, set()) == (False, False)
        assert 'PRAGMA database_list' not in queries
        assert collector.rollouts.collect(db, {source.thread, 'absent'}) == (True, False)
        assert queries.count('PRAGMA database_list') == 1


def test_truncation_preserves_usage_and_refreshes_the_saved_cursor(tmp_path):
    source = Source(tmp_path)
    source.sample(100)
    source.sample(200)
    source.write()
    collector = source.collector()
    usage = {'records': [source.legacy]}
    prior = collector.collect(NOW, usage)
    assert daily(prior) == {'2026-11-18': 220}
    assert collector.collect(NOW, usage) == prior
    assert collector.rollouts.bytes_read == 0

    source.records.pop()
    source.write()
    result = collector.collect(NOW, usage)
    assert daily(result) == daily(prior)
    assert result['coverage'] == prior['coverage']
    assert not result['catching_up']
    assert collector.rollouts.bytes_read > 0
    assert collector.collect(NOW, usage) == result
    assert collector.rollouts.bytes_read == 0


def test_multiple_cli_turns_require_the_combined_saved_count(tmp_path):
    s=Source(tmp_path);s.sample(100);s.write()
    second={**s.legacy,'turn_id':'ordinal:2'}
    result=s.collector().collect(NOW,{'records':[s.legacy,second]})
    assert daily(result)=={'2026-11-18':None,'2026-11-17':220}


def test_repacked_source_with_extra_intermediate_counter_does_not_add_overlap(tmp_path):
    s=Source(tmp_path);s.sample(100);s.write();s.collect()
    s.path.unlink()
    s.records=s.records[:2];s.sample(50);s.sample(100);s.write()
    assert daily(s.collect())=={'2026-11-18':110}
    s.sample(200);s.write()
    assert daily(s.collect())=={'2026-11-18':220}


def test_explicit_turn_cannot_be_replaced_by_other_turns_larger_count(tmp_path):
    s=Source(tmp_path);s.legacy.update(identity_kind='explicit',turn_id='missing')
    s.sample(200);s.write()
    # Add the rollout's turn as a second valid binding; aggregate-only dominance
    # would otherwise let its larger count erase the missing explicit turn.
    other={**s.legacy,'turn_id':'turn'}
    result=s.collector().collect(NOW,{'records':[s.legacy,other]})
    assert daily(result)=={'2026-11-18':None,'2026-11-17':220}


def test_compressed_prefix_replay_is_bounded_after_reader_restart(tmp_path):
    import zstandard
    from codex_backlog.operational_rollouts import _READERS, _close_reader
    s=Source(tmp_path)
    for n in range(100,1100,100):s.sample(n)
    s.write();compressed=Path(str(s.path)+'.zst')
    compressed.write_bytes(zstandard.ZstdCompressor().compress(s.path.read_bytes()));s.path.unlink()
    c=s.collector(byte_budget=500);c.collect(NOW,{'records':[s.legacy]})
    for key in list(_READERS):_close_reader(key)
    for _ in range(20):
        result=c.collect(NOW,{'records':[s.legacy]})
        assert c.rollouts.bytes_read<=500+8_000_001
        if not result['catching_up']:break
    assert not result['catching_up'] and daily(result)=={'2026-11-18':1100}


def historical(s, *, originator='codex_python_sdk', source='vscode', parent=None, request=None):
    request=request or {'role':'access','action':'ready'}
    deployment=s.project/'.agent-ops/agentic-harness-test';invocation=deployment/'run'/('a'*32)
    invocation.mkdir(parents=True)
    (deployment/'deployment.json').write_text('{}')
    (deployment/'config.yaml').write_text('project: '+str(s.project))
    (deployment/'run/activities.jsonl').touch()
    (invocation/'request.json').write_text(json.dumps(request))
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('ALTER TABLE threads ADD COLUMN cwd TEXT')
        db.execute('ALTER TABLE threads ADD COLUMN first_user_message TEXT')
        db.execute('ALTER TABLE threads ADD COLUMN source TEXT')
        db.execute('ALTER TABLE threads ADD COLUMN originator TEXT')
        db.execute('ALTER TABLE threads ADD COLUMN attached_thread_parent_id TEXT')
        db.execute('ALTER TABLE threads ADD COLUMN updated_at INTEGER')
        db.execute('ALTER TABLE threads ADD COLUMN thread_source TEXT')
        db.execute('CREATE TABLE thread_spawn_edges(child_thread_id TEXT)')
        db.execute('UPDATE threads SET cwd=?,first_user_message=?,source=?,originator=?,attached_thread_parent_id=?,updated_at=1',
                   (str(s.project),json.dumps(request),source,originator,parent))
    s.records[0]['payload'].update(cwd=str(s.project),source=source,originator=originator)


def test_historical_thread_recovery_and_late_scope_retraction(tmp_path):
    s=Source(tmp_path);historical(s);s.sample(100);s.write()
    c=s.collector();result=c.collect(NOW)
    assert daily(result)=={'2026-11-18':110}
    assert result['events'][0]['event_id']=='rollout:thread'
    assert daily(s.collector().collect(NOW))==daily(result)
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('UPDATE threads SET first_user_message=?,updated_at=2',
                   (json.dumps({'role':'development','item':{'id':'owned'}}),))
    assert daily(s.collector().collect(NOW))=={'2026-11-18':None}


@pytest.mark.parametrize('changes', [dict(originator='desktop'),dict(source='cli'),dict(parent='parent'),
    dict(request={'role':'access','action':'ready','target_item':'owned'})])
def test_historical_attribution_requires_sdk_root_and_unassigned_request(tmp_path,changes):
    s=Source(tmp_path);historical(s,**changes);s.sample(100);s.write()
    assert daily(s.collector().collect(NOW))=={'2026-11-18':None}


def test_historical_session_header_must_confirm_index_provenance(tmp_path):
    s=Source(tmp_path);historical(s);s.records[0]['payload']['originator']='other';s.sample(100);s.write()
    result=s.collector().collect(NOW)
    assert daily(result)=={'2026-11-18':None} and result['source_failed']


def test_historical_repeated_template_counts_distinct_threads_and_first_turn_only(tmp_path):
    s=Source(tmp_path);historical(s);s.sample(100)
    s.records.append(dict(type='turn_context',payload={'turn_id':'unassigned-continuation'}));s.sample(1000);s.write()
    other=s.path.with_name('second.jsonl')
    records=json.loads(json.dumps(s.records[:3]));records[0]['payload']['id']='second'
    other.write_text(''.join(json.dumps(r)+'\n' for r in records))
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('INSERT INTO threads SELECT ?,?,cwd,first_user_message,source,originator,attached_thread_parent_id,updated_at,thread_source FROM threads',('second',str(other)))
    result=s.collector().collect(NOW)
    assert daily(result)=={'2026-11-18':220}
    assert len(result['events'])==2


def test_stale_index_path_already_in_archive_resolves_one_compressed_file(tmp_path):
    import zstandard
    s=Source(tmp_path);s.sample(100);s.write()
    archived=s.home/'archived_sessions';archived.mkdir()
    filename=archived/s.path.name
    Path(str(filename)+'.zst').write_bytes(zstandard.ZstdCompressor().compress(s.path.read_bytes()))
    s.path.unlink()
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('UPDATE threads SET rollout_path=?',(str(filename),))
    assert daily(s.collect())=={'2026-11-18':110}


def test_discovery_cursor_stays_at_last_timestamp_and_picks_up_late_peer(tmp_path):
    s=Source(tmp_path);historical(s);s.sample(100);s.write()
    c=s.collector();first=c.collect(NOW)
    for _ in range(3):
        result=c.collect(NOW)
        assert not result['catching_up'] and result['events']==first['events']
    with sqlite3.connect(s.storage/'operational-usage.sqlite') as db:
        assert json.loads(db.execute("SELECT value FROM metadata WHERE key='rollout_discovery_cursor'").fetchone()[0])==[1,'']
    other=s.path.with_name('earlier.jsonl');records=json.loads(json.dumps(s.records));records[0]['payload']['id']='aaa'
    other.write_text(''.join(json.dumps(r)+'\n' for r in records))
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('INSERT INTO threads SELECT ?,?,cwd,first_user_message,source,originator,attached_thread_parent_id,updated_at,thread_source FROM threads',('aaa',str(other)))
    assert daily(c.collect(NOW))=={'2026-11-18':220}


def test_repeated_compressed_restarts_retain_totals_and_report_pending(tmp_path):
    import zstandard
    from codex_backlog.operational_rollouts import _READERS, _close_reader
    s=Source(tmp_path);s.sample(100);s.write();s.collect()
    # A larger unchanged prefix than the refresh budget needs a stable reader
    # across refreshes. Repeated restarts must not invent completion or lose data.
    s.records.insert(2,dict(type='response_item',payload={'text':'x'*2000}));s.sample(200);s.write()
    compressed=Path(str(s.path)+'.zst');compressed.write_bytes(zstandard.ZstdCompressor().compress(s.path.read_bytes()));s.path.unlink()
    c=s.collector(byte_budget=1000)
    c.collect(NOW,{'records':[s.legacy]})
    for _ in range(3):
        for key in list(_READERS):_close_reader(key)
        result=c.collect(NOW,{'records':[s.legacy]})
        assert result['catching_up'] and result['coverage']=='partial'
        assert daily(result)=={'2026-11-18':110}
        assert c.rollouts.bytes_read<=1000+8_000_001
    for _ in range(10):
        result=c.collect(NOW,{'records':[s.legacy]})
        if not result['catching_up']:break
    assert not result['catching_up'] and daily(result)=={'2026-11-18':220}


def test_malformed_replacement_preserves_verified_historical_measurements(tmp_path):
    s=Source(tmp_path);historical(s);s.sample(100);s.write()
    c=s.collector();assert daily(c.collect(NOW))=={'2026-11-18':110}
    s.path.unlink();s.path.write_text('not json\n')
    result=c.collect(NOW)
    assert daily(result)=={'2026-11-18':110}
    assert result['source_failed'] and result['coverage']=='partial'


def test_resumed_turn_outcome_does_not_relabel_historical_first_turn(tmp_path):
    s=Source(tmp_path);historical(s);s.sample(100)
    s.records.append(dict(type='event_msg',payload={'type':'task_aborted','turn_id':'turn'}))
    s.records.append(dict(type='turn_context',payload={'turn_id':'later'}))
    s.records.append(dict(type='event_msg',payload={'type':'task_complete','turn_id':'later'}));s.write()
    result=s.collector().collect(NOW)
    assert result['events'][0]['outcome']=='failed'


def test_late_assignment_removes_stale_recovery_diagnostics(tmp_path):
    s=Source(tmp_path);historical(s);s.path.write_text('malformed\n')
    c=s.collector();result=c.collect(NOW)
    assert result['rollout_recovery']['unavailable_threads']==1
    with sqlite3.connect(s.home/'state_5.sqlite') as db:
        db.execute('UPDATE threads SET first_user_message=?,updated_at=2',
                   (json.dumps({'role':'development','item':{'id':'owned'}}),))
    result=c.collect(NOW)
    assert result['rollout_recovery']['bound_threads']==0
    assert result['rollout_recovery']['unavailable_threads']==0
    assert not result['source_failed']
    assert not any('Rollout recovery' in gap for gap in result['gaps'])


def test_request_catalog_revalidation_checks_only_one_bounded_page(tmp_path):
    s=Source(tmp_path);historical(s);s.sample(100);s.write()
    run=s.project/'.agent-ops/agentic-harness-test/run'
    for n in range(450):
        folder=run/f'{n:032x}';folder.mkdir()
        (folder/'request.json').write_text(json.dumps({'role':'access','action':'ready'}))
    c=s.collector()
    for _ in range(6):
        result=c.collect(NOW)
        assert c.rollouts.requests_checked<=200
    assert not result['catching_up']
    assert daily(result)=={'2026-11-18':110}
