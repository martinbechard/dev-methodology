<!-- Copyright (c) 2026 Martin.Bechard@DevConsult.ca -->

# Subscription backlog harness

This package runs Codex workers through an existing ChatGPT subscription login and coordinates their work with LangGraph. Sign in with the official Codex CLI using your ChatGPT account, then verify its login status before a live run. The harness requires the status to report a ChatGPT login; it does not use API keys. Configure the exact CLI executable path and its SHA-256 digest. Each worker checks that digest before execution.

Install the package from this directory using its pinned requirements.lock and pyproject.toml in an isolated Python 3.12 or newer environment. The package exposes the codex-backlog command. A fixture can be created with fixture-init; observe reads current provider readiness without launching a model. Run and resume require a configuration file and run ID. Tests use simulated model and MCP collaborators, including tests whose names contain "live"; successful real subscription campaigns are separate operational evidence.

Configuration supplies the source repository, external state directory, pinned Codex binary and digest, Python interpreter, concurrency, models, timeout and execution mode. Live mode additionally reads a separately approved activation packet binding the primary commit, provider revisions, item paths and test commands, plus the configured claim-helper command. The included current-activation.example.json has approved=false and grants no execution authority. Keep current machine configuration, recovery policy, credentials, state databases and analytics outside the portable package and outside worker workspaces.

Workers use restricted filesystem access and disabled network access under the configured sandbox. Coding operates on isolated candidates; a separate review role inspects a candidate before approval and serialized integration. LangGraph SQLite checkpoints record workflow progress. The separate effect ledger records external intents, identities and receipts; a checkpoint alone cannot prove a Git, CLI or provider effect completed. An unresolved effect halts replay until reconciled.

The read-only dashboard combines repository-bound historical CLI turn evidence with current App Server turn metadata. Its independent Usage period applies one completed-turn population to totals, breakdowns and drilldowns; fixtures and unproven repository records stay outside normal figures, while missing timestamps remain unallocated to bounded periods. Data health reports each source collection separately and retains the prior successful source rows and timestamp after a failed refresh. Retention starts, missing fields and conflicting measurements remain unknown unless their sources prove them; token totals do not represent subscription capacity or cost. The efficiency analyst remains separate and can fail on input budget or invalid report output, as recorded in external dashboard evidence; analysis is not guaranteed to succeed.

### Spending monitor for the standalone harness

Run codex_backlog.spending_monitor with --policy, --gate and --state absolute paths.
The --gate path locates the budget directory for compatibility with existing
configuration. The companion uses that same directory and state path with
spending_admissions enabled. One supervised monitor writes item-budget-current.json.
The file retains only the latest operational checkpoint for each item. Usage evidence
and admissions remain in their original sources. An existing spending-ledger.json
stays in place as read-only historical input. An ambiguous historical checkpoint
requires explicit reconciliation before paid work. Retain the budget directory
across restarts.

The version-2 policy contains `repository`, optional `analytics_dir`, and an
`items` object whose values contain `window_id`. Each nonterminal item's fenced
JSON v1 `Item Budget Approval` contains `approval_id`, `requestor`,
`approval_reference`, `approved_at`, `scope`, `scope_revision`, and `cap_usd`.
The scope revision binds the Requirements and Acceptance Criteria. The fenced JSON
v1 `Item Budget Economic Summary` contains `approval_id`, `phase`, `forecast_at`,
`estimated_cost_to_finish_usd`, `trigger`, and `rationale`. Historical terminal
items remain readable. Deterministic feedback and answer saves remain available.

Before each paid launch, the companion reads the durable budget record under the
shared receipt lock and verifies the observed canonical item revision, approval,
remaining allowance and retained receipt coverage. It saves a receipt before
starting the backend. The monitor reads existing native root and descendant
usage and records accounting holds without discarding checkpoints. Missing or
invalid approvals require a requestor decision. Unreliable or stale accounting
blocks new launches and requires review. Other approved items can continue.
A publisher failure saves the initial diagnostic to spending-failure.json for explicit
reconciliation. A successful poll with equivalent measurements leaves checkpoint
content unchanged and can refresh its file observation time after 30 seconds.
A checkpoint older than 60 seconds cannot authorize a launch.

