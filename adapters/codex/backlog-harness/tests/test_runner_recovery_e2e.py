"""Run the installed controller and project tracker against an isolated Git backlog."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codex_backlog.provider import inventory
from codex_backlog.recovery_progress import recovery_records

ADAPTER = Path(__file__).resolve().parents[1]

# Each substitute model process only returns the specified response. The runner,
# recovery transaction, scheduling database and work-item reader are production code.
ROLE = """
import json, os, subprocess, sys, time
from pathlib import Path
request = json.loads(Path(os.environ['HARNESS_REQUEST']).read_text())
action = request.get('action', request['role'])
with Path(sys.argv[1]).open('a') as calls:
    print(action, file=calls)
mode = sys.argv[2]
if action == 'assess_recovery':
    lost_result = mode in ('worker_exit', 'worker_timeout') and Path(sys.argv[1]).read_text().splitlines().count('assess_recovery') > 1
    if mode in ('outage','crash_write','count_only_crash','deadline','decision_deadline','deadline_write_crash','integration_deadline','count_only_integration_deadline','damaged_history') or lost_result or (
            mode == 'preparation_timeout' and Path(sys.argv[1]).read_text().splitlines().count('assess_recovery') > 1):
        result = {'next_status': 'User Action Required', 'work_item_update': {
            'question': 'Which release should be verified?', 'context': 'Two releases are available.',
            'options': ['Use the older release.', 'Use the new release.']}}
        if mode == 'damaged_history' and request.get('target_item') == 'saved-change':
            result['work_item_update'] = {
                'question': 'Which saved run contains the original result?',
                'context': 'The execution history cannot be read. There are two archived runs.',
                'options': ['Use the first archived run.', 'Use the second archived run.']}
        Path(os.environ['HARNESS_RESULT']).write_text(json.dumps(result))
        sys.exit(0)
    if mode == 'timeout':
        time.sleep(30)
    state = {'refused': 'Ready', 'invalid': 'Blocked', 'lost_workspace': 'Blocked', 'count_only_invalid': 'Blocked', 'restart': 'Blocked', 'review': 'Awaiting Review'}.get(mode, 'Ready')
    result = {'next_status': state, 'work_item_update': None}
elif action == 'blocked_items':
    items = []
    for path in Path('backlog/blocked').glob('*.md'):
        if path.stem not in request['excluded']:
            items.append({'id':path.stem,'title':path.stem,'revision':str(path.stat().st_mtime_ns)})
    result={'items':items}
elif action == 'merge':
    if mode == 'count_only_integration_deadline' and request.get('target_item') == 'other':
        subprocess.run(['git','merge','--no-ff','-m','Integrate independent item','work/other'],check=True)
    result={'status':'success','detail':'No candidate to integrate.'}
elif mode == 'preparation_timeout' and action in ('ready','assess_reconciliation'):
    time.sleep(30)
elif action == 'ready' and mode == 'count_only_integration_deadline' and Path('backlog/defect-backlog/other.md').exists():
    assert request['target_item'] == 'other'
    workspace = Path(sys.argv[1]).parent / 'other'
    subprocess.run(['git','worktree','add','-b','work/other',str(workspace),'HEAD'],check=True)
    result = {'items':[{'id':'other','branch':'work/other','worktree':str(workspace)}]}
elif action == 'ready' and mode in ('worker_exit','worker_timeout','invalid_checkpoint','integration_deadline','count_only_integration_deadline','worker_question','count_only_worker_question','count_only_normal_worker_question'):
    workspace = Path(sys.argv[1]).parent / 'assigned'
    if not workspace.exists():
        subprocess.run(['git','worktree','add','-b','work/saved-change',str(workspace),'HEAD'],check=True)
    result = {'items':[{'id':'saved-change','branch':'work/saved-change','worktree':str(workspace)}]}
elif action == 'development' and mode.endswith('worker_question'):
    old = Path('backlog/defect-backlog/saved-change.md')
    question = Path('backlog/user-action-required/saved-change.md')
    question.parent.mkdir(exist_ok=True)
    question.write_text(old.read_text().replace('Status: Ready','Status: User Action Required') +
        '\\n## User Action Required\\n\\n### Question for User\\n\\nWhich coordinator may run the pilot?\\n\\n'
        'The original model is unavailable.\\n\\n- Use the replacement.\\n- Wait for the original.\\n\\n### Resolution\\nPending.\\n')
    old.unlink()
    Path('unreviewed.txt').write_text('unfinished product changes')
    subprocess.run(['git','add','.'],check=True)
    subprocess.run(['git','commit','-qm','Save developer decision'],check=True)
    candidate = subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    result = {'status':'user_action_required','detail':candidate+' The pilot needs a coordinator.'}
elif action == 'development' and mode in ('integration_deadline','count_only_integration_deadline'):
    if request['item']['id'] == 'other':
        path = Path('backlog/defect-backlog/other.md')
        path.write_text(path.read_text().replace('Status: Ready','Status: Completed'))
        subprocess.run(['git','commit','-am','Deliver independent item'],check=True)
    result = {'status':'success','detail':'Candidate ready for integration.'}
elif action == 'development' and mode == 'invalid_checkpoint':
    head = subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    result = {'status':'checkpoint','detail':head+' Continue the repair'}
elif action == 'assess_reconciliation' and mode == 'invalid_checkpoint':
    sys.exit('No new change was saved for review.')
elif action == 'development' and mode in ('worker_exit','worker_timeout'):
    project = Path(sys.argv[1]).parent / 'project'
    name = 'saved-change.md'
    old = project / 'backlog/defect-backlog' / name
    new = project / 'backlog/blocked' / name
    new.write_text(old.read_text().replace('Status: Ready', 'Status: Blocked'))
    old.unlink()
    subprocess.run(['git','-C',str(project),'add','--',str(old),str(new)],check=True)
    subprocess.run(['git','-C',str(project),'commit','-m','Worker published blocker','--',str(old),str(new)],check=True)
    if mode == 'worker_timeout':
        time.sleep(45)
    sys.exit(0)
elif action == 'ready':
    result = {'items': [], 'detail': 'The assigned workspace cannot be prepared.'}
else:
    raise ValueError(action)
