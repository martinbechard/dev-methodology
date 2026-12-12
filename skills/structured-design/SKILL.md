---
name: structured-design
description: |
  Produces a structured Markdown design as response content, or authors or
  revises a design artifact when the task explicitly calls for file-backed
  design work. Use explicit item types such as GOAL, SUBGOAL, TASK,
  REQUIREMENT, ENTITY, MODULE, PROCESS, SCRIPT, COMMAND, PROMPT-MODULE,
  PROMPT-PAIR, FILE, RULE, and MODIFICATION. Use SYNOPSIS for the item's role,
  DECISION for a selected conclusion or course of action, EVIDENCE for
  observable support, UNCERTAINTY for material unresolved limits, and BECAUSE
  for concise justification. Do not request hidden reasoning. Use embedded IDs
  on root-level items when review or cross-reference matters.
metadata:
  category: development-practice
---

# Structured Design

Use typed, nested assertions for architecture, component or workflow design, prompt chains, implementation structure, plans and design clarification.

## Create Structured Design

Use design-response mode by default for “formulate”, “propose”, “explain” or “design” without an explicit artifact request. Return structured Markdown. Do not create a design file merely because design content was requested. Do not invent a filename or path for response-only design content.

Use artifact-authoring mode when the request explicitly asks to create, author, revise or maintain a design artifact. This includes updating an existing authoritative design document as part of authorized implementation. Respect file ownership and configured resource coordination. Use the requested path, an existing authoritative artifact, or the repository's placement mechanism. If these cannot resolve a path, report the placement blocker.

| Request | Result |
| --- | --- |
| Design an authentication system. | Return the design in the response. |
| Create docs/design/authentication.md. | Author the named file. |
| Update the existing component design while implementing this change. | Revise the authoritative design. |
| Create a design document. | Use the repository's file-placement mechanism rather than inventing a path. |

## Design scope

Root items identify what exists, is required, or must be done. Nest assertions about each item under it. Architecture explains and justifies the smallest system split, responsibilities, interactions, real boundaries and boundary-shaping technology choices. Use one component when sufficient and explicitly identify absent cross-component boundaries. Add infrastructure only for a demonstrated need. Include implementation detail only to explain a boundary or major tradeoff. Describe expertise in human terms without tool IDs or skill slugs.

Component design elaborates an accepted boundary. Explain and justify the whole workflow, inputs, outputs, transformations, dispatch, failure ownership, responsibilities, constraints, prompts, files, commands, modules, acceptance criteria and checks. Split independently changing processes or distinct contracts. Revising architecture requires explicit scope.

## Root-Level Item Types

Choose the fewest types that fit. Introduce a type only if the existing ones are insufficient.

- Planning and change: REQUIREMENT, GOAL, SUBGOAL, TASK, RULE, MODIFICATION.
- Structure and execution: ENTITY, MODULE, CLASS, FUNCTION, SCRIPT, PROCESS, COMMAND, PROMPT-MODULE, FILE.
- Nested when needed: FIELD, PROMPT-PAIR, PROMPT.

## Assertion Lines

Include only informative assertions. Use SYNOPSIS, DECISION, EVIDENCE, UNCERTAINTY and BECAUSE as defined below. Relationships and actions use CONTAINS, IMPORTS, USES, CALLS, INVOKES, REQUIRES-FILE, CHECKS-FILE, READS, WRITES, PRODUCES, VALIDATES, LAUNCHES, RESUMES, DEPENDS-ON, STATUS, GAP or SUPPORTS.

## Required Discipline

- `SYNOPSIS` states the item's role.
- `DECISION` states the selected conclusion, option, or course of action.
- `EVIDENCE` records observable support for its immediate parent.
- `UNCERTAINTY` records a material unresolved gap, assumption, or limit.
- `BECAUSE` must justify its immediate parent line only.
Use concise decisions, inspectable evidence (input, source, constraint, observation, test or result), and uncertainties with impact and a resolving action or evidence. Use these lines when a choice needs review. Do not request or expose hidden reasoning or private deliberation. Move misplaced justifications to their parent. Split assertions that need different reasons.

Write short, concrete, actionable sentences in plain English. Prefer established domain terms such as Git worktree. Define necessary terms and shorthand once, otherwise use the full name. Replace vague claims such as robust, seamless, optimize, leverage or enhance with specifics. Include finality, technical directives, constraints, definition of good and tests when applicable.

