"""Exercise dashboard -> standalone harness -> committing file provider with no scheduler."""
import json
import os
from pathlib import Path
import sys
import time

import pytest
from codex_backlog.decisions import DeliveryActionBridge
from test_delivery_acceptance import acceptance, record, initialize, commit_all, item, READY_COUNT


@pytest.mark.parametrize('kind,payload,resolution,state', [
    ('accept_delivery', {}, 'accepted', 'Completed'),
    ('request_changes', {'requested_changes': 'Correct offline behavior'}, 'changes_requested', 'Ready'),
    ('create_followup', {'title': 'Offline follow-up', 'type': 'Defect', 'requested_work': 'Verify this behavior'}, 'followup_created', 'Awaiting acceptance'),
])
def test_standalone_delivery_commits_and_replays_without_scheduler(tmp_path, kind, payload, resolution, state):
    source = os.environ.get('OFFLINE_HARNESS_SOURCE')
    if not source:
        pytest.skip('OFFLINE_HARNESS_SOURCE selects the companion candidate')
    repo = tmp_path / 'project'
    repo.mkdir()
    initialize(repo)
    record(repo, 'offline-delivery', status='Awaiting acceptance', acceptance_record=acceptance())
    commit_all(repo)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'project': str(repo), 'state': str(tmp_path / 'runtime'),
        **{role: [sys.executable, '-c', 'raise RuntimeError("No worker may start")'] for role in ('access', 'development', 'merge')},
        'work_item_provider': {'type': 'file', 'command': [sys.executable, str(READY_COUNT)],
                               'delivery_action_command': [sys.executable, str(READY_COUNT)]},
    }))
    command = [sys.executable, '-c', 'import sys; sys.path.insert(0, ' + repr(str(Path(source) / 'src')) + '); from backlog_harness.cli import main; main()',
               '--config', str(config), '--decision']
    bridge = DeliveryActionBridge(repo, command)
    before = item(repo, 'offline-delivery')
    access = bridge.observe([before])
    assert access['enabled'] is True
    job = bridge.submit(access['bindings']['offline-delivery']['token'], kind, payload)
    def finish():
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = bridge.result(job['job'])
            if result and result['status'] != 'submitted':
                return result
            time.sleep(.02)
        pytest.fail('Standalone delivery did not return a saved result')
    result = finish()
    assert result['persisted'] is True, result
    assert result['resolution'] == resolution
    assert item(repo, 'offline-delivery')['stored_state'] == state
    assert not (tmp_path / 'runtime' / 'heartbeat.json').exists()
    bridge.retry(job['job'])
    repeated = finish()
    assert repeated['persisted'] is True, repeated
    assert repeated['operation_id'] == result['operation_id']
    if kind == 'create_followup':
        assert repeated['created_item']['item_id'] == result['created_item']['item_id']
