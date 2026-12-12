"""Real Git clone and candidate/integration contract checks."""
from pathlib import Path
import sys
import hashlib
import tempfile
import unittest

from codex_backlog.contracts import HarnessConfig, ItemRequest
from codex_backlog.workspace import Workspaces, git


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source = root / "source"
        self.source.mkdir()
        git(self.source, "init")
        (self.source / ".gitignore").write_text("__pycache__/\n")
        (self.source / "a.py").write_text("VALUE = 0\n")
        (self.source / "b.py").write_text("VALUE = 0\n")
        git(self.source, "add", ".")
        git(self.source, "commit", "-m", "base")
        self.base = git(self.source, "rev-parse", "HEAD").stdout.strip()
        codex = root / "fake-codex"
        codex.write_text(f"#!{sys.executable}\n" + "import os, sys\nassert sys.argv[1:4] == ['sandbox', '-P', 'backlog-tests']\nassert 'permissions.backlog-tests.network.enabled=false' in sys.argv\nargv = sys.argv[sys.argv.index('--') + 1:]\nos.execv(argv[0], argv)\n")
        codex.chmod(0o755)
        digest = hashlib.sha256(codex.read_bytes()).hexdigest()
        self.config = HarnessConfig(self.source, root / "state", codex, digest, Path(sys.executable))
        self.work = Workspaces(self.config)
        self.item = ItemRequest("a", "Set a", ("a.py",), ("{python}", "-c", "import a; assert a.VALUE == 1"))

    def candidate(self, item=None, value=1):
        item = item or self.item
        path = Path(self.work.prepare("run", item.item_id, self.base)["workspace"])
        (path / item.allowed_paths[0]).write_text(f"VALUE = {value}\n")
        sha = self.work.snapshot(path, self.base, item)["candidate_sha"]
        return path, sha

    def test_clones_are_independent_and_source_unchanged(self):
        path, sha = self.candidate()
        self.assertNotEqual(sha, self.base)
        self.assertTrue((path / ".git").is_dir())
        self.assertFalse((path / ".git/objects/info/alternates").exists())
        self.assertEqual(git(self.source, "rev-parse", "HEAD").stdout.strip(), self.base)
        self.assertEqual((self.source / "a.py").read_text(), "VALUE = 0\n")
        self.assertEqual(self.work.test(path, self.item.test_argv)["returncode"], 0)

    def test_unexpected_files_and_symlink_rejected(self):
        path = Path(self.work.prepare("run", "a", self.base)["workspace"])
        (path / "b.py").write_text("unauthorized\n")
        with self.assertRaisesRegex(ValueError, "outside allowed"):
            self.work.snapshot(path, self.base, self.item)
        git(path, "restore", "b.py")
        (path / "a.py").unlink()
        (path / "a.py").symlink_to(self.source / "a.py")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            self.work.snapshot(path, self.base, self.item)

    def test_integration_conflict_rolls_back_disposable_clone(self):
        path, sha = self.candidate()
        first = self.work.integrate("run", path, sha, self.base, self.item)
        other = ItemRequest("other", "Set differently", ("a.py",), ("{python}", "-c", "pass"))
        path2, sha2 = self.candidate(other, 2)
        second = self.work.integrate("run", path2, sha2, self.base, other)
        self.assertEqual(first["verdict"], "complete")
        self.assertEqual(second["verdict"], "blocked")
        self.assertEqual(git(Path(first["integration_workspace"]), "rev-parse", "HEAD").stdout.strip(), first["integration_sha"])

    def test_combined_test_failure_preserves_previous_integration(self):
        path, sha = self.candidate()
        first = self.work.integrate("run", path, sha, self.base, self.item)
        other = ItemRequest("other", "Break a", ("a.py",), ("{python}", "-c", "pass"))
        # A candidate based on the integrated commit applies cleanly, but breaks a's test.
        path2 = self.work.clone(Path(first["integration_workspace"]), self.work.root("run") / "other", first["integration_sha"])
        (path2 / "a.py").write_text("VALUE = 2\n")
        sha2 = self.work.snapshot(path2, first["integration_sha"], other)["candidate_sha"]
        second = self.work.integrate("run", path2, sha2, self.base, other)
        self.assertEqual(second["verdict"], "blocked")
        self.assertIn("Combined", second["reason"])
        self.assertEqual(git(Path(first["integration_workspace"]), "rev-parse", "HEAD").stdout.strip(), first["integration_sha"])


if __name__ == "__main__":
    unittest.main()
