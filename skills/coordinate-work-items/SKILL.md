---
name: coordinate-work-items
description: Coordinate multiple provider-selected work items through one parent backlog coordinator and one root Dev Orchestrator execution per Starting or Running item. Use when a sustained queue needs provider-neutral scheduling, reviewed delivery, lifecycle closure, and recovery.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 3c736aa0-1fb2-4872-bb6a-99d69ca4a0c7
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

# Coordinate Work Items

## Authority And Roles

- The Work-item content is the Work-item authority and is stored according to the Persistence provider's specific format. Provider none has no durable item or storage format.
- Git records branches, commits, delivery, and cleanup eligibility; it is not a work-item provider. Runtime evidences execution. The optional resource-claim registry evidences claims, never review, verification or delivery.
- Dev Backlog Coordinator owns inventory, priority, scheduling, Stalled and Blocked decisions, stalled-delivery investigation and terminal cleanup coordination.
- One root Dev Orchestrator accepts Starting -> Running and owns that item through delivery or truthful terminal outcome. Both roles apply the effective Persistence-selected management skill directly within their authority.
- Optional Dev Backlog Steward handles provider-wide inventory, normalization, archival audits and independent recovery. Dev Backlog Watchdog observes and alerts only.

Do not create a separate parent ledger, baton registry, waiting-execution registry, or runtime database. Do not copy this procedure into project guidance or a Dev Orchestrator definition.

## Governed Definition Work-Item Authorization

An explicit user-authorized work item suffices for its exact named skill definition paths. Do not ask for a second approval.

Record auditable approval provenance (item identity, named scope, user direction) before mutation. The exact approved manifest and provenance are the mutation authority; do not require a separate executable approval checker.

A definition outside the work item's exact named scope is additional work requiring new explicit approval and provenance. Directories, wildcards, categories, mirrors, related definitions, failing tests and general write access never expand scope. Apply project authority to other governed categories.

## Active Execution And Capacity

This skill is the single normative authority for active eligibility and capacity. Persistence managers record mutations and caller evidence without inspecting runtime or counting active work.

Count no more than ten actively eligible work items. Count durable Starting reservations and eligible Running items. Before counting, reserving or replacing work, reconcile each Starting handoff and match each Running identity to current runtime evidence under Running Eligibility. Fill concurrent slots with dependency-satisfied Ready items. In SOLO mode, run exactly one separate work-item task and keep the dispatcher free of implementation work.

### Prerequisite-Aware Recovery Selection

Before any recovery selects Waiting, Blocked, or Ready, resolve every dependency and its ancestry under Ordered Series Dependency State. A directly or indirectly Blocked predecessor is a valid wait. Recovery belongs to the predecessor.

- Waiting when at least one required predecessor is valid and unfinished (including Blocked), no
  dependency path requires intervention, and no other preventing condition exists;
- Blocked when a dependency reference is missing, malformed, self-referential, or cyclic,
  dependency ancestry requires intervention, or another concrete cause requires help; or
- Ready only when every declared prerequisite is satisfied, every other
  readiness condition holds, and ordinary redispatch is safe.

Record the exact dependency IDs causing Waiting or Blocked. Preserve the same canonical execution, candidate, and accepted evidence. Waiting and Blocked do not enter Ready -> Starting or Starting -> Running.

This is caller-authorized lifecycle reconciliation, not a resolver side effect. The caller applies the provider-native conditional transaction and verifies readback. It moves dependency-only stored Ready or legacy Blocked to Waiting. Promote Waiting or legacy Blocked only under the Ready rule. Preserve assignments, history, unrelated content and protected states. Never reopen a terminal item or append duplicate history for an unchanged result.

### Adaptive Capacity And Finish-Lane Priority

Choose a limit of ten or fewer using:

- expected path and shared-resource independence
- available Coordinator, reviewer, verifier, and integration capacity
- the current execution and context budget
- finish-lane work that another launch would delay

Reduce capacity for likely contention over generated outputs, tests, integration, provider transactions, reviewers, or runtime resources.

Prioritize the oldest compatible accepted candidate awaiting integration, bounded correction awaiting its final gate, pending provider delivery update, or mechanically unblocked delivery. Allow independent private work; avoid launches that would take resources needed to finish preserved work. Awaiting acceptance and Completed consume no capacity.

