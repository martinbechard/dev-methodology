"""Human decisions cross HTTP and a subprocess without touching real work items."""
import hashlib
import http.client
import json
import subprocess
import sys
import threading
import time

import pytest

from codex_backlog.decisions import DecisionBridge, DeliveryActionBridge, _submission_runner_active
from codex_backlog.dashboard import create_dashboard_server

SCRIPT = '''
import sys,json,hashlib
from pathlib import Path
request=json.loads(Path(sys.argv[1]).read_text())
identity=hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
kind=request['decision']['kind']
state='Abandoned' if kind=='cancel' else 'Ready'
Path(request['project'],'record.json').write_text(json.dumps({'state':state,'decision':request['decision']}))
print(json.dumps(dict(event='decision_result',project=request['project'],item_id=request['item_id'],decision_id=identity,status='applied',persisted=True,resolution={'allow':'approved','cancel':'cancelled','answer':'answered','retry_blocked':'retry_requested'}[kind],state=state,revision='new',detail='Recorded and read back')))
'''

DELIVERY_SCRIPT = r'''
import sys,json,hashlib
from pathlib import Path
if '--decision-capabilities' in sys.argv:
    print(json.dumps({'event':'decision_capabilities','project':str(Path.cwd()),'supported_protocols':['delivery-actions-v1'],'live_coordinator_protocols':['delivery-actions-v1']}))
    raise SystemExit(0)
request=json.loads(Path(sys.argv[-1]).read_text())
identity=hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
kind=request['decision']['kind']
resolution={'accept_delivery':'accepted','request_changes':'changes_requested','create_followup':'followup_created'}[kind]
state={'accept_delivery':'Completed','request_changes':'Ready','create_followup':'Completed'}[kind]
created={'item_id':'follow-up-'+request['operation_id'],'revision':'e'*64,'locator':'backlog/feature-backlog/follow-up-'+request['operation_id']+'.md'} if kind=='create_followup' else None
print(json.dumps({'event':'decision_result','status':'applied','decision_id':identity,'item_id':request['item_id'],'persisted':True,'resolution':resolution,'state':state,'revision':'c'*64,'workspace':request['workspace'],'locator':request['observed']['locator'],'detail':'Committed and read back','protocol':request['protocol'],'operation_id':request['operation_id'],'created_item':created},ensure_ascii=False))
'''


class DeliveryProvider:
    capabilities = frozenset({'delivery_actions'})

    @staticmethod
    def delivery_action_target(observed):
        return {
            'project': observed['project'], 'workspace': observed['project'],
            'item_id': observed['item_id'],
            'observed': {'locator': observed['path'], 'revision': observed['revision'],
                         'delivery_id': observed['acceptance']['delivery_id']},
            'actions': ['accept_delivery', 'request_changes', 'create_followup'],
        }


def item():
    return dict(item_id='fixture', stored_state='User Action Required', effective_state='User Action Required',
                path='backlog/fixture.md', revision='original', user_action={'question':'May this request proceed?'})


def finish(bridge, job):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        result = bridge.result(job)
        if result['status'] != 'submitted':
            return result
        time.sleep(.01)
    pytest.fail('Decision did not finish')


def test_delivery_action_bridge_preserves_unicode_canonical_identity(tmp_path):
    observed = {
        'project': str(tmp_path), 'item_id': 'fixture', 'path': 'backlog/feature-backlog/fixture.md',
        'revision': 'a' * 64, 'stored_state': 'Completed',
        'acceptance': {'delivery_id': 'd' * 64},
    }
    bridge = DeliveryActionBridge(
        tmp_path, [sys.executable, '-c', DELIVERY_SCRIPT, '--decision'],
        work_item_provider=DeliveryProvider(),
    )
    access = bridge.observe([observed])
    token = access['bindings']['fixture']['token']

    submitted = bridge.submit(token, 'request_changes', {'requested_changes': 'Clarify café behavior.'})
    result = finish(bridge, submitted['job'])

    request = json.loads((bridge.directory / submitted['job'] / 'request.json').read_text())
    expected = hashlib.sha256(json.dumps(
        request, sort_keys=True, separators=(',', ':'), ensure_ascii=False
    ).encode()).hexdigest()
    assert submitted['job'] == expected == result['decision_id']
    assert result['status'] == 'applied' and result['resolution'] == 'changes_requested'
    assert request['decision']['payload']['requested_changes'] == 'Clarify café behavior.'


