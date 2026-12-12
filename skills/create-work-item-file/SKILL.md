---
name: create-work-item-file
description: Create one authoritative repository-backed work item with typed placement, source evidence, user-action boundaries, and atomic no-overwrite creation when the effective provider is file.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 71a2477e-a724-4eab-8304-600b77476881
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

# Create Work Item File

The Work-item content is the Work-item authority and is stored according to the Persistence provider's specific format.

## Create Work Item

Create one self-contained item. Record the exact obstacle for Waiting or Blocked and the user-owned decision for User Action Required.

## Provider Selection

- Apply this skill only when the effective provider is file or applicable project guidance permits an explicit request to select file for this one item.
- When durable provider work is required and the provider is UNSET, ask the user to select a provider before mutation.
- When the effective provider is none or another provider, return the provider mismatch without creating a file or falling back to file storage.
- Do not create or update GitHub, GitLab, Azure DevOps, or Jira records and do not mirror their items under backlog.

## File Authority

Read workflow_selection.canonical_primary_branch from the validated root PROJECT.yaml.
Require main or master. Do not infer the configured value from Git. Git confirms the
primary checkout, attached branch, and the current delivery worktree. Missing or invalid
configuration, detached HEAD, or a worktree unrelated to the assigned work prevents mutation.

The Work Item ID is the immutable lowercase filename stem, unique across the main backlog
and the current worktree. Folder moves do not change it. Main contains the published backlog;
a worktree copy is the same item, not a second queue or a new identity.

## Creation Scenarios

1. For a human-requested item, create it on the configured canonical primary branch in the
   primary worktree. Use Creation Prerequisite Classification to select its lifecycle folder.
   Commit only the new item through commit-file-provider-transaction with operation
   ordinary-creation. Preserve unrelated work.
2. For a defect needed to complete assigned work, create the defect item in that delivery
   worktree. Record the assigned item's ID and the evidence showing why the fix is required.
   The coding agent fixes it and updates the record. The defect record and fix are committed
   and merged with the assigned work; do not require a separate creation commit or cherry-pick.
3. For a defect unrelated to completing assigned work, create the defect item in the current
   delivery worktree. Commit only that new item, then have the publishing agent cherry-pick
   the item-only commit onto the configured canonical primary branch. Confirm the published
   item's lifecycle through Creation Prerequisite Classification and continue the original
   assignment without implementing the unrelated defect.

In a delivery worktree with backlog files present, check main and local IDs, create the absent path exclusively, validate the record, and preserve unrelated staged and unstaged bytes. If the checkout omits backlog files, obtain a suitable checkout. Never use the primary-only commit-file-provider-transaction for worktree creation.

Only an authorized publisher may access the primary checkout. Verify the unrelated defect commit contains only its new item before cherry-picking. Reconcile conflicts without overwriting main, confirm destination and identity, and record the published commit. On failure preserve the local item as unpublished. A later delivery merge retains its identity. Apply configured resource coordination at applicable events; normally one agent edits each item.

## Future Ideas Boundary

Exclude backlog/future-ideas from lifecycle processing and duplicate scans. Route an explicit Future Ideas, ideation, or promotion request to manage-future-ideas.

## Template Workflow

For status-folder layouts, derive stored lifecycle from the folder and keep the template's
Status field as a matching compatibility mirror. Series membership is identified by its stable
index reference, not physical folder equality. Status moves do not break same-series dependency
edges. The physical same-folder restrictions below apply only to legacy typed layouts.

Start each item from [file-work-item-template.md](../route-documentation-work/assets/templates/file-work-item-template.md). Replace every TODO instruction with source-backed content. Remove every guidance comment before commit. Remove an optional Series, User Action Required, or Notes section when it does not apply; do not leave empty headings or placeholder boilerplate.

- Before assigning stored lifecycle, distinguish a required Work Item predecessor from an
  external prerequisite condition. coordinate-work-items owns the stored-versus-effective
  dependency policy.