### Starting Handoff And Recovery Contract

Starting is the durable handoff. The Coordinator records Ready -> Starting atomically through the selected manager, which resolves the ID, protects resources, publishes the update and releases protection. Only then request dispatch; never wait for or perform the worker's acceptance.

The root Dev Orchestrator independently applies the manager to record Starting -> Running with the canonical execution identity before implementation begins. The provider protects, persists and cleans up.

Retain this evidence in the Work-item content:

```markdown
## Starting Handoff Evidence

Starting Recorded At: [UTC timestamp]
Coordinator: [parent execution identity]
Normalized Objective: [bounded objective]
Launch Result: [Not attempted, Requested, Started, Failed, or Unknown]
Canonical Execution: [runtime execution identity or None]
```

Failed or missing launch, provider refusal, or execution ending before Running leaves Starting intact. The dispatcher reconciles failure, disappearance, or decision requests through runtime tools. Never restore Ready automatically or let the Watchdog mutate or relaunch.

Starting consumes active capacity until the selected Persistence manager records Running or the Coordinator records another truthful lifecycle state. A runtime launch response does not replace either provider transaction.

### Running Eligibility

Running is actively eligible only while current runtime state proves at least one condition:

- active root execution: the canonical root execution is currently working on the item
- live delegated work: a child execution is currently completing a bounded assignment
- bounded runtime wait: the canonical task remains active while awaiting a runtime operation required by the current phase

The selected Persistence manager records the canonical execution and current phase when Running begins or materially changes. It does not require routine progress refreshes, heartbeat timestamps, deadlines, or reconciliation timestamps.

Running must leave active capacity when runtime observation shows that ownership ended or execution cannot continue. Apply Prerequisite-Aware Recovery Selection for Waiting, Blocked or Ready. Use Stalled for stopped progress with unknown cause. Record User Action Required for genuine user action, Awaiting Review for accepted delivery reaching that provider state, or an evidenced terminal outcome. The manager must record that truthful non-active state before replacement scheduling releases the capacity slot.

## Resource Coordination

When resource-claim is loaded, use its Claim Events table and supporting rules. Do not define claim behavior in this skill.

Acquire the exact opaque Work Item ID only when an applicable Claim Event requires it. Use activity work for outcome work and activity update for provider mutation. Release the work-item claim with disposition done, blocked, or handoff at the activity boundary. A handoff release must complete before the next owner acquires the same ID. Path and resource claims remain independently applicable. The lifecycle state in the Work-item content remains authoritative.

Claim the smallest known exact path or resource manifest for mutation or integration. Justify broader scope with evidence and narrow or release it at the first safe boundary.

Before User Action Required, apply resource-claim if loaded and confirm a separate user decision. Structured claim outcomes and technical claim cleanup or recovery remain agent-owned.

## Work-Item Execution Record

Use supported provider ownership, open-issues, and evidence fields as facts arise. For none use only the root execution result:

- Root Dev Orchestrator, canonical execution, branch, worktree and phase; Starting handoff and Running identity while applicable.
- Accepted commit, delivery/provider-wait start time, claims, notifications, blockers, open issues and next-action owners.
- Review, verification, Commit, claim release, provider closure and cleanup evidence as available.
- Stalled: last productive evidence, estimate and hard stop when present, progress gap, canonical execution, current owner, diagnostic owner and next investigation.
- Blocked: exact cause, blocker owner, unblock condition, next-action owner, dependencies, preserved candidate, review and verification, runtime, Git, live claims, disposition and correction-attempt history.

Preserve canonical execution and provider identity through correction, delivery, and closeout. Runtime mappings may add identity fields. Use the selected manager for material lifecycle changes.

## Ordered Series Dependency State

Dependent Work Items belong under one series folder. Its index.md defines required predecessor sets or ordered lanes. A lane requires preceding members in that child's lane. An explicit set lists its members in causal-priority order; this breaks reporting ties only and does not serialize otherwise independent predecessors. Only the predecessors named for that child gate it. An earlier Markdown link, list entry, or child outside that lane is not a predecessor. Never use ordinary Markdown order or global list order for dependency or causal priority.

