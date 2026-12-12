# Completion analysis

An episode ends at published completion or at a current, actionable user question. The counters in each witness are remaining named recovery passes and worker replacements. A possible transition assumes its documented guard holds.

Normal workflow includes human delivery decisions and routine pause/resume. Assisted workflow also allows an explicit technical recheck. The automatic view isolates what the controller can do alone.

| Scheduler | Actions | Reachable states | Can reach an endpoint | Must reach an endpoint | Nonterminal sinks | Cyclic components |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| observer | normal | 541 | 443 | 2 | 88 | 2 |
| count | normal | 391 | 367 | 2 | 13 | 3 |
| observer | automatic | 541 | 426 | 2 | 105 | 2 |
| count | automatic | 391 | 350 | 2 | 30 | 3 |
| observer | assisted | 547 | 528 | 2 | 19 | 2 |
| count | assisted | 397 | 392 | 2 | 4 | 3 |

## Delivery and recovery

```mermaid
flowchart LR
    Acceptance["Awaiting acceptance"]
    UserAction(["User Action Required"])
    Completed(["Completed"])
    Ready --> Starting
    Starting --> Running
    Running --> Review
    Review --> Integrating
    Integrating --> Acceptance
    Acceptance -->|accept| Completed
    Acceptance -->|request changes| Ready
    Running --> Checkpoint
    Checkpoint --> Running
    Running --> Blocked
    Blocked -->|consume one pass| Recover
    Recover --> Ready
    Recover --> UserAction
    Recover --> Blocked
    Blocked -->|no passes left| Parked
    Parked -->|explicit recheck| Blocked
```

Each rule, its owner, guard and supporting test appears in [the edge table](edges.csv). The [full phase graph](workflow.dot), [counter-expanded matrix](matrix.csv), [per-state results](states.csv) and [counterexamples](witnesses.csv) come from the same rules.

## Observer scheduler with normal transitions

Nonterminal sink phases: Abandoned, LegacyAccepted, ManualReview, NativeReview, Parked, ParkedEscalation, ParkedWrite, ReadyBudgetReview, ReviewBudgetReview, StartingBudgetReview, StoredFailure, Superseded.

Nonterminal phases with no path to either endpoint for at least one counter value: Abandoned, Blocked, Escalate, Failed, LegacyAccepted, ManualReview, NativeReview, Parked, ParkedEscalation, ParkedWrite, PendingWrite, ReadyBudgetReview, ReviewBudgetReview, StartingBudgetReview, StoredFailure, Superseded.

| Example | Shortest path to this state |
| --- | --- |
| Parked | Intake[4,2] → Blocked[4,2] → Recover[3,2] → Blocked[3,2] → Recover[2,2] → Blocked[2,2] → Recover[1,2] → Blocked[1,2] → Recover[0,2] → Blocked[0,2] → Parked[0,2] |
| ParkedWrite | Intake[4,2] → Blocked[4,2] → Recover[3,2] → Blocked[3,2] → Recover[2,2] → Blocked[2,2] → Recover[1,2] → Blocked[1,2] → Recover[0,2] → PendingWrite[0,2] → ParkedWrite[0,2] |
| HeldSnapshot | Intake[4,2] → Restored[4,2] → Reconcile[4,2] → HeldSnapshot[4,2] |
| Checkpoint | Intake[4,2] → Restored[4,2] → Checkpoint[4,2] |
| Unconfirmed | Intake[4,2] → Restored[4,2] → Unconfirmed[4,2] |

## Count scheduler with normal transitions

Nonterminal sink phases: Abandoned, LegacyAccepted, Parked, ParkedEscalation, ParkedWrite, StoredFailure, Superseded.

Nonterminal phases with no path to either endpoint for at least one counter value: Abandoned, Blocked, Escalate, Failed, LegacyAccepted, Parked, ParkedEscalation, ParkedWrite, PendingWrite, StoredFailure, Superseded, UnboundQuestion.

| Example | Shortest path to this state |
| --- | --- |
| Parked | Intake[4,2] → Blocked[4,2] → Recover[3,2] → Blocked[3,2] → Recover[2,2] → Blocked[2,2] → Recover[1,2] → Blocked[1,2] → Recover[0,2] → Blocked[0,2] → Parked[0,2] |
| ParkedWrite | Intake[4,2] → Blocked[4,2] → Recover[3,2] → Blocked[3,2] → Recover[2,2] → Blocked[2,2] → Recover[1,2] → Blocked[1,2] → Recover[0,2] → PendingWrite[0,2] → ParkedWrite[0,2] |
| HeldSnapshot | Intake[4,2] → Restored[4,2] → Reconcile[4,2] → HeldSnapshot[4,2] |
| Unconfirmed | Intake[4,2] → Restored[4,2] → Unconfirmed[4,2] |

## Observer scheduler with automatic transitions

Nonterminal sink phases: Abandoned, Acceptance, Holding, LegacyAccepted, ManualReview, NativeReview, Parked, ParkedEscalation, ParkedWrite, Paused, ReadyBudgetReview, ReviewBudgetReview, StartingBudgetReview, StoredFailure, Superseded.

Nonterminal phases with no path to either endpoint for at least one counter value: Abandoned, Acceptance, Blocked, Escalate, Failed, Holding, LegacyAccepted, ManualReview, NativeReview, Parked, ParkedEscalation, ParkedWrite, Paused, PendingWrite, ReadyBudgetReview, ReviewBudgetReview, StartingBudgetReview, StoredFailure, Superseded.

## Count scheduler with automatic transitions

Nonterminal sink phases: Abandoned, Acceptance, Holding, LegacyAccepted, Parked, ParkedEscalation, ParkedWrite, Paused, StoredFailure, Superseded.

Nonterminal phases with no path to either endpoint for at least one counter value: Abandoned, Acceptance, Blocked, Escalate, Failed, Holding, LegacyAccepted, Parked, ParkedEscalation, ParkedWrite, Paused, PendingWrite, StoredFailure, Superseded, UnboundQuestion.

## Observer scheduler with assisted transitions

Nonterminal sink phases: Abandoned, LegacyAccepted, ManualReview, StoredFailure, Superseded.

Nonterminal phases with no path to either endpoint for at least one counter value: Abandoned, LegacyAccepted, ManualReview, StoredFailure, Superseded.

## Count scheduler with assisted transitions

Nonterminal sink phases: Abandoned, LegacyAccepted, StoredFailure, Superseded.

Nonterminal phases with no path to either endpoint for at least one counter value: Abandoned, LegacyAccepted, StoredFailure, Superseded, UnboundQuestion.
