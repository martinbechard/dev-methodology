"""Read-only, revision-bound excerpts from authoritative work-item records.

This projection quotes evidence; it never changes lifecycle or interprets an
approval, a planning estimate, or a historical verification as a new receipt.
"""
from __future__ import annotations

from .notifications import report_failure, resolve_failure

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import re
from urllib.parse import quote

from .provider import revision

TIME_FIELDS = {"blocked at", "recorded at", "accepted at", "reserved at", "completed at", "verified at", "started at"}
BLOCK_FIELDS = {
    "Cause": {"blocker", "concrete blocker", "exact blocker", "known blocker", "preventing cause"},
    "Blocked since": {"blocked at"},
    "Responsible owner": {"blocker owner", "recovery owner"},
    "Recovery item": {"recovery work item"},
    "Unblock condition": {"unblock trigger", "unblock condition", "observable unblock trigger"},
}
DELIVERY_FIELDS = {
    "Delivered scope": {"delivered scope", "delivery summary"},
    "Completed at": {"completed at"},
    "Delivery destination": {"delivery destination", "publication boundary", "publication"},
    "Accepted commit": {"accepted delivery commit"},
    "Candidate commit": {"accepted candidate commit", "accepted candidate", "accepted source candidate", "accepted source commit"},
    "Handoff commit": {"committed handoff", "pinned committed handoff", "accepted handoff"},
    "Integrated commit": {"integration commit", "delivery commit", "delivery tip", "observed main tip",
                          "observed delivery tip", "accepted source and main commit",
                          "integration commit and observed clean main tip", "integration commit and observed main",
                          "main integration", "direct-main integration"},
    "Artifacts": {"accepted artifact", "delivered artifacts", "delivered artifact", "changed paths"},
    "Independent review": {"independent review", "review result"},
    "Verification": {"verification", "independent verification", "independent verification result",
                     "integrated verification", "focused verification", "post-integration verification",
                     "source verification", "verification evidence", "pinned candidate verification"},
    "Delivery approval": {"delivery approval", "candidate-specific delivery approval"},
    "Delivery result": {"commit delivery result", "completion disposition", "delivery disposition", "delivery result", "outcome"},
    "Open gates": {"open questions", "open issues", "unresolved questions", "delivery blocker"},
    "Follow-on work and limitations": {"phase 2 decision", "limitations", "follow-on work", "coverage"},
}
EVIDENCE_FIELDS = set().union(*BLOCK_FIELDS.values(), *DELIVERY_FIELDS.values()) | TIME_FIELDS | {
    "transition", "reason", "outcome", "next action", "decision", "disposition", "unblock trigger",
    "preserved execution", "preserved evidence", "preserved state", "preserved candidate", "review result",
    "verification state", "safe-stop evidence", "coordination boundary", "main observation", "approval provenance",
    "independent evidence recovered", "verified checks include", "evidence", "owner", "next check", "revisit condition",
    "canonical task and conversation", "canonical codex task id", "canonical conversation id",
    "preserved canonical task and conversation", "canonical task", "canonical conversation", "claim", "released claim",
    "last verified at", "blocker verification", "verification result", "recorded last verified at",
    "work claim", "work claim release", "recovery route", "verification evidence",
    "estimated at", "estimate created at",
    "accepted source", "delivered outcome", "verified outcome",
}