Reject a new active cross-folder Work Item dependency edge; require same-series migration before dispatch. Read-only inventory resolves existing stable IDs across configured active queues, epics, status folders, and terminal archives. Awaiting acceptance or Completed qualifies, as does an already-named legacy Accepted or preserved historical Completed predecessor with stable Work Item identity and canonical index link. Resolution never authorizes a new cross-folder edge. External prerequisites are conditions, not Work Item dependency edges; apply only to affected items.

Stored Status remains the canonical lifecycle. Durable verified-delivery evidence satisfies an ordinary dependency. An explicit human-acceptance prerequisite requires a recorded acceptance decision for that predecessor. The stronger requirement governs duplicate edges, including implicit series order. Durable verified-delivery evidence exists for active Awaiting acceptance and
terminal Completed. It also exists for legacy archived Accepted, preserved
historical Completed, and same-item Ready reopened by Request changes after verified delivery.
Resolve the complete dependency graph before scheduling, without mutating Work-item
content and without depending on file-discovery or declaration order:

1. Follow each required predecessor transitively until durable verified-delivery evidence
   terminates that path. Do not traverse historical dependency declarations beyond a delivered item or let invalid
   historical edges reopen it.
2. For a child stored Ready or Waiting, derive effective Blocked when any dependency path
   reaches Stalled, Holding, User Action Required, Failed, Abandoned, or Superseded.
   Report the actual intervention-required ancestor's opaque Work Item ID, stored state,
   authoritative source, and the ordered dependency path from the affected child. Do not name
   an intermediate healthy child as the cause.
3. Otherwise, for a child stored Ready or Waiting, derive effective Waiting when at least one
   dependency is an unfinished Ready, Starting, Running, Waiting, Awaiting Review, or Blocked
   item. Preserve the path to the blocked predecessor when reporting a dependency wait. Waiting is a first-class active lifecycle and is ineligible for dispatch.
4. When every declared prerequisite is satisfied, preserve stored Ready as effective Ready. Preserve
   stored Waiting as Waiting until the Persistence authority explicitly promotes it to Ready
   in its selected canonical location. Dependency completion never performs that promotion.
5. Preserve the stored lifecycle of Awaiting acceptance, Completed, legacy Accepted, and every state other than Ready or Waiting.
   Continue dependency traversal through protected unfinished nodes only to give their Ready or
   Waiting descendants the actual causal ancestor and complete ordered path.

Resolution is read-only. Only an authorized caller may persist Prerequisite-Aware Recovery Selection through its conditional transaction.

Count each stored Blocked Work Item exactly once when supplying blockage-declaration inputs.
Derived downstream effects never increment stored Blocked counts or shared-cause totals. For
every derived effect, report the affected child Work Item ID, stored Status, effective state,
actual causal Work Item ID, causal stored state, authoritative source, and ordered dependency
path. Count only eligible effective Ready items for Ready selection. Exclude Waiting from both
Ready and Blocked counts and do not add a waiting-count operation. Apply declaration thresholds only through
resolve-backlog-blockage.

Report these contradictions to the Coordinator without downstream writes:

- a missing, malformed, self-referential, or cyclic dependency declaration;
- an effective state differs from this algorithm;
- effective Blocked lacks a causal Work Item ID;
- the causal Work Item ID does not identify the actual intervention-required ancestor or the
  reported dependency path does not connect the affected child to that ancestor;
- a causal Work Item ID appears on a non-derived result; or
- a provider copied derived Waiting or Blocked into stored lifecycle without caller-authorized
  lifecycle reconciliation, or contrary to Prerequisite-Aware Recovery Selection.

Missing references, malformed declarations, cycles, and self-references produce item-scoped
effective Blocked diagnostics for affected Ready or Waiting items; unrelated valid items remain
observable and schedulable. Duplicate IDs, invalid provider or lifecycle metadata, unsafe
paths, and unreadable records make the provider observation fail without partial counts or
inventory values.

The resolver must not rewrite the downstream child's record. Recalculate effective state when a predecessor changes. Dispatch requires that every declared prerequisite is satisfied and the child's own effective lifecycle is Ready under Queue Target And Scheduling. Waiting never consumes active capacity and never participates in retry accounting.

## Queue Target And Scheduling

Obtain queue inventory, lifecycle counts, provider identities, and dispatchable state only by applying the effective Persistence-selected management skill.