- For a required Work Item predecessor, resolve its immutable Work Item ID across active and
  terminal provider folders. Require the same series folder and an index-defined predecessor
  set or ordered lane. Apply Creation Prerequisite Classification before selecting lifecycle.
- Reject a new active cross-folder Work Item edge and require same-series migration before
  dispatch. Read-only inventory still resolves already-recorded dependencies by stable Work
  Item ID across active queues, epics, status folders, and terminal archives. An archived
  Completed predecessor remains valid only when the series
  retains its stable Work Item ID and canonical series-index link; do not treat that retained
  history as authority for a new cross-folder edge.
- External prerequisites are conditions, not Work Item dependency edges. Apply Creation
  Prerequisite Classification to the child's dependency evidence and own conditions together.
- User Action Required items keep the complete user question, reason, resolution, and unattended-work boundary in the item body.
- Holding items keep Status: Holding and record the deferral authority and resumption condition without inventing a user question.
- Related series children keep the optional Series field with the canonical repository-relative index.md path; standalone items remove it.

### Creation Prerequisite Classification

Use Ordered Series Dependency State from coordinate-work-items to resolve every dependency
identity and the complete dependency ancestry. Verified delivery satisfies an ordinary dependency. Use Human acceptance: predecessor-id only when the dependent requires explicit acceptance. Then
select:

- Waiting when at least one required predecessor is valid and unfinished (including Blocked), no
  dependency path requires intervention, and no other preventing condition exists. Healthy
  unfinished states are Ready, Starting, Running, Waiting, and Awaiting Review. Use the
  project's selected canonical Waiting location. Never use Holding for a dependency-only wait.
- Blocked when a dependency reference is missing, malformed, self-referential, or cyclic; when
  dependency ancestry reaches Stalled, Holding, User Action Required, Failed,
  Abandoned, or Superseded; or when another concrete condition requires help. Record the exact
  dependency IDs, causal ancestor or invalid evidence, owner, and observable unblock condition.
- Ready only when every declared prerequisite is satisfied, every other
  readiness condition holds, and the child has no own preventing condition.

A Blocked predecessor leaves the child Waiting (Queued) even through intermediate items. Recovery belongs to the predecessor. A User Action Required predecessor follows the separate intervention rule above. A satisfied dependency never overrides the child’s other readiness conditions.

Dependency resolution is read-only. It does not mutate a predecessor or an already-recorded
downstream item. Creation persists only the new child's selected lifecycle. Preserve distinct
human decisions: use User Action Required only for the new child's genuine user-owned question,
not for a predecessor's question or state.

## Folder Model

Folders represent queue status. For a new status-folder layout, create ready items in
backlog/ready, valid dependency-only items in the project's selected canonical Waiting
folder, deferred items in backlog/holding, and items requiring a human answer in
backlog/user-action-required. Creation Prerequisite Classification places intervention-required
or invalid dependency ancestry in the selected Blocked location. Preserve Type inside the item;
type does not replace status.
Changing status means moving the item to the matching folder. If a Status field is retained
for compatibility, update it with the move; it must not compete with folder status.

Honor an existing project's documented folder mapping, including legacy typed active folders,
without silently migrating existing items. When no mapping exists, use backlog/ready for
ready work. Do not create ordinary new items directly in completed or failed archives.

User Action Required is a queue state, not a work type. Preserve the underlying Type as Defect, Feature, Analysis, or Investigation so an answered item has a deterministic active destination. Use Status: User Action Required while the item remains in backlog/user-action-required.

Waiting tracks unfinished valid prerequisites, Holding intentional deferral without a question, and User Action Required a concrete user-owned decision.

## Related Item Series

Use a stable goal-slug subfolder under the mapped typed backlog when one goal benefits from ordered phases, independently executable children, or shared context for selecting work. Prefer one item when it covers the whole outcome and its acceptance criteria.

Create a non-runnable index.md describing the goal, purpose, data or design anchors, non-goals, definition of good, and recommended implementation order. Group and link every independently runnable Markdown child by sequence or theme; each links back to the index. The index must explicitly define required predecessor sets or ordered lanes. Link order alone is insufficient. Preserve index and child identity across status-folder moves; resolve links at current paths. The selected Persistence manager stores lifecycle and coordinate-work-items derives effective state.

