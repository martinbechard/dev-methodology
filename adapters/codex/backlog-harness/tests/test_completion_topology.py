"""Check universal termination, counterexample evidence, and the executable recovery rank."""
import csv
import os
import subprocess
import sys
from pathlib import Path

import pytest

ADAPTER = Path(__file__).resolve().parents[1]
MODEL = ADAPTER / "verification/completion"
HARNESS = Path(os.environ.get("HARNESS_SOURCE", ADAPTER.parents[2].parent / "agentic-harness"))
sys.path.insert(0, str(MODEL))
import audit
import topology


def test_universal_completion_includes_dead_ends_and_cycles_with_exits():
    graph = {"start": ["finite", "loop", "dead"], "finite": ["done"], "loop": ["loop", "done"],
             "dead": [], "done": []}
    may, must, sinks, cycles = topology.analyze(graph, {"done"})
    assert may == {"start", "finite", "loop", "done"}
    assert must == {"finite", "done"}
    assert sinks == {"dead"} and cycles == [{"loop"}]
    assert topology.cycle_through(graph, {"loop"}, "loop") == ["loop", "loop"]


def test_mutual_wait_combines_resource_ownership_with_dependency_evidence():
    rows = [{"item_id": key, "active": True, "delivery_satisfied": False, "dependencies": deps}
            for key, deps in [("parent", []), ("child", ["parent"]), ("independent", [])]]
    assert audit.wait_findings(rows, [])["cycles"] == []
    owner = {"waiter": "parent", "owner": "child", "resource": "worktree/parent"}
    assert audit.wait_findings(rows, [owner])["cycles"] == [["child", "parent", "child"]]
    rows[0]["delivery_satisfied"] = True
    assert audit.wait_findings(rows, [owner])["cycles"] == []


@pytest.mark.parametrize("mode", ["count", "observer"])
def test_model_replays_actual_receipts_across_controller_restart(tmp_path, monkeypatch, mode):
    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired controller check")
    monkeypatch.syspath_prepend(str(HARNESS / "src"))
    from backlog_harness.dispatch_receipts import DispatchReceipts
    def store():
        return DispatchReceipts.for_named_recovery(tmp_path, mode == "observer")
    rules = topology.read_rules(MODEL / "transitions.tsv")
    graph = topology.expand(rules, mode, "automatic")
    S = topology.State
    for p in range(topology.PASSES, -1, -1):
        receipts = store()
        receipts.recover()
        event = ("unblock", "item", str(p))
        edges = graph[S("Blocked", p)]
        if receipts.start(event):
            assert p > 0 and S("Recover", p - 1) in edges
            assert S("Blocked", p - 1) in graph[S("Recover", p - 1)]
            assert S("Parked", p) not in edges
        else:
            exhausted = {S("Parked", 0)}
            if mode == "observer":
                # Manual recovery intercepts the event before named admission.
                exhausted.add(S("ManualReview", 0))
            assert p == 0 and set(edges) == exhausted
    assert not graph[S("Parked", 0)]
    assert store().recheck_parked("item") and not store().recheck_parked("item")
    assert S("Blocked") in topology.expand(rules, mode, "assisted")[S("Parked", 0)]
    for r in (2, 1, 0):
        outcome = store().reserve_worker_retry("failed-worker")
        edges = graph[S("Failed", 4, r)]
        assert bool(outcome) == (r > 0)
        assert (S("Running", 4, r - 1) in edges) == bool(outcome)


def test_committed_evidence_and_counterexample_policy_have_distinct_exit_codes(tmp_path):
    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired source audit")
    cmd = [sys.executable, str(MODEL / "audit.py"), "--harness", str(HARNESS)]
    subprocess.run([*cmd, "--export", str(tmp_path)], check=True)
    result = subprocess.run([*cmd, "--strict"], capture_output=True, text=True, check=False)
    assert result.returncode == 1, result.stderr
    rules = topology.read_rules(MODEL / "transitions.tsv")
    with (MODEL / "generated/witnesses.csv").open() as stream:
        witnesses = list(csv.DictReader(stream))
    for mode, name in audit.VIEWS:
        graph = topology.expand(rules, mode, name)
        nodes = {s.label(): s for s in graph}
        with (tmp_path / f"{mode}-{name}.csv").open() as stream:
            matrix = csv.reader(stream)
            columns = next(matrix)[1:]
            assert set(columns) == set(nodes)
            for label, *row in matrix:
                assert {nodes[c] for c, n in zip(columns, row, strict=True) if int(n)} == set(graph[nodes[label]])
        for w in (w for w in witnesses if w["mode"] == mode and w["actions"] == name):
            prefix = w["prefix"].split(" → ")
            assert nodes[prefix[0]] == topology.State("Intake")
            cycle = w["cycle"].split(" → ") if w["cycle"] else []
            if cycle:
                assert cycle[0] == cycle[-1] == prefix[-1]
            else:
                assert not graph[nodes[prefix[-1]]] and nodes[prefix[-1]].phase not in topology.ENDPOINTS
            walk = prefix + cycle[1:]
            ids = list(map(int, w["rule_ids"].split()))
            assert len(ids) == len(walk) - 1
            for src, dst, index in zip(walk[:-1], walk[1:], ids, strict=True):
                assert index in graph[nodes[src]][nodes[dst]]


