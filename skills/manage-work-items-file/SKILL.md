---
name: manage-work-items-file
description: Manage authoritative repository-backed work items through inventory, dispatch, lifecycle, recovery, completion, failure, and archival. Use when the effective provider is file or the user explicitly requests management of file-backed items.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 639b4b55-8ebe-4261-a949-70e9f680d49b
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

# Manage File Work Items

The Work-item content is the Work-item authority and is stored according to the Persistence provider's specific format.

## Purpose

Use active folders for current work through verified Awaiting acceptance. Archive terminal outcomes. Recovery data, logs, and results support work items.

This skill records only caller-authorized file-provider mutations and their evidence. It
does not determine active-execution eligibility, calculate capacity, inspect runtime or
conversation state, or synchronize conversation titles. The calling coordination contract
supplies those decisions and any runtime evidence; this skill validates and persists only
the requested atomic provider transition.

## Provider Selection

- Apply this skill only when the effective provider is file or applicable project guidance permits an explicit request to select file for the named items.
- When durable provider management is required and the provider is UNSET, ask the user before mutation.
- When the effective provider is none or another provider, return the provider mismatch without changing backlog or falling back to file storage.
- Do not create, update, close, reopen, label, or mirror GitHub, GitLab, Azure DevOps, or Jira records.

## File Authority

Read workflow_selection.canonical_primary_branch from validated PROJECT.yaml. Require main
or master. Never infer the configured value from Git. Main is the published backlog, while
the assigned agent edits the same item's content and status in its current delivery worktree.
Normally one agent works on an item at a time. Preserve its opaque Work Item ID across moves.

Record findings, progress and status locally. When the work is complete, commit and merge those item updates with the rest of the work. Do not introduce a routine cherry-pick workflow for updates. Use create-work-item-file for newly discovered unrelated defects.

Main-side lifecycle mutations require the primary checkout on the configured branch; local updates require the correct assigned worktree and attached delivery branch. Do not reject an assigned agent's local update merely because it is in a linked worktree. Preserve unrelated changes and distinguish unpublished local status from main. Apply configured resource coordination only at its events. A private worktree edit needs no primary-only backlog path claim and does not transfer item ownership.

## Folder Model

In a status-folder layout, the folder determines lifecycle. Move items to the selected canonical folder on transition, including Waiting -> Ready or Waiting -> Blocked. Use backlog/ready for ready work. Never derive destinations from optional inventory roots or invent siblings. Report disagreement with a retained Status mirror.

Preserve an existing documented project mapping instead of migrating its backlog implicitly.
Legacy projects may use these folders:

- backlog/defect-backlog for active defects.
- backlog/feature-backlog for active features.
- backlog/analysis-backlog for active analyses.
- backlog/investigation-backlog for active investigations.
- backlog/user-action-required for visible work whose next safe step requires a user answer.
- backlog/holding for visible work that should not be dispatched.
- backlog/completed-backlog grouped by type for explicitly accepted Completed work, legacy
  Accepted work, and preserved historical Completed records.
- backlog/failed-backlog grouped by type for failed, incomplete, abandoned, or blocked terminal work.

Keep dependency-only Waiting, unknown-cause Stalled, known-cause Blocked, dispatchable work, and versioned Awaiting acceptance in active typed folders. Holding contains intentionally deferred recognized work. Holding and User Action Required have separate non-dispatchable queues. Preserve legacy Accepted and historical Completed archive records without inferring acceptance.

## Future Ideas Exclusion

Future Ideas are not work items or lifecycle states. Do not scan, validate, count, report,
dispatch, own, transition, reconcile, or archive backlog/future-ideas through ordinary lifecycle
management. Route only an explicit Future Ideas, ideation, or promotion request to
manage-future-ideas. Do not load that skill as an unconditional lifecycle dependency.

## Series Folders

Series membership follows stable index references and Work Item IDs across status moves; resolve current child paths. Physical same-folder and typed-folder requirements below apply only to legacy typed layouts. A series subfolder's index.md coordinates the goal unless explicitly runnable. Keep the index and child links current, use child IDs for dependencies and execution, and archive each runnable child by outcome.

- Derive the series as active while any required child remains Ready, Starting, Running,
  Waiting, Awaiting Review, or Awaiting acceptance; stalled when every required nonterminal child is Stalled; blocked when
  every remaining required child is Blocked; failed when a required terminal failure prevents
  the goal; and accepted only when all required children have terminal successful outcomes or
  an intentionally abandoned child does not prevent the series goal. For a mixed set of nonterminal Stalled, Blocked, User
  Action Required, Waiting, or Holding children, report the exact child-state inventory instead of
  collapsing it to one series state.

