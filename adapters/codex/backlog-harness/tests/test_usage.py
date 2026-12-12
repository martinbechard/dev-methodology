import json
import pytest
from datetime import datetime, timezone
from pathlib import Path

from codex_backlog.usage import AppServerUsageCollector, build_usage_projection, retain_failed_sources


NOW = "2026-10-03T12:00:00+00:00"


def test_background_catchup_yields_on_incomplete_line(tmp_path, monkeypatch):
    deployment = tmp_path / ".agent-ops/agentic-harness-test"
    invocation = deployment / "run" / ("a" * 32)
    invocation.mkdir(parents=True)
    log = invocation / "output.log"
    log.write_text('{"unfinished":')
    collector = AppServerUsageCollector(tmp_path)
    monkeypatch.setattr(collector, "_deployments", lambda: ([(deployment, {})], []))
    original = collector._read
    calls = []

    def read_once(path, budget):
        calls.append(path)
        assert len(calls) == 1, "An incomplete log must not create a busy retry loop"
        return original(path, budget)

    monkeypatch.setattr(collector, "_read", read_once)
    collector._catch_up_logs([log])
    assert calls == [log]
    assert collector.states[log]["offset"] == 0
    assert not collector.states[log]["complete"]


def historical_execution(**overrides):
    row = {
        "op_id": "run/item-one/1/code",
        "session_id": "thread-one",
        "role": "code",
        "item_id": "item-one",
        "scope": "item",
        "model": "model-one",
        "fixture": False,
        "evidence_kind": "live",
        "source_repository_match": True,
        "started_unix": 1791010700,
        "finished_unix": 1791010800,
        "status": "completed",
        "usage": {"input_tokens": 15, "output_tokens": 5},
        "turns": [{"turn_id": "turn-one", "identity_kind": "explicit",
                   "completed_unix": 1791010800,
                   "usage": {"input_tokens": 15, "cached_input_tokens": 10,
                             "cache_write_input_tokens": 0, "output_tokens": 5,
                             "reasoning_output_tokens": 2}}],
        "coverage_issues": [],
        "source_id": "historical:one",
    }
    row.update(overrides)
    return row


def test_period_population_reconciles_groups_and_excludes_unproven_records(tmp_path):
    rows = [
        historical_execution(),
        historical_execution(op_id="run/item-two/2/review", session_id="thread-two", item_id="item-two",
                             role="review", model=None, finished_unix=1791010700,
                             turns=[{"turn_id": "turn-two", "identity_kind": "explicit",
                                     "completed_unix": 1791010700,
                                     "usage": {"input_tokens": 7, "cached_input_tokens": None,
                                               "cache_write_input_tokens": None, "output_tokens": None,
                                               "reasoning_output_tokens": None}}]),
        historical_execution(op_id="foreign", session_id="foreign", source_repository_match=False),
        historical_execution(op_id="fixture", session_id="fixture", fixture=True),
    ]
    projection = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": rows,
        "coverage": {"issues": []}, "history": {"truncated": False, "coverage_start_unix": 1791000000}},
        {"items": []}, [])
    window = projection["windows"]["24h"]
    assert window["totals"]["input_tokens"] == 22
    assert window["totals"]["output_tokens"] == 5
    assert window["totals"]["total_tokens"] == 27
    assert window["coverage"]["measured"] == 1
    assert window["coverage"]["partial"] == 1
    assert sum(row["input_tokens"] for row in window["breakdowns"]["stage"] if row["input_tokens"] is not None) == 22
    assert sum(row["output_tokens"] for row in window["breakdowns"]["stage"] if row["output_tokens"] is not None) == 5
    assert next(row for row in window["breakdowns"]["model"] if row["key"] == "Unknown model")["share"] == 7 / 27
    assert projection["excluded"]["foreign_repository"] == 1
    assert projection["excluded"]["fixture"] == 1


def test_period_boundaries_and_missing_timestamp_are_explicit(tmp_path):
    end = datetime.fromisoformat(NOW).timestamp()
    start = end - 3600
    rows = [
        historical_execution(session_id="start", turns=[{"turn_id": "a", "identity_kind": "explicit", "completed_unix": start,
            "usage": {"input_tokens": 1, "output_tokens": 1}}]),
        historical_execution(session_id="end", turns=[{"turn_id": "b", "identity_kind": "explicit", "completed_unix": end,
            "usage": {"input_tokens": 2, "output_tokens": 2}}]),
        historical_execution(session_id="missing", turns=[{"turn_id": "c", "identity_kind": "explicit", "completed_unix": None,
            "usage": {"input_tokens": 9, "output_tokens": 9}}]),
    ]
    projection = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": rows,
        "coverage": {"issues": []}, "history": {}}, {"items": []}, [])
    assert projection["windows"]["1h"]["totals"]["total_tokens"] == 6
    assert projection["windows"]["1h"]["period"]["start_inclusive"] is True
    assert projection["windows"]["1h"]["period"]["end_inclusive"] is True
    assert projection["windows"]["1h"]["unallocated_turns"] == 1
    assert projection["windows"]["1h"]["coverage"]["complete_population"] is False
    assert projection["windows"]["all"]["coverage"]["complete_population"] is True
    assert projection["windows"]["all"]["coverage"]["percentage"] == 1


def test_cross_source_identity_conflict_is_quarantined(tmp_path):
    historical = historical_execution()
    current = {"source_id": "app:one", "source_kind": "app_server", "repository_match": True,
               "fixture": False, "evidence_kind": "live", "execution_id": "thread-one", "thread_id": "thread-one", "turn_id": "turn-one",
               "item_id": "item-one", "stage": "implementation", "model": "model-one", "completed_unix": 1791010800,
               "usage": {"input_tokens": 16, "output_tokens": 5}, "measurement_status": "measured"}
    result = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": [historical],
        "coverage": {"issues": []}, "history": {}}, {"items": []}, [current])
    assert result["windows"]["all"]["totals"]["total_tokens"] is None
    assert result["windows"]["all"]["coverage"]["ambiguous"] == 1
    assert result["gaps"][0]["cause"] == "conflicting_turn_evidence"


