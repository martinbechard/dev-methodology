"""Exercise companion harness requests against the file/dashboard projections.

Run with the companion harness source and this adapter on PYTHONPATH. The default
access agent is doubled; opt in with RUN_CODEX_LIVE=1 for real Codex transactions.
Engine, subprocess, Git and observers are real in both modes. No installed harness
or operational backlog is changed.
"""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("backlog_harness", reason="Companion harness source required on PYTHONPATH")
from backlog_harness.engine import Harness, Item, Outcome
from backlog_harness.process import Agents
from codex_backlog.provider import inventory
from codex_backlog.transparency import transparency_snapshot


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.mark.parametrize("live", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.environ.get("RUN_CODEX_LIVE") != "1", reason="Opt-in live access-provider transaction"
))], ids=["deterministic", "live"])
@pytest.mark.parametrize("human", [False, True], ids=["automatic", "human"])
def test_engine_access_committed_hold_matches_provider_and_dashboard(tmp_path, human, live):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "Hold boundary test")
    running = root / "backlog/running/held-item.md"
    running.parent.mkdir(parents=True)
    preserved = (
        "Owner: original-worker\nAccepted Candidate Commit: " + "a" * 40 +
        "\n\n## Dependencies\nNone.\n\n## Prior Lifecycle\nReady -> Starting -> Running\n"
        "\n## Failure Evidence\nPrior failure retained.\n"
    )
    if human:
        preserved += ("\n## Recorded Human Decision\nDecision ID: decision-1\n"
                      "Answer: Defer until Friday.\nDecision Owner: Human user\n"
                      "Recorded At: 2026-10-07T12:00:00+00:00\n")
    running.write_text(
        "# Held item\nStatus: Running\nType: Defect\nProvider: file\n"
        "Work Item ID: held-item\nCompletion: main-branch\n" + preserved
    )
    # An unrelated real-data-shaped record must remain eligible and byte-identical.
    ready = root / "backlog/ready/independent-item.md"
    ready.parent.mkdir()
    ready.write_text("# Independent item\nStatus: Ready\nType: Feature\nProvider: file\n"
                     "Work Item ID: independent-item\nCompletion: main-branch\n")
    original_ready = ready.read_bytes()
    if live:
        provider_skill = root / "skills/manage-work-items-file/SKILL.md"
        provider_skill.parent.mkdir(parents=True)
        provider_skill.write_bytes((Path(__file__).resolve().parents[4] /
                                    "skills/manage-work-items-file/SKILL.md").read_bytes())
        (root / "PROJECT.yaml").write_text(
            "workflow_selection:\n  canonical_primary_branch: main\n"
            "  persistence:\n    default: file\n  commit:\n    default: main-branch\n"
            "resource_coordination:\n  selected: none\n")
        (root / "AGENTS.md").write_text(
            "# Disposable access-provider acceptance project\n"
            "This is an isolated test project, not the enclosing methodology bundle. "
            "Do not implement product changes, run fixture scripts, or mutate other projects. "
            "You are the authorized file-provider access owner for this request. "
            "Read skills/manage-work-items-file/SKILL.md and apply its hold evidence contract. "
            "The canonical branch is main, this is its primary checkout, and resource "
            "coordination is none; no claims or other agents are required. "
            "Records are Markdown under backlog/<status>/<id>.md, status and folder agree. "
            "The target item is held-item; preserve independent-item and unrelated.txt. "
            "Record a supplied failure without changing its meaning; validation failed is "
            "a nontransient failure in this fixture. Preserve existing evidence verbatim. "
            "For hold, use Lifecycle Disposition fields State, Reason, Decision Owner, "
            "Recorded At, Next Action, Resume Condition and Evidence. Record the actual "
            "request authority and reason, linking prior failure or human decision evidence. "
            "Commit only target record paths and verify readback before success. "
            "Escalate a failure with a concrete question. Any real human deferral "
            "is already recorded in the target. Do not archive other conversations.\n")
        git(root, "add", "AGENTS.md", "PROJECT.yaml", "skills")
    git(root, "add", "backlog")
    git(root, "commit", "-m", "Preserve candidate and lifecycle")
    candidate = git(root, "rev-parse", "HEAD")
    unrelated = root / "unrelated.txt"
    unrelated.write_text("preserve unstaged bytes")
    item = Item("held-item", str(root), "main")
    state = tmp_path / "state"
    events = []
    access = ([sys.executable, "-m", "backlog_harness.codex", "--model", "gpt-6-luna"]
              if live else [sys.executable, str(Path(__file__).parent / "fixtures/hold_access.py")])
    agents = Agents({"project": str(root), "state": str(state), "access_timeout": 240,
                     "access": access},
                    lambda event, **kw: events.append((event, kw)))
    authority = "Human user; recorded answer decision-1" if human else "Harness automatic recovery"
    reason = "User answered: defer until Friday" if human else "Nontransient failure: validation failed"

    async def scenario():
        if human:
            await agents.hold(item, reason, authority)
        else:
            class FailedAgent:
                async def wait(self):
                    return Outcome("failed", False, "validation failed")

                async def kill(self):
                    pass

            async def launch(selected, interrupted):
                assert selected == item and not interrupted
                return FailedAgent()

            harness = Harness(agents, launch, None,
                              lambda event, **kw: events.append((event, kw)))
            harness.dispatch(item)
            await asyncio.gather(*(a.task for a in harness.active.values()))
            harness.reap()
            # The controller persists escalation before publishing the question.
            (event,) = harness.recovery_store.pending_writes()
            assert harness.recovery_store.start(event)
            await harness.recover_evidence(event)
            assert not harness.recovery_store.pending_writes()
            assert not harness.active and not harness.pending
            assert not harness.merge_requested.is_set()
            assert any(name == "failure_escalation" and data["status"] == "user_action_required"
                       for name, data in events)

    asyncio.run(scenario())
    requests = [json.loads(p.read_text()) for p in state.glob("*/request.json")]
    action = "hold" if human else "escalate"
    assert sorted(r["action"] for r in requests) == (
        ["hold"] if human else ["escalate", "failure", "observe_recovery"]
    )
    update = next(r for r in requests if r["action"] == action)
    assert update["reason"] == reason
    if human:
        assert update["authority"] == authority
    folder = "holding" if human else "user-action-required"
    held = root / "backlog" / folder / "held-item.md"
    assert preserved in held.read_text()
    assert not running.exists()
    assert git(root, "rev-parse", "HEAD") != candidate
    git(root, "merge-base", "--is-ancestor", candidate, "HEAD")
    assert git(root, "show", f"HEAD:backlog/{folder}/held-item.md") == held.read_text().strip()
    assert not git(root, "diff", "HEAD", "--", "backlog")
    assert ready.read_bytes() == original_ready
    assert unrelated.read_text() == "preserve unstaged bytes"
    assert git(root, "status", "--porcelain") == "?? unrelated.txt"
    snapshot = inventory(root)
    row = next(r for r in snapshot["items"] if r["item_id"] == item.id)
    raw = {**snapshot, "generated_at": "2026-10-07T12:00:00+00:00", "executions": [],
           "history": {"provider": []}, "blockages": {"incidents": [], "errors": []}}
    dashboard = next(r for r in transparency_snapshot(root, [], tmp_path, raw)["items"]
                     if r["item_id"] == item.id)
    assert snapshot["errors"] == [] and snapshot["eligible"] == ["independent-item"]
    if not human:
        assert row["stored_state"] == "User Action Required"
        assert row["user_action"]["question"]
        assert dashboard["user_action"]["question"] == row["user_action"]["question"]
        return
    assert row["stored_state"] == "Holding" and row["user_action"] is None
    assert dashboard["user_action"] is None
    for key in ("state", "reason", "decision_owner", "evidence", "resume_condition"):
        assert dashboard["lifecycle_context"][key] == row["lifecycle_context"][key]
    assert row["lifecycle_context"]["reason"] == reason
    assert row["lifecycle_context"]["decision_owner"] == authority
    assert dashboard["blocker"]["reason"] == reason