### Stored And Effective Child State

Derive stored lifecycle from the status folder; in a legacy typed layout, use its Status field. To derive a dependent child's current scheduling and
reporting view, apply Ordered Series Dependency State from coordinate-work-items. This file
provider resolves the index-defined required predecessor IDs and supplies their current stored
lifecycle and canonical locations. It does not redefine the resolver.

Durable verified-delivery evidence satisfies an ordinary dependency. This includes active Awaiting
acceptance, terminal Completed, legacy Accepted, preserved historical Completed, and a same-item Ready record reopened by
Request changes while its prior delivery evidence remains valid. For Human acceptance: predecessor-id, require the validated accept_delivery decision instead. Healthy unfinished Ready,
Starting, Running, Waiting, or Awaiting Review predecessors without that evidence produce effective Waiting for downstream Ready or Waiting
items. A Blocked predecessor also produces effective Waiting (Queued), directly or transitively. Preserve the path to the blocker. Recovery runs on the predecessor. Stalled, Holding, User Action Required, Failed, Abandoned, or Superseded on any
dependency path produces effective Blocked and identifies the actual intervention ancestor.
Stored Waiting remains Waiting after all dependencies complete until an authoritative Ready
promotion. Durable delivery satisfaction terminates traversal, so historical unresolved edges
beyond it do not reopen delivered work. The resolver preserves every other stored state and produces the same
result regardless of discovery order, including for cycles.

Inventory records stored lifecycle, effective state, dependency diagnostics, and the actual
causal ancestor evidence when effective Blocked is derived. A derived Waiting or Blocked
result is a read-only normalized view. Do not mutate a downstream record to persist derived
Waiting or Blocked. Recovery updates only the item with the genuine intervention condition,
then inventory recalculates every affected view.

Reject a new active cross-folder Work Item edge at creation or mutation time and require
same-series migration before dispatch. Read-only inventory resolves every already-recorded
dependency by stable Work Item ID across configured active queues, epics, status folders, and
terminal archives. An active Awaiting acceptance, archived Completed, legacy archived Accepted,
or historical archived Completed
predecessor remains resolvable through its stable Work Item ID and canonical series-index link;
retaining that historical edge does not authorize a
new cross-folder dependency or require migration before observation.

The caller owns schedulability and capacity decisions. This manager must not calculate active
capacity, retry Waiting, or count a derived downstream Blocked result as another stored Blocked
item. Its Ready count includes only eligible effective Ready items; its Blocked count includes
only stored Blocked items. Waiting is excluded from both, and this manager defines no Waiting
count operation.

### Terminal Series Archive

Keep the index active while any required child is nonterminal, including mixed nonterminal child-state inventory. Derive outcome from required children; use index location as terminal evidence. Do not add an independent Status field to the series index. A goal-preventing required failure or authorized abandonment follows the failed archive rule. The successful all-children condition never overrides this failed archive rule. Preserve the stable series slug and index.md filename. Archive success under backlog/completed-backlog/TYPE/SERIES-SLUG/index.md and failure or authorized series abandonment under backlog/failed-backlog/TYPE/SERIES-SLUG/index.md. TYPE is defects, features, analyses, or investigations.

Keep the last child transition and the series archive as two serialized provider transactions.
Complete and commit the child's existing status-and-archive transaction first. Then re-read
every required child from its canonical provider reference and derive the series outcome.

Epic delivery completion depends on delivered children, not their later human acceptance.
Keep the active series index while any delivered child awaits acceptance. Archive the series
index as successful only after every required child is Completed, legacy Accepted, or
intentionally abandoned without preventing the series goal. Apply the failed archive rule when
a required failure or abandonment prevents the goal. Epic delivery and series index archival
are distinct provider facts.

Historical archived child bytes are immutable. Resolve their retained Series locators by stable child ID and the provider's current-location projection for the series index. Reports and navigation use this projection; the index links to canonical current children.

For the series transaction:

1. Preserve the source index bytes, every mutable affected child backlink, each historical
   child's byte digest and projected index location, and confirmed destination absence as
   recovery evidence.
2. Before mutation, claim the exact active index path, archive destination, and every child
   path whose mutable explicit Series reference will change. Do not claim or rewrite a
   historical archived child. Stop on a conflict or existing destination.