def test_delivery_actions_require_runner_and_live_coordinator_capability(tmp_path):
    observed = {
        'project': str(tmp_path), 'item_id': 'fixture', 'path': 'backlog/feature-backlog/fixture.md',
        'revision': 'a' * 64, 'stored_state': 'Completed',
        'acceptance': {'delivery_id': 'd' * 64},
    }
    bridge = DeliveryActionBridge(
        tmp_path, [sys.executable, '-c', 'print("old runner")'],
        work_item_provider=DeliveryProvider(),
    )

    access = bridge.observe([observed])

    assert access['enabled'] is False and access['bindings'] == {}
    assert 'unavailable or incompatible' in access['reason'] or 'cannot prove' in access['reason']

    no_live_protocol = DELIVERY_SCRIPT.replace(
        "'live_coordinator_protocols':['delivery-actions-v1']",
        "'live_coordinator_protocols':[]",
    )
    bridge = DeliveryActionBridge(
        tmp_path, [sys.executable, '-c', no_live_protocol, '--decision'],
        work_item_provider=DeliveryProvider(),
    )
    access = bridge.observe([observed])
    assert access['enabled'] is False and access['bindings'] == {}
    assert 'unavailable or incompatible' in access['reason']

    standalone = no_live_protocol.replace("'live_coordinator_protocols':[]", "'live_coordinator_protocols':[], 'standalone_protocols':['delivery-actions-v1']")
    bridge = DeliveryActionBridge(tmp_path, [sys.executable, '-c', standalone, '--decision'], work_item_provider=DeliveryProvider())
    access = bridge.observe([observed])
    assert access['enabled'] is True and 'fixture' in access['bindings']


def test_delivery_action_restart_recovers_final_output_or_marks_orphan_unknown(tmp_path):
    observed = {
        'project': str(tmp_path), 'item_id': 'fixture', 'path': 'backlog/feature-backlog/fixture.md',
        'revision': 'a' * 64, 'stored_state': 'Completed',
        'acceptance': {'delivery_id': 'd' * 64},
    }
    command = [sys.executable, '-c', DELIVERY_SCRIPT, '--decision']
    bridge = DeliveryActionBridge(tmp_path, command, work_item_provider=DeliveryProvider())
    token = bridge.observe([observed])['bindings']['fixture']['token']
    submitted = bridge.submit(token, 'accept_delivery', {})
    applied = finish(bridge, submitted['job'])
    assert applied['status'] == 'applied'
    folder = bridge.directory / submitted['job']
    (folder / 'result.json').write_text(json.dumps(submitted))

    recovered = DeliveryActionBridge(tmp_path, command, work_item_provider=DeliveryProvider())
    assert recovered.result(submitted['job']) == applied

    (folder / 'result.json').write_text(json.dumps(submitted))
    (folder / 'output.jsonl').unlink()
    orphaned = DeliveryActionBridge(tmp_path, command, work_item_provider=DeliveryProvider())
    unknown = orphaned.result(submitted['job'])
    assert unknown['status'] == 'unknown' and unknown['persisted'] is None
    assert unknown['operation_id'] == submitted['operation_id']


