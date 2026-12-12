---
name: review-structured-artifact
description: |
  Use this skill when reviewing a structured design, plan, architecture,
  rules document, prompt module, or other structured artifact against
  structured inputs or directives. It uses a proportional two-pass review:
  essential correctness first, then complete checklist and sentence evidence
  for final acceptance. Use it to check internal logic,
  directive coverage, terminology order, observable decision, evidence, and
  uncertainty quality, concise justification, and whether asserted
  requirements are actually supported by the inputs. It supports a generic
  base checklist first and allows artifact-specific checklist supplements when
  available.
metadata:
  category: artifact-review
---

# Structured Artifact Review

Use the narrower artifact-specific review when applicable. When it selects this skill, combine its supplement with the generic checklist. An independent capable advanced judge owns semantic judgments. An optional batched simple-profile language screen may flag clarity, terminology or repetition; scripts establish mechanical facts only.

## Review Structured Artifact

### Preflight and route

Identify the exact target, authoritative inputs or directives, user-constrained scope, and caller-authorized evidence paths. Normalize unstructured inputs enough to trace them. Load references/review-checklist-structured.md and every applicable current artifact or technology supplement. Record paths, review date, scope, checklist set, route, and SHA-256 digests for the candidate, authorities and checklists. Probe required reads on the exact reviewer execution path; another execution, profile or parent cannot establish its capability. Missing authority, required input, output path, read capability or mechanical validator yields BLOCKED.

Use two passes when the target substantially defines or revises requirements, non-goals, scenarios, responsibilities, interfaces, providers, authority boundaries, architecture or multi-step workflows; when authority requires another substantial design view or traceability contract; when material contract acceptance gates a consequential lifecycle decision; or when an omission could materially affect correctness, security, data, operability or maintainability. A bounded typo, wording edit, metadata change or small artifact otherwise gets one complete review, even if it mentions requirements or precedes integration. Record PASS_1_NOT_REQUIRED and proceed to complete coverage.

### Essential correctness (substantial artifacts)

Check the requested problem/outcome, requirements and non-goals, positive/boundary/failure scenarios, responsibilities and authority, provider and consumer interfaces, feasibility against existing capabilities, required diagrams, material omissions and contradictions. A material defect ends this pass before exhaustive checklist or sentence work. Return NEEDS_CORRECTION with location, evidence, direct correction, authority and impact. PASS_1_MATERIAL_DEFECTS is optional stage metadata. Otherwise record the provisional PASS_1_CLEAR and proceed.

### Complete coverage

In the completed review checklist, answer each current canonical ID and exact question using the generic checklist's Completion Format. Trace every input directive to a target location, failing missing or contradicted directives. Cite root-level structured-design IDs (e.g., REQ-1), otherwise headings or precise file references. Record separate failures and genuine questions with corrections, authority, impact and resolvable locations. Justify n/a.

Extract evidence before assigning severity. Apply the base checklist's quotation, [omitted], summary, assessment and n/a rules. Resolve each quote against its named source before synthesis. If support cannot be located, record the evidence gap as question or fail. Never fabricate evidence or rescue an unsupported pass by relabeling it.

### Review observable decisions, evidence, and uncertainty

When the target uses structured-design decision records, specifically check
whether:

- the stated decision is clear and authorized by the inputs
- the recorded evidence is observable, traceable, and supports its immediate parent
- material uncertainty is explicit about its impact and how it can be resolved
- BECAUSE remains a concise justification rather than a request for private reasoning
- the artifact reports the reviewable result without requesting or exposing
  hidden reasoning or private deliberation

Record a failed or questionable item when a decision is unsupported, evidence
cannot be inspected, or material uncertainty is omitted. Do not infer private
reasoning to fill an evidence gap.

### Apply the artifact-specific checks

Use the base checklist for unsupported requirements, solution choices, internal logic, terminology order, writing quality, section models, workflow scope and Markdown/YAML fidelity. Flag missing or contradicted directives and stale references. Additional checks:

- Component and prompt-chain designs explain the full workflow, information flow, constraints, pass conditions and tests. Nest compact skills with their consumers where available, reference repeated use and keep summaries only when they compress. Distinguish finality, technical directives and definition of good. Require a top-level Requirements section only where appropriate.
- Architecture covers system shape, responsibilities, boundaries, interactions and boundary-shaping choices. Include implementation detail only for a boundary or major tradeoff. Identify absent interaction surfaces explicitly. In structured YAML require finality, system_shape, boundaries_and_interactions, constraints, definition_of_good and, when relevant, test_cases. Treat alternative schemas or ordinary prose outlines as drift unless authorized.
- Keep Markdown section names as YAML keys, preserve grouped entries and IDs, and ensure the companion stays as understandable as the authority.

