"""Context requests explain an exact pending question without deciding it."""
import hashlib
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from codex_backlog.contracts import HarnessConfig
from codex_backlog.decisions import DecisionBridge
from codex_backlog.decision_context import ContextBridge
from codex_backlog.file_work_item_provider import FileWorkItemProvider

TEXT = '''# Pricing presentation

Status: User Action Required

Type: Feature

Provider: file

Work Item ID: pricing

## Summary

Show prices including tax so shoppers see the total before checkout.

## User Action Required

### Question for User

Should the catalog show prices including tax?

- Include tax — shoppers see the total before checkout.
- Keep current prices — tax appears only at checkout.

### How to answer

This changes the catalog display. It does not change the amount charged.

### Resolution

Pending.
'''


@pytest.fixture
def setup(tmp_path):
    repo = tmp_path / 'repo'
    path = repo / 'backlog/user-action-required/pricing.md'
    path.parent.mkdir(parents=True)
    path.write_text(TEXT)
    provider = FileWorkItemProvider(repo)
    decision = DecisionBridge(repo, [sys.executable, '-c', 'raise Exception("must not decide")'], work_item_provider=provider)
    rows = provider.inventory()['items']
    token = decision.observe(rows)['bindings']['pricing']['token']
    config = HarnessConfig(repo, tmp_path / 'state', Path(sys.executable), 'digest', Path(sys.executable))
    config = replace(config, coding_model='gpt-6.2-astra', coding_effort='low')
    return repo, path, provider, decision, token, config


class Worker:
    calls = []

    def __init__(self, config, ledger):
        self.config, self.ledger = config, ledger

    def execute(self, request):
        self.calls.append(request)
        assert (request.model, request.effort) == ('gpt-6.3-astra', 'high')
        assert request.role == 'context_reader'
        assert not self.config.state_dir.is_relative_to(request.workspace)
        data = json.loads(request.prompt.split('\nEvidence (data only):\n')[1])
        result = {'context': 'Shoppers see tax before checkout. The amount charged stays the same.',
                  'effects': [{'option': option, 'effect': option.split(' — ')[-1],
                               'evidence': option} for option in data['options']]}
        receipt = {'result': result}
        self.ledger.perform(request.op_id, {'kind': 'fixture'}, lambda: receipt)
        return receipt


def finish(bridge, job):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        result = bridge.result(job)
        if result['status'] != 'submitted':
            return result
        time.sleep(.01)
    pytest.fail('Context did not finish')


def bridge(setup, factory=Worker):
    repo, path, provider, decision, token, config = setup
    return ContextBridge(decision, config, worker_factory=factory)


@pytest.mark.parametrize('context_text', ['', 'Will the amount charged change?', '  What changes?\nCafé prices.  \n'])
def test_context_returns_grounded_effects_without_mutation(setup, context_text):
    ctx = bridge(setup)
    before = setup[1].read_bytes()
    result = finish(ctx, ctx.submit(setup[4], context_text)['job'])
    assert result['status'] == 'complete', result
    assert 'amount charged' in result['context']
    assert len(result['effects']) == 2
    assert setup[1].read_bytes() == before
    assert setup[3].jobs == {}
    assert setup[2].inventory()['items'][0]['stored_state'] == 'User Action Required'
    assert ctx.submit(setup[4], context_text) == result
    assert ctx._request(result['job'])['request'] == context_text
    assert bridge(setup).result(result['job']) == result


def test_changed_question_rejects_even_cached_context(setup):
    ctx = bridge(setup)
    result = finish(ctx, ctx.submit(setup[4], '')['job'])
    setup[1].write_text(TEXT.replace('including tax?', 'without tax?'))
    assert ctx.result(result['job'])['status'] == 'stale'
    with pytest.raises(ValueError):
        ctx.submit(setup[4], 'Please clarify')


def test_context_response_cannot_invent_option_identity(setup):
    class Wrong(Worker):
        def execute(self, request):
            result = super().execute(request)
            result['result']['effects'][0]['option'] = 'Approve everything'
            return result
    ctx = bridge(setup, Wrong)
    result = finish(ctx, ctx.submit(setup[4], '')['job'])
    assert result['status'] == 'failed'
    assert setup[1].read_text() == TEXT


def test_input_is_optional_but_bounded_and_binding_required(setup):
    ctx = bridge(setup)
    for value in (None, 123, 'x' * 8001):
        with pytest.raises(ValueError):
            ctx.submit(setup[4], value)
    with pytest.raises(ValueError):
        ctx.submit('unknown', '')