def test_delivery_action_exact_changes_replay_can_report_later_source_state(tmp_path):
    bridge = DeliveryActionBridge(
        tmp_path, [sys.executable, '-c', DELIVERY_SCRIPT, '--decision'],
        work_item_provider=DeliveryProvider(),
    )
    request = {
        'protocol': 'delivery-actions-v1', 'operation_id': '1' * 32,
        'project': str(tmp_path), 'item_id': 'fixture', 'workspace': str(tmp_path),
        'observed': {
            'locator': 'backlog/feature-backlog/fixture.md',
            'revision': 'a' * 64, 'delivery_id': 'd' * 64,
        },
        'decision': {'kind': 'request_changes', 'payload': {'requested_changes': 'Refine it.'}},
    }
    identity = hashlib.sha256(json.dumps(
        request, sort_keys=True, ensure_ascii=False, separators=(',', ':')
    ).encode()).hexdigest()
    result = {
        'status': 'already_applied', 'decision_id': identity, 'item_id': 'fixture',
        'persisted': True, 'resolution': 'changes_requested', 'state': 'Completed',
        'revision': 'b' * 64, 'workspace': str(tmp_path),
        'locator': 'backlog/feature-backlog/fixture.md',
        'detail': 'Historical receipt matched; current redelivery was observed.',
        'protocol': 'delivery-actions-v1', 'operation_id': '1' * 32,
        'created_item': None,
    }

    validated = bridge._validated_result(request, result)

    assert validated['status'] == 'already_applied'
    assert validated['state'] == 'Completed'


@pytest.mark.parametrize('kind,answer,state', [('allow',None,'Ready'), ('cancel',None,'Abandoned'), ('answer','Option B','Ready'), ('answer','  Option B\nCafé  \n','Ready')])
def test_subprocess_persistence_and_duplicate_submission(tmp_path,kind,answer,state):
    bridge=DecisionBridge(tmp_path,[sys.executable,'-c',SCRIPT])
    token=bridge.observe([item()])['bindings']['fixture']['token']
    submitted=bridge.submit(token,kind,answer)
    assert submitted['request_identity'] == {'binding': token, 'revision': 'original', 'question': 'May this request proceed?'}
    result=finish(bridge,submitted['job'])
    assert result['persisted'] is True and result['state']==state
    assert json.loads((tmp_path/'record.json').read_text())['decision']==dict(kind=kind,answer=answer)
    assert bridge.submit(token,kind,answer)==result
    bridge.observe([])
    with pytest.raises(ValueError): bridge.submit(token,kind,answer)


def test_unconfirmed_output_never_claims_persistence(tmp_path):
    bridge=DecisionBridge(tmp_path,[sys.executable,'-c','print("started")'])
    token=bridge.observe([item()])['bindings']['fixture']['token']
    result=finish(bridge,bridge.submit(token,'allow',None)['job'])
    assert result['status']=='unknown' and result['persisted'] is None
    assert not (tmp_path/'record.json').exists()


def test_restart_cannot_override_a_collected_command_failure(tmp_path):
    command = [sys.executable, '-c', SCRIPT + '\nsys.exit(9)\n']
    bridge = DecisionBridge(tmp_path, command)
    token = bridge.observe([item()])['bindings']['fixture']['token']
    job = bridge.submit(token, 'allow', None)['job']
    failed = finish(bridge, job)
    assert failed['status'] == 'unknown' and failed['persisted'] is None
    assert bridge.result(job) == failed
    assert bridge.submit(token, 'allow', None) == failed

    restarted = DecisionBridge(tmp_path, command)
    assert restarted.result(job) == failed
    token = restarted.observe([item()])['bindings']['fixture']['token']
    assert restarted.submit(token, 'allow', None) == failed


def test_request_identity_uses_opaque_binding_when_public_question_is_redacted(tmp_path):
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', 'print("timeout")'])
    local_item = item()
    local_item['user_action']['question'] = 'May work in /Users/example/private-project proceed?'
    observed = bridge.observe([local_item])
    token = observed['bindings']['fixture']['token']
    assert observed['bindings']['fixture']['question'] == 'May work in [local project: private-project] proceed?'
    submitted = bridge.submit(token, 'allow', None)
    assert submitted['request_identity']['binding'] == token
    assert submitted['request_identity']['revision'] == local_item['revision']


