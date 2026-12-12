"""Real campaign/item graphs and Git; Codex and claims are explicit doubles."""
from dataclasses import replace
import json
import threading
import unittest
from types import SimpleNamespace

from codex_backlog.campaign import CampaignGraph
from codex_backlog.project import ProjectBridge
from codex_backlog.workspace import git
import test_graph as graph_fixtures
import test_live_graph as live_fixtures
import test_project as project_fixtures


def measured_code_rendezvous(barrier, timeout=2):
    """Require two fake code actions to overlap after entering measured work."""
    barrier.wait(timeout=timeout)


class CampaignTests(unittest.TestCase):
    def setUp(self):
        live_fixtures.LiveGraphTests.setUp(self)
        self.authority['automatic_recovery'] = True
        self.claims = project_fixtures.FakeClaims()
        self.bridge = ProjectBridge(self.config, self.ledger, self.claims, self.authority)

    def scheduling_observer(self):
        """Explicit test coordinator authority for the fixture's first dispatch."""
        observation = self.bridge.observe_mode()
        revisions = {r['item_id']: r['revision'] for r in observation['snapshot']['items']}
        return {'paused': False, 'mode': observation['mode'], 'epoch': observation.get('epoch'),
                'concurrency': observation['capacity'], 'invocation_limit': 2,
                'resource_status': 'observed', 'reservations': self.claims.status()['claims'],
                'decisions': {'schema_version': 1, 'producer': 'fixture coordinator', 'decided_at': '2026-01-01T00:00:00Z',
                              'decisions': [{'item_id': item.item_id, 'provider_revision': revisions[item.item_id],
                               'allowed_paths': list(item.allowed_paths), 'max_attempts': item.max_attempts,
                               'attempts_used': 0, 'action': 'new', 'why': 'Fixture coordinator order'} for item in self.items]}}

    def test_finish_accepts_archived_accepted_items(self):
        graph = object.__new__(CampaignGraph)
        graph.project = SimpleNamespace(
            authority={},
            observe_mode=lambda: {
                'epoch': None,
                'snapshot': {'items': [{'item_id': 'a', 'stored_state': 'Accepted'}]},
            },
        )

        result = graph._execute({
            'step': 2,
            'items': [{'item_id': 'a'}],
            'decision': {'action': 'finish', 'item_ids': [], 'reason': 'All work is terminal'},
        })

        self.assertEqual(result, {'step': 3, 'verdict': 'complete'})

    def test_agent_decides_parallel_solo_serial_recovery_and_parallel_restoration(self):
        decisions = [
            ('dispatch', ['a', 'b']), ('enter_solo', ['a', 'b']),
            ('recover', ['a']), ('recover', ['b']), ('exit_solo', []), ('finish', []),
        ]
        bridge, claims = self.bridge, self.claims
        class AgentWorker(graph_fixtures.FakeWorker):
            def __init__(self, ledger):
                super().__init__(ledger)
                self.decisions = []
                self.first_codes = set()
                self.modes = []
                self.barrier = threading.Barrier(2)
            def execute(self, request, *, before_go=None):
                if request.role == 'coordinator':
                    def action():
                        if before_go:
                            before_go()
                        index = len(self.decisions)
                        choice, items = decisions[index]
                        self.decisions.append(choice)
                        self.modes.append(bridge.observe_mode()['mode'])
                        return {'result': {'action': choice, 'item_ids': items, 'reason': 'Scripted Coordinator decision'}, 'session_id': request.op_id}
                    return self.ledger.perform(request.op_id, {'prompt': request.prompt}, action)
                item_id = 'b' if '/b/' in request.op_id else 'a'
                if request.role == 'code' and item_id not in self.first_codes:
                    def blocked():
                        if before_go:
                            before_go()
                        self.first_codes.add(item_id)
                        self.barrier.wait(timeout=10)
                        return {'result': {'status': 'BLOCKED', 'summary': 'Fixture asks for bounded recovery'}, 'session_id': request.op_id}
                    return self.ledger.perform(request.op_id, {'prompt': request.prompt}, blocked)
                return super().execute(request, before_go=before_go)
        worker = AgentWorker(self.ledger)
        graph = CampaignGraph(self.config, self.ledger, worker, self.bridge,
                              scheduling_observer=self.scheduling_observer, integration_test_callback=self.bridge.workspaces.test)
        result = graph.run('campaign', self.items)
        self.assertEqual(result['verdict'], 'complete', result.get('interrupts'))
        self.assertEqual(worker.decisions, [d[0] for d in decisions])
        self.assertEqual(worker.modes, ['MULTITASK', 'MULTITASK', 'SOLO', 'SOLO', 'SOLO', 'MULTITASK'])
        self.assertEqual(claims.resets, 1)
        self.assertFalse(claims.active)
        self.assertEqual(self.bridge.observe_mode()['capacity'], 2)
        for item in self.items:
            path = self.config.source_repo / item.provider_path
            self.assertIn('Status: Awaiting acceptance', path.read_text())
            self.assertNotIn('## Delivery Action Receipt', path.read_text())
            self.assertIn('## Delivery Acceptance', path.read_text())
        self.assertEqual(graph.run('campaign', self.items), result)
        self.assertEqual(len(worker.decisions), 6)

    def test_user_authorized_exit_dispatches_two_overlapping_workers(self):
        self.repo = self.config.source_repo
        historical_path = 'backlog/feature-backlog/historical-blocker.md'
        historical = self.repo / historical_path
        historical.write_text('# Historical\nStatus: Ready\nOwner: Unowned\nType: Feature\n'
                              'Provider: file\nWork Item ID: historical-blocker\n'
                              'Completion: main-branch\n')
        git(self.repo, 'add', historical_path)
        git(self.repo, 'commit', '-m', 'Add historical blocker fixture')
        self.item = replace(self.items[0], item_id='historical-blocker',
                            provider_path=historical_path)
        completed = project_fixtures.ProjectTests.completed_delivery_attempt
        attempts = [
            completed(self, 1, 'delivered-one', '2026-09-26T00:00:00Z', '2026-09-26T00:10:00Z'),
            completed(self, 2, 'delivered-two', '2026-09-26T00:11:00Z', '2026-09-26T00:20:00Z'),
            completed(self, 3, 'delivered-three', '2026-09-26T00:21:00Z', '2026-09-26T00:30:00Z'),
        ]
        project_fixtures.ProjectTests.configure_conditional_exit(self, attempts)
        bridge = ProjectBridge(self.config, self.ledger, self.claims, self.authority)
        decisions = [('exit_solo', []), ('dispatch', ['a', 'b']), ('finish', [])]
        class ConditionalExitWorker(graph_fixtures.FakeWorker):
            def __init__(self, ledger):
                super().__init__(ledger)
                self.decisions = 0
                self.barrier = threading.Barrier(2)
            def execute(self, request, *, before_go=None):
                if request.role == 'coordinator':
                    def choose():
                        if before_go:
                            before_go()
                        action, item_ids = decisions[self.decisions]
                        self.decisions += 1
                        return {'result': {'action': action, 'item_ids': item_ids,
                                           'reason': 'Scripted conditional-exit fixture'},
                                'session_id': request.op_id}
                    return self.ledger.perform(request.op_id, {'prompt': request.prompt}, choose)
                if request.role == 'code':
                    def code_action():
                        if before_go:
                            before_go()
                        with self.lock:
                            self.calls.append(request)
                            self.active += 1
                            self.peak = max(self.peak, self.active)
                        try:
                            measured_code_rendezvous(self.barrier)
                            name = 'b.py' if '/b/' in request.op_id else 'a.py'
                            (request.workspace / name).write_text('VALUE = 1\n')
                            return {'result': {'status': 'COMPLETE', 'summary': 'done'},
                                    'op_id': request.op_id, 'session_id': request.op_id,
                                    'started_unix': 0, 'finished_unix': 1, 'events_path': 'fixture'}
                        finally:
                            with self.lock:
                                self.active -= 1
                    return self.ledger.perform(request.op_id,
                                               {'role': request.role, 'prompt': request.prompt},
                                               code_action)
                return super().execute(request, before_go=before_go)

        worker = ConditionalExitWorker(self.ledger)
        result = CampaignGraph(self.config, self.ledger, worker, bridge,
                               scheduling_observer=self.scheduling_observer, integration_test_callback=bridge.workspaces.test).run('conditional', self.items)
        self.assertEqual(result['verdict'], 'complete', result.get('interrupts'))
        self.assertEqual(worker.peak, 2)
        self.assertEqual(bridge.observe_mode()['mode'], 'MULTITASK')
        self.assertIsNone(bridge.observe_mode()['trigger'])
        exit_event = next(record for record in bridge.observe_mode()['snapshot']['items']
                          if record['item_id'] == 'delivered-three')['recovery_events'][-1]
        self.assertEqual(exit_event['checks'][0]['returncode'], 0)
        self.assertEqual(exit_event['checks'][0]['commit'], exit_event['final_main_commit'])

    def test_measured_code_rendezvous_rejects_serial_dispatch(self):
        with self.assertRaises(threading.BrokenBarrierError):
            measured_code_rendezvous(threading.Barrier(2), timeout=0.05)

    def test_unsafe_agent_selection_is_rejected_before_any_coding_worker(self):
        class UnsafeAgent(graph_fixtures.FakeWorker):
            def execute(self, request, *, before_go=None):
                if before_go:
                    before_go()
                if request.role != 'coordinator':
                    raise AssertionError('Unsafe decision launched a coder')
                return self.ledger.perform(request.op_id, {'prompt': request.prompt}, lambda: {
                    'result': {'action': 'dispatch', 'item_ids': ['outside-authority'], 'reason': 'Unsafe scripted decision'}, 'session_id': request.op_id})
        result = CampaignGraph(self.config, self.ledger, UnsafeAgent(self.ledger), self.bridge, scheduling_observer=self.scheduling_observer).run('unsafe', self.items)
        self.assertEqual(result['verdict'], 'interrupted')
        self.assertIn('differs', result['error'])
        self.assertTrue(all('Status: Ready' in (self.config.source_repo / i.provider_path).read_text() for i in self.items))

    def test_legacy_task_wait_is_claim_free_and_preserves_identity(self):
        item = self.items[0]
        path = self.config.source_repo / item.provider_path
        task_id = '019ffcd2-8892-7522-95fd-4811067fd5c4'
        path.write_text(path.read_text().replace('Status: Ready', 'Status: Starting') +
                        '\nCrisis Epoch: blocked-crisis-20260813T223935Z\nCanonical Codex Task: ' + task_id + '\n')
        git(self.config.source_repo, 'add', '.')
        git(self.config.source_repo, 'commit', '-m', 'Preserved legacy execution')
        def forbidden(*args, **kwargs):
            raise AssertionError('Claim operation during legacy crisis')
        for name in ('status', 'acquire', 'release', 'heartbeat', 'reset'):
            setattr(self.claims, name, forbidden)
        class LegacyAgent(graph_fixtures.FakeWorker):
            def execute(self, request, *, before_go=None):
                if before_go:
                    before_go()
                self.calls.append(request)
                return self.ledger.perform(request.op_id, {'prompt': request.prompt}, lambda: {
                    'result': {'action': 'resume_existing', 'item_ids': [item.item_id], 'reason': 'Resume exact canonical task ' + task_id}, 'session_id': request.op_id})
        worker = LegacyAgent(self.ledger)
        result = CampaignGraph(self.config, self.ledger, worker, self.bridge).run('legacy', self.items)
        self.assertEqual(result['verdict'], 'interrupted')
        self.assertEqual(task_id, result['interrupts'][0]['task_id'])
        self.assertFalse(result['interrupts'][0]['replacement_allowed'])
        self.assertEqual([c.role for c in worker.calls], ['coordinator'])
        self.assertIn('Status: Starting', path.read_text())

    def test_campaign_resumes_same_item_approval_without_duplicate_coding(self):
        self.config = replace(self.config, require_approval=True)
        self.items = self.items[:1]
        self.authority['items'] = self.authority['items'][:1]
        bridge = ProjectBridge(self.config, self.ledger, self.claims, self.authority)
        class ApprovalAgent(graph_fixtures.FakeWorker):
            decisions = 0
            def execute(self, request, *, before_go=None):
                if request.role != 'coordinator':
                    return super().execute(request, before_go=before_go)
                def action():
                    if before_go:
                        before_go()
                    self.decisions += 1
                    return {'result': {'action': 'dispatch' if self.decisions == 1 else 'finish',
                                       'item_ids': ['a'] if self.decisions == 1 else [], 'reason': 'Scripted approval flow'},
                            'session_id': request.op_id}
                return self.ledger.perform(request.op_id, {'prompt': request.prompt}, action)
        worker = ApprovalAgent(self.ledger)
        graph = CampaignGraph(self.config, self.ledger, worker, bridge,
                              scheduling_observer=self.scheduling_observer, integration_test_callback=bridge.workspaces.test)
        result = graph.run('approval', self.items)
        self.assertEqual(result['verdict'], 'interrupted')
        self.assertEqual(result['pending']['kind'], 'item-interrupt')
        resumed = graph.resume('approval', {'item_answers': {'a': {'approve': True}}})
        self.assertEqual(resumed['verdict'], 'complete', resumed.get('interrupts'))
        self.assertEqual([r.role for r in worker.calls], ['code', 'review'])
        self.assertFalse(self.claims.active)

    def test_provider_prompt_keeps_minor_policy_and_exposes_feedback_for_approval(self):
        self.config = replace(self.config, require_approval=True)
        self.items = [replace(self.items[0], prompt='Request-time prompt that the provider must replace')]
        self.authority['items'] = self.authority['items'][:1]
        bridge = ProjectBridge(self.config, self.ledger, self.claims, self.authority)
        review_result = {
            'verdict': 'ACCEPT',
            'feedback': (
                'Minor findings:\n'
                '- Location: a.py:1; Evidence: VALUE is unnamed; '
                'Expected improvement: use a domain-specific name'
            ),
        }

        class MinorFindingAgent(graph_fixtures.FakeWorker):
            def __init__(self, ledger):
                super().__init__(ledger, review_result=review_result)
                self.decisions = 0

            def execute(self, request, *, before_go=None):
                if request.role != 'coordinator':
                    return super().execute(request, before_go=before_go)

                def action():
                    if before_go:
                        before_go()
                    self.decisions += 1
                    return {
                        'result': {
                            'action': 'dispatch' if self.decisions == 1 else 'finish',
                            'item_ids': ['a'] if self.decisions == 1 else [],
                            'reason': 'Scripted minor-finding approval flow',
                        },
                        'session_id': request.op_id,
                    }

                return self.ledger.perform(request.op_id, {'prompt': request.prompt}, action)

        worker = MinorFindingAgent(self.ledger)
        graph = CampaignGraph(self.config, self.ledger, worker, bridge,
                              scheduling_observer=self.scheduling_observer, integration_test_callback=bridge.workspaces.test)

        interrupted = graph.run('minor-policy', self.items)

        self.assertEqual(interrupted['verdict'], 'interrupted')
        pending_item = interrupted['pending']['items'][0]
        self.assertEqual(pending_item['review_result'], review_result)
        self.assertEqual(pending_item['feedback'], review_result['feedback'])
        review_prompt = next(call.prompt for call in worker.calls if call.role == 'review')
        self.assertIn('# Example', review_prompt)
        self.assertNotIn('Request-time prompt that the provider must replace', review_prompt)
        self.assertIn('Minor findings alone must not cause CORRECT', review_prompt)

        resumed = graph.resume('minor-policy', {'item_answers': {'a': {'approve': True}}})

        self.assertEqual(resumed['verdict'], 'complete', resumed.get('interrupts'))
        self.assertEqual([call.role for call in worker.calls], ['code', 'review'])
        self.assertEqual(worker.decisions, 2)
