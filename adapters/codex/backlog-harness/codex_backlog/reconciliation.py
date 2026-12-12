"""Coordinator decisions for identified, conclusively stopped Codex effects."""
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID

from .effects import UncertainEffect


def validate_worker_session(intent: dict, session: str) -> None:
    """A resumed result must belong to the session selected before launch."""
    if 'resume_session' in intent and intent['resume_session'] != session:
        raise ValueError('Worker session differs from immutable resume_session')


def terminal_worker(ledger, state_dir: Path, op_id: str) -> dict:
    """A terminal record and CLI session event must both bind the original launch."""
    effect = ledger.effect(op_id)
    if not effect or effect['receipt'] is not None or effect['intent'].get('kind') != 'codex-exec':
        raise ValueError('Original unresolved Codex effect is required')
    identity = effect['identity']
    if not identity or not isinstance(identity.get('pgid'), int) or not identity.get('nonce'):
        raise UncertainEffect('Missing original supervisor identity')
    directory = state_dir / 'executions' / hashlib.sha256(op_id.encode()).hexdigest()
    terminal_path = directory / 'terminal.json'
    events_path = directory / 'events.jsonl'
    if not terminal_path.is_file() or not events_path.is_file():
        raise UncertainEffect('Missing supervisor terminal record or CLI events')
    terminal = json.loads(terminal_path.read_text())
    if terminal.get('identity') != identity or type(terminal.get('returncode')) is not int:
        raise UncertainEffect('Supervisor terminal record differs from original identity')
    try:
        os.killpg(identity['pgid'], 0)
    except ProcessLookupError:
        pass
    else:
        raise UncertainEffect('Original process group is not conclusively terminal')
    events = [json.loads(line) for line in events_path.read_text().splitlines()]
    sessions = {event.get('thread_id') for event in events if event.get('type') == 'thread.started'}
    if len(sessions) != 1 or not next(iter(sessions)):
        raise UncertainEffect('Original CLI session identity is missing or conflicting')
    session = next(iter(sessions))
    UUID(session)
    validate_worker_session(effect['intent'], session)
    # The supervisor exit proves the process stopped, not how its final turn ended.
    # An earlier error can precede a successful later turn in the same stream.
    turns = [event.get('type') for event in events
             if event.get('type') in {'turn.started', 'turn.failed', 'turn.completed'}]
    if terminal['returncode'] == 0 or not turns or turns[-1] != 'turn.failed':
        raise UncertainEffect('CLI final turn has no conclusive terminal failure')
    return {'original_intent': effect['intent'], 'identity': identity,
            'session_id': session, 'terminal': terminal, 'events_path': str(events_path),
            'outcome': 'terminal_failure', 'original_usage': 'unknown'}


def validate_decision(packet: dict, run_id: str, item_id: str) -> None:
    required = {'schema_version', 'decision_owner', 'request_id', 'run_id', 'item_id',
                'action', 'original_op', 'provider_revision', 'session_id', 'model', 'reason'}
    if (set(packet) != required or packet.get('schema_version') != 1
            or packet.get('decision_owner') != 'Dev Backlog Coordinator'
            or packet.get('run_id') != run_id or packet.get('item_id') != item_id
            or packet.get('action') != 'resume_worker'
            or not all(isinstance(packet[k], str) and packet[k] for k in required - {'schema_version'})):
        raise ValueError('Invalid exact Coordinator reconciliation packet')
    UUID(packet['session_id'])
