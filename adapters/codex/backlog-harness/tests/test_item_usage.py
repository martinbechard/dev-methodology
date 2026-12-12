"""Item totals survive lifecycle changes, retries, source replay and restart."""
import pytest
from datetime import datetime, timezone

from codex_backlog.item_usage import ItemUsageCollector, interval_seconds
from test_execution_usage import Fixture, turn, usage, totals, event
from test_operational_usage import Journal
from codex_backlog.operational_usage import OperationalUsageCollector


def record(thread="root", turn_id="turn", invocation="invocation", start=100, end=120, item="item"):
    return {"item_id": item, "thread_id": thread, "turn_id": turn_id, "execution_id": thread,
            "invocation_id": invocation, "identity_kind": "explicit", "started_unix": start,
            "completed_unix": end, "usage": totals(), "measurement_status": "measured"}


@pytest.fixture
def data(tmp_path):
    fixture = Fixture(tmp_path)
    yield fixture
    fixture.db.close()


def collect(data, records, runtime=None, collector=None, status="Completed", sources=None):
    return (collector or ItemUsageCollector(data.root)).collect(
        [{"item_id": "item", "stored_state": status}],
        {"records": records, "generated_at": 200, "sources": sources or []}, data.app, runtime)[0]


@pytest.mark.parametrize("status", ["Ready", "Starting", "Running", "Waiting", "Blocked", "Holding", "Stalled",
                                  "User Action Required", "Awaiting Review", "Awaiting acceptance", "Completed", "Failed", "Abandoned"])
def test_historical_totals_all_statuses_and_restart(data, status):
    data.thread("root", [*turn(), usage(totals()), event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 120)])
    collector = ItemUsageCollector(data.root)
    row = collect(data, [record()], collector=collector, status=status)
    assert row["tokens"] == 110
    assert row["cost_usd"] == pytest.approx(.000224)
    assert row["duration_seconds"] == 20
    assert row["active_execution_ids"] == []
    assert collect(data, [record()], collector=collector, status=status) == row
    assert collect(data, [record()], status=status) == row


def test_multiple_attempts_reused_thread_and_parent_child_once(data):
    data.thread("root", [*turn(), usage(totals()), *turn("retry", at=150), usage(totals(200, 80, 20), totals(), 151)])
    data.thread("child", [*turn("child-turn", at=105), usage(totals(), at=106)], "root", created=105)
    data.app["invocations"].append({"invocation_id": "retry", "item_id": "item", "threads": ["root"], "fresh_threads": [], "turns": [["root", "retry"]]})
    data.app["invocations"].append({"invocation_id": "child", "item_id": "item", "threads": ["child"], "fresh_threads": ["child"], "turns": [["child", "child-turn"]]})
    records = [record(), record(turn_id="retry", invocation="retry", start=150, end=170),
               record(thread="child", turn_id="child-turn", invocation="child", start=105, end=115)]
    row = collect(data, records)
    assert row["tokens"] == 330
    assert row["cost_usd"] == pytest.approx(.000672)
    assert row["duration_seconds"] == 40  # Child interval overlaps; retry wait is excluded.
    assert row["turn_count"] == 3
    assert collect(data, records * 2)["tokens"] == 330