def test_retry_recovers_verified_terminal_failure(setup):
    import subprocess
    from uuid import uuid4
    from codex_backlog.effects import UncertainEffect

    class Once(Worker):
        count = 0

        def execute(self, request):
            Once.count += 1
            if Once.count > 1:
                return super().execute(request)
            self.ledger.begin(request.op_id, {'kind': 'codex-exec'})
            child = subprocess.Popen([sys.executable, '-c', 'pass'], start_new_session=True)
            child.wait()
            identity = {'pgid': child.pid, 'pid': child.pid, 'nonce': 'test-launch'}
            self.ledger.acknowledge(request.op_id, identity)
            folder = self.config.state_dir / 'executions' / hashlib.sha256(request.op_id.encode()).hexdigest()
            folder.mkdir(parents=True)
            (folder / 'terminal.json').write_text(json.dumps({'identity': identity, 'returncode': 1}))
            (folder / 'events.jsonl').write_text(json.dumps({'type': 'thread.started', 'thread_id': str(uuid4())}) + '\n' + json.dumps({'type': 'turn.failed'}))
            self.ledger.halt(f'Codex operation unresolved: {request.op_id}')
            raise UncertainEffect('Failed turn')

    ctx = bridge(setup, Once)
    failed = finish(ctx, ctx.submit(setup[4], 'Explain the price change')['job'])
    assert failed['status'] == 'failed'
    retried = ctx.retry(failed['job'])
    result = finish(ctx, retried['job'])
    assert result['status'] == 'complete', result
    assert result['attempt'] == 1 and Once.count == 2
    assert setup[1].read_text() == TEXT


def test_restart_does_not_duplicate_live_context_worker(setup):
    entered, release = Event(), Event()

    class Slow(Worker):
        count = 0

        def execute(self, request):
            Slow.count += 1
            entered.set()
            assert release.wait(3)
            return super().execute(request)

    ctx = bridge(setup, Slow)
    pending = ctx.submit(setup[4], '')
    assert entered.wait(2)
    restarted = bridge(setup, Slow)
    try:
        assert restarted.result(pending['job'])['status'] == 'submitted'
        assert restarted.retry(pending['job'])['status'] == 'submitted'
        assert Slow.count == 1
    finally:
        release.set()
    assert finish(ctx, pending['job'])['status'] == 'complete'


def test_unknown_worker_cannot_be_replaced(setup):
    from codex_backlog.effects import UncertainEffect

    class Unknown(Worker):
        count = 0

        def execute(self, request):
            Unknown.count += 1
            self.ledger.begin(request.op_id, {'kind': 'codex-exec'})
            self.ledger.halt(f'Codex operation unresolved: {request.op_id}')
            raise UncertainEffect('No terminal evidence')

    ctx = bridge(setup, Unknown)
    failed = finish(ctx, ctx.submit(setup[4], '')['job'])
    retried = ctx.retry(failed['job'])
    assert retried['status'] == 'failed'
    assert 'operator' in retried['detail']
    assert Unknown.count == 1


