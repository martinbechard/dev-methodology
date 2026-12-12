"""Check exact Codex model IDs for the access, development and merge roles."""

# AI attribution: Generated with AI assistance.

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys

ROLES = ("access", "development", "merge")
PROBE_TIMEOUT = 20
ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*=.*", re.DOTALL)
PYTHON = re.compile(r"python(?:3(?:\.\d+)?)?")


class CheckError(ValueError):
    """A diagnostic safe to display without command arguments or child output."""


class RoleParser(argparse.ArgumentParser):
    def error(self, message):
        raise CheckError(
            "use explicit --model and supported Codex role options "
            "(--codex-bin, --effort, --auto-compact-token-limit)"
        )


@dataclass
class Role:
    model: str
    python: str
    codex_bin: str | None
    env: dict[str, str] = field(repr=False)

    @property
    def runtime(self):
        return self.codex_bin or f"SDK bundled with {self.python}"


def parse_role(command):
    if not isinstance(command, list) or not command or not all(
        isinstance(arg, str) and arg and "\0" not in arg for arg in command
    ):
        raise CheckError("set the role to a nonempty JSON argument array")
    env = os.environ.copy()
    index = 0
    if command[0] in ("env", "/usr/bin/env"):
        index = 1
        while index < len(command) and ENV_ASSIGNMENT.fullmatch(command[index]):
            key, value = command[index].split("=", 1)
            env[key] = value
            index += 1
    launcher = command[index:index + 3]
    if (
        len(launcher) != 3
        or not PYTHON.fullmatch(Path(launcher[0]).name)
        or launcher[1:] != ["-m", "backlog_harness.codex"]
    ):
        raise CheckError("use [env NAME=value ...] python -m backlog_harness.codex")
    parser = RoleParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--model", required=True)
    parser.add_argument("--codex-bin")
    parser.add_argument(
        "--effort",
        choices=("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
    )
    parser.add_argument("--auto-compact-token-limit", type=int, default=65000)
    args = parser.parse_args(command[index + 3:])
    if not args.model.strip() or args.auto_compact_token_limit <= 0:
        raise CheckError("set a nonempty --model and a positive auto-compaction limit")
    if args.codex_bin is not None and not Path(args.codex_bin).is_absolute():
        raise CheckError("use an absolute --codex-bin path so every role uses the intended runtime")

    python = launcher[0]
    if "/" in python and not Path(python).is_absolute():
        raise CheckError("use an absolute Python path or an interpreter name on PATH")
    if not Path(python).is_absolute():
        search_path = os.get_exec_path(env)
        if any(not Path(entry).is_absolute() for entry in search_path):
            raise CheckError("use an absolute Python path or absolute entries on PATH")
        python = shutil.which(python, path=os.pathsep.join(search_path))
    pythonpath = env.get("PYTHONPATH")
    if pythonpath and any(not Path(entry).is_absolute() for entry in pythonpath.split(os.pathsep)):
        raise CheckError("use absolute PYTHONPATH entries so the SDK selection is worktree independent")
    if not python or not Path(python).is_file() or not os.access(python, os.X_OK):
        raise CheckError("configured Python unavailable; check its path or PATH")
    return Role(args.model, python, args.codex_bin, env)


def sdk_probe(role, project, operation):
    # Pass only fixed probe arguments to Python. The harness module is never loaded.
    command = [
        role.python, "-B", str(Path(__file__).resolve()),
        "--_catalog-probe", operation, role.codex_bin or "",
    ]
    try:
        with subprocess.Popen(
            command, cwd=project, env=role.env, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as child:
            try:
                output, _ = child.communicate(timeout=PROBE_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate()
                raise CheckError(
                    f"catalog probe timed out after {PROBE_TIMEOUT}s; check runtime startup"
                ) from None
        if child.returncode == 3:
            raise CheckError("install a compatible openai-codex SDK in the configured Python")
        if child.returncode:
            raise CheckError("check runtime availability, SDK compatibility and Codex sign-in")
        return json.loads(output)
    except CheckError:
        raise
    except (OSError, ValueError):
        raise CheckError("check the configured Python and Codex runtime") from None


def probe_main(operation, binary):
    try:
        from openai_codex.client import CodexClient, CodexConfig, ModelListResponse
        if operation == "resolve":
            from openai_codex.client import _resolve_codex_bin
    except ImportError:
        return 3
    config = CodexConfig(codex_bin=binary or None)
    try:
        if operation == "resolve":
            print(json.dumps(str(_resolve_codex_bin(config))))
        else:
            models = set()
            cursors = set()
            params = {"includeHidden": False}
            with CodexClient(config) as client:
                client.initialize()
                while True:
                    page = client.request("model/list", params, response_model=ModelListResponse)
                    models.update(model.id for model in page.data)
                    if page.next_cursor is None:
                        break
                    if page.next_cursor in cursors:
                        return 1
                    cursors.add(page.next_cursor)
                    params["cursor"] = page.next_cursor
            print(json.dumps(sorted(models)))
    except Exception:
        # SDK diagnostics may contain configuration values or app-server output.
        return 1
    return 0


def check_roles(config, project):
    groups = defaultdict(list)
    resolved_bundles = {}
    failed = False
    for name in ROLES:
        try:
            role = parse_role(config.get(name))
        except CheckError as exc:
            print(f"{name}: INVALID ROLE — {exc}")
            failed = True
            continue
        try:
            binary = role.codex_bin
            if binary is None:
                key = (role.python, tuple(sorted(role.env.items())))
                if key not in resolved_bundles:
                    try:
                        resolved_bundles[key] = sdk_probe(role, project, "resolve")
                    except CheckError as exc:
                        resolved_bundles[key] = exc
                binary = resolved_bundles[key]
                if isinstance(binary, CheckError):
                    raise binary
            path = Path(binary)
            if not path.is_file() or not os.access(path, os.X_OK):
                raise CheckError("check the Codex executable path and permissions")
            groups[path.resolve()].append((name, role))
        except (CheckError, OSError, RuntimeError) as exc:
            message = str(exc) if isinstance(exc, CheckError) else "check the Codex executable path"
            print(f"{name}: CHECK FAILED — {role.model} ({role.runtime}); {message}")
            failed = True

    for roles in groups.values():
        first = roles[0][1]
        try:
            if any(role.env != first.env for _, role in roles):
                raise CheckError("align environment settings for roles sharing this executable")
            catalog = set(sdk_probe(first, project, "list"))
        except CheckError as exc:
            for name, role in roles:
                print(f"{name}: CHECK FAILED — {role.model} ({role.runtime}); {exc}")
            failed = True
            continue
        for name, role in roles:
            if role.model in catalog:
                print(f"{name}: VERIFIED — {role.model} ({role.runtime})")
            else:
                print(f"{name}: MODEL MISSING — {role.model} ({role.runtime}); "
                      "check the exact --model ID and selected Codex executable")
                failed = True
    return int(failed)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Example: python3 check-configured-harness-models.py /path/to/harness.json. "
            "Use a trusted harness config. For each role, the command uses its Python SDK "
            "to list models from the selected Codex app-server. Roles that share an executable "
            "must use the same environment. No harness role or model turn is started."
        ),
    )
    parser.add_argument("config", type=Path, help="path to the harness JSON config")
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        parser.error("cannot read the config as JSON; check the file path and format")
    if not isinstance(config, dict):
        parser.error("the harness config must be a JSON object")
    directories = {}
    for name in ("project", "state"):
        value = config.get(name)
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            parser.error(f"set {name} to a harness directory path")
        try:
            directory = (args.config.parent / Path(value).expanduser()).resolve()
            if (name == "project" or directory.exists()) and not directory.is_dir():
                parser.error(f"the configured {name} path must be a directory")
        except (OSError, RuntimeError, ValueError):
            parser.error(f"cannot resolve the configured {name} directory")
        directories[name] = directory
    return check_roles(config, directories["project"])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--_catalog-probe":
        sys.exit(probe_main(*sys.argv[2:]))
    sys.exit(main())
