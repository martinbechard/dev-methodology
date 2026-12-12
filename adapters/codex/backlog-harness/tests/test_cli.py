"""Configuration must preserve the selected interpreter's environment."""
import json
import subprocess
import sys

from codex_backlog import item_budget
from codex_backlog.cli import load_config, main


def test_loading_virtualenv_preserves_its_runtime_prefix(tmp_path, monkeypatch):
    environment = tmp_path / "worker-venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(environment)], check=True)
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"harness": {
        "source_repo": ".", "state_dir": "state", "codex_binary": "unused-codex",
        "codex_sha256": "unused", "python_executable": "worker-venv/bin/python",
        "mode": "observe",
    }}))
    config, _, _ = load_config(path)
    result = subprocess.run([str(config.python_executable), "-c", "import sys; print(sys.prefix)"],
                            check=True, capture_output=True, text=True)
    assert result.stdout.strip() == str(environment)
    assert config.python_executable.is_absolute()
    assert config.source_repo == tmp_path.resolve()


def test_item_budget_report_prints_only_receipt_and_preserves_full_file(tmp_path, monkeypatch, capsys):
    output = tmp_path / "reports" / "daily.json"
    report = {"generated_at": "2026-12-03T19:00:00Z", "items": ["x" * 1024] * 200}
    received = []

    def collect(*args, **kwargs):
        received.append((args[2], kwargs["harness_configs"]))
        return report

    monkeypatch.setattr(item_budget, "collect_report", collect)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "codex-backlog", "item-budget-report", "--repository", ".", "--analytics-dir", ".",
        "--timezone", "America/Toronto", "--output", "reports/daily.json",
    ])

    assert main() == 0
    first_receipt = capsys.readouterr().out
    assert json.loads(first_receipt) == {"output": str(output.resolve()), "changed": True}
    assert first_receipt.count("\n") == 1
    saved = output.read_bytes()
    assert json.loads(saved) == report

    report["generated_at"] = "2026-12-03T19:01:00Z"
    assert main() == 0
    second_receipt = capsys.readouterr().out
    assert json.loads(second_receipt) == {"output": str(output.resolve()), "changed": False}
    assert second_receipt.count("\n") == 1
    assert output.read_bytes() == saved
    assert received == [([], []), ([], [])]

    sys.argv.extend(["--history-dir", "reports/history"])
    assert main() == 0
    assert json.loads(capsys.readouterr().out)["changed"] is False
    archives = sorted((output.parent / "history").iterdir())
    assert len(archives) == 2
    assert archives[0].read_bytes() == saved
    assert json.loads(archives[1].read_bytes()) == report
    assert main() == 0
    assert sorted((output.parent / "history").iterdir()) == archives
    capsys.readouterr()
    sys.argv[-2:] = []

    sys.argv.extend(["--state-dir", "legacy", "--harness-config", "one.json",
                     "--harness-config", "two.yaml"])
    assert main() == 0
    legacy, explicit = received[-1]
    assert legacy == [tmp_path.resolve() / "legacy"]
    assert [path.name for path in explicit] == ["one.json", "two.yaml"]
    assert len(capsys.readouterr().out.splitlines()) == 1
