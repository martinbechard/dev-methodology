---
name: create-high-level-design
description: Use when creating or substantially rewriting a high-level design artifact from the route-documentation-work high-level-design-template asset, including subsystem scope, parent architecture, data anchors, constituent components, interaction model, lifecycle, contracts, configuration, implementation order, invariants, and verification.
metadata:
  category: artifact-creation
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: a39d0e32-12d4-481c-8ac9-f3c6f0e0928a
Created-UTC: 2026-07-09T15:36:02Z
Creating-Agent: historical-unknown
Runtime: historical-unknown
Dispatched-Model: historical-unknown
Reasoning-Effort: historical-unknown
Task-ID: historical-unknown
Artifact-ID-Evidence: migration-assigned
Created-UTC-Evidence: git-derived
Creating-Agent-Evidence: historical-unknown
Runtime-Evidence: historical-unknown
Dispatched-Model-Evidence: historical-unknown
Reasoning-Effort-Evidence: historical-unknown
Task-ID-Evidence: historical-unknown
-->

# Create High-Level Design

Design one subsystem, feature family, integration path or multi-module plan. Route whole-system boundaries, layers, technology and cross-cutting decisions to create-architecture, single units to create-module-design and source reconstruction to reverse-engineer-project-documentation.

## Authority and scope

Use skills/route-documentation-work/assets/templates/high-level-design-template.md throughout. Copy only for a local editable artifact. Select one mode. Record the authoritative input set, source-precedence rule and source-category inventory with durable evidence or Not yet identified per category.

- PLANNED_DEVELOPMENT: accepted functional specifications, architecture, decisions, backlog requirements, project configuration and technology guidance. Module designs, code and tests may be absent. Conventions, names and defaults establish no requirements.
- EXISTING_IMPLEMENTATION: accepted module designs, executable source, tests, procedures, runtime evidence, runtime configuration and accepted project configuration. In the current reverse-engineering pass, architecture, specifications and wiki pages are intentionally created later. Retain Parent Architecture with Not yet identified and the later owning pass when absent.
- MIXED_CHANGE: attribute current and intended behavior to their respective authorities.

To avoid chaos at the next level of detail, align names, patterns, boundaries, dependencies, contracts, seams and implementation order with requirements and parent architecture. Label each gap resolved by a justified HLD proposition with its basis, necessity and decision owner.

Dev Architect selects or reviews material planned boundary, component, interaction, contract, dependency and implementation-order choices against requirements, constraints, repository evidence or explicit assumptions. Compare larger proposals to the smallest viable approach; correct unjustified scope. Before accepting justified expansion, obtain user confirmation through Dev Orchestrator with the smaller alternative, added scope and practical cost difference. The initial request alone cannot approve expansion. Dev Documentation Writer owns sources, structure, template and prose; Dev Artifact Reviewer independently reviews the result.

## Reconcile before drafting

1. Search allowed sources for each exact method, route, command, event, or job identity and synonyms. In the operation-and-obligation inventory give each exact route variant or supporting UI action, lookup, user/runtime operation, scheduled/privileged task, external effect, cache/derived-state effect and source question a row. An abstract operation group may summarize only closed rows. Record source, claim mode, actor/trigger/schedule, selector/predicate, transition, status/error, configuration, default, lifetime or timing, effects, verification and accountable role. For unknown ownership name the needed role and escalation path.
2. Reconcile Requirements Coverage one-to-one with those rows. Classify each applicable requirement DEFINED, OPEN, or OUT_OF_SCOPE and CURRENT_BEHAVIOR, CURRENT_LIMITATION, INTENDED_BEHAVIOR, PROPOSED_CHANGE or OPEN_QUESTION. Trace rows to components, contracts, interactions, transitions, errors and verification; source questions stay OPEN and OPEN_QUESTION.
3. Build a boundary-edge inventory of callers/callees and producers/consumers across architecture, components, interactions, lifecycle, data shapes, configuration, error translation, token issuance, schedules and caches. Map all edges to Cross-Module Contract Reconciliation, privileged/sensitive edges also to Critical Trust And Identity Boundaries. Give each anonymous, authenticated, administrator, service, or background actor a separate applicable, denied, equivalent or out-of-scope row for each protected operation family.
4. At every producer-consumer boundary specify assets/entry points, actor and authentication source, authorization, ownership, tenancy, and data filtering, selector and mismatch behavior, payload and response disclosure, state owner and transition, validation owner, transaction or asynchronous boundary, error timing and sensitive-data handling. Preserve each specific operation exception ahead of general guidance and distinguish current limitations from targets. Missing or conflicting high-impact identity, security, persistence, public response, state or failure timing is a blocking open question for dependent implementation.
5. Precise artifact placement requires an artifact-placement ledger for every planned component, contract, type, adapter, source, test, configuration, migration, generated file and resource. Reconcile complete repository-relative paths, complete package or module names, roots, directory mapping and test mirroring. Reject ASCII or Unicode ellipsis, wildcards, omitted directories, abbreviated packages and TBD. Propose missing roots/packages with basis, necessity and decision owner. Link existing constituent designs; name the exact proposed document and all governed paths for missing designs.

## Draft and verify

Follow the template with shared page sections first. Replace every TODO instruction with supported content, labeled inference, justified proposition or open question. Use steady-state wording except for a change plan. Record Not yet identified for missing code, tests, backlog or wiki links.

Use a Mermaid diagram whenever a section describes an ordered sequence, including dependent implementation steps. Prose and tables must not carry the complete sequence alone. Use sequence diagrams for exchanges, state diagrams for named transitions and flowcharts for branches or phases. Check that no lifecycle or implementation sequence remains a dense text blob. Diagram nonsequential relationships if a node connects to two or more others, a path spans three or more nodes, a cycle exists, containment spans two or more levels or an edge crosses a subsystem, trust or runtime boundary.

Resolve links from the installed documentation path; cite durable authorities and exclude transient assembly or control files. Check every claim against evidence or an open question and reconcile ledgers for omitted edges, actors, obligations, placement, conflicts and blocked work. Map accepted exact validation commands to the components, operations, boundaries or risks they verify.

For both decisions, skip any leading retained explanatory note or notes. Start Documentation Acceptance with ACCEPTED or BLOCKED for accurate, complete current-pass evidence and accepted prerequisites. Start Implementation Readiness with READY or BLOCKED for downstream work. Recorded defects, open decisions, missing intended contracts and current limitations can permit documentation acceptance while blocking implementation.

Check TODOs and links. Apply review-high-level-design, then verify-documentation-page with artifact, evidence and completed checklist when required. Run project wiki status and lint when docs/wiki exists and the artifact lives in or links from docs/wiki.

Do not send private, proprietary, sensitive, PII, or company-internal material to an external service unless the user explicitly authorizes it.