def write_app_log(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_explicit_harness_states_share_discovery_and_log_identity(tmp_path):
    deployment = tmp_path / ".agent-ops/agentic-harness-trial"
    state = deployment / "run"
    invocation = state / ("a" * 32)
    log = invocation / "output.log"
    write_app_log(log, [json.loads(event["text"]) for event in journal_events() if "text" in event])
    request = {"role": "access", "target_item": "item-one"}
    (invocation / "request.json").write_text(json.dumps(request))
    config = tmp_path / "trial.json"
    config.write_text(json.dumps({"project": str(tmp_path), "state": str(state)}))
    (deployment / "deployment.json").write_text(json.dumps({"config": str(deployment / "config.yaml")}))
    (deployment / "config.yaml").write_text(f"project: {tmp_path}\n")
    other_state = tmp_path / ".agent-ops/another-trial/state"
    other_invocation = other_state / invocation.name
    other_invocation.mkdir(parents=True)
    (other_invocation / "output.log").hardlink_to(log)
    (other_invocation / "request.json").write_text(json.dumps(request))
    other_config = tmp_path / "other.json"
    other_config.write_text(json.dumps({"project": str(tmp_path), "state": str(other_state)}))

    collector = AppServerUsageCollector(tmp_path, byte_budget=log.stat().st_size,
                                        harness_configs=[config, config, other_config])
    app = collector.collect()
    # Two state directories, even though one is also a discovered deployment.
    assert len(app["sources"]) == 2
    assert all(source["standalone_config"] for source in app["sources"])
    assert {source["result"] for source in app["sources"]} == {"success"}
    assert len(app["records"]) == 1
    assert app["records"][0]["item_id"] == "item-one"
    assert app["records"][0]["usage"]["input_tokens"] == 20
    assert list(collector.states) == [log]


@pytest.mark.parametrize("conflict", ["item", "role", "invocation"])
def test_shared_log_with_conflicting_bindings_is_quarantined(tmp_path, conflict):
    configs = []
    requests = [{"role": "access", "target_item": "item-one"} for _ in range(2)]
    if conflict == "item":
        requests[1]["target_item"] = "item-two"
    if conflict == "role":
        requests[1]["role"] = "development"
    second_id = "b" * 32 if conflict == "invocation" else "a" * 32
    for name, invocation_id, request in zip(("first", "second"), ("a" * 32, second_id), requests):
        state = tmp_path / ".agent-ops" / name / "state"
        invocation = state / invocation_id
        log = invocation / "output.log"
        if name == "first":
            write_app_log(log, [json.loads(event["text"]) for event in journal_events() if "text" in event])
            original = log
        else:
            invocation.mkdir(parents=True)
            log.hardlink_to(original)
        (invocation / "request.json").write_text(json.dumps(request))
        config = tmp_path / f"{name}.json"
        config.write_text(json.dumps({"project": str(tmp_path), "state": str(state)}))
        configs.append(config)

    for order in (configs, configs[::-1]):
        collector = AppServerUsageCollector(tmp_path, byte_budget=original.stat().st_size,
                                            harness_configs=order)
        result = collector.collect()
        assert len(collector.states) == 1
        assert [source["result"] for source in result["sources"]] == ["partial", "partial"]
        assert result["records"]
        assert all(row["measurement_status"] == "ambiguous" for row in result["records"])
        assert all(not any(value is not None for value in row["usage"].values()) for row in result["records"])


@pytest.mark.parametrize("issue", ["absent", "foreign", "relative", "outside", "symlink",
                                  "malformed", "oversized", "empty", "unsafe-log", "budget"])
def test_explicit_harness_source_reports_unavailable_or_partial(tmp_path, issue):
    project = tmp_path / "project"
    root = project / ".agent-ops"
    state = root / "state"
    state.mkdir(parents=True)
    config = tmp_path / "trial.json"
    content = {"project": str(project), "state": str(state)}
    if issue == "foreign":
        content["project"] = str(tmp_path)
    if issue == "relative":
        content["state"] = ".agent-ops/state"
    if issue == "outside":
        content["state"] = str(tmp_path)
    if issue == "symlink":
        (root / "link").symlink_to(tmp_path, target_is_directory=True)
        content["state"] = str(root / "link")
    if issue != "absent":
        config.write_text({"malformed": "{:", "oversized": " " * 1_000_001}.get(issue, json.dumps(content)))
    if issue in {"unsafe-log", "budget"}:
        log = state / ("a" * 32) / "output.log"
        log.parent.mkdir()
        external_log = tmp_path / "external.log"
        write_app_log(external_log, [json.loads(event["text"]) for event in journal_events() if "text" in event])
        if issue == "unsafe-log":
            log.symlink_to(external_log)
        else:
            log.write_bytes(external_log.read_bytes())

    collector = AppServerUsageCollector(project, byte_budget=1, harness_configs=[config])
    result = collector.collect()
    assert result["records"] == []
    assert len(result["sources"]) == 1
    expected = "partial" if issue in {"empty", "unsafe-log", "budget"} else "failed"
    assert result["sources"][0]["result"] == expected
    assert result["sources"][0]["diagnostic_action"]
    assert collector.worker is None


def journal_fixture(project, *, bound_project=None):
    deployment = project / ".agent-ops/agentic-harness-retained"
    deployment.mkdir(parents=True)
    (deployment / "config-retained.json").write_text(json.dumps({"project": str(bound_project or project)}))
    return deployment, deployment / "controller-start.log"


def journal_events(invocation="a" * 32, item="item-one", thread="thread-one", amount=20):
    return [
        {"event": "agent_started", "run": "run-one", "invocation": invocation, "item": item, "role": "access"},
        {"event": "agent_output", "run": "run-one", "invocation": invocation,
         "text": json.dumps({"event": "thread_started", "thread": thread}) + "\n"},
        {"event": "agent_output", "run": "run-one", "invocation": invocation,
         "text": json.dumps({"method": "thread/tokenUsage/updated", "payload": {
             "threadId": thread, "turnId": "turn-" + thread, "tokenUsage": {"total": {
                 "inputTokens": amount, "outputTokens": 3, "cachedInputTokens": 5,
                 "cacheWriteInputTokens": 0, "reasoningOutputTokens": 1}}}}) + "\n"},
    ]


def test_retained_controller_journal_survives_deleted_invocation_logs(tmp_path):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    write_app_log(log, rows + [rows[-1]])
    collector = AppServerUsageCollector(tmp_path)
    first = collector.collect()
    assert len(first["records"]) == 1
    row = first["records"][0]
    assert (row["invocation_id"], row["item_id"], row["thread_id"], row["turn_id"]) == (
        "a" * 32, "item-one", "thread-one", "turn-thread-one")
    assert row["usage"]["input_tokens"] == 20
    assert row["measurement_status"] == "partial"
    assert row["model"] is None
    assert collector.collect()["records"] == first["records"]
    assert AppServerUsageCollector(tmp_path).collect()["records"] == first["records"]
    assert "'text':" not in repr(collector.states)


@pytest.mark.parametrize("method", ["turn/started", "turn/completed"])
@pytest.mark.parametrize("field", ["threadId", "turn"])
def test_journal_rejects_non_string_turn_identity(tmp_path, method, field):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    payload = {"threadId": "thread-one", "turn": {"id": "turn-thread-one"}}
    payload[field] = 42 if field == "threadId" else {"id": 42}
    invalid = {**rows[-1], "text": json.dumps({"method": method, "payload": payload})}
    write_app_log(log, rows + [invalid])
    result = AppServerUsageCollector(tmp_path).collect()
    assert len(result["records"]) == 1
    assert result["records"][0]["usage"]["input_tokens"] == 20
    assert result["sources"][0]["unreadable_records"] == 1


@pytest.mark.parametrize("method", ["turn/started", "turn/completed", "thread/tokenUsage/updated"])
@pytest.mark.parametrize("field", ["threadId", "turnId"])
@pytest.mark.parametrize("invalid_id", [None, "", 0, 42])
def test_journal_invalid_identity_is_reported(tmp_path, method, field, invalid_id):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    payload = {"threadId": "thread-one", "turnId": "turn-thread-one"}
    payload[field] = invalid_id
    if method != "thread/tokenUsage/updated":
        payload["turn"] = {"id": payload.pop("turnId")}
    invalid = {**rows[-1], "text": json.dumps({"method": method, "payload": payload})}
    write_app_log(log, rows[:1] + [invalid])
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"] == []
    assert result["sources"][0]["unreadable_records"] == 1


@pytest.mark.parametrize("invalid_id", [None, "", 0, 42])
def test_journal_invalid_fresh_thread_identity_is_reported(tmp_path, invalid_id):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    invalid = {**rows[1], "text": json.dumps({"event": "thread_started", "thread": invalid_id})}
    write_app_log(log, rows[:1] + [invalid])
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"] == []
    assert result["sources"][0]["unreadable_records"] == 1


def test_conflicting_runs_across_retained_journals_are_quarantined(tmp_path):
    _, first = journal_fixture(tmp_path)
    write_app_log(first, journal_events())
    second = tmp_path / ".agent-ops/agentic-harness-second"
    second.mkdir()
    (second / "config-second.json").write_text(json.dumps({"project": str(tmp_path)}))
    rows = [{**row, "run": "run-two"} for row in journal_events(thread="thread-two", amount=40)]
    write_app_log(second / "controller-start.log", rows)
    result = AppServerUsageCollector(tmp_path).collect()
    assert not any(row["usage"].get("input_tokens") is not None for row in result["records"])
    assert all(binding["threads"] == [] for binding in result["invocations"])


def test_journal_rejects_non_object_deployment_metadata(tmp_path):
    deployment, log = journal_fixture(tmp_path)
    write_app_log(log, journal_events())
    (deployment / "deployment.json").write_text("[]")
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"] == []
    assert result["sources"][0]["result"] == "failed"
    assert "must be an object" in result["sources"][0]["failure"]


def test_journal_concurrent_roles_and_incremental_catchup(tmp_path):
    _, log = journal_fixture(tmp_path)
    first = journal_events()
    second = journal_events("b" * 32, "item-two", "thread-two", 40)
    second[0]["role"] = "development"
    write_app_log(log, [first[0], second[0], first[1], second[1], first[2], second[2]])
    collector = AppServerUsageCollector(tmp_path, byte_budget=200)
    result, pending = collector._collect()
    assert pending
    collector._catch_up_logs()
    result, pending = collector._collect()
    assert not pending
    assert {(r["item_id"], r["agent"], r["usage"]["input_tokens"]) for r in result["records"]} == {
        ("item-one", "access", 20), ("item-two", "development", 40)}
    with log.open("a") as stream:
        stream.write('{"unfinished":')
    collector._collect()
    collector._catch_up_logs()
    assert not collector.states[log]["complete"]


def test_journal_conflict_after_usage_quarantines_prior_observations(tmp_path):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    write_app_log(log, rows + [{**rows[0], "item": "another-item"}])
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"][0]["measurement_status"] == "ambiguous"
    assert result["records"][0]["usage"]["input_tokens"] is None
    assert result["invocations"][0]["threads"] == []


def test_conflicting_journal_and_request_bindings_are_quarantined(tmp_path):
    deployment, log = journal_fixture(tmp_path)
    rows = journal_events()
    write_app_log(log, rows)
    invocation = deployment / "run" / ("a" * 32)
    write_app_log(invocation / "output.log", [json.loads(row["text"]) for row in rows[1:]])
    (invocation / "request.json").write_text(json.dumps({"role": "access", "target_item": "other-item"}))
    result = AppServerUsageCollector(tmp_path).collect()
    assert len(result["records"]) == 1
    assert result["records"][0]["measurement_status"] == "ambiguous"
    assert result["records"][0]["usage"]["input_tokens"] is None


def test_two_invocations_cannot_claim_same_turn(tmp_path):
    _, log = journal_fixture(tmp_path)
    write_app_log(log, journal_events() + journal_events("b" * 32, "other-item"))
    result = AppServerUsageCollector(tmp_path).collect()
    assert all(row["measurement_status"] == "ambiguous" for row in result["records"])
    assert all(row["usage"]["input_tokens"] is None for row in result["records"])


@pytest.mark.parametrize("amount, expected", [(0, 0), (None, None), ("invalid", None)])
def test_journal_zero_missing_and_malformed_tokens(tmp_path, amount, expected):
    _, log = journal_fixture(tmp_path)
    rows = journal_events(amount=amount)
    write_app_log(log, rows)
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"][0]["usage"]["input_tokens"] == expected
    if amount == "invalid":
        assert "malformed_usage_record" in result["records"][0]["gap_codes"]


def test_journal_counter_regression_is_not_a_smaller_measurement(tmp_path):
    _, log = journal_fixture(tmp_path)
    write_app_log(log, journal_events(amount=20) + journal_events(amount=10)[-1:])
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"][0]["usage"]["input_tokens"] is None
    assert "invalid_cumulative_usage_delta" in result["records"][0]["gap_codes"]


def test_invalid_counter_cannot_become_next_turn_baseline(tmp_path):
    _, log = journal_fixture(tmp_path)
    rows = journal_events(amount=20) + journal_events(amount=10)[-1:]
    next_turn = journal_events(amount=30)[-1]
    inner = json.loads(next_turn["text"])
    inner["payload"]["turnId"] = "turn-two"
    next_turn["text"] = json.dumps(inner)
    completed = {"method": "turn/completed", "payload": {"threadId": "thread-one",
        "turn": {"id": "turn-thread-one", "completedAt": 100}}}
    rows.append({**next_turn, "text": json.dumps(completed)})
    rows.append(next_turn)
    completed["payload"]["turn"] = {"id": "turn-two", "completedAt": 200}
    rows.append({**next_turn, "text": json.dumps(completed)})
    write_app_log(log, rows)
    result = AppServerUsageCollector(tmp_path).collect()
    assert all(row["usage"]["input_tokens"] is None for row in result["records"])
    assert all(row["measurement_status"] != "measured" for row in result["records"])


def test_journal_and_invocation_log_are_one_measurement(tmp_path):
    deployment, log = journal_fixture(tmp_path)
    rows = journal_events()
    write_app_log(log, rows)
    (deployment / "deployment.json").write_text(json.dumps({"config": str(deployment / "config-retained.json")}))
    invocation = deployment / "run" / ("a" * 32)
    write_app_log(invocation / "output.log", [json.loads(row["text"]) for row in rows[1:]])
    (invocation / "request.json").write_text(json.dumps({"role": "access", "target_item": "item-one"}))
    result = AppServerUsageCollector(tmp_path).collect()
    assert len(result["records"]) == len(result["invocations"]) == 1
    assert result["records"][0]["usage"]["input_tokens"] == 20


def test_newer_partial_snapshot_does_not_borrow_old_fields(tmp_path):
    deployment, log = journal_fixture(tmp_path)
    write_app_log(log, journal_events())
    invocation = deployment / "run" / ("a" * 32)
    rows = [json.loads(row["text"]) for row in journal_events(amount=40)[1:]]
    rows[-1]["payload"]["tokenUsage"]["total"]["outputTokens"] = None
    rows.append({"method": "turn/completed", "payload": {"threadId": "thread-one",
        "turn": {"id": "turn-thread-one", "completedAt": 100}}})
    write_app_log(invocation / "output.log", rows)
    (invocation / "request.json").write_text(json.dumps({"role": "access", "target_item": "item-one"}))
    collector = AppServerUsageCollector(tmp_path)
    result = collector.collect()
    assert result["records"][0]["usage"]["input_tokens"] == 40
    assert result["records"][0]["usage"]["output_tokens"] is None
    assert result["records"][0]["measurement_status"] == "partial"


def test_unsafe_journal_is_a_source_failure_not_a_global_failure(tmp_path):
    bad, unsafe = journal_fixture(tmp_path)
    unsafe.mkdir()
    good = tmp_path / ".agent-ops/agentic-harness-good"
    good.mkdir()
    (good / "config-good.json").write_text(json.dumps({"project": str(tmp_path)}))
    write_app_log(good / "controller-start.log", journal_events())
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"][0]["usage"]["input_tokens"] == 20
    source = next(s for s in result["sources"] if bad.name in s["label"])
    assert source["result"] == "failed"
    assert "controller journal" in source["diagnostic_action"]


def test_journal_is_bound_to_repository_and_invocation(tmp_path):
    _, log = journal_fixture(tmp_path, bound_project=tmp_path / "foreign")
    write_app_log(log, journal_events())
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["records"] == []
    assert result["sources"][0]["result"] == "failed"


@pytest.mark.parametrize("conflict", ["item", "run", "unbound"])
def test_journal_conflicting_or_missing_binding_cannot_attribute_usage(tmp_path, conflict):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    if conflict == "item":
        rows.insert(1, {**rows[0], "item": "another-item"})
    elif conflict == "run":
        rows[-1]["run"] = "another-run"
    else:
        rows = rows[1:]
    write_app_log(log, rows)
    result = AppServerUsageCollector(tmp_path).collect()
    assert not any(row["usage"].get("input_tokens") is not None for row in result["records"])
    assert any(source.get("unreadable_records", 0) for source in result["sources"])


def test_launcher_named_run_is_not_an_invocation_directory(tmp_path):
    deployment = tmp_path / ".agent-ops/agentic-harness-archive"
    deployment.mkdir(parents=True)
    config = deployment / "config.json"
    config.write_text(json.dumps({"project": str(tmp_path)}))
    (deployment / "deployment.json").write_text(json.dumps({"config": str(config)}))
    (deployment / "run").write_text("#!/bin/sh\nexec python -m backlog_harness\n")
    invocation = deployment / "runs" / ("a" * 32)
    write_app_log(invocation / "output.log", [])
    (invocation / "request.json").write_text('{}')
    collector = AppServerUsageCollector(tmp_path)
    result = collector.collect()
    assert result["sources"][0]["retained_logs"] == 1
    assert result["sources"][0]["result"] == "success"
    # Background discovery must make the same distinction as the foreground.
    collector._catch_up()


@pytest.mark.parametrize("request_identity", [
    {"role": "development", "item": {"id": "item-one", "worktree": "/private/work"}},
    {"role": "merge", "target_item": "item-one"},
    {"role": "access", "target_item": "item-one", "item": {"id": "older-item"}},
])
def test_app_server_uses_cumulative_delta_and_replaces_updates(tmp_path, request_identity):
    project = tmp_path / "project"
    deployment = project / ".agent-ops/agentic-harness-live"
    run = deployment / "run"
    invocation = run / ("a" * 32)
    config = project / ".agent-ops/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(f'project: "{project}"\n')
    deployment.mkdir()
    (deployment / "deployment.json").write_text(json.dumps({"config": str(config), "status": "running"}))
    (invocation / "request.json").parent.mkdir(parents=True)
    (invocation / "request.json").write_text(json.dumps({**request_identity, "instruction": "private request content"}))
    write_app_log(invocation / "output.log", [
        {"event": "thread_started", "thread": "thread-one"},
        {"method": "turn/started", "payload": {"threadId": "thread-one", "turn": {"id": "turn-one", "startedAt": 100}}},
        {"method": "thread/tokenUsage/updated", "payload": {"threadId": "thread-one", "turnId": "turn-one",
            "tokenUsage": {"last": {"inputTokens": 4, "outputTokens": 1}, "total": {"inputTokens": 10, "outputTokens": 2, "cachedInputTokens": 3, "reasoningOutputTokens": 1, "cacheWriteInputTokens": 0}}}},
        {"method": "thread/tokenUsage/updated", "payload": {"threadId": "thread-one", "turnId": "turn-one",
            "tokenUsage": {"last": {"inputTokens": 8, "outputTokens": 2}, "total": {"inputTokens": 25, "outputTokens": 6, "cachedInputTokens": 7, "reasoningOutputTokens": 2, "cacheWriteInputTokens": 0}}}},
        {"method": "turn/completed", "payload": {"threadId": "thread-one", "turn": {"id": "turn-one", "startedAt": 100, "completedAt": 110, "durationMs": 10000, "status": "completed"}}},
    ])
    collector = AppServerUsageCollector(project, byte_budget=100_000)
    result = collector.collect()
    assert result["records"][0]["usage"]["input_tokens"] == 25
    assert result["records"][0]["usage"]["output_tokens"] == 6
    assert result["records"][0]["usage"]["cached_input_tokens"] == 7
    assert result["records"][0]["measurement_status"] == "measured"
    assert collector.requests[invocation / "request.json"][1] == {"role": request_identity["role"], "item": {"id": "item-one"}}
    assert result["invocations"][0]["item_id"] == "item-one"
    assert result["invocations"][0]["threads"] == ["thread-one"]


def test_reused_thread_without_baseline_is_partial(tmp_path):
    project = tmp_path / "project"
    deployment = project / ".agent-ops/agentic-harness-live"
    invocation = deployment / "run" / ("b" * 32)
    config = project / ".agent-ops/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(f'project: "{project}"\n')
    deployment.mkdir()
    (deployment / "deployment.json").write_text(json.dumps({"config": str(config)}))
    invocation.mkdir(parents=True)
    (invocation / "request.json").write_text(json.dumps({"role": "development"}))
    write_app_log(invocation / "output.log", [
        {"method": "turn/started", "payload": {"threadId": "old-thread", "turn": {"id": "turn-two", "startedAt": 200}}},
        {"method": "thread/tokenUsage/updated", "payload": {"threadId": "old-thread", "turnId": "turn-two",
            "tokenUsage": {"total": {"inputTokens": 100, "outputTokens": 10}}}},
        {"method": "turn/completed", "payload": {"threadId": "old-thread", "turn": {"id": "turn-two", "completedAt": 210, "status": "completed"}}},
    ])
    row = AppServerUsageCollector(project, byte_budget=100_000).collect()["records"][0]
    assert row["measurement_status"] == "partial"
    assert row["usage"]["input_tokens"] is None
    assert "missing_thread_baseline" in row["gap_codes"]


def test_failed_source_retains_prior_rows_and_original_success_time():
    previous = {"generated_at": NOW, "records": [{"source_id": "historical:one", "turn_id": "turn"}],
                "sources": [{"source_id": "historical:one", "result": "success", "last_attempt": NOW,
                             "last_success": NOW, "affected_sections": ["Usage"]}]}
    current = {"generated_at": "2026-10-03T12:05:00+00:00", "records": [],
               "sources": [{"source_id": "historical:one", "result": "failed", "last_attempt": "2026-10-03T12:05:00+00:00",
                            "last_success": None, "affected_sections": ["Usage"], "failure": "unreadable source"}]}
    merged = retain_failed_sources(previous, current)
    assert merged["records"] == previous["records"]
    assert merged["sources"][0]["last_success"] == NOW
    assert merged["sources"][0]["result"] == "failed_retained"


def test_failed_source_retention_does_not_replace_other_source_rows():
    previous = {"generated_at": NOW,
        "records": [{"source_id": "historical:one", "record_id": "old-one"},
                    {"source_id": "historical:two", "record_id": "old-two"}],
        "sources": [{"source_id": "historical:one", "result": "success", "last_success": NOW},
                    {"source_id": "historical:two", "result": "success", "last_success": NOW}]}
    current = {"generated_at": "2026-10-03T12:05:00+00:00",
        "records": [{"source_id": "historical:two", "record_id": "new-two"}],
        "sources": [{"source_id": "historical:one", "result": "failed", "last_success": None},
                    {"source_id": "historical:two", "result": "success", "last_success": "2026-10-03T12:05:00+00:00"}]}
    merged = retain_failed_sources(previous, current)
    assert {row["record_id"] for row in merged["records"]} == {"old-one", "new-two"}
    assert next(row for row in merged["sources"] if row["source_id"] == "historical:one")["result"] == "failed_retained"


def test_failed_source_retention_preserves_lifecycle_elapsed_and_waits(tmp_path):
    row = historical_execution()
    transparency = {"items": [{"item_id": "item-one", "timeline": [
        {"operation_id": "run/item-one/1/code", "run_id": "run", "attempt": 1,
         "stage": "implementation", "status": "recorded",
         "boundary": {"started_at": "2026-10-03T10:00:00Z", "finished_at": "2026-10-03T10:10:00Z"}},
        {"operation_id": "run/item-one/1/review", "run_id": "run", "attempt": 1,
         "stage": "review", "status": "accepted",
         "boundary": {"started_at": "2026-10-03T10:20:00Z", "finished_at": "2026-10-03T10:25:00Z"}},
    ]}]}
    previous = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": [row],
        "coverage": {"issues": []}, "history": {}, "collection_sources": [
            {"source_id": "historical:one", "result": "success", "last_success": NOW}]}, transparency, [])
    current = build_usage_projection(tmp_path, {"generated_at": "2026-10-03T12:05:00+00:00", "executions": [],
        "coverage": {"issues": []}, "history": {}, "collection_sources": [
            {"source_id": "historical:one", "result": "failed", "last_attempt": "2026-10-03T12:05:00+00:00"}]},
        {"items": []}, [])
    retained = retain_failed_sources(previous, current)
    duration_row = retained["windows"]["all"]["durations"]["items"][0]
    assert duration_row["recorded_stage_span_seconds"] == 1500
    assert duration_row["recorded_waits"] == [{"from_stage": "implementation", "to_stage": "review", "seconds": 600}]
    assert retained["sources"][0]["last_success"] == NOW


