"""Current execution boundaries, real Codex metadata shapes, and bounded I/O."""
import json
import sqlite3
from pathlib import Path

import pytest

from codex_backlog.execution_usage import ExecutionUsageCollector, estimate


def event(kind, payload, at=100):
    return {"type": kind, "timestamp": f"1970-01-01T00:{int(at // 60):02}:{int(at % 60):02}Z", "payload": payload}


def usage(total, last=None, at=101):
    return event("event_msg", {"type": "token_count", "info": {"total_token_usage": total, "last_token_usage": last or total}}, at)


def totals(i=100, c=40, o=10):
    return {"input_tokens": i, "cached_input_tokens": c, "output_tokens": o,
            "reasoning_output_tokens": 3 if o else 0, "cache_write_input_tokens": 0}


def turn(name="turn", model="gpt-6.1-sol", at=100):
    return [event("event_msg", {"type": "task_started", "turn_id": name, "started_at": at}, at),
            event("turn_context", {"turn_id": name, "model": model}, at)]


class Fixture:
    def __init__(self, root):
        self.root = root
        (root / "sessions").mkdir()
        self.db = sqlite3.connect(root / "state_5.sqlite")
        self.db.executescript("CREATE TABLE threads(id TEXT PRIMARY KEY,rollout_path TEXT,created_at INTEGER); CREATE TABLE thread_spawn_edges(parent_thread_id TEXT,child_thread_id TEXT);")
        self.runtime = {"agents": [{"id": "invocation", "item": "item", "role": "development", "started_at": 100}]}
        self.app = {"invocations": [{"invocation_id": "invocation", "item_id": "item", "threads": ["root"], "fresh_threads": ["root"], "turns": [["root", "turn"]]}]}

    def thread(self, name, events, parent=None, created=100):
        path = self.root / "sessions" / (name + ".jsonl")
        self.db.execute("INSERT INTO threads VALUES(?,?,?)", (name, str(path), created))
        if parent:
            self.db.execute("INSERT INTO thread_spawn_edges VALUES(?,?)", (parent, name))
        self.db.commit()
        path.write_text("")
        self.append(name, [event("session_meta", {"id": name}), *events])
        return path

    def append(self, name, events):
        with (self.root / "sessions" / (name + ".jsonl")).open("a") as stream:
            stream.write("".join(json.dumps(e) + "\n" for e in events))

    def collect(self, collector):
        return collector.collect(self.runtime, self.app)[0]


@pytest.fixture
def data(tmp_path):
    fixture = Fixture(tmp_path)
    yield fixture
    fixture.db.close()


def test_live_counts_once_subsets_cost_and_incremental_reads(data):
    u = totals()
    path = data.thread("root", [*turn(), usage(u), usage(u)])
    collector = ExecutionUsageCollector(data.root)
    row = data.collect(collector)
    assert row["tokens"] == 110  # Cached input and reasoning output are subsets.
    assert row["cost_usd"] == pytest.approx((60 * 2 + 40 * .1 + 10 * 10) / 1e6)
    assert row["measurement_status"] == "measured"
    assert collector.bytes_read == path.stat().st_size
    assert data.collect(collector) == row
    assert collector.bytes_read == collector.events_processed == 0
    old_size = path.stat().st_size
    data.append("root", [usage(totals(200, 80, 20), u, at=102)])
    assert data.collect(collector)["tokens"] == 220
    assert collector.bytes_read == path.stat().st_size - old_size
    assert collector.events_processed == 1
    assert data.collect(ExecutionUsageCollector(data.root))["tokens"] == 220


def test_verified_markers_follow_complete_native_history_across_reads(data):
    marker = event("compacted", {}, 102)
    close = event("event_msg", {"type": "task_complete", "turn_id": "turn"}, 120)
    path = data.thread("root", [*turn(), marker])
    collector = ExecutionUsageCollector(data.root)

    def read(reader=collector):
        rows = reader.collect(data.runtime, data.app, include_turns=True)[0]["turns"]
        assert rows[0]["samples"] == 0
        return rows[0]["native_compaction_markers"]

    assert read() is None
    with path.open("a") as stream:
        stream.write(json.dumps(marker))
    assert read() is None
    with path.open("a") as stream:
        stream.write("\n")
    data.append("root", [close])
    assert read() == 2
    assert read(ExecutionUsageCollector(data.root)) == 2

    identity = event("session_meta", {"id": "root"})
    path.write_text("".join(json.dumps(row) + "\n" for row in [identity, *turn(), close]))
    assert read() == 0
    replacement = path.with_suffix(".new")
    replacement.write_text("".join(json.dumps(row) + "\n" for row in [identity, *turn(), marker, close]))
    replacement.replace(path)
    assert read() == 1


