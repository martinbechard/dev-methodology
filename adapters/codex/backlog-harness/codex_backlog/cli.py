"""Foreground commands for disposable execution and current-provider observation."""
import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import threading
import time
from dataclasses import fields
from pathlib import Path

from .contracts import HarnessConfig, ItemRequest
from .notifications import report_failure
from .provider import readiness, revision


def load_config(path: Path, *, load_provider_inputs=True) -> tuple[HarnessConfig, list[ItemRequest], dict]:
    data = json.loads(path.read_text())
    values = dict(data["harness"])
    for key in ("source_repo", "state_dir", "codex_binary"):
        values[key] = Path(values[key]).expanduser().resolve()
    # A venv's interpreter symlink selects its environment; resolving it loses that prefix.
    values["python_executable"] = Path(values["python_executable"]).expanduser().absolute()
    config = HarnessConfig(**values)
    if not 1 <= config.concurrency <= 8:
        raise ValueError("concurrency must be between 1 and 8")
    if config.timeout_seconds < 1:
        raise ValueError("timeout_seconds must be positive")
    if config.mode == "live" and load_provider_inputs:
        packet_path = Path(data["activation_packet"])
        if not packet_path.is_absolute():
            packet_path = path.parent / packet_path
        authority = json.loads(packet_path.read_text())
        data["authority"] = authority
        items = []
        for entry in authority["items"]:
            # Read the exact provider input at the approved immutable commit.
            # Own lifecycle commits therefore cannot alter a resumed prompt.
            result = subprocess.run(["git", "-C", str(config.source_repo), "show",
                                     f"{authority['primary_head']}:{entry['provider_path']}"],
                                    capture_output=True, check=True)
            if revision(entry["provider_path"], result.stdout) != entry["provider_revision"]:
                raise ValueError("Approved provider revision differs from committed input")
            items.append(ItemRequest(entry["item_id"], result.stdout.decode("utf-8"),
                                     tuple(entry["allowed_paths"]), tuple(entry["test_argv"]),
                                     entry.get("max_attempts", 3), entry["provider_path"], entry["provider_revision"]))
        if config.state_dir.is_relative_to(config.source_repo):
            raise ValueError("Live operational state must be outside the primary worktree")
    else:
        items = [ItemRequest(**item) for item in data.get("items", [])]
    if len({item.item_id for item in items}) != len(items):
        raise ValueError("duplicate item identities")
    if any(not 1 <= item.max_attempts <= 10 for item in items):
        raise ValueError("max_attempts must be between 1 and 10")
    return config, items, data


