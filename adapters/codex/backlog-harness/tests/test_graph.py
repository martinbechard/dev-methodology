"""Actual StateGraph + SQLite restart tests; only native model workers are doubled."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import hashlib
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch
import subprocess
import sqlite3

from codex_backlog.contracts import HarnessConfig, ItemRequest
from codex_backlog.effects import EffectLedger
from codex_backlog.graph import BacklogGraph
from codex_backlog.workspace import exclusive_lock, git


class FakeWorker:
    def __init__(self, ledger, fail_first=False, correct_review=False, ambiguous=False, review_result=None):
        self.ledger = ledger
        self.calls = []
        self.fail_first, self.correct_review, self.ambiguous = fail_first, correct_review, ambiguous
        self.review_result = review_result
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def execute(self, request, *, before_go=None):
        def action():
            if before_go is not None:
                before_go()
            with self.lock:
                self.calls.append(request)
                self.active += 1
                self.peak = max(self.peak, self.active)
            try:
                time.sleep(0.03)
                if self.ambiguous:
                    raise RuntimeError("Native outcome unknown")
                attempt = int(request.op_id.split("/")[-2])
                if request.role == "code":
                    name = "b.py" if '/b/' in request.op_id else "a.py"
                    value = -1 if self.fail_first and attempt == 1 else 1
                    (request.workspace / name).write_text(f"VALUE = {value}\n")
                    result = {"status": "COMPLETE", "summary": "done"}
                else:
                    result = self.review_result or {
                        "verdict": "CORRECT" if self.correct_review and attempt == 1 else "ACCEPT",
                        "feedback": "Critical defect: revise the candidate before delivery",
                    }
                return {"result": result, "op_id": request.op_id, "session_id": request.op_id,
                        "started_unix": 0, "finished_unix": 1, "events_path": "fixture"}
            finally:
                with self.lock:
                    self.active -= 1
        return self.ledger.perform(request.op_id, {"role": request.role, "prompt": request.prompt}, action)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        source = root / "source"
        source.mkdir()
        git(source, "init")
        (source / ".gitignore").write_text("__pycache__/\n")
        for name in ("a", "b"):
            (source / f"{name}.py").write_text("VALUE = 0\n")
        git(source, "add", ".")
        git(source, "commit", "-m", "base")
        codex = root / "fake-codex"
        codex.write_text(f"#!{sys.executable}\n" + "import os, sys\nassert sys.argv[1:4] == ['sandbox', '-P', 'backlog-tests']\nassert 'permissions.backlog-tests.network.enabled=false' in sys.argv\nargv = sys.argv[sys.argv.index('--') + 1:]\nos.execv(argv[0], argv)\n")
        codex.chmod(0o755)
        digest = hashlib.sha256(codex.read_bytes()).hexdigest()
        self.config = HarnessConfig(source, root / "state", codex, digest, Path(sys.executable))
        self.config.state_dir.mkdir()
        self.ledger = EffectLedger(self.config.state_dir / "effects.sqlite")
        self.items = [ItemRequest(name, f"Set {name}.VALUE to 1", (f"{name}.py",),
                                 ("{python}", "-B", "-c", f"import {name}; assert {name}.VALUE == 1")) for name in ("a", "b")]

    def test_batch_overlaps_and_restart_does_not_launch_again(self):
        worker = FakeWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker)
        results = graph.run("run", self.items)
        self.assertEqual([r["verdict"] for r in results], ["complete", "complete"])
        self.assertEqual(worker.peak, 2)
        self.assertEqual(len(worker.calls), 4)
        restarted_ledger = EffectLedger(self.config.state_dir / "effects.sqlite")
        recovered = BacklogGraph(self.config, restarted_ledger, worker).run("run", self.items)
        self.assertEqual([r["candidate_sha"] for r in results], [r["candidate_sha"] for r in recovered])
        self.assertEqual(len(worker.calls), 4)
        path = Path(results[0]["integration"]["integration_workspace"])
        for name in ("a", "b"):
            self.assertEqual((path / f"{name}.py").read_text(), "VALUE = 1\n")
        history = json.loads((path.parent / "integration.json").read_text())
        self.assertEqual(len(history), 2)

    def test_restart_after_receipt_before_node_checkpoint_reuses_effect(self):
        class ControllerCrash(BaseException):
            pass
        worker = FakeWorker(self.ledger)
        graph = BacklogGraph(self.config, self.ledger, worker)
        code = graph._code
        def crash_after_receipt(state):
            code(state)
            raise ControllerCrash()
        graph._code = crash_after_receipt
        with self.assertRaises(ControllerCrash):
            graph.run("run", self.items[:1])
        self.assertEqual(len(worker.calls), 1)
        restarted_ledger = EffectLedger(self.config.state_dir / "effects.sqlite")
        worker.ledger = restarted_ledger
        result = BacklogGraph(self.config, restarted_ledger, worker).run("run", self.items[:1])[0]
        self.assertEqual(result["verdict"], "complete")
        self.assertEqual([call.role for call in worker.calls], ["code", "review"])

    def test_test_failure_corrects_with_fresh_code_session(self):
        worker = FakeWorker(self.ledger, fail_first=True)
        result = BacklogGraph(self.config, self.ledger, worker).run("run", self.items[:1])[0]
        self.assertEqual(result["verdict"], "complete")
        self.assertEqual(result["attempt"], 2)
        self.assertEqual([call.role for call in worker.calls], ["code", "code", "review"])
        self.assertIn("returncode", worker.calls[1].prompt)

    def test_review_correction_uses_fresh_review_clone_and_prompt(self):
        worker = FakeWorker(self.ledger, correct_review=True)
        result = BacklogGraph(self.config, self.ledger, worker).run("run", self.items[:1])[0]
        self.assertEqual(result["verdict"], "complete")
        reviews = [call for call in worker.calls if call.role == "review"]
        self.assertEqual(len(reviews), 2)
        self.assertNotEqual(reviews[0].workspace, reviews[1].workspace)
        self.assertNotEqual(reviews[0].op_id, reviews[1].op_id)
        self.assertIn("Candidate SHA", reviews[1].prompt)
        self.assertNotIn("Correction feedback from the prior", reviews[1].prompt)
        self.assertEqual([call.role for call in worker.calls], ["code", "review", "code", "review"])
        self.assertIn("Critical defect: revise the candidate before delivery", worker.calls[2].prompt)
        self.assertIn("Minor findings alone must not cause CORRECT", reviews[0].prompt)
        self.assertIn("Do not broaden the requested scope", reviews[0].prompt)
        self.assertNotIn("Authorized generated-output amendment", reviews[0].prompt)
        self.assertNotIn("Authorized generated-output amendment", reviews[1].prompt)

    def test_accepted_minor_findings_survive_approval_and_same_thread_resume(self):
        config = replace(self.config, require_approval=True)
        review_result = {
            "verdict": "ACCEPT",
            "feedback": (
                "Minor findings:\n"
                "- Location: a.py:1; Evidence: VALUE is unnamed; "
                "Expected improvement: use a domain-specific name"
            ),
        }
        worker = FakeWorker(self.ledger, review_result=review_result)
        graph = BacklogGraph(config, self.ledger, worker)

        interrupted = graph.run("minor-review", self.items[:1])[0]

        self.assertEqual(interrupted["verdict"], "interrupted")
        self.assertEqual(interrupted["review_result"], review_result)
        self.assertEqual(interrupted["feedback"], review_result["feedback"])
        self.assertEqual(interrupted["interrupts"][0]["review_result"], review_result)
        self.assertEqual(interrupted["interrupts"][0]["feedback"], review_result["feedback"])
        self.assertEqual(graph.status("minor-review", "a")["review_result"], review_result)

        resumed = graph.resume("minor-review", "a", {"approve": True})

        self.assertEqual(resumed["verdict"], "complete")
        self.assertEqual(resumed["review_result"], review_result)
        self.assertEqual(resumed["feedback"], review_result["feedback"])
        self.assertEqual([call.role for call in worker.calls], ["code", "review"])

    def test_interrupt_restart_resume_same_thread(self):
        config = replace(self.config, require_approval=True)
        worker = FakeWorker(self.ledger)
        result = BacklogGraph(config, self.ledger, worker).run("run", self.items[:1])[0]
        self.assertEqual(result["verdict"], "interrupted")
        self.assertEqual(result["interrupts"][0]["kind"], "approval")
        with self.assertRaisesRegex(ValueError, "original run configuration"):
            BacklogGraph(self.config, self.ledger, worker).resume("run", "a", {"approve": True})
        graph = BacklogGraph(config, self.ledger, worker)
        self.assertEqual(graph.run("run", self.items[:1])[0]["verdict"], "interrupted")
        resumed = graph.resume("run", "a", {"approve": True})
        self.assertEqual(resumed["verdict"], "complete")
        self.assertEqual(len(worker.calls), 2)

    def test_unknown_effect_interrupts_without_retry(self):
        worker = FakeWorker(self.ledger, ambiguous=True)
        graph = BacklogGraph(self.config, self.ledger, worker)
        result = graph.run("run", self.items[:1])[0]
        self.assertEqual(result["verdict"], "interrupted")
        self.assertEqual(result["interrupts"][0]["kind"], "reconciliation")
        self.assertEqual(graph.resume("run", "a", {"approve": True})["verdict"], "blocked")
        self.assertEqual(len(worker.calls), 1)

    def test_max_attempts_and_controller_exclusion(self):
        worker = FakeWorker(self.ledger, fail_first=True)
        graph = BacklogGraph(self.config, self.ledger, worker)
        item = replace(self.items[0], max_attempts=1)
        result = graph.run("run", [item])[0]
        self.assertEqual(result["verdict"], "blocked")
        self.assertEqual(len(worker.calls), 1)
        with exclusive_lock(self.config.state_dir / "controller.lock"):
            with self.assertRaises(BlockingIOError):
                graph.status("run", "a")

    def test_waiting_integration_cannot_enter_after_sibling_timeout(self):
        graph = BacklogGraph(self.config, self.ledger, FakeWorker(self.ledger))
        entered, waiting = threading.Event(), threading.Event()
        calls = []
        def timeout(*args):
            calls.append(args[1])
            entered.set()
            self.assertTrue(waiting.wait(2))
            raise subprocess.TimeoutExpired("candidate tests", 1)
        state = {"run_id": "run", "workspace": "unused", "candidate_sha": "candidate",
                 "base_sha": "base", "attempt": 1}
        @contextmanager
        def observed_lock(path, **kwargs):
            if path.name == "integration-effect.lock" and entered.is_set():
                # This occurs after the sibling passed the outer graph guard,
                # but before it can acquire the held integration admission lock.
                waiting.set()
            with exclusive_lock(path, **kwargs):
                yield
        def second():
            self.assertTrue(entered.wait(2))
            return graph._guard(graph._integrate)({**state, "item": self.items[1].to_dict()})
        with patch.object(graph.workspaces, "assert_frozen"), patch.object(graph.workspaces, "integrate", timeout), patch("codex_backlog.graph.exclusive_lock", observed_lock):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(graph._guard(graph._integrate), {**state, "item": self.items[0].to_dict()})
                later = pool.submit(second)
                self.assertIn("error", first.result())
                self.assertIn("error", later.result())
        self.assertEqual(len(calls), 1)
        with sqlite3.connect(self.config.state_dir / "effects.sqlite") as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM effects WHERE op_id=?", ("run/b/1/integrate",)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