@pytest.mark.parametrize("absorbed", [False, True])
def test_compaction_response_counted_once_across_incremental_and_restarted_reads(data, absorbed):
    unit = totals()
    zero = dict.fromkeys(unit, 0)
    double = {key: value * 2 for key, value in unit.items()}
    triple = {key: value * 3 for key, value in unit.items()}

    def exact(identity, total):
        return event("token_usage_record", {
            "thread_id": "root", "session_id": "root", "turn_id": "turn",
            "response_id": identity, "usage": unit, "thread_token_usage": total,
        })

    data.thread("root", [*turn(), usage(unit), exact("compact-response", double), event("compacted", {})])
    collector = ExecutionUsageCollector(data.root)
    first = data.collect(collector)
    assert first["tokens"] == 110
    data.append("root", [usage(unit, zero), exact("compact-response", double),
                         event("compacted", {}), usage(unit, zero)])
    assert data.collect(collector)["tokens"] == 220
    data.append("root", [exact("next-response", triple),
                         usage(triple if absorbed else double, unit)])
    result = data.collect(collector)
    assert result["tokens"] == 330
    assert result["cost_usd"] == pytest.approx(first["cost_usd"] * 3)
    assert result["measurement_status"] == "measured"
    assert not result["gaps"]
    assert data.collect(ExecutionUsageCollector(data.root)) == result

    if not absorbed:
        data.append("root", [usage(triple, unit)])
        partial = data.collect(collector)
        assert partial["tokens"] == 330
        assert "ambiguous_compaction_usage_overlap" in partial["gaps"]


@pytest.mark.parametrize("has_preceding_response", [False, True])
def test_compaction_does_not_count_a_response_arriving_after_the_marker(data, has_preceding_response):
    unit = totals()
    payload = {"thread_id": "root", "session_id": "root", "turn_id": "turn",
               "response_id": "before-marker", "usage": unit,
               "thread_token_usage": {key: value * 2 for key, value in unit.items()}}
    preceding = [event("token_usage_record", payload)] if has_preceding_response else []
    data.thread("root", [*turn(), usage(unit), *preceding, event("compacted", {}),
                         event("token_usage_record", {**payload, "response_id": "after-marker"}),
                         usage(unit, dict.fromkeys(unit, 0))])
    row = ExecutionUsageCollector(data.root).collect(data.runtime, data.app, include_turns=True)[0]
    assert row["tokens"] == 110
    assert row["cost_usd"] == pytest.approx((60 * 2 + 40 * .1 + 10 * 10) / 1e6)
    assert row["turns"][0]["exact_requests"] == 1
    assert "ambiguous_compaction_usage_overlap" in row["gaps"]


def test_reused_thread_baseline_and_new_attempt(data):
    data.thread("root", [*turn("old", at=50), usage(totals(1000, 400, 100), at=51),
                         *turn(), usage(totals(1100, 440, 110), totals(), at=101)])
    collector = ExecutionUsageCollector(data.root)
    assert data.collect(collector)["tokens"] == 110
    data.append("root", [*turn("next", at=150), usage(totals(1200, 480, 120), totals(), at=151)])
    data.app["invocations"][0].update(invocation_id="next-invocation", fresh_threads=[], turns=[["root", "next"]])
    data.runtime["agents"][0].update(id="next-invocation", started_at=150)
    row = data.collect(collector)
    assert row["tokens"] == 110
    assert row["execution_id"] == "next-invocation"
    assert row["started_at"] == 150


def test_concurrent_child_threads_share_one_wall_clock_and_mixed_rates(data):
    data.thread("root", [*turn(), usage(totals())])
    data.thread("child", [*turn("child-turn", "gpt-6-luna", 105), usage(totals(), at=106)], "root")
    data.thread("old-child", [*turn("old", at=50), usage(totals(), at=51),
                              *turn("independent", at=110), usage(totals(600, 40, 10), totals(500, 0, 0), at=111)], "root", created=50)
    data.thread("unrelated", [*turn(), usage(totals(5000))])
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["tokens"] == 220
    assert row["thread_count"] == 2
    assert row["started_at"] == 100
    assert row["models"] == ["gpt-6-luna", "gpt-6.1-sol"]
    assert row["cost_usd"] == pytest.approx((224 + 11.4) / 1e6)