Path(os.environ['HARNESS_RESULT']).write_text(json.dumps(result))
"""


@pytest.mark.parametrize("mode", ["refused", "invalid", "review", "timeout", "outage", "restart", "dependency_error", "closed_dependency", "crash_write", "count_only_crash", "count_only_refused", "count_only_invalid", "lost_workspace", "worker_exit", "worker_timeout", "invalid_checkpoint", "deadline", "decision_deadline", "deadline_write_crash", "preparation_timeout", "integration_deadline", "count_only_integration_deadline", "damaged_history", "worker_question", "count_only_worker_question", "count_only_normal_worker_question"])
def test_blocked_work_exits_even_if_recovery_cannot_start_it(tmp_path, mode):
    pytest.importorskip("backlog_harness", reason="Run this integration suite with the harness installed")
    technical_obstacle = mode in {
        "refused", "count_only_refused", "invalid", "count_only_invalid", "review", "timeout",
        "restart", "dependency_error", "closed_dependency", "lost_workspace", "invalid_checkpoint",
    }
    project = tmp_path / "project"
    project.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()

    git("init", "-b", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Recovery fixture")
    (project / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    (project / ".gitignore").write_text(".agent-ops/\n")
    queues = ["backlog/blocked", "backlog/defect-backlog", "backlog/user-action-required"]
    for folder in queues:
        (project / folder).mkdir(parents=True)
    for key, dependency in [("saved-change", ""), ("dependent", "\n## Dependencies\nsaved-change.\n")]:
        folder, status = queues[0], "Blocked"
        if mode == "deadline" and key == "saved-change":
            folder, status = queues[1], "Starting"
        if mode in {"decision_deadline", "deadline_write_crash"} and key == "saved-change":
            folder, status = queues[2], "User Action Required"
            dependency = "\n## Current User Action Required\n\n### Question for User\nRestore release selection?"
        if mode == "invalid" and key == "saved-change":
            dependency = "\n## Blocked Evidence\nConcrete blocker: The release manifest is missing.\n"
        if (mode.endswith("worker_question") or mode in {"worker_exit", "worker_timeout", "integration_deadline", "count_only_integration_deadline"}) and key == "dependent":
            folder, status = queues[1], "Waiting"
        if mode in {"integration_deadline", "count_only_integration_deadline", "lost_workspace"} and key == "saved-change":
            folder, status = queues[1], "Ready"
        if mode == "closed_dependency" and key == "saved-change":
            folder, status = queues[1], "Waiting"
            dependency = "\n## Dependencies\nretired-prerequisite.\n"
            (project / folder / "retired-prerequisite.md").write_text(
                "# Retired prerequisite\n\nStatus: Abandoned\nType: Defect\nProvider: file\nWork Item ID: retired-prerequisite\n")
        if mode == "dependency_error" and key == "saved-change":
            folder, status = queues[1], "Waiting"
            dependency = "\n## Dependencies\nmissing-prerequisite.\n"
        (project / folder / (key + ".md")).write_text(
            f"# {key}\n\nStatus: {status}\nType: Defect\nProvider: file\nWork Item ID: {key}\n{dependency}")
    if mode == "damaged_history":
        with (project / queues[0] / "saved-change.md").open("a") as item:
            item.write("\n## LangGraph Execution Evidence\n\n```json\n{damaged\n```\n")
        (project / queues[0] / "independent.md").write_text(
            "# Independent\n\nStatus: Blocked\nType: Defect\nProvider: file\nWork Item ID: independent\n")
    git("add", ".")
    git("commit", "-m", "Initial blocked queue")
    # These scenarios exercise the access agent's Ready response. Preserve
    # existing branches so native preparation cannot create a fresh assignment
    # and bypass the scripted refusal, timeout or workspace handoff.
    if mode in {"refused", "count_only_refused", "lost_workspace", "worker_exit",
                "worker_timeout", "invalid_checkpoint", "preparation_timeout",
                "integration_deadline", "count_only_integration_deadline"} or mode.endswith("worker_question"):
        git("branch", "work-item/saved-change")
    if mode == "count_only_integration_deadline":
        git("branch", "work-item/other")
    role = tmp_path / "agent.py"
    role.write_text(ROLE)
    calls = tmp_path / "calls"
    command = [sys.executable, str(role), str(calls), mode]
    state = tmp_path / "runner"
    if mode in {"deadline", "decision_deadline", "deadline_write_crash"}:
        from contextlib import closing
        import sqlite3

        state.mkdir()
        phase = "Starting"
        target = "backlog/defect-backlog/saved-change.md"
        if mode in {"decision_deadline", "deadline_write_crash"}:
            phase = "Applying your answer"
            target = "backlog/blocked/saved-change.md"
            request_folder = project / ".agent-ops/dashboard-decisions" / ("a" * 64)
            request_folder.mkdir(parents=True)
            row = next(r for r in inventory(project)["items"] if r["item_id"] == "saved-change")
            (request_folder / "request.json").write_text(json.dumps({
                "project": str(project), "item_id": row["item_id"], "observed": {"revision": row["revision"]},
                "decision": {"kind": "answer", "answer": "Restore the selection."},
            }))
            (request_folder / "result.json").write_text("{")
        from codex_backlog import status_watchdog as watch
        from codex_backlog.notifications import NotificationStore

        # Age the actual timer. A legacy timer without an owner generation must
        # restart rather than expire the current assignment.
        with closing(sqlite3.connect(state / "status-deadlines.sqlite")) as db, db:
            db.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT NOT NULL, started REAL NOT NULL)")
            watch.check(project, state, watch.LiveMonitor(project, state, current_only=True),
                        db, NotificationStore(tmp_path / "analytics"), "main")
            assert db.execute("UPDATE timers SET started=? WHERE item='saved-change' AND phase=? "
                              "AND generation IS NOT NULL", (time.time() - watch.DEADLINES[phase] - 1, phase)).rowcount == 1
        if mode == "deadline_write_crash":
            # The old path has gone and the new path does not exist yet. Only
            # the runner is restarted, so the tracker must discover the saved move.
            script = """
import os, signal
from pathlib import Path
from codex_backlog import status_watchdog
remove=Path.unlink
def crash(path,*args,**kwargs):
    remove(path,*args,**kwargs)
    if path.name=='saved-change.md':
        os.kill(os.getpid(),signal.SIGKILL)
