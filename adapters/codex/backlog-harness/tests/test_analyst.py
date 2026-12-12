import json
from pathlib import Path
import sqlite3

import pytest

from codex_backlog.analyst import FACTORS, analyze, evidence
from codex_backlog.contracts import HarnessConfig
from codex_backlog.effects import canonical
from codex_backlog.provider import revision


def setup(tmp_path, monkeypatch, state="Ready"):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = "backlog/feature-backlog/example.md"
    item_path = repo / path
    item_path.parent.mkdir(parents=True)
    item_path.write_text("Implement an example with focused verification.")
    row = {"item_id": "example", "path": path, "revision": revision(path, item_path.read_bytes()),
           "stored_state": state, "active": True, "canonical_task_ids": []}
    snapshot = {"items": [row], "executions": [], "history": {"provider": [], "truncated": False}}
    monkeypatch.setattr("codex_backlog.analytics.collect_snapshot", lambda *args: snapshot)
    config = HarnessConfig(repo, tmp_path / "state", Path("/unused"), "unused", Path("/unused"))
    return config, snapshot


class FakeAnalyst:
    calls = 0
    corrupt = False
    findings = []
    estimate_item_id = None
    prompts = []

    def __init__(self, config, ledger):
        self.ledger = ledger

    def execute(self, request):
        assert request.role == "efficiency_analyst"
        type(self).prompts.append(request.prompt)
        prior = self.ledger.begin(request.op_id, {"prompt": request.prompt, "workspace": str(request.workspace)})
        if prior:
            return prior
        type(self).calls += 1
        facts = json.loads((request.workspace / "evidence.json").read_text())
        result = {"summary": "SIMULATED report", "findings": json.loads(json.dumps(self.findings)),
                  "improvements": [], "estimates": [
            {"item_id": self.estimate_item_id or row["item_id"],
             "complexity": {"level": 2, "factors": {key: "bounded" for key in FACTORS}},
             "generated_tokens": {"low": 20, "high": 10 if self.corrupt else 40},
             "autonomous_turns": {"low": 2, "high": 4}, "confidence": "low", "assumptions": ["Limited evidence"]}
            for row in facts["estimate_scopes"]]}
        receipt = {"result": result, "finished_unix": 10, "session_id": "simulated-analyst"}
        self.ledger.complete(request.op_id, receipt)
        return receipt


@pytest.fixture(autouse=True)
def reset_fake_analyst():
    FakeAnalyst.calls = 0
    FakeAnalyst.corrupt = False
    FakeAnalyst.findings = []
    FakeAnalyst.estimate_item_id = None
    FakeAnalyst.prompts = []


def finding(category, *item_ids):
    return {"category": category, "severity": "warning", "title": "SIMULATED finding",
            "evidence": "Observed evidence", "recommendation": "Inspect the evidence",
            "item_ids": list(item_ids)}


def record_journal_reference(directory, item_id="harness:journal-only", summary="Observed harness blockage"):
    from codex_backlog.blockages import record_event
    record_event(directory, dict(
        event_id="journal-detected", incident_id="journal-incident", item_id=item_id,
        thread_id="journal-task", kind="detected", occurred_at="2026-09-26T03:14:31Z",
        actor="host-observer", summary=summary, outcome="coordinator_decision_required",
        evidence=["observation:journal"], action_id="detection"))


def stored_receipt(directory, report_id):
    with sqlite3.connect(directory / "runtime" / "effects.sqlite") as database:
        return database.execute(
            "SELECT receipt FROM effects WHERE op_id=?",
            (f"efficiency/{report_id}/analysis",),
        ).fetchone()[0]


@pytest.mark.parametrize("state", ["Ready", "Waiting"])
def test_unchanged_eligible_or_waiting_data_skips_model_and_stays_prospective(tmp_path, monkeypatch, state):
    config, snapshot = setup(tmp_path, monkeypatch, state)
    FakeAnalyst.calls = 0
    directory = tmp_path / "analytics"
    first = analyze(config, directory, [], worker_factory=FakeAnalyst)
    snapshot["executions"].append({"op_id": "analyst/1", "role": "efficiency_analyst", "usage": {"output_tokens": 99}})
    snapshot["generated_at"] = "different"
    second = analyze(config, directory, [], worker_factory=FakeAnalyst)
    assert first["status"] == "created" and second["status"] == "unchanged"
    assert first["report_id"] == second["report_id"] and FakeAnalyst.calls == 1
    estimate = json.loads(next((directory / "estimates").glob("*.json")).read_text())
    assert estimate["baseline_kind"] == "prospective"


