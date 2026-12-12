"""Regression coverage for scheduled verifier discovery, evidence and handoffs."""

import importlib.util
import json
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "audit-coverage.py"
SPEC = importlib.util.spec_from_file_location("audit_coverage", SCRIPT)
COMMAND = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMMAND)

LISTING = (
    " 1919 /project/.venv/bin/python -B -m codex_backlog.status_watchdog --repo /project --state /state\n"
    "25727 /project/.venv/bin/python3.11 -m backlog_harness --config /config.json\n"
)


def test_filters_full_listing_and_ignores_shell_search():
    listing = " 12 /bin/irrelevant " + "x" * 150000 + "\n"
    listing += LISTING
    listing += " 56 /bin/zsh -c 'python -m backlog_harness --config fake'\n"
    assert [row["pid"] for row in COMMAND.discover_processes(listing)] == [1919, 25727]


def test_discovery_success(monkeypatch, capsys):
    def run(args, **kwargs):
        assert args == ["ps", "-axo", "pid,command"]
        return subprocess.CompletedProcess(args, 0, LISTING, "")
    monkeypatch.setattr(COMMAND.subprocess, "run", run)
    assert COMMAND.discover() == 0
    assert "25727" in capsys.readouterr().out


def test_missing_process_is_failure(monkeypatch, capsys):
    monkeypatch.setattr(COMMAND.subprocess, "run",
                        lambda *a, **kw: subprocess.CompletedProcess(a, 0, "", ""))
    assert COMMAND.discover() == 1
    assert "missing" in capsys.readouterr().err


def test_permission_failure_is_preserved(monkeypatch, capsys):
    monkeypatch.setattr(COMMAND.subprocess, "run",
                        lambda *a, **kw: subprocess.CompletedProcess(a, 1, "", "Operation not permitted"))
    assert COMMAND.discover() == 1
    assert "Operation not permitted" in capsys.readouterr().err


def test_coverage_requires_execution_and_distinguishes_blocked_sources(monkeypatch, tmp_path, capsys):
    expected = {"items": {}, "rows": {"H1": {}}}
    path = tmp_path / "worksheet.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(COMMAND, "worksheet", lambda repository: expected)
    monkeypatch.setattr(COMMAND.sys, "argv", [str(SCRIPT), "--check", str(path)])
    path.write_text(json.dumps(expected))
    assert COMMAND.main() == 1
    assert "read the required evidence" in capsys.readouterr().err
    expected["rows"]["H1"] = {"outcome": "blocked", "evidence": "heartbeat.json: Permission denied"}
    path.write_text(json.dumps(expected))
    assert COMMAND.main() == 2
    assert "evidence-source failures: H1" in capsys.readouterr().err
    expected["rows"]["H1"] = {"outcome": "checked", "evidence": "Heartbeat age 2s; limit 30s"}
    path.write_text(json.dumps(expected))
    assert COMMAND.main() == 0


def test_blocked_without_observed_error_remains_unfinished():
    expected = {"items": {}, "rows": {"H1": {}, "W1": {"item": {}}}}
    recorded = {"items": {}, "rows": {"H1": {"outcome": "blocked", "evidence": " "}}}
    assert list(COMMAND.gaps(expected, recorded)) == ["H1", "W1/item"]


def test_complete_coverage_and_a_saved_file_do_not_complete_a_handoff(monkeypatch, tmp_path, capsys):
    expected = {"items": {}, "rows": {"H1": {}, "H2": {}}}
    recorded = {"items": {}, "rows": {
        "H1": {"outcome": "finding", "evidence": "Heartbeat age 70s; limit 30s"},
        "H2": {"outcome": "checked", "evidence": "No overlapping workers"},
    }}
    path = tmp_path / "worksheet.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(COMMAND, "worksheet", lambda repository: expected)
    monkeypatch.setattr(COMMAND.sys, "argv", [str(SCRIPT), "--check", str(path)])
    log = tmp_path / COMMAND.INCIDENT_LOG
    log.parent.mkdir(parents=True)
    log.write_text('\n'.join((
        '{"incident_id":"heartbeat","event":"found"}',
        '{"incident_id":"older","event":"unresolved"}',
    )) + '\n')
    (log.parent / "owner-handoff.json").write_text('{"action":"contact the owner"}')
    path.write_text(json.dumps(recorded))

    assert COMMAND.main() == 1
    result = capsys.readouterr()
    assert "Every current row" in result.out
    assert "H1: link the finding" in result.err
    assert "older: record the observed owner handoff" in result.err

    recorded["rows"]["H1"]["incident_id"] = "heartbeat"
    recorded["handoffs"] = {
        "heartbeat": {"outcome": "accepted", "target": "owner-chat", "evidence": "Readback of turn T1"},
        "older": {"outcome": "blocked", "target": "parent-chat", "evidence": "Authorization missing",
                  "action": "resume the original investigator", "blocker": "Chat follow-up requires approval"},
    }
    path.write_text(json.dumps(recorded))
    assert COMMAND.main() == 2
    assert "parent-chat must resume the original investigator" in capsys.readouterr().err

    with log.open("a") as f:
        f.write('{"incident_id":"older","event":"resolved"}\n')
    del recorded["handoffs"]["older"]
    path.write_text(json.dumps(recorded))
    assert COMMAND.main() == 0
    assert "recorded follow-through" in capsys.readouterr().out
