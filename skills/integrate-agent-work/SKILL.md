---
name: integrate-agent-work
description: Use when combining accepted work from multiple branches, worktrees, or agents.
metadata:
  category: development-practice
---

# Integrate Agent Work

Use this skill when accepted work from separate branches or worktrees must be integrated into main.

## Goal

Keep work separate during implementation. Merge only reviewed, verified, and committed changes. The merge agent resolves conflicts, verifies the combined result, and records cleanup eligibility.

## Preconditions

Before merging a worktree:

- Applicable project instructions own resource-coordination selection. They load the selected
  procedure, if any. Apply the loaded resource-coordination procedure when its event contract
  requires protection during integration. Preserve the complete behavior and evidence that the
  loaded procedure requires. When applicable project instructions select none and load no
  resource-coordination procedure, perform no claim procedure and no claim-specific evidence
  handling. In that none-selected case, do not discover, acquire, heartbeat, or release claims.
- Confirm the source worktree has no uncommitted task changes unless the handoff explicitly says how to handle them.
- Confirm the source branch has a meaningful commit for the completed unit.
- Read the source agent status, final notes, verification results, and known risks.
- Identify the existing feature branch and its checkout. Confirm the primary checkout is attached to the configured main branch.

## Economic Replanning

Before resuming stale work or repeating costly conflict resolution, apply the economic
reassessment in estimate-agent-work. Preserve the old candidate and evidence. When the
Orchestrator selects a lower future-cost approach within the approved scope and budget,
create a new delivery branch from current main and port selected changes or reimplement.
Record the decision and original item identity; carry all prior spending forward. This is an
explicit exception to retaining the existing feature branch, not permission to create generic
integration worktrees or discard acceptance requirements. Requestor approval is required for
additional budget, reduced scope or abandoning the requested outcome.

## Merge Workflow

1. Process accepted features in dependency order. Record the source commit IDs and accepted files. Inspect the commits and paths the merge would introduce. If they include unrelated work, return the feature to its owner for a scoped handoff on the existing feature branch.
2. Merge the accepted feature directly into main in the primary checkout. Do not create integration branches or worktrees for merging or verification.
3. If Git reports a content conflict, abort the attempted merge on main and confirm its previous tip, index and working files are preserved. In the existing feature checkout, merge current main into the feature branch. Resolve the conflicts there, commit the resolution, and verify the affected behavior. Preserve the original accepted commit and review any substantive change to its behavior.
4. Return to the primary checkout and merge the resolved feature into current main. If main advanced and conflicts again, reassess the economics before repeating the procedure using its latest tip. Treat an overlapping local edit or another Git error according to its actual cause.
5. Run focused post-merge tests on main. If a check fails because of the contribution, diagnose it, commit the correction on the existing feature branch, and merge and test again until the checks pass. Escalate an unresolved product decision or external blocker with the specific evidence. Record the tested main commit and the original feature branch's cleanup eligibility.

## Conflict Handling

- Read both sides before resolving a conflict.
- Check specs, tests, and source agent notes when intent is unclear.
- Do not delete functionality merely because it conflicts.
- If two agents changed the same behavior differently, preserve the documented product intent and update tests to match it.
- If intent cannot be determined safely, stop and report the exact conflicting files and decisions needed.

## Verification

Select tests from the merged files, changed behavior, and actual dependency paths:

- Run focused unit or contract tests for the changed behavior.
- Run an integration test only when the merge crosses a real component boundary.
- Run an end-to-end test only when the changed behavior is observable only through that workflow.
- Run git diff --check before committing.

Never treat a clean merge as proof that the merged application works.

## Cleanup

After a source is merged and verified:

- Record the merge commit or integration commit.
- Stop or hand off runtime resources.
- Remove completed worktrees only when the repository policy allows it and the branch has been safely integrated.
- Leave failed or blocked worktrees intact with a clear status note.

## Final Report

Report:

Include coordination evidence only when the loaded procedure requires it. In the none-selected
case, omit claim-specific fields, placeholders, and not-applicable results.

- Source branches or worktrees merged.
- Commit hashes created.
- Verification commands and outcomes.
- Remaining blockers.
- Worktrees removed or intentionally kept.