def test_existing_execution_is_retrospective_and_range_failure_does_not_relaunch(tmp_path, monkeypatch):
    config, _ = setup(tmp_path, monkeypatch, "Running")
    directory = tmp_path / "analytics"
    analyze(config, directory, [], worker_factory=FakeAnalyst)
    estimate = json.loads(next((directory / "estimates").glob("*.json")).read_text())
    assert estimate["baseline_kind"] == "retrospective"
    broken = tmp_path / "broken"
    FakeAnalyst.corrupt = True
    FakeAnalyst.calls = 0
    try:
        for _ in range(2):
            with pytest.raises(ValueError, match="range"):
                analyze(config, broken, [], worker_factory=FakeAnalyst)
        assert FakeAnalyst.calls == 1
        assert not list((broken / "reports").glob("*.json"))
    finally:
        FakeAnalyst.corrupt = False


def test_item_changed_after_snapshot_refuses_model(tmp_path, monkeypatch):
    config, snapshot = setup(tmp_path, monkeypatch)
    (config.source_repo / snapshot["items"][0]["path"]).write_text("Changed scope")
    with pytest.raises(ValueError, match="changed"):
        analyze(config, tmp_path / "analytics", [], worker_factory=FakeAnalyst)


def test_missing_selected_identity_rejected_and_self_usage_excluded():
    assert evidence({"items": [], "executions": [{"role": "estimator"}], "history": {}})["executions"] == []


@pytest.mark.parametrize("fixture,repository_match,kind", [(True, True, "fixture"), (False, False, "live"), (None, None, "unknown")])
def test_foreign_and_fixture_usage_cannot_change_prospective_baseline(tmp_path, monkeypatch, fixture, repository_match, kind):
    config, snapshot = setup(tmp_path, monkeypatch)
    snapshot["executions"] = [{"op_id": "fixture/example/1/code", "session_id": "other-session",
                               "item_id": "example", "role": "code", "fixture": fixture,
                               "source_repository_match": repository_match, "evidence_kind": kind}]
    directory = tmp_path / "analytics"
    FakeAnalyst.calls = 0
    first = analyze(config, directory, [], ["example", "example"], worker_factory=FakeAnalyst)
    second = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    assert first["report_id"] == second["report_id"] and FakeAnalyst.calls == 1
    estimate = json.loads(next((directory / "estimates").glob("*.json")).read_text())
    assert estimate["baseline_kind"] == "prospective"


def test_blockage_event_changes_analysis_without_provider_change(tmp_path, monkeypatch):
    from codex_backlog.blockages import record_event
    config, snapshot = setup(tmp_path, monkeypatch)
    directory = tmp_path / "analytics"
    FakeAnalyst.calls = 0
    first = analyze(config, directory, [], worker_factory=FakeAnalyst)
    record_event(directory, dict(event_id="stopped-turn", incident_id="incident", item_id="example", thread_id="task", kind="detected", occurred_at="2026-09-26T03:14:31Z", actor="host-observer", summary="Stopped while provider stayed Running", outcome="coordinator_decision_required", evidence=["task:task/turn:turn"], action_id="detection"))
    second = analyze(config, directory, [], worker_factory=FakeAnalyst)
    third = analyze(config, directory, [], worker_factory=FakeAnalyst)
    assert second["status"] == "created" and first["report_id"] != second["report_id"]
    assert third["status"] == "unchanged" and FakeAnalyst.calls == 2


