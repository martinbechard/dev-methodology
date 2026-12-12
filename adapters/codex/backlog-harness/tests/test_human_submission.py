"""Human input is committed before a separately bound assessment can change state."""

import hashlib
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest
from codex_backlog import human_submission as submissions
from codex_backlog.delivery_acceptance import canonical_json_bytes
from codex_backlog.file_work_item_provider import FileWorkItemProvider
from codex_backlog.provider import observe_submission_scope
from codex_backlog.workspace import git
from test_delivery_acceptance import commit_all, initialize, record

QUESTION = '''
## User Action Required

### Question for User

Should the catalog show prices including tax?

- Include tax so shoppers see the total before checkout.
- Defer this work until I choose to resume it.

### How to answer

Choose an option. This changes display only, not the amount charged.

### Resolution

Pending.
'''


@pytest.fixture
def setup(tmp_path):
    initialize(tmp_path)
    path = record(tmp_path, 'pricing', status='User Action Required', folder='user-action-required')
    path.write_text(path.read_text() + QUESTION)
    commit_all(tmp_path)
    return tmp_path, path


def request(root, *, kind='answer', answer='  Include tax.\nCafé prices.  \n'):
    row = observe_submission_scope(root, ['pricing'])['items'][0]
    target = FileWorkItemProvider(root).decision_target(row)
    value = {**target, 'decision': {'kind': kind, 'answer': answer}}
    return {**value, 'decision_id': hashlib.sha256(canonical_json_bytes(value)).hexdigest()}


def proposal(root, value, action='resume'):
    evidence = submissions.assessment(root, value)
    return {'decision_id': value['decision_id'], 'revision': evidence['revision'],
            'action': action, 'reason': 'The submitted choice selects the requested display change.',
            'next_action': 'Apply the exact saved choice on the preserved assignment.'}


def test_configured_command_saves_assesses_and_publishes_exact_input(setup):
    root, _ = setup
    value = request(root)
    command = Path(__file__).resolve().parents[1] / 'ready-count.py'

    def invoke(phase, **extra):
        result = subprocess.run([sys.executable, str(command)], cwd=root, input=json.dumps({
            'action': 'human_submission', 'phase': phase, 'submission': value, **extra}),
            capture_output=True, text=True, check=True)
        return json.loads(result.stdout)['human_submission']

    saved = invoke('save')
    assert saved['persisted'] is True and saved['processing'] == 'pending_assessment'
    evidence = invoke('assessment')
    assert evidence['request'] == value
    receipt = next(submissions._records(evidence['source'], submissions.RECEIPT))
    assert receipt['request']['decision']['answer'] == value['decision']['answer']
    assessed = {'decision_id': value['decision_id'], 'revision': evidence['revision'],
                'action': 'resume', 'reason': 'The user selected the change.',
                'next_action': 'Apply the saved answer.'}
    assert invoke('reconcile', proposal=assessed) == {'publication': 'not_published', 'evidence': evidence}
    assert invoke('publish', proposal=assessed)['state'] == 'Ready'
    assert invoke('reconcile', proposal=assessed)['publication'] == 'committed'
    assert invoke('save')['processing'] == 'processed'


@pytest.mark.parametrize('extra', [{'phase': 'unknown'}, {'phase': 'save', 'proposal': {}},
                                 {'phase': 'publish'}, {'phase': 'assessment', 'unrelated': True}])
def test_submission_command_rejects_unsupported_phase_shapes(setup, extra):
    root, path = setup
    value, before = request(root), path.read_bytes()
    command = Path(__file__).resolve().parents[1] / 'ready-count.py'
    result = subprocess.run([sys.executable, str(command)], cwd=root,
                            input=json.dumps({'action': 'human_submission', 'submission': value, **extra}),
                            capture_output=True, text=True, check=False)
    assert result.returncode == 1 and 'requires one exact request and phase' in result.stderr
    assert path.read_bytes() == before


