"""Save human input before interpretation; publish only a bound semantic proposal.

The caller retains the runner's writer gate until every legacy writer participates
in deterministic publication. The repository lock below protects the short native
transaction, never an Agent call. Receipts are authoritative committed item history.
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import recovery_transaction
from .assignment_answer import question_body
from .delivery_acceptance import canonical_json_bytes
from .file_work_item_provider import FileWorkItemProvider
from .project import (
    FOLLOWUP_FOLDERS,
    _commit_action,
    _committed_provider_markdown,
    _replace_status,
    _require_primary_publication,
)
from .provider import (
    _provider_context,
    _sections,
    observe_submission_scope,
    revision,
    submission_readiness,
)
from .workspace import exclusive_lock

PROTOCOL = 'human-submissions-v1'

KINDS = {'allow', 'answer', 'cancel', 'retry_blocked'}
RECEIPT = 'Human Submission Receipt'
OUTCOME = 'Human Submission Outcome'


class SubmissionRejected(ValueError):
    """The provider refused the request before attempting a write."""


def validate_request(repository, request):
    """Keep the legacy decision identity, including every submitted whitespace byte."""
    fields = {'project', 'workspace', 'item_id', 'observed', 'decision', 'decision_id'}
    if not isinstance(request, dict) or set(request) != fields:
        raise ValueError('Invalid human submission fields')
    if request['project'] != str(repository) or request['workspace'] != str(repository):
        raise ValueError('Human submissions require the authoritative project')
    if not isinstance(request['item_id'], str) or not request['item_id'].strip():
        raise ValueError('Missing Work Item identity')
    observed = request['observed']
    if not isinstance(observed, dict) or set(observed) != {'locator', 'revision', 'question', 'candidate'}:
        raise ValueError('Invalid decision observation')
    if any(not isinstance(observed[key], str) or not observed[key].strip()
           for key in ('locator', 'revision', 'question')):
        raise ValueError('Missing decision observation')
    locator = Path(observed['locator'])
    if locator.is_absolute() or '..' in locator.parts:
        raise ValueError('Unsafe decision locator')
    if observed['candidate'] is not None and (
            not isinstance(observed['candidate'], str) or not observed['candidate'].strip()):
        raise ValueError('Invalid observed candidate')
    choice = request['decision']
    if not isinstance(choice, dict) or set(choice) != {'kind', 'answer'}:
        raise ValueError('Invalid human choice')
    kind = choice['kind']
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError('Unsupported human choice')
    if kind in {'answer', 'retry_blocked'}:
        if not isinstance(choice['answer'], str) or not choice['answer'].strip() or len(choice['answer']) > 8000:
            raise ValueError('Provide exact nonempty text of at most 8000 characters')
    elif choice['answer'] is not None:
        raise ValueError('Allow and cancel cannot supply an answer')
    original = {key: value for key, value in request.items() if key != 'decision_id'}
    if request['decision_id'] != hashlib.sha256(canonical_json_bytes(original)).hexdigest():
        raise ValueError('Human submission identity differs from its exact content')


def _operation(request, phase, proposal=None):
    # Separate receipt and publication journal keys; immutable proposals cannot
    # overwrite an interrupted transaction for this submission.
    identity = hashlib.sha256((phase + ':' + request['decision_id']).encode()).hexdigest()[:32]
    return {'protocol': PROTOCOL, 'operation_id': identity, **request,
            'phase': phase, 'proposal': proposal}


def _section(title, value):
    return '\n\n## ' + title + '\n\n```json\n' + canonical_json_bytes(value).decode() + '\n```\n'


def _records(text, title):
    for heading, body in _sections(text, retain_examples=True):
        if heading == title:
            match = re.fullmatch(r'\s*```json\n(.*?)\n```\s*', body, re.DOTALL)
            if not match:
                raise ValueError('Malformed human submission receipt')
            value = json.loads(match[1])
            if not isinstance(value, dict) or value.get('protocol') != PROTOCOL:
                raise ValueError('Invalid human submission receipt')
            yield value


def _find(repository, request, title):
    found = []
    for path, text in _committed_provider_markdown(repository, request['decision_id']):
        for value in _records(text, title):
            if value.get('request', {}).get('decision_id') == request['decision_id']:
                if value['request'] != request:
                    raise ValueError('Submission identity is already bound to different content')
                found.append((path.as_posix(), value, text))
    if len(found) > 1:
        raise ValueError('Ambiguous human submission receipts')
    return found[0] if found else None


def _source(repository, request, *, dependencies=False):
    scope = observe_submission_scope(repository, [request['item_id']], include_dependencies=dependencies)
    rows = [row for row in scope['items'] if row['item_id'] == request['item_id']]
    if len(rows) != 1:
        raise ValueError('The Work Item is missing or ambiguous')
    row = rows[0]
    return scope, row, scope['observations'][row['path']].decode()


def _binding(row, text):
    """Bind complete decision terms, not just the displayed question sentence."""
    question = row.get('user_action')
    return {'state': row['stored_state'], 'header': text.partition('\n## ')[0],
            'terms': question_body(text, question) if question else row.get('provider_blocker')}


def _result(request, row, *, status, resolution='none', detail, processing):
    return {'protocol': PROTOCOL, 'decision_id': request['decision_id'],
            'item_id': request['item_id'], 'persisted': True, 'status': status,
            'resolution': resolution, 'state': row['stored_state'],
            'revision': row['revision'], 'workspace': request['workspace'],
            'locator': row['path'], 'detail': detail, 'processing': processing}


def _receipt_row(request, found):
    """Read saved proof from Git even when later publication left dirty files."""
    path, _, text = found
    header = text.partition('\n## ')[0]
    identities = re.findall(r'(?m)^Work Item ID: (.+)$', header)
    states = re.findall(r'(?m)^Status: (.+)$', header)
    if identities != [request['item_id']] or Path(path).stem != request['item_id'] or len(states) != 1:
        raise ValueError('Submission receipt is not on its canonical Work Item')
    return {'path': path, 'stored_state': states[0], 'revision': revision(path, text.encode())}


def _reconcile(repository, operation):
    if recovery_transaction.reconcile_delivery_action(repository, operation) == 'unknown':
        raise recovery_transaction.DeliveryActionOutcomeUnknown(
            'Submission publication is unconfirmed; reconcile the saved operation')


def recover_save(repository: Path, request: dict) -> dict:
    """Recover a committed save without accepting a new submission."""
    return save(repository, request, recover_only=True)


def save(repository: Path, request: dict, *, recover_only: bool = False) -> dict:
    """Commit receipt and truthful pending state without interpreting an answer."""
    repository = repository.resolve()
    validate_request(repository, request)
    operation = _operation(request, 'save')
    with exclusive_lock(repository / '.git' / 'backlog-harness-provider.lock'):
        _require_primary_publication(repository)
        found = _find(repository, request, RECEIPT)
        if found:
            row = _receipt_row(request, found)
            # A committed SAVE can still own its journal after a crash. Finish
            # that exact phase before a later PUBLISH tries to use the journal.
            # Never confuse this cleanup with whether the input was persisted.
            if recovery_transaction.delivery_action_marker(repository, operation['operation_id']).exists():
                try:
                    _reconcile(repository, operation)
                except (OSError, ValueError, recovery_transaction.DeliveryActionOutcomeUnknown):
                    return _result(request, row, status='saved', processing='publication_pending',
                                   detail='Your input is saved. The processor must reconcile its receipt before assessment; do not resubmit.')
            return _saved_result(repository, request, row)
        if recover_only:
            raise ValueError('No committed human submission exists. Retry the same save.')
        _reconcile(repository, operation)
        found = _find(repository, request, RECEIPT)
        scope, row, text = _source(repository, request)
        if found:
            if found[0] != row['path']:
                raise ValueError('Submission receipt is not on its canonical Work Item')
            return _saved_result(repository, request, row)
        target = FileWorkItemProvider(repository).decision_target(row)
        if (target is None or target['observed'] != request['observed']
                or (row.get('user_action') or {}).get('resolved')
                or (request['decision']['kind'] == 'retry_blocked') != (row['stored_state'] == 'Blocked')):
            raise SubmissionRejected('The displayed decision changed; refresh before submitting')
        outcomes = {entry['request']['decision_id'] for entry in _records(text, OUTCOME)}
        if any(entry['request']['decision_id'] not in outcomes for entry in _records(text, RECEIPT)):
            raise SubmissionRejected('A saved answer is still being assessed; do not submit it again')
        receipt = {'protocol': PROTOCOL, 'schema_version': 1, 'request': request,
                   'binding': _binding(row, text),
                   'source_length': len(text.encode()),
                   'source_sha256': hashlib.sha256(text.encode()).hexdigest(),
                   'state': row['stored_state'], 'processing': 'pending_assessment',
                   'next_action': 'Assess this saved input, then conditionally publish its outcome.',
                   'owner': 'Harness decision processor',
                   'recorded_at': datetime.now(timezone.utc).isoformat()}
        _commit_action(repository, operation, {row['path']: (text + _section(RECEIPT, receipt)).encode()}, scope)
        found = _find(repository, request, RECEIPT)
        if found is None:
            raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed submission cannot be read back')
        return _saved_result(repository, request, _receipt_row(request, found))


def _saved_result(repository, request, row):
    outcome = _find(repository, request, OUTCOME)
    if outcome:
        row = _receipt_row(request, outcome)
        return _result(request, row, status='already_applied',
                       resolution=outcome[1]['resolution'], processing='processed',
                       detail='The saved answer already has a committed outcome.')
    pending = recovery_transaction.delivery_action_marker(
        repository, _operation(request, 'publish')['operation_id']).exists()
    if pending:
        return _result(request, row, status='saved', processing='publication_pending',
                       detail='Your input is saved. The processor must reconcile its interrupted outcome; do not resubmit.')
    return _result(request, row, status='saved', processing='pending_assessment',
                   detail='Your input is saved. Assessment is pending; no approval has been inferred.')


def assessment(repository: Path, request: dict) -> dict:
    """Return immutable committed evidence for a read-only Agent, without a gate."""
    repository = repository.resolve()
    validate_request(repository, request)
    found = _find(repository, request, RECEIPT)
    if not found:
        raise ValueError('No committed human submission exists')
    _, row, text = _source(repository, request)
    if found[0] != row['path']:
        raise ValueError('Submission receipt is not on its canonical Work Item')
    if _find(repository, request, OUTCOME):
        raise ValueError('This submission has already been processed')
    # The original decision remains pending after save. Exact question, candidate,
    # options and restrictions come from committed source, not a dashboard cache.
    target = FileWorkItemProvider(repository).decision_target(row)
    observed = request['observed']
    if (not target or _binding(row, text) != found[1]['binding']
            or hashlib.sha256(text.encode()[:found[1]['source_length']]).hexdigest() != found[1]['source_sha256']
            or any(target['observed'][key] != observed[key] for key in ('question', 'candidate'))
            or (row.get('user_action') or {}).get('resolved')
            or (request['decision']['kind'] == 'retry_blocked') != (row['stored_state'] == 'Blocked')):
        raise ValueError('The pending decision changed after the input was saved')
    return {'protocol': PROTOCOL, 'request': request, 'revision': row['revision'],
            'locator': row['path'], 'state': row['stored_state'], 'source': text}


def validate_proposal(request, proposal):
    if not isinstance(proposal, dict) or set(proposal) != {
            'decision_id', 'revision', 'action', 'reason', 'next_action'}:
        raise ValueError('Invalid semantic proposal fields')
    if any(not isinstance(value, str) or not value.strip() or len(value) > 8000
           for value in proposal.values()):
        raise ValueError('Semantic proposal fields require bounded text')
    if proposal['decision_id'] != request['decision_id']:
        raise ValueError('Semantic proposal belongs to another submission')
    permitted = {'allow': {'resume', 'needs_answer'}, 'answer': {'resume', 'hold', 'needs_answer'},
                 'cancel': {'cancel'}, 'retry_blocked': {'resume'}}[request['decision']['kind']]
    if proposal['action'] not in permitted:
        raise ValueError('Semantic proposal exceeds the submitted choice')


def reconcile(repository: Path, request: dict, proposal: dict) -> dict:
    """Prove an old proposal has no uncertain publication before reassessment."""
    repository = repository.resolve()
    validate_request(repository, request)
    validate_proposal(request, proposal)
    operation = _operation(request, 'publish', proposal)
    with exclusive_lock(repository / '.git' / 'backlog-harness-provider.lock'):
        _require_primary_publication(repository)
        _reconcile(repository, operation)
        previous = _find(repository, request, OUTCOME)
        if previous:
            if previous[1]['proposal'] != proposal:
                raise ValueError('A different assessment is already committed for this input')
            return {'publication': 'committed', 'result': _saved_result(
                repository, request, _receipt_row(request, previous))}
        if recovery_transaction.delivery_action_marker(repository, operation['operation_id']).exists():
            raise recovery_transaction.DeliveryActionOutcomeUnknown('Submission publication remains uncertain')
        return {'publication': 'not_published', 'evidence': assessment(repository, request)}


def _destination(row, state):
    path = Path(row['path'])
    if state == 'Holding':
        return f'backlog/holding/{path.name}'
    if state == 'Abandoned':
        group = {'Feature': 'features', 'Defect': 'defects', 'Analysis': 'analyses',
                 'Investigation': 'investigations'}[row['type']]
        return f'backlog/failed-backlog/{group}/{path.name}'
    if state != 'User Action Required' and path.parts[1] in {'user-action-required', 'blocked', 'holding'}:
        return str(Path(row['series']).parent / path.name) if row.get('series') else (
            f"backlog/{FOLLOWUP_FOLDERS[row['type']]}/{path.name}")
    return row['path']


def _supersede_section(text, title):
    """Rename real section headings while retaining literal question examples."""
    lines, fence = [], None
    for line in text.splitlines(keepends=True):
        marker = re.match(r'^\s{0,3}(`{3,}|~{3,})', line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif (token[0] == fence[0] and len(token) >= len(fence)
                  and not line[marker.end():].strip()):
                fence = None
        elif fence is None and re.fullmatch(r'## ' + re.escape(title) + r'[ \t]*(?:\n)?', line):
            line = line.replace('## ', '## Previous ', 1)
        lines.append(line)
    return ''.join(lines)


def publish(repository: Path, request: dict, proposal: dict) -> dict:
    """Conditionally apply a saved proposal; never call an Agent under this lock."""
    repository = repository.resolve()
    validate_request(repository, request)
    validate_proposal(request, proposal)
    operation = _operation(request, 'publish', proposal)
    with exclusive_lock(repository / '.git' / 'backlog-harness-provider.lock'):
        _require_primary_publication(repository)
        _reconcile(repository, operation)
        previous = _find(repository, request, OUTCOME)
        if previous:
            if previous[1]['proposal'] != proposal:
                raise ValueError('A different assessment is already committed for this input')
            return _saved_result(repository, request, _receipt_row(request, previous))
        evidence = assessment(repository, request)
        if evidence['revision'] != proposal['revision']:
            raise ValueError('The item changed during assessment; reassess the saved input')
        scope, row, text = _source(repository, request, dependencies=proposal['action'] == 'resume')
        if row['revision'] != proposal['revision']:
            raise ValueError('The item changed before publication; reassess the saved input')
        action = proposal['action']
        readiness = submission_readiness(scope, row['item_id']) if action == 'resume' else None
        state = readiness['state'] if readiness else {
            'hold': 'Holding', 'cancel': 'Abandoned', 'needs_answer': row['stored_state']}[action]
        resolution = 'none' if action == 'needs_answer' else {
            'allow': 'approved', 'answer': 'answered', 'cancel': 'cancelled',
            'retry_blocked': 'retry_requested'}[request['decision']['kind']]
        if action != 'needs_answer' and row['stored_state'] == 'User Action Required':
            question = _provider_context(text, 'User Action Required')[1]
            body = question_body(text, question)
            old = question.get('resolution') or ''
            updated, count = re.subn(r'(?m)^### Resolution[ \t]*\n\s*' + re.escape(old)
                                    + r'(?=\s*(?:^### |\Z))',
                                    '### Resolution\n\n' + resolution.capitalize() +
                                    ' by saved human submission ' + request['decision_id'] + '.', body)
            if count != 1 or text.count(body) != 1:
                raise ValueError('Cannot resolve the unique pending question without changing its scope')
            text = text.replace(body, updated, 1)
        target = _destination(row, state)
        if target != row['path'] and (repository / target).exists():
            raise ValueError('Submission destination is occupied')
        outcome = {'protocol': PROTOCOL, 'schema_version': 1, 'request': request,
                   'proposal': proposal, 'resolution': resolution, 'state': state,
                   'next_work': readiness, 'recorded_at': datetime.now(timezone.utc).isoformat()}
        text = _replace_status(text, state)
        # Keep previous disposition as history so the current next action is clear.
        text = _supersede_section(text, 'Lifecycle Disposition')
        reason = readiness['reason'] if readiness else proposal['reason']
        next_action = readiness['next_action'] if readiness and state != 'Ready' else proposal['next_action']
        # Proposal text is data. Keep it in JSON below so Markdown headings in a
        # model response cannot create a new question or lifecycle instruction.
        reason_line = ' '.join(reason.splitlines())
        action_line = ' '.join(next_action.splitlines())
        text += ('\n\n## Lifecycle Disposition\n\n' + f'State: {state}\n'
                 + f'Reason: {reason_line}\nDecision Owner: Human submission {request["decision_id"]}\n'
                 + f'Recorded At: {outcome["recorded_at"]}\nNext Action: {action_line}\n'
                 + 'Resume Condition: ' + ('The user chooses to resume this work.' if state == 'Holding'
                    else action_line) + '\nEvidence: Saved human submission ' + request['decision_id'] + '\n')
        if state == 'Blocked' and readiness:
            text = _supersede_section(text, 'Blocked Evidence')
            text += ('\n## Blocked Evidence\n\n' + f'Concrete Blocker: {reason_line}\n'
                     + 'Blocker Owner: Dev Backlog Coordinator\n'
                     + f'Next Action: {action_line}\n'
                     + 'Unblock Trigger: Repair the prerequisite and recheck the saved work.\n')
        text += _section(OUTCOME, outcome)
        writes = {target: text.encode()}
        if target != row['path']:
            writes[row['path']] = None
            if row.get('series'):
                links = recovery_transaction.series_link_change(
                    repository, repository / row['series'], repository / row['path'],
                    repository / target, recovery_transaction.git)
                for name, (before, after) in links.items():
                    scope['observations'][name] = before.encode()
                    writes[name] = after.encode()
        _commit_action(repository, operation, writes, scope)
        committed = _find(repository, request, OUTCOME)
        if committed is None:
            raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed assessment cannot be read back')
        row = _receipt_row(request, committed)
        return _result(request, row, status='applied', resolution=resolution, processing='processed',
                       detail='Your saved input was assessed and its outcome was committed.')