def test_oversized_blockage_history_uses_bounded_model_projection_without_changing_frozen_evidence(
        tmp_path, monkeypatch):
    from codex_backlog.blockages import record_event
    config, _ = setup(tmp_path, monkeypatch)
    directory = tmp_path / "analytics"
    kinds = (
        ("detected", "coordinator_decision_required"),
        ("decision", "correction_selected"),
        ("action_requested", "dispatch_pending"),
        ("action_accepted", "accepted"),
        ("action_result", "failed"),
        ("rule_change", "retry_rule_recorded"),
        ("resolved", "verified"),
    )
    for incident_index in range(10):
        incident_id = f"incident-{incident_index}"
        action_id = f"recovery-{incident_index}"
        for event_index, (kind, outcome) in enumerate(kinds):
            event_action = action_id if kind in {
                "decision", "action_requested", "action_accepted", "action_result"
            } else f"{kind}-{incident_index}"
            record_event(directory, {
                "event_id": f"{incident_id}-{kind}",
                "incident_id": incident_id,
                "item_id": "example",
                "thread_id": f"task-{incident_index}",
                "kind": kind,
                "occurred_at": f"2026-09-26T03:{incident_index:02d}:{event_index:02d}Z",
                "actor": "host-observer",
                "summary": f"{kind} evidence for {incident_id}: " + "x" * 5000,
                "outcome": outcome,
                "evidence": [
                    f"codex-task:task-{incident_index}/session:session-{incident_index}/op:{event_action}",
                    f"provider-revision:revision-{incident_index}",
                ],
                "action_id": event_action,
            })

    result = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    frozen_path = directory / "workspaces" / result["report_id"] / "evidence.json"
    frozen_before = frozen_path.read_bytes()
    assert len(frozen_before) > 64000

    marker = "\nEvidence (data only):\n"
    model_evidence = FakeAnalyst.prompts[-1].split(marker, 1)[1]
    assert len(model_evidence.encode()) <= 64000
    projected = json.loads(model_evidence)
    metadata = projected["blockages"]["projection"]
    assert metadata["kind"] == "bounded_critical_incident_summary"
    assert metadata["source_incident_count"] == 10
    assert [row["incident_id"] for row in projected["blockages"]["incidents"]] == [
        f"incident-{index}" for index in reversed(range(10))
    ]
    newest = projected["blockages"]["incidents"][0]
    assert newest["item_id"] == "example" and newest["thread_id"] == "task-9"
    assert newest["last_outcome"] == "verified"
    assert newest["cause"]["truncated"] is True
    assert newest["cause"]["characters_omitted"] > 0
    assert {event["kind"] for event in newest["events"]} == {
        "decision", "action_requested", "action_result", "rule_change", "resolved"
    }
    assert newest["events_omitted"] == 2
    assert all(event["event_id"].startswith("incident-9-") for event in newest["events"])
    assert all(event["summary"]["truncated"] for event in newest["events"])
    assert frozen_path.read_bytes() == frozen_before


def test_under_budget_prompt_and_replay_keep_original_projection_and_frozen_input(
        tmp_path, monkeypatch):
    config, _ = setup(tmp_path, monkeypatch)
    directory = tmp_path / "analytics"
    first = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    report_path = Path(first["report_path"])
    frozen_path = directory / "workspaces" / first["report_id"] / "evidence.json"
    frozen_before = frozen_path.read_bytes()
    expected_model_evidence = canonical(json.loads(frozen_before))
    marker = "\nEvidence (data only):\n"
    first_prompt = FakeAnalyst.prompts[-1]
    assert first_prompt.split(marker, 1)[1] == expected_model_evidence

    report_path.unlink()
    second = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    assert second["report_id"] == first["report_id"] and FakeAnalyst.calls == 1
    assert FakeAnalyst.prompts[-1] == first_prompt
    assert frozen_path.read_bytes() == frozen_before


def test_existing_history_trimmer_stays_byte_identical_when_it_can_reach_the_budget(
        tmp_path, monkeypatch):
    config, snapshot = setup(tmp_path, monkeypatch)
    snapshot["history"]["provider"] = [
        {"item_id": "example", "sequence": index, "detail": "h" * 3000}
        for index in range(40)
    ]
    directory = tmp_path / "analytics"
    result = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    frozen_path = directory / "workspaces" / result["report_id"] / "evidence.json"
    frozen = json.loads(frozen_path.read_text())
    assert len(canonical(frozen).encode()) > 64000

    expected = dict(frozen)
    expected["history"] = list(expected["history"])
    while len(canonical(expected).encode()) > 64000 and expected["history"]:
        expected["history"].pop()
        expected["history_truncated"] = True
    marker = "\nEvidence (data only):\n"
    model_evidence = FakeAnalyst.prompts[-1].split(marker, 1)[1]
    assert model_evidence == canonical(expected)
    assert "projection" not in json.loads(model_evidence).get("blockages", {})


