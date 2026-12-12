"""Operational accounting through the actual harness journal and request boundary."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from codex_backlog.operational_usage import OperationalUsageCollector
from codex_backlog.usage import USAGE_SOURCE_REGISTRY

NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)


class Journal:
    def __init__(self, root):
        self.project = root / 'project'
        self.deployment = self.project / '.agent-ops/agentic-harness-test'
        self.run = self.deployment / 'run'
        self.run.mkdir(parents=True)
        (self.deployment / 'deployment.json').write_text('{}')
        (self.deployment / 'config.yaml').write_text('project: ' + str(self.project))
        self.log = self.run / 'activities.jsonl'
        self.log.touch()
        self.storage = root / 'analytics'
        self.collector = OperationalUsageCollector(self.project, self.storage)

    def append(self, event, invocation='a'*32, at=NOW, **fields):
        row = dict(timeUnixNano=str(int(at.timestamp()*1e9)), event=event, invocation=invocation, **fields)
        with self.log.open('a') as stream:
            stream.write(json.dumps(row)+'\n')
        return row

    def start(self, invocation='a'*32, request=None, at=NOW):
        directory = self.run / invocation
        directory.mkdir(exist_ok=True)
        request = request or {'role':'access', 'action':'ready'}
        (directory / 'request.json').write_text(json.dumps(request))
        self.append('agent_started', invocation, at, role=request['role'], item=None)
        self.output({'event':'thread_started','thread':invocation}, invocation, at)

    def output(self, event, invocation='a'*32, at=NOW):
        self.append('agent_output', invocation, at, text=json.dumps(event)+'\n')

    def usage(self, count=100, invocation='a'*32, at=NOW, **changes):
        total = {'inputTokens':count, 'cachedInputTokens':count//2, 'outputTokens':count//10,
                 'reasoningOutputTokens':count//20, 'totalTokens':count+count//10}
        total.update(changes)
        event = {'method':'thread/tokenUsage/updated', 'payload':{'threadId':invocation,'turnId':'turn', 'tokenUsage':{'total':total}}}
        self.output(event, invocation, at)
        return event

    def collect(self, now=NOW):
        return self.collector.collect(now)


def total(result, day='2026-11-17'):
    return next(row['total_tokens'] for row in result['days'] if row['day']==day)


def test_registered_journal_is_optional_until_observed_and_resumes_without_double_count(tmp_path):
    journal = Journal(tmp_path)
    ops = journal.deployment.parent
    directory = ops / USAGE_SOURCE_REGISTRY
    directory.mkdir()
    ledger = ops / "item-budget-current.json"
    ledger.write_text("{}")
    registration = directory / "run.json"

    def register(state):
        registration.write_text(json.dumps({
            "version": 1, "repository": str(journal.project),
            "state": str(state), "item_budget_ledger": str(ledger),
        }))

    # No automatic deployment name and no journal yet.
    standalone = ops / "standalone"
    journal.run.rename(standalone)
    journal.run = standalone
    journal.log = standalone / "activities.jsonl"
    journal.log.unlink()
    register(standalone)
    assert not journal.collect()["source_failed"]
    journal.start()
    journal.usage()
    assert total(journal.collect()) == 110
    assert total(journal.collect()) == 110
    assert journal.collector.bytes_read == 0
    journal.collector = OperationalUsageCollector(journal.project, journal.storage)
    assert total(journal.collect()) == 110
    journal.log.unlink()
    assert journal.collect()["source_failed"]

    for bad_state in (tmp_path, ops / "missing", ops / "escape"):
        if bad_state.name == "escape":
            bad_state.symlink_to(tmp_path, target_is_directory=True)
        register(bad_state)
        result = journal.collect()
        assert total(result) == 110
        assert any("existing harness state directory" in gap for gap in result["gaps"])


def test_dispatch_assigned_decisions_failure_retry_and_duplicate(tmp_path):
    j=Journal(tmp_path)
    j.start(); event=j.usage()
    j.append('agent_exited', exit_code=1)
    j.start('b'*32); j.usage(200,'b'*32)
    j.start('c'*32, {'role':'development','item':{'id':'item'}}); j.usage(900,'c'*32)
    j.start('d'*32, {'role':'access','action':'decision','submission':{'item_id':'item'}}); j.usage(900,'d'*32)
    result=j.collect()
    assert total(result)==330
    assert len(result['events'])==2
    assert {r['purpose'] for r in result['events']}=={'Find ready work'}
    assert result['events'][0]['outcome']=='failed'
    j.output(event)
    assert total(j.collect())==330
    assert total(j.collect())==330
    assert j.collector.bytes_read==0
    j.collector=OperationalUsageCollector(j.project,j.storage)
    assert total(j.collect())==330
    assert j.collector.bytes_read==0


def test_metrics_unknown_zero_and_replay_late_sample(tmp_path):
    j=Journal(tmp_path); j.start(); j.usage(0)
    j.start('b'*32); j.usage(100,'b'*32,cachedInputTokens=None)
    j.start('c'*32)
    result=j.collect()
    assert total(result)==110
    rows={r['event_id']:r for r in result['events']}
    assert rows['a'*32]['coverage']=='measured' and rows['a'*32]['total_tokens']==0
    assert rows['b'*32]['coverage']=='partial' and rows['b'*32]['cached_input_tokens'] is None
    assert rows['c'*32]['coverage']=='unknown' and rows['c'*32]['total_tokens'] is None
    assert rows['b'*32]['input_tokens']==100 and rows['b'*32]['output_tokens']==10 and rows['b'*32]['reasoning_output_tokens']==5
    j.usage(200,'b'*32); assert total(j.collect())==220
    j.usage(50,'b'*32); assert total(j.collect())==220


def test_day_rollover_timezone_and_late_import(tmp_path):
    j=Journal(tmp_path)
    j.collector=OperationalUsageCollector(j.project,j.storage,'America/Toronto')
    earlier=datetime(2026,11,17,4,59,tzinfo=timezone.utc)
    later=datetime(2026,11,17,5,1,tzinfo=timezone.utc)
    j.start(at=earlier); j.usage(at=earlier); j.usage(200,at=later)
    result=j.collect()
    assert total(result,'2026-11-16')==110 and total(result)==110
    j.start('b'*32,at=earlier); j.usage(50,'b'*32,at=earlier)
    result=j.collect()
    assert total(result,'2026-11-16')==165 and total(result)==110
    assert result['timezone']=='America/Toronto'
    j.collector=OperationalUsageCollector(j.project,j.storage,'America/Toronto')
    assert total(j.collect(),'2026-11-16')==165


def test_fragment_restart_incomplete_journal_and_rotation(tmp_path):
    j=Journal(tmp_path); j.start()
    event=j.usage()
    j.collect()
    value=json.dumps({**event,'payload':{**event['payload'],'tokenUsage':{'total':{'inputTokens':200,'cachedInputTokens':100,'outputTokens':20,'reasoningOutputTokens':10,'totalTokens':220}}}})+'\n'
    j.append('agent_output',text=value[:70]); j.collect()
    j.collector=OperationalUsageCollector(j.project,j.storage)
    j.append('agent_output',text=value[70:]); assert total(j.collect())==220
    content=j.log.read_bytes()
    j.log.rename(j.log.with_suffix('.old'))
    j.log.write_bytes(content)
    result=j.collect(); assert total(result)==220 and result['gaps']
    with j.log.open('ab') as f:f.write(b'{"unfinished":')
    result=j.collect(); assert result['catching_up']
    assert total(result)==220


def test_missing_request_and_baseline_are_not_counted(tmp_path):
    j=Journal(tmp_path)
    j.append('agent_started',role='access',item=None); j.usage()
    result=j.collect()
    assert total(result) is None
    assert result['events'][0]['coverage']=='unknown'
    j.start('b'*32)
    j.output({'method':'thread/tokenUsage/updated','payload':{'threadId':'old','turnId':'turn','tokenUsage':{'total':{'inputTokens':9999,'outputTokens':99,'totalTokens':10098}}}},'b'*32)
    assert total(j.collect()) is None


def test_foreign_deployment_and_storage_binding(tmp_path):
    j=Journal(tmp_path);j.start();j.usage()
    (j.deployment/'config.yaml').write_text('project: /another/project')
    assert total(j.collect()) is None
    j=Journal(tmp_path/'second');j.start();j.usage();j.collect()
    other=OperationalUsageCollector(tmp_path/'third',j.storage)
    with pytest.raises(ValueError,match='another repository'):other.collect()


def test_legacy_overlap_attribution_and_restart_history(tmp_path):
    j=Journal(tmp_path);j.start();j.usage()
    def record(thread, **changes):
        return dict(thread_id=thread, turn_id='turn', identity_kind='explicit', scope='harness',
                    agent='coordinator', item_id=None, completed_unix=NOW.timestamp(),
                    measurement_status='measured', execution_outcome='completed',
                    usage={'input_tokens':100,'cached_input_tokens':50,'output_tokens':10,'reasoning_output_tokens':5}, **changes)
    records=[record('a'*32), record('legacy')]
    result=j.collector.collect(NOW,{'records':records})
    assert total(result)==220 and len(result['events'])==2
    assert total(j.collect())==220
    records[0]['item_id']='assigned-late'
    assert total(j.collector.collect(NOW,{'records':records}))==110
    j.collector=OperationalUsageCollector(j.project,j.storage)
    assert total(j.collect())==110


def test_missing_journal_retains_measured_usage(tmp_path):
    j=Journal(tmp_path);j.start();j.usage();j.collect()
    j.log.unlink()
    result, _, failed = j.collector.observe(usage={})
    assert failed and total(result)==110 and result['source_failed']


def standalone_probe(journal, *, controller_started=False, run_name="run-probe"):
    (journal.deployment / "deployment.json").write_text(json.dumps({
        "controller_started": controller_started,
    }))
    run = journal.deployment / run_name
    invocation = run / ("a" * 32)
    invocation.mkdir(parents=True, exist_ok=True)
    (invocation / "output.log").write_text("{}\n")
    return run


def test_journal_free_standalone_probe_is_partial_without_failing_refresh(tmp_path, monkeypatch):
    journal = Journal(tmp_path)
    monkeypatch.setattr(journal.collector.rollouts, "discover", lambda *args, **kwargs: (False, False))
    monkeypatch.setattr(journal.collector.rollouts, "observe", lambda *args: (False, False, False))
    journal.start()
    journal.usage()
    run = standalone_probe(journal)

    result, _, failed = journal.collector.observe(usage={})
    assert not failed and not result["source_failed"]
    assert result["coverage"] == "partial"
    assert total(result) == 110
    assert len(result["events"]) == 1
    assert any("run-probe" in gap and "no activity journal" in gap for gap in result["gaps"])

    (run / "activities.jsonl").touch()
    result, _, failed = journal.collector.observe(usage={})
    assert not failed
    assert not any("no activity journal" in gap for gap in result["gaps"])

    (run / "activities.jsonl").unlink()
    result, _, failed = journal.collector.observe(usage={})
    assert failed and result["source_failed"]
    assert not any("no activity journal" in gap for gap in result["gaps"])


@pytest.mark.parametrize("fault", ["other-run", "active-controller", "malformed-flag",
                                    "no-invocation-log", "unsafe-invocation-log",
                                    "unsafe-journal", "permission", "disappears-before-open"])
def test_standalone_probe_does_not_excuse_other_journal_failures(tmp_path, monkeypatch, fault):
    journal = Journal(tmp_path)
    run = standalone_probe(journal,
                           controller_started={"active-controller": True, "malformed-flag": "false"}.get(fault, False),
                           run_name="run-other" if fault == "other-run" else "run-probe")
    if fault in {"no-invocation-log", "unsafe-invocation-log"}:
        output = run / ("a" * 32) / "output.log"
        output.unlink()
        if fault == "unsafe-invocation-log":
            output.symlink_to(journal.log)
    elif fault == "unsafe-journal":
        (run / "activities.jsonl").symlink_to(tmp_path / "missing")
    elif fault == "permission":
        real_stat = Path.stat

        def deny(path, *args, **kwargs):
            if path == run / "activities.jsonl":
                raise PermissionError("Journal access denied")
            return real_stat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", deny)
    elif fault == "disappears-before-open":
        log = run / "activities.jsonl"
        log.touch()
        real_open = Path.open

        def disappear(path, *args, **kwargs):
            if path == log:
                raise FileNotFoundError("Journal disappeared before open")
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", disappear)

    result, _, failed = journal.collector.observe(usage={})
    assert failed and result["source_failed"]
    assert not any("no activity journal" in gap for gap in result["gaps"])



def test_observation_distinguishes_bound_input_failure_from_incomplete_coverage(tmp_path, monkeypatch):
    j = Journal(tmp_path)
    monkeypatch.setattr(j.collector.rollouts, "discover", lambda *args, **kwargs: (False, False))
    monkeypatch.setattr(j.collector.rollouts, "observe", lambda *args: (False, False, False))
    j.start()
    j.usage()
    j.collect()
    for source, expected_failure in [
        ({"result": "failed_retained"}, True),
        ({"result": "failed"}, True),
        ({"result": "failed", "eligibility_unknown": True}, False),
        ({"result": "partial"}, False),
    ]:
        projection, _, failed = j.collector.observe(usage={"sources": [source]})
        assert failed is expected_failure
        assert projection["source_failed"] and total(projection) == 110


def test_incremental_read_is_only_appended_bytes(tmp_path):
    j=Journal(tmp_path);j.start();j.usage();j.collect()
    previous=j.log.stat().st_size
    j.usage(200)
    assert total(j.collect())==220
    assert j.collector.bytes_read==j.log.stat().st_size-previous
    assert total(j.collect())==220 and j.collector.bytes_read==0


def test_incomplete_journal_keeps_full_legacy_evidence(tmp_path):
    j=Journal(tmp_path)
    directory=j.run/('a'*32);directory.mkdir()
    (directory/'request.json').write_text(json.dumps({'role':'access','action':'ready'}))
    j.append('agent_started',role='access',item=None)
    # No thread_started: retained tail cannot establish the first cumulative baseline.
    j.usage(100)
    row=dict(thread_id='a'*32,turn_id='turn',identity_kind='explicit',scope='harness',
             invocation_id='a'*32,agent='access',completed_unix=NOW.timestamp(),measurement_status='measured',
             usage={'input_tokens':100,'cached_input_tokens':50,'output_tokens':10,'reasoning_output_tokens':5})
    assert total(j.collector.collect(NOW,{'records':[row]}))==110
    j.usage(200)
    assert total(j.collector.collect(NOW,{'records':[row]}))==110
    row['usage']={'input_tokens':200,'cached_input_tokens':100,'output_tokens':20,'reasoning_output_tokens':10}
    assert total(j.collector.collect(NOW,{'records':[row]}))==220
    assert total(j.collector.collect(NOW,{'records':[row]}))==220


def test_empty_retained_history_is_not_measured_zero(tmp_path):
    j=Journal(tmp_path)
    result=j.collect()
    assert total(result) is None and result['days'][0]['coverage']=='partial'
    j.start();j.usage(0)
    assert total(j.collect())==0


def test_unidentified_known_harness_event_is_visible_unknown(tmp_path):
    j=Journal(tmp_path)
    row=dict(thread_id='thread',turn_id='ordinal-1',identity_kind='ordinal',scope='harness',
             operation_id='context/job/1',agent='context_reader',completed_unix=NOW.timestamp(),
             usage={'input_tokens':100,'output_tokens':10})
    result=j.collector.collect(NOW,{'records':[row]})
    assert total(result) is None
    assert result['events'][0]['coverage']=='unknown'
    assert result['events'][0]['purpose']=='Explain a decision'


def test_failed_refresh_across_midnight_keeps_history_without_yesterdays_topline(tmp_path):
    from codex_backlog.operational_usage import retain_failed_projection
    j=Journal(tmp_path);j.start();j.usage();previous=j.collect()
    current={'coverage':'unavailable','today':'2026-11-18','source_failed':True,'days':[],'events':[]}
    result=retain_failed_projection(previous,current)
    assert result['today']=='2026-11-18'
    assert total(result,'2026-11-18') is None
    assert total(result,'2026-11-17')==110
    assert result['events']==previous['events'] and result['generated_at']==previous['generated_at']


def test_repeated_unknown_baseline_cannot_create_measured_zero(tmp_path):
    j=Journal(tmp_path)
    directory=j.run/('a'*32);directory.mkdir()
    (directory/'request.json').write_text(json.dumps({'role':'access','action':'ready'}))
    j.append('agent_started',role='access',item=None);j.usage();j.collect();j.usage()
    assert total(j.collect()) is None


def test_operation_scoped_cli_history_migrates_and_survives_restart(tmp_path):
    j = Journal(tmp_path)
    row = dict(thread_id='thread', turn_id='ordinal:1', identity_kind='ordinal', scope='harness',
               operation_id='context/job/0', execution_id='thread', agent='context_reader',
               completed_unix=NOW.timestamp(), measurement_status='measured', execution_outcome='completed',
               usage={'input_tokens':100, 'cached_input_tokens':50, 'output_tokens':10, 'reasoning_output_tokens':5})
    assert total(j.collector.collect(NOW, {'records':[row]})) is None
    row['identity_kind'] = 'operation_ordinal'
    second = dict(row, turn_id='ordinal:2')
    for _ in range(2):
        result = j.collector.collect(NOW, {'records':[row, second]})
        assert total(result) == 220 and len(result['events']) == 2
    j.collector = OperationalUsageCollector(j.project, j.storage)
    assert total(j.collect()) == 220
    # Later evidence that another operation reused the thread invalidates the
    # ordinal proof, even when the earlier stream is absent from this refresh.
    assert total(j.collector.collect(NOW, {'records':[dict(row, operation_id='context/job/1')]})) is None
    assert total(j.collect()) is None


def test_completed_cli_call_replaces_its_saved_unknown_placeholder(tmp_path):
    j = Journal(tmp_path)
    placeholder = dict(operation_id='context/job/0', execution_id='context/job/0', thread_id=None,
        turn_id=None, identity_kind='execution_placeholder', scope='harness', started_unix=NOW.timestamp(), usage={})
    assert len(j.collector.collect(NOW, {'records':[placeholder]})['events']) == 1
    measured = dict(placeholder, execution_id='thread', thread_id='thread', turn_id='ordinal:1',
        identity_kind='operation_ordinal', measurement_status='measured', usage={'input_tokens':100,'output_tokens':10})
    for records in ([measured], [placeholder, measured], [placeholder]):
        result = j.collector.collect(NOW, {'records':records})
        assert len(result['events']) == 1 and total(result) == 110
    assert total(j.collector.collect(NOW, {'records':[dict(placeholder, item_id='assigned')]})) is None
    assert total(j.collect()) is None


def test_late_explicit_or_item_evidence_cannot_double_count_cli_usage(tmp_path):
    j = Journal(tmp_path)
    ordinal = dict(thread_id='thread', turn_id='ordinal:1', identity_kind='operation_ordinal', scope='harness',
        operation_id='context/job/0', execution_id='thread', completed_unix=NOW.timestamp(),
        measurement_status='measured', usage={'input_tokens':100,'output_tokens':10})
    assert total(j.collector.collect(NOW, {'records':[ordinal]})) == 110
    explicit = dict(ordinal, turn_id='native-turn', identity_kind='explicit', operation_id=None)
    result = j.collector.collect(NOW, {'records':[explicit]})
    assert total(result) == 110
    explicit['item_id'] = 'assigned'
    assert total(j.collector.collect(NOW, {'records':[explicit]})) is None
    assert total(j.collect()) is None


@pytest.mark.parametrize('thread', ['thread', None])
@pytest.mark.parametrize('assignment', [{'item_id':'assigned'}, {'has_item_attribution':True}])
def test_upgrade_preserves_assigned_legacy_placeholder(tmp_path, thread, assignment):
    from contextlib import closing
    from codex_backlog.operational_usage import _key
    j = Journal(tmp_path)
    # Seed bytes using the old schema/key: that implementation did not persist
    # identity_kind and collapsed unknown turns at operation/execution scope.
    saved = dict(operation_id='context/job/0', execution_id=thread or 'context/job/0', thread_id=thread,
                 turn_id='ordinal:1' if thread else None, scope='harness', usage={}, **assignment)
    with closing(j.collector._connect()) as db, db:
        j.collector._save(db, 'legacy', _key('unknown', saved['operation_id'], saved['execution_id']), saved)
    measured = dict(operation_id='context/job/0', execution_id='thread', thread_id='thread', turn_id='ordinal:1',
        identity_kind='operation_ordinal', scope='harness', completed_unix=NOW.timestamp(),
        measurement_status='measured', usage={'input_tokens':100,'output_tokens':10})
    assert total(j.collector.collect(NOW, {'records':[measured]})) is None
    j.collector = OperationalUsageCollector(j.project,j.storage)
    assert total(j.collect()) is None


def test_unknown_call_keeps_overall_coverage_partial(tmp_path):
    journal = Journal(tmp_path)
    journal.append('agent_started', role='access', item=None)
    result = journal.collect()
    assert result['events'][0]['coverage'] == 'unknown'
    assert result['days'][0]['coverage'] == 'partial'
    assert result['coverage'] == 'partial'


def test_allocations_preserve_instants_across_local_midnight_and_dst(tmp_path):
    j = Journal(tmp_path)
    stamps = [datetime(2026, 11, 1, hour, 30, tzinfo=timezone.utc) for hour in (3, 5, 6)]
    j.start(at=stamps[0])
    for count, stamp in enumerate(stamps, 1):
        j.usage(count * 100, at=stamp)
    result = j.collect()
    # A single UTC event/day must retain enough information to split in Toronto.
    assert len(result['events']) == 1
    allocations = result['events'][0]['allocations']
    assert [row['timestamp'] for row in allocations] == [stamp.isoformat() for stamp in stamps]
    assert [row['total_tokens'] for row in allocations] == [110, 110, 110]
    assert sum(row['total_tokens'] for row in allocations) == result['events'][0]['total_tokens']
    assert 'history_note' not in result
    assert j.collect()['events'] == result['events']
