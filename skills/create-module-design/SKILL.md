---
name: create-module-design
description: Use when creating or substantially rewriting a module design artifact from the route-documentation-work module-design-template asset, including runtime path, parent context, responsibilities, callers, dependencies, public contracts, internal state, processing rules, invariants, configuration, external interfaces, UI behavior, error handling, and verification.
metadata:
  category: artifact-creation
---

# Create Module Design

Design one implementation unit. Route multiple modules to create-high-level-design, project-wide decisions to create-architecture and bulk reconstruction to reverse-engineer-project-documentation.

## Authority and placement

Use skills/route-documentation-work/assets/templates/module-design-template.md throughout. Copy only for a local editable artifact. Select one mode. Record the authoritative input set, source-precedence rule and source-category inventory. For each permitted category cite durable evidence or state Not yet identified.

- PLANNED_DEVELOPMENT: accepted specifications, architecture, owning HLD, decisions, backlog requirements, project configuration and technology guidance. Conventions, names and generated defaults establish no requirements.
- EXISTING_IMPLEMENTATION: accepted project configuration, repository inventory, migrations, executable source, imports, callers, dependencies, exports, runtime configuration, tests, procedures and runtime evidence. In the current reverse-engineering pass, HLDs, architecture, specifications and wiki pages are intentionally created later and may be absent without blocking documentation acceptance.
- MIXED_CHANGE: attribute existing and intended behavior to their respective authorities.

To avoid chaos in implementation, build an implementation-placement and symbol ledger for all owned source, tests, configuration, resources, migrations, generated artifacts, fixtures and scripts. Under Runtime Path give the project-relative entry point, complete repository-relative paths and complete package or module names. Specify responsibilities, symbols, signatures, field types/requiredness, result variants, algorithms, concurrency, transactions, configuration keys/defaults, logging and exact tests. Reject ASCII or Unicode ellipsis, wildcards, missing directories, abbreviated namespaces, TBD and placeholder types. Verify dependency paths against source or accepted planned types; preserve parent placement. Resolve internal gaps with a labeled justified module proposition (basis, necessity, decision owner). Upstream actors and shared contracts need upstream authority.

## Reconcile before drafting

1. Copy the assignment and owning-HLD component description into Requirements Coverage. Map each scope-bearing qualifier to requirement, contract, processing, state, error and verification. Classify each DEFINED, OPEN, or OUT_OF_SCOPE and CURRENT_BEHAVIOR, CURRENT_LIMITATION, INTENDED_BEHAVIOR, PROPOSED_CHANGE or OPEN_QUESTION. Carry each applicable owning-HLD open question into coverage, Open Questions, affected contracts/phases and readiness, with classification, accountable role and downstream effect. A blocking open question stops dependent implementation.
2. Build the Public Contracts operation-contract ledger per public operation. Search permitted sources by name, route, responsibility and synonyms. Bind the most specific accepted wording and authority for each facet to its exact operation identity. Apply the template's qualifier and facet checks, including field-level input constraints, requiredness, disclosure, validation, effect initiator, submission owner, delivery and completion. Preserve limitations, exceptions and intended targets.
3. Within source precedence, prefer the specific operation over general guidance. Combine compatible accepted inputs for that operation; neither a sibling contract nor a catalog type proves the operation uses it. Preserve partial specificity: retain the exact level of specificity for selectors and shapes, leaving only unknown facets OPEN. Apply the separate Public Contracts checks for list or query operations. Record conflicts, block high-impact ones and separate actual defects from safer targets.
4. For each route, event, command, job, UI guard, protected operation or sensitive flow complete Trust And Identity Boundaries and Public Contracts, including identity selector and mismatch behavior, validation owner, response and disclosure shape, state owner and transition, transaction or asynchronous boundary, failure timing, logging and sensitive-data handling. Keep the security outcome separate from its implementation mechanism. Labels like public projection do not prove anonymous access. Leave access OPEN without operation-specific evidence. For sensitive inputs use the template's write-only checks; mark unsupported facets OPEN, specify hashing/encryption owner and prohibit logging.
5. Complete External And Asynchronous Effect Phases as a phase ledger per effect, using each evidenced phase and every column. Place executor acceptance or rejection before any work assigned to it. Earlier construction, rendering, persistence or sending needs explicit assignment to the initiator or submitter. Do not merge executor rejection with sender/provider rejection, invent a provider-delivery phase or prescribe an unsupported transaction or construction mechanism. Use the same sequence in contracts, diagrams, processing, invariants, errors and tests.
6. Separate returned or emitted value, persistent/reactive mutation, cache creation, invalidation, cache replacement or retention, and subscriber effects. A fallback emission cannot establish mutation. Record evidenced stale state and retained failed sources. Trace nested causes, wrapper fallbacks, build lifecycle, validation differences, retries, logs, rollback and user-visible failures. In existing or mixed mode verify every claimed test is discovered and exercises its branch. Identify dormant fixtures, helpers, manual commands and proposed tests as coverage gaps.

## Draft and verify

Replace every TODO instruction with evidence, justified proposition, labeled inference or open question. Use steady-state wording except for a change plan. Treat every level-two heading in the template as mandatory. Preserve the heading text and order exactly, including shared page sections first and inapplicable sections with reasons.

Cite durable authorities for individual claims; include non-owned callers, dependencies, schemas, security, error adapters, configuration, procedures, tests and parent documents in Authoritative Sources. Resolve links from the installed documentation path. Exclude transient assembly or control files. Use Not yet identified for missing related code, tests, backlog, wiki or other durable evidence.

Diagram two or more ordered actions or phases, or any branch, retry, error path, state transition, external handoff or asynchronous phase transition. Use Mermaid sequences for exchanges, states for named transitions and flowcharts for decisions, recovery or phases. An atomic action or one-row synchronous effect may omit its diagram only when it has no branch, retry, error path, state transition, external handoff or asynchronous phase transition.

Before semantic review compare all ordered level-two headings to the template, rejecting missing, renamed, merged, duplicated or reordered sections. For both decisions, skip any leading retained explanatory note or notes. Start Documentation Acceptance with ACCEPTED or BLOCKED for complete current-pass evidence; start Implementation Readiness with READY or BLOCKED for downstream contracts. Documented defects, missing behavior or unresolved decisions may permit ACCEPTED while implementation is BLOCKED. Correct prefix or structure mismatches first.

Audit ledgers, evidence, decisions, diagrams, links and remaining TODOs. Apply review-module-design, then verify-documentation-page with artifact, evidence and completed checklist when required. Run project wiki status and lint when docs/wiki exists and the artifact lives in or links from docs/wiki.

Do not send private, proprietary, sensitive, PII, or company-internal material to an external service unless the user explicitly authorizes it.