def test_native_marker_ledger_keeps_one_observation_without_pricing(data):
    def close(name, at):
        return event("event_msg", {"type": "task_complete", "turn_id": name}, at)

    data.thread("root", [*turn(), usage(totals()), close("turn", 120)])
    child = data.thread("child", [*turn("child-turn", at=105), event("compacted", {}, 106),
                                  close("child-turn", 110)], "root", created=105)
    data.app["invocations"].append({"invocation_id": "child", "item_id": "item",
        "threads": ["child"], "fresh_threads": ["child"], "turns": [["child", "child-turn"]]})
    records = [record(), record(thread="child", turn_id="child-turn", invocation="child", start=105, end=110),
               record(thread="fallback", invocation="fallback")]
    collector = ItemUsageCollector(data.root, repository=data.root, directory=data.root / "analytics")
    row = collect(data, records, collector=collector)
    assert row["tokens"] == 330  # Existing stream totals still apply when the native turn has no usage.
    assert row["cost_usd"] == pytest.approx(.000224)

    def counts():
        return sorted((row["compaction_completed_unix"], row["native_compaction_markers"])
                      for row in collector.turn_records() if row["compaction_only"])

    assert counts() == [(110, 1), (120, None)]
    root, = [row for row in collector.turn_records() if not row["compaction_only"]]
    assert root["native_compaction_markers"] == 0
    child.write_text(child.read_text().rsplit("\n", 2)[0] + "\n")
    collector = ItemUsageCollector(data.root, byte_budget=1, repository=data.root,
                                   directory=data.root / "analytics")
    collect(data, records, collector=collector)
    assert counts() == [(110, 1), (120, None)]


def test_closed_descendant_without_usage_keeps_dated_unknown_after_restart(data):
    data.thread("root", [*turn(), usage(totals()),
                         event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 120)])
    data.thread("child", [event("turn_context", {"turn_id": "child-turn"}, 105),
                          event("event_msg", {"type": "task_complete", "turn_id": "child-turn"}, 110)],
                "root", created=105)
    directory = data.root / "analytics"
    for byte_budget in (100_000, 1):
        collector = ItemUsageCollector(data.root, byte_budget=byte_budget, repository=data.root, directory=directory)
        row = collect(data, [record()], collector=collector)
        assert row["turn_count"] == 1
        assert row["cost_usd"] == pytest.approx(.000224)
        child, = [row for row in collector.turn_records() if row["compaction_only"]]
        assert child["compaction_completed_unix"] == 110
        assert child["native_compaction_markers"] is None


def test_live_updates_stop_without_wait_time_and_resume(data):
    data.thread("root", [*turn(), usage(totals())])
    runtime = {**data.runtime, "heartbeat": 110}
    first = collect(data, [record(end=None)], runtime)
    assert first["duration_seconds"] == 10
    assert first["active_execution_ids"] == ["invocation"]
    runtime["heartbeat"] = 115
    assert collect(data, [record(end=None)], runtime)["duration_seconds"] == 15
    finished = collect(data, [record(end=120)])
    assert finished["duration_seconds"] == 20
    assert finished["active_execution_ids"] == []


def test_zero_no_execution_missing_and_partial_history(data):
    missing = collect(data, [{**record(), "usage": {}, "measurement_status": "missing"}])
    assert missing["tokens"] is None
    assert missing["measurement_status"] == "missing"
    data.thread("root", [*turn(), usage(totals(0, 0, 0))])
    zero = collect(data, [{**record(), "usage": totals(0, 0, 0)}])
    assert zero["tokens"] == zero["cost_usd"] == 0
    assert zero["measurement_status"] == "recorded_zero"
    partial = collect(data, [record()], sources=[{"result": "partial"}])
    assert partial["measurement_status"] == "partial"
    assert partial["cost_status"] == "partial"


def test_unavailable_local_history_keeps_canonical_measurements(data):
    row = collect(data, [record()])
    assert row["tokens"] == 110
    assert row["cost_usd"] is None
    assert row["measurement_status"] == "partial"
    assert row["duration_seconds"] == 20


def test_union_intervals():
    assert interval_seconds([(0, 10), (5, 20), (25, 30), (25, 28)]) == 25


def test_unfinished_historical_parent_does_not_absorb_later_children(data):
    data.thread("root", [*turn(), usage(totals())])
    data.thread("later", [*turn("later", at=200), usage(totals(9000), at=201)], "root", created=200)
    row = collect(data, [record(end=None)])
    assert row["tokens"] == 110
    assert row["measurement_status"] == "partial"
    assert row["duration_seconds"] is None