Path.unlink=crash
status_watchdog.main()
"""
            import signal
            result = subprocess.run([sys.executable, "-c", script, "--repo", str(project),
                                     "--state", str(state), "--branch", "main",
                                     "--analytics", str(tmp_path / "analytics")], timeout=10)
            assert result.returncode == -signal.SIGKILL
            assert not (project / queues[2] / "saved-change.md").exists()
            assert not (project / target).exists()
        else:
            watchdog = subprocess.Popen([sys.executable, "-m", "codex_backlog.status_watchdog",
                                         "--repo", str(project), "--state", str(state), "--branch", "main",
                                         "--analytics", str(tmp_path / "analytics")])
            try:
                limit = time.monotonic() + 8
                while (subprocess.run(["git", "-C", str(project), "cat-file", "-e", "HEAD:" + target],
                                      capture_output=True).returncode or "Status: Blocked" not in git("show", "HEAD:" + target)):
                    assert watchdog.poll() is None and time.monotonic() < limit
                    time.sleep(.05)
                if mode == "decision_deadline":
                    assert str((request_folder / "request.json").relative_to(project)) in git("show", "HEAD:" + target)
            finally:
                watchdog.terminate()
                watchdog.wait(timeout=5)
    if mode == "lost_workspace":
        from backlog_harness.dispatch_receipts import DispatchReceipts
        from backlog_harness.engine import Item
        from codex_backlog.file_work_item_provider import material_revision

        state.mkdir()
        store = DispatchReceipts(state)
        item = Item("saved-change", str(tmp_path / "lost checkout"), "work/saved-change")
        revision = material_revision((project / queues[1] / "saved-change.md").read_text())
        event = ("ready", item.id, revision)
        assert store.start(event)
        store.assigned(event, item)
        store.stopped(item.id)
    config = tmp_path / "config.json"
    recovery = [sys.executable, str(ADAPTER / "recover-item.py")]
    if mode == "worker_question":
        # Lose the writer's reply after the Git transaction has already committed.
        wrapper = tmp_path / "question_reply.py"
        wrapper.write_text(
            "import json, pathlib, subprocess, sys\n"
            "data=sys.stdin.read(); req=json.loads(data); marker=pathlib.Path(sys.argv[1])\n"
            "child=subprocess.run(sys.argv[2:],input=data,text=True,capture_output=True)\n"
            "if req['action']=='publish_worker_question' and not marker.exists() and child.returncode==0:\n"
            "    marker.touch(); sys.exit(1)\n"
            "if req['action']=='publish_worker_question' and marker.exists(): marker.write_text('replayed')\n"
            "print(child.stdout); sys.exit(child.returncode)\n")
        recovery = [sys.executable, str(wrapper), str(tmp_path / "lost-answer"), *recovery]
    if mode == "outage":
        # Lose two reads, then lose acknowledgement *after* the genuine Git write.
        wrapper = tmp_path / "outage.py"
        wrapper.write_text(
            "import json, pathlib, subprocess, sys\n"
            "r=sys.stdin.read(); req=json.loads(r); counter=pathlib.Path(sys.argv[1])\n"
            "n=int(counter.read_text()) if counter.exists() else 0\n"
            "if req['item_id']=='saved-change' and req['action']=='observe_recovery' and n<2:\n"
            "    counter.write_text(str(n+1)); sys.exit(1)\n"
            "child=subprocess.run(sys.argv[2:], input=r, text=True, capture_output=True)\n"
            "if req['item_id']=='saved-change' and req['action']=='apply_recovery' and child.returncode==0:\n"
            "    sys.exit(1)\n"
            "print(child.stdout); sys.exit(child.returncode)\n")
        recovery = [sys.executable, str(wrapper), str(tmp_path / "reads"), *recovery]
    if mode in {"crash_write", "count_only_crash"}:
        wrapper = tmp_path / "interrupted.py"
        wrapper.write_text(
            "import io,json,os,signal,sys\nfrom pathlib import Path\n"
            "sys.path.insert(0,sys.argv[1]); from codex_backlog import recovery_update as w, recovery_transaction as tx\n"
            "request=json.load(sys.stdin); original=tx.durable_replace\n"
            "def stop(path,data,temp):\n"
            "    original(path,data,temp)\n"
            "    if request['action']=='apply_recovery' and request['item_id']=='saved-change' and path.suffix=='.md':\n"
            "        os.kill(os.getpid(),signal.SIGKILL)\n"
            "tx.durable_replace=stop; sys.stdin=io.StringIO(json.dumps(request)); w.main()\n")
        recovery = [sys.executable, str(wrapper), str(ADAPTER)]
    config.write_text(json.dumps({
        "project": str(project), "state": str(state), "access": command,
        "development": command, "merge": command, "evidence_dispatch": not mode.startswith("count_only_"),
        "log_level": "ERROR" if mode == "integration_deadline" else "INFO",
        "access_timeout": 0.6 if mode in {"timeout", "preparation_timeout"} else 4, "thread_cleanup": {"enabled": False},
        "scheduling": {"timeout": 1 if mode == "worker_timeout" else 30, "poll_interval": 0.15, "blocked_interval": 900 if mode in {"count_only_invalid", "invalid_checkpoint", "refused", "worker_exit", "worker_timeout", "preparation_timeout", "integration_deadline"} else 0.15, "unblock_timeout": 8},
        "work_item_provider": {"type": "file", "layout": "status-field", "paths": queues,
            "command": [sys.executable, str(ADAPTER / "ready-count.py")],
            "recovery_command": recovery},
    }))
    with (tmp_path / "output").open("w") as log:
        def start():
            return subprocess.Popen([sys.executable, "-m", "backlog_harness", "--config", str(config)],
                                    stdout=log, stderr=subprocess.STDOUT)
        if mode == "count_only_worker_question":
            # Stop after the real worker exits, before the parent can consume its result.
            script = """
import os
from backlog_harness.cli import main
from backlog_harness.process import Process
original = Process.wait
async def stop(self):
    result = await original(self)
    if result and result.status == 'user_action_required':
        os._exit(71)
    return result