An admitted invocation can finish under its existing timeout. A completed
request can cross the cap. The next launch remains held while prior admissions
are unaccounted. Reforecast after a phase change or resumption, when cumulative
spend since forecast reaches min(10% of cap, USD 5), or when forecast exceeds
remaining allowance. A fresh forecast can resolve an economic hold under the
same approval. An exhausted or revised budget requires requestor authorization.

Generate the no-model reference report with the command below. The seven-day spend
window is the seven local calendar dates before the report date; today is excluded.
Full-lifecycle completion dates come from authoritative completion evidence.
The report separates shared operational spend, unpriced or unallocated evidence,
and measurements without a date. Reference cohorts show mean, median, p75,
sample count and sample standard deviation. Sample deviation divides by n − 1
and is unavailable with fewer than two priced samples.
The output changes only when semantic report content changes. Repeat `--state-dir`
for historical effects databases. Repeat `--harness-config` for standalone
invocation logs. Each JSON or YAML configuration must bind the report's project
and name an absolute state directory inside that project's `.agent-ops`.
The report records failed or partial standalone inputs and prints a compact receipt.

```sh
codex-backlog item-budget-report --repository "$PROJECT" \
  --analytics-dir "$ANALYTICS" --state-dir "$RUNNER_STATE" \
  --timezone America/Toronto --output "$REPORT"
```

Use `--as-of 2026-12-04T09:00:00-05:00` for replay. External scheduling is outside
this package. The API exposes the computed summary, but this change does not claim
a rendered minute-refresh guarantee.

### Work-item and current execution usage

Every work-item list entry and detail view shows totals across retained attributable executions, regardless of status. Canonical historical receipts, repository-bound activity journals and retained invocation metadata reconstruct prior attempts on restart, even after disposable output logs are removed. Unique thread/turn identities prevent repeated observations and overlapping parent/child bindings from adding usage twice. Cached input and reasoning output are included once in input and output totals. Unassigned operational calls remain separate.

Execution duration is the union of recorded root execution intervals: overlapping calls count once and gaps between attempts do not include queue wait. One browser clock advances this total only while a matching runtime execution remains live. Inactive totals do not advance. Missing boundaries produce partial or unavailable duration; missing telemetry and prices remain distinct from measured zero. A Ready item without any execution evidence says No execution recorded. Other items without recoverable evidence say Usage history unavailable.

Keep operational-usage.sqlite and item-usage.sqlite with the configured dashboard analytics directory across releases and restarts. The first stores durable journal attribution and token samples; the second retains measured native per-turn costs and boundaries. Storage is bound to the repository. Current attribution and conflict evidence override retained records. Unreadable or missing source records mark coverage partial while retaining previously measured values.

The scheduling and activity views retain current-invocation metrics. Item totals use the same per-call pricing but include all linked attempts. Detailed calculation and coverage explanations remain available on demand. Collection reads bounded batches of retained records and may initially show partial coverage while catching up.

The collector uses the project-bound App Server invocation records to identify threads. It reads the local Codex state_5.sqlite index in read-only mode and follows explicit child-thread edges created during this execution, then incrementally reads only those session records under CODEX_HOME (default ~/.codex). Older child threads require an explicit current invocation binding. Forked child records exclude embedded parent history at their own recorded settings boundary. The collector retains offsets and usage aggregates, not transcript content. Earlier turns of reused threads provide baselines and stay outside the current execution. Missing links, unavailable local records, incomplete telemetry and unknown model prices remain visible as gaps. Another runtime needs an explicit equivalent association; item titles and workspace similarity never supply one.

Rates are a checked-in November 12, 2026 snapshot from the OpenAI pricing and model pages. The estimate prices each measured call separately, including its cached-input and long-context rates. It is not a billed subscription charge and excludes tool fees. Unknown cache-write retention or missing call detail makes pricing partial. Inspect Usage calculation for the measurement time and coverage. Updating rates requires a reviewed source change; the pricing view performs no network pricing requests or model calls.

