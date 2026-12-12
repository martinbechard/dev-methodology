"""Production monitor uses admission identity, native usage and durable holds."""

import hashlib
import json
from datetime import datetime, timezone

import pytest
from codex_backlog.dashboard import dashboard_snapshot
from codex_backlog.item_budget import collect_report
from codex_backlog.provider import item_budget_scope_revision
from codex_backlog.spending_monitor import SpendingMonitor, WindowUsage, decide
from codex_backlog.usage import AppServerUsageCollector, USAGE_SOURCE_REGISTRY
from test_execution_usage import Fixture, event, totals, turn, usage


def approval(**changes):
    return {
        "window_id": "window",
        "review_id": "approval",
        "approved_at": 90,
        "limit_usd": 5,
        "approval_reference": "explicit test approval",
        "prior_history": {"status": "none"},
        **changes,
    }


def measured(cost=1, **changes):
    return {"cost_usd": cost, "cost_status": "estimated", "gaps": [], **changes}


def receipt(**changes):
    return {
        "invocation_id": "a" * 32,
        "admitted_at": 100,
        "bootstrap_deadline": 125,
        **changes,
    }


def test_limits_hold_across_reviews_and_old_review_cannot_reopen():
    prior = decide(
        approval(), measured(5.1), {"a" * 32}, 0, True, [receipt()], None, 110
    )
    assert prior["hold"] == "checkpoint_reached"
    assert (
        decide(approval(), measured(4), set(), 0, True, [receipt()], prior, 111)[
            "cost_usd"
        ]
        == 5.1
    )
    larger = approval(size="big", limit_usd=50, review_id="review-2")
    second = decide(larger, measured(5.1), {"a" * 32}, 0, True, [receipt()], prior, 112)
    assert second["hold"] is None
    with pytest.raises(ValueError, match="old review"):
        decide(approval(), measured(5.1), set(), 0, True, [receipt()], second, 113)
    with pytest.raises(ValueError, match="approval"):
        decide(
            approval(limit_usd=0), measured(), set(), 0, True, [receipt()], None, 110
        )


@pytest.mark.parametrize(
    "gap", ["missing_execution_thread_binding", "native_root_not_indexed"]
)
def test_bootstrap_is_finite_and_never_marks_usage_complete(gap):
    row = measured(None, cost_status="unavailable", gaps=[gap])
    state = decide(approval(), row, set(), 125, True, [receipt()], None, 101)
    assert (
        state["hold"] is None
        and not state["bootstrap_allowed"]
        and state["cost_usd"] == 0
    )
    held = decide(approval(), row, set(), 125, True, [receipt()], state, 126)
    assert held["hold"] == "incomplete_invocation_coverage"
    assert decide(
        approval(), measured(0.1), {"a" * 32}, 0, True, [receipt()], held, 127
    )["hold"]


@pytest.mark.parametrize(
    "row,healthy",
    [
        (
            measured(
                None, cost_status="partial", gaps=["incomplete_pricing_telemetry"]
            ),
            True,
        ),
        (
            measured(0.1, cost_status="partial", gaps=["unobserved_descendant_usage"]),
            True,
        ),
        (measured(), False),
        (
            measured(
                None, cost_status="unavailable", gaps=["linked_usage_unavailable"]
            ),
            True,
        ),
    ],
)
def test_unknown_cost_or_failed_source_cannot_use_startup_grace(row, healthy):
    assert decide(approval(), row, set(), 125, healthy, [receipt()], None, 101)["hold"]


def setup_monitor(tmp_path, monkeypatch):
    clock = [102.0]
    monkeypatch.setattr("codex_backlog.spending_monitor.time.time", lambda: clock[0])
    project = tmp_path / "project"
    project.mkdir()
    backlog = project / "backlog/feature-backlog"
    backlog.mkdir(parents=True)
    base = """# Item

Status: Running
Type: Feature
Provider: file
Work Item ID: item

## Requirements

- Do the bounded work.

## Acceptance Criteria

- The bounded work passes.
"""
    scope = item_budget_scope_revision(base)
    (backlog / "item.md").write_text(base + f"""

## Item Budget Approval

```json
{{"version":1,"approval_id":"approval","requestor":"Test User","approval_reference":"test approval","approved_at":"1970-01-01T00:01:30+00:00","scope":"bounded test","scope_revision":"{scope}","cap_usd":5}}
```

## Item Budget Economic Summary

```json
{{"version":1,"approval_id":"approval","phase":"Implementation","forecast_at":"1970-01-01T00:01:30+00:00","estimated_cost_to_finish_usd":1,"trigger":"initial","rationale":"test forecast"}}
```
""")
    directory = project / ".agent-ops/budget"
    directory.mkdir(parents=True)
    state = project / ".agent-ops/run"
    state.mkdir()
    home = tmp_path / "codex"
    home.mkdir()
    native = Fixture(home)
    policy = directory / "policy.json"
    policy.write_text(
        json.dumps(
            {"version": 2, "repository": str(project), "items": {"item": {"window_id": "window"}}}
        )
    )
    monitor = SpendingMonitor(policy, directory / "spending.json", state, home)
    return monitor, native, clock