@pytest.mark.parametrize("blocked", [False, True])
def test_http_binding_origin_and_csrf(tmp_path, blocked):
    observed_item = item()
    if blocked:
        observed_item.update(stored_state="Blocked", user_action=None, preventing_cause="Service unavailable")
    collector=lambda *args: {'items':[observed_item], 'executions':[], 'history':{}, 'coverage':{}}
    server=create_dashboard_server(tmp_path,[],tmp_path/'analytics',port=0,collector=collector,decision_command=[sys.executable,'-c',SCRIPT])
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    port=server.server_address[1]
    def request(method,path,body=None,headers=None):
        client=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
        client.request(method,path,body=json.dumps(body) if body is not None else None,headers=headers or {})
        response=client.getresponse();result=response.status,json.loads(response.read());client.close();return result
    try:
        status,snapshot=request('GET','/api/snapshot');assert status==200
        access=snapshot['decisions'];body=dict(binding=access['bindings']['fixture']['token'],kind='retry_blocked' if blocked else 'allow',answer='Service restored' if blocked else None)
        headers={'Origin':f'http://127.0.0.1:{port}','Content-Type':'application/json','X-Decision-Token':access['csrf']}
        assert request('POST','/api/decisions',body)[0]==403
        assert request('POST','/api/decisions',body,{**headers,'Origin':'https://foreign.invalid'})[0]==403
        assert request('POST','/api/decisions',{**body,'binding':'made-up'},headers)[0]==400
        status,result=request('POST','/api/decisions',body,headers);assert status==202
        assert result['request_identity'] == {'binding': access['bindings']['fixture']['token'], 'revision': 'original', 'question': 'Service unavailable' if blocked else 'May this request proceed?'}
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            _,result=request('GET','/api/decisions/'+result['job'])
            if result['status']!='submitted':break
            time.sleep(.01)
        assert result['persisted'] is True
        assert json.loads((tmp_path/'record.json').read_text())['state']=='Ready'
        assert request('GET','/api/health')[1]['read_only'] is False
    finally:
        server.shutdown();thread.join(3);server.server_close()


def test_restart_recovers_saved_request_and_final_acknowledgement(tmp_path):
    bridge=DecisionBridge(tmp_path,[sys.executable,'-c',SCRIPT])
    token=bridge.observe([item()])['bindings']['fixture']['token']
    submitted=bridge.submit(token,'allow',None)
    result=finish(bridge,submitted['job'])
    folder=bridge.directory/submitted['job']
    # Simulate dashboard exit after the CLI writes its final event but before
    # the dashboard updates its own receipt.
    (folder/'result.json').write_text(json.dumps(submitted))
    recovered=DecisionBridge(tmp_path,[sys.executable,'-c','raise Exception("must not relaunch")'])
    assert recovered.result(submitted['job'])['persisted'] is True
    recovered_job = recovered.observe([item()])['jobs'][0]
    assert recovered_job['state']=='Ready'
    assert recovered_job['request_identity'] == {'binding': token, 'revision': 'original', 'question': 'May this request proceed?'}
    assert len(list(bridge.directory.glob('*/request.json')))==1


