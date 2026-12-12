---
name: deliver-work-item-feature-branch
description: Complete a normalized work item through one reviewable feature branch, provider-accurate pull-request or merge-request publication, accepted corrections, required checks, observed merge, and final provider lifecycle evidence. Use when the selected completion process is feature-branch or a request explicitly requires reviewed branch delivery through merge.
metadata:
  category: development-practice
---

# Deliver Work Item Feature Branch

## Interface Conformance

This deliver-work-item interface provider preserves one delivery identity through review, corrections and merge. It does not select the Commit provider and does not mutate Persistence. It must not dispatch a provider manager, Dev Backlog Steward, or any Persistence mutation.

## Dependencies

- Applicable project instructions own resource-coordination selection. They load the selected
  procedure, if any. Apply the loaded resource-coordination procedure when its event contract
  requires protection during publication. Preserve the complete behavior and evidence that the
  loaded procedure requires. When applicable project instructions select none and load no
  resource-coordination procedure, perform no claim procedure and no claim-specific evidence
  handling. In that none-selected case, do not discover, acquire, heartbeat, or release claims.

## Deliver Work Item

Before mutation resolve the opaque Work Item ID, provider selector, title, requirements, acceptance criteria, dependencies and verification expectations. Independently resolve repository, host, remote, base, feature branch and merge policy from project configuration or explicit user direction. Never infer the host or provider from available tools, templates, records or remotes. Confirm branch, push, publication/update and requested merge authority, approval/check requirements, dependency order, draft request and any existing publication identity.

Consume an already accepted, independently reviewed and verified candidate commit. This skill must not modify source files or implement review corrections.

## UI Screenshot Acceptance

For a UI fix or visual acceptance case, require the project's shared screenshot validator to PASS for the exact source and evidence commits, plus the independent verifier's visual acceptance. Missing contracts, manifests or images do not waive this gate. Preserve the result, requirement binding and evidence commit. Revalidate at merge. If a source or conflict resolution changes the tested workflow, require fresh Playwright and visual acceptance before integration. This verifier gate neither requires human approval nor replaces post-delivery acceptance.

## Candidate Publication

Inspect scope, base, dependencies, publication, Git and remote state. Match the clean worktree, commit and paths to fresh review and checks. Create or reuse the intended feature branch at that commit, push only that branch and verify the remote head. Create or update one host record:

- For GitHub, use create-pull-request and GitHub evidence. Call it a pull request.
- For GitLab, use the configured merge-request capability and GitLab evidence. Call it a merge request. Observe GitLab reviews, pipelines and merge status with GitLab tools.
- For another host require a configured capability with accurate terminology, readiness, reviews, checks and merge evidence. Apply [create-pull-request](../create-pull-request/SKILL.md) only where pull-request terminology is accurate.

Block any host without an accurate configured capability.

Publish ready unless an explicit draft request or concrete publication, host-check or dependency gate requires draft. Verify the opaque ID without parsing, selector, host, URL, base, head, commit, dependencies, review order, checks and ready/draft state.

Successful publication returns AWAITING_REVIEW while required gates remain pending. A ready publication is not READY delivery evidence. AWAITING_REVIEW performs no Persistence mutation.

## Review And Check Loop

Retrieve the existing publication by durable identity and classify findings. Refer scope changes to the coordinator. Return every source correction request to the caller for Dev Orchestrator to route to the original Dev Coder. Resume the same branch, publication, and delivery identity only after the replacement candidate passes fresh independent review and verification. Push the accepted replacement, verify the publication head and observe rerun checks. Use host-native approvals, checks or pipelines and dependency order.

## Host State Decision Table

Use observed host state. Any failed required gate, ownership conflict or unsafe dependency is BLOCKED. Ordinary pending gates remain AWAITING_REVIEW.

