---
name: route-documentation-work
description: Use when creating or revising software project documentation, choosing a methodology template, or routing setup, reverse engineering, code wiki, or page verification work.
metadata:
  category: documentation-methodology
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: c642e4b8-9f9c-4c7b-8030-665a9143ba4b
Created-UTC: 2026-07-08T02:35:04Z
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

# Route Documentation Work

Choose the smallest source-backed artifact, then load its creation and review routes at their respective stages.

## Installation Skill Delivery

Before installing native agents, offer inline or by-reference core skill delivery (default by-reference). Generated agent bytes, agent-generation-manifest.json and installed-agent ownership metadata must agree. Project setup reads that choice. Select folder technology skill delivery separately (also default by-reference).

Conceptual agents name only required or conditional technology-agnostic core skills. At setup, Project Configurator detects technology skills from repository evidence, obtains user confirmation and records the selections in PROJECT.yaml. Applicable root or nested AGENTS.md references the selected skills. Ordinary tasks consume that guidance without rerunning detection.

## Required Companion Skills

See Artifact Creation Routes for artifact-specific skills. Additional routes:

- First-time setup: bootstrap-project-documentation. Existing codebase to documentation set: reverse-engineer-project-documentation.
- Bundle skills, agents, generated data or adapters and design pages: maintain-methodology-documentation.
- File-backed work item: create-work-item-file with file-work-item-template.md.
- Wiki creation, maintenance and validation: project-wiki. Code synchronization, Related Code and Related Tests: code-project-wiki.
- Wiki questions: project-wiki-query. Sourced raw research: project-wiki-research. Topic editing and verification: project-wiki-topic-write and project-wiki-topic-verify.

## Loading Discipline

Load only the skills needed for the current job. Select by outcome, existing artifact and sources. Generated conceptual-agent conditions guide judgment. Clarify only when evidence cannot distinguish materially different results. For normal creation, load this router, exactly one creation skill and necessary source-domain skills. Load the matching reviewer when the artifact is ready. Use verify-documentation-page for custom, mixed or unknown artifacts, or when the reviewer requires it.

Do not reread a skill through MCP if the harness preloaded its complete content. Use mcp-agent-ops to fetch remaining selected skills in one skill_load call, then required resources in one skill_resource_load call after reading the instructions. Fall back to harness-native loading or installed packages only for absent tools or pre-dispatch startup/connection failures. Never bypass a structured rejection (path, root, authorization, input policy or other). The returned revision and digests identify supplied bytes. The harness/evaluator owns context insertion and digest-bound load evidence. Neither proves model retention or compliance.

## Shared Page Contract

Use the shared contract for docs/wiki topics and methodology templates. It does not apply to terminology.md. The base terminology-standard skill owns its format and terminology-standard-update owns its creation and mutation.

When the user, target file type, runtime schema, existing document, or surrounding documentation indicates a specific structure or format, preserve that structure. Verify sources, links, steady-state prose and completeness within it. Design HTML, README files, runtime profiles, generated data and native agent definitions acquire the shared contract only on explicit conversion to a methodology artifact or wiki-compatible page.

Pages that use the shared page contract start with these sections:

- Current Understanding
- Authoritative Sources
- Related Code
- Related Tests
- Related Backlog Items
- Related Wiki Pages
- Open Questions
- Maintenance Notes

Functional specifications, architecture documents, high-level designs, and module designs are page subclasses. They keep the shared sections first, then append the specialized sections from their matching template.

## Design Artifact Identity And Authority

Architecture and high-level design are different artifact types. Never give an architecture artifact an HLD path, prefix, identifier, or authority role merely because the repository taxonomy has no architecture category. Resolve placement through organise-project-files before writing. When the project taxonomy has no architecture category, Project Organiser extends the taxonomy with a distinct architecture category before the artifact is created; the author does not fall back to the HLD category.

Keep durable design authority directional: architecture constrains child high-level designs, and each high-level design constrains its child component or module designs. Child artifacts reference their parent. An architecture must not depend on a child HLD for its own normative authority, and parent and child artifacts must not form circular authority references. Existing-implementation reverse engineering may gather evidence bottom up, but that evidence-gathering order does not invert the accepted artifact authority direction.

Distinguish two architecture concepts that may share one directory:

- Durable Markdown system authority uses the project taxonomy's architecture category and naming convention, such as docs/architecture/ARC-NNN-slug.md.
- Generated or phase-specific structured architecture output uses the fixed YAML filename and lifecycle declared by its owning workflow, such as docs/architecture/architecture-design.yaml.

Do not treat a fixed structured workflow output as the canonical Markdown architecture artifact or derive its identifier, owner, review route, or lifecycle from the durable architecture category.

## Design Brief And Contract Authority

For architecture, HLD and module design, place a Design Brief inside the target artifact before specialized detail. Six short entries or a compact table cover:

- Requirements and explicit non-goals.
- Representative success, boundary and failure scenarios.
- The operation or explicit non-goal resolving each scenario.
- Responsibilities, consumers, ownership and authority.
- Existing capabilities and infrastructure versus justified new work.
- Material assumptions and undecided issues, owners and blocking effects.

Reference one authoritative definition per normative contract from its owning section or source. Summaries and examples may point to it. The brief adds no artifact, approval or review stage. Six concerns suffice at every scale. Use richer ledgers only for traceability or material complexity. review-structured-artifact owns substantiality.

## Artifact Creation Routes

Choose the smallest sufficient document. Each row gives its purpose, creation skill, template and reviewer.

