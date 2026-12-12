<!-- Copyright (c) 2026 Martin.Bechard@DevConsult.ca -->

# Can every work item finish?

The audit follows one item from intake until it reaches **Completed** or **User Action Required** with a current, specific question. Answering that question starts another episode. **Awaiting acceptance** is an ordinary intermediate step. Acceptance completes the item and requested changes send it back through delivery. The normal workflow includes both actions.

[Read the results and graph](generated/analysis.md) · [Open the transition matrix](generated/matrix.csv) · [Inspect the counterexamples](generated/witnesses.csv)

## What the graph found

| Branch | What can happen | Evidence |
| --- | --- | --- |
| Named blocker, saved publication or failed-assignment escalation | Four admissions spend the item's allowance. Another eligible admission parks it. An explicit recheck after repair is the way out of that episode. Restarting the controller cannot replenish the allowance. | The paired regression compares the model to the actual SQLite store at every remaining counter value in both scheduler modes. |
| Successive developer checkpoints | Each new, verified branch tip can authorize another turn. The observer rejects the same checkpoint twice. A developer that keeps producing fresh checkpoints can continue without handing a candidate to integration. | The Git regression accepts five distinct checkpoints on the same assignment, rejects each duplicate and verifies the named recovery allowance stays untouched. The source guard admits any further qualifying revision. |
| Unchanged assignment or unresolved ownership | A reconciliation hold can persist on unchanged evidence. A worker whose termination cannot be confirmed can also retain its workspace. The observed guard, assignment and next owner determine which exit is available. | The controller tests cover preserved ownership, held evidence and independent dispatch. |
| Dependencies across items | A waiting item needs its prerequisites delivered. A cycle in declared dependencies raises a provider diagnostic. A resource held by an item that itself waits on the requester can also close a cycle. | The board command uses the real provider inventory. Its optional waiter/owner records let it detect cycles containing both kinds of edges. |
| Closed or inactive work | Abandoned, superseded and legacy Accepted records fall outside the two requested endpoint labels. Stored Failed without a current worker or pending operation also has no general delivery transition in this model. | The report lists these dispositions separately from recovery behavior. They can be present at first observation. |

The strict property fails for both scheduler modes. A parked receipt is a verified counterexample even with a healthy tracker, available capacity and a running controller. A step that depends on an unavailable tracker, an occupied workspace, a human response or changing evidence is a conditional wait. The existence of such an edge does not establish that a production item is currently stuck.

## Reading the evidence

The [transition table](transitions.tsv) owns the edges. Each row identifies the scheduler, actor, guard, counter update, source function and related regression. The analyzer validates source and test names in both checkouts. The [resolved edge catalog](generated/edges.csv) gives each row a rule number and a repository-relative code and test locator.

- **Normal** includes the harness, workers, integrator, tracker, watchdog, ordinary human decisions, and routine pause/resume. **Automatic** isolates the work those services can do without a person. **Assisted** adds explicit rearming after technical repair. A sink in the automatic view can be an ordinary handoff in the normal workflow.
- A state such as `Blocked[1,2]` has one named recovery admission and two worker replacements left. The two counters follow the item through intermediate phases. A verified answer stays bound to its assignment. Its unchanged handoff proceeds to preparation. A lost acknowledgement or a newer independent revision takes a separate path. The model distinguishes a saved write and a saved failure escalation from a new assessment. `HeldSnapshot` identifies a retained assignment finding. `Parked` identifies an exhausted named recovery allowance.
- A **can finish** state has at least one path to either endpoint. The analyzer works backward from the endpoints. A **must finish** state has at least one successor and every successor must finish, or it is already an endpoint. Repeating this rule to a fixed point excludes both dead ends and cycles that offer an optional exit.
- The analyzer computes strongly connected components on reachable counter-expanded states. Each dead end has a shortest path from intake. Each edge internal to a cyclic component has an example prefix and a closed walk back to its starting state. The rule numbers in the witness identify the responsible guards. Multiple rows can describe the same underlying obstacle with different remaining budgets.
- In the sparse matrix, use `states.csv` for the row and column universe. Each `from,to` entry in `matrix.csv` is one. Every absent pair is zero. Endpoint rows have no outgoing entries. The export command also produces conventional square zero/one matrices and matching directed graphs for all six views.

## Run the audit

From the methodology repository root, with the current controller checkout alongside it, run the following commands. Use Python with the file adapter's test dependencies for the board read and tests. Set `HARNESS_SOURCE` or pass `--harness PATH` for a different controller checkout.

```sh
audit=adapters/codex/backlog-harness/verification/completion/audit.py
python3 "$audit"
python3 "$audit" --strict
python3 "$audit" --export /tmp/completion-matrices
python3 "$audit" --board .
python3 -m pytest -q adapters/codex/backlog-harness/tests/test_completion_topology.py
```

The default check returns zero when the reviewed sources and generated evidence agree. Strict mode returns one if normal workflow in either scheduler can avoid both endpoints. A missing checkout, stale source review or inconsistent evidence returns two. Deployment and queue operations are outside these commands.

For a cross-item ownership check, add `--resource-waits observations.json` to the board command. Supply simultaneous observations with fields `waiter`, `owner` and `resource` for each wait. A dependency cycle is reported as a sequence of actual item IDs that ends at its starting item. A cycle is a candidate for deadlock until the release conditions are checked. The report says whether resource observations were supplied. Item dependencies alone cannot establish which running process owns a workspace.

## Model boundary and maintenance

The model covers the standalone controller's observer and count schedulers with the methodology file tracker and named recovery. It describes item admission, development, interruption, checkpoint continuation, publication, dependency routing, integration, decisions, handoff deadlines and terminal readback. It models externally supplied outcomes as guarded choices. It does not model the internal reasoning of an agent, Git operations instruction by instruction, every interleaving of concurrent processes, or custom providers. Reconciliation's per-fingerprint attempts are summarized as a guarded hold after failed assessments. Finite sequences of polling and backoff that preserve all relevant facts are collapsed. Persistent observable waits have explicit edges. Permissions, tracker availability and changing evidence are environmental inputs. A parked sink is scoped to the same unresolved operation. A later independent delivery or a changed assignment can supersede the episode. Each intake observation starts with fresh allowances in the abstract model; the reachable states also include partially spent allowances. A cyclic path in the abstraction needs its guards checked together before attributing it to a live execution.

A source fingerprint check covers the referenced test functions, the controller's Python package and the listed lifecycle, scheduling, timer and publication modules in the file adapter. It flags newly introduced controller modules and changes to the provider module inventory. A separate check compares the model's stored states and temporary deadline phases with the provider declarations. Fingerprints require review when implementations change. The adapter prompt has two explicitly reviewed hashes. They differ in wording guidance for questions and share the same transition rules. They cannot demonstrate that a source-to-model mapping was correct in the first place. Executable receipt, checkpoint, matrix and witness checks complement that review.

When a covered source changes, inspect its guards and callers, update affected rows and regressions, then compare the proposed `--reviewed-source` output with `reviewed-source.json`. After reviewing that change, update the snapshot and run `--generate`. Review the report, sink and cycle changes, rerun the ordinary audit, and run the paired tests with both checkouts present. The file-only matrix regression also runs in environments without the controller checkout.
