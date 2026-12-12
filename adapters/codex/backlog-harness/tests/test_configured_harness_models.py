"""Exercise the standalone preflight against isolated Codex app-servers."""

# AI attribution: Generated with AI assistance.

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

COMMAND = Path(__file__).resolve().parents[1] / "check-configured-harness-models.py"
ROLES = ("access", "development", "merge")
CATALOG_SERVER = """\
import json
import os
from pathlib import Path
import sys

assert sys.argv[1:] == ["app-server", "--listen", "stdio://"]
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    with Path(__file__).with_name(Path(__file__).name + ".log").open("a") as log:
        log.write(method + "\\n")
    if method == "initialized":
        continue
    if method == "initialize":
        result = {"userAgent": "fake-codex/0.177.3"}
    elif method == "model/list":
        if FAIL:
            print(os.environ["PREFLIGHT_TEST_SECRET"], file=sys.stderr, flush=True)
            result = {"id": request["id"], "error": {
                "code": -32000, "message": os.environ["PREFLIGHT_TEST_SECRET"]
            }}
            print(json.dumps(result), flush=True)
            continue
        cursor = request["params"].get("cursor")
        assert request["params"]["includeHidden"] is False
        if cursor is None and len(IDS) > 1:
            ids, next_cursor = IDS[:1], "next"
        else:
            assert cursor == "next" or len(IDS) <= 1
            ids, next_cursor = (IDS[1:] if cursor else IDS), None
        result = {"data": [{
            "id": model_id, "model": model_id + "-alias", "displayName": model_id,
            "description": "", "hidden": False, "isDefault": False,
            "defaultReasoningEffort": "medium", "supportedReasoningEfforts": [],
        } for model_id in ids], "nextCursor": next_cursor}
    else:
        raise AssertionError("Unexpected app-server call")
    print(json.dumps({"id": request["id"], "result": result}), flush=True)
"""


def server(directory, name, ids=(), fail=False):
    binary = directory / name
    binary.write_text(
        f"#!{sys.executable}\nIDS = {list(ids)!r}\nFAIL = {fail!r}\n" + CATALOG_SERVER,
        encoding="utf-8",
    )
    binary.chmod(0o755)
    return binary


def trace(binary):
    return binary.with_name(binary.name + ".log").read_text().splitlines()


@pytest.fixture
def project(tmp_path):
    harness = tmp_path / "backlog_harness"
    harness.mkdir()
    (harness / "__init__.py").touch()
    (harness / "codex.py").write_text(
        "from pathlib import Path\nPath('worker-launched').touch()\n"
    )
    return tmp_path


def role(project, model, binary=None):
    command = [
        "/usr/bin/env", f"PYTHONPATH={project}", "PREFLIGHT_TEST_SECRET=never-print-me",
        sys.executable, "-m", "backlog_harness.codex", f"--model={model}",
        "--effort", "medium", "--auto-compact-token-limit", "100000",
    ]
    if binary is not None:
        command.extend(["--codex-bin", str(binary)])
    return command


