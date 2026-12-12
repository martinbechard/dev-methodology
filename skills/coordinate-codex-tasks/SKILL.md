---
name: coordinate-codex-tasks
description: Map portable work-item coordination to Codex task creation, resumption, identity, titles, follow-up, reconciliation, watchdog operation, and archival. Use only when coordinated work runs through Codex tasks.
metadata:
  category: development-practice
---

# Coordinate Codex Tasks

Apply coordinate-work-items together with this skill. Runtime mapping does not create Work-item lifecycle authority, delivery authority, or resource ownership.

## Coordinator Subagent And Root Dispatcher

The Dev Backlog Coordinator owns provider, lifecycle, capacity, dependency, claim, finish-lane, recovery, reassignment, packet and reconciliation decisions even as a subagent without task controls.

The authorized root runtime dispatcher executes only the Coordinator’s exact caller-only packet (creation, resumption, messaging, title, wait, archival, automation, or related operation) and returns the exact result. It neither selects work nor alters lifecycle or creates another ledger.

A capable Coordinator may execute ordinary approved operations directly. It must not execute terminal cleanup directly.

## Codex Capability Check

Dispatch only where the root Agent can perform authorized operations. State in the prompt that ordinary repository writes, Git operations, focused tests, process inspection and selected resource commands are authorized without approval prompts.

Pilot special capabilities through the workload’s nested execution path. Parent success does not prove child capability. Repilot after agent or metadata generation, adapter installation, MCP refresh, Codex or permission changes, app updates or host restart.

Inspect the child’s effective approval, sandbox and permission profile; commit harmlessly in a disposable worktree and invoke each capability through the actual nested helper. On profile mismatch stop equivalent dispatch, record requested and effective profiles, archive the failed pilot, correct the environment and rerun one pilot.

If an ordinary required capability fails, stop, preserve work, and report the exact operation without user escalation. The dispatcher consults the Coordinator on whether to assign the work to another task in a compatible runtime or replace its root Agent under Bounded Successor Recovery. Execute caller-only instructions and return current evidence for identity and lifecycle reconciliation.

## Codex Task Creation And Resumption

Only after coordinate-work-items records the Starting reservation may the Coordinator authorize dispatch with the complete title, prompt, provider reservation, baseline, isolation, claim, authority, verification, reporting and cleanup packet. The authorized executor may create at most one root Dev Orchestrator task. Return task or pending client identity and retained context; neither changes lifecycle.

Collaboration subagent launches follow the Codex Harness Collaboration Subagent Launch Contract. A separate user-visible Codex work-item task is not a collaboration subagent launch. Create it only through explicit provider and canonical-task handoffs. Give it a self-contained dispatch prompt and no implicit parent-conversation inheritance.

When an existing canonical task was preserved through User Action Required, Stalled, Blocked or another resumable state, resume that task. Do not create a replacement merely because the task is idle. The lifecycle owner records Starting before the task accepts Running.

Do not create a task merely to wait for approval, a dependency, a reviewer, a shared resource, or a delivery window. Do not retry task creation after an error, timeout, disconnect, or ambiguous response. Reconcile the result first.

## Canonical Codex Task Identity

A Codex task is the canonical runtime execution identity for one root Dev Orchestrator. A conversation is the retained user-visible context. The task identifier and conversation identifier are distinct even on combined surfaces.

Record these fields when the runtime supplies them:

```markdown
Codex Task ID: [opaque task identifier]
Conversation ID: [opaque retained-context identifier]
Root Role: Dev Orchestrator
Runtime Parent Task ID: [opaque authorized root runtime dispatcher or direct creator task identifier]
Coordinator Task ID: [opaque Dev Backlog Coordinator task or subagent identifier]
```

Record the actual creator and authorizing Coordinator even if equal. Use Runtime Parent Task ID for runtime lookup and ambiguous-creation reconciliation. Use Coordinator Task ID for decision routing. Do not infer either identity from the conversation title, prompt, branch, worktree or provider path. Preserve the same canonical task and conversation across gates and resumable pauses; replacement requires duplicate reconciliation and a recorded identity handoff.

## Conversation Title Contract

The canonical conversation keeps one stable identity. Its conversation title is display state, never lifecycle authority, active-execution evidence, or delivery evidence. Use the format phase label — short work-item title.

- Ready: Ready — short work-item title.
- Starting: Starting — short work-item title.
- Running: Implementing —, Reviewing —, Verifying —, Integrating —, Waiting for Claim —, or Waiting for Help — short work-item title.
- User Action Required: Waiting for User — short work-item title.
- Stalled: Stalled — short work-item title.
- Blocked: Blocked — short work-item title.
- Holding: Holding — short work-item title.
- Awaiting Review: Awaiting Review — short work-item title.
- Awaiting acceptance: Done — short work-item title.
- Completed: Done — short work-item title.
- Accepted: Done — short work-item title for legacy compatibility records.
- Failed: Failed — short work-item title.
- Abandoned: Abandoned — short work-item title.

