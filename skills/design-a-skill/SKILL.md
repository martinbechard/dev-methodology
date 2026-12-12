---
name: design-a-skill
description: Design one Agent Skill before implementation by defining its responsibility, trigger, public information and procedures, dependencies, package structure, boundaries, workflow, outcomes, and verification contract through object-oriented analysis.
metadata:
  category: documentation-methodology
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 26ce77d8-5673-440a-8944-db2aa84153a5
Created-Local: 2026-08-27T22:55:55-04:00
Creating-Agent: Methodology Maintainer
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
-->

# Design A Skill

Design one Skill as a cohesive, portable workflow before its canonical package is created or materially revised.

## Sources and brief

Start from the outcome and governing sources. For revisions require the complete package and affected consumers or providers. Require the complete current Object-Oriented Agent And Skill model as an authoritative source for every Skill design. If the complete current model is unavailable, return BLOCKED. These conventions apply it; they do not replace the complete model.

Before substantial drafting, embed a six-entry brief or compact table in the candidate:

1. Requirements and explicit non-goals.
2. Positive, negative, boundary and failure scenarios.
3. One owned operation or explicit non-goal for each scenario.
4. Responsibility, consumers, ownership and authority.
5. Existing Skills, harness behavior, guidance, tools, scripts and infrastructure; justify new work with a sourced gap.
6. Material assumptions, unresolved decisions, owners and blocking effects.

Trace entries to sources or explicit decisions. Return BLOCKED with any unresolved material choice, responsibility, authority or feasibility gap. Keep the brief in the design, with no separate approval or verdict.

## Object-Oriented Analysis

Organize use cases around one independently selectable, operation-shaped responsibility. Class notation models the design without implying runtime inheritance.

### Knowledge Contracts And Intentional Templates

For each public knowledge member or method prototype, name its consumer, use case and source. Include definitions, structures, rules or changing values the consumer needs. Arguments and result fields alone do not qualify. Specify each observable procedure’s name, trigger, context, outcome, mandatory cases, exceptions and how they are communicated. Reserve formal schemas for execution boundaries.

Distinguish public prototypes and implementations from private helpers consumers cannot reference. Create a loadable Interface Skill only for a shared contract. Its Provider Skill supplies instructions in the caller's context. Check Liskov substitution: no stronger preconditions, weaker outcomes, missing mandatory states or new exceptions.

Apply the model’s member categories, template progression and standalone shared-context caution. For intentional Template Skill or Template Agent variation name the unspecified implementation, injected Skill, factory binding owner and duplication avoided. Distinguish this from ordinary exact-name composition and separate-context Agent delegation. Show detection and resolution of a composed-context name or instruction collision without private visibility or compiler namespaces.

## Required Object-Oriented Views

Include a Mermaid class diagram as the static dependency view in every design candidate. Show the Skill and public members even in isolation. Use the model’s stereotypes for applicable consumers, dependencies, routes, providers, factories and groups. Distinguish existing from proposed packages and analysis-only from loadable interfaces. Mark prototypes on interface nodes.

Draw loading and procedure arrows from referrer to target. Use an open diamond only for an exact-name reference, a labeled dotted relationship only for a conditional dependency (state the stable condition), a regular arrow for procedure-only references, provider-to-interface dashed hollow-triangle realization and solid diamonds only for direct or nested group membership. Separate shared use from membership, consumer-to-contract dependencies from factory-to-provider selection, and provider selection from realization. Request-triggered selection applies only to the current request and creates no durable class relationship. Diagram edges do not prove actual loading or execution.

The current Object-Oriented Agent And Skill model defines no package-part composition notation. Give each reference, script, asset, metadata or other file one textual owner and purpose.

Include a Mermaid sequence, activity, or state diagram when ordering, dispatch, branching, waiting, lifecycle transitions, asynchronous completion, failure recovery, or retry behavior is material. A sequence view uses chronological solid messages and prefixes returned information with Return. For templates show Skill content entering the caller's context and the caller executing it. When dynamic behavior is immaterial, justify that decision from sources; omission alone is not a decision.

Trace members, nodes, edges, conditions, messages, states and branches to sources or explicit decisions. A conflict between a diagram and the written design is a design defect.

## Contract and handoff

Apply structured-design and produce one design. Define each contract once. Alongside the brief and views, specify finality, positive and negative triggers, inputs, loading conditions, ordered decisions and authority, mutation, privacy, portability and harness boundaries. Give observable success, blocked, partial and no-change outcomes as applicable. Use deterministic checks and behavioral cases for omission, overreach and wrong activation. Keep rationale in the design; use progressive disclosure while keeping required behavior visible.

Do not create or revise the canonical Skill package. Return the candidate in the response unless given a durable location by request or placement mechanism. Include questions and evidence that it is ready or not ready for review-a-skill-design. Leave no criteria for reviewers to invent or material decisions for implementers. Substantial designs require independent essential review again after material corrections; essential clearance is provisional under review-a-skill-design and review-structured-artifact. Handoff to create-a-skill only after review-a-skill-design returns GOOD.