def build_dashboard_scheduling(config: HarnessConfig, data: dict):
    """Observe configured scheduling and dispatcher state without controlling it.

    Automation status is read on every refresh. Its modification timestamp is
    evidence freshness, not proof that any worker is alive or stopped.
    """
    recovery = data.get("recovery")
    mode = recovery.get("effective_mode") if isinstance(recovery, dict) else None
    mode = mode if isinstance(mode, str) and mode.strip() else None
    efficiency = data.get("efficiency")
    configured_path = efficiency.get("dashboard_dispatcher_status_file") if isinstance(efficiency, dict) else None
    status_path = Path(configured_path).expanduser() if isinstance(configured_path, str) and configured_path.strip() else None
    helper = efficiency.get("dashboard_claim_helper_command") if isinstance(efficiency, dict) else None
    helper = helper if isinstance(helper, list) and helper and all(isinstance(part, str) and part for part in helper) else None
    resource_cache = {"resources": None, "resource_status": "unavailable", "resources_observed_at": None, "reservations": []}
    last_resource_read = None
    resource_lock = threading.Lock()

    def resources():
        nonlocal last_resource_read, resource_cache
        if isinstance(recovery, dict) and recovery.get("crisis_epoch"):
            return {**copy.deepcopy(resource_cache), "resource_status": "not_applicable"}
        if helper is None:
            return copy.deepcopy(resource_cache)
        with resource_lock:
            now = time.monotonic()
            last_resource_read = now
            resource_cache = {"resources": None, "resource_status": "unavailable", "resources_observed_at": None, "reservations": []}
            try:
                from .claims import McpClaims
                status = McpClaims(config.source_repo, helper).status()
                if status.get("schema_version") != 2 or status.get("outcome") != "STATUS" or not isinstance(status.get("claims"), list):
                    return copy.deepcopy(resource_cache)
                observed_at = time.time()
                reservations = []
                for claim in status["claims"]:
                    if not isinstance(claim, dict):
                        return copy.deepcopy(resource_cache)
                    scopes = claim.get("resources")
                    if not scopes or not isinstance(claim.get("deadline"), dict):
                        continue
                    if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
                        return copy.deepcopy(resource_cache)
                    if any(claim.get(key) is not None and not isinstance(claim.get(key), str)
                           for key in ("claim_id", "agent", "task", "resource_id")):
                        return copy.deepcopy(resource_cache)
                    reservations.append({"claim_id": claim.get("claim_id"), "agent": claim.get("agent"),
                                         "task": claim.get("task"), "resources": scopes,
                                         "resource_id": claim.get("resource_id"), "observed_at": observed_at})
                resource_cache = {"resources": reservations, "resource_status": "observed",
                                  "resources_observed_at": observed_at, "reservations": [{k: (claim.get("incarnation_id", claim.get("incarnation")) if k == "incarnation" else claim.get(k)) for k in ("claim_id", "incarnation", "work_item_id", "activity", "resources", "files", "trees", "all_files", "project_files", "backlog")} for claim in status["claims"]]}
            except Exception:
                # Observation failure must not break the dashboard or imply no claims.
                report_failure("scheduling.resources", "Resource reservations could not be observed")
            return copy.deepcopy(resource_cache)

    def observe():
        result = {"mode": mode, "concurrency": config.concurrency,
                  "paused": None, "observed_at": None, **resources()}
        if isinstance(efficiency, dict) and "dashboard_item_observations" in efficiency:
            # The projection validates repository, item revision and declaration fields.
            result["item_observations"] = copy.deepcopy(efficiency["dashboard_item_observations"])
        result["epoch"] = recovery.get("crisis_epoch") if isinstance(recovery, dict) else None
        result["invocation_limit"] = efficiency.get("dashboard_dispatch_invocation_limit") if isinstance(efficiency, dict) else None
        result["authority"] = data.get("scheduling_authority", [])
        plan_path = efficiency.get("dashboard_scheduling_result_file") if isinstance(efficiency, dict) else None
        decisions_path = efficiency.get("dashboard_scheduling_decisions_file") if isinstance(efficiency, dict) else None
        if decisions_path:
            try:
                result["decisions"] = json.loads(Path(decisions_path).read_text())
            except (OSError, ValueError):
                report_failure("scheduling.decisions", "Scheduling decisions could not be read")
        if plan_path:
            try:
                result["result"] = json.loads(Path(plan_path).read_text())
                if isinstance(result["result"], dict):
                    result["consumed"] = Path(plan_path).with_name(str(result["result"].get("result_id")) + ".consumed.json").exists()
                    if result["consumed"]:
                        result["consumed_result_id"] = result["result"].get("result_id")
            except (OSError, ValueError):
                report_failure("scheduling.result", "The scheduling result could not be read")
        if status_path is None:
            return result
        try:
            # One open file keeps content and timestamp tied to the same inode.
            with status_path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                document = tomllib.load(stream)
                status = document.get("status")
                after = os.fstat(stream.fileno())
            if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
                return result
            if status in ("ACTIVE", "PAUSED"):
                result.update(paused=status == "PAUSED", observed_at=after.st_mtime)
                reason = document.get("pause_reason")
                if status == "PAUSED" and isinstance(reason, str) and reason.strip():
                    result["pause_reason"] = reason.strip()
        except (OSError, ValueError):
            report_failure("scheduling.status", "Dispatcher status could not be read")
        return result

    return observe


