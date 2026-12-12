"""Bind browser decisions to observed records; delegate all mutation to the harness."""
from __future__ import annotations

from .delivery_acceptance import (
    canonical_decision_id,
    canonical_json_bytes,
    validate_delivery_action_result,
)
from .notifications import report_failure, resolve_failure
from .recovery_transaction import durable_replace

import hashlib
import contextvars
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading


def _write_submission_file(path, data):
    durable_replace(path, data, path.with_name(f'.{path.name}-{secrets.token_hex(8)}.tmp'))
    # The receipt and its containing directories must survive a restart.
    for directory in (path.parent, path.parent.parent, path.parent.parent.parent):
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _submission_runner_active(folder):
    try:
        with (folder / 'runner.lock').open('rb') as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def _run_submission_command(command, project, folder):
    """Keep the command's ownership and output intact across dashboard restart."""
    with (folder / 'runner.lock').open('ab') as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (folder / 'output.jsonl').open('wb') as stream:
            process = subprocess.Popen(
                [*command, str(folder / 'request.json')], cwd=project, stdout=stream,
                stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(owner.fileno(),),
            )
            return process.wait()


class _BrowserOperation:
    """Keep the browser ID bound to one exact request even after its form expires."""

    def __init__(self, directory, operation_id, token, decision):
        if not isinstance(operation_id, str) or re.fullmatch('[a-f0-9]{32}', operation_id) is None:
            raise ValueError('Invalid browser operation ID')
        self.path = directory / 'browser-operations' / operation_id
        self.digest = hashlib.sha256(canonical_json_bytes([token, decision])).hexdigest()

    def job(self):
        try:
            record = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return None
        if (record.get('digest') != self.digest
                or re.fullmatch('[a-f0-9]{64}', str(record.get('job'))) is None):
            raise ValueError('The browser operation identifies a different request')
        return record['job']

    def bind(self, job):
        existing = self.job()
        if existing == job:
            return
        if existing is not None:
            raise ValueError('The browser operation identifies a different job')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write_submission_file(self.path, canonical_json_bytes({'digest': self.digest, 'job': job}))


def bind_submission(directory, submission_id, job):
    """Retain the navigation receipt identity in addition to the stable operation ID."""
    if submission_id is None:
        return
    if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", submission_id):
        raise ValueError("Invalid submission identity")
    destination = directory / ("submission-" + submission_id + ".json")
    if destination.exists() and destination.read_text() != job:
        raise ValueError("Submission identity already belongs to another job")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write_submission_file(destination, job.encode())


