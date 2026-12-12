"""Explicit resumption restrictions and current human questions stay distinct."""
from codex_backlog.provider import _provider_context, _resumption_context


def test_resumption_is_observational_and_state_bound():
    body = '''## Lifecycle Disposition
- State: Ready
- Reason: Preserve the existing execution.
- Next Action: Reconcile the continuation.
- Resume Condition: A separate decision must reserve the same preserved execution.
'''
    assert _resumption_context(body, 'Ready')['next_action'].startswith('A separate decision')
    assert _resumption_context(body, 'Completed') is None
    assert _resumption_context('## Notes\nThis previously needed resumption.', 'Ready') is None


def test_reopened_scope_preserves_explicit_identity_restriction():
    body = '''## Completion Audit and Same-Item Reopening
- Confirmed Outstanding Scope: Correct the role definitions.
- Next Step: Reconcile the canonical execution. Reopening does not authorize a new runtime identity.
'''
    assert _resumption_context(body, 'Ready')['reason'] == 'Correct the role definitions.'


def test_explicit_question_formats_and_no_historical_question_mining():
    for section, content in [
        ('Pending User Question', 'May the browser check continue?'),
        ('Pending Preparation Question', 'Which requirements govern this work?'),
        ('Authorized User Action Required — 2026-10-01', 'Which endpoint is authorized?'),
        ('User Action Required', 'Question: Can you enable the required service?'),
    ]:
        body = f'## {section}\n\n{content}\n'
        assert _provider_context(body, 'User Action Required')[1]['question'].endswith('?')
        assert _provider_context(body, 'Completed')[1] is None
    assert _provider_context('## Open Questions\n\nAn old design question?', 'User Action Required')[1] is None


def test_new_disposition_does_not_revive_old_reopening_restriction():
    body = '''## Completion Audit and Same-Item Reopening
- Next Step: Reopening does not authorize a new runtime identity.

## Lifecycle Disposition
- State: Ready
- Reason: Resumption reconciled.
- Next Action: Proceed through ordinary scheduling.
'''
    assert _resumption_context(body, 'Ready') is None
