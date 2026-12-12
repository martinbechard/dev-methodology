<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 7349681f-086e-4f6b-90d9-81dffc31006e
Created-Local: 2026-08-28T13:59:00-04:00
Creating-Agent: Methodology Maintainer
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
-->

# Skill Review Checklist

## Completion Format

For every question record:

- Status: pass, fail, question, or n/a.
- Question: copy the objective question.
- Evidence type: exact quotation, summary, assessment, or not applicable.
- Evidence source: name the package file, design, source, test, projection, or retained response.
- Evidence: record literal text for an exact quotation or clearly label a summary, assessment, or not-applicable explanation.
- Assessment: explain the status from the evidence.
- Correction: state the required change for fail or question.
- Authority: name the source, accepted design element, or project rule that requires the correction.
- Impact: state what fails if the issue remains.

Do not mark pass without evidence. Do not label a paraphrase as an exact quotation.

Assign one deterministic checklist item ID to every completed question. For a generic-base question, use STRUCT- followed by the first 12 lowercase hexadecimal characters of the SHA-256 digest of the exact UTF-8 question text without the Question: label or surrounding whitespace. Treat each Needed, Clear, and Definite reference sentence check as its own question text. For a question in this supplement, use SKILL-PACKAGE- with the same digest rule. Use each ID and an exact target location when deriving a finding. The same unchanged question therefore receives the same ID across independent reviews and checklist order changes.

## Package Identity Questions

- Question: Do the package directory, SKILL.md frontmatter name, metadata, and catalog identity agree?
- Question: Does the description express the accepted positive trigger and distinguish adjacent capabilities?
- Question: Does the complete package preserve the accepted negative trigger and wrong-skill boundary?
- Question: Does the package implement exactly one accepted responsibility?

## Design Conformance Questions

- Question: Does every material instruction trace to the accepted design or an authoritative source?
- Question: Does the package implement every accepted public information member and public procedure?
- Question: Does the package implement every accepted workflow decision, boundary, outcome, and acceptance case?
- Question: Does the package avoid new material behavior, unsupported rules, and unresolved design choices?
- Question: Does every package file have the accepted owner and purpose?

## Dependency And Boundary Questions

- Question: Are dependency identifiers, loading conditions, and procedure vocabulary exact and complete?
- Question: Does every Interface Skill or Provider Skill relationship preserve the accepted shared meaning and substitutability?
- Question: Does the package use progressive disclosure without hiding required behavior?
- Question: Does the complete package preserve authority, mutation, privacy, portability, and harness boundaries?
- Question: Does the package avoid contradictory, duplicated, stale, and unsupported instructions?

## Canonical Package Questions

- Question: Does Codex metadata align with the current SKILL.md name and description?
- Question: Does every governed document carry valid creation provenance?
- Question: Does the probe declaration cover activation, negative activation, expected behavior, and wrong-skill control?
- Question: Do focused tests prove the accepted deterministic and behavioral contract?
- Question: Are generated projections fresh and source-derived?
- Question: Did the configured Skill validator accept the complete package?
- Question: Does the reviewer remain read-only and route design gaps to design-a-skill and implementation defects to create-a-skill?

## Findings

Report identity drift, trigger drift, missing accepted behavior, unsupported additions, dependency mismatch, non-substitutable provider behavior, hidden required behavior, boundary violations, stale metadata, invalid provenance, weak probes, missing tests, stale projections, validation failures, and incorrect correction ownership as findings.