def admit(monitor, native):
    identity = "a" * 32
    folder = monitor.state / identity
    folder.mkdir()
    (folder / "request.json").write_text(
        json.dumps({"role": "access", "target_item": "item"})
    )
    row = receipt(
        version=2,
        repository=str(monitor.state.parents[1]),
        item_id="item",
        window_id="window",
        approval_id="approval",
        folder=str(folder),
    )
    (monitor.admissions / (identity + ".json")).write_text(json.dumps(row))
    return folder


def report(folder, native):
    native.thread("root", [*turn(), usage(totals())])
    events = [
        {"event": "thread_started", "thread": "root", "ephemeral": False},
        {
            "method": "turn/started",
            "payload": {"threadId": "root", "turn": {"id": "turn", "startedAt": 100}},
        },
        {
            "method": "thread/tokenUsage/updated",
            "payload": {
                "threadId": "root",
                "turnId": "turn",
                "tokenUsage": {
                    "total": {
                        "inputTokens": 100,
                        "cachedInputTokens": 40,
                        "cacheWriteInputTokens": 0,
                        "outputTokens": 10,
                        "reasoningOutputTokens": 3,
                    }
                },
            },
        },
        {
            "method": "turn/completed",
            "payload": {
                "threadId": "root",
                "turn": {
                    "id": "turn",
                    "startedAt": 100,
                    "completedAt": 101,
                    "durationMs": 1000,
                    "status": "completed",
                },
            },
        },
    ]
    (folder / "output.log").write_text(
        "".join(json.dumps(row) + "\n" for row in events)
    )


def enable_registration(monitor):
    project = monitor.state.parents[1]
    config = project / "standalone.json"
    config.write_text(json.dumps({"project": str(project), "state": str(monitor.state),
                                  "private_config_value": "not retained"}))
    policy = json.loads(monitor.policy_path.read_text())
    policy["harness_config"] = str(config)
    monitor.policy_path.write_text(json.dumps(policy))
    return project, config


def test_registered_sources_do_not_expand_an_admission_window(tmp_path, monkeypatch):
    monitor, native, _ = setup_monitor(tmp_path, monkeypatch)
    project, _ = enable_registration(monitor)
    monitor.tick()
    folder = admit(monitor, native)
    report(folder, native)
    native.append("root", [event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 101)])
    assert AppServerUsageCollector(project).collect()["records"]
    # An unrelated window has no receipts for this invocation.
    window = WindowUsage(project, tmp_path / "other", native.root)
    assert not window.collect()["records"]