def test_failed_source_retention_replaces_partial_rows_from_failed_attempt():
    previous = {"generated_at": NOW,
        "records": [{"source_id": "historical:one", "record_id": "last-good"}],
        "sources": [{"source_id": "historical:one", "result": "success", "last_success": NOW}]}
    current = {"generated_at": "2026-10-03T12:05:00+00:00",
        "records": [{"source_id": "historical:one", "record_id": "partial-read"}],
        "sources": [{"source_id": "historical:one", "result": "failed", "last_success": None}]}
    merged = retain_failed_sources(previous, current)
    assert [row["record_id"] for row in merged["records"]] == ["last-good"]


def test_unknown_fixture_or_evidence_provenance_never_enters_repository_usage(tmp_path):
    result = build_usage_projection(tmp_path, {"generated_at": NOW,
        "executions": [historical_execution(fixture=None),
                       historical_execution(session_id="unknown-kind", evidence_kind="unknown")],
        "coverage": {"issues": []}, "history": {}}, {"items": []}, [])
    assert result["windows"]["all"]["records"] == []
    assert result["excluded"]["unverified_evidence"] == 2


def test_zero_partial_and_subset_coverage_remain_distinct(tmp_path):
    rows = [historical_execution(session_id="zero", turns=[{"turn_id": "zero", "identity_kind": "explicit",
                "completed_unix": 1791010800, "usage": {"input_tokens": 0, "output_tokens": 0,
                "cached_input_tokens": 0, "reasoning_output_tokens": 0}}]),
            historical_execution(session_id="partial", turns=[{"turn_id": "partial", "identity_kind": "explicit",
                "completed_unix": 1791010801, "usage": {"input_tokens": 10, "output_tokens": 2,
                "cached_input_tokens": None, "reasoning_output_tokens": 1}}])]
    window = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": rows,
        "coverage": {"issues": []}, "history": {}}, {"items": []}, [])["windows"]["24h"]
    assert window["coverage"]["recorded_zero"] == 1
    assert window["coverage"]["measured"] == 1
    assert window["totals"]["total_tokens"] == 12
    assert window["subset_coverage"]["cached_input"] == {"eligible_records": 2, "measured_records": 1,
        "complete": False, "amount": 0, "ratio": None, "ratio_scope": "measured_records"}
    assert window["subset_coverage"]["reasoning_output"]["complete"] is True
    assert window["subset_coverage"]["reasoning_output"]["ratio_scope"] == "full_population"


