---
name: review-code-with-evidence
description: Use when reviewing source changes by loading applicable coding and stack skills, completing their evidence checklists, and synthesizing findings from cited evidence. Use for code review, diff review, regression review, or delegated low-cost evidence extraction.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 8eab634d-0995-458c-a7d7-c45cec3ccbfd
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


# Review Code With Evidence

Keep review knowledge with the skills that create the code. This skill owns the review protocol, not one universal catalog of language, framework, tier, or database rules.

## Inputs

- The requested review scope and changed files.
- Project guidance and intended behavior.
- Applicable generic, language, framework, tier, persistence, and test skills.
- Tests, build output, and runtime evidence relevant to the change.

## Workflow

1. Inventory the changed files and apply the project instructions already in context.
2. Load every definition-owned skill and folder technology skill declared for the review scope, then load references/review-checklist-code-evidence.md plus each selected skill's review checklist. Do not rerun technology detection during review.
3. Extract evidence before writing findings. A lower-cost model may perform this stage only when the harness dispatches and records a separate evidence worker.
4. Record each checklist item as supported, contradicted, unknown, or not applicable. Cite the smallest useful file, symbol, location, command, or test result.
5. Treat extracted evidence as observations, not final judgment. Preserve uncertainty and conflicts.
6. Use the synthesis model to reconcile the evidence, assess impact, and produce findings, passes, open questions, and residual risk.

Do not claim staged execution from modelStages metadata or comments. Verification requires separate captured worker and synthesis invocations.

## Evidence Packet

For every applicable question record:

- Checklist and question identifier.
- Status: supported, contradicted, unknown, or not applicable.
- File, symbol, and tight location.
- Test or command evidence when relevant.
- Short factual observation.
- Every material premise behind a proposed finding, its applicable authority, and the evidence validating it.
- Confidence and missing evidence.

## Synthesis Rules

- Identify and validate every material premise before confirming a proposed finding. State the material premise, applicable authority, contradictory target evidence, and user impact in every confirmed finding.
- A security finding must cite an applicable threat model, accepted requirement, repository policy, or demonstrated caller/runtime behavior that establishes the security boundary or attacker capability. Generic security guidance alone does not establish a project's threat model.
- Keep unstated attacker capabilities and ambiguous security boundaries in exactly one clear open question for each unresolved premise. Do not repeat that ambiguity as residual risk or demand native APIs, platform-specific infrastructure, or delivery gates on its basis.
- Derive confirmed findings from contradictions of requirements established by applicable authority. A materially unknown checklist item cannot establish a finding when the missing evidence is requirement authority. Distinguish missing authority from unknown target or verification evidence; classify the latter as an evidence gap, open question, or residual risk without manufacturing authority or claiming behavioral failure or success.
- Missing tests alone do not prove that existing code fails. A confirmed verification defect requires applicable verification authority and evidence of its violation; it does not imply a runtime defect. Preserve evidence-backed security, correctness, compatibility, documentation, and verification findings.
- Inspect the exact candidate guard and reproduce a disputed filesystem-type premise before classifying it as a critical defect. For example, Path.exists() accepts a regular .git file as well as a directory; do not replace that observed guard with an imagined directory-only check. If reproduction is unavailable, retain that uncertainty.
- Remain strictly read-only, including review artifacts and temporary files. Ask an authorized producer to run any reproduction that writes data, then inspect its returned evidence. Return the complete evidence packet for capture by the caller.
- Cite the evidence packet and source location for every finding.
- Rank by user, correctness, security, data, operability, or maintainability impact.
- Do not elevate personal style preferences into findings.
- Do not mark a rule satisfied because no defect was found; require positive evidence where the checklist calls for it.
- Keep language and framework details in their owning skills and checklists.

## Correction Task List

Return actionable findings as one task list with stable IDs. Each item records severity,
violated requirement, affected file or artifact, requested correction, and state. The caller
retains the list with the existing review evidence; do not create a separate work item per finding.

- TODO: the correction has not been completed.
- DONE: the producing agent claims completion and supplies the changed location and relevant check evidence. DONE is not reviewer acceptance.
- REJECTED: the producing agent disagrees with the correction and records a reason with supporting evidence. It is not silent dismissal.

The producing agent updates every item and preserves its ID, original finding and history.
Keep advisory suggestions separate from blocking corrections; an advisory item left TODO does
not block the handoff. Before requesting another review, the coordinator or existing owning
orchestrator verifies each blocking DONE against the actual changes and checks, and resolves
each blocking REJECTED against the requirement and evidence. Return an unsupported DONE or
rejection to TODO. An accepted rejection retains REJECTED with the coordinator's rationale;
it cannot waive an applicable requirement. In delegated correction work, the producing agent
cannot approve its own claims; obtain the existing caller or coordinator check. Direct
single-agent work still requires the task list and independent review, without inventing
an additional coordinator. Escalate a genuinely unresolved requirement decision
through the existing user-action path. Do not dispatch correction review while a blocking TODO
or unresolved REJECTED remains. This check does not replace independent review or reset its cap.

Where the governing review contract permits evidence reuse, mechanically verified cleanup
after acceptance need not trigger another model review. Record the exact changed bytes and
checks proving that reviewed behavior, meaning, links and provenance are unchanged. This
does not waive a required fresh review or treat an unverified change as cosmetic.

Pass the same list, the coordinator check when one applies, and exact candidate to the independent reviewer. The
reviewer verifies each disposition and affected behavior, reports acceptance separately from
the author's state, and returns failed DONE items to TODO through the owning coordinator.
Assign new findings new IDs. Classify each as previously missed, introduced by a correction,
or uncertain, citing the earlier candidate and changed evidence; do not guess the cause.
