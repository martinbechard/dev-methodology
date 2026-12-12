"""Real graph/provider/Git integration with simulated workers and MCP claims."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest
import threading
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import patch
from types import SimpleNamespace

import pytest

from codex_backlog.effects import UncertainEffect
from codex_backlog.graph import BacklogGraph
from codex_backlog.project import ProjectBridge
from codex_backlog.provider import revision
from codex_backlog.workspace import git
import test_graph as graph_fixtures
import test_project as project_fixtures


@pytest.fixture
def delivery_case():
    case = LiveGraphTests('runTest')
    case.setUp()
    try:
        yield case
    finally:
        case.doCleanups()


def delivery_checkpoint_crash(case, *, retry, outcome, boundary='disposition'):
    """Actual graph/ledger/provider effects; workers and claim transport are doubles."""
    case.config = replace(case.config, require_approval=True)
    case.items = case.items[:1]
    case.authority['items'] = case.authority['items'][:1]
    repo = case.config.source_repo

    class Claims(project_fixtures.FakeClaims):
        attempts = 0
        calls = 0

        def acquire(self, **fields):
            self.calls += 1
            if fields.get('project_files'):
                self.attempts += 1
                journal = repo / 'claim-events.jsonl'
                event_id = f'admission-{self.attempts}'
                if self.attempts <= int(retry) + int(outcome == 'blocked'):
                    event = {'event_id': event_id, 'claim_id': fields['claim_id'], 'outcome': 'WAIT',
                             'timestamp': datetime.now(timezone.utc).isoformat()}
                    with journal.open('a') as handle:
                        handle.write(json.dumps(event) + '\n')
                    return {'schema_version': 2, 'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED',
                            'journal': {'path': str(journal), 'event_id': event_id}}
                result = super().acquire(**fields)
                result['journal'] = {'path': str(journal), 'event_id': event_id}
                return result
            return super().acquire(**fields)

    claims = Claims()
    bridge = ProjectBridge(case.config, case.ledger, claims, case.authority)
    worker = graph_fixtures.FakeWorker(case.ledger)
    checks = []
    def check(stage, argv):
        checks.append(tuple(argv))
        return bridge.workspaces.test(stage, argv)
    graph = BacklogGraph(case.config, case.ledger, worker, bridge, integration_test_callback=check)
    assert graph.run('delivery-crash', case.items)[0]['verdict'] == 'interrupted'
    prefix = 'delivery-crash/a'
    packet = None
    if retry:
        stopped = graph.resume('delivery-crash', 'a', {'approve': True})
        assert stopped['verdict'] == 'blocked'
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'request_id': 'retry-1', 'run_id': 'delivery-crash', 'item_id': 'a',
                  'action': 'retry_denied_integration', 'candidate_sha': stopped['candidate_sha'],
                  'provider_revision': bridge.latest_stop_binding('delivery-crash', case.items[0])['provider_revision'],
                  'reason': 'Exact denial'}
    op = prefix + '/delivery' + ('/retry/retry-1' if retry else '')

    class ControllerCrash(BaseException):
        pass

    original_deliver, original_release, original_transition = bridge.deliver, bridge._release, bridge._transition
    def deliver(*args, **kwargs):
        result = original_deliver(*args, **kwargs)
        raise ControllerCrash(result)

    def release(run_id, item, claim_id, disposition=None):
        work = bridge.work_binding(run_id, item)['claim']['claim_id']
        if claim_id == work and case.ledger.lookup(op):
            if boundary == 'work-released':
                original_release(run_id, item, claim_id, disposition)
            raise ControllerCrash()
        return original_release(run_id, item, claim_id, disposition)

    def transition(run_id, item, old_revision, old_state, new_state, evidence, archive=None, **kwargs):
        if new_state in {'Blocked', 'Awaiting acceptance'} and case.ledger.lookup(op):
            transition_op = prefix + '/provider/' + (kwargs.get('effect_suffix') or new_state.lower())
            case.ledger.begin(transition_op, {'old_revision': old_revision, 'evidence': evidence, 'archive': archive})
            raise ControllerCrash()
        return original_transition(run_id, item, old_revision, old_state, new_state, evidence, archive, **kwargs)

    name, replacement = (('deliver', deliver) if boundary == 'disposition' else
                         ('_transition', transition) if boundary == 'uncertain-transition' else ('_release', release))
    with patch.object(bridge, name, side_effect=replacement), pytest.raises(ControllerCrash):
        if retry:
            graph.reconcile(packet)
        else:
            graph.resume('delivery-crash', 'a', {'approve': True})
    with graph._controller() as compiled:
        snapshot = compiled.get_state(graph._config('delivery-crash', 'a'))
    assert snapshot.next == ('integrate',)
    assert case.ledger.lookup(op)['verdict'] == outcome
    return SimpleNamespace(graph=graph, bridge=bridge, claims=claims, worker=worker, checks=checks,
                           state=dict(snapshot.values), op=op, packet=packet)


@pytest.mark.parametrize('retry', [False, True], ids=['original', 'retry'])
@pytest.mark.parametrize('outcome', ['blocked', 'complete'])
def test_conclusive_delivery_before_checkpoint_reconciles_without_effects(delivery_case, retry, outcome):
    case = delivery_case
    ctx = delivery_checkpoint_crash(case, retry=retry, outcome=outcome)
    before = case.ledger.receipts('delivery-crash/a/')
    head = git(case.config.source_repo, 'rev-parse', 'HEAD').stdout
    calls = (ctx.claims.calls, list(ctx.claims.releases), len(ctx.worker.calls), len(ctx.checks))
    # Invalid gate/checkpoint evidence must not be hidden by an existing result.
    for changed in ({'candidate_sha': 'different'}, {'review_result': {'verdict': 'CORRECT'}},
                    {'test_result': {'returncode': 1}}, {'provider': {'provider_revision': 'stale'}}):
        with pytest.raises(ValueError):
            ctx.graph._integrate({**ctx.state, **changed})
    result = ctx.graph.run('delivery-crash', case.items)[0]
    assert result['verdict'] == outcome
    assert case.ledger.receipts('delivery-crash/a/') == before
    assert git(case.config.source_repo, 'rev-parse', 'HEAD').stdout == head
    assert (ctx.claims.calls, ctx.claims.releases, len(ctx.worker.calls), len(ctx.checks)) == calls
    assert ctx.graph.run('delivery-crash', case.items)[0] == result
    if outcome == 'blocked':
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'request_id': 'after-crash', 'run_id': 'delivery-crash', 'item_id': 'a',
                  'action': 'retry_denied_integration', 'candidate_sha': result['candidate_sha'],
                  'provider_revision': ctx.bridge.latest_stop_binding('delivery-crash', case.items[0])['provider_revision'],
                  'reason': 'Reconciled exact checkpoint and latest denial'}
        assert ctx.graph.reconcile(packet)['verdict'] == 'complete'
        assert case.ledger.lookup(ctx.op)['verdict'] == 'blocked'
        assert ctx.claims.attempts == int(retry) + 2
    if ctx.packet:
        # Historical decision replay cannot reopen the completed provider.
        before = case.ledger.receipts('delivery-crash/a/')
        assert ctx.graph.reconcile(ctx.packet)['verdict'] == 'complete'
        assert case.ledger.receipts('delivery-crash/a/') == before


@pytest.mark.parametrize('retry', [False, True], ids=['original', 'retry'])
@pytest.mark.parametrize('outcome', ['blocked', 'complete'])
@pytest.mark.parametrize('boundary', ['before-work-release', 'work-released', 'uncertain-transition'])
def test_partial_delivery_disposition_never_replays_mutations(delivery_case, retry, outcome, boundary):
    case = delivery_case
    ctx = delivery_checkpoint_crash(case, retry=retry, outcome=outcome, boundary=boundary)
    before = case.ledger.receipts('delivery-crash/a/')
    head = git(case.config.source_repo, 'rev-parse', 'HEAD').stdout
    calls = (ctx.claims.calls, list(ctx.claims.releases), len(ctx.checks))
    with pytest.raises((ValueError, UncertainEffect), match='receipt|Unresolved|unresolved'):
        ctx.graph._integrate(ctx.state)
    assert case.ledger.receipts('delivery-crash/a/') == before
    assert git(case.config.source_repo, 'rev-parse', 'HEAD').stdout == head
    assert (ctx.claims.calls, ctx.claims.releases, len(ctx.checks)) == calls


@pytest.mark.parametrize('outcome', ['blocked', 'complete'])
def test_delivery_reconciliation_requires_current_disposition_and_all_receipts(delivery_case, outcome):
    case = delivery_case
    ctx = delivery_checkpoint_crash(case, retry=True, outcome=outcome)
    before = case.ledger.receipts('delivery-crash/a/')
    calls = (ctx.claims.calls, list(ctx.claims.releases), len(ctx.checks))
    work = ctx.bridge.work_binding('delivery-crash', case.items[0])['claim']
    transition = ('delivery-crash/a/provider/completed' if outcome == 'complete'
                  else 'delivery-crash/a/provider/blocked-retry-retry-1')
    original_effect = case.ledger.effect
    for missing in (transition, 'delivery-crash/a/release/' + work['claim_id'],
                    'delivery-crash/a/release/' + case.ledger.lookup(
                        'delivery-crash/a/claim/' + transition.rsplit('/', 1)[-1] + '-paths')['claim']['claim_id'],
                    'delivery-crash/a/claim/integration-paths/retry/retry-1',
                    'delivery-crash/a/1/approval'):
        with patch.object(case.ledger, 'effect', side_effect=lambda op: None if op == missing else original_effect(op)):
            with pytest.raises(ValueError):
                ctx.graph._integrate(ctx.state)
    for changed in ({'receipt': None}, {'intent': {'candidate_sha': 'other', 'base_sha': 'other'}}):
        with patch.object(case.ledger, 'effect', side_effect=lambda op: {**original_effect(op), **changed}
                          if op == ctx.op else original_effect(op)):
            with pytest.raises(ValueError):
                ctx.graph._integrate(ctx.state)
    original_lookup = case.ledger.lookup
    with patch.object(case.ledger, 'lookup', side_effect=lambda op: None if '/delivery-binding/' in op else original_lookup(op)):
        with pytest.raises(ValueError, match='gate binding'):
            ctx.graph._integrate(ctx.state)
    with patch.object(case.ledger, 'lookup', side_effect=lambda op: {**original_lookup(op), 'session_id': 'other-review'}
                      if op == 'delivery-crash/a/1/review' else original_lookup(op)):
        with pytest.raises(ValueError, match='gate binding'):
            ctx.graph._integrate(ctx.state)
    ctx.claims.active[work['claim_id']] = work
    with pytest.raises(ValueError, match='ownership differs'):
        ctx.graph._integrate(ctx.state)
    del ctx.claims.active[work['claim_id']]
    with patch.object(ctx.claims, 'status', return_value={'outcome': 'UNKNOWN'}):
        with pytest.raises(ValueError, match='status is uncertain'):
            ctx.graph._integrate(ctx.state)
    # Current provider bytes (including the Completed archive) remain authoritative.
    receipt = case.ledger.lookup(transition)
    path = case.config.source_repo / receipt['provider_path']
    data = path.read_bytes()
    path.write_bytes(data + b'\nChanged provider revision\n')
    with pytest.raises(ValueError, match='disposition differs'):
        ctx.graph._integrate(ctx.state)
    path.write_bytes(data)
    assert case.ledger.receipts('delivery-crash/a/') == before
    assert (ctx.claims.calls, ctx.claims.releases, len(ctx.checks)) == calls
    assert ctx.graph._integrate(ctx.state)['verdict'] == outcome


class LiveGraphTests(unittest.TestCase):
    def setUp(self):
        graph_fixtures.GraphTests.setUp(self)
        repo = self.config.source_repo
        (repo / 'PROJECT.yaml').write_text('resource_coordination:\n  selected: resource-claim\n  deadline_policy:\n    resource_classes:\n      live-model-evaluation:\n        maximum_duration_seconds: 14400\nagent_claim_transport:\n  selected: mcp\nworkflow_selection:\n  canonical_primary_branch: main\n  persistence:\n    default: file\n  commit:\n    default: main-branch\n')
        git(repo, 'branch', '-M', 'main')
        (repo / 'exit.json').write_text(json.dumps({'outcome': 'MULTITASK', 'decision_owner': 'Dev Backlog Coordinator', 'crisis_items_terminal': True}))
        items = []
        for item in self.items:
            relative = f'backlog/feature-backlog/{item.item_id}.md'
            path = repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'# Example\nStatus: Ready\nOwner: Unowned\nType: Feature\nProvider: file\nWork Item ID: {item.item_id}\nCompletion: main-branch\n\n## Requirements\n{item.prompt}\n')
            items.append(replace(item, provider_path=relative, provider_revision=revision(relative, path.read_bytes())))
        self.items = items
        git(repo, 'add', '.')
        git(repo, 'commit', '-m', 'Disposable canonical backlog')
        self.config = replace(self.config, mode='live')
        self.authority = {'approved': True, 'decision_owner': 'Dev Backlog Coordinator',
                          'primary_head': git(repo, 'rev-parse', 'HEAD').stdout.strip(),
                          'crisis_exit': {'path': 'exit.json', 'sha256': hashlib.sha256((repo / 'exit.json').read_bytes()).hexdigest()},
                          'items': [{'item_id': i.item_id, 'provider_path': i.provider_path, 'provider_revision': i.provider_revision,
                                     'allowed_paths': list(i.allowed_paths), 'test_argv': list(i.test_argv)} for i in self.items]}

    def test_parallel_graph_delivers_authoritative_records_and_restart_is_noop(self):
        claims = project_fixtures.FakeClaims()
        bridge = ProjectBridge(self.config, self.ledger, claims, self.authority)
        class OverlappingWorker(graph_fixtures.FakeWorker):
            barrier = threading.Barrier(2)
            def execute(self, request, **kwargs):
                if request.role == 'code':
                    before_go = kwargs.get('before_go')
                    def synchronize_started_workers():
                        if before_go is not None:
                            before_go()
                        self.barrier.wait(timeout=15)
                    kwargs['before_go'] = synchronize_started_workers
                return super().execute(request, **kwargs)
        worker = OverlappingWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, project=bridge,
                             integration_test_callback=bridge.workspaces.test)
        results = graph.run('project-proof', self.items)
        self.assertEqual([r['verdict'] for r in results], ['complete', 'complete'])
        self.assertEqual(worker.peak, 2)
        self.assertFalse(claims.active)
        for item in self.items:
            delivered = (self.config.source_repo / item.provider_path).read_text()
            self.assertIn('Status: Awaiting acceptance', delivered)
            self.assertIn('## Delivery Acceptance', delivered)
            self.assertFalse((self.config.source_repo / f'backlog/completed-backlog/features/{item.item_id}.md').exists())
        head = git(self.config.source_repo, 'rev-parse', 'HEAD').stdout
        self.assertEqual(graph.run('project-proof', self.items), results)
        self.assertEqual(len(worker.calls), 4)
        self.assertEqual(git(self.config.source_repo, 'rev-parse', 'HEAD').stdout, head)

    def _retried_sibling_checks(self, *, break_previous):
        repo = self.config.source_repo
        if break_previous:
            a = self.items[0]
            command = ('{python}', '-B', '-c',
                       'import a,b; assert a.VALUE == 1 and b.VALUE == 0')
            self.items[0] = replace(a, test_argv=command)
            self.authority['items'][0]['test_argv'] = list(command)
        self.config = replace(self.config, require_approval=True)

        class WaitOnceClaims(project_fixtures.FakeClaims):
            def __init__(self):
                super().__init__()
                self.waited = False
                self.journal = repo / 'claim-events.jsonl'

            def acquire(self, **fields):
                if fields.get('project_files') and not self.waited:
                    self.waited = True
                    event = {'event_id': 'wait-a', 'claim_id': fields['claim_id'],
                             'outcome': 'WAIT', 'timestamp': datetime.now(timezone.utc).isoformat()}
                    self.journal.write_text(json.dumps(event) + '\n')
                    return {'schema_version': 2, 'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED',
                            'journal': {'event_id': 'wait-a', 'path': str(self.journal)}}
                receipt = super().acquire(**fields)
                if fields.get('project_files'):
                    receipt['journal'] = {'event_id': 'acquired', 'path': str(self.journal)}
                return receipt

        claims = WaitOnceClaims()
        bridge = ProjectBridge(self.config, self.ledger, claims, self.authority)
        checks = []
        def test_callback(stage, argv):
            checks.append(tuple(argv))
            return bridge.workspaces.test(stage, argv)
        worker = graph_fixtures.FakeWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, project=bridge,
                             integration_test_callback=test_callback)
        self.assertEqual([row['verdict'] for row in graph.run('retry-sibling', self.items)],
                         ['interrupted', 'interrupted'])
        stopped = graph.resume('retry-sibling', 'a', {'approve': True})
        self.assertEqual(stopped['integration']['reason'], 'Exact integration claim WAIT')
        self.assertEqual(self.ledger.lookup('retry-sibling/a/delivery')['verdict'], 'blocked')
        path = repo / self.items[0].provider_path
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'request_id': 'retry-a', 'run_id': 'retry-sibling', 'item_id': 'a',
                  'action': 'retry_denied_integration',
                  'provider_revision': revision(self.items[0].provider_path, path.read_bytes()),
                  'candidate_sha': stopped['candidate_sha'], 'reason': 'Conclusive WAIT reconciled'}
        retried = graph.reconcile(packet)
        self.assertEqual(retried['verdict'], 'complete')
        self.assertEqual(self.ledger.lookup('retry-sibling/a/delivery')['verdict'], 'blocked')
        self.assertEqual(self.ledger.lookup('retry-sibling/a/delivery/retry/retry-a')['verdict'], 'complete')
        checks.clear()
        head = git(repo, 'rev-parse', 'HEAD').stdout.strip()
        later = graph.resume('retry-sibling', 'b', {'approve': True})
        if break_previous:
            self.assertEqual(checks, [tuple(self.authority['items'][0]['test_argv'])])
            self.assertEqual(later['verdict'], 'blocked')
            self.assertEqual(later['integration']['reason'], 'Combined integration tests failed')
            self.assertEqual([row['item_id'] for row in later['integration']['tests']], ['a'])
            self.assertEqual((repo / 'b.py').read_text(), 'VALUE = 0\n')
            self.assertNotEqual(git(repo, 'rev-parse', 'HEAD').stdout.strip(), head)
        else:
            self.assertEqual(checks, [tuple(item['test_argv']) for item in self.authority['items']])
            self.assertEqual(later['verdict'], 'complete')
            self.assertEqual([row['item_id'] for row in later['integration']['tests']], ['a', 'b'])

    def test_retried_completed_sibling_checks_run_before_later_merge(self):
        self._retried_sibling_checks(break_previous=False)

    def test_retried_sibling_failure_blocks_later_merge(self):
        self._retried_sibling_checks(break_previous=True)

    def test_worker_recovery_then_two_waits_keep_latest_stop_and_sibling_checks(self):
        self.config = replace(self.config, require_approval=True)
        repo = self.config.source_repo
        session = str(uuid4())

        class WaitTwiceClaims(project_fixtures.FakeClaims):
            def __init__(self):
                super().__init__()
                self.waits = 0
                self.ids = []
                self.journal = repo / 'claim-events.jsonl'

            def acquire(self, **fields):
                if fields.get('project_files'):
                    self.ids.append(fields['claim_id'])
                    if self.waits < 2:
                        self.waits += 1
                        event = {'event_id': f'wait-{self.waits}', 'claim_id': fields['claim_id'],
                                 'outcome': 'WAIT', 'timestamp': datetime.now(timezone.utc).isoformat()}
                        with self.journal.open('a') as stream:
                            stream.write(json.dumps(event) + '\n')
                        return {'schema_version': 2, 'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED',
                                'journal': {'event_id': event['event_id'], 'path': str(self.journal)}}
                result = super().acquire(**fields)
                if fields.get('project_files'):
                    result['journal'] = {'event_id': 'acquired', 'path': str(self.journal)}
                return result

        class Worker(graph_fixtures.FakeWorker):
            def execute(self, request, *, before_go=None):
                if request.role == 'code' and request.op_id == 'repeat-wait/a/1/code':
                    self.calls.append(request)
                    if before_go:
                        before_go()
                    return self.ledger.perform(request.op_id, {'role': 'code', 'prompt': request.prompt},
                                               lambda: {'result': {'status': 'BLOCKED', 'summary': 'capacity'},
                                                        'session_id': session, 'events_path': 'fixture'})
                if request.role == 'code' and '/resume/' in request.op_id:
                    self.calls.append(request)
                    self.assert_session(request)
                    (request.workspace / 'a.py').write_text('VALUE = 1\n')
                    return self.ledger.perform(request.op_id, {'role': 'code', 'prompt': request.prompt},
                                               lambda: {'result': {'status': 'COMPLETE', 'summary': 'continued'},
                                                        'session_id': session, 'events_path': 'fixture'})
                return super().execute(request, before_go=before_go)

            @staticmethod
            def assert_session(request):
                assert request.resume_session == session

        claims = WaitTwiceClaims()
        bridge = ProjectBridge(self.config, self.ledger, claims, self.authority)
        checks = []
        def test_callback(stage, argv):
            checks.append(tuple(argv))
            return bridge.workspaces.test(stage, argv)
        worker = Worker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, project=bridge,
                             integration_test_callback=test_callback)
        first, sibling = graph.run('repeat-wait', self.items)
        self.assertEqual(first['verdict'], 'blocked')
        self.assertEqual(sibling['verdict'], 'interrupted')
        a = self.items[0]
        revision_now = revision(a.provider_path, (repo / a.provider_path).read_bytes())
        worker_packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                         'request_id': 'continue-a', 'run_id': 'repeat-wait', 'item_id': 'a',
                         'action': 'resume_worker', 'original_op': 'repeat-wait/a/1/code',
                         'provider_revision': revision_now, 'session_id': session,
                         'model': self.config.coding_model, 'reason': 'Conclusive BLOCKED'}
        ready = graph.reconcile(worker_packet)
        self.assertEqual(ready['verdict'], 'interrupted')
        stopped = graph.resume('repeat-wait', 'a', {'approve': True})
        self.assertEqual(stopped['integration']['reason'], 'Exact integration claim WAIT')

        packets = []
        for number in (1, 2):
            revision_now = revision(a.provider_path, (repo / a.provider_path).read_bytes())
            packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                      'request_id': f'retry-{number}', 'run_id': 'repeat-wait', 'item_id': 'a',
                      'action': 'retry_denied_integration', 'provider_revision': revision_now,
                      'candidate_sha': stopped['candidate_sha'], 'reason': 'Exact current WAIT'}
            packets.append(packet)
            stopped = graph.reconcile(packet)
            expected = 'blocked' if number == 1 else 'complete'
            self.assertEqual(stopped['verdict'], expected)
            self.assertEqual(graph.reconcile(packet)['verdict'], expected)
            self.assertEqual(self.ledger.lookup(f'repeat-wait/a/provider/blocked-retry-{("continue-a" if number == 1 else "retry-1")}')['state'], 'Blocked')
        self.assertEqual(claims.ids, [claims.ids[0]] * 3)
        self.assertEqual([row['request_id'] for row in stopped['integration_recovery_history']], ['retry-1', 'retry-2'])
        self.assertEqual(graph.reconcile(packets[0])['verdict'], 'complete')
        self.assertEqual(graph.reconcile(worker_packet)['verdict'], 'complete')
        self.assertEqual([receipt['outcome'] for receipt in (
            self.ledger.lookup('repeat-wait/a/claim/integration-paths'),
            self.ledger.lookup('repeat-wait/a/claim/integration-paths/retry/retry-1'))],
            ['CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED'] * 2)
        checks.clear()
        later = graph.resume('repeat-wait', 'b', {'approve': True})
        self.assertEqual(later['verdict'], 'complete')
        self.assertEqual([row['item_id'] for row in later['integration']['tests']], ['a', 'b'])
        self.assertEqual(checks, [tuple(item['test_argv']) for item in self.authority['items']])

    def _worker_then_amendment_stop(self, *, reject_review):
        self.config = replace(self.config, require_approval=True)
        command = ('{python}', '-B', '-c', 'import a,generated; assert a.VALUE == generated.VALUE == 1')
        self.items = [replace(self.items[0], max_attempts=1, test_argv=command)]
        self.authority['items'] = [{**self.authority['items'][0], 'test_argv': list(command)}]
        session = str(uuid4())
        item = self.items[0]
        repo = self.config.source_repo

        class Worker(graph_fixtures.FakeWorker):
            def execute(self, request, *, before_go=None):
                def action():
                    if before_go:
                        before_go()
                    self.calls.append(request)
                    if request.role == 'code':
                        if request.resume_session:
                            assert request.resume_session == session
                            (request.workspace / 'a.py').write_text('VALUE = 1\n')
                        result = {'status': 'COMPLETE' if request.resume_session else 'BLOCKED',
                                  'summary': 'continued' if request.resume_session else 'capacity'}
                    else:
                        result = {'verdict': 'CORRECT', 'feedback': 'Critical generated dependency defect'}
                    return {'result': result, 'session_id': session, 'events_path': 'fixture'}
                return self.ledger.perform(request.op_id, {'role': request.role}, action)

        claims = project_fixtures.FakeClaims()
        bridge = ProjectBridge(self.config, self.ledger, claims, self.authority)
        worker = Worker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, bridge,
                             integration_test_callback=bridge.workspaces.test)
        first = graph.run('mixed-stop', self.items)[0]
        self.assertEqual(first['verdict'], 'blocked')
        prefix = 'mixed-stop/a/'
        original_stop = self.ledger.effect(prefix + 'provider/blocked')
        worker_packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                         'request_id': 'worker', 'run_id': 'mixed-stop', 'item_id': 'a',
                         'action': 'resume_worker', 'original_op': prefix + '1/code',
                         'provider_revision': original_stop['receipt']['provider_revision'],
                         'session_id': session, 'model': self.config.coding_model, 'reason': 'Capacity continuation'}
        missing = graph.reconcile(worker_packet)
        self.assertEqual(missing['verdict'], 'blocked')
        self.assertNotEqual(missing['test_result']['returncode'], 0)
        worker_stop = self.ledger.effect(prefix + 'provider/blocked-retry-worker')
        self.assertEqual(worker_stop['intent']['old_revision'], missing['provider']['provider_revision'])
        generator = ['{python}', '-B', '-c',
                     "open('generated.py','w').write('VALUE = %d\\n')" % (1 if reject_review else 2)]
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'request_id': 'generator', 'run_id': 'mixed-stop', 'item_id': 'a',
                  'action': 'amend_generated', 'provider_revision': worker_stop['receipt']['provider_revision'],
                  'candidate_sha': missing['candidate_sha'], 'generated_paths': ['generated.py'],
                  'generator_argv': generator, 'reason': 'Exact omitted dependency'}
        class ControllerCrash(BaseException):
            pass
        original_blocked = graph._blocked
        def stop_then_crash(state):
            original_blocked(state)
            raise ControllerCrash()
        # The stop receipt is durable but the blocked node has not checkpointed.
        with patch.object(graph, '_blocked', side_effect=stop_then_crash):
            with self.assertRaises(ControllerCrash):
                graph.reconcile(packet)
        stopped = self.ledger.effect(prefix + 'provider/blocked-retry-generator')
        before = self.ledger.receipts(prefix)
        release_count = len(claims.releases)
        # Resume the pending node, not the already checkpointed amendment decision.
        result = graph.run('mixed-stop', self.items)[0]
        self.assertEqual(result['verdict'], 'blocked')
        self.assertEqual(result['provider'], self.ledger.lookup(prefix + 'provider/resume-generator'))
        self.assertEqual(stopped['intent']['old_revision'], result['provider']['provider_revision'])
        self.assertEqual(stopped['receipt']['provider_revision'], revision(item.provider_path, (repo / item.provider_path).read_bytes()))
        self.assertIn('Status: Blocked', (repo / item.provider_path).read_text())
        claim = self.ledger.lookup(prefix + 'claim/resume-work-generator')['claim']
        self.assertEqual(self.ledger.lookup(prefix + 'release/' + claim['claim_id'])['outcome'], 'RELEASED')
        # The injected controller crash can retain a model lease for separate
        # reconciliation. The current item work ownership must be released.
        self.assertNotIn(claim['claim_id'], claims.active)
        self.assertTrue(all(c.get('resources') == ['live-model:codex:backlog'] for c in claims.active.values()))
        self.assertEqual(len(claims.releases), release_count)
        self.assertEqual(self.ledger.receipts(prefix), before)
        self.assertEqual(self.ledger.effect(prefix + 'provider/blocked'), original_stop)
        self.assertEqual(self.ledger.effect(prefix + 'provider/blocked-retry-worker'), worker_stop)
        self.assertEqual(len({original_stop['receipt']['provider_revision'], worker_stop['receipt']['provider_revision'],
                              stopped['receipt']['provider_revision']}), 3)
        self.assertEqual([r.op_id for r in worker.calls if r.role == 'code'],
                         [prefix + '1/code', prefix + '2/code/resume/worker'])
        if reject_review:
            self.assertEqual(result['test_result']['returncode'], 0)
            self.assertEqual(result['review_result']['verdict'], 'CORRECT')
        else:
            self.assertNotEqual(result['test_result']['returncode'], 0)
            self.assertFalse([r for r in worker.calls if r.role == 'review'])
        calls = len(worker.calls)
        for prior in (worker_packet, packet):
            self.assertEqual(graph.reconcile(prior)['candidate_sha'], result['candidate_sha'])
        self.assertEqual(len(worker.calls), calls)
        self.assertEqual(self.ledger.receipts(prefix), before)
        with self.assertRaisesRegex(ValueError, 'checkpoint differs'):
            graph._blocked(missing)

    def test_worker_recovery_then_amendment_test_failure_stops_current_transition(self):
        self._worker_then_amendment_stop(reject_review=False)

    def test_worker_recovery_then_amendment_review_rejection_stops_current_transition(self):
        self._worker_then_amendment_stop(reject_review=True)

    def test_live_approval_resume_without_reviewed_callback_cannot_merge(self):
        self.config = replace(self.config, require_approval=True)
        self.items = self.items[:1]
        self.authority['items'] = self.authority['items'][:1]
        bridge = ProjectBridge(self.config, self.ledger, project_fixtures.FakeClaims(), self.authority)
        worker = graph_fixtures.FakeWorker(self.ledger)
        reviewed = BacklogGraph(self.config, self.ledger, worker, project=bridge,
                                integration_test_callback=bridge.workspaces.test)
        self.assertEqual(reviewed.run('approval-gate', self.items)[0]['verdict'], 'interrupted')
        head = git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip()
        bare = BacklogGraph(self.config, self.ledger, worker, project=bridge)
        for answer in ({'approve': True}, {'approve': True, 'reason': 'Reviewed exact candidate'}):
            with self.assertRaisesRegex(ValueError, 'sealed host integration test callback'):
                bare.resume('approval-gate', self.items[0].item_id, answer)
        self.assertIsNone(self.ledger.lookup('approval-gate/a/delivery'))
        self.assertEqual(git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip(), head)
        self.assertEqual(reviewed.resume('approval-gate', self.items[0].item_id, {'approve': True})['verdict'], 'complete')

    def test_live_retry_without_reviewed_callback_cannot_merge(self):
        bridge = ProjectBridge(self.config, self.ledger, project_fixtures.FakeClaims(), self.authority)
        bare = BacklogGraph(self.config, self.ledger, graph_fixtures.FakeWorker(self.ledger), project=bridge)
        state = {'run_id': 'retry-gate', 'item': self.items[0].to_dict(), 'workspace': 'unused',
                 'candidate_sha': 'candidate', 'base_sha': 'base', 'attempt': 1,
                 'integration_recovery': {'request_id': 'retry-1'}}
        head = git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip()
        with self.assertRaisesRegex(ValueError, 'sealed host integration test callback'):
            bare._integrate(state)
        self.assertIsNone(self.ledger.lookup('retry-gate/a/delivery/retry/retry-1'))
        self.assertEqual(git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip(), head)

    def _single_bridge(self, *, approval=False, max_attempts=3):
        self.items = [replace(self.items[0], max_attempts=max_attempts)]
        self.authority['items'] = self.authority['items'][:1]
        self.config = replace(self.config, require_approval=approval)
        claims = project_fixtures.FakeClaims()
        return claims, ProjectBridge(self.config, self.ledger, claims, self.authority)

    def test_known_blocked_coder_releases_work_without_changing_provider_lifecycle(self):
        claims, bridge = self._single_bridge()
        class BlockedWorker(graph_fixtures.FakeWorker):
            def execute(self, request, *, before_go=None):
                def action():
                    if before_go:
                        before_go()
                    self.calls.append(request)
                    return {'result': {'status': 'BLOCKED', 'summary': 'Missing requirement'}, 'session_id': 'blocked'}
                return self.ledger.perform(request.op_id, {'role': request.role}, action)
        worker = BlockedWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, project=bridge)
        result = graph.run('blocked-code', self.items)
        self.assertEqual(result[0]['verdict'], 'blocked')
        self.assertFalse(claims.active)
        self.assertIn('Status: Blocked', (self.config.source_repo / self.items[0].provider_path).read_text())
        self.assertEqual(graph.run('blocked-code', self.items), result)
        self.assertEqual(len(worker.calls), 1)

    def test_correction_limit_releases_work_claim(self):
        claims, bridge = self._single_bridge(max_attempts=1)
        worker = graph_fixtures.FakeWorker(self.ledger, fail_first=True)
        result = BacklogGraph(self.config, self.ledger, worker, project=bridge).run('limit', self.items)[0]
        self.assertEqual(result['verdict'], 'blocked')
        self.assertEqual(len(worker.calls), 1)
        self.assertFalse(claims.active)

    def test_declining_approval_releases_work_without_new_workers(self):
        claims, bridge = self._single_bridge(approval=True)
        worker = graph_fixtures.FakeWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, project=bridge)
        result = graph.run('decline', self.items)[0]
        self.assertEqual(result['verdict'], 'interrupted')
        result = graph.resume('decline', self.items[0].item_id, {'approve': False})
        self.assertEqual(result['verdict'], 'blocked')
        self.assertFalse(claims.active)
        self.assertEqual(len(worker.calls), 2)

    def test_restart_after_provider_change_launches_no_worker(self):
        claims, bridge = self._single_bridge()
        worker = graph_fixtures.FakeWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker, project=bridge)
        class ControllerCrash(BaseException):
            pass
        def crash_before_code(state):
            raise ControllerCrash()
        graph._code = crash_before_code
        with self.assertRaises(ControllerCrash):
            graph.run('restart-guard', self.items)
        path = self.config.source_repo / self.items[0].provider_path
        path.write_text(path.read_text().replace('Status: Running', 'Status: Blocked'))
        git(self.config.source_repo, 'add', '--', self.items[0].provider_path)
        git(self.config.source_repo, 'commit', '-m', 'Coordinator stops execution')
        result = BacklogGraph(self.config, self.ledger, worker, project=bridge).run('restart-guard', self.items)[0]
        self.assertEqual(result['verdict'], 'interrupted')
        self.assertIn('provider', result['error'])
        self.assertEqual(worker.calls, [])
