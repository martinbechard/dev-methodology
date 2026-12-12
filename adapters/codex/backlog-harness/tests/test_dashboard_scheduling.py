"""Dispatcher visibility is an observation, never permission to run workers."""
from types import SimpleNamespace

import pytest

from codex_backlog.cli import build_dashboard_scheduling


def test_scheduling_refresh_observes_status_changes(tmp_path):
    path = tmp_path / 'automation.toml'
    path.write_text('status = "ACTIVE"\nprompt = "private instructions"\n')
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=2), {
        'recovery': {'effective_mode': 'MULTITASK'},
        'efficiency': {'dashboard_dispatcher_status_file': str(path)}})
    active = collect()
    assert active == {'mode': 'MULTITASK', 'concurrency': 2, 'paused': False,
                      'observed_at': path.stat().st_mtime,
                      'resources': None, 'resource_status': 'unavailable', 'resources_observed_at': None, 'reservations': [], 'epoch': None, 'invocation_limit': None, 'authority': []}
    path.write_text('status = "PAUSED"\n')
    paused = collect()
    assert paused['paused'] is True
    assert paused['observed_at'] == path.stat().st_mtime
    assert set(paused) == {'mode', 'concurrency', 'paused', 'observed_at', 'resources', 'resource_status', 'resources_observed_at', 'reservations', 'epoch', 'invocation_limit', 'authority'}


@pytest.mark.parametrize('content', [None, 'not toml', 'status = "UNKNOWN"',
                                     'status = true', 'prompt = "private"'])
def test_missing_or_invalid_dispatcher_state_is_unknown(tmp_path, content):
    path = tmp_path / 'automation.toml'
    if content is not None:
        path.write_text(content)
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=3), {
        'efficiency': {'dashboard_dispatcher_status_file': str(path)}})
    assert collect() == {'mode': None, 'concurrency': 3, 'paused': None, 'observed_at': None,
                         'resources': None, 'resource_status': 'unavailable', 'resources_observed_at': None, 'reservations': [], 'epoch': None, 'invocation_limit': None, 'authority': []}


def test_scheduling_configuration_is_optional():
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=2), {})
    assert collect() == {'mode': None, 'concurrency': 2, 'paused': None, 'observed_at': None,
                         'resources': None, 'resource_status': 'unavailable', 'resources_observed_at': None, 'reservations': [], 'epoch': None, 'invocation_limit': None, 'authority': []}



def test_resource_observation_is_filtered_fresh_and_private(tmp_path, monkeypatch):
    import codex_backlog.claims as claims
    import codex_backlog.cli as cli
    calls = []
    clock = [100.0]
    monkeypatch.setattr(cli.time, 'monotonic', lambda: clock[0])

    class FakeClaims:
        def __init__(self, repository, command):
            assert repository == tmp_path
            assert command == ['/configured/helper']

        def status(self):
            calls.append('status')
            return {'schema_version': 2, 'outcome': 'STATUS', 'claims': [
                {'claim_id': 'work-only', 'files': ['private/path']},
                {'claim_id': 'timed', 'resources': ['port:8767'], 'agent': 'Northstar',
                 'task': 'dashboard', 'deadline': {'hard_stop_at': 'private'},
                 'environment': {'SECRET': 'private'}, 'resource_id': 'port:8767'}]}

    monkeypatch.setattr(claims, 'McpClaims', FakeClaims)
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=2, source_repo=tmp_path),
        {'efficiency': {'dashboard_claim_helper_command': ['/configured/helper']}})
    one, two = collect(), collect()
    assert calls == ['status', 'status']
    assert one['resource_status'] == 'observed'
    assert one["reservations"] == two["reservations"]
    assert len(one['resources']) == 1
    assert set(one['resources'][0]) == {'claim_id', 'agent', 'task', 'resources', 'resource_id', 'observed_at'}
    assert one['resources'][0]['claim_id'] == 'timed'
    one['resources'].clear()
    assert len(collect()['resources']) == 1
    clock[0] += 301
    assert len(collect()['resources']) == 1
    assert calls == ['status', 'status', 'status', 'status']


def test_resource_observation_failure_stays_unknown(tmp_path, monkeypatch):
    import codex_backlog.claims as claims

    class Unavailable:
        def __init__(self, *args):
            pass

        def status(self):
            raise OSError('private transport failure')

    monkeypatch.setattr(claims, 'McpClaims', Unavailable)
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=2, source_repo=tmp_path),
        {'efficiency': {'dashboard_claim_helper_command': ['/configured/helper']}})
    result = collect()
    assert result['resource_status'] == 'unavailable'
    assert result['resources'] is None
    assert result['resources_observed_at'] is None


def test_operational_observations_are_passed_without_shared_mutable_state():
    observations = [{"item_id": "one", "state": "deferred"}]
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=2), {
        "efficiency": {"dashboard_item_observations": observations}})
    first = collect()
    assert first["item_observations"] == observations
    first["item_observations"][0]["state"] = "canceled"
    assert collect()["item_observations"] == observations
    assert collect()["paused"] is None


def test_malformed_observations_reach_projection_validation():
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=2), {
        "efficiency": {"dashboard_item_observations": "invalid"}})
    assert collect()["item_observations"] == "invalid"

@pytest.mark.parametrize('content', ['[]', 'null', '"invalid"'])
def test_malformed_shared_result_does_not_break_observation(tmp_path, content):
    path=tmp_path/'current.json';path.write_text(content)
    observe=build_dashboard_scheduling(SimpleNamespace(concurrency=2), {'efficiency':{'dashboard_scheduling_result_file':str(path)}})
    assert observe()['paused'] is None


@pytest.mark.parametrize("mode", ["SOLO", "MULTITASK", None])
@pytest.mark.parametrize("state", ["ACTIVE", "PAUSED", "UNKNOWN"])
def test_mode_and_dispatch_state_are_independent(tmp_path, mode, state):
    path = tmp_path / "automation.toml"
    path.write_text(f'status = "{state}"\npause_reason = "Review current blockers"\n')
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=3), {
        "recovery": {"effective_mode": mode},
        "efficiency": {"dashboard_dispatcher_status_file": str(path)}})
    result = collect()
    assert result["mode"] == mode
    assert result["paused"] == {"ACTIVE": False, "PAUSED": True}.get(state)
    assert result.get("pause_reason") == ("Review current blockers" if state == "PAUSED" else None)
    path.write_text('status = "PAUSED"\n')
    assert collect().get("pause_reason") is None


def test_crisis_observation_uses_provider_capacity_without_claim_helper():
    collect = build_dashboard_scheduling(SimpleNamespace(concurrency=3), {
        'recovery': {'effective_mode': 'SOLO', 'crisis_epoch': 'crisis-1'},
        'efficiency': {'dashboard_claim_helper_command': ['must-not-start']}})
    result = collect()
    assert result['resource_status'] == 'not_applicable'
    assert result['reservations'] == []
    assert result['mode'] == 'SOLO'