Use the task's own recorded canonical Codex Task ID and Conversation ID from authoritative Work-item content. Obtain both in one atomic provider observation under the same authoritative provider revision. The requested task and conversation targets must exactly match both recorded identifiers before the title operation.

After rename, obtain another atomic provider observation. Confirm the same Task ID, Conversation ID, and authoritative provider revision. Report a post-call identity mismatch on changed, missing, ambiguous or conflicting pair or revision. Do not report title success for that outcome. When one combined runtime surface supplies the same value for both fields, validate that value independently as the recorded Task ID and Conversation ID. Equality does not collapse the two required identity checks.

The delegation source, `source_thread_id`, runtime parent, root Backlog Dispatcher, Coordinator task, nested Dev Orchestrator, and any title-derived identity are routing or evidence fields only. Each must not be a self-title target. If either recorded identifier is missing, ambiguous, or conflicts with authoritative Work-item content, perform zero title mutation and return one specific Coordinator decision request.

After each durable transition the owning Coordinator or Orchestrator renames directly or routes the exact operation through the authorized root dispatcher and reconciles its result. If neither can rename, record the limitation without a title-only message or lifecycle rollback.

Synchronize on creation, after every successful lifecycle transition and at each material Running phase change. Exclude raw prompts, markup, errors, identifiers and generic titles.

Every scheduled Watchdog cycle compares each observed canonical title to current lifecycle and material Running phase. Check bounded verifier titles too: active verification maps to Verifying —, completed to Done —. Report mismatch with Work Item ID and smallest reconciliation to the Coordinator. Never rename, infer lifecycle from title or suppress for idle, terminal, archived or healthy tasks. Completed maps to Done —, Blocked maps to Blocked —, and Waiting for Help — is valid only for a Running task currently awaiting technical help.

## Codex Runtime Reconciliation

Treat a task-creation error, timeout, disconnect, or ambiguous response as an ambiguous runtime mutation. Reconcile active and archived Codex tasks using all available evidence:

- runtime parent task identifier
- Coordinator task identifier
- provider selector and opaque Work Item ID when present
- normalized objective
- creation time
- task and conversation state

If exactly one match exists, the Coordinator must adopt it as the canonical task. If multiple matches exist, the Coordinator decides which task to preserve and requires the authorized runtime executor to stop every duplicate before mutation; the executor returns those outcomes before work continues. Verify that no unique work is lost. Do not infer, inherit, carry forward, or persist an archival pause from another conversation, task, or earlier campaign direction. A launch failure leaves the portable Work-item content in Starting for Watchdog and Coordinator recovery.

Running root or child processes can evidence active or delegated work. Idle, completed, failed, interrupted and missing tasks require portable reconciliation; runtime alone never selects lifecycle.

## Bounded Successor Recovery

Preserve the canonical task. A successor needs both:

- Runtime evidence shows the observed failure of an ordinary required capability during the active workload.
- The Coordinator has exhausted bounded identity-preserving recovery through the same canonical task and recorded its failed outcome.

A capability-pilot mismatch follows the pilot correction path and is not successor evidence. Idle, slow, quiet, or awaiting an ordinary bounded operation is not capability-failure evidence and never permits a successor.

Before authorization reconcile complete Work-item content, accepted commit, branch, worktree, applicable claims, completed reviews, verifier evidence and delivery state. These are authoritative recovery evidence. Replace old runtime metadata only after both thresholds. Never infer successor identity from title, prompt, branch, worktree or provider path.

The Coordinator may authorize exactly one successor root execution. The lifecycle owner records Starting before dispatch. Record a durable old-to-new identity handoff with the predecessor, returned successor or pending client ID, and consumed authorization.

On error, timeout, disconnect or incomplete creation, reconcile active and archived runtime tasks with dispatch evidence before any other operation. Adopt the sole match or stop every duplicate before continuing; do not issue another create operation.

The successor independently records Starting -> Running with its new identity before any repository or shared-work mutation. The required Starting -> Running provider update remains the successor's lifecycle acceptance and is the sole lifecycle mutation permitted before Running becomes durable; task creation is not acceptance. Before the successor accepts Running, the old execution and every duplicate must be stopped or permanently barred from repository and shared-work mutation. After Running acceptance, only the accepted successor may mutate repository or shared work.

If the sole successor cannot accept Running or later fails, the Coordinator records a truthful non-active provider disposition. It must not authorize another successor.

## Task Follow-Up

For an idle selected owner the Coordinator may send one follow-up only to resume an authorized bounded next action or deliver a Coordinator decision. Use direct control or route the exact message through the authorized root runtime dispatcher and reconcile its result. Never use follow-up for routine status, heartbeat, lifecycle history, capacity evidence, provider mutation, or proof of progress.