def test_registration_reaches_dashboard_and_daily_report_before_controller_launch(tmp_path, monkeypatch):
    monitor, native, _ = setup_monitor(tmp_path, monkeypatch)
    project, config = enable_registration(monitor)
    app = AppServerUsageCollector(project)
    assert not app.collect()["sources"]
    monitor.tick()
    registry = project / ".agent-ops" / USAGE_SOURCE_REGISTRY
    registration, = registry.glob("*.json")
    assert json.loads(registration.read_text()) == {
        "version": 1, "repository": str(project), "state": str(monitor.state),
        "item_budget_ledger": str(monitor.ledger_path),
    }
    before = app.collect()
    assert not before["records"]
    assert before["sources"][0]["result"] == "success"
    assert before["sources"][0]["deployment_status"] is None

    folder = admit(monitor, native)
    report(folder, native)
    native.append("root", [event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 101)])
    records = app.collect()["records"]
    assert len(records) == 1 and records[0]["item_id"] == "item"
    assert records[0]["usage"]["input_tokens"] == 100
    assert app.collect()["records"] == records
    snapshot = dashboard_snapshot(project, [], tmp_path / "dashboard")
    assert snapshot["usage"]["windows"]["all"]["totals"]["total_tokens"] == 110
    restarted = SpendingMonitor(monitor.policy_path, monitor.gate_path, monitor.state, native.root)
    original_inode = registration.stat().st_ino
    restarted.tick()
    assert list(registry.glob("*.json")) == [registration]
    assert registration.stat().st_ino == original_inode

    deployment = project / ".agent-ops/agentic-harness-retained"
    duplicate = deployment / "run" / folder.name
    duplicate.mkdir(parents=True)
    (duplicate / "output.log").hardlink_to(folder / "output.log")
    (duplicate / "request.json").hardlink_to(folder / "request.json")
    (deployment / "config-retained.json").write_text(json.dumps({"project": str(project)}))
    observed = AppServerUsageCollector(project, harness_configs=[config]).collect()
    assert observed["records"] == records
    assert len(observed["sources"]) == 2
    assert all(source["result"] == "success" for source in observed["sources"])

    analytics = tmp_path / "report"
    now = datetime(1970, 1, 2, tzinfo=timezone.utc)
    daily = collect_report(project, analytics, timezone_name="UTC", now=now, codex_home=native.root)
    assert daily["standalone_harness_sources"][0]["retained_logs"] == 1
    day = daily["prior_7_local_days"]["days"][-1]
    assert day["turn_count"] == 1
    assert day["spend_usd"] == pytest.approx(0.000224)
    explicit = collect_report(project, analytics, timezone_name="UTC", now=now, codex_home=native.root,
                              harness_configs=[config])
    assert explicit["prior_7_local_days"] == daily["prior_7_local_days"]

    (deployment / "config-retained.json").unlink()
    parked = folder.rename(folder.with_name("parked"))
    for collector in (app, AppServerUsageCollector(project)):
        missing = collector.collect()
        assert not missing["records"]
        source, = [row for row in missing["sources"] if row.get("standalone_config")]
        assert source["result"] == "failed"
        assert "Restore output.log" in source["diagnostic_action"]

    remaining = monitor.state / ("b" * 32)
    remaining.mkdir()
    (remaining / "output.log").touch()
    partial, = [row for row in AppServerUsageCollector(project).collect()["sources"]
                if row.get("standalone_config")]
    assert partial["result"] == "partial"
    assert partial["retained_logs"] == 1
    assert "Restore output.log" in partial["diagnostic_action"]
    parked.rename(folder)
    assert app.collect()["records"] == records

    binding = json.loads(registration.read_text())
    registration.write_text(json.dumps({**binding, "repository": str(tmp_path)}))
    rejected = AppServerUsageCollector(project).collect()
    assert not rejected["records"]
    assert any("registration must identify this project" in source.get("diagnostic_action", "")
               for source in rejected["sources"])


@pytest.mark.parametrize("fault", ["foreign", "wrong-state", "missing", "relative", "oversize", "symlink"])
def test_monitor_refuses_invalid_registration(tmp_path, monkeypatch, fault):
    monitor, _, _ = setup_monitor(tmp_path, monkeypatch)
    project, config = enable_registration(monitor)
    binding = json.loads(config.read_text())
    if fault == "foreign":
        binding["project"] = str(tmp_path)
    if fault == "wrong-state":
        binding["state"] = str(monitor.directory)
    config.write_text(json.dumps(binding))
    if fault == "missing":
        config.unlink()
    if fault == "relative":
        policy = json.loads(monitor.policy_path.read_text())
        policy["harness_config"] = config.name
        monitor.policy_path.write_text(json.dumps(policy))
    if fault == "oversize":
        config.write_text(" " * 1_000_001)
    if fault == "symlink":
        link_target = tmp_path / "outside.json"
        config.rename(link_target)
        config.symlink_to(link_target)
    with pytest.raises(ValueError, match="harness_config|JSON|metadata"):
        monitor.tick()
    assert not (project / ".agent-ops" / USAGE_SOURCE_REGISTRY).exists()
    assert not monitor.ledger_path.exists()


def test_actual_collectors_progress_from_admission_to_cost_and_checkpoint(
    tmp_path, monkeypatch
):
    monitor, native, _clock = setup_monitor(tmp_path, monkeypatch)
    initial = monitor.tick()
    assert next(iter(initial["windows"].values()))["cost_usd"] == 0
    folder = admit(monitor, native)
    boot = monitor.tick()
    assert next(iter(boot["windows"].values()))["hold"] is None
    assert next(iter(boot["windows"].values()))["budget"]["reason"] == "unaccounted_admission"
    assert not monitor.gate_path.exists()
    report(folder, native)
    measured_state = monitor.tick()
    window = next(iter(measured_state["windows"].values()))
    assert window["hold"] is None and window["cost_usd"] == pytest.approx(0.000224)
    assert window["covered"] == ["a" * 32]
    item_path = monitor.state.parents[1] / "backlog/feature-backlog/item.md"
    changed = item_path.read_text().replace('"approval_id":"approval"', '"approval_id":"review2"')
    changed = changed.replace('"cap_usd":5', '"cap_usd":0.0002')
    item_path.write_text(changed)
    held = monitor.tick()
    assert next(row for row in held["windows"].values()
                if row.get("approval_id") == "review2")["budget"]["reason"] == "cap_exhausted"
    assert not monitor.gate_path.exists()
    restarted = SpendingMonitor(
        monitor.policy_path, monitor.gate_path, monitor.state, native.root
    )
    assert next(row for row in restarted.tick()["windows"].values()
                if row.get("approval_id") == "review2")["budget"]["reason"] == "cap_exhausted"
    native.db.close()