def event_time(value):
    """Only a complete, timezone-qualified recorded instant establishes order."""
    instants = re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})(?=$|[\s`.,;])', value)
    if len(set(instants)) != 1 or not re.match(r'^\s*`?' + re.escape(instants[0]), value):
        return None
    cleaned = instants[0]
    try:
        parsed = datetime.fromisoformat(cleaned.replace('Z', '+00:00'))
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).isoformat()
    except ValueError:
        report_failure('file_provider_evidence.event_time', 'Work item evidence could not be read', 'Check the work item evidence before relying on its status.')
        pass
    return None


def event_day(value):
    """Return an exact valid calendar date without inventing a time of day."""
    match = re.fullmatch(r'\s*`?(\d{4}-\d{2}-\d{2})`?\.?\s*', value)
    if not match:
        return None
    try:
        datetime.strptime(match[1], '%Y-%m-%d')
    except ValueError:
        report_failure('file_provider_evidence.event_day', 'Work item evidence could not be read', 'Check the work item evidence before relying on its status.')
        return None
    return match[1]


def _sections(text):
    sections, current, fenced = [], None, None
    for line_number, line in enumerate(text.splitlines(), 1):
        fence = re.match(r'^\s{0,3}(`{3,}|~{3,})', line)
        if fence:
            if fenced is None:
                fenced = fence[1]
            elif fence[1][0] == fenced[0] and len(fence[1]) >= len(fenced) and not line[fence.end():].strip():
                fenced = None
            continue
        if fenced:
            continue
        heading = re.match(r'^#{2,6} (.+)', line)
        if heading:
            current = {"section": heading[1], "line": line_number, "fields": [], "paragraphs": []}
            sections.append(current)
        elif current is not None:
            match = re.match(r'^(?:[-*] )?(?:\*\*)?([A-Za-z][A-Za-z0-9 -]+):(?:\*\*)?\s*(.*)', line)
            if match:
                current['fields'].append({"label": match[1], "value": match[2], "line": line_number})
            elif line.startswith('  ') and current['fields']:
                current['fields'][-1]['value'] += ' ' + line.strip()
            elif line.strip() and not line.startswith('>'):
                current['paragraphs'].append({"value": line.strip(), "line": line_number})
    return sections


def _facts(sections, aliases):
    return [{**field, "section": section['section']} for section in sections
            for field in section['fields'] if field['label'].lower() in aliases]


def _groups(sections, specification):
    return {label: _facts(sections, aliases) for label, aliases in specification.items()}


COMMIT_ROLES = {"Accepted commit", "Candidate commit", "Handoff commit", "Integrated commit"}
COMMIT_PATTERN = re.compile(r'(?<![0-9a-f])[0-9a-f]{7,40}(?![0-9a-f])')


def _commit_facts(facts):
    """Keep each explicitly labelled commit binding distinct and source-bound."""
    projected = []
    for fact in facts:
        matches = COMMIT_PATTERN.findall(fact['value'])
        if not matches:
            projected.append(fact)
            continue
        combined_binding = (fact['label'].lower() == 'integration commit and observed clean main tip'
                            or re.search(r'\bobserved main tip:\s*`?[0-9a-f]{7,40}\b', fact['value'], re.I))
        selected = dict.fromkeys(matches if combined_binding else matches[:1])
        projected.extend({**fact, "value": match, "source_value": fact['value'], "source_label": fact['label']}
                         for match in selected)
    return projected


def _delivery_groups(sections):
    groups = _groups(sections, DELIVERY_FIELDS)
    for section in sections:
        # Recorded At is a completion time only when the same receipt records the transition.
        if (not _facts([section], {"completed at"})
                and any(re.match(r'^Running\s*->\s*(?:Completed|Awaiting acceptance)\b', fact['value'], re.I)
                        for fact in _facts([section], {"transition"}))):
            groups['Completed at'].extend(_facts([section], {"recorded at"}))
    for fact in groups['Completed at']:
        fact['display_time'] = event_time(fact['value']) or event_day(fact['value'])
    for role in COMMIT_ROLES:
        groups[role] = _commit_facts(groups[role])
    explicit_integration = [fact for fact in groups['Integrated commit']
                            if fact['label'].lower() != 'observed main tip']
    if explicit_integration:
        groups['Integrated commit'] = explicit_integration

    # Some terminal records use one field with explicit, embedded role labels.
    # Preserve the complete source value while projecting only named bindings.
    for section in sections:
        for field in section['fields']:
            if field['label'].lower() != 'accepted source':
                continue
            source_value = field['value']
            bindings = [
                ("Candidate commit", re.match(r'\s*`?([0-9a-f]{7,40})\b', source_value, re.I)),
                ("Handoff commit", re.search(r'\bCommitted handoff:\s*`?([0-9a-f]{7,40})\b', source_value, re.I)),
                ("Integrated commit", re.search(r'\bIntegration and observed main tip:\s*`?([0-9a-f]{7,40})\b', source_value, re.I)),
            ]
            for role, match in bindings:
                if match:
                    groups[role].append({**field, "label": role, "value": match[1].lower(),
                                         "source_label": field['label'], "source_value": source_value,
                                         "section": section['section']})
    return groups


def _fact(label, value, line):
    return {"label": label, "value": value, "line": line, "section": "LangGraph Execution Evidence"}


def _return_code(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _langgraph_terminal_deliveries(text, item_id):
    """Project only the established, item-bound terminal LangGraph receipt."""
    lines = text.splitlines()
    current_heading = None
    receipts = []
    index = 0
    while index < len(lines):
        heading = re.match(r'^#{2,6} (.+)', lines[index])
        if heading:
            current_heading = heading[1].strip()
            index += 1
            continue
        if (current_heading or '').lower() != 'langgraph execution evidence' or not re.match(r'^\s{0,3}`{3,}json\s*$', lines[index], re.I):
            index += 1
            continue
        fence_length = len(re.match(r'^\s{0,3}(`{3,})', lines[index])[1])
        json_line = index + 2
        index += 1
        payload_lines = []
        while index < len(lines) and not re.match(r'^\s{0,3}`{' + str(fence_length) + r',}\s*$', lines[index]):
            payload_lines.append(lines[index])
            index += 1
        if index >= len(lines):
            break
        index += 1
        try:
            payload = json.loads('\n'.join(payload_lines))
        except (TypeError, ValueError):
            report_failure('file_provider_evidence._langgraph_terminal_deliveries', 'Work item evidence could not be read', 'Check the work item evidence before relying on its status.')
            continue
        if not isinstance(payload, dict) or payload.get('transition') not in {'Running -> Completed', 'Running -> Awaiting acceptance'}:
            continue
        execution_id = payload.get('execution_id')
        if not isinstance(execution_id, str) or execution_id.rsplit('/', 1)[-1] != item_id:
            continue
        delivery = payload.get('delivery')
        if not isinstance(delivery, dict):
            continue

        groups = {label: [] for label in DELIVERY_FIELDS}
        issues = []
        recorded_at = payload.get('recorded_at')
        if isinstance(recorded_at, str):
            groups['Completed at'].append(_fact('Completed At', recorded_at, json_line))

        candidate = delivery.get('candidate_sha')
        integration = delivery.get('integration_sha')
        if isinstance(candidate, str) and re.fullmatch(r'[0-9a-f]{40}', candidate):
            groups['Candidate commit'].append(_fact('Candidate Commit', candidate, json_line))
        if isinstance(integration, str) and re.fullmatch(r'[0-9a-f]{40}', integration):
            groups['Integrated commit'].append(_fact('Integration Commit', integration, json_line))

        mapping = delivery.get('mapping')
        if isinstance(mapping, dict):
            source = mapping.get('source')
            target = mapping.get('target')
            if isinstance(candidate, str) and source != candidate:
                issues.append('Integrated commit: structured delivery mapping source does not match the recorded candidate commit.')
            if isinstance(integration, str) and target != integration:
                issues.append('Integrated commit: structured delivery mapping target does not match the recorded integration commit.')
            paths = mapping.get('paths')
            if isinstance(paths, list) and paths and all(isinstance(path, str) for path in paths):
                groups['Artifacts'].append(_fact('Delivered Artifacts', ', '.join(f'`{path}`' for path in paths), json_line))

        review = delivery.get('review')
        review_result = review.get('result') if isinstance(review, dict) else None
        review_verdict = review_result.get('verdict') if isinstance(review_result, dict) else None
        review_feedback = review_result.get('feedback') if isinstance(review_result, dict) else None
        if isinstance(review_verdict, str):
            review_value = review_verdict
            if isinstance(review_feedback, str) and review_feedback.strip():
                review_value += ' — ' + review_feedback.strip()
            groups['Independent review'].append(_fact('Independent Review', review_value, json_line))

        source_checks = delivery.get('source_checks')
        source_return = _return_code(source_checks.get('returncode')) if isinstance(source_checks, dict) else None
        tests = delivery.get('tests')
        matching_tests = ([test for test in tests if isinstance(test, dict) and test.get('item_id') == item_id]
                          if isinstance(tests, list) else [])
        test_returns = [_return_code(test.get('returncode')) for test in matching_tests]
        verdict = delivery.get('verdict')
        successful = (verdict == 'complete' and review_verdict == 'ACCEPT' and source_return == 0
                      and bool(matching_tests) and all(code == 0 for code in test_returns))
        verification_parts = [
            f'delivery verdict {verdict}' if isinstance(verdict, str) else 'delivery verdict missing',
            f'review verdict {review_verdict}' if isinstance(review_verdict, str) else 'review verdict missing',
            f'source checks returned {source_return}' if source_return is not None else 'source check result missing',
            (f'1 item-bound test returned {test_returns[0]}' if len(matching_tests) == 1
             else f'{len(matching_tests)} item-bound tests returned {test_returns}'),
        ]
        groups['Verification'].append(_fact('Verification', ('PASS' if successful else 'FAILED') + ' — ' + '; '.join(verification_parts), json_line))
        if isinstance(verdict, str):
            groups['Delivery result'].append(_fact('Delivery Result', verdict, json_line))

        fields = [fact for facts in groups.values() for fact in facts]
        record = {"section": "LangGraph Execution Evidence", "line": json_line, "fields": fields}
        at = event_time(recorded_at) if isinstance(recorded_at, str) else None
        receipts.append({"groups": groups, "issues": issues, "record": record,
                         "event": {**record, "at": at, "time_evidence": groups['Completed at'],
                                   "time_uncertainty": None if at else 'Event time missing or malformed; order unknown'}})
    return receipts


def _candidate_delivery_section(section):
    heading = section['section'].lower()
    return ('handoff' in heading and ('delivery' in heading or 'candidate' in heading)
            and not re.search(r'completed|terminal|main integration|main-branch delivery', heading))


def _terminal_delivery_section(section):
    heading = section['section'].lower()
    if re.search(r'audit|handoff|blocker|preparation|eligibility|recheck|reservation|running acceptance', heading):
        return False
    return bool(re.search(
        r'^(?:completed delivery(?: evidence)?(?:\s+[—-].*)?|terminal delivery evidence|terminal completion evidence|'
        r'delivery completion(?:\s+[—-].*)?|terminal (?:delivery|completion) reconciliation(?:\s+[—-].*)?|published merge delivery|'
        r'completion evidence(?:\s+[—-].*)?|delivery evidence(?:\s+[—-].*)?|crisis completion(?: evidence)?|'
        r'main(?:-branch)? delivery and terminal reconciliation|main integration and terminal reconciliation|'
        r'verified main delivery and terminal reconciliation|completed main(?:-branch)? delivery(?:\s+[—-].*)?|'
        r'provider completed delivery|delivered work lifecycle reconciliation|completion and archive evidence|'
        r'terminal delivery(?:\s+[—-].*)?|terminal completion(?:\s+[—-].*)?|completion outcome|'
        r'completed delivery(?:\s+[—-].*)?|verified (?:main )?delivery|delivery and terminal completion)$', heading))


def recorded_completion_time(text):
    """Read a non-conflicting completion instant from terminal evidence."""
    facts = _facts(
        [section for section in _sections(text) if _terminal_delivery_section(section)],
        {"completed at"},
    )
    values = {event_time(fact["value"]) for fact in facts}
    return next(iter(values)) if len(values) == 1 else None


def _observed_problem(value):
    """Recognize conservative observations, not instructions or implementation notes."""
    value = value.strip(' \t-•“”"')
    if (re.search(r'\b(?:should|must|will|shall|would|could|needs? to)\b', value, re.I)
            or re.search(r'\b(?:is|are|was|were)\s+(?:to|intended to|planned to)\b', value, re.I)
            or re.search(r'\b(?:verification|tests?|implementation|stylesheet|commit|proposal|plan|goal|requirements?|request|task)\b|https?://|\w+\.py\b', value, re.I)):
        return False
    # A temporal observation or a declarative failure describes existing behavior.
    # Imperatives such as "Fix the field that was hidden" cannot pass this boundary.
    return bool(re.match(r'(?:(?:currently|previously),?\s+)?(?:the|this|these|users?)\b', value, re.I)
                and ((re.search(r'\b(?:current|currently|previously)\b', value, re.I)
                      and re.search(r'\b(?:looks?|appears?|shows?|displays?|remains?|remained|is|are|was|were|has|have|had|fails?|failed)\b', value, re.I))
                     or re.search(r'\b(?:used to|no longer)\b', value, re.I)
                     or re.search(r'\b(?:is|are|was|were|remains?|remained|looks?|shows?)\s+(?:\w+\s+){0,3}'
                                  r'(?:hidden|missing|wrong|incorrect|stale|empty|unavailable|broken|odd)\b', value, re.I)))


def _fallback_problem(excerpts):
    """Return one exact source span; prefer a concise Summary over duplicated reports."""
    for heading in ('summary', 'source evidence'):
        for fact in excerpts({heading}):
            # Keep a reporter's multi-sentence quotation intact; exclude adjacent
            # screenshot timestamps and implementation diagnosis from the excerpt.
            quote = re.search(r'\breported\b[^“"]*([“"])(.+?)[”"]', fact['value'], re.I)
            if quote:
                value = fact['value'][quote.start(1):quote.end()]
                if _observed_problem(value):
                    return [{**fact, 'value': value}]
                continue
            for sentence in re.split(r'(?<=[.!?])\s+', fact['value']):
                if _observed_problem(sentence):
                    return [{**fact, 'value': sentence}]
    return []


def _acceptance_context(sections, deliveries):
    """Keep requested intent separate from explicit delivered behavior and checks."""
    def excerpts(names):
        facts = []
        for section in sections:
            if section['section'].lower() not in names:
                continue
            rows = [*section['paragraphs'], *[
                {**field, 'value': f"{field['label']}: {field['value']}"}
                for field in section['fields']]]
            facts.extend({**row, 'section': section['section']}
                         for row in sorted(rows, key=lambda row: row['line']) if row['value'].strip())
        return facts

    return {
        'problem': excerpts({'context', 'problem', 'problem statement'}) or _fallback_problem(excerpts),
        'delivered_change': (_facts(deliveries, {'delivered scope', 'delivery summary', 'delivered behavior', 'scope proof'})
                             or excerpts({'delivery association reconciliation'})),
        'checks': excerpts({'acceptance criteria'}),
        'evidence': (_facts(deliveries, DELIVERY_FIELDS['Verification'] | {'evidence'})
                     or excerpts({'verified delivery'})),
        'requirements': excerpts({'requirements'}),
    }


def _delivery_outcomes(text, item, deliveries, delivery):
    """Quote outcomes, never infer delivered behavior from the proposed scope."""
    if item.get('stored_state') not in {'Awaiting acceptance', 'Completed', 'Accepted'}:
        return []
    explicit = [fact for fact in delivery['Delivered scope'] if fact['value'].strip()]
    if explicit:
        return explicit

    from .file_provider_activity import provider_updates

    updates, errors = provider_updates(text, item.get('item_id'), with_locations=True)
    if errors:
        updates = []  # An incomplete or conflicting activity history cannot establish the final account.
    completed = [(event, line) for event, line in updates if event['kind'] == 'update'
                 and event['disposition'] == 'completed' and event['verified_outcome']]
    if completed:
        def instant(event):
            return datetime.fromisoformat(event['occurred_at'].replace('Z', '+00:00'))
        latest = max(instant(event) for event, _ in completed)
        # Equal timestamps remain equally authoritative; file order is not a tie breaker.
        return [{"label": "Verified outcome", "value": event['verified_outcome'],
                 "section": "Activity Update", "event_id": event['event_id'],
                 "recorded_at": event['occurred_at'], "evidence": event['evidence'],
                 "line": line}
                for event, line in completed if instant(event) == latest]

    return [fact for fact in _facts(deliveries, {'delivered outcome', 'verified outcome', 'outcome'})
            if fact['value'].strip()]


def _recorded_failure(value):
    return bool(re.match(r'^\s*`?(?:fail(?:ed|ure)?|rejected|pending|unresolved|blocked)\b', value, re.I))


def _recorded_open_gate(value):
    if re.match(r'^\s*`?(?:none\b|no\b)', value, re.I):
        return False
    return bool(re.match(r'^\s*`?(?:awaiting|required|pending|rejected|unresolved|blocked)\b', value, re.I))


def _commit_bindings(facts):
    return {match.lower() for fact in facts for match in COMMIT_PATTERN.findall(fact['value'])}


def document_text(repository: Path, name: str) -> str | None:
    """Read only bounded, repository-contained documents recorded as artifacts."""
    import os
    import stat

    relative = Path(name)
    if (relative.is_absolute() or '..' in relative.parts or not relative.parts
            or relative.suffix not in {'.md', '.html'}
            or os.open not in os.supports_dir_fd or not hasattr(os, 'O_NOFOLLOW')):
        return None
    directory_fd = None
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW
        directory_fd = os.open(repository, flags | os.O_DIRECTORY)
        for part in relative.parts[:-1]:
            child_fd = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child_fd
        # Open relative to the verified directory, then inspect this same descriptor.
        # NONBLOCK prevents a substituted FIFO from hanging before the type check.
        fd = os.open(relative.name, flags | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1_000_000:
                return None
            content = stream.read(1_000_001)
        return content.decode('utf-8') if len(content) <= 1_000_000 else None
    except (OSError, UnicodeError):
        return None
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def project_source(repository: Path, item: dict, items: list[dict], observed_at: str) -> dict:
    """Bind excerpts to the inventory revision, retaining duplicates and conflicts."""
    result = {"provider_revision": item.get('revision'), "observed_at": observed_at,
              "authority": "Details from the work item record. The dashboard has not checked delivery or rechecked blockers.",
              "last_verified_at": None, "gaps": [], "coverage_gaps": [], "issues": [],
              "sections": [], "events": [], "estimates": [], "links": []}
    relative = item.get('path', '')
    path = repository / relative
    reason = 'source_unsafe'
    context = {'item_id': item.get('item_id'), 'provider_revision': item.get('revision')}
    try:
        if not relative or Path(relative).is_absolute() or path.is_symlink() or not path.resolve().is_relative_to(repository.resolve()) or path.stat().st_size > 1_000_000:
            raise ValueError('Unsafe or oversized source')
        reason = 'source_unavailable'
        content = path.read_bytes()
        context['observed_revision'] = revision(relative, content)
        if context['observed_revision'] != item.get('revision'):
            reason = 'provider_revision_changed'
            raise ValueError('Source revision changed since inventory')
        reason = 'malformed_data'
        text = content.decode('utf-8')
    except (OSError, ValueError, UnicodeError) as error:
        if isinstance(error, FileNotFoundError):
            reason = 'source_missing'
        elif isinstance(error, OSError):
            reason = 'source_unavailable'
        report_failure('file_provider_evidence.project_source', 'Work item evidence could not be read', 'Refresh the record. If it remains unavailable, check its provider source.', reason_code=reason, context=context)
        message = 'The work item could not be read or changed since it was loaded. Refresh to see the latest record.'
        result['coverage_gaps'].append(message)
        result['gaps'].append(message)
        return result
    resolve_failure('file_provider_evidence.project_source', item_id=item.get('item_id'))
    result['record_location'] = relative
    result['acceptance'] = item.get('acceptance')
    result['delivery_satisfied'] = item.get('delivery_satisfied', False)
    result['historical_delivery'] = item.get('historical_delivery', False)
    sections = _sections(text)
    for section in sections:
        fields = [field for field in section['fields'] if field['label'].lower() in EVIDENCE_FIELDS]
        if re.search(r'completion.*audit|verification audit', section['section'], re.I):
            fields.extend({"label": "Audit narrative", **paragraph} for paragraph in section['paragraphs'])
        if fields:
            record = {"section": section['section'], "line": section['line'], "fields": fields}
            result['sections'].append(record)
            times = [field for field in fields if field['label'].lower() in TIME_FIELDS]
            instants = [event_time(field['value']) for field in times]
            distinct = set(instants)
            at = instants[0] if len(distinct) == 1 and None not in distinct else None
            days = {event_day(field['value']) for field in times}
            day_precision = next(iter(days)) if len(days) == 1 and None not in days and all(instant is None for instant in instants) else None
            if times or any(field['label'].lower() in {'transition', 'outcome', 'decision', 'disposition', 'review result'} for field in fields):
                result['events'].append({**record, "at": at, "time_evidence": times,
                                         "time_uncertainty": (None if at else
                                                              f'Recorded at day precision ({day_precision}); intra-day order unknown'
                                                              if day_precision else
                                                              'Event time missing, malformed or conflicting; order unknown')})
        estimate_dates = {event_time(field['value']) for field in section['fields'] if field['label'].lower() in {'estimated at', 'estimate created at'}}
        estimated_at = next(iter(estimate_dates)) if len(estimate_dates) == 1 and None not in estimate_dates else None
        for paragraph in section['paragraphs']:
            if re.search(r'\bestimat(?:e[ds]?|ion)\b', paragraph['value'], re.I) and re.search(r'\b(tokens?|hours?|turns?|complexity)\b', paragraph['value'], re.I):
                result['estimates'].append({**paragraph, "section": section['section'], "estimated_at": estimated_at,
                                            "scope": "Original planning estimate, not measured usage",
                                            "time_evidence": [field for field in section["fields"] if field["label"].lower() in {"estimated at", "estimate created at"}]})
    blockers = [section for section in sections if re.search(r'blocked evidence|\bblocker$', section['section'], re.I)]
    result['blocker'] = _groups(blockers, BLOCK_FIELDS)
    deliveries = [section for section in sections if _terminal_delivery_section(section)]
    result['acceptance_context'] = _acceptance_context(sections, deliveries)
    candidate_deliveries = [section for section in sections if _candidate_delivery_section(section)]
    result['delivery'] = _delivery_groups(deliveries)
    result['candidate_delivery'] = _delivery_groups(candidate_deliveries)
    for receipt in _langgraph_terminal_deliveries(text, item.get('item_id')):
        for label, facts in receipt['groups'].items():
            result['delivery'][label].extend(facts)
        result['sections'].append(receipt['record'])
        result['events'].append(receipt['event'])
        result['issues'].extend(receipt['issues'])
        result['gaps'].extend(receipt['issues'])
    result['delivery_outcomes'] = _delivery_outcomes(text, item, deliveries, result['delivery'])
    result['audits'] = [record for record in result['sections'] if re.search(r'completion.*audit|verification audit', record['section'], re.I)]
    result['blocker_verifications'] = []
    causes = {fact['value'].strip(' `.') for fact in result['blocker']['Cause'] if fact['value'].strip(' `.')}
    for section in sections:
        if section['section'].lower() != 'blocker verification':
            continue
        verification = _groups([section], {'cause': BLOCK_FIELDS['Cause'], 'at': {'verified at', 'last verified at'},
                                            'result': {'verification result'}, 'evidence': {'verification evidence'}})
        dates = {event_time(fact['value']) for fact in verification['at']}
        outcomes = {fact['value'].strip(' `.').lower() for fact in verification['result']}
        matches = len(causes) == 1 and {fact['value'].strip(' `.') for fact in verification['cause']} == causes
        qualifying = (matches and len(dates) == 1 and None not in dates and len(outcomes) == 1
                      and outcomes <= {'confirmed persists', 'resolved'}
                      and any(fact['value'].strip() for fact in verification['evidence']))
        result['blocker_verifications'].append({'section': section['section'], 'line': section['line'],
            'facts': verification, 'qualifying': qualifying, 'at': next(iter(dates)) if qualifying else None})
    verified = [entry['at'] for entry in result['blocker_verifications'] if entry['qualifying']]
    result['last_verified_at'] = max(verified) if verified else None
    result['identities'] = _facts(sections, {field for field in EVIDENCE_FIELDS if 'canonical' in field} | {'preserved execution'})
    for group_name in ('blocker', 'delivery'):
        delivered = item.get('delivery_satisfied', item.get('stored_state') in {'Awaiting acceptance', 'Completed', 'Accepted'})
        required = (item.get('stored_state') == 'Blocked' if group_name == 'blocker' else
                    delivered is True and not item.get('historical_delivery'))
        for label, facts in result[group_name].items():
            delivery_required = group_name != 'delivery' or label in {'Completed at', 'Integrated commit', 'Verification'}
            legacy_integrated = group_name == 'delivery' and label == 'Integrated commit' and result['delivery']['Accepted commit']
            if required and delivery_required and not legacy_integrated and (not facts or any(not fact['value'].strip(' `*.') for fact in facts)):
                message = f'{label}: not recorded in recognized {group_name} evidence fields.'
                result['coverage_gaps'].append(message)
                result['gaps'].append(message)
            if required and label in COMMIT_ROLES:
                bindings = _commit_bindings(facts)
                if len(bindings) > 1:
                    message = f'{label}: multiple recorded commit bindings; inspect source context. No value selected as authoritative.'
                    result['issues'].append(message)
                    result['gaps'].append(message)
            elif (required and label not in {'Follow-on work and limitations', 'Artifacts', 'Open gates',
                                             'Verification', 'Independent review', 'Delivery result'}
                  and len({fact['value'] for fact in facts}) > 1):
                message = f'{label}: multiple recorded values; inspect dated sources. No value selected as authoritative.'
                result['issues'].append(message)
                result['gaps'].append(message)
            if (required and label in {'Blocked since', 'Completed at'}
                    and any(event_time(fact['value']) is None and event_day(fact['value']) is None for fact in facts)):
                message = f'{label}: malformed or ambiguous recorded time.'
                result['issues'].append(message)
                result['gaps'].append(message)
    delivered_state = (item.get('delivery_satisfied', item.get('stored_state') in {'Awaiting acceptance', 'Completed', 'Accepted'}) is True
                       and not item.get('historical_delivery'))
    if delivered_state and any(_recorded_failure(fact['value']) for fact in result['delivery']['Verification']):
        message = 'Verification: recorded terminal result is not successful; inspect source context.'
        result['issues'].append(message)
        result['gaps'].append(message)
    if delivered_state and any(_recorded_failure(fact['value']) for fact in result['delivery']['Independent review']):
        message = 'Independent review: recorded terminal result is not successful; inspect source context.'
        result['issues'].append(message)
        result['gaps'].append(message)
    if delivered_state and any(_recorded_failure(fact['value']) for fact in result['delivery']['Delivery result']):
        message = 'Delivery result: recorded terminal result is not successful; inspect source context.'
        result['issues'].append(message)
        result['gaps'].append(message)
    if delivered_state and any(_recorded_open_gate(fact['value']) for fact in result['delivery']['Delivery approval']):
        message = 'Delivery approval: unresolved requirement is explicitly recorded; inspect source context.'
        result['issues'].append(message)
        result['gaps'].append(message)
    if delivered_state and any(_recorded_open_gate(fact['value']) for fact in result['delivery']['Open gates']):
        message = 'Open gates: unresolved requirement is explicitly recorded; inspect source context.'
        result['issues'].append(message)
        result['gaps'].append(message)
    # Resolve by exact stable identity, not an old folder location. Ambiguity stays visible.
    identities = Counter(row.get('item_id') for row in items)
    result['recovery_links'] = []
    for fact in result['blocker']['Recovery item']:
        value = fact['value'].strip().strip('`').removesuffix('.').strip('`')
        matching = [key for key in identities if key and re.search(r'(?<![\w-])' + re.escape(key) + r'(?![\w-])', value)]
        resolved = len(matching) == 1 and identities[matching[0]] == 1
        result['recovery_links'].append({**fact, 'item_id': matching[0] if resolved else None,
                                         'resolution': 'Resolved by stable Work Item ID' if resolved else 'Missing or ambiguous recovery target'})
    # Artifact references come only from explicitly recorded delivery fields.
    audit_facts = [[{**field, "section": audit['section']} for field in audit['fields']]
                   for audit in result['audits']]
    linked = set()
    for facts in [*result['delivery'].values(), *result['candidate_delivery'].values(), *audit_facts]:
        for fact in facts:
            for match in re.finditer(r'(?<![\w/])((?:design|docs|skills|scripts)/[^\s`<>;)]+\.(?:md|html|py|json))', fact['value']):
                name = match[1]
                reference = 'artifact:' + hashlib.sha256((item['item_id'] + '\0' + name).encode()).hexdigest()
                if reference in linked:
                    continue
                linked.add(reference)
                target = repository / name
                safe = not target.is_symlink() and target.resolve().is_relative_to(repository.resolve())
                result['links'].append({"artifact": name, "exists": safe and target.is_file(),
                                        "preview_available": document_text(repository, name) is not None,
                                        "reference": reference,
                                        "section": fact['section'], "line": fact['line']})
    counts = Counter(event['at'] for event in result['events'] if event['at'])
    for event in result['events']:
        if event['at'] and counts[event['at']] > 1:
            event['time_uncertainty'] = 'Equal event timestamps; relative order unknown'
    result['events'].sort(key=lambda event: (event['at'] is None, -(datetime.fromisoformat(event['at']).timestamp()) if event['at'] else 0))
    dated = [event for event in result['events'] if event['at']]
    result['latest_events'] = [event for event in dated if event['at'] == dated[0]['at']] if dated else []
    for key in ('gaps', 'coverage_gaps', 'issues'):
        result[key] = list(dict.fromkeys(result[key]))
    return result


def artifact_detail(snapshot, reference, item_id, repository, public):
    """Open a disclosed artifact reference and report exact current/accepted bindings."""
    import subprocess

    for item in snapshot.get('items', []):
        if item_id and item['item_id'] != item_id:
            continue
        source = item.get('source_evidence', {})
        for link in source.get('links', []):
            if link['reference'] != reference:
                continue
            target = repository / link['artifact']
            checks = {"artifact": link['artifact'], "checked_at": datetime.now(timezone.utc).isoformat(),
                      "scope": "Read-only current artifact and recorded accepted-commit lookup; not an acceptance review"}
            checks['document_text'] = document_text(repository, link['artifact'])
            try:
                if target.is_symlink() or not target.resolve().is_relative_to(repository.resolve()) or target.stat().st_size > 1_000_000:
                    raise ValueError('Unsafe or oversized artifact')
                content = target.read_bytes()
                checks['current_sha256'] = hashlib.sha256(content).hexdigest()
                # Only supported documents get a plain-text preview; never execute HTML.
            except (OSError, ValueError, UnicodeError):
                report_failure('file_provider_evidence.artifact_detail', 'Work item evidence could not be read', 'Check the work item evidence before relying on its status.')
                content = None
                checks['gap'] = 'The file is missing, unreadable, or outside the allowed location'
            commits = set()
            delivery = source.get('delivery', {})
            candidate_delivery = source.get('candidate_delivery', {})
            binding_facts = delivery.get('Integrated commit', [])
            if not binding_facts:
                binding_facts = delivery.get('Accepted commit', [])
            if not binding_facts:
                binding_facts = candidate_delivery.get('Candidate commit', [])
            for fact in binding_facts:
                commits.update(re.findall(r'\b[0-9a-f]{40}\b', fact['value']))
            remote_base = None
            try:
                remote = subprocess.run(['git', '-C', str(repository), 'remote', 'get-url', 'origin'],
                                        capture_output=True, text=True, timeout=5, check=False)
                match = re.fullmatch(r'(?:git@github\.com:|https://github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?', remote.stdout.strip())
                if remote.returncode == 0 and match:
                    remote_base = 'https://github.com/' + match[1]
            except (OSError, subprocess.TimeoutExpired):
                report_failure('file_provider_evidence.artifact_detail', 'Work item evidence could not be read', 'Check the work item evidence before relying on its status.')
                pass
            checks['accepted_bindings'] = []
            for commit in sorted(commits):
                try:
                    result = subprocess.run(['git', '-C', str(repository), 'show', commit + ':' + link['artifact']],
                                            capture_output=True, timeout=5, check=False)
                    checks['accepted_bindings'].append({"commit": commit, "available": result.returncode == 0,
                        "current_matches_accepted": result.stdout == content if result.returncode == 0 and content is not None else None,
                        "accepted_sha256": hashlib.sha256(result.stdout).hexdigest() if result.returncode == 0 else None,
                        "artifact_url": remote_base + '/blob/' + commit + '/' + quote(link['artifact'], safe='/') if remote_base else None})
                except (OSError, subprocess.TimeoutExpired):
                    report_failure('file_provider_evidence.artifact_detail', 'Work item evidence could not be read', 'Check the work item evidence before relying on its status.')
                    checks['accepted_bindings'].append({"commit": commit, "available": None})
            if not remote_base:
                checks['link_gap'] = 'No supported repository link is configured, so this dashboard cannot open the file.'
            return {"reference": reference, "item_id": item['item_id'], "kind": "artifact",
                    "title": "Recorded delivery artifact", "content": public(checks),
                    "coverage": "A missing or changed file does not automatically change the work item status."}
    return None
