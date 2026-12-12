"""Secondary human endpoints acknowledge while a context agent remains busy."""
import http.client
import json
import sys
import threading
import time

import pytest
from codex_backlog.dashboard import create_dashboard_server
from codex_backlog.notifications import NotificationStore
from test_decision_context import TEXT, Worker, setup  # noqa: F401
from test_scheduling_control import live
from test_scheduling_control import request as scheduling_request


@pytest.mark.parametrize('endpoint', ['context', 'scheduling', 'chat-history', 'notifications'])
def test_human_endpoint_does_not_wait_for_busy_agent(setup, tmp_path, monkeypatch, endpoint):  # noqa: F811 - imported pytest fixture
    repo, path, provider, _, _, config = setup
    entered, release = threading.Event(), threading.Event()

    class BusyWorker(Worker):
        def execute(self, request):
            entered.set()
            assert release.wait(15), 'Test did not release the context worker'
            return super().execute(request)

    state = tmp_path / 'controller'
    (state / 'control').mkdir(parents=True)
    monkeypatch.setattr('codex_backlog.live_monitor.LiveMonitor.snapshot',
                        lambda self: live(heartbeat=time.time()))
    server = create_dashboard_server(
        repo, [], tmp_path / 'analytics', port=0,
        decision_command=[sys.executable, '-c', 'raise Exception("must not decide")'],
        context_config=config, context_worker_factory=BusyWorker,
        scheduling_control_state_dir=state, work_item_provider=provider)
    NotificationStore(tmp_path / 'analytics').report('test.busy', 'Background work busy', 'Review progress')
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def send(route, body=None, token=None):
        client = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        try:
            headers = {'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json'}
            if token:
                headers.update(token)
            client.request('GET' if body is None else 'POST', route,
                           None if body is None else json.dumps(body), headers)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    try:
        status, snapshot = send('/api/snapshot')
        assert status == 200
        control = snapshot['decisions']
        started = time.monotonic()
        status, pending = send('/api/decision-context', {
            'binding': control['bindings']['pricing']['token'], 'request': ''},
            {'X-Decision-Token': control['csrf']})
        assert status == 202 and time.monotonic() - started < 2
        assert entered.wait(2) and not release.is_set()
        assert send('/api/decision-context/' + pending['job'])[1]['status'] == 'submitted'
        started = time.monotonic()
        if endpoint == 'scheduling':
            status, result = send('/api/harness/scheduling', scheduling_request(),
                                 {'X-Scheduling-Token': snapshot['scheduling_control']['csrf']})
            assert status == 202 and result['request'] == scheduling_request()
            assert json.loads((state / 'control/request.json').read_text()) == scheduling_request()
        elif endpoint == 'chat-history':
            assert send('/api/harness/chat-history', True)[0] == 200
            assert json.loads((repo / '.agent-ops/backlog-chat-history.json').read_text()) is True
        elif endpoint == 'notifications':
            status, feed = send('/api/notifications')
            assert status == 200
            notice = next(item for item in feed['items'] if item['source'] == 'test.busy')
            status, result = send('/api/notifications/read', {'ids': [notice['id']]},
                                 {'X-Notification-Token': feed['csrf']})
            assert status == 200 and result['unread_count'] == feed['unread_count'] - 1
        assert time.monotonic() - started < 2
        assert not release.is_set()
        assert send('/api/decision-context/' + pending['job'])[1]['status'] == 'submitted'
        assert path.read_text() == TEXT
        release.set()
        deadline = time.monotonic() + 4
        while send('/api/decision-context/' + pending['job'])[1]['status'] == 'submitted':
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert send('/api/decision-context/' + pending['job'])[1]['status'] == 'complete'
    finally:
        release.set()
        server.shutdown()
        thread.join(3)
        server.server_close()