def test_unreviewed_controller_edit_fails_even_if_graph_artifacts_still_match(tmp_path):
    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired source audit")
    from shutil import copytree
    copytree(HARNESS / "src", tmp_path / "src", ignore=lambda _, names: [n for n in names if n == "__pycache__"])
    (tmp_path / "tests").symlink_to(HARNESS / "tests")
    (tmp_path / "src/backlog_harness/new_scheduler.py").write_text("def reschedule():\n    return True\n")
    result = subprocess.run([sys.executable, str(MODEL / "audit.py"), "--harness", str(tmp_path)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 2 and "new_scheduler.py" in result.stderr


def test_acceptance_is_an_intermediate_step_in_the_normal_workflow():
    rules = topology.read_rules(MODEL / "transitions.tsv")
    for mode in ("observer", "count"):
        graph = topology.expand(rules, mode, "normal")
        acceptance = topology.State("Acceptance")
        assert {s.phase for s in graph[acceptance]} == {
            "Ready", "Waiting", "Blocked", "Completed", "Acceptance",
        }
        may, _, sinks, _ = topology.analyze(graph, {s for s in graph if s.phase in topology.ENDPOINTS})
        assert acceptance in may and acceptance not in sinks


def test_fresh_checkpoints_can_repeat_without_spending_named_recovery(tmp_path, monkeypatch):
    from types import SimpleNamespace

    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired controller check")
    monkeypatch.syspath_prepend(str(HARNESS / "src"))
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.engine import CheckAssignment, Checkpoint, Harness, Item

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "-q", "-b", "work/item")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Graph test")
    git("commit", "-q", "--allow-empty", "-m", "Start")
    item = Item("item", str(tmp_path), "work/item")
    harness = SimpleNamespace(receipts=DispatchReceipts(tmp_path), emit=lambda *args, **kwargs: None)
    for i in range(topology.PASSES + 1):
        base = git("rev-parse", "HEAD")
        git("commit", "-q", "--allow-empty", "-m", f"Checkpoint {i}")
        detail = git("rev-parse", "HEAD") + " Continue the assigned work"
        assert isinstance(Harness.accept_checkpoint(harness, item, base, detail), Checkpoint)
        assert isinstance(Harness.accept_checkpoint(harness, item, base, detail), CheckAssignment)
    assert not harness.receipts.has_recovery(item.id)
    rules = topology.read_rules(MODEL / "transitions.tsv")
    graph = topology.expand(rules, "observer", "normal")
    running, checkpoint = topology.State("Running"), topology.State("Checkpoint")
    assert checkpoint in graph[running] and running in graph[checkpoint]


def test_fixed_point_matches_exhaustive_paths_on_all_three_state_graphs():
    from itertools import product

    def outcomes(graph, node, seen):
        if node == 2:
            return {True}
        if node in seen or not graph[node]:
            return {False}
        return set().union(*(outcomes(graph, child, seen | {node}) for child in graph[node]))

    pairs = list(product((0, 1), range(3)))
    for mask in range(1 << len(pairs)):
        graph = {node: [] for node in range(3)}
        for i, (src, dst) in enumerate(pairs):
            if mask & (1 << i):
                graph[src].append(dst)

        may, must, _, _ = topology.analyze(graph, {2})
        for node in graph:
            result = outcomes(graph, node, set())
            assert (node in may) == (True in result)
            assert (node in must) == (result == {True})


def test_generated_matrices_match_every_reachable_transition_without_a_sibling_checkout():
    rules = topology.read_rules(MODEL / "transitions.tsv")
    with (MODEL / "generated/matrix.csv").open() as stream:
        matrix = list(csv.DictReader(stream))
    for mode, policy in audit.VIEWS:
        graph = topology.expand(rules, mode, policy)
        actual = {(a.label(), b.label()): ids for a in graph for b, ids in graph[a].items()}
        saved = {(r["from"], r["to"]): list(map(int, r["rule_ids"].split()))
                 for r in matrix if r["mode"] == mode and r["actions"] == policy}
        assert actual == saved


def test_observer_holds_require_the_matching_recheck_and_keep_assignment_counters():
    rules = topology.read_rules(MODEL / "transitions.tsv")
    state = topology.State
    for policy in topology.POLICIES:
        graph = topology.expand(rules, "observer", policy)
        assert state("ManualReview") in graph[state("Blocked")]
        assert state("ManualReview") in graph[state("Integrating")]
        for phase in ("Ready", "Starting", "Review"):
            source = state(phase)
            wait = state(phase + "Accounting")
            held = state(phase + "BudgetReview")
            assert {wait, held} <= graph[source].keys()
            assert set(graph[wait]) == {source, held}
            assert set(graph[held]) == ({source} if policy == "assisted" else set())
    assert state("StartingBudgetReview") not in topology.expand(rules, "count", "normal")


def test_saved_submission_replay_preserves_both_counters_and_all_provider_outcomes():
    rules = topology.read_rules(MODEL / "transitions.tsv")
    for mode in ("observer", "count"):
        graph = topology.expand(rules, mode, "automatic")
        source = topology.State("ApplyingAnswer")
        assert {s.phase for s in graph[source]} == {
            "ApplyingAnswer", "Ready", "AnsweredReady", "Waiting", "Blocked",
            "Holding", "UserAction", "Abandoned",
        }
        for index in graph[source][source]:
            step = topology.State("ApplyingAnswer", 1, 0)
            assert rules[index - 1].apply(step) == step


@pytest.mark.parametrize("failure", ["deferred", "declined", "timeout"])
def test_manual_preparation_failure_retains_the_offer_for_review(tmp_path, monkeypatch, failure):
    import asyncio
    from unittest.mock import AsyncMock

    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired controller check")
    monkeypatch.syspath_prepend(str(HARNESS / "src"))
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.engine import CodexDeferred, Harness, PreparationDeclined

    receipts = DispatchReceipts(tmp_path)
    event = ("ready", "item", "revision")
    assert receipts.start(event)
    harness = Harness(None, None, None, lambda *a, **kw: None, receipts=receipts, manual_recovery=True)
    error = {"deferred": CodexDeferred, "declined": PreparationDeclined, "timeout": TimeoutError}[failure]
    harness.fill = AsyncMock(side_effect=error("review this offer"))
    asyncio.run(harness.prepare_item(event, False))
    assert receipts.manual_interventions() == [(*event, "review this offer")]
    assert not receipts.recheck_native_preparation("item", "revision", "review this offer")
    rules = topology.read_rules(MODEL / "transitions.tsv")
    assert any(r.source == "Starting" and r.target == "ManualReview"
               and r.implementation == "Harness.prepare_item" for r in rules)


def test_budget_recheck_command_requires_current_clearance(tmp_path, monkeypatch, capsys):
    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired controller check")
    monkeypatch.syspath_prepend(str(HARNESS / "src"))
    from backlog_harness import cli
    from backlog_harness.dispatch_receipts import DispatchReceipts

    receipts = DispatchReceipts.for_named_recovery(tmp_path, True)
    event = ("ready", "item", "revision")
    reason = "Budget held for item: missing_admission"
    assert receipts.start(event)
    receipts.manual_intervention(event, reason)
    monkeypatch.setattr(cli, "load_config", lambda _: {"state": str(tmp_path), "evidence_dispatch": True})
    monkeypatch.setattr(sys, "argv", ["controller", "--config", "unused", "--recheck-recovery", "item"])
    monkeypatch.setattr(cli.Agents, "item_budget_hold_reason", lambda self, item: reason)
    with pytest.raises(SystemExit) as refusal:
        cli.main()
    assert refusal.value.code == 2 and reason in capsys.readouterr().err
    assert receipts.manual_interventions() == [(*event, reason)]
    monkeypatch.setattr(cli.Agents, "item_budget_hold_reason", lambda self, item: None)
    cli.main()
    assert not receipts.manual_interventions()


def test_unverified_offer_waits_for_a_different_ready_revision(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    if not (HARNESS / "src").is_dir():
        pytest.skip("Set HARNESS_SOURCE to run the paired controller check")
    monkeypatch.syspath_prepend(str(HARNESS / "src"))
    from backlog_harness.dispatch_receipts import DispatchReceipts
    from backlog_harness.engine import Harness

    old = ("ready", "item", "old")
    new = ("ready", "item", "new")
    receipts = DispatchReceipts(tmp_path)
    provider = SimpleNamespace(dispatch_events=AsyncMock(return_value=[old]))
    access = SimpleNamespace(ready=AsyncMock())
    harness = Harness(access, None, None, lambda *a, **kw: None, receipts=receipts,
                      manual_recovery=True, work_item_provider=provider)

    async def exercise():
        assert receipts.start(old)
        await harness.prepare_item(old, False)
        access.ready.assert_not_awaited()
        assert receipts.manual_interventions()[0][:3] == old
        harness.prepare_item = AsyncMock()
        await harness.evidence_cycle()
        harness.prepare_item.assert_not_awaited()
        provider.dispatch_events.return_value = [new]
        await harness.evidence_cycle()
        await asyncio.gather(*harness.preparing.values())
        harness.prepare_item.assert_awaited_once_with(new, False)

    asyncio.run(exercise())
    rules = topology.read_rules(MODEL / "transitions.tsv")
    graph = topology.expand(rules, "observer", "automatic")
    hold = topology.State("UnverifiedOffer")
    assert hold in graph[topology.State("Starting")]
    assert set(graph[hold]) == {hold, topology.State("Ready")}