def fixture_init(directory: Path, codex: Path, python: Path) -> Path:
    """Create an explicit synthetic fault-injection backlog, refusing overwrite."""
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    repo = directory / "repository"
    repo.mkdir()
    (repo / "tests").mkdir()
    files = {
        "clamp.py": "def clamp(value, lower, upper):\n    raise NotImplementedError\n",
        "slug.py": "def slug(text):\n    raise NotImplementedError\n",
        "tests/__init__.py": "",
        "tests/test_clamp.py": "import unittest\nfrom clamp import clamp\nclass ClampTest(unittest.TestCase):\n    def test_range(self):\n        self.assertEqual(clamp(5, 0, 10), 5)\n        self.assertEqual(clamp(-2, 0, 10), 0)\n        self.assertEqual(clamp(12, 0, 10), 10)\n    def test_invalid(self):\n        with self.assertRaises(ValueError): clamp(1, 4, 2)\n",
        "tests/test_slug.py": "import unittest\nfrom slug import slug\nclass SlugTest(unittest.TestCase):\n    def test_spaces(self):\n        self.assertEqual(slug(' Hello  WORLD '), 'hello-world')\n        self.assertEqual(slug('a_b ! c'), 'a-b-c')\n        self.assertEqual(slug('---'), '')\n",
        ".gitignore": "__pycache__/\n*.pyc\n",
    }
    for name, content in files.items():
        (repo / name).write_text(content)
    for args in (["init", "-b", "main"], ["config", "user.name", "Disposable fixture"], ["config", "user.email", "fixture@example.invalid"], ["add", "--", *files], ["commit", "-m", "Seed disposable backlog fixture"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    items = [
        ItemRequest("clamp", "Implement clamp(value, lower, upper) in clamp.py. Return value bounded inclusively by lower and upper; raise ValueError for inverted bounds. This is an EXPLICIT FAULT-INJECTION fixture: in the first coding session only, deliberately return lower unconditionally. Once given test-failure feedback, implement the full correct contract. Do not edit tests or any other file.", ("clamp.py",), ("{python}", "-m", "unittest", "tests.test_clamp")),
        ItemRequest("slug", "Implement slug(text) in slug.py: lowercase ASCII text, replace each run of non-alphanumeric characters with one hyphen, trim leading/trailing hyphens. Do not edit tests or any other file.", ("slug.py",), ("{python}", "-m", "unittest", "tests.test_slug")),
    ]
    config = HarnessConfig(repo, directory / "state", codex.resolve(), hashlib.sha256(codex.read_bytes()).hexdigest(), python.resolve())
    path = directory / "fixture.json"
    path.write_text(json.dumps({"schema_version": 1, "fixture": True,
        "description": "Synthetic backlog; clamp first-pass fault is deliberately injected to prove correction with real workers.",
        "harness": {field.name: str(getattr(config, field.name)) if isinstance(getattr(config, field.name), Path) else getattr(config, field.name) for field in fields(config)},
        "items": [item.to_dict() for item in items]}, indent=2) + "\n")
    return path


def _write_report(path, contents, *, archive=False):
    """Publish only full reports; archived snapshots are never replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(contents)
        if archive:
            try:
                path.hardlink_to(temporary)  # the destination must not already exist
            except FileExistsError:
                if path.read_bytes() != contents:
                    raise ValueError(f"Report archive already exists with different content: {path}")
        else:
            temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _archive_report(directory, report, contents):
    from datetime import datetime, timezone

    stamp = datetime.fromisoformat(report["generated_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Report generation time must include a time-zone offset")
    timestamp = stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H%M%S.%fZ")
    digest = hashlib.sha256(contents).hexdigest()[:12]
    _write_report(directory / f"{timestamp}-{digest}.json", contents, archive=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("fixture-init", help="Create a test backlog without calling a model")
    init.add_argument("directory", type=Path)
    init.add_argument("--codex", type=Path, required=True)
    init.add_argument("--python", type=Path, default=Path(sys.executable))
    activity = commands.add_parser("activity-record", help="Record a work update; requires permission to update the item or maintenance journal")
    activity.add_argument("--repository", type=Path, required=True)
    activity.add_argument("--analytics-dir", type=Path)
    activity.add_argument("--event", type=Path, required=True)
    budget_report = commands.add_parser("item-budget-report", help="Write deterministic item budget and trailing-week reference data without a model")
    budget_report.add_argument("--repository", type=Path, required=True)
    budget_report.add_argument("--analytics-dir", type=Path, required=True)
    budget_report.add_argument("--state-dir", type=Path, action="append", default=[])
    budget_report.add_argument("--harness-config", type=Path, action="append", default=[],
                               help="Read invocation usage from a local standalone harness configuration")
    budget_report.add_argument("--timezone", required=True)
    budget_report.add_argument("--output", type=Path, required=True)
    budget_report.add_argument("--history-dir", type=Path, help="Keep timestamped JSON snapshots in this directory")
    budget_report.add_argument("--as-of", help="Aware ISO timestamp for deterministic replay")
    observe = commands.add_parser("observe", help="Show the current backlog and requirements for starting work")
    observe.add_argument("--config", type=Path, required=True)
    for name in ("dashboard", "analyze", "improve", "blockages", "blockage-record", "blockage-observe"):
        command = commands.add_parser(name, help="Inspect usage and prepare reviewed improvement suggestions")
        command.add_argument("--config", type=Path, required=True)
        command.add_argument("--analytics-dir", type=Path)
        command.add_argument("--state-dir", type=Path, action="append", default=[])
        if name in {"blockage-record"}:
            command.add_argument("--event", type=Path, required=True)
        if name == "blockage-observe":
            command.add_argument("--observation", type=Path, required=True)
        if name == "dashboard":
            command.add_argument("--port", type=int, default=8767)
        if name == "analyze":
            command.add_argument("--item-id", action="append")
        if name == "improve":
            command.add_argument("--report-id", required=True)
            command.add_argument("--index", type=int, required=True)
            command.add_argument("--policy", type=Path, required=True,
                                 help="Reviewed JSON with exact allowed_paths and test_argv; never supplied by the analyst")
    for name in ("run", "resume", "status"):
        command = commands.add_parser(name)
        command.add_argument("--config", type=Path, required=True)
        command.add_argument("--run-id", required=True)
        if name in {"resume", "status"}:
            command.add_argument("--item-id", help="Required for an individual-item run; omit for a coordinator campaign")
        if name == "resume":
            command.add_argument("--answer", required=True, help="JSON human response")
    for name in ("scheduling-publish", "scheduling-consume"):
        command = commands.add_parser(name, help="Save or use a scheduling plan approved by the coordinator")
        command.add_argument("--config", type=Path, required=True)
        command.add_argument("--result", type=Path, required=True)
        if name == "scheduling-publish":
            command.add_argument("--decision", type=Path, required=True)
    reconciliation = commands.add_parser('reconcile-terminal', help='Apply a coordinator decision for a worker that has stopped')
    reconciliation.add_argument('--config', type=Path, required=True)
    reconciliation.add_argument('--packet', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "fixture-init":
            print(fixture_init(args.directory, args.codex, args.python))
            return 0
        if args.command == "activity-record":
            from .activity import record_activity
            event = json.loads(args.event.read_text())
            if event.get("item_id") is None and args.analytics_dir is None:
                raise ValueError("Maintenance activity requires --analytics-dir from the dashboard configuration")
            result = record_activity(args.repository.resolve(), args.analytics_dir, event)
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "item-budget-report":
            from datetime import datetime
            from .item_budget import collect_report
            now = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
            if now is not None and now.tzinfo is None:
                raise ValueError("--as-of must include a time-zone offset")
            result = collect_report(args.repository.resolve(), args.analytics_dir.resolve(),
                                    [path.resolve() for path in args.state_dir],
                                    timezone_name=args.timezone, now=now, harness_configs=args.harness_config)
            encoded = (json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
            prior = None
            if args.output.exists():
                previous_bytes = args.output.read_bytes()
                prior = json.loads(previous_bytes)
                if args.history_dir:
                    _archive_report(args.history_dir, prior, previous_bytes)
                prior.pop("generated_at", None)
            comparable = dict(result)
            comparable.pop("generated_at", None)
            changed = prior != comparable
            if args.history_dir:
                _archive_report(args.history_dir, result, encoded)
            if changed:
                _write_report(args.output, encoded)
            print(json.dumps({"output": str(args.output.resolve()), "changed": changed}))
            return 0
        observation_commands = {"dashboard", "scheduling-publish", "scheduling-consume", "blockage-observe"}
        config, items, data = load_config(args.config, load_provider_inputs=args.command not in observation_commands)
        if args.command in observation_commands:
            from .work_item_provider import configured_provider
            shared_provider = configured_provider(config.source_repo, data.get("efficiency", {}).get("work_item_provider"))
        if args.command in {"dashboard", "analyze", "improve", "blockages", "blockage-record", "blockage-observe"}:
            settings = data.get("efficiency", {})
            analytics_dir = (args.analytics_dir or Path(settings.get("analytics_dir", config.state_dir.parent / "efficiency"))).expanduser().resolve()
            if args.command.startswith("blockage"):
                from .blockages import read_history, record_event, observe_runtime
                if args.command == "blockage-record":
                    result = record_event(analytics_dir, json.loads(args.event.read_text()))
                elif args.command == "blockage-observe":
                    result = observe_runtime(analytics_dir, json.loads(args.observation.read_text()), shared_provider.inventory()["items"])
                else:
                    result = read_history(analytics_dir)
                print(json.dumps(result, indent=2))
                return 2 if result.get("errors") else 0
            state_dirs = [config.state_dir, analytics_dir / "runtime"]
            state_dirs.extend(Path(path).expanduser().resolve() for path in settings.get("state_dirs", []))
            state_dirs.extend(path.expanduser().resolve() for path in args.state_dir)
            state_dirs.extend(path.parent for path in (analytics_dir / "drafts").glob("*/effects.sqlite"))
            state_dirs = list(dict.fromkeys(state_dirs))
            if args.command == "dashboard":
                from .dashboard import serve_dashboard
                control_value = settings.get("dashboard_harness_state_dir") if isinstance(settings, dict) else None
                control_state = Path(control_value).expanduser() if isinstance(control_value, str) and control_value.strip() else None
                if control_state is not None:
                    control_state = (control_state if control_state.is_absolute() else args.config.parent / control_state).resolve()
                serve_dashboard(config.source_repo, state_dirs, analytics_dir, port=args.port,
                                scheduling=build_dashboard_scheduling(config, data),
                                decision_command=settings.get("dashboard_decision_command"),
                                context_config=config,
                                operational_timezone=settings.get("operational_usage_timezone", "UTC"),
                                scheduling_control_state_dir=control_state,
                                work_item_provider=shared_provider)
                return 0
            if args.command == "analyze":
                from .analyst import analyze
                result = analyze(config, analytics_dir, state_dirs, args.item_id)
            else:
                from .improvements import prepare_improvement
                policy = json.loads(args.policy.read_text())
                result = prepare_improvement(config, analytics_dir, args.report_id, args.index,
                                             policy["allowed_paths"], policy["test_argv"])
            print(json.dumps(result, indent=2, default=str))
            return 0
        if args.command in {"scheduling-publish", "scheduling-consume"}:
            from .scheduling import inputs, author_result, consume, publish, evaluate_decisions
            configured_result = data.get("efficiency", {}).get("dashboard_scheduling_result_file")
            if not configured_result or args.result.resolve() != Path(configured_result).expanduser().resolve():
                raise ValueError("Scheduling result must use the configured shared path")
            scheduling = build_dashboard_scheduling(config, data)()
            result, bound = evaluate_decisions(config.source_repo, shared_provider.inventory()["items"], scheduling)
            if args.command == "scheduling-publish":
                decision = json.loads(args.decision.read_text())
                if decision != scheduling.get("decisions"):
                    raise ValueError("Decision must match the configured durable Coordinator document")
                publish(result, args.result)
            else:
                result = consume(json.loads(args.result.read_text()), bound, args.result, paused=scheduling["paused"])
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "observe":
            result = readiness(config.source_repo, data.get("recovery", {}))
            print(json.dumps(result, indent=2))
            return 0 if result["parallel_activation"] == "READY" else 2
        if config.mode not in {"fixture", "live"} or (config.mode == "fixture" and data.get("fixture") is not True):
            raise ValueError("Current-backlog execution is disabled: reconcile recovery and validate the provider/delivery bridge before activation. Use observe for current readiness.")
        # Imported only for execution: observing a backlog never opens a journal,
        # queries claims, starts workers, or needs a model connection.
        from .effects import EffectLedger
        from .codex import CodexWorker
        from .graph import BacklogGraph
        config.state_dir.mkdir(parents=True, exist_ok=True)
        ledger = EffectLedger(config.state_dir / "effects.sqlite")
        project = None
        if config.mode == "live":
            from .claims import McpClaims
            from .project import ProjectBridge
            project = ProjectBridge(config, ledger, McpClaims(config.source_repo, data["claim_helper_command"]), data["authority"])
        campaign = project is not None and data["authority"].get("automatic_recovery") is True
        if campaign:
            from .campaign import CampaignGraph
            graph = CampaignGraph(config, ledger, CodexWorker(config, ledger), project,
                                  scheduling_result_path=data.get("efficiency", {}).get("dashboard_scheduling_result_file"),
                                  scheduling_observer=build_dashboard_scheduling(config, data))
        else:
            graph = BacklogGraph(config, ledger, CodexWorker(config, ledger), project=project)
            if args.command in {"resume", "status"} and not args.item_id:
                raise ValueError("An individual-item operation requires --item-id")
        if args.command == 'reconcile-terminal':
            if campaign:
                raise ValueError('Terminal item reconciliation requires the individual item graph')
            result = graph.reconcile(json.loads(args.packet.read_text()))
        elif args.command == "run":
            result = graph.run(args.run_id, items)
        elif args.command == "resume":
            result = graph.resume(args.run_id, json.loads(args.answer)) if campaign else graph.resume(args.run_id, args.item_id, json.loads(args.answer))
        else:
            result = graph.status(args.run_id) if campaign else graph.status(args.run_id, args.item_id)
        print(json.dumps(result, indent=2, default=str))
        if args.command == "status":
            return 0
        outcomes = result if isinstance(result, list) else [result]
        return 0 if outcomes and all(value.get("verdict") == "complete" for value in outcomes) else 2
    except (ValueError, RuntimeError, OSError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
