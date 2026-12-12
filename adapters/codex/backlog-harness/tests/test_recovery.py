"""Recovery decisions use provider evidence; crisis execution never calls claims."""
from datetime import datetime, timezone
from dataclasses import replace
from pathlib import Path
import unittest

from codex_backlog.recovery import RecoveryPolicy
from codex_backlog.provider import inventory
from codex_backlog.workspace import git
import test_project as fixtures

REVIEW, CHECK = fixtures.REVIEW, fixtures.CHECK


class PolicyTests(unittest.TestCase):
    def test_thresholds_and_unknown_time(self):
        item = {'item_id': 'a', 'active': True, 'effective_state': 'Ready'}
        self.assertIsNone(RecoveryPolicy.trigger({'items': [item]}))
        self.assertIn('all-active-blocked', RecoveryPolicy.trigger({'items': [{**item, 'effective_state': 'Blocked'}]})['criteria'])
        snapshot = {'items': [item], 'last_verified_progress_at': '2026-01-01T00:00:00Z'}
        self.assertIn('sixty-minutes-no-verified-progress', RecoveryPolicy.trigger(snapshot, datetime(2026, 1, 1, 1, tzinfo=timezone.utc))['criteria'])

    def test_exit_rejects_unknown_checks_and_accepts_each_successful_terminal_state(self):
        for state in ('Completed', 'Accepted'):
            snapshot = {'items': [{'item_id': 'a', 'active': False, 'stored_state': state}]}
            for checks in ([], [{}], [{'returncode': 1}]):
                with self.assertRaises(ValueError):
                    RecoveryPolicy.validate_exit(snapshot, {'members': ['a']}, checks)
            RecoveryPolicy.validate_exit(
                snapshot, {'members': ['a']},
                [{'returncode': 1, 'disposition': 'Unrelated defect recorded'}],
            )

    def test_exact_acknowledgment_suppresses_only_unchanged_historical_blocker(self):
        blocked = {'item_id': 'a', 'path': 'backlog/feature-backlog/a.md',
                   'revision': 'old-revision', 'active': True,
                   'stored_state': 'Blocked', 'effective_state': 'Blocked',
                   'preventing_cause': 'historical', 'canonical_task_ids': ['task-a']}
        acknowledgment = {key: blocked[key] for key in (
            'item_id', 'path', 'revision', 'stored_state', 'effective_state',
            'preventing_cause', 'canonical_task_ids')}
        self.assertIsNone(RecoveryPolicy.trigger(
            {'items': [blocked]}, acknowledgments=[acknowledgment]))
        changed = {**blocked, 'revision': 'new-revision'}
        self.assertEqual(
            RecoveryPolicy.trigger(
                {'items': [changed]}, acknowledgments=[acknowledgment])['criteria'],
            ['all-active-blocked'],
        )
        ready = {'item_id': 'ready', 'path': 'backlog/feature-backlog/ready.md',
                 'revision': 'ready-revision', 'active': True,
                 'stored_state': 'Ready', 'effective_state': 'Ready',
                 'preventing_cause': None, 'canonical_task_ids': []}
        new_blocker = {**changed, 'item_id': 'new-blocker', 'path': 'backlog/feature-backlog/new.md'}
        self.assertIsNone(RecoveryPolicy.trigger(
            {'items': [blocked, ready, new_blocker]}, acknowledgments=[acknowledgment]))

    def test_conditional_exit_requires_exact_acknowledgments_and_no_mutator(self):
        blocked = {'item_id': 'a', 'path': 'backlog/feature-backlog/a.md',
                   'revision': 'revision-a', 'active': True,
                   'stored_state': 'Blocked', 'effective_state': 'Blocked',
                   'preventing_cause': 'historical', 'canonical_task_ids': []}
        acknowledgment = {key: blocked[key] for key in (
            'item_id', 'path', 'revision', 'stored_state', 'effective_state',
            'preventing_cause', 'canonical_task_ids')}
        with self.assertRaisesRegex(ValueError, 'checks require conclusive'):
            RecoveryPolicy.validate_exit(
                {'items': [blocked]}, {'members': ['a']}, [],
                conditional={'acknowledged_records': [acknowledgment]},
            )
        RecoveryPolicy.validate_exit(
            {'items': [blocked]}, {'members': ['a']}, [{'returncode': 0}],
            conditional={'acknowledged_records': [acknowledgment]},
        )
        with self.assertRaisesRegex(ValueError, 'exactly cover'):
            RecoveryPolicy.validate_exit(
                {'items': [{**blocked, 'revision': 'changed'}]},
                {'members': ['a']}, [{'returncode': 0}],
                conditional={'acknowledged_records': [acknowledgment]},
            )
        with self.assertRaisesRegex(ValueError, 'mutators'):
            RecoveryPolicy.validate_exit(
                {'items': [blocked, {'item_id': 'running', 'active': True,
                                     'stored_state': 'Running', 'effective_state': 'Running'}]},
                {'members': ['a']}, [{'returncode': 0}],
                conditional={'acknowledged_records': [acknowledgment]},
            )