@pytest.mark.parametrize(('kind', 'native_status', 'processing', 'exit_code', 'expected'), [
    ('answer', 'saved', 'in_progress', 0, 'unknown'),
    ('answer', 'saved', 'failed', 1, 'unknown'),
    ('answer', 'applied', 'processed', 0, 'applied'),
    ('allow', 'applied', 'processed', 0, 'applied'),
])
def test_native_decision_receipt_survives_dashboard_restart(
    tmp_path, kind, native_status, processing, exit_code, expected,
):
    script = SCRIPT.split('print(json.dumps', 1)[0] + f'''
print(json.dumps(dict(event='decision_result', project=request['project'],
    item_id=request['item_id'], decision_id=identity, status={native_status!r},
    persisted=True, resolution='none', state='User Action Required',
    revision='a'*64, detail='Saved', protocol='human-submissions-v1',
    processing={processing!r}, workspace=request['workspace'],
    locator=request['observed']['locator'])))
sys.exit({exit_code})
'''
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', script])
    collect = bridge._run
    collected = threading.Event()

    def collect_receipt(*args):
        collect(*args)
        collected.set()

    bridge._run = collect_receipt
    token = bridge.observe([item()])['bindings']['fixture']['token']
    answer = 'Use the existing assignment.' if kind == 'answer' else None
    submitted = bridge.submit(token, kind, answer)
    job = submitted['job']
    assert collected.wait(3)
    first = bridge.result(job)
    assert first['status'] == expected
    assert first['persisted'] is True
    assert first['processing'] == processing

    folder = bridge.directory / job
    (folder / 'result.json').write_text(json.dumps(submitted))
    restarted = DecisionBridge(tmp_path, [sys.executable, '-c', 'raise AssertionError'])
    assert restarted.result(job) == first

    (folder / 'result.json').write_text(json.dumps(submitted))
    duplicate = DecisionBridge(tmp_path, [sys.executable, '-c', 'raise AssertionError'])
    # Restore the displayed target without first polling the stored result.
    duplicate.targets[token] = bridge.targets[token]
    assert duplicate.submit(token, kind, answer) == first
    if native_status == 'applied':
        (folder / 'result.json').write_text(json.dumps(submitted))
        retry = DecisionBridge(tmp_path, [sys.executable, '-c', 'raise AssertionError'])
        assert retry.retry(job) == first
        assert not list(folder.glob('output-*.jsonl'))

    output = folder / 'output.jsonl'
    event = json.loads(output.read_text())
    output.write_text(json.dumps({**event, 'workspace': str(tmp_path / 'other')}))
    (folder / 'result.json').write_text(json.dumps(submitted))
    assert restarted.result(job)['status'] == 'unknown'


def test_historical_resolution_is_not_a_new_approval(tmp_path):
    script = '\n'.join(line for line in SCRIPT.splitlines() if not line.startswith('Path(request'))
    script = script.replace("status='applied'", "status='already_resolved'") + '\nsys.exit(3)\n'
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', script])
    token = bridge.observe([item()])['bindings']['fixture']['token']
    result = finish(bridge, bridge.submit(token, 'allow', None)['job'])
    assert result['status'] == 'already_resolved'
    assert result['persisted'] is True
    assert not (tmp_path / 'record.json').exists()


def test_retry_unknown_preserves_identity_and_deduplicates(tmp_path):
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', 'print("timeout")'])
    token = bridge.observe([item()])['bindings']['fixture']['token']
    job = bridge.submit(token, 'answer', 'Option B')['job']
    assert finish(bridge, job)['status'] == 'unknown'
    folder = bridge.directory / job
    original = (folder / 'request.json').read_bytes()
    bridge.command = [sys.executable, '-c', 'import time; time.sleep(.1)\n' + SCRIPT]
    first = bridge.retry(job)
    assert bridge.retry(job) == first
    result = finish(bridge, job)
    assert result['persisted'] is True
    assert bridge.retry(job) == result
    assert (folder / 'request.json').read_bytes() == original
    assert len(list(folder.glob('output-*.jsonl'))) == 1
    assert len(list(bridge.directory.glob('*/request.json'))) == 1
    with pytest.raises(ValueError):
        bridge.retry('../outside')


def test_blocked_comment_retry_is_bound_persisted_and_deduplicated(tmp_path):
    blocked = {**item(), 'stored_state': 'Blocked', 'user_action': None,
               'provider_blocker': {'reason': 'Service unavailable'}}
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', SCRIPT])
    token = bridge.observe([blocked])['bindings']['fixture']['token']
    for kind, answer in [('allow', None), ('answer', 'go'), ('retry_blocked', ''),
                         ('retry_blocked', '   '), ('retry_blocked', 'x' * 8001)]:
        with pytest.raises(ValueError):
            bridge.submit(token, kind, answer)
    result = finish(bridge, bridge.submit(token, 'retry_blocked', 'Service restarted')['job'])
    assert result['persisted'] is True and result['state'] == 'Ready'
    assert result['resolution'] == 'retry_requested'
    assert json.loads((tmp_path / 'record.json').read_text())['decision'] == {
        'kind': 'retry_blocked', 'answer': 'Service restarted'}
    assert bridge.submit(token, 'retry_blocked', 'Service restarted') == result
    bridge.observe([{**blocked, 'stored_state': 'Running'}])
    with pytest.raises(ValueError):
        bridge.submit(token, 'retry_blocked', 'Try again')