@pytest.mark.parametrize('kind,answer', [('answer', '  Include tax.\nCafé prices.  \n'), ('allow', None)])
def test_save_is_exact_durable_receipt_not_approval(setup, kind, answer):
    root, path = setup
    value = request(root, kind=kind, answer=answer)
    saved = submissions.save(root, value)
    assert saved['status'] == 'saved' and saved['persisted'] is True
    assert saved['processing'] == 'pending_assessment'
    assert saved['state'] == 'User Action Required' and saved['resolution'] == 'none'
    assert 'Pending.' in path.read_text()
    receipt = submissions._find(root, value, submissions.RECEIPT)[1]
    assert receipt['request']['decision']['answer'] == answer
    head = git(root, 'rev-parse', 'HEAD').stdout
    assert submissions.save(root, value) == saved
    assert git(root, 'rev-parse', 'HEAD').stdout == head
    assert not git(root, 'status', '--porcelain').stdout


def test_readonly_assessment_and_conditional_publication(setup):
    root, original = setup
    value = request(root)
    submissions.save(root, value)
    head = git(root, 'rev-parse', 'HEAD').stdout
    assessed = proposal(root, value)
    assert git(root, 'rev-parse', 'HEAD').stdout == head
    result = submissions.publish(root, value, assessed)
    assert result['status'] == 'applied' and result['resolution'] == 'answered'
    assert result['state'] == 'Ready'
    assert not original.exists()
    text = (root / result['locator']).read_text()
    assert 'Answered by saved human submission' in text
    assert 'This changes display only' in text
    assert submissions._find(root, value, submissions.OUTCOME)[1]['proposal'] == assessed
    head = git(root, 'rev-parse', 'HEAD').stdout
    assert submissions.publish(root, value, assessed)['status'] == 'already_applied'
    assert submissions.save(root, value)['status'] == 'already_applied'
    assert git(root, 'rev-parse', 'HEAD').stdout == head
    assert not git(root, 'status', '--porcelain').stdout


@pytest.mark.parametrize('action,state', [('resume', 'Ready'), ('hold', 'Holding')])
def test_stale_proposal_cannot_overwrite_later_progress(setup, action, state):
    root, path = setup
    value = request(root)
    submissions.save(root, value)
    old = proposal(root, value, action)
    path.write_text(path.read_text() + '\n## Progress\n\nNew unrelated evidence.\n')
    commit_all(root, 'later progress')
    head = git(root, 'rev-parse', 'HEAD').stdout
    with pytest.raises(ValueError, match='changed during assessment'):
        submissions.publish(root, value, old)
    assert git(root, 'rev-parse', 'HEAD').stdout == head
    fresh = proposal(root, value, action)
    assert submissions.publish(root, value, fresh)['state'] == state


@pytest.mark.parametrize('before,after', [
    ('This changes display only', 'This changes prices charged'),
    ('Include tax so shoppers', 'Remove tax so shoppers'),
    ('Pending.', 'Approved.'),
])
def test_changed_decision_terms_cannot_rebind_saved_input(setup, before, after):
    root, path = setup
    value = request(root)
    submissions.save(root, value)
    assessed = proposal(root, value)
    # Keep the receipt immutable; modify the actual decision outside its JSON.
    text = path.read_text()
    index = text.index('\n## Human Submission Receipt')
    path.write_text(text[:index].replace(before, after) + text[index:])
    commit_all(root, 'changed terms')
    with pytest.raises(ValueError, match='decision changed'):
        submissions.assessment(root, value)
    with pytest.raises(ValueError, match='decision changed'):
        submissions.publish(root, value, assessed)
    assert submissions.save(root, value)['persisted'] is True


