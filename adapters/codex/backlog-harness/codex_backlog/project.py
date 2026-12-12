# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Modified with AI assistance.
# Responsibility: Coordinates authoritative file lifecycle and tested local-primary delivery.
# Governing design: design/work-item-provider-and-completion-contracts.md

"""Coordinator-authorized file lifecycle and tested local-primary delivery.

The file backlog stays authoritative. Receipts are recovery evidence, never a
replacement queue; an interrupted effect freezes the ledger for reconciliation.
"""

from .notifications import report_failure
from contextlib import ExitStack, contextmanager
from dataclasses import replace
import threading
from uuid import uuid4
from datetime import datetime, timezone
import hashlib
import json
import os
import posixpath
import tempfile
from urllib.parse import quote
from pathlib import Path, PurePosixPath
import re
import subprocess

import yaml

from .contracts import HarnessConfig, ItemRequest
from .delivery_acceptance import (
    DELIVERY_ACTION_PROTOCOL,
    canonical_json_bytes,
    project_delivery_acceptance,
    validate_delivery_action_request,
)
from .effects import EffectLedger
from .provider import completed_series_index, inventory, observe_submission_scope, revision, series_members, submission_readiness
from .recovery import RecoveryPolicy, MUTATING
from . import recovery_transaction
from .workspace import Workspaces, component, exclusive_lock, git


DELIVERY_ACTION_RESULTS = {
    'accept_delivery': ('accepted', 'Completed'),
    'request_changes': ('changes_requested', 'Ready'),
    'create_followup': ('followup_created', None),
}
FOLLOWUP_FOLDERS = {
    'Feature': 'feature-backlog',
    'Defect': 'defect-backlog',
    'Analysis': 'analysis-backlog',
    'Investigation': 'investigation-backlog',
}

def _delivery_result(request: dict, *, status: str, persisted, detail: str,
                     resolution='none', state='', revision_value='', locator=None,
                     created_item=None) -> dict:
    return {
        'status': status,
        'decision_id': request.get('decision_id', ''),
        'item_id': request.get('item_id', ''),
        'persisted': persisted,
        'resolution': resolution,
        'state': state,
        'revision': revision_value,
        'workspace': request.get('workspace', ''),
        'locator': locator if locator is not None else (request.get('observed') or {}).get('locator', ''),
        'detail': detail,
        'protocol': DELIVERY_ACTION_PROTOCOL,
        'operation_id': request.get('operation_id', ''),
        'created_item': created_item,
    }


def _validate_delivery_action(repository: Path, request: dict) -> None:
    validate_delivery_action_request(request)
    if request['project'] != str(repository) or request['workspace'] != str(repository):
        raise ValueError('Delivery action identity differs from the provider')


def _receipt_sections(text: str) -> list[dict]:
    return project_delivery_acceptance(text)[1]


def _committed_provider_markdown(repository: Path, operation_id: str):
    """Search committed receipts once, then read only matching immutable blobs."""
    observed = git(repository, 'rev-parse', '--verify', 'HEAD', check=False)
    if observed.returncode:
        raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed provider revision cannot be read')
    head = observed.stdout.strip()
    listed = git(repository, 'grep', '--null', '--files-with-matches', '--fixed-strings',
                 '-e', operation_id, head, '--', 'backlog', check=False)
    if listed.returncode not in {0, 1}:
        raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed provider inventory cannot be read')
    prefix = head + ':'
    for match in sorted(filter(None, listed.stdout.split('\0'))):
        if not match.startswith(prefix):
            raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed provider search returned an invalid path')
        relative = match[len(prefix):]
        if not relative.endswith('.md'):
            continue
        shown = git(repository, 'show', f'{head}:{relative}', check=False)
        if shown.returncode:
            raise recovery_transaction.DeliveryActionOutcomeUnknown(f'Committed provider record cannot be read: {relative}')
        yield Path(relative), shown.stdout


def _find_action_receipt(repository: Path, operation_id: str) -> list[tuple[Path, dict]]:
    found = []
    for path, text in _committed_provider_markdown(repository, operation_id):
        if operation_id not in text:
            continue
        try:
            receipts = _receipt_sections(text)
        except (ValueError, json.JSONDecodeError):
            continue
        found.extend((path, receipt) for receipt in receipts
                     if receipt.get('operation_id') == operation_id)
    return found


def _require_primary_publication(repository: Path) -> None:
    project = yaml.safe_load((repository / 'PROJECT.yaml').read_text()) or {}
    configured = project.get('workflow_selection', {}).get('canonical_primary_branch')
    branch = git(repository, 'symbolic-ref', '--short', 'HEAD', check=False).stdout.strip()
    if configured not in {'main', 'master'} or branch != configured:
        raise ValueError('Delivery actions require the configured canonical primary attached branch')


def _replace_status(text: str, state: str) -> str:
    updated, count = re.subn(r'(?m)^Status: [^\r\n]+$', 'Status: ' + state, text, count=1)
    if count != 1:
        raise ValueError('Provider header must contain one Status field')
    return updated


def _replace_series(text: str, series: str) -> str:
    updated, count = re.subn(r'(?m)^Series: [^\r\n]+$', 'Series: ' + series, text, count=1)
    if count != 1:
        raise ValueError('Series member must contain one Series field')
    return updated


def _rewrite_series_links(text: str, index_path: str, locators: dict[str, str]) -> str:
    seen = set()

    def replace(match):
        item_id = PurePosixPath(match.group(2)).stem
        locator = locators.get(item_id)
        if locator is None:
            return match.group(0)
        seen.add(item_id)
        parent = PurePosixPath(index_path).parent.as_posix()
        target = posixpath.relpath(locator, parent)
        return match.group(1) + target + match.group(3)

    updated = re.sub(
        r'(?m)^(\d+\.\s+\[[^]]+\]\()([^)]+\.md)(\).*)$', replace, text,
    )
    if seen != set(locators):
        raise ValueError('Series index does not contain every required member')
    return updated


def _committed_text(repository: Path, relative: str) -> str:
    shown = git(repository, 'show', f'HEAD:{relative}', check=False)
    if shown.returncode:
        raise ValueError(f'Committed provider path is unavailable: {relative}')
    return shown.stdout


def _series_acceptance_writes(repository: Path, snapshot: dict, source: dict,
                               target: str, data: bytes) -> dict[str, bytes | None]:
    writes = {source['path']: None, target: data}
    series = source.get('series')
    if not series:
        return writes
    archived_series = completed_series_index(series).as_posix()
    index_text = _committed_text(repository, series)
    rows = {row['item_id']: row for row in snapshot['items'] if row.get('series') == series}
    for link in series_members(index_text, set(rows)):
        member = rows[PurePosixPath(link).stem]
        if posixpath.normpath(posixpath.join(posixpath.dirname(series), link)) != member['path']:
            raise ValueError('Series index link differs from the current member path')
    complete = all(
        item_id == source['item_id']
        or row['stored_state'] in {'Accepted', 'Abandoned'}
        or (row['stored_state'] == 'Completed' and not row['active']
            and (row.get('historical_delivery') or (row.get('acceptance') or {}).get('state') == 'accepted'))
        for item_id, row in rows.items()
    )
    locators = {
        item_id: target if item_id == source['item_id'] else row['path']
        for item_id, row in rows.items()
    }
    if not complete:
        writes[series] = _rewrite_series_links(index_text, series, locators).encode()
        return writes
    archived_path = repository / archived_series
    if archived_path.exists() or archived_path.is_symlink():
        raise ValueError('Acceptance series archive destination already exists')
    writes[target] = _replace_series(data.decode(), archived_series).encode()
    for item_id, row in rows.items():
        if item_id == source['item_id'] or row['historical_delivery']:
            continue
        writes[row['path']] = _replace_series(
            _committed_text(repository, row['path']), archived_series,
        ).encode()
    writes[series] = None
    writes[archived_series] = _rewrite_series_links(
        index_text, archived_series, locators,
    ).encode()
    return writes


def _receipt_text(request: dict, result: dict) -> str:
    receipt = {
        'schema_version': 1,
        'protocol': DELIVERY_ACTION_PROTOCOL,
        'operation_id': request['operation_id'],
        'decision_id': request['decision_id'],
        'request': request,
        'result': result,
    }
    return '\n\n## Delivery Action Receipt\n\n```json\n' + json.dumps(
        receipt, sort_keys=True, ensure_ascii=False, separators=(',', ':')
    ) + '\n```\n'


def _commit_action(repository: Path, request: dict, writes: dict[str, bytes | None], scope: dict) -> None:
    message = f"{request['item_id']}: {request['decision']['kind']}"
    try:
        recovery_transaction.publish_delivery_action(
            repository, request, writes, message,
            observed_head=scope['head'], observations=scope['observations'])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        try:
            rolled_back = recovery_transaction.rollback_delivery_action(repository, request)
        except (OSError, ValueError, subprocess.SubprocessError):
            rolled_back = False
        if rolled_back:
            raise
        raise recovery_transaction.DeliveryActionOutcomeUnknown(
            'Delivery action outcome is unknown; retry the exact request'
        ) from error


def _followup_completion(repository: Path) -> str:
    project = yaml.safe_load((repository / 'PROJECT.yaml').read_text()) or {}
    completion = project.get('workflow_selection', {}).get('commit', {}).get('default')
    if completion not in {'main-branch', 'feature-branch'}:
        raise ValueError('Configured follow-up Completion is unavailable')
    return completion


def _actual_action_result(repository: Path, request: dict, receipt_path: Path,
                          receipt: dict, *, status='already_applied') -> dict:
    child = receipt['result'].get('created_item')
    snapshot = observe_submission_scope(
        repository, [request['item_id'], *([child['item_id']] if child else [])])
    source = next((row for row in snapshot['items'] if row['item_id'] == request['item_id']), None)
    if source is None and request['decision']['kind'] != 'create_followup':
        raise ValueError('Committed source item is unavailable')
    base = receipt['result']
    result = {**base, 'status': status}
    if source:
        result.update(
            state=source['stored_state'], revision=source['revision'], locator=source['path'],
            detail='The committed operation receipt matched; source state was observed again at readback.',
        )
    else:
        result.update(
            revision=request['observed']['revision'],
            locator=request['observed']['locator'],
        )
        result['detail'] = ('The committed operation receipt matched; the bound source observation '
                            'is historical because the source is currently unavailable.')
    child = base.get('created_item')
    if child is not None:
        observed = next((row for row in snapshot['items'] if row['item_id'] == child['item_id']), None)
        if observed is None:
            raise ValueError('Committed follow-up item is unavailable')
        result['created_item'] = {
            'item_id': observed['item_id'], 'revision': observed['revision'],
            'locator': observed['path'],
        }
    return result


def _readback_action_receipts(repository: Path, operation_id: str, revision: str):
    """Prefilter committed blobs at one revision before validating exact receipts."""
    matches = git(repository, 'grep', '-z', '-l', '-F', '-e', operation_id,
                  revision, '--', 'backlog', check=False)
    if matches.returncode == 1:
        return []
    if matches.returncode != 0:
        raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed receipt search failed')
    found = []
    prefix = revision + ':'
    for entry in matches.stdout.split('\0'):
        if not entry:
            continue
        if not entry.startswith(prefix):
            raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed receipt locator differs')
        relative = entry[len(prefix):]
        if not relative.endswith('.md'):
            continue
        shown = git(repository, 'show', entry, check=False)
        if shown.returncode:
            raise recovery_transaction.DeliveryActionOutcomeUnknown('Committed receipt cannot be read')
        found.extend((Path(relative), receipt) for receipt in _receipt_sections(shown.stdout)
                     if receipt.get('operation_id') == operation_id)
    return found


def read_delivery_action(repository: Path, request: dict) -> dict | None:
    """Observe an exact committed receipt without replaying or recovering publication."""
    repository = repository.resolve()
    _validate_delivery_action(repository, request)
    try:
        with exclusive_lock(repository / '.git' / 'backlog-harness-provider.lock', blocking=False):
            _require_primary_publication(repository)
            head = git(repository, 'rev-parse', 'HEAD').stdout.strip()
            found = _readback_action_receipts(repository, request['operation_id'], head)
            if len(found) != 1 or found[0][1].get('request') != request:
                return None
            receipt_path, receipt = found[0]
            result = _actual_action_result(repository, request, repository / receipt_path, receipt)
            if git(repository, 'rev-parse', 'HEAD').stdout.strip() != head:
                return None
            return result
    except (OSError, ValueError, subprocess.SubprocessError,
            recovery_transaction.DeliveryActionOutcomeUnknown):
        return None