def test_retry_blocked_cannot_answer_an_approval(tmp_path):
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', SCRIPT])
    token = bridge.observe([item()])['bindings']['fixture']['token']
    with pytest.raises(ValueError):
        bridge.submit(token, 'retry_blocked', 'Try again')


def test_replay_exposes_exact_retry_for_interrupted_decision(tmp_path):
    command = [sys.executable, '-c', SCRIPT]
    bridge = DecisionBridge(tmp_path, command)
    bridge._run = lambda *args: None
    token = bridge.observe([item()])['bindings']['fixture']['token']
    operation = 'a' * 32
    answer = '  Resume this exact answer.  '
    job = bridge.submit(token, 'answer', answer, operation)['job']

    restarted = DecisionBridge(tmp_path, command)
    replay = restarted.submit(token, 'answer', answer, operation)
    assert replay['job'] == job and replay['status'] == 'unknown'
    result = finish(restarted, restarted.retry(job)['job'])
    assert result['persisted'] is True
    assert json.loads((tmp_path / 'record.json').read_text())['decision']['answer'] == answer


def test_detached_submission_runner_keeps_ownership_after_parent_exit(tmp_path):
    script = """
import sys
from pathlib import Path
from codex_backlog.decisions import _run_submission_command

folder = Path(sys.argv[1])
runner = '''
import sys, time
from pathlib import Path
folder = Path(sys.argv[1]).parent
(folder / 'started').touch()
deadline = time.monotonic() + 5
while not (folder / 'finish').exists() and time.monotonic() < deadline:
    time.sleep(.01)
print('runner completed')
'''
_run_submission_command([sys.executable, '-c', runner], folder, folder)
"""
    parent = subprocess.Popen([sys.executable, '-c', script, str(tmp_path)])
    try:
        deadline = time.monotonic() + 3
        while not (tmp_path / 'started').exists():
            assert parent.poll() is None and time.monotonic() < deadline
            time.sleep(.01)
        parent.kill()
        parent.wait(2)
        assert _submission_runner_active(tmp_path)
    finally:
        (tmp_path / 'finish').touch()
        if parent.poll() is None:
            parent.kill()
            parent.wait(2)
    deadline = time.monotonic() + 3
    while _submission_runner_active(tmp_path):
        assert time.monotonic() < deadline
        time.sleep(.01)
    assert (tmp_path / 'output.jsonl').read_text().strip() == 'runner completed'