def test_failure_before_save_does_not_acknowledge_or_lose_owned_bytes(setup, monkeypatch):
    root, path = setup
    value = request(root)
    before = path.read_bytes()
    head = git(root, 'rev-parse', 'HEAD').stdout
    def fail(*args, **kwargs):
        raise OSError('disk unavailable')
    monkeypatch.setattr(submissions, '_commit_action', fail)
    with pytest.raises(OSError):
        submissions.save(root, value)
    assert path.read_bytes() == before
    assert git(root, 'rev-parse', 'HEAD').stdout == head


def test_post_save_failure_retains_exact_input_and_pending_question(setup, monkeypatch):
    root, path = setup
    value = request(root)
    submissions.save(root, value)
    assessed = proposal(root, value)
    def fail(*args, **kwargs):
        raise OSError('publication unavailable')
    monkeypatch.setattr(submissions, '_commit_action', fail)
    with pytest.raises(OSError):
        submissions.publish(root, value, assessed)
    assert submissions.save(root, value)['status'] == 'saved'
    assert submissions._find(root, value, submissions.RECEIPT)[1]['request'] == value
    assert 'Pending.' in path.read_text()


def test_two_submitters_create_one_committed_receipt(setup):
    root, path = setup
    value = request(root)
    with ProcessPoolExecutor(2) as pool:
        results = [future.result() for future in [pool.submit(submissions.save, root, value) for _ in range(2)]]
    assert results[0] == results[1]
    assert path.read_text().count('## Human Submission Receipt') == 1
    assert git(root, 'rev-list', '--count', 'HEAD').stdout.strip() == '2'


def test_new_answer_cannot_race_pending_saved_answer(setup):
    root, _ = setup
    first = request(root)
    submissions.save(root, first)
    second = request(root, answer='Defer this work.')
    with pytest.raises(ValueError, match='still being assessed'):
        submissions.save(root, second)


@pytest.mark.parametrize('kind,action,state,resolution', [
    ('answer', 'hold', 'Holding', 'answered'),
    ('answer', 'needs_answer', 'User Action Required', 'none'),
    ('cancel', 'cancel', 'Abandoned', 'cancelled'),
    ('allow', 'needs_answer', 'User Action Required', 'none'),
])
def test_outcome_preserves_choice_scope_and_truthful_state(setup, kind, action, state, resolution):
    root, _ = setup
    value = request(root, kind=kind, answer='Defer this work.' if kind == 'answer' else None)
    submissions.save(root, value)
    assessed = proposal(root, value, action)
    result = submissions.publish(root, value, assessed)
    assert result['state'] == state and result['resolution'] == resolution
    assert submissions.save(root, value)['processing'] == 'processed'


@pytest.mark.parametrize('kind,action', [('allow', 'hold'), ('answer', 'cancel'), ('cancel', 'resume')])
def test_proposal_cannot_expand_the_submitted_action(setup, kind, action):
    root, _ = setup
    value = request(root, kind=kind, answer='Include tax.' if kind == 'answer' else None)
    submissions.save(root, value)
    with pytest.raises(ValueError, match='exceeds'):
        submissions.publish(root, value, proposal(root, value, action))


def test_dependency_blocks_ready_and_unrelated_index_is_preserved(setup):
    root, path = setup
    prerequisite = record(root, 'prices', status='Running')
    path.write_text(path.read_text().replace('## Summary', '## Dependencies\n\n- prices\n\n## Summary'))
    commit_all(root)
    value = request(root)
    submissions.save(root, value)
    unrelated = root / 'unrelated.txt'
    unrelated.write_text('other writer staged this')
    git(root, 'add', 'unrelated.txt')
    result = submissions.publish(root, value, proposal(root, value))
    assert result['state'] == 'Waiting'
    assert 'prices' in (root / result['locator']).read_text()
    assert git(root, 'diff', '--cached', '--name-only').stdout.strip() == 'unrelated.txt'
    assert 'Status: Running' in prerequisite.read_text()