3. Move index.md to the terminal destination while preserving the stable series slug. Rewrite
   its child links to each child's canonical archive path. Update each mutable explicit child
   Series reference to the index's canonical archive path. Preserve every historical archived
   child's bytes and publish its stable-ID current-location projection.
4. Commit the index move and mutable backlink updates together, without changing any child's
   terminal status, outcome, or evidence. Confirm every index link, mutable explicit child
   backlink, and projected historical child backlink resolves. Confirm no index-only series
   folder remains under the active typed backlog.

If the series transaction fails after a child transaction succeeds, leave the child archives and
their provider outcomes intact. Restore the preserved series bytes when safe, retain explicit
recovery evidence, and retry the series transaction from the preserved terminal child evidence.
Do not move a nonterminal or mixed-state series merely to remove an active coordination folder.

## Lifecycle States

Use explicit Work-item lifecycle states and never infer success from silence:

- READY: authorized and complete enough for its own work, without a genuine preventing
  condition on that child. Required predecessor state is derived separately.
- STARTING: the Coordinator durably reserved the item and requested one root task launch.
- RUNNING: the caller authorized and supplied evidence for accepted execution ownership.
- WAITING: valid required Work Item predecessors remain unfinished; this item is not eligible
  for dispatch, active capacity, or retry accounting.
- STALLED: current evidence indicates that the item is not making progress while the causal blocker or unblock condition remains unknown.
- BLOCKED: a known preventing cause awaits Dev Backlog Coordinator-owned coordination, recovery, or disposition.
- USER_ACTION_REQUIRED: a genuine user decision, authority grant, value judgment, or user-held fact is required.
- HOLDING: the work is intentionally deferred without an immediate user question.
- AWAITING_REVIEW: verified feature-branch publication exists but review, checks, configured merge, or main observation is incomplete.
- AWAITING_ACCEPTANCE: verified delivery is recorded in the active typed location with a valid
  schema-v1 Delivery Acceptance binding. It awaits disposition, satisfies ordinary dependencies, and
  consumes no active capacity.
- COMPLETED: terminal success. A new file-provider record reaches Completed only after an explicit
  human accept_delivery decision and occupies the existing completed archive. Historical
  Completed records remain valid without an inferred decision.
- ACCEPTED: readable legacy compatibility history only. Do not write Accepted for a new
  disposition.
- FAILED: delivery ended without satisfying completion and terminal failure evidence is recorded.
- ABANDONED: authorized direction ends the work without delivery.

Distinguish completion disposition READY from lifecycle READY. Starting, Running, Stalled, and Blocked stay active in legacy type folders or move to configured status folders. Only an authorized transition changes lifecycle. On a provider delivery-update failure after READY, retain accepted evidence and current nonterminal lifecycle or record BLOCKED pending reconciliation. Missing logs or results, stopped processes, commits, branch publication, silence, and absence of errors cannot establish completion.

## Inventory Work Items

When asked for status:

- Scan backlog/ready and the other configured status folders, legacy active folders when applicable, Waiting, User Action Required, Holding, and outcome archives. Read main for published inventory; label worktree-only changes as unpublished.
- Classify each Markdown item by opaque Work Item ID, current diagnostic path, status, type, provider, dependency Work Item IDs, series, owner, phase, and archive location.
- For each dependent item, report stored lifecycle separately from derived effective state. For
  effective Blocked, include the actual intervention ancestor's Work Item ID, stored state,
  authoritative source, and complete ordered dependency path.
- Treat backlog/user-action-required/README.md and series index.md files as guidance or coordination artifacts unless explicitly runnable.
- Validate required user-action fields, Work Item ID uniqueness, provider fields, lifecycle
  metadata, dependency declarations, paths, and record readability.
- Report invalid, unreadable, duplicated, shadow, or provider-mismatched items rather than silently skipping them.
- Treat missing dependency references, malformed declarations, cycles, and self-references as
  item-scoped effective Blocked diagnostics so unrelated eligible counts remain available.
  Duplicate IDs, invalid provider or lifecycle metadata, unsafe paths, and unreadable records
  fail the provider observation without returning partial inventory or count values.
- Separate backlog status from unrelated workspace status.
- Report Status: Proposed as invalid migration debt.
- Report Stalled inventory separately from Running and Blocked, including the diagnostic
  owner and next investigation action.
- Apply Future Ideas Exclusion without reading backlog/future-ideas.

For status-folder layouts, a closed item in an active folder is inconsistent and requires reconciliation. For a documented legacy typed layout, use its stored lifecycle mapping until the terminal archive move is published.

## Transition Work Item

