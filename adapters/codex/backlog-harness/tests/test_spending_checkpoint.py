"""Spending decisions retain costs and require review after every hold."""
import json

import pytest
from codex_backlog.execution_usage import RATES_CHECKED_AT
from codex_backlog.spending_checkpoint import SpendingCheckpoint


def approval(**changes):
    return {'window_id': 'approved-window', 'item_id': 'item', 'invocation_ids': ['execution'],
            'review_id': 'user-approval', 'maximum_usd': 50, 'checkpoint_usd': 10, **changes}


def measured(cost=1, **changes):
    return [{'execution_id': 'execution', 'item_id': 'item', 'cost_usd': cost,
             'cost_status': 'estimated', 'measurement_status': 'measured', 'gaps': [],
             'rates_checked_at': RATES_CHECKED_AT, **changes}]


def test_threshold_latches_on_restart_and_explicit_review_preserves_total(tmp_path):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    first = monitor.update(approval(), measured(), observed_at=100, now=100)
    assert first['hold'] is None
    lease = json.loads(monitor.lease_path.read_text())['items']['item']
    assert lease == {'issued_at': 100, 'allow_until': 102}
    assert monitor.update(approval(), measured(10.2), observed_at=101, now=101)['hold'] == 'checkpoint_reached'
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    assert monitor.update(approval(), measured(10.2), observed_at=102, now=102)['hold']
    assert json.loads(monitor.lease_path.read_text())['items'] == {}
    with pytest.raises(ValueError, match='explicit review'):
        monitor.update(approval(checkpoint_usd=20), measured(10.2), observed_at=103, now=103)
    resumed = monitor.update(approval(checkpoint_usd=20, review_id='review-1'),
                             measured(10.2), observed_at=104, now=104)
    assert resumed['hold'] is None and resumed['total_usd'] == 10.2


@pytest.mark.parametrize('change', [
    {'cost_status': 'partial'}, {'gaps': ['unobserved_descendant_usage']},
    {'rates_checked_at': 'old'}, {'cost_usd': float('nan')}, {'cost_usd': True},
    {'item_id': 'other'}, {'measurement_status': 'partial'}])
def test_partial_unknown_and_wrong_identity_hold(tmp_path, change):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    assert monitor.update(approval(), measured(**change), observed_at=100, now=100)['hold']
    assert json.loads(monitor.lease_path.read_text())['items'] == {}


def test_missing_execution_regression_and_stale_data_never_clear_hold(tmp_path):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(2), observed_at=100, now=100)
    assert monitor.update(approval(), [], observed_at=101, now=101)['hold'] == 'incomplete_invocation_coverage'
    state = monitor.update(approval(review_id='review'), measured(1), observed_at=102, now=102)
    assert state['hold'] == 'cost_regressed' and state['total_usd'] == 2
    assert monitor.update(approval(review_id='review'), measured(2), observed_at=103, now=103)['hold']
    assert monitor.update(approval(review_id='review-2'), measured(2), observed_at=90, now=104)['hold']


def test_invalid_policy_closes_existing_lease_and_identity_cannot_reset_cost(tmp_path):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(2), observed_at=100, now=100)
    with pytest.raises(ValueError, match='identity changed'):
        monitor.update(approval(window_id='reset'), measured(), observed_at=101, now=101)
    assert json.loads(monitor.lease_path.read_text())['items'] == {}
    assert json.loads(monitor.state_path.read_text())['total_usd'] == 2
    assert monitor.update(approval(), measured(2), observed_at=102, now=102)['hold']


def test_healthy_renewal_never_publishes_transient_hold(tmp_path, monkeypatch):
    from codex_backlog import spending_checkpoint
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(2), observed_at=100, now=100)
    save = spending_checkpoint._save
    writes = []
    def observe(path, value):
        if path == monitor.lease_path:
            writes.append(value)
        else:
            # A concurrent guardian still sees the previous valid authorization.
            assert json.loads(monitor.lease_path.read_text())['items']['item']['allow_until'] == 102
        save(path, value)
    monkeypatch.setattr(spending_checkpoint, '_save', observe)
    monitor.update(approval(), measured(3), observed_at=101, now=101)
    assert len(writes) == 1 and 'item' in writes[0]['items']


def test_missing_retained_cost_cannot_reduce_spend(tmp_path):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(4), observed_at=100, now=100)
    state = json.loads(monitor.state_path.read_text())
    state['costs'] = {}
    monitor.state_path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match='Inconsistent'):
        monitor.update(approval(), measured(1), observed_at=101, now=101)
    assert json.loads(monitor.lease_path.read_text())['items'] == {}
    assert json.loads(monitor.state_path.read_text())['total_usd'] == 4


def test_old_review_replay_cannot_release_later_hold_after_restart(tmp_path):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(), observed_at=100, now=100)
    monitor.update(approval(review_id='review-b'), measured(cost_status='partial'), observed_at=101, now=101)
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    with pytest.raises(ValueError, match='Previously consumed'):
        monitor.update(approval(), measured(), observed_at=102, now=102)
    assert json.loads(monitor.lease_path.read_text())['items'] == {}


def test_null_checkpoint_is_corruption_not_a_new_window(tmp_path):
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(11), observed_at=100, now=100)
    monitor.state_path.write_text('null')
    with pytest.raises(ValueError, match='must be an object'):
        monitor.update(approval(), measured(), observed_at=101, now=101)
    assert monitor.state_path.read_text() == 'null'
    assert json.loads(monitor.lease_path.read_text())['items'] == {}


def test_exception_hold_persists_before_lease_close_even_on_crash(tmp_path, monkeypatch):
    from codex_backlog import spending_checkpoint
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    monitor.update(approval(), measured(), observed_at=100, now=100)
    save = spending_checkpoint._save
    def crash(path, value):
        if path == monitor.lease_path:
            raise SystemExit('publisher crashed before lease close')
        save(path, value)
    with monkeypatch.context() as patch:
        patch.setattr(spending_checkpoint, '_save', crash)
        with pytest.raises(SystemExit):
            monitor.update(approval(checkpoint_usd=20), measured(), observed_at=101, now=101)
    monitor = SpendingCheckpoint(tmp_path, tmp_path)
    assert monitor.update(approval(), measured(), observed_at=102, now=102)['hold'] == 'invalid_checkpoint_input'