def test_unknown_model_measured_zero_missing_usage_and_partial_prices(data):
    data.thread("root", [*turn(model="unknown")])
    collector = ExecutionUsageCollector(data.root)
    assert data.collect(collector)["tokens"] is None
    data.append("root", [usage(totals(0, 0, 0))])
    row = data.collect(collector)
    assert row["tokens"] == 0
    assert row["measurement_status"] == "recorded_zero"
    assert row["cost_usd"] is None
    assert row["cost_status"] == "missing_rates"
    data.append("root", [*turn(model="gpt-6-luna"), usage(totals())])
    row = data.collect(collector)
    assert row["cost_status"] == "partial"
    assert row["cost_usd"] > 0


def test_long_context_prices_and_unknown_write_lifetime():
    assert estimate("gpt-6.1-sol", totals(300000, 100000, 1000), 300000)[0] == pytest.approx(.835)
    assert estimate("gpt-6-astra", totals(300000, 100000, 1000), 300000)[0] == pytest.approx(4.275)
    assert estimate("gpt-6.1-sol", {**totals(), "cache_write_input_tokens": 20}, 100)[0] is None
    assert estimate("gpt-6-sol", totals(), 100)[0] == pytest.approx(228 / 1e6)
    assert estimate("gpt-5.6-luna", totals(), 100)[0] == pytest.approx(24.8 / 1e6)


@pytest.mark.parametrize("model,expected", [
    ("gpt-5.6-sol", .62), ("gpt-6.2-astra", .896), ("gpt-6.3-astra", .896), ("gpt-6.2-sol", .224),
])
def test_current_standard_rates_include_cache_discount(model, expected):
    # The 100K input includes 40K cache hits, not an extra 40K input.
    value, gap = estimate(model, totals(100_000, 40_000, 10_000), 100_000)
    assert gap is None
    assert value == pytest.approx(expected)


@pytest.mark.parametrize("model,expected", [
    ("gpt-5.6-sol", 2.145), ("gpt-6.2-astra", 3.34), ("gpt-6.3-astra", 3.34), ("gpt-6.2-sol", .835),
])
def test_updated_models_keep_full_request_long_context_pricing(model, expected):
    value, gap = estimate(model, totals(300_000, 100_000, 1_000), 300_000)
    assert gap is None
    assert value == pytest.approx(expected)


def test_rotation_incomplete_lines_budget_and_missing_index(data):
    path = data.thread("root", [*turn(), usage(totals())])
    collector = ExecutionUsageCollector(data.root, byte_budget=200)
    assert "catching_up" in data.collect(collector)["gaps"]
    collector.byte_budget = 100000
    expected = data.collect(collector)
    with path.open("a") as stream:
        stream.write('{"type":')
    assert data.collect(collector)["tokens"] == expected["tokens"]
    assert "catching_up" in data.collect(collector)["gaps"]
    path.write_text(json.dumps(event("session_meta", {"id": "root"})) + "\n")
    assert data.collect(collector)["tokens"] is None
    data.db.close()
    (data.root / "state_5.sqlite").unlink()
    assert data.collect(collector)["gaps"] == ["linked_usage_unavailable"]


def test_start_available_before_tokens_and_no_unrelated_thread_lookup(data):
    data.thread("root", [], created=99)
    data.runtime["agents"][0].pop("started_at")
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["started_at"] == 99
    assert row["tokens"] is None
    data.app["invocations"][0]["item_id"] = "someone-else"
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["gaps"] == ["missing_execution_thread_binding"]


