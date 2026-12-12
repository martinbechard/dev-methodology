---
name: user-experience-review
description: Review user workflows, information clarity, accessibility, interaction states, responsive behavior, feedback, recovery, and task completion without assuming a particular interface framework or design system. Use for usability review, accessibility review, interface verification, or user-facing workflow assessment.
metadata:
  category: development-practice
---

# User Experience Review

Judge the real task flow from observable user states and outcomes.

## Workflow

1. Before inspecting the implementation, write the task in the user’s words. Predict what they should see after acting, who acts next, and how they know the task is finished. Use these expectations to challenge the design itself.
2. Route specialized interface, design-system, and automation guidance from repository evidence.
3. Inspect the workflow at relevant input, viewport, keyboard, assistive, loading, empty, error, denied, and success states.
4. Measure text and essential non-text color contrast in every relevant component and interaction state, including code blocks and syntax highlighting.
5. Separate usability and accessibility defects from personal visual preference.
6. Capture observable evidence, user impact, correction, and residual uncertainty.

## Independent walkthrough

For a new or changed user journey, give someone outside its implementation the goal and a realistic starting state. Use a populated interface. Let the reviewer find the controls without instructions about which buttons to press. At each handoff, ask what happened, who acts next, and what they expect to happen. Record where they hesitate, repeat an action, or need an explanation. Identify whether the walkthrough used an independent agent or a representative human.

For each wait, approval, or background agent call on the observed path, identify the information or decision it supplies and what could proceed independently. Flag steps that repeat a settled decision, gather information already available, or hold up unrelated work. When a failure reveals a wider rule, check other affected journeys such as cancellation, retry, or resumption.

Record the expectation, observed result, and consequence in the existing review. A material contradiction leaves that journey open until the corrected interaction is exercised. Mark an unavailable walkthrough as unverified.

## Review Evidence

Read references/review-checklist-user-experience-review.md during interface review.