def apply_delivery_action(repository: Path, request: dict) -> dict:
    """Publish one exact delivery action through the file provider and Git."""
    repository = repository.resolve()
    try:
        _validate_delivery_action(repository, request)
    except (ValueError, TypeError) as error:
        return _delivery_result(request if isinstance(request, dict) else {}, status='rejected',
                                persisted=False, detail=str(error))
    lock = repository / '.git' / 'backlog-harness-provider.lock'
    publication_confirmed = False
    try:
        with exclusive_lock(lock):
            _require_primary_publication(repository)
            recovery = recovery_transaction.reconcile_delivery_action(repository, request)
            publication_confirmed = recovery == 'committed'
            if recovery == 'unknown':
                return _delivery_result(
                    request, status='unknown', persisted=None,
                    detail='Delivery action recovery cannot prove publication or an exact rollback; retry the exact request.',
                )
            found = _find_action_receipt(repository, request['operation_id'])
            if len(found) > 1:
                raise ValueError('operation_id has ambiguous durable receipts')
            if found:
                receipt_path, receipt = found[0]
                if receipt.get('request') != request:
                    return _delivery_result(request, status='rejected', persisted=False,
                                            detail='operation_id is already bound to a different immutable request')
                publication_confirmed = True
                return _actual_action_result(repository, request,
                                             repository / receipt_path, receipt)

            snapshot = observe_submission_scope(
                repository, [request['item_id']],
                include_series=request['decision']['kind'] == 'accept_delivery',
                include_dependencies=request['decision']['kind'] == 'request_changes')
            matches = [row for row in snapshot['items'] if row['item_id'] == request['item_id']]
            if len(matches) != 1:
                return _delivery_result(request, status='rejected', persisted=False,
                                        detail='Source item is missing or ambiguous; refresh before retrying')
            source = matches[0]
            if (source['path'] != request['observed']['locator']
                    or source['revision'] != request['observed']['revision']):
                return _delivery_result(request, status='rejected', persisted=False,
                                        detail='Source revision or locator is stale; refresh before retrying')
            committed = git(repository, 'show', f'HEAD:{source["path"]}', check=False)
            source_path = repository / source['path']
            if (committed.returncode or not source_path.is_file()
                    or committed.stdout.encode() != source_path.read_bytes()
                    or revision(source['path'], committed.stdout.encode()) != source['revision']):
                return _delivery_result(request, status='rejected', persisted=False,
                                        detail='Source record is not cleanly published on current primary')
            kind = request['decision']['kind']
            acceptance = source.get('acceptance')
            if kind != 'create_followup':
                if (not source['active'] or source['stored_state'] not in {'Awaiting acceptance', 'Completed'} or not acceptance
                        or acceptance.get('state') != 'pending'
                        or acceptance.get('delivery_id') != request['observed']['delivery_id']):
                    return _delivery_result(request, status='rejected', persisted=False,
                                            detail='Delivery binding is no longer pending; refresh before retrying')
            elif request['observed']['delivery_id'] != ((acceptance or {}).get('delivery_id')):
                return _delivery_result(request, status='rejected', persisted=False,
                                        detail='Delivery observation differs; refresh before retrying')

            source_text = source_path.read_text(encoding='utf-8')
            resolution, resulting_state = DELIVERY_ACTION_RESULTS[kind]
            placeholder = _delivery_result(
                request, status='applied', persisted=True, resolution=resolution,
                state=resulting_state or source['stored_state'],
                revision_value='action:' + request['decision_id'],
                locator=source['path'], created_item=None,
                detail='Delivery action was committed and read back.',
            )
            if kind == 'accept_delivery':
                group = {
                    'defect-backlog': 'defects', 'feature-backlog': 'features',
                    'analysis-backlog': 'analyses', 'investigation-backlog': 'investigations',
                }.get(PurePosixPath(source['path']).parts[1])
                if group is None:
                    raise ValueError('Pending delivery is outside a typed active queue')
                target = f'backlog/completed-backlog/{group}/{PurePosixPath(source["path"]).name}'
                if (repository / target).exists():
                    raise ValueError('Acceptance archive destination already exists')
                placeholder.update(locator=target)
                from .ui_evidence import rebase_links
                updated = rebase_links(source_text, source['path'], target, source['item_id'])
                data = (_replace_status(updated, 'Completed') + _receipt_text(request, placeholder)).encode()
                writes = _series_acceptance_writes(
                    repository, snapshot, source, target, data,
                )
                _commit_action(repository, request, writes, snapshot)
                receipt_path = repository / target
            elif kind == 'request_changes':
                changes = request['decision']['payload']['requested_changes']
                readiness = submission_readiness(snapshot, source['item_id'])
                placeholder['state'] = readiness['state']
                addition = '\n\n## Requested Changes\n\n```json\n' + json.dumps(
                    {'requested_changes': changes,
                     'instruction': 'Apply the following feedback: ' + changes,
                     'next_work': readiness},
                    ensure_ascii=False, separators=(',', ':')
                ) + '\n```\n'
                if readiness['state'] != 'Ready':
                    addition += (
                        '\n## Lifecycle Disposition\n\n'
                        f"State: {readiness['state']}\n"
                        f"Reason: {readiness['reason']}\n"
                        'Decision Owner: File Work Item provider\n'
                        f"Recorded At: {datetime.now(timezone.utc).isoformat()}\n"
                        f"Next Action: {readiness['next_action']}\n"
                        'Resume Condition: Every prerequisite has verified delivery and other readiness conditions hold.\n'
                        f"Evidence: Delivery action {request['operation_id']}\n")
                    if readiness['state'] == 'Blocked':
                        addition += (
                            '\n## Blocked Evidence\n\n'
                            f"Concrete Blocker: {readiness['reason']}\n"
                            'Blocker Owner: Dev Backlog Coordinator\n'
                            f"Next Action: {readiness['next_action']}\n"
                            'Unblock Trigger: Repair the invalid prerequisite and recheck readiness.\n')
                data = (_replace_status(source_text, readiness['state']) + addition
                        + _receipt_text(request, placeholder)).encode()
                _commit_action(repository, request, {source['path']: data}, snapshot)
                receipt_path = source_path
            else:
                payload = request['decision']['payload']
                child_id = 'follow-up-' + request['operation_id']
                folder = FOLLOWUP_FOLDERS[payload['type']]
                target = f'backlog/{folder}/{child_id}.md'
                if (repository / target).exists():
                    raise ValueError('Follow-up destination already exists')
                placeholder['created_item'] = {
                    'item_id': child_id, 'revision': 'action:' + request['decision_id'],
                    'locator': target,
                }
                title = ' '.join(payload['title'].splitlines()).strip()
                request_data = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                          separators=(',', ':'))
                data = (
                    f'# {title}\n\nStatus: Ready\nType: {payload["type"]}\nProvider: file\n'
                    f'Work Item ID: {child_id}\nCompletion: {_followup_completion(repository)}\n'
                    f'Owner: Unowned\nOriginating Work Item ID: {source["item_id"]}\n\n'
                    '## Summary\n\nFollow-up work requested from an existing delivered item.\n\n'
                    '## Requested Work\n\n```json\n' + request_data + '\n```\n'
                    + _receipt_text(request, placeholder)
                ).encode()
                _commit_action(repository, request, {target: data}, snapshot)
                receipt_path = repository / target
            publication_confirmed = True
            committed_receipts = _find_action_receipt(repository, request['operation_id'])
            if len(committed_receipts) != 1:
                raise ValueError('Committed delivery action receipt is missing or ambiguous')
            committed_path, receipt = committed_receipts[0]
            return _actual_action_result(repository, request,
                                         repository / committed_path, receipt,
                                         status='applied')
    except recovery_transaction.DeliveryActionOutcomeUnknown as error:
        return _delivery_result(request, status='unknown', persisted=None, detail=str(error))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        try:
            committed = _find_action_receipt(repository, request.get('operation_id', ''))
            if len(committed) == 1 and committed[0][1].get('request') == request:
                receipt_path, receipt = committed[0]
                publication_confirmed = True
                return _actual_action_result(repository, request,
                                             repository / receipt_path, receipt)
        except recovery_transaction.DeliveryActionOutcomeUnknown as reconciliation_error:
            return _delivery_result(request, status='unknown', persisted=None, detail=str(reconciliation_error))
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            pass
        if publication_confirmed:
            return _delivery_result(request, status='unknown', persisted=None, detail=str(error))
        return _delivery_result(request, status='rejected', persisted=False, detail=str(error))


class ClaimDenied(RuntimeError):
    def __init__(self, receipt):
        self.receipt = receipt
        super().__init__('Exact claim admission denied')


def temporary_claim_files(claim: dict) -> frozenset[str]:
    """Validate schema-2's top-level exact file scope, never a broad domain.

    Nested `scopes` is not a supported helper representation. Reject it rather
    than choosing between two possibly conflicting descriptions of ownership.
    """
    if (not isinstance(claim, dict) or 'scopes' in claim
            or claim.get('file_domain') != 'project_files'
            or any(claim.get(key) is not False for key in ('all_files', 'project_files', 'backlog'))
            or claim.get('trees') != [] or claim.get('resources') != []
            or claim.get('work_item_id') is not None or claim.get('activity') is not None):
        raise ValueError('Temporary claim requires exact schema-2 file scope')
    files = claim.get('files')
    if (not isinstance(files, list) or not files
            or any(not isinstance(path, str) or not path or '\\' in path
                   or PurePosixPath(path).is_absolute() or str(PurePosixPath(path)) != path
                   or any(part in {'.git', '..'} for part in PurePosixPath(path).parts)
                   for path in files)
            or len(set(files)) != len(files)):
        raise ValueError('Temporary claim has malformed exact files')
    return frozenset(files)


