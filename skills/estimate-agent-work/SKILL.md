---
name: estimate-agent-work
description: Estimate AI-delivered engineering work in complexity, generated tokens, autonomous turns, agent-hours, separate non-model runtime, expected parallelism, and wall-clock time without presenting human person-days as the primary effort measure.
metadata:
  category: development-practice
---
<!--
Copyright (c) 2026 Martin.Bechard@DevConsult.ca
Artifact-ID: af7e6f78-ef7b-494a-a0dd-f4925cd7603d
Created-UTC: 2026-08-13T10:15:05Z
Creating-Agent: Dev Coder
Runtime: Codex
Dispatched-Model: gpt-5.6-sol
Reasoning-Effort: medium
Task-ID: 019ffa3d-191f-7343-aaeb-2499de1ad605
Artifact-ID-Evidence: runtime-supplied
Created-UTC-Evidence: runtime-supplied
Creating-Agent-Evidence: runtime-supplied
Runtime-Evidence: runtime-supplied
Dispatched-Model-Evidence: runtime-supplied
Reasoning-Effort-Evidence: runtime-supplied
Task-ID-Evidence: runtime-supplied
-->

# Estimate Agent Work

Estimate accepted work from its boundaries, dependencies, verification gates and repository, environment, integration and coordination constraints. Priority, architecture, acceptance, dispatch and allocation stay with their owners.

## Score Complexity

Score the whole scope once. Explain dominant range drivers.

| Level | Reasoning uncertainty | Integration breadth | Verification burden | Correction risk | Coordination depth |
| --- | --- | --- | --- | --- | --- |
| 1 — Low | Known solution and local facts | One isolated boundary | One focused check | Small reversible correction | One owner and no handoff |
| 2 — Moderate | Some discovery or choice | Several related files or one integration | Focused tests plus a nearby regression | Bounded rework is plausible | One planned handoff or dependency |
| 3 — High | Material unknowns or design tradeoffs | Several components, generators, or runtimes | Multiple test layers or environments | Review can require meaningful redesign | Multiple ordered owners or shared resources |
| 4 — Very high | Novel, ambiguous, or adversarial reasoning | Cross-system or migration-scale effects | Broad, live, security, or platform verification | Expensive rollback or repeated correction risk | Several dependent agents, approvals, or external parties |

## Calculate the ranges

Estimate low/high implementation generation by dependency-ordered workstream, counting hidden reasoning reported or budgeted as generated. Record observed throughput for its model, reasoning profile, harness and execution environment. Otherwise mark throughput assumed (default 50 × 3,600 = 180,000 generated tokens per agent-hour). Input and cached tokens affect context and cost only. Separate live-evaluation consumption into input, cached, generated and runtime.

```text
generated_tokens_per_agent_hour = generated_tokens_per_second × 3,600
agent_hours = implementation_generated_tokens ÷ generated_tokens_per_agent_hour
total_agent_hours = sum(all implementation-generation agent-hours)
path_delivery_hours = path_generated_effort_agent_hours + path_non_model_runtime_hours
wall_clock_duration_hours = max(path_delivery_hours for every dependency path)
```

A turn is one checkable work cycle: obtain evidence, act, inspect. Bound turns by dependencies, corrections and handoffs, independently of message counts and elapsed time.

For each runtime category give bounds, path, overlap group and disposition: blocking extends that path, parallelizable overlaps another interval there, off_critical_path belongs to a non-determining path. Sum serial waits plus each group's maximum once per path.

At each bound the longest combined path is the delivery critical path; its own generation alone sets critical_path_agent_hours. Greatest implementation agent-hours identify the generated-effort critical path.

Parallelism does not reduce total agent-hours. Low is the minimum positive active implementation-agent count; use 1 unless a complete generation schedule proves more. Exclude unattended waits. Each concurrency group lists at least two unique declared paths in one simultaneous interval. Keep groups separate and omit serial paths. High is the largest group size, or 1 for no groups. Optional modeled_generation_intervals covers all intervals including singletons; its multi-path sets must match concurrency_groups exactly.

Return the shape below with arithmetic, assumptions, range drivers, gaps, narrowing evidence and low, medium or high confidence. Widen ranges for unresolved risks. Do not use person-days as the primary AI effort measure; label requested human comparisons as derived. Only include monetary cost when current prices are supplied or verified. Separate provider-specific input, cached, output and live-evaluation costs from effort and time; cite price source and effective date.

## Serial Example

At the default throughput, 180,000–360,000 implementation generated tokens take 1.0–2.0 generated-effort agent-hours across 3–5 turns. Add 0.5–0.5 hours of serial blocking test runtime for 1.5–2.5 wall-clock hours.

