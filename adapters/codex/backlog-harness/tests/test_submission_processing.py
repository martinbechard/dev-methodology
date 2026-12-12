"""Run the companion processor through the real conditional file-provider command."""

import asyncio
from contextlib import nullcontext
import hashlib
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip('backlog_harness.human_submission')
from backlog_harness import human_submission as processing
from backlog_harness.process import Agents
from backlog_harness.provider_lock import coordinator, provider_lock
from codex_backlog.dashboard import create_dashboard_server
from codex_backlog.file_work_item_provider import FileWorkItemProvider
from codex_backlog.provider import observe_submission_scope
from test_delivery_acceptance import acceptance, record
from test_human_submission import request, setup  # noqa: F401


@pytest.fixture
def runtime(setup):  # noqa: F811 - pytest fixture imported from the provider test module
    root, _ = setup
    folder = root / '.agent-ops/dashboard-decisions/exact-job'
    folder.mkdir(parents=True)
    script = folder / 'assess.py'
    script.write_text('''import json, os, time
from pathlib import Path
request = json.loads(Path(os.environ['HARNESS_REQUEST']).read_text())
assert request['action'] == 'assess_decision'
evidence = request['evidence']
root = Path(evidence['request']['project']) / '.agent-ops'
with (root / 'assessments').open('a') as stream:
    stream.write('started\\n')
deadline = time.monotonic() + 10
while (root / 'pause-assessment').exists():
    assert time.monotonic() < deadline
    time.sleep(0.01)
time.sleep(float((root / 'delay').read_text()) if (root / 'delay').exists() else 0)
result = {'decision_id': evidence['request']['decision_id'], 'revision': evidence['revision'],
          'action': 'hold' if evidence['request']['decision']['answer'].strip() == 'Defer this work.' else 'resume',
          'reason': 'Use the actual saved choice.',
          'next_action': 'Apply the exact saved answer on the original assignment.'}
Path(os.environ['HARNESS_RESULT']).write_text(json.dumps(result))
''')
    command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'ready-count.py')]
    config = {'project': str(root), 'state': str(root / '.agent-ops/runtime'),
              'access': [sys.executable, str(script)], 'access_timeout': 10,
              'work_item_provider': {'type': 'file', 'layout': 'status-field',
                'paths': ['backlog/feature-backlog', 'backlog/user-action-required'],
                'command': command, 'human_submission_command': command}}
    return root, folder, config, request(root)


def count(root):
    path = root / '.agent-ops/assessments'
    return len(path.read_text().splitlines()) if path.exists() else 0


