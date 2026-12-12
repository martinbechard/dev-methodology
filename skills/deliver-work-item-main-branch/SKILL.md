---
name: deliver-work-item-main-branch
description: Complete a verified work item by deliberately integrating its accepted commit into the configured main branch, verifying the integrated state, and observing exact main reachability before any Work-item lifecycle closure. Use when the effective completion selector is main-branch.
metadata:
  category: development-practice
---

# Deliver Work Item Main Branch

## Interface Conformance

This deliver-work-item interface provider consumes the accepted commit unchanged. It does not select the Commit provider and does not mutate Persistence. Preserve one delivery identity through retries and observation.

## Deliver Work Item

This skill owns Git delivery and main observation. It must not dispatch a provider manager, Dev Backlog Steward, or any Persistence mutation.

Before shared mutation, record the opaque Work Item ID without parsing, Persistence selector (or none), lifecycle evidence, main-branch selector, configured main and authorized local/remote delivery. Block missing evidence or authority, selector mismatch and ambiguous main. Checkout, remote default and provider cannot supply main.

Before refreshing main, pin the accepted commit, branch, clean source worktree and exact paths. Work may originate in a primary or private worktree. Confirm all required independent review findings are resolved, record accepted source commands or provider checks and outcomes, and choose the smallest credible integrated checks.

## UI Screenshot Acceptance

For a UI fix or visual acceptance case, require the project's shared screenshot validator to PASS for the exact source and evidence commits, plus the independent verifier's visual acceptance. Missing contracts, manifests or images do not waive this gate. Preserve the result, requirement binding and evidence commit. Revalidate at merge. If a source or conflict resolution changes the tested workflow, require fresh Playwright and visual acceptance before integration. This verifier gate neither requires human approval nor replaces post-delivery acceptance.

## Resource Coordination

Applicable project instructions own resource-coordination selection. They load the selected
procedure, if any. Apply the loaded resource-coordination procedure when its event contract
requires protection during integration. Preserve the complete behavior and evidence that the
loaded procedure requires. When applicable project instructions select none and load no
resource-coordination procedure, perform no claim procedure and no claim-specific evidence
handling. In that none-selected case, do not discover, acquire, heartbeat, or release claims.
Provider closure remains a separate Persistence transaction.

## Main Reconciliation

Confirm the primary checkout is on configured main. The globally clean route remains the normal route. Refresh authorized remote references when required and compare local main, remote main and source. Preserve unrelated main advances. Return BLOCKED with observed commits rather than reset, force-update or discard history. If current main already contains the change, do not manufacture a topology-only merge. Verify and observe the existing tip.

## Unrelated Dirty Main Route

Allow only demonstrably unrelated unstaged tracked or untracked paths with unambiguous ownership and identity.

1. Record current main tip and exact accepted-path set. Return BLOCKED when the source scope is unbounded, the set is empty, or the complete paths derived from the accepted commits differ.
2. Capture exact worktree and index path inventories by repository-relative identity, including staged, unstaged, untracked, unmerged, renamed, copied and type-changed paths. Reject any overlap with accepted paths. An unmerged, renamed, copied, type-changed, or untracked collision is ambiguous. Return BLOCKED for any pre-existing staged entry or ambiguity.
3. Capture each dirty path's bytes, binary-safe worktree diff, index entries and blob identities. Compare untracked bytes against recorded absence on main. Block if capture requires interpretation.
4. Apply only exact accepted paths or commits to the recorded tip. Map each source commit and path set through the strategy to the resulting integration commit. The owner must not stash, reset, discard, overwrite or normalize existing dirt.
5. Recapture the evidence and both complete inventories. Require byte-for-byte and index-for-index preservation. Classify the original paths as preserved unrelated dirt. Classify every additional staged, unstaged, untracked, unmerged, renamed, copied or type-changed path as integration residue and return BLOCKED.

## Deliberate Integration

For outstanding changes apply integrate-agent-work or hand off the same evidence to the accepted integration owner. Merge directly into main. On conflict, abort on main, merge current main into the existing feature, resolve and verify there, then retry against latest main. Repeat as needed without creating an integration branch or worktree.

## Integrated Verification And Main Observation

Cover changed behavior and credible regression risk with focused project-native checks. Expand only for observed failure or evidenced shared impact. Route contribution failures back to the existing feature branch for correction, verify, merge and rerun. An unresolved failure blocks delivery.

Run checks in the primary checkout on the resulting main tip. With preserved unrelated dirt, confirm the changed files cannot influence the focused checks and recheck their preservation after testing. If they prevent reliable verification, identify the specific interference and resume on main once it is resolved.

Observe the configured branch, full tip, changed paths and check results at that tip. The integration commit is an ancestor of the observed main tip. Prove source ancestry (e.g. git merge-base --is-ancestor) or map a squash/replay by source, strategy, integration commit, content-equivalence evidence and integration ancestry. Confirm required authorized remote main contains delivery. Require zero integration residue and identify any preserved unrelated dirt.

## Lifecycle Handoff

Return the prepared handoff to the caller with Work Item ID, provider and main-branch selectors, source and integration commits, observed branch and tip, mapping or ancestry, reviewed paths, source and integrated checks, scoped omissions, required remote observation, preservation or clean-state proof and READY disposition in the provider-required location.

When the selected provider exposes delivery acceptance, request active Awaiting acceptance with Delivery Acceptance schema version 1, pending state, delivery ID, source commit, main commit and delivered-at. When the selected provider does not expose delivery acceptance, request its existing terminal Completed update with provider-native evidence. Do not request a Delivery Acceptance binding or an unavailable human-disposition action. For provider none, record task-local terminal COMPLETED delivery before returning READY with complete evidence and no acceptance binding.

The owning orchestrator routes provider-backed Persistence separately and reconciles failures. The item remains undelivered until its provider records the update. Do not report a provider-backed item as completed before that succeeds. The handoff must not report human acceptance or archive movement. A later provider failure does not change Commit READY into BLOCKED or erase evidence.

After the applicable Persistence reconciliation, the owning Dev Orchestrator returns the complete delivery evidence and cleanup eligibility to the Dev Backlog Coordinator. Cleanup eligibility includes applicable released resource-coordination evidence, worktree cleanliness, and branch-to-delivery equivalence. The Dev Orchestrator must not archive its active Codex task, remove its current worktree, or delete its checked-out branch. Runtime cleanup remains external to the active work-item execution and does not imply Work-item acceptance.

## Result

Return READY with the verified handoff only after complete main observation. Include coordination evidence only when the loaded procedure requires it. In the none-selected case, omit claim-specific fields, placeholders, and not-applicable results.

For any unsafe or failed gate return BLOCKED with source commit, gate, recovery evidence and one next action.

An unmerged temporary branch can never return READY or cause lifecycle COMPLETED.
