---
name: reverse-engineer-project-documentation
description: Use when deriving a complete source-backed documentation hierarchy from an existing codebase, including exhaustive module coverage, subsystem designs, architecture, functional behavior, and wiki navigation.
metadata:
  category: documentation-methodology
---

# Reverse Engineer Project Documentation

## Coverage and mode

Whole-repository reverse engineering is exhaustive unless the user narrows scope. Inventory every tracked path at the frozen baseline plus meaningful untracked source and configuration. Give each exactly one owner, manifest row and classification: IN_SCOPE, GENERATED, VENDORED, FIXTURE_ONLY, SETUP_ARTIFACT or USER_EXCLUDED. Justify each exception with its generator, owner, fixture purpose, setup contract or explicit exclusion. The path ledger and coverage manifest must reconcile mechanically in both directions. Higher-level synthesis never substitutes for missing lower-level coverage.

## Pass -1: Project Configuration

Inspect Git, manifests, guidance, existing docs and source/test roots. Use create-project-configuration for the single root PROJECT.yaml and detect-technology-skills once during setup. Generate root and necessary nested guidance with folder routes, availability, no-variant scopes, fallback and validation evidence. Writers and reviewers use accepted routes, including documented fallback. Require independent review, matching routes and available required skills.

Read documentation_mode.selected from accepted configuration. Persist hybrid-specifications-and-wiki for full documentation: structured designs/specifications own detail, README and wiki navigate and synthesize. Migrate a legacy missing mode through create-project-configuration before Pass 1. Infer hybrid only from existing structured roots plus docs/wiki, or bootstrap establishing both. Otherwise obtain the project selection. Block on unsupported or unresolved mode.

## Evidence and review

Resolve conflicts in order: executable source, migrations, schemas and build configuration; tests and retained runtime evidence; generated metadata and public interfaces; accepted lower-level designs; existing summaries, README and wiki. A test establishes intended or exercised behavior; retain uncertainty about current execution.

Review against source evidence, accepted prerequisite layers, and current-pass requirements. A layer intentionally created by a later reverse-engineering pass is never a prerequisite. Documentation acceptance and downstream implementation readiness are separate decisions. Accept accurate evidence of defects, unimplemented behavior, open decisions and readiness limitations. Mark affected implementation BLOCKED when unsafe. Block documentation only on missing accepted prerequisites, insufficient evidence, unresolved current-pass findings or unavailable mandatory dependencies. Use a fresh independent reviewer for each artifact, correct findings and repeat until accepted or blocked.

## Pass 0: Repository Orientation

Freeze commit and exact path inventory. Identify source, tests, resources, migrations, UI, build, CI, deployment, operations and docs. Record evidenced languages, frameworks, storage, security, interfaces, generators, wrappers and supported commands. Partition runtime and operational responsibilities. For each manifest row name authority, entrypoints/contracts, tests, planned module design and owned-path count. Record explicit exclusions and block unresolved ownership.

## Code Discovery Tools

Use rg or rg --files for discovery. Use a routed structure-aware search tool when discovery depends on syntax, nesting, imports, exports, callers, route declarations, component shapes, async flow, error handling, or test structure. Confirm an optional search tool is available before using it. If it is unavailable, continue with text search, repository file walking, and direct source reading. Do not treat structural matches as documentation evidence until the matched code has been read.

Gate on exact baseline/ledger equality, unique nonblank owners, justified exclusions and an assigned design for every in-scope responsibility, including data, assets, security, configuration and tooling.

## Pass 1: Module Designs

Use create-module-design and review-module-design for each manifest responsibility, regardless of directory boundaries. Cover responsibility, scope/non-goals, authoritative paths, callers, dependencies/interfaces, data/state/lifecycle/invariants, security/authorization/validation, failures, configuration/operations, control and data flow, tests, verification gaps and open questions. Require exactly one accepted design per row with owned paths or justified cross-cutting scope. Reconcile counts after boundary corrections.

## Pass 2: High-Level Designs

Use create-high-level-design and review-high-level-design for each coherent subsystem. Every accepted module appears in an accepted HLD or has documented cross-cutting placement. Explain overlapping ownership and reconcile membership to the manifest. Use accepted modules and confirm cross-module relationships against source where necessary. Cover scope/non-goals/parent, constituents, sequencing, data and state ownership, invariants, trust, configuration/operations, error propagation and split outcomes, change order and verification.

## Pass 3: Architecture

Use create-architecture and review-architecture. Place every accepted HLD in the system architecture. Reconcile boundaries, tiers, deployment, trust/identity, persistence, external interfaces, shared runtime rules, observability, privacy, operations, verification, constraints and decisions against lower-level evidence. Preserve disagreements and gaps.

