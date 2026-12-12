---
name: test-strategy
description: Select, execute, and report technology-neutral unit, integration, contract, system, and regression verification from changed behavior and risk. Use when implementing tests, planning verification, reviewing coverage, diagnosing failures, or deciding which project-native checks establish confidence.
metadata:
  category: development-practice
---

# Test Strategy

## Select And Run Tests

1. Identify the changed contract, user-visible outcome, state transition, failure modes, and affected boundaries.
2. Select the smallest useful test boundary for each risk.
3. Run focused checks first, then broader checks when the blast radius requires them.
4. Preserve failing evidence. Do not weaken assertions, disable checks, or relabel failures to obtain a pass.
5. Report exact commands, outcomes, skipped checks, environment blockers, and residual risk.

## Coverage Principles

- Test observable behavior rather than implementation arrangement.
- Cover success, invalid input, dependency failure, authorization, state transitions, and recurrence risk when applicable.
- Use doubles only at owned external or nondeterministic boundaries.
- Keep fixtures readable and restore mutated global state.
- Distinguish a product failure from an unavailable environment or dependency.

## UI-Fix Acceptance Evidence

For a UI fix, the independent verifier runs Playwright over HTTP or HTTPS against the exact
committed candidate with populated project data at the required desktop and narrow viewports.
Derive the visual cases from the accepted requirements before capture. Save each case's
screenshots in the work-item-associated evidence folder and record the source commit, data,
command, viewport, interactions, result, file paths and digests in the project's manifest.
Keep links in the work item relative to its current record. Inspect the saved images and
record the verifier identity and visual result; a passing browser assertion alone is not
visual acceptance. Run the project's shared screenshot validator before accepting the UI fix.
Missing, stale, broken or incomplete evidence leaves the candidate unaccepted.

## Review Evidence

Read references/review-checklist-test-strategy.md during verification or code review.
