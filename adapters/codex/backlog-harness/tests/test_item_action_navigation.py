"""Real HTTP/bridge/provider navigation acceptance using isolated populated project data."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import pytest

from codex_backlog.dashboard import create_dashboard_server
from codex_backlog.work_item_provider import configured_provider
from test_delivery_acceptance import acceptance, record

REPOSITORY = Path(__file__).resolve().parents[4]


@contextmanager
def navigation_preview(root: Path):
    project = root / 'project'
    project.mkdir(parents=True)
    for source in (REPOSITORY / 'backlog').rglob('*.md'):
        relative = source.relative_to(REPOSITORY)
        if any(part in {'future-ideas', 'evidence'} for part in relative.parts):
            continue
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    shutil.copy2(REPOSITORY / 'PROJECT.yaml', project / 'PROJECT.yaml')
    (project / '.navigation-fixture').touch()
    (project / '.gitignore').write_text('.agent-ops/\n.navigation-fixture\nadmit\nrelease\narrivals.jsonl\n')
    for suffix in ('spa', 'page', 'receipt-failure', 'failure', 'response-loss'):
        delivered = record(project, f'nav-accept-{suffix}', status='Awaiting acceptance', acceptance_record=acceptance(), extra="""
## Context

A submitted delivery action could be lost when leaving the page.

## Requirements

Keep navigation usable and finish the saved action in the background.

## Acceptance Criteria

Competing controls remain unavailable until the submitted action has a recorded outcome.

## Completed Delivery

Delivered scope: Submitted item actions continue after navigation and restore their saved outcome on return.

Verification: Controlled delayed HTTP requests, file-provider readback and browser assertions cover item switching and full-page navigation.
""")
        delivered.write_text(delivered.read_text().replace(f'# nav-accept-{suffix}', '# Keep delivery acceptance working after navigation'))
        record(project, f'nav-answer-{suffix}', status='User Action Required', folder='user-action-required', extra='''
## User Action Required

### Question for User

Which navigation behavior should proceed?

### How to answer

Write the exact behavior to retain.

### Resolution

Pending
''')
    for kind in ('changes', 'followup'):
        record(project, f'nav-{kind}', status='Awaiting acceptance', acceptance_record=acceptance())
    record(project, 'nav-blocked', status='Blocked', extra='\n## Blocked Handoff\n\nReason: Controlled outage.\n')
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(project)], check=True)
    for key, value in [('user.email', 'fixture@example.invalid'), ('user.name', 'Navigation fixture')]:
        subprocess.run(['git', '-C', str(project), 'config', key, value], check=True)
    provider = configured_provider(project)
    for error in provider.inventory().get('global_errors', []):
        assert ': backlog/' in error, error
        (project / ('backlog/' + error.split(': backlog/', 1)[1])).unlink()
    assert not provider.inventory().get('global_errors')
    subprocess.run(['git', '-C', str(project), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(project), 'commit', '-qm', 'Isolated populated navigation fixture'], check=True)
    server = create_dashboard_server(project, [], root / 'analytics', port=0,
        work_item_provider=provider,
        decision_command=[sys.executable, str(Path(__file__).with_name('item_action_fixture.py')), '--decision'])
    original = server.RequestHandlerClass.do_POST

    def delayed_post(handler):
        if handler.path in {'/api/decisions', '/api/delivery-actions'}:
            with (project / 'arrivals.jsonl').open('a') as stream:
                stream.write(json.dumps({'path': handler.path}) + '\n')
            deadline = time.monotonic() + 90
            while not (project / 'admit').exists():
                if time.monotonic() > deadline:
                    raise TimeoutError('Browser did not admit controlled HTTP request')
                time.sleep(.02)
            if (project / 'reject').exists():
                handler._reply(400, b'{"error":"Controlled rejection before mutation"}')
                return
        original(handler)

    server.RequestHandlerClass.do_POST = delayed_post
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}', project
    finally:
        (project / 'admit').touch()
        (project / 'release').touch()
        server.shutdown()
        thread.join(5)
        server.server_close()


def run_browser(root: Path, output: Path | None = None):
    node = shutil.which('node')
    modules = os.environ.get('PLAYWRIGHT_NODE_PATH')
    assert node and modules, 'Node and PLAYWRIGHT_NODE_PATH are required'
    with navigation_preview(root) as (url, project):
        result = subprocess.run([node, str(Path(__file__).with_name('item_action_navigation.cjs'))],
            env={**os.environ, 'NODE_PATH': modules, 'DASHBOARD_URL': url, 'FIXTURE_PROJECT': str(project),
                 'ACTION_SCREENSHOTS': str(output) if output else ''},
            text=True, capture_output=True, timeout=240)
        assert result.returncode == 0, result.stdout + result.stderr
        print(result.stdout, end='')
        return {'preview_url': url, 'log': result.stdout, 'result': 'passed'}


def test_navigation_preserves_item_actions(tmp_path):
    if not os.environ.get('PLAYWRIGHT_NODE_PATH'):
        pytest.skip('PLAYWRIGHT_NODE_PATH required for Chromium acceptance')
    run_browser(tmp_path)