def test_finished_empty_admission_holds_and_regression_cannot_reset(
    tmp_path, monkeypatch
):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    monitor.tick()
    folder = admit(monitor, native)
    (folder / "worker-exit").touch()
    clock[0] = 126
    state = monitor.tick()
    assert (
        next(iter(state["windows"].values()))["budget"]["reason"]
        == "unknown_lifetime_telemetry"
    )
    assert not monitor.gate_path.exists()
    native.db.close()


def test_missing_invocation_cannot_hide_in_estimated_aggregate():
    rows = [receipt(), receipt(invocation_id="b" * 32)]
    result = decide(approval(), measured(0.1), {"a" * 32}, 125, True, rows, None, 126)
    assert result["hold"] == "incomplete_invocation_coverage"


def test_child_usage_remains_counted_after_root_completion_and_restart(
    tmp_path, monkeypatch
):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    folder = admit(monitor, native)
    report(folder, native)
    native.thread(
        "child",
        [*turn("child-turn", at=101), usage(totals(), at=102)],
        "root",
        created=101,
    )
    clock[0] = 103
    for instance in (
        monitor,
        SpendingMonitor(
            monitor.policy_path, monitor.gate_path, monitor.state, native.root
        ),
    ):
        row = next(iter(instance.tick()["windows"].values()))
        assert row["hold"] is None
        assert row["cost_usd"] == pytest.approx(0.000448)
        assert row["covered"] == ["a" * 32]
    native.db.close()


def test_registration_delay_is_distinct_from_corrupt_native_index(
    tmp_path, monkeypatch
):
    monitor, native, _clock = setup_monitor(tmp_path, monkeypatch)
    monitor.tick()
    folder = admit(monitor, native)
    (folder / "output.log").write_text(
        json.dumps({"event": "thread_started", "thread": "pending", "ephemeral": False})
        + "\n"
    )
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["hold"] is None and row["budget"]["reason"] == "unaccounted_admission"
    native.db.close()
    (native.root / "state_5.sqlite").write_text("corrupt index")
    (folder / "worker-exit").touch()
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["budget"]["reason"] == "unknown_lifetime_telemetry"
    assert not monitor.gate_path.exists()


@pytest.mark.parametrize("restart", [False, True])
def test_new_root_log_delay_then_lost_measured_log_holds(
    tmp_path, monkeypatch, restart
):
    monitor, native, _clock = setup_monitor(tmp_path, monkeypatch)
    monitor.tick()
    folder = admit(monitor, native)
    report(folder, native)
    path = native.root / "sessions/root.jsonl"
    contents = path.read_text()
    path.unlink()
    assert next(iter(monitor.tick()["windows"].values()))["hold"] is None
    path.write_text(contents)
    assert next(iter(monitor.tick()["windows"].values()))["cost_usd"] == pytest.approx(
        0.000224
    )
    path.unlink()
    if restart:
        monitor = SpendingMonitor(
            monitor.policy_path, monitor.gate_path, monitor.state, native.root
        )
    assert next(iter(monitor.tick()["windows"].values()))["budget"]["reason"] == "unknown_lifetime_telemetry"
    native.db.close()


