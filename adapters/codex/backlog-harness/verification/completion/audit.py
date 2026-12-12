"""Build and verify the file backlog completion model using two source checkouts."""
import argparse
import ast
import csv
import hashlib
import io
import json
import os
import re
import sys
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

from topology import (
    ENDPOINTS,
    State,
    analyze,
    components,
    cycle_through,
    expand,
    paths,
    read_rules,
    trace,
)

HERE = Path(__file__).resolve().parent
ADAPTER = HERE.parents[1]
PROJECT = ADAPTER.parents[2]
LOCK = HERE / "reviewed-source.json"
VIEWS = [(mode, policy) for policy in ("normal", "automatic", "assisted") for mode in ("observer", "count")]
STORED = {"Ready": "Ready", "Starting": "Starting", "Running": "Running", "Waiting": "Waiting",
          "Stalled": "Stalled", "Blocked": "Blocked", "User Action Required": "UserAction",
          "Holding": "Holding", "Awaiting Review": "Review", "Awaiting acceptance": "Acceptance",
          "Completed": "Completed", "Accepted": "LegacyAccepted", "Failed": "StoredFailure",
          "Abandoned": "Abandoned", "Superseded": "Superseded"}
TIMERS = {"Starting": "Starting", "Applying your answer": "ApplyingAnswer", "Execution unconfirmed": "Unconfirmed",
          "Awaiting status update": "AwaitingUpdate", "Awaiting resumption": "Resuming", "Stalled": "Stalled",
          "Awaiting integration": "Review", "Awaiting Review": "Review"}
# Watch the controller package and the project-side files that implement lifecycle and admission.
PROVIDER_MODULES = """assignment_answer decisions delivery_acceptance development_results file_work_item_provider human_submission item_budget
lifecycle_snapshot project provider reconciliation file_provider_evidence recovery_transaction recovery_update scheduling status_watchdog work_item_provider"""


def definitions(tree):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{method.name}", method


def evidence(harness, rules):
    sources, tests = defaultdict(list), defaultdict(list)
    cited = {r.test for r in rules}
    lock = {}
    provider = ADAPTER / "codex_backlog"
    groups = [(harness, (harness / "src/backlog_harness").rglob("*.py"), "harness"),
              (ADAPTER, [provider / (name + ".py") for name in PROVIDER_MODULES.split()], "provider")]
    if not (harness / "src/backlog_harness/engine.py").is_file():
        raise ValueError(f"Cannot inspect controller source in {harness}")
    for base, files, owner in groups:
        for file in sorted(files):
            key = owner + "/" + str(file.relative_to(base))
            tree = ast.parse(file.read_bytes())
            lock[key] = hashlib.sha256(file.read_bytes()).hexdigest()
            for name, node in definitions(tree):
                sources[name].append((key, node.lineno))
                sources[f"{file.stem}.{name}"].append((key, node.lineno))
        for file in sorted((base / "tests").glob("test_*.py")):
            data = file.read_bytes()
            lines = data.splitlines(keepends=True)
            for name, node in definitions(ast.parse(data)):
                test_id = name.split(".")[-1]
                key = owner + "/" + str(file.relative_to(base))
                tests[test_id].append((key, node.lineno))
                if test_id in cited:
                    first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                    lock[key + "::" + name] = hashlib.sha256(b"".join(lines[first - 1:node.end_lineno])).hexdigest()
    for module, variable, names in [("provider", "STATES", STORED), ("status_watchdog", "DEADLINES", TIMERS)]:
        tree = ast.parse((provider / (module + ".py")).read_bytes())
        value = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == variable for t in n.targets))
        if set(ast.literal_eval(value)) != set(names):
            raise ValueError(f"Unmapped values in {module}.{variable}")
    mapped = {r.target for r in rules}
    if (set(STORED.values()) | set(TIMERS.values())) - mapped:
        raise ValueError("A provider state or deadline has no transition in the model")
    for r in rules:
        if len(sources[r.implementation]) != 1 or len(tests[r.test]) != 1:
            raise ValueError(f"Missing or ambiguous source/test for {r}: {sources[r.implementation]} {tests[r.test]}")
    lock["provider-module-inventory"] = sorted(p.name for p in provider.glob("*.py"))
    return lock, sources, tests