def test_forked_child_excludes_embedded_parent_history(data):
    data.thread("root", [*turn(), usage(totals())])
    path = data.thread("child", [], "root")
    inherited = [event("session_meta", {"id": "child", "forked_from_id": "root", "timestamp": "1970-01-01T00:01:45Z"}, 105),
                 event("session_meta", {"id": "root"}, 105), *turn(at=100), usage(totals(9000, 100, 20), at=105),
                 event("compacted", {}, 105),
                 event("event_msg", {"type": "thread_settings_applied", "thread_id": "child"}, 105),
                 *turn("child-turn", "gpt-6-luna", 105), usage(totals(), at=106),
                 event("event_msg", {"type": "task_complete", "turn_id": "child-turn"}, 110)]
    path.write_text("".join(json.dumps(e) + "\n" for e in inherited))
    row = ExecutionUsageCollector(data.root).collect(data.runtime, data.app, include_turns=True)[0]
    assert row["tokens"] == 220
    assert row["cost_status"] == "estimated"
    assert not row["gaps"]
    assert {turn["thread_id"]: turn["native_compaction_markers"] for turn in row["turns"]} == {
        "root": None, "child": 0}


def test_explicit_binding_can_resume_an_older_child(data):
    data.thread("root", [*turn(), usage(totals())])
    data.thread("reused", [*turn("old", at=50), usage(totals(), at=51),
                           *turn("resumed", at=101), usage(totals(200, 80, 20), totals(), at=102)], "root", created=50)
    binding = data.app["invocations"][0]
    binding["threads"].append("reused")
    binding["turns"].append(["reused", "resumed"])
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["tokens"] == 220
    assert row["thread_count"] == 2


@pytest.mark.parametrize('role', ['merge', 'access', 'recovery'])
def test_each_active_role_uses_its_own_invocation_binding(data, role):
    data.thread('root', [*turn(), usage(totals())])
    data.thread('other', [*turn('other-turn'), usage(totals(500, 100, 20))])
    data.runtime['agents'].append({'id': 'other-invocation', 'item': 'item',
                                   'role': role, 'started_at': 105})
    data.app['invocations'].append({'invocation_id': 'other-invocation', 'item_id': 'item',
                                    'threads': ['other'], 'fresh_threads': ['other'],
                                    'turns': [['other', 'other-turn']]})
    collector = ExecutionUsageCollector(data.root)
    rows = collector.collect(data.runtime, data.app)
    assert [(r['execution_id'], r['tokens']) for r in rows] == [('invocation', 110), ('other-invocation', 520)]
    assert rows[1]['started_at'] == 105
    assert rows[1]['cost_usd'] == pytest.approx(.00101)
    data.runtime['agents'] = data.runtime['agents'][1:]
    assert [r['execution_id'] for r in collector.collect(data.runtime, data.app)] == ['other-invocation']
    assert set(collector.states) == {'other'}


@pytest.mark.parametrize('failed_first', [True, False])
def test_item_notice_waits_for_every_current_execution(data, tmp_path, failed_first):
    from codex_backlog.notifications import NotificationStore, notification_scope

    data.thread('root', [*turn(), usage(totals())])
    broken = {'id': 'broken', 'item': 'item', 'role': 'access', 'started_at': 100}
    data.runtime['agents'].insert(0 if failed_first else 1, broken)
    data.app['invocations'].append({'invocation_id': 'broken', 'item_id': 'item',
        'threads': ['missing'], 'fresh_threads': ['missing'], 'turns': [['missing', 'scan']]})
    store = NotificationStore(tmp_path / 'notices')
    collector = ExecutionUsageCollector(data.root)
    with notification_scope(store):
        collector.collect(data.runtime, data.app)
        notice = store.snapshot()['items'][0]
        assert notice['resolved_at'] is None
        identifier = notice['id']
        store.read([identifier])
        collector.collect(data.runtime, data.app)
        repeated = store.snapshot()['items'][0]
        assert repeated['id'] == identifier
        assert repeated['occurrences'] == 1
        assert repeated['unread'] is False
        assert repeated['resolved_at'] is None
        # Historical enrichment must not resolve a current failure from a subset.
        collector.collect({'agents': [data.runtime['agents'][1 if failed_first else 0]]},
                          data.app, include_turns=True)
        assert store.snapshot()['items'][0]['resolved_at'] is None
        data.thread('missing', [*turn('scan'), usage(totals())])
        collector.collect(data.runtime, data.app)
        recovered = store.snapshot()['items'][0]
        assert recovered['id'] == identifier
        assert recovered['occurrences'] == 1
        assert recovered['resolved_at'] is not None
        assert recovered['unread'] is True
    store.db.close()