class DecisionBridge:
    def __init__(self, project: Path, command: list[str], *, work_item_provider=None):
        if not isinstance(command, list) or not command or not all(isinstance(part, str) and part for part in command):
            raise ValueError('Decision command must be a nonempty argument list')
        self.project = project.resolve()
        from .work_item_provider import configured_provider
        self.provider = work_item_provider or configured_provider(self.project)
        self.command = list(command)
        self.directory = self.project / '.agent-ops' / 'dashboard-decisions'
        self.csrf = secrets.token_urlsafe(32)
        self.targets = {}
        self.jobs = {}
        self.active_jobs = set()
        self.blocked_targets = set()
        self.lock = threading.RLock()

    @staticmethod
    def _with_request_identity(value, request):
        """Publish the exact question revision a durable decision job belongs to."""
        observed = request.get('observed') if isinstance(request, dict) else None
        if not isinstance(observed, dict):
            return value
        revision, question = observed.get('revision'), observed.get('question')
        if not isinstance(revision, str) or not isinstance(question, str):
            return value
        target = {key: request[key] for key in ('project', 'item_id', 'workspace', 'observed') if key in request}
        binding = hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest()
        return {**value, 'request_identity': {'binding': binding, 'revision': revision, 'question': question}}

    def observe(self, items):
        bindings = {}
        targets = {}
        blocked_targets = set()
        if "decisions" not in self.provider.capabilities:
            return {"enabled": False, "reason": "Decisions are not supported by this provider.", "bindings": {}, "jobs": []}
        for item in items:
            target = self.provider.decision_target(item)
            if target is None:
                continue
            question = target["observed"]["question"]
            key = hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest()
            targets[key] = target
            if item.get("stored_state") == "Blocked":
                blocked_targets.add(key)
            from .transparency import _provider_text
            bindings[item['item_id']] = {'token':key, 'revision':item['revision'], 'question':_provider_text(question,4000)}
        with self.lock:
            self.targets = targets
            self.blocked_targets = blocked_targets
        saved = []
        all_read = True
        for folder in sorted(self.directory.glob('*'), key=lambda path: path.stat().st_mtime):
            if re.fullmatch('[a-f0-9]{64}', folder.name) and not folder.is_symlink():
                value = self.result(folder.name)
                if value:
                    saved.append(value)
                else:
                    all_read = False
        if all_read:
            resolve_failure("decisions.result")
        return {'enabled':True, 'csrf':self.csrf, 'bindings':bindings, 'jobs':saved}

    def submit(self, token, kind, answer, operation_id=None, *, submission_id=None):
        if not isinstance(kind, str) or kind not in {'allow','cancel','answer','retry_blocked'}:
            raise ValueError('Choose allow, cancel, answer, or retry_blocked')
        if kind in {'answer', 'retry_blocked'}:
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 8000:
                raise ValueError('Provide an answer of at most 8000 characters')
        elif answer is not None:
            raise ValueError('Only an answer or retry decision accepts text')
        decision = {'kind': kind, 'answer': answer}
        with self.lock:
            operation = _BrowserOperation(self.directory, operation_id, token, decision) if operation_id is not None else None
            if operation and (saved_job := operation.job()):
                bind_submission(self.directory, submission_id, saved_job)
                if (saved := self.result(saved_job)) is not None:
                    return saved
            if token not in self.targets:
                raise ValueError('The displayed request is no longer available; refresh it')
            if (kind == 'retry_blocked') != (token in self.blocked_targets):
                raise ValueError('Choose the action for the current item state')
            target = self.targets[token]
            payload = {**target, 'decision': decision}
            encoded = json.dumps(payload, sort_keys=True).encode()
            job = hashlib.sha256(encoded).hexdigest()
            if operation:
                operation.bind(job)
            bind_submission(self.directory, submission_id, job)
            folder = self.directory / job
            folder.mkdir(parents=True, exist_ok=True)
            request = folder / 'request.json'
            if request.exists() and request.read_bytes() != encoded:
                raise ValueError('A different decision is already saved for this request. Refresh before submitting another.')
            receipt = folder / 'result.json'
            if receipt.exists():
                value = json.loads(receipt.read_text())
                if not request.is_file():
                    raise ValueError('The saved decision request is missing. Refresh the item.')
                value = self._decision_receipt(job, payload, value, folder)
                value = self._with_request_identity(value, payload)
                self.jobs[job] = value
                return value
            _write_submission_file(request, encoded)
            value = self._with_request_identity(
                {'job':job, 'item_id':target['item_id'], 'status':'submitted', 'persisted':None,
                 'detail':'The work-item agent is checking and recording your decision.'}, payload)
            _write_submission_file(receipt, canonical_json_bytes(value))
            self.jobs[job] = value
            self.active_jobs.add(job)
            threading.Thread(target=contextvars.copy_context().run, args=(self._run, job, payload, folder), daemon=True).start()
            return value

    def retry(self, job, *, submission_id=None):
        """Replay only an unconfirmed saved request, retaining its exact identity."""
        if not isinstance(job, str) or not re.fullmatch('[a-f0-9]{64}', job):
            raise ValueError('Invalid saved decision')
        with self.lock:
            folder = self.directory / job
            if folder.is_symlink():
                raise ValueError('Invalid saved decision')
            payload = json.loads((folder / 'request.json').read_text())
            if (payload.get('project') != str(self.project)
                    or hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest() != job):
                raise ValueError('The saved request has changed. Refresh the item before submitting a decision.')
            value = self._with_request_identity(
                json.loads((folder / 'result.json').read_text()), payload)
            value = self._decision_receipt(job, payload, value, folder)
            bind_submission(self.directory, submission_id, job)
            self.jobs[job] = value
            if value.get('status') != 'unknown':
                return value
            output = folder / 'output.jsonl'
            if output.exists():
                output.rename(folder / f'output-{secrets.token_hex(8)}.jsonl')
            value = self._with_request_identity(
                {'job':job, 'item_id':payload['item_id'], 'status':'submitted',
                 'persisted':None, 'detail':'Retrying your saved answer; checking whether it was already recorded.'}, payload)
            self.jobs[job] = value
            (folder / 'result.json').write_text(json.dumps(value))
            self.active_jobs.add(job)
            threading.Thread(target=contextvars.copy_context().run, args=(self._run, job, payload, folder), daemon=True).start()
            return value

    @staticmethod
    def _command_result(job, request, expected_id, result, returncode=None):
        """Validate the same CLI receipt during collection and dashboard restart."""
        if (not isinstance(result, dict) or result.get('event') != 'decision_result'
                or any(result.get(key) != request[key] for key in ('project', 'item_id'))
                or result.get('decision_id') != expected_id):
            return None
        kind = request['decision']['kind']
        status = result.get('status')
        resolution = result.get('resolution')
        native = result.get('protocol') == 'human-submissions-v1'
        if native and (result.get('workspace') != request['workspace'] or not result.get('locator')):
            return None
        if status in ('applied', 'already_applied', 'already_resolved', 'saved'):
            if result.get('persisted') is not True or not result.get('state') or not result.get('revision'):
                return None
        if status in ('applied', 'already_applied'):
            expected = {'allow':'approved','cancel':'cancelled','answer':'answered','retry_blocked':'retry_requested'}[kind]
            pending = (native and kind in ('allow', 'answer') and resolution == 'none'
                       and result.get('state') == 'User Action Required')
            if returncode not in (None, 0) or (resolution != expected and not pending):
                return None
            if native and result.get('processing') != 'processed':
                return None
        elif status == 'already_resolved':
            if (kind == 'retry_blocked' or resolution not in ('approved', 'answered', 'cancelled')
                    or returncode not in (None, 3)):
                return None
        elif status == 'saved':
            processing = result.get('processing')
            if (not native or resolution != 'none'
                    or processing not in ('pending_assessment', 'publication_pending', 'in_progress', 'failed')
                    or returncode not in (None, 1 if processing == 'failed' else 0)):
                return None
            # The legacy client offers retry for an unknown processing outcome.
            status = 'unknown'
        elif status not in ('rejected', 'unknown'):
            return None
        value = {'job':job, **{key:result.get(key) for key in
                 ('item_id','decision_id','persisted','resolution','state','revision','detail')},
                 'status':status}
        if native:
            value['processing'] = result.get('processing')
        return value

    def _run(self, job, payload, folder):
        value = self._with_request_identity(
            {'job':job, 'item_id':payload['item_id'], 'status':'unknown', 'persisted':None,
             'detail':'No confirmed result was returned. Inspect the work-item record before retrying.'}, payload)
        try:
            output = folder / 'output.jsonl'
            returncode = _run_submission_command(self.command, self.project, folder)
            expected_id = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
            with output.open(errors='replace') as stream:
                for line in stream:
                    try:
                        result = json.loads(line)
                    except ValueError:
                        continue  # The command may write ordinary diagnostics to stderr.
                    confirmed = self._command_result(job, payload, expected_id, result, returncode)
                    if confirmed is not None:
                        value = self._with_request_identity(confirmed, payload)
        except (OSError, ValueError):
            report_failure('decisions._run', 'Decision evidence could not be read', 'Check the work item before retrying a decision.')
            pass
        with self.lock:
            self.active_jobs.discard(job)
            self.jobs[job] = value
            temporary = folder / 'result.tmp'
            temporary.write_text(json.dumps(value))
            temporary.replace(folder/'result.json')

    def _recover_command_result(self, job, request, value, folder):
        """Read a matching CLI acknowledgment before reporting uncertainty or replaying."""
        if job in self.active_jobs or value.get('status') != 'submitted':
            return value
        output = folder / 'output.jsonl'
        if not output.exists():
            return value
        expected = hashlib.sha256(json.dumps(
            request, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        with output.open('rb') as stream:
            offset = max(0, output.stat().st_size - 65536)
            if offset:
                stream.seek(offset - 1)
                if stream.read(1) != b'\n':
                    stream.readline(65536)
            lines = stream.read().decode(errors='replace').splitlines()
        confirmed = None
        for line in lines:
            try:
                result = json.loads(line)
            except ValueError:
                continue  # Command diagnostics can accompany the acknowledgment.
            candidate = self._command_result(job, request, expected, result)
            if candidate is not None:
                confirmed = candidate
        if confirmed is None:
            return value
        repaired = self._with_request_identity(confirmed, request)
        if repaired == value:
            return value
        temporary = folder / 'recovered-result.tmp'
        temporary.write_text(json.dumps(repaired))
        temporary.replace(folder / 'result.json')
        return repaired

    def _decision_receipt(self, job, request, value, folder):
        if value.get('status') == 'submitted' and _submission_runner_active(folder):
            return value
        receipt = self._recover_command_result(job, request, value, folder)
        if job not in self.active_jobs and receipt.get('status') == 'submitted':
            return {**receipt, 'status': 'unknown',
                    'detail': 'Dashboard restarted while the decision was processing. Retry the saved answer.'}
        return receipt

    def result(self, job):
        if not re.fullmatch('[a-f0-9]{64}', job):
            return None
        with self.lock:
            folder = self.directory / job
            if folder.is_symlink():
                return None
            try:
                value = json.loads((folder/'result.json').read_text())
                request = json.loads((folder/'request.json').read_text())
                if request.get('project') != str(self.project) or value.get('job') != job:
                    return None
                digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
                if digest != job:
                    return None
                value = self._decision_receipt(job, request, value, folder)
                if value.get('status') == 'submitted':
                    value = {**value, 'detail':'Your decision is saved for processing; no work-item update has been confirmed yet.'}
                value = self._with_request_identity(value, request)
                self.jobs[job] = value
                return value
            except (OSError, ValueError, KeyError, TypeError):
                report_failure('decisions.result', 'Decision evidence could not be read', 'Check the work item before retrying a decision.')
                return self.jobs.get(job)


class DeliveryActionBridge:
    """Persist exact delivery actions and delegate mutation to the configured runner."""

    protocol = 'delivery-actions-v1'

    def __init__(self, project: Path, command: list[str], *, work_item_provider=None):
        if not isinstance(command, list) or not command or not all(
                isinstance(part, str) and part for part in command):
            raise ValueError('Delivery action command must be a nonempty argument list')
        self.project = project.resolve()
        from .work_item_provider import configured_provider
        self.provider = work_item_provider or configured_provider(self.project)
        self.command = list(command)
        self.directory = self.project / '.agent-ops' / 'dashboard-delivery-actions'
        self.csrf = secrets.token_urlsafe(32)
        self.targets, self.jobs = {}, {}
        self.active = set()
        self.lock = threading.RLock()

    @staticmethod
    def _canonical(value):
        return canonical_json_bytes(value)

    def observe(self, items):
        supported, reason = self._capability()
        targets, bindings = {}, {}
        if supported:
            for item in items:
                target = self.provider.delivery_action_target(item)
                if target is None:
                    continue
                identity = {key: target[key] for key in ('project', 'item_id', 'workspace', 'observed')}
                token = hashlib.sha256(self._canonical(identity)).hexdigest()
                targets[token] = target
                bindings[item['item_id']] = {
                    'token': token, 'revision': target['observed']['revision'],
                    'delivery_id': target['observed']['delivery_id'],
                    'state': item['stored_state'], 'actions': target['actions'],
                }
        with self.lock:
            self.targets = targets
        saved = []
        try:
            folders = sorted(self.directory.glob('*'), key=lambda path: path.stat().st_mtime)
        except OSError:
            folders = []
        for folder in folders:
            if re.fullmatch(r'[a-f0-9]{64}', folder.name) and not folder.is_symlink():
                value = self.result(folder.name)
                if value:
                    saved.append(value)
        return ({'enabled': True, 'csrf': self.csrf, 'bindings': bindings, 'jobs': saved}
                if supported else
                {'enabled': False, 'reason': reason, 'bindings': {}, 'jobs': saved})

    def _capability(self):
        if 'delivery_actions' not in self.provider.capabilities:
            return False, 'Delivery actions are not supported by this provider.'
        if self.command[-1] != '--decision':
            return False, 'The configured decision runner cannot prove delivery-actions-v1 support.'
        try:
            process = subprocess.run(
                [*self.command[:-1], '--decision-capabilities'], cwd=self.project,
                capture_output=True, text=True, timeout=10, check=False,
            )
            events = []
            for line in process.stdout.splitlines():
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict) and value.get('event') == 'decision_capabilities':
                    events.append(value)
            if len(events) != 1 or process.returncode != 0:
                raise ValueError('Capability probe did not return one successful event')
            event = events[0]
            supported_protocols = event.get('supported_protocols')
            live_protocols = event.get('live_coordinator_protocols')
            standalone = event.get('standalone_protocols', [])
            if (not isinstance(event.get('project'), str) or not event['project']
                    or str(Path(event['project']).resolve()) != str(self.project)
                    or not isinstance(supported_protocols, list)
                    or not all(isinstance(value, str) for value in supported_protocols)
                    or not isinstance(live_protocols, list)
                    or not all(isinstance(value, str) for value in live_protocols)
                    or self.protocol not in supported_protocols
                    or not isinstance(standalone, list)
                    or not all(isinstance(value, str) for value in standalone)
                    or (self.protocol not in live_protocols and self.protocol not in standalone)):
                raise ValueError('Runner or live coordinator lacks delivery-actions-v1')
            return True, None
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            return False, 'The configured decision command is unavailable or incompatible. Check its configuration, then refresh.'

    @staticmethod
    def _validate_payload(kind, payload):
        fields = {
            'accept_delivery': set(),
            'request_changes': {'requested_changes'},
            'create_followup': {'title', 'type', 'requested_work'},
        }
        if kind not in fields or not isinstance(payload, dict) or set(payload) != fields[kind]:
            raise ValueError('Invalid delivery action fields')
        if any(not isinstance(value, str) or not value.strip() or len(value) > 8000
               for value in payload.values()):
            raise ValueError('Delivery action text must be nonempty and at most 8000 characters')
        if kind == 'create_followup' and payload['type'] not in {
                'Feature', 'Defect', 'Analysis', 'Investigation'}:
            raise ValueError('Unsupported follow-up work type')

    def submit(self, token, kind, payload, operation_id=None, *, submission_id=None):
        self._validate_payload(kind, payload)
        decision = {'kind': kind, 'payload': payload}
        with self.lock:
            operation = _BrowserOperation(self.directory, operation_id, token, decision) if operation_id is not None else None
            if operation and (saved_job := operation.job()):
                bind_submission(self.directory, submission_id, saved_job)
                if (saved := self.result(saved_job)) is not None:
                    return saved
            target = self.targets.get(token)
            if target is None or kind not in target['actions']:
                raise ValueError('The displayed delivery action is no longer available; refresh it')
            request = {
                'protocol': self.protocol, 'operation_id': operation_id or secrets.token_hex(16),
                **{key: target[key] for key in ('project', 'item_id', 'workspace', 'observed')},
                'decision': decision,
            }
            decision_id = hashlib.sha256(self._canonical(request)).hexdigest()
            if operation:
                operation.bind(decision_id)
            bind_submission(self.directory, submission_id, decision_id)
            folder = self.directory / decision_id
            folder.mkdir(parents=True, exist_ok=operation is not None)
            _write_submission_file(folder / 'request.json', self._canonical(request))
            value = {
                'job': decision_id, 'item_id': request['item_id'], 'decision_id': decision_id,
                'status': 'submitted', 'persisted': None, 'resolution': 'none',
                'state': '', 'revision': '', 'workspace': request['workspace'],
                'locator': request['observed']['locator'],
                'detail': 'The delivery action is saved for processing.',
                'protocol': self.protocol, 'operation_id': request['operation_id'],
                'created_item': None,
            }
            _write_submission_file(folder / 'result.json', self._canonical(value))
            self.jobs[decision_id] = value
            self.active.add(decision_id)
            threading.Thread(target=contextvars.copy_context().run,
                             args=(self._run, decision_id, request, folder), daemon=True).start()
            return value

    def retry(self, job, *, submission_id=None):
        if not isinstance(job, str) or re.fullmatch(r'[a-f0-9]{64}', job) is None:
            raise ValueError('Invalid saved delivery action')
        with self.lock:
            folder = self.directory / job
            if folder.is_symlink():
                raise ValueError('Invalid saved delivery action')
            request = json.loads((folder / 'request.json').read_text())
            if (request.get('project') != str(self.project)
                    or hashlib.sha256(self._canonical(request)).hexdigest() != job):
                raise ValueError('The saved delivery action changed')
            value = self.result(job)
            if value is None:
                raise ValueError('The saved delivery action receipt is unavailable')
            bind_submission(self.directory, submission_id, job)
            if value.get('status') != 'unknown':
                return value
            output = folder / 'output.jsonl'
            if output.exists():
                output.rename(folder / f'output-{secrets.token_hex(8)}.jsonl')
            value = {**value, 'status': 'submitted', 'persisted': None,
                     'resolution': 'none',
                     'detail': 'Retrying the identical saved delivery action.'}
            self.jobs[job] = value
            self.active.add(job)
            (folder / 'result.json').write_text(json.dumps(value, ensure_ascii=False))
            threading.Thread(target=contextvars.copy_context().run,
                             args=(self._run, job, request, folder), daemon=True).start()
            return value

    def _validated_result(self, request, result):
        decision_id = canonical_decision_id(request)
        submission = {**request, 'decision_id': decision_id}
        validate_delivery_action_result(submission, result)
        return {'job': decision_id, **result}

    def _run(self, job, request, folder):
        value = {**self.jobs[job], 'status': 'unknown', 'persisted': None,
                 'resolution': 'none',
                 'detail': 'No confirmed result was returned; retry the identical saved operation.'}
        try:
            output = folder / 'output.jsonl'
            returncode = _run_submission_command(self.command, self.project, folder)
            with output.open(errors='replace') as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get('event') == 'decision_result':
                        try:
                            candidate = {key: event.get(key) for key in {
                                'status', 'decision_id', 'item_id', 'persisted', 'resolution',
                                'state', 'revision', 'workspace', 'locator', 'detail', 'protocol',
                                'operation_id', 'created_item'}}
                            value = self._validated_result(request, candidate)
                        except ValueError:
                            continue
            if value['status'] in {'applied', 'already_applied'} and returncode != 0:
                value.update(status='unknown', persisted=None, resolution='none',
                             detail='The runner did not confirm successful publication.')
        except (OSError, ValueError):
            report_failure('decisions.delivery_action', 'Delivery action evidence could not be read',
                           'Check the work item before retrying the saved action.')
        with self.lock:
            self.active.discard(job)
            self.jobs[job] = value
            temporary = folder / 'result.tmp'
            temporary.write_text(json.dumps(value, ensure_ascii=False))
            temporary.replace(folder / 'result.json')

    def result(self, job):
        if not isinstance(job, str) or re.fullmatch(r'[a-f0-9]{64}', job) is None:
            return None
        with self.lock:
            folder = self.directory / job
            if folder.is_symlink():
                return None
            try:
                request = json.loads((folder / 'request.json').read_text())
                value = json.loads((folder / 'result.json').read_text())
                if (request.get('project') != str(self.project)
                        or hashlib.sha256(self._canonical(request)).hexdigest() != job
                        or value.get('job') != job):
                    return None
                if (value.get('status') == 'submitted' and job not in self.active
                        and not _submission_runner_active(folder)):
                    recovered = self._recover_output(request, folder)
                    value = recovered or {
                        **value, 'status': 'unknown', 'persisted': None,
                        'resolution': 'none',
                        'detail': ('Dashboard restarted while this delivery action was processing; '
                                   'retry the identical saved operation.'),
                    }
                    temporary = folder / 'recovered-result.tmp'
                    temporary.write_text(json.dumps(value, ensure_ascii=False))
                    temporary.replace(folder / 'result.json')
                self.jobs[job] = value
                readback = getattr(self.provider, 'delivery_action_readback', None)
                if (value.get('status') in {'rejected', 'unknown'}
                        and job not in self.active and callable(readback)):
                    recovered = readback({**request, 'decision_id': job})
                    if recovered is not None:
                        recovered = self._validated_result(request, recovered)
                        if recovered['status'] in {'applied', 'already_applied'}:
                            temporary = folder / 'recovered-result.tmp'
                            temporary.write_text(json.dumps(recovered, ensure_ascii=False))
                            temporary.replace(folder / 'result.json')
                            value = recovered
                self.jobs[job] = value
                return value
            except (OSError, ValueError, TypeError):
                return self.jobs.get(job)

    def _recover_output(self, request, folder):
        output = folder / 'output.jsonl'
        if not output.is_file():
            return None
        try:
            lines = output.read_text(errors='replace').splitlines()
        except OSError:
            return None
        recovered = None
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get('event') != 'decision_result':
                continue
            candidate = {key: event.get(key) for key in {
                'status', 'decision_id', 'item_id', 'persisted', 'resolution',
                'state', 'revision', 'workspace', 'locator', 'detail', 'protocol',
                'operation_id', 'created_item'}}
            try:
                recovered = self._validated_result(request, candidate)
            except ValueError:
                continue
        return recovered