def test_child_with_explicit_other_item_attribution_is_excluded(data):
    data.thread("root", [*turn(), usage(totals())])
    data.thread("child", [*turn("other", at=105), usage(totals(9000), at=106)], "root", created=105)
    row = collect(data, [record(), record(thread="child", turn_id="other", invocation="other", item="other")])
    assert row["tokens"] == 110


def test_conflicting_canonical_turn_cannot_be_overridden(data):
    data.thread("root", [*turn(), usage(totals())])
    row = collect(data, [{**record(), "usage": {}, "measurement_status": "ambiguous"}])
    assert row["tokens"] is None
    assert row["cost_usd"] is None


def test_absent_native_history_exposes_stream_execution_without_double_counting(data):
    records = [{**record(), "source_kind": "app_server"}]
    collector = ItemUsageCollector(data.root)
    row = collect(data, records, collector=collector)
    assert row["tokens"] == 110
    assert row["measurement_status"] == "partial"
    assert row["cost_usd"] is None
    assert "unobserved_descendant_usage" in row["gaps"]
    assert not collector.saved_turns  # Stream turns remain canonical, not native snapshots.
    assert collect(data, records * 2, collector=collector) == row
    assert collect(data, records) == row


@pytest.mark.parametrize("status", ["Ready", "Starting", "Running", "Waiting", "Blocked", "Holding", "Stalled",
                                  "User Action Required", "Awaiting Review", "Awaiting acceptance", "Completed", "Failed", "Abandoned"])
def test_no_execution_evidence_is_independent_of_lifecycle(data, status):
    data.app["invocations"] = []
    row = collect(data, [], status=status)
    assert row["measurement_status"] == "no_execution_recorded"
    assert row["tokens"] is row["cost_usd"] is row["duration_seconds"] is None
    assert row["execution_count"] == 0


@pytest.mark.parametrize("status", ["Ready", "Blocked", "Holding", "Completed"])
def test_explicit_attribution_without_measurements_is_missing_history(data, status):
    row = collect(data, [], status=status)
    assert row["measurement_status"] == "missing"
    assert row["execution_count"] == 1
    assert row["tokens"] is row["cost_usd"] is row["duration_seconds"] is None
    # Attribution to a different item is not execution evidence for this item.
    data.app["invocations"][0]["item_id"] = "other"
    assert collect(data, [], status=status)["measurement_status"] == "no_execution_recorded"


def test_incomplete_sources_cannot_establish_no_execution(data):
    data.app["invocations"] = []
    row = collect(data, [], status="Holding", sources=[{"result": "partial"}])
    assert row["measurement_status"] == "missing"
    assert row["gaps"] == ["incomplete_history_sources"]


def test_current_invocation_attribution_overrides_saved_turn_after_restart(data, tmp_path):
    data.thread("root", [*turn(), usage(totals()), event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 120)])
    def collector():
        return ItemUsageCollector(data.root, repository=tmp_path, directory=tmp_path / "retained")
    assert collect(data, [record()], collector=collector())["tokens"] == 110
    data.app["invocations"][0]["item_id"] = "other"
    row = collect(data, [], collector=collector(), status="Ready")
    assert row["tokens"] is row["cost_usd"] is row["duration_seconds"] is None
    assert row["measurement_status"] == "no_execution_recorded"
    assert row["execution_count"] == row["turn_count"] == 0


def test_bounded_backfill_progresses_past_a_growing_first_execution(data):
    records = []
    items = []
    data.app["invocations"] = []
    for i in range(3):
        identity = f"thread-{i}"
        data.thread(identity, [*turn(), usage(totals())])
        records.append(record(thread=identity, invocation=identity, item=identity))
        items.append({"item_id": identity, "stored_state": "Completed"})
    collector = ItemUsageCollector(data.root, byte_budget=1000)
    for _ in range(12):
        data.append("thread-0", [event("response_item", {"padding": "x" * 1100})])
        rows = collector.collect(items, {"records": records, "generated_at": 200}, data.app, None)
    assert all(row["cost_usd"] == pytest.approx(.000224) for row in rows)
    assert all(row["tokens"] == 110 for row in rows)