## Root-Level IDs

Give reviewable roots unique, stable embedded IDs such as **REQUIREMENT: REQ-1**. Preserve existing IDs on insertion. Retire deleted IDs permanently. Omit IDs on nested fields and assertions by default.

## Grouping And Formats

Nest each fact under its most specific owner. Omit CONTAINS when a nested block already expresses containment. Define a supporting skill once at its first prompt or execution step and reference it at later uses.

Prefer readable Markdown as authority. Use YAML only on explicit request or as a required companion. Preserve real section names as top-level keys, group by kind and retain IDs. A section name is never an item name. Add a generic type field only on explicit request. For example, Finality contains goals with id, name, synopsis and because. Use the architecture keys below unless the user specifies another schema.

## Planning Rules

Use GOAL for the overall outcome, SUBGOAL for dependency-ordered chunks and TASK for concrete actions. Separate goals from code structure unless designing that structure. Distinguish purpose requirements from features needed for usability, reliability or inspection.

## Prompt And Component Rules

A PROMPT-MODULE is a reusable prompt-definition file. A PROMPT-PAIR contains one generator/judge pair and may nest PROMPT: Generator and PROMPT: Judge. Describe prompt instructions as content. Use REQUIRES-FILE for hard preconditions and CHECKS-FILE for non-fatal existence checks.

Keep the full component workflow and rationale. Optimize skills for agent loading: nest them under their consuming prompt, pair or execution step and omit redundant summaries. Prefix phase-specific skills with phNNN- (e.g., ph000-requirements-extraction). Give shared skills generic names such as traceability-discipline.

## Recommended Section Order

Use these default orders. Within Coordination or Execution, describe prompt skills where they run.

| Design | Ordered sections |
| --- | --- |
| Architecture | Finality, System Shape, Boundaries And Interactions, Constraints, Definition Of Good, Test Cases |
| Component | Finality, Technical Directives, Information Model, Structure or Execution, Constraints, Definition Of Good, Test Cases |
| Plan | Goal Hierarchy, Dependencies, Gaps or Risks, Modifications |

For architecture YAML the exact keys in order are finality, system_shape, boundaries_and_interactions, constraints, definition_of_good and test_cases unless the user requests another schema.

## Minimal Skeletons

### Design

A module may nest USES with a BECAUSE explaining that dependency. An ENTITY may nest FIELD with its own SYNOPSIS and justification. For a MODIFICATION record the change, reason and status (proposed, in-progress or applied).

### Plan

```markdown
# Plan: <Topic>

## 1. Goal Hierarchy

One-line purpose of this section.

- **GOAL: GOAL-1** <outcome>
  - **SYNOPSIS:** <why this goal matters>
  - **DECISION:** Release the read-only report before write operations.
    - **EVIDENCE:** The accepted requirements authorize reporting but do not authorize mutations.
    - **UNCERTAINTY:** Expected report volume is unknown; excessive response size or latency could make the report unusable. Measure both with a representative load test.
    - **BECAUSE:** This order delivers authorized value without assuming write authority.
  - **SUBGOAL: SUBG-1** <chunk>
    - **BECAUSE:** <why this subgoal matters>
  - **TASK: TASK-1** <action>
    - **STATUS:** todo | in progress | done | blocked
    - **BECAUSE:** <why this task matters>
```

## Formatting Rules

- Use markdown nested bullets with two spaces per level.
- Use one concern per assertion line.
- Start each section with one plain sentence explaining why it exists.
- Keep the design body as Markdown only.
- In design-response mode, do not add conversational preamble or trailing
  commentary around the design.
- In artifact-authoring mode, keep conversational handoff text outside the
  design artifact.
- Do not use ASCII tree art.

## Pass Sequence

For multi-pass refinement use structure, justification, justification quality, then modification.

## Self-Review Structured Design

Check section order, item nesting, stable review IDs, prompt structure and SYNOPSIS coverage. Verify each decision is authorized, evidence supports its immediate parent, justifications attach to the correct assertion and uncertainties state impact and resolution. Preserve the distinction between requirements and selected solutions. Confirm that file operations match the requested mode and placement authority.