To inspect what each accepted development checkpoint accomplished and consumed, run the following command from this package with its Python environment. Use the controller state directory and the dashboard's repository-bound usage index.

```sh
python -m codex_backlog.checkpoint_usage --repository "$PROJECT" --state "$RUNNER_STATE" --usage-db "$ANALYTICS/item-usage.sqlite" --item "$ITEM"
```

Each row identifies the producing invocation and counts unique source-backed outcome IDs first reported at that checkpoint. Fresh input excludes cached input. The report labels partial request counts, unavailable child coverage and older checkpoints with unknown progress. The standalone harness functional specification owns the continuation and ownership contract under “Continuation, deterministic recovery, and cost evidence.”

### Operational token usage

The header shows today's retained token measurements for harness calls without a Work Item assignment. Its chart icon opens a floating history panel. Choose a day or all retained history, switch between Table and Chart, and order events by highest token use or newest first. Event details show the invocation identity, outcome and available token components. Escape or Close dismisses the panel and restores focus to its opener.

The operational usage UI groups measurements in the viewer’s local time zone. Today, date scopes, daily totals, event timestamps, tables and charts use the same local calendar days, including daylight-saving transitions. The API retains each journal observation timestamp and its token delta so a server-day aggregate can split across viewer days. Retained legacy turn amounts use their recorded completion or start time; amounts without either timestamp appear under Date unknown. Changing the browser time zone regroups those measurements without changing the all-history total. The efficiency.operational_usage_timezone setting controls the API’s compatibility day aggregates only; it does not override the browser’s time zone. Source failures and incomplete measurements retain their coverage messages.

Repository-bound agentic-harness deployment activity journals supply invocation identities, timestamps, requests and cumulative token counters. The collector persists offsets, pending output fragments, per-thread counter baselines and measured deltas transactionally in operational-usage.sqlite under the dashboard analytics directory. Only metadata reaches the browser. Replays and repeated samples do not add usage. Failed calls and distinct retry invocations contribute any measured usage. Newly discovered older events retain their original dates. Rotated or unreadable journals preserve saved measurements and report incomplete coverage. Keep this database with dashboard state across releases and restarts.

A request's target_item, item.id or decision submission.item_id makes the call Work-item usage and excludes it from this total. A missing request leaves attribution unknown; a missing cumulative baseline leaves measurement unknown. Existing repository-bound CLI records supply coordination, analysis, estimation and decision-explanation usage. A shared thread/turn identity prevents counting overlapping sources twice, and any recorded Work Item attribution excludes the overlap. CLI completion ordinals retain measured amounts only when the repository-bound thread belongs to one operation and no explicit turn stream overlaps it. The identity includes the thread, operation and completion ordinal. Reused threads, conflicting evidence and unbound identities remain unknown. Later overlap or item attribution removes unsupported ordinal amounts; retained source revisions preserve the evidence. Late corrected attribution can remove a call from operational totals; retained source revisions preserve that evidence.

Cached input is part of input, and reasoning output is part of output. The total uses the reported total field when present, otherwise complete input plus output. Missing fields remain unknown. An empty retained journal does not prove measured zero. History starts with available evidence; deleted journals and missing earlier baselines cannot be reconstructed. Where complete historical turn evidence overlaps a partial journal, the retained total is a conservative lower bound, with overlapping measured amounts subtracted. These figures measure tokens, not cost or billed charges.

### System notifications

The header bell shows the unread system-notification count. Open it to inspect failures, their first and latest observations, repeat counts, and recovery. Mark one notification or all displayed unread notifications as read. Repeated observations of the same condition update one entry without resetting its read state. Recovery and a later recurrence update that same entry and make it unread.

The notification feed is independent of backlog collection. Server notifications and read state persist in notifications.sqlite under the configured analytics directory; browser failures and read state persist in browser storage. History is bounded to 200 server conditions and 50 browser conditions. Notification-storage failure falls back to a visible session-only notice. Raw exception messages, credentials, and private source contents are not exposed in notifications.