| Scenario | Required observed evidence | Disposition |
| --- | --- | --- |
| Ready publication | Ready pull request or merge request; review or merge remains pending | AWAITING_REVIEW |
| Explicit draft | Existing draft requested by the user or tracking named incomplete implementation, publication, check or dependency work | AWAITING_REVIEW |
| Review correction | Existing publication points to the independently re-reviewed and re-verified replacement candidate on the same branch; affected host checks reran | AWAITING_REVIEW |
| Checks pending | Required checks or pipelines have not completed for the current head | AWAITING_REVIEW |
| Check failure | A required check or pipeline failed for the current head | BLOCKED |
| Approval pending | Required current-head approval has not arrived | AWAITING_REVIEW |
| Dependency pending | Required dependency has not merged in the configured order | AWAITING_REVIEW |
| Merge pending | Host remains open even when other merge evidence is present | AWAITING_REVIEW |
| Merge complete | Required approvals and checks passed; dependencies merged; host reports merged; final merged commit is reachable from the configured base | READY |
| Merge evidence mismatch | Host reports merged but the resulting verified commit is not reachable from the configured base | BLOCKED |
| Closed unmerged | Host reports closed without merge evidence | BLOCKED |
| Superseded | Publication was replaced without a verified same-work-item relationship and preserved branch history | BLOCKED |
| Missing authority | Required branch, push, publication, update, or requested merge authority is absent | BLOCKED |
| Terminology mismatch | GitHub evidence is shaped as a merge request or GitLab evidence is shaped as a pull request | BLOCKED |

## Merge And Completion Gate

Require approvals current for the published head, passing checks on the exact candidate being merged and dependencies merged in configured order. The pull request or merge request reports a merged state and its merge and resulting verified commits are reachable from the configured base branch in Git before READY.

For a merge strategy that preserves the published head, verify both the published commit and final merge commit with the project-supported equivalent of these read-only ancestry checks:

```bash
git merge-base --is-ancestor PUBLISHED_HEAD CONFIGURED_BASE
git merge-base --is-ancestor FINAL_MERGED_COMMIT CONFIGURED_BASE
```

When the configured strategy rebases or squashes, record the provider-observed mapping from the published head to the resulting verified commit, then apply the final-commit ancestry check. Never treat the missing published-head ancestry expected from that configured strategy as silent success.

A closed-unmerged, abandoned, replaced, or superseded publication cannot return READY. Follow an explicit replacement only after its relationship to the same work item and branch history is verified; otherwise return BLOCKED with both references.

When the selected provider exposes delivery acceptance, request active Awaiting acceptance with Delivery Acceptance schema version 1, pending state, delivery ID, source commit, main commit and delivered-at. When the selected provider does not expose delivery acceptance, request its existing terminal Completed update with provider-native terminal evidence. Do not request a Delivery Acceptance binding or an unavailable human-disposition action. For provider none, record task-local terminal COMPLETED delivery before returning READY with complete evidence and no binding.

Return the prepared handoff to the caller in the provider-required location. The orchestrator separately decides when to dispatch Persistence and reconciles any failure. Until the provider records the update, its item remains undelivered. Persistence failure does not change Commit READY into BLOCKED or erase delivery evidence. The handoff must not report human acceptance or archive movement.

## Results

Return exactly one disposition with deciding evidence:

Include coordination evidence only when the loaded procedure requires it. In the none-selected
case, omit claim-specific fields, placeholders, and not-applicable results.

- AWAITING_REVIEW: Work Item ID and provider selector, branch, pushed commit, pull-request or merge-request URL, base and head, ready or draft state, review and dependency order, completed checks, and every outstanding review, check, dependency, or merge gate. Prepare the nonterminal Persistence handoff, or record task-local AWAITING_REVIEW for provider none.
- READY: all publication evidence plus required approvals and checks, merged state, final merge commit, configured base-branch reachability, and the provider lifecycle update this evidence authorizes.
- BLOCKED: preserved branch, commits, publication URL when one exists, provider-accurate state, exact missing evidence or authority, and the next safe action.
