---
name: resolve-backlog-blockage
description: Resolve a declared backlog blockage through one separate work-item task at a time while the Coordinator dispatches and monitors.
metadata:
  category: development-practice
---

# Resolve Backlog Blockage

Use this skill when the Coordinator's inventory reconciliation, the user, or Dev Backlog Watchdog declares a backlog blockage.

This procedure owns backlog diagnosis, recovery, and related lifecycle decisions. It does not change secondary-thread dispatch mode and remains usable when no secondary-thread dispatch mechanism is configured.

## Declaration And Crisis Epoch

The Coordinator evaluates these conditions after every relevant inventory reconciliation and every Blocked transition. The Watchdog declares a blockage when it observes any condition, and an equivalent user alert is sufficient when the triggering criterion and crisis set are observable:

1. Five or more active work items are Blocked.
2. At least one active work item exists and every active work item is Blocked.
3. Three or more Blocked items name the same preventing cause or unmet dependency.
4. The actionable backlog is nonempty and, for 60 minutes, no item completed or was abandoned and no Starting or Running item produced a delivery commit or passing focused verification.

The user may declare a blockage at any time.

User Action Required, Holding, Future Ideas, Awaiting acceptance, Completed, legacy Accepted,
Failed, Abandoned, and archived items do not count as active work for these conditions.

The declaration names the triggering condition, time, queue counts, initial Blocked items, Coordinator task, and crisis epoch. Record that marker in the existing provider evidence rather than creating a second registry or a separate blockage task. If the same active blockage is declared again without new evidence, retain the existing epoch and recovery state.

## Entry

Declared crisis recovery supersedes the Coordinator's ordinary no-takeover boundary for the active crisis set and epoch. The claim-free serial dispatch procedure applies to the single selected work-item task during that epoch, including eligible independent work selected while recovery items wait.

1. Stop parallel dispatch and enter regular SOLO mode, which permits exactly one separate work-item task at a time.
2. Stop or pause every other mutating execution at a safe preservation boundary. Preserve commits, diffs, candidates, worktrees, review, verification, and blocker evidence.
3. After preservation is verified, invoke the configured claim helper's reset operation exactly once for the new crisis epoch. The reset must leave the live registry empty and preserve claim-event audit history.
4. After that reset, do not perform any claim status, acquire, extend, deadline extension, heartbeat, release, wait, retry, report, maintenance, or additional reset operation while the crisis epoch remains active.

The crisis-epoch marker and the reset event are durable evidence preventing repeated reset. They are not a replacement ownership registry.

## Recovery

The Coordinator remains the dispatcher. It does not implement crisis items in the dispatcher task when a separate-task mechanism is available.

1. Select the next eligible recovery item and dispatch it to one separate canonical work-item task, without claims. Keep at most one work-item task active at a time.
2. Keep every other work-item task and mutation stopped while that task is active.
3. Have the work-item task read the current item and review current changes to understand what was done so far.
4. Confirm that the recorded blocker still exists.
5. Rewrite unclear objectives, terms, requirements, or blockers before implementation.
6. Remove requirements that do not contribute to the requested outcome.
7. Keep only a short note for superseded candidates or abandoned designs.
8. Implement the smallest complete correction.
9. Run focused tests for the changed behavior and its direct consumers.
10. When the item can finish, commit its changes and apply the selected provider's completion
    capability. A provider that exposes delivery acceptance leaves versioned Awaiting acceptance
    active pending human disposition. A provider without delivery acceptance keeps its terminal Completed
    behavior. GitHub and GitLab keep their provider-native closed behavior. Other non-capable
    providers keep their existing terminal Completed behavior. Provider none records task-local
    Completed only. Alternatively, finish and archive the item as Completed, Failed, Abandoned, or
    Superseded when the selected provider supports that outcome. Only a delivery-acceptance-capable
    provider stores Awaiting acceptance; do not describe terminal Completed as active.
    Finish this disposition before selecting the next item.
11. When the item cannot proceed, apply the blocked-item handoff below and select the next eligible item.

### Blocked-Item Handoff

Put a blocked selected item aside while preserving its existing identity, candidate, commits,
diffs, worktree, review, verification, and attempt history. Record Blocked through the selected
provider with the actual preventing cause, blocker owner, next action, and observable unblock
condition. Commit the lifecycle update and any completed source changes; retain unfinished
changes safely in their existing worktree.

Confirm that the item's execution has stopped mutating shared or repository state, then release
its execution slot. Slot release is a scheduling decision, not a claim-helper operation during
the claim-free crisis epoch. Keep the item open and resume its canonical execution when its
blocker clears. A blocked handoff does not consume a new implementation attempt or authorize
resetting retry limits.

Select the next eligible recovery item using the current dependency and overlap evidence.
Only work that depends on the blocker or conflicts with the preserved changes waits for that
item. Serial execution limits active workers; a preserved Blocked item occupies no execution
slot and need not finish or be archived before another eligible item starts.

If every remaining recovery item is blocked, record their concrete unblock conditions and
select independent Ready work from the same backlog, retaining one active task at a time and
the epoch's claim-free procedure. Keep that independent work outside the recovery set. Wait
only when no eligible work remains or dispatch is explicitly paused. Preserve the existing
epoch and candidates without repeatedly selecting an unchanged blocked item. An explicit
dispatch pause continues to mean that no new item starts; a blocked handoff does not change
that setting.

Preserve historical commits, candidates, reviews, and lifecycle records in their durable locations. Do not reconstruct, reread, or restate the complete history unless a specific current ambiguity cannot be resolved from the current item and current changes.

The work-item task sends only its final outcome or one specific Coordinator decision it cannot make. It does not send progress receipts, heartbeats, repeated evidence, or lifecycle history. The Coordinator observes runtime state and consults durable records only when needed.

Unrelated modified files do not stop blockage recovery. Stop only for an overlapping change to a file required by the current item. Adopt interrupted work when its ownership and purpose are clear; otherwise reconcile that exact overlap.

Do not add generalized provider, runtime, receipt, security, or coordination machinery unless the current item requires it.

Add an item to the blockage set when it becomes Blocked during recovery or when resolving it is necessary to finish an existing blockage item. Include recovery-policy items created specifically to make the current crisis runnable. Do not add unrelated Ready work.

Moving an item to Ready does not resolve it.

When the same blockage state and recovery result are observed again, return the existing result without repeating lifecycle mutation.

## Watchdog Behavior

During blockage recovery, the Watchdog reports only:

- a new Blocked item that must join the blockage set;
- an exit condition that is not yet satisfied; or
- confirmation that every exit condition is satisfied.

It does not send routine capacity, dispatch, inactivity, or repeated blocker alerts.

## Exit

End blockage recovery only when:

1. Every blockage item is Awaiting acceptance, Completed, legacy Accepted, Failed, Abandoned, or
   Superseded. Awaiting acceptance resolves the execution blockage without implying human
   acceptance or Work-item archive movement. Completed is terminal success.
2. No active item remains Blocked.
3. No blockage item is being changed.
4. Every blockage change is committed.
5. Every required combined regression has completed and each failure has a concrete disposition.

The Watchdog sends one blockage-ended notice with the resolved items and final main commit. The Coordinator rereads the backlog, confirms no mutator remains active, records that recovery is complete, and then enters regular MULTITASK mode. Normal resource-claim policy resumes only after that transition; do not reconstruct crisis-era claims.

The user may end blockage recovery. Report any unresolved blockage items before ending it.

## Result

Report the blockage trigger once. The work-item task then communicates only its final outcome or one specific Coordinator decision it cannot make.