Dashboard request, source-collection, live-monitor, decision, scheduling, and browser-action handlers report handled failures. Intentional cancellation, browser stream disconnection, absent optional files, supported legacy schemas, and timestamp-format probes are expected control flow rather than system failures. Failed backlog collection retains its original observation time and shows a stale-data warning. Usage-collection failure is isolated so provider statuses can still refresh. Launcher files named run are not treated as invocation directories by either usage scan.

### Decision explanations

Opening a pending decision prepares an explanation of each choice through the configured read-only Codex worker. Give me more context reveals one optional input and returns a focused explanation beside the still-pending decision. Context requests never enter the decision runner, edit the Work item, or change its resolution. Answer drafts and context drafts remain independent across dashboard refreshes and navigation.

Pending deliveries also offer Give me more context in the acceptance panel. Submit a question about the delivery evidence or leave it blank for an overview. The responder uses the selected delivery's work-item record, acceptance criteria, recorded changes and checks, and identifies what the record cannot establish. The delivery and feedback draft stay pending until an explicit delivery action. Opening this form alone does not start a model call.

The dashboard CLI passes its existing harness configuration to the context responder. Its Codex binary path and digest, Python executable, model, effort and timeout must be current. Embedded servers enable the same route by supplying context_config. A server without that configuration keeps decision controls available and identifies the missing responder when context is requested. The legacy rollback interface retains its earlier behavior.

The responder uses an isolated evidence workspace and sibling runtime directory beneath the configured state directory. Requests and responses persist separately under .agent-ops/dashboard-context. Bindings retain the observed question and candidate, or the delivery ID, together with the item and provider revision. A changed or decided delivery cannot reuse an earlier response. Stale questions and deliveries require Refresh. Retry reuses a completed receipt or reconciles a conclusively terminated worker before another call. Uncertain execution remains with the dashboard operator; it cannot launch a duplicate.

### React dashboard frontend

The server presents the React dashboard at `/`; `/react` remains an equivalent acceptance route, and `/legacy` retains the earlier interface as a local rollback route. The React source is under `frontend/`. Install its exact local toolchain with `npm ci`, then run `npm run lint:hooks`, `npm run typecheck`, and `npm run build`. The build writes deterministic `react.html`, `react-dashboard.js`, and `react-dashboard.css` package assets under `codex_backlog/static/`; edit the source rather than those generated files.

Dependencies opens a floating work-item map. Close or Escape returns to the existing list filters and selection. While open, the map refreshes every five seconds, preserves its zoom and selection, and reports refresh failures beside the last known data time. Arrows point from each dependent to its prerequisite, leaving the dependent's left side and entering the prerequisite's right side through separate right-angle routes. The map retains the recorded relationships, including shortcuts omitted from the drawing.


### Lifecycle-count command

For the standalone harness's file Work Item Provider, configure the command argument
list as the project-local Python interpreter followed by the absolute path to
adapters/codex/backlog-harness/ready-count.py. Run it with the target project as
the working directory; no package installation or shell wrapper is required.

Ready requests accept one JSON object on stdin with exactly epic (a project-relative
or absolute directory within the project, or null), outside (boolean), excluded (work-item IDs), paths (a
nonempty list of active queue directories, project-relative or absolute), and
layout (status-field; other layouts are rejected). Paths
must be within the file provider's supported active queues. It calls the same
codex_backlog.provider.inventory function as the dashboard, retains dependency
and required-series-order eligibility, then filters by requested scope and
excluded IDs. Dependencies outside the selected paths, epic, or active queue and
inside Completed archives still participate. Configured selection directories
must exist; optional lifecycle roots used only for complete inventory discovery
do not weaken that request validation.

For periodic Blocked recovery, add action with value blocked_count to the same
request. The command uses the same shared inventory and scope filters, counting
items whose effective state is Blocked. A Ready or Queued item with its own invalid
series or dependency declaration needs recovery. Waiting only for another item
keeps the dependent Queued. Waiting has no
separate count action. The harness resolves its
optional blocked_paths setting into the request paths before invoking this command.
This provider continues to support only status-field layouts.

