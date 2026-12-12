"""Deterministic access-agent double for the real engine/process/provider boundary.

This fixture owns only the disposable project's records. It does not implement
production lifecycle policy or prove a live model followed its instructions.
"""
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def main():
    request_path = Path(os.environ["HARNESS_REQUEST"])
    request = json.loads(request_path.read_text())
    identity = request.get("target_item") or request["item"]["id"]
    paths = list(Path("backlog").glob(f"*/{identity}.md"))
    assert len(paths) == 1
    source = paths[0]
    content = source.read_text()
    if request["action"] == "observe_recovery":
        assert request["expected_proposal"]["next_status"] == "User Action Required"
        assert source.parent.name == "user-action-required"
        assert "Status: User Action Required" in content
        assert "### Question for the User" in content
        assert git("show", f"HEAD:{source}") == content.strip()
        revision = git("rev-parse", f"HEAD:{source}")
        result = {
            "state": "User Action Required", "title": content.splitlines()[0],
            "revision": revision, "dispatch_revision": revision,
            "handoff_confirmed": True, "unfinished_prerequisites": [], "blocker_reason": None,
        }
    elif request["action"] == "failure":
        source.write_text(content + f"\n## Failure Evidence\n{request['reason']}\n")
        result = {"transient": False}
    elif request["action"] == "escalate":
        question = "Which validation target should the next attempt use?"
        content = content.replace("Status: Running", "Status: User Action Required", 1)
        content += f"\n## User Action Required\n### Question for the User\n{question}\n"
        destination = Path("backlog/user-action-required") / source.name
        destination.parent.mkdir(exist_ok=True)
        source.rename(destination)
        destination.write_text(content)
        git("add", "--", str(source), str(destination))
        git("commit", "--only", "-m", "Request a decision", "--", str(source), str(destination))
        assert git("show", f"HEAD:{destination}") == content.strip()
        result = {"status": "user_action_required", "detail": question}
    else:
        assert request["action"] == "hold"
        reason, authority = request["reason"], request["authority"]
        content = content.replace("Status: Running", "Status: Holding", 1)
        content += (
            "\n## Lifecycle Disposition\nState: Holding\n"
            f"Reason: {reason}\nDecision Owner: {authority}\n"
            f"Recorded At: {datetime.now(timezone.utc).isoformat()}\n"
            "Next Action: Coordinator reconciles the recorded cause.\n"
            "Resume Condition: Authorized recovery resolves the cause.\n"
            f"Evidence: {request_path}; preserved Failure Evidence\n"
        )
        destination = Path("backlog/holding") / source.name
        destination.parent.mkdir(exist_ok=True)
        source.rename(destination)
        destination.write_text(content)
        git("add", "--", str(source), str(destination))
        git("commit", "--only", "-m", "Record attributed hold", "--", str(source), str(destination))
        assert git("show", f"HEAD:{destination}") == content.strip()
        assert not git("diff", "HEAD", "--", str(source), str(destination))
        result = {"updated": True}
    Path(os.environ["HARNESS_RESULT"]).write_text(json.dumps(result))


if __name__ == "__main__":
    main()