Do not create a replacement task merely because the task is idle, slow or quiet. After follow-up preserve the original task identity and reconcile the returned runtime state. Report failed resumption to the lifecycle owner.

## Watchdog Task Mapping

When portable policy permits, create one read-only Dev Backlog Watchdog task with this standing prompt and resolved provider and resource context:

### Canonical Standing Prompt Template

```text
Act as the dedicated read-only Dev Methodology backlog watchdog created by runtime parent task {runtime_parent_task_id} for Dev Backlog Coordinator task {coordinator_task_id} in {repository_root}.

Apply skills/coordinate-work-items/SKILL.md for portable capacity, lifecycle reconciliation, Blocked, Stalled, and read-only Watchdog criteria. Apply skills/coordinate-codex-tasks/SKILL.md only for Codex task identity, conversation-title observation, bounded resumption, and archival mapping. Observe task state through runtime tools. On every cycle, obtain the current Blocked inventory, compare every observed canonical Codex task title with the exact title derived from current Work-item lifecycle and material Running phase, and compare each observed bounded verifier title with its current runtime outcome. Consult provider, Git, and resource records only for those reconciliations or another lifecycle decision, anomaly, dependency, delivery, or cleanup question; do not reconstruct lifecycle history on every cycle.

Remain strictly read-only. Do not mutate repository files, Work-item lifecycle, claims, tasks, branches, worktrees, or shared resources. Do not dispatch, integrate, clean up, archive, or run expensive or live verification. Notify Coordinator task {coordinator_task_id} only when a specific Coordinator decision is required. State the affected item, decision, and smallest recommended action without copying durable evidence into the message. When healthy, send nothing.
```

Substitute only the resolved runtime parent task identifier, Coordinator task identifier, and repository root. Supply provider and resource-coordination variation through resolved task context without rewriting the canonical prompt.

When a Watchdog schedule is configured, it must wake the canonical Watchdog task for its own read-only cycle. Do not schedule the Coordinator to wake merely to send routine heartbeat or progress follow-ups; do not use a Watchdog wakeup to request progress from another task. The dispatcher observes runtime tools.

If unavailable, the Coordinator performs portable review directly. Neither dispatcher decisions nor duplicate observers or ledgers substitute.

## Task Archival

Awaiting acceptance delivery permits runtime execution cleanup after its ordinary gates pass.
When delivery acceptance is unavailable, terminal Completed permits the same runtime cleanup
without a human-disposition action. Runtime task archival never implies Work-item archive
movement. The later Awaiting acceptance to Completed archive transition is a separate
file-provider transaction and does not require retaining an otherwise-clean runtime task.
Accepted remains readable legacy compatibility history.

Awaiting acceptance and Completed require merged delivery before default runtime archival.
Legacy Accepted, Failed, and Abandoned require valid provider or task-local disposition; only a
valid acceptance receipt proves explicit human acceptance, and neither Failed nor Abandoned
requires or implies merged delivery. Every cleanup
still requires a canonical task identity, provider or task-local disposition, claim
reconciliation, safe branch and worktree disposition, preservation acknowledgement, and no
unresolved notification.

An archival pause is valid only when explicit current user direction names the exact Codex task, limits its scope to Codex task archival, records the exact direction and scope as evidence, and has a recorded acknowledgement. Do not infer, inherit, carry forward, or persist a campaign-wide pause from earlier conversation. A valid pause suppresses archival only for its named tasks. It never suppresses provider closeout, claim reconciliation, worktree cleanup, delivery-branch cleanup, source-branch cleanup, notification, or another terminal reconciliation action.

The Dev Orchestrator returns the complete delivery or terminal-disposition evidence and cleanup eligibility. It must not archive its active Codex task, remove its current worktree, or delete its checked-out branch.

Before cleanup authorization, the Dev Backlog Coordinator verifies the final conversation title, canonical task identity, provider delivery or terminal-disposition evidence, released claims, worktree cleanliness, branch-to-delivery equivalence, and preservation acknowledgement. If no valid current named-task pause exists, it authorizes archival after every ordinary gate passes. Only the authorized root Backlog Dispatcher executes runtime cleanup, even when the Coordinator runtime exposes the required task controls. It executes the exact authorized worktree, branch, and task operations, archives the task last, and returns every outcome to the Coordinator. The Coordinator reconciles capacity only after those outcomes return. If archival fails or no authorized runtime supports it, record the limitation and do not report archival success. An idle, stopped, titled, or archived Codex task proves none of those facts.

## Task Message Contract

Apply Task Communication in coordinate-work-items. Send only a final outcome at the current terminal delivery result or one specific Coordinator decision. The dispatcher observes runtime through tools.
