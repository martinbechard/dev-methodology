"""Dashboard routes use one provider, including opaque remote record locators."""
import http.client
import json
from pathlib import Path
import subprocess
import sys
import threading
from urllib.parse import urlencode

import pytest

from codex_backlog import work_item_provider
from codex_backlog.dashboard import create_dashboard_server, dashboard_snapshot
from codex_backlog.decisions import DecisionBridge
from codex_backlog.live_monitor import LiveMonitor


class RemoteProvider:
    kind = "fake-remote"
    capabilities = frozenset({"inventory", "history", "source_evidence", "artifacts",
                              "decisions", "worker_questions", "ready_count"})

    def __init__(self, project):
        self.project = project
        self.calls = []
        self.item = {"item_id": "issue-42", "title": "Remote question", "revision": "etag-7",
                     "locator": "https://issues.example.test/42", "stored_state": "User Action Required",
                     "effective_state": "User Action Required", "eligible": False, "active": True,
                     "user_action": {"question": "Proceed?"}, "dependencies": [],
                     "activity_updates": [], "execution_events": [], "recovery_events": []}

    def inventory(self):
        self.calls.append("inventory")
        return {"items": [self.item], "errors": [], "archive_debt": [], "eligible": []}

    def ready_count(self, request):
        self.calls.append("ready_count")
        return 0

    def history(self, issues):
        self.calls.append("history")
        return {"provider": [], "executions": [], "head": None, "limit": 10,
                "truncated": False, "complete": True, "atomic": True,
                "anchor": {"items": [], "complete": True}}

    def source_evidence(self, item, items, observed_at):
        self.calls.append("source_evidence")
        return {"provider_revision": item["revision"], "events": [], "sections": [],
                "links": [{"reference": "remote-artifact:7", "artifact": "Remote build"}], "gaps": []}

    def artifact_detail(self, snapshot, reference, item_id, public):
        self.calls.append("artifact_detail")
        if reference == "remote-artifact:7" and item_id == "issue-42":
            return {"reference": reference, "kind": "artifact", "content": {"artifact": "Remote build"}}

    def decision_target(self, item):
        self.calls.append("decision_target")
        return {"project": str(self.project), "workspace": str(self.project), "item_id": item["item_id"],
                "observed": {"locator": item["locator"], "revision": item["revision"],
                             "question": "Proceed?", "candidate": None}}

    def issue_sources(self, item):
        return {item["locator"]}

    def worker_question(self, assignment, item):
        self.calls.append("worker_question")
        return {"question": "Remote worker question?"}


def forbid_file_provider(monkeypatch):
    from codex_backlog import provider, file_provider_history, file_provider_evidence

    def forbidden(*args, **kwargs):
        pytest.fail("Non-file provider reached file-provider acquisition")

    monkeypatch.setattr(provider, "inventory", forbidden)
    monkeypatch.setattr(file_provider_history, "_history", forbidden)
    monkeypatch.setattr(file_provider_evidence, "project_source", forbidden)
    monkeypatch.setattr(file_provider_evidence, "artifact_detail", forbidden)
    original_run = subprocess.run

    def guarded_run(command, *args, **kwargs):
        assert Path(command[0]).name != "git", "Non-file provider invoked Git"
        return original_run(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", guarded_run)
    original_open = Path.open

    def guarded_open(path, *args, **kwargs):
        assert "backlog" not in path.parts, "Non-file provider read backlog Markdown"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)