## Item Classification

Classify by the outcome the work must produce:

- Defect: broken or regressed behavior must be corrected.
- Feature: new or expanded behavior must be delivered.
- Analysis: a question must be answered with evidence, options, or recommendations.
- Investigation: an unclear failure, risk, or system behavior must be traced until the next action is known.
- Holding: the item is real but intentionally not ready for dispatch.

Waiting is a lifecycle state, not a work type. Preserve Defect, Feature, Analysis, or
Investigation as Type while the item waits for valid Work Item predecessors.

When a request mixes types, split it only when the parts can be completed independently. Keep a single item when one coherent delivery outcome depends on all parts.

## User Action Required Classification

Before creating a User Action Required item, when resource-claim is loaded, apply resource-claim to the blocking condition and confirm that a separate genuine user-owned decision remains. Structured claim outcomes and technical claim cleanup or recovery remain agent-owned and do not justify User Action Required.

Do not use User Action Required merely to preserve an independently identified possibility.
Report that possibility ephemerally unless an explicit Future Ideas request routes it to
manage-future-ideas.

Also use User Action Required when all of these are true:

- The next safe action depends on a decision, approval, authority grant, value judgment, or information that belongs to the user.
- The item can state one concrete question whose answer changes what happens next.
- Proceeding without that answer would invent authority, product intent, risk acceptance, ownership, or source truth.

Do not place an item in backlog/user-action-required merely because the task is difficult, an
ordinary dependency is unavailable, an agent lacks a tool, implementation failed, or more
technical investigation is possible. Apply Creation Prerequisite Classification to dependency
evidence and concrete preventing conditions. Keep agent-actionable work Ready only when that
classification permits Ready.

Do not turn a synthetic evaluation boundary into user-action-required work unless it represents a genuine unresolved project decision. A scenario designed to prove safe blocking is test evidence, not automatically a user obligation.

A direct user request or explicit user authorization is sufficient authority to create an item
in the lifecycle location selected by Creation Prerequisite Classification. Authority does not
satisfy an external prerequisite condition or Work Item dependency. Read-only inventory may
derive effective Waiting or Blocked for a legacy stored Ready item without mutating that record.
A predicted governed-definition boundary or other possible future user-owned decision is not by
itself a hard dependency: record it as an implementation constraint or Note without
manufacturing a creation-time approval question for work the user already requested.

Follow Creation Scenarios for confirmed defects. Creating an unrelated defect does not authorize implementing it.

After creation, route a user-requested item to backlog/user-action-required only for a distinct user-owned decision, grant, action, risk acceptance, or fact the original request did not resolve. Route every post-creation lifecycle mutation through the effective manage-work-items-file workflow. After an answer the manager must apply the same prerequisite-aware outcomes as Creation Prerequisite Classification.

An agent-resolvable question is an invalid User Action Required classification. Put technical matters under Open Questions for discovery, design, review and verification. Reject “May I continue designing?” for requested design. For an existing item, route the correction through manage-work-items-file and require the same prerequisite-aware Waiting, Blocked, or Ready outcome. Use Holding only for explicit user deferral.

## Governed Definition Approval

When the user explicitly requests creation of a work item whose requested outcome creates or
modifies named skills, treat that request as approval for the exact named skill-definition
paths resolved from the request and recorded in the work item. Apply Creation Prerequisite
Classification after recording that approval. Approval does not turn intervention-required or
invalid dependency ancestry into Ready. Read-only normalization still preserves any
already-recorded stored lifecycle.
Do not ask the user to approve those same requested skill definitions again, and do not route
the item to User Action Required solely because the recorded paths are governed.

Discover the smallest exact canonical-path manifest for the named skill definitions. Record scope, exact user wording, date, and exact user-message provenance as approval in the work item. Separate supported generated mirrors and non-governed dependents. Directories, wildcards, categories, and general permission are insufficient.