```yaml
expected_parallelism:
  low: 1
  high: 1
  concurrency_groups: []
  modeled_generation_intervals: null
```

Example live-evaluation consumption: 100,000 input, 20,000 cached, 40,000 generated tokens and 0.25 runtime hours, separate from implementation.

## Parallel Example

Two independent paths totaling 360,000–540,000 implementation generated tokens require 2.0–3.0 total agent-hours. Each has 1.0–1.5 generated-effort agent-hours plus 0.25–0.5 hours of overlapping build runtime and 0.25–0.5 hours of overlapping test runtime in one group. The longest path takes 1.25–2.0 wall-clock hours.

```yaml
expected_parallelism:
  low: 1
  high: 2
  concurrency_groups:
    - [path-a, path-b]
  modeled_generation_intervals: null
```

## Asymmetric Path Example

The generation-heavy path A takes 1.5 generated-effort agent-hours plus 0.25 hours of path runtime (1.75 hours). The runtime-heavy path B takes 0.75 generated-effort agent-hours plus 1.5 hours of path runtime (2.25 hours). B is the 2.25-hour delivery critical path with critical_path_agent_hours: 0.75. A is the generated-effort critical path. A 0.5-hour external-service wait overlaps an equal test wait in the same group and is not double-counted.

If A wins low and B wins high, attribute the delivery path and its generated effort to A at low and B at high.

## Reusable Estimate Shape

```yaml
estimate:
  complexity:
    level: 2
    factors:
      reasoning_uncertainty: "bounded discovery"
      integration_breadth: "one generator and its projections"
      verification_burden: "focused and repository checks"
      correction_risk: "review may require one bounded revision"
      coordination_depth: "implementation, review, verification"
  throughput:
    default_generated_tokens_per_second: 50
    value_generated_tokens_per_second: 50
    evidence_kind: assumed # assumed or observed
    model: "recorded model or unknown"
    reasoning_profile: "recorded profile or unknown"
    harness: "recorded harness or unknown"
    execution_environment: "recorded environment or unknown"
  paths:
    path-a:
      generated_tokens: {low: 180000, high: 360000}
      generated_effort_agent_hours: {low: 1.0, high: 2.0}
      autonomous_turns: {low: 3, high: 5}
    path-b:
      generated_tokens: {low: 90000, high: 135000}
      generated_effort_agent_hours: {low: 0.5, high: 0.75}
      autonomous_turns: {low: 1, high: 2}
  live_evaluation:
    input_tokens: {low: 0, high: 0}
    cached_tokens: {low: 0, high: 0}
    generated_tokens: {low: 0, high: 0}
    runtime_hours: {low: 0.0, high: 0.0}
  non_model_runtime:
    tool_runtime: {low: 0.0, high: 0.0, disposition: off_critical_path, path: path-b, overlap_group: null, overlaps_with: []}
    build_runtime: {low: 0.25, high: 0.5, disposition: parallelizable, path: path-a, overlap_group: compile-and-test, overlaps_with: [test_runtime]}
    test_runtime: {low: 0.25, high: 0.5, disposition: parallelizable, path: path-a, overlap_group: compile-and-test, overlaps_with: [build_runtime]}
    browser_runtime: {low: 0.0, high: 0.0, disposition: off_critical_path, path: path-b, overlap_group: null, overlaps_with: []}
    live_evaluation_runtime: {low: 0.0, high: 0.0, disposition: off_critical_path, path: path-b, overlap_group: null, overlaps_with: []}
    external_service_runtime: {low: 0.0, high: 0.0, disposition: off_critical_path, path: path-b, overlap_group: null, overlaps_with: []}
    approval_runtime: {low: 0.0, high: 0.0, disposition: blocking, path: path-a, overlap_group: null, overlaps_with: []}
    other_runtime: {low: 0.0, high: 0.0, disposition: off_critical_path, path: path-b, overlap_group: null, overlaps_with: []}
  path_summaries:
    path-a:
      generated_effort_agent_hours: {low: 1.0, high: 2.0}
      serial_runtime_hours: {low: 0.0, high: 0.0}
      overlap_runtime_hours: {low: 0.25, high: 0.5}
      non_model_runtime_hours: {low: 0.25, high: 0.5}
      combined_delivery_hours: {low: 1.25, high: 2.5}
    path-b:
      generated_effort_agent_hours: {low: 0.5, high: 0.75}
      serial_runtime_hours: {low: 0.0, high: 0.0}
      overlap_runtime_hours: {low: 0.0, high: 0.0}
      non_model_runtime_hours: {low: 0.0, high: 0.0}
      combined_delivery_hours: {low: 0.5, high: 0.75}
  total_agent_hours: {low: 1.5, high: 2.75}
  generated_effort_critical_path: {path: path-a, agent_hours: {low: 1.0, high: 2.0}}
  delivery_critical_path:
    low: {path: path-a, combined_hours: 1.25}
    high: {path: path-a, combined_hours: 2.5}
  critical_path_agent_hours:
    low: {path: path-a, agent_hours: 1.0}
    high: {path: path-a, agent_hours: 2.0}
  expected_parallelism:
    low: 1
    high: 2
    concurrency_groups:
      - [path-a, path-b]
    modeled_generation_intervals: null
  wall_clock_duration_hours: {low: 1.25, high: 2.5}
  uncertainty:
    assumptions: []
    low_range_drivers: []
    high_range_drivers: []
    evidence_that_would_change_estimate: []
  confidence: medium
  monetary_cost: null # include a priced breakdown only with supplied or verified current prices
```