Process.wait = stop
main()
"""
            done = subprocess.run([sys.executable, "-c", script, "--config", str(config)],
                                  stdout=log, stderr=subprocess.STDOUT, timeout=15)
            assert done.returncode == 71, (tmp_path / "output").read_text()[-1000:]
        runner = start()
        restarted = False
        try:
            if mode in {"integration_deadline", "count_only_integration_deadline"}:
                from contextlib import closing
                import sqlite3
                from codex_backlog import status_watchdog as watch
                from codex_backlog.notifications import NotificationStore

                limit = time.monotonic() + 12
                monitor = watch.LiveMonitor(project, state, current_only=True)
                notices = NotificationStore(tmp_path / "analytics")
                while True:
                    phases = watch.observe(project, state, monitor, notices)
                    if phases.get("saved-change", (None,))[0] == "Awaiting integration":
                        break
                    assert time.monotonic() < limit and runner.poll() is None, phases
                    time.sleep(.05)
                if mode == "count_only_integration_deadline":
                    other = project / queues[1] / "other.md"
                    other.write_text("# Other\n\nStatus: Ready\nProvider: file\nType: Defect\nWork Item ID: other\n")
                    git("add", str(other))
                    git("commit", "-qm", "Admit independent Ready item")
                    limit = time.monotonic() + 12
                    while "Status: Completed" not in git("show", "HEAD:" + str(other.relative_to(project))):
                        assert time.monotonic() < limit and runner.poll() is None, (tmp_path / "output").read_text()[-1500:]
                        time.sleep(.05)
                    assert calls.read_text().splitlines().count("development") == 2
                runner.terminate()
                runner.wait(timeout=10)
                # A checkout touched the unchanged file after the worker finished.
                saved_file = project / "backlog/defect-backlog/saved-change.md"
                saved_file.touch()
                assert saved_file.stat().st_mtime > phases["saved-change"][1]["phase_started"]
                # Both processes restart without any diagnostic history of this worker.
                (state / "activities.jsonl").write_bytes(b"")
                from codex_backlog.dashboard import dashboard_snapshot
                board = dashboard_snapshot(project, [state], tmp_path / "analytics", dispatch_state_dir=state)
                item = next(item for item in board["items"] if item["item_id"] == "saved-change")
                # The board reports persisted state. The dispatch projection
                # separately prevents another launch while integration is due.
                assert item["effective_state"] == item["stored_state"] == "Ready"
                restored = watch.observe(project, state, watch.LiveMonitor(project, state, current_only=True), notices)
                assert restored["saved-change"][0] == "Awaiting integration"
                from codex_backlog.file_work_item_provider import count_eligible
                selection = {"epic": None, "outside": False, "excluded": [], "paths": queues, "layout": "status-field"}
                count, pending = count_eligible(project, selection, state_dir=state)
                assert count == 0 and "saved-change" in pending
                database = state / "status-deadlines.sqlite"
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute("CREATE TABLE timers(item TEXT PRIMARY KEY, phase TEXT, started REAL)")
                    watch.check(project, state, watch.LiveMonitor(project, state, current_only=True), db, notices, "main")
                    assert db.execute("SELECT phase FROM timers WHERE item='saved-change'").fetchone() == ("Awaiting integration",)
                    assert db.execute("SELECT started FROM timers WHERE item='saved-change'").fetchone()[0] == phases["saved-change"][1]["phase_started"]
                clock = ("from codex_backlog import status_watchdog as w; original=w.time.time; "
                         "w.time.time=lambda: original()+3601; w.main()")
                guard = subprocess.Popen([sys.executable, "-c", clock,
                                          "--repo", str(project), "--state", str(state), "--branch", "main",
                                          "--analytics", str(tmp_path / "analytics")])
                try:
                    limit = time.monotonic() + 8
                    while "The developer reported success." not in git("show", "HEAD:backlog/defect-backlog/saved-change.md"):
                        assert time.monotonic() < limit and guard.poll() is None
                        time.sleep(.05)
                finally:
                    guard.terminate()
                    guard.wait(timeout=5)
                assert git("log", "--format=%s").count("Block saved-change after Awaiting integration timed out") == 1
                assert [n["occurrences"] for n in notices.snapshot()["items"]] == [1]
                runner = start()
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert runner.poll() is None, (tmp_path / "output").read_text()[-2000:]
                if mode == "restart" and not restarted and calls.exists() and "assess_recovery" in calls.read_text():
                    runner.terminate()
                    runner.wait(timeout=10)
                    runner = start()
                    restarted = True
                pending = project / ".git/backlog-harness-recovery"
                if technical_obstacle:
                    latest, _ = recovery_records(state, {}, {})
                    if "Recovery pass limit reached" in latest.get("saved-change", {}).get("text", ""):
                        break
                    if mode == "invalid_checkpoint" and (state / "dispatch-receipts.sqlite3").is_file():
                        from backlog_harness.dispatch_receipts import DispatchReceipts
                        watch = DispatchReceipts(state).reconciliation_watches().get("saved-change", {})
                        if watch.get("hold") and watch.get("outcome"):
                            break
                if ((project / queues[2] / "saved-change.md").exists()
                        and not list((project / queues[0]).glob("*.md")) and not list(pending.glob("*.json"))
                        and git("status", "--porcelain") == ""
                        and (mode != "worker_question" or ((tmp_path / "lost-answer").exists() and (tmp_path / "lost-answer").read_text() == "replayed"))):
                    break
                time.sleep(0.04)
            else:
                pytest.fail((tmp_path / "output").read_text()[-2500:])
        finally:
            runner.terminate()
            runner.wait(timeout=10)
    rows = {row["item_id"]: row for row in inventory(project)["items"]}
    assert rows["dependent"]["stored_state"] == "Waiting"
    if technical_obstacle:
        roles = calls.read_text().splitlines()
        assert rows["saved-change"]["stored_state"] in {"Blocked", "Ready", "Waiting"}
        assert not (project / queues[2] / "saved-change.md").exists()
        assert "Next check scheduled" not in latest["saved-change"]["text"]
        assert 1 <= roles.count("assess_recovery") <= 4
        if mode == "restart":
            assert restarted
        if mode == "invalid":
            assert "The release manifest is missing." in (project / queues[0] / "saved-change.md").read_text()
        if mode == "lost_workspace":
            assert "reconcile" not in roles and "development" not in roles
            assert not (tmp_path / "lost checkout").exists()
        if mode == "invalid_checkpoint":
            assert watch["attempts"] == roles.count("assess_reconciliation") == 2
            assert "Inspect the saved assignment" in watch["outcome"]["detail"]
            assert 1 <= roles.count("development") <= 4
        assert git("status", "--porcelain") == ""
        return
    assert rows["saved-change"]["stored_state"] == "User Action Required"
    assert rows["saved-change"]["user_action"]["question"]
    if mode.endswith("worker_question"):
        question = rows["saved-change"]["user_action"]
        assert question["question"] == "Which coordinator may run the pilot?"
        assert question["answer_guidance"] == "The original model is unavailable."
        assert question["options"] == ["Use the replacement.", "Wait for the original."]
        assert not (project / "unreviewed.txt").exists()
        roles = calls.read_text().splitlines()
        assert roles.count("development") == roles.count("assess_recovery") == 1
        assert "reconcile" not in roles
        assert git("log", "--format=%s").count("Recover saved-change to User Action Required") == 1
        return
    assert calls.read_text().splitlines().count("assess_recovery") == (1 if mode in {"outage", "crash_write", "count_only_crash", "deadline", "decision_deadline", "deadline_write_crash", "integration_deadline", "count_only_integration_deadline"} else 2)
    assert calls.read_text().splitlines().count("ready") == (2 if mode == "count_only_integration_deadline" else 1 if mode in {"worker_exit", "worker_timeout", "preparation_timeout", "integration_deadline"} else 0)
    assert git("status", "--porcelain") == ""
    if mode in {"integration_deadline", "count_only_integration_deadline"}:
        checks, _ = recovery_records(state, {}, {})
        check = checks["saved-change"]
        assert check["text"] == "Moved to User Action Required." and check["time"] > 0
    if mode == "count_only_integration_deadline":
        assert "blocked_items" not in calls.read_text().splitlines()
    if mode == "damaged_history":
        assert rows["independent"]["stored_state"] == "User Action Required"
        assert rows["saved-change"]["user_action"]["question"] == "Which saved run contains the original result?"
        assert "{damaged" in (project / queues[2] / "saved-change.md").read_text()
    if mode in {"worker_exit", "worker_timeout"}:
        roles = calls.read_text().splitlines()
        assert roles.count("development") == 1
        assert not {"failure", "status", "escalate", "reconcile"}.intersection(roles)
        assert git("log", "--format=%s").count("Worker published blocker") == 1
    if mode == "preparation_timeout":
        assert calls.read_text().splitlines().count("assess_reconciliation") == 1
    if mode == "deadline_write_crash":
        assert git("log", "--format=%s").count("Block saved-change after Applying your answer timed out") == 1
        assert str((request_folder / "request.json").relative_to(project)) in (project / queues[2] / "saved-change.md").read_text()
    if mode == "outage":
        assert (tmp_path / "reads").read_text() == "2"
        assert "Which release" in rows["saved-change"]["user_action"]["question"]
        assert git("log", "--format=%s").count("Recover saved-change to User Action Required") == 1


@pytest.mark.parametrize("delayed_read", [False, True], ids=["healthy", "one-item-unreadable"])
def test_runner_routes_each_blocked_item_to_its_next_owner(tmp_path, delayed_read):
    """Four blockers in one backlog. Check the actual worker, reviewer and user handoffs."""
    import signal

    pytest.importorskip("backlog_harness")
    project = tmp_path / "project"
    project.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()

    git("init", "-b", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Recovery fixture")
    (project / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    state = project / ".agent-ops/agentic-harness-test/run"
    state.parent.mkdir(parents=True)
    (state.parent / "deployment.json").write_text(json.dumps({"project": str(project), "state": str(state)}))
    (project / ".gitignore").write_text(".agent-ops/\n")
    queues = ["backlog/defect-backlog", "backlog/blocked", "backlog/user-action-required"]
    for queue in queues:
        (project / queue).mkdir(parents=True)
    for key in ("repair", "review", "choose", "dependent"):
        text = f"# {key}\n\nStatus: Blocked\nType: Defect\nProvider: file\nWork Item ID: {key}\n"
        if key == "dependent":
            text += "\n## Dependencies\nreview.\n"
        (project / queues[1] / f"{key}.md").write_text(text)
    # A different item's broken series must not mask these handoffs.
    (project / queues[0] / "deferred.md").write_text(
        "# Deferred\nStatus: Holding\nType: Defect\nProvider: file\nWork Item ID: deferred\n"
        "Series: backlog/defect-backlog/index.md\n"
    )
    (project / queues[0] / "index.md").write_bytes(b"\xff")
    git("add", ".")
    git("commit", "-m", "Four directly blocked items")
    git("branch", "work-item/repair")
    commit = git("rev-parse", "HEAD")
    git("branch", "review/review", commit)

    fixture = tmp_path / "roles.py"
    fixture.write_text("""
