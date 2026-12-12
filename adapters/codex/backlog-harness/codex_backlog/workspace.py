"""Disposable Git clones keep candidate and integration writes off the source tree."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess

from .contracts import HarnessConfig, ItemRequest


@contextmanager
def exclusive_lock(path: Path, *, blocking: bool = True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def component(value: str) -> str:
    """Use opaque IDs without interpreting them as filesystem paths."""
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def git(path: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=Backlog Harness",
         "-c", "user.email=backlog-harness@localhost", "-C", str(path), *args],
        text=True, capture_output=True, check=check,
    )


class Workspaces:
    def __init__(self, config: HarnessConfig):
        self.config = config

    def root(self, run_id: str) -> Path:
        return self.config.state_dir / "runs" / component(run_id)

    def clone(self, source: Path, path: Path, sha: str) -> Path:
        if path.exists():
            raise ValueError(f"Refusing to reuse an unreceipted workspace: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--no-hardlinks", "--no-checkout", "--", str(source), str(path)],
                       check=True, capture_output=True, text=True)
        git(path, "checkout", "--detach", sha)
        if (path / ".git/objects/info/alternates").exists():
            raise ValueError("Clone has shared Git object storage")
        return path

    def prepare(self, run_id: str, item_id: str, base: str) -> dict:
        path = self.clone(self.config.source_repo, self.root(run_id) / "items" / component(item_id), base)
        return {"workspace": str(path), "base_sha": base}

    def validate(self, path: Path, base: str, allowed: list[str] | tuple[str, ...]) -> list[str]:
        for name in allowed:
            part = PurePosixPath(name)
            if not name or part.is_absolute() or any(p in ("..", ".git") for p in part.parts) or str(part) != name:
                raise ValueError(f"Invalid allowed path: {name}")
            current = path
            for piece in part.parts:
                current /= piece
                if current.is_symlink():
                    raise ValueError(f"Symlink is outside the writable file contract: {name}")
        changed = set(git(path, "diff", "--name-only", "-z", base).stdout.rstrip("\0").split("\0"))
        changed.update(git(path, "ls-files", "--others", "--exclude-standard", "-z").stdout.rstrip("\0").split("\0"))
        changed.discard("")
        if changed - set(allowed):
            raise ValueError(f"Changes outside allowed paths: {sorted(changed - set(allowed))}")
        git(path, "diff", "--check", base)
        return sorted(changed)

    def snapshot(self, path: Path, base: str, item: ItemRequest) -> dict:
        changed = self.validate(path, base, item.allowed_paths)
        if not changed:
            raise ValueError("Coder produced no candidate changes")
        # Each corrected candidate is one immutable commit against the original base.
        git(path, "reset", "--soft", base)
        git(path, "add", "--", *changed)
        git(path, "commit", "-m", f"Candidate for {item.item_id}")
        sha = git(path, "rev-parse", "HEAD").stdout.strip()
        return {"candidate_sha": sha}

    def assert_frozen(self, path: Path, sha: str):
        if git(path, "rev-parse", "HEAD").stdout.strip() != sha or git(path, "status", "--porcelain").stdout:
            raise ValueError("Candidate workspace changed after snapshot")

    def test(self, path: Path, argv: tuple[str, ...] | list[str]) -> dict:
        from .codex import child_environment

        if not argv:
            raise ValueError("A test command is required")
        command = [str(self.config.python_executable) if arg == "{python}" else arg for arg in argv]
        with self.config.codex_binary.open("rb") as executable:
            digest = hashlib.file_digest(executable, "sha256").hexdigest()
        if digest != self.config.codex_sha256:
            raise ValueError("Codex executable digest does not match configuration")
        runtime_root = str(self.config.python_executable.resolve().parent.parent)
        filesystem = '{":minimal"="read",":workspace_roots"="write",' + json.dumps(runtime_root) + '="read"}'
        sandbox = [str(self.config.codex_binary), "sandbox", "-P", "backlog-tests", "-C", str(path),
                   "-c", f"permissions.backlog-tests.filesystem={filesystem}",
                   "-c", "permissions.backlog-tests.network.enabled=false", "--", *command]
        result = subprocess.run(sandbox, cwd=path, env={**child_environment(), "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True,
                                timeout=self.config.timeout_seconds)
        return {"argv": command, "returncode": result.returncode,
                "stdout": result.stdout[-12000:], "stderr": result.stderr[-12000:]}

    def review_clone(self, run_id: str, item_id: str, attempt: int, source: Path, sha: str) -> dict:
        path = self.clone(source, self.root(run_id) / "reviews" / component(item_id) / str(attempt), sha)
        return {"review_workspace": str(path)}

    def integrate(self, run_id: str, workspace: Path, candidate: str, base: str, item: ItemRequest) -> dict:
        if self.config.mode != "fixture":
            raise ValueError("Live primary integration requires a configured delivery owner; fixture only")
        root = self.root(run_id)
        with exclusive_lock(root / "integration.lock"):
            path = root / "integration"
            history_path = root / "integration.json"
            if not path.exists():
                self.clone(self.config.source_repo, path, base)
            history = json.loads(history_path.read_text()) if history_path.exists() else []
            before = git(path, "rev-parse", "HEAD").stdout.strip()
            self.assert_frozen(path, before)
            git(path, "fetch", "--no-tags", str(workspace), candidate)
            result = git(path, "cherry-pick", candidate, check=False)
            if result.returncode:
                git(path, "cherry-pick", "--abort", check=False)
                git(path, "reset", "--hard", before)
                return {"verdict": "blocked", "reason": "integration conflict", "details": result.stderr}
            tests = []
            try:
                for record in [*history, {"item_id": item.item_id, "test_argv": list(item.test_argv)}]:
                    receipt = self.test(path, record["test_argv"])
                    tests.append({"item_id": record["item_id"], **receipt})
                    if receipt["returncode"]:
                        raise ValueError("Combined integration tests failed")
                integrated = git(path, "rev-parse", "HEAD").stdout.strip()
                self.assert_frozen(path, integrated)
            except subprocess.TimeoutExpired:
                # A timed-out test may still have descendants; freeze for reconciliation.
                raise
            except Exception as error:
                git(path, "reset", "--hard", before)
                git(path, "clean", "-fd")
                return {"verdict": "blocked", "reason": str(error), "tests": tests}
            history.append({"item_id": item.item_id, "candidate_sha": candidate,
                            "integration_sha": integrated, "test_argv": list(item.test_argv)})
            temporary = history_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(history, indent=2) + "\n")
            temporary.replace(history_path)
            return {"verdict": "complete", "candidate_sha": candidate,
                    "integration_sha": integrated, "integration_workspace": str(path), "tests": tests}
