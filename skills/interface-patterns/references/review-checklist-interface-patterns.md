<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: 625FBE9D-D3CE-4F59-83C4-783F50F43FE6
Created-UTC: 2026-07-16T23:12:28Z
Creating-Agent: historical-unknown
Runtime: historical-unknown
Dispatched-Model: historical-unknown
Reasoning-Effort: historical-unknown
Task-ID: historical-unknown
Artifact-ID-Evidence: migration-assigned
Created-UTC-Evidence: git-derived
Creating-Agent-Evidence: historical-unknown
Runtime-Evidence: historical-unknown
Dispatched-Model-Evidence: historical-unknown
Reasoning-Effort-Evidence: historical-unknown
Task-ID-Evidence: historical-unknown
-->

# Interface Patterns Review Checklist

Use the Completion Format from the [Structured Artifact Review Checklist](../../review-structured-artifact/references/review-checklist-structured.md) for every question below.

## Questions

- Question: Does the design have a real contract mismatch, independent variation dimensions, or subsystem boundary?
- Question: Does an Adapter preserve values, errors, lifecycle, ownership, and performance semantics?
- Question: Does a Bridge keep abstraction and implementation responsibilities cohesive and independently variable?
- Question: Does a Facade expose complete caller tasks without hiding required behavior?
- Question: Are translation direction, bypass policy, compatibility ownership, and escape hatches explicit?
- Question: Are generic types, nullness, exceptions, resources, concurrency, and transactions preserved?
- Question: Do tests exercise boundary and failure values through public contracts?
- Question: Is ordinary delegation or dependency injection insufficient for a documented reason?
