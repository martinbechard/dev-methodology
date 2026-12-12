import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import jsonschema

from codex_backlog import launcher
from codex_backlog.codex import CodexWorker, catalog_paths, child_environment, parse_result
from codex_backlog.contracts import HarnessConfig, RoleRequest
from codex_backlog.effects import EffectLedger, UncertainEffect

SCHEMA = {"type": "object", "properties": {"status": {"enum": ["COMPLETE"]}},
          "required": ["status"], "additionalProperties": False}


def test_environment_is_allowlisted(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    monkeypatch.setenv("CODEX_HOME", "/synthetic")
    monkeypatch.setenv("CODEX_THREAD_ID", "synthetic")
    assert not set(child_environment()) & {"OPENAI_API_KEY", "CODEX_HOME", "CODEX_THREAD_ID"}


def test_catalog_uses_full_skill_paths():
    diagnostic = json.dumps([{"text": '- `r0` = `/fake/skills`\n### Available skills\n- foo (file: r0/foo/SKILL.md)'}])
    assert catalog_paths(diagnostic) == ["/fake/skills/foo/SKILL.md"]
    with pytest.raises(ValueError):
        catalog_paths(json.dumps({"text": "(file: missing/foo/SKILL.md)"}))


def test_parser_requires_completion_and_valid_result(tmp_path):
    path = tmp_path / "events"
    events = [{"type": "thread.started", "thread_id": "session"},
              {"type": "item.completed", "item": {"type": "agent_message", "text": '{"status":"COMPLETE"}'}},
              {"type": "turn.completed"}]
    path.write_text("\n".join(json.dumps(event) for event in events))
    assert parse_result(path, SCHEMA) == ("session", {"status": "COMPLETE"})
    path.write_text("\n".join(json.dumps(event) for event in events[:-1]))
    with pytest.raises(ValueError):
        parse_result(path, SCHEMA)
    events[1]["item"]["text"] = '{"status":"INVALID"}'
    path.write_text("\n".join(json.dumps(event) for event in events))
    with pytest.raises(jsonschema.ValidationError):
        parse_result(path, SCHEMA)
    events[1]["item"]["text"] = "not json"
    path.write_text("\n".join(json.dumps(event) for event in events))
    with pytest.raises(ValueError):
        parse_result(path, SCHEMA)


def test_supervisor_eof_without_go_never_starts_child(tmp_path):
    control_r, control_w = os.pipe()
    identity_r, identity_w = os.pipe()
    marker = tmp_path / "started"
    process = subprocess.Popen([sys.executable, "-I", launcher.__file__, str(control_r), str(identity_w),
                                sys.executable, "-c", f"open({str(marker)!r},'w').close()"],
                               pass_fds=(control_r, identity_w), start_new_session=True)
    os.close(control_r)
    os.close(identity_w)
    identity = json.loads(os.read(identity_r, 4096))
    assert identity["pid"] == process.pid and identity["nonce"]
    assert not marker.exists()
    os.close(control_w)
    os.close(identity_r)
    assert process.wait(timeout=3) == 125
    assert not marker.exists()


def test_acknowledge_failure_does_not_send_go(tmp_path, monkeypatch):
    binary = tmp_path / "fake-codex"
    marker = tmp_path / "started"
    binary.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
    binary.chmod(0o755)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = HarnessConfig(tmp_path, tmp_path / "state", binary,
                           hashlib.sha256(binary.read_bytes()).hexdigest(), Path(sys.executable))
    ledger = EffectLedger(config.state_dir / "effects.db")
    worker = CodexWorker(config, ledger)
    monkeypatch.setattr(worker, "_run_check", lambda *args: "Logged in using ChatGPT")
    monkeypatch.setattr(worker, "_skill_overrides", lambda *args: [])
    def fail(*args):
        raise OSError("synthetic durable acknowledgement failure")
    monkeypatch.setattr(ledger, "acknowledge", fail)
    with pytest.raises(UncertainEffect):
        worker.execute(RoleRequest("one", "code", workspace, "task", "model", "low", SCHEMA))
    assert not marker.exists()
    assert ledger.lookup("one") is None
    with pytest.raises(UncertainEffect):
        ledger.check_halt()


@pytest.mark.parametrize("role,access", [("code", "write"), ("context_reader", "read")])
def test_simulated_cli_receipt_is_exactly_replayed(tmp_path, monkeypatch, role, access):
    binary = tmp_path / "fake-codex"
    marker = tmp_path / "starts"
    arguments = tmp_path / "arguments.json"
    events = [
        {"type": "thread.started", "thread_id": "simulated-session"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": '{"status":"COMPLETE"}'}},
        {"type": "turn.completed"},
    ]
    binary.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nimport sys\nsys.stdin.read()\n"
                      f"with open({str(marker)!r}, 'a') as marker: marker.write('start\\n')\n"
                      f"import json; Path({str(arguments)!r}).write_text(json.dumps(sys.argv))\n"
                      f"print({chr(10).join(json.dumps(event) for event in events)!r})\n")
    binary.chmod(0o755)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = HarnessConfig(tmp_path, tmp_path / "state", binary,
                           hashlib.sha256(binary.read_bytes()).hexdigest(), Path(sys.executable))
    ledger = EffectLedger(config.state_dir / "effects.db")
    worker = CodexWorker(config, ledger)
    monkeypatch.setattr(worker, "_run_check", lambda *args: "Logged in using ChatGPT")
    monkeypatch.setattr(worker, "_skill_overrides", lambda *args: [])
    request = RoleRequest("one", role, workspace, "explicit selected task", "model", "low", SCHEMA)
    receipt = worker.execute(request)
    assert receipt["result"] == {"status": "COMPLETE"}
    assert receipt["session_id"] == "simulated-session"
    assert worker.execute(request) == receipt
    assert len(marker.read_text().splitlines()) == 1
    assert receipt["identity"]["nonce"]
    assert any(f'":workspace_roots"="{access}"' in arg for arg in json.loads(arguments.read_text()))
    EffectLedger(ledger.path).check_halt()


def test_authority_loss_after_acknowledgement_never_sends_go(tmp_path, monkeypatch):
    binary = tmp_path / "fake-codex"
    marker = tmp_path / "started"
    binary.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
    binary.chmod(0o755)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = HarnessConfig(tmp_path, tmp_path / "state", binary,
                           hashlib.sha256(binary.read_bytes()).hexdigest(), Path(sys.executable))
    ledger = EffectLedger(config.state_dir / "effects.db")
    worker = CodexWorker(config, ledger)
    monkeypatch.setattr(worker, "_run_check", lambda *args: "Logged in using ChatGPT")
    monkeypatch.setattr(worker, "_skill_overrides", lambda *args: [])
    def reject():
        with ledger._db() as db:
            assert db.execute("SELECT identity FROM effects WHERE op_id='one'").fetchone()[0]
        raise ValueError("Authoritative ownership changed after supervisor acknowledgement")
    with pytest.raises(UncertainEffect):
        worker.execute(RoleRequest("one", "code", workspace, "task", "model", "low", SCHEMA), before_go=reject)
    assert not marker.exists()
    with pytest.raises(UncertainEffect):
        ledger.check_halt()