@pytest.mark.parametrize(('kind', 'locked'), [
    ('answer', True), ('request_changes', True), ('request_changes', False),
])
def test_http_acknowledges_exact_submission_with_native_provider(runtime, kind, locked):
    root, _, config, value = runtime
    feedback = kind == 'request_changes'
    item_id = 'delivered-item' if feedback else 'pricing'
    route = '/api/delivery-actions' if feedback else '/api/decisions'
    control = 'delivery_actions' if feedback else 'decisions'
    token_header = 'X-Delivery-Action-Token' if feedback else 'X-Decision-Token'
    exact_text = '  Clarify café behavior.\n\nKeep tabs\tand spaces.  \n'
    if feedback:
        path = record(root, item_id, status='Awaiting acceptance', acceptance_record=acceptance())
        subprocess.run(['git', 'add', str(path.relative_to(root))], cwd=root, check=True)
        subprocess.run(['git', 'commit', '-m', 'Record the delivery fixture'], cwd=root, check=True)
        config['work_item_provider']['delivery_action_command'] = config['work_item_provider']['command']
    config_file = root / '.agent-ops/config.json'
    config_file.write_text(json.dumps({**config, 'development': config['access'], 'merge': config['access']}))
    provider = FileWorkItemProvider(root)
    item = observe_submission_scope(root, [item_id])['items'][0]
    command = [sys.executable, '-m', 'backlog_harness', '--config', str(config_file), '--decision']
    server = create_dashboard_server(
        root, [], root / 'analytics', port=0, decision_command=command, work_item_provider=provider,
        collector=lambda *args: {'items': [item], 'executions': [], 'history': {}, 'coverage': {}},
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def send(endpoint, body=None, csrf=None):
        client = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        try:
            client.request('GET' if body is None else 'POST', endpoint, body, {
                'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json',
                token_header: csrf or '', 'X-Submission-Operation': 'a' * 32,
            })
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    async def submit():
        _, snapshot = send('/api/snapshot')
        access = snapshot[control]
        decision = {'kind': kind, 'payload': {'requested_changes': exact_text}} if feedback else value['decision']
        body = json.dumps({'binding': access['bindings'][item_id]['token'], **decision})
        async with provider_lock(config['state']) if locked else nullcontext():
            started = time.monotonic()
            status, queued = await asyncio.to_thread(send, route, body, access['csrf'])
            assert time.monotonic() - started <= 2
            assert status == 202 and queued['status'] == 'submitted' and queued['persisted'] is None
            status, replay = await asyncio.to_thread(send, route, body, access['csrf'])
            assert status == 202 and replay['job'] == queued['job']
            if locked:
                assert count(root) == 0 and replay['persisted'] is None
        return queued['job'], started

    try:
        with coordinator(config):
            job, started = asyncio.run(submit())
            deadline = time.monotonic() + 10
            while True:
                status, receipt = send(f'{route}/{job}')
                assert status == 200
                if receipt['status'] != 'submitted':
                    break
                assert time.monotonic() < deadline, receipt
                time.sleep(.02)
            assert receipt['persisted'] is True and receipt['state'] == 'Ready', receipt
            if not locked:
                assert time.monotonic() - started <= 2
            if feedback:
                committed = subprocess.check_output(['git', 'show', f'HEAD:{path.relative_to(root)}'], cwd=root, text=True)
                saved = json.loads(committed.split('## Requested Changes\n\n```json\n', 1)[1].split('\n```', 1)[0])
                assert saved['requested_changes'] == exact_text
                assert saved['instruction'] == 'Apply the following feedback: ' + exact_text
                assert count(root) == 0
            else:
                assert count(root) == 1
                state = Path(config['state']) / 'human-submissions' / value['decision_id'] / 'submission-state.json'
                assert json.loads(state.read_text())['request'] == value
    finally:
        server.shutdown()
        thread.join(3)
        server.server_close()


@pytest.fixture
def decision_cli(runtime):
    root, _, config, value = runtime
    inputs = root / '.agent-ops'
    config_file = inputs / 'config.json'
    config_file.write_text(json.dumps({
        **config, 'development': config['access'], 'merge': config['access'],
    }))
    request_file = inputs / 'decision.json'
    request_file.write_text(json.dumps({
        key: field for key, field in value.items() if key != 'decision_id'
    }))

    def command(phase):
        base = [
            sys.executable, '-m', 'backlog_harness', '--config', str(config_file),
            '--decision', str(request_file),
        ]
        return base if phase is None else [*base, '--decision-phase', phase]

    def receipt(stdout, stderr):
        rows = [json.loads(line) for line in stdout.splitlines()]
        receipts = [row for row in rows if row['event'] == 'decision_result']
        assert len(receipts) == 1, stderr
        return receipts[0]

    def invoke(phase):
        result = subprocess.run(command(phase), capture_output=True, text=True, timeout=15)
        return result.returncode, receipt(result.stdout, result.stderr)

    return command, receipt, invoke


def test_legacy_cli_routes_to_native_save_and_process(runtime, decision_cli):
    root, _, config, value = runtime
    _, _, invoke = decision_cli
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root)
    code, rejected = invoke(None)
    assert code == 3 and rejected['status'] == 'rejected'
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root) == head
    assert count(root) == 0

    with coordinator(config):
        code, processed = invoke(None)
        assert code == 0 and processed['processing'] == 'processed'
        assert processed['decision_id'] == value['decision_id']
        assert processed['persisted'] is True and processed['state'] == 'Ready'
        state = Path(config['state']) / 'human-submissions' / value['decision_id'] / 'submission-state.json'
        assert json.loads(state.read_text())['request'] == value
        code, replay = invoke(None)
        assert code == 0 and replay['revision'] == processed['revision']
        assert replay['decision_id'] == processed['decision_id']
        assert count(root) == 1