def test_journal_recovers_deleted_output_and_native_measurements_survive_restart(data):
    journal = Journal(data.root)
    identity = 'a' * 32
    journal.start(request={'role': 'development', 'item': {'id': 'item'}}, at=datetime.fromtimestamp(100, timezone.utc))
    journal.usage(cachedInputTokens=40, at=datetime.fromtimestamp(101, timezone.utc))
    journal.append('agent_exited', exit_code=0, at=datetime.fromtimestamp(120, timezone.utc))
    native = data.thread(identity, [*turn(), usage(totals()),
        event('event_msg', {'type': 'task_complete', 'turn_id': 'turn'}, 120)])
    journal.collect()
    retained = journal.collector.item_records()
    assert len(retained) == 1 and retained[0]['item_id'] == 'item'
    # No output.log is present. The durable journal provides the native linkage.
    collector = ItemUsageCollector(data.root, repository=journal.project, directory=journal.storage)
    items = [{'item_id': 'item', 'stored_state': 'Completed'}]
    row = collector.collect(items, {'records': []}, {}, None, retained)[0]
    assert row['tokens'] == 110
    assert row['cost_usd'] == pytest.approx(.000224)
    assert row['duration_seconds'] == 20
    native.unlink()
    journal.log.unlink()
    journal.collector = OperationalUsageCollector(journal.project, journal.storage)
    journal.collect()
    collector = ItemUsageCollector(data.root, repository=journal.project, directory=journal.storage)
    after = collector.collect(items, {'records': []}, {}, None, journal.collector.item_records())[0]
    assert after['tokens'] == row['tokens']
    assert after['cost_usd'] == row['cost_usd']
    assert after['duration_seconds'] == 20
    assert after['measurement_status'] == 'partial'
    assert journal.collect()['events'] == []  # Assigned work never becomes operational usage.


def test_durable_item_storage_rejects_foreign_repository(data):
    collector = ItemUsageCollector(data.root, repository=data.root, directory=data.root / 'analytics')
    collector.collect([], {}, {}, None)
    foreign = ItemUsageCollector(data.root, repository=data.root / 'foreign', directory=data.root / 'analytics')
    with pytest.raises(ValueError, match='bound repository'):
        foreign.collect([], {}, {}, None)


@pytest.mark.parametrize("old_version", [None, "2026-11-12"])
def test_stale_saved_prices_remain_unknown_until_full_replay(data, old_version):
    import json
    import sqlite3

    data.thread("root", [*turn(), usage(totals()),
                         event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 120)])
    storage = data.root / "analytics"
    def reader(budget=64_000_000):
        return ItemUsageCollector(data.root, budget, repository=data.root, directory=storage)
    initial = collect(data, [record()], collector=reader())
    with sqlite3.connect(storage / "item-usage.sqlite") as db:
        key, text = db.execute("SELECT identity,data FROM turns").fetchone()
        saved = json.loads(text)
        saved["measurement"]["pricing_version"] = old_version
        saved["measurement"]["cost_usd"] = 123.0
        db.execute("UPDATE turns SET data=? WHERE identity=?", (json.dumps(saved), key))
    for _ in range(2):
        partial = collect(data, [record()], collector=reader(1))
        assert partial["tokens"] == initial["tokens"]
        assert partial["cost_usd"] is None
        assert partial["cost_status"] == "unavailable"
        assert "stale_pricing" in partial["gaps"]
    refreshed = collect(data, [record()], collector=reader())
    assert refreshed["tokens"] == initial["tokens"]
    assert refreshed["cost_usd"] == initial["cost_usd"]
    assert "stale_pricing" not in refreshed["gaps"]