def test_execution_with_measured_and_missing_turns_is_partial_not_missing(tmp_path):
    row = historical_execution(turns=[
        {"turn_id": "known", "identity_kind": "explicit", "completed_unix": 1791010800,
         "usage": {"input_tokens": 5, "output_tokens": 1}},
        {"turn_id": "missing", "identity_kind": "explicit", "completed_unix": 1791010801,
         "usage": {"input_tokens": None, "output_tokens": None}},
    ])
    coverage = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": [row],
        "coverage": {"issues": []}, "history": {}}, {"items": []}, [])["windows"]["24h"]["coverage"]
    assert coverage["partial"] == 1
    assert coverage["missing"] == 0


def test_execution_without_turns_remains_an_unallocated_missing_measurement(tmp_path):
    projection = build_usage_projection(tmp_path, {"generated_at": NOW,
        "executions": [historical_execution(turns=[])], "coverage": {"issues": []}, "history": {}},
        {"items": []}, [])
    window = projection["windows"]["all"]
    assert window["totals"]["total_tokens"] is None
    assert window["coverage"]["missing"] == 1
    assert window["coverage"]["complete_population"] is True
    assert window["coverage"]["percentage"] == 0
    assert window["unallocated_turns"] == 1
    assert window["records"][0]["gap_codes"] == ["no_measured_turns"]


