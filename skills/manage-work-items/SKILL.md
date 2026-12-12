---
name: manage-work-items
description: Define the provider-neutral contract for work-item inventory, lifecycle transitions, completion reconciliation, recovery, and reporting. Use when a lifecycle consumer or management provider needs the shared work-item identity, lifecycle, result, and procedure vocabulary.
metadata:
  category: development-practice
---

# Manage Work Items

The Work-item content is the Work-item authority and is stored according to the Persistence provider's specific format.

Manage Work Items is the Interface Skill for durable work-item management. Lifecycle
consumers use this contract without naming a provider implementation. Each
Persistence-selected Provider Skill preserves this vocabulary while it applies its native
authority, storage, mutation, recovery, and reporting rules.

This skill defines no provider selection or provider operation. Applicable project guidance
selects exactly one management provider. The selected Provider Skill owns every provider read
and mutation and must not fall back to a sibling provider or a shadow record.

## Work Item Identity

- Treat Work Item ID as one opaque, stable identifier owned and resolved by the selected
  provider.
- Pass Work Item ID unchanged through inventory, transition, reconciliation, recovery, and
  reporting. Generic consumers must not parse provider paths, repository identities, issue
  numbers, keys, or URLs from it.
- Treat a provider path or URL as diagnostic location evidence. Moving, closing, reopening, or
  archiving a provider-native storage object does not create a new logical Work Item ID.
- Keep the lifecycle state stored in the Work-item content authoritative. Runtime task state, conversation titles, branches,
  commits, pull requests, merge requests, and claim records are supporting evidence only.

## Lifecycle Definitions

Use one canonical lifecycle vocabulary across providers:

- READY: The item is authorized, complete enough to dispatch, and has no unmet prerequisite.
- STARTING: The item has a durable dispatch reservation and awaits accepted execution ownership.
- RUNNING: The selected Persistence manager stores accepted execution ownership and current execution evidence.
- WAITING: Valid required Work Item predecessors remain unfinished. The item is not eligible for
  dispatch and does not consume active capacity or participate in retry accounting.
  Coordinate Work Items owns provider-neutral dependency resolution.
- STALLED: Progress has stopped, but the exact cause or unblock condition remains unknown.
- BLOCKED: A known preventing cause has an owner, evidence, and an observable unblock condition.
- USER_ACTION_REQUIRED: One genuine user decision, authority grant, value judgment, or user-held
  fact is required.
- HOLDING: Authorized direction intentionally defers the item without an immediate user question.
- AWAITING_REVIEW: Verified feature-branch publication exists, but review, checks, merge, or main
  observation remains incomplete.
- AWAITING_ACCEPTANCE: Verified delivery is durably recorded and awaits human disposition through
  a provider that exposes delivery acceptance. It does not consume active capacity and satisfies ordinary delivery prerequisites. An explicitly required human acceptance needs provider evidence of that decision.
- COMPLETED: Delivery is terminally successful. For a provider that exposes delivery acceptance,
  Completed means a human explicitly accepted the verified delivery. For other providers,
  Completed retains the provider's existing terminal-success meaning.
- ACCEPTED: A legacy compatibility state that some providers may still read as explicit human
  acceptance. Do not write Accepted for a new disposition; capable providers write Completed.
  Preserve historical Accepted and Completed records without inventing or rewriting a decision.
- FAILED: Delivery ended without satisfying completion and the selected Persistence manager stores terminal failure
  evidence.
- ABANDONED: Authorized direction ends the work without delivery and preserves terminal evidence.

Do not infer a canonical lifecycle solely from a provider-native open or closed value. Do not
infer completion from silence, a stopped task, a clean worktree, a commit, publication, approval,
or merge evidence alone.

## Result Vocabulary

Return results with these meanings:

- READY: The requested management procedure completed and its provider result was read back or
  otherwise verified.
- BLOCKED: The procedure cannot continue safely. Return the provider, Work Item ID when known,
  failed boundary, observed state, preserved evidence, blocker owner, and next authorized action.
- AWAITING_REVIEW: Completion remains nonterminal for the same feature-branch delivery identity.
  Preserve its accepted commit, publication, review, check, merge, and recovery evidence.
- COMPLETED, FAILED, and ABANDONED: These are terminal Work-item lifecycle outcomes. Return one
  only after the selected provider durably records and verifies that state.
- AWAITING_ACCEPTANCE: This is a verified-delivery lifecycle outcome available only from a
  provider that exposes delivery acceptance. Return it only after the selected provider durably
  records the delivery binding and verifies the active Awaiting acceptance state.
- ACCEPTED: This is a read-only legacy compatibility outcome. Do not request it for a new
  disposition.

Keep procedure success distinct from lifecycle READY. A successful transition can return result
READY while the Work-item lifecycle is STARTING, RUNNING, WAITING, STALLED, BLOCKED,
USER_ACTION_REQUIRED, HOLDING, or AWAITING_REVIEW.

Every result identifies the selected provider, requested procedure, Work Item ID when known,
observed canonical lifecycle, provider-native state or location evidence when applicable,
authorized mutations, verification evidence, and next action. An unsupported selected provider
returns BLOCKED with truthful zero-mutation evidence and no fallback.

## Inventory Work Items

Read the selected provider's authoritative collection. Resolve requested filters and identities
through that provider, map observed records to the canonical lifecycle and shared result fields,
and report invalid, duplicate, ambiguous, or provider-mismatched records without guessing.

## Transition Work Item

Apply one caller-authorized lifecycle transition to the exact Work Item ID. Verify the current
provider state permits the transition, preserve unrelated provider data, record the required
identity and lifecycle evidence, and read the durable provider result back before returning.
Never combine two lifecycle transitions into one inferred operation.

## Reconcile Work Item Completion

Keep Commit delivery separate from human acceptance. After the selected completion process
returns disposition READY, record its required review, checks, delivery, merge when applicable,
main observation, and triggered resource-coordination evidence. When the selected provider
exposes delivery acceptance, record lifecycle Awaiting acceptance with the provider's required
delivery binding. Otherwise, use the provider's existing terminal Completed behavior and do not
request an unavailable acceptance action. Read the provider result back before returning the
observed lifecycle. If this delivery update fails, preserve the Commit evidence and reconcile only
the pending provider operation. A later explicit acceptance records Completed only through a
supported provider operation; this interface does not infer or manufacture it. Accepted remains
readable legacy history, not a new transition target.

## Recover Work Item

Reconcile ambiguous, partial, interrupted, stale, or contradictory provider state from observed
provider and immutable delivery evidence. Do not repeat an ambiguous mutation. Preserve the same
Work Item ID and delivery identity, retry only a missing authorized operation, and return BLOCKED
when safe reconciliation cannot continue.

## Report Work Items

Return the selected provider, opaque Work Item ID, observed canonical lifecycle, provider-native
state and diagnostic location when applicable, ownership, dependencies, delivery and recovery
evidence, verified mutations, next runnable action, and any blocker or reconciliation requirement.
Report Awaiting acceptance as verified delivery pending disposition only when the provider
exposes delivery acceptance. Report Completed as terminal success, distinguishing explicit
acceptance when the selected provider stores it. Report Accepted only as legacy compatibility history,
and preserve historical provider-native completion without inventing a later decision.

## Provider Realization Contract

Every manage-work-items-* Provider Skill must expose the five public procedure headings in this
Interface Skill and preserve every shared member meaning. A provider may add native fields,
authority rules, supported operations, or stricter evidence requirements. It must not redefine a
shared lifecycle state, parse another provider's identity, select Persistence, or fall back to a
sibling provider.