@pytest.mark.parametrize('phase', ['save', 'publish', 'reconcile'])
@pytest.mark.parametrize('boundary', ['index', 'commit'])
def test_interrupted_publication_recovers_without_duplicate_receipt(setup, monkeypatch, phase, boundary):
    root, _ = setup
    value = request(root)
    if phase != 'save':
        submissions.save(root, value)
        assessed = proposal(root, value)
    def stop(at):
        if at == boundary:
            raise SystemExit('simulated process death')
    monkeypatch.setattr(submissions.recovery_transaction, 'delivery_action_checkpoint', stop)
    with pytest.raises(SystemExit):
        if phase == 'save':
            submissions.save(root, value)
        else:
            submissions.publish(root, value, assessed)
    monkeypatch.setattr(submissions.recovery_transaction, 'delivery_action_checkpoint', lambda _: None)
    if phase == 'reconcile':
        reconciled = submissions.reconcile(root, value, assessed)
        assert reconciled['publication'] == 'committed'
        result = reconciled['result']
    else:
        result = submissions.save(root, value) if phase == 'save' else submissions.publish(root, value, assessed)
    assert result['persisted'] is True
    text = (root / result['locator']).read_text()
    assert text.count('## Human Submission Receipt') == 1
    assert text.count('## Human Submission Outcome') == (phase != 'save')
    assert not git(root, 'status', '--porcelain').stdout
    if phase == 'save':
        assert submissions.publish(root, value, proposal(root, value))['state'] == 'Ready'


def test_proposal_reconciliation_rejects_changed_scope_and_uncertain_journal(setup, monkeypatch):
    root, path = setup
    value = request(root)
    submissions.save(root, value)
    assessed = proposal(root, value)
    with monkeypatch.context() as patch:
        patch.setattr(submissions.recovery_transaction, 'reconcile_delivery_action', lambda *args: 'unknown')
        with pytest.raises(submissions.recovery_transaction.DeliveryActionOutcomeUnknown):
            submissions.reconcile(root, value, assessed)
    path.write_text(path.read_text().replace('This changes display only', 'This changes billing too'))
    commit_all(root)
    with pytest.raises(ValueError, match='pending decision changed'):
        submissions.reconcile(root, value, assessed)


def test_changed_content_cannot_reuse_identity(setup):
    root, _ = setup
    value = request(root)
    submissions.save(root, value)
    changed = {**value, 'decision': {'kind': 'answer', 'answer': 'Different choice'}}
    with pytest.raises(ValueError, match='identity differs'):
        submissions.save(root, changed)


def test_series_move_keeps_index_and_item_link_consistent(setup):
    root, path = setup
    index = root / 'backlog/feature-backlog/catalog/index.md'
    index.parent.mkdir(parents=True)
    index.write_text('# Catalog\n\n1. [Pricing](../../user-action-required/pricing.md)\n')
    path.write_text(path.read_text().replace('## Summary', 'Series: backlog/feature-backlog/catalog/index.md\n\n## Summary'))
    commit_all(root)
    value = request(root)
    submissions.save(root, value)
    result = submissions.publish(root, value, proposal(root, value))
    assert result['locator'] == 'backlog/feature-backlog/catalog/pricing.md'
    assert '[Pricing](pricing.md)' in index.read_text()
    assert not path.exists()


def test_retry_preserves_blocker_and_records_fresh_attempt_authority(setup):
    root, path = setup
    path.write_text(path.read_text().replace('Status: User Action Required', 'Status: Blocked')
                    + '\n## Blocked Evidence\n\nConcrete Blocker: Browser unavailable\n'
                    + 'Blocker Owner: Runtime operator\nNext Action: Recheck browser\nUnblock Trigger: Browser available\n')
    commit_all(root)
    value = request(root, kind='retry_blocked', answer='  I restarted it.\nPlease recheck.  ')
    submissions.save(root, value)
    result = submissions.publish(root, value, proposal(root, value))
    assert result['state'] == 'Ready' and result['resolution'] == 'retry_requested'
    assert 'Browser unavailable' in (root / result['locator']).read_text()
    from codex_backlog.recovery_update import run
    assert run(root, {"action": "observe_recovery", "item_id": "pricing",
                      "expected_proposal": {"next_status": "Ready", "work_item_update": None}})["handoff_confirmed"]