def test_invalid_subset_measurements_are_excluded_without_changing_parent_totals(tmp_path):
    row = historical_execution(turns=[{"turn_id": "turn-one", "identity_kind": "explicit",
        "completed_unix": 1791010800, "usage": {"input_tokens": 5, "cached_input_tokens": 6,
        "output_tokens": 2, "reasoning_output_tokens": 3}}])
    window = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": [row],
        "coverage": {"issues": []}, "history": {}}, {"items": []}, [])["windows"]["24h"]
    assert window["totals"] == {"input_tokens": 5, "output_tokens": 2,
        "cached_input_tokens": None, "reasoning_output_tokens": None, "total_tokens": 7}
    assert window["subset_coverage"]["cached_input"]["measured_records"] == 0
    assert window["subset_coverage"]["reasoning_output"]["measured_records"] == 0
    assert {gap["cause"] for gap in window["gaps"]} == {"invalid_subset_measurement"}


def test_fixture_collision_cannot_quarantine_valid_real_turn(tmp_path):
    fixture = {"source_id": "app:fixture", "source_kind": "app_server", "repository_match": True,
        "fixture": True, "evidence_kind": "live", "execution_id": "thread-one", "thread_id": "thread-one",
        "turn_id": "turn-one", "identity_kind": "explicit", "completed_unix": 1791010800,
        "usage": {"input_tokens": 999, "output_tokens": 999}, "measurement_status": "measured"}
    result = build_usage_projection(tmp_path, {"generated_at": NOW,
        "executions": [historical_execution()], "coverage": {"issues": []}, "history": {}},
        {"items": []}, [fixture])
    assert result["windows"]["all"]["totals"]["total_tokens"] == 20
    assert result["windows"]["all"]["coverage"]["ambiguous"] == 0
    assert result["excluded"]["fixture"] == 1