Define each workflow, schema, algorithm or rule at one authority. Judge whether repetition explains the authority or competes with it. Apply the canonical checklist without inventing duplicate items. Keep unsupported requirements and ambiguous evidence distinct.

### Sentence evidence

Use verify-documentation-page once in the pre-verdict context. The judge selects every prose sentence and complete table/list claim or instruction and evaluates all three sentence checks: Needed, Clear, and Definite reference. Use manifest schema review-structured-artifact.review-unit-evidence.v1 and candidate fields path and sha256. In review_units record each unique id, location, text, text_sha256, and the needed, clear and definite_reference checks with status, evidence and correction. Set manifest_sha256 to the SHA-256 of the manifest without that field, serialized as sorted-key UTF-8 JSON with no ASCII escaping, comma and colon separators, and no added whitespace.

Use path:start-end for one-based inclusive lines. Append #chars=start:end for a nonempty fragment using zero-based Unicode code point offsets, start inclusive and end exclusive, after joining decoded lines with LF. For example page.html:58#chars=0:12 identifies the first twelve code points on line 58. Distinct sentences can share a line but never an exact location. Keep candidate, text and manifest digests current.

### Capture and validation

The independent reviewer is read-only, including temporary files, fixtures and provisional outputs. Perform no provider, claim, branch, worktree, dispatch, delivery, integration or cross-task mutation. Return evidence through the response. The authorized caller captures it and runs file-producing checks. Use the user's paths when specified, otherwise save beside the target:

- target-name.review-checklist-structured.md
- target-name.review-units.json
- target-name.review-findings.md

For a material Pass 1 defect, capture only provisional findings at the authorized findings path. For complete coverage, derive findings from the completed checklist. Reconfirm essentials against current candidate and authorities, reconcile conflicts, and order material failures, risks, contradictions and missing directives by impact on users, correctness, security, data, operability or maintainability. Writing preferences do not establish severity. Include check IDs, target locations, corrections and why they matter. With no material findings, keep the completed evidence and state "No material findings."

Run scripts/validate_review_evidence.py against the exact current candidate, authorities and completed evidence. Use --project-root for the project containing candidate and evidence (default working directory), repeatable --skills-root for real skill packages containing canonical checklists (default validator's catalog), and --reference-root for additional read-only authorities. Reference roots never expand candidate or evidence locations. Use one --expected-checklist and matching --pair per selected generic or supplemental checklist, plus --review-unit-manifest.

Require a valid receipt recording roots, exact source identities, expected unique checklist set matching submitted pairs, complete unique IDs and exact questions, fields/statuses/evidence types, resolvable local references, expected and completed coverage, and all candidate/source/checklist/evidence/manifest digests. A receipt validates declared structure and identity. The judge owns selection and completeness of supplements and units, judgment correctness, architecture, contract ownership, diagram meaning, material omissions and final verdict.

The caller returns saved paths and receipts to a fresh independent reviewer of the same role. That reviewer reads back the captured bytes, checks fidelity and current input digests, and validates the complete evidence before final judgment. Until required capture or validation occurs, return BLOCKED with completed evidence and missing owner action.

### Verdict and corrections

Return exactly one result with candidate digest, stage, checks completed and next owner action:

- GOOD after complete current coverage, successful mechanical validation and independent acceptance.
- NEEDS_CORRECTION for a material essential defect or any substantive complete-review defect.
- BLOCKED for unavailable required authority, input, output or validation capability.
- NOT_APPLICABLE only for work outside this skill's scope. A small applicable artifact still receives complete review.

Changed candidates, authorities or checklists invalidate all prior approvals and item judgments. Restart Pass 1 for a correction the judge deems material to an essential concern. For non-material corrections, recheck every applicable item, status, n/a reason, sentence and semantic conclusion in Pass 2 and produce newly digest-bound complete evidence. Fresh reviewers may reuse prior structure, quotations and citations only as untrusted drafts. Never carry over decisions or build a review cache or section dependency tracker.

## Findings format

Use this shape for the findings file:

```markdown
# Review Findings: <Target title or filename>

## Scope

- Target: <path>
- Inputs:
  - <path>
  - <path>
- Checklist:
    - review-checklist-structured.md

## Findings

- **FINDING: FIND-1** <short title>
  - **SEVERITY:** critical | high | medium | low
  - **CHECKS:** <check-id>, <check-id>
  - **TARGET:** <root-level id or heading>
  - **SYNOPSIS:** <what is wrong>
  - **BECAUSE:** <why it matters>
```