@pytest.mark.parametrize('prior_state', ['User Action Required', 'Blocked'])
@pytest.mark.parametrize('dependency', ['missing', 'pricing'])
def test_dependency_problem_publishes_current_blocker_for_later_retry(setup, prior_state, dependency):
    root, path = setup
    path.write_text(path.read_text().replace('Status: User Action Required', 'Status: ' + prior_state)
                    .replace('## Summary', f'## Dependencies\n\n- {dependency}\n\n## Summary')
                    + '\n## Blocked Evidence\n\nConcrete Blocker: Old browser failure\n')
    commit_all(root)
    value = request(root, kind='retry_blocked' if prior_state == 'Blocked' else 'answer')
    submissions.save(root, value)
    result = submissions.publish(root, value, proposal(root, value))
    assert result['state'] == 'Blocked'
    row = observe_submission_scope(root, ['pricing'])['items'][0]
    reason = FileWorkItemProvider(root).decision_target(row)['observed']['question']
    assert dependency in reason and reason != 'Old browser failure'
    assert 'No blocker reason recorded' not in reason


@pytest.mark.parametrize('opening,closing', [('```markdown', '```'), ('~~~~markdown', '~~~~')])
def test_publication_preserves_literal_section_examples_in_question(setup, opening, closing):
    root, path = setup
    example = (f'{opening}\n## Lifecycle Disposition\n\nState: Blocked\n'
               f'## Blocked Evidence\n\nConcrete Blocker: Example only\n{closing}\n'
               '> ## Lifecycle Disposition\n> ## Blocked Evidence\n')
    path.write_text(path.read_text()
                    .replace('### How to answer', example + '\n### How to answer')
                    .replace('## Summary', '## Dependencies\n\n- missing\n\n## Summary')
                    + '\n## Lifecycle Disposition\n\nState: User Action Required\n'
                    + '\n## Blocked Evidence\n\nConcrete Blocker: Old failure\n')
    commit_all(root)
    value = request(root)
    submissions.save(root, value)
    result = submissions.publish(root, value, proposal(root, value))
    assert result['state'] == 'Blocked'
    text = (root / result['locator']).read_text()
    assert example in text
    assert '## Previous Lifecycle Disposition\n\nState: User Action Required' in text
    assert '## Previous Blocked Evidence\n\nConcrete Blocker: Old failure' in text
    assert 'Answered by saved human submission' in text


@pytest.mark.parametrize('boundary', ['replace', 'index', 'commit'])
def test_saved_input_survives_uncertain_later_publication(setup, monkeypatch, boundary):
    root, _ = setup
    value = request(root)
    submissions.save(root, value)
    assessed = proposal(root, value)
    def stop(at):
        if at.split(':')[0] == boundary:
            raise SystemExit('publication stopped after ' + at)
    monkeypatch.setattr(submissions.recovery_transaction, 'delivery_action_checkpoint', stop)
    with pytest.raises(SystemExit):
        submissions.publish(root, value, assessed)
    # The caller can always acknowledge the saved input, independently of dirty
    # working files, index entries or an unresolved later publication marker.
    result = submissions.save(root, value)
    assert result['persisted'] is True
    assert result['processing'] == ('processed' if boundary == 'commit' else 'publication_pending')
    assert result['status'] == ('already_applied' if boundary == 'commit' else 'saved')
    monkeypatch.setattr(submissions.recovery_transaction, 'delivery_action_checkpoint', lambda _: None)
    assert submissions.publish(root, value, assessed)['persisted'] is True
