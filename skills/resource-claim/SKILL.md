---
name: resource-claim
description: Use when an event in this skill requires temporary protection for a shared file or resource.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: be32b4bc-43bb-437f-8941-40671f28c7bd
Created-UTC: historical-unknown
Creating-Agent: historical-unknown
Runtime: historical-unknown
Dispatched-Model: historical-unknown
Reasoning-Effort: historical-unknown
Task-ID: historical-unknown
Artifact-ID-Evidence: migration-assigned
Created-UTC-Evidence: historical-unknown
Creating-Agent-Evidence: historical-unknown
Runtime-Evidence: historical-unknown
Dispatched-Model-Evidence: historical-unknown
Reasoning-Effort-Evidence: historical-unknown
Task-ID-Evidence: historical-unknown
-->

# Resource Claim

Claims prevent two agents from changing the same shared file or resource at the same time. A claim and its release do not prove that work is complete.

The claim system tracks declared ownership and scope overlap only. Acquisition, extension,
status, and release do not inspect or gate on staged, unstaged, untracked, renamed, or deleted
files. Git owns dirty-worktree protection, overwrite refusal, merge conflicts, and commit
contents.

The primary worktree owns the backlog and main branch. Linked worktrees are private.

## Project Configuration Gate

### Declared Backlog-Crisis Exception

During a resolve-backlog-blockage crisis epoch use regular SOLO mode. After the single entry reset, resource coordination is NOT_APPLICABLE. Do not load or invoke the helper, even for status, reporting, or journal maintenance. The Coordinator dispatches one separate task at a time, including eligible independent work while recovery items wait. That task may mutate its selected item without a claim. Resume usual claim policy only after every crisis-set item is terminal and crisis exit and restored MULTITASK mode are recorded. Never reconstruct crisis-era claims.

Before loading a helper or accessing a registry, check the root PROJECT.yaml:

| Configuration | Action |
|---|---|
| Absent | Resource coordination is NOT_APPLICABLE. Use effective SOLO mode. This establishes no Persistence or Commit default. |
| Invalid | Stop with the validation failure. |
| Valid, selects none | NOT_APPLICABLE. |
| Valid, explicitly selects resource-claim | Apply configured claim events, helper behavior, deadlines and stored state. |

Only the last row permits loading the helper or reading, creating or changing claim state. Explicitly selected Persistence and Commit providers remain independent.

## Coordinate Shared Resource

Use the configured resource-claim-helper-* Provider Skill for the common resource-claim-helper contract. The table below owns event policy.

## Claim Events

Acquire a claim only for an event in this table. Acquire it immediately before starting that event. Release it at the boundary shown in the same row.

| No. | Event | Claim | Release |
|---:|---|---|---|
| 1 | Edit or move an existing backlog item in the primary worktree | Each current backlog path and each destination path. | After the backlog mutation event ends or ownership is handed off. |
| 2 | Perform any non-backlog work in the primary worktree | project-files: every path in the primary worktree except backlog. | After the primary-worktree event ends or ownership is handed off. |
| 3 | Use a shared browser session or its shared server | browser-test:&lt;id&gt;. | After the claimed session or server stops or is handed off. |
| 4 | Use a shared database | database:&lt;id&gt;. | After database work finishes and the claimed database is restored, stopped, or handed off. |
| 5 | Start or use a shared network listener | port:&lt;number&gt;. | After the claimed listener stops or is handed off. |
| 6 | Call a shared live model or run a suite against it | live-model:&lt;provider&gt;:&lt;suite&gt;. | After the claimed call or suite ends and its evidence is saved. |
| 7 | Change a shared installed runtime | shared-install:&lt;target&gt;. | After the claimed installation is verified and stable. |
| 8 | Change a shared deployment | deployment:&lt;environment&gt;. | After the claimed deployment or rollback reaches a verified final state. |
| 9 | Perform outcome work or mutate Work-item content through its selected Persistence provider | The exact opaque Work Item ID with activity work or update. | At the activity boundary, with disposition done, blocked, or handoff. |

