---
name: review-a-skill
description: Review one created or materially revised canonical Agent Skill package against its accepted design, authoritative sources, package contract, metadata, probes, generated projections, and focused verification evidence.
metadata:
  category: documentation-methodology
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 16191f27-265d-4df9-8f3d-41662cb3f268
Created-Local: 2026-08-28T13:59:00-04:00
Creating-Agent: Methodology Maintainer
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
-->

# Review A Skill

Review one created or materially revised canonical Skill package after create-a-skill completes it.

## Inputs

Require:

- the complete canonical Skill package;
- its accepted design produced under design-a-skill;
- every authoritative source named by the design;
- affected consumers or providers when the change alters a shared contract;
- the package validation, focused test, probe, and generated-output evidence produced during creation.
- caller-authorized external paths for the completed review checklist and findings.

Return BLOCKED when the package, accepted design, material authoritative source, or external review-artifact path is unavailable.

## Review The Package

Apply skill-authoring and review-structured-artifact. Load review-structured-artifact/references/review-checklist-structured.md as the generic base, then use references/review-checklist-skill.md as the Skill-package supplement. The supplement adds questions and does not replace the generic checklist.

1. Establish the package identity, accepted responsibility, positive trigger, negative trigger, and design revision under review.
2. Inspect the complete SKILL.md and every composed reference, script, asset, metadata file, test, catalog record, probe declaration, and generated projection in scope.
3. Trace every material package instruction and file to the accepted design or an authoritative source.
4. Check that the package implements every accepted public information member, public procedure, workflow decision, boundary, outcome, and acceptance case without adding a new material contract.
5. Check dependency identifiers, loading conditions, shared procedure vocabulary, and Interface Skill or Provider Skill substitutability.
6. Check that the description and package behavior preserve the positive trigger, negative trigger, and wrong-skill boundary.
7. Check progressive disclosure, portability, privacy, mutation authority, and the harness boundary across the complete package.
8. Check metadata alignment, provenance where governed, probe declaration, focused tests, generated projection freshness, and validator evidence.
9. Search the complete package for contradictory, duplicated, stale, or unsupported instructions.
10. Decide whether the package is canonical, usable, and faithful to the accepted design.

## Evidence Record

Complete every applicable generic and supplemental checklist question with a stable checklist item ID, status, question, evidence type, evidence source, evidence, assessment, correction, authority, impact, and exact target location. Use pass, fail, question, or n/a as the status.

Save the completed checklist and findings only at the caller-authorized external review paths. Never add review output to the package under review. When the reviewer has no artifact-write authority, return the completed evidence to the authorized producer and remain BLOCKED until the saved checklist is available for independent validation.

## Review Boundary

Keep every reviewed package and integration file immutable. Do not correct the package, regenerate projections, edit tests, or reinterpret a design gap as an implementation choice. A separately authorized checklist output records review evidence without granting permission to change a reviewed input. Return a material design gap to design-a-skill and an implementation defect to create-a-skill.

## Verdict

Return exactly one verdict:

- GOOD when the complete package conforms to the accepted design and passes its required checks;
- NEEDS_CORRECTION when the package or its supporting records must change;
- BLOCKED when evidence or authority is insufficient to complete the review.

Lead with findings ordered by severity. Derive every finding from a failed or questionable checklist item and cite its stable checklist ID and exact target location. When the verdict is GOOD, state the evidence that the package is complete, design-faithful, validated, projection-fresh, and ready for use.

## Result

Return the verdict, completed checklist or its separately authorized external path, findings, design-to-package traceability gaps, validation and freshness evidence, the owning workflow for each correction, and any remaining portability or contract risk.