def test_file_hold_publishes_the_saved_answer_without_a_legacy_writer(runtime):
    root, _, config, _ = runtime
    value = request(root, answer='  Defer this work.\n')
    agents = Agents(config, lambda *args, **kwargs: None)
    from backlog_harness.engine import Item
    from codex_backlog.provider import inventory

    with pytest.raises(ValueError, match='saved human submission'):
        asyncio.run(agents.hold(Item('pricing', str(root), 'main'), 'Hold', 'Human'))
    assert count(root) == 0
    with coordinator(config):
        result = asyncio.run(processing.submit(agents, value))
        replay = asyncio.run(processing.submit(agents, value))
    assert result['status'] == 'applied' and replay['status'] == 'already_applied'
    assert result['decision_id'] == replay['decision_id'] == value['decision_id']
    assert result['processing'] == 'processed' and result['state'] == 'Holding'
    row = next(row for row in inventory(root)['items'] if row['item_id'] == 'pricing')
    assert row['stored_state'] == 'Holding'
    held = root / 'backlog/holding/pricing.md'
    assert row['path'] == str(held.relative_to(root))
    assert json.dumps(value['decision']['answer'], ensure_ascii=False) in held.read_text()
    assert count(root) == 1


def test_legacy_cli_reports_stale_observation_without_saving(runtime, decision_cli):
    root, _, config, _ = runtime
    _, _, invoke = decision_cli
    request_file = root / '.agent-ops' / 'decision.json'
    value = json.loads(request_file.read_text())
    value['observed']['revision'] = '0' * 64
    request_file.write_text(json.dumps(value))
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root)

    with coordinator(config):
        code, result = invoke(None)

    assert code == 3 and result['status'] == 'rejected'
    assert result['persisted'] is False and 'refresh' in result['detail']
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root) == head
    assert count(root) == 0