def test_non_file_provider_routes_snapshot_artifact_decisions_and_worker_question(tmp_path, monkeypatch):
    remote = RemoteProvider(tmp_path)
    selections = []

    def factory(repository, settings=None):
        selections.append(settings)
        assert settings == {"type": "fake-remote"}
        return remote

    monkeypatch.setattr(work_item_provider, "configured_provider", factory)
    forbid_file_provider(monkeypatch)
    server = create_dashboard_server(tmp_path, [], tmp_path / "analytics", port=0,
                                     decision_command=["unused-command"],
                                     provider_settings={"type": "fake-remote"})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        client.request("GET", "/api/snapshot")
        response = client.getresponse()
        assert response.status == 200
        snapshot = json.loads(response.read())
        assert snapshot["items"][0]["revision"] == "etag-7"
        assert snapshot["decisions"]["bindings"]["issue-42"]["revision"] == "etag-7"
        client.request("GET", "/api/evidence?" + urlencode({"ref": "remote-artifact:7", "item_id": "issue-42"}))
        response = client.getresponse()
        assert response.status == 200
        assert json.loads(response.read())["content"]["artifact"] == "Remote build"
        assert selections == [{"type": "fake-remote"}]
        bridge = DecisionBridge(tmp_path, ["unused"], work_item_provider=remote)
        bridge.observe([remote.item])
        assert next(iter(bridge.targets.values()))["observed"]["locator"] == remote.item["locator"]
        invocation = "a" * 32
        folder = tmp_path / ".agent-ops/run"
        (folder / invocation).mkdir(parents=True)
        (folder / invocation / "request.json").write_text(json.dumps({"item": {"id": "issue-42", "locator": remote.item["locator"]}}))
        monitor = LiveMonitor(tmp_path, work_item_provider=remote)
        assert monitor._worker_question(folder, invocation, "issue-42")["question"] == "Remote worker question?"
        assert {"inventory", "history", "source_evidence", "artifact_detail", "decision_target", "worker_question"} <= set(remote.calls)
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def test_unsupported_capabilities_are_explicit_without_file_fallback(tmp_path, monkeypatch):
    remote = RemoteProvider(tmp_path)
    remote.capabilities = frozenset({"inventory"})
    forbid_file_provider(monkeypatch)
    bridge = DecisionBridge(tmp_path, ["unused"], work_item_provider=remote)
    snapshot = dashboard_snapshot(tmp_path, [], tmp_path / "analytics", decisions=bridge, work_item_provider=remote)
    assert snapshot["decisions"]["enabled"] is False
    assert snapshot["items"][0]["source_evidence"]["coverage_gaps"]
    assert any(issue["code"] == "provider_history_unsupported" for issue in snapshot["coverage"]["issues"])
    assert remote.calls == ["inventory"]


@pytest.mark.parametrize("settings", [{"type": "github"}, {}, {"type": "file", "typo": True}, {"type": "file", "layout": "status-folders"}])
def test_unsupported_configuration_fails_at_server_creation(tmp_path, settings):
    with pytest.raises(ValueError):
        create_dashboard_server(tmp_path, [], tmp_path / "analytics", port=0, provider_settings=settings)


def test_dashboard_cli_selects_provider_without_loading_legacy_file_activation(tmp_path, monkeypatch):
    from codex_backlog import cli, dashboard
    remote = RemoteProvider(tmp_path)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"harness": {"source_repo": str(tmp_path),
        "state_dir": str(tmp_path / "runtime"), "codex_binary": "unused",
        "codex_sha256": "unused", "python_executable": sys.executable, "mode": "live"},
        "efficiency": {"work_item_provider": {"type": "fake-remote"}}}))
    selected = []

    def factory(repository, settings):
        assert settings == {"type": "fake-remote"}
        selected.append(settings)
        return remote

    def serve(repository, states, analytics, **options):
        assert options["work_item_provider"] is remote
        # Fallback scheduling reads runtime metadata, not a file inventory.
        options["scheduling"]()

    monkeypatch.setattr(work_item_provider, "configured_provider", factory)
    monkeypatch.setattr(dashboard, "serve_dashboard", serve)
    monkeypatch.setattr(sys, "argv", ["codex-backlog", "dashboard", "--config", str(path)])
    forbid_file_provider(monkeypatch)
    assert cli.main() == 0
    assert selected == [{"type": "fake-remote"}]