- Provider file uses ordinary repository backlog identities through its selected file-provider manager. Do not scan or count Future Ideas unless the parent explicitly requests ideation or promotion.
- Provider github uses GitHub issue identities and Work-item lifecycle evidence. Do not create file backlog records.
- Provider gitlab uses GitLab issue identities and Work-item lifecycle evidence. Do not translate them into GitHub or file records.
- Provider azure-devops or jira applies the selected placeholder management skill, preserves its BLOCKED zero-mutation result, and does not fall back.
- Provider none has no durable inventory, count, creation, transition, or closure. Coordinate only the explicit execution and retain task-local evidence.
- Provider UNSET or an unavailable selected skill stops before durable inventory or mutation and requests the missing project selection or capability.

An unmet hard prerequisite makes the item dispatch-ineligible. Store external Blocked only on an affected item with no safe bounded phase. For Work Item dependencies use Ordered Series Dependency State for read-only derivation and authorized Prerequisite-Aware Recovery Selection for stored changes. A coordination-only overlap note does not block a safe private-worktree start.

A predicted overlap with a Blocked or Unowned item stays eligible absent a live claim on the exact conflict. Check for duplicate ownership or implementation before scheduling; keep one canonical effort. Coordinate actual path/resource conflict at edit, shared use or integration. Defer only that event and continue independent isolated work.

For a provider that supports inventory and lifecycle transitions:

1. Reconcile Starting and Running against current evidence before counting or replacing work. Record required non-active transitions.
2. Select effective Ready within the evidence-based limit and finish-lane priority.
3. Apply Starting Handoff And Recovery Contract. Include scheduling evidence. Request at most one root Dev Orchestrator execution, reusing a preserved canonical owner.
4. Launch only for a bounded delivery phase that can start now. Never launch merely to wait for approval, a dependency, a reviewer, a shared resource, or a delivery window.
5. Reassess finish-lane work and the effective limit whenever an active slot opens.

Future Ideas are not work-item states; promote deliberately into complete typed items. Provider none has no synthetic queue or capacity target.

## Dispatch And Execution Boundary

Ready means eligible to be picked up. Investigation, implementation, candidate reconciliation,
preview preparation, review, and verification are remaining execution work, not separate Ready
states or prerequisites for Ready.

Before dispatch the harness or Coordinator checks recorded lifecycle, dependencies, capacity, authorization and canonical ownership. Leave candidate correctness, deployed comparison, previews, review and verification to the execution. Pending later delivery approval permits an otherwise authorized start.

At startup or resumption, the assigned execution first ascertains remaining work from current item content, workspace, candidate and evidence. Preserve valid results and startup transitions. Perform checks within scope; report a blocker only when an observed condition prevents safe progress; unfinished checks
alone are not that condition. Request delivery approval when the candidate is reviewable.

## New Work-Item Discovery

Discover new items in current provider inventory. Creation neither sends routine messages nor reserves or starts work. Apply normal scheduling checks.

## Effective Commit Delivery And Persistence Closure

Dev Orchestrator owns temporal delivery order. The selected Commit and Persistence skills own their respective procedures.

For main, merge the accepted feature directly into the configured main branch and test in the primary checkout. On conflict merge main into the existing feature and retry. Do not create integration branches or worktrees. Do not import cumulative branch ancestry merely to preserve provenance. Assess the original feature branch and worktree for cleanup only after durable verified delivery, successful provider update and proof no unique work remains.

1. Dev Coder returns a clean verified candidate commit without terminal Commit delivery or provider mutation. Obtain fresh independent source review and verification for each candidate; send correctable findings to its coder and repeat both gates on the replacement.
2. Dev Merge Coordinator combines multiple accepted candidates when necessary. Obtain fresh post-combination review and complete verification. Use a single accepted candidate directly.
3. Apply or resume the effective Commit-selected skill only after candidate review and source verification accept the direct or combined commit.
4. Preserve AWAITING_REVIEW with the same delivery identity through pending review, checks, dependency order, correction, merge or final observation. For a selected provider, at first such handoff the Orchestrator records nonterminal AWAITING_REVIEW once through the selected manager with delivery identity, publication reference, accepted commit, completed checks and pending gates. Reconcile repeat observations. Never request terminal or acceptance-pending delivery from this handoff.
5. Resume the same Commit skill to READY or BLOCKED. Only after the effective Commit-selected skill returns READY does the Orchestrator apply the effective Persistence-selected management skill exactly once for the distinct delivery update. Reconcile earlier success; never repeat the transaction.
6. A provider that exposes delivery acceptance records active Awaiting acceptance. Others record terminal Completed. Both remain capacity-free and satisfy ordinary delivery prerequisites. File requires a versioned acceptance binding. GitHub and GitLab record terminal Completed with their existing provider-native evidence. Placeholders preserve BLOCKED. Provider none records terminal evidence only in the task result as Completed without provider mutation. Commit never accepts or archives the Work item.
7. Follow Task Communication. Keep provenance and gate evidence in durable records. Parent confirms safe cleanup, refreshes inventory and schedules eligible replacements.

