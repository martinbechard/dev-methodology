"""Incremental, read-only projection of project-local harness activity."""

from .notifications import report_failure, report_manual_interventions
from .notification_stream import observe_stream, record_scope
from .recovery_progress import recovery_records, summary
import sqlite3
import os
from collections import deque
import json
from pathlib import Path
import re
import threading
import contextvars
import time


class LiveMonitor:
    def __init__(self, project, state_dir=None, *, current_only=False, work_item_provider=None):
        self.project = Path(project).resolve()
        from .work_item_provider import configured_provider
        self.provider = work_item_provider or configured_provider(self.project)
        self.state_dir = Path(state_dir).resolve() if state_dir is not None else None
        self.current_only = current_only
        self.lock = threading.Lock()
        self.identity = None
        self.reset()

    def reset(self):
        self.offset = 0
        self.stream_generation = None
        self.run = None
        self.status = 'No recorded run'
        self.latest = None
        self.heartbeat = None
        self.interval = None
        self.agents = {}
        self.outcomes = {}
        self.running_history = deque(maxlen=4000)
        self.events = deque(maxlen=60)
        self.unblock_history = {}
        self.unblock_failures = {}
        self.unblock_store_error = False
        self.buffers = {}
        self.skipped = 0
        self.scheduling = {}

    @staticmethod
    def _scheduling(row, active):
        """Accept scheduling fields only as one internally consistent heartbeat."""
        revision = row.get('scheduling_revision')
        request_id = row.get('scheduling_request_id')
        mode = row.get('scheduling_mode')
        selected = row.get('selected_capacity')
        effective = row.get('effective_capacity')
        active_count = row.get('active_item_count')
        transition = row.get('scheduling_transition')
        integer = lambda value, minimum=0: isinstance(value, int) and not isinstance(value, bool) and value >= minimum
        # A slot remains assigned while its worker starts or finishes a checkpoint.
        assignments = row.get('active_items')
        if assignments is None:
            assignments = [agent for agent in active
                           if isinstance(agent, dict) and agent.get('role') == 'development']
        if not isinstance(assignments, list) or any(
                not isinstance(item, dict) or not isinstance(item.get('item'), str)
                or not item['item'] for item in assignments):
            return {}
        observed_count = len({item['item'] for item in assignments})
        if (not integer(revision) or mode not in {'solo', 'parallel'} or not integer(selected, 1)
                or selected > 8 or not integer(effective, 1) or effective != selected
                or not integer(active_count) or active_count != observed_count
                or transition not in {'applied', 'draining'}
                or (mode == 'solo') != (selected == 1)
                or (transition == 'draining') != (active_count > effective)
                or (request_id is not None and (not isinstance(request_id, str)
                    or re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', request_id) is None))):
            return {}
        return {'scheduling_revision': revision, 'scheduling_request_id': request_id,
                'scheduling_mode': mode, 'selected_capacity': selected,
                'effective_capacity': effective, 'active_item_count': active_count,
                'scheduling_transition': transition}

    def _safe(self, path):
        return not path.is_symlink() and path.resolve().is_relative_to(self.project)

    def _source(self):
        folders = ([self.state_dir] if self.state_dir is not None else
                   (self.project / '.agent-ops').glob('agentic-harness-*/run*'))
        selected, newest = None, -1
        for folder in folders:
            deployment = folder.parent / 'deployment.json'
            if folder.is_symlink() or deployment.is_symlink() or not deployment.is_file():
                continue
            if self.state_dir is None and not self._safe(folder):
                continue
            log = folder / 'activities.jsonl'
            if log.is_symlink():
                continue
            # A deployment can run with only a heartbeat or a recorded result.
            # An activity log can also disappear while its replacement is opened.
            for source in (log, folder/'heartbeat.json', folder/'dispatch-receipts.sqlite3',
                           folder/'blocked-recovery/dispatch-receipts.sqlite3'):
                if source.is_symlink() or not source.is_file():
                    continue
                try:
                    stamp = source.stat().st_mtime_ns
                except FileNotFoundError:
                    continue
                if stamp > newest:
                    selected, newest = log, stamp
        return selected

    def _agent(self, folder, invocation):
        if not isinstance(invocation, str) or not re.fullmatch('[a-f0-9]{32}', invocation):
            return None
        if invocation not in self.agents:
            request = {}
            path = folder / invocation / 'request.json'
            try:
                if self._safe(path) and path.stat().st_size < 65536:
                    request = json.loads(path.read_text())
            except (OSError, ValueError):
                report_failure('live_monitor._agent', 'Live activity could not be read', 'Check the harness activity source and reconnect.')
                pass
            if not isinstance(request, dict):
                request = {}
            item = request.get('item', {})
            self.agents[invocation] = {'id': invocation, 'role': request.get('role', 'agent'),
                'item': item.get('id') if isinstance(item, dict) else None, 'status': 'Observed'}
            if request.get('role') == 'access' and request.get('action') == 'ready':
                self.agents[invocation]['ready_target'] = request.get('target_item')
        return self.agents[invocation]

    def _worker_question(self, folder, invocation, item):
        """Read the pending question only from this invocation's assigned local worktree."""
        if not isinstance(invocation, str) or not re.fullmatch('[a-f0-9]{32}', invocation):
            return None
        try:
            request_path = folder / invocation / 'request.json'
            if not self._safe(request_path) or request_path.stat().st_size > 65536:
                return None
            assignment = json.loads(request_path.read_text()).get('item', {})
            if "worker_questions" not in self.provider.capabilities:
                return None
            return self.provider.worker_question(assignment, item)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            report_failure('live_monitor._worker_question', 'Live activity could not be read', 'Check the harness activity source and reconnect.')
            return None

    def _add(self, text, stamp, agent=None):
        self.events.append({'text': str(text)[:4000], 'time': stamp,
                            'role': agent.get('role') if agent else None,
                            'item': agent.get('item') if agent else None})

    def _new_run(self):
        offset, history, failures = self.offset, self.unblock_history, self.unblock_failures
        generation = self.stream_generation
        self.reset()
        self.offset, self.unblock_history, self.unblock_failures = offset, history, failures
        self.stream_generation = generation

    def _consume(self, row, folder, *, record_id=None):
        if not isinstance(row, dict):
            report_failure('live_monitor._consume', 'Live activity could not be read',
                           'Check the harness activity source and reconnect.', reason_code='malformed_stream', context={'stream_record_id': record_id})
            self.skipped += 1
            return
        # Older runners have no saved per-item result. Accept only lifecycle
        # events from an established controller without treating them as liveness.
        if self.current_only and row.get("event") in {"dispatched", "outcome"}:
            key = row.get("item")
            if self.run and self.run == row.get("run") and isinstance(key, str) and key:
                if row["event"] == "dispatched":
                    self.outcomes.pop(key, None)
                else:
                    try:
                        stamp = int(row["timeUnixNano"]) / 1e9
                    except (KeyError, ValueError, TypeError, OverflowError):
                        return
                    if stamp > 0 and isinstance(row.get("status"), str):
                        self.outcomes[key] = {"status": row["status"], "time": stamp}
            return
        # Control authority needs self-contained heartbeats, not historical agent output.
        if self.current_only and row.get('event') not in {
                'started', 'heartbeat', 'shutdown_started', 'shutdown_completed', 'exiting'}:
            return
        run = row.get('run')
        if run and self.run and run != self.run:
            # Decision commands share this log but do not replace the dispatcher.
            if row.get("event") != "started":
                return
            self._new_run()
        self.run = run or self.run
        try:
            stamp = int(row.get('timeUnixNano', 0)) / 1e9
        except (ValueError, TypeError, OverflowError):
            report_failure('live_monitor._consume', 'Live activity could not be read', 'Check the harness activity source and reconnect.', reason_code='malformed_stream', context={'invocation_id': row.get('invocation'), 'stream_record_id': record_id})
            stamp = None
        if stamp:
            self.latest = stamp
        event = row.get('event')
        agent = self._agent(folder, row.get('invocation'))
        if event == 'heartbeat':
            active = row.get('active_invocations', [])
            self.scheduling = self._scheduling(row, active) if isinstance(active, list) else {}
            if self.scheduling and isinstance(row.get('active_items'), list):
                self.scheduling['assigned_items'] = sorted({item['item'] for item in row['active_items']})
            if stamp:
                if self.heartbeat and stamp - self.heartbeat > 3 * (self.interval or 10):
                    self.running_history.append({'time': self.heartbeat + 3 * (self.interval or 10), 'count': None})
                count = len({value.get('item') for value in row.get('active_invocations', [])
                             if isinstance(value, dict) and value.get('role') == 'development' and value.get('item')})
                point = {'time': stamp, 'count': self.scheduling.get('active_item_count', count)}
                if (len(self.running_history) > 1 and self.running_history[-1]['count'] == count
                        and self.running_history[-2]['count'] == count
                        and int(self.running_history[-1]['time'] // 60) == int(stamp // 60)):
                    self.running_history[-1] = point
                else:
                    self.running_history.append(point)
            self.heartbeat = stamp
            interval = row.get('interval_seconds')
            self.interval = interval if isinstance(interval, (int, float)) and 0 < interval < 3600 else 10
            self.status = {'paused': 'Paused', 'active': 'Processing work', 'idle': 'Waiting for ready work'}.get(row.get('monitoring_status'), 'Monitoring')
            ids = {value.get('invocation') for value in active if isinstance(value, dict)}
            for value in self.agents.values():
                if value['id'] not in ids:
                    value['status'] = 'Finished'
            for value in active:
                if isinstance(value, dict):
                    observed = self._agent(folder, value.get('invocation'))
                    if observed:
                        observed.update(role=value.get('role', observed['role']), item=value.get('item'), status='Working')
        elif event in ('shutdown_started', 'shutdown_completed'):
            self.status = 'Stopping' if event == 'shutdown_started' else 'Stopped'
            if event == 'shutdown_completed':
                if stamp:
                    self.running_history.append({'time': stamp, 'count': 0})
                for value in self.agents.values():
                    value['status'] = 'Finished'
            reason = row.get('reason', '')
            explanation = {'cancelled': 'stop requested', 'completed': 'run finished',
                           'error': 'an error ended the run'}.get(reason, str(reason).replace('_', ' '))
            self._add(self.status + (': ' + explanation if explanation else ''), stamp)
        elif event == 'development_timeout':
            self._add('Agent timed out; delivery outcome is unknown', stamp, agent)
        elif event == 'agent_exited' and agent:
            agent['status'] = 'Finished'
            if row.get('exit_code') not in (None, 0) and not row.get('stop_requested'):
                self._add('Agent exited with code ' + str(row['exit_code']), stamp, agent)
        elif event == 'agent_result' and agent and row.get('result_state') in ('missing', 'invalid'):
            self._add('The agent returned no result' if row['result_state'] == 'missing'
                      else 'The agent returned a result the harness could not read', stamp, agent)
        elif event in ('interrupted', 'retry_pending', 'held'):
            self._add({'interrupted': 'Agent interrupted', 'retry_pending': 'Retry pending', 'held': 'Item put on hold'}[event] + ': ' + str(row.get('item', '')), stamp, agent)
        elif event == 'agent_started' and agent:
            agent.update(role=row.get('role', agent['role']), status='Working', started_at=stamp)
        elif event == 'agent_output' and agent:
            key = agent['id']
            pending = self.buffers.get(key, '') + str(row.get('text', ''))
            lines = pending.split('\n')
            self.buffers[key] = lines.pop()[-1_000_000:]
            for line in lines:
                # Agent stdout can contain ordinary text as well as JSON events.
                if not line.lstrip().startswith('{'):
                    continue
                try:
                    notification = json.loads(line)
                    payload = notification.get('payload', {})
                    item = payload.get('item', {})
                    if notification.get('method') == 'item/completed' and item.get('type') == 'agentMessage':
                        text = item.get('text', '')
                        # Structured final results already have concise lifecycle events.
                        if text and not text.lstrip().startswith('{'):
                            self._add(text, stamp, agent)
                    elif notification.get('method') == 'turn/completed':
                        agent['status'] = 'Finished'
                except (ValueError, TypeError, AttributeError):
                    report_failure('live_monitor._consume', 'Live activity could not be read', 'Check the harness activity source and reconnect.', reason_code='malformed_stream', context={'invocation_id': row.get('invocation'), 'stream_record_id': record_id})
                    continue
        elif event == 'agent_group_stopped' and agent:
            agent['status'] = 'Finished'
        elif event == 'merge_finished':
            role = 'merge' if event == 'merge_finished' else 'access'
            for value in self.agents.values():
                if value['role'] == role:
                    value['status'] = 'Finished'
            if event == 'merge_finished':
                self._add('Integration check: ' + str(row.get('outcome', 'finished')), stamp)
        elif event == 'evidence_dispatch' and row.get('action') == 'ready':
            self._add('Ready → Starting', stamp, {'item': row.get('item')})
        elif event in ('dispatch_result', 'dispatch_error') and row.get('action') == 'unblock':
            entry = summary(row.get('item'), stamp, row.get('detail'), failed=event == 'dispatch_error')
            if entry and stamp > self.unblock_history.get(entry['item'], {}).get('time', 0):
                self.unblock_history[entry['item']] = entry
                if event == 'dispatch_error':
                    self.unblock_failures[entry['item']] = entry
        elif event == 'dispatch_result' and row.get('action') == 'ready' and row.get('detail') == 'excluded':
            self._add('Starting → Blocked', stamp, {'item': row.get('item')})
        elif event == 'dispatched':
            self.status = 'Processing work'
            self._add('Worker started · Running', stamp, {'item': row.get('item')})
        elif event == 'outcome':
            if isinstance(row.get('item'), str):
                self.outcomes[row['item']] = {'status': row.get('status'), 'time': stamp}
                if row.get('status') == 'user_action_required':
                    self.outcomes[row['item']]['user_action'] = self._worker_question(folder, row.get('invocation'), row['item'])
            for value in self.agents.values():
                if value['role'] == 'development' and value['item'] == row.get('item'):
                    value['status'] = 'Finished'
            status = row.get('status')
            outcome = {'success': 'development finished; delivery is not yet confirmed',
                       'failed': 'development failed; check the recorded result before retrying',
                       'user_action_required': 'waiting for your decision'}.get(status, str(status).replace('_', ' '))
            self._add(str(row.get('item')) + ': ' + outcome, stamp)
        elif event == 'exiting':
            self.status = 'Stopped'
            for value in self.agents.values():
                value['status'] = 'Finished'
            self._add('Harness stopped', stamp)
        elif event in ('started', 'paused', 'resumed', 'no_ready_items'):
            self.status = {'started': 'Started', 'paused': 'Paused', 'resumed': 'Resumed',
                           'no_ready_items': 'Waiting for ready work'}[event]
            self._add(self.status, stamp)
        elif event and ('failed' in event or 'error' in event or 'timeout' in event):
            explanation = {
                'provider_error': 'The work item could not be read or updated. Check the harness log for the failed operation.',
                'dispatch_error': 'The harness could not start the selected work. Check the harness log before retrying.',
                'merge_error': 'The harness could not merge the changes. Check the merge result before retrying.',
            }.get(event, event.replace('_', ' ').capitalize())
            self._add(explanation, stamp, agent)
        # Bound retained invocation metadata without dropping currently active roles.
        if len(self.agents) > 200:
            for key in list(self.agents):
                if self.agents[key]['status'] == 'Finished':
                    self.agents.pop(key)
                    self.buffers.pop(key, None)
                    if len(self.agents) <= 150:
                        break

    def snapshot(self):
        try:
            return self._snapshot()
        except Exception:
            # A rolled-back observation must be replayed on the next request.
            with self.lock:
                self.reset()
                self.identity = None
            raise

    def _snapshot(self):
        with self.lock:
            path = self._source()
            if path is None:
                return {'available': False, 'events': [], 'agents': []}
            if not self.current_only:
                report_manual_interventions(self.project, path.parent)
            with observe_stream(path, publish=not self.current_only) as (stream, progress, exists):
                stat = os.fstat(stream.fileno()) if exists else None
                size = stat.st_size if stat else 0
                identity = (str(path), stat.st_ino if stat else None)
                if (identity != self.identity or size < self.offset or
                        (progress and self.stream_generation != progress.generation)):
                    self.reset()
                    self.identity = identity
                if progress:
                    # Another reader can detect truncation before this projection.
                    self.stream_generation = progress.generation
                if self.current_only and size - self.offset > 8_000_000:
                    # Discard old authority when skipping history. A later complete
                    # heartbeat must establish the current run and its full active set.
                    self.reset()
                    stream.seek(size - 8_000_000 - 1)
                    if stream.read(1) != b'\n':
                        boundary = stream.tell()
                        if not stream.readline(8_000_000).endswith(b'\n'):
                            stream.seek(boundary)
                    self.offset = stream.tell()
                if progress:
                    progress.skip_to(self.offset)
                stream.seek(self.offset)
                # Bound each refresh; subsequent requests catch up without rereading.
                start = self.offset
                while stream.tell() - start < 8_000_000:
                    position = stream.tell()
                    remaining = size - position if self.current_only else 8_000_001
                    if remaining <= 0:
                        break
                    line = stream.readline(min(8_000_001, remaining))
                    if not line:
                        break
                    if not line.endswith(b'\n'):
                        if len(line) > 8_000_000:
                            self.skipped += 1
                            while line and not line.endswith(b'\n'):
                                line = stream.readline(8_000_001)
                            self.offset = stream.tell()
                            if progress:
                                progress.skip_to(self.offset)
                        else:
                            stream.seek(position)
                        break
                    with record_scope(progress, position, line, publish=not self.current_only) as record_id:
                        try:
                            self._consume(json.loads(line), path.parent, record_id=record_id)
                        except (ValueError, UnicodeError):
                            report_failure('live_monitor.snapshot', 'Live activity could not be read', 'Check the harness activity source and reconnect.', reason_code='malformed_stream', context={'stream_record_id': record_id})
                            self.skipped += 1
                    self.offset = stream.tell()
            # New controllers replace one liveness snapshot. Older installations
            # still supply heartbeat rows through the activity stream above.
            current = path.with_name("heartbeat.json")
            if current.is_file() and self._safe(current):
                try:
                    row = json.loads(current.read_bytes()) if current.stat().st_size <= 65536 else {}
                    stamp = int(row.get("timeUnixNano", 0)) / 1e9
                    # Only the controller writes this file. In error-only logging
                    # its first complete heartbeat may be the sole restart record.
                    if (row.get("event") == "heartbeat" and self.run and row.get("run")
                            and self.run != row["run"] and stamp > (self.latest or 0)
                            and self.offset == size and isinstance(row.get("active_invocations"), list)
                            and self._scheduling(row, row["active_invocations"])):
                        self._new_run()
                    if (row.get("event") == "heartbeat" and row.get("run")
                            and self.run in (None, row["run"])
                            and self.status not in {"Stopping", "Stopped"}
                            and stamp > (self.heartbeat or 0)):
                        latest = self.latest
                        self._consume(row, path.parent)
                        self.latest = max(stamp, latest or 0)
                except (ValueError, OSError, TypeError, AttributeError):
                    report_failure("live_monitor.heartbeat", "Current harness status could not be read", "Check the harness status file.")
            age = max(0, time.time() - self.latest) if self.latest else None
            checks = {}
            recent = list(reversed(self.events))
            if not self.current_only:
                try:
                    checks, failures = recovery_records(path.parent, self.unblock_history, self.unblock_failures)
                    self.unblock_store_error = False
                except (OSError, sqlite3.Error):
                    if not self.unblock_store_error:
                        report_failure("live_monitor.unblock", "Saved recovery results could not be read", "Check the harness state database.")
                    self.unblock_store_error = True
                    checks, failures = self.unblock_history.copy(), self.unblock_failures.copy()
                prior = [row for key, row in failures.items() if key in checks and row["time"] < checks[key]["time"]]
                recent = sorted([*recent, *prior, *checks.values()], key=lambda row: row['time'] or 0, reverse=True)[:60]
            return {'available': exists or self.heartbeat is not None, 'run': self.run, 'status': self.status,
                    'last_activity': self.latest, 'stale': age is None or age > 90,
                    'heartbeat': self.heartbeat, 'heartbeat_interval': self.interval,
                    'catching_up': self.offset < size and self.offset - start >= 8_000_000, 'skipped': self.skipped,
                    'agents': [a for a in self.agents.values() if a['status'] == 'Working'],
                    'running_history': list(self.running_history), 'outcomes': self.outcomes.copy(),
                    'events': recent, 'recovery_checks': checks, **self.scheduling}


class ActivityChanges:
    """One native filesystem watcher wakes all browser streams; no log polling."""
    def __init__(self, project):
        self.project = Path(project).resolve()
        self.condition = threading.Condition()
        self.stopped = threading.Event()
        self.revision = 0
        self.error = False
        self.thread = None
        self.ready = threading.Event()

    def paths(self):
        root = self.project / '.agent-ops'
        if not root.is_dir():
            return [self.project]
        deployments = [p for p in sorted(root.glob('agentic-harness-*')) if p.is_dir() and not p.is_symlink()]
        runs = [p for d in deployments for p in sorted(d.glob('run*')) if p.is_dir() and not p.is_symlink()]
        return [root, *deployments, *runs]

    def start(self):
        with self.condition:
            if self.thread is None:
                self.thread = threading.Thread(target=contextvars.copy_context().run, args=(self.watch,), daemon=True)
                self.thread.start()
        self.ready.wait(timeout=2)

    def watch(self):
        try:
            from watchfiles import watch
            while not self.stopped.is_set():
                paths = self.paths()
                for changes in watch(*paths, recursive=False, stop_event=self.stopped,
                                     force_polling=False, debounce=100, step=50, rust_timeout=1000, yield_on_timeout=True):
                    self.ready.set()
                    if not changes:
                        continue
                    updated_paths = self.paths()
                    if any(Path(name).name in {'activities.jsonl', 'heartbeat.json'} for _, name in changes) or updated_paths != paths:
                        with self.condition:
                            self.revision += 1
                            self.condition.notify_all()
                    if updated_paths != paths:
                        break
        except Exception:
            report_failure('live_monitor.watch', 'Live activity could not be read', 'Check the harness activity source and reconnect.', reason_code='connection_lost')
            with self.condition:
                self.ready.set()
                self.error = True
                self.condition.notify_all()

    def close(self):
        self.stopped.set()
        with self.condition:
            self.condition.notify_all()
        if self.thread:
            self.thread.join(timeout=3)
