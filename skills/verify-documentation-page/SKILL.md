---
name: verify-documentation-page
description: Use when verifying mixed, unknown, custom, or shared methodology documentation concerns that do not have a clearer artifact-specific review skill.
metadata:
  category: documentation-methodology
---

# Verify Documentation Page

Use this skill for shared methodology documentation checks when the artifact
type is mixed, unknown, custom, or not covered by a clearer artifact-specific
review skill. Within review-structured-artifact, this Skill receives current
pre-verdict context and returns page and sentence evidence once. It does not
own review phases, evidence validation, semantic severity, or the final verdict.

## Prefer Artifact-Specific Review

- Use project-wiki-review for project wiki pages and project-wiki-template artifacts.
- Use review-functional-spec for functional specification artifacts.
- Use review-architecture for architecture artifacts.
- Use review-high-level-design for high-level design artifacts.
- Use review-module-design for module design artifacts.

## Verification Inputs

- The page being verified.
- The matching template from route-documentation-work assets.
- The pre-verdict review context from review-structured-artifact, identifying the exact candidate, authorities, selected format, and current generic and applicable supplemental checklists.
- Related source files, tests, procedures, backlog items, wiki pages, and project metadata.
- Project-specific documentation rules from AGENTS.md or procedures.

## Format Selection

Before checking sections, identify the selected structure from the user request, file type, runtime schema, existing document, surrounding documentation, or methodology template.

When a specific structure or format is indicated, that structure is authoritative. Verify source support, links, steady-state prose, completeness, diagrams, and unresolved questions within the indicated format. Do not require shared page sections unless the selected artifact is a docs/wiki page, a project wiki methodology artifact, or another methodology template that explicitly uses the shared page contract.

Examples of format-owned artifacts include design HTML pages, README files, runtime adapter profiles, generated data files, native agent definition files, package metadata, and vendor schema documents.

## STE Review

Apply ste-technical-writing when this skill verifies a README file or custom non-wiki technical document. The artifact-specific method remains the structure authority.

Report semantic changes caused by mechanical STE application. Check for these changes:

- A description changed into an instruction.
- Unordered information changed into an ordered procedure.
- An identifier, configuration value, modality, condition, ownership statement, permission, requirement, or prohibition changed.
- Exact code, commands, paths, schemas, fixed labels, or quotations changed.

Prefer source meaning over a sentence-length or vocabulary target. Do not report formal ASD-STE100 verification or certification.

## Sentence Review

Review every prose sentence separately. Apply the same review to a table row or list item when it makes a complete claim or gives a complete instruction.

Record these three checks for each sentence:

1. Needed: Does the sentence add information or an action that the document requires?
2. Clear: Does the sentence use familiar words and explain every necessary technical term?
3. Definite reference: When the sentence uses “the” before a common noun, has an earlier sentence introduced that specific instance?

For example:

- Unclear: “The result identifies the conflict.” No earlier sentence introduced a result.
- Clear: “A command returns a result. The result identifies the conflict.”

Quote each sentence that fails a check. Name the failed check and give a direct correction.

## Pre-Verdict Evidence Flow

Before page review, confirm that the context identifies the exact current
candidate, authoritative sources, selected format, and checklist set. When the
context is incomplete, stale, or unavailable, perform no page review. Report
the exact input gap to review-structured-artifact, which owns the resulting
BLOCKED decision.

Apply the sentence, format, shared-page, source, link, specialized-section,
diagram, and steady-state checks to the exact candidate. Record each page
finding with cited text, the failed page check, an exact location, and a direct
correction. Return PAGE_VERIFICATION_EVIDENCE_READY once all applicable page
and sentence checks, including findings, are represented.

Return the evidence once for inclusion in the generic completed evidence.
Return no page-local verdict or mechanical-validation receipt.
review-structured-artifact completes current generic and supplemental
evidence, runs its mechanical validator, obtains independent semantic
judgment, and produces the final verdict after this return.