class ProjectBridge:
    def __init__(self, config: HarnessConfig, ledger: EffectLedger, claims, authority: dict):
        self.config, self.ledger, self.claims, self.authority = config, ledger, claims, authority
        self.repository = config.source_repo.resolve()
        self.workspaces = Workspaces(config)
        self._model_lock = threading.RLock()
        self._model_scope = None
        self.heartbeat_interval = 30.0
        self.lock = self.repository / '.git' / 'backlog-harness-provider.lock'

    def _path(self, relative: str) -> Path:
        part = PurePosixPath(relative)
        if not relative or part.is_absolute() or str(part) != relative or any(p in {'.git', '..'} for p in part.parts):
            raise ValueError(f'Unsafe repository path: {relative}')
        path = self.repository
        for piece in part.parts:
            path /= piece
            if path.is_symlink():
                raise ValueError(f'Symlink repository path: {relative}')
        return path

    @staticmethod
    def _timestamp(value, label):
        if not isinstance(value, str):
            raise ValueError(f'{label} requires an ISO timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError as exc:
            raise ValueError(f'{label} requires an ISO timestamp') from exc
        if parsed.tzinfo is None:
            raise ValueError(f'{label} requires a timezone')
        return parsed

    @staticmethod
    def _commit(value, label):
        if not isinstance(value, str) or re.fullmatch(r'[0-9a-f]{40}', value) is None:
            raise ValueError(f'{label} requires a full Git commit')
        return value

    def _bound_bytes(self, reference: dict, label: str) -> bytes:
        if not isinstance(reference, dict) or set(reference) != {'path', 'sha256'}:
            raise ValueError(f'{label} requires one path and SHA-256 binding')
        path = Path(reference['path'])
        evidence_root = self.config.state_dir.resolve().parent
        if (not path.is_absolute() or path.is_symlink() or not path.is_file()
                or not path.resolve().is_relative_to(evidence_root)):
            raise ValueError(f'{label} must be a regular file under the operational evidence root')
        data = path.read_bytes()
        if re.fullmatch(r'[0-9a-f]{64}', str(reference['sha256'])) is None or hashlib.sha256(data).hexdigest() != reference['sha256']:
            raise ValueError(f'{label} digest differs')
        return data

    def _bound_json(self, reference: dict, label: str) -> dict:
        data = self._bound_bytes(reference, label)
        try:
            result = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f'{label} must contain one JSON object') from exc
        if not isinstance(result, dict):
            raise ValueError(f'{label} must contain one JSON object')
        return result

    def _evidence_source(self, source: dict) -> bytes:
        if source.get('kind') == 'file':
            if set(source) != {'kind', 'path', 'sha256', 'source_format'}:
                raise ValueError('Normalized file evidence source is invalid')
            return self._bound_bytes({'path': source.get('path'), 'sha256': source.get('sha256')},
                                     'Normalized evidence source')
        if source.get('kind') != 'git_blob' or set(source) != {
                'kind', 'repository', 'commit', 'path', 'sha256', 'source_format'}:
            raise ValueError('Normalized evidence source is invalid')
        repository = Path(source['repository'])
        commit = self._commit(source['commit'], 'Evidence source')
        relative = PurePosixPath(source['path'])
        if (not repository.is_absolute() or repository.is_symlink()
                or not repository.is_dir() or relative.is_absolute()
                or str(relative) != source['path'] or '..' in relative.parts):
            raise ValueError('Git evidence source path is invalid')
        shown = git(repository, 'show', f'{commit}:{source["path"]}', check=False)
        if shown.returncode or hashlib.sha256(shown.stdout.encode()).hexdigest() != source['sha256']:
            raise ValueError('Git evidence source differs from its binding')
        return shown.stdout.encode()

    @staticmethod
    def _json_object(data: bytes, label: str) -> dict:
        try:
            value = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f'{label} must be a JSON object') from exc
        if not isinstance(value, dict):
            raise ValueError(f'{label} must be a JSON object')
        return value

    @staticmethod
    def _evidence_fields(kind: str) -> tuple[str, ...]:
        return {
            'independent_review': ('repository', 'candidate_commit', 'verdict',
                                   'session_id', 'reviewed_paths'),
            'verification': ('repository', 'commit', 'verdict', 'commands'),
            'delivery': ('repository', 'candidate_commit', 'delivery_base_commit',
                         'delivery_commit', 'provider_commit', 'provider_path',
                         'provider_revision', 'terminal_state', 'reviewed_paths'),
        }[kind]

    def _legacy_provider_facts(self, source: dict, data: bytes, kind: str) -> dict:
        if source.get('kind') != 'git_blob':
            raise ValueError('Legacy provider evidence must be a committed provider blob')
        try:
            text = data.decode()
        except UnicodeDecodeError as exc:
            raise ValueError('Legacy provider evidence must be UTF-8') from exc
        completion = text.partition('\n## Completion Evidence\n')[2]
        if not completion:
            raise ValueError('Legacy provider evidence has no completion section')

        def field(name: str) -> str:
            match = re.search(rf'^- {re.escape(name)}: (.+)$', completion, re.MULTILINE)
            if match is None:
                raise ValueError(f'Legacy provider completion field is missing: {name}')
            return match.group(1)

        status = re.search(r'^Status: (\S+)$', text, re.MULTILINE)
        integration_text = field('Integration Commit And Delivered Main Ancestor')
        integration = re.search(r'`([0-9a-f]{40})`', integration_text)
        delivered_paths = re.findall(r'`([^`]+)`', field('Exact Delivered Paths'))
        review_text = field('Post-Integration Source Review')
        verification_text = field('Integrated Verification')
        if (status is None or integration is None or status.group(1) != 'Completed'
                or not delivered_paths or 'returned `GOOD`' not in review_text
                or 'returned `PASS`' not in verification_text):
            raise ValueError('Legacy provider completion fields are not conclusive')
        repository = str(Path(source['repository']).resolve())
        candidate = integration.group(1)
        common = {'repository': repository}
        if kind == 'independent_review':
            return {**common, 'candidate_commit': candidate, 'verdict': 'ACCEPT',
                    'reviewed_paths': delivered_paths}
        if kind == 'verification':
            return {**common, 'commit': candidate, 'verdict': 'PASS',
                    'commands': [verification_text]}
        parent = git(Path(repository), 'rev-parse', f'{candidate}^', check=False)
        if parent.returncode:
            raise ValueError('Legacy delivered commit has no available parent')
        return {
            **common, 'candidate_commit': candidate,
            'delivery_base_commit': parent.stdout.strip(), 'delivery_commit': candidate,
            'provider_commit': source['commit'], 'provider_path': source['path'],
            'provider_revision': revision(source['path'], data),
            'terminal_state': 'Completed', 'reviewed_paths': delivered_paths,
        }

    def _evidence_source_facts(self, source: dict, kind: str) -> dict:
        data = self._evidence_source(source)
        source_format = source.get('source_format')
        if source_format == 'structured_evidence_v1':
            raw = self._json_object(data, 'Structured evidence source')
            if set(raw) != {'schema_version', 'evidence_kind', 'facts'} or raw.get('schema_version') != 1 \
                    or raw.get('evidence_kind') != kind or not isinstance(raw.get('facts'), dict) \
                    or set(raw['facts']) != set(self._evidence_fields(kind)):
                raise ValueError(f'{kind} structured evidence contract differs')
            return raw['facts']
        if source_format == 'codex_review_receipt_v1':
            if kind != 'independent_review':
                raise ValueError('Codex review receipt cannot prove this evidence kind')
            raw = self._json_object(data, 'Codex review receipt')
            result = raw.get('result')
            if not isinstance(result, dict):
                raise ValueError('Codex review receipt has no result')
            verdict = str(result.get('verdict', '')).upper()
            if verdict not in {'ACCEPT', 'ACCEPTED', 'GOOD'}:
                raise ValueError('Codex review receipt is not accepted')
            return {'verdict': 'ACCEPT', 'session_id': raw.get('session_id')}
        if source_format == 'legacy_provider_completion_v1':
            return self._legacy_provider_facts(source, data, kind)
        raise ValueError('Unsupported evidence source format')

    def _evidence_binding(self, reference: dict, kind: str) -> dict:
        evidence = self._bound_json(reference, kind.replace('_', ' ').title())
        fields = self._evidence_fields(kind)
        expected_keys = {'schema_version', 'evidence_kind', 'evidence_form',
                         'recorded_at', 'sources', *fields}
        if (evidence.get('schema_version') != 1 or evidence.get('evidence_kind') != kind
                or evidence.get('evidence_form') not in {'raw_receipt', 'normalized_audit_binding'}
                or set(evidence) != expected_keys):
            raise ValueError(f'{kind} evidence contract differs')
        sources = evidence.get('sources', [])
        if not isinstance(sources, list) or not sources:
            raise ValueError(f'{kind} evidence requires authoritative immutable sources')
        authenticated = {}
        formats = set()
        for source in sources:
            if not isinstance(source, dict):
                raise ValueError(f'{kind} evidence source is invalid')
            formats.add(source.get('source_format'))
            for key, value in self._evidence_source_facts(source, kind).items():
                if key not in fields or (key in authenticated and authenticated[key] != value):
                    raise ValueError(f'{kind} evidence sources contradict one another')
                authenticated[key] = value
        if ('codex_review_receipt_v1' in formats
                and 'structured_evidence_v1' not in formats):
            raise ValueError('Codex review receipt requires a structured session-to-candidate binding')
        if set(authenticated) != set(fields) or any(evidence.get(key) != value for key, value in authenticated.items()):
            raise ValueError(f'{kind} fields do not correspond to authoritative source fields')
        return evidence

    def _topology(self):
        if not (self.repository / '.git').is_dir():
            raise ValueError('File provider requires the primary worktree, not a linked checkout')
        project = yaml.safe_load((self.repository / 'PROJECT.yaml').read_text())
        if project.get('resource_coordination', {}).get('selected') != 'resource-claim' or project.get('agent_claim_transport', {}).get('selected') != 'mcp':
            raise ValueError('Project bridge requires configured resource-claim with MCP helper')
        selection = project['workflow_selection']
        branch = selection.get('canonical_primary_branch')
        if branch not in {'main', 'master'} or git(self.repository, 'symbolic-ref', '--short', 'HEAD').stdout.strip() != branch:
            raise ValueError('Configured canonical primary branch differs from attached checkout')
        for key, expected in [('persistence', 'file'), ('commit', 'main-branch')]:
            if selection.get(key, {}).get('default') != expected or selection[key].get('folder_overrides'):
                raise ValueError(f'Unsupported configured {key} provider route or folder overrides')
        return branch

    def _authority(self):
        self._topology()
        if self.config.state_dir.resolve().is_relative_to(self.repository):
            raise ValueError('Operational state must be outside primary worktree')
        packet = self.authority
        if packet.get('approved') is not True or packet.get('decision_owner') != 'Dev Backlog Coordinator':
            raise ValueError('A reviewed Coordinator activation packet is required')
        if packet.get('automatic_recovery') is True:
            if inventory(self.repository)['errors']:
                raise ValueError('Invalid authoritative backlog')
            return
        exit_record = packet.get('crisis_exit', {})
        data = self._path(exit_record.get('path', '')).read_bytes()
        if hashlib.sha256(data).hexdigest() != exit_record.get('sha256'):
            raise ValueError('Crisis exit evidence digest differs')
        decision = json.loads(data)
        explicit_exit = decision.get('user_ended_recovery') is True and bool(decision.get('user_authority'))
        if explicit_exit:
            report = decision.get('unresolved_items_report', {})
            report_bytes = self._path(report.get('path', '')).read_bytes()
            explicit_exit = hashlib.sha256(report_bytes).hexdigest() == report.get('sha256')
        if decision.get('outcome') != 'MULTITASK' or decision.get('decision_owner') != 'Dev Backlog Coordinator' or not (decision.get('crisis_items_terminal') is True or explicit_exit):
            raise ValueError('Lawful crisis exit and restoration of MULTITASK are required')
        snapshot = inventory(self.repository)
        if snapshot['errors']:
            raise ValueError('Invalid authoritative backlog')
        exited = set(decision.get('crisis_epochs', []))
        if decision.get('crisis_epoch'):
            exited.add(decision['crisis_epoch'])
        current = {epoch for record in snapshot['items'] if record['active'] for epoch in record['crisis_epochs']}
        if current - exited:
            raise ValueError('New or unresolved crisis epoch requires Coordinator reconciliation')

    def _external_repository(self, attempt: dict) -> tuple[Path, dict, str]:
        repository = Path(attempt.get('repository', ''))
        branch = attempt.get('primary_branch')
        if not repository.is_absolute() or repository.is_symlink() or not repository.is_dir():
            raise ValueError('Delivery repository is unavailable')
        repository = repository.resolve()
        if not (repository / '.git').is_dir() or branch not in {'main', 'master'}:
            raise ValueError('Delivery evidence requires an attached primary worktree')
        project = yaml.safe_load((repository / 'PROJECT.yaml').read_text())
        configured = project.get('workflow_selection', {}).get('canonical_primary_branch')
        observed = git(repository, 'symbolic-ref', '--short', 'HEAD').stdout.strip()
        if configured != branch or observed != branch:
            raise ValueError('Delivery repository primary branch differs')
        snapshot = inventory(repository)
        if snapshot['errors']:
            raise ValueError('Delivery repository backlog is invalid')
        return repository, snapshot, git(repository, 'rev-parse', 'HEAD').stdout.strip()

    def _validate_delivery_attempt(self, attempt: dict) -> dict:
        repository, snapshot, head = self._external_repository(attempt)
        provider = attempt.get('provider', {})
        required_provider = {'path', 'revision', 'state', 'commit'}
        if not isinstance(provider, dict) or set(provider) != required_provider or provider.get('state') != 'Completed':
            raise ValueError('Verified delivery requires exact terminal provider evidence')
        records = [record for record in snapshot['items'] if record['item_id'] == attempt.get('item_id')]
        if (len(records) != 1 or records[0]['active'] or records[0]['stored_state'] != 'Completed'
                or records[0]['path'] != provider['path'] or records[0]['revision'] != provider['revision']):
            raise ValueError('Verified delivery differs from the current terminal provider record')
        candidate = self._commit(attempt.get('candidate_commit'), 'Candidate')
        delivery = self._commit(attempt.get('delivery_commit'), 'Delivery')
        delivery_base = self._commit(attempt.get('delivery_base_commit'), 'Delivery base')
        provider_commit = self._commit(provider.get('commit'), 'Provider')
        reviewed_paths = attempt.get('reviewed_paths')
        if (not isinstance(reviewed_paths, list) or not reviewed_paths
                or len(reviewed_paths) != len(set(reviewed_paths))
                or any(not isinstance(path, str) or not path
                       or PurePosixPath(path).is_absolute() or '..' in PurePosixPath(path).parts
                       for path in reviewed_paths)):
            raise ValueError('Verified delivery requires exact reviewed paths')
        for commit in (candidate, delivery_base, delivery, provider_commit):
            if git(repository, 'cat-file', '-e', f'{commit}^{{commit}}', check=False).returncode:
                raise ValueError('Verified delivery commit is unavailable')
        for older, newer in ((delivery, provider_commit), (provider_commit, head)):
            if git(repository, 'merge-base', '--is-ancestor', older, newer, check=False).returncode:
                raise ValueError('Verified delivery commits are not on current primary history')
        if (delivery_base == delivery
                or git(repository, 'merge-base', '--is-ancestor', delivery_base, delivery,
                       check=False).returncode):
            raise ValueError('Delivery base must be a strict ancestor of the delivered commit')
        delivered_paths = git(repository, 'diff', '--name-only', delivery_base, delivery).stdout.splitlines()
        # Cherry-picked corrections can span commits. Bind every touched path,
        # including intervening changes later reverted, to the accepted review.
        touched_paths = set(git(repository, 'log', '--first-parent', '--diff-merges=first-parent',
                                '--format=', '--name-only', '--no-renames',
                                f'{delivery_base}..{delivery}').stdout.splitlines()) - {''}
        if (set(delivered_paths) != set(reviewed_paths)
                or len(delivered_paths) != len(reviewed_paths)
                or touched_paths != set(reviewed_paths)):
            raise ValueError('Reviewed paths do not cover the complete delivered change')
        if git(repository, 'diff', '--name-only', candidate, delivery, '--', *reviewed_paths).stdout:
            raise ValueError('Delivered bytes differ from the independently reviewed paths')
        path = repository / provider['path']
        shown = git(repository, 'show', f'{provider_commit}:{provider["path"]}', check=False)
        if not path.is_file() or shown.returncode or shown.stdout.encode() != path.read_bytes():
            raise ValueError('Terminal provider bytes differ from the recorded provider commit')

        review = self._evidence_binding(attempt.get('review_evidence'), 'independent_review')
        verification = self._evidence_binding(attempt.get('verification_evidence'), 'verification')
        delivery_evidence = self._evidence_binding(attempt.get('delivery_evidence'), 'delivery')
        repository_text = str(repository)
        if (review.get('repository') != repository_text
                or review.get('candidate_commit') != candidate
                or review.get('verdict') not in {'ACCEPT', 'GOOD'}
                or review.get('reviewed_paths') != reviewed_paths
                or not isinstance(review.get('session_id'), str) or not review['session_id']):
            raise ValueError('Independent review does not accept the exact candidate')
        verified_commit = self._commit(verification.get('commit'), 'Verification')
        if (verification.get('repository') != repository_text
                or verification.get('verdict') != 'PASS'
                or verified_commit != delivery
                or not isinstance(verification.get('commands'), list)
                or not verification['commands']
                or any(not isinstance(command, str) or not command for command in verification['commands'])
                or git(repository, 'merge-base', '--is-ancestor', delivery, verified_commit, check=False).returncode
                or git(repository, 'merge-base', '--is-ancestor', verified_commit, head, check=False).returncode):
            raise ValueError('Verification does not prove the delivered primary history')
        expected_delivery = {
            'repository': repository_text, 'candidate_commit': candidate,
            'delivery_base_commit': delivery_base, 'delivery_commit': delivery,
            'provider_commit': provider_commit,
            'provider_path': provider['path'], 'provider_revision': provider['revision'],
            'terminal_state': 'Completed', 'reviewed_paths': reviewed_paths,
        }
        if any(delivery_evidence.get(key) != value for key, value in expected_delivery.items()):
            raise ValueError('Delivery evidence does not bind the accepted terminal contribution')
        for evidence, label in ((review, 'Review'), (verification, 'Verification'),
                                (delivery_evidence, 'Delivery')):
            self._timestamp(evidence.get('recorded_at'), label)
        return records[0]

    def _conditional_exit(self, observed: dict) -> dict | None:
        reference = self._conditional_reference(observed)
        if reference is None:
            return None
        document = self._bound_json({'path': reference['path'], 'sha256': reference['sha256']},
                                    'Conditional recovery exit')
        if set(document) != {'schema_version', 'epoch', 'user_authority', 'attempt_window',
                             'unresolved_items_report', 'execution_reconciliation',
                             'current_primary_checks', 'required_combined_scopes'}:
            raise ValueError('Conditional recovery exit document has unexpected fields')
        if document.get('schema_version') != 1 or document.get('epoch') != observed.get('epoch'):
            raise ValueError('Conditional recovery exit document names a different epoch')
        if document.get('current_primary_checks') != reference.get('current_primary_checks'):
            raise ValueError('Conditional current-primary checks differ from authority')
        if document.get('required_combined_scopes') != reference.get('required_combined_scopes'):
            raise ValueError('Conditional combined-check scopes differ from authority')
        authority = document.get('user_authority', {})
        if (not isinstance(authority, dict) or set(authority) != {'reference', 'recorded_at'}
                or not isinstance(authority.get('reference'), str) or not authority['reference']):
            raise ValueError('Conditional recovery exit requires explicit user authority')
        self._timestamp(authority.get('recorded_at'), 'User authority')

        window = document.get('attempt_window', {})
        if (not isinstance(window, dict) or set(window) != {
                'started_at', 'ended_at', 'complete', 'attempts'}
                or window.get('complete') is not True
                or window.get('started_at') != reference['attempt_window_started_at']):
            raise ValueError('Conditional recovery attempt window is incomplete or unbound')
        window_start = self._timestamp(window.get('started_at'), 'Attempt window start')
        window_end = self._timestamp(window.get('ended_at'), 'Attempt window end')
        attempts = window.get('attempts')
        if not isinstance(attempts, list) or len(attempts) < 3:
            raise ValueError('Conditional recovery requires at least three complete attempts')
        prior_end = window_start
        delivered = []
        for sequence, attempt in enumerate(attempts, 1):
            if (not isinstance(attempt, dict) or attempt.get('sequence') != sequence
                    or not isinstance(attempt.get('attempt_id'), str) or not attempt['attempt_id']
                    or not isinstance(attempt.get('item_id'), str) or not attempt['item_id']
                    or attempt.get('outcome') not in {'verified_delivery', 'conclusive_non_delivery'}):
                raise ValueError('Pending, failed, uncertain, or unordered attempts prevent conditional exit')
            started = self._timestamp(attempt.get('started_at'), 'Attempt start')
            ended = self._timestamp(attempt.get('ended_at'), 'Attempt end')
            if started < prior_end or ended < started or ended > window_end:
                raise ValueError('Conditional recovery attempt ordering is invalid')
            corrections = attempt.get('corrections', [])
            if not isinstance(corrections, list) or any(
                    not isinstance(correction, dict)
                    or set(correction) != {'kind', 'disposition', 'details'}
                    or any(not isinstance(correction.get(field), str) or not correction[field]
                           for field in ('kind', 'disposition', 'details'))
                    for correction in corrections):
                raise ValueError('Bounded correction evidence is invalid')
            if attempt['outcome'] == 'verified_delivery':
                delivered.append((attempt, self._validate_delivery_attempt(attempt)))
            else:
                if (not isinstance(attempt.get('disposition'), str) or not attempt['disposition']
                        or not isinstance(attempt.get('failure_evidence'), list)
                        or not attempt['failure_evidence']):
                    raise ValueError('Conclusive non-delivery requires a disposition and bound evidence')
                for evidence in attempt['failure_evidence']:
                    self._bound_bytes(evidence, 'Non-delivery evidence')
            prior_end = ended
        if len({attempt['attempt_id'] for attempt in attempts}) != len(attempts):
            raise ValueError('Conditional recovery attempt identities must be unique')
        if (any(attempt['outcome'] != 'verified_delivery' for attempt in attempts[-3:])
                or len({attempt['item_id'] for attempt in attempts[-3:]}) != 3):
            raise ValueError('The last three verified deliveries must be distinct items')
        current_checks = self._conditional_check_specs(observed, attempts)

        reconciliation = self._bound_json(document['execution_reconciliation'],
                                          'Execution reconciliation')
        if (set(reconciliation) != {'schema_version', 'epoch', 'observed_at',
                                    'active_mutators', 'uncertain_mutators',
                                    'reconciled_identities', 'sources'}
                or reconciliation.get('schema_version') != 1
                or reconciliation.get('epoch') != observed.get('epoch')
                or reconciliation.get('active_mutators') != []
                or reconciliation.get('uncertain_mutators') != []
                or not isinstance(reconciliation.get('reconciled_identities'), list)
                or not reconciliation['reconciled_identities']
                or any(not isinstance(identity, str) or not identity
                       for identity in reconciliation['reconciled_identities'])
                or not isinstance(reconciliation.get('sources'), list)
                or not reconciliation['sources']):
            raise ValueError('Every active or uncertain execution must be reconciled before exit')
        self._timestamp(reconciliation.get('observed_at'), 'Execution reconciliation')
        source_identities = {}
        source_active = []
        source_uncertain = []
        for source in reconciliation['sources']:
            if not isinstance(source, dict) or source.get('source_format') != 'execution_reconciliation_v1':
                raise ValueError('Execution reconciliation source format is invalid')
            raw = self._json_object(self._evidence_source(source), 'Execution reconciliation source')
            if (set(raw) != {'schema_version', 'evidence_kind', 'epoch', 'observed_at',
                             'reconciled', 'active_mutators', 'uncertain_mutators'}
                    or raw.get('schema_version') != 1
                    or raw.get('evidence_kind') != 'execution_reconciliation'
                    or raw.get('epoch') != observed.get('epoch')
                    or raw.get('observed_at') != reconciliation.get('observed_at')
                    or not isinstance(raw.get('reconciled'), list)
                    or not isinstance(raw.get('active_mutators'), list)
                    or not isinstance(raw.get('uncertain_mutators'), list)):
                raise ValueError('Execution reconciliation source contract differs')
            source_active.extend(raw['active_mutators'])
            source_uncertain.extend(raw['uncertain_mutators'])
            for entry in raw['reconciled']:
                if (not isinstance(entry, dict)
                        or set(entry) != {'identity', 'disposition', 'effects'}
                        or not isinstance(entry.get('identity'), str) or not entry['identity']
                        or entry.get('disposition') not in {
                            'completed', 'confirmed_not_launched', 'cancelled'}
                        or not isinstance(entry.get('effects'), list)):
                    raise ValueError('Execution reconciliation identity is not conclusive')
                for effect in entry['effects']:
                    if (not isinstance(effect, dict)
                            or set(effect) != {'identity', 'disposition'}
                            or not isinstance(effect.get('identity'), str) or not effect['identity']
                            or effect.get('disposition') not in {
                                'completed', 'confirmed_not_launched', 'cancelled'}):
                        raise ValueError('Execution reconciliation effect is not conclusive')
                identity = entry['identity']
                if identity in source_identities and source_identities[identity] != entry:
                    raise ValueError('Execution reconciliation sources contradict one another')
                source_identities[identity] = entry
        if (list(source_identities) != reconciliation['reconciled_identities']
                or source_active != reconciliation['active_mutators']
                or source_uncertain != reconciliation['uncertain_mutators']):
            raise ValueError('Execution reconciliation fields differ from their structured sources')

        report = self._bound_json(document['unresolved_items_report'], 'Unresolved crisis report')
        if (not isinstance(report, dict)
                or not {'schema_version', 'epoch', 'items'}.issubset(report)
                or report.get('schema_version') != 1 or report.get('epoch') != observed.get('epoch')
                or not isinstance(report.get('items'), list)):
            raise ValueError('Unresolved crisis report contract differs')
        records = {record['item_id']: record for record in observed['snapshot']['items']}
        unresolved = [records[item_id] for item_id in observed['recovery'].get('members', [])
                      if item_id in records and records[item_id]['stored_state'] not in {'Awaiting acceptance', 'Completed', 'Accepted', 'Abandoned', 'Superseded'}]
        if len(unresolved) != len([item_id for item_id in observed['recovery'].get('members', [])
                                  if records.get(item_id, {}).get('stored_state') not in {'Awaiting acceptance', 'Completed', 'Accepted', 'Abandoned', 'Superseded'}]):
            raise ValueError('A crisis member is missing from the authoritative provider')
        report_items = report['items']
        if ({record['item_id'] for record in unresolved}
                != {item.get('item_id') for item in report_items if isinstance(item, dict)}
                or len(report_items) != len(unresolved)):
            raise ValueError('Unresolved crisis report must exactly cover nonterminal members')
        acknowledgments = []
        for record in unresolved:
            item = next(item for item in report_items if item.get('item_id') == record['item_id'])
            expected = {
                'item_id': record['item_id'], 'provider_revision': record['revision'],
                'lifecycle': record['stored_state'],
                'preventing_cause': record.get('preventing_cause'),
            }
            reported_path = Path(item.get('provider_path', ''))
            exact_path = self.repository / record['path']
            identities = item.get('canonical_task_ids')
            if (any(item.get(key) != value for key, value in expected.items())
                    or not reported_path.is_absolute() or reported_path.resolve() != exact_path.resolve()
                    or not isinstance(identities, list)
                    or not set(record.get('canonical_task_ids', [])).issubset(identities)
                    or any(not isinstance(identity, str) or not identity for identity in identities)):
                raise ValueError('Unresolved crisis report differs from an exact provider revision')
            if (record['active'] and record['stored_state'] == 'Blocked'
                    and record['effective_state'] == 'Blocked'):
                acknowledgments.append({
                    'item_id': record['item_id'], 'path': record['path'],
                    'revision': record['revision'], 'stored_state': record['stored_state'],
                    'effective_state': record['effective_state'],
                    'preventing_cause': record.get('preventing_cause'),
                    'canonical_task_ids': record.get('canonical_task_ids', []),
                    'reported_canonical_identities': identities,
                })
        anchor = next((record['path'] for attempt, record in reversed(delivered)
                       if Path(attempt['repository']).resolve() == self.repository), None)
        if not anchor:
            raise ValueError('Conditional exit requires a completed anchor in the current provider')
        return {
            'method': 'user-authorized-three-consecutive-deliveries',
            'user_authority': authority,
            'attempt_window': {'reference': reference,
                               'attempt_ids': [attempt['attempt_id'] for attempt in attempts],
                               'verified_item_ids': [attempt['item_id'] for attempt in attempts[-3:]]},
            'unresolved_items_report': document['unresolved_items_report'],
            'execution_reconciliation': document['execution_reconciliation'],
            'current_primary_checks': current_checks,
            'acknowledged_records': acknowledgments,
            'anchor': anchor,
        }

    def _conditional_reference(self, observed: dict) -> dict | None:
        reference = self.authority.get('conditional_recovery_exit')
        if reference is None:
            return None
        if not isinstance(reference, dict) or set(reference) != {
                'epoch', 'attempt_window_started_at', 'current_primary_checks',
                'required_combined_scopes', 'path', 'sha256'}:
            raise ValueError('Conditional recovery exit authority is invalid')
        return reference if reference['epoch'] == observed.get('epoch') else None

    def _conditional_check_specs(self, observed: dict,
                                 attempts: list[dict] | None = None) -> list[dict]:
        reference = self._conditional_reference(observed)
        if reference is None:
            raise ValueError('Conditional recovery exit authority names a different epoch')
        checks = reference.get('current_primary_checks')
        combined = reference.get('required_combined_scopes')
        if (not isinstance(checks, list) or not checks
                or any(not isinstance(check, dict) or set(check) != {'scope', 'argv'}
                       or not isinstance(check.get('scope'), str) or not check['scope']
                       or not isinstance(check.get('argv'), list) or not check['argv']
                       or any(not isinstance(arg, str) or not arg for arg in check['argv'])
                       for check in checks)
                or len({check['scope'] for check in checks}) != len(checks)
                or not isinstance(combined, list)
                or len(combined) != len(set(combined))
                or any(not isinstance(scope, str) or not scope.startswith('combined:')
                       for scope in combined)):
            raise ValueError('Conditional exit requires bound current-primary checks')
        if attempts is None:
            document = self._bound_json({'path': reference['path'], 'sha256': reference['sha256']},
                                        'Conditional recovery exit')
            attempts = document.get('attempt_window', {}).get('attempts', [])
        local_items = {
            attempt.get('item_id') for attempt in attempts
            if isinstance(attempt, dict) and attempt.get('outcome') == 'verified_delivery'
            and Path(attempt.get('repository', '')).is_absolute()
            and Path(attempt['repository']).resolve() == self.repository
        }
        required = {f'delivery:{item_id}' for item_id in local_items if item_id}
        required.update(combined)
        if not required or {check['scope'] for check in checks} != required:
            raise ValueError('Conditional checks do not cover every configured local delivery scope')
        return [{'scope': check['scope'],
                 'argv': [str(self.config.python_executable) if arg == '{python}' else arg
                          for arg in check['argv']]}
                for check in checks]

    def _conditional_delivery_repositories(self, observed: dict) -> list[Path]:
        reference = self._conditional_reference(observed)
        if reference is None:
            return [self.repository]
        document = self._bound_json({'path': reference.get('path'), 'sha256': reference.get('sha256')},
                                    'Conditional recovery exit')
        attempts = document.get('attempt_window', {}).get('attempts', [])
        repositories = {self.repository}
        for attempt in attempts:
            if isinstance(attempt, dict) and attempt.get('outcome') == 'verified_delivery':
                repository = Path(attempt.get('repository', ''))
                if not repository.is_absolute() or repository.is_symlink() or not repository.is_dir():
                    raise ValueError('Delivery repository is unavailable')
                repositories.add(repository.resolve())
        return sorted(repositories, key=lambda path: str(path))


    def _record(self, item, expected_revision, expected_state):
        snapshot = inventory(self.repository)
        if snapshot['errors']:
            raise ValueError(f'Invalid authoritative backlog: {snapshot["errors"]}')
        matches = [r for r in snapshot['items'] if r['item_id'] == item.item_id]
        if len(matches) != 1:
            raise ValueError('Work Item ID must resolve exactly once')
        record = matches[0]
        if record['path'] != item.provider_path or record['revision'] != expected_revision or record['stored_state'] != expected_state:
            raise ValueError('Stale provider revision, path, or lifecycle')
        if record['series'] or len(PurePosixPath(record['path']).parts) != 3 or record['completion'] != 'main-branch':
            raise ValueError('This bridge supports standalone main-branch records; route series through its configured provider')
        self._path(record['path'])
        return record

    def validate_run(self, run_id: str, items: list[ItemRequest]) -> dict:
        self.ledger.check_halt()
        self._authority()
        if not items or len({i.item_id for i in items}) != len(items):
            raise ValueError('A nonempty unique item selection is required')
        automatic = self.authority.get('automatic_recovery') is True
        if not automatic and git(self.repository, 'rev-parse', 'HEAD').stdout.strip() != self.authority.get('primary_head'):
            raise ValueError('Activation packet primary HEAD is stale')
        if automatic and git(self.repository, 'merge-base', '--is-ancestor', self.authority.get('primary_head', ''), 'HEAD', check=False).returncode:
            raise ValueError('Activation primary HEAD is not an ancestor of current primary')
        snapshot = inventory(self.repository)
        if any(r['active'] and r['stored_state'] in {'Starting', 'Running', 'Stalled', 'Awaiting Review'} for r in snapshot['items']):
            raise ValueError('Existing canonical executions require Coordinator reconciliation')
        approved = {r['item_id']: r for r in self.authority.get('items', [])}
        if (not automatic and set(approved) != {i.item_id for i in items}) or not {i.item_id for i in items}.issubset(approved):
            raise ValueError('Activation packet selection differs')
        mode = self.observe_mode() if automatic else None
        if mode and mode['mode'] == 'SOLO':
            if len(items) != 1:
                raise ValueError('SOLO permits exactly one item')
            if mode['epoch']:
                self._recovery_member(items[0])
        paths = set()
        for item in items:
            record = self._record(item, item.provider_revision, 'Ready')
            expected = {'item_id': item.item_id, 'provider_path': item.provider_path,
                        'provider_revision': item.provider_revision, 'allowed_paths': list(item.allowed_paths), 'test_argv': list(item.test_argv)}
            if any(approved[item.item_id].get(k) != v for k, v in expected.items() if not (automatic and k == 'provider_revision')):
                raise ValueError('Item scope differs from activation packet')
            if not record['eligible'] or record['canonical_task_ids']:
                raise ValueError('Item requires dependency or canonical-owner reconciliation')
            if not item.allowed_paths or not item.test_argv or paths.intersection(item.allowed_paths):
                raise ValueError('Each item requires disjoint exact paths and tests')
            for name in item.allowed_paths:
                self._path(name)
                if name == 'PROJECT.yaml' or name.startswith('backlog/'):
                    raise ValueError('Candidate cannot modify provider policy or backlog')
            paths.update(item.allowed_paths)
        return self.ledger.perform(f'{quote(run_id, safe="")}/project/authorization', {'authority': self.authority, 'items': [i.to_dict() for i in items]}, lambda: {'validated': True, 'primary_head': self.authority['primary_head']})

    def _claim(self, run_id, item, suffix, **scope):
        if self._crisis():
            self._recovery_member(item)
            return None
        allocation = self.ledger.perform(f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}/claim-id/{suffix}', {'scope': scope}, lambda: {'claim_id': 'backlog-' + str(uuid4())})
        claim_id = allocation['claim_id']
        def acquire():
            self._authority()
            result = self.claims.acquire(claim_id=claim_id, agent='Northstar', task=f'{quote(run_id, safe="")}/{item.item_id}', root_task_id=run_id, **scope)
            result = result.get('result', result)
            if result.get('schema_version') == 2 and result.get('outcome') == 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED' and result.get('journal', {}).get('path'):
                return result
            if result.get('schema_version') != 2 or result.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED' or not all(k in result for k in ('claim', 'registry', 'target')):
                raise ValueError(f'Claim acquisition not proven: {result.get("outcome")}')
            return result
        receipt = self.ledger.perform(f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}/claim/{suffix}', {'claim_id': claim_id, **scope}, acquire)
        if receipt.get('outcome') == 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED':
            raise ClaimDenied(receipt)
        return claim_id

    def retry_denied_integration_claim(self, run_id, item, request_id, *, prior_request_id='', check_only=False):
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        denied_op = prefix + '/claim/integration-paths'
        if prior_request_id:
            denied_op += '/retry/' + prior_request_id
        denied = self.ledger.lookup(denied_op)
        identity = self.ledger.lookup(prefix + '/claim-id/integration-paths')
        if not denied or denied.get('outcome') != 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED' or not identity:
            raise ValueError('Exact conclusive denied claim receipt is missing')
        claim_id = identity['claim_id']
        status = self.claims.status()
        status = status.get('result', status)
        if status.get('schema_version') != 2 or status.get('outcome') != 'STATUS' or not isinstance(status.get('claims'), list):
            raise ValueError('Current claim status is unavailable')
        if any(claim.get('claim_id') == claim_id for claim in status['claims']):
            raise ValueError('Denied claim identity was acquired; reconcile ownership')
        retries = self.ledger.receipts(prefix + '/claim/integration-paths/retry/')
        if (prior_request_id and (not retries or list(retries)[-1] != denied_op)) or (not prior_request_id and retries):
            raise ValueError('Latest conclusive denied claim receipt differs')
        journal = denied.get('journal', {})
        path = Path(journal.get('path', ''))
        if (not path.is_absolute() or path.is_symlink() or not path.is_file()
                or not path.resolve().is_relative_to(self.repository)
                or not journal.get('event_id')):
            raise ValueError('Denied claim journal binding is missing')
        events = [json.loads(line) for line in path.read_text().splitlines()]
        matches = [i for i, event in enumerate(events) if event.get('event_id') == journal['event_id']]
        if (len(matches) != 1 or events[matches[0]].get('claim_id') != claim_id
                or events[matches[0]].get('outcome') not in {'WAIT', 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED'}):
            raise ValueError('Denied claim journal event differs')
        timestamp = events[matches[0]].get('timestamp')
        if not isinstance(timestamp, str) or datetime.fromisoformat(timestamp.replace('Z', '+00:00')).date() != datetime.now(timezone.utc).date():
            raise ValueError('Denied claim journal coverage does not include current UTC day')
        if any(event.get('claim_id') == claim_id and event.get('outcome') in {'SHARED_CHECKOUT_ACQUIRED', 'ACQUIRED'}
               for event in events[matches[0] + 1:]):
            raise ValueError('Denied claim identity was acquired after WAIT')
        if check_only:
            return claim_id
        fields = {'claim_id': claim_id, 'agent': 'Northstar',
                  'task': f'{quote(run_id, safe="")}/{item.item_id}', 'root_task_id': run_id,
                  'project_files': True, 'scope_reason': 'Integrate accepted candidate on configured primary'}
        def acquire():
            result = self.claims.acquire(**fields)
            result = result.get('result', result)
            if result.get('schema_version') != 2 or result.get('outcome') not in {'SHARED_CHECKOUT_ACQUIRED', 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED'} or not result.get('journal', {}).get('path'):
                raise ValueError('Retried claim admission is uncertain')
            if result['outcome'] == 'SHARED_CHECKOUT_ACQUIRED' and (result.get('claim', {}).get('claim_id') != claim_id
                                                                    or not all(key in result for key in ('registry', 'target'))):
                raise ValueError('Retried claim identity or ownership differs')
            return result
        receipt = self.ledger.perform(prefix + '/claim/integration-paths/retry/' + request_id,
                                      {**fields, 'denied_event_id': journal['event_id']}, acquire)
        if receipt['outcome'] == 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED':
            raise ClaimDenied(receipt)
        return claim_id

    def _release(self, run_id, item, claim_id, disposition=None):
        if self._crisis():
            self._recovery_member(item)
            return
        def release():
            self._authority()
            result = self.claims.release(claim_id, **({'disposition': disposition} if disposition else {}))
            result = result.get('result', result)
            if result.get('schema_version') != 2 or result.get('outcome') != 'RELEASED':
                raise ValueError('Claim release outcome is uncertain')
            return result
        self.ledger.perform(f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}/release/{claim_id}', {'claim_id': claim_id, 'disposition': disposition}, release)

    def _live_claim(self, expected: dict, *, enforce_deadline: bool = True) -> dict:
        """A saved receipt identifies ownership; only current helper status proves it."""
        self._authority()
        if self._crisis():
            raise ValueError('Claim observation is prohibited during active recovery')
        result = self.claims.status()
        result = result.get('result', result)
        if result.get('schema_version') != 2 or result.get('outcome') != 'STATUS' or not isinstance(result.get('claims'), list):
            raise ValueError('Fresh claim status is unavailable')
        matches = [c for c in result['claims'] if c.get('claim_id') == expected.get('claim_id')]
        if len(matches) != 1 or not expected.get('incarnation_id'):
            raise ValueError('Live claim ownership is not proven')
        claim = matches[0]
        keys = ('claim_id', 'incarnation_id', 'agent', 'root_task_id', 'work_item_id', 'activity', 'resources')
        if any(claim.get(key) != expected.get(key) for key in keys):
            raise ValueError('Live claim ownership changed')
        deadline = claim.get('deadline')
        if deadline and enforce_deadline:
            stop = datetime.fromisoformat(deadline['hard_stop_at'].replace('Z', '+00:00'))
            if stop <= datetime.now(timezone.utc) or claim.get('deadline_status', {}).get('overdue'):
                raise ValueError('Live model claim deadline reached')
        return claim

    def guard_worker(self, run_id: str, item: ItemRequest) -> None:
        """Call only for new worker effects, including immediately before GO."""
        self.ledger.check_halt()
        self._authority()
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        running = self.running_binding(run_id, item)
        if not running:
            raise ValueError('Missing accepted provider execution')
        self._record(item, running['provider_revision'], 'Running')
        if self._crisis():
            self._recovery_member(item)
            return
        receipt = self.work_binding(run_id, item)
        if not receipt:
            raise ValueError('Missing work claim acquisition evidence')
        self._live_claim(receipt['claim'])
        self._guard_model(run_id)

    def guard_coordinator(self, run_id: str) -> None:
        self.ledger.check_halt()
        self._authority()
        if not self._crisis():
            self._guard_model(run_id)

    def _guard_model(self, run_id):
        with self._model_lock:
            scope = self._model_scope
            if scope is None or scope['run_id'] != run_id:
                raise ValueError('Live worker requires a run model scope')
            if scope['receipt'] is None:
                self._authority()
                project = yaml.safe_load((self.repository / 'PROJECT.yaml').read_text())
                policy = project['resource_coordination'].get('deadline_policy', {})
                limits = policy.get('resource_classes', {}).get('live-model-evaluation', {})
                maximum = limits.get('maximum_duration_seconds')
                override = policy.get('resource_overrides', {}).get('live-model:codex:backlog', {})
                maximum = override.get('maximum_duration_seconds', maximum)
                if not isinstance(maximum, int) or maximum <= 0:
                    raise ValueError('Live model deadline policy is required')
                maximum = min(maximum, 14400)
                fields = dict(claim_id=scope['claim_id'], agent='Northstar', task=run_id, root_task_id=run_id,
                              resources=['live-model:codex:backlog'], resource_class='live-model-evaluation',
                              resource_id='live-model:codex:backlog', expected_duration_seconds=min(3600, maximum),
                              requested_hard_stop_duration_seconds=maximum)
                def acquire():
                    result = self.claims.acquire(**fields)
                    result = result.get('result', result)
                    if result.get('schema_version') != 2 or result.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED' or not result.get('claim', {}).get('deadline'):
                        raise ValueError('Live model claim acquisition not proven')
                    return result
                self.ledger.perform(scope['op_id'] + '/acquire', fields, acquire)
                scope['receipt'] = self.ledger.lookup(scope['op_id'] + '/acquire')
            self._live_claim(scope['receipt']['claim'])

    def release_stranded_model_scopes(self, run_id):
        """After terminal worker reconciliation, close exact old model leases."""
        prefix = f'{quote(run_id, safe="")}/model/'
        for op_id, acquisition in self.ledger.receipts(prefix).items():
            if not op_id.endswith('/acquire'):
                continue
            release_op = op_id[:-len('/acquire')] + '/release'
            if self.ledger.lookup(release_op):
                continue
            claim = acquisition.get('claim')
            if not claim:
                raise ValueError('Model lease acquisition binding is missing')
            self._live_claim(claim, enforce_deadline=False)
            def release():
                result = self.claims.release(claim['claim_id'])
                result = result.get('result', result)
                if result.get('schema_version') != 2 or result.get('outcome') != 'RELEASED':
                    raise ValueError('Stranded model lease release requires reconciliation')
                return result
            self.ledger.perform(release_op, {'claim_id': claim['claim_id']}, release)

    def stopped(self, run_id: str, item: ItemRequest, reason='Worker stopped', evidence=None, *, retry_request_id=None, expected_running=None) -> dict | None:
        """Conclusive worker endings durably release Running capacity as Blocked."""
        self.ledger.check_halt()
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        transition_id, running = self._running_transition(run_id, item)
        if not running:
            return None
        if expected_running is not None and any(expected_running.get(key) != running.get(key)
                                                for key in ('provider_revision', 'provider_path', 'provider_commit', 'state')):
            raise ValueError('Stopped checkpoint differs from current Running transition')
        request_id = transition_id.removeprefix('resume-') if transition_id != 'running' else ''
        if retry_request_id is not None and retry_request_id != request_id:
            raise ValueError('Stop request differs from current Running transition')
        suffix = 'blocked-retry-' + request_id if request_id else 'blocked'
        # Older receipts may use a cause-specific suffix. Reuse only the stop
        # bound to this exact Running revision, never a retained graph field.
        stops = [(op, receipt) for op, receipt in self.ledger.receipts(prefix + '/provider/blocked').items()
                 if self.ledger.effect(op)['intent'].get('old_revision') == running['provider_revision']]
        if len(stops) > 1:
            raise ValueError('Multiple stops bind the current Running transition')
        existing = stops[0][1] if stops else None
        if not stops and self.ledger.effect(prefix + '/provider/' + suffix) is not None:
            raise ValueError('Stop identity belongs to another Running transition')
        if existing and (existing.get('state') != 'Blocked' or existing.get('provider_path') != item.provider_path
                         or not existing.get('provider_revision') or not existing.get('provider_commit')):
            raise ValueError('Current stop binding differs')
        self._record(item, existing['provider_revision'] if existing else running['provider_revision'],
                     'Blocked' if existing else 'Running')
        receipt = self.work_binding(run_id, item)
        if not self._crisis():
            if not receipt or receipt.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED':
                raise ValueError('Current Running work acquisition is missing')
            claim_id = receipt['claim']['claim_id']
            released = self.ledger.lookup(prefix + '/release/' + claim_id)
            if existing and not released:
                raise ValueError('Current stop work release binding is missing')
            if released:
                if released.get('outcome') != 'RELEASED':
                    raise ValueError('Current work release is uncertain')
                status = self.claims.status()
                status = status.get('result', status)
                if (status.get('schema_version') != 2 or status.get('outcome') != 'STATUS'
                        or not isinstance(status.get('claims'), list)
                        or any(c.get('claim_id') == claim_id for c in status['claims'])):
                    raise ValueError('Stopped work release is not currently proven')
            else:
                self._live_claim(receipt['claim'])
                self._release(run_id, item, claim_id, 'blocked')
        if existing:
            return existing
        return self._transition(run_id, item, running['provider_revision'], 'Running', 'Blocked',
                                {'preventing_cause': reason, 'preservation': evidence or {}, 'next_action': 'Coordinator recovery decision'},
                                effect_suffix=suffix)

    @contextmanager
    def model_scope(self, run_id: str):
        """One shared lease per invocation, lazy until a worker actually needs it."""
        self.ledger.check_halt()
        if self._crisis():
            yield
            self.ledger.check_halt()
            return
        scope_id = str(uuid4())
        stop = threading.Event()
        scope = dict(run_id=run_id, claim_id='backlog-model-' + scope_id,
                     op_id=f'{quote(run_id, safe="")}/model/{scope_id}', receipt=None)
        with self._model_lock:
            if self._model_scope is not None:
                raise ValueError('Model scope already active')
            self._model_scope = scope
        def heartbeat():
            while not stop.wait(self.heartbeat_interval):
                try:
                    with self._model_lock:
                        if scope['receipt'] is None:
                            continue
                        self.ledger.check_halt()
                        self._live_claim(scope['receipt']['claim'])
                        result = self.claims.heartbeat(scope['claim_id'])
                        result = result.get('result', result)
                        if result.get('schema_version') != 2 or result.get('outcome') != 'HEARTBEAT':
                            raise ValueError('Model heartbeat not proven')
                except BaseException as exc:
                    report_failure('project.heartbeat', 'Project evidence could not be read', 'Check the project files and Git history.')
                    self.ledger.halt(f'Model lease requires reconciliation: {exc}')
                    return
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        conclusive = False
        try:
            yield
            self.ledger.check_halt()
            conclusive = True
        finally:
            stop.set()
            thread.join()
            try:
                if conclusive and scope['receipt'] is not None:
                    self.ledger.check_halt()
                    self._live_claim(scope['receipt']['claim'], enforce_deadline=False)
                    def release():
                        result = self.claims.release(scope['claim_id'])
                        result = result.get('result', result)
                        if result.get('schema_version') != 2 or result.get('outcome') != 'RELEASED':
                            raise ValueError('Model release requires reconciliation')
                        return result
                    self.ledger.perform(scope['op_id'] + '/release', {'claim_id': scope['claim_id']}, release)
            finally:
                with self._model_lock:
                    self._model_scope = None

    def _dirty(self, accepted):
        repo = self.repository
        if git(repo, 'diff', '--cached', '--name-only').stdout:
            raise ValueError('Primary index contains staged work')
        raw = git(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all').stdout
        entries = [e for e in raw.split('\0') if e]
        evidence = {}
        for entry in entries:
            if entry[:2] not in {' M', ' D', '??'}:
                raise ValueError('Ambiguous dirty primary path')
            name = entry[3:]
            if any(name == p or name.startswith(p + '/') or p.startswith(name + '/') for p in accepted):
                raise ValueError('Accepted path overlaps dirty primary state')
            path = self._path(name)
            if path.exists() and not path.is_file():
                raise ValueError('Dirty path cannot be captured as exact bytes')
            evidence[name] = {'status': entry[:2], 'sha256': hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None,
                              'mode': path.stat().st_mode if path.exists() else None,
                              'index': git(repo, 'ls-files', '--stage', '--', name).stdout}
        return evidence

    def _transition(self, run_id, item, old_revision, old_state, new_state, evidence, archive=None, *, effect_suffix=None, acceptance=None):
        suffix = new_state.lower()
        transition_id = effect_suffix or suffix
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        def action():
            with exclusive_lock(self.lock):
                self._authority()
                record = self._record(item, old_revision, old_state)
                paths = [item.provider_path] + ([archive] if archive else [])
                before = self._dirty(paths)
                expected_head = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
                path = self._path(item.provider_path)
                target = self._path(archive) if archive else path
                if archive and target.exists():
                    raise ValueError('Archive destination already exists')
                update = self._claim(run_id, item, transition_id + '-update', work_item_id=item.item_id, activity='update')
                files = self._claim(run_id, item, transition_id + '-paths', files=paths)
                if not self._crisis():
                    for kind in ('update', 'paths'):
                        receipt = self.ledger.lookup(prefix + '/claim/' + transition_id + '-' + kind)
                        if not receipt or receipt.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED':
                            raise ValueError('Transition claim acquisition is missing')
                        self._live_claim(receipt['claim'])
                self._authority()
                self._record(item, old_revision, old_state)
                if self._dirty(paths) != before:
                    raise ValueError('Primary dirt changed during claim acquisition')
                original_head = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
                if original_head != expected_head:
                    raise ValueError('Primary HEAD moved during provider claim acquisition')
                original = path.read_bytes()
                header, marker, body = original.partition(b'\n## ')
                header, count = re.subn(rb'(?m)^Status: [^\r\n]+', b'Status: ' + new_state.encode(), header)
                if count != 1:
                    raise ValueError('Provider header must contain one Status field')
                header = re.sub(rb'(?m)^Owner: [^\r\n]+', b'Owner: Northstar (LangGraph controller)', header)
                event = {'decision_owner': 'Dev Backlog Coordinator', 'execution_id': record.get('canonical_execution_id') or f'{quote(run_id, safe="")}/{item.item_id}', 'runtime': 'LangGraph', 'transition': f'{old_state} -> {new_state}', 'recorded_at': datetime.now(timezone.utc).isoformat(), **evidence}
                data = header + marker + body + b'\n\n## LangGraph Execution Evidence\n\n```json\n' + json.dumps(event, sort_keys=True).encode() + b'\n```\n'
                if acceptance is not None:
                    data += (b'\n\n## Delivery Acceptance\n\n```json\n'
                             + json.dumps(acceptance, sort_keys=True, separators=(',', ':')).encode()
                             + b'\n```\n')
                from .ui_evidence import rebase_links
                data = rebase_links(data.decode(), item.provider_path,
                                    archive or item.provider_path, item.item_id).encode()
                target.parent.mkdir(parents=True, exist_ok=True)
                if archive:
                    with target.open('xb') as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    path.unlink()
                else:
                    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                        temporary = Path(handle.name)
                    temporary.chmod(path.stat().st_mode)
                    temporary.replace(path)
                git(self.repository, 'add', '--', *paths)
                git(self.repository, 'commit', '--only', '-m', f'{item.item_id}: {new_state}', '--', *paths)
                sha = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
                if git(self.repository, 'rev-parse', f'{sha}^').stdout.strip() != original_head or set(git(self.repository, 'diff', '--no-renames', '--name-only', original_head, sha).stdout.splitlines()) != set(paths):
                    raise ValueError('Provider commit parent or exact changed paths differ')
                if git(self.repository, 'show', f'{sha}:{archive or item.provider_path}').stdout.encode() != data:
                    raise ValueError('Provider committed bytes differ')
                if self._dirty(paths) != before:
                    raise ValueError('Provider transaction changed unrelated dirt')
                if not self._crisis():
                    for kind in ('update', 'paths'):
                        self._live_claim(self.ledger.lookup(prefix + '/claim/' + transition_id + '-' + kind)['claim'])
                for claim in (files,):
                    self._release(run_id, item, claim)
                self._release(run_id, item, update, 'done')
                return {'provider_path': archive or item.provider_path, 'provider_revision': revision(archive or item.provider_path, data), 'provider_commit': sha, 'state': new_state}
        intent = {'old_revision': old_revision, 'evidence': evidence, 'archive': archive}
        if acceptance is not None:
            intent['acceptance'] = acceptance
        return self.ledger.perform(prefix + '/provider/' + transition_id, intent, action)

    def _running_transition(self, run_id, item):
        """The durable provider transition, shared by all recovery routes."""
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        resumed = self.ledger.receipts(prefix + '/provider/resume-')
        op = list(resumed)[-1] if resumed else prefix + '/provider/running'
        receipt = self.ledger.lookup(op)
        transition_id = op.removeprefix(prefix + '/provider/')
        if receipt:
            intent = self.ledger.effect(op)['intent']
            if (receipt.get('state') != 'Running' or receipt.get('provider_path') != item.provider_path
                    or not receipt.get('provider_revision') or not receipt.get('provider_commit')
                    or (transition_id != 'running' and intent.get('evidence', {}).get('resumption_request')
                        != transition_id.removeprefix('resume-'))):
                raise ValueError('Current Running transition binding differs')
        return transition_id, receipt

    def running_binding(self, run_id, item):
        return self._running_transition(run_id, item)[1]

    def latest_stop_binding(self, run_id, item):
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        stops = self.ledger.receipts(prefix + '/provider/blocked')
        return list(stops.values())[-1] if stops else None

    def work_binding(self, run_id, item):
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        transition_id, running = self._running_transition(run_id, item)
        suffix = 'resume-work-' + transition_id.removeprefix('resume-') if transition_id != 'running' else 'work'
        return self.ledger.lookup(prefix + '/claim/' + suffix) if running else None

    def validate_resume_blocked(self, run_id, item, request_id, revision):
        """Identify the exact provider state at a recovery/checkpoint boundary."""
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        op = prefix + '/provider/resume-' + request_id
        evidence = {'resumption_request': request_id,
                    'next_action': 'Continue original execution'}
        transition = self.ledger.effect(op)
        if transition is None:
            self._record(item, revision, 'Blocked')
            return None
        if transition['intent'] != {'old_revision': revision, 'evidence': evidence, 'archive': None}:
            raise ValueError('Conflicting recovery transition identity')
        receipt = transition['receipt']
        if receipt is None:
            raise ValueError('Recovery transition outcome is uncertain')
        if (receipt.get('state') != 'Running'
                or receipt.get('provider_path') != item.provider_path
                or not receipt.get('provider_revision')
                or not receipt.get('provider_commit')):
            raise ValueError('Conclusive Running transition binding is missing')
        self._record(item, receipt['provider_revision'], 'Running')
        if git(self.repository, 'merge-base', '--is-ancestor', receipt['provider_commit'], 'HEAD',
               check=False).returncode:
            raise ValueError('Recovery provider commit is no longer in primary history')
        return receipt

    def resume_blocked(self, run_id, item, request_id, revision):
        running = self.validate_resume_blocked(run_id, item, request_id, revision)
        if running is None:
            running = self._transition(run_id, item, revision, 'Blocked', 'Running',
                                       {'resumption_request': request_id, 'next_action': 'Continue original execution'},
                                       effect_suffix='resume-' + request_id)
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        suffix = 'resume-work-' + request_id
        scope = {'work_item_id': item.item_id, 'activity': 'work'}
        allocation_op = prefix + '/claim-id/' + suffix
        claim_op = prefix + '/claim/' + suffix
        allocation = self.ledger.effect(allocation_op)
        if allocation is not None and (allocation['intent'] != {'scope': scope}
                                       or allocation['receipt'] is None):
            raise ValueError('Recovery work allocation differs or is uncertain')
        claim = self.ledger.effect(claim_op)
        if claim is not None:
            if (allocation is None or claim['intent'] != {'claim_id': allocation['receipt']['claim_id'], **scope}
                    or claim['receipt'] is None
                    or claim['receipt'].get('outcome') != 'SHARED_CHECKOUT_ACQUIRED'):
                raise ValueError('Recovery work acquisition differs or is uncertain')
            self._live_claim(claim['receipt']['claim'])
        else:
            self._claim(run_id, item, suffix, **scope)
            if not self._crisis():
                receipt = self.ledger.lookup(claim_op)
                if not receipt or receipt.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED':
                    raise ValueError('Recovery work acquisition is missing')
                self._live_claim(receipt['claim'])
        return running

    def verify_temporary_ownership(self, run_id, item, receipt, files, claim_id):
        """Check immutable acquisition and current exact ownership or release."""
        claim = receipt.get('claim')
        if (receipt.get('schema_version') != 2
                or receipt.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED'
                or temporary_claim_files(claim) != frozenset(files)
                or not set(files).issubset(item.allowed_paths)
                or claim.get('claim_id') != claim_id or not claim.get('incarnation_id')
                or claim.get('agent') != 'Northstar' or claim.get('root_task_id') != run_id
                or claim.get('task') != f'{quote(run_id, safe="")}/{item.item_id}'):
            raise ValueError('Temporary claim acquisition binding differs')
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        release = self.ledger.effect(prefix + '/release/' + claim_id)
        if release is not None:
            if (release['intent'] != {'claim_id': claim_id, 'disposition': None}
                    or not release['receipt'] or release['receipt'].get('schema_version') != 2
                    or release['receipt'].get('outcome') != 'RELEASED'):
                raise ValueError('Temporary claim release is uncertain or conflicting')
            status = self.claims.status()
            status = status.get('result', status)
            if (status.get('schema_version') != 2 or status.get('outcome') != 'STATUS'
                    or not isinstance(status.get('claims'), list)
                    or any(entry.get('claim_id') == claim_id for entry in status['claims'])):
                raise ValueError('Temporary claim release is not reflected in current status')
            return release['receipt']
        live = self._live_claim(claim)
        if (temporary_claim_files(live) != frozenset(files)
                or any(live.get(key) != claim.get(key) for key in
                       ('task', 'worktree', 'branch', 'baseline_commit', 'parent_claim_id',
                        'checkout_topology', 'mode', 'claimed_at'))):
            raise ValueError('Live temporary claim scope or identity changed')
        return None

    def release_completed_scopes(self, run_id, item, claim_ids, candidate_sha):
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        acquisitions = self.ledger.receipts(prefix + '/claim/')
        if not claim_ids or len(set(claim_ids)) != len(claim_ids):
            raise ValueError('Exact completed temporary claim IDs are required')
        results = []
        for claim_id in claim_ids:
            matches = [(op, receipt) for op, receipt in acquisitions.items()
                       if receipt.get('claim', {}).get('claim_id') == claim_id]
            if len(matches) != 1 or '/claim/temporary-' not in matches[0][0]:
                raise ValueError('Temporary claim lacks unique native acquisition')
            request_id = matches[0][0].split('/claim/temporary-', 1)[1]
            claim = matches[0][1]['claim']
            files = temporary_claim_files(claim)
            if not files or not set(files).issubset(item.allowed_paths):
                raise ValueError('Temporary claim exceeds accepted exact file scope')
            binding = self.ledger.lookup(prefix + '/temporary-binding/' + request_id)
            if (not binding or binding.get('candidate_sha') != candidate_sha
                    or len(binding.get('files', [])) != len(files)
                    or set(binding['files']) != set(files)
                    or binding.get('claim_id') != claim_id):
                raise ValueError('Temporary claim candidate binding is missing or stale')
            released = self.verify_temporary_ownership(run_id, item, matches[0][1], files, claim_id)
            if released is None:
                # File-only claims must omit work-item disposition fields.
                self._release(run_id, item, claim_id)
            results.append(self.ledger.lookup(prefix + '/release/' + claim_id))
        return results

    def acquire_temporary_scope(self, run_id, item, request_id, files, candidate_sha, provider_revision, reason):
        """Acquire only the accepted item's exact file subset under a durable claim ID."""
        if (not request_id or not isinstance(request_id, str) or '/' in request_id
                or not candidate_sha or not provider_revision or not reason
                or not files or len(set(files)) != len(files)
                or not set(files).issubset(item.allowed_paths)):
            raise ValueError('Invalid exact temporary correction scope')
        for path in files:
            self._path(path)
        if self._crisis():
            raise ValueError('Temporary acquisition is prohibited during active recovery')
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        suffix = 'temporary-' + request_id
        allocation = self.ledger.perform(prefix + '/claim-id/' + suffix, {'scope': {'files': list(files)}},
                                         lambda: {'claim_id': 'backlog-' + str(uuid4())})
        binding = {'candidate_sha': candidate_sha, 'provider_revision': provider_revision,
                   'decision': reason,
                   'files': list(files), 'claim_id': allocation['claim_id']}
        # Keep the decision immutable even when admission conclusively returns WAIT.
        # An ownership binding is evidence of acquisition, so write it only after
        # the claim receipt proves ownership. Reentry after that receipt completes
        # the missing binding under the same request and allocation identity.
        self.ledger.perform(prefix + '/temporary-decision/' + request_id, binding, lambda: binding)
        claim_id = self._claim(run_id, item, suffix, files=list(files))
        claim = self.ledger.lookup(prefix + '/claim/' + suffix)
        if claim_id != allocation['claim_id'] or not claim:
            raise ValueError('Temporary claim acquisition binding differs')
        released = self.verify_temporary_ownership(run_id, item, claim, files, claim_id)
        if released:
            if (released.get('outcome') != 'RELEASED'
                    or self.ledger.lookup(prefix + '/temporary-binding/' + request_id) != binding):
                raise ValueError('Temporary claim release binding differs')
            return claim_id
        self.ledger.perform(prefix + '/temporary-binding/' + request_id, binding, lambda: binding)
        return claim_id

    def begin(self, run_id: str, item: ItemRequest) -> dict:
        if not self.ledger.lookup(f'{quote(run_id, safe="")}/project/authorization'):
            raise ValueError('Run has not passed authority validation')
        start = self._transition(run_id, item, item.provider_revision, 'Ready', 'Starting', {'reservation': f'{quote(run_id, safe="")}/{item.item_id}', 'next_action': 'Accept LangGraph root execution'})
        running = self._transition(run_id, item, start['provider_revision'], 'Starting', 'Running', {'accepted_execution': f'{quote(run_id, safe="")}/{item.item_id}', 'next_action': 'Implement and independently review immutable candidate'})
        work_claim = self._claim(run_id, item, 'work', work_item_id=item.item_id, activity='work')
        return {**running, 'work_claim': work_claim}

    def _completed_delivery(self, run_id: str, item_id: str) -> dict | None:
        """Find the latest successful original or native retry delivery for one item."""
        prefix = f'{quote(run_id, safe="")}/{quote(item_id, safe="")}/delivery'
        complete = None
        for op, receipt in self.ledger.receipts(prefix).items():
            if op != prefix and (not op.startswith(prefix + '/retry/')
                                 or not op[len(prefix + '/retry/'):]
                                 or '/' in op[len(prefix + '/retry/'):]):
                continue
            if receipt.get('verdict') != 'complete':
                continue
            effect = self.ledger.effect(op)
            intent = effect['intent'] if effect else None
            mapping = receipt.get('mapping') or {}
            if (not intent or intent.get('candidate_sha') != receipt.get('candidate_sha')
                    or mapping.get('source') != receipt.get('candidate_sha')
                    or mapping.get('target') != receipt.get('integration_sha')
                    or not any(row.get('item_id') == item_id and row.get('returncode') == 0
                               for row in receipt.get('tests', []))
                    or git(self.repository, 'merge-base', '--is-ancestor',
                           receipt['integration_sha'], 'HEAD', check=False).returncode):
                raise ValueError('Completed sibling delivery binding is missing or stale')
            complete = receipt
        return complete

    def _reconcile_delivery(self, run_id, item, delivery_op, binding, delivery):
        """Read a fully concluded delivery without repeating any external effect.

        A delivery receipt alone proves neither release nor provider closure.
        Partial/uncertain endings require reconciliation, not an implicit retry.
        """
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        effect = self.ledger.effect(delivery_op)
        if (effect['intent'] != {'candidate_sha': binding['candidate_sha'], 'base_sha': binding['base_sha']}
                or delivery.get('candidate_sha') != binding['candidate_sha']
                or delivery.get('verdict') not in {'blocked', 'complete'}):
            raise ValueError('Conclusive delivery binding differs')
        complete = delivery['verdict'] == 'complete'
        running = binding['running']
        if complete:
            transition_op = prefix + '/provider/completed'
            path = item.provider_path
        else:
            stops = [op for op in self.ledger.receipts(prefix + '/provider/blocked')
                     if (self.ledger.effect(op) or {}).get('intent', {}).get('old_revision') == running['provider_revision']]
            if len(stops) != 1:
                raise ValueError('Conclusive delivery stop receipt is missing or ambiguous')
            transition_op, path = stops[0], item.provider_path
            expected_intent = {'old_revision': running['provider_revision'], 'archive': None,
                               'evidence': {'preventing_cause': delivery.get('reason'), 'preservation': delivery,
                                            'next_action': 'Coordinator recovery decision'}}
        transition = self.ledger.effect(transition_op)
        terminal = transition['receipt'] if transition else None
        state = (terminal or {}).get('state') if complete else 'Blocked'
        if complete and state not in {'Awaiting acceptance', 'Completed'}:
            raise ValueError('Conclusive delivery provider receipt is missing or differs')
        if (not terminal or terminal.get('state') != state
                or terminal.get('provider_path') != path or not terminal.get('provider_revision')
                or not terminal.get('provider_commit')):
            raise ValueError('Conclusive delivery provider receipt is missing or differs')
        provider_path = self.repository / path
        head_record = git(self.repository, 'show', f'HEAD:{path}', check=False)
        terminal_record = git(
            self.repository, 'show', f'{terminal["provider_commit"]}:{path}', check=False,
        )
        try:
            current_bytes = provider_path.read_bytes()
            current_text = current_bytes.decode()
        except (OSError, UnicodeError):
            current_bytes, current_text = None, ''
        header = re.split(r'^## ', current_text, maxsplit=1, flags=re.M)[0]
        states = re.findall(r'^Status:\s*(.*?)\s*$', header, re.M)
        if (provider_path.is_symlink() or current_bytes is None
                or head_record.returncode or terminal_record.returncode
                or head_record.stdout.encode() != current_bytes
                or len(states) != 1 or states[0] != state
                or revision(path, current_bytes) != terminal['provider_revision']
                or git(self.repository, 'merge-base', '--is-ancestor',
                       terminal['provider_commit'], 'HEAD', check=False).returncode
                or revision(path, terminal_record.stdout.encode()) != terminal['provider_revision']):
            raise ValueError('Current delivery provider disposition differs')
        if not binding['crisis']:
            status = self.claims.status()
            status = status.get('result', status)
            if (status.get('schema_version') != 2 or status.get('outcome') != 'STATUS'
                    or not isinstance(status.get('claims'), list)):
                raise ValueError('Delivery ownership status is uncertain')
            active = {claim.get('claim_id') for claim in status['claims']}

            def released(acquisition, disposition):
                if not acquisition or acquisition.get('outcome') != 'SHARED_CHECKOUT_ACQUIRED':
                    raise ValueError('Delivery claim acquisition binding is missing')
                claim_id = acquisition.get('claim', {}).get('claim_id')
                release = self.ledger.effect(prefix + '/release/' + str(claim_id))
                if (not claim_id or not release or release['intent'] != {'claim_id': claim_id, 'disposition': disposition}
                        or not release['receipt'] or release['receipt'].get('schema_version') != 2
                        or release['receipt'].get('outcome') != 'RELEASED' or claim_id in active):
                    raise ValueError('Delivery claim release is missing or ownership differs')

            released(binding['work'], 'handoff' if complete else 'blocked')
            suffix = transition_op.removeprefix(prefix + '/provider/')
            for kind, disposition in (('update', 'done'), ('paths', None)):
                released(self.ledger.lookup(prefix + '/claim/' + suffix + '-' + kind), disposition)
            claim_op = prefix + '/claim/integration-paths'
            if binding['retry_request_id']:
                claim_op += '/retry/' + binding['retry_request_id']
            admission = self.ledger.effect(claim_op)
            allocation = self.ledger.lookup(prefix + '/claim-id/integration-paths')
            if (not admission or not admission['receipt'] or not allocation
                    or admission['intent'].get('claim_id') != allocation.get('claim_id')):
                raise ValueError('Delivery admission binding is missing')
            if delivery.get('reason') == 'Exact integration claim WAIT':
                if (admission['receipt'] != delivery.get('denied_claim')
                        or admission['receipt'].get('outcome') != 'CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED'
                        or allocation['claim_id'] in active
                        or self.ledger.effect(prefix + '/release/' + allocation['claim_id'])):
                    raise ValueError('Delivery WAIT differs from conclusive denied ownership')
            else:
                released(admission['receipt'], None)
        if complete:
            acceptance = transition.get('intent', {}).get('acceptance')
            if (not isinstance(acceptance, dict) or acceptance.get('schema_version') != 1
                    or acceptance.get('source_commit') != delivery.get('candidate_sha')
                    or acceptance.get('main_commit') != delivery.get('integration_sha')
                    or acceptance.get('state') != 'pending' or acceptance.get('decision') is not None
                    or re.fullmatch(r'[a-f0-9]{64}', str(acceptance.get('delivery_id'))) is None):
                raise ValueError('Completed delivery acceptance binding differs')
            expected_intent = {
                'old_revision': running['provider_revision'], 'archive': None,
                'evidence': {'delivery': delivery,
                             'next_action': 'Await explicit human acceptance or requested changes'},
                'acceptance': acceptance,
            }
            if (delivery.get('review') != binding['review'] or delivery.get('source_checks') != binding['test']
                    or delivery.get('mapping', {}).get('source') != binding['candidate_sha']
                    or delivery.get('mapping', {}).get('target') != delivery.get('integration_sha')
                    or not any(row.get('item_id') == item.item_id and row.get('returncode') == 0
                               for row in delivery.get('tests', []))
                    or not delivery.get('integration_sha')
                    or git(self.repository, 'merge-base', '--is-ancestor', delivery['integration_sha'], 'HEAD', check=False).returncode):
                raise ValueError('Completed delivery gates or integration binding differ')
        if transition['intent'] != expected_intent:
            raise ValueError('Conclusive delivery provider receipt is missing or differs')
        snapshot = inventory(self.repository)
        matches = [r for r in snapshot['items'] if r['item_id'] == item.item_id]
        if (snapshot['errors'] or len(matches) != 1 or matches[0]['path'] != path
                or matches[0]['revision'] != terminal['provider_revision']
                or matches[0]['stored_state'] != state):
            raise ValueError('Current delivery provider disposition differs')
        self._authority()
        return {**delivery, 'provider': terminal} if complete else delivery

    def deliver(self, run_id: str, item: ItemRequest, candidate_workspace: Path, candidate_sha: str, base_sha: str, test_callback, *, review_receipt: dict, test_receipt: dict, retry_request_id: str = '', expected_running: dict | None = None) -> dict:
        self.ledger.check_halt()
        if review_receipt.get('result', {}).get('verdict') != 'ACCEPT' or not review_receipt.get('session_id') or test_receipt.get('returncode') != 0:
            raise ValueError('Independent accepted review and successful source checks are required')
        running = self.running_binding(run_id, item)
        if not running:
            raise ValueError('Missing accepted provider execution')
        if expected_running is not None and any(expected_running.get(key) != running.get(key)
                                                for key in ('provider_revision', 'provider_path', 'provider_commit', 'state')):
            raise ValueError('Delivery checkpoint differs from current Running binding')
        prefix = f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}'
        delivery_op = prefix + '/delivery' + ('/retry/' + retry_request_id if retry_request_id else '')
        binding_op = prefix + '/delivery-binding/' + ('retry/' + retry_request_id if retry_request_id else 'original')
        binding = {'candidate_sha': candidate_sha, 'base_sha': base_sha, 'workspace': str(candidate_workspace),
                   'provider_path': item.provider_path, 'allowed_paths': list(item.allowed_paths),
                   'test_argv': list(item.test_argv), 'review': review_receipt, 'test': test_receipt,
                   'running': running, 'work': self.work_binding(run_id, item),
                   'retry_request_id': retry_request_id, 'crisis': self._crisis()}
        self.workspaces.assert_frozen(candidate_workspace, candidate_sha)
        existing = self.ledger.effect(delivery_op)
        if existing is not None:
            if existing['receipt'] is None or self.ledger.lookup(binding_op) != binding:
                raise ValueError('Delivery outcome or exact gate binding is unresolved')
            return self._reconcile_delivery(run_id, item, delivery_op, binding, existing['receipt'])
        # Only a genuinely new delivery requires Running and may mutate.
        self._authority()
        self._record(item, running['provider_revision'], 'Running')
        self.ledger.perform(binding_op, binding, lambda: binding)
        def integrate():
            with exclusive_lock(self.lock):
                self._authority()
                branch = self._topology()
                self._record(item, running['provider_revision'], 'Running')
                work_receipt = self.work_binding(run_id, item)
                if self._crisis():
                    self._recovery_member(item)
                else:
                    if not work_receipt:
                        raise ValueError('Missing work claim acquisition evidence')
                    self._live_claim(work_receipt['claim'])
                self.workspaces.assert_frozen(candidate_workspace, candidate_sha)
                if git(candidate_workspace, 'rev-parse', f'{candidate_sha}^').stdout.strip() != base_sha:
                    raise ValueError('Candidate must be one reviewed commit against its recorded base')
                changed = self.workspaces.validate(candidate_workspace, base_sha, item.allowed_paths)
                if not changed:
                    raise ValueError('No candidate contribution')
                before = self._dirty(changed)
                head = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
                if git(self.repository, 'diff', '--name-only', base_sha, head, '--', *changed).stdout:
                    raise ValueError('Approved contribution paths advanced on primary')
                try:
                    prior_request_id = ''
                    if retry_request_id:
                        decision = self.ledger.lookup(f'{quote(run_id, safe="")}/{quote(item.item_id, safe="")}/integration_recovery/' + retry_request_id)
                        if not decision or decision.get('candidate_sha') != candidate_sha:
                            raise ValueError('Exact integration recovery decision is missing')
                        prior_request_id = decision.get('denied_request_id', '')
                    files = (self.retry_denied_integration_claim(run_id, item, retry_request_id,
                                                                  prior_request_id=prior_request_id) if retry_request_id
                             else self._claim(run_id, item, 'integration-paths', project_files=True,
                                              scope_reason='Integrate accepted candidate on configured primary'))
                except ClaimDenied as denied:
                    report_failure('project.integrate', 'Project evidence could not be read', 'Check the project files and Git history.')
                    return {'verdict': 'blocked', 'reason': 'Exact integration claim WAIT',
                            'denied_claim': denied.receipt, 'candidate_sha': candidate_sha,
                            'next_action': 'Coordinator reconcile denied integration admission'}
                stage = self.workspaces.clone(self.repository, self.workspaces.root(run_id) / 'delivery' / component(item.item_id), head)
                git(stage, 'fetch', '--no-tags', str(candidate_workspace), candidate_sha)
                picked = git(stage, 'cherry-pick', candidate_sha, check=False)
                tests = []
                reason = 'Integration conflict' if picked.returncode else ''
                if not reason:
                    for selected in self.authority['items']:
                        previous = (None if selected['item_id'] == item.item_id
                                    else self._completed_delivery(run_id, selected['item_id']))
                        if selected['item_id'] == item.item_id or previous:
                            receipt = test_callback(stage, selected['test_argv'])
                            tests.append({'item_id': selected['item_id'], **receipt})
                            if receipt['returncode']:
                                reason = 'Combined integration tests failed'
                                break
                if reason:
                    result = {'verdict': 'blocked', 'reason': reason, 'tests': tests, 'candidate_sha': candidate_sha, 'integration_workspace': str(stage), 'next_action': 'Coordinator reconcile Running execution'}
                else:
                    accepted = git(stage, 'rev-parse', 'HEAD').stdout.strip()
                    self.workspaces.assert_frozen(stage, accepted)
                    if git(stage, 'diff', '--name-only', head, accepted).stdout.splitlines() != changed or git(stage, 'diff', '--name-only', candidate_sha, accepted, '--', *changed).stdout:
                        raise ValueError('Integrated contribution differs from accepted source bytes')
                    if git(self.repository, 'rev-parse', 'HEAD').stdout.strip() != head or self._dirty(changed) != before:
                        raise ValueError('Primary moved during integrated verification')
                    self._authority()
                    self._record(item, running['provider_revision'], 'Running')
                    if not self._crisis():
                        self._live_claim(work_receipt['claim'])
                    git(self.repository, 'fetch', '--no-tags', str(stage), accepted)
                    git(self.repository, 'merge', '--ff-only', '--no-edit', accepted)
                    if git(self.repository, 'rev-parse', 'HEAD').stdout.strip() != accepted or self._dirty(changed) != before:
                        raise ValueError('Primary delivery observation or dirt preservation failed')
                    result = {'verdict': 'complete', 'candidate_sha': candidate_sha, 'integration_sha': accepted, 'observed_branch': branch, 'integration_workspace': str(stage), 'tests': tests, 'preserved_dirty_paths': sorted(before), 'review': review_receipt, 'source_checks': test_receipt, 'mapping': {'strategy': 'cherry-pick', 'source': candidate_sha, 'target': accepted, 'paths': changed}}
                for claim in (files,):
                    self._release(run_id, item, claim)
                return result
        delivery = self.ledger.perform(delivery_op, {'candidate_sha': candidate_sha, 'base_sha': base_sha}, integrate)
        work_receipt = self.work_binding(run_id, item)
        work_claim = work_receipt['claim']['claim_id'] if work_receipt else None
        if delivery['verdict'] != 'complete':
            self.stopped(run_id, item, delivery['reason'], delivery, expected_running=running)
            return delivery
        self._release(run_id, item, work_claim, 'handoff')
        delivery_id = hashlib.sha256(canonical_json_bytes({
            'item_id': item.item_id, 'delivery_operation': delivery_op,
            'source_commit': delivery['candidate_sha'],
            'main_commit': delivery['integration_sha'],
        })).hexdigest()
        acceptance = {
            'schema_version': 1, 'delivery_id': delivery_id,
            'source_commit': delivery['candidate_sha'],
            'main_commit': delivery['integration_sha'],
            'delivered_at': datetime.now(timezone.utc).isoformat(),
            'state': 'pending', 'decision': None,
        }
        terminal = self._transition(
            run_id, item, running['provider_revision'], 'Running', 'Awaiting acceptance',
            {'delivery': delivery, 'next_action': 'Await explicit human acceptance or requested changes'},
            acceptance=acceptance, effect_suffix='completed',
        )
        return {**delivery, 'provider': terminal}

    def observe_mode(self) -> dict:
        """Fresh provider facts for the Coordinator, never a scheduling decision."""
        self._authority()
        snapshot = inventory(self.repository)
        events = [(e, r['path']) for r in snapshot['items'] for e in r['recovery_events']]
        events.sort(key=lambda pair: pair[0].get('recorded_at', ''))
        recovery, anchor = events[-1] if events else ({}, None)
        # Structured exit evidence closes historical epochs. Legacy mentions remain
        # unresolved only on nonterminal items, and retain their desktop identity.
        if not recovery:
            legacy = [r for r in snapshot['items'] if r['active'] and r['stored_state'] not in {'Awaiting acceptance', 'Completed', 'Accepted', 'Abandoned', 'Superseded'} and r['crisis_epochs']]
            bound = self.authority.get('legacy_recovery')
            if bound:
                evidence = []
                for source in bound.get('sources', []):
                    data = self._path(source['path']).read_bytes()
                    if hashlib.sha256(data).hexdigest() != source['sha256']:
                        raise ValueError('Legacy recovery source changed; Coordinator must reconcile its projection')
                    evidence.append(data.decode('utf-8'))
                combined = '\n'.join(evidence)
                members = bound.get('members', [])
                if not evidence or not members or bound['epoch'] not in combined or any(member not in combined for member in members):
                    raise ValueError('Legacy recovery membership is not bound to provider evidence')
                if bound.get('reset_event') not in combined:
                    raise ValueError('Legacy reset receipt is not present in bound provider evidence')
                selected = [r for r in snapshot['items'] if r['item_id'] in members]
                anchor = bound.get('anchor') or bound['sources'][0]['path']
                if anchor not in {record['path'] for record in snapshot['items']}:
                    raise ValueError('Legacy anchor is not an authoritative provider record')
                recovery = {'epoch': bound['epoch'], 'phase': 'legacy', 'members': members,
                            'reset_event': bound['reset_event'], 'source_refs': bound['sources'],
                            'canonical_task_ids': list(dict.fromkeys(t for r in selected for t in r['canonical_task_ids']))}
            elif legacy:
                recovery = {'epoch': legacy[-1]['crisis_epochs'][-1], 'phase': 'legacy',
                            'members': [r['item_id'] for r in legacy],
                            'canonical_task_ids': list(dict.fromkeys(t for r in legacy for t in r['canonical_task_ids']))}
        mode = 'SOLO' if recovery and recovery.get('phase') != 'exited' else 'MULTITASK'
        project = yaml.safe_load((self.repository / 'PROJECT.yaml').read_text())
        concurrent = project.get('project_setup', {}).get('concurrent_tasking', project.get('concurrent_tasking'))
        permitted = concurrent is None or concurrent is True or concurrent == 'Yes' or (isinstance(concurrent, dict) and concurrent.get('enabled') is True)
        capacity = min(self.config.concurrency, concurrent.get('capacity', self.config.concurrency)) if permitted and isinstance(concurrent, dict) else (self.config.concurrency if permitted else 1)
        if not permitted:
            mode = 'SOLO'
        conditional = self.authority.get('conditional_recovery_exit')
        effective_trigger = RecoveryPolicy.trigger(
            snapshot, acknowledgments=recovery.get('acknowledged_records', [])
            if recovery.get('phase') == 'exited' else [])
        return {'mode': mode, 'epoch': recovery.get('epoch') if recovery.get('phase') != 'exited' else None, 'recovery': recovery,
                'anchor': anchor, 'snapshot': snapshot, 'capacity': 1 if mode == 'SOLO' else capacity,
                'trigger': effective_trigger,
                'conditional_exit': ({'configured': True, 'epoch': conditional.get('epoch'),
                                      'attempt_window_started_at': conditional.get('attempt_window_started_at')}
                                     if isinstance(conditional, dict) else {'configured': False})}

    def _crisis(self):
        return self.authority.get('automatic_recovery') is True and bool(self.observe_mode()['epoch'])

    def _recovery_member(self, item):
        observed = self.observe_mode()
        recovery = observed['recovery']
        if recovery.get('phase') != 'active' or item.item_id not in recovery.get('members', []):
            raise ValueError('Item is not authorized in the active reset crisis set')
        other = [r for r in observed['snapshot']['items'] if r['active'] and r['stored_state'] in MUTATING and r['item_id'] != item.item_id]
        if other:
            raise ValueError('Another mutator prevents SOLO recovery')
        return observed

    def _recovery_event(self, run_id, anchor, event):
        """Append and commit policy evidence in the existing provider record."""
        operation = f'{quote(run_id, safe="")}/recovery/{event["epoch"]}/{event["phase"]}'
        existing = self.ledger.lookup(operation)
        if existing:
            return existing
        def write():
            with exclusive_lock(self.lock):
                self._authority()
                return self._commit_recovery_event(anchor, event)
        return self.ledger.perform(f'{quote(run_id, safe="")}/recovery/{event["epoch"]}/{event["phase"]}', {'anchor': anchor, 'event': event}, write)

    def _commit_recovery_event(self, anchor: str, event: dict) -> dict:
        """Commit one recovery event while the caller holds the provider lock."""
        before = self._dirty([anchor])
        path = self._path(anchor)
        original = path.read_bytes()
        data = original + b'\n\n## LangGraph Recovery Evidence\n\n```json\n' + json.dumps(event, sort_keys=True).encode() + b'\n```\n'
        original_head = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            temporary = Path(handle.name)
        temporary.chmod(path.stat().st_mode)
        temporary.replace(path)
        git(self.repository, 'add', '--', anchor)
        git(self.repository, 'commit', '--only', '-m', 'Record backlog recovery ' + event['phase'], '--', anchor)
        sha = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
        if (git(self.repository, 'rev-parse', f'{sha}^').stdout.strip() != original_head
                or git(self.repository, 'diff', '--no-renames', '--name-only', original_head, sha).stdout.splitlines() != [anchor]):
            raise ValueError('Recovery commit parent or changed paths differ')
        if git(self.repository, 'show', f'{sha}:{anchor}').stdout.encode() != data or self._dirty([anchor]) != before:
            raise ValueError('Recovery evidence commit verification failed')
        return {'provider_commit': sha, 'event': event}

    def declare_crisis(self, run_id: str, trigger: dict, items: list[ItemRequest], preservation: dict) -> dict:
        """Execute the agent's membership decision; never repeat an uncertain reset."""
        self.ledger.check_halt()
        observed = self.observe_mode()
        recovery = observed['recovery']
        if recovery.get('phase') == 'legacy':
            if not self.authority.get('legacy_recovery') or not observed.get('anchor') or not recovery.get('reset_event'):
                raise ValueError('Legacy adoption requires bound membership, anchor and original reset evidence')
            if self._model_scope is not None:
                raise ValueError('Joined model scope required for legacy adoption')
            event = {**recovery, 'phase': 'active', 'coordinator_task': run_id,
                     'decision_owner': 'Dev Backlog Coordinator',
                     'reset_receipt': {'outcome': 'RESET', 'event': recovery['reset_event'], 'imported': True},
                     'adoption': 'Codex Coordinator accepted existing provider epoch and original reset; no reset performed',
                     'recorded_at': datetime.now(timezone.utc).isoformat()}
            self._recovery_event(run_id, observed['anchor'], event)
            return self.observe_mode()
        if observed['epoch'] and recovery.get('phase') == 'active':
            return observed
        if observed['epoch'] and (recovery.get('phase') != 'declared' or recovery.get('coordinator_task') != run_id):
            raise ValueError('Existing crisis requires canonical execution reconciliation')
        proof = recovery.get('preservation', {}) if observed['epoch'] else preservation
        if proof.get('preserved') is not True or proof.get('no_active_mutators') is not True or self._model_scope is not None:
            raise ValueError('Preservation and joined model scope required before reset')
        if any(r['active'] and r['stored_state'] in MUTATING for r in observed['snapshot']['items']):
            raise ValueError('Active mutators prevent crisis reset')
        if observed['epoch']:
            # The saved declaration and effect key make a completed reset replay
            # its receipt. A missing receipt with an intent already halts above.
            event, anchor, epoch = recovery, observed['anchor'], observed['epoch']
        else:
            facts = observed['trigger']
            if not facts or not set(trigger.get('criteria', [])).intersection(facts['criteria']):
                raise ValueError('Declaration criterion is not observable')
            members = [item.item_id for item in items]
            approved = {item['item_id'] for item in self.authority['items']}
            records = {record['item_id']: record for record in observed['snapshot']['items']}
            if not members or len(members) != len(set(members)) or not set(members).issubset(approved):
                raise ValueError('Crisis set requires unique approved item scope')
            if not set(facts['blocked_items']).issubset(members):
                raise ValueError('Coordinator crisis set omits a currently Blocked item')
            if any(not records.get(member, {}).get('active') or records[member]['stored_state'] not in {'Ready', 'Blocked'} for member in members):
                raise ValueError('Selected crisis member requires canonical lifecycle reconciliation')
            if any(records[member]['stored_state'] != 'Blocked' for member in members) and 'sixty-minutes-no-verified-progress' not in facts['criteria']:
                raise ValueError('Unrelated Ready work cannot join a Blocked-item crisis')
            anchor = records[members[0]]['path']
            epoch = 'blocked-crisis-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            event = {'epoch': epoch, 'phase': 'declared', 'members': members, 'trigger': facts,
                     'coordinator_task': run_id, 'decision_owner': 'Dev Backlog Coordinator',
                     'preservation': proof, 'recorded_at': datetime.now(timezone.utc).isoformat()}
            self._recovery_event(run_id, anchor, event)
        def reset():
            result = self.claims.reset()
            result = result.get('result', result)
            if result.get('schema_version') != 2 or result.get('outcome') != 'RESET':
                raise ValueError('Crisis reset outcome requires reconciliation')
            return result
        receipt = self.ledger.perform(f'{quote(run_id, safe="")}/recovery/{epoch}/reset', {'epoch': epoch}, reset)
        self._recovery_event(run_id, anchor, {**event, 'phase': 'active', 'reset_receipt': receipt,
                                            'recorded_at': datetime.now(timezone.utc).isoformat()})
        return self.observe_mode()

    def begin_recovery(self, run_id: str, item: ItemRequest) -> ItemRequest:
        observed = self._recovery_member(item)
        record = next(r for r in observed['snapshot']['items'] if r['item_id'] == item.item_id)
        if record['canonical_task_ids']:
            raise ValueError('Resume the exact canonical desktop task instead of creating an execution')
        if record['stored_state'] == 'Blocked':
            result = self._transition(run_id, replace(item, provider_path=record['path']), record['revision'], 'Blocked', 'Ready',
                                      {'crisis_epoch': observed['epoch'], 'next_action': 'Resume canonical execution for bounded correction'})
            return replace(item, provider_path=result['provider_path'], provider_revision=result['provider_revision'])
        if record['stored_state'] != 'Ready':
            raise ValueError('Recovery requires a Blocked or already prepared Ready item')
        return replace(item, provider_path=record['path'], provider_revision=record['revision'])

    def exit_crisis(self, run_id: str, checks: list[dict]) -> dict:
        self.ledger.check_halt()
        observed = self.observe_mode()
        if not observed['epoch']:
            return observed
        operation = f'{quote(run_id, safe="")}/recovery/{observed["epoch"]}/exited'
        conditional_route = self._conditional_reference(observed) is not None
        request = {'checks': checks, 'conditional_route': conditional_route,
                   'conditional_recovery_exit': self.authority.get('conditional_recovery_exit')}
        def exit_under_lock():
            repositories = (self._conditional_delivery_repositories(observed)
                            if conditional_route else [self.repository])
            with ExitStack() as locks:
                for repository in repositories:
                    locks.enter_context(exclusive_lock(repository / '.git' / 'backlog-harness-provider.lock'))
                self.ledger.check_halt()
                self._authority()
                current = self.observe_mode()
                if current.get('epoch') != observed['epoch'] or current['recovery'].get('phase') != 'active' or self._model_scope is not None:
                    raise ValueError('Active reset epoch and joined model scope required')
                conditional = self._conditional_exit(current) if conditional_route else None
                RecoveryPolicy.validate_exit(current['snapshot'], current['recovery'], checks,
                                             conditional=conditional)
                approved = {record['item_id']: record for record in self.authority['items']}
                head = git(self.repository, 'rev-parse', 'HEAD').stdout.strip()
                if conditional is None:
                    for member in current['recovery']['members']:
                        expected = [str(self.config.python_executable) if arg == '{python}' else arg
                                    for arg in approved.get(member, {}).get('test_argv', [])]
                        if (not expected or not any(
                                check.get('item_id') == member and check.get('commit') == head
                                and list(check.get('argv', [])) == list(expected) for check in checks)):
                            raise ValueError('Combined checks must cover every crisis member on current main')
                    anchor = current['anchor']
                    event_extra = {}
                else:
                    expected_checks = conditional['current_primary_checks']
                    if (len(checks) != len(expected_checks)
                            or any(not any(check.get('commit') == head
                                           and check.get('scope') == expected['scope']
                                           and list(check.get('argv', [])) == expected['argv']
                                           for check in checks)
                                   for expected in expected_checks)):
                        raise ValueError('Conditional checks must cover bound commands on current main')
                    anchor = conditional.pop('anchor')
                    event_extra = {'conditional_exit': conditional,
                                   'acknowledged_records': conditional['acknowledged_records']}
                paths = [record['path'] for record in current['snapshot']['items']
                         if record['item_id'] in current['recovery']['members']]
                paths += [path for item_id in current['recovery']['members']
                          for path in approved.get(item_id, {}).get('allowed_paths', [])]
                if anchor not in paths:
                    paths.append(anchor)
                if git(self.repository, 'status', '--porcelain', '--', *paths).stdout:
                    raise ValueError('Every crisis path must be committed before exit')
                event = {**current['recovery'], **event_extra, 'phase': 'exited', 'checks': checks,
                         'final_main_commit': head,
                         'recorded_at': datetime.now(timezone.utc).isoformat()}
                return self._commit_recovery_event(anchor, event)
        self.ledger.perform(operation, request, exit_under_lock)
        return self.observe_mode()