def test_attempt_outcome_delivery_and_duration_boundaries_are_joined(tmp_path):
    row = historical_execution(op_id="run/item-one/2/review", role="review",
        turns=[{"turn_id": "turn", "identity_kind": "explicit", "completed_unix": 1791010800,
                "usage": {"input_tokens": 12, "output_tokens": 3}}])
    transparency = {"items": [{"item_id": "item-one", "verification": {"delivery": "delivered"},
        "usage": {"stages": [{"stage": "testing", "executions": 4}]},
        "timeline": [
            {"operation_id": "run/item-one/2/review", "status": "accepted", "stage": "review",
             "run_id": "run", "attempt": 2,
             "boundary": {"started_at": "2026-10-03T10:00:00Z", "finished_at": "2026-10-03T10:10:00Z"},
             "execution": {"started_at": "2026-10-03T10:00:00Z", "finished_at": "2026-10-03T10:10:00Z"}},
            {"operation_id": "run/item-one/2/approval", "status": "approved", "stage": "approval",
             "run_id": "run", "attempt": 2,
             "boundary": {"started_at": "2026-10-03T10:20:00Z", "finished_at": "2026-10-03T10:21:00Z"},
             "execution": {"started_at": "2026-10-03T10:20:00Z", "finished_at": "2026-10-03T10:21:00Z"}},
            {"operation_id": "run/item-one/2/delivery", "status": "delivered", "stage": "delivery",
             "run_id": "run", "attempt": None, "delivery_attempt": 2, "evidence_refs": ["effect:delivery"]},
            {"operation_id": "run/item-one/2/test", "status": "passed", "stage": "testing",
             "run_id": "run", "attempt": 2,
             "boundary": {"started_at": "2026-10-03T10:11:00Z", "finished_at": "2026-10-03T10:12:00Z"}},
            {"operation_id": "run/item-one/1/code", "status": "accepted", "stage": "implementation",
             "run_id": "run", "attempt": 1,
             "execution": {"started_at": "2026-10-01T01:00:00Z", "finished_at": "2026-10-01T02:00:00Z"}},
        ]}]}
    window = build_usage_projection(tmp_path, {"generated_at": NOW, "executions": [row],
        "coverage": {"issues": []}, "history": {}}, transparency, [])["windows"]["24h"]
    record = window["records"][0]
    assert record["attempt"] == 2 and record["retry"] is True
    assert record["attempt_outcome"] == "approval_approved"
    assert record["execution_outcome"] == "completed"
    assert record["delivery"] == "delivered"
    assert record["delivery_evidence_refs"] == ["effect:delivery"]
    duration_row = window["durations"]["items"][0]
    assert duration_row["recorded_stage_span_seconds"] == 1260
    assert duration_row["recorded_waits"] == [
        {"from_stage": "review", "to_stage": "testing", "seconds": 60},
        {"from_stage": "testing", "to_stage": "approval", "seconds": 480},
    ]
    non_model = window["durations"]["non_model_testing"]
    assert non_model["executions"] == 1
    assert non_model["coverage_status"] == "not_applicable"
    assert non_model["records"][0]["item_id"] == "item-one"
    assert window["coverage"]["not_applicable"] == 1