def test_pending_binding_does_not_prove_item_notice_recovery(data, tmp_path):
    from codex_backlog.notifications import NotificationStore, notification_scope

    data.thread('root', [*turn(), usage(totals())])
    data.runtime['agents'].append({'id': 'pending', 'item': 'item', 'started_at': 100})
    store = NotificationStore(tmp_path / 'notices')
    store.report('execution_usage.item', 'Current execution usage is incomplete', 'Check usage.', ValueError())
    identifier = store.snapshot()['items'][0]['id']
    store.read([identifier])
    with notification_scope(store):
        data.collect(ExecutionUsageCollector(data.root))
    notice = store.snapshot()['items'][0]
    assert notice['id'] == identifier
    assert notice['resolved_at'] is None
    assert notice['unread'] is False
    store.db.close()


def app_record(**changes):
    return {"source_kind": "app_server", "identity_kind": "explicit",
            "invocation_id": "invocation", "item_id": "item", "thread_id": "root",
            "turn_id": "turn", "usage": totals(), "measurement_status": "measured", **changes}


def test_absent_index_uses_bound_stream_without_claiming_full_coverage(data):
    data.app["records"] = [app_record(), app_record()]
    collector = ExecutionUsageCollector(data.root)
    row = data.collect(collector)
    assert row["tokens"] == 110
    assert row["measurement_status"] == "partial"
    assert row["root_measurement_status"] == "measured"
    assert row["measurement_source"] == "app_server"
    assert row["cost_usd"] is None
    assert row["thread_count"] == 1
    assert {"unverified_persistence_mode", "unobserved_descendant_usage"} <= set(row["gaps"])
    assert data.collect(collector) == row
    assert data.collect(ExecutionUsageCollector(data.root)) == row
    # Delayed persistence replaces, rather than adds to, the stream measurement.
    data.thread("root", [*turn(), usage(totals(200, 40, 20))])
    recovered = data.collect(collector)
    assert recovered["tokens"] == 220
    assert recovered["measurement_status"] == "measured"
    assert recovered["cost_usd"] is not None


@pytest.mark.parametrize("change", [
    {"item_id": "other"}, {"invocation_id": "other"}, {"thread_id": "other"},
    {"turn_id": "other"}, {"identity_kind": "inferred"}, {"source_kind": "ledger"},
    {"measurement_status": "ambiguous"}, {"usage": {}},
])
def test_stream_fallback_requires_exact_validated_measurement(data, change):
    data.app["records"] = [app_record(**change)]
    assert data.collect(ExecutionUsageCollector(data.root))["tokens"] is None


def test_conflicting_stream_rows_are_not_added_or_selected(data):
    data.app["records"] = [app_record(), app_record(usage=totals(200))]
    assert data.collect(ExecutionUsageCollector(data.root))["tokens"] is None


def test_stream_counts_unique_bound_turns_and_reports_missing_turns(data):
    data.app["invocations"][0]["turns"].append(["root", "next"])
    data.app["records"] = [app_record(), app_record(),
                           app_record(thread_id="unrelated", invocation_id="other", usage=totals(9000))]
    collector = ExecutionUsageCollector(data.root)
    partial = data.collect(collector)
    assert partial["tokens"] == 110
    assert partial["root_measurement_status"] == "partial"
    assert "incomplete_root_usage" in partial["gaps"]
    data.app["records"].append(app_record(turn_id="next", usage=totals(200, 40, 20)))
    complete = data.collect(collector)
    assert complete["tokens"] == 330
    assert complete["root_measurement_status"] == "measured"
    assert "incomplete_root_usage" not in complete["gaps"]
    assert complete["thread_count"] == 1


def test_stream_retains_partial_source_coverage_with_known_counters(data):
    data.app["records"] = [app_record(measurement_status="partial", gap_codes=["missing_turn_baseline"])]
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["tokens"] == 110
    assert row["root_measurement_status"] == "partial"
    assert "missing_turn_baseline" in row["gaps"]


@pytest.mark.parametrize("values,expected,status", [(totals(0, 0, 0), 0, "recorded_zero"),
    ({"input_tokens": 25}, 25, "partial"), ({}, None, "missing")])
def test_stream_zero_partial_and_no_samples_stay_distinct(data, values, expected, status):
    data.app["records"] = [app_record(usage=values, measurement_status=status)]
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["tokens"] == expected
    if expected is not None:
        assert row["root_measurement_status"] == status
        assert row["measurement_status"] == "partial"
    else:
        assert row["measurement_status"] == "missing"