@pytest.mark.parametrize('action', ['answer', 'request_changes'])
def test_lost_http_response_replays_one_exact_operation_after_restart(tmp_path, monkeypatch, action):
    from codex_backlog import dashboard

    usage_entered, usage_release = threading.Event(), threading.Event()
    original_usage = dashboard._dependent_usage

    def delayed_usage(*args):
        usage_entered.set()
        assert usage_release.wait(10)
        return original_usage(*args)

    monkeypatch.setattr(dashboard, "_dependent_usage", delayed_usage)
    from codex_backlog.work_item_provider import configured_provider

    delivery = action == 'request_changes'
    observed = item()
    provider = configured_provider(tmp_path)
    endpoint = '/api/delivery-actions' if delivery else '/api/decisions'
    control = 'delivery_actions' if delivery else 'decisions'
    token_header = 'X-Delivery-Action-Token' if delivery else 'X-Decision-Token'
    gate = tmp_path / 'release-processing'
    wait_for_release = (
        "import time\nfrom pathlib import Path\n"
        f"gate = Path({str(gate)!r})\n"
        "limit = time.monotonic() + 10\n"
        "while not gate.exists() and time.monotonic() < limit:\n"
        "    time.sleep(.01)\n"
        "assert gate.exists(), 'Processing was never released'\n"
    )
    runner = DELIVERY_SCRIPT if delivery else SCRIPT
    if delivery:
        gate_after_capabilities = "request=json.loads"
        runner = runner.replace(gate_after_capabilities, wait_for_release + gate_after_capabilities, 1)
    else:
        runner = wait_for_release + runner
    command = [sys.executable, '-c', runner, *(['--decision'] if delivery else [])]
    if delivery:
        observed.update(project=str(tmp_path), revision='a' * 64, stored_state='Completed',
                        acceptance={'delivery_id': 'd' * 64})
        monkeypatch.setattr(provider, 'delivery_action_target', DeliveryProvider.delivery_action_target)
    rows = [observed]
    operation = '1' * 32
    exact_text = '  Keep this  café\nnext line  '
    payload = {'payload': {'requested_changes': exact_text}} if delivery else {'answer': exact_text}
    saved = tmp_path / '.agent-ops' / f'dashboard-{control.replace("_", "-")}'

    def start():
        server = create_dashboard_server(
            tmp_path, [], tmp_path / 'analytics', port=0, decision_command=command,
            collector=lambda *args: {'items': rows, 'executions': [], 'history': {}, 'coverage': {}},
            work_item_provider=provider,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    def stop(server, thread):
        server.shutdown()
        thread.join(3)
        server.server_close()

    def send(server, path, body=None, csrf=None, *, drop=False, submission_id=None):
        port = server.server_address[1]
        client = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            if body is None:
                client.request('GET', path)
            else:
                headers = {
                    'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json',
                    token_header: csrf, 'X-Submission-Operation': operation,
                }
                if submission_id is not None:
                    headers['X-Item-Submission'] = submission_id
                client.request('POST', path, json.dumps(body), headers)
            response = client.getresponse()
            if drop:
                return response.status
            return response.status, json.loads(response.read())
        finally:
            client.close()

    server, thread = start()
    try:
        _, snapshot = send(server, '/api/snapshot?view=interactive')
        assert usage_entered.wait(1)
        assert snapshot['usage_refresh']['status'] == 'pending'
        access = snapshot[control]
        body = {'binding': access['bindings']['fixture']['token'], 'kind': action, **payload}
        started = time.monotonic()
        initial_submission = '12345678-1234-4234-8234-123456789abc'
        replay_submission = '12345678-1234-4234-8234-123456789abd'
        assert send(server, endpoint, body, access['csrf'], drop=True,
                    submission_id=initial_submission) == 202
        assert time.monotonic() - started <= 2
        assert not gate.exists()
        started = time.monotonic()
        status, queued = send(server, endpoint, body, access['csrf'],
                              submission_id=replay_submission)
        assert time.monotonic() - started <= 2
        assert status == 202 and queued['status'] == 'submitted' and queued['persisted'] is None
        http_receipt = tmp_path / '.agent-ops' / 'dashboard-submissions' / (replay_submission + '.json')
        assert http_receipt.is_file()
        http_receipt.unlink()
        receipt_status, receipt = send(server, '/api/item-submissions/' + replay_submission)
        assert receipt_status == 200 and receipt['result']['job'] == queued['job']
        assert json.loads((saved / queued['job'] / 'request.json').read_bytes())['decision'] == {
            'kind': action, **payload,
        }
        assert not usage_release.is_set()
        usage_release.set()
        folder = saved / queued['job']
        deadline = time.monotonic() + 3
        while not (folder / 'output.jsonl').is_file():
            assert time.monotonic() < deadline
            time.sleep(.01)
        inode = (folder / 'output.jsonl').stat().st_ino
        # Another dashboard has an empty in-memory active set while the command holds the lock.
        restarted, restart_thread = start()
        try:
            _, new_snapshot = send(restarted, '/api/snapshot')
            csrf = new_snapshot[control]['csrf']
            for candidate in (body, {'retry_job': queued['job']}):
                status, pending = send(restarted, endpoint, candidate, csrf)
                assert status == 202 and pending['status'] == 'submitted'
                assert pending['job'] == queued['job']
            assert (folder / 'output.jsonl').stat().st_ino == inode
            assert list(folder.glob('output-*.jsonl')) == []
        finally:
            stop(restarted, restart_thread)
        gate.touch()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            requests = list(saved.glob('*/request.json'))
            if requests:
                job = requests[0].parent.name
                status, receipt = send(server, f'{endpoint}/{job}')
                if status == 200 and receipt['persisted'] is True:
                    break
            time.sleep(.02)
        else:
            pytest.fail('The initial submission did not reach a confirmed receipt')
        assert json.loads(requests[0].read_bytes())['decision'] == {'kind': action, **payload}
    finally:
        usage_release.set()
        stop(server, thread)


    rows.clear()  # A successful submission may remove the original form.
    server, thread = start()
    try:
        _, snapshot = send(server, '/api/snapshot')
        access = snapshot[control]
        assert not access['bindings']
        status, replay = send(server, endpoint, body, access['csrf'])
        assert status == 202 and replay['job'] == job and replay['persisted'] is True
        assert send(server, endpoint, {**body, **({'payload': {'requested_changes': exact_text + '!'}}
                    if delivery else {'answer': exact_text + '!'})}, access['csrf'])[0] == 400
        assert len(list(saved.glob('*/request.json'))) == 1
    finally:
        stop(server, thread)

def test_submission_receipt_survives_response_loss_and_validates_access(tmp_path):
    """A departed page can reconcile a definite HTTP rejection without replaying it."""
    collector = lambda *args: {'items': [item()], 'executions': [], 'history': {}, 'coverage': {}}
    server = create_dashboard_server(tmp_path, [], tmp_path/'analytics', port=0,
                                     collector=collector, decision_command=[sys.executable, '-c', SCRIPT])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    submission = '12345678-1234-4234-8234-123456789abc'
    headers = {'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json',
               'X-Item-Submission': submission, 'X-Decision-Token': 'invalid'}
    try:
        client = http.client.HTTPConnection('127.0.0.1', port)
        client.request('POST', '/api/decisions', body='{}', headers=headers)
        assert client.getresponse().status == 403
        client.close()
        for endpoint, extra, expected in [
            ('/api/item-submissions/' + submission, {}, 200),
            ('/api/item-submissions/' + submission, {'Origin': 'https://foreign.invalid'}, 403),
            ('/api/item-submissions/../private', {}, 400),
            ('/api/item-submissions/12345678-1234-4234-8234-000000000000', {}, 404),
        ]:
            client = http.client.HTTPConnection('127.0.0.1', port)
            client.request('GET', endpoint, headers=extra)
            response = client.getresponse()
            assert response.status == expected
            if expected == 200:
                receipt = json.loads(response.read())
                assert receipt['http_status'] == 403
                assert 'same-origin decision form' in receipt['result']['error']
            client.close()
    finally:
        server.shutdown()
        thread.join(3)
        server.server_close()

def test_submission_binding_is_durable_before_execution_and_survives_retry(tmp_path):
    submission = '12345678-1234-4234-8234-123456789abc'
    bridge = DecisionBridge(tmp_path, [sys.executable, '-c', 'print("timeout")'])
    token = bridge.observe([item()])['bindings']['fixture']['token']
    job = bridge.submit(token, 'answer', 'Exact answer', submission_id=submission)['job']
    assert (bridge.directory / ('submission-' + submission + '.json')).read_text() == job
    assert finish(bridge, job)['status'] == 'unknown'
    bridge.command = [sys.executable, '-c', SCRIPT]
    retried = '12345678-1234-4234-8234-123456789abd'
    bridge.retry(job, submission_id=retried)
    assert (bridge.directory / ('submission-' + retried + '.json')).read_text() == job
    assert finish(bridge, job)['persisted'] is True
    with pytest.raises(ValueError, match='another job'):
        bridge.submit(token, 'answer', 'Different answer', submission_id=submission)
    with pytest.raises(ValueError, match='Invalid submission'):
        bridge.submit(token, 'answer', 'Different answer', submission_id='../outside')