import json, os, subprocess, sys, time
from pathlib import Path
root = Path(sys.argv[1])
req = json.loads(Path(os.environ['HARNESS_REQUEST']).read_text())
action = req.get('action', req['role'])
key = req.get('target_item')
if action == 'assess_recovery':
    proposals = {
        'repair': ('Ready', {'instructions':'Open the saved build report and verify its checksum.'}),
        'review': ('Awaiting Review', {'branch':'review/review','candidate':sys.argv[2],'instructions':None}),
        'choose': ('User Action Required', {'question':'Which release should ship?', 'context':'Both releases passed.',
                                            'options':['Ship version one.', 'Ship version two.']})}
    state, update = proposals[key]
    result = {'next_status':state, 'work_item_update':update}
elif action == 'ready':
    assert key == 'repair'
    workspace = root/'assigned'
    subprocess.run(['git','worktree','add','-b','work/repair',str(workspace),'main'],check=True)
    result = {'items':[{'id':key,'branch':'work/repair','worktree':str(workspace)}]}
elif action == 'development':
    assert req['item']['id'] == 'repair'
    assert 'verify its checksum' in Path('backlog/defect-backlog/repair.md').read_text()
    (root/'developer-started').write_text(str(Path.cwd()))
    time.sleep(45)
    sys.exit(0)
elif action == 'merge':
    assert key == 'review' and sys.argv[2] in req['evidence']
    assert subprocess.check_output(['git','rev-parse','review/review'],text=True).strip() == sys.argv[2]
    (root/'review-started').write_text(req['evidence'])
    result = {'status':'success','detail':'Verified candidate reached the integrator.'}
else:
    raise ValueError(action)