The result includes the nonnegative ready_count or blocked_count. When the runner supplies BACKLOG_HARNESS_STATE_DIR, a Ready result lists any items excluded while awaiting integration. A Blocked result also supplies the IDs, titles and revisions counted in that same read. This includes items marked Blocked in place. The runner can start recovery without asking an agent to search the backlog.
Invalid requests, unreadable observations, and inventory validation errors exit
nonzero with an explanation on stderr and no count on stdout. The command neither
changes records nor selects or reserves work. The harness owns its timeout and
process cleanup. Run tests/test_ready_count.py and tests/test_provider.py for the
focused contract and shared eligibility regressions.

### Completion analysis

The [completion graph and matrix](verification/completion/README.md) trace item delivery under both standalone scheduler modes. The executable audit distinguishes a reachable endpoint from guaranteed completion and gives a concrete path for each modeled dead end and cycle.

### Shared Work Item Provider

The dashboard selects its provider through efficiency.work_item_provider in its
configuration. The installed implementation is type file with layout status-field;
omitting the setting retains this legacy default. An explicit unknown type or
unsupported layout is a configuration error, never an implicit file fallback.

codex_backlog.work_item_provider.configured_provider is the shared factory used by
the dashboard and the eligible-count command. The dashboard creates one instance
and passes it to inventory collection, source and artifact HTTP responses, decision
bindings and live-monitor worker questions. Scheduling publication and consumption
obtain inventory through the same factory. Count scope validation and filtering
belong to the file implementation, not the command entrypoint.

FileWorkItemProvider owns Markdown inventory and dependency eligibility, Git
lifecycle history, source excerpts and artifact inspection, local decision targets,
assigned-worktree questions, and activity block parsing and appending. Existing
module entrypoints delegate for compatibility; they do not duplicate those parsers.
Record locators and revisions are opaque to generic dashboard and decision code.
Provider capabilities identify which optional operations are supported; absent
history or source evidence remains explicitly unavailable, and unsupported decision
controls are disabled. No remote dashboard provider is installed yet.

Verified delivery satisfies an ordinary prerequisite, including after Request changes
reopens the predecessor. Archived Completed records preserve historical delivery.
An explicit `Human acceptance: predecessor-id` dependency requires a validated
`accept_delivery` decision.

Unfinished prerequisites keep dependents Queued, including when a prerequisite
needs intervention. A prerequisite that closes without satisfying the dependency
leaves its immediate dependent Blocked. The detail identifies the item and its
dependency path. Once every prerequisite is satisfied, the harness checks the
remaining readiness conditions and publishes Ready before dispatch.

Missing dependency references, malformed declarations, cycles, and self-references
are item-scoped effective Blocked diagnostics, leaving unrelated eligible items
observable. Duplicate IDs, invalid provider or lifecycle metadata, unsafe paths,
and unreadable identities or lifecycle headers fail the complete observation with no partial inventory.
When a valid header identifies the item but the body contains invalid UTF-8, the
tracker reports the line on that item and continues recovery for unrelated
items. A readable repair assignment or question identifies the exact Git
commit and path containing the original bytes. Unpublished edits cannot be
replaced by recovery. Satisfied dependencies terminate traversal even when the predecessor has
invalid historical dependency declarations.

Runtime logs and execution receipts, usage calculations, scheduling policy,
decision job persistence and transport, event validation, and display formatting
remain provider-neutral. The frontend consumes normalized fields; its existing
HTTPS GitHub artifact-link restriction remains a link-safety policy.

tests/test_work_item_provider.py exercises actual HTTP routes with a non-file
provider while forbidding Git and backlog-file acquisition, plus CLI selection,
opaque remote decision locators and optional-capability behavior. Provider-neutral
tests do not imply that a real remote implementation has been delivered.

The package exposes a Coordinator-owned `reconcile-terminal` command for conclusive stopped worker outcomes, exact generated dependency amendments, completed temporary file-scope release, and denied integration admission. Prior successful operational recovery used reviewed host scripts; those historical scripts remain evidence, not commands to rerun. Promote and review this source baseline separately from activating a new installed runtime; switch an active controller only at a verified clean boundary.