def test_pending_accounting_and_missing_receipt_restart(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    monitor.tick()
    admit(monitor, native)
    clock[0] = 124
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["budget"]["reason"] == "unaccounted_admission"
    (monitor.admissions / ("a" * 32 + ".json")).unlink()
    restarted = SpendingMonitor(
        monitor.policy_path, monitor.gate_path, monitor.state, native.root
    )
    result = restarted.tick()
    assert next(iter(result["windows"].values()))["budget"]["reason"] == "missing_admission"
    assert not monitor.gate_path.exists()
    native.db.close()


@pytest.mark.parametrize("corrupt_ledger", [False, True])
def test_fatal_error_closes_gate_and_survives_restart(
    tmp_path, monkeypatch, corrupt_ledger
):
    monitor, native, _clock = setup_monitor(tmp_path, monkeypatch)
    if corrupt_ledger:
        monitor.ledger_path.write_text("{broken")
    monitor.fail(ValueError("source failure"))
    assert not monitor.gate_path.exists()
    assert json.loads(monitor.failure_path.read_text())["error"] == "source failure"
    if corrupt_ledger:
        monitor.ledger_path.unlink()  # Repairing the ledger alone cannot clear the hold.
    restarted = SpendingMonitor(
        monitor.policy_path, monitor.gate_path, monitor.state, native.root
    )
    restarted.tick()
    assert not monitor.gate_path.exists()
    native.db.close()


def test_new_child_without_complete_usage_blocks_later_launches(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    report(admit(monitor, native), native)
    monitor.tick()
    clock[0] = 130
    native.thread("child", turn("child-turn", at=130), "root", created=130)
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["budget"]["admission_allowed"] is False
    assert row["budget"]["reason"] == "unknown_lifetime_telemetry"
    restarted = SpendingMonitor(monitor.policy_path, monitor.gate_path, monitor.state, native.root)
    assert next(iter(restarted.tick()["windows"].values()))["budget"]["admission_allowed"] is False
    native.db.close()


def test_child_grace_resolves_then_lost_child_holds_despite_growing_root_cost(
    tmp_path, monkeypatch
):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    report(admit(monitor, native), native)
    monitor.tick()
    clock[0] = 130
    child = native.thread("child", turn("child-turn", at=130), "root", created=130)
    monitor.tick()
    native.append("child", [usage(totals(), at=131)])
    clock[0] = 132
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["budget"]["reason"] == "explicit_budget_review_required"
    item_path = monitor.state.parents[1] / "backlog/feature-backlog/item.md"
    item_path.write_text(item_path.read_text().replace('"forecast_at":"1970-01-01T00:01:30+00:00"',
                                                      '"forecast_at":"1970-01-01T00:02:11+00:00"'))
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["budget"]["admission_allowed"] is True
    child.unlink()
    native.append("root", [usage(totals(5000, 40, 10), at=133)])
    monitor = SpendingMonitor(
        monitor.policy_path, monitor.gate_path, monitor.state, native.root
    )
    assert next(iter(monitor.tick()["windows"].values()))["budget"]["reason"] == "unknown_lifetime_telemetry"
    native.db.close()


def test_unpriced_child_request_cannot_get_startup_grace(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    report(admit(monitor, native), native)
    monitor.tick()
    native.thread(
        "child",
        [*turn("child-turn", "unknown-model", 130), usage(totals(), at=131)],
        "root",
        created=130,
    )
    clock[0] = 132
    assert next(iter(monitor.tick()["windows"].values()))["budget"]["admission_allowed"] is False
    assert not monitor.gate_path.exists()
    native.db.close()


def test_replacing_pending_child_preserves_checkpoint_and_hold(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    report(admit(monitor, native), native)
    prior = next(iter(monitor.tick()["windows"].values()))
    clock[0] = 130
    native.thread("first", turn("first-turn", at=130), "root", created=130)
    monitor.tick()
    monitor = SpendingMonitor(monitor.policy_path, monitor.gate_path, monitor.state, native.root)
    clock[0] = 150
    native.append("first", [usage(totals(), at=149)])
    native.thread("second", turn("second-turn", at=148), "root", created=148)
    row = next(iter(monitor.tick()["windows"].values()))
    assert row["budget"]["admission_allowed"] is False
    assert row["economic_review_since"] == 130
    assert row["priced_turns"] == prior["priced_turns"]
    native.db.close()


def test_economic_reforecast_preserves_the_accounting_checkpoint(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    folder = admit(monitor, native)
    report(folder, native)
    prior = next(iter(monitor.tick()["windows"].values()))
    item_path = monitor.state.parents[1] / "backlog/feature-backlog/item.md"
    approved = item_path.read_text()
    item_path.write_text(approved.replace('"estimated_cost_to_finish_usd":1',
                                          '"estimated_cost_to_finish_usd":6'))
    held = next(iter(monitor.tick()["windows"].values()))
    assert held["budget"]["reason"] == "forecast_exceeds_remaining"
    assert not monitor.gate_path.exists()
    for key in ("cost_usd", "reviews", "admitted", "covered", "priced_turns", "hold"):
        assert held[key] == prior[key]
    clock[0] = 105
    item_path.write_text(approved.replace('"forecast_at":"1970-01-01T00:01:30+00:00"',
                                          '"forecast_at":"1970-01-01T00:01:44+00:00"'))
    resumed = next(iter(monitor.tick()["windows"].values()))
    assert resumed["budget"]["status"] == "approved"
    assert resumed["cost_usd"] == prior["cost_usd"]
    assert resumed["reviews"] == prior["reviews"]
    assert resumed["covered"] == prior["covered"]
    native.db.close()


def test_legacy_history_and_direct_budget_round_trip(tmp_path, monkeypatch):
    spending = pytest.importorskip("backlog_harness.spending")
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    folder = admit(monitor, native)
    path = monitor.admissions / (folder.name + ".json")
    legacy = json.loads(path.read_text())
    legacy.update(version=1)
    del legacy["approval_id"]
    path.write_text(json.dumps(legacy))
    denied = next(iter(monitor.tick()["windows"].values()))
    assert denied["budget"]["reason"] == "unknown_lifetime_telemetry"
    report(folder, native)
    clock[0] = 105
    item_path = monitor.state.parents[1] / "backlog/feature-backlog/item.md"
    item_path.write_text(item_path.read_text().replace('"forecast_at":"1970-01-01T00:01:30+00:00"',
                                                      '"forecast_at":"1970-01-01T00:01:44+00:00"'))
    measured = next(iter(monitor.tick()["windows"].values()))
    assert measured["budget"]["spent_usd"] == pytest.approx(0.000224)
    assert measured["covered"] == []
    gate = spending.SpendingGate(monitor.gate_path, monitor.state.parents[1],
                                 monitor.state, require_admission=True, durable_budget=True)
    assert gate.check("item")["approval_id"] == "approval"
    current = monitor.state / ("b" * 32)
    current.mkdir()
    (current / "request.json").write_text("{}")
    assert gate.admit("item", current.name, current) == ("window", "approval")
    new = json.loads((monitor.admissions / (current.name + ".json")).read_text())
    assert (new["version"], new["approval_id"]) == (2, "approval")
    assert json.loads(path.read_text()) == legacy
    further = monitor.state / ("c" * 32)
    further.mkdir()
    (further / "request.json").write_text("{}")
    with pytest.raises(spending.SpendingDeferred, match="earlier invocation"):
        gate.admit("item", further.name, further)
    item_path.write_text(item_path.read_text() + "\nScope edit after accounting.\n")
    with pytest.raises(spending.SpendingDeferred, match="Canonical item changed"):
        gate.check("item")
    clock[0] = 166
    with pytest.raises(spending.SpendingDeferred, match="stale"):
        gate.check("item")
    native.db.close()


def test_current_checkpoint_rollover_preserves_legacy_history_and_lifetime_floor(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    folder = admit(monitor, native)
    report(folder, native)
    original = monitor.tick()
    receipt_path = monitor.admissions / (folder.name + ".json")
    receipt_bytes = receipt_path.read_bytes()
    monitor.ledger_path.rename(monitor.history_path)
    historical_bytes = monitor.history_path.read_bytes()
    restarted = SpendingMonitor(monitor.policy_path, monitor.gate_path, monitor.state, native.root)
    clock[0] = 104
    restarted.tick()
    checkpoint_bytes = restarted.ledger_path.read_bytes()
    unchanged = restarted.ledger_path.stat().st_mtime
    clock[0] = 105
    restarted.tick()
    assert restarted.ledger_path.stat().st_mtime == unchanged
    clock[0] = 134
    restarted.tick()
    assert restarted.ledger_path.stat().st_mtime == 134
    assert restarted.ledger_path.read_bytes() == checkpoint_bytes

    item_path = monitor.state.parents[1] / "backlog/feature-backlog/item.md"
    original_item = item_path.read_text()
    revised = original_item.replace('"approval_id":"approval"', '"approval_id":"new-approval"')
    revised = revised.replace('"approved_at":"1970-01-01T00:01:30+00:00"',
                              '"approved_at":"1970-01-01T00:02:15+00:00"')
    item_path.write_text(revised)
    clock[0] = 136
    approved = restarted.tick()
    assert len(approved["windows"]) == 1
    row = next(iter(approved["windows"].values()))
    assert row["approval_id"] == "new-approval" and row["budget"]["admission_allowed"]
    assert row["cost_usd"] == next(iter(original["windows"].values()))["cost_usd"]
    assert row["covered_receipts"] == [folder.name]

    settings = json.loads(monitor.policy_path.read_text())
    monitor.policy_path.write_text(json.dumps({**settings, "items": {}}))
    assert restarted.tick()["items"] == {}
    monitor.policy_path.write_text(json.dumps(settings))
    item_path.write_text(original_item)
    restarted = SpendingMonitor(monitor.policy_path, monitor.gate_path, monitor.state, native.root)
    latest = next(iter(restarted.tick()["windows"].values()))
    assert latest["budget"]["reason"] == "approval_must_postdate_current_review"
    assert latest["cost_usd"] == row["cost_usd"]
    assert monitor.history_path.read_bytes() == historical_bytes
    assert receipt_path.read_bytes() == receipt_bytes
    native.db.close()

def test_migrates_original_unindexed_ledger_and_scopes_ambiguous_windows(tmp_path, monkeypatch):
    monitor, native, _ = setup_monitor(tmp_path, monkeypatch)
    folder = admit(monitor, native)
    report(folder, native)
    receipt_path = monitor.admissions / (folder.name + ".json")
    retained = json.loads(receipt_path.read_text())
    retained["version"] = 1
    retained.pop("approval_id")
    receipt_path.write_text(json.dumps(retained))
    receipt_bytes = receipt_path.read_bytes()

    def legacy_row(item, window, cost, receipts=()):
        approval_terms = approval(review_id="legacy-operator-review", approved_at=89)
        row = decide(approval_terms, measured(cost),
                     {r["invocation_id"] for r in receipts}, 0, True, receipts, None, 101)
        key = hashlib.sha256(json.dumps([item, window]).encode()).hexdigest()
        return key, {**row, "item_id": item, "window_id": window}

    archive = {"repository": str(monitor.state.parents[1]), "error": None,
               "windows": dict([
                   legacy_row("item", "window", 0.000224, [retained]),
                   legacy_row("ambiguous", "old-window", 0),
                   legacy_row("ambiguous", "new-window", 0),
               ])}
    monitor.history_path.write_text(json.dumps(archive))
    archive_bytes = monitor.history_path.read_bytes()
    policy = json.loads(monitor.policy_path.read_text())
    policy["items"]["ambiguous"] = {"window_id": "new-window"}
    monitor.policy_path.write_text(json.dumps(policy))
    for current in (monitor, SpendingMonitor(monitor.policy_path, monitor.gate_path, monitor.state, native.root)):
        result = current.tick()
        item = result["windows"][result["items"]["item"]]
        assert item["budget"]["admission_allowed"] is True
        assert item["hold"] is None
        assert item["cost_usd"] == pytest.approx(0.000224)
        assert item["covered_receipts"] == [folder.name]
        ambiguous = result["windows"][result["items"]["ambiguous"]]
        assert ambiguous["budget"]["reason"] == "ambiguous_historical_spending_checkpoint"
        assert monitor.history_path.read_bytes() == archive_bytes
        assert receipt_path.read_bytes() == receipt_bytes
    native.db.close()


def test_automatic_phase_requires_succeeded_and_fully_accounted_work(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    policy = json.loads(monitor.policy_path.read_text())
    policy["items"]["item"]["automatic_forecast"] = {"approval_id": "approval", "integration_usd": 2}
    monitor.policy_path.write_text(json.dumps(policy))

    def update():
        clock[0] += 1
        return next(iter(monitor.tick()["windows"].values()))

    update()
    folder = admit(monitor, native)
    (folder / "request.json").write_text(json.dumps({"role": "development", "item": {"id": "item"}}))
    assert not update()["budget"]["admission_allowed"]
    report(folder, native)
    assert "phase_forecast" not in update()
    (folder / "result.json").write_text('{"status":"success"}')
    assert "phase_forecast" not in update()
    (folder / "worker-exit").write_text("1")
    assert "phase_forecast" not in update()
    (folder / "worker-exit").write_text("0")
    observed = update()
    assert observed["phase_forecast"]["phase"] == "integration"
    assert observed["budget"]["cost_to_finish_usd"] == 2
    assert update()["phase_history"] == [observed["phase_forecast"]]
    assert observed["budget"]["admission_allowed"]
    del policy["items"]["item"]["automatic_forecast"]
    monitor.policy_path.write_text(json.dumps(policy))
    assert update()["phase_history"] == observed["phase_history"]
    log = folder / "output.log"
    original = log.read_bytes()
    log.unlink()
    assert not update()["budget"]["admission_allowed"]
    log.write_bytes(original)
    assert not update()["budget"]["admission_allowed"]


@pytest.mark.parametrize("scenario", ["cap", "unknown", "wrong-approval", "failure"])
def test_automatic_forecast_cannot_bypass_safety_checks(tmp_path, monkeypatch, scenario):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    policy = json.loads(monitor.policy_path.read_text())
    plan = {"approval_id": "other" if scenario == "wrong-approval" else "approval",
            "integration_usd": 5 if scenario == "cap" else 2}
    policy["items"]["item"]["automatic_forecast"] = plan
    monitor.policy_path.write_text(json.dumps(policy))
    monitor.tick()
    folder = admit(monitor, native)
    (folder / "request.json").write_text(json.dumps({"role": "development", "item": {"id": "item"}}))
    if scenario != "unknown":
        report(folder, native)
    (folder / "worker-exit").write_text("0")
    status = "failed" if scenario == "failure" else "success"
    (folder / "result.json").write_text(json.dumps({"status": status}))
    clock[0] += 1
    window = next(iter(monitor.tick()["windows"].values()))
    if scenario in {"cap", "unknown"}:
        assert not window["budget"]["admission_allowed"]
    if scenario != "cap":
        assert not window.get("phase_forecast")


def test_successful_handoff_requires_controller_exit_and_valid_results(tmp_path):
    from codex_backlog.spending_monitor import phase_forecast

    config = {"automatic_forecast": {"approval_id": "id", "integration_usd": 2}}
    grant = {"approval_id": "id", "cap_usd": 10}
    item = {"item_budget": {"economics": {"phase": "intake"}}, "stored_state": "Awaiting acceptance"}
    receipts = []
    for index, role in enumerate(("development", "merge")):
        folder = tmp_path / role
        folder.mkdir()
        (folder / "request.json").write_text(json.dumps({"role": role}))
        (folder / "result.json").write_text('{"status":"success"}')
        receipts.append(dict(folder=str(folder), item_id="item", invocation_id=role, admitted_at=index))
    (tmp_path / "development/worker-exit").write_text("0")

    def assess():
        return phase_forecast(config, grant, item, receipts, {}, measured(), 100)

    assert not assess()
    for code in [1, 0]:
        (tmp_path / "activities.jsonl").write_text(json.dumps(dict(
            event="agent_exited", role="merge", item="item", invocation="merge", exit_code=code)))
        assert bool(assess()) == (code == 0)
    prior = assess()
    saved = {"phase_forecast": prior, "economic_review_since": 101}
    assert phase_forecast(config, grant, item, receipts, saved, measured(), 103) == prior
    item["item_budget"]["economics"] = {
        "phase": "handoff", "estimated_cost_to_finish_usd": 0,
        "forecast_at": "1970-01-01T00:01:42Z",
    }
    for override in ({"phase": "integration"}, {"estimated_cost_to_finish_usd": 1},
                     {"forecast_at": "1970-01-01T00:01:41Z"}, {"forecast_at": "1970-01-01T00:01:44Z"}):
        summary = {**item["item_budget"]["economics"], **override}
        other = {**item, "item_budget": {"economics": summary}}
        assert phase_forecast(config, grant, other, receipts, saved, measured(), 103) == prior
    updated = phase_forecast(config, grant, item, receipts, saved, measured(), 103)
    assert updated == {**prior, "forecast_at": "1970-01-01T00:01:43+00:00"}
    assert saved["phase_forecast"] == prior
    for invalid in [{"transient": "false"}, {"detail": []}, {"detail": "x" * 1_048_576}]:
        (tmp_path / "merge/result.json").write_text(json.dumps({"status": "success", **invalid}))
        assert not assess()


def test_forecast_includes_turn_completed_during_monitor_scan(tmp_path, monkeypatch):
    monitor, native, clock = setup_monitor(tmp_path, monkeypatch)
    policy = json.loads(monitor.policy_path.read_text())
    policy["items"]["item"]["automatic_forecast"] = {"approval_id": "approval", "integration_usd": 2}
    monitor.policy_path.write_text(json.dumps(policy))
    monitor.tick()
    folder = admit(monitor, native)
    (folder / "request.json").write_text(json.dumps({"role": "development", "item": {"id": "item"}}))
    (folder / "result.json").write_text('{"status":"success"}')
    (folder / "worker-exit").write_text("0")

    def measure(item, receipts, started):
        # The turn closed after the scan began but before measurement returned.
        clock[0] = 104.0
        turns = [{"item_id": item, "completed_unix": 103.5, "cost_usd": 1}]
        return measured(), {folder.name}, 0, True, turns

    monkeypatch.setattr(next(iter(monitor.collectors.values())), "measure", measure)
    window = next(iter(monitor.tick()["windows"].values()))
    assert window["budget"]["reason"] is None
    assert window["economic_review_since"] is None
    forecast = datetime.fromisoformat(window["phase_forecast"]["forecast_at"]).timestamp()
    assert 103.5 <= forecast <= window["observed_at"] <= 104
    assert monitor.ledger_path.stat().st_mtime == 102
    native.db.close()