| Artifact and outcome | Creation | Template | Review |
| --- | --- | --- | --- |
| Wiki methodology artifact for durable synthesis, navigation, ownership, defects, decisions, glossary or recurring knowledge | project-wiki-create | project-wiki-template.md | project-wiki-review |
| PROJECT.yaml for agent/skill setup, ordered project-level skill extensions, root/nested AGENTS.md references, definition-owned skillsets, folder routing, validation evidence, proprietary notes or customer-safe fictitious examples | create-project-configuration | project-template.yaml | verify-documentation-page |
| Functional specification for user or route behavior, actor workflows, acceptance, permissions, status, operational affordances or errors | create-functional-spec | functional-spec-template.md | review-functional-spec |
| Architecture for project-wide boundaries, technology, shared rules, layers, persistence, security, privacy, observability or UI composition | create-architecture | architecture-template.md | review-architecture |
| High-level design for a subsystem, feature family, system slice, integration or multi-module plan | create-high-level-design | high-level-design-template.md | review-high-level-design |
| Module design for one module, service, class, task, utility, UI component or scoped feature | create-module-design | module-design-template.md | review-module-design |
| Unit test plan for scenarios, boundary doubles, failures and coverage before or alongside implementation | create-unit-test-plan | unit-test-plan-template.md | review-unit-test-plan |

Terminology Standard artifact: use terminology-standard-update for terminology.md and terminology-standard-review for conformance. It has no reusable template. Default to project terminology. Use shared user language only on explicit selection. For ordinary source-linked docs/wiki topics, use project-wiki-topic-write. For a source-derived documentation set, use reverse-engineer-project-documentation.

## Planned Technical Decision Ownership

Dev Architect selects material technical choices in planned architecture and HLD for technical soundness, implementability, requirements traceability, reuse and proportionality. Dev Documentation Writer owns source use, structure, template and prose, and applies the accepted choice. Dev Artifact Reviewer independently reviews the finished artifact. Documenting existing implementation requires no new decision gate. Block downstream planning on unresolved material choices until Dev Architect accepts a bounded decision or the user confirms a technically justified larger scale through Dev Orchestrator.

## Template Assets

Use the matching asset under skills/route-documentation-work/assets/templates. Read a staged template directly. Otherwise apply the loading rules above to retrieve it with skill_resource_load. The file work-item template covers provider metadata, work packages, technical Open Questions, optional user-action gates and series links. Copy only the selected template into the target documentation location. Replace every TODO instruction with supported content. Distribute reusable project-local templates only when requested.

## Workflow

Inspect source and test roots, documentation, procedures, backlog, build commands and worktree status. Select the format, path and route above. Before copying an architecture, HLD or module template, resolve its exact taxonomy category, path, identifier prefix and parent-child authority direction. Stop if levels share identity or authority. Keep applicable sections, replace TODOs with project-specific evidence, write steady-state prose except in historical sections, and link each dependency where used.

Presentation rules:

1. Do not pack a sequence or enumeration into a long paragraph. Treat three or more distinct steps or items in one paragraph as a list-structure trigger. Introduce the group with a short sentence, use a numbered list for ordered steps and a bulleted list for unordered items, and keep one coherent step or item in each entry.
2. Add Mermaid diagrams from objective relationship triggers. Whenever a section describes two or more ordered actions or phases, or any handoff, branch, retry, recovery path, state transition, startup or shutdown dependency, or dependent implementation phase, include an appropriate sequence, state, or flow diagram; prose, numbered lists, and tables may add constraints but must not carry the complete sequence alone. Add a structural diagram when a section defines a non-tabular topology: one node connects to two or more other nodes, a dependency or ownership path spans three or more nodes, a cycle exists, containment spans two or more levels, or an edge crosses a system, trust, or runtime boundary. Use sequence diagrams for ordered exchanges across actors or components, state diagrams for named states and transitions, and flowcharts for branches, recovery paths, ordered phases, and structural associations.
3. When a document names three or more repository paths that share a prefix, or paths spanning two or more folders, present their placement as trees. Use one fenced text tree for a coherent repository or module layout. When one whole tree would become a large blob or different components need separate metadata, split it into named subsections by component or ownership area; put one small fenced text tree in each subsection and place its metadata immediately after the tree. Use complete repository-relative root segments, show files beneath their owning folders, and annotate leaves briefly when ownership is not obvious. Do not place multiline trees inside Markdown table cells, and do not use HTML breaks or nonbreaking-space entities to simulate them because renderers may escape that markup. Do not repeat the common prefix in a long bullet list or create one table row per full path. The path tree is the preferred representation of filesystem containment; do not duplicate it as Mermaid unless logical ownership differs from folder containment. Machine-readable configuration schemas keep their required path arrays; use the tree rule for the human-readable documents produced from them.

## Verification

- Review the selected format using its routed reviewer. Use the shared page contract only when the selected artifact type requires it. Check the six-concern Design Brief and single contract authority where applicable. Check for unintended TODOs and name related source and tests, or record Not yet identified.
- Run project wiki status and lint when docs/wiki exists. For changed topics, check OKF and the project-wiki verifier checklist.
- Validate changed skills. On bundle skill rename or deletion, sweep the source repository for the old skill id across skill sources and companion lists, Codex metadata, conceptual agent definitions, dispatch profiles, aggregate workflow examples, design, scripts and tests. On name or description changes, run scripts/openai_metadata.py skills to refresh interface metadata while preserving hand-authored policy and dependencies.
- Run the target build after code, imports, generated artifacts or project metadata change. Do not copy this bundle's skills or generated native agent definitions into user-home runtime folders during maintenance or ordinary use. Use repository sources and generated adapters in place. Run the installer only for an explicitly requested deployment with caller-supplied target directories.

Do not send private, proprietary, sensitive, PII, or company-internal material to an external service unless the user explicitly authorizes it.
