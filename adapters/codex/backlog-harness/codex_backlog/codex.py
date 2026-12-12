"""Bounded official Codex CLI execution using the existing ChatGPT login."""
import hashlib
import json
import os
import re
import selectors
import subprocess
import time
import uuid
from pathlib import Path

import jsonschema

from .contracts import HarnessConfig, RoleRequest
from .effects import EffectLedger, UncertainEffect, canonical

ENV_KEYS = ("HOME", "PATH", "TMPDIR", "LANG", "USER", "LOGNAME")
DISABLED_FEATURES = (
    "apps", "goals", "hooks", "multi_agent", "remote_plugin", "skill_search",
    "skill_mcp_dependency_install", "memories", "plugins", "browser_use",
    "computer_use", "image_generation",
)


def child_environment() -> dict[str, str]:
    return {key: os.environ[key] for key in ENV_KEYS if key in os.environ}


def overrides() -> list[str]:
    values = ["project_doc_max_bytes=0", 'web_search="disabled"',
              "features.skip_host_skill_discovery=true", "mcp_servers={}",
              # Worker-owned delegation bypasses campaign capacity and usage receipts.
              # The agents switch controls V1; an enabled V2 backend takes precedence.
              "agents.enabled=false", "features.multi_agent_v2=false"]
    values.extend(f"features.{name}=false" for name in DISABLED_FEATURES)
    return [part for value in values for part in ("-c", value)]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)
    elif isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)


def catalog_paths(diagnostic: str) -> list[str]:
    """Resolve only the explicit catalog; never inspect authentication files."""
    text = "\n".join(_strings(json.loads(diagnostic)))
    roots = dict(re.findall(r'- `(?P<alias>r\d+)` = `(?P<root>[^`]+)`', text))
    entries = re.findall(r'\(file: ([^\n)]+)\)', text)
    paths = []
    for entry in entries:
        alias, _, relative = entry.partition("/")
        path = Path(roots[alias]) / relative if alias in roots else Path(entry)
        if not path.is_absolute() or path.name != "SKILL.md":
            raise ValueError(f"Unrecognized skill catalog entry: {entry}")
        paths.append(str(path))
    if "### Available skills" in text and not entries:
        # An empty section is valid; a changed catalog grammar must fail closed.
        section = text.split("### Available skills", 1)[1].split("</skills_instructions>", 1)[0]
        if re.search(r"^\s*-\s+", section, re.MULTILINE):
            raise ValueError("Unrecognized skill catalog format")
    return sorted(set(paths))


def parse_result(events_path: Path, schema: dict) -> tuple[str, dict]:
    session_id = None
    completed = False
    messages = []
    for line in events_path.read_text().splitlines():
        event = json.loads(line)
        kind = event.get("type")
        if kind == "thread.started":
            candidate = event.get("thread_id")
            if not isinstance(candidate, str) or not candidate or (session_id and candidate != session_id):
                raise ValueError("Missing or conflicting CLI session identity")
            session_id = candidate
        elif kind in ("error", "turn.failed"):
            raise ValueError("CLI reported execution failure")
        elif kind == "turn.completed":
            completed = True
        elif kind == "item.completed" and event.get("item", {}).get("type") == "agent_message":
            messages.append(event["item"]["text"])
    if not session_id or not completed or not messages:
        raise ValueError("CLI output has no complete identified result")
    result = json.loads(messages[-1])
    jsonschema.validate(result, schema)
    if not isinstance(result, dict):
        raise ValueError("Worker result must be an object")
    return session_id, result