Every mutation path that would publish Ready must instead
select Waiting when valid prerequisites remain unfinished, keep or select Blocked when
intervention-required dependency ancestry remains, and publish Ready only after every declared prerequisite is satisfied and all other readiness conditions hold.
Apply this selection after an item's own blocker is resolved, after renewed approval or a user
answer, and during Stalled or Blocked recovery.

- Read the exact current item and verify that its current state permits the requested
  caller-authorized transition.
- Require the caller's lifecycle decision, transition evidence, owner, next action, and
  opaque Work Item ID. Resolve that ID across active and archive folders before mutation.
  Reject a request that asks this file manager to infer runtime state,
  active eligibility, capacity, or a conversation disposition.
- Before any transition that would write Status: Ready,
  confirm that no genuine condition on that child prevents its own work and that every required
  Work Item predecessor has durable verified-delivery evidence. Resolve each predecessor by
  immutable ID to validate the
  same-series index contract and calculate the normalized effective view. Read-only
  normalization of a nonterminal predecessor does not change an already stored Ready state.
  Reject a new cross-folder Work Item edge and require same-series migration instead of storing
  Blocked downstream.
- When the caller authorizes lifecycle reconciliation, move dependency-only stored Ready or
  legacy dependency-only Blocked to Waiting in the configured selected canonical Waiting
  location. Preserve history and perform no migration from a read-only inventory or count.
- Promote Waiting -> Ready only after every declared prerequisite is satisfied
  and other readiness conditions hold. Keep stored Waiting ineligible even when dependencies
  are complete until this explicit transition moves it to the configured selected Ready
  location. Move Waiting -> Blocked only when an intervention condition or invalid dependency
  requires coordination, using the configured selected Blocked location.
- For Ready -> Starting, record the caller-supplied parent coordination identity,
  reservation, normalized objective, dispatch time, and Starting handoff evidence atomically.
- For Starting -> Running, record the caller-supplied canonical conversation identity,
  canonical Task identity when applicable, root owner, branch, worktree, started-at
  evidence, and accepted execution evidence atomically.
- A failed or missing task launch, or a task that cannot claim this provider path, leaves the
  item Starting until the Coordinator authorizes a recovery transition. Do not infer or
  automatically record Starting -> Ready from elapsed time or a missing receipt.
- For User Action Required and every other authorized nonterminal transition, preserve prior
  evidence, record the decision provenance and next action, apply the prerequisite selection
  above, and mutate only the provider fields and path required by the selected transition.
- Never combine two lifecycle transitions into one provider mutation. A successful
  Ready -> Starting write does not imply Starting -> Running, and a successful provider
  mutation does not prove a runtime action or conversation-title update.
- Keep delivery ownership isolated from provider mutation ownership.
- Do not own, dispatch, implement, or resolve user-action-required work before the user
  answers its recorded question.

Apply create-work-item-file's Creation Scenarios to newly discovered defects. Do not manufacture a human approval question merely because an agent discovered a defect. Record and fix blocking defects with the assignment; publish unrelated defects separately. Direct requests authorize work under the prerequisite rule above. After creation, select User Action Required only for a distinct user-owned question that the original request did not resolve.

## Transition Evidence

Record durable evidence appropriate to every transition:

- READY: source evidence, requirements, acceptance criteria, dependency Work Item IDs, verification expectations, Work Item ID, and completion selection.
- STARTING: caller-supplied parent coordination identity, dispatch reservation, normalized objective, dispatch time, intended root Dev Orchestrator Role, launch result, last contact, and next reconciliation time.
- RUNNING: caller-supplied owner, canonical conversation and Task identities when applicable, branch or worktree, phase, started-at evidence, and accepted execution evidence.
- STALLED: last known productive evidence, phase estimate and hard stop when present,
  anomaly or progress gap, canonical conversation and root Agent Task identities, current ownership
  and coordination state, diagnostic owner, and next investigation action.
- BLOCKED: exact known blocker, Coordinator-owned next action, blocker owner, unblock
  condition, blocking references, recovery note, and permitted resumption transition.
- USER_ACTION_REQUIRED: one exact question, why input is required, prohibited unattended action, and recorded resolution when answered.
- HOLDING: actual deferral authority, triggering reason and evidence, and resumption condition.
- WAITING: dependency Work Item IDs, current unfinished predecessor evidence, and the selected
  canonical Ready and Blocked transition destinations.