## Native reconciliation

Use the original configuration and state directory, including the original run ID and checkpoints. The controller must be stopped before invoking this fixture command. The packet is reviewed Coordinator input, not worker or dashboard output:

```
codex-backlog reconcile-terminal --config /absolute/disposable-config.json --packet /absolute/decision.json
```

For live mode, the sealed campaign controller calls `BacklogGraph(config, ledger, worker, project, integration_test_callback=reviewed_delivery_gate).reconcile(packet)` for the original child execution ID. The package rejects a bare live CLI reconciliation because it cannot carry the host's reviewed integration gate callback. The original campaign controller must then resume its pending item checkpoint; it observes the reconciled child state rather than dispatching a replacement execution.

For a failed launch or a reported `BLOCKED` coding result, the packet has these exact fields:

```json
{"schema_version":1,"decision_owner":"Dev Backlog Coordinator","request_id":"continue-1","run_id":"original-run","item_id":"original-item","action":"resume_worker","original_op":"original-run/original-item/1/code","provider_revision":"exact-current-provider-revision","session_id":"original-cli-session-uuid","model":"explicit-available-subscription-model","reason":"reviewed terminal evidence and continuation decision"}
```

The failed-launch route requires the original supervisor identity, a durable supervisor exit record, absence of that process group, and one matching CLI session with terminal failure. Missing exit records, an active process group, conflicting identities, unrelated halts, or a stale provider revision leave the run halted. A reported `BLOCKED` result uses its original completed worker receipt. The new turn uses `codex exec resume` with that session UUID, original workspace, explicit model choice, the pinned CLI and existing ChatGPT login. It does not change the original model intent. Every new coding result still goes through snapshot, sandbox tests, fresh independent review, exact candidate approval, and serialized integration. Original failure and usage gaps remain in the ledger.

For an omitted owning-generator output, supply `action: "amend_generated"` with the common `schema_version`, `decision_owner`, `request_id`, `run_id`, `item_id`, `provider_revision`, and `reason` fields, plus `candidate_sha`, `generated_paths` (new exact relative paths), and `generator_argv` (the exact trusted command argument list). The generator runs in the original candidate's test sandbox. Its output must change only those new paths. The original test command is retained, then the combined source is snapshotted and tested and reviewed again without a coding turn. Approval is required for the new candidate.

