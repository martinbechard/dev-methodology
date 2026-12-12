---
name: review-a-skill-design
description: Review one proposed Agent Skill design before implementation for responsibility cohesion, trigger boundaries, public information and procedures, dependencies, package structure, workflow, outcomes, traceability, and behavioral acceptance.
metadata:
  category: documentation-methodology
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 4118adc2-97a8-4474-aa4a-7839be39936f
Created-Local: 2026-08-28T13:59:00-04:00
Creating-Agent: Methodology Maintainer
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
-->

# Review A Skill Design

Review one proposed Skill design before create-a-skill uses it to create or
materially revise a canonical package. This Skill supplies Skill-design inputs,
questions, and semantic checks to review-structured-artifact. The generic Skill
owns substantiality, review progression, evidence validation, correction
restart rules, and verdicts.

## Inputs

Require:

- the complete design produced under design-a-skill;
- every authoritative source named by the design;
- the complete current Object-Oriented Agent And Skill model;
- the current package and affected consumers or providers for a revision;
- references/review-checklist-skill-design.md as the supplemental checklist;
- the intended review scope when the request narrows the review; and
- caller-authorized evidence paths.

Supply the model and supplement as current digest-bound review inputs. Report a
missing Skill-design input through the BLOCKED result owned by
review-structured-artifact.

## Apply The Generic Review

Apply skill-authoring and review-structured-artifact. Load the generic
review-checklist-structured.md and this Skill's supplement. The supplement adds
Skill-design questions. It does not replace the generic checklist or define a
second evidence schema, validator, phase engine, substantiality classifier, or
verdict.

During essential and complete review, check:

- the requested problem, responsibility, positive and negative triggers, non-goals, and representative scenarios;
- public information, public procedures, dependencies, package parts, workflow, outcomes, boundaries, traceability, and behavioral acceptance;
- exact-name, conditional, procedure-name, and request-triggered dependencies as distinct relationships;
- authority, mutation, privacy, portability, and harness boundaries;
- existing capability and infrastructure versus proposed work; and
- whether create-a-skill can implement the design without a new material design choice.

## Object-Oriented Agent And Skill Checks

Apply every current requirement from the complete Object-Oriented Agent And
Skill model. Require the capability-centered Mermaid class view and
source-backed public members, stereotypes, conditions, routing, and consumers.

Preserve these relationship meanings:

- Open diamonds represent exact-name references from consumer to dependency.
- Dotted labeled relationships represent conditional references.
- Regular arrows represent procedure references that do not name an implementation.
- Dashed hollow-triangle arrows represent realization from Provider Skill to Interface Skill.
- Solid diamonds represent direct Skill Group membership or nested-group containment.

Keep request-triggered selection out of durable class relationships. Keep
selection distinct from loading, realization distinct from loading, shared use
distinct from containment, and project routing distinct from interface
consumption. Record package ownership in prose because the model defines no
package-part composition notation.

Require a sequence, activity, or state view when order, branching, waiting,
transitions, asynchronous completion, recovery, or retry is material. Otherwise
require a source-backed not-applicable decision. Sequence messages remain
chronological and solid. Prefix returned information with Return.

Mechanics may detect a missing required Mermaid block and mechanically
unsupported exact identities or references. The independent semantic judge
owns relationship meaning, unsupported semantic content, diagram-to-prose
consistency, material omissions, severity, and acceptance.

## Knowledge, Prototype, And Template Evidence

Apply the Object-Oriented Agent And Skill model's member categories and
RULE-80 through RULE-82 during essential correctness before exhaustive review.
For each public member, test the actual consumer expectation and source of
supplied knowledge or instructions. A named scenario or a field inventory is
not proof that a member is needed. Reject a result-record field promoted into
a Skill property solely because a tool returns it; do not reject legitimate
supplied knowledge merely because its value changes.

Check each method prototype for applicability, necessary context, outcome,
mandatory cases, and declared exceptions and their communication. Keep its
implementation in the supplying Skill. Do not demand formal call signatures
or serialized results without an execution-boundary need. Judge Liskov
substitution against the consumer assumptions, not matching member counts.

For intentional templates, verify the procedural slot, binding owner, and DRY
benefit. Require static consumer-to-contract relationships and independent
factory-to-provider selection. Verify that dynamic views show injected Skill
instructions used by the caller, whereas delegated Agents execute in separate
contexts. Exact-name composition alone is not templating.

Evaluate the composed-context collision case and its correction. Public and
private are supported-reference boundaries, not hidden knowledge. Reject
claims that naming, templates, or diagrams enforce context isolation. Report
these defects even when every diagram has the expected arrow shapes.

## Boundaries

Keep every reviewed input immutable. A fresh Methodology Skill Writer owns
corrections. Keep the reviewer independent from the author and corrector.

Use capable advanced routing for semantic judgment. When supported, simple or
Luna routing may perform one advisory evidence or language screen. A screening
result and a mechanical receipt cannot decide severity or acceptance. Keep
provider-specific model identifiers out of the portable contract.

A changed candidate, Object-Oriented Agent And Skill model, authority, or
checklist invalidates prior evidence under the generic contract. The fresh
review may use prior structure, quotations, and citations as untrusted drafting
inputs, but it rechecks every current item and emits new complete digest-bound
evidence.

## Result

Return the verdict and evidence produced by review-structured-artifact. Include
Skill-design traceability gaps and the exact corrections required before
creation. Only a final GOOD for the exact current design and governing inputs
authorizes create-a-skill.
