"""Check that a registered admission ledger can prove only its own closed item.

Copyright (c) 2026 Martin.Bechard@DevConsult.ca
AI attribution: Generated with AI assistance.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from codex_backlog import analytics, dashboard, operational_usage, transparency, usage as usage_module
from codex_backlog.item_budget import build_report, collect_report, evaluate
from codex_backlog.item_usage import ItemUsageCollector
from codex_backlog.provider import item_budget_scope_revision, project_item_budget, revision
from codex_backlog.spending_monitor import phase_forecast
from test_dashboard import evidence, request, running
from test_execution_usage import event, totals, turn, usage
from test_item_usage import data, record
from test_usage import write_app_log


INVOCATION = "a" * 32
APPROVAL = "approval"
WINDOW = "trial"


def write_json(path, value):
    path.write_text(json.dumps(value))


@pytest.fixture
def admitted(data, tmp_path):
    data.thread("root", [*turn(), usage(totals()), event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 120)])
    data.app["invocations"][0]["invocation_id"] = INVOCATION
    rows = [record(invocation=INVOCATION)]
    source = {"records": rows, "sources": [{"result": "success"}, {"result": "partial"}]}
    text = "# Accounting\n\n## Summary\n\nAccount for the delivery.\n\n## Requirements\n\nRead admissions.\n\n## Acceptance Criteria\n\nMeasure the closed item.\n"
    scope = item_budget_scope_revision(text)
    approval = {"version": 1, "approval_id": APPROVAL, "requestor": "Owner",
                "approval_reference": "Trial approval", "approved_at": "1970-01-01",
                "scope": "Accounting", "scope_revision": scope, "cap_usd": 8}
    forecast = {"version": 1, "approval_id": APPROVAL, "phase": "handoff", "trigger": "handoff",
                "estimated_cost_to_finish_usd": 0, "forecast_at": "1970-01-01T00:03:00Z", "rationale": "Closed"}
    text += f"\n## Item Budget Approval\n\n```json\n{json.dumps(approval)}\n```\n"
    text += f"\n## Item Budget Economic Summary\n\n```json\n{json.dumps(forecast)}\n```\n"
    canonical_path = "backlog/defect-backlog/item.md"
    item = {"item_id": "item", "stored_state": "Awaiting acceptance", "delivery_satisfied": True,
            "item_budget": project_item_budget(text, "Awaiting acceptance"),
            "path": canonical_path, "revision": revision(canonical_path, text.encode())}
    assert item["item_budget"]["status"] == "approved"
    ops = tmp_path / ".agent-ops"
    deployment = ops / "agentic-harness-fixture" / "deployment.json"
    deployment.parent.mkdir(parents=True)
    ledger = ops / "harness-verification" / "item-budget-current.json"
    receipts = ledger.parent / "spending-admissions"
    receipts.mkdir(parents=True)
    receipt_path = receipts / f"{INVOCATION}.json"
    receipt = {"invocation_id": INVOCATION, "repository": str(tmp_path), "item_id": "item", "window_id": WINDOW,
               "approval_id": APPROVAL, "version": 2, "folder": str(ledger.parent / "run" / INVOCATION),
               "admitted_at": 99, "bootstrap_deadline": 124}
    write_json(receipt_path, receipt)
    write_json(deployment, {"item_budget_ledger": str(ledger), "source_state": str(ledger.parent / "run")})
    identity = hashlib.sha256(json.dumps(["item", APPROVAL, WINDOW]).encode()).hexdigest()
    window = {"window_id": WINDOW, "item_id": "item", "approval_id": APPROVAL, "review_id": APPROVAL,
              "canonical_path": canonical_path, "canonical_revision": item["revision"],
              "cost_usd": .000224, "observed_at": 130, "pending_children": None,
              "terms": {"approved_at": 0, "limit_usd": 8, "prior_history": {"scope_revision": scope}},
              "budget": {"approval_id": APPROVAL, "telemetry_coverage": "complete", "cap_usd": 8, "spent_usd": .000224},
              "priced_turns": {json.dumps([INVOCATION, "root", "turn"]): {"samples": 1, "cost_usd": .000224}}}
    for field in ("admitted", "covered", "retained_receipts", "covered_receipts", "ever_covered"):
        window[field] = [INVOCATION]
    registry = {"repository": str(tmp_path), "items": {"item": identity}, "windows": {identity: window}}
    write_json(ledger, registry)
    return item, source, window, registry, ledger, receipt, receipt_path, deployment


def collect(data, item, source, runtime=None, *, verify=True):
    collector = ItemUsageCollector(data.root, repository=data.root, directory=data.root / "analytics",
                                   verify_admissions=verify)
    rows = collector.collect([item, {"item_id": "other"}], source, data.app, runtime)
    return rows, collector.turn_records()


@pytest.mark.parametrize("discovery", ["deployment", "registration", "both"])
def test_complete_item_is_independent_of_other_history(admitted, data, discovery):
    item, source, _, _, ledger, _, receipt_path, deployment = admitted
    if discovery != "deployment":
        directory = deployment.parents[1] / "standalone-usage-sources"
        directory.mkdir()
        # Match the same canonical state used by the receipt and historical deployment.
        state = json.loads(receipt_path.read_text())["folder"]
        state = Path(state).parent
        state.mkdir()
        write_json(directory / "fixture.json", {
            "version": 1, "repository": str(directory.parents[1]),
            "state": str(state), "item_budget_ledger": str(ledger),
        })
        if discovery == "registration":
            deployment.unlink()
    baseline = collect(data, item, source, verify=False)[0][0]
    rows, turns = collect(data, item, source)
    row, other = rows
    assert (row["history_coverage"], row["measurement_status"], row["cost_status"], row["gaps"]) == (
        "complete", "measured", "estimated", [])
    assert (row["tokens"], row["cost_usd"], row["turn_count"], row["execution_count"]) == (
        baseline["tokens"], baseline["cost_usd"], 1, 1)
    assert len(turns) == 1
    assert other["history_coverage"] == "partial"
    report = build_report([item], rows, turns, timezone_name="America/Toronto",
                          now=datetime(1970, 1, 3, tzinfo=timezone.utc))
    assert report["items"][0]["history_coverage"] == row["history_coverage"]
    assert report["items"][0]["telemetry_coverage"] == "complete"


def test_terminal_monitor_budget_preserves_reconciled_history(admitted, data):
    item, source, window, registry, ledger, *_ = admitted
    item["stored_state"] = "Completed"
    item["completed_at"] = "1970-01-02T00:00:00Z"
    item["item_budget"]["terminal_exempt"] = True
    window["budget"] = evaluate(item, {"cost_usd": window["cost_usd"]}, [])
    assert window["budget"]["status"] == "terminal_exempt"
    write_json(ledger, registry)
    rows, turns = collect(data, item, source)
    report = build_report([item], rows, turns, timezone_name="America/Toronto",
                          now=datetime(1970, 1, 3, tzinfo=timezone.utc))
    assert report["items"][0]["history_coverage"] == "complete"
    assert report["completed_full_lifecycle_last_7_local_days"][0]["telemetry_coverage"] == "complete"
    window["hold"] = "incomplete_invocation_coverage"
    write_json(ledger, registry)
    assert collect(data, item, source)[0][0]["history_coverage"] == "partial"


def test_dashboard_uses_private_canonical_item_for_coverage(admitted, data, monkeypatch):
    item, source, *_ = admitted

    def backlog(repo, states):
        raw = evidence(repo, states)
        return {**raw, "items": [item], "executions": [], "coverage": {}}

    monkeypatch.setattr(usage_module, "build_usage_projection", lambda *args: source)
    monkeypatch.setitem(dashboard._APP_USAGE_COLLECTORS, str(data.root),
                        SimpleNamespace(collect=lambda: data.app))
    directory = data.root / "analytics"
    monkeypatch.setitem(dashboard._ITEM_USAGE_COLLECTORS, (str(data.root), str(directory)),
                        ItemUsageCollector(data.root, repository=data.root, directory=directory,
                                           verify_admissions=True))
    direct = dashboard.dashboard_snapshot(data.root, [], directory, backlog)
    with running(data.root, backlog) as port:
        code, _, payload = request(port)
    assert code == 200
    for snapshot in (direct, json.loads(payload)):
        assert snapshot["item_usage"][0]["history_coverage"] == "complete"
        assert "path" not in snapshot["items"][0]


@pytest.mark.parametrize("receipt_change", ["substitute", "remove"])
def test_registered_usage_projections_revalidate_receipts_after_restart(
    receipt_change, admitted, data, monkeypatch,
):
    item, _, window, _, ledger, receipt, receipt_path, deployment = admitted
    root = data.root
    analytics_dir = root / "analytics"
    folder = Path(receipt["folder"])
    state = folder.parent
    folder.mkdir(parents=True)
    deployment.unlink()
    registry = root / ".agent-ops/standalone-usage-sources"
    registry.mkdir()
    write_json(registry / "trial.json", {
        "version": 1, "repository": str(root), "state": str(state),
        "item_budget_ledger": str(ledger),
    })
    config = root / "trial-config.json"
    write_json(config, {"project": str(root), "state": str(state)})
    write_json(folder / "request.json", {
        "role": "development", "item": {"id": "item"}, "model": "gpt-6.1-sol",
    })
    write_app_log(folder / "output.log", [
        {"event": "thread_started", "thread": "root", "ephemeral": False},
        {"method": "turn/started", "payload": {
            "threadId": "root", "turn": {"id": "turn", "startedAt": 100},
        }},
        {"method": "thread/tokenUsage/updated", "payload": {
            "threadId": "root", "turnId": "turn", "tokenUsage": {"total": {
                "inputTokens": 100, "cachedInputTokens": 40, "outputTokens": 10,
                "reasoningOutputTokens": 3, "cacheWriteInputTokens": 0,
            }},
        }},
        {"method": "turn/completed", "payload": {
            "threadId": "root", "turn": {"id": "turn", "completedAt": 120},
        }},
    ])
    # A historical deployment with an unreadable log leaves a project-wide gap.
    write_json(deployment.parent / "config-retained.json", {"project": str(root)})
    (deployment.parent / "controller-start.log").write_text("{invalid}\n")

    def backlog(repo, states, **kwargs):
        raw = evidence(repo, states)
        return {**raw, "items": [dict(item), {"item_id": "other", "stored_state": "Completed"}],
                "executions": [], "coverage": {}}

    monkeypatch.setattr(analytics, "collect_snapshot", backlog)
    monkeypatch.setenv("CODEX_HOME", str(root))

    def restart_dashboard():
        monkeypatch.setattr(dashboard, "_APP_USAGE_COLLECTORS", {})
        monkeypatch.setattr(dashboard, "_ITEM_USAGE_COLLECTORS", {})
        monkeypatch.setattr(dashboard, "_EXECUTION_USAGE_COLLECTORS", {})

    def observe(*, proven, previous=None):
        snapshot = dashboard.dashboard_snapshot(
            root, [], analytics_dir, backlog, previous_usage=previous,
        )
        report = collect_report(
            root, analytics_dir, timezone_name="America/Toronto", codex_home=root,
            now=datetime(1970, 1, 3, tzinfo=timezone.utc), harness_configs=[config],
        )
        row, other = snapshot["item_usage"]
        projection, other_projection = report["items"]
        assert other["history_coverage"] == other_projection["history_coverage"] == "partial"
        budget = snapshot["items"][0]["budget_economics"]
        assert {key: projection[key] for key in budget} == budget
        coverage = "complete" if proven else "partial"
        assert row["history_coverage"] == projection["history_coverage"] == coverage
        assert budget["spent_usd"] == pytest.approx(window["cost_usd"])
        if proven:
            assert row["cost_status"] == "estimated"
            assert budget["telemetry_coverage"] == "complete"
            assert budget["remaining_usd"] == pytest.approx(budget["cap_usd"] - window["cost_usd"])
        else:
            assert row["cost_status"] == "partial"
            assert budget["telemetry_coverage"] == "unknown"
            assert budget["remaining_usd"] is None
        assert (row["tokens"], row["turn_count"], row["execution_count"]) == (110, 1, 1)
        assert len(snapshot["usage"]["records"]) == 1
        historical, = [source for source in snapshot["usage"]["sources"]
                       if source["label"].endswith(deployment.parent.name)]
        assert historical["result"] == "partial"
        assert historical["unreadable_records"] == 1
        assert snapshot["usage"]["windows"]["all"]["coverage"]["complete_population"] is False
        configured_source, = report["standalone_harness_sources"]
        assert configured_source["result"] == "success"
        assert configured_source["retained_logs"] == 1
        weekly = report["prior_7_local_days"]
        assert weekly["item_attribution_and_pricing_coverage"] == "unknown"
        assert sum(day["turn_count"] for day in weekly["days"]) == 1
        assert weekly["spend_usd"] == pytest.approx(window["cost_usd"])
        return snapshot["usage"]

    restart_dashboard()
    observe(proven=True)
    restart_dashboard()
    previous = observe(proven=True)

    original = receipt_path.read_bytes()
    if receipt_change == "substitute":
        write_json(receipt_path, {**receipt, "approval_id": "different-approval"})
    else:
        receipt_path.unlink()
    try:
        previous = observe(proven=False, previous=previous)
    finally:
        receipt_path.write_bytes(original)
    observe(proven=True, previous=previous)


@pytest.mark.parametrize("case", [
    "verified", "all_sources_complete", "missing", "approval", "cost", "receipts",
    "integration", "nonzero", "boolean", "stale", "before_last_turn", "future", "naive",
    "undelivered", "missing_history", "conflicting_history", "missing_review_state",
    "review_required", "contradictory_budget", "single_receipt", "resumed", "partial",
    "cap_exhausted", "terminal",
])
def test_dashboard_and_report_project_only_verified_handoff(
    case, admitted, data, monkeypatch,
):
    item, source, window, registry, ledger, receipt, receipt_path, _ = admitted
    item["acceptance"] = {"delivered_at": "1970-01-01T00:02:05Z"}
    item["item_budget"]["economics"].update(
        phase="intake", forecast_at="1970-01-01T00:01:30Z",
        estimated_cost_to_finish_usd=7,
    )
    merge = "b" * 32
    merge_folder = Path(receipt["folder"]).with_name(merge)
    merged = {**receipt, "invocation_id": merge, "folder": str(merge_folder),
              "admitted_at": 121, "bootstrap_deadline": 146}
    write_json(receipt_path.with_name(f"{merge}.json"), merged)
    for admitted_receipt, role in [(receipt, "development"), (merged, "merge")]:
        folder = Path(admitted_receipt["folder"])
        folder.mkdir(parents=True)
        write_json(folder / "request.json", {"role": role})
        write_json(folder / "result.json", {"status": "success", "transient": False, "detail": ""})
    (Path(receipt["folder"]) / "worker-exit").write_text("0\n")
    (merge_folder.parent / "activities.jsonl").write_text(json.dumps({
        "event": "agent_exited", "exit_code": 0, "role": "merge", "item": "item", "invocation": merge,
    }) + "\n")
    data.thread("merge-root", [
        *turn(at=121), usage(totals(), at=122),
        event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 124),
    ], created=121)
    data.app["invocations"].append({
        "invocation_id": merge, "item_id": "item", "threads": ["merge-root"],
        "fresh_threads": ["merge-root"], "turns": [["merge-root", "turn"]],
    })
    source["records"].append(record(thread="merge-root", invocation=merge, start=121, end=124))
    for field in ("admitted", "covered", "retained_receipts", "covered_receipts", "ever_covered"):
        window[field].append(merge)
    window["priced_turns"][json.dumps([merge, "merge-root", "turn"])] = {"samples": 1, "cost_usd": .000224}
    window["cost_usd"] = .000448
    # The fixture spend crosses the threshold and exceeds the cap only in the exhausted case.
    cap = .0004 if case == "cap_exhausted" else .001
    item["item_budget"]["approval"]["cap_usd"] = cap
    window["terms"]["limit_usd"] = cap
    measured = {"cost_status": "estimated", "cost_usd": window["cost_usd"]}
    forecast = phase_forecast({"automatic_forecast": {"approval_id": APPROVAL, "integration_usd": .0001}},
                              item["item_budget"]["approval"], item, [receipt, merged], {}, measured, 130)
    assert forecast["phase"] == "handoff"
    forecast_item = {**item, "item_budget": {**item["item_budget"], "economics": forecast}}
    window["budget"] = evaluate(forecast_item, measured)
    window["economic_review_since"] = 130 if case == "cap_exhausted" else None
    window["phase_forecast"] = forecast
    changes = {
        "approval": {"approval_id": "old"}, "cost": {"spent_usd": .000225},
        "receipts": {"receipts": [INVOCATION, "c" * 32]}, "integration": {"phase": "integration"},
        "nonzero": {"estimated_cost_to_finish_usd": .00001},
        "boolean": {"estimated_cost_to_finish_usd": False},
        "stale": {"forecast_at": "1970-01-01T00:02:04Z"},
        "future": {"forecast_at": "1970-01-01T00:02:11Z"},
        "naive": {"forecast_at": "1970-01-01T00:02:10"},
    }
    forecast.update(changes.get(case, {}))
    if case == "missing":
        del window["phase_forecast"]
    elif case == "all_sources_complete":
        source["sources"] = [{"result": "success"}]
    elif case == "undelivered":
        item["delivery_satisfied"] = False
    elif case == "before_last_turn":
        item["acceptance"]["delivered_at"] = "1970-01-01T00:01:50Z"
        forecast["forecast_at"] = "1970-01-01T00:01:59Z"
    elif case == "missing_review_state":
        del window["economic_review_since"]
    elif case == "contradictory_budget":
        window["budget"].update(admission_allowed=False, reason="explicit_budget_review_required")
    elif case == "review_required":
        window["economic_review_since"] = 129
    elif case == "resumed":
        item["resumption"] = {"recorded_at": "1970-01-01T00:02:11Z"}
    elif case == "partial":
        window["retained_receipts"] = []
    elif case == "single_receipt":
        receipt_path.with_name(f"{merge}.json").unlink()
        source["records"].pop()
        data.app["invocations"].pop()
        window["priced_turns"].pop(json.dumps([merge, "merge-root", "turn"]))
        for field in ("admitted", "covered", "retained_receipts", "covered_receipts", "ever_covered"):
            window[field].remove(merge)
        forecast.update(receipts=[INVOCATION], spent_usd=.000224)
        window["cost_usd"] = window["budget"]["spent_usd"] = .000224
    elif case == "terminal":
        item["stored_state"] = "Completed"
        item["item_budget"]["terminal_exempt"] = True
        window["budget"] = evaluate(item, {"cost_usd": window["cost_usd"]})
    if case != "missing_history":
        window["phase_history"] = [{**forecast, "spent_usd": 1}] if case == "conflicting_history" else [forecast]
    write_json(ledger, registry)

    def backlog(repo, states):
        raw = evidence(repo, states)
        return {**raw, "items": [item], "executions": [], "coverage": {}}

    monkeypatch.setattr(usage_module, "build_usage_projection", lambda *args: source)
    monkeypatch.setitem(dashboard._APP_USAGE_COLLECTORS, str(data.root),
                        SimpleNamespace(collect=lambda: data.app))
    directory = data.root / "analytics"
    collector = ItemUsageCollector(data.root, repository=data.root, directory=directory,
                                   verify_admissions=True)
    monkeypatch.setitem(dashboard._ITEM_USAGE_COLLECTORS, (str(data.root), str(directory)), collector)
    snapshot = dashboard.dashboard_snapshot(data.root, [], directory, backlog)
    projected = snapshot["items"][0]["budget_economics"]
    assert projected["spent_usd"] == pytest.approx(window["cost_usd"])
    if case in {"verified", "all_sources_complete"}:
        assert projected["cost_to_finish_usd"] == 0
        assert projected["reforecast_triggers"] == []
        assert projected["admission_allowed"] is False
    elif case == "cap_exhausted":
        assert projected["cost_to_finish_usd"] == 7
        assert "cap_exhausted" in projected["reforecast_triggers"]
        assert projected["admission_allowed"] is False
    elif case == "terminal":
        assert projected["status"] == "terminal_exempt"
        assert projected["cost_to_finish_usd"] is None
    else:
        assert projected["cost_to_finish_usd"] == 7
        assert projected["status"] == "held"
    # Exercise the report entry point while supplying local fixture inputs for
    # the upstream runtime collectors.
    monkeypatch.setattr(analytics, "collect_snapshot", lambda repo, states, **kw: backlog(repo, states))
    monkeypatch.setattr(transparency, "transparency_snapshot", lambda *args: {})
    monkeypatch.setattr(usage_module, "AppServerUsageCollector",
                        lambda *args, **kwargs: SimpleNamespace(collect=lambda: {**data.app, "sources": []}))
    monkeypatch.setattr(operational_usage, "OperationalUsageCollector",
                        lambda *args, **kwargs: SimpleNamespace(
                            collect=lambda **inputs: {}, item_records=lambda: [],
                        ))
    report = collect_report(data.root, directory, timezone_name="America/Toronto", codex_home=data.root)
    assert {field: report["items"][0][field] for field in projected} == projected
    baseline = evaluate(item, snapshot["item_usage"][0], collector.turn_records())
    assert projected["admission_allowed"] == baseline["admission_allowed"]
    if case in {"verified", "all_sources_complete"}:
        assert "spend_threshold" in baseline["reforecast_triggers"]
    assert item["item_budget"]["economics"]["estimated_cost_to_finish_usd"] == 7


@pytest.mark.parametrize("case", [
    "wrong_project", "wrong_item", "wrong_window", "wrong_approval", "invalid_approval", "wrong_revision",
    "missing", "wrong_receipt_version", "wrong_receipt_approval", "extra_receipt", "duplicate_receipt",
    "wrong_samples", "wrong_cost", "wrong_turn", "duplicate_turn", "unreconciled", "invalid_json",
    "partial_turn", "ambiguous_turn", "active", "extra_execution", "relative", "symlink", "outside",
    "duplicate_window", "duplicate_ledger", "unfinished", "wrong_receipt_folder", "lost_coverage",
])
def test_unverified_evidence_preserves_partial_history(case, admitted, data):
    item, source, window, registry, ledger, receipt, receipt_path, deployment = admitted
    runtime = None
    price_key = next(iter(window["priced_turns"]))
    if case == "wrong_project":
        registry["repository"] = str(data.root / "other")
    elif case == "wrong_item":
        window["item_id"] = "other"
    elif case == "wrong_window":
        window["window_id"] = "second"
    elif case == "wrong_approval":
        window["approval_id"] = "stale"
    elif case == "invalid_approval":
        item["item_budget"]["status"] = "invalid"
    elif case == "wrong_revision":
        window["canonical_revision"] = "0" * 64
    elif case == "missing":
        receipt_path.unlink()
    elif case == "wrong_receipt_version":
        write_json(receipt_path, {**receipt, "version": 1})
    elif case == "wrong_receipt_approval":
        write_json(receipt_path, {**receipt, "approval_id": "previous"})
    elif case == "wrong_receipt_folder":
        write_json(receipt_path, {**receipt, "folder": str(ledger.parent / "unrelated" / INVOCATION)})
    elif case == "lost_coverage":
        window["ever_covered"].append("b" * 32)
    elif case == "extra_receipt":
        extra = "b" * 32
        write_json(receipt_path.with_name(f"{extra}.json"), {**receipt, "invocation_id": extra})
    elif case == "duplicate_receipt":
        window["covered_receipts"].append(INVOCATION)
    elif case == "wrong_samples":
        window["priced_turns"][price_key]["samples"] = 2
    elif case == "wrong_cost":
        window["priced_turns"][price_key]["cost_usd"] = .000225
    elif case == "wrong_turn":
        window["priced_turns"][json.dumps([INVOCATION, "root", "other"])] = window["priced_turns"].pop(price_key)
    elif case == "duplicate_turn":
        window["priced_turns"][" " + price_key] = window["priced_turns"][price_key]
    elif case == "unreconciled":
        window["budget"]["telemetry_coverage"] = "unknown"
    elif case == "partial_turn":
        source["records"].append(record(thread="missing", turn_id="missing", invocation=INVOCATION))
    elif case == "ambiguous_turn":
        source["records"][0]["measurement_status"] = "ambiguous"
    elif case == "active":
        runtime = {"agents": [{"id": INVOCATION, "item": "item", "started_at": 100}], "heartbeat": 121}
    elif case == "extra_execution":
        data.app["invocations"].append({"invocation_id": "extra", "item_id": "item"})
    elif case == "relative":
        write_json(deployment, {"item_budget_ledger": str(ledger.relative_to(data.root))})
    elif case == "symlink":
        redirected = deployment.parent / ledger.name
        redirected.symlink_to(ledger)
        write_json(deployment, {"item_budget_ledger": str(redirected)})
    elif case == "outside":
        outside = data.root / ledger.name
        write_json(outside, registry)
        write_json(deployment, {"item_budget_ledger": str(outside)})
    elif case == "duplicate_window":
        registry["windows"]["second"] = window
    elif case == "duplicate_ledger":
        second_deployment = deployment.parent.with_name("agentic-harness-second") / deployment.name
        second_deployment.parent.mkdir()
        second_ledger = ledger.parent / "second" / ledger.name
        second_ledger.parent.mkdir()
        write_json(second_ledger, registry)
        write_json(second_deployment, {"item_budget_ledger": str(second_ledger)})
    elif case == "unfinished":
        item["stored_state"] = "Ready"
    write_json(ledger, registry)
    if case == "invalid_json":
        ledger.write_text('{"windows": {}, "windows": {}}')
    row = collect(data, item, source, runtime)[0][0]
    assert row["history_coverage"] == "partial"
    assert "incomplete_history_sources" in row["gaps"]