## Pass 4: Functional Specifications

Use create-functional-spec and review-functional-spec per observable workflow family. Map every actor/operator workflow, route, job, script, operation and deployment interface to an accepted specification. Cover permissions, entry conditions/triggers, normal/alternate/failure/recovery paths, routes, inputs/outputs, status, visible and persisted state, security/privacy, asynchronous and operational outcomes, acceptance criteria, evidence, defects and uncertainty. Reconcile claims to source and accepted designs.

## Pass 5: README And Wiki Integration

After the lower levels pass in hybrid-specifications-and-wiki mode, update README with project shape, supported setup/build/test/run commands and documentation entry points. Apply these wiki handoffs:

1. Invoke project-wiki to initialize docs/wiki when absent. Required inputs are the repository root, accepted PROJECT.yaml, accepted wiki setup recommendation, structured artifact locations, source authority, ownership and guidance. Owned outputs are the initialized docs/wiki root, required pages, schema, topic index, glossary, decisions, defects, log, approved operational folders and setup guidance. Completion evidence is the exact created or changed wiki page list, status, lint, applicable OKF and commit status or reason for leaving uncommitted.
2. For a new or substantially rewritten methodology artifact, invoke project-wiki-create with accepted configuration, wiki root, source authority, structured artifact locations and maintenance rules. It defines structure, required pages, authority, ownership and maintenance. Require project-wiki-review, verify-documentation-page, wiki status, lint and applicable OKF.
3. Invoke project-wiki-topic-write for main pages, hubs, indexes and durable leaves. Required inputs are the repository root, bounded page scope, accepted artifacts and sources, navigation, findings and correction cap. Obtain concise pages, hubs, topic/glossary/decision/defect links and maintenance history; require page inventory, leaf decisions, verifier verdicts, correction count, lint and OKF.
4. Invoke project-wiki-review on each created or substantially rewritten methodology or shared contract. Supply artifact, applicable template, accepted specifications, source evidence, related pages and guidance. Require the adjacent completed checklist, resolved findings, passing assessment and verify-documentation-page.
5. Invoke project-wiki-topic-verify in a fresh read-only context for every changed topic set. Required inputs are the repository root, exact page list, relevant authoritative evidence and lint output. Require VERDICT: GOOD, passing lint and applicable OKF. For VERDICT: NEEDS_CORRECTION return actionable findings to project-wiki-topic-write.

Structured artifacts own specification detail. Wiki pages own synthesis and discovery. Assign non-overlapping page writes and link every accepted structured artifact. Link architecture, HLDs, modules, specifications, manifests, source, tests, defects, decisions, glossary and open questions from appropriate pages. Keep experimental or unaccepted artifacts outside accepted trees. Preserve source priority, page ownership, leaf granularity and correction loops. Verify complete navigation, custom entry pages with verify-documentation-page, wiki status/lint/link/topic/OKF checks, and reconciled path, module, HLD, architecture and workflow mappings.

## Final Top-Down Semantic Reconciliation

After Pass 5 has produced the complete hierarchy, perform one supplemental top-down semantic reconciliation. Start with wiki and functional specifications, then reconcile architecture, then high-level designs, then module designs, and finally source. Verify that workflows, boundaries, terminology, decisions, known defects, implementation-readiness limitations, and links remain semantically consistent with the authoritative lower-level artifacts and source evidence.

This reconciliation supplements rather than replaces the bottom-up creation sequence, prerequisite gates, and independent current-pass reviews. Correction ownership follows source authority: correct source only when source behavior is itself being changed under separate authority; otherwise correct the lowest non-conforming documentation layer, propagate the correction upward through every dependent artifact and wiki link, and preserve accurate known defects or open decisions instead of rewriting them away. Send every corrected artifact through its owning fresh independent review again, then rerun the affected reconciliation edges.

Pass 5 plus a passing final reconciliation completes whole-repository reverse engineering. Any later experiment that generates code or documents from the accepted hierarchy is a separate project-owned evaluation and must not weaken or redefine this completion gate.

## Parallelization

Parallelize independent module or HLD groups after Pass 0 freezes ownership. Give each writer an explicit scope, accepted inputs, output path, and applicable technology routing. When resource coordination is enabled, use the project-selected policy to prevent overlap as writers mutate files.

Do not parallelize across an unmet dependency gate. Module review precedes HLD synthesis; HLD review precedes architecture; accepted implementation and design evidence precede functional synthesis; accepted lower levels precede wiki integration.

## Completion

Confirm every gate and fresh review, run required lint, schema, link and generated-document checks, and inspect TODOs, placeholders, broken links and unsupported claims. Report READY only when all pass. Otherwise name the exact coverage, dependency, review or verification blocker.