- AWAITING_REVIEW: branch, accepted candidate commit, provider-accurate pull-request or merge-request delivery reference, publication evidence, completed local checks, and pending review or merge requirement.
- COMPLETED: accepted delivery commit, independent review, checks, merge evidence when
  applicable, main observation, delivery ID, schema-v1 Delivery Acceptance entry, active typed
  path, provider commit, and completed-at evidence.
- ACCEPTED: the matching accept_delivery request and receipt, accepted-at evidence, provider
  commit, and completed archive path.
- FAILED: failure evidence, preserved source and recovery context, checks attempted, terminal commit, and failed archive path.
- ABANDONED: abandonment authority, preserved context, terminal commit, and failed archive path.

Keep wait_started_at, attempt_count, last_attempt, next_attempt, open issues, and accepted_candidate_commit when bounded retry or interrupted recovery needs them.

Holding requires a recorded user decision to deprioritize the item. Preserve the decision, reason and condition for revisiting it. An exhausted retry allowance or nontransient technical failure requires User Action Required. Record the attempts, failure and one specific question, preserve the candidate, and verify the published question and state. Retain the original authority when reading historical holds.

Record a hold in a Lifecycle Disposition section with State: Holding, Reason, Decision Owner,
Recorded At, Next Action, Resume Condition, and Evidence so inventory and dashboard projections
consume the same attribution. Preserve prior failures, candidate, owner, dependencies and
lifecycle history. Commit the exact local item move and evidence before confirming an access
hold update; report it as locally committed until the delivery merge publishes it. A dirty
worktree or historical hold narrative alone does not establish a current hold. These evidence
rules do not change retry limits, authorize resumption, or alter ordinary Ready eligibility.

For Status Stalled, record the evidence in this stable section:

```markdown
## Stalled Evidence

Last Known Productive Evidence: [exact evidence]
Phase Estimate: [estimate or Not present]
Hard Stop: [hard stop or Not present]
Anomaly or Progress Gap: [source-backed observation]
Canonical Conversation: [canonical conversation identity]
Root Agent Task: [root Agent Task identity]
Current Ownership and Coordination State: [owner and coordination state]
Diagnostic Owner: [diagnostic owner]
Next Investigation Action: [next action]
```

Require a nonempty value for each label; write Not present for an absent estimate or hard stop. Source Evidence cannot substitute. Legacy top-level Diagnostic Owner and Next Investigation Action are display-only; migrate current Stalled items to this section.

## Stalled Investigation And Disposition

Only Dev Backlog Coordinator decides that current evidence justifies Stalled. The Coordinator
directly applies this skill for the atomic provider mutation. The Dev Backlog Watchdog may
report the evidence but cannot request or perform the transition independently.

Set Status to Stalled. Preserve the canonical conversation, root Agent Task, branch, worktree,
commits, current Owner, and coordination evidence as recovery context. Record the complete
STALLED transition evidence above. The caller owns any capacity reconciliation.

The Coordinator chooses one deterministic disposition and applies this skill for the
provider mutation:

1. Stalled -> Running only when the caller supplies its authorized active-eligibility
   decision, renewed execution evidence, and same canonical owner. Keep the existing
   canonical identities.
2. When ownership has ended and normal redispatch is required, select Stalled -> Waiting for
   valid unfinished prerequisites, Stalled -> Blocked for intervention-required
   dependency ancestry, or Stalled -> Ready only after every declared prerequisite is satisfied and all other readiness conditions hold. Set Owner to Unowned,
   retain the diagnostic history, and require the later Ready -> Starting -> Running sequence
   only when Ready is selected.
3. Stalled -> Blocked when a concrete cause and Coordinator-owned next action are known.
4. Stalled -> User Action Required when a concrete user-owned action is required. Move the
   item to the user-action-required queue with one exact question and unattended-work boundary.
5. Stalled -> Failed or Abandoned only when the applicable terminal evidence
   contract is independently satisfied.

Neither a watchdog observation nor Stalled state alone authorizes a lifecycle mutation.
A retained Stalled owner must not resume repository or provider mutation until Dev Backlog
Coordinator decides and directly records Stalled -> Running through this skill.
Do not jump from Stalled to Running for a new owner, after ownership ended, or without
demonstrated resumed progress.

## Blocked Handoff And Resumption

Dev Backlog Coordinator is the lifecycle decision owner for Blocked and directly applies this
skill for the atomic provider mutation after validating a known preventing cause and owning
the next coordination or recovery action. Set Status to Blocked and Owner to Unowned.
Retain the blocker, blocker owner, unblock condition, requested Coordinator
action, evidence, and acceptance criteria. Commit those fields. Do not use Blocked merely
because an item is quiet, slow, or suspected to be stalled.