For a temporary correction file claim, use `action: "acquire_temporary_scope"`, the common `schema_version`, `decision_owner`, `request_id`, `run_id`, `item_id`, `provider_revision`, and `reason` fields, plus `candidate_sha` and `files` (a nonempty exact subset of the item's allowed paths). The accepted candidate must be frozen with passing tests and independent review. The result contains the durable `claim_id`; a repeated request reuses its original acquisition receipt. For completed temporary file claims, use `action: "release_temporary_scopes"`, the common fields, `candidate_sha`, and `claim_ids`. Each claim must have a unique native `temporary-<request_id>` acquisition receipt scoped to the accepted files and current ownership. The command records exact releases before integration, including from an integration WAIT checkpoint whose provider state is Blocked. It does not release an untracked host claim.

For a conclusive integration claim WAIT, use `action: "retry_denied_integration"`, the common fields, and `candidate_sha`. The original WAIT receipt, current claim status, and exact journal event must show that the original claim ID was not acquired. The retry retains that ID and records its own effect. The candidate, tests, independent review, and exact approval remain bound; delivery still runs all configured integration checks. An absent or ambiguous status or journal fails closed. A retry is available only while the relevant hot journal retains the denied event.

If an original or retry delivery concludes before its integration checkpoint is saved, resume the pending checkpoint through the original controller with its reviewed callback. The delivery binding records the exact candidate, source checks, review, scope, Running transition and work ownership before delivery. Checkpoint reconciliation verifies that binding, exact approval, the current Blocked or Completed provider record, and conclusive claim releases without repeating admission, integration or closure. After a reconciled WAIT checkpoint, a new Coordinator decision can request admission again. Missing bindings, partial provider or release outcomes, changed evidence and uncertain effects remain halted; a delivery receipt alone does not authorize completion or replay.

`reconcile-terminal` does not bypass the campaign controller's exact gate callback or authorize installation. A disposable real subscription campaign, independent source review, and reviewed clean-boundary activation remain separate host gates. Fixture and mocked tests establish deterministic behavior only.

## Work-item source evidence

The detail view quotes revision-bound provider records separately from execution receipts.
Completed items lead with recorded delivered scope and audit conclusions; blocked items lead
with cause, owner, recovery item and unblock condition. Historical facts do not establish
current verification. Missing, blank, conflicting and malformed fields remain evidence gaps.
Source estimates retain their wording and units and never become measured consumption.

A substantive blocker confirmation uses a Blocker Verification section with the same Blocker
value, a timezone-qualified Verified At value, Verification result of confirmed persists or
resolved, and nonempty Verification evidence. Incomplete or differently attributed records
remain inspectable but do not establish the displayed verification date. Observation timestamps
never replace event or verification times.

Artifact inspection checks current and recorded accepted-commit hashes locally. A recognized
GitHub origin supplies a link to that exact historical artifact; remote availability is not
asserted. Completed details offer a separate Read work-item record action. The supported
Queued dependency-view result clears excluding filters and opens Queued with Dependencies
selected. Available recorded Markdown and HTML documents (UTF-8, at most 1 MB, contained
in the repository) open as inert current-document text in the evidence dialog. The preview
does not execute HTML and is distinct from the recorded accepted-commit comparison.
Other artifact contents are not disclosed through the local evidence API. Local audit
references that cannot be opened are named as unavailable. These views never change provider
state, initiate recovery, or authorize delivery.

Focused regressions are in tests/test_source_evidence.py and tests/test_dashboard.py. From
this adapter directory, use the installed Python environment and Playwright module:

```sh
python tests/run_source_dashboard.py --playwright /absolute/path/to/playwright/index.mjs --output /absolute/path/to/evidence-output
```

The runner starts two isolated loopback HTTP previews of the current packaged React assets.
One reads populated project records and selects a current item without fixed lifecycle
assumptions. The other uses the checked-in historical source fixtures and the artifact from
their recorded accepted commit. No shared browser or existing dashboard server is needed.
The runner requires local Git history containing that commit and an installed Playwright
Chromium browser. Build the frontend first when changing its source.

Separate desktop (1440 × 1000) and narrow (390 × 1000) contexts search and select items,
expand source history, follow recovery links through excluding filters, refresh real records, and inspect accepted
artifact hashes and GitHub links. Conflicting analyst suggestions must not clear the provider
blocker or replace recorded delivery evidence. The browser aborts non-read requests before
transmission; the previews also reject writes. Real backlog hashes must remain unchanged.
The output directory retains revision and asset hashes, screenshots, traces, artifact API
responses, browser errors and failure diagnostics. A failed assertion or unexpected write
returns a nonzero exit status. Temporary previews stop when verification ends.

The standalone harness can poll this provider with the dispatch_events action.
It observes effective eligibility, reports scoped dependency errors for recovery,
and keeps independent Ready items available. An item with a retained assignment
can identify its committed handoff using the Checkpoint Branch and Checkpoint Path
header fields. Activity-only edits do not change the handoff revision. User Action
Required authorizes reconciliation of a newly observed checkpoint only. The owner
must still establish the scope that can proceed with the recorded user decision.

Integration Evidence has one merge-authority path. The provider reads the clean,
committed current item and verifies that the named branch tip contains exactly one
file for the same Work item. A bare 40-character commit requires unique Checkpoint
Branch and Checkpoint Path fields. The canonical `refs/heads/<branch> <commit>` form
also supports existing review handoffs whose branch uniquely binds the same item at
its tip. In both forms, the candidate must belong to that branch. Dirty working
bytes remain reconciliation facts and never supply merge authority.

An unchanged reconciliation hold suppresses repeated Ready, unblock, and
reconciliation events. It can release one merge event only when the complete merge
authority still verifies. A changed watch emits reconciliation only, and a
scheduling issue remains higher priority than merge release. Invalid, duplicate,
partial, or conflicting evidence affects only its own item, so another valid item
can merge in the same poll. The event and dispatch receipt retain the validated
Integration Evidence exactly: a bare value remains bare, and a canonical value
remains canonical.

`observe_recovery` always returns a `primary_locator` for the current active backlog
path and provider revision. It returns `verified_assignment` only for a unique,
explicit Checkpoint Branch and Checkpoint Path pair with one registered worktree.
The assignment includes its branch tip, absolute worktree, and unpublished-item flag.

### Temporary-state watchdog

Run the watchdog as a supervised service alongside the file backlog runner. From the adapter directory, use the same absolute directories as the runner and dashboard:

```bash
python -m codex_backlog.status_watchdog --repo "$PROJECT" --state "$RUNNER_STATE" --analytics "$DASHBOARD_ANALYTICS" --branch main
```

The watchdog checks every 15 seconds. It records deadlines in the runner state directory, reports expiry in dashboard notifications, and publishes the blocker in the work item. The service operates independently of open browser tabs.

Awaiting Review owns a 3600-second review timer. A healthy live merge agent for the
exact Work item clears that timer. An absent, stopped, stale, or different-item merge
agent leaves Awaiting Review in effect. If a healthy merge agent disappears, the
watchdog starts a fresh timer at that observation. Development assignment handling
remains separate and does not suppress the Awaiting Review timer.

## UI screenshot acceptance

Dashboard UI fixes use one UI Screenshot Contract JSON section in the work item before capture.
It names schema_version 1, item_id, implementer, cases (id and scenario), and one desktop
capture viewport at 1440 × 1000. One accepted case needs one image.
Browser assertions exercise the gallery at desktop and narrow widths with one and multiple images.
Users open it with the visible View screenshots picture control below Item ID. Capture on
the delivery branch after the build, focused tests, browser assertions and review pass.
Run the independent dashboard workflow from a clean committed source:

```bash
python tests/run_ui_screenshots.py --help
PYTHONPATH=. python -m codex_backlog.ui_evidence --repository /path/to/repository --item ITEM --evidence-commit FULL_EVIDENCE_COMMIT --candidate-commit PINNED_CANDIDATE
```

Keep manifest.json, PNG images, and digest-bound run artifacts under backlog/evidence/ITEM/RUN.
The UI Screenshot Evidence section links to the manifest with label Screenshot manifest and
to every image using paths relative to the work-item record. The independent verifier must
inspect the captures before setting the manifest visual_acceptance result to accepted.
Commit evidence separately after the tested source. The validator rejects changed product
bytes or accepted requirements between those commits. Delivery validates the original branch
pair, keeps its accepted images and maps the fix to the integrated revision. Rerun affected
browser assertions when integration can change the result. Use the committed integrated
revision for this check and keep its report separate from the branch screenshot bundle:

```bash
python tests/run_ui_screenshots.py --assertions-only --item ITEM \
  --source-commit INTEGRATED_REVISION --playwright /path/to/playwright/index.mjs \
  --output /path/to/new/check-report
```

This check takes no screenshots, invokes no model and produces no acceptance manifest.
Verify the populated deployed workflow and confirm the gallery still serves the retained images.
Return a materially revised visual fix to the branch for visual acceptance after its checks pass.
The gallery shows unavailable artifacts without rewriting historical acceptance.

For a pixel-level regression check, Playwright Test can compare a fresh render against an
approved baseline with toHaveScreenshot. Use fixed data, time, browser, fonts and viewport
so ordinary data changes do not produce false differences. Keep comparison baselines fixed
during integration. Use this only when a visual property needs a pixel comparison, since it
still takes a temporary image. See [Playwright visual comparisons](https://playwright.dev/docs/test-snapshots).

The screenshot contract also records requirements_sha256 over Summary, Source Evidence, Requirements, Acceptance Criteria and Verification, plus independent acceptance (reviewer, accepted result, ordered case_ids and contract_sha256 over the contract without acceptance). The verifier checks that these cases cover all visual requirements before accepting that contract. Retained PNG dimensions must equal the required viewport dimensions.