def test_cli_saves_and_resumes_exact_job_with_native_provider(runtime, decision_cli):
    root, _, config, value = runtime
    inputs = root / '.agent-ops'
    command, receipt, invoke = decision_cli
    assert invoke('save')[1]['status'] == 'rejected'
    with coordinator(config):
        previous = invoke('process')[1]
        assert previous['status'] == 'rejected' and previous['persisted'] is False
        folder = Path(config['state']) / 'human-submissions' / value['decision_id']
        folder.mkdir(parents=True, exist_ok=True)
        state = folder / 'submission-state.json'
        state.write_text(json.dumps(processing.state_for(folder, value)))
        head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root)
        uncommitted = invoke('process')[1]
        assert uncommitted['status'] == 'unknown' and count(root) == 0
        assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root) == head
        code, saved = invoke('save')
        assert code == 0 and saved['persisted'] is True
        assert saved['decision_id'] == value['decision_id']
        assert saved['processing'] == 'pending_assessment' and count(root) == 0
        assert json.loads(state.read_text())['request'] == value
        state.unlink()
        code, recovered = invoke('save')
        assert code == 0 and recovered['revision'] == saved['revision']
        assert recovered['decision_id'] == saved['decision_id'] and count(root) == 0
        # Simulate interruption after the provider commits but before local receipt writeback.
        intent = json.loads(state.read_text())
        intent['result'] = None
        state.write_text(json.dumps(intent))
        pause = inputs / 'pause-assessment'
        pause.touch()
        with subprocess.Popen(command('process'), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as owner:
            try:
                deadline = time.monotonic() + 8
                while not count(root):
                    assert owner.poll() is None and time.monotonic() < deadline
                    time.sleep(0.01)
                code, busy = invoke('process')
                assert code == 0 and busy['processing'] == 'in_progress'
                assert busy['persisted'] is True and busy['revision'] == saved['revision']
                code, duplicate_save = invoke('save')
                assert code == 0 and duplicate_save['revision'] == saved['revision']
                assert duplicate_save['persisted'] is True and count(root) == 1
            finally:
                pause.unlink()
            stdout, stderr = owner.communicate(timeout=15)
        processed = receipt(stdout, stderr)
        assert owner.returncode == 0 and processed['resolution'] == 'answered'
        assert processed['processing'] == 'processed' and count(root) == 1
        code, replay = invoke('process')
        assert code == 0 and replay['status'] == 'already_applied' and count(root) == 1


def test_processing_waits_for_pending_publication_without_a_proposal(runtime, monkeypatch):
    root, folder, config, value = runtime
    with coordinator(config):
        saved = asyncio.run(processing.save(config, value, folder))

        async def pending(config, request, phase, proposal=None):
            assert phase == 'save'
            return {**saved, 'processing': 'publication_pending'}

        monkeypatch.setattr(processing, 'provider_operation', pending)
        agents = Agents(config, lambda *args, **kwargs: None)
        result = asyncio.run(processing.process(agents, value, folder))
    assert result['persisted'] is True and result['processing'] == 'publication_pending'
    assert count(root) == 0


def test_save_does_not_assess_and_processing_replays_committed_result(runtime):
    root, folder, config, value = runtime
    with coordinator(config):
        saved = asyncio.run(processing.save(config, value, folder))
        assert saved['status'] == 'saved' and saved['persisted'] is True and count(root) == 0
        result = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        assert result['state'] == 'Ready' and result['processing'] == 'processed' and count(root) == 1
        replay = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        assert replay['status'] == 'already_applied' and count(root) == 1
    state = json.loads((folder / 'submission-state.json').read_text())
    assert state['request'] == value and state['proposal']['decision_id'] == value['decision_id']
    assert len(state['attempts']) == 1


def test_publication_failure_replays_saved_proposal_without_reassessment(runtime, monkeypatch):
    root, folder, config, value = runtime
    original = processing.provider_operation

    async def fail(config, request, phase, proposal=None):
        if phase == 'publish':
            raise RuntimeError('publication interrupted')
        return await original(config, request, phase, proposal)

    with coordinator(config):
        monkeypatch.setattr(processing, 'provider_operation', fail)
        failed = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        assert failed['persisted'] is True and failed['processing'] == 'failed'
        state = json.loads((folder / 'submission-state.json').read_text())
        assert state['failure']['detail'] == 'publication interrupted' and count(root) == 1
        saved_proposal = state['proposal']
        monkeypatch.setattr(processing, 'provider_operation', original)
        result = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        assert result['processing'] == 'processed' and count(root) == 1
        assert json.loads((folder / 'submission-state.json').read_text())['proposal'] == saved_proposal


def test_job_owner_prevents_duplicate_processing_and_releases_provider_gate_during_assessment(runtime):
    root, folder, config, value = runtime
    (root / '.agent-ops/delay').write_text('0.6')

    async def exercise():
        task = asyncio.create_task(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        while not count(root):
            await asyncio.sleep(0.01)
        with pytest.raises(BlockingIOError):
            await processing.process(Agents(config, lambda *a, **kw: None), value, folder)
        # Even though the assessment is still running, admission is available.
        async with asyncio.timeout(0.2):
            async with provider_lock(config['state']):
                assert not task.done()
        return await task

    with coordinator(config):
        assert asyncio.run(exercise())['processing'] == 'processed'
    assert count(root) == 1


def test_dead_processor_parent_cannot_duplicate_surviving_child(runtime):
    root, folder, config, value = runtime
    (root / '.agent-ops/delay').write_text('0.8')
    launch = folder / 'launch.json'
    launch.write_text(json.dumps({'config': config, 'request': value, 'folder': str(folder)}))
    code = '''import asyncio, json, sys
from pathlib import Path
from backlog_harness.human_submission import process
from backlog_harness.process import Agents
data = json.loads(Path(sys.argv[1]).read_text())
asyncio.run(process(Agents(data['config'], lambda *a, **kw: None), data['request'], data['folder']))
'''
    with coordinator(config):
        child = subprocess.Popen([sys.executable, '-c', code, str(launch)], env=os.environ.copy(),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            while not count(root) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert count(root) == 1
            child.kill()
            child.wait(timeout=5)
            with pytest.raises(BlockingIOError):
                asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
            # No duplicate launch while the detached assessment is alive. Once
            # its inherited lock closes, recover the bound response from disk.
            deadline = time.monotonic() + 10
            while True:
                try:
                    result = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
                    break
                except BlockingIOError:
                    assert time.monotonic() < deadline
                    time.sleep(0.02)
            assert result['processing'] == 'processed' and count(root) == 1
            state = json.loads((folder / 'submission-state.json').read_text())
            assert len(state['attempts']) == 1
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def test_dead_wrapper_does_not_authorize_duplicate_underlying_execution(runtime):
    root, folder, config, value = runtime
    script = Path(config['access'][1])
    script.write_text('''import os, subprocess, sys
from pathlib import Path
root = Path(__file__).parents[2]
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                         start_new_session=True, close_fds=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
(root / 'underlying.pid').write_text(str(child.pid))
raise SystemExit(1)
''')
    underlying = root / '.agent-ops/underlying.pid'
    try:
        with coordinator(config):
            first = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
            assert first['persisted'] is True and first['processing'] == 'failed'
            pid = int(underlying.read_text())
            os.kill(pid, 0)
            state = json.loads((folder / 'submission-state.json').read_text())
            assert len(state['attempts']) == 1 and state['attempts'][0]['invocation']
            second = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
            assert second['persisted'] is True and second['processing'] == 'failed'
            updated = json.loads((folder / 'submission-state.json').read_text())
            assert updated['attempts'] == state['attempts']
            assert 'termination is unconfirmed' in updated['failure']['detail']
            assert int(underlying.read_text()) == pid
    finally:
        if underlying.exists():
            import signal
            os.kill(int(underlying.read_text()), signal.SIGKILL)


def test_distinct_jobs_can_share_agents_without_ownership_cross_talk(runtime):
    from codex_backlog.delivery_acceptance import canonical_json_bytes
    from codex_backlog.file_work_item_provider import FileWorkItemProvider
    from codex_backlog.provider import observe_submission_scope
    from test_delivery_acceptance import commit_all, record
    from test_human_submission import QUESTION

    root, folder, config, first = runtime
    path = record(root, 'second', status='User Action Required', folder='user-action-required')
    path.write_text(path.read_text() + QUESTION)
    commit_all(root)
    row = observe_submission_scope(root, ['second'])['items'][0]
    raw = {**FileWorkItemProvider(root).decision_target(row), 'decision': first['decision']}
    second = {**raw, 'decision_id': hashlib.sha256(canonical_json_bytes(raw)).hexdigest()}
    (root / '.agent-ops/delay').write_text('0.4')

    async def exercise():
        agents = Agents(config, lambda *a, **kw: None)
        return await asyncio.gather(processing.process(agents, first, folder),
                                    processing.process(agents, second, folder.parent / 'second'))

    with coordinator(config):
        results = asyncio.run(exercise())
    assert [result['item_id'] for result in results] == ['pricing', 'second']
    assert all(result['processing'] == 'processed' for result in results)
    assert count(root) == 2


def test_provider_failure_preserves_saved_acknowledgment_but_never_invents_one(runtime, monkeypatch):
    _, folder, config, value = runtime
    original = processing.provider_operation

    async def fail(*args, **kwargs):
        raise OSError('provider unavailable')

    with coordinator(config):
        monkeypatch.setattr(processing, 'provider_operation', fail)
        with pytest.raises(OSError, match='provider unavailable'):
            asyncio.run(processing.save(config, value, folder))
        monkeypatch.setattr(processing, 'provider_operation', original)
        assert asyncio.run(processing.save(config, value, folder))['persisted'] is True
        monkeypatch.setattr(processing, 'provider_operation', fail)
        for operation in (lambda: processing.save(config, value, folder),
                          lambda: processing.process(Agents(config, lambda *a, **kw: None), value, folder)):
            result = asyncio.run(operation())
            assert result['persisted'] is True and result['processing'] == 'failed'


def test_known_prelaunch_failure_can_retry_without_losing_attempt_evidence(runtime):
    root, folder, config, value = runtime
    broken = {**config, 'access': [str(root / 'missing-executable')]}
    with coordinator(config):
        failed = asyncio.run(processing.process(Agents(broken, lambda *a, **kw: None), value, folder))
        assert failed['persisted'] is True and failed['processing'] == 'failed'
        state = json.loads((folder / 'submission-state.json').read_text())
        assert state['attempts'][0]['launch'] == 'failed_before_start'
        assert state['attempts'][0]['launch_error']['type'] == 'FileNotFoundError'
        assert count(root) == 0
        result = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        assert result['processing'] == 'processed' and count(root) == 1
        after = json.loads((folder / 'submission-state.json').read_text())
        assert len(after['attempts']) == 2 and after['attempts'][0] == state['attempts'][0]


def test_stale_proposal_is_retired_only_after_provider_reconciliation(runtime, monkeypatch):
    from test_delivery_acceptance import commit_all
    root, folder, config, value = runtime
    original = processing.provider_operation

    async def fail(config, request, phase, proposal=None):
        if phase == 'publish':
            raise RuntimeError('publication interrupted')
        return await original(config, request, phase, proposal)

    with coordinator(config):
        monkeypatch.setattr(processing, 'provider_operation', fail)
        assert asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))['processing'] == 'failed'
        before = json.loads((folder / 'submission-state.json').read_text())
        item = root / value['observed']['locator']
        item.write_text(item.read_text() + '\n## Progress\nUnrelated verification finished.\n')
        commit_all(root)

        async def uncertain(config, request, phase, proposal=None):
            if phase == 'reconcile':
                raise RuntimeError('publication still uncertain')
            return await original(config, request, phase, proposal)

        monkeypatch.setattr(processing, 'provider_operation', uncertain)
        assert asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))['processing'] == 'failed'
        assert json.loads((folder / 'submission-state.json').read_text())['proposal'] == before['proposal']
        assert count(root) == 1
        monkeypatch.setattr(processing, 'provider_operation', original)
        assert asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))['processing'] == 'processed'
    state = json.loads((folder / 'submission-state.json').read_text())
    assert state['retired_proposals'][0]['proposal'] == before['proposal']
    assert state['retired_proposals'][0]['reconciliation']['publication'] == 'not_published'
    assert len(state['attempts']) == 2 and count(root) == 2


