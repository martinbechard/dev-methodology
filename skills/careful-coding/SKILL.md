---
name: careful-coding
description: Use when the agent is about to implement, modify, refactor, or debug code and should bias toward explicit assumptions, simple designs, surgical diffs, and verified success criteria.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 4b1fdfc9-6640-4edc-ae14-1efc2cf70be1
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


# Careful Coding

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## Confirm Work Before Coding

Do not assume, hide confusion, or skip tradeoffs.

Before implementing:
- State assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them instead of picking silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop, name what is confusing, and ask.
- Apply the local guidance already in context, then inspect project intent, callers, tests, and established patterns before deciding what the code should do.

## Confirm Requested Reality Before Planning

Before proposing an implementation plan, verify every material premise that the request expects the implementation to use. Confirm that a named tool, function, interface, service, file, command, or capability exists in the requested form and is available through the requested boundary.

An adjacent capability is not equivalent. For example, a Python library function does not satisfy a request to use an MCP tool merely because both have similar names or behavior.

When a material premise is absent or differs from reality:

- Stop before designing or implementing a substitute.
- State the requested premise, the observed reality, and the practical consequence concisely.
- Ask the user to confirm the intended correction, boundary, or spelling.
- Treat a likely typo as a clarification to confirm, not permission to silently choose another identifier.
- Do not install another implementation, import an adjacent library, create an adapter or helper, or expand scope while confirmation is pending.

Do not manufacture questions for ordinary implementation details. Confirmation is required when the discrepancy changes what the user asked to use, the implementation boundary, or the expected outcome.

When reviewing code, identify and validate every material premise before confirming a finding. Each confirmed finding must state the material premise, applicable authority, contradictory target evidence, and user impact. Security boundaries and attacker capabilities require an applicable threat model, accepted requirement, repository policy, or demonstrated caller/runtime behavior. Keep missing authority, unstated attacker capabilities, and ambiguous security boundaries in one open question per unresolved premise, without duplicate residual risk or speculative infrastructure and delivery demands. Unknown target or verification evidence remains an evidence gap; it cannot manufacture requirement authority.

Inspect the exact candidate and reproduce disputed guards before asserting failure. Path.exists() accepts a regular .git file as well as a directory. An absent regression test is not proof that the guard fails. Confirm a verification defect only against applicable verification authority, and preserve supported security, correctness, compatibility, documentation, and verification findings. Review remains read-only and keeps the candidate and product unmodified; any authorized reproduction uses disposable data outside the candidate. Confirm a material implementation-boundary expansion before implementing it.

## Simplicity First

Write the minimum code that solves the problem. Avoid speculative work.

- Add no features beyond what was asked.
- Add no abstractions for single-use code.
- Add no flexibility or configurability that was not requested.
- Add no error handling for impossible scenarios.
- If a 200-line solution could be 50 lines, rewrite it.

Ask whether a senior engineer would call the solution overcomplicated. If yes, simplify.

Prefer a named parameter object when several same-shaped arguments, optional arguments, or evolving call sites would otherwise make calls ambiguous. Prefer simple conditionals while the cases remain stable; use an explicit strategy or dispatch structure when independently changing cases would make one conditional brittle.

## Surgical Changes

Touch only what is necessary. Clean up only changes created by the current work.

When editing existing code:
- Do not improve adjacent code, comments, or formatting.
- Do not refactor things that are not broken.
- Match existing style, even if another style seems preferable.
- If unrelated dead code appears, mention it instead of deleting it.

When changes create orphans:
- Remove imports, variables, functions, and files made unused by the current changes.
- Do not remove pre-existing dead code unless explicitly asked.

Every changed line must trace directly to the user's request.

Handle errors at the boundary that owns recovery, translation, retry, or user communication. Preserve useful causes and do not swallow failures to make a test or command appear successful.

## Validate Authorized Contract

- Preserve every public input and output value allowed by accepted authority unless the user or a stronger accepted source authorizes narrowing it.
- Do not turn internal arithmetic, rounding, storage, type, or representation choices into stricter public validation. Keep those choices behind the public boundary when the accepted contract permits it.
- When a material public constraint is ambiguous and the broader behavior cannot be implemented safely, stop and request the contract decision instead of silently selecting a narrower rule.
- Trace every new rejection condition to accepted authority and cover it without reclassifying supported values as invalid.

## Review Corrections

When correcting review findings, apply the [Correction Task List](../review-code-with-evidence/SKILL.md#correction-task-list) contract. Preserve finding IDs, mark each blocking task TODO, DONE with evidence, or REJECTED with a reason, and, when working under an existing coordinator or delegated caller, return the list for that caller's check before another review. Direct work passes the list and exact candidate to independent review. Do not treat your DONE claim as independent acceptance.

## Execute Goal-Driven Loop

Define success criteria and loop until verified.

Transform tasks into verifiable goals:
- Add validation -> write tests for invalid inputs, then make them pass.
- Fix a bug -> write a test that reproduces it, then make it pass.
- Refactor a module -> ensure relevant tests pass before and after.

For multi-step tasks, state a brief plan:

```
1. [Step] -> verify: [check]
2. [Step] -> verify: [check]
3. [Step] -> verify: [check]
```

Strong success criteria support independent execution. Weak criteria, such as make it work, require clarification.

## Success Signal

These guidelines are working when diffs contain fewer unnecessary changes, implementations need fewer rewrites due to overcomplication, and clarifying questions happen before implementation mistakes.