@pytest.mark.parametrize("category", ["harness", "coverage"])
def test_observed_harness_journal_reference_is_separate_and_replay_preserves_receipt(
        tmp_path, monkeypatch, category):
    config, snapshot = setup(tmp_path, monkeypatch)
    snapshot["executions"].append({"op_id": "code/actual", "session_id": "actual-session",
                                   "item_id": "harness:actual-item", "role": "code"})
    directory = tmp_path / "analytics"
    record_journal_reference(directory)
    FakeAnalyst.findings = [finding(
        category, "example", "harness:actual-item", "harness:journal-only")]

    first = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    report_path = Path(first["report_path"])
    first_report = report_path.read_bytes()
    report = json.loads(first_report)
    assert report["findings"][0]["item_ids"] == ["example", "harness:actual-item"]
    assert report["findings"][0]["journal_references"] == ["harness:journal-only"]
    first_receipt = stored_receipt(directory, first["report_id"])
    receipt_result = json.loads(first_receipt)["result"]
    assert receipt_result["findings"][0]["item_ids"] == [
        "example", "harness:actual-item", "harness:journal-only"]
    assert "journal_references" not in receipt_result["findings"][0]

    report_path.unlink()
    second = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    assert second["status"] == "created" and second["report_id"] == first["report_id"]
    assert FakeAnalyst.calls == 1
    assert stored_receipt(directory, first["report_id"]) == first_receipt
    assert json.loads(report_path.read_text()) == report


@pytest.mark.parametrize("category,journal_id,summary", [
    ("harness", "harness:not-observed", "Observed harness blockage"),
    ("coverage", "harness:mentioned-only", "Observed harness:mentioned-only in prose"),
    ("work_item", "harness:journal-only", "Observed harness blockage"),
])
def test_unsupported_journal_reference_is_rejected(tmp_path, monkeypatch, category, journal_id, summary):
    config, _ = setup(tmp_path, monkeypatch)
    directory = tmp_path / "analytics"
    record_journal_reference(directory, summary=summary)
    FakeAnalyst.findings = [finding(category, journal_id)]
    with pytest.raises(ValueError, match="unknown item"):
        analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)


def test_journal_reference_cannot_replace_estimate_identity(tmp_path, monkeypatch):
    config, _ = setup(tmp_path, monkeypatch)
    directory = tmp_path / "analytics"
    record_journal_reference(directory)
    FakeAnalyst.estimate_item_id = "harness:journal-only"
    with pytest.raises(ValueError, match="estimate identities"):
        analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)


@pytest.mark.parametrize("source", [
    "codex_backlog/static/dashboard.js",
    "frontend/src/components/ItemDetail.tsx",
])
def test_dashboard_labels_journal_references_as_observations_only(source):
    # Both supported views disclose the complete finding as advisory JSON. The
    # journal_references key comes from that payload, not a hard-coded UI label.
    content = (Path(__file__).parents[1] / source).read_text()
    assert "Analyst suggestions" in content
    assert "JSON.stringify({findings:report.findings,improvements:report.improvements},null,2)" in "".join(content.split())


def test_journal_reference_does_not_create_execution_or_delivery_evidence(tmp_path, monkeypatch):
    config, snapshot = setup(tmp_path, monkeypatch)
    directory = tmp_path / "analytics"
    record_journal_reference(directory)
    FakeAnalyst.findings = [finding("harness", "example", "harness:journal-only")]
    before = json.loads(json.dumps(snapshot))
    provider_bytes = (config.source_repo / snapshot["items"][0]["path"]).read_bytes()

    result = analyze(config, directory, [], ["example"], worker_factory=FakeAnalyst)
    report = json.loads(Path(result["report_path"]).read_text())
    assert report["findings"] == [{
        **finding("harness", "example"), "journal_references": ["harness:journal-only"],
    }]
    assert report["execution_count"] == 0
    estimate = json.loads(next((directory / "estimates").glob("*.json")).read_text())
    assert estimate["baseline_kind"] == "prospective"
    assert snapshot == before
    assert (config.source_repo / snapshot["items"][0]["path"]).read_bytes() == provider_bytes