def run(project, config):
    config_path = project / "harness config.json"
    original = json.dumps(config)
    config_path.write_text(original, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(COMMAND), str(config_path)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert config_path.read_text() == original
    assert not (project / "state").exists()
    assert not (project / "worker-launched").exists()
    assert "never-print-me" not in result.stdout + result.stderr
    return result


@pytest.fixture
def sdk():
    if importlib.util.find_spec("openai_codex") is None:
        pytest.skip("Run the app-server cases with the harness SDK Python")


def test_queries_selected_executables_once_and_follows_catalog_pages(project, sdk):
    bundled = server(project, "bundled codex", ["model-a", "model-b"])
    desktop = server(project, "desktop codex", ["model-c"])
    (project / "codex_cli_bin.py").write_text(
        f"from pathlib import Path\ndef bundled_codex_path():\n    return Path({str(bundled)!r})\n"
    )
    result = run(project, {
        "project": ".",
        "state": "state",
        "access": role(project, "model-a"),
        "development": role(project, "model-b"),
        "merge": role(project, "model-c", desktop),
    })
    assert result.returncode == 0, result.stdout + result.stderr
    for name, model in zip(ROLES, ("model-a", "model-b", "model-c"), strict=True):
        assert f"{name}: VERIFIED — {model}" in result.stdout
    assert trace(bundled) == ["initialize", "initialized", "model/list", "model/list"]
    assert trace(desktop) == ["initialize", "initialized", "model/list"]


def test_rejects_partial_alias_and_exact_model_from_other_runtime(project, sdk):
    sdk_binary = server(project, "sdk-codex", ["model-long"])
    desktop = server(project, "desktop-codex", ["model", "model-long-alias"])
    result = run(project, {
        "project": ".",
        "state": "state",
        "access": role(project, "model", desktop),
        "development": role(project, "model", sdk_binary),
        "merge": role(project, "model-long-alias", sdk_binary),
    })
    assert result.returncode == 1
    assert "access: VERIFIED — model" in result.stdout
    assert "development: MODEL MISSING — model" in result.stdout
    assert "merge: MODEL MISSING — model-long-alias" in result.stdout
    assert trace(sdk_binary) == ["initialize", "initialized", "model/list"]
    assert trace(desktop) == ["initialize", "initialized", "model/list", "model/list"]


def test_failed_catalog_is_distinct_from_missing_model(project, sdk):
    binary = server(project, "broken-codex", fail=True)
    result = run(project, {
        "project": ".", "state": "state",
        **{name: role(project, "model", binary) for name in ROLES},
    })
    assert result.returncode == 1
    assert result.stdout.count("CHECK FAILED") == 3
    assert "MODEL MISSING" not in result.stdout
    assert trace(binary) == ["initialize", "initialized", "model/list"]


def test_invalid_roles_and_missing_runtime_are_reported_without_execution(project):
    missing = project / "missing-codex"
    result = run(project, {
        "project": ".",
        "state": "state",
        "access": role(project, "model", missing) + ["--unknown=never-print-me"],
        "development": [sys.executable, "-m", "custom_worker", "--model", "model"],
        "merge": role(project, "model", missing),
    })
    assert result.returncode == 1
    assert "access: INVALID ROLE" in result.stdout
    assert "development: INVALID ROLE" in result.stdout
    assert "merge: CHECK FAILED" in result.stdout


def test_missing_explicit_model_and_invalid_config(project):
    result = run(project, {
        "project": ".", "state": "state",
        **{name: [sys.executable, "-m", "backlog_harness.codex"] for name in ROLES},
    })
    assert result.returncode == 1
    assert result.stdout.count("INVALID ROLE") == 3
    result = run(project, [])
    assert result.returncode == 2
    assert "must be a JSON object" in result.stderr
    result = run(project, {"project": "."})
    assert result.returncode == 2
    assert "set state to a harness directory path" in result.stderr


def test_rejects_worktree_relative_runtime_selectors(project):
    binary = project / "missing-codex"
    result = run(project, {
        "project": ".", "state": "state",
        "access": ["env", "PATH=bin:/usr/bin", "python", "-m", "backlog_harness.codex",
                   "--model", "model"],
        "development": ["env", "PYTHONPATH=packages", sys.executable, "-m",
                        "backlog_harness.codex", "--model", "model"],
        "merge": role(project, "model", binary),
    })
    assert result.returncode == 1
    assert "access: INVALID ROLE — use an absolute Python path" in result.stdout
    assert "development: INVALID ROLE — use absolute PYTHONPATH entries" in result.stdout


def test_shared_executable_with_conflicting_environments_cannot_verify(project):
    binary = server(project, "codex", ["model"])
    different = role(project, "model", binary)
    different.insert(1, f"CODEX_HOME={project / 'other-home'}")
    result = run(project, {
        "project": ".", "state": "state",
        "access": role(project, "model", binary),
        "development": different,
        "merge": role(project, "model", binary),
    })
    assert result.returncode == 1
    assert result.stdout.count("align environment settings") == 3
    assert not binary.with_name(binary.name + ".log").exists()
