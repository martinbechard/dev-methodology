<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 0109a01d-171d-4f70-b0bc-04776a165c67
Created-Local: 2026-08-28T13:59:00-04:00
Creating-Agent: Methodology Maintainer
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
-->

# Skill Design Review Checklist

## Completion Format

Use the completion, evidence, digest, coverage, and mechanical-validation
contract in review-structured-artifact/references/review-checklist-structured.md.
This file adds Skill-design questions only.

For each question in this supplement, use SKILL-DESIGN- followed by the first
12 lowercase hexadecimal characters of the SHA-256 digest of the exact UTF-8
question text without the Question: label or surrounding whitespace. The same
unchanged question receives the same ID across independent reviews and
checklist order changes.

## Identity And Trigger Questions

- Question: Does the design define exactly one cohesive, independently selectable responsibility?
- Question: Is the proposed identity operation-shaped, stable, and aligned with that responsibility?
- Question: Does the positive trigger say when the Skill must be selected?
- Question: Does the negative trigger distinguish adjacent work and wrong-skill activation?

## Information And Procedure Questions

- Question: Is every public information member required by a consumer and supported by a source or explicit design decision?
- Question: Is every public procedure observable, necessary, and supported by a source or explicit design decision?
- Question: Does the design avoid unsupported members and hidden material behavior?

## Dependency And Package Questions

- Question: Are exact-name, conditional, procedure-name, and request-triggered dependencies identified separately?
- Question: Is every Interface Skill relationship necessary for a shared loadable contract?
- Question: Does every Provider Skill preserve the interface meaning and remain substitutable?
- Question: Does every proposed package file have one accepted owner and purpose?
- Question: Does the package use progressive disclosure without hiding required runtime behavior?

## Workflow And Boundary Questions

- Question: Does the design define the ordered workflow and every material decision point?
- Question: Are authority, mutation, privacy, portability, and harness boundaries explicit?
- Question: Are applicable success, blocked, partial, and no-change outcomes observable?
- Question: Is every material element traceable to an authoritative source or explicit design decision?

## Object-Oriented Agent And Skill Questions

- Question: Does the design identify and apply the complete current Object-Oriented Agent And Skill model as an authoritative source?
- Question: Does the review remain BLOCKED when the complete current Object-Oriented Agent And Skill model is unavailable?
- Question: Does the design include a Mermaid class diagram that shows the designed Skill, the public data and function members needed to understand its contract, and every material consumer, dependency, interface, provider, routing, factory, or Skill Group relationship?
- Question: Does the static diagram use only source-supported current identities, members, stereotypes, relationships, and conditions?
- Question: Does the static diagram distinguish exact-name loading, conditional loading, procedure references, request-triggered selection, provider-factory routing, realization, shared use, and group containment wherever they apply?
- Question: Does request-triggered selection create no durable Agent Skill, AGENTS.md, procedure-binding, skill-to-skill dependency, or other persistent class relationship?
- Question: Do static relationships use the correct direction and applicable open-diamond exact-name, dotted conditional, regular procedure-reference, dashed hollow-triangle realization, and solid-diamond Skill Group containment notation?
- Question: Is package-file ownership recorded textually without inventing package-part composition notation?
- Question: Do the diagrams avoid treating selection as proof of loading, realization as loading, shared use as containment, or project routing as interface consumption?
- Question: Does the design distinguish an analysis-only Skill interface from an existing loadable Interface Skill and distinguish proposed packages from packages that already exist?
- Question: Are interface consumers, project routing, Provider Skills, and realization relationships semantically separate and substitutable wherever an interface-provider family is designed?
- Question: Is the static diagram organized around the capability and its use cases rather than around a catalog of arrow types?
- Question: When ordering, dispatch, branching, waiting, transitions, asynchronous completion, recovery, or retry behavior is material, does the design include an appropriate Mermaid sequence, activity, or state diagram?
- Question: When the design uses a sequence diagram, are requests, actions, and returns chronological solid messages with returned information prefixed by Return?
- Question: When a dynamic diagram is not material, does the design contain an explicit source-backed not-applicable decision rather than silently omitting the view?
- Question: Is every material diagram node, public member, relationship, condition, message, state, and branch traceable to an authoritative source or explicit design decision?
- Question: Do all diagrams agree with the written responsibility, members, dependencies, workflow, boundaries, outcomes, and acceptance cases?
- Question: Do deterministic checks and behavioral cases detect a missing required diagram, invalid relationship semantics, unsupported diagram content, and diagram-to-prose drift?

## Knowledge And Template Questions

- Question: Does each public member identify knowledge or instructions that a concrete consumer expects a source Skill to supply, rather than mechanically promoting runtime record fields into Skill properties?
- Question: Are method prototypes distinguished from implementing public instructions and private helpers, with applicability, necessary context, outcomes, mandatory cases, and permitted exceptions defined without unjustified formal schemas?
- Question: Does each intentional template identify its procedural slot, shared contract, factory binding owner, and DRY benefit without classifying exact-name composition as templating?
- Question: Do static template consumers depend on shared contracts while factory selection independently names the implementing Skill?
- Question: Do dynamic views distinguish Skill instructions supplied to the caller's context from work delegated to an Agent executing in a separate context?
- Question: Does provider substitution preserve required knowledge, caller preconditions, promised outcomes, invariants, and all mandatory states, with exceptions only under the interface's declared conditions and communication rules?
- Question: Does the design address shared-context instruction interference with a concrete collision case, without treating private methods as hidden knowledge or accidental binding as intentional templating?

## Acceptance Questions

- Question: Do deterministic checks cover the package structure and every executable contract?
- Question: Do behavioral cases distinguish compliant behavior, omission, overreach, and wrong-skill activation?
- Question: Can create-a-skill implement the design without making a new material design decision?
- Question: Does the reviewer remain read-only and avoid correcting the design or creating its package?

## Findings

Report missing responsibility cohesion, weak trigger boundaries, unsupported members, ambiguous dependencies, missing required diagrams, incorrect Object-Oriented Agent And Skill notation, diagram-to-prose drift, non-substitutable provider behavior, ownerless package parts, hidden workflow decisions, missing authority boundaries, unobservable outcomes, traceability gaps, and inadequate acceptance cases as findings.