Path(os.environ['HARNESS_RESULT']).write_text(json.dumps(result))
""")
    command = [sys.executable, str(fixture), str(tmp_path), commit]
    recovery = [sys.executable, str(ADAPTER / "recover-item.py")]
    if delayed_read:
        # One unreadable item stays in recovery until independent work has actually started.
        wrapper = tmp_path / "delayed_read.py"
        wrapper.write_text(
            "import json, subprocess, sys\nfrom pathlib import Path\n"
            "request=sys.stdin.read(); row=json.loads(request); control=Path(sys.argv[1])\n"
            "if row['item_id']=='choose' and not (control/'allow-read').exists():\n"
            "    (control/'read-failed').touch(); sys.exit(1)\n"
            "sys.exit(subprocess.run(sys.argv[2:],input=request,text=True).returncode)\n")
        recovery = [sys.executable, str(wrapper), str(tmp_path), *recovery]
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "project": str(project), "state": str(state), "evidence_dispatch": True,
        "access": command, "development": command, "merge": command, "thread_cleanup": {"enabled": False},
        "scheduling": {"poll_interval": .1, "blocked_interval": .1, "unblock_timeout": 6},
        "work_item_provider": {"type": "file", "layout": "status-field", "paths": queues,
                               "command": [sys.executable, str(ADAPTER / "ready-count.py")],
                               "recovery_command": recovery},
    }))
    with (tmp_path / "output").open("w") as stream:
        runner = subprocess.Popen([sys.executable, "-m", "backlog_harness", "--config", str(config)],
                                  stdout=stream, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if (delayed_read and not (tmp_path / "allow-read").exists()
                        and (tmp_path / "read-failed").exists()
                        and (tmp_path / "developer-started").exists() and (tmp_path / "review-started").exists()):
                    assert (project / queues[1] / "choose.md").is_file()
                    (tmp_path / "allow-read").touch()
                if (not list((project / queues[1]).glob("*.md")) and (tmp_path / "developer-started").exists()
                        and (tmp_path / "review-started").exists() and runner.poll() is None
                        and not list((project / ".git/backlog-harness-recovery").glob("*.json"))
                        and git("status", "--porcelain") == ""):
                    break
                assert runner.poll() is None
                time.sleep(.05)
            else:
                pytest.fail((tmp_path / "output").read_text()[-3000:])
            from codex_backlog.dashboard import dashboard_snapshot
            from codex_backlog.live_monitor import LiveMonitor

            live = LiveMonitor(project, state)
            deadline = time.monotonic() + 12
            while "repair" not in (runtime := live.snapshot()).get("assigned_items", []):
                assert runner.poll() is None and time.monotonic() < deadline, runtime
                time.sleep(.1)
            snapshot = dashboard_snapshot(project, [state], tmp_path / "analytics",
                                          dispatch_state_dir=state, runtime=runtime)
            displayed = {row["item_id"]: row["effective_state"] for row in snapshot["items"]}
            assert {key: displayed[key] for key in ("repair", "review", "choose", "dependent")} == {
                "repair": "Ready", "review": "Awaiting Review",
                "choose": "User Action Required", "dependent": "Waiting",
            }
            events = {(row["item_id"], row["status"]) for row in snapshot["history"]["provider"]}
            assert {("repair", "Ready"), ("review", "Awaiting Review"),
                    ("choose", "User Action Required"), ("dependent", "Waiting")} <= events
        finally:
            runner.send_signal(signal.SIGINT)
            runner.wait(timeout=10)
    rows = {row["item_id"]: row for row in inventory(project)["items"]}
    assert rows["choose"]["user_action"]["question"] == "Which release should ship?"
    assert rows["review"]["stored_state"] == "Awaiting Review"
    assert rows["dependent"]["effective_state"] == "Waiting"
    assert (tmp_path / "developer-started").read_text() == str(tmp_path / "assigned")
    assert git("status", "--porcelain") == ""


@pytest.mark.parametrize("evidence_dispatch", [False, True], ids=["count", "observer"])
@pytest.mark.parametrize("disconnect", [False, True], ids=["commit-wakeup", "tracker-outage"])
def test_idle_runner_finds_external_blocker_after_wakeup_or_tracker_outage(tmp_path, evidence_dispatch, disconnect):
    pytest.importorskip("backlog_harness")
    project = tmp_path / "project"
    project.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()
    git("init", "-b", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Wakeup fixture")
    (project / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    queues = ["backlog/blocked", "backlog/defect-backlog", "backlog/user-action-required"]
    for q in queues:
        (project / q).mkdir(parents=True)
    git("add", "PROJECT.yaml")
    git("commit", "-m", "Empty backlog")
    role = tmp_path / "role.py"
    role.write_text(ROLE)
    calls = tmp_path / "calls"
    command = [sys.executable, str(role), str(calls), "outage"]
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "project": str(project), "state": str(tmp_path / "runner"), "evidence_dispatch": evidence_dispatch,
        "access": command, "development": command, "merge": command, "thread_cleanup": {"enabled": False},
        "scheduling": {"poll_interval": .25 if disconnect else 900, "blocked_interval": .25 if disconnect else 900, "merge_interval": 900, "heartbeat_interval": 1},
        "work_item_provider": {"type": "file", "layout": "status-field", "paths": queues,
                               "command": [sys.executable, str(ADAPTER / "ready-count.py")],
                               "recovery_command": [sys.executable, str(ADAPTER / "recover-item.py")]},
    }))
    output = tmp_path / "output"
    with output.open("w") as log:
        runner = subprocess.Popen([sys.executable, "-m", "backlog_harness", "--config", str(config)],
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 8
            signal = '"event": "dispatch_observation"' if evidence_dispatch else '"event": "blocked_count"'
            while signal not in output.read_text():
                assert runner.poll() is None and time.monotonic() < deadline, output.read_text()[-2000:]
                time.sleep(.05)
            if disconnect:
                backlog = project / "backlog"
                offline = tmp_path / "disconnected"
                backlog.rename(offline)
                failure_events = {"dispatch_error"} if evidence_dispatch else {"ready_count_failed", "blocked_count_failed"}
                def outages():
                    rows = [json.loads(line) for line in output.read_text().splitlines() if line.startswith("{") and line.endswith("}")]
                    return [row for row in rows if row.get("event") in failure_events]
                while not outages():
                    assert runner.poll() is None and time.monotonic() < deadline, output.read_text()[-1200:]
                    time.sleep(.03)
                time.sleep(.65)
                assert len(outages()) == 1
                assert not calls.exists() or "assess_recovery" not in calls.read_text()
                offline.rename(backlog)
            path = project / queues[0] / "repair.md"
            path.write_text("# Repair\n\nStatus: Blocked\nType: Defect\nProvider: file\nWork Item ID: repair\n")
            git("add", str(path))
            git("commit", "-m", "External writer reported a blocker")
            deadline = time.monotonic() + 8
            while "Recover repair to User Action Required" not in git("log", "-2", "--format=%s"):
                assert runner.poll() is None and time.monotonic() < deadline, output.read_text()[-1600:]
                time.sleep(.05)
            assert "Which release should be verified?" in (project / queues[2] / "repair.md").read_text()
            assert calls.read_text().splitlines().count("assess_recovery") == 1
        finally:
            runner.terminate()
            runner.wait(timeout=8)


@pytest.mark.parametrize("missed_wakeup", [False, True], ids=["commit-noticed", "fallback-scan"])
def test_three_new_assignments_start_during_slow_blocker_assessment(tmp_path, missed_wakeup):
    import signal

    pytest.importorskip("backlog_harness")
    project = tmp_path / "project"
    project.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()
    git("init", "-b", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Concurrent recovery")
    (project / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    queues = ["backlog/defect-backlog", "backlog/blocked", "backlog/user-action-required"]
    for folder in queues:
        (project / folder).mkdir(parents=True)
    def item(key, state):
        return f"# {key}\n\nStatus: {state}\nWork Item ID: {key}\nProvider: file\nType: Defect\n"
    (project / queues[1] / "choose.md").write_text(item("choose", "Blocked"))
    git("add", ".")
    git("commit", "-qm", "One blocker")
    role = tmp_path / "agent.py"
    role.write_text("""
import fcntl,json,os,subprocess,sys,time
from pathlib import Path
root=Path(sys.argv[1])
req=json.loads(Path(os.environ['HARNESS_REQUEST']).read_bytes())
action=req.get('action',req['role'])
if action=='assess_recovery':
    if req['target_item'].startswith('block-'):
        history=root/'assessments'
        first=not history.exists()
        with history.open('a') as f: print(json.dumps([req['target_item'],req.get('previous_assessment')]),file=f)
        if first:
            Path(os.environ['HARNESS_RESULT']).write_text(json.dumps({'next_status':'Blocked','work_item_update':None}))
            sys.exit(0)
    (root/'assessment-started').touch()
    while not (root/'release-assessment').exists(): time.sleep(.05)
    reply={'next_status':'User Action Required','work_item_update':{
        'question':'Which release should ship?','context':'Two tested releases are available.',
        'options':['Ship version one.', 'Ship version two.']}}