Keep claim release, Commit delivery, and Persistence closure as distinct operations. Closure records delivery; human acceptance, archive movement and runtime cleanup are separate. On ambiguous or failed provider update, preserve the Commit handoff and reconcile that transaction before resuming.

### Candidate Recovery

Keep recovery evidence in Git, review, verification and Work-item records. After mechanical or shared-resource unblock, reconcile once against current integration state. Rerun only integration-sensitive checks and review where combined bytes changed meaning.

### Review And Verification Availability

Give one reviewer and one verifier finite deadlines. Preserve partial evidence and replace an unavailable or nonresponding agent once. On a second failure the Coordinator chooses an evidence-backed recovery. Availability failure is not a source finding.

## Verification

Map each acceptance criterion to the cheapest proving test under project policy. Select by changed behavior and actual dependencies. Prefer real disposable repositories, fixtures or focused assertions to simulators. Batch delivery alone never warrants broad tests.

### Combined Regression Sets

Run focused tests, review, and verification for each item. Merge each accepted item independently. Do not delay an accepted merge for a later system-wide regression.

For a Coordinator-selected regression set, record the explicitly related items. After every selected item is present on main, run the system-wide regression once against that commit. Record that commit with the result.

If the combined regression finds a distinct defect, record it against the tested main commit and route it normally. Do not automatically invalidate focused evidence for unrelated work items.

## Long-Running Execution Control

Before starting a command or phase expected to take more than five minutes, Dev Orchestrator records locally:

- the exact active unit and later units not started
- expected duration or best evidence-based estimate
- a hard stop condition and retained evidence path
- the distinct acceptance criterion that requires the expensive operation

This is local operational control, not a progress message, provider transaction, or approval gate. The dispatcher observes runtime state through runtime tools.

After an expensive failure, classify the failure before repeating anything. Reuse retained output, add the smallest offline replay or deterministic regression, and make it pass before another equivalent expensive run. Stop a unit when it reaches its hard stop, repeats the same failure, or stops producing useful evidence. Preserve its work and follow resource-claim for any triggered claim. Two unproductive attempts require parent investigation and a revised plan.

## Blocker Classification

Classify a preventing condition before selecting lifecycle or recovery:

- requested-outcome blocker: use Blocked with the concrete external or Coordinator-owned action, owner, and observable trigger
- genuine user decision: use User Action Required with one exact question
- mechanical or infrastructure recovery: keep claim cleanup, provider reconciliation, dirty checkout, configured-root routing, generator baseline, or runtime repair agent-owned
- review availability failure: preserve candidate evidence and apply the bounded replacement rule
- unrelated baseline failure: retain evidence without expanding current scope

## Stalled Investigation And Blocker Handoff

Use nonterminal Stalled for an evidenced progress gap, crossed estimate, hard stop or anomaly whose cause is unknown. Quiet or slow work alone is insufficient.

Immediately reconcile failed, stopped, or missing execution. Starting remains reserved pending recovery; Running needs active evidence. Watchdog reports suspicions; Coordinator decides and applies the manager.

The Coordinator chooses exactly one evidence-backed disposition:

1. Restore Running only with the same safely resumed owner, active runtime evidence, consistent applicable durable records and available capacity.
2. When ownership ended or dependencies prevent safe resumption, apply Prerequisite-Aware Recovery Selection.
3. With retained ownership and a known non-dependency cause, select Blocked and record the Coordinator's next action.
4. For concrete user action, record User Action Required and one exact question.
5. Record a matching evidenced terminal outcome.