## Shared Page Contract

Apply this section only when the selected artifact type uses the shared page contract. When a specific non-wiki structure is indicated, skip this section and verify the indicated format instead.

For shared-page-contract artifacts, confirm the page starts with these sections in this order:

1. Current Understanding
2. Authoritative Sources
3. Related Code
4. Related Tests
5. Related Backlog Items
6. Related Wiki Pages
7. Open Questions
8. Maintenance Notes

Each section must contain source-backed content or a clear Not yet identified entry. Open Questions may state that no open questions are recorded only when the evidence supports that.

## Source And Link Checks

1. Confirm claims cite the strongest available source at the point where the prose depends on it.
2. Prefer code and tests for actual behavior.
3. Use functional specifications and requirements for intended behavior.
4. Use procedures and agent instructions for workflow obligations.
5. Use backlog files for tracked work and known status.
6. Use architecture, high-level design, module design, and plans for design intent.
7. Use wiki pages as synthesis and navigation, not as the highest authority.
8. Check that Related Code and Related Tests are project-relative or explicitly marked as not yet identified.
9. Check that source links resolve when the repository is available.
10. When mcp-agent-ops is available, use verify_markdown_links for the applicable Markdown scope. Treat returned findings as verification failures, not transport failures. Use the repository-specific checker or direct resolution only when the tool is absent or its server cannot initialize or connect before request dispatch. Never use the fallback to bypass a path, root, authorization, input-policy, or other structured rejection.

A broken link must not discard or refuse the completed review solely because
the link does not resolve. Preserve the completed review and record the
unresolved link in Open Questions. Mark the affected conclusion question or
fail only when that exact linked evidence is indispensable to the conclusion;
otherwise retain the source-backed assessment and report the unresolved link
as a non-blocking verification gap.

## Specialized Section Checks

Functional specifications should describe actors, entry points, workflow steps, states, permissions, edge cases, acceptance behavior, and verification from the user's point of view.

Architecture documents should describe system purpose, scope, context, technology stack, file organization, layers, dependency direction, major components, cross-cutting concerns, invariants, risks, trade-offs, and verification.

High-level designs should describe a complete subsystem or feature family, constituent components, interaction model, lifecycle, data contracts, configuration ownership, implementation order, invariants, non-goals, definition of good, and verification.

Module designs should describe one implementation unit, runtime path, parent context, responsibilities, callers, dependencies, public contracts, internal state, processing rules, invariants, configuration, external interfaces, UI behavior when applicable, error handling, and verification.

Project wiki subclass pages should maintain durable synthesis and navigation without silently replacing the specialized source document when one exists.

## Diagram Checks

Diagrams are useful only when they clarify a real structure:

- Sequence or handoff.
- Association.
- Aggregation or containment.
- Dependency.
- Lifecycle.
- Data movement.
- Ownership or responsibility.
- Verification coverage.

Confirm Mermaid or another editable source remains authoritative. Rendered SVG artifacts may be linked as companions, but they should not be the only maintained source.

## Steady-State Checks

1. Remove unresolved TODO markers unless the page intentionally remains a template.
2. Avoid framing the page around a previous version unless the section is explicitly historical.
3. Replace comparative terms such as enhanced, revised, old, and new when they imply unstated prior context.
4. Keep implementation detail out of functional specifications unless the user needs it to understand behavior.
5. Keep broad architecture pages from duplicating every module detail.
6. Keep module pages focused on one coherent responsibility.
7. Flag a long paragraph that carries a sequence or enumeration instead of exposing its structure. Treat three or more distinct steps or items in one paragraph as a finding. Require a numbered list for ordered steps and a bulleted list for unordered items, with one coherent step or item in each entry.

## Output

Return PAGE_VERIFICATION_EVIDENCE_READY with the complete page and sentence
evidence for the current pre-verdict context. Include file paths, section names,
and direct corrections for findings. Do not set severity or acceptance.