Resume blocked work through the same provider and startup boundaries as new work:

1. Read and retain the complete pre-attempt Blocked item bytes.
2. Require the Coordinator's bounded diagnosis and recovery receipt. It names the confirmed
   blocker, exact work-item or other authorized supporting-file corrections, preserved
   candidate and gate evidence, remaining risk, and restart decision. Correct stale,
   contradictory, over-scoped, or incomplete provider content before resumption.
3. Verify the child’s recorded unblock condition and reconcile its blocker.
4. Resolve each required predecessor and its dependency ancestry.

5. In one short provider transaction, set Status: Waiting with Owner: Unowned when valid
   prerequisites remain unfinished, keep Status: Blocked when intervention-required dependency
   ancestry remains, or restore Status: Ready with Owner: Unowned only after every declared prerequisite is satisfied and all other readiness conditions hold. Retain the
   blocker, unblock condition, evidence, and acceptance criteria as recovery history. If this
   transaction fails, restore the byte-for-byte pre-attempt Blocked item and do not infer
   execution ownership.
6. Continue only when the selected recovery state is Ready. When the parent Dev Backlog Coordinator authorizes Ready -> Starting, claim the exact
   provider path, atomically record and commit its supplied reservation and dispatch
   evidence, then release the claim. This provider transaction does not grant execution
   ownership.
7. If the preserved canonical task fails to start or cannot claim the provider, leave the item Starting.
   Record a recovery transition only after the Coordinator supplies its Watchdog-informed
   decision. Do not inspect runtime conversations or choose that disposition here.
8. When the root Dev Orchestrator authorizes Starting -> Running for the preserved canonical task, claim the exact provider
   path, atomically record and commit its
   supplied canonical conversation identifier, root Agent Task id when applicable, owner,
   branch, worktree, and accepted execution evidence, then release the claim.

Blocked, Ready, or satisfaction of an unblock condition never authorizes a direct transition to Running. Provider mutation protection cannot substitute for delivery ownership.

Move Blocked to User Action Required only when investigation identifies one concrete
decision, authority grant, action, risk acceptance, or user-held fact that belongs to the
user. Coordinator inability alone does not create a user obligation. Keep an unresolved
technical or external blocker in Blocked with an exact owner and unblock condition.

## User Action Required Workflow

1. Read the item and Resolution. Resume an existing answer without asking again.
2. Confirm the Coordinator selected User Action Required and the Persistence manager recorded it before presenting the question.
3. Apply Decision Question Content. Ask one plain-language question. Explain why the user owns the answer. State the practical consequence of each option. State the unattended-work boundary, including what must stop and what independent work may continue. Agents retain technical dependencies, tool failures and implementation questions. Silence, unrelated decisions, repository access and technical plausibility cannot grant authority.

4. Accept the answer in the canonical work-item conversation that asked the question or in
   the parent coordination conversation. Record the dated answer, provenance, resulting
   disposition, and existing canonical conversation identity exactly once.
5. When the answer arrives in the canonical work-item conversation, keep that conversation
   as the resumption context and send one lifecycle resumption request to the parent
   Coordinator. Do not require the user to switch conversations or repeat the answer.
6. Apply Transition Work Item's prerequisite-aware Waiting, Blocked or Ready selection after an answer or renewed approval. Use the selected status folder or the legacy typed active folder with matching Status. Preserve Ready -> Starting -> Running before implementation when Ready is selected.
7. When Ready is selected and the parent Coordinator authorizes resumption, record Ready -> Starting for the existing canonical conversation. On separate authorization from its root Dev Orchestrator, record Starting -> Running for that same conversation before further repository mutation or delivery.

8. Move a deferred item to backlog/holding. For a deferred confirmed defect, use backlog/holding with Status: Holding. For a rejected or abandoned confirmed defect, use backlog/failed-backlog/defects with Status: Abandoned.
9. Keep a partially answered item in User Action Required with a narrowed question.

### Decision Question Content

Store the complete decision in User Action Required. Under Question for User, put the exact plain-language question first, then one bullet per selectable answer with a short action label, work proceeding or waiting, and supported material consequences. Recommend an option with reasons when supported. Use a separate Resolution subsection. Keep one current disposition and put superseded wording under historical headings. Verify the projected question and all options before presenting them.

