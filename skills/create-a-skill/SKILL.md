---
name: create-a-skill
description: Create or materially revise one canonical Agent Skill package from an accepted design, keeping its SKILL.md, references, scripts, assets, metadata, tests, catalog projections, and verification evidence aligned.
metadata:
  category: documentation-methodology
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 4e405deb-2884-4b30-91cf-8f7de96ffc14
Created-Local: 2026-08-27T22:55:55-04:00
Creating-Agent: Methodology Maintainer
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
-->

# Create A Skill

Create or materially revise one canonical Skill package from one accepted design.

## Inputs

Require:

- the accepted design produced under design-a-skill;
- the GOOD verdict and completed evidence from review-a-skill-design;
- every authoritative source named by that design;
- the current package and affected consumers when revising an existing Skill;
- an authorized package location for a new Skill.

Stop when review-a-skill-design did not return GOOD, the design lacks material contract information, the design conflicts with an authoritative source, or creation would require a new material design decision.

## Create The Package

Apply skill-authoring throughout this workflow.

1. Map the accepted identity to one package directory and align it with the SKILL.md frontmatter name.
2. Write a narrow description whose positive trigger distinguishes the Skill from adjacent capabilities.
3. Translate the accepted public information, procedures, workflow, boundaries, and outcomes into concise executable instructions.
4. Keep detailed rationale in the accepted design instead of copying it into the runtime instructions.
5. Add references, scripts, assets, or metadata only when the accepted package structure requires them.
6. Preserve every declared dependency that the harness does not supply automatically. Do not duplicate the dependency's owned procedure.
7. Implement Interface Skill and Provider Skill relationships with the exact accepted public vocabulary and substitutability constraints.
8. Add focused deterministic checks and behavioral probe declarations required by the accepted verification contract.
9. Update source-owned catalog and inventory records, then regenerate every affected projection through its owning generator.
10. Inspect the complete package and generated views for traceability to the accepted design.
11. Return the completed package and its creation evidence to the coordinating caller for independent review-a-skill before acceptance.

Apply document-provenance when applicable project guidance governs a created or changed maintained document. Apply the repository's maintenance workflow when the package belongs to a maintained bundle.

## Change Boundary

Implement exactly one Skill package. Supporting source records, tests, and generated projections required to make that package canonical and usable remain part of the same change.

Return to design-a-skill when implementation exposes a missing responsibility, public member, dependency, authority rule, outcome, or acceptance case that would materially change the accepted design.

## Verification

Before returning the package candidate to the coordinating caller:

1. Validate the complete Skill package with the configured Skill validator.
2. Test each bundled script or deterministic workflow used by the package.
3. Confirm the positive trigger, negative trigger, expected behavior, and wrong-skill boundary.
4. Confirm every package file has an accepted owner and purpose.
5. Confirm every material instruction traces to the accepted design or an authoritative source.
6. Confirm no accepted requirement remains only in the design.
7. Regenerate affected catalog or runtime projections and pass their freshness checks.
8. Run the focused repository checks selected by the changed behavior and inspect the final diff.

## Result

Return the canonical Skill package candidate, design-review evidence, design-to-source traceability, validation and regeneration evidence, focused test results, deviations returned for redesign, and any remaining portability or contract risk. The coordinating caller routes the candidate to review-a-skill, and the package is accepted for use only after that independent review returns GOOD.