@pytest.mark.parametrize('status', ['completed', 'failed', 'interrupted', 'inProgress', 'invalid result'])
def test_interrupted_sdk_assessment_reconciles_without_duplicate_execution(runtime, monkeypatch, status):
    from backlog_harness import codex
    from openai_codex import CodexConfig
    from openai_codex.async_client import AsyncCodexClient

    root, folder, config, value = runtime
    invocation = 'a' * 32
    runtime_folder = Path(config['state']) / invocation
    runtime_folder.mkdir(parents=True)
    with coordinator(config):
        asyncio.run(processing.save(config, value, folder))
        evidence = asyncio.run(processing.provider_operation(config, value, 'assessment'))
        payload = {'role': 'access', 'action': 'assess_decision', 'evidence': evidence}
        encoded = json.dumps(payload)
        (runtime_folder / 'request.json').write_text(encoded)
        (runtime_folder / 'sdk-execution.json').write_text(json.dumps({
            'schema_version': 1, 'request': payload, 'cwd': str(root), 'invocation': invocation,
            'thread_id': 'thread-fixture', 'turn_id': 'turn-fixture', 'input': encoded,
            'input_sha256': hashlib.sha256(encoded.encode()).hexdigest()}))
        state = json.loads((folder / 'submission-state.json').read_text())
        state['attempts'].append({'invocation': invocation, 'evidence': evidence, 'launch': 'prepared'})
        processing.atomic_json(folder / 'submission-state.json', state)
        proposal = {'decision_id': value['decision_id'], 'revision': evidence['revision'],
                    'action': 'resume', 'reason': 'The user selected the change.', 'next_action': 'Continue.'}
        capture = folder / 'sdk-read.jsonl'
        thread = {'id': 'thread-fixture', 'sessionId': 'session-fixture', 'cliVersion': 'fixture',
                  'createdAt': 1, 'updatedAt': 123, 'cwd': str(root), 'ephemeral': False,
                  'modelProvider': 'openai', 'preview': '', 'source': 'exec', 'status': {'type': 'idle'},
                  'turns': [{'id': 'turn-fixture', 'status': 'completed' if status == 'invalid result' else status,
                    'completedAt': 123, 'itemsView': 'full', 'items': [
                    {'type': 'userMessage', 'id': 'input', 'content': [{'type': 'text', 'text': encoded, 'text_elements': []}]},
                    {'type': 'agentMessage', 'id': 'answer', 'phase': 'final_answer',
                     'text': json.dumps({} if status == 'invalid result' else proposal)}]}]}
        capture.with_suffix('.thread.json').write_text(json.dumps(thread))
        server = Path(codex.__file__).parents[2] / 'tests/fixtures/codex_server.py'
        monkeypatch.setattr(codex, 'AsyncCodexClient', lambda config: AsyncCodexClient(CodexConfig(
            cwd=config.cwd, launch_args_override=(sys.executable, str(server), str(capture), 'read'))))
        result = asyncio.run(processing.process(Agents(config, lambda *a, **kw: None), value, folder))
        after = json.loads((folder / 'submission-state.json').read_text())
        assert after['request'] == value and after['attempts'][0]['evidence'] == evidence
        if status in {'inProgress', 'invalid result'}:
            assert result['persisted'] is True and result['processing'] == 'failed'
            assert len(after['attempts']) == 1 and count(root) == 0
        else:
            assert result['processing'] == 'processed' and result['state'] == 'Ready'
            assert after['attempts'][0]['runtime_observations'][0]['status'] == status
            assert count(root) == (0 if status == 'completed' else 1)
        calls = [json.loads(line) for line in capture.read_text().splitlines()]
        assert [call['method'] for call in calls if 'id' in call] == ['initialize', 'thread/read']