class CodexWorker:
    def __init__(self, config: HarnessConfig, ledger: EffectLedger):
        self.config = config
        self.ledger = ledger

    def _check_binary(self) -> None:
        with self.config.codex_binary.open("rb") as binary:
            digest = hashlib.file_digest(binary, "sha256").hexdigest()
        if digest != self.config.codex_sha256:
            raise ValueError("Codex executable digest does not match configuration")

    def _run_check(self, argv: list[str], workspace: Path) -> str:
        result = subprocess.run(argv, cwd=workspace, env=child_environment(),
                                capture_output=True, text=True, timeout=30, check=True)
        return result.stdout if result.stdout.strip() else result.stderr

    def _skill_overrides(self, workspace: Path) -> list[str]:
        command = [str(self.config.codex_binary), "debug", "prompt-input", *overrides()]
        # Diagnostic lacks exec-only ignore flags; suppress explicit full paths,
        # then verify the resulting catalog is empty with the same overrides.
        paths = catalog_paths(self._run_check(command, workspace))
        entries = ",".join('{path=' + json.dumps(path) + ',enabled=false}' for path in paths)
        suppression = ["-c", f"skills.config=[{entries}]"]
        if catalog_paths(self._run_check([*command, *suppression], workspace)):
            raise ValueError("Automatic skills remain enabled")
        return suppression

    def execute(self, request: RoleRequest, *, before_go=None) -> dict:
        config = self.config
        intent = {"kind": "codex-exec", "role": request.role,
                  "workspace": str(request.workspace.resolve()), "prompt": request.prompt,
                  "model": request.model, "effort": request.effort,
                  "schema": request.output_schema, "binary_sha256": config.codex_sha256,
                  **({"resume_session": request.resume_session} if request.resume_session else {})}
        previous = self.ledger.begin(request.op_id, intent)
        if previous is not None:
            return previous
        process = None
        control_w = None
        identity_r = None
        try:
            workspace = request.workspace.resolve()
            if config.state_dir.resolve().is_relative_to(workspace):
                raise ValueError("Worker workspace includes private harness state")
            self._check_binary()
            login = self._run_check([str(config.codex_binary), "login", "status"], request.workspace)
            if "Logged in using ChatGPT" not in login:
                raise ValueError("Existing ChatGPT login is required")
            skill_flags = self._skill_overrides(request.workspace)
            operation_dir = config.state_dir / "executions" / hashlib.sha256(request.op_id.encode()).hexdigest()
            operation_dir.mkdir(parents=True, exist_ok=True)
            schema_path = operation_dir / "schema.json"
            schema_path.write_text(canonical(request.output_schema))
            events_path, errors_path = operation_dir / "events.jsonl", operation_dir / "stderr.txt"
            access = "read" if request.role in ("review", "reviewer", "coordinator", "efficiency_analyst", "estimator", "context_reader") else "write"
            runtime_root = str(config.python_executable.resolve().parent.parent)
            filesystem = '{":minimal"="read",":workspace_roots"=' + json.dumps(access)
            filesystem += ',' + json.dumps(runtime_root) + '="read"}'
            values = [f"model_reasoning_effort={json.dumps(request.effort)}",
                      'approval_policy="never"', 'default_permissions="backlog"',
                      f"permissions.backlog.filesystem={filesystem}",
                      "permissions.backlog.network.enabled=false"]
            if request.resume_session:
                uuid.UUID(request.resume_session)
            argv = [str(config.codex_binary), "exec",
                    *(["resume"] if request.resume_session else []),
                    "--ignore-user-config", "--ignore-rules",
                    "--json", "--skip-git-repo-check",
                    *([] if request.resume_session else ["--cd", str(request.workspace)]),
                    "--model", request.model, *overrides(), *skill_flags,
                    *[part for value in values for part in ("-c", value)],
                    "--output-schema", str(schema_path),
                    *([request.resume_session] if request.resume_session else []), "-"]
            control_r, control_w = os.pipe()
            identity_r, identity_w = os.pipe()
            started = time.time()
            with events_path.open("xb") as output, errors_path.open("xb") as errors:
                try:
                    process = subprocess.Popen(
                        [str(config.python_executable), "-I", str(Path(__file__).with_name("launcher.py")),
                         str(control_r), str(identity_w), "--terminal-record", str(operation_dir / "terminal.json"), *argv],
                        cwd=request.workspace, env=child_environment(), start_new_session=True,
                        pass_fds=(control_r, identity_w), stdin=subprocess.PIPE,
                        stdout=output, stderr=errors)
                finally:
                    os.close(control_r)
                    os.close(identity_w)
                with selectors.DefaultSelector() as selector:
                    selector.register(identity_r, selectors.EVENT_READ)
                    if not selector.select(min(config.timeout_seconds, 15)):
                        raise TimeoutError("Supervisor identity handshake timed out")
                identity = json.loads(os.read(identity_r, 4096))
                if identity.get("pid") != process.pid or identity.get("pgid") != process.pid or not identity.get("nonce"):
                    raise ValueError("Supervisor identity mismatch")
                self.ledger.acknowledge(request.op_id, identity)
                # This is the only GO write, after the durable identity transaction.
                self.ledger.check_halt()
                if before_go is not None:
                    before_go()
                os.write(control_w, b"GO\n")
                os.close(control_w)
                control_w = None
                process.communicate(request.prompt.encode(), timeout=config.timeout_seconds)
                if process.returncode:
                    raise RuntimeError(f"Codex supervisor exited with {process.returncode}")
            session_id, result = parse_result(events_path, request.output_schema)
            if request.resume_session and session_id != request.resume_session:
                raise ValueError("Resumed CLI returned a different session")
            from .analytics import parse_usage
            receipt = {"op_id": request.op_id, "session_id": session_id, "result": result,
                       "started_unix": started, "finished_unix": time.time(),
                       "events_path": str(events_path), "identity": identity,
                       "usage_evidence": parse_usage(events_path)}
            self.ledger.complete(request.op_id, receipt)
            return receipt
        except BaseException as error:
            self.ledger.halt(f"Codex operation unresolved: {request.op_id}; {type(error).__name__}")
            # Closing the original control pipe prevents a pre-GO child from
            # starting. A post-GO timeout remains unresolved; never signal a PID
            # that could have been reused and never launch a replacement.
            raise UncertainEffect(f"Codex operation needs reconciliation: {request.op_id}") from error
        finally:
            if control_w is not None:
                os.close(control_w)
                if process is not None:
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
            if identity_r is not None:
                os.close(identity_r)
            if process is not None and process.poll() is not None:
                process.wait()