A retained Stalled owner must not resume repository or provider mutation until the Coordinator records Stalled -> Running.

On a concrete blocker the Orchestrator stops unsafe work, preserves evidence, resolves resources and sends one decision request: Work Item ID, blocker, owner, observable unblock condition, requested Coordinator action, and safe resumption status.

## Blocked Reconciliation And Disposition

Reconcile changed unblock conditions, missing dispositions and specific decisions using only necessary evidence. Watchdog alerts; Coordinator decides.

### Mandatory Ordinary Blocked Recovery

Outside a declared crisis, the Coordinator owns recovery for every Blocked item. Apply Dispatch And Execution Boundary. For ordinary unfinished execution work apply Prerequisite-Aware Recovery Selection without waiting for investigation or verification. Assign that work to the execution only when the rule selects Ready and scheduling checks permit pickup. For an observed preventing condition:

1. Read current provider, canonical execution, candidate, worktree, review, verification, dependencies, acceptance criteria, Git and resource evidence.
2. Confirm or reproduce the cause. Correct stale, contradictory, over-scoped or incomplete Work-item content before implementation.
3. Perform bounded technical investigation and mechanical recovery. Correct files within original authority as needed for runnable work; never widen outcome or governed-definition scope.
4. Reuse valid candidate bytes and accepted gates if assumptions hold. Record recovery in the provider only.
5. Use User Action Required only after diagnosis isolates a user-owned decision, permission, action, risk or fact. Record one exact question and synchronize the Waiting for User title.
6. On correction or reclassification apply Prerequisite-Aware Recovery Selection. If the rule selects Ready, preserve identity and record Blocked -> Ready, then Ready -> Starting separately. If the rule selects Waiting or Blocked, record it without startup. Never skip from Blocked to Running.
7. Only after Ready -> Starting may the preserved root independently accept Starting -> Running when capable. Otherwise record a truthful Waiting or Blocked handoff with exact cause, owner, evidence and observable trigger.
8. The Coordinator remains responsible until the item has accepted Running, returned a new truthful Waiting or Blocked handoff, entered User Action Required, or reached a justified terminal outcome.

Reject lifecycle churn, replacement tasks, vague blockers and retries without a finding-linked plan. For a declared crisis apply resolve-backlog-blockage.

Alert for satisfied triggers, agent-owned recovery, exhausted corrections without disposition, malformed or inconsistent evidence, or wrong ownership. After exhausted corrections record one outcome:

1. A concrete recovery action, owner, evidence, and links to unresolved findings.
2. One fresh bounded retry plan linked to every unresolved finding.
3. A genuine user-owned decision with an exact question, options, tradeoffs, and unattended boundary.
4. Continuing Blocked with a concrete dependency, owner, and observable reconciliation trigger.

Retain identity, candidate, reviews, verification, Git, claims and attempt history.

## Parent Review

Dev Backlog Coordinator obtains fresh inventory and reviews the queue when:

- an item enters or leaves Starting, Running, Stalled, or Blocked
- an execution stops, fails, times out, or reports a blocker
- a review, verification, Commit, or Persistence result arrives
- a user answers a recorded question
- a claim owner sends a release or recovery notification
- the Watchdog reports an actionable condition

Reconcile capacity, eligible Ready, Stalled, Blocked, dependencies, accepted commits awaiting delivery, Awaiting acceptance deliveries, execution identities and applicable claims in existing records.

## Dedicated Read-Only Watchdog

For requested sustained supervision the parent may assign one dedicated Dev Backlog Watchdog outside the provider queue and active capacity. It never performs scheduling or recovery or replaces durable records or the Coordinator.

Observe runtime first. Consult durable records for a specific anomaly or decision, using only task-local evidence for none. Check:

- Overdue Starting, Running without live execution, estimates, hard stops, latest productive evidence, suspected stalls and Stalled exit conditions.
- Every Blocked cause, trigger, ownership, dependencies, candidate, review, verification, runtime, Git, claims, attempts and disposition.
- Accepted work stranded before Commit, or READY awaiting provider closeout.
- Every terminal task in the observed Coordinator campaign: disposition, live/released claims, worktree, delivery/cleanup and source branches, notifications and runtime archival.
- Stale, unsafe or oversized claims if resource-claim is loaded.