Apply effective-communication and ste-technical-writing. Ask only for missing authority. Identify who did what and why the user must decide. Use one term per concept and one idea per sentence. Check that the visible decision stands alone for an unfamiliar reader. Put essential context and examples under ### How to answer. For multi-item decisions, name each item and its missing input under ### Affected items. Expand internal terms. For free text or technical choices, show a valid answer and its effect. Preserve a carried-forward decision's bound wording and choices; add missing context separately. A question about choices asks for clarification.

Distinguish permission from an external action. For one named permission or proceed-or-pause manual prerequisite, Allow authorizes the named follow-up check even when the alternative withholds permission. Close the question and route verification to the assigned worker through the post-answer lifecycle. For an unavailable external service, name the action and observable test. The worker records the result; technical access failures stay with the runtime operator. Any new human request requires fresh evidence of a human-owned action. Reconcile a misplaced authoritative record in the same conditional update after verifying identity and revision. For distinct implementations, require the chosen option or a written answer. Report internal processing failures separately without asking for a saved answer again.

For example, ask permission to open the actual local candidate URL. Allow authorizes checking layout only; pausing leaves verification pending. Offer another endpoint only if supported. Permission establishes neither service availability nor merge approval.

Work performed before the prerequisite-aware post-answer lifecycle selection and, when Ready is
selected, Ready -> Starting -> Running reconciliation is not automatically accepted or discarded.
Preserve its diff, commits, branch, worktree, review, verification, and delivery evidence. Report
the sequence problem to the parent. Do not continue delivery until the parent and the same root
Orchestrator reconcile the provider state, commits, independent gates, and delivery state.

## Reconcile Work Item Completion

The caller authorized by the project delivery workflow records verified delivery after Commit
returns READY. Local progress and status updates may already accompany the delivery merge;
reconcile those existing updates rather than repeating them or overwriting newer main content.
Record Awaiting acceptance in the item's active typed location only when all of these exist:

- The requested delivery or result exists.
- Required verification and independent review succeeded or an explicitly accepted omission is recorded.
- The configured completion process returned disposition READY.
- The accepted delivery commit is observed on main.
- Provider delivery evidence is ready to commit under a new serialized provider transaction.

For feature-branch completion, publication alone records AWAITING_REVIEW. During same-delivery
review corrections, the same delivery identity remains lifecycle AWAITING_REVIEW. Do not change
lifecycle back to RUNNING for same-delivery corrections. Only a later Commit READY permits the
distinct Awaiting acceptance delivery update. That update also requires the accepted review, checks,
merge, and main-observation evidence.

Append one immutable `## Delivery Acceptance` section for each verified delivery cycle. Its one
fenced JSON object contains exactly `schema_version`, `delivery_id`, `source_commit`,
`main_commit`, `delivered_at`, `state`, and `decision`. Schema version is `1`. The delivery ID is
64 lowercase hexadecimal characters. Both commits are 40 lowercase hexadecimal characters.
The timestamp has an explicit timezone. A new entry has state `pending` and decision `null`.
Prior entries and receipts remain unchanged. The latest entry plus its matching later receipt is
the current projection.

Awaiting acceptance stays active, satisfies ordinary dependencies, and consumes no active capacity. Durable verified-delivery evidence continues to satisfy ordinary dependencies after Request changes returns the source item to Ready. Reopening preserves the delivery evidence for both existing and newly added ordinary dependencies.

### Delivery Disposition Actions

The file provider supports three serialized writable actions. Existing decision kinds allow,
cancel, answer, and retry_blocked retain their behavior.

- `accept_delivery` applies only to versioned active Awaiting acceptance with a valid pending
  binding. It appends the decision receipt, records Status Completed, and moves the same stable Work Item ID
  to its existing completed archive in one provider transaction.
- `request_changes` applies only to versioned active Awaiting acceptance with a valid pending binding. It
  requires nonempty requested changes, appends the feedback and receipt, preserves all delivery
  and decision history, and selects Ready only when the current prerequisites permit it. Otherwise record Waiting
  for valid unfinished prerequisites or Blocked for an invalid prerequisite on this item. A
  Blocked prerequisite keeps its dependents Waiting. Preserve the exact dependency IDs, reason,
  and background next action with the feedback in the same transaction. Retain the active typed
  location and the prior delivery milestone. Publication does not dispatch work.
- `create_followup` applies to versioned active Awaiting acceptance, archived Completed, legacy
  archived Accepted, preserved historical Completed, and active legacy Completed. It creates a separate Ready item with
  required headers, `Originating Work Item ID`, `## Requested Work`, and the committed receipt.
  The originating item is context, not a dependency, and its bytes do not change.