Obtain new explicit approval for any additional canonical path before changing it. Existing approval stands. Agent definitions, schemas, model inputs, and unrelated metadata require their own explicit or unambiguous request. For an independently proposed change, record the smallest exact manifest; select User Action Required only when approval is the next safe step.

Keep change-control manifests out of Design Principles. They are approval evidence, not design rules. Require the applicable project check to accept the exact path approval before mutation.

## Filename And Duplicate Detection

Use a stable, lowercase, hyphen-separated filename ending in .md. Derive the slug from the filename stem. Prefer names that describe the durable work, not a temporary symptom, date, owner, status, or vague cleanup label.

Before writing, search all configured lifecycle folders, including the selected ready, running,
and waiting locations and other status folders, legacy typed folders,
backlog/user-action-required, backlog/holding, and every completed or failed archive for the
same Work Item ID. Also search active and non-dispatchable work for the same source evidence
or overlapping outcome. Do not search backlog/future-ideas. When an existing active item is
clearly the same work, do not create another item. Route the requested update through the
effective manage-work-items-file workflow; this creation skill does not mutate the existing
item. Create a new item only when it has a distinct outcome or can be completed independently.
Never use a second provider or a different repository path to bypass a duplicate.

## Required Item Shape

Complete the linked file-work-item-template.md. Its required identity fields are Title, Status, Type (Defect, Feature, Analysis, Investigation, or Holding), Provider (file), Work Item ID (filename stem), and Completion (selected process or UNSET). Include Summary, Context, Source Evidence, Requirements, Acceptance Criteria, Dependencies (opaque IDs or None), Verification, and Open Questions (agent-resolvable matters or None). Use optional Notes for examples, edge cases and non-goals. Include Governed Definition Approval when applicable.

For backlog/user-action-required, include User Action Required, Question for the User, Why User Input Is Required, Options and Tradeoffs when known, Resolution (initially Pending), and Unattended Work Boundary.

The creation commit and result must preserve Work Item ID, current provider-owned location evidence, source evidence, provider selection, completion selection, creation authority, creation time when the repository records it, and applicable coordination evidence. Keep Requirements, Acceptance Criteria, Dependencies, and Verification so the item remains complete after it moves into an active typed backlog.

## Writing Rules

- Include exact paths, screens, procedures, examples, or data only when current evidence supports them.
- Reject Source Evidence that only says See the conversation above, As discussed, or equivalent context-dependent wording. Preserve the concrete request, finding, or decision and its provenance so the item stands alone.
- Mark unknown facts as questions or assumptions instead of inventing them.
- Keep requirements testable and separate them from acceptance criteria.
- Use opaque Work Item IDs for dependencies so the provider can resolve them after movement.
- Use Work Item dependency IDs only for index-defined required predecessors in the same series.
  Record an external prerequisite as a condition instead of a Work Item edge.
- Phrase user questions neutrally and expose viable tradeoffs.
- Keep completed or failed outcomes out of newly created active items.
- Use imperative, steady-state language.

## Coordinator Discovery

Do not send a routine task message after creating a work item. The Dev Backlog Coordinator discovers committed items by reading the authoritative provider inventory when scheduling or reconciling capacity. A specific Coordinator decision that creation cannot resolve may still be requested through the ordinary task-message contract.

## Final Check And Result

Verify the creation scenario, configured folder, unique ID, linked series, full template fields, source evidence, prerequisite classification, technical Open Questions, exact-path approval, and user decision boundary as applicable. Check that no provider mirror, shadow queue, or duplicate exists. Verify the human-requested primary transaction, blocking defect's validated local association, or unrelated defect's item-only commit and main publication; report unpublished work explicitly.

Return provider file, opaque Work Item ID, diagnostic location, lifecycle, and next runnable action. Keep commit identity, transaction proof, and durable evidence in the provider and Git records.

## Migration

Callers migrated file-provider creation to create-work-item-file, and the legacy shells were removed. Historical mapping: create-backlog and file-based-backlog creation behavior moved into this skill; PROJECT.yaml and generated guidance now select Persistence file and reference create-work-item-file for creation.