## Shared Claim Records

Resolve .agent-ops/resource-claim under the primary worktree for every checkout. Keep registry agent-claims.json and adjacent history directory agent-claim-events. Migrate only an empty rejected .codex/agent-claim registry, preserving history; stop without mutation on live or contradictory legacy state.

Apply the exclusive OS lock directly to agent-claims.json. Read and update that inode under lock without replacement or a separate lock file.

Store UTC-dated events in hot/YYYY-MM-DD.jsonl, compressed archives in archive/YYYY/MM/YYYY-MM-DD.jsonl.gz, and summaries in journal/YYYY/MM/YYYY-MM-DD.json beneath agent-claim-events. Retain claim IDs, scopes, outcomes, conflicts and related commit IDs. Exclude prompts, reasoning, responses, arbitrary tool output, task descriptions, personal or sensitive company information.

## Claim Scope

Claim scope is the file, set of files, or shared resource that a claim protects. Every claim request must specify a scope.

- Work item: one canonical, non-empty, single-line opaque Work Item ID (maximum 200 characters) and activity exactly work or update. Compare the entire ID for equality without parsing provider, path, repository, issue or lifecycle data. The same ID conflicts regardless of activity; distinct IDs coexist. Acquire separate applicable path/resource claims.
- Project-files: give a short reason the work requires the primary worktree.
- Backlog path: request it from the primary worktree. A private-worktree request returns SHARED_CHECKOUT_REQUIRED without acquisition.

## Acquire Claim

Supply the event's scope, identity, reason, duration and deadline fields as applicable. Read the structured outcome. Acquisition alone proves neither start nor completion.

## Claim Conflicts

An overlapping request returns CLAIM_SCOPE_CONFLICT_WAIT_REQUIRED. Save the conflict and leave the live owner's file or resource untouched. Ask its owner for a release or recovery notification. Retry only on notification, without polling, scheduling retries or claiming to record the wait. Treat every live claim as valid. A configured watchdog decides whether a live claim is stale.

## Extend Claim

Before adding a net-new file or resource, request only the added scope and required resource fields on the active claim. Never replace an owner or bypass a conflict by extension.

## Timed Resource Claims

Supply expected duration ≤ requested hard-stop duration ≤ configured maximum. PROJECT.yaml limits active work by class. After the maximum, use cleanup grace only for shutdown, evidence preservation and release.

| Resource | Class |
|---|---|
| browser-test | browser-server |
| database, port | database-port |
| live-model | live-model-evaluation |
| shared-install, deployment | main-integration |

## Extend Claim Deadline

Supply concrete evidence for the additional time. Measure from acquisition and stay within the configured maximum. Scope is unchanged.

## Heartbeat Claim

During long resource use, heartbeat to signal activity. A heartbeat does not extend a deadline. Scope and overdue status remain unchanged.

## Read Claim Status

Status reports live ownership and overdue resources without mutation. A configured watchdog investigates overdue claims with stopped owners. After an uncertain mutation, never repeat it: read status through the same helper, reconcile and continue. If status is unavailable, ask Project Configurator to restore that helper.

## Release Claim

Work-item disposition is exactly done, blocked or handoff. Only blocked permits one optional canonical, non-empty, single-line opaque blocker reference (maximum 200 characters). Reject invalid combinations without registry mutation. Other claims remain disposition-free. For strict handoff release with handoff, then let the successor acquire the same ID. Never substitute a path/resource claim or acquire while the prior claim is live.

## Release Cleanup

Release is claim cleanup only. Under the registry lock validate required work-item evidence, remove only the named live claim, persist through the locked file and append a RELEASED journal event.

Release does not inspect or gate on worktree cleanliness, branches, baseline/current HEAD, ancestry, commits, contents, delivery state, no-change evidence or out-of-domain changes. Keep completion, delivery, Work-item lifecycle, and claim cleanup as separate operations. Agents own structured outcomes, technical cleanup and recovery. Escalate to User Action Required only for a separate genuine user-owned decision.
