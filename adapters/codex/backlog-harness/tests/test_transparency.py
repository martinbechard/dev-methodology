"""Transparency keeps unknowns and separates lifecycle evidence from liveness."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from codex_backlog.transparency import transparency_snapshot


class TransparencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.state = self.repo / "state"
        self.state.mkdir()
        self.raw = {"generated_at": "2026-09-28T17:00:00+00:00", "items": [{"item_id": "one", "stored_state": "Running", "effective_state": "Running", "eligible": False, "owner": "coder", "dependencies": []}], "executions": [], "history": {"provider": []}, "blockages": {"incidents": [], "errors": []}}

    def ledger(self, fixture=False, repository=None):
        db = sqlite3.connect(self.state / "effects.sqlite")
        db.executescript("CREATE TABLE effects(op_id TEXT,intent TEXT,receipt TEXT); CREATE TABLE observations(sequence INTEGER PRIMARY KEY,op_id TEXT,kind TEXT,recorded REAL);")
        config = {"mode": "fixture" if fixture else "live", "source_repo": str(repository or self.repo), "require_approval": True}
        db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/initialize", json.dumps({"config": config, "items": [{"item_id": "one", "max_attempts": 2}]}), json.dumps({"config": config})))
        for index, (name, receipt) in enumerate((("code", {"result": {"status": "COMPLETE"}}), ("test", {"returncode": 0}), ("review", {"result": {"verdict": "ACCEPT"}}))):
            op = "run/one/2/" + name
            db.execute("INSERT INTO effects VALUES(?,?,?)", (op, json.dumps({"prompt": "secret", "token": "never-show"}), json.dumps(receipt)))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", (op, "receipt", 1790600000 + index))
        db.commit()
        db.close()

    def snapshot(self):
        return transparency_snapshot(self.repo, [self.state], self.repo, self.raw)

    def test_timeline_treats_each_move_as_one_transition_and_omits_unchanged_status(self):
        history = self.raw["history"]["provider"]
        for commit, change, previous, state in (
            ("1", "A", None, "Ready"),
            ("2", "M", "Ready", "Ready"),
            ("3", "D", "Ready", "Ready"), ("3", "A", None, "Ready"),
            ("4", "D", "Ready", "Ready"), ("4", "A", None, "Blocked"),
            ("5", "M", "Blocked", "Ready"),
        ):
            history.append(dict(commit=commit, item_id="one", change=change, previous_status=previous,
                                previous_known=True, status=state, committed_unix=int(commit), reason="updated"))
        events = [e for e in self.snapshot()["items"][0]["timeline"] if e["stage"] == "provider"]
        self.assertEqual({(e["label"], e["evidence"]) for e in events},
                         {("Created as Ready", "commit:1"), ("Ready → Blocked", "commit:4"), ("Blocked → Ready", "commit:5")})
        self.assertEqual(len(events), 3)

    def test_running_provider_does_not_attest_live_worker(self):
        row = self.snapshot()["items"][0]
        self.assertEqual(row["activity"]["state"], "unknown")
        self.assertIsNone(row["activity"]["live_execution"])
        self.assertIsNone(row["attempts"]["current"])
        self.assertEqual(row["usage"]["stages"], [])

    def test_native_review_waiting_approval_and_retry_limit(self):
        self.ledger()
        before = (self.state / "effects.sqlite").read_bytes()
        output = self.snapshot()
        row = output["items"][0]
        self.assertEqual(row["activity"]["state"], "review_complete")
        self.assertEqual(row["attempts"]["current"], 2)
        self.assertIsNone(row["blocker"]["next_action"])
        self.assertEqual(row["attempts"]["maximum"], 2)
        self.assertTrue(row["attempts"]["exhausted"])
        self.assertEqual(row["verification"]["tests"], "passed")
        self.assertEqual(row["verification"]["delivery"], "unknown")
        self.assertNotIn("never-show", json.dumps(output))
        self.assertNotIn("prompt", json.dumps(output))
        self.assertEqual(before, (self.state / "effects.sqlite").read_bytes())

    def test_earlier_review_does_not_approve_new_attempt(self):
        self.ledger()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/3/code", "{}", None))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("run/one/3/code", "intent", 1790600100))
        row = self.snapshot()["items"][0]
        self.assertEqual(row["verification"]["review"], "unknown")
        self.assertEqual(row["activity"]["state"], "unknown")
        self.assertEqual(row["attempts"]["current"], 3)

    def test_fixture_does_not_prove_real_approval(self):
        self.ledger(fixture=True)
        self.assertEqual(self.snapshot()["items"][0]["verification"]["review"], "unknown")

    def test_other_repository_does_not_prove_real_approval(self):
        self.ledger(repository=self.repo / "other")
        self.assertEqual(self.snapshot()["items"][0]["verification"]["review"], "unknown")

    def test_usage_inclusive_subsets_not_double_counted_missing_unknown(self):
        self.raw["executions"] = [{"item_id": "one", "role": "code", "scope": "item", "started_unix": 100, "finished_unix": 120, "usage": {"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 30, "reasoning_output_tokens": 5}}, {"item_id": "one", "role": "code", "scope": "item", "usage": {}}]
        for row in self.raw["executions"]:
            row.update({"source_repository_match": True, "fixture": False, "evidence_kind": "live"})
        stage = self.snapshot()["items"][0]["usage"]["stages"][0]
        self.assertEqual(stage["total_tokens"], 120)
        self.assertEqual(stage["elapsed_seconds"], 20)
        self.assertEqual(stage["measured_executions"], 1)
        self.assertEqual(stage["executions"], 2)

    def test_journal_actions_not_native_attempts_and_secrets_redacted(self):
        self.raw["blockages"]["incidents"] = [{"item_id": "one", "state": "recovering", "cause": "Failure at /Users/exampleuser/private token=secret", "started_at": "2026-09-28T12:00:00Z", "events": [{"kind": "action_requested", "summary": "private revision /Users/exampleuser/revision", "occurred_at": "2026-09-28T12:01:00Z", "event_id": "event", "outcome": "requested"}]}]
        row = self.snapshot()["items"][0]
        self.assertEqual(row["attempts"]["out_of_workflow_events"], 1)
        self.assertIsNone(row["attempts"]["current"])
        self.assertNotIn("/Users/", json.dumps(row))
        self.assertNotIn("token=secret", json.dumps(row))

    def test_dependency_and_freshness_unknown(self):
        self.raw["items"][0].update({"dependencies": ["missing"], "effective_state": "Holding", "causal_items": ["missing"]})
        self.raw["history"]["truncated"] = True
        snapshot = self.snapshot()
        self.assertEqual(snapshot["items"][0]["dependencies"][0]["state"], "unknown")
        self.assertEqual(snapshot["items"][0]["blocker"]["reason"], "Waiting for dependencies")
        self.assertTrue(snapshot["freshness"]["history_truncated"])
        self.assertIsNone(snapshot["freshness"]["last_source_event_at"])

    def test_waiting_and_transitive_dependency_cause_remain_distinct_from_own_blocker(self):
        cause = {"kind": "intervention_required", "ancestor_item_id": "actual-cause",
                 "ancestor_state": "Blocked", "ancestor_source": "backlog/blocked/actual-cause.md",
                 "dependency_path": ["one", "middle-item", "actual-cause"],
                 "message": "Dependency actual-cause requires intervention in Blocked"}
        self.raw["items"][0].update({
            "stored_state": "Ready", "effective_state": "Blocked", "dependencies": ["middle-item"],
            "causal_items": ["middle-item"], "dependency_reason": cause["message"],
            "dependency_next_action": "Resolve the identified dependency cause.",
            "dependency_blocker": cause, "dependency_blockers": [cause],
            "dependency_diagnostics": [], "provider_blocker": None,
        })

        row = self.snapshot()["items"][0]

        self.assertEqual(row["activity"]["state"], "blocked")
        self.assertEqual(row["dependency_context"]["blocker"]["ancestor_item_id"], "actual-cause")
        self.assertEqual(row["dependency_context"]["blocker"]["dependency_path"], ["one", "middle-item", "actual-cause"])
        self.assertEqual(row["blocker"]["reason"], cause["message"])
        self.assertIsNone(row["blocker"]["recovery_item_id"])

    def test_stored_waiting_projects_reason_without_running_activity(self):
        self.raw["items"][0].update({"stored_state": "Waiting", "effective_state": "Waiting",
            "dependency_reason": "Waiting for unfinished prerequisites: required-item",
            "dependency_next_action": "Wait until every dependency is authoritatively Completed.",
            "dependencies": ["required-item"], "causal_items": ["required-item"],
            "dependency_blockers": [], "dependency_diagnostics": []})

        row = self.snapshot()["items"][0]

        self.assertEqual(row["activity"]["state"], "waiting")
        self.assertEqual(row["blocker"]["reason"], "Waiting for unfinished prerequisites: required-item")
        self.assertIsNone(row["activity"]["live_execution"])

    def test_completed_and_ready_do_not_display_historical_blocker(self):
        for status in ("Completed", "Accepted", "Ready"):
            self.raw["items"][0].update({"stored_state": status, "effective_state": status, "preventing_cause": "Old failure"})
            row = self.snapshot()["items"][0]
            self.assertIsNone(row["blocker"]["reason"])
            self.assertIsNone(row["blocker"]["since"])
            if status in {"Accepted", "Completed"}:
                self.assertEqual(row["activity"]["state"], "completed")

    def test_delayed_old_review_cannot_replace_new_run(self):
        self.ledger()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            config = {"mode": "live", "source_repo": str(self.repo), "require_approval": True}
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("new/initialize", json.dumps({"config": config, "items": [{"item_id": "one", "max_attempts": 2}]}), json.dumps({"config": config})))
            db.execute("UPDATE observations SET recorded=100")
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("run/one/2/review", "intent", 100))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("run/one/2/review", "receipt", 400))
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("new/one/1/code", "{}", None))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("new/one/1/code", "intent", 300))
        row = self.snapshot()["items"][0]
        self.assertEqual(row["attempts"]["current"], 1)
        self.assertEqual(row["activity"]["step"], "code")
        self.assertEqual(row["verification"]["review"], "unknown")
        self.raw["items"][0]["canonical_execution_id"] = "run/one"
        self.assertEqual(self.snapshot()["items"][0]["attempts"]["current"], 2)

    def test_writer_shaped_canonical_and_mismatched_item(self):
        self.ledger()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("UPDATE effects SET op_id=replace(op_id,'run/','run%2Fexecution%2F0/')")
            db.execute("UPDATE observations SET op_id=replace(op_id,'run/','run%2Fexecution%2F0/')")
        self.raw["items"][0]["canonical_execution_id"] = "run%2Fexecution%2F0/one"
        self.assertEqual(self.snapshot()["items"][0]["activity"]["state"], "review_complete")
        self.raw["items"][0]["canonical_execution_id"] = "run%2Fexecution%2F0/other-item"
        self.assertIsNone(self.snapshot()["items"][0]["attempts"]["current"])

    def test_earlier_attempt_cannot_supply_current_agent(self):
        self.ledger()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/3/code", "{}", None))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("run/one/3/code", "intent", 1790600300))
        self.raw["executions"] = [{"item_id": "one", "op_id": "run/one/2/review", "role": "review", "source_repository_match": True, "fixture": False, "evidence_kind": "live", "started_unix": 100, "finished_unix": 200, "usage": {"input_tokens": 900, "output_tokens": 100}}]
        row = self.snapshot()["items"][0]
        self.assertEqual(row["activity"]["step"], "code")
        self.assertNotEqual(row["activity"]["agent"], "review")
        self.assertIsNone(row["activity"]["started_at"])
        self.assertEqual(row["usage"]["stages"][0]["total_tokens"], 1000)

    def test_real_delivery_and_retry_verdict(self):
        receipt = self.inline_delivery()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            binding = {"candidate_sha": "candidate", "base_sha": "base", "review": receipt["review"], "test": receipt["source_checks"]}
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/delivery-binding/original", "{}", json.dumps(binding)))
        delivered = self.snapshot()["items"][0]
        self.assertEqual(delivered["verification"]["delivery"], "delivered")
        delivery_event = next(event for event in delivered["timeline"] if event["label"] == "delivery")
        self.assertIsNone(delivery_event["attempt"])
        self.assertEqual(delivery_event["delivery_attempt"], 2)
        self.assertEqual(delivery_event["boundary"]["finished_at"], "2026-09-28T13:01:40+00:00")
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/delivery/retry/request", "{}", json.dumps({"verdict": "blocked"})))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("run/one/delivery/retry/request", "receipt", 1790600600))
        self.assertEqual(self.snapshot()["items"][0]["verification"]["delivery"], "blocked")

    def test_unknown_execution_provenance_not_item_usage_or_agent(self):
        self.raw["executions"] = [{"item_id": "one", "op_id": "unbound", "role": "review", "source_repository_match": None, "fixture": None, "evidence_kind": "unknown", "usage": {"input_tokens": 900, "output_tokens": 100}}]
        row = self.snapshot()["items"][0]
        self.assertEqual(row["usage"]["stages"], [])
        self.assertIsNone(row["activity"]["agent"])
        self.assertEqual(row["assigned_owner"], "coder")

    def observation(self):
        self.raw["items"][0]["revision"] = "revision-one"
        value = {"item_id": "one", "provider_revision": "revision-one", "source_repository": str(self.repo),
                 "state": "deferred", "observed_at": "2026-09-28T16:00:00Z", "reason": "Validation remains pending",
                 "next_action": "Complete browser validation", "evidence": ["journal:decision-one"]}
        self.raw["scheduling"] = {"item_observations": [value]}
        return value

    def test_coordinator_declaration_overrides_approval_not_provider_or_liveness(self):
        self.ledger()
        value = self.observation()
        for state in ("deferred", "canceled", "awaiting_coordinator"):
            value["state"] = state
            row = self.snapshot()["items"][0]
            self.assertEqual(row["provider_state"], "Running")
            self.assertEqual(row["activity"]["state"], state)
            self.assertIsNone(row["activity"]["live_execution"])
            self.assertEqual(row["blocker"]["next_action"], "Complete browser validation")
            self.assertEqual(row["operational_observation"]["source"], "coordinator_declaration")
            self.assertEqual(row["verification"]["review"], "accepted")

    def test_invalid_stale_conflicting_declarations_fail_closed(self):
        self.ledger()
        for field, value in (("provider_revision", "old"), ("source_repository", "/wrong"),
                             ("observed_at", "2026-09-29T00:00:00Z"), ("observed_at", "2026-09-28T16:00:00"),
                             ("state", "executing"), ("state", []), ("item_id", []), ("evidence", []), ("reason", ""), ("next_action", None)):
            with self.subTest(field=field, value=value):
                declaration = self.observation()
                declaration[field] = value
                output = self.snapshot()
                self.assertIsNone(output["items"][0]["operational_observation"])
                self.assertEqual(output["items"][0]["activity"]["state"], "review_complete")
                self.assertIn("invalid_or_stale_operational_observation", output["freshness"]["coverage_issues"])
        declaration = self.observation()
        self.raw["scheduling"]["item_observations"].append(dict(declaration))
        self.assertIsNone(self.snapshot()["items"][0]["operational_observation"])

    def test_newer_source_requires_revalidation_except_explicit_cancellation(self):
        self.ledger()
        declaration = self.observation()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("UPDATE observations SET recorded=1790613000")
        for state in ("deferred", "awaiting_coordinator"):
            declaration["state"] = state
            output = self.snapshot()
            self.assertIsNone(output["items"][0]["operational_observation"])
            self.assertEqual(output["items"][0]["activity"]["state"], "review_complete")
            self.assertIn("operational_observation_revalidation_required", output["freshness"]["coverage_issues"])
        declaration["state"] = "canceled"
        self.assertEqual(self.snapshot()["items"][0]["activity"]["state"], "canceled")

    def test_declaration_does_not_advance_source_freshness(self):
        self.ledger()
        before = self.snapshot()["freshness"]["last_source_event_at"]
        self.observation()
        output = self.snapshot()
        self.assertEqual(output["freshness"]["last_source_event_at"], before)
        self.assertEqual(output["items"][0]["operational_observation"]["observed_at"], "2026-09-28T16:00:00+00:00")
        self.raw["scheduling"]["item_observations"][0]["observed_at"] = "2026-09-28T16:30:00Z"
        self.assertEqual(self.snapshot()["freshness"]["last_source_event_at"], before)

    def test_completed_execution_is_historical_not_current_activity(self):
        self.ledger()
        self.raw["executions"] = [{"item_id": "one", "op_id": "run/one/2/review", "role": "review",
                                  "source_repository_match": True, "fixture": False, "evidence_kind": "live",
                                  "started_unix": 100, "finished_unix": 200, "usage": {}}]
        row = self.snapshot()["items"][0]
        self.assertIsNone(row["activity"]["agent"])
        self.assertIsNone(row["activity"]["started_at"])
        self.assertIsNone(row["activity"]["elapsed_seconds"])
        self.assertEqual(row["last_execution"]["agent"], "review")
        self.assertEqual(row["last_execution"]["elapsed_seconds"], 100)

    def inline_delivery(self):
        self.ledger()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            review = json.loads(db.execute("SELECT receipt FROM effects WHERE op_id='run/one/2/review'").fetchone()[0])
            test = {"returncode": 0}
            db.execute("UPDATE effects SET intent=? WHERE op_id='run/one/2/review'", (json.dumps({"workspace": "review-workspace"}),))
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/2/review-clone", json.dumps({"candidate_sha": "candidate"}), json.dumps({"review_workspace": "review-workspace"})))
            db.execute("UPDATE effects SET intent=? WHERE op_id='run/one/2/test'", (json.dumps({"candidate_sha": "candidate"}),))
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/2/snapshot", json.dumps({"base_sha": "base"}), json.dumps({"candidate_sha": "candidate"})))
            receipt = {"verdict": "complete", "candidate_sha": "candidate", "integration_sha": "integrated",
                       "mapping": {"source": "candidate", "target": "integrated"}, "review": review,
                       "source_checks": test, "tests": [{"item_id": "one", "returncode": 0}]}
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/delivery", json.dumps({"candidate_sha": "candidate", "base_sha": "base"}), json.dumps(receipt)))
            db.execute("INSERT INTO observations(op_id,kind,recorded) VALUES(?,?,?)", ("run/one/delivery", "receipt", 1790600500))
        return receipt

    def test_inline_legacy_delivery_requires_exact_gates(self):
        receipt = self.inline_delivery()
        self.assertEqual(self.snapshot()["items"][0]["verification"]["delivery"], "delivered")
        changes = [("candidate_sha", "wrong"), ("integration_sha", "wrong"),
                   ("mapping", {"source": "wrong", "target": "integrated"}),
                   ("source_checks", {"returncode": 1}), ("source_checks", {"returncode": False}),
                   ("review", {"result": {"verdict": "ACCEPT"}, "op_id": "other"}),
                   ("tests", [{"item_id": "other", "returncode": 0}]),
                   ("tests", [{"item_id": "one", "returncode": 0}, {"item_id": "other", "returncode": 1}])]
        for key, value in changes:
            with self.subTest(key=key, value=value):
                with sqlite3.connect(self.state / "effects.sqlite") as db:
                    db.execute("UPDATE effects SET receipt=? WHERE op_id='run/one/delivery'", (json.dumps({**receipt, key: value}),))
                row = self.snapshot()["items"][0]
                self.assertEqual(row["verification"]["delivery"], "unknown")
                self.assertEqual(row["coverage_issues"][0]["code"], "unverified_delivery")
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("UPDATE effects SET receipt=?,intent=? WHERE op_id='run/one/delivery'", (json.dumps(receipt), json.dumps({"candidate_sha": "candidate", "base_sha": "wrong"})))
        self.assertEqual(self.snapshot()["items"][0]["verification"]["delivery"], "unknown")

    def test_timeline_merges_only_exact_native_worker_operation(self):
        self.ledger()
        worker = {"item_id": "one", "op_id": "run/one/2/review", "role": "review", "status": "completed",
                  "source_repository_match": True, "fixture": False, "evidence_kind": "live",
                  "started_unix": 100, "finished_unix": 200, "usage": {}}
        self.raw["executions"] = [worker, dict(worker), {**worker, "op_id": "other/one/1/review"}]
        timeline = self.snapshot()["items"][0]["timeline"]
        reviews = [event for event in timeline if event["stage"] == "review"]
        self.assertEqual(len(reviews), 2)
        merged = next(event for event in reviews if event["run_id"] == "run")
        self.assertEqual(merged["attempt"], 2)
        self.assertEqual(merged["status"], "accepted")
        self.assertEqual(merged["execution"]["elapsed_seconds"], 100)
        self.assertEqual(len(merged["evidence_refs"]), 2)
        self.assertEqual(merged["item_id"], "one")
        self.assertEqual(merged["boundary"]["finished_at"], "2026-09-28T12:53:22+00:00")

    def test_approval_recording_is_not_unanswered_request(self):
        self.inline_delivery()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("DELETE FROM effects WHERE op_id='run/one/delivery'")
            intent = {"candidate_sha": "candidate", "review": {"verdict": "ACCEPT"}, "test": {"returncode": 0}}
            db.execute("INSERT INTO effects VALUES(?,?,?)", ("run/one/2/approval", json.dumps(intent), None))
        row = self.snapshot()["items"][0]
        self.assertNotEqual(row["activity"]["state"], "waiting_approval")
        self.assertEqual(row["approval"]["status"], "recording_pending")
        self.assertIsNone(row["approval"]["action"])
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("UPDATE effects SET receipt=? WHERE op_id='run/one/2/approval'", (json.dumps({"approved": True, "candidate_sha": "candidate"}),))
        row = self.snapshot()["items"][0]
        self.assertEqual(row["approval"]["status"], "approved")
        self.assertEqual(row["approval"]["candidate_sha"], "candidate")
        self.assertIsNone(row["approval"]["approver"])
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("UPDATE effects SET receipt=? WHERE op_id='run/one/2/approval'", (json.dumps({"approved": True, "candidate_sha": "other"}),))
        self.assertEqual(self.snapshot()["items"][0]["approval"]["status"], "unknown")

    def test_provider_blocker_fields_have_priority(self):
        self.raw["items"][0].update({"effective_state": "Blocked", "provider_blocker": {"reason": "Exact blocker", "owner": "recovery-owner", "unblock_trigger": "Supply missing acceptance", "recovery_item_id": "recovery-one"}})
        blocker = self.snapshot()["items"][0]["blocker"]
        self.assertEqual(blocker["reason"], "Exact blocker")
        self.assertEqual(blocker["owner"], "recovery-owner")
        self.assertEqual(blocker["next_action"], "Supply missing acceptance")
        self.assertEqual(blocker["recovery_item_id"], "recovery-one")

    def checkpoint(self, candidate="candidate", resume=False):
        import ormsgpack
        state = {"run_id": "run", "item": {"item_id": "one"}, "attempt": 2,
                 "candidate_sha": "candidate", "review_result": {"verdict": "ACCEPT"}}
        checkpoint = {"channel_values": state, "ts": "2026-09-28T15:00:00Z"}
        request = {"value": {"kind": "approval", "candidate_sha": candidate, "item_id": "one", "review_result": state["review_result"]}}
        payload = ormsgpack.packb([ormsgpack.Ext(2, ormsgpack.packb(["langgraph.types", "Interrupt", request]))])
        with sqlite3.connect(self.state / "checkpoints.sqlite") as db:
            db.executescript("DROP TABLE IF EXISTS checkpoints; DROP TABLE IF EXISTS writes; CREATE TABLE checkpoints(thread_id TEXT,checkpoint_ns TEXT,checkpoint_id TEXT,type TEXT,checkpoint BLOB); CREATE TABLE writes(thread_id TEXT,checkpoint_ns TEXT,checkpoint_id TEXT,channel TEXT,type TEXT,value BLOB);")
            thread = json.dumps(["run", "one"], separators=(",", ":"))
            db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?)", (thread, "", "checkpoint-one", "msgpack", ormsgpack.packb(checkpoint)))
            db.execute("INSERT INTO writes VALUES(?,?,?,?,?,?)", (thread, "", "checkpoint-one", "__interrupt__", "msgpack", payload))
            if resume:
                db.execute("INSERT INTO writes VALUES(?,?,?,?,?,?)", (thread, "", "checkpoint-one", "__resume__", "msgpack", ormsgpack.packb(True)))

    def test_current_checkpoint_request_and_coordinator_disposition(self):
        self.inline_delivery()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("DELETE FROM effects WHERE op_id='run/one/delivery'")
        self.checkpoint()
        before = (self.state / "checkpoints.sqlite").read_bytes()
        row = self.snapshot()["items"][0]
        self.assertEqual(row["activity"]["state"], "waiting_approval")
        self.assertEqual(row["approval"]["candidate_sha"], "candidate")
        self.assertIsNone(row["approval"]["approver"])
        self.assertIsNone(row["approval"]["requested_at"])
        self.assertEqual(before, (self.state / "checkpoints.sqlite").read_bytes())
        self.observation()["state"] = "canceled"
        row = self.snapshot()["items"][0]
        self.assertEqual(row["activity"]["state"], "canceled")
        self.assertIsNone(row["approval"]["action"])
        self.assertEqual(row["approval"]["disposition"], "canceled")

    def test_checkpoint_mismatch_resume_or_newer_checkpoint_not_request(self):
        self.inline_delivery()
        for candidate, resume in (("other", False), ("candidate", True)):
            self.checkpoint(candidate, resume)
            self.assertEqual(self.snapshot()["items"][0]["approval"]["status"], "unknown")
        self.checkpoint()
        with sqlite3.connect(self.state / "checkpoints.sqlite") as db:
            db.execute("INSERT INTO checkpoints SELECT thread_id,checkpoint_ns,'checkpoint-two',type,checkpoint FROM checkpoints")
        self.assertEqual(self.snapshot()["items"][0]["approval"]["status"], "unknown")

    def test_checkpoint_and_interrupt_agree_but_candidate_disagrees_with_effects(self):
        import ormsgpack
        self.inline_delivery()
        self.checkpoint(candidate="other")
        with sqlite3.connect(self.state / "checkpoints.sqlite") as db:
            saved = ormsgpack.unpackb(db.execute("SELECT checkpoint FROM checkpoints").fetchone()[0])
            saved["channel_values"]["candidate_sha"] = "other"
            db.execute("UPDATE checkpoints SET checkpoint=?", (ormsgpack.packb(saved),))
        self.assertEqual(self.snapshot()["items"][0]["approval"]["status"], "unknown")

    def test_legacy_review_clone_must_bind_candidate_and_workspace(self):
        self.inline_delivery()
        for intent, receipt in (({"candidate_sha": "other"}, {"review_workspace": "review-workspace"}),
                                ({"candidate_sha": "candidate"}, {"review_workspace": "wrong"})):
            with sqlite3.connect(self.state / "effects.sqlite") as db:
                db.execute("UPDATE effects SET intent=?,receipt=? WHERE op_id='run/one/2/review-clone'", (json.dumps(intent), json.dumps(receipt)))
            self.assertEqual(self.snapshot()["items"][0]["verification"]["delivery"], "unknown")

    def test_provider_prose_keeps_project_identity_and_punctuation(self):
        question = "Authorize source work in `/Users/exampleuser/dev/mcp-agent-ops`?"
        self.raw["items"][0].update({"effective_state": "User Action Required", "user_action": {
            "question": question, "options": ["Use /home/person/repo-one."],
            "resolution": "Then inspect `C:\\Users\\Person\\repo-two`."}})
        row = self.snapshot()["items"][0]
        self.assertEqual(row["user_action"]["question"], "Authorize source work in `[local project: mcp-agent-ops]`?")
        self.assertEqual(row["user_action"]["options"], ["Use [local project: repo-one]."])
        self.assertEqual(row["user_action"]["resolution"], "Then inspect `[local project: repo-two]`.")
        self.assertEqual(row["blocker"]["reason"], row["user_action"]["question"])
        self.assertNotIn("exampleuser", json.dumps(row))
        from codex_backlog.transparency import _text
        self.assertNotIn("mcp-agent-ops", _text(question))

    def test_canonical_ready_and_abandoned_override_historical_approval_and_overlay(self):
        self.inline_delivery()
        self.checkpoint()
        self.observation()
        with sqlite3.connect(self.state / "effects.sqlite") as db:
            db.execute("DELETE FROM effects WHERE op_id='run/one/delivery'")
        for state, activity in (("Ready", "ready"), ("Abandoned", "abandoned"), ("Holding", "holding"),
                                ("Blocked", "blocked"), ("User Action Required", "user_action_required")):
            self.raw["items"][0].update({"stored_state": state, "effective_state": state,
                "lifecycle_context": {"state": state, "reason": "Explicit current disposition", "decision_owner": "Northstar",
                                      "next_action": "Resume only the preserved validation" if state == "Ready" else "Do not resume",
                                      "recorded_at": "2026-09-28T16:00:00Z", "evidence": "decision:one"}})
            row = self.snapshot()["items"][0]
            self.assertEqual(row["activity"]["state"], activity)
            self.assertIsNone(row["operational_observation"])
            self.assertEqual(row["approval"]["scope"], "historical")
            self.assertIsNone(row["approval"]["action"])
            self.assertEqual(row["blocker"]["reason"], "Explicit current disposition")
            self.assertEqual(row["lifecycle_context"]["evidence_refs"], ["provider:one"])
        self.raw["items"][0]["lifecycle_context"]["state"] = "Running"
        self.assertIsNone(self.snapshot()["items"][0]["lifecycle_context"])

    def test_invalid_database_fails_closed(self):
        (self.state / "effects.sqlite").write_text("broken")
        self.assertIn("unreadable_effect_ledger", self.snapshot()["freshness"]["coverage_issues"])


if __name__ == "__main__":
    unittest.main()