def test_unfinished_app_turn_is_labeled_live_partial(tmp_path):
    project = tmp_path / "project"
    deployment = project / ".agent-ops/agentic-harness-live"
    invocation = deployment / "run" / ("c" * 32)
    config = project / ".agent-ops/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(f'project: "{project}"\n')
    deployment.mkdir()
    (deployment / "deployment.json").write_text(json.dumps({"config": str(config)}))
    invocation.mkdir(parents=True)
    (invocation / "request.json").write_text(json.dumps({"role": "development"}))
    write_app_log(invocation / "output.log", [
        {"event": "thread_started", "thread": "thread-live"},
        {"method": "thread/tokenUsage/updated", "payload": {"threadId": "thread-live", "turnId": "turn-live",
            "tokenUsage": {"total": {"inputTokens": 9, "outputTokens": 2}}}},
    ])
    row = AppServerUsageCollector(project, byte_budget=100_000).collect()["records"][0]
    assert row["measurement_status"] == "partial"
    assert row["usage"]["input_tokens"] == 9
    assert "live_partial_measurement" in row["gap_codes"]


def test_unbound_app_deployment_is_reported_as_unknown_eligibility(tmp_path):
    project = tmp_path / "project"
    invocation = project / ".agent-ops/agentic-harness-unknown/run" / ("d" * 32)
    invocation.mkdir(parents=True)
    write_app_log(invocation / "output.log", [])
    source = AppServerUsageCollector(project).collect()["sources"][0]
    assert source["result"] == "failed"
    assert source["eligibility_unknown"] is True
    assert source["affected_sections"] == ["Usage", "Executions with usage recorded"]


def test_ordinal_turn_cannot_double_count_explicit_source(tmp_path):
    historical = historical_execution(turns=[{'turn_id': 'ordinal:1', 'identity_kind': 'ordinal',
        'completed_unix': 1791010800, 'usage': {'input_tokens': 10, 'output_tokens': 2}}])
    current = {'source_id': 'app:one', 'source_kind': 'app_server', 'repository_match': True,
        'fixture': False, 'evidence_kind': 'live', 'execution_id': 'thread-one', 'thread_id': 'thread-one',
        'turn_id': 'turn-one', 'identity_kind': 'explicit', 'completed_unix': 1791010800,
        'usage': {'input_tokens': 10, 'output_tokens': 2}, 'measurement_status': 'measured'}
    result = build_usage_projection(tmp_path, {'generated_at': NOW, 'executions': [historical]}, {'items': []}, [current])
    assert result['windows']['all']['totals']['total_tokens'] == 12
    assert result['windows']['all']['coverage']['ambiguous'] == 1
    assert any(gap['cause'] == 'unproven_turn_identity' for gap in result['windows']['all']['gaps'])


def test_unique_cli_operation_keeps_completion_usage_and_deduplicates(tmp_path):
    execution = historical_execution(op_id='context/job/0', role='context_reader', item_id=None, scope='harness',
        turns=[{'turn_id': f'ordinal:{n}', 'identity_kind': 'ordinal', 'completed_unix': 1791010800,
                'usage': {'input_tokens': 10*n, 'output_tokens': 2*n}} for n in (1, 2)])
    result = build_usage_projection(tmp_path, {'generated_at': NOW, 'executions': [execution, execution]}, {'items': []}, [])
    assert result['windows']['all']['totals']['total_tokens'] == 36
    assert {r['identity_kind'] for r in result['records']} == {'operation_ordinal'}


def test_resumed_cli_operations_keep_ambiguous_usage_unknown(tmp_path):
    execution = historical_execution(turns=[{'turn_id': 'ordinal:1', 'identity_kind': 'ordinal',
        'completed_unix': 1791010800, 'usage': {'input_tokens': 10, 'output_tokens': 2}}])
    resumed = dict(execution, op_id='another/operation')
    result = build_usage_projection(tmp_path, {'generated_at': NOW, 'executions': [execution, resumed]}, {'items': []}, [])
    assert result['windows']['all']['totals']['total_tokens'] is None
    assert all(r['measurement_status'] == 'ambiguous' for r in result['records'])


def test_overlapping_work_has_no_false_wait():
    from codex_backlog.usage import _duration_summary
    events = [{'operation_id': str(i), 'stage': stage, 'started_at': f'2026-10-03T10:{start}:00Z',
               'finished_at': f'2026-10-03T10:{end}:00Z'}
              for i, (stage, start, end) in enumerate([
                  ('implementation', '00', '30'), ('testing', '15', '20'), ('review', '25', '35'),
                  ('approval', '40', '45')])]
    result = _duration_summary([{'item_id': 'one', 'lifecycle_events': events}])['items'][0]
    assert result['recorded_waits'] == [{'from_stage': 'review', 'to_stage': 'approval', 'seconds': 300}]


def test_refresh_preserves_unknown_population_from_unverified_evidence(tmp_path):
    result = build_usage_projection(tmp_path, {'generated_at': NOW,
        'executions': [historical_execution(), historical_execution(fixture=None)]}, {'items': []}, [])
    refreshed = retain_failed_sources(result, result)
    assert refreshed['windows']['all']['coverage']['complete_population'] is False
    assert refreshed['windows']['all']['coverage']['percentage'] is None


def test_attempt_join_never_borrows_another_items_delivery(tmp_path):
    transparency = {'items': [{'item_id': 'other', 'timeline': [
        {'operation_id': 'run/other/delivery', 'run_id': 'run', 'delivery_attempt': 1,
         'stage': 'delivery', 'status': 'delivered', 'evidence_refs': ['effect:other']},
        {'operation_id': 'run/other/1/review', 'run_id': 'run', 'attempt': 1,
         'stage': 'review', 'status': 'accepted'}]}]}
    result = build_usage_projection(tmp_path, {'generated_at': NOW,
        'executions': [historical_execution()]}, transparency, [])
    row = result['records'][0]
    assert row['delivery'] == 'unknown'
    assert row['attempt_outcome'] == 'unknown'
    assert row['lifecycle_events'] == []


def test_open_interval_prevents_later_wait_attribution():
    from codex_backlog.usage import _duration_summary
    events = [
        {'operation_id': 'code', 'stage': 'implementation', 'started_at': '2026-10-03T10:00:00Z', 'finished_at': '2026-10-03T10:01:00Z'},
        {'operation_id': 'test', 'stage': 'testing', 'started_at': '2026-10-03T10:02:00Z', 'finished_at': None},
        {'operation_id': 'approval', 'stage': 'approval', 'started_at': '2026-10-03T10:04:00Z', 'finished_at': '2026-10-03T10:05:00Z'},
    ]
    row = _duration_summary([{'item_id': 'one', 'lifecycle_events': events}])['items'][0]
    assert row['recorded_waits'] == [{'from_stage': 'implementation', 'to_stage': 'testing', 'seconds': 60}]
    assert 'testing finish' in row['missing_boundaries']