class RecoveryTests(unittest.TestCase):
    setUp = fixtures.ProjectTests.setUp
    candidate = fixtures.ProjectTests.candidate
    completed_delivery_attempt = fixtures.ProjectTests.completed_delivery_attempt
    configure_conditional_exit = fixtures.ProjectTests.configure_conditional_exit
    conditional_checks = fixtures.ProjectTests.conditional_checks
    # Reuse the disposable Git fixture without rerunning inherited test cases.
    def automatic(self):
        self.authority['automatic_recovery'] = True
        self.bridge.validate_run('first', [self.item])
        self.bridge.begin('first', self.item)
        self.bridge.stopped('first', self.item, 'Focused test failed')
        trigger = self.bridge.observe_mode()['trigger']
        return self.bridge.declare_crisis('campaign', trigger, [self.item], {'preserved': True, 'no_active_mutators': True})

    def test_crisis_roundtrip_claim_free_and_stable_identity(self):
        observed = self.automatic()
        self.assertEqual(self.claims.resets, 1)
        self.assertEqual(observed['mode'], 'SOLO')
        self.bridge.declare_crisis('campaign', observed['trigger'], [self.item], {})
        self.assertEqual(self.claims.resets, 1)
        def forbidden(*args, **kwargs):
            self.fail('Claim helper called during active recovery')
        for operation in ('status', 'acquire', 'release', 'heartbeat', 'reset'):
            setattr(self.claims, operation, forbidden)
        item = self.bridge.begin_recovery('recovery', self.item)
        self.bridge.validate_run('second', [item])
        self.bridge.begin('second', item)
        with self.bridge.model_scope('second'):
            self.bridge.guard_coordinator('second')
            self.bridge.guard_worker('second', item)
        path, sha = self.candidate()
        result = self.bridge.deliver('second', item, path, sha, self.base, lambda *_: {'returncode': 0}, review_receipt=REVIEW, test_receipt=CHECK)
        self.assertEqual(result['verdict'], 'complete')
        record = inventory(self.repo)['items'][0]
        self.assertEqual({e['execution_id'] for e in record['execution_events']}, {'first/test-item'})
        observed = self.bridge.exit_crisis('campaign', [{'returncode': 0, 'item_id': self.item.item_id, 'argv': ['check'], 'commit': git(self.repo, 'rev-parse', 'HEAD').stdout.strip()}])
        self.assertEqual(observed['mode'], 'MULTITASK')
        self.assertIsNone(observed['epoch'])

    def test_legacy_crisis_retains_task_and_never_claims(self):
        self.authority['automatic_recovery'] = True
        path = self.repo / self.item.provider_path
        task = '019ffcd2-8892-7522-95fd-4811067fd5c4'
        path.write_text(path.read_text() + '\nblocked-crisis-20260926T000000Z\nCanonical Codex Task: ' + task + '\n')
        observed = self.bridge.observe_mode()
        self.assertEqual(observed['recovery']['canonical_task_ids'], [task])
        with self.bridge.model_scope('coordinator'):
            self.bridge.guard_coordinator('coordinator')
        self.assertEqual(self.claims.status_calls, 0)
        self.assertFalse(self.claims.active)
        with self.assertRaises(ValueError):
            self.bridge.begin_recovery('recovery', self.item)

    def test_reset_requires_joined_model_scope(self):
        self.authority['automatic_recovery'] = True
        self.bridge.validate_run('first', [self.item])
        self.bridge.begin('first', self.item)
        self.bridge.stopped('first', self.item)
        with self.bridge.model_scope('campaign'):
            with self.assertRaisesRegex(ValueError, 'joined model scope'):
                self.bridge.declare_crisis('campaign', self.bridge.observe_mode()['trigger'], [self.item], {'preserved': True, 'no_active_mutators': True})
        self.assertEqual(self.claims.resets, 0)



    def test_ambiguous_reset_is_never_retried_after_restart(self):
        self.authority['automatic_recovery'] = True
        self.bridge.validate_run('first', [self.item])
        self.bridge.begin('first', self.item)
        self.bridge.stopped('first', self.item)
        calls = []
        def uncertain_reset():
            calls.append('reset')
            raise OSError('Connection lost after reset may have occurred')
        self.claims.reset = uncertain_reset
        trigger = self.bridge.observe_mode()['trigger']
        with self.assertRaises(OSError):
            self.bridge.declare_crisis('campaign', trigger, [self.item], {'preserved': True, 'no_active_mutators': True})
        from codex_backlog.effects import EffectLedger, UncertainEffect
        from codex_backlog.project import ProjectBridge
        restarted = ProjectBridge(self.config, EffectLedger(self.ledger.path), self.claims, self.authority)
        with self.assertRaises(UncertainEffect):
            restarted.declare_crisis('campaign', trigger, [self.item], {'preserved': True, 'no_active_mutators': True})
        self.assertEqual(calls, ['reset'])
        self.assertEqual(restarted.observe_mode()['recovery']['phase'], 'declared')

    def test_claim_observation_after_crisis_entry_never_calls_helper(self):
        self.automatic()
        calls = self.claims.status_calls
        with self.assertRaisesRegex(ValueError, 'prohibited'):
            self.bridge._live_claim({'claim_id': 'retired'})
        self.assertEqual(self.claims.status_calls, calls)

    def test_completed_reset_restart_records_active_without_second_reset(self):
        self.authority['automatic_recovery'] = True
        self.bridge.validate_run('first', [self.item])
        self.bridge.begin('first', self.item)
        self.bridge.stopped('first', self.item)
        original = self.bridge._recovery_event
        def interrupted_after_reset(run_id, anchor, event):
            if event['phase'] == 'active':
                raise RuntimeError('Controller stopped before active event intent')
            return original(run_id, anchor, event)
        self.bridge._recovery_event = interrupted_after_reset
        trigger = self.bridge.observe_mode()['trigger']
        with self.assertRaises(RuntimeError):
            self.bridge.declare_crisis('campaign', trigger, [self.item], {'preserved': True, 'no_active_mutators': True})
        from codex_backlog.effects import EffectLedger
        from codex_backlog.project import ProjectBridge
        restarted = ProjectBridge(self.config, EffectLedger(self.ledger.path), self.claims, self.authority)
        observed = restarted.declare_crisis('campaign', trigger, [self.item], {})
        self.assertEqual(observed['recovery']['phase'], 'active')
        self.assertEqual(self.claims.resets, 1)

    def test_stagnation_accepts_coordinator_selected_ready_members(self):
        from unittest.mock import patch
        self.authority['automatic_recovery'] = True
        original = self.bridge.observe_mode
        def observed():
            value = original()
            value['trigger'] = {'criteria': ['sixty-minutes-no-verified-progress'], 'blocked_items': [], 'active_count': 1}
            return value
        with patch.object(self.bridge, 'observe_mode', observed):
            result = self.bridge.declare_crisis('campaign', observed()['trigger'], [self.item], {'preserved': True, 'no_active_mutators': True})
        self.assertEqual(result['recovery']['members'], [self.item.item_id])
        self.assertEqual(self.claims.resets, 1)

    def test_effective_holding_excluded_without_inventing_stored_blocked(self):
        facts = {'items': [
            {'item_id': 'waiting', 'active': True, 'stored_state': 'Ready', 'effective_state': 'Holding'},
            {'item_id': 'blocked', 'active': True, 'stored_state': 'Blocked', 'effective_state': 'Blocked'}]}
        self.assertEqual(RecoveryPolicy.trigger(facts)['criteria'], ['all-active-blocked'])

    def test_bound_legacy_adoption_keeps_epoch_and_never_resets(self):
        import hashlib
        import json
        self.authority['automatic_recovery'] = True
        path = self.repo / self.item.provider_path
        epoch = 'blocked-crisis-20260926T000000Z'
        reset_event = 'documented-original-reset'
        path.write_text(path.read_text() + f'\nCrisis Epoch: {epoch}\nOriginal reset event: {reset_event}\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-m', 'Legacy provider evidence')
        self.authority['legacy_recovery'] = {
            'epoch': epoch, 'members': [self.item.item_id], 'reset_event': reset_event,
            'sources': [{'path': self.item.provider_path, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]}
        def forbidden(*args, **kwargs):
            self.fail('Adoption must not call any claim helper operation')
        for name in ('status', 'acquire', 'release', 'heartbeat', 'reset'):
            setattr(self.claims, name, forbidden)
        observed = self.bridge.declare_crisis('adopt', {}, [], {})
        self.assertEqual(observed['epoch'], epoch)
        self.assertEqual(observed['recovery']['phase'], 'active')
        self.assertTrue(observed['recovery']['reset_receipt']['imported'])
        # Subsequent facts come from the provider's structured evidence, even
        # though adopting it necessarily changed the original input digest.
        self.assertEqual(self.bridge.observe_mode()['recovery']['members'], [self.item.item_id])

    def test_user_authorized_exit_persists_exact_historical_acknowledgments(self):
        import hashlib
        import json
        evidence_dir = Path(self.temp.name) / 'evidence'
        evidence_dir.mkdir(exist_ok=True)
        failure = evidence_dir / 'prior-conclusive-failure.json'
        failure.write_text(json.dumps({'outcome': 'failed', 'reason': 'fixture failure'}))
        attempts = [
            {'sequence': 1, 'attempt_id': 'prior-failure', 'item_id': 'failed-item',
             'started_at': '2026-09-26T00:00:00Z', 'ended_at': '2026-09-26T00:05:00Z',
             'outcome': 'conclusive_non_delivery', 'disposition': 'critical defect remained unresolved',
             'failure_evidence': [{'path': str(failure),
                                   'sha256': hashlib.sha256(failure.read_bytes()).hexdigest()}],
             'corrections': []},
            self.completed_delivery_attempt(2, 'delivered-one', '2026-09-26T00:06:00Z', '2026-09-26T00:10:00Z'),
            self.completed_delivery_attempt(3, 'delivered-two', '2026-09-26T00:11:00Z', '2026-09-26T00:20:00Z'),
            self.completed_delivery_attempt(4, 'delivered-three', '2026-09-26T00:21:00Z', '2026-09-26T00:30:00Z'),
        ]
        _, blocked = self.configure_conditional_exit(attempts)
        def forbidden(*args, **kwargs):
            self.fail('Conditional exit must not call claims during the active crisis')
        for name in ('status', 'acquire', 'release', 'heartbeat', 'reset'):
            setattr(self.claims, name, forbidden)

        head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        checks = [{**spec, 'commit': head, 'returncode': 0,
                   'argv': [str(self.config.python_executable) if arg == '{python}' else arg
                            for arg in spec['argv']]}
                  for spec in self.conditional_checks(attempts)]
        observed = self.bridge.exit_crisis('conditional-campaign', checks)
        self.assertEqual(observed['mode'], 'MULTITASK')
        self.assertIsNone(observed['trigger'])
        completed = next(record for record in observed['snapshot']['items']
                         if record['item_id'] == 'delivered-three')
        self.assertEqual(completed['recovery_events'][-1]['phase'], 'exited')
        self.assertEqual(completed['recovery_events'][-1]['conditional_exit']['method'],
                         'user-authorized-three-consecutive-deliveries')

        from codex_backlog.effects import EffectLedger
        from codex_backlog.project import ProjectBridge
        restarted = ProjectBridge(self.config, EffectLedger(Path(self.temp.name) / 'restart.sqlite'),
                                  self.claims, self.authority)
        self.assertIsNone(restarted.observe_mode()['trigger'])
        blocked_path = self.repo / blocked['path']
        blocked_path.write_text(blocked_path.read_text() + '\nChanged blocker evidence.\n')
        self.assertIn('all-active-blocked', restarted.observe_mode()['trigger']['criteria'])

    def test_historical_conditional_authority_does_not_block_later_normal_epoch(self):
        attempts = [
            self.completed_delivery_attempt(1, 'delivered-one', '2026-09-26T00:00:00Z',
                                            '2026-09-26T00:10:00Z'),
            self.completed_delivery_attempt(2, 'delivered-two', '2026-09-26T00:11:00Z',
                                            '2026-09-26T00:20:00Z'),
            self.completed_delivery_attempt(3, 'delivered-three', '2026-09-26T00:21:00Z',
                                            '2026-09-26T00:30:00Z'),
        ]
        old_epoch, blocked = self.configure_conditional_exit(attempts)
        head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        conditional_checks = [{**spec, 'commit': head, 'returncode': 0,
                               'argv': [str(self.config.python_executable)
                                        if arg == '{python}' else arg
                                        for arg in spec['argv']]}
                              for spec in self.conditional_checks(attempts)]
        self.bridge.exit_crisis('first-epoch', conditional_checks)

        blocked_path = self.repo / blocked['path']
        blocked_path.write_text(blocked_path.read_text() + '\nChanged blocker evidence.\n')
        git(self.repo, 'add', blocked['path'])
        git(self.repo, 'commit', '-m', 'Change acknowledged blocker')
        from codex_backlog.effects import EffectLedger
        from codex_backlog.project import ProjectBridge
        restarted = ProjectBridge(self.config, EffectLedger(Path(self.temp.name) / 'later.sqlite'),
                                  self.claims, self.authority)
        trigger = restarted.observe_mode()['trigger']
        restarted.declare_crisis(
            'later-epoch', trigger, [self.item],
            {'preserved': True, 'no_active_mutators': True})
        later = restarted.observe_mode()
        self.assertNotEqual(later['epoch'], old_epoch)
        self.assertIsNone(restarted._conditional_reference(later))

        blocked_path.write_text(blocked_path.read_text().replace('Status: Blocked',
                                                                 'Status: Completed', 1))
        git(self.repo, 'add', blocked['path'])
        git(self.repo, 'commit', '-m', 'Complete later crisis member')
        head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        result = restarted.exit_crisis('later-epoch', [{
            'item_id': self.item.item_id, 'commit': head,
            'argv': list(self.item.test_argv), 'returncode': 0,
        }])
        self.assertEqual(result['mode'], 'MULTITASK')
        self.assertEqual(result['recovery']['phase'], 'exited')
        self.assertNotIn('conditional_exit', result['recovery'])

    def test_conditional_exit_holds_external_provider_lock_through_revalidation(self):
        external = Path(self.temp.name) / 'external'
        external.mkdir()
        git(external, 'init', '-b', 'main')
        (external / 'PROJECT.yaml').write_text((self.repo / 'PROJECT.yaml').read_text())
        git(external, 'add', 'PROJECT.yaml')
        git(external, 'commit', '-m', 'external base')
        primary = self.repo
        self.repo = external
        first = self.completed_delivery_attempt(
            1, 'external-delivery', '2026-09-26T00:00:00Z', '2026-09-26T00:10:00Z')
        self.repo = primary
        attempts = [
            first,
            self.completed_delivery_attempt(2, 'local-delivery-one', '2026-09-26T00:11:00Z', '2026-09-26T00:20:00Z'),
            self.completed_delivery_attempt(3, 'local-delivery-two', '2026-09-26T00:21:00Z', '2026-09-26T00:30:00Z'),
        ]
        self.configure_conditional_exit(attempts)
        observed_external_lock = []
        original = self.bridge._external_repository
        from codex_backlog.workspace import exclusive_lock
        def verify_lock(attempt):
            if Path(attempt.get('repository', '')).resolve() == external.resolve():
                with self.assertRaises(BlockingIOError):
                    with exclusive_lock(external / '.git' / 'backlog-harness-provider.lock', blocking=False):
                        pass
                observed_external_lock.append(True)
            return original(attempt)
        self.bridge._external_repository = verify_lock
        head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        checks = [{**spec, 'commit': head, 'returncode': 0,
                   'argv': [str(self.config.python_executable) if arg == '{python}' else arg
                            for arg in spec['argv']]}
                  for spec in self.conditional_checks(attempts)]
        self.assertEqual(self.bridge.exit_crisis('external-lock-campaign', checks)['mode'], 'MULTITASK')
        self.assertEqual(observed_external_lock, [True])
