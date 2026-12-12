"""Real disposable Git exercises; claim transport is explicitly a test double."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
import time
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from codex_backlog.contracts import HarnessConfig, ItemRequest
from codex_backlog.effects import EffectLedger, UncertainEffect
from codex_backlog.project import ClaimDenied, ProjectBridge
from codex_backlog.graph import BacklogGraph
from codex_backlog.provider import inventory, revision
from codex_backlog.workspace import Workspaces, git


class FakeClaims:
    """No live helper calls: enforce exact-ID exclusion in disposable tests."""
    def __init__(self):
        self.active = {}
        self.unknown = False
        self.heartbeats = 0
        self.releases = []
        self.status_calls = 0
        self.resets = 0

    def acquire(self, **fields):
        if self.unknown:
            return {'schema_version': 2, 'outcome': 'UNKNOWN'}
        if fields.get('work_item_id'):
            assert not any(c.get('work_item_id') == fields['work_item_id'] for c in self.active.values())
        fields = {**fields, 'incarnation_id': fields['claim_id'] + '-incarnation'}
        if fields.get('resources'):
            fields['deadline'] = {'hard_stop_at': (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat()}
        self.active[fields['claim_id']] = fields
        return {'schema_version': 2, 'outcome': 'SHARED_CHECKOUT_ACQUIRED', 'claim': fields, 'registry': 'fake', 'target': 'fake'}

    def reset(self):
        self.resets += 1
        self.active.clear()
        return {'schema_version': 2, 'outcome': 'RESET'}

    def status(self):
        self.status_calls += 1
        return {'schema_version': 2, 'outcome': 'STATUS', 'registry': 'fake', 'claims': list(self.active.values())}

    def heartbeat(self, claim_id):
        assert claim_id in self.active
        self.heartbeats += 1
        return {'schema_version': 2, 'outcome': 'HEARTBEAT'}

    def release(self, claim_id, **fields):
        self.releases.append((claim_id, fields))
        self.active.pop(claim_id)
        return {'schema_version': 2, 'outcome': 'RELEASED'}


REVIEW = {'result': {'verdict': 'ACCEPT'}, 'session_id': 'independent-review'}
CHECK = {'returncode': 0}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo = root / 'primary'
        self.repo.mkdir()
        git(self.repo, 'init', '-b', 'main')
        (self.repo / 'PROJECT.yaml').write_text('resource_coordination:\n  selected: resource-claim\n  deadline_policy:\n    resource_classes:\n      live-model-evaluation:\n        maximum_duration_seconds: 14400\nagent_claim_transport:\n  selected: mcp\nworkflow_selection:\n  canonical_primary_branch: main\n  persistence:\n    default: file\n  commit:\n    default: main-branch\n')
        (self.repo / 'exit.json').write_text(json.dumps({'outcome': 'MULTITASK', 'decision_owner': 'Dev Backlog Coordinator', 'crisis_items_terminal': True}))
        (self.repo / 'value.txt').write_text('old\n')
        (self.repo / 'unrelated.txt').write_text('original\n')
        relative = 'backlog/feature-backlog/test-item.md'
        path = self.repo / relative
        path.parent.mkdir(parents=True)
        path.write_text('# Example\n\nWork Item ID: test-item\nStatus: Ready\nType: Feature\nProvider: file\nCompletion: main-branch\nOwner: Unowned\n\n## Requirements\n\nPreserve these exact bytes.\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-m', 'base')
        self.base = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        self.item = ItemRequest('test-item', 'Change value', ('value.txt',), ('check',), provider_path=relative, provider_revision=revision(relative, path.read_bytes()))
        self.config = HarnessConfig(self.repo, root / 'state', Path(sys.executable), '', Path(sys.executable), mode='project')
        self.ledger = EffectLedger(root / 'state/effects.sqlite')
        self.claims = FakeClaims()
        self.authority = {'approved': True, 'decision_owner': 'Dev Backlog Coordinator', 'primary_head': self.base,
                          'crisis_exit': {'path': 'exit.json', 'sha256': hashlib.sha256((self.repo / 'exit.json').read_bytes()).hexdigest()},
                          'items': [{'item_id': self.item.item_id, 'provider_path': relative, 'provider_revision': self.item.provider_revision, 'allowed_paths': ['value.txt'], 'test_argv': ['check']}]}
        self.bridge = ProjectBridge(self.config, self.ledger, self.claims, self.authority)

    def candidate(self):
        workspace = Workspaces(self.config).clone(self.repo, Path(self.temp.name) / 'candidate', self.base)
        (workspace / 'value.txt').write_text('new\n')
        git(workspace, 'add', 'value.txt')
        git(workspace, 'commit', '-m', 'candidate')
        return workspace, git(workspace, 'rev-parse', 'HEAD').stdout.strip()

    def completed_delivery_attempt(self, sequence, item_id, started_at, ended_at, *, unreviewed=False,
                                   split=False, detached_review=False, transient_unreviewed=False,
                                   merge_with_preserved_main=False):
        """Create compact immutable evidence for one verified disposable delivery."""
        reviewed_path = f'{item_id}.txt'
        delivery_base = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        if merge_with_preserved_main:
            git(self.repo, 'checkout', '-b', 'reviewed-candidate')
        if split:
            (self.repo / reviewed_path).write_text('intermediate\n')
            git(self.repo, 'add', reviewed_path)
            git(self.repo, 'commit', '-m', f'{item_id}: first delivery step')
        if transient_unreviewed:
            (self.repo / 'unrelated.txt').write_text('unreviewed transient change\n')
            git(self.repo, 'add', 'unrelated.txt')
            git(self.repo, 'commit', '-m', 'Unreviewed intervening change')
            (self.repo / 'unrelated.txt').write_text('original\n')
            git(self.repo, 'add', 'unrelated.txt')
        (self.repo / reviewed_path).write_text(item_id + '\n')
        paths = [reviewed_path]
        if unreviewed:
            unreviewed_path = f'{item_id}-unreviewed.txt'
            (self.repo / unreviewed_path).write_text('unreviewed\n')
            paths.append(unreviewed_path)
        git(self.repo, 'add', *paths)
        git(self.repo, 'commit', '-m', f'{item_id}: reviewed delivery')
        delivery_commit = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        candidate_commit = delivery_commit
        if merge_with_preserved_main:
            git(self.repo, 'checkout', 'main')
            (self.repo / 'unrelated.txt').write_text('preserved primary bookkeeping\n')
            git(self.repo, 'add', 'unrelated.txt')
            git(self.repo, 'commit', '-m', 'Independent primary bookkeeping')
            delivery_base = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
            git(self.repo, 'merge', '--no-ff', 'reviewed-candidate', '-m', 'Reviewed merge delivery')
            delivery_commit = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        if detached_review:
            # Same reviewed bytes on an independent branch, as with cherry-picks.
            tree = git(self.repo, 'rev-parse', f'{delivery_commit}^{{tree}}').stdout.strip()
            candidate_commit = git(self.repo, 'commit-tree', tree, '-p', delivery_base,
                                   '-m', 'Independent reviewed candidate').stdout.strip()
        provider_path = f'backlog/completed-backlog/features/{item_id}.md'
        provider = self.repo / provider_path
        provider.parent.mkdir(parents=True, exist_ok=True)
        provider.write_text(
            f'# {item_id}\n\nWork Item ID: {item_id}\nStatus: Completed\n'
            'Type: Feature\nProvider: file\nCompletion: main-branch\nOwner: Northstar\n')
        git(self.repo, 'add', provider_path)
        git(self.repo, 'commit', '-m', f'{item_id}: terminal provider')
        provider_commit = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        provider_revision = revision(provider_path, provider.read_bytes())
        repository = str(self.repo.resolve())
        evidence_dir = Path(self.temp.name) / 'evidence'
        evidence_dir.mkdir(exist_ok=True)
        raw = {
            'review_evidence': {
                'repository': repository, 'candidate_commit': candidate_commit,
                'verdict': 'ACCEPT', 'session_id': f'review-{item_id}',
                'reviewed_paths': [reviewed_path]},
            'verification_evidence': {
                'repository': repository, 'commit': delivery_commit, 'verdict': 'PASS',
                'commands': ['focused verification']},
            'delivery_evidence': {
                'repository': repository, 'candidate_commit': candidate_commit,
                'delivery_base_commit': delivery_base, 'delivery_commit': delivery_commit,
                'provider_commit': provider_commit, 'provider_path': provider_path,
                'provider_revision': provider_revision, 'terminal_state': 'Completed',
                'reviewed_paths': [reviewed_path]},
        }
        sources = {}
        for name, value in raw.items():
            raw_path = evidence_dir / f'{item_id}-{name}-raw.json'
            kind = {'review_evidence': 'independent_review',
                    'verification_evidence': 'verification',
                    'delivery_evidence': 'delivery'}[name]
            raw_path.write_text(json.dumps({
                'schema_version': 1, 'evidence_kind': kind, 'facts': value}))
            sources[name] = {'kind': 'file', 'path': str(raw_path),
                             'sha256': hashlib.sha256(raw_path.read_bytes()).hexdigest(),
                             'source_format': 'structured_evidence_v1'}
        bindings = {
            'review_evidence': {
                'schema_version': 1, 'evidence_kind': 'independent_review',
                'evidence_form': 'normalized_audit_binding', 'repository': repository,
                'candidate_commit': candidate_commit, 'verdict': 'ACCEPT',
                'session_id': f'review-{item_id}', 'reviewed_paths': [reviewed_path],
                'recorded_at': ended_at, 'sources': [sources['review_evidence']]},
            'verification_evidence': {
                'schema_version': 1, 'evidence_kind': 'verification',
                'evidence_form': 'normalized_audit_binding', 'repository': repository,
                'commit': delivery_commit, 'verdict': 'PASS', 'recorded_at': ended_at,
                'commands': ['focused verification'], 'sources': [sources['verification_evidence']]},
            'delivery_evidence': {
                'schema_version': 1, 'evidence_kind': 'delivery',
                'evidence_form': 'normalized_audit_binding', 'repository': repository,
                'candidate_commit': candidate_commit, 'delivery_base_commit': delivery_base,
                'delivery_commit': delivery_commit,
                'provider_commit': provider_commit, 'provider_path': provider_path,
                'provider_revision': provider_revision, 'terminal_state': 'Completed',
                'reviewed_paths': [reviewed_path], 'recorded_at': ended_at,
                'sources': [sources['delivery_evidence']]},
        }
        references = {}
        for name, binding in bindings.items():
            path = evidence_dir / f'{item_id}-{name}.json'
            path.write_text(json.dumps(binding))
            references[name] = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        return {
            'sequence': sequence, 'attempt_id': f'attempt-{item_id}', 'item_id': item_id,
            'started_at': started_at, 'ended_at': ended_at, 'outcome': 'verified_delivery',
            'repository': repository, 'primary_branch': 'main',
            'provider': {'path': provider_path, 'revision': provider_revision,
                         'state': 'Completed', 'commit': provider_commit},
            'candidate_commit': candidate_commit, 'delivery_base_commit': delivery_base,
            'delivery_commit': delivery_commit,
            'reviewed_paths': [reviewed_path], 'corrections': [], **references,
        }

    def test_conditional_delivery_accepts_exact_reviewed_cherry_pick_span(self):
        attempt = self.completed_delivery_attempt(
            1, 'split-delivery', '2026-09-26T00:00:00Z', '2026-09-26T00:10:00Z',
            split=True, detached_review=True)
        self.assertNotEqual(git(self.repo, 'merge-base', '--is-ancestor',
                                attempt['candidate_commit'], attempt['delivery_commit'],
                                check=False).returncode, 0)
        record = self.bridge._validate_delivery_attempt(attempt)
        self.assertEqual(record['stored_state'], 'Completed')

    def test_conditional_delivery_preserves_unrelated_main_changes_before_reviewed_merge(self):
        attempt = self.completed_delivery_attempt(
            1, 'merged-delivery', '2026-09-26T00:00:00Z', '2026-09-26T00:10:00Z',
            merge_with_preserved_main=True)
        self.assertEqual((self.repo / 'unrelated.txt').read_text(), 'preserved primary bookkeeping\n')
        self.assertNotEqual(attempt['candidate_commit'], attempt['delivery_commit'])
        record = self.bridge._validate_delivery_attempt(attempt)
        self.assertEqual(record['stored_state'], 'Completed')

    def test_conditional_delivery_rejects_unreviewed_intermediate_path_even_if_restored(self):
        attempt = self.completed_delivery_attempt(
            1, 'hidden-change', '2026-09-26T00:00:00Z', '2026-09-26T00:10:00Z',
            split=True, detached_review=True, transient_unreviewed=True)
        self.assertEqual(git(self.repo, 'diff', '--name-only',
                             attempt['delivery_base_commit'], attempt['delivery_commit']).stdout.splitlines(),
                         attempt['reviewed_paths'])
        with self.assertRaisesRegex(ValueError, 'complete delivered change'):
            self.bridge._validate_delivery_attempt(attempt)

    def test_conditional_delivery_rejects_invalid_span_or_changed_reviewed_bytes(self):
        attempt = self.completed_delivery_attempt(
            1, 'bound-span', '2026-09-26T00:00:00Z', '2026-09-26T00:10:00Z',
            split=True, detached_review=True)
        for bad_base in (attempt['candidate_commit'], attempt['delivery_commit']):
            with self.subTest(base=bad_base):
                with self.assertRaisesRegex(ValueError, 'strict ancestor'):
                    self.bridge._validate_delivery_attempt({**attempt, 'delivery_base_commit': bad_base})
        with self.assertRaisesRegex(ValueError, 'Delivered bytes differ'):
            self.bridge._validate_delivery_attempt({**attempt, 'candidate_commit': self.base})
        with self.assertRaisesRegex(ValueError, 'current primary history'):
            self.bridge._validate_delivery_attempt({**attempt, 'delivery_commit': attempt['candidate_commit']})
        with self.assertRaisesRegex(ValueError, 'requires one path'):
            self.bridge._validate_delivery_attempt({**attempt, 'review_evidence': {}})

    def test_conditional_evidence_rejects_unrelated_source_and_unreviewed_delivery_path(self):
        evidence_dir = Path(self.temp.name) / 'evidence'
        evidence_dir.mkdir(exist_ok=True)
        source = evidence_dir / 'unrelated.json'
        source.write_text('{"immutable": true}')
        binding = evidence_dir / 'review-binding.json'
        binding.write_text(json.dumps({
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'evidence_form': 'normalized_audit_binding', 'repository': str(self.repo.resolve()),
            'candidate_commit': self.base, 'verdict': 'ACCEPT', 'session_id': 'review-session',
            'reviewed_paths': ['value.txt'], 'recorded_at': '2026-09-26T00:00:00Z',
            'sources': [{'kind': 'file', 'path': str(source),
                         'sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                         'source_format': 'structured_evidence_v1'}]}))
        with self.assertRaisesRegex(ValueError, 'contract differs'):
            self.bridge._evidence_binding(
                {'path': str(binding), 'sha256': hashlib.sha256(binding.read_bytes()).hexdigest()},
                'independent_review')

        attempt = self.completed_delivery_attempt(
            1, 'unreviewed-delivery', '2026-09-26T00:00:00Z',
            '2026-09-26T00:10:00Z', unreviewed=True)
        with self.assertRaisesRegex(ValueError, 'complete delivered change'):
            self.bridge._validate_delivery_attempt(attempt)

    def test_conditional_evidence_requires_structural_field_correspondence(self):
        evidence_dir = Path(self.temp.name) / 'evidence'
        evidence_dir.mkdir(exist_ok=True)
        contradictory = evidence_dir / 'contradictory-review.json'
        contradictory.write_text(json.dumps({
            'session_id': 'wrong-session',
            'result': {'findings': [], 'rationale': 'Mentions ACCEPT elsewhere.',
                       'verdict': 'REJECT'},
        }))
        source = {'kind': 'file', 'path': str(contradictory),
                  'sha256': hashlib.sha256(contradictory.read_bytes()).hexdigest(),
                  'source_format': 'codex_review_receipt_v1'}
        with self.assertRaisesRegex(ValueError, 'not accepted'):
            self.bridge._evidence_source_facts(source, 'independent_review')

        accepted = evidence_dir / 'accepted-review.json'
        accepted.write_text(json.dumps({
            'session_id': 'receipt-session',
            'result': {'findings': [], 'rationale': 'Accepted.', 'verdict': 'GOOD'},
        }))
        session_binding_source = evidence_dir / 'wrong-session-source.json'
        session_binding_source.write_text(json.dumps({
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'facts': {
                'repository': str(self.repo.resolve()), 'candidate_commit': self.base,
                'verdict': 'ACCEPT', 'session_id': 'different-session',
                'reviewed_paths': ['value.txt'],
            },
        }))
        session_binding = evidence_dir / 'wrong-session-binding.json'
        session_binding.write_text(json.dumps({
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'evidence_form': 'normalized_audit_binding',
            'repository': str(self.repo.resolve()), 'candidate_commit': self.base,
            'verdict': 'ACCEPT', 'session_id': 'different-session',
            'reviewed_paths': ['value.txt'], 'recorded_at': '2026-09-26T00:00:00Z',
            'sources': [
                {'kind': 'file', 'path': str(accepted),
                 'sha256': hashlib.sha256(accepted.read_bytes()).hexdigest(),
                 'source_format': 'codex_review_receipt_v1'},
                {'kind': 'file', 'path': str(session_binding_source),
                 'sha256': hashlib.sha256(session_binding_source.read_bytes()).hexdigest(),
                 'source_format': 'structured_evidence_v1'},
            ],
        }))
        with self.assertRaisesRegex(ValueError, 'contradict'):
            self.bridge._evidence_binding(
                {'path': str(session_binding),
                 'sha256': hashlib.sha256(session_binding.read_bytes()).hexdigest()},
                'independent_review')

        facts = {
            'repository': '/wrong/repository', 'candidate_commit': '0' * 40,
            'verdict': 'ACCEPT', 'session_id': 'wrong-session',
            'reviewed_paths': ['value.txt'],
        }
        structured = evidence_dir / 'wrong-binding.json'
        structured.write_text(json.dumps({
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'facts': facts,
        }))
        binding = evidence_dir / 'review-binding.json'
        binding.write_text(json.dumps({
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'evidence_form': 'normalized_audit_binding',
            'repository': str(self.repo.resolve()), 'candidate_commit': self.base,
            'verdict': 'ACCEPT', 'session_id': 'expected-session',
            'reviewed_paths': ['value.txt'], 'recorded_at': '2026-09-26T00:00:00Z',
            'sources': [{'kind': 'file', 'path': str(structured),
                         'sha256': hashlib.sha256(structured.read_bytes()).hexdigest(),
                         'source_format': 'structured_evidence_v1'}],
        }))
        with self.assertRaisesRegex(ValueError, 'do not correspond'):
            self.bridge._evidence_binding(
                {'path': str(binding),
                 'sha256': hashlib.sha256(binding.read_bytes()).hexdigest()},
                'independent_review')

    def test_legacy_provider_and_codex_receipt_supply_only_named_review_fields(self):
        provider_path = self.repo / self.item.provider_path
        provider_path.write_text(provider_path.read_text().replace('Status: Ready',
                                                                    'Status: Completed') + f'''

## Completion Evidence

- Integration Commit And Delivered Main Ancestor: `{self.base}` on configured primary.
- Exact Delivered Paths: `value.txt`.
- Post-Integration Source Review: Fresh review returned `GOOD` for the exact path.
- Integrated Verification: Independent verification returned `PASS` for focused checks.
''')
        git(self.repo, 'add', self.item.provider_path)
        git(self.repo, 'commit', '-m', 'Record legacy completion evidence')
        provider_commit = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        evidence_dir = Path(self.temp.name) / 'evidence'
        evidence_dir.mkdir(exist_ok=True)
        receipt = evidence_dir / 'codex-review.json'
        receipt.write_text(json.dumps({
            'session_id': 'known-review-session',
            'result': {'findings': [], 'rationale': 'Exact review accepted.',
                       'verdict': 'GOOD'},
        }))
        normalized = evidence_dir / 'normalized-review-source.json'
        normalized.write_text(json.dumps({
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'facts': {
                'repository': str(self.repo.resolve()),
                'candidate_commit': self.base, 'verdict': 'ACCEPT',
                'session_id': 'known-review-session', 'reviewed_paths': ['value.txt'],
            },
        }))
        sources = [
            {'kind': 'git_blob', 'repository': str(self.repo.resolve()),
             'commit': provider_commit, 'path': self.item.provider_path,
             'sha256': hashlib.sha256(provider_path.read_bytes()).hexdigest(),
             'source_format': 'legacy_provider_completion_v1'},
            {'kind': 'file', 'path': str(receipt),
             'sha256': hashlib.sha256(receipt.read_bytes()).hexdigest(),
             'source_format': 'codex_review_receipt_v1'},
            {'kind': 'file', 'path': str(normalized),
             'sha256': hashlib.sha256(normalized.read_bytes()).hexdigest(),
             'source_format': 'structured_evidence_v1'},
        ]
        binding = evidence_dir / 'legacy-review-binding.json'
        binding_data = {
            'schema_version': 1, 'evidence_kind': 'independent_review',
            'evidence_form': 'normalized_audit_binding',
            'repository': str(self.repo.resolve()), 'candidate_commit': self.base,
            'verdict': 'ACCEPT', 'session_id': 'known-review-session',
            'reviewed_paths': ['value.txt'], 'recorded_at': '2026-09-26T00:00:00Z',
            'sources': sources[:-1],
        }
        binding.write_text(json.dumps(binding_data))
        with self.assertRaisesRegex(ValueError, 'structured session-to-candidate'):
            self.bridge._evidence_binding(
                {'path': str(binding),
                 'sha256': hashlib.sha256(binding.read_bytes()).hexdigest()},
                'independent_review')
        binding_data['sources'] = sources
        binding.write_text(json.dumps(binding_data))
        observed = self.bridge._evidence_binding(
            {'path': str(binding),
             'sha256': hashlib.sha256(binding.read_bytes()).hexdigest()},
            'independent_review')
        self.assertEqual(observed['session_id'], 'known-review-session')

    def conditional_checks(self, attempts):
        checks = []
        for attempt in attempts:
            if (attempt.get('outcome') == 'verified_delivery'
                    and Path(attempt['repository']).resolve() == self.repo.resolve()):
                item_id = attempt['item_id']
                checks.append({
                    'scope': f'delivery:{item_id}',
                    'argv': ['{python}', '-B', '-c',
                             f"from pathlib import Path; assert Path('{item_id}.txt').read_text() == '{item_id}\\n'"]})
        return checks

    def configure_conditional_exit(self, attempts):
        epoch = 'blocked-crisis-20260926T000000Z'
        path = self.repo / self.item.provider_path
        active = {'epoch': epoch, 'phase': 'active', 'members': [self.item.item_id],
                  'coordinator_task': 'campaign', 'decision_owner': 'Dev Backlog Coordinator',
                  'recorded_at': '2026-09-26T00:00:00Z'}
        data = path.read_text().replace('Status: Ready', 'Status: Blocked')
        path.write_text(data + '\n\n## LangGraph Recovery Evidence\n\n```json\n'
                        + json.dumps(active, sort_keys=True) + '\n```\n')
        git(self.repo, 'add', self.item.provider_path)
        git(self.repo, 'commit', '-m', 'Record active disposable crisis')
        record = next(record for record in inventory(self.repo)['items']
                      if record['item_id'] == self.item.item_id)
        report = {
            'schema_version': 1, 'epoch': epoch, 'items': [{
                'item_id': record['item_id'], 'provider_path': str(self.repo / record['path']),
                'provider_revision': record['revision'], 'lifecycle': record['stored_state'],
                'preventing_cause': record.get('preventing_cause'),
                'canonical_task_ids': record.get('canonical_task_ids', []),
            }]}
        evidence_dir = Path(self.temp.name) / 'evidence'
        report_path = evidence_dir / 'unresolved.json'
        report_path.write_text(json.dumps(report))
        reconciliation_source = {
            'schema_version': 1, 'evidence_kind': 'execution_reconciliation',
            'epoch': epoch, 'observed_at': '2026-09-26T00:30:00Z',
            'reconciled': [{
                'identity': 'disposable-historical-execution',
                'disposition': 'completed',
                'effects': [{'identity': 'fixture-effect', 'disposition': 'completed'}],
            }],
            'active_mutators': [], 'uncertain_mutators': [],
        }
        reconciliation_source_path = evidence_dir / 'execution-reconciliation-source.json'
        reconciliation_source_path.write_text(json.dumps(reconciliation_source))
        reconciliation = {
            'schema_version': 1, 'epoch': epoch, 'observed_at': '2026-09-26T00:30:00Z',
            'active_mutators': [], 'uncertain_mutators': [],
            'reconciled_identities': ['disposable-historical-execution'],
            'sources': [{'kind': 'file', 'path': str(reconciliation_source_path),
                         'sha256': hashlib.sha256(reconciliation_source_path.read_bytes()).hexdigest(),
                         'source_format': 'execution_reconciliation_v1'}],
        }
        reconciliation_path = evidence_dir / 'execution-reconciliation.json'
        reconciliation_path.write_text(json.dumps(reconciliation))
        checks = ProjectTests.conditional_checks(self, attempts)
        document = {
            'schema_version': 1, 'epoch': epoch,
            'user_authority': {'reference': 'test authorization', 'recorded_at': '2026-09-26T00:00:00Z'},
            'attempt_window': {'started_at': '2026-09-26T00:00:00Z',
                               'ended_at': attempts[-1]['ended_at'], 'complete': True,
                               'attempts': attempts},
            'unresolved_items_report': {'path': str(report_path),
                                        'sha256': hashlib.sha256(report_path.read_bytes()).hexdigest()},
            'execution_reconciliation': {
                'path': str(reconciliation_path),
                'sha256': hashlib.sha256(reconciliation_path.read_bytes()).hexdigest()},
            'current_primary_checks': checks,
            'required_combined_scopes': [],
        }
        document_path = evidence_dir / 'conditional-exit.json'
        document_path.write_text(json.dumps(document))
        self.authority['automatic_recovery'] = True
        self.authority['conditional_recovery_exit'] = {
            'epoch': epoch, 'attempt_window_started_at': '2026-09-26T00:00:00Z',
            'current_primary_checks': checks, 'required_combined_scopes': [],
            'path': str(document_path),
            'sha256': hashlib.sha256(document_path.read_bytes()).hexdigest(),
        }
        return epoch, record

    def test_conditional_reconciliation_requires_exact_structured_effect_state(self):
        attempts = [
            self.completed_delivery_attempt(1, 'one', '2026-09-26T00:00:00Z',
                                            '2026-09-26T00:10:00Z'),
            self.completed_delivery_attempt(2, 'two', '2026-09-26T00:11:00Z',
                                            '2026-09-26T00:20:00Z'),
            self.completed_delivery_attempt(3, 'three', '2026-09-26T00:21:00Z',
                                            '2026-09-26T00:30:00Z'),
        ]
        self.configure_conditional_exit(attempts)
        document_path = Path(self.authority['conditional_recovery_exit']['path'])
        document = json.loads(document_path.read_text())
        reconciliation_path = Path(document['execution_reconciliation']['path'])
        reconciliation = json.loads(reconciliation_path.read_text())
        source_path = Path(reconciliation['sources'][0]['path'])

        def bind():
            reconciliation['sources'][0]['sha256'] = hashlib.sha256(source_path.read_bytes()).hexdigest()
            reconciliation_path.write_text(json.dumps(reconciliation))
            document['execution_reconciliation']['sha256'] = hashlib.sha256(reconciliation_path.read_bytes()).hexdigest()
            document_path.write_text(json.dumps(document))
            self.authority['conditional_recovery_exit']['sha256'] = hashlib.sha256(document_path.read_bytes()).hexdigest()

        source_path.write_text(json.dumps({'unrelated': 'provider text'}))
        bind()
        with self.assertRaisesRegex(ValueError, 'source contract differs'):
            self.bridge._conditional_exit(self.bridge.observe_mode())

        source = {
            'schema_version': 1, 'evidence_kind': 'execution_reconciliation',
            'epoch': document['epoch'], 'observed_at': reconciliation['observed_at'],
            'reconciled': [{
                'identity': 'disposable-historical-execution',
                'disposition': 'completed', 'effects': [],
            }],
            'active_mutators': ['live-effect'], 'uncertain_mutators': [],
        }
        source_path.write_text(json.dumps(source))
        reconciliation['active_mutators'] = ['live-effect']
        bind()
        with self.assertRaisesRegex(ValueError, 'must be reconciled'):
            self.bridge._conditional_exit(self.bridge.observe_mode())

    def test_conditional_checks_require_approved_local_delivery_coverage(self):
        attempts = [
            self.completed_delivery_attempt(1, 'one', '2026-09-26T00:00:00Z',
                                            '2026-09-26T00:10:00Z'),
            self.completed_delivery_attempt(2, 'two', '2026-09-26T00:11:00Z',
                                            '2026-09-26T00:20:00Z'),
            self.completed_delivery_attempt(3, 'three', '2026-09-26T00:21:00Z',
                                            '2026-09-26T00:30:00Z'),
        ]
        self.configure_conditional_exit(attempts)
        document_path = Path(self.authority['conditional_recovery_exit']['path'])
        document = json.loads(document_path.read_text())
        no_op = [{'scope': 'unbound-no-op',
                  'argv': ['{python}', '-B', '-c', 'assert True']}]
        document['current_primary_checks'] = no_op
        document_path.write_text(json.dumps(document))
        reference = self.authority['conditional_recovery_exit']
        reference['current_primary_checks'] = no_op
        reference['sha256'] = hashlib.sha256(document_path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, 'local delivery scope'):
            self.bridge._conditional_check_specs(self.bridge.observe_mode())

    def test_lifecycle_archive_and_unrelated_dirt_preserved(self):
        self.bridge.validate_run('run', [self.item])
        (self.repo / 'unrelated.txt').write_bytes(b'owned elsewhere\x00\n')
        (self.repo / 'untracked.txt').write_bytes(b'keep\x00')
        start = self.bridge.begin('run', self.item)
        self.assertEqual(start['state'], 'Running')
        self.assertEqual(self.bridge.begin('run', self.item), start)
        path, sha = self.candidate()
        result = self.bridge.deliver('run', self.item, path, sha, self.base, lambda p, argv: {'returncode': 0, 'argv': argv}, review_receipt=REVIEW, test_receipt=CHECK)
        self.assertEqual(result['verdict'], 'complete')
        completed = self.repo / result['provider']['provider_path']
        self.assertEqual(result['provider']['provider_path'], self.item.provider_path)
        self.assertIn('Status: Awaiting acceptance', completed.read_text())
        self.assertIn('Preserve these exact bytes.', completed.read_text())
        self.assertIn('## Delivery Acceptance', completed.read_text())
        self.assertTrue((self.repo / self.item.provider_path).exists())
        self.assertEqual((self.repo / 'value.txt').read_text(), 'new\n')
        self.assertEqual((self.repo / 'unrelated.txt').read_bytes(), b'owned elsewhere\x00\n')
        self.assertEqual((self.repo / 'untracked.txt').read_bytes(), b'keep\x00')
        self.assertFalse(self.claims.active)
        self.assertEqual(self.bridge.deliver('run', self.item, path, sha, self.base, lambda *_: self.fail('retest'), review_receipt=REVIEW, test_receipt=CHECK), result)

    def test_claim_ids_are_one_use_across_controllers_and_replay(self):
        first = self.bridge._claim('same-run', self.item, 'work', work_item_id=self.item.item_id, activity='work')
        self.assertEqual(self.bridge._claim('same-run', self.item, 'work', work_item_id=self.item.item_id, activity='work'), first)
        self.bridge._release('same-run', self.item, first, 'handoff')
        ledger = EffectLedger(Path(self.temp.name) / 'other-effects.sqlite')
        other = ProjectBridge(self.config, ledger, self.claims, self.authority)
        second = other._claim('same-run', self.item, 'work', work_item_id=self.item.item_id, activity='work')
        self.assertNotEqual(first, second)
        # A delayed old-ID helper mutation cannot address the new claim.
        with self.assertRaises(KeyError):
            self.claims.release(first, disposition='handoff')
        self.assertIn(second, self.claims.active)

    def test_stale_provider_revision_rejected_before_claim(self):
        (self.repo / self.item.provider_path).write_text('changed')
        with self.assertRaises(ValueError):
            self.bridge.validate_run('run', [self.item])
        self.assertFalse(self.claims.active)

    def test_wrong_branch_and_linked_worktree_rejected(self):
        git(self.repo, 'checkout', '-b', 'other')
        with self.assertRaisesRegex(ValueError, 'primary branch'):
            self.bridge.validate_run('run', [self.item])
        linked = Path(self.temp.name) / 'linked'
        git(self.repo, 'worktree', 'add', str(linked), 'main')
        bridge = ProjectBridge(replace(self.config, source_repo=linked), self.ledger, self.claims, self.authority)
        with self.assertRaisesRegex(ValueError, 'primary worktree'):
            bridge.validate_run('run', [self.item])

    def test_unknown_claim_freezes_ledger_without_provider_write(self):
        self.bridge.validate_run('run', [self.item])
        self.claims.unknown = True
        with self.assertRaisesRegex(ValueError, 'Claim acquisition'):
            self.bridge.begin('run', self.item)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), self.base)
        with self.assertRaises(UncertainEffect):
            self.ledger.check_halt()

    def test_failed_combined_check_never_promotes_primary(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        path, sha = self.candidate()
        result = self.bridge.deliver('run', self.item, path, sha, self.base, lambda *_: {'returncode': 1}, review_receipt=REVIEW, test_receipt=CHECK)
        self.assertEqual(result['verdict'], 'blocked')
        self.assertNotEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), head)
        self.assertIn('Status: Blocked', (self.repo / self.item.provider_path).read_text())
        self.assertEqual((self.repo / 'value.txt').read_text(), 'old\n')
        self.assertFalse(self.claims.active)

    def test_staged_primary_rejected(self):
        self.bridge.validate_run('run', [self.item])
        (self.repo / 'unrelated.txt').write_text('staged')
        git(self.repo, 'add', 'unrelated.txt')
        with self.assertRaisesRegex(ValueError, 'staged'):
            self.bridge.begin('run', self.item)
        self.assertFalse(self.claims.active)

    def test_crisis_flag_without_durable_resolution_cannot_activate(self):
        self.authority['crisis_exit']['sha256'] = 'not-the-recorded-digest'
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.bridge.validate_run('run', [self.item])
        self.assertFalse(self.claims.active)

    def test_candidate_scope_violation_and_dirty_candidate_never_promote(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        path, sha = self.candidate()
        (path / 'unrelated.txt').write_text('unreviewed mutation')
        with self.assertRaisesRegex(ValueError, 'changed after snapshot'):
            self.bridge.deliver('run', self.item, path, sha, self.base, lambda *_: {'returncode': 0}, review_receipt=REVIEW, test_receipt=CHECK)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), head)

    def test_primary_move_during_claim_acquisition_is_not_overwritten(self):
        self.bridge.validate_run('run', [self.item])
        original = self.claims.acquire
        def racing_claim(**fields):
            result = original(**fields)
            if fields.get('files'):
                (self.repo / 'unrelated.txt').write_text('concurrent committed work')
                git(self.repo, 'add', 'unrelated.txt')
                git(self.repo, 'commit', '-m', 'external owner commit')
            return result
        self.claims.acquire = racing_claim
        with self.assertRaisesRegex(ValueError, 'HEAD moved'):
            self.bridge.begin('run', self.item)
        self.assertIn('Status: Ready', (self.repo / self.item.provider_path).read_text())
        self.assertEqual((self.repo / 'unrelated.txt').read_text(), 'concurrent committed work')

    def test_explicit_user_exit_requires_bound_unresolved_report(self):
        report = self.repo / 'unresolved.json'
        report.write_text('{"items": []}')
        decision = {'outcome': 'MULTITASK', 'decision_owner': 'Dev Backlog Coordinator', 'user_ended_recovery': True, 'user_authority': 'explicit approval in task', 'unresolved_items_report': {'path': 'unresolved.json', 'sha256': hashlib.sha256(report.read_bytes()).hexdigest()}}
        (self.repo / 'exit.json').write_text(json.dumps(decision))
        git(self.repo, 'add', 'exit.json', 'unresolved.json')
        git(self.repo, 'commit', '-m', 'user ends recovery')
        self.authority['primary_head'] = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        self.authority['crisis_exit']['sha256'] = hashlib.sha256((self.repo / 'exit.json').read_bytes()).hexdigest()
        self.assertTrue(self.bridge.validate_run('run', [self.item])['validated'])

    def test_worker_guard_requires_current_work_ownership(self):
        self.bridge.validate_run('run', [self.item])
        running = self.bridge.begin('run', self.item)
        with self.bridge.model_scope('run'):
            self.bridge.guard_worker('run', self.item)
            self.claims.active.pop(running['work_claim'])
            with self.assertRaisesRegex(ValueError, 'Live claim'):
                self.bridge.guard_worker('run', self.item)
        self.assertFalse(self.claims.active)

    def test_guard_rejects_provider_revision_and_new_crisis_before_helper(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        status_calls = self.claims.status_calls
        path = self.repo / self.item.provider_path
        path.write_text(path.read_text() + '\nblocked-crisis-20260926T120000Z\n')
        with self.bridge.model_scope('run'):
            with self.assertRaisesRegex(ValueError, 'crisis epoch'):
                self.bridge.guard_worker('run', self.item)
        self.assertEqual(self.claims.status_calls, status_calls)

    def test_stopped_is_idempotent_and_records_blocked(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        self.bridge.stopped('run', self.item)
        count = len(self.claims.releases)
        self.bridge.stopped('run', self.item)
        self.assertEqual(len(self.claims.releases), count)
        self.assertTrue(any(fields == {'disposition': 'blocked'} for _, fields in self.claims.releases))
        self.assertIn('Status: Blocked', (self.repo / self.item.provider_path).read_text())
        self.assertFalse(self.claims.active)

    def test_temporary_wait_preserves_exact_approval_and_delivery(self):
        self.bridge.validate_run('run', [self.item])
        running = self.bridge.begin('run', self.item)
        workspace, sha = self.candidate()
        checks = []
        def integrated_check(path, argv):
            self.assertEqual((path / 'value.txt').read_text(), 'new\n')
            self.assertEqual(argv, ['check'])
            checks.append(str(path))
            return CHECK
        graph = BacklogGraph(replace(self.config, mode='live', require_approval=True),
                             self.ledger, None, self.bridge,
                             integration_test_callback=integrated_check)
        state = {'run_id': 'run', 'item': self.item.to_dict(), 'attempt': 1,
                 'workspace': str(workspace), 'candidate_sha': sha, 'base_sha': self.base,
                 'test_result': CHECK, 'review_result': REVIEW['result'], 'feedback': ''}
        review_op = graph._op(state, 'review')
        self.ledger.perform(review_op, {'candidate_sha': sha}, lambda: REVIEW)
        original_review = self.ledger.effect(review_op)
        acquire = self.claims.acquire
        denied_ids = []
        denied = {'schema_version': 2, 'outcome': 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED',
                  'journal': {'path': str(Path(self.temp.name) / 'claim-journal.jsonl'),
                              'event_id': 'temporary-wait'}}
        def wait_for_temporary(**fields):
            if fields.get('files') == ['value.txt']:
                denied_ids.append(fields['claim_id'])
                return denied
            return acquire(**fields)
        self.claims.acquire = wait_for_temporary
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'run_id': 'run', 'item_id': self.item.item_id, 'request_id': 'temporary',
                  'action': 'acquire_temporary_scope', 'files': ['value.txt'],
                  'candidate_sha': sha, 'provider_revision': running['provider_revision'],
                  'reason': 'Completed source correction'}
        for _ in range(2):
            with self.assertRaises(ClaimDenied) as stopped:
                graph._acquire_temporary_scope(state, packet)
            self.assertEqual(stopped.exception.receipt, denied)
        self.assertEqual(len(denied_ids), 1)
        prefix = 'run/test-item/'
        self.assertIsNone(self.ledger.effect(prefix + 'temporary-binding/temporary'))
        self.assertEqual(self.ledger.lookup(prefix + 'claim/temporary-temporary'), denied)
        self.assertEqual(self.ledger.lookup(prefix + 'temporary-decision/temporary')['claim_id'], denied_ids[0])
        self.ledger.check_halt()
        with patch('codex_backlog.graph.interrupt', return_value={'approve': True}):
            self.assertEqual(graph._approval(state), {})
        self.assertEqual(self.ledger.lookup(graph._op(state, 'approval')),
                         {'approved': True, 'candidate_sha': sha})
        result = graph._integrate(state)
        self.assertEqual(result['verdict'], 'complete')
        self.assertEqual(result['integration']['provider']['state'], 'Awaiting acceptance')
        self.assertEqual(len(checks), 1)
        self.assertEqual((self.repo / 'value.txt').read_text(), 'new\n')
        self.assertEqual(self.ledger.effect(review_op), original_review)
        self.assertEqual(self.ledger.lookup(prefix + 'claim/temporary-temporary'), denied)
        self.assertIsNone(self.ledger.lookup(prefix + 'release/' + denied_ids[0]))
        self.assertNotIn(denied_ids[0], [claim for claim, _ in self.claims.releases])
        self.assertFalse(self.claims.active)

    def test_recovered_provider_transitions_acquire_fresh_owned_claims(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        first = self.bridge.stopped('run', self.item)
        resumed = self.bridge.resume_blocked('run', self.item, 'decision-1', first['provider_revision'])
        self.bridge.stopped('run', self.item, retry_request_id='decision-1')
        prefix = 'run/test-item/'
        transitions = ('running', 'blocked', 'resume-decision-1', 'blocked-retry-decision-1')
        claims = []
        for transition in transitions:
            for kind in ('update', 'paths'):
                receipt = self.ledger.lookup(prefix + 'claim/' + transition + '-' + kind)
                self.assertEqual(receipt['outcome'], 'SHARED_CHECKOUT_ACQUIRED')
                claim_id = receipt['claim']['claim_id']
                claims.append(claim_id)
                self.assertEqual(self.ledger.lookup(prefix + 'release/' + claim_id)['outcome'], 'RELEASED')
        self.assertEqual(len(claims), len(set(claims)))
        self.assertEqual(resumed['state'], 'Running')
        self.assertFalse(self.claims.active)

    def test_recovered_transition_rejects_missing_current_claim_before_provider_write(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        blocked = self.bridge.stopped('run', self.item)
        original = self.claims.acquire
        def vanished(**fields):
            result = original(**fields)
            if fields.get('activity') == 'update':
                self.claims.active.pop(fields['claim_id'])
            return result
        self.claims.acquire = vanished
        with self.assertRaisesRegex(ValueError, 'Live claim ownership is not proven'):
            self.bridge.resume_blocked('run', self.item, 'decision-1', blocked['provider_revision'])
        self.assertIn('Status: Blocked', (self.repo / self.item.provider_path).read_text())
        self.assertIsNone(self.ledger.lookup('run/test-item/provider/resume-decision-1'))

    def test_shared_stop_identity_follows_current_transition_across_mixed_routes(self):
        self.bridge.validate_run('run', [self.item])
        running = self.bridge.begin('run', self.item)
        state = {'run_id': 'run', 'item': self.item.to_dict(), 'provider': running}
        graph = BacklogGraph(self.config, self.ledger, None, self.bridge)
        graph._blocked(state)
        previous = self.ledger.lookup('run/test-item/provider/blocked')
        history = [previous]
        # Retain every old field, including an old integration result. None is
        # an ordering authority for the current provider transition.
        for number, field in enumerate(('amendment', 'recovery', 'integration_recovery', 'recovery')):
            request = f'{field}-{number}'
            old_state = dict(state)
            running = self.bridge.resume_blocked('run', self.item, request, previous['provider_revision'])
            state = {**state, field: {'request_id': request}, 'provider': running}
            if field == 'integration_recovery':
                state['integration'] = {'reason': 'Exact integration claim WAIT'}
            prefix = 'run/test-item/'
            before = self.ledger.receipts(prefix)
            with self.assertRaisesRegex(ValueError, 'checkpoint differs'):
                graph._blocked(old_state)
            with self.assertRaisesRegex(ValueError, 'Stop request differs'):
                self.bridge.stopped('run', self.item, retry_request_id='historical-request')
            self.assertEqual(self.ledger.receipts(prefix), before)
            graph._blocked(state)
            stop = self.ledger.effect(prefix + 'provider/blocked-retry-' + request)
            previous = stop['receipt']
            self.assertEqual(stop['intent']['old_revision'], running['provider_revision'])
            self.assertEqual(previous['provider_revision'], revision(self.item.provider_path, (self.repo / self.item.provider_path).read_bytes()))
            self.assertFalse(self.claims.active)
            before = self.ledger.receipts(prefix)
            graph._blocked(state)
            self.assertEqual(self.ledger.receipts(prefix), before)
            history.append(previous)
        self.assertEqual(len({entry['provider_revision'] for entry in history}), 5)

    def test_stop_replay_rejects_stale_provider_and_unproven_release(self):
        self.bridge.validate_run('run', [self.item])
        running = self.bridge.begin('run', self.item)
        stop = self.bridge.stopped('run', self.item)
        claim = self.ledger.lookup('run/test-item/claim/work')['claim']
        self.claims.active[claim['claim_id']] = claim
        with self.assertRaisesRegex(ValueError, 'release is not currently proven'):
            self.bridge.stopped('run', self.item, expected_running=running)
        self.claims.active.clear()
        path = self.repo / self.item.provider_path
        path.write_text(path.read_text() + '\nProvider drift\n')
        with self.assertRaisesRegex(ValueError, 'Stale provider revision'):
            self.bridge.stopped('run', self.item)
        self.assertEqual(self.ledger.lookup('run/test-item/provider/blocked'), stop)

    def test_stop_before_current_work_acquisition_cannot_release_historical_claim(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        revision = self.bridge.stopped('run', self.item)['provider_revision']
        running = self.bridge._transition(
            'run', self.item, revision, 'Blocked', 'Running',
            {'resumption_request': 'current', 'next_action': 'Continue original execution'},
            effect_suffix='resume-current')
        before = self.ledger.receipts('run/test-item/')
        self.assertIsNone(self.bridge.work_binding('run', self.item))
        with self.assertRaisesRegex(ValueError, 'Current Running work acquisition is missing'):
            self.bridge.stopped('run', self.item, expected_running=running)
        self.assertEqual(self.ledger.receipts('run/test-item/'), before)
        self.bridge.resume_blocked('run', self.item, 'current', revision)
        claim = self.ledger.lookup('run/test-item/claim/resume-work-current')['claim']
        self.claims.active[claim['claim_id']]['incarnation_id'] = 'wrong-incarnation'
        with self.assertRaisesRegex(ValueError, 'ownership changed'):
            self.bridge.stopped('run', self.item, expected_running=running)
        self.assertIsNone(self.ledger.lookup('run/test-item/provider/blocked-retry-current'))

    def test_stop_reconciles_work_release_before_provider_transition(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        blocked = self.bridge.stopped('run', self.item)
        running = self.bridge.resume_blocked('run', self.item, 'current', blocked['provider_revision'])
        class ControllerCrash(BaseException):
            pass
        with patch.object(self.bridge, '_transition', side_effect=ControllerCrash):
            with self.assertRaises(ControllerCrash):
                self.bridge.stopped('run', self.item, expected_running=running)
        work = self.ledger.lookup('run/test-item/claim/resume-work-current')['claim']
        self.assertNotIn(work['claim_id'], self.claims.active)
        self.assertIsNone(self.ledger.effect('run/test-item/provider/blocked-retry-current'))
        self.assertIn('Status: Running', (self.repo / self.item.provider_path).read_text())
        result = self.bridge.stopped('run', self.item, expected_running=running)
        self.assertEqual(result['state'], 'Blocked')
        self.assertEqual(sum(claim_id == work['claim_id'] for claim_id, _ in self.claims.releases), 1)
        before = self.ledger.receipts('run/test-item/')
        self.assertEqual(self.bridge.stopped('run', self.item, expected_running=running), result)
        self.assertEqual(self.ledger.receipts('run/test-item/'), before)

    def test_unknown_current_transition_cannot_select_historical_stop(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        blocked = self.bridge.stopped('run', self.item)
        op = 'run/test-item/provider/resume-current'
        self.ledger.begin(op, {'old_revision': blocked['provider_revision'],
                               'evidence': {'resumption_request': 'current'}, 'archive': None})
        # A fresh controller must see the missing receipt as uncertain.
        bridge = ProjectBridge(self.config, EffectLedger(self.ledger.path), self.claims, self.authority)
        before = self.ledger.receipts('run/test-item/')
        with self.assertRaises(UncertainEffect):
            bridge.stopped('run', self.item)
        self.assertEqual(self.ledger.receipts('run/test-item/'), before)
        self.assertIsNone(self.ledger.lookup(op))

    def test_recovery_reconciles_provider_commit_before_work_acquisition(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        blocked = self.bridge.stopped('run', self.item)
        revision = blocked['provider_revision']
        running = self.bridge._transition(
            'run', self.item, revision, 'Blocked', 'Running',
            {'resumption_request': 'decision-1', 'next_action': 'Continue original execution'},
            effect_suffix='resume-decision-1')
        provider_head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        self.assertIsNone(self.ledger.effect('run/test-item/claim-id/resume-work-decision-1'))
        self.assertEqual(self.bridge.resume_blocked('run', self.item, 'decision-1', revision), running)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), provider_head)
        claim = self.ledger.lookup('run/test-item/claim/resume-work-decision-1')['claim']
        self.assertIn(claim['claim_id'], self.claims.active)
        self.assertEqual(len(self.claims.active), 1)

    def test_recovery_reuses_live_work_after_acquisition_and_rejects_drift(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        revision = self.bridge.stopped('run', self.item)['provider_revision']
        running = self.bridge.resume_blocked('run', self.item, 'decision-1', revision)
        provider_head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
        claim = self.ledger.lookup('run/test-item/claim/resume-work-decision-1')['claim']
        self.assertEqual(self.bridge.resume_blocked('run', self.item, 'decision-1', revision), running)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), provider_head)
        self.assertEqual(set(self.claims.active), {claim['claim_id']})
        with self.assertRaisesRegex(ValueError, 'Conflicting recovery transition identity'):
            self.bridge.resume_blocked('run', self.item, 'decision-1', 'wrong-revision')
        with self.assertRaisesRegex(ValueError, 'Stale provider'):
            self.bridge.resume_blocked('run', self.item, 'another-decision', revision)
        self.claims.active[claim['claim_id']]['agent'] = 'another-agent'
        with self.assertRaisesRegex(ValueError, 'Live claim ownership changed'):
            self.bridge.resume_blocked('run', self.item, 'decision-1', revision)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), provider_head)

    def test_recovery_rejects_uncertain_work_acquisition_after_provider_commit(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        revision = self.bridge.stopped('run', self.item)['provider_revision']
        self.bridge._transition(
            'run', self.item, revision, 'Blocked', 'Running',
            {'resumption_request': 'decision-1', 'next_action': 'Continue original execution'},
            effect_suffix='resume-decision-1')
        suffix = 'run/test-item/'
        scope = {'work_item_id': self.item.item_id, 'activity': 'work'}
        self.ledger.perform(suffix + 'claim-id/resume-work-decision-1', {'scope': scope},
                            lambda: {'claim_id': 'saved-claim'})
        self.ledger.begin(suffix + 'claim/resume-work-decision-1', {'claim_id': 'saved-claim', **scope})
        with self.assertRaisesRegex(ValueError, 'uncertain'):
            self.bridge.resume_blocked('run', self.item, 'decision-1', revision)
        self.assertFalse(self.claims.active)

    def test_denied_retry_replays_transition_and_work_before_checkpoint(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        revision = self.bridge.stopped('run', self.item)['provider_revision']
        workspace, candidate = self.candidate()
        state = {'run_id': 'run', 'item': self.item.to_dict(), 'attempt': 1,
                 'workspace': str(workspace), 'candidate_sha': candidate,
                 'verdict': 'blocked', 'integration': {'reason': 'Exact integration claim WAIT'}}
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'request_id': 'retry-1', 'run_id': 'run', 'item_id': self.item.item_id,
                  'action': 'retry_denied_integration', 'provider_revision': revision,
                  'candidate_sha': candidate, 'reason': 'Conclusive WAIT'}
        self.ledger.perform('run/test-item/1/approval', {'candidate_sha': candidate},
                            lambda: {'approved': True, 'candidate_sha': candidate})
        class CheckpointCrash(BaseException):
            pass
        class Checkpoint:
            def __init__(self):
                self.updates = []
                self.crash = True
            def update_state(self, config, update, *, as_node):
                if self.crash:
                    self.crash = False
                    raise CheckpointCrash()
                self.updates.append(update)
            def invoke(self, *args, **kwargs):
                return None
            def get_state(self, config):
                return SimpleNamespace(values=state, interrupts=[])
        checkpoint = Checkpoint()
        graph = BacklogGraph(self.config, self.ledger, None, self.bridge)
        with patch.object(self.bridge, 'retry_denied_integration_claim', return_value='denied-id'):
            with self.assertRaises(CheckpointCrash):
                graph._retry_denied_integration(checkpoint, {}, state, packet)
            provider_head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
            work_id = self.ledger.lookup('run/test-item/claim/resume-work-retry-1')['claim']['claim_id']
            graph._retry_denied_integration(checkpoint, {}, state, packet)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), provider_head)
        self.assertEqual(set(self.claims.active), {work_id})
        self.assertEqual(checkpoint.updates[0]['integration_recovery']['request_id'], 'retry-1')

    def test_generated_amendment_replays_transition_and_generator_before_checkpoint(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        revision = self.bridge.stopped('run', self.item)['provider_revision']
        workspace, candidate = self.candidate()
        state = {'run_id': 'run', 'item': self.item.to_dict(), 'attempt': 1,
                 'workspace': str(workspace), 'candidate_sha': candidate, 'verdict': 'blocked'}
        packet = {'schema_version': 1, 'decision_owner': 'Dev Backlog Coordinator',
                  'request_id': 'generate-1', 'run_id': 'run', 'item_id': self.item.item_id,
                  'action': 'amend_generated', 'provider_revision': revision,
                  'candidate_sha': candidate, 'generated_paths': ['generated.py'],
                  'generator_argv': ['{python}', '-c', 'generate-reviewed-output'],
                  'reason': 'Reviewed owning generator'}
        class CheckpointCrash(BaseException):
            pass
        class Checkpoint:
            def __init__(self):
                self.crash = True
                self.updates = []
            def update_state(self, config, update, *, as_node):
                if self.crash:
                    self.crash = False
                    raise CheckpointCrash()
                self.updates.append(update)
            def invoke(self, *args, **kwargs):
                return None
            def get_state(self, config):
                return SimpleNamespace(values=state, interrupts=[])
        checkpoint = Checkpoint()
        graph = BacklogGraph(self.config, self.ledger, None, self.bridge)
        generator_calls = []
        def generate(path, argv):
            generator_calls.append(list(argv))
            (path / 'generated.py').write_text('GENERATED = 1\n')
            return {'returncode': 0, 'argv': list(argv), 'stdout': '', 'stderr': ''}
        with patch.object(graph.workspaces, 'test', side_effect=generate), \
                patch.object(self.bridge, 'model_scope', side_effect=lambda run_id: nullcontext()):
            with self.assertRaises(CheckpointCrash):
                graph._amend_generated(checkpoint, {}, state, packet)
            provider_head = git(self.repo, 'rev-parse', 'HEAD').stdout.strip()
            work_id = self.ledger.lookup('run/test-item/claim/resume-work-generate-1')['claim']['claim_id']
            graph._amend_generated(checkpoint, {}, state, packet)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD').stdout.strip(), provider_head)
        self.assertEqual(set(self.claims.active), {work_id})
        self.assertEqual(len(generator_calls), 1)
        self.assertEqual(checkpoint.updates[0]['amendment']['request_id'], 'generate-1')

    def test_uncertain_effect_never_cleans_up_work_claim(self):
        self.bridge.validate_run('run', [self.item])
        running = self.bridge.begin('run', self.item)
        self.ledger.halt('uncertain child')
        with self.assertRaises(UncertainEffect):
            self.bridge.stopped('run', self.item)
        self.assertIn(running['work_claim'], self.claims.active)

    def test_model_scope_heartbeats_and_reacquires_new_incarnation(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        self.bridge.heartbeat_interval = .01
        identifiers = []
        for _ in range(2):
            with self.bridge.model_scope('run'):
                self.bridge.guard_worker('run', self.item)
                lease = next(c for c in self.claims.active.values() if c.get('resources'))
                identifiers.append(lease['claim_id'])
                self.assertEqual(lease['resource_class'], 'live-model-evaluation')
                self.assertLessEqual(lease['expected_duration_seconds'], lease['requested_hard_stop_duration_seconds'])
                deadline = time.monotonic() + 2
                count = self.claims.heartbeats
                while self.claims.heartbeats == count and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertGreater(self.claims.heartbeats, count)
            self.assertNotIn(identifiers[-1], self.claims.active)
        self.assertNotEqual(*identifiers)

    def test_model_scope_retains_lease_on_uncertain_failure(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        with self.assertRaises(UncertainEffect):
            with self.bridge.model_scope('run'):
                self.bridge.guard_worker('run', self.item)
                self.ledger.halt('unknown worker outcome')
        self.assertTrue(any(c.get('resources') for c in self.claims.active.values()))

    def test_expired_model_lease_blocks_next_worker(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        with self.bridge.model_scope('run'):
            self.bridge.guard_worker('run', self.item)
            lease = next(c for c in self.claims.active.values() if c.get('resources'))
            lease['deadline']['hard_stop_at'] = '2000-01-01T00:00:00+00:00'
            with self.assertRaisesRegex(ValueError, 'deadline'):
                self.bridge.guard_worker('run', self.item)

    def test_replaced_claim_incarnation_cannot_authorize_worker(self):
        self.bridge.validate_run('run', [self.item])
        running = self.bridge.begin('run', self.item)
        self.claims.active[running['work_claim']]['incarnation_id'] = 'replacement-owner'
        with self.bridge.model_scope('run'):
            with self.assertRaisesRegex(ValueError, 'ownership changed'):
                self.bridge.guard_worker('run', self.item)

    def test_model_release_refuses_replaced_lease(self):
        self.bridge.validate_run('run', [self.item])
        self.bridge.begin('run', self.item)
        with self.assertRaisesRegex(ValueError, 'ownership changed'):
            with self.bridge.model_scope('run'):
                self.bridge.guard_worker('run', self.item)
                lease = next(c for c in self.claims.active.values() if c.get('resources'))
                lease['incarnation_id'] = 'replacement-owner'
        self.assertTrue(any(c.get('resources') for c in self.claims.active.values()))