def table(rows):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerows(rows)
    return stream.getvalue()


def witness_row(mode, name, graph, kind, prefix, loop):
    walk = prefix + loop[1:]
    refs = [graph[a][b][0] for a, b in pairwise(walk)]
    return [mode, name, kind, " → ".join(s.label() for s in prefix),
            " → ".join(s.label() for s in loop), " ".join(map(str, refs))]


def render(rules, sources, tests):
    report = ["# Completion analysis", "",
              ("An episode ends at published completion or at a current, actionable user question. "
              "The counters in each witness are remaining named recovery passes and worker replacements. "
              "A possible transition assumes its documented guard holds."), "",
              "Normal workflow includes human delivery decisions and routine pause/resume. Assisted workflow also allows an explicit technical recheck. The automatic view isolates what the controller can do alone.", "",
              "| Scheduler | Actions | Reachable states | Can reach an endpoint | Must reach an endpoint | Nonterminal sinks | Cyclic components |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    # The overview uses real transition rows. Counter-expanded edges are in the matrix.
    overview = [("Ready", "Starting"), ("Starting", "Running"), ("Running", "Review"),
                ("Review", "Integrating"), ("Integrating", "Acceptance"), ("Acceptance", "Completed"),
                ("Acceptance", "Ready"), ("Running", "Checkpoint"), ("Checkpoint", "Running"),
                ("Running", "Blocked"), ("Blocked", "Recover"), ("Recover", "Ready"),
                ("Recover", "UserAction"), ("Recover", "Blocked"), ("Blocked", "Parked"),
                ("Parked", "Blocked")]
    details = ["", "## Delivery and recovery", "", "```mermaid", "flowchart LR",
               '    Acceptance["Awaiting acceptance"]', '    UserAction(["User Action Required"])',
               '    Completed(["Completed"])']
    for a, b in overview:
        rule = next(r for r in rules if r.source == a and r.target == b)
        label = {"empty": "no passes left", "spend": "consume one pass", "rearm": "explicit recheck"}.get(rule.counter)
        if a == "Acceptance":
            label = "accept" if b == "Completed" else "request changes"
        details.append(f"    {a} -->" + (f"|{label}|" if label else "") + f" {b}")
    details += ["```", "", ("Each rule, its owner, guard and supporting test appears in [the edge table](edges.csv). "
                "The [full phase graph](workflow.dot), [counter-expanded matrix](matrix.csv), "
                "[per-state results](states.csv) and [counterexamples](witnesses.csv) come from the same rules.")]
    matrices, findings = [], []
    status = [["mode", "actions", "state", "can_finish", "must_finish", "cyclic_component"]]
    mapping = [["rule", "from", "to", "mode", "actor", "counter", "guard", "implementation", "related_test"]]
    for i, rule in enumerate(rules, 1):
        source, test = sources[rule.implementation][0][0], tests[rule.test][0][0]
        mapping.append([i, rule.source, rule.target, rule.mode, rule.actor, rule.counter, rule.guard,
                        source + "::" + rule.implementation, test + "::" + rule.test])
    graphs = {}
    for mode, name in VIEWS:
        graph = expand(rules, mode, name)
        terminals = {s for s in graph if s.phase in ENDPOINTS}
        may, must, sinks, cycles = analyze(graph, terminals)
        parents = paths(graph, [State("Intake")])
        memberships = {s: i for i, group in enumerate(cycles, 1) for s in group}
        report.append(f"| {mode} | {name} | {len(graph)} | {len(may)} | {len(must)} | {len(sinks)} | {len(cycles)} |")
        details += ["", f"## {mode.capitalize()} scheduler with {name} transitions", "",
                    "Nonterminal sink phases: " + ", ".join(sorted({s.phase for s in sinks})) + ".", "",
                    "Nonterminal phases with no path to either endpoint for at least one counter value: "
                    + ", ".join(sorted({s.phase for s in graph if s not in may})) + "."]
        if name == "normal":
            details += ["", "| Example | Shortest path to this state |", "| --- | --- |"]
            for phase in ("Parked", "ParkedWrite", "HeldSnapshot", "Checkpoint", "Unconfirmed"):
                matches = [s for s in parents if s.phase == phase]
                if not matches:
                    continue
                path = trace(parents, matches[0])
                details.append(f"| {phase} | {' → '.join(s.label() for s in path)} |")
        for sink in sorted(sinks):
            findings.append(witness_row(mode, name, graph, "dead end", trace(parents, sink), []))
        for group in cycles:
            # Show each cyclic transition, including internal subcycles of non-bottom SCCs.
            subgraph = {s: sorted(set(graph[s]) & group) for s in group}
            for here in sorted(group):
                for nxt in subgraph[here]:
                    loop = [here, *trace(paths(subgraph, [nxt]), here)]
                    findings.append(witness_row(mode, name, graph, "possible cycle", trace(parents, here), loop))
        for state in sorted(graph):
            status.append([mode, name, state.label(), int(state in may), int(state in must), memberships.get(state, "")])
            for target, ids in sorted(graph[state].items()):
                matrices.append([mode, name, state.label(), target.label(), " ".join(map(str, ids))])
        graphs[mode, name] = graph
    files = {"analysis.md": "\n".join(report + details) + "\n",
             "edges.csv": table(mapping), "states.csv": table(status),
             "matrix.csv": table([["mode", "actions", "from", "to", "rule_ids"], *matrices]),
             "witnesses.csv": table([["mode", "actions", "kind", "prefix", "cycle", "rule_ids"], *findings])}
    dot = ["digraph work_item {", "  rankdir=LR;"]
    for terminal in sorted(ENDPOINTS):
        dot.append(f'  {terminal} [shape=doublecircle];')
    for i, rule in enumerate(rules, 1):
        style = "dashed" if rule.actor in {"human", "operator", "control"} else "solid"
        dot.append(f'  {rule.source} -> {rule.target} [label="{i}", style={style}];')
    files["workflow.dot"] = "\n".join([*dot, "}"]) + "\n"
    return files, graphs


def export_full(directory, graphs):
    directory.mkdir(parents=True, exist_ok=True)
    for (mode, name), graph in graphs.items():
        nodes = sorted(graph)
        base = directory / f"{mode}-{name}"
        with base.with_suffix(".csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["from/to", *(s.label() for s in nodes)])
            for state in nodes:
                writer.writerow([state.label(), *(int(target in graph[state]) for target in nodes)])
        lines = ["digraph completion {", "  rankdir=LR;"]
        for state in nodes:
            shape = "doublecircle" if state.phase in ENDPOINTS else "box"
            lines.append(f'  "{state.label()}" [shape={shape}];')
            for target, ids in sorted(graph[state].items()):
                lines.append(f'  "{state.label()}" -> "{target.label()}" [label="{",".join(map(str, ids))}"];')
        base.with_suffix(".dot").write_text("\n".join([*lines, "}"]) + "\n")


def wait_findings(items, resource_waits):
    """Keep prerequisite and observed workspace waits in the same directed graph."""
    records = {r["item_id"]: r for r in items}
    waits = defaultdict(set)
    for row in items:
        if row["active"] and not row["delivery_satisfied"]:
            for dep in row["dependencies"]:
                if dep in records and not records[dep]["delivery_satisfied"]:
                    waits[row["item_id"]].add(dep)
    if not isinstance(resource_waits, list):
        raise TypeError("Resource waits must be a JSON array")
    for row in resource_waits:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("waiter", "owner", "resource")):
            raise ValueError("An observed resource wait requires a waiter, owner and resource")
        waits[row["waiter"]].add(row["owner"])
    for successor in set().union(*waits.values()) if waits else ():
        waits.setdefault(successor, set())
    cycles = [cycle_through(waits, g, min(g)) for g in components(waits)
              if len(g) > 1 or min(g) in waits[min(g)]]
    return {"cycles": cycles, "resource_waits": resource_waits,
            "waits_for": {k: sorted(v) for k, v in sorted(waits.items()) if v}}


def current_board(root, resource_file):
    sys.path.insert(0, str(ADAPTER))
    from codex_backlog.provider import inventory
    snapshot = inventory(root, scheduling_only=True)
    if snapshot["errors"] or snapshot.get("global_errors"):
        raise ValueError("Incomplete provider inventory: " + str(snapshot["errors"] or snapshot["global_errors"]))
    items = snapshot["items"]
    active = [r for r in items if r["active"]]
    data = wait_findings(items, json.loads(resource_file.read_text()) if resource_file else [])
    data["ambiguous_user_actions"] = sorted(r["item_id"] for r in active if r["stored_state"] == "User Action Required"
        and (not (r.get("user_action") or {}).get("question") or r["user_action"]["resolved"]
             or re.fullmatch(r"Should the harness try another recovery approach for .+, or pause this work\?",
                             r["user_action"]["question"])))
    data.update(item_count=len(items), active_states=dict(sorted(Counter(r["stored_state"] for r in active).items())),
                resources_observed=resource_file is not None,
                dependency_diagnostics=snapshot["scheduling_issues"])
    return data


def run(args):
    rules = read_rules(HERE / "transitions.tsv")
    lock, sources, tests = evidence(args.harness, rules)
    if args.reviewed_source:
        print(json.dumps(lock, indent=2, sort_keys=True))
        return 0
    old = json.loads(LOCK.read_text())
    def reviewed(key):
        if key not in old or key not in lock:
            return False
        entry = old[key]
        if isinstance(entry, dict) and set(entry) == {"reviewed_hashes"}:
            return lock[key] in entry["reviewed_hashes"]
        return entry == lock[key]
    changed = sorted(k for k in old.keys() | lock.keys() if not reviewed(k))
    if changed:
        raise ValueError("Review the transition mapping for changed source: " + ", ".join(changed))
    files, graphs = render(rules, sources, tests)
    destination = HERE / "generated"
    if args.generate:
        destination.mkdir(exist_ok=True)
    for name, contents in files.items():
        path = destination / name
        if args.generate:
            path.write_text(contents)
        elif not path.exists() or path.read_text() != contents:
            raise ValueError(f"Stale topology evidence: {path}")
    if args.export:
        export_full(args.export, graphs)
    if args.board:
        print(json.dumps(current_board(args.board.resolve(), args.resource_waits), indent=2))
    elif args.resource_waits:
        raise ValueError("--resource-waits requires --board")
    else:
        print(files["analysis.md"].split("##", 1)[0].strip())
    if args.strict:
        for (mode, name), graph in graphs.items():
            if name != "normal":
                continue
            ends = {s for s in graph if s.phase in ENDPOINTS}
            if State("Intake") not in analyze(graph, ends)[1]:
                return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", type=Path, default=Path(os.environ.get("HARNESS_SOURCE", PROJECT.parent / "agentic-harness")))
    parser.add_argument("--reviewed-source", action="store_true", help="print candidate source fingerprints for review")
    parser.add_argument("--generate", action="store_true", help="regenerate checked-in topology evidence")
    parser.add_argument("--strict", action="store_true", help="exit 1 if an execution can miss both endpoints")
    parser.add_argument("--export", type=Path, help="export full boolean matrices and Graphviz files")
    parser.add_argument("--board", type=Path, help="inspect actual file-provider dependencies, read only")
    parser.add_argument("--resource-waits", type=Path, help="JSON array of observed waiter/owner/resource records")
    try:
        sys.exit(run(parser.parse_args()))
    except (OSError, TypeError, ValueError) as error:
        parser.exit(2, str(error) + "\n")