elif action=='ready':
    key=req['target_item']
    work=root/key
    with (root/'git.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        subprocess.run(['git','worktree','add','-b','work/'+key,str(work),'HEAD'],check=True)
    reply={'items':[{'id':key,'branch':'work/'+key,'worktree':str(work)}]}
elif action=='development':
    key=req['item']['id']
    assert Path.cwd()==root/key and 'Status: Ready' in Path('backlog/defect-backlog',key+'.md').read_text()
    with (root/'workers').open('a') as f: print(key,file=f)
    time.sleep(30)
    sys.exit(1)
else: raise ValueError(action)
Path(os.environ['HARNESS_RESULT']).write_text(json.dumps(reply))
""")
    command = [sys.executable, str(role), str(tmp_path)]
    state = tmp_path / "runner"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "project": str(project), "state": str(state), "evidence_dispatch": True,
        "access": command, "development": command, "merge": command, "thread_cleanup": {"enabled": False},
        "scheduling": {"capacity": 3, "poll_interval": 1 if missed_wakeup else 900, "blocked_interval": .4 if missed_wakeup else 900,
                       "heartbeat_interval": .2},
        "work_item_provider": {"type": "file", "layout": "status-field", "paths": queues,
                               "command": [sys.executable, str(ADAPTER / "ready-count.py")],
                               "recovery_command": [sys.executable, str(ADAPTER / "recover-item.py")]},
    }))
    entry = ["-m", "backlog_harness"]
    if missed_wakeup:
        entry = ["-c", "from backlog_harness.work_item_provider import GitCommitWatch; "
                       "GitCommitWatch.changed=lambda self:False; from backlog_harness.cli import main; main()"]
    with (tmp_path / "output").open("w") as log:
        runner = subprocess.Popen([sys.executable, *entry, "--config", str(config)], stdout=log, stderr=subprocess.STDOUT)
        def until(condition):
            end = time.monotonic() + 12
            while not condition():
                assert runner.poll() is None and time.monotonic() < end, (tmp_path / "output").read_text()[-1600:]
                time.sleep(.05)
        try:
            until((tmp_path / "assessment-started").exists)
            for key in ("a", "b", "c"):
                git("branch", "work-item/" + key)
                (project / queues[0] / (key + ".md")).write_text(item(key, "Ready"))
            git("add", ".")
            git("commit", "-qm", "Three ready assignments")
            workers = tmp_path / "workers"
            until(lambda: workers.exists() and len(workers.read_text().splitlines()) == 3)
            assert (project / queues[1] / "choose.md").is_file()
            git("commit", "--allow-empty", "-qm", "Repeat scheduler wake")
            (tmp_path / "release-assessment").touch()
            until(lambda: "Recover choose to User Action Required" in git("log", "-2", "--format=%s"))
            assert sorted(workers.read_text().splitlines()) == ["a", "b", "c"]
            until(lambda: len(json.loads((state / "heartbeat.json").read_bytes())["active_items"]) == 3)
            if missed_wakeup:
                # All three developers still own their slots when both blockers arrive.
                for key in ("block-one", "block-two"):
                    (project / queues[1] / (key + ".md")).write_text(item(key, "Blocked"))
                git("add", "backlog")
                git("commit", "-qm", "Two more items need recovery")
                until(lambda: all((project / queues[2] / (key + ".md")).is_file() for key in ("block-one", "block-two")))
                attempts = [json.loads(line) for line in (tmp_path / "assessments").read_text().splitlines()]
                (first, initial), (second, independent), (retry, previous) = attempts
                assert first != second and first == retry and initial is independent is None and previous
                assert sorted(workers.read_text().splitlines()) == ["a", "b", "c"]
                assert not any(row["effective_state"] == "Blocked" for row in inventory(project)["items"])
                time.sleep(2.1)
                assert len((tmp_path / "assessments").read_text().splitlines()) == 3
        finally:
            runner.send_signal(signal.SIGINT)
            runner.wait(timeout=8)


@pytest.mark.parametrize("damaged", [False, True], ids=["ordinary", "restore-instructions"])
def test_counted_backlog_integrates_same_worker_after_two_controller_losses(tmp_path, damaged):
    """Lose the controller after releasing development, then after the actual Git merge."""
    pytest.importorskip("backlog_harness")
    import sqlite3
    from contextlib import closing

    project = tmp_path / "project"
    project.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()

    git("init", "-qb", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Restart fixture")
    (project / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    for queue in ["blocked", "defect-backlog"]:
        (project / "backlog" / queue).mkdir(parents=True)
    (project / "backlog/blocked/repair.md").write_text(
        "# Repair\n\nStatus: Blocked\nType: Defect\nProvider: file\nWork Item ID: repair\n")
    if damaged:
        with (project / "backlog/blocked/repair.md").open("ab") as f:
            f.write(b"\n## Requirements\nNever publish the private value. Use \xff.\n")
        (project / "release-plan.txt").write_text("Never publish the private value. Use the checked value.")
    git("add", ".")
    git("commit", "-qm", "Blocked repair")
    git("branch", "work-item/repair")

    state = tmp_path / "state"
    roles = tmp_path / "roles.py"
    roles.write_text("""
from pathlib import Path
import json, os, subprocess, sys
req = json.loads(Path(os.environ["HARNESS_REQUEST"]).read_text())
root = Path(sys.argv[1])
action = req.get("action", req["role"])
with (root / "calls").open("a") as handle:
    print(json.dumps([action, req.get("target_item"), req.get("evidence")]), file=handle)
if action == "blocked_items":
    key = Path("backlog/blocked/repair.md")
    result = {"items": [{"id":"repair","title":"Repair","revision":"one"}] if key.exists() else []}
elif action == "assess_recovery":
    instructions = ("Restore the requirements from release-plan.txt before verifying the checked value."
                    if Path("release-plan.txt").exists() else "Restore the checked value.")
    result = {"next_status": "Ready", "work_item_update":{"instructions":instructions}}
elif action == "ready":
    checkout = root / "candidate"
    if not checkout.exists():
        subprocess.run(["git","worktree","add","-qb","work/repair",str(checkout),"main"],check=True)
    result = {"items":[{"id":"repair","branch":"work/repair","worktree":str(checkout)}]}
elif action == "development":
    path = Path("backlog/defect-backlog/repair.md")
    delivered = path.read_text()
    if Path("release-plan.txt").exists():
        assert "before resuming the original task" in delivered
        assert "Restore the requirements from release-plan.txt" in delivered
        delivered += "\\n## Restored requirements\\n" + Path("release-plan.txt").read_text() + "\\n"
    path.write_text(delivered.replace("Status: Ready","Status: Completed"))
    Path("repaired.txt").write_text("checked")
    subprocess.run(["git","add","."],check=True)
    subprocess.run(["git","commit","-qm","Deliver repaired value"],check=True)
    (root/"worker").write_text(Path(os.environ["HARNESS_REQUEST"]).parent.name)
    result = {"status":"success"}
elif action == "merge":
    if req.get("target_item") == "repair":
        assert req["evidence"] == (root/"worker").read_text()
        subprocess.run(["git","merge","--no-ff","-qm","Integrate repair","work/repair"],check=True)
    result = {"status":"success"}
else:
    raise ValueError(action)
Path(os.environ["HARNESS_RESULT"]).write_text(json.dumps(result))
""")
    command = [sys.executable, str(roles), str(tmp_path)]
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "project": str(project), "state": str(state), "evidence_dispatch": False,
        "access": command, "development": command, "merge": command, "thread_cleanup": {"enabled": False},
        "scheduling": {"poll_interval": .1, "blocked_interval": .2, "merge_interval": 300, "heartbeat_interval": 1},
        "work_item_provider": {"type": "file", "layout": "status-field",
            "paths": ["backlog/defect-backlog", "backlog/blocked"],
            "command": [sys.executable, str(ADAPTER / "ready-count.py")],
            "recovery_command": [sys.executable, str(ADAPTER / "recover-item.py")]},
    }))
    first = """
import asyncio, os
from backlog_harness.cli import main
from backlog_harness.engine import Harness
from backlog_harness.process import Agents
async def unavailable(self):
    await asyncio.Event().wait()
Harness.merges = unavailable
original = Agents.release_worker
def crash(self, invocation):
    original(self, invocation)
    os._exit(74)
Agents.release_worker = crash
main()
"""
    second = """
import os
from backlog_harness.cli import main
from backlog_harness.dispatch_receipts import DispatchReceipts
DispatchReceipts.finish_integration = lambda *args: os._exit(75)
main()
"""
    def events(action):
        with closing(sqlite3.connect(state / "blocked-recovery/dispatch-receipts.sqlite3")) as db:
            return db.execute("SELECT item,evidence,state FROM receipts WHERE action=?", (action,)).fetchall()

    with (tmp_path / "output").open("w") as log:
        def interrupt(script, expected):
            result = subprocess.run([sys.executable, "-c", script, "--config", str(cfg)],
                                    stdout=log, stderr=subprocess.STDOUT, timeout=25)
            assert result.returncode == expected, (tmp_path / "output").read_text()[-1200:]
        interrupt(first, 74)
        worker = (tmp_path / "worker").read_text()
        assert events("merge") == [("repair", worker, "pending")]
        assert not (project / "repaired.txt").exists()
        interrupt(second, 75)
        assert (project / "repaired.txt").read_text() == "checked"
        assert events("merge") == [("repair", worker, "started")]
        runner = subprocess.Popen([sys.executable, "-m", "backlog_harness", "--config", str(cfg)],
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            limit = time.monotonic() + 15
            while events("merge") != [("repair", worker, "finished")]:
                assert time.monotonic() < limit and runner.poll() is None, (tmp_path / "output").read_text()[-1500:]
                time.sleep(.04)
        finally:
            runner.terminate()
            runner.wait(timeout=10)
    calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    assert [row[0] for row in calls].count("development") == 1
    assert [row for row in calls if row[:2] == ["merge", "repair"]] == [["merge", "repair", worker]]
    assert "reconcile" not in [row[0] for row in calls]
    assert inventory(project)["items"][0]["stored_state"] == "Completed"
    assert git("log", "--format=%s").count("Integrate repair") == 1
    if damaged:
        assert "Never publish the private value. Use the checked value." in git(
            "show", "HEAD:backlog/defect-backlog/repair.md")


@pytest.mark.parametrize("evidence_dispatch,initial", [(False, "Ready"), (True, "Waiting")])
@pytest.mark.parametrize("damage", ["series", "instructions"])
def test_runner_publishes_questions_despite_unreadable_record(tmp_path, evidence_dispatch, initial, damage):
    pytest.importorskip("backlog_harness")
    from codex_backlog.dashboard import dashboard_snapshot
    from codex_backlog.decisions import DecisionBridge

    project = tmp_path / "project"
    project.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()

    git("init", "-qb", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Series recovery fixture")
    (project / "PROJECT.yaml").write_text("workflow_selection:\n  canonical_primary_branch: main\n")
    (project / ".gitignore").write_text(".agent-ops/\n")
    queues = ["backlog/defect-backlog", "backlog/blocked", "backlog/user-action-required"]
    for queue in queues:
        (project / queue).mkdir(parents=True)
    index = project / queues[0] / "index.md"
    if damage == "series":
        index.write_bytes(b"\xff")
    for key, state, folder, info in [
        ("choose-order", initial, queues[0], f"Series: {queues[0]}/index.md\n" if damage == "series" else ""),
        ("independent", "Blocked", queues[1], ""),
        ("dependent", "Waiting", queues[0], "\n## Dependencies\nchoose-order.\n"),
    ]:
        (project / folder / (key + ".md")).write_text(
            f"# {key}\nStatus: {state}\nType: Defect\nProvider: file\nWork Item ID: {key}\n{info}")
    if damage == "instructions":
        with (project / queues[0] / "choose-order.md").open("ab") as record:
            record.write(b"\n## Release order\nUse \xff after approval.\n")
    git("add", ".")
    git("commit", "-qm", "Unreadable order and an independent blocker")
    question = "Which release plan should supply the missing order?"
    fixture = tmp_path / "roles.py"
    fixture.write_text("""
import json, os, sys
from pathlib import Path
req = json.loads(Path(os.environ['HARNESS_REQUEST']).read_bytes())
action = req.get('action', req['role'])
if action == 'merge' and not req.get('target_item'):
    result = {'status':'success'}
else:
    key = req.get('target_item')
    assert action == 'assess_recovery' and key in {'choose-order','independent'}, req
    with Path(sys.argv[1]).open('a') as log:
        print(key,file=log)
    result = {'next_status':'User Action Required', 'work_item_update':{
        'question':sys.argv[2] if key == 'choose-order' else 'Which release should ship?',
        'context':req['observation']['scheduling_issue'] if key == 'choose-order' else 'Two releases are available.',
        'options':['Use the current release plan.', 'Use the archived release plan.']}}
Path(os.environ['HARNESS_RESULT']).write_text(json.dumps(result))
""")
    calls = tmp_path / "calls"
    roles = [sys.executable, str(fixture), str(calls), question]
    state = tmp_path / "state"
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "project": str(project), "state": str(state), "evidence_dispatch": evidence_dispatch,
        "access": roles, "development": roles, "merge": roles, "thread_cleanup": {"enabled": False},
        "scheduling": {"poll_interval": .1, "blocked_interval": .1, "merge_interval": 300},
        "work_item_provider": {"type": "file", "layout": "status-field", "paths": queues,
                               "command": [sys.executable, str(ADAPTER / "ready-count.py")],
                               "recovery_command": [sys.executable, str(ADAPTER / "recover-item.py")]},
    }))
    with (tmp_path / "output").open("w") as log:
        runner = subprocess.Popen([sys.executable, "-m", "backlog_harness", "--config", str(cfg)],
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 18
            while git("log", "--format=%s").count("to User Action Required") < 2:
                assert runner.poll() is None and time.monotonic() < deadline, (tmp_path / "output").read_text()[-1200:]
                time.sleep(.08)
            board = dashboard_snapshot(project, [state], tmp_path / "analytics", dispatch_state_dir=state,
                                       decisions=DecisionBridge(project, [sys.executable]))
            states = {row["item_id"]: row["effective_state"] for row in board["items"]}
            assert states == {"choose-order":"User Action Required", "independent":"User Action Required", "dependent":"Waiting"}
            assert board["decisions"]["bindings"]["choose-order"]["question"] == question
        finally:
            runner.terminate()
            runner.wait(timeout=8)
    assert sorted(calls.read_text().splitlines()) == ["choose-order", "independent"]
    if damage == "series":
        assert index.read_bytes() == b"\xff"
        assert "Status: User Action Required" in (project / queues[0] / "choose-order.md").read_text()
    else:
        current = (project / queues[2] / "choose-order.md").read_text()
        assert "## Restore original instructions" in current and "UTF-8" in current
    assert git("status", "--porcelain") == ""