def test_stream_does_not_cover_corrupt_native_identity(data):
    path = data.thread("root", [*turn(), usage(totals())])
    path.write_text(json.dumps(event("session_meta", {"id": "other"})) + "\n")
    data.app["records"] = [app_record()]
    row = data.collect(ExecutionUsageCollector(data.root))
    assert row["tokens"] is None
    assert row["gaps"] == ["linked_usage_unavailable"]


def test_partial_stream_does_not_resolve_missing_persistence_notice(data, tmp_path):
    from codex_backlog.notifications import NotificationStore, notification_scope

    store = NotificationStore(tmp_path / "notices")
    collector = ExecutionUsageCollector(data.root)
    store.report("execution_usage.item", "Current execution usage is incomplete",
                 "Check the linked local Codex usage records. Backlog status is unaffected.", ValueError())
    with notification_scope(store):
        data.collect(collector)
        identifier = store.snapshot()["items"][0]["id"]
        store.read([identifier])
        data.app["records"] = [app_record()]
        assert data.collect(collector)["tokens"] == 110
        notice = store.snapshot()["items"][0]
        assert notice["id"] == identifier
        assert notice["unread"] is False
        assert notice["resolved_at"] is None
        assert notice["occurrences"] == 1
    store.db.close()


@pytest.mark.parametrize("values,expected,status", [(totals(), 110, "measured"),
    (totals(0, 0, 0), 0, "recorded_zero"), ({"input_tokens": 25}, 25, "partial"),
    ({}, None, "missing"), (None, None, "missing")])
def test_ephemeral_absence_resolves_only_the_old_notice_preserving_history(data, tmp_path, values, expected, status):
    from codex_backlog.notifications import NotificationStore, notification_scope

    store = NotificationStore(tmp_path / "notices")
    collector = ExecutionUsageCollector(data.root)
    with notification_scope(store):
        data.collect(collector)
        identifier = store.snapshot()["items"][0]["id"]
        store.read([identifier])
        data.app["invocations"][0]["thread_persistence"] = {"root": "ephemeral"}
        data.app["records"] = [] if values is None else [app_record(usage=values, measurement_status=status)]
        row = data.collect(collector)
        assert row["tokens"] == expected
        assert row["root_measurement_status"] == status
        assert row["cost_usd"] is None
        assert "linked_thread_not_indexed" not in row["gaps"]
        assert "unverified_persistence_mode" not in row["gaps"]
        assert "unobserved_descendant_usage" in row["gaps"]
        assert data.collect(ExecutionUsageCollector(data.root)) == row
        notice = store.snapshot()["items"][0]
        assert notice["id"] == identifier
        assert notice["unread"] is False
        assert notice["resolved_at"] is not None
        assert notice["occurrences"] == 1
    store.db.close()


@pytest.mark.parametrize("failure", ["persistent", "unknown", "invalid_stream", "corrupt_native", "sibling", "mixed_roots", "broken_index"])
def test_ephemeral_marker_does_not_hide_real_or_unverified_failures(data, tmp_path, failure):
    from codex_backlog.notifications import NotificationStore, notification_scope

    binding = data.app["invocations"][0]
    binding["thread_persistence"] = {"root": "ephemeral"}
    data.app["records"] = [app_record()]
    if failure == "persistent":
        binding["thread_persistence"]["root"] = "persistent"
    elif failure == "unknown":
        binding["thread_persistence"] = {}
    elif failure == "invalid_stream":
        data.app["records"][0]["usage"] = {"input_tokens": -1}
    elif failure == "corrupt_native":
        data.thread("root", []).write_text("not json\n")
    elif failure == "sibling":
        data.runtime["agents"].append({"id": "other", "item": "item", "role": "merge", "started_at": 100})
        data.app["invocations"].append({"invocation_id": "other", "item_id": "item", "threads": ["other-root"]})
    elif failure == "mixed_roots":
        binding["threads"].append("other-root")
        binding["thread_persistence"]["other-root"] = "ephemeral"
        data.thread("other-root", []).write_text("not json\n")
    elif failure == "broken_index":
        data.db.execute("DROP TABLE threads")
        data.db.commit()
    store = NotificationStore(tmp_path / "notices")
    with notification_scope(store):
        data.collect(ExecutionUsageCollector(data.root))
        notices = store.snapshot()["items"]
        assert len(notices) == 1
        assert notices[0]["resolved_at"] is None
    store.db.close()
