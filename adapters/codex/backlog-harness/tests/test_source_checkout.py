"""Provider tests and child processes must import the selected checkout."""

import subprocess
import sys
from pathlib import Path

import codex_backlog


def test_shared_interpreter_uses_candidate_in_parent_and_child(tmp_path):
    expected = Path(__file__).resolve().parents[1] / "codex_backlog/__init__.py"
    assert Path(codex_backlog.__file__).resolve() == expected
    child = subprocess.check_output(
        [sys.executable, "-c", "import codex_backlog; print(codex_backlog.__file__)"],
        cwd=tmp_path,
        text=True,
    )
    assert Path(child.strip()).resolve() == expected