def test_pending_approval_is_not_hidden_by_accepted_review():
    from codex_backlog.usage import _attempt_result
    assert _attempt_result([{'stage': 'review', 'status': 'accepted'},
                            {'stage': 'approval', 'status': 'pending'}]) == 'pending'
    assert _attempt_result([{'stage': 'review', 'status': 'accepted'}]) == 'review_accepted'
    assert _attempt_result([{'stage': 'implementation', 'status': 'recorded'}]) == 'unknown'


def test_conflicting_item_assignment_never_leaks_into_operational_population(tmp_path):
    from codex_backlog.operational_usage import OperationalUsageCollector
    execution=historical_execution(item_id=None,scope='harness',role='coordinator')
    assigned=historical_execution(item_id='assigned',scope='item')
    raw={'generated_at':NOW,'executions':[execution,assigned]}
    projection=build_usage_projection(tmp_path,raw,{'items':[]},[])
    assert projection['records'][0]['has_item_attribution'] is True
    assert OperationalUsageCollector(tmp_path,tmp_path/'accounting').collect(usage=projection)['events']==[]


@pytest.mark.parametrize("ephemeral,mode", [(True, "ephemeral"), (False, "persistent")])
def test_explicit_thread_persistence_survives_journal_replay(tmp_path, ephemeral, mode):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    rows[1]["text"] = json.dumps({"event": "thread_started", "thread": "thread-one", "ephemeral": ephemeral})
    write_app_log(log, rows + [rows[1]])
    collector = AppServerUsageCollector(tmp_path)
    first = collector.collect()
    assert first["invocations"][0]["thread_persistence"] == {"thread-one": mode}
    assert collector.collect()["invocations"] == first["invocations"]
    assert AppServerUsageCollector(tmp_path).collect()["invocations"] == first["invocations"]


@pytest.mark.parametrize("marker", ["true", 1, None, [], {}])
def test_invalid_persistence_metadata_cannot_explain_absent_sessions(tmp_path, marker):
    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    rows[1]["text"] = json.dumps({"event": "thread_started", "thread": "thread-one", "ephemeral": marker})
    write_app_log(log, rows)
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["invocations"][0]["thread_persistence"] == {}
    assert result["invocations"][0]["threads"] == []
    assert result["sources"][0]["result"] == "partial"


@pytest.mark.parametrize("separate_logs", [False, True])
def test_conflicting_persistence_metadata_is_quarantined(tmp_path, separate_logs):
    deployment, log = journal_fixture(tmp_path)
    rows = journal_events()
    start = {"event": "thread_started", "thread": "thread-one", "ephemeral": True}
    rows[1]["text"] = json.dumps(start)
    other = {**start, "ephemeral": False}
    if separate_logs:
        invocation = deployment / "run" / ("a" * 32)
        write_app_log(invocation / "output.log", [other])
        (invocation / "request.json").write_text(json.dumps({"role": "access", "target_item": "item-one"}))
    else:
        rows.append({**rows[1], "text": json.dumps(other)})
    write_app_log(log, rows)
    result = AppServerUsageCollector(tmp_path).collect()
    assert result["invocations"][0]["threads"] == []
    assert result["invocations"][0]["thread_persistence"] == {}
    assert result["records"][0]["measurement_status"] == "ambiguous"


@pytest.mark.parametrize("regression", [None, "same_turn", "next_turn"])
def test_ephemeral_producer_optional_counters_and_real_regressions(tmp_path, regression):
    import sqlite3

    from codex_backlog.execution_usage import ExecutionUsageCollector
    from codex_backlog.notifications import NotificationStore, notification_scope

    _, log = journal_fixture(tmp_path)
    rows = journal_events()
    rows[1]["text"] = json.dumps({"event": "thread_started", "thread": "thread-one", "ephemeral": True})
    event = json.loads(rows[2]["text"])
    del event["payload"]["tokenUsage"]["total"]["cacheWriteInputTokens"]
    rows[2]["text"] = json.dumps(event)
    if regression:
        event["payload"]["tokenUsage"]["total"]["inputTokens"] = 19
        if regression == "next_turn":
            event["payload"]["turnId"] = "turn-z-next"
        rows.append({**rows[2], "text": json.dumps(event)})
    write_app_log(log, rows)
    app = AppServerUsageCollector(tmp_path).collect()
    with sqlite3.connect(tmp_path / "state_5.sqlite") as db:
        db.executescript("CREATE TABLE threads(id TEXT PRIMARY KEY,rollout_path TEXT,created_at INTEGER); "
                         "CREATE TABLE thread_spawn_edges(parent_thread_id TEXT,child_thread_id TEXT);")
    runtime = {"agents": [{"id": "a" * 32, "item": "item-one", "role": "access", "started_at": 100}]}
    store = NotificationStore(tmp_path / "notices")
    try:
        with notification_scope(store):
            row = ExecutionUsageCollector(tmp_path).collect(runtime, app)[0]
        if regression:
            assert row["tokens"] is None
            assert any("invalid_thread_baseline" in record["gap_codes"] for record in app["records"])
            assert store.snapshot()["items"][0]["resolved_at"] is None
        else:
            assert row["tokens"] == 23
            assert row["usage"]["cache_write_input_tokens"] is None
            assert row["cost_usd"] is None
            assert row["measurement_status"] == "partial"
            assert store.snapshot()["items"] == []
    finally:
        store.db.close()


def test_same_state_reports_bad_records_once_and_preserves_other_deployment_runs(tmp_path):
    deployment = tmp_path / ".agent-ops/agentic-harness-current"
    run = deployment / "run"
    invocation = run / ("a" * 32)
    invocation.mkdir(parents=True)
    config = deployment / "config.json"
    config.write_text(json.dumps({"project": str(tmp_path), "state": str(run)}))
    (deployment / "deployment.json").write_text(json.dumps({"config": str(config)}))
    (invocation / "output.log").write_text("{broken}\n")
    collector = AppServerUsageCollector(tmp_path, harness_configs=[config])
    source, = collector.collect()["sources"]
    assert source["standalone_config"] and source["result"] == "partial"
    assert source["retained_logs"] == source["unreadable_records"] == 1

    older = deployment / "run-archive" / ("b" * 32)
    older.mkdir(parents=True)
    (older / "output.log").touch()
    for current in (collector, AppServerUsageCollector(tmp_path, harness_configs=[config])):
        rows = current.collect()["sources"]
        assert len(rows) == 2
        assert sorted(row["result"] for row in rows) == ["partial", "success"]
        assert sum(row["retained_logs"] for row in rows) == 2
        assert sum(row["unreadable_records"] for row in rows) == 1