Every action uses `operation_id` as its intent and idempotency key. Append one immutable
`## Delivery Action Receipt` fenced JSON object with exactly `schema_version`, `protocol`,
`operation_id`, `decision_id`, `request`, and `result`. Schema version is `1` and protocol is
`delivery-actions-v1`. The request retains the complete immutable source identity, observed
revision and delivery ID, action, and payload. An exact retry returns the same committed result.
Changed content under the same operation ID is rejected. A later intentional identical
follow-up uses a new operation ID.

A successful result uses resolution `accepted`, `changes_requested`, or `followup_created` and
persisted `true`. Every non-success result uses literal resolution `none`; rejected results use
persisted `false`, while unknown or submitted outcomes use persisted `null`. Never coerce those
states into acceptance or retry an unknown mutation without operation-ID reconciliation. A
successful follow-up result also names its `created_item`.

Use the configured primary attached branch and the existing serialized file-provider and Git
publication transaction. Stage and commit only owned item, archive, series-index, and backlink
paths. Verify the committed bytes, stable identity, source removal for a move, destination, and
Git receipt before reporting success. A destination collision, stale revision or delivery ID,
ambiguous identity, partial move, interrupted response, or uncertain write requires
operation-ID reconciliation before retry.

Accepted-delivery archive movement is explicit and serialized:

- Completed defects go under backlog/completed-backlog/defects.
- Completed features go under backlog/completed-backlog/features.
- Completed analyses go under backlog/completed-backlog/analyses.
- Completed investigations go under backlog/completed-backlog/investigations.
- Failed, incomplete, blocked-terminal, or abandoned items go under the matching
  backlog/failed-backlog type folder. Stalled is nonterminal and cannot be archived directly;
  first record Failed or Abandoned with the applicable terminal evidence.

Preserve historical archived Completed bytes and never infer acceptance. An active legacy
Completed record without a valid versioned binding remains unchanged. Disable Accept and Request
changes, identify Dev Backlog Steward as reconciliation owner, and retain Create follow-up.
The Steward may establish a valid binding only from authoritative delivery evidence and provider
history. Preserve the record when that evidence is insufficient.

Report the Completed destination as diagnostic evidence. Retain the stable ID, review, checks, source and delivery evidence, recovery notes, decisions, and failures. Conflict, missing proof, or provider delivery-update failure prohibits Awaiting acceptance. A failed accept_delivery preserves Awaiting acceptance pending disposition.

## Recover Work Item

Read visible active items first. Reconcile owner, parent and work-item conversations, canonical Task, reservation, branch, worktree, accepted candidate commit, logs, results, checks, delivery references, waits, and archives. Apply only the caller's evidence-backed decision through the relevant Stalled, Blocked, or ordinary atomic transition. Preserve prior runtime, ownership, diagnostic and partial delivery evidence. Rerun accepted delivery after a failed provider update only for stale or contradictory evidence. Ask for direction only when evidence cannot determine a safe next action.

## Report Work Items

Report Inventory Work Items' stored and effective fields, including the actual causal ancestor, state, source and ordered dependency path for effective Blocked. Include own preventing conditions, coordination-only overlaps and deferred file, shared-resource or integration events. The derived view is read-only.

Classify each delivery by location, stored Status, and the latest valid Delivery Acceptance
binding plus matching receipt. Report versioned active Awaiting acceptance as delivered pending
disposition, archived Completed with a valid accept_delivery receipt as explicit acceptance, and
legacy archived Accepted as compatibility history. Preserve historical Completed without
inventing acceptance. Report active legacy Completed and malformed ledgers as reconciliation work
without inventing acceptance or hiding the record. Omit empty or uniformly unknown fields and
repeat limitations only where they affect an action.

Return provider file, each opaque Work Item ID with its current diagnostic active or archive
path, lifecycle counts, separate Stalled inventory with diagnostic owners and next investigation
actions, User Action Required questions, next runnable items, dependency Work Item IDs,
blockers, owner, canonical task, delivery evidence, review and check results, main observation,
archive evidence, commit references, invalid or duplicate records, and the next safe action.

Keep the report grounded in current files and state, not prior conversation memory.

## Migration

Callers migrated file-provider inventory, lifecycle, recovery, completion, failure, and archival behavior to manage-work-items-file, and the legacy shells were removed. Historical mapping: manage-backlog and file-based-backlog management behavior moved into this skill; PROJECT.yaml and generated guidance now select Persistence file and reference manage-work-items-file for management.