## Item Budgets and Economic Reassessment

This section owns the estimation and economic-review policy. The Coordinator and selected
Work-item manager retain lifecycle authority; runtime accounting retains measurement authority.

Before starting or resuming paid work on a nonterminal item, record the requestor-approved USD
cap, scope, approval identity, date and evidence. Without approval, prepare a bounded estimate
under authorized intake work and route the budget decision to User Action Required. Do not
infer item approval from an investigation envelope. Do not rewrite older Completed or
Abandoned items. Read-only daily cost/reference reporting is exempt from item-budget approval:
it supplies evidence for setting budgets. Prefer deterministic scripts and keep reporting costs
visible as shared operational costs; this exemption does not authorize implementation or recovery.

Record an estimated range, assumptions and confidence before work. Retain all attributable
planning, implementation, review, correction, integration, verification, descendant, retry and
compaction costs across attempts and branches. Use a declared, versioned Standard API-equivalent
rate basis including cached-input discounts; distinguish estimates from actual invoices.
Preserve historical usage and decision evidence unchanged; append new evidence and corrections
rather than rewriting history. Keep mutable current summaries separate from historical records.
Unknown usage is not zero. Show approved budget, spent, remaining allowance, cost-to-finish
forecast, measurement coverage and observation time separately.

Update the usage ledger after completed requests. Refresh active displayed summaries each
minute only when values change. Reforecast at phase changes, resumption, and each additional
minimum of ten percent of the approved budget or five USD. Persist summaries at reassessment,
hold, handoff and completion. These rules apply to paid-step admission, not a promised per-token
billing ceiling. Check approval and remaining allowance even without legacy spending-monitor
configuration; missing authority or telemetry cannot silently permit spending. Disclose measured
in-flight overshoot. Use the durable item budget record directly before paid launches; do not
add a separate budget lease or renewal process. A budget or accounting hold blocks new launches
and notifies the owner; an existing bounded request may finish. Resume held work only after
explicit owner review. Never prevent deterministic saving of human input because paid work is held.

Missing approval or a requested budget/scope change belongs to the requestor. A technical
telemetry gap belongs to the diagnostic owner: restore and verify it before admission. Recovery
under unchanged valid approval does not require a fresh user decision. Never reset spending or
invent consent to clear a hold.

Reassess when completion is forecast to exceed the remaining allowance, two correction cycles
produce no accepted progress, integration or verification differs materially from the estimate,
or an old branch has diverged in touched components. Compare future cost, uncertainty and risk
for continuing, porting useful work to a fresh branch from current main, and reimplementing.
Keep requirements and acceptance criteria identical. Preserve prior branches, commits, evidence
and cumulative cost; money already spent is not a reason to continue. The Orchestrator may select
a different approach within approved scope and budget; the requestor owns increases, scope
reductions and abandonment of the requested outcome. Obtain an Architect's challenge for a
material technical choice. Never weaken review or verification to meet a budget.

Generate daily reference reports from the seven completed local calendar dates before the
report date, using the configured reporting time zone. Separate spending in that interval,
including unfinished and abandoned attempts, from full-lifecycle costs of items whose completion
is authoritatively recorded in that interval. Missing completion dates and incomplete cost
coverage are unknown, not successful zero-cost examples. Group reference samples by recorded
prework type, complexity, component count, integration burden and verification burden, never by
actual-cost-derived size. Publish mean, sample standard deviation, median, upper quartile,
sample count and confidence. Sample standard deviation is unknown with fewer than two samples;
tiny samples are provisional. Retain estimate-versus-actual, phase/model/cache breakdown, correction,
retry, compaction and integration-rework metrics, first accepted-result evidence, outcomes and
coverage. Report unavailable metrics explicitly rather than fabricating them. A report identifies
an outlier; it does not automatically authorize remediation.