Every cycle obtains the current Blocked inventory. Reconcile each Blocked item far enough to classify it as acknowledged active recovery, an unchanged concrete user or external wait, or unattended agent-actionable recovery. Runtime-first observation limits unnecessary durable reads; it does not permit skipping the Blocked inventory or carrying a prior classification forward without current provider and runtime evidence.

Alert on unowned agent recovery, missing or invalid owner or trigger, satisfied dependency/unblock, exhausted corrections without disposition or preservation contradicted by Git/runtime. Suppress repeats only during actively owned acknowledged recovery or an unchanged unsatisfied user/external trigger.

When a runtime mapping defines task titles, compare every observed canonical task title with the current Work-item lifecycle and material Running phase, and compare each observed bounded verifier title with its current runtime outcome. Title drift requires a Coordinator decision even though it never changes lifecycle authority, active capacity, or delivery evidence.

Reconcile a terminal task only when runtime observation indicates incomplete cleanup or another specific decision. Consult its durable provider, Git, claim, and archival records as needed; do not construct a repeated cycle history.

Preserve a source branch only with current non-ancestry or non-equivalence evidence. After acknowledgement alert again only on changed evidence or action. A preserved source branch never suppresses an independently authorized alert to remove its clean terminal worktree.

An archival pause suppresses only archival of named executions validated by the runtime mapping. Continue provider closeout, claims, worktree and branch cleanup, notifications and other terminal actions.

The Watchdog must not change repository files, Work-item content, lifecycle state, claims, runtime state, branches, worktrees or shared resources. Prohibit scheduling, integration, cleanup and expensive or live verification.

Notify the Coordinator only when a specific decision is required. Send ID, reason and smallest recommended action; keep evidence in its records. When no decision is required, send nothing. If unavailable, the parent reviews directly without a new ledger.

## User Decisions And Terminal State

A user answer resolves a decision gate once; it does not prove delivery. Record the exact
answer and provenance through the selected Persistence manager. Route approved work through
prerequisite-aware lifecycle selection: select Waiting when valid prerequisites remain
unfinished, preserve or select Blocked when dependency ancestry requires intervention, and
publish Ready only after every declared prerequisite is satisfied and all other
readiness conditions hold. Route deferred work to Holding and declined work to the applicable
terminal disposition. Provider none retains the answer in task-local evidence.

For approved work with an existing canonical execution:

1. Preserve identity and evidence. Send one resumption request to the Coordinator.
2. Apply the preceding prerequisite decision for the same execution. For approved eligible work the Coordinator records User Action Required -> Ready; when scheduling permits, it records Ready -> Starting only when Ready was selected.
3. Only after Ready -> Starting does the same root independently record Starting -> Running before resuming mutation. Waiting and Blocked retain identity and evidence without startup.
4. Parent acknowledges reconciliation in the existing context. The user does not repeat the answer elsewhere.

Preserve out-of-sequence work as evidence. Reconcile provider state, claims, commits, review, verification, and delivery. Resume only after Running is durable and ordinary gates still pass.

Awaiting acceptance is verified delivery pending human disposition. It requires Commit READY,
required independent review, focused verification, and durable delivery evidence through the
effective Persistence-selected management skill. Completed is terminal success, either from an
explicit acceptance or from a provider without delivery acceptance. Provider none records
equivalent Completed evidence in the execution result. Both states are capacity-free and satisfy ordinary delivery prerequisites. Verified delivery remains sufficient for those prerequisites after Request
changes returns the source item to Ready for a provider that supports that action.

Explicit human acceptance moves a capable provider from Awaiting acceptance to terminal Completed.
Accepted remains readable legacy compatibility history and is not a new transition target.
Historical archived Completed remains historical and never gains an inferred decision. Runtime
cleanup may proceed after Awaiting acceptance delivery is durable; runtime execution cleanup never
implies Work-item acceptance or archive movement.

## Task Communication

Workers communicate only a final outcome or one specific Coordinator decision they cannot make themselves. Routine progress, heartbeat, title-only, repeated evidence, and lifecycle-history messages are prohibited. Messages do not duplicate commit hashes, claim events, test history, deadlines, branches, worktrees, or other durable evidence. The dispatcher observes runtime status through runtime tools and consults provider, Git, review, verification, and claim records only when needed.