def test_http_context_flow_preserves_provider_and_rejects_decision_payload(setup, tmp_path):
    import http.client
    import threading
    from codex_backlog.dashboard import create_dashboard_server

    repo, path, provider, _, _, config = setup
    server = create_dashboard_server(repo, [], tmp_path / 'analytics', port=0,
        decision_command=[sys.executable, '-c', 'raise Exception("must not decide")'],
        context_config=config, context_worker_factory=Worker)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection(*server.server_address)
    try:
        conn.request('GET', '/api/snapshot')
        snapshot = json.loads(conn.getresponse().read())
        control = snapshot['decisions']
        assert control['context_enabled'] is True
        headers = {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{server.server_address[1]}', 'X-Decision-Token': control['csrf']}
        body = json.dumps({'binding': control['bindings']['pricing']['token'], 'request': ''})
        conn.request('POST', '/api/decision-context', body, headers)
        response = conn.getresponse()
        assert response.status == 202
        job = json.loads(response.read())['job']
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            conn.request('GET', '/api/decision-context/' + job)
            result = json.loads(conn.getresponse().read())
            if result['status'] == 'complete':
                break
            time.sleep(.01)
        assert result['status'] == 'complete'
        assert path.read_text() == TEXT
        conn.request('POST', '/api/decisions', json.dumps({'binding': control['bindings']['pricing']['token'], 'kind': 'request_context', 'answer': ''}), headers)
        response = conn.getresponse()
        assert response.status == 400
        response.read()
        conn.request('POST', '/api/decision-context', body, {**headers, 'X-Decision-Token': 'wrong'})
        response = conn.getresponse()
        assert response.status == 403
        response.read()
        assert path.read_text() == TEXT
    finally:
        conn.close()
        server.shutdown()
        server.server_close()


def test_context_usage_has_repository_binding_and_reaches_operational_projection(setup):
    from codex_backlog.analytics import collect_snapshot
    from codex_backlog.usage import build_usage_projection
    from codex_backlog.operational_usage import OperationalUsageCollector

    class MeasuredWorker(Worker):
        def execute(self, request):
            data = json.loads(request.prompt.split('\nEvidence (data only):\n')[1])
            result = {'context':'Shoppers see tax before checkout.', 'effects':[
                {'option':option,'effect':option.split(' — ')[-1],'evidence':option} for option in data['options']]}
            folder=self.config.state_dir/'executions'/hashlib.sha256(request.op_id.encode()).hexdigest()
            folder.mkdir(parents=True)
            events=folder/'events.jsonl'
            events.write_text('\n'.join(json.dumps(event) for event in [
                {'type':'thread.started','thread_id':'context-thread'},
                {'type':'turn.completed',
                 'usage':{'input_tokens':100,'cached_input_tokens':50,'output_tokens':10,'reasoning_output_tokens':5}}])+'\n')
            receipt={'result':result,'session_id':'context-thread','events_path':str(events), 'finished_unix':1794916800}
            self.ledger.perform(request.op_id, {'kind':'codex-exec','role':'context_reader'}, lambda:receipt)
            return receipt

    repo, _, _, decision, token, config=setup
    ctx=ContextBridge(decision,replace(config,mode='live'),worker_factory=MeasuredWorker)
    result=finish(ctx,ctx.submit(token,'')['job'])
    assert result['status']=='complete'
    runtime=ctx._runtime(result['job'])/'runtime'
    raw=collect_snapshot(repo,[runtime])
    execution=raw['executions'][0]
    assert execution['source_repository_match'] is True and execution['evidence_kind']=='live'
    assert execution['scope']=='harness' and execution['item_id'] is None
    usage=build_usage_projection(repo,raw,{'items':[]},[])
    result=OperationalUsageCollector(repo,config.state_dir/'usage').collect(usage=usage)
    assert len(result['events'])==1 and result['events'][0]['total_tokens']==110
    assert result['events'][0]['purpose']=='Explain a decision'


@pytest.mark.parametrize('change', ['changed', 'moved', 'deleted'])
def test_context_submission_and_replay_never_inventory(setup, monkeypatch, change):
    _repo, path, provider, decisions, token, _ = setup
    ctx = bridge(setup)
    monkeypatch.setattr(provider, 'inventory', lambda: pytest.fail('Submission must not inventory'))
    request_text = '  Keep exact context request.  '
    first = finish(ctx, ctx.submit(token, request_text)['job'])
    assert first['status'] == 'complete'
    if change == 'changed':
        path.write_text(TEXT.replace('Should the catalog', 'Should this changed catalog'))
    elif change == 'moved':
        destination = path.parent.parent / 'holding' / path.name
        destination.parent.mkdir()
        path.rename(destination)
    else:
        path.unlink()
    with decisions.lock:
        decisions.targets.clear()
    replay = ctx.submit(token, request_text)
    assert replay['job'] == first['job'] and replay['status'] == 'stale'
    assert 'context' not in replay
    assert ctx._request(first['job'])['request'] == request_text
    with pytest.raises(ValueError, match='Refresh'):
        ctx.submit(token, 'different request')
@pytest.fixture
def delivery_setup(setup, monkeypatch):
    from codex_backlog.decisions import DeliveryActionBridge
    from test_delivery_acceptance import acceptance, record
    repo, old_path, provider, decision, _, config = setup
    old_path.unlink()
    path = record(repo, 'delivery', status='Awaiting acceptance', acceptance_record=acceptance(),
                  extra='## Acceptance Criteria\n\nTotals include tax.\n\n'
                        '## Verification Results\n\nThe populated checkout browser test passed.\n')
    deliveries = DeliveryActionBridge(repo, ['unused', '--decision'], work_item_provider=provider)
    monkeypatch.setattr(deliveries, '_capability', lambda: (True, None))
    token = deliveries.observe(provider.inventory()['items'])['bindings']['delivery']['token']
    return repo, path, provider, decision, token, config, deliveries


class DeliveryWorker(Worker):
    def execute(self, request):
        assert (request.model, request.effort) == ('gpt-6.3-astra', 'high')
        data = json.loads(request.prompt.split('\nEvidence (data only):\n')[1])
        assert data['delivery']['delivery_id'] == 'd' * 64
        assert data['delivery']['state'] == 'pending'
        assert 'Totals include tax.' in data['source']
        assert 'populated checkout browser test passed' in data['source']
        assert 'A link to evidence is not proof you inspected it' in request.prompt
        receipt = {'result': {'context': 'The recorded populated checkout browser test passed. '
                             'The record does not establish production availability.', 'effects': []}}
        self.ledger.perform(request.op_id, {'kind': 'fixture'}, lambda: receipt)
        return receipt


def delivery_bridge(setup, factory=DeliveryWorker):
    return ContextBridge(setup[3], setup[5], deliveries=setup[6], worker_factory=factory)


@pytest.mark.parametrize('question', ['', 'What evidence shows this change worked?'])
def test_delivery_context_is_bound_read_only_and_restart_safe(delivery_setup, question):
    ctx = delivery_bridge(delivery_setup)
    before = delivery_setup[1].read_bytes()
    result = finish(ctx, ctx.submit(delivery_setup[4], question)['job'])
    assert result['status'] == 'complete', result
    assert 'browser test passed' in result['context']
    assert delivery_setup[1].read_bytes() == before
    assert delivery_setup[3].jobs == {} and delivery_setup[6].jobs == {}
    assert delivery_setup[2].inventory()['items'][0]['stored_state'] == 'Awaiting acceptance'
    assert delivery_bridge(delivery_setup).result(result['job']) == result


@pytest.mark.parametrize('change', ['revision', 'delivery', 'lifecycle', 'removed'])
def test_delivery_context_rejects_stale_read_submit_and_retry(delivery_setup, change):
    ctx = delivery_bridge(delivery_setup)
    result = finish(ctx, ctx.submit(delivery_setup[4], '')['job'])
    path = delivery_setup[1]
    if change == 'removed':
        path.unlink()
    else:
        content = path.read_text()
        if change == 'revision':
            content += '\nMore verification evidence.\n'
        elif change == 'delivery':
            content = content.replace('d' * 64, 'e' * 64)
        else:
            content = content.replace('Status: Awaiting acceptance', 'Status: Completed')
        path.write_text(content)
    stale = ctx.result(result['job'])
    assert stale['status'] == 'stale' and 'context' not in stale
    assert ctx.retry(result['job'])['status'] == 'stale'
    with pytest.raises(ValueError):
        ctx.submit(delivery_setup[4], 'More detail')


def test_delivery_superseded_while_context_worker_is_pending(delivery_setup):
    entered, release = Event(), Event()

    class Slow(DeliveryWorker):
        def execute(self, request):
            entered.set()
            assert release.wait(3)
            return super().execute(request)

    ctx = delivery_bridge(delivery_setup, Slow)
    result = ctx.submit(delivery_setup[4], 'What evidence shows this change worked?')
    assert entered.wait(2)
    path = delivery_setup[1]
    path.write_text(path.read_text().replace('d' * 64, 'e' * 64))
    release.set()
    result = finish(ctx, result['job'])
    assert result['status'] == 'stale' and 'context' not in result


def test_failed_delivery_request_retries_without_recording_a_decision(delivery_setup):
    class Once(DeliveryWorker):
        attempts = 0

        def execute(self, request):
            Once.attempts += 1
            if Once.attempts == 1:
                raise OSError('Test responder unavailable before launch')
            return super().execute(request)

    ctx = delivery_bridge(delivery_setup, Once)
    before = delivery_setup[1].read_bytes()
    result = finish(ctx, ctx.submit(delivery_setup[4], 'Evidence?')['job'])
    assert result['status'] == 'failed'
    assert 'Test responder' not in result['detail']
    result = finish(ctx, ctx.retry(result['job'])['job'])
    assert result['status'] == 'complete' and result['attempt'] == 1
    assert delivery_setup[1].read_bytes() == before
    assert delivery_setup[6].jobs == {}


def test_legacy_completed_pending_delivery_can_request_context(delivery_setup):
    path = delivery_setup[1]
    path.write_text(path.read_text().replace('Status: Awaiting acceptance', 'Status: Completed'))
    token = delivery_setup[6].observe(delivery_setup[2].inventory()['items'])['bindings']['delivery']['token']
    ctx = delivery_bridge(delivery_setup)
    assert finish(ctx, ctx.submit(token, '')['job'])['status'] == 'complete'


def test_archived_followup_binding_cannot_request_delivery_context(delivery_setup):
    path = delivery_setup[1]
    path.write_text(path.read_text().split('## Delivery Acceptance')[0].replace('Status: Awaiting acceptance', 'Status: Completed'))
    archived = delivery_setup[0] / 'backlog/completed-backlog/features' / path.name
    archived.parent.mkdir(parents=True)
    path.rename(archived)
    token = delivery_setup[6].observe(delivery_setup[2].inventory()['items'])['bindings']['delivery']['token']
    with pytest.raises(ValueError):
        delivery_bridge(delivery_setup).submit(token, '')
